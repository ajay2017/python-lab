"""D1 C3 (docs/plans/falling-name-hold.md; spec c:/tmp/planner_1229/d1_c3_build_spec.md; owner D1
2026-12-28): Grow Today's own-chart SLOT-FILL gate (G-42g) and the intraday re-decision.

A new pick, mover or ETF pick whose OWN chart reads EXIT (`own_chart_hold.result_from`, completed bars,
no benchmark) is held where the slots fill: no size, no sector slot, never an overflow name, recorded in
`deterioration_held_picks` (gate id G-42g for a stock, none for a fund), and the next candidate fills
the slot. A chart nobody could read is the abstention `deterioration_unread_picks` (no gate id, no ledger
row), never a pass. The gate is ON only while `build_daily_briefing` passes `chart_as_of` (the S&P 500
trend reads clear); every candidate carries the ONE read (`chart_read`) whatever the trend state, and
the candidate's chart line comes from that same read, so a buy never carries an EXIT line.

Pinned here: the slot fill, the sector slot, the ETF / disputed / unread / young cases, the gate-off
(trend-held) day, the always-present keys on every return path, the JSON-safe `chart_read`, the
single-read property, the `trend_state` pin on every `build_daily_briefing` caller (a missing one turns
the gate off silently), `stats_json` parity, the intraday exclusion, and one small test per sibling site
of Grow's held buckets. No network, no DB, no streamlit; app.py is never imported.
"""
from __future__ import annotations

import ast
import inspect
import json
import pathlib
from datetime import date
from unittest import mock

import pandas as pd
import pytest

from stock_analyzer import (
    daily_briefing, evening_debrief, exit_advisor, gate_held_buys, gate_ledger, gate_registry,
    grow_dropoff, intraday_entry as ie, notify, own_chart_hold as och, stale_withhold, trend_hold,
    watchlist_lane as wl, watchlist_lane_call as wlc, watchlist_mirror as wm,
)
from stock_analyzer import redeploy_buy_check as rbc
from stock_analyzer.overflow_rows import build_overflow_rec_rows
from stock_analyzer.constants import ATR_STOP_MULT, GROW_MAX_PICKS_BULL, MOVER_MAX_PICKS
from stock_analyzer.daily_briefing import _grow_today
from tests import test_grow_today_golden as golden
from tests._ast_cache import shared_tree
from tests._chart_frames import YOUNG_READ, clear_df, frame
from tests.conftest import make_port_df
from tests.test_daily_briefing import _etf_candidate
from tests.test_entry_hold_c4b import _OPEN_READ, _read
from tests.test_grow_price_hold import _BAD, _GOOD, _reader
from tests.test_trend_hold_a1 import CLEAR_S, HOLD_S, UNKNOWN_S

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
TODAY = golden._TODAY                      # Thu 2026-10-15, a trading day
_NEW = ("deterioration_held_picks", "deterioration_unread_picks")


# ── helpers (shared with the suites whose composites need a readable chart: tests/_chart_frames.py) ──
def _rows(*specs):
    return [{"ticker": t, "score": sc, "sector": sec, "price": px} for t, sc, sec, px in specs]


def _scn(rows, dfs=None, **o):
    """A bull scenario: one composite per row; `dfs` {ticker: df} (default: a clear flat chart)."""
    dfs = dfs or {}
    comps = {r["ticker"]: golden._bundle(80.0, df=dfs.get(r["ticker"], clear_df())) for r in rows}
    s = golden._scn(0.8, rows=rows, composites=comps)
    s.update(o)
    return s


def _go(s, ctx=None, *, chart_as_of=TODAY, reader=None, today=TODAY, **kw):
    port_df = make_port_df(s["port_rows"]) if s["port_rows"] else None
    scanner = golden._scanner_df(s["rows"]) if s["rows"] else None

    class _Clk(golden._FixedDT):
        _h, _m = s["clock"]

    with mock.patch.object(daily_briefing, "_dt", _Clk):
        return _grow_today(
            port_df, scanner, s["news"], s["held_data"], today, 100_000.0,
            ctx if ctx is not None else _read(_OPEN_READ),
            act_today=s["act_today"], review_list=s["review_list"], composites=s["composites"],
            earnings_lookup=s["earnings"], macro_events=s["macro"], movers=s["movers"],
            etf_candidates=s["etf"], price_check_for=reader, chart_as_of=chart_as_of, **kw)


def _t(items):
    return [i["ticker"] for i in items]


def _held(g):
    return {h["ticker"]: h for h in g["deterioration_held_picks"]}


# ═══════════════════ the slot fill ═══════════════════════════════════════════════════
_EXIT_ROWS = _rows(("ZEXIT", 90.0, "Energy", 85.0), ("ZNEXT", 89.0, "Energy", 100.0),
                   ("ZOTHER", 88.0, "Healthcare", 100.0))


def test_an_exit_stock_is_held_at_its_slot_and_the_next_candidate_fills_it():
    g = _go(_scn(_EXIT_ROWS))
    assert "ZEXIT" not in _t(g["new_picks"]) and "ZEXIT" not in _t(g["overflow_picks"])
    assert sorted(_t(g["new_picks"])) == ["ZNEXT", "ZOTHER"]       # ZNEXT takes the Energy slot
    h = _held(g)["ZEXIT"]
    assert h["gate_id"] == "G-42g" and h["check"] == "deterioration" and h["kind"] == "pick"
    assert h["clear_price"] == 88.01 and h["counterfactual"] is True
    assert h["reason"].endswith("clears at or above about 88.01")
    assert h["price"] == 85.0 and h["sector"] == "Energy" and h["composite_score"] == 80.0
    assert h["gate_value"] == pytest.approx(15.0) and h["gate_threshold"] == 12.0
    assert h["clears_when"]
    assert g["deterioration_unread_picks"] == []
    assert not [x for x in g["price_held_picks"] if x["ticker"] == "ZEXIT"]


def test_gate_off_is_the_old_run_with_both_keys_empty():
    off = _go(_scn(_EXIT_ROWS), chart_as_of=None)
    assert off["deterioration_held_picks"] == [] and off["deterioration_unread_picks"] == []
    assert "ZEXIT" in _t(off["new_picks"])                        # nothing held without a date


def test_a_held_name_takes_no_sector_slot():
    g = _go(_scn(_EXIT_ROWS))
    assert "ZNEXT" in _t(g["new_picks"])                          # same sector, behind the held name


def test_a_held_name_is_never_an_overflow_name_even_past_the_cap():
    rows = _rows(("ZEXIT", 99.0, "Energy", 85.0), *[(f"ZP{i}", 90.0 - i, f"Sec{i}", 100.0)
                                                    for i in range(8)])
    g = _go(_scn(rows))
    assert "ZEXIT" not in _t(g["overflow_picks"]) and "ZEXIT" in _held(g)
    assert g["overflow_picks"]                                     # control: the cap did overflow some


def test_a_held_mover_is_held_and_the_next_mover_fills():
    s = _scn(_rows(("ZCURA", 90.0, "Healthcare", 100.0)))
    s["movers"] = [{"ticker": "ZMOVE", "price": 85.0, "sector": "Energy", "score": 50.0,
                    "composite_score": 85.0, "day_change": 6.0},
                   {"ticker": "ZMOVE2", "price": 100.0, "sector": "Energy", "score": 50.0,
                    "composite_score": 84.0, "day_change": 6.0}]
    s["composites"]["ZMOVE"] = golden._bundle(80.0, df=clear_df())
    s["composites"]["ZMOVE2"] = golden._bundle(80.0, df=clear_df())
    g = _go(s)
    assert _held(g)["ZMOVE"]["kind"] == "mover" and _held(g)["ZMOVE"]["gate_id"] == "G-42g"
    assert "ZMOVE" not in _t(g["new_picks"]) and "ZMOVE2" in _t(g["new_picks"])


def test_the_hold_pops_the_name_from_the_g32_source():
    src = inspect.getsource(daily_briefing._grow_today)
    body = src[src.index("def _chart_gate"):src.index("# Build ONE candidate pool")]
    assert "_g32_pick_src.pop(str(_tk).upper(), None)" in body


# ═══════════════════ the fund lane ═══════════════════════════════════════════════════
def _etf_exit(**o):
    return _etf_candidate("SPY", df=frame(), current_price=85.0, **o)


def test_an_exit_fund_is_held_with_no_gate_id_and_writes_no_ledger_row():
    s = _scn(_EXIT_ROWS, etf=[_etf_exit()])
    g = _go(s)
    h = _held(g)["SPY"]
    assert h["kind"] == "etf" and h["gate_id"] is None and h["check"] == "deterioration"
    assert "SPY" not in _t(g["new_picks"])
    rows = gate_ledger.build_suppression_rows(g, rec_date=TODAY, source="app", tone="bull",
                                              sp500_pct=0.8)
    got = [(x["ticker"], x["gate_id"], x["lane"]) for x in rows if x["gate_id"] == "G-42g"]
    assert got == [("ZEXIT", "G-42g", "new_pick")]                 # the stock writes one, the fund none
    assert not [x for x in rows if x["ticker"] == "SPY"]


def test_a_clear_fund_is_a_pick_and_carries_its_chart_read():
    g = _go(_scn(_EXIT_ROWS, etf=[_etf_candidate("SPY", df=frame(), current_price=100.0)]))
    pk = next(p for p in g["new_picks"] if p["ticker"] == "SPY")
    assert pk["chart_read"]["state"] == "ok"
    assert g["deterioration_held_picks"] and "SPY" not in _held(g)


# ═══════════════════ the other reads ═════════════════════════════════════════════════
def test_exit_and_price_disputed_lands_in_the_chart_bucket_only():
    reader, _spy = _reader({"ZEXIT": dict(_BAD), "ZNEXT": dict(_GOOD), "ZOTHER": dict(_GOOD)})
    g = _go(_scn(_EXIT_ROWS), reader=reader)
    assert "ZEXIT" in _held(g) and g["price_held_picks"] == []


def test_an_unreadable_chart_is_the_abstention_never_a_pick():
    s = _scn(_EXIT_ROWS)
    s["composites"]["ZNEXT"] = golden._bundle(80.0)                # no df at all
    g = _go(s)
    u = {x["ticker"]: x for x in g["deterioration_unread_picks"]}
    assert "ZNEXT" in u and u["ZNEXT"]["gate_id"] is None and u["ZNEXT"]["check"] == "deterioration_unread"
    assert u["ZNEXT"]["clear_price"] is None and u["ZNEXT"]["counterfactual"] is True
    assert "ZNEXT" not in _t(g["new_picks"]) and "ZNEXT" not in _t(g["overflow_picks"])
    assert "ZNEXT" not in _held(g)
    assert "ZOTHER" in _t(g["new_picks"])                          # the rest of the slate is unaffected


def test_a_young_listing_is_a_pick_and_in_neither_bucket():
    s = _scn(_EXIT_ROWS, dfs={"ZNEXT": frame(30)})
    g = _go(s)
    assert "ZNEXT" in _t(g["new_picks"])
    assert "ZNEXT" not in _held(g) and "ZNEXT" not in _t(g["deterioration_unread_picks"])


# ═══════════════════ the trend-held day (gate off) ═══════════════════════════════════
def _build(trend_state="absent", rows=_EXIT_ROWS):
    s = _scn(rows)
    port_df = make_port_df(s["port_rows"])
    scanner = golden._scanner_df(s["rows"])

    class _Clk(golden._FixedDT):
        _h, _m = s["clock"]

    kw = {} if trend_state == "absent" else {"trend_state": trend_state}
    with mock.patch.object(daily_briefing, "_dt", _Clk):
        return daily_briefing.build_daily_briefing(
            port_df=port_df, alert_list=[], risk_recs=[], news_items=s["news"], macro_events=[],
            held_data=s["held_data"], scanner_results=scanner, portfolio_value=100_000.0,
            today=TODAY, market_context=_read(_OPEN_READ), grow_composites=s["composites"],
            movers=s["movers"], etf_candidates=s["etf"], **kw)["grow_today"]


def test_a_clear_trend_day_holds_the_exit_name_through_the_brief():
    g = _build(CLEAR_S)
    assert _t(g["deterioration_held_picks"]) == ["ZEXIT"] and "ZEXIT" not in _t(g["new_picks"])


@pytest.mark.parametrize("state", ["absent", UNKNOWN_S])
def test_a_not_wired_or_unread_trend_decides_nothing(state):
    g = _build(state)
    assert g["deterioration_held_picks"] == [] and g["deterioration_unread_picks"] == []


def test_a_trend_held_day_moves_the_unchanged_picks_to_g37g_and_holds_nothing():
    held = _build(HOLD_S)
    assert held["entry_hold"]["check"] == "trend" and held["new_picks"] == []
    assert held["deterioration_held_picks"] == [] and held["deterioration_unread_picks"] == []
    # byte-identical to the code with the gate absent: the same grow with `chart_as_of=None`
    s = _scn(_EXIT_ROWS)
    plain = trend_hold.apply_to_grow(_go(s, chart_as_of=None), HOLD_S, add_prices={})
    assert "ZEXIT" in _t(held["trend_held_picks"])
    assert held["trend_held_picks"] == plain["trend_held_picks"]
    assert held["trend_held_pick_cards"] == plain["trend_held_pick_cards"]


def test_the_chart_as_of_argument_is_passed_only_on_a_clear_trend():
    src = inspect.getsource(daily_briefing.build_daily_briefing)
    i = src.index("chart_as_of=")
    seg = src[i:i + 260]
    assert "trend_hold.STATE_CLEAR" in seg and "today" in seg and "else None" in seg


# ═══════════════════ the keys and the read ═══════════════════════════════════════════
def test_both_keys_are_present_on_every_return_path():
    s = _scn(_EXIT_ROWS)
    paths = {
        "full": _go(s),
        "bear": _go(s, ctx=_read(_OPEN_READ, tone="bear", sp500_pct=-2.0)),
        "macro_unread": _go(s, macro_unread=True),
        "tone_unread": _go(s, ctx={"tone": "flat", "sp500_pct": float("nan"),
                                   "tone_available": False}),
    }
    for name, g in paths.items():
        for k in _NEW:
            assert g[k] == [] or name == "full", (name, k)
            assert isinstance(g[k], list), (name, k)


def test_chart_read_is_on_every_candidate_and_json_safe():
    s = _scn(_EXIT_ROWS, etf=[_etf_candidate("SPY", df=frame(), current_price=100.0)])
    s["movers"] = [{"ticker": "ZMOVE", "price": 100.0, "sector": "Utilities", "score": 50.0,
                    "composite_score": 85.0, "day_change": 6.0}]
    s["composites"]["ZMOVE"] = golden._bundle(80.0, df=clear_df())
    for as_of in (TODAY, None):                                    # the read is taken gate on or off
        g = _go(s, chart_as_of=as_of)
        picks = g["new_picks"]
        # gate on: ZEXIT is held so ZNEXT takes the Energy slot; gate off: ZEXIT keeps it
        assert {"ZMOVE", "SPY"} <= set(_t(picks))
        assert ("ZNEXT" in _t(picks)) == (as_of is not None)
        for p in picks:
            assert isinstance(p["chart_read"], dict) and p["chart_read"]["state"] == "ok"
            json.dumps(p["chart_read"])
        json.dumps(g["deterioration_held_picks"])


def test_no_grow_pick_ever_carries_an_exit_tier_caption():
    """D1 C6: the caption is gone; a pick's `chart_watch` is the WATCH clause of the SAME read the
    gate decides on, and None at every other price (an EXIT price is held, never a pick)."""
    for df_of in (frame, lambda: frame(partial_today=70.0)):       # 70.0: a partial bar that would flip the old reader
        for px in (79.0, 85.0, 87.99, 88.0, 88.01, 89.0, 92.0, 99.0):
            rows = _rows(("ZGRID", 90.0, "Energy", px))
            g = _go(_scn(rows, dfs={"ZGRID": df_of()}))
            for p in g["new_picks"]:
                assert "deterioration_warning" not in p, px
                want = och.watch_line(och.decide(p["chart_read"], p["price"]))
                assert p["chart_watch"] == want, px
                assert "reads EXIT" not in str(p["chart_watch"]), px
            assert ("ZGRID" in _held(g)) == (px <= 88.0), px       # the hold is the line, exactly


def test_the_caption_and_the_hold_are_one_read_with_a_partial_bar():
    # the old reader read today's partial bar (70.0 here); the one read ignores it
    g = _go(_scn(_rows(("ZGRID", 90.0, "Energy", 99.0)), dfs={"ZGRID": frame(partial_today=70.0)}))
    assert _t(g["new_picks"]) == ["ZGRID"] and g["new_picks"][0]["chart_watch"] is None
    assert "deterioration_warning" not in g["new_picks"][0]


# ═══════════════════ L7: every build caller passes trend_state ═══════════════════════
@pytest.mark.parametrize("path", ["app.py", "stock_analyzer/headless_alert_engine.py"])
def test_every_build_daily_briefing_call_passes_trend_state(path):
    tree = shared_tree(ROOT / path)                    # app.py is ~47K lines: never a bare ast.parse
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and (getattr(n.func, "id", None) == "build_daily_briefing"
                  or getattr(n.func, "attr", None) == "build_daily_briefing")]
    assert calls, path
    for c in calls:
        kws = {k.arg for k in c.keywords}
        assert "trend_state" in kws or None in kws, (path, c.lineno)


# ═══════════════════ stats_json ══════════════════════════════════════════════════════
def _frames():
    return {"flat": frame(), "young": frame(30), "falling": frame(60).assign(
        Close=lambda d: [100.0] * 30 + [100.0 - i for i in range(30)]),
        "nohist": None, "empty": pd.DataFrame(columns=["High", "Low", "Close"])}


def test_stats_json_is_plain_json_and_decides_exactly_like_the_raw_read():
    for name, df in _frames().items():
        raw = och.read(df, TODAY)
        js = och.stats_json(raw)
        json.dumps(js)
        for px in (None, 0.0, 50.0, 85.0, 88.0, 88.01, 99.0, 150.0):
            for at in (None, "etf"):
                assert och.result_from(js, px, at) == och.result_from(raw, px, at), (name, px)
            assert och.decide(js, px) == och.decide(raw, px), (name, px)


def test_stats_json_makes_numpy_dates_and_nan_json():
    import numpy as np
    out = och.stats_json({"state": "ok", "sma": np.float64(92.0), "peak": np.float64("nan"),
                          "peak_session": pd.Timestamp("2026-10-01"), "atr": np.float32(1.5),
                          "n_bars": np.int64(70), "as_of": date(2026, 10, 15), "why": None})
    assert json.loads(json.dumps(out)) == {
        "state": "ok", "sma": 92.0, "peak": None, "peak_session": "2026-10-01", "atr": 1.5,
        "n_bars": 70, "as_of": "2026-10-15", "why": None}
    assert och.stats_json(None) is None and och.stats_json("x") is None


def test_result_from_a_missing_or_malformed_read_is_unread_never_a_pass():
    for bad in (None, "x", 5, [], {}):
        r = och.result_from(bad, 100.0, None)
        assert r["kind"] == "hold" and r["check"] == och.CHECK_UNREAD, bad


def test_entry_result_is_unchanged_by_the_split():
    b = {"df": frame(), "current_price": 85.0}
    assert och.entry_result(b, TODAY) == och.result_from(och.read(b["df"], TODAY), 85.0, None)
    assert och.entry_result(b, None) is None
    with mock.patch.object(och.constants, "ENTRY_DETERIORATION_HOLD_TIER", None):
        assert och.result_from(och.read(b["df"], TODAY), 85.0, None) is None
        assert och.entry_result(b, TODAY) is None


# ═══════════════════ intraday (R5 F11) ═══════════════════════════════════════════════
_SPY = {"current": 500.0, "open": 500.0}


def _ipick(read, ticker="AAA", **kw):
    p = {"ticker": ticker, "composite_score": 70.0, "sizing": {"stop": 50.0}}
    if read != "absent":
        p["chart_read"] = read
    p.update(kw)
    return p


def _irun(picks, price_data):
    return ie.compute_intraday_entries(picks, price_data, _SPY, 1.5, 1.0)


_DIP = {"AAA": {"current": 85.0, "open": 100.0}}
_OKREAD = och.stats_json(och.read(frame(), TODAY))


def test_intraday_excludes_a_chart_held_pick_and_logs_its_clear_price():
    r = _irun([_ipick(_OKREAD)], _DIP)
    assert r["entries"] == []
    x = r["excluded"][0]
    assert x["ticker"] == "AAA" and x["why"] == "chart_held" and x["clear_price"] == 88.01
    assert x["reason"].endswith("clears at or above about 88.01")
    assert x["current_price"] == 85.0 and x["intraday_drop_pct"] == -15.0
    assert "AAA chart_held" in ie.excluded_log_line(r)
    assert "clears at or above about 88.01" in ie.excluded_log_line(r)
    assert "AAA (drop -15.0%" in ie.candidates_log_line(r)
    assert ie.no_entry_reason(r) == "none pulled back enough (1 excluded)"


def test_intraday_a_clear_read_goes_on_to_the_stop():
    r = _irun([_ipick(_OKREAD)], {"AAA": {"current": 95.0, "open": 100.0}})   # 5% down: clear
    assert [e["ticker"] for e in r["entries"]] == ["AAA"] and r["excluded"] == []


def test_intraday_a_young_read_passes():
    r = _irun([_ipick(YOUNG_READ)], _DIP)
    assert [e["ticker"] for e in r["entries"]] == ["AAA"]


@pytest.mark.parametrize("read", ["absent", None, "junk", {"state": "unread", "why": "no_history"}])
def test_intraday_a_missing_or_unread_chart_is_excluded_chart_unread(read):
    r = _irun([_ipick(read)], _DIP)
    assert r["entries"] == [] and [x["why"] for x in r["excluded"]] == ["chart_unread"]
    assert "AAA chart_unread" in ie.excluded_log_line(r)


def test_intraday_an_etf_pick_with_a_read_is_never_excluded_for_a_missing_read():
    etf = {"ticker": "VOO", "composite_score": 70.0, "asset_type": "etf", "atr": 2.0,
           "sizing": {"stop": 50.0}, "chart_read": _OKREAD}
    r = _irun([etf], {"VOO": {"current": 98.0, "open": 100.0}})
    assert [e["ticker"] for e in r["entries"]] == ["VOO"] and r["excluded"] == []
    assert 100.0 - ATR_STOP_MULT * 2.0 < 98.0                      # the open-based stop sits under 98


def test_intraday_the_retired_hold_excludes_nothing():
    with mock.patch.object(och.constants, "ENTRY_DETERIORATION_HOLD_TIER", None):
        r = _irun([_ipick("absent")], _DIP)
    assert [e["ticker"] for e in r["entries"]] == ["AAA"]


def test_intraday_email_footer_states_each_chart_exclusion():
    from tests.test_notify import _entry
    ex = [{"ticker": "HLD", "why": "chart_held", "current_price": 85.0, "stop": None,
           "reason": "own chart reads EXIT (15.0% below its 3-month high, under its 50-day "
                     "average); clears at or above about 88.01", "clear_price": 88.01},
          {"ticker": "<i>U</i>", "why": "chart_unread", "current_price": 85.0, "stop": None}]
    _, body = notify.render_intraday_entry_email([_entry()], None, "2026-01-15 08:00:00", excluded=ex)
    flat = body.replace("&#x27;", "'").replace("&#39;", "'")
    assert ("Not an entry: HLD, own chart reads EXIT (15.0% below its 3-month high, under its "
            "50-day average); clears at or above about 88.01.") in flat
    assert "Not an entry: &lt;i&gt;U&lt;/i&gt;'s own chart couldn't be read at this run" in flat
    assert "has no stop" not in flat


# ═══════════════════ the sibling sites of Grow's held buckets ════════════════════════
def test_the_two_keys_join_the_lane_veto_and_the_always_present_rule():
    for k in _NEW:
        assert k in wl.VETO_KEYS and k in wl._ALWAYS_KEYS
    assert "deterioration_unread_picks" in wlc.GROW_ABSTAIN_KEYS
    assert "deterioration_held_picks" not in wlc.GROW_ABSTAIN_KEYS      # a firm veto


def test_the_mirror_states_each_key_in_its_own_tone():
    held = wm.veto_line("deterioration_held_picks")
    unread = wm.veto_line("deterioration_unread_picks")
    assert "its own chart reads EXIT" in held["line"] and held["tone"] == wm.TONE_AMBER
    assert held["line"].startswith("Not a buy today")
    assert "its own chart couldn't be read" in unread["line"] and unread["tone"] == wm.TONE_GREY
    assert unread["line"].startswith("No decision")


def test_only_the_firm_hold_is_ledgered_and_only_in_the_new_pick_lane():
    assert gate_ledger._BUCKET_LANES["deterioration_held_picks"] == "new_pick"
    assert "deterioration_unread_picks" not in gate_ledger._BUCKET_LANES
    assert "G-42g" in gate_registry.GATE_IDS


def test_the_ledger_writer_skips_an_unread_or_fund_item_and_writes_the_stock():
    g = {"entry_hold": None, "deterioration_held_picks": [
        {"ticker": "S", "gate_id": "G-42g", "price": 85.0, "reason": "r", "counterfactual": True},
        {"ticker": "F", "gate_id": None, "price": 85.0, "reason": "r", "counterfactual": True}],
         "deterioration_unread_picks": [{"ticker": "U", "gate_id": None, "price": 1.0}]}
    rows = gate_ledger.build_suppression_rows(g, rec_date=TODAY, source="app", tone="bull",
                                              sp500_pct=0.8)
    assert [(x["ticker"], x["gate_id"], x["lane"]) for x in rows] == [("S", "G-42g", "new_pick")]


def test_the_held_buys_readout_treats_g42g_as_a_held_new_pick():
    assert "G-42g" in gate_held_buys.HELD_CALL_GATES["new_pick"]
    assert gate_held_buys.GATE_PHRASES["G-42g"] == gate_held_buys.GATE_PHRASES["G-42"]
    assert "G-42g" in gate_held_buys._PICK_ORDER
    assert gate_held_buys._PICK_ORDER.index("G-42g") == gate_held_buys._PICK_ORDER.index("G-42") + 1


def test_redeploy_relays_each_bucket_with_its_own_reason_and_default_clears():
    assert rbc._GROW_PICK_HOLD_BUCKETS.index("deterioration_held_picks") < \
        rbc._GROW_PICK_HOLD_BUCKETS.index("price_held_picks")
    assert rbc._GROW_DEFAULT_CLEARS["deterioration_held_picks"] == \
        "when its own chart no longer reads EXIT"
    assert rbc._GROW_DEFAULT_CLEARS["deterioration_unread_picks"] == "when its own chart can be read"
    g = {"deterioration_held_picks": [{"ticker": "ZEXIT", "reason": "own chart reads EXIT (x)",
                                       "clears_when": "the price is at or above about 88.01",
                                       "gate_id": "G-42g"}],
         "deterioration_unread_picks": [{"ticker": "ZU", "reason": "its own chart couldn't be read",
                                         "gate_id": None}]}
    got = rbc.grow_ticker_hold(g, "zexit", brief_date="2026-10-15", today="2026-10-15",
                               brief_epoch=3, epoch=3)
    assert got["bucket"] == "deterioration_held_picks" and got["gate_id"] == "G-42g"
    assert got["clears_when"] == "the price is at or above about 88.01"
    got = rbc.grow_ticker_hold(g, "ZU", brief_date="2026-10-15", today="2026-10-15",
                               brief_epoch=3, epoch=3)
    assert got["bucket"] == "deterioration_unread_picks"
    assert got["clears_when"] == "when its own chart can be read"


def test_the_stale_withhold_sets_and_the_debrief_carry_both_keys_the_trend_lists_do_not():
    for k in _NEW:
        # deliberately NOT in the trend-held lists: the chart gate is off on a trend-held day, so
        # both are [] on the early-return path that renders those lists
        assert k not in trend_hold.HELD_LIST_KEYS
        assert k in stale_withhold._GROW_MARKET_BUCKETS
        assert k not in stale_withhold._GROW_BOOK_BUCKETS
    labels = dict(evening_debrief._HELD_BACK_OTHER)
    assert labels["deterioration_held_picks"] == "own chart reads EXIT"
    assert labels["deterioration_unread_picks"] == "own chart couldn't be read"


def test_the_dropoff_names_each_bucket_before_the_price_hold():
    rows = [{"ticker": t, "first_seen_at": "2026-10-15T09:45:00", "composite_at_surface": 80.0}
            for t in ("ZEXIT", "ZUNR", "ZPRC")]
    buckets = {
        "deterioration_held_picks": [{"ticker": "ZEXIT", "reason": "own chart reads EXIT (x)",
                                      "composite_score": 80.0}],
        "deterioration_unread_picks": [{"ticker": "ZUNR", "reason": "its own chart couldn't be read",
                                        "composite_score": 80.0}],
        "price_held_picks": [{"ticker": "ZEXIT", "reason": "price", "composite_score": 80.0},
                             {"ticker": "ZPRC", "reason": "price", "composite_score": 80.0}],
    }
    out = grow_dropoff.derive_dropoffs(rows, set(), buckets, None, set())
    by = {d["ticker"]: d for d in out}
    assert by["ZEXIT"]["reason_code"] == "own_chart_exit"
    assert by["ZUNR"]["reason_code"] == "own_chart_unread"
    assert by["ZPRC"]["reason_code"] == "price_dispute"
    assert all(d["has_confident_reason"] for d in out)


def test_the_engine_diag_and_the_scan_drop_line_carry_the_counts():
    import cron_runner
    eng = (ROOT / "stock_analyzer" / "headless_alert_engine.py").read_text(encoding="utf-8")
    assert '"chart_held"' in eng and '"chart_unread"' in eng
    src = inspect.getsource(cron_runner)
    assert "own chart reads EXIT" in src and "own chart unread" in src


# ═══════════════════ C2 review follow-ups (non-blocking fixes, 2026-12-29) ═══════════
# (1) the passed-under note never prints the drop equal to the line it is under
_ATR_STATS = {"state": "ok", "why": None, "sma": 95.0, "peak": 100.0, "peak_session": "2026-10-01",
              "atr": 3.0925, "below_ma_count": 3, "n_bars": 70, "as_of": "2026-12-28"}


def test_the_passed_under_note_never_prints_the_drop_equal_to_an_atr_scaled_line():
    r = och.result_from(_ATR_STATS, 87.67)       # drop 12.33 vs line 12.346: both round to 12.3
    assert r["kind"] == "passed"
    assert r["detail"] == "12.33% below its 3-month high, under the 12.35% EXIT line"
    assert "12.3% below" not in r["detail"] and "the 12.3% EXIT" not in r["detail"]


def test_the_passed_under_note_keeps_its_text_when_the_roundings_differ():
    assert och.result_from(_ATR_STATS, 90.0)["detail"] == (
        "10.0% below its 3-month high, under the 12.0% EXIT line")


# (2) a retired hold is "not wired" in the report, never the "wasn't recorded" fallback
class _NoEntries:
    def hold(self, checks):
        return None

    def passed(self, check):
        return None


def test_the_research_row_is_not_wired_when_the_hold_is_retired(monkeypatch):
    from stock_analyzer import research_report as rr
    c = {"T": "XYZ"}
    assert rr._r_deterioration(c, _NoEntries())["state"] == "unread"      # control: hold live
    monkeypatch.setattr(rr._const, "ENTRY_DETERIORATION_HOLD_TIER", None)
    row = rr._r_deterioration(c, _NoEntries())
    assert row["state"] == "not_wired" and row["reading"] == "—"


# (3) a card built with no usable check result never carries the EXIT-tier chart line
def _watchlist_data(price=85.0):
    d = {"total": 70.0, "rec": {"label": "Buy"}, "current_price": price, "entry_lo": price - 5.0,
         "entry_hi": price + 1.0, "stop": price - 10.0, "targets": {"base": price + 40.0},
         "earnings": None, "df": frame(end="2026-12-24")}
    return d


_WL_CTX = {"tone_state": {"tone": "flat", "sp500_pct": -0.1, "available": True, "source": "live",
                          "as_of": None},
           "macro_map": {"sectors": set(), "reasons": {}},
           "news": {"compound": 0.1, "n": 3, "headline": "fine"}, "sector": "Technology",
           "as_of": date(2026, 12, 28)}


def test_a_crashed_entry_check_card_carries_no_exit_tier_caption(monkeypatch):
    from stock_analyzer import watchlist_advisor as wa

    def _boom(**_k):
        raise RuntimeError("check crashed")

    monkeypatch.setattr(wa._entry_elig, "entry_check", _boom)
    card = wa.build_watchlist_recommendation("XYZ", _watchlist_data(), entry_ctx=dict(_WL_CTX))
    assert card["hold_kind"] == "check_failed"
    assert card["deterioration_warning"] is None
    # control: the chart reads EXIT (the old caption helper would have printed the EXIT phrase)
    d = och.decide(och.read(_watchlist_data()["df"], date(2026, 12, 28)), 85.0)
    assert d["state"] == "hold" and d["tier"] == exit_advisor.EXIT


def test_a_malformed_entry_check_card_carries_no_exit_tier_caption(monkeypatch):
    from stock_analyzer import watchlist_advisor as wa
    monkeypatch.setattr(wa._entry_elig, "entry_check", lambda **_k: {"eligible": False,
                                                                   "holds": 5})
    card = wa.build_watchlist_recommendation("XYZ", _watchlist_data(), entry_ctx=dict(_WL_CTX))
    assert card["deterioration_warning"] is None


# (4) the G-42 / G-42g texts are built from the constants
def test_the_g42_texts_are_built_from_the_constants_not_literals():
    import importlib
    from stock_analyzer import constants as C
    src = (ROOT / "stock_analyzer" / "gate_registry.py").read_text(encoding="utf-8")
    assert "12-20%" not in src and "50-day" not in src
    for gid in ("G-42", "G-42g"):
        t = gate_registry.GATE_IDS[gid]
        assert f"{C.DETERIORATION_EXIT_DD_PCT:g}-{C.DETERIORATION_EXIT_DD_CEILING:g}%" in t
        assert f"{C.DETERIORATION_TREND_MA}-day" in t
    assert gate_registry.GATE_IDS["G-42"].endswith("Watchlist ENTER_NOW held")
    assert gate_registry.GATE_IDS["G-42g"].endswith("Grow Today new pick held")
    try:
        with mock.patch.object(C, "DETERIORATION_TREND_MA", 77):
            importlib.reload(gate_registry)
            assert "77-day" in gate_registry.GATE_IDS["G-42g"]
    finally:
        importlib.reload(gate_registry)                    # the real constants again


# ═══════════════════ C3 review fix: a leftover that never reached a slot ═══════════════
# An EXIT name skipped by the sector check, or left after the pick / mover cap, is decided by the same
# read: it is listed in the chart bucket with NO gate id (not a would-be pick: no G-42g row), never as
# "also cleared" (overflow_picks), so it writes no overflow rec row either.
def _no_row_for(g, tk):
    ledger = gate_ledger.build_suppression_rows(g, rec_date=TODAY, source="app", tone="bull",
                                                sp500_pct=0.8)
    assert not [x for x in ledger if x["ticker"] == tk], tk
    assert not [r for r in build_overflow_rec_rows(g["overflow_picks"], TODAY) if r["ticker"] == tk]


def _assert_held_leftover(g, tk, kind):
    assert tk not in _t(g["overflow_picks"]) and tk not in _t(g["new_picks"])
    h = _held(g)[tk]
    assert h["gate_id"] is None and h["kind"] == kind and h["check"] == "deterioration"
    assert h["counterfactual"] is True and h["clear_price"] == 88.01
    _no_row_for(g, tk)


def test_an_exit_name_left_by_the_sector_check_is_held_not_overflow():
    rows = _rows(("ZA", 95.0, "Energy", 100.0), ("ZEXIT", 90.0, "Energy", 85.0),
                 ("ZB", 88.0, "Healthcare", 100.0))
    g = _go(_scn(rows))
    assert sorted(_t(g["new_picks"])) == ["ZA", "ZB"]
    _assert_held_leftover(g, "ZEXIT", "overflow")


def test_an_exit_name_left_by_the_pick_cap_is_held_not_overflow():
    rows = _rows(*[(f"ZP{i}", 99.0 - i, f"Sec{i}", 100.0) for i in range(GROW_MAX_PICKS_BULL)],
                 ("ZEXIT", 80.0, "SecX", 85.0), ("ZLATE", 79.0, "SecY", 100.0))
    g = _go(_scn(rows))
    assert len(g["new_picks"]) == GROW_MAX_PICKS_BULL
    _assert_held_leftover(g, "ZEXIT", "overflow")
    assert "ZLATE" in _t(g["overflow_picks"])                      # a clear leftover is still overflow


def test_an_exit_mover_left_by_the_mover_cap_is_held_not_overflow():
    s = _scn(_rows(("ZCURA", 90.0, "Healthcare", 100.0)))
    s["movers"] = [{"ticker": f"ZM{i}", "price": 100.0, "sector": f"M{i}", "score": 50.0,
                    "composite_score": 90.0 - i, "day_change": 6.0} for i in range(MOVER_MAX_PICKS)]
    s["movers"].append({"ticker": "ZMEXIT", "price": 85.0, "sector": "MX", "score": 50.0,
                        "composite_score": 70.0, "day_change": 6.0})
    for m in s["movers"]:
        s["composites"][m["ticker"]] = golden._bundle(80.0, df=clear_df())
    g = _go(s)
    assert [t for t in _t(g["new_picks"]) if t.startswith("ZM")] == [f"ZM{i}" for i in
                                                                    range(MOVER_MAX_PICKS)]
    _assert_held_leftover(g, "ZMEXIT", "overflow_mover")


def test_an_unread_leftover_goes_to_the_unread_bucket_not_overflow():
    rows = _rows(("ZA", 95.0, "Energy", 100.0), ("ZUNR", 90.0, "Energy", 100.0))
    s = _scn(rows)
    s["composites"]["ZUNR"] = golden._bundle(80.0)                 # no df
    g = _go(s)
    u = {x["ticker"]: x for x in g["deterioration_unread_picks"]}
    assert u["ZUNR"]["gate_id"] is None and u["ZUNR"]["kind"] == "overflow"
    assert "ZUNR" not in _t(g["overflow_picks"])
    _no_row_for(g, "ZUNR")


def test_gate_off_overflow_is_unchanged():
    rows = _rows(("ZA", 95.0, "Energy", 100.0), ("ZEXIT", 90.0, "Energy", 85.0),
                 ("ZB", 88.0, "Healthcare", 100.0))
    g = _go(_scn(rows), chart_as_of=None)
    assert [(o["ticker"], o["reason"]) for o in g["overflow_picks"]] == [("ZEXIT", "sector_slot")]
    assert g["deterioration_held_picks"] == [] and g["deterioration_unread_picks"] == []


def test_the_g42g_item_carries_the_momentum_score_so_the_ledger_row_is_not_null():
    g = _go(_scn(_EXIT_ROWS))
    assert _held(g)["ZEXIT"]["momentum_score"] == 90.0
    rows = gate_ledger.build_suppression_rows(g, rec_date=TODAY, source="app", tone="bull",
                                              sp500_pct=0.8)
    row = next(x for x in rows if x["gate_id"] == "G-42g")
    assert row["momentum_score"] == 90.0


def test_the_price_prefetch_leaves_out_a_name_the_slot_fill_will_hold():
    ok = {"ZEXIT": dict(_GOOD), "ZNEXT": dict(_GOOD), "ZOTHER": dict(_GOOD)}
    reader, spy = _reader(ok)
    _go(_scn(_EXIT_ROWS), reader=reader)
    assert "ZEXIT" not in [t for c in spy.calls for t in c]       # held: never read for its price
    assert "ZNEXT" in [t for c in spy.calls for t in c]           # the refill is in the batch
    reader2, spy2 = _reader(ok)
    _go(_scn(_EXIT_ROWS), reader=reader2, chart_as_of=None)       # gate off: the prefetch is unchanged
    assert spy2.calls[0][:1] == ["ZEXIT"]


def test_the_etf_price_prefetch_leaves_out_a_held_fund():
    reader, spy = _reader({"SPY": dict(_GOOD)})
    _go(_scn(_EXIT_ROWS, etf=[_etf_exit()]), reader=reader)
    assert "SPY" not in [t for c in spy.calls for t in c]

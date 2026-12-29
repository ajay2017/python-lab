"""XcheckGrowTodaySize C2 (docs/plans/xcheck-grow-today.md; owner Q1 / Q2 2026-12-26): the cron leg.

The morning (scan) and intraday emails no longer size a name whose two price sources disagree.
`compute_morning_picks` builds ONE `price_check_run` reader per run (paused when the validator is
degraded or the reader can't be built), hands it to `build_daily_briefing(price_check_for=...)` and
returns it as `price_reader`; `compute_watchlist_entries` uses it for the page's two-pass price check
(only an ENTER_NOW card, not held, not Grow Today's own call, is rebuilt with the price state);
`lane_read` carries `price_held` so a name Grow Today price-held loses the Grow-lane exemption; the
adds are read in ONE batch; the email states a missing check with the note's own `why`; the cron logs
`price_held=` / `watchlist price_held=N unchecked=M` and never reddens a lane for them.

Rule (F-385, unchanged): DISPUTED -> held, no size, never emailed or allocated. UNCHECKED -> sized, with
the "couldn't be checked against a second source" note. AGREE -> unchanged.

No network, no DB; app.py is never imported.
"""
from __future__ import annotations

import ast
import functools
import pathlib
from contextlib import ExitStack
from datetime import date, datetime
from unittest import mock
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

import cron_runner as cr
from stock_analyzer import daily_briefing, entry_rr_hold, notify, watchlist_card
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import price_check_run as pcr
from stock_analyzer import price_dispute_hold as pdh
from tests import test_grow_today_golden as golden
from tests._chart_frames import with_clear_charts
from tests import test_group_cap_c3 as gc3
from tests import test_watchlist_entries_headless as wlh
from tests._ast_cache import shared_tree
from tests.conftest import make_port_df
from tests.test_daily_briefing import _etf_candidate
from tests.test_trend_hold_a1 import CLEAR_S, HOLD_S, UNKNOWN_S

pytestmark = pytest.mark.fast

ET = ZoneInfo("America/New_York")
ROOT = pathlib.Path(__file__).resolve().parent.parent
_BAD = {"prev_ok": False, "prev_gap_pct": 0.82}
_GOOD = {"prev_ok": True, "prev_gap_pct": 0.01}
_OPEN = datetime(2026, 10, 15, 10, 0, tzinfo=ET)
_GOLDEN_DAY = golden._TODAY                          # Thu 2026-10-15, a trading day


def _unchecked(tk):
    return {"kind": "unchecked", "check": "price_xcheck",
            "why": f"{tk}'s price couldn't be checked against a second source"}


class _Spy:
    """A `data.crosscheck_prices` stand-in: `rows` is {T: row}; every call's list is recorded."""

    def __init__(self, rows=None, raises=None):
        self.rows, self.raises, self.calls = rows or {}, raises, []

    def __call__(self, tickers):
        self.calls.append(list(tickers))
        if self.raises is not None:
            raise self.raises
        return {t: self.rows[t] for t in tickers if t in self.rows}


def _agree(*names):
    return {n: dict(_GOOD) for n in names}


# ═════════════════ the Grow Today scenario run through the REAL engine ═══════════════════
_ALL = ("ZENRG", "ZHLTH", "ZHLTH2", "ZMOVE", "ZMOVE2", "SPY", "ZADDOK", "N2ACT", "N2REV", "N2NEG40",
        "N2EARN1", "N2EARN1REV", "ZEARN0", "ZEARN7", "ZEARN8", "ZNEWSMILD", "ZFIN", "ZUTIL", "ZMATL",
        "ZREAL")


def _scn(**o):
    # D1 C3: the engine runs the clear-trend path, where the own-chart gate holds a candidate whose
    # chart can't be read; the candidates carry a readable (clear) chart (re-pinned with intent: this
    # suite is about the price check)
    base = with_clear_charts(golden._multi_scn(
        0.8, etf=[_etf_candidate()],
        port_rows=[{"ticker": "ZHELD", "weight": 5.0, "sector": "Tech"}] + golden._held_rows()))
    base.update(o)
    return base


def _read(at, **kw):
    return {"tone": "bull", "sp500_pct": 0.8, "nasdaq_pct": 1.0, "leading_sectors": [],
            "tone_available": True, "tone_read_at": at, **kw}


_REAL = object()


def _engine(spy, *, today=_GOLDEN_DAY, read_at=_OPEN, trend=CLEAR_S, degraded=None, scn=None,
            reader=_REAL):
    """`hae.compute_morning_picks` with the real `build_daily_briefing`; its `_grow_today` runs the
    golden scenario `scn` (a bull day by default) with whatever `price_check_for` the Brief passes it,
    so the engine -> Brief -> Grow Today path is the production one. `spy` replaces
    `data.crosscheck_prices`; `degraded` is the validator-degraded flag (raise to break the build);
    `reader` (anything but the default) replaces `hae._price_reader`: None = the unwired Brief."""
    s = scn or _scn()
    orig = daily_briefing._grow_today

    def _gt(*a, **k):
        class _Clk(golden._FixedDT):
            _h, _m = s["clock"]
        port_df = make_port_df(s["port_rows"]) if s["port_rows"] else None
        scanner = golden._scanner_df(s["rows"]) if s["rows"] else None
        with mock.patch.object(daily_briefing, "_dt", _Clk):
            return orig(
                port_df, scanner, s["news"], s["held_data"], today, 100_000.0, _read(read_at),
                act_today=s["act_today"], review_list=s["review_list"], composites=s["composites"],
                earnings_lookup=s["earnings"], macro_events=s["macro"], movers=s["movers"],
                etf_candidates=s["etf"], price_check_for=k.get("price_check_for"))

    ctx = gc3._ctx()
    bundles = gc3._bundles()
    with ExitStack() as st:
        P = lambda target, *a, **kw: st.enter_context(mock.patch(target, *a, **kw))  # noqa: E731
        P("stock_analyzer.headless_alert_engine._read_market_context",
          return_value=_read(read_at))
        P("stock_analyzer.headless_alert_engine._read_trend_state", return_value=trend)
        P("stock_analyzer.headless_alert_engine.load_bundle",
          side_effect=lambda t, *a, **k: bundles.get(t, {}))
        P("stock_analyzer.data.curate_news_items", return_value=[])
        P("stock_analyzer.macro_calendar.build_macro_calendar", return_value=[])
        P("stock_analyzer.headless_alert_engine.group_cap_surfaces.read_for_ctx",
          return_value={"state": "not_applicable"})
        P("stock_analyzer.data.crosscheck_prices", spy)
        if isinstance(degraded, Exception):
            P("stock_analyzer.data.crosscheck_validator_degraded", side_effect=degraded)
        else:
            P("stock_analyzer.data.crosscheck_validator_degraded", return_value=degraded)
        if reader is not _REAL:
            P("stock_analyzer.headless_alert_engine._price_reader", return_value=reader)
        P("stock_analyzer.daily_briefing._grow_today", side_effect=_gt)
        return hae.compute_morning_picks(today, scanner_results=gc3._scanner(), ctx=ctx)


def _t(items):
    return [i["ticker"] for i in items]


# ═════════════════ Grow Today in the cron ═════════════════════════════════════════════
def test_a_disputed_pick_never_reaches_the_picks_and_the_next_pick_fills_the_slot():
    out = _engine(_Spy({**_agree(*_ALL), "ZENRG": _BAD}))
    names = _t(out["picks"])
    assert "ZENRG" not in names and "ZHLTH" in names              # the slot is refilled
    grow = out["grow"]
    assert _t(grow["price_held_picks"]) == ["ZENRG"]
    # never an overflow name either (so never a `known_items` sizing input or an overflow row)
    assert "ZENRG" not in _t(grow["overflow_picks"])
    assert out["diag"]["price_held"] == 1


def test_an_agreeing_run_gives_the_unwired_picks_and_no_note():
    unwired = _engine(_Spy({}), reader=None)                      # control: no price check at all
    agree = _engine(_Spy(_agree(*_ALL)))
    assert unwired["picks"] and unwired["price_reader"] is None
    assert _t(agree["picks"]) == _t(unwired["picks"])
    assert [p["sizing"] for p in agree["picks"]] == [p["sizing"] for p in unwired["picks"]]
    assert all("price_unchecked" not in p for p in agree["picks"])
    assert agree["diag"]["price_held"] == 0


def test_an_unchecked_pick_is_emailed_sized_with_the_note():
    spy = _Spy({})                                                # no row: UNCHECKED
    out = _engine(spy)
    assert spy.calls                                              # it did try
    picks = out["picks"]
    assert picks and all(p["price_unchecked"] == _unchecked(p["ticker"]) for p in picks)
    assert all(p.get("sizing") for p in picks)                    # still sized
    assert out["grow"]["price_held_picks"] == []


def test_a_validator_degraded_run_is_the_note_with_zero_calls():
    spy = _Spy({**_agree(*_ALL), "ZENRG": _BAD})
    out = _engine(spy, degraded="finnhub")
    assert spy.calls == []
    assert out["grow"]["price_held_picks"] == []
    assert "ZENRG" in _t(out["picks"])                            # paused = unchecked, never a hold
    assert all("price_unchecked" in p for p in out["picks"])


def test_a_reader_that_cannot_be_built_is_a_paused_reader_never_a_pass():
    spy = _Spy({**_agree(*_ALL), "ZENRG": _BAD})
    out = _engine(spy, degraded=RuntimeError("boom"))
    assert spy.calls == []
    assert "ZENRG" in _t(out["picks"])
    assert all(p["price_unchecked"] == _unchecked(p["ticker"]) for p in out["picks"])


def test_price_reader_helper_builds_a_paused_reader_when_the_data_layer_raises():
    with mock.patch("stock_analyzer.data.crosscheck_validator_degraded",
                    side_effect=RuntimeError("boom")):
        rdr = hae._price_reader()
    assert isinstance(rdr, pcr.PriceCheckReader)
    assert rdr.state("ABC")["state"] == pdh.UNCHECKED


def test_price_reader_helper_reads_through_the_data_layer_and_logs_a_dispute(capsys):
    spy = _Spy({"ABC": _BAD})
    with mock.patch("stock_analyzer.data.crosscheck_prices", spy), \
         mock.patch("stock_analyzer.data.crosscheck_validator_degraded", return_value=None):
        rdr = hae._price_reader()
        assert rdr.state("ABC")["state"] == pdh.DISPUTED
    assert spy.calls == [["ABC"]]
    assert "[xcheck-hold] ABC" in capsys.readouterr().out


def test_the_payload_carries_the_reader_the_watchlist_run_shares():
    out = _engine(_Spy(_agree(*_ALL)))
    assert isinstance(out["price_reader"], pcr.PriceCheckReader)


# ── the call budget: ONE batch for the picks, ONE for the ETF names, ONE for the adds ──────────
def test_a_normal_bull_day_costs_three_reads_for_the_whole_grow_run():
    spy = _Spy(_agree(*_ALL))
    _engine(spy)
    assert len(spy.calls) == 3, spy.calls
    assert spy.calls[0] == ["ZENRG", "ZHLTH", "ZMOVE", "ZMOVE2"] and spy.calls[1] == ["SPY"]
    assert len(spy.calls[2]) > 1 and "ZADDOK" in spy.calls[2]     # every add in ONE batch


def test_the_adds_batch_is_one_call_for_n_qualifying_adds():
    spy = _Spy(_agree(*_ALL))
    _engine(spy)
    held_rows = {r["ticker"] for r in _scn()["port_rows"]}
    adds = spy.calls[2]
    assert set(adds) <= held_rows and len(adds) == len(set(adds))
    # no per-name read for any of them afterwards
    assert not [c for c in spy.calls[3:] if len(c) == 1 and c[0] in adds]


# ═════════════════ the time-context matrix through the engine ═════════════════════════
@pytest.mark.parametrize("label,today,read_at", [
    ("Saturday, forced", date(2026, 12, 26), datetime(2026, 12, 26, 10, 0, tzinfo=ET)),
    ("Christmas, a holiday", date(2026, 12, 25), datetime(2026, 12, 25, 10, 0, tzinfo=ET)),
    ("Monday pre-open", date(2026, 12, 28), datetime(2026, 12, 28, 8, 30, tzinfo=ET)),
    ("half-day after the 13:00 close", date(2026, 12, 24), datetime(2026, 12, 24, 13, 5, tzinfo=ET)),
    ("a regular day after the 16:00 close", date(2026, 12, 22), datetime(2026, 12, 22, 16, 30, tzinfo=ET)),
])
def test_a_day_that_is_not_a_full_evaluation_makes_zero_calls(label, today, read_at):
    spy = _Spy(_agree(*_ALL))
    out = _engine(spy, today=today, read_at=read_at)
    assert spy.calls == [], label
    assert out["picks"] == [] and out["grow"]["price_held_picks"] == []


@pytest.mark.parametrize("trend", [HOLD_S, UNKNOWN_S])
def test_a_trend_held_or_unread_day_makes_zero_grow_calls(trend):
    spy = _Spy(_agree(*_ALL))
    out = _engine(spy, trend=trend)
    assert spy.calls == []
    assert out["picks"] == []


@pytest.mark.parametrize("today", [date(2026, 11, 2), date(2027, 3, 15)])
def test_the_09_45_slot_the_monday_after_a_dst_change_reads_normally(today):
    spy = _Spy(_agree(*_ALL))
    _engine(spy, today=today, read_at=datetime(today.year, today.month, today.day, 9, 45, tzinfo=ET))
    assert spy.calls, today                                       # a normal full evaluation


# ═════════════════ the Watchlist lane ═════════════════════════════════════════════════
def _fake_build_card(cards, seen):
    """A stand-in for the shared card builder: ENTER_NOW unless `price_check` is DISPUTED (then an
    ENTRY_HELD card, as the real advisor does); an UNCHECKED state adds the card's own note."""
    def _bc(ticker, bundle, **kw):
        pc = kw.get("price_check")
        seen.append((ticker, pc, kw.get("grow_lane")))
        card = dict(cards[ticker])
        if isinstance(pc, dict) and pc.get("state") == pdh.DISPUTED and card["action"] == "ENTER_NOW":
            card.update(action="ENTRY_HELD", entry_holds=[{"check": "price_dispute"}])
        elif isinstance(pc, dict) and pc.get("state") == pdh.UNCHECKED and card["action"] == "ENTER_NOW":
            card["entry_unchecked"] = [_unchecked(ticker)]
        return card
    return _bc


def _wl(spy, names=("AAA", "BBB"), *, actions=None, held=None, lane=None, share=None):
    """compute_watchlist_entries through the file's I/O-boundary harness, with the shared card
    builder faked (so the price state each card is built with is visible) and the crosscheck spied."""
    cards = {t: {**wlh._wl_card(t), "action": (actions or {}).get(t, "ENTER_NOW")} for t in names}
    seen: list = []
    held_rows = [[t, 1, 10.0] for t in (held or [])]
    orig = hae.compute_watchlist_entries
    kw = {} if share is None else {"price_reader": share}
    if lane is not None:
        kw["grow_lane"] = {"grow": {}, "allocs": {}}
    with ExitStack() as st:
        P = lambda target, *a, **k: st.enter_context(mock.patch(target, *a, **k))  # noqa: E731
        P("stock_analyzer.watchlist_card.build_card", side_effect=_fake_build_card(cards, seen))
        P("stock_analyzer.data.crosscheck_prices", spy)
        P("stock_analyzer.data.crosscheck_validator_degraded", return_value=None)
        if lane is not None:
            P("stock_analyzer.headless_alert_engine._grow_lane_cache", return_value=lane[0])
            P("stock_analyzer.entry_rr_hold.in_lane", side_effect=lambda t, *a, **k: lane[1].get(t))
        st.enter_context(mock.patch.object(
            hae, "compute_watchlist_entries", functools.partial(orig, **kw)))
        res = wlh._run_watchlist_entries(
            watchlist=names, held_rows=held_rows or None, cards=cards)
    res["_seen"] = seen
    return res


def test_a_disputed_enter_now_card_is_held_and_never_captured_or_emailed():
    spy = _Spy({"AAA": _BAD, "BBB": dict(_GOOD)})
    res = _wl(spy)
    assert _t(res["entries"]) == ["BBB"]
    assert res["price_held"] == ["AAA"] and res["price_unchecked"] == []
    saved = [r for call in res["_save_mock"].call_args_list for r in call.args[0]]
    assert sorted(r["ticker"] for r in saved) == ["BBB"]          # AAA never joins the capture


def test_an_unchecked_card_stays_ready_and_carries_the_cards_own_note():
    spy = _Spy({})
    res = _wl(spy)
    assert sorted(_t(res["entries"])) == ["AAA", "BBB"]
    assert res["price_unchecked"] == ["AAA", "BBB"] and res["price_held"] == []
    assert all(e["entry_unchecked"] == [_unchecked(e["ticker"])] for e in res["entries"])


def test_held_lane_true_and_entry_held_names_make_zero_calls():
    spy = _Spy({n: dict(_BAD) for n in ("AAA", "BBB", "CCC", "DDD")})
    lane = ({"day": "x", "grow_tickers": [], "per_ticker": {}}, {"CCC": True})
    res = _wl(spy, names=("AAA", "BBB", "CCC", "DDD"), held=["AAA"], lane=lane,
              actions={"BBB": "ENTRY_HELD"})
    # AAA held (never rebuilt), BBB ENTRY_HELD at pass 0 (never rebuilt), CCC Grow Today's own call
    assert spy.calls == [["DDD"]]                                 # only DDD pays a read
    assert res["price_held"] == ["DDD"]


def test_a_trend_held_day_makes_zero_watchlist_calls():
    spy = _Spy(_agree("AAA", "BBB"))
    _wl(spy, actions={"AAA": "ENTRY_HELD", "BBB": "ENTRY_HELD"})
    assert spy.calls == []


def test_one_call_per_ticker_and_a_shared_reader_costs_a_grow_read_nothing():
    spy = _Spy(_agree("AAA", "BBB"))
    _wl(spy)
    assert sorted(c[0] for c in spy.calls) == ["AAA", "BBB"] and all(len(c) == 1 for c in spy.calls)
    # a reader Grow Today already used for AAA: only BBB is read here
    spy2 = _Spy(_agree("AAA", "BBB"))
    shared = pcr.make_reader(spy2, lambda: _OPEN, False)
    shared.prefetch(["AAA"])
    spy2.calls.clear()
    _wl(spy2, share=shared)
    assert spy2.calls == [["BBB"]]


# ═════════════════ lane_read / in_lane ════════════════════════════════════════════════
def test_lane_read_carries_the_price_held_names_sorted_and_upper_case():
    grow = {"new_picks": [], "price_held_picks": [{"ticker": "zeta"}, {"ticker": "ABC"},
                                                   {"ticker": "abc"}, {"nope": 1}, "junk"]}
    r = watchlist_card.lane_read(grow, _GOLDEN_DAY)
    assert r["price_held"] == ["ABC", "ZETA"]
    assert watchlist_card.lane_read({"price_held_picks": []}, _GOLDEN_DAY)["price_held"] == []


@pytest.mark.parametrize("grow", [None, "junk", {}, {"price_held_picks": None},
                                  {"price_held_picks": "x"}])
def test_lane_read_price_held_is_unknown_never_none_held(grow):
    assert watchlist_card.lane_read(grow, _GOLDEN_DAY)["price_held"] is None


def test_a_price_held_name_is_out_of_lane_even_with_an_unreleased_grow_allocation():
    grow = {"new_picks": [{"ticker": "ABC", "price": 10.0, "sizing": {"shares": 1}}],
            "price_held_picks": [{"ticker": "XYZ"}]}
    cache = hae._grow_lane_cache(grow, _GOLDEN_DAY)
    allocs = {"XYZ": {"released_at": None, "source": "scan:morning"}}
    assert entry_rr_hold.in_lane("XYZ", cache, allocs, _GOLDEN_DAY) is False
    assert entry_rr_hold.in_lane("XYZ", cache, {}, _GOLDEN_DAY) is False
    # a name Grow did not hold keeps its allocation exemption
    assert entry_rr_hold.in_lane("OTHER", cache, {"OTHER": {"released_at": None,
                                                              "source": "scan:morning"}},
                                 _GOLDEN_DAY) is True


# ═════════════════ the email wording ══════════════════════════════════════════════════
_PICK = {"ticker": "ZENRG", "sector": "Energy", "score": 70.0, "composite_score": 80.0,
         "composite_label": "Strong Buy", "conviction": "High",
         "sizing": {"entry_lo": 9.5, "entry_hi": 10.5, "shares": 5, "total_cost": 50.0,
                    "stop": 9.0, "port_pct": 1.0}}


def _top_card_html(pick):
    _, html = notify.render_daily_action_email(
        pick, [], [], "2026-10-15T09:45:00-04:00")
    return html


def test_the_pick_email_states_the_missing_check_for_an_unchecked_name_only():
    note = _unchecked("ZENRG")
    html = _top_card_html({**_PICK, "price_unchecked": note})
    assert "Not checked: ZENRG&#x27;s price couldn&#x27;t be checked against a second source" in html
    assert "Not checked: ZENRG" not in _top_card_html(dict(_PICK))        # AGREE: no line


def test_the_note_is_escaped_at_the_sink():
    html = _top_card_html({**_PICK, "price_unchecked": {"why": "<b>x</b>"}})
    assert "<b>x</b>" not in html and "&lt;b&gt;x&lt;/b&gt;" in html


def test_the_unchecked_line_is_empty_for_a_pick_without_a_note():
    assert notify._price_unchecked_line_html(dict(_PICK)) == ""
    assert notify._price_unchecked_line_html({"price_unchecked": {"why": "  "}}) == ""
    assert notify._price_unchecked_line_html(None) == ""


def test_the_intraday_entry_card_carries_the_same_line():
    e = {"ticker": "ZENRG", "intraday_drop_pct": -2.0, "current_price": 9.8, "open_price": 10.0,
         "composite_score": 80.0, "sizing": _PICK["sizing"], "stop": 9.0,
         "price_unchecked": _unchecked("ZENRG")}
    _, html = notify.render_intraday_entry_email([e], 0.1, "2026-10-15")
    assert "Not checked:" in html and "second source" in html


def test_a_watchlist_card_prints_its_unchecked_price_note_through_the_existing_mechanism():
    e = {**wlh._wl_card("AAA"), "entry_unchecked": [_unchecked("AAA")]}
    html = notify._watchlist_card_html(e)
    assert "Not checked:" in html and "second source" in html
    assert "Not checked:" not in notify._watchlist_card_html(wlh._wl_card("AAA"))


# ═════════════════ the logs (cron_runner) ═════════════════════════════════════════════
def test_the_grow_price_line_names_the_count_and_is_silent_without_one():
    assert cr._grow_price_line({"diag": {"price_held": 2}}, "scan") == "scan: price_held=2"
    assert cr._grow_price_line({"diag": {"price_held": 0}}, "intraday") == "intraday: price_held=0"
    for bad in (None, {}, {"diag": None}, {"diag": {}}, {"diag": {"price_held": None}},
                {"diag": {"price_held": True}}, {"diag": {"price_held": "2"}}):
        assert cr._grow_price_line(bad, "scan") is None


def test_the_watchlist_price_line_and_its_silence():
    p = {"price_held": ["AAA"], "price_unchecked": ["BBB", "CCC"]}
    assert cr._watchlist_price_line(p) == "watchlist price_held=1 unchecked=2"
    for bad in (None, {}, {"price_held": []}, {"price_unchecked": []}, "junk",
                {"price_held": None, "price_unchecked": []}):
        assert cr._watchlist_price_line(bad) is None


def test_the_price_lines_never_move_a_lane(capsys):
    cr._log_price_lines("a line", None, "")
    assert capsys.readouterr().out.count("a line") == 1
    with mock.patch.object(cr, "_log", side_effect=RuntimeError("log down")):
        cr._log_price_lines("x")                                  # never raises


def test_the_zero_pick_explainer_names_a_price_hold():
    src = (ROOT / "cron_runner.py").read_text(encoding="utf-8")
    assert "price sources disagree" in src


# ═════════════════ the wiring (AST) ═════════════════════════════════════════════════
def _calls(tree, name):
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)
            and getattr(n.func, "id", getattr(n.func, "attr", None)) == name]


def _kw(call):
    return {k.arg for k in call.keywords}


def test_the_scan_lane_hands_the_grow_reader_to_the_watchlist_run():
    tree = shared_tree(ROOT / "cron_runner.py")
    calls = _calls(tree, "compute_watchlist_entries")
    assert len(calls) == 1 and "price_reader" in _kw(calls[0])


def test_the_engine_builds_one_reader_per_function_and_the_picks_return_it():
    tree = shared_tree(ROOT / "stock_analyzer" / "headless_alert_engine.py")
    fns = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    mp = fns["compute_morning_picks"]
    assert len(_calls(mp, "_price_reader")) == 1
    bdb = [c for c in _calls(mp, "build_daily_briefing") if "price_check_for" in _kw(c)]
    assert len(bdb) == 1
    wl = fns["compute_watchlist_entries"]
    assert len(_calls(wl, "_price_reader")) == 1                  # the fallback when none is shared
    assert "price_reader" in {a.arg for a in wl.args.args + wl.args.kwonlyargs}


def test_the_engine_never_collapses_the_price_held_list():
    src = (ROOT / "stock_analyzer" / "headless_alert_engine.py").read_text(encoding="utf-8")
    assert 'get("price_held_picks", []) or []' not in src


def test_redeploy_passes_price_check_never_the_reader():
    # XcheckGrowTodaySize C3a: the redeploy headline decides on a caller-supplied
    # `price_dispute_hold.ticker_input` state (`price_check=`); it never holds a reader
    src = (ROOT / "stock_analyzer" / "redeploy_buy_check.py").read_text(encoding="utf-8")
    assert "price_check_for" not in src and "price_check_run" not in src
    assert "price_check=" in src and "check_price_dispute" in src

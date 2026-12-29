"""ClusterWeightUncapped C3: cron parity for the correlated-group cap
(docs/plans/cluster-weight-b-c.md, "C3 DESIGNED").

`group_cap_surfaces.read_for_ctx` builds the cron's read from the same holdings the app reads
(raw `ctx["held_tickers"]`, strict weights, ET today); `compute_morning_picks` builds ONE read per
run, passes it to `build_daily_briefing`, publishes it in `entry_context` and `diag`;
`compute_watchlist_entries` uses the shared read (else its own) and passes it to the advisor; the
cron logs the read every run, names a firm hold, and reddens the lane on an unread read.
No network, no DB; app.py is never imported.
"""
from __future__ import annotations

import ast
import copy
import pathlib
from contextlib import ExitStack
from datetime import date, datetime
from unittest import mock
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

import cron_runner as cr
from stock_analyzer import daily_briefing, gate_ledger
from stock_analyzer import group_cap as gc
from stock_analyzer import group_cap_surfaces as gcs
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import watchlist_advisor as wa
from stock_analyzer.constants import GROUP_CEILING
from tests._ast_cache import shared_tree
from tests.conftest import make_port_df
from tests.test_entry_hold_c4b import _run_intraday, _run_scan
from tests.test_group_cap import MON, _book, _cand_like, _closes, _entry, _rets
from tests.test_trend_hold_a1 import CLEAR_S, HOLD_S
from tests.test_watchlist_entry_cron import FLAT_CTX, _bundle

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
ET = ZoneInfo("America/New_York")
TODAY = MON                       # Mon 2026-12-21: the newest completed session is Fri 12-18
CAP = GROUP_CEILING

# A, B, C share one factor (a group at CAP + 2 percent of the book); D is independent.
W = {"A": 15.0, "B": 12.0, "C": CAP - 25.0, "D": 20.0}
HELD = ["A", "B", "C", "D"]


# ═════════════════ fixtures ═══════════════════════════════════════════════════════════
def _held_data(drop=()):
    data = _book([["A", "B", "C"], ["D"]])
    return {k: v for k, v in data.items() if k not in drop}


def _cron_port():
    """The cron's holdings frame: "Weight (%)" only."""
    return make_port_df([{"ticker": t, "weight": w} for t, w in W.items()])


def _app_port():
    """The app's frame: the same values, plus the "Gate Weight (%)" column."""
    p = _cron_port()
    p["Gate Weight (%)"] = p["Weight (%)"]
    return p


def _ctx(held_data=None, **extra):
    data = _held_data() if held_data is None else held_data
    c = {
        "ok": True, "errors": [], "port_df": _cron_port(), "held_data": data,
        "fragility": None, "spy_6mo": None, "spy_1y": None, "vix": None,
        "holdings_df": pd.DataFrame({"Ticker": HELD}), "held_tickers": list(HELD),
        "port_risk": {"beta": 1.0},
    }
    c.update(extra)
    return c


def _x_df():
    return _cand_like([0])["df"]                       # linked to the A / B / C factor


def _bundles():
    """Candidate bundles by ticker: X, E (an ETF) and Z (overflow) link to the A/B/C factor,
    Y and Z2 are independent."""
    return {"X": _cand_like([0], seed=9000), "Y": _entry(_closes(_rets(77, 200))),
            "E": _cand_like([0], seed=9001), "Z": _cand_like([0], seed=9002),
            "Z2": _entry(_closes(_rets(78, 200)))}


def _pick(t, **kw):
    return {"ticker": t, "price": 10.0, "composite_score": 70, "score": 66, "sector": "Tech",
            "asset_type": "stock", "sizing": {"shares": 3}, **kw}


def _canned_grow():
    return {
        "tone": "bull", "entry_hold": None, "sp500_pct": 0.8,
        "new_picks": [_pick("X"), _pick("Y"), _pick("E", asset_type="etf")],
        "add_positions": [{"ticker": "A", "score": 80, "sector": "Tech", "asset_type": "stock",
                           "sizing": {"shares": 1}}],
        "overflow_picks": [{"ticker": "Z", "composite_score": 75},
                           {"ticker": "Z2", "composite_score": 74}],
    }


def _scanner(tickers=("X", "Y", "Z", "Z2")):
    return pd.DataFrame([{"Ticker": t, "Score": 90.0, "Price": 100.0, "Signal": "Buy",
                          "Sector": "Technology", "RSI": 60.0, "1M Momentum": 5.0,
                          "Trend": "Up"} for t in tickers])


_MARKET = {"tone": "bull", "sp500_pct": 0.8, "nasdaq_pct": 1.0, "leading_sectors": [],
           "tone_available": True, "tone_read_at": datetime(2026, 12, 21, 10, 0, tzinfo=ET)}


def _picks(ctx, *, brief=None, grow=None, trend=CLEAR_S, today=TODAY, etf=True):
    """compute_morning_picks at the I/O boundary. `brief` replaces build_daily_briefing (a spy);
    `grow` replaces `_grow_today` with a canned Grow Today (the real group pass still runs)."""
    bundles = _bundles()
    with ExitStack() as st:
        P = lambda target, *a, **kw: st.enter_context(mock.patch(target, *a, **kw))  # noqa: E731
        P("stock_analyzer.headless_alert_engine._read_market_context", return_value=_MARKET)
        P("stock_analyzer.headless_alert_engine._read_trend_state", return_value=trend)
        P("stock_analyzer.headless_alert_engine.load_bundle",
          side_effect=lambda t, *a, **k: bundles.get(t, {}))
        P("stock_analyzer.data.curate_news_items", return_value=[])
        P("stock_analyzer.macro_calendar.build_macro_calendar", return_value=[])
        if etf:
            P("stock_analyzer.reference_data.resolve_universe_or_none",
              return_value=({"etfs": ["E"]}, date(2026, 12, 1), None))
            P("stock_analyzer.etf_candidates.resolve_etf_candidates",
              return_value=[{"ticker": "E", "kind": "candidate"}])
        if brief is not None:
            P("stock_analyzer.headless_alert_engine.build_daily_briefing", brief)
        if grow is not None:
            P("stock_analyzer.daily_briefing._grow_today",
              side_effect=lambda *a, **k: copy.deepcopy(grow))
        return hae.compute_morning_picks(today, scanner_results=_scanner(), ctx=ctx)


def _spy_brief():
    return mock.MagicMock(return_value={"grow_today": {"tone": "bull", "new_picks": []}})


def _app_brief(read, *, trend=CLEAR_S, grow=None):
    """The app-shaped build_daily_briefing call (same canned Grow Today)."""
    b = _bundles()
    with mock.patch("stock_analyzer.daily_briefing._grow_today",
                    side_effect=lambda *a, **k: copy.deepcopy(grow or _canned_grow())):
        return daily_briefing.build_daily_briefing(
            port_df=_app_port(), alert_list=[], risk_recs=[], news_items=[], macro_events=[],
            held_data=_held_data(), scanner_results=None, portfolio_value=100_000.0,
            today=TODAY, market_context=_MARKET,
            grow_composites={t: b[t] for t in ("X", "Y", "Z", "Z2")},
            etf_candidates=[{"ticker": "E", "bundle": b["E"]}],
            trend_state=trend, group_read=read)["grow_today"]


def _members(grow):
    out = {}
    for k in ("new_picks", "group_held_picks", "group_held_adds", "group_held_other",
              "add_positions", "overflow_picks"):
        out[k] = [(i["ticker"], i.get("check"), i.get("gate_id")) for i in grow.get(k, [])]
    return out


def _app_read(held_data=None):
    return gc.read(_held_data() if held_data is None else held_data, list(HELD),
                   gcs.strict_weights(_app_port()), TODAY)


# ═════════════════ (a) read parity ════════════════════════════════════════════════════
def test_cron_read_equals_the_apps_read_and_decides_the_same():
    brief = _spy_brief()
    out = _picks(_ctx(), brief=brief)
    cron = brief.call_args.kwargs["group_read"]
    app = _app_read()
    assert cron["state"] == "ok"
    assert gc.signature(cron) == gc.signature(app)
    assert out["entry_context"]["group_read"] is cron
    b = _bundles()
    for t, held, cand in (("X", False, b["X"]), ("Y", False, b["Y"]), ("A", True, None)):
        dc = gcs.decide_for(cron, t, cand)
        da = gcs.decide_for(app, t, cand)
        assert (dc["decision"], dc["check"], dc["lo"]) == (da["decision"], da["check"], da["lo"])
        assert (gc._record({"ticker": t}, dc, CAP)["gate_id"]
                == gc._record({"ticker": t}, da, CAP)["gate_id"])
    assert gcs.decide_for(cron, "X", b["X"])["decision"] == gc.HELD
    assert gcs.decide_for(cron, "Y", b["Y"])["decision"] == gc.CLEAR


def test_a_held_name_with_no_bundle_makes_both_reads_unread_with_the_same_reason():
    data = _held_data(drop=("D",))
    brief = _spy_brief()
    _picks(_ctx(held_data=data), brief=brief)
    cron = brief.call_args.kwargs["group_read"]
    app = _app_read(data)
    assert cron["state"] == app["state"] == "unread"
    assert cron["reason"] == app["reason"] and "D" in cron["reason"]


# ═════════════════ (b) bucket parity through the real build_daily_briefing ═════════════
def test_grow_today_buckets_match_between_the_app_call_and_the_cron():
    grow = _canned_grow()
    app_g = _app_brief(_app_read(), grow=grow)
    out = _picks(_ctx(), grow=grow)
    cron_g = out["grow"]
    assert _members(cron_g) == _members(app_g)
    m = _members(cron_g)
    assert [t for t, _c, _g in m["new_picks"]] == ["Y"]
    assert {t for t, _c, _g in m["group_held_picks"]} == {"X", "E"}
    assert all(c == gc.CHECK_GROUP and g == gc.GROW_GATE_ID for _t, c, g in m["group_held_picks"])
    assert m["group_held_adds"] == [("A", gc.CHECK_GROUP, gc.GROW_GATE_ID)]
    assert m["group_held_other"] == [("Z", gc.CHECK_GROUP, None)]
    assert [t for t, _c, _g in m["overflow_picks"]] == ["Z2"]
    assert [p["ticker"] for p in out["picks"]] == ["Y"]          # X never reaches the email set


def test_a_firm_hold_writes_a_cron_sourced_g39g_row_and_y_stays_a_pick():
    out = _picks(_ctx(), grow=_canned_grow())
    rows = gate_ledger.build_suppression_rows(out["grow"], rec_date=TODAY, source="cron",
                                              tone="bull")
    g39 = [r for r in rows if r["gate_id"] == gc.GROW_GATE_ID]
    assert {r["ticker"] for r in g39} == {"X", "E", "A"}      # Z is overflow: never ledgered
    assert all(r["source"] == "cron" for r in g39)
    assert "Y" not in {r["ticker"] for r in rows}
    assert [p["ticker"] for p in out["picks"]] == ["Y"]


def test_diag_carries_the_read_and_the_held_counts():
    out = _picks(_ctx(), grow=_canned_grow())
    d = out["diag"]
    assert d["group_cap"]["state"] == "ok" and d["group_cap"]["as_of"] == "2026-12-18"
    assert d["group_cap"]["reason"] is None
    assert d["group_held"] == 4 and d["group_nodecision"] == 0     # X, E, A (firm) + Z overflow


# ═════════════════ unread read on a buying day ═════════════════════════════════════════
def _unread_ctx():
    return _ctx(held_data=_held_data(drop=("D",)))


def test_an_unread_read_holds_every_buy_and_writes_no_group_row():
    out = _picks(_unread_ctx(), grow=_canned_grow())
    assert out["picks"] == []
    assert out["diag"]["group_cap"]["state"] == "unread"
    assert "D" in out["diag"]["group_cap"]["reason"]
    g = out["grow"]
    assert {p["ticker"] for p in g["group_held_picks"]} == {"X", "Y", "E"}
    assert all(p["check"] == gc.CHECK_GROUP_UNREAD for p in g["group_held_picks"])
    assert g["new_picks"] == [] and g["add_positions"] == []
    rows = gate_ledger.build_suppression_rows(g, rec_date=TODAY, source="cron", tone="bull")
    assert not [r for r in rows if r["gate_id"] in (gc.GROW_GATE_ID, gc.WATCH_GATE_ID)]
    assert out["diag"]["group_nodecision"] >= 3 and out["diag"]["group_held"] == 0


def test_an_unread_read_reddens_the_lane_and_the_zero_pick_line_says_why(monkeypatch, capsys):
    out = _picks(_unread_ctx(), grow=_canned_grow())
    rc, emails, notified = _run_scan(monkeypatch, out["diag"], out["entry_context"])
    text = capsys.readouterr().out
    assert rc == 1 and "morning-action" not in emails
    assert "GROUP UNREAD" in text and "no group decision" in text
    assert any(f.startswith("group_unread:") for f in notified[0][1])
    assert "entry group cap: state=unread reason=" in text


def test_the_failure_line_is_present_for_an_unread_read():
    out = _picks(_unread_ctx(), grow=_canned_grow())
    line = gcs.failure_line(out, None)
    assert line.startswith("group_unread: the correlated-group check couldn't run (")
    assert line.endswith(") — no buy-list, intraday pick or Watchlist Enter Now this run")
    assert "D" in line


# ═════════════════ trend-held day ═════════════════════════════════════════════════════
def test_a_trend_held_day_writes_the_same_rows_with_and_without_the_group_read():
    grow = _canned_grow()
    with_read = _picks(_ctx(), grow=grow, trend=HOLD_S)
    without = _app_brief(None, trend=HOLD_S, grow=grow)
    r_with = gate_ledger.build_suppression_rows(with_read["grow"], rec_date=TODAY, source="cron",
                                                tone="bull")
    r_without = gate_ledger.build_suppression_rows(without, rec_date=TODAY, source="cron",
                                                   tone="bull")
    strip = lambda rows: [{k: v for k, v in r.items() if k != "source"} for r in rows]  # noqa: E731
    assert strip(r_with) == strip(r_without)
    assert any(r["gate_id"] == "G-37g" for r in r_with)
    assert not [r for r in r_with if r["gate_id"] in (gc.GROW_GATE_ID, gc.WATCH_GATE_ID)]
    assert with_read["grow"]["group_held_picks"] == []
    # the read is still logged, and an unread read still reddens the lane on a held day
    assert gcs.log_line(with_read["entry_context"]["group_read"]).startswith(
        "entry group cap: state=ok")
    held_unread = _picks(_unread_ctx(), grow=grow, trend=HOLD_S)
    assert gcs.failure_line(held_unread, None) is not None


# ═════════════════ ctx cases ══════════════════════════════════════════════════════════
def test_no_holdings_is_not_applicable_and_any_other_not_ok_ctx_is_unread():
    assert gcs.read_for_ctx({"ok": False, "reason": "no_holdings", "errors": ["no holdings"]},
                            TODAY) == {"state": "not_applicable"}
    for ctx in ({"ok": False, "reason": "db_unavailable", "errors": ["x"]},
                {"ok": False, "reason": "no_bundles"}, {"ok": False}):
        r = gcs.read_for_ctx(ctx, TODAY)
        assert r["state"] == "unread" and r["reason"] == "the holdings couldn't be loaded"
    for bad in (None, "x", 3, [1]):
        r = gcs.read_for_ctx(bad, TODAY)
        assert r == {"state": "unread", "reason": "the holdings couldn't be read"}


def test_read_for_ctx_never_raises_and_reads_unread_on_an_exception(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(gc, "read", boom)
    assert gcs.read_for_ctx(_ctx(), TODAY)["state"] == "unread"


def test_a_ctx_without_held_tickers_is_unread_never_clear():
    c = _ctx()
    del c["held_tickers"]
    assert gcs.read_for_ctx(c, TODAY)["state"] == "unread"


def test_held_tickers_come_from_the_raw_list_not_from_the_bundles():
    seen = {}

    def spy(held_data, held_tickers, weights, today, **kw):
        seen["tickers"] = held_tickers
        return {"state": "not_applicable"}
    with mock.patch.object(gc, "read", spy):
        gcs.read_for_ctx(_ctx(held_data=_held_data(drop=("D",))), TODAY)
    assert seen["tickers"] == HELD


# ═════════════════ time-context matrix ════════════════════════════════════════════════
@pytest.mark.parametrize("today,newest", [
    (date(2026, 12, 19), "2026-12-18"),      # Saturday: Friday's bar
    (date(2026, 12, 25), "2026-12-24"),      # the Christmas holiday: Thursday's bar
    (date(2027, 3, 15), "2027-03-12"),       # Monday after the DST change
])
def test_the_run_date_reaches_the_read_unchanged(today, newest):
    captured = []
    real = gc.read

    def rec(held_data, held_tickers, weights, t, **kw):
        captured.append(t)
        return real(held_data, held_tickers, weights, t, **kw)
    brief = _spy_brief()
    with mock.patch.object(gc, "read", rec):
        _picks(_ctx(), brief=brief, today=today)
    assert captured == [today]
    assert brief.call_args.kwargs["group_read"]["sessions"][0] == newest


# ═════════════════ the build failure return and the early returns ══════════════════════
def test_the_brief_failure_return_still_carries_the_group_read():
    brief = mock.MagicMock(side_effect=RuntimeError("boom"))
    out = _picks(_ctx(), brief=brief)
    assert out["picks"] == []
    assert out["entry_context"]["group_read"]["state"] == "ok"


def test_the_early_returns_are_unchanged():
    assert hae.compute_morning_picks(TODAY, scanner_results=None)["errors"] == [
        "no scanner results"]
    out = hae.compute_morning_picks(TODAY, scanner_results=_scanner(),
                                    ctx={"ok": False, "errors": ["x"], "reason": "db_unavailable"})
    assert out["picks"] == [] and "diag" not in out and "entry_context" not in out


# ═════════════════ (c) Watchlist card parity ══════════════════════════════════════════
def _wle(entry_context, *, ctx=None, held=HELD, watchlist=("X",), data_drop=()):
    # B3 (entry timing C1): the wired price-stretch check reads High / Low too; the bundle's
    # price (100) sits below this frame's average, so the stretch is negative and clears
    _df = _x_df()
    _df = _df.assign(High=_df["Close"] * 1.01, Low=_df["Close"] * 0.99)
    bundle = _bundle(df=_df)
    holdings = pd.DataFrame({"Ticker": list(held)})
    with ExitStack() as st:
        P = lambda target, **kw: st.enter_context(  # noqa: E731
            mock.patch(f"stock_analyzer.headless_alert_engine.{target}", **kw))
        P("db.load_watchlist_or_none", return_value=list(watchlist))
        P("db.load_holdings_or_none", return_value=holdings)
        P("fetch_risk_free_rate", return_value=0.045)
        P("fetch_spy", return_value=None)
        P("load_bundle", return_value=bundle)
        P("db.load_exit_signals_or_none", return_value=pd.DataFrame())
        P("db.load_trades_or_none", return_value=pd.DataFrame())
        P("db.load_recommendations_or_none", return_value=pd.DataFrame())
        P("db.load_budget_allocations_or_none", side_effect=lambda day: {})   # D-B reads the prior day's allocations
        P("db.save_recommendations", return_value={"error": None})
        P("is_trading_day", return_value=True)
        P("db.load_gate_holds_on_day_or_none", return_value={})
        P("_live_entry_context", side_effect=lambda today, port_df: FLAT_CTX)
        return hae.compute_watchlist_entries(
            TODAY, watchlist=list(watchlist), ctx=ctx if ctx is not None else _ctx(),
            entry_context=entry_context), bundle


def _ec(read=None, **kw):
    ec = {**FLAT_CTX, "trend_state": CLEAR_S}
    if read is not None:
        ec["group_read"] = read
    ec.update(kw)
    return ec


def test_the_watchlist_card_matches_the_apps_card_for_a_held_name():
    app_read = _app_read()
    r, bundle = _wle(_ec(read=gc.read(_held_data(), HELD, gcs.strict_weights(_cron_port()),
                                      TODAY)))
    app = wa.build_watchlist_recommendation("X", bundle, group_read=app_read)
    card = [c for c in r["gate_ledger_rows"] if c["ticker"] == "X"]
    assert r["entries"] == []                                   # X is not announced
    assert app["action"] == "NEAR_ENTRY" and app["suppression_kind"] == gc.CHECK_GROUP
    assert [c["gate_id"] for c in card] == [gc.WATCH_GATE_ID]
    assert card[0]["source"] == "cron"
    assert card[0]["gate_value"] == app["gate_value"]
    assert card[0]["gate_threshold"] == app["gate_threshold"] == CAP
    assert r["group_cap"] == {"state": "ok", "reason": None, "source": "shared"}
    assert r["group_held"] == ["X"]


def test_the_watchlist_lane_builds_its_own_read_when_the_context_has_none():
    r, _ = _wle(_ec())
    assert r["group_cap"]["source"] == "own" and r["group_cap"]["state"] == "ok"
    assert r["entries"] == [] and r["group_held"] == ["X"]


def test_a_non_dict_group_read_in_the_context_is_ignored_and_rebuilt():
    r, _ = _wle(_ec(read="junk"))
    assert r["group_cap"]["source"] == "own" and r["group_cap"]["state"] == "ok"


def test_an_unread_read_holds_the_watchlist_name_with_no_ledger_row():
    r, _ = _wle(_ec(), ctx=_unread_ctx())
    assert r["entries"] == []
    assert r["group_cap"]["state"] == "unread" and "D" in r["group_cap"]["reason"]
    assert r["group_held"] == []
    assert [c for c in r["gate_ledger_rows"] if c["gate_id"] == gc.WATCH_GATE_ID] == []
    assert r["checks_held"][gc.CHECK_GROUP_UNREAD] == ["X"]
    assert r["checks_held"][gc.CHECK_GROUP_UNMEASURED] == []
    line = cr._watchlist_checks_held_line(r)
    assert "group_unread: X" in line
    assert gcs.failure_line({"diag": {"group_cap": {"state": "ok"}}}, r).startswith(
        "group_unread:")


def test_an_empty_book_is_not_applicable_and_the_watchlist_flows():
    r, _ = _wle(_ec(), ctx={"ok": False, "reason": "no_holdings", "errors": ["no holdings"]},
                held=())
    assert r["group_cap"]["state"] == "not_applicable"
    assert [e["ticker"] for e in r["entries"]] == ["X"]


def test_any_other_unreadable_book_holds_the_watchlist():
    r, _ = _wle(_ec(), ctx={"ok": False, "reason": "db_unavailable", "errors": ["x"]})
    assert r["group_cap"]["state"] == "unread" and r["entries"] == []


def test_a_held_name_is_not_listed_as_held_by_the_cap():
    # A is held (an add); a firm group makes the card NEAR_ENTRY but it is not a held-out buy
    r, _ = _wle(_ec(), watchlist=("A",))
    assert r["group_held"] == []


# ═════════════════ _group_held_card fails closed ══════════════════════════════════════
def _card_args():
    return ("X", {}, {"state": "ok", "cap": CAP}, 80.0, "Strong Buy", 100.0, 95.0, 100.0,
            90.0, 3.0, None, True)


@pytest.mark.parametrize("bad", [None, "held", 3, [], {"decision": "weird"}, {}])
def test_a_malformed_decision_is_an_unread_card_never_none(bad):
    with mock.patch.object(gcs, "decide_for", return_value=bad):
        card = wa._group_held_card(*_card_args())
    assert card is not None and card["action"] == "NEAR_ENTRY"
    assert card["suppression_kind"] == gc.CHECK_GROUP_UNREAD
    assert card["gate_value"] is None and card["gate_threshold"] is None


def test_only_an_explicit_clear_returns_none():
    with mock.patch.object(gcs, "decide_for", return_value={"decision": gc.CLEAR}):
        assert wa._group_held_card(*_card_args()) is None


@pytest.mark.parametrize("d", [
    {"decision": gc.UNREAD, "check": "weird"},
    {"decision": gc.NO_DECISION, "check": "weird"},
    {"decision": gc.HELD, "check": "weird", "lo": CAP + 1.0},
    {"decision": gc.HELD, "check": gc.CHECK_GROUP_UNMEASURED, "lo": CAP + 1.0},
])
def test_an_unknown_or_mismatched_check_is_counted_as_unread_and_never_ledgered(d):
    # Review finding 6: an unknown check is the unread hold (so checks_held counts it), and only
    # a HELD decision with its own check is a firm hold with a gate value.
    with mock.patch.object(gcs, "decide_for", return_value=d):
        card = wa._group_held_card(*_card_args())
    assert card is not None and card["action"] == "NEAR_ENTRY"
    if d["check"] == "weird":
        assert card["suppression_kind"] == gc.CHECK_GROUP_UNREAD
    assert card["gate_value"] is None and card["gate_threshold"] is None


def test_a_firm_hold_with_its_own_check_carries_the_gate_value():
    d = {"decision": gc.HELD, "check": gc.CHECK_GROUP, "lo": CAP + 1.0}
    with mock.patch.object(gcs, "decide_for", return_value=d):
        card = wa._group_held_card(*_card_args())
    assert card["suppression_kind"] == gc.CHECK_GROUP and card["gate_value"] == CAP + 1.0


# ═════════════════ log builders ═══════════════════════════════════════════════════════
_OK = {
    "state": "ok", "as_of": "2026-12-18", "cap": CAP,
    "components": [
        {"tickers": ["A", "B", "C"], "lo": CAP + 2.0},
        {"tickers": ["D"], "lo": 20.0},
        {"tickers": ["E", "F"], "lo": 12.5},
        {"tickers": ["G", "H"], "lo": None},
    ],
    "groups": [0, 2, 3],
    "unmeasured": [{"ticker": "N", "reason": "short_history", "n_returns": 12, "weight": 1.0}],
}


def test_log_line_ok_names_each_group_against_the_cap():
    assert gcs.log_line(_OK) == (
        f"entry group cap: state=ok as_of=2026-12-18 cap={CAP:g}% "
        f"groups=A+B+C {CAP + 2.0:.1f}% at_cap; E+F 12.5% under_cap; G+H weight_unknown "
        "unmeasured=N (short_history, 12 returns)")


def test_log_line_at_exactly_the_cap_is_at_cap():
    r = {**_OK, "components": [{"tickers": ["A", "B"], "lo": CAP}], "groups": [0],
         "unmeasured": []}
    assert gcs.log_line(r) == (f"entry group cap: state=ok as_of=2026-12-18 cap={CAP:g}% "
                               f"groups=A+B {CAP:.1f}% at_cap unmeasured=none")


def test_log_line_with_no_groups_and_one_return():
    r = {**_OK, "components": [{"tickers": ["A"], "lo": 5.0}], "groups": [],
         "unmeasured": [{"ticker": "N", "reason": "flat", "n_returns": 1, "weight": 1.0}]}
    assert gcs.log_line(r) == (f"entry group cap: state=ok as_of=2026-12-18 cap={CAP:g}% "
                               "groups=none unmeasured=N (flat, 1 return)")


def test_log_line_unread_and_not_applicable():
    assert gcs.log_line({"state": "unread", "reason": "price data didn't load for D"}) == (
        "entry group cap: state=unread reason=price data didn't load for D")
    assert gcs.log_line({"state": "not_applicable"}) == "entry group cap: state=not_applicable"
    assert gcs.log_line(None) == "entry group cap: state=unread reason=the group check didn't complete"
    assert gcs.log_line({"state": "ok"}).startswith("entry group cap: state=ok")


@pytest.mark.parametrize("read", [_OK, {"state": "unread", "reason": "r"},
                                  {"state": "not_applicable"}, None, "x", {"state": "ok"}])
def test_log_line_never_raises_and_has_no_markup(read):
    s = gcs.log_line(read)
    assert isinstance(s, str) and "$" not in s and "**" not in s and "\n" not in s


def _item(t, check):
    return {"ticker": t, "check": check}


def test_held_line_counts_each_bucket_by_kind():
    g = {"group_held_picks": [_item("X", gc.CHECK_GROUP), _item("Y", gc.CHECK_GROUP),
                              _item("W", gc.CHECK_GROUP_UNMEASURED)],
         "group_held_adds": [_item("A", gc.CHECK_GROUP)],
         "group_held_other": [_item("Z", gc.CHECK_GROUP)]}
    assert gcs.held_line(g) == ("entry group cap held: picks 2 (group), 1 (no decision); "
                                "adds 1 (group); overflow 1 (group)")
    assert gcs.held_counts(g) == {"held": 4, "nodecision": 1}


def test_held_line_is_none_when_every_bucket_is_empty_or_absent():
    assert gcs.held_line({"group_held_picks": [], "group_held_adds": [],
                          "group_held_other": []}) is None
    assert gcs.held_line({}) is None and gcs.held_line(None) is None
    assert gcs.held_counts(None) == {"held": 0, "nodecision": 0}
    assert gcs.held_counts({"group_held_picks": "x"}) == {"held": 0, "nodecision": 0}


def test_held_line_only_names_the_non_empty_parts():
    g = {"group_held_picks": [_item("X", gc.CHECK_GROUP_UNREAD)]}
    assert gcs.held_line(g) == "entry group cap held: picks 1 (no decision)"


def test_failure_line_text_and_sides():
    unread = {"state": "unread", "reason": "price data didn't load for D"}
    want = ("group_unread: the correlated-group check couldn't run (price data didn't load for "
            "D) — no buy-list, intraday pick or Watchlist Enter Now this run")
    assert gcs.failure_line({"diag": {"group_cap": unread}}, None) == want
    assert gcs.failure_line({"diag": {"group_cap": {"state": "ok"}}},
                            {"group_cap": unread}) == want
    assert gcs.failure_line({"diag": {"group_cap": {"state": "unread"}}}, None) == (
        "group_unread: the correlated-group check couldn't run (the group check didn't complete)"
        " — no buy-list, intraday pick or Watchlist Enter Now this run")


def test_failure_line_falls_back_to_the_entry_context_read_when_the_brief_failed():
    # Review finding 1: a brief-build failure returns no diag, but its entry_context still
    # carries the run's read (the macro precedent), so an unread read still reddens the lane.
    unread = {"state": "unread", "reason": "price data didn't load for D"}
    want = ("group_unread: the correlated-group check couldn't run (price data didn't load for "
            "D) — no buy-list, intraday pick or Watchlist Enter Now this run")
    assert gcs.failure_line({"picks": [], "entry_context": {"group_read": unread}}, None) == want
    assert gcs.failure_line({"entry_context": {"group_read": {"state": "ok"}}}, None) is None
    assert gcs.failure_line({"entry_context": {"group_read": None}}, None) is None
    assert gcs.failure_line({"entry_context": "x"}, None) is None


@pytest.mark.parametrize("payload,wle", [
    (None, None), ({}, {}), ({"diag": None}, None), ({"diag": {"group_cap": None}}, {"group_cap": 3}),
    ({"diag": {"group_cap": {"state": "ok"}}}, {"group_cap": {"state": "ok"}}),
    ({"diag": {"group_cap": {"state": "not_applicable"}}}, None),
    ({"diag": {"group_cap": {"state": "unmeasured"}}}, None), ("x", "y"),
])
def test_failure_line_is_none_unless_a_side_is_unread(payload, wle):
    assert gcs.failure_line(payload, wle) is None


# ═════════════════ the cron wiring ═════════════════════════════════════════════════════
_GROUP_OK = {"state": "ok", "as_of": "2026-12-18", "cap": CAP,
             "components": [{"tickers": ["A", "B"], "lo": CAP + 1.0}], "groups": [0],
             "unmeasured": []}


def test_the_scan_logs_the_read_every_run_and_a_clean_run_stays_green(monkeypatch, capsys):
    diag = {"tone": "flat", "sp500_pct": 0.1, "bar": 78, "entry_hold": None,
            "group_cap": {"state": "ok", "reason": None, "as_of": "2026-12-18"},
            "group_held": 2, "group_nodecision": 1}
    rc, _, notified = _run_scan(monkeypatch, diag, {"group_read": _GROUP_OK})
    text = capsys.readouterr().out
    assert rc == 0 and notified == []
    assert "entry group cap: state=ok as_of=2026-12-18" in text
    assert "A+B" in text and "at_cap" in text
    assert "2 correlated-group cap" in text and "1 no group decision" in text


def test_the_intraday_lane_logs_the_read_and_reddens_on_an_unread_one(monkeypatch, capsys):
    unread = {"state": "unread", "reason": "price data didn't load for D"}
    diag = {"entry_hold": None, "group_cap": unread}
    rc, emails, notified = _run_intraday(monkeypatch, diag, {"group_read": unread})
    text = capsys.readouterr().out
    assert "entry group cap: state=unread reason=price data didn't load for D" in text
    assert "GROUP UNREAD" in text
    assert rc == 1 and emails == {} and notified[0][0] == "intraday"
    assert any(f.startswith("group_unread:") for f in notified[0][1])


def test_the_intraday_lane_reddens_on_an_unread_read_when_the_brief_build_failed(
        monkeypatch, capsys):
    unread = {"state": "unread", "reason": "price data didn't load for D"}
    rc, emails, notified = _run_intraday(monkeypatch, None, {"group_read": unread})
    assert "GROUP UNREAD" in capsys.readouterr().out
    assert rc == 1 and notified[0][0] == "intraday"
    assert any(f.startswith("group_unread:") for f in notified[0][1])


def test_the_intraday_lane_stays_green_on_a_clean_read(monkeypatch, capsys):
    rc, _, notified = _run_intraday(
        monkeypatch, {"entry_hold": None, "group_cap": {"state": "ok"}},
        {"group_read": _GROUP_OK})
    assert "entry group cap: state=ok" in capsys.readouterr().out
    assert rc == 0 and notified == []


def test_a_payload_with_no_read_logs_nothing_and_never_fails(monkeypatch, capsys):
    rc, _, notified = _run_intraday(monkeypatch, {"entry_hold": None})
    assert "entry group cap" not in capsys.readouterr().out
    assert rc == 0 and notified == []


def test_the_watchlist_group_lines_name_firm_holds_and_a_private_read():
    lines = cr._watchlist_group_lines({"group_held": ["X", "Q"],
                                       "group_cap": {"state": "ok", "reason": None,
                                                     "source": "own"}})
    assert lines == [
        "watchlist: 2 held by the correlated-group cap (X, Q)",
        "watchlist group cap: source=own state=ok reason=n/a"]
    assert cr._watchlist_group_lines({"group_held": [], "group_cap": {
        "state": "ok", "reason": None, "source": "shared"}}) == []
    assert cr._watchlist_group_lines(None) == [] and cr._watchlist_group_lines({}) == []


def test_the_checks_held_line_names_the_two_group_kinds():
    line = cr._watchlist_checks_held_line({"checks_held": {
        gc.CHECK_GROUP_UNREAD: ["AAA"], gc.CHECK_GROUP_UNMEASURED: ["BBB"]}})
    assert line == ("watchlist: 2 held, a check couldn't run "
                    "(group_unread: AAA; group_unmeasured: BBB)")


# ═════════════════ AST: both ends ═════════════════════════════════════════════════════
def _calls(tree, name):
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)
            and ((isinstance(n.func, ast.Name) and n.func.id == name)
                 or (isinstance(n.func, ast.Attribute) and n.func.attr == name))]


def _fn(tree, name):
    return next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)


def test_the_cron_passes_group_read_at_both_calls():
    tree = shared_tree(ROOT / "stock_analyzer" / "headless_alert_engine.py")
    # BuyWindowSplit Part 2 C1a: the Watchlist call is `watchlist_card.build_card`, which passes
    # the read on to `build_watchlist_recommendation` (one call, in watchlist_card.py).
    for name in ("build_daily_briefing", "build_card"):
        calls = [c for c in _calls(tree, name)
                 if name != "build_card" or ast.unparse(c.func) == "watchlist_card.build_card"]
        assert len(calls) == 1, name
        assert "group_read" in {k.arg for k in calls[0].keywords}, name
    inner = _calls(shared_tree(ROOT / "stock_analyzer" / "watchlist_card.py"),
                   "build_watchlist_recommendation")
    assert len(inner) == 1 and "group_read" in {k.arg for k in inner[0].keywords}


def test_read_for_ctx_reads_the_raw_holdings_list():
    tree = shared_tree(ROOT / "stock_analyzer" / "group_cap_surfaces.py")
    src = ast.unparse(_fn(tree, "read_for_ctx"))
    assert "ctx.get('held_tickers')" in src and "ctx.get('held_data')" in src
    assert "held_data.keys" not in src and "held_data)" not in src.replace("ctx.get('held_data')", "")
    assert "strict_weights(ctx.get('port_df'))" in src


def test_both_morning_picks_returns_carry_group_read_in_the_entry_context():
    tree = shared_tree(ROOT / "stock_analyzer" / "headless_alert_engine.py")
    fn = _fn(tree, "compute_morning_picks")
    ecs = [d for d in ast.walk(fn) if isinstance(d, ast.Dict)
           and {k.value for k in d.keys if isinstance(k, ast.Constant)}
           >= {"market_context", "macro_events", "trend_state"}]
    assert len(ecs) == 2
    for d in ecs:
        assert "group_read" in {k.value for k in d.keys if isinstance(k, ast.Constant)}


def test_the_read_is_built_once_right_after_the_trend_read():
    src = (ROOT / "stock_analyzer" / "headless_alert_engine.py").read_text(encoding="utf-8")
    i = src.index("trend_state = _read_trend_state()")
    j = src.index("group_cap_surfaces.read_for_ctx(ctx, today)", i)
    assert j - i < 1200
    fn = _fn(shared_tree(ROOT / "stock_analyzer" / "headless_alert_engine.py"),
             "compute_morning_picks")
    assert len(_calls(fn, "read_for_ctx")) == 1


def test_the_cron_failure_lines_are_wired_into_both_lanes():
    src = (ROOT / "cron_runner.py").read_text(encoding="utf-8")
    assert "group_cap_surfaces.failure_line(payload, _wle_payload)" in src
    assert "failures.append(_group_fail)" in src
    assert "group_cap_surfaces.failure_line(payload, None)" in src
    assert "_id_failures.append(_id_group_fail)" in src
    assert src.index("failures.append(_trend_fail)") < src.index("failures.append(_group_fail)")


def test_the_cron_module_compares_nothing_against_a_group_constant():
    src = (ROOT / "cron_runner.py").read_text(encoding="utf-8")
    assert "GROUP_CEILING" not in src


def test_the_old_not_wired_pins_are_gone():
    tree = shared_tree(ROOT / "stock_analyzer" / "daily_briefing.py")
    assert "the cron until C3" not in ast.get_docstring(_fn(tree, "build_daily_briefing"))
    wsrc = (ROOT / "stock_analyzer" / "watchlist_advisor.py").read_text(encoding="utf-8")
    assert "passes nothing until C3" not in wsrc

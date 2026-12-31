"""WatchlistHeldSetIgnoresBroker B1+B2 wiring (spec c:/tmp/planner_1230/whsib_spec_v3.md tests 16-27,
v3.1 D6 / D7, v3.2 A1): the engine's two held sites (`compute_morning_picks`,
`compute_watchlist_entries`), the protective email's F-323 verdict, Grow Today's `held_extra` /
`held_unread`, the email footer, the cron wiring and the morning-email guard. The pure module is
tests/test_broker_held.py. No network, no DB."""
import ast
import pathlib
from datetime import date, datetime
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

import cron_runner as cr
from stock_analyzer import broker_held as bh
from stock_analyzer import broker_qty_check as bq
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import morning_email as me
from stock_analyzer import notify, watchlist_lane, watchlist_lane_checks
from stock_analyzer.broker_frame import BROKER_CASH_NOTE
from tests import test_cron_daily_budget as _bud
from tests import test_grow_today_golden as golden
from tests.test_entry_hold_c4b import _scn  # noqa: F401  (golden scenario used by the Grow tests)
from tests.test_sold_today_leak_b1 import _OPEN_READ, _PICK_LISTS, _gt, _read, _scn as _grow_scn
from tests.test_watchlist_entries_headless import (  # noqa: F401  (the autouse network guard)
    _count_network_reads, _holdings_df, _run_watchlist_entries, _wl_card,
)

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
TODAY = date(2026, 12, 29)                 # Tuesday
SNAP_AT = "2026-12-29T16:15:00+00:00"       # Tue 11:15 ET (EST)
MAIN = "stock_analyzer.headless_alert_engine"
CASH = {"cash_balance": 100.0, "note": BROKER_CASH_NOTE, "updated_at": SNAP_AT,
        "broker_as_of": "2026-12-28T14:00:00+00:00"}


def _snapshot(positions, captured_at=SNAP_AT):
    return {"positions": positions, "captured_at": captured_at, "all_accounts_ok": True}


def _src(path):
    return (ROOT / path).read_text(encoding="utf-8")


def _fn_src(path, name):
    tree = ast.parse(_src(path))
    for n in ast.walk(tree):
        if isinstance(n, ast.FunctionDef) and n.name == name:
            return ast.get_source_segment(_src(path), n)
    raise AssertionError(name)


# ═════════════════════ Grow Today (test 23) ═══════════════════════════════════
def _tickers(g, key="new_picks"):
    return [p["ticker"] for p in g[key]]


def test_23_none_none_is_byte_identical_and_held_extra_excludes_curated_and_movers():
    base = _gt(_grow_scn(), _read(_OPEN_READ))
    assert _gt(_grow_scn(), _read(_OPEN_READ), held_extra=None, held_unread=None) == base
    picks = _tickers(base)
    assert "ZENRG" in picks and "ZMOVE" in picks
    g = _gt(_grow_scn(), _read(_OPEN_READ), held_extra={"zenrg", " ZMOVE "})
    assert "ZENRG" not in _tickers(g) and "ZMOVE" not in _tickers(g)
    assert _tickers(g) == [t for t in picks if t not in ("ZENRG", "ZMOVE")]
    # adds (the held book) are unchanged
    assert _tickers(g, "add_positions") == _tickers(base, "add_positions")
    # an empty set changes nothing
    assert _gt(_grow_scn(), _read(_OPEN_READ), held_extra=frozenset()) == base


def test_23_held_unread_holds_the_day_after_trades_unread_and_merges_the_open():
    g = _gt(_grow_scn(), _read(_OPEN_READ), held_unread="bad_ticker")
    assert g["entry_hold"]["check"] == "held_unread" and g["entry_hold"]["held_why"] == "bad_ticker"
    for k in _PICK_LISTS:
        assert g[k] == [], k
    assert g["entry_hold"]["banner"].startswith("🔍 No new buy or add today: a holdings row has no readable")
    # trades_unread binds first; macro_unread binds before both
    both = _gt(_grow_scn(), _read(_OPEN_READ), held_unread="holdings_unread", trades_unread=True)
    assert both["entry_hold"]["check"] == "trades_unread"
    macro = _gt(_grow_scn(), _read(_OPEN_READ), held_unread="holdings_unread", macro_unread=True)
    assert macro["entry_hold"]["check"] == "macro_unread"
    # a bear day keeps the bear branch (its G-23 row)
    bear = _gt(_grow_scn(), _read(_OPEN_READ, tone="bear", sp500_pct=-2.0), held_unread="bad_ticker")
    assert bear["entry_hold"] is None and bear["tone"] == "bear"
    # the held-day return has the bear return's keys
    assert set(g) == set(_gt(_grow_scn(), _read(_OPEN_READ, tone="bear", sp500_pct=-2.0)))


# ═════════════════════ compute_morning_picks (tests 17, 20, 21, 22) ═══════════
def _scanner(names):
    return pd.DataFrame({"Ticker": list(names)})


def _picks(*, holdings=(("AAA", 5.0),), snapshot=None, scanner=("N1", "N2"), trades=None,
           trades_read=True, cash=None, conn_row=None, registry=None, snap_exc=None):
    hold = pd.DataFrame([{"Ticker": t, "Shares": s} for t, s in holdings])
    if trades is None:
        trades = pd.DataFrame(columns=["ticker", "action", "shares", "price", "traded_at",
                                       "traded_at_time_kind"])
    ctx = {"ok": True, "errors": [], "port_df": pd.DataFrame({"Ticker": ["AAA"], "Market Value": [1000.0],
                                                           "Price": [200.0]}),
           "held_data": {"AAA": {}}, "fragility": None, "spy_6mo": None, "spy_1y": None, "vix": None,
           "holdings_df": hold, "trades_df": trades, "trades_read": trades_read}
    bdb = MagicMock(return_value={"grow_today": {
        "tone": "bull", "new_picks": [], "sp500_pct": 1.0, "sector_blocked_picks": [],
        "macro_blocked_picks": [], "composite_skipped": [], "composite_unavailable": []}})
    patches = [
        patch(f"{MAIN}._build_context", return_value=ctx),
        patch("stock_analyzer.data.fetch_market_indices", return_value=[]),
        patch(f"{MAIN}.load_bundle", return_value={}),
        patch("stock_analyzer.data.curate_news_items", return_value=[]),
        patch("stock_analyzer.macro_calendar.build_macro_calendar", return_value=[]),
        patch(f"{MAIN}.build_daily_briefing", bdb),
        patch(f"{MAIN}.group_cap_surfaces.read_for_ctx", return_value={"state": "not_applicable"}),
        patch(f"{MAIN}.db.load_broker_position_snapshot", return_value=snapshot,
              side_effect=snap_exc),
        patch(f"{MAIN}.db.load_account_cash_or_none", return_value=cash),
        patch(f"{MAIN}.db.load_latest_broker_connection_status", return_value=conn_row),
        patch("stock_analyzer.reference_data.resolve_universe_or_none",
              return_value=(registry, "2026-01-01", None) if registry else (None, None, "off")),
    ]
    mocks = []
    from contextlib import ExitStack
    with ExitStack() as st:
        for p in patches:
            mocks.append(st.enter_context(p))
        result = hae.compute_morning_picks(TODAY, scanner_results=_scanner(scanner))
    return result, bdb, {"bundle": mocks[2], "snap": mocks[7], "cash": mocks[8], "conn": mocks[9]}


def _loaded(mocks):
    return [c.args[0] for c in mocks["bundle"].call_args_list]


_HOLD_AAA = (("AAA", 5.0),)


def test_20_robinhood_only_name_in_the_pool_is_held_and_named_in_the_footer():
    r, bdb, m = _picks(snapshot=_snapshot({"AAA": 5.0, "N1": 10.0}), cash=CASH)
    assert "N1" not in _loaded(m) and "N2" in _loaded(m)
    assert set(bdb.call_args.kwargs["held_extra"]) == {"AAA", "N1"}
    assert bdb.call_args.kwargs["held_unread"] is None
    hc = r["held_check"]
    assert hc["names"] == ["N1"] and len(hc["lines"]) == 1
    assert hc["lines"][0].startswith("Not a new buy: N1. Robinhood showed 10 shares")
    assert hc["log"].startswith("held for buys: journal 1 + today 0 + Robinhood-only 1 (N1) anchor=capture")


def test_20_a_robinhood_only_name_outside_the_pool_gets_no_line():
    pool = [f"P{i}" for i in range(15)]      # GROW_CANDIDATE_POOL = 12: P14 is outside the pool
    r, bdb, m = _picks(snapshot=_snapshot({"AAA": 5.0, "P14": 3.0}), cash=CASH, scanner=pool)
    assert r["held_check"]["names"] == [] and r["held_check"]["lines"] == []
    assert "P14" in bdb.call_args.kwargs["held_extra"]       # still held, just not mentioned


def test_20_a_robinhood_only_fund_names_itself_and_screens_its_siblings():
    r, bdb, m = _picks(snapshot=_snapshot({"AAA": 5.0, "SPY": 2.0}), cash=CASH,
                       registry={"Broad Market": ["SPY", "VOO"]})
    etf = bdb.call_args.kwargs["etf_candidates"]
    voo = next(c for c in etf if c["ticker"] == "VOO")
    assert voo["kind"] == "held_group" and "SPY" in voo["reason"]
    assert not any(c["ticker"] == "SPY" for c in etf)
    assert r["held_check"]["names"] == ["SPY"]


def test_20_todays_logged_buy_is_held_even_before_any_snapshot_shows_it():
    trades = pd.DataFrame([{"traded_at": "2026-12-29T15:00:00+00:00", "action": "BUY",
                            "ticker": "N1", "shares": 2.0, "price": 10.0,
                            "traded_at_time_kind": "fill"}])
    r, bdb, m = _picks(snapshot=None, trades=trades)
    assert "N1" not in _loaded(m)
    assert set(bdb.call_args.kwargs["held_extra"]) == {"AAA", "N1"}
    assert r["held_check"]["log"] == "Robinhood unread: journal only"


def test_20_an_unread_journal_holds_the_day_and_passes_no_bought_today():
    r, bdb, m = _picks(trades_read=False, trades=pd.DataFrame(), snapshot=_snapshot({"AAA": 5.0}))
    assert bdb.call_args.kwargs["held_unread"] == "trades_unread"
    assert bdb.call_args.kwargs["held_extra"] is None
    assert bdb.call_args.kwargs["trades_unread"] is True


def test_20_a_nan_holdings_ticker_holds_every_entry_and_the_error_names_the_row():
    r, bdb, m = _picks(holdings=(("AAA", 5.0), (float("nan"), 1.0)),
                       snapshot=_snapshot({"AAA": 5.0}), cash=CASH)
    assert bdb.call_args.kwargs["held_unread"] == "bad_ticker"
    assert bdb.call_args.kwargs["held_extra"] is None
    assert any("holdings row 2 has no readable ticker" in e for e in r["errors"])
    assert r["held_check"]["log"] == "held for buys: unread (bad_ticker)"
    # the cron's failure line is the lane's red, keyed on held_check (not on the day's entry_hold)
    assert bh.failure_line(r) == (
        "held_unread: a holdings row has no readable ticker, so the app can't tell which names you "
        "already hold — no buy-list or intraday pick this run")
    assert bh.failure_line({"held_check": {"why": None}, "diag": {"entry_hold": "held_unread"}}) is None
    assert bh.failure_line(None) is None and bh.failure_line({}) is None


def test_f4_a_bear_day_still_reddens_the_lane_on_an_unreadable_held_set():
    # a bear day returns before the held hold, so diag.entry_hold is NOT "held_unread" ...
    r, bdb, m = _picks(holdings=(("AAA", 5.0), (float("nan"), 1.0)),
                       snapshot=_snapshot({"AAA": 5.0}), cash=CASH)
    r["diag"]["entry_hold"] = None
    assert bh.failure_line(r) is not None and r["held_check"]["why"] == "bad_ticker"


def test_f2_a_journal_row_with_no_price_is_its_own_cause_not_journal_unreadable():
    bad = pd.DataFrame([{"traded_at": "2026-12-29T15:00:00+00:00", "action": "BUY", "ticker": "N1",
                         "shares": 2.0, "price": None, "traded_at_time_kind": "fill"}])
    r, bdb, m = _picks(trades=bad, snapshot=_snapshot({"AAA": 5.0}), cash=CASH)
    assert bdb.call_args.kwargs["held_unread"] == "trades_row_unreadable"
    assert bdb.call_args.kwargs["held_extra"] is None
    assert r["held_check"]["why"] == "trades_row_unreadable"
    assert "no readable date, share count or price" in bh.failure_line(r)
    assert "couldn't be read" not in bh.failure_line(r)
    # the Watchlist reports the same cause in its own words
    w = _wl(snapshot=_X_SNAP, cash=CASH, watchlist=("X",), cards={"X": _wl_card("X")}, trades_df=bad)
    assert w["entries"] == [] and w["held_check"]["why"] == "trades_row_unreadable"
    assert bh.watchlist_error("trades_row_unreadable") in w["errors"]
    assert bh.watchlist_error("trades_unread") != bh.watchlist_error("trades_row_unreadable")
    assert bh.watchlist_error("bad_ticker") != bh.watchlist_error("holdings_unread")


def test_17_an_unreadable_snapshot_keeps_the_journal_set_and_says_so_without_reddening():
    for kwargs in ({"snapshot": None}, {"snap_exc": RuntimeError("db down")}):
        r, bdb, m = _picks(**kwargs)
        assert bdb.call_args.kwargs["held_extra"] == frozenset({"AAA"})
        assert bdb.call_args.kwargs["held_unread"] is None
        assert r["held_check"] == {"names": [], "lines": [], "log": "Robinhood unread: journal only",
                                   "why": None}
        assert bh.failure_line(r) is None
        assert r["book_drift"] is None


def test_21_one_snapshot_one_cash_and_one_connection_read_and_the_same_dicts_reach_resolve():
    snap = _snapshot({"AAA": 5.0, "N1": 10.0})
    with patch(f"{MAIN}._effective_capital.resolve", wraps=hae._effective_capital.resolve) as res:
        r, bdb, m = _picks(snapshot=snap, cash=CASH)
    assert m["snap"].call_count == 1 and m["cash"].call_count == 1 and m["conn"].call_count == 1
    assert res.call_args.args[4] is snap                       # the SAME snapshot dict
    assert res.call_args.args[1] is CASH                       # the SAME cash row
    assert r["book_drift"]["state"] == "drift" and r["book_drift"]["anchor_kind"] == "capture"


def test_22_the_engines_held_extra_equals_the_pure_composition():
    snap = _snapshot({"AAA": 5.0, "N1": 10.0})
    r, bdb, m = _picks(snapshot=snap, cash=CASH)
    hold = pd.DataFrame([{"Ticker": "AAA", "Shares": 5.0}])
    st = bh.held_state(snap, hold, None, None, CASH, datetime(2026, 12, 29, 17, 0, tzinfo=bh.pd.Timestamp(0, tz="UTC").tzinfo),
                       25, holding_tickers=["AAA"], bought_today={})
    assert bdb.call_args.kwargs["held_extra"] == st["held"]["held"]


def test_the_picks_engine_sites_call_the_builder_and_the_brief_reads_both_kwargs():
    src = _fn_src("stock_analyzer/headless_alert_engine.py", "compute_morning_picks")
    assert "_build_held_for_buys(" in src and "held_extra=_bh" in src and "held_unread=" in src
    assert "book_drift = _bh[" in src
    wl = _fn_src("stock_analyzer/headless_alert_engine.py", "compute_watchlist_entries")
    assert "_build_held_for_buys(" in wl and "broker_held.held_known(" in wl and "_held_check(" in wl
    helper = _fn_src("stock_analyzer/headless_alert_engine.py", "_build_held_for_buys")
    assert "broker_held.held_state(" in helper and "buys_on_et_day" in helper
    prot = _fn_src("stock_analyzer/headless_alert_engine.py", "compute_protective_alerts")
    assert "broker_held.drift_verdict(" in prot and "broker_sync.decide_drift_banner" not in prot
    gt = _fn_src("stock_analyzer/daily_briefing.py", "_grow_today")
    assert "held_extra" in gt and "held_unread" in gt and "broker_held.grow_hold(" in gt
    bdb = _fn_src("stock_analyzer/daily_briefing.py", "build_daily_briefing")
    assert "held_extra=held_extra" in bdb and "held_unread=held_unread" in bdb


# ═════════════════════ compute_watchlist_entries (tests 16-19, D6, D7) ════════
def _wl(*, snapshot=None, cash=None, conn_row=None, held=(("AAA", 5, 50.0),), **kw):
    rows = [{"Ticker": t, "Shares": s, "Avg Cost ($)": c} for t, s, c in held]
    with patch(f"{MAIN}.db.load_broker_position_snapshot", return_value=snapshot) as snap_m, \
            patch(f"{MAIN}.db.load_account_cash_or_none", return_value=cash) as cash_m, \
            patch(f"{MAIN}.db.load_latest_broker_connection_status", return_value=conn_row) as conn_m:
        r = _run_watchlist_entries(held_rows=rows, today=TODAY, **kw)
    r["_calls"] = (snap_m.call_count, cash_m.call_count, conn_m.call_count)
    return r


_X_SNAP = _snapshot({"AAA": 5.0, "X": 10.0})


def test_16_a_robinhood_only_ready_name_is_not_emailed_and_is_captured_held():
    with patch.object(hae, "_build_held_for_buys", wraps=hae._build_held_for_buys) as builder:
        r = _wl(snapshot=_X_SNAP, cash=CASH, watchlist=("X",), cards={"X": _wl_card("X")})
    # no price read: the Watchlist builds V without a price map (the picks lane's map is its own)
    assert builder.call_count == 1 and builder.call_args.kwargs.get("price_map") is None
    assert r["entries"] == [] and r["reason"] is None
    assert [e["ticker"] for e in (r["still_ready"] or [])] == []
    rows = r["_save_mock"].call_args[0][0]
    assert rows[0]["ticker"] == "X" and rows[0]["already_held"] is True
    assert rows[0]["lane_call"] == "held"
    assert r["held_check"]["names"] == ["X"]
    assert r["held_check"]["lines"][0].startswith("Not a new buy: X. Robinhood showed 10 shares")
    # no G-28 / G-29 row for a held name
    assert not [g for g in r["gate_ledger_rows"] if g.get("ticker") == "X"] \
        if "gate_ledger_rows" in r else True


def test_16_the_same_name_unheld_is_emailed_as_before():
    r = _wl(snapshot=_snapshot({"AAA": 5.0}), cash=CASH, watchlist=("X",), cards={"X": _wl_card("X")})
    assert [e["ticker"] for e in r["entries"]] == ["X"]
    assert r["held_check"]["names"] == [] and r["held_check"]["lines"] == []


def test_16_a_name_ready_yesterday_that_is_now_robinhood_only_is_not_still_ready_d7():
    prior = pd.DataFrame([{"ticker": "X", "rec_type": "enter_now",
                           "rec_date": date(2026, 12, 28).isoformat()}])
    r = _wl(snapshot=_X_SNAP, cash=CASH, watchlist=("X",), cards={"X": _wl_card("X")}, prior_df=prior)
    assert r["entries"] == []
    assert [e["ticker"] for e in (r["still_ready"] or [])] == []
    assert r["held_check"]["names"] == ["X"]


def test_17_an_unreadable_snapshot_emails_the_name_as_today_and_the_lane_is_not_red():
    for snap in (None,):
        r = _wl(snapshot=snap, cash=CASH, watchlist=("X",), cards={"X": _wl_card("X")})
        assert [e["ticker"] for e in r["entries"]] == ["X"]
        assert r["held_check"]["names"] == []
        assert r["held_check"]["log"] == "Robinhood unread: journal only"
        assert watchlist_lane_checks.lane_failures(r, False) == []


def test_18_a_holdings_read_failure_is_still_db_unavailable():
    r = _run_watchlist_entries(holdings_side_effect=RuntimeError("boom"))
    assert r["entries"] is None and r["reason"] == "db_unavailable"


def test_19_a_trades_read_failure_holds_every_name_and_tags_with_holdings_plus_robinhood():
    r = _wl(snapshot=_X_SNAP, cash=CASH, watchlist=("X",), cards={"X": _wl_card("X")},
            trades_df=None)
    assert r["entries"] == []
    rows = r["_save_mock"].call_args[0][0] if r["_save_mock"].called else []
    assert not rows or rows[0]["already_held"] is True        # tags from `held_known`


def test_21_the_watchlist_reads_the_snapshot_and_the_cash_row_once():
    r = _wl(snapshot=_X_SNAP, cash=CASH, watchlist=("X",), cards={"X": _wl_card("X")})
    assert r["_calls"] == (1, 1, 1)


def test_d6_a_nan_holdings_ticker_is_held_unreadable_never_db_unavailable():
    r = _wl(snapshot=None, cash=None, watchlist=("X",), cards={"X": _wl_card("X")},
            held=(("AAA", 5, 50.0), (float("nan"), 1, 1.0)))
    assert r["entries"] is None and r["reason"] == "held_unreadable"
    assert any("a holdings row has no readable ticker" in e for e in r["errors"])
    assert "db_unavailable" not in repr(r)
    assert r["still_ready"] is None and r["held_ready"] is None and r["unbuilt"] is None
    # the cron's state / failure / box / run record for it
    assert me.watchlist_state(r, False) == "held_unreadable"
    assert watchlist_lane.run_state(r, False) == "unchecked"
    (line,) = watchlist_lane_checks.lane_failures(r, False)
    assert "no readable ticker" in line and "database" not in line and "unreachable" not in line


# ═════════════════════ the protective email (B-d, test 24) ═════════════════════
def _protective(trades, holdings, snapshot, *, conn=None, cash=None, rows=None):
    from tests.test_sell_cards_batch3_headless import _FakeDT, _row, TODAY as T0
    ctx = {"ok": True, "errors": [], "port_df": pd.DataFrame(rows or [_row("AAA")]), "held_data": {},
           "fragility": None, "spy_6mo": None, "spy_1y": None, "vix": None,
           "holdings_df": pd.DataFrame([{"Ticker": t, "Shares": s} for t, s in holdings]),
           "trades_df": trades, "trades_read": True}
    with patch(f"{MAIN}.deterioration_signals", return_value=[]), \
            patch("stock_analyzer.exit_advisor.assess_risk_off_derisk", return_value=[]), \
            patch.object(hae.db, "load_broker_position_snapshot", return_value=snapshot), \
            patch.object(hae.db, "load_account_cash_or_none", return_value=cash), \
            patch.object(hae, "_broker_connection_verdict", return_value=conn), \
            patch.object(hae, "datetime", _FakeDT):
        return hae.compute_protective_alerts(T0, ctx=ctx)


def _sell_x(at_utc):
    return pd.DataFrame([{"ticker": "X", "action": "SELL", "shares": 10.0, "price": 10.0,
                          "traded_at": at_utc, "traded_at_time_kind": "fill"}])


def test_24_a_flagged_anchor_removes_the_sold_and_logged_names_line_and_unflagged_keeps_it():
    snap = {"positions": {"AAA": 4.0, "X": 10.0}, "captured_at": "2026-11-30T12:00:00+00:00",
            "all_accounts_ok": True}
    cash = {"cash_balance": 1.0, "note": BROKER_CASH_NOTE, "updated_at": "2026-11-30T12:00:00+00:00",
            "broker_as_of": "2026-11-27T21:00:00+00:00"}
    trades = _sell_x("2026-11-27T22:00:00+00:00")              # after the frozen primary stamp
    flagged = _protective(trades, [("AAA", 4)], snap, conn={"caveat": "stale"}, cash=cash)
    assert flagged["broker_only"] == []
    plain = _protective(trades, [("AAA", 4)], snap, conn=None, cash=cash)
    assert [b["ticker"] for b in plain["broker_only"]] == ["X"]
    assert plain["broker_only"][0]["line"].startswith("⚠️ Not protected: Robinhood showed 10 shares of X")


def test_24_a_prefreeze_mismatch_keeps_its_robinhood_showed_fewer_card_line():
    snap = {"positions": {"X": 8.0}, "captured_at": "2026-11-30T12:00:00+00:00", "all_accounts_ok": True}
    cash = {"cash_balance": 1.0, "note": BROKER_CASH_NOTE, "updated_at": "2026-11-30T12:00:00+00:00",
            "broker_as_of": "2026-11-27T21:00:00+00:00"}
    buy = pd.DataFrame([{"ticker": "X", "action": "BUY", "shares": 5.0, "price": 10.0,
                         "traded_at": "2026-11-27T22:00:00+00:00", "traded_at_time_kind": "fill"}])
    from tests.test_sell_cards_batch3_headless import _row
    r = _protective(buy, [("X", 15)], snap, conn={"caveat": "stale"}, cash=cash,
                    rows=[_row("X", gap=-2.0, shares=15)])
    line = next(a for a in r["alerts"] if a["kind"] == "stop_breach")["broker_line"]
    assert line and "fewer" in line


# ═════════════════════ the footer and the cron wiring (tests 25, 26) ═══════════
def _email_html(**kw):
    pick = {"ticker": "ZZZ", "composite_score": 80.0, "price": 10.0, "sector": "Tech", "reasons": []}
    _s, html = notify.render_intraday_entry_email(
        [{"ticker": "ZZZ", "intraday_drop_pct": -2.0, "current_price": 98.0, "open_price": 100.0,
          "composite_score": 80.0, "sector": "Tech", "stop": 90.0, "stop_distance_pct": 8.0,
          "sizing": {}}], -0.5, "2026-12-29", **kw)
    return _s, html


def test_25_the_footer_renders_only_what_it_is_given_escaped_and_never_the_subject():
    s0, h0 = _email_html()
    s1, h1 = _email_html(held_footer_lines=["Not a new buy: X. Robinhood showed 10 shares <b>"])
    assert s0 == s1 and "Not a new buy: X." not in h0
    assert "Not a new buy: X. Robinhood showed 10 shares &lt;b&gt;" in h1 and "<b>" not in h1.split("Not a new buy")[1][:80]
    assert _email_html(held_footer_lines=[])[1] == h0 and _email_html(held_footer_lines=None)[1] == h0
    assert _email_html(held_footer_lines=[3, "", "  "])[1] == h0


def test_25_cron_collects_footer_lines_in_order_without_duplicates_and_never_raises():
    a = {"held_check": {"lines": ["L1", "L2"]}}
    b = {"held_check": {"lines": ["L2", "L3"]}}
    assert cr._held_footer_lines(a, b) == ["L1", "L2", "L3"]
    assert cr._held_footer_lines(None, {}, {"held_check": None}, {"held_check": {"lines": None}}) == []


def test_25_footer_is_in_no_gate_fingerprint_subject_or_preview():
    scan = _fn_src("cron_runner.py", "_run_scan")
    fp = scan[scan.index("fp = _daily_action_fingerprint("):scan.index("state = _dedup_state_or_log(_BUY_ROW")]
    assert "held" not in fp
    intraday = _fn_src("cron_runner.py", "_run_intraday")
    assert "held" not in intraday[intraday.index("_fp_keys = "):intraday.index("state = _dedup_state_or_log(_INTRADAY_ROW")]
    assert "held_footer_lines" not in _fn_src("stock_analyzer/morning_email.py", "fingerprint")
    for fn in ("subject", "preview"):
        assert "held" not in _fn_src("stock_analyzer/morning_email.py", fn)
    # the lines are forwarded only inside the send branch's kwargs
    assert scan.count('["held_footer_lines"]') == 1 and intraday.count('["held_footer_lines"]') == 1


def test_26_every_lane_b_site_calls_broker_held():
    eng = _src("stock_analyzer/headless_alert_engine.py")
    for needle in ("broker_held.held_state(", "broker_held.drift_verdict(", "broker_held.held_known(",
                   "broker_held.email_names(", "broker_held.email_lines(", "broker_held.log_line("):
        assert needle in eng, needle
    assert "broker_held.failure_line(" in _src("cron_runner.py")
    assert "broker_held.grow_hold(" in _src("stock_analyzer/daily_briefing.py")


def _scan_with(monkeypatch, wle, payload_extra=None, lines=None):
    """`_run_scan` (tests/test_entry_hold_c4b.py) with this Watchlist payload; returns
    (rc, emails, notified, logs)."""
    from stock_analyzer import gate_ledger, reference_data as rd, scanner as real_scanner
    emails, notified, logs = {}, [], []
    monkeypatch.setattr(cr, "is_trading_day", lambda _d: True)
    monkeypatch.setattr(rd, "resolve_universe_or_none",
                        lambda name: ({"Tech": ["AAA"]}, date(2026, 9, 1), None))
    monkeypatch.setattr(real_scanner, "scan_sectors",
                        lambda *a, **k: pd.DataFrame({"Ticker": ["AAA"], "Score": [70.0]}))
    monkeypatch.setattr(cr, "_build_context", lambda _d: {"ok": True, "errors": []})
    monkeypatch.setattr(cr.db, "save_scanner_cache", lambda *_a, **_k: True)
    payload = {"picks": [], "errors": [], "built_at": "x",
               "diag": {"tone": "flat", "sp500_pct": 0.1, "bar": 78, "entry_hold": None},
               "book_drift": None, "macro_coverage": None, "grow": {"entry_hold": None},
               "budget_inputs": _bud.BUDGET_INPUTS, "news_feed": {"state": "ok"}}
    payload.update(payload_extra or {})
    monkeypatch.setattr(cr, "compute_morning_picks", lambda **_k: payload)
    monkeypatch.setattr(cr, "compute_watchlist_entries", lambda **_k: wle)
    monkeypatch.setattr(cr.db, "save_recommendations",
                        lambda rows: {"attempted": len(rows), "saved": len(rows), "error": None})
    monkeypatch.setattr(gate_ledger, "build_suppression_rows", lambda *_a, **_k: [])
    monkeypatch.setattr(cr.db, "save_gate_suppressions", lambda _r: {"attempted": 0, "saved": 0, "error": None})
    monkeypatch.setattr(cr.db, "load_exit_signals_or_none", lambda **_k: pd.DataFrame())
    monkeypatch.setattr(cr.db, "load_alert_state", lambda *_a, **_k: None)
    monkeypatch.setattr(cr.db, "save_alert_state", lambda *_a, **_k: True)
    monkeypatch.setattr(cr, "_send_email", lambda label, s, h: emails.__setitem__(label, h) or True)
    monkeypatch.setattr(cr, "_notify_failure", lambda lane, d: notified.append((lane, d)))
    monkeypatch.setattr(cr, "_notify_lane_failure", lambda lane, now, fails: notified.append((lane, list(fails))))
    monkeypatch.setattr(cr.db, "load_trades_or_none", lambda: pd.DataFrame(columns=_bud._TRADE_COLS))
    monkeypatch.setattr(cr.db, "load_trades", lambda: pd.DataFrame(columns=_bud._TRADE_COLS))
    monkeypatch.setattr(cr.db, "load_budget_allocations_or_none", lambda day: {})
    monkeypatch.setattr(cr.db, "save_budget_allocations", _bud._ok_save)
    monkeypatch.setattr(cr, "_log", lambda m: logs.append(str(m)))
    rc = cr._run_scan(_bud.NOW, force=True)
    return rc, emails, notified, logs


def test_d6_the_scan_lane_goes_red_with_its_own_wording_and_logs_the_held_line(monkeypatch):
    wle = {"entries": None, "built_at": "x", "errors": ["a holdings row has no readable ticker; every "
           "Watchlist name is held until it's fixed"], "reason": "held_unreadable", "gate_degraded": False,
           "still_ready": None, "entries_unchecked": None, "n_ready_new": 0, "trend_held": None,
           "scanner_go_ready": None, "asset_types": None, "enter_now_capture_error": None,
           "beta_unread_why": None, "held_ready": None, "unbuilt": None, "portfolio_beta": None,
           "held_check": {"names": [], "lines": [], "log": "held for buys: unread (bad_ticker)",
                          "why": "bad_ticker"}}
    rc, emails, notified, logs = _scan_with(monkeypatch, wle, payload_extra={
        "held_check": {"names": [], "lines": [], "log": "Robinhood unread: journal only", "why": None}})
    assert rc == 1 and notified and notified[0][0] == "scan"
    assert any("no readable ticker" in f and "database" not in f for f in notified[0][1])
    assert not any("db_unavailable" in str(n) for n in notified)
    assert any(l == "scan: Robinhood unread: journal only" for l in logs)
    assert any(l.startswith("scan watchlist: held for buys: unread (bad_ticker)") for l in logs)


def test_the_scan_forwards_the_footer_only_with_an_email_already_going_out(monkeypatch):
    wle = {"entries": [], "built_at": "x", "errors": [], "reason": None, "gate_degraded": False,
           "news_feed": {"state": "ok"},
           "held_check": {"names": ["X"], "lines": ["Not a new buy: X. L"], "log": "l", "why": None}}
    rc, emails, notified, logs = _scan_with(monkeypatch, wle)
    assert "morning-action" not in emails                   # nothing to send: the footer sends nothing


# ═════════════════════ A1: the Watchlist state guard (v3.2) ═══════════════════
_HELD_UNREADABLE = {"entries": None, "reason": "held_unreadable", "still_ready": None}


def test_a1_held_unreadable_is_never_ok_and_has_its_own_box_without_the_word_database():
    assert me.watchlist_state(_HELD_UNREADABLE, False) == "held_unreadable"
    title, body = me.unchecked_box("held_unreadable")
    assert body == ("📋 Watchlist: no buy calls today. A row in your holdings has no readable ticker, so "
                    "the app can't tell which names you already own. Fix that row in 📒 Trade Journal; "
                    "the Watchlist decides again on the next run.")
    assert "database" not in (title + body).lower() and "unreachable" not in (title + body).lower()
    _s, html = notify.render_daily_action_email(
        None, [], [], "2026-12-29", watchlist_entries=[], watchlist_state="held_unreadable")
    assert "A row in your holdings has no readable ticker" in html


def test_a1_an_unknown_reason_with_no_entries_is_crashed_and_lane_red():
    p = {"entries": None, "reason": "something_new", "still_ready": None}
    assert me.watchlist_state(p, False) == "crashed"
    (line,) = watchlist_lane_checks.lane_failures(p, False)
    assert "something_new" in line and "no entries" in line
    assert me.unchecked_box("crashed") is not None


def test_a1_a_reason_with_a_checked_list_is_unchanged():
    assert me.watchlist_state({"entries": [], "reason": "x", "still_ready": []}, False) == "ok"
    assert me.watchlist_state({"entries": [{"ticker": "A"}], "reason": "x", "still_ready": None}, False) == "ok"
    assert watchlist_lane_checks.lane_failures({"entries": [], "reason": "x"}, False) == []


def test_a1_db_unavailable_is_byte_identical():
    p = {"entries": None, "reason": "db_unavailable", "still_ready": None, "held_ready": None}
    assert me.watchlist_state(p, False) == "db_unavailable"
    assert me.unchecked_box("db_unavailable") == (
        "📋 Watchlist names couldn't be checked this run", me._UNCHECKED_FAILED)
    assert watchlist_lane_checks.lane_failures(p, False) == []
    assert watchlist_lane.run_state(p, False) == "db_unavailable"


def test_a1_entries_none_with_no_reason_keeps_transitions_unchecked():
    assert me.watchlist_state({"entries": None, "still_ready": None, "reason": None}, False) \
        == "transitions_unchecked"

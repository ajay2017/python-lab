"""WatchlistHeldSetIgnoresBroker A1 (spec c:/tmp/planner_1230/whsib_a1_build_spec.md section 1 "Verify
both claims" and section 7 item 7): the app's `_buy_held_now` calls `broker_held.held_state` with no
snapshot short-circuit, so these pins prove the two claims it relies on and the app/cron parity of the
held set. Pure over `broker_held`, `broker_connection`, `broker_sync` and the cron's builder; no app.py
import, no network, no DB."""
from datetime import timedelta

import pandas as pd
import pytest

from stock_analyzer import broker_connection, broker_held, broker_sync, daily_budget
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer.broker_frame import BROKER_CASH_NOTE
from stock_analyzer.constants import BROKER_FRAME_PAIR_MAX_MINUTES, SNAPTRADE_BALANCE_STALE_HOURS
from stock_analyzer.market_time import now_et, today_et

pytestmark = pytest.mark.fast

ET = "America/New_York"


def _et(s):
    """A wall-clock ET string as an aware UTC ISO stamp."""
    return pd.Timestamp(s, tz=ET).tz_convert("UTC").isoformat()


def _holdings(*tickers):
    return pd.DataFrame([{"Ticker": t, "Shares": 5.0} for t in tickers])


def _trades(rows):
    """rows: (ticker, action, shares, ET time string)."""
    return pd.DataFrame([
        {"ticker": t, "action": a, "shares": float(s), "price": 100.0,
         "traded_at": _et(ts), "traded_at_time_kind": "exact"}
        for t, a, s, ts in rows
    ])


# ── (a) the no-snapshot verdict is HEAD's verdict plus two additive keys ─────

@pytest.mark.parametrize("conn_kind", ["row_missing", "flagged_stale"])
def test_a_the_no_snapshot_verdict_equals_caveat_drift_of_decide_drift_banner(conn_kind):
    now = now_et()
    holdings = _holdings("AAA", "BBB")
    trades = _trades([("AAA", "BUY", 1, f"{today_et()} 10:00")])
    if conn_kind == "row_missing":
        conn = broker_connection.decide(None, now=now)
    else:
        conn = {"caveat": "stale", "state": "flagged", "reasons": []}
    # a None capture anchors on nothing, so the journal explains nothing away
    anc = broker_held.anchor(None, conn, None, BROKER_FRAME_PAIR_MAX_MINUTES)
    assert anc == {"at": None, "kind": broker_held.KIND_CAPTURE}
    ex = broker_held.excuses(trades, anc)
    assert ex == {"certain": [], "untimed": {}}

    got = broker_held.drift_verdict(None, holdings, trades, conn, None, now,
                                    SNAPTRADE_BALANCE_STALE_HOURS)
    head = broker_connection.caveat_drift(
        broker_sync.decide_drift_banner(
            None, holdings, now, SNAPTRADE_BALANCE_STALE_HOURS,
            recent_trade_tickers=ex["certain"], untimed_trade_shares=ex["untimed"]),
        conn)
    assert head == {"state": "unknown", "reason": "no_snapshot"}
    assert got == {**head, "positions_as_of": None, "anchor_kind": broker_held.KIND_CAPTURE}


# ── (b) the no-snapshot held set is the journal's: holdings U today's buys ───

def test_b_a_none_snapshot_held_is_journal_only_holdings_plus_todays_buys():
    now = now_et()
    today = today_et()
    holdings = _holdings("AAA", "BBB")
    trades = _trades([("CCC", "BUY", 2, f"{today} 10:00"),
                      ("DDD", "BUY", 2, f"{today - timedelta(days=3)} 10:00")])
    conn = broker_connection.decide(None, now=now)
    bought = daily_budget.buys_on_et_day(trades, today)
    assert set(bought) == {"CCC"}
    st = broker_held.held_state(None, holdings, trades, conn, None, now,
                                SNAPTRADE_BALANCE_STALE_HOURS,
                                holding_tickers=holdings["Ticker"].tolist(), bought_today=bought)
    h = st["held"]
    assert h["basis"] == broker_held.BASIS_JOURNAL_ONLY
    assert h["robinhood_only"] is None and h["why"] is None
    assert h["held"] == frozenset({"AAA", "BBB", "CCC"})
    assert st["tmap"] is None                       # the Robinhood leg is unread, not "clean"
    assert st["verdict"]["state"] == "unknown" and st["verdict"]["reason"] == "no_snapshot"


# ── (c) parity: the app's call and the cron's builder give the same held set ─

def _fixture():
    today = today_et()
    snapshot = {"positions": {"AAA": 5.0, "BBB": 5.0, "X": 10.0},
                "captured_at": _et(f"{today} 09:45"), "all_accounts_ok": True}
    holdings = _holdings("AAA", "BBB")
    trades = _trades([("CCC", "BUY", 2, f"{today} 10:00")])
    cash = {"cash_balance": 100.0, "note": BROKER_CASH_NOTE, "updated_at": _et(f"{today} 09:45"),
            "broker_as_of": _et(f"{today - timedelta(days=1)} 14:00")}
    return today, snapshot, holdings, trades, cash


@pytest.mark.parametrize("conn", [
    {"caveat": None, "state": "clean", "reasons": []},
    {"caveat": "stale", "state": "flagged", "reasons": []},
    None,
], ids=["clean", "flagged", "unreadable"])
def test_c_the_apps_held_state_call_equals_the_crons_build_held_for_buys(monkeypatch, conn):
    today, snapshot, holdings, trades, cash = _fixture()
    monkeypatch.setattr(hae, "_broker_connection_verdict", lambda snap: conn)
    cron = hae._build_held_for_buys(snapshot, holdings, trades, cash, today, True)
    app = broker_held.held_state(
        snapshot, holdings, trades, conn, cash, now_et(), SNAPTRADE_BALANCE_STALE_HOURS,
        holding_tickers=holdings["Ticker"].tolist(),
        bought_today=daily_budget.buys_on_et_day(trades, today))
    assert cron["held"] == app["held"]
    # not vacuous: the Robinhood-only name and today's journal buy are both held
    assert cron["held"]["held"] == frozenset({"AAA", "BBB", "CCC", "X"})
    assert cron["held"]["robinhood_only"] == frozenset({"X"})
    assert cron["held"]["basis"] == broker_held.BASIS_JOURNAL_ROBINHOOD
    assert cron["conn"] == conn


def test_c_an_unread_journal_holds_every_buy_on_both_sides(monkeypatch):
    today, snapshot, holdings, _trades_df, cash = _fixture()
    conn = {"caveat": None, "state": "clean", "reasons": []}
    monkeypatch.setattr(hae, "_broker_connection_verdict", lambda snap: conn)
    cron = hae._build_held_for_buys(snapshot, holdings, None, cash, today, False)
    app = broker_held.held_state(
        snapshot, holdings, None, conn, cash, now_et(), SNAPTRADE_BALANCE_STALE_HOURS,
        holding_tickers=holdings["Ticker"].tolist(), bought_today=None)
    assert cron["held"] == app["held"]
    assert cron["held"]["held"] is None and cron["held"]["why"] == broker_held.WHY_TRADES_UNREAD

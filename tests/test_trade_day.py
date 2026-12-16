"""Row UtcDateTradedAtReaders: read-time readers date a trade by its ET calendar day.

`stock_analyzer.trade_day.et_day` is the one helper; each converted reader is
pinned at the boundary that used to fail: a real fill at 19:30 EST
(`...T19:30:00-05:00` = 00:30 UTC the next day) was read a day late.
"""
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from stock_analyzer import (
    attribution_readiness as ar,
    behavioral_fingerprint as bf,
    evening_debrief as ed,
    investor_mirror as im,
    portfolio_qa as qa,
    recommendations_history as rh,
)
from stock_analyzer.ticker_history import build_ticker_history
from stock_analyzer.trade_day import et_day

pytestmark = pytest.mark.fast

_ET = ZoneInfo("America/New_York")
_LATE = "2026-12-10T19:30:00-05:00"       # Thu 12-10 ET, 00:30 UTC on Fri 12-11


# ── et_day ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("value,expected", [
    (_LATE, date(2026, 12, 10)),
    ("2026-12-11T00:30:00+00:00", date(2026, 12, 10)),
    (pd.Timestamp("2026-12-11 00:30", tz="UTC"), date(2026, 12, 10)),
    ("2026-12-10T16:00:00-05:00", date(2026, 12, 10)),
    ("2026-07-10T20:30:00-04:00", date(2026, 7, 10)),          # EDT
    (datetime(2026, 12, 10, 15, 0, tzinfo=_ET), date(2026, 12, 10)),
    (date(2026, 12, 10), date(2026, 12, 10)),                  # pure date: unchanged
    ("2026-12-10", date(2026, 12, 10)),                        # bare date string: unchanged
])
def test_et_day_reads_the_et_calendar_day(value, expected):
    assert et_day(value) == expected


@pytest.mark.parametrize("value", [None, float("nan"), pd.NaT, "", "garbage", "abcdefghij"])
def test_et_day_is_none_for_missing_or_unparseable(value):
    assert et_day(value) is None


# ── recommendations_history: the F-233 same-day acted-on match ───────────────

def _rec(rec_date):
    return {"id": 1, "ticker": "AAA", "rec_date": rec_date, "rec_type": "new_pick",
            "surfaced_at": None, "price_at_surface": 50.0, "composite_score": 70.0,
            "momentum_score": 60.0, "sector": "Tech", "conviction": "High",
            "verdict": "Confirmed", "thesis": ""}


def _trade(action="BUY", traded_at=_LATE, **kw):
    return {"id": kw.get("id", 1), "ticker": kw.get("ticker", "AAA"), "traded_at": traded_at,
            "trigger_type": "RECOMMENDATION", "action": action, "shares": 10.0,
            "price": 50.0, "cost_basis": 500.0, "realized_pnl": 0.0}


def test_match_recs_pairs_a_19_30_est_fill_with_the_rec_of_that_et_day():
    trades = pd.DataFrame([_trade()])
    on_day = rh.match_recs_to_trades(pd.DataFrame([_rec("2026-12-10")]), trades)
    next_day = rh.match_recs_to_trades(pd.DataFrame([_rec("2026-12-11")]), trades)
    assert on_day[0]["acted_on"] is True
    assert next_day[0]["acted_on"] is False


# ── evening_debrief: Today's Trades ──────────────────────────────────────────

def test_trades_today_finds_a_19_30_est_fill_on_its_own_et_day():
    df = pd.DataFrame([{**_trade(), "signal_seen": "", "followed_signal": None, "notes": ""}])
    assert len(ed._trades_today(df, date(2026, 12, 10))) == 1
    assert ed._trades_today(df, date(2026, 12, 11)) == []


# ── behavioral_fingerprint: sell dates ───────────────────────────────────────

def test_signal_response_rate_counts_a_19_30_est_sell_on_the_signal_day():
    signals = pd.DataFrame(
        [{"ticker": t, "signal_date": "2026-12-10", "signal_type": "WATCH"}
         for t in ("AAA", "BBB", "CCC")])
    trades = pd.DataFrame([{"ticker": "AAA", "action": "SELL", "traded_at": _LATE}])
    out = bf.signal_response_rate_pattern(signals, trades, act_window_days=0, min_n=3)
    assert out["WATCH"]["n_acted"] == 1


# ── investor_mirror + portfolio_qa: closed-lot dates and the lookup key ──────

def _lots_trades():
    return pd.DataFrame([
        {"id": 1, "ticker": "AAA", "action": "BUY", "shares": 5.0, "price": 100.0,
         "realized_pnl": None, "traded_at": _LATE},
        {"id": 2, "ticker": "AAA", "action": "SELL", "shares": 5.0, "price": 110.0,
         "realized_pnl": 50.0, "traded_at": "2026-12-14T15:00:00+00:00"},
    ])


def test_build_closed_lots_buy_date_is_the_et_day():
    lots = im.build_closed_lots(_lots_trades())
    assert lots.iloc[0]["buy_date"] == date(2026, 12, 10)
    assert lots.iloc[0]["days_held"] == 4


def test_portfolio_qa_closed_lot_key_matches_the_et_day_of_a_19_30_est_buy():
    rows = qa.trades_for_ticker(_lots_trades(), "AAA", {"AAA": 111.0})
    buy = [r for r in rows if r["action"] == "BUY"][0]
    assert buy["traded_at"] == "2026-12-10"
    assert buy["pnl_label"] == "position_closed"       # key matched, not "unrealized"


# ── attribution_readiness: turnover window edge ──────────────────────────────

def test_turnover_window_edge_uses_the_et_day():
    # 5 sessions ending Mon 12-07, 30-day lookback -> window starts 11-07.
    days = [date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3),
            date(2026, 12, 4), date(2026, 12, 7)]
    snaps = pd.DataFrame([{"snapshot_date": d, "ticker": "AAA", "shares": 100.0,
                           "close_price": 100.0} for d in days])
    trades = pd.DataFrame([
        # ET Fri 11-06 (UTC 11-07 00:30): BEFORE the window start, so not counted.
        {"traded_at": "2026-11-06T19:30:00-05:00", "ticker": "AAA", "action": "BUY",
         "shares": 1.0, "price": 100.0},
        # ET Sat 11-07: the first day of the window, counted.
        {"traded_at": "2026-11-07T19:30:00-05:00", "ticker": "AAA", "action": "BUY",
         "shares": 2.0, "price": 100.0},
    ])
    out = ar.turnover(trades, snaps, lookback_days=30)
    assert out["n_trades"] == 1
    assert out["traded_notional"] == 200.0


# ── ticker_history: episode entry date ───────────────────────────────────────

def test_ticker_history_entry_date_is_the_et_day():
    df = pd.DataFrame([
        {"id": 1, "ticker": "AAA", "action": "BUY", "shares": 10.0, "price": 100.0,
         "traded_at": _LATE, "realized_pnl": None},
        {"id": 2, "ticker": "AAA", "action": "SELL", "shares": 10.0, "price": 110.0,
         "traded_at": "2026-12-14T15:00:00Z", "realized_pnl": 100.0},
    ])
    result = build_ticker_history(df, "AAA", today=date(2026, 12, 15))
    ep = result["episodes"][0]
    assert ep["entry_date"] == date(2026, 12, 10)
    assert ep["hold_days"] == 4

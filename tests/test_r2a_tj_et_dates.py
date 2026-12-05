"""R2-A A6: decision_journal and portfolio_qa show / hand the AI the ET trade date
(`trade_time.et_trade_date`), not the UTC slice. A 21:00 ET fill is the next UTC day."""
import pandas as pd
import pytest

from stock_analyzer import decision_journal as dj
from stock_analyzer import portfolio_qa as qa

pytestmark = pytest.mark.fast

_LATE = "2026-12-02T02:00:00+00:00"        # 21:00 ET Tue 2026-12-01
_LATE_SUMMER = "2026-07-15T00:30:00+00:00"  # 20:30 EDT Tue 2026-07-14


def _sell(traded_at, pnl, followed="no", lesson="took it too early"):
    return {"ticker": "AAA", "action": "SELL", "realized_pnl": pnl, "followed_signal": followed,
            "signal_seen": "Hold", "deviation_reason": "gut", "lesson": lesson,
            "lesson_category": "", "traded_at": traded_at}


@pytest.mark.parametrize("iso,day", [(_LATE, "2026-12-01"), (_LATE_SUMMER, "2026-07-14"),
                                     ("2026-12-02T15:00:00+00:00", "2026-12-02")])
def test_decision_journal_costly_good_and_lesson_dates_are_et(iso, day):
    out = dj.compute_patterns(pd.DataFrame([_sell(iso, -50.0), _sell(iso, 80.0)]))
    assert out["costly_deviations"][0]["traded_at"] == day
    assert out["good_overrides"][0]["traded_at"] == day
    assert {l["date"] for l in out["lessons"]} == {day}


def test_decision_journal_unreadable_time_keeps_the_old_slice():
    out = dj.compute_patterns(pd.DataFrame([_sell("not-a-date", -50.0)]))
    assert out["costly_deviations"][0]["traded_at"] == "not-a-date"


def _t(action, traded_at, shares=10, pnl=None, i=1):
    return {"id": i, "ticker": "AAA", "action": action, "shares": shares, "price": 10.0,
            "realized_pnl": pnl, "traded_at": traded_at}


@pytest.mark.parametrize("iso,day", [(_LATE, "2026-12-01"), (_LATE_SUMMER, "2026-07-14")])
def test_portfolio_qa_row_outcome_date_is_et(iso, day):
    rows = qa.trades_for_ticker(pd.DataFrame([_t("BUY", iso)]), "AAA", {"AAA": 11.0})
    assert rows[0]["traded_at"] == day


def test_portfolio_qa_closed_lot_still_matches_for_a_late_buy():
    # BUY 21:00 ET fully closed by a later SELL: still "position_closed", not a duplicate
    # "unrealized" row (the closed-lot key and the displayed ET date are separate things).
    df = pd.DataFrame([_t("BUY", _LATE, 10, i=1),
                       _t("SELL", "2026-12-03T15:00:00+00:00", 10, pnl=5.0, i=2)])
    rows = qa.trades_for_ticker(df, "AAA", {"AAA": 11.0})
    buy = [r for r in rows if r["action"] == "BUY"][0]
    assert buy["pnl_label"] == "position_closed" and buy["traded_at"] == "2026-12-01"


def test_portfolio_qa_range_is_in_et_days():
    df = pd.DataFrame([_t("BUY", _LATE)])       # Dec 1 in ET
    assert len(qa.trades_in_range(df, "2026-12-01", "2026-12-01")) == 1
    assert qa.trades_in_range(df, "2026-12-02", "2026-12-02") == []
    # DST change day (Sun 2026-11-01): a 23:30 EDT fill on Oct 31 is Nov 1 03:30Z
    d2 = pd.DataFrame([_t("BUY", "2026-11-01T03:30:00+00:00")])      # 23:30 EDT Oct 31
    assert len(qa.trades_in_range(d2, "2026-10-31", "2026-10-31")) == 1
    assert qa.trades_in_range(d2, "2026-11-01", "2026-11-01") == []
    d3 = pd.DataFrame([_t("BUY", "2026-11-02T04:30:00+00:00")])      # 23:30 EST Nov 1
    assert len(qa.trades_in_range(d3, "2026-11-01", "2026-11-01")) == 1
    assert qa.trades_in_range(d3, "2026-11-02", "2026-11-02") == []

"""FixedPctTrimRepeatsAfterLog C1 (docs/plans/fixed-pct-trim-repeats.md): a trim sized as a fixed
percent of the CURRENT position (the deterioration TRIM card and its Act-trim fold floor, the stop
profit-lock TRIM_AND_TIGHTEN) is netted against the name's SELLs in today's sale window, so a
followed trim is never proposed a second time the same session.

Owner 2026-12-22: Q1 as recommended, the risk-off same-day rules carry over (every SELL counts
whatever its reason, in whole shares; a non-trading day counts the session before it; an unread
journal keeps the card with the conditional rider). Same-name trims are max, not sum, across the
app, so every fixed-percent trim nets against the same sold map.

These tests were written FIRST and fail at HEAD `abeb3207` (lane B, 2026-12-22).
"""
from __future__ import annotations

from datetime import date, datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pandas as pd

from stock_analyzer import daily_briefing as db
from stock_analyzer.constants import (
    POSITION_AT_RISK_GAP_PCT,
    STOP_PROFIT_LOCK_PNL_PCT,
    STOP_RAISE_MIN_STEP_PCT,
    STOP_TIGHTEN_ATR_MULT,
)
from tests.conftest import make_port_df

_ET = ZoneInfo("America/New_York")
_MON = date(2026, 12, 21)
_MON_NIGHT = datetime(2026, 12, 21, 21, 37, tzinfo=_ET)
_SAT = date(2026, 12, 26)          # Thu 12-24 is the session before it (Fri 12-25 is a holiday)
_SAT_NOON = datetime(2026, 12, 26, 12, 0, tzinfo=_ET)

_RIDER_TODAY = ("If you already sold AAA today, skip this trim: today's trim is done "
                "(the trade journal couldn't be read to check).")


def _sells(*rows):
    """A readable trade journal: (ticker, shares, traded_at ISO) SELL rows."""
    return pd.DataFrame([
        {"ticker": t, "action": "SELL", "shares": sh, "price": 100.0, "traded_at": ts}
        for t, sh, ts in rows])


# -- deterioration TRIM (Act Today, daily_briefing ~3666) ------------------------------------------

def _det(shares):
    return {"tier": "TRIM", "ticker": "AAA", "shares": shares, "dd_from_peak_pct": -12.0,
            "peak": 120.0, "trend_ma": 50, "below_ma_count": 3, "rel_strength": -2.0,
            "trim_floor": 10.0, "exit_floor": 20.0, "pnl_pct": 5.0, "weight_pct": 5.0,
            "price": 100.0}


def _det_brief(held, *, today=_MON, now=_MON_NIGHT, **kw):
    port = make_port_df([{"ticker": "AAA", "weight": 5.0, "shares": held, "pnl_pct": 5.0},
                         {"ticker": "ZZZ", "weight": 5.0, "shares": 10}])
    with patch("stock_analyzer.daily_briefing.deterioration_signals",
               return_value=[_det(held)]):
        return db.build_daily_briefing(
            port_df=port, alert_list=[], risk_recs=[], news_items=[], macro_events=[],
            held_data={}, scanner_results=None, portfolio_value=100_000.0, today=today,
            market_context={"tone": "bull"}, now_et=now, **kw)


def _det_cards(res):
    return [i for i in res["act_today"] if i.get("kind") == "deterioration_trim"]


def test_the_brief_keys_are_always_present():
    res = _det_brief(9.0)
    for k in ("fixed_trim_done", "fixed_trim_hold_items", "fixed_trim_done_tickers"):
        assert k in res


def test_no_journal_and_no_unread_flag_changes_nothing():
    # 9 held: 25% = 2 shares, as at HEAD.
    res = _det_brief(9.0)
    cards = _det_cards(res)
    assert len(cards) == 1 and cards[0]["trim_shares"] == 2
    assert res["fixed_trim_done"] is None
    assert res["fixed_trim_hold_items"] == []


def test_a_followed_deterioration_trim_is_not_proposed_again_the_same_session():
    # 9 held after selling 3 at 14:05 ET: base 12, 25% = 3, all sold.
    res = _det_brief(9.0, trades_df=_sells(("AAA", 3.0, "2026-12-21T19:05:00+00:00")))
    assert _det_cards(res) == []
    assert res["fixed_trim_done"] == (
        "Deterioration trim: no further trim on AAA today: the 3 shares you sold today "
        "cover today's 25% trim. Hold the rest.")
    assert res["fixed_trim_done_tickers"] == ["AAA"]
    assert [h["ticker"] for h in res["fixed_trim_hold_items"]] == ["AAA"]


def test_a_smaller_earlier_sale_leaves_the_rest_of_todays_deterioration_trim():
    # 11 held after selling 1: base 12, 25% = 3, so 2 more.
    res = _det_brief(11.0, trades_df=_sells(("AAA", 1.0, "2026-12-21T15:00:00+00:00")))
    cards = _det_cards(res)
    assert len(cards) == 1 and cards[0]["trim_shares"] == 2
    assert cards[0]["directive"].startswith(
        "Trim 2 more shares of AAA into the weakness: the rest of today's 25% deterioration "
        "trim (you already sold 1 share of AAA today).")
    assert res["fixed_trim_done"] is None
    assert res["fixed_trim_done_tickers"] == []


def test_a_sale_logged_after_midnight_utc_counts_on_its_et_day():
    # 21:30 ET Monday = 02:30Z Tuesday.
    res = _det_brief(9.0, trades_df=_sells(("AAA", 3.0, "2026-12-22T02:30:00+00:00")))
    assert _det_cards(res) == []


def test_a_saturday_visit_counts_the_session_before_it():
    # Sat 12-26: the window is Thu 12-24 (Fri 12-25 is a holiday) through today.
    res = _det_brief(9.0, today=_SAT, now=_SAT_NOON,
                     trades_df=_sells(("AAA", 3.0, "2026-12-24T16:00:00+00:00")))
    assert _det_cards(res) == []
    assert "since the last session" in res["fixed_trim_done"]


def test_a_sub_share_sale_does_not_count():
    res = _det_brief(9.0, trades_df=_sells(("AAA", 0.5, "2026-12-21T15:00:00+00:00")))
    cards = _det_cards(res)
    assert len(cards) == 1 and cards[0]["trim_shares"] == 2


def test_an_unread_journal_keeps_the_card_as_a_conditional():
    res = _det_brief(9.0, trades_df=None, trades_unread=True)
    cards = _det_cards(res)
    assert len(cards) == 1 and cards[0]["trim_shares"] == 2
    assert _RIDER_TODAY in cards[0]["directive"]
    assert res["fixed_trim_done"] is None
    assert res["fixed_trim_done_tickers"] is None          # None = couldn't check


def test_other_names_sales_do_not_touch_aaa():
    res = _det_brief(9.0, trades_df=_sells(("ZZZ", 5.0, "2026-12-21T15:00:00+00:00")))
    cards = _det_cards(res)
    assert len(cards) == 1 and cards[0]["trim_shares"] == 2


# -- stop profit-lock TRIM_AND_TIGHTEN (Review, daily_briefing ~4411) -------------------------------

def _lock_brief(held, **kw):
    price, gap = 100.0, 2.0
    stop = price * (1 - gap / 100)
    new_stop = stop + price * (STOP_RAISE_MIN_STEP_PCT + 0.5) / 100
    atr = (price - new_stop) / STOP_TIGHTEN_ATR_MULT
    pnl = STOP_PROFIT_LOCK_PNL_PCT + 5
    port = make_port_df([{"ticker": "AAA", "weight": 5.0, "price": price, "stop": stop,
                          "gap_to_stop": gap, "shares": held, "pnl_pct": pnl}])
    with patch("stock_analyzer.daily_briefing.deterioration_signals", return_value=[]):
        return db.build_daily_briefing(
            port_df=port, alert_list=[], risk_recs=[], news_items=[], macro_events=[],
            held_data={"AAA": {"atr": atr}}, scanner_results=None,
            portfolio_value=100_000.0, today=_MON, market_context={"tone": "bull"},
            now_et=_MON_NIGHT, **kw), pnl, gap


def _lock_cards(res):
    return [i for i in res["review_list"]
            if str(i.get("ticker", "")).upper() == "AAA" and i.get("icon") == "📍"]


def test_profit_lock_unchanged_without_a_sale():
    res, _, _ = _lock_brief(9.0, trades_df=_sells())
    cards = _lock_cards(res)
    assert len(cards) == 1
    assert cards[0]["action"]["type"] == "TRIM_AND_TIGHTEN"
    assert cards[0]["action"]["trim_shares"] == 2


def test_profit_lock_rest_sells_only_what_is_left_and_states_the_delivered_pct():
    # 9 held after selling 1: base 10, 25% = 2, so 1 more; 1 of 9 = 11.1%.
    res, _, _ = _lock_brief(9.0, trades_df=_sells(("AAA", 1.0, "2026-12-21T15:00:00+00:00")))
    cards = _lock_cards(res)
    assert len(cards) == 1
    a = cards[0]["action"]
    assert a["type"] == "TRIM_AND_TIGHTEN"
    assert a["trim_shares"] == 1
    assert a["trim_dollars"] == 100.0
    assert abs(a["trim_pct"] - 100.0 / 9.0) < 1e-6
    assert ("the rest of today's 25% profit-lock trim (you already sold 1 share of AAA "
            "today)") in cards[0]["why"]


def test_a_followed_profit_lock_keeps_only_the_stop_leg():
    # 9 held after selling 3: base 12, 25% = 3, all sold.
    res, pnl, gap = _lock_brief(9.0, trades_df=_sells(("AAA", 3.0, "2026-12-21T19:05:00+00:00")))
    cards = _lock_cards(res)
    assert len(cards) == 1
    assert cards[0]["action"]["type"] == "TIGHTEN_ONLY"
    assert cards[0]["why"] == (
        f"Gap critical ({gap:.1f}%, within {POSITION_AT_RISK_GAP_PCT:g}%) and P&L +{pnl:.1f}%. "
        "The 3 shares of AAA you sold today cover today's 25% profit-lock trim: raise the stop "
        "on the rest.")
    assert "AAA" in res["fixed_trim_done_tickers"]
    assert "AAA" in [h["ticker"] for h in res["fixed_trim_hold_items"]]


def test_profit_lock_unread_journal_keeps_the_trim_with_the_rider():
    res, _, _ = _lock_brief(9.0, trades_df=None, trades_unread=True)
    cards = _lock_cards(res)
    assert len(cards) == 1
    assert cards[0]["action"]["type"] == "TRIM_AND_TIGHTEN"
    assert cards[0]["action"]["trim_shares"] == 2
    assert _RIDER_TODAY in cards[0]["why"]


# -- hold entries read as holds, never as an open reduce call ---------------------------------------

def test_the_hold_entry_is_a_hold_not_an_active_reduce_call():
    from stock_analyzer import risk_off_session as ros
    res = _det_brief(9.0, trades_df=_sells(("AAA", 3.0, "2026-12-21T19:05:00+00:00")))
    item = res["fixed_trim_hold_items"][0]
    assert ros.is_hold_item(item)
    assert ros.active_reduce_call({"AAA": item}, "AAA") is None
    assert ros.add_pause_text(["AAA"]) == (
        "No add on AAA today: the trim is done and the rest is held.")

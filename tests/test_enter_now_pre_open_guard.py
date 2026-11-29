"""WatchlistPreOpenFirstWriter (readout-definitions batch 2, spec section 4):
`recommendations_history.build_enter_now_rows(now_et=...)` writes no row on an NYSE
trading day before 09:30 ET (the 09:45 cron owns that day's row, first writer wins).

Time-context matrix: 09:29 / 09:30, a weekend, the Thanksgiving holiday, an early-close
day, the DST-change Monday, a UTC-stamped clock, and `now_et=None` (every other caller).
"""
from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from stock_analyzer import recommendations_history as rh
from stock_analyzer.market_time import ET

pytestmark = pytest.mark.fast

CARDS = [{"ticker": "AAA", "action": "ENTER_NOW", "price": 10.0, "score": 70.0}]


def _rows(now_et, rec_date=date(2026, 11, 24)):
    return rh.build_enter_now_rows(CARDS, set(), rec_date, {}, now_et=now_et)


def _et(y, mo, d, h, mi, s=0):
    return ET.localize(datetime(y, mo, d, h, mi, s))


def test_before_the_open_on_a_trading_day_writes_nothing():
    assert _rows(_et(2026, 11, 24, 9, 29, 59)) == []
    assert _rows(_et(2026, 11, 24, 0, 5)) == []
    assert _rows(_et(2026, 11, 24, 8, 0)) == []


def test_at_and_after_the_open_writes_the_rows():
    assert len(_rows(_et(2026, 11, 24, 9, 30, 0))) == 1
    assert len(_rows(_et(2026, 11, 24, 9, 45))) == 1
    assert len(_rows(_et(2026, 11, 24, 20, 0))) == 1          # after the close: unchanged


def test_none_keeps_todays_behaviour_for_every_other_caller():
    assert len(rh.build_enter_now_rows(CARDS, set(), date(2026, 11, 24), {})) == 1
    assert len(_rows(None)) == 1


@pytest.mark.parametrize("when", [
    _et(2026, 11, 22, 7, 0),     # Sunday
    _et(2026, 11, 21, 7, 0),     # Saturday
    _et(2026, 11, 26, 7, 0),     # Thanksgiving (NYSE closed)
])
def test_weekend_and_holiday_are_unchanged_the_db_drop_owns_them(when):
    # not a trading day: the guard never fires, so the row set is exactly today's
    assert len(_rows(when, rec_date=when.date())) == 1


def test_early_close_day_still_opens_at_0930():
    # Fri 2026-11-27 is an early-close day: the open is unchanged
    assert _rows(_et(2026, 11, 27, 9, 29), rec_date=date(2026, 11, 27)) == []
    assert len(_rows(_et(2026, 11, 27, 9, 30), rec_date=date(2026, 11, 27))) == 1


def test_dst_change_monday_uses_the_local_open():
    # DST began Sun 2026-03-08: Monday 09:29 EDT is 13:29 UTC, 09:30 EDT is 13:30 UTC
    assert _rows(_et(2026, 3, 9, 9, 29), rec_date=date(2026, 3, 9)) == []
    assert len(_rows(_et(2026, 3, 9, 9, 30), rec_date=date(2026, 3, 9))) == 1


def test_a_utc_stamped_clock_is_read_in_et():
    # 13:29 UTC on 2026-11-24 is 08:29 EST (pre-open); 14:30 UTC is 09:30 EST (open)
    assert _rows(datetime(2026, 11, 24, 13, 29, tzinfo=timezone.utc)) == []
    assert len(_rows(datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))) == 1


def test_a_utc_evening_that_is_still_the_same_et_day_after_the_open():
    # 2026-11-24 23:30 UTC = 18:30 EST: after the open, rows written
    assert len(_rows(datetime(2026, 11, 24, 23, 30, tzinfo=timezone.utc))) == 1


def test_a_naive_clock_is_a_caller_bug_not_a_silent_pass():
    with pytest.raises(ValueError):
        _rows(datetime(2026, 11, 24, 8, 0))


def test_the_guard_does_not_change_which_cards_become_rows():
    cards = CARDS + [{"ticker": "BBB", "action": "NEAR_ENTRY", "price": 5.0, "score": 60.0},
                     {"ticker": "CCC", "action": "ENTER_NOW", "price": 7.0, "score": 66.0}]
    after_open = rh.build_enter_now_rows(cards, set(), date(2026, 11, 24), {},
                                         now_et=_et(2026, 11, 24, 10, 0))
    legacy = rh.build_enter_now_rows(cards, set(), date(2026, 11, 24), {})
    assert after_open == legacy and [r["ticker"] for r in legacy] == ["AAA", "CCC"]


def test_the_app_passes_its_et_clock_with_no_comparison():
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8")
    window = src[src.index("build_enter_now_rows("):][:400]
    assert "now_et=_now_et()" in window

"""R2-A A1: HolidayPremarket. `is_premarket_at` is False on any non-trading day (weekend
or NYSE holiday); `evening_debrief._next_trading_day` uses the NYSE calendar."""
from datetime import date, datetime, timezone

import pytest

from stock_analyzer import evening_debrief, premarket
from stock_analyzer.market_time import ET

pytestmark = pytest.mark.fast


def _et(y, m, d, h, mi=0):
    return ET.localize(datetime(y, m, d, h, mi))


@pytest.mark.parametrize("now,expected", [
    (_et(2026, 12, 2, 8, 0), True),       # a plain Wednesday morning
    (_et(2026, 12, 2, 4, 0), True),       # window start is inclusive
    (_et(2026, 12, 2, 3, 59), False),     # before 04:00
    (_et(2026, 12, 2, 9, 29), True),
    (_et(2026, 12, 2, 9, 30), False),     # the open
    (_et(2026, 12, 2, 21, 0), False),     # after hours
    (_et(2026, 11, 28, 8, 0), False),     # Saturday
    (_et(2026, 11, 29, 8, 0), False),     # Sunday
    (_et(2026, 11, 26, 8, 0), False),     # Thanksgiving
    (_et(2026, 12, 25, 8, 0), False),     # Christmas
    (_et(2027, 1, 1, 8, 0), False),       # New Year's Day
    (_et(2026, 11, 27, 8, 0), True),      # early-close day is still a session
    (_et(2026, 12, 24, 8, 0), True),
    (_et(2026, 11, 1, 8, 0), False),      # Sunday of the fall DST change
    (_et(2027, 3, 14, 8, 0), False),      # Sunday of the spring DST change
    (_et(2026, 11, 2, 8, 0), True),       # Monday after the fall change
    (_et(2027, 3, 15, 8, 0), True),
])
def test_is_premarket_at_matrix(now, expected):
    assert premarket.is_premarket_at(now) is expected


def test_is_premarket_at_reads_the_et_clock_from_a_utc_value():
    # 02:00 UTC on Wed 2026-12-02 is 21:00 ET Tue 12-01: after hours, not pre-market.
    assert premarket.is_premarket_at(datetime(2026, 12, 2, 2, 0, tzinfo=timezone.utc)) is False
    # 13:00 UTC on Thu 2026-11-26 is 08:00 ET on Thanksgiving: closed.
    assert premarket.is_premarket_at(datetime(2026, 11, 26, 13, 0, tzinfo=timezone.utc)) is False
    # 13:00 UTC on Wed 2026-12-02 is 08:00 ET: pre-market.
    assert premarket.is_premarket_at(datetime(2026, 12, 2, 13, 0, tzinfo=timezone.utc)) is True


def test_is_premarket_at_never_raises_on_bad_input():
    assert premarket.is_premarket_at(None) is False
    assert premarket.is_premarket_at(datetime(2026, 12, 2, 8, 0)) is False   # naive: can't read


def test_is_premarket_uses_the_clock_through_the_pure_helper(monkeypatch):
    class _FakeDT:
        @staticmethod
        def now(tz=None):
            return _et(2026, 12, 25, 8, 0)
    monkeypatch.setattr(premarket, "datetime", _FakeDT)
    assert premarket.is_premarket() is False


@pytest.mark.parametrize("d,expected", [
    (date(2026, 11, 25), date(2026, 11, 27)),   # Wed before Thanksgiving -> Fri
    (date(2026, 12, 24), date(2026, 12, 28)),   # Thu 12-24 -> Mon (12-25 holiday, weekend)
    (date(2026, 12, 31), date(2027, 1, 4)),     # Thu -> Mon (1-1 holiday, weekend)
    (date(2026, 12, 2), date(2026, 12, 3)),     # plain weekday
    (date(2026, 12, 4), date(2026, 12, 7)),     # Friday -> Monday
    (date(2026, 11, 28), date(2026, 11, 30)),   # Saturday -> Monday
    (date(2026, 11, 26), date(2026, 11, 27)),   # a holiday itself -> next session
])
def test_evening_debrief_next_trading_day_uses_the_nyse_calendar(d, expected):
    assert evening_debrief._next_trading_day(d) == expected

"""cron_fire_day.counts_as_run: an off-day run of a weekly lane does not count.

ThesisLaneKilledByDeploy (owner decision 2026-12-08): a thesis / maintenance run
on the wrong ET calendar day without ALERT_FORCE=1 writes no heartbeat and no
healthcheck ping, so a missed Sunday stays visible. Calendar weekday in ET,
never trading day; daily lanes always count.
"""
from datetime import datetime, timezone

import pytest

from stock_analyzer import cron_fire_day as cfd
from stock_analyzer import market_time, system_health

pytestmark = pytest.mark.fast

ET = market_time.ET


def _et(y, m, d, hh=12, mm=0):
    return ET.localize(datetime(y, m, d, hh, mm))


def test_thesis_counts_on_sunday_evening():
    assert cfd.counts_as_run("thesis", _et(2026, 12, 6, 18, 2), False) is True


def test_thesis_off_day_monday_morning_does_not_count():
    assert cfd.counts_as_run("thesis", _et(2026, 12, 7, 7, 42), False) is False


def test_force_always_counts():
    assert cfd.counts_as_run("thesis", _et(2026, 12, 7, 7, 42), True) is True
    assert cfd.counts_as_run("maintenance", _et(2026, 12, 7, 7, 42), True) is True


def test_utc_aware_instant_is_converted_to_et():
    # Mon 00:30Z is still Sunday 19:30 EST
    assert cfd.counts_as_run(
        "thesis", datetime(2026, 12, 7, 0, 30, tzinfo=timezone.utc), False) is True
    # Mon 05:30Z is Monday 00:30 EST
    assert cfd.counts_as_run(
        "thesis", datetime(2026, 12, 7, 5, 30, tzinfo=timezone.utc), False) is False


def test_dst_change_days():
    # fall back: Sun 2026-11-01 23:00Z = 18:00 EST (still Sunday)
    assert cfd.counts_as_run(
        "thesis", datetime(2026, 11, 1, 23, 0, tzinfo=timezone.utc), False) is True
    # spring forward: Sun 2027-03-14 23:00Z = 19:00 EDT (still Sunday)
    assert cfd.counts_as_run(
        "thesis", datetime(2027, 3, 14, 23, 0, tzinfo=timezone.utc), False) is True
    # the Saturday before the spring-forward Sunday is an off day for thesis
    assert cfd.counts_as_run("thesis", _et(2027, 3, 13, 20, 0), False) is False


def test_holiday_monday_is_still_an_off_day_for_thesis():
    # MLK Day 2027-01-18: calendar weekday, not trading day, decides
    assert cfd.counts_as_run("thesis", _et(2027, 1, 18, 9, 0), False) is False


def test_maintenance_counts_on_saturday_only():
    assert cfd.counts_as_run("maintenance", _et(2026, 12, 25, 10, 0), False) is False  # Fri
    assert cfd.counts_as_run("maintenance", _et(2026, 12, 26, 10, 0), False) is True   # Sat


@pytest.mark.parametrize("lane", ["premarket", "scan", "intraday", "eod", "broker"])
@pytest.mark.parametrize("when", [
    _et(2026, 12, 5, 8, 0),    # Saturday
    _et(2026, 12, 6, 8, 0),    # Sunday
    _et(2027, 1, 18, 8, 0),    # market holiday
])
def test_daily_lanes_always_count(lane, when):
    assert cfd.counts_as_run(lane, when, False) is True


@pytest.mark.parametrize("lane", ["debrief", "monthly"])
def test_manual_modes_always_count(lane):
    assert cfd.counts_as_run(lane, _et(2026, 12, 8, 8, 0), False) is True


def test_naive_datetime_is_treated_as_et():
    assert cfd.counts_as_run("thesis", datetime(2026, 12, 6, 20, 0), False) is True
    assert cfd.counts_as_run("thesis", datetime(2026, 12, 7, 20, 0), False) is False


def test_never_raises_and_counts_on_garbage():
    assert cfd.counts_as_run("thesis", None, False) is True
    assert cfd.counts_as_run("thesis", "not a date", False) is True


def test_off_day_line_names_lane_day_and_remedy():
    line = cfd.off_day_line("thesis", _et(2026, 12, 7, 7, 42))
    assert line.startswith("thesis: off-day run (Mon ET) without ALERT_FORCE=1")
    assert "no heartbeat or healthcheck ping" in line
    assert "a missed Sunday stays visible" in line
    assert "Set ALERT_FORCE=1 to re-run it." in line
    assert "a missed Saturday" in cfd.off_day_line("maintenance", _et(2026, 12, 7, 7, 42))
    cfd.off_day_line("thesis", None)   # never raises


def test_weekday_map_matches_system_health_lanes():
    weekly = {ln.key: ln.fire_weekday for ln in system_health._LANES if ln.kind == "weekly"}
    assert cfd.WEEKLY_FIRE_WEEKDAY == weekly

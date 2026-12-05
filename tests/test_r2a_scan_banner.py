"""R2-A A4: `scan_freshness.hold_banner` words the return of new picks by the clock.
"after today's scan (about 9:45 AM ET)" is only true before the scan slot on a trading day."""
from datetime import date, datetime

import pytest

from stock_analyzer import scan_freshness as sf
from stock_analyzer.market_time import ET

pytestmark = pytest.mark.fast


def _et(y, m, d, h, mi=0):
    return ET.localize(datetime(y, m, d, h, mi))


_SCANNED = _et(2026, 12, 1, 9, 50)


def _decision(why):
    return {"state": sf.STATE_STALE, "why": why, "scanned_at_et": _SCANNED,
            "scan_session": date(2026, 12, 1), "next_session": date(2026, 12, 3)}


_EARLY = "after today's scan (about 9:45 AM ET)"
_LATE = "after the next scan or a 🔄 Refresh Signals"


@pytest.mark.parametrize("why", ["older_session", "before_open_scan"])
@pytest.mark.parametrize("now,early", [
    (_et(2026, 12, 2, 9, 0), True),         # trading day, before the slot
    (_et(2026, 12, 2, 9, 44), True),
    (_et(2026, 12, 2, 9, 45), False),       # the slot itself has passed
    (_et(2026, 12, 2, 9, 50), False),
    (_et(2026, 12, 2, 15, 0), False),       # the cron scan failed: 15:00
    (_et(2026, 12, 2, 21, 0), False),       # after hours
    (_et(2026, 12, 5, 11, 0), False),       # Saturday
    (_et(2026, 11, 26, 8, 0), False),       # Thanksgiving, early morning: no scan today
    (_et(2026, 12, 25, 8, 0), False),       # Christmas
    (_et(2027, 1, 1, 8, 0), False),         # New Year's Day
    (_et(2026, 11, 27, 9, 0), True),        # early-close day, before the slot
    (_et(2026, 12, 24, 9, 0), True),
    (_et(2026, 11, 1, 8, 0), False),        # Sunday of the fall DST change
    (_et(2027, 3, 15, 9, 0), True),         # Monday after the spring change
])
def test_older_session_and_before_open_scan_wording(why, now, early):
    b = sf.hold_banner(_decision(why), now_et=now)
    assert (_EARLY in b) is early
    assert (_LATE in b) is (not early)


@pytest.mark.parametrize("now,early", [
    (_et(2026, 12, 2, 8, 0), True),
    (_et(2026, 12, 2, 9, 50), False),
    (_et(2026, 12, 5, 8, 0), False),
])
def test_no_meta_and_pre_open_wording(now, early):
    nm = sf.hold_banner({"state": sf.STATE_UNKNOWN, "why": "no_meta"}, now_et=now)
    po = sf.hold_banner(_decision("pre_open"), now_et=now)
    assert (_EARLY in nm) is early and (_LATE in nm) is (not early)
    assert ("(about 9:45 AM ET)" in po) is early and ("9:45" not in po) is (not early)


def test_utc_clock_is_read_in_et():
    from datetime import timezone
    # 02:00 UTC Thu 12-03 is 21:00 ET Wed 12-02: after the slot.
    b = sf.hold_banner(_decision("older_session"),
                       now_et=datetime(2026, 12, 3, 2, 0, tzinfo=timezone.utc))
    assert _LATE in b


def test_default_clock_and_unreadable_clock_never_raise():
    assert isinstance(sf.hold_banner(_decision("older_session")), str)
    b = sf.hold_banner(_decision("older_session"), now_et=datetime(2026, 12, 2, 9, 0))  # naive
    assert _LATE in b                      # can't read the clock: never promise a 9:45 scan


def test_fresh_and_non_dict_are_none_and_closed_day_keeps_its_own_wording():
    now = _et(2026, 12, 2, 9, 0)
    assert sf.hold_banner({"state": sf.STATE_FRESH}, now_et=now) is None
    assert sf.hold_banner(None, now_et=now) is None
    b = sf.hold_banner(_decision("closed_day"), now_et=_et(2026, 12, 5, 9, 0))
    assert "Market closed today" in b and "next scan Thu Dec 3 about 9:45 AM ET" in b

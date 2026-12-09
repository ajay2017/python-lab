"""Does a cron invocation count as a run of its lane? (pure, no I/O)

A weekly lane (thesis: Sunday, maintenance: Saturday) invoked on any other ET
calendar day, without ALERT_FORCE=1, is an off-day run: it does no work (the
sub-job weekday guards skip it), so it must not write a heartbeat or ping
healthchecks.io either. A skip heartbeat from the wrong day made a missed
Sunday read as healthy on 🩺 System Trust (ThesisLaneKilledByDeploy, owner
decision 2026-12-08). Daily lanes and the manual `debrief` / `monthly` modes
always count: a daily-lane skip is still proof the scheduler fired.

ET CALENDAR weekday, never trading day: the weekly lanes fire on a Sunday or
Saturday, which are never trading days.
"""
from __future__ import annotations

from datetime import datetime

from stock_analyzer import market_time

# Lane key -> ET weekday it fires on (Mon=0..Sun=6). Mirrors
# `system_health._LANES` `fire_weekday`; tests/test_cron_fire_day.py pins them.
WEEKLY_FIRE_WEEKDAY = {"thesis": 6, "maintenance": 5}

_DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_FULL_DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
                   "Saturday", "Sunday")


def _to_et(now_et: datetime) -> datetime:
    if now_et.tzinfo is None:
        return market_time.ET.localize(now_et)
    return now_et.astimezone(market_time.ET)


def counts_as_run(lane: str, now_et: datetime, force: bool) -> bool:
    """True when this invocation should dispatch and record a heartbeat.
    Never raises: any internal error counts as a run (the old behaviour)."""
    try:
        if force:
            return True
        want = WEEKLY_FIRE_WEEKDAY.get(lane)
        if want is None:
            return True
        return _to_et(now_et).weekday() == want
    except Exception:  # noqa: BLE001 - a guard must never block a lane
        return True


def off_day_line(lane: str, now_et: datetime) -> str:
    """The one log line for an off-day run (what was skipped and how to re-run)."""
    try:
        day = _DAY_NAMES[_to_et(now_et).weekday()]
    except Exception:  # noqa: BLE001
        day = "?"
    try:
        missed = _FULL_DAY_NAMES[WEEKLY_FIRE_WEEKDAY[lane]]
    except Exception:  # noqa: BLE001
        missed = "run"
    return (f"{lane}: off-day run ({day} ET) without ALERT_FORCE=1 — nothing run; "
            f"no heartbeat or healthcheck ping, so a missed {missed} stays visible. "
            f"Set ALERT_FORCE=1 to re-run it.")

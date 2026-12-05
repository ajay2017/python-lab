"""When the Brief's "act before close" wording is true (R2-A A2, ActBeforeCloseClosed).

The Brief's sell-side triggers ("Already flagged: act before close", "Confirm before
close") are only right during regular hours of a trading day. On a weekend, an NYSE
holiday, before the open or after the close, the next chance to act is the next
session's open, so the text must say that (seen live Sat 2026-11-28).

Pure: the clock is passed in (``session_phase.phase`` owns "regular hours": 09:30 ET up
to the close, 16:00 or the early close in ``NYSE_EARLY_CLOSES``). Never raises.
"""
from __future__ import annotations

from stock_analyzer import session_phase

_IN_SESSION = "before close"
_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def act_by_phrase(now_et) -> str:
    """``"before close"`` during regular hours of a trading day; otherwise
    ``"at tomorrow's open"`` / ``"at {Weekday}'s open"`` (the next session's open), or
    ``"at today's open"`` on a trading day before 09:30 ET. A clock that isn't an aware
    datetime (or a calendar that can't be read) keeps the legacy ``"before close"``."""
    try:
        ph = session_phase.phase(now_et)
        name = ph["phase"]
        if name == session_phase.OPEN or name == session_phase.UNKNOWN:
            return _IN_SESSION
        if name == session_phase.PRE_OPEN:
            return "at today's open"
        nxt = ph["next_session"]
        if nxt is None:
            return _IN_SESSION
        today = now_et.astimezone(session_phase.ET).date()
        if (nxt - today).days == 1:
            return "at tomorrow's open"
        return f"at {_WEEKDAYS[nxt.weekday()]}'s open"
    except Exception:
        return _IN_SESSION

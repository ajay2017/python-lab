"""Closed-day / outside-hours wording for two display surfaces (pure, no I/O).

R2-B (holidays and dates before 2026-12-24), display only:

* ``debrief_mode`` / ``debrief_closed_text``: the Home page's Evening Debrief read like a
  trading day on a weekend or an NYSE holiday ("full debrief unlocks at 3:30 PM ET", "may
  have drifted from open").  A closed day is its own mode, naming the last session.
* ``tile_session_label`` / ``moves_basis_text``: the Markets dock's index tiles show the
  LAST session's move before the open, after the close, and on closed days, while the
  footer said "prices live".  The label names the session the move belongs to.

The calendar is the repo's own: ``data.is_trading_day`` / ``previous_trading_day`` for the
debrief, ``session_phase.phase`` (one definition of "the market is open", early closes
included) for the tiles.  Every function never raises.  ``now_et`` is always passed in.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from stock_analyzer import session_phase
from stock_analyzer.constants import NYSE_REGULAR_CLOSE_ET
from stock_analyzer.data import is_trading_day, previous_trading_day
from stock_analyzer.market_time import ET

CLOSED = "closed"
PREVIEW = "preview"
FULL = "full"

# The Evening Debrief's preview -> full switch on a NORMAL day, 3:30 PM ET as an ET hour
# (15.5). It was a literal in app.py and constants.py has no equivalent, so it moves here
# unchanged (not a new decision value). The rule is "full = 30 minutes before the close":
# the 30 is derived from this hour and the regular close (`NYSE_REGULAR_CLOSE_ET`), so on
# an early-close day (`NYSE_EARLY_CLOSES`) it moves with that day's real close.
_FULL_DEBRIEF_FROM_HOUR_ET = 15.5
_FULL_DEBRIEF_LEAD = timedelta(
    minutes=NYSE_REGULAR_CLOSE_ET[0] * 60 + NYSE_REGULAR_CLOSE_ET[1]
    - round(_FULL_DEBRIEF_FROM_HOUR_ET * 60))

_WEEKDAY_FORM_MAX_DAYS_BACK = 6   # beyond this a bare weekday is ambiguous: use "Nov 20"


def _et_clock(now_et) -> "datetime | None":
    """`now_et` as an ET datetime (a naive one is read as ET wall time), else None."""
    if not isinstance(now_et, datetime):
        return None
    if now_et.tzinfo is None or now_et.tzinfo.utcoffset(now_et) is None:
        return now_et
    return now_et.astimezone(ET)


def _day_label(d: date) -> str:
    """"Fri Nov 27" (no zero padding, portable: %-d isn't available on Windows)."""
    return f"{d.strftime('%a %b')} {d.day}"


def _clock_text(t: datetime) -> str:
    """"1:00 PM" / "12:30 PM" / "4:00 PM" (no zero padding, portable)."""
    h12 = t.hour % 12 or 12
    return f"{h12}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"


def day_label(d: date) -> str:
    """Public wrapper of `_day_label`: "Fri Nov 27" (the weekly debrief's standing lines)."""
    return _day_label(d)


def clock_text(t: datetime) -> str:
    """Public wrapper of `_clock_text`: "9:45 AM" / "1:00 PM"."""
    return _clock_text(t)


def debrief_mode(now_et) -> dict:
    """``{"mode", "last_session", "hours_to_full", "unlock_et", "close_et", "after_close"}`` for the
    Evening Debrief.

    ``closed`` on any non-trading day (weekend or NYSE holiday) at any hour, with
    ``last_session`` the previous trading day; else ``preview`` until 30 minutes before
    that day's REAL close (15:30 ET on a normal day, 12:30 on a 13:00 early close, with
    ``hours_to_full`` counting to ``unlock_et``) and ``full`` from then on.  ``close_et``
    is the day's close.  Never raises; a value that isn't a datetime reads as ``preview``
    with no times."""
    blank = {"mode": PREVIEW, "last_session": None, "hours_to_full": None,
             "unlock_et": None, "close_et": None, "after_close": False}
    try:
        t = _et_clock(now_et)
        if t is None:
            return blank
        if t.tzinfo is None:
            t = ET.localize(t)
        d = t.date()
        if not is_trading_day(d):
            return {**blank, "mode": CLOSED, "last_session": previous_trading_day(d)}
        close = session_phase.session_close(d)
        unlock = close - _FULL_DEBRIEF_LEAD
        if t >= unlock:
            return {**blank, "mode": FULL, "unlock_et": unlock, "close_et": close,
                    "after_close": t >= close}
        return {**blank, "hours_to_full": (unlock - t).total_seconds() / 3600,
                "unlock_et": unlock, "close_et": close}
    except Exception:
        return blank


def debrief_mode_text(mode: dict, now_str: str) -> str:
    """The Debrief header's sentence for a ``debrief_mode`` result; `now_str` is the
    already-formatted "As of ..." clock.  Closed day: the last-session line.  Preview: the
    real unlock time and the hours left.  Full: "Market closes at {close} ET" before the
    close, "Market closed at {close} ET" from it, both naming the day's real close."""
    mode = mode or {}
    m = mode.get("mode")
    if m == CLOSED:
        return f"As of {now_str}. {debrief_closed_text(mode.get('last_session'))}"
    unlock, close = mode.get("unlock_et"), mode.get("close_et")
    if m == FULL:
        if close is None:
            return f"As of {now_str}. This is the day's closing review."
        verb = "closed" if mode.get("after_close") else "closes"
        return (f"As of {now_str}. Market {verb} at {_clock_text(close)} ET. "
                f"This is the day's closing review.")
    if unlock is None or mode.get("hours_to_full") is None:
        return f"As of {now_str}. Numbers below are mid-day snapshots."
    return (f"As of {now_str} — full debrief unlocks at {_clock_text(unlock)} ET "
            f"({mode['hours_to_full']:.1f}h from now). Numbers below are mid-day snapshots.")


def debrief_closed_text(last_session) -> str:
    """The closed-day line that replaces the preview's unlock countdown."""
    if isinstance(last_session, date):
        return (f"Market closed today. The last session was {_day_label(last_session)}; "
                f"the numbers below are from its close.")
    return "Market closed today. The numbers below are from the last session's close."


def session_close_label(session: date, today: date) -> str:
    """"Mon close", or "Nov 20 close" when the session is more than 6 calendar days back
    (a weekday name alone would be ambiguous)."""
    if (today - session).days > _WEEKDAY_FORM_MAX_DAYS_BACK:
        return f"{session.strftime('%b')} {session.day} close"
    return f"{session.strftime('%a')} close"


def tile_session_label(now_et) -> "str | None":
    """None during regular hours of a trading day (the tiles are live); otherwise the
    label of the session the tiles' move belongs to ("Mon close"): the previous trading
    day before the open and on a closed day, today from the close.  None for a clock that
    isn't an aware datetime too (the caller keeps its text unchanged).  Never raises."""
    try:
        p = session_phase.phase(now_et)
        if p["phase"] in (session_phase.OPEN, session_phase.UNKNOWN):
            return None
        sess = p["session"]
        if not isinstance(sess, date):
            return None
        return session_close_label(sess, now_et.astimezone(ET).date())
    except Exception:
        return None


def moves_basis_text(label: str) -> str:
    """The footer clause that replaces "prices live" outside market hours."""
    return f"moves are from the {label}"

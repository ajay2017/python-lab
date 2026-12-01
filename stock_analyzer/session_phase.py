"""Which part of the trading day "now" is in, and when a page built in one part is stale
in another (round (b) C1, docs/plans/grow-not-buying-day.md section 1.1 / 1.2).

Five phases of an ET clock reading:

* ``pre_open``    a trading day before 09:30 ET;
* ``open``        a trading day from 09:30 ET up to (not including) its close;
* ``after_close`` a trading day at or after its close: 16:00 ET (``NYSE_REGULAR_CLOSE_ET``),
                  or the half-day close in ``NYSE_EARLY_CLOSES`` (13:00 on 2026-12-24);
* ``closed_day``  a weekend or an NYSE holiday;
* ``unknown``     a clock that is not an aware datetime, or a calendar that couldn't be read.

The open is ``session_label.price_move_session`` / ``SESSION_OPEN`` (one rule for "today's
session has begun" across the app); the close is ``trade_entry_checks.session_hours(d)[1]``
(built with ``localize``, so it is right on both sides of a DST change).  Grow Today's
after-close hold (``tone_freshness._not_today_hold``) and the Home page's rerun watchdog
both read this module, so "the market is open" has ONE definition: ``_not_today_hold`` is
None exactly when ``phase(t)["phase"] == "open"`` (test-pinned).

Pure: no clock (``now_et`` is always passed in), no streamlit, no db, no network.  Every
function here never raises; a clock or calendar it can't read is ``unknown`` / False.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from stock_analyzer import session_label, trade_entry_checks
from stock_analyzer.data import is_trading_day
from stock_analyzer.market_time import ET

PRE_OPEN = "pre_open"
OPEN = "open"
AFTER_CLOSE = "after_close"
CLOSED_DAY = "closed_day"
UNKNOWN = "unknown"

_NEXT_SESSION_WALK_DAYS = 10   # bounded so a broken calendar can never loop forever


def _aware_et(v) -> "datetime | None":
    """`v` as an ET datetime, or None when it is not an aware datetime."""
    if not isinstance(v, datetime) or v.tzinfo is None or v.tzinfo.utcoffset(v) is None:
        return None
    return v.astimezone(ET)


def _next_session_after(d: date) -> "date | None":
    """The first trading day strictly after `d`, or None inside the bounded walk."""
    x = d
    for _ in range(_NEXT_SESSION_WALK_DAYS):
        x = x + timedelta(days=1)
        if is_trading_day(x):
            return x
    return None


def session_close(d) -> datetime:
    """The close of trading day `d` as an aware ET datetime.

    RAISES (ValueError / whatever the calendar raises) when `d` isn't a date or isn't a
    trading day: a caller that must fail closed (`tone_freshness`) wants the exception."""
    hours = trade_entry_checks.session_hours(d)
    if hours is None:
        raise ValueError("not a trading day")
    return hours[1]


def phase(now_et) -> dict:
    """``{"phase", "session", "close_et", "next_session"}`` for the clock reading `now_et`.

    ``session`` is the session the S&P 500 move at this time belongs to
    (``price_move_session``: today once the open has passed, else the last completed
    session); ``close_et`` is today's close (None unless a trading day); ``next_session``
    the first trading day after today.  A naive or non-datetime `now_et` is ``unknown``.
    Never raises."""
    unknown = {"phase": UNKNOWN, "session": None, "close_et": None, "next_session": None}
    try:
        t = _aware_et(now_et)
        if t is None:
            return unknown
        d = t.date()
        is_today, sess = session_label.price_move_session(t)
        nxt = _next_session_after(d)
        if not is_trading_day(d):
            return {"phase": CLOSED_DAY, "session": sess, "close_et": None, "next_session": nxt}
        hours = trade_entry_checks.session_hours(d)
        if hours is None:                      # the two calendars disagree: say so, never guess
            return unknown
        close = hours[1]
        if not is_today:
            return {"phase": PRE_OPEN, "session": sess, "close_et": close, "next_session": nxt}
        name = AFTER_CLOSE if t >= close else OPEN
        return {"phase": name, "session": d, "close_et": close, "next_session": nxt}
    except Exception:
        return unknown


def rerun_key(built_at, now_et) -> "tuple | None":
    """The ``(built_at, phase now)`` identity of one phase-flip rerun, or None when no
    rerun is due (a naive / unreadable time, an unknown phase, or the same phase).  The
    caller stores it after firing and passes it back as ``last_fired``."""
    try:
        b, n = _aware_et(built_at), _aware_et(now_et)
        if b is None or n is None:
            return None
        pb, pn = phase(b)["phase"], phase(n)["phase"]
        if UNKNOWN in (pb, pn) or pb == pn:
            return None
        return (b.isoformat(), pn)
    except Exception:
        return None


def rerun_due(built_at, now_et, last_fired) -> bool:
    """True once per (built_at, phase): the phase at `now_et` differs from the phase at
    `built_at` (a flip across 09:30, the close, or into a weekend), and that
    (built_at, phase) hasn't already fired (``last_fired`` is the key the caller stored).
    False for a naive time.  ``built_at`` is set only on a SUCCESSFUL build, so without
    the once-per-key guard a failed rebuild would loop every minute.  Never raises."""
    key = rerun_key(built_at, now_et)
    return key is not None and key != last_fired

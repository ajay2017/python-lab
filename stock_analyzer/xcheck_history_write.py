"""Which way the day's price cross-check history row is written (ESDP O4 F10/Q2a,
c:/tmp/planner_1230/esdp_o4_v11.md section 3.1).

🏠 Home writes one ``price_xcheck_history`` row per held name per ET day.  Since F10 each row
carries the measurement time (``measured_at``) and both sources' prior closes, so the stop-dispute
lag read can grade it.  That read needs the IN-SESSION reading of the day, so the write is
phase-aware (``write_mode(measured_at, check_date)``):

* ``"skip"``             the stamp is an aware datetime whose ET date is not the row's day: a
                         cached measurement from the previous evening written just after midnight.
                         It would mislabel the day for every reader, so nothing is written (the
                         caller also leaves its once-a-day flag unset, so the same session writes
                         the day's row at its first render after that cached read expires);
* ``"overwrite"``        the stamp is aware, on the row's day, and taken while the market was open
                         (``session_phase`` phase ``open``): it replaces the day's row;
* ``"insert_if_absent"`` anything else: an after-close, pre-open or closed-day reading on the same
                         date, or a stamp that can't be dated (naive, a str, None), or a
                         ``check_date`` that can't be read.  The row is written only when the day
                         has none, so an evening reading never replaces the in-session one.

``check_date`` is a ``date`` or an ISO ``"YYYY-MM-DD"`` str (the app passes a str); a ``datetime``
is reduced with ``.date()`` first (``datetime`` subclasses ``date``).  A type mismatch never turns
into a skip: an unreadable ``check_date`` is ``"insert_if_absent"``, the same as an undatable stamp.

Pure: no clock, no streamlit, no db, no network.  Never raises.
"""
from __future__ import annotations

from datetime import date, datetime

from stock_analyzer import session_phase
from stock_analyzer.market_time import ET

OVERWRITE = "overwrite"
INSERT_IF_ABSENT = "insert_if_absent"
SKIP = "skip"


def _row_day(check_date) -> "date | None":
    """`check_date` as a plain date, or None when it can't be read."""
    if isinstance(check_date, datetime):        # before date: datetime subclasses date
        return check_date.date()
    if isinstance(check_date, date):
        return check_date
    if isinstance(check_date, str):
        try:
            return date.fromisoformat(check_date.strip())
        except ValueError:
            return None
    return None


def write_mode(measured_at, check_date) -> str:
    """``"overwrite"`` | ``"insert_if_absent"`` | ``"skip"`` for one history batch; see the module
    docstring.  The batch carries ONE measurement, so one stamp decides one mode for all its rows."""
    try:
        if (not isinstance(measured_at, datetime) or measured_at.tzinfo is None
                or measured_at.tzinfo.utcoffset(measured_at) is None):
            return INSERT_IF_ABSENT                 # can't be dated
        day = _row_day(check_date)
        if day is None:
            return INSERT_IF_ABSENT
        stamp = measured_at.astimezone(ET)
        if stamp.date() != day:
            return SKIP
        if session_phase.phase(stamp)["phase"] == session_phase.OPEN:
            return OVERWRITE
        return INSERT_IF_ABSENT
    except Exception:
        return INSERT_IF_ABSENT

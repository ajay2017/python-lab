"""Session wording for a price move: which session a "last move" belongs to.

Option B (docs/plans/option-b-research-decides.md), chunk C1b (ResearchTodayOnWeekend):
a 1-day move read off the last two closes belongs to the LAST SESSION, which on a weekend
or holiday visit is not "today". ``session_word`` names it ("today" / "on Fri" /
"on Dec 11"). Pure: no streamlit import, no I/O; the caller passes both dates in
(``market_time.today_et()`` for today). Never raises.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

import pandas as pd

from stock_analyzer.market_time import ET

_FALLBACK = "in the last session"
# A weekday name ("on Fri") stays unambiguous for under one week; older reads name the
# calendar date. Wording only, never a decision.
_NAMED_WEEKDAY_SPAN = timedelta(weeks=1)


def _et_date(value):
    """``value`` as an America/New_York calendar date, or None when it isn't a date.
    Naive datetimes / dates are taken as already ET; aware ones are converted first.
    Numbers (a plain RangeIndex position) and NaT are not dates."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, datetime):
        if pd.isna(value):
            return None
        if value.tzinfo is not None and value.utcoffset() is not None:
            value = value.astimezone(ET)
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return _et_date(pd.Timestamp(value).to_pydatetime())
        except Exception:
            return None
    return None


def session_word(last_bar, today) -> str:
    """Where to say a move happened: "today" when the last bar is today's session,
    "on Fri" within the previous week, "on Dec 11" beyond that, and "in the last
    session" when the bar's date is missing, unreadable or after ``today``.

    ``last_bar`` is the last price bar's index value (date, datetime or pandas
    Timestamp; an aware stamp is converted to ET first). ``today`` is an ET date."""
    try:
        bar = _et_date(last_bar)
        now = _et_date(today)
        if bar is None or now is None or bar > now:
            return _FALLBACK
        gap = now - bar
        if not gap:
            return "today"
        if gap < _NAMED_WEEKDAY_SPAN:
            return f"on {bar:%a}"
        return f"on {bar:%b} {bar.day}"
    except Exception:
        return _FALLBACK

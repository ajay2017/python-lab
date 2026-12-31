"""HistoryHoleInvisible (owner 2026-12-23, option F): trading days missing from the
MIDDLE of a price history, and the "shadow" of bars after them.

WHY
---
Yahoo's daily history can drop a whole session market-wide (2026-12-22 on 2026-12-23).
Once the previous session's bar is back, the held-stop builder's last-bar freshness
check passes, yet the ATR (an EWM) was computed over a frame with that day silently
gone. A gapped ATR can put a trailing candidate ABOVE the true one (a false sell), and
the EOD lane would store it. The stop builder therefore makes the trailing candidates
of the first N completed bars after each missing session ineligible, reads "partial"
while the last bar is inside that shadow, and never stores a result held at a gap.

This module is pure: it only finds the missing sessions and the shadow. It imports
`data` (the trading-day calendar) and `constants` only, never `held_stop`.
"""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from stock_analyzer import constants as _C
from stock_analyzer import data as _data

_ET = "America/New_York"


def _et_dates(index) -> pd.DatetimeIndex:
    """Index -> tz-naive midnight timestamps of each bar's ET session date.
    The same rule as `held_stop._et_dates` (mirrored: this module must not import it)."""
    idx = pd.DatetimeIndex(index)
    if idx.tz is not None:
        idx = idx.tz_convert(_ET).tz_localize(None)
    return idx.normalize()


def calendar_span() -> tuple[date, date]:
    """(first day, last day) the holiday calendar vouches for: Jan 1 of the earliest
    year in `NYSE_HOLIDAYS` to Dec 31 of `MARKET_CALENDAR_LAST_YEAR`. A day outside
    it can't be told from an untabled holiday, so it is never called missing."""
    years = [date.fromisoformat(str(h)).year if not isinstance(h, date) else h.year
             for h in _C.NYSE_HOLIDAYS]
    return date(min(years), 1, 1), date(int(_C.MARKET_CALENDAR_LAST_YEAR), 12, 31)


def missing_sessions(index) -> tuple[date, ...] | None:
    """The trading days strictly between the first and the last bar dates, inside
    `calendar_span()`, that have no bar. Bars dated on a non-trading day are ignored.
    Empty or single-bar input gives (). () = checked and clean; None = the check
    couldn't run (never raises: on any error it returns None, and every reader treats
    None as "unchecked", never as "no gap"). The walk starts at the later of the first
    bar date and the span start: a day before the span is never called missing, so the
    result is the same for every frame, only faster on a long one."""
    try:
        dates = _et_dates(index)
        if len(dates) < 2:
            return ()
        lo, hi = calendar_span()
        have = {ts.date() for ts in dates}
        first, last = dates.min().date(), dates.max().date()
        out: list[date] = []
        one = pd.Timedelta(days=1)
        # The loop increments before it checks, so start one day BEFORE `lo` when the
        # frame begins earlier: `lo` itself is still examined.
        d = first if first >= lo else (pd.Timestamp(lo) - one).date()
        while True:
            d = (pd.Timestamp(d) + one).date()
            if d >= last:
                break
            if lo <= d <= hi and d not in have and _data.is_trading_day(d):
                out.append(d)
        return tuple(out)
    except Exception:
        return None


def shadow_mask(index, gaps, n: int) -> np.ndarray:
    """Boolean array aligned with `index`: True for the first `n` bars dated after
    each missing session in `gaps`. `n <= 0` or no gaps: all False."""
    size = len(index)
    mask = np.zeros(size, dtype=bool)
    if size == 0 or not gaps or int(n) <= 0:
        return mask
    dates = _et_dates(index)
    for g in gaps:
        after = np.flatnonzero(np.asarray(dates > pd.Timestamp(g)))
        mask[after[:int(n)]] = True
    return mask


def live_gap(index, n: int) -> bool:
    """True when the LAST bar of `index` is inside a shadow (a missing session lies
    before it by fewer than `n` bars), or when the gap check couldn't run (None)."""
    gaps = missing_sessions(index)
    if gaps is None:
        # the check couldn't run: True = "not fresh, re-read" for the one caller
        # (`stale_history_refetch`); a re-read costs only a fetch
        return True
    if not gaps:
        return False
    mask = shadow_mask(index, gaps, n)
    return bool(len(mask) and mask[-1])

"""Shared trim share-count helpers and the earnings-week overweight trim rule.

Pure logic — no Streamlit, no I/O. Owner decisions:
  * 2026-10-23: no surface proposes a trim that sizes 0 shares (floor, never
    round a sub-share excess UP to 1). Migrated 2026-10-25: the Brief's
    earnings / profit-lock / deterioration items, the earnings playbook, macro
    PROTECT text and Signals' concentration trim. Migrated 2026-10-28: the
    Brief's weak-large TRIM_TO_TARGET and PROTECTIVE_TRIM, and Signals'
    "review" half_shares.
  * 2026-10-25 (Option A): in earnings week (0 <= days <= EARNINGS_IMMINENT_DAYS)
    ONE rule sizes the overweight trim — the Brief's: fires above the
    position-count-aware floor and trims to EARNINGS_OVERWEIGHT_TRIM_TO_PCT.
"""
from __future__ import annotations

import math
from datetime import date

from stock_analyzer import earnings_date as _earnings_date
from stock_analyzer import report_window as _report_window
from stock_analyzer.constants import (
    EARNINGS_IMMINENT_DAYS,
    EARNINGS_OVERWEIGHT_TOLERANCE_PP,
    EARNINGS_OVERWEIGHT_TRIM_CEILING_PCT,
    EARNINGS_OVERWEIGHT_TRIM_PCT,
    EARNINGS_OVERWEIGHT_TRIM_TO_PCT,
    SINGLE_NAME_CEILING,
    SINGLE_NAME_TRIM_TRIGGER,
)


# Fractional-share precision of broker quantities; cleans float noise (2.3 - 0.3).
# Not a policy threshold (same idea as entry_rr._RR_CANON_DIGITS).
_SHARE_DP = 6


def _num(v) -> float | None:
    """Finite float or None (None / NaN / inf / non-numeric)."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def exact_shares(row) -> float:
    """Held share count for SIZING / sell-all text from a port_df row (dict or
    Series): "Shares Exact" when present and finite, else "Shares", else 0.0.
    "Shares" stays int-truncated as the Today's-P&L snapshot baseline, so a
    fractional holding (2.95 sh, a 0.4-sh DRIP lot) is only visible here.
    Non-finite / negative -> 0.0.
    """
    for key in ("Shares Exact", "Shares"):
        try:
            v = row[key]
        except (KeyError, IndexError, TypeError):
            continue
        x = _num(v)
        if x is not None:
            return round(x, _SHARE_DP) if x > 0 else 0.0
    return 0.0


def fmt_shares(x) -> str:
    """Share count for text, from the same _SHARE_DP rounding as exact_shares:
    whole -> "10" / "1,200"; fractional up to _SHARE_DP decimals, trailing zeros
    stripped, thousands separators ("2.95", "0.4", "1,200.5"); None / NaN / <= 0 -> "0"."""
    v = _num(x)
    if v is None:
        return "0"
    r = round(v, _SHARE_DP)
    if r <= 0:
        return "0"
    if r == int(r):
        return f"{int(r):,}"
    whole, frac = f"{r:.{_SHARE_DP}f}".split(".")
    return f"{int(whole):,}.{frac.rstrip('0')}"


def shares_to_trim(shares: float, weight_pct: float, target_pct: float) -> int:
    """Whole shares to sell to take a position from weight_pct down to target_pct.

    Floored (never rounded up); 0 when there is no excess or the input is bad.
    """
    s, w, t = _num(shares), _num(weight_pct), _num(target_pct)
    if s is None or w is None or t is None:
        return 0
    if s <= 0 or t < 0 or w <= t:
        return 0
    return max(0, math.floor(s * (w - t) / w))


def shares_for_dollars(dollars: float, price: float) -> int:
    """Whole shares worth at most `dollars` at `price`, floored; 0 for bad input."""
    d, p = _num(dollars), _num(price)
    if d is None or p is None or d <= 0 or p <= 0:
        return 0
    return max(0, math.floor(d / p))


def fraction_trim_shares(shares: float, pct: float) -> int:
    """Whole shares in `pct`% of `shares`, floored; 0 for bad input."""
    s, p = _num(shares), _num(pct)
    if s is None or p is None or s <= 0 or p <= 0:
        return 0
    return max(0, math.floor(s * p / 100))


def earnings_overweight_floor(n_positions: int) -> float:
    """Equal-weight + EARNINGS_OVERWEIGHT_TOLERANCE_PP buffer, clamped to
    [EARNINGS_OVERWEIGHT_TRIM_PCT, EARNINGS_OVERWEIGHT_TRIM_CEILING_PCT]. A flat
    threshold assumes a fixed portfolio size; this scales with however many
    positions are actually held, while still capping binary earnings-event
    exposure even for a deliberately concentrated book.
    """
    if n_positions <= 0:
        return EARNINGS_OVERWEIGHT_TRIM_PCT
    eq_target = 100.0 / n_positions
    return max(EARNINGS_OVERWEIGHT_TRIM_PCT,
               min(eq_target + EARNINGS_OVERWEIGHT_TOLERANCE_PP, EARNINGS_OVERWEIGHT_TRIM_CEILING_PCT))


def days_to_earnings(earn_str, today) -> int | None:
    """Days from `today` (a date) to a "%Y-%m-%d" earnings string; None if missing/bad."""
    if not earn_str:
        return None
    # Same parse as daily_briefing._days_until (date.fromisoformat on the first
    # 10 chars), so a datetime-suffixed string can't put a ticker inside the
    # window on one surface and outside it on another.
    try:
        d = date.fromisoformat(str(earn_str)[:10])
        return (d - today).days
    except (TypeError, ValueError):
        return None


def day0_report_state(data, earn, days, now_et) -> dict | None:
    """The `report_window.state` of a name whose report is today (days == 0) or a session or
    more ahead and still actionable (ReportDayAhead: days >= 1 and the result carries `ahead`),
    else None (a past date, no days, no clock, or a later date the rule leaves alone). The name
    is historical: it now covers the day-ahead states too. The timing comes from the bundle's
    earnings stamp. days == 0 while the clock's own date is earlier (the caller's "today" is
    ahead of the clock) returns the NOT_TODAY dict, as before ReportDayAhead."""
    if now_et is None or days is None or days < 0:
        return None
    iso = str(earn)[:10]
    when = _earnings_date.timing_for(data, iso)
    st = _report_window.state(iso, when, now_et)
    if days == 0:
        return _report_window.not_today(when) if st.get("ahead") else st
    return st if st.get("ahead") else None


def earnings_days_by_ticker(held_data: dict | None, today, now_et=None) -> dict[str, int]:
    """Upper-cased ticker -> days to earnings, skipping missing / unparseable dates.

    `now_et` (#25, report-day earnings): when given, a name reporting TODAY whose pre-report
    window has closed (`report_window` OUT / CLOSED) is OMITTED, so every consumer reads it as
    outside the earnings window today, exactly as it reads tomorrow. ReportDayAhead: the same
    for a name whose report is a later date and no session is left to trim before it (CLOSED,
    `ahead`). None = the legacy dict."""
    out: dict[str, int] = {}
    for t, data in (held_data or {}).items():
        earn = (data or {}).get("earnings")
        days = days_to_earnings(earn, today)
        if days is None:
            continue
        rw = day0_report_state(data, earn, days, now_et)
        if rw is not None and not _report_window.pre_report_applies(rw):
            continue
        out[str(t).upper()] = days
    return out


def report_states_by_ticker(held_data: dict | None, today, now_et) -> dict[str, dict]:
    """Upper-cased ticker -> its `report_window.state` result, for the names reporting TODAY
    (days == 0) in any state and, ReportDayAhead, the names a session or more ahead that
    `day0_report_state` reads as day-ahead (OPEN / MAYBE / CLOSED). {} with no clock. Lets a
    consumer word OPEN / MAYBE."""
    out: dict[str, dict] = {}
    if now_et is None:
        return out
    for t, data in (held_data or {}).items():
        earn = (data or {}).get("earnings")
        rw = day0_report_state(data, earn, days_to_earnings(earn, today), now_et)
        if rw is not None:
            out[str(t).upper()] = rw
    return out


def in_earnings_window(days: int | None) -> bool:
    """Earnings week: 0 <= days <= EARNINGS_IMMINENT_DAYS."""
    return days is not None and 0 <= days <= EARNINGS_IMMINENT_DAYS


def earnings_week_trim(weight_pct: float, n_positions: int, shares: float) -> dict | None:
    """The earnings-week overweight rule. None when weight is not above the floor;
    otherwise the floor, the target and the whole-share trim (which may be 0)."""
    w = _num(weight_pct)
    if w is None:
        return None
    floor = earnings_overweight_floor(n_positions)
    if w <= floor:
        return None
    return {
        "floor_pct": floor,
        "target_pct": EARNINGS_OVERWEIGHT_TRIM_TO_PCT,
        "trim_shares": shares_to_trim(shares, w, EARNINGS_OVERWEIGHT_TRIM_TO_PCT),
    }


def earnings_week_decision(weight_pct: float, n_positions: int, shares: float) -> dict | None:
    """The ONE in-window sizing decision (EW C1; the caller has already checked
    `in_earnings_window(days)`, so this takes no days).

    Above the position-count-aware floor: basis "earnings_week", trim to
    EARNINGS_OVERWEIGHT_TRIM_TO_PCT. Otherwise above SINGLE_NAME_TRIM_TRIGGER (only
    reachable when the floor is above that trigger, i.e. N <= 7): basis
    "standing_in_window", trim to SINGLE_NAME_CEILING -- earnings week never sizes
    looser than the week before (the day-8 Playbook already trims there). Else None.
    Both comparisons are strict, like `earnings_week_trim`. `trim_shares` is floored
    and may be 0; `over_ceiling` = weight >= SINGLE_NAME_CEILING.
    """
    w = _num(weight_pct)
    if w is None:
        return None
    floor = earnings_overweight_floor(n_positions)
    if w > floor:
        basis, target = "earnings_week", EARNINGS_OVERWEIGHT_TRIM_TO_PCT
    elif w > SINGLE_NAME_TRIM_TRIGGER:
        basis, target = "standing_in_window", SINGLE_NAME_CEILING
    else:
        return None
    return {
        "basis": basis,
        "floor_pct": floor,
        "target_pct": target,
        "weight_pct": w,
        "trim_shares": shares_to_trim(shares, w, target),
        "over_ceiling": w >= SINGLE_NAME_CEILING,
    }

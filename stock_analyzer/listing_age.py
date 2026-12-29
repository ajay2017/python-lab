"""The dates a young listing's checks come back (YoungListingPolicy C0).

A name's checks each need a number of price bars, so each comes back on a date counted
from the name's FIRST CLOSE, `d0`, never from the clock or from a trade date. This module
turns `d0` into those dates and, for the after-the-buy statements, into the date the
portfolio risk can be measured again. PURE: no streamlit, no db, no clock read, no
network. It imports only `fill_session` (the repo's session calendar, itself clock-free)
and constants, so `risk_window` and `group_cap` can import it later without a cycle. It
never raises: unreadable input gives None.

`dates(first_session)` offsets, each a count of sessions after `d0` (`d0 + n`), stepped
with `fill_session.next_session` so weekends and NYSE holidays are skipped:

  * `stop_from`    = d0 + HELD_STOP_MIN_BARS. COMPLETED-BAR convention: the held-stop
    build needs that many completed bars, so the first session it can run is n sessions
    on (`young_holding_stop`).
  * `counted_from` = d0 + BETA_MIN_RETURNS. The session on which the name has its
    BETA_MIN_RETURNS-th daily return, the day `risk_window` counts it in the book.
  * `group_from`   = d0 + CORR_MIN_OBS_TRUSTED + 1. STRICTLY BEFORE TODAY convention:
    `group_cap` reads bars dated before the visit day, so the name has its
    CORR_MIN_OBS_TRUSTED-th return on `d0 + CORR_MIN_OBS_TRUSTED` and the group check
    can first measure it on the next session. (A weekend or holiday visit after that
    return already reads the measured state; `group_from` is the first SESSION.)
  * `verdict_from` = d0 + TECHNICAL_MIN_BARS - 1. BAR-COUNT convention: the verdict
    needs TECHNICAL_MIN_BARS bars including the current one, and `d0` is bar 1, so
    today's bar counts and the date is n - 1 sessions on.
  * `trend_from`   = d0 + DETERIORATION_TREND_MA - 1. The same bar-count convention for
    the trend-break exit: `exit_advisor.assessable` needs the SMA_<DETERIORATION_TREND_MA>
    column, a rolling mean that reads NaN until it has that many bars including today's.
    It is a separate constant from the verdict's, so the two dates are kept apart.

A non-session `d0` is first moved to the next session (`session_on_or_after`). Any
field whose date would fall in a year past `MARKET_CALENDAR_LAST_YEAR` is None (the
calendar would call a holiday a session). `d0` is returned as well.

`measured_again(coverage, *, last_session)` is the date the book's risk is measured
again, from `risk_window`'s coverage dict. Convention for a left-out name's returns:
r0 = the sessions after its `first_session` up to and including `last_session` (its
closes minus one). Every young entry then ages together, one return per session, with
the weights and the window length N held fixed. When the entry carries a non-negative int
`n_returns` (risk_window counts real closes, "a gap is not a return"), the crossing of
BETA_MIN_RETURNS uses min(calendar r0, n_returns); the calendar count still sets the
missing days once the entry is late. A left-out entry whose `weight_pct` is
None (risk_window's "no_weight" entry, size unknown) is skipped: it contributes 0 and never
ages, as in risk_window's own share. A weight that is present but non-numeric, negative or
non-finite, and any `late_detail` entry with no weight (risk_window never writes one),
make the whole call None.
"""
from __future__ import annotations

import math
from datetime import date, datetime

from stock_analyzer import fill_session
from stock_analyzer.constants import (
    BETA_MIN_RETURNS,
    CORR_MIN_OBS_TRUSTED,
    DETERIORATION_TREND_MA,
    HELD_STOP_MIN_BARS,
    MARKET_CALENDAR_LAST_YEAR,
    PORTFOLIO_RISK_UNMEASURED_MAX_PCT,
    TECHNICAL_MIN_BARS,
)

# Float tolerance only, the same value as risk_window._SHARE_EPS (a share of exactly the cap
# must count as at the cap after a float sum). It is mirrored, not imported, because
# risk_window will import this module (a cycle); a test pins the two equal.
_SHARE_EPS = 1e-9

_FIELDS = ("stop_from", "counted_from", "group_from", "verdict_from", "trend_from")


def _as_date(v) -> "date | None":
    """A calendar date: a `date` as it is; a datetime / Timestamp reduced to the date it is
    stamped with (no zone conversion: a session stamp is its own session date); an ISO
    text by its date part. Anything else, NaT included, is None."""
    if isinstance(v, bool):
        return None
    try:
        if isinstance(v, datetime):
            if v != v:                       # NaT
                return None
            return v.date()
        if isinstance(v, date):
            return v
        if isinstance(v, str):
            return date.fromisoformat(v.strip()[:len("YYYY-MM-DD")])
    except (ValueError, OverflowError):
        return None
    return None


def _past_calendar(d: date) -> bool:
    return d.year > MARKET_CALENDAR_LAST_YEAR


def _after(d: date, n: int) -> "date | None":
    """`n` sessions after `d`; None when the walk leaves the calendar."""
    for _ in range(int(n)):
        d = fill_session.next_session(d)
        if _past_calendar(d):
            return None
    return d


def sessions_after(d: date, n: int) -> "date | None":
    """`n` sessions after `d` (`d` itself for n < 1); None when the walk leaves the market
    calendar. The public form of the stepping `dates` uses."""
    try:
        if n < 1:
            return d
        return _after(d, n)
    except Exception:
        return None


def dates(first_session) -> "dict | None":
    """`{"d0", "stop_from", "counted_from", "group_from", "verdict_from", "trend_from"}` for a name whose
    first close is `first_session` (see the module docstring for each offset's convention).
    A field past the market calendar is None; unreadable input gives None. Never raises."""
    try:
        d0 = _as_date(first_session)
        if d0 is None:
            return None
        if _past_calendar(d0):
            return {"d0": None, **{k: None for k in _FIELDS}}
        d0 = fill_session.session_on_or_after(d0)
        if _past_calendar(d0):
            return {"d0": None, **{k: None for k in _FIELDS}}
        return {
            "d0": d0,
            "stop_from": _after(d0, HELD_STOP_MIN_BARS),
            "counted_from": _after(d0, BETA_MIN_RETURNS),
            "group_from": _after(d0, CORR_MIN_OBS_TRUSTED + 1),
            "verdict_from": _after(d0, TECHNICAL_MIN_BARS - 1),
            "trend_from": _after(d0, DETERIORATION_TREND_MA - 1),
        }
    except Exception:
        return None


# ── measured again ───────────────────────────────────────────────────────────
def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _weight(v) -> "float | None":
    """A weight (% of the book) as a finite non-negative float, else None."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    w = float(v)
    return w if math.isfinite(w) and w >= 0 else None


def _returns_between(first: date, last: date) -> "int | None":
    """The sessions after `first` up to and including `last` (a name's closes minus one);
    None when `first` is after `last`."""
    first = fill_session.session_on_or_after(first)
    if first > last:
        return None
    n, d = 0, first
    while True:
        d = fill_session.next_session(d)
        if d > last:
            return n
        n += 1


def _measured_again(coverage, last_session):
    if not isinstance(coverage, dict):
        return None
    window = coverage.get("averaged_over")
    if not _is_int(window) or window <= 0:
        return None
    last = _as_date(last_session)
    if last is None or _past_calendar(last):
        return None
    left_out = coverage.get("left_out")
    late_detail = coverage.get("late_detail")
    if not isinstance(left_out, list) or not isinstance(late_detail, list):
        return None

    static = 0.0                 # weight that never ages (no prices / no first close)
    ageing = []                  # (weight, calendar returns now, crossing returns now)
    for x in left_out:
        if not isinstance(x, dict):
            return None
        raw_w = x.get("weight_pct")
        if raw_w is None:
            continue             # a "no_weight" entry: risk_window leaves it out of the share too
        w = _weight(raw_w)
        if w is None:
            return None          # present but non-numeric, negative or non-finite: unreadable
        if x.get("first_session") is None:
            static += w
            continue
        first = _as_date(x.get("first_session"))
        r0 = None if first is None else _returns_between(first, last)
        if r0 is None:
            return None
        n_ret = x.get("n_returns")
        r_cross = min(r0, n_ret) if _is_int(n_ret) and n_ret >= 0 else r0
        ageing.append((w, r0, r_cross))
    late = []                    # (weight, missing returns now)
    for x in late_detail:
        if not isinstance(x, dict):
            return None
        w = _weight(x.get("weight_pct"))
        missing = x.get("missing_returns")
        if w is None or not _is_int(missing) or missing < 0:
            return None
        late.append((w, missing))

    cap = PORTFOLIO_RISK_UNMEASURED_MAX_PCT
    k_max = max([window] + [m for _, m in late]) + BETA_MIN_RETURNS
    for k in range(k_max + 1):
        total = static
        for w, r0, r_cross in ageing:
            if r_cross + k < BETA_MIN_RETURNS:
                total += w
            else:
                total += w * max(window - (r0 + k), 0) / window
        for w, m in late:
            total += w * max(m - k, 0) / window
        if total <= cap + _SHARE_EPS:
            return _after(last, k) if k else last
    return None


def measured_again(coverage, *, last_session) -> "date | None":
    """The first session on which the book's unmeasured share is within the cap, ageing every
    young entry together; None when it never gets there, the calendar runs out, or the
    input is unreadable. Never guesses. See the module docstring for the stepping."""
    try:
        return _measured_again(coverage, last_session)
    except Exception:
        return None

"""R7J OvernightFillSession: the one place that dates a Robinhood fill
(docs/plans/r7j-overnight-fill.md).

SnapTrade's activities feed dates a fill by its order PLACEMENT time (`trade_date`,
probe 2026-12-13). The orders feed carries the real fill time (`time_executed`),
joined in `broker_orders`. This module turns whatever is known about one fill into
the dates every reader uses, so the matcher, Pending Imports, Log This Trade and
the cron's Tier-2 auto-link cannot disagree about which day a fill belongs to.

PURE: no streamlit, no db, no network, no clock read (`today_et` is passed in).
It must not import `trade_entry_checks` (which imports it). The calendar is
`constants.NYSE_HOLIDAYS` / `NYSE_EARLY_CLOSES` / `NYSE_REGULAR_CLOSE_ET`, with
America/New_York built through pytz `localize`.

Date convention (owner decision Q1, 2026-12-13):
  * A fill executed at or after `OVERNIGHT_SESSION_START_ET` (20:00 ET) belongs to
    the NEXT trading session; a fill before it keeps its ET calendar day
    (00:00 to 04:00 included, and 16:00 to 20:00 after-hours fills too); either way
    the result rolls forward to the next session when that day is not one.
  * With no usable fill time (the FALLBACK) the placement's own session is the
    primary date, by the same rule applied to the placement time. An order placed
    after the close on a session day, before 20:00, may also have filled
    `AFTER_CLOSE_FILL_EXTRA_SESSIONS` sessions later: both are `choices`.

`fill_dates` returns `{placed, placed_at, executed_at, primary, choices, accepted,
basis}`: `primary` is the date every ordering and window test uses, `accepted` the
set of journal dates that count as "the same day" for a LINK, `basis` is
"executed" only for a trusted fill time, else "placed".
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import pandas as pd

from stock_analyzer import trade_time
from stock_analyzer.constants import (
    AFTER_CLOSE_FILL_EXTRA_SESSIONS,
    IMPORTED_TRADE_ANCHOR_ET_HOUR,
    NYSE_EARLY_CLOSES,
    NYSE_HOLIDAYS,
    NYSE_REGULAR_CLOSE_ET,
    ORDER_ACTIVITY_PLACED_MATCH_SEC,
    OVERNIGHT_SESSION_START_ET,
)
from stock_analyzer.market_time import ET, et_anchor_iso

BASIS_EXECUTED = "executed"
BASIS_PLACED = "placed"


# ── calendar (the same rule as trade_entry_checks._is_trading_day; a test pins both) ──

def is_session(d: date) -> bool:
    """Weekday and not an NYSE full-day closure. Early closes are sessions."""
    return d.weekday() < 5 and d.isoformat() not in NYSE_HOLIDAYS


def session_on_or_after(d: date) -> date:
    """`d` if it is a trading session, else the next one (a weekend or holiday
    date reads as the next session)."""
    while not is_session(d):
        d += timedelta(days=1)
    return d


def next_session(d: date) -> date:
    """The first trading session strictly after `d`."""
    return session_on_or_after(d + timedelta(days=1))


def session_close_et(d: date):
    """The close of session `d` as a tz-aware ET datetime (`NYSE_REGULAR_CLOSE_ET`,
    or the early close in `NYSE_EARLY_CLOSES`, float hours), or None when `d` is
    not a session."""
    if not is_session(d):
        return None
    early = NYSE_EARLY_CLOSES.get(d.isoformat())
    if early is not None:
        ch, cm = divmod(int(round(float(early) * 60)), 60)
    else:
        ch, cm = NYSE_REGULAR_CLOSE_ET
    return ET.localize(datetime(d.year, d.month, d.day, int(ch), int(cm)))


# ── parsing ──────────────────────────────────────────────────────────────────

def parse_utc(v) -> "datetime | None":
    """A tz-aware UTC datetime from an ISO string (with a time part), a datetime
    or a Timestamp, else None. A naive value is read as UTC (the `trade_time`
    convention). A bare date, a date-only string or anything unparseable is None:
    a midnight-UTC reading of a date would be the previous evening in ET."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, str):
        s = v.strip()
        if ":" not in s:
            return None
        v = s
    elif isinstance(v, date) and not isinstance(v, datetime):
        return None
    try:
        ts = pd.to_datetime(v, utc=True, errors="coerce", format="ISO8601")
    except (TypeError, ValueError):
        return None
    if ts is None or pd.isna(ts):
        return None
    return ts.to_pydatetime().astimezone(timezone.utc)


def _as_date(v) -> "date | None":
    """A calendar date: a `date` and a bare `YYYY-MM-DD` as they are; anything
    carrying a time is converted to ET first (same rule as
    `trade_entry_checks._as_date`); a naive datetime keeps its own date."""
    if isinstance(v, datetime):
        if v.tzinfo is None:
            return v.date()
        return v.astimezone(ET).date()
    if isinstance(v, date):
        return v
    if isinstance(v, str):
        s = v.strip()
        try:
            if ":" in s:
                dt = parse_utc(s)
                return None if dt is None else dt.astimezone(ET).date()
            return date.fromisoformat(s[:10])
        except ValueError:
            return None
    return None


def _usable_time(v) -> "datetime | None":
    """`parse_utc`, except that a bare midnight UTC (a date SnapTrade padded) is
    not a time."""
    dt = parse_utc(v)
    if dt is None or trade_time.is_midnight_utc(dt):
        return None
    return dt


def _raw_dict(raw_json):
    raw = raw_json
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return None
    return raw if isinstance(raw, dict) else None


# ── the fill date rule ───────────────────────────────────────────────────────

def fill_session_date(executed_utc) -> date:
    """The session a fill executed at `executed_utc` belongs to (Q1): the ET date;
    when the ET clock is at or after `OVERNIGHT_SESSION_START_ET`, the next
    calendar day; then forward to the next session if that day is not one.
    ValueError for an unreadable time."""
    dt = parse_utc(executed_utc)
    if dt is None:
        raise ValueError(f"unreadable execution time: {executed_utc!r}")
    et = dt.astimezone(ET)
    d = et.date()
    if (et.hour, et.minute) >= tuple(OVERNIGHT_SESSION_START_ET):
        d += timedelta(days=1)
    return session_on_or_after(d)


def fill_dates(placed_date, placed_at, executed_at) -> dict:
    """Every date one fill can carry, from what is known.

    `placed_date` = the activity's ET placement date; `placed_at` = the raw
    placement time (ISO text / datetime / None); `executed_at` = the fill time
    from the orders feed (ISO text / datetime / None). Returns
    `{"placed": date | None, "placed_at": aware UTC datetime | None (None when
    missing, unparseable, a bare midnight UTC or on a different ET date than
    `placed_date`), "executed_at": aware UTC datetime | None (set only when it is
    trusted), "primary": date | None, "choices": tuple of dates, "accepted":
    frozenset of dates, "basis": "executed" | "placed"}`.

    Known (basis "executed"): the execution time parses, is not a bare midnight
    UTC, is not earlier than the placement time by more than
    `ORDER_ACTIVITY_PLACED_MATCH_SEC` and does not fall in an earlier session than
    the placement's own. `choices = (primary,)`, `primary = fill_session_date`,
    `accepted = {primary} + the ET calendar date of the execution time when it is
    a session` (a 21:00 Thursday fill counts as Friday and also matches a Thursday
    journal row; the placement date no longer counts).

    Fallback (basis "placed"): `primary` is the placement's own session (the same
    rule applied to `placed_at`, else `session_on_or_after(placed_date)`). When it
    was placed on a session day at or after that day's close (regular or early)
    and before the overnight start, `choices` also holds the next
    `AFTER_CLOSE_FILL_EXTRA_SESSIONS` sessions; else `choices = (primary,)`.
    `accepted = set(choices)` plus the calendar placement date when it is a
    session. No `placed_date` -> `primary` None, empty `choices` / `accepted`.
    """
    pd_ = _as_date(placed_date)
    pat = _usable_time(placed_at)
    if pat is not None and pd_ is not None and pat.astimezone(ET).date() != pd_:
        pat = None
    out = {"placed": pd_, "placed_at": pat, "executed_at": None, "primary": None,
           "choices": (), "accepted": frozenset(), "basis": BASIS_PLACED}
    if pd_ is None:
        return out
    placement_session = fill_session_date(pat) if pat is not None else session_on_or_after(pd_)

    ex = _usable_time(executed_at)
    if ex is not None and pat is not None \
            and ex < pat - timedelta(seconds=int(ORDER_ACTIVITY_PLACED_MATCH_SEC)):
        ex = None
    if ex is not None:
        primary = fill_session_date(ex)
        if primary >= placement_session:
            cal = ex.astimezone(ET).date()
            accepted = {primary} | ({cal} if is_session(cal) else set())
            out.update(executed_at=ex, primary=primary, choices=(primary,),
                       accepted=frozenset(accepted), basis=BASIS_EXECUTED)
            return out

    choices = (placement_session,)
    if pat is not None:
        pet = pat.astimezone(ET)
        close = session_close_et(placement_session)
        if pet.date() == placement_session and close is not None and pet >= close:
            more, d = [], placement_session
            for _ in range(int(AFTER_CLOSE_FILL_EXTRA_SESSIONS)):
                d = next_session(d)
                more.append(d)
            choices = (placement_session, *more)
    accepted = set(choices) | ({pd_} if is_session(pd_) else set())
    out.update(primary=placement_session, choices=choices, accepted=frozenset(accepted))
    return out


def fill_dates_for_row(row) -> dict:
    """`fill_dates` for a pending-import / fills-read record: reads `trade_date`,
    `raw_json["trade_date"]` and `executed_at` (a missing key is None, so a row
    from before the `executed_at` column runs the fallback)."""
    row = row if isinstance(row, dict) else {}
    raw = _raw_dict(row.get("raw_json"))
    return fill_dates(row.get("trade_date"), None if raw is None else raw.get("trade_date"),
                      row.get("executed_at"))


# ── Log This Trade ───────────────────────────────────────────────────────────

def is_overnight_placement(placed_at) -> bool:
    """True when `placed_at` (a time, any zone) is at or after `OVERNIGHT_SESSION_START_ET`
    on its ET day: such an order belongs to the next session (an evening placement,
    as opposed to a weekend or holiday one). False for an unreadable time."""
    dt = parse_utc(placed_at)
    if dt is None:
        return False
    et = dt.astimezone(ET)
    return (et.hour, et.minute) >= tuple(OVERNIGHT_SESSION_START_ET)


def _fmt_date(d: date) -> str:
    return f"{d:%a %b} {d.day}"


def _fmt_clock(dt: datetime) -> str:
    return f"{(dt.hour % 12) or 12}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}"


def fill_time_label(executed_at) -> str:
    """'Fri Dec 4, 12:06 AM ET' for an execution time (ET), '' when unreadable."""
    dt = parse_utc(executed_at)
    if dt is None:
        return ""
    et = dt.astimezone(ET)
    return f"{_fmt_date(et.date())}, {_fmt_clock(et)} ET"


def prefill_date_fields(row, today_et) -> dict:
    """The date part of the Log This Trade prefill for one fill record.

    -> `{"trade_date": date | None, "date_choices": tuple of dates, "date_basis":
    "executed" | "placed", "log_block_reason": str}`. Known fill time: the date is
    locked (`trade_date` = primary). Fallback with one choice: locked too. Fallback
    with two or more choices: `trade_date` is None and the owner must pick one of
    `date_choices` (`broker_entry_date`). Choices after `today_et` are dropped, so an
    order placed 16:00 to 20:00 that may fill in the 20:00 to 24:00 window and is
    logged the same evening locks to day D (harmless: `accepted` covers D). When the
    fill date itself is after `today_et` the reason is set ("" otherwise) and Log
    must stay off. An unreadable date gives `trade_date` None and no choices.
    """
    fd = fill_dates_for_row(row)
    today = _as_date(today_et)
    primary, basis = fd["primary"], fd["basis"]
    if primary is None:
        return {"trade_date": None, "date_choices": (), "date_basis": basis,
                "log_block_reason": ""}
    if today is not None and primary > today:
        if basis == BASIS_EXECUTED:
            reason = (f"Robinhood's fill time ({fill_time_label(fd['executed_at'])}) counts as "
                      f"{_fmt_date(primary)}, which is after today, so it can't be logged yet")
        elif is_overnight_placement(fd["placed_at"]):
            reason = (f"this order's fill counts as {_fmt_date(primary)} at the earliest, which "
                      "is after today, so it can't be logged yet")
        else:
            reason = (f"this order can't have filled before {_fmt_date(primary)}, which is "
                      "after today, so it can't be logged yet")
        return {"trade_date": primary, "date_choices": tuple(fd["choices"]),
                "date_basis": basis, "log_block_reason": reason}
    choices = tuple(c for c in fd["choices"] if today is None or c <= today)
    return {"trade_date": choices[0] if len(choices) == 1 else None,
            "date_choices": choices, "date_basis": basis, "log_block_reason": ""}


# Why Log is off for a fill whose date can't be read at all (no date, no choices); worded to
# follow "Log is off because ".
UNREADABLE_DATE_LOG_OFF_REASON = (
    "this fill's date couldn't be read, so it can't be logged here; log it in the "
    "📒 Trade Journal by hand with the date from Robinhood")


def date_label(d) -> str:
    """'Fri Dec 4' for a date (the label the fill-date pick shows), '' when unreadable."""
    d = _as_date(d)
    return "" if d is None else _fmt_date(d)


def broker_pick_choices(prefill) -> tuple:
    """The dates the owner must pick between for a broker-prefilled trade: the
    prefill's `date_choices` (parsed, in order) when there are two or more and no
    `log_block_reason`, else (). The same rule `broker_entry_date` uses to ask for a pick."""
    if not isinstance(prefill, dict) or prefill.get("log_block_reason"):
        return ()
    raw = prefill.get("date_choices")
    if raw is None:
        return ()
    choices = tuple(d for d in (_as_date(c) for c in raw) if d is not None)
    return choices if len(choices) >= 2 else ()


def broker_date_problem(prefill, picked=None) -> str:
    """Why a broker-prefilled trade has no date yet, '' when `broker_entry_date`
    has one. Plain text (the caller escapes any HTML it builds)."""
    if broker_entry_date(prefill, picked) is not None:
        return ""
    reason = prefill.get("log_block_reason") if isinstance(prefill, dict) else None
    if reason:
        return f"Trade not recorded: {reason}."
    if broker_pick_choices(prefill):
        return ("Pick the fill date first: the app couldn't get a fill time for this fill from "
                "Robinhood, so choose the date shown as 'Filled' in Robinhood.")
    return "This fill's date couldn't be read, so the trade can't be recorded."


def prefill_provenance_fields(row, basis) -> dict:
    """What the banner needs besides the dates: `executed_at` (the fill time as stored,
    only when `basis` is "executed", else None), `placed` (the order's ET placement date)
    and `placed_at` (the trusted placement time, an aware UTC datetime, else None), from
    `fill_dates_for_row`. Both Log This Trade prefills carry these three keys."""
    fd = fill_dates_for_row(row)
    ex = row.get("executed_at") if isinstance(row, dict) and basis == BASIS_EXECUTED else None
    return {"executed_at": ex, "placed": fd["placed"], "placed_at": fd["placed_at"]}


_NO_FILL_TIME = "the app couldn't get a fill time for this fill from Robinhood"


def broker_banner_date_text(prefill) -> str:
    """The date sentence of the "Logging a Robinhood trade" banner (plain text).

    It never names a date or time that differs from the locked date without saying why.
    Known fill time (`date_basis` "executed"): the date is Robinhood's fill time, with the
    time when the prefill carries `executed_at`; when that time's ET calendar day is not
    the locked date, ", which counts as <date>" follows. A fallback with one date: the
    order's date when the order's ET placement day (`placed`) is that date, else the
    trading day an order placed at `placed_at` (or on `placed`) counts toward; both say
    the app couldn't get a fill time. A fallback with two or more: the owner picks. An
    old-shape prefill (no `date_basis`) keeps the old meaning, locked from the broker's
    fill. A block reason or an unreadable date says so."""
    if not isinstance(prefill, dict):
        return "The date couldn't be read."
    if prefill.get("log_block_reason"):
        return "The date can't be used yet."
    basis = prefill.get("date_basis")
    if basis is None:
        return "The date is locked from your broker's fill."
    locked = broker_entry_date(prefill)
    if basis == BASIS_EXECUTED:
        label = fill_time_label(prefill.get("executed_at"))
        if not label:
            return "The date is locked to Robinhood's fill time."
        dt = parse_utc(prefill.get("executed_at"))
        counts = ""
        if dt is not None and locked is not None and dt.astimezone(ET).date() != locked:
            counts = f", which counts as {_fmt_date(locked)}"
        return f"The date is locked to Robinhood's fill time ({label}){counts}."
    if broker_pick_choices(prefill):
        return f"Pick the fill date below: {_NO_FILL_TIME}."
    if locked is None:
        return "The date couldn't be read."
    placed = _as_date(prefill.get("placed"))
    if placed is None:
        return f"The date is locked to {_fmt_date(locked)} ({_NO_FILL_TIME})."
    if placed == locked:
        return f"The date is locked to the order's date ({_NO_FILL_TIME})."
    when = fill_time_label(prefill.get("placed_at")) or _fmt_date(placed)
    return (f"The date is locked to {_fmt_date(locked)}, the trading day an order placed "
            f"{when} counts toward ({_NO_FILL_TIME}).")


def broker_entry_date(prefill, picked=None) -> "date | None":
    """The date a broker-prefilled trade is saved on, or None while it is not yet
    decided. An old-shape prefill without `date_choices` is locked to its
    `trade_date`; with two or more choices the result is None until `picked` is one
    of them; with one choice that choice; a prefill carrying a `log_block_reason`
    is None. It never falls back to today."""
    if not isinstance(prefill, dict) or prefill.get("log_block_reason"):
        return None
    raw = prefill.get("date_choices")
    if raw is None:
        return _as_date(prefill.get("trade_date"))
    choices = tuple(d for d in (_as_date(c) for c in raw) if d is not None)
    if len(choices) >= 2:
        p = _as_date(picked)
        return p if p in choices else None
    if len(choices) == 1:
        return choices[0]
    return _as_date(prefill.get("trade_date"))


def broker_traded_at_iso(prefill, saved_date) -> str:
    """The `traded_at` a broker-prefilled trade is saved with, as an ET ISO string.

    AfterHoursAnchorBeforeCashRead: the save used to stamp every broker fill with
    the `IMPORTED_TRADE_ANCHOR_ET_HOUR` anchor (16:00 ET). The account-snapshot
    repair compares `traded_at <= cash_as_of`, and the broker lane reads cash after
    the close (16:15 ET in EST, 17:15 ET in EDT), so an after-hours fill stamped
    16:00 sorted before a cash read that never saw it and was added to that day's
    equity / leverage. When Robinhood gave the real fill time, that time is stored
    instead, but only where it is the true instant of the SAME session the row is
    saved on and later than the anchor: `date_basis` is "executed", `executed_at`
    is a usable time, `fill_session_date(executed_at) == saved_date`, its ET
    calendar day is `saved_date`, and its ET clock is strictly after the anchor
    hour (so it is before the overnight start). Everything else (a regular-hours
    or early-close fill, a "placed" basis, an old-shape prefill, a missing or
    unreadable time, a date the owner picked that is not the fill's session, a
    fill that rolls to the next session) keeps `et_anchor_iso(saved_date)`.
    Any unreadable `prefill` / `executed_at` gives the anchor; the result has the
    same ISO shape (ET offset) as `et_anchor_iso`.
    """
    anchor = et_anchor_iso(saved_date)
    try:
        if not isinstance(prefill, dict) or prefill.get("date_basis") != BASIS_EXECUTED:
            return anchor
        ex = _usable_time(prefill.get("executed_at"))
        saved = _as_date(saved_date)
        if ex is None or saved is None or fill_session_date(ex) != saved:
            return anchor
        et = ex.astimezone(ET)
        floor = ET.localize(datetime(saved.year, saved.month, saved.day,
                                     int(IMPORTED_TRADE_ANCHOR_ET_HOUR)))
        if et.date() != saved or et <= floor:
            return anchor
        return et.replace(microsecond=0).isoformat()
    except Exception:
        return anchor

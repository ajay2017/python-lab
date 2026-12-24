"""Is Robinhood's cash figure an OLDER copy than the moment the app saved it?
(LeverageLimits C5-1, CashAsOfFrozenConnection, `docs/plans/c5-frozen-cash.md`.)

THE DEFECT. The cron saves `account_cash` on every broker run and stamps its
`updated_at` with the SAVE time, whatever SnapTrade served. Under a frozen or
cached connection the figure is an old copy with a fresh stamp, so the budget
basis and the leverage gross read it as current. The fix writes the selected
account's OWN holdings refresh stamp (SnapTrade's `broker_as_of`) on the cash row;
this module decides, from that row alone, what the stamp says.

ONE DECISION, from the cash row alone (`decide`):
  none     no cash record.
  hand     a hand-entered figure (any note but the broker one): no floor.
  legacy   a broker row written before the stamp column existed (the key is
           absent): today's behaviour, no floor.
  current  the stamp is at or after the save time: not an older copy, no floor.
  floored  the stamp is BEFORE the save time: the figure is SnapTrade's copy from
           the stamp. `floor` = the stamp (ISO-8601, UTC). The consumers tighten
           the basis and the leverage gross for what happened after it.
  unread   a broker row whose stamp key is PRESENT but empty, a bare date or
           unreadable (or whose own save date is unreadable): nothing can be said
           about the copy's age, so every new-position size is withheld, with the
           reason. The ONLY fail-closed case (owner Q1, 2026-12-23).

It only tightens: a floor can lower the basis and raise the leverage gross, never
the reverse (`daily_budget.budget_basis`, `effective_capital`,
`leverage_limits`). The connection verdict (`broker_connection`) never enters
here: only the cash row's own stamp does, so no sizing module imports the
awareness-only connection module.

Pure / no I/O / no Streamlit / no clock reads / never raises. Decision-bearing: a
`_GATE_FILES` member and a `tests/test_margin.py` `_GATE_MODULES` member. The
staleness limit is `constants.ACCOUNT_CASH_STALE_DAYS`, imported, never typed.
"""
from __future__ import annotations

import datetime
import re

import pandas as pd

from stock_analyzer.broker_frame import BROKER_CASH_NOTE
from stock_analyzer.constants import ACCOUNT_CASH_STALE_DAYS
from stock_analyzer.market_time import ET

# The nullable `account_cash` column the cron writes (C5-2).
AS_OF_KEY = "broker_as_of"

NONE, HAND, LEGACY, CURRENT, FLOORED, UNREAD = (
    "none", "hand", "legacy", "current", "floored", "unread")
STATES = (NONE, HAND, LEGACY, CURRENT, FLOORED, UNREAD)

UNREAD_REASON = ("the broker sync didn't record when Robinhood last refreshed "
                 "the cash figure")
DATE_UNREADABLE_REASON = "the cash record's date is unreadable"

_DATE_ONLY = re.compile(r"^\d{4}-?\d{2}-?\d{2}$")


def _ts(x, *, allow_date_only: bool = False):
    """tz-aware UTC Timestamp, or None when missing / unreadable. A naive value
    is read as UTC (as `broker_frame._ts`). Only a string, datetime or Timestamp
    parses: a bool or a number is junk, never an epoch. A bare date has no time
    of day, so it is not a stamp (unless `allow_date_only`)."""
    if isinstance(x, bool) or not isinstance(x, (str, datetime.datetime, pd.Timestamp)):
        return None
    if isinstance(x, str):
        s = x.strip()
        if not s or (not allow_date_only and _DATE_ONLY.match(s)):
            return None
    try:
        t = pd.to_datetime(x, utc=True)
    except Exception:
        return None
    return None if pd.isna(t) else t


def _result(state, floor=None, reason=None) -> dict:
    return {"state": state, "floor": floor, "reason": reason}


def decide(cash_rec) -> dict:
    """`{"state", "floor", "reason"}` for a `db.load_account_cash()` row (see the
    module docstring). `floor` is an ISO-8601 UTC string only for "floored";
    `reason` is a plain-words string only for "unread". Never raises."""
    try:
        if not isinstance(cash_rec, dict) or not cash_rec:
            return _result(NONE)
        if str(cash_rec.get("note") or "").strip() != BROKER_CASH_NOTE:
            return _result(HAND)
        if AS_OF_KEY not in cash_rec:
            return _result(LEGACY)       # absent only before the column exists
        saved = _ts(cash_rec.get("updated_at"), allow_date_only=True)
        if saved is None:
            return _result(UNREAD, reason=DATE_UNREADABLE_REASON)
        stamp = _ts(cash_rec.get(AS_OF_KEY))
        if stamp is None:
            return _result(UNREAD, reason=UNREAD_REASON)
        if stamp >= saved:
            return _result(CURRENT)
        return _result(FLOORED, floor=stamp.isoformat())
    except Exception:
        return _result(UNREAD, reason=UNREAD_REASON)


def parse_check(chk) -> tuple:
    """`(state, floor_ts | None, reason | None)` from a `decide` dict, for the
    consumer. Anything that is not a valid verdict fails CLOSED to
    `(UNREAD, None, UNREAD_REASON)`: a non-dict, an unknown state, or a "floored"
    verdict whose floor does not parse. An "unread" verdict keeps its own reason.
    Never raises."""
    try:
        if not isinstance(chk, dict):
            return (UNREAD, None, UNREAD_REASON)
        state = chk.get("state")
        if state == UNREAD:
            return (UNREAD, None, chk.get("reason") or UNREAD_REASON)
        if state == FLOORED:
            floor = _ts(chk.get("floor"))
            if floor is None:
                return (UNREAD, None, UNREAD_REASON)
            return (FLOORED, floor, None)
        if state in (NONE, HAND, LEGACY, CURRENT):
            return (state, None, None)
    except Exception:
        pass
    return (UNREAD, None, UNREAD_REASON)


def floor_text(floor) -> str:
    """The floor as the connection banner prints a time, in ET with no zero
    padding: "Mon Dec 21, 8:22 PM ET". "an unknown time" when unreadable."""
    t = _ts(floor, allow_date_only=True)
    if t is None:
        return "an unknown time"
    try:
        e = t.tz_convert(ET)
        return (f"{e:%a %b} {e.day}, {e.hour % 12 or 12}:{e.minute:02d} "
                f"{'AM' if e.hour < 12 else 'PM'} ET")
    except Exception:
        return "an unknown time"


def stale_reason(floor) -> str:
    """Why sizes are withheld when the floor is older than the staleness limit."""
    return (f"Robinhood's cash figure is SnapTrade's copy from {floor_text(floor)}, "
            f"more than {ACCOUNT_CASH_STALE_DAYS} days old")

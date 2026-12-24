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
  current  the stamp is within `SNAPTRADE_HOLDINGS_REFRESH_STALE_HOURS` (36 h) of the
           save time, or after it: SnapTrade's daily refresh, not a frozen copy, no
           floor (the 2026-12-24 cash read found the cash live under an unchanged
           stamp, so a stamp a few hours before the save is normal).
  floored  the stamp is MORE than that many hours BEFORE the save time (strict; elapsed
           UTC): the figure is SnapTrade's copy from the stamp. `floor` = the stamp
           (ISO-8601, UTC). The consumers tighten the basis and the leverage gross for
           what happened after it.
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
from stock_analyzer.constants import (
    ACCOUNT_CASH_STALE_DAYS, SNAPTRADE_HOLDINGS_REFRESH_STALE_HOURS,
)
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
        if saved - stamp > pd.Timedelta(hours=SNAPTRADE_HOLDINGS_REFRESH_STALE_HOURS):
            return _result(FLOORED, floor=stamp.isoformat())     # strict: exactly 36 h is current
        return _result(CURRENT)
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


# --------------------------------------------------------------------------- wording
# LeverageLimits C5-2b. Plain text (no HTML, no `**`): the pages escape `$` for markdown and
# the email escapes at its own sink. Every sentence states what the app DID about sizes.
_USD_RE = re.compile(r"\$[\d,]+")
_MASK = "••••••"


def _num(x):
    if isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v and v not in (float("inf"), float("-inf")) else None


def _names(tickers) -> list:
    """Clean, de-duplicated, order-kept ticker names from a list / tuple / set; [] otherwise."""
    if isinstance(tickers, (set, frozenset)):
        tickers = sorted(tickers, key=str)
    if not isinstance(tickers, (list, tuple)):
        return []
    out: list = []
    for t in tickers:
        n = str(t).strip()
        if n and n not in out:
            out.append(n)
    return out


def _join(names: list) -> str:
    """"A", "A and B", "A, B and C"."""
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def signature(chk) -> tuple:
    """`(state, floor_iso | None)` of a `decide` verdict: the part of it a memo signature
    needs. Anything that is not a valid verdict reads `(UNREAD, None)`. Never raises."""
    try:
        state, floor, _why = parse_check(chk)
        return (state, floor.isoformat() if floor is not None else None)
    except Exception:
        return (UNREAD, None)


def as_of_line(rec, fmt_date) -> "str | None":
    """The 💰 Account "Cash as of" line for a cash row (the page appends " · <note>"), or None
    when the row has no save date. A FLOORED row says the figure is SnapTrade's copy from the
    stamp; every other row keeps the save date. `fmt_date(value)` formats a stamp / date for the
    page. Never raises."""
    try:
        if not isinstance(rec, dict) or not rec.get("updated_at"):
            return None
        saved = fmt_date(rec["updated_at"])
        state, floor, _why = parse_check(decide(rec))
        if state == FLOORED:
            return (f"Cash as of {fmt_date(floor.isoformat())} (SnapTrade's last Robinhood "
                    f"refresh; saved {saved})")
        return f"Cash as of {saved}"
    except Exception:
        return None


def _floor_clause(f: dict) -> "str | None":
    chk = f.get("cash_check")
    if f.get("cash_withheld"):
        if chk == FLOORED:
            reason = f.get("reason")
            reason = (reason.strip().rstrip(".") if isinstance(reason, str) else "") or UNREAD_REASON
            return "No new-position sizes today: " + reason + "."
        if f.get("reason") == DATE_UNREADABLE_REASON:
            return f"No new-position sizes today: {DATE_UNREADABLE_REASON}."
        return f"No new-position sizes today: {UNREAD_REASON}."
    if f.get("state") not in ("ok", "called") or chk != FLOORED:
        return None
    when = floor_text(f.get("cash_floor"))
    hours = f"{SNAPTRADE_HOLDINGS_REFRESH_STALE_HOURS:g}"
    adj = _num(f.get("gap_adjustment"))
    if f.get("gap_applied") is True and adj is not None and adj < 0:
        names = _names(f.get("gap_buy_tickers"))
        if not names:
            return None
        what = f"{names[0]}'s buy" if len(names) == 1 else f"the buys of {_join(names)}"
        return (f"Net capital is ${abs(adj):,.0f} lower than the cash record: SnapTrade last "
                f"refreshed Robinhood on {when}, more than {hours} hours before this sync, so "
                f"the app takes off {what} since then.")
    add = _num(f.get("leverage_gap_buy"))
    if add is not None and add > 0:
        names = _names(f.get("leverage_gap_tickers"))
        if not names:
            return None
        if len(names) == 1:
            what, short, it = f"{names[0]}'s ${add:,.0f} buy", "it", "it"
        else:
            what, short, it = f"{_join(names)}'s ${add:,.0f} of buys", "them", "them"
        return (f"Leverage includes {what} filled after SnapTrade last refreshed Robinhood on "
                f"{when}, more than {hours} hours before this sync: SnapTrade's positions are "
                f"short of {short}, so the app adds {it}.")
    return None


def floor_clause(fields, *, mask: bool = False) -> "str | None":
    """One plain sentence for what a frozen cash copy did to today's sizes, or None.
    `fields` is a budget summary / `effective_capital.broker_fields` dict plus its `state`.
      * `cash_withheld`  -> every size is withheld (an unread stamp, or a floor past the
        staleness limit);
      * a journal basis lowered by the BUYs since the stamp (`gap_applied`, `gap_adjustment` < 0);
      * a broker leverage gross raised by the BUYs Robinhood's positions are short of
        (`leverage_gap_buy` > 0).
    None for no cash check, no floor, an empty gap, or a state that carries no size.
    `mask` replaces every dollar figure. Never raises."""
    try:
        if not isinstance(fields, dict) or "cash_check" not in fields:
            return None
        text = _floor_clause(fields)
        if text is None:
            return None
        return _USD_RE.sub(_MASK, text) if mask else text
    except Exception:
        return None


def _gap_phrase(names, delta, fmt_usd, one: str, many: str) -> str:
    """One side's phrase: `one` / `many` hold {who} and {amt} slots. The "(about $X)" part is
    left out when the side rounds to under a dollar or its delta is None."""
    amt = ""
    if delta is not None and round(abs(float(delta))) >= 1:
        usd = abs(float(delta))
        amt = f" (about {fmt_usd(usd) if fmt_usd else f'${usd:,.0f}'})"
    if len(names) == 1:
        return one.format(who=names[0], amt=amt)
    return many.format(who=_join(names), amt=amt)


def gap_sentence(floor, fmt_usd=None, *, buy_tickers=None, buy_delta=None,
                 sale_tickers=None, sale_delta=None) -> "str | None":
    """The 💰 Account sentence for the rows logged in the GAP between SnapTrade's last refresh
    (`floor`) and the sync's save (`sync_timing.account_cash_sets(floor_at=)`), or None when
    there are none. States what the app counts them as for sizes: a buy as already spent, a sale
    as not yet received (it is never added). Each side names its own tickers and its own dollars
    (`gap_buy_tickers` / `gap_buy_delta`, `gap_sell_tickers` / `gap_sell_delta`: positive
    amounts, never netted). `fmt_usd(v)` formats an amount (the page's privacy mask; default a
    raw `$` figure the caller must escape); "(about $X)" is left out for a side under a dollar.
    Never raises."""
    try:
        buys, sells = _names(buy_tickers), _names(sale_tickers)
        clauses = []
        if buys:
            clauses.append(_gap_phrase(buys, buy_delta, fmt_usd, "{who}'s buy{amt}",
                                       "the buys of {who}{amt}") + " as already spent")
        if sells:
            clauses.append(_gap_phrase(sells, sale_delta, fmt_usd, "{who}'s sale{amt}",
                                       "the sales of {who}{amt}") + " as not yet received")
        if not clauses:
            return None
        return (f"SnapTrade last refreshed Robinhood on {floor_text(floor)}, before these "
                f"trades: for new-position sizes the app counts {' and '.join(clauses)}.")
    except Exception:
        return None

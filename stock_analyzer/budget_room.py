"""What today's used budget includes -- the emailed-not-logged line.

When a card (Grow Today / Watchlist / Analysis / an email) is not sized, or is
sized smaller, because today's budget is used, the owner should see what part of
that used budget is an email's size not yet logged as a buy. This module decides
that one line. It says what the used budget INCLUDES, never that it is the cause
of any one card's size. BuyWindowSplit Part 1a-ii
(docs/plans/one-buy-window.md).

  * `holders`          -- the emailed-but-not-logged allocations in the used budget.
  * `limited_status`   -- does an `allocate` per_ticker status mean the room cut it?
  * `limited_sizing`   -- the same, for a budget-adjusted sizing dict.
  * `held_by_text`     -- the caption: "Today's used budget includes the 9:50 AM
                          email: CVX 6 sh, WCC 3 sh -- not logged yet."

Contract (three-state, like every budget cache):
  * `holders` returns None when the allocations or the logged-buys read is None
    (couldn't check: say nothing, the per-card unknown notes carry the reason),
    `[]` for "checked, nothing held", a list when something holds room.
  * `held_by_text` returns None unless the budget state is "ok", the list was
    actually limited by the room, and there is at least one holder. A "called" or
    "unknown" budget never shows the line: the leverage / net-capital / unknown
    note is the cause there, not the room.

Display only: it NEVER changes a size, a status or a gate. No dollar amounts
(owner U10: shares and the ET email time only). Pure: no I/O, no Streamlit, no
clock reads. Never raises (None on an unexpected exception). Plain text; each HTML
sink escapes it.

Decision-bearing wording about what the budget did, so it is a `_GATE_FILES`
member next to `daily_budget` / `budget_view`.
"""
from __future__ import annotations

import math

import pandas as pd

from stock_analyzer import daily_budget, hold_reasons
from stock_analyzer.market_time import ET

# Sizing flags whose cause is something other than the room: those carry their own
# reason (a leverage hold, an unreadable budget), so the emailed-not-logged line stays out.
# A released card (the owner's "Not buying today", 1b) was not cut by the room either, and a
# size the LEVERAGE room cut (`budget_leverage_capped`) is not the emailed sizes' doing. The same for
# a size the post-trade SECTOR / GROUP room held or cut (`budget_room_held` / `budget_room_capped`,
# ClusterWeightUncapped C5a): that card names its own bucket and the emailed buys using it.
_NOT_THE_ROOM = ("budget_leverage_held", "budget_leverage_capped", "budget_unknown",
                 "budget_released", "budget_room_held", "budget_room_capped")
_THE_ROOM = ("budget_floor_held", "budget_capped", "budget_exhausted")

_UNTIMED = None   # group key of a holder whose email time is missing / unreadable


def _num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _parse_utc(raw):
    """tz-aware UTC Timestamp of an email time, or None. A naive value is UTC (the
    database convention), a trailing `Z` / `+00:00` both parse."""
    if raw is None:
        return None
    try:
        s = str(raw).strip()
        if not s:
            return None
        t = pd.to_datetime(s, utc=True)
        return None if pd.isna(t) else t
    except Exception:
        return None


def clock_et(dt) -> str:
    """'9:50 AM' of a tz-aware datetime / Timestamp (any zone), in America/New_York.
    The one clock formatter: `_clock` here and the morning email's "NEW SINCE 9:45 AM"
    tag (cron_runner) both read it. A naive value is not accepted (no guessing a zone)."""
    et = pd.Timestamp(dt).tz_convert(ET)
    return f"{et.hour % 12 or 12}:{et.minute:02d} {'AM' if et.hour < 12 else 'PM'}"


def _clock(ts) -> str:
    """'9:50 AM' of a UTC Timestamp, in America/New_York."""
    return clock_et(ts)


def _shares(raw):
    n = _num(raw)
    return int(n) if n is not None and n >= 1 else None


def holders(allocs, logged, released=None) -> "list[dict] | None":
    """The emailed allocations still holding room today: [{"ticker", "shares",
    "source", "created_at"}], oldest email first (a missing / unreadable time last),
    then ticker. `allocs` = `db.load_budget_allocations_or_none`'s map, `logged` =
    `daily_budget.buys_on_et_day`'s map ({TICKER: dollars}); `released` = extra tickers
    to drop (None behaves exactly like an empty set).

    A ticker with a logged buy today is dropped (a logged buy replaces its
    allocation, exactly as `daily_budget.allocate` counts it) and so is a released
    one: an entry whose `released_at` is set (the owner's "Not buying today",
    BuyWindowSplit 1b) consumes nothing in `allocate`, so it holds no room here.
    `shares` is an int when finite and at least 1, else None. None when `allocs` or
    `logged` is None / not a dict; never raises."""
    try:
        if not isinstance(allocs, dict) or not isinstance(logged, dict):
            return None
        # Same predicate allocate() uses: a logged entry with no dollars is ignored.
        done = {str(k).strip().upper() for k, v in logged.items() if _num(v)}
        gone = {str(t).strip().upper() for t in (released if released is not None else ())}
        out = []
        for tk, a in allocs.items():
            t = str(tk).strip().upper()
            if (not isinstance(a, dict) or not t or t in done or t in gone
                    or a.get("released_at")):
                continue
            raw = a.get("created_at")
            out.append((_parse_utc(raw), t, {
                "ticker": t, "shares": _shares(a.get("shares")),
                "source": a.get("source"), "created_at": raw}))
        # Oldest first; an unreadable time sorts after every readable one.
        out.sort(key=lambda r: (r[0] is None, r[0].value if r[0] is not None else 0, r[1]))
        return [r[2] for r in out]
    except Exception:
        return None


def limited_status(status, exhausted_by=None, cut_by=None) -> bool:
    """True when an `allocate` per_ticker status (or a `budget_view` plan result's)
    means the room cut or withheld the size: budget_exhausted / budget_partial.
    False for an entry the owner released (`exhausted_by` "released"): that name has
    no size because they said so, not because the room ran out. Also False for a size
    the LEVERAGE room held (`exhausted_by` "leverage_room" / "leverage_floor") or cut
    (`cut_by` "leverage"): the line "Today's used budget includes the 9:50 email" never
    claims a leverage cut. Nor a post-trade sector / group room cut (`exhausted_by` in
    `daily_budget.ROOM_EXHAUSTED_BY`, `cut_by` in `daily_budget.ROOM_CUT_BY`): that line is about the
    day budget, and the room's own note names its holders."""
    if exhausted_by in (daily_budget.EXHAUSTED_BY_RELEASED,
                        daily_budget.EXHAUSTED_BY_LEVERAGE,
                        daily_budget.EXHAUSTED_BY_LEVERAGE_FLOOR,
                        *daily_budget.ROOM_EXHAUSTED_BY):
        return False
    if cut_by == daily_budget.CUT_BY_LEVERAGE or cut_by in daily_budget.ROOM_CUT_BY:
        return False
    return status in (daily_budget.BUDGET_EXHAUSTED, daily_budget.BUDGET_PARTIAL)


def limited_sizing(sz) -> bool:
    """True when a budget-adjusted sizing dict (`apply_to_sizing` output) was cut or
    withheld by the room: it carries budget_floor_held, budget_capped or
    budget_exhausted. A leverage hold, an unknown budget or an owner release
    (`budget_released`) carries its own reason (the room is not the cause), so those
    read False even though a leverage hold and a release also set budget_exhausted; a
    size the leverage room cut (`budget_leverage_capped`) also reads False, and so does one the
    post-trade sector / group room held or cut (`budget_room_held` / `budget_room_capped`)."""
    if not isinstance(sz, dict):
        return False
    if any(sz.get(f) for f in _NOT_THE_ROOM):
        return False
    return any(bool(sz.get(f)) for f in _THE_ROOM)


def released(allocs) -> "list[dict] | None":
    """[{"ticker", "released_at"}] for the allocations the owner released ("Not
    buying today", BuyWindowSplit 1b), sorted by ticker; None when `allocs` is not a
    dict (couldn't check). Never raises."""
    try:
        if not isinstance(allocs, dict):
            return None
        out = [{"ticker": str(tk).strip().upper(), "released_at": a.get("released_at")}
               for tk, a in allocs.items()
               if isinstance(a, dict) and a.get("released_at") and str(tk).strip()]
        return sorted(out, key=lambda r: r["ticker"])
    except Exception:
        return None


def drop_released(items, released_tickers) -> "tuple[list, list[str]]":
    """(kept, left_out): `items` (dicts carrying a "ticker") without the ones whose
    ticker is in `released_tickers` (the set of tickers the owner released), plus the
    sorted tickers actually dropped. `released_tickers` None (the read failed) or empty
    drops nothing: `kept` is then a plain copy. Used by the cron lanes to leave a name
    the owner marked "Not buying today" out of a later email. Never mutates `items`."""
    kept = list(items) if isinstance(items, (list, tuple)) else []
    if not released_tickers:
        return kept, []
    gone = {str(t).strip().upper() for t in released_tickers}
    out, left = [], set()
    for it in kept:
        tk = str((it or {}).get("ticker") or "").strip().upper() if isinstance(it, dict) else ""
        if tk and tk in gone:
            left.add(tk)
        else:
            out.append(it)
    return out, sorted(left)


def releasable(holders_list, cache_day, today, is_trading) -> "list[dict]":
    """The holders the owner may release right now: `holders_list` when it is a list,
    the budget cache is for `today` (`cache_day` == today's ISO date) AND `is_trading`
    is True (the caller passes `data.is_trading_day(today)`); else []. A weekend /
    holiday visit, a stale cache or an unreadable holder list offers no button."""
    try:
        if (isinstance(holders_list, list) and is_trading is True
                and cache_day == today.isoformat()):
            return holders_list
    except Exception:
        pass
    return []


def watchlist_release_offered(result, is_trading) -> bool:
    """True when a Watchlist Enter Now card should offer "Not buying <TK> today": its
    `budget_view.plan_downstream` result is `budget_reserved` (an emailed size is holding
    its room) AND `is_trading` is True (the caller passes `data.is_trading_day(today)`).
    `page_sizing`'s HOME_WITHDRAWN rows carry `reserved` True when an emailed size is still holding
    its room (Home withdrew the name, but the room is not released): the release is offered on those
    too. `reserved` is read by key (this module must not import `page_sizing`). A released,
    sized-fresh, withheld or unknown card offers nothing."""
    return (isinstance(result, dict)
            and (result.get("status") == daily_budget.BUDGET_RESERVED
                 or result.get("reserved") is True)
            and is_trading is True)


def released_clock(released_at) -> "str | None":
    """'10:12 AM' (America/New_York) of a release stamp (UTC / offset string), or
    None when it is missing or unreadable. Never raises."""
    try:
        ts = _parse_utc(released_at)
        return None if ts is None else _clock(ts)
    except Exception:
        return None


def released_note(released_at) -> str:
    """"You marked this 'Not buying today' at 10:12 AM." -- the ET clock of
    `released_at`; an unreadable / missing time drops the clause. The wording
    lives in hold_reasons (one copy). Never raises."""
    return hold_reasons.released_note_text(released_clock(released_at))


def _group(holders_list):
    """[(key, [holder_text, ...])] grouped by ET clock minute of created_at, in
    holder order, the untimed group moved last."""
    groups: dict = {}
    for h in holders_list:
        ts = _parse_utc(h.get("created_at"))
        key = _UNTIMED if ts is None else _clock(ts)
        sh = h.get("shares")
        groups.setdefault(key, []).append(
            f"{h['ticker']} {sh} sh" if sh is not None else str(h["ticker"]))
    order = [k for k in groups if k is not _UNTIMED] + ([_UNTIMED] if _UNTIMED in groups else [])
    return [(k, groups[k]) for k in order]


def held_by_text(holders, limited, state="ok", today=None) -> "str | None":
    """'Today's used budget includes the 9:50 AM email: CVX 6 sh, WCC 3 sh -- not
    logged yet.' (several emails: 'Today's used budget includes the 9:50 AM email
    (CVX 6 sh) and the 11:32 AM email (NVDA 2 sh) -- not logged yet.'). None unless
    `state` is "ok", `limited` is truthy and `holders` is a non-empty list. A holder
    with no readable email time reads 'an email from today' (alone) or 'an earlier
    email' (among several), placed last. The wording states what the used budget
    includes, not that it caused any one card's size.

    `today` (a plain ET date) is accepted for callers that have it; a holder from
    another date is still listed, because the read is already keyed on the budget
    date -- it changes nothing. Never raises."""
    try:
        if state != "ok" or not limited or not isinstance(holders, list) or not holders:
            return None
        groups = _group(holders)
        if len(groups) == 1:
            key, items = groups[0]
            label = "an email from today" if key is _UNTIMED else f"the {key} email"
            return f"Today's used budget includes {label}: {', '.join(items)} — not logged yet."
        parts = []
        for key, items in groups:
            label = "an earlier email" if key is _UNTIMED else f"the {key} email"
            parts.append(f"{label} ({', '.join(items)})")
        joined = ", ".join(parts[:-1]) + f" and {parts[-1]}"
        return f"Today's used budget includes {joined} — not logged yet."
    except Exception:
        return None

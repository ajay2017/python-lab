"""The one place the top Grow pick's buy price is stated (PickZoneGuardEmailOnly;
owner decision 2026-12-28, option E).

Until this module the morning email's top card printed "Buy $lo-$hi ..." plus a separate
"Only act if price is still inside $lo-$hi" warning, 🏠 Grow Today's card printed the same band
inside a size line with no such statement, and the 11:30 pull-back card printed the 09:45 band
as "original zone". Three surfaces said three different things about one price. Owner decision
2026-12-28 (E): state both bounds of the band as the pick's buy price, as one decision line, and
delete the warning.

Single-source rule: the email top card, the 11:30 card and 🏠 Grow Today's card state the pick's
price through this helper only. No surface builds a "Buy $lo-$hi" or "$hi or less" string of its
own.

Why there is no bare "$hi or less": the cap alone has no floor. Read at 14:00, or the next day after
a gap down, a "$hi or less" order can fill below the pick's own stop, a buy that is stopped out on
the spot. So every line carries a floor: the band's lower bound at 09:45 (`MORNING`), the pick's stop
at 11:30 (`PULLBACK`, the same below-stop rule `intraday_entry` already applies to the name). The
11:30 email re-checks the gates and the market on the day; a morning line is read later, so it also
names its date.

Fails closed. `order_line` returns None (so no price line is printed anywhere) unless the size
and both band bounds are real, and in `MORNING` mode the sizing's own price is inside the band. A
band beside a no-size note is a second voice next to the decision (golden rule), so an exhausted or
leverage-held pick, which keeps `entry_lo` / `entry_hi` but has no `shares`, gets no line. The band is
never re-derived here: `lo` and `hi` are exactly the sizing's `entry_lo` / `entry_hi`
(`targets.entry_zone`, constants `TARGETS_ENTRY_ZONE_LOW_ATR_FRAC` / `_HIGH_ATR_FRAC`).

The sizing dict carries no price key (`daily_briefing._position_size_for_render`), so the price the
size was computed at is read back as `total_cost / shares` (`risk.position_sizing` rounds
`total_cost = shares * price` to cents; a budget cut re-prices it the same way). A sizing with no
`total_cost` therefore has no price to check and gets no `MORNING` line.

`order_text` takes an optional `money` formatter (PickZoneGuardEmailOnly follow-on, owner Q6
2026-12-28: the Watchlist card and 🏠 Home's lane card state the same line): 🏠 Home masks the owner's
dollar cost under Hide values, so it passes a callable that formats the cost in place of the default
`$N`; prices, shares and the % of book are never masked. A formatter that raises or returns a
non-string leaves the cost out of the line, never an exception.
`approx` (default "~") is the approximation sign; 🏠 Home's markdown captions pass "≈", because two
"~" in one line render as strikethrough there.

Pure: no streamlit, no I/O, no clock reads (the caller passes the day). No threshold lives here:
the band and stop come from the sizing, and the one number below is a one-cent rounding slack for the
price-in-band check, not a decision value. Plain text out; each sink escapes it. This decides what a
buy email tells the owner to do, so it is a `_GATE_FILES` member.
"""
from __future__ import annotations

import math
import numbers
from datetime import date, datetime

from stock_analyzer.text_fmt import share_word

MORNING = "morning"
PULLBACK = "pullback"

_PRICE_SLACK = 0.01   # rounding slack (dollars) on "the sizing's price is inside [lo, hi]"


def _fin(x):
    """x as a finite float, else None. bool, str and None are not numbers here."""
    if isinstance(x, bool) or not isinstance(x, numbers.Real):
        return None
    f = float(x)
    return f if math.isfinite(f) else None


def order_line(sizing, *, mode, stop=None) -> "dict | None":
    """The pick's buy order as numbers, or None when no honest order exists.

    `mode` is `MORNING` or `PULLBACK`. None unless the sizing is a dict with `shares` >= 1 and
    finite `entry_lo` <= `entry_hi`, both > 0; a bad `mode` is None too. `MORNING` also needs the
    sizing's own price (`total_cost / shares`) inside [lo, hi] (a cent of slack), so a sizing on a
    stale last-close fallback prints no band. `PULLBACK` needs a stop (it is the line's floor) and
    no band check: the price is meant to have fallen below `lo`; the stop must sit under `hi`.
    `stop` overrides `sizing["stop"]` (the 11:30 check's own stop, an ETF's is measured from the
    open). Returns {"shares", "lo", "hi", "stop", "cost", "port_pct", "mode"}."""
    if mode not in (MORNING, PULLBACK) or not isinstance(sizing, dict):
        return None
    sh = _fin(sizing.get("shares"))
    if sh is None or sh < 1:
        return None
    shares = int(math.floor(sh))
    lo, hi = _fin(sizing.get("entry_lo")), _fin(sizing.get("entry_hi"))
    if lo is None or hi is None or lo <= 0 or hi <= 0 or lo > hi:
        return None
    stp = _fin(stop if stop is not None else sizing.get("stop"))
    stp = stp if stp is not None and stp > 0 else None
    cost = _fin(sizing.get("total_cost"))
    cost = cost if cost is not None and cost > 0 else None
    if mode == MORNING:
        if cost is None:
            return None
        price = cost / shares
        if price < lo - _PRICE_SLACK or price > hi + _PRICE_SLACK:
            return None
    elif stp is None or stp >= hi:
        return None
    return {"shares": shares, "lo": lo, "hi": hi, "stop": stp, "cost": cost,
            "port_pct": _fin(sizing.get("port_pct")), "mode": mode}


def day_of(built_at) -> "date | None":
    """The ET calendar day of an email's `built_at` (a date, a datetime, or an ISO string that
    starts with one), else None. The value is already ET: never converted."""
    if isinstance(built_at, datetime):
        return built_at.date()
    if isinstance(built_at, date):
        return built_at
    if isinstance(built_at, str):
        try:
            return date.fromisoformat(built_at.strip()[:10])
        except ValueError:
            return None
    return None


def order_text(line, *, day=None, money=None, approx="~") -> "str | None":
    """The plain-text order line for `line` (from `order_line`), or None. `day` is the date the
    line is for (`day_of(built_at)`); a missing or non-date day leaves its clause out. `money`, when
    callable, formats the cost (float -> str) in place of the default `$N` (Hide values); a
    formatter that raises or returns a non-str leaves the cost out, keeping only the % of book.
    `approx` is the approximation sign before the share count and the cost (default "~", the email's
    HTML). A markdown sink passes "≈": two "~" in one line pair up as strikethrough in Streamlit
    markdown (seen live 2026-10-31, docs/queue.md #31), which would print the buy crossed out."""
    if not isinstance(line, dict) or line.get("mode") not in (MORNING, PULLBACK):
        return None
    when = f" ({day:%a} {day:%m-%d})" if isinstance(day, date) else ""
    if line["mode"] == PULLBACK and line.get("stop") is None:
        return None
    n = line["shares"]
    bits = []
    if line.get("cost") is not None:
        cost = f"${line['cost']:,.0f}"
        if callable(money):
            try:
                cost = money(line["cost"])
            except Exception:
                cost = None
            if not isinstance(cost, str):
                cost = None
        if cost is not None:
            bits.append(f"{approx}{cost}")
    if line.get("cost") is not None and line.get("port_pct") is not None:
        bits.append(f"{line['port_pct']:.1f}% of book")
    paren = f" ({', '.join(bits)})" if bits else ""
    head = f"Buy today{when}: {approx}{n} {share_word(n)}"
    if line["mode"] == MORNING:
        text = f"{head} between ${line['lo']:.2f} and ${line['hi']:.2f}{paren}"
        return text + (f" · stop ${line['stop']:.2f}" if line.get("stop") is not None else "")
    return (f"{head} at ${line['hi']:.2f} or less, while above the "
            f"${line['stop']:.2f} stop{paren}")

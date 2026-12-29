"""The Home Watchlist lane's render-ready view (BuyWindowSplit Part 2 C3b-3, not wired yet).

`view(grow, ...)` turns the BUDGETED Grow Today dict (`budget_view.postpass`'s
`new_brief["grow_today"]`, carrying `watchlist_lane` from `watchlist_lane.merge`) into the plain
text 🏠 Home's 📋 From your Watchlist block will print (C3b-4 / C3b-5 wire it): the lane's decision
for each name (a buy with its budgeted size, or why it has no size), the withdrawn / no-decision /
cooled lines, and the one-line day states (before the first scan, Grow Today holding new buys, the
market closed).

Pure: no I/O, no clock, no streamlit. Every string is plain text: this module adds no `**` or `<`
of its own, but the lines and reasons from `decide` and the cards pass through verbatim, so the
caller still escapes `$` for `st.caption` / `st.markdown` and uses `util.safe_html` for raw HTML.
Never raises: anything it can't read is the "unread" result, a line that says no decision
is made, never a silent empty block. The decisions themselves are not made here: the lane state
and the per-name calls come from `watchlist_lane.decide`, the sizes from `budget_view.postpass`;
this module only words them (and skips a no-decision / cooled name that Grow Today already holds
above, so one name is never stated twice).
"""
from __future__ import annotations

import math

from stock_analyzer import (budget_view, pick_order, session_phase, watchlist_card_call,
                            watchlist_lane)

UNREAD_LINE = "📋 No decision on Watchlist buys: today's Watchlist couldn't be read."
# The first scan slot is 09:45 ET all year (the Railway cron-scan schedule); not a constants.py value.
PRE_OPEN_LINE = "📋 No Watchlist buy before the 9:45 scan."
HELD_LINE = "📋 No Watchlist buy while 🏠 Grow Today holds new buys (above)."
NO_BUY_LINE = "📋 No Watchlist buy now."
# The Grow Today popover's label (app.py: `st.popover("Not buying these today?")`).
RELEASE_POINTER = " To free that room, use “Not buying these today?” above."
COOLED_PREFIX = "📋 Ready in today's scan, not a buy now: "
EMAILED_TAG = "📧 Emailed today"
# The no-size reasons moved to `watchlist_card_call` (the one decision a Watchlist card states, shared
# with the morning email's card); re-exported here unchanged.
NOT_SIZED_FAILED = watchlist_card_call.NOT_SIZED_FAILED
NOT_SIZED_NO_PRICE = watchlist_card_call.NOT_SIZED_NO_PRICE
NOT_SIZED_GENERIC = watchlist_card_call.NOT_SIZED_GENERIC

_CLOSED_FALLBACK = "📋 No Watchlist buy now: the market is closed."
_STATES = (watchlist_lane.STATE_OK, watchlist_lane.STATE_NOT_YET, watchlist_lane.STATE_UNREAD,
           watchlist_lane.STATE_CLOSED, watchlist_lane.STATE_HELD)


def _unread() -> dict:
    return {"state": "unread", "lines": [UNREAD_LINE], "cards": []}


def _num(v):
    """A finite float, else None (a bool, NaN, inf or non-number is None)."""
    if isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _tk(v) -> str:
    return str(v if v is not None else "").strip().upper()


def _join_names(names) -> str:
    """"A" / "A and B" / "A, B and C"."""
    if len(names) == 1:
        return names[0]
    return ", ".join(names[:-1]) + " and " + names[-1]


def _emailed_clause(allocs, held, sold) -> str:
    """The sentence naming the Watchlist names emailed with a size that still hold room; "" when
    none (or when it can't be read: no clause is said rather than a guess)."""
    names = watchlist_lane.emailed_open(allocs, held, sold)
    if not isinstance(names, list) or not names:
        return ""
    one = len(names) == 1
    return (f" {_join_names(names)} {'was' if one else 'were'} emailed with a size this morning: "
            f"{'its' if one else 'their'} room stays held in today's budget.")


def _unchecked_notes(card) -> list:
    """"⚠️ <why>." for each price-cross-check note the card carries (entry_unchecked)."""
    out = []
    unch = card.get("entry_unchecked")
    for u in (unch if isinstance(unch, list) else []):
        why = u.get("why") if isinstance(u, dict) else None
        if isinstance(why, str) and why.strip():
            out.append("⚠️ " + why.strip().rstrip(".") + ".")
    return out


def _size_text(card, sz, shares, mask, day=None) -> "str | None":
    """The card's budgeted size as `pick_order`'s one dated buy line (PickZoneGuardEmailOnly
    follow-on, owner Q6 2026-12-28), the same line the morning email's Watchlist card states:
    "Buy today: ≈N shares between $lo and $hi (≈$cost, P% of book) · stop $S". The cost is masked
    under Hide values (prices and percentages stay). None when `pick_order` finds no honest order
    line (the sizing's band or its price is missing or disagrees): no band is ever shown without
    its size, so the caller states no size. `card` is unused: the sizing is the one source."""
    line = pick_order.order_line(sz, mode=pick_order.MORNING)
    # "≈", not the email's "~": 🏠 Home prints this through st.caption (markdown), where two "~"
    # pair up as strikethrough and would cross the buy out (docs/queue.md #31, 2026-10-31)
    return pick_order.order_text(
        line, day=day, money=lambda d: budget_view._MASK if mask else f"${d:,.0f}", approx="≈")


def _card_view(card, called, mask, day=None) -> "dict | None":
    tk = _tk(card.get("ticker"))
    if not tk:
        return None
    emailed = bool(card.get("emailed"))
    out = {"ticker": tk, "call": "BUY", "emailed": emailed,
           "tag": EMAILED_TAG if emailed else None, "tier_name": card.get("tier_name"),
           "score": card.get("score"), "rr": card.get("rr"), "price": card.get("price"),
           "entry_lo": card.get("entry_lo"), "entry_hi": card.get("entry_hi"),
           "stop": card.get("stop"),
           "shares": None, "size_text": None, "no_size_reason": None, "notes": []}
    # The decision (a buy only with an order line, else why not) is `watchlist_card_call`'s: the
    # morning email's Watchlist card reads the same function, so the two print the same line.
    d = watchlist_card_call.decide(card, called=called)
    out["kind"], out["badge"] = d["kind"], d["badge"]
    sz = card.get("sizing") if "sizing" in card else None
    if d["kind"] == watchlist_card_call.KIND_BUY:
        shares = _num(sz.get("shares"))
        text = _size_text(card, sz, shares, mask, day)
        if text is None:
            out["kind"], out["badge"] = (watchlist_card_call.KIND_NO_DECISION,
                                         watchlist_card_call.BADGE_NO_DECISION)
            out["no_size_reason"] = NOT_SIZED_NO_PRICE
        else:
            out["shares"] = int(shares) if shares == int(shares) else shares
            out["size_text"] = text
            note = budget_view.card_note(sz, "lane", called)
            if note and not (emailed and sz.get("budget_reserved")):
                out["notes"].append(note)
    else:
        out["no_size_reason"] = d["line"]
    out["notes"].extend(_unchecked_notes(card))
    return out


def _ticker_set(v) -> set:
    """Upper-cased tickers from a set / list / tuple / frozenset of str; anything else is empty."""
    if not isinstance(v, (set, frozenset, list, tuple)):
        return set()
    return {_tk(x) for x in v if isinstance(x, str) and _tk(x)}


def _entries(lane, key) -> list:
    v = lane.get(key)
    return [e for e in v if isinstance(e, dict)] if isinstance(v, list) else []


def _view(grow, allocs, held, sold, phase, called, mask, releasable, day=None) -> dict:
    lane = grow["watchlist_lane"]
    if not isinstance(lane, dict):
        return _unread()
    state = lane.get("state")
    cards = lane.get("cards")
    if (state not in _STATES or not isinstance(cards, list)
            or any(not isinstance(c, dict) for c in cards)):
        return _unread()

    # Grow Today's day hold wins in every phase (a held day is the stronger statement than "the
    # scan hasn't run"); then a closed lane before the open; then any other closed lane.
    if (isinstance(grow.get("entry_hold"), dict) or grow.get("tone") == "bear"
            or state == watchlist_lane.STATE_HELD):
        return {"state": state, "cards": [],
                "lines": [HELD_LINE + _emailed_clause(allocs, held, sold)]}
    if state == watchlist_lane.STATE_CLOSED and phase == session_phase.PRE_OPEN:
        return {"state": state, "cards": [],
                "lines": [PRE_OPEN_LINE + _emailed_clause(allocs, held, sold)]}
    if state == watchlist_lane.STATE_CLOSED:
        banner = lane.get("banner")
        line = ("📋 " + banner) if isinstance(banner, str) and banner.strip() else _CLOSED_FALLBACK
        return {"state": state, "cards": [], "lines": [line]}

    # Fail closed on card shape (only here: a day-state branch above renders no card). A lane card
    # is an ENTER_NOW buy and one per ticker; anything else means the lane's cards can't be trusted.
    seen = set()
    for c in cards:
        tk = _tk(c.get("ticker"))
        if c.get("action") != "ENTER_NOW" or (tk and tk in seen):
            return _unread()
        seen.add(tk)
    views = [v for v in (_card_view(c, called, mask, day) for c in cards) if v is not None]
    lines = []
    if state != watchlist_lane.STATE_OK:
        banner = lane.get("banner")
        lines.append(("📋 " + banner.strip()) if isinstance(banner, str) and banner.strip()
                     else UNREAD_LINE)
    elif not views:
        lines.append(NO_BUY_LINE)

    rel = _ticker_set(releasable)
    for w in _entries(lane, "withdrawn"):
        line = w.get("line")
        if isinstance(line, str) and line.strip():
            lines.append(line + (RELEASE_POINTER if _tk(w.get("ticker")) in rel else ""))

    vetoes = watchlist_lane.grow_vetoes(grow)          # None = unread: skip nothing
    skip = vetoes if isinstance(vetoes, set) else set()
    for nd in _entries(lane, "no_decision"):
        line = nd.get("line")
        if (isinstance(line, str) and line.strip()
                and (_tk(nd.get("ticker")) not in skip or nd.get("emailed") is True)):
            lines.append(line)

    cooled = []
    for c in _entries(lane, "cooled"):
        tk = _tk(c.get("ticker"))
        if not tk or tk in skip:
            continue
        reason = c.get("reason")
        reason = reason.strip().rstrip(".") if isinstance(reason, str) else ""
        cooled.append(f"{tk} ({reason})" if reason else tk)
    if cooled:
        lines.append(COOLED_PREFIX + "; ".join(cooled) + ".")
    return {"state": state, "lines": lines, "cards": views}


def shown_buys(grow) -> dict:
    """{TICKER: shares or None} for the buy cards `view(grow)` shows (C3b-7, Opus review): the ONE
    reader behind every surface that counts or names Home's Watchlist lane buys (Today's Actions
    count, the weak-large trim card's "Reallocate to:"), so none of them counts a card the 📋 From
    your Watchlist block hides (a held / closed / unread lane, a malformed or duplicate card).
    `shares` is the size the block states, None when it states no size. {} when the lane isn't
    wired, shows no card, or on any error. Never raises."""
    try:
        v = view(grow)
        cards = v.get("cards") if isinstance(v, dict) else None
        out: dict = {}
        for c in (cards if isinstance(cards, list) else []):
            if isinstance(c, dict) and c.get("ticker"):
                out[c["ticker"]] = c.get("shares")
        return out
    except Exception:
        return {}


def view(grow, *, allocs=None, held=None, sold=None, phase=None, called=False,
         mask=False, releasable=None, day=None) -> "dict | None":
    """The render-ready Watchlist lane, or None when it isn't wired.

    `grow`: the BUDGETED Grow Today dict. None when `grow` is not a dict or carries no
    `watchlist_lane` key (the render shows nothing). Otherwise
    {"state": the lane state ("unread" for anything unreadable), "lines": [plain text lines, in
    print order], "cards": [card view, ...] in lane order}. A card view has "ticker", "call"
    ("BUY"), "emailed", "tag" (EMAILED_TAG or None), "tier_name", the card's own "score" / "rr" /
    "price" / "entry_lo" / "entry_hi" / "stop", "shares", "notes" and exactly one of "size_text"
    (the budgeted size) and "no_size_reason" (why the buy call has no size), plus the decision the
    card states (`watchlist_card_call.decide`: "kind" and "badge", additive; a card with no size
    is "not a buy today" or "no decision", though its lane call stays "BUY").

    `allocs` / `held` / `sold`: today's allocations and the held / sold-today ticker sets, for the
    emailed-names clause of the day-state lines (`watchlist_lane.emailed_open`; unread = no
    clause). `phase`: `session_phase.phase(now)["phase"]` (a closed lane before the open reads
    the 9:45-scan line). `called`: the budget cache's margin-called state. `mask`: privacy mode
    hides the cost dollars (prices and percentages stay). `releasable`: the tickers the caller's
    "Not buying these today?" popover offers right now (a set / list / tuple / frozenset of str;
    anything else, None included, is empty). A withdrawn line carries RELEASE_POINTER only for a
    ticker in it, so the pointer never names a control that isn't on screen. In C3b-5 it is the
    tickers of `budget_room.releasable(...)`, empty when the budget cache state isn't "ok".
    A lane card that isn't an ENTER_NOW call, or two cards for one ticker, read as unread.
    `day`: the ET date the size line is dated with ("Buy today (Mon 12-28): ..."); None (the
    default) leaves the date out. A card's `size_text` is `pick_order`'s one buy line (shares, both
    band bounds, cost, % of book, stop); a sized card with no honest order line reads as no size
    (`no_size_reason` NOT_SIZED_NO_PRICE), never a band beside a missing size. Never raises."""
    if not isinstance(grow, dict):
        return None
    try:
        if "watchlist_lane" not in grow:
            return None
        return _view(grow, allocs, held, sold, phase, called, mask, releasable, day)
    except Exception:
        return _unread()

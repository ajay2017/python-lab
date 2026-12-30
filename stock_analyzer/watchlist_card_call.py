"""The decision a Watchlist CARD states: the morning email's 📋 card and 🏠 Home's 📋 lane card
(EmailUnsizedReadyOpenNow, owner 2026-12-29). This is the decision a card prints (a buy only with an
order line), NOT the capture tag (`watchlist_lane_call`, which grades the lane's call).

Until now the email card read "✅ READY TO ENTER ... open the position today" for every ENTER_NOW
name, whatever its sizing said. On a leverage-held day (LeverageLimits B, live 2026-12-28) that put
"Not buying today: account leverage is 2.42x" under a green "READY TO ENTER": two voices. A card is a
buy ONLY when `pick_order.order_line(sizing, MORNING)` finds an honest order line (a whole share,
both band bounds, the sizing's own price inside the band); any other card is "not a buy today"
(a firm hold: the budget, a room, a cap) or "no decision" (a check that couldn't run), and its line
is exactly the text 🏠 Home's lane card prints for the same sizing. The kind is set by the same
branch that picks the line, so the two can never disagree.

`decide(card, called=..., note_kind=...)` returns {"kind", "badge", "tone", "line", "order"}: "order" is the
`order_line` dict for a buy (None otherwise), "line" the plain-text reason for a non-buy (None for
a buy). The branch order and the share parsing are `watchlist_lane_view._card_view`'s, carried over
verbatim (a missing / non-dict sizing is no decision; `{}` is no usable price; shares > 0 without an
order line is no usable price; else the budget note, else the F-255 no-size reason). `note_kind` ("lane",
the default, or "pick") only words that budget note (`budget_view.card_note`: a "pick" reads "One of
today's picks — not sized ..." for a used-up budget): it never moves the kind, so a 📋 card ("lane") and
the morning email's top pick and OTHER rows ("pick", HeldDayEmailBuyWords) can never disagree on buy /
not a buy.

The three badge strings equal `watchlist_mirror.BADGE_*` (a parity test keeps them in step);
`watchlist_mirror` is not imported here, because it pulls the page sizer into notify's import graph.

D1 C5 (Q2 b, owner 2026-12-29): a HELD card (`is_held_card`: ENTRY_HELD, or a NEAR_ENTRY fit / R:R /
group downgrade) has no sizing at all, so it reaches `decide` only through the morning email's held
list. It is stated here, before the sizing branches: "No decision: <reason>." when 🏠 Home's own
classifier (`watchlist_lane.is_abstention`) calls it an abstention (one classifier for both surfaces),
else "Held today: <reason>." plus the lift ("It lifts when ..."), or the count of the other checks that
also hold it. Every other card takes the existing branches unchanged (a golden grid pins it).

Pure: no I/O, no clock, no streamlit; never raises (anything it can't read is "no decision", never a
buy). Plain text out; each sink escapes it. This decides whether a buy email or Home's lane card
calls a buy, so it is a `_GATE_FILES` member.
"""
from __future__ import annotations

import math

from stock_analyzer import budget_view, group_cap, hold_reasons, own_chart_hold, pick_order
from stock_analyzer import watchlist_lane

KIND_BUY = "buy"
KIND_NOT_TODAY = "not_today"
KIND_NO_DECISION = "no_decision"
BADGE_BUY = "Ready to Enter"
BADGE_NOT_TODAY = "Not a buy today"
BADGE_NO_DECISION = "No decision"

NOT_SIZED_FAILED = "Not sized: sizing couldn't run."
NOT_SIZED_NO_PRICE = "Not sized: no usable price or stop."
NOT_SIZED_GENERIC = "Not sized today."

_TONE = {KIND_BUY: "green", KIND_NOT_TODAY: "amber", KIND_NO_DECISION: "grey"}
_BADGE = {KIND_BUY: BADGE_BUY, KIND_NOT_TODAY: BADGE_NOT_TODAY, KIND_NO_DECISION: BADGE_NO_DECISION}

# F-255 no-size causes, in `budget_view._UNSIZED_WHY` order, and the kind each one states (a firm cap
# is "not a buy today"; a check that couldn't run is "no decision": the page's `f255_cause` tones).
_UNSIZED_KIND = (
    ("holding_unknown", KIND_NO_DECISION),
    ("room_infeasible", KIND_NOT_TODAY),
    ("ceiling_infeasible", KIND_NOT_TODAY),
    ("capital_infeasible", KIND_NOT_TODAY),
    ("stop_infeasible", KIND_NO_DECISION),
    ("portfolio_unknown", KIND_NO_DECISION),
    ("budget_unknown", KIND_NO_DECISION),
    ("budget_released", KIND_NOT_TODAY),
    ("budget_exhausted", KIND_NOT_TODAY),
)


# D1 C5: a NEAR_ENTRY card is a "held" Ready name (not a natural "approaching the zone" one) when its
# suppression kind is a fit / R:R / group downgrade (G-05 sector, G-06 beta, G-13 R:R, G-39 group) or
# one of Home's lane abstentions (fit_unknown, beta_unknown, fit_unpriced, sector_unknown,
# group_unread, group_unmeasured). An ENTRY_HELD card is always held, whatever its hold kind.
HELD_NEAR_KINDS = (frozenset({"sector", "beta", "rr", group_cap.CHECK_GROUP})
                   | watchlist_lane._ABSTAIN_SUPPRESSION)
_HELD_ACTION = "ENTRY_HELD"
_NEAR_ACTION = "NEAR_ENTRY"
_PAGE_TAIL = " — "      # every page-worded tail of a `clears_when` text starts with this separator


def _num(v):
    """A finite float, else None (a bool, NaN, inf or non-number is None)."""
    if isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _result(kind, line=None, order=None) -> dict:
    return {"kind": kind, "badge": _BADGE[kind], "tone": _TONE[kind], "line": line, "order": order}


def _no_decision(line) -> dict:
    return _result(KIND_NO_DECISION, line)


def is_called(budget) -> bool:
    """True when the budget cache's state is "called" (net capital at or below zero, or the
    leverage limit): the same test the email's budget notes use."""
    return isinstance(budget, dict) and budget.get("state") == "called"


def _note_kind(sz) -> str:
    """The kind of a `budget_view.card_note` line, by the branch `card_note` took (its own order):
    an unknown budget is no decision; a leverage / room / floor hold, a release or an exhausted
    budget is not a buy today; any other note on a card with no size reads as no decision."""
    if sz.get("budget_leverage_held"):
        return KIND_NOT_TODAY
    if sz.get("budget_unknown"):
        return KIND_NO_DECISION
    if sz.get("budget_released"):
        return KIND_NOT_TODAY
    if sz.get("budget_room_held"):
        return KIND_NOT_TODAY
    if sz.get("budget_floor_held") or sz.get("budget_exhausted"):
        return KIND_NOT_TODAY
    return KIND_NO_DECISION


def _unsized_kind(sz) -> str:
    """The kind of a `budget_view.unsized_reason` phrase, by the flag that picked it (its order)."""
    if sz.get("budget_leverage_held") or sz.get("budget_room_held"):
        return KIND_NOT_TODAY
    if sz.get("capital_infeasible") and sz.get("one_share_capital_pct") is None:
        return KIND_NOT_TODAY       # "net capital is at or below zero": the page's amber capital cause
    if sz.get("budget_floor_held"):
        return KIND_NOT_TODAY
    for flag, kind in _UNSIZED_KIND:
        if sz.get(flag):
            return kind
    return KIND_NO_DECISION


def decide(card, *, called=False, note_kind="lane") -> dict:
    """The decision `card` (a Watchlist entry / lane card with a `sizing` dict) states.
    `called`: the budget cache's margin-called state (`is_called(budget)`). `note_kind`: "lane" (the
    default: a 📋 card) or "pick" (a Grow Today pick card) words the budget note only. Never raises."""
    try:
        return _decide(card, called, note_kind)
    except Exception:
        return _no_decision(NOT_SIZED_FAILED)


def is_held_card(card) -> bool:
    """True when `card` is a HELD Watchlist card (D1 C5): action ENTRY_HELD (any hold kind), or action
    NEAR_ENTRY with a suppression kind in `HELD_NEAR_KINDS`. A natural NEAR_ENTRY, an ENTER_NOW card,
    WATCH / WAIT / DATA_UNAVAILABLE, a Grow pick dict (no `action`) and anything that is not a dict
    are not held cards. Never raises."""
    try:
        if not isinstance(card, dict):
            return False
        action = card.get("action")
        if action == _HELD_ACTION:
            return True
        return action == _NEAR_ACTION and card.get("suppression_kind") in HELD_NEAR_KINDS
    except Exception:
        return False


def _lift_of(card) -> "str | None":
    """The lift clause of an ENTRY_HELD card's binding hold: its `clears_when` cut before the page
    tail ("... — re-checked every time you open this page"), no trailing period. None for the G-42
    own-chart hold (its reason already ends with the clearing clause), for a card with no readable
    `clears_when`, and for a text that is only a tail."""
    if card.get("hold_kind") == own_chart_hold.CHECK_HOLD:
        return None
    cw = card.get("clears_when")
    if not isinstance(cw, str) or not cw.strip():
        return None
    return cw.split(_PAGE_TAIL, 1)[0].strip().rstrip(".") or None


def _other_holds(card) -> int:
    """How many OTHER checks hold an ENTRY_HELD card beside its binding one: the rest of `holds`, plus
    the display-only group hold (`group_also_held`). A NEAR_ENTRY card has one hold."""
    if card.get("action") != _HELD_ACTION:
        return 0
    holds = card.get("holds")
    n = max(len(holds) - 1, 0) if isinstance(holds, list) else 0
    return n + (1 if card.get("group_also_held") else 0)


def _held_result(card) -> dict:
    """The decision a held card states (see the module docstring). `decide` wraps it: anything that
    raises here reads as "no decision", never a buy."""
    action = card["action"]
    reason = watchlist_lane.reason_of(card, action)
    if watchlist_lane.is_abstention(card):
        return _result(KIND_NO_DECISION, f"No decision: {reason}.")
    others = _other_holds(card)
    if others > 0:
        # lifting the binding hold would not make it a buy, so no lift clause is stated
        return _result(KIND_NOT_TODAY, f"Held today: {reason}; {others} other check"
                       f"{'s' if others != 1 else ''} also hold{'s' if others == 1 else ''} it.")
    lift = _lift_of(card) if action == _HELD_ACTION else None
    return _result(KIND_NOT_TODAY, f"Held today: {reason}." + (f" It lifts when {lift}." if lift else ""))


def _decide(card, called, note_kind="lane") -> dict:
    if not isinstance(card, dict):
        return _no_decision(NOT_SIZED_FAILED)
    if is_held_card(card):
        return _held_result(card)
    sz = card.get("sizing") if "sizing" in card else None
    shares = _num(sz.get("shares")) if isinstance(sz, dict) else None
    reserved = hold_reasons.budget_note(hold_reasons.BUDGET_RESERVED)
    if card.get("sizing_failed") is True or "sizing" not in card or not isinstance(sz, dict):
        return _no_decision(NOT_SIZED_FAILED)
    if not sz:
        return _no_decision(NOT_SIZED_NO_PRICE)
    if shares is not None and shares > 0:
        order = pick_order.order_line(sz, mode=pick_order.MORNING)
        if order is None:
            # sized, but no honest order line (band or price missing / disagreeing): no band is
            # shown without its size, so the card states no size and no budget note beside it
            return _no_decision(NOT_SIZED_NO_PRICE)
        return _result(KIND_BUY, None, order)
    note = budget_view.card_note(sz, note_kind, called)
    if isinstance(note, str) and note.strip() and note != reserved:
        return _result(_note_kind(sz), note)
    phrase = budget_view.unsized_reason(sz, called)
    line = NOT_SIZED_GENERIC if phrase == "no size" else f"Not sized: {phrase}."
    return _result(_unsized_kind(sz), line)


def kinds(entries, budget, skip=()) -> dict:
    """{TICKER: kind} for each Watchlist entry (upper-cased, stripped; an entry with no ticker or
    that is not a dict is skipped), each from its own `decide`. `budget` is the email's budget
    cache (`is_called`). `skip`: tickers left out (the email's top scan pick, whose card is not a
    Watchlist card and keeps its own words). The morning email's subject and inbox preview group the
    names by this, so a name the card calls "no decision" never reads "Not buying" there.
    Never raises."""
    out: dict = {}
    try:
        called = is_called(budget)
        left = {str(t or "").strip().upper() for t in (skip if isinstance(skip, (list, tuple, set))
                                                         else ())}
        for e in (entries if isinstance(entries, (list, tuple)) else []):
            if not isinstance(e, dict):
                continue
            tk = str(e.get("ticker") or "").strip().upper()
            if tk and tk not in out and tk not in left:
                out[tk] = decide(e, called=called)["kind"]
    except Exception:
        return out
    return out

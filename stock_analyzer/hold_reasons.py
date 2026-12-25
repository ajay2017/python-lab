"""Plain-English reasons a name that cleared every Grow Today check was held
back by PACING only (grow-today-owns-buys P3, OP-07 "gate the call, never the
candidate").

Pure text, no I/O, no Streamlit. Every number is interpolated from
constants.py -- never a literal. The daily new-position budget build adds its
own codes here later so both lanes speak with one voice.

Pacing text must never say "sized": "not sized" is reserved for the budget.
"""
from __future__ import annotations

from stock_analyzer import leverage_limits
from stock_analyzer.journal_read import CHECK_UNREAD as _TRADES_UNREAD
from stock_analyzer.macro_read import CHECK_UNREAD as _MACRO_UNREAD
from stock_analyzer.tone_freshness import CLEARS_READ_AGAIN
from stock_analyzer.trend_hold import CHECK_TREND as _TREND, CHECK_UNREAD as _TREND_UNREAD
from stock_analyzer.constants import (
    BUDGET_PARTIAL_MIN_FRACTION,
    COMPOSITE_BUY_FLAT_DAY,
    DAILY_NEW_POSITION_BUDGET_PCT,
    GROUP_CEILING,
    GROW_MAX_PICKS_BULL,
    GROW_MAX_PICKS_DEFAULT,
    MOVER_MAX_PICKS,
    SECTOR_CEILING,
)

PICK_CAP = "pick_cap"
SECTOR_SLOT = "sector_slot"
MOVER_CAP = "mover_cap"

REASON_CODES = (PICK_CAP, SECTOR_SLOT, MOVER_CAP)

FOOTER = ("Same checks as the picks above; held back only by pacing. "
          "No share size — not a second buy list.")


def reason_text(code, ctx=None) -> str:
    """Reason sentence for a hold `code`; "" for an unknown/None code (callers
    render nothing rather than inventing a reason). `ctx` may carry `sector`
    for the sector_slot code; a missing sector reads "that sector"."""
    ctx = ctx if isinstance(ctx, dict) else {}
    if code == PICK_CAP:
        return (f"Daily pick limit reached ({GROW_MAX_PICKS_BULL} on an up day / "
                f"{GROW_MAX_PICKS_DEFAULT} on a flat day).")
    if code == SECTOR_SLOT:
        sector = str(ctx.get("sector") or "").strip() or "that sector"
        return f"Another {sector} pick took today's one-per-sector slot."
    if code == MOVER_CAP:
        return f"Breakout limit reached ({MOVER_MAX_PICKS} per day)."
    return ""


OVERFLOW_HEADER = "✔ Also cleared every check — not one of today's picks"
WATCHLIST_TAG = "📋 On your Watchlist — check Ready to Enter there"
FLAT_HELD_HEADER = "⏸ Mixed market — held back by today's higher bar"


def _hold_why(hold) -> str:
    """The reason sentence of a Grow Today entry hold (buy-check C4b), "" when
    `hold` isn't one."""
    if not isinstance(hold, dict):
        return ""
    return str(hold.get("reason") or "the market move isn't usable").strip()


def _hold_clears(hold) -> str:
    c = hold.get("clears_when") if isinstance(hold, dict) else None
    return f" Resumes {str(c).strip()}." if c else ""


def leads_note(tone, hold=None) -> str:
    """Explainer under 'Momentum leads — not checked today'. Always says the
    names carry no verdict, so a lead is never read as a buy call. `hold` = the
    Grow Today `entry_hold` dict: when set, the note says the picks are held and
    why (never the flat-day wording)."""
    if isinstance(hold, dict):
        return (f"Grow Today holds new picks ({_hold_why(hold)}); these weren't "
                f"checked and carry no verdict — not buy calls.{_hold_clears(hold)}")
    if tone == "bear":
        return ("New entries are deferred while the market is risk-off; these "
                "weren't checked and carry no verdict. Resumes when the market "
                "tone recovers.")
    if tone == "flat":
        return (f"On a flat day Grow Today only checks its top few names with "
                f"momentum ≥ {COMPOSITE_BUY_FLAT_DAY}; these weren't checked, so "
                "they carry no verdict — not buy calls.")
    return ("Grow Today didn't check these today, so they carry no verdict — "
            "not buy calls.")


def adds_paused_note(names, hold=None) -> str:
    """Explainer under 'Adds paused on a flat/down day'. No size, by design.
    `hold` = the Grow Today `entry_hold` dict: held wording, never "next up day"."""
    who = ", ".join(str(n) for n in names) if names else "These holdings"
    if isinstance(hold, dict):
        return (f"{who} would qualify for an add-to-winner. Adds are held "
                f"({_hold_why(hold)}) — no size today.{_hold_clears(hold)}")
    return (f"{who} would qualify for an add-to-winner. Adds resume on the "
            "next up day — no size today.")


def adds_paused_label(tone, n, hold=None) -> str:
    if isinstance(hold, dict):
        if hold.get("check") == _MACRO_UNREAD:
            # buy-check C4m: the macro calendar couldn't be read (checked first:
            # a merged hold's clears_when also names the open).
            return f"Adds held — macro calendar couldn't be read ({n})"
        if hold.get("check") == _TRADES_UNREAD:
            # buy-check C5 chunk B: the trade journal couldn't be read (checked
            # before the not-today wording: a merged hold's clears_when names the open).
            return f"Adds held — trade journal couldn't be read ({n})"
        if hold.get("check") == _TREND_UNREAD:
            # entry-holds Batch A1: the S&P 500 trend couldn't be read (checked before the
            # not-today wording: a merged hold's clears_when may name the open).
            return f"Adds held — market trend couldn't be read ({n})"
        if hold.get("check") == _TREND:
            # entry-holds Batch A1: held by the S&P 500 trend until a close reads Steady or
            # Rising; never "until the market opens" (the open doesn't clear it).
            return f"Adds held — market trend ({n})"
        if hold.get("check") == "tone_unread":
            return f"Adds held — market move couldn't be read ({n})"
        if hold.get("also_check") in (_TREND, _TREND_UNREAD):
            # an early-return hold (not-today) the S&P 500 trend also holds
            # (`trend_hold.apply_to_grow`): the open alone doesn't clear it.
            return (f"Adds held — market trend couldn't be read ({n})"
                    if hold.get("also_check") == _TREND_UNREAD
                    else f"Adds held — market trend ({n})")
        if hold.get("clears_when") == CLEARS_READ_AGAIN:
            # a read from another day, not a pre-open / closed-day one
            return f"Adds held — the market move isn't today's ({n})"
        return f"Adds held until the market opens ({n})"
    kind = "down" if tone == "bear" else "flat"
    return f"Adds paused on a {kind} day ({n})"


# -- Daily new-position budget wording (docs/plans/daily-new-position-budget.md) --
# "not sized" belongs to the budget only; none of these says "not one of today's
# picks" (that phrase is the PACING header's, OVERFLOW_HEADER).
BUDGET_PARTIAL = "budget_partial"
BUDGET_EXHAUSTED = "budget_exhausted"
BUDGET_RESERVED = "budget_reserved"
BUDGET_UNKNOWN = "budget_unknown"
# Sizes held by the leverage limit (`leverage_limits`: at the limit, or the room under it
# buys no size). On a sizing dict it rides beside `budget_exhausted` (flag
# `budget_leverage_held`); as a `recommendations.rec_budget_state` code it is its own value.
BUDGET_LEVERAGE_HELD = "budget_leverage_held"
# A size the leverage room cut (a budget_partial whose binding room was the leverage room);
# a free-text `rec_budget_state` value, so no DDL.
BUDGET_LEVERAGE_CAPPED = "budget_leverage_capped"

# Sizes the post-trade sector / group room held (no size) or cut (a smaller size)
# (ClusterWeightUncapped C5a, `cap_room`); free-text `rec_budget_state` values, so no DDL.
BUDGET_GROUP_HELD = "budget_group_held"
BUDGET_GROUP_CAPPED = "budget_group_capped"
BUDGET_SECTOR_HELD = "budget_sector_held"
BUDGET_SECTOR_CAPPED = "budget_sector_capped"

# Each room code is listed before the generic code it also sets (a room cut keeps `budget_exhausted` /
# `budget_capped` set); `budget_view.rec_budget_state`'s tuple is the precedence.
BUDGET_CODES = (BUDGET_GROUP_CAPPED, BUDGET_SECTOR_CAPPED, BUDGET_PARTIAL,
                BUDGET_GROUP_HELD, BUDGET_SECTOR_HELD, BUDGET_EXHAUSTED, BUDGET_RESERVED,
                BUDGET_UNKNOWN, BUDGET_LEVERAGE_HELD, BUDGET_LEVERAGE_CAPPED)

_ROOM_HELD_KIND = {BUDGET_GROUP_HELD: "group", BUDGET_SECTOR_HELD: "sector"}
_ROOM_CAPPED_KIND = {BUDGET_GROUP_CAPPED: "group", BUDGET_SECTOR_CAPPED: "sector"}
_ROOM_CAP = {"group": GROUP_CEILING, "sector": SECTOR_CEILING}


def _usd(x) -> str:
    try:
        return f"${float(x):,.0f}"
    except (TypeError, ValueError):
        return "$0"


def _pct(x, fallback="0%") -> str:
    try:
        return f"{float(x):.1f}%"
    except (TypeError, ValueError):
        return fallback


def budget_status_line(pct_used, logged, allocated, listed, left,
                       list_label="this list") -> str:
    """Status line shown on every sizing surface. `list_label` names what
    `listed` covers on that surface (the emails say "this morning's emails",
    since their joint total includes entries the morning email does not show)."""
    return (f"New positions today: {_pct(pct_used)} of net capital "
            f"(logged {_usd(logged)} · allocated {_usd(allocated)} · "
            f"{list_label} {_usd(listed)}) — budget "
            f"{DAILY_NEW_POSITION_BUDGET_PCT:g}%, {_usd(left)} left")


def _lev_x(leverage, limit, held):
    """The measured leverage printed against the limit (`leverage_limits.shown_text`), or
    None when it isn't a finite number (the sentence then names only the limit: a missing
    figure is never invented)."""
    try:
        x = float(leverage)
    except (TypeError, ValueError):
        return None
    if x != x or abs(x) == float("inf"):
        return None
    return leverage_limits.shown_text(x, limit, held=held)


def leverage_why(kind=None, *, limit=None, n=None, m=None) -> str:
    """The card-length reason a leverage hold gives (no prefix; the callers add "Not
    buying today: "). `kind` "room" = what is left of the room under the limit buys less
    than one share; "floor" = it buys only `n` of the name's `m` shares, under the
    remainder floor; anything else = account leverage is at the limit or over it. The limit
    and the floor percentage come from the constants, never typed."""
    lim = leverage_limits.limit_text(limit)
    if kind == "room":
        return (f"what's left of the room under your {lim}× leverage limit buys less "
                "than one share")
    if kind == "floor":
        n = "?" if n is None else n
        m = "?" if m is None else m
        return (f"the room left under your {lim}× leverage limit buys only {n} of its "
                f"{m} shares, under {_floor_pct()}% of its full size")
    return f"account leverage is at or above your {lim}× limit"


def leverage_unsized_why(kind=None, limit=None) -> str:
    """The short no-size reason for a leverage hold (risk footer, day view, scorecard cell,
    Research box): same three kinds as `leverage_why`; the limit from the constant."""
    lim = leverage_limits.limit_text(limit)
    if kind == "room":
        return f"the room left under your {lim}× leverage limit is under one share"
    if kind == "floor":
        return (f"the room left under your {lim}× leverage limit buys under "
                f"{_floor_pct()}% of its full size")
    return f"account leverage is at or above your {lim}× limit"


def leverage_banner_text(leverage, basis_source, leverage_max=None) -> str:
    """The banner shown above sizes when the leverage limit holds them (no $: nothing to
    mask). `leverage` / `leverage_max` come from the budget cache; a missing figure is
    never invented (the sentence then names only the limit). `basis_source` ("journal" /
    "broker") names what the ratio was measured on: it can differ from 🔗 Risk Analysis's
    own leverage figure."""
    lim = leverage_limits.limit_text(leverage_max)
    x = _lev_x(leverage, leverage_max, True)
    if x is not None:
        head = (f"⛔ Not buying today: account leverage is {x}× "
                f"({leverage_limits.basis_text(basis_source)}), at or above your {lim}× limit.")
    else:
        head = f"⛔ Not buying today: account leverage is at or above your {lim}× limit."
    return f"{head} New buys are sized again when leverage is under {lim}×."


def leverage_preview_text(leverage, basis_source, leverage_max=None) -> str:
    """The Trade Journal BUY-confirm line when account leverage is already at the limit:
    the budget figure is not shown, and the entry itself is never blocked."""
    lim = leverage_limits.limit_text(leverage_max)
    x = _lev_x(leverage, leverage_max, True)
    if x is not None:
        lead = (f"Account leverage is {x}× ({leverage_limits.basis_text(basis_source)}), "
                f"at or above your {lim}× limit")
    else:
        lead = f"Account leverage is at or above your {lim}× limit"
    return f"{lead}: the app isn't buying today. This entry is not blocked."


def leverage_after_buy_text(leverage, basis_source, limit, at_limit) -> str:
    """The sentence the Trade Journal BUY preview appends: leverage after this buy,
    against the limit (`leverage_limits.after_buy`). Leading space, so it joins the
    budget sentence. A buy that reaches the limit says the app sizes no new buys until
    leverage is back under; the entry is never blocked."""
    lim = leverage_limits.limit_text(limit)
    basis = leverage_limits.basis_text(basis_source)
    if at_limit:
        x = _lev_x(leverage, limit, True)
        return (f" This buy takes account leverage to about {x}× ({basis}), at or above "
                f"your {lim}× limit: the app sizes no new buys until it is back under. "
                "This entry is not blocked.")
    x = _lev_x(leverage, limit, False)
    return f" Account leverage after this buy: about {x}× ({basis}), under your {lim}× limit."


def leverage_status_suffix(leverage, limit, left) -> str:
    """The end of the budget status line: leverage against the limit and the room left
    under it. "" when any of the three is missing (never invented)."""
    x = _lev_x(leverage, limit, None)
    try:
        room = float(left)
        lim_v = float(limit)
    except (TypeError, ValueError):
        return ""
    if x is None or room != room or abs(room) == float("inf") \
            or lim_v != lim_v or abs(lim_v) == float("inf"):
        return ""
    return (f" · leverage {x}× of your {leverage_limits.limit_text(lim_v)}× limit, "
            f"{_usd(room)} of room under it")


def _floor_pct() -> str:
    return f"{BUDGET_PARTIAL_MIN_FRACTION * 100:g}"


def floor_unsized_why() -> str:
    """The short no-size reason for a name the remainder floor cut (risk footer, day
    view, scorecard cell): the percentage from the constant, never typed."""
    return f"what's left of today's budget buys under {_floor_pct()}% of its full size"


def released_unsized_why() -> str:
    """The short no-size reason for a name the owner marked "Not buying today"
    (BuyWindowSplit 1b: risk footer, day view, scorecard cell)."""
    return "you marked it Not buying today"


def released_note_text(clock=None) -> str:
    """The one copy of the released-card sentence: "You marked this 'Not buying
    today' at 10:12 AM." `clock` is the ET clock string, or None / blank when the
    release time is unreadable ("You marked this 'Not buying today'.")."""
    c = str(clock or "").strip()
    return (f"You marked this 'Not buying today' at {c}." if c
            else "You marked this 'Not buying today'.")


def room_code(kind, held) -> str:
    """The `rec_budget_state` code of a post-trade room cut: `kind` "group" / "sector"; `held` True
    = no size, False = a smaller size. Any other kind reads as the sector's."""
    if kind == "group":
        return BUDGET_GROUP_HELD if held else BUDGET_GROUP_CAPPED
    return BUDGET_SECTOR_HELD if held else BUDGET_SECTOR_CAPPED


def _shares_text(n) -> str:
    return "? shares" if n is None else (f"{n} share" if n == 1 else f"{n} shares")


def _room_cap_pct(kind, ctx) -> float:
    try:
        return float(ctx.get("cap"))
    except (TypeError, ValueError):
        return _ROOM_CAP[kind]


def _room_label(kind, ctx) -> str:
    return str(ctx.get("label") or "").strip() or ("its group" if kind == "group" else "its sector")


def _room_worst_rider(kind, ctx) -> str:
    return (f" This counts today's other emailed buys as if they were in this {kind}."
            if ctx.get("worst") else "")


def _room_holders_text(ctx) -> str:
    """" Emailed, not logged yet: CVX 6 sh, WCC 3 sh." from `ctx["holders"]` ([{"ticker", "shares"}]);
    "" when there are none, so the owner can see which emailed buys use the room."""
    parts = []
    holders = ctx.get("holders")
    for h in (holders if isinstance(holders, (list, tuple)) else ()):
        if isinstance(h, dict) and str(h.get("ticker") or "").strip():
            sh = h.get("shares")
            parts.append(f"{h['ticker']} {sh} sh" if sh else str(h["ticker"]))
    return f" Emailed, not logged yet: {', '.join(parts)}." if parts else ""


def _room_note(status, ctx) -> str:
    """The note of a post-trade room code (`budget_note` routes here)."""
    if status in _ROOM_CAPPED_KIND:
        kind = _ROOM_CAPPED_KIND[status]
        m = ctx.get("m")
        return (f"Buy {_shares_text(ctx.get('n'))}, not {'?' if m is None else m}: cut so "
                f"{_room_label(kind, ctx)} stays at or under your {_room_cap_pct(kind, ctx):g}% "
                f"{kind} cap." + _room_worst_rider(kind, ctx))
    kind = _ROOM_HELD_KIND[status]
    cap = _room_cap_pct(kind, ctx)
    if ctx.get("by") == "floor":
        n, m = ctx.get("n"), ctx.get("m")
        return (f"Not buying today: the room left in {_room_label(kind, ctx)} under your {cap:g}% "
                f"{kind} cap buys only {'?' if n is None else n} of its "
                f"{'?' if m is None else m} shares, under {_floor_pct()}% of its full size.")
    if ctx.get("at_cap"):
        # "would be": the group is at the cap only because it joins through a name bought today
        verb = "would be" if ctx.get("merged") else "is"
        return (f"Not buying today: {_room_label(kind, ctx)} {verb} at or above your {cap:g}% "
                f"{kind} cap at today's prices.")
    if not ctx.get("used"):
        # nothing bought today is in it: the holdings alone leave less than one share of room
        return (f"Not buying today: the room left in {_room_label(kind, ctx)} under your {cap:g}% "
                f"{kind} cap is under one share.")
    return (f"Not buying today: today's other buys in {_room_label(kind, ctx)} use the room left "
            f"under your {cap:g}% {kind} cap." + _room_holders_text(ctx)
            + _room_worst_rider(kind, ctx))


def room_unsized_why(kind, by=None, cap=None) -> str:
    """The short no-size reason for a name a post-trade room held (risk footer, day view, scorecard
    cell, Research box): `by` "floor" = the room buys under BUDGET_PARTIAL_MIN_FRACTION of its full
    size, anything else = under one share. The cap from the constant unless `cap` is given."""
    k = "group" if kind == "group" else "sector"
    pct = _room_cap_pct(k, {"cap": cap})
    if by == "floor":
        return (f"the room left under your {pct:g}% {k} cap buys under {_floor_pct()}% of its "
                "full size")
    return f"the room left under your {pct:g}% {k} cap is under one share"


def room_note_from_sizing(sz) -> "str | None":
    """The note of a (budget-adjusted) sizing dict a post-trade room held or cut
    (`budget_room_held` / `budget_room_capped`, `daily_budget.apply_to_sizing`), None for any
    other sizing. The one reader the card, email and Research sites share."""
    if not isinstance(sz, dict):
        return None
    kind = sz.get("budget_room_kind")
    if sz.get("budget_room_held"):
        return budget_note(room_code(kind, True), {
            "by": sz.get("budget_room_by"), "label": sz.get("budget_room_label"),
            "cap": sz.get("budget_room_cap"), "at_cap": sz.get("budget_room_at_cap"),
            "merged": sz.get("budget_room_merged"),
            "worst": sz.get("budget_room_worst"), "used": sz.get("budget_room_used"),
            "holders": sz.get("budget_room_holders"),
            "n": sz.get("budget_floor_shares"), "m": sz.get("budget_full_shares")})
    if sz.get("budget_room_capped"):
        return budget_note(room_code(kind, False), {
            "label": sz.get("budget_room_label"), "cap": sz.get("budget_room_cap"),
            "worst": sz.get("budget_room_worst"), "n": sz.get("shares"),
            "m": sz.get("budget_uncapped_shares")})
    return None


def _leverage_note(ctx) -> str:
    why = str(ctx.get("why") or "").strip()
    if not why:
        why = leverage_why(ctx.get("kind"), limit=ctx.get("limit"),
                           n=ctx.get("n"), m=ctx.get("m"))
    return f"Not buying today: {why}."


def budget_note(status, ctx=None) -> str:
    """Per-item note for a budget status; "" for any other status. A leverage hold
    (`BUDGET_LEVERAGE_HELD`, or `BUDGET_EXHAUSTED` with `called_by` "leverage") reads
    as leverage, never as net capital at or below zero; `ctx["why"]` is the budget's
    own reason sentence (with the measured figure) when the caller has it, else
    `ctx["kind"]` ("room" / "floor") with `limit` / `n` / `m` (`leverage_why`). A
    `BUDGET_LEVERAGE_CAPPED` reads "Sized from the room left under your X× leverage
    limit — n of m shares" (X from the constant). A
    `BUDGET_EXHAUSTED` with `ctx["floor"]` (the remainder floor) reads as "buys only
    n of its m shares", after the called branch. A `BUDGET_EXHAUSTED` with
    `ctx["released"]` (the owner's "Not buying today", BuyWindowSplit 1b) reads
    `released_note_text(ctx["clock"])`, also after the called branch. The four post-trade room
    codes (`BUDGET_GROUP_HELD` / `BUDGET_SECTOR_HELD` / `BUDGET_GROUP_CAPPED` / `BUDGET_SECTOR_CAPPED`,
    ClusterWeightUncapped C5a) read from `ctx`: `label` (the sentence noun phrase), `cap` (default
    the constant), `n` / `m` (shares), and for a held one `by` ("floor"), `at_cap` (with `merged`:
    "would be at or above", the group is at the cap only through a name bought today), `holders`
    ([{"ticker", "shares"}] of the emailed buys using the room) and `worst` (the rider)."""
    ctx = ctx if isinstance(ctx, dict) else {}
    if status in _ROOM_HELD_KIND or status in _ROOM_CAPPED_KIND:
        return _room_note(status, ctx)
    if status == BUDGET_LEVERAGE_HELD or (
            status == BUDGET_EXHAUSTED and ctx.get("called_by") == leverage_limits.CALLED_BY):
        return _leverage_note(ctx)
    if status == BUDGET_LEVERAGE_CAPPED:
        return (f"Sized from the room left under your "
                f"{leverage_limits.limit_text(ctx.get('limit'))}× leverage limit — "
                f"{ctx.get('n', '?')} of {ctx.get('m', '?')} shares.")
    if status == BUDGET_PARTIAL:
        return (f"Sized from what's left of today's budget — "
                f"{ctx.get('n', '?')} of {ctx.get('m', '?')} shares.")
    if status == BUDGET_EXHAUSTED and ctx.get("called"):
        return ("Not sized: net capital is at or below zero, so there is no "
                "new-position budget today.")
    if status == BUDGET_EXHAUSTED and ctx.get("released"):
        return released_note_text(ctx.get("clock"))
    if status == BUDGET_EXHAUSTED and ctx.get("floor"):
        # BuyWindowSplit 1a: the room left buys only a sliver of the F-255 size.
        n, m, pct = ctx.get("n"), ctx.get("m"), _floor_pct()
        n = "?" if n is None else n
        m = "?" if m is None else m
        if ctx.get("is_pick") is False:
            return (f"Not sized: what's left of today's budget buys only {n} of its "
                    f"{m} shares, under {pct}% of its full size. Resets tomorrow.")
        return (f"One of today's picks — not sized: what's left of today's budget "
                f"buys only {n} of its {m} shares, under {pct}% of its full size. "
                f"Resets tomorrow if it still qualifies.")
    if status == BUDGET_EXHAUSTED and ctx.get("is_pick") is False:
        return (f"Not sized: today's new-position budget "
                f"({DAILY_NEW_POSITION_BUDGET_PCT:g}% of net capital) is already "
                f"used. Resets tomorrow.")
    if status == BUDGET_EXHAUSTED:
        return (f"One of today's picks — not sized: today's new-position budget "
                f"({DAILY_NEW_POSITION_BUDGET_PCT:g}% of net capital) is already "
                f"used. Resets tomorrow if it still qualifies.")
    if status == BUDGET_RESERVED:
        return "Reserved by today's email run"
    if status == BUDGET_UNKNOWN:
        why = str(ctx.get("why") or "").strip() or "a required input was unavailable"
        return f"Size withheld — today's new-position budget couldn't be checked ({why})."
    return ""


def budget_over_line(pct_used) -> str:
    """Logged buys alone are already above the budget.  Worded "Logged buys
    alone" (#21, owner 2026-11-14): the status line beside it counts logged +
    emailed allocations + this list, so both lines reading "today's new buys"
    showed two different percentages for what looked like one thing."""
    return (f"Logged buys alone are {_pct(pct_used, '?%')} of net capital — above the "
            f"{DAILY_NEW_POSITION_BUDGET_PCT:g}% daily budget; nothing new "
            f"sized today.")

"""Plain-English reasons a name that cleared every Grow Today check was held
back by PACING only (grow-today-owns-buys P3, OP-07 "gate the call, never the
candidate").

Pure text, no I/O, no Streamlit. Every number is interpolated from
constants.py -- never a literal. The daily new-position budget build adds its
own codes here later so both lanes speak with one voice.

Pacing text must never say "sized": "not sized" is reserved for the budget.
"""
from __future__ import annotations

from stock_analyzer import leverage_stopgap
from stock_analyzer.journal_read import CHECK_UNREAD as _TRADES_UNREAD
from stock_analyzer.macro_read import CHECK_UNREAD as _MACRO_UNREAD
from stock_analyzer.tone_freshness import CLEARS_READ_AGAIN
from stock_analyzer.trend_hold import CHECK_TREND as _TREND, CHECK_UNREAD as _TREND_UNREAD
from stock_analyzer.constants import (
    BUDGET_PARTIAL_MIN_FRACTION,
    COMPOSITE_BUY_FLAT_DAY,
    DAILY_NEW_POSITION_BUDGET_PCT,
    GROW_MAX_PICKS_BULL,
    GROW_MAX_PICKS_DEFAULT,
    MOVER_MAX_PICKS,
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
# entry-holds A2: sizes held by the 3.0x leverage stopgap (`leverage_stopgap`). On a
# sizing dict it rides beside `budget_exhausted` (flag `budget_leverage_held`); as a
# `recommendations.rec_budget_state` code it is its own value.
BUDGET_LEVERAGE_HELD = "budget_leverage_held"

BUDGET_CODES = (BUDGET_PARTIAL, BUDGET_EXHAUSTED, BUDGET_RESERVED, BUDGET_UNKNOWN,
                BUDGET_LEVERAGE_HELD)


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


def leverage_unsized_why() -> str:
    """The short no-size reason for a leverage hold (risk footer, day view, scorecard
    cell): the limit from the constant, never typed."""
    return f"account leverage is above the {leverage_stopgap.limit_text()}× limit"


def leverage_banner_text(leverage, basis_source, leverage_max=None) -> str:
    """The banner shown above sizes when the 3.0x leverage stopgap holds them (no $:
    nothing to mask). `leverage` / `leverage_max` come from the budget cache; a missing
    figure is never invented (the sentence then names only the limit). `basis_source`
    ("journal" / "broker") names what the ratio was measured on: it can differ from
    🔗 Risk Analysis's own leverage figure."""
    lim = leverage_stopgap.limit_text(leverage_max)
    try:
        x = float(leverage)
    except (TypeError, ValueError):
        x = None
    if x is not None and x == x and abs(x) != float("inf"):
        head = (f"⛔ New-position sizes held: account leverage is "
                f"{leverage_stopgap.shown_text(x, leverage_max)}× "
                f"({leverage_stopgap.basis_text(basis_source)}), above the {lim}× limit.")
    else:
        head = f"⛔ New-position sizes held: account leverage is above the {lim}× limit."
    return (f"{head} Buy calls still show, without a size. Sizes return when "
            f"leverage is {lim}× or lower.")


def leverage_preview_text(leverage, basis_source, leverage_max=None) -> str:
    """The Trade Journal BUY-confirm line when the leverage stopgap holds sizes: the
    budget figure is not shown, and the entry itself is never blocked."""
    lim = leverage_stopgap.limit_text(leverage_max)
    try:
        x = float(leverage)
    except (TypeError, ValueError):
        x = None
    if x is not None and x == x and abs(x) != float("inf"):
        lead = (f"Account leverage is {leverage_stopgap.shown_text(x, leverage_max)}× "
                f"({leverage_stopgap.basis_text(basis_source)}), above the {lim}× limit")
    else:
        lead = f"Account leverage is above the {lim}× limit"
    return (f"{lead}, so new-position sizes are held until leverage limits are set. "
            "This entry is not blocked.")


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


def _leverage_note(ctx) -> str:
    why = str(ctx.get("why") or "").strip()
    if not why:
        why = (f"account leverage is above the {leverage_stopgap.limit_text()}× limit "
               "that holds new-position sizes until leverage limits are set")
    return f"Not sized: {why}."


def budget_note(status, ctx=None) -> str:
    """Per-item note for a budget status; "" for any other status. A leverage hold
    (`BUDGET_LEVERAGE_HELD`, or `BUDGET_EXHAUSTED` with `called_by` "leverage") reads
    as leverage, never as net capital at or below zero; `ctx["why"]` is the budget's
    own reason sentence (with the measured figure) when the caller has it. A
    `BUDGET_EXHAUSTED` with `ctx["floor"]` (the remainder floor) reads as "buys only
    n of its m shares", after the called branch. A `BUDGET_EXHAUSTED` with
    `ctx["released"]` (the owner's "Not buying today", BuyWindowSplit 1b) reads
    `released_note_text(ctx["clock"])`, also after the called branch."""
    ctx = ctx if isinstance(ctx, dict) else {}
    if status == BUDGET_LEVERAGE_HELD or (
            status == BUDGET_EXHAUSTED and ctx.get("called_by") == leverage_stopgap.CALLED_BY):
        return _leverage_note(ctx)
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

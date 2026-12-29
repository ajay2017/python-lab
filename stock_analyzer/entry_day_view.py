"""The statement layer for 🏠 Grow Today on a day it isn't (fully) buying (round (b) C2;
docs/plans/grow-not-buying-day.md section 1.1 / 1.3 / 1.7; owner 2026-12-01).

2026-11-30 (owner screenshot, TER): the daily new-position budget was already used, so the
pick carried no share count, yet the header said "Cleared all 5 portfolio checks — vetted
for entry", the banner said the picks were "ready to enter within your sizing rules", the
card said "Cleared to act within position-sizing rules" and Today's Actions counted it as a
Grow Today call.  Four sentences, one decision (does this pick have a size today?), told
four ways.  This module is the ONE place that decision becomes words.

It reads the POST-BUDGET ``grow_today`` dict (``budget_view.postpass`` output: holds decided,
sizes final) and DECIDES NO HOLD: every hold (tone, macro, journal, trend, the after-close
hold) is owned by the module that decides it; this layer only says what the day is.

Sized = the risk footer's rule: a finite ``sizing.shares`` above zero (``budget_view._num``,
the footer's own reader).  One exception, the 🆕 New Positions card's one-liner alone
(``card_one_liner`` via ``_has_order``, PickZoneGuardEmailOnly C3): a sized pick with no
``pick_order`` MORNING order line (no usable entry band, an ATR-fallback data fault) reads
unsized there, while the day state, banner and footer still count it as sized (row
GrowNoOrderSizedVoices: the fix is at the producer, a no-shares marker).  A test pins ``n_sized`` equal to
``budget_view.risk_footer(...)["n_sized"]``.  The footer's crash path (it reports no setups
while the list has some) is ``unknown`` here, never "ready".

Round (b) C3 (TrendHeldCardsGreyed, HeroToneVsTrendHold, UnsizedCardGoColour) adds the
held-day statements here: ``day_state``'s ``hero_line`` (the tone card's "New entries held"
line), ``held_card_view`` (the greyed card of a name the S&P 500 trend held),
``display_grow_for_disclosures`` (a render-only copy that restores the overflow / flat-day
names the trend pass parked) and ``card_line_is_unsized``.  The trend wording itself comes
from ``trend_hold`` (this module types no trend label).

Pure: no clock, no streamlit, no db, no network.  Never raises, never mutates its input,
and every value it returns is JSON-safe.  Plain text only (the callers escape it at the
HTML sink).
"""
from __future__ import annotations

import math

from stock_analyzer import budget_view, daily_budget, grow_rr_note, hold_reasons, pick_order, score_text
from stock_analyzer import leverage_limits
from stock_analyzer import journal_read, macro_read, tone_freshness, trend_hold
from stock_analyzer import watchlist_card_call
from stock_analyzer.signal_reconciliation import GO_TAIL

# The three calls a card can state (watchlist_card_call's own strings: one decision, so the
# email card, the Home lane card and the Grow Today pick card never disagree).
KIND_BUY = watchlist_card_call.KIND_BUY
KIND_NOT_TODAY = watchlist_card_call.KIND_NOT_TODAY
KIND_NO_DECISION = watchlist_card_call.KIND_NO_DECISION

# The surfaces that state "does this pick have a size today?", for decision-consistency
# Phase 1's registry (docs/plans/decision-consistency.md).  held_cards (``held_card_view``)
# and hero_line (``day_state``'s ``hero_line``) were built in round (b) C3; the pick card's
# badge and the tier summary line above the cards state the same call (GrowCardNotABuy).
SURFACES = (
    "grow_header", "picks_banner", "pick_card_one_liner", "held_cards",
    "todays_actions_count", "hero_line", "analysis_scorecard_shares",
    "pick_card_badge", "pick_tier_summary",
)

_CLEARED = "Cleared all 5 portfolio checks — vetted for entry."
_CLEARED_NONE = "Cleared all 5 portfolio checks, but none has a size today"
_BANNER_BASE = ("Composite score, sector diversity, concentration limits, macro event "
                "check, and act-today conflicts all cleared.")
_BANNER_READY = " The app considers these ready to enter within your sizing rules."
_BANNER_UNKNOWN = (" Sizes couldn't be totalled today, so this list is for reference, "
                   "not as an entry today.")
_CARD_TAIL = "Cleared every check, but not sized today"

# `budget_view`'s own wording for "a sizing dict with no flag": omitted from sentences.
_GENERIC_WHY = budget_view.unsized_reason(None)

_TIME_PHASES = (tone_freshness.PHASE_PRE_OPEN, tone_freshness.PHASE_AFTER_CLOSE,
                tone_freshness.PHASE_CLOSED_DAY, tone_freshness.PHASE_EARLIER_DAY)
_KIND_BY_CHECK = {
    tone_freshness.CHECK_UNREAD: "tone_unread",
    macro_read.CHECK_UNREAD: "macro_unread",
    journal_read.CHECK_UNREAD: "trades_unread",
    trend_hold.CHECK_TREND: "trend",
    trend_hold.CHECK_UNREAD: "trend_unread",
}


# ── the sized rule ───────────────────────────────────────────────────────────

def _is_sized(item) -> bool:
    """The risk footer's rule: a dict item whose ``sizing.shares`` is finite and > 0."""
    if not isinstance(item, dict):
        return False
    sz = item.get("sizing")
    sh = budget_view._num(sz.get("shares")) if isinstance(sz, dict) else None
    return sh is not None and sh > 0


def _items(grow, key) -> list:
    v = grow.get(key) if isinstance(grow, dict) else None
    return list(v) if isinstance(v, (list, tuple)) else []


def _scope(items, called) -> tuple:
    """``(n, n_sized, whys)`` over a list of setups: ``whys`` is the no-size reason of each
    unsized one (a non-dict item counts as a setup, never as sized)."""
    n = n_sized = 0
    whys = []
    for it in items:
        n += 1
        if _is_sized(it):
            n_sized += 1
            continue
        sz = it.get("sizing") if isinstance(it, dict) else None
        whys.append(budget_view.unsized_reason(sz, called))
    return n, n_sized, whys


def _reason_text(whys) -> "str | None":
    """The distinct, non-generic reasons joined; None when there is none to name."""
    seen = []
    for w in whys:
        if isinstance(w, str) and w and w != _GENERIC_WHY and w not in seen:
            seen.append(w)
    return "; ".join(seen) if seen else None


def _footer_crashed(grow, called) -> bool:
    """True when ``risk_footer`` reports no setups although the list has dict setups: its
    crash path, so the sizes can't be totalled (never read as "ready")."""
    has_setups = any(isinstance(it, dict) for k in ("new_picks", "add_positions")
                     for it in _items(grow, k))
    if not has_setups:
        return False
    rf = budget_view.risk_footer(grow, called=called)
    return not isinstance(rf, dict) or (rf.get("state") == "unknown"
                                        and rf.get("n_setups") == 0)


# ── hold fields ──────────────────────────────────────────────────────────────

def hold_kind(hold) -> "str | None":
    """The one classifier of an ``entry_hold``: ``pre_open`` / ``after_close`` /
    ``closed_day`` / ``earlier_day`` / ``tone_unread`` / ``macro_unread`` /
    ``trades_unread`` / ``trend`` / ``trend_unread``; None for a hold it doesn't
    recognise and for anything that isn't a dict (never raises)."""
    if not isinstance(hold, dict):
        return None
    check = hold.get("check")
    if not isinstance(check, str):
        return None
    if check == tone_freshness.CHECK_NOT_TODAY:
        phase = hold.get("phase")
        return phase if phase in _TIME_PHASES else None
    return _KIND_BY_CHECK.get(check)


_hold_kind = hold_kind   # the old private name, kept so nothing importing it breaks


def _text(v) -> "str | None":
    return v if isinstance(v, str) and v else None


# ── statements ───────────────────────────────────────────────────────────────

def _header(grow, n, n_sized, reason) -> str:
    if n_sized == 0:
        return f"{_CLEARED_NONE} ({reason})." if reason else f"{_CLEARED_NONE}."
    if n_sized == n:
        return _CLEARED
    return f"{_CLEARED} {n - n_sized} of {n} not sized today."


def _held_hero_line(grow, out) -> "str | None":
    """The hero tone card's line on a held day: the binding hold's reason, then the trend
    clause when the S&P 500 trend also holds the day.  A tone-unread hold gets none (the
    card carries its own note)."""
    if out["hold_kind"] == "tone_unread":
        return None
    reason = out["hold_reason"]
    line = f"New entries held: {reason}." if reason else "New entries held."
    if out["also_trend"]:
        clause = trend_hold.hero_clause(grow.get("trend_hold"),
                                        after_close=out["hold_kind"] == "after_close")
        if clause is not None:
            line += " " + clause
    return line


def _banner(state, pn, pn_sized, preason) -> "dict | None":
    if pn == 0:
        return None
    if state == "unknown":
        return {"text": _BANNER_BASE + _BANNER_UNKNOWN, "muted": True}
    if pn_sized == 0:
        why = f" ({preason})" if preason else ""
        return {"text": (f"{_BANNER_BASE} None has a size today{why}; listed for "
                         "reference, not as an entry today."), "muted": True}
    text = _BANNER_BASE + _BANNER_READY
    if pn_sized < pn:
        text += f" {pn - pn_sized} of {pn} have no size today; each card says why."
    return {"text": text, "muted": False}


def _count_text(grow, state, n, n_sized) -> str:
    if state in ("buying_unsized", "buying_partial"):
        suffix = "none sized" if n_sized == 0 else f"{n_sized} sized"
        k = tone_freshness.lane_sized_count(grow)       # C3b-7: sized Watchlist lane buys count too
        return f"{n} Grow Today ({suffix})" + (f" · {k} Watchlist" if k > 0 else "")
    return tone_freshness.grow_count_text(grow)


def _blank(state, called) -> dict:
    return {
        "state": state, "called": bool(called),
        "hold_kind": None, "also_trend": False, "hold_reason": None, "hold_clears": None,
        "n": 0, "n_sized": 0 if state != "unknown" else None,
        "n_picks": 0, "n_picks_sized": 0 if state != "unknown" else None,
        "unsized_reason": None,
        "header": None, "count_text": None,
        "picks_banner": None, "show_per_idea_caption": False,
        "hero_line": None,
    }


def day_state(grow, *, tone, called=False) -> dict:
    """The day's statements, from the post-budget ``grow_today``.  JSON-safe; never raises.

    ``state``: ``offline`` (``grow`` isn't a dict: every text None) / ``held`` (an
    ``entry_hold``) / ``protect`` (a bear day) / ``no_setups`` / ``buying`` (every setup
    sized) / ``buying_partial`` / ``buying_unsized`` (none sized) / ``unknown`` (the sizes
    couldn't be totalled: never "ready").  ``hold_kind``: ``pre_open`` / ``after_close`` /
    ``closed_day`` / ``earlier_day`` / ``tone_unread`` / ``macro_unread`` / ``trades_unread``
    / ``trend`` / ``trend_unread`` (None for a hold it doesn't recognise); ``also_trend``:
    the S&P 500 trend also holds the day; ``hold_reason`` / ``hold_clears``: the hold's
    own strings.  Counts: ``n`` / ``n_sized`` over picks + adds, ``n_picks`` /
    ``n_picks_sized`` over the new picks (the banner's scope); ``unsized_reason`` names
    why the unsized setups have no size.  Statements: ``header`` (Grow Today's "Cleared
    all 5 portfolio checks" line, or None), ``count_text`` (Today's Actions' Grow Today
    line), ``picks_banner`` (``{"text", "muted"}`` or None) and ``show_per_idea_caption``
    (a pick has a size), ``hero_line`` (the hero tone card's line: "New entries held: ..."
    on a held day, or the trend clause on a bear day; None on every other state and on a
    tone-unread hold, whose own note is on the card).  ``called``: the budget cache's
    "called" state (it changes the reason wording)."""
    called = bool(called)
    try:
        if not isinstance(grow, dict):
            return _blank("offline", called)
        picks, adds = _items(grow, "new_picks"), _items(grow, "add_positions")
        pn, pn_sized, pwhys = _scope(picks, called)
        n, n_sized, whys = _scope(picks + adds, called)
        out = _blank("no_setups", called)
        out.update(n=n, n_sized=n_sized, n_picks=pn, n_picks_sized=pn_sized,
                   unsized_reason=_reason_text(whys))
        hold = grow.get("entry_hold")
        if isinstance(hold, dict):
            out.update(state="held", hold_kind=_hold_kind(hold),
                       hold_reason=_text(hold.get("reason")),
                       hold_clears=_text(hold.get("clears_when")),
                       also_trend=hold.get("also_check") in (trend_hold.CHECK_TREND,
                                                             trend_hold.CHECK_UNREAD))
            out["count_text"] = _count_text(grow, "held", n, n_sized)
            out["hero_line"] = _held_hero_line(grow, out)
            return out
        if tone == "bear" or grow.get("tone") == "bear":
            out.update(state="protect",
                       also_trend=isinstance(grow.get("trend_hold"), dict))
            out["count_text"] = _count_text(grow, "protect", n, n_sized)
            out["hero_line"] = trend_hold.hero_clause(grow.get("trend_hold"), lead=True)
            return out
        if n == 0:
            out["count_text"] = _count_text(grow, "no_setups", n, n_sized)
            return out
        if _footer_crashed(grow, called):
            out.update(state="unknown", n_sized=None, n_picks_sized=None,
                       unsized_reason=None,
                       picks_banner=_banner("unknown", pn, 0, None))
            out["count_text"] = _count_text(grow, "unknown", n, None)
            return out
        state = ("buying" if n_sized == n else
                 "buying_unsized" if n_sized == 0 else "buying_partial")
        out["state"] = state
        out["count_text"] = _count_text(grow, state, n, n_sized)
        out["picks_banner"] = _banner(state, pn, pn_sized, _reason_text(pwhys))
        out["show_per_idea_caption"] = pn_sized > 0
        if tone == "bull":
            out["header"] = _header(grow, n, n_sized, out["unsized_reason"])
        return out
    except Exception:
        return _blank("unknown", called)


# ── the card one-liner ───────────────────────────────────────────────────────

def _base_one_liner(item) -> str:
    """The reconciled one-liner the card already shows (the legacy ``verdict_one_liner``
    when the reconciliation engine didn't run); "" when there is none."""
    if not isinstance(item, dict):
        return ""
    xref = item.get("xref")
    xref = xref if isinstance(xref, dict) else {}
    rec = xref.get("verdict_reconciled")
    rec = rec if isinstance(rec, dict) else {}
    one = rec.get("one_liner") or xref.get("verdict_one_liner", "")
    return one if isinstance(one, str) else ""


def _has_order(item) -> bool:
    """A Grow Today pick the card can state as an order: sized (``_is_sized``) AND
    ``pick_order.order_line(sizing, mode=MORNING)`` is not None (the card prints that line).
    A pick with shares but no usable entry band, or a sizing price outside the band, has no
    order line, so the card must not say "Cleared to act" (PickZoneGuardEmailOnly C3)."""
    if not _is_sized(item):
        return False
    return pick_order.order_line(item.get("sizing"), mode=pick_order.MORNING) is not None


def _day_called(day) -> bool:
    return isinstance(day, dict) and day.get("called") is True


def pick_kind(item, day, kind="pick") -> str:
    """The call a Grow Today card states: ``KIND_BUY`` / ``KIND_NOT_TODAY`` /
    ``KIND_NO_DECISION`` (the three kinds of ``watchlist_card_call``, whose ``decide`` is the
    one decision a card states).  A ``"pick"`` is a buy only when the card states an order
    (``_has_order``) AND ``decide`` says buy; any other pick takes ``decide``'s kind, except
    that a pick ``decide`` calls a buy with no order line is NO_DECISION.  An ``"add"`` is a
    buy when it is sized (``_is_sized``; an add's sizing can lack its entry band, so no order
    line is needed), else ``decide``'s kind (never a buy).  A non-dict item and any error are
    NO_DECISION, never a buy.  Never raises."""
    try:
        if not isinstance(item, dict):
            return KIND_NO_DECISION
        k = watchlist_card_call.decide(item, called=_day_called(day))["kind"]
        if kind == "add" and _is_sized(item):
            return KIND_BUY
        if k == KIND_BUY:
            return KIND_BUY if kind != "add" and _has_order(item) else KIND_NO_DECISION
        return k if k in (KIND_NOT_TODAY, KIND_NO_DECISION) else KIND_NO_DECISION
    except Exception:
        return KIND_NO_DECISION


def card_one_liner(item, day) -> str:
    """The one-liner a 🆕 New Positions card prints.  A pick whose ``pick_kind`` is a buy (it
    states an order line), and an empty one-liner, is the reconciled text unchanged.  Any
    other pick: a one-liner ending in ``GO_TAIL`` has "Cleared to act within position-sizing
    rules." become "Cleared every check, but not sized today: {reason}." (the reason from
    ``budget_view.unsized_reason``; a sizing dict with no flag reads "…not sized today."); a
    one-liner without it (a "verify" verdict) gets " Not sized today: {reason}." appended
    (" Not sized today." with no flag).  Render-time only: the reconciler's output and the
    stored Brief are unchanged.  Never raises."""
    base = _base_one_liner(item)
    try:
        if not base or pick_kind(item, day) == KIND_BUY:
            return base
        why = budget_view.unsized_reason(item.get("sizing"), _day_called(day))
        generic = why == _GENERIC_WHY
        if GO_TAIL in base:
            tail = f"{_CARD_TAIL}." if generic else f"{_CARD_TAIL}: {why}."
            return base.replace(GO_TAIL, tail)
        return f"{base} Not sized today." if generic else f"{base} Not sized today: {why}."
    except Exception:
        return base


def card_line_is_unsized(item, day) -> bool:
    """True exactly when ``card_one_liner`` rewrote the card's line (an unsized pick's
    "Cleared to act" became "not sized today"): the card colours that line amber instead of
    the verdict colour.  Never raises (False on any error)."""
    try:
        return card_one_liner(item, day) != _base_one_liner(item)
    except Exception:
        return False


# ── the greyed held cards (round (b) C3) ─────────────────────────────────────

_CARD_KINDS = ("pick", "add")


def _finite(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _plain(v) -> "str | None":
    return v if isinstance(v, str) and v else None


def _held_one_liner(item, sentence) -> "str | None":
    """The pick's reconciled one-liner with ``GO_TAIL`` swapped for the hold sentence; a
    one-liner without ``GO_TAIL`` (a "verify" verdict) gets the sentence appended; an empty
    one gets the sentence alone."""
    base = _base_one_liner(item)
    if sentence is None:
        return base or None
    if not base:
        return sentence
    if GO_TAIL in base:
        return base.replace(GO_TAIL, sentence)
    return f"{base} {sentence}"


def _pick_score_line(item) -> "str | None":
    parts = []
    score = item.get("score")
    if not (item.get("is_mover") or item.get("asset_type") == "etf" or score is None):
        parts.append(f"Momentum {score:.0f}/100")
    comp = item.get("composite_score")
    if comp is not None:
        part = f"Composite {score_text.composite_score_text(comp)}/100"
        if item.get("composite_label"):
            part += f" ({item['composite_label']})"
        parts.append(part)
    return " · ".join(parts) or None


def _add_score_line(item) -> "str | None":
    parts = []
    if _plain(item.get("signal")):
        parts.append(item["signal"])
    comp = item.get("score")
    if comp is None:
        comp = item.get("composite_score")       # a legacy trend_held record
    if comp is not None:
        parts.append(f"Composite {score_text.composite_score_text(comp)}/100")
    if _finite(item.get("pnl_pct")):
        parts.append(f"P&L {item['pnl_pct']:+.1f}%")
    return " · ".join(parts) or None


def held_card_view(item, kind, trend_state) -> dict:
    """What a greyed held card prints, raw (callers escape at the HTML sink): ``ticker``,
    ``chip``, ``score_line``, ``sector``, ``verdict_label``, ``conviction_text`` (both
    always None: a held card carries no verdict or conviction badge, the hold chip is the
    call), ``mover_pct``, ``one_liner``, ``thesis``, ``rr_text``, ``group_line`` (the group
    cap's "Also held when the trend lifts: ..." line from
    ``group_cap_surfaces.annotate_trend_held``, None when the card has none).

    ``kind`` is ``"pick"`` (the pick card's score line, mover badge
    and its one-liner with the "Cleared to act" tail swapped for the hold sentence) or
    ``"add"`` (signal, composite and P&L; the hold sentence).  Takes a trend-held card dict
    (``trend_hold.apply_to_grow``'s ``trend_held_*_cards``) or a legacy identity record
    (missing fields read as None).  Sizing is never read.  JSON-safe; never mutates the
    item; never raises: on any error the card keeps its ticker, chip and hold sentence and
    every other field is None."""
    chip = trend_hold.held_chip(trend_state)
    sentence = trend_hold.card_hold_sentence(trend_state)
    try:
        if not isinstance(item, dict) or kind not in _CARD_KINDS:
            raise ValueError("not a card")
        is_pick = kind == "pick"
        note = grow_rr_note.card_note(item.get("entry_rr"))
        mover = item.get("day_change")
        return {
            "ticker": None if item.get("ticker") is None else str(item.get("ticker")),
            "chip": chip,
            "score_line": _pick_score_line(item) if is_pick else _add_score_line(item),
            "sector": _plain(item.get("sector")),
            "verdict_label": None,        # a held card states no verdict: the hold chip is the call
            "conviction_text": None,      # (HeldCardGoPill; the keys stay so the card renders)
            "mover_pct": (float(mover) if is_pick and item.get("is_mover") and _finite(mover)
                          else None),
            "one_liner": _held_one_liner(item, sentence) if is_pick else sentence,
            "thesis": _plain(item.get("thesis")),
            "rr_text": note["text"] if isinstance(note, dict)
                       and isinstance(note.get("text"), str) else None,
            "group_line": _plain(item.get("group_also_held")),
        }
    except Exception:
        try:
            tk = item.get("ticker") if isinstance(item, dict) else None
            tk = None if tk is None else str(tk)
        except Exception:
            tk = None
        return {"ticker": tk, "chip": chip, "score_line": None, "sector": None,
                "verdict_label": None, "conviction_text": None, "mover_pct": None,
                "one_liner": sentence, "thesis": None, "rr_text": None, "group_line": None}


def display_grow_for_disclosures(grow):
    """A render-only copy of ``grow`` for the overflow / flat-day disclosure blocks: on a
    trend-hold day ``trend_hold.apply_to_grow`` parks those names in ``trend_held_other``
    (tagged ``held_from``), and this restores them to ``overflow_picks`` / ``flat_day_held``
    (copies without the ``held_from`` tag) so they render under their own headers.  A
    non-dict comes back as given; ``grow`` and its items are never mutated."""
    if not isinstance(grow, dict):
        return grow
    out = dict(grow)
    other = grow.get("trend_held_other")
    if isinstance(other, list) and other:
        for key in ("overflow_picks", "flat_day_held"):
            out[key] = [{k: v for k, v in i.items() if k != "held_from"}
                        for i in other if isinstance(i, dict) and i.get("held_from") == key]
    return out


# ── the Analysis scorecard "—" ───────────────────────────────────────────────

def scorecard_no_size_text(status, called, called_by=None, exhausted_by=None) -> str:
    """The Shares cell of a not-held Analysis scorecard row that has no size: "—", plus
    the reason when ``budget_view``'s per-ticker ``status`` says the budget is why (used up,
    net capital at or below zero, held by the leverage limit (``called_by`` "leverage", or
    ``exhausted_by`` "leverage_room" / "leverage_floor": the room under the limit buys no
    size; LeverageLimits B; these read "not buying today: ..."), cut by the remainder floor (``exhausted_by`` "remainder_floor", when not
    called; BuyWindowSplit 1a), marked "Not buying today" by the owner (``exhausted_by``
    "released"; BuyWindowSplit 1b), held by a post-trade sector / group room (``exhausted_by``
    "group_room" / "group_floor" / "sector_room" / "sector_floor"; ClusterWeightUncapped C5a; these read
    "not buying today: ..."), or couldn't be checked).  Any other status is a bare "—"."""
    if status == daily_budget.BUDGET_EXHAUSTED:
        if called and called_by == leverage_limits.CALLED_BY:
            return f"— (not buying today: {hold_reasons.leverage_unsized_why()})"
        if exhausted_by == daily_budget.EXHAUSTED_BY_LEVERAGE:
            return f"— (not buying today: {hold_reasons.leverage_unsized_why('room')})"
        if exhausted_by == daily_budget.EXHAUSTED_BY_LEVERAGE_FLOOR:
            return f"— (not buying today: {hold_reasons.leverage_unsized_why('floor')})"
        if exhausted_by in daily_budget.ROOM_EXHAUSTED_BY:
            # ClusterWeightUncapped C5a: the sector / group room left no size (never in a called state).
            floored = exhausted_by in (daily_budget.EXHAUSTED_BY_GROUP_FLOOR,
                                       daily_budget.EXHAUSTED_BY_SECTOR_FLOOR)
            return ("— (not buying today: " + hold_reasons.room_unsized_why(
                daily_budget.room_kind_of(exhausted_by), "floor" if floored else "room") + ")")
        if exhausted_by == daily_budget.EXHAUSTED_BY_RELEASED:
            # BuyWindowSplit 1b: the owner marked it "Not buying today" (never in a called state).
            why = hold_reasons.released_unsized_why()
        elif not called and exhausted_by == daily_budget.EXHAUSTED_BY_FLOOR:
            why = hold_reasons.floor_unsized_why()
        else:
            why = daily_budget.CALLED_REASON if called else "budget used"
        return f"— (no size today: {why})"
    if status == daily_budget.BUDGET_UNKNOWN:
        return "— (no size today: budget couldn't be checked)"
    return "—"

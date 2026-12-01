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

Sized = the risk footer's rule, never a second definition: a finite ``sizing.shares`` above
zero (``budget_view._num``, the footer's own reader).  A test pins ``n_sized`` equal to
``budget_view.risk_footer(...)["n_sized"]``.  The footer's crash path (it reports no setups
while the list has some) is ``unknown`` here, never "ready".

Pure: no clock, no streamlit, no db, no network.  Never raises, never mutates its input,
and every value it returns is JSON-safe.  Plain text only (the callers escape it at the
HTML sink).  Round (b) C3 adds ``held_card_view`` / ``display_grow_for_disclosures`` /
``hero_line`` here.
"""
from __future__ import annotations

from stock_analyzer import budget_view, daily_budget, grow_rr_note
from stock_analyzer import journal_read, macro_read, tone_freshness, trend_hold
from stock_analyzer.signal_reconciliation import GO_TAIL

# The surfaces that state "does this pick have a size today?", for decision-consistency
# Phase 1's registry (docs/plans/decision-consistency.md).  held_cards / hero_line arrive
# with round (b) C3.
SURFACES = (
    "grow_header", "picks_banner", "pick_card_one_liner", "held_cards",
    "todays_actions_count", "hero_line", "analysis_scorecard_shares",
)

_CLEARED = "Cleared all 5 portfolio checks — vetted for entry."
_CLEARED_NONE = "Cleared all 5 portfolio checks, but none has a size today"
_RR_CLAUSE = " Entry R:R isn't one of these checks yet; see each card."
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

def _hold_kind(hold) -> "str | None":
    check = hold.get("check")
    if not isinstance(check, str):
        return None
    if check == tone_freshness.CHECK_NOT_TODAY:
        phase = hold.get("phase")
        return phase if phase in _TIME_PHASES else None
    return _KIND_BY_CHECK.get(check)


def _text(v) -> "str | None":
    return v if isinstance(v, str) and v else None


# ── statements ───────────────────────────────────────────────────────────────

def _rr_clause(grow) -> str:
    for k in ("new_picks", "add_positions"):
        if any(isinstance(it, dict) and grow_rr_note.card_note(it.get("entry_rr")) is not None
               for it in _items(grow, k)):
            return _RR_CLAUSE
    return ""


def _header(grow, n, n_sized, reason) -> str:
    rr = _rr_clause(grow)
    if n_sized == 0:
        return f"{_CLEARED_NONE} ({reason})." + rr if reason else f"{_CLEARED_NONE}." + rr
    if n_sized == n:
        return _CLEARED + rr
    return f"{_CLEARED}{rr} {n - n_sized} of {n} not sized today."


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
        return f"{n} Grow Today ({suffix})"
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
    (a pick has a size).  ``called``: the budget cache's "called" state (it changes the reason
    wording)."""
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
            return out
        if tone == "bear" or grow.get("tone") == "bear":
            out.update(state="protect",
                       also_trend=isinstance(grow.get("trend_hold"), dict))
            out["count_text"] = _count_text(grow, "protect", n, n_sized)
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


def card_one_liner(item, day) -> str:
    """The one-liner a 🆕 New Positions card prints.  A sized pick, and any one-liner that
    doesn't end in ``GO_TAIL`` (a "verify" verdict), is the reconciled text unchanged;
    an UNSIZED pick's "Cleared to act within position-sizing rules." becomes "Cleared every
    check, but not sized today: {reason}." (the reason from ``budget_view.unsized_reason``;
    a sizing dict with no flag reads "…not sized today.").  Render-time only: the
    reconciler's output and the stored Brief are unchanged.  Never raises."""
    base = _base_one_liner(item)
    try:
        if not base or GO_TAIL not in base or _is_sized(item):
            return base
        called = isinstance(day, dict) and day.get("called") is True
        why = budget_view.unsized_reason(item.get("sizing"), called)
        tail = (f"{_CARD_TAIL}." if why == _GENERIC_WHY else f"{_CARD_TAIL}: {why}.")
        return base.replace(GO_TAIL, tail)
    except Exception:
        return base


# ── the Analysis scorecard "—" ───────────────────────────────────────────────

def scorecard_no_size_text(status, called) -> str:
    """The Shares cell of a not-held Analysis scorecard row that has no size: "—", plus
    the reason when ``budget_view``'s per-ticker ``status`` says the budget is why (used up,
    net capital at or below zero, or couldn't be checked).  Any other status is a bare "—"."""
    if status == daily_budget.BUDGET_EXHAUSTED:
        why = daily_budget.CALLED_REASON if called else "budget used"
        return f"— (no size today: {why})"
    if status == daily_budget.BUDGET_UNKNOWN:
        return "— (no size today: budget couldn't be checked)"
    return "—"

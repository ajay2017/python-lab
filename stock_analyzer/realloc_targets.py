"""Gate module: which Grow Today names the 🏠 Act Today weak-large trim card may name as a
reallocation target (ReallocateUnsized + GrowRrUndisclosed option (c), owner 2026-11-30;
docs/plans/2026-11-30-fix-specs.md §3).

A name is a target only if Grow Today SIZED it today (post-budget `sizing["shares"]` a
finite int/float, not bool, > 0) AND its bundle-basis entry R:R (`entry_rr`, the G-32
shadow field) has `state == "ok"` and a finite numeric `rr >= RR_ENTRY_MIN` (unrounded
compare; no_upside and unknown are skipped: when in doubt name nothing). Pointer only:
Grow Today's picks / sizes / the g32_shadow population are unchanged. Pure, never raises,
never mutates its input; no `$`, `**`, `<`, `>` in any text.
"""
from __future__ import annotations

import math

from stock_analyzer import budget_view, entry_rr
from stock_analyzer.constants import COMPOSITE_BUY, RR_ENTRY_MIN
from stock_analyzer.rr_readout import fmt_ratio_vs
from stock_analyzer.score_text import composite_score_text


def _num(v):
    """A finite int/float (not bool), else None."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return v if math.isfinite(v) else None


def _is_sized(sz) -> bool:
    if not isinstance(sz, dict):
        return False
    shares = _num(sz.get("shares"))
    return shares is not None and shares > 0


def _rr_skip_why(m) -> "str | None":
    """None when the entry R:R clears the bar (`entry_rr.clears`, the one G-32
    predicate, once `rr` is a finite number); else the reason it doesn't."""
    if isinstance(m, dict):
        state = m.get("state")
        if state == "ok":
            rr = _num(m.get("rr"))
            if rr is not None:
                if entry_rr.clears({"state": "ok", "rr": rr}, RR_ENTRY_MIN):
                    return None
                return (f"entry R:R {fmt_ratio_vs(rr, RR_ENTRY_MIN)}:1, below the "
                        f"{RR_ENTRY_MIN:g}:1 entry bar")
        elif state == "no_upside":
            return "no upside to its base target at today's price"
    return "entry R:R couldn't be measured"


def targets(grow, skip_ticker, *, budget_cache=None, limit=3) -> "dict | None":
    """Reallocation targets for the weak-large trim card, from the POST-BUDGET
    Grow Today dict. Candidates: `new_picks` (score `composite_score`), then, while
    fewer than `limit` targets are found, `add_positions` (score `score`). Returns
    {"names": ["T (composite N)", ...], "skipped": [{"ticker", "kind": "size"|"rr", "why"}],
    "text"} or
    None when there is no candidate at all (or on any error). Never raises."""
    try:
        if not isinstance(grow, dict):
            return None
        called = isinstance(budget_cache, dict) and budget_cache.get("state") == "called"
        skip = str(skip_ticker or "").strip().upper()
        seen: set = set()
        found: list = []      # (ticker, score)
        skipped: list = []

        def _consider(lst, score_key, capped):
            for it in (lst if isinstance(lst, list) else []):
                if capped and len(found) >= limit:
                    return
                if not isinstance(it, dict):
                    continue
                t = str(it.get("ticker") or "").strip().upper()
                score = _num(it.get(score_key))
                if not t or t == skip or t in seen or score is None:
                    continue
                seen.add(t)
                if not _is_sized(it.get("sizing")):
                    skipped.append({"ticker": t, "kind": "size", "why": budget_view.unsized_reason(
                        it.get("sizing"), called)})
                    continue
                why = _rr_skip_why(it.get("entry_rr"))
                if why is not None:
                    skipped.append({"ticker": t, "kind": "rr", "why": why})
                    continue
                found.append((t, score))

        _consider(grow.get("new_picks"), "composite_score", False)
        _consider(grow.get("add_positions"), "score", True)

        if not found and not skipped:
            return None
        found.sort(key=lambda x: -x[1])
        names = [f"{t} (composite {composite_score_text(s, COMPOSITE_BUY)})"
                 for t, s in found[:limit]]
        # One clause per reason, names grouped, in first-seen order (a busy day stays short).
        groups: dict = {}
        for s in skipped:
            groups.setdefault(s["why"], []).append(s["ticker"])
        skipped_txt = "; ".join(f"{', '.join(ts)} — {why}" for why, ts in groups.items())
        if names:
            text = "Reallocate to: " + ", ".join(names) + "."
            if skipped:
                text += " Not listed: " + skipped_txt + "."
        else:
            # A name skipped on R:R had a size, so today's budget may still have room and a
            # 📋 Watchlist name could qualify (a pointer, not a call: the Watchlist says
            # itself when it can't size; the old fallback named it too).
            tail = (" Hold the cash, or see 📋 Watchlist."
                    if any(s["kind"] == "rr" for s in skipped) else " Hold the cash.")
            text = "No reallocation target today: " + skipped_txt + "." + tail
        return {"names": names, "skipped": skipped, "text": text}
    except Exception:
        return None

"""Gate module: which Grow Today names the 🏠 Act Today weak-large trim card may name as a
reallocation target (ReallocateUnsized + GrowRrUndisclosed option (c), owner 2026-11-30;
docs/plans/2026-11-30-fix-specs.md §3).

A name is a target only if Grow Today SIZED it today (post-budget `sizing["shares"]` a
finite int/float, not bool, > 0) AND its bundle-basis entry R:R (`entry_rr`, the G-32
shadow field) has `state == "ok"` and a finite numeric `rr >= RR_ENTRY_MIN` (unrounded
compare; no_upside and unknown are skipped: when in doubt name nothing). Pointer only:
Grow Today's picks / sizes / the g32_shadow population are unchanged. Pure, never raises,
never mutates its input; no `$`, `**`, `<`, `>` in any text.

C3b-7 (BuyWindowSplit Part 2, 2026-12-26): a sized ENTER_NOW card of Home's Watchlist lane
(`grow["watchlist_lane"]["cards"]`, postpass-budgeted `sizing`, `rr` = the same `entry_rr.measure`
number) is a candidate too, capped like the adds and named "T (composite N, 📋 Watchlist)"; the
"Hold the cash, or see 📋 Watchlist." either/or is retired (the lane is read directly). A dict
`grow` with no candidate at all returns a no-target dict (never None); None stays for a non-dict
`grow` or an error.
"""
from __future__ import annotations

import math

from stock_analyzer import budget_view, entry_rr, watchlist_lane_view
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
    fewer than `limit` targets are found, `add_positions` (score `score`), then the
    Watchlist lane's ENTER_NOW cards (score `score`, R:R `rr`). Returns
    {"names": ["T (composite N)", ...], "skipped": [{"ticker", "kind": "size"|"rr", "why"}],
    "text"}; with no candidate at all a dict `grow` gets the no-target dict (empty names).
    None only for a non-dict `grow` or on any error. Never raises."""
    try:
        if not isinstance(grow, dict):
            return None
        called = isinstance(budget_cache, dict) and budget_cache.get("state") == "called"
        skip = str(skip_ticker or "").strip().upper()
        seen: set = set()
        found: list = []      # (ticker, score, lane)
        skipped: list = []

        def _grow_rr(it):
            return it.get("entry_rr")

        def _lane_rr(it):
            # A lane card's `rr` is the same `entry_rr.measure` number Grow's `entry_rr` carries.
            return ({"state": "ok", "rr": it.get("rr")} if _num(it.get("rr")) is not None
                    else {"state": "unknown"})

        def _consider(lst, score_key, capped, rr_of=_grow_rr, lane=False, action=None):
            for it in (lst if isinstance(lst, list) else []):
                if capped and len(found) >= limit:
                    return
                if not isinstance(it, dict):
                    continue
                if action is not None and it.get("action") != action:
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
                why = _rr_skip_why(rr_of(it))
                if why is not None:
                    skipped.append({"ticker": t, "kind": "rr", "why": why})
                    continue
                found.append((t, score, lane))

        _consider(grow.get("new_picks"), "composite_score", False)
        _consider(grow.get("add_positions"), "score", True)
        # C3b-7: the Home Watchlist lane's sized ENTER_NOW cards are candidates too, capped like adds.
        # Only the cards the 📋 From your Watchlist block itself shows (`shown_buys`, the one lane
        # reader), so a card the block hides is never named.
        _wl = grow.get("watchlist_lane")
        _shown = watchlist_lane_view.shown_buys(grow)
        _wl_raw = _wl.get("cards") if isinstance(_wl, dict) else None
        _wl_cards = [c for c in (_wl_raw if isinstance(_wl_raw, list) else [])
                     if isinstance(c, dict) and str(c.get("ticker") or "").strip().upper() in _shown]
        _consider(_wl_cards, "score", True, rr_of=_lane_rr, lane=True, action="ENTER_NOW")

        if not found and not skipped:
            return {"names": [], "skipped": [], "text": (
                "No reallocation target today: 🏠 Grow Today and its 📋 Watchlist lane have no "
                "sized buy. Hold the cash.")}
        found.sort(key=lambda x: -x[1])
        names = [f"{t} (composite {composite_score_text(s, COMPOSITE_BUY)}"
                 f"{', 📋 Watchlist' if lane else ''})"
                 for t, s, lane in found[:limit]]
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
            # C3b-7: the Watchlist lane's sized cards are read directly above, so the old
            # "or see 📋 Watchlist" either/or is retired: the decision is hold the cash.
            text = "No reallocation target today: " + skipped_txt + ". Hold the cash."
        return {"names": names, "skipped": skipped, "text": text}
    except Exception:
        return None

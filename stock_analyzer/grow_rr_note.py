"""Gate module: the per-card entry R:R disclosure on Grow Today (GrowRrUndisclosed option (b),
owner 2026-11-30). A `_GATE_FILES` member (Opus review 2026-11-30): it decides against
RR_ENTRY_MIN what a buy card tells the user, and `tone_freshness.grow_header_view` (a gate
module) reads it for the header line.

Display only: the per-card entry R:R disclosure on 🏠 Grow Today until G-32 is enforced.
Nothing routes, sizes or records on it. Pure, never raises, never mutates its input.
Plain text only (no dollar sign, bold markers or angle brackets), so the callers render
it with st.warning / st.caption and no HTML.

Every Grow Today item carries ``entry_rr`` (``{rr, state ok|no_upside|unknown, why, ...}``,
attached by ``g32_shadow.shadow_measure``). While G-32 (Grow Today R:R at least the entry
bar) is still in shadow, a card says when that bundle-basis R:R is below the bar, has no
upside, or couldn't be measured.
"""
from __future__ import annotations

import math

from stock_analyzer import entry_rr as _entry_rr
from stock_analyzer.constants import RR_ENTRY_MIN
from stock_analyzer.rr_readout import fmt_ratio_vs

_BAR = f"{RR_ENTRY_MIN:g}:1"

TAIL = (f"Grow Today doesn't enforce the {_BAR} entry bar yet "
        f"(its R:R rule is still being measured).")

_WHY = {
    "missing_input": "a price, target or stop was missing",
    "stop_not_below_entry": "the stop isn't below today's price",
    "no_bundle": "no price data for it",
}
_WHY_DEFAULT = "an input was missing"


def _unmeasured(reason: str) -> dict:
    return {"kind": "caption", "text": f"Entry R:R couldn't be measured ({reason}). {TAIL}"}


def card_note(entry_rr) -> dict | None:
    """``{"kind": "warning" | "caption", "text": str}`` for a Grow Today card, or None
    when the entry R:R is measured and meets the bar. Never raises."""
    try:
        if not isinstance(entry_rr, dict):
            return _unmeasured("it wasn't measured for this card")
        state = entry_rr.get("state")
        rr = entry_rr.get("rr")
        if (state == "ok" and isinstance(rr, (int, float)) and not isinstance(rr, bool)
                and math.isfinite(rr)):
            # The one G-32 predicate (entry_rr.clears), once rr is a finite number.
            if _entry_rr.clears({"state": "ok", "rr": rr}, RR_ENTRY_MIN):
                return None
            return {"kind": "warning",
                    "text": (f"⚠️ Entry R:R {fmt_ratio_vs(rr, RR_ENTRY_MIN)}:1 is below the "
                             f"{_BAR} bar 📋 Watchlist and 📈 Analysis apply. {TAIL}")}
        if state == "no_upside":
            return {"kind": "warning",
                    "text": (f"⚠️ Entry R:R: no upside to the base target at today's price, "
                             f"so it fails the {_BAR} bar 📋 Watchlist and 📈 Analysis "
                             f"apply. {TAIL}")}
        why = entry_rr.get("why") if state == "unknown" else None
        return _unmeasured(_WHY.get(why, _WHY_DEFAULT))
    except Exception:
        return _unmeasured("it wasn't measured for this card")

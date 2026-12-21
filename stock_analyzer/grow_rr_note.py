"""Gate module: the per-card entry R:R statement on Grow Today (GrowRrUndisclosed option (b),
owner 2026-11-30; GrowRrNoteDisclaimer, batch 1e C1, owner Q7 2026-12-20). A `_GATE_FILES`
member (Opus review 2026-11-30): it decides what a buy card tells the user about its entry
R:R, and `entry_day_view` (a gate module) reads it for the header line.

States the measured R:R as a number, nothing more: a card's entry R:R below the bar, with no
upside, or one that couldn't be measured. Grow Today's own lane decides its names (it sizes
them; G-32, the Grow Today R:R rule, is the future rule and is still in shadow); there is no
disclaimer, comparison or advice in the line. Nothing routes, sizes or records on it. Pure,
never raises, never mutates its input. Plain text only (no dollar sign, bold markers or
angle brackets), so the callers render it with st.caption and no HTML.

Every Grow Today item carries ``entry_rr`` (``{rr, state ok|no_upside|unknown, why, ...}``,
attached by ``g32_shadow.shadow_measure``). A card whose bundle-basis R:R is below the bar,
has no upside, or couldn't be measured says so; one that meets the bar says nothing.
"""
from __future__ import annotations

import math

from stock_analyzer import entry_rr as _entry_rr
from stock_analyzer.constants import RR_ENTRY_MIN
from stock_analyzer.rr_readout import fmt_ratio_vs

_WHY = {
    "missing_input": "a price, target or stop was missing",
    "stop_not_below_entry": "the stop isn't below today's price",
    "no_bundle": "no price data for it",
}
_WHY_DEFAULT = "an input was missing"


def _unmeasured(reason: str) -> dict:
    return {"kind": "caption", "text": f"Entry R:R couldn't be measured ({reason})."}


def card_note(entry_rr) -> dict | None:
    """``{"kind": "caption", "text": str}`` for a Grow Today card, or None when the entry
    R:R is measured and meets the bar. Never raises."""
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
            return {"kind": "caption",
                    "text": f"Entry R:R {fmt_ratio_vs(rr, RR_ENTRY_MIN)}:1."}
        if state == "no_upside":
            return {"kind": "caption",
                    "text": "Entry R:R: no upside to the base target at today's price."}
        why = entry_rr.get("why") if state == "unknown" else None
        return _unmeasured(_WHY.get(why, _WHY_DEFAULT))
    except Exception:
        return _unmeasured("it wasn't measured for this card")

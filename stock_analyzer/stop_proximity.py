"""The "at risk" stop-proximity band, decided in ONE place (pure).

R7 C1 (docs/plans/r7-failed-reads.md, AtRiskBriefSilent). A held name whose close sits
within `POSITION_AT_RISK_GAP_PCT` of its stop (and above it) is "at risk". Four sites used
to decide that on their own and disagreed at exactly the boundary: Signals
(`portfolio.get_alerts`) and the sector card's near-stop fact used `<`, the Brief's
approaching-stop loop used a bare `<= 3.0`, `position_lifecycle` used `<=`. The constant's
own comment says "gap-to-stop <= this", so the band is inclusive everywhere.

`awareness_item` is the Brief's Review item for an at-risk name whose stop-tightening
card is suppressed (the stop already sits at or above the recommended level, or the raise
would be below the minimum step): without it the Brief said nothing at all about a name
the Signals page flags red. It is an Awareness WATCH (`decision_bucket.classify_bucket`
puts a review WATCH in "aware"; `_fmt_action` renders it "no action today"), so it never
creates a trade call and never changes a size.

Pure: no Streamlit, no I/O, no clock. No threshold of its own: the band edge and the
minimum step are `constants.py` values.
"""
from __future__ import annotations

import math
from numbers import Real

from stock_analyzer.constants import (
    APPROACHING_STOP_GAP_PCT,
    POSITION_AT_RISK_GAP_PCT,
    STOP_RAISE_MIN_STEP_PCT,
)
from stock_analyzer.stop_breach_text import stop_noun

# Why the stop-tightening card is not shown (the two skips in the Brief's approaching-stop loop).
REASON_MEETS = "meets"          # the stop already sits at or above the tightened level
REASON_MIN_STEP = "min_step"    # the raise would be below the minimum step

TRIGGER_TEXT = "A close below the stop = full exit at the next open."


def in_at_risk_band(gap) -> bool:
    """True only for a finite number with 0 < gap <= POSITION_AT_RISK_GAP_PCT.

    `gap` is the gap to stop in percent of price. At or below 0 is a breach (owned by the
    stop-breach card, never "near"); None, NaN, an infinity, a bool or anything that isn't a
    number is "unknown", never near."""
    if isinstance(gap, bool) or not isinstance(gap, Real):
        return False
    g = float(gap)
    if not math.isfinite(g):
        return False
    return 0 < g <= POSITION_AT_RISK_GAP_PCT


def checklist_stop_band(gap) -> str:
    """The Signals Decision Checklist's stop line band, decided here (pure).

    Returns exactly one of "unknown" (None, NaN, an infinity, a bool or a non-number),
    "breached" (gap <= 0), "at_risk" (`in_at_risk_band`, so the same edge as the Signals
    alert and the Brief), "approaching" (above the at-risk edge, up to and including
    APPROACHING_STOP_GAP_PCT, like the Brief's approaching-stop loop) or "clear" (above that)."""
    if isinstance(gap, bool) or not isinstance(gap, Real):
        return "unknown"
    g = float(gap)
    if not math.isfinite(g):
        return "unknown"
    if g <= 0:
        return "breached"
    if in_at_risk_band(g):
        return "at_risk"
    if g <= APPROACHING_STOP_GAP_PCT:
        return "approaching"
    return "clear"


def _why(reason: str) -> str:
    if reason == REASON_MIN_STEP:
        return (
            f"The tightened level is less than {STOP_RAISE_MIN_STEP_PCT:g}% of the price above "
            "the current stop, too small a raise to act on, so there is nothing to change on "
            "the stop today."
        )
    return (
        "The stop already sits at or above the tightened level, so there is nothing to "
        "change on the stop today."
    )


# The item's `watch_kind`: marks this WATCH as decided from the name's own stop (A6
# `stale_withhold`, which reads every other WATCH as book-level after a trade).
WATCH_KIND = "stop_proximity"


def awareness_item(ticker, gap, stop, stop_type, weight, pnl_pct, *, reason,
                   lifecycle: str = "") -> dict:
    """The Brief Review item for an at-risk name with no stop-tightening card.

    `reason` is REASON_MEETS ("the stop already meets the tightened level") or REASON_MIN_STEP
    (the raise is under the minimum step); anything else words as REASON_MEETS. Plain text:
    one `$` (the stop) in the headline, none in why / trigger, and no markdown markers, since
    these fields render inside raw HTML."""
    return {
        "priority": "low",
        "icon":     "📍",
        "ticker":   ticker,
        "headline": f"within {gap:.1f}% of its {stop_noun(stop_type)} ${stop:.2f}",
        "action":   {"type": "WATCH"},
        "watch_kind": WATCH_KIND,
        "why":      _why(reason),
        "trigger":  TRIGGER_TEXT,
        "weight":   weight,
        "lifecycle": lifecycle,
        "pnl_pct":  pnl_pct,
    }

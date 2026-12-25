"""Decision + wording for the Diversification Advisor's sector card (bug SecTrig;
RiskAdvisorElevatedVsRoom, owner 2026-12-25).

The card appears above `SECTOR_REDUCE_TRIGGER` (decided in
`portfolio.diversification_recommendations`). It sizes no trim and says the app's decision
about the sector: a sector at or above `SECTOR_TRIM_TRIGGER` is 🏠 Act Today's trim (the
card points there); at or above `SECTOR_CEILING` up to it, new buys are held and nothing is
trimmed; under the cap there is no trim. It must never contradict the detector the Brief
uses: the Risk Advisor's `sector_concentration` rec (top sector only, on the basis
`gate_denom` sets, equity today (G-19: `_acct_f` = 1.0)), which always carries its band
(`sector_band`). `card_state` reads the band from that rec; a second sector, one the rec
doesn't name, is banded from its own RAW share (`current_pct_raw`, R4 C5).

This module DECIDES the band (so it is a `_GATE_FILES` member) and words it.
Pure. Plain text safe for markdown: no `$` pair (dollar signs are escaped) and
no `**` (the title is rendered inside an HTML span).
"""
from __future__ import annotations

import math

from stock_analyzer import concentration_band
from stock_analyzer.constants import (
    SECTOR_CEILING, SECTOR_ELEVATED, SECTOR_REDUCE_TRIGGER, SECTOR_TRIM_TRIGGER,
    UNCLASSIFIED_SECTOR,
)

_UNCHECKED = {"band": "unchecked", "show_size": False, "pointer": None}


def _finite(x) -> bool:
    try:
        return x is not None and math.isfinite(float(x))
    except (TypeError, ValueError):
        return False


def title(rec: dict) -> str:
    """e.g. "Healthcare 23.5% of your holdings": the sector's raw share, floored to one
    decimal (`concentration_band.pct_text`); the 1-dp `current_pct` when the raw share isn't
    finite (a legacy rec)."""
    raw = rec.get("current_pct_raw")
    if _finite(raw):
        txt = concentration_band.pct_text(raw)
    else:
        txt = f"{float(rec['current_pct']):.1f}"
    return f"{rec['sector']} {txt}% of your holdings"


def size_label() -> str:
    return f"Trim to get under {SECTOR_REDUCE_TRIGGER:.0f}%"


def size_value(rec: dict, *, escape: bool = False) -> str:
    """The trim that brings the sector back under the trigger, "≈$540".
    `escape=True` for markdown prose (Streamlit renders a `$…$` pair as LaTeX);
    the st.metric value uses the plain form. No caller since RiskAdvisorElevatedVsRoom."""
    d = rec.get("reduce_dollars")
    if not _finite(d):
        return "n/a"
    sign = "\\$" if escape else "$"
    return f"≈{sign}{float(d):,.0f}"


def card_state(rec: dict, risk_recs) -> dict:
    """Which band the sector card is in, from the Risk Advisor's own rec.

    `risk_recs` is the published `_risk_advisor_recs_cache` read with
    `util.get_or_offline` (None = couldn't check). Returns
    {"band": "trim"|"at_cap"|"second_at_cap"|"under_cap"|"other"|"unchecked",
     "show_size": False, "pointer": short text for the right-hand slot or None}.
    `show_size` is False in every band: the card sizes nothing. The pointer is
    "See 🏠 Today's Brief" for `trim` only.

    In order: the UNCLASSIFIED_SECTOR ("Other") bucket is outside every real-sector cap
    check -> "other" (never banded from its weight); `risk_recs` None -> "unchecked"; a
    sector rec that names no sector -> "unchecked" (can't be matched); the rec that names
    this card's sector: HIGH -> "trim", (OK, under_cap) -> "under_cap", (MEDIUM, at_cap) ->
    "at_cap", anything else -> "unchecked"; a rec that names a DIFFERENT sector and none
    names this card's -> a second sector, banded from its own raw share
    (`current_pct_raw`): at or above the cap "second_at_cap", else "under_cap", an
    unreadable share "unchecked" (a failed read is never an all-clear); no sector rec at
    all -> "unchecked".
    """
    if rec.get("sector") == UNCLASSIFIED_SECTOR:
        return {"band": "other", "show_size": False, "pointer": None}
    if risk_recs is None:
        return dict(_UNCHECKED)
    other_sector_seen = False
    for r in risk_recs:
        if not isinstance(r, dict) or r.get("type") != "sector_concentration":
            continue
        rs = r.get("sector")
        if rs is None:
            # A concentration rec that doesn't name its sector can't be matched;
            # say so rather than assume it is about another sector.
            return dict(_UNCHECKED)
        if rs != rec.get("sector"):
            other_sector_seen = True
            continue
        pri, sb = r.get("priority"), r.get("sector_band")
        if pri == "HIGH":
            return {"band": "trim", "show_size": False,
                    "pointer": "See 🏠 Today's Brief"}
        if pri == "OK" and sb == concentration_band.UNDER:
            return {"band": "under_cap", "show_size": False, "pointer": None}
        if pri == "MEDIUM" and sb == concentration_band.AT_CAP:
            return {"band": "at_cap", "show_size": False, "pointer": None}
        return dict(_UNCHECKED)
    if other_sector_seen:
        raw = rec.get("current_pct_raw")
        if not _finite(raw):
            return dict(_UNCHECKED)
        if concentration_band.sector_band(raw) in (concentration_band.AT_CAP,
                                                   concentration_band.TRIM):
            return {"band": "second_at_cap", "show_size": False, "pointer": None}
        return {"band": "under_cap", "show_size": False, "pointer": None}
    return dict(_UNCHECKED)


def body(rec: dict, state: dict) -> str:
    """The card's explanation for the band `card_state` returned. Every body states the
    decision (a trim, or "No trim"); none sizes a trim."""
    band = state.get("band")
    c, t, e = SECTOR_CEILING, SECTOR_TRIM_TRIGGER, SECTOR_ELEVATED
    if band == "trim":
        return ("Today's Brief has an Act Today item for this sector, which "
                "takes precedence over this card.")
    if band == "at_cap":
        return (f"No trim: this sector is at or above your {c:.0f}% sector cap, so new "
                f"buys in it are held. 🏠 Act Today trims your largest sector back to "
                f"{e:.0f}% of what stays invested only at {t:.0f}%.")
    if band == "second_at_cap":
        return (f"No trim: this sector is at or above your {c:.0f}% sector cap, so new "
                "buys in it are held. 🏠 Act Today sizes a sector trim only for your "
                "largest sector.")
    if band == "under_cap":
        return (f"No trim: this sector is under your {c:.0f}% sector cap. Any size 🏠 "
                "Grow Today, 📋 Watchlist, 📈 Analysis, 🏠 Research or a buy email gives a stock keeps its sector at or under "
                f"{c:.0f}% at the price it was sized at.")
    if band == "other":
        return (f"No trim: {UNCLASSIFIED_SECTOR} holds the names the app couldn't place in "
                f"a sector, so it is outside the {c:.0f}% sector cap. Set their sectors in "
                "the app to bring them under it.")
    return ("No sector decision on this card: the app's sector check couldn't be read "
            "this session.")

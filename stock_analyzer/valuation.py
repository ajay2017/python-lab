"""
Valuation pillar scoring.

Covers Forward P/E (sector-relative), FCF Yield, analyst PT upside, and analyst
consensus rating.  These metrics were previously folded into fundamentals.py; the
split gives valuation its own explicit weight in the 4-pillar composite.

Pure computation — no I/O.  Graceful degradation: absent metrics contribute 0 to
numerator AND denominator, so the score reflects only the data that is present.
"""
from __future__ import annotations
import math
import numbers
from stock_analyzer.constants import (
    VALUATION_PT_UPSIDE_STRONG, VALUATION_PT_UPSIDE_GOOD,
    VALUATION_PT_UPSIDE_MODEST, VALUATION_PT_UPSIDE_NEUTRAL,
    VALUATION_PT_UPSIDE_NEAR, VALUATION_CONSENSUS_PTS,
)
from stock_analyzer.fundamentals import _SECTOR_NORMS, _FUND_BANDS


def valuation_breakdown(
    financials: dict,
    analyst_data: dict,
    current_price: float | None,
    sector: str = "",
) -> list[dict]:
    """Per-leg valuation points, in the order the legs are evaluated.

    One dict per leg that computed (Forward P/E, FCF Yield, PT Upside, Analyst
    Consensus): ``leg`` (the signals key), ``text``, ``points``, ``max`` (that
    leg's share of the denominator), ``scored`` and ``objective`` (True only
    for Forward P/E and FCF Yield). A leg with missing data is absent. The
    "PT Upside" not-scored text is a display-only entry (``scored`` False,
    ``max`` 0). ``valuation_score`` is derived from this list.
    """
    legs: list[dict] = []

    norms = _SECTOR_NORMS.get(sector, _SECTOR_NORMS["_default"])

    # ── Forward P/E (sector-relative, 25 pts) ──────────────────────────────────
    pe = financials.get("forward_pe")
    if pe is not None and pe > 0:
        pe_cheap  = norms["pe_cheap"]
        pe_fair   = norms["pe_fair_hi"]
        pe_exp    = norms["pe_exp"]
        if pe < pe_cheap:
            pts, label = 25, f"Cheap vs {sector or 'peers'} (P/E {pe:.1f})"
        elif pe <= pe_fair:
            pts, label = 19, f"Fair value for {sector or 'sector'} (P/E {pe:.1f})"
        elif pe <= pe_exp:
            pts, label = 10, f"Moderately expensive for {sector or 'sector'} (P/E {pe:.1f})"
        else:
            pts, label = 2,  f"Expensive vs {sector or 'peers'} (P/E {pe:.1f})"
        legs.append({"leg": "Forward P/E", "text": label, "points": pts, "max": 25,
                     "scored": True, "objective": True})

    # ── FCF Yield (value signal, 20 pts) ─────────────────────────────────────
    # fcf_yield is stored as a percentage (e.g. 5.0 = 5%); use _FUND_BANDS for
    # consistent thresholds with the rest of the scoring stack.
    fcf = financials.get("fcf_yield")
    if fcf is not None:
        if fcf >= _FUND_BANDS["fcf_excel"]:
            pts, label = 20, f"Excellent — cheap per $1 FCF ({fcf:.1f}%)"
        elif fcf >= _FUND_BANDS["fcf_good"]:
            pts, label = 15, f"Good FCF yield ({fcf:.1f}%)"
        elif fcf >= _FUND_BANDS["fcf_modest"]:
            pts, label = 8,  f"Modest FCF yield ({fcf:.1f}%)"
        elif fcf >= 0:
            pts, label = 3,  f"Low FCF yield ({fcf:.1f}%)"
        else:
            pts, label = 0,  f"Negative FCF yield ({fcf:.1f}%)"
        legs.append({"leg": "FCF Yield", "text": label, "points": pts, "max": 20,
                     "scored": True, "objective": True})

    # ── PT Upside to consensus avg target (25 pts) ───────────────────────────
    # Analyst-derived, NOT objective — does not count toward val_available.
    # The target is chosen once, upstream (valuation_target.choose_pt_target:
    # provider first, saved research as fallback). There is deliberately NO
    # fallback to financials["analyst_target"] here -- it would let a provider
    # target the chooser rejected (too few analysts, implausible) back in.
    avg_pt = analyst_data.get("avg_pt")
    _pt_ok = (not isinstance(avg_pt, bool) and isinstance(avg_pt, numbers.Real)
              and math.isfinite(float(avg_pt)) and float(avg_pt) > 0)
    if _pt_ok and current_price and current_price > 0:
        upside_pct = (avg_pt - current_price) / current_price * 100
        if upside_pct >= VALUATION_PT_UPSIDE_STRONG:
            pts, label = 25, f"Strong upside to consensus target (+{upside_pct:.0f}%)"
        elif upside_pct >= VALUATION_PT_UPSIDE_GOOD:
            pts, label = 20, f"Good upside to consensus (+{upside_pct:.0f}%)"
        elif upside_pct >= VALUATION_PT_UPSIDE_MODEST:
            pts, label = 12, f"Modest upside to consensus (+{upside_pct:.0f}%)"
        elif upside_pct >= VALUATION_PT_UPSIDE_NEUTRAL:
            pts, label = 6,  f"Near consensus target (+{upside_pct:.0f}%)"
        elif upside_pct >= VALUATION_PT_UPSIDE_NEAR:
            pts, label = 2,  f"Slightly above consensus target ({upside_pct:.0f}%)"
        else:
            pts, label = 0,  f"Above analyst target — overvalued on consensus ({upside_pct:.0f}%)"
        _pt_tag = analyst_data.get("pt_tag")
        legs.append({"leg": "PT Upside",
                     "text": f"{label} ({_pt_tag})" if _pt_tag else label,
                     "points": pts, "max": 25, "scored": True, "objective": False})
    else:
        # Not scored: say why instead of the leg silently vanishing. Display only --
        # 0 points and NOTHING added to the denominator, so the score is identical.
        _why = analyst_data.get("pt_not_scored")
        if isinstance(_why, str) and _why.strip():
            legs.append({"leg": "PT Upside", "text": _why, "points": 0, "max": 0,
                         "scored": False, "objective": False})

    # ── Analyst consensus rating ──────────────────────────────────────────────
    # Analyst-derived, NOT objective — does not count toward val_available.
    # The leg's max is max(VALUATION_CONSENSUS_PTS.values()) — the dict's
    # OWN best achievable award — not a hardcoded literal. This is a load-bearing
    # invariant every other leg already has (each leg's max equals its own best
    # possible pts): fixed 2026-09-13 alongside the Phase B weight
    # compression (analyst-weight-audit), because scaling the dict's values without
    # also scaling this denominator would have silently turned "Strong Buy" into a
    # partial-credit outcome — the single best rating filling only a fraction of its
    # own leg, dragging down every other pillar component for the best-rated names.
    label_raw = analyst_data.get("consensus_label")
    if label_raw and analyst_data.get("has_coverage"):
        pts = VALUATION_CONSENSUS_PTS.get(label_raw, 0)
        _cons_tag = analyst_data.get("consensus_tag")
        _cons_sig = f"{label_raw} (analyst consensus)"
        legs.append({"leg": "Analyst Consensus",
                     "text": f"{_cons_sig} ({_cons_tag})" if _cons_tag else _cons_sig,
                     "points": pts, "max": max(VALUATION_CONSENSUS_PTS.values()),
                     "scored": True, "objective": False})

    return legs


def valuation_score(
    financials: dict,
    analyst_data: dict,
    current_price: float | None,
    sector: str = "",
) -> tuple[float, dict, bool]:
    """
    Returns (score 0-100, signals dict, val_available). Pure computation — no I/O.

    analyst_data keys: avg_pt (float|None), consensus_label (str|None), has_coverage (bool),
    optional pt_tag / consensus_tag (short source labels appended to the signal text).
    Graceful degradation: absent metrics contribute 0 to numerator AND denominator.

    val_available requires at least one OBJECTIVE metric (Forward P/E or FCF Yield) to
    have contributed — analyst opinion alone (PT Upside, Analyst Consensus) is no longer
    sufficient (analyst-weight-audit, Phase B option (c), 2026-09-13). Previously
    `val_available = max_points > 0`, so a ticker with ONLY a saved consensus_rating and no
    objective data at all would renormalise to 100% analyst opinion (`score =
    points/max_points`) and still report `val_available=True` — the pillar leaning hardest
    on its least-measured input at exactly the moment it has no objective data, with
    nothing downstream able to tell. `val_available=False` here defers to the SAME
    fabricated-neutral-50 / withhold contract this docstring already documented for the
    "no data at all" case (mirrors business_quality_score's own gate, and the G-15
    precedent of withholding a verdict rather than fabricating one from incomplete data).
    `signals` may still be populated for any analyst-only leg that DID compute — those are
    display facts about what was captured, independent of whether the overall pillar is
    trustworthy enough to score.
    """
    breakdown = valuation_breakdown(financials, analyst_data, current_price, sector)
    signals: dict[str, str] = {e["leg"]: e["text"] for e in breakdown}
    points = sum(e["points"] for e in breakdown)
    max_points = sum(e["max"] for e in breakdown)
    # Forward P/E + FCF Yield ONLY — gates val_available
    objective_max_points = sum(e["max"] for e in breakdown if e["objective"])

    val_available = objective_max_points > 0
    score = round((points / max_points) * 100, 1) if val_available else 50.0
    return score, signals, val_available

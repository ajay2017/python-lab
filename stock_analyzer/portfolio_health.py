"""
Portfolio Construction Health Score — pure computation, no I/O, no Streamlit.

Five sub-scores (0–100 each) → weighted average → grade A–F.

Sub-scores:
  concentration   – single-name + sector weight vs hard caps
  sector_balance  – Shannon entropy of sector weights
  diversification – pre-computed avg-correlation-based diversity score
  factor_exposure – portfolio beta / fragility severity + high-beta share
  signal_integrity – % of book weight currently at or above the Buy composite threshold
"""
from __future__ import annotations

import math

import pandas as pd

from stock_analyzer import concentration_band, sector_no_trim
from stock_analyzer.corr_window import left_out_note
from stock_analyzer.portfolio import (
    CORR_SAMPLE_THIN, CORR_SAMPLE_TRUSTED, correlation_sample_state,
)

from stock_analyzer.constants import (
    COMPOSITE_BUY,
    COMPOSITE_HOLD,
    COMPOSITE_SELL,
    PORTFOLIO_BETA_CEILING,
    PORTFOLIO_BETA_ELEVATED,
    SECTOR_CEILING,
    SECTOR_ELEVATED,
    SINGLE_NAME_CEILING,
)

# ── Grade bands ───────────────────────────────────────────────────────────────

_GRADE_BANDS: list[tuple[float, str, str]] = [
    (80, "A", "Well-constructed"),
    (65, "B", "Solid foundation"),
    (50, "C", "Structural gaps"),
    (35, "D", "Structural concerns"),
    (0,  "F", "Weak construction"),
]

_GRADE_COLORS: dict[str, str] = {
    "A": ("#15803d", "#4ade80"),   # bg, border
    "B": ("#1d4ed8", "#60a5fa"),
    "C": "#b45309",                 # amber — single string when bg==border
    "D": ("#c2410c", "#fb923c"),
    "F": ("#b91c1c", "#f87171"),
    "?": ("#374151", "#9ca3af"),
}


def grade_colors(letter: str) -> tuple[str, str]:
    v = _GRADE_COLORS.get(letter, _GRADE_COLORS["?"])
    return (v, v) if isinstance(v, str) else v


def _grade(score: float) -> tuple[str, str]:
    for threshold, letter, label in _GRADE_BANDS:
        if score >= threshold:
            return letter, label
    return "F", "Weak construction"


def score_color(s: float | None) -> str:
    """CSS colour for a 0–100 sub-score."""
    if s is None:
        return "#6b7280"
    if s >= 80:
        return "#16a34a"
    if s >= 65:
        return "#2563eb"
    if s >= 50:
        return "#d97706"
    if s >= 35:
        return "#ea580c"
    return "#dc2626"


# ── Sub-score helpers ─────────────────────────────────────────────────────────

def _concentration_score(port_df: pd.DataFrame) -> dict:
    if port_df.empty:
        return {"score": None, "detail": {}}

    wt_col = "Gate Weight (%)" if "Gate Weight (%)" in port_df.columns else "Weight (%)"

    max_name_wt = float(port_df[wt_col].max())
    sector_wts = (
        port_df.groupby("Sector")[wt_col].sum()
        if "Sector" in port_df.columns
        else pd.Series(dtype=float)
    )
    max_sector_wt = float(sector_wts.max()) if not sector_wts.empty else 0.0
    worst_sector = sector_wts.idxmax() if not sector_wts.empty else None
    worst_name = (
        port_df.loc[port_df[wt_col].idxmax(), "Ticker"]
        if not port_df.empty and "Ticker" in port_df.columns
        else None
    )

    # Three-zone scoring so the score stays at 100 in the comfortable range and
    # only degrades within the elevated→ceiling band — mirrors the app's own
    # SECTOR_ELEVATED policy tier.  For single-name, 2/3 of the ceiling (10%)
    # is the "comfortable" boundary (no analogous named constant exists).
    _name_elevated = SINGLE_NAME_CEILING * (2.0 / 3.0)   # 10.0 %
    if max_name_wt <= _name_elevated:
        name_score = 100.0
    elif max_name_wt >= SINGLE_NAME_CEILING:
        name_score = 0.0
    else:
        name_score = 100.0 * (1.0 - (max_name_wt - _name_elevated)
                              / (SINGLE_NAME_CEILING - _name_elevated))

    if max_sector_wt <= SECTOR_ELEVATED:
        sector_score = 100.0
    elif max_sector_wt >= SECTOR_CEILING:
        sector_score = 0.0
    else:
        sector_score = 100.0 * (1.0 - (max_sector_wt - SECTOR_ELEVATED)
                                / (SECTOR_CEILING - SECTOR_ELEVATED))

    score = round(min(name_score, sector_score), 1)

    # RiskAdvisorElevatedVsRoom: the decision text (`sector_no_trim.health_line`) reads the
    # RAW share of the top REAL sector (the unclassified bucket is outside the cap), the same
    # number the advisor and G-16 read. The score above keeps its rounded input (an L row).
    _raw = concentration_band.raw_sector_pcts(port_df)
    _raw_name, _raw_pct = (max(_raw.items(), key=lambda x: x[1]) if _raw else (None, None))
    # HealthUnreadableAllOther: {} = checked, no holding has a real sector (all unclassified);
    # None = couldn't be read. Both leave `sector_raw_pct` None, so the flag keeps them apart.
    _no_real = isinstance(_raw, dict) and not _raw

    return {
        "score": score,
        "detail": {
            "sector_raw_pct": _raw_pct,
            "sector_raw_name": _raw_name,
            "sector_raw_text": concentration_band.pct_text(_raw_pct),
            "sector_no_real": _no_real,
            "max_name_wt": round(max_name_wt, 1),
            "worst_name": worst_name,
            "max_sector_wt": round(max_sector_wt, 1),
            "worst_sector": worst_sector,
            "name_ceiling": SINGLE_NAME_CEILING,
            "sector_ceiling": SECTOR_CEILING,
            "sector_elevated": SECTOR_ELEVATED,
        },
    }


def _sector_balance_score(port_df: pd.DataFrame) -> dict:
    if port_df.empty or "Sector" not in port_df.columns:
        return {"score": None, "detail": {}}

    wt_col = "Weight (%)" if "Weight (%)" in port_df.columns else "Gate Weight (%)"
    sector_wts = port_df.groupby("Sector")[wt_col].sum()
    n_sectors = int(len(sector_wts))

    if n_sectors <= 1:
        return {
            "score": 10.0,
            "detail": {"n_sectors": n_sectors, "normalized_entropy": 0.0},
        }

    props = sector_wts / sector_wts.sum()
    entropy = -sum(p * math.log2(p) for p in props if p > 0)
    max_entropy = math.log2(n_sectors)
    normalized = entropy / max_entropy if max_entropy > 0 else 0.0
    raw = normalized * 100

    # Cap score for portfolios with very few sectors regardless of balance
    caps = {2: 55}
    score = round(min(raw, caps.get(n_sectors, raw)), 1)

    return {
        "score": score,
        "detail": {
            "n_sectors": n_sectors,
            "normalized_entropy": round(normalized, 3),
            "sector_weights": sector_wts.round(1).to_dict(),
        },
    }


def _diversification_score_sub(
    div_score_val: float | None,
    avg_corr: float | None,
    corr_coverage=None,
    corr_unchecked=None,
) -> dict:
    if avg_corr is None and div_score_val is None:
        return {"score": None, "detail": {}}
    # 2026-10-11 audit A-M2: an all-NaN / too-thin matrix reaches here as
    # avg_corr = 0.0 (diversification_score's `else 0.0` fallback), which
    # the rescale below turns into a PERFECT 100 -- the best sub-score the
    # metric can emit, fed into the A-F grade, from zero real observations.
    # Owner decision 2026-10-12: WITHHOLD the sub-score (the grade then
    # averages the dimensions that were measured, and says so) unless the
    # sample is trusted. Coverage not passed reads as UNKNOWN, never as
    # fine. Same classifier every other correlation surface uses.
    _sample = correlation_sample_state(corr_coverage)
    if _sample != CORR_SAMPLE_TRUSTED:
        _n_obs = corr_coverage.get("n_obs") if isinstance(corr_coverage, dict) else None
        return {
            "score": None,
            "detail": {
                "withheld_reason": (
                    f"correlation sample too thin ({_n_obs} shared days)"
                    if _sample == CORR_SAMPLE_THIN else
                    "correlation sample size unknown"
                ),
            },
        }
    # The pre-computed div_score uses (1 − corr) / 2 × 100, calibrated for the
    # full −1 to +1 correlation range. Equity pairwise correlations rarely go
    # negative, so that formula compresses all realistic values into 0–50.
    # Rescale to (1 − corr) × 100 so the score reflects the 0–1 equity range:
    # avg_corr 0.0 → 100 (perfectly uncorrelated), 0.5 → 50, 1.0 → 0.
    if avg_corr is not None:
        score = round(max(0.0, min(100.0, (1.0 - float(avg_corr)) * 100.0)), 1)
    else:
        score = round(float(div_score_val), 1)
    detail = {
        "avg_corr": round(avg_corr, 3) if avg_corr is not None else None,
        # Screens disclose (F-293): holdings missing from the matrix are
        # named, not withheld. None = couldn't check, [] = all present.
        "corr_unchecked": (
            list(corr_unchecked) if isinstance(corr_unchecked, (list, tuple)) else None
        ),
    }
    # CorrYoung C2: the score is the REST of the book's; name the young holding
    # left out of it (a key only when something was left out).
    _lo_note = left_out_note(corr_coverage)
    if _lo_note is not None:
        detail["left_out_note"] = _lo_note
    return {"score": score, "detail": detail}


def _factor_exposure_score(
    fragility: dict | None,
    hb_share: float | None,
    port_beta: float | None,
) -> dict:
    # fragility is the score's actual driver (severity below); port_beta is
    # display-only in `detail` and never feeds `base`/`hb_penalty`, so its
    # absence alone must not fabricate a score. Surface-proprioception F-260
    # finding #7: the old `fragility is None and port_beta is None` bail-out
    # let a None fragility with a present port_beta fall through to
    # `severity = None`, which `.get(severity, 65)` silently turned into a
    # neutral 65 -- a real number `compute_health_score`'s n_available then
    # counted as "available", suppressing the "some dimensions unavailable"
    # banner precisely when this dimension was the one that couldn't be
    # measured. isinstance guard (not just `is None`) matches this module's
    # sibling classifiers' defensiveness.
    if not isinstance(fragility, dict):
        return {"score": None, "detail": {}}

    severity = fragility.get("severity")
    base = {"calm": 85, "caution": 55, "fragile": 20}.get(severity, 65)

    hb_penalty = 0
    if hb_share is not None:
        if hb_share >= 60:
            hb_penalty = 25
        elif hb_share >= 40:
            hb_penalty = 12

    score = round(max(0.0, min(100.0, float(base - hb_penalty))), 1)

    return {
        "score": score,
        "detail": {
            "severity": severity,
            "port_beta": round(float(port_beta), 2) if port_beta is not None else None,
            "hb_share": round(float(hb_share), 1) if hb_share is not None else None,
            "beta_elevated": PORTFOLIO_BETA_ELEVATED,
            "beta_ceiling": PORTFOLIO_BETA_CEILING,
        },
    }


def _buy_mask(port_df: pd.DataFrame):
    """The ONE `Score >= COMPOSITE_BUY` comparison: a boolean Series (NaN compares False).
    `_signal_integrity_score` weighs the book with it and `below_buy_lists` names the names
    from it, so the score and the decision line can never read a different side of the line."""
    return port_df["Score"] >= COMPOSITE_BUY


def below_buy_lists(port_df) -> tuple[list[str], list[str]] | None:
    """(below, unscored): the tickers scored under `COMPOSITE_BUY`, lowest score first (ties by
    ticker), and the tickers with no score (NaN / missing), each upper-cased and de-duplicated.
    None when the frame can't be read (no frame, no `Ticker` / `Score` column, or an error), which
    a caller must word as "couldn't be read", never as "none below". Never raises."""
    try:
        if port_df is None or port_df.empty:
            return None
        if "Score" not in port_df.columns or "Ticker" not in port_df.columns:
            return None
        buy = _buy_mask(port_df)
        scored = port_df["Score"].notna()
        below_rows = port_df[scored & ~buy]
        unscored_rows = port_df[~scored]
        pairs = sorted(
            ((float(sc), str(t).strip().upper())
             for t, sc in zip(below_rows["Ticker"].tolist(), below_rows["Score"].tolist())
             if t is not None and str(t).strip()),
            key=lambda x: (x[0], x[1]),
        )
        below: list[str] = []
        for _, t in pairs:
            if t not in below:
                below.append(t)
        unscored: list[str] = []
        for t in sorted(str(x).strip().upper() for x in unscored_rows["Ticker"].tolist()
                        if x is not None and str(x).strip()):
            if t not in unscored and t not in below:
                unscored.append(t)
        return below, unscored
    except Exception:
        return None


def _signal_integrity_score(port_df: pd.DataFrame) -> dict:
    if port_df.empty or "Score" not in port_df.columns:
        return {"score": None, "detail": {}}

    wt_col = "Weight (%)" if "Weight (%)" in port_df.columns else "Gate Weight (%)"
    total_wt = float(port_df[wt_col].sum())
    if total_wt <= 0:
        return {"score": None, "detail": {}}

    buy_wt = float(port_df.loc[_buy_mask(port_df), wt_col].sum())
    pct_buy = buy_wt / total_wt * 100

    valid = port_df.dropna(subset=["Score"])
    weighted_avg = (
        float((valid["Score"] * valid[wt_col]).sum() / valid[wt_col].sum())
        if not valid.empty
        else None
    )
    n_below_hold = int((port_df["Score"] < COMPOSITE_HOLD).sum())
    _lists = below_buy_lists(port_df)

    return {
        "score": round(pct_buy, 1),
        "detail": {
            "pct_buy_weight": round(pct_buy, 1),
            "weighted_avg_composite": round(weighted_avg, 1) if weighted_avg is not None else None,
            "n_below_hold": n_below_hold,
            "buy_threshold": COMPOSITE_BUY,
            "hold_floor": COMPOSITE_HOLD,
            # HealthOtherDimensionCopy: the names under the Buy line / with no score (None = the
            # lists couldn't be read); the 🏆 Health decision line names them.
            "below_buy": _lists[0] if _lists is not None else None,
            "unscored": _lists[1] if _lists is not None else None,
        },
    }


# ── Improvement lines ─────────────────────────────────────────────────────────
# Every improvement line is the app's DECISION on that dimension, worded in `health_decisions`
# (HealthOtherDimensionCopy, owner 2026-12-25). There is no advice copy here: a dimension with no
# decision line reads `health_decisions.offline_line`.

_DIMENSION_LABELS: dict[str, str] = {
    "concentration":   "Concentration",
    "sector_balance":  "Sector Balance",
    "diversification": "Diversification",
    "factor_exposure": "Beta / Fragility",
    "signal_integrity": "Signal Integrity",
}

_DIMENSION_ICONS: dict[str, str] = {
    "concentration":   "⚖️",
    "sector_balance":  "🗂️",
    "diversification": "🔗",
    "factor_exposure": "📡",
    "signal_integrity": "🎯",
}


def _build_specific(key: str, detail: dict) -> str | None:
    """One named, specific callout line for the improvement card (HTML-safe)."""
    if not detail:
        return None
    if key == "concentration":
        max_name   = detail.get("max_name_wt", 0)
        cap_name   = detail.get("name_ceiling", SINGLE_NAME_CEILING)
        cap_sector = detail.get("sector_ceiling", SECTOR_CEILING)
        # Prefer the raw top real sector and its floored text (RiskAdvisorElevatedVsRoom);
        # a frame with no readable market value keeps the rounded figures.
        _raw_pct = detail.get("sector_raw_pct")
        if _raw_pct is not None and detail.get("sector_raw_name"):
            max_sector = float(_raw_pct)
            worst_sector = detail["sector_raw_name"]
            sector_txt = detail.get("sector_raw_text") or concentration_band.pct_text(_raw_pct)
        else:
            max_sector = detail.get("max_sector_wt", 0)
            worst_sector = detail.get("worst_sector")
            sector_txt = f"{max_sector}"
        name_ratio   = max_name   / cap_name   if cap_name   else 0
        sector_ratio = max_sector / cap_sector if cap_sector else 0
        parts = []
        added_name = added_sector = False
        if name_ratio >= sector_ratio and detail.get("worst_name"):
            parts.append(
                f"<strong>{detail['worst_name']}</strong> at {max_name}% "
                f"(single-name cap: {cap_name}%)"
            )
            added_name = True
        if sector_ratio >= name_ratio and worst_sector:
            parts.append(
                f"<strong>{worst_sector}</strong> sector at {sector_txt}% "
                f"(sector cap: {cap_sector}%)"
            )
            added_sector = True
        # Show both when both are meaningfully elevated (ratio > 0.6). Tracks
        # which one was already added via added_name/added_sector rather than
        # sniffing for the literal substring "worst_name"/"worst_sector" in
        # the rendered text -- that text never contains those key names (it
        # contains the actual ticker/sector value), so the old check was
        # always true and this branch always re-added the name, never the
        # sector, whenever the name fired first above.
        if name_ratio > 0.6 and sector_ratio > 0.6 and len(parts) == 1:
            if not added_name and detail.get("worst_name"):
                parts.append(
                    f"<strong>{detail['worst_name']}</strong> at {max_name}%"
                )
            elif not added_sector and worst_sector:
                parts.append(
                    f"<strong>{worst_sector}</strong> sector at {sector_txt}%"
                )
        return " &nbsp;·&nbsp; ".join(parts) or None
    if key == "sector_balance":
        n = detail.get("n_sectors", "?")
        weights = detail.get("sector_weights") or {}
        if weights:
            top = sorted(weights.items(), key=lambda x: -x[1])[:1]
            top_str = ", ".join(f"<strong>{s}</strong> {w:.0f}%" for s, w in top)
            return f"{n} sectors — largest: {top_str}"
        return f"{n} sector(s) represented"
    if key == "diversification":
        ac = detail.get("avg_corr")
        return f"Average pairwise correlation: <strong>{ac:.2f}</strong>" if ac is not None else None
    if key == "factor_exposure":
        sev  = detail.get("severity", "unknown").capitalize()
        beta = detail.get("port_beta")
        hbs  = detail.get("hb_share")
        parts = [f"Fragility: <strong>{sev}</strong>"]
        if beta is not None:
            parts.append(f"portfolio β <strong>{beta:.2f}</strong>")
        if hbs is not None:
            parts.append(f"<strong>{hbs:.0f}%</strong> high-β share")
        return " &nbsp;·&nbsp; ".join(parts)
    if key == "signal_integrity":
        pct     = detail.get("pct_buy_weight")
        n_below = detail.get("n_below_hold", 0)
        buy_t   = detail.get("buy_threshold", COMPOSITE_BUY)
        hold_t  = detail.get("hold_floor", COMPOSITE_HOLD)
        parts = []
        if pct is not None:
            parts.append(f"<strong>{pct:.0f}%</strong> of book weight in Buy zone (≥{buy_t:g})")
        if n_below > 0:
            parts.append(f"<strong>{n_below}</strong> position(s) below Hold floor (&lt;{hold_t:g})")
        return " &nbsp;·&nbsp; ".join(parts) or None
    return None


def _line_of(decision_lines, key) -> dict | None:
    """`decision_lines[key]` as {"text", "refresh"} when it is a dict with a non-blank str text,
    else None (a missing / None / non-str line reads as the offline line)."""
    if not isinstance(decision_lines, dict):
        return None
    ln = decision_lines.get(key)
    if isinstance(ln, dict) and isinstance(ln.get("text"), str) and ln["text"].strip():
        return {"text": ln["text"], "refresh": ln.get("refresh") is True}
    return None


def _build_improvements(scored: list[tuple[str, float]], sub_scores: dict,
                        decision_lines=None) -> list[dict]:
    """The top two lowest-scoring dimensions, each with the app's decision line for it.

    `decision_lines` is `health_decisions.build(...)`'s result ({dimension: {"text", "refresh"}});
    a dimension with no usable line reads `health_decisions.offline_line(key)`. Concentration
    is the F-383 line (`sector_no_trim.health_line`) unless `decision_lines["concentration"]`
    withholds it (a changed / unread book). The line never depends on the score, only the order
    and the count do."""
    from stock_analyzer import health_decisions      # lazy: it imports this module
    actions = []
    for key, score in scored[:2]:
        given = _line_of(decision_lines, key)
        if key == "concentration" and given is None:
            # The app's decision, in any score band (RiskAdvisorElevatedVsRoom).
            _det = sub_scores[key].get("detail")
            line = {"text": sector_no_trim.health_line(_det if isinstance(_det, dict) else {}),
                    "refresh": False}
        elif given is not None:
            line = given
        else:
            line = health_decisions.offline_line(key)
        if line.get("text"):
            actions.append({
                "dimension": key,
                "label": _DIMENSION_LABELS.get(key, key),
                "score": score,
                "action": line["text"],
                "refresh": line.get("refresh") is True,
                "specific": _build_specific(key, sub_scores[key].get("detail") or {}),
            })
    return actions


# A–F scale definition (exported so app.py can render the scale bar)
GRADE_SCALE: list[tuple[str, str, str, str]] = [
    ("A", "80–100", "#15803d", "#4ade80"),
    ("B", "65–79",  "#1d4ed8", "#60a5fa"),
    ("C", "50–64",  "#b45309", "#fcd34d"),
    ("D", "35–49",  "#c2410c", "#fb923c"),
    ("F", "0–34",   "#b91c1c", "#f87171"),
]


# ── Public API ────────────────────────────────────────────────────────────────

def compute_health_score(
    port_df: pd.DataFrame,
    div_score_val: float | None,
    avg_corr: float | None,
    hb_share: float | None,
    fragility: dict | None,
    port_risk: dict | None,
    corr_coverage=None,
    corr_unchecked=None,
    decision_lines=None,
) -> dict:
    """
    Compute five sub-scores + overall portfolio construction grade.

    `corr_coverage` / `corr_unchecked` are the published `_corr_coverage_cache`
    / `_corr_unchecked_cache` describing the matrix behind `avg_corr`. The
    diversification sub-score is withheld unless that sample is trusted
    (audit A-M2) -- omitting `corr_coverage` therefore withholds it.

    `decision_lines` is `health_decisions.build(...)`'s {dimension: {"text", "refresh"}}: each
    improvement's action is the app's decision for that dimension (None reads every non-
    concentration dimension as "couldn't run"). It never changes a score or the grade.

    Returns:
        overall        float | None   — average of available sub-scores (0–100)
        grade          str            — "A" … "F" or "?"
        grade_label    str            — human verdict
        sub_scores     dict           — keyed by dimension name
        improvements   list[dict]     — the app's decision on the 1–2 lowest-scoring dimensions
                                         ({"dimension", "label", "score", "action", "refresh",
                                           "specific"})
        n_available    int            — how many sub-scores had data
    """
    port_beta = (port_risk or {}).get("beta")

    sub_scores = {
        "concentration":   _concentration_score(port_df),
        "sector_balance":  _sector_balance_score(port_df),
        "diversification": _diversification_score_sub(
            div_score_val, avg_corr, corr_coverage, corr_unchecked,
        ),
        "factor_exposure": _factor_exposure_score(fragility, hb_share, port_beta),
        "signal_integrity": _signal_integrity_score(port_df),
    }

    available = [(k, v["score"]) for k, v in sub_scores.items() if v["score"] is not None]
    overall = round(sum(s for _, s in available) / len(available), 1) if available else None
    grade, label = _grade(overall) if overall is not None else ("?", "Insufficient data")

    scored_asc = sorted(available, key=lambda x: x[1])
    improvements = _build_improvements(scored_asc, sub_scores, decision_lines)

    return {
        "overall": overall,
        "grade": grade,
        "grade_label": label,
        "sub_scores": sub_scores,
        "improvements": improvements,
        "n_available": len(available),
        "dimension_labels": _DIMENSION_LABELS,
        "dimension_icons":  _DIMENSION_ICONS,
    }


# ── Portfolio Dynamics ────────────────────────────────────────────────────────

def compute_portfolio_dynamics(
    port_df: pd.DataFrame,
    trades_df,  # pd.DataFrame | None  (columns: ticker, traded_at, action)
) -> dict:
    """
    Per-position tenure, return efficiency, and engine alignment.
    Pure computation — zero API calls, uses only session-state data.

    Returns:
        positions       list[dict]  — one entry per held position
        cohort_data     list[dict]  — Fresh / Growing / Established aggregates
        alignment       dict        — verdict → count
        align_weight    dict        — verdict → total weight %
        vitality_pct    int         — (BUY+HOLD) / total × 100
        n_positions     int
        has_tenure_data bool        — True if at least one first-buy date resolved
    """
    from stock_analyzer.market_time import today_et

    today = today_et()

    # Map ticker → days held for the oldest OPEN lot (FIFO-aware).
    # Using dates.min() across all historical BUYs was wrong: a re-entered
    # position (sold then re-bought) would inherit the prior position's buy
    # date, inflating tenure. _build_open_lots replays BUY/SELL/SPLIT in
    # order so closed lots are consumed and the clock resets on re-entry.
    from stock_analyzer.tax_advisor import _build_open_lots  # local — avoids circular dep
    open_lot_days: dict[str, int] = {}
    if trades_df is not None and not getattr(trades_df, "empty", True):
        try:
            held_tickers = port_df["Ticker"].astype(str).str.upper().unique()
            for t in held_tickers:
                lots = _build_open_lots(t, trades_df, today)
                if lots:
                    open_lot_days[t] = max(l["days_held"] for l in lots)
        except Exception:
            pass

    wt_col = "Weight (%)" if "Weight (%)" in port_df.columns else "Gate Weight (%)"

    positions: list[dict] = []
    for _, row in port_df.iterrows():
        ticker = str(row.get("Ticker", "")).upper()

        try:
            score = float(row.get("Score") or 0)
        except (TypeError, ValueError):
            score = 0.0

        try:
            weight = float(row.get(wt_col, 0) or 0)
        except (TypeError, ValueError):
            weight = 0.0

        sector = str(row.get("Sector", "Other") or "Other")
        signal = str(row.get("Signal", "") or "")

        try:
            pnl_pct_raw = row.get("P&L (%)")
            pnl_pct: float | None = float(pnl_pct_raw) if pnl_pct_raw is not None else None
        except (TypeError, ValueError):
            pnl_pct = None

        days = open_lot_days.get(ticker)
        months_held: float | None = round(days / 30.44, 2) if days is not None else None

        annualized_return: float | None = None
        if pnl_pct is not None and months_held is not None and months_held >= 0.5:
            annualized_return = round(pnl_pct * (12.0 / months_held), 1)

        # Cohort by holding duration
        if months_held is None:
            cohort = "Unknown"
        elif months_held < 1.0:
            cohort = "Fresh"          # < 30 days
        elif months_held <= 6.0:
            cohort = "Growing"        # 1–6 months
        else:
            cohort = "Established"    # > 6 months

        # Verdict tier from composite score (mirrors app threshold ladder)
        if score >= COMPOSITE_BUY:
            verdict = "BUY"
        elif score >= COMPOSITE_HOLD:
            verdict = "HOLD"
        elif score >= COMPOSITE_SELL:
            verdict = "WATCH"
        else:
            verdict = "EXIT"

        positions.append({
            "ticker":            ticker,
            "days_held":         days,         # exact open-lot days; None if no trade history
            "months_held":       months_held,
            "pnl_pct":           pnl_pct,
            "annualized_return": annualized_return,
            "weight":            weight,
            "composite":         score,
            "signal":            signal,
            "verdict":           verdict,
            "sector":            sector,
            "cohort":            cohort,
        })

    # Cohort aggregates (Fixed order: Fresh → Growing → Established → Unknown)
    cohort_order = ["Fresh", "Growing", "Established", "Unknown"]
    cohort_data: list[dict] = []
    for cohort_name in cohort_order:
        members = [p for p in positions if p["cohort"] == cohort_name]
        if not members:
            continue
        pnl_vals = [p["pnl_pct"] for p in members if p["pnl_pct"] is not None]
        cohort_data.append({
            "cohort":   cohort_name,
            "count":    len(members),
            "avg_pnl":  round(sum(pnl_vals) / len(pnl_vals), 1) if pnl_vals else None,
            "tickers":  [p["ticker"] for p in members],
        })

    # Engine alignment counts and weight share
    alignment:    dict[str, int]   = {"BUY": 0, "HOLD": 0, "WATCH": 0, "EXIT": 0}
    align_weight: dict[str, float] = {"BUY": 0.0, "HOLD": 0.0, "WATCH": 0.0, "EXIT": 0.0}
    for p in positions:
        alignment[p["verdict"]]    += 1
        align_weight[p["verdict"]] += p["weight"]

    total_count = len(positions)
    vitality_pct = (
        round((alignment["BUY"] + alignment["HOLD"]) / total_count * 100)
        if total_count > 0 else 0
    )

    return {
        "positions":       positions,
        "cohort_data":     cohort_data,
        "alignment":       alignment,
        "align_weight":    align_weight,
        "vitality_pct":    vitality_pct,
        "n_positions":     total_count,
        "has_tenure_data": bool(open_lot_days),
    }

"""ResearchReportPack C1b: the per-leg score breakdowns are a behaviour-preserving
refactor. technical_score / business_quality_score / valuation_score are derived
from technical_breakdown / business_quality_breakdown / valuation_breakdown and
must return exactly what the pre-refactor functions returned (score value AND
type, signals values AND key order, val_available).

The ``_legacy_*`` functions below are verbatim copies of the pre-refactor code
(HEAD 072135b7), frozen here as the identity oracle. A later reviewed change to a
scoring formula (a point award, band or label) must update or retire this oracle in
the same commit; never edit the live scoring code to match a stale copy.
"""
import itertools
import math
import numbers
import random
import zlib

import numpy as np
import pandas as pd
import pytest

from stock_analyzer.constants import (
    VALUATION_PT_UPSIDE_STRONG, VALUATION_PT_UPSIDE_GOOD,
    VALUATION_PT_UPSIDE_MODEST, VALUATION_PT_UPSIDE_NEUTRAL,
    VALUATION_PT_UPSIDE_NEAR, VALUATION_CONSENSUS_PTS,
)
from stock_analyzer.fundamentals import (
    _SECTOR_NORMS, _FUND_BANDS, CORE_BQ_KEYS, count_core_metrics,
    business_quality_score, business_quality_breakdown,
)
from stock_analyzer.technicals import technical_score, technical_breakdown
from stock_analyzer.valuation import valuation_score, valuation_breakdown

pytestmark = pytest.mark.fast

NAN = float("nan")


# ── frozen pre-refactor code (verbatim) ──────────────────────────────────────

def _legacy_technical_score(df: pd.DataFrame) -> tuple[float, dict]:
    """Returns score 0–100 and a dict of signal details. Higher = more bullish.

    The returned score is a PLACEHOLDER whenever
    ``technical_coverage(df, signals)["available"]`` is False: an empty df
    returns 50.0, and a short history computes from partial legs on indicator
    warm-up noise. It must never be read as a measurement without the bundle's
    ``t_available`` flag.
    """
    signals = {}
    points  = 0
    max_pts = 0

    # An empty df (df.iloc[-1] would IndexError) hits the same "nothing
    # computed" outcome the max_pts==0 branch below already returns for a
    # non-empty-but-all-NaN bar — same sentinel, just reached earlier.
    if df.empty:
        return 50.0, signals

    latest = df.iloc[-1]
    prev   = df.iloc[-2] if len(df) > 1 else latest

    # RSI
    rsi_val = latest.get("RSI")
    if pd.notna(rsi_val):
        max_pts += 20
        if rsi_val < 30:
            points += 18; signals["RSI"] = f"{rsi_val:.1f} — Oversold (bullish)"
        elif rsi_val < 45:
            points += 14; signals["RSI"] = f"{rsi_val:.1f} — Below midrange (mildly bullish)"
        elif rsi_val < 55:
            points += 10; signals["RSI"] = f"{rsi_val:.1f} — Neutral"
        elif rsi_val < 70:
            points +=  6; signals["RSI"] = f"{rsi_val:.1f} — Above midrange (mildly bearish)"
        else:
            points +=  2; signals["RSI"] = f"{rsi_val:.1f} — Overbought (bearish)"

    # MACD histogram
    hist     = latest.get("MACD_hist")
    prev_hist = prev.get("MACD_hist")
    if pd.notna(hist) and pd.notna(prev_hist):
        max_pts += 20
        if hist > 0 and hist > prev_hist:
            points += 20; signals["MACD"] = "Positive and rising (bullish)"
        elif hist > 0:
            points += 14; signals["MACD"] = "Positive but declining (neutral)"
        elif hist < 0 and hist > prev_hist:
            points +=  8; signals["MACD"] = "Negative but improving (cautious)"
        else:
            points +=  2; signals["MACD"] = "Negative and falling (bearish)"

    # Price vs moving averages
    sma20 = latest.get("SMA_20")
    sma50 = latest.get("SMA_50")
    close = latest["Close"]
    if pd.notna(sma20) and pd.notna(sma50):
        max_pts += 20
        if close > sma20 > sma50:
            points += 20; signals["MA Trend"] = "Price > SMA20 > SMA50 (strong uptrend)"
        elif close > sma20:
            points += 14; signals["MA Trend"] = "Price > SMA20 (short-term bullish)"
        elif close > sma50:
            points +=  8; signals["MA Trend"] = "Price > SMA50 only (weakening)"
        else:
            points +=  2; signals["MA Trend"] = "Price below both MAs (downtrend)"

    # Bollinger Band position
    bb_upper = latest.get("BB_upper")
    bb_lower = latest.get("BB_lower")
    if pd.notna(bb_upper) and pd.notna(bb_lower):
        band_range = bb_upper - bb_lower
        if band_range > 0:
            max_pts += 20
            pos = (close - bb_lower) / band_range
            if pos < 0.2:
                points += 18; signals["Bollinger"] = f"Near lower band ({pos:.0%}) — potential bounce"
            elif pos < 0.4:
                points += 14; signals["Bollinger"] = f"Lower half ({pos:.0%}) — mildly bullish"
            elif pos < 0.6:
                points += 10; signals["Bollinger"] = f"Mid band ({pos:.0%}) — neutral"
            elif pos < 0.8:
                points +=  6; signals["Bollinger"] = f"Upper half ({pos:.0%}) — mildly bearish"
            else:
                points +=  2; signals["Bollinger"] = f"Near upper band ({pos:.0%}) — potential reversal"

    # Volume trend
    if "Volume" in df.columns:
        vol_recent = df["Volume"].iloc[-5:].mean()
        vol_avg    = df["Volume"].iloc[-20:].mean()
        if vol_avg > 0:
            max_pts += 20
            ratio = vol_recent / vol_avg
            if ratio > 1.5:
                points += 20; signals["Volume"] = f"{ratio:.1f}x avg — strong interest"
            elif ratio > 1.1:
                points += 14; signals["Volume"] = f"{ratio:.1f}x avg — above average"
            elif ratio > 0.9:
                points += 10; signals["Volume"] = f"{ratio:.1f}x avg — normal"
            else:
                points +=  5; signals["Volume"] = f"{ratio:.1f}x avg — low interest"

    score = (points / max_pts * 100) if max_pts > 0 else 50
    return round(score, 1), signals


def _legacy_business_quality_score(financials: dict, sector: str = "") -> tuple[float, dict]:
    """
    Returns a Business Quality score 0–100 and a dict of signal details.
    Covers revenue growth, earnings growth, profit margins, and debt/equity.
    Forward P/E and FCF Yield have moved to the Valuation pillar (valuation.py).
    Metrics are benchmarked against sector norms so high-growth tech
    companies are not penalised for sector-appropriate multiples.
    """
    norms = _SECTOR_NORMS.get(sector, _SECTOR_NORMS["_default"])
    sector_label = sector if sector else "market"

    signals: dict = {}
    points = 0
    max_points = 0

    # ── Revenue growth (sector-relative) ─────────────────────────────────────
    rev_growth = financials.get("revenue_growth")
    if rev_growth is not None:
        max_points += 20
        pct = rev_growth * 100
        if pct > norms["rev_strong"]:
            points += 20
            signals["Revenue Growth"] = f"{pct:.1f}% — Strong for {sector_label}"
        elif pct > norms["rev_healthy"]:
            points += 15
            signals["Revenue Growth"] = f"{pct:.1f}% — Healthy"
        elif pct > 0:
            points += 8
            signals["Revenue Growth"] = f"{pct:.1f}% — Slow growth"
        else:
            points += 2
            signals["Revenue Growth"] = f"{pct:.1f}% — Declining revenue"

    # ── Earnings growth ───────────────────────────────────────────────────────
    earn_growth = financials.get("earnings_growth")
    if earn_growth is not None:
        max_points += 20
        pct = earn_growth * 100
        if pct > _FUND_BANDS["earn_accel"]:
            points += 20
            signals["Earnings Growth"] = f"{pct:.1f}% — Accelerating"
        elif pct > _FUND_BANDS["earn_solid"]:
            points += 15
            signals["Earnings Growth"] = f"{pct:.1f}% — Solid"
        elif pct > 0:
            points += 8
            signals["Earnings Growth"] = f"{pct:.1f}% — Modest"
        else:
            points += 2
            signals["Earnings Growth"] = f"{pct:.1f}% — Contracting earnings"

    # ── Profit margins (sector-relative) ─────────────────────────────────────
    margins = financials.get("profit_margins")
    if margins is not None:
        max_points += 20
        pct = margins * 100
        if pct > norms["mgn_excel"]:
            points += 20
            signals["Profit Margin"] = f"{pct:.1f}% — Excellent for {sector_label}"
        elif pct > norms["mgn_good"]:
            points += 15
            signals["Profit Margin"] = f"{pct:.1f}% — Good"
        elif pct > 5:
            points += 8
            signals["Profit Margin"] = f"{pct:.1f}% — Thin"
        else:
            points += 2
            signals["Profit Margin"] = f"{pct:.1f}% — Marginal/Loss"

    # ── Debt-to-equity (lower = safer balance sheet) ──────────────────────────
    de = financials.get("debt_to_equity")
    if de is not None:
        max_points += 20
        if de < _FUND_BANDS["de_low"]:
            points += 20
            signals["Debt/Equity"] = f"{de:.0f}% — Very low debt"
        elif de < _FUND_BANDS["de_mid"]:
            points += 14
            signals["Debt/Equity"] = f"{de:.0f}% — Manageable"
        elif de < _FUND_BANDS["de_high"]:
            points += 8
            signals["Debt/Equity"] = f"{de:.0f}% — Elevated"
        else:
            points += 2
            signals["Debt/Equity"] = f"{de:.0f}% — High leverage"

    # ── Data quality check ────────────────────────────────────────────────────
    # The 4 BQ metrics are: rev_growth, earn_growth, margins, debt_to_equity.
    # FCF Yield and Forward P/E are now scored in the Valuation pillar (valuation.py).
    _missing = len(CORE_BQ_KEYS) - count_core_metrics(financials)
    if _missing >= 3:
        signals["⚠ Data Quality"] = (
            f"{_missing}/4 core BQ metrics unavailable from the data provider — "
            "business quality score is based on limited data and may be unreliable"
        )

    score = (points / max_points * 100) if max_points > 0 else 50
    return round(score, 1), signals


def _legacy_valuation_score(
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
    points = 0
    max_points = 0
    objective_max_points = 0   # Forward P/E + FCF Yield ONLY — gates val_available
    signals: dict[str, str] = {}

    norms = _SECTOR_NORMS.get(sector, _SECTOR_NORMS["_default"])

    # ── Forward P/E (sector-relative, 25 pts) ──────────────────────────────────
    pe = financials.get("forward_pe")
    if pe is not None and pe > 0:
        max_points += 25
        objective_max_points += 25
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
        points += pts
        signals["Forward P/E"] = label

    # ── FCF Yield (value signal, 20 pts) ─────────────────────────────────────
    # fcf_yield is stored as a percentage (e.g. 5.0 = 5%); use _FUND_BANDS for
    # consistent thresholds with the rest of the scoring stack.
    fcf = financials.get("fcf_yield")
    if fcf is not None:
        max_points += 20
        objective_max_points += 20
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
        points += pts
        signals["FCF Yield"] = label

    # ── PT Upside to consensus avg target (25 pts) ───────────────────────────
    # Analyst-derived, NOT objective — does not contribute to objective_max_points.
    # The target is chosen once, upstream (valuation_target.choose_pt_target:
    # provider first, saved research as fallback). There is deliberately NO
    # fallback to financials["analyst_target"] here -- it would let a provider
    # target the chooser rejected (too few analysts, implausible) back in.
    avg_pt = analyst_data.get("avg_pt")
    _pt_ok = (not isinstance(avg_pt, bool) and isinstance(avg_pt, numbers.Real)
              and math.isfinite(float(avg_pt)) and float(avg_pt) > 0)
    if _pt_ok and current_price and current_price > 0:
        max_points += 25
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
        points += pts
        _pt_tag = analyst_data.get("pt_tag")
        signals["PT Upside"] = f"{label} ({_pt_tag})" if _pt_tag else label
    else:
        # Not scored: say why instead of the leg silently vanishing. Display only --
        # 0 points and NOTHING added to the denominator, so the score is identical.
        _why = analyst_data.get("pt_not_scored")
        if isinstance(_why, str) and _why.strip():
            signals["PT Upside"] = _why

    # ── Analyst consensus rating ──────────────────────────────────────────────
    # Analyst-derived, NOT objective — does not contribute to objective_max_points.
    # max_points contribution is max(VALUATION_CONSENSUS_PTS.values()) — the dict's
    # OWN best achievable award — not a hardcoded literal. This is a load-bearing
    # invariant every other leg already has (each leg's max_points contribution equals
    # its own best possible pts): fixed 2026-09-13 alongside the Phase B weight
    # compression (analyst-weight-audit), because scaling the dict's values without
    # also scaling this denominator would have silently turned "Strong Buy" into a
    # partial-credit outcome — the single best rating filling only a fraction of its
    # own leg, dragging down every other pillar component for the best-rated names.
    label_raw = analyst_data.get("consensus_label")
    if label_raw and analyst_data.get("has_coverage"):
        max_points += max(VALUATION_CONSENSUS_PTS.values())
        pts = VALUATION_CONSENSUS_PTS.get(label_raw, 0)
        points += pts
        _cons_tag = analyst_data.get("consensus_tag")
        _cons_sig = f"{label_raw} (analyst consensus)"
        signals["Analyst Consensus"] = f"{_cons_sig} ({_cons_tag})" if _cons_tag else _cons_sig

    val_available = objective_max_points > 0
    score = round((points / max_points) * 100, 1) if val_available else 50.0
    return score, signals, val_available


# ── fixtures ─────────────────────────────────────────────────────────────────

def _tdf(rsi=50.0, hist=1.0, prev_hist=0.5, sma20=100.0, sma50=95.0, close=105.0,
         bbu=110.0, bbl=100.0, vols=None, n=25, volume_col=True):
    """A df with the indicator columns already computed (no network, no indicators)."""
    base = {
        "RSI": [rsi] * n, "MACD_hist": [prev_hist] * (n - 1) + [hist],
        "SMA_20": [sma20] * n, "SMA_50": [sma50] * n, "Close": [close] * n,
        "BB_upper": [bbu] * n, "BB_lower": [bbl] * n,
    }
    if volume_col:
        base["Volume"] = list(vols) if vols is not None else [1000.0] * n
    return pd.DataFrame(base)


def _vols_for_ratio(ratio, y=100.0):
    """25 bars whose last-5 / last-20 mean ratio is ``ratio`` (last 5 = x, prior 20 = y)."""
    x = 15 * ratio * y / (20 - 5 * ratio)
    return [y] * 20 + [x] * 5


def _assert_same(new, old):
    assert new[0] == old[0] and type(new[0]) is type(old[0]), (new[0], old[0])
    assert list(new[1].items()) == list(old[1].items())
    if len(old) == 3:
        assert new[2] == old[2] and type(new[2]) is type(old[2])


def _technical_cases():
    cases = [("empty", pd.DataFrame()),
             ("empty-with-cols", _tdf().iloc[0:0]),
             ("one-row", _tdf().iloc[:1]),
             ("two-row", _tdf().iloc[-2:]),
             ("no-volume-col", _tdf(volume_col=False)),
             ("all-nan", _tdf(rsi=NAN, hist=NAN, prev_hist=NAN, sma20=NAN, sma50=NAN,
                              bbu=NAN, bbl=NAN)),
             ("band0", _tdf(bbu=100.0, bbl=100.0)),
             ("band-neg", _tdf(bbu=99.0, bbl=100.0)),
             ("vol0", _tdf(vols=[0.0] * 25)),
             ("vol-nan", _tdf(vols=[NAN] * 25)),
             ("vol-flat", _tdf(vols=[500.0] * 25)),
             ("vol-short", _tdf(vols=[10.0, 20.0, 30.0], n=3))]
    for v in (-1, 29.99, 30, 30.01, 44.99, 45, 45.01, 54.99, 55, 55.01,
              69.99, 70, 70.01, 0, 100, NAN):
        cases.append((f"rsi-{v}", _tdf(rsi=v)))
    for hist, prev in ((1, 0.5), (1, 2), (1, 1), (-1, -2), (-1, -0.5), (-1, -1),
                       (0, 0), (0, -1), (0, 1), (NAN, 1), (1, NAN), (NAN, NAN),
                       (0.01, 0.0), (-0.01, 0.0)):
        cases.append((f"macd-{hist}-{prev}", _tdf(hist=hist, prev_hist=prev)))
    vals = (90.0, 100.0, 110.0)
    for c, s20, s50 in itertools.product(vals, vals, vals):
        cases.append((f"ma-{c}-{s20}-{s50}", _tdf(close=c, sma20=s20, sma50=s50)))
    cases.append(("ma-s20-nan", _tdf(sma20=NAN)))
    cases.append(("ma-s50-nan", _tdf(sma50=NAN)))
    for pos in (-0.5, 0.0, 0.19, 0.2, 0.21, 0.39, 0.4, 0.41, 0.59, 0.6, 0.61,
                0.79, 0.8, 0.81, 1.0, 1.5):
        cases.append((f"bb-{pos}", _tdf(close=100.0 + 10.0 * pos)))
    for exact in (102.0, 104.0, 106.0, 108.0):
        cases.append((f"bb-exact-{exact}", _tdf(close=exact)))
    for r in (0.5, 0.89, 0.9, 0.91, 1.0, 1.09, 1.1, 1.11, 1.49, 1.5, 1.51, 2.0, 3.0):
        cases.append((f"vol-{r}", _tdf(vols=_vols_for_ratio(r))))
    rng = random.Random(20261220)
    for k in range(600):
        close = rng.choice([90.0, 100.0, 105.0, 110.0, 120.0])
        cases.append((f"rand-{k}", _tdf(
            rsi=rng.choice([NAN, 10, 30, 44, 50, 60, 70, 85]),
            hist=rng.choice([NAN, -2.0, -0.5, 0.0, 0.5, 2.0]),
            prev_hist=rng.choice([NAN, -1.0, 0.0, 1.0]),
            sma20=rng.choice([NAN, 95.0, 100.0, 108.0]),
            sma50=rng.choice([NAN, 92.0, 100.0, 104.0]),
            close=close,
            bbu=rng.choice([NAN, 100.0, 110.0, 130.0]),
            bbl=rng.choice([NAN, 100.0, 90.0, 80.0]),
            vols=rng.choice([None, _vols_for_ratio(rng.choice([0.5, 1.0, 1.3, 2.0])),
                             [0.0] * 25]),
            volume_col=rng.random() > 0.15)))
    return cases


def _bq_cases():
    sectors = [k for k in _SECTOR_NORMS if k != "_default"] + ["", "Unknown Sector", "_default"]
    cases = []
    for sector in sectors:
        n = _SECTOR_NORMS.get(sector, _SECTOR_NORMS["_default"])
        rev = [None, -5.0, -0.01, 0.0, 0.01, n["rev_healthy"] - 0.01, n["rev_healthy"],
               n["rev_healthy"] + 0.01, n["rev_strong"] - 0.01, n["rev_strong"],
               n["rev_strong"] + 0.01, 90.0]
        mgn = [None, -10.0, 0.0, 4.99, 5.0, 5.01, n["mgn_good"] - 0.01, n["mgn_good"],
               n["mgn_good"] + 0.01, n["mgn_excel"] - 0.01, n["mgn_excel"],
               n["mgn_excel"] + 0.01, 60.0]
        earn = [None, -20.0, 0.0, 0.01, _FUND_BANDS["earn_solid"] - 0.01,
                _FUND_BANDS["earn_solid"], _FUND_BANDS["earn_solid"] + 0.01,
                _FUND_BANDS["earn_accel"] - 0.01, _FUND_BANDS["earn_accel"],
                _FUND_BANDS["earn_accel"] + 0.01, 200.0]
        de = [None, -5, 0, _FUND_BANDS["de_low"] - 0.01, _FUND_BANDS["de_low"],
              _FUND_BANDS["de_low"] + 0.01, _FUND_BANDS["de_mid"] - 0.01,
              _FUND_BANDS["de_mid"], _FUND_BANDS["de_mid"] + 0.01,
              _FUND_BANDS["de_high"] - 0.01, _FUND_BANDS["de_high"],
              _FUND_BANDS["de_high"] + 0.01, 400]
        for v in rev:
            cases.append((sector, {"revenue_growth": None if v is None else v / 100}))
        for v in mgn:
            cases.append((sector, {"profit_margins": None if v is None else v / 100}))
        for v in earn:
            cases.append((sector, {"earnings_growth": None if v is None else v / 100}))
        for v in de:
            cases.append((sector, {"debt_to_equity": v}))
        rng = random.Random(zlib.crc32(sector.encode()))
        for _ in range(60):
            cases.append((sector, {
                "revenue_growth": (lambda v: None if v is None else v / 100)(rng.choice(rev)),
                "earnings_growth": (lambda v: None if v is None else v / 100)(rng.choice(earn)),
                "profit_margins": (lambda v: None if v is None else v / 100)(rng.choice(mgn)),
                "debt_to_equity": rng.choice(de)}))
    cases += [("", {}), ("Technology", {}), ("", {"unrelated": 1}),
              ("", {"revenue_growth": 0.2, "earnings_growth": 0.3}),
              ("", {"revenue_growth": 0.2, "earnings_growth": 0.3, "profit_margins": 0.3}),
              ("", {"revenue_growth": 0.2, "earnings_growth": 0.3,
                    "profit_margins": 0.3, "debt_to_equity": 10})]
    # Odd numeric inputs (reviewer note 1): NaN / inf / numpy scalars are not None, so
    # they reach the band comparisons; pin that old and new treat them the same.
    _odd = (NAN, float("inf"), float("-inf"), np.float64(0.12), np.float64(NAN), np.int64(45))
    for sector in ("", "Technology"):
        for v in _odd:
            for key in ("revenue_growth", "earnings_growth", "profit_margins", "debt_to_equity"):
                cases.append((sector, {key: v}))
            cases.append((sector, {"revenue_growth": v, "earnings_growth": v,
                                   "profit_margins": v, "debt_to_equity": v}))
    return cases


def _val_cases():
    sectors = [k for k in _SECTOR_NORMS if k != "_default"] + ["", "Unknown Sector"]
    pt_consts = (VALUATION_PT_UPSIDE_STRONG, VALUATION_PT_UPSIDE_GOOD,
                 VALUATION_PT_UPSIDE_MODEST, VALUATION_PT_UPSIDE_NEUTRAL,
                 VALUATION_PT_UPSIDE_NEAR)
    ups = sorted({c + d for c in pt_consts for d in (-0.01, 0.0, 0.01)} | {-50.0, 0.0, 100.0})
    labels = list(VALUATION_CONSENSUS_PTS) + ["Unknown Label", "", None]
    fcfs = [None, -3.0, -0.01, 0.0, 0.5, 0.99, 1.0, 1.01, 2.99, 3.0, 3.01, 4.99, 5.0, 5.01, 20.0]
    cases = []
    for sector in sectors:
        n = _SECTOR_NORMS.get(sector, _SECTOR_NORMS["_default"])
        pes = [None, -5.0, 0.0, 0.01, n["pe_cheap"] - 0.01, n["pe_cheap"],
               n["pe_cheap"] + 0.01, n["pe_fair_hi"] - 0.01, n["pe_fair_hi"],
               n["pe_fair_hi"] + 0.01, n["pe_exp"] - 0.01, n["pe_exp"],
               n["pe_exp"] + 0.01, 500.0]
        for pe in pes:
            cases.append((sector, {"forward_pe": pe}, {}, 100.0))
        rng = random.Random(zlib.crc32(sector.encode()))
        for _ in range(40):
            cases.append((sector,
                          {"forward_pe": rng.choice(pes), "fcf_yield": rng.choice(fcfs)},
                          {"avg_pt": 100.0 * (1 + rng.choice(ups) / 100),
                           "consensus_label": rng.choice(labels),
                           "has_coverage": rng.choice([True, False]),
                           "pt_tag": rng.choice([None, "", "FMP"]),
                           "consensus_tag": rng.choice([None, "", "Finnhub"]),
                           "pt_not_scored": rng.choice([None, "", "  ", "target withheld"])},
                          rng.choice([100.0, 50.0, None, 0, -1])))
    for f in fcfs:
        cases.append(("", {"fcf_yield": f}, {}, 100.0))
    for u in ups:
        for tag in (None, "FMP"):
            cases.append(("", {"forward_pe": 10.0},
                          {"avg_pt": 100.0 * (1 + u / 100), "pt_tag": tag}, 100.0))
            cases.append(("", {}, {"avg_pt": 100.0 * (1 + u / 100), "pt_tag": tag}, 100.0))
    for lab in labels:
        for cov in (True, False, None):
            for tag in (None, "Finnhub"):
                cases.append(("", {"fcf_yield": 4.0},
                              {"consensus_label": lab, "has_coverage": cov,
                               "consensus_tag": tag}, 100.0))
                cases.append(("", {},
                              {"consensus_label": lab, "has_coverage": cov,
                               "consensus_tag": tag}, 100.0))
    for pt in (True, False, NAN, float("inf"), 0, -5, None, "120", 120, np.float64(120.0),
               np.int64(130)):
        for price in (100.0, None, 0, -1):
            for why in (None, "target withheld", "  "):
                cases.append(("", {"forward_pe": 12.0},
                              {"avg_pt": pt, "pt_not_scored": why}, price))
    cases.append(("", {}, {}, None))
    cases.append(("", {}, {"has_coverage": False, "consensus_label": "Buy"}, 10.0))
    # Odd numeric inputs (reviewer note 1): NaN / inf / numpy forward P/E and FCF yield,
    # and a NaN price.
    _odd = (NAN, float("inf"), float("-inf"), np.float64(18.0), np.float64(NAN), np.int64(3))
    for v in _odd:
        cases.append(("", {"forward_pe": v}, {}, 100.0))
        cases.append(("", {"fcf_yield": v}, {}, 100.0))
        cases.append(("Technology", {"forward_pe": v, "fcf_yield": v},
                      {"avg_pt": 120.0, "consensus_label": "Buy", "has_coverage": True}, 100.0))
    cases.append(("", {"forward_pe": 12.0}, {"avg_pt": 120.0}, NAN))
    return cases


# ── identity against the frozen legacy copies ────────────────────────────────

def test_technical_score_identical_to_legacy():
    for name, df in _technical_cases():
        try:
            old = _legacy_technical_score(df)
        except Exception as exc:  # the new path must fail the same way
            with pytest.raises(type(exc)):
                technical_score(df)
            continue
        _assert_same(technical_score(df), old)


def test_business_quality_score_identical_to_legacy():
    for sector, fin in _bq_cases():
        _assert_same(business_quality_score(fin, sector),
                     _legacy_business_quality_score(fin, sector))


def test_valuation_score_identical_to_legacy():
    for sector, fin, analyst, price in _val_cases():
        _assert_same(valuation_score(fin, analyst, price, sector),
                     _legacy_valuation_score(fin, analyst, price, sector))


def test_oddity_return_types_preserved():
    # empty df -> float 50.0, no breakdown; zero-leg bq -> int 50 (round(50, 1))
    s, sig = technical_score(pd.DataFrame())
    assert s == 50.0 and type(s) is float and sig == {}
    assert technical_breakdown(pd.DataFrame()) == []
    s, sig = technical_score(_tdf(rsi=NAN, hist=NAN, prev_hist=NAN, sma20=NAN, sma50=NAN,
                                  bbu=NAN, bbl=NAN, volume_col=False))
    assert s == 50 and type(s) is int and sig == {}
    s, sig = business_quality_score({}, "")
    assert s == 50 and type(s) is int
    assert list(sig) == ["⚠ Data Quality"]
    s, sig, avail = valuation_score({}, {}, None)
    assert s == 50.0 and type(s) is float and sig == {} and avail is False


# ── breakdown invariants ─────────────────────────────────────────────────────

_KEYS = {"leg", "text", "points", "max", "scored", "objective"}


def _check_entries(bd):
    for e in bd:
        assert set(e) == _KEYS
        assert isinstance(e["leg"], str) and isinstance(e["text"], str)
        # Pins today's integer awards on purpose (reviewer note 2): a reviewed change
        # to non-integer points (e.g. a 7.5 consensus award) updates this line with it.
        assert type(e["points"]) is int and type(e["max"]) is int
        assert type(e["scored"]) is bool and type(e["objective"]) is bool
        if e["scored"]:
            assert 0 <= e["points"] <= e["max"]
        else:
            assert e["max"] == 0 and e["points"] == 0 and e["objective"] is False
    assert len({e["leg"] for e in bd}) == len(bd)


def test_technical_breakdown_invariants():
    order = ["RSI", "MACD", "MA Trend", "Bollinger", "Volume"]
    for name, df in _technical_cases():
        try:
            bd = technical_breakdown(df)
        except KeyError:
            continue
        _check_entries(bd)
        legs = [e["leg"] for e in bd]
        assert legs == [k for k in order if k in legs]
        assert all(e["max"] == 20 and e["scored"] and not e["objective"] for e in bd)
        mx = sum(e["max"] for e in bd)
        if mx > 0:
            assert round(sum(e["points"] for e in bd) / mx * 100, 1) == technical_score(df)[0]
    assert [e["leg"] for e in technical_breakdown(_tdf())] == order


def test_business_quality_breakdown_invariants():
    order = ["Revenue Growth", "Earnings Growth", "Profit Margin", "Debt/Equity",
             "⚠ Data Quality"]
    for sector, fin in _bq_cases():
        bd = business_quality_breakdown(fin, sector)
        _check_entries(bd)
        legs = [e["leg"] for e in bd]
        assert legs == [k for k in order if k in legs]
        for e in bd:
            if e["leg"] == "⚠ Data Quality":
                assert not e["scored"] and e is bd[-1]
                assert len(CORE_BQ_KEYS) - count_core_metrics(fin) >= 3
            else:
                assert e["max"] == 20 and e["scored"] and not e["objective"]
        assert ("⚠ Data Quality" in legs) == (len(CORE_BQ_KEYS) - count_core_metrics(fin) >= 3)
        mx = sum(e["max"] for e in bd)
        if mx > 0:
            assert round(sum(e["points"] for e in bd) / mx * 100, 1) == \
                business_quality_score(fin, sector)[0]


def test_valuation_breakdown_invariants():
    order = ["Forward P/E", "FCF Yield", "PT Upside", "Analyst Consensus"]
    cons_max = max(VALUATION_CONSENSUS_PTS.values())
    seen_display_only = False
    for sector, fin, analyst, price in _val_cases():
        bd = valuation_breakdown(fin, analyst, price, sector)
        _check_entries(bd)
        legs = [e["leg"] for e in bd]
        assert legs == [k for k in order if k in legs]
        for e in bd:
            if not e["scored"]:
                assert e["leg"] == "PT Upside"
                seen_display_only = True
                continue
            want = {"Forward P/E": 25, "FCF Yield": 20, "PT Upside": 25,
                    "Analyst Consensus": cons_max}[e["leg"]]
            assert e["max"] == want
            assert e["objective"] == (e["leg"] in ("Forward P/E", "FCF Yield"))
        mx = sum(e["max"] for e in bd)
        score, _sig, avail = valuation_score(fin, analyst, price, sector)
        assert avail == any(e["objective"] for e in bd)
        if avail and mx > 0:
            assert round(sum(e["points"] for e in bd) / mx * 100, 1) == score
    assert seen_display_only


def test_data_quality_note_and_pt_not_scored_are_display_only():
    bd = business_quality_breakdown({"revenue_growth": 0.2}, "")
    assert [e["leg"] for e in bd] == ["Revenue Growth", "⚠ Data Quality"]
    assert bd[-1]["scored"] is False and bd[-1]["max"] == 0
    bd = valuation_breakdown({}, {"pt_not_scored": "withheld"}, None)
    assert bd == [{"leg": "PT Upside", "text": "withheld", "points": 0, "max": 0,
                   "scored": False, "objective": False}]

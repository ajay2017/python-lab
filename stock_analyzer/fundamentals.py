"""
Fundamental scoring with sector-relative benchmarks.

Each metric is judged against typical norms for the stock's sector
rather than absolute universal thresholds. A 35x P/E is expensive for a
utility but fair for a high-growth semiconductor company.
"""

# The core Business Quality metrics. When NONE are present, business_quality_score
# returns a fabricated neutral 50 — so consumers gate on the count, not the raw score.
# Forward P/E and FCF Yield have moved to the Valuation pillar (valuation.py).
# Single source of truth (was duplicated as `_scored_keys` here and
# `_core_fund_keys` in app.py).
CORE_BQ_KEYS = (
    "revenue_growth", "earnings_growth",
    "profit_margins", "debt_to_equity",
)
CORE_FUNDAMENTAL_KEYS = CORE_BQ_KEYS  # backward compat alias


def count_core_metrics(financials: dict | None) -> int:
    """How many core BQ scoreable metrics are actually present."""
    f = financials or {}
    return sum(1 for k in CORE_BQ_KEYS if f.get(k) is not None)


def resolve_fundamentals(
    live_financials: dict | None,
    cached_financials: dict | None,
    cached_age_days: int | None,
    max_age_days: int,
    min_metrics: int,
) -> tuple[dict, int, str, int | None]:
    """Choose which fundamentals to score on — live, or last-known-good cache.

    Pure decision (the caller does the I/O: fetch live, read/write the cache).
    Live wins whenever it has enough metrics. Otherwise, if a cached copy is
    both sufficient AND fresh enough (`cached_age_days <= max_age_days`), serve
    that — real data, transparently aged. Else keep live (the verdict will then
    withhold, since its metric count is below the gate).

    Returns (financials, metric_count, source, age_days):
      source  : "live"  — live data used (whether sufficient or not)
                "cache" — served from last-known-good fallback
      age_days: 0 for live; the cache age when source == "cache"
    """
    live = live_financials or {}
    live_count = count_core_metrics(live)
    if live_count >= min_metrics:
        return live, live_count, "live", 0
    if cached_financials:
        cached_count = count_core_metrics(cached_financials)
        if (cached_count >= min_metrics
                and cached_age_days is not None
                and cached_age_days <= max_age_days):
            return cached_financials, cached_count, "cache", cached_age_days
    return live, live_count, "live", 0


def should_write_through(
    live: dict | None,
    cached_fin: dict | None,
    cached_age_days: int | None,
    max_age_days: int,
) -> bool:
    """Should a live fundamentals read that cleared the gate overwrite the saved copy?

    The saved copy is the last-known-good fallback `resolve_fundamentals` serves when
    live fails entirely. A thin live read (e.g. 1 of 4 core metrics) must not replace a
    fuller saved copy that fallback could still serve. Returns False (keep the saved
    copy) ONLY when all hold: the saved copy is a non-empty dict, its age is known and
    within `max_age_days` (the same bound the fallback applies), and it carries MORE core
    metrics than live. Equal counts write (live is fresher); anything else writes.
    Never raises: unreadable input reads as "write" (the pre-guard behaviour).
    """
    try:
        if not isinstance(cached_fin, dict) or not cached_fin:
            return True
        if cached_age_days is None or cached_age_days > max_age_days:
            return True
        return not (count_core_metrics(cached_fin) > count_core_metrics(live))
    except Exception:
        return True


# Sector-relative benchmarks.
# Keys: pe_cheap, pe_fair_hi, pe_exp  (forward P/E tier boundaries)
#       rev_strong, rev_healthy        (revenue growth %, annual)
#       mgn_excel, mgn_good            (net profit margin %)
# pe_cheap  → below this = cheap for sector         (20 pts)
# pe_fair_hi → below this (above cheap) = fair value (15 pts)
# pe_exp     → above this = expensive                (2 pts)
# between pe_fair_hi and pe_exp = moderately expensive (8 pts)

_SECTOR_NORMS: dict[str, dict] = {
    "Technology": dict(
        pe_cheap=20, pe_fair_hi=45, pe_exp=65,
        rev_strong=15, rev_healthy=8,
        mgn_excel=20, mgn_good=12,
    ),
    "Healthcare": dict(
        pe_cheap=15, pe_fair_hi=30, pe_exp=50,
        rev_strong=12, rev_healthy=6,
        mgn_excel=20, mgn_good=10,
    ),
    "Financial Services": dict(
        pe_cheap=10, pe_fair_hi=18, pe_exp=28,
        rev_strong=10, rev_healthy=5,
        mgn_excel=25, mgn_good=15,
    ),
    "Consumer Cyclical": dict(
        pe_cheap=14, pe_fair_hi=25, pe_exp=40,
        rev_strong=12, rev_healthy=6,
        mgn_excel=12, mgn_good=6,
    ),
    "Consumer Defensive": dict(
        pe_cheap=15, pe_fair_hi=24, pe_exp=35,
        rev_strong=8, rev_healthy=4,
        mgn_excel=10, mgn_good=5,
    ),
    "Industrials": dict(
        pe_cheap=13, pe_fair_hi=22, pe_exp=35,
        rev_strong=10, rev_healthy=5,
        mgn_excel=15, mgn_good=8,
    ),
    "Basic Materials": dict(
        pe_cheap=10, pe_fair_hi=20, pe_exp=30,
        rev_strong=8, rev_healthy=4,
        mgn_excel=15, mgn_good=8,
    ),
    "Energy": dict(
        pe_cheap=10, pe_fair_hi=18, pe_exp=28,
        rev_strong=10, rev_healthy=5,
        mgn_excel=12, mgn_good=6,
    ),
    "Utilities": dict(
        pe_cheap=14, pe_fair_hi=20, pe_exp=28,
        rev_strong=5, rev_healthy=2,
        mgn_excel=15, mgn_good=8,
    ),
    "Communication Services": dict(
        pe_cheap=15, pe_fair_hi=28, pe_exp=45,
        rev_strong=10, rev_healthy=5,
        mgn_excel=20, mgn_good=10,
    ),
    "Real Estate": dict(
        pe_cheap=25, pe_fair_hi=45, pe_exp=70,
        rev_strong=8, rev_healthy=4,
        mgn_excel=30, mgn_good=15,
    ),
    "_default": dict(
        pe_cheap=15, pe_fair_hi=28, pe_exp=45,
        rev_strong=15, rev_healthy=8,
        mgn_excel=18, mgn_good=10,
    ),
}

# Cross-sector scoring band thresholds — metrics that are not sector-relative.
# Changing these is a policy decision; keep them visible next to _SECTOR_NORMS.
_FUND_BANDS = {
    # Earnings growth %
    "earn_accel":  25,   # above this = Accelerating
    "earn_solid":  10,   # above this = Solid

    # Debt-to-equity ratio (reported as %)
    "de_low":      30,   # below this = Very low debt
    "de_mid":      80,   # below this = Manageable
    "de_high":    150,   # below this = Elevated; above = High leverage

    # FCF yield %
    "fcf_excel":    5,   # >= this = Excellent
    "fcf_good":     3,   # >= this = Good
    "fcf_modest":   1,   # >= this = Modest; >= 0 = Low; < 0 = Negative
}


def business_quality_breakdown(financials: dict, sector: str = "") -> list[dict]:
    """Per-leg Business Quality points, in the order the legs are evaluated.

    One dict per leg that computed (Revenue Growth, Earnings Growth, Profit
    Margin, Debt/Equity): ``leg`` (the signals key), ``text``, ``points``,
    ``max`` (20 each), ``scored`` and ``objective`` (always False here). A leg
    with missing data is absent. The "⚠ Data Quality" note is a final
    display-only entry (``scored`` False, ``max`` 0). ``business_quality_score``
    is derived from this list.
    """
    norms = _SECTOR_NORMS.get(sector, _SECTOR_NORMS["_default"])
    sector_label = sector if sector else "market"

    legs: list[dict] = []

    def _leg(name: str, text: str, pts: int) -> None:
        legs.append({"leg": name, "text": text, "points": pts, "max": 20,
                     "scored": True, "objective": False})

    # ── Revenue growth (sector-relative) ─────────────────────────────────────
    rev_growth = financials.get("revenue_growth")
    if rev_growth is not None:
        pct = rev_growth * 100
        if pct > norms["rev_strong"]:
            _leg("Revenue Growth", f"{pct:.1f}% — Strong for {sector_label}", 20)
        elif pct > norms["rev_healthy"]:
            _leg("Revenue Growth", f"{pct:.1f}% — Healthy", 15)
        elif pct > 0:
            _leg("Revenue Growth", f"{pct:.1f}% — Slow growth", 8)
        else:
            _leg("Revenue Growth", f"{pct:.1f}% — Declining revenue", 2)

    # ── Earnings growth ───────────────────────────────────────────────────────
    earn_growth = financials.get("earnings_growth")
    if earn_growth is not None:
        pct = earn_growth * 100
        if pct > _FUND_BANDS["earn_accel"]:
            _leg("Earnings Growth", f"{pct:.1f}% — Accelerating", 20)
        elif pct > _FUND_BANDS["earn_solid"]:
            _leg("Earnings Growth", f"{pct:.1f}% — Solid", 15)
        elif pct > 0:
            _leg("Earnings Growth", f"{pct:.1f}% — Modest", 8)
        else:
            _leg("Earnings Growth", f"{pct:.1f}% — Contracting earnings", 2)

    # ── Profit margins (sector-relative) ─────────────────────────────────────
    margins = financials.get("profit_margins")
    if margins is not None:
        pct = margins * 100
        if pct > norms["mgn_excel"]:
            _leg("Profit Margin", f"{pct:.1f}% — Excellent for {sector_label}", 20)
        elif pct > norms["mgn_good"]:
            _leg("Profit Margin", f"{pct:.1f}% — Good", 15)
        elif pct > 5:
            _leg("Profit Margin", f"{pct:.1f}% — Thin", 8)
        else:
            _leg("Profit Margin", f"{pct:.1f}% — Marginal/Loss", 2)

    # ── Debt-to-equity (lower = safer balance sheet) ──────────────────────────
    de = financials.get("debt_to_equity")
    if de is not None:
        if de < _FUND_BANDS["de_low"]:
            _leg("Debt/Equity", f"{de:.0f}% — Very low debt", 20)
        elif de < _FUND_BANDS["de_mid"]:
            _leg("Debt/Equity", f"{de:.0f}% — Manageable", 14)
        elif de < _FUND_BANDS["de_high"]:
            _leg("Debt/Equity", f"{de:.0f}% — Elevated", 8)
        else:
            _leg("Debt/Equity", f"{de:.0f}% — High leverage", 2)

    # ── Data quality check ────────────────────────────────────────────────────
    # The 4 BQ metrics are: rev_growth, earn_growth, margins, debt_to_equity.
    # FCF Yield and Forward P/E are now scored in the Valuation pillar (valuation.py).
    # Display only: no points, nothing in the denominator.
    _missing = len(CORE_BQ_KEYS) - count_core_metrics(financials)
    if _missing >= 3:
        legs.append({
            "leg": "⚠ Data Quality",
            "text": (
                f"{_missing}/4 core BQ metrics unavailable from the data provider — "
                "business quality score is based on limited data and may be unreliable"
            ),
            "points": 0, "max": 0, "scored": False, "objective": False,
        })

    return legs


def business_quality_score(financials: dict, sector: str = "") -> tuple[float, dict]:
    """
    Returns a Business Quality score 0–100 and a dict of signal details.
    Covers revenue growth, earnings growth, profit margins, and debt/equity.
    Forward P/E and FCF Yield have moved to the Valuation pillar (valuation.py).
    Metrics are benchmarked against sector norms so high-growth tech
    companies are not penalised for sector-appropriate multiples.
    """
    breakdown = business_quality_breakdown(financials, sector)
    signals: dict = {e["leg"]: e["text"] for e in breakdown}
    points = sum(e["points"] for e in breakdown)
    max_points = sum(e["max"] for e in breakdown)

    score = (points / max_points * 100) if max_points > 0 else 50
    return round(score, 1), signals


fundamental_score = business_quality_score  # backward compat alias


def upside_potential(current_price: float, financials: dict,
                     source_tag: str | None = None) -> str | None:
    target = financials.get("analyst_target")
    if target and current_price:
        pct = (target - current_price) / current_price * 100
        direction = "upside" if pct > 0 else "downside"
        if isinstance(source_tag, str) and source_tag:
            return f"{abs(pct):.1f}% {direction} to analyst target (${target:.2f}, {source_tag})"
        return f"{abs(pct):.1f}% {direction} to analyst target (${target:.2f})"
    return None

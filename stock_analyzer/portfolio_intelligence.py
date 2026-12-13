"""
Portfolio Intelligence — Concept B ("Portfolio-as-One Positioning Intelligence").

Holds the panels for the 🧩 Portfolio Intelligence page: a unified view of what
the portfolio's ownership MEANS in aggregate (risk budget, factor tilt,
correlation clustering, regime fit) rather than position-by-position. This
module will grow across future tasks — each panel gets its own public
function here.

Awareness-only: nothing in this module gates, resizes, or reorders a
recommendation. The composite score remains the sole ranker everywhere else
in the app; these functions only add a display-level lens on top of data the
app already computes.

Panel 1 — correlation clustering (this task): the app already flags
correlated PAIRS above CORR_HIGH_PAIRS_THRESHOLD / CORR_DANGER_PAIRS_THRESHOLD
(see stock_analyzer.portfolio.diversification_score). This module groups
those pairwise flags TRANSITIVELY via connected components over a simple
adjacency graph — plain Python graph traversal, no new data source and no
new library dependency.
"""

import numpy as np
import pandas as pd

from stock_analyzer.constants import BETA_MIN_RETURNS, CORR_HIGH_PAIRS_THRESHOLD, CORR_DANGER_PAIRS_THRESHOLD
from stock_analyzer.portfolio import _to_tz_naive, correlation_sample_state, CORR_SAMPLE_TRUSTED
from stock_analyzer.risk_window import classify_holdings
from stock_analyzer.stress_test import _MIN_STRESS_WINDOW_DAYS


def correlation_clusters(
    corr_df: pd.DataFrame,
    weights: dict | None = None,
    threshold: float = CORR_HIGH_PAIRS_THRESHOLD,
    danger_threshold: float = CORR_DANGER_PAIRS_THRESHOLD,
) -> list[dict]:
    """
    Group tickers into transitive correlation clusters.

    A cluster is a maximal set of tickers connected via a chain of
    >=threshold pairwise correlations (A-B and B-C connected implies A, B, C
    are one cluster even when A-C isn't itself flagged). Singletons (no
    correlated pair) are excluded — only clusters of 2+ members are returned.

    corr_df: square DataFrame, index == columns == tickers (from
             portfolio.correlation_matrix()).
    weights: optional {ticker: weight_pct} for combined_weight_pct; treated
             as all-zero when None.

    Returns a list of dicts, each:
        {
            "tickers": [sorted tickers],
            "size": int,
            "avg_internal_corr": float (2dp),
            "combined_weight_pct": float (1dp),
            "tier": "danger" | "warning",
        }
    Sorted by combined_weight_pct descending (or size descending when
    weights is None), avg_internal_corr descending as tiebreak. Never
    raises — returns [] on any unusable input.
    """
    try:
        if corr_df is None or corr_df.empty or len(corr_df) < 2:
            return []

        tickers = corr_df.index.tolist()

        # ── Build adjacency (mirrors diversification_score's iteration) ────
        adjacency: dict[str, set[str]] = {t: set() for t in tickers}
        for i, t1 in enumerate(tickers):
            for j, t2 in enumerate(tickers):
                if i >= j:
                    continue
                if t1 not in corr_df.columns or t2 not in corr_df.columns:
                    continue
                c = float(corr_df.loc[t1, t2])
                if np.isnan(c):
                    continue
                if c >= threshold:
                    adjacency[t1].add(t2)
                    adjacency[t2].add(t1)

        # ── Connected components via BFS ────────────────────────────────────
        visited: set[str] = set()
        components: list[list[str]] = []
        for t in tickers:
            if t in visited or not adjacency[t]:
                continue
            comp: list[str] = []
            queue = [t]
            visited.add(t)
            while queue:
                cur = queue.pop()
                comp.append(cur)
                for nbr in adjacency[cur]:
                    if nbr not in visited:
                        visited.add(nbr)
                        queue.append(nbr)
            if len(comp) >= 2:
                components.append(comp)

        if not components:
            return []

        has_weights = weights is not None

        clusters: list[dict] = []
        for comp in components:
            comp_sorted = sorted(comp)
            pair_corrs: list[float] = []
            is_danger = False
            for i, t1 in enumerate(comp_sorted):
                for t2 in comp_sorted[i + 1:]:
                    try:
                        c = float(corr_df.loc[t1, t2])
                    except Exception:
                        continue
                    if np.isnan(c):
                        continue
                    pair_corrs.append(c)
                    if c >= danger_threshold:
                        is_danger = True

            avg_internal = round(float(np.mean(pair_corrs)), 2) if pair_corrs else 0.0
            combined_weight = round(
                sum(float((weights or {}).get(t, 0.0)) for t in comp_sorted), 1
            )

            clusters.append({
                "tickers": comp_sorted,
                "size": len(comp_sorted),
                "avg_internal_corr": avg_internal,
                "combined_weight_pct": combined_weight,
                "tier": "danger" if is_danger else "warning",
            })

        if has_weights:
            clusters.sort(key=lambda c: (-c["combined_weight_pct"], -c["avg_internal_corr"]))
        else:
            clusters.sort(key=lambda c: (-c["size"], -c["avg_internal_corr"]))

        return clusters
    except Exception:
        return []


def correlation_regime_delta(
    calm_corr: pd.DataFrame | None,
    stress_corr: pd.DataFrame | None,
    weights: dict | None = None,
    n_window_days: int | None = None,
) -> dict | None:
    """
    Compare the portfolio's existing CALM correlation structure against the
    same holdings' correlation during a real (or custom) stress window —
    "Correlation Under Stress" (docs/plans/correlation-under-stress.md).
    Pure / awareness-only: never gates, resizes, or reorders a recommendation.

    Returns None when either input matrix is None — offline propagation,
    matching stress_test.fetch_stress_window_returns /
    stress_correlation_matrix's own None-on-total-failure contract.

    Restricts BOTH matrices to the ticker INTERSECTION first — every average
    and pair delta is computed over the identical set, so a ticker with
    partial coverage in only one regime (e.g. an IPO after the stress window
    started) can't skew the headline.

    n_window_days: the aligned-return row count that produced stress_corr —
    a correlation matrix itself carries no trading-day information, so the
    caller (the UI, right after calling fetch_stress_window_returns) must
    thread this through explicitly. When not supplied, too_short defaults
    to True — the conservative "withhold rather than assume the window was
    long enough" reading; too_short must be computed from a REAL aligned
    row count, never assumed favorable.

    Returns a dict:
        {
            "avg_calm": float | None, "avg_stress": float | None,
            "n_window_days": int | None, "too_short": bool,
            "newly_converged": [{"a", "b", "calm", "stress", "delta"}, ...]
                — pairs where calm < CORR_HIGH_PAIRS_THRESHOLD and
                stress >= CORR_HIGH_PAIRS_THRESHOLD, sorted by delta desc.
                Still computed even when too_short is True (pure function,
                no cosmetic branching) — the UI layer decides whether to
                withhold it from display.
            "stress_clusters": correlation_clusters() output run on the
                intersected stress matrix — same tiering as the calm view.
            "coverage": {"included": int, "excluded": int, "total": int}
                — of the tickers in calm_corr (the originally-requested
                held universe), how many made it into the stress
                intersection vs. were excluded (didn't trade through the
                window / <5 valid closes).
        }
    Degenerate case (intersection has <2 tickers) returns a well-formed
    empty-ish payload — never raises.
    """
    if calm_corr is None or stress_corr is None:
        return None

    try:
        calm_tickers = calm_corr.index.tolist()
        stress_tickers = set(stress_corr.index.tolist())
        common = sorted(set(calm_tickers) & stress_tickers)

        total = len(calm_tickers)
        included = len(common)
        excluded = total - included
        coverage = {"included": included, "excluded": excluded, "total": total}

        too_short = n_window_days is None or n_window_days < _MIN_STRESS_WINDOW_DAYS

        if len(common) < 2:
            return {
                "avg_calm": None,
                "avg_stress": None,
                "n_window_days": n_window_days,
                "too_short": too_short,
                "newly_converged": [],
                "stress_clusters": [],
                "coverage": coverage,
            }

        calm_i = calm_corr.loc[common, common]
        stress_i = stress_corr.loc[common, common]

        def _off_diag_mean(df: pd.DataFrame) -> float | None:
            vals = []
            for i, t1 in enumerate(common):
                for t2 in common[i + 1:]:
                    v = float(df.loc[t1, t2])
                    if not np.isnan(v):
                        vals.append(v)
            return round(float(np.mean(vals)), 3) if vals else None

        avg_calm = _off_diag_mean(calm_i)
        avg_stress = _off_diag_mean(stress_i)

        newly_converged: list[dict] = []
        for i, t1 in enumerate(common):
            for t2 in common[i + 1:]:
                c = float(calm_i.loc[t1, t2])
                s = float(stress_i.loc[t1, t2])
                if np.isnan(c) or np.isnan(s):
                    continue
                if c < CORR_HIGH_PAIRS_THRESHOLD and s >= CORR_HIGH_PAIRS_THRESHOLD:
                    newly_converged.append({
                        "a": t1, "b": t2,
                        "calm": round(c, 3), "stress": round(s, 3),
                        "delta": round(s - c, 3),
                    })
        newly_converged.sort(key=lambda d: -d["delta"])

        stress_clusters = correlation_clusters(stress_i, weights)

        return {
            "avg_calm": avg_calm,
            "avg_stress": avg_stress,
            "n_window_days": n_window_days,
            "too_short": too_short,
            "newly_converged": newly_converged,
            "stress_clusters": stress_clusters,
            "coverage": coverage,
        }
    except Exception:
        return None


# Why F-230's calm-vs-stress comparison must be withheld, if it must. Keys,
# never prose, so the UI owns wording and the decision stays testable.
REGIME_WITHHOLD_NO_OVERLAP = "no_overlap"
REGIME_WITHHOLD_CALM_UNMEASURABLE = "calm_unmeasurable"
REGIME_WITHHOLD_STRESS_UNMEASURABLE = "stress_unmeasurable"
REGIME_WITHHOLD_CALM_UNVERIFIED = "calm_unverified"
REGIME_WITHHOLD_STRESS_TOO_SHORT = "stress_too_short"


def regime_delta_withhold_reason(delta, calm_coverage) -> "str | None":
    """Should F-230's calm-vs-stress comparison be withheld, and why?
    Returns None when it may be shown. Never raises.

    Both legs are checked (audit 2026-10-11 Low-A, fixed 2026-10-13). The
    UI used to check only the STRESS window's length (`too_short`), so a
    calm matrix on a thin or unknown sample was compared as if trusted, and
    a calm side with no measurable pair was blamed on "this window". It also
    never checked `avg_stress`, so a stress side with no finite pair would
    have reached an `f"{None:.2f}"`.

    Order, first match wins -- what can be measured before how far to trust it:
      no_overlap          -- `delta` is None, or neither side has a pair
      calm_unmeasurable   -- calm average is None (stress average isn't)
      stress_unmeasurable -- stress average is None (calm average isn't)
      calm_unverified     -- `calm_coverage` (the calm matrix's own
                             correlation_coverage, i.e. `_corr_coverage_cache`)
                             is not a trusted sample: thin OR unknown
      stress_too_short    -- `delta["too_short"]` (the stress window)
    """
    try:
        if not isinstance(delta, dict):
            return REGIME_WITHHOLD_NO_OVERLAP
        calm, stress = delta.get("avg_calm"), delta.get("avg_stress")
        if calm is None and stress is None:
            return REGIME_WITHHOLD_NO_OVERLAP
        if calm is None:
            return REGIME_WITHHOLD_CALM_UNMEASURABLE
        if stress is None:
            return REGIME_WITHHOLD_STRESS_UNMEASURABLE
        if correlation_sample_state(calm_coverage) != CORR_SAMPLE_TRUSTED:
            return REGIME_WITHHOLD_CALM_UNVERIFIED
        if delta.get("too_short", True):
            return REGIME_WITHHOLD_STRESS_TOO_SHORT
        return None
    except Exception:
        return REGIME_WITHHOLD_NO_OVERLAP


def risk_budget(
    held_data: dict,
    weights: dict,
    trading_days: int = 252,
) -> dict:
    """
    Decompose realized portfolio volatility into each position's risk
    contribution (Euler / marginal-contribution-to-risk decomposition).

    Capital weight tells you how much money is in a position; it does not
    tell you how much of the portfolio's actual volatility that position is
    responsible for — a small, volatile position correlated with the rest of
    the book can dominate risk while looking harmless by dollar weight. This
    builds the covariance matrix from vol (per-ticker annualized std) and
    corr (pairwise correlation) computed off the SAME jointly-aligned returns
    frame, then applies w @ Sigma @ w / port_vol so `sum(risk_pct) ≈ 100` by
    construction (Euler's theorem; tiny drift possible from rounding).

    This is realized/historical — a look backward at how positions have
    actually moved together, not a forecast of future risk.

    Young holdings (RiskBudgetYoung, docs/plans/r7-failed-reads.md C4): the matrix
    is built from the COUNTED holdings only, `risk_window.classify_holdings(...,
    min_returns=BETA_MIN_RETURNS)` -- the one definition of a young / unpriced name
    the book return series and the correlation matrix share. A holding with fewer
    daily returns than that, or none usable, is left out and named in `left_out`,
    instead of shrinking every figure to its few days. Weights are NOT renormalized
    to the counted set (unchanged). The matrix is still joint over the counted set,
    so a counted late starter still sets the window; `n_days` says how long it is.

    held_data: {ticker: {"df" or "history": DataFrame with "Close", ...}}
    weights:   {ticker: weight_pct} — capital weight, NOT renormalized to
               the subset actually included in this calculation.

    Returns:
        {
            "positions": [
                {"ticker", "weight_pct", "risk_pct", "vol_annualized_pct",
                 "risk_to_weight_ratio" (or None when weight is 0)},
                ...
            ],  # sorted by risk_pct descending
            "portfolio_vol_annualized_pct": float or None,
            "n_included": int,
            "left_out": [{"ticker", "reason": "short_history" | "no_prices",
                          "n_returns"}, ...],  # sorted by ticker; [] for a full book
            "n_days": int,  # daily returns in the matrix (0 when empty)
        }
    Never raises — returns the empty shape on any unusable input/exception.
    """
    left_out: list = []

    def _empty() -> dict:
        return {"positions": [], "portfolio_vol_annualized_pct": None,
                "n_included": 0, "left_out": left_out, "n_days": 0}

    try:
        if not held_data:
            return _empty()

        # ── Build aligned returns over the COUNTED holdings only ────────────
        counted, _left = classify_holdings(
            held_data, list(held_data.keys()), min_returns=BETA_MIN_RETURNS)
        left_out = sorted(_left, key=lambda x: str(x["ticker"]))
        if len(counted) < 2:
            return _empty()

        prices = pd.DataFrame(counted).dropna()
        returns = prices.pct_change(fill_method=None).dropna()
        if returns.empty or returns.shape[1] < 2:
            return _empty()

        vol = returns.std() * (trading_days ** 0.5)
        corr = returns.corr()

        all_tickers = returns.columns.tolist()
        tickers = [t for t in all_tickers if float(weights.get(t, 0.0) or 0.0) >= 0]
        if not tickers or not any(t in (weights or {}) for t in tickers):
            return _empty()

        w = np.array([float(weights.get(t, 0.0) or 0.0) / 100.0 for t in tickers])
        vol_arr = vol[tickers].values
        corr_arr = corr.loc[tickers, tickers].values

        Sigma = np.outer(vol_arr, vol_arr) * corr_arr
        port_var = float(w @ Sigma @ w)
        port_vol = port_var ** 0.5 if port_var > 0 else 0.0

        if port_vol > 0:
            mcr = (Sigma @ w) / port_vol
            rc = w * mcr
            rc_pct = rc / port_vol * 100
        else:
            rc_pct = np.zeros(len(tickers))

        positions = []
        for i, t in enumerate(tickers):
            w_pct = round(float(weights.get(t, 0.0) or 0.0), 1)
            positions.append({
                "ticker": t,
                "weight_pct": w_pct,
                "risk_pct": round(float(rc_pct[i]), 1),
                "vol_annualized_pct": round(float(vol_arr[i] * 100), 1),
                "risk_to_weight_ratio": (
                    round(float(rc_pct[i]) / w_pct, 2) if w_pct > 0 else None
                ),
            })

        positions.sort(key=lambda p: -p["risk_pct"])

        return {
            "positions": positions,
            "portfolio_vol_annualized_pct": round(port_vol * 100, 1) if port_vol > 0 else None,
            "n_included": len(tickers),
            "left_out": left_out,
            "n_days": int(len(returns)),
        }
    except Exception:
        return _empty()


_LEFT_OUT_WHY = {"short_history": "too few days of history", "no_prices": "no usable prices"}


def risk_budget_sample_note(rb) -> "str | None":
    """R7 C11 RiskBudgetYoung: the caption for a `risk_budget` result that left holdings out
    (its `left_out` list, C4). "Measured on {N} holdings over {D} trading days; left out:
    {T} (too few days of history)." -- a name with no usable prices is worded apart ("no
    usable prices"). With no matrix at all (fewer than two counted holdings, `n_days` 0)
    it says only what was left out. None for a full book, or an input that isn't a
    risk_budget dict. Plain text: no HTML, no `$`. Never raises."""
    try:
        if not isinstance(rb, dict):
            return None
        raw = rb.get("left_out")
        if not isinstance(raw, list) or not raw:
            return None
        groups: dict = {}
        for item in raw:
            if not isinstance(item, dict) or not item.get("ticker"):
                continue
            why = _LEFT_OUT_WHY.get(item.get("reason"), "not enough usable data")
            groups.setdefault(why, []).append(str(item["ticker"]))
        if not groups:
            return None
        left = "; ".join(f"{', '.join(tk)} ({why})" for why, tk in groups.items())
        n, d = rb.get("n_included"), rb.get("n_days")
        if isinstance(n, int) and isinstance(d, int) and not isinstance(n, bool) and n > 0 and d > 0:
            return (f"Measured on {n} holding{'s' if n != 1 else ''} over {d} trading "
                    f"day{'s' if d != 1 else ''}; left out: {left}.")
        return f"Left out of the risk measure: {left}."
    except Exception:
        return None


def factor_tilt(
    held_data: dict,
    weights: dict,
    factor_returns: dict,
    min_overlap_days: int = 20,
) -> dict:
    """
    Directional style-factor exposure via returns-based correlation — NOT a
    regression/beta model. For each held position, Pearson-correlate its
    daily returns against each factor-proxy ETF's daily returns (already
    fetched and passed in as `factor_returns`; this module stays pure/no-I/O
    like correlation_clusters/risk_budget above).

    This is directional and noisy at small portfolio sizes — a 10-20
    position book over a single trailing window will not cleanly separate
    5 factors; treat results as a rough lean, not a precise measurement.
    Realized/historical only — a look backward at how positions have
    actually co-moved with each factor, not a forecast.

    held_data:      {ticker: {"df" or "history": DataFrame with "Close", ...}}
    factor_returns: {factor_label: daily pct-change Close Series}, already
                    computed by the caller (app.py) — no network I/O here.
    weights:        {ticker: weight_pct} — capital weight.
    min_overlap_days: minimum overlapping trading days required before a
                    (ticker, factor) correlation is computed; mirrors the
                    "≥20 overlapping trading days" empirical-correlation
                    minimum already used in risk.py's rate-sensitivity
                    feature. Below this, the cell is None — never a
                    correlation fabricated off too little data.

    Returns:
        {
            "positions": [
                {"ticker", "weight_pct", "correlations": {factor: float|None},
                 "dominant_factor": str|None, "dominant_corr": float|None},
                ...
            ],  # sorted by weight_pct descending
            "portfolio_tilt": {factor_label: float|None, ...},
            "n_included": int,
        }
    Never raises — returns the empty shape on any unusable input/exception.
    """
    _empty = {"positions": [], "portfolio_tilt": {}, "n_included": 0}
    try:
        if not held_data or not factor_returns:
            return _empty

        factor_labels = list(factor_returns.keys())
        # Factor ETF returns come from a raw yf.download() call (app.py) — a
        # DIFFERENT source than held_data's price history (the app's regular
        # provider/orchestrator pipeline), and the two commonly disagree on
        # tz-awareness (same class of bug portfolio.py's own _to_tz_naive
        # exists to fix for exactly this "two series, different providers"
        # situation — see perf_advisor.py's SPY-vs-holdings alignment for the
        # same pattern). Without stripping tz on both sides, the inner join
        # below finds ZERO overlapping timestamps and every correlation comes
        # back None. Normalize once here rather than per-ticker-per-factor.
        factor_returns = {
            label: _to_tz_naive(s) for label, s in factor_returns.items()
            if s is not None
        }

        # ── Per-ticker return series (mirrors risk_budget's extraction) ─────
        ticker_rets: dict[str, pd.Series] = {}
        for ticker, data in held_data.items():
            hist = data.get("df") if data.get("df") is not None else data.get("history")
            if hist is not None and not hist.empty and "Close" in hist.columns:
                rets = _to_tz_naive(hist["Close"].pct_change(fill_method=None).dropna())
                if len(rets) >= 2:
                    ticker_rets[ticker] = rets

        if len(ticker_rets) < 2:
            return _empty

        positions = []
        for ticker, rets in ticker_rets.items():
            correlations: dict = {}
            for label in factor_labels:
                frets = factor_returns.get(label)
                if frets is None or frets.empty:
                    correlations[label] = None
                    continue
                joined = pd.concat([rets, frets], axis=1, join="inner").dropna()
                if len(joined) < min_overlap_days:
                    correlations[label] = None
                    continue
                c = joined.iloc[:, 0].corr(joined.iloc[:, 1])
                correlations[label] = round(float(c), 2) if c == c else None  # NaN guard

            valid = {k: v for k, v in correlations.items() if v is not None}
            if valid:
                dominant_factor = max(valid, key=lambda k: abs(valid[k]))
                dominant_corr = valid[dominant_factor]
            else:
                dominant_factor = None
                dominant_corr = None

            positions.append({
                "ticker": ticker,
                "weight_pct": round(float(weights.get(ticker, 0.0) or 0.0), 1),
                "correlations": correlations,
                "dominant_factor": dominant_factor,
                "dominant_corr": dominant_corr,
            })

        # Drop tickers with zero usable correlations entirely — a row that's
        # blank across every factor isn't a position "included" in this
        # panel, and leaving it in would render an all-blank heatmap row
        # that contradicts the "N of M positions included" caption.
        positions = [
            p for p in positions
            if any(v is not None for v in p["correlations"].values())
        ]
        n_included = len(positions)
        if n_included == 0:
            return _empty

        # ── Portfolio-level tilt per factor — renormalize weights among only ─
        # the tickers with a valid correlation for THAT factor, so a ticker
        # missing one factor's column doesn't silently zero-drag it.
        portfolio_tilt: dict = {}
        for label in factor_labels:
            contributing = [
                (p["weight_pct"], p["correlations"][label])
                for p in positions
                if p["correlations"].get(label) is not None
            ]
            total_w = sum(w for w, _ in contributing)
            if not contributing or total_w <= 0:
                portfolio_tilt[label] = None
                continue
            weighted = sum(w * c for w, c in contributing) / total_w
            portfolio_tilt[label] = round(float(weighted), 2)

        positions.sort(key=lambda p: -p["weight_pct"])

        return {
            "positions": positions,
            "portfolio_tilt": portfolio_tilt,
            "n_included": n_included,
        }
    except Exception:
        return _empty

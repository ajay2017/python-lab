"""Tests for stock_analyzer/portfolio_intelligence.py — the 🧩 Portfolio
Intelligence page's correlation-clustering, risk-budget (Euler decomposition),
and factor-tilt panels. Pure pandas/numpy logic, no I/O. Constants used (from
stock_analyzer/constants.py): CORR_HIGH_PAIRS_THRESHOLD=0.65,
CORR_DANGER_PAIRS_THRESHOLD=0.80. Previously zero test coverage.
"""
import math

import numpy as np
import pandas as pd
import pytest

from stock_analyzer import portfolio
from stock_analyzer import portfolio_intelligence as pi
from stock_analyzer.constants import (
    CORR_HIGH_PAIRS_THRESHOLD, CORR_DANGER_PAIRS_THRESHOLD, DIVERSIFY_WELL_PCT,
)
from stock_analyzer.stress_test import _MIN_STRESS_WINDOW_DAYS

pytestmark = pytest.mark.fast


# ─── correlation_clusters — builders ─────────────────────────────────────────

def _corr_df(tickers, pairs, default=0.10):
    """Square, symmetric, diagonal=1.0 correlation matrix. `pairs` is a list
    of (t1, t2, corr) overrides; every other off-diagonal cell gets
    `default` (kept below CORR_HIGH_PAIRS_THRESHOLD unless overridden)."""
    n = len(tickers)
    df = pd.DataFrame(np.eye(n), index=tickers, columns=tickers)
    for t1 in tickers:
        for t2 in tickers:
            if t1 != t2:
                df.loc[t1, t2] = default
    for t1, t2, c in pairs:
        df.loc[t1, t2] = c
        df.loc[t2, t1] = c
    return df


# ─── correlation_clusters — empty / too-small input ──────────────────────────

def test_correlation_clusters_none_returns_empty_list():
    assert pi.correlation_clusters(None) == []


def test_correlation_clusters_empty_df_returns_empty_list():
    assert pi.correlation_clusters(pd.DataFrame()) == []


def test_correlation_clusters_single_ticker_returns_empty_list():
    df = _corr_df(["A"], [])
    assert pi.correlation_clusters(df) == []


# ─── correlation_clusters — simple pair + boundary ───────────────────────────

def test_correlation_clusters_simple_pair_above_threshold_forms_cluster():
    df = _corr_df(["A", "B"], [("A", "B", 0.70)])
    clusters = pi.correlation_clusters(df)
    assert len(clusters) == 1
    assert clusters[0]["tickers"] == ["A", "B"]
    assert clusters[0]["size"] == 2


def test_correlation_clusters_pair_at_exact_threshold_forms_edge():
    df = _corr_df(["A", "B"], [("A", "B", CORR_HIGH_PAIRS_THRESHOLD)])
    clusters = pi.correlation_clusters(df)
    assert len(clusters) == 1


def test_correlation_clusters_pair_just_below_threshold_no_cluster():
    df = _corr_df(["A", "B"], [("A", "B", CORR_HIGH_PAIRS_THRESHOLD - 0.01)])
    assert pi.correlation_clusters(df) == []


# ─── correlation_clusters — transitivity ─────────────────────────────────────

def test_correlation_clusters_transitive_chain_forms_one_cluster():
    # A-B and B-C flagged, A-C is NOT (0.3, below threshold) -- still one
    # 3-member cluster via connected components, not two separate pairs.
    df = _corr_df(["A", "B", "C"], [("A", "B", 0.70), ("B", "C", 0.70), ("A", "C", 0.30)])
    clusters = pi.correlation_clusters(df)
    assert len(clusters) == 1
    assert clusters[0]["tickers"] == ["A", "B", "C"]
    assert clusters[0]["size"] == 3


# ─── correlation_clusters — singleton exclusion ──────────────────────────────

def test_correlation_clusters_singleton_with_no_correlated_pair_excluded():
    df = _corr_df(["A", "B", "C"], [("A", "B", 0.70)])  # C isolated
    clusters = pi.correlation_clusters(df)
    assert len(clusters) == 1
    all_tickers = clusters[0]["tickers"]
    assert "C" not in all_tickers


# ─── correlation_clusters — danger vs warning tier ───────────────────────────

def test_correlation_clusters_danger_tier_when_pair_at_or_above_danger_threshold():
    df = _corr_df(["A", "B"], [("A", "B", CORR_DANGER_PAIRS_THRESHOLD)])
    clusters = pi.correlation_clusters(df)
    assert clusters[0]["tier"] == "danger"


def test_correlation_clusters_warning_tier_when_below_danger_threshold():
    df = _corr_df(["A", "B"], [("A", "B", CORR_DANGER_PAIRS_THRESHOLD - 0.01)])
    clusters = pi.correlation_clusters(df)
    assert clusters[0]["tier"] == "warning"


def test_correlation_clusters_cluster_flagged_danger_if_any_internal_pair_qualifies():
    # 3-member cluster where only ONE of the 3 internal pairs hits danger --
    # the whole cluster is still tagged danger.
    df = _corr_df(
        ["A", "B", "C"],
        [("A", "B", 0.70), ("B", "C", 0.70), ("A", "C", CORR_DANGER_PAIRS_THRESHOLD)],
    )
    clusters = pi.correlation_clusters(df)
    assert clusters[0]["tier"] == "danger"


# ─── correlation_clusters — avg_internal_corr across ALL internal pairs ──────

def test_correlation_clusters_avg_internal_corr_across_all_pairs_not_just_edges():
    # A-C is NaN (no edge, adjacency skips it), A-B and B-C form the edges.
    # avg_internal_corr should be mean(0.70, 0.70) = 0.70 -- the NaN pair is
    # excluded from the average too, not treated as 0.
    df = _corr_df(["A", "B", "C"], [("A", "B", 0.70), ("B", "C", 0.70)])
    df.loc["A", "C"] = float("nan")
    df.loc["C", "A"] = float("nan")
    clusters = pi.correlation_clusters(df)
    assert len(clusters) == 1
    assert clusters[0]["avg_internal_corr"] == pytest.approx(0.70)


def test_correlation_clusters_nan_cells_do_not_crash_or_form_edge():
    df = _corr_df(["A", "B", "C"], [])
    df.loc["A", "B"] = float("nan")
    df.loc["B", "A"] = float("nan")
    # No usable pairs above threshold anywhere -> no clusters, no crash.
    assert pi.correlation_clusters(df) == []


# ─── correlation_clusters — sort order: with weights vs without ─────────────

def test_correlation_clusters_sort_without_weights_by_size_desc():
    # Cluster1 = {A,B,C} fully connected (avg 0.66), cluster2 = {D,E} pair
    # (avg 0.75). weights=None -> sort by size desc: cluster1 (3) first.
    tickers = ["A", "B", "C", "D", "E"]
    pairs = [("A", "B", 0.66), ("B", "C", 0.66), ("A", "C", 0.66), ("D", "E", 0.75)]
    df = _corr_df(tickers, pairs)
    clusters = pi.correlation_clusters(df, weights=None)
    assert len(clusters) == 2
    assert clusters[0]["size"] == 3
    assert clusters[1]["size"] == 2


def test_correlation_clusters_empty_dict_weights_uses_weights_branch_not_none_branch():
    # Same clusters as above, but weights={} (NOT None) -- combined_weight_pct
    # is 0 for both (tie), so the tiebreak (avg_internal_corr desc) decides:
    # cluster2 (0.75) sorts BEFORE cluster1 (0.66), the opposite order from
    # the weights=None (size-desc) test above.
    tickers = ["A", "B", "C", "D", "E"]
    pairs = [("A", "B", 0.66), ("B", "C", 0.66), ("A", "C", 0.66), ("D", "E", 0.75)]
    df = _corr_df(tickers, pairs)
    clusters = pi.correlation_clusters(df, weights={})
    assert len(clusters) == 2
    assert clusters[0]["tickers"] == ["D", "E"]
    assert clusters[1]["tickers"] == ["A", "B", "C"]


def test_correlation_clusters_sort_with_real_weights_by_combined_weight_desc():
    tickers = ["A", "B", "C", "D", "E"]
    pairs = [("A", "B", 0.66), ("B", "C", 0.66), ("A", "C", 0.66), ("D", "E", 0.75)]
    df = _corr_df(tickers, pairs)
    weights = {"A": 5.0, "B": 5.0, "C": 5.0, "D": 50.0, "E": 50.0}
    clusters = pi.correlation_clusters(df, weights=weights)
    assert clusters[0]["tickers"] == ["D", "E"]
    assert clusters[0]["combined_weight_pct"] == pytest.approx(100.0)
    assert clusters[1]["tickers"] == ["A", "B", "C"]
    assert clusters[1]["combined_weight_pct"] == pytest.approx(15.0)


# ─── correlation_clusters — malformed input never raises ────────────────────

def test_correlation_clusters_malformed_duplicate_index_returns_empty_list():
    # Duplicate "A" index/column labels make corr_df.loc["A","A"] return a
    # DataFrame (not a scalar); float() on it raises -- caught by the outer
    # try/except, returns [] rather than propagating.
    df = pd.DataFrame(
        [[1.0, 1.0, 0.7], [1.0, 1.0, 0.7], [0.7, 0.7, 1.0]],
        index=["A", "A", "B"], columns=["A", "A", "B"],
    )
    assert pi.correlation_clusters(df) == []


# ─── correlation_regime_delta — None-propagation / degenerate input ─────────
# Correlation Under Stress (docs/plans/correlation-under-stress.md).

def test_correlation_regime_delta_none_when_calm_is_none():
    stress = _corr_df(["A", "B"], [("A", "B", 0.90)])
    assert pi.correlation_regime_delta(None, stress, n_window_days=25) is None


def test_correlation_regime_delta_none_when_stress_is_none():
    calm = _corr_df(["A", "B"], [])
    assert pi.correlation_regime_delta(calm, None, n_window_days=25) is None


def test_correlation_regime_delta_degenerate_intersection_returns_empty_payload_no_raise():
    calm = _corr_df(["A", "B", "C"], [])
    stress = _corr_df(["A", "X"], [])   # only "A" overlaps calm -> intersection size 1
    result = pi.correlation_regime_delta(calm, stress, n_window_days=25)
    assert result is not None
    assert result["avg_calm"] is None
    assert result["avg_stress"] is None
    assert result["newly_converged"] == []
    assert result["stress_clusters"] == []
    assert result["coverage"] == {"included": 1, "excluded": 2, "total": 3}


# ─── correlation_regime_delta — intersection integrity ───────────────────────

def test_correlation_regime_delta_averages_and_deltas_only_over_common_tickers():
    # calm covers A,B,C,D; stress only covers A,B,C (D didn't trade through
    # the stress window, e.g. IPO after it started). If D's calm pairs
    # leaked into the average/newly_converged, avg_calm and the flagged
    # pairs below would be wrong.
    calm = _corr_df(
        ["A", "B", "C", "D"],
        [("A", "B", 0.10), ("A", "C", 0.10), ("B", "C", 0.10),
         ("A", "D", 0.99), ("B", "D", 0.99), ("C", "D", 0.99)],
    )
    stress = _corr_df(["A", "B", "C"], [("A", "B", 0.80), ("A", "C", 0.80), ("B", "C", 0.80)])
    result = pi.correlation_regime_delta(calm, stress, n_window_days=25)
    assert result["avg_calm"] == pytest.approx(0.10, abs=1e-6)
    assert result["avg_stress"] == pytest.approx(0.80, abs=1e-6)
    assert result["coverage"] == {"included": 3, "excluded": 1, "total": 4}
    pairs = {(c["a"], c["b"]) for c in result["newly_converged"]}
    assert not any("D" in (a, b) for a, b in pairs)   # D can't appear -- excluded from stress


# ─── correlation_regime_delta — "newly converged" boundary, exact ───────────

def test_correlation_regime_delta_newly_converged_flagged_at_exact_threshold():
    calm = _corr_df(["A", "B"], [("A", "B", CORR_HIGH_PAIRS_THRESHOLD - 0.20)])
    stress = _corr_df(["A", "B"], [("A", "B", CORR_HIGH_PAIRS_THRESHOLD)])
    result = pi.correlation_regime_delta(calm, stress, n_window_days=25)
    assert len(result["newly_converged"]) == 1
    assert result["newly_converged"][0]["stress"] == pytest.approx(CORR_HIGH_PAIRS_THRESHOLD)


def test_correlation_regime_delta_newly_converged_not_flagged_just_below_threshold():
    calm = _corr_df(["A", "B"], [("A", "B", CORR_HIGH_PAIRS_THRESHOLD - 0.20)])
    stress = _corr_df(["A", "B"], [("A", "B", CORR_HIGH_PAIRS_THRESHOLD - 0.001)])
    result = pi.correlation_regime_delta(calm, stress, n_window_days=25)
    assert result["newly_converged"] == []


def test_correlation_regime_delta_newly_converged_not_flagged_when_already_correlated_in_calm():
    # calm already at/above threshold -- not "newly" converged, even if
    # stress is also high.
    calm = _corr_df(["A", "B"], [("A", "B", CORR_HIGH_PAIRS_THRESHOLD)])
    stress = _corr_df(["A", "B"], [("A", "B", 0.90)])
    result = pi.correlation_regime_delta(calm, stress, n_window_days=25)
    assert result["newly_converged"] == []


def test_correlation_regime_delta_newly_converged_sorted_by_delta_descending():
    calm = _corr_df(["A", "B", "C"], [("A", "B", 0.10), ("A", "C", 0.30), ("B", "C", 0.20)])
    stress = _corr_df(["A", "B", "C"], [("A", "B", 0.90), ("A", "C", 0.70), ("B", "C", 0.80)])
    result = pi.correlation_regime_delta(calm, stress, n_window_days=25)
    deltas = [c["delta"] for c in result["newly_converged"]]
    assert deltas == sorted(deltas, reverse=True)


# ─── correlation_regime_delta — min-window boundary, exact ───────────────────

def test_correlation_regime_delta_too_short_false_at_exact_floor():
    calm = _corr_df(["A", "B"], [("A", "B", 0.10)])
    stress = _corr_df(["A", "B"], [("A", "B", 0.90)])
    result = pi.correlation_regime_delta(calm, stress, n_window_days=_MIN_STRESS_WINDOW_DAYS)
    assert result["too_short"] is False


def test_correlation_regime_delta_too_short_true_one_below_floor():
    calm = _corr_df(["A", "B"], [("A", "B", 0.10)])
    stress = _corr_df(["A", "B"], [("A", "B", 0.90)])
    result = pi.correlation_regime_delta(calm, stress, n_window_days=_MIN_STRESS_WINDOW_DAYS - 1)
    assert result["too_short"] is True


def test_correlation_regime_delta_too_short_defaults_true_when_n_window_days_not_supplied():
    calm = _corr_df(["A", "B"], [("A", "B", 0.10)])
    stress = _corr_df(["A", "B"], [("A", "B", 0.90)])
    result = pi.correlation_regime_delta(calm, stress)   # n_window_days omitted
    assert result["too_short"] is True


def test_correlation_regime_delta_still_computes_newly_converged_when_too_short():
    # Pure function -- newly_converged is still computed even when too_short
    # is True; the UI layer (not this function) decides whether to withhold
    # it from display.
    calm = _corr_df(["A", "B"], [("A", "B", 0.10)])
    stress = _corr_df(["A", "B"], [("A", "B", 0.90)])
    result = pi.correlation_regime_delta(calm, stress, n_window_days=5)
    assert result["too_short"] is True
    assert len(result["newly_converged"]) == 1


# ─── correlation_regime_delta — purity regression guard ─────────────────────

def test_correlation_regime_delta_purity_calm_matrix_and_own_clusters_unchanged():
    calm = _corr_df(["A", "B", "C"], [("A", "B", 0.10), ("A", "C", 0.10), ("B", "C", 0.10)])
    stress = _corr_df(["A", "B", "C"], [("A", "B", 0.90), ("A", "C", 0.90), ("B", "C", 0.90)])
    calm_before = calm.copy()
    calm_clusters_before = pi.correlation_clusters(calm)   # all-0.10 -> no cluster

    result = pi.correlation_regime_delta(calm, stress, n_window_days=25)

    pd.testing.assert_frame_equal(calm, calm_before)
    assert pi.correlation_clusters(calm) == calm_clusters_before
    # Confirms the SECOND correlation_clusters() call (on the stress matrix,
    # inside correlation_regime_delta) actually ran and found the stress-only cluster.
    assert result["stress_clusters"] != []
    assert result["stress_clusters"][0]["tickers"] == ["A", "B", "C"]


def test_correlation_regime_delta_nan_stress_cell_excluded_from_average_and_convergence():
    """A NaN correlation cell (e.g. a zero-variance/constant-price ticker
    during the stress window) must be skipped by BOTH _off_diag_mean and the
    newly_converged loop — never enter an average, never get spuriously
    flagged as 'converged'. This is the exact NaN-vs-None bug class that hit
    the Engine Track Record feature earlier the same day (a NaN silently
    passing an `is not None`-only guard and poisoning a mean) — code-reviewed
    as correct here, this test locks the boundary rather than leaving it as
    reasoning only."""
    calm = _corr_df(["A", "B", "C"],
                     [("A", "B", 0.10), ("A", "C", 0.10), ("B", "C", 0.10)])
    stress = _corr_df(["A", "B", "C"],
                       [("A", "B", 0.50), ("A", "C", 0.90), ("B", "C", 0.90)])
    # Simulate a zero-variance ticker pair producing a NaN correlation cell
    # during the stress window (pandas .corr() does this for a constant
    # price series) -- overwrite AFTER construction since _corr_df only
    # accepts numeric overrides.
    stress.loc["A", "B"] = np.nan
    stress.loc["B", "A"] = np.nan

    result = pi.correlation_regime_delta(calm, stress, n_window_days=25)

    # avg_stress must be the mean of ONLY the two non-NaN pairs (0.90, 0.90),
    # never contaminated by the NaN A-B cell -- a single NaN in a naive
    # mean would poison the whole average to NaN.
    assert result["avg_stress"] == pytest.approx(0.90)
    assert not np.isnan(result["avg_stress"])

    # A-B is calm=0.10 (below threshold) but stress=NaN -- it must NOT be
    # flagged as "newly converged" just because calm was low. Only the two
    # genuinely-converged, non-NaN pairs should appear.
    converged_pairs = {frozenset((c["a"], c["b"])) for c in result["newly_converged"]}
    assert frozenset(("A", "B")) not in converged_pairs
    assert frozenset(("A", "C")) in converged_pairs
    assert frozenset(("B", "C")) in converged_pairs
    assert len(result["newly_converged"]) == 2


def test_correlation_regime_delta_weights_threaded_into_stress_clusters():
    calm = _corr_df(["A", "B"], [("A", "B", 0.10)])
    stress = _corr_df(["A", "B"], [("A", "B", 0.90)])
    weights = {"A": 30.0, "B": 20.0}
    result = pi.correlation_regime_delta(calm, stress, weights, n_window_days=25)
    assert result["stress_clusters"][0]["combined_weight_pct"] == pytest.approx(50.0)


# ─── risk_budget — builders ──────────────────────────────────────────────────

def _price_series(seed, n=60, start=100.0, drift=0.0005, vol=0.02):
    rng = np.random.default_rng(seed)
    rets = rng.normal(drift, vol, n)
    prices = start * np.cumprod(1 + rets)
    idx = pd.bdate_range("2024-01-02", periods=n)
    return pd.Series(prices, index=idx)


def _held_data(tickers_vols):
    """tickers_vols: {ticker: (seed, vol)}"""
    return {
        t: {"df": pd.DataFrame({"Close": _price_series(seed, vol=vol)})}
        for t, (seed, vol) in tickers_vols.items()
    }


# ─── risk_budget — empty / undersized input ──────────────────────────────────

def test_risk_budget_empty_held_data_returns_empty_shape():
    result = pi.risk_budget({}, {})
    # R7 C4: the empty shape keeps its three keys and gains `left_out` / `n_days`.
    assert result == {"positions": [], "portfolio_vol_annualized_pct": None, "n_included": 0,
                      "left_out": [], "n_days": 0}


def test_risk_budget_single_usable_ticker_returns_empty_shape():
    held = _held_data({"A": (1, 0.02)})
    result = pi.risk_budget(held, {"A": 100.0})
    assert result["positions"] == []
    assert result["n_included"] == 0


# ─── risk_budget — Euler decomposition math ──────────────────────────────────

def test_risk_budget_risk_pct_sums_to_approximately_100():
    held = _held_data({"A": (1, 0.02), "B": (2, 0.02), "C": (3, 0.04)})
    weights = {"A": 40.0, "B": 30.0, "C": 30.0}
    result = pi.risk_budget(held, weights, trading_days=252)
    assert result["n_included"] == 3
    total = sum(p["risk_pct"] for p in result["positions"])
    assert total == pytest.approx(100.0, abs=1.0)


def test_risk_budget_vol_annualized_uses_sqrt_trading_days_scaling():
    held = _held_data({"A": (1, 0.02), "B": (2, 0.02)})
    weights = {"A": 50.0, "B": 50.0}
    result = pi.risk_budget(held, weights, trading_days=252)

    # Recompute the aligned per-ticker vol the same way the function does,
    # to confirm the sqrt(trading_days) annualization is actually applied.
    prices = pd.DataFrame({
        "A": held["A"]["df"]["Close"], "B": held["B"]["df"]["Close"],
    }).dropna()
    returns = prices.pct_change().dropna()
    expected_vol_a = round(float(returns["A"].std() * (252 ** 0.5) * 100), 1)

    posA = next(p for p in result["positions"] if p["ticker"] == "A")
    assert posA["vol_annualized_pct"] == pytest.approx(expected_vol_a)


def test_risk_budget_risk_to_weight_ratio_none_when_weight_exactly_zero():
    held = _held_data({"A": (1, 0.02), "B": (2, 0.02), "D": (4, 0.03)})
    weights = {"A": 60.0, "B": 40.0, "D": 0.0}
    result = pi.risk_budget(held, weights, trading_days=252)
    posD = next(p for p in result["positions"] if p["ticker"] == "D")
    assert posD["weight_pct"] == 0.0
    assert posD["risk_to_weight_ratio"] is None


def test_risk_budget_sort_order_descending_by_risk_pct():
    held = _held_data({"A": (1, 0.01), "B": (2, 0.05), "C": (3, 0.03)})
    weights = {"A": 33.0, "B": 34.0, "C": 33.0}
    result = pi.risk_budget(held, weights, trading_days=252)
    risk_pcts = [p["risk_pct"] for p in result["positions"]]
    assert risk_pcts == sorted(risk_pcts, reverse=True)


def test_risk_budget_ticker_absent_from_weights_defaults_to_zero_no_crash():
    held = _held_data({"A": (1, 0.02), "B": (2, 0.02), "C": (3, 0.03)})
    weights = {"A": 50.0, "B": 50.0}  # C is absent
    result = pi.risk_budget(held, weights, trading_days=252)
    assert result["n_included"] == 3
    posC = next(p for p in result["positions"] if p["ticker"] == "C")
    assert posC["weight_pct"] == 0.0


# ─── factor_tilt — builders ──────────────────────────────────────────────────

def _close_series_from_returns(returns, first_date):
    """Build a Close price Series whose pct_change() reproduces `returns`
    exactly, with the return-row index starting at `first_date` (i.e. Close
    has one extra leading row one business day earlier)."""
    idx = pd.bdate_range(first_date, periods=len(returns))
    prepend = idx[0] - pd.tseries.offsets.BDay(1)
    full_idx = pd.DatetimeIndex([prepend]).append(idx)
    prices = 100.0 * np.cumprod(1 + np.concatenate([[0.0], returns]))
    return pd.Series(prices, index=full_idx)


# ─── factor_tilt — empty input ────────────────────────────────────────────────

def test_factor_tilt_empty_held_data_returns_empty_shape():
    result = pi.factor_tilt({}, {}, {"F": pd.Series([0.01, 0.02])})
    assert result == {"positions": [], "portfolio_tilt": {}, "n_included": 0}


def test_factor_tilt_empty_factor_returns_returns_empty_shape():
    held = {"A": {"df": pd.DataFrame({"Close": [100.0, 101.0, 102.0]})}}
    result = pi.factor_tilt(held, {"A": 100.0}, {})
    assert result == {"positions": [], "portfolio_tilt": {}, "n_included": 0}


# ─── factor_tilt — min_overlap_days boundary ─────────────────────────────────

def test_factor_tilt_overlap_one_below_minimum_excluded():
    rA = np.linspace(0.001, 0.02, 25)
    close_a = _close_series_from_returns(rA, "2024-01-02")
    close_b = _close_series_from_returns(rA, "2024-01-02")  # filler, kept in output
    factor_idx = pd.bdate_range("2024-01-02", periods=19)  # 19 < 20 min_overlap
    factor_f = pd.Series(np.linspace(-0.01, 0.01, 19), index=factor_idx)
    # A second factor with FULL overlap so position A isn't dropped entirely
    # (a position with zero usable correlations across every factor gets
    # dropped from the output, which would make this boundary unobservable).
    factor_g = pd.Series(rA, index=pd.bdate_range("2024-01-02", periods=25))

    held = {"A": {"df": pd.DataFrame({"Close": close_a})},
            "B": {"df": pd.DataFrame({"Close": close_b})}}
    result = pi.factor_tilt(
        held, {"A": 60.0, "B": 40.0}, {"F": factor_f, "G": factor_g}, min_overlap_days=20
    )
    posA = next(p for p in result["positions"] if p["ticker"] == "A")
    assert posA["correlations"]["F"] is None
    assert posA["correlations"]["G"] is not None


def test_factor_tilt_overlap_exactly_at_minimum_included():
    rA = np.linspace(0.001, 0.02, 25)
    close_a = _close_series_from_returns(rA, "2024-01-02")
    close_b = _close_series_from_returns(rA, "2024-01-02")
    factor_idx = pd.bdate_range("2024-01-02", periods=20)  # exactly 20
    factor_f = pd.Series(np.linspace(-0.01, 0.01, 20), index=factor_idx)

    held = {"A": {"df": pd.DataFrame({"Close": close_a})},
            "B": {"df": pd.DataFrame({"Close": close_b})}}
    result = pi.factor_tilt(held, {"A": 60.0, "B": 40.0}, {"F": factor_f}, min_overlap_days=20)
    posA = next(p for p in result["positions"] if p["ticker"] == "A")
    assert posA["correlations"]["F"] is not None


# ─── factor_tilt — dominant_factor picks largest ABSOLUTE correlation ────────
# — plus portfolio_tilt renormalization among only the valid-correlation subset

def _dominant_and_renorm_fixture():
    idx_a = pd.bdate_range("2024-01-02", periods=25)
    idx_b = pd.bdate_range("2024-04-01", periods=25)  # disjoint from idx_a

    rA = np.linspace(0.001, 0.02, 25)
    rB = np.linspace(-0.01, 0.015, 25)
    factor_a = pd.Series(rA, index=idx_a)
    factor_b = pd.Series(rB, index=idx_b)

    # POS1: only overlaps factor A's dates. returns = 2*rA -> corr(A) = +1.0.
    # No data at all on idx_b -> corr(B) = None (zero overlap).
    close1 = _close_series_from_returns(2 * rA, "2024-01-02")

    # POS2: overlaps BOTH factor date ranges (idx_a then idx_b back-to-back).
    # returns over idx_a = -1*rA -> corr(A) = -1.0 (strong negative).
    # returns over idx_b = a distinct, non-scalar-multiple pattern -> some
    # correlation with |corr| < 1.0 (weaker than A's).
    r2b = np.sin(np.linspace(0, 3.0, 25)) * 0.01
    returns2 = np.concatenate([-1 * rA, r2b])
    idx2 = idx_a.append(idx_b)
    prepend = idx2[0] - pd.tseries.offsets.BDay(1)
    full_idx2 = pd.DatetimeIndex([prepend]).append(idx2)
    prices2 = 100.0 * np.cumprod(1 + np.concatenate([[0.0], returns2]))
    close2 = pd.Series(prices2, index=full_idx2)

    held = {
        "POS1": {"df": pd.DataFrame({"Close": close1})},
        "POS2": {"df": pd.DataFrame({"Close": close2})},
    }
    weights = {"POS1": 60.0, "POS2": 40.0}
    factor_returns = {"A": factor_a, "B": factor_b}
    return held, weights, factor_returns


def test_factor_tilt_dominant_factor_picks_strong_negative_over_weak_positive():
    held, weights, factor_returns = _dominant_and_renorm_fixture()
    result = pi.factor_tilt(held, weights, factor_returns, min_overlap_days=20)

    pos2 = next(p for p in result["positions"] if p["ticker"] == "POS2")
    assert pos2["correlations"]["A"] == pytest.approx(-1.0, abs=0.01)
    assert abs(pos2["correlations"]["B"]) < 0.99
    assert pos2["dominant_factor"] == "A"
    assert pos2["dominant_corr"] == pytest.approx(-1.0, abs=0.01)


def test_factor_tilt_position_lacking_one_factor_dropped_from_that_factors_tilt_math():
    held, weights, factor_returns = _dominant_and_renorm_fixture()
    result = pi.factor_tilt(held, weights, factor_returns, min_overlap_days=20)

    pos1 = next(p for p in result["positions"] if p["ticker"] == "POS1")
    pos2 = next(p for p in result["positions"] if p["ticker"] == "POS2")
    assert pos1["correlations"]["B"] is None  # zero overlap -> dropped for B

    # Factor A: both positions contribute -> weighted avg of +1.0 (w=60) and
    # -1.0 (w=40) == (60 - 40) / 100 == 0.2.
    assert result["portfolio_tilt"]["A"] == pytest.approx(0.2, abs=0.02)

    # Factor B: ONLY POS2 has a valid correlation -- portfolio_tilt["B"] must
    # equal POS2's own correlation exactly (not diluted by POS1's implicit
    # absence, which would otherwise drag it toward 0).
    assert result["portfolio_tilt"]["B"] == pytest.approx(pos2["correlations"]["B"], abs=1e-9)


def test_factor_tilt_sort_order_by_weight_pct_desc():
    held, weights, factor_returns = _dominant_and_renorm_fixture()
    result = pi.factor_tilt(held, weights, factor_returns, min_overlap_days=20)
    assert result["positions"][0]["ticker"] == "POS1"  # weight 60
    assert result["positions"][1]["ticker"] == "POS2"  # weight 40


# ─── factor_tilt — position with ALL-None correlations dropped ──────────────

def test_factor_tilt_position_with_zero_overlap_on_every_factor_is_dropped():
    held, weights, factor_returns = _dominant_and_renorm_fixture()
    # POS3 lives entirely outside both factors' date ranges.
    idx3 = pd.bdate_range("2025-01-02", periods=25)
    r3 = np.linspace(0.002, 0.01, 25)
    close3 = _close_series_from_returns(r3, "2025-01-02")
    held["POS3"] = {"df": pd.DataFrame({"Close": close3})}
    weights["POS3"] = 10.0

    result = pi.factor_tilt(held, weights, factor_returns, min_overlap_days=20)
    tickers_out = [p["ticker"] for p in result["positions"]]
    assert "POS3" not in tickers_out
    assert result["n_included"] == 2


def test_factor_tilt_all_positions_dropped_returns_empty_shape():
    idx_a = pd.bdate_range("2024-01-02", periods=25)
    factor_a = pd.Series(np.linspace(0.001, 0.02, 25), index=idx_a)

    # Both tickers live entirely outside factor A's date range.
    idx_x = pd.bdate_range("2025-06-01", periods=25)
    close_x = _close_series_from_returns(np.linspace(0.001, 0.01, 25), "2025-06-01")
    close_y = _close_series_from_returns(np.linspace(0.002, 0.015, 25), "2025-06-01")

    held = {"X": {"df": pd.DataFrame({"Close": close_x})},
            "Y": {"df": pd.DataFrame({"Close": close_y})}}
    result = pi.factor_tilt(held, {"X": 50.0, "Y": 50.0}, {"A": factor_a}, min_overlap_days=20)
    assert result == {"positions": [], "portfolio_tilt": {}, "n_included": 0}


# ── correlation_coverage: how much data is behind the correlation matrix ──────
# Added 2026-08-21 after a live reading showed avg portfolio correlation 0.12 on
# a tech-heavy 18-name book while flagging CRM×SAP at 0.77 — a pattern that
# could mean either "genuinely uncorrelated" or "matrix computed on a handful of
# rows". `correlation_matrix` uses LISTWISE deletion across every ticker, so one
# short history silently governs the whole book, and nothing surfaced it. These
# pin the diagnostic that makes the sample size visible.

def _hist(n, start=100.0, step=1.0, first="2026-01-05"):
    """n daily bars on business days from `first`. Date-indexed like every real
    provider frame: a bare RangeIndex reads as ONE session (every stamp is
    1970-01-01 plus a few nanoseconds), which the session-dated correlation
    builder (corr_window, CorrYoung C1) rightly treats as one close."""
    return pd.DataFrame(
        {"Close": [start + step * i for i in range(n)]},
        index=pd.bdate_range(first, periods=n),
    )


def _hist_ending(n, end, start=100.0, step=1.0):
    """n daily bars on business days, the last one on `end`."""
    return pd.DataFrame(
        {"Close": [start + step * i for i in range(n)]},
        index=pd.bdate_range(end=end, periods=n),
    )


def test_correlation_coverage_reports_the_listwise_intersection():
    held = {"AAA": {"df": _hist(50)}, "BBB": {"df": _hist(50)}}
    cov = portfolio.correlation_coverage(held)
    assert cov["n_tickers"] == 2
    assert cov["n_obs"] == 49          # 50 rows − 1 for pct_change
    assert cov["shortest_len"] == 50
    assert cov["longest_len"] == 50


def test_correlation_coverage_names_the_ticker_pinning_the_sample():
    """The holding that shares the fewest days with the others sets n_obs — the
    whole point of the diagnostic. Since CorrYoung C1 a holding under 20 returns
    is left out (see test_corr_window.py), so the pinning name here is a COUNTED
    one (30 bars) that overlaps the others on only 8 sessions (rewritten from an
    8-bar name that used to pin every pair)."""
    aaa, bbb = _hist(120), _hist(120)
    zzz = _hist_ending(30, aaa.index[7], start=100.0, step=1.0)   # shares AAA's first 8 sessions
    held = {"AAA": {"df": aaa}, "BBB": {"df": bbb}, "ZZZ": {"df": zzz}}
    cov = portfolio.correlation_coverage(held)
    assert cov["shortest_ticker"] == "ZZZ"
    assert cov["shortest_len"] == 30
    assert cov["longest_len"] == 120
    # The pair with the fewest shared days — NOT the longest history — is what n_obs reports.
    assert cov["n_obs"] == 7
    assert cov["n_obs"] < portfolio.CORR_MIN_OBS_TRUSTED
    # ...while the pair of long histories keeps its whole window (no listwise cut).
    assert cov["n_obs_max"] == 119


def test_correlation_coverage_matches_the_matrix_it_describes():
    """Coverage must describe the SAME inputs correlation_matrix used.

    Both read `_close_series_map`, so a ticker excluded from the matrix (no
    Close column) must also be excluded from the count — otherwise the caption
    would claim more data than the correlations actually had.
    """
    held = {
        "AAA": {"df": _hist(40)},
        "BBB": {"df": _hist(40, start=50.0, step=-0.3)},
        "NOCLOSE": {"df": pd.DataFrame({"Open": [1.0, 2.0, 3.0]})},
    }
    corr = portfolio.correlation_matrix(held)
    cov = portfolio.correlation_coverage(held)
    assert "NOCLOSE" not in corr.columns
    assert cov["n_tickers"] == len(corr.columns) == 2
    assert cov["n_obs"] == 39


def test_correlation_coverage_is_none_when_no_matrix_can_be_built():
    """Same condition under which correlation_matrix returns an empty frame."""
    for held in ({}, {"AAA": {"df": _hist(30)}}, {"AAA": {"df": None}, "BBB": {"df": None}}):
        assert portfolio.correlation_coverage(held) is None
        assert portfolio.correlation_matrix(held).empty


def test_correlation_coverage_handles_non_overlapping_indexes():
    """Disjoint date indexes ⇒ empty intersection, reported as 0 not crashed."""
    a = pd.DataFrame({"Close": [1.0, 2.0, 3.0]}, index=pd.date_range("2026-01-01", periods=3))
    b = pd.DataFrame({"Close": [1.0, 2.0, 3.0]}, index=pd.date_range("2026-06-01", periods=3))
    cov = portfolio.correlation_coverage({"AAA": {"df": a}, "BBB": {"df": b}})
    assert cov is not None
    assert cov["n_obs"] == 0
    assert cov["n_obs"] < portfolio.CORR_MIN_OBS_TRUSTED


def test_correlation_coverage_interior_nan_costs_exactly_one_row():
    """Listwise deletion removes the NaN row BEFORE pct_change.

    So frame-dropna and pct_change-dropna never differ by more than the single
    leading bar — which is the assumption `n_obs = len(prices) - 1` rests on.
    Pinned because the caption's whole purpose is stating the right number.
    """
    a = _hist(30)
    b = _hist(30, start=70.0, step=0.5)
    b.iloc[10, 0] = float("nan")           # interior gap in one ticker only
    held = {"AAA": {"df": a}, "BBB": {"df": b}}
    cov = portfolio.correlation_coverage(held)
    # 30 rows, one dropped listwise for the NaN, one more for pct_change.
    assert cov["n_obs"] == 28
    # And it agrees with the matrix's own effective sample.
    prices = pd.DataFrame({"AAA": a["Close"], "BBB": b["Close"]}).dropna()
    assert cov["n_obs"] == len(prices.pct_change().dropna())


# ── correlation_unchecked: which HELD tickers never entered the matrix ───────
# Disclosure-only G-25/G-26 follow-on (docs/plans/pair-add-gate.md). The
# defect: _close_series_map silently drops any held ticker whose price
# history is None/empty/lacks a Close column, so that ticker never becomes a
# corr_df column — a priced partner's pairing to it can then never be
# detected, and its add-to-winner suggestion proceeds uncaptioned. These pin
# the diagnostic end to end through the REAL correlation_matrix, not a
# hand-built corr_df, so the independent variable is always "B dropped from
# held_data", never two unrelated fixtures.

def test_correlation_unchecked_all_priced_is_empty_list():
    held = {"AAA": {"df": _hist(40)}, "BBB": {"df": _hist(40)}, "CCC": {"df": _hist(40)}}
    corr = portfolio.correlation_matrix(held)
    assert portfolio.correlation_unchecked(corr, ["AAA", "BBB", "CCC"]) == []


def test_correlation_unchecked_detects_ticker_dropped_from_held_data():
    """Independent-variable test: SAME fixture as the all-priced case above,
    with only B removed from held_data (held_tickers unchanged) — B drops out
    of corr_df's columns and must be reported."""
    held = {"AAA": {"df": _hist(40)}, "CCC": {"df": _hist(40)}}  # BBB removed
    corr = portfolio.correlation_matrix(held)
    assert portfolio.correlation_unchecked(corr, ["AAA", "BBB", "CCC"]) == ["BBB"]


@pytest.mark.parametrize("bad_df", [
    None,
    pd.DataFrame(),
    pd.DataFrame({"Open": [1.0, 2.0, 3.0]}),   # no Close column
])
def test_correlation_unchecked_parametrized_unpriceable_b(bad_df):
    held = {"AAA": {"df": _hist(40)}, "BBB": {"df": bad_df}, "CCC": {"df": _hist(40)}}
    corr = portfolio.correlation_matrix(held)
    assert portfolio.correlation_unchecked(corr, ["AAA", "BBB", "CCC"]) == ["BBB"]


def test_correlation_unchecked_none_on_empty_or_none_corr_df():
    assert portfolio.correlation_unchecked(None, ["AAA", "BBB"]) is None
    assert portfolio.correlation_unchecked(pd.DataFrame(), ["AAA", "BBB"]) is None


def test_correlation_unchecked_none_on_held_tickers_none():
    df = _corr_df(["AAA", "BBB"], [("AAA", "BBB", 0.5)])
    assert portfolio.correlation_unchecked(df, None) is None


def test_correlation_unchecked_empty_held_tickers_is_none_not_empty_list():
    # Commit 1 of 3 (correlation_claim_verified, docs/plans/...): an empty
    # NORMALIZED held set while corr_df has columns now reads as None
    # ("couldn't check" -- held_tickers itself wasn't usefully provided),
    # not [] ("checked, every held ticker present") -- the prior behaviour
    # would have let the empty-held-set case vacuously pass
    # correlation_claim_verified's persistence gate. held_tickers=None still
    # reads as None too (test below), so both "wasn't given" and "given but
    # empty" now agree.
    df = _corr_df(["AAA", "BBB"], [("AAA", "BBB", 0.5)])
    assert portfolio.correlation_unchecked(df, []) is None


def test_correlation_unchecked_blank_only_held_tickers_is_none():
    # All-whitespace/blank entries normalize to the same empty set as [].
    df = _corr_df(["AAA", "BBB"], [("AAA", "BBB", 0.5)])
    assert portfolio.correlation_unchecked(df, ["", "   "]) is None


def test_correlation_unchecked_normalizes_lowercase_duplicates_and_blanks():
    df = _corr_df(["AAA", "BBB"], [("AAA", "BBB", 0.5)])
    result = portfolio.correlation_unchecked(df, ["aaa", "AAA", "ccc", "", "  ", "CCC"])
    assert result == ["CCC"]


def test_correlation_unchecked_ignores_matrix_ticker_not_held():
    # DDD is a matrix column but not a held ticker — never reported.
    df = _corr_df(["AAA", "BBB", "DDD"], [("AAA", "BBB", 0.5), ("AAA", "DDD", 0.3)])
    assert portfolio.correlation_unchecked(df, ["AAA", "BBB"]) == []


def test_correlation_unchecked_output_is_sorted():
    df = _corr_df(["AAA"], [])  # ZZZ/MMM never in the matrix
    result = portfolio.correlation_unchecked(df, ["ZZZ", "AAA", "MMM"])
    assert result == ["MMM", "ZZZ"]


def test_correlation_unchecked_never_raises_on_malformed_held_tickers():
    # A non-iterable held_tickers must degrade to None (couldn't check), never
    # raise — the try/except is the whole point of this guarantee.
    df = _corr_df(["AAA", "BBB"], [("AAA", "BBB", 0.5)])
    assert portfolio.correlation_unchecked(df, object()) is None


# ── correlation_claim_verified: is a correlation reading trustworthy enough ──
# ── to PERSIST (vs merely disclose on screen)? ───────────────────────────────
# Commit 1 of 3, docs/plans/state-of-portfolio-standing-thesis.md follow-on.
# "Screens disclose, records withhold" — deliberately stricter than F-290's
# on-screen `correlation_unchecked` disclosure. Each pair below varies exactly
# ONE input and asserts the control's actual value, not merely that the two
# differ (this project has twice shipped a vacuous test of that shape).

def test_correlation_claim_verified_p1_fully_covered_sample_is_true():
    assert portfolio.correlation_claim_verified([], {"n_obs": 125}) is True


def test_correlation_claim_verified_p2_missing_ticker_is_false():
    assert portfolio.correlation_claim_verified(["CCC"], {"n_obs": 125}) is False


def test_correlation_claim_verified_p3_none_corr_unchecked_is_false():
    """The test that kills a `not x` implementation: `not None` is True, so a
    buggy `not corr_unchecked` would wrongly read "couldn't check" as
    verified. Coverage is otherwise perfectly fine here -- only the
    couldn't-check sentinel is under test."""
    assert portfolio.correlation_claim_verified(None, {"n_obs": 125}) is False


def test_correlation_claim_verified_p4_container_type_variants():
    assert portfolio.correlation_claim_verified((), {"n_obs": 125}) is True
    for bad in ("", {}, 0, set()):
        assert portfolio.correlation_claim_verified(bad, {"n_obs": 125}) is False


def test_correlation_claim_verified_p5_n_obs_boundary():
    floor = portfolio.CORR_MIN_OBS_TRUSTED
    assert portfolio.correlation_claim_verified([], {"n_obs": floor}) is True
    assert portfolio.correlation_claim_verified([], {"n_obs": floor - 1}) is False


@pytest.mark.parametrize("bad_coverage", [
    None,
    {},
    {"n_obs": None},
    {"n_obs": "125"},
    {"n_obs": True},
    {"n_obs": math.nan},
])
def test_correlation_claim_verified_p6_malformed_coverage_is_false_never_raises(bad_coverage):
    assert portfolio.correlation_claim_verified([], bad_coverage) is False


@pytest.mark.parametrize("bad_n_obs", [True, "125"])
def test_correlation_claim_verified_p6b_type_guards_are_load_bearing(
    monkeypatch, bad_n_obs
):
    """The bool/str guards must be what rejects these, not the floor.

    Opus review 2026-10-09 caught the P6 cases above proving nothing: with the
    real floor at 20, `True` equals 1 and is already below it, and `"125" >= 20`
    raises a TypeError the function's own except already swallows. Deleting
    `isinstance(n_obs, bool)` or the int check leaves P6 passing, so neither
    guard was actually tested.

    Dropping the floor to 1 removes that cover: `True` (==1) now CLEARS the
    floor, so only the bool guard can reject it, and a str that would compare
    successfully is still rejected only by the int check. Mutation-verified:
    removing either guard fails this test while leaving P6 green.
    """
    monkeypatch.setattr(portfolio, "CORR_MIN_OBS_TRUSTED", 1)
    # Control: the floor really is permissive now, so a pass here is the
    # guard doing the work rather than the threshold.
    assert portfolio.correlation_claim_verified([], {"n_obs": 1}) is True
    assert portfolio.correlation_claim_verified([], {"n_obs": bad_n_obs}) is False


def test_correlation_claim_verified_p7_end_to_end_thin_partner_hazard():
    """Reproduces the real hazard in the venv, through the REAL
    correlation_matrix/correlation_coverage/diversification_score/
    correlation_unchecked chain (not a hand-built corr_df): AAA/BBB at 60
    bars, CCC a COUNTED 25-bar name that shares exactly one session with them
    (rewritten for CorrYoung C1: a 1-bar CCC is now left out and named by
    correlation_unchecked, so the hazard shape is a counted partner with no
    shared returns). CCC is a matrix column, so correlation_unchecked reports []
    (nothing MISSING) even though its pairs have ZERO shared returns -- a
    coverage-only guard would NOT catch this; the sample floor (n_obs = the
    fewest shared returns behind any pair) is required. Pins that the predicate
    refuses it and that CCC's NaN pairs are skipped, never scored as 0."""
    aaa = _hist(60)
    held = {"AAA": {"df": aaa}, "BBB": {"df": _hist(60)},
            "CCC": {"df": _hist_ending(25, aaa.index[0], start=75.0)}}
    held_tickers = ["AAA", "BBB", "CCC"]
    corr = portfolio.correlation_matrix(held)
    cov = portfolio.correlation_coverage(held)
    div = portfolio.diversification_score(corr)
    unchecked = portfolio.correlation_unchecked(corr, held_tickers)

    assert not corr.empty
    # The fabricated score is closed at the SOURCE (2026-10-13: no finite pair ->
    # no score, where this used to read 50.0 >= DIVERSIFY_WELL_PCT). Pairwise
    # (CorrYoung C1) AAA x BBB is a real pair, so the score exists but is built
    # from that pair ALONE: CCC's NaN pairs add nothing.
    assert np.isnan(corr.loc["CCC", "AAA"]) and np.isnan(corr.loc["CCC", "BBB"])
    assert div["score"] == portfolio.diversification_score(
        portfolio.correlation_matrix({"AAA": held["AAA"], "BBB": held["BBB"]}))["score"]
    assert cov["n_obs"] == 0
    # The n_obs floor below still refuses on its own -- defense in depth.
    assert unchecked == []
    assert portfolio.correlation_claim_verified(unchecked, cov) is False

    # Control: drop CCC from both held_data and the held list -- a real,
    # fully-covered, comfortably-above-floor sample verifies True.
    held_ok = {"AAA": {"df": _hist(60)}, "BBB": {"df": _hist(60)}}
    held_tickers_ok = ["AAA", "BBB"]
    corr_ok = portfolio.correlation_matrix(held_ok)
    cov_ok = portfolio.correlation_coverage(held_ok)
    unchecked_ok = portfolio.correlation_unchecked(corr_ok, held_tickers_ok)
    assert portfolio.correlation_claim_verified(unchecked_ok, cov_ok) is True


def test_correlation_claim_verified_p8_held_list_names_an_unpriceable_ticker():
    # held_data only has AAA/BBB priced, but the held LIST also names CCC
    # (a real holding whose history never loaded) -- CCC is reported missing.
    held_data = {"AAA": {"df": _hist(40)}, "BBB": {"df": _hist(40)}}
    held_tickers = ["AAA", "BBB", "CCC"]
    corr = portfolio.correlation_matrix(held_data)
    cov = portfolio.correlation_coverage(held_data)
    unchecked = portfolio.correlation_unchecked(corr, held_tickers)
    assert portfolio.correlation_claim_verified(unchecked, cov) is False

    # Control: held list matches held_data exactly -- nothing missing.
    held_tickers_ok = ["AAA", "BBB"]
    unchecked_ok = portfolio.correlation_unchecked(corr, held_tickers_ok)
    assert portfolio.correlation_claim_verified(unchecked_ok, cov) is True


def test_correlation_claim_verified_p9_empty_held_list_is_not_verified():
    # Companion to the hardened correlation_unchecked contract above: a
    # non-empty matrix with an empty held-tickers list now reads as None
    # ("couldn't check"), which the predicate must refuse, not vacuously pass.
    df = _corr_df(["AAA", "BBB"], [("AAA", "BBB", 0.5)])
    unchecked = portfolio.correlation_unchecked(df, [])
    assert unchecked is None
    assert portfolio.correlation_claim_verified(unchecked, {"n_obs": 125}) is False


def test_correlation_coverage_n_obs_is_a_plain_int_not_numpy():
    """Pins the producer's type, because the consumer rejects numpy ints.

    Opus review 2026-10-09: `correlation_claim_verified` requires a real
    Python `int`, and `numpy.int64(125)` is rejected (verified). That is the
    SAFE direction -- an unrecognised type withholds rather than asserts --
    but it is silent: if `correlation_coverage` were ever refactored to
    return a numpy count, every weekly correlation claim would quietly become
    "unavailable" and no existing test would fail. This pins the contract at
    the producer so that refactor breaks loudly here instead.
    """
    idx = pd.date_range("2026-07-01", periods=60, freq="B")
    held = {
        t: {"df": pd.DataFrame({"Close": np.linspace(100, 120, 60)}, index=idx)}
        for t in ("AAA", "BBB")
    }
    cov = portfolio.correlation_coverage(held)
    assert cov is not None
    assert type(cov["n_obs"]) is int, (
        f"n_obs is {type(cov['n_obs'])!r}, not a plain int -- "
        "correlation_claim_verified would reject it and silently withhold "
        "every persisted correlation claim."
    )
    # And it really does satisfy the consumer, so this isn't a type check
    # passing while the real predicate still refuses.
    assert portfolio.correlation_claim_verified([], cov) is True


# ── regime_delta_withhold_reason (F-230 both legs, 2026-10-13) ───────────────



def _rw():
    from stock_analyzer import portfolio_intelligence as pi
    return pi


def _delta(calm=0.3, stress=0.6, too_short=False):
    return {"avg_calm": calm, "avg_stress": stress, "too_short": too_short}


_TRUST = {"n_obs": 119}


@pytest.mark.parametrize("delta, cov, expected", [
    (None, _TRUST, "no_overlap"),
    ("not a dict", _TRUST, "no_overlap"),
    (_delta(None, None), _TRUST, "no_overlap"),
    (_delta(None, 0.6), _TRUST, "calm_unmeasurable"),
    (_delta(0.3, None), _TRUST, "stress_unmeasurable"),   # used to reach f"{None:.2f}"
    (_delta(), {"n_obs": 5}, "calm_unverified"),            # thin calm sample
    (_delta(), None, "calm_unverified"),                    # unknown calm sample
    (_delta(too_short=True), _TRUST, "stress_too_short"),
    (_delta(), _TRUST, None),                               # show it
])
def test_regime_delta_withhold_reason(delta, cov, expected):
    assert _rw().regime_delta_withhold_reason(delta, cov) == expected


def test_regime_withhold_order_measurability_before_trust():
    # A calm side with no pair is "unmeasurable" even on a thin sample, and a
    # thin calm sample outranks a short stress window -- first match wins.
    pi = _rw()
    assert pi.regime_delta_withhold_reason(_delta(None, 0.6), {"n_obs": 5}) == "calm_unmeasurable"
    assert pi.regime_delta_withhold_reason(_delta(too_short=True), {"n_obs": 5}) == "calm_unverified"


def test_regime_withhold_missing_too_short_key_withholds():
    # Mirrors correlation_regime_delta's own conservative default.
    d = {"avg_calm": 0.3, "avg_stress": 0.6}
    assert _rw().regime_delta_withhold_reason(d, _TRUST) == "stress_too_short"


def test_regime_withhold_real_chain_stress_side_without_a_pair():
    """Through the REAL correlation_regime_delta: a stress matrix whose only
    pair is NaN (one name flat through the window) gives avg_stress None
    while the calm side is fine -- the case that used to crash the render."""
    pi = _rw()
    calm = pd.DataFrame([[1.0, 0.3], [0.3, 1.0]], index=["AAA", "BBB"], columns=["AAA", "BBB"])
    stress = pd.DataFrame([[1.0, np.nan], [np.nan, np.nan]], index=["AAA", "BBB"], columns=["AAA", "BBB"])
    d = pi.correlation_regime_delta(calm, stress, {"AAA": 50.0, "BBB": 50.0}, n_window_days=40)
    assert d["avg_calm"] is not None and d["avg_stress"] is None
    assert pi.regime_delta_withhold_reason(d, _TRUST) == "stress_unmeasurable"

"""Regression tests for stock_analyzer/portfolio.py — stop-ladder, trim
allocation, and diversification scoring.

stop_ladder()/protective_stop()/manual_stop_wins() back the "How your stop is
set" explainer AND the live engine's actual stop math, so a drift here is a
drift in what the Brief acts on. project_stop_ladder_and_display (memory)
already flags one real trap: the raw engine `stop` vs. the ratcheted
`_sa_holding['Stop']` — these tests pin the ratchet-vs-ATR "which number wins"
logic and the manual-override boundary directly so that class of bug can't
silently return.
"""
import numpy as np
import pandas as pd
import pytest

from tests._held_stops import hs_for
from stock_analyzer.constants import (
    CORR_DANGER_PAIRS_THRESHOLD,
    CORR_HIGH_PAIRS_THRESHOLD,
    REDEPLOY_CORR_CORRELATED_MIN,
    REDEPLOY_CORR_DIVERSIFIER_MAX,
    SINGLE_NAME_CEILING,
)
from stock_analyzer import portfolio
from stock_analyzer.portfolio import (
    alerts,
    build_portfolio_df,
    classify_book_corr,
    combined_name_exposure,
    diversification_score,
    expected_beta_after_add,
    manual_stop_wins,
    protective_stop,
    real_sector_exposure,
    real_sector_exposure_with_lookthrough,
    sector_benchmark_tilt,
    SECTOR_ETF,
    stop_ladder,
    trim_allocation,
    WITHHELD_SIGNAL,
)
from stock_analyzer import asset_type as asset_type_mod

pytestmark = pytest.mark.fast


# ── protective_stop ───────────────────────────────────────────────────────────

def test_protective_stop_no_avg_cost_falls_back_to_atr():
    stop, label = protective_stop(current_price=100.0, avg_cost=0.0, atr_stop=92.0)
    assert (stop, label) == (92.0, "ATR Stop")


def test_protective_stop_below_first_ratchet_rung_uses_atr():
    # +5% gain is below the +10% breakeven-guard rung.
    stop, label = protective_stop(current_price=105.0, avg_cost=100.0, atr_stop=95.0)
    assert (stop, label) == (95.0, "ATR Stop")


def test_protective_stop_ratchets_at_breakeven_guard():
    # +10% gain -> floor = avg_cost * 1.02 = 102.0, which beats a lower ATR stop.
    stop, label = protective_stop(current_price=110.0, avg_cost=100.0, atr_stop=95.0)
    assert (stop, label) == (102.0, "Breakeven guard")


def test_protective_stop_ratchets_at_protect_40pct_gain():
    # +75% gain -> floor = avg_cost * 1.40 = 140.0, which beats a lower ATR stop.
    stop, label = protective_stop(current_price=175.0, avg_cost=100.0, atr_stop=130.0)
    assert (stop, label) == (140.0, "Protect 40% gain")


def test_protective_stop_never_returns_below_atr_floor():
    # ATR stop can still beat a modest ratchet floor (the "number that binds"
    # nuance) -- protective_stop takes the max of the two.
    stop, label = protective_stop(current_price=112.0, avg_cost=100.0, atr_stop=105.0)
    assert stop == 105.0
    assert label == "Breakeven guard"  # tier label still reflects the gain tier reached


# ── manual_stop_wins ──────────────────────────────────────────────────────────

def test_manual_stop_wins_when_at_least_as_tight():
    assert manual_stop_wins(manual_price=100.0, protective_stop_price=100.0) is True
    assert manual_stop_wins(manual_price=101.0, protective_stop_price=100.0) is True


def test_manual_stop_loses_when_looser_than_protective():
    assert manual_stop_wins(manual_price=99.99, protective_stop_price=100.0) is False


def test_manual_stop_loses_when_non_positive_or_missing():
    assert manual_stop_wins(manual_price=0.0, protective_stop_price=100.0) is False
    assert manual_stop_wins(manual_price=None, protective_stop_price=100.0) is False  # type: ignore[arg-type]  -- exercises the function's own falsy guard


# ── stop_ladder ───────────────────────────────────────────────────────────────

def test_stop_ladder_returns_none_on_missing_inputs():
    assert stop_ladder(price=0.0, avg_cost=100.0, atr_val=5.0) is None
    assert stop_ladder(price=100.0, avg_cost=100.0, atr_val=0.0) is None
    assert stop_ladder(price=100.0, avg_cost=0.0, atr_val=5.0) is None


def test_stop_ladder_auto_source_atr_when_ratchet_floor_lower():
    # +5% gain: no ratchet rung reached yet -> auto_source must be "atr".
    result = stop_ladder(price=105.0, avg_cost=100.0, atr_val=10.0, atr_multiplier=2.0)
    assert result is not None
    assert result["ratchet_floor"] is None
    assert result["auto_source"] == "atr"
    assert result["auto_stop"] == result["atr_stop"]


def test_stop_ladder_auto_source_ratchet_when_it_exceeds_atr():
    # +30% gain -> ratchet floor (avg_cost*1.10=110) exceeds a wide ATR stop.
    result = stop_ladder(price=130.0, avg_cost=100.0, atr_val=40.0, atr_multiplier=2.0)
    assert result is not None
    assert result["ratchet_floor"] == 110.0
    assert result["auto_source"] == "ratchet"
    assert result["auto_stop"] == 110.0


def test_stop_ladder_manual_override_applies_only_when_at_least_as_tight():
    base = dict(price=130.0, avg_cost=100.0, atr_val=40.0, atr_multiplier=2.0)
    tight = stop_ladder(**base, manual_stop=115.0)  # auto_stop is 110.0 here
    assert tight is not None
    assert tight["active_source"] == "manual"
    assert tight["manual_applied"] is True
    assert tight["active_stop"] == 115.0

    loose = stop_ladder(**base, manual_stop=105.0)  # looser than the 110.0 auto stop
    assert loose is not None
    assert loose["active_source"] == "ratchet"
    assert loose["manual_applied"] is False
    assert loose["active_stop"] == 110.0


def test_stop_ladder_stopped_out_flag():
    # Normal case: ATR stop is always below the current price by construction
    # (price - mult*atr), so a flat/no-gain position is never "stopped out".
    normal = stop_ladder(price=100.0, avg_cost=100.0, atr_val=5.0, atr_multiplier=2.0)
    assert normal is not None
    assert normal["stopped_out"] is False

    # A price gap-down through a previously-set manual stop above the auto
    # stop (e.g. price fell hard between sessions) must flag stopped_out.
    gapped = stop_ladder(price=100.0, avg_cost=100.0, atr_val=5.0, atr_multiplier=2.0, manual_stop=105.0)
    assert gapped is not None
    assert gapped["active_stop"] == 105.0
    assert gapped["stopped_out"] is True


def test_stop_ladder_gap_pct_matches_price_and_active_stop():
    result = stop_ladder(price=200.0, avg_cost=100.0, atr_val=10.0, atr_multiplier=2.0)
    assert result is not None
    expected_gap = round((200.0 - result["active_stop"]) / 200.0 * 100.0, 1)
    assert result["gap_pct"] == expected_gap


def test_stop_ladder_atr_stop_override_is_used_verbatim():
    result = stop_ladder(price=105.0, avg_cost=100.0, atr_val=10.0, atr_stop_override=93.37)
    assert result is not None
    assert result["atr_stop"] == 93.37


def test_stop_ladder_ratchet_rungs_mark_exactly_one_current_when_reached():
    result = stop_ladder(price=130.0, avg_cost=100.0, atr_val=10.0)  # +30% gain
    assert result is not None
    current_rungs = [r for r in result["ratchet_rungs"] if r["is_current"]]
    assert len(current_rungs) == 1
    assert current_rungs[0]["gain_pct"] == 25  # the +25% rung is the highest reached at +30%


def test_stop_ladder_next_tier_is_none_past_top_rung():
    result = stop_ladder(price=200.0, avg_cost=100.0, atr_val=10.0)  # +100% gain, past all rungs
    assert result is not None
    assert result["next_tier"] is None


# ── trim_allocation ───────────────────────────────────────────────────────────

def test_trim_allocation_non_positive_target_returns_empty():
    result = trim_allocation([{"ticker": "A", "market_value": 1000}], target_dollar=0.0, denom=1000.0)
    assert result == {"rows": [], "total_allocated": 0.0, "target": 0.0, "shortfall": 0.0}


def test_trim_allocation_fully_exits_weakest_names_first():
    ordered = [
        {"ticker": "WEAK", "market_value": 1000.0, "price": 50.0, "pnl_pct": -10.0},
        {"ticker": "MID", "market_value": 2000.0, "price": 100.0, "pnl_pct": 5.0},
    ]
    result = trim_allocation(ordered, target_dollar=1000.0, denom=3000.0)
    assert len(result["rows"]) == 1
    row = result["rows"][0]
    assert row["ticker"] == "WEAK"
    assert row["full"] is True
    assert row["cut_dollar"] == 1000
    assert row["tax_dir"] == "loss"
    assert result["shortfall"] == 0.0


def test_trim_allocation_partial_trims_the_last_name_to_hit_target():
    ordered = [
        {"ticker": "WEAK", "market_value": 1000.0, "price": 50.0, "pnl_pct": -10.0},
        {"ticker": "MID", "market_value": 2000.0, "price": 100.0, "pnl_pct": 5.0},
    ]
    result = trim_allocation(ordered, target_dollar=1500.0, denom=3000.0)
    assert len(result["rows"]) == 2
    assert result["rows"][0]["full"] is True
    assert result["rows"][1]["full"] is False
    assert result["rows"][1]["cut_dollar"] == 500
    assert result["total_allocated"] == 1500
    assert result["shortfall"] == 0.0


def test_trim_allocation_reports_shortfall_when_names_run_out():
    ordered = [{"ticker": "WEAK", "market_value": 1000.0, "price": 50.0, "pnl_pct": -10.0}]
    result = trim_allocation(ordered, target_dollar=1500.0, denom=1000.0)
    assert result["total_allocated"] == 1000
    assert result["shortfall"] == 500


def test_trim_allocation_shares_none_when_price_missing():
    ordered = [{"ticker": "WEAK", "market_value": 1000.0, "price": 0.0, "pnl_pct": 0.0}]
    result = trim_allocation(ordered, target_dollar=500.0, denom=1000.0)
    assert result["rows"][0]["shares"] is None
    assert result["rows"][0]["tax_dir"] == "flat"


# ── diversification_score ─────────────────────────────────────────────────────

def _corr_df(matrix, tickers):
    return pd.DataFrame(matrix, index=tickers, columns=tickers)


def test_diversification_score_empty_or_single_name_withholds():
    assert diversification_score(pd.DataFrame())["score"] is None
    assert diversification_score(_corr_df([[1.0]], ["A"]))["score"] is None


def test_diversification_score_uncorrelated_book_scores_midpoint():
    # score = (1 - avg_corr) / 2 * 100 -> the scale runs anti-correlated(-1)=100
    # .. uncorrelated(0)=50 .. lockstep(+1)=0, so zero correlation is the
    # MIDPOINT, not the ceiling -- pinned here since that's easy to misread.
    tickers = ["A", "B"]
    matrix = [[1.0, 0.0], [0.0, 1.0]]
    result = diversification_score(_corr_df(matrix, tickers))
    assert result["score"] == 50.0
    assert result["avg_correlation"] == 0.0
    assert result["risk_pairs"] == []


def test_diversification_score_anti_correlated_book_scores_100():
    tickers = ["A", "B"]
    matrix = [[1.0, -1.0], [-1.0, 1.0]]
    result = diversification_score(_corr_df(matrix, tickers))
    assert result["score"] == 100.0
    assert result["avg_correlation"] == -1.0


def test_diversification_score_lockstep_book_scores_0():
    tickers = ["A", "B"]
    matrix = [[1.0, 1.0], [1.0, 1.0]]
    result = diversification_score(_corr_df(matrix, tickers))
    assert result["score"] == 0.0
    assert result["avg_correlation"] == 1.0


def test_diversification_score_flags_danger_and_warning_pairs_at_thresholds():
    tickers = ["A", "B", "C"]
    danger_corr = CORR_DANGER_PAIRS_THRESHOLD
    warn_corr = CORR_HIGH_PAIRS_THRESHOLD
    matrix = [
        [1.0, danger_corr, warn_corr],
        [danger_corr, 1.0, 0.0],
        [warn_corr, 0.0, 1.0],
    ]
    result = diversification_score(_corr_df(matrix, tickers))
    levels = {(p["t1"], p["t2"]): p["level"] for p in result["risk_pairs"]}
    assert levels[("A", "B")] == "danger"
    assert levels[("A", "C")] == "warning"


def test_diversification_score_ignores_nan_pairs():
    tickers = ["A", "B"]
    matrix = [[1.0, np.nan], [np.nan, 1.0]]
    result = diversification_score(_corr_df(matrix, tickers))
    # No valid pair to average -> no score at all (2026-10-13). This used to
    # fall back to avg_corr 0.0 and score exactly 50.0 -- the metric's best
    # possible reading -- from zero measured pairs.
    assert result["score"] is None
    assert result["avg_correlation"] is None
    assert result["risk_pairs"] == []


def test_diversification_score_skips_a_flat_holding_but_scores_the_rest():
    # A zero-variance holding's pairs are NaN; with a finite pair present the
    # score is exactly the finite pair's, the flat name simply drops out.
    t3 = ["A", "B", "FLAT"]
    m3 = [[1.0, 0.30, np.nan], [0.30, 1.0, np.nan], [np.nan, np.nan, np.nan]]
    with_flat = diversification_score(_corr_df(m3, t3))
    alone = diversification_score(_corr_df([[1.0, 0.30], [0.30, 1.0]], ["A", "B"]))
    assert with_flat["score"] == alone["score"] == pytest.approx(35.0)
    assert with_flat["avg_correlation"] == pytest.approx(0.30)


# ── real_sector_exposure / sector_benchmark_tilt ──────────────────────────────

def test_real_sector_exposure_normalizes_provider_aliases():
    port_df = pd.DataFrame([
        {"Ticker": "V", "Market Value": 1000.0},
        {"Ticker": "LLY", "Market Value": 500.0},
    ])
    held_data = {
        "V":   {"sector": "Financial Services"},  # provider alias -> "Financials"
        "LLY": {"sector": "Healthcare"},           # provider alias -> "Health Care"
    }
    result = real_sector_exposure(port_df, held_data)
    sectors = dict(zip(result["Sector"], result["Pct"]))
    assert sectors == {"Financials": pytest.approx(66.7), "Health Care": pytest.approx(33.3)}


def test_real_sector_exposure_unmapped_sector_falls_back_to_other():
    port_df = pd.DataFrame([{"Ticker": "WEIRD", "Market Value": 100.0}])
    held_data = {"WEIRD": {"sector": "Some Nonsense Category"}}
    result = real_sector_exposure(port_df, held_data)
    assert result["Sector"].tolist() == ["Other"]


def test_real_sector_exposure_missing_sector_field_falls_back_to_other():
    port_df = pd.DataFrame([{"Ticker": "NOPE", "Market Value": 100.0}])
    result = real_sector_exposure(port_df, {})
    assert result["Sector"].tolist() == ["Other"]


def test_real_sector_exposure_empty_portfolio_returns_empty_df():
    assert real_sector_exposure(pd.DataFrame(), {}).empty


# ── _ETF_LOOKTHROUGH_SECTOR_ALIASES / real_sector_exposure_with_lookthrough ──
# ETF-support Phase 3a (docs/plans/etf-multi-asset-support.md).

_LIVE_PROBE_FUNDS_DATA_KEYS = [
    "technology", "financial_services", "consumer_cyclical", "consumer_defensive",
    "communication_services", "basic_materials", "realestate", "utilities",
    "industrials", "energy", "healthcare",
]

_GICS_11 = {
    "Information Technology", "Financials", "Communication Services",
    "Consumer Discretionary", "Health Care", "Consumer Staples", "Energy",
    "Utilities", "Materials", "Real Estate", "Industrials",
}


def test_etf_lookthrough_sector_aliases_cover_every_live_probe_key():
    for key in _LIVE_PROBE_FUNDS_DATA_KEYS:
        assert key in portfolio._ETF_LOOKTHROUGH_SECTOR_ALIASES
        assert portfolio._ETF_LOOKTHROUGH_SECTOR_ALIASES[key] in _GICS_11
    # All 11 target strings actually used -- no accidental many-to-fewer collapse.
    assert set(portfolio._ETF_LOOKTHROUGH_SECTOR_ALIASES.values()) == _GICS_11


def test_etf_lookthrough_sector_unrecognized_key_falls_through_to_unclassified():
    from stock_analyzer.constants import UNCLASSIFIED_SECTOR
    assert portfolio._normalize_etf_lookthrough_sector("some_weird_key") == UNCLASSIFIED_SECTOR
    assert portfolio._normalize_etf_lookthrough_sector(None) == UNCLASSIFIED_SECTOR
    assert portfolio._normalize_etf_lookthrough_sector("") == UNCLASSIFIED_SECTOR


def test_lookthrough_broad_etf_splits_across_multiple_gics_buckets():
    port_df = pd.DataFrame([{"Ticker": "SPY", "Market Value": 1000.0}])
    held_data = {
        "SPY": {
            "asset_type": asset_type_mod.ASSET_TYPE_ETF,
            "etf_lookthrough": {
                "sector_weightings": {"technology": 0.4, "financial_services": 0.6},
                "top_holdings": [],
            },
        },
    }
    result = real_sector_exposure_with_lookthrough(port_df, held_data)
    values = dict(zip(result["Sector"], result["Value"]))
    assert values == {
        "Information Technology": pytest.approx(400.0),
        "Financials":             pytest.approx(600.0),
    }
    assert result["Value"].sum() == pytest.approx(1000.0)  # sums to the ETF's full market value


def test_lookthrough_single_sector_etf_lands_entirely_in_one_bucket():
    port_df = pd.DataFrame([{"Ticker": "XLK", "Market Value": 500.0}])
    held_data = {
        "XLK": {
            "asset_type": asset_type_mod.ASSET_TYPE_ETF,
            "etf_lookthrough": {"sector_weightings": {"technology": 1.0}, "top_holdings": []},
        },
    }
    result = real_sector_exposure_with_lookthrough(port_df, held_data)
    assert result["Sector"].tolist() == ["Information Technology"]
    assert result["Value"].iloc[0] == pytest.approx(500.0)
    assert result["Pct"].iloc[0] == 100.0


def test_lookthrough_none_contributes_zero_and_does_not_corrupt_other_rows():
    """etf_lookthrough=None (fetch failed / never fetched) -- zero footprint,
    not NaN, and the other (stock) row's Pct is computed correctly, not
    corrupted by a stray NaN in the tally."""
    port_df = pd.DataFrame([
        {"Ticker": "AAPL", "Market Value": 1000.0},
        {"Ticker": "SPY",  "Market Value": 500.0},
    ])
    held_data = {
        "AAPL": {"sector": "Technology"},  # stock, real_sector_exposure alias path
        "SPY":  {"asset_type": asset_type_mod.ASSET_TYPE_ETF, "etf_lookthrough": None},
    }
    result = real_sector_exposure_with_lookthrough(port_df, held_data)
    assert result["Sector"].tolist() == ["Information Technology"]
    assert result["Value"].iloc[0] == pytest.approx(1000.0)
    assert result["Pct"].iloc[0] == 100.0
    assert not result["Value"].isna().any()
    assert not result["Pct"].isna().any()


def test_lookthrough_empty_sector_weightings_bond_fund_contributes_zero():
    """A present-but-empty etf_lookthrough (a bond/no-equity fund, e.g. TLT)
    as the sole holding -- must be distinguishable from "diversified": an
    empty result, not a fabricated bucket."""
    port_df = pd.DataFrame([{"Ticker": "TLT", "Market Value": 750.0}])
    held_data = {
        "TLT": {
            "asset_type": asset_type_mod.ASSET_TYPE_ETF,
            "etf_lookthrough": {"sector_weightings": {}, "top_holdings": []},
        },
    }
    result = real_sector_exposure_with_lookthrough(port_df, held_data)
    assert result.empty


def test_lookthrough_matches_real_sector_exposure_on_stock_only_portfolio():
    """Side-by-side comparison: a stock-only portfolio must produce BYTE-
    IDENTICAL output between the two functions -- the ETF-aware path must not
    perturb the existing stock behavior."""
    port_df = pd.DataFrame([
        {"Ticker": "V",   "Market Value": 1000.0},
        {"Ticker": "LLY", "Market Value": 500.0},
    ])
    held_data = {
        "V":   {"sector": "Financial Services"},
        "LLY": {"sector": "Healthcare"},
    }
    baseline    = real_sector_exposure(port_df, held_data).reset_index(drop=True)
    lookthrough = real_sector_exposure_with_lookthrough(port_df, held_data).reset_index(drop=True)
    pd.testing.assert_frame_equal(baseline, lookthrough)


def test_lookthrough_empty_portfolio_returns_empty_df():
    assert real_sector_exposure_with_lookthrough(pd.DataFrame(), {}).empty


# ── combined_name_exposure ────────────────────────────────────────────────────
# ETF-support Phase 3b (docs/plans/etf-multi-asset-support.md) -- awareness-only
# holdings-overlap detector. Reuses SINGLE_NAME_CEILING purely as a display flag;
# must never be read by risk_advisor's single_name_concentration check.

def test_combined_exposure_direct_plus_lookthrough_crosses_ceiling():
    # Total book = 10,000. SPY's 10%-weighted AAPL slice always contributes a
    # fixed 2% of the book (2000 * 0.10 / 10000 * 100). Direct AAPL exposure is
    # set to exactly SINGLE_NAME_CEILING, so combined always clears it
    # regardless of the constant's live value -- never hardcode the threshold.
    direct_mv = SINGLE_NAME_CEILING / 100.0 * 10000.0
    port_df = pd.DataFrame([
        {"Ticker": "AAPL", "Market Value": direct_mv},
        {"Ticker": "SPY",  "Market Value": 2000.0},
        {"Ticker": "MSFT", "Market Value": 10000.0 - direct_mv - 2000.0},
    ])
    held_data = {
        "AAPL": {"asset_type": "stock"},
        "MSFT": {"asset_type": "stock"},
        "SPY": {
            "asset_type": asset_type_mod.ASSET_TYPE_ETF,
            "etf_lookthrough": {
                "sector_weightings": {},
                "top_holdings": [{"ticker": "AAPL", "weight": 0.10}],
            },
        },
    }
    rows = combined_name_exposure(port_df, held_data)
    by_ticker = {r["ticker"]: r for r in rows}
    aapl = by_ticker["AAPL"]
    assert aapl["direct_pct"] == pytest.approx(SINGLE_NAME_CEILING, abs=0.1)
    assert aapl["lookthrough_pct"] == pytest.approx(2.0)
    assert aapl["combined_pct"] == pytest.approx(SINGLE_NAME_CEILING + 2.0, abs=0.1)
    assert aapl["over_ceiling"] is True
    assert aapl["via_etfs"] == ["SPY"]


def test_combined_exposure_direct_plus_lookthrough_does_not_cross_ceiling():
    # A small direct stake (1%) plus SPY's fixed 2% look-through slice stays
    # comfortably under any realistic single-name ceiling.
    port_df = pd.DataFrame([
        {"Ticker": "AAPL", "Market Value": 100.0},
        {"Ticker": "SPY",  "Market Value": 2000.0},
        {"Ticker": "MSFT", "Market Value": 7900.0},
    ])
    held_data = {
        "AAPL": {"asset_type": "stock"},
        "MSFT": {"asset_type": "stock"},
        "SPY": {
            "asset_type": asset_type_mod.ASSET_TYPE_ETF,
            "etf_lookthrough": {
                "sector_weightings": {},
                "top_holdings": [{"ticker": "AAPL", "weight": 0.10}],
            },
        },
    }
    rows = combined_name_exposure(port_df, held_data)
    aapl = next(r for r in rows if r["ticker"] == "AAPL")
    assert aapl["combined_pct"] == pytest.approx(3.0)
    assert aapl["combined_pct"] < SINGLE_NAME_CEILING
    assert aapl["over_ceiling"] is False


def test_combined_exposure_constituent_in_two_held_etfs_sums_and_lists_both():
    port_df = pd.DataFrame([
        {"Ticker": "SPY", "Market Value": 5000.0},
        {"Ticker": "QQQ", "Market Value": 5000.0},
    ])
    held_data = {
        "SPY": {
            "asset_type": asset_type_mod.ASSET_TYPE_ETF,
            "etf_lookthrough": {
                "sector_weightings": {},
                "top_holdings": [{"ticker": "NVDA", "weight": 0.08}],
            },
        },
        "QQQ": {
            "asset_type": asset_type_mod.ASSET_TYPE_ETF,
            "etf_lookthrough": {
                "sector_weightings": {},
                "top_holdings": [{"ticker": "NVDA", "weight": 0.12}],
            },
        },
    }
    rows = combined_name_exposure(port_df, held_data)
    nvda = next(r for r in rows if r["ticker"] == "NVDA")
    # SPY contributes 5000*0.08/10000*100 = 4.0; QQQ contributes 5000*0.12/10000*100 = 6.0.
    assert nvda["direct_pct"] == 0.0
    assert nvda["lookthrough_pct"] == pytest.approx(10.0)
    assert nvda["combined_pct"] == pytest.approx(10.0)
    assert sorted(nvda["via_etfs"]) == ["QQQ", "SPY"]


def test_combined_exposure_none_lookthrough_contributes_zero_but_own_ticker_still_counted():
    port_df = pd.DataFrame([
        {"Ticker": "AAPL", "Market Value": 1000.0},
        {"Ticker": "SPY",  "Market Value": 1000.0},
    ])
    held_data = {
        "AAPL": {"asset_type": "stock"},
        "SPY": {"asset_type": asset_type_mod.ASSET_TYPE_ETF, "etf_lookthrough": None},
    }
    rows = combined_name_exposure(port_df, held_data)
    by_ticker = {r["ticker"]: r for r in rows}
    # SPY's own direct exposure (it's a holding too) is still correctly counted.
    assert by_ticker["SPY"]["direct_pct"] == 50.0
    assert by_ticker["SPY"]["lookthrough_pct"] == 0.0
    assert by_ticker["SPY"]["via_etfs"] == []
    assert by_ticker["AAPL"]["combined_pct"] == 50.0
    assert by_ticker["AAPL"]["via_etfs"] == []


def test_combined_exposure_bond_fund_empty_top_holdings_contributes_zero():
    port_df = pd.DataFrame([{"Ticker": "TLT", "Market Value": 1000.0}])
    held_data = {
        "TLT": {
            "asset_type": asset_type_mod.ASSET_TYPE_ETF,
            "etf_lookthrough": {"sector_weightings": {}, "top_holdings": []},
        },
    }
    rows = combined_name_exposure(port_df, held_data)
    assert len(rows) == 1
    assert rows[0]["ticker"] == "TLT"
    assert rows[0]["lookthrough_pct"] == 0.0
    assert rows[0]["via_etfs"] == []


def test_combined_exposure_zero_exposure_ticker_absent_from_output():
    port_df = pd.DataFrame([{"Ticker": "SPY", "Market Value": 1000.0}])
    held_data = {
        "SPY": {
            "asset_type": asset_type_mod.ASSET_TYPE_ETF,
            "etf_lookthrough": {
                "sector_weightings": {},
                "top_holdings": [{"ticker": "NVDA", "weight": 0.08}],
            },
        },
    }
    rows = combined_name_exposure(port_df, held_data)
    tickers = {r["ticker"] for r in rows}
    assert "MSFT" not in tickers  # never held, never a top-holding constituent
    assert tickers == {"SPY", "NVDA"}


def test_combined_exposure_stock_only_portfolio_has_zero_lookthrough_everywhere():
    port_df = pd.DataFrame([
        {"Ticker": "AAPL", "Market Value": 3000.0},
        {"Ticker": "MSFT", "Market Value": 7000.0},
    ])
    held_data = {
        "AAPL": {"asset_type": "stock"},
        "MSFT": {"asset_type": "stock"},
    }
    rows = combined_name_exposure(port_df, held_data)
    by_ticker = {r["ticker"]: r for r in rows}
    assert by_ticker["AAPL"]["lookthrough_pct"] == 0.0
    assert by_ticker["AAPL"]["via_etfs"] == []
    assert by_ticker["AAPL"]["direct_pct"] == by_ticker["AAPL"]["combined_pct"] == 30.0
    assert by_ticker["MSFT"]["direct_pct"] == by_ticker["MSFT"]["combined_pct"] == 70.0


def test_combined_exposure_rounds_to_one_decimal():
    port_df = pd.DataFrame([
        {"Ticker": "AAPL", "Market Value": 1000.0},
        {"Ticker": "MSFT", "Market Value": 2000.0},
    ])
    held_data = {
        "AAPL": {"asset_type": "stock"},
        "MSFT": {"asset_type": "stock"},
    }
    rows = combined_name_exposure(port_df, held_data)
    by_ticker = {r["ticker"]: r for r in rows}
    # 1000/3000*100 = 33.333... -> rounds to 33.3
    assert by_ticker["AAPL"]["direct_pct"] == 33.3
    assert by_ticker["AAPL"]["combined_pct"] == 33.3


def test_combined_exposure_sorted_descending_by_combined_pct():
    port_df = pd.DataFrame([
        {"Ticker": "AAPL", "Market Value": 1000.0},
        {"Ticker": "MSFT", "Market Value": 5000.0},
        {"Ticker": "NVDA", "Market Value": 4000.0},
    ])
    held_data = {t: {"asset_type": "stock"} for t in ("AAPL", "MSFT", "NVDA")}
    rows = combined_name_exposure(port_df, held_data)
    combined_vals = [r["combined_pct"] for r in rows]
    assert combined_vals == sorted(combined_vals, reverse=True)


def test_combined_exposure_empty_portfolio_returns_empty_list():
    assert combined_name_exposure(pd.DataFrame(), {}) == []


def test_sector_benchmark_tilt_unheld_benchmark_sector_shows_negative_tilt():
    real_sector_df = pd.DataFrame([{"Sector": "Financials", "Pct": 100.0}])
    tilt_df = sector_benchmark_tilt(real_sector_df)
    row = tilt_df[tilt_df["Sector"] == "Information Technology"].iloc[0]
    assert row["Portfolio Pct"] == 0.0
    assert row["Tilt"] < 0


def test_sector_benchmark_tilt_matches_portfolio_minus_benchmark():
    real_sector_df = pd.DataFrame([{"Sector": "Financials", "Pct": 20.0}])
    tilt_df = sector_benchmark_tilt(real_sector_df)
    row = tilt_df[tilt_df["Sector"] == "Financials"].iloc[0]
    assert row["Tilt"] == pytest.approx(row["Portfolio Pct"] - row["Benchmark Pct"], abs=0.05)


# ── alerts() — F-169 Phase 2 price-target-cut branch ──────────────────────────
# alerts()'s "revisions" category had zero direct test coverage before this
# (2026-07-29 audit H4 note) -- closing that gap alongside the new PT-cut
# branch rather than adding an untested branch to an already-untested function.

def _one_holding_port_df(ticker="AAA"):
    # Values chosen to be inert for every OTHER alert branch in alerts() so
    # these tests isolate the "revisions" / PT-cut branch specifically.
    return pd.DataFrame([{
        "Ticker": ticker,
        "Weight (%)": 5.0,             # well below SINGLE_NAME_CEILING
        "Gap to Stop (%)": 20.0,       # well above APPROACHING_STOP_GAP_PCT
        "P&L (%)": 5.0,
        "Signal": "Hold",              # no "Sell" substring -> no signal alert
        "Sector": "Technology",
        "Market Value": 1000.0,
        "Stop": 90.0,
    }])


def _pt_alerts(alert_list):
    return [a for a in alert_list if a["category"] == "revisions" and "🎯" in a["msg"]]


def test_alerts_pt_cut_danger_fires_revisions_alert():
    ticker = "AAA"
    port_df = _one_holding_port_df(ticker)
    held_data = {ticker: {}}
    pt_cut_signals = {ticker: {
        "level": "danger", "pct_change": -0.18,
        "compare_target": 100.0, "newest_target": 82.0,
    }}
    result = alerts(port_df, held_data, pt_cut_signals=pt_cut_signals)
    pt_hits = _pt_alerts(result)
    assert len(pt_hits) == 1
    assert pt_hits[0]["level"] == "danger"
    assert "-18.0%" in pt_hits[0]["msg"]


def test_alerts_pt_cut_warning_fires_revisions_alert():
    ticker = "AAA"
    port_df = _one_holding_port_df(ticker)
    held_data = {ticker: {}}
    pt_cut_signals = {ticker: {
        "level": "warning", "pct_change": -0.09,
        "compare_target": 100.0, "newest_target": 91.0,
    }}
    result = alerts(port_df, held_data, pt_cut_signals=pt_cut_signals)
    pt_hits = _pt_alerts(result)
    assert len(pt_hits) == 1
    assert pt_hits[0]["level"] == "warning"
    assert "-9.0%" in pt_hits[0]["msg"]


def test_alerts_pt_cut_no_signal_produces_no_pt_alert():
    ticker = "AAA"
    port_df = _one_holding_port_df(ticker)
    held_data = {ticker: {}}
    # No pt_cut_signals passed at all -- must not crash or fabricate an alert.
    result = alerts(port_df, held_data)
    assert _pt_alerts(result) == []

    # Also: a withheld/insufficient-history signal (level=None) must not fire.
    pt_cut_signals = {ticker: {
        "level": None, "pct_change": None,
        "compare_target": None, "newest_target": None,
    }}
    result2 = alerts(port_df, held_data, pt_cut_signals=pt_cut_signals)
    assert _pt_alerts(result2) == []


# ── build_portfolio_df — dropped-holdings visibility (2026-08-04 audit) ──────
# Never silently filter: a holding dropped for invalid shares/avg_cost must be
# reportable, not vanish with no trace. Uses pandas .attrs (pure metadata, no
# signature change) so app.py can render a banner without touching the 3
# existing call sites' contract.

def _loaded_row(price=100.0, stop=90.0):
    return {
        "current_price": price, "stop": stop, "sector": "Technology",
        "rec": {"icon": "🟢", "label": "Buy"}, "total": 70,
    }


def test_build_portfolio_df_valid_holding_has_empty_dropped_list():
    holdings = [{"Ticker": "AAA", "Shares": 10, "Avg Cost ($)": 50.0}]
    df = build_portfolio_df(holdings, {"AAA": _loaded_row()}, held_stops=hs_for({"AAA": _loaded_row()}))
    assert df.attrs["dropped_holdings"] == []
    assert list(df["Ticker"]) == ["AAA"]


def test_build_portfolio_df_zero_shares_is_dropped_and_reported():
    holdings = [{"Ticker": "BBB", "Shares": 0, "Avg Cost ($)": 50.0}]
    df = build_portfolio_df(holdings, {"BBB": _loaded_row()}, held_stops=hs_for({"BBB": _loaded_row()}))
    assert df.empty
    assert df.attrs["dropped_holdings"] == [{
        "ticker": "BBB", "shares": 0.0, "avg_cost": 50.0,
        "reason": "invalid_shares_or_cost",
    }]


def test_build_portfolio_df_invalid_avg_cost_is_dropped_and_reported():
    holdings = [{"Ticker": "CCC", "Shares": 10, "Avg Cost ($)": 0}]
    df = build_portfolio_df(holdings, {"CCC": _loaded_row()}, held_stops=hs_for({"CCC": _loaded_row()}))
    assert df.attrs["dropped_holdings"] == [{
        "ticker": "CCC", "shares": 10.0, "avg_cost": 0.0,
        "reason": "invalid_shares_or_cost",
    }]


def test_build_portfolio_df_mixed_valid_and_invalid_holdings():
    holdings = [
        {"Ticker": "AAA", "Shares": 10, "Avg Cost ($)": 50.0},
        {"Ticker": "BBB", "Shares": -5, "Avg Cost ($)": 50.0},
    ]
    df = build_portfolio_df(holdings, {"AAA": _loaded_row(), "BBB": _loaded_row()}, held_stops=hs_for({"AAA": _loaded_row(), "BBB": _loaded_row()}))
    assert list(df["Ticker"]) == ["AAA"]
    assert df.attrs["dropped_holdings"] == [{
        "ticker": "BBB", "shares": -5.0, "avg_cost": 50.0,
        "reason": "invalid_shares_or_cost",
    }]


def test_build_portfolio_df_no_price_data_is_dropped_and_reported():
    # D4: a held ticker with VALID shares/cost but no current_price (every
    # provider failed) must be recorded in dropped_holdings too -- previously
    # it was silently `continue`d with no record anywhere, which shrank the
    # Weight (%) denominator below and inflated every surviving holding's
    # weight with no disclosure.
    holdings = [{"Ticker": "DDD", "Shares": 10, "Avg Cost ($)": 50.0}]
    df = build_portfolio_df(holdings, {"DDD": {}}, held_stops=hs_for({"DDD": {}}))   # no current_price key at all
    assert df.empty
    assert df.attrs["dropped_holdings"] == [{
        "ticker": "DDD", "shares": 10.0, "avg_cost": 50.0,
        "reason": "no_price_data",
    }]


def test_build_portfolio_df_missing_bundle_entirely_is_also_no_price_data():
    # loaded_data has no entry for the ticker at all (r is None), not just a
    # bundle missing current_price -- same reason, same disclosure.
    holdings = [{"Ticker": "EEE", "Shares": 10, "Avg Cost ($)": 50.0}]
    df = build_portfolio_df(holdings, {}, held_stops=hs_for({}))
    assert df.attrs["dropped_holdings"] == [{
        "ticker": "EEE", "shares": 10.0, "avg_cost": 50.0,
        "reason": "no_price_data",
    }]


def test_build_portfolio_df_no_price_data_does_not_shrink_weight_denominator_silently():
    # The actual consequence D4 fixes: before, a dropped no-price holding was
    # invisible to `dropped`, so the reader had no way to know Weight (%) was
    # computed over a SMALLER book than actually held. Now it's disclosed --
    # this test pins that the surviving holding's weight is still computed
    # correctly (100%, since DDD is the only other row and still excluded from
    # the sum), while the drop itself is now visible via dropped_holdings.
    holdings = [
        {"Ticker": "AAA", "Shares": 10, "Avg Cost ($)": 50.0},
        {"Ticker": "DDD", "Shares": 10, "Avg Cost ($)": 50.0},
    ]
    df = build_portfolio_df(holdings, {"AAA": _loaded_row(), "DDD": {}}, held_stops=hs_for({"AAA": _loaded_row(), "DDD": {}}))
    assert list(df["Ticker"]) == ["AAA"]
    assert float(df.loc[df["Ticker"] == "AAA", "Weight (%)"].iloc[0]) == 100.0
    assert df.attrs["dropped_holdings"] == [{
        "ticker": "DDD", "shares": 10.0, "avg_cost": 50.0,
        "reason": "no_price_data",
    }]


def test_build_portfolio_df_missing_ticker_not_added_to_dropped_list():
    # A row with no ticker at all isn't a reportable "skipped holding" -- it's
    # not a holding to begin with (e.g. a stray blank row).
    holdings = [{"Ticker": "", "Shares": 10, "Avg Cost ($)": 50.0}]
    df = build_portfolio_df(holdings, {}, held_stops=hs_for({}))
    assert df.attrs["dropped_holdings"] == []


# ── build_portfolio_df — fundamentals-withhold consistency (F-??? fix) ──────
# fundamentals.py/valuation.py return a FABRICATED neutral 50 (baked into
# r["total"]) plus fundamentals_available/val_available flags when core
# metrics are absent from every provider (e.g. an ETF/fund, or a stock
# mid-data-outage). quick_research.py already withholds its verdict on this
# exact expression; build_portfolio_df previously did not, so a fund could
# silently score/signal off a made-up composite. These tests pin the fix.

def test_build_portfolio_df_fundamentals_unavailable_withholds_score_and_signal():
    holdings = [{"Ticker": "ETF1", "Shares": 10, "Avg Cost ($)": 50.0}]
    bundle = _loaded_row()
    bundle["fundamentals_available"] = False
    bundle["val_available"] = True
    df = build_portfolio_df(holdings, {"ETF1": bundle}, held_stops=hs_for({"ETF1": bundle}))
    row = df.iloc[0]
    assert pd.isna(row["Score"])
    assert row["Signal"] == WITHHELD_SIGNAL
    assert row["Score Available"] == False
    assert df.attrs["score_withheld"] == [{"ticker": "ETF1", "missing": ["Business Quality"], "t_bars": None, "stop_state": "auto", "manual_stop": None, "stop_reason": None}]


def test_build_portfolio_df_valuation_unavailable_alone_also_withholds():
    # Mirrors quick_research's `and` — either leg being False must withhold.
    holdings = [{"Ticker": "ETF2", "Shares": 10, "Avg Cost ($)": 50.0}]
    bundle = _loaded_row()
    bundle["fundamentals_available"] = True
    bundle["val_available"] = False
    df = build_portfolio_df(holdings, {"ETF2": bundle}, held_stops=hs_for({"ETF2": bundle}))
    row = df.iloc[0]
    assert pd.isna(row["Score"])
    assert row["Signal"] == WITHHELD_SIGNAL
    assert row["Score Available"] == False
    assert df.attrs["score_withheld"] == [{"ticker": "ETF2", "missing": ["Valuation"], "t_bars": None, "stop_state": "auto", "manual_stop": None, "stop_reason": None}]


def test_build_portfolio_df_both_flags_true_leaves_score_and_signal_untouched():
    holdings = [{"Ticker": "AAA", "Shares": 10, "Avg Cost ($)": 50.0}]
    bundle = _loaded_row()
    bundle["fundamentals_available"] = True
    bundle["val_available"] = True
    df = build_portfolio_df(holdings, {"AAA": bundle}, held_stops=hs_for({"AAA": bundle}))
    row = df.iloc[0]
    assert row["Score"] == bundle["total"]
    assert row["Signal"] == f"{bundle['rec']['icon']} {bundle['rec']['label']}"
    assert row["Score Available"] == True
    assert df.attrs["score_withheld"] == []


def test_build_portfolio_df_legacy_bundle_missing_flags_fails_open():
    # _loaded_row() itself never carries these two keys -- the legacy-bundle
    # shape every other test in this file already exercises. Must be treated
    # as available, not withheld.
    holdings = [{"Ticker": "AAA", "Shares": 10, "Avg Cost ($)": 50.0}]
    bundle = _loaded_row()
    assert "fundamentals_available" not in bundle and "val_available" not in bundle
    df = build_portfolio_df(holdings, {"AAA": bundle}, held_stops=hs_for({"AAA": bundle}))
    row = df.iloc[0]
    assert row["Score"] == bundle["total"]
    assert row["Signal"] == f"{bundle['rec']['icon']} {bundle['rec']['label']}"
    assert row["Score Available"] == True
    assert df.attrs["score_withheld"] == []


def test_build_portfolio_df_all_withheld_book_score_column_is_numeric_not_object():
    # An all-ETF book: Score must coerce to a real float64 NaN column, not an
    # object-dtype column of Python `None` -- the latter raises on
    # round()/float() downstream instead of comparing/rounding safely.
    holdings = [{"Ticker": "ETF1", "Shares": 10, "Avg Cost ($)": 50.0}]
    bundle = _loaded_row()
    bundle["fundamentals_available"] = False
    df = build_portfolio_df(holdings, {"ETF1": bundle}, held_stops=hs_for({"ETF1": bundle}))
    assert pd.api.types.is_float_dtype(df["Score"])
    assert df["Score"].isna().all()
    # Must not raise -- proves a real NaN, not a surviving object-dtype None.
    round(df["Score"].iloc[0], 0)
    float(df["Score"].iloc[0])


def test_withheld_signal_contains_no_decision_substrings():
    # Invariant every Signal-substring-gated card elsewhere (alerts(),
    # rebalance_actions(), daily_briefing, rebalancer) relies on to stay
    # dormant for a withheld row.
    for bad in ("Buy", "Sell", "Avoid", "Weak Hold", "Hold"):
        assert bad not in WITHHELD_SIGNAL


# ── build_portfolio_df — ETF-support Phase 2 (etf_ok) ────────────────────────
# fund_ok is completely unchanged for a stock -- this is the single most
# important regression test in the whole Phase 2 build (a stock's
# asset_type is never "etf", so etf_ok is always False for it). An ETF with
# a real etf_scoring composite gets it surfaced through Score/Signal instead
# of the Phase 0 withhold; an ETF with no usable composite still withholds,
# unchanged.

def test_build_portfolio_df_stock_score_signal_unaffected_by_etf_wiring():
    # A stock bundle NEVER carries asset_type == "etf" -- etf_ok must be
    # False regardless of what (if anything) etf_available/etf_total say,
    # and fund_ok's own existing behavior must be byte-identical to before
    # this change.
    holdings = [{"Ticker": "AAA", "Shares": 10, "Avg Cost ($)": 50.0}]
    bundle = _loaded_row()
    bundle["fundamentals_available"] = True
    bundle["val_available"] = True
    bundle["asset_type"] = "stock"
    df = build_portfolio_df(holdings, {"AAA": bundle}, held_stops=hs_for({"AAA": bundle}))
    row = df.iloc[0]
    assert row["Score"] == bundle["total"]
    assert row["Signal"] == f"{bundle['rec']['icon']} {bundle['rec']['label']}"
    assert row["Score Available"] == True
    assert df.attrs["score_withheld"] == []


def test_build_portfolio_df_etf_available_surfaces_etf_composite():
    holdings = [{"Ticker": "SPY", "Shares": 10, "Avg Cost ($)": 50.0}]
    bundle = _loaded_row()
    bundle["fundamentals_available"] = False  # an ETF never has real fundamentals
    bundle["val_available"] = False
    bundle["asset_type"] = "etf"
    bundle["etf_available"] = True
    bundle["etf_total"] = 68.0
    bundle["etf_rec"] = {"icon": "⬆", "label": "Buy"}
    df = build_portfolio_df(holdings, {"SPY": bundle}, held_stops=hs_for({"SPY": bundle}))
    row = df.iloc[0]
    assert row["Score"] == 68.0
    assert row["Signal"] == "⬆ Buy"
    assert row["Score Available"] == True
    # Not withheld -- a real ETF verdict was surfaced instead.
    assert df.attrs["score_withheld"] == []


def test_build_portfolio_df_etf_unavailable_still_withholds():
    holdings = [{"Ticker": "OBSCUREETF", "Shares": 10, "Avg Cost ($)": 50.0}]
    bundle = _loaded_row()
    bundle["fundamentals_available"] = False
    bundle["val_available"] = False
    bundle["asset_type"] = "etf"
    bundle["etf_available"] = False  # no net_expense_ratio data
    bundle["etf_total"] = None
    bundle["etf_rec"] = None
    df = build_portfolio_df(holdings, {"OBSCUREETF": bundle}, held_stops=hs_for({"OBSCUREETF": bundle}))
    row = df.iloc[0]
    assert pd.isna(row["Score"])
    assert row["Signal"] == WITHHELD_SIGNAL
    assert row["Score Available"] == False
    assert df.attrs["score_withheld"] == [{"ticker": "OBSCUREETF", "missing": ["Expense ratio"], "t_bars": None, "stop_state": "auto", "manual_stop": None, "stop_reason": None}]


def test_build_portfolio_df_etf_ok_never_true_for_a_stock_even_if_etf_available_true():
    # Defense-in-depth invariant: even if etf_available were somehow True on
    # a bundle whose asset_type is "stock" (should never happen in practice),
    # etf_ok must stay gated on asset_type == "etf" -- a stock must never
    # take the ETF-composite branch.
    holdings = [{"Ticker": "AAA", "Shares": 10, "Avg Cost ($)": 50.0}]
    bundle = _loaded_row()
    bundle["fundamentals_available"] = False
    bundle["val_available"] = False
    bundle["asset_type"] = "stock"
    bundle["etf_available"] = True
    bundle["etf_total"] = 68.0
    bundle["etf_rec"] = {"icon": "⬆", "label": "Buy"}
    df = build_portfolio_df(holdings, {"AAA": bundle}, held_stops=hs_for({"AAA": bundle}))
    row = df.iloc[0]
    assert pd.isna(row["Score"])
    assert row["Signal"] == WITHHELD_SIGNAL
    assert row["Score Available"] == False


# ── alerts() — earnings-date parse failure isolation (2026-08-04 audit) ─────
# Was a bare `except Exception: pass`; narrowed to (ValueError, TypeError) so
# a genuine bug elsewhere can't be silently masked as a routine bad-date.

def test_alerts_malformed_earnings_date_string_does_not_crash():
    ticker = "AAA"
    port_df = _one_holding_port_df(ticker)
    held_data = {ticker: {"earnings": "not-a-date"}}
    result = alerts(port_df, held_data)
    assert [a for a in result if a["category"] == "earnings"] == []


def test_alerts_non_string_earnings_value_does_not_crash():
    ticker = "AAA"
    port_df = _one_holding_port_df(ticker)
    held_data = {ticker: {"earnings": 12345}}
    result = alerts(port_df, held_data)
    assert [a for a in result if a["category"] == "earnings"] == []


# ─── Diversification roster invariants — RETIRED 2026-09-01 ──────────────────
# App Settings (docs/plans/app-settings.md) Commit 3 deleted the module-level
# `_SECTOR_CANDIDATES`/`DISCOVERY_UNIVERSE` dicts these tests used to read
# directly (roster-ticker-has-a-curated-sector, roster-key-matches-
# TICKER_SECTORS, no-sector-thin, clean-energy-pool-excludes-sub-scale-tail,
# every-diversifying-sector-can-produce-candidates, and the discovery-universe
# semiconductor/clean-energy content checks below). The roster now lives
# DB-backed in Supabase `reference_tables`, edited through the ⚙️ App
# Settings UI — `reference_data.validate_payload`'s sector_candidates rule
# (every ticker must have a matching TICKER_SECTORS entry, bucket-key
# EQUALITY not mere presence) enforces the "roster ticker has a curated,
# matching sector" invariant at SAVE time now, which is where a roster edit
# actually happens; a unit test reading a frozen code dict can no longer see
# what an editor actually saved. Coverage for `diversifying_candidate_pool`'s
# OWN behaviour (dedup, cap, param precedence, no-fallback) is retained below
# against small local fixtures, which is the part of this file's job that is
# still testable in code.

# ─── diversifying_candidate_pool — App Settings: explicit sector_candidates/
# discovery_universe params are REQUIRED (Commit 3 removed the module-level
# fallback default entirely).

def test_diversifying_candidate_pool_uses_explicit_params(monkeypatch):
    import stock_analyzer.portfolio as p
    fake_candidates = {"Healthcare": ["ZZZFAKE1"]}
    fake_discovery  = {"Healthcare & Biotech": ["ZZZFAKE2"]}
    # 2026-09-12 fix: the discovery-bucket slice is now filtered to
    # TICKER_SECTORS[ticker] == sector, so a fake bucket ticker needs a
    # matching fake TICKER_SECTORS entry to survive the filter — the roster
    # slice is untouched by the filter (see the fix's own docstring note).
    monkeypatch.setattr(p, "TICKER_SECTORS", {"ZZZFAKE2": "Healthcare"})
    pool = p.diversifying_candidate_pool(
        "Healthcare", set(), sector_candidates=fake_candidates, discovery_universe={},
    )
    assert pool == ["ZZZFAKE1"], "must read the passed roster"

    pool2 = p.diversifying_candidate_pool(
        "Healthcare", set(), sector_candidates={}, discovery_universe=fake_discovery,
    )
    # "Healthcare" -> "Healthcare & Biotech" via _DIVERSIFY_TO_DISCOVERY
    assert pool2 == ["ZZZFAKE2"], "must read the passed discovery bucket"


def test_diversifying_candidate_pool_empty_params_produce_no_fallback():
    from stock_analyzer.portfolio import diversifying_candidate_pool
    pool = diversifying_candidate_pool(
        "Healthcare", set(), sector_candidates={}, discovery_universe={},
    )
    assert pool == [], (
        "an explicit {} on both params must produce an empty pool — there is "
        "no module-level dict left to fall back to"
    )


def test_diversifying_candidate_pool_dedupes_case_insensitive_and_excludes_held(monkeypatch):
    import stock_analyzer.portfolio as p
    sector_candidates  = {"Healthcare": ["aaa1", "AAA2"]}
    discovery_universe = {"Healthcare & Biotech": ["aaa1", "BBB1"]}  # aaa1 dup across sources
    # BBB1 is bucket-only (not in the roster), so it needs a matching
    # TICKER_SECTORS entry to survive the 2026-09-12 filter; AAA1 reaches the
    # pool via the roster, which the filter does not touch.
    monkeypatch.setattr(p, "TICKER_SECTORS", {"BBB1": "Healthcare"})
    pool = p.diversifying_candidate_pool(
        "Healthcare", {"AAA2"},  # AAA2 held -> excluded
        sector_candidates=sector_candidates, discovery_universe=discovery_universe,
    )
    assert pool == ["AAA1", "BBB1"], (
        "must dedupe the cross-source duplicate case-insensitively, preserve "
        "roster-then-discovery order, and drop the already-held ticker"
    )


def test_diversifying_candidate_pool_discovery_bucket_filtered_to_own_sector(monkeypatch):
    """The 2026-09-12 fix's load-bearing case: Industrials and Defense share
    one discovery bucket ("Industrials & Defense" via _DIVERSIFY_TO_DISCOVERY).
    A Defense-classified ticker in that shared bucket must NOT appear in the
    Industrials pool, and vice versa — same shared-bucket shape as the real
    RTX/GD/CAT finding, using fake tickers to stay isolated from real data."""
    import stock_analyzer.portfolio as p
    monkeypatch.setattr(p, "TICKER_SECTORS", {"ZZZDEF1": "Defense", "ZZZIND1": "Industrials"})
    shared_bucket = {"Industrials & Defense": ["ZZZDEF1", "ZZZIND1"]}

    defense_pool = p.diversifying_candidate_pool(
        "Defense", set(), sector_candidates={}, discovery_universe=shared_bucket,
    )
    industrials_pool = p.diversifying_candidate_pool(
        "Industrials", set(), sector_candidates={}, discovery_universe=shared_bucket,
    )
    assert defense_pool == ["ZZZDEF1"], "Defense pool must exclude the Industrials-classified ticker"
    assert industrials_pool == ["ZZZIND1"], "Industrials pool must exclude the Defense-classified ticker"
    # The cross-card dedup guarantee: no ticker in one sector's pool also
    # appears in the other's, even though both draw from the same bucket.
    assert not (set(defense_pool) & set(industrials_pool))


def test_diversifying_candidate_pool_unmapped_bucket_ticker_excluded_from_all(monkeypatch):
    """A bucket ticker with no TICKER_SECTORS entry at all is excluded from
    every sector's pool rather than included in all of them sharing that
    bucket — the safe direction (never mislabeled) at the cost of not being
    shown until it's mapped."""
    import stock_analyzer.portfolio as p
    monkeypatch.setattr(p, "TICKER_SECTORS", {})  # ZZZUNMAPPED has no entry
    shared_bucket = {"Industrials & Defense": ["ZZZUNMAPPED"]}
    defense_pool = p.diversifying_candidate_pool(
        "Defense", set(), sector_candidates={}, discovery_universe=shared_bucket,
    )
    industrials_pool = p.diversifying_candidate_pool(
        "Industrials", set(), sector_candidates={}, discovery_universe=shared_bucket,
    )
    assert defense_pool == []
    assert industrials_pool == []


def test_diversifying_candidate_pool_roster_not_refiltered_by_ticker_sectors(monkeypatch):
    """The roster portion is trusted as-is (already sector-scoped by
    App Settings' own save-time validate_payload check) -- the 2026-09-12
    filter only applies to the discovery-bucket portion. A roster ticker with
    no TICKER_SECTORS entry (or a mismatched one) must still surface."""
    import stock_analyzer.portfolio as p
    monkeypatch.setattr(p, "TICKER_SECTORS", {})  # no entries at all
    pool = p.diversifying_candidate_pool(
        "Defense", set(), sector_candidates={"Defense": ["ZZZROSTER1"]}, discovery_universe={},
    )
    assert pool == ["ZZZROSTER1"]


# ── beta_diversifying_sectors (beta-repair Phase 3) ──────────────────────────

def test_beta_diversifying_sectors_matches_manual_intersection():
    # Derived, not hardcoded: _DIVERSIFYING_SECTORS ∩ {corr < REDEPLOY_CORR_
    # DIVERSIFIER_MAX}. Pinned against the values live in the module today —
    # if a sector's corr changes, this test documents the resulting set
    # change rather than silently drifting.
    from stock_analyzer.portfolio import (
        _DIVERSIFYING_SECTORS, _SECTOR_PROFILES, REDEPLOY_CORR_DIVERSIFIER_MAX,
        beta_diversifying_sectors,
    )
    expected = [
        s for s in _DIVERSIFYING_SECTORS
        if _SECTOR_PROFILES[s]["corr"] < REDEPLOY_CORR_DIVERSIFIER_MAX
    ]
    assert beta_diversifying_sectors() == expected
    # EV & Auto (corr 0.40, exactly at the threshold) and Enterprise Tech
    # (corr 0.45) are excluded; Healthcare/Energy/Defense/Communications/
    # Financials/Clean Energy/Industrials clear it.
    assert "EV & Auto" not in beta_diversifying_sectors()
    assert "Enterprise Tech" not in beta_diversifying_sectors()
    assert "Healthcare" in beta_diversifying_sectors()


def test_beta_diversifying_sectors_order_preserved_from_source_list():
    from stock_analyzer.portfolio import _DIVERSIFYING_SECTORS, beta_diversifying_sectors
    result = beta_diversifying_sectors()
    # Every returned sector appears in the same relative order as in
    # _DIVERSIFYING_SECTORS (a stable subsequence, not re-sorted).
    source_positions = [
        _DIVERSIFYING_SECTORS.index(s) for s in result
    ]
    assert source_positions == sorted(source_positions)


def test_beta_diversifying_sectors_respects_custom_corr_max():
    from stock_analyzer.portfolio import beta_diversifying_sectors
    # A very tight threshold excludes everything.
    assert beta_diversifying_sectors(corr_max=0.05) == []
    # A very loose threshold includes everything in _DIVERSIFYING_SECTORS.
    from stock_analyzer.portfolio import _DIVERSIFYING_SECTORS
    assert beta_diversifying_sectors(corr_max=1.0) == _DIVERSIFYING_SECTORS


def test_diversification_recommendations_never_repeats_a_ticker_across_shared_bucket_sectors(monkeypatch):
    """End-to-end reproduction of the real finding: with Industrials and
    Defense both underweight and drawing from the same shared discovery
    bucket, no non-held ticker may appear in BOTH sectors' ADD card
    candidate lists on the same call."""
    import pandas as pd
    import stock_analyzer.portfolio as p

    monkeypatch.setattr(p, "TICKER_SECTORS", {"ZZZDEF1": "Defense", "ZZZIND1": "Industrials"})
    port_df = pd.DataFrame({
        "Ticker": ["AAPL"], "Sector": ["Enterprise Tech"], "Score": [70.0],
        "Signal": ["Hold"], "P&L (%)": [5.0], "Weight (%)": [100.0],
        "Market Value": [50_000.0],
    })
    discovery_universe = {"Industrials & Defense": ["ZZZDEF1", "ZZZIND1"]}
    recs = p.diversification_recommendations(
        port_df, pd.DataFrame(), {"risk_pairs": []},
        sector_candidates={}, discovery_universe=discovery_universe,
        corr_coverage=None,
    )
    add_recs = {r["sector"]: set(r["candidates"]) for r in recs if r["type"] == "ADD"}
    defense_candidates = add_recs.get("Defense", set())
    industrials_candidates = add_recs.get("Industrials", set())
    assert not (defense_candidates & industrials_candidates), (
        "the same ticker must never surface under both the Defense and "
        "Industrials ADD cards on the same call"
    )
    assert "ZZZDEF1" in defense_candidates
    assert "ZZZIND1" in industrials_candidates


def test_diversifying_candidate_pool_respects_cap():
    from stock_analyzer.portfolio import diversifying_candidate_pool
    sector_candidates = {"Healthcare": ["A", "B", "C", "D"]}
    pool = diversifying_candidate_pool(
        "Healthcare", set(), sector_candidates=sector_candidates,
        discovery_universe={}, cap=2,
    )
    assert pool == ["A", "B"]


def test_diversification_reduce_excludes_score_withheld_from_weakest_candidates():
    """REDUCE's 'lowest conviction first' trim-candidate ranking must never
    surface a score-withheld holding (a fund/ETF or a stock mid-data-outage —
    Score is NaN post-build_portfolio_df-fix) as a 'weakest' name: there is no
    real composite to rank it by. Found by the Opus reviewer pass on the
    fundamentals-withhold consistency fix — pre-fix this crashed the sort
    ordering claim; post-fix without this guard it would render 'Score: nan/100'."""
    import pandas as pd
    from stock_analyzer.portfolio import diversification_recommendations, SECTOR_REDUCE_TRIGGER

    port_df = pd.DataFrame({
        "Ticker":         ["SOXX", "NVDA", "AMD"],
        "Sector":         ["Semiconductors"] * 3,
        "Score":          [float("nan"), 40.0, 60.0],
        "Score Available": [False, True, True],
        "Signal":         ["❔ Verdict Withheld", "🔴 Sell", "🟡 Hold"],
        "P&L (%)":        [2.0, -5.0, 3.0],
        "Weight (%)":     [SECTOR_REDUCE_TRIGGER + 10, 5.0, 5.0],
        "Market Value":   [70_000.0, 5_000.0, 5_000.0],
    })
    recs = diversification_recommendations(
        port_df, pd.DataFrame(), {"risk_pairs": []},
        sector_candidates={}, discovery_universe={}, corr_coverage=None,
    )
    reduce_recs = [r for r in recs if r["type"] == "REDUCE"]
    assert reduce_recs, "the overweight sector must still produce a REDUCE rec"
    weakest_tickers = {wt["ticker"] for wt in reduce_recs[0]["weakest_tickers"]}
    assert "SOXX" not in weakest_tickers
    assert weakest_tickers == {"NVDA", "AMD"}
    for wt in reduce_recs[0]["weakest_tickers"]:
        assert not pd.isna(wt["score"])


def test_diversification_reduce_weakest_empty_when_sector_is_entirely_score_withheld():
    """An overweight sector made up ENTIRELY of score-withheld holdings (e.g.
    a book concentrated in funds) must still surface the REDUCE rec (the
    concentration itself is real) but with an empty weakest_tickers list
    rather than a fabricated/NaN ranking — app.py's render already guards on
    `if rec["weakest_tickers"]:`."""
    import pandas as pd
    from stock_analyzer.portfolio import diversification_recommendations, SECTOR_REDUCE_TRIGGER

    port_df = pd.DataFrame({
        "Ticker":         ["SOXX", "SMH"],
        "Sector":         ["Semiconductors"] * 2,
        "Score":          [float("nan"), float("nan")],
        "Score Available": [False, False],
        "Signal":         ["❔ Verdict Withheld", "❔ Verdict Withheld"],
        "P&L (%)":        [2.0, 1.0],
        "Weight (%)":     [SECTOR_REDUCE_TRIGGER + 5, SECTOR_REDUCE_TRIGGER + 5],
        "Market Value":   [50_000.0, 50_000.0],
    })
    recs = diversification_recommendations(
        port_df, pd.DataFrame(), {"risk_pairs": []},
        sector_candidates={}, discovery_universe={}, corr_coverage=None,
    )
    reduce_recs = [r for r in recs if r["type"] == "REDUCE"]
    assert reduce_recs
    assert reduce_recs[0]["weakest_tickers"] == []


def test_diversification_pair_risk_skips_pair_when_either_side_score_withheld():
    """PAIR_RISK's weaker/stronger conviction call must never be built on a
    score-withheld (NaN) side of a correlated pair — no honest basis exists
    to call either name 'weaker,' and comparing/printing a NaN or
    misattributed score fabricates a conviction claim. Per this app's
    'recommend nothing rather than recommend wrongly' posture, the pair is
    skipped entirely rather than rendered with a fabricated comparison."""
    import pandas as pd
    from stock_analyzer.portfolio import diversification_recommendations

    port_df = pd.DataFrame({
        "Ticker":         ["SOXX", "NVDA", "AMD", "QCOM"],
        "Sector":         ["Semiconductors"] * 4,
        "Score":          [float("nan"), 40.0, 60.0, 30.0],
        "Score Available": [False, True, True, True],
        "Signal":         ["❔ Verdict Withheld", "🔴 Sell", "🟡 Hold", "🔴 Sell"],
        "P&L (%)":        [2.0, -5.0, 3.0, -2.0],
        "Weight (%)":     [5.0, 5.0, 5.0, 5.0],
        "Market Value":   [5_000.0, 5_000.0, 5_000.0, 5_000.0],
    })
    div_result = {
        "risk_pairs": [
            # SOXX side withheld -> must be skipped entirely.
            {"t1": "SOXX", "t2": "NVDA", "corr": 0.9, "level": "danger"},
            # Both sides measured -> must still fire normally (regression guard).
            {"t1": "AMD", "t2": "QCOM", "corr": 0.85, "level": "danger"},
        ],
    }
    recs = diversification_recommendations(
        port_df, pd.DataFrame(), div_result,
        sector_candidates={}, discovery_universe={}, corr_coverage={"n_obs": 60},
    )
    pair_recs = [r for r in recs if r["type"] == "PAIR_RISK"]
    pairs_seen = {(r["t1"], r["t2"]) for r in pair_recs}
    assert ("SOXX", "NVDA") not in pairs_seen
    assert ("AMD", "QCOM") in pairs_seen
    amd_qcom = next(r for r in pair_recs if (r["t1"], r["t2"]) == ("AMD", "QCOM"))
    assert not pd.isna(amd_qcom["weaker_score"])
    assert amd_qcom["weaker"] == "QCOM"  # QCOM (30.0) <= AMD (60.0)


# NOTE — a test asserting CEG/VST stay out of the Clean Energy pool was written
# and then DELETED rather than shipped, because it did not guard what it
# claimed. It checked pool POSITION, but both consuming surfaces re-rank by
# composite (annotate_add_candidates' `(tier, -score)`) before displaying the
# top 3, so pool order survives only as a tiebreak. Writing a guard that looks
# like protection but isn't is worse than having none.
# Current state, stated plainly: removing the three micro-caps promoted VST
# into the pool (it was previously cut by DIVERSIFY_SCAN_CAP). That is accepted
# — VST is a legitimate member of a bucket named "Clean Energy & Utilities",
# and it is a POOL candidate, not a roster name the app asserts as the sector's
# representative. _SECTOR_PROFILES["Clean Energy"]["corr"] is unchanged from
# HEAD, so no correlation claim moved. If VST/CEG ever need to be genuinely
# excluded, that requires a per-sector deny-list inside
# diversifying_candidate_pool — not an ordering trick and not a position test.


def test_ticker_sectors_values_are_rate_known_or_a_documented_gap():
    # Companion to the _SECTOR_IMPACT invariant in tests/test_scanner.py.
    # These curated labels have no RATE_SENSITIVITY key; since 2026-08-16
    # they degrade honestly to None -> "Unknown" rather than a fabricated
    # "+0.00". Pinned so a NEW gap can't appear silently.
    from stock_analyzer.macro import RATE_SENSITIVITY
    from stock_analyzer.portfolio import TICKER_SECTORS
    known_gap = {
        "Industrials", "Communications", "Consumer Staples & Retail",
        # Added 2026-09-02 (F-240 follow-up) — Materials/Real Estate were
        # deliberately scoped to _SECTOR_IMPACT/SECTOR_ETF/_SECTOR_PROFILES
        # only; RATE_SENSITIVITY is a separate, not-yet-made policy call.
        # Utilities REMOVED from this gap 2026-09-15 (F-274 follow-on) --
        # RATE_SENSITIVITY["Utilities"] = -0.50 is now set, closing that gap.
        "Materials", "Real Estate",
    }
    unknown = sorted({v for v in TICKER_SECTORS.values()} - set(RATE_SENSITIVITY) - known_gap)
    assert not unknown, f"new sector labels with no rate-sensitivity score: {unknown}"


def test_ticker_sectors_2026_09_23_discovery_universe_gap_closed():
    """Phase 3 C3 (data-foundation-strategy.md): 29 tickers sitting in
    discovery_universe had no TICKER_SECTORS entry at all, so a Movers-sourced
    pick in any of them fell back to the raw provider GICS string -- unknown
    to _SECTOR_IMPACT/RATE_SENSITIVITY -- and a sector-blocking macro event
    could never suppress it via the Movers path even though a curated peer
    correctly would be. Locks in all 29 additions the same way this project's
    prior 5 TICKER_SECTORS-expansion commits did (2026-09-01/09-02/09-15)."""
    from stock_analyzer.portfolio import TICKER_SECTORS, resolve_sector

    expected = {
        "GOOG": "AI & Cloud",
        "ALB": "Materials", "NEM": "Materials", "CCJ": "Materials",
        "KMI": "Energy", "MPC": "Energy", "PSX": "Energy", "SLB": "Energy",
        "VLO": "Energy", "WMB": "Energy",
        "CVS": "Healthcare", "GILD": "Healthcare", "HCA": "Healthcare",
        "HIMS": "Healthcare", "SYK": "Healthcare", "VRTX": "Healthcare",
        "DE": "Industrials", "EMR": "Industrials", "ETN": "Industrials",
        "FDX": "Industrials", "HON": "Industrials", "ITW": "Industrials",
        "MMM": "Industrials", "PH": "Industrials", "PWR": "Industrials",
        "UNP": "Industrials", "UPS": "Industrials",
        "CEG": "Utilities", "VST": "Utilities",
    }
    assert len(expected) == 29
    for ticker, sector in expected.items():
        assert TICKER_SECTORS.get(ticker) == sector, (
            f"{ticker} must resolve to {sector!r} via the curated map"
        )
        assert resolve_sector(ticker) == sector, (
            f"{ticker} must resolve to {sector!r} via resolve_sector too"
        )


def test_ticker_sectors_csgp_curated_real_estate():
    """CsgpUncurated (2026-12-13): held CSGP had no curated sector, so the
    weekly data-quality email flagged it and its sector came from the
    provider fallback. Owner 2026-12-13: Real Estate. Pinned so a later edit
    can't drop it silently."""
    from stock_analyzer.portfolio import TICKER_SECTORS, resolve_sector

    assert TICKER_SECTORS.get("CSGP") == "Real Estate"
    assert resolve_sector("CSGP") == "Real Estate"
    # Curated wins over a provider label that disagrees.
    assert resolve_sector("CSGP", "Technology") == "Real Estate"


def test_ticker_sectors_cpa_curated_industrials():
    """CPA (2026-12-17): held Copa Holdings had no curated sector (🩺 System
    Trust ⑦ "Held tickers with no curated sector"), so it fell back to the
    provider sector or "Other", which the sector ceiling and macro sector checks
    can't see. Owner 2026-12-17: Industrials. Pinned so a later edit can't drop
    it silently."""
    from stock_analyzer.portfolio import TICKER_SECTORS, resolve_sector

    assert TICKER_SECTORS.get("CPA") == "Industrials"
    assert resolve_sector("CPA") == "Industrials"
    assert resolve_sector("CPA", "Other") == "Industrials"


def test_ticker_sectors_sndk_curated_semiconductors():
    """SNDK (2026-12-18): held SanDisk had no curated sector (🩺 System Trust ⑦
    "Held tickers with no curated sector"), so it took Yahoo's broad
    "Technology" label (deliberately untranslated) or "Other", outside the
    Semiconductors weight the sector ceiling reads. Owner 2026-12-18:
    Semiconductors, with MU. The provider label must not win over the map."""
    from stock_analyzer.portfolio import TICKER_SECTORS, resolve_sector

    assert TICKER_SECTORS.get("SNDK") == "Semiconductors"
    assert resolve_sector("SNDK") == "Semiconductors"
    assert resolve_sector("SNDK", "Technology") == "Semiconductors"
    assert resolve_sector("SNDK", "Other") == "Semiconductors"


# ─── Discovery-universe macro-gate coverage — RETIRED 2026-09-01 ────────────
# `DISCOVERY_UNIVERSE`, the module-level dict these content checks (curated-
# sector coverage / macro-rate-known values / the specific removals-and-
# retentions diff) used to read directly, was deleted by App Settings
# Commit 3. The underlying invariant (a Movers-sourced pick must resolve to a
# curated, macro/rate-known TICKER_SECTORS sector) is unchanged in principle,
# but there is no longer a code-level artifact for a unit test to check it
# against — the roster is now DB-backed and edited through ⚙️ App Settings.
# See the identical retirement note above `diversifying_candidate_pool`'s
# tests for the same reasoning.


# ── classify_book_corr ────────────────────────────────────────────────────────
# Shared state classifier behind BOTH the Rebalancer redeploy card's
# "correlation to your book" label and the Diversification Advisor ADD card's
# per-candidate live corr caption — a candidate must land in the same band on
# both surfaces. Never fabricate a band for a missing/invalid reading.

def test_classify_book_corr_none_is_na():
    assert classify_book_corr(None) == "na"


def test_classify_book_corr_nan_is_na():
    assert classify_book_corr(float("nan")) == "na"


def test_classify_book_corr_at_diversifier_max_is_partial_not_diversifier():
    # Boundary is a strict `<`, so exactly at the max is NOT a diversifier.
    assert classify_book_corr(REDEPLOY_CORR_DIVERSIFIER_MAX) == "partial"


def test_classify_book_corr_just_below_diversifier_max_is_diversifier():
    assert classify_book_corr(REDEPLOY_CORR_DIVERSIFIER_MAX - 0.0001) == "diversifier"


def test_classify_book_corr_at_correlated_min_is_correlated():
    # Boundary is `>=`, so exactly at the min IS correlated.
    assert classify_book_corr(REDEPLOY_CORR_CORRELATED_MIN) == "correlated"


def test_classify_book_corr_just_below_correlated_min_is_partial():
    assert classify_book_corr(REDEPLOY_CORR_CORRELATED_MIN - 0.0001) == "partial"


def test_classify_book_corr_negative_correlation_is_the_strongest_diversifier():
    assert classify_book_corr(-0.3) == "diversifier"


def test_classify_book_corr_reproduces_pre_migration_rebalancer_corr_label_state():
    # Captures the Rebalancer redeploy card's `_corr_label` closure logic
    # EXACTLY as it read before the 2026-08 migration onto this shared
    # function (app.py, "Correlation-to-book for the displayed names only"
    # section): `not isinstance(cv, (int, float))` -> na; `cv < MAX` ->
    # diversifier; `cv >= MIN` -> correlated; else -> partial. This sweep
    # backs the migration's behavior-preservation claim mechanically — if
    # classify_book_corr ever drifts from this band logic, this test catches
    # it even though the closure itself no longer contains the inline logic.
    # NOTE: NaN is deliberately excluded from this sweep. The pre-migration
    # closure had a latent bug on NaN input (`nan < MAX` and `nan >= MIN` are
    # both False in Python, so it fell through to "partial" instead of
    # "n/a") — but `correlation_to_portfolio()` already NaN-guards before
    # returning, so the closure never actually received a NaN in practice.
    # classify_book_corr correctly treats NaN as "na" (see the dedicated
    # test above) rather than reproducing that unexercised bug.
    def _pre_migration_corr_label_state(cv):
        if not isinstance(cv, (int, float)):
            return "na"
        if cv < REDEPLOY_CORR_DIVERSIFIER_MAX:
            return "diversifier"
        if cv >= REDEPLOY_CORR_CORRELATED_MIN:
            return "correlated"
        return "partial"

    sweep = [
        None, "not-a-number",
        -1.0, -0.5, -0.01, 0.0, 0.01,
        REDEPLOY_CORR_DIVERSIFIER_MAX - 0.01, REDEPLOY_CORR_DIVERSIFIER_MAX,
        REDEPLOY_CORR_DIVERSIFIER_MAX + 0.01, 0.5,
        REDEPLOY_CORR_CORRELATED_MIN - 0.01, REDEPLOY_CORR_CORRELATED_MIN,
        REDEPLOY_CORR_CORRELATED_MIN + 0.01, 1.0,
    ]
    for cv in sweep:
        assert classify_book_corr(cv) == _pre_migration_corr_label_state(cv), (
            f"classify_book_corr diverged from pre-migration _corr_label at cv={cv!r}"
        )


# ── expected_beta_after_add ────────────────────────────────────────────────────
# Backs the Diversification Advisor ADD card's "expected portfolio beta impact"
# display (app.py's Signals & Advice diversification tab) — a pure additive-
# direction mirror of risk_advisor.py's trim-side weighted-average beta formula.

def test_expected_beta_after_add_lowers_beta_for_a_low_beta_candidate():
    new_beta = expected_beta_after_add(1.5, 100_000.0, 20_000.0, 0.5)
    assert new_beta == pytest.approx(1.33, abs=0.01)
    assert new_beta < 1.5


def test_expected_beta_after_add_raises_beta_for_a_high_beta_candidate():
    new_beta = expected_beta_after_add(1.5, 100_000.0, 20_000.0, 2.5)
    assert new_beta == pytest.approx(1.67, abs=0.01)
    assert new_beta > 1.5


def test_expected_beta_after_add_current_beta_none_is_none():
    assert expected_beta_after_add(None, 100_000.0, 20_000.0, 1.2) is None


def test_expected_beta_after_add_candidate_beta_none_is_none():
    assert expected_beta_after_add(1.5, 100_000.0, 20_000.0, None) is None


def test_expected_beta_after_add_zero_or_negative_current_value_is_none():
    assert expected_beta_after_add(1.5, 0.0, 20_000.0, 1.2) is None
    assert expected_beta_after_add(1.5, -1_000.0, 20_000.0, 1.2) is None


def test_expected_beta_after_add_none_current_value_is_none():
    assert expected_beta_after_add(1.5, None, 20_000.0, 1.2) is None


def test_expected_beta_after_add_nonpositive_new_total_is_none():
    # A negative add_dollars large enough to zero out (or invert) the total —
    # e.g. a caller passing a withdrawal rather than an addition — must not
    # fabricate a beta from a nonsensical denominator.
    assert expected_beta_after_add(1.5, 1_000.0, -2_000.0, 1.2) is None


def test_expected_beta_after_add_mirrors_risk_advisor_trim_formula_in_reverse():
    """Cross-check against risk_advisor.py's trim-side formula (~line 238):

        new_beta = (beta - w_i*b_i*f) / (1 - w_i*f)

    Trim $X of a beta-2.0 position out of the book, then add the SAME $X of a
    SAME-beta candidate back in — the portfolio beta should return almost
    exactly to its pre-trim value, proving the two formulas are mirror images
    of the same weighted-average identity rather than independently invented.
    """
    beta = 1.5
    pv = 100_000.0
    w_i = 0.20   # top contributor's weight as a fraction of the book
    b_i = 2.0    # top contributor's beta
    f = 0.50     # sell fraction (matches risk_advisor.py's hardcoded 50%)
    trim_dollars = pv * w_i * f

    new_beta_after_trim = round((beta - w_i * b_i * f) / (1 - w_i * f), 2)
    pv_after_trim = pv - trim_dollars

    restored = expected_beta_after_add(new_beta_after_trim, pv_after_trim, trim_dollars, b_i)

    assert restored == pytest.approx(beta, abs=0.01)


# ── SECTOR_ETF coverage ────────────────────────────────────────────────────────
# 2026-08-21 follow-up: Industrials/Communications (added to SECTOR_UNIVERSE
# 2026-08-16) had no SECTOR_ETF entry, so their names could never register in
# daily_briefing's top-3 "leading sectors" (built by fetching returns only for
# SECTOR_ETF.values()) and could never receive _sector_bonus's +5 ranking
# bonus. Fixed by adding both; this test pins the fix and guards against a
# future SECTOR_UNIVERSE addition silently reopening the same gap.

def test_industrials_and_communications_have_a_sector_etf():
    assert SECTOR_ETF.get("Industrials") == "XLI"
    assert SECTOR_ETF.get("Communications") == "XLC"


# Frozen snapshot of scanner's former module-level SECTOR_UNIVERSE bucket
# LABEL set — App Settings (docs/plans/app-settings.md) Commit 3 deleted that
# dict; the scan universe is now DB-backed. The bucket/label STRUCTURE is
# locked in the ⚙️ App Settings v1 editor (only ticker membership is
# UI-editable — design doc Q3), so this label set stays a valid, permanent
# fixture until a reviewed code+DB change adds a new bucket — unlike ticker
# membership, which the UI can freely change and which this file no longer
# tests directly (see the retirement note above the diversification-roster
# tests for the identical reasoning).
_SECTOR_UNIVERSE_BUCKET_LABELS = {
    "AI & Cloud", "Cybersecurity", "Semiconductors", "Consumer Tech",
    "AI & Data Platforms", "EV & Clean Energy", "Healthcare & Biotech",
    "Financials & Fintech", "Enterprise Tech", "Defense & Aerospace",
    "Industrials", "Communications", "Energy", "Consumer Staples & Retail",
}


def test_every_scanner_sector_universe_bucket_has_a_sector_etf():
    """`_sector_bonus` (daily_briefing.py) matches a candidate's sector against
    EVERY alias a leading ETF represents (not just a first-key-wins display
    name) via SUBSTRING containment. Before 2026-08-25, the leading-sectors
    list reverse-resolved an ETF back to a SINGLE sector name via
    `next((k for k, v in SECTOR_ETF.items() if v == _etf), _etf)` — first key
    wins per duplicate ETF value. `IGV` has three keys ("AI & Cloud", "AI &
    Data", "Enterprise Tech"), so only "AI & Cloud" was EVER emitted when IGV
    led — "AI & Data Platforms"/"Enterprise Tech" tickers could never get the
    +5 ranking bonus. Fixed by carrying an "aliases" list (every key sharing
    that ETF) alongside the single display name, and having `_sector_bonus`
    check all aliases, not just one. A new `"Consumer Staples & Retail": "XRT"`
    SECTOR_ETF entry closed the third gap (no key at all was a substring
    before). All three previously-allowlisted gaps are now closed — this test
    asserts every sector-universe bucket has SOME SECTOR_ETF key (checking
    the FULL key set, not deduped per unique ETF value, since every key is
    now individually reachable via the aliases mechanism) as a substring.

    If this test ever fails again, that's a genuinely new, real gap needing
    its own SECTOR_ETF entry — not a reason to bring the allowlist back."""
    missing = [
        sec for sec in _SECTOR_UNIVERSE_BUCKET_LABELS
        if not any(name in sec for name in SECTOR_ETF)
    ]
    assert not missing, (
        f"sector-universe bucket(s) with no SECTOR_ETF key as a substring — "
        f"these can never register as a 'leading sector' or get the +5 "
        f"ranking bonus: {missing}"
    )


def test_sector_etf_igv_aliases_all_reachable_via_substring():
    """Regression guard for the 2026-08-25 fix itself: pins that all three
    SECTOR_ETF keys sharing IGV ("AI & Cloud", "AI & Data", "Enterprise
    Tech") are each individually present in SECTOR_ETF (the precondition
    _sector_bonus's alias mechanism depends on) — catches a future edit that
    accidentally removes one of the three without noticing the collision it
    was resolving."""
    igv_keys = {k for k, v in SECTOR_ETF.items() if v == "IGV"}
    assert igv_keys == {"AI & Cloud", "AI & Data", "Enterprise Tech"}


def test_sector_etf_consumer_staples_retail_does_not_collide():
    """Consumer Staples & Retail's XRT must not collide with an existing
    ETF (XLY/XLP), which would recreate the exact bug this session fixed."""
    assert SECTOR_ETF["Consumer Staples & Retail"] == "XRT"
    _other_users = [k for k, v in SECTOR_ETF.items() if v == "XRT" and k != "Consumer Staples & Retail"]
    assert not _other_users, f"XRT unexpectedly shared with: {_other_users}"


class TestGateBasisAndGateWeight:
    """F-260 Phase 0 (2026-08-28). These two were inline in app.py's Home
    branch, so the post-trade republisher rebuilt port_df without them —
    "Gate Weight (%)" silently vanished from `_port_df_enriched` after every
    trade, and `_acct_gate_cache` kept describing the pre-trade book. Extracted
    so Home and the republisher cannot fork the concentration gate's own
    denominator: a basis that depended on which page you last visited would be
    a real gate defect, not a cosmetic one.
    """

    def _df(self, values=(100.0, 300.0)):
        total = sum(values)
        return pd.DataFrame({
            "Ticker": [f"T{i}" for i in range(len(values))],
            "Market Value": list(values),
            "Weight (%)": [v / total * 100 for v in values],
        })

    def test_denom_is_total_market_value(self):
        assert portfolio.gate_basis(self._df())["denom"] == 400.0

    def test_basis_is_equity_and_never_over_levered(self):
        """Pins the 2026-07-09 POLICY reversal: gates read plain equity weight,
        never net capital. Leverage is awareness-only and must never gate."""
        b = portfolio.gate_basis(self._df())
        assert b["basis"] == "equity"
        assert b["over_levered"] is False

    def test_shape_matches_the_acct_gate_cache_contract_exactly(self):
        assert set(portfolio.gate_basis(self._df())) == {"denom", "basis", "over_levered"}

    def test_gate_weight_equals_weight_under_the_equity_basis(self):
        df = portfolio.attach_gate_weight(self._df())
        assert list(df["Gate Weight (%)"]) == list(df["Weight (%)"])

    def test_empty_frame_yields_zero_denom_and_no_fabricated_column(self):
        """A 0x0 frame has NO columns — `port_df["Market Value"]` would raise.
        Home never hits this (it st.stop()s first); the republisher does, on a
        full liquidation. An absent Gate Weight column is every consumer's
        documented fallback; a fabricated one would not be."""
        empty = pd.DataFrame()
        assert portfolio.gate_basis(empty)["denom"] == 0.0
        assert "Gate Weight (%)" not in portfolio.attach_gate_weight(empty).columns

    def test_none_and_malformed_never_raise(self):
        for junk in (None, pd.DataFrame({"Ticker": ["A"]})):
            assert portfolio.gate_basis(junk)["denom"] == 0.0
            portfolio.attach_gate_weight(junk)

    def test_zero_denom_is_no_measurable_equity_not_no_concentration(self):
        """Documents the caller contract the docstring states: 0.0 must never
        be read as 'concentration checked and found fine'."""
        assert portfolio.gate_basis(pd.DataFrame())["denom"] == 0.0

    def test_nan_market_values_degrade_to_zero_rather_than_nan(self):
        """A NaN denominator would propagate into every weight comparison and
        silently make each `>=` ceiling test False — a gate that cannot fire."""
        df = pd.DataFrame({"Market Value": [float("nan")], "Weight (%)": [100.0]})
        assert portfolio.gate_basis(df)["denom"] == 0.0


class TestRefreshOutcome:
    """F-260 Phase 0. The branch this replaces was `if not port_df.empty:` in
    app.py, which has no unit coverage — so the two states below, which mean
    opposite things, were indistinguishable and BOTH silently kept the
    pre-trade portfolio value."""

    _POPULATED = None  # built per-test; a 0x0 frame has no columns

    def test_no_holdings_is_liquidated_not_outage(self):
        assert portfolio.refresh_outcome([], pd.DataFrame()) == "liquidated"

    def test_holdings_present_but_unpriced_is_outage_not_liquidated(self):
        """The distinction the whole fix rests on: this must NOT publish 0.0,
        because the book was not measured — it failed to load."""
        assert portfolio.refresh_outcome([{"Ticker": "A"}], pd.DataFrame()) == "outage"

    def test_normal_rebuild_is_ok(self):
        df = pd.DataFrame({"Market Value": [10.0], "Weight (%)": [100.0]})
        assert portfolio.refresh_outcome([{"Ticker": "A"}], df) == "ok"

    def test_the_three_outcomes_are_mutually_exclusive_and_total(self):
        cases = [([], pd.DataFrame()), ([{"Ticker": "A"}], pd.DataFrame()),
                 ([{"Ticker": "A"}], pd.DataFrame({"Market Value": [1.0]}))]
        got = [portfolio.refresh_outcome(h, d) for h, d in cases]
        assert got == ["liquidated", "outage", "ok"]
        assert len(set(got)) == 3

    def test_none_port_df_is_outage_when_holdings_exist(self):
        assert portfolio.refresh_outcome([{"Ticker": "A"}], None) == "outage"

    def test_liquidation_wins_over_a_none_frame(self):
        """No holdings means liquidated regardless of the frame — there is
        nothing that COULD have been priced, so it is not an outage."""
        assert portfolio.refresh_outcome([], None) == "liquidated"


class TestLiquidationReachesTheExistingSizingRefusal:
    """Composition test: proves the Phase 0 fix lands on F-261's refusal rather
    than needing a new one. Selling the last position now publishes 0.0, and
    0.0 must produce the "portfolio" reason — a stale POSITIVE value would
    produce None ("I would size"), which is the defect."""

    def test_zero_book_refuses_to_size(self):
        from stock_analyzer.risk import sizing_unavailable_reason
        assert sizing_unavailable_reason(portfolio_value=0.0, entry=100.0, stop=90.0) == "portfolio"

    def test_a_stale_positive_book_would_have_sized_which_is_the_bug(self):
        """Documents WHY the empty-book branch mattered: with the pre-trade
        value still in place, nothing refuses."""
        from stock_analyzer.risk import sizing_unavailable_reason
        assert sizing_unavailable_reason(portfolio_value=24500.0, entry=100.0, stop=90.0) is None


# ── correlation_sample_state: the ONE thin-sample predicate (C1 refactor) ───

_NAN = float("nan")


@pytest.mark.parametrize("cov,expected", [
    (None, "unknown"), ("abc", "unknown"), ({}, "unknown"),
    ({"n_obs": None}, "unknown"), ({"n_obs": "125"}, "unknown"),
    ({"n_obs": _NAN}, "unknown"), ({"n_obs": 25.0}, "unknown"),
    ({"n_obs": 0}, "thin"), ({"n_obs": 19}, "thin"),
    ({"n_obs": 20}, "trusted"), ({"n_obs": 125}, "trusted"),
    ({"n_obs": np.int64(125)}, "trusted"), ({"n_obs": np.int64(5)}, "thin"),
])
def test_correlation_sample_state_table(cov, expected):
    assert portfolio.correlation_sample_state(cov) == expected


def test_correlation_sample_state_bool_guard_is_load_bearing(monkeypatch):
    # With the floor at 1, True==1 would read "trusted" and False==0 "thin"
    # unless the bool guard rejects them -- at floor 20 this would be vacuous.
    monkeypatch.setattr(portfolio, "CORR_MIN_OBS_TRUSTED", 1)
    assert portfolio.correlation_sample_state({"n_obs": 5}) == "trusted"   # contrast
    assert portfolio.correlation_sample_state({"n_obs": 0}) == "thin"      # contrast
    for b in (True, False, np.bool_(True), np.bool_(False)):
        assert portfolio.correlation_sample_state({"n_obs": b}) == "unknown"


def test_correlation_sample_state_floor_is_strict_less_than_and_live(monkeypatch):
    monkeypatch.setattr(portfolio, "CORR_MIN_OBS_TRUSTED", 7)
    assert portfolio.correlation_sample_state({"n_obs": 7}) == "trusted"
    assert portfolio.correlation_sample_state({"n_obs": 6}) == "thin"


@pytest.mark.parametrize("unchecked", [None, [], ["X"], (), "abc"])
@pytest.mark.parametrize("cov", [
    None, {}, {"n_obs": None}, {"n_obs": True}, {"n_obs": 0}, {"n_obs": 19},
    {"n_obs": 20}, {"n_obs": 125}, {"n_obs": 25.0}, {"n_obs": np.int64(125)},
])
def test_correlation_claim_verified_equivalence_sweep(unchecked, cov):
    def legacy(u, c):
        if not isinstance(u, (list, tuple)) or len(u) != 0:
            return False
        if not isinstance(c, dict):
            return False
        n = c.get("n_obs")
        if isinstance(n, bool) or not isinstance(n, int):
            return False
        return n >= portfolio.CORR_MIN_OBS_TRUSTED
    got = portfolio.correlation_claim_verified(unchecked, cov)
    if isinstance(cov, dict) and isinstance(cov.get("n_obs"), np.int64):
        # the ONE intended difference: np.int64 is now a real integer
        assert got == (isinstance(unchecked, (list, tuple)) and len(unchecked) == 0
                       and cov["n_obs"] >= 20)
    else:
        assert got == legacy(unchecked, cov)
    # positive contrast so the sweep is never all-False
    assert portfolio.correlation_claim_verified([], {"n_obs": 125}) is True


# ── correlation_flat (2026-10-13, owner decision: exclude & disclose) ────────

def _flat_matrix():
    t = ["AAA", "BBB", "FLAT"]
    m = [[1.0, 0.30, np.nan], [0.30, 1.0, np.nan], [np.nan, np.nan, np.nan]]
    return _corr_df(m, t)


_TRUSTED = {"n_obs": 119}


def test_correlation_flat_names_a_held_zero_variance_ticker():
    assert portfolio.correlation_flat(_flat_matrix(), ["aaa", "BBB", " flat "], _TRUSTED) == ["FLAT"]


def test_correlation_flat_returns_empty_when_nothing_is_flat():
    m = _corr_df([[1.0, 0.3], [0.3, 1.0]], ["AAA", "BBB"])
    assert portfolio.correlation_flat(m, ["AAA", "BBB"], _TRUSTED) == []


def test_correlation_flat_ignores_a_flat_column_that_is_not_held():
    assert portfolio.correlation_flat(_flat_matrix(), ["AAA", "BBB"], _TRUSTED) == []


@pytest.mark.parametrize("cov", [None, {}, {"n_obs": None}, {"n_obs": 1}, {"n_obs": 0},
                                 {"n_obs": "119"}, {"n_obs": 119.0}])
def test_correlation_flat_cannot_tell_on_an_unknown_or_sub_2_sample(cov):
    # Below 2 shared returns EVERY diagonal is NaN, so "flat" is unanswerable --
    # None, never a list naming every holding. A str/float is not a count.
    assert portfolio.correlation_flat(_flat_matrix(), ["AAA", "BBB", "FLAT"], cov) is None


def test_correlation_flat_accepts_a_numpy_integer_count():
    # Matches correlation_sample_state's numbers.Integral rule: an np.int64
    # n_obs must not silently drop the disclosure (review 2026-10-13).
    assert portfolio.correlation_flat(
        _flat_matrix(), ["AAA", "BBB", "FLAT"], {"n_obs": np.int64(119)}) == ["FLAT"]


@pytest.mark.parametrize("corr_df, held", [(None, ["AAA"]), (pd.DataFrame(), ["AAA"]),
                                           ("FLATM", None), ("FLATM", []), ("FLATM", ["  "])])
def test_correlation_flat_none_on_missing_inputs(corr_df, held):
    corr_df = _flat_matrix() if isinstance(corr_df, str) else corr_df
    assert portfolio.correlation_flat(corr_df, held, _TRUSTED) is None


def test_flat_holding_end_to_end_through_the_real_chain():
    """Real correlation_matrix/coverage on a book with a never-moving price.
    The flat name is named, verification is NOT blocked (owner decision), and
    the score comes from the real pair only."""
    idx = pd.bdate_range("2026-01-01", periods=120)
    rng = np.random.default_rng(1)
    a = pd.Series(100 * np.cumprod(1 + rng.normal(0, .01, 120)), idx)
    b = pd.Series(100 * np.cumprod(1 + rng.normal(0, .01, 120)), idx)
    flat = pd.Series(1.0, idx)
    held = {t: {"df": pd.DataFrame({"Close": s})} for t, s in [("AAA", a), ("BBB", b), ("FLAT", flat)]}
    corr = portfolio.correlation_matrix(held)
    cov = portfolio.correlation_coverage(held)
    tickers = ["AAA", "BBB", "FLAT"]
    unchecked = portfolio.correlation_unchecked(corr, tickers)
    assert portfolio.correlation_flat(corr, tickers, cov) == ["FLAT"]
    assert unchecked == []
    assert portfolio.correlation_claim_verified(unchecked, cov) is True
    real_pair = portfolio.diversification_score(corr.loc[["AAA", "BBB"], ["AAA", "BBB"]])
    assert portfolio.diversification_score(corr)["score"] == real_pair["score"]

    # Two holdings, one flat: verification still passes, but there is no
    # finite pair, so there is no score (was a fabricated 50.0).
    held2 = {"AAA": held["AAA"], "FLAT": held["FLAT"]}
    corr2 = portfolio.correlation_matrix(held2)
    cov2 = portfolio.correlation_coverage(held2)
    assert portfolio.correlation_claim_verified(
        portfolio.correlation_unchecked(corr2, ["AAA", "FLAT"]), cov2) is True
    assert portfolio.diversification_score(corr2)["score"] is None


def test_diversify_add_skip_below_target():
    # The Diversification ADD card renders the gap as "-{gap_pct}pp vs target";
    # gap_pct is positive only while a sector skipped at DIVERSIFY_ADD_SKIP_PCT
    # sits below DIVERSIFY_ADD_TARGET_PCT. Reversing them would print "--x.xpp".
    from stock_analyzer.constants import DIVERSIFY_ADD_SKIP_PCT, DIVERSIFY_ADD_TARGET_PCT
    assert DIVERSIFY_ADD_SKIP_PCT < DIVERSIFY_ADD_TARGET_PCT


# ── rebalance_actions trim sizing (fixed 2026-10-23) ─────────────────────────

def _trim_book(w_top, pnl=40.0, price=100.0):
    """5-position book where AAA has weight `w_top`% and the rest split evenly."""
    book = 100_000.0
    rows = []
    rest = (100.0 - w_top) / 4
    for t, w in [("AAA", w_top)] + [(f"B{i}", rest) for i in range(4)]:
        rows.append({
            "Ticker": t, "Weight (%)": w, "P&L (%)": pnl if t == "AAA" else 0.0,
            "Price": price, "Shares": book * w / 100 / price, "Signal": "Hold",
            "Score": 50.0, "Stop": 90.0, "Stop Type": "ATR",
            "Gap to Stop (%)": 10.0, "Market Value": book * w / 100,
            "Avg Cost": 80.0,
        })
    return pd.DataFrame(rows), book


def _trim_act(df):
    return next((a for a in portfolio.rebalance_actions(df)
                 if a["type"] == "trim" and a["ticker"] == "AAA"), None)


@pytest.mark.parametrize("w", [20.0, 25.0])
def test_trim_sizes_book_fraction_to_ceiling(w):
    df, book = _trim_book(w)
    act = _trim_act(df)
    expected = book * (w - SINGLE_NAME_CEILING) / 100
    assert act["trim_val"] == pytest.approx(expected)
    assert act["trim_shares"] == int(expected / 100.0)


def test_trim_sub_one_share_keeps_action_with_zero_shares():
    df, _ = _trim_book(20.0, price=10_000.0)   # excess $5,000 < one share
    act = _trim_act(df)
    assert act is not None
    assert act["trim_shares"] == 0
    assert act["trim_val"] == pytest.approx(5_000.0)


def test_trim_unsized_is_low_urgency_sized_false():
    df, _ = _trim_book(20.0, price=10_000.0)
    act = _trim_act(df)
    assert act["urgency"] == "low" and act["sized"] is False


def test_trim_sized_is_medium_urgency_sized_true():
    df, _ = _trim_book(20.0)
    act = _trim_act(df)
    assert act["urgency"] == "medium" and act["sized"] is True


def test_trim_boundaries_unchanged():
    from stock_analyzer.constants import REBALANCE_TRIM_PNL_PCT, SINGLE_NAME_TRIM_TRIGGER
    df, _ = _trim_book(SINGLE_NAME_TRIM_TRIGGER)
    assert _trim_act(df) is None
    # A4 C3a-ii (owner Q4 2026-12-22): no gain condition any more; the card fires on the shared
    # rule (strictly above the trigger), whatever the gain.
    df, _ = _trim_book(20.0, pnl=REBALANCE_TRIM_PNL_PCT)
    assert _trim_act(df) is not None


# ── alerts() — U8: rating-change flag is one shared watch-only warning ───────

def _rev_alerts(alert_list):
    return [a for a in alert_list if a["category"] == "revisions" and "🎯" not in a["msg"]]


def _rev_held(net, ups, dns, extra=None):
    d = {"revisions": {"net": net, "upgrades_90d": ups, "downgrades_90d": dns}}
    d.update(extra or {})
    return {"AAA": d}


def test_alerts_rating_flag_net_minus2_is_warning_with_shared_wording():
    from stock_analyzer import revision_flag
    held = _rev_held(-2, 0, 2)
    result = alerts(_one_holding_port_df("AAA"), held)
    hits = _rev_alerts(result)
    assert len(hits) == 1 and hits[0]["level"] == "warning"
    assert revision_flag.flag_line(revision_flag.read(held["AAA"])) in hits[0]["msg"]
    assert "rating changes, not earnings-estimate cuts" in hits[0]["msg"]
    assert "conviction fading" not in hits[0]["msg"]
    assert not any(a["level"] == "danger" for a in result)


def test_alerts_rating_flag_net_minus3_never_danger():
    result = alerts(_one_holding_port_df("AAA"), _rev_held(-3, 0, 3))
    hits = _rev_alerts(result)
    assert len(hits) == 1 and hits[0]["level"] == "warning"
    assert sum(1 for a in result if a["level"] == "danger") == 0


def test_alerts_rating_flag_net_minus1_no_alert():
    assert _rev_alerts(alerts(_one_holding_port_df("AAA"), _rev_held(-1, 1, 2))) == []


def test_alerts_rating_flag_unknown_or_missing_never_fires():
    port = _one_holding_port_df("AAA")
    assert _rev_alerts(alerts(port, {"AAA": {}})) == []
    assert _rev_alerts(alerts(port, {"AAA": {"revisions": {}}})) == []
    assert _rev_alerts(alerts(port, {"AAA": {"revisions": {"net": None}}})) == []
    snap = {"AAA": {"revisions": {"net": -5, "basis": "consensus_snapshot"}}}
    assert _rev_alerts(alerts(port, snap)) == []


def test_alerts_rating_flag_skips_warning_pt_cut_only():
    pt = {"AAA": {"level": "warning", "pct_change": -0.09,
                  "compare_target": 100.0, "newest_target": 91.0}}
    result = alerts(_one_holding_port_df("AAA"), _rev_held(-2, 0, 2), pt_cut_signals=pt)
    assert _pt_alerts(result) == []
    assert len(_rev_alerts(result)) == 1
    # without the flag the PT cut still fires
    assert len(_pt_alerts(alerts(_one_holding_port_df("AAA"), {"AAA": {}}, pt_cut_signals=pt))) == 1


def test_alerts_danger_pt_cut_shows_under_rating_flag():
    pt = {"AAA": {"level": "danger", "pct_change": -0.2,
                  "compare_target": 100.0, "newest_target": 80.0}}
    result = alerts(_one_holding_port_df("AAA"), _rev_held(-3, 0, 3), pt_cut_signals=pt)
    pts = _pt_alerts(result)
    assert len(pts) == 1 and pts[0]["level"] == "danger"
    assert "no rating change" not in pts[0]["msg"]
    flags = _rev_alerts(result)
    assert len(flags) == 1 and flags[0]["level"] == "warning"
    # alone, the danger cut keeps its "no rating change" wording
    solo = _pt_alerts(alerts(_one_holding_port_df("AAA"), {"AAA": {}}, pt_cut_signals=pt))
    assert "no rating change" in solo[0]["msg"]


def test_alerts_rating_flag_adds_no_danger_count():
    result = alerts(_one_holding_port_df("AAA"), _rev_held(-4, 0, 4))
    assert sum(1 for a in result if a["level"] == "danger") == 0


def test_ticker_sectors_ant_held_since_ipo_is_ai_and_data():
    """ANT (Anthropic) was held from its 2026-11-19 IPO with no entry and
    resolved to "Other", which skips the sector ceiling and the macro sector
    gate (2026-11-21 data-quality email). Owner chose AI & Data (shares the
    ceiling with SNOW). A cached provider "Other" must not win."""
    from stock_analyzer.portfolio import TICKER_SECTORS, resolve_sector

    assert TICKER_SECTORS["ANT"] == "AI & Data"
    assert resolve_sector("ANT", "Other") == "AI & Data"

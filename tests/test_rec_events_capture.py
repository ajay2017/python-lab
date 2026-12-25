"""
stock_analyzer/rec_events_capture.py — Recommendation-Outcomes-Measurement
Phase 1b capture half (docs/plans/recommendation-outcomes-measurement.md
§10/§11).

Every numeric field must be None on a missing/unmeasured input, NEVER a
fabricated 0/neutral — the exact bug class this project has already been
bitten by twice (feedback_sentinel_is_present / feedback_overloaded_
producer_state). `rebalance_actions`/`diversification_recommendations` are
monkeypatched directly (they're imported names in this module's own
namespace, same pattern test_home_risk_synthesis.py uses) so these tests
control exactly what each generator sees without depending on portfolio.py's
real sector roster.
"""
from __future__ import annotations

import datetime
import math

import pandas as pd
import pytest

from stock_analyzer import rec_events_capture as rec
from stock_analyzer.constants import (
    BETA_TRIM_MAX_FRACTION,
    PORTFOLIO_BETA_ELEVATED,
    REBALANCE_TRIM_PNL_PCT,
    SECTOR_ELEVATED,
    SECTOR_TRIM_TRIGGER,
    SINGLE_NAME_CEILING,
    WEAK_CONVICTION_SCORE,
)

pytestmark = pytest.mark.fast

FIRED_DATE = datetime.date(2026, 9, 15)
# A real rebalance_actions() trim carries `pnl`; the capture guard (EW C2) reads it,
# so the monkeypatched trim actions below carry a pnl over the standing trigger.
_PNL = REBALANCE_TRIM_PNL_PCT + 20.0


# ── rebal_trim ───────────────────────────────────────────────────────────────

def test_rebal_trim_row_built_from_rebalance_actions_trim_action(monkeypatch):
    monkeypatch.setattr(rec, "rebalance_actions", lambda port_df, **_kw: [
        {"type": "trim", "ticker": "AAA", "weight": 22.0, "pnl": _PNL, "trim_val": 3500.0},
    ])
    rows = rec._build_rebal_trim_rows(pd.DataFrame({"Ticker": ["AAA"]}), "2026-09-15")
    assert len(rows) == 1
    r = rows[0]
    assert r["rec_type"] == "rebal_trim"
    assert r["ticker"] == "AAA"
    assert r["fired_date"] == "2026-09-15"
    assert r["source"] == "cron"
    assert r["metric_name"] == "single_name_pct"
    assert r["metric_before"] == pytest.approx(22.0)
    assert r["metric_predicted_after"] == pytest.approx(SINGLE_NAME_CEILING)
    assert r["rec_dollars"] == pytest.approx(3500.0)
    # ADD-only fields stay None for this type.
    assert r["price_at_rec"] is None
    assert r["candidates"] is None
    assert r["corr_coverage_n"] is None


def test_rebal_trim_skips_unsized_trim_and_reports_it(monkeypatch):
    monkeypatch.setattr(rec, "rebalance_actions", lambda port_df, **_kw: [
        {"type": "trim", "ticker": "AAA", "weight": 22.0, "pnl": _PNL, "trim_val": 500.0, "trim_shares": 0},
        {"type": "trim", "ticker": "BBB", "weight": 22.0, "pnl": _PNL, "trim_val": 5000.0, "trim_shares": 2},
        {"type": "trim", "ticker": "CCC", "weight": 22.0, "pnl": _PNL, "trim_val": 5000.0},
    ])
    skipped: set = set()
    rows = rec._build_rebal_trim_rows(pd.DataFrame({"Ticker": ["AAA"]}), "2026-09-15", skipped)
    assert [r["ticker"] for r in rows] == ["BBB", "CCC"]
    assert skipped == {"AAA"}


def test_unsized_trim_ticker_gets_no_single_name_conc_row_either(monkeypatch):
    port = _sn_port_df(weight=20.0, score=WEAK_CONVICTION_SCORE)
    # Precondition: absent the dedup this ticker WOULD get a concentration row.
    assert len(rec._build_single_name_conc_rows(port, None, FIRED_DATE, "2026-09-15")) == 1
    monkeypatch.setattr(rec, "rebalance_actions", lambda port_df, **_kw: [
        {"type": "trim", "ticker": "AAA", "weight": 20.0, "pnl": _PNL, "trim_val": 500.0, "trim_shares": 0},
    ])
    rows = rec.build_rec_event_rows(
        FIRED_DATE, port, None, None, None, None, None, None, None,
    )
    assert not [r for r in rows if r["ticker"] == "AAA"
                and r["rec_type"] in ("rebal_trim", "single_name_concentration")]


def test_rebal_trim_ignores_non_trim_actions(monkeypatch):
    monkeypatch.setattr(rec, "rebalance_actions", lambda port_df, **_kw: [
        {"type": "add", "ticker": "BBB", "weight": 2.0},
        {"type": "review", "ticker": "CCC"},
    ])
    rows = rec._build_rebal_trim_rows(pd.DataFrame({"Ticker": ["BBB"]}), "2026-09-15")
    assert rows == []


def test_rebal_trim_empty_port_df_returns_empty():
    assert rec._build_rebal_trim_rows(pd.DataFrame(), "2026-09-15") == []
    assert rec._build_rebal_trim_rows(None, "2026-09-15") == []


def test_rebal_trim_generator_failure_returns_empty_not_raise(monkeypatch):
    monkeypatch.setattr(rec, "rebalance_actions", lambda port_df, **_kw: (_ for _ in ()).throw(RuntimeError("boom")))
    assert rec._build_rebal_trim_rows(pd.DataFrame({"Ticker": ["AAA"]}), "2026-09-15") == []


# ── beta_trim ────────────────────────────────────────────────────────────────

def _beta_port_df():
    # "Score" is real and below WEAK_CONVICTION_SCORE for every row (not
    # withheld/missing) so these beta_trim-focused fixtures don't also
    # incidentally trip single_name_concentration's withheld-score path
    # (BBB sits exactly AT SINGLE_NAME_CEILING) — see the dedicated
    # "single_name_concentration dedup" tests below for that branch.
    return pd.DataFrame({
        "Ticker":         ["AAA", "BBB", "CCC"],
        "Weight (%)":     [20.0, 15.0, 10.0],
        "Market Value":   [20000.0, 15000.0, 10000.0],
        "Score":          [40.0, 40.0, 40.0],
    })


def _beta_held_data():
    return {
        "AAA": {"risk_metrics": {"beta": 2.0}},
        "BBB": {"risk_metrics": {"beta": 1.5}},
        "CCC": {"risk_metrics": {"beta": 1.1}},
    }


def test_beta_trim_fires_above_elevated_and_picks_top_contributor():
    port_risk = {"beta": PORTFOLIO_BETA_ELEVATED + 0.5}
    row = rec._build_beta_trim_row(
        _beta_port_df(), port_risk, _beta_held_data(), None, FIRED_DATE,
    )
    assert row is not None
    assert row["rec_type"] == "beta_trim"
    # AAA has the highest beta*weight contribution (2.0*20 > 1.5*15 > 1.1*10).
    assert row["ticker"] == "AAA"
    assert row["metric_name"] == "portfolio_beta"
    assert row["metric_before"] == pytest.approx(port_risk["beta"])
    assert row["metric_predicted_after"] is not None
    assert row["metric_predicted_after"] < row["metric_before"]
    # The target is out of reach here, so the trim is capped by weight at the per-name cap
    # (the card's capped trim), not the old flat 50% prediction (R6 C3).
    assert row["rec_dollars"] == pytest.approx(20000.0 * BETA_TRIM_MAX_FRACTION)
    assert row["fired_date"] == FIRED_DATE.isoformat()
    assert row["source"] == "cron"


def test_beta_trim_does_not_fire_at_or_below_elevated():
    port_risk = {"beta": PORTFOLIO_BETA_ELEVATED}
    assert rec._build_beta_trim_row(
        _beta_port_df(), port_risk, _beta_held_data(), None, FIRED_DATE,
    ) is None

    port_risk_low = {"beta": PORTFOLIO_BETA_ELEVATED - 0.2}
    assert rec._build_beta_trim_row(
        _beta_port_df(), port_risk_low, _beta_held_data(), None, FIRED_DATE,
    ) is None


def test_beta_trim_excludes_same_day_bought_top_contributor():
    """AAA is the top contributor but was bought today — the pick should
    fall through to BBB, mirroring risk_advisor.py's own exclusion."""
    # R4 C1: the fall-through name must itself be above the book beta (1.8), so BBB is
    # given 1.9 here (the shared fixture's BBB at 1.5 would be skipped as below the book).
    port_risk = {"beta": PORTFOLIO_BETA_ELEVATED + 0.5}
    held = _beta_held_data()
    held["BBB"] = {"risk_metrics": {"beta": 1.9}}
    trades_df = pd.DataFrame({
        "ticker":     ["AAA"],
        "action":     ["BUY"],
        "traded_at":  [pd.Timestamp(FIRED_DATE, tz="America/New_York")],
    })
    row = rec._build_beta_trim_row(
        _beta_port_df(), port_risk, held, trades_df, FIRED_DATE,
    )
    assert row is not None
    assert row["ticker"] == "BBB"


def _beta_book(rows):
    """rows: [(ticker, beta, weight)] -> (port_df, held_data); $1,000 per weight point."""
    port_df = pd.DataFrame({
        "Ticker": [t for t, _b, _w in rows], "Weight (%)": [w for _t, _b, w in rows],
        "Market Value": [w * 1000.0 for _t, _b, w in rows], "Score": [40.0] * len(rows),
    })
    return port_df, {t: {"risk_metrics": {"beta": b}} for t, b, _w in rows}


def test_beta_trim_skips_a_top_name_below_the_book_beta_and_picks_the_above_book_one():
    # R4 C1: book 1.8; LOWTOP has the top beta*weight (1.2 x 40) but sits below the book
    port_df, held = _beta_book([("LOWTOP", 1.2, 40.0), ("HIGHB", 2.5, 10.0)])
    row = rec._build_beta_trim_row(port_df, {"beta": 1.8}, held, None, FIRED_DATE)
    assert row is not None and row["ticker"] == "HIGHB"
    assert row["metric_predicted_after"] < row["metric_before"]


def test_beta_trim_none_when_no_name_is_above_the_book_beta():
    port_df, held = _beta_book([("A", 1.2, 40.0), ("B", 1.8, 20.0), ("C", 1.0, 10.0)])
    assert rec._build_beta_trim_row(port_df, {"beta": 1.8}, held, None, FIRED_DATE) is None


def test_beta_trim_picks_an_eligible_name_ranked_fourth_or_lower():
    # B2 C2: D must show a change (beta 2.5, not 1.9: 1.80 -> 1.78)
    port_df, held = _beta_book([("A", 1.2, 30.0), ("B", 1.15, 25.0), ("C", 1.1, 20.0),
                                ("D", 2.5, 6.0)])
    row = rec._build_beta_trim_row(port_df, {"beta": 1.8}, held, None, FIRED_DATE)
    assert row is not None and row["ticker"] == "D"


def test_beta_trim_equal_to_the_book_beta_is_skipped_and_a_hundredth_above_is_picked():
    # B2 C2: the name a hundredth above the book is still THE pick (`beta_trim_size.pick`), but
    # its sale shows 1.80 -> 1.80, which is no trim, so it writes no row
    from stock_analyzer import beta_trim_size
    port_df, held = _beta_book([("EQ", 1.8, 40.0), ("UP", 1.81, 5.0)])
    contribs = [{"ticker": "EQ", "beta": 1.8, "weight": 40.0},
                {"ticker": "UP", "beta": 1.81, "weight": 5.0}]
    assert beta_trim_size.pick(contribs, 1.8, set())["row"]["ticker"] == "UP"
    assert rec._build_beta_trim_row(port_df, {"beta": 1.8}, held, None, FIRED_DATE) is None
    port_df, held = _beta_book([("EQ", 1.8, 40.0), ("UP", 2.5, 5.0)])
    row = rec._build_beta_trim_row(port_df, {"beta": 1.8}, held, None, FIRED_DATE)
    assert row is not None and row["ticker"] == "UP"
    port_df, held = _beta_book([("EQ", 1.8, 40.0)])
    assert rec._build_beta_trim_row(port_df, {"beta": 1.8}, held, None, FIRED_DATE) is None


def test_beta_trim_none_when_no_positive_beta_contributors():
    port_risk = {"beta": PORTFOLIO_BETA_ELEVATED + 0.5}
    held = {"AAA": {"risk_metrics": {"beta": None}}}
    port_df = pd.DataFrame({"Ticker": ["AAA"], "Weight (%)": [20.0], "Market Value": [20000.0]})
    assert rec._build_beta_trim_row(port_df, port_risk, held, None, FIRED_DATE) is None


def test_beta_trim_none_when_port_risk_missing():
    assert rec._build_beta_trim_row(_beta_port_df(), None, _beta_held_data(), None, FIRED_DATE) is None
    assert rec._build_beta_trim_row(_beta_port_df(), {}, _beta_held_data(), None, FIRED_DATE) is None


# ── diversify_add ────────────────────────────────────────────────────────────

def test_diversify_add_row_uses_first_candidate_and_injected_price(monkeypatch):
    monkeypatch.setattr(rec, "diversification_recommendations", lambda *a, **kw: [
        {"type": "ADD", "sector": "Healthcare", "candidates": ["UNH", "JNJ"]},
        {"type": "REDUCE", "sector": "Tech"},  # non-ADD entries must be ignored
    ])
    rows = rec._build_diversify_add_rows(
        pd.DataFrame({"Ticker": ["AAA"]}), {}, {}, 50_000.0,
        avg_pairwise_corr=0.42, corr_coverage_n=120,
        fired_date_str="2026-09-15", price_fn=lambda t: 310.5,
    )
    assert len(rows) == 1
    r = rows[0]
    assert r["rec_type"] == "diversify_add"
    assert r["ticker"] == "UNH"
    assert r["sector"] == "Healthcare"
    assert r["candidates"] == ["UNH", "JNJ"]
    assert r["metric_name"] == "avg_pairwise_corr"
    assert r["metric_before"] == pytest.approx(0.42)
    assert r["metric_predicted_after"] is None   # no formula exists yet
    assert r["rec_dollars"] is None
    assert r["price_at_rec"] == pytest.approx(310.5)
    assert r["corr_coverage_n"] == 120


def test_diversify_add_skips_empty_candidates(monkeypatch):
    monkeypatch.setattr(rec, "diversification_recommendations", lambda *a, **kw: [
        {"type": "ADD", "sector": "Energy", "candidates": []},
    ])
    rows = rec._build_diversify_add_rows(
        pd.DataFrame({"Ticker": ["AAA"]}), {}, {}, 50_000.0,
        avg_pairwise_corr=None, corr_coverage_n=None,
        fired_date_str="2026-09-15",
    )
    assert rows == []


def test_diversify_add_price_fn_none_leaves_price_at_rec_none(monkeypatch):
    monkeypatch.setattr(rec, "diversification_recommendations", lambda *a, **kw: [
        {"type": "ADD", "sector": "Energy", "candidates": ["XOM"]},
    ])
    rows = rec._build_diversify_add_rows(
        pd.DataFrame({"Ticker": ["AAA"]}), {}, {}, 50_000.0,
        avg_pairwise_corr=None, corr_coverage_n=None,
        fired_date_str="2026-09-15", price_fn=None,
    )
    assert rows[0]["price_at_rec"] is None


def test_diversify_add_price_fn_raising_leaves_price_at_rec_none(monkeypatch):
    monkeypatch.setattr(rec, "diversification_recommendations", lambda *a, **kw: [
        {"type": "ADD", "sector": "Energy", "candidates": ["XOM"]},
    ])
    rows = rec._build_diversify_add_rows(
        pd.DataFrame({"Ticker": ["AAA"]}), {}, {}, 50_000.0,
        avg_pairwise_corr=None, corr_coverage_n=None,
        fired_date_str="2026-09-15",
        price_fn=lambda t: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    assert rows[0]["price_at_rec"] is None


def test_diversify_add_generator_failure_returns_empty(monkeypatch):
    monkeypatch.setattr(rec, "diversification_recommendations",
                         lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("boom")))
    rows = rec._build_diversify_add_rows(
        pd.DataFrame({"Ticker": ["AAA"]}), {}, {}, 50_000.0,
        avg_pairwise_corr=None, corr_coverage_n=None, fired_date_str="2026-09-15",
    )
    assert rows == []


# ── single_name_concentration (2026-09-21 app-review Part 2 #1) ─────────────

def _sn_port_df(weight=20.0, score=70.0, ticker="AAA", market_value=20000.0):
    return pd.DataFrame({
        "Ticker":       [ticker],
        "Weight (%)":   [weight],
        "Market Value": [market_value],
        "Score":        [score],
    })


def test_single_name_conc_fires_above_ceiling_and_conviction():
    rows = rec._build_single_name_conc_rows(
        _sn_port_df(weight=20.0, score=WEAK_CONVICTION_SCORE), None, FIRED_DATE, "2026-09-15",
    )
    assert len(rows) == 1
    r = rows[0]
    assert r["rec_type"] == "single_name_concentration"
    assert r["ticker"] == "AAA"
    assert r["metric_name"] == "single_name_pct"
    assert r["metric_before"] == pytest.approx(20.0)
    assert r["metric_predicted_after"] == pytest.approx(SINGLE_NAME_CEILING)
    assert r["rec_dollars"] == pytest.approx((20.0 - SINGLE_NAME_CEILING) / 100.0 * 20000.0)
    assert r["price_at_rec"] is None
    assert r["candidates"] is None
    assert r["corr_coverage_n"] is None


def _sn_priced_df(price, weight=SINGLE_NAME_CEILING + 1.0, market_value=20000.0):
    df = _sn_port_df(weight=weight, market_value=market_value)
    df["Price"] = [price]
    return df


def test_single_name_conc_skips_under_one_share_excess():
    # excess = 1pp of $20,000 = $200 < one $500 share: the card shows no trim.
    assert rec._build_single_name_conc_rows(
        _sn_priced_df(500.0), None, FIRED_DATE, "2026-09-15") == []


def test_single_name_conc_keeps_one_share_or_more_excess():
    assert len(rec._build_single_name_conc_rows(
        _sn_priced_df(100.0), None, FIRED_DATE, "2026-09-15")) == 1


@pytest.mark.parametrize("price", [None, 0.0, -1.0, float("nan")])
def test_single_name_conc_unknown_price_keeps_row(price):
    assert len(rec._build_single_name_conc_rows(
        _sn_priced_df(price), None, FIRED_DATE, "2026-09-15")) == 1


def test_single_name_conc_does_not_fire_below_ceiling():
    rows = rec._build_single_name_conc_rows(
        _sn_port_df(weight=SINGLE_NAME_CEILING - 0.1, score=90.0), None, FIRED_DATE, "2026-09-15",
    )
    assert rows == []


def test_single_name_conc_does_not_fire_below_conviction():
    rows = rec._build_single_name_conc_rows(
        _sn_port_df(weight=25.0, score=WEAK_CONVICTION_SCORE - 1), None, FIRED_DATE, "2026-09-15",
    )
    assert rows == []


def test_single_name_conc_withheld_none_score_still_fires_not_excluded():
    # 2026-10-02 audit H3 mirror fix: a withheld/None score must NOT be
    # coerced to a fabricated 0.0 that would always exclude an oversized
    # holding from capture -- the 15% ceiling is a pure SIZE limit,
    # independent of whether conviction could be measured at all. This
    # test previously asserted `rows == []` under the name
    # "test_single_name_conc_missing_score_defaults_to_excluded_not_
    # fabricated_high" -- that was the exact fail-open bug this fix closes,
    # mirroring the live risk_advisor.py card's own fix.
    df = pd.DataFrame({
        "Ticker": ["AAA"], "Weight (%)": [25.0], "Market Value": [25000.0], "Score": [None],
    })
    rows = rec._build_single_name_conc_rows(df, None, FIRED_DATE, "2026-09-15")
    assert len(rows) == 1
    assert rows[0]["ticker"] == "AAA"
    assert rows[0]["rec_type"] == "single_name_concentration"


def test_single_name_conc_withheld_nan_score_also_fires():
    # NaN (not just a raw None) must take the identical path -- `_safe_float`
    # returns None for both.
    df = pd.DataFrame({
        "Ticker": ["AAA"], "Weight (%)": [25.0], "Market Value": [25000.0],
        "Score": [float("nan")],
    })
    rows = rec._build_single_name_conc_rows(df, None, FIRED_DATE, "2026-09-15")
    assert len(rows) == 1
    assert rows[0]["ticker"] == "AAA"


def test_single_name_conc_dedups_against_rebal_trim_tickers():
    """The exact conflation class §11 was ratified against: a ticker BOTH
    generators would independently flag must produce only one row."""
    rows = rec._build_single_name_conc_rows(
        _sn_port_df(weight=25.0, score=90.0), None, FIRED_DATE, "2026-09-15",
        rebal_trim_tickers={"AAA"},
    )
    assert rows == []


def test_single_name_conc_excludes_same_day_bought():
    trades_df = pd.DataFrame({
        "ticker": ["AAA"], "action": ["BUY"],
        "traded_at": [pd.Timestamp(FIRED_DATE, tz="America/New_York")],
    })
    rows = rec._build_single_name_conc_rows(
        _sn_port_df(weight=25.0, score=90.0), trades_df, FIRED_DATE, "2026-09-15",
    )
    assert rows == []


def test_single_name_conc_empty_port_df_returns_empty():
    assert rec._build_single_name_conc_rows(pd.DataFrame(), None, FIRED_DATE, "2026-09-15") == []
    assert rec._build_single_name_conc_rows(None, None, FIRED_DATE, "2026-09-15") == []


def test_single_name_conc_multiple_tickers_each_evaluated_independently():
    df = pd.DataFrame({
        "Ticker":       ["AAA", "BBB", "CCC"],
        "Weight (%)":   [20.0, 25.0, 10.0],
        "Market Value": [20000.0, 25000.0, 10000.0],
        "Score":        [80.0, 30.0, 90.0],   # BBB below conviction, CCC below ceiling
    })
    rows = rec._build_single_name_conc_rows(df, None, FIRED_DATE, "2026-09-15")
    assert {r["ticker"] for r in rows} == {"AAA"}


# ── sector_concentration (2026-09-21 app-review Part 2 #1) ──────────────────

def _sec_port_df():
    """Tech 38.0% of a 100,000 book (market values proportional to the weights: the capture
    reads the RAW market-value share, RiskAdvisorElevatedVsRoom), four other sectors under it."""
    return pd.DataFrame({
        "Ticker":       ["AAA", "BBB", "CCC", "DDD", "EEE", "FFF", "GGG"],
        "Sector":       ["Tech", "Tech", "Tech", "Healthcare", "Energy", "Financials", "Staples"],
        "Weight (%)":   [20.0, 12.0, 6.0, 15.0, 15.0, 15.0, 17.0],
        "Market Value": [20000.0, 12000.0, 6000.0, 15000.0, 15000.0, 15000.0, 17000.0],
        "Score":        [40.0, 60.0, 80.0, 70.0, 70.0, 70.0, 70.0],
    })


def _top_sector_df(top_mv, top_weight=None):
    """Tech = `top_mv` dollars of a 100,000 book; the rest is spread over four sectors.
    `top_weight` is the (possibly disagreeing) rounded weight column for Tech."""
    rest = (100000.0 - top_mv) / 4
    return pd.DataFrame({
        "Ticker":       ["AAA", "B", "C", "D", "E"],
        "Sector":       ["Tech", "Healthcare", "Energy", "Financials", "Staples"],
        "Weight (%)":   [top_weight if top_weight is not None else top_mv / 1000.0]
                        + [rest / 1000.0] * 4,
        "Market Value": [top_mv] + [rest] * 4,
        "Score":        [40.0, 70.0, 70.0, 70.0, 70.0],
    })


def test_sector_conc_fires_on_worst_real_sector_lowest_conviction_first():
    rows = rec._build_sector_conc_rows(_sec_port_df(), None, FIRED_DATE, "2026-09-15")
    assert len(rows) == 1
    r = rows[0]
    assert r["rec_type"] == "sector_concentration"
    assert r["sector"] == "Tech"
    # Tech = 38% raw >= SECTOR_TRIM_TRIGGER -- no other sector qualifies.
    assert r["metric_before"] == pytest.approx(38.0)
    assert r["metric_predicted_after"] == pytest.approx(SECTOR_ELEVATED)
    # Lowest score_raw among Tech names (AAA=40) trims first.
    assert r["ticker"] == "AAA"
    assert r["candidates"] == ["AAA", "BBB", "CCC"]   # score-ascending order
    # SectorTrimCashDenom: the cash-basis size (S = 38,000 of a 100,000 book), rounded up.
    e = SECTOR_ELEVATED / 100.0
    assert r["rec_dollars"] == math.ceil((38_000.0 - e * 100_000.0) / (1.0 - e)) == 17_334
    assert r["rec_dollars"] > (38.0 - SECTOR_ELEVATED) / 100.0 * 100000.0   # not the reinvest size


def test_sector_conc_excludes_unclassified_sector_even_if_largest():
    df = pd.DataFrame({
        "Ticker":       ["AAA", "BBB"],
        "Sector":       ["Other", "Healthcare"],
        "Weight (%)":   [40.0, 10.0],
        "Market Value": [40000.0, 10000.0],
        "Score":        [50.0, 60.0],
    })
    assert rec._build_sector_conc_rows(df, None, FIRED_DATE, "2026-09-15") == []


def test_sector_conc_does_not_fire_below_the_trim_trigger():
    # 25 / 35 / 37.99 raw: the old Elevated and Hard Cap levels no longer record a call
    for mv in (SECTOR_ELEVATED * 1000.0, 35_000.0, 37_990.0):
        assert rec._build_sector_conc_rows(_top_sector_df(mv), None, FIRED_DATE,
                                           "2026-09-15") == []


def test_sector_conc_fires_at_the_trigger_on_the_raw_share():
    (r,) = rec._build_sector_conc_rows(_top_sector_df(38_000.0), None, FIRED_DATE, "2026-09-15")
    assert r["metric_before"] == 38.0
    assert SECTOR_TRIM_TRIGGER == 38.0


def test_sector_conc_reads_the_raw_share_not_the_rounded_weight_column():
    # rounded weight 38.1 but raw 37.996: no row
    assert rec._build_sector_conc_rows(_top_sector_df(37_996.0, top_weight=38.1), None,
                                       FIRED_DATE, "2026-09-15") == []
    # rounded weight 37.8 but raw 38.1: a row, metric_before is the raw figure
    (r,) = rec._build_sector_conc_rows(_top_sector_df(38_100.0, top_weight=37.8), None,
                                       FIRED_DATE, "2026-09-15")
    assert r["metric_before"] == pytest.approx(38.1)


def test_sector_conc_excludes_same_day_bought_from_candidates():
    trades_df = pd.DataFrame({
        "ticker": ["AAA"], "action": ["BUY"],
        "traded_at": [pd.Timestamp(FIRED_DATE, tz="America/New_York")],
    })
    rows = rec._build_sector_conc_rows(_sec_port_df(), trades_df, FIRED_DATE, "2026-09-15")
    assert len(rows) == 1
    # AAA excluded (bought today) -- BBB (next-lowest score) leads instead.
    assert rows[0]["ticker"] == "BBB"
    assert "AAA" not in rows[0]["candidates"]


def test_sector_conc_score_none_excluded_from_ranking():
    df = pd.DataFrame({
        "Ticker":       ["AAA", "BBB"],
        "Sector":       ["Tech", "Tech"],
        "Weight (%)":   [15.0, 15.0],
        "Market Value": [15000.0, 15000.0],
        "Score":        [None, 60.0],
    })
    rows = rec._build_sector_conc_rows(df, None, FIRED_DATE, "2026-09-15")
    assert len(rows) == 1
    assert rows[0]["candidates"] == ["BBB"]


def test_sector_conc_no_eligible_candidates_returns_empty():
    """All Tech names are same-day-bought -- nothing to attribute, no row."""
    df = pd.DataFrame({
        "Ticker":       ["AAA"],
        "Sector":       ["Tech"],
        "Weight (%)":   [30.0],
        "Market Value": [30000.0],
        "Score":        [50.0],
    })
    trades_df = pd.DataFrame({
        "ticker": ["AAA"], "action": ["BUY"],
        "traded_at": [pd.Timestamp(FIRED_DATE, tz="America/New_York")],
    })
    assert rec._build_sector_conc_rows(df, trades_df, FIRED_DATE, "2026-09-15") == []


def test_sector_conc_empty_port_df_returns_empty():
    assert rec._build_sector_conc_rows(pd.DataFrame(), None, FIRED_DATE, "2026-09-15") == []
    assert rec._build_sector_conc_rows(None, None, FIRED_DATE, "2026-09-15") == []


# ── orchestrator: isolation + NULL-preserving ────────────────────────────────

def test_build_rec_event_rows_combines_all_three_generators(monkeypatch):
    monkeypatch.setattr(rec, "rebalance_actions", lambda port_df, **_kw: [
        {"type": "trim", "ticker": "AAA", "weight": 22.0, "pnl": _PNL, "trim_val": 1000.0},
    ])
    monkeypatch.setattr(rec, "diversification_recommendations", lambda *a, **kw: [
        {"type": "ADD", "sector": "Energy", "candidates": ["XOM"]},
    ])
    port_risk = {"beta": PORTFOLIO_BETA_ELEVATED + 0.5}
    rows = rec.build_rec_event_rows(
        FIRED_DATE, _beta_port_df(), port_risk, _beta_held_data(), None,
        {"avg_pairwise_corr": 0.3, "corr_coverage_n": 100},
        {}, {}, 50_000.0,
    )
    types = {r["rec_type"] for r in rows}
    # A4 C1R: beta_trim is retired (Tune-up no longer sells beta), so no row of it is built
    assert types == {"rebal_trim", "diversify_add"}


def test_one_generator_failure_never_blanks_the_others(monkeypatch):
    """The load-bearing isolation contract: rebal_trim generator raises,
    beta_trim and diversify_add must still produce their rows."""
    monkeypatch.setattr(rec, "rebalance_actions",
                         lambda port_df, **_kw: (_ for _ in ()).throw(RuntimeError("boom")))
    monkeypatch.setattr(rec, "diversification_recommendations", lambda *a, **kw: [
        {"type": "ADD", "sector": "Energy", "candidates": ["XOM"]},
    ])
    port_risk = {"beta": PORTFOLIO_BETA_ELEVATED + 0.5}
    rows = rec.build_rec_event_rows(
        FIRED_DATE, _beta_port_df(), port_risk, _beta_held_data(), None,
        {"avg_pairwise_corr": 0.3, "corr_coverage_n": 100},
        {}, {}, 50_000.0,
    )
    types = {r["rec_type"] for r in rows}
    assert "rebal_trim" not in types
    assert "beta_trim" not in types        # A4 C1R: retired, never built
    assert "diversify_add" in types


def test_beta_trim_failure_never_blanks_rebal_trim_or_diversify_add(monkeypatch):
    monkeypatch.setattr(rec, "rebalance_actions", lambda port_df, **_kw: [
        {"type": "trim", "ticker": "AAA", "weight": 22.0, "pnl": _PNL, "trim_val": 1000.0},
    ])
    monkeypatch.setattr(rec, "diversification_recommendations", lambda *a, **kw: [
        {"type": "ADD", "sector": "Energy", "candidates": ["XOM"]},
    ])
    monkeypatch.setattr(rec.beta_trim_size, "size",
                         lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("boom")))
    port_risk = {"beta": PORTFOLIO_BETA_ELEVATED + 0.5}
    rows = rec.build_rec_event_rows(
        FIRED_DATE, _beta_port_df(), port_risk, _beta_held_data(), None,
        {"avg_pairwise_corr": 0.3, "corr_coverage_n": 100},
        {}, {}, 50_000.0,
    )
    types = {r["rec_type"] for r in rows}
    assert "rebal_trim" in types
    assert "diversify_add" in types


def test_no_qualifying_rec_returns_empty_list_not_none(monkeypatch):
    monkeypatch.setattr(rec, "rebalance_actions", lambda port_df, **_kw: [])
    monkeypatch.setattr(rec, "diversification_recommendations", lambda *a, **kw: [])
    rows = rec.build_rec_event_rows(
        FIRED_DATE, pd.DataFrame({"Ticker": ["AAA"]}), {"beta": 1.0}, {}, None,
        None, {}, {}, 50_000.0,
    )
    assert rows == []


# ── orchestrator: single_name_concentration dedup against rebal_trim ────────

def test_orchestrator_dedups_single_name_conc_against_rebal_trim(monkeypatch):
    """AAA qualifies for BOTH rebal_trim (mocked to fire on it) and
    single_name_concentration (weight/score in port_df) -- must produce
    exactly ONE row for AAA, not two, per the §11-class conflation ratified
    against on 2026-09-21."""
    monkeypatch.setattr(rec, "rebalance_actions", lambda port_df, **_kw: [
        {"type": "trim", "ticker": "AAA", "weight": 25.0, "pnl": _PNL, "trim_val": 2500.0},
    ])
    monkeypatch.setattr(rec, "diversification_recommendations", lambda *a, **kw: [])
    port_df = pd.DataFrame({
        "Ticker":       ["AAA"],
        "Weight (%)":   [25.0],
        "Market Value": [25000.0],
        "Score":        [90.0],   # would ALSO qualify for single_name_concentration
    })
    rows = rec.build_rec_event_rows(
        FIRED_DATE, port_df, {"beta": 1.0}, {}, None, None, {}, {}, 50_000.0,
    )
    aaa_rows = [r for r in rows if r["ticker"] == "AAA"]
    assert len(aaa_rows) == 1
    assert aaa_rows[0]["rec_type"] == "rebal_trim"


def test_orchestrator_single_name_conc_fires_when_rebal_trim_misses_it(monkeypatch):
    """BBB is oversized+strong-conviction but rebal_trim (mocked) doesn't
    name it (e.g. not yet profitable) -- single_name_concentration must
    still capture the genuine gap. (Retired 2026-12-22, A4 C3b-2: the generator still works
    when un-retired; the retired case is pinned in test_conc_trim_history.py.)"""
    monkeypatch.setattr(rec.rec_events_readout, "RETIRED_REC_TYPES", {})
    monkeypatch.setattr(rec, "rebalance_actions", lambda port_df, **_kw: [])
    monkeypatch.setattr(rec, "diversification_recommendations", lambda *a, **kw: [])
    port_df = pd.DataFrame({
        "Ticker":       ["BBB"],
        "Weight (%)":   [20.0],
        "Market Value": [20000.0],
        "Score":        [90.0],
    })
    rows = rec.build_rec_event_rows(
        FIRED_DATE, port_df, {"beta": 1.0}, {}, None, None, {}, {}, 50_000.0,
    )
    bbb_rows = [r for r in rows if r["ticker"] == "BBB"]
    assert len(bbb_rows) == 1
    assert bbb_rows[0]["rec_type"] == "single_name_concentration"


def test_orchestrator_single_name_conc_or_sector_conc_failure_never_blanks_others(monkeypatch):
    monkeypatch.setattr(rec, "rebalance_actions", lambda port_df, **_kw: [
        {"type": "trim", "ticker": "AAA", "weight": 22.0, "pnl": _PNL, "trim_val": 1000.0},
    ])
    monkeypatch.setattr(rec, "diversification_recommendations", lambda *a, **kw: [
        {"type": "ADD", "sector": "Energy", "candidates": ["XOM"]},
    ])
    monkeypatch.setattr(rec, "_build_single_name_conc_rows",
                         lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("boom")))
    monkeypatch.setattr(rec, "_build_sector_conc_rows",
                         lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("boom")))
    port_risk = {"beta": PORTFOLIO_BETA_ELEVATED + 0.5}
    rows = rec.build_rec_event_rows(
        FIRED_DATE, _beta_port_df(), port_risk, _beta_held_data(), None,
        {"avg_pairwise_corr": 0.3, "corr_coverage_n": 100},
        {}, {}, 50_000.0,
    )
    types = {r["rec_type"] for r in rows}
    assert types == {"rebal_trim", "diversify_add"}      # A4 C1R: beta_trim retired


def test_sector_conc_rec_dollars_matches_the_live_card_trim_target_dollar():
    # SectorTrimCashDenom parity: the captured size and the card's `trim_target_dollar` come
    # from the same pure function on the same frame (equity basis, no margin).
    from stock_analyzer.risk_advisor import build_risk_advisor_recommendations
    from tests.conftest import find_rec, make_risk_advisor_inputs
    df = _sec_port_df()
    rows = [{"ticker": t, "weight": w, "market_value": mv, "sector": sec, "score": sc}
            for t, w, mv, sec, sc in zip(df["Ticker"], df["Weight (%)"], df["Market Value"],
                                         df["Sector"], df["Score"])]
    pv = float(df["Market Value"].sum())
    recs = build_risk_advisor_recommendations(
        *make_risk_advisor_inputs(rows, portfolio_value=pv))
    live = find_rec(recs, "sector_concentration")
    assert live is not None and live["trim_basis"] == "cash_equity"
    captured = rec._build_sector_conc_rows(df, None, FIRED_DATE, "2026-09-15")[0]
    assert captured["rec_dollars"] == live["trim_target_dollar"]
    assert captured["metric_predicted_after"] == pytest.approx(SECTOR_ELEVATED)


def test_sector_conc_rec_dollars_is_none_when_the_size_cannot_be_computed(monkeypatch):
    monkeypatch.setattr(rec, "cash_trim_dollars", lambda *a, **k: None)
    r = rec._build_sector_conc_rows(_sec_port_df(), None, FIRED_DATE, "2026-09-15")[0]
    assert r["rec_dollars"] is None and r["metric_before"] == pytest.approx(38.0)



# ── A4 C1R: the beta_trim history type is retired (Tune-up no longer sells beta) ──────────

def test_beta_trim_is_retired_and_no_row_is_built_but_rebal_trim_still_is(monkeypatch):
    from stock_analyzer import rec_events_readout as ro
    assert "beta_trim" in ro.RETIRED_REC_TYPES
    monkeypatch.setattr(rec, "rebalance_actions", lambda port_df, **_kw: [
        {"type": "trim", "ticker": "AAA", "weight": 22.0, "pnl": _PNL, "trim_val": 1000.0},
    ])
    monkeypatch.setattr(rec, "diversification_recommendations", lambda *a, **kw: [])
    port_risk = {"beta": PORTFOLIO_BETA_ELEVATED + 0.5}
    # the generator itself still builds one (its tests above), but the orchestrator skips it
    assert rec._build_beta_trim_row(_beta_port_df(), port_risk, _beta_held_data(), None,
                                    FIRED_DATE) is not None
    rows = rec.build_rec_event_rows(
        FIRED_DATE, _beta_port_df(), port_risk, _beta_held_data(), None, None, {}, {}, 50_000.0)
    types = {r["rec_type"] for r in rows}
    assert "beta_trim" not in types
    assert "rebal_trim" in types


def test_retired_rec_types_maps_each_type_to_an_iso_ship_date():
    from stock_analyzer import rec_events_readout as ro
    for t, d in ro.RETIRED_REC_TYPES.items():
        assert t in ro._DIRECTION_FOR_TYPE or t in ro._TRIM_TYPES, t   # a real rec_type
        assert datetime.date.fromisoformat(d), (t, d)


def test_a_retired_type_is_skipped_by_name_not_by_a_hardcoded_check(monkeypatch):
    from stock_analyzer import rec_events_readout as ro
    monkeypatch.setattr(ro, "RETIRED_REC_TYPES", {})            # un-retire: the row comes back
    monkeypatch.setattr(rec, "rebalance_actions", lambda port_df, **_kw: [])
    monkeypatch.setattr(rec, "diversification_recommendations", lambda *a, **kw: [])
    rows = rec.build_rec_event_rows(
        FIRED_DATE, _beta_port_df(), {"beta": PORTFOLIO_BETA_ELEVATED + 0.5},
        _beta_held_data(), None, None, {}, {}, 50_000.0)
    assert "beta_trim" in {r["rec_type"] for r in rows}

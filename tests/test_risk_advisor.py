"""Regression tests for stock_analyzer/risk_advisor.py's
build_risk_advisor_recommendations() — the 7-metric portfolio risk advisor.

Each portfolio-level metric (beta/sharpe/volatility/drawdown/tail-risk) has
its own HIGH/MEDIUM/(OK) priority ladder, several of which have a "dead zone"
between the action bands and the OK band where NO recommendation fires at
all (e.g. Sharpe 0.8-1.0, drawdown -20% to -10%) -- these are easy to get
wrong in a refactor since there's no rec object to assert *against*, only an
absence. Tests build a small synthetic portfolio via
tests.conftest.make_risk_advisor_inputs so each case varies only the field(s)
relevant to the branch under test.
"""
import math
from datetime import date, datetime

import pandas as pd
import pytz

from stock_analyzer.constants import (
    DRAWDOWN_CONTRIB_MAX,
    LARGE_POSITION_WEIGHT_PCT,
    PORTFOLIO_DRAWDOWN_ACTION_MAX,
    PORTFOLIO_DRAWDOWN_HIGH_MAX,
    PORTFOLIO_DRAWDOWN_OK_MIN,
    PORTFOLIO_VOL_HIGH_PCT,
    PORTFOLIO_VOL_MEDIUM_PCT,
    SECTOR_CEILING,
    SECTOR_ELEVATED,
    SECTOR_TRIM_TRIGGER,
    SHARPE_DRAG_MIN_WEIGHT_PCT,
    SHARPE_DRAG_RELATIVE_MAX,
    SHARPE_HIGH_RISK_MAX,
    SHARPE_MEDIUM_RISK_MAX,
    SHARPE_STRONG_MIN,
    SINGLE_NAME_CEILING,
    TAIL_RATIO_ACTION_MIN,
    TAIL_RATIO_HIGH_MIN,
    WEAK_CONVICTION_SCORE,
)
from stock_analyzer.daily_briefing import _review_list
from stock_analyzer.earnings_advisor import _today_et
from stock_analyzer.risk_advisor import build_risk_advisor_recommendations
from tests.conftest import find_item, find_rec, make_risk_advisor_inputs
import pytest

pytestmark = pytest.mark.fast


_ONE_ROW = [{"ticker": "AAA", "weight": 20.0, "market_value": 20_000.0, "beta": 1.0}]


def _recs(rows, **overrides):
    return build_risk_advisor_recommendations(*make_risk_advisor_inputs(rows, **overrides))


# ── guard clauses ─────────────────────────────────────────────────────────────

def test_empty_port_df_returns_none():
    # None, not [] — an empty list would be cached indistinguishably from a
    # checked-and-healthy portfolio (offline-sentinel house contract).
    _unused_df, held_data, port_risk, h_rets, pv, gd = make_risk_advisor_inputs(_ONE_ROW)
    assert build_risk_advisor_recommendations(pd.DataFrame(), held_data, port_risk, h_rets, pv, gd) is None


def test_empty_port_risk_returns_none():
    port_df, held_data, _unused_risk, h_rets, pv, gd = make_risk_advisor_inputs(_ONE_ROW)
    assert build_risk_advisor_recommendations(port_df, held_data, {}, h_rets, pv, gd) is None


def test_missing_or_nonpositive_portfolio_value_returns_none():
    port_df, held_data, port_risk, h_rets, _unused_pv, gd = make_risk_advisor_inputs(_ONE_ROW)
    assert build_risk_advisor_recommendations(port_df, held_data, port_risk, h_rets, None, gd) is None  # type: ignore[arg-type]
    assert build_risk_advisor_recommendations(port_df, held_data, port_risk, h_rets, 0.0, gd) is None


# ── beta ──────────────────────────────────────────────────────────────────────

def test_beta_high_priority_above_ceiling():
    recs = _recs(_ONE_ROW, beta=1.6)  # PORTFOLIO_BETA_CEILING = 1.4
    rec = find_rec(recs, "beta")
    assert rec is not None
    assert rec["priority"] == "HIGH"


def test_beta_medium_priority_above_elevated_below_ceiling():
    recs = _recs(_ONE_ROW, beta=1.35)  # between ELEVATED(1.3) and CEILING(1.4)
    rec = find_rec(recs, "beta")
    assert rec is not None
    assert rec["priority"] == "MEDIUM"


def test_beta_ok_below_elevated():
    recs = _recs(_ONE_ROW, beta=1.0)
    assert find_rec(recs, "beta") is None
    assert find_rec(recs, "ok_beta") is not None


def test_beta_root_tickers_sorted_by_contribution():
    rows = [
        {"ticker": "LOW", "weight": 10.0, "market_value": 10_000.0, "beta": 1.2},
        {"ticker": "HIGH", "weight": 30.0, "market_value": 30_000.0, "beta": 2.5},
    ]
    recs = _recs(rows, beta=1.6)
    rec = find_rec(recs, "beta")
    assert rec is not None
    assert rec["root_tickers"][0]["ticker"] == "HIGH"  # bigger beta*weight contribution first


# ── sharpe ────────────────────────────────────────────────────────────────────

def test_sharpe_high_below_0_4():
    recs = _recs(_ONE_ROW, sharpe=0.3)
    rec = find_rec(recs, "sharpe")
    assert rec is not None
    assert rec["priority"] == "HIGH"


def test_sharpe_medium_between_0_4_and_0_8():
    recs = _recs(_ONE_ROW, sharpe=0.6)
    rec = find_rec(recs, "sharpe")
    assert rec is not None
    assert rec["priority"] == "MEDIUM"


def test_sharpe_ok_at_or_above_1_0():
    recs = _recs(_ONE_ROW, sharpe=1.2)
    assert find_rec(recs, "sharpe") is None
    assert find_rec(recs, "ok_sharpe") is not None


def test_sharpe_dead_zone_produces_no_rec():
    # 0.8 <= sharpe < 1.0 is neither the action ladder nor the OK ladder.
    recs = _recs(_ONE_ROW, sharpe=0.9)
    assert find_rec(recs, "sharpe") is None
    assert find_rec(recs, "ok_sharpe") is None


def test_sharpe_high_priority_boundary_pinned_to_constant():
    # Just below SHARPE_HIGH_RISK_MAX -> HIGH; regression pin for the
    # constants.py extraction (was an inline 0.4 literal).
    recs = _recs(_ONE_ROW, sharpe=SHARPE_HIGH_RISK_MAX - 0.01)
    assert find_rec(recs, "sharpe")["priority"] == "HIGH"


def test_sharpe_medium_priority_boundary_pinned_to_constant():
    # At exactly SHARPE_HIGH_RISK_MAX -> MEDIUM (the HIGH branch is a strict <).
    recs = _recs(_ONE_ROW, sharpe=SHARPE_HIGH_RISK_MAX)
    assert find_rec(recs, "sharpe")["priority"] == "MEDIUM"


def test_sharpe_action_ladder_boundary_pinned_to_constant():
    # At exactly SHARPE_MEDIUM_RISK_MAX, the action ladder no longer fires
    # (strict < gate) -- regression pin for the constants.py extraction.
    recs = _recs(_ONE_ROW, sharpe=SHARPE_MEDIUM_RISK_MAX)
    assert find_rec(recs, "sharpe") is None


def test_sharpe_ok_boundary_pinned_to_constant():
    recs = _recs(_ONE_ROW, sharpe=SHARPE_STRONG_MIN)
    assert find_rec(recs, "ok_sharpe") is not None


def test_sharpe_drag_selection_requires_both_relative_and_weight_floor():
    # A ticker only gets named as a "drag" when its own Sharpe trails the
    # portfolio Sharpe by SHARPE_DRAG_RELATIVE_MAX AND its weight clears
    # SHARPE_DRAG_MIN_WEIGHT_PCT -- regression pin for the constants.py
    # extraction (was inline 0.7 / 3.0 literals).
    port_sharpe = 0.5
    rows = [
        {  # trails enough, but weight is below the floor -> NOT named
            "ticker": "TOO_SMALL", "weight": SHARPE_DRAG_MIN_WEIGHT_PCT - 1,
            "market_value": 1_000.0, "sharpe": port_sharpe * SHARPE_DRAG_RELATIVE_MAX - 0.01,
        },
        {  # big enough weight, but doesn't trail enough -> NOT named
            "ticker": "NOT_LAGGING", "weight": SHARPE_DRAG_MIN_WEIGHT_PCT + 5,
            "market_value": 10_000.0, "sharpe": port_sharpe * SHARPE_DRAG_RELATIVE_MAX + 0.01,
        },
        {  # both conditions clear -> named as a drag
            "ticker": "REAL_DRAG", "weight": SHARPE_DRAG_MIN_WEIGHT_PCT + 5,
            "market_value": 10_000.0, "sharpe": port_sharpe * SHARPE_DRAG_RELATIVE_MAX - 0.01,
        },
    ]
    recs = _recs(rows, sharpe=port_sharpe)
    rec = find_rec(recs, "sharpe")
    assert rec is not None
    drag_tickers = [t["ticker"] for t in rec["root_tickers"]]
    assert drag_tickers == ["REAL_DRAG"]


# ── volatility ────────────────────────────────────────────────────────────────

def test_volatility_high_above_30():
    recs = _recs(_ONE_ROW, ann_volatility=35.0)
    rec = find_rec(recs, "volatility")
    assert rec is not None
    assert rec["priority"] == "HIGH"


def test_volatility_medium_between_25_and_30():
    recs = _recs(_ONE_ROW, ann_volatility=27.0)
    rec = find_rec(recs, "volatility")
    assert rec is not None
    assert rec["priority"] == "MEDIUM"


def test_volatility_no_rec_at_or_below_25():
    # Volatility has no "OK" sub-type, unlike beta/sharpe/drawdown -- just silence.
    recs = _recs(_ONE_ROW, ann_volatility=20.0)
    assert find_rec(recs, "volatility") is None


def test_volatility_high_boundary_pinned_to_constant():
    recs = _recs(_ONE_ROW, ann_volatility=PORTFOLIO_VOL_HIGH_PCT + 0.01)
    assert find_rec(recs, "volatility")["priority"] == "HIGH"


def test_volatility_medium_boundary_pinned_to_constant():
    # At exactly PORTFOLIO_VOL_HIGH_PCT, HIGH's strict > gate doesn't fire.
    recs = _recs(_ONE_ROW, ann_volatility=PORTFOLIO_VOL_HIGH_PCT)
    assert find_rec(recs, "volatility")["priority"] == "MEDIUM"


def test_volatility_no_rec_boundary_pinned_to_constant():
    # At exactly PORTFOLIO_VOL_MEDIUM_PCT, no rec fires (strict > gate).
    recs = _recs(_ONE_ROW, ann_volatility=PORTFOLIO_VOL_MEDIUM_PCT)
    assert find_rec(recs, "volatility") is None


# ── max drawdown ──────────────────────────────────────────────────────────────

def test_drawdown_high_below_neg30():
    recs = _recs(_ONE_ROW, max_drawdown=-35.0)
    rec = find_rec(recs, "drawdown")
    assert rec is not None
    assert rec["priority"] == "HIGH"


def test_drawdown_medium_between_neg30_and_neg20():
    recs = _recs(_ONE_ROW, max_drawdown=-25.0)
    rec = find_rec(recs, "drawdown")
    assert rec is not None
    assert rec["priority"] == "MEDIUM"


def test_drawdown_ok_above_neg10():
    recs = _recs(_ONE_ROW, max_drawdown=-5.0)
    assert find_rec(recs, "drawdown") is None
    assert find_rec(recs, "ok_drawdown") is not None


def test_drawdown_dead_zone_produces_no_rec():
    # -20% < max_dd <= -10% fires neither the action ladder nor the OK ladder.
    recs = _recs(_ONE_ROW, max_drawdown=-15.0)
    assert find_rec(recs, "drawdown") is None
    assert find_rec(recs, "ok_drawdown") is None


def test_drawdown_high_boundary_pinned_to_constant():
    recs = _recs(_ONE_ROW, max_drawdown=PORTFOLIO_DRAWDOWN_HIGH_MAX - 0.01)
    assert find_rec(recs, "drawdown")["priority"] == "HIGH"


def test_drawdown_medium_boundary_pinned_to_constant():
    # At exactly PORTFOLIO_DRAWDOWN_HIGH_MAX, HIGH's strict < gate doesn't fire.
    recs = _recs(_ONE_ROW, max_drawdown=PORTFOLIO_DRAWDOWN_HIGH_MAX)
    assert find_rec(recs, "drawdown")["priority"] == "MEDIUM"


def test_drawdown_action_ladder_boundary_pinned_to_constant():
    # At exactly PORTFOLIO_DRAWDOWN_ACTION_MAX, the action ladder no longer
    # fires (strict < gate).
    recs = _recs(_ONE_ROW, max_drawdown=PORTFOLIO_DRAWDOWN_ACTION_MAX)
    assert find_rec(recs, "drawdown") is None


def test_drawdown_ok_boundary_pinned_to_constant():
    recs = _recs(_ONE_ROW, max_drawdown=PORTFOLIO_DRAWDOWN_OK_MIN + 0.01)
    assert find_rec(recs, "ok_drawdown") is not None


def test_drawdown_contributor_selection_boundary_pinned_to_constant():
    # A per-ticker drawdown just at DRAWDOWN_CONTRIB_MAX is NOT named as a
    # contributor (strict < gate) -- regression pin for the constants.py
    # extraction (was an inline -15 literal).
    rows = [{
        "ticker": "AAA", "weight": 20.0, "market_value": 20_000.0,
        "max_drawdown": DRAWDOWN_CONTRIB_MAX,
    }]
    recs = _recs(rows, max_drawdown=-35.0)
    rec = find_rec(recs, "drawdown")
    assert rec is not None
    assert rec["root_tickers"] == []


# ── tail risk ─────────────────────────────────────────────────────────────────

def test_tail_risk_high_above_2_2_ratio():
    recs = _recs(_ONE_ROW, var_95_pct=-2.0, cvar_95_pct=-5.0)  # ratio 2.5
    rec = find_rec(recs, "tail_risk")
    assert rec is not None
    assert rec["priority"] == "HIGH"


def test_tail_risk_medium_between_1_7_and_2_2():
    recs = _recs(_ONE_ROW, var_95_pct=-2.0, cvar_95_pct=-4.0)  # ratio 2.0
    rec = find_rec(recs, "tail_risk")
    assert rec is not None
    assert rec["priority"] == "MEDIUM"


def test_tail_risk_no_rec_at_or_below_1_7():
    recs = _recs(_ONE_ROW, var_95_pct=-2.0, cvar_95_pct=-3.0)  # ratio 1.5
    assert find_rec(recs, "tail_risk") is None


def test_tail_risk_requires_both_metrics_present():
    recs = _recs(_ONE_ROW, var_95_pct=-2.0, cvar_95_pct=None)
    assert find_rec(recs, "tail_risk") is None


def test_tail_risk_high_boundary_pinned_to_constant():
    var = -2.0
    recs = _recs(_ONE_ROW, var_95_pct=var, cvar_95_pct=var * (TAIL_RATIO_HIGH_MIN + 0.01))
    assert find_rec(recs, "tail_risk")["priority"] == "HIGH"


def test_tail_risk_medium_boundary_pinned_to_constant():
    # Ratio exactly at TAIL_RATIO_HIGH_MIN -> HIGH's strict > gate doesn't fire.
    var = -2.0
    recs = _recs(_ONE_ROW, var_95_pct=var, cvar_95_pct=var * TAIL_RATIO_HIGH_MIN)
    assert find_rec(recs, "tail_risk")["priority"] == "MEDIUM"


def test_tail_risk_no_rec_boundary_pinned_to_constant():
    # Ratio exactly at TAIL_RATIO_ACTION_MIN -> no rec (strict > gate).
    var = -2.0
    recs = _recs(_ONE_ROW, var_95_pct=var, cvar_95_pct=var * TAIL_RATIO_ACTION_MIN)
    assert find_rec(recs, "tail_risk") is None


# ── sector concentration ──────────────────────────────────────────────────────

def test_sector_hard_breach_above_ceiling():
    rows = [{"ticker": "AAA", "weight": SECTOR_CEILING + 5, "market_value": 40_000.0, "sector": "Tech"}]
    recs = _recs(rows)
    rec = find_rec(recs, "sector_concentration")
    assert rec is not None
    assert rec["priority"] == "HIGH"


def test_sector_between_elevated_and_ceiling_is_the_ok_no_trim_card():
    # RiskAdvisorElevatedVsRoom: the old "Elevated" MEDIUM tier is gone; under the cap the
    # sector rec is the OK "No Sector Trim" card.
    rows = [{"ticker": "AAA", "weight": SECTOR_ELEVATED + 2, "market_value": 27_000.0, "sector": "Tech"}]
    recs = _recs(rows)
    rec = find_rec(recs, "sector_concentration")
    assert rec is not None
    assert rec["priority"] == "OK" and rec["title"] == "Tech 27.0% — No Sector Trim"


def test_sector_below_elevated_still_carries_the_ok_card():
    rows = [{"ticker": "AAA", "weight": SECTOR_ELEVATED - 5, "market_value": 20_000.0, "sector": "Tech"}]
    recs = _recs(rows)
    rec = find_rec(recs, "sector_concentration")
    assert rec["priority"] == "OK" and rec["title"] == "Tech 20.0% — No Sector Trim"
    assert "elevated" not in rec["recommendation"].lower()


def test_unclassified_sector_excluded_from_top_pick_and_flagged_separately():
    # A huge "Other" bucket must NOT be picked as the top sector (incoherent
    # "trim Other" advice) -- it gets its own LOW data-hygiene note instead.
    rows = [
        {"ticker": "UNCLASSIFIED", "weight": 50.0, "market_value": 50_000.0, "sector": "Other"},
        {"ticker": "TECHNAME", "weight": 10.0, "market_value": 10_000.0, "sector": "Tech"},
    ]
    recs = _recs(rows)
    # Tech alone is nowhere near the caps: the OK card, never a trim
    assert find_rec(recs, "sector_concentration")["priority"] == "OK"
    other_rec = find_rec(recs, "unclassified_holdings")
    assert other_rec is not None
    assert other_rec["priority"] == "LOW"


# ── sector Hard Cap trim on a cash basis (SectorTrimCashDenom) ────────────────

def _sector_rec(rows, **overrides):
    return find_rec(_recs(rows, **overrides), "sector_concentration")


def test_sector_trim_is_sized_on_the_cash_basis_with_the_new_keys():
    # 40,000 of a 100,000 book: selling X kept as cash must leave (40,000 - X) / (100,000 - X) = E.
    rec = _sector_rec([{"ticker": "AAA", "weight": 40.0, "market_value": 40_000.0,
                        "sector": "Tech"}])
    e = SECTOR_ELEVATED / 100.0
    x = (40_000.0 - e * 100_000.0) / (1.0 - e)
    assert rec["trim_target_dollar"] == math.ceil(x)
    assert rec["trim_target_dollar"] > round((40.0 - SECTOR_ELEVATED) / 100.0 * 100_000.0)
    assert rec["trim_target_pp"] == round(x / 100_000.0 * 100.0, 1)
    assert rec["trim_target_denom"] == 100_000.0
    assert rec["sector_value"] == 40_000.0
    assert rec["trim_basis"] == "cash_equity"
    after = (40_000.0 - rec["trim_target_dollar"]) / (100_000.0 - rec["trim_target_dollar"])
    assert after * 100.0 <= SECTOR_ELEVATED + 1e-9


def test_sector_trim_dollar_is_rounded_up_never_down():
    rec = _sector_rec([{"ticker": "AAA", "weight": 38.333, "market_value": 38_333.0,
                        "sector": "Tech"}])
    e = SECTOR_ELEVATED / 100.0
    x = (38_333.0 - e * 100_000.0) / (1.0 - e)
    assert x != int(x)
    assert rec["trim_target_dollar"] == math.ceil(x) > x
    assert isinstance(rec["trim_target_dollar"], int)


def test_sector_value_sums_every_member_of_the_top_sector():
    rows = [
        {"ticker": "AAA", "weight": 20.0, "market_value": 20_000.0, "sector": "Tech"},
        {"ticker": "BBB", "weight": 12.0, "market_value": 12_000.0, "sector": "Tech"},
        {"ticker": "CCC", "weight": 8.0, "market_value": 8_000.0, "sector": "Tech"},
        {"ticker": "DDD", "weight": 10.0, "market_value": 10_000.0, "sector": "Energy"},
    ]
    rec = _sector_rec(rows)
    assert rec["sector_value"] == 40_000.0
    assert rec["sector_value"] == sum(m["market_value"] for m in rec["sector_members"])


def test_sector_trim_boundary_at_the_trigger_is_high_and_sized():
    rec = _sector_rec([{"ticker": "AAA", "weight": SECTOR_TRIM_TRIGGER,
                        "market_value": SECTOR_TRIM_TRIGGER * 1_000.0, "sector": "Tech"}])
    assert rec["priority"] == "HIGH"
    assert rec["trim_target_dollar"] > 0 and rec["trim_basis"] == "cash_equity"


def test_sector_card_text_is_cash_basis_and_redeploy_is_optional():
    rec = _sector_rec([{"ticker": "AAA", "weight": 40.0, "market_value": 40_000.0,
                        "sector": "Tech"}])
    txt = rec["recommendation"] + " " + rec["expected_outcome"]
    assert "preserving capital deployment" not in txt
    assert "Redeploy into" not in rec["recommendation"]
    assert "If you redeploy, under-represented sectors:" in rec["recommendation"]
    assert f"{rec['trim_target_dollar']:,.0f}" in rec["recommendation"]
    assert "even if you keep the cash" in rec["recommendation"]
    assert "% of your invested holdings" in rec["recommendation"]
    assert "pp (" not in rec["recommendation"]
    assert f"{SECTOR_ELEVATED:.0f}%" in rec["expected_outcome"]
    # the -10% sector-shock line is derived from the cash trim, not the reinvest one
    assert f"≈${round(rec['trim_target_dollar'] * 0.10):,.0f}" in rec["expected_outcome"]


def test_sector_trim_none_when_it_cannot_be_sized_and_no_reinvest_fallback():
    # sector market value above the book (inconsistent input): the card still fires on its
    # weight but names no dollar figure -- never the smaller reinvest number.
    rec = _sector_rec([{"ticker": "AAA", "weight": 40.0, "market_value": 120_000.0,
                        "sector": "Tech"}])
    assert rec is not None and rec["priority"] == "HIGH"
    assert rec["trim_target_dollar"] is None and rec["trim_target_pp"] is None
    assert rec["sector_value"] == 120_000.0 and rec["trim_basis"] == "cash_equity"
    assert "couldn't be computed" in rec["recommendation"]
    assert "≈$" not in rec["recommendation"]
    assert "15,000" not in rec["recommendation"] + rec["expected_outcome"]
    assert rec["trim_candidates"]                      # the basis-only priority list still exists


def test_sector_trim_on_the_net_capital_basis_does_not_shrink_the_denominator():
    # gate_denom 80,000 < pv 100,000 -> account basis: 40,000 / 80,000 = 50% of net capital.
    rec = _sector_rec([{"ticker": "AAA", "weight": 40.0, "market_value": 40_000.0,
                        "sector": "Tech"}], gate_denom=80_000.0)
    e = SECTOR_ELEVATED / 100.0
    assert rec["trim_basis"] == "cash_net_capital"
    assert rec["trim_target_denom"] == 80_000.0
    assert rec["trim_target_dollar"] == math.ceil(40_000.0 - e * 80_000.0)
    assert rec["trim_target_pp"] == round((40_000.0 - e * 80_000.0) / 80_000.0 * 100.0, 1)


def test_sector_card_band_follows_the_raw_share_alone():
    def pri(w):
        return _sector_rec([{"ticker": "AAA", "weight": w, "market_value": w * 1_000.0,
                             "sector": "Tech"}])["priority"]
    assert pri(SECTOR_ELEVATED) == "OK"
    assert pri(SECTOR_CEILING - 0.5) == "OK"
    assert pri(SECTOR_CEILING) == "MEDIUM"
    assert pri(SECTOR_TRIM_TRIGGER - 0.5) == "MEDIUM"
    assert pri(SECTOR_TRIM_TRIGGER) == "HIGH"


# ── same-day-buy trim exclusion (trades_df) ───────────────────────────────────
# A ticker recommended as a buy and bought hours earlier the same session must
# not immediately be the trim engine's #1 full-exit candidate (the SHOP case).

_SECTOR_BREACH_ROWS = [
    {"ticker": "OLDCO", "weight": 20.0, "market_value": 20_000.0, "sector": "Tech", "score": 50},
    {"ticker": "NEWCO", "weight": 20.0, "market_value": 20_000.0, "sector": "Tech", "score": 40},
]


def _et_noon_today_as_utc_iso() -> str:
    # traded_at is stored UTC (Supabase timestamptz) -- a bare date string would
    # parse as UTC-midnight, which is still the PREVIOUS day in ET (evening EDT/
    # EST the day before), so tests must build a real ET-local timestamp and
    # convert it, not hand a date-only string to a UTC-aware comparison.
    _today = _today_et()
    _ts_et = pytz.timezone("America/New_York").localize(
        datetime(_today.year, _today.month, _today.day, 12, 0)
    )
    return _ts_et.astimezone(pytz.utc).isoformat()


def test_same_day_buy_excluded_from_trim_and_recorded():
    trades_df = pd.DataFrame([
        {"ticker": "NEWCO", "action": "BUY", "traded_at": _et_noon_today_as_utc_iso()},
    ])
    port_df, held_data, port_risk, h_rets, pv, gd = make_risk_advisor_inputs(_SECTOR_BREACH_ROWS)
    recs = build_risk_advisor_recommendations(
        port_df, held_data, port_risk, h_rets, pv, gd, trades_df=trades_df
    )
    rec = find_rec(recs, "sector_concentration")
    assert rec is not None
    assert {c["ticker"] for c in rec["trim_candidates"]} == {"OLDCO"}
    assert {c["ticker"] for c in rec["trim_excluded_recent"]} == {"NEWCO"}


def test_same_day_buy_near_utc_midnight_boundary_still_excluded():
    # traded_at is stored UTC (Supabase timestamptz). A buy at 11:30 PM ET is
    # still "today" in ET but has already rolled into tomorrow's UTC calendar
    # date -- comparing raw UTC dates against _today_et() would silently miss
    # this real-world case (a buy late in the trading day), which is exactly
    # the boundary the SHOP whiplash fix needs to hold.
    _today = _today_et()
    _ts_et = pytz.timezone("America/New_York").localize(
        datetime(_today.year, _today.month, _today.day, 23, 30)
    )
    trades_df = pd.DataFrame([
        {"ticker": "NEWCO", "action": "BUY", "traded_at": _ts_et.astimezone(pytz.utc).isoformat()},
    ])
    port_df, held_data, port_risk, h_rets, pv, gd = make_risk_advisor_inputs(_SECTOR_BREACH_ROWS)
    recs = build_risk_advisor_recommendations(
        port_df, held_data, port_risk, h_rets, pv, gd, trades_df=trades_df
    )
    rec = find_rec(recs, "sector_concentration")
    assert {c["ticker"] for c in rec["trim_candidates"]} == {"OLDCO"}
    assert {c["ticker"] for c in rec["trim_excluded_recent"]} == {"NEWCO"}


def test_older_buy_not_excluded_from_trim():
    trades_df = pd.DataFrame([
        {"ticker": "NEWCO", "action": "BUY", "traded_at": "2020-01-01"},
    ])
    port_df, held_data, port_risk, h_rets, pv, gd = make_risk_advisor_inputs(_SECTOR_BREACH_ROWS)
    recs = build_risk_advisor_recommendations(
        port_df, held_data, port_risk, h_rets, pv, gd, trades_df=trades_df
    )
    rec = find_rec(recs, "sector_concentration")
    assert {c["ticker"] for c in rec["trim_candidates"]} == {"OLDCO", "NEWCO"}
    assert rec["trim_excluded_recent"] == []


def test_same_day_sell_does_not_exclude_from_trim():
    trades_df = pd.DataFrame([
        {"ticker": "NEWCO", "action": "SELL", "traded_at": _today_et().isoformat()},
    ])
    port_df, held_data, port_risk, h_rets, pv, gd = make_risk_advisor_inputs(_SECTOR_BREACH_ROWS)
    recs = build_risk_advisor_recommendations(
        port_df, held_data, port_risk, h_rets, pv, gd, trades_df=trades_df
    )
    rec = find_rec(recs, "sector_concentration")
    assert {c["ticker"] for c in rec["trim_candidates"]} == {"OLDCO", "NEWCO"}
    assert rec["trim_excluded_recent"] == []


def test_sector_members_cover_every_holding_in_the_top_sector():
    # brief-consolidation C1: `sector_members` is EVERY holding of the top sector (not
    # just the top 3 by weight, and not only the trim-eligible), sorted by ticker, so
    # the Act card can tell which of them today's call already sells.
    rows = [
        {"ticker": "DDD", "weight": 12.0, "market_value": 12_000.0, "sector": "Tech", "score": 50},
        {"ticker": "AAA", "weight": 11.0, "market_value": 11_000.0, "sector": "Tech", "score": 60},
        {"ticker": "CCC", "weight": 10.0, "market_value": 10_000.0, "sector": "Tech", "score": float("nan")},
        {"ticker": "BBB", "weight": 9.0, "market_value": 9_000.0, "sector": "Tech", "score": 70},
        {"ticker": "EEE", "weight": 5.0, "market_value": 5_000.0, "sector": "Energy", "score": 70},
    ]
    port_df, held_data, port_risk, h_rets, pv, gd = make_risk_advisor_inputs(rows)
    trades_df = pd.DataFrame([
        {"ticker": "BBB", "action": "BUY", "traded_at": _et_noon_today_as_utc_iso()},
    ])
    rec = find_rec(build_risk_advisor_recommendations(
        port_df, held_data, port_risk, h_rets, pv, gd, trades_df=trades_df),
        "sector_concentration")
    assert rec["sector"] == "Tech"
    assert rec["sector_members"] == [
        {"ticker": "AAA", "market_value": 11_000.0},
        {"ticker": "BBB", "market_value": 9_000.0},      # 4th by weight AND a same-day buy
        {"ticker": "CCC", "market_value": 10_000.0},     # no composite: not trim-eligible
        {"ticker": "DDD", "market_value": 12_000.0},
    ]
    assert len(rec["root_tickers"]) == 3                 # root_tickers stays the top 3
    assert {m["ticker"] for m in rec["sector_members"]} == {"AAA", "BBB", "CCC", "DDD"}


def test_no_trades_df_is_backward_compatible():
    recs = _recs(_SECTOR_BREACH_ROWS)  # trades_df omitted entirely
    rec = find_rec(recs, "sector_concentration")
    assert {c["ticker"] for c in rec["trim_candidates"]} == {"OLDCO", "NEWCO"}
    assert rec["trim_excluded_recent"] == []


# ── single-name concentration ─────────────────────────────────────────────────

def test_single_name_overweight_strong_conviction_flagged():
    rows = [{
        "ticker": "AAA", "weight": SINGLE_NAME_CEILING + 5, "market_value": 20_000.0,
        "score": WEAK_CONVICTION_SCORE + 10,
    }]
    recs = _recs(rows)
    rec = find_rec(recs, "single_name_concentration")
    assert rec is not None
    assert rec["priority"] == "MEDIUM"


def _sn_rec(excess_pp, price):
    rows = [{
        "ticker": "AAA", "weight": SINGLE_NAME_CEILING + excess_pp, "market_value": 20_000.0,
        "score": WEAK_CONVICTION_SCORE + 10, "price": price,
    }]
    return find_rec(_recs(rows), "single_name_concentration")


def test_single_name_under_one_share_excess_sizes_no_trim():
    # 0.05pp of the $100k book = $50 < one $100 share: no trim is proposed, the
    # card stays (awareness) at MEDIUM so the Tune-up lane (HIGH/MEDIUM only)
    # still shows it.
    rec = _sn_rec(0.05, 100.0)
    assert rec is not None
    assert rec["trim_sized"] is False
    # A4 C3a-i: the card sells nothing and states its decision in `single_name_decision`, so
    # the sale text is blank at the source (the size flag stays for the readers that use it).
    assert rec["recommendation"] == "" and rec["expected_outcome"] == ""
    assert rec["priority"] == "MEDIUM"


def test_single_name_trim_shares_floors_the_unrounded_excess():
    # 0.2504pp of the $100k book = $250.40; at $125.10 that is 2.0016 shares -> 2.
    # Flooring the whole-dollar figure ($250) instead read 1.998 -> 1, one short, so
    # a 1-share Act sell would have "covered" the card (BriefSkipSizeBlind B-C3 review).
    rec = _sn_rec(0.2504, 125.10)
    assert rec["trim_shares"] == 2
    assert rec["trim_sized"] is True


def test_single_name_one_share_or_more_keeps_trim_size():
    rec = _sn_rec(5.0, 100.0)
    assert rec["trim_sized"] is True
    assert rec["recommendation"] == "" and rec["expected_outcome"] == ""   # A4 C3a-i: blank
    assert rec["trim_shares"] >= 1                                         # the size stays


@pytest.mark.parametrize("price", [None, 0.0, -5.0])
def test_single_name_unknown_price_keeps_trim_sized(price):
    rec = _sn_rec(0.05, price)
    assert rec["trim_sized"] is True
    assert rec["recommendation"] == "" and rec["expected_outcome"] == ""   # A4 C3a-i: blank


def test_single_name_overweight_weak_conviction_not_flagged_here():
    # Overweight + WEAK is the daily_briefing "weak-large" flag's job, not this
    # one's -- this rec is deliberately conviction-INDEPENDENT-above-the-gate,
    # gated to score >= WEAK_CONVICTION_SCORE so the two surfaces never double-fire.
    rows = [{
        "ticker": "AAA", "weight": SINGLE_NAME_CEILING + 5, "market_value": 20_000.0,
        "score": WEAK_CONVICTION_SCORE - 10,
    }]
    recs = _recs(rows)
    assert find_rec(recs, "single_name_concentration") is None


def test_single_name_overweight_withheld_nan_score_fires_as_conviction_unmeasured():
    # 2026-10-02 audit H3: a withheld/NaN composite (fundamentals unavailable,
    # or an ETF with no cost data) must still fire this card -- the 15%
    # single-name ceiling is a pure SIZE/RISK limit, independent of whether
    # conviction could be measured at all. The old `score = tr["score"]`
    # (`_f()`-coerced) read a withheld NaN as 0.0, which is BELOW
    # WEAK_CONVICTION_SCORE and so always failed to fire for an oversized
    # holding mid-data-outage -- exactly the fail-open this fix closes.
    rows = [{
        "ticker": "AAA", "weight": SINGLE_NAME_CEILING + 5, "market_value": 20_000.0,
        "score": float("nan"),
    }]
    recs = _recs(rows)
    rec = find_rec(recs, "single_name_concentration")
    assert rec is not None
    assert rec["priority"] == "MEDIUM"
    # Copy must disclose "unmeasured", never imply a real, measured weak score.
    assert "unmeasured" in rec["problem"].lower()
    assert "unmeasured" in rec["root_cause"].lower()
    assert "unmeasured" in rec["root_tickers"][0]["label"].lower()
    assert "score 0" not in rec["problem"].lower()
    assert "score 0" not in rec["root_cause"].lower()
    assert "score 0" not in rec["root_tickers"][0]["label"].lower()


def test_single_name_overweight_withheld_none_score_also_fires():
    # A raw None (not just a NaN float) must take the identical path --
    # `score_raw` is built via `_beta_ok`, which returns None for both.
    rows = [{
        "ticker": "AAA", "weight": SINGLE_NAME_CEILING + 5, "market_value": 20_000.0,
        "score": None,
    }]
    recs = _recs(rows)
    assert find_rec(recs, "single_name_concentration") is not None


def test_single_name_overweight_withheld_never_double_surfaces_with_weak_large():
    # Cross-module regression: an oversized withheld holding must fire on
    # EXACTLY ONE of {risk_advisor's single_name_concentration card,
    # daily_briefing's weak-large flag} -- never both, never neither. Built
    # as one shared port_df run through BOTH real functions, rather than
    # assumed from the audit's own description.
    weight = SINGLE_NAME_CEILING + 5
    assert weight > LARGE_POSITION_WEIGHT_PCT  # clears both cards' weight gates
    port_df = pd.DataFrame([{
        "Ticker":           "AAA",
        "Weight (%)":       weight,
        "Market Value":     20_000.0,
        "Price":            100.0,
        "P&L (%)":          0.0,
        "Score":            float("nan"),
        "Score Available":  False,
        "Signal":           "Hold",
        "Sector":           "Tech",
        "Gap to Stop (%)":  None,
        "Shares":           10,
        "1M Momentum":      0.0,
        "Stop":             90.0,
    }])
    held_data = {"AAA": {"risk_metrics": {
        "beta": 1.0, "sharpe": 1.0, "sortino": 1.0,
        "max_drawdown": -5.0, "var_95": -2.0,
    }}}
    h_rets = {"AAA": 0.0}
    port_risk = {
        "beta": 1.0, "ann_volatility": 15.0, "sharpe": 1.2, "sortino": 1.0,
        "var_95_pct": None, "cvar_95_pct": None, "max_drawdown": -5.0,
    }

    recs = build_risk_advisor_recommendations(
        port_df, held_data, port_risk, h_rets, 100_000.0, None,
    )
    assert find_rec(recs, "single_name_concentration") is not None

    items = _review_list(port_df, [], [], {}, date(2026, 7, 27), portfolio_value=100_000.0)
    # The weak-large flag (a 🔍 Watch or a reason_key weak_large trim) stays off AAA. A4 C3b-1: the
    # Brief's own single-name trim (reason_key concentration; AAA is 20%, above the 18% trigger) is
    # a different rule on the same name, so it is the one AAA item; the Tune-up card defers to it.
    aaa = [i for i in items if i.get("ticker") == "AAA"]
    assert not [i for i in aaa if i.get("icon") == "🔍"
                or (i.get("action") or {}).get("reason_key") == "weak_large"]
    assert [(i.get("action") or {}).get("reason_key") for i in aaa] == ["concentration"]


# ── beta_repair Phase 1 — characterization test (written BEFORE the refactor) ──
# Pins today's inline _new_beta arithmetic (risk_advisor.py's beta rec, the
# 50%-of-top-contributor trim math) bit-for-bit so importing
# beta_repair.expected_beta_after_trim to replace the inline formula is a pure
# generalization, not a behaviour change. If this test ever needs to change,
# the beta rec's numbers changed and that is a decision-formula change
# requiring its own Opus review, not a refactor.
# BetaTrimOvershoot 2026-12-04 (+ round 2): the card sells the smaller of the cap and the
# target-reaching amount, so this characterizes the CAPPED (50%) arithmetic at book beta
# 2.46 (the target needs $9,972, more than the 50% cap). The capped headline prices the 73
# whole shares it names ($7,300 at $100) and takes the new beta from that sale over the
# book value. The to-target arithmetic is pinned in tests/test_beta_trim_to_target.py.

def test_beta_rec_trim_arithmetic_characterization():
    rows = [{"ticker": "HIGH", "weight": 60.0, "market_value": 14700.0, "beta": 4.15}]
    recs = _recs(rows, beta=2.46, portfolio_value=24500.0)
    rec = find_rec(recs, "beta")
    assert rec is not None
    assert "2.46 → 1.74" in rec["recommendation"]
    assert rec["recommendation"].startswith("Sell ≈50% of **HIGH** (73 sh, ≈$7,300)")
    assert "≈$1,764" in rec["recommendation"]
    assert "1.74" in rec["expected_outcome"]
    assert "≈$3,528" in rec["expected_outcome"]
    assert rec["root_tickers"][0] == {
        "ticker": "HIGH",
        "value": 4.15,
        "weight": 60.0,
        "market_value": 14700.0,
        "label": "β 4.15  ·  60.0% of portfolio",
        "_contrib": 2.49,
    }


# ── beta rec same-day-buy exclusion (B1, beta_repair Phase 1) ────────────────
# Mirrors the sector-concentration rec's same-day-BUY exclusion above -- the
# beta rec previously had NO such guard: Grow Today could recommend a buy at
# 08:00 and the beta card could name that exact position for a trim the same
# afternoon. Uses the SAME trades_df / _bought_today mechanism, walking past
# an excluded top contributor to the next one instead of filtering a list.

_TWO_HIGH_BETA_ROWS = [
    {"ticker": "TOPBETA", "weight": 60.0, "market_value": 14_700.0, "beta": 4.15},
    {"ticker": "NEXTBETA", "weight": 20.0, "market_value": 4_900.0, "beta": 2.0},
]


def test_beta_rec_excludes_same_day_buy_top_contributor():
    trades_df = pd.DataFrame([
        {"ticker": "TOPBETA", "action": "BUY", "traded_at": _et_noon_today_as_utc_iso()},
    ])
    port_df, held_data, port_risk, h_rets, pv, gd = make_risk_advisor_inputs(
        _TWO_HIGH_BETA_ROWS, beta=1.88, portfolio_value=24_500.0,
    )
    recs = build_risk_advisor_recommendations(
        port_df, held_data, port_risk, h_rets, pv, gd, trades_df=trades_df,
    )
    rec = find_rec(recs, "beta")
    assert rec is not None
    # root_tickers stays the full top-3 by contribution, unfiltered (frozen
    # contract -- 4 downstream consumers depend on its shape/membership).
    assert rec["root_tickers"][0]["ticker"] == "TOPBETA"
    # But the ACTUAL trim recommendation skips the same-day-bought name and
    # names the next contributor instead.
    assert "TOPBETA" not in rec["recommendation"].split("saving")[0] or (
        "Sell ≈49% of **NEXTBETA**" in rec["recommendation"]
    )
    assert "Sell ≈49% of **NEXTBETA** (24 sh, " in rec["recommendation"]
    assert {c["ticker"] for c in rec["beta_trim_excluded_recent"]} == {"TOPBETA"}


def test_beta_rec_all_top_contributors_bought_today_falls_back_honestly():
    trades_df = pd.DataFrame([
        {"ticker": "TOPBETA", "action": "BUY", "traded_at": _et_noon_today_as_utc_iso()},
        {"ticker": "NEXTBETA", "action": "BUY", "traded_at": _et_noon_today_as_utc_iso()},
    ])
    port_df, held_data, port_risk, h_rets, pv, gd = make_risk_advisor_inputs(
        _TWO_HIGH_BETA_ROWS, beta=1.88, portfolio_value=24_500.0,
    )
    recs = build_risk_advisor_recommendations(
        port_df, held_data, port_risk, h_rets, pv, gd, trades_df=trades_df,
    )
    rec = find_rec(recs, "beta")
    assert rec is not None
    assert "bought today" in rec["recommendation"]
    assert {c["ticker"] for c in rec["beta_trim_excluded_recent"]} == {"TOPBETA", "NEXTBETA"}


def test_beta_rec_no_trades_df_is_backward_compatible():
    recs = _recs(_TWO_HIGH_BETA_ROWS, beta=1.88, portfolio_value=24_500.0)
    rec = find_rec(recs, "beta")
    assert rec is not None
    assert rec["beta_trim_excluded_recent"] == []
    # TOPBETA's 4.15 beta reaches the target well inside 50% of it: the card sells to the target
    assert "Sell ≈34% of **TOPBETA**" in rec["recommendation"]


def test_ok_beta_carries_empty_excluded_recent_key():
    recs = _recs(_ONE_ROW, beta=1.0)
    rec = find_rec(recs, "ok_beta")
    assert rec is not None
    assert rec["beta_trim_excluded_recent"] == []


# ── beta rec carries the 50% trim in whole shares (BriefSkipSizeBlind B-C3) ────

def _beta_shares_rec(rows, **kw):
    return find_rec(_recs(rows, beta=1.88, portfolio_value=24_500.0), "beta") if not kw else find_rec(
        build_risk_advisor_recommendations(
            *make_risk_advisor_inputs(rows, beta=1.88, portfolio_value=24_500.0), **kw), "beta")


def test_beta_rec_trim_shares_is_ceiling_of_the_target_dollars_over_price():
    # BetaTrimOvershoot: the target needs $4,985.96 of this position (within the 50% cap)
    rec = _beta_shares_rec([{"ticker": "HIGH", "weight": 60.0, "market_value": 14_700.0,
                             "beta": 4.15, "price": 100.0}])
    assert rec["trim_shares"] == 50                      # 49.86 rounds UP to still reach it
    assert rec["beta_levers"]["trim"]["ticker"] == "HIGH"
    rec = _beta_shares_rec([{"ticker": "HIGH", "weight": 60.0, "market_value": 14_700.0,
                             "beta": 4.15, "price": 200.0}])
    assert rec["trim_shares"] == 25                      # 24.93 rounds up


def test_beta_rec_capped_trim_shares_is_floor_of_half_the_position_over_price():
    # a $100,000 book: the target ($20,350) is beyond the position, so the capped 50% trim
    rows = [{"ticker": "HIGH", "weight": 60.0, "market_value": 14_700.0, "beta": 4.15,
             "price": 100.0}]
    rec = find_rec(_recs(rows, beta=1.88, portfolio_value=100_000.0), "beta")
    assert rec["trim_shares"] == 73                      # 7,350 / 100
    rows[0]["price"] = 200.0
    rec = find_rec(_recs(rows, beta=1.88, portfolio_value=100_000.0), "beta")
    assert rec["trim_shares"] == 36                      # 36.75 floors, never rounds up


def test_beta_rec_trim_shares_sub_share_position_is_zero():
    # 0.735 sh held: the target needs a whole share, more than the cap's floored 0 -> capped
    rec = _beta_shares_rec([{"ticker": "HIGH", "weight": 60.0, "market_value": 14_700.0,
                             "beta": 4.15, "price": 20_000.0, "shares": 0.735}])
    assert rec["trim_shares"] == 0 and isinstance(rec["trim_shares"], int)


def test_beta_rec_trim_shares_none_when_price_unusable():
    for px in (0.0, float("nan"), None, float("inf"), -5.0):
        rec = _beta_shares_rec([{"ticker": "HIGH", "weight": 60.0, "market_value": 14_700.0,
                                 "beta": 4.15, "price": px}])
        assert rec["trim_shares"] is None, px


def test_beta_rec_trim_shares_none_with_no_trim_candidate():
    trades_df = pd.DataFrame([
        {"ticker": "TOPBETA", "action": "BUY", "traded_at": _et_noon_today_as_utc_iso()},
        {"ticker": "NEXTBETA", "action": "BUY", "traded_at": _et_noon_today_as_utc_iso()},
    ])
    rec = _beta_shares_rec(_TWO_HIGH_BETA_ROWS, trades_df=trades_df)
    assert rec["trim_shares"] is None and rec["beta_levers"]["trim"] is None


def test_beta_rec_trim_shares_follows_the_bought_today_skip():
    trades_df = pd.DataFrame([
        {"ticker": "TOPBETA", "action": "BUY", "traded_at": _et_noon_today_as_utc_iso()},
    ])
    rec = _beta_shares_rec(_TWO_HIGH_BETA_ROWS, trades_df=trades_df)
    assert rec["beta_levers"]["trim"]["ticker"] == "NEXTBETA"
    assert rec["trim_shares"] == 24                      # 2,450 / 100 floors 24.5


@pytest.mark.parametrize("shares,price,want", [
    (2, 271.10, 1),    # round(mv / 2) / price would floor to 0 (Opus review 2026-11-26)
    (4, 100.20, 2),    # ... 1
    (10, 50.10, 5),    # ... 4
    (6, 173.40, 3),    # ... 2
    (1, 500.00, 0),    # one share: half is under one share -> sizes no trade
    (2.5, 80.0, 1),    # fractional holding floors
])
def test_beta_rec_trim_shares_from_the_share_count_never_one_short(shares, price, want):
    rec = _beta_shares_rec([{"ticker": "HIGH", "weight": 60.0, "market_value": shares * price,
                             "beta": 4.15, "price": price, "shares": shares}])
    assert rec["trim_shares"] == want


@pytest.mark.parametrize("shares,price,want", [(2, 271.10, 1), (4, 100.20, 2), (10, 50.10, 5)])
def test_beta_rec_trim_shares_without_a_share_count_floors_the_unrounded_value(shares, price, want):
    rec = _beta_shares_rec([{"ticker": "HIGH", "weight": 60.0, "market_value": shares * price,
                             "beta": 4.15, "price": price}])
    assert rec["trim_shares"] == want


def test_ok_beta_has_no_trim_shares():
    rec = find_rec(_recs(_ONE_ROW, beta=1.0), "ok_beta")
    assert rec.get("trim_shares") is None


# ── beta rec honest "full trim to target" claim (replaces the false 8-10% add) ─

def test_beta_rec_full_trim_within_position_states_exact_dollars_and_pct():
    # BetaTrimOvershoot: "trimming further" now only appears when the target needs MORE than
    # the 50% cap but still fits inside the position -- dollars_to_target_trim(2.46, 24500,
    # 1.3, 4.15) ~= $9,972, between 50% ($7,350) and the whole $14,700 market value. It quotes
    # the whole shares that reach it (100 sh @ $100), more than the capped headline (73 sh).
    rows = [{"ticker": "HIGH", "weight": 60.0, "market_value": 14_700.0, "beta": 4.15}]
    recs = _recs(rows, beta=2.46, portfolio_value=24_500.0)
    rec = find_rec(recs, "beta")
    assert rec is not None
    assert rec["recommendation"].startswith("Sell ≈50% of **HIGH** (73 sh, ")
    assert ("Trimming further into **HIGH** — selling 100 sh (≈$10,000, ≈68% of the position) "
            "in total") in rec["recommendation"]
    assert "reach the full 1.3 target on its own" in rec["recommendation"]


def test_beta_rec_full_trim_exceeds_position_discloses_shortfall():
    # A small, low-market-value top contributor: even fully liquidating it
    # can't supply enough dollars to reach target alone.
    rows = [{"ticker": "TINY", "weight": 60.0, "market_value": 100.0, "beta": 4.15}]
    recs = _recs(rows, beta=1.88, portfolio_value=24_500.0)
    rec = find_rec(recs, "beta")
    assert rec is not None
    assert "needs more than TINY alone can supply" in rec["recommendation"]


def test_beta_rec_never_asserts_a_specific_add_percentage_claim():
    # The old false claim ("adding 8-10% ... reaches target beta 1.3") was
    # arithmetically wrong by ~8x. CLAUDE.md doc-integrity: a wrong number in
    # a decision-support surface erodes trust. This exact phrase must never
    # render again on the beta rec.
    rows = [{"ticker": "HIGH", "weight": 60.0, "market_value": 14_700.0, "beta": 4.15}]
    recs = _recs(rows, beta=1.88, portfolio_value=24_500.0)
    rec = find_rec(recs, "beta")
    assert "8–10%" not in rec["recommendation"]
    assert "consider adding" not in rec["recommendation"]


# ── beta_levers structured payload (Phase 2, leverage disclosure) ────────────

def test_beta_levers_trim_payload_present_and_matches_prose_numbers():
    rows = [{"ticker": "HIGH", "weight": 60.0, "market_value": 14_700.0, "beta": 4.15}]
    recs = _recs(rows, beta=1.88, portfolio_value=24_500.0)
    rec = find_rec(recs, "beta")
    assert rec is not None
    levers = rec["beta_levers"]
    assert levers["target"] == 1.3
    trim = levers["trim"]
    assert trim is not None
    assert trim["ticker"] == "HIGH"
    assert trim["position_beta"] == 4.15
    # BetaTrimOvershoot: the trim is the target-reaching $4,985.96 rounded up to whole shares
    # (no share count given: 50 sh @ $100 = $5,000, 34% of the position)
    assert trim["trim_dollars"] == 5_000
    assert trim["new_beta_after"] == 1.3
    assert trim["sell_fraction"] == pytest.approx(5_000 / 14_700.0)
    assert trim["reaches_target"] is True
    assert trim["market_value"] == 14_700.0
    assert trim["dollars_to_target"] == pytest.approx(4_985.96, abs=0.01)
    assert trim["within_position"] is True


def test_beta_levers_trim_none_when_no_honest_candidate():
    trades_df = pd.DataFrame([
        {"ticker": "TOPBETA", "action": "BUY", "traded_at": _et_noon_today_as_utc_iso()},
        {"ticker": "NEXTBETA", "action": "BUY", "traded_at": _et_noon_today_as_utc_iso()},
    ])
    port_df, held_data, port_risk, h_rets, pv, gd = make_risk_advisor_inputs(
        _TWO_HIGH_BETA_ROWS, beta=1.88, portfolio_value=24_500.0,
    )
    recs = build_risk_advisor_recommendations(
        port_df, held_data, port_risk, h_rets, pv, gd, trades_df=trades_df,
    )
    rec = find_rec(recs, "beta")
    assert rec is not None
    assert rec["beta_levers"]["trim"] is None
    assert rec["beta_levers"]["target"] == 1.3


def test_beta_levers_trim_within_position_false_when_position_too_small():
    rows = [{"ticker": "TINY", "weight": 60.0, "market_value": 100.0, "beta": 4.15}]
    recs = _recs(rows, beta=1.88, portfolio_value=24_500.0)
    rec = find_rec(recs, "beta")
    assert rec is not None
    trim = rec["beta_levers"]["trim"]
    assert trim["within_position"] is False
    assert trim["dollars_to_target"] is not None
    assert trim["dollars_to_target"] > trim["market_value"]


def test_ok_beta_carries_beta_levers_key_with_none_trim():
    recs = _recs(_ONE_ROW, beta=1.0)
    rec = find_rec(recs, "ok_beta")
    assert rec is not None
    assert rec["beta_levers"] == {"target": None, "trim": None}

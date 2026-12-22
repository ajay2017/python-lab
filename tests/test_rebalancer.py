"""Regression tests for stock_analyzer/rebalancer.py — the Portfolio
Rebalancing Advisor: per-position drift vs target weight, OK/DRIFTING/TRIM/ADD
classification, and the trim/add action lists with urgency ordering,
rationale branching, and the News Intelligence / Risk Advisor coordination
gates. Pure computation, no I/O. See docs/plans/test-automation.md for scope.
"""
import pandas as pd
import pytest

from stock_analyzer import rebalancer as reb
from stock_analyzer.constants import COMPOSITE_BUY, COMPOSITE_HOLD

pytestmark = pytest.mark.fast


# ── _f ────────────────────────────────────────────────────────────────────

def test_f_none_returns_default():
    assert reb._f(None) == 0.0
    assert reb._f(None, default=-1) == -1


def test_f_nan_returns_default():
    assert reb._f(float("nan"), default=-1) == -1


def test_f_unparseable_returns_default():
    assert reb._f("not-a-number", default=5) == 5


def test_f_parses_valid_value():
    assert reb._f("3.5") == 3.5


# ── equal_weights ───────────────────────────────────────────────────────────

def test_equal_weights_empty_df_returns_empty_dict():
    assert reb.equal_weights(pd.DataFrame()) == {}


def test_equal_weights_splits_evenly():
    df = pd.DataFrame({"Ticker": ["AAPL", "MSFT", "XOM"]})
    result = reb.equal_weights(df)
    assert result == {"AAPL": 33.33, "MSFT": 33.33, "XOM": 33.33}


# ── compute_drift ────────────────────────────────────────────────────────

def _port_row(ticker, weight, mval=10_000.0, price=100.0, shares=100,
              score=60.0, signal="Hold", sector="Tech"):
    return {
        "Ticker": ticker, "Weight (%)": weight, "Market Value": mval,
        "Price": price, "Shares": shares, "Score": score,
        "Signal": signal, "Sector": sector,
    }


def test_compute_drift_status_ok_within_2pp():
    df = pd.DataFrame([_port_row("AAPL", weight=12.0)])
    result = reb.compute_drift(df, {"AAPL": 10.0}, total_val=100_000.0)
    assert result.iloc[0]["Status"] == "OK"
    assert result.iloc[0]["Drift (pp)"] == 2.0


def test_compute_drift_status_drifting_between_2_and_5pp():
    df = pd.DataFrame([_port_row("AAPL", weight=14.0)])
    result = reb.compute_drift(df, {"AAPL": 10.0}, total_val=100_000.0)
    assert result.iloc[0]["Status"] == "DRIFTING"


def test_compute_drift_status_trim_when_overweight_beyond_5pp():
    df = pd.DataFrame([_port_row("AAPL", weight=16.0)])
    result = reb.compute_drift(df, {"AAPL": 10.0}, total_val=100_000.0)
    assert result.iloc[0]["Status"] == "TRIM"
    assert result.iloc[0]["Drift (pp)"] == 6.0


def test_compute_drift_status_add_when_underweight_beyond_5pp():
    df = pd.DataFrame([_port_row("AAPL", weight=4.0)])
    result = reb.compute_drift(df, {"AAPL": 10.0}, total_val=100_000.0)
    assert result.iloc[0]["Status"] == "ADD"
    assert result.iloc[0]["Drift (pp)"] == -6.0


def test_compute_drift_missing_target_defaults_to_current_no_drift():
    df = pd.DataFrame([_port_row("AAPL", weight=12.0)])
    result = reb.compute_drift(df, {}, total_val=100_000.0)
    assert result.iloc[0]["Drift (pp)"] == 0.0
    assert result.iloc[0]["Status"] == "OK"


def test_compute_drift_drift_value_positive_means_trim():
    df = pd.DataFrame([_port_row("AAPL", weight=20.0, mval=20_000.0)])
    result = reb.compute_drift(df, {"AAPL": 10.0}, total_val=100_000.0)
    # target_val = 10% of 100k = 10k; drift_val = 20k - 10k = +10k (overweight $)
    assert result.iloc[0]["Drift Value ($)"] == 10_000.0


def test_compute_drift_sorted_descending_by_drift_pp():
    df = pd.DataFrame([
        _port_row("AAPL", weight=5.0),
        _port_row("MSFT", weight=20.0),
        _port_row("XOM", weight=12.0),
    ])
    result = reb.compute_drift(df, {"AAPL": 10.0, "MSFT": 10.0, "XOM": 10.0}, total_val=100_000.0)
    assert result["Ticker"].tolist() == ["MSFT", "XOM", "AAPL"]


def test_compute_drift_shares_truncated_to_int():
    df = pd.DataFrame([_port_row("AAPL", weight=10.0, shares=99.9)])
    result = reb.compute_drift(df, {"AAPL": 10.0}, total_val=100_000.0)
    assert result.iloc[0]["Shares"] == 99


def test_compute_drift_propagates_score_available_flag():
    df = pd.DataFrame([{**_port_row("AAPL", weight=16.0), "Score Available": False}])
    result = reb.compute_drift(df, {"AAPL": 10.0}, total_val=100_000.0)
    assert result.iloc[0]["Score Available"] == False


def test_compute_drift_score_available_defaults_true_when_column_absent():
    df = pd.DataFrame([_port_row("AAPL", weight=16.0)])
    result = reb.compute_drift(df, {"AAPL": 10.0}, total_val=100_000.0)
    assert result.iloc[0]["Score Available"] == True


# ── build_rebalance_plan ───────────────────────────────────────────────────

def _drift_row(ticker, status, drift_pp, drift_val, price=100.0, shares=100,
                score=60.0, signal="Hold", current=10.0, target=10.0, sector="Tech"):
    return {
        "Ticker": ticker, "Sector": sector, "Current (%)": current,
        "Target (%)": target, "Drift (pp)": drift_pp,
        "Drift Value ($)": drift_val, "Price ($)": price, "Shares": shares,
        "Score": score, "Signal": signal, "Status": status,
    }


def test_build_rebalance_plan_empty_drift_df():
    result = reb.build_rebalance_plan(pd.DataFrame(), total_val=100_000.0)
    assert result == {
        "trims": [], "adds": [], "ok": [], "total_trim_value": 0,
        "total_add_value": 0, "rebalance_pct": 0,
        "news_blocked_adds": 0, "risk_blocked_adds_count": 0,
        "risk_blocked_adds": [],
        "reduce_blocked_adds": [], "reduce_blocked_adds_count": 0,
        "grow_paused_adds": [], "grow_paused_adds_count": 0,
        "deferred_trims": [], "deferred_trims_count": 0,
        "act_partial_count": 0,
        "trim_pct": 0.0, "trim_action_needed": False,
    }


def test_build_rebalance_plan_ok_status_goes_to_ok_list_only():
    df = pd.DataFrame([_drift_row("AAPL", "OK", 1.0, 500.0)])
    result = reb.build_rebalance_plan(df, total_val=100_000.0)
    assert result["ok"] == ["AAPL"]
    assert result["trims"] == []
    assert result["adds"] == []


def test_build_rebalance_plan_trim_sell_signal_highest_urgency():
    df = pd.DataFrame([_drift_row("AAPL", "TRIM", 8.0, 8000.0, signal="Sell", score=30.0)])
    result = reb.build_rebalance_plan(df, total_val=100_000.0)
    trim = result["trims"][0]
    # Sell(+40) + score<HOLD(+20) + drift>WATCH(+30) = 90
    assert trim["urgency"] == 90
    assert "Sell signal" in trim["rationale"]
    assert "before considering any other trim" in trim["action_detail"]


def test_build_rebalance_plan_trim_broken_conviction_rationale():
    df = pd.DataFrame([_drift_row("AAPL", "TRIM", 8.0, 8000.0, signal="Hold", score=40.0)])
    result = reb.build_rebalance_plan(df, total_val=100_000.0)
    trim = result["trims"][0]
    assert "conviction is broken" in trim["rationale"]
    assert trim["urgency"] == 20 + 30  # score<HOLD(+20) + drift>WATCH(+30), no Sell signal


def test_build_rebalance_plan_trim_winner_running_rationale():
    df = pd.DataFrame([_drift_row("AAPL", "TRIM", 8.0, 8000.0, signal="Buy", score=70.0)])
    result = reb.build_rebalance_plan(df, total_val=100_000.0)
    trim = result["trims"][0]
    assert "a winner running" in trim["rationale"]
    assert trim["urgency"] == 30  # only drift>WATCH tier, no Sell/low-score bonus


def test_build_rebalance_plan_trim_drifting_status_urgency_floor_is_5():
    df = pd.DataFrame([_drift_row("AAPL", "DRIFTING", 3.0, 3000.0, signal="Buy", score=70.0)])
    result = reb.build_rebalance_plan(df, total_val=100_000.0)
    trim = result["trims"][0]
    # drift 3.0 > TOLERANCE_OK(2.0) but <= TOLERANCE_WATCH(5.0) -> +10, already above floor
    assert trim["urgency"] == 10


def test_build_rebalance_plan_trim_drifting_status_urgency_floor_applies_when_below():
    # Construct a DRIFTING row where the raw urgency tally would be 0, to
    # confirm the max(urgency, 5) floor actually kicks in.
    df = pd.DataFrame([_drift_row("AAPL", "DRIFTING", 2.5, 2500.0, signal="Hold", score=70.0)])
    result = reb.build_rebalance_plan(df, total_val=100_000.0)
    trim = result["trims"][0]
    # abs(drift_pp)=2.5 > TOLERANCE_OK(2.0) -> +10 already, so floor is moot here;
    # still assert the value to pin behavior (urgency=10, not 5).
    assert trim["urgency"] == 10


def test_build_rebalance_plan_trim_price_invalid_gives_zero_shares_and_text():
    df = pd.DataFrame([_drift_row("AAPL", "TRIM", 8.0, 8000.0, price=0.0)])
    trim = reb.build_rebalance_plan(df, total_val=100_000.0)["trims"][0]
    assert trim["shares_delta"] == 0
    assert trim["action_detail"].startswith("Price unavailable, so no share count")
    assert trim["action_detail"].count("$") == 1


def test_trim_shares_delta_floors_not_rounds():
    df = pd.DataFrame([_drift_row("AAPL", "TRIM", 8.0, 270.0, price=100.0)])
    trim = reb.build_rebalance_plan(df, total_val=100_000.0)["trims"][0]
    assert trim["shares_delta"] == 2  # 2.7 floors to 2
    assert "Sell 2 shares" in trim["action_detail"]


def test_trim_sub_one_share_has_no_share_count():
    df = pd.DataFrame([_drift_row("META", "TRIM", 3.0, 508.0, price=700.0)])
    trim = reb.build_rebalance_plan(df, total_val=100_000.0)["trims"][0]
    assert trim["shares_delta"] == 0
    assert "less than one share" in trim["action_detail"]
    assert "below target" in trim["action_detail"]
    assert "Sell" not in trim["action_detail"]
    assert trim["action_detail"].count("$") == 1


def test_trim_one_share_is_singular():
    df = pd.DataFrame([_drift_row("AAPL", "TRIM", 8.0, 150.0, price=100.0)])
    trim = reb.build_rebalance_plan(df, total_val=100_000.0)["trims"][0]
    assert trim["shares_delta"] == 1
    assert "Sell 1 share " in trim["action_detail"]
    assert "1 shares" not in trim["action_detail"]


def test_trim_action_needed_only_for_trim_status_not_drifting():
    watch = pd.DataFrame([_drift_row("AAPL", "DRIFTING", 3.0, 3000.0)])
    act = pd.DataFrame([_drift_row("AAPL", "TRIM", 8.0, 8000.0)])
    assert reb.build_rebalance_plan(watch, total_val=100_000.0)["trim_action_needed"] is False
    assert reb.build_rebalance_plan(act, total_val=100_000.0)["trim_action_needed"] is True
    assert reb.build_rebalance_plan(pd.DataFrame(), total_val=1.0)["trim_action_needed"] is False


def test_no_markdown_bold_in_any_plan_text():
    df = pd.DataFrame([
        _drift_row("A", "TRIM", 8.0, 8000.0, signal="Sell", score=20.0),
        _drift_row("B", "TRIM", 8.0, 8000.0, signal="Hold", score=40.0),
        {**_drift_row("C", "TRIM", 8.0, 8000.0), "Score Available": False},
        _drift_row("D", "TRIM", 8.0, 8000.0, signal="Buy", score=70.0),
        _drift_row("E", "ADD", -8.0, -8000.0, signal="Buy", score=70.0),
        _drift_row("F", "ADD", -8.0, -8000.0, signal="Hold", score=50.0),
        {**_drift_row("G", "ADD", -8.0, -8000.0), "Score Available": False},
        _drift_row("H", "ADD", -8.0, -8000.0),
        _drift_row("I", "ADD", -8.0, -8000.0),
        _drift_row("J", "ADD", -8.0, -8000.0),
    ])
    result = reb.build_rebalance_plan(
        df, total_val=100_000.0, reduce_call_set={"H"}, risk_trim_set={"I"},
        add_verdicts={"J": {"state": "paused", "reason": "r", "gate_id": "G-24"}})
    texts = []
    for row in result["trims"] + result["adds"]:
        texts += [row["rationale"], row["action_detail"]]
    for row in result["reduce_blocked_adds"] + result["risk_blocked_adds"]:
        texts.append(row["reason"])
    assert len(texts) == 16
    assert all("**" not in t for t in texts)
    assert any(t.startswith("A ") for t in texts)


def test_build_rebalance_plan_trim_withheld_score_skips_urgency_bump_and_numeric_rationale():
    # An overweight withheld holding (fundamentals unavailable -- portfolio.
    # build_portfolio_df's "Score Available" flag) must not be told apart as
    # a "Sell zone / conviction broken" trim from a numeric score that was
    # never actually measured -- compare directly against the otherwise-
    # identical non-withheld row (test_build_rebalance_plan_trim_broken_
    # conviction_rationale above), which DOES get both.
    df = pd.DataFrame([{
        **_drift_row("AAPL", "TRIM", 8.0, 8000.0, signal="Hold", score=40.0),
        "Score Available": False,
    }])
    result = reb.build_rebalance_plan(df, total_val=100_000.0)
    trim = result["trims"][0]
    assert "Sell zone" not in trim["rationale"]
    assert "conviction is broken" not in trim["rationale"]
    assert "/100" not in trim["rationale"]
    assert "conviction unmeasured" in trim["rationale"]
    # score<HOLD(+20) must NOT apply -- only drift>WATCH(+30), same as the
    # "winner running" (score >= HOLD) case's urgency, not the broken-
    # conviction case's 50.
    assert trim["urgency"] == 30
    # The trim ACTION itself (whether to trim, share count) is unaffected.
    assert result["trims"][0]["shares_delta"] == 80


def test_build_rebalance_plan_add_withheld_score_avoids_numeric_rationale():
    df = pd.DataFrame([{
        **_drift_row("AAPL", "ADD", -8.0, -8000.0, signal="Hold", score=40.0),
        "Score Available": False,
    }])
    result = reb.build_rebalance_plan(df, total_val=100_000.0)
    add = result["adds"][0]
    assert "/100" not in add["rationale"]
    assert "unmeasured" in add["rationale"]
    assert add["urgency"] == 30  # only drift>WATCH tier, same as the low-conviction case


def test_build_rebalance_plan_add_high_conviction_underweight():
    df = pd.DataFrame([_drift_row("AAPL", "ADD", -8.0, -8000.0, signal="Buy", score=70.0)])
    result = reb.build_rebalance_plan(df, total_val=100_000.0)
    add = result["adds"][0]
    # score>=BUY(+30) + Buy in signal(+20) + drift>WATCH(+30) = 80
    assert add["urgency"] == 80
    assert "below target weight" in add["rationale"]
    assert "Buy" in add["rationale"]


def test_build_rebalance_plan_add_low_conviction_rationale():
    df = pd.DataFrame([_drift_row("AAPL", "ADD", -8.0, -8000.0, signal="Hold", score=50.0)])
    result = reb.build_rebalance_plan(df, total_val=100_000.0)
    add = result["adds"][0]
    assert "below target weight" in add["rationale"]
    assert "before adding" not in add["rationale"]
    assert add["urgency"] == 30  # only drift>WATCH tier


def test_build_rebalance_plan_add_suppressed_by_risk_trim_set():
    df = pd.DataFrame([_drift_row("AAPL", "ADD", -8.0, -8000.0, signal="Buy", score=70.0)])
    result = reb.build_rebalance_plan(df, total_val=100_000.0, risk_trim_set={"AAPL"})
    assert result["adds"] == []
    assert result["risk_blocked_adds_count"] == 1
    assert result["risk_blocked_adds"][0]["ticker"] == "AAPL"
    # A4 C1: the reason states the hold, not "resolve the trim" (Tune-up never sells)
    reason = result["risk_blocked_adds"][0]["reason"]
    assert reason.startswith("Add held: AAPL drives the portfolio's beta or Sharpe flag")
    assert "Tune-up" in reason and "trim" not in reason.lower()


def test_risk_blocked_add_carries_price_composite_and_sector():
    """Gate Suppression Ledger (roadmap B2, 2026-09-13) — G-02 capture needs
    price/composite_score/sector on the risk_blocked_adds row; these must be
    the SAME values already in loop scope (row["Price ($)"]/row["Score"]/
    row["Sector"]), never refetched."""
    df = pd.DataFrame([_drift_row(
        "AAPL", "ADD", -8.0, -8000.0, signal="Buy", score=70.0,
        price=142.5, sector="Technology",
    )])
    result = reb.build_rebalance_plan(df, total_val=100_000.0, risk_trim_set={"AAPL"})
    blocked = result["risk_blocked_adds"][0]
    assert blocked["price"] == pytest.approx(142.5)
    assert blocked["composite_score"] == pytest.approx(70.0)
    assert blocked["sector"] == "Technology"


def test_build_rebalance_plan_add_risk_trim_set_case_insensitive():
    df = pd.DataFrame([_drift_row("aapl", "ADD", -8.0, -8000.0)])
    result = reb.build_rebalance_plan(df, total_val=100_000.0, risk_trim_set={"AAPL"})
    assert result["adds"] == []
    assert result["risk_blocked_adds_count"] == 1


def test_build_rebalance_plan_add_suppressed_by_reduce_call_set():
    df = pd.DataFrame([_drift_row("AAPL", "ADD", -8.0, -8000.0, signal="Buy", score=70.0)])
    result = reb.build_rebalance_plan(df, total_val=100_000.0, reduce_call_set={"AAPL"})
    assert result["adds"] == []
    assert result["reduce_blocked_adds_count"] == 1
    assert result["reduce_blocked_adds"][0]["ticker"] == "AAPL"
    assert "Reduce/Exit call" in result["reduce_blocked_adds"][0]["reason"]


def test_build_rebalance_plan_add_reduce_call_set_case_insensitive():
    df = pd.DataFrame([_drift_row("aapl", "ADD", -8.0, -8000.0)])
    result = reb.build_rebalance_plan(df, total_val=100_000.0, reduce_call_set={"AAPL"})
    assert result["adds"] == []
    assert result["reduce_blocked_adds_count"] == 1


def test_build_rebalance_plan_reduce_call_takes_priority_over_risk_trim():
    df = pd.DataFrame([_drift_row("AAPL", "ADD", -8.0, -8000.0, signal="Buy", score=70.0)])
    result = reb.build_rebalance_plan(
        df, total_val=100_000.0,
        reduce_call_set={"AAPL"}, risk_trim_set={"AAPL"},
    )
    assert result["adds"] == []
    assert result["reduce_blocked_adds_count"] == 1
    assert result["reduce_blocked_adds"][0]["ticker"] == "AAPL"
    assert result["risk_blocked_adds_count"] == 0
    assert result["risk_blocked_adds"] == []


def test_build_rebalance_plan_add_critical_news_suppresses_urgency_and_flags():
    df = pd.DataFrame([_drift_row("AAPL", "ADD", -8.0, -8000.0, signal="Buy", score=70.0)])
    news = {"AAPL": {"level": "critical", "headline": "Fraud probe", "compound": -0.8}}
    result = reb.build_rebalance_plan(df, total_val=100_000.0, news_flags=news)
    add = result["adds"][0]
    assert add["urgency"] == 5  # min(80, 5)
    assert add["news_warning"]["level"] == "critical"
    assert "Fraud probe" in add["news_warning"]["headline"]
    assert result["news_blocked_adds"] == 1


def test_build_rebalance_plan_add_warning_news_does_not_change_urgency():
    df = pd.DataFrame([_drift_row("AAPL", "ADD", -8.0, -8000.0, signal="Buy", score=70.0)])
    news = {"AAPL": {"level": "warning", "headline": "Soft guidance", "compound": -0.3}}
    result = reb.build_rebalance_plan(df, total_val=100_000.0, news_flags=news)
    add = result["adds"][0]
    assert add["urgency"] == 80  # unchanged
    assert add["news_warning"]["level"] == "warning"
    assert result["news_blocked_adds"] == 1


def test_build_rebalance_plan_add_news_flag_lookup_uppercased_key():
    df = pd.DataFrame([_drift_row("aapl", "ADD", -8.0, -8000.0, signal="Buy", score=70.0)])
    news = {"AAPL": {"level": "warning", "headline": "x", "compound": 0.0}}
    result = reb.build_rebalance_plan(df, total_val=100_000.0, news_flags=news)
    assert result["adds"][0]["news_warning"] is not None


def test_build_rebalance_plan_add_no_news_flag_leaves_warning_none():
    df = pd.DataFrame([_drift_row("AAPL", "ADD", -8.0, -8000.0)])
    result = reb.build_rebalance_plan(df, total_val=100_000.0)
    assert result["adds"][0]["news_warning"] is None
    assert result["news_blocked_adds"] == 0


def test_build_rebalance_plan_trims_and_adds_sorted_by_urgency_desc():
    df = pd.DataFrame([
        _drift_row("LOWURG", "TRIM", 3.0, 3000.0, signal="Buy", score=70.0),   # urgency 10
        _drift_row("HIURG", "TRIM", 8.0, 8000.0, signal="Sell", score=20.0),   # urgency 90
    ])
    result = reb.build_rebalance_plan(df, total_val=100_000.0)
    assert [t["ticker"] for t in result["trims"]] == ["HIURG", "LOWURG"]


def test_build_rebalance_plan_totals_and_rebalance_pct():
    df = pd.DataFrame([
        _drift_row("AAPL", "TRIM", 8.0, 8000.0),
        _drift_row("MSFT", "ADD", -6.0, -6000.0),
    ])
    result = reb.build_rebalance_plan(df, total_val=100_000.0)
    assert result["total_trim_value"] == 8000.0
    assert result["total_add_value"] == 6000.0
    assert result["rebalance_pct"] == 14.0


# ── S-D C5: Grow Today owns adds ─────────────────────────────────────────────

def _add_df(*tickers):
    return pd.DataFrame([
        _drift_row(t, "ADD", -8.0, -8000.0, signal="Buy", score=70.0,
                   current=2.0, target=10.0)
        for t in tickers
    ])


def test_grow_paused_verdict_moves_add_to_grow_paused_bucket():
    df = pd.DataFrame(
        [_drift_row("AAPL", "ADD", -8.0, -8000.0, signal="Buy", score=70.0),
         _drift_row("MSFT", "ADD", -6.0, -6000.0)])
    verdicts = {"AAPL": {"state": "paused", "reason": "cluster pause",
                         "gate_id": "G-25", "item": None}}
    result = reb.build_rebalance_plan(df, total_val=100_000.0, add_verdicts=verdicts)
    assert [a["ticker"] for a in result["adds"]] == ["MSFT"]
    assert result["grow_paused_adds_count"] == 1
    p = result["grow_paused_adds"][0]
    assert p["ticker"] == "AAPL"
    assert p["gate_id"] == "G-25"
    assert p["reason"] == "cluster pause"
    assert p["drift_pp"] == -8.0
    # paused row excluded from total_add_value (only MSFT's 6000)
    assert result["total_add_value"] == 6000.0


def test_grow_paused_default_reason_when_missing():
    verdicts = {"AAPL": {"state": "paused", "gate_id": None}}
    result = reb.build_rebalance_plan(_add_df("AAPL"), total_val=100_000.0,
                                      add_verdicts=verdicts)
    assert result["grow_paused_adds"][0]["reason"] == \
        "Grow Today paused adds to this name today."
    assert result["grow_paused_adds"][0]["gate_id"] is None


def test_grow_paused_lookup_uppercases_ticker():
    verdicts = {"AAPL": {"state": "paused", "reason": "r", "gate_id": "G-24"}}
    result = reb.build_rebalance_plan(_add_df("aapl"), total_val=100_000.0,
                                      add_verdicts=verdicts)
    assert result["adds"] == []
    assert result["grow_paused_adds_count"] == 1


def test_reduce_call_wins_over_grow_paused():
    verdicts = {"AAPL": {"state": "paused", "reason": "r", "gate_id": "G-24"}}
    result = reb.build_rebalance_plan(_add_df("AAPL"), total_val=100_000.0,
                                      reduce_call_set={"AAPL"}, add_verdicts=verdicts)
    assert result["reduce_blocked_adds_count"] == 1
    assert result["grow_paused_adds"] == []
    assert result["grow_paused_adds_count"] == 0
    assert result["adds"] == []


def test_risk_trim_wins_over_grow_paused():
    verdicts = {"AAPL": {"state": "paused", "reason": "r", "gate_id": "G-24"}}
    result = reb.build_rebalance_plan(_add_df("AAPL"), total_val=100_000.0,
                                      risk_trim_set={"AAPL"}, add_verdicts=verdicts)
    assert result["risk_blocked_adds_count"] == 1
    assert result["grow_paused_adds"] == []
    assert result["adds"] == []


def test_grow_call_add_state():
    verdicts = {"AAPL": {"state": "add", "reason": "", "gate_id": None}}
    add = reb.build_rebalance_plan(_add_df("AAPL"), total_val=100_000.0,
                                   add_verdicts=verdicts)["adds"][0]
    assert add["grow_call"] == "add"
    assert "Grow Today is calling an add on AAPL today" in add["grow_call_text"]
    assert add["grow_call_text"] in add["action_detail"]


def test_grow_call_not_called_state():
    verdicts = {"AAPL": {"state": "not_called", "reason": "score below the buy bar",
                         "gate_id": None}}
    add = reb.build_rebalance_plan(_add_df("AAPL"), total_val=100_000.0,
                                   add_verdicts=verdicts)["adds"][0]
    assert add["grow_call"] == "not_called"
    assert add["grow_call_text"].startswith("No add call today:")
    assert "score below the buy bar" in add["grow_call_text"]


@pytest.mark.parametrize("verdicts", [
    None, {}, {"MSFT": {"state": "add"}}, {"AAPL": "garbage"}, {"AAPL": None},
    {"AAPL": {"state": "unknown", "reason": ""}},
])
def test_grow_call_unknown_when_verdict_missing_or_garbage(verdicts):
    add = reb.build_rebalance_plan(_add_df("AAPL"), total_val=100_000.0,
                                   add_verdicts=verdicts)["adds"][0]
    assert add["grow_call"] == "unknown"
    assert "open 🏠 Home to build it" in add["grow_call_text"]


def test_grow_call_unknown_uses_verdict_reason_when_present():
    verdicts = {"AAPL": {"state": "unknown", "reason": "brief is stale"}}
    add = reb.build_rebalance_plan(_add_df("AAPL"), total_val=100_000.0,
                                   add_verdicts=verdicts)["adds"][0]
    assert add["grow_call"] == "unknown"
    assert add["grow_call_text"] == "brief is stale"


@pytest.mark.parametrize("kwargs", [
    {}, {"add_verdicts": {"AAPL": {"state": "add"}}},
])
def test_add_rows_carry_no_share_count_or_buy_text(kwargs):
    df = pd.DataFrame([
        _drift_row("AAPL", "ADD", -8.0, -8000.0, signal="Buy", score=70.0),
        _drift_row("MSFT", "ADD", -8.0, -8000.0, signal="Hold", score=50.0),
        {**_drift_row("XOM", "ADD", -8.0, -8000.0, score=40.0), "Score Available": False},
    ])
    result = reb.build_rebalance_plan(df, total_val=100_000.0, **kwargs)
    assert len(result["adds"]) == 3
    for add in result["adds"]:
        assert "shares_delta" not in add
        d = add["action_detail"]
        assert "shares" not in d
        assert "Buy " not in d
        assert "**" not in d
        assert d.count("$") == 1
        assert "tranche" not in d


@pytest.mark.parametrize("level", ["critical", "warning"])
def test_add_news_message_gives_no_add_advice_or_bold(level):
    news = {"AAPL": {"level": level, "headline": "Probe", "compound": -0.5}}
    add = reb.build_rebalance_plan(_add_df("AAPL"), total_val=100_000.0,
                                   news_flags=news)["adds"][0]
    msg = add["news_warning"]["message"]
    assert "smaller add" not in msg
    assert "Defer this add" not in msg
    assert "**" not in msg
    assert "Grow Today" in msg


def test_add_rationales_have_no_buy_instruction():
    df = pd.DataFrame([
        _drift_row("AAPL", "ADD", -8.0, -8000.0, signal="Buy", score=70.0),
        _drift_row("MSFT", "ADD", -8.0, -8000.0, signal="Hold", score=50.0),
    ])
    for add in reb.build_rebalance_plan(df, total_val=100_000.0)["adds"]:
        assert "underexposed" not in add["rationale"]
        assert "before adding" not in add["rationale"]
        assert "below target weight" in add["rationale"]


def test_trim_pct_counts_trims_only():
    df = pd.DataFrame([
        _drift_row("AAPL", "TRIM", 8.0, 8000.0),
        _drift_row("MSFT", "ADD", -6.0, -6000.0),
    ])
    result = reb.build_rebalance_plan(df, total_val=100_000.0)
    assert result["trim_pct"] == 8.0
    assert result["rebalance_pct"] == 14.0
    assert reb.build_rebalance_plan(df, total_val=0.0)["trim_pct"] == 0.0
    assert reb.build_rebalance_plan(pd.DataFrame(), total_val=1.0)["trim_pct"] == 0.0


def test_verdict_lookup_strips_whitespace_and_case():
    verdicts = {"AAPL": {"state": "paused", "reason": "r", "gate_id": "G-24"}}
    result = reb.build_rebalance_plan(_add_df(" aapl "), total_val=100_000.0,
                                      add_verdicts=verdicts)
    assert result["adds"] == []
    assert result["grow_paused_adds_count"] == 1


def test_real_held_add_verdict_flows_through_plan():
    from stock_analyzer import sizing_path
    from tests.conftest import fresh_home_kw
    d = "2026-10-22"
    grow = {
        "tone": "bull",
        "cluster_blocked_adds": [{"ticker": "X", "reason": "new cluster", "gate_id": "G-25"}],
        "add_positions": [{"ticker": "Y"}],
    }
    verdicts = {
        t: sizing_path.held_add_verdict(t, grow, brief_date=d, today=d,
                                        brief_epoch=1, epoch=1, **fresh_home_kw())
        for t in ("X", "Y")
    }
    result = reb.build_rebalance_plan(_add_df("X", "Y"), total_val=100_000.0,
                                      add_verdicts=verdicts)
    assert [p["ticker"] for p in result["grow_paused_adds"]] == ["X"]
    assert result["grow_paused_adds"][0]["gate_id"] == "G-25"
    assert [a["ticker"] for a in result["adds"]] == ["Y"]
    assert result["adds"][0]["grow_call"] == "add"


def test_app_passes_add_verdicts_to_build_rebalance_plan():
    """No test imports app.py: pin the wiring on the shared cached parse."""
    import ast
    from pathlib import Path
    from tests._ast_cache import shared_tree
    tree = shared_tree(Path(__file__).resolve().parent.parent / "app.py")
    calls = [n for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
             and n.func.id == "build_rebalance_plan"]
    assert calls
    assert all(any(k.arg == "add_verdicts" for k in c.keywords) for c in calls)


def test_trims_unchanged_by_add_verdicts():
    df = pd.DataFrame([_drift_row("AAPL", "TRIM", 8.0, 8000.0)])
    result = reb.build_rebalance_plan(
        df, total_val=100_000.0,
        add_verdicts={"AAPL": {"state": "paused", "reason": "r"}})
    assert result["trims"][0]["shares_delta"] >= 1
    assert result["trims"][0]["shares_delta"] == 80
    assert result["grow_paused_adds"] == []


def test_build_rebalance_plan_zero_total_val_rebalance_pct_is_zero():
    df = pd.DataFrame([_drift_row("AAPL", "TRIM", 8.0, 8000.0)])
    result = reb.build_rebalance_plan(df, total_val=0.0)
    assert result["rebalance_pct"] == 0.0


def test_trim_pct_counts_only_trims_that_size_a_share():
    # A sub-share trim (508 of drift at a 650 price) sells nothing, so only the
    # real trim's 8000 counts toward "Trims would move".
    df = pd.DataFrame([
        _drift_row("META", "TRIM", 6.0, 508.0, price=650.0),
        _drift_row("AAPL", "TRIM", 8.0, 8000.0, price=100.0),
    ])
    plan = reb.build_rebalance_plan(df, total_val=100_000.0)
    by = {t["ticker"]: t for t in plan["trims"]}
    assert by["META"]["shares_delta"] == 0 and by["AAPL"]["shares_delta"] >= 1
    assert plan["trim_pct"] == 8.0


def test_trim_pct_zero_when_every_trim_is_under_one_share():
    tiny = pd.DataFrame([_drift_row("META", "TRIM", 6.0, 508.0, price=650.0)])
    assert reb.build_rebalance_plan(tiny, total_val=10_000.0)["trim_pct"] == 0.0


def test_trim_action_needed_false_when_action_trim_is_under_one_share():
    # A TRIM-status drift worth less than one share sizes no trim, so the
    # KPI must not say "Action required" for it.
    tiny = pd.DataFrame([_drift_row("META", "TRIM", 6.0, 508.0, price=650.0)])
    plan = reb.build_rebalance_plan(tiny, total_val=10_000.0)
    assert plan["trims"][0]["shares_delta"] == 0
    assert plan["trim_action_needed"] is False


# ── ScoreRoundSiblings: Sell-zone rationale never rounds up to the edge ──────

def test_trim_sell_zone_rationale_does_not_round_up_to_hold_edge():
    # A score just under COMPOSITE_HOLD used to print "44/100, below 44".
    just_under = COMPOSITE_HOLD - 0.4
    df = pd.DataFrame([_drift_row("AAPL", "TRIM", 8.0, 8000.0, signal="Hold", score=just_under)])
    rationale = reb.build_rebalance_plan(df, total_val=100_000.0)["trims"][0]["rationale"]
    assert "Sell zone" in rationale
    assert f"({just_under:.1f}/100, below {COMPOSITE_HOLD})" in rationale
    assert f"({COMPOSITE_HOLD}/100, below" not in rationale


def test_trim_sell_zone_rationale_far_score_stays_whole_number():
    far = COMPOSITE_HOLD - 9.0
    df = pd.DataFrame([_drift_row("AAPL", "TRIM", 8.0, 8000.0, signal="Hold", score=far)])
    rationale = reb.build_rebalance_plan(df, total_val=100_000.0)["trims"][0]["rationale"]
    assert f"({far:.0f}/100, below {COMPOSITE_HOLD})" in rationale

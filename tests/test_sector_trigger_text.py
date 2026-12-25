"""SecTrig: the Diversification Advisor's sector card appears above SECTOR_REDUCE_TRIGGER.
RiskAdvisorElevatedVsRoom (owner 2026-12-25): it sizes no trim and states the sector cap's
decision (trim / at the cap, buys held / under the cap), from the Risk Advisor's own band."""
import ast
import re
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import concentration_band as cb
from stock_analyzer import sector_trigger_text as stt
from stock_analyzer.constants import (
    POSITION_AT_RISK_GAP_PCT, SECTOR_CEILING, SECTOR_ELEVATED, SECTOR_REDUCE_TRIGGER,
    SECTOR_TRIM_TRIGGER, UNCLASSIFIED_SECTOR,
)
from stock_analyzer.portfolio import diversification_recommendations
from tests._ast_cache import shared_tree


def _recs(sector_wt, gap=2.0, weak_weight=8.0, value=100_000.0, weak_score=57.0):
    other = 100.0 - sector_wt
    df = pd.DataFrame({
        "Ticker": ["ISRG", "ABBV", "AAPL"],
        "Sector": ["Healthcare", "Healthcare", "Technology"],
        "Score": [weak_score, 70.0, 80.0],
        "Score Available": [True, True, True],
        "Signal": ["🟡 Hold", "🟢 Buy", "🟢 Buy"],
        "P&L (%)": [1.0, 2.0, 3.0],
        "Weight (%)": [weak_weight, sector_wt - weak_weight, other],
        "Gap to Stop (%)": [gap, 9.0, 9.0],
        "Market Value": [weak_weight * 1000, (sector_wt - weak_weight) * 1000, other * 1000],
    })
    out = diversification_recommendations(
        df, pd.DataFrame(), {"risk_pairs": []},
        sector_candidates={}, discovery_universe={}, portfolio_value=value,
        corr_coverage=None,
    )
    return [r for r in out if r["type"] == "REDUCE" and r["sector"] == "Healthcare"]


def test_reduce_sizes_back_under_trigger_not_to_single_name_ceiling():
    (r,) = _recs(23.5)
    assert r["target_pct"] == SECTOR_REDUCE_TRIGGER
    frac = (23.5 - SECTOR_REDUCE_TRIGGER) / (1 - SECTOR_REDUCE_TRIGGER / 100)
    assert r["reduce_pct"] == round(frac, 1) == 4.4
    assert r["reduce_dollars"] == 4375  # unrounded fraction, not 4.4%


def test_trim_lands_the_sector_at_the_trigger_not_above_it():
    # Selling shrinks the book too: (S - t) / (1 - t) must equal T.
    S, T = 23.5, SECTOR_REDUCE_TRIGGER
    t = (S - T) / (1 - T / 100)
    assert abs((S - t) / (1 - t / 100) - T) < 1e-9
    # the old S - T sizing left the sector above the trigger
    assert (S - (S - T)) / (1 - (S - T) / 100) > T


def test_weakest_score_is_not_pre_rounded_across_a_band_edge():
    (r,) = _recs(23.5, weak_score=64.6)
    assert r["weakest_tickers"][0]["score"] == 64.6


def test_boundary_unchanged_fires_just_above_not_at_trigger():
    assert _recs(SECTOR_REDUCE_TRIGGER) == []
    assert len(_recs(SECTOR_REDUCE_TRIGGER + 0.1)) == 1


def test_reduce_rec_carries_the_raw_share_and_no_awareness_clause():
    (r,) = _recs(23.5)
    # Market Value 23,500 of 100,000 -> raw 23.5, printed floored
    assert r["current_pct_raw"] == pytest.approx(23.5)
    assert "Awareness only" not in r["reason"]
    assert stt.title(r) == "Healthcare 23.5% of your holdings"


def test_reduce_rec_raw_is_none_for_the_unclassified_bucket_and_unreadable_frames():
    df = pd.DataFrame({
        "Ticker": ["A", "B"], "Sector": ["Other", "Technology"],
        "Score": [50.0, 80.0], "Signal": ["Hold"] * 2, "P&L (%)": [0.0] * 2,
        "Weight (%)": [60.0, 40.0], "Market Value": [60.0, 40.0],
    })
    out = diversification_recommendations(
        df, pd.DataFrame(), {"risk_pairs": []}, sector_candidates={},
        discovery_universe={}, corr_coverage=None)
    by = {x["sector"]: x for x in out if x["type"] == "REDUCE"}
    assert by["Other"]["current_pct_raw"] is None
    assert by["Technology"]["current_pct_raw"] == pytest.approx(40.0)


def test_near_stop_flag_only_above_zero_and_up_to_the_threshold_inclusive():
    # R7 C1: the band is inclusive at POSITION_AT_RISK_GAP_PCT (stop_proximity.in_at_risk_band)
    for gap, expect in [(1.1, True), (0.01, True), (POSITION_AT_RISK_GAP_PCT - 0.01, True),
                        (POSITION_AT_RISK_GAP_PCT, True),
                        (0.0, False), (-1.0, False), (POSITION_AT_RISK_GAP_PCT + 0.01, False),
                        (9.0, False), (None, False), (float("nan"), False)]:
        (r,) = _recs(23.5, gap=gap)
        assert r["weakest_tickers"][0]["near_stop"] is expect, gap


def test_missing_gap_column_does_not_crash():
    df = pd.DataFrame({
        "Ticker": ["A"], "Sector": ["Healthcare"], "Score": [50.0],
        "Signal": ["🟡 Hold"], "P&L (%)": [0.0], "Weight (%)": [23.5],
        "Market Value": [1.0],
    })
    out = diversification_recommendations(
        df, pd.DataFrame(), {"risk_pairs": []}, sector_candidates={},
        discovery_universe={}, corr_coverage=None)
    (r,) = [x for x in out if x["type"] == "REDUCE"]
    assert r["weakest_tickers"][0]["gap_to_stop"] is None


def test_risk_advisor_rec_names_its_sector():
    import inspect
    from stock_analyzer import concentration_recs   # the sector rec moved here (sell-check 3C C1)
    src = inspect.getsource(concentration_recs)
    assert '"sector":   top_sec' in src


# ───────────── card_state: the band comes from the Risk Advisor's own rec ─────────────
_APP_PATH = Path(__file__).resolve().parent.parent / "app.py"


def _rec(priority, sector="Healthcare", band=None):
    r = {"type": "sector_concentration", "priority": priority, "sector": sector}
    if band is not None:
        r["sector_band"] = band
    return r


def _card(pct_raw, sector="Financials", pct=None):
    return {"sector": sector, "current_pct": pct if pct is not None else pct_raw,
            "current_pct_raw": pct_raw, "n_holdings": 2,
            "reduce_dollars": 1500.0, "weakest_tickers": []}


C, T, E = SECTOR_CEILING, SECTOR_TRIM_TRIGGER, SECTOR_ELEVATED
_NO_SIZE = {"show_size": False}


def test_own_sector_rec_bands():
    card = _card(36.0, "Healthcare")
    st = stt.card_state(card, [_rec("HIGH", band=cb.TRIM)])
    assert st == {"band": "trim", "show_size": False, "pointer": "See 🏠 Today's Brief"}
    st = stt.card_state(card, [_rec("MEDIUM", band=cb.AT_CAP)])
    assert st == {"band": "at_cap", "show_size": False, "pointer": None}
    st = stt.card_state(card, [_rec("OK", band=cb.UNDER)])
    assert st == {"band": "under_cap", "show_size": False, "pointer": None}


def test_high_rec_is_trim_whatever_its_band_field_says():
    # a legacy / partial HIGH rec still defers to Today's Brief
    st = stt.card_state(_card(23.5, "Healthcare"), [_rec("HIGH")])
    assert st["band"] == "trim"


def test_mismatched_or_missing_band_fields_read_unchecked():
    card = _card(30.0, "Healthcare")
    for r in (_rec("MEDIUM"), _rec("OK"), _rec("OK", band=cb.AT_CAP),
              _rec("MEDIUM", band=cb.UNDER), _rec("LOW", band=cb.UNDER),
              _rec("OK", band="garbage")):
        st = stt.card_state(card, [r])
        assert st == {"band": "unchecked", "show_size": False, "pointer": None}, r


def test_unchecked_when_risk_recs_offline_or_a_rec_names_no_sector():
    card = _card(23.5, "Healthcare")
    for recs in (None, [{"type": "sector_concentration", "priority": "HIGH"}]):
        assert stt.card_state(card, recs) == {"band": "unchecked", "show_size": False,
                                              "pointer": None}
    # an unnamed rec after a different-sector rec still reads unchecked
    unnamed = [{"type": "sector_concentration", "priority": "HIGH"}]
    assert stt.card_state(card, [_rec("OK", "Technology", cb.UNDER)] + unnamed)["band"] == "unchecked"


def test_no_sector_rec_at_all_reads_unchecked():
    card = _card(22.0, "Healthcare")
    assert stt.card_state(card, [])["band"] == "unchecked"
    assert stt.card_state(card, [{"type": "beta", "priority": "HIGH"}])["band"] == "unchecked"


def test_other_bucket_reads_other_before_anything_else():
    for recs in (None, [], [_rec("HIGH", "Technology", cb.TRIM)]):
        for pct in (None, 5.0, C, T + 5):
            st = stt.card_state(_card(pct, UNCLASSIFIED_SECTOR), recs)
            assert st == {"band": "other", "show_size": False, "pointer": None}, (recs, pct)


@pytest.mark.parametrize("rec_pri,rec_band", [("HIGH", cb.TRIM), ("MEDIUM", cb.AT_CAP),
                                              ("OK", cb.UNDER)])
def test_second_sector_bands_from_its_own_raw_share(rec_pri, rec_band):
    recs = [_rec(rec_pri, "Technology", rec_band)]
    for raw in (0.0, E, C - 0.01, 34.9999):
        assert stt.card_state(_card(raw), recs) == {
            "band": "under_cap", "show_size": False, "pointer": None}, raw
    for raw in (C, C + 0.5, T - 0.01, T, T + 5):
        assert stt.card_state(_card(raw), recs) == {
            "band": "second_at_cap", "show_size": False, "pointer": None}, raw


def test_second_sector_bands_from_the_raw_share_not_the_rounded_one():
    recs = [_rec("HIGH", "Technology", cb.TRIM)]
    # rounded 35.0 but raw 34.96: under the cap
    assert stt.card_state(_card(34.96, pct=35.0), recs)["band"] == "under_cap"
    # rounded 34.9 but raw 35.0: at the cap
    assert stt.card_state(_card(35.0, pct=34.9), recs)["band"] == "second_at_cap"


def test_second_sector_unreadable_raw_share_reads_unchecked_not_under_cap():
    recs = [_rec("HIGH", "Technology", cb.TRIM)]
    for bad in (None, float("nan"), float("inf"), "n/a"):
        st = stt.card_state(_card(bad), recs)
        assert st == {"band": "unchecked", "show_size": False, "pointer": None}, bad
    # a legacy card with no raw field at all
    legacy = {"sector": "Financials", "current_pct": 30.0}
    assert stt.card_state(legacy, recs)["band"] == "unchecked"


def test_own_sector_rec_wins_over_a_different_sector_listed_first():
    st = stt.card_state(_card(40.0, "Technology"),
                        [_rec("HIGH", "Financials", cb.TRIM), _rec("HIGH", "Technology", cb.TRIM)])
    assert st["band"] == "trim"


def test_show_size_is_false_in_every_band_and_pointer_only_for_trim():
    card = _card(40.0, "Healthcare")
    states = [
        stt.card_state(card, [_rec("HIGH", band=cb.TRIM)]),
        stt.card_state(card, [_rec("MEDIUM", band=cb.AT_CAP)]),
        stt.card_state(card, [_rec("OK", band=cb.UNDER)]),
        stt.card_state(_card(36.0), [_rec("HIGH", "Technology", cb.TRIM)]),
        stt.card_state(_card(10.0), [_rec("HIGH", "Technology", cb.TRIM)]),
        stt.card_state(_card(10.0, UNCLASSIFIED_SECTOR), None),
        stt.card_state(card, None),
    ]
    assert {s["band"] for s in states} == {"trim", "at_cap", "under_cap", "second_at_cap",
                                           "other", "unchecked"}
    for s in states:
        assert s["show_size"] is False
        assert (s["pointer"] == "See 🏠 Today's Brief") == (s["band"] == "trim")
        assert s["pointer"] is None or s["band"] == "trim"


def test_title_prints_the_floored_raw_share_and_falls_back_to_the_one_dp_pct():
    assert stt.title(_card(34.96, "Tech", pct=35.0)) == "Tech 34.9% of your holdings"
    assert stt.title(_card(37.96, "Tech")) == "Tech 37.9% of your holdings"
    assert stt.title(_card(35.0, "Tech")) == "Tech 35.0% of your holdings"
    assert stt.title(_card(None, "Tech", pct=23.46)) == "Tech 23.5% of your holdings"
    assert stt.title(_card(float("nan"), "Tech", pct=23.46)) == "Tech 23.5% of your holdings"


def test_bodies_exact_text():
    card = _card(36.0, "Healthcare")
    st = lambda band: {"band": band, "show_size": False, "pointer": None}   # noqa: E731
    assert stt.body(card, st("trim")) == (
        "Today's Brief has an Act Today item for this sector, which takes precedence over "
        "this card.")
    assert stt.body(card, st("at_cap")) == (
        f"No trim: this sector is at or above your {C:.0f}% sector cap, so new buys in it are "
        f"held. 🏠 Act Today trims your largest sector back to {E:.0f}% of what stays invested "
        f"only at {T:.0f}%.")
    assert stt.body(card, st("second_at_cap")) == (
        f"No trim: this sector is at or above your {C:.0f}% sector cap, so new buys in it are "
        "held. 🏠 Act Today sizes a sector trim only for your largest sector.")
    assert stt.body(card, st("under_cap")) == (
        f"No trim: this sector is under your {C:.0f}% sector cap. Any size 🏠 Grow Today, 📋 Watchlist, 📈 Analysis, 🏠 Research or a "
        f"buy email gives a stock keeps its sector at or under {C:.0f}% at the price it was "
        "sized at.")
    assert stt.body(card, st("other")) == (
        f"No trim: {UNCLASSIFIED_SECTOR} holds the names the app couldn't place in a sector, so "
        f"it is outside the {C:.0f}% sector cap. Set their sectors in the app to bring them "
        "under it.")
    assert stt.body(card, st("unchecked")) == (
        "No sector decision on this card: the app's sector check couldn't be read this "
        "session.")


def test_no_body_has_a_dollar_bold_marker_or_the_retired_clauses():
    card = _card(40.0)
    for band in ("trim", "at_cap", "second_at_cap", "under_cap", "other", "unchecked"):
        b = stt.body(card, {"band": band, "show_size": False, "pointer": None})
        assert "$" not in b and "**" not in b, band
        for gone in ("If you trim", "Awareness", "awareness", "move together",
                     "early heads-up", "warning level", "warn level", "no action required"):
            assert gone not in b, (band, gone)


def test_constants_used_by_the_bodies_are_the_ordered_triple():
    assert SECTOR_ELEVATED < SECTOR_CEILING < SECTOR_TRIM_TRIGGER


def test_signals_render_site_calls_both_ends():
    # No test imports app.py: pin that the Signals sector card still decides the band
    # with card_state and words it with body (both ends, on the same module alias).
    calls = {"card_state": 0, "body": 0}
    for node in ast.walk(shared_tree(_APP_PATH)):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "_sector_trigger_text"
                and node.func.attr in calls):
            calls[node.func.attr] += 1
    assert calls["card_state"] >= 1 and calls["body"] >= 1, calls

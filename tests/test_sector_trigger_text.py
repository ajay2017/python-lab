"""SecTrig: the Diversification Advisor's sector REDUCE card is an early
awareness signal at SECTOR_REDUCE_TRIGGER, sized back UNDER it."""
import ast
import re
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import sector_trigger_text as stt
from stock_analyzer.constants import (
    POSITION_AT_RISK_GAP_PCT, SECTOR_CEILING, SECTOR_ELEVATED, SECTOR_REDUCE_TRIGGER,
    UNCLASSIFIED_SECTOR,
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
    assert "64.6" in stt.body(r, EARLY) and "Hold 65" not in stt.body(r, EARLY)


def test_boundary_unchanged_fires_just_above_not_at_trigger():
    assert _recs(SECTOR_REDUCE_TRIGGER) == []
    assert len(_recs(SECTOR_REDUCE_TRIGGER + 0.1)) == 1


EARLY = {"band": "early", "show_size": True, "pointer": None}


def _body(gap, weak_weight=8.0):
    (r,) = _recs(23.5, gap=gap, weak_weight=weak_weight)
    return r, stt.body(r, EARLY)


def test_near_stop_clause_only_above_zero_and_up_to_the_threshold_inclusive():
    # R7 C1: the band is inclusive at POSITION_AT_RISK_GAP_PCT (stop_proximity.in_at_risk_band)
    for gap, expect in [(1.1, True), (0.01, True), (POSITION_AT_RISK_GAP_PCT - 0.01, True),
                        (POSITION_AT_RISK_GAP_PCT, True),
                        (0.0, False), (-1.0, False), (POSITION_AT_RISK_GAP_PCT + 0.01, False),
                        (9.0, False), (None, False), (float("nan"), False)]:
        r, b = _body(gap)
        assert r["weakest_tickers"][0]["near_stop"] is expect, gap
        assert ("stop exit" in b) is expect, gap


def test_stop_exit_resolves_only_when_weight_covers_excess():
    _, big = _body(1.1, weak_weight=8.0)
    assert "would roughly resolve this" in big and "1.1% away" in big
    _, small = _body(1.1, weak_weight=2.0)
    assert "would also cut this" in small and "resolve" not in small


def test_text_makes_no_sector_cap_claim_and_no_dollar_pair():
    (r,) = _recs(23.5)
    texts = [stt.title(r), stt.body(r, EARLY), r["reason"], stt.size_label()]
    for t in texts:
        assert "sector cap" not in t.lower()
        assert "reduce by" not in t.lower()
        assert "→" not in t
        assert "**" not in t
    assert "20% diversification trigger" in stt.title(r)
    b = stt.body(r, EARLY)
    assert f"From {SECTOR_ELEVATED:.0f}%, 🔗 Risk Analysis lists the largest sector as elevated" in b
    assert "Grow Today warns" not in b
    assert (f"; at {SECTOR_CEILING:.0f}% Today's Brief makes the largest sector an Act Today trim "
            "and new buys in a sector that size are blocked, and Grow Today sizes each buy into a "
            f"sector to keep it at or under {SECTOR_CEILING:.0f}% after the trade. ") in b
    assert "Today's Brief flags a sector" not in b
    assert "Names in one sector often move together on the same news." in b
    # every "$" in markdown prose is escaped; the metric value is plain
    assert not re.search(r"(?<!\\)\$", stt.body(r, EARLY))
    assert stt.size_value(r) == "≈$4,375"
    assert "ISRG is the weakest name" in stt.body(r, EARLY)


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


def _risk(priority, sector="Healthcare"):
    return {"type": "sector_concentration", "priority": priority, "sector": sector}


def test_band_early_when_no_matching_risk_rec():
    (r,) = _recs(23.5)
    for recs in ([], [{"type": "beta", "priority": "HIGH"}], [_risk("HIGH", "Technology")]):
        st = stt.card_state(r, recs)
        assert st == {"band": "early", "show_size": True, "pointer": None}


def test_band_elevated_medium_rec_no_size():
    (r,) = _recs(23.5)
    st = stt.card_state(r, [_risk("MEDIUM")])
    assert st["band"] == "elevated" and st["show_size"] is False
    b = stt.body(r, st)
    assert "Risk Analysis lists this sector as elevated" in b and "$" not in b
    assert "awareness only" not in b.lower()


def test_band_hard_cap_high_rec_no_size_no_awareness_claim():
    (r,) = _recs(23.5)
    st = stt.card_state(r, [_risk("HIGH")])
    assert st["band"] == "hard_cap" and st["show_size"] is False
    b = stt.body(r, st)
    assert "Act Today item" in b and "takes precedence" in b and "$" not in b
    assert "awareness only" not in b.lower() and "no action required" not in b.lower()


def test_high_rec_defers_while_card_pct_under_ceiling():
    # a HIGH rec while the card's pct is under the ceiling (only reachable if
    # gate_denom ever moves off equity)
    (r,) = _recs(23.5)
    assert r["current_pct"] < SECTOR_CEILING
    assert stt.card_state(r, [_risk("HIGH")])["band"] == "hard_cap"


def test_band_hard_cap_at_and_above_ceiling():
    (r,) = _recs(SECTOR_CEILING + 1)
    assert stt.card_state(r, [_risk("HIGH")])["show_size"] is False


def test_band_unchecked_when_risk_recs_offline_or_rec_unnamed():
    (r,) = _recs(23.5)
    for recs in (None, [{"type": "sector_concentration", "priority": "HIGH"}]):
        st = stt.card_state(r, recs)
        assert st["band"] == "unchecked" and st["show_size"] is False
    b = stt.body(r, stt.card_state(r, None))
    assert "couldn't be read this session" in b and "can't say how urgent" in b
    assert "awareness only" not in b.lower() and "$" not in b


def test_empty_checked_risk_recs_is_early_not_unchecked():
    (r,) = _recs(23.5)
    assert stt.card_state(r, [])["band"] == "early"


def test_one_name_sector_makes_no_plural_claim():
    df = pd.DataFrame({
        "Ticker": ["A", "B"], "Sector": ["Healthcare", "Technology"],
        "Score": [50.0, 80.0], "Signal": ["🟡 Hold"] * 2, "P&L (%)": [0.0] * 2,
        "Weight (%)": [23.5, 76.5], "Market Value": [1.0, 1.0],
    })
    out = diversification_recommendations(
        df, pd.DataFrame(), {"risk_pairs": []}, sector_candidates={},
        discovery_universe={}, corr_coverage=None)
    (r,) = [x for x in out if x["type"] == "REDUCE" and x["sector"] == "Healthcare"]
    assert r["n_holdings"] == 1
    assert "move together" not in stt.body(r, EARLY)


def test_risk_advisor_rec_names_its_sector():
    import inspect
    from stock_analyzer import concentration_recs   # the sector rec moved here (sell-check 3C C1)
    src = inspect.getsource(concentration_recs)
    assert '"sector":   top_sec' in src


# ───────────── R4 C5: a SECOND sector is banded from its own weight ─────────────
# concentration_recs emits a sector_concentration rec for the TOP sector only, so a
# second sector at 28% / 40% used to read "early heads-up, no action required".
_APP_PATH = Path(__file__).resolve().parent.parent / "app.py"


def _card(pct, sector="Financials"):
    return {"sector": sector, "current_pct": pct, "n_holdings": 2,
            "reduce_dollars": 1500.0, "weakest_tickers": []}


@pytest.mark.parametrize("priority", ["HIGH", "MEDIUM"])
def test_second_sector_bands_from_its_own_weight(priority):
    recs = [_risk(priority, "Technology")]
    st = stt.card_state(_card(SECTOR_ELEVATED - 0.1), recs)
    assert st == {"band": "early", "show_size": True, "pointer": None}
    for pct in (SECTOR_ELEVATED, SECTOR_CEILING - 0.1):
        st = stt.card_state(_card(pct), recs)
        assert st == {"band": "elevated_unplanned", "show_size": True, "pointer": None}, pct
    st = stt.card_state(_card(SECTOR_CEILING), recs)
    assert st == {"band": "over_cap_unplanned", "show_size": False, "pointer": None}
    st = stt.card_state(_card(SECTOR_CEILING + 5), recs)
    assert st["band"] == "over_cap_unplanned" and st["show_size"] is False


def test_no_sector_rec_at_all_keeps_early_whatever_the_weight():
    assert stt.card_state(_card(22.0), [])["band"] == "early"
    assert stt.card_state(_card(22.0), [{"type": "beta", "priority": "HIGH"}])["band"] == "early"
    # no rec names ANY sector, so there is no "other sector" to band against
    assert stt.card_state(_card(40.0), [])["band"] == "early"


def test_second_sector_unreadable_pct_reads_unchecked_not_early():
    # A failed read of the card's own weight must never read as an awareness-only all-clear.
    recs = [_risk("HIGH", "Technology")]
    for bad in (None, float("nan"), float("inf"), "n/a"):
        st = stt.card_state(_card(bad), recs)
        assert st == {"band": "unchecked", "show_size": False, "pointer": None}, bad
    # with no sector rec at all the old behaviour stands
    assert stt.card_state(_card(None), [])["band"] == "early"


def test_other_bucket_is_never_banded_from_its_weight():
    # "Other" is deliberately outside every real-sector cap check, so it never reads
    # "over the cap" or "its own estimate": it stays on the early path.
    recs = [_risk("HIGH", "Technology")]
    for pct in (SECTOR_ELEVATED - 0.1, SECTOR_ELEVATED + 3, SECTOR_CEILING, SECTOR_CEILING + 5):
        st = stt.card_state(_card(pct, UNCLASSIFIED_SECTOR), recs)
        assert st == {"band": "early", "show_size": True, "pointer": None}, pct
    assert stt.card_state(_card(None, UNCLASSIFIED_SECTOR), recs)["band"] == "early"


def test_unchecked_cases_unchanged_by_the_second_sector_rule():
    assert stt.card_state(_card(40.0), None)["band"] == "unchecked"
    unnamed = [{"type": "sector_concentration", "priority": "HIGH"}]
    assert stt.card_state(_card(40.0), unnamed)["band"] == "unchecked"
    # an unnamed rec after a different-sector rec still reads unchecked
    assert stt.card_state(_card(40.0), [_risk("HIGH", "Technology")] + unnamed)["band"] == "unchecked"


def test_own_sector_rec_wins_over_weight_banding():
    st = stt.card_state(_card(40.0, "Technology"), [_risk("HIGH", "Technology")])
    assert st["band"] == "hard_cap" and st["pointer"] == "See 🏠 Today's Brief"
    st = stt.card_state(_card(26.0, "Technology"), [_risk("MEDIUM", "Technology")])
    assert st["band"] == "elevated" and st["pointer"] == "See 🔗 Risk Analysis"
    # own sector later in the list than a different one: still its own rec
    st = stt.card_state(_card(40.0, "Technology"),
                        [_risk("HIGH", "Financials"), _risk("HIGH", "Technology")])
    assert st["band"] == "hard_cap"


def test_new_band_bodies_exact_text():
    over = stt.body(_card(40.0), stt.card_state(_card(40.0), [_risk("HIGH", "Technology")]))
    assert over == (f"This sector is over the {SECTOR_CEILING:.0f}% cap. Today's Brief sizes a "
                    "trim only for your largest sector, so this card gives no size.")
    elev = stt.body(_card(28.0), stt.card_state(_card(28.0), [_risk("HIGH", "Technology")]))
    assert elev == (f"This sector is above the {SECTOR_ELEVATED:.0f}% warning level. "
                    f"🔗 Risk Analysis (and, from {SECTOR_CEILING:.0f}%, Today's Brief) plans a "
                    "trim only for your largest sector, so the trim size on this card is its "
                    "own estimate, not an Act Today call.")
    for t in (over, elev):
        assert "**" not in t and "$-" not in t
        assert not re.search(r"(?<!\\)\$", t)
        assert "awareness only" not in t.lower() and "early heads-up" not in t


def test_early_body_does_not_claim_your_largest_sector():
    early = {"band": "early", "show_size": True, "pointer": None}
    b = stt.body(_card(22.0), early)
    assert "your largest sector" not in b
    assert "early heads-up" in b and "Awareness only, no action required" in b
    assert f"From {SECTOR_ELEVATED:.0f}%" in b and f"at {SECTOR_CEILING:.0f}%" in b
    # still true for the single-sector / largest-sector case: it names the largest sector
    assert "the largest sector" in b


def test_no_body_has_a_negative_dollar_or_bold_marker():
    rec = _card(40.0)
    for st in (
        {"band": "early", "show_size": True, "pointer": None},
        {"band": "elevated", "show_size": False, "pointer": None},
        {"band": "hard_cap", "show_size": False, "pointer": None},
        {"band": "unchecked", "show_size": False, "pointer": None},
        {"band": "elevated_unplanned", "show_size": True, "pointer": None},
        {"band": "over_cap_unplanned", "show_size": False, "pointer": None},
    ):
        b = stt.body(rec, st)
        assert "$-" not in b and "**" not in b, st["band"]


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

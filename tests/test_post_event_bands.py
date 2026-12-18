"""PostEventAuto C1 (docs/plans/post-event-auto.md): no verdict without a forecast.

FRED publishes the result, never the forecast, so the post-event verdict needs a
consensus the owner types. These tests pin:
  - estimate=None -> None for every event (the old NFP implied_base 165 baseline
    auto-called every jobs report "Missed" at ~+60K);
  - the band edges are read from constants.py (never hardcoded here);
  - FOMC is never classified (FRED's FEDFUNDS is a monthly average that never
    contains the decision);
  - the regime notes are filed under the _SCENARIOS keys (for CPI bull = cool,
    for FOMC bull = dovish), the opposite of how they were filed before.
"""
import pytest

from stock_analyzer import constants as C
from stock_analyzer.macro_calendar import _REGIME_NOTES
from stock_analyzer.macro_playbook import (
    _SCENARIO_THRESHOLDS,
    classify_scenario,
)

# event -> (band constant name, reference used for the edge tests, higher_is_bull)
_EVENTS = {
    "Non-Farm Payrolls":    ("MACRO_POST_NFP_BAND_K",     165.0, True),
    "CPI Inflation":        ("MACRO_POST_CPI_BAND_PP",    3.0,   False),
    "GDP Advance Estimate": ("MACRO_POST_GDP_BAND_PP",    2.0,   True),
}


# ── (a) no forecast -> no verdict, for every event ────────────────────────────

_ACTUALS = [
    -50, 0, 0.0, 0.3, 1.0, 2.0, 3.0, 3.91, 64, 165, 250, 1000,
    "NFP Chg: +64K", "NFP Chg: +250K", "NFP Chg: -12K",
    "CPI YoY: +3.91%", "CPI YoY: +2.45%", "GDP QoQ Ann.: -1.6%", "GDP QoQ Ann.: +2.8%",
]


@pytest.mark.parametrize("event", list(_EVENTS))
@pytest.mark.parametrize("actual", _ACTUALS)
def test_no_estimate_means_no_verdict(event, actual):
    assert classify_scenario(event, actual, estimate=None) is None
    assert classify_scenario(event, actual) is None


@pytest.mark.parametrize("event", list(_EVENTS))
def test_unparseable_estimate_means_no_verdict(event):
    # An estimate that does not parse must not fall back to anything.
    assert classify_scenario(event, 100, estimate="n/a") is None


def test_nfp_recent_print_is_not_called_a_miss_without_a_forecast():
    # The bug: ~+60K read as "Missed" against a baked-in 165K baseline.
    assert classify_scenario("Non-Farm Payrolls", "NFP Chg: +64K", estimate=None) is None


# ── (b) band edges come from the constants ────────────────────────────────────

@pytest.mark.parametrize("event", list(_EVENTS))
def test_threshold_entries_are_built_from_the_constants(event):
    name, _ref, higher_is_bull = _EVENTS[event]
    band = getattr(C, name)
    cfg = _SCENARIO_THRESHOLDS[event]
    assert cfg["higher_is_bull"] is higher_is_bull
    assert cfg["beat"] == band
    assert cfg["miss"] == band


@pytest.mark.parametrize("event", list(_EVENTS))
def test_band_edges(event):
    name, ref, higher_is_bull = _EVENTS[event]
    band = getattr(C, name)
    step = band * 0.1
    # The same expressions the classifier evaluates, so float rounding cannot
    # put an "exactly on the edge" actual on the wrong side.
    upper_edge = ref + band
    lower_edge = ref - band
    high = "bull" if higher_is_bull else "bear"
    low = "bear" if higher_is_bull else "bull"

    assert classify_scenario(event, upper_edge, estimate=ref) == "base"
    assert classify_scenario(event, lower_edge, estimate=ref) == "base"
    assert classify_scenario(event, ref, estimate=ref) == "base"
    assert classify_scenario(event, upper_edge + step, estimate=ref) == high
    assert classify_scenario(event, lower_edge - step, estimate=ref) == low


def test_band_edges_accept_a_formatted_actual():
    # "CPI YoY: +3.20%" vs a typed 3.0 consensus: hotter than ref + band -> bear.
    assert classify_scenario("CPI Inflation", "CPI YoY: +3.20%", estimate=3.0) == "bear"
    assert classify_scenario("CPI Inflation", "CPI YoY: +2.80%", estimate=3.0) == "bull"
    assert classify_scenario("Non-Farm Payrolls", "NFP Chg: +64K", estimate=165) == "bear"
    assert classify_scenario("Non-Farm Payrolls", "NFP Chg: +250K", estimate=165) == "bull"


def test_band_constants_pin_the_owner_values():
    # Owner 2026-12-15: CPI / GDP keep the old _SCENARIO_THRESHOLDS literals; NFP was
    # widened 20 -> 50 (about half BLS's +/-100K 90% sampling band). PPI / Retail bands
    # were removed 2026-12-18 (PpiRetailUnreachable, below).
    assert C.MACRO_POST_NFP_BAND_K == 50
    assert C.MACRO_POST_CPI_BAND_PP == 0.05
    assert C.MACRO_POST_GDP_BAND_PP == 0.3


# ── (c) FOMC is never classified ──────────────────────────────────────────────

def test_fomc_has_no_threshold_entry():
    assert "FOMC Rate Decision" not in _SCENARIO_THRESHOLDS


@pytest.mark.parametrize("actual", [None, 0, 3.64, 4.5, 5.33, "FFR: 4.50%"])
@pytest.mark.parametrize("estimate", [None, 0, 3.5, 4.5, 5.25, "4.50"])
def test_fomc_is_never_classified(actual, estimate):
    assert classify_scenario("FOMC Rate Decision", actual, estimate=estimate) is None


# ── (d) no baseline key survives ──────────────────────────────────────────────

def test_no_entry_carries_an_implied_base():
    for event, cfg in _SCENARIO_THRESHOLDS.items():
        assert "implied_base" not in cfg, event


def test_threshold_entries_cover_exactly_the_three_banded_events():
    assert set(_SCENARIO_THRESHOLDS) == set(_EVENTS)
    assert set(_EVENTS) == {"Non-Farm Payrolls", "CPI Inflation", "GDP Advance Estimate"}


def test_ppi_and_retail_config_is_gone_because_those_events_are_medium():
    # PpiRetailUnreachable (owner 2026-12-18, Q2 = A): every PPI / Retail row in _STATIC is
    # MEDIUM and both playbook tabs keep only HIGH events, so their scenarios, bands and
    # constants were dead config. If one is ever promoted to HIGH this test must be
    # replaced by the scenario + band that promotion adds back.
    from stock_analyzer import macro_calendar as mc
    from stock_analyzer.macro_playbook import _SCENARIOS
    for ev in ("PPI Producer Prices", "Retail Sales"):
        assert ev not in _SCENARIOS and ev not in _SCENARIO_THRESHOLDS
        rows = [r for r in mc._STATIC if r[2] == ev]
        assert rows and all(r[4] == mc.MEDIUM for r in rows), ev
    assert not hasattr(C, "MACRO_POST_PPI_BAND_PP")
    assert not hasattr(C, "MACRO_POST_RETAIL_BAND_PP")


# ── (e) regime-note key semantics (the _SCENARIOS keys) ───────────────────────
# bull / base / bear are the macro_playbook._SCENARIOS keys: for CPI bull = cool
# print, for FOMC bull = dovish surprise, for NFP / GDP bull = strong print.
# classify_scenario returns "bull" for a LOWER CPI, so a cool CPI must read the
# cool-CPI note.

def test_classify_scenario_cool_cpi_is_bull_hot_cpi_is_bear():
    assert classify_scenario("CPI Inflation", 2.5, estimate=3.0) == "bull"
    assert classify_scenario("CPI Inflation", 3.5, estimate=3.0) == "bear"


_EXPECTED_NOTES = {
    ("rate_cut", "CPI Inflation", "bull"):
        "Cool CPI reinforces the rate-cut path — typically bullish for growth/tech.",
    ("rate_cut", "CPI Inflation", "bear"):
        "Hot CPI threatens the rate-cut timeline — "
        "negative for growth stocks even if other signals are positive.",
    ("rate_cut", "FOMC Rate Decision", "bull"):
        "More cuts (or larger cut) than expected — strongly bullish in this regime.",
    ("rate_cut", "FOMC Rate Decision", "bear"):
        "Fewer cuts than expected — market disappointment likely.",
    ("stagflation_risk", "CPI Inflation", "bull"):
        "Disinflation with weak growth — positive if it opens the door to cuts.",
    ("stagflation_risk", "CPI Inflation", "bear"):
        "Stagflation confirmed — strongly negative.",
    ("inflation_fight", "CPI Inflation", "bull"):
        "Cooling CPI is the best possible outcome in this regime — expect a relief rally.",
    ("inflation_fight", "CPI Inflation", "bear"):
        "Hot CPI confirms more hikes — strongly negative.",
}


@pytest.mark.parametrize("key", list(_EXPECTED_NOTES))
def test_regime_note_is_filed_under_its_scenario_key(key):
    regime, event, scenario = key
    assert _REGIME_NOTES[regime][event][scenario] == _EXPECTED_NOTES[key]


def test_regime_notes_cover_every_cpi_and_fomc_entry_pinned_above():
    # Guard: a new CPI / FOMC regime entry must be added to the pins above, so
    # a future inversion cannot slip in unpinned.
    seen = {
        (regime, event)
        for regime, events in _REGIME_NOTES.items()
        for event in events
        if event in ("CPI Inflation", "FOMC Rate Decision")
    }
    pinned = {(r, e) for (r, e, _s) in _EXPECTED_NOTES}
    assert seen == pinned


def test_nfp_and_gdp_notes_were_already_consistent():
    # NFP / GDP: bull = strong print, bear = weak print (unchanged).
    rc = _REGIME_NOTES["rate_cut"]
    assert "strong jobs print" in rc["Non-Farm Payrolls"]["bull"]
    assert "jobs miss" in rc["Non-Farm Payrolls"]["bear"]
    assert "Strong GDP" in rc["GDP Advance Estimate"]["bull"]
    assert "Weak GDP" in rc["GDP Advance Estimate"]["bear"]

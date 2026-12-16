"""SignalsChecklistGapLiterals: the Signals Decision Checklist's stop band is decided in
`stop_proximity.checklist_stop_band`, on the same at-risk edge as the Signals alert."""
from pathlib import Path

import numpy as np
import pytest

from stock_analyzer.constants import APPROACHING_STOP_GAP_PCT, POSITION_AT_RISK_GAP_PCT
from stock_analyzer.stop_proximity import checklist_stop_band, in_at_risk_band

_EPS = 0.0001


@pytest.mark.parametrize("gap", [None, float("nan"), float("inf"), float("-inf"), True, False, "3"])
def test_unknown_inputs(gap):
    assert checklist_stop_band(gap) == "unknown"


@pytest.mark.parametrize("gap", [-1.0, 0, 0.0, -0.0001])
def test_breached_at_or_below_zero(gap):
    assert checklist_stop_band(gap) == "breached"


def test_at_risk_band_edges():
    assert checklist_stop_band(_EPS) == "at_risk"
    assert checklist_stop_band(POSITION_AT_RISK_GAP_PCT) == "at_risk"
    assert checklist_stop_band(POSITION_AT_RISK_GAP_PCT + _EPS) == "approaching"


def test_a_3_point_5_gap_is_approaching_not_red():
    # The old literal `gap < 4` read 3.5 red; the unified at-risk edge (3.0) reads it yellow.
    assert POSITION_AT_RISK_GAP_PCT < 3.5 <= APPROACHING_STOP_GAP_PCT
    assert checklist_stop_band(3.5) == "approaching"


def test_approaching_band_is_inclusive_at_the_top():
    assert checklist_stop_band(APPROACHING_STOP_GAP_PCT - 0.01) == "approaching"
    assert checklist_stop_band(APPROACHING_STOP_GAP_PCT) == "approaching"
    assert checklist_stop_band(APPROACHING_STOP_GAP_PCT + _EPS) == "clear"
    assert checklist_stop_band(20) == "clear"


def test_numpy_float_is_read_like_a_float():
    assert checklist_stop_band(np.float64(3.5)) == "approaching"
    assert checklist_stop_band(np.float64(POSITION_AT_RISK_GAP_PCT)) == "at_risk"
    assert checklist_stop_band(np.float64("nan")) == "unknown"


@pytest.mark.parametrize("gap", [-1.0, 0, _EPS, 1.0, POSITION_AT_RISK_GAP_PCT,
                                 POSITION_AT_RISK_GAP_PCT + _EPS, 7.99,
                                 APPROACHING_STOP_GAP_PCT, 20])
def test_at_risk_agrees_with_in_at_risk_band(gap):
    assert (checklist_stop_band(gap) == "at_risk") == in_at_risk_band(gap)


def test_checklist_wiring_uses_the_band_and_keeps_the_unknown_line():
    src = Path(__file__).resolve().parents[1].joinpath("app.py").read_text(encoding="utf-8")
    start = src.index("_stop_proximity.checklist_stop_band(gap)")
    seg = src[start:start + 1800]
    for band in ("breached", "at_risk", "approaching", "clear"):
        assert f'_band == "{band}"' in seg
    assert "price is at or below the stop." in seg
    assert "No stop level available for this name." in seg

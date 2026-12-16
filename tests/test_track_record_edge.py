"""TrackRecordAlphaAdvice: the app-followed vs deviated BUY win-rate gap is called only when it
is at least TRACK_RECORD_MIN_EDGE_PP and passes Fisher's exact test at TRACK_RECORD_EDGE_CONFIDENCE."""
import numpy as np
import pytest

from stock_analyzer.constants import TRACK_RECORD_EDGE_CONFIDENCE, TRACK_RECORD_MIN_EDGE_PP
from stock_analyzer.track_record_edge import fisher_two_sided_p, judgment_vs_app


# -- Fisher's exact test, against known results --------------------------------------------

def test_fisher_three_of_three_vs_zero_of_three():
    assert fisher_two_sided_p(3, 3, 0, 3) == pytest.approx(0.1)


def test_fisher_four_of_four_vs_zero_of_four():
    assert fisher_two_sided_p(4, 4, 0, 4) == pytest.approx(2 / 70)


def test_fisher_one_of_three_vs_one_of_two_is_one():
    assert fisher_two_sided_p(1, 3, 1, 2) == pytest.approx(1.0)


@pytest.mark.parametrize("args", [(3, 3, 0, 3), (4, 4, 0, 4), (1, 3, 1, 2), (5, 7, 2, 9), (0, 5, 4, 6)])
def test_fisher_is_symmetric_in_swapping_sides(args):
    a_w, a_n, b_w, b_n = args
    assert fisher_two_sided_p(a_w, a_n, b_w, b_n) == pytest.approx(fisher_two_sided_p(b_w, b_n, a_w, a_n))


def test_fisher_never_exceeds_one():
    assert fisher_two_sided_p(2, 4, 2, 4) <= 1.0


# -- the state machine ------------------------------------------------------------------------

def test_four_of_four_vs_zero_of_four_is_app_better():
    out = judgment_vs_app(4, 4, 0, 4)
    assert out["state"] == "app_better"
    assert out["af_wr"] == 100.0 and out["dv_wr"] == 0.0 and out["spread"] == 100.0
    assert out["p_value"] == pytest.approx(2 / 70)


def test_zero_of_four_vs_four_of_four_is_judgment_better():
    out = judgment_vs_app(0, 4, 4, 4)
    assert out["state"] == "judgment_better"
    assert out["spread"] == -100.0


def test_three_of_three_vs_zero_of_three_is_unproven():
    out = judgment_vs_app(3, 3, 0, 3)
    assert out["state"] == "unproven"
    assert out["p_value"] == pytest.approx(0.1)


def test_two_of_three_vs_one_of_two_is_unproven():
    # 66.7 vs 50.0 = a 16.7 point gap: big enough to look at, nowhere near proven.
    assert judgment_vs_app(2, 3, 1, 2)["state"] == "unproven"


def test_equal_rates_are_similar_with_no_p_value():
    out = judgment_vs_app(1, 2, 1, 2)
    assert out["state"] == "similar"
    assert out["spread"] == 0.0 and out["p_value"] is None


def test_a_gap_of_exactly_the_minimum_is_not_similar():
    # 3/20 vs 0/20 = exactly 15.0 points; 11/20 vs 8/20 = exactly 15.0 too.
    assert TRACK_RECORD_MIN_EDGE_PP == 15.0
    for args in [(3, 20, 0, 20), (11, 20, 8, 20)]:
        out = judgment_vs_app(*args)
        assert out["spread"] == TRACK_RECORD_MIN_EDGE_PP
        assert out["state"] != "similar"


def test_a_gap_just_under_the_minimum_is_similar():
    # 13/20 vs 11/20 = 65 - 55 = 10 points.
    assert judgment_vs_app(13, 20, 11, 20)["state"] == "similar"


def test_the_confidence_bar_is_p_at_or_below_one_minus_confidence():
    # 5/5 vs 1/5: p = 2/42 ≈ 0.0476 <= 0.05 -> proven; 4/4 vs 0/4 p ≈ 0.0286 -> proven.
    assert 1 - TRACK_RECORD_EDGE_CONFIDENCE == pytest.approx(0.05)
    out = judgment_vs_app(5, 5, 1, 5)
    assert out["p_value"] <= 1 - TRACK_RECORD_EDGE_CONFIDENCE
    assert out["state"] == "app_better"


def test_numpy_integer_counts_are_accepted():
    out = judgment_vs_app(np.int64(4), np.int64(4), np.int64(0), np.int64(4))
    assert out["state"] == "app_better"


@pytest.mark.parametrize("args", [
    (5, 4, 0, 4),        # wins > n
    (0, 4, 5, 4),
    (0, 0, 0, 4),        # empty side
    (0, 4, 0, 0),
    (-1, 4, 0, 4),       # negative
    (0, -4, 0, 4),
    (True, 4, 0, 4),     # bool
    (0, 4, 0, True),
    (2.5, 4, 0, 4),      # non-integer float
    (None, 4, 0, 4),
    ("3", 4, 0, 4),
])
def test_invalid_inputs_are_none(args):
    out = judgment_vs_app(*args)
    assert out == {"state": "none", "af_wr": None, "dv_wr": None, "spread": None, "p_value": None}

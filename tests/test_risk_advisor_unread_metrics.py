"""A4 C2 follow-up: a per-name Sharpe / max-drawdown that could not be read is never a Sharpe
drag, never a drawdown contributor, and never reads as an all-clear in the card's root_cause:
the card names the names it "couldn't measure"."""
import math

import pytest

from stock_analyzer import risk_advisor
from stock_analyzer.constants import (
    DRAWDOWN_CONTRIB_MAX,
    SHARPE_DRAG_MIN_WEIGHT_PCT,
    SHARPE_DRAG_RELATIVE_MAX,
)
from tests.conftest import find_rec, make_risk_advisor_inputs

pytestmark = pytest.mark.fast

_W = SHARPE_DRAG_MIN_WEIGHT_PCT + 5.0      # comfortably at or above the drag weight floor
_X = f"{SHARPE_DRAG_RELATIVE_MAX:g}"
_WT = f"{SHARPE_DRAG_MIN_WEIGHT_PCT:.0f}"
_D = f"{abs(DRAWDOWN_CONTRIB_MAX):.0f}"


def _recs(rows, **kw):
    return risk_advisor.build_risk_advisor_recommendations(*make_risk_advisor_inputs(rows, **kw))


def test_an_unread_sharpe_name_is_not_a_drag_and_is_named_unmeasured():
    recs = _recs([{"ticker": "UNR", "weight": _W, "sharpe": None}], sharpe=0.5)
    rec = find_rec(recs, "sharpe")
    assert rec["root_tickers"] == []
    assert rec["root_cause"] == (
        f"No measured holding of at least {_WT}% weight has a Sharpe below {_X}× the "
        "portfolio's; UNR couldn't be measured.")


def test_a_nan_sharpe_is_unread_too():
    recs = _recs([{"ticker": "UNR", "weight": _W, "sharpe": math.nan}], sharpe=0.5)
    rec = find_rec(recs, "sharpe")
    assert rec["root_tickers"] == [] and "UNR couldn't be measured" in rec["root_cause"]


def test_all_unread_drawdown_is_not_the_all_clear():
    recs = _recs([{"ticker": "AAA", "weight": 20.0, "max_drawdown": None},
                  {"ticker": "BBB", "weight": 10.0, "max_drawdown": math.nan}],
                 max_drawdown=-30.0)
    rec = find_rec(recs, "drawdown")
    assert rec["root_tickers"] == []
    assert rec["root_cause"] == (
        f"No measured holding's own 6-month max drawdown is deeper than {_D}%; "
        "AAA, BBB couldn't be measured.")


def test_all_measured_with_no_drags_keeps_the_plain_fallbacks():
    rows = [{"ticker": "AAA", "weight": _W, "sharpe": 1.0, "max_drawdown": -5.0}]
    recs = _recs(rows, sharpe=0.5, max_drawdown=-30.0)
    assert find_rec(recs, "sharpe")["root_cause"] == (
        f"No holding of at least {_WT}% weight has a Sharpe below {_X}× the portfolio's.")
    assert find_rec(recs, "drawdown")["root_cause"] == (
        f"No holding's own 6-month max drawdown is deeper than {_D}%.")


def test_a_mixed_sharpe_case_names_the_drag_and_the_unread_name():
    recs = _recs([{"ticker": "DRG", "weight": _W, "sharpe": -1.0},
                  {"ticker": "UNR", "weight": _W, "sharpe": None}], sharpe=0.5)
    rec = find_rec(recs, "sharpe")
    assert [r["ticker"] for r in rec["root_tickers"]] == ["DRG"]
    assert "DRG" in rec["root_cause"] and rec["root_cause"].endswith(" UNR couldn't be measured.")


def test_a_mixed_drawdown_case_names_the_contributor_and_the_unread_name():
    recs = _recs([{"ticker": "DEEP", "weight": 20.0, "max_drawdown": -40.0},
                  {"ticker": "UNR", "weight": 10.0, "max_drawdown": None}], max_drawdown=-30.0)
    rec = find_rec(recs, "drawdown")
    assert [r["ticker"] for r in rec["root_tickers"]] == ["DEEP"]
    assert "DEEP" in rec["root_cause"] and rec["root_cause"].endswith(" UNR couldn't be measured.")


def test_unread_names_under_the_weight_floor_are_not_listed_for_sharpe():
    recs = _recs([{"ticker": "TINY", "weight": SHARPE_DRAG_MIN_WEIGHT_PCT - 1.0, "sharpe": None},
                  {"ticker": "AAA", "weight": _W, "sharpe": 1.0}], sharpe=0.5)
    assert "couldn't be measured" not in find_rec(recs, "sharpe")["root_cause"]

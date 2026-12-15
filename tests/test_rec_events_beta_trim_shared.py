"""R6 C3 (RecEventsBetaTrimFraction): the rec_events `beta_trim` history row and the Tune-up
beta card read ONE sizing (`stock_analyzer/beta_trim_size.py`), and the capture's
single-name one-share skip uses the card's floor on the unrounded excess.

The capture used to record a flat 50% sale (`tf = 0.50`); the card sells the smaller of
BETA_TRIM_MAX_FRACTION and the target-reaching whole-share amount. Each beta case below runs
the SAME book through both and compares the row's `rec_dollars` / `metric_predicted_after`
with the card's `trim_dollars` / `new_beta_after`.
"""
import datetime
import math

import pandas as pd
import pytest

from stock_analyzer import beta_trim_size
from stock_analyzer import rec_events_capture as rec
from stock_analyzer import risk_advisor
from stock_analyzer.constants import (
    BETA_TRIM_MAX_FRACTION,
    PORTFOLIO_BETA_ELEVATED,
    SINGLE_NAME_CEILING,
    WEAK_CONVICTION_SCORE,
)
from tests.conftest import find_rec, make_risk_advisor_inputs

pytestmark = pytest.mark.fast

FIRED = datetime.date(2026, 12, 10)
_PV = 100_000.0
_BETA = 1.36
_N_FILL = 7


def _book(px, sh, *, price="same", with_shares=True, beta=_BETA, pos_beta=2.0, mv=None):
    """HIGH (the beta card's top contributor) plus seven filler names that bring the
    book's market value to exactly _PV; fillers sit below the book's beta so HIGH is picked.
    Returns the make_risk_advisor_inputs tuple (port_df, held, port_risk, rets, pv, gd)."""
    mv = px * sh if mv is None else mv
    rows = [{"ticker": "HIGH", "weight": mv / _PV * 100, "market_value": mv, "beta": pos_beta,
             "price": px if price == "same" else price}]
    if with_shares:
        rows[0]["shares"] = sh
    fill_mv = (_PV - mv) / _N_FILL
    for i in range(_N_FILL):
        r = {"ticker": f"F{i}", "weight": fill_mv / _PV * 100, "market_value": fill_mv,
             "beta": 1.0, "price": 100.0}
        if with_shares:
            r["shares"] = fill_mv / 100.0
        rows.append(r)
    inputs = make_risk_advisor_inputs(rows, beta=beta, portfolio_value=_PV)
    pv = float(inputs[0]["Market Value"].sum())
    return (*inputs[:4], pv, inputs[5])


def _card_and_row(inputs):
    card = find_rec(risk_advisor.build_risk_advisor_recommendations(*inputs), "beta")
    row = rec._build_beta_trim_row(inputs[0], inputs[2], inputs[1], None, FIRED)
    return card, row


# ── the history row equals the card ─────────────────────────────────────────

def test_to_target_day_row_predicts_the_whole_share_sale_not_half():
    card, row = _card_and_row(_book(50.0, 400))
    lv = card["beta_levers"]["trim"]
    assert lv["reaches_target"] is True and card["trim_shares"] == 172
    assert row["rec_dollars"] == lv["trim_dollars"] == 8600.0       # not 20000 * 0.50
    assert row["metric_predicted_after"] == lv["new_beta_after"] == PORTFOLIO_BETA_ELEVATED
    assert row["metric_before"] == _BETA and row["ticker"] == "HIGH"
    assert row["rec_type"] == "beta_trim" and row["price_at_rec"] is None


def test_capped_day_row_predicts_the_whole_shares_the_card_names():
    card, row = _card_and_row(_book(1714.2, 10))                    # one share over the cap
    lv = card["beta_levers"]["trim"]
    assert lv["reaches_target"] is False and card["trim_shares"] == 5
    assert row["rec_dollars"] == lv["trim_dollars"] == round(5 * 1714.2)
    assert row["metric_predicted_after"] == lv["new_beta_after"]


@pytest.mark.parametrize("case", [
    "cap_inclusive", "round_up", "unreachable", "fractional", "high_beta_book",
])
def test_row_equals_the_card_over_the_branches(case):
    book = {
        "cap_inclusive": lambda: _book(1714.3, 10),
        "round_up": lambda: _book(2000.0, 10),
        "unreachable": lambda: _book(100.0, 80),                    # target out of reach
        "fractional": lambda: _book(1000.0, 12.5),
        "high_beta_book": lambda: _book(50.0, 800, pos_beta=2.4, beta=1.65),
    }[case]()
    card, row = _card_and_row(book)
    lv = card["beta_levers"]["trim"]
    assert row["rec_dollars"] == lv["trim_dollars"]
    assert row["metric_predicted_after"] == lv["new_beta_after"]


@pytest.mark.parametrize("name,kw", [
    ("price_zero", dict(price=0.0)),
    ("price_nan", dict(price=float("nan"))),
    ("price_none", dict(price=None)),
])
def test_no_usable_price_row_mirrors_the_card_sized_by_dollars(name, kw):
    card, row = _card_and_row(_book(50.0, 400, **kw))
    lv = card["beta_levers"]["trim"]
    assert card["trim_shares"] is None
    assert row["rec_dollars"] == lv["trim_dollars"] == 8571.0       # the to-target dollars
    assert row["metric_predicted_after"] == lv["new_beta_after"]


def test_unknown_share_count_row_mirrors_the_card():
    card, row = _card_and_row(_book(50.0, 400, with_shares=False))
    lv = card["beta_levers"]["trim"]
    assert card["trim_shares"] == 172                                # sized on price alone
    assert row["rec_dollars"] == lv["trim_dollars"] == 8600.0
    assert row["metric_predicted_after"] == lv["new_beta_after"]


def test_unknown_shares_dear_share_falls_to_the_capped_trim_like_the_card():
    card, row = _card_and_row(_book(6000.0, 2, with_shares=False))
    lv = card["beta_levers"]["trim"]
    assert lv["reaches_target"] is False
    assert row["rec_dollars"] == lv["trim_dollars"]
    assert row["metric_predicted_after"] == lv["new_beta_after"]


def test_sub_share_position_row_is_sized_by_weight_like_the_card():
    # half a share at $50,000 (B2 C2: a sub-share trim too small to show a change is no trim)
    card, row = _card_and_row(_book(50_000.0, 0.5))
    lv = card["beta_levers"]["trim"]
    assert card["trim_shares"] == 0
    assert row["rec_dollars"] == lv["trim_dollars"] == 12_500.0     # 25,000 of market value x 0.5
    assert row["metric_predicted_after"] == lv["new_beta_after"]


def test_the_row_cap_is_the_constant_not_a_literal():
    # a priceless, unreachable-target book falls to the capped trim by weight: the cap share
    # of the position's value, whatever BETA_TRIM_MAX_FRACTION is
    card, row = _card_and_row(_book(100.0, 80, price=0.0))
    assert row["rec_dollars"] == round(8000.0 * BETA_TRIM_MAX_FRACTION)
    assert row["rec_dollars"] == card["beta_levers"]["trim"]["trim_dollars"]


def test_book_without_a_market_value_writes_no_beta_row():
    port_df = pd.DataFrame({"Ticker": ["HIGH"], "Weight (%)": [20.0], "Market Value": [0.0]})
    held = {"HIGH": {"risk_metrics": {"beta": 2.0}}}
    assert rec._build_beta_trim_row(port_df, {"beta": _BETA}, held, None, FIRED) is None


def test_size_reads_the_caller_cap_and_target():
    # the module takes both as inputs: a 25% cap on the capped book sells fewer shares
    kw = dict(beta=_BETA, pv=_PV, target=PORTFOLIO_BETA_ELEVATED, position_beta=2.0,
              market_value=17_142.0, weight_pct=17.142, price=1714.2, shares=10)
    assert beta_trim_size.size(cap_f=0.50, **kw)["trim_shares"] == 5
    assert beta_trim_size.size(cap_f=0.25, **kw)["trim_shares"] == 2


# ── single-name one-share boundary equals the card ──────────────────────────

def _sn_inputs(excess_pp, px):
    mv = (SINGLE_NAME_CEILING + excess_pp) / 100.0 * _PV
    fill_mv = (_PV - mv) / _N_FILL
    rows = [{"ticker": "AAA", "weight": SINGLE_NAME_CEILING + excess_pp, "market_value": mv,
             "score": WEAK_CONVICTION_SCORE + 10, "price": px}]
    rows += [{"ticker": f"F{i}", "weight": fill_mv / _PV * 100, "market_value": fill_mv,
              "price": 100.0} for i in range(_N_FILL)]
    inputs = make_risk_advisor_inputs(rows, portfolio_value=_PV)
    return (*inputs[:4], float(inputs[0]["Market Value"].sum()), inputs[5])


@pytest.mark.parametrize("excess_pp,px,sized", [
    (0.2714, 271.10, True),    # $271.40 of excess: round -> 271 / 271.10 < 1 (old: skipped), floor -> 1
    (0.0996, 100.0, False),    # $99.60: round -> 100 / 100 = 1 (old: kept), floor -> 0
    (0.1000, 100.0, True),     # exactly one share
    (0.2504, 125.10, True),    # 2.0016 shares
    (0.05, 100.0, False),      # half a share
    (5.0, 100.0, True),
])
def test_single_name_row_exists_exactly_when_the_card_sizes_a_trim(excess_pp, px, sized):
    inputs = _sn_inputs(excess_pp, px)
    card = find_rec(risk_advisor.build_risk_advisor_recommendations(*inputs),
                    "single_name_concentration")
    rows = rec._build_single_name_conc_rows(inputs[0], None, FIRED, FIRED.isoformat())
    names = [r["ticker"] for r in rows]
    assert card["trim_sized"] is sized
    assert ("AAA" in names) is sized
    assert (card["trim_shares"] >= 1) is sized
    assert math.floor(excess_pp / 100.0 * _PV / px + 1e-9) == card["trim_shares"]


@pytest.mark.parametrize("price", [None, 0.0, -5.0])
def test_single_name_unknown_price_keeps_the_row_like_the_card(price):
    inputs = _sn_inputs(0.05, price)
    card = find_rec(risk_advisor.build_risk_advisor_recommendations(*inputs),
                    "single_name_concentration")
    rows = rec._build_single_name_conc_rows(inputs[0], None, FIRED, FIRED.isoformat())
    assert card["trim_sized"] is True
    assert "AAA" in [r["ticker"] for r in rows]

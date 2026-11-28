"""SectorTrimCashDenom C1: the pure cash-basis sector trim size
(`stock_analyzer/sector_trim_size.py`, docs/plans/sector-trim-cash-basis.md).

X = (S - E*d) / (1 - E) on the equity basis (the sale also leaves the denominator),
X = S - E*d on the net-capital basis (it does not). Never smaller than the reinvest size
S - E*d; None on any unusable input.
"""
import itertools
import math

import pytest

from stock_analyzer import sector_trim_size as sts
from stock_analyzer.constants import SECTOR_ELEVATED

pytestmark = pytest.mark.fast

E = SECTOR_ELEVATED / 100.0


# -- the size ------------------------------------------------------------------------------

def test_zero_at_and_below_the_warn_weight():
    d = 100_000.0
    assert sts.cash_trim_dollars(E * d, d, SECTOR_ELEVATED) == 0.0
    assert sts.cash_trim_dollars(E * d - 1_000, d, SECTOR_ELEVATED) == 0.0
    assert sts.cash_trim_dollars(0.0, d, SECTOR_ELEVATED) == 0.0


def test_equity_basis_is_the_reinvest_size_over_one_minus_e():
    d, s = 100_000.0, 40_000.0
    x = sts.cash_trim_dollars(s, d, SECTOR_ELEVATED)
    reinvest = s - E * d
    assert x == pytest.approx(reinvest / (1.0 - E))
    assert x / reinvest == pytest.approx(1.0 / (1.0 - E))


def test_the_pinned_example_at_the_default_warn_level():
    # 40% of a 100,000 book at E = 0.25: sell 20,000 (not 15,000), leaving 20,000 of 80,000.
    assert sts.cash_trim_dollars(40_000.0, 100_000.0, 25.0) == pytest.approx(20_000.0)
    assert sts.post_sale_pct(40_000.0, 100_000.0, 20_000.0) == pytest.approx(25.0)


def test_default_warn_level_is_the_constant():
    assert sts.cash_trim_dollars(40_000.0, 100_000.0) == sts.cash_trim_dollars(
        40_000.0, 100_000.0, SECTOR_ELEVATED)


def test_whole_book_in_the_sector_sells_it_all():
    assert sts.cash_trim_dollars(100_000.0, 100_000.0, SECTOR_ELEVATED) == pytest.approx(
        100_000.0)


def test_net_capital_basis_is_the_unchanged_reinvest_size():
    x = sts.cash_trim_dollars(40_000.0, 100_000.0, SECTOR_ELEVATED, denom_shrinks=False)
    assert x == pytest.approx(40_000.0 - E * 100_000.0)


def test_clamped_to_the_sector_value():
    for shrinks in (True, False):
        x = sts.cash_trim_dollars(30_000.0, 30_000.0, SECTOR_ELEVATED, denom_shrinks=shrinks)
        assert 0.0 <= x <= 30_000.0


_GRID = [(s, d) for d in (10_000.0, 100_000.0, 250_000.0)
         for s in (0.0, 0.1 * d, 0.2 * d, 0.25 * d, 0.3 * d, 0.35 * d, 0.5 * d, 0.9 * d, d)]


@pytest.mark.parametrize("s,d", _GRID)
def test_after_the_sale_the_weight_is_at_the_warn_level_when_it_was_above(s, d):
    x = sts.cash_trim_dollars(s, d, SECTOR_ELEVATED)
    post = sts.post_sale_pct(s, d, x)
    assert post is not None or math.isclose(x, d)       # S = d, X = d leaves 0 / 0
    if post is not None:
        if s > E * d:
            assert post == pytest.approx(SECTOR_ELEVATED)
        else:
            assert x == 0.0 and post <= SECTOR_ELEVATED + 1e-9


@pytest.mark.parametrize("s,d", _GRID)
def test_rounded_up_dollar_never_leaves_the_sector_above_the_warn_level(s, d):
    x = sts.cash_trim_dollars(s, d, SECTOR_ELEVATED)
    sold = math.ceil(x)
    if sold > s or sold >= d:
        return
    post = sts.post_sale_pct(s, d, sold)
    assert post is not None and post <= SECTOR_ELEVATED + 1e-9


@pytest.mark.parametrize("s,d", _GRID)
@pytest.mark.parametrize("e_pct", [0.0, 10.0, SECTOR_ELEVATED, 40.0, 99.0])
def test_property_cash_trim_is_never_below_the_reinvest_trim(s, d, e_pct):
    e = e_pct / 100.0
    reinvest = max(0.0, s - e * d)
    cash = sts.cash_trim_dollars(s, d, e_pct, denom_shrinks=True)
    assert cash is not None and cash >= reinvest - 1e-9
    assert cash <= s + 1e-9


def test_net_capital_basis_equals_reinvest_size_everywhere():
    for (s, d), e_pct in itertools.product(_GRID, (10.0, SECTOR_ELEVATED, 40.0)):
        got = sts.cash_trim_dollars(s, d, e_pct, denom_shrinks=False)
        assert got == pytest.approx(min(max(s - e_pct / 100.0 * d, 0.0), s))


@pytest.mark.parametrize("e_pct", [-1.0, 100.0, 150.0, float("nan"), float("inf"), None,
                                   "25", True])
def test_invalid_warn_level_is_none(e_pct):
    assert sts.cash_trim_dollars(40_000.0, 100_000.0, e_pct) is None


@pytest.mark.parametrize("bad", [None, float("nan"), float("inf"), "100000", True, 0, 0.0,
                                 -1.0, [1], {}])
def test_invalid_denominator_is_none(bad):
    assert sts.cash_trim_dollars(40_000.0, bad, SECTOR_ELEVATED) is None
    assert sts.post_sale_pct(40_000.0, bad, 1.0) is None
    assert sts.redeployed_pct(40_000.0, bad, 1.0) is None


@pytest.mark.parametrize("bad", [None, float("nan"), float("-inf"), "40000", True, -0.01])
def test_invalid_sector_value_is_none(bad):
    assert sts.cash_trim_dollars(bad, 100_000.0, SECTOR_ELEVATED) is None
    assert sts.post_sale_pct(bad, 100_000.0, 1.0) is None
    assert sts.redeployed_pct(bad, 100_000.0, 1.0) is None


def test_sector_above_the_denominator_is_none():
    assert sts.cash_trim_dollars(100_001.0, 100_000.0, SECTOR_ELEVATED) is None
    assert sts.post_sale_pct(100_001.0, 100_000.0, 1.0) is None
    assert sts.redeployed_pct(100_001.0, 100_000.0, 1.0) is None


def test_numpy_and_int_inputs_are_accepted():
    import numpy as np
    assert sts.cash_trim_dollars(np.float64(40_000.0), np.int64(100_000)) == pytest.approx(
        20_000.0)
    assert sts.cash_trim_dollars(40_000, 100_000, 25) == pytest.approx(20_000.0)


def test_never_raises_on_hostile_inputs():
    class Boom:
        def __float__(self):
            raise RuntimeError("boom")

    for bad in (Boom(), object(), b"1", 1 + 2j):
        assert sts.cash_trim_dollars(bad, 100.0) is None
        assert sts.cash_trim_dollars(10.0, bad) is None
        assert sts.post_sale_pct(10.0, 100.0, bad) is None
        assert sts.redeployed_pct(10.0, 100.0, bad) is None


# -- post_sale_pct ---------------------------------------------------------------------------

def test_post_sale_equity_basis_shrinks_the_denominator():
    assert sts.post_sale_pct(40_000.0, 100_000.0, 10_000.0) == pytest.approx(
        30_000.0 / 90_000.0 * 100.0)


def test_post_sale_net_capital_basis_keeps_the_denominator():
    assert sts.post_sale_pct(40_000.0, 100_000.0, 10_000.0, denom_shrinks=False) == (
        pytest.approx(30.0))


def test_post_sale_zero_sold_is_todays_weight():
    assert sts.post_sale_pct(40_000.0, 100_000.0, 0.0) == pytest.approx(40.0)


@pytest.mark.parametrize("sold", [-1.0, 40_000.01, None, float("nan"), True, "5"])
def test_post_sale_unusable_sold_is_none(sold):
    assert sts.post_sale_pct(40_000.0, 100_000.0, sold) is None


def test_post_sale_everything_sold_of_the_whole_book_is_none():
    assert sts.post_sale_pct(100_000.0, 100_000.0, 100_000.0) is None       # 0 / 0
    assert sts.post_sale_pct(100_000.0, 100_000.0, 100_000.0,
                             denom_shrinks=False) == pytest.approx(0.0)


# -- redeployed_pct --------------------------------------------------------------------------

def test_redeployed_is_the_old_cards_premise():
    # the cash trim of 20,000 put into other sectors leaves 20,000 of the 100,000 book
    assert sts.redeployed_pct(40_000.0, 100_000.0, 20_000.0) == pytest.approx(20.0)
    # the OLD (reinvest) size lands exactly on the warn level
    assert sts.redeployed_pct(40_000.0, 100_000.0, 15_000.0) == pytest.approx(
        SECTOR_ELEVATED)


@pytest.mark.parametrize("trim", [-1.0, 40_000.01, None, float("nan"), True, "5"])
def test_redeployed_unusable_trim_is_none(trim):
    assert sts.redeployed_pct(40_000.0, 100_000.0, trim) is None


def test_redeployed_is_below_the_warn_level_for_the_cash_trim():
    x = sts.cash_trim_dollars(40_000.0, 100_000.0, SECTOR_ELEVATED)
    assert sts.redeployed_pct(40_000.0, 100_000.0, x) < SECTOR_ELEVATED

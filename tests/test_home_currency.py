"""R3 CostOnlySig: `home_currency.holdings_signature` is what Home's Brief memo
signature reads for the book. It must see an Avg Cost / Asset Type change (a cost-basis-only
correction used to serve the old Brief), ignore row order and sub-cent noise, and
treat NaN / None / blank cost as one fixed token so an unread cost never makes the memo
miss on every run."""
import pytest

from stock_analyzer import home_currency as hc

pytestmark = pytest.mark.fast

_NAN = float("nan")


def _row(t="AAA", sh=10, cost=100.0, kind="Stock"):
    return {"Ticker": t, "Shares": sh, "Avg Cost ($)": cost, "Asset Type": kind}


def test_cost_only_change_gives_a_different_signature():
    assert hc.holdings_signature([_row(cost=100.0)]) != hc.holdings_signature([_row(cost=101.0)])


def test_asset_type_change_gives_a_different_signature():
    assert hc.holdings_signature([_row(kind="Stock")]) != hc.holdings_signature([_row(kind="ETF")])


def test_shares_change_gives_a_different_signature():
    assert hc.holdings_signature([_row(sh=10)]) != hc.holdings_signature([_row(sh=11)])


def test_row_order_is_irrelevant():
    a, b = _row("AAA"), _row("BBB", sh=5, cost=20.0)
    assert hc.holdings_signature([a, b]) == hc.holdings_signature([b, a])


def test_sub_cent_noise_is_equal():
    assert (hc.holdings_signature([_row(cost=100.001)])
            == hc.holdings_signature([_row(cost=100.004)]))


def test_a_cent_apart_is_different():
    assert (hc.holdings_signature([_row(cost=100.00)])
            != hc.holdings_signature([_row(cost=100.01)]))


def test_nan_none_blank_and_junk_cost_are_one_stable_token():
    sigs = [hc.holdings_signature([_row(cost=c)]) for c in (_NAN, None, "", "n/a")]
    assert all(s == sigs[0] for s in sigs)
    # stable across calls, including two distinct NaN objects (nan != nan as a value)
    assert hc.holdings_signature([_row(cost=float("nan"))]) == hc.holdings_signature(
        [_row(cost=float("nan"))])
    # and an unread cost differs from a real one
    assert sigs[0] != hc.holdings_signature([_row(cost=0.0)])
    hash(sigs[0])


def test_missing_asset_type_is_one_stable_token():
    sigs = [hc.holdings_signature([_row(kind=k)]) for k in (None, _NAN, "")]
    assert all(s == sigs[0] for s in sigs)
    assert hc.holdings_signature([{"Ticker": "AAA", "Shares": 10, "Avg Cost ($)": 100.0}]) == sigs[0]


def test_lowercase_keys_and_whitespace_ticker_are_accepted():
    lower = {"ticker": " aaa ", "shares": 10, "Avg Cost ($)": 100.0, "Asset Type": "Stock"}
    assert hc.holdings_signature([lower]) == hc.holdings_signature([_row("AAA")])


def test_empty_and_none_inputs_give_an_empty_frozenset():
    for v in (None, [], ()):
        out = hc.holdings_signature(v)
        assert out == frozenset() and isinstance(out, frozenset)


def test_accepts_a_generator_and_returns_a_hashable_frozenset():
    out = hc.holdings_signature(r for r in [_row()])
    assert isinstance(out, frozenset)
    hash(out)


def test_non_numeric_shares_does_not_raise():
    assert hc.holdings_signature([_row(sh=None)]) == hc.holdings_signature([_row(sh="")])
    hc.holdings_signature([_row(sh=_NAN)])


def test_unread_shares_is_one_stable_token_distinct_from_zero():
    # Opus C1 review NB1: an unread share count must not sign the same as a real 0.0.
    sigs = [hc.holdings_signature([_row(sh=s)]) for s in (_NAN, None, "", "n/a")]
    assert all(s == sigs[0] for s in sigs)
    assert sigs[0] != hc.holdings_signature([_row(sh=0.0)])

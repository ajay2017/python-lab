"""R7 C11 RiskBudgetYoung (captions): the sentence the four Risk Budget / Blast Radius
sites show under a `portfolio_intelligence.risk_budget` result that left holdings out
(R7 C4 returns additive `left_out` / `n_days` / `n_included`). Pure; the sites only render it."""
import pytest

from stock_analyzer import portfolio_intelligence as pi

pytestmark = pytest.mark.fast


def _rb(n_included=4, n_days=120, left_out=()):
    return {"positions": [{"ticker": "A"}] * n_included, "n_included": n_included,
            "n_days": n_days, "left_out": list(left_out)}


def _lo(t, reason="short_history", n=5):
    return {"ticker": t, "reason": reason, "n_returns": n}


def test_a_full_book_has_no_caption():
    assert pi.risk_budget_sample_note(_rb(left_out=[])) is None


def test_one_young_holding_uses_the_plan_wording():
    assert pi.risk_budget_sample_note(_rb(4, 120, [_lo("NEW")])) == (
        "Measured on 4 holdings over 120 trading days; left out: NEW "
        "(too few days of history).")


def test_several_young_holdings_are_listed_in_order():
    got = pi.risk_budget_sample_note(_rb(3, 60, [_lo("AAA"), _lo("ZZZ")]))
    assert got == ("Measured on 3 holdings over 60 trading days; left out: AAA, ZZZ "
                   "(too few days of history).")


def test_singular_forms():
    got = pi.risk_budget_sample_note(_rb(1, 1, [_lo("NEW")]))
    assert got.startswith("Measured on 1 holding over 1 trading day; left out: NEW")


def test_a_name_with_no_prices_is_worded_apart_from_a_young_one():
    got = pi.risk_budget_sample_note(
        _rb(4, 120, [_lo("NEW"), _lo("GONE", "no_prices", 0)]))
    assert got == ("Measured on 4 holdings over 120 trading days; left out: NEW "
                   "(too few days of history); GONE (no usable prices).")


def test_only_unpriced_names():
    got = pi.risk_budget_sample_note(_rb(4, 120, [_lo("GONE", "no_prices", 0)]))
    assert got == ("Measured on 4 holdings over 120 trading days; left out: GONE "
                   "(no usable prices).")


def test_an_empty_result_with_names_left_out_still_says_so():
    # fewer than two counted holdings: no matrix, n_days 0 -- the section shows its own
    # "not enough price history" info; the note must not claim a measured window
    got = pi.risk_budget_sample_note(_rb(0, 0, [_lo("NEW")]))
    assert got == "Left out of the risk measure: NEW (too few days of history)."


@pytest.mark.parametrize("bad", [None, {}, "x", [], {"left_out": None}, {"left_out": "x"}])
def test_garbage_gives_no_caption_never_raises(bad):
    assert pi.risk_budget_sample_note(bad) is None


def test_missing_counts_never_print_none():
    got = pi.risk_budget_sample_note({"left_out": [_lo("NEW")]})
    assert got is not None and "None" not in got


def test_a_real_risk_budget_result_round_trips():
    import numpy as np
    import pandas as pd
    idx = pd.bdate_range("2026-01-01", periods=80)
    rng = np.random.default_rng(1)

    def _df(n):
        px = 100 * np.cumprod(1 + rng.normal(0, 0.01, n))
        return {"df": pd.DataFrame({"Close": px}, index=idx[-n:])}
    held = {"AAA": _df(80), "BBB": _df(80), "NEW": _df(4)}
    rb = pi.risk_budget(held, {"AAA": 50.0, "BBB": 40.0, "NEW": 10.0})
    note = pi.risk_budget_sample_note(rb)
    assert note is not None and "left out: NEW" in note
    assert f"Measured on {rb['n_included']} holdings over {rb['n_days']} trading days" in note

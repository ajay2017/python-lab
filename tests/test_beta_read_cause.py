"""CronBetaUnreadAppReads step 1: `beta_read_cause.why` names why the cron's book beta was unread.

Pure, log only. Every branch of the ordered cause check, plus: a flat book and a readable beta
say nothing, a malformed or raising input never raises, and the clause is one line with no `$`.
"""
import copy
import math

import pytest

from stock_analyzer import beta_read_cause as brc
from stock_analyzer.constants import PORTFOLIO_RISK_MIN_DAYS

pytestmark = pytest.mark.fast

_READ = {"portfolio_beta": 1.58, "fit_state": {"state": "ready"}, "beta_unpriced": None}
_BLANK = {"portfolio_beta": None, "fit_state": {"state": "ready"}, "beta_unpriced": None}
_COV = {"state": "none", "unmeasured_pct": 22.04, "max_unmeasured_pct": 20.0,
        "window_returns": 3, "min_returns": 20,
        "left_out": [{"ticker": "T1", "reason": "short_history", "weight_pct": 4.1,
                      "n_returns": 5},
                     {"ticker": "T2", "reason": "no_prices", "weight_pct": 2.0, "n_returns": 0}]}


def _why(**over):
    kw = dict(ctx_ok=True, ctx_reason=None, port_risk={"beta": None}, risk_coverage=_COV,
              spy_present=True, beta_fit_result=_BLANK)
    kw.update(over)
    return brc.why(**kw)


def _assert_clause(s):
    assert isinstance(s, str) and s and "\n" not in s and "$" not in s


# ── silent cases ──────────────────────────────────────────────────────────────
def test_a_readable_beta_says_nothing():
    assert _why(beta_fit_result=_READ, port_risk={"beta": 1.58}) is None


def test_a_zero_beta_is_a_readable_beta():
    assert _why(beta_fit_result={"portfolio_beta": 0.0}) is None


def test_a_flat_book_says_nothing():
    assert _why(ctx_ok=False, ctx_reason="no_holdings", beta_fit_result=None) is None


def test_flat_book_wins_even_with_other_inputs_present():
    assert _why(ctx_ok=True, ctx_reason="no_holdings") is None


# ── cause 1: the book couldn't be built ───────────────────────────────────────
def test_ctx_not_ok_names_the_reason():
    out = _why(ctx_ok=False, ctx_reason="empty_port_df", beta_fit_result=None)
    assert out == "the book couldn't be built (empty_port_df)"


@pytest.mark.parametrize("reason", [None, "", "   "])
def test_ctx_not_ok_without_a_reason_says_unknown_reason(reason):
    out = _why(ctx_ok=False, ctx_reason=reason, beta_fit_result=None)
    assert out == "the book couldn't be built (unknown reason)"


def test_ctx_not_ok_beats_every_later_cause():
    out = _why(ctx_ok=False, ctx_reason="db_unavailable", port_risk=None, spy_present=False,
               beta_fit_result={"portfolio_beta": None, "beta_unpriced": {"names": ["X"]}})
    assert out.startswith("the book couldn't be built")


# ── cause 2: beta_fit blanked it ──────────────────────────────────────────────
def test_unpriced_blank_names_the_shares_and_the_holdings():
    bf = {"portfolio_beta": None,
          "beta_unpriced": {"names": ["NVDA", "AMAT"], "unknown": [], "pct": 15.04,
                            "combined_pct": 18.26}}
    out = _why(beta_fit_result=bf, port_risk={"beta": 1.2})
    assert out == ("holdings without a price are 15.0% of the book (18.3% with the unmeasured "
                   "ones), over the unmeasured cap: NVDA, AMAT")


def test_unpriced_blank_tolerates_missing_fields():
    out = _why(beta_fit_result={"portfolio_beta": None, "beta_unpriced": {"names": ["NVDA"]}})
    assert out == ("holdings without a price are an unknown share of the book, over the "
                   "unmeasured cap: NVDA")


def test_unpriced_blank_with_pct_but_no_combined_omits_the_parenthesis():
    out = _why(beta_fit_result={"portfolio_beta": None,
                                "beta_unpriced": {"names": ["N"], "pct": 12.0,
                                                  "combined_pct": None}})
    assert out == "holdings without a price are 12.0% of the book, over the unmeasured cap: N"


@pytest.mark.parametrize("names", [None, [], "NVDA", 5])
def test_unpriced_blank_with_bad_names_still_a_clause(names):
    out = _why(beta_fit_result={"portfolio_beta": None,
                                "beta_unpriced": {"names": names, "pct": float("nan")}})
    _assert_clause(out)
    assert out.startswith("holdings without a price are")


def test_unpriced_blank_comes_before_the_series_causes():
    bf = {"portfolio_beta": None, "beta_unpriced": {"names": ["X"], "pct": 11.0}}
    out = _why(beta_fit_result=bf, port_risk=None, spy_present=False)
    assert out.startswith("holdings without a price")


# ── cause 3: no book return series ────────────────────────────────────────────
def test_no_port_risk_names_coverage_and_who_was_left_out():
    out = _why(port_risk=None)
    assert out == ("the book's return series couldn't be built (coverage none; unmeasured 22.0% "
                   "vs the 20.0% cap; left out: T1 short_history 4.1%, T2 no_prices 2.0%)")


def test_no_port_risk_and_no_coverage():
    out = _why(port_risk=None, risk_coverage=None)
    assert out == "the book's return series couldn't be built (no coverage could be built)"


def test_no_port_risk_with_a_sparse_coverage_dict():
    out = _why(port_risk=None, risk_coverage={})
    _assert_clause(out)
    assert "coverage unknown" in out and "left out: none" in out and "?%" in out


def test_no_port_risk_caps_the_left_out_list():
    cov = dict(_COV, left_out=[{"ticker": f"T{i}", "reason": "no_prices", "weight_pct": 1.0}
                               for i in range(9)])
    out = _why(port_risk=None, risk_coverage=cov)
    assert "T5 no_prices 1.0%" in out and "T6" not in out and "and 3 more" in out


def test_no_port_risk_tolerates_junk_left_out_rows():
    cov = dict(_COV, left_out=[None, "x", {"ticker": None, "reason": None, "weight_pct": "bad"}])
    out = _why(port_risk=None, risk_coverage=cov)
    _assert_clause(out)
    assert "? ? ?%" in out


def test_no_port_risk_with_a_non_dict_coverage():
    out = _why(port_risk=None, risk_coverage=["bad"])
    assert out == "the book's return series couldn't be built (no coverage could be built)"


# ── cause 4: no SPY history ───────────────────────────────────────────────────
def test_spy_missing():
    assert _why(spy_present=False) == "the S&P 500 6-month history couldn't be read"


# ── cause 5: too few overlapping returns ──────────────────────────────────────
def test_beta_none_with_spy_present_names_the_return_counts():
    out = _why(port_risk={"beta": None})
    assert out == ("the book has 3 returns, but fewer than 20 overlapped the S&P 500, or the "
                   "market had no variance")


def test_the_overlap_wording_does_not_present_window_returns_as_the_overlap():
    out = _why(port_risk={"beta": None})
    assert "overlapping the S&P 500 (" not in out and "of 20 needed" not in out


def test_too_few_returns_without_coverage_says_unknown_counts():
    out = _why(risk_coverage=None)
    assert out == ("the book has ? returns, but fewer than ? overlapped the S&P 500, or the "
                   "market had no variance")


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), True, "x"])
def test_an_unreadable_port_risk_beta_counts_as_none(bad):
    out = _why(port_risk={"beta": bad})
    assert out.startswith("the book has ")


# ── item 4: a read book beta the unpriced-share check lost ────────────────────
def test_a_readable_port_risk_beta_that_beta_fit_lost_names_the_unpriced_share_check():
    assert _why(port_risk={"beta": 1.4}) == (
        "the book beta read 1.40 but the unpriced-share check failed")


def test_an_empty_beta_unpriced_dict_is_the_only_unknown_cause_left():
    bf = {"portfolio_beta": None, "beta_unpriced": {}}
    assert _why(port_risk={"beta": 1.4}, beta_fit_result=bf) == "an unknown cause"


def test_a_non_dict_port_risk_is_few_returns_not_a_crash():
    out = _why(port_risk="weird")
    _assert_clause(out)


# ── item 1: late starters and the kept-day count ──────────────────────────────
def test_late_start_names_the_starter_and_the_day_count():
    cov = {"state": "unmeasured", "unmeasured_pct": 11.2, "max_unmeasured_pct": 10.0,
           "left_out": [], "averaged_over": 85,
           "late_detail": [{"ticker": "ANT", "weight_pct": 12.6, "n_returns": 45,
                            "missing_returns": 40}]}
    out = _why(port_risk=None, risk_coverage=cov)
    assert out == ("the book's return series couldn't be built (coverage unmeasured; unmeasured "
                   "11.2% vs the 10.0% cap; late start: ANT 12.6% (missing 40 returns); "
                   "averaged over 85 days)")
    assert "left out: none" not in out


def test_late_start_singular_and_cap():
    late = [{"ticker": f"L{i}", "weight_pct": 1.0, "missing_returns": 1 if i == 0 else 2}
            for i in range(8)]
    out = _why(port_risk=None, risk_coverage={"state": "unmeasured", "late_detail": late})
    assert "L0 1.0% (missing 1 return)" in out and "L1 1.0% (missing 2 returns)" in out
    assert "L5" in out and "L6" not in out and "and 2 more" in out


def test_few_kept_days_says_only_n_usable_days_from_the_constant():
    cov = {"state": "unmeasured", "unmeasured_pct": 3.0, "max_unmeasured_pct": 10.0,
           "left_out": [], "late_detail": [], "averaged_over": PORTFOLIO_RISK_MIN_DAYS - 1}
    out = _why(port_risk=None, risk_coverage=cov)
    assert (f"only {PORTFOLIO_RISK_MIN_DAYS - 1} usable days, {PORTFOLIO_RISK_MIN_DAYS} needed"
            in out)
    assert "left out: none" not in out and "averaged over" not in out


def test_kept_days_at_the_minimum_read_as_averaged_over():
    cov = {"state": "unmeasured", "left_out": [], "averaged_over": PORTFOLIO_RISK_MIN_DAYS}
    out = _why(port_risk=None, risk_coverage=cov)
    assert f"averaged over {PORTFOLIO_RISK_MIN_DAYS} days" in out and "only" not in out


def test_zero_averaged_over_is_not_reported_as_a_day_count():
    cov = {"state": "unmeasured", "left_out": [], "averaged_over": 0}
    out = _why(port_risk=None, risk_coverage=cov)
    assert "usable days" not in out and "averaged over" not in out and "left out: none" in out


def test_left_out_and_late_start_and_days_all_appear_in_order():
    cov = dict(_COV, averaged_over=85,
               late_detail=[{"ticker": "ANT", "weight_pct": 12.6, "missing_returns": 40}])
    out = _why(port_risk=None, risk_coverage=cov)
    assert out.index("left out:") < out.index("late start:") < out.index("averaged over 85 days")


def test_junk_late_detail_never_raises():
    cov = {"state": "x", "late_detail": [None, "x", {"ticker": None, "weight_pct": "bad",
                                                      "missing_returns": "bad"}],
           "averaged_over": "bad"}
    out = _why(port_risk=None, risk_coverage=cov)
    _assert_clause(out)
    assert "? ?% (missing ? returns)" in out


# ── item 3: an empty SPY frame is an unread history ───────────────────────────
def test_spy_read_none_empty_and_populated():
    import pandas as pd
    assert brc.spy_read(None) is False
    assert brc.spy_read(pd.DataFrame()) is False
    assert brc.spy_read(pd.DataFrame({"Close": [1.0, 2.0]})) is True
    assert brc.spy_read(object()) is True


def test_spy_read_never_raises():
    class _Bad:
        @property
        def empty(self):
            raise RuntimeError("boom")
    assert brc.spy_read(_Bad()) is False


def test_an_empty_spy_frame_reads_as_the_spy_cause():
    import pandas as pd
    out = _why(spy_present=brc.spy_read(pd.DataFrame()))
    assert out == "the S&P 500 6-month history couldn't be read"


# ── malformed / raising inputs ────────────────────────────────────────────────
@pytest.mark.parametrize("bf", [None, "x", 5, [], {"portfolio_beta": "junk"},
                                {"portfolio_beta": float("nan")}])
def test_malformed_beta_fit_result_reads_as_unread_and_never_raises(bf):
    out = _why(beta_fit_result=bf)
    _assert_clause(out)


class _Boom:
    def __bool__(self):
        raise RuntimeError("boom")

    def get(self, *_a, **_k):
        raise RuntimeError("boom")


class _BoomStr:
    def __str__(self):
        raise RuntimeError("boom")

    __repr__ = __str__


def test_a_raising_input_gives_the_failed_check_clause():
    out = brc.why(ctx_ok=_Boom(), ctx_reason=None, port_risk=None, risk_coverage=None,
                  spy_present=True, beta_fit_result=_BLANK)
    assert out == "an unknown cause (the cause check failed)"


def test_a_raising_reason_gives_the_failed_check_clause():
    out = brc.why(ctx_ok=False, ctx_reason=_BoomStr(), port_risk=None, risk_coverage=None,
                  spy_present=False, beta_fit_result=None)
    assert out == "an unknown cause (the cause check failed)"


def test_a_raising_coverage_gives_the_failed_check_clause():
    cov = {"state": _BoomStr()}
    out = _why(port_risk=None, risk_coverage=cov)
    assert out == "an unknown cause (the cause check failed)"


# ── shape ─────────────────────────────────────────────────────────────────────
def test_the_dollar_sign_is_stripped_and_the_clause_is_one_line():
    bf = {"portfolio_beta": None, "beta_unpriced": {"names": ["A$B\nC"], "pct": 1.0}}
    _assert_clause(_why(beta_fit_result=bf))
    _assert_clause(_why(ctx_ok=False, ctx_reason="re$a\nson", beta_fit_result=None))
    _assert_clause(_why(port_risk=None, risk_coverage=dict(_COV, state="a$\nb")))


def test_every_branch_is_one_plain_line_with_no_dollar():
    outs = [
        _why(ctx_ok=False, ctx_reason="x", beta_fit_result=None),
        _why(beta_fit_result={"portfolio_beta": None, "beta_unpriced": {"names": ["N"]}}),
        _why(port_risk=None), _why(port_risk=None, risk_coverage=None),
        _why(spy_present=False), _why(), _why(port_risk={"beta": 1.1}),
    ]
    assert len(set(outs)) == len(outs)
    for o in outs:
        _assert_clause(o)


def test_inputs_are_never_mutated():
    bf = copy.deepcopy(_BLANK)
    bf["beta_unpriced"] = {"names": ["N"], "pct": 12.0, "combined_pct": 14.0}
    cov, risk = copy.deepcopy(_COV), {"beta": None}
    snap = copy.deepcopy((bf, cov, risk))
    for pr in (risk, None):
        brc.why(ctx_ok=True, ctx_reason=None, port_risk=pr, risk_coverage=cov,
                spy_present=True, beta_fit_result=bf)
    assert (bf, cov, risk) == snap


def test_nan_numbers_never_print_as_nan():
    cov = dict(_COV, unmeasured_pct=float("nan"), max_unmeasured_pct=math.inf)
    out = _why(port_risk=None, risk_coverage=cov)
    assert "nan" not in out.lower() and "inf" not in out.lower()

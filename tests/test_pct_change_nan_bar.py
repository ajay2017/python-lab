"""CiRiskWindowStack: a NaN close (e.g. a final intraday bar with no close yet)
must not become a fake 0.0 return.

pandas 2.x (production / CI, 2.3.3) defaults `pct_change()` to
fill_method="pad", which forward-fills the NaN and counts a zero return;
pandas 3 (dev laptop) does not fill. Every risk-stat call site passes
`fill_method=None`, so the result on a frame whose last bar is NaN must equal
the result on the same frame without that bar, on either pandas version.
"""
import numpy as np
import pandas as pd
import pytest

from stock_analyzer import risk
from stock_analyzer.constants import BETA_MIN_RETURNS

pytestmark = pytest.mark.fast

_N = BETA_MIN_RETURNS + 40


def _frames():
    rng = np.random.default_rng(7)
    idx = pd.bdate_range("2026-01-02", periods=_N)
    mkt = pd.DataFrame({"Close": 100 * np.cumprod(1 + rng.normal(0.0005, 0.01, _N))}, index=idx)
    stk = pd.DataFrame({"Close": 50 * np.cumprod(1 + rng.normal(0.0008, 0.02, _N))}, index=idx)
    return stk, mkt


def _with_nan_last(df):
    out = df.copy()
    out.iloc[-1, out.columns.get_loc("Close")] = np.nan
    return out


def test_beta_vs_market_ignores_trailing_nan_bar():
    stk, mkt = _frames()
    assert risk.beta_vs_market(_with_nan_last(stk), mkt) is not None
    assert risk.beta_vs_market(_with_nan_last(stk), mkt) == risk.beta_vs_market(stk.iloc[:-1], mkt)


def test_beta_vs_market_ignores_trailing_nan_bar_on_market_side():
    stk, mkt = _frames()
    assert risk.beta_vs_market(stk, _with_nan_last(mkt)) == risk.beta_vs_market(stk, mkt.iloc[:-1])


def test_pearson_corr_vs_benchmark_ignores_trailing_nan_bar():
    stk, bench = _frames()
    got = risk.pearson_corr_vs_benchmark(_with_nan_last(stk), bench)
    assert got is not None
    assert got == risk.pearson_corr_vs_benchmark(stk.iloc[:-1], bench)


@pytest.mark.parametrize("fn", [risk.sharpe_ratio, risk.sortino_ratio, risk.var_95_daily])
def test_volatility_helpers_ignore_trailing_nan_bar(fn):
    stk, _ = _frames()
    assert fn(_with_nan_last(stk)) == fn(stk.iloc[:-1])


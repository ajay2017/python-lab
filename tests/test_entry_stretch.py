"""entry-timing C0: the pure stretch measure (docs/plans/entry-timing.md).

stretch = (price - SMA20) / ATR14, both read from COMPLETED daily bars (bars dated
before `as_of`). Synthetic frames only. Close 100, High 101, Low 99 on every bar
gives SMA20 = 100 and ATR14 = 2 exactly, so price 106 is stretch 3.0.
"""
from __future__ import annotations

import math
from datetime import date, timedelta

import pandas as pd

from stock_analyzer import entry_stretch as es


def _frame(n_completed: int, *, close=100.0, high=101.0, low=99.0, extra_bar=None, tz=None):
    """n_completed flat business-day bars, then (optionally) one bar dated as_of.
    Returns (df, as_of)."""
    idx = pd.bdate_range("2026-01-05", periods=n_completed + 1)
    as_of = idx[-1].date()
    rows = [{"Open": close, "High": high, "Low": low, "Close": close}] * n_completed
    last = extra_bar or {"Open": close, "High": high, "Low": low, "Close": close}
    df = pd.DataFrame(rows + [last], index=idx)
    if tz:
        df.index = df.index.tz_localize(tz)
    return df, as_of


# -- the measure ----------------------------------------------------------------

def test_stretch_value_on_the_flat_frame():
    df, as_of = _frame(30)
    assert es.stretch_atr(df, as_of, 106.0) == 3.0
    assert math.isclose(es.stretch_atr(df, as_of, 100.0), 0.0, abs_tol=1e-12)
    assert es.stretch_atr(df, as_of, 94.0) == -3.0


def test_boundary_exactly_at_threshold_is_clear_just_above_is_hold():
    df, as_of = _frame(30)
    at = es.stretch_atr(df, as_of, 106.0)
    assert es.stretch_verdict(at, 3.0) == "clear"
    above = es.stretch_atr(df, as_of, 106.01)
    assert es.stretch_verdict(above, 3.0) == "hold"
    assert es.stretch_verdict(es.stretch_atr(df, as_of, 105.99), 3.0) == "clear"


def test_fewer_than_20_completed_bars_is_unread():
    df, as_of = _frame(19)
    assert es.stretch_atr(df, as_of, 106.0) is None
    df, as_of = _frame(20)
    assert es.stretch_atr(df, as_of, 106.0) == 3.0


def test_atr_zero_is_unread():
    df, as_of = _frame(30, high=100.0, low=100.0)   # no range at all: ATR 0
    assert es.stretch_atr(df, as_of, 106.0) is None


def test_bad_price_is_unread():
    df, as_of = _frame(30)
    for bad in (float("nan"), float("inf"), -1.0, 0.0, None, "abc", True):
        assert es.stretch_atr(df, as_of, bad) is None, bad


def test_as_of_day_bar_is_excluded():
    # a huge bar dated as_of must not change the result (today's bar is never completed)
    flat, as_of = _frame(30)
    huge, as_of2 = _frame(30, extra_bar={"Open": 900.0, "High": 1000.0, "Low": 10.0, "Close": 900.0})
    assert as_of == as_of2
    assert es.stretch_atr(huge, as_of, 106.0) == es.stretch_atr(flat, as_of, 106.0) == 3.0


def test_nan_close_rows_do_not_count_as_bars():
    df, as_of = _frame(20)
    df.iloc[5, df.columns.get_loc("Close")] = float("nan")   # 19 usable bars left
    assert es.stretch_atr(df, as_of, 106.0) is None


def test_tz_aware_index_works():
    df, as_of = _frame(30, tz="America/New_York")
    assert es.stretch_atr(df, as_of, 106.0) == 3.0


def test_never_raises_on_junk_input():
    df, as_of = _frame(30)
    assert es.stretch_atr(None, as_of, 106.0) is None
    assert es.stretch_atr(pd.DataFrame(), as_of, 106.0) is None
    assert es.stretch_atr(df[["Close"]], as_of, 106.0) is None   # no High / Low
    assert es.stretch_atr(df, None, 106.0) is None
    assert es.stretch_atr("not a frame", as_of, 106.0) is None


# -- the verdict ----------------------------------------------------------------

def test_verdict_unread_for_none_and_non_finite():
    assert es.stretch_verdict(None, 3.0) == "unread"
    assert es.stretch_verdict(float("nan"), 3.0) == "unread"
    assert es.stretch_verdict(float("inf"), 3.0) == "unread"
    assert es.stretch_verdict("x", 3.0) == "unread"


def test_verdict_strictly_above_holds():
    assert es.stretch_verdict(3.5, 3.5) == "clear"
    assert es.stretch_verdict(3.51, 3.5) == "hold"
    assert es.stretch_verdict(-9.0, 3.5) == "clear"


def test_as_of_is_a_date_not_a_timestamp_requirement():
    df, as_of = _frame(30)
    assert isinstance(as_of, date)
    assert es.stretch_atr(df, as_of + timedelta(days=0), 106.0) == 3.0

"""HistoryHoleInvisible (owner 2026-12-23, option F): a trading day missing from the
middle of a price history (Yahoo dropped 2026-12-22 market-wide) must never let the
held stop come out HIGHER than it would with that day present, and a result held at a
gap must never be stored. The trailing candidates of the first
HELD_STOP_GAP_SHADOW_BARS completed bars after a missing session are not eligible;
the result is "partial" while the last bar is inside that shadow."""
from datetime import date

import numpy as np
import pandas as pd
import pytest

from stock_analyzer import constants as C
from stock_analyzer import data
from stock_analyzer import held_stop as hs
from stock_analyzer import history_holes as hh

N = 30
M = pd.Timestamp("2026-12-22")
P = dict(initial_mult=2.0, trail_mult=3.0, trail_start=None,
         ratchet_levels=C.STOP_RATCHET_LEVELS, warmup_bars=60, min_bars=15,
         fill_tol_pct=2.0)


def _sessions(start, end):
    return pd.DatetimeIndex([d for d in pd.date_range(start, end)
                             if data.is_trading_day(d.date())])


def _idx(*days):
    return pd.DatetimeIndex([pd.Timestamp(d) for d in days])


# ── constant + calendar ───────────────────────────────────────────────────────
def test_constant_value_and_documented():
    assert C.HELD_STOP_GAP_SHADOW_BARS == 30
    arch = open("docs/architecture.md", encoding="utf-8").read()
    assert "`HELD_STOP_GAP_SHADOW_BARS` | 30 |" in arch


def test_shadow_constant_is_not_in_policy_sig():
    # adding it would invalidate every saved floor / carry row on deploy
    from stock_analyzer import held_stop_floor as hf
    assert "shadow" not in hf.policy_sig().lower()
    assert hf.policy_sig() == (
        "v1;atr=2.0;trail=3.0;start=2026-10-30;warmup=60;minbars=15;filltol=2.0;"
        "sharestol=0.0001;ratchet=((75, 0.4, 'Protect 40% gain'), (50, 0.25, "
        "'Protect 25% gain'), (25, 0.1, 'Protect 10% gain'), (10, 0.02, "
        "'Breakeven guard'));atrlen=14")


def test_calendar_span_comes_from_the_holiday_list():
    lo, hi = hh.calendar_span()
    assert lo == date(min(d.year for d in map(_as_date, C.NYSE_HOLIDAYS)), 1, 1)
    assert hi == date(C.MARKET_CALENDAR_LAST_YEAR, 12, 31)


def _as_date(x):
    return x if isinstance(x, date) else date.fromisoformat(str(x))


# ── missing_sessions ──────────────────────────────────────────────────────────
def test_the_real_12_23_shape():
    idx = _idx("2026-12-17", "2026-12-18", "2026-12-21", "2026-12-23")
    assert hh.missing_sessions(idx) == (date(2026, 12, 22),)


def test_weekends_and_holidays_are_not_gaps():
    # Thanksgiving Thu 11-26 and Christmas Fri 12-25 absent, weekends absent
    full = _sessions("2026-11-20", "2026-12-31")
    assert date(2026, 11, 26) not in [d.date() for d in full]
    assert hh.missing_sessions(full) == ()


@pytest.mark.parametrize("present, gaps", [(True, ()), (False, (date(2026, 12, 24),))])
def test_the_half_day_counts_as_a_session(present, gaps):
    idx = _sessions("2026-12-21", "2026-12-29")
    if not present:
        idx = idx[idx != pd.Timestamp("2026-12-24")]
    assert hh.missing_sessions(idx) == gaps


def test_days_before_the_first_bar_are_not_gaps():
    # a listing that starts mid-month: nothing before its first bar is "missing"
    assert hh.missing_sessions(_sessions("2026-12-15", "2026-12-23")) == ()


def test_days_outside_the_calendar_are_never_gaps():
    lo, _hi = hh.calendar_span()
    before = pd.Timestamp(lo) - pd.Timedelta(days=10)
    idx = pd.DatetimeIndex([before, pd.Timestamp(lo) + pd.Timedelta(days=5)])
    gaps = hh.missing_sessions(idx)
    assert all(g >= lo for g in gaps)


def test_a_nan_close_row_is_a_gap_once_completed_bars_drops_it():
    idx = _sessions("2026-12-14", "2026-12-23")
    df = pd.DataFrame({"Open": 1.0, "High": 1.0, "Low": 1.0, "Close": 1.0}, index=idx)
    df.loc[M, "Close"] = np.nan
    bars = hs.completed_bars(df, date(2026, 12, 24))
    assert hh.missing_sessions(bars.index) == (date(2026, 12, 22),)


def test_a_bar_dated_on_a_holiday_is_ignored():
    idx = _idx("2026-12-23", "2026-12-24", "2026-12-25", "2026-12-28")
    assert hh.missing_sessions(idx) == ()


def test_tz_aware_index():
    idx = _idx("2026-12-18", "2026-12-21", "2026-12-23").tz_localize("America/New_York")
    assert hh.missing_sessions(idx) == (date(2026, 12, 22),)


def test_empty_and_single_bar():
    assert hh.missing_sessions(pd.DatetimeIndex([])) == ()
    assert hh.missing_sessions(_idx("2026-12-23")) == ()


# ── shadow_mask / live_gap ────────────────────────────────────────────────────
def test_shadow_covers_the_first_n_bars_after_the_gap():
    idx = _sessions("2026-12-01", "2027-03-31")
    idx = idx[idx != M]
    gaps = hh.missing_sessions(idx)
    mask = hh.shadow_mask(idx, gaps, 3)
    after = [i for i, ts in enumerate(idx) if ts > M]
    assert mask.dtype == bool and len(mask) == len(idx)
    assert [bool(mask[i]) for i in after[:4]] == [True, True, True, False]
    assert not mask[[i for i, ts in enumerate(idx) if ts < M]].any()
    assert int(mask.sum()) == 3


def test_live_gap_only_while_the_last_bar_is_inside_the_shadow():
    idx = _sessions("2026-12-01", "2027-03-31")
    idx = idx[idx != M]
    after = [ts for ts in idx if ts > M]
    upto = lambda ts: idx[idx <= ts]
    assert hh.live_gap(upto(after[0]), 3)
    assert hh.live_gap(upto(after[2]), 3)
    assert not hh.live_gap(upto(after[3]), 3)
    assert not hh.live_gap(_sessions("2026-12-01", "2026-12-23"), 3)   # no gap at all


# ── the stop rule ─────────────────────────────────────────────────────────────
def _trend(end="2026-12-31", wide_m=True, high_close_m=False):
    idx = _sessions("2026-01-02", end)
    close = 100 * np.exp(np.cumsum(np.full(len(idx), 0.002)))
    df = pd.DataFrame({"Open": close, "High": close * 1.005, "Low": close * 0.995,
                       "Close": close}, index=idx)
    i = idx.get_loc(M)
    if wide_m:                                  # the missing day is the wide-range day
        df.loc[M, "High"] = close[i] * 1.20
        df.loc[M, "Low"] = close[i] * 0.80
    if high_close_m:                            # the missing day is the high close
        df.loc[M, ["Close", "High"]] = close[i] * 1.15
    return df


def _ep(df):
    return {"status": "ok", "start": date(2026, 8, 3), "split_ratio": 1.0, "reason": "",
            "first_buy_price": float(df.loc["2026-08-03", "Close"])}


def _run(df, as_of, avg, n=N):
    return hs.compute_held_stop(df, _ep(df), avg, as_of, gap_shadow_bars=n, **P)


@pytest.mark.parametrize("as_of", [date(2026, 12, 24), date(2026, 12, 28)])
def test_wide_missing_day_never_raises_the_stop(as_of):
    df = _trend()
    avg = float(df["Close"].iloc[-1]) * 2              # no profit-lock rung
    full = _run(df, as_of, avg)
    assert full["basis"] == "full" and full["history_gaps"] == ()
    unguarded = _run(df.drop(M), as_of, avg, n=0)
    assert unguarded["stop"] > full["stop"]            # the test bites: the bug exists
    guarded = _run(df.drop(M), as_of, avg)
    assert guarded["stop"] <= full["stop"]
    assert guarded["basis"] == "partial"
    assert guarded["gap_held"] is True
    assert guarded["history_gaps"] == (date(2026, 12, 22),)
    assert "2026-12-22" in guarded["reason"]


def test_missing_day_as_the_high_close_never_raises_the_stop():
    df = _trend(wide_m=False, high_close_m=True)
    as_of = date(2026, 12, 28)
    avg = float(df["Close"].iloc[0])                   # profit-lock rungs in play
    full = _run(df, as_of, avg)
    guarded = _run(df.drop(M), as_of, avg)
    assert guarded["stop"] <= full["stop"]
    assert guarded["gap_held"] is True and "2026-12-22" in guarded["reason"]


def test_sessions_left_and_the_shadow_boundary():
    df = _trend(end="2027-03-31").drop(M)
    avg = float(df["Close"].iloc[-1]) * 2
    after = [ts for ts in df.index if ts > M]
    nxt = lambda ts: df.index[df.index > ts][0].date()  # as_of: the session after ts
    first = _run(df, nxt(after[0]), avg)
    assert first["gap_held"] and first["gap_sessions_left"] == N
    last_in = _run(df, nxt(after[N - 1]), avg)
    assert last_in["basis"] == "partial" and last_in["gap_sessions_left"] == 1
    out = _run(df, nxt(after[N]), avg)
    assert out["basis"] == "full" and out["gap_held"] is False
    assert out["gap_sessions_left"] is None
    assert out["history_gaps"] == (date(2026, 12, 22),)   # still named
    # past the shadow the shadow candidates stay excluded: never above the unguarded rule
    assert out["stop"] <= _run(df, nxt(after[N]), avg, n=0)["stop"]


def test_a_gap_whose_shadow_ends_before_the_episode_is_full():
    df = _trend(end="2027-03-31").drop(M)
    after = [ts for ts in df.index if ts > M]
    start = after[N + 5].date()
    e = {"status": "ok", "start": start, "split_ratio": 1.0, "reason": "",
         "first_buy_price": float(df.loc[pd.Timestamp(start), "Close"])}
    as_of = df.index[-1].date()
    r = hs.compute_held_stop(df, e, float(df["Close"].iloc[-1]) * 2, as_of,
                             gap_shadow_bars=N, **P)
    assert r["gap_held"] is False and r["basis"] == "full"


def test_no_gap_fields_on_a_clean_history_and_none_when_not_computed():
    df = _trend()
    r = _run(df, date(2026, 12, 28), float(df["Close"].iloc[-1]) * 2)
    assert r["history_gaps"] == () and r["gap_held"] is False and r["gap_sessions_left"] is None
    short = hs.compute_held_stop(df.iloc[:5], _ep(df), 100.0, date(2026, 1, 12),
                                 gap_shadow_bars=N, **P)
    assert short["basis"] == "unavailable" and short["history_gaps"] is None


def test_prior_session_result_with_a_gap_is_marked_held():
    df = _trend().drop(M)
    bad = {"status": "mismatch", "reason": "shares differ"}
    r = hs.compute_held_stop(df, bad, 100.0, date(2026, 12, 24), gap_shadow_bars=N, **P)
    assert r["basis"] == "prior_session"
    assert r["gap_held"] is True and r["history_gaps"] == (date(2026, 12, 22),)


# ── the carry's window term skips the shadow (load-bearing: F turns the carry on) ──
def test_carry_window_term_never_picks_a_session_inside_the_shadow():
    from stock_analyzer import held_stop_carry as hc
    df = _trend()
    gapped = hs.completed_bars(df.drop(M), date(2026, 12, 24))
    best = hc._window_term(gapped, date(2026, 12, 18), 3.0)
    assert best is None or best[1] < date(2026, 12, 22)
    # the skipped 12-23 session's own term is higher than what was kept (the skip matters)
    atr = hs._atr_series(gapped["High"], gapped["Low"], gapped["Close"], hs._ATR_LENGTH)
    v23 = round(float(gapped["Close"].iloc[-1]) - 3.0 * float(atr.iloc[-1]), 2)
    assert best is None or v23 > best[0]
    # a window that starts after the gap holds nothing while the shadow lasts
    assert hc._window_term(gapped, date(2026, 12, 21), 3.0) is None

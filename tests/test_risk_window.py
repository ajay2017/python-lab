"""risk_window.book_returns / coverage_note (RiskListwiseYoung, C1: unwired).

Plan: docs/plans/risk-young-holding.md. The module is pure, so every case here
is a frame shape; none of it needs the app or a clock.
"""
import numpy as np
import pandas as pd
import pytest

from stock_analyzer import market_time
from stock_analyzer import risk
from stock_analyzer.constants import (
    BETA_MIN_RETURNS,
    PORTFOLIO_RISK_MIN_DAYS,
    PORTFOLIO_RISK_UNMEASURED_MAX_PCT,
)
from stock_analyzer.risk_window import (
    _SHARE_EPS,
    _book_weights,
    _coverage,
    book_returns,
    classify_holdings,
    coverage_note,
)

pytestmark = pytest.mark.fast

N_BOOK = 126   # closes -> 125 returns


# ── fixtures / helpers ───────────────────────────────────────────────────────
def _sessions(n, end="2026-11-20"):
    return pd.bdate_range(end=end, periods=n)


def _closes(n, seed, end="2026-11-20", drift=0.0005):
    rng = np.random.default_rng(seed)
    r = rng.normal(drift, 0.012, n)
    return 100.0 * np.cumprod(1 + r), _sessions(n, end)


def _frame(n, seed, end="2026-11-20"):
    vals, idx = _closes(n, seed, end)
    return pd.DataFrame({"Close": vals, "High": vals + 1, "Low": vals - 1}, index=idx)


def _port(rows):
    return pd.DataFrame(
        [{"Ticker": t, "Sector": "X", "Weight (%)": w} for t, w in rows]
    )


def _held(**frames):
    return {t: {"df": df} for t, df in frames.items()}


def _old_listwise(port_df, held_data):
    """risk.compute_portfolio_risk_metrics' port_returns, copied verbatim
    (risk.py ~521-556 at the time C1 was written)."""
    series = {}
    for ticker, data in held_data.items():
        hist = data.get("df") if data.get("df") is not None else data.get("history")
        if hist is not None and not hist.empty and "Close" in hist.columns:
            closes = hist["Close"].dropna().copy()
            if closes.index.tz is not None:
                closes.index = closes.index.tz_localize(None)
            if len(closes) >= 10:
                series[ticker] = closes
    prices = pd.DataFrame(series).ffill().dropna()
    daily_returns = prices.pct_change().dropna()
    weights = {}
    for _, row in port_df.iterrows():
        t = row["Ticker"]
        if t in daily_returns.columns:
            weights[t] = float(row["Weight (%)"]) / 100.0
    total_w = sum(weights.values())
    weights = {t: w / total_w for t, w in weights.items()}
    port_returns = pd.Series(0.0, index=daily_returns.index)
    for t, w in weights.items():
        port_returns += daily_returns[t] * w
    return port_returns


def _book_with_young(n_young, young_pct, seed=7):
    """A 126-close book (AAA, BBB) plus a young name with n_young closes."""
    big = 100.0 - young_pct
    port = _port([("AAA", big * 0.6), ("BBB", big * 0.4), ("YNG", young_pct)])
    held = _held(AAA=_frame(N_BOOK, 1), BBB=_frame(N_BOOK, 2), YNG=_frame(n_young, seed))
    return port, held


def _left_out(cov):
    return {x["ticker"]: x for x in cov["left_out"]}


# ── young vs counted at exactly the beta day ─────────────────────────────────
def test_19_returns_is_young_20_returns_is_counted():
    port, held = _book_with_young(20, 5.0)       # 20 closes = 19 returns
    s, cov = book_returns(port, held)
    assert s is not None
    lo = _left_out(cov)
    assert "YNG" in lo and lo["YNG"]["reason"] == "short_history"
    assert lo["YNG"]["n_returns"] == 19
    assert cov["state"] == "partial"

    port, held = _book_with_young(21, 5.0)       # 21 closes = 20 returns
    s, cov = book_returns(port, held)
    assert "YNG" not in _left_out(cov)
    assert cov["late_start"] == ["YNG"]


@pytest.mark.parametrize("trailing_nan_bar", [False, True])
def test_counted_day_equals_first_day_beta_vs_market_is_non_none(trailing_nan_bar):
    spy = _frame(N_BOOK, 99)
    for n_closes in range(18, 25):
        young = _frame(n_closes, 5)
        if trailing_nan_bar:
            # A final bar with no close yet (intraday): dropped everywhere.
            nxt = young.index[-1] + pd.offsets.BDay(1)
            young.loc[nxt] = [np.nan, np.nan, np.nan]
            spy.loc[nxt] = [np.nan, np.nan, np.nan]
        port = _port([("AAA", 60.0), ("BBB", 35.0), ("YNG", 5.0)])
        held = _held(AAA=_frame(N_BOOK, 1), BBB=_frame(N_BOOK, 2), YNG=young)
        _, cov = book_returns(port, held)
        counted = "YNG" not in _left_out(cov)
        beta = risk.beta_vs_market(young, spy)
        assert counted == (beta is not None), (n_closes, trailing_nan_bar)
        spy = spy.iloc[:N_BOOK]


# ── the window never shrinks for a holding at or under the cap ───────────────
def test_young_name_under_cap_never_shortens_the_window():
    lengths = set()
    for n in range(1, 31):
        port, held = _book_with_young(n, 5.0)
        s, cov = book_returns(port, held)
        assert s is not None, n
        lengths.add(len(s))
        assert cov["window_returns"] == len(s)
    assert lengths == {N_BOOK - 1}


def test_share_exactly_at_cap_is_partial_and_above_cap_is_none():
    cap = PORTFOLIO_RISK_UNMEASURED_MAX_PCT
    port, held = _book_with_young(10, cap)
    s, cov = book_returns(port, held)
    assert s is not None and cov["state"] == "partial"
    assert len(s) == N_BOOK - 1

    port, held = _book_with_young(10, cap + 0.01)
    s, cov = book_returns(port, held)
    assert s is None and cov["state"] == "unmeasured"
    assert _left_out(cov)["YNG"]["reason"] == "short_history"


def test_float_sum_at_the_cap_still_counts_as_at_the_cap():
    # 6.1 + 3.9 is 10.000000000000002 in floats; the cap is inclusive.
    port = _port([("AAA", 54.0), ("BBB", 36.0), ("Y1", 6.1), ("Y2", 3.9)])
    held = _held(AAA=_frame(N_BOOK, 1), BBB=_frame(N_BOOK, 2),
                 Y1=_frame(5, 3), Y2=_frame(8, 4))
    s, cov = book_returns(port, held)
    assert s is not None and cov["state"] == "partial"


def test_several_young_names_add_against_the_cap():
    port = _port([("AAA", 54.0), ("BBB", 36.0), ("Y1", 5.0), ("Y2", 5.0)])
    held = _held(AAA=_frame(N_BOOK, 1), BBB=_frame(N_BOOK, 2),
                 Y1=_frame(5, 3), Y2=_frame(8, 4))
    s, cov = book_returns(port, held)
    assert s is not None and len(cov["left_out"]) == 2
    assert cov["left_out_weight_pct"] == pytest.approx(10.0)

    port = _port([("AAA", 54.0), ("BBB", 34.0), ("Y1", 6.0), ("Y2", 6.0)])
    s, cov = book_returns(port, held)
    assert s is None and cov["state"] == "unmeasured"
    assert {x["ticker"] for x in cov["left_out"]} == {"Y1", "Y2"}
    assert cov["left_out_weight_pct"] == pytest.approx(12.0)


def test_only_young_book_is_none_and_lists_every_name():
    port = _port([("Y1", 60.0), ("Y2", 40.0)])
    held = _held(Y1=_frame(8, 3), Y2=_frame(12, 4))
    s, cov = book_returns(port, held)
    assert s is None
    assert cov["state"] == "unmeasured"
    assert {x["ticker"] for x in cov["left_out"]} == {"Y1", "Y2"}
    assert cov["window_returns"] == 0


# ── no-op for normal books ───────────────────────────────────────────────────
def test_no_young_names_equals_the_old_listwise_series_exactly():
    port = _port([("AAA", 50.0), ("BBB", 30.0), ("CCC", 20.0)])
    held = _held(AAA=_frame(N_BOOK, 1), BBB=_frame(N_BOOK, 2), CCC=_frame(N_BOOK, 3))
    s, cov = book_returns(port, held)
    assert cov["state"] == "full" and cov["left_out"] == []
    assert coverage_note(cov) is None
    expected = _old_listwise(port, held)
    pd.testing.assert_series_equal(s, expected, check_exact=True, check_freq=False)


def test_no_op_holds_with_unnormalised_weights_and_a_trailing_bar_gap():
    # Weights that do not sum to 100, and one name missing the last session
    # (forward-filled to a zero return, as the old builder did).
    port = _port([("AAA", 40.0), ("BBB", 25.0)])
    bbb = _frame(N_BOOK, 2).iloc[:-1]
    held = _held(AAA=_frame(N_BOOK, 1), BBB=bbb)
    s, cov = book_returns(port, held)
    assert cov["state"] == "full"
    pd.testing.assert_series_equal(
        s, _old_listwise(port, held), check_exact=True, check_freq=False
    )


def test_counted_late_starter_above_cap_is_unmeasured_not_a_shrunk_window():
    # YoungWindowShrink: a counted holding above the cap that is not trading yet on
    # most of the window used to drop those days (window 29, state "full", no
    # note). Now the long window is kept and the share is judged on average:
    # 15% x 96 missing days / 125 kept days = 11.52% > cap -> None, disclosed.
    port = _port([("AAA", 51.0), ("BBB", 34.0), ("LATE", 15.0)])
    held = _held(AAA=_frame(N_BOOK, 1), BBB=_frame(N_BOOK, 2), LATE=_frame(30, 5))
    s, cov = book_returns(port, held)
    assert s is None
    assert cov["state"] == "unmeasured"
    assert cov["late_start"] == ["LATE"]
    assert cov["unmeasured_pct"] == pytest.approx(15.0 * 96 / 125)
    assert cov["averaged_over"] == 125
    assert cov["window_returns"] == 0

    # 43 closes: 15% x 83 / 125 = 9.96% <= cap -> the long window, disclosed.
    held = _held(AAA=_frame(N_BOOK, 1), BBB=_frame(N_BOOK, 2), LATE=_frame(43, 5))
    s, cov = book_returns(port, held)
    assert s is not None and len(s) == 125
    assert cov["state"] == "partial" and cov["late_start"] == ["LATE"]
    assert cov["unmeasured_pct"] == pytest.approx(15.0 * 83 / 125)


def test_counted_late_starter_under_cap_keeps_the_long_window_and_discloses():
    port = _port([("AAA", 57.0), ("BBB", 38.0), ("LATE", 5.0)])
    held = _held(AAA=_frame(N_BOOK, 1), BBB=_frame(N_BOOK, 2), LATE=_frame(30, 5))
    s, cov = book_returns(port, held)
    assert len(s) == N_BOOK - 1
    assert cov["state"] == "partial" and cov["late_start"] == ["LATE"]
    note = coverage_note(cov)
    assert "LATE" in note and "$" not in note and "**" not in note
    # An early day (LATE not trading) is the AAA / BBB weighted mix alone.
    first = s.index[0]
    base = _old_listwise(
        _port([("AAA", 57.0), ("BBB", 38.0)]),
        _held(AAA=_frame(N_BOOK, 1), BBB=_frame(N_BOOK, 2)),
    )
    assert s.loc[first] == pytest.approx(base.loc[first])


# ── gaps, time zones, DST ────────────────────────────────────────────────────
def test_halted_name_with_interior_gap_is_counted_with_real_closes_only():
    full = _frame(N_BOOK, 2)
    halted = full.drop(full.index[60:65])           # 5 sessions with no bar
    port = _port([("AAA", 60.0), ("HLT", 40.0)])
    held = _held(AAA=_frame(N_BOOK, 1), HLT=halted)
    s, cov = book_returns(port, held)
    assert cov["state"] == "full" and cov["left_out"] == []
    assert len(s) == N_BOOK - 1
    pd.testing.assert_series_equal(
        s, _old_listwise(port, held), check_exact=True, check_freq=False
    )
    # And as a young name its n_returns counts real closes, not calendar span.
    young = _frame(25, 9)
    young = young.drop(young.index[10:16])          # 19 real closes -> 18 returns
    port = _port([("AAA", 95.0), ("HLT", 5.0)])
    held = _held(AAA=_frame(N_BOOK, 1), HLT=young)
    _, cov = book_returns(port, held)
    assert _left_out(cov)["HLT"]["n_returns"] == 18


def test_mixed_tz_aware_and_naive_indexes_give_one_row_per_session():
    naive = _frame(N_BOOK, 1)
    aware = _frame(N_BOOK, 2)
    # 16:00 ET closes stamped tz-aware; another holding on a UTC-aware index.
    aware.index = aware.index.tz_localize("America/New_York") + pd.Timedelta(hours=16)
    utc = _frame(N_BOOK, 3)
    utc.index = (utc.index.tz_localize("America/New_York") + pd.Timedelta(hours=16)).tz_convert("UTC")
    port = _port([("AAA", 40.0), ("BBB", 30.0), ("CCC", 30.0)])
    held = _held(AAA=naive, BBB=aware, CCC=utc)
    s, cov = book_returns(port, held)
    assert cov["state"] == "full"
    assert s.index.is_unique and len(s) == N_BOOK - 1
    assert s.index.tz is None
    assert (s.index == s.index.normalize()).all()


def test_dst_week_frames_stay_one_row_per_session():
    # Spans the 2026-03-08 spring-forward and 2026-11-01 fall-back days.
    for end in ("2026-03-13", "2026-11-06"):
        frames = {}
        for i, t in enumerate(("AAA", "BBB")):
            f = _frame(60, i + 1, end=end)
            f.index = f.index.tz_localize("America/New_York") + pd.Timedelta(hours=16)
            frames[t] = f
        port = _port([("AAA", 50.0), ("BBB", 50.0)])
        s, cov = book_returns(port, _held(**frames))
        assert cov["state"] == "full"
        assert s.index.is_unique and len(s) == 59


def test_duplicate_session_dates_keep_the_last_row():
    f = _frame(N_BOOK, 1)
    dup = pd.concat([f, f.iloc[[-1]].assign(Close=f["Close"].iloc[-1] * 1.5)])
    port = _port([("AAA", 100.0)])
    s, _ = book_returns(port, _held(AAA=dup))
    assert len(s) == N_BOOK - 1
    assert s.iloc[-1] == pytest.approx(f["Close"].iloc[-1] * 1.5 / f["Close"].iloc[-2] - 1)


# ── Q3: a name with no prices counts toward the share ────────────────────────
def test_holding_with_no_prices_counts_toward_the_unmeasured_share():
    port = _port([("AAA", 56.4), ("BBB", 37.6), ("GHOST", 6.0)])
    held = _held(AAA=_frame(N_BOOK, 1), BBB=_frame(N_BOOK, 2))
    s, cov = book_returns(port, held)
    assert s is not None and cov["state"] == "partial"
    assert _left_out(cov)["GHOST"]["reason"] == "no_prices"
    assert _left_out(cov)["GHOST"]["weight_pct"] == pytest.approx(6.0)

    port = _port([("AAA", 52.0), ("BBB", 36.0), ("GHOST", 12.0)])
    s, cov = book_returns(port, held)
    assert s is None and cov["state"] == "unmeasured"
    assert cov["left_out_weight_pct"] == pytest.approx(12.0)


def test_unpriced_row_with_nan_weight_is_listed_but_not_in_the_share():
    port = _port([("AAA", 60.0), ("BBB", 40.0), ("NOPX", float("nan"))])
    held = _held(AAA=_frame(N_BOOK, 1), BBB=_frame(N_BOOK, 2))
    s, cov = book_returns(port, held)
    assert s is not None and cov["state"] == "partial"
    assert _left_out(cov)["NOPX"]["weight_pct"] is None
    assert _left_out(cov)["NOPX"]["reason"] == "no_prices"
    assert cov["left_out_weight_pct"] == 0.0
    assert "NOPX (size unknown: no price history)" in coverage_note(cov)


def test_priced_long_enough_row_with_nan_weight_is_no_weight_not_no_prices():
    port = _port([("AAA", 60.0), ("BBB", 40.0), ("NOWT", float("nan"))])
    held = _held(AAA=_frame(N_BOOK, 1), BBB=_frame(N_BOOK, 2), NOWT=_frame(N_BOOK, 3))
    s, cov = book_returns(port, held)
    assert s is not None and cov["state"] == "partial"
    row = _left_out(cov)["NOWT"]
    assert row["reason"] == "no_weight" and row["weight_pct"] is None
    assert cov["left_out_weight_pct"] == 0.0
    note = coverage_note(cov)
    assert "NOWT (size unknown)" in note and "no price history" not in note
    assert "$" not in note and "**" not in note


# ── bad input never raises ───────────────────────────────────────────────────
@pytest.mark.parametrize("port_df,held", [
    (None, None),
    (None, {}),
    (pd.DataFrame(), {}),
    (pd.DataFrame(columns=["Ticker", "Weight (%)"]), {}),
    (pd.DataFrame({"Foo": [1]}), {"AAA": {"df": pd.DataFrame()}}),
    (_port([("AAA", 100.0)]), None),
    (_port([("AAA", 100.0)]), {}),
    (_port([("AAA", 100.0)]), {"AAA": None}),
    (_port([("AAA", 100.0)]), {"AAA": {"df": pd.DataFrame()}}),
    (_port([("AAA", 100.0)]), {"AAA": {"df": pd.DataFrame({"Open": [1.0]})}}),
    (_port([("AAA", 100.0)]), {"AAA": {"df": "not a frame"}}),
    (_port([("AAA", 0.0)]), {"AAA": {"df": _frame(N_BOOK, 1)}}),
    (_port([("AAA", 100.0)]), {"AAA": {"history": _frame(3, 1)}}),
])
def test_bad_input_never_raises_and_is_unmeasured(port_df, held):
    s, cov = book_returns(port_df, held)
    assert s is None
    assert cov["state"] == "unmeasured"
    assert cov["window_returns"] == 0
    assert isinstance(cov["left_out"], list)
    coverage_note(cov)   # must not raise either


def test_history_key_is_read_when_df_is_absent():
    port = _port([("AAA", 100.0)])
    s, cov = book_returns(port, {"AAA": {"history": _frame(N_BOOK, 1)}})
    assert s is not None and cov["state"] == "full"


def test_too_few_kept_days_is_none():
    # Counted holding with 21 closes = 20 returns, min_days above that.
    port = _port([("AAA", 100.0)])
    held = _held(AAA=_frame(21, 1))
    s, _ = book_returns(port, held, min_days=21)
    assert s is None
    s, _ = book_returns(port, held, min_days=20)
    assert s is not None


def test_defaults_are_the_named_constants():
    import inspect
    sig = inspect.signature(book_returns)
    assert sig.parameters["min_returns"].default == BETA_MIN_RETURNS == 20
    assert sig.parameters["max_unmeasured_pct"].default == PORTFOLIO_RISK_UNMEASURED_MAX_PCT
    assert sig.parameters["min_days"].default == PORTFOLIO_RISK_MIN_DAYS


# ── clock-free ───────────────────────────────────────────────────────────────
def test_book_returns_never_reads_the_clock(monkeypatch):
    def _boom(*a, **k):
        raise AssertionError("risk_window must not read the clock")
    monkeypatch.setattr(market_time, "now_et", _boom)
    monkeypatch.setattr(market_time, "today_et", _boom)
    port, held = _book_with_young(12, 4.0)
    s, cov = book_returns(port, held)
    assert s is not None
    coverage_note(cov)


# ── coverage_note ────────────────────────────────────────────────────────────
def test_note_names_ticker_share_and_sessions():
    port, held = _book_with_young(10, 3.6)           # 9 returns
    _, cov = book_returns(port, held)
    note = coverage_note(cov)
    assert note == (
        "Portfolio risk measured without YNG (3.6% of the book: 9 trading days since "
        f"its first close, {BETA_MIN_RETURNS} needed); its weight is spread over the other holdings."
    )
    assert "$" not in note and "**" not in note


def test_note_for_two_names_and_a_no_price_name():
    port = _port([("AAA", 60.0), ("BBB", 30.0), ("Y1", 4.0), ("GHOST", 3.0), ("Y2", 3.0)])
    held = _held(AAA=_frame(N_BOOK, 1), BBB=_frame(N_BOOK, 2), Y1=_frame(2, 3), Y2=_frame(6, 4))
    _, cov = book_returns(port, held)
    note = coverage_note(cov)
    assert "Y1 (4.0% of the book: 1 trading day since its first close" in note
    assert "GHOST (3.0% of the book: no price history)" in note
    assert "Y2 (3.0% of the book: 5 trading days since its first close" in note
    assert "their weight is spread" in note
    assert "$" not in note and "**" not in note


def test_note_for_unmeasured_names_the_share_and_the_cap():
    port, held = _book_with_young(10, 15.0)
    s, cov = book_returns(port, held)
    assert s is None
    note = coverage_note(cov)
    assert "YNG" in note and "15.0%" in note
    assert f"{PORTFOLIO_RISK_UNMEASURED_MAX_PCT:g}%" in note
    assert "$" not in note and "**" not in note


def test_note_for_an_only_young_book_and_for_no_info():
    port = _port([("Y1", 100.0)])
    _, cov = book_returns(port, _held(Y1=_frame(8, 3)))
    note = coverage_note(cov)
    assert note and "Y1" in note
    assert coverage_note(None) is None
    assert coverage_note({}) is None
    assert coverage_note({"state": "full"}) is None
    _, bad = book_returns(None, None)
    assert "can't be measured" in coverage_note(bad)


@pytest.mark.parametrize("coverage", [
    {"state": "partial", "left_out": ["YNG"]},                                  # non-dict item
    {"state": "partial", "left_out": "YNG"},                                    # not a list
    {"state": "partial", "left_out": [{"ticker": "Y", "reason": "short_history",
                                       "n_returns": 5, "weight_pct": 3.0}],
     "min_returns": None},                                                      # present-but-None
    {"state": "unmeasured", "left_out": [{"ticker": "Y", "reason": "short_history",
                                          "n_returns": 5, "weight_pct": 12.0}],
     "unmeasured_pct": 12.0, "max_unmeasured_pct": None},                       # None cap
    {"state": "partial", "left_out": [{"ticker": "Y", "reason": "no_prices",
                                       "n_returns": 0, "weight_pct": "3.0"}]},  # string weight
    {"state": "partial", "left_out": [{"ticker": "Y", "reason": "short_history",
                                       "weight_pct": 3.0}]},                    # older dict: no n_returns
    {"state": "partial", "left_out": [], "late_start": 5},                      # not iterable
])
def test_malformed_coverage_reads_the_generic_line_never_raises(coverage):
    note = coverage_note(coverage)
    assert note == "Portfolio risk was measured without some holdings."
    assert "$" not in note and "**" not in note


# ── review fixes: non-US listings, ET-aware no-op ────────────────────────────
@pytest.mark.parametrize("zone", ["Asia/Seoul", "Europe/Berlin", "UTC"])
def test_non_us_tz_aware_listing_keeps_its_own_session_dates(zone):
    us = _frame(N_BOOK, 1)
    us.index = us.index.tz_localize("America/New_York")
    us2 = _frame(N_BOOK, 2)
    us2.index = us2.index.tz_localize("America/New_York")
    foreign = _frame(N_BOOK, 3)
    foreign.index = foreign.index.tz_localize(zone)
    port = _port([("AAA", 50.0), ("BBB", 30.0), ("FOR", 20.0)])
    held = _held(AAA=us, BBB=us2, FOR=foreign)
    s, cov = book_returns(port, held)
    assert cov["state"] == "full"
    assert len(s) == N_BOOK - 1
    assert (s.index.dayofweek < 5).all()      # no Sunday rows
    pd.testing.assert_series_equal(
        s, _old_listwise(port, held), check_exact=True, check_freq=False
    )


def test_et_book_plus_seoul_and_berlin_names_matches_the_old_series():
    frames = {}
    for i, (t, zone) in enumerate((
        ("AAA", "America/New_York"), ("BBB", "America/New_York"),
        ("KS", "Asia/Seoul"), ("DE", "Europe/Berlin"),
    )):
        f = _frame(N_BOOK, i + 1)
        f.index = f.index.tz_localize(zone)
        frames[t] = f
    port = _port([("AAA", 40.0), ("BBB", 30.0), ("KS", 15.0), ("DE", 15.0)])
    held = _held(**frames)
    s, cov = book_returns(port, held)
    assert cov["state"] == "full" and len(s) == N_BOOK - 1
    assert (s.index.dayofweek < 5).all()
    pd.testing.assert_series_equal(
        s, _old_listwise(port, held), check_exact=True, check_freq=False
    )


def test_et_aware_book_with_an_interior_gap_equals_the_old_listwise_series():
    frames = {}
    for i, t in enumerate(("AAA", "BBB", "CCC")):
        f = _frame(N_BOOK, i + 1)
        f.index = f.index.tz_localize("America/New_York")
        frames[t] = f
    frames["BBB"] = frames["BBB"].drop(frames["BBB"].index[40:43])
    port = _port([("AAA", 33.3), ("BBB", 33.3), ("CCC", 33.4)])
    held = _held(**frames)
    s, cov = book_returns(port, held)
    assert cov["state"] == "full"
    pd.testing.assert_series_equal(
        s, _old_listwise(port, held), check_exact=True, check_freq=False
    )


# ═══ YoungWindowShrink: the cap is judged on the share averaged over the window ═══
def _book_late(late_pct, late_closes, base_closes=N_BOOK, late_seed=7):
    """AAA / BBB long (60/40 of the rest) plus one late starter LATE."""
    rest = 100.0 - late_pct
    port = _port([("AAA", rest * 0.6), ("BBB", rest * 0.4), ("LATE", late_pct)])
    held = _held(AAA=_frame(base_closes, 1), BBB=_frame(base_closes, 2),
                 LATE=_frame(late_closes, late_seed))
    return port, held


def _ant_book(ant_closes, base_closes=130, ant_pct=14.3):
    """Nine long names summing to 100 - ant_pct, plus ANT."""
    each = (100.0 - ant_pct) / 9
    rows = [(f"N{i}", each) for i in range(9)] + [("ANT", ant_pct)]
    frames = {f"N{i}": _frame(base_closes, i + 1) for i in range(9)}
    frames["ANT"] = _frame(ant_closes, 77)
    return _port(rows), _held(**frames)


def test_ant_with_21_bars_is_unmeasured_not_a_20_day_book():
    # The probe: 9 names x 130 closes + ANT 14.3% with 21 closes used to read
    # state "full", window 20, no note.
    port, held = _ant_book(21)
    s, cov = book_returns(port, held)
    assert s is None and cov["state"] == "unmeasured"
    assert cov["late_start"] == ["ANT"]
    d = cov["late_detail"][0]
    assert d["ticker"] == "ANT" and d["missing_returns"] == 109 and d["n_returns"] == 20
    assert d["weight_pct"] == pytest.approx(14.3)
    assert cov["averaged_over"] == 129
    assert cov["unmeasured_pct"] == pytest.approx(14.3 * 109 / 129)
    note = coverage_note(cov)
    assert note.startswith(
        "Portfolio risk can't be measured: ANT (14.3% of the book: 20 trading days "
        "since its first close, of the window's 129)"
    )
    assert "on average across the window" in note and "10% limit" in note
    assert "$" not in note and "**" not in note


def test_young_static_share_plus_a_late_starter_add_on_average():
    # YNG 4% (young, left out on every day) + LATE 9% (39 returns, 86 missing of
    # 125): 4 + 9 x 86 / 125 = 10.19 > cap. Used to read partial with a 39-day window.
    port = _port([("AAA", 52.2), ("BBB", 34.8), ("YNG", 4.0), ("LATE", 9.0)])
    held = _held(AAA=_frame(N_BOOK, 1), BBB=_frame(N_BOOK, 2),
                 YNG=_frame(8, 3), LATE=_frame(40, 5))
    s, cov = book_returns(port, held)
    assert s is None and cov["state"] == "unmeasured"
    assert cov["unmeasured_pct"] == pytest.approx(4.0 + 9.0 * 86 / 125)
    assert cov["late_start"] == ["LATE"] and cov["averaged_over"] == 125
    note = coverage_note(cov)
    assert note == (
        "Portfolio risk can't be measured: YNG (4.0% of the book: 7 trading days since "
        f"its first close, {BETA_MIN_RETURNS} needed) and LATE (9.0% of the book: 39 "
        "trading days since its first close, of the window's 125) leave out 10.2% of "
        "the book on average across the window, more than the 10% limit."
    )
    assert note.index("YNG") < note.index("LATE")


def test_two_late_starters_under_the_cap_keep_the_long_window():
    # 8% (60 days missing) + 8% (70 days missing): 8.32% on average. Used to cut the
    # window to 65 days (only the days one of them was trading passed the day test).
    port = _port([("AAA", 54.0), ("BBB", 30.0), ("L1", 8.0), ("L2", 8.0)])
    held = _held(AAA=_frame(N_BOOK, 1), BBB=_frame(N_BOOK, 2),
                 L1=_frame(66, 3), L2=_frame(56, 4))
    s, cov = book_returns(port, held)
    assert s is not None and len(s) == N_BOOK - 1
    assert cov["state"] == "partial" and cov["late_start"] == ["L1", "L2"]
    assert cov["unmeasured_pct"] == pytest.approx((8.0 * 60 + 8.0 * 70) / 125)
    assert [d["missing_returns"] for d in cov["late_detail"]] == [60, 70]


def test_share_exactly_at_the_cap_on_average_is_partial_and_above_is_none():
    # LATE 20% with 62 returns missing 62 of 124: exactly 10.0 -> published.
    port = _port([("AAA", 48.0), ("BBB", 32.0), ("LATE", 20.0)])
    held = _held(AAA=_frame(125, 1), BBB=_frame(125, 2), LATE=_frame(63, 5))
    s, cov = book_returns(port, held)
    assert s is not None and cov["state"] == "partial"
    assert cov["unmeasured_pct"] == pytest.approx(10.0)

    port = _port([("AAA", 47.988), ("BBB", 31.992), ("LATE", 20.02)])
    s, cov = book_returns(port, held)
    assert s is None and cov["state"] == "unmeasured"
    assert cov["unmeasured_pct"] == pytest.approx(20.02 * 62 / 124)
    assert cov["unmeasured_pct"] > PORTFOLIO_RISK_UNMEASURED_MAX_PCT

    # Mixed: young 4% (static) + late 12% -> 4 + 12 x 62 / 124 = 10.0.
    port = _port([("AAA", 50.4), ("BBB", 33.6), ("YNG", 4.0), ("LATE", 12.0)])
    held = _held(AAA=_frame(125, 1), BBB=_frame(125, 2),
                 YNG=_frame(8, 3), LATE=_frame(63, 5))
    s, cov = book_returns(port, held)
    assert s is not None and cov["state"] == "partial"
    assert cov["unmeasured_pct"] == pytest.approx(10.0)


def test_ant_flips_from_unmeasured_to_partial_at_the_40th_close():
    port, held = _ant_book(39, base_closes=128)
    s, cov = book_returns(port, held)
    assert s is None and cov["state"] == "unmeasured"
    assert cov["unmeasured_pct"] == pytest.approx(14.3 * 89 / 127)   # 10.02

    port, held = _ant_book(40, base_closes=128)
    s, cov = book_returns(port, held)
    assert s is not None and len(s) == 127 and cov["state"] == "partial"
    assert cov["unmeasured_pct"] == pytest.approx(14.3 * 88 / 127)
    assert "39 trading days since its first close, of the window's 127" in coverage_note(cov)


def test_young_and_counted_just_past_the_beta_day_are_both_unmeasured_at_14_pct():
    for n_closes in (20, 21):       # 19 returns: young; 20 returns: counted, late
        port, held = _ant_book(n_closes, base_closes=N_BOOK)
        s, cov = book_returns(port, held)
        assert s is None and cov["state"] == "unmeasured", n_closes


def test_publishing_is_monotone_in_how_old_the_late_holding_is():
    published = []
    for n_closes in range(21, N_BOOK + 1):
        port, held = _book_late(14.3, n_closes)
        s, _ = book_returns(port, held)
        published.append(s is not None)
    first = published.index(True)
    assert first > 0 and all(published[first:])
    assert not published[0]


# ── no-op regressions: a frame that starts early on a minority never opens the window ──
def test_stale_minority_frame_starting_early_does_not_open_the_window():
    port = _port([("AAA", 50.0), ("BBB", 40.0), ("CCC", 10.0)])
    held = _held(AAA=_frame(N_BOOK, 1), BBB=_frame(N_BOOK, 2),
                 CCC=_frame(N_BOOK + 3, 3))      # starts 3 sessions before the others
    s, cov = book_returns(port, held)
    assert cov["state"] == "full" and len(s) == N_BOOK - 1
    pd.testing.assert_series_equal(
        s, _old_listwise(port, held), check_exact=True, check_freq=False
    )


def test_one_session_early_seoul_frame_at_15_pct_does_not_open_the_window():
    aaa = _frame(N_BOOK, 1)
    aaa.index = aaa.index.tz_localize("America/New_York")
    bbb = _frame(N_BOOK, 2)
    bbb.index = bbb.index.tz_localize("America/New_York")
    seoul = _frame(N_BOOK + 1, 3)
    seoul.index = seoul.index.tz_localize("Asia/Seoul")
    port = _port([("AAA", 50.0), ("BBB", 35.0), ("KS", 15.0)])
    held = _held(AAA=aaa, BBB=bbb, KS=seoul)
    s, cov = book_returns(port, held)
    assert cov["state"] == "full" and len(s) == N_BOOK - 1
    pd.testing.assert_series_equal(
        s, _old_listwise(port, held), check_exact=True, check_freq=False
    )


# ── the per-day rule at HEAD (d1046a03), kept as the oracle for the grid below ──
def _per_day_reference(port_df, held_data, min_returns, max_unmeasured_pct, min_days):
    def _none(left_out, unmeasured_pct=None, late=None):
        return None, _coverage(
            "unmeasured", left_out, 0,
            min_returns=min_returns, max_unmeasured_pct=max_unmeasured_pct,
            unmeasured_pct=unmeasured_pct, late_start=late,
        )

    if (
        port_df is None
        or not isinstance(port_df, pd.DataFrame)
        or port_df.empty
        or "Ticker" not in port_df.columns
        or "Weight (%)" not in port_df.columns
    ):
        return _none([])
    held = held_data if isinstance(held_data, dict) else {}

    weights = _book_weights(port_df)

    # The ONE definition of "young" / "no prices" is classify_holdings; the
    # weight decision (no_weight) stays here. left_out keeps the book's row order.
    classified, dropped = classify_holdings(held, list(weights), min_returns=min_returns)
    dropped_by_ticker = {x["ticker"]: x for x in dropped}
    counted: dict[str, pd.Series] = {}   # ticker -> closes (session-dated)
    left_out: list[dict] = []
    for t, w in weights.items():
        if t in dropped_by_ticker:
            d = dropped_by_ticker[t]
            left_out.append(
                {"ticker": t, "reason": d["reason"], "n_returns": d["n_returns"], "weight_pct": w}
            )
        elif w is None:
            # Priced, long enough, but its size is unknown: it cannot be weighted
            # into the series. Listed (size unknown), left out of the share.
            n_ret = max(len(classified[t]) - 1, 0)   # real closes only; gaps are not returns
            left_out.append({"ticker": t, "reason": "no_weight", "n_returns": n_ret, "weight_pct": None})
        else:
            counted[t] = classified[t]

    static_pct = sum(x["weight_pct"] for x in left_out if x["weight_pct"] is not None)

    if not counted:
        return _none(left_out, unmeasured_pct=static_pct if left_out else None)

    wp = pd.Series({t: weights[t] for t in counted}, dtype=float)   # % of book, row order
    total_counted = float(wp.sum())
    if total_counted == 0:
        return _none(left_out, unmeasured_pct=static_pct)

    # Union of the counted holdings' sessions; interior (and trailing) gaps are
    # forward-filled exactly as the old listwise builder did; nothing before a
    # holding's first close.
    prices = pd.DataFrame(counted).sort_index().ffill()
    # Same expression as DataFrame.pct_change() on a NaN-free frame.
    rets = (prices / prices.shift(1) - 1).iloc[1:]
    if rets.empty:
        return _none(left_out, unmeasured_pct=static_pct)

    avail = rets.notna()
    avail_w = avail.mul(wp, axis=1).sum(axis=1)
    unmeasured_day = static_pct + (total_counted - avail_w)
    kept = (unmeasured_day <= max_unmeasured_pct + _SHARE_EPS) & (avail_w > 0)
    best_share = float(unmeasured_day.min())

    n_kept = int(kept.sum())
    if n_kept < min_days:
        return _none(left_out, unmeasured_pct=best_share)

    rets = rets[kept]
    avail = avail[kept]
    avail_w = avail_w[kept]

    # Normalised weights over the counted set, summed in port_df order: the same
    # arithmetic as the old builder, so a book with no young holding is
    # bit-for-bit the old series on days every holding trades.
    frac = {t: float(w) / 100.0 for t, w in wp.items()}
    frac_total = sum(frac.values())
    wn = {t: w / frac_total for t, w in frac.items()}
    full = pd.Series(0.0, index=rets.index)
    for t, w in wn.items():
        full += rets[t] * w
    partial = rets.fillna(0.0).mul(wp, axis=1).sum(axis=1) / avail_w
    all_avail = avail.all(axis=1)
    series = full.where(all_avail, partial)
    series.name = None

    late = [t for t in counted if not bool(avail[t].all())]
    state = "partial" if (left_out or late) else "full"
    return series, _coverage(
        state, left_out, int(len(series)),
        min_returns=min_returns, max_unmeasured_pct=max_unmeasured_pct,
        unmeasured_pct=float(unmeasured_day[kept].max()), late_start=late,
    )


_GRID_WEIGHTS = (3.0, 5.0, 8.0, 9.9, 12.0, 15.0, 30.0)
_GRID_CLOSES = (21, 30, 60, 100)


@pytest.mark.parametrize("late_pct", _GRID_WEIGHTS)
@pytest.mark.parametrize("late_closes", _GRID_CLOSES)
def test_grid_new_rule_against_the_per_day_reference(late_pct, late_closes):
    port, held = _book_late(late_pct, late_closes)
    cap = PORTFOLIO_RISK_UNMEASURED_MAX_PCT
    new_s, new_cov = book_returns(port, held)
    ref_s, ref_cov = _per_day_reference(port, held, BETA_MIN_RETURNS, cap, PORTFOLIO_RISK_MIN_DAYS)

    if new_s is not None:
        # (i) a late starter under half the counted weight never shortens the window
        assert len(new_s) == N_BOOK - 1
        # (iv) published means the averaged share is within the cap
        assert new_cov["unmeasured_pct"] <= cap + 1e-9
    if ref_s is not None and len(ref_s) == N_BOOK - 1:
        # (ii) where the reference already kept the long window, nothing changes
        assert new_s is not None
        pd.testing.assert_series_equal(new_s, ref_s, check_exact=True, check_freq=False)
        assert new_cov["state"] == ref_cov["state"]
        assert new_cov["late_start"] == ref_cov["late_start"]
        assert new_cov["window_returns"] == ref_cov["window_returns"]
    elif ref_s is not None:
        # (iii) where the reference shrank the window, the new one is long or None
        assert new_s is None or len(new_s) == N_BOOK - 1


# ── edges ─────────────────────────────────────────────────────────────────────
def test_zero_weight_counted_holding_with_a_longer_frame_does_not_change_the_window():
    port = _port([("AAA", 60.0), ("BBB", 40.0), ("ZERO", 0.0)])
    held = _held(AAA=_frame(N_BOOK, 1), BBB=_frame(N_BOOK, 2), ZERO=_frame(N_BOOK + 20, 3))
    s, cov = book_returns(port, held)
    assert s is not None and len(s) == N_BOOK - 1 and cov["state"] == "full"
    base, _ = book_returns(_port([("AAA", 60.0), ("BBB", 40.0)]),
                           _held(AAA=_frame(N_BOOK, 1), BBB=_frame(N_BOOK, 2)))
    pd.testing.assert_series_equal(s, base, check_exact=False, check_freq=False)


def test_no_weight_row_next_to_a_late_starter_is_not_in_the_share():
    port = _port([("AAA", 57.0), ("BBB", 38.0), ("LATE", 5.0), ("NOWT", float("nan"))])
    held = _held(AAA=_frame(N_BOOK, 1), BBB=_frame(N_BOOK, 2),
                 LATE=_frame(60, 5), NOWT=_frame(N_BOOK, 3))
    s, cov = book_returns(port, held)
    assert s is not None and cov["state"] == "partial"
    assert _left_out(cov)["NOWT"]["reason"] == "no_weight"
    assert cov["unmeasured_pct"] == pytest.approx(5.0 * (125 - 59) / 125)
    assert cov["late_start"] == ["LATE"]


def test_case_c_late_majority_still_cuts_the_window_silently():
    """The ACCEPTED residual, pinned on purpose: a late block of MORE than half the
    counted weight (here 55% with 30 closes) still cuts the window to its own age,
    with state "full" and no note. Registered as YoungWindowShrink "Case C" in
    docs/bug-register.md. If this test starts failing, the residual was closed:
    update the register and this test together."""
    port = _port([("AAA", 45.0), ("LATE", 55.0)])
    held = _held(AAA=_frame(N_BOOK, 1), LATE=_frame(30, 5))
    s, cov = book_returns(port, held)
    assert s is not None and len(s) == 29
    assert cov["state"] == "full"
    assert coverage_note(cov) is None


# ── coverage keys always present ─────────────────────────────────────────────
@pytest.mark.parametrize("make", [
    lambda: book_returns(None, None),
    lambda: book_returns(_port([("AAA", 100.0)]), {"AAA": {"df": "not a frame"}}),
    lambda: book_returns(*_book_with_young(10, 3.6)),
    lambda: book_returns(*_book_with_young(10, 15.0)),
    lambda: book_returns(*_book_late(5.0, 60)),
    lambda: book_returns(*_book_late(30.0, 30)),
])
def test_coverage_always_carries_late_detail_and_averaged_over(make):
    _, cov = make()
    assert isinstance(cov["late_detail"], list)
    assert isinstance(cov["averaged_over"], int) and not isinstance(cov["averaged_over"], bool)


def test_no_late_starter_unmeasured_pct_is_exactly_the_static_share():
    _, cov = book_returns(*_book_with_young(10, 3.6))
    assert cov["unmeasured_pct"] == cov["left_out_weight_pct"] == pytest.approx(3.6)
    assert cov["late_detail"] == [] and cov["averaged_over"] == N_BOOK - 1


# ── the notes for a late starter ─────────────────────────────────────────────
def test_partial_note_for_one_late_starter():
    _, cov = book_returns(*_book_late(5.0, 43))
    assert cov["state"] == "partial"
    assert coverage_note(cov) == (
        "Early days of the portfolio risk window are measured without LATE (not "
        "trading yet: 42 trading days since its first close, of the window's 125); "
        "its weight is spread over the other holdings."
    )


def test_partial_note_for_two_late_starters_says_their_weight():
    port = _port([("AAA", 54.0), ("BBB", 30.0), ("L1", 8.0), ("L2", 8.0)])
    held = _held(AAA=_frame(N_BOOK, 1), BBB=_frame(N_BOOK, 2),
                 L1=_frame(66, 3), L2=_frame(56, 4))
    _, cov = book_returns(port, held)
    note = coverage_note(cov)
    assert note == (
        "Early days of the portfolio risk window are measured without L1 (not trading "
        "yet: 65 trading days since its first close, of the window's 125) and L2 (not "
        "trading yet: 55 trading days since its first close, of the window's 125); "
        "their weight is spread over the other holdings."
    )
    assert "$" not in note and "**" not in note


def test_partial_note_for_a_left_out_name_plus_a_late_starter():
    port = _port([("AAA", 57.0), ("BBB", 34.0), ("YNG", 4.0), ("LATE", 5.0)])
    held = _held(AAA=_frame(N_BOOK, 1), BBB=_frame(N_BOOK, 2),
                 YNG=_frame(8, 3), LATE=_frame(60, 5))
    _, cov = book_returns(port, held)
    assert cov["state"] == "partial"
    note = coverage_note(cov)
    assert note.startswith("Portfolio risk measured without YNG (4.0% of the book: 7 trading")
    assert note.endswith(
        " Early days are also measured without LATE (not trading yet: 59 trading days "
        "since its first close, of the window's 125)."
    )
    assert "$" not in note and "**" not in note


def test_the_cap_in_an_unmeasured_late_note_comes_from_the_dict():
    port = _port([("AAA", 48.0), ("BBB", 32.0), ("LATE", 20.0)])
    held = _held(AAA=_frame(N_BOOK, 1), BBB=_frame(N_BOOK, 2), LATE=_frame(30, 5))
    s, cov = book_returns(port, held, max_unmeasured_pct=12.5)
    assert s is None and cov["max_unmeasured_pct"] == 12.5
    note = coverage_note(cov)
    assert "12.5% limit" in note and "leaves out 15.4% of the book" in note
    assert "$" not in note and "**" not in note


_LATE_DETAIL_OK = [{"ticker": "LATE", "weight_pct": 14.3, "n_returns": 20, "missing_returns": 105}]


@pytest.mark.parametrize("detail,averaged", [
    ("not a list", 125),
    ([], 125),
    ([{"ticker": "OTHER", "weight_pct": 14.3, "n_returns": 20, "missing_returns": 105}], 125),
    (_LATE_DETAIL_OK, 0),
    (_LATE_DETAIL_OK, True),
    (_LATE_DETAIL_OK, None),
    ([{"ticker": "LATE", "weight_pct": "14.3", "n_returns": 20, "missing_returns": 105}], 125),
    ([{"ticker": "LATE", "weight_pct": float("nan"), "n_returns": 20, "missing_returns": 105}], 125),
    ([{"ticker": "LATE", "weight_pct": 14.3, "n_returns": True, "missing_returns": 105}], 125),
    ([{"ticker": "LATE", "weight_pct": 14.3, "n_returns": -1, "missing_returns": 105}], 125),
    (["LATE"], 125),
])
def test_malformed_late_detail_falls_back_to_the_older_wording(detail, averaged):
    base = {"left_out": [], "late_start": ["LATE"], "late_detail": detail,
            "averaged_over": averaged}
    assert coverage_note({**base, "state": "partial"}) == (
        "Early days of the portfolio risk window are measured without LATE (not "
        "trading yet); its weight is spread over the other holdings."
    )
    yng = [{"ticker": "YNG", "reason": "short_history", "n_returns": 5, "weight_pct": 3.0}]
    assert coverage_note({**base, "state": "partial", "left_out": yng}).endswith(
        " Early days are also measured without LATE (not trading yet)."
    )
    assert coverage_note({**base, "state": "unmeasured", "unmeasured_pct": 12.0}) == (
        "Portfolio risk can't be measured yet: not enough price history across the book."
    )


def test_well_formed_late_detail_is_used_by_a_hand_built_dict_too():
    cov = {"state": "unmeasured", "left_out": [], "late_start": ["LATE"],
           "late_detail": _LATE_DETAIL_OK, "averaged_over": 125, "unmeasured_pct": 12.0}
    assert coverage_note(cov) == (
        "Portfolio risk can't be measured: LATE (14.3% of the book: 20 trading days "
        "since its first close, of the window's 125) leaves out 12.0% of the book on "
        "average across the window, more than the 10% limit."
    )


# ── review follow-ups: the half boundary, branch order, the one-session-late case ──
def test_late_block_of_exactly_half_is_judged_on_the_average_not_cut():
    # most_trading keeps a day when the trading weight is at least the weight not
    # trading yet, so exactly half is kept and judged on the average (38.4% > cap).
    port = _port([("AAA", 50.0), ("LATE", 50.0)])
    held = _held(AAA=_frame(N_BOOK, 1), LATE=_frame(30, 5))
    s, cov = book_returns(port, held)
    assert s is None and cov["state"] == "unmeasured"
    assert cov["unmeasured_pct"] == pytest.approx(50.0 * 96 / 125)
    assert cov["averaged_over"] == 125


def test_outage_wording_survives_an_unrelated_late_starter():
    # B and C have no prices (30% left out on their own): the outage text must
    # stay, and the late starter L must not be named.
    port = _port([("AAA", 60.0), ("B", 15.0), ("C", 15.0), ("L", 10.0)])
    held = _held(AAA=_frame(N_BOOK, 1), L=_frame(40, 5))
    s, cov = book_returns(port, held)
    assert s is None and cov["late_start"] == ["L"]
    assert coverage_note(cov) == (
        "Portfolio risk can't be measured: no price history could be loaded for "
        "B and C (market data offline?)."
    )


def test_left_out_share_over_the_cap_keeps_the_old_note_when_a_frame_is_one_session_late():
    # Young ANT 14.3% is over the cap on its own; X 8% starts one session late.
    # The note is exactly what HEAD wrote: the left-out share alone, no late names.
    port = _port([("AAA", 46.62), ("BBB", 31.08), ("ANT", 14.3), ("X", 8.0)])
    held = _held(AAA=_frame(N_BOOK, 1), BBB=_frame(N_BOOK, 2),
                 ANT=_frame(10, 3), X=_frame(N_BOOK - 1, 4))
    s, cov = book_returns(port, held)
    assert s is None and cov["state"] == "unmeasured"
    assert cov["unmeasured_pct"] > cov["left_out_weight_pct"]      # the average is higher
    expected = (
        "Portfolio risk can't be measured: ANT (14.3% of the book: 9 trading days since "
        f"its first close, {BETA_MIN_RETURNS} needed) leaves out 14.3% of the book, "
        "more than the 10% limit."
    )
    assert coverage_note(cov) == expected
    # and HEAD's own builder + the same note code gave that text
    ref_s, ref_cov = _per_day_reference(
        port, held, BETA_MIN_RETURNS, PORTFOLIO_RISK_UNMEASURED_MAX_PCT, PORTFOLIO_RISK_MIN_DAYS)
    assert ref_s is None and coverage_note(ref_cov) == expected


def test_a_zero_weight_late_starter_is_never_named_in_the_unmeasured_late_note():
    port = _port([("AAA", 50.0), ("BBB", 35.0), ("LATE", 15.0), ("ZED", 0.0)])
    held = _held(AAA=_frame(N_BOOK, 1), BBB=_frame(N_BOOK, 2),
                 LATE=_frame(30, 5), ZED=_frame(40, 6))
    s, cov = book_returns(port, held)
    assert s is None and cov["late_start"] == ["LATE", "ZED"]
    note = coverage_note(cov)
    assert "LATE (15.0% of the book" in note and "ZED" not in note
    assert "leaves out 11.5% of the book on average" in note

    # a hand-built dict whose only late item is zero-weight falls through
    cov = {"state": "unmeasured", "left_out": [], "late_start": ["ZED"],
           "late_detail": [{"ticker": "ZED", "weight_pct": 0.0, "n_returns": 20,
                            "missing_returns": 50}],
           "averaged_over": 125, "unmeasured_pct": 12.0, "left_out_weight_pct": 0.0}
    assert coverage_note(cov) == (
        "Portfolio risk can't be measured yet: not enough price history across the book."
    )


def test_a_small_left_out_share_still_gets_the_late_wording():
    # static 4% <= cap, so the late branch applies (YNG is named first).
    port = _port([("AAA", 52.2), ("BBB", 34.8), ("YNG", 4.0), ("LATE", 9.0)])
    held = _held(AAA=_frame(N_BOOK, 1), BBB=_frame(N_BOOK, 2),
                 YNG=_frame(8, 3), LATE=_frame(40, 5))
    _, cov = book_returns(port, held)
    assert "on average across the window" in coverage_note(cov)


def test_holding_above_cap_one_session_late_now_reads_partial_with_an_early_days_note():
    """Pinned on purpose. HEAD trimmed this book silently (state "full", window 124,
    no note) because X's first day failed the per-day cap. Now the long window is
    kept and the share is judged on average (15 x 1 / 125), so the book reads
    "partial" with an early-days note. The owner accepted the new note on 2026-12-04.
    If this test starts failing, that decision changed."""
    port = _port([("AAA", 51.0), ("BBB", 34.0), ("X", 15.0)])
    held = _held(AAA=_frame(N_BOOK, 1), BBB=_frame(N_BOOK, 2), X=_frame(N_BOOK - 1, 4))
    s, cov = book_returns(port, held)
    assert s is not None and len(s) == N_BOOK - 1
    assert cov["state"] == "partial" and cov["late_start"] == ["X"]
    assert cov["unmeasured_pct"] == pytest.approx(15.0 / 125)
    assert (
        "Early days of the portfolio risk window are measured without X (not trading "
        "yet: 124 trading days since its first close, of the window's 125)"
    ) in coverage_note(cov)
    # what HEAD did with the same book
    ref_s, ref_cov = _per_day_reference(
        port, held, BETA_MIN_RETURNS, PORTFOLIO_RISK_UNMEASURED_MAX_PCT, PORTFOLIO_RISK_MIN_DAYS)
    assert ref_cov["state"] == "full" and len(ref_s) == N_BOOK - 2   # 124


# ── a value just over the cap never prints as the cap ────────────────────────
def test_ant_39_bars_on_128_closes_never_prints_the_limit_as_the_share():
    port, held = _ant_book(39, base_closes=128)
    s, cov = book_returns(port, held)
    assert s is None and cov["unmeasured_pct"] == pytest.approx(14.3 * 89 / 127)
    note = coverage_note(cov)
    assert "leaves out 10.1% of the book on average across the window" in note
    assert "10.0%" not in note and "10% limit" in note


def test_hand_built_left_out_share_just_over_the_cap_prints_above_it():
    left = [{"ticker": "Y", "reason": "short_history", "n_returns": 5, "weight_pct": 10.04}]
    note = coverage_note({"state": "unmeasured", "left_out": left,
                          "left_out_weight_pct": 10.04, "unmeasured_pct": 10.04})
    assert "leaves out 10.1% of the book, more than the 10% limit." in note
    assert "leaves out 10.0%" not in note


@pytest.mark.parametrize("share,printed", [
    (10.0001, "10.1"), (10.05, "10.1"), (10.15, "10.2"), (12.083, "12.1"),
    (10.021, "10.1"), (11.52, "11.5"), (15.364, "15.4"), (38.4, "38.4"),
])
def test_over_cap_1dp_prints_a_tenth_above_the_cap_never_the_cap(share, printed):
    from stock_analyzer.risk_window import _over_cap_1dp
    cap = PORTFOLIO_RISK_UNMEASURED_MAX_PCT
    assert f"{_over_cap_1dp(share, cap):.1f}" == printed
    assert float(printed) > cap

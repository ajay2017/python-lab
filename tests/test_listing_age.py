"""YoungListingPolicy C0: stock_analyzer.listing_age (the dates a young listing's checks come back).

Pure module, not wired anywhere yet (docs/plans/young-listing-policy; lead build spec c0_build_spec.md).
Thresholds come from constants, never typed here. The calendar is cross-checked against
data.trading_sessions_between, the repo's other session counter.
"""
import ast
import copy
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import data, fill_session, listing_age, risk_window
from stock_analyzer.constants import (
    BETA_MIN_RETURNS,
    CORR_MIN_OBS_TRUSTED,
    HELD_STOP_MIN_BARS,
    MARKET_CALENDAR_LAST_YEAR,
    PORTFOLIO_RISK_UNMEASURED_MAX_PCT,
    TECHNICAL_MIN_BARS,
)

pytestmark = pytest.mark.fast

_ROOT = Path(__file__).resolve().parent.parent
N = 124                                     # a 6-month window, the live shape
CAP = PORTFOLIO_RISK_UNMEASURED_MAX_PCT


def _between(a, b):
    return data.trading_sessions_between(a, b)


# ── 1. dates ──────────────────────────────────────────────────────────────────
def test_dates_ant_listing():
    out = listing_age.dates(date(2026, 11, 19))
    assert out["stop_from"] == date(2026, 12, 11)
    assert out["counted_from"] == date(2026, 12, 18)
    assert out["group_from"] == date(2026, 12, 21)
    assert out["verdict_from"] == date(2027, 2, 2)


def test_dates_good_friday_skipped():
    out = listing_age.dates(date(2027, 3, 15))
    assert out["stop_from"] == date(2027, 4, 6)
    assert out["counted_from"] == date(2027, 4, 13)
    assert out["group_from"] == date(2027, 4, 14)
    assert out["verdict_from"] == date(2027, 5, 24)
    assert data.is_market_holiday(date(2027, 3, 26))       # the skipped Good Friday


def test_dates_mlk_skipped():
    out = listing_age.dates(date(2026, 12, 16))
    assert out["counted_from"] == date(2027, 1, 15)
    assert out["group_from"] == date(2027, 1, 19)
    assert data.is_market_holiday(date(2027, 1, 18))       # MLK, between the two


@pytest.mark.parametrize("d0", [date(2026, 11, 19), date(2027, 3, 15), date(2026, 12, 16),
                                date(2026, 12, 29)])
def test_dates_offsets_match_the_other_session_counter(d0):
    out = listing_age.dates(d0)
    assert out["d0"] == d0
    assert _between(d0, out["stop_from"]) == HELD_STOP_MIN_BARS
    assert _between(d0, out["counted_from"]) == BETA_MIN_RETURNS
    assert _between(d0, out["group_from"]) == CORR_MIN_OBS_TRUSTED + 1
    assert _between(d0, out["verdict_from"]) == TECHNICAL_MIN_BARS - 1


def test_dates_conventions_hold_in_the_docstring():
    doc = listing_age.__doc__.lower()
    for word in ("completed-bar", "strictly before today", "bar-count"):
        assert word in doc


def test_dates_non_session_d0_reads_as_the_next_session():
    sat = date(2026, 11, 21)                                # a Saturday
    assert not fill_session.is_session(sat)
    assert listing_age.dates(sat) == {**listing_age.dates(date(2026, 11, 23))}
    holiday = date(2027, 1, 18)                             # MLK
    assert listing_age.dates(holiday) == listing_age.dates(date(2027, 1, 19))


def test_dates_accepts_datetime_timestamp_and_iso_text():
    base = listing_age.dates(date(2026, 11, 19))
    assert listing_age.dates(datetime(2026, 11, 19, 16, 0)) == base
    assert listing_age.dates(pd.Timestamp("2026-11-19")) == base
    assert listing_age.dates(pd.Timestamp("2026-11-19 16:00", tz="America/New_York")) == base
    assert listing_age.dates("2026-11-19") == base


def test_dates_past_the_calendar_are_none():
    late = listing_age.dates(date(MARKET_CALENDAR_LAST_YEAR, 12, 20))
    assert late["d0"] == date(MARKET_CALENDAR_LAST_YEAR, 12, 20)
    assert late["stop_from"] is None and late["verdict_from"] is None
    beyond = listing_age.dates(date(MARKET_CALENDAR_LAST_YEAR + 1, 3, 2))
    assert beyond is not None
    assert all(v is None for v in beyond.values())


@pytest.mark.parametrize("bad", [None, "", "not a date", 5, 3.5, True, [], {}, pd.NaT])
def test_dates_garbage_is_none(bad):
    assert listing_age.dates(bad) is None


# ── 2. measured_again ─────────────────────────────────────────────────────────
LAST = date(2026, 12, 29)


def _sessions_after(d, k):
    for _ in range(k):
        d = fill_session.next_session(d)
    return d


def _cov(left_out=(), late=(), n=N):
    return {"averaged_over": n, "left_out": list(left_out), "late_detail": list(late)}


def _young(w, first=LAST, ticker="IPO"):
    return {"ticker": ticker, "weight_pct": w, "first_session": first}


@pytest.mark.parametrize("w, r_needed", [(11.0, 20), (14.3, 38), (15.0, 42)])
def test_measured_again_single_young_name(w, r_needed):
    got = listing_age.measured_again(_cov(left_out=[_young(w)]), last_session=LAST)
    assert got == _sessions_after(LAST, r_needed)
    assert _between(LAST, got) == r_needed
    # the same share, recomputed from the producer's own formula: fits at r_needed, not one before
    assert w * (N - r_needed) / N <= CAP + risk_window._SHARE_EPS
    assert r_needed - 1 < BETA_MIN_RETURNS or w * (N - (r_needed - 1)) / N > CAP + risk_window._SHARE_EPS


def test_measured_again_name_already_aged_counts_from_its_returns():
    first = date(2026, 12, 21)                              # 5 returns by LAST (12-22, 23, 24, 28, 29)
    assert _between(first, LAST) == 5
    got = listing_age.measured_again(_cov(left_out=[_young(11.0, first)]), last_session=LAST)
    assert _between(LAST, got) == BETA_MIN_RETURNS - 5
    iso = _young(11.0, first.isoformat())                   # the additive ISO field reads the same
    assert listing_age.measured_again(_cov(left_out=[iso]), last_session=LAST) == got


def test_measured_again_live_s_ages_every_entry_together():
    ant = {"ticker": "ANT", "weight_pct": 5.4, "n_returns": 26, "missing_returns": 98}
    got = listing_age.measured_again(_cov(left_out=[_young(10.0)], late=[ant]), last_session=LAST)
    assert _between(LAST, got) == 35


def test_measured_again_frozen_s_control_is_slower():
    static = {"ticker": "X", "weight_pct": 4.27}            # no first_session: never ages
    got = listing_age.measured_again(_cov(left_out=[_young(10.0), static]), last_session=LAST)
    assert _between(LAST, got) == 53


def test_measured_again_already_within_the_cap_is_today():
    assert listing_age.measured_again(_cov(left_out=[_young(CAP)]), last_session=LAST) == LAST
    assert listing_age.measured_again(_cov(left_out=[_young(CAP - 3.0)]), last_session=LAST) == LAST
    assert listing_age.measured_again(_cov(), last_session=LAST) == LAST


def test_measured_again_at_the_cap_counts_as_within_float_tolerance():
    # 6.1 + 3.9 sums to the cap only up to float error (the producer's own example)
    cov = _cov(left_out=[{"ticker": "A", "weight_pct": 6.1}, {"ticker": "B", "weight_pct": 3.9}])
    assert listing_age.measured_again(cov, last_session=LAST) == LAST


def test_measured_again_non_ageing_weight_over_the_cap_is_none():
    assert listing_age.measured_again(
        _cov(left_out=[{"ticker": "X", "weight_pct": CAP + 0.5}]), last_session=LAST) is None
    both = _cov(left_out=[_young(5.0), {"ticker": "X", "weight_pct": CAP + 0.1}])
    assert listing_age.measured_again(both, last_session=LAST) is None


def test_measured_again_skips_a_no_weight_entry_like_the_producer():
    no_weight = {"ticker": "NW", "reason": "no_weight", "n_returns": 80, "weight_pct": None}
    base = listing_age.measured_again(_cov(left_out=[_young(14.3)]), last_session=LAST)
    got = listing_age.measured_again(_cov(left_out=[no_weight, _young(14.3)]), last_session=LAST)
    assert got == base
    assert _between(LAST, got) == 38
    only = listing_age.measured_again(_cov(left_out=[no_weight]), last_session=LAST)
    assert only == LAST


def test_measured_again_negative_or_nan_weight_is_none():
    for bad in (-0.5, float("nan"), float("inf")):
        cov = _cov(left_out=[_young(14.3), {"ticker": "X", "weight_pct": bad}])
        assert listing_age.measured_again(cov, last_session=LAST) is None
        late = {"ticker": "L", "weight_pct": bad, "n_returns": 26, "missing_returns": 98}
        assert listing_age.measured_again(_cov(late=[late]), last_session=LAST) is None


def test_measured_again_late_entry_alone_runs_off():
    ant = {"ticker": "ANT", "weight_pct": 20.0, "n_returns": 26, "missing_returns": 98}
    got = listing_age.measured_again(_cov(late=[ant]), last_session=LAST)
    k = _between(LAST, got)
    assert 20.0 * (98 - k) / N <= CAP + 1e-9
    assert 20.0 * (98 - (k - 1)) / N > CAP


def test_measured_again_past_the_calendar_is_none():
    last = date(MARKET_CALENDAR_LAST_YEAR, 12, 28)
    assert listing_age.measured_again(_cov(left_out=[_young(15.0, last)]), last_session=last) is None
    beyond = date(MARKET_CALENDAR_LAST_YEAR + 1, 1, 4)
    assert listing_age.measured_again(_cov(), last_session=beyond) is None


@pytest.mark.parametrize("cov", [
    None, [], "x", {},
    {"averaged_over": 0, "left_out": [], "late_detail": []},
    {"averaged_over": -3, "left_out": [], "late_detail": []},
    {"averaged_over": True, "left_out": [], "late_detail": []},
    {"averaged_over": 124.0, "left_out": [], "late_detail": []},
    {"averaged_over": N, "left_out": None, "late_detail": []},
    {"averaged_over": N, "left_out": [], "late_detail": None},
    {"averaged_over": N, "left_out": ("a",), "late_detail": []},
    {"averaged_over": N, "left_out": [{"ticker": "A", "weight_pct": "11"}], "late_detail": []},
    {"averaged_over": N, "left_out": [],
     "late_detail": [{"ticker": "A", "weight_pct": None, "missing_returns": 9}]},
    {"averaged_over": N, "left_out": [],
     "late_detail": [{"ticker": "A", "weight_pct": float("nan"), "missing_returns": 9}]},
    {"averaged_over": N, "left_out": [{"ticker": "A", "weight_pct": float("nan")}], "late_detail": []},
    {"averaged_over": N, "left_out": [{"ticker": "A", "weight_pct": -1.0}], "late_detail": []},
    {"averaged_over": N, "left_out": ["A"], "late_detail": []},
    {"averaged_over": N, "left_out": [],
     "late_detail": [{"ticker": "A", "weight_pct": 5.0, "missing_returns": "9"}]},
    {"averaged_over": N, "left_out": [],
     "late_detail": [{"ticker": "A", "weight_pct": 5.0}]},
    {"averaged_over": N, "left_out": [{"ticker": "A", "weight_pct": 5.0, "first_session": "junk"}],
     "late_detail": []},
])
def test_measured_again_unreadable_input_is_none(cov):
    assert listing_age.measured_again(cov, last_session=LAST) is None


@pytest.mark.parametrize("last", [None, "junk", 5, True])
def test_measured_again_unreadable_last_session_is_none(last):
    assert listing_age.measured_again(_cov(), last_session=last) is None


def test_measured_again_first_session_after_last_is_none():
    cov = _cov(left_out=[_young(11.0, first=date(2027, 1, 4))])
    assert listing_age.measured_again(cov, last_session=LAST) is None


def test_measured_again_does_not_mutate_its_input():
    ant = {"ticker": "ANT", "weight_pct": 5.4, "n_returns": 26, "missing_returns": 98}
    cov = _cov(left_out=[_young(10.0)], late=[ant])
    before = copy.deepcopy(cov)
    listing_age.measured_again(cov, last_session=LAST)
    assert cov == before


def test_measured_again_is_monotonic_in_weight():
    ks = []
    for w in (10.5, 11.0, 12.0, 13.0, 14.0, 15.0):
        got = listing_age.measured_again(_cov(left_out=[_young(w)]), last_session=LAST)
        ks.append(_between(LAST, got))
    assert ks == sorted(ks) and ks[0] < ks[-1]


# ── 3. parity + hygiene ───────────────────────────────────────────────────────
def test_share_epsilon_matches_the_producers():
    assert listing_age._SHARE_EPS == risk_window._SHARE_EPS


def test_ageing_matches_the_producers_share_formula():
    """A rebuilt producer share at k = measured_again - last equals the stepped total's
    cut: the first k whose share <= cap under risk_window's own late-starter arithmetic."""
    w, n = 14.3, N
    got = listing_age.measured_again(_cov(left_out=[_young(w)]), last_session=LAST)
    k = _between(LAST, got)
    share_at = lambda r: w if r < BETA_MIN_RETURNS else w * (n - r) / n   # noqa: E731
    assert share_at(k) <= CAP + risk_window._SHARE_EPS
    assert share_at(k - 1) > CAP + risk_window._SHARE_EPS


def test_module_imports_only_the_calendar_and_constants():
    tree = ast.parse((_ROOT / "stock_analyzer" / "listing_age.py").read_text(encoding="utf-8"))
    mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            mods.add(node.module if node.module != "stock_analyzer" else
                     "stock_analyzer." + node.names[0].name)
        elif isinstance(node, ast.Import):
            mods.update(a.name for a in node.names)
    allowed = {"__future__", "datetime", "math", "stock_analyzer.constants",
               "stock_analyzer.fill_session"}
    assert mods <= allowed, mods - allowed


def test_module_types_no_constant_value_as_a_literal():
    tree = ast.parse((_ROOT / "stock_analyzer" / "listing_age.py").read_text(encoding="utf-8"))
    banned = {10, 15, 20, 35, 50}
    bad = [n.value for n in ast.walk(tree)
           if isinstance(n, ast.Constant) and not isinstance(n.value, bool)
           and isinstance(n.value, (int, float)) and n.value in banned]
    assert bad == []


def test_module_has_no_clock_reads():
    src = (_ROOT / "stock_analyzer" / "listing_age.py").read_text(encoding="utf-8")
    for needle in ("date.today", "utcnow", "datetime.now", "import streamlit"):
        assert needle not in src


# ── 4. trend_from, sessions_after, gaps (review fold) ────────────────────────
def test_trend_from_counts_the_sma_bars_with_todays_bar():
    from stock_analyzer.constants import DETERIORATION_TREND_MA
    d0 = date(2026, 11, 19)
    out = listing_age.dates(d0)
    assert _between(d0, out["trend_from"]) == DETERIORATION_TREND_MA - 1
    # both dates are the same session today (the two constants are equal) ...
    assert DETERIORATION_TREND_MA == TECHNICAL_MIN_BARS
    assert out["trend_from"] == out["verdict_from"]


def test_trend_from_follows_its_own_constant_not_the_verdicts(monkeypatch):
    monkeypatch.setattr(listing_age, "DETERIORATION_TREND_MA", 30)
    d0 = date(2026, 11, 19)
    out = listing_age.dates(d0)
    assert _between(d0, out["trend_from"]) == 29
    assert out["trend_from"] != out["verdict_from"]
    assert _between(d0, out["verdict_from"]) == TECHNICAL_MIN_BARS - 1


def test_the_sma_really_needs_that_many_bars():
    """Pin the premise: the SMA column is a rolling mean, NaN until it has its bars."""
    from stock_analyzer.constants import DETERIORATION_TREND_MA
    s = pd.Series(range(1, DETERIORATION_TREND_MA + 5), dtype=float)
    ma = s.rolling(DETERIORATION_TREND_MA).mean()
    assert ma.iloc[DETERIORATION_TREND_MA - 2] != ma.iloc[DETERIORATION_TREND_MA - 2]   # NaN
    assert ma.iloc[DETERIORATION_TREND_MA - 1] == ma.iloc[DETERIORATION_TREND_MA - 1]


def test_sessions_after():
    d = date(2026, 12, 24)
    assert listing_age.sessions_after(d, 0) == d
    assert listing_age.sessions_after(d, -3) == d
    assert listing_age.sessions_after(d, 1) == date(2026, 12, 28)      # Christmas skipped
    assert listing_age.sessions_after(date(MARKET_CALENDAR_LAST_YEAR, 12, 28), 5) is None


def test_measured_again_a_gap_in_the_history_moves_the_date_later():
    first = date(2026, 12, 21)                              # 5 calendar returns by LAST
    plain = _young(11.0, first)
    gap = {**_young(11.0, first), "n_returns": 4}           # one real close missing
    base = listing_age.measured_again(_cov(left_out=[plain]), last_session=LAST)
    later = listing_age.measured_again(_cov(left_out=[gap]), last_session=LAST)
    assert _between(LAST, base) == BETA_MIN_RETURNS - 5
    assert _between(LAST, later) == BETA_MIN_RETURNS - 4
    # an n_returns above the calendar count never speeds it up; junk is ignored
    for n_ret in (9, None, -1, True, "4", 4.0):
        other = {**_young(11.0, first), "n_returns": n_ret}
        assert listing_age.measured_again(_cov(left_out=[other]), last_session=LAST) == base


# ── 5. a roll through the REAL risk_window.book_returns ──────────────────────
import numpy as np                                           # noqa: E402


def _sess(start, end):
    out, d = [], start
    while d <= end:
        if fill_session.is_session(d):
            out.append(d)
        d += timedelta(days=1)
    return out


def _walk(days, seed):
    rng = np.random.default_rng(seed)
    close = 100.0 * np.cumprod(1.0 + rng.normal(0.0, 0.01, len(days)))
    return pd.DataFrame({"Close": close}, index=pd.DatetimeIndex([pd.Timestamp(d) for d in days]))


ALL_DAYS = _sess(date(2026, 1, 5), date(2027, 6, 30))
LAST_I = ALL_DAYS.index(date(2026, 12, 29))
WINDOW_CLOSES = N + 1                                        # 124 returns, the live shape


def _roll_state(w, r_cal0, gap, j):
    """book_returns on frames rolled j sessions past LAST: the old names keep a fixed-length
    window, the young name grows from its first close (one interior session missing when gap)."""
    end = LAST_I + j
    old = ALL_DAYS[end - WINDOW_CLOSES + 1: end + 1]
    first_i = LAST_I - r_cal0
    young = [d for d in ALL_DAYS[first_i: end + 1]]
    if gap:
        young.pop(2)                                         # an interior session, never first / last
    held = {"A": {"df": _walk(old, 1)}, "B": {"df": _walk(old, 2)}, "Y": {"df": _walk(young, 3)}}
    other = (100.0 - w) / 2
    port = pd.DataFrame({"Ticker": ["A", "B", "Y"], "Weight (%)": [other, other, w]})
    return risk_window.book_returns(port, held), ALL_DAYS[first_i]


@pytest.mark.parametrize("w", [11.0, 14.3])
@pytest.mark.parametrize("gap", [0, 1])
def test_prediction_matches_the_real_book_returns_roll(w, gap):
    r_cal0 = 5
    (series, cov), first = _roll_state(w, r_cal0, gap, 0)
    assert series is None and cov["state"] == "unmeasured"
    assert cov["averaged_over"] == N
    entry = next(x for x in cov["left_out"] if x["ticker"] == "Y")
    assert entry["n_returns"] == r_cal0 - gap                 # the producer counts real closes
    entry = {**entry, "first_session": first}
    pred = listing_age.measured_again(
        {**cov, "left_out": [entry]}, last_session=ALL_DAYS[LAST_I])
    k = _between(ALL_DAYS[LAST_I], pred)
    assert k > 0
    for j in range(0, k + 4):
        (series, cov_j), _ = _roll_state(w, r_cal0, gap, j)
        assert (series is not None) == (j >= k), (w, gap, j, k, cov_j["state"])
    # a gap delays the crossing of the 20-return floor by one session (11%: the floor binds);
    # at 14.3% the calendar run-off binds, so the gap changes nothing (both match the roll)
    if gap:
        clean = listing_age.measured_again(
            {**cov, "left_out": [{**entry, "n_returns": r_cal0}]}, last_session=ALL_DAYS[LAST_I])
        assert _between(ALL_DAYS[LAST_I], clean) == (k - 1 if w == 11.0 else k)

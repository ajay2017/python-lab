"""EtfBuyBarSplit C4: the pre-registered G-41 readout rule (stock_analyzer/etf_up_day_readout.py).

The module values are PRE-REGISTERED 2026-12-29 and never move after data is seen: the first test
pins them. Everything else is the pure logic, at its boundaries."""
from __future__ import annotations

import math
from datetime import date, time

import pytest

from stock_analyzer import etf_up_day_readout as r

pytestmark = pytest.mark.fast


def _d(s):
    return date.fromisoformat(s)


# ── pre-registered values ───────────────────────────────────────────────────

def test_module_values_are_pinned():
    assert r.MIN_EPISODES == 20
    assert r.MIN_MEAN_COST_PCT == 0.5
    assert r.MIN_T == 2.0
    assert r.CAP_SESSIONS == 20
    assert r.MATURITY_SESSIONS == 20
    assert r.CUTOFF_ET == time(10, 45)
    assert r.NOT_ENOUGH == "NOT ENOUGH DATA"
    assert r.RELAX == "RELAX: propose option C (not a bear day) to the owner, planner first"
    assert r.KEEP == "KEEP up days only"
    assert r.NO_COST_BASELINE == (0.57, 64.0)


def test_docstring_carries_the_rule_and_the_date():
    doc = r.__doc__
    assert "2026-12-29" in doc and "NEVER MOVE THESE VALUES AFTER DATA IS SEEN" in doc
    assert "10:45" in doc and "2027-02-15" in doc and "2027-06-30" in doc and "2027-12-31" in doc


# ── keep_row: the 10:45 ET filter, in EST and EDT ───────────────────────────

def _row(ticker="SPY", rec="2027-01-12", at="2027-01-12T14:47:00+00:00", **over):
    base = {"ticker": ticker, "gate_id": "G-41", "source": "cron", "lane": "shadow",
            "rec_date": rec, "suppressed_at": at, "composite_score": 80.0, "tone": "flat"}
    base.update(over)
    return base


def test_est_day_0947_et_is_kept_and_1047_et_is_dropped():
    # 2027-01-12 is EST (UTC-5): 09:47 ET = 14:47Z, 10:47 ET = 15:47Z
    assert r.keep_row(_row(at="2027-01-12T14:47:00+00:00"))
    assert not r.keep_row(_row(at="2027-01-12T15:47:00+00:00"))


def test_edt_day_0947_et_is_kept_and_1047_et_is_dropped():
    # 2027-04-13 is EDT (UTC-4): 09:47 ET = 13:47Z, 10:47 ET = 14:47Z
    assert r.keep_row(_row(rec="2027-04-13", at="2027-04-13T13:47:00+00:00"))
    assert not r.keep_row(_row(rec="2027-04-13", at="2027-04-13T14:47:00+00:00"))


def test_cutoff_is_before_1045_exactly():
    assert r.keep_row(_row(rec="2027-04-13", at="2027-04-13T14:44:59+00:00"))      # 10:44:59 EDT
    assert not r.keep_row(_row(rec="2027-04-13", at="2027-04-13T14:45:00+00:00"))  # 10:45:00 EDT


def test_stamp_with_z_suffix_and_micros_parses():
    assert r.keep_row(_row(at="2027-01-12T14:47:00.123456Z"))


def test_stamp_on_a_later_et_day_than_rec_date_is_dropped():
    assert not r.keep_row(_row(at="2027-01-13T14:47:00+00:00"))


@pytest.mark.parametrize("bad", [None, "", "not a date", "2027-01-12T09:47:00"])  # last = naive
def test_unplaceable_stamp_is_dropped(bad):
    assert not r.keep_row(_row(at=bad))


def test_wrong_gate_source_lane_or_shape_is_dropped():
    assert not r.keep_row(_row(gate_id="G-37g"))
    assert not r.keep_row(_row(source="app"))
    assert not r.keep_row(_row(lane="new_pick"))
    assert not r.keep_row(_row(rec=None))
    assert not r.keep_row(None) and not r.keep_row("x") and not r.keep_row([])


def test_marker_uses_the_same_filter():
    m = _row(ticker="__MARKET__", tone="bull")
    assert r.keep_row(m)
    assert not r.keep_row(dict(m, suppressed_at="2027-01-12T15:47:00+00:00"))


# ── collapse_sessions ───────────────────────────────────────────────────────

def test_collapse_keeps_highest_composite_per_session():
    rows = [_row("VOO", composite_score=78.0), _row("SPY", composite_score=82.0),
            _row("IVV", rec="2027-01-13", composite_score=76.0)]
    out = r.collapse_sessions(rows)
    assert out[_d("2027-01-12")]["ticker"] == "SPY"
    assert out[_d("2027-01-13")]["ticker"] == "IVV"
    assert list(out) == sorted(out)


def test_collapse_tie_goes_to_ticker_a_to_z():
    rows = [_row("VOO", composite_score=80.0), _row("IVV", composite_score=80.0),
            _row("SPY", composite_score=80.0)]
    assert r.collapse_sessions(rows)[_d("2027-01-12")]["ticker"] == "IVV"
    assert r.collapse_sessions(list(reversed(rows)))[_d("2027-01-12")]["ticker"] == "IVV"


def test_collapse_ignores_the_marker_and_ranks_a_missing_composite_last():
    rows = [_row("__MARKET__", composite_score=None, tone="flat"),
            _row("AAA", composite_score=None), _row("ZZZ", composite_score=70.0)]
    out = r.collapse_sessions(rows)
    assert out[_d("2027-01-12")]["ticker"] == "ZZZ"
    assert r.collapse_sessions([_row("__MARKET__")]) == {}


def test_collapse_never_raises_on_junk():
    assert r.collapse_sessions(None) == {}
    assert r.collapse_sessions([None, "x", {"ticker": "A"}, {"rec_date": "2027-01-12"}]) == {}


# ── sessions, comparison session, episodes ──────────────────────────────────

SESS = r.nyse_sessions(_d("2027-01-04"), _d("2027-04-30"))


def test_nyse_sessions_skip_weekends_and_holidays():
    assert _d("2027-01-18") not in SESS      # MLK
    assert _d("2027-02-15") not in SESS      # Presidents' Day
    assert _d("2027-01-16") not in SESS      # Saturday
    assert _d("2027-01-19") in SESS
    assert SESS == sorted(SESS)


def _nth_after(start, n):
    return SESS[SESS.index(start) + n]


def test_comparison_is_the_first_later_bull_marker_session():
    s = _d("2027-01-12")
    bull = {_nth_after(s, 3), _nth_after(s, 7)}
    assert r.comparison_session(s, bull, SESS) == _nth_after(s, 3)


def test_comparison_ignores_a_bull_marker_on_or_before_the_start():
    s = _d("2027-01-12")
    assert r.comparison_session(s, {s, _nth_after(s, -1), _nth_after(s, 2)}, SESS) == _nth_after(s, 2)


def test_comparison_cap_is_the_20th_session_after_when_no_bull_marker():
    s = _d("2027-01-12")
    assert r.comparison_session(s, set(), SESS) == _nth_after(s, 20)
    assert r.comparison_session(s, {_nth_after(s, 21)}, SESS) == _nth_after(s, 20)


def test_comparison_bull_on_the_20th_session_is_that_session():
    s = _d("2027-01-12")
    assert r.comparison_session(s, {_nth_after(s, 20)}, SESS) == _nth_after(s, 20)


def test_comparison_none_when_sessions_dont_reach_far_enough_or_start_unknown():
    s = _d("2027-04-20")
    assert r.comparison_session(s, set(), SESS) is None
    assert r.comparison_session(_d("2027-01-16"), set(), SESS) is None   # not a session


def _kept(*days):
    return {_d(d): _row("SPY", rec=d, composite_score=80.0) for d in days}


def test_nested_flat_days_are_one_episode():
    s = _d("2027-01-12")
    bull = {_nth_after(s, 5)}
    k = _kept("2027-01-12", _nth_after(s, 1).isoformat(), _nth_after(s, 3).isoformat())
    eps = r.build_episodes(k, bull, SESS)
    assert len(eps) == 1
    assert eps[0]["first_session"] == s
    assert eps[0]["comparison"] == _nth_after(s, 5)
    assert eps[0]["capped"] is False
    assert len(eps[0]["members"]) == 3


def test_one_bull_session_between_two_runs_makes_two_episodes():
    s = _d("2027-01-12")
    bull = {_nth_after(s, 2)}
    k = _kept("2027-01-12", _nth_after(s, 3).isoformat())
    eps = r.build_episodes(k, bull, SESS)
    assert [e["first_session"] for e in eps] == [s, _nth_after(s, 3)]
    assert eps[0]["comparison"] == _nth_after(s, 2)


def test_a_kept_session_on_the_comparison_session_starts_a_new_episode():
    s = _d("2027-01-12")            # no bull marker: capped at +20; a kept session AT +20 is new
    k = _kept("2027-01-12", _nth_after(s, 20).isoformat())
    eps = r.build_episodes(k, set(), SESS)
    assert len(eps) == 2 and eps[0]["capped"] is True
    assert eps[1]["first_session"] == _nth_after(s, 20)


def test_episode_takes_the_first_sessions_fund_and_composite():
    k = {_d("2027-01-12"): _row("IVV", composite_score=77.0),
         _d("2027-01-13"): _row("SPY", composite_score=90.0)}
    eps = r.build_episodes(k, {_d("2027-01-20")}, SESS)
    assert len(eps) == 1 and eps[0]["ticker"] == "IVV" and eps[0]["composite_score"] == 77.0


def test_undeterminable_comparison_absorbs_later_sessions():
    k = _kept("2027-04-20", "2027-04-22")
    eps = r.build_episodes(k, set(), SESS)
    assert len(eps) == 1 and eps[0]["comparison"] is None and len(eps[0]["members"]) == 2


def test_no_kept_sessions_no_episodes():
    assert r.build_episodes({}, set(), SESS) == []
    assert r.build_episodes(None, set(), SESS) == []


def test_bull_marker_dates_and_flat_counts():
    rows = [_row("__MARKET__", rec="2027-01-12", tone="flat"),
            _row("__MARKET__", rec="2027-01-13", tone="bull"),
            _row("__MARKET__", rec="2027-01-14", tone="flat"),
            _row("SPY", rec="2027-01-12", tone="flat")]
    assert r.bull_marker_dates(rows) == {_d("2027-01-13")}
    kept = r.collapse_sessions(rows)
    assert r.flat_session_counts(rows, kept) == {"flat_sessions": 2, "flat_with_fund": 1}


# ── maturity (by date, an NYSE holiday inside the window) ───────────────────

def _is_mature(first, last):
    return r.is_mature(first, last, SESS)


def test_maturity_counts_nyse_sessions_not_calendar_days():
    first = _d("2027-01-12")
    # MLK (2027-01-18) sits inside the window: 20 weekdays after 01-12 is 02-09, but that is
    # only 19 sessions, so the 20th session is 02-10
    last = _nth_after(first, 20)
    assert last == _d("2027-02-10")
    assert _is_mature(first, last)
    assert not _is_mature(first, _d("2027-02-09"))
    assert not _is_mature(first, _nth_after(first, 19))


def test_maturity_last_close_on_a_non_session_counts_sessions_up_to_it():
    i = next(k for k in range(25, 60) if SESS[k].weekday() == 4)      # a Friday session
    friday, saturday = SESS[i], date.fromordinal(SESS[i].toordinal() + 1)
    assert _is_mature(SESS[i - 20], saturday)
    assert not _is_mature(SESS[i - 19], saturday)


def test_maturity_none_inputs():
    assert not r.is_mature(None, _d("2027-04-01"), SESS)
    assert not r.is_mature(_d("2027-01-12"), None, SESS)


# ── waiting cost ────────────────────────────────────────────────────────────

def test_waiting_cost_is_adj_close_ratio_in_percent():
    assert r.waiting_cost(100.0, 101.0) == pytest.approx(1.0)
    assert r.waiting_cost(100.0, 99.0) == pytest.approx(-1.0)
    assert r.waiting_cost("100", "100") == 0.0


@pytest.mark.parametrize("a,b", [(None, 1.0), (1.0, None), (0, 1.0), (1.0, 0), (-1.0, 1.0),
                                 (1.0, -1.0), (float("nan"), 1.0), (1.0, float("inf")),
                                 ("x", 1.0), (True, 1.0)])
def test_waiting_cost_none_on_missing_or_non_positive(a, b):
    assert r.waiting_cost(a, b) is None


def test_same_day_pick_costs_zero_and_is_kept():
    assert r.episode_cost(100.0, 105.0, grow_picked_same_day=True) == 0.0
    assert r.episode_cost(None, None, grow_picked_same_day=True) == 0.0
    assert r.episode_cost(100.0, 105.0) == pytest.approx(5.0)
    assert r.episode_cost(None, 105.0) is None


# ── verdict ─────────────────────────────────────────────────────────────────

def _costs_mean_half_t_exactly_two():
    """25 costs: 12 x +1.75, 12 x -0.75, 1 x +0.5 -> mean exactly 0.5, sd exactly 1.25, se exactly
    0.25 (sqrt(25) = 5), so t is exactly 2.0 in floating point."""
    return [1.75] * 12 + [-0.75] * 12 + [0.5]


def test_n_19_is_not_enough_data_whatever_the_numbers():
    v, st = r.verdict([5.0] * 19)
    assert v == r.NOT_ENOUGH and st["n"] == 19 and st["mean"] == 5.0


def test_empty_and_none_are_not_enough_data():
    assert r.verdict([])[0] == r.NOT_ENOUGH
    assert r.verdict(None)[0] == r.NOT_ENOUGH
    st = r.verdict([])[1]
    assert st["mean"] is None and st["median"] is None


def test_mean_exactly_half_percent_and_t_exactly_two_is_relax():
    costs = _costs_mean_half_t_exactly_two()
    v, st = r.verdict(costs)
    assert st["n"] == 25
    assert st["mean"] == 0.5 and st["sd"] == 1.25 and st["se"] == 0.25 and st["t"] == 2.0
    assert v == r.RELAX


def test_n_exactly_20_can_relax():
    v, st = r.verdict([1.0 + 0.001 * i for i in range(20)])
    assert st["n"] == 20 and v == r.RELAX


def test_mean_just_below_half_percent_is_keep_even_with_a_huge_t():
    v, st = r.verdict([0.49 + 0.0001 * (i % 2) for i in range(30)])
    assert st["t"] > 100 and st["mean"] < 0.5
    assert v == r.KEEP


def test_t_just_below_two_is_keep_even_with_mean_at_the_floor():
    # same shape, sd 1.26 -> se 0.252 -> t = 0.5 / 0.252 = 1.984 < 2
    costs = [1.76] * 12 + [-0.76] * 12 + [0.5]
    v, st = r.verdict(costs)
    assert st["mean"] == pytest.approx(0.5) and 1.98 < st["t"] < 2.0
    assert v == r.KEEP


def test_large_mean_with_wide_spread_is_keep():
    costs = [10.0, -9.0] * 15 + [1.0] * 0      # mean 0.5, huge sd
    v, st = r.verdict(costs)
    assert st["n"] == 30 and v == r.KEEP


def test_zero_spread_positive_mean_is_relax_and_t_is_none():
    v, st = r.verdict([0.6] * 20)
    assert v == r.RELAX and st["se"] == 0.0 and st["t"] is None


def test_all_zero_costs_are_keep():
    assert r.verdict([0.0] * 40)[0] == r.KEEP


def test_stats_report_median_share_and_baseline_but_never_decide():
    costs = [2.0] * 5 + [-1.0] * 15            # median -1, share>0 25%, mean -0.25 -> KEEP
    v, st = r.verdict(costs)
    assert v == r.KEEP
    assert st["median"] == -1.0 and st["share_positive"] == 25.0
    assert st["baseline_median_pct"] == 0.57 and st["baseline_share_positive_pct"] == 64.0
    # a rule-1-style "median >= 0.5 and >0 on 60%" population does NOT relax by itself
    noisy = [3.0] * 13 + [-2.9] * 7            # median 3, share 65%, mean ~0.8, sd huge
    v2, st2 = r.verdict(noisy)
    assert st2["median"] >= 0.5 and st2["share_positive"] >= 60.0
    assert v2 == r.KEEP


def test_unusable_costs_are_dropped_and_counted():
    v, st = r.verdict([None, float("nan"), "x", True] + [1.0] * 19)
    assert st["n"] == 19 and st["n_unusable"] == 4 and v == r.NOT_ENOUGH


def test_verdict_inputs_are_not_mutated():
    costs = [1.0] * 20
    before = list(costs)
    r.verdict(costs)
    assert costs == before


def test_cap_makes_an_episode_matured_exactly_at_twenty_sessions():
    # the cap (20) equals the maturity wait (20): an episode matured by date always has its
    # comparison session inside the priced window
    first = _d("2027-01-12")
    ep = r.build_episodes(_kept("2027-01-12"), set(), SESS)[0]
    assert ep["comparison"] == _nth_after(first, 20)
    assert r.is_mature(first, ep["comparison"], SESS)
    assert math.isfinite(r.waiting_cost(100.0, 100.5))

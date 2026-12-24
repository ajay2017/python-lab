"""LeverageLimits C4a: `equity_drawdown.read` / `tier_ctx` (docs/plans/leverage-limits-b.md; the
2026-12-24 amendments: 21-session window, as-of fallback, chained time-weighted index).

Fixture rows are `{snapshot_date, net_equity, leverage, cash_as_of "<date>T21:00:30Z",
journal_max_trade_id None}`: 21:00:30Z is 16:00:30 EST and 17:00:30 EDT, settled under both."""
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from stock_analyzer import equity_drawdown as ED
from stock_analyzer import leverage_limits as LL
from stock_analyzer import market_trend
from stock_analyzer.constants import (
    ACCOUNT_SNAPSHOT_REPAIR_LOOKBACK_DAYS,
    LEVERAGE_GIVEBACK_LOOKBACK_DAYS,
    LEVERAGE_TIER_ASOF_FALLBACK_SESSIONS,
    LEVERAGE_LIMIT_DRAWDOWN_X as C_DRAWDOWN_X,
    LEVERAGE_TIER_MIN_USABLE_ROWS,
    NYSE_HOLIDAYS,
)
from stock_analyzer.market_time import ET
from stock_analyzer.performance_review import prior_trading_day
from tests._drawdown_rows import flat_run, pad_before, usable_row

pytestmark = pytest.mark.fast

NOW = datetime(2026, 12, 24, 9, 45, tzinfo=ET)          # Thu: as-of = Wed 2026-12-23


row = usable_row


def rd(rows, flows=(), now=NOW, **kw):
    return ED.read(list(rows), list(flows) if flows is not None else None, now_et=now, **kw)


def rdp(rows, flows=(), now=NOW, **kw):
    """`rd` over `rows` padded to the minimum coverage (the test is about something else)."""
    return rd(pad_before(list(rows)), flows, now, **kw)


def back(d, n):
    for _ in range(n):
        d = prior_trading_day(d)
    return d


# ── the as-of session (Plan test 10 / 11) ────────────────────────────────────

def test_exactly_at_the_line_reads_minus_ten():
    out = rdp([row("2026-12-10", 1000.0), row("2026-12-23", 900.0)])
    assert out["state"] == "measured" and out["drawdown_pct"] == -10.0
    assert out["peak_date"] == "2026-12-10" and out["as_of"] == "2026-12-23"
    out2 = rdp([row("2026-12-10", 1000.0), row("2026-12-23", 900.01)])
    assert out2["drawdown_pct"] > -10.0


def test_evening_after_todays_eod_row_is_unchanged():
    rows = pad_before([row("2026-12-10", 1000.0), row("2026-12-21", 900.0)])
    morning = rd(rows, now=datetime(2026, 12, 22, 9, 45, tzinfo=ET))
    evening = rd(rows + [row("2026-12-22", 500.0)], now=datetime(2026, 12, 22, 18, 0, tzinfo=ET))
    assert morning["as_of"] == "2026-12-21"
    assert evening == morning and morning["state"] == "measured"


@pytest.mark.parametrize("now,expected", [
    (datetime(2027, 1, 19, 9, 45, tzinfo=ET), "2027-01-15"),        # Tue after MLK Monday
    (datetime(2026, 12, 28, 9, 45, tzinfo=ET), "2026-12-24"),       # Mon, Fri 12-25 a holiday
    (datetime(2026, 12, 26, 12, 0, tzinfo=ET), "2026-12-24"),       # Saturday
])
def test_as_of_is_the_last_completed_session(now, expected):
    out = rdp([row(expected, 1000.0)], now=now)
    assert out["state"] == "measured" and out["as_of"] == expected


def test_missing_previous_session_row_is_unread_with_its_date():
    now = datetime(2026, 12, 22, 9, 45, tzinfo=ET)
    out = rd([row("2026-12-17", 1000.0)], now=now)
    assert out["state"] == "unread" and out["drawdown_pct"] is None
    assert out["why"] == "there is no account record for the Mon Dec 21 close"
    assert out["as_of"] == "2026-12-21"


def test_window_edges_with_the_63_session_lookback():
    assert back(date(2026, 12, 23), 62) == date(2026, 9, 25)
    middle = flat_run(date(2026, 12, 22), 61, 950.0)         # 09-28 .. 12-22, under the 09-25 high
    assert middle[0]["snapshot_date"] == "2026-09-28"
    out = rd([row("2026-09-24", 2000.0), row("2026-09-25", 1000.0)] + middle
             + [row("2026-12-23", 900.0)], lookback=63)
    assert out["peak_date"] == "2026-09-25" and out["drawdown_pct"] == -10.0
    assert out["lookback"] == 63


def test_window_edges_with_the_constant_lookback_and_a_hole():
    start = back(date(2026, 12, 23), LEVERAGE_GIVEBACK_LOOKBACK_DAYS - 1)
    before = back(start, 1)
    middle = flat_run(date(2026, 12, 22), LEVERAGE_GIVEBACK_LOOKBACK_DAYS - 2, 950.0)
    assert middle[0]["snapshot_date"] > start.isoformat()
    out = rd([row(before.isoformat(), 2000.0), row(start.isoformat(), 1000.0)] + middle
             + [row("2026-12-23", 900.0)])
    assert out["peak_date"] == start.isoformat() and out["drawdown_pct"] == -10.0
    # a hole at the window start does not pull the older high in
    hole = rd([row(before.isoformat(), 2000.0)] + middle[1:-1] + [row("2026-12-22", 1000.0),
              row("2026-12-23", 900.0)])
    assert hole["peak_date"] == "2026-12-22"
    assert hole["lookback"] == LEVERAGE_GIVEBACK_LOOKBACK_DAYS


def test_peak_tie_takes_the_latest_date():
    out = rdp([row("2026-12-10", 1000.0), row("2026-12-15", 1000.0), row("2026-12-23", 900.0)])
    assert out["peak_date"] == "2026-12-15"
    assert out["peak_sessions_ago"] == 6      # 12-16, 17, 18, 21, 22, 23


def test_rows_after_the_as_of_are_ignored():
    out = rdp([row("2026-12-10", 1000.0), row("2026-12-23", 900.0), row("2026-12-24", 5000.0)])
    assert out["peak_date"] == "2026-12-10" and out["as_of"] == "2026-12-23"


# ── the as-of fallback (A2 / A5) ─────────────────────────────────────────────

def _late_buy_frame(book=None, max_id=5):
    df = pd.DataFrame(pad_before([
        row("2026-12-18", 1000.0),
        row("2026-12-21", 900.0, journal_max_trade_id=max_id,
            book_positions=book if book is not None else {}),
    ]))
    trades = pd.DataFrame([{"id": 6, "ticker": "AAA", "action": "BUY", "shares": 10.0,
                            "price": 10.0, "traded_at": "2026-12-21T19:00:00Z"}])
    return df, trades


def test_mismatch_masked_as_of_falls_back_to_the_prior_session():
    df, trades = _late_buy_frame()
    now = datetime(2026, 12, 22, 9, 45, tzinfo=ET)
    out = ED.tier_ctx(df, [], trades, now_et=now)["drawdown"]
    assert out["state"] == "measured"
    assert out["as_of"] == "2026-12-18" and out["as_of_fell_back_from"] == "2026-12-21"
    assert out["fell_back_why"] == ED.FELL_BACK_MISMATCH


def test_late_buy_unread_until_the_repair_then_measured():
    """Traded Mon 14:00 ET, logged Tue: the Mon row doesn't match the journal; no earlier row."""
    df, trades = _late_buy_frame()
    df = df[df["snapshot_date"] != "2026-12-18"].reset_index(drop=True)
    now = datetime(2026, 12, 22, 9, 45, tzinfo=ET)
    out = ED.tier_ctx(df, [], trades, now_et=now)["drawdown"]
    assert out["state"] == "unread"
    assert out["why"] == ("the Mon Dec 21 close record doesn't match the trade journal yet "
                          "(a trade logged after it)")
    df2, trades2 = _late_buy_frame(book={"AAA": {"shares": 10.0, "close": 10.0}}, max_id=6)
    df2 = df2[df2["snapshot_date"] != "2026-12-18"].reset_index(drop=True)
    fixed = ED.tier_ctx(df2, [], trades2, now_et=now)["drawdown"]
    assert fixed["state"] == "measured" and fixed["as_of"] == "2026-12-21"
    assert fixed["as_of_fell_back_from"] is None


def test_late_sell_leaves_the_peak_search_and_the_next_row_becomes_the_peak():
    """Traded Fri 12-18, logged Mon: the Fri row (a would-be peak) is masked."""
    df = pd.DataFrame(pad_before([
        row("2026-12-17", 950.0),
        row("2026-12-18", 1000.0, journal_max_trade_id=5,
            book_positions={"AAA": {"shares": 10.0, "close": 10.0}}),
        row("2026-12-23", 900.0),
    ]))
    trades = pd.DataFrame([{"id": 6, "ticker": "AAA", "action": "SELL", "shares": 10.0,
                            "price": 10.0, "traded_at": "2026-12-18T19:00:00Z"}])
    out = ED.tier_ctx(df, [], trades, now_et=NOW)["drawdown"]
    assert out["state"] == "measured" and out["peak_date"] == "2026-12-17"
    assert out["drawdown_pct"] == pytest.approx((900.0 / 950.0 - 1) * 100, abs=1e-5)


def test_a_trade_traded_and_logged_today_does_not_mask_the_as_of_row():
    df = pd.DataFrame(pad_before([
        row("2026-12-17", 1000.0),
        row("2026-12-23", 900.0, journal_max_trade_id=5, book_positions={}),
    ]))
    trades = pd.DataFrame([{"id": 6, "ticker": "AAA", "action": "BUY", "shares": 10.0,
                            "price": 10.0, "traded_at": "2026-12-24T14:00:00Z"}])
    out = ED.tier_ctx(df, [], trades, now_et=NOW)["drawdown"]
    assert out["state"] == "measured" and out["as_of"] == "2026-12-23"
    assert out["as_of_fell_back_from"] is None


def test_as_of_and_prior_session_both_unusable_reads_as_of0s_text():
    out = rd([row("2026-12-22", None), row("2026-12-23", None)])
    assert out["state"] == "unread"
    assert out["why"] == "the Wed Dec 23 close record has no equity figure"


def test_unchecked_as_of_row_never_falls_back():
    excluded = [{"snapshot_date": "2026-12-23", "reason": ED.account_row_trust._JOURNAL_UNREADABLE}]
    out = rd([row("2026-12-22", 1000.0), row("2026-12-23", 900.0)], excluded=excluded)
    assert out["state"] == "unread"
    assert out["why"] == "the Wed Dec 23 close record couldn't be checked against the trade journal"


def test_unchecked_prior_row_stops_the_walk_too():
    excluded = [{"snapshot_date": "2026-12-22", "reason": ED.account_row_trust._CHECK_ERRORED}]
    out = rd([row("2026-12-22", 1000.0), row("2026-12-23", None)], excluded=excluded)
    assert out["state"] == "unread"
    assert out["why"] == "the Tue Dec 22 close record couldn't be checked against the trade journal"


def test_monday_after_a_masked_friday_falls_back_to_thursday():
    mismatch = [{"snapshot_date": "2026-12-18", "reason": "its holdings don't match the trade journal"}]
    now = datetime(2026, 12, 21, 9, 45, tzinfo=ET)            # Mon: as_of0 = Fri 12-18
    out = rdp([row("2026-12-10", 1000.0), row("2026-12-17", 900.0), row("2026-12-18", None)],
             now=now, excluded=mismatch)
    assert out["as_of"] == "2026-12-17" and out["as_of_fell_back_from"] == "2026-12-18"


def test_holiday_friday_makes_thursday_the_as_of_not_a_fallback():
    now = datetime(2026, 12, 28, 9, 45, tzinfo=ET)            # Mon; Fri 12-25 is a holiday
    out = rdp([row("2026-12-24", 1000.0)], now=now)
    assert out["as_of"] == "2026-12-24" and out["as_of_fell_back_from"] is None


def test_unsettled_as_of_row_falls_back():
    unsettled = row("2026-12-23", 900.0, cash="2026-12-23T17:00:00Z")    # 12:00 ET
    out = rdp([row("2026-12-10", 1000.0), row("2026-12-22", 950.0), unsettled])
    assert out["as_of"] == "2026-12-22" and out["as_of_fell_back_from"] == "2026-12-23"
    assert out["fell_back_why"] == ED.FELL_BACK_UNSETTLED


def test_absent_as_of_row_falls_back_and_says_so():
    out = rdp([row("2026-12-10", 1000.0), row("2026-12-22", 900.0)])
    assert out["as_of"] == "2026-12-22" and out["fell_back_why"] == ED.FELL_BACK_ABSENT


def test_fallback_and_lookback_come_from_the_constants(monkeypatch):
    rows = pad_before([row("2026-12-10", 1000.0), row("2026-12-22", 900.0)])
    monkeypatch.setattr(ED, "LEVERAGE_TIER_ASOF_FALLBACK_SESSIONS", 0)
    assert rd(rows)["state"] == "unread"
    monkeypatch.setattr(ED, "LEVERAGE_TIER_ASOF_FALLBACK_SESSIONS", 2)
    two = rdp([row("2026-12-21", 900.0), row("2026-12-10", 1000.0)])
    assert two["state"] == "measured" and two["as_of"] == "2026-12-21"
    monkeypatch.setattr(ED, "LEVERAGE_GIVEBACK_LOOKBACK_DAYS", 2)
    # This part is about the lookback constant only: a 2-session window can never hold the
    # minimum coverage, so the coverage constant is lowered here (and only here).
    monkeypatch.setattr(ED, "LEVERAGE_TIER_MIN_USABLE_ROWS", 2)
    narrow = rd([row("2026-12-10", 1000.0), row("2026-12-22", 900.0), row("2026-12-23", 890.0)])
    assert narrow["peak_date"] == "2026-12-22" and narrow["lookback"] == 2


def test_the_window_plus_the_fallback_fits_the_repair_lookback_for_every_2027_session():
    d, end = date(2027, 1, 4), date(2027, 12, 31)
    while d <= end:
        as_of0 = prior_trading_day(d)
        used = back(as_of0, LEVERAGE_TIER_ASOF_FALLBACK_SESSIONS)
        start = back(used, LEVERAGE_GIVEBACK_LOOKBACK_DAYS - 1)
        assert (as_of0 - start).days <= ACCOUNT_SNAPSHOT_REPAIR_LOOKBACK_DAYS, d
        d += timedelta(days=1)


# ── the formula (A3: chained time-weighted index) ────────────────────────────

def test_deposit_before_the_peak_reads_minus_ten_not_the_retired_minus_eighteen():
    flows = [{"flow_date": "2026-12-21", "flow_type": "deposit", "amount": 100.0}]
    out = rdp([row("2026-12-18", 100.0), row("2026-12-21", 220.0), row("2026-12-22", 198.0)],
             flows, now=datetime(2026, 12, 23, 9, 45, tzinfo=ET))
    assert out["drawdown_pct"] == -10.0 and out["peak_date"] == "2026-12-21"


def test_withdrawal_after_the_peak_does_not_fail_open():
    flows = [{"flow_date": "2026-12-21", "flow_type": "withdrawal", "amount": 50.0}]
    out = rdp([row("2026-12-18", 100.0), row("2026-12-21", 50.0), row("2026-12-22", 45.0)],
             flows, now=datetime(2026, 12, 23, 9, 45, tzinfo=ET))
    assert out["drawdown_pct"] == -10.0


def test_deposit_after_the_peak_does_not_fail_closed_or_open():
    flows = [{"flow_date": "2026-12-21", "flow_type": "deposit", "amount": 100.0}]
    out = rdp([row("2026-12-18", 100.0), row("2026-12-21", 199.0), row("2026-12-22", 179.0)],
             flows, now=datetime(2026, 12, 23, 9, 45, tzinfo=ET))
    assert out["peak_date"] == "2026-12-18"
    assert abs(out["drawdown_pct"] - (-10.9548)) < 0.01


def test_no_flows_is_the_plain_ratio_to_the_highest_equity():
    out = rdp([row("2026-12-10", 1000.0), row("2026-12-15", 1250.0), row("2026-12-23", 1000.0)])
    assert out["drawdown_pct"] == pytest.approx((1000.0 / 1250.0 - 1) * 100, abs=1e-5)
    assert out["rows_used"] == 3 + LEVERAGE_TIER_MIN_USABLE_ROWS


def test_baseline_and_unknown_flow_types_are_ignored_by_the_read():
    flows = [{"flow_date": "2026-12-21", "flow_type": "baseline", "amount": 999.0},
             {"flow_date": "2026-12-21", "flow_type": "transfer", "amount": 999.0}]
    out = rdp([row("2026-12-18", 1000.0), row("2026-12-22", 900.0)], flows,
             now=datetime(2026, 12, 23, 9, 45, tzinfo=ET))
    assert out["drawdown_pct"] == -10.0


def test_a_flow_on_the_peak_row_date_belongs_to_the_peak_not_the_next_step():
    # d0 < flow_date <= d1: a deposit dated on the 2nd row is netted out of that row's step.
    flows = [{"flow_date": "2026-12-22", "flow_type": "deposit", "amount": 500.0}]
    out = rdp([row("2026-12-18", 1000.0), row("2026-12-22", 1400.0)], flows,
             now=datetime(2026, 12, 23, 9, 45, tzinfo=ET))
    assert out["drawdown_pct"] == pytest.approx((900.0 / 1000.0 - 1) * 100, abs=1e-5)


# ── NaT / unreadable inputs ──────────────────────────────────────────────────

def test_parse_date_returns_none_for_every_nat_flavour():
    assert ED._parse_date(pd.NaT) is None
    assert ED._parse_date(np.datetime64("NaT")) is None
    assert ED._parse_date(float("nan")) is None
    assert ED._parse_date(pd.Timestamp("2026-12-23 15:00")) == date(2026, 12, 23)


def test_a_nat_snapshot_row_is_skipped_without_raising():
    out = rdp([row("2026-12-10", 1000.0), row(pd.NaT, 5000.0), row("2026-12-23", 900.0)])
    assert out["state"] == "measured" and out["drawdown_pct"] == -10.0


def test_read_never_mutates_its_inputs():
    rows = [row("2026-12-10", 1000.0), row("2026-12-23", 900.0)]
    flows = [{"flow_date": "2026-12-12", "flow_type": "deposit", "amount": 1.0}]
    snap_r, snap_f = [dict(r) for r in rows], [dict(f) for f in flows]
    ED.read(rows, flows, now_et=NOW)
    assert rows == snap_r and flows == snap_f


@pytest.mark.parametrize("kwargs,why", [
    ({"snapshots_df": None}, ED.WHY_LOAD),
    ({"flows": None}, ED.WHY_FLOWS),
    ({"now_et": None}, ED.WHY_DATE),
    ({"snapshots_df": pad_before([row("2026-12-23", 0.0)])}, ED.WHY_NO_HIGH),
    ({"lookback": 0}, ED.WHY_ERROR),
])
def test_each_unread_input_names_its_reason(kwargs, why):
    args = {"snapshots_df": [row("2026-12-10", 1000.0), row("2026-12-23", 900.0)],
            "flows": [], "now_et": NOW}
    args.update(kwargs)
    out = ED.read(args.pop("snapshots_df"), args.pop("flows"), **args)
    assert out["state"] == "unread" and out["why"] == why and out["drawdown_pct"] is None
    assert set(out) == {"state", "drawdown_pct", "peak_date", "as_of", "as_of_fell_back_from",
                        "fell_back_why", "why", "lookback", "peak_sessions_ago", "rows_used"}


def test_a_garbage_frame_never_raises():
    out = ED.read(object(), [], now_et=NOW)
    assert out["state"] == "unread" and out["why"] == ED.WHY_ERROR


# ── time context (Plan test 11) ──────────────────────────────────────────────

def test_dst_change_weekend_reads_the_friday_session():
    sun = datetime(2027, 3, 14, 12, 0, tzinfo=ET)
    mon = datetime(2027, 3, 15, 9, 45, tzinfo=ET)
    rows = pad_before([row("2027-03-10", 1000.0), row("2027-03-12", 900.0)])   # Fri 16:00:30 EST
    for now in (sun, mon):
        out = rd(rows, now=now)
        assert out["state"] == "measured" and out["as_of"] == "2027-03-12"
    tue = datetime(2027, 3, 16, 9, 45, tzinfo=ET)
    edt = rd(rows + [row("2027-03-15", 880.0)], now=tue)              # 21:00:30Z = 17:00 EDT
    assert edt["state"] == "measured"
    assert edt["as_of"] == "2027-03-15" and edt["as_of_fell_back_from"] is None


def test_a_utc_clock_on_a_holiday_evening_reads_the_prior_session():
    utc = datetime(2026, 12, 26, 2, 30, tzinfo=timezone.utc)         # Fri 12-25 21:30 ET
    assert rdp([row("2026-12-24", 1000.0)], now=utc)["as_of"] == "2026-12-24"


def test_a_naive_clock_counts_as_eastern():
    naive = datetime(2026, 12, 24, 9, 45)
    assert rdp([row("2026-12-23", 1000.0)], now=naive)["as_of"] == "2026-12-23"


def test_the_as_of_rule_is_market_trends_for_every_day_of_two_months():
    for first, last in ((date(2026, 12, 1), date(2026, 12, 31)),
                        (date(2027, 3, 1), date(2027, 3, 31))):
        d = first
        while d <= last:
            now = datetime(d.year, d.month, d.day, 9, 45, tzinfo=ET)
            assert prior_trading_day(d) == market_trend.as_of_session(now), d
            d += timedelta(days=1)


def test_fmt_session_matches_market_trends_text():
    d = date(2026, 1, 1)
    for i in range(800):
        x = d + timedelta(days=i)
        assert ED._fmt_session(x) == market_trend.fmt_session(x)


# ── tier_ctx never raises and always returns a dict ──────────────────────────

class _Boom:
    def copy(self):
        raise RuntimeError("boom")


@pytest.mark.parametrize("acct", [None, _Boom(), "garbage", 7])
def test_tier_ctx_always_returns_a_drawdown_dict(acct):
    out = ED.tier_ctx(acct, [], None, now_et=NOW)
    assert isinstance(out, dict) and isinstance(out["drawdown"], dict)
    assert out["drawdown"]["state"] == "unread"


def test_tier_ctx_with_an_unreadable_journal_is_unread_when_rows_have_provenance():
    df = pd.DataFrame([row("2026-12-23", 900.0, journal_max_trade_id=5, book_positions={})])
    out = ED.tier_ctx(df, [], None, now_et=NOW)["drawdown"]
    assert out["state"] == "unread" and out["why"] == ED.WHY_CHECK


def test_tier_ctx_reads_a_clean_frame():
    df = pd.DataFrame(pad_before([row("2026-12-10", 1000.0), row("2026-12-23", 900.0)]))
    out = ED.tier_ctx(df, [], pd.DataFrame(columns=["id", "traded_at"]), now_et=NOW)["drawdown"]
    assert out["state"] == "measured" and out["drawdown_pct"] == -10.0


def test_unread_ctx_shape():
    out = ED.unread_ctx(ED.WHY_ERROR)
    assert out["drawdown"]["state"] == "unread" and out["drawdown"]["why"] == ED.WHY_ERROR


# ── minimum coverage (C4b amendment B1) ──────────────────────────────────────

N = LEVERAGE_TIER_MIN_USABLE_ROWS
AS_OF = date(2026, 12, 23)


def _window(k_usable, hold=1000.0):
    """`k_usable` flat usable rows ending on the as-of session (12-23), the last one 900."""
    rows = flat_run(AS_OF, k_usable, hold)
    rows[-1] = row("2026-12-23", 900.0)
    return rows


def test_the_coverage_constant_sits_between_two_and_the_lookback():
    assert 2 <= LEVERAGE_TIER_MIN_USABLE_ROWS <= LEVERAGE_GIVEBACK_LOOKBACK_DAYS


def test_one_row_short_is_unread_and_the_limit_is_the_lower_tier_n_rows_is_measured():
    short = rd(_window(N - 1))
    assert short["state"] == "unread" and short["rows_used"] == N - 1
    assert short["why"] == (f"only {N - 1} of the last {LEVERAGE_GIVEBACK_LOOKBACK_DAYS} session "
                            f"records can be used (at least {N} are needed)")
    assert short["as_of"] == "2026-12-23" and short["drawdown_pct"] is None
    out = LL.apply({"state": "ok", "basis": 10000.0, "source": "journal"}, 20000.0,
                   tier_ctx={"drawdown": short})
    assert out["state"] == "called" and out["leverage_max"] == C_DRAWDOWN_X
    assert out["tier_unread"] is True
    ok = rd(_window(N))
    assert ok["state"] == "measured" and ok["rows_used"] == N and ok["drawdown_pct"] == -10.0


def test_only_the_as_of_row_usable_is_unread():
    out = rd([row("2026-12-23", 900.0)])
    assert out["state"] == "unread" and out["rows_used"] == 1
    assert "only 1 of the last" in out["why"]


def test_masked_unsettled_absent_and_out_of_window_rows_do_not_count():
    def at(k):
        return back(AS_OF, k).isoformat()
    lb = LEVERAGE_GIVEBACK_LOOKBACK_DAYS
    rows = [row(at(k), 1000.0) for k in range(1, N - 1)]               # N - 2 usable, k = 1..N-2
    rows.append(row("2026-12-23", 900.0))                               # the as-of row: N - 1 usable
    rows.append(row(at(N - 1), 1000.0))                                 # masked (excluded below)
    rows.append(row(at(N), 1000.0, cash=f"{at(N)}T17:00:00Z"))          # cash read at 12:00 ET
    # k = N + 1: no record at all
    rows += [row(at(lb), 5000.0), row(at(lb + 1), 5000.0)]              # outside the window
    excluded = [{"snapshot_date": at(N - 1), "reason": "its holdings don't match the trade journal"}]
    out = rd(rows, excluded=excluded)
    assert out["state"] == "unread" and out["rows_used"] == N - 1
    rows.append(row(at(N + 1), 1000.0))                                 # the Nth usable record
    out2 = rd(rows, excluded=excluded)
    assert out2["state"] == "measured" and out2["rows_used"] == N
    assert out2["peak_date"] != at(lb)                                  # the 5000 rows never counted


def test_after_a_fallback_the_window_ends_at_the_record_used():
    used = date(2026, 12, 22)                                           # 12-23 is unsettled
    lb = LEVERAGE_GIVEBACK_LOOKBACK_DAYS
    rows = flat_run(used, N - 1, 1000.0)                                # N - 1 rows ending 12-22
    rows.append(row(back(used, lb - 1).isoformat(), 1000.0))            # the last day of ITS window
    rows.append(row("2026-12-23", 900.0, cash="2026-12-23T17:00:00Z"))
    out = rd(rows)
    assert out["state"] == "measured" and out["as_of"] == "2026-12-22"
    assert out["as_of_fell_back_from"] == "2026-12-23" and out["rows_used"] == N
    # the window ending on 12-23 would have started a session later and missed that row
    assert back(date(2026, 12, 23), lb - 1) > back(used, lb - 1)


def test_the_coverage_rule_reads_the_constant(monkeypatch):
    monkeypatch.setattr(ED, "LEVERAGE_TIER_MIN_USABLE_ROWS", 3)
    assert rd(_window(2))["state"] == "unread"
    assert rd(_window(3))["state"] == "measured"


def test_the_clause_carries_the_coverage_reason():
    short = rd(_window(N - 1))
    cache = LL.apply({"state": "ok", "basis": 10000.0, "source": "journal"}, 5000.0,
                     tier_ctx={"drawdown": short})
    text = LL.tier_clause(cache)
    assert text and f"only {N - 1} of the last" in text and f"at least {N} are needed" in text
    assert "$" not in text


# ── long holes (adversarial pass on LEVERAGE_TIER_MIN_USABLE_ROWS, 2026-12-24) ──
# The one-session as-of fallback decides short failures; the coverage count only binds after a
# hole longer than LOOKBACK - N sessions, and then for exactly N - 1 good records after it.

def _sessions_back(end, n):
    """The `n` NYSE sessions ending at `end`, ascending."""
    out, d = [], end
    for _ in range(n):
        out.append(d)
        d = prior_trading_day(d)
    return sorted(out)


def test_a_mid_window_hole_of_lookback_minus_n_sessions_still_reads_measured():
    lb = LEVERAGE_GIVEBACK_LOOKBACK_DAYS
    hole = lb - N                                           # the longest hole N tolerates
    win = _sessions_back(AS_OF, lb)                         # ascending; win[-1] is the as-of
    before, gap, after = win[: lb - hole - 5], win[lb - hole - 5: lb - 5], win[lb - 5:]
    assert len(gap) == hole and win[-1] == AS_OF
    rows = [row(d.isoformat(), 1000.0) for d in before + after]
    out = rd(rows)
    assert out["state"] == "measured" and out["rows_used"] == N
    assert out["as_of"] == "2026-12-23" and out["as_of_fell_back_from"] is None


@pytest.mark.parametrize("extra", [1, 5])
def test_a_longer_hole_reads_unread_for_exactly_n_minus_one_good_records_after_it(extra):
    lb = LEVERAGE_GIVEBACK_LOOKBACK_DAYS
    hole = lb - N + extra                                   # one or more sessions past what N tolerates
    sess = _sessions_back(AS_OF, lb + hole + N)
    pre, post = sess[:lb], sess[lb + hole:]
    assert len(post) == N and post[-1] == AS_OF
    rows = [row(d.isoformat(), 1000.0) for d in pre + post]
    states = []
    for j in range(1, N + 1):                               # j good records after the hole
        nxt = post[j] if j < N else date(2026, 12, 24)
        out = rd(rows, now=datetime(nxt.year, nxt.month, nxt.day, 9, 45, tzinfo=ET))
        assert out["as_of"] == post[j - 1].isoformat()      # the as-of is usable: no fallback
        states.append(out["state"])
    assert states == ["unread"] * (N - 1) + ["measured"]

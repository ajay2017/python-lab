"""LeverageLimits C4a: `equity_drawdown.read` / `tier_ctx` (docs/plans/leverage-limits-b.md; the
2026-12-24 amendments: 21-session window, as-of fallback, chained time-weighted index).

Fixture rows are `{snapshot_date, net_equity, leverage, cash_as_of "<date>T21:00:30Z",
journal_max_trade_id None}`: 21:00:30Z is 16:00:30 EST and 17:00:30 EDT, settled under both."""
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from stock_analyzer import equity_drawdown as ED
from stock_analyzer import market_trend
from stock_analyzer.constants import (
    ACCOUNT_SNAPSHOT_REPAIR_LOOKBACK_DAYS,
    LEVERAGE_GIVEBACK_LOOKBACK_DAYS,
    LEVERAGE_TIER_ASOF_FALLBACK_SESSIONS,
    NYSE_HOLIDAYS,
)
from stock_analyzer.market_time import ET
from stock_analyzer.performance_review import prior_trading_day

pytestmark = pytest.mark.fast

NOW = datetime(2026, 12, 24, 9, 45, tzinfo=ET)          # Thu: as-of = Wed 2026-12-23


def row(d, eq, cash=None, **kw):
    r = {"snapshot_date": d, "net_equity": eq, "leverage": 2.0,
         "cash_as_of": f"{d}T21:00:30Z" if cash is None else cash,
         "journal_max_trade_id": None}
    r.update(kw)
    return r


def rd(rows, flows=(), now=NOW, **kw):
    return ED.read(list(rows), list(flows) if flows is not None else None, now_et=now, **kw)


def back(d, n):
    for _ in range(n):
        d = prior_trading_day(d)
    return d


# ── the as-of session (Plan test 10 / 11) ────────────────────────────────────

def test_exactly_at_the_line_reads_minus_ten():
    out = rd([row("2026-12-10", 1000.0), row("2026-12-23", 900.0)])
    assert out["state"] == "measured" and out["drawdown_pct"] == -10.0
    assert out["peak_date"] == "2026-12-10" and out["as_of"] == "2026-12-23"
    out2 = rd([row("2026-12-10", 1000.0), row("2026-12-23", 900.01)])
    assert out2["drawdown_pct"] > -10.0


def test_evening_after_todays_eod_row_is_unchanged():
    rows = [row("2026-12-10", 1000.0), row("2026-12-21", 900.0)]
    morning = rd(rows, now=datetime(2026, 12, 22, 9, 45, tzinfo=ET))
    evening = rd(rows + [row("2026-12-22", 500.0)], now=datetime(2026, 12, 22, 18, 0, tzinfo=ET))
    assert morning["as_of"] == "2026-12-21"
    assert evening == morning


@pytest.mark.parametrize("now,expected", [
    (datetime(2027, 1, 19, 9, 45, tzinfo=ET), "2027-01-15"),        # Tue after MLK Monday
    (datetime(2026, 12, 28, 9, 45, tzinfo=ET), "2026-12-24"),       # Mon, Fri 12-25 a holiday
    (datetime(2026, 12, 26, 12, 0, tzinfo=ET), "2026-12-24"),       # Saturday
])
def test_as_of_is_the_last_completed_session(now, expected):
    out = rd([row(expected, 1000.0)], now=now)
    assert out["state"] == "measured" and out["as_of"] == expected


def test_missing_previous_session_row_is_unread_with_its_date():
    now = datetime(2026, 12, 22, 9, 45, tzinfo=ET)
    out = rd([row("2026-12-17", 1000.0)], now=now)
    assert out["state"] == "unread" and out["drawdown_pct"] is None
    assert out["why"] == "there is no account record for the Mon Dec 21 close"
    assert out["as_of"] == "2026-12-21"


def test_window_edges_with_the_63_session_lookback():
    assert back(date(2026, 12, 23), 62) == date(2026, 9, 25)
    out = rd([row("2026-09-24", 2000.0), row("2026-09-25", 1000.0), row("2026-12-23", 900.0)],
             lookback=63)
    assert out["peak_date"] == "2026-09-25" and out["drawdown_pct"] == -10.0
    assert out["lookback"] == 63


def test_window_edges_with_the_constant_lookback_and_a_hole():
    start = back(date(2026, 12, 23), LEVERAGE_GIVEBACK_LOOKBACK_DAYS - 1)
    before = back(start, 1)
    out = rd([row(before.isoformat(), 2000.0), row(start.isoformat(), 1000.0),
              row("2026-12-23", 900.0)])
    assert out["peak_date"] == start.isoformat() and out["drawdown_pct"] == -10.0
    # a hole at the window start does not pull the older high in
    hole = rd([row(before.isoformat(), 2000.0), row("2026-12-22", 1000.0),
               row("2026-12-23", 900.0)])
    assert hole["peak_date"] == "2026-12-22"
    assert hole["lookback"] == LEVERAGE_GIVEBACK_LOOKBACK_DAYS


def test_peak_tie_takes_the_latest_date():
    out = rd([row("2026-12-10", 1000.0), row("2026-12-15", 1000.0), row("2026-12-23", 900.0)])
    assert out["peak_date"] == "2026-12-15"
    assert out["peak_sessions_ago"] == 6      # 12-16, 17, 18, 21, 22, 23


def test_rows_after_the_as_of_are_ignored():
    out = rd([row("2026-12-10", 1000.0), row("2026-12-23", 900.0), row("2026-12-24", 5000.0)])
    assert out["peak_date"] == "2026-12-10" and out["as_of"] == "2026-12-23"


# ── the as-of fallback (A2 / A5) ─────────────────────────────────────────────

def _late_buy_frame(book=None, max_id=5):
    df = pd.DataFrame([
        row("2026-12-18", 1000.0),
        row("2026-12-21", 900.0, journal_max_trade_id=max_id,
            book_positions=book if book is not None else {}),
    ])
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
    df = df.iloc[1:].reset_index(drop=True)
    now = datetime(2026, 12, 22, 9, 45, tzinfo=ET)
    out = ED.tier_ctx(df, [], trades, now_et=now)["drawdown"]
    assert out["state"] == "unread"
    assert out["why"] == ("the Mon Dec 21 close record doesn't match the trade journal yet "
                          "(a trade logged after it)")
    df2, trades2 = _late_buy_frame(book={"AAA": {"shares": 10.0, "close": 10.0}}, max_id=6)
    fixed = ED.tier_ctx(df2.iloc[1:].reset_index(drop=True), [], trades2, now_et=now)["drawdown"]
    assert fixed["state"] == "measured" and fixed["as_of"] == "2026-12-21"
    assert fixed["as_of_fell_back_from"] is None


def test_late_sell_leaves_the_peak_search_and_the_next_row_becomes_the_peak():
    """Traded Fri 12-18, logged Mon: the Fri row (a would-be peak) is masked."""
    df = pd.DataFrame([
        row("2026-12-17", 950.0),
        row("2026-12-18", 1000.0, journal_max_trade_id=5,
            book_positions={"AAA": {"shares": 10.0, "close": 10.0}}),
        row("2026-12-23", 900.0),
    ])
    trades = pd.DataFrame([{"id": 6, "ticker": "AAA", "action": "SELL", "shares": 10.0,
                            "price": 10.0, "traded_at": "2026-12-18T19:00:00Z"}])
    out = ED.tier_ctx(df, [], trades, now_et=NOW)["drawdown"]
    assert out["state"] == "measured" and out["peak_date"] == "2026-12-17"
    assert out["drawdown_pct"] == pytest.approx((900.0 / 950.0 - 1) * 100, abs=1e-5)


def test_a_trade_traded_and_logged_today_does_not_mask_the_as_of_row():
    df = pd.DataFrame([
        row("2026-12-17", 1000.0),
        row("2026-12-23", 900.0, journal_max_trade_id=5, book_positions={}),
    ])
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
    out = rd([row("2026-12-10", 1000.0), row("2026-12-17", 900.0), row("2026-12-18", None)],
             now=now, excluded=mismatch)
    assert out["as_of"] == "2026-12-17" and out["as_of_fell_back_from"] == "2026-12-18"


def test_holiday_friday_makes_thursday_the_as_of_not_a_fallback():
    now = datetime(2026, 12, 28, 9, 45, tzinfo=ET)            # Mon; Fri 12-25 is a holiday
    out = rd([row("2026-12-24", 1000.0)], now=now)
    assert out["as_of"] == "2026-12-24" and out["as_of_fell_back_from"] is None


def test_unsettled_as_of_row_falls_back():
    unsettled = row("2026-12-23", 900.0, cash="2026-12-23T17:00:00Z")    # 12:00 ET
    out = rd([row("2026-12-10", 1000.0), row("2026-12-22", 950.0), unsettled])
    assert out["as_of"] == "2026-12-22" and out["as_of_fell_back_from"] == "2026-12-23"
    assert out["fell_back_why"] == ED.FELL_BACK_UNSETTLED


def test_absent_as_of_row_falls_back_and_says_so():
    out = rd([row("2026-12-10", 1000.0), row("2026-12-22", 900.0)])
    assert out["as_of"] == "2026-12-22" and out["fell_back_why"] == ED.FELL_BACK_ABSENT


def test_fallback_and_lookback_come_from_the_constants(monkeypatch):
    rows = [row("2026-12-10", 1000.0), row("2026-12-22", 900.0)]
    monkeypatch.setattr(ED, "LEVERAGE_TIER_ASOF_FALLBACK_SESSIONS", 0)
    assert rd(rows)["state"] == "unread"
    monkeypatch.setattr(ED, "LEVERAGE_TIER_ASOF_FALLBACK_SESSIONS", 2)
    two = rd([row("2026-12-21", 900.0), row("2026-12-10", 1000.0)])
    assert two["state"] == "measured" and two["as_of"] == "2026-12-21"
    monkeypatch.setattr(ED, "LEVERAGE_GIVEBACK_LOOKBACK_DAYS", 2)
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
    out = rd([row("2026-12-18", 100.0), row("2026-12-21", 220.0), row("2026-12-22", 198.0)],
             flows, now=datetime(2026, 12, 23, 9, 45, tzinfo=ET))
    assert out["drawdown_pct"] == -10.0 and out["peak_date"] == "2026-12-21"


def test_withdrawal_after_the_peak_does_not_fail_open():
    flows = [{"flow_date": "2026-12-21", "flow_type": "withdrawal", "amount": 50.0}]
    out = rd([row("2026-12-18", 100.0), row("2026-12-21", 50.0), row("2026-12-22", 45.0)],
             flows, now=datetime(2026, 12, 23, 9, 45, tzinfo=ET))
    assert out["drawdown_pct"] == -10.0


def test_deposit_after_the_peak_does_not_fail_closed_or_open():
    flows = [{"flow_date": "2026-12-21", "flow_type": "deposit", "amount": 100.0}]
    out = rd([row("2026-12-18", 100.0), row("2026-12-21", 199.0), row("2026-12-22", 179.0)],
             flows, now=datetime(2026, 12, 23, 9, 45, tzinfo=ET))
    assert out["peak_date"] == "2026-12-18"
    assert abs(out["drawdown_pct"] - (-10.9548)) < 0.01


def test_no_flows_is_the_plain_ratio_to_the_highest_equity():
    out = rd([row("2026-12-10", 1000.0), row("2026-12-15", 1250.0), row("2026-12-23", 1000.0)])
    assert out["drawdown_pct"] == pytest.approx((1000.0 / 1250.0 - 1) * 100, abs=1e-5)
    assert out["rows_used"] == 3


def test_baseline_and_unknown_flow_types_are_ignored_by_the_read():
    flows = [{"flow_date": "2026-12-21", "flow_type": "baseline", "amount": 999.0},
             {"flow_date": "2026-12-21", "flow_type": "transfer", "amount": 999.0}]
    out = rd([row("2026-12-18", 1000.0), row("2026-12-22", 900.0)], flows,
             now=datetime(2026, 12, 23, 9, 45, tzinfo=ET))
    assert out["drawdown_pct"] == -10.0


def test_a_flow_on_the_peak_row_date_belongs_to_the_peak_not_the_next_step():
    # d0 < flow_date <= d1: a deposit dated on the 2nd row is netted out of that row's step.
    flows = [{"flow_date": "2026-12-22", "flow_type": "deposit", "amount": 500.0}]
    out = rd([row("2026-12-18", 1000.0), row("2026-12-22", 1400.0)], flows,
             now=datetime(2026, 12, 23, 9, 45, tzinfo=ET))
    assert out["drawdown_pct"] == pytest.approx((900.0 / 1000.0 - 1) * 100, abs=1e-5)


# ── NaT / unreadable inputs ──────────────────────────────────────────────────

def test_parse_date_returns_none_for_every_nat_flavour():
    assert ED._parse_date(pd.NaT) is None
    assert ED._parse_date(np.datetime64("NaT")) is None
    assert ED._parse_date(float("nan")) is None
    assert ED._parse_date(pd.Timestamp("2026-12-23 15:00")) == date(2026, 12, 23)


def test_a_nat_snapshot_row_is_skipped_without_raising():
    out = rd([row("2026-12-10", 1000.0), row(pd.NaT, 5000.0), row("2026-12-23", 900.0)])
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
    ({"snapshots_df": [row("2026-12-23", 0.0)]}, ED.WHY_NO_HIGH),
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
    rows = [row("2027-03-10", 1000.0), row("2027-03-12", 900.0)]     # Fri 16:00:30 EST
    assert rd(rows, now=sun)["as_of"] == "2027-03-12"
    assert rd(rows, now=mon)["as_of"] == "2027-03-12"
    tue = datetime(2027, 3, 16, 9, 45, tzinfo=ET)
    edt = rd(rows + [row("2027-03-15", 880.0)], now=tue)              # 21:00:30Z = 17:00 EDT
    assert edt["as_of"] == "2027-03-15" and edt["as_of_fell_back_from"] is None


def test_a_utc_clock_on_a_holiday_evening_reads_the_prior_session():
    utc = datetime(2026, 12, 26, 2, 30, tzinfo=timezone.utc)         # Fri 12-25 21:30 ET
    assert rd([row("2026-12-24", 1000.0)], now=utc)["as_of"] == "2026-12-24"


def test_a_naive_clock_counts_as_eastern():
    naive = datetime(2026, 12, 24, 9, 45)
    assert rd([row("2026-12-23", 1000.0)], now=naive)["as_of"] == "2026-12-23"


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
    df = pd.DataFrame([row("2026-12-10", 1000.0), row("2026-12-23", 900.0)])
    out = ED.tier_ctx(df, [], pd.DataFrame(columns=["id", "traded_at"]), now_et=NOW)["drawdown"]
    assert out["state"] == "measured" and out["drawdown_pct"] == -10.0


def test_unread_ctx_shape():
    out = ED.unread_ctx(ED.WHY_ERROR)
    assert out["drawdown"]["state"] == "unread" and out["drawdown"]["why"] == ED.WHY_ERROR

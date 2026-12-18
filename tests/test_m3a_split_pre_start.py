"""M3a (SplitPreBuyDatedAfterEx): `stock_analyzer/split_pre_start.py` and its wiring.

docs/plans/m3-history.md section 1, section 3 S1 + S2, section 8 "M3a".

A pre-split BUY logged with a date AFTER the split's ex-date reads as already split:
`split_basis.by_ticker` sets the position start to that date and `pending` keeps only
splits dated on or after it, so no flag and the cost reads N x high.

  * S1 (log time): `pre_split_price` names a split just before the trade date when the
    typed price matches the day's band x the split ratio.
  * S2 (split card): `pending_pre_start` flags only on broker evidence (a complete
    snapshot from on or after the ex-date showing journal shares x ratio).
"""
import itertools
import re
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import split_basis as sb
from stock_analyzer import split_detector as sd
from stock_analyzer import split_pre_start as sps
from stock_analyzer import trade_entry_checks as tec
from stock_analyzer.constants import (
    BROKER_DRIFT_SHARE_TOL, SPLIT_BASIS_SHARE_AGREE_FLOOR_SH, SPLIT_PRE_START_WINDOW_DAYS,
    SPLIT_PREVIEW_RATIO_REL_TOL, TRADE_LOG_PRICE_BAND_TOL_PCT,
    TRADE_LOG_PRICE_CHECK_MAX_AGE_DAYS)

_ROOT = Path(__file__).resolve().parent.parent
W = SPLIT_PRE_START_WINDOW_DAYS
TOL = TRADE_LOG_PRICE_BAND_TOL_PCT / 100.0

TODAY = date(2026, 12, 14)


@pytest.fixture(autouse=True)
def _pinned_today(monkeypatch):
    monkeypatch.setattr(sd, "_today_et", lambda: TODAY)


def _splits(*pairs, tz="America/New_York"):
    idx = pd.DatetimeIndex([p[0] for p in pairs], tz=tz)
    return pd.Series([float(p[1]) for p in pairs], index=idx)


def _j(*rows):
    ids = itertools.count(1)
    return pd.DataFrame(
        [{"id": next(ids), "ticker": t, "action": a, "shares": s, "price": p, "traded_at": ts}
         for (t, a, s, p, ts) in rows],
        columns=["id", "ticker", "action", "shares", "price", "traded_at"])


# ── constant ─────────────────────────────────────────────────────────────────

def test_window_constant_is_ten():
    assert SPLIT_PRE_START_WINDOW_DAYS == 10


# ── splits_in_window ─────────────────────────────────────────────────────────

EXD = date(2026, 12, 1)


def test_window_low_end_exclusive_high_end_per_flag():
    end = date(2026, 12, 11)           # EX is exactly W = 10 days before
    s = _splits(("2026-12-01", 2.0))
    assert len(sps.splits_in_window(s, end, W, include_end=True)) == 0   # d == end - W: out
    end = date(2026, 12, 10)           # W - 1 days before: in
    assert len(sps.splits_in_window(s, end, W, include_end=True)) == 1


def test_window_include_end_flag():
    s = _splits(("2026-12-08", 2.0))
    assert len(sps.splits_in_window(s, date(2026, 12, 8), W, include_end=True)) == 1
    assert len(sps.splits_in_window(s, date(2026, 12, 8), W, include_end=False)) == 0
    assert len(sps.splits_in_window(s, date(2026, 12, 9), W, include_end=False)) == 1


def test_window_after_end_excluded():
    s = _splits(("2026-12-09", 2.0))
    assert len(sps.splits_in_window(s, date(2026, 12, 8), W, include_end=True)) == 0


def test_window_unreadable_date_is_none_never_skipped():
    s = pd.Series([2.0], index=[pd.NaT])
    assert sps.splits_in_window(s, date(2026, 12, 8), W, include_end=True) is None


def test_window_ignores_zero_and_nonfinite_ratios():
    s = _splits(("2026-12-05", 0.0), ("2026-12-06", float("nan")), ("2026-12-07", 2.0))
    out = sps.splits_in_window(s, date(2026, 12, 8), W, include_end=True)
    assert list(out) == [2.0]


def test_window_none_and_non_series_input():
    assert sps.splits_in_window(None, date(2026, 12, 8), W, include_end=True) is None
    assert sps.splits_in_window([2.0], date(2026, 12, 8), W, include_end=True) is None
    assert sps.splits_in_window(_splits(("2026-12-05", 2.0)), None, W, include_end=True) is None


def test_window_empty_series_is_empty_not_none():
    out = sps.splits_in_window(pd.Series(dtype=float), date(2026, 12, 8), W, include_end=True)
    assert out is not None and out.empty


# ── S1: pre_split_price ──────────────────────────────────────────────────────

BAR = {"low": 100.0, "high": 110.0}     # post-split basis
TD = date(2026, 12, 8)                   # Tuesday
SPL = _splits(("2026-12-05", 2.0))       # 2:1, ex Friday Dec 5 (3 days before)


def _ps(price, bar=BAR, splits=SPL, td=TD):
    return sps.pre_split_price(price, bar, splits, td)


def test_s1_price_inside_pre_split_band_matches():
    out = _ps(205.0)
    assert out["state"] == "match"
    assert out["ratio"] == 2.0 and out["ratio_str"] == "2:1"
    assert out["split_date"] == date(2026, 12, 5)


def test_s1_both_edges_of_the_scaled_band_match_and_just_past_does_not():
    lo = round(100.0 * (1 - TOL) * 2.0, 6)
    hi = round(110.0 * (1 + TOL) * 2.0, 6)
    assert _ps(lo)["state"] == "match"
    assert _ps(hi)["state"] == "match"
    assert _ps(lo - 0.01)["state"] == "no"
    assert _ps(hi + 0.01)["state"] == "no"


def test_s1_split_on_the_trade_date_counts_w_plus_days_before_does_not():
    on = _splits(("2026-12-08", 2.0))
    assert _ps(205.0, splits=on)["state"] == "match"
    just_in = _splits(("2026-11-29", 2.0))          # 9 days before 12-08
    assert _ps(205.0, splits=just_in)["state"] == "match"
    out = _splits(("2026-11-28", 2.0))              # exactly W days before: out
    assert _ps(205.0, splits=out)["state"] == "no"
    out2 = _splits(("2026-11-27", 2.0))             # W + 1
    assert _ps(205.0, splits=out2)["state"] == "no"


def test_s1_reverse_split():
    rev = _splits(("2026-12-05", 0.1))              # 1:10
    out = sps.pre_split_price(10.5, {"low": 100.0, "high": 110.0}, rev, TD)
    assert out["state"] == "match" and out["ratio_str"] == "1:10"
    assert sps.pre_split_price(205.0, BAR, rev, TD)["state"] == "no"


def test_s1_two_splits_in_window_use_the_combined_ratio():
    two = _splits(("2026-12-02", 2.0), ("2026-12-05", 3.0))
    out = _ps(6 * 105.0, splits=two)
    assert out["state"] == "match" and out["ratio"] == 6.0
    assert out["split_date"] == date(2026, 12, 5)


def test_s1_no_window_split_is_no():
    assert _ps(205.0, splits=pd.Series(dtype=float))["state"] == "no"
    assert _ps(205.0, splits=_splits(("2026-12-09", 2.0)))["state"] == "no"


def test_s1_ratio_near_one_is_no():
    near = _splits(("2026-12-05", 1.005))
    assert _ps(105.0, splits=near)["state"] == "no"


def test_s1_unchecked_cases():
    assert _ps(205.0, splits=None)["state"] == "unchecked"
    assert _ps(205.0, bar=None)["state"] == "unchecked"
    assert _ps(205.0, bar={"low": 0, "high": 5})["state"] == "unchecked"
    assert _ps(float("nan"))["state"] == "unchecked"
    assert _ps(-3.0)["state"] == "unchecked"
    bad = pd.Series([2.0], index=[pd.NaT])
    assert _ps(205.0, splits=bad)["state"] == "unchecked"
    for k in ("ratio", "ratio_str", "split_date"):
        assert _ps(205.0, splits=None)[k] is None


# ── S1: wiring in trade_entry_checks ─────────────────────────────────────────

def _hist(rows):
    """rows = (date_str, low, high, split) -> an unadjusted-history-shaped frame."""
    idx = pd.DatetimeIndex([r[0] for r in rows], tz="America/New_York")
    return pd.DataFrame({"Low": [r[1] for r in rows], "High": [r[2] for r in rows],
                         "Stock Splits": [r[3] for r in rows]}, index=idx)


def test_history_period_covers_max_age_plus_window():
    need = TRADE_LOG_PRICE_CHECK_MAX_AGE_DAYS + SPLIT_PRE_START_WINDOW_DAYS + 1
    assert need == 46
    assert tec.price_check_history_period() == "3mo"
    # the period must span the whole need
    days = dict(tec._YF_PERIOD_DAYS)[tec.price_check_history_period()]
    assert days >= need


def test_history_splits_reads_nonzero_split_rows_by_et_date():
    h = _hist([("2026-12-04", 90, 95, 0.0), ("2026-12-05", 100, 110, 2.0),
               ("2026-12-08", 100, 110, 0.0)])
    s = tec.history_splits(h)
    assert list(s) == [2.0]
    assert sd._index_date(s.index[0]) == date(2026, 12, 5)


def test_history_splits_none_when_unreadable():
    assert tec.history_splits(None) is None
    assert tec.history_splits(pd.DataFrame()) is None
    nosplit = _hist([("2026-12-05", 100, 110, 0.0)]).drop(columns=["Stock Splits"])
    assert tec.history_splits(nosplit) is None
    # a frame with an unreadable index
    bad = pd.DataFrame({"Stock Splits": [2.0]}, index=["not a date"])
    assert tec.history_splits(bad) is None


def test_history_splits_empty_series_when_no_split_rows():
    s = tec.history_splits(_hist([("2026-12-05", 100, 110, 0.0)]))
    assert s is not None and s.empty


def test_history_without_split_column_is_unchecked_never_match_or_no():
    nosplit = _hist([("2026-12-05", 100, 110, 0.0)]).drop(columns=["Stock Splits"])
    out = sps.pre_split_price(205.0, BAR, tec.history_splits(nosplit), TD)
    assert out["state"] == "unchecked"


def _band(price, bar=BAR, td=TD):
    return tec.price_band_finding(price, td, bar, date(2026, 12, 14))


def test_finding_is_a_tick_naming_the_split():
    pre = _ps(205.0)
    band = _band(205.0)
    assert band["state"] == "outside"
    f = tec.price_band_entry_finding(band, 205.0, TD, pre_split=pre)
    assert f["kind"] == tec.KIND_PRE_SPLIT_PRICE == "PRE_SPLIT_PRICE"
    assert f["severity"] == tec.SEV_TICK and f["group"] == tec.GROUP_PRICE
    t = f["text"]
    assert "$205.00 is outside Tue Dec 8's trading range ($100.00 – $110.00, with 1% leeway)" in t
    assert "2:1 stock split (ex-date Sat Dec 5)" in t
    assert "real fill date from Robinhood" in t and "tick only if this price really is from" in t


def test_finding_unchanged_without_a_match():
    band = _band(205.0)
    plain = tec.price_band_entry_finding(band, 205.0, TD)
    assert plain["kind"] == tec.KIND_PRICE_OUTSIDE_RANGE
    for pre in (None, {"state": "no"}, {"state": "unchecked"}, "x"):
        assert tec.price_band_entry_finding(band, 205.0, TD, pre_split=pre) == plain


def test_finding_in_band_is_none_even_with_a_match_dict():
    band = _band(105.0)
    assert tec.price_band_entry_finding(band, 105.0, TD, pre_split={"state": "match"}) is None


def test_split_after_the_trade_date_too_keeps_the_unchecked_path():
    h = _hist([("2026-12-05", 100, 110, 2.0), ("2026-12-10", 50, 55, 2.0)])
    bar, why = tec.bar_for_price_check(TD, date(2026, 12, 14), h, {"low": 100, "high": 110})
    assert bar is None and why == tec.REASON_SPLIT_SINCE


# ── S2: pending_pre_start ────────────────────────────────────────────────────

START = date(2026, 12, 8)               # first BUY, Tuesday; ex-date Sat Dec 5
LAST_TRADE = pd.Timestamp("2026-12-08T15:00:00", tz="UTC")     # the journal's latest row
BASIS = {"start": START, "journal_ratio": 1.0, "shares": 10.0, "recorded_through": None,
         "last_trade_at": LAST_TRADE}


def _snap(n=20.0, captured="2026-12-09T21:00:00+00:00", ok=True, ticker="AAA", positions=None):
    return {"positions": positions if positions is not None else {ticker: n},
            "all_accounts_ok": ok, "captured_at": captured, "account_ids": ["x"], "kinds": {}}


def _pp(basis=BASIS, splits=SPL, snap=None, ticker="AAA", pending=()):
    return sps.pending_pre_start(ticker, basis, splits, snap if snap is not None else _snap(),
                                 pending_imports=list(pending) if pending is not None else None)


def test_s2_broker_equals_journal_is_none():
    out = _pp(snap=_snap(n=10.0))
    assert out["state"] == "none" and out["splits"].empty


def test_s2_broker_equals_journal_times_ratio_flags():
    out = _pp(snap=_snap(n=20.0))
    assert out["state"] == "flag"
    assert list(out["splits"]) == [2.0]
    assert out["broker_shares"] == 20.0 and out["journal_shares"] == 10.0
    assert out["start"] == START and out["captured"] == date(2026, 12, 9)


def test_s2_agreement_tolerance_edge_both_sides():
    j = 1000.0
    basis = dict(BASIS, shares=j)
    b0 = j * 2.0
    tol = max(SPLIT_BASIS_SHARE_AGREE_FLOOR_SH, SPLIT_PREVIEW_RATIO_REL_TOL * b0)   # 10.0
    assert _pp(basis=basis, snap=_snap(n=b0 + tol - 0.5))["state"] == "flag"
    assert _pp(basis=basis, snap=_snap(n=b0 - tol + 0.5))["state"] == "flag"
    assert _pp(basis=basis, snap=_snap(n=b0 + tol + 5.0))["state"] == "none"
    assert _pp(basis=basis, snap=_snap(n=b0 - tol - 5.0))["state"] == "none"


def test_s2_floor_tolerance_for_small_positions():
    basis = dict(BASIS, shares=1.0)
    assert _pp(basis=basis, snap=_snap(n=2.005))["state"] == "flag"     # within the 0.01 floor
    assert _pp(basis=basis, snap=_snap(n=2.5))["state"] == "none"


def test_s2_broker_differs_from_journal_but_not_by_the_ratio_is_none():
    assert _pp(snap=_snap(n=14.0))["state"] == "none"


def test_s2_journal_drift_tolerance_reads_as_equal():
    out = _pp(snap=_snap(n=10.0 + BROKER_DRIFT_SHARE_TOL))
    assert out["state"] == "none"


@pytest.mark.parametrize("snap", [
    None, "x", {}, _snap(ok=False), _snap(ok=None), _snap(captured="2026-12-04T21:00:00+00:00"),
    _snap(captured=None), _snap(captured="garbage"), _snap(positions={"BBB": 20.0}),
    _snap(positions="nope"), _snap(positions={"AAA": None}), _snap(positions={"AAA": "x"}),
])
def test_s2_unchecked_when_snapshot_missing_partial_older_or_unreadable(snap):
    out = sps.pending_pre_start("AAA", BASIS, SPL, snap, pending_imports=[])
    assert out["state"] == "unchecked" and out["splits"].empty


def test_s2_snapshot_before_the_ex_date_is_unchecked_even_with_an_early_last_trade():
    early = dict(BASIS, last_trade_at=pd.Timestamp("2026-12-01T00:00:00", tz="UTC"))
    assert _pp(basis=early, snap=_snap(captured="2026-12-05T21:00:00+00:00"))["state"] == "flag"
    assert _pp(basis=early, snap=_snap(captured="2026-12-04T21:00:00+00:00"))["state"] == "unchecked"


def test_s2_ticker_key_is_upper_cased():
    out = sps.pending_pre_start("aaa", BASIS, SPL, _snap(positions={"AAA": 20.0}),
                                pending_imports=[])
    assert out["state"] == "flag"


def test_s2_none_cases_no_window_split_or_no_basis():
    assert _pp(splits=pd.Series(dtype=float))["state"] == "none"
    assert _pp(splits=_splits(("2026-12-08", 2.0)))["state"] == "none"       # on start: S2 excludes
    assert _pp(splits=_splits(("2026-11-28", 2.0)))["state"] == "none"       # W days before: out
    assert _pp(splits=_splits(("2026-12-05", 1.004)))["state"] == "none"
    assert _pp(basis=None)["state"] == "none"
    assert _pp(basis={"start": None, "shares": 10.0})["state"] == "none"
    assert _pp(basis={"start": START, "shares": 0.0})["state"] == "none"


def test_s2_unreadable_split_date_is_unchecked():
    bad = pd.Series([2.0], index=[pd.NaT])
    assert _pp(splits=bad)["state"] == "unchecked"
    assert _pp(splits=None)["state"] == "unchecked"


def test_s2_reverse_split_flags_on_fewer_shares():
    basis = dict(BASIS, shares=100.0)
    out = _pp(basis=basis, splits=_splits(("2026-12-05", 0.1)), snap=_snap(n=10.0))
    assert out["state"] == "flag"


@pytest.mark.parametrize("ex, start, cap", [
    ("2026-11-30", date(2026, 12, 3), "2026-12-01T21:00:00+00:00"),     # EST
    ("2027-03-15", date(2027, 3, 18), "2027-03-16T21:00:00+00:00"),     # EDT
])
def test_s2_ex_date_in_est_and_edt(ex, start, cap):
    last = pd.Timestamp(start.isoformat() + "T15:00:00", tz="UTC") - pd.Timedelta(days=5)
    basis = dict(BASIS, start=start, last_trade_at=last)
    s = _splits((ex, 2.0))
    assert _pp(basis=basis, splits=s, snap=_snap(captured=cap))["state"] == "flag"
    # a snapshot taken the evening before the ex-date is older than it
    before = (pd.Timestamp(ex) - pd.Timedelta(days=1)).strftime("%Y-%m-%dT22:00:00+00:00")
    assert _pp(basis=basis, splits=s, snap=_snap(captured=before))["state"] == "unchecked"


def test_s2_snapshot_late_evening_utc_is_the_et_date():
    # 2026-12-05 01:00 UTC is Thu Dec 4 20:00 ET: before the Dec 5 ex-date
    early = dict(BASIS, last_trade_at=pd.Timestamp("2026-12-01T00:00:00", tz="UTC"))
    out = _pp(basis=early, snap=_snap(captured="2026-12-05T01:00:00+00:00"))
    assert out["state"] == "unchecked"


# ── S2: the snapshot must be newer than the journal's latest trade ───────────

def test_s2_stale_snapshot_after_a_later_sell_is_unchecked_not_a_false_flag():
    # reviewer's probe: real post-split BUY 10 on 12-08, a SELL of 5 on 12-16 10:15 ET; the
    # 12-15 18:00 ET snapshot still shows 10 = journal 5 x 2
    j = _j(("AAA", "BUY", 10.0, 100.0, "2026-12-08T15:00:00+00:00"),
           ("AAA", "SELL", 5.0, 55.0, "2026-12-16T15:15:00+00:00"))
    basis = sb.by_ticker(j)["AAA"]
    assert basis["shares"] == 5.0
    stale = _snap(n=10.0, captured="2026-12-15T23:00:00+00:00")
    out = sps.pending_pre_start("AAA", basis, SPL, stale, pending_imports=[])
    assert out["state"] == "unchecked" and out["splits"].empty
    # detect_split_adjustment: no flag, and the name is said to be unchecked
    unchecked = []
    assert _detect(journal=j, shares=5.0, price=52.0, snap=stale, unchecked=unchecked) is None
    assert unchecked == ["AAA"]
    # the same journal with a snapshot taken after the SELL: broker 5 = journal 5 -> none
    fresh = _snap(n=5.0, captured="2026-12-16T21:00:00+00:00")
    assert sps.pending_pre_start("AAA", basis, SPL, fresh, pending_imports=[])["state"] == "none"
    unchecked = []
    assert _detect(journal=j, shares=5.0, price=52.0, snap=fresh, unchecked=unchecked) is None
    assert unchecked == []


def test_s2_reverse_split_add_with_a_stale_snapshot_is_unchecked():
    # 1:2 reverse split ex 12-05 (r = 0.5); real post-split BUY 20 on 12-08; an add of 20 more
    # on 12-16 doubles the position (journal 40); the snapshot still shows 20 = 40 x 0.5
    rev = _splits(("2026-12-05", 0.5))
    j = _j(("AAA", "BUY", 20.0, 100.0, "2026-12-08T15:00:00+00:00"),
           ("AAA", "BUY", 20.0, 140.0, "2026-12-16T15:15:00+00:00"))
    basis = sb.by_ticker(j)["AAA"]
    stale = _snap(n=20.0, captured="2026-12-15T23:00:00+00:00")
    assert sps.pending_pre_start("AAA", basis, rev, stale,
                                 pending_imports=[])["state"] == "unchecked"
    fresh = _snap(n=40.0, captured="2026-12-16T21:00:00+00:00")
    assert sps.pending_pre_start("AAA", basis, rev, fresh, pending_imports=[])["state"] == "none"


def test_s2_snapshot_captured_exactly_at_the_last_trade_instant_is_unchecked():
    at = "2026-12-08T15:00:00+00:00"
    assert _pp(snap=_snap(captured=at))["state"] == "unchecked"
    assert _pp(snap=_snap(captured="2026-12-08T15:00:01+00:00"))["state"] == "flag"


def test_s2_true_pre_split_case_with_a_snapshot_after_the_last_trade_still_flags():
    j = _j(("AAA", "BUY", 10.0, 100.0, "2026-12-08T15:00:00+00:00"))
    basis = sb.by_ticker(j)["AAA"]
    out = sps.pending_pre_start("AAA", basis, SPL, _snap(n=20.0), pending_imports=[])
    assert out["state"] == "flag"


def test_s2_unreadable_last_trade_instant_or_snapshot_time_is_unchecked():
    assert _pp(basis=dict(BASIS, last_trade_at=None))["state"] == "unchecked"
    no_key = {k: v for k, v in BASIS.items() if k != "last_trade_at"}
    assert _pp(basis=no_key)["state"] == "unchecked"
    assert _pp(basis=dict(BASIS, last_trade_at=pd.NaT))["state"] == "unchecked"
    assert _pp(snap=_snap(captured="garbage"))["state"] == "unchecked"


def test_by_ticker_last_trade_at_is_the_latest_row_of_the_whole_ticker_history():
    j = _j(("AAA", "BUY", 10.0, 100.0, "2026-11-01T15:00:00+00:00"),
           ("AAA", "SELL", 10.0, 105.0, "2026-11-02T15:00:00+00:00"),      # closed once
           ("AAA", "BUY", 10.0, 100.0, "2026-12-08T15:00:00+00:00"),
           ("AAA", "SELL", 5.0, 55.0, "2026-12-16T15:15:00+00:00"),
           ("BBB", "BUY", 3.0, 10.0, "2026-12-20T15:00:00+00:00"))
    b = sb.by_ticker(j)
    assert b["AAA"]["last_trade_at"] == pd.Timestamp("2026-12-16T15:15:00", tz="UTC")
    assert b["BBB"]["last_trade_at"] == pd.Timestamp("2026-12-20T15:00:00", tz="UTC")
    # an unreadable time on any row of the ticker makes it None; other tickers are unaffected
    bad = _j(("AAA", "BUY", 10.0, 100.0, "2026-12-08T15:00:00+00:00"),
             ("AAA", "SELL", 2.0, 100.0, "garbage"),
             ("BBB", "BUY", 3.0, 10.0, "2026-12-20T15:00:00+00:00"))
    b2 = sb.by_ticker(bad)
    assert b2["AAA"]["last_trade_at"] is None
    assert b2["BBB"]["last_trade_at"] == pd.Timestamp("2026-12-20T15:00:00", tz="UTC")
    # existing keys are untouched
    assert set(b["AAA"]) == {"start", "journal_ratio", "shares", "recorded_through",
                             "last_trade_at"}


# ── S2: an unconfirmed Robinhood fill (Pending Imports) ──────────────────────

def _pend(ticker="AAA", day="2026-12-16", action="BUY", status="pending"):
    row = {"ticker": ticker, "action": action, "trade_date": day}
    if status is not None:
        row["status"] = status
    return row


def test_s2_pending_import_dated_on_or_after_start_is_unchecked():
    assert _pp(pending=[_pend(day="2026-12-16")])["state"] == "unchecked"
    assert _pp(pending=[_pend(day="2026-12-08")])["state"] == "unchecked"      # == start
    assert _pp(pending=[_pend(ticker=" aaa ", day="2026-12-16")])["state"] == "unchecked"
    assert _pp(pending=[_pend(status=None)])["state"] == "unchecked"           # no status key


def test_s2_pending_import_before_start_or_other_ticker_or_other_status_does_not_block():
    assert _pp(pending=[_pend(day="2026-12-05")])["state"] == "flag"   # the pre-split fill itself
    assert _pp(pending=[_pend(ticker="BBB", day="2026-12-16")])["state"] == "flag"
    assert _pp(pending=[_pend(status="logged")])["state"] == "flag"
    assert _pp(pending=[])["state"] == "flag"


def test_s2_pending_imports_none_or_unreadable_row_is_unchecked():
    assert _pp(pending=None)["state"] == "unchecked"
    assert _pp(pending=[_pend(day="garbage")])["state"] == "unchecked"
    assert _pp(pending=[_pend(day=None)])["state"] == "unchecked"
    # an unreadable date on ANOTHER ticker's row does not matter
    assert _pp(pending=[_pend(ticker="BBB", day="garbage")])["state"] == "flag"


def test_s2_default_pending_imports_none_means_unchecked():
    out = sps.pending_pre_start("AAA", BASIS, SPL, _snap(n=20.0))
    assert out["state"] == "unchecked"


# ── S2: detect_split_adjustment / detect_portfolio_splits ────────────────────

JOURNAL = _j(("AAA", "BUY", 10.0, 100.0, "2026-12-08T15:00:00+00:00"))
HOLD = pd.DataFrame([{"Ticker": "AAA", "Shares": 10.0, "Avg Cost ($)": 100.0}])


def _detect(journal=JOURNAL, splits=SPL, shares=10.0, cost=100.0, price=52.0, snap=None,
            pending_imports=(), **kw):
    bases = sb.by_ticker(journal)
    return sd.detect_split_adjustment(
        "AAA", shares, cost, price, splits=splits,
        recorded_through=sd.recorded_through_by_ticker(journal).get("AAA"),
        basis=bases.get("AAA"), basis_known=True, broker_snapshot=snap,
        pending_imports=(list(pending_imports) if pending_imports is not None else None), **kw)


def test_detect_without_broker_snapshot_is_unchanged_and_not_unchecked():
    # no snapshot -> S2 cannot flag; the name is recorded as unchecked
    unchecked = []
    assert _detect(unchecked=unchecked) is None
    assert unchecked == ["AAA"]


def test_detect_flags_with_basis_reason_pre_start():
    flag = _detect(snap=_snap(n=20.0))
    assert flag is not None
    assert flag["basis_reason"] == "pre_start"
    assert flag["pre_start_broker_shares"] == 20.0 and flag["pre_start_journal_shares"] == 10.0
    assert flag["position_start"] == START
    assert flag["split_ratio"] == 2.0 and flag["ratio_str"] == "2:1"
    assert flag["split_date"] == date(2026, 12, 5)
    assert flag["adj_shares"] == 20.0 and flag["adj_avg_cost"] == 50.0


def test_detect_broker_equals_journal_never_flags():
    unchecked = []
    assert _detect(snap=_snap(n=10.0), unchecked=unchecked) is None
    assert unchecked == []


def test_detect_price_distortion_still_gates_the_flag():
    # price 100 against cost 100: no distortion, S2 never runs
    unchecked = []
    assert _detect(price=100.0, snap=_snap(n=20.0), unchecked=unchecked) is None
    assert unchecked == []


def test_detect_adj_distance_still_applies_after_a_flag():
    assert _detect(price=500.0, snap=_snap(n=20.0)) is None       # 50 vs 500: > 60% away


def test_detect_holdings_not_matching_journal_never_consults_s2():
    unchecked = []
    # the replay is no basis for this name: the old date rule decides (it flags every split in
    # the window, as before M3a), and S2 is never consulted
    out = _detect(shares=14.0, snap=_snap(n=20.0), unchecked=unchecked)
    assert out is not None and "basis_reason" not in out
    assert unchecked == []
    out = _detect(shares=14.0, snap=None, unchecked=unchecked)
    assert unchecked == []


def test_detect_unchecked_when_snapshot_older_than_ex_date():
    unchecked = []
    out = _detect(snap=_snap(n=20.0, captured="2026-12-04T21:00:00+00:00"), unchecked=unchecked)
    assert out is None and unchecked == ["AAA"]


def test_detect_unchecked_with_a_pending_import_or_unread_pending_imports():
    u1, u2 = [], []
    assert _detect(snap=_snap(n=20.0), pending_imports=[_pend(day="2026-12-09")],
                   unchecked=u1) is None and u1 == ["AAA"]
    assert _detect(snap=_snap(n=20.0), pending_imports=None, unchecked=u2) is None
    assert u2 == ["AAA"]


def test_no_second_flag_after_apply():
    # Apply wrote SPLIT 20 @ 50 on 12-10: the journal replay now holds the ratio
    applied = _j(("AAA", "BUY", 10.0, 100.0, "2026-12-08T15:00:00+00:00"),
                 ("AAA", "SPLIT", 20.0, 50.0, "2026-12-10T15:00:00+00:00"))
    unchecked = []
    after = _snap(n=20.0, captured="2026-12-10T21:00:00+00:00")     # taken after the SPLIT row
    out = _detect(journal=applied, shares=20.0, cost=50.0, price=52.0,
                  snap=after, unchecked=unchecked)
    assert out is None and unchecked == []
    # and with an adjusted holding at a >= 35% distorted price the replay still reads as ratio-held
    out2 = _detect(journal=applied, shares=20.0, cost=50.0, price=20.0,
                   snap=after, unchecked=unchecked)
    assert out2 is None and unchecked == []
    # a snapshot older than the SPLIT row is "couldn't check", never a second flag
    out3 = _detect(journal=applied, shares=20.0, cost=50.0, price=20.0,
                   snap=_snap(n=20.0), unchecked=unchecked)
    assert out3 is None


def test_detect_already_in_scope_split_still_flags_without_s2():
    # BUY dated BEFORE the ex-date: the existing path flags it, no snapshot needed
    j = _j(("AAA", "BUY", 10.0, 100.0, "2026-12-03T15:00:00+00:00"))
    out = _detect(journal=j, snap=None)
    assert out is not None and "basis_reason" not in out


def test_detect_signatures_take_the_snapshot_and_unchecked_list():
    import inspect
    for fn in (sd.detect_portfolio_splits, sd.detect_split_adjustment):
        sig = inspect.signature(fn)
        assert "broker_snapshot" in sig.parameters and "unchecked" in sig.parameters


def test_detect_portfolio_splits_end_to_end(monkeypatch):
    monkeypatch.setattr(sd, "fetch_splits", lambda t, lb=730: SPL)
    unchecked = []
    out = sd.detect_portfolio_splits(
        HOLD, {"AAA": {"price": 52.0}}, trades_df=JOURNAL,
        broker_snapshot=_snap(n=20.0), pending_imports=[], unchecked=unchecked)
    assert len(out) == 1 and out[0]["basis_reason"] == "pre_start" and unchecked == []
    out = sd.detect_portfolio_splits(
        HOLD, {"AAA": {"price": 52.0}}, trades_df=JOURNAL,
        broker_snapshot=None, pending_imports=[], unchecked=unchecked)
    assert out == [] and unchecked == ["AAA"]
    unchecked = []
    out = sd.detect_portfolio_splits(      # pending imports unread (None): never flags
        HOLD, {"AAA": {"price": 52.0}}, trades_df=JOURNAL,
        broker_snapshot=_snap(n=20.0), pending_imports=None, unchecked=unchecked)
    assert out == [] and unchecked == ["AAA"]


# ── text builders ────────────────────────────────────────────────────────────

FLAG = {"ticker": "AAA", "basis_reason": "pre_start", "ratio_str": "2:1",
        "split_date": date(2026, 12, 5), "position_start": date(2026, 12, 8),
        "pre_start_broker_shares": 20.0, "pre_start_journal_shares": 10.0}


def test_card_line_text():
    t = sps.card_line(FLAG)
    assert t == ("Your journal's first AAA buy is dated Tue Dec 8, after this split's ex-date "
                 "(Sat Dec 5), but Robinhood holds 20 shares, 10 × 2:1: that buy was most "
                 "likely made before the split. Apply records the split; the buy keeps its "
                 "logged date.")
    assert "$" not in t


def test_apply_note_text():
    t = sps.apply_note(FLAG)
    assert t == ("Past daily account figures from Tue Dec 8 until you Apply keep the old "
                 "share count.")
    assert "$" not in t


def test_text_builders_empty_for_a_regular_flag():
    assert sps.card_line({"ticker": "AAA"}) == ""
    assert sps.apply_note({"ticker": "AAA"}) == ""
    assert sps.card_line(None) == ""


def test_unchecked_caption():
    t = sps.unchecked_caption(["AAA", "bbb"])
    assert t == ("Couldn't check AAA, BBB for a split just before its position began: no "
                 "complete Robinhood snapshot taken after both the split and your latest trade "
                 "in the name, or a Robinhood fill is still waiting in \U0001F4E5 Pending Imports.")
    assert sps.unchecked_caption([]) == "" and sps.unchecked_caption(None) == ""
    assert "$" not in t


# ── wiring pins (no test imports app.py: source-level) ───────────────────────

def _src(rel):
    return (_ROOT / rel).read_text(encoding="utf-8")


def _call_text(src, marker):
    """The argument text of the call that starts at `marker` (its FIRST "(" up to the balanced
    close paren)."""
    i = src.index(marker) + marker.index("(")
    depth = 0
    for j in range(i, len(src)):
        c = src[j]
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return src[i:j + 1]
    raise AssertionError("unbalanced call")


def _missing(src, marker, needles):
    call = _call_text(src, marker)
    return [n for n in needles if n not in call]


_HOME = ("_sp_new = detect_portfolio_splits(",
         ("broker_snapshot=_sp_snap", "pending_imports=_sp_pending", "unchecked=_sp_pre_unchecked"))
_RISK = ("_fs_sp_all = detect_portfolio_splits(",
         ("broker_snapshot=_fs_snap", "pending_imports=_fs_pending", "unchecked=_fs_unchecked"))
_HEADLESS_DETECT = ("split_detector.detect_split_adjustment(",
                    ("broker_snapshot=broker_snapshot", "pending_imports=pending_imports"))
_HEADLESS_CALL = ("_compute_split_flagged(\n            _split_rows_raw(",
                  ("broker_snapshot=_split_snap", "pending_imports=_split_pending"))
_PINS = (("app.py",) + _HOME, ("app.py",) + _RISK,
         ("stock_analyzer/headless_alert_engine.py",) + _HEADLESS_DETECT,
         ("stock_analyzer/headless_alert_engine.py",) + _HEADLESS_CALL)


@pytest.mark.parametrize("rel, marker, needles", _PINS)
def test_callers_pass_the_same_snapshot_and_pending_imports(rel, marker, needles):
    assert _missing(_src(rel), marker, needles) == []


@pytest.mark.parametrize("rel, marker, needles", _PINS)
def test_each_caller_pin_fails_when_its_kwarg_is_removed(rel, marker, needles):
    src = _src(rel)
    for n in needles:
        call = _call_text(src, marker)
        mutated = src.replace(call, call.replace(n, "", 1), 1)
        assert _missing(mutated, marker, needles) == [n]


def test_headless_loads_both_inputs_once_guarded():
    src = _src("stock_analyzer/headless_alert_engine.py")
    assert src.count("_split_snap = db.load_broker_position_snapshot()") == 1
    assert src.count("_split_pending = db.load_snaptrade_pending_imports_or_none()") == 1


def test_home_and_risk_analysis_share_the_cache_key_helper():
    app = _src("app.py")
    assert "split_pre_start.cache_keys(_today_et(), _sp_snap)" in app
    assert "split_pre_start.cache_keys(_today_et(), _fs_snap)" in app
    assert 'f"_split_check_{_today_et()}"' not in app


def test_cache_keys_carry_the_snapshot_identity_and_start_with_the_apply_prefix():
    k1, u1 = sps.cache_keys(date(2026, 12, 16), {"captured_at": "2026-12-16T17:00:00+00:00"})
    k2, _ = sps.cache_keys(date(2026, 12, 16), {"captured_at": "2026-12-16T23:00:00+00:00"})
    k3, _ = sps.cache_keys(date(2026, 12, 16), None)
    k4, _ = sps.cache_keys(date(2026, 12, 16), {"captured_at": None})
    assert k1 != k2 and k3 == k4 and k3 != k1
    assert u1 != k1 and u1.startswith(k1)
    for k in (k1, u1, k2, k3):
        assert k.startswith("_split_check_")


def test_risk_analysis_says_when_a_name_couldnt_be_checked():
    app = _src("app.py")
    i = app.index("_fs_unchecked = []")
    seg = app[i:i + 3600]
    assert "split_pre_start.unchecked_caption(_fs_unchecked)" in seg
    assert "unchecked=_fs_unchecked" in seg


def test_price_stage_passes_pre_split_to_the_finding():
    app = _src("app.py")
    i = app.index("def _tj_price_broker_stage(")
    body = app[i:i + 3500]
    assert "split_pre_start.pre_split_price(" in body
    assert "history_splits(" in body
    assert "pre_split=" in body


# ── Q5: the guard (c) tick when the journal has no open position ─────────────

_FLAG_G = {"ticker": "AAA", "orig_shares": 20.0, "orig_avg_cost": 100.0,
           "split_date": date(2026, 11, 10)}
_HOLD_G = {"Ticker": "AAA", "Shares": 20.0, "Avg Cost ($)": 100.0}
_BASIS_G = {"start": date(2026, 10, 1), "journal_ratio": 1.0, "shares": 20.0,
            "recorded_through": None}


def _gsnap(n=20.0, captured="2026-11-10T21:00:00+00:00"):
    return {"positions": {"AAA": n}, "all_accounts_ok": True, "captured_at": captured,
            "account_ids": ["x"], "kinds": {}}


def test_q5_no_journal_position_gives_a_tick_not_a_refusal():
    g = sb.apply_guard(_FLAG_G, _HOLD_G, None, None)
    assert g["refuse"] is None
    assert g["tick"] == ("The trade journal has no open AAA position, so this split entry "
                         "will be its only AAA record.")


def test_q5_combines_with_the_broker_tick_and_keeps_its_text():
    g = sb.apply_guard(_FLAG_G, _HOLD_G, None, _gsnap())
    broker = sb.apply_guard(_FLAG_G, _HOLD_G, _BASIS_G, _gsnap())["tick"]
    assert broker and "Robinhood showed 20 shares" in broker
    assert g["tick"] == ("The trade journal has no open AAA position, so this split entry "
                         "will be its only AAA record. " + broker)


def test_q5_no_extra_tick_when_the_journal_holds_the_name_and_none_when_refused():
    assert sb.apply_guard(_FLAG_G, _HOLD_G, _BASIS_G, None)["tick"] is None
    g = sb.apply_guard(_FLAG_G, _HOLD_G, None, None, journal_unreadable=True)
    assert g["refuse"] and g["tick"] is None
    g2 = sb.apply_guard(_FLAG_G, None, None, None)
    assert g2["refuse"] and g2["tick"] is None


# ── SplitCheckEdgeCases (2)(3)(4) ────────────────────────────────────────────

def _tj(*rows):
    return pd.DataFrame(rows, columns=["id", "ticker", "action", "shares", "price", "traded_at"])


S_5PM = "2026-12-10T22:00:00+00:00"
EARLY = "2026-12-09T14:30:00-05:00"


def test_edge2_any_unreadable_split_time_is_unchecked_at_log_time():
    j = _tj((1, "AAA", "SPLIT", 40.0, 50.0, S_5PM), (2, "AAA", "SPLIT", 80.0, 25.0, "garbage"))
    f = tec.split_row_order_finding(j, "AAA", "BUY", EARLY)
    assert f == tec.split_row_order_unchecked_finding("AAA")
    # another ticker's unreadable SPLIT does not matter
    j2 = _tj((1, "AAA", "SPLIT", 40.0, 50.0, S_5PM), (2, "BBB", "SPLIT", 80.0, 25.0, "garbage"))
    f2 = tec.split_row_order_finding(j2, "AAA", "BUY", EARLY)
    assert f2["kind"] == tec.KIND_BEFORE_SPLIT_ROW and f2["severity"] == tec.SEV_TICK


def test_edge2_unreadable_split_time_hides_later_id_rows_in_the_rebuild_preview():
    from stock_analyzer import split_row_notice as srn
    j = pd.DataFrame([
        {"id": 1, "ticker": "AAA", "action": "SPLIT", "traded_at": "garbage"},
        {"id": 2, "ticker": "AAA", "action": "BUY", "traded_at": "2026-12-09T15:00:00+00:00"},
        {"id": 0, "ticker": "AAA", "action": "BUY", "traded_at": "2026-12-08T15:00:00+00:00"}])
    got = srn.rows_hidden_by_split(j)
    assert [(r["id"], r["split_id"]) for r in got] == [(2, 1)]     # the id rule is kept


def test_edge3_a_split_row_with_no_usable_amounts_is_not_a_split_entry():
    # the replay skips a SPLIT row with shares or price <= 0 / unreadable
    for sh, px in ((0.0, 50.0), (40.0, 0.0), (-1.0, 50.0), (None, 50.0), ("x", 50.0)):
        j = _tj((1, "AAA", "SPLIT", sh, px, S_5PM))
        assert tec.split_row_order_finding(j, "AAA", "BUY", EARLY) is None, (sh, px)
    # and it hides nothing in the Rebuild preview
    from stock_analyzer import split_row_notice as srn
    j = _tj((1, "AAA", "SPLIT", 0.0, 50.0, S_5PM), (2, "AAA", "BUY", 5.0, 100.0, EARLY))
    assert srn.rows_hidden_by_split(j) == []
    j_ok = _tj((1, "AAA", "SPLIT", 40.0, 50.0, S_5PM), (2, "AAA", "BUY", 5.0, 100.0, EARLY))
    assert [r["id"] for r in srn.rows_hidden_by_split(j_ok)] == [2]


def test_edge3_an_unreadable_time_on_an_ignored_split_row_is_not_unchecked():
    j = _tj((1, "AAA", "SPLIT", 0.0, 50.0, "garbage"))
    assert tec.split_row_order_finding(j, "AAA", "BUY", EARLY) is None


def test_edge4_the_tick_says_what_to_do_when_the_fill_was_really_earlier():
    j = _tj((1, "AAA", "SPLIT", 40.0, 50.0, S_5PM))
    t = tec.split_row_order_finding(j, "AAA", "BUY", EARLY)["text"]
    assert ("If the real fill was before the split entry was recorded, log it with its real "
            "time, then fix the split entry (a Rebuild preview lists this trade). A fill "
            "before the split's ex-date carries pre-split shares and price.") in t
    assert "$" not in t


def test_a3_broker_log_this_path_stages_the_split_row_order_tick():
    app = _src("app.py")
    i = app.index("if _is_broker_trade:\n                    if \"traded_at\" in record:")
    seg = app[i:i + 1900]
    assert "trade_entry_checks.split_row_order_finding(" in seg
    assert "trade_entry_checks.split_row_order_unchecked_finding(" in seg
    assert '_entry_stage["findings"].append(' in seg

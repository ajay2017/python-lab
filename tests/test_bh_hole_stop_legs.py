"""B-H (lane B, 2026-12-30): the hole stop legs of the Act Today sell batch.

HistoryHoleOtherReaders legs 5 and 7, FloorHistoryReasonDividend, HeldStopNanShares.
Spec: c:/tmp/planner_1230/bh_build_spec.md (from c:/tmp/lane_c/sell/spec.md section 2.4).

  leg 7  `history_holes.missing_sessions` reports a failed check as None (not ()), and every
         reader treats None as "the check couldn't run": the stop is unstorable
         (`gap_check_failed`, basis "partial"), the carry has no window term, `live_gap` says
         "re-read".
  leg 5  `held_stop_floor.verify_closes` skips a saved session that is a hole in today's
         history (a missing day is not a changed price).
  L302   the history reason no longer says "for example a stock split" and the new hole code
         has its own wording.
  L195   a NaN share count in the journal skips the row instead of poisoning the total.
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from stock_analyzer import behind_stop_line as bsl
from stock_analyzer import constants as C
from stock_analyzer import held_stop as hs
from stock_analyzer import held_stop_carry as hc
from stock_analyzer import held_stop_floor as hf
from stock_analyzer import held_stop_wiring as hw
from stock_analyzer import history_holes as hh
from tests import test_held_stop_carry as tc
from tests import test_held_stop_floor as tf
from tests import test_history_holes as th

NOTE = ("the check for trading days missing from the price history couldn't run, "
        "so this stop isn't saved")


def _none(_index):
    return None


def _idx(*days):
    return pd.DatetimeIndex([pd.Timestamp(d) for d in days])


def _sessions(start, end):
    return th._sessions(start, end)


# ── 1. missing_sessions: a failed check is None, not () ──────────────────────
def test_missing_sessions_failed_check_is_none_not_empty(monkeypatch):
    idx = _idx("2026-12-17", "2026-12-18", "2026-12-21", "2026-12-23")

    def boom(_d):
        raise RuntimeError("calendar broke")

    monkeypatch.setattr(hh._data, "is_trading_day", boom)
    assert hh.missing_sessions(idx) is None
    monkeypatch.undo()
    monkeypatch.setattr(hh, "calendar_span", lambda: (_ for _ in ()).throw(ValueError("x")))
    assert hh.missing_sessions(idx) is None


def test_missing_sessions_unreadable_index_is_none():
    assert hh.missing_sessions(["not", "dates"]) is None


def test_missing_sessions_clean_frame_is_empty_tuple_not_none():
    got = hh.missing_sessions(_sessions("2026-11-20", "2026-12-31"))
    assert got == () and got is not None


def _reference(index, lo, hi, is_td):
    """The pre-B-H loop: start at the first bar date and walk every day."""
    dates = hh._et_dates(index)
    have = {ts.date() for ts in dates}
    first, last = dates.min().date(), dates.max().date()
    out, d = [], first
    while True:
        d = d + timedelta(days=1)
        if d >= last:
            break
        if lo <= d <= hi and d not in have and is_td(d):
            out.append(d)
    return tuple(out)


def test_long_frame_starting_years_before_the_span_gives_the_same_tuple():
    lo, hi = hh.calendar_span()
    # one bar years before the calendar span, then a short real run with a gap at 12-22
    idx = _idx("2019-03-04", "2026-12-17", "2026-12-18", "2026-12-21", "2026-12-23")
    assert idx[0].date() < lo - timedelta(days=365 * 3)
    want = _reference(idx, lo, hi, hh._data.is_trading_day)
    got = hh.missing_sessions(idx)
    assert got == want
    assert date(2026, 12, 22) in got
    # a day-by-day walk from the first bar and a walk from the span start agree


def test_loop_start_still_examines_the_span_start_itself(monkeypatch):
    # lo is a trading day (Wed 2026-12-16) with no bar, and `first` is years earlier:
    # starting the walk at lo must not skip lo (the walk increments before it checks)
    lo, hi = date(2026, 12, 16), date(2028, 12, 31)
    monkeypatch.setattr(hh, "calendar_span", lambda: (lo, hi))
    idx = _idx("2020-01-02", "2026-12-18", "2026-12-21", "2026-12-23")
    got = hh.missing_sessions(idx)
    assert got == _reference(idx, lo, hi, hh._data.is_trading_day)
    assert got[0] == lo and date(2026, 12, 17) in got and date(2026, 12, 22) in got


def test_loop_start_when_first_is_inside_the_span_is_unchanged(monkeypatch):
    lo, hi = date(2026, 1, 1), date(2028, 12, 31)
    idx = _idx("2026-12-17", "2026-12-18", "2026-12-21", "2026-12-23")
    assert hh.missing_sessions(idx) == _reference(idx, lo, hi, hh._data.is_trading_day)


def test_holiday_in_the_table_is_not_a_hole_but_an_untabled_weekday_closure_is():
    # Christmas Fri 2026-12-25 is in NYSE_HOLIDAYS: not a hole
    idx = _idx("2026-12-23", "2026-12-24", "2026-12-28")
    assert hh.missing_sessions(idx) == ()
    # Tue 12-22 is a weekday the table does not list as a holiday: a hole
    idx = _idx("2026-12-21", "2026-12-23")
    assert hh.missing_sessions(idx) == (date(2026, 12, 22),)


def test_single_name_missing_weekday_is_a_hole():
    full = _sessions("2026-12-01", "2026-12-31")
    one_less = full[full != pd.Timestamp("2026-12-16")]
    assert hh.missing_sessions(one_less) == (date(2026, 12, 16),)


@pytest.mark.parametrize("start, end", [("2026-10-28", "2026-11-06"),
                                        ("2027-03-10", "2027-03-19")])
def test_dst_change_week_with_no_missing_day_is_clean(start, end):
    idx = _sessions(start, end)
    assert hh.missing_sessions(idx) == ()
    # the bars stamped at 00:00 ET and as the UTC instants of that (DST moves the offset)
    et = idx.tz_localize("America/New_York")
    assert hh.missing_sessions(et) == ()
    assert hh.missing_sessions(et.tz_convert("UTC")) == ()


def test_live_gap_is_true_when_the_check_could_not_run(monkeypatch):
    # True = "not fresh, re-read" for stale_history_refetch (a frame we can't check is re-read)
    idx = _sessions("2026-12-01", "2026-12-23")
    assert hh.live_gap(idx, 3) is False
    monkeypatch.setattr(hh, "missing_sessions", _none)
    assert hh.live_gap(idx, 3) is True


def test_shadow_mask_is_unchanged():
    idx = _sessions("2026-12-01", "2027-03-31")
    idx = idx[idx != th.M]
    mask = hh.shadow_mask(idx, hh.missing_sessions(idx), 3)
    assert int(mask.sum()) == 3
    assert not hh.shadow_mask(idx, (), 3).any()


# ── 2. compute_held_stop with the gap check failed ───────────────────────────
def _stop_args():
    df = th._trend()
    return df, float(df["Close"].iloc[-1]) * 2, date(2026, 12, 28)


def test_compute_held_stop_with_a_failed_gap_check_is_unstorable(monkeypatch):
    df, avg, as_of = _stop_args()
    clean = th._run(df, as_of, avg)
    assert clean["basis"] == "full" and clean["gap_check_failed"] is False
    monkeypatch.setattr(hh, "missing_sessions", _none)
    res = th._run(df, as_of, avg)                      # must not raise
    assert res["gap_check_failed"] is True
    assert res["basis"] == "partial"
    assert NOTE in res["reason"]
    assert res["history_gaps"] is None                 # "not computed"
    assert res["gap_held"] is False and res["gap_days"] == ()
    assert res["stop"] == clean["stop"]                # a clean frame: same stop value


def test_failed_gap_check_with_a_real_hole_is_the_pre_check_behaviour(monkeypatch):
    df, avg, as_of = _stop_args()
    holed = df.drop(th.M)
    unguarded = th._run(holed, as_of, avg, n=0)        # no day excluded: the old behaviour
    monkeypatch.setattr(hh, "missing_sessions", _none)
    res = th._run(holed, as_of, avg)
    assert res["stop"] == unguarded["stop"]
    assert res["gap_check_failed"] is True and res["gap_held"] is False


def test_a_partial_basis_stays_partial_and_gets_the_flag(monkeypatch):
    df, avg, _ = _stop_args()
    monkeypatch.setattr(hh, "missing_sessions", _none)
    res = th._run(df.iloc[:-1], date(2026, 12, 31), avg)    # last bar one session short
    assert res["basis"] == "partial" and res["gap_check_failed"] is True


def test_prior_session_paths_carry_the_flag_and_keep_their_basis(monkeypatch):
    df, avg, as_of = _stop_args()
    monkeypatch.setattr(hh, "missing_sessions", _none)
    bad = {"status": "mismatch", "reason": "shares differ"}
    r1 = hs.compute_held_stop(df, bad, 100.0, as_of, gap_shadow_bars=th.N, **th.P)
    assert r1["basis"] == "prior_session" and r1["gap_check_failed"] is True
    assert r1["history_gaps"] is None and r1["gap_held"] is False
    # the no-component path: an episode that starts on as_of itself has no bar yet
    ep = {"status": "ok", "start": as_of, "split_ratio": 1.0, "reason": "",
          "first_buy_price": None, "last_buy": as_of}
    r2 = hs.compute_held_stop(df, ep, 0.0, as_of, gap_shadow_bars=th.N, **th.P)
    assert r2["basis"] == "prior_session" and "no component computable" in r2["reason"]
    assert r2["gap_check_failed"] is True and r2["history_gaps"] is None


def test_the_flag_is_false_when_the_check_ran():
    df, avg, as_of = _stop_args()
    assert th._run(df, as_of, avg)["gap_check_failed"] is False
    assert th._run(df.drop(th.M), as_of, avg)["gap_check_failed"] is False
    short = hs.compute_held_stop(df.iloc[:5], th._ep(df), 100.0, date(2026, 1, 12),
                                 gap_shadow_bars=th.N, **th.P)
    assert short["basis"] == "unavailable" and short["gap_check_failed"] is False


def test_wrap_passes_the_flag_through(monkeypatch):
    df, avg, as_of = _stop_args()
    ep = th._ep(df)
    monkeypatch.setattr(hh, "missing_sessions", _none)
    res = th._run(df, as_of, avg)
    assert hw._wrap("AAA", res, "", avg, ep=ep)["gap_check_failed"] is True
    monkeypatch.undo()
    res = th._run(df, as_of, avg)
    assert hw._wrap("AAA", res, "", avg, ep=ep)["gap_check_failed"] is False
    res.pop("gap_check_failed")                        # a builder that predates the field
    assert hw._wrap("AAA", res, "", avg, ep=ep)["gap_check_failed"] is False


# ── 3. the two writers skip a failed check ───────────────────────────────────
def test_floor_writer_skips_a_failed_gap_check():
    sc = tf.Scenario()
    w = tf.wrapped(sc.floored(100), sc.ep, sc.avg)
    assert len(hf.rows_to_write({tf.T: w}, sc.days[100])) == 1        # the sibling writes
    assert hf.rows_to_write({tf.T: {**w, "gap_check_failed": True}}, sc.days[100]) == []
    assert len(hf.rows_to_write({tf.T: {**w, "gap_check_failed": False}}, sc.days[100])) == 1


def test_carry_writer_skips_a_failed_gap_check():
    r, d0 = tc.held_result()
    assert len(tc.writer({tc.T: r}, d0)) == 1                         # the sibling writes
    assert tc.writer({tc.T: {**r, "gap_check_failed": True}}, d0) == []
    assert len(tc.writer({tc.T: {**r, "gap_check_failed": False}}, d0)) == 1


# ── 4. the carry's window term ───────────────────────────────────────────────
def test_window_term_is_none_when_the_gap_check_failed(monkeypatch):
    df = th._trend()
    bars = hs.completed_bars(df, date(2026, 12, 24))
    after = date(2026, 12, 10)
    assert hc._window_term(bars, after, 3.0) is not None              # () : a term exists
    monkeypatch.setattr(hh, "missing_sessions", _none)
    assert hc._window_term(bars, after, 3.0) is None


def test_window_term_on_an_empty_check_is_unchanged():
    df = th._trend()
    bars = hs.completed_bars(df, date(2026, 12, 24))
    best = hc._window_term(bars, date(2026, 12, 10), 3.0)
    assert best is not None and best[1] > date(2026, 12, 10)


# ── 5. verify_closes: a hole is not a changed price ──────────────────────────
def _vc(days, df, *, row=None):
    asof = days[-1] + timedelta(days=1)
    return hf.verify_closes(row or tf._vrow(days), df, asof,
                            tol_pct=float(C.HELD_STOP_FLOOR_CLOSE_TOL_PCT))


def test_a_hole_at_ref_with_bind_intact_passes():
    days, df = tf._simple()
    assert _vc(days, df.drop(pd.Timestamp(days[20]))) == (True, "")


def test_a_nan_close_ref_session_is_a_hole_and_is_skipped():
    days, df = tf._simple()
    df.loc[pd.Timestamp(days[20]), "Close"] = np.nan
    assert _vc(days, df) == (True, "")


def test_a_hole_at_bind_with_ref_good_fails_on_the_history_code():
    # the bind bar is the price the stop was derived from: a deleted / NaN'd one may be a
    # corrected bad tick, so it is never skipped, hole or not
    days, df = tf._simple()
    ok, why = _vc(days, df.drop(pd.Timestamp(days[10])))
    assert ok is False and hf._code(why) == hf.R_HISTORY
    assert f"bind session {days[10]} is missing from the price history" in why
    nan = df.copy()
    nan.loc[pd.Timestamp(days[10]), "Close"] = np.nan
    ok, why = _vc(days, nan)
    assert ok is False and hf._code(why) == hf.R_HISTORY and "bind session" in why


def test_holes_at_both_saved_sessions_fail_on_the_bind_rule():
    days, df = tf._simple()
    both = df.drop([pd.Timestamp(days[20]), pd.Timestamp(days[10])])
    ok, why = _vc(days, both)
    assert ok is False and hf._code(why) == hf.R_HISTORY and "bind session" in why


def test_ref_hole_with_bind_outside_the_span_fails_as_a_hole():
    days, df = tf._simple()
    holed = df.drop(pd.Timestamp(days[20]))
    row = tf._vrow(days)
    row["bind_session"] = days[0] - timedelta(days=40)        # before the first bar
    ok, why = _vc(days, holed, row=row)
    assert ok is False and hf._code(why) == hf.R_HOLE == "history_hole"
    assert f"ref session {days[20]} is missing from the price history" in why
    assert hf._why(hf._code(why)) == "the day it was saved from is missing from the price history"


@pytest.mark.parametrize("over", [{"bind_session": None}, {"bind_close": None},
                                  {"bind_close": 0.0}, {"bind_close": -1.0}])
def test_ref_hole_with_bind_unusable_fails_as_a_hole(over):
    days, df = tf._simple()
    holed = df.drop(pd.Timestamp(days[20]))
    ok, why = _vc(days, holed, row={**tf._vrow(days), **over})
    assert ok is False and hf._code(why) == hf.R_HOLE


def test_ref_equal_to_bind_and_a_hole_fails_on_the_bind_rule():
    days, df = tf._simple()
    row = {**tf._vrow(days), "bind_session": days[20]}
    ok, why = _vc(days, df.drop(pd.Timestamp(days[20])), row=row)
    assert ok is False and hf._code(why) == hf.R_HISTORY and "bind session" in why


def test_a_saved_session_absent_but_not_a_hole_fails_as_before():
    days, df = tf._simple()
    sat = next(d for d in (days[10] + timedelta(days=k) for k in range(1, 7))
               if d.weekday() == 5)
    assert not hh._data.is_trading_day(sat) and pd.Timestamp(days[0]) < pd.Timestamp(sat)
    for key in ("ref_session", "bind_session"):
        row = {**tf._vrow(days), key: sat}
        ok, why = _vc(days, df, row=row)
        assert ok is False and hf._code(why) == hf.R_HISTORY
        assert key[:-8] + " session" in why and "missing from the price history" in why


def test_a_hole_outside_the_span_changes_nothing():
    days, df = tf._simple()
    holed = df.drop(pd.Timestamp(days[15]))                   # a hole neither session looks at
    assert _vc(days, holed) == (True, "")
    row = tf._vrow(days)
    row["bind_session"] = days[0] - timedelta(days=40)
    row["bind_close"] = 1.0                                   # would fail if it were checked
    assert _vc(days, holed, row=row) == (True, "")
    # nothing in the span to check and no ref hole skipped: today's wording
    row2 = {**tf._vrow(days), "ref_session": date(2020, 1, 2), "bind_session": date(2020, 1, 3)}
    ok, why = _vc(days, holed, row=row2)
    assert ok is False and why.startswith(hf.R_HISTORY + ":") \
        and "none of the saved sessions is in the price history" in why


def test_a_failed_gap_check_keeps_an_absent_ref_session_a_failure(monkeypatch):
    days, df = tf._simple()
    gone = df.drop(pd.Timestamp(days[20]))
    assert _vc(days, gone) == (True, "")                      # a ref hole: skipped
    monkeypatch.setattr(hh, "missing_sessions", _none)
    ok, why = _vc(days, gone)                                 # unchecked: exactly as before
    assert ok is False and hf._code(why) == hf.R_HISTORY
    assert "ref session" in why and "missing from the price history" in why


def test_a_changed_price_on_the_bind_session_still_fails_when_ref_is_a_hole():
    days, df = tf._simple()
    holed = df.drop(pd.Timestamp(days[20]))
    holed.loc[pd.Timestamp(days[10]), "Close"] = 50.0
    ok, why = _vc(days, holed)
    assert ok is False and hf._code(why) == hf.R_HISTORY and "bind close" in why


def test_the_tolerance_boundary_on_the_bind_when_ref_is_a_hole():
    tol = float(C.HELD_STOP_FLOOR_CLOSE_TOL_PCT)
    days, df = tf._simple()
    holed = df.drop(pd.Timestamp(days[20]))
    holed.loc[pd.Timestamp(days[10]), "Close"] = 100.0 * (1 + tol / 100.0)   # exactly at it
    assert _vc(days, holed) == (True, "")
    holed.loc[pd.Timestamp(days[10]), "Close"] = 100.0 * (1 + tol / 100.0) + 0.01
    ok, why = _vc(days, holed)
    assert ok is False and hf._code(why) == hf.R_HISTORY and "bind close" in why


def test_the_bad_tick_case_a_corrected_bind_bar_is_never_skipped():
    # the 25% bad tick sat on the BIND bar; the feed later deletes (or NaNs) it: not re-certified
    days, df = tf._simple()
    for how in ("deleted", "nan"):
        f = df.copy()
        if how == "deleted":
            f = f.drop(pd.Timestamp(days[10]))
        else:
            f.loc[pd.Timestamp(days[10]), "Close"] = np.nan
        ok, why = _vc(days, f)
        assert ok is False and hf._code(why) == hf.R_HISTORY


def test_carry_re_exports_the_hole_code():
    assert hc.R_HOLE is hf.R_HOLE and hc.R_HISTORY is hf.R_HISTORY


# ── 6. the wording of both _why maps ─────────────────────────────────────────
@pytest.mark.parametrize("mod", [hf, hc])
def test_why_history_wording_has_no_stock_split_and_no_parentheses(mod):
    text = mod._why(mod.R_HISTORY)
    assert text == "the price history no longer matches the prices it was saved from"
    assert "stock split" not in text
    for code in (mod.R_HISTORY, mod.R_HOLE, mod.R_TRADES, mod.R_RULES):
        assert "(" not in mod._why(code) and ")" not in mod._why(code)


@pytest.mark.parametrize("mod", [hf, hc])
def test_why_hole_wording(mod):
    assert mod._why(mod.R_HOLE) == "the day it was saved from is missing from the price history"


def test_behind_stop_line_quotes_no_nested_parentheses():
    for code in (hf.R_HISTORY, hf.R_HOLE):
        text = bsl._reason_text({"state": hf.INVALID, "reason": f"{code}: detail"})
        assert "(" not in text and ")" not in text


# ── 7. NaN shares (L195) ─────────────────────────────────────────────────────
def _journal(*rows):
    out = []
    for i, (action, sh, px, day) in enumerate(rows, 1):
        out.append({"id": i, "ticker": "AAA", "action": action, "shares": sh, "price": px,
                    "traded_at": f"{day}T15:00:00+00:00"})
    return pd.DataFrame(out)


def _episode(df, held):
    return hs.episode_from_journal("AAA", df, held, shares_tol=float(C.HELD_STOP_SHARES_TOL))


def test_a_nan_shares_row_is_skipped_and_the_total_is_unchanged():
    df = _journal(("BUY", 10, 100.0, "2026-10-01"),
                  ("BUY", float("nan"), 101.0, "2026-10-02"),
                  ("BUY", 5, 102.0, "2026-10-05"))
    ep = _episode(df, 15)
    assert ep["status"] == "ok"
    assert ep["journal_shares"] == 15.0
    assert ep["last_buy"] == date(2026, 10, 5)


def test_a_nan_shares_row_alone_cannot_make_a_phantom_ok_episode():
    df = _journal(("BUY", 10, 100.0, "2026-10-01"),
                  ("BUY", float("nan"), 101.0, "2026-10-02"))
    ep = _episode(df, 12)                      # holdings do not match the 10 real shares
    assert ep["status"] == "mismatch" and ep["journal_shares"] == 10.0


def test_an_infinite_shares_row_is_skipped_too():
    df = _journal(("BUY", 10, 100.0, "2026-10-01"), ("SELL", float("inf"), 101.0, "2026-10-02"))
    ep = _episode(df, 10)
    assert ep["status"] == "ok" and ep["journal_shares"] == 10.0


def test_a_nan_price_is_a_missing_price_not_an_entry_anchor():
    # `px > 0` is False for NaN, so the first buy's anchor is None: the same as a 0 price
    nan_px = _journal(("BUY", 10, float("nan"), "2026-10-01"))
    zero_px = _journal(("BUY", 10, 0, "2026-10-01"))
    a, b = _episode(nan_px, 10), _episode(zero_px, 10)
    assert a["status"] == b["status"] == "ok"
    assert a["first_buy_price"] is None and b["first_buy_price"] is None

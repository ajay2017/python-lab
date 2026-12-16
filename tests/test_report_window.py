"""Report-day earnings #25, chunk 2 (docs/plans/report-day-earnings.md): the pure
`report_window.state` table, pinned at its clock boundaries. No new threshold: the open,
the close, the half day and holidays all come from `session_phase`."""
from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from stock_analyzer import report_window as rw
from stock_analyzer.constants import NYSE_EARLY_CLOSES
from stock_analyzer.market_time import ET

pytestmark = pytest.mark.fast

DAY0 = date(2026, 12, 16)            # a Wednesday
D0_ISO = DAY0.isoformat()


def _et(y, mo, d, h, mi, s=0):
    return ET.localize(datetime(y, mo, d, h, mi, s))   # pytz: never tzinfo=ET


def _w(when, now, earn=DAY0):
    return rw.state(earn, when, now)


def _check(res, state, trim, phrase=None):
    assert res["state"] == state, res
    assert res["trim"] == trim, res
    if phrase is not None:
        assert res["phrase"] == phrase, res


# --- before-open reporter ----------------------------------------------------------

def test_bmo_before_the_open_is_closed_may_already_be_out():
    _check(_w("bmo", _et(2026, 12, 16, 9, 29, 59)), rw.CLOSED, "no",
           "reports before today's open; it may already be out")


def test_bmo_at_the_open_is_out():
    _check(_w("bmo", _et(2026, 12, 16, 9, 30, 0)), rw.OUT, "no", "reported this morning")


def test_bmo_after_hours_is_out():
    _check(_w("bmo", _et(2026, 12, 16, 17, 0)), rw.OUT, "no", "reported this morning")


# --- after-close reporter ------------------------------------------------------------

def test_amc_a_second_before_the_close_is_open_and_the_trim_stands():
    _check(_w("amc", _et(2026, 12, 16, 15, 59, 59)), rw.OPEN, "yes",
           "reports after today's close")


def test_amc_at_the_close_is_closed():
    _check(_w("amc", _et(2026, 12, 16, 16, 0, 0)), rw.CLOSED, "no",
           "reports after today's close; the session has ended")


def test_amc_before_the_open_is_still_open():
    _check(_w("amc", _et(2026, 12, 16, 8, 0)), rw.OPEN, "yes")


def test_amc_on_the_half_day():
    assert "2026-12-24" in NYSE_EARLY_CLOSES
    half = date(2026, 12, 24)
    _check(_w("amc", _et(2026, 12, 24, 12, 59, 59), earn=half), rw.OPEN, "yes")
    _check(_w("amc", _et(2026, 12, 24, 13, 0, 0), earn=half), rw.CLOSED, "no")


# --- unknown timing ------------------------------------------------------------------

def test_unknown_timing_before_the_close_is_maybe_conditional():
    phrase = "reports today; the time isn't known, so it may already be out"
    _check(_w("", _et(2026, 12, 16, 9, 0)), rw.MAYBE, "conditional", phrase)
    _check(_w("", _et(2026, 12, 16, 15, 59)), rw.MAYBE, "conditional", phrase)
    _check(_w(None, _et(2026, 12, 16, 12, 0)), rw.MAYBE, "conditional", phrase)


def test_unknown_timing_at_the_close_is_closed():
    _check(_w("", _et(2026, 12, 16, 16, 0)), rw.CLOSED, "no",
           "reports today; the session has ended")


# --- market closed ------------------------------------------------------------------

@pytest.mark.parametrize("when", ["", "bmo", "amc"])
def test_holiday_and_weekend_day_zero_are_closed(when):
    phrase = "reports today, but the market is closed today"
    _check(_w(when, _et(2026, 12, 25, 11, 0), earn=date(2026, 12, 25)), rw.CLOSED, "no",
           phrase)
    _check(_w(when, _et(2026, 12, 19, 11, 0), earn=date(2026, 12, 19)), rw.CLOSED, "no",
           phrase)


# --- UTC clocks and DST ---------------------------------------------------------------

def _utc(y, mo, d, h, mi):
    return datetime(y, mo, d, h, mi, tzinfo=timezone.utc)


def test_utc_clock_edt_open_boundary():
    mar15 = date(2027, 3, 15)                       # EDT: 13:30 UTC == 09:30 ET
    _check(_w("bmo", _utc(2027, 3, 15, 13, 29), earn=mar15), rw.CLOSED, "no")
    _check(_w("bmo", _utc(2027, 3, 15, 13, 30), earn=mar15), rw.OUT, "no")


def test_utc_clock_est_same_utc_times_are_both_pre_open():
    jan11 = date(2027, 1, 11)                       # EST: 13:29 / 13:30 UTC == 08:29 / 08:30 ET
    _check(_w("bmo", _utc(2027, 1, 11, 13, 29), earn=jan11), rw.CLOSED, "no")
    _check(_w("bmo", _utc(2027, 1, 11, 13, 30), earn=jan11), rw.CLOSED, "no")


def test_utc_clock_uses_the_et_date_not_the_utc_date():
    # 2026-12-17 01:00 UTC is still 2026-12-16 20:00 ET: day 0 for a Dec 16 report.
    res = rw.state(DAY0, "bmo", _utc(2026, 12, 17, 1, 0))
    _check(res, rw.OUT, "no")
    # ReportDayAhead: Dec 17 is tomorrow at 20:00 ET, after the close, so a before-open reporter
    # has no session left (it was NOT_TODAY before); an after-close reporter is still NOT_TODAY.
    _check(rw.state(date(2026, 12, 17), "bmo", _utc(2026, 12, 17, 1, 0)), rw.CLOSED, "no")
    _check(rw.state(date(2026, 12, 17), "amc", _utc(2026, 12, 17, 1, 0)), rw.NOT_TODAY, "yes")


# --- broken clock -------------------------------------------------------------------

@pytest.mark.parametrize("bad", [datetime(2026, 12, 16, 12, 0), None, "x", 5])
def test_unreadable_clock_is_maybe(bad):
    res = rw.state(DAY0, "bmo", bad)
    _check(res, rw.MAYBE, "conditional",
           "reports today; the time isn't known, so it may already be out")
    assert res["when"] == "bmo"
    assert rw.pre_report_applies(res)


# --- not today ------------------------------------------------------------------------

def test_other_days_are_not_today():
    now = _et(2026, 12, 16, 11, 0)
    for earn in (date(2026, 12, 15), "2026-12-18", date(2027, 1, 4)):
        res = rw.state(earn, "bmo", now)
        _check(res, rw.NOT_TODAY, "yes")
        assert res["phrase"] is None
    # ReportDayAhead: tomorrow's before-open report is now the last session (it was NOT_TODAY);
    # an after-close report tomorrow is still NOT_TODAY (tests/test_report_day_ahead.py).
    _check(rw.state(date(2026, 12, 17), "bmo", now), rw.OPEN, "yes")
    _check(rw.state(date(2026, 12, 17), "amc", now), rw.NOT_TODAY, "yes")


@pytest.mark.parametrize("bad", [None, "", "soon", 5, "2026-13-45", object()])
def test_unparseable_earn_date_is_not_today(bad):
    res = rw.state(bad, "amc", _et(2026, 12, 16, 11, 0))
    _check(res, rw.NOT_TODAY, "yes")
    assert res["phrase"] is None


def test_earn_date_forms_agree():
    now = _et(2026, 12, 16, 9, 30)
    for form in (DAY0, D0_ISO, D0_ISO + " 16:00:00", datetime(2026, 12, 16, 0, 0),
                 _et(2026, 12, 16, 16, 0)):
        _check(rw.state(form, "bmo", now), rw.OUT, "no")


# --- when normalisation ---------------------------------------------------------------

@pytest.mark.parametrize("raw,want", [("BMO", "bmo"), (" amc ", "amc"), ("Amc", "amc"),
                                      ("dmh", ""), ("pre", ""), ("before market open", ""),
                                      ("", ""), (None, ""), (7, "")])
def test_when_is_normalised(raw, want):
    assert rw.state(DAY0, raw, _et(2026, 12, 16, 11, 0))["when"] == want


def test_uppercase_bmo_acts_like_bmo():
    _check(_w("BMO", _et(2026, 12, 16, 10, 0)), rw.OUT, "no")


def test_dmh_acts_like_unknown():
    _check(_w("dmh", _et(2026, 12, 16, 10, 0)), rw.MAYBE, "conditional")


# --- shared helpers -------------------------------------------------------------------

def test_pre_report_applies_only_in_not_today_open_maybe():
    assert rw.PRE_REPORT_APPLIES == {rw.NOT_TODAY, rw.OPEN, rw.MAYBE}
    for s, want in ((rw.NOT_TODAY, True), (rw.OPEN, True), (rw.MAYBE, True),
                    (rw.OUT, False), (rw.CLOSED, False)):
        assert rw.pre_report_applies({"state": s}) is want
    assert rw.pre_report_applies(None) is True          # unreadable fails toward the sell
    assert rw.pre_report_applies("x") is True


def test_deadline_text():
    assert rw.deadline_text({"state": rw.OPEN}) == "before today's close"
    for s in (rw.NOT_TODAY, rw.MAYBE, rw.OUT, rw.CLOSED):
        assert rw.deadline_text({"state": s}) == "before the report"
    assert rw.deadline_text(None) == "before the report"


def test_conditional_trim_text():
    assert rw.conditional_trim_text("sell 2 shares before the report") == (
        "If it hasn't reported yet, sell 2 shares before the report; "
        "if it already has, this trim no longer applies.")


def test_shared_sentences():
    assert rw.NO_LONGER_APPLIES == "The pre-report call no longer applies."
    assert rw.SELL_SIGNAL_STANDS == (
        "Your Sell signal still stands; see 🏠 Act Today / 📡 Signals for today's call.")


def test_state_never_raises_on_garbage():
    for args in ((None, None, None), (object(), object(), object()), ([], {}, 3)):
        res = rw.state(*args)
        assert res["state"] in (rw.MAYBE, rw.NOT_TODAY)

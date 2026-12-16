"""ReportDayAhead (#25 Q3, docs/plans/report-day-ahead.md, F-342 once the docs land): the
`report_window.state` rule a session ahead of the report, pinned at its clock boundaries, plus
the `trim_sizing.day0_report_state` wrapper that hands it to every surface.

Owner answers 2026-12-16: Q1 A (dated phrases, "(Dec 21)" style), Q2 no pre-market trim, Q3 yes
(unknown timing keeps a conditional trim over the weekend), Q4 (b) (unknown timing on the last
session is OPEN with a definite trim). No new threshold: the open, the close, early closes and
holidays all come from `session_phase`.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from stock_analyzer import report_window as rw
from stock_analyzer import trim_sizing as ts
from stock_analyzer.market_time import ET

pytestmark = pytest.mark.fast

MON = date(2026, 12, 21)             # the report day in the main matrix
LAST_BMO = "reports before Monday's (Dec 21) open; today is the last session before it"
NONE_BMO = "reports before Monday's (Dec 21) open; no session is left to trim before it"
LAST_UNKNOWN = ("reports Monday (Dec 21); the time isn't known, so today is the last "
                "session sure to come before it")
MAYBE_AHEAD = ("reports Monday (Dec 21); the time isn't known, so it may be out before "
               "that session opens")


def _et(y, mo, d, h, mi, s=0):
    return ET.localize(datetime(y, mo, d, h, mi, s))     # pytz: never tzinfo=ET


def _utc(y, mo, d, h, mi, s=0):
    return datetime(y, mo, d, h, mi, s, tzinfo=timezone.utc)


def _chk(earn, when, now, state, trim, phrase=None, ahead=None):
    res = rw.state(earn, when, now)
    assert res["state"] == state, res
    assert res["trim"] == trim, res
    if phrase is not None:
        assert res["phrase"] == phrase, res
    if ahead is not None:
        assert res["ahead"] is ahead, res
    return res


# --- Monday 2026-12-21 report: the main matrix --------------------------------------------

@pytest.mark.parametrize("now", [_et(2026, 12, 18, 8, 0), _et(2026, 12, 18, 9, 30),
                                 _et(2026, 12, 18, 15, 59, 59)])
def test_bmo_on_the_last_session_is_open_before_todays_close(now):
    res = _chk(MON, "bmo", now, rw.OPEN, "yes", LAST_BMO, ahead=True)
    assert rw.deadline_text(res) == "before today's close"
    assert rw.ahead_pre_report(res) is True


@pytest.mark.parametrize("now", [_et(2026, 12, 18, 16, 0, 0), _et(2026, 12, 19, 12, 0),
                                 _et(2026, 12, 20, 23, 59)])
def test_bmo_after_the_last_close_has_no_session_left(now):
    res = _chk(MON, "bmo", now, rw.CLOSED, "no", NONE_BMO, ahead=True)
    assert rw.pre_report_applies(res) is False
    assert rw.ahead_pre_report(res) is False


@pytest.mark.parametrize("now", [_et(2026, 12, 18, 8, 0), _et(2026, 12, 18, 15, 59, 59)])
def test_unknown_timing_on_the_last_session_is_open_with_a_definite_trim(now):      # Q4 (b)
    res = _chk(MON, "", now, rw.OPEN, "yes", LAST_UNKNOWN, ahead=True)
    assert rw.deadline_text(res) == "before today's close"
    assert rw.ahead_pre_report(res) is True


@pytest.mark.parametrize("now", [_et(2026, 12, 18, 16, 0, 0), _et(2026, 12, 19, 12, 0),
                                 _et(2026, 12, 20, 23, 59)])
def test_unknown_timing_after_the_last_close_is_maybe_conditional(now):               # Q3 yes
    res = _chk(MON, "", now, rw.MAYBE, "conditional", MAYBE_AHEAD, ahead=True)
    assert rw.pre_report_applies(res) is True
    assert rw.deadline_text(res) == "before the report"
    assert rw.ahead_pre_report(res) is True


@pytest.mark.parametrize("now", [_et(2026, 12, 18, 8, 0), _et(2026, 12, 18, 15, 59, 59),
                                 _et(2026, 12, 18, 16, 0, 0), _et(2026, 12, 19, 12, 0),
                                 _et(2026, 12, 20, 23, 59)])
def test_amc_a_session_ahead_is_not_today(now):
    res = _chk(MON, "amc", now, rw.NOT_TODAY, "yes", ahead=False)
    assert res["phrase"] is None
    assert rw.ahead_pre_report(res) is False


def test_the_report_day_itself_is_the_day0_table_unchanged():
    _chk(MON, "bmo", _et(2026, 12, 21, 0, 0, 1), rw.CLOSED, "no",
         "reports before today's open; it may already be out", ahead=False)
    _chk(MON, "bmo", _et(2026, 12, 21, 9, 29, 59), rw.CLOSED, "no", ahead=False)
    _chk(MON, "bmo", _et(2026, 12, 21, 9, 30), rw.OUT, "no", ahead=False)
    _chk(MON, "", _et(2026, 12, 21, 9, 29, 59), rw.MAYBE, "conditional", ahead=False)
    _chk(MON, "", _et(2026, 12, 21, 9, 30), rw.MAYBE, "conditional", ahead=False)
    _chk(MON, "", _et(2026, 12, 21, 16, 0), rw.CLOSED, "no", ahead=False)
    _chk(MON, "amc", _et(2026, 12, 21, 0, 0, 1), rw.OPEN, "yes", ahead=False)
    _chk(MON, "amc", _et(2026, 12, 21, 9, 30), rw.OPEN, "yes", ahead=False)
    _chk(MON, "amc", _et(2026, 12, 21, 16, 0), rw.CLOSED, "no", ahead=False)


# --- after-close timing and "not the last session" --------------------------------------------

def test_amc_the_day_before_is_unchanged_across_the_close():
    fri = date(2026, 12, 18)
    _chk(fri, "amc", _et(2026, 12, 17, 15, 59, 59), rw.NOT_TODAY, "yes")
    _chk(fri, "amc", _et(2026, 12, 17, 16, 0, 0), rw.NOT_TODAY, "yes")


def test_a_friday_bmo_reporter_is_open_thursday_and_closed_after_thursdays_close():
    fri = date(2026, 12, 18)
    _chk(fri, "bmo", _et(2026, 12, 17, 15, 59, 59), rw.OPEN, "yes",
         "reports before Friday's (Dec 18) open; today is the last session before it")
    _chk(fri, "bmo", _et(2026, 12, 17, 16, 0, 0), rw.CLOSED, "no",
         "reports before Friday's (Dec 18) open; no session is left to trim before it")


def test_not_the_last_session_stays_not_today():
    fri = date(2026, 12, 18)
    for when in ("bmo", "", "amc"):
        _chk(fri, when, _et(2026, 12, 16, 15, 59, 59), rw.NOT_TODAY, "yes", ahead=False)
    _chk(MON, "bmo", _et(2026, 12, 17, 12, 0), rw.NOT_TODAY, "yes", ahead=False)


# --- MLK Friday before a Tuesday report ---------------------------------------------------------

TUE_MLK = date(2027, 1, 19)


def test_mlk_friday_is_the_last_session_before_a_tuesday_bmo_report():
    _chk(TUE_MLK, "bmo", _et(2027, 1, 15, 15, 59, 59), rw.OPEN, "yes",
         "reports before Tuesday's (Jan 19) open; today is the last session before it")
    for now in (_et(2027, 1, 15, 16, 0), _et(2027, 1, 16, 12, 0), _et(2027, 1, 17, 12, 0),
                _et(2027, 1, 18, 10, 0)):
        _chk(TUE_MLK, "bmo", now, rw.CLOSED, "no",
             "reports before Tuesday's (Jan 19) open; no session is left to trim before it")
    _chk(TUE_MLK, "bmo", _et(2027, 1, 19, 9, 29, 59), rw.CLOSED, "no", ahead=False)


def test_mlk_unknown_timing_is_maybe_from_fridays_close_and_amc_waits_for_tuesday():
    _chk(TUE_MLK, "", _et(2027, 1, 15, 16, 0), rw.MAYBE, "conditional",
         "reports Tuesday (Jan 19); the time isn't known, so it may be out before that "
         "session opens")
    _chk(TUE_MLK, "", _et(2027, 1, 18, 10, 0), rw.MAYBE, "conditional")
    _chk(TUE_MLK, "amc", _et(2027, 1, 15, 15, 59, 59), rw.NOT_TODAY, "yes")


# --- early closes and Good Friday ------------------------------------------------------------------

def test_the_half_day_close_is_the_last_chance():
    nov30 = date(2026, 11, 30)                       # Black Friday 2026-11-27 closes 13:00
    _chk(nov30, "bmo", _et(2026, 11, 27, 12, 59, 59), rw.OPEN, "yes")
    _chk(nov30, "bmo", _et(2026, 11, 27, 13, 0, 0), rw.CLOSED, "no")
    dec28 = date(2026, 12, 28)                       # Thu 12-24 is a half day, Fri 12-25 a holiday
    _chk(dec28, "bmo", _et(2026, 12, 24, 12, 59, 59), rw.OPEN, "yes",
         "reports before Monday's (Dec 28) open; today is the last session before it")
    _chk(dec28, "bmo", _et(2026, 12, 24, 13, 0, 0), rw.CLOSED, "no")
    _chk(dec28, "bmo", _et(2026, 12, 25, 11, 0), rw.CLOSED, "no")


def test_good_friday_thursday_is_the_last_session():
    mar29 = date(2027, 3, 29)
    _chk(mar29, "bmo", _et(2027, 3, 25, 15, 59, 59), rw.OPEN, "yes")
    _chk(mar29, "bmo", _et(2027, 3, 25, 16, 0, 0), rw.CLOSED, "no")
    _chk(mar29, "bmo", _et(2027, 3, 26, 11, 0), rw.CLOSED, "no")


# --- a weekend or holiday report date ---------------------------------------------------------------

@pytest.mark.parametrize("when", ["bmo", "", "amc"])
def test_a_saturday_report_date_any_timing(when):
    sat = date(2026, 12, 19)
    _chk(sat, when, _et(2026, 12, 18, 15, 59, 59), rw.OPEN, "yes",
         "reports Saturday (Dec 19), when the market is closed; today is the last session "
         "before it", ahead=True)
    _chk(sat, when, _et(2026, 12, 18, 16, 0, 0), rw.CLOSED, "no",
         "reports Saturday (Dec 19), when the market is closed; no session is left before it",
         ahead=True)
    _chk(sat, when, _et(2026, 12, 19, 11, 0), rw.CLOSED, "no",
         "reports today, but the market is closed today", ahead=False)       # #25 day 0


@pytest.mark.parametrize("when", ["bmo", "", "amc"])
def test_a_holiday_report_date_any_timing(when):
    xmas = date(2026, 12, 25)
    _chk(xmas, when, _et(2026, 12, 24, 12, 59, 59), rw.OPEN, "yes",
         "reports Friday (Dec 25), when the market is closed; today is the last session "
         "before it")
    _chk(xmas, when, _et(2026, 12, 24, 13, 0, 0), rw.CLOSED, "no",
         "reports Friday (Dec 25), when the market is closed; no session is left before it")


def test_a_sunday_dst_day_is_a_closed_day_visit():
    mar15 = date(2027, 3, 15)
    _chk(mar15, "bmo", _et(2027, 3, 14, 12, 0), rw.CLOSED, "no")
    _chk(mar15, "", _et(2027, 3, 14, 12, 0), rw.MAYBE, "conditional")


# --- UTC clocks and DST ------------------------------------------------------------------------------

def test_utc_clock_edt_to_est_boundary_before_a_monday_report():
    mar15 = date(2027, 3, 15)                        # DST began Sun 2027-03-14
    _chk(mar15, "bmo", _utc(2027, 3, 12, 20, 59, 59), rw.OPEN, "yes")       # 15:59:59 EST
    _chk(mar15, "bmo", _utc(2027, 3, 12, 21, 0, 0), rw.CLOSED, "no")        # 16:00 EST
    _chk(mar15, "bmo", _utc(2027, 3, 14, 6, 59), rw.CLOSED, "no")
    _chk(mar15, "bmo", _utc(2027, 3, 14, 7, 0), rw.CLOSED, "no")
    _chk(mar15, "bmo", _utc(2027, 3, 15, 13, 29), rw.CLOSED, "no", ahead=False)   # #25 day 0
    _chk(mar15, "bmo", _utc(2027, 3, 15, 13, 30), rw.OUT, "no", ahead=False)


def test_utc_clock_after_the_fall_back_change():
    nov8 = date(2027, 11, 8)                         # DST ended Sun 2027-11-07
    _chk(nov8, "bmo", _utc(2027, 11, 5, 19, 59, 59), rw.OPEN, "yes")        # 15:59:59 EDT
    _chk(nov8, "bmo", _utc(2027, 11, 5, 20, 0, 0), rw.CLOSED, "no")         # 16:00 EDT
    # an EST-assuming clock would read 20:30Z as 15:30 and call it OPEN
    _chk(nov8, "bmo", _utc(2027, 11, 5, 20, 30), rw.CLOSED, "no")


def test_utc_clock_uses_the_et_date_a_session_ahead():
    # 2026-12-19 01:00 UTC is Fri 2026-12-18 20:00 ET: after Friday's close, not Saturday.
    _chk(MON, "bmo", _utc(2026, 12, 19, 1, 0), rw.CLOSED, "no", NONE_BMO)
    _chk(MON, "bmo", _utc(2026, 12, 18, 19, 59, 59), rw.OPEN, "yes", LAST_BMO)       # 14:59:59 ET


# --- the calendar boundary ----------------------------------------------------------------------------

def test_inside_the_calendar_a_late_2028_report_reads_normally():
    tue = date(2028, 12, 26)                         # Mon 2028-12-25 is a holiday
    _chk(tue, "bmo", _et(2028, 12, 22, 15, 59, 59), rw.OPEN, "yes")
    _chk(tue, "bmo", _et(2028, 12, 22, 16, 0), rw.CLOSED, "no")


def test_past_the_calendar_the_rule_keeps_its_legacy_answer():
    tue = date(2029, 1, 2)
    _chk(tue, "bmo", _et(2028, 12, 29, 15, 0), rw.NOT_TODAY, "yes", ahead=False)
    _chk(tue, "bmo", _et(2028, 12, 29, 16, 30), rw.NOT_TODAY, "yes", ahead=False)
    # without the guard this would read OPEN "today is the last session" on a closed market
    _chk(tue, "bmo", _et(2029, 1, 1, 10, 0), rw.NOT_TODAY, "yes", ahead=False)


# --- unparseable inputs and helpers ---------------------------------------------------------------------

@pytest.mark.parametrize("bad", [None, "", "soon", 5, "2026-13-45", object()])
def test_unparseable_earn_date_stays_not_today(bad):
    res = rw.state(bad, "bmo", _et(2026, 12, 18, 11, 0))
    assert res["state"] == rw.NOT_TODAY and res["phrase"] is None and res["ahead"] is False


def test_every_state_dict_carries_ahead_false_off_the_day_ahead_branch():
    now = _et(2026, 12, 16, 10, 0)
    for earn, when in ((date(2026, 12, 16), "amc"), (date(2026, 12, 16), "bmo"),
                       (date(2026, 12, 16), ""), (date(2026, 12, 15), "bmo"),
                       (date(2026, 12, 30), "bmo")):
        assert rw.state(earn, when, now)["ahead"] is False
    assert rw.state(date(2026, 12, 16), "bmo", datetime(2026, 12, 16, 10, 0))["ahead"] is False


def test_not_today_helper_and_ahead_pre_report():
    nt = rw.not_today("BMO")
    assert nt == {"state": rw.NOT_TODAY, "when": "bmo", "phrase": None, "trim": "yes",
                  "ahead": False}
    assert rw.ahead_pre_report({"state": rw.OPEN, "ahead": True}) is True
    assert rw.ahead_pre_report({"state": rw.MAYBE, "ahead": True}) is True
    assert rw.ahead_pre_report({"state": rw.CLOSED, "ahead": True}) is False
    assert rw.ahead_pre_report({"state": rw.OPEN, "ahead": False}) is False
    assert rw.ahead_pre_report({"state": rw.OPEN}) is False
    for bad in (None, "x", 5, [], object()):
        assert rw.ahead_pre_report(bad) is False


def test_phrases_use_fixed_names_for_every_weekday_and_month():
    days = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
    months = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
    for i in range(7):
        d = date(2026, 12, 21 + i)                   # Mon 12-21 .. Sun 12-27
        got = rw._LAST_BMO(d)
        assert got == f"reports before {days[i]}'s (Dec {d.day}) open; today is the last session before it"
    for m in range(1, 13):
        d = date(2027, m, 5)
        assert f"({months[m - 1]} 5)" in rw._NONE_BMO(d)       # no leading zero on the day


def test_the_state_never_raises_on_garbage_a_session_ahead():
    for args in ((None, None, None), (object(), object(), object()), ([], {}, 3),
                 (date(2026, 12, 21), object(), _et(2026, 12, 18, 10, 0))):
        res = rw.state(*args)
        assert res["state"] in (rw.MAYBE, rw.NOT_TODAY, rw.OPEN)


# --- the trim_sizing wrapper --------------------------------------------------------------------------------

def _data(when, iso="2026-12-21"):
    stamp = {"state": "date", "date": iso, "disagree": None}
    if when:
        stamp["when"] = when
    return {"earnings": iso, "earnings_resolved": stamp}


FRI_NOW = _et(2026, 12, 18, 15, 59, 59)


def test_wrapper_returns_the_day_ahead_state_only_when_it_is_ahead():
    d = _data("bmo")
    got = ts.day0_report_state(d, "2026-12-21", 3, FRI_NOW)
    assert got is not None and got["state"] == rw.OPEN and got["ahead"] is True
    after = ts.day0_report_state(d, "2026-12-21", 3, _et(2026, 12, 18, 16, 0))
    assert after["state"] == rw.CLOSED and after["ahead"] is True
    # an AMC reporter a session ahead is the legacy NOT_TODAY: the wrapper returns None
    assert ts.day0_report_state(_data("amc"), "2026-12-21", 3, FRI_NOW) is None
    assert ts.day0_report_state(_data("bmo"), "2026-12-21", 5, _et(2026, 12, 16, 11, 0)) is None


def test_wrapper_day0_is_unchanged():
    d = _data("bmo")
    got = ts.day0_report_state(d, "2026-12-21", 0, _et(2026, 12, 21, 9, 29, 59))
    assert got["state"] == rw.CLOSED and got["ahead"] is False
    assert ts.day0_report_state(d, "2026-12-21", 0, _et(2026, 12, 21, 9, 30))["state"] == rw.OUT


@pytest.mark.parametrize("days", [None, -1, -3])
def test_wrapper_returns_none_with_no_days_or_a_past_date(days):
    assert ts.day0_report_state(_data("bmo"), "2026-12-21", days, FRI_NOW) is None


def test_wrapper_returns_none_without_a_clock():
    assert ts.day0_report_state(_data("bmo"), "2026-12-21", 3, None) is None
    assert ts.day0_report_state(_data("bmo"), "2026-12-21", 0, None) is None


def test_wrapper_broken_clock():
    naive = datetime(2026, 12, 18, 15, 0)
    assert ts.day0_report_state(_data("bmo"), "2026-12-21", 3, naive) is None     # legacy
    got = ts.day0_report_state(_data("bmo"), "2026-12-21", 0, naive)              # unchanged
    assert got["state"] == rw.MAYBE and got["ahead"] is False


def test_wrapper_caller_days_zero_but_the_clock_is_a_day_behind():
    # The caller's "today" says the report is today, the clock still says Friday: the result
    # is the legacy NOT_TODAY dict (as before ReportDayAhead), never a day-ahead phrase.
    got = ts.day0_report_state(_data("bmo"), "2026-12-21", 0, FRI_NOW)
    assert got == rw.not_today("bmo")
    assert got["state"] == rw.NOT_TODAY and got["ahead"] is False


def test_earnings_days_omits_a_closed_day_ahead_name_and_keeps_the_open_ones():
    held = {"AAA": _data("bmo")}
    today = date(2026, 12, 18)
    assert ts.earnings_days_by_ticker(held, today, now_et=FRI_NOW) == {"AAA": 3}
    assert ts.earnings_days_by_ticker(held, today, now_et=_et(2026, 12, 18, 16, 0)) == {}
    assert ts.earnings_days_by_ticker(held, date(2026, 12, 19),
                                      now_et=_et(2026, 12, 19, 12, 0)) == {}
    assert ts.earnings_days_by_ticker(held, today) == {"AAA": 3}                  # no clock: legacy
    unk = {"AAA": _data("")}
    assert ts.earnings_days_by_ticker(unk, date(2026, 12, 19),
                                      now_et=_et(2026, 12, 19, 12, 0)) == {"AAA": 2}   # MAYBE stays
    amc = {"AAA": _data("amc")}
    assert ts.earnings_days_by_ticker(amc, date(2026, 12, 19),
                                      now_et=_et(2026, 12, 19, 12, 0)) == {"AAA": 2}


def test_report_states_by_ticker_lists_day_ahead_names_too():
    held = {"AAA": _data("bmo"), "BBB": _data("amc")}
    out = ts.report_states_by_ticker(held, date(2026, 12, 18), FRI_NOW)
    assert set(out) == {"AAA"} and out["AAA"]["state"] == rw.OPEN

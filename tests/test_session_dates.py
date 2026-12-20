"""Option B C1b (docs/plans/option-b-research-decides.md): `session_dates.session_word`
names the session a last-two-closes move belongs to, so a weekend or holiday visit never
reads "today" (ResearchTodayOnWeekend).

Time-context matrix (CLAUDE.md): weekend visit, Monday pre-market, a holiday, a bar older
than a week, an aware UTC stamp across the 2026-11-01 DST change, a naive stamp, and the
unreadable / future inputs.
"""
import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from stock_analyzer import data
from stock_analyzer.constants import HOLD_RECHECK_CALENDAR_DAYS
from stock_analyzer.session_dates import recheck_date, session_word

pytestmark = pytest.mark.fast

D = datetime.date
FALLBACK = "in the last session"


# ─── the plan's table ────────────────────────────────────────────────────────
@pytest.mark.parametrize("last_bar,today,want", [
    (D(2026, 12, 18), D(2026, 12, 20), "on Fri"),      # Fri bar, Sunday visit
    (D(2026, 12, 18), D(2026, 12, 19), "on Fri"),      # Saturday visit
    (D(2026, 12, 18), D(2026, 12, 18), "today"),       # same day
    (D(2026, 12, 18), D(2026, 12, 21), "on Fri"),      # Monday pre-market, Fri bar
    (D(2026, 12, 24), D(2026, 12, 25), "on Thu"),      # Dec 25 holiday, Thu bar
    (D(2026, 12, 14), D(2026, 12, 20), "on Mon"),      # six days back: still a weekday name
    (D(2026, 12, 13), D(2026, 12, 20), "on Dec 13"),   # seven days back: the date
    (D(2026, 12, 11), D(2026, 12, 20), "on Dec 11"),   # beyond a week: the date
    (D(2026, 3, 5), D(2026, 12, 20), "on Mar 5"),      # day without a leading zero
])
def test_session_word_per_the_plan_table(last_bar, today, want):
    assert session_word(last_bar, today) == want


def test_a_weekend_bar_is_never_called_today_on_a_weekday_visit():
    assert session_word(D(2026, 12, 20), D(2026, 12, 21)) == "on Sun"


# ─── accepted input types ────────────────────────────────────────────────────
def test_a_pandas_timestamp_and_a_datetime_are_read_as_their_date():
    assert session_word(pd.Timestamp("2026-12-18"), D(2026, 12, 20)) == "on Fri"
    assert session_word(datetime.datetime(2026, 12, 18, 16, 0), D(2026, 12, 20)) == "on Fri"
    assert session_word(pd.Timestamp("2026-12-20 16:00"), D(2026, 12, 20)) == "today"


def test_today_may_be_a_datetime_too():
    assert session_word(D(2026, 12, 18), datetime.datetime(2026, 12, 20, 9, 30)) == "on Fri"


def test_a_naive_stamp_is_taken_as_already_et():
    # 23:30 naive stays on its own calendar day (no UTC shift applied)
    assert session_word(datetime.datetime(2026, 12, 18, 23, 30), D(2026, 12, 18)) == "today"


def test_an_aware_utc_stamp_converts_to_et_first():
    # 2026-12-19 02:00 UTC is Fri 2026-12-18 21:00 EST: still Friday's session
    stamp = datetime.datetime(2026, 12, 19, 2, 0, tzinfo=ZoneInfo("UTC"))
    assert session_word(stamp, D(2026, 12, 18)) == "today"
    assert session_word(stamp, D(2026, 12, 20)) == "on Fri"
    # a tz-aware pandas stamp too
    assert session_word(pd.Timestamp("2026-12-19T02:00:00Z"), D(2026, 12, 20)) == "on Fri"


def test_an_aware_utc_stamp_across_the_2026_11_01_dst_change():
    # DST ends Sun 2026-11-01 at 06:00 UTC. 03:30 UTC that day is still EDT (Sat 23:30)
    before = pd.Timestamp("2026-11-01T03:30:00Z")
    assert session_word(before, D(2026, 10, 31)) == "today"
    assert session_word(before, D(2026, 11, 1)) == "on Sat"
    # 04:30 UTC on Nov 2 is Sun 23:30 EST (after the change)
    after = pd.Timestamp("2026-11-02T04:30:00Z")
    assert session_word(after, D(2026, 11, 1)) == "today"
    assert session_word(after, D(2026, 11, 2)) == "on Sun"


# ─── no readable date: never "today" ─────────────────────────────────────────
@pytest.mark.parametrize("bad", [None, "not a date", pd.NaT, 5, 2.5, True, object()])
def test_none_unparsable_or_numeric_is_the_last_session(bad):
    assert session_word(bad, D(2026, 12, 20)) == FALLBACK


def test_a_bar_after_today_is_the_last_session_not_a_negative_gap():
    assert session_word(D(2026, 12, 22), D(2026, 12, 20)) == FALLBACK


def test_an_unreadable_today_is_the_last_session():
    assert session_word(D(2026, 12, 18), None) == FALLBACK
    assert session_word(D(2026, 12, 18), "garbage") == FALLBACK


def test_the_word_for_a_rangeindex_frame_is_the_last_session():
    df = pd.DataFrame({"Close": [1.0, 2.0, 3.0]})
    assert session_word(df.index[-1], D(2026, 12, 20)) == FALLBACK


# ─── Option B C2 (TradePlanRecheckWeekend): recheck_date ─────────────────────
# A held Hold's "re-check {date}" is today + HOLD_RECHECK_CALENDAR_DAYS calendar days, then
# forward to the next NYSE session, so it never names a weekend or a holiday. Every row is
# checked against the app's own holiday calendar (`data.is_trading_day`).
@pytest.mark.parametrize("today,want", [
    (D(2026, 12, 18), D(2026, 12, 28)),   # Fri: +7 = Fri 12-25 (Christmas) -> Mon 12-28
    (D(2026, 12, 19), D(2026, 12, 28)),   # Sat: +7 = Sat 12-26 -> Mon
    (D(2026, 12, 20), D(2026, 12, 28)),   # Sun: +7 = Sun 12-27 -> Mon
    (D(2026, 12, 21), D(2026, 12, 28)),   # Mon: +7 = Mon 12-28, already a session
    (D(2026, 12, 24), D(2026, 12, 31)),   # Thu: +7 = Thu 12-31
    (D(2026, 12, 25), D(2027, 1, 4)),     # Fri: +7 = Fri 2027-01-01 (New Year's Day) -> Mon
    (D(2026, 11, 19), D(2026, 11, 27)),   # Thu: +7 = Thu 11-26 (Thanksgiving) -> Fri
    (D(2026, 10, 31), D(2026, 11, 9)),    # Sat: +7 = Sat 11-07 -> Mon 11-09 (DST ended 11-01)
    (D(2027, 3, 14), D(2027, 3, 22)),     # Sun (DST starts): +7 = Sun 03-21 -> Mon
])
def test_recheck_date_per_the_plan_table(today, want):
    assert recheck_date(today) == want


def test_the_recheck_date_is_always_a_trading_day_a_week_or_more_out():
    d = D(2026, 1, 1)
    while d < D(2027, 12, 31):
        out = recheck_date(d)
        assert data.is_trading_day(out), d
        assert (out - d).days >= HOLD_RECHECK_CALENDAR_DAYS, d
        # never skips past a session it could have used: the day before is a non-session
        # (or the plain +N date itself)
        plain = d + datetime.timedelta(days=HOLD_RECHECK_CALENDAR_DAYS)
        assert out == plain or all(
            not data.is_trading_day(plain + datetime.timedelta(days=k))
            for k in range((out - plain).days)), d
        d += datetime.timedelta(days=1)


def test_a_plain_session_day_is_kept_as_is():
    assert recheck_date(D(2026, 12, 22)) == D(2026, 12, 29)   # Tue -> Tue
    assert HOLD_RECHECK_CALENDAR_DAYS == 7


def test_recheck_date_formats_the_way_the_page_does():
    assert recheck_date(D(2026, 12, 18)).strftime("%b %d") == "Dec 28"

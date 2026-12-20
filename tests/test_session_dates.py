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

from stock_analyzer.session_dates import session_word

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

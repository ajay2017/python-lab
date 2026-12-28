"""ToneFlipCaptionWrongRule (owner wording 2026-12-28): `tone_freshness.bear_hold_caption`, the
shared `HOLD_LIFTS` text and the rule-only bear wording.

Every datetime is aware ET; the helper reads no clock (`now_et` is passed in)."""
from __future__ import annotations

import inspect
from datetime import date, datetime
from zoneinfo import ZoneInfo

from stock_analyzer import hold_reasons, tone_freshness as tf
from stock_analyzer.constants import BRIEF_AUTO_REFRESH_MINUTES, MARKET_TONE_BEAR_PCT

ET = ZoneInfo("America/New_York")


def _et(y, m, d, hh=0, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=ET)


BASE = f"No new buys or adds while {tf.BEAR_RULE}."


def _cap(read_at, today, now_et=None):
    return tf.bear_hold_caption(read_at, today, now_et)


# ── the shared wording ───────────────────────────────────────────────────────
def test_bear_rule_is_built_from_the_constant_and_says_latest_session():
    assert tf.BEAR_RULE == (
        f"the S&P 500 is down {abs(MARKET_TONE_BEAR_PCT):g}% or more in its latest session")
    assert "today" not in tf.BEAR_RULE and "on the day" not in tf.BEAR_RULE


def test_hold_lifts_text_is_shared_and_has_no_trailing_period():
    assert tf.HOLD_LIFTS == "This hold lifts on the first Grow Today build where it isn't"


def test_leads_note_bear_ends_with_hold_lifts():
    note = hold_reasons.leads_note("bear")
    assert note == (f"New buys are held while {tf.BEAR_RULE}; these weren't checked and carry "
                    f"no verdict. {tf.HOLD_LIFTS}.")
    assert note.endswith(tf.HOLD_LIFTS + ".")


def test_subtitle_and_watchlist_prefix_have_no_today():
    sub = tf.grow_header_view({}, "bear")["subtitle"]
    assert sub == "New buys and adds are held."
    assert "today" not in sub


# ── in-session ───────────────────────────────────────────────────────────────
def test_in_session_read_says_when_the_hold_lifts():
    d = date(2026, 12, 28)
    cap = _cap(_et(2026, 12, 28, 11, 0), d, _et(2026, 12, 28, 11, 5))
    assert cap == (f"{BASE} {tf.HOLD_LIFTS}: Grow Today rebuilds every "
                   f"{BRIEF_AUTO_REFRESH_MINUTES} minutes in market hours while this page is "
                   "open (📌 Built at, above), or now with 🔄 Refresh Signals.")
    assert tf.HOLD_LIFTS in cap


def test_in_session_accepts_a_datetime_for_today():
    cap = _cap(_et(2026, 12, 28, 11, 0), _et(2026, 12, 28, 11, 5), _et(2026, 12, 28, 11, 5))
    assert tf.HOLD_LIFTS in cap


# ── time-context matrix ──────────────────────────────────────────────────────
def test_pre_open_names_the_last_move_and_the_open():
    cap = _cap(_et(2026, 12, 29, 8, 0), date(2026, 12, 29), _et(2026, 12, 29, 8, 0))
    assert cap == (f"{BASE} That was Mon Dec 28's move; the S&P 500 is read again "
                   f"after the {tf._open_text()} open.")
    assert "9:30 AM ET" in cap


def test_after_close_names_the_session_and_the_next_one():
    cap = _cap(_et(2026, 12, 28, 16, 30), date(2026, 12, 28), _et(2026, 12, 28, 16, 30))
    assert cap == (f"{BASE} That was Mon Dec 28's move; the S&P 500 is read again "
                   "on Tue Dec 29 after the open.")


def test_saturday_names_thursday_and_the_next_session():
    cap = _cap(_et(2026, 12, 26, 10, 0), date(2026, 12, 26), _et(2026, 12, 26, 10, 0))
    assert "That was Thu Dec 24's move" in cap
    assert "is read again on Mon Dec 28 after the open." in cap


def test_holiday_names_the_prior_session_and_the_next_one():
    cap = _cap(_et(2026, 12, 25, 10, 0), date(2026, 12, 25), _et(2026, 12, 25, 10, 0))
    assert "That was Thu Dec 24's move" in cap
    assert "is read again on Mon Dec 28 after the open." in cap


def test_half_day_after_its_early_close_reads_as_after_close():
    # Fri 2026-11-27 closes at 13:00; the next session is Mon Nov 30
    cap = _cap(_et(2026, 11, 27, 13, 30), date(2026, 11, 27), _et(2026, 11, 27, 13, 30))
    assert cap == (f"{BASE} That was Fri Nov 27's move; the S&P 500 is read again "
                   "on Mon Nov 30 after the open.")


def test_half_day_before_its_close_is_in_session():
    cap = _cap(_et(2026, 11, 27, 12, 0), date(2026, 11, 27), _et(2026, 11, 27, 12, 30))
    assert tf.HOLD_LIFTS in cap


def test_dst_change_day_pre_open():
    # Mon 2027-03-15 is the first weekday after the spring-forward Sunday (2027-03-14)
    cap = _cap(_et(2027, 3, 15, 8, 0), date(2027, 3, 15), _et(2027, 3, 15, 8, 0))
    assert cap == (f"{BASE} That was Fri Mar 12's move; the S&P 500 is read again after the "
                   f"{tf._open_text()} open.")


def test_an_earlier_day_read_says_next_build():
    cap = _cap(_et(2026, 12, 28, 11, 0), date(2026, 12, 29), _et(2026, 12, 29, 11, 0))
    assert cap == (f"{BASE} That was Mon Dec 28's move; Grow Today reads the S&P 500 again "
                   "at its next build.")


# ── fails to the bare rule, never a wrong timing claim ───────────────────────
def test_calendar_failure_returns_the_bare_rule(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("calendar down")
    monkeypatch.setattr(tf, "_not_today_hold", boom)
    assert _cap(_et(2026, 12, 28, 11, 0), date(2026, 12, 28), _et(2026, 12, 28, 11, 5)) == BASE


def test_session_close_failure_returns_the_bare_rule(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("calendar down")
    monkeypatch.setattr(tf.session_phase, "session_close", boom)
    assert _cap(_et(2026, 12, 28, 11, 0), date(2026, 12, 28), _et(2026, 12, 28, 11, 5)) == BASE


def test_unusable_read_time_returns_the_bare_rule():
    d, now = date(2026, 12, 28), _et(2026, 12, 28, 11, 5)
    for junk in (None, datetime(2026, 12, 28, 11, 0), "2026-12-28T11:00", 5, object()):
        assert _cap(junk, d, now) == BASE


def test_unusable_today_returns_the_bare_rule():
    r = _et(2026, 12, 28, 11, 0)
    for junk in (None, "2026-12-28", 5, object()):
        assert _cap(r, junk, _et(2026, 12, 28, 11, 5)) == BASE


def test_never_raises_on_junk_for_any_argument():
    junk = (None, "x", 0, 1.5, [], {}, object(), datetime(2026, 1, 1), date(2026, 1, 1))
    for a in junk:
        for b in junk:
            for c in junk:
                assert isinstance(tf.bear_hold_caption(a, b, c), str)


def test_a_junk_now_et_still_judges_from_the_reads_own_time():
    # same convention as `_not_today_hold`: a non-aware now_et falls back to the read's own time
    cap = _cap(_et(2026, 12, 28, 11, 0), date(2026, 12, 28), None)
    assert tf.HOLD_LIFTS in cap


# ── no hand-typed figures; no clock ──────────────────────────────────────────
def test_helper_source_has_no_hand_typed_figure_or_clock_read():
    src = inspect.getsource(tf.bear_hold_caption)
    assert "30 minutes" not in src and "0.5" not in src and "9:30" not in src
    assert "now(" not in src and "today(" not in src and "utcnow" not in src


def test_a_monday_holiday_names_tuesday():
    # Mon 2027-01-18 is MLK Day (NYSE closed): the latest move is Fri Jan 15's
    cap = _cap(_et(2027, 1, 18, 10, 0), date(2027, 1, 18), _et(2027, 1, 18, 10, 0))
    assert cap == (f"{BASE} That was Fri Jan 15's move; the S&P 500 is read again "
                   "on Tue Jan 19 after the open.")


def test_a_page_left_open_past_the_close_switches_to_the_after_close_text():
    cap = _cap(_et(2026, 12, 28, 11, 0), date(2026, 12, 28), _et(2026, 12, 28, 16, 5))
    assert cap == (f"{BASE} That was Mon Dec 28's move; the S&P 500 is read again "
                   "on Tue Dec 29 after the open.")


def test_a_read_dated_after_today_says_next_build():
    # a midnight-straddling build: the read is stamped 00:05 on the next day
    cap = _cap(_et(2026, 12, 29, 0, 5), date(2026, 12, 28), _et(2026, 12, 29, 0, 5))
    assert cap.startswith(BASE + " ") and cap.endswith("Grow Today reads the S&P 500 again at its next build.")

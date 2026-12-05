"""session_labels: Evening Debrief closed-day mode (B4) and Markets-dock tile footer
label (B5). Time-context matrix: weekend, holiday, DST day, after hours, pre-open."""
import datetime as dt

import pytest
import pytz

from stock_analyzer import session_labels as sl

pytestmark = pytest.mark.fast
ET = pytz.timezone("America/New_York")


def _et(y, m, d, h=12, mi=0):
    return ET.localize(dt.datetime(y, m, d, h, mi))


# ── debrief_mode ──────────────────────────────────────────────────────────────
def test_saturday_is_closed_with_friday_as_last_session():
    r = sl.debrief_mode(_et(2026, 11, 28, 9, 2))
    assert r["mode"] == "closed"
    assert r["last_session"] == dt.date(2026, 11, 27)


def test_thanksgiving_is_closed_with_wednesday_as_last_session():
    r = sl.debrief_mode(_et(2026, 11, 26, 16, 0))
    assert (r["mode"], r["last_session"]) == ("closed", dt.date(2026, 11, 25))


def test_christmas_friday_is_closed_with_thursday_as_last_session():
    r = sl.debrief_mode(_et(2026, 12, 25, 18, 0))
    assert (r["mode"], r["last_session"]) == ("closed", dt.date(2026, 12, 24))


def test_dst_sunday_is_closed():
    r = sl.debrief_mode(_et(2027, 3, 14, 12, 0))
    assert (r["mode"], r["last_session"]) == ("closed", dt.date(2027, 3, 12))


def test_dst_fall_back_sunday_is_closed():
    r = sl.debrief_mode(_et(2026, 11, 1, 1, 30))
    assert (r["mode"], r["last_session"]) == ("closed", dt.date(2026, 10, 30))


def test_closed_at_any_hour_on_a_closed_day():
    for h in (0, 8, 15, 16, 23):
        assert sl.debrief_mode(_et(2026, 11, 28, h))["mode"] == "closed"


def test_trading_day_split_at_1530():
    assert sl.debrief_mode(_et(2026, 11, 30, 10, 0))["mode"] == "preview"
    assert sl.debrief_mode(_et(2026, 11, 30, 15, 29))["mode"] == "preview"
    assert sl.debrief_mode(_et(2026, 11, 30, 15, 30))["mode"] == "full"
    assert sl.debrief_mode(_et(2026, 11, 30, 15, 31))["mode"] == "full"
    assert sl.debrief_mode(_et(2026, 11, 30, 21, 0))["mode"] == "full"


def test_trading_day_has_no_last_session_and_a_countdown_only_in_preview():
    p = sl.debrief_mode(_et(2026, 11, 30, 9, 0))
    assert p["last_session"] is None
    assert p["hours_to_full"] == pytest.approx(6.5)
    assert sl.debrief_mode(_et(2026, 11, 30, 16, 0))["hours_to_full"] is None
    assert sl.debrief_mode(_et(2026, 11, 28, 9, 0))["hours_to_full"] is None


def test_after_hours_utc_next_day_reads_et_day():
    # 21:00 ET Mon 11-30 = 02:00 UTC Tue 12-01: still Monday's full debrief.
    utc = dt.datetime(2026, 12, 1, 2, 0, tzinfo=dt.timezone.utc)
    assert sl.debrief_mode(utc)["mode"] == "full"
    # 21:00 ET Fri 11-27 = 02:00 UTC Sat 11-28: Friday is a trading day, not closed.
    utc = dt.datetime(2026, 11, 28, 2, 0, tzinfo=dt.timezone.utc)
    assert sl.debrief_mode(utc)["mode"] == "full"


def test_debrief_mode_never_raises_on_garbage():
    assert sl.debrief_mode(None)["mode"] in ("closed", "preview", "full")


def test_closed_text():
    assert sl.debrief_closed_text(dt.date(2026, 11, 27)) == (
        "Market closed today. The last session was Fri Nov 27; "
        "the numbers below are from its close.")
    assert "Mon Dec 7" in sl.debrief_closed_text(dt.date(2026, 12, 7))
    assert sl.debrief_closed_text(None) == (
        "Market closed today. The numbers below are from the last session's close.")


# ── tile_session_label ────────────────────────────────────────────────────────
def test_tile_pre_open_tuesday_is_monday_close():
    assert sl.tile_session_label(_et(2026, 11, 24, 7, 50)) == "Mon close"


def test_tile_monday_morning_is_friday_close():
    assert sl.tile_session_label(_et(2026, 11, 30, 8, 0)) == "Fri close"


def test_tile_day_after_thanksgiving_pre_open_is_wednesday_close():
    assert sl.tile_session_label(_et(2026, 11, 27, 7, 0)) == "Wed close"


def test_tile_thanksgiving_is_wednesday_close():
    assert sl.tile_session_label(_et(2026, 11, 26, 12, 0)) == "Wed close"


def test_tile_christmas_is_thursday_close():
    assert sl.tile_session_label(_et(2026, 12, 25, 12, 0)) == "Thu close"


def test_tile_after_close_is_today():
    assert sl.tile_session_label(_et(2026, 11, 30, 16, 5)) == "Mon close"
    assert sl.tile_session_label(_et(2026, 11, 30, 16, 0)) == "Mon close"
    assert sl.tile_session_label(_et(2026, 11, 30, 21, 0)) == "Mon close"


def test_tile_during_hours_is_none():
    assert sl.tile_session_label(_et(2026, 11, 30, 10, 0)) is None
    assert sl.tile_session_label(_et(2026, 11, 30, 9, 30)) is None
    assert sl.tile_session_label(_et(2026, 11, 30, 15, 59)) is None


def test_tile_just_before_open_is_prior_session():
    assert sl.tile_session_label(_et(2026, 11, 30, 9, 29)) == "Fri close"


def test_tile_early_close_day_after_close_is_today():
    # Thu 2026-12-24 closes 13:00 ET (NYSE_EARLY_CLOSES).
    assert sl.tile_session_label(_et(2026, 12, 24, 14, 0)) == "Thu close"
    assert sl.tile_session_label(_et(2026, 12, 24, 12, 0)) is None


def test_tile_dst_days():
    # Sun 2027-03-14 (spring forward) -> Fri close; Mon 03-15 pre-open -> Fri close.
    assert sl.tile_session_label(_et(2027, 3, 14, 12, 0)) == "Fri close"
    assert sl.tile_session_label(_et(2027, 3, 15, 8, 0)) == "Fri close"
    # Sun 2026-11-01 (fall back) -> Fri close.
    assert sl.tile_session_label(_et(2026, 11, 1, 12, 0)) == "Fri close"


def test_tile_utc_after_hours_reads_et_day():
    utc = dt.datetime(2026, 12, 1, 2, 0, tzinfo=dt.timezone.utc)  # 21:00 ET Mon 11-30
    assert sl.tile_session_label(utc) == "Mon close"


def test_tile_far_back_session_uses_date_form():
    # Only reachable when the calendar skips many days; exercise the formatter directly.
    assert sl.session_close_label(dt.date(2026, 11, 20), dt.date(2026, 11, 30)) == "Nov 20 close"
    assert sl.session_close_label(dt.date(2026, 11, 24), dt.date(2026, 11, 30)) == "Tue close"
    # exactly 6 calendar days back is still the weekday form, 7 is the date form
    assert sl.session_close_label(dt.date(2026, 11, 24), dt.date(2026, 11, 30)) == "Tue close"
    assert sl.session_close_label(dt.date(2026, 11, 23), dt.date(2026, 11, 30)) == "Nov 23 close"


def test_tile_naive_clock_is_none():
    assert sl.tile_session_label(dt.datetime(2026, 11, 30, 8, 0)) is None


def test_moves_basis_text():
    assert sl.moves_basis_text("Mon close") == "moves are from the Mon close"


# ── early close: full = 30 minutes before the day's REAL close ────────────────────
def _text(t):
    m = sl.debrief_mode(t)
    return m, sl.debrief_mode_text(m, "NOW")


def test_early_close_dec24_noon_is_preview_unlocking_at_1230():
    m, txt = _text(_et(2026, 12, 24, 12, 0))
    assert m["mode"] == "preview"
    assert m["hours_to_full"] == pytest.approx(0.5)
    assert "unlocks at 12:30 PM ET (0.5h from now)" in txt


def test_early_close_dec24_1245_is_full_closing_at_1pm():
    m, txt = _text(_et(2026, 12, 24, 12, 45))
    assert m["mode"] == "full" and m["after_close"] is False
    assert "Market closes at 1:00 PM ET. This is the day's closing review." in txt


def test_early_close_dec24_1230_boundary_and_1229():
    assert sl.debrief_mode(_et(2026, 12, 24, 12, 29))["mode"] == "preview"
    assert sl.debrief_mode(_et(2026, 12, 24, 12, 30))["mode"] == "full"


def test_early_close_dec24_after_close_says_closed_at_1pm():
    m, txt = _text(_et(2026, 12, 24, 14, 0))
    assert m["mode"] == "full" and m["after_close"] is True
    assert "Market closed at 1:00 PM ET. This is the day's closing review." in txt
    assert sl.debrief_mode(_et(2026, 12, 24, 13, 0))["after_close"] is True
    assert sl.debrief_mode(_et(2026, 12, 24, 12, 59))["after_close"] is False


def test_early_close_black_friday_same_rule():
    assert sl.debrief_mode(_et(2026, 11, 27, 12, 0))["mode"] == "preview"
    m, txt = _text(_et(2026, 11, 27, 12, 45))
    assert m["mode"] == "full" and "closes at 1:00 PM ET" in txt
    m, txt = _text(_et(2026, 11, 27, 14, 0))
    assert "Market closed at 1:00 PM ET." in txt
    assert "unlocks at 12:30 PM ET" in _text(_et(2026, 11, 27, 9, 0))[1]


def test_normal_day_full_closes_at_4pm_then_closed_at_4pm():
    m, txt = _text(_et(2026, 11, 30, 15, 45))
    assert m["mode"] == "full"
    assert "Market closes at 4:00 PM ET. This is the day's closing review." in txt
    m, txt = _text(_et(2026, 11, 30, 16, 30))
    assert "Market closed at 4:00 PM ET. This is the day's closing review." in txt
    assert "unlocks at 3:30 PM ET" in _text(_et(2026, 11, 30, 10, 0))[1]


def test_unlock_lead_is_derived_not_a_new_literal():
    assert sl._FULL_DEBRIEF_LEAD == dt.timedelta(minutes=30)


def test_closed_and_garbage_text():
    _, txt = _text(_et(2026, 11, 28, 9, 2))
    assert txt == ("As of NOW. Market closed today. The last session was Fri Nov 27; "
                   "the numbers below are from its close.")
    assert "Numbers below are mid-day snapshots" in sl.debrief_mode_text(sl.debrief_mode(None), "NOW")
    assert sl.debrief_mode_text(None, "NOW")  # never raises


def test_text_after_hours_utc_reads_et_close():
    utc = dt.datetime(2026, 12, 25, 2, 0, tzinfo=dt.timezone.utc)  # 21:00 ET Thu 12-24
    assert "Market closed at 1:00 PM ET" in sl.debrief_mode_text(sl.debrief_mode(utc), "NOW")

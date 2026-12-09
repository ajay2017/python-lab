"""Pure-logic tests for stock_analyzer.stop_breach_timing (StopBreachNextOpenInSession C1)."""
from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest

from stock_analyzer import session_phase
from stock_analyzer import stop_breach_timing as sbt
from stock_analyzer.constants import STOP_RECOVERY_MARGIN_PCT
from stock_analyzer.market_time import ET

SHARES = "2"


def at(y, mo, d, h=10, mi=0, s=0):
    return ET.localize(datetime(y, mo, d, h, mi, s))   # ET is a pytz zone: localize, never tzinfo=


def run(now, last_close, last_session, stop=100.0, **over):
    return sbt.decide(now, stop=stop, last_close=last_close, last_session=last_session,
                      **over)


# last completed close for Mon 2026-12-07 is Fri 2026-12-04
MON = (2026, 12, 7)
FRI_SESS = date(2026, 12, 4)
BELOW, ABOVE = 99.0, 105.0


# ── phase boundaries ─────────────────────────────────────────────────────────
def test_pre_open_close_breach_is_today_open():
    t = run(at(*MON, 9, 29, 59), BELOW, FRI_SESS)
    assert t["when"] == sbt.TODAY_OPEN and t["cause"] == sbt.CLOSE


def test_pre_open_unknown_is_today_open_and_intraday_is_watch():
    assert run(at(*MON, 9, 29, 59), None, FRI_SESS)["when"] == sbt.TODAY_OPEN
    t = run(at(*MON, 9, 29, 59), ABOVE, FRI_SESS)
    assert t["when"] == sbt.WATCH_CLOSE
    assert sbt.directive(t, SHARES).startswith(
        "Below the stop before the open; if today closes below, sell all 2 shares at "
        "tomorrow's open (Tue Dec 8)")


@pytest.mark.parametrize("h,mi,s", [(9, 30, 0), (15, 59, 59)])
def test_open_phase_by_cause(h, mi, s):
    now = at(*MON, h, mi, s)
    assert run(now, BELOW, FRI_SESS)["when"] == sbt.SELL_NOW
    assert run(now, ABOVE, FRI_SESS)["when"] == sbt.WATCH_CLOSE
    assert run(now, None, FRI_SESS)["when"] == sbt.CHECK_CLOSE


def test_after_close_is_next_open_with_date():
    t = run(at(*MON, 16, 0, 0), BELOW, FRI_SESS)
    assert t["when"] == sbt.NEXT_OPEN and t["next_session"] == date(2026, 12, 8)
    assert "the next open (Tue Dec 8)" in sbt.directive(t, SHARES)


def test_watch_close_text_in_session():
    t = run(at(*MON, 10, 0), ABOVE, FRI_SESS)
    assert sbt.directive(t, SHARES) == (
        "Below the stop intraday; if it closes below, sell all 2 shares at "
        "tomorrow's open (Tue Dec 8).")
    assert sbt.action(t) == "WATCH THE CLOSE — Below Stop Intraday"
    assert sbt.trigger(t) == "Not the exit signal yet: today's close decides it."


def test_sell_now_text_names_the_close_day():
    t = run(at(2026, 12, 8, 10, 0), BELOW, date(2026, 12, 7))
    assert t["when"] == sbt.SELL_NOW
    assert sbt.directive(t, SHARES) == (
        "Sell all 2 shares now: the stop broke at Monday's close and today's open "
        "has passed.")
    assert sbt.action(t) == "SELL — Stop Breached"
    assert sbt.trigger(t) == "Already breached — this is the exit signal, not a watch."


# ── weekends, holidays, half days ────────────────────────────────────────────
def test_friday_intraday_says_the_next_open_not_tomorrow():
    t = run(at(2026, 12, 11, 10, 0), ABOVE, date(2026, 12, 10))
    assert t["when"] == sbt.WATCH_CLOSE
    txt = sbt.directive(t, SHARES)
    assert "the next open (Mon Dec 14)" in txt and "tomorrow" not in txt
    assert "tomorrow" not in sbt.clause(t)


@pytest.mark.parametrize("now", [at(2026, 12, 11, 16, 0), at(2026, 12, 12, 11, 0),
                                 at(2026, 12, 13, 11, 0)])
def test_friday_close_and_weekend_are_next_open_monday(now):
    t = run(now, BELOW, date(2026, 12, 10))
    assert t["when"] == sbt.NEXT_OPEN
    assert "Mon Dec 14" in sbt.directive(t, SHARES)


def test_christmas_friday_next_open_is_monday_dec_28():
    t = run(at(2026, 12, 25, 11, 0), BELOW, date(2026, 12, 24))
    assert t["when"] == sbt.NEXT_OPEN and "Mon Dec 28" in sbt.directive(t, SHARES)


def test_half_day_close_at_13_00():
    last = date(2026, 12, 23)
    t = run(at(2026, 12, 24, 12, 59, 59), ABOVE, last)
    assert t["when"] == sbt.WATCH_CLOSE
    assert "the next open (Mon Dec 28)" in sbt.directive(t, SHARES)
    t2 = run(at(2026, 12, 24, 13, 0, 0), ABOVE, last)
    assert t2["when"] == sbt.NEXT_OPEN and "Mon Dec 28" in sbt.directive(t2, SHARES)


def test_monday_after_christmas_expects_thursday_session():
    t = run(at(2026, 12, 28, 10, 0), BELOW, date(2026, 12, 24))
    assert t["when"] == sbt.SELL_NOW
    assert "Thursday's close" in sbt.directive(t, SHARES)


# ── DST, naive clocks ────────────────────────────────────────────────────────
@pytest.mark.parametrize("now,txt", [(at(2026, 11, 1, 12, 0), "Mon Nov 2"),
                                     (at(2027, 3, 14, 12, 0), "Mon Mar 15")])
def test_dst_change_sundays_next_open_is_monday(now, txt):
    t = run(now, BELOW, date(2026, 10, 30))
    assert t["when"] == sbt.NEXT_OPEN and txt in sbt.directive(t, SHARES)


def test_dst_monday_open_flips_at_0930_edt():
    last = date(2027, 3, 12)
    assert run(at(2027, 3, 15, 9, 29, 59), BELOW, last)["when"] == sbt.TODAY_OPEN
    assert run(at(2027, 3, 15, 9, 30, 0), BELOW, last)["when"] == sbt.SELL_NOW


def test_naive_clock_is_no_clock_and_never_raises():
    t = run(datetime(2026, 12, 7, 10, 0), BELOW, FRI_SESS)
    assert t["when"] == sbt.NO_CLOCK
    assert sbt.directive(t, SHARES) == "Sell all 2 shares at the next open — mechanical stop rule."
    for bad in (None, "x", 5):
        assert run(bad, BELOW, FRI_SESS)["when"] == sbt.NO_CLOCK


# ── close vs stop ────────────────────────────────────────────────────────────
@pytest.mark.parametrize("close,cause", [(100.00, sbt.CLOSE), (100.04, sbt.CLOSE),
                                         (100.06, sbt.INTRADAY)])
def test_gap_rounding_rule_at_the_stop(close, cause):
    assert run(at(*MON, 10, 0), close, FRI_SESS)["cause"] == cause


@pytest.mark.parametrize("bad", [None, float("nan"), 0, -1, "x"])
def test_unreadable_close(bad):
    assert run(at(*MON, 10, 0), bad, FRI_SESS)["when"] == sbt.CHECK_CLOSE
    assert run(at(*MON, 9, 0), bad, FRI_SESS)["when"] == sbt.TODAY_OPEN
    assert run(at(*MON, 17, 0), bad, FRI_SESS)["when"] == sbt.NEXT_OPEN


def test_check_close_text_is_conditional():
    t = run(at(*MON, 10, 0), None, FRI_SESS)
    assert t["cause"] == sbt.UNKNOWN
    txt = sbt.directive(t, SHARES)
    assert "Friday's close" in txt and "at or below the stop then in force" in txt
    assert "tomorrow's open (Tue Dec 8) only if today closes below" in txt
    assert sbt.action(t) == "SELL — Stop Breached"
    for frag in (txt, sbt.clause(t), sbt.trigger(t)):
        assert "couldn't read" not in frag and "couldn't be read" not in frag
    assert "couldn't confirm" in txt and "then in force" in sbt.clause(t)
    assert "couldn't confirm" in sbt.clause(t) and "couldn't confirm" in sbt.trigger(t)


def test_stale_session_close_above_is_unknown():
    t = run(at(*MON, 10, 0), ABOVE, date(2026, 12, 3))
    assert t["cause"] == sbt.UNKNOWN and t["when"] == sbt.CHECK_CLOSE
    assert t["check_session"] == FRI_SESS


def test_stale_session_close_below_names_that_close():
    t = run(at(*MON, 10, 0), BELOW, date(2026, 12, 3))
    assert t["cause"] == sbt.CLOSE and t["when"] == sbt.SELL_NOW
    assert "the close on Thu Dec 3" in sbt.directive(t, SHARES)


@pytest.mark.parametrize("bad", [None, "garbage", float("nan")])
def test_unparseable_last_session_is_unknown(bad):
    t = run(at(*MON, 10, 0), BELOW, bad)
    assert t["cause"] == sbt.UNKNOWN and t["when"] == sbt.CHECK_CLOSE


def test_last_session_that_is_today_is_not_trusted():
    t = run(at(*MON, 10, 0), BELOW, date(2026, 12, 7))
    assert t["cause"] == sbt.UNKNOWN


# ── episode start ────────────────────────────────────────────────────────────
def test_bought_today_is_intraday_even_with_close_below():
    t = run(at(*MON, 10, 0), BELOW, FRI_SESS, stop_since=date(2026, 12, 7))
    assert t["cause"] == sbt.INTRADAY and t["when"] == sbt.WATCH_CLOSE


def test_bought_on_last_close_day_is_tested_normally():
    """The buy-day stop (`_buy_day`) equals the next session's entry anchor, so the first
    close of an episode is judged like any other (pinned in tests/test_held_stop.py)."""
    t = run(at(*MON, 10, 0), BELOW, FRI_SESS, stop_since=FRI_SESS)
    assert t["cause"] == sbt.CLOSE and t["when"] == sbt.SELL_NOW
    t2 = run(at(*MON, 10, 0), ABOVE, FRI_SESS, stop_since=FRI_SESS)
    assert t2["cause"] == sbt.INTRADAY and t2["when"] == sbt.WATCH_CLOSE


TUE = (2026, 12, 8)


def test_stale_frame_below_the_stop_is_still_a_sale():
    t = run(at(*TUE, 10, 0), BELOW, date(2026, 12, 3), stop_since=date(2026, 12, 3))
    assert t["cause"] == sbt.CLOSE and t["when"] == sbt.SELL_NOW
    assert "the close on Thu Dec 3" in sbt.directive(t, SHARES)


def test_stale_frame_above_the_stop_is_unknown():
    t = run(at(*TUE, 10, 0), 101.0, date(2026, 12, 3), stop_since=date(2026, 12, 3))
    assert t["cause"] == sbt.UNKNOWN and t["when"] == sbt.CHECK_CLOSE


@pytest.mark.parametrize("close", [BELOW, ABOVE, None])
def test_position_began_after_the_last_readable_close_is_unknown(close):
    mon = date(2026, 12, 7)
    t = run(at(*TUE, 10, 0), close, FRI_SESS, stop_since=mon)
    assert t["cause"] == sbt.UNKNOWN and t["when"] == sbt.CHECK_CLOSE
    assert "began after the last readable close" in t["reason"]
    assert run(at(*TUE, 9, 0), close, FRI_SESS, stop_since=mon)["when"] == sbt.TODAY_OPEN


# ── a rebuilt prior_session stop ─────────────────────────────────────────────
def prior(close, **over):
    return run(at(*MON, 10, 0), close, FRI_SESS, stop_basis="prior_session", **over)


def test_prior_session_basis_without_a_carry_cannot_say_intraday():
    t = prior(ABOVE, carried=None)
    assert t["cause"] == sbt.UNKNOWN and t["when"] == sbt.CHECK_CLOSE
    assert "rebuilt from the prior close each day" in t["reason"]
    assert prior(ABOVE, carried=float("nan"))["cause"] == sbt.UNKNOWN


def test_prior_session_basis_with_an_applied_carry_is_judged_normally():
    assert prior(ABOVE, carried=98.5)["cause"] == sbt.INTRADAY


def test_prior_session_basis_close_breach_is_still_a_close_breach():
    t = prior(BELOW)
    assert t["cause"] == sbt.CLOSE and t["when"] == sbt.SELL_NOW


def test_manual_stop_ignores_the_prior_session_basis_rule():
    t = prior(ABOVE, stop_type="Manual", manual_set_at=BEFORE_CLOSE, auto_stop=90.0)
    assert t["cause"] == sbt.INTRADAY
    assert run(at(*MON, 10, 0), ABOVE, FRI_SESS, stop_basis="full")["cause"] == sbt.INTRADAY


def test_bought_before_last_close_day_is_tested_normally():
    t = run(at(*MON, 10, 0), BELOW, FRI_SESS, stop_since=date(2026, 12, 3))
    assert t["cause"] == sbt.CLOSE


def test_stop_since_with_unparseable_last_session_falls_back_to_today():
    assert run(at(*MON, 10, 0), BELOW, "x", stop_since=date(2026, 12, 7))["cause"] == sbt.INTRADAY
    assert run(at(*MON, 10, 0), BELOW, "x", stop_since=date(2026, 12, 1))["cause"] == sbt.UNKNOWN


# ── manual stops ─────────────────────────────────────────────────────────────
AFTER_CLOSE = "2026-12-05T15:00:00+00:00"    # after Fri 16:00 ET
BEFORE_CLOSE = "2026-12-03T15:00:00+00:00"


def manual(close, set_at, auto):
    return run(at(*MON, 10, 0), close, FRI_SESS, stop_type="Manual",
               manual_set_at=set_at, auto_stop=auto)


def test_manual_set_after_close_without_auto_is_intraday():
    assert manual(BELOW, AFTER_CLOSE, None)["cause"] == sbt.INTRADAY


def test_manual_set_after_close_tests_against_auto_stop():
    assert manual(89.0, AFTER_CLOSE, 90.0)["cause"] == sbt.CLOSE
    assert manual(95.0, AFTER_CLOSE, 90.0)["cause"] == sbt.INTRADAY


def test_manual_set_before_close_tests_against_the_manual_stop():
    assert manual(95.0, BEFORE_CLOSE, 90.0)["cause"] == sbt.CLOSE
    assert manual(ABOVE, BEFORE_CLOSE, 90.0)["cause"] == sbt.INTRADAY


def test_manual_set_before_close_on_the_entry_day_still_stood_at_that_close():
    """Bought Fri 12-04 with a manual stop set Fri 10:00 ET, closed below it Fri: the manual
    stop stood at that close, so the entry-anchor rule (stop_since >= last_session) must not
    turn it into a watch-the-close (a day's delay on a sale)."""
    set_fri_morning = "2026-12-04T15:00:00+00:00"    # Fri 10:00 ET
    t = run(at(*MON, 10, 0), 95.0, FRI_SESS, stop_type="Manual",
            manual_set_at=set_fri_morning, auto_stop=None, stop_since=FRI_SESS)
    assert t["cause"] == sbt.CLOSE and t["when"] == sbt.SELL_NOW
    # set after that close: the entry-anchor rule applies again (no stop stood then)
    t2 = run(at(*MON, 10, 0), 95.0, FRI_SESS, stop_type="Manual",
             manual_set_at=AFTER_CLOSE, auto_stop=90.0, stop_since=FRI_SESS)
    assert t2["cause"] == sbt.INTRADAY


@pytest.mark.parametrize("bad", [None, "not a date", float("nan")])
def test_manual_unparseable_set_at_is_unknown(bad):
    t = manual(BELOW, bad, 90.0)
    assert t["cause"] == sbt.UNKNOWN and t["when"] == sbt.CHECK_CLOSE


# ── text builders ────────────────────────────────────────────────────────────
def _all_whens():
    base = at(*MON, 10, 0)
    return [run(base, BELOW, FRI_SESS), run(base, ABOVE, FRI_SESS),
            run(base, None, FRI_SESS), run(at(*MON, 9, 0), BELOW, FRI_SESS),
            run(at(*MON, 9, 0), ABOVE, FRI_SESS), run(at(*MON, 17, 0), BELOW, FRI_SESS),
            run(at(2026, 12, 11, 10, 0), ABOVE, date(2026, 12, 10)),
            run(datetime(2026, 12, 7, 10, 0), BELOW, FRI_SESS)]


def test_every_when_is_covered_and_directive_has_shares_text():
    ts = _all_whens()
    assert {t["when"] for t in ts} == set(sbt._WHENS)
    for t in ts:
        assert "2 shares" in sbt.directive(t, SHARES)
        assert "$" not in sbt.clause(t)
        assert sbt.clause(t) and sbt.trigger(t) and sbt.action(t)


def test_one_share_uses_the_singular():
    t = run(at(*MON, 10, 0), BELOW, FRI_SESS)
    assert "all 1 share now" in sbt.directive(t, "1")


@pytest.mark.parametrize("when,frag", [
    (sbt.TODAY_OPEN, "at today's open only if"),
    (sbt.NEXT_OPEN, "at the next open (Tue Dec 8) only if"),
    (sbt.SELL_NOW, "now while"),
])
def test_email_directive_keeps_the_recovery_band(when, frag):
    now = {sbt.TODAY_OPEN: at(*MON, 9, 0), sbt.NEXT_OPEN: at(*MON, 17, 0),
           sbt.SELL_NOW: at(*MON, 10, 0)}[when]
    t = run(now, BELOW, FRI_SESS)
    assert t["when"] == when
    txt = sbt.email_directive(t, "abc", SHARES, 100.0)
    y = 100.0 * (1 + STOP_RECOVERY_MARGIN_PCT / 100.0)
    assert frag in txt and f"${y:.2f}" in txt and "ABC" in txt
    assert f"(the stop $100.00 + {STOP_RECOVERY_MARGIN_PCT:g}%)" in txt
    assert "Home treats the breach as resolved" in txt


def test_email_directive_falls_back_to_directive():
    watch = run(at(*MON, 10, 0), ABOVE, FRI_SESS)
    assert sbt.email_directive(watch, "ABC", SHARES, 100.0) == sbt.directive(watch, SHARES)
    t = run(at(*MON, 9, 0), BELOW, FRI_SESS)
    for stop, tk, sh in ((None, "ABC", SHARES), (0, "ABC", SHARES),
                         (100.0, "", SHARES), (100.0, "ABC", "0"), (100.0, "ABC", "")):
        assert sbt.email_directive(t, tk, sh, stop) == sbt.directive(t, sh)


@pytest.mark.parametrize("bad", [None, {}, {"when": "nonsense"}, "x", 5, [], {"when": None}])
def test_garbage_dict_gets_the_legacy_text_and_nothing_raises(bad):
    legacy = "Sell all 2 shares at the next open — mechanical stop rule."
    assert sbt.directive(bad, SHARES) == legacy
    assert sbt.clause(bad) == "sell at the next open"
    assert sbt.action(bad) == "SELL — Stop Breached"
    assert sbt.trigger(bad).startswith("Already breached")
    assert sbt.email_directive(bad, "ABC", SHARES, 100.0) == legacy
    assert sbt.analysis_headline(bad, True) == "⛔ Stop breached — exit signal"


def test_analysis_headline():
    watch = run(at(*MON, 10, 0), ABOVE, FRI_SESS)
    sell = run(at(*MON, 10, 0), BELOW, FRI_SESS)
    assert sbt.analysis_headline(watch, False) == (
        "⛔ Below the stop intraday — exit signal only on a close below")
    assert sbt.analysis_headline(watch, True) == sbt.analysis_headline(watch, False)
    assert sbt.analysis_headline(sell, True) == "⛔ Stop breached — exit signal"
    assert sbt.analysis_headline(sell, False) == "⛔ Stop breached — exit signal, not an add"


def test_shares_text_garbage_never_raises():
    t = run(at(*MON, 10, 0), BELOW, FRI_SESS)
    for sh in (None, float("nan"), object(), ""):
        assert isinstance(sbt.directive(t, sh), str)


# ── decide_for_row ───────────────────────────────────────────────────────────
def test_row_series_with_nan_and_missing_columns():
    row = pd.Series({"Stop": 100.0, "Stop Type": "ATR Stop", "Auto Stop": np.nan,
                     "Stop Since": np.nan, "Stop Last Close": 99.0,
                     "Stop Last Session": pd.Timestamp("2026-12-04"),
                     "Manual Stop Set At": None})
    assert sbt.decide_for_row(row, at(*MON, 10, 0))["when"] == sbt.SELL_NOW
    sparse = pd.Series({"Stop": 100.0})
    t = sbt.decide_for_row(sparse, at(*MON, 10, 0))
    assert t["cause"] == sbt.UNKNOWN and t["when"] == sbt.CHECK_CLOSE


def test_row_dict_accepts_iso_strings_and_stop_override():
    row = {"Stop": 50.0, "Stop Last Close": 105.0, "Stop Last Session": "2026-12-04",
           "Stop Since": "2026-12-01"}
    assert sbt.decide_for_row(row, at(*MON, 10, 0))["when"] == sbt.WATCH_CLOSE
    assert sbt.decide_for_row(row, at(*MON, 10, 0), stop=110.0)["when"] == sbt.SELL_NOW


def test_row_garbage_never_raises():
    for bad in (None, 5, "x", object()):
        assert sbt.decide_for_row(bad, at(*MON, 10, 0))["when"] in sbt._WHENS


def test_row_datetime_and_tz_aware_dates():
    row = {"Stop": 100.0, "Stop Last Close": 99.0,
           "Stop Last Session": datetime(2026, 12, 4, 0, 0),
           "Stop Since": pd.Timestamp("2026-12-01T15:00:00+00:00")}
    assert sbt.decide_for_row(row, at(*MON, 10, 0))["when"] == sbt.SELL_NOW


def test_row_reads_stop_basis_and_stop_carried():
    row = {"Stop": 100.0, "Stop Last Close": 105.0, "Stop Last Session": "2026-12-04",
           "Stop Basis": "prior_session", "Stop Carried": np.nan}
    assert sbt.decide_for_row(row, at(*MON, 10, 0))["when"] == sbt.CHECK_CLOSE
    row["Stop Carried"] = 98.5
    assert sbt.decide_for_row(row, at(*MON, 10, 0))["when"] == sbt.WATCH_CLOSE


# ── CHECK_CLOSE read on a closed market (BreachTimingMemoAfterClose) ─────────
def _check_close_after(phase):
    t = run(at(*MON, 10, 0), None, FRI_SESS)
    assert t["when"] == sbt.CHECK_CLOSE
    return {**t, "phase": phase, "next_session": date(2026, 12, 8)}


@pytest.mark.parametrize("phase", [session_phase.AFTER_CLOSE, session_phase.CLOSED_DAY])
def test_check_close_on_a_closed_market_names_the_next_open_and_never_says_now(phase):
    t = _check_close_after(phase)
    d, c = sbt.directive(t, SHARES), sbt.clause(t)
    assert d == ("Sell all 2 shares at the next open (Tue Dec 8) if Friday's close or today's "
                 "close was at or below the stop then in force; the app couldn't confirm "
                 "Friday's close and this page hasn't read today's — open 🏠 Home to re-check.")
    assert c == ("sell at the next open (Tue Dec 8) if Friday's close or today's close was at "
                 "or below the stop then in force (the app couldn't confirm it)")
    for txt in (d, c):
        assert " now" not in txt and not txt.lower().startswith("now") and "$" not in txt


def test_check_close_in_session_and_pre_open_text_is_unchanged():
    t = run(at(*MON, 10, 0), None, FRI_SESS)
    assert sbt.directive(t, SHARES) == (
        "Sell all 2 shares now if Friday's close was at or below the stop then in force; the "
        "app couldn't confirm it. If it closed above, sell at tomorrow's open (Tue Dec 8) only "
        "if today closes below.")
    pre = {**t, "phase": session_phase.PRE_OPEN}
    assert sbt.directive(pre, SHARES) == sbt.directive(t, SHARES)
    assert sbt.clause(pre) == sbt.clause(t)
    assert sbt.clause(t).startswith("sell now if Friday's close was at or below")


def test_closed_market_check_close_without_a_next_session_still_reads():
    t = {**_check_close_after(session_phase.AFTER_CLOSE), "next_session": None}
    assert sbt.directive(t, SHARES).startswith("Sell all 2 shares at the next open if ")

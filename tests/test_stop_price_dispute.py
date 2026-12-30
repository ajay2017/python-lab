"""XcheckStraddleStop (S2b): a held stop whose two price sources disagree around it during the
session.  The pure decision (`stop_price_dispute`), its Act Today card build (`daily_briefing`),
the view invariant "a disputed breach is never demoted" (`act_today_view`), the fold rider
(`conditional_exit`) and the two `stop_breach_timing` helpers it uses.

Clocks are pinned (a suite run at another time of day must read the same).  Mon 2026-12-07 is a
trading day; its previous trading day is Fri 12-04 and the next session Tue 12-08.  STOP is
100.0; every margin is read from constants, never hardcoded here.
"""
import json
from datetime import date, datetime

import pandas as pd
import pytest

from stock_analyzer import conditional_exit
from stock_analyzer import daily_briefing as db_brief
from stock_analyzer import decision_bucket
from stock_analyzer import stop_breach_timing as sbtm
from stock_analyzer import stop_price_dispute as spd
from stock_analyzer.act_today_precedence import gap_to_stop_pct
from stock_analyzer.act_today_view import act_today_view
from stock_analyzer.constants import STOP_RECOVERY_MARGIN_PCT as MARGIN
from stock_analyzer.data import previous_trading_day
from stock_analyzer.market_time import ET
from tests.conftest import find_item, make_port_df

pytestmark = pytest.mark.fast


def _at(y, m, d, hh, mm=0):
    return ET.localize(datetime(y, m, d, hh, mm))


MON_PRE = _at(2026, 12, 7, 8)
MON_10 = _at(2026, 12, 7, 10)
MON_17 = _at(2026, 12, 7, 17)
TODAY = date(2026, 12, 7)
STOP = 100.0
T = "ZZZ"

_LABELS = {"finnhub": "Finnhub", "yahoo_finance": "Yahoo Finance"}


def _lab(k):
    return _LABELS.get(k, str(k))


def _row(gap, last_close, session=None, now=MON_10, ticker=T, **extra):
    """A one-row port_df.  `session` defaults to the previous trading day of `now`."""
    if session is None:
        session = previous_trading_day(now.date()).isoformat()
    price = STOP * (1 + gap / 100.0)
    df = make_port_df([{"ticker": ticker, "gap_to_stop": gap, "shares": 40, "stop": STOP,
                        "price": price}])
    df["Stop Last Close"] = last_close
    df["Stop Last Session"] = session
    for k, v in extra.items():
        df[k] = v
    return df


def _xc(rowd=None, measured=MON_10, ticker=T):
    base = {"ok": False, "primary_source": "finnhub", "validator": "yahoo_finance"}
    base.update(rowd or {})
    return {"rows": {ticker: base}, "measured_at": measured}


def _live(primary, other, **extra):
    d = {"live_ok": False, "live_gap_pct": 3.0, "primary_price": primary, "other_price": other}
    d.update(extra)
    return d


def _prior(primary_pc, **extra):
    d = {"prev_ok": False, "prev_gap_pct": 5.0, "primary_pc": primary_pc, "other_pc": 95.0}
    d.update(extra)
    return d


def _stops(df, xc, now=MON_10, **kw):
    return spd.disputed_stops(xc, df, now_et=now, label=_lab, **kw)


def _first_cent_above_margin():
    c = 100.0
    while True:
        c = round(c + 0.01, 2)
        g = gap_to_stop_pct(c, STOP)
        if g is not None and g > MARGIN:
            return c


# ═════════════════ A. zones and straddles ═════════════════════════════════════════════
def test_zone_boundaries():
    z = spd._zone
    assert z(100.0, STOP, MARGIN) == 0
    assert z(100.04, STOP, MARGIN) == 0            # rounds to 0.0
    assert z(100.06, STOP, MARGIN) == 1
    assert z(STOP * (1 + MARGIN / 100.0), STOP, MARGIN) == 1
    assert z(100.55, STOP, MARGIN) == 1            # the rule's own rounding
    c = _first_cent_above_margin()
    assert z(c, STOP, MARGIN) == 2
    assert z(round(c - 0.01, 2), STOP, MARGIN) == 1
    assert z(95.0, STOP, MARGIN) == 0


@pytest.mark.parametrize("a,b", [(99, 102), (100.2, 103), (100.0, 100.3)])
def test_straddles_true(a, b):
    assert spd.straddles(STOP, a, b) is True
    assert spd.straddles(STOP, b, a) is True


@pytest.mark.parametrize("a,b", [(95, 99), (101, 104), (101, 101), (99, 99)])
def test_straddles_false_when_same_zone(a, b):
    assert spd.straddles(STOP, a, b) is False


@pytest.mark.parametrize("bad", [None, 0, -5, float("nan"), True, "x"])
def test_straddles_false_on_unreadable_inputs(bad):
    assert spd.straddles(STOP, bad, 102) is False
    assert spd.straddles(STOP, 99, bad) is False
    assert spd.straddles(bad, 99, 102) is False


def test_straddles_margin_override():
    assert spd.straddles(STOP, 100.3, 101.0, margin_pct=MARGIN) is True
    assert spd.straddles(STOP, 100.3, 101.0, margin_pct=5.0) is False


# ═════════════════ B. records ═════════════════════════════════════════════════════════
def test_wrong_high_primary_with_a_close_breach_is_a_sell_record():
    df = _row(3.0, 95.0)
    r = _stops(df, _xc(_live(103.0, 97.0)))[T]
    assert r["kind"] == spd.LIVE and r["card"] == spd.CARD_SELL
    assert r["close_session"] == "2026-12-04"
    assert (r["primary_value"], r["validator_value"], r["stop"]) == (103.0, 97.0, 100.0)
    assert r["primary_label"] == "Finnhub" and r["validator_label"] == "Yahoo Finance"
    assert r["today"] == "2026-12-07" and r["next_session"] == "2026-12-08"
    assert r["measured_at"] == MON_10.isoformat()


def test_wrong_low_primary_with_a_close_breach_is_a_sell_record():
    r = _stops(_row(-3.0, 95.0), _xc(_live(97.0, 103.0)))[T]
    assert r["kind"] == spd.LIVE and r["card"] == spd.CARD_SELL


def test_close_breach_with_both_prices_active_is_no_record():
    # zones {0, 1}: today's card builds anyway
    assert _stops(_row(-1.0, 95.0), _xc(_live(99.0, 100.2))) == {}


@pytest.mark.parametrize("p,v", [(101.0, 98.0), (98.0, 101.0)])
def test_intraday_breach_with_a_straddle_is_a_live_watch(p, v):
    r = _stops(_row(1.0, 105.0), _xc(_live(p, v)))[T]
    assert r["kind"] == spd.LIVE and r["card"] == spd.CARD_WATCH
    assert r["close_session"] == "2026-12-04"


def test_intraday_with_both_prices_saying_no_breach_is_no_record():
    assert _stops(_row(0.3, 105.0), _xc(_live(100.3, 104.0))) == {}


def test_equal_zones_is_no_record():
    assert _stops(_row(3.0, 95.0), _xc(_live(103.0, 104.0))) == {}


def test_prior_close_straddle_with_a_close_history_is_a_prior_watch():
    r = _stops(_row(3.0, 95.0), _xc(_prior(101.0)))[T]
    assert r["kind"] == spd.PRIOR_CLOSE and r["card"] == spd.CARD_WATCH
    assert (r["primary_value"], r["validator_value"]) == (101.0, 95.0)
    assert r["close_session"] == "2026-12-04"


def test_prior_close_straddle_with_an_intraday_history_is_a_prior_watch():
    r = _stops(_row(3.0, 105.0), _xc(_prior(99.0)))[T]
    assert r["kind"] == spd.PRIOR_CLOSE and r["card"] == spd.CARD_WATCH
    assert (r["primary_value"], r["validator_value"]) == (99.0, 105.0)


def test_prior_close_on_one_side_falls_through_to_the_live_leg():
    xc = _xc({**_prior(96.0), **_live(103.0, 97.0)})
    r = _stops(_row(3.0, 95.0), xc)[T]
    assert r["kind"] == spd.LIVE and r["card"] == spd.CARD_SELL


def test_prior_straddle_and_live_straddle_prior_wins():
    xc = _xc({**_prior(101.0), **_live(103.0, 97.0)})
    r = _stops(_row(3.0, 95.0), xc)[T]
    assert r["kind"] == spd.PRIOR_CLOSE


def test_prior_leg_skipped_for_a_non_yahoo_validator():
    assert _stops(_row(3.0, 95.0), _xc(_prior(101.0, validator="fmp"))) == {}


def test_prior_leg_skipped_without_the_primary_prior_close():
    assert _stops(_row(3.0, 95.0), _xc(_prior(None))) == {}


def test_prior_leg_skipped_when_the_history_is_not_the_previous_session():
    assert _stops(_row(3.0, 95.0, session="2026-12-03"), _xc(_prior(101.0))) == {}


def test_prior_leg_skipped_when_the_history_cause_is_unknown():
    df = _row(3.0, 105.0, **{"Stop Basis": "prior_session", "Stop Carried": None})
    assert sbtm.row_breach_cause(df.iloc[0], MON_10)["cause"] == sbtm.UNKNOWN
    assert _stops(df, _xc(_prior(99.0))) == {}


def test_a_stale_validator_bar_row_has_no_live_leg_so_no_record():
    xc = _xc({"validator_bar_stale": True, "prev_ok": True, "primary_pc": 101.0,
              "other_pc": 101.0, "primary_price": 103.0, "other_price": 97.0})
    assert _stops(_row(3.0, 95.0), xc) == {}


def test_a_live_leg_with_a_cause_unknown_is_no_record():
    df = _row(3.0, None)            # last close unreadable: UNKNOWN
    assert _stops(df, _xc(_live(103.0, 97.0))) == {}


def test_offline_contract():
    df = _row(3.0, 95.0)
    assert _stops(df, None) is None
    assert _stops(df, "x") is None
    assert _stops(df, {"rows": None, "measured_at": MON_10}) is None
    assert _stops(df, {"rows": [], "measured_at": MON_10}) is None
    assert _stops(df, {"rows": {}, "measured_at": MON_10}) == {}
    # a name with no row is absent
    assert T not in _stops(df, _xc(_live(103.0, 97.0), ticker="OTHER"))


def test_empty_or_unreadable_frame_is_an_empty_dict():
    xc = _xc(_live(103.0, 97.0))
    assert _stops(None, xc) == {}
    assert _stops(pd.DataFrame(), xc) == {}
    assert _stops(pd.DataFrame({"Ticker": [T]}), xc) == {}


def test_a_raising_label_callable_falls_back():
    def boom(_):
        raise RuntimeError("x")
    r = spd.disputed_stops(_xc(_live(103.0, 97.0)), _row(3.0, 95.0), now_et=MON_10,
                           label=boom)[T]
    assert r["primary_label"] == "the primary source"
    assert r["validator_label"] == "the second source"


def test_missing_label_callable_uses_the_keys_and_the_fallbacks():
    r = spd.disputed_stops(_xc(_live(103.0, 97.0)), _row(3.0, 95.0), now_et=MON_10)[T]
    assert (r["primary_label"], r["validator_label"]) == ("finnhub", "yahoo_finance")
    xc = _xc(_live(103.0, 97.0))
    xc["rows"][T].pop("primary_source")
    xc["rows"][T].pop("validator")
    r2 = spd.disputed_stops(xc, _row(3.0, 95.0), now_et=MON_10)[T]
    assert (r2["primary_label"], r2["validator_label"]) == (
        "the primary source", "the second source")


def test_records_are_json_safe():
    for df, xc in ((_row(3.0, 95.0), _xc(_live(103.0, 97.0))),
                   (_row(3.0, 95.0), _xc(_prior(101.0))),
                   (_row(1.0, 105.0), _xc(_live(101.0, 98.0)))):
        rec = _stops(df, xc)[T]
        assert json.loads(json.dumps(rec)) == rec


def test_memo_term():
    assert spd.memo_term(None) is None
    assert spd.memo_term("x") is None
    assert spd.memo_term({}) == ()
    a = _stops(_row(3.0, 95.0), _xc(_live(103.0, 97.0)))
    b = _stops(_row(3.0, 95.0), _xc(_live(104.0, 96.0)))
    assert spd.memo_term(a) == spd.memo_term(b)       # prices are not in the term
    c = _stops(_row(3.0, 95.0), _xc(_prior(101.0)))
    assert spd.memo_term(a) != spd.memo_term(c)       # a kind change rebuilds
    assert spd.memo_term({"MSFT": "bad"}) == ()


# ═════════════════ C. the time matrix ═════════════════════════════════════════════════
def _live_xc(measured):
    return _xc(_live(103.0, 97.0), measured=measured)


def test_pre_open_is_no_dispute():
    now = _at(2026, 12, 7, 8)
    assert _stops(_row(3.0, 95.0, now=now), _live_xc(now), now=now) == {}


def test_after_close_is_no_dispute_for_either_leg():
    now = MON_17
    assert _stops(_row(3.0, 95.0, now=now), _live_xc(now), now=now) == {}
    xc = _xc(_prior(101.0), measured=now)
    assert _stops(_row(3.0, 95.0, now=now), xc, now=now) == {}


def test_half_day_after_the_early_close_is_no_dispute():
    now = _at(2026, 12, 24, 13, 30)
    assert _stops(_row(3.0, 95.0, now=now), _live_xc(now), now=now) == {}


def test_weekend_and_holiday_are_no_dispute():
    for now in (_at(2026, 12, 5, 12), _at(2026, 12, 25, 12)):
        assert _stops(_row(3.0, 95.0, now=now), _live_xc(now), now=now) == {}
        assert _stops(_row(3.0, 95.0, now=now), _xc(_prior(101.0), measured=now), now=now) == {}


def test_dst_monday_pre_open_is_none_and_in_session_is_a_record():
    pre = _at(2027, 3, 15, 9, 29)
    assert _stops(_row(3.0, 95.0, now=pre), _live_xc(pre), now=pre) == {}
    now = _at(2027, 3, 15, 10)
    r = _stops(_row(3.0, 95.0, now=now), _live_xc(now), now=now)[T]
    assert r["next_session"] == "2027-03-16"
    assert r["close_session"] == "2027-03-12"


def test_a_measurement_stamped_in_another_phase_is_no_dispute():
    now = _at(2026, 12, 7, 9, 31)
    m = _at(2026, 12, 7, 9, 28)
    assert _stops(_row(3.0, 95.0, now=now), _live_xc(m), now=now) == {}
    now2, m2 = _at(2026, 12, 7, 16, 1), _at(2026, 12, 7, 15, 58)
    assert _stops(_row(3.0, 95.0, now=now2), _live_xc(m2), now=now2) == {}


def test_a_measurement_in_the_same_open_session_is_a_record():
    now, m = _at(2026, 12, 7, 15, 59), _at(2026, 12, 7, 15, 58)
    assert T in _stops(_row(3.0, 95.0, now=now), _live_xc(m), now=now)


def test_a_naive_or_missing_measurement_stamp_is_no_dispute():
    df = _row(3.0, 95.0)
    assert _stops(df, _live_xc(datetime(2026, 12, 7, 10))) == {}
    assert _stops(df, _live_xc(None)) == {}
    assert _stops(df, {"rows": _live_xc(MON_10)["rows"]}) == {}


def test_a_naive_clock_is_no_dispute():
    df = _row(3.0, 95.0)
    assert _stops(df, _live_xc(MON_10), now=datetime(2026, 12, 7, 10)) == {}


# ═════════════════ D. the next open in the words ══════════════════════════════════════
def _watch_texts(now):
    df = _row(1.0, 105.0, now=now)
    rec = _stops(df, _xc(_live(101.0, 98.0), measured=now), now=now)[T]
    parts = spd.card_parts(df.iloc[0], rec, "40", now)
    return rec, parts


@pytest.mark.parametrize("now,open_words", [
    (_at(2026, 12, 4, 10), "the Mon Dec 7 open"),
    (_at(2026, 12, 31, 10), "the Mon Jan 4 open"),
    (_at(2026, 12, 24, 12), "the Mon Dec 28 open"),
])
def test_the_next_open_is_named_with_its_date(now, open_words):
    rec, parts = _watch_texts(now)
    assert parts is not None
    assert open_words in parts["directive"]
    assert open_words in spd.rider_text(rec)
    for txt in (parts["directive"], parts["why"], parts["trigger"], spd.rider_text(rec),
                spd.banner_line(rec) or ""):
        assert "the next open" not in txt


# ═════════════════ G. texts and the two timing helpers ════════════════════════════════
def _msft(kind="live_sell"):
    now = MON_10
    df = _row(3.0, 95.0, ticker="MSFT")
    if kind == "live_sell":
        xc = _xc(_live(101.20, 97.80), ticker="MSFT")
    elif kind == "live_watch":
        df = _row(1.0, 105.0, ticker="MSFT")
        xc = _xc(_live(101.20, 97.80), ticker="MSFT")
    else:
        xc = _xc(_prior(101.20, other_pc=97.80), ticker="MSFT")
    df["Stop"] = 99.50
    rec = _stops(df, xc, now=now)["MSFT"]
    return df, rec


def test_sell_texts_are_exact():
    df, rec = _msft("live_sell")
    # stop 99.50 at 101.20 vs 97.80: zone 2 and zone 0; close 95 breaches 99.50
    assert rec["card"] == spd.CARD_SELL
    p = spd.card_parts(df.iloc[0], rec, "40", MON_10)
    assert p["action"] == "SELL — Stop Breached"
    assert p["directive"] == sbtm.directive(sbtm.decide_for_row(df.iloc[0], MON_10), "40")
    assert p["trigger"] == "Already breached — this is the exit signal, not a watch."
    assert p["why"] == (
        "The two price sources disagree on MSFT's price around its stop (Finnhub 101.20 vs "
        "Yahoo Finance 97.80; stop 99.50): this sale stands on Friday's close, which was at or "
        "below the stop.")
    assert p["breach_timing"]["when"] == sbtm.SELL_NOW
    assert spd.rider_text(rec) == ""
    assert spd.banner_line(rec) == (
        "MSFT's stop sale stands on Friday's close while the two sources disagree on its "
        "price (🔴 Act Today).")


_WATCH_TRIGGER = ("Not the exit signal yet: today's close decides it, unless the two sources "
                  "disagree on it across the stop.")


def test_live_watch_texts_are_exact():
    df, rec = _msft("live_watch")
    assert rec["kind"] == spd.LIVE and rec["card"] == spd.CARD_WATCH
    p = spd.card_parts(df.iloc[0], rec, "40", MON_10)
    pair = "Finnhub 101.20 vs Yahoo Finance 97.80"
    assert p["action"] == "WATCH THE CLOSE — Price Sources Disagree"
    assert p["directive"] == (
        f"No stop decision on today's price (sources disagree: {pair}, stop 99.50); if MSFT "
        "closes below 99.50 today, sell all 40 shares at the Tue Dec 8 open, unless the two "
        "sources disagree on today's close, one at or below 99.50 and one above.")
    assert p["why"] == (
        "The stop rule sells on a completed close at or below the stop; the two sources put "
        "today's price on either side of it, so the stop waits for today's close, and adds to "
        "MSFT stay paused while the sources disagree.")
    assert p["trigger"] == _WATCH_TRIGGER
    assert p["breach_timing"]["when"] == sbtm.WATCH_CLOSE
    assert spd.rider_text(rec) == (
        f"Stop: no stop decision on today's price (sources disagree: {pair}, stop 99.50); for "
        "any shares you keep, sell at the Tue Dec 8 open only if MSFT closes below 99.50 today "
        "and the two sources do not split on that close, one at or below 99.50 and one above.")
    assert spd.banner_line(rec) == (
        "No stop decision on MSFT's price today while the two sources disagree: if it closes "
        "below 99.50 today, the stop sells at the Tue Dec 8 open, unless the two sources "
        "disagree on that close across the stop (🔴 Act Today).")


def test_prior_close_watch_texts_are_exact():
    df, rec = _msft("prior")
    assert rec["kind"] == spd.PRIOR_CLOSE
    p = spd.card_parts(df.iloc[0], rec, "40", MON_10)
    pair = "Finnhub 101.20 vs Yahoo Finance 95.00"
    assert p["action"] == "WATCH THE CLOSE — Price Sources Disagree"
    assert p["directive"] == (
        f"No stop decision on Friday's close (sources disagree: {pair}, stop 99.50); if MSFT "
        "closes below 99.50 today, sell all 40 shares at the Tue Dec 8 open, unless the two "
        "sources disagree on today's close too, one at or below 99.50 and one above.")
    assert p["why"] == (
        "The stop rule sells on a completed close at or below the stop; one source has "
        "Friday's close at or below it and the other above it, so the stop waits for today's "
        "close, and adds to MSFT stay paused while the sources disagree.")
    assert p["trigger"] == _WATCH_TRIGGER
    assert p["breach_timing"]["when"] == sbtm.WATCH_CLOSE
    assert spd.rider_text(rec) == (
        f"Stop: no stop decision on Friday's close (sources disagree: {pair}, stop 99.50); "
        "for any shares you keep, sell at the Tue Dec 8 open only if MSFT closes below 99.50 "
        "today and the two sources do not split on that close, one at or below 99.50 and one "
        "above.")
    assert spd.banner_line(rec) == (
        "No stop decision on MSFT for Friday's close while the two sources disagree on it: "
        "the stop waits for today's close (🔴 Act Today).")
    assert "only if" in spd.rider_text(rec)


def test_day_two_a_fresh_prior_close_dispute_on_the_deferred_close_is_a_watch_again():
    # Day 1 (Mon 12-07) deferred to today's close; on Tue 12-08 the sources again put THAT
    # close (Mon's) on either side of the stop: a watch card again, never a sale.
    day2 = _at(2026, 12, 8, 10)
    df = _row(3.0, 95.0, now=day2)        # the history's Monday close is a CLOSE breach
    assert df["Stop Last Session"].iloc[0] == "2026-12-07"
    rec = _stops(df, _xc(_prior(101.0), measured=day2), now=day2)
    assert rec[T]["kind"] == spd.PRIOR_CLOSE and rec[T]["card"] == spd.CARD_WATCH
    assert rec[T]["close_session"] == "2026-12-07"
    p = spd.card_parts(df.iloc[0], rec[T], "40", day2)
    assert p["breach_timing"]["when"] == sbtm.WATCH_CLOSE
    assert p["breach_timing"]["when"] != sbtm.SELL_NOW
    assert p["action"] == spd.WATCH_ACTION
    assert p["directive"] == (
        "No stop decision on Monday's close (sources disagree: Finnhub 101.00 vs Yahoo "
        "Finance 95.00, stop 100.00); if ZZZ closes below 100.00 today, sell all 40 shares at "
        "the Wed Dec 9 open, unless the two sources disagree on today's close too, one at or "
        "below 100.00 and one above.")
    assert p["trigger"] == _WATCH_TRIGGER
    cards = _stop_cards(_act(df, rec, now=day2))
    assert len(cards) == 1 and cards[0]["breach_timing"]["when"] == sbtm.WATCH_CLOSE


@pytest.mark.parametrize("kind", ["live_sell", "live_watch", "prior"])
def test_no_text_carries_markup_or_a_dollar_sign(kind):
    df, rec = _msft(kind)
    p = spd.card_parts(df.iloc[0], rec, "40", MON_10)
    texts = [p["action"], p["directive"], p["why"], p["trigger"], spd.rider_text(rec),
             spd.banner_line(rec) or ""]
    for t in texts:
        for bad in ("$", "**", "<", ">"):
            assert bad not in t, (bad, t)


def test_banner_lines():
    _, rec = _msft("live_sell")
    assert spd.banner_lines({"MSFT": rec}) == {"MSFT": spd.banner_line(rec)}
    assert spd.banner_lines(None) == {}
    assert spd.banner_lines("x") == {}
    assert spd.banner_lines({"MSFT": {"kind": "x"}}) == {}


def test_an_invalid_record_has_no_text():
    for bad in (None, {}, {"kind": "live"}, "x"):
        assert spd.rider_text(bad) == ""
        assert spd.banner_line(bad) is None
        assert spd.card_parts(_row(3.0, 95.0).iloc[0], bad, "40", MON_10) is None


def test_card_parts_falls_back_at_a_pre_open_clock_and_a_naive_clock():
    df, rec = _msft("live_sell")
    assert spd.card_parts(df.iloc[0], rec, "40", MON_PRE) is None
    assert spd.card_parts(df.iloc[0], rec, "40", datetime(2026, 12, 7, 10)) is None
    assert spd.card_parts(df.iloc[0], rec, "40", None) is None


def test_row_breach_cause_after_the_close_is_none():
    df = _row(3.0, 95.0)
    assert sbtm.row_breach_cause(df.iloc[0], MON_17) is None
    assert sbtm.row_breach_cause(df.iloc[0], datetime(2026, 12, 7, 10)) is None


def test_row_breach_cause_last_close_override_flips_the_cause():
    df = _row(3.0, 95.0)
    assert sbtm.row_breach_cause(df.iloc[0], MON_10)["cause"] == sbtm.CLOSE
    assert sbtm.row_breach_cause(df.iloc[0], MON_10, last_close=105.0)["cause"] == sbtm.INTRADAY


def test_row_breach_cause_matches_close_breached():
    for lc in (95.0, 105.0, None):
        df = _row(0.25, lc)
        cause = sbtm.row_breach_cause(df.iloc[0], MON_10)["cause"]
        assert (cause == sbtm.CLOSE) is sbtm.close_breached(df.iloc[0], MON_10)


def test_row_breach_cause_never_raises():
    class Boom:
        def get(self, k):
            raise RuntimeError("x")
    r = sbtm.row_breach_cause(Boom(), MON_10)
    assert r is None or isinstance(r, dict)


def test_close_label_wrapper():
    assert sbtm.close_label(date(2026, 12, 4), TODAY) == "Friday's close"
    assert sbtm.close_label(date(2026, 12, 3), TODAY) == "the close on Thu Dec 3"
    assert sbtm.close_label(None, TODAY) == "the last close"


def test_disputed_tickers():
    _, rec = _msft("live_sell")
    items = [{"ticker": "msft", spd.RECORD_KEY: rec},
             {"ticker": "aapl", "stop_watch": {spd.RECORD_KEY: rec}},
             {"ticker": "nvda", "stop_watch": {"text": "x"}},
             {"ticker": "tsla", spd.RECORD_KEY: "bad"}, "junk"]
    assert spd.disputed_tickers(items) == frozenset({"MSFT", "AAPL"})
    assert spd.disputed_tickers(None) == frozenset()


# ═════════════════ E. the Act Today build ═════════════════════════════════════════════
def _act(df, disputes, now=MON_10, **kw):
    return db_brief._act_today(df, [], [], [], [], TODAY, now_et=now, stop_disputes=disputes,
                               **kw)


def _stop_cards(items, ticker=T):
    return [i for i in items if i["kind"] == "stop_breach" and i["ticker"] == ticker]


def _sell_rec():
    return _stops(_row(3.0, 95.0), _xc(_live(103.0, 97.0)))


def test_a_close_breach_above_the_band_is_built_only_through_the_record():
    df = _row(3.0, 95.0)         # live gap +3.0: far above the S2a band
    cards = _stop_cards(_act(df, _sell_rec()))
    assert len(cards) == 1
    c = cards[0]
    assert c["breach_timing"]["when"] == sbtm.SELL_NOW
    assert c["action"] == "SELL — Stop Breached"
    assert c["directive"] == ("Sell all 40 shares now: the stop broke at Friday's close and "
                              "today's open has passed.")
    assert c["why"] == (
        "The two price sources disagree on ZZZ's price around its stop (Finnhub 103.00 vs Yahoo "
        "Finance 97.00; stop 100.00): this sale stands on Friday's close, which was at or "
        "below the stop.")
    assert spd.RECORD_KEY in c and c[spd.RECORD_KEY]["card"] == spd.CARD_SELL
    # the same row without the record builds no card: a close breach was left unbuilt
    assert _stop_cards(_act(df, None)) == []
    assert _stop_cards(_act(df, {})) == []


def test_a_sell_record_inside_the_s2a_band_builds_one_card_with_the_dispute_why():
    df = _row(0.25, 95.0)        # the row's own live gap sits in the S2a band
    rec = _stops(df, _xc(_live(103.0, 97.0)))
    assert T in rec and rec[T]["card"] == spd.CARD_SELL
    cards = _stop_cards(_act(df, rec))
    assert len(cards) == 1
    assert "The two price sources disagree" in cards[0]["why"]


def test_a_live_watch_record_builds_a_conditional_card_that_sells_nothing():
    df = _row(2.0, 105.0)
    rec = _stops(df, _xc(_live(102.0, 98.0)))
    assert rec[T]["card"] == spd.CARD_WATCH
    cards = _stop_cards(_act(df, rec))
    assert len(cards) == 1
    c = cards[0]
    assert c["action"] == spd.WATCH_ACTION
    assert conditional_exit.is_conditional(c) is True
    assert conditional_exit.sell_log_offer(c)["shares"] is None
    assert c["breach_timing"]["when"] == sbtm.WATCH_CLOSE
    assert c["directive"].startswith("No stop decision on today's price")
    assert c["why"].startswith("The stop rule sells on a completed close")
    assert c["trigger"] == _WATCH_TRIGGER


def test_a_prior_close_record_is_a_watch_never_a_sale():
    df = _row(3.0, 95.0)         # the history close is a CLOSE breach
    rec = _stops(df, _xc(_prior(101.0)))
    assert rec[T]["kind"] == spd.PRIOR_CLOSE
    cards = _stop_cards(_act(df, rec))
    assert len(cards) == 1
    c = cards[0]
    assert c["breach_timing"]["when"] == sbtm.WATCH_CLOSE        # not SELL_NOW
    assert c["breach_timing"]["when"] != sbtm.SELL_NOW
    assert conditional_exit.is_conditional(c) is True
    assert c["directive"].startswith("No stop decision on Friday's close")


@pytest.mark.parametrize("which", ["live_watch", "prior"])
def test_adds_are_paused_for_each_watch_card(which):
    if which == "live_watch":
        df = _row(2.0, 105.0)
        rec = _stops(df, _xc(_live(102.0, 98.0)))
    else:
        df = _row(3.0, 95.0)
        rec = _stops(df, _xc(_prior(101.0)))
    act = _act(df, rec)
    assert T in decision_bucket.all_flagged_tickers(act, [])
    assert T in decision_bucket.reduce_call_tickers(act, [])


def test_a_prior_close_watch_folds_onto_a_deterioration_exit_with_its_own_rider():
    df = _row(3.0, 95.0)
    rec = _stops(df, _xc(_prior(101.0)))
    watch = _stop_cards(_act(df, rec))[0]
    exit_card = {"priority": "critical", "icon": "🔻", "ticker": T,
                 "kind": "deterioration_exit", "action": "EXIT", "directive": "Sell all.",
                 "why": "w", "trigger": "Trigger.", "weight": 1.0, "pnl_pct": 0.0,
                 "shares": 40.0}
    out = conditional_exit.fold([watch, exit_card])
    assert len(out) == 1 and out[0]["kind"] == "deterioration_exit"
    sw = out[0]["stop_watch"]
    text = spd.rider_text(rec[T])
    assert sw["text"] == text and "only if" in text and "Tue Dec 8 open" in text
    assert spd.RECORD_KEY in sw
    assert out[0]["trigger"].count(text) == 1


def test_a_record_whose_rider_is_empty_does_not_fold():
    df = _row(3.0, 95.0)
    rec = _stops(df, _xc(_prior(101.0)))
    watch = _stop_cards(_act(df, rec))[0]
    watch = {**watch, spd.RECORD_KEY: {**watch[spd.RECORD_KEY], "card": spd.CARD_SELL}}
    exit_card = {"priority": "critical", "icon": "🔻", "ticker": T,
                 "kind": "deterioration_exit", "action": "EXIT", "directive": "Sell all.",
                 "why": "w", "trigger": "Trigger.", "weight": 1.0, "pnl_pct": 0.0,
                 "shares": 40.0}
    out = conditional_exit.fold([watch, exit_card])
    assert len(out) == 2           # the stop card owns: nothing folded


def test_the_dispute_key_matches_the_modules():
    assert conditional_exit._DISPUTE_KEY == spd.RECORD_KEY


def test_skip_breach_suppresses_the_dispute_card():
    df = _row(3.0, 95.0)
    assert _stop_cards(_act(df, _sell_rec(), skip_breach={T})) == []


def test_a_malformed_record_builds_as_if_none():
    df = _row(0.25, 95.0)
    base = db_brief._act_today(df, [], [], [], [], TODAY, now_et=MON_10)
    for bad in ("x", {T: "bad"}, {T: {}}, {T: {"kind": "live", "card": "sell"}}, [T]):
        got = _act(df, bad)
        assert got == base, bad


def test_the_review_list_adds_no_item_beside_a_dispute_card():
    df = _row(2.0, 105.0, ticker=T)
    df["P&L (%)"] = 30.0
    df["Weight (%)"] = 1.0       # small weight: no "large weak holding" item to confuse the control
    rec = _stops(df, _xc(_live(102.0, 98.0)))
    act = _act(df, rec)
    ctrl = db_brief._review_list(df, [], [], {}, TODAY, act_today=[], now_et=MON_10)
    assert any(str(i.get("ticker", "")).upper() == T for i in ctrl), "control must build one"
    got = db_brief._review_list(df, [], [], {}, TODAY, act_today=act, now_et=MON_10)
    assert not [i for i in got if str(i.get("ticker", "")).upper() == T]
    # the folded owner card carries the dispute: the same skip
    exit_card = {"priority": "critical", "icon": "🔻", "ticker": T,
                 "kind": "deterioration_exit", "action": "EXIT", "directive": "Sell all.",
                 "why": "w", "trigger": "Trigger.", "weight": 1.0, "pnl_pct": 0.0,
                 "shares": 40.0}
    folded = conditional_exit.fold([_stop_cards(act)[0], exit_card])
    got2 = db_brief._review_list(df, [], [], {}, TODAY, act_today=folded, now_et=MON_10)
    assert not [i for i in got2 if str(i.get("ticker", "")).upper() == T
                and i.get("kind") != "deterioration_exit"]


def test_the_default_and_empty_disputes_leave_the_act_list_unchanged():
    df = _row(-1.0, 95.0)
    base = db_brief._act_today(df, [], [], [], [], TODAY, now_et=MON_10)
    assert _act(df, None) == base
    assert _act(df, {}) == base


# ═════════════════ F. the view: a disputed breach is never demoted ════════════════════
def _view(item, gap, now=MON_10):
    pe = pd.DataFrame([{"Ticker": item["ticker"], "Gap to Stop (%)": gap, "Stop": STOP}])
    brief = {"act_today": [item], "review_list": []}
    return act_today_view(brief, False, pe, {}, MARGIN, now=now)


def _gaps():
    c = _first_cent_above_margin()
    return [-1.0, 0.0, MARGIN, gap_to_stop_pct(c, STOP), 5.0, None]


def test_a_disputed_sell_card_is_never_demoted():
    df = _row(3.0, 95.0)
    card = _stop_cards(_act(df, _sell_rec()))[0]
    for g in _gaps():
        v = _view(card, g)
        assert [i["ticker"] for i in v["active"]] == [T], g
        assert v["active"][0]["_breach_state"] == "disputed", g
        assert v["resolved"] == [], g


def _sell_card():
    return _stop_cards(_act(_row(3.0, 95.0), _sell_rec()))[0]


def test_the_disputed_state_holds_only_in_the_session_the_record_was_built_in():
    card = _sell_card()
    above = gap_to_stop_pct(_first_cent_above_margin(), STOP)
    # (c) in session, the same session: disputed, never demoted
    v = _view(card, above, now=MON_10)
    assert v["active"][0]["_breach_state"] == "disputed" and v["resolved"] == []
    # (d) no clock: disputed
    v = _view(card, above, now=None)
    assert v["active"][0]["_breach_state"] == "disputed" and v["resolved"] == []
    # (a) after the close, the same session: the normal (demotable) state
    v = _view(card, above, now=MON_17)
    assert v["active"] == [] and [i["ticker"] for i in v["resolved"]] == [T]
    assert v["resolved"][0]["_breach_state"] == "recovered"
    # (b) the next session: the normal state
    v = _view(card, above, now=_at(2026, 12, 8, 10))
    assert v["active"] == [] and v["resolved"][0]["_breach_state"] == "recovered"
    # a stale card inside the margin still counts as active after the close (the normal state)
    v = _view(card, MARGIN, now=MON_17)
    assert v["active"][0]["_breach_state"] == "active"


def test_the_same_card_without_the_record_is_resolved_above_the_margin():
    df = _row(3.0, 95.0)
    card = dict(_stop_cards(_act(df, _sell_rec()))[0])
    card.pop(spd.RECORD_KEY)
    v = _view(card, 5.0)
    assert v["active"] == [] and [i["ticker"] for i in v["resolved"]] == [T]


def test_the_retime_after_the_close_rewords_the_sell_card_and_leaves_the_watch_card():
    df = _row(3.0, 95.0)
    sell = _stop_cards(_act(df, _sell_rec()))[0]
    v = _view(sell, 0.0, now=MON_17)
    c = v["active"][0]
    assert c["directive"] == sbtm.directive(
        sbtm.decide_for_row(df.iloc[0], MON_17), "40")
    assert c["breach_timing"]["when"] == sbtm.NEXT_OPEN
    assert c["why"] == sell["why"]
    dfw = _row(2.0, 105.0)
    watch = _stop_cards(_act(dfw, _stops(dfw, _xc(_live(102.0, 98.0)))))[0]
    vw = _view(watch, 0.0, now=MON_17)
    cw = vw["active"][0]
    for k in ("action", "directive", "why", "trigger", "breach_timing"):
        assert cw[k] == watch[k], k

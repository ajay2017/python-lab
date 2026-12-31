"""DisputeGraceRepeats (DGR, S2b day 2; owner A' 2026-12-30, amended by the ESDP O2 answer).

The rule under test: the second CONSECUTIVE disputed close is decided on the close the stop rule
checks (the Yahoo "Stop Last Close"), but only when the app RECORDED the first one in the session
before.  Without a record it is a fresh watch, never a sale.  D-1: the day-2 sale is built and
cleared like an undisputed close breach (STOP_RECOVERY_MARGIN_PCT band) unless the live price is
itself disputed (S2b's never-demoted live rule).  D-2: the day-1 card's "unless" clause changes
only when the record is CONFIRMED written (this browser session's set, or today's DB row).

Clocks are pinned.  Wed 2026-12-09 is the usual "today" (D1 = Tue 12-08 whose close is judged,
D0 = Mon 12-07 whose close was disputed the session before).  STOP is 100.0; margins come from
constants, never hardcoded here.
"""
import json
from datetime import date, datetime

import pandas as pd
import pytest

from stock_analyzer import conditional_exit
from stock_analyzer import daily_briefing as db_brief
from stock_analyzer import stop_breach_timing as sbtm
from stock_analyzer import stop_dispute_repeat as sdr
from stock_analyzer import stop_price_dispute as spd
from stock_analyzer.act_today_precedence import gap_to_stop_pct
from stock_analyzer.act_today_view import act_today_view
from stock_analyzer.constants import STOP_RECOVERY_MARGIN_PCT as MARGIN
from stock_analyzer.data import previous_trading_day
from stock_analyzer.market_time import ET
from tests.test_stop_price_dispute import (
    STOP, T, _at, _first_cent_above_margin, _lab, _live, _prior, _row, _stop_cards, _xc)

pytestmark = pytest.mark.fast

WED_10 = _at(2026, 12, 9, 10)
WED_17 = _at(2026, 12, 9, 17)

PREV_WED = "the close on Mon Dec 7"
CLOSE_WED = "Tuesday's close"


# ═════════ fixtures ═══════════════════════════════════════════════════════════════════
class Store:
    """The table, as the app sees it through db.save_stop_dispute_closes and the shared reader."""

    def __init__(self, rows=()):
        self.rows = [dict(r) for r in rows]
        self.saves = 0
        self.reads = []

    def save(self, rows):
        self.saves += 1
        for r in rows:
            if not any(x["ticker"] == r["ticker"] and x["close_session"] == r["close_session"]
                       for x in self.rows):
                self.rows.append(dict(r))
        return {"attempted": len(rows), "saved": len(rows), "error": None}

    def read(self, tickers, close, seen):
        self.reads.append((tuple(tickers), close, seen))
        return frozenset(r["ticker"] for r in self.rows
                         if r["ticker"] in tickers and r["close_session"] == close
                         and r["seen_session"] == seen)


def _prior_row(ticker=T, close="2026-12-07", seen="2026-12-08"):
    return {"ticker": ticker, "close_session": close, "seen_session": seen}


def _day2(now, yahoo, pc, gap=-0.3, ticker=T, row_extra=None, live=None, stop=None):
    """(df, xcheck) for a name whose prior-close leg straddles: Yahoo history close `yahoo`,
    Finnhub prior close `pc`; the row's live gap is `gap`."""
    df = _row(gap, yahoo, now=now, ticker=ticker, **(row_extra or {}))
    if stop is not None:
        df["Stop"] = stop
    xc = _xc({**_prior(pc), **(live or {})}, measured=now, ticker=ticker)
    return df, xc


def _run(df, xc, now, store, done=frozenset(), read_ok=True, today_read_ok=True):
    """The app's wiring, with the store standing in for the DB."""
    raw = spd.disputed_stops(xc, df, now_et=now, label=_lab)
    rows = sdr.write_rows(raw, now_et=now)
    new = sdr.pending_rows(rows, done)
    if new and sdr.save_ok(store.save(new), len(new)):
        done = done | sdr.keys_of(new)
    args = sdr.lookup_args(raw, now_et=now)
    prior = store.read(*args) if (args is not None and read_ok) else None
    targs = sdr.today_args(raw, now_et=now)
    tprior = store.read(*targs) if (targs is not None and today_read_ok) else None
    rec = sdr.recorded_tickers(rows, done, tprior)
    out = sdr.annotate(raw, prior, xc, df, now_et=now, recorded=rec, label=_lab)
    return out, rows, done


def _act(df, disputes, now=WED_10, **kw):
    return db_brief._act_today(df, [], [], [], [], now.date(), now_et=now,
                               stop_disputes=disputes, **kw)


def _view(item, gap, now=WED_10):
    pe = pd.DataFrame([{"Ticker": item["ticker"], "Gap to Stop (%)": gap, "Stop": STOP}])
    brief = {"act_today": [item], "review_list": []}
    return act_today_view(brief, False, pe, {}, MARGIN, now=now)


def _found(now=WED_10, yahoo=99.20, pc=100.40, gap=-0.3, **kw):
    df, xc = _day2(now, yahoo, pc, gap=gap, **kw)
    prev = previous_trading_day(previous_trading_day(now.date())).isoformat()
    seen = previous_trading_day(now.date()).isoformat()
    store = Store([_prior_row(close=prev, seen=seen)])
    out, rows, done = _run(df, xc, now, store)
    return df, xc, out, store


# ═════════ A. the rule (failing-first) ════════════════════════════════════════════════
SELL2_WHY = (
    "The two price sources disagree on Tuesday's close for ZZZ (Finnhub 100.40 vs Yahoo "
    "Finance 99.20; stop 100.00), as they did on the close on Mon Dec 7: this sale stands on "
    "Tuesday's close, the close the stop rule checks, which was at or below the stop.")


def test_a_found_record_sells_on_the_close_the_stop_rule_checks():
    df, xc, out, _ = _found()
    assert out[T]["repeat"]["prior"] == sdr.FOUND
    cards = _stop_cards(_act(df, out))
    assert len(cards) == 1
    c = cards[0]
    assert c["breach_timing"]["when"] == sbtm.SELL_NOW
    assert c["action"] == "SELL — Stop Breached"
    assert c["directive"] == sbtm.directive(sbtm.decide_for_row(df.iloc[0], WED_10), "40")
    assert c["why"] == SELL2_WHY
    assert c["trigger"] == "Already breached — this is the exit signal, not a watch."
    assert spd.RECORD_KEY in c


@pytest.mark.parametrize("prior", [frozenset(), None])
def test_without_a_record_it_is_a_watch_never_a_sale(prior):
    df, xc = _day2(WED_10, 99.20, 100.40)
    raw = spd.disputed_stops(xc, df, now_et=WED_10, label=_lab)
    out = sdr.annotate(raw, prior, xc, df, now_et=WED_10, recorded=frozenset(), label=_lab)
    cards = _stop_cards(_act(df, out))
    assert len(cards) == 1
    assert cards[0]["breach_timing"]["when"] == sbtm.WATCH_CLOSE
    assert cards[0]["breach_timing"]["when"] != sbtm.SELL_NOW
    assert cards[0]["action"] == spd.WATCH_ACTION


# ═════════ B. day-2 outcomes ══════════════════════════════════════════════════════════
def test_found_with_the_live_price_inside_the_band_sells():
    df, xc, out, _ = _found(gap=0.25)
    cards = _stop_cards(_act(df, out))
    assert len(cards) == 1 and cards[0]["breach_timing"]["when"] == sbtm.SELL_NOW
    assert out[T]["repeat"]["in_band"] is True


def test_found_with_the_live_price_above_the_band_has_no_card_and_a_decided_banner():
    g = gap_to_stop_pct(_first_cent_above_margin(), STOP)
    df, xc, out, _ = _found(gap=g)
    assert out[T]["repeat"]["in_band"] is False
    assert _stop_cards(_act(df, out)) == []
    # A1: the banner never shows a sale while Act Today has no card
    line = spd.banner_line(out[T])
    assert line == ("No stop sale on ZZZ today: the breach on Tuesday's close is resolved "
                    f"because the price is back more than {MARGIN:g}% above its stop 100.00.")
    assert "sells" not in line and "🔴" not in line


def test_found_in_the_band_banner_states_the_sale():
    df, xc, out, _ = _found(gap=-0.3)
    assert out[T]["repeat"]["in_band"] is True
    assert spd.banner_line(out[T]) == (
        "ZZZ's stop broke at Tuesday's close on the close the stop rule checks (Yahoo Finance "
        "99.20, stop 100.00), which decides because the two sources disagreed on the close on "
        "Mon Dec 7 too: 🔴 Act Today sells it.")


def test_the_banner_and_the_card_never_disagree_across_the_band_edge():
    first_above = gap_to_stop_pct(_first_cent_above_margin(), STOP)
    for g, in_band in ((-1.0, True), (0.0, True), (MARGIN, True), (first_above, False),
                       (5.0, False)):
        df, xc, out, _ = _found(gap=g)
        n_cards = len(_stop_cards(_act(df, out)))
        line = spd.banner_line(out[T])
        assert (n_cards == 1) is in_band, g
        assert ("🔴 Act Today sells it." in line) is in_band, g
        assert ("No stop sale on ZZZ today" in line) is (not in_band), g


def test_found_with_a_live_straddle_is_a_live_sell_that_names_the_close_rule():
    df, xc, out, _ = _found(gap=3.0, live=_live(103.0, 97.0))
    r = out[T]
    assert r["kind"] == spd.LIVE and r["card"] == spd.CARD_SELL
    cards = _stop_cards(_act(df, out))
    assert len(cards) == 1 and cards[0]["breach_timing"]["when"] == sbtm.SELL_NOW
    assert cards[0]["why"].endswith(
        "The two sources also disagree on Tuesday's close itself (Finnhub 100.40 vs Yahoo "
        "Finance 99.20), as they did on the close on Mon Dec 7, so the close the stop rule "
        "checks decides it.")
    assert r["repeat"]["demotable"] is False


def test_found_with_yahoo_above_and_finnhub_below_is_no_sale_with_its_banner():
    df, xc, out, _ = _found(yahoo=101.10, pc=99.20, gap=1.0)
    assert out[T]["repeat"]["outcome"] == sdr.OUT_NO_SALE
    assert _stop_cards(_act(df, out)) == []
    assert spd.banner_line(out[T]) == (
        "No stop sale on ZZZ for Tuesday's close: the close the stop rule checks (Yahoo "
        "Finance 101.10) was above the stop (stop 100.00), and it decides because the two "
        "sources disagreed on the close on Mon Dec 7 too.")


def test_no_sale_with_the_live_price_at_or_below_the_stop_is_the_house_watch_card():
    df, xc, out, _ = _found(yahoo=101.10, pc=99.20, gap=-0.5)
    cards = _stop_cards(_act(df, out))
    assert len(cards) == 1
    assert cards[0]["action"] == "WATCH THE CLOSE — Below Stop Intraday"
    assert spd.RECORD_KEY not in cards[0]


def test_found_yahoo_above_with_a_live_straddle_is_a_live_watch_that_states_no_sale():
    df, xc, out, _ = _found(yahoo=101.10, pc=99.20, gap=1.0, live=_live(101.0, 98.0))
    r = out[T]
    assert r["kind"] == spd.LIVE and r["card"] == spd.CARD_WATCH
    p = spd.card_parts(df.iloc[0], r, "40", WED_10)
    assert p["why"].endswith(
        "No stop sale on Tuesday's close: the close the stop rule checks (Yahoo Finance "
        "101.10) was above the stop (stop 100.00), and it decides because the two sources "
        "disagreed on the close on Mon Dec 7 too.")


def test_unread_is_the_watch_with_the_unread_sentence():
    df, xc = _day2(WED_10, 99.20, 100.40)
    raw = spd.disputed_stops(xc, df, now_et=WED_10, label=_lab)
    out = sdr.annotate(raw, None, xc, df, now_et=WED_10, recorded=frozenset(), label=_lab)
    assert out[T]["repeat"]["prior"] == sdr.UNREAD
    p = spd.card_parts(df.iloc[0], out[T], "40", WED_10)
    assert p["why"].endswith(
        "The app couldn't read its record of whether the two sources also disagreed on the "
        "close on Mon Dec 7, so the close the stop rule checks does not decide Tuesday's close.")
    base = spd.card_parts(df.iloc[0], raw[T], "40", WED_10)
    assert p["why"].startswith(base["why"])
    assert p["directive"] == base["directive"]


def test_absent_is_the_s2b_watch_byte_identical():
    df, xc = _day2(WED_10, 99.20, 100.40)
    raw = spd.disputed_stops(xc, df, now_et=WED_10, label=_lab)
    out = sdr.annotate(raw, frozenset(), xc, df, now_et=WED_10, recorded=frozenset(), label=_lab)
    assert out[T]["repeat"]["prior"] == sdr.ABSENT
    got = spd.card_parts(df.iloc[0], out[T], "40", WED_10)
    want = spd.card_parts(df.iloc[0], raw[T], "40", WED_10)
    assert got == want
    assert spd.rider_text(out[T]) == spd.rider_text(raw[T])
    assert spd.banner_line(out[T]) == spd.banner_line(raw[T])


# ═════════ C. the day-1 clause (D-2) ══════════════════════════════════════════════════
REC_PRIOR_DIRECTIVE = (
    "No stop decision on Tuesday's close (sources disagree: Finnhub 100.40 vs Yahoo Finance "
    "99.20, stop 100.00); if ZZZ's close today is at or below 100.00, sell all 40 shares at "
    "the Thu Dec 10 open; if the two sources disagree on that close too, the close the stop "
    "rule checks decides it.")
REC_TRIGGER = ("Not the exit signal yet: today's close decides it; if the two sources "
               "disagree on it, the close the stop rule checks decides.")


def _day1(recorded, prior=frozenset()):
    df, xc = _day2(WED_10, 99.20, 100.40)
    raw = spd.disputed_stops(xc, df, now_et=WED_10, label=_lab)
    out = sdr.annotate(raw, prior, xc, df, now_et=WED_10,
                       recorded=frozenset({T}) if recorded else frozenset(), label=_lab)
    return df, raw, out


def test_a_recorded_first_day_words_the_clause_the_new_way():
    df, raw, out = _day1(True)
    p = spd.card_parts(df.iloc[0], out[T], "40", WED_10)
    assert p["directive"] == REC_PRIOR_DIRECTIVE
    assert p["trigger"] == REC_TRIGGER
    rider = spd.rider_text(out[T])
    assert "only if" in rider
    assert rider == (
        "Stop: no stop decision on Tuesday's close (sources disagree: Finnhub 100.40 vs Yahoo "
        "Finance 99.20, stop 100.00); for any shares you keep, sell at the Thu Dec 10 open "
        "only if ZZZ's close today is at or below 100.00, on the close the stop rule checks "
        "if the two sources disagree on it.")
    assert spd.banner_line(out[T]) == spd.banner_line(raw[T])


def test_an_unrecorded_first_day_keeps_the_s2b_texts_byte_identical():
    df, raw, out = _day1(False)
    got = spd.card_parts(df.iloc[0], out[T], "40", WED_10)
    want = spd.card_parts(df.iloc[0], raw[T], "40", WED_10)
    assert got == want
    assert "unless the two sources disagree on today's close too" in got["directive"]
    assert spd.rider_text(out[T]) == spd.rider_text(raw[T])
    assert spd.banner_line(out[T]) == spd.banner_line(raw[T])


def test_the_recorded_live_watch_variants():
    df, xc, out, _ = _found(yahoo=101.10, pc=99.20, gap=1.0, live=_live(101.0, 98.0))
    rec = {**out[T], "repeat": {**out[T]["repeat"], "recorded": True}}
    p = spd.card_parts(df.iloc[0], rec, "40", WED_10)
    assert p["directive"].startswith("No stop decision on today's price (sources disagree: ")
    assert "if ZZZ's close today is at or below" in p["directive"]
    assert p["directive"].endswith(
        "if the two sources disagree on that close, the close the stop rule checks decides it.")
    assert p["trigger"] == REC_TRIGGER
    assert "only if" in spd.rider_text(rec)
    assert spd.banner_line(rec).endswith(
        "No stop decision on ZZZ's price today while the two sources disagree: if it closes at "
        "or below 100.00 today, the stop sells at the Thu Dec 10 open; if the two sources "
        "disagree on that close, the close the stop rule checks decides it (🔴 Act Today).")
    assert spd.banner_line(rec).startswith("No stop sale on Tuesday's close: ")


# ═════════ D. the time-context matrix ═════════════════════════════════════════════════
def _prior_pair(now):
    d1 = previous_trading_day(now.date())
    return previous_trading_day(d1).isoformat(), d1.isoformat()


def test_fri_to_mon_a_weekend_writes_and_reads_nothing_and_monday_decides():
    fri = _at(2026, 12, 4, 10)
    df, xc = _day2(fri, 99.20, 100.40)
    store = Store()
    out, rows, done = _run(df, xc, fri, store)
    assert [(r["close_session"], r["seen_session"]) for r in rows] == [("2026-12-03", "2026-12-04")]
    assert len(store.rows) == 1
    sat = _at(2026, 12, 5, 11)
    dfs, xcs = _day2(sat, 99.20, 100.40)
    raw = spd.disputed_stops(xcs, dfs, now_et=sat, label=_lab)
    assert raw == {} and sdr.write_rows(raw, now_et=sat) == []
    assert sdr.lookup_args(raw, now_et=sat) is None
    mon = _at(2026, 12, 7, 10)
    dfm, xcm = _day2(mon, 99.20, 100.40)
    raw = spd.disputed_stops(xcm, dfm, now_et=mon, label=_lab)
    assert sdr.lookup_args(raw, now_et=mon) == ((T,), "2026-12-03", "2026-12-04")
    out, _, _ = _run(dfm, xcm, mon, store)
    assert out[T]["repeat"]["prior"] == sdr.FOUND and out[T]["repeat"]["outcome"] == sdr.OUT_SELL


def test_the_new_year_holiday_and_thanksgiving_gaps():
    thu = _at(2026, 12, 31, 10)
    df, xc = _day2(thu, 99.20, 100.40)
    store = Store()
    _run(df, xc, thu, store)
    assert [(r["close_session"], r["seen_session"]) for r in store.rows] == [
        ("2026-12-30", "2026-12-31")]
    fri = _at(2027, 1, 1, 10)
    dff, xcf = _day2(fri, 99.20, 100.40)
    rawf = spd.disputed_stops(xcf, dff, now_et=fri, label=_lab)
    assert rawf == {} and sdr.write_rows(rawf, now_et=fri) == []
    mon = _at(2027, 1, 4, 10)
    dfm, xcm = _day2(mon, 99.20, 100.40)
    rawm = spd.disputed_stops(xcm, dfm, now_et=mon, label=_lab)
    assert sdr.lookup_args(rawm, now_et=mon) == ((T,), "2026-12-30", "2026-12-31")
    out, _, _ = _run(dfm, xcm, mon, store)
    assert out[T]["repeat"]["prior"] == sdr.FOUND
    # Thanksgiving: Wed 11-25 -> Fri 11-27 (a half day)
    wed = _at(2026, 11, 25, 10)
    dfw, xcw = _day2(wed, 99.20, 100.40)
    st2 = Store()
    _run(dfw, xcw, wed, st2)
    fri27 = _at(2026, 11, 27, 10)
    dff2, xcf2 = _day2(fri27, 99.20, 100.40)
    rawf2 = spd.disputed_stops(xcf2, dff2, now_et=fri27, label=_lab)
    assert sdr.lookup_args(rawf2, now_et=fri27) == ((T,), "2026-11-24", "2026-11-25")
    out2, _, _ = _run(dff2, xcf2, fri27, st2)
    assert out2[T]["repeat"]["prior"] == sdr.FOUND


def test_half_day_thursday_before_christmas():
    thu = _at(2026, 12, 24, 10)
    df, xc = _day2(thu, 99.20, 100.40)
    store = Store()
    _run(df, xc, thu, store)
    assert [(r["close_session"], r["seen_session"]) for r in store.rows] == [
        ("2026-12-23", "2026-12-24")]
    mon = _at(2026, 12, 28, 10)
    dfm, xcm = _day2(mon, 99.20, 100.40)
    out, _, _ = _run(dfm, xcm, mon, store)
    r = out[T]
    assert r["repeat"]["prior"] == sdr.FOUND
    assert r["repeat"]["decided_close"] == "2026-12-24"
    p = spd.card_parts(dfm.iloc[0], r, "40", mon)
    assert "Thursday's close" in p["why"] and "the close on Wed Dec 23" in p["why"]
    # after the 13:00 early close nothing is measured, written or decided
    late = _at(2026, 12, 24, 13, 30)
    dfl, xcl = _day2(late, 99.20, 100.40)
    st2 = Store()
    out2, rows2, _ = _run(dfl, xcl, late, st2)
    assert out2 == {} and rows2 == [] and st2.rows == []
    out3, _, _ = _run(dfm, xcm, mon, st2)
    assert out3[T]["repeat"]["prior"] == sdr.ABSENT
    assert _stop_cards(_act(dfm, out3, now=mon))[0]["breach_timing"]["when"] == sbtm.WATCH_CLOSE


def test_the_dst_monday():
    fri = _at(2027, 3, 12, 10)
    df, xc = _day2(fri, 99.20, 100.40)
    store = Store()
    _run(df, xc, fri, store)
    assert len(store.rows) == 1
    mon = _at(2027, 3, 15, 9, 31)
    dfm, xcm = _day2(mon, 99.20, 100.40)
    raw = spd.disputed_stops(xcm, dfm, now_et=mon, label=_lab)
    assert sdr.lookup_args(raw, now_et=mon) == ((T,), "2027-03-11", "2027-03-12")
    out, _, _ = _run(dfm, xcm, mon, store)
    assert out[T]["repeat"]["prior"] == sdr.FOUND
    pre = _at(2027, 3, 15, 9, 29)
    dfp, xcp = _day2(pre, 99.20, 100.40)
    st2 = Store()
    out2, rows2, _ = _run(dfp, xcp, pre, st2)
    assert out2 == {} and rows2 == [] and st2.rows == [] and st2.reads == []


def test_no_day_one_visit_is_absent_and_the_reader_filters_both_sessions():
    store = Store([_prior_row(close="2026-12-04", seen="2026-12-07")])   # two sessions back
    df, xc = _day2(WED_10, 99.20, 100.40)
    out, _, _ = _run(df, xc, WED_10, store)
    assert store.reads[0] == ((T,), "2026-12-07", "2026-12-08")
    assert out[T]["repeat"]["prior"] == sdr.ABSENT


def test_an_after_close_only_day_one_visit_records_nothing():
    tue = _at(2026, 12, 8, 17)
    df, xc = _day2(tue, 99.20, 100.40)
    store = Store()
    out, rows, _ = _run(df, xc, tue, store)
    assert out == {} and rows == [] and store.saves == 0
    out2, _, _ = _run(*_day2(WED_10, 99.20, 100.40), WED_10, store)
    assert out2[T]["repeat"]["prior"] == sdr.ABSENT


def test_a_clean_later_session_the_same_day_writes_nothing_and_wednesday_finds_the_row():
    tue10, tue14 = _at(2026, 12, 8, 10), _at(2026, 12, 8, 14)
    df, xc = _day2(tue10, 99.20, 100.40)
    store = Store()
    _, _, done = _run(df, xc, tue10, store)
    assert store.saves == 1
    # 11:00, the same straddle again: nothing pending, no second call
    _, rows, done = _run(df, xc, _at(2026, 12, 8, 11), store, done=done)
    assert store.saves == 1 and sdr.pending_rows(rows, done) == []
    # 14:00 clean read: no record, so no row and no save
    clean = _xc({"ok": True, "prev_ok": True, "live_ok": True}, measured=tue14)
    out, rows, done = _run(df, clean, tue14, store, done=done)
    assert out == {} and rows == [] and store.saves == 1
    # a new browser session (empty set) re-sends the same row once
    _, rows, d2 = _run(df, xc, tue10, store, done=frozenset())
    assert store.saves == 2 and len(store.rows) == 1
    # Wednesday finds the 10:00 row
    outw, _, _ = _run(*_day2(WED_10, 99.20, 100.40), WED_10, store)
    assert outw[T]["repeat"]["prior"] == sdr.FOUND


def test_a_trailing_stop_change_between_sessions_is_judged_on_todays_stop():
    store = Store([_prior_row()])
    df, xc = _day2(WED_10, 100.00, 100.60, stop=100.20)
    out, _, _ = _run(df, xc, WED_10, store)
    assert out[T]["repeat"]["outcome"] == sdr.OUT_SELL
    p = spd.card_parts(df.iloc[0], out[T], "40", WED_10)
    assert "stop 100.20" in p["why"]
    df2, xc2 = _day2(WED_10, 100.60, 100.00, stop=100.20)
    out2, _, _ = _run(df2, xc2, WED_10, store)
    assert out2[T]["repeat"]["outcome"] == sdr.OUT_NO_SALE


def _manual(df, stop, set_at, auto):
    df["Stop"] = stop
    df["Stop Type"] = "Manual"
    df["Auto Stop"] = auto
    df["Manual Stop Set At"] = set_at.isoformat()
    return df


def test_a_manual_stop_set_after_the_close_is_judged_on_the_auto_stop_in_the_words():
    store = Store([_prior_row()])
    df, xc = _day2(WED_10, 100.00, 100.60, gap=-0.3)
    _manual(df, 103.0, _at(2026, 12, 9, 9), 100.20)
    out, _, _ = _run(df, xc, WED_10, store)
    assert out[T]["repeat"]["outcome"] == sdr.OUT_SELL
    assert out[T]["repeat"]["stop_then"] == 100.20
    p = spd.card_parts(df.iloc[0], out[T], "40", WED_10)
    assert "stop at that close 100.20" in p["why"]
    df2, xc2 = _day2(WED_10, 100.60, 100.00, gap=-0.3)
    _manual(df2, 103.0, _at(2026, 12, 9, 9), 100.20)
    out2, _, _ = _run(df2, xc2, WED_10, store)
    assert out2[T]["repeat"]["outcome"] == sdr.OUT_NO_SALE
    assert "(stop at that close 100.20)" in spd.banner_line(out2[T])
    cards = _stop_cards(_act(df2, out2))
    assert len(cards) == 1 and cards[0]["action"] == "WATCH THE CLOSE — Below Stop Intraday"
    # a manual stop set BEFORE the close is the stop that stood then
    df3, xc3 = _day2(WED_10, 100.00, 103.60, gap=-0.3)
    _manual(df3, 103.0, _at(2026, 12, 8, 11), 100.20)
    out3, _, _ = _run(df3, xc3, WED_10, store)
    assert out3[T]["repeat"]["stop_then"] == 103.0
    assert "stop 103.00" in spd.card_parts(df3.iloc[0], out3[T], "40", WED_10)["why"]


def test_a_split_between_sessions_reads_only_todays_row():
    store = Store([{**_prior_row(), "stop": 190.0, "primary_close": 189.0,
                    "history_close": 191.0}])
    df, xc = _day2(WED_10, 94.50, 95.50, stop=95.0)
    out, _, _ = _run(df, xc, WED_10, store)
    assert out[T]["repeat"]["outcome"] == sdr.OUT_SELL
    assert "stop 95.00" in spd.card_parts(df.iloc[0], out[T], "40", WED_10)["why"]


@pytest.mark.parametrize("yahoo,pc,outcome", [
    (100.00, 100.60, sdr.OUT_SELL),
    (100.04, 100.60, sdr.OUT_SELL),
    (100.06, 99.90, sdr.OUT_NO_SALE),
])
def test_day_two_at_the_stop_follows_the_rules_own_rounding(yahoo, pc, outcome):
    store = Store([_prior_row()])
    df, xc = _day2(WED_10, yahoo, pc, gap=0.25)
    out, _, _ = _run(df, xc, WED_10, store)
    assert out[T]["repeat"]["outcome"] == outcome


def test_never_the_same_day_a_row_seen_today_never_makes_found():
    store = Store([{"ticker": T, "close_session": "2026-12-08", "seen_session": "2026-12-09"}])
    df, xc = _day2(WED_10, 99.20, 100.40)
    raw = spd.disputed_stops(xc, df, now_et=WED_10, label=_lab)
    args = sdr.lookup_args(raw, now_et=WED_10)
    assert args == ((T,), "2026-12-07", "2026-12-08")
    assert "2026-12-09" not in args
    out, _, _ = _run(df, xc, WED_10, store)
    assert out[T]["repeat"]["prior"] == sdr.ABSENT
    # the today read is the SEPARATE call the `recorded` flag uses
    assert sdr.today_args(raw, now_et=WED_10) == ((T,), "2026-12-08", "2026-12-09")
    assert out[T]["repeat"]["recorded"] is True


def test_the_day_two_sale_is_reworded_to_the_dated_next_open_after_the_close():
    df, xc, out, _ = _found()
    sell = _stop_cards(_act(df, out))[0]
    v = _view(sell, 0.0, now=WED_17)
    c = v["active"][0]
    assert c["directive"] == sbtm.directive(sbtm.decide_for_row(df.iloc[0], WED_17), "40")
    assert c["breach_timing"]["when"] == sbtm.NEXT_OPEN
    assert c["why"] == sell["why"]


# ═════════ recorded: the session set UNION today's DB rows (A7 r4) ═════════════════════
def test_recorded_is_the_confirmed_session_set_union_todays_db_row():
    rows = [{"ticker": "AAA", "close_session": "2026-12-08", "seen_session": "2026-12-09"},
            {"ticker": "BBB", "close_session": "2026-12-08", "seen_session": "2026-12-09"}]
    done = frozenset({sdr.row_key(rows[0])})
    # the DB read failed after a confirmed write: still recorded
    assert sdr.recorded_tickers(rows, done, None) == frozenset({"AAA"})
    # a DB row only (no session key): recorded
    assert sdr.recorded_tickers(rows, frozenset(), frozenset({"BBB"})) == frozenset({"BBB"})
    # both
    assert sdr.recorded_tickers(rows, done, frozenset({"BBB"})) == frozenset({"AAA", "BBB"})
    assert sdr.recorded_tickers(rows, frozenset(), None) == frozenset()
    assert sdr.recorded_tickers(None, None, None) == frozenset()


def test_a_failed_save_and_a_failed_today_read_is_not_recorded_but_a_db_row_is():
    df, xc = _day2(WED_10, 99.20, 100.40)

    class Failing(Store):
        def save(self, rows):
            self.saves += 1
            return {"attempted": len(rows), "saved": 0, "error": "boom"}

    store = Failing()
    out, rows, done = _run(df, xc, WED_10, store, today_read_ok=False)
    assert done == frozenset() and out[T]["repeat"]["recorded"] is False
    # another browser session already wrote today's row: the read says so
    store2 = Failing([{"ticker": T, "close_session": "2026-12-08", "seen_session": "2026-12-09"}])
    out2, _, done2 = _run(df, xc, WED_10, store2)
    assert done2 == frozenset() and out2[T]["repeat"]["recorded"] is True


def test_a_db_read_failing_after_a_confirmed_write_is_still_recorded():
    df, xc = _day2(WED_10, 99.20, 100.40)
    store = Store()
    out, _, done = _run(df, xc, WED_10, store, today_read_ok=False)
    assert done and out[T]["repeat"]["recorded"] is True


# ═════════ E. units ═══════════════════════════════════════════════════════════════════
@pytest.mark.parametrize("res,n,ok", [
    ({"attempted": 1, "saved": 1, "error": None}, 1, True),
    ({"attempted": 2, "saved": 2, "error": "compat: ignore_duplicates unsupported "
                                           "(last-writer-wins)"}, 2, True),
    ({"attempted": 1, "saved": 0, "error": "boom"}, 1, False),
    ({"attempted": 1, "saved": 1, "error": "other"}, 1, False),
    ({"attempted": 0, "saved": 0, "error": "read-only"}, 1, False),
    ({"attempted": 0, "saved": 0, "error": "no database"}, 1, False),
    ({"attempted": 1, "saved": 1, "error": None}, 2, False),      # A3: a row was dropped
    ({"attempted": 2, "saved": 2, "error": None}, 1, False),
    ({"attempted": 1, "saved": 1, "error": None}, 0, False),
    (None, 1, False), ("x", 1, False), ({}, 1, False),
])
def test_save_ok_truth_table(res, n, ok):
    assert sdr.save_ok(res, n) is ok


def test_a_partial_drop_keeps_its_key_out_of_the_done_set():
    rows = [{"ticker": "AAA", "close_session": "2026-12-08", "seen_session": "2026-12-09"},
            {"ticker": "BBB", "close_session": "2026-12-08", "seen_session": "2026-12-09"}]
    new = sdr.pending_rows(rows, frozenset())
    assert len(new) == 2
    res = {"attempted": 1, "saved": 1, "error": None}       # the writer dropped one row
    done = frozenset()
    if sdr.save_ok(res, len(new)):
        done = done | sdr.keys_of(new)
    assert done == frozenset()


def test_row_key_done_keys_and_pending_rows():
    r = {"ticker": "MSFT", "close_session": "2026-12-08", "seen_session": "2026-12-09"}
    assert sdr.row_key(r) == "MSFT|2026-12-08"
    assert sdr.done_keys({"a", "b"}) == frozenset({"a", "b"})
    assert sdr.done_keys(frozenset({"a"})) == frozenset({"a"})
    for junk in (None, "x", 5, [1], {1, 2}, ["a"], {"a": 1}):
        assert sdr.done_keys(junk) == frozenset()
    assert sdr.pending_rows([r], frozenset({"MSFT|2026-12-08"})) == []
    assert sdr.pending_rows([r], frozenset()) == [r]
    assert sdr.keys_of([r]) == frozenset({"MSFT|2026-12-08"})


def test_write_rows_takes_only_todays_prior_close_records():
    df, xc = _day2(WED_10, 99.20, 100.40)
    raw = spd.disputed_stops(xc, df, now_et=WED_10, label=_lab)
    rec = raw[T]
    assert sdr.write_rows(raw, now_et=WED_10) == [{
        "ticker": T, "close_session": "2026-12-08", "seen_session": "2026-12-09",
        "kind": "prior_close", "stop": 100.0, "primary_close": 100.4, "history_close": 99.2,
        "primary_label": "Finnhub", "validator_label": "Yahoo Finance",
        "measured_at": rec["measured_at"]}]
    live = {**rec, "kind": spd.LIVE}
    old = {**rec, "today": "2026-12-08", "close_session": "2026-12-07"}
    wrongclose = {**rec, "close_session": "2026-12-04"}
    bad = {"kind": "prior_close"}
    got = sdr.write_rows({"L": live, "O": old, "W": wrongclose, "B": bad, "X": "x"},
                         now_et=WED_10)
    assert got == []
    for junk in (None, "x", 5, []):
        assert sdr.write_rows(junk, now_et=WED_10) == []
    assert sdr.write_rows(raw, now_et=None) == []


def test_lookup_args_sorts_tickers_and_never_names_today():
    df1, xc1 = _day2(WED_10, 99.20, 100.40, ticker="ZZB")
    df2, xc2 = _day2(WED_10, 99.20, 100.40, ticker="AAA")
    df = pd.concat([df1, df2], ignore_index=True)
    xc = {"rows": {**xc1["rows"], **xc2["rows"]}, "measured_at": WED_10}
    raw = spd.disputed_stops(xc, df, now_et=WED_10, label=_lab)
    assert sdr.lookup_args(raw, now_et=WED_10) == (("AAA", "ZZB"), "2026-12-07", "2026-12-08")
    assert sdr.today_args(raw, now_et=WED_10) == (("AAA", "ZZB"), "2026-12-08", "2026-12-09")
    assert sdr.lookup_args({}, now_et=WED_10) is None
    assert sdr.lookup_args(None, now_et=WED_10) is None
    assert sdr.today_args({}, now_et=WED_10) is None


def test_annotate_edges():
    assert sdr.annotate(None, frozenset(), None, None, now_et=WED_10, recorded=None) is None
    assert sdr.annotate({}, frozenset(), None, None, now_et=WED_10, recorded=None) == {}
    df, xc = _day2(WED_10, 99.20, 100.40)
    raw = spd.disputed_stops(xc, df, now_et=WED_10, label=_lab)

    class Boom:
        empty = False
        columns = ["Ticker", "Stop"]

        def iterrows(self):
            raise RuntimeError("x")

        def __getitem__(self, k):
            raise RuntimeError("x")

    assert sdr.annotate(raw, frozenset({T}), xc, Boom(), now_et=WED_10,
                        recorded=frozenset()) == raw
    # an xcheck without the row: a FOUND name's record is left as the S2b watch
    out = sdr.annotate(raw, frozenset({T}), {"rows": {}, "measured_at": WED_10}, df,
                       now_et=WED_10, recorded=frozenset())
    assert out[T] == raw[T]
    # a record for a name that is not in the frame: untouched
    other = pd.DataFrame(df).assign(Ticker="OTHER")
    assert sdr.annotate(raw, frozenset({T}), xc, other, now_et=WED_10,
                        recorded=frozenset())[T] == raw[T]
    # a plain live record passes through untouched
    live = {"Q": {**raw[T], "kind": spd.LIVE, "ticker": "Q"}}
    assert sdr.annotate(live, frozenset(), xc, df, now_et=WED_10, recorded=None) == live


def test_annotated_records_are_json_safe():
    for kw in (dict(), dict(gap=3.0, live=_live(103.0, 97.0)),
               dict(yahoo=101.10, pc=99.20, gap=1.0, live=_live(101.0, 98.0)),
               dict(yahoo=101.10, pc=99.20, gap=1.0)):
        df, xc, out, _ = _found(**kw)
        assert json.loads(json.dumps(out)) == out


def test_memo_term_carries_the_record_state_and_plain_records_keep_the_triple():
    df, xc, out, _ = _found()
    df0, xc0 = _day2(WED_10, 99.20, 100.40)
    raw = spd.disputed_stops(xc0, df0, now_et=WED_10, label=_lab)
    assert spd.memo_term(raw) == ((T, "prior_close", "watch"),)
    # `_found` confirmed the write in the same run, so the name reads recorded
    assert spd.memo_term(out) == ((T, "prior_close", "watch", "found", "sell", True),)
    flipped = {T: {**out[T], "repeat": {**out[T]["repeat"], "recorded": False}}}
    assert spd.memo_term(flipped) != spd.memo_term(out)
    assert sdr.memo_extra({"kind": "live"}) == ()
    assert sdr.memo_extra(None) == ()
    # prices are not in the term
    other = {T: {**out[T], "primary_value": 100.9, "validator_value": 99.0}}
    assert spd.memo_term(other) == spd.memo_term(out)


def test_a_repeat_record_with_an_invalid_base_has_no_text_and_no_recursion():
    bad = {"kind": "prior_close", "repeat": {"prior": sdr.FOUND, "outcome": sdr.OUT_SELL}}
    df = _row(-0.3, 99.20, now=WED_10)
    assert spd.card_parts(df.iloc[0], bad, "40", WED_10) is None
    assert spd.rider_text(bad) == ""
    assert spd.banner_line(bad) is None
    assert sdr.card_parts(df.iloc[0], bad, "40", WED_10) is None
    assert sdr.rider_text(bad) == ""
    assert sdr.banner_line(bad) is None


def _grid_row(stop, manual_at=None, auto=None, close=None):
    r = {"Stop": stop, "Stop Last Close": close, "Stop Last Session": "2026-12-08",
         "Stop Type": "Manual" if manual_at is not None else "Auto", "Auto Stop": auto,
         "Manual Stop Set At": manual_at.isoformat() if manual_at is not None else None,
         "Stop Since": None, "Stop Basis": None, "Stop Carried": None}
    return r


def test_stop_then_agrees_with_breach_cause_over_a_grid():
    closes = [99.2, 100.0, 100.2, 100.24, 100.26, 100.9, 102.96, 103.0, 103.04, 103.06, 105.0]
    cases = [
        (103.0, _at(2026, 12, 8, 11), 100.2), (103.0, _at(2026, 12, 9, 9), 100.2),
        (103.0, _at(2026, 12, 9, 9), None), (100.0, None, None), (100.2, None, 99.0),
    ]
    ls = date(2026, 12, 8)
    n = 0
    for stop, at, auto in cases:
        for c in closes:
            row = _grid_row(stop, at, auto, c)
            cause = sbtm.row_breach_cause(row, WED_10)["cause"]
            if cause not in (sbtm.CLOSE, sbtm.INTRADAY):
                continue
            st = sdr._stop_then(row, ls)
            if st is None:
                assert cause != sbtm.CLOSE
                continue
            n += 1
            assert (gap_to_stop_pct(c, st) <= 0) is (cause == sbtm.CLOSE), (stop, at, auto, c)
    assert n > 30


def test_stop_then_unreadable_is_none():
    ls = date(2026, 12, 8)
    assert sdr._stop_then(_grid_row(None, None, None, 99.0), ls) is None
    assert sdr._stop_then(_grid_row(-1.0, None, None, 99.0), ls) is None
    assert sdr._stop_then(None, ls) is None


def test_every_new_text_is_plain_and_decided():
    cases = [dict(), dict(gap=3.0, live=_live(103.0, 97.0)),
             dict(yahoo=101.10, pc=99.20, gap=1.0),
             dict(yahoo=101.10, pc=99.20, gap=1.0, live=_live(101.0, 98.0)),
             dict(gap=gap_to_stop_pct(_first_cent_above_margin(), STOP))]
    for kw in cases:
        df, xc, out, _ = _found(**kw)
        rec = out[T]
        for variant in (rec, {**rec, "repeat": {**rec["repeat"], "recorded": True}}):
            p = spd.card_parts(df.iloc[0], variant, "40", WED_10)
            texts = [spd.rider_text(variant), spd.banner_line(variant) or ""]
            if p:
                texts += [p["action"], p["directive"], p["why"], p["trigger"]]
            for t in texts:
                for bad in ("$", "**", "<", ">"):
                    assert bad not in t, (bad, t)
    _, raw, out = _day1(True)
    p = spd.card_parts(_row(-0.3, 99.20, now=WED_10).iloc[0], out[T], "40", WED_10)
    assert "at or below" in p["directive"]


def test_a_day_two_sale_owns_the_name_and_folds_nothing():
    df, xc, out, _ = _found()
    sell = _stop_cards(_act(df, out))[0]
    exit_card = {"priority": "critical", "icon": "🔻", "ticker": T, "kind": "deterioration_exit",
                 "action": "EXIT", "directive": "Sell all.", "why": "w", "trigger": "Trigger.",
                 "weight": 1.0, "pnl_pct": 0.0, "shares": 40.0}
    assert spd.rider_text(out[T]) == ""
    assert len(conditional_exit.fold([sell, exit_card])) == 2


# ═════════ F. the view ════════════════════════════════════════════════════════════════
def _gaps():
    return [-1.0, 0.0, MARGIN, gap_to_stop_pct(_first_cent_above_margin(), STOP), 5.0]


def test_a_demotable_day_two_sale_demotes_like_an_undisputed_close_breach():
    df, xc, out, _ = _found()
    assert out[T]["repeat"]["demotable"] is True
    card = _stop_cards(_act(df, out))[0]
    for g in _gaps():
        v = _view(card, g)
        in_band = g <= MARGIN
        assert bool(v["active"]) is in_band, g
        assert bool(v["resolved"]) is (not in_band), g
        if not in_band:
            assert v["resolved"][0]["_breach_state"] == "recovered"


def test_a_day_two_live_sell_is_never_demoted_in_its_session():
    df, xc, out, _ = _found(gap=3.0, live=_live(103.0, 97.0))
    card = _stop_cards(_act(df, out))[0]
    for g in _gaps():
        v = _view(card, g)
        assert [i["ticker"] for i in v["active"]] == [T], g
        assert v["active"][0]["_breach_state"] == spd.VIEW_STATE, g
        assert v["resolved"] == [], g
    assert _view(card, 5.0, now=WED_17)["resolved"]    # after the session it demotes as before


def test_the_view_reads_the_repeat_key_from_the_dispute_module():
    from stock_analyzer import act_today_view as atv
    assert atv.STOP_DISPUTE_REPEAT_KEY == spd.REPEAT_KEY == "repeat"

"""Batch 1b C2a: the weekly debrief's standing sell decisions (section 4) and the Patterns
verdict are the APP's words, built from stored data (`stock_analyzer/debrief_standing.py`).

Week ending Sun 2026-12-27: L (the week's last session) = Thu 2026-12-24 (a half day, Fri
12-25 is the Christmas holiday), N (the next session) = Mon 2026-12-28.
"""
from __future__ import annotations

import re
import ast
from datetime import date, datetime, timedelta

import pandas as pd
import pytest

from stock_analyzer import debrief_standing as ds
from stock_analyzer import trade_review

pytestmark = pytest.mark.fast

L = date(2026, 12, 24)
N = date(2026, 12, 28)
WS = date(2026, 12, 21)
WE = date(2026, 12, 27)
SEEN_L = "2026-12-24T14:45:00+00:00"      # 9:45 AM EST on Thu Dec 24
LEAD = "As of the week's last recorded protective check (Thu Dec 24 9:45 AM ET):"
SELL_ALL_AAA = ("AAA: sell all on Mon Dec 28 — it closed at or below its held stop "
                "($100.00) on Thu Dec 24.")
NOSTOP_AAA = "No stop decision on AAA: its held stop for Thu Dec 24 couldn't be read."
HEDGES = ("worth", "consider", "watch for", "suggest", "might", "may want", "keep an eye")

_COLS = ["seen_at", "session_date", "phase", "price_session", "source", "ticker",
         "assessed", "tier", "risk_off"]


def sight(ticker, tier=None, *, seen=SEEN_L, source="cron_scan", price_session=L,
          assessed=True, risk_off=False):
    return {"seen_at": seen, "session_date": seen[:10], "phase": "open",
            "price_session": None if price_session is None else str(price_session),
            "source": source, "ticker": ticker, "assessed": assessed,
            "tier": tier if assessed else None, "risk_off": risk_off}


def sdf(*rows):
    return pd.DataFrame(list(rows)) if rows else pd.DataFrame(columns=_COLS)


def crow(stop=100.0, as_of=L):
    return {"ticker": "AAA", "as_of": as_of, "stop": stop}


def trade(ticker, action, traded_at, shares=10, price=50.0, id_=1):
    return {"id": id_, "ticker": ticker, "action": action, "traded_at": traded_at,
            "shares": shares, "price": price}


TRADES0 = pd.DataFrame([trade("AAA", "BUY", "2026-12-01T15:00:00+00:00")])


def inp(**over):
    base = dict(sightings=sdf(sight("AAA", "WATCH")), carry={"AAA": crow()}, manual={},
                holdings={"AAA": 10.0}, closes={"AAA": 120.0}, track=None, trades=TRADES0,
                L=L, N=N, week_start=WS, week_ending=WE)
    base.update(over)
    return base


def lines(**over):
    return ds.decide(inp(**over))["lines"]


# ── 1 · WATCH, verified ──────────────────────────────────────────────────────

def test_watch_with_a_verified_stop_above_the_close_states_no_sell_and_the_stop():
    assert lines() == [
        LEAD,
        "AAA: no sell from its WATCH tier; it exits if it closes below its held stop "
        "($100.00 on Thu Dec 24).",
    ]


# ── 2 · the breach boundary uses the app's 0.1% rounding ────────────────────

def test_a_close_within_rounding_of_the_stop_is_a_breach_and_just_above_is_a_hold():
    assert lines(closes={"AAA": 100.04}) == [LEAD, SELL_ALL_AAA]
    held = lines(closes={"AAA": 100.06})
    assert held[1].startswith("AAA: no sell from its WATCH tier;")
    assert not any("sell all" in x for x in held)


# ── 3 · every unverifiable cause ─────────────────────────────────────────────

_SPLIT = pd.DataFrame([trade("AAA", "BUY", "2026-12-01T15:00:00+00:00"),
                       trade("AAA", "SPLIT", "2026-12-22T15:00:00+00:00", shares=20, id_=2)])
_BUY_L = pd.DataFrame([trade("AAA", "BUY", "2026-12-01T15:00:00+00:00"),
                       trade("AAA", "BUY", "2026-12-24T20:00:00+00:00", id_=2)])
_BUY_L_LATE_EVENING = pd.DataFrame([trade("AAA", "BUY", "2026-12-25T02:00:00+00:00")])  # 9 PM ET 12-24


@pytest.mark.parametrize("over", [
    dict(carry=None),
    dict(manual=None),
    dict(carry={}),
    dict(carry={"AAA": crow(as_of=date(2026, 12, 23))}),
    dict(closes={}),
    dict(trades=_SPLIT),
    dict(trades=_BUY_L),
    dict(trades=_BUY_L_LATE_EVENING),
], ids=["carry-none", "manual-none", "no-carry-row", "as-of-before-L",
        "no-close-on-L", "split-in-window", "buy-on-L", "buy-on-L-late-evening-et"])
def test_each_unverifiable_stop_cause_gives_the_watch_no_decision_line(over):
    assert lines(**over) == [
        LEAD, "No decision on AAA: its held stop for Thu Dec 24 couldn't be read."]


def test_a_split_before_the_week_does_not_make_the_stop_unverifiable():
    old_split = pd.DataFrame([trade("AAA", "SPLIT", "2026-12-10T15:00:00+00:00", shares=20)])
    assert lines(trades=old_split)[1].startswith("AAA: no sell from its WATCH tier;")


# ── 4 · manual stop vs the carry ─────────────────────────────────────────────

def _manual(price, set_at):
    return {"AAA": {"stop_price": price, "set_at": set_at}}


def test_a_manual_stop_set_before_the_close_and_above_the_carry_shows_its_price():
    out = lines(manual=_manual(105.0, "2026-12-23T15:00:00+00:00"))
    assert out[1].endswith("($105.00 on Thu Dec 24).")
    assert lines(manual=_manual(105.0, "2026-12-23T15:00:00+00:00"),
                 closes={"AAA": 104.0}) == [
        LEAD, "AAA: sell all on Mon Dec 28 — it closed at or below its held stop "
              "($105.00) on Thu Dec 24."]


def test_a_manual_stop_below_the_carry_stop_shows_the_carry_stop():
    out = lines(manual=_manual(95.0, "2026-12-23T15:00:00+00:00"))
    assert out[1].endswith("($100.00 on Thu Dec 24).")


def test_a_manual_stop_set_after_the_close_is_not_the_stop_that_stood_at_it():
    # set after the regular close: the carry (auto) stop stood
    out = lines(manual=_manual(110.0, "2026-12-24T22:00:00+00:00"), closes={"AAA": 104.0})
    assert out[1].endswith("($100.00 on Thu Dec 24).") and "sell all" not in out[1]


def test_the_half_day_close_is_1pm_so_a_130pm_manual_stop_is_after_the_close():
    # Thu 2026-12-24 closes 13:00 ET (18:00 UTC); 13:30 ET = 18:30 UTC
    after = lines(manual=_manual(110.0, "2026-12-24T18:30:00+00:00"))
    assert after[1].endswith("($100.00 on Thu Dec 24).")
    before = lines(manual=_manual(110.0, "2026-12-24T17:30:00+00:00"))   # 12:30 ET
    assert before[1].endswith("($110.00 on Thu Dec 24).")


@pytest.mark.parametrize("set_at", ["garbage", None])
def test_an_unreadable_manual_set_time_makes_the_stop_unverifiable(set_at):
    assert lines(manual=_manual(110.0, set_at)) == [
        LEAD, "No decision on AAA: its held stop for Thu Dec 24 couldn't be read."]


# ── 5 · TRIM and EXIT ────────────────────────────────────────────────────────

TRIM_LINE = ("No trim decision on AAA in this debrief: its TRIM tier was open at the week's "
             "last check, and 🏠 Act Today on Mon Dec 28 decides the size from that "
             "morning's prices, counting what you've sold since its peak.")


def test_trim_names_no_size_and_adds_the_stop_sentence_both_ways():
    ok = lines(sightings=sdf(sight("AAA", "TRIM")))
    assert ok == [LEAD, TRIM_LINE + " It exits if it closes below its held stop "
                                    "($100.00 on Thu Dec 24)."]
    assert "%" not in ok[1]
    bad = lines(sightings=sdf(sight("AAA", "TRIM")), carry=None)
    assert bad == [LEAD, TRIM_LINE + " No stop decision: its held stop for Thu Dec 24 "
                                     "couldn't be read."]


def test_exit_says_sell_all_if_act_today_still_shows_it_with_no_stop_clause():
    assert lines(sightings=sdf(sight("AAA", "EXIT"))) == [
        LEAD, "AAA: sell all on Mon Dec 28 if 🏠 Act Today still shows its EXIT tier that "
              "morning; it was open at the week's last check."]


# ── 6 · the latest check wins, not the most severe ───────────────────────────

WED = "2026-12-23T14:45:00+00:00"
TUE = "2026-12-22T14:45:00+00:00"


def test_trim_wednesday_then_watch_thursday_reads_watch():
    out = lines(sightings=sdf(sight("AAA", "TRIM", seen=WED, price_session=date(2026, 12, 23)),
                              sight("AAA", "WATCH")))
    assert out[1].startswith("AAA: no sell from its WATCH tier;")


def test_watch_tuesday_then_cleared_thursday_reads_clear():
    out = lines(sightings=sdf(sight("AAA", "WATCH", seen=TUE, price_session=date(2026, 12, 22)),
                              sight("AAA", None)))
    assert out[1].startswith("No held name carries a sell from its tier or its stop")


def test_an_equal_seen_at_tie_is_deterministic_whatever_the_row_order():
    a = sight("AAA", "TRIM", source="cron_premarket")
    b = sight("AAA", "WATCH", source="cron_scan")
    assert lines(sightings=sdf(a, b)) == lines(sightings=sdf(b, a))
    assert lines(sightings=sdf(a, b))[1].startswith("AAA: no sell from its WATCH tier;")


def test_app_rows_are_ignored_a_later_app_trim_cannot_override_a_cron_clear():
    app_trim = sight("AAA", "TRIM", seen="2026-12-24T15:00:00+00:00", source="app")
    out = lines(sightings=sdf(sight("AAA", None), app_trim))
    assert out[1].startswith("No held name carries a sell from its tier or its stop")


# ── 7 · gaps ─────────────────────────────────────────────────────────────────

def test_an_unassessed_latest_row_reads_unread():
    assert lines(sightings=sdf(sight("AAA", assessed=False))) == [
        LEAD, "No decision on AAA — the protective check couldn't read it at the last check."]


def test_a_name_with_no_row_this_week_and_a_stale_name_each_get_their_line():
    two = dict(holdings={"AAA": 10.0, "BBB": 5.0, "CCC": 5.0},
               carry={"AAA": crow(), "BBB": {**crow(), "ticker": "BBB"},
                      "CCC": {**crow(), "ticker": "CCC"}},
               closes={"AAA": 120.0, "BBB": 120.0, "CCC": 120.0},
               sightings=sdf(sight("AAA", "WATCH"),
                             sight("BBB", "WATCH", seen=WED, price_session=date(2026, 12, 23))))
    out = lines(**two)
    assert "No decision on BBB — its last protective check was on Wed Dec 23's prices." in out
    assert "No decision on CCC — no protective check was recorded for it this week." in out
    assert out[0] == LEAD


def test_no_row_priced_on_L_for_any_name_gives_one_global_line_with_breaches_above_it():
    out = lines(
        holdings={"AAA": 10.0, "BBB": 5.0},
        carry={"AAA": crow(), "BBB": {**crow(), "ticker": "BBB"}},
        closes={"AAA": 120.0, "BBB": 99.0},
        sightings=sdf(sight("AAA", "WATCH", seen=WED, price_session=date(2026, 12, 23)),
                      sight("BBB", None, seen=WED, price_session=date(2026, 12, 23))))
    assert out == [
        "BBB: sell all on Mon Dec 28 — it closed at or below its held stop ($100.00) on Thu Dec 24.",
        "No tier decision — no protective check was recorded on Thu Dec 24's prices, the "
        "week's last session."]


# ── 8 · a breach prints whatever the tier state ──────────────────────────────

_NO_L = ("No tier decision — no protective check was recorded on Thu Dec 24's prices, the "
         "week's last session.")


@pytest.mark.parametrize("sightings,tail", [
    (None, ["No tier decision — the protective signals couldn't be read."]),
    (sdf(sight("AAA", assessed=False)), []),
    (sdf(sight("AAA", "WATCH", seen=WED, price_session=date(2026, 12, 23))), [_NO_L]),
    (sdf(sight("BBB", "WATCH")), [_NO_L]),
], ids=["sightings-none", "unread", "stale", "none-this-week"])
def test_a_breach_line_is_printed_under_every_tier_failure(sightings, tail):
    out = ds.decide(inp(sightings=sightings, closes={"AAA": 99.0}))["lines"]
    assert SELL_ALL_AAA in out
    assert all(t in out for t in tail)
    assert not any("No held name carries" in x for x in out)


# ── 9 · global outcomes ──────────────────────────────────────────────────────

def test_sightings_none_gives_the_global_line_and_never_the_all_clear():
    out = lines(sightings=None)
    assert out == ["No tier decision — the protective signals couldn't be read."]


def test_not_supplied_holdings_none_and_empty_each_state_their_line():
    assert ds.decide(None)["lines"] == [
        "No decision — this debrief was generated without the protective check."]
    assert lines(holdings=None) == [
        "No decision — the holdings at Thu Dec 24 couldn't be read."]
    assert lines(holdings={}) == ["No held name at the week's close: no standing sell decision."]


# ── 10 · risk-off ────────────────────────────────────────────────────────────

RISK_ON = ("No trim decision on AAA in this debrief: a de-risk trim was open at the week's "
           "last check, and 🏠 Act Today on Mon Dec 28 decides it from that morning's prices.")
RISK_NONE = ("No trim decision on AAA in this debrief: the de-risk check couldn't run at the "
             "week's last check, so 🏠 Act Today on Mon Dec 28 decides it from that "
             "morning's prices.")
STOP_OK = " It exits if it closes below its held stop ($100.00 on Thu Dec 24)."


@pytest.mark.parametrize("tier", ["WATCH", None])
def test_risk_off_true_and_none_state_the_deferral_not_an_all_clear(tier):
    assert lines(sightings=sdf(sight("AAA", tier, risk_off=True))) == [LEAD, RISK_ON + STOP_OK]
    assert lines(sightings=sdf(sight("AAA", tier, risk_off=None))) == [LEAD, RISK_NONE + STOP_OK]


# ── 11 · all-clear and its exceptions ────────────────────────────────────────

ALL_CLEAR = ("No held name carries a sell from its tier or its stop: no WATCH, TRIM or EXIT "
             "tier was open at the week's last check (Thu Dec 24 9:45 AM ET), and each closed "
             "above its held stop on Thu Dec 24.")


def test_all_clear_is_exact_and_needs_every_name_clear_with_a_verified_stop():
    assert lines(sightings=sdf(sight("AAA", None))) == [LEAD, ALL_CLEAR]


def test_one_unverifiable_stop_gives_the_nostop_line_and_no_all_clear():
    out = lines(sightings=sdf(sight("AAA", None)), carry={})
    assert out == [LEAD, NOSTOP_AAA]


def test_two_unverifiable_stops_use_the_plural():
    out = lines(holdings={"AAA": 10, "BBB": 5},
                sightings=sdf(sight("AAA", None), sight("BBB", None)), carry={})
    assert ("No stop decision on AAA, BBB: their held stops for Thu Dec 24 couldn't be read."
            in out)


def test_an_untiered_breach_gives_the_breach_line_and_no_all_clear():
    assert lines(sightings=sdf(sight("AAA", None)), closes={"AAA": 99.0}) == [LEAD, SELL_ALL_AAA]


def test_a_name_sold_this_week_gets_the_sold_line_and_the_rest_can_still_be_clear():
    out = lines(sightings=sdf(sight("AAA", None), sight("BBB", "TRIM")))
    assert out == [LEAD, "Sold this week, no standing decision: BBB.", ALL_CLEAR]


# ── 12 · the time matrix ─────────────────────────────────────────────────────

class _Db:
    def __init__(self, sightings=None, carry=None, manual=None, boom=False):
        self._s, self._c, self._m, self._boom = sightings, carry, manual, boom

    def load_exit_tier_sightings_or_none(self, start, end):
        if self._boom:
            raise RuntimeError("down")
        self.range = (start, end)
        return self._s

    def load_held_stop_carry_or_none(self, tickers):
        if self._boom:
            raise RuntimeError("down")
        self.carry_asked = list(tickers)
        return self._c

    def load_manual_stops_or_none(self):
        if self._boom:
            raise RuntimeError("down")
        return self._m


@pytest.fixture(autouse=True)
def _no_network_spy(monkeypatch):
    monkeypatch.setattr(ds.data, "fetch_spy", lambda period="6mo": None)


def _daily(rows):
    return pd.DataFrame([{"snapshot_date": d, "ticker": t, "close_price": c} for d, t, c in rows],
                        columns=["snapshot_date", "ticker", "close_price"])


@pytest.mark.parametrize("week_ending,exp_L,exp_N", [
    (date(2026, 12, 27), date(2026, 12, 24), date(2026, 12, 28)),   # Christmas Fri closed
    (date(2026, 11, 29), date(2026, 11, 27), date(2026, 11, 30)),   # Thanksgiving week, half day
    (date(2027, 1, 17), date(2027, 1, 15), date(2027, 1, 19)),      # MLK Monday skipped
    (date(2026, 11, 1), date(2026, 10, 30), date(2026, 11, 2)),
])
def test_load_inputs_L_is_the_last_session_and_N_the_next_trading_day(week_ending, exp_L, exp_N):
    got = ds.load_inputs(_Db(), TRADES0, _daily([]), week_ending - timedelta(days=6),
                         week_ending)
    assert got["L"] == exp_L and got["N"] == exp_N


def test_thanksgiving_half_day_closes_at_1pm_for_the_manual_stop_rule():
    L2, N2 = date(2026, 11, 27), date(2026, 11, 30)
    out = ds.decide(inp(
        L=L2, N=N2, week_start=date(2026, 11, 23), week_ending=date(2026, 11, 29),
        carry={"AAA": crow(as_of=L2)},
        manual={"AAA": {"stop_price": 110.0, "set_at": "2026-11-27T18:30:00+00:00"}},  # 1:30 PM ET
        sightings=sdf(sight("AAA", "WATCH", seen="2026-11-27T14:45:00+00:00", price_session=L2)),
    ))["lines"]
    assert out[1].endswith("($100.00 on Fri Nov 27).")


def test_the_clock_text_is_the_et_clock_either_side_of_the_dst_change():
    for seen, L2, N2, we in (("2026-10-30T13:45:00+00:00", date(2026, 10, 30), date(2026, 11, 2),
                              date(2026, 11, 1)),
                             ("2026-11-06T14:45:00+00:00", date(2026, 11, 6), date(2026, 11, 9),
                              date(2026, 11, 8))):
        out = ds.decide(inp(L=L2, N=N2, week_ending=we, week_start=we - timedelta(days=6),
                            carry={"AAA": crow(as_of=L2)},
                            sightings=sdf(sight("AAA", None, seen=seen, price_session=L2))))["lines"]
        assert "9:45 AM ET" in out[0], out[0]


def test_a_sale_dated_L_changes_the_holdings_at_L_even_when_logged_later():
    trades = pd.DataFrame([
        trade("AAA", "BUY", "2026-12-01T15:00:00+00:00", id_=1),
        trade("BBB", "BUY", "2026-12-01T15:00:00+00:00", id_=2),
        trade("BBB", "SELL", "2026-12-24T20:00:00+00:00", id_=3),     # dated L (logged later)
        trade("AAA", "SELL", "2026-12-28T15:00:00+00:00", id_=4),     # after L: still held at L
    ])
    got = ds.load_inputs(_Db(), trades, _daily([]), WS, WE)
    assert got["holdings"] == {"AAA": 10.0}


def test_load_inputs_reads_closes_on_L_and_asks_for_the_held_names_only():
    db = _Db(sightings=sdf(), carry={}, manual={})
    daily = _daily([(L, "AAA", 120.0), (date(2026, 12, 23), "AAA", 99.0), ("2026-12-24", "bbb", 7.0)])
    got = ds.load_inputs(db, TRADES0, daily, WS, WE)
    assert got["closes"] == {"AAA": 120.0, "BBB": 7.0}
    # BBB is in L's EOD book but not the journal: still held, so its stop is read too
    assert db.carry_asked == ["AAA", "BBB"] and db.range == (WS, WE)
    assert got["book"] == {"AAA", "BBB"}
    assert got["trades"] is TRADES0 and got["week_start"] == WS and got["week_ending"] == WE


def test_load_inputs_never_raises_and_each_failed_read_is_none():
    got = ds.load_inputs(_Db(boom=True), TRADES0, None, WS, WE)
    assert got["sightings"] is None and got["carry"] is None and got["manual"] is None
    assert got["closes"] is None and got["holdings"] == {"AAA": 10.0}
    junk = ds.load_inputs(None, None, None, None, None)
    assert isinstance(junk, dict) and junk["holdings"] is None


def test_no_trades_frame_means_the_holdings_could_not_be_read():
    got = ds.load_inputs(_Db(sightings=sdf(), carry={}, manual={}), None, _daily([]), WS, WE)
    assert got["holdings"] is None and got["carry"] is None


# ── 13 · ticker case ─────────────────────────────────────────────────────────

def test_lower_case_tickers_everywhere_still_match():
    lo = ds.decide(inp(
        sightings=sdf(sight("aaa", "WATCH")), carry={"aaa": crow()},
        manual={"aaa": {"stop_price": 105.0, "set_at": "2026-12-23T15:00:00+00:00"}},
        holdings={"aaa": 10.0}, closes={"aaa": 120.0},
        trades=pd.DataFrame([trade("aaa", "BUY", "2026-12-01T15:00:00+00:00")])))["lines"]
    assert lo == lines(manual=_manual(105.0, "2026-12-23T15:00:00+00:00"))


# ── 14 · patterns_text ───────────────────────────────────────────────────────

def _t(state, a=7, n=10, b=2, m=8):
    return {"state": state, "a": a, "n": n, "b": b, "m": m}


@pytest.mark.parametrize("track,verdict", [
    (_t("app_better"), "Process: follow the app's entry call on your next buy — app-followed "
                       "buys won 7/10, your own 2/8."),
    (_t("judgment_better"), "No process change: your own entry calls are winning more often "
                            "(2/8 vs 7/10)."),
    (_t("unproven"), "No process change: app-followed and your own buys don't differ by more "
                     "than chance (7/10 vs 2/8)."),
    (_t("similar"), "No process change: app-followed and your own buys don't differ by more "
                    "than chance (7/10 vs 2/8)."),
    (_t("none"), "No process decision this week — no judged buys to compare."),
    (None, "No process decision this week — the track record couldn't be read."),
])
def test_patterns_text_opens_with_the_track_record_verdict(track, verdict):
    assert ds.patterns_text("", track) == verdict
    assert ds.patterns_text("• You bought 3 of 4 names above their 50-day average.", track
                            ).startswith(verdict + "\n")


def test_patterns_text_drops_interpretation_and_keeps_number_bearing_facts():
    ai = ("• This suggests you lean toward chasing momentum.\n"
          "• You bought 3 of 4 names above their 50-day average.\n"
          "- Net worth rose 2%.\n"
          "• Concentration might rise to 40% if you add.\n"
          "• No clear pattern this week.\n"
          "* The action rate was 60% on Strong Buy signals, which could matter.")
    out = ds.patterns_text(ai, _t("none"))
    assert out.splitlines()[1:] == [
        "• You bought 3 of 4 names above their 50-day average.",
        "• Net worth rose 2%."]


def test_patterns_text_never_raises():
    for bad in (None, 5, {"x": 1}, ["a"], b"bytes"):
        for trk in (None, 5, {"state": "app_better"}, {"state": "zzz", "a": 1}):
            assert isinstance(ds.patterns_text(bad, trk), str)


# ── 15 · section_heading ─────────────────────────────────────────────────────

@pytest.mark.parametrize("version", [None, float("nan"), 0, "x", 2, True, -1, "1"])
def test_section_heading_old_wording_for_a_missing_or_foreign_version(version):
    assert ds.section_heading("watch", version) == "One thing to watch (old wording)"
    assert ds.section_heading("patterns", version) == "Patterns this week (old wording)"


@pytest.mark.parametrize("version", [1, 1.0])
def test_section_heading_current_wording_for_version_one(version):
    # 1.0: a nullable INTEGER column read into pandas is a float column
    assert ds.section_heading("watch", version) == "Standing sell decisions"
    assert ds.section_heading("patterns", version) == "Patterns this week"


def test_section_heading_unknown_kind_never_raises():
    assert isinstance(ds.section_heading("zzz", 1), str)


# ── 16 · watch_text ──────────────────────────────────────────────────────────

def test_watch_text_bullets_every_line():
    assert ds.watch_text({"kind": "ok", "lines": ["a", "b"]}) == "• a\n• b"


@pytest.mark.parametrize("bad", [None, 5, "x", {}, {"kind": "ok"}, {"kind": "ok", "lines": []},
                                 {"kind": "ok", "lines": 5}])
def test_watch_text_malformed_input_gives_the_fallback_never_raises(bad):
    assert ds.watch_text(bad) == "• No decision — the standing sell decisions couldn't be built."


def test_watch_text_of_not_supplied_states_its_line():
    assert ds.watch_text({"kind": "not_supplied"}) == (
        "• No decision — this debrief was generated without the protective check.")


def test_no_bold_and_no_hedge_word_in_any_output():
    cases = [lines(), lines(sightings=None), lines(holdings=None), lines(holdings={}),
             lines(sightings=sdf(sight("AAA", "TRIM"))), lines(sightings=sdf(sight("AAA", "EXIT"))),
             lines(sightings=sdf(sight("AAA", None))), lines(carry=None),
             lines(sightings=sdf(sight("AAA", None, risk_off=True))),
             lines(sightings=sdf(sight("AAA", assessed=False))),
             lines(closes={"AAA": 99.0})]
    outs = [ds.watch_text({"kind": "ok", "lines": c}) for c in cases]
    outs += [ds.patterns_text("", t) for t in (None, _t("app_better"), _t("judgment_better"),
                                              _t("unproven"), _t("none"))]
    for o in outs:
        assert "**" not in o
        low = o.lower()
        assert not any(h in low for h in HEDGES), o


# ── 17 · track_verdict ───────────────────────────────────────────────────────

def _journal(i, ticker, action, followed):
    return {"id": i, "ticker": ticker, "traded_at": "2026-01-05", "action": action,
            "shares": 10.0, "price": 50.0, "cost_basis": 500.0, "realized_pnl": 0.0,
            "trigger_type": "MANUAL", "signal_seen": "", "followed_signal": followed,
            "deviation_reason": "", "lesson": "", "notes": ""}


def test_track_verdict_matches_judgment_vs_app_on_the_same_review():
    from stock_analyzer import track_record_edge
    df = pd.DataFrame([_journal(1, "AAA", "BUY", True), _journal(2, "BBB", "BUY", False),
                       _journal(3, "CCC", "BUY", True)])
    closes = {"AAA": 60.0, "BBB": 40.0, "CCC": 55.0}
    got = ds.track_verdict(df, closes, None, today=date(2026, 12, 24))
    m = trade_review.build_trade_review(df, closes, None, date(2026, 12, 24),
                                        lookback_days=0)["metrics"]
    a, b = m["app_followed_buys"], m["deviated_buys"]
    want = track_record_edge.judgment_vs_app(a["n_wins"], a["n_judged"], b["n_wins"], b["n_judged"])
    assert got == {"state": want["state"], "a": a["n_wins"], "n": a["n_judged"],
                   "b": b["n_wins"], "m": b["n_judged"]}


def test_track_verdict_uses_the_bucket_counts_it_is_given(monkeypatch):
    monkeypatch.setattr(trade_review, "build_trade_review", lambda *a, **k: {"metrics": {
        "app_followed_buys": {"n_wins": 9, "n_judged": 10},
        "deviated_buys": {"n_wins": 1, "n_judged": 10}}})
    got = ds.track_verdict(pd.DataFrame([{"x": 1}]), {}, None, today=L)
    assert got == {"state": "app_better", "a": 9, "n": 10, "b": 1, "m": 10}


def test_track_verdict_is_none_on_missing_buckets_or_an_exception(monkeypatch):
    monkeypatch.setattr(trade_review, "build_trade_review",
                        lambda *a, **k: {"metrics": {"app_followed_buys": {"n_wins": 1, "n_judged": 1}}})
    assert ds.track_verdict(pd.DataFrame([{"x": 1}]), {}, None, today=L) is None

    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(trade_review, "build_trade_review", boom)
    assert ds.track_verdict(pd.DataFrame([{"x": 1}]), {}, None, today=L) is None
    assert ds.track_verdict(None, {}, None, today=L) is None


# ── trade_review.spy_period_for (same rule as the Track Record page) ─────────

@pytest.mark.parametrize("days,period", [(0, "6mo"), (90, "6mo"), (365, "6mo"), (14, "3mo"),
                                         (89, "3mo")])
def test_spy_period_for(days, period):
    assert trade_review.spy_period_for(days) == period


# ── session_labels public wrappers ───────────────────────────────────────────

def test_session_labels_public_wrappers():
    from stock_analyzer import session_labels as sl
    assert sl.day_label(date(2026, 12, 4)) == "Fri Dec 4"
    assert sl.clock_text(datetime(2026, 12, 4, 9, 45)) == "9:45 AM"
    assert sl._day_label(date(2026, 12, 4)) == "Fri Dec 4"       # the private ones stay


# ── guards ───────────────────────────────────────────────────────────────────

def _module_tree():
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "stock_analyzer" / "debrief_standing.py"
           ).read_text(encoding="utf-8")
    return ast.parse(src)


def test_the_module_imports_no_constant_and_prints_no_bold():
    tree = _module_tree()
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom):
            assert not (n.module or "").endswith("constants")
            assert "constants" not in [a.name for a in n.names]
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            assert "**" not in n.value


def test_cron_sources_are_the_two_writers_the_capture_module_names():
    from stock_analyzer import exit_signal_capture as esc
    assert set(ds.CRON_SOURCES) == {"cron_premarket", "cron_scan"}
    assert set(ds.CRON_SOURCES) <= set(esc.SIGHTING_SOURCES)
    assert "app" in esc.SIGHTING_SOURCES and "app" not in ds.CRON_SOURCES


# ── review 2026-12-26 (FIX-FIRST): the book, the minus sign, the closes-unread verdict ──

class _RtDb(_Db):
    """Real loader shapes for a round trip: carry `as_of` a date, snapshot dates strings."""


def test_round_trip_a_book_only_name_that_breached_sells_and_is_never_called_sold(monkeypatch):
    # XXX is in L's EOD book (holdings table) but the journal can't explain it (RbPartial)
    # the clock is pinned before N's close: load_inputs stamps generated_at from now_et (a
    # real-clock read here turned this test red after Mon 2026-12-28 16:00 ET)
    monkeypatch.setattr(ds, "now_et", lambda: _at(2026, 12, 26, 9, 0))
    db = _Db(sightings=sdf(sight("AAA", None), sight("XXX", None)),
             carry={"AAA": crow(), "XXX": {"ticker": "XXX", "as_of": L, "stop": 100.0}},
             manual={})
    daily = _daily([("2026-12-24", "AAA", 120.0), ("2026-12-24", "XXX", 90.0)])
    out = ds.decide(ds.load_inputs(db, TRADES0, daily, WS, WE))["lines"]
    assert "XXX: sell all on Mon Dec 28 — it closed at or below its held stop ($100.00) on Thu Dec 24." in out
    assert not any(x.startswith("Sold this week") for x in out)
    assert not any(x.startswith("No held name carries a sell") for x in out)


def test_a_book_only_name_that_is_clear_joins_the_all_clear():
    out = lines(holdings={"AAA": 10.0}, book={"AAA", "XXX"},
                sightings=sdf(sight("AAA", None), sight("XXX", None)),
                carry={"AAA": crow(), "XXX": {"ticker": "XXX", "as_of": L, "stop": 100.0}},
                closes={"AAA": 120.0, "XXX": 130.0})
    assert out == [LEAD, ALL_CLEAR]


def test_a_name_sold_on_L_is_in_neither_the_journal_nor_the_book_and_reads_sold():
    out = lines(holdings={"AAA": 10.0}, book={"AAA"},
                sightings=sdf(sight("AAA", None), sight("BBB", "WATCH")))
    assert "Sold this week, no standing decision: BBB." in out


def test_a_journal_whose_dates_all_fail_to_parse_is_holdings_unread_not_no_holdings(monkeypatch):
    monkeypatch.setattr(ds, "now_et", lambda: _at(2026, 12, 26, 9, 0))   # before N's close
    trades = pd.DataFrame([trade("AAA", "BUY", "not a date")])
    got = ds.load_inputs(_Db(sightings=sdf(), carry={}, manual={}), trades, _daily([]), WS, WE)
    assert got["holdings"] is None
    assert ds.decide(got)["lines"] == ["No decision — the holdings at Thu Dec 24 couldn't be read."]


def test_closes_unread_gives_no_process_verdict():
    got = ds.load_inputs(_Db(sightings=sdf(), carry={}, manual={}), TRADES0, None, WS, WE)
    assert got["closes"] is None and got["track"] is None


def test_patterns_keeps_the_minus_sign_on_a_kept_measured_fact():
    track = {"state": "none", "a": 0, "n": 0, "b": 0, "m": 0}
    out = ds.patterns_text("• -8pp gap between acted and missed (3 of 9 acted)\n"
                           "-4.1% average return on late entries\n"
                           "- 5 of 7 buys were above the 50-day average\n"
                           "**Month-to-date** you made 6 buys", track)
    assert "• -8pp gap between acted and missed (3 of 9 acted)" in out
    assert "• -4.1% average return on late entries" in out
    assert "• 5 of 7 buys were above the 50-day average" in out
    assert "• Month-to-date you made 6 buys" in out
    assert "**" not in out


# ── C2b review 2026-12-26: a debrief generated after N's close; a carry row rewritten after L ──

def test_a_carry_row_rewritten_after_L_reads_recalculated_never_unreadable():
    out = lines(carry={"AAA": crow(as_of=date(2026, 12, 28))})
    assert out == [LEAD, "No decision on AAA: its held stop has been recalculated since Thu Dec 24."]
    out2 = lines(sightings=sdf(sight("AAA", None), sight("BBB", None)),
                 holdings={"AAA": 10.0, "BBB": 5.0},
                 carry={"AAA": crow(as_of=date(2026, 12, 28)),
                        "BBB": {"ticker": "BBB", "as_of": date(2026, 12, 29), "stop": 1.0}},
                 closes={"AAA": 120.0, "BBB": 9.0})
    assert ("No stop decision on AAA, BBB: their held stops have been recalculated since "
            "Thu Dec 24.") in out2
    assert not any("couldn't be read" in x for x in out2)


from stock_analyzer.market_time import ET  # noqa: E402


def _at(y, m, d, hh, mm):
    return ET.localize(datetime(y, m, d, hh, mm))     # pytz: never tzinfo=ET (LMT offset)


@pytest.mark.parametrize("gen,late", [
    (_at(2026, 12, 27, 18, 5), False),    # the Sunday cron
    (_at(2026, 12, 28, 10, 0), False),    # Monday N, before its close
    (_at(2026, 12, 28, 16, 0), True),     # N's close
    (_at(2026, 12, 29, 9, 0), True),      # Tuesday
    (_at(2027, 1, 2, 11, 0), True),       # the next Saturday
])
def test_a_debrief_generated_at_or_after_N_close_states_no_standing_decision(gen, late):
    out = ds.decide(inp(generated_at=gen))
    if late:
        assert out["kind"] == "after_next_session"
        assert out["lines"] == [
            f"No standing sell decision in this debrief: it was generated on "
            f"{ds.session_labels.day_label(gen.date())}, after Mon Dec 28's close, the session "
            "these decisions were for; 🏠 Act Today states today's sell decisions."]
    else:
        assert out["kind"] == "ok" and out["lines"][0] == LEAD


def test_a_holiday_monday_moves_N_and_a_monday_click_is_still_in_time():
    L2, N2 = date(2027, 1, 15), date(2027, 1, 19)                 # MLK Monday 01-18
    base = dict(L=L2, N=N2, week_start=date(2027, 1, 11), week_ending=date(2027, 1, 17),
                carry={"AAA": crow(as_of=L2)},
                sightings=sdf(sight("AAA", "WATCH", seen="2027-01-15T14:45:00+00:00",
                                    price_session=L2)))
    assert ds.decide(inp(generated_at=_at(2027, 1, 18, 15, 0), **base))["kind"] == "ok"
    assert ds.decide(inp(generated_at=_at(2027, 1, 19, 16, 30), **base))["kind"] == (
        "after_next_session")


def test_a_naive_or_missing_generation_clock_is_ignored():
    assert ds.decide(inp(generated_at=datetime(2027, 1, 2, 11, 0)))["kind"] == "ok"
    assert ds.decide(inp(generated_at="2027-01-02"))["kind"] == "ok"


def test_load_inputs_stamps_the_generation_clock(monkeypatch):
    monkeypatch.setattr(ds, "now_et", lambda: _at(2026, 12, 26, 9, 0))
    got = ds.load_inputs(_Db(sightings=sdf(), carry={}, manual={}), TRADES0, _daily([]), WS, WE)
    assert got["generated_at"] == _at(2026, 12, 26, 9, 0)


def test_patterns_counts_only_trades_up_to_the_week_end(monkeypatch):
    seen = {}

    def _tv(trades_df, closes, spy_df, today=None):
        seen["ids"] = sorted(trades_df["id"].tolist())
        return None
    monkeypatch.setattr(ds, "track_verdict", _tv)
    trades = pd.DataFrame([trade("AAA", "BUY", "2026-12-01T15:00:00+00:00", id_=1),
                           trade("BBB", "BUY", "2026-12-28T00:30:00+00:00", id_=2),   # Sun 7:30 PM ET
                           trade("CCC", "BUY", "2026-12-28T15:00:00+00:00", id_=3)])  # after the week
    ds.load_inputs(_Db(sightings=sdf(), carry={}, manual={}), trades, _daily([]), WS, WE)
    assert seen["ids"] == [1, 2]

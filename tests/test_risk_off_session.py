"""RiskOffRepeatsAfterLog C1 (docs/plans/risk-off-repeats.md): a risk-off trim is netted
against the name's SELLs in today's sale window, so a followed trim is never proposed a
second time the same session.

Live repro 2026-12-21: the owner followed "Trim 1 share of OKTA (≈17% …)" (1 of 6); the
9:37 PM ET Home build proposed "Trim 1 share of OKTA (≈20% …)" (1 of the 5 left).

Owner answers 2026-12-22: Q1 net every same-day SELL in whole shares (a non-trading day
counts the session before it); Q3 an unread journal keeps the card as a conditional.
These tests were written FIRST and fail at HEAD `6c86c247`.
"""
from __future__ import annotations

from datetime import date, datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pandas as pd

from stock_analyzer import daily_briefing as db
from stock_analyzer import headless_alert_engine as hae
from tests.test_batch_1d_sell_card_text import _tiny_port
from tests.test_brief_consolidation_c2 import _SPY_DOWN, _held

_ET = ZoneInfo("America/New_York")
_MON = date(2026, 12, 21)
_MON_NIGHT = datetime(2026, 12, 21, 21, 37, tzinfo=_ET)   # the live repro's build time

_DONE_AAA = ("Risk-off de-risk: no further trim on AAA today: the 1 share you sold today "
             "covers today's 25% trim. Hold the rest.")
# The tiny-port fixture's weights are far over the ceiling, so every name also carries a rebalance
# trim card (TRIM_TO_TARGET). The done line then says that sale stands (C2 review fix, one voice).
_DONE_AAA_BESIDE_TRIM = _DONE_AAA.replace(
    "Hold the rest.", "The other sale of AAA on today's Brief stands.")


def _sells(*rows):
    """A readable trade journal: (ticker, shares, traded_at ISO) SELL rows."""
    return pd.DataFrame([
        {"ticker": t, "action": "SELL", "shares": sh, "price": 100.0, "traded_at": ts}
        for t, sh, ts in rows])


def _brief(port, **kw):
    return db.build_daily_briefing(
        port, [], [], [], [], _held(), None, 10000.0, _MON,
        fragility={"severity": "fragile"}, spy_trend_df=_SPY_DOWN, vix_level=14.0,
        now_et=_MON_NIGHT, **kw)


def _ro(res):
    return [i for i in res["act_today"] if i.get("kind") == "risk_off_derisk"]


# -- the live repro, Home's Brief -------------------------------------------------------------

def test_a_followed_trim_is_not_proposed_again_the_same_session():
    # AAA held 6, the owner sold 1 at 14:05 ET (19:05Z) on the trim; 5 are left.
    res = _brief(_tiny_port({"AAA": 5.0}),
                 trades_df=_sells(("AAA", 1.0, "2026-12-21T19:05:00+00:00")))
    assert [c["ticker"] for c in _ro(res)] == ["BBB", "CCC"]      # no AAA, no DDD backfill
    assert res["risk_off_done"] == _DONE_AAA_BESIDE_TRIM


def test_a_smaller_earlier_sale_leaves_the_rest_of_todays_trim():
    # 11 held after selling 1: base 12, 25% = 3, so 2 more.
    res = _brief(_tiny_port({"AAA": 11.0}),
                 trades_df=_sells(("AAA", 1.0, "2026-12-21T15:00:00+00:00")))
    aaa = [c for c in _ro(res) if c["ticker"] == "AAA"]
    assert len(aaa) == 1 and aaa[0]["trim_shares"] == 2
    assert aaa[0]["directive"].startswith("Trim 2 more shares of AAA")
    assert res["risk_off_done"] is None


def test_a_sale_logged_after_midnight_utc_still_counts_on_its_et_day():
    # 21:30 ET Monday = 02:30Z Tuesday.
    res = _brief(_tiny_port({"AAA": 5.0}),
                 trades_df=_sells(("AAA", 1.0, "2026-12-22T02:30:00+00:00")))
    assert "AAA" not in [c["ticker"] for c in _ro(res)]


def test_an_unread_journal_keeps_the_card_as_a_conditional():
    res = _brief(_tiny_port({"AAA": 5.0}), trades_df=None, trades_unread=True)
    aaa = [c for c in _ro(res) if c["ticker"] == "AAA"]
    assert len(aaa) == 1
    assert ("If you already sold AAA today, skip this trim: today's trim is done "
            "(the trade journal couldn't be read to check).") in aaa[0]["directive"]
    assert res["risk_off_done"] is None


def test_no_journal_and_no_unread_flag_changes_nothing():
    res = _brief(_tiny_port({"AAA": 5.0}))
    assert [c["ticker"] for c in _ro(res)] == ["AAA", "BBB", "CCC"]
    assert res["risk_off_done"] is None


# -- the same repro, the 08:00 engine --------------------------------------------------------

def _engine(port, trades_df, trades_read=True):
    ctx = {"ok": True, "errors": [], "port_df": port.copy(), "held_data": _held(),
           "fragility": {"severity": "fragile"}, "spy_6mo": None, "spy_1y": _SPY_DOWN,
           "vix": 14.0, "trades_df": trades_df, "trades_read": trades_read}
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.headless_alert_engine.deterioration_signals", return_value=[]):
        return hae.compute_protective_alerts(_MON)


def test_the_engine_does_not_repeat_a_followed_trim_and_carries_the_line():
    res = _engine(_tiny_port({"AAA": 5.0}),
                  _sells(("AAA", 1.0, "2026-12-21T19:05:00+00:00")))
    assert "AAA" not in [a["ticker"] for a in res["alerts"] if a["kind"] == "risk_off_derisk"]
    assert res["risk_off_done"] == _DONE_AAA


# =====================================================================================
# Unit tests (C1a build)
# =====================================================================================
import copy
import itertools
import math

import pytest

from stock_analyzer import risk_off_session as ros
from stock_analyzer import sold_today
from stock_analyzer.constants import RISK_OFF_TRIM_PCT
from stock_analyzer.sell_trigger_prefill import default_for_sell, staged_context
from stock_analyzer.trim_sizing import fmt_shares


def _log(*rows, cols=("ticker", "action", "shares", "traded_at")):
    return pd.DataFrame([dict(zip(cols, r)) for r in rows])


# -- shares_sold_between -------------------------------------------------------------------

def test_shares_sold_between_three_states():
    d = date(2026, 12, 21)
    assert sold_today.shares_sold_between(None, d, d) is None                     # no journal
    assert sold_today.shares_sold_between(pd.DataFrame(), d, d) == {}             # empty log
    assert sold_today.shares_sold_between(pd.DataFrame({"x": [1]}), d, d) is None  # no columns
    bad = _log(("AAA", "SELL", 1.0, "not a date"))
    assert sold_today.shares_sold_between(bad, d, d) is None                      # unparseable
    only_buy = _log(("AAA", "BUY", 3.0, "2026-12-21T15:00:00+00:00"))
    assert sold_today.shares_sold_between(only_buy, d, d) == {}                   # no SELL


def test_shares_sold_between_sums_and_ignores_buys_and_other_days():
    d = date(2026, 12, 21)
    df = _log(("aaa ", "SELL", 1.0, "2026-12-21T15:00:00+00:00"),
              ("AAA", "SELL", 0.5, "2026-12-21T16:00:00+00:00"),
              ("AAA", "BUY", 9.0, "2026-12-21T16:30:00+00:00"),
              ("BBB", "SELL", 2.0, "2026-12-18T15:00:00+00:00"))
    assert sold_today.shares_sold_between(df, d, d) == {"AAA": 1.5}


def test_shares_sold_between_window_is_inclusive_on_both_ends():
    df = _log(("AAA", "SELL", 1.0, "2026-12-24T15:00:00+00:00"),
              ("BBB", "SELL", 2.0, "2026-12-26T15:00:00+00:00"),
              ("CCC", "SELL", 4.0, "2026-12-27T15:00:00+00:00"),
              ("DDD", "SELL", 8.0, "2026-12-23T15:00:00+00:00"))
    assert sold_today.shares_sold_between(df, date(2026, 12, 24), date(2026, 12, 26)) == {
        "AAA": 1.0, "BBB": 2.0}


@pytest.mark.parametrize("shares", [None, float("nan"), "abc", 0, -2.0])
def test_an_unreadable_sell_count_is_none_and_wins_over_a_number(shares):
    d = date(2026, 12, 21)
    df = _log(("AAA", "SELL", shares, "2026-12-21T15:00:00+00:00"))
    assert sold_today.shares_sold_between(df, d, d) == {"AAA": None}
    both = _log(("AAA", "SELL", 2.0, "2026-12-21T15:00:00+00:00"),
                ("AAA", "SELL", shares, "2026-12-21T16:00:00+00:00"))
    assert sold_today.shares_sold_between(both, d, d) == {"AAA": None}
    rev = _log(("AAA", "SELL", shares, "2026-12-21T15:00:00+00:00"),
               ("AAA", "SELL", 2.0, "2026-12-21T16:00:00+00:00"))
    assert sold_today.shares_sold_between(rev, d, d) == {"AAA": None}


def test_a_journal_with_no_shares_column_reads_each_sell_as_count_unknown():
    d = date(2026, 12, 21)
    df = _log(("AAA", "SELL", "2026-12-21T15:00:00+00:00"), cols=("ticker", "action", "traded_at"))
    assert sold_today.shares_sold_between(df, d, d) == {"AAA": None}


# -- sale_window (the time-context matrix) ------------------------------------------------

def test_sale_window_on_a_trading_day_is_that_day():
    assert ros.sale_window(date(2026, 12, 28)) == (date(2026, 12, 28), date(2026, 12, 28))
    assert ros.sale_window(_MON) == (_MON, _MON)


def test_sale_window_on_a_saturday_after_a_holiday_counts_thursday():
    # 2026-12-25 (Fri) is a holiday: the session before Sat 12-26 is Thu 12-24.
    assert ros.sale_window(date(2026, 12, 26)) == (date(2026, 12, 24), date(2026, 12, 26))


def test_sale_window_on_a_sunday_counts_friday_and_a_late_log_lands_there():
    sun = date(2027, 3, 14)
    assert ros.sale_window(sun) == (date(2027, 3, 12), sun)
    # 04:30Z Saturday 03-13 is 23:30 ET Friday 03-12 (EST): it counts on Friday.
    df = _log(("AAA", "SELL", 1.0, "2027-03-13T04:30:00+00:00"))
    assert sold_today.shares_sold_between(df, *ros.sale_window(sun)) == {"AAA": 1.0}


def test_mondays_window_does_not_count_fridays_sale():
    mon = date(2026, 12, 28)
    assert ros.sale_window(mon) == (mon, mon)
    df = _log(("AAA", "SELL", 1.0, "2026-12-24T15:00:00+00:00"),
              ("BBB", "SELL", 1.0, "2026-12-25T15:00:00+00:00"))
    assert sold_today.shares_sold_between(df, *ros.sale_window(mon)) == {}


# -- settle -------------------------------------------------------------------------------

def _card(t="AAA", held=5.0, pct=RISK_OFF_TRIM_PCT):
    n = int(held * pct / 100.0)
    return {"ticker": t, "kind": "risk_off_derisk", "action": "TRIM — Risk-Off",
            "directive": f"Trim {n} of {t}.", "trim_shares": n, "position_shares": held,
            "why": "w"}


def test_settle_invariant_never_sells_more_than_the_days_target():
    cases = [(float(h), float(s)) for h in range(1, 41) for s in range(0, h + 1)]
    for held, sold in cases:
        base = held + sold
        cap = max(sold, math.floor(base * RISK_OFF_TRIM_PCT / 100.0))
        cards = [_card("AAA", held)]
        before = copy.deepcopy(cards)
        out, done = ros.settle(cards, {"AAA": sold} if sold else {})
        assert cards == before                                   # inputs untouched
        assert [c["ticker"] for c in out] <= ["AAA"] and len(out) <= 1   # nothing added
        kept = out[0]["trim_shares"] if out else 0
        if sold:
            assert sold + kept <= cap + 1e-9, (held, sold, kept)
            assert bool(out) != bool(done)                       # card XOR done entry
        else:
            assert out == cards and done == []


def test_settle_never_adds_a_card_for_a_name_not_in_the_cards():
    out, done = ros.settle([_card("AAA")], {"ZZZ": 3.0, "AAA": None})
    assert out == [] and done == [{"ticker": "AAA", "sold": None}]


def test_settle_keeps_order_and_leaves_unsold_names_unchanged():
    cards = [_card("AAA", 5.0), _card("BBB", 11.0), _card("CCC", 40.0)]
    out, done = ros.settle(cards, {"AAA": 1.0, "BBB": 1.0})
    assert [c["ticker"] for c in out] == ["BBB", "CCC"]
    assert out[0]["trim_shares"] == 2
    assert out[0]["directive"] == ("Trim 2 more shares of BBB: the rest of today's 25% "
                                   "risk-off trim (you already sold 1 share of BBB today).")
    assert out[0]["action"] == "TRIM — Risk-Off" and out[0]["why"] == "w"
    assert out[1] == cards[2]
    assert done == [{"ticker": "AAA", "sold": 1.0}]


def test_settle_unread_keeps_every_card_with_the_rider_and_no_done():
    cards = [_card("AAA"), _card("BBB")]
    out, done = ros.settle(cards, None, unread=True)
    assert done == [] and len(out) == 2
    for c, o in zip(cards, out):
        assert o["directive"] == f"{c['directive']} {ros.unread_rider(c['ticker'])}"
        assert o["trim_shares"] == c["trim_shares"]
    assert ros.unread_rider("AAA") == (
        "If you already sold AAA today, skip this trim: today's trim is done "
        "(the trade journal couldn't be read to check).")


def test_settle_with_no_journal_and_no_flag_changes_nothing():
    cards = [_card("AAA")]
    out, done = ros.settle(cards, None)
    assert out == cards and out is not cards and done == []


def test_settle_a_card_with_no_readable_position_shares_is_left_alone():
    c = _card("AAA")
    c.pop("position_shares")
    out, done = ros.settle([c], {"AAA": 1.0})
    assert out == [c] and done == []


def test_settle_count_unknown_drops_the_card_with_an_unknown_done():
    out, done = ros.settle([_card("AAA")], {"AAA": None})
    assert out == [] and done == [{"ticker": "AAA", "sold": None}]


def test_settle_never_raises_on_junk():
    for cards, sold in [(None, None), ("x", {}), ([None, 5, {}], {"A": 1.0}),
                        ([{"ticker": None}], {"A": 1.0})]:
        ros.settle(cards, sold)
        ros.settle(cards, sold, unread=True)


# -- done_text ----------------------------------------------------------------------------

def test_done_text_the_three_wordings_exactly():
    assert ros.done_text([]) is None and ros.done_text(None) is None
    assert ros.done_text([{"ticker": "AAA", "sold": 1.0}]) == _DONE_AAA
    assert ros.done_text([{"ticker": "AAA", "sold": 2.0}]) == (
        "Risk-off de-risk: no further trim on AAA today: the 2 shares you sold today "
        "cover today's 25% trim. Hold the rest.")
    assert ros.done_text([{"ticker": "AAA", "sold": None}]) == (
        "Risk-off de-risk: no further trim on AAA today: you sold AAA today "
        "(the share count couldn't be read). Hold the rest.")
    assert ros.done_text([{"ticker": "AAA", "sold": 1.0}, {"ticker": "BBB", "sold": None}]) == (
        "Risk-off de-risk: no further trim on AAA, BBB today: today's sales cover "
        "each one's 25% trim. Hold the rest.")


def test_done_text_formats_a_fractional_count_through_fmt_shares():
    txt = ros.done_text([{"ticker": "AAA", "sold": 0.5}])
    assert f"the {fmt_shares(0.5)} shares you sold today cover" in txt
    assert "0.5 shares" in txt


def test_done_text_and_hold_lines_are_plain_text():
    for done in ([{"ticker": "AAA", "sold": 1.0}], [{"ticker": "AAA", "sold": None}],
                 [{"ticker": "AAA", "sold": 1.0}, {"ticker": "BBB", "sold": 2.5}]):
        for t in [ros.done_text(done)] + [h["directive"] for h in ros.hold_items(done)]:
            assert "$" not in t and "**" not in t
    assert "$" not in ros.unread_rider("AAA") and "**" not in ros.unread_rider("AAA")


# -- hold_items / merge_reduce_calls / signature ----------------------------------------

def test_hold_items_shape_and_one_name_lines():
    items = ros.hold_items([{"ticker": "AAA", "sold": 1.0}, {"ticker": "BBB", "sold": None}])
    assert items == [
        {"ticker": "AAA", "kind": "risk_off_done", "action": "TRIM — Risk-Off (done today)",
         "directive": _DONE_AAA},
        {"ticker": "BBB", "kind": "risk_off_done", "action": "TRIM — Risk-Off (done today)",
         "directive": ("Risk-off de-risk: no further trim on BBB today: you sold BBB today "
                       "(the share count couldn't be read). Hold the rest.")}]
    assert ros.hold_items([]) == [] and ros.hold_items(None) == []


def test_merge_reduce_calls_none_stays_none_and_existing_entries_win():
    hold = ros.hold_items([{"ticker": "AAA", "sold": 1.0}, {"ticker": "BBB", "sold": 1.0}])
    assert ros.merge_reduce_calls(None, hold) is None
    rc = {"BBB": {"ticker": "BBB", "kind": "stop_breach"}}
    before = copy.deepcopy(rc)
    merged = ros.merge_reduce_calls(rc, hold)
    assert rc == before and merged is not rc                   # input untouched, new dict
    assert merged["BBB"] == before["BBB"]                      # never overwritten
    assert merged["AAA"] == hold[0]
    assert ros.merge_reduce_calls({}, []) == {}


def test_signature_is_hashable_order_independent_and_marks_unread():
    a = ros.signature({"AAA": 1.0, "BBB": None})
    b = ros.signature({"BBB": None, "AAA": 1.0})
    assert a == b and hash(a) == hash(b)
    assert ros.signature(None) == ("unread",)
    assert ros.signature({}) == () != ros.signature({"AAA": 1.0})
    assert ros.signature({"AAA": 1.0}) != ros.signature({"AAA": 2.0})


def test_the_hold_kind_is_not_mapped_by_sell_trigger_prefill():
    hold = ros.hold_items([{"ticker": "AAA", "sold": 1.0}])[0]
    # falls through to the default: no "Sell trigger" label, the directive stages alone
    assert default_for_sell("AAA", _MON, _MON, {"AAA": hold}, True) is None
    assert staged_context("risk_off_done", hold["directive"]) == hold["directive"]


# -- the Brief and engine around a done name ---------------------------------------------

def test_a_done_name_records_risk_off_false_in_the_sightings():
    res = _brief(_tiny_port({"AAA": 5.0}),
                 trades_df=_sells(("AAA", 1.0, "2026-12-21T19:05:00+00:00")))
    by = {n["ticker"]: n for n in res["exit_sighting_inputs"]["names"]}
    assert by["AAA"]["risk_off"] is False
    assert by["BBB"]["risk_off"] is True and by["CCC"]["risk_off"] is True


def test_risk_off_armed_is_false_when_every_top_name_is_done():
    port = _tiny_port({"AAA": 5.0, "BBB": 5.0, "CCC": 5.0})
    res = _brief(port, trades_df=_sells(
        ("AAA", 1.0, "2026-12-21T15:00:00+00:00"), ("BBB", 1.0, "2026-12-21T15:00:00+00:00"),
        ("CCC", 1.0, "2026-12-21T15:00:00+00:00")))
    assert _ro(res) == [] and res["risk_off_armed"] is False
    # each name has a rebalance trim beside it: split out of the joined line, one sentence each
    for t in ("AAA", "BBB", "CCC"):
        assert f"no further trim on {t} today" in res["risk_off_done"]
        assert f"The other sale of {t} on today's Brief stands." in res["risk_off_done"]
    assert "Hold the rest." not in res["risk_off_done"]


def test_the_key_is_always_present_and_exit_advisor_cards_carry_position_shares():
    res = _brief(_tiny_port({"AAA": 5.0}))
    assert "risk_off_done" in res and res["risk_off_done"] is None
    from stock_analyzer import exit_advisor
    cards = exit_advisor.assess_risk_off_derisk(
        _tiny_port({"AAA": 5.0}), _held(), fragility={"severity": "fragile"},
        spy_trend_df=_SPY_DOWN, vix_level=14.0)
    assert cards and cards[0]["position_shares"] == 5.0


def test_the_engine_with_neither_journal_key_keeps_the_old_behaviour():
    ctx_none = _engine(_tiny_port({"AAA": 5.0}), None, trades_read=None)
    assert "AAA" in [a["ticker"] for a in ctx_none["alerts"] if a["kind"] == "risk_off_derisk"]
    assert ctx_none["risk_off_done"] is None


def test_the_engine_keeps_the_card_with_the_rider_when_the_journal_is_unread():
    res = _engine(_tiny_port({"AAA": 5.0}), None, trades_read=False)
    aaa = [a for a in res["alerts"] if a["kind"] == "risk_off_derisk" and a["ticker"] == "AAA"]
    assert len(aaa) == 1 and ros.unread_rider("AAA") in aaa[0]["directive"]


# -- the cron footer ---------------------------------------------------------------------

def test_the_cron_footer_carries_the_done_line_when_an_email_goes_for_another_reason(
        monkeypatch):
    from tests.test_sell_check_3c_c5 import _BREACH, _payload, _run_pm
    rc, sent, _saved, renders, notified = _run_pm(
        monkeypatch, _payload(alerts=[_BREACH], risk_off_done=_DONE_AAA))
    assert rc == 0 and len(sent) == 1 and notified == []
    assert "🛡️ " + _DONE_AAA in renders[0][1]["footer_lines"]


def test_the_done_line_is_not_a_failure_and_sends_nothing_alone(monkeypatch):
    from tests.test_sell_check_3c_c5 import _payload, _run_pm
    rc, sent, _saved, renders, notified = _run_pm(
        monkeypatch, _payload(risk_off_done=_DONE_AAA))
    assert rc == 0 and sent == [] and renders == [] and notified == []


@pytest.mark.parametrize("val", [None, "", 5, ["x"]])
def test_a_missing_or_malformed_done_value_adds_no_footer_line(monkeypatch, val):
    from tests.test_sell_check_3c_c5 import _BREACH, _payload, _run_pm
    rc, sent, _saved, renders, _n = _run_pm(
        monkeypatch, _payload(alerts=[_BREACH], risk_off_done=val))
    assert rc == 0 and len(sent) == 1
    assert not any("no further trim" in str(x) for x in (renders[0][1]["footer_lines"] or []))


# -- the gate list -----------------------------------------------------------------------

def test_risk_off_session_is_a_gate_file():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/risk_off_session.py" in p._GATE_FILES


# ═════════════ C1b: hold items on the Brief, the consumers, the posture pointer, app.py ═════════════

def test_the_brief_carries_the_hold_items_always_and_they_match_the_done_names():
    none = _brief(_tiny_port({"AAA": 5.0}))
    assert none["risk_off_hold_items"] == []
    res = _brief(_tiny_port({"AAA": 5.0}),
                 trades_df=_sells(("AAA", 1.0, "2026-12-21T19:05:00+00:00")))
    plain = ros.hold_items([{"ticker": "AAA", "sold": 1.0}])
    assert [{k: v for k, v in h.items() if k != "directive"} for h in res["risk_off_hold_items"]] == [
        {k: v for k, v in h.items() if k != "directive"} for h in plain]
    assert res["risk_off_hold_items"][0]["directive"] == res["risk_off_done"] == _DONE_AAA_BESIDE_TRIM


def test_is_hold_item_split_calls_and_split_names():
    hold = ros.hold_items([{"ticker": "AAA", "sold": 1.0}])[0]
    stop = {"ticker": "BBB", "kind": "stop_breach"}
    assert ros.is_hold_item(hold) and not ros.is_hold_item(stop)
    assert not ros.is_hold_item(None) and not ros.is_hold_item("risk_off_done")
    active, done = ros.split_calls({"AAA": hold, "BBB": stop})
    assert list(active) == ["BBB"] and list(done) == ["AAA"]
    assert ros.split_calls(None) == (None, {})                  # offline stays offline
    assert ros.split_calls({}) == ({}, {})
    assert ros.split_names(["BBB", "AAA", "ccc"], {"AAA": hold, "BBB": stop}) == (
        ["BBB", "ccc"], ["AAA"])
    assert ros.split_names(["AAA"], None) == (["AAA"], [])      # unreadable map: all active


def test_add_pause_text_and_done_directive_are_plain_neutral_text():
    t = ros.add_pause_text(["AAA", "BBB"])
    assert t == ("No add on AAA, BBB today: the trim is done and the rest "
                 "is held.")
    assert "$" not in t and "**" not in t and "sell" not in t.lower()
    hold = ros.hold_items([{"ticker": "AAA", "sold": 1.0}])[0]
    assert ros.done_directive(hold) == _DONE_AAA
    assert ros.done_directive({"ticker": "AAA", "kind": "stop_breach", "directive": "x"}) is None
    assert ros.done_directive(None) is None


def test_the_add_pause_is_kept_for_a_done_name_through_merge():
    hold = ros.hold_items([{"ticker": "AAA", "sold": 1.0}])
    merged = ros.merge_reduce_calls({}, hold)
    assert "AAA" in merged                                       # every add gate keeps blocking it


def test_grow_dropoff_words_a_done_name_as_no_add_not_as_a_reduce_call():
    from stock_analyzer import grow_dropoff
    surfaced = [{"ticker": "AAA", "first_seen_at": "2026-12-22T14:00:00+00:00",
                 "composite_at_surface": 80.0},
                {"ticker": "BBB", "first_seen_at": "2026-12-22T14:00:00+00:00",
                 "composite_at_surface": 80.0}]
    calls = ros.merge_reduce_calls({"BBB": {"ticker": "BBB", "kind": "stop_breach"}},
                                   ros.hold_items([{"ticker": "AAA", "sold": 1.0}]))
    out = {d["ticker"]: d for d in grow_dropoff.derive_dropoffs(surfaced, set(), {}, calls, set())}
    assert out["AAA"]["reason_code"] == "reduce_call"
    assert out["AAA"]["reason_text"] == ("the trim on AAA is done and the rest is held, "
                                         "so there is no add today")
    assert out["BBB"]["reason_text"] == "a Reduce/Exit call is now active on BBB"


# -- posture_pointer: every state ------------------------------------------------------------

def _pbrief(cards=(), done=None, sub=None, **extra):
    return {"act_today": [{"kind": "risk_off_derisk", "ticker": t} for t in cards]
            + [{"kind": "stop_breach", "ticker": "ZZZ"}],
            "review_list": [], "risk_off_done": done, "risk_off_subshare": sub, **extra}


def test_posture_pointer_missing_or_offline_brief_says_no_call_here():
    want = ("info", "No de-risk call here: open 🏠 Home to build today's Act Today.")
    assert ros.posture_pointer(None) == want
    assert ros.posture_pointer("x") == want
    from stock_analyzer.act_today_view import offline_brief_stub
    assert ros.posture_pointer(offline_brief_stub()) == want
    # a Brief built on another day is no call for today
    assert ros.posture_pointer(_pbrief(["AAA"]), built_date="2026-12-21",
                               today="2026-12-22") == want
    assert ros.posture_pointer(_pbrief(["AAA"]), built_date="2026-12-22",
                               today="2026-12-22")[0] == "warning"


def test_posture_pointer_names_the_cards_in_order_and_is_a_warning():
    lvl, txt = ros.posture_pointer(_pbrief(["AAA", "BBB", "CCC"]))
    assert lvl == "warning"
    assert txt == ("🏠 Act Today trims AAA, BBB, CCC today (risk-off de-risk: your highest-beta "
                   "names); each card has the size.")
    assert ros.posture_pointer(_pbrief(["AAA", "AAA"]))[1].startswith("🏠 Act Today trims AAA today ")


def test_posture_pointer_cards_plus_done_line():
    lvl, txt = ros.posture_pointer(_pbrief(["BBB"], done=_DONE_AAA))
    assert lvl == "warning"
    assert txt == ("🏠 Act Today trims BBB today (risk-off de-risk: your highest-beta names); "
                   "each card has the size. " + _DONE_AAA)


def test_posture_pointer_no_card_done_subshare_and_quiet():
    assert ros.posture_pointer(_pbrief(done=_DONE_AAA, sub="SUB")) == ("info", _DONE_AAA)
    assert ros.posture_pointer(_pbrief(sub="Risk-off de-risk: no trim on X: ...")) == (
        "info", "Risk-off de-risk: no trim on X: ...")
    assert ros.posture_pointer(_pbrief()) == ("info", "No risk-off trim on 🏠 Act Today today.")
    # a non-str done / subshare value is ignored, never printed
    assert ros.posture_pointer(_pbrief(done=5, sub=["x"])) == (
        "info", "No risk-off trim on 🏠 Act Today today.")


def test_posture_pointer_text_is_plain_and_never_says_suggestions():
    for b in (_pbrief(["AAA"]), _pbrief(done=_DONE_AAA), _pbrief(), None):
        txt = ros.posture_pointer(b)[1]
        assert "$" not in txt and "**" not in txt and "suggest" not in txt.lower()


# -- app.py wiring pins (text / AST; no test imports app.py) ------------------------------------

import ast
import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_APP_SRC = (_ROOT / "app.py").read_text(encoding="utf-8")


def _fn_src(name):
    from tests._ast_cache import parse_file_cached, source_segment
    tree = parse_file_cached(_ROOT / "app.py")
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)
    return source_segment(_APP_SRC, fn)


def test_app_schema_version_is_78_keeps_the_c2_and_c1_reasons():
    line = next(ln for ln in _APP_SRC.splitlines()
                if "_SYNTH_SCHEMA_VER = " in ln and "bumped:" in ln)
    # 79 -> 80 by A6 C2: its reason is first, SellSignalEitherOr's is now the "was 79:" link
    assert line.strip().startswith("_SYNTH_SCHEMA_VER = 93  # bumped: D1 C6 (D2), ") and "; was 92: WatchlistHeldSetIgnoresBroker A1: " in line.strip() and "; was 91: B-W1 (DeRiskUnreadYourself and CheckBeforeActingEngineLines), " in line.strip()
    assert "; was 90: DisputeGraceRepeats (S2b day 2), " in line
    assert "; was 79: SellSignalEitherOr: " in line
    assert "; was 78: FixedPct C2, fixed trims count sales since the last high" in line
    assert "; was 77: A4 C3b-1: " in line
    assert "; was 76: FixedPctTrimRepeatsAfterLog C1: " in line
    assert "; was 75: A4 C2: " in line
    assert "; was 74: RiskOffCompoundsAcrossSessions C2: " in line
    c2_reason = line.split("; was 74: RiskOffCompoundsAcrossSessions C2: ", 1)[1].split("; was 73:")[0]
    assert ";" not in c2_reason                                   # one reason, no inner semicolon
    assert "was 73: RiskOffRepeatsAfterLog C1:" in line
    c1_reason = line.split("was 73: RiskOffRepeatsAfterLog C1: ", 1)[1].split("; was 72:")[0]
    assert ";" not in c1_reason
    assert ("risk_off_done / risk_off_hold_items / risk_off_done_tickers" in c1_reason)
    assert "; was 72: ClusterWeightUncapped C4b: " in line


def test_app_publishes_the_hold_entries_through_merge_reduce_calls():
    seg = _fn_src("_publish_brief_coord_caches")
    assert "risk_off_session.merge_reduce_calls(" in seg
    assert 'brief.get("risk_off_hold_items")' in seg
    assert "reduce_call_items(brief.get(\"act_today\"), brief.get(\"review_list\"))" in seg


def test_app_memo_signature_carries_the_sold_share_map():
    i = _APP_SRC.index("_synth_sig = (")
    j = _APP_SRC.index('_synth_cache = st.session_state.get("_home_synth_cache")', i)
    seg = _APP_SRC[i:j]
    assert "risk_off_session.memo_term(_brief_trades, _sig_now.date())" in seg


def test_app_act_today_captions_the_done_line_beside_the_subshare_one():
    i = _APP_SRC.index('_ro_sub = _get_or_offline(_daily_brief, "risk_off_subshare")')
    seg = _APP_SRC[i:i + 900]
    assert '_ro_done = _get_or_offline(_daily_brief, "risk_off_done")' in seg
    assert 'st.caption("🛡️ " + _ro_done)' in seg


def test_app_risk_analysis_relays_the_brief_and_the_old_line_is_gone():
    assert "surfacing risk-off de-risk suggestions" not in _APP_SRC
    assert "points you back to the de-risk suggestions above" not in _APP_SRC
    assert "risk_off_session.posture_pointer(" in _APP_SRC
    i = _APP_SRC.index("risk_off_session.posture_pointer(")
    seg = _APP_SRC[i - 600:i + 900]
    assert '"_home_synth_cache"' in seg and '"_daily_brief"' in seg
    assert 'if _ra_ptr_level == "warning":' in seg and "st.info(_ra_ptr_text)" in seg


def test_app_user_guide_states_the_sale_netting_and_the_new_posture_sentence():
    assert ("A sale you log counts against that day's trim (since 2026-12-22)") in _APP_SRC
    assert "Risk-off de-risk: no further trim on X today: the 1 share you sold today covers " \
           "today's 25% trim. Hold the rest." in _APP_SRC
    assert "Trim 2 more shares of X: …" in _APP_SRC
    assert "If you already sold X today, skip this trim …" in _APP_SRC
    assert ("it states what 🏠 Act Today does about it today: which names it trims, or that "
            "today's sales already cover the trim") in _APP_SRC
    # the strings the guide quotes are the ones the code produces
    assert ros.done_text([{"ticker": "X", "sold": 1.0}]) == (
        "Risk-off de-risk: no further trim on X today: the 1 share you sold today covers "
        "today's 25% trim. Hold the rest.")
    assert ros.remainder_clause("X", 2, 1.0).startswith("Trim 2 more shares of X: ")
    assert ros.unread_rider("X").startswith("If you already sold X today, skip this trim")


def test_app_consumers_say_a_done_name_apart_from_the_active_calls():
    # Summary banner + card, News Intelligence, Rebalancer: split first, hold entries get the
    # neutral add-pause line; Analysis + Market Intelligence use the done directive.
    assert _APP_SRC.count("risk_off_session.split_calls(") == 3   # banner, card, Judge audit
    assert _APP_SRC.count("risk_off_session.split_names(") == 2
    assert _APP_SRC.count("risk_off_session.add_pause_text(") == 4
    assert _APP_SRC.count("risk_off_session.done_directive(") >= 3
    # the Analysis banner branch sits BEFORE the generic "Under a Reduce/Exit call" branch
    a = _APP_SRC.index("elif _under_reduce and risk_off_session.done_directive(_rc):")
    b = _APP_SRC.index("elif _under_reduce:", a)
    assert a < b
    assert "No add today: add-on sizing is suppressed." in _APP_SRC[a:b]


def test_no_reduce_calls_consumer_prefills_or_offers_a_sell_for_a_done_name():
    hold = ros.hold_items([{"ticker": "AAA", "sold": 1.0}])[0]
    assert default_for_sell("AAA", _MON, _MON, {"AAA": hold}, True) is None
    from stock_analyzer import sell_trigger_prefill as stp
    assert "risk_off_done" not in stp._TEXT_BY_KIND
    assert stp.prefill_for("SELL", "AAA", _MON, _MON, {"AAA": hold}, True, "Composite: Buy") == \
        "Composite: Buy"
    from stock_analyzer import act_sell_mention
    # no Act Today sell for a done name: the sells set is the Act Today view's, never the raw keys
    note = act_sell_mention.analysis_plan_note("AAA", "buy", set(), held=True, reduce_call=True)
    assert note["show_add"] is False and note["act_sell"] is False and note["line"] is None


# ═════════════ C1b review fold-ins ═════════════

# -- dust sale: under one whole share counts toward nothing ------------------------------------

@pytest.mark.parametrize("sold", [0.01, 0.5, 0.999])
def test_a_sale_under_one_share_keeps_the_card_unchanged_and_makes_no_done_line(sold):
    cards = [_card("AAA", 5.0)]                       # trim_shares 1
    before = copy.deepcopy(cards)
    out, done = ros.settle(cards, {"AAA": sold})
    assert out == before and done == []
    assert out[0]["trim_shares"] == 1


def test_dust_through_the_brief_keeps_the_card_and_no_done_line():
    res = _brief(_tiny_port({"AAA": 5.0}),
                 trades_df=_sells(("AAA", 0.01, "2026-12-21T19:05:00+00:00")))
    aaa = [c for c in _ro(res) if c["ticker"] == "AAA"]
    assert len(aaa) == 1 and aaa[0]["trim_shares"] == 1
    assert res["risk_off_done"] is None and res["risk_off_hold_items"] == []
    assert res["risk_off_done_tickers"] == []


# -- non-trading days: the time words ----------------------------------------------------------

_SAT = date(2026, 12, 26)           # window Thu 12-24 .. Sat 12-26 (Fri 12-25 is Christmas)
_TUE = date(2026, 12, 22)


def test_when_word_by_day():
    assert ros.when_word(_TUE) == "today" and ros.when_word(None) == "today"
    assert ros.when_word(_SAT) == "since the last session"
    assert ros.when_word(date(2026, 12, 25)) == "since the last session"   # holiday
    assert ros.sale_window(_SAT)[0] == date(2026, 12, 24)


def test_trading_day_wording_is_unchanged():
    w = ros.when_word(_TUE)
    assert ros.done_text([{"ticker": "AAA", "sold": 1.0}], when=w) == _DONE_AAA
    assert ros.unread_rider("AAA", w) == ros.unread_rider("AAA")
    assert ros.hold_items([{"ticker": "AAA", "sold": 1.0}], when=w) == ros.hold_items(
        [{"ticker": "AAA", "sold": 1.0}])
    assert ros.add_pause_text(["AAA"], _TUE) == ros.add_pause_text(["AAA"])


def test_non_trading_day_wording_never_says_you_sold_today():
    w = ros.when_word(_SAT)
    texts = [
        ros.done_text([{"ticker": "AAA", "sold": 1.0}], when=w),
        ros.done_text([{"ticker": "AAA", "sold": 2.0}], when=w),
        ros.done_text([{"ticker": "AAA", "sold": None}], when=w),
        ros.done_text([{"ticker": "AAA", "sold": 1.0}, {"ticker": "BBB", "sold": 1.0}], when=w),
        ros.unread_rider("AAA", w),
        ros.remainder_clause("AAA", 2, 1.0, when=w),
        ros.hold_items([{"ticker": "AAA", "sold": 1.0}], when=w)[0]["directive"],
    ]
    for t in texts:
        assert "sold today" not in t and "today's" not in t.replace("No add on AAA today", "")
        assert "since the last session" in t
        assert "$" not in t and "**" not in t
    # C2: the add pause is one text true for a done AND a held name, so it carries no day word
    pause = ros.add_pause_text(["AAA"], _SAT)
    assert pause == "No add on AAA today: the trim is done and the rest is held."
    assert "sold today" not in pause and "$" not in pause and "**" not in pause
    assert texts[0] == ("Risk-off de-risk: no further trim on AAA: the 1 share you sold since "
                        "the last session covers the 25% trim. Hold the rest.")
    assert texts[1].startswith("Risk-off de-risk: no further trim on AAA: the 2 shares you sold "
                               "since the last session cover the 25% trim.")


def test_settle_with_the_weekend_word_flows_into_the_remainder_and_rider():
    w = ros.when_word(_SAT)
    out, _ = ros.settle([_card("AAA", 10.0)], {"AAA": 1.0}, when=w)    # base 11 -> target 2
    assert out[0]["directive"] == ros.remainder_clause("AAA", 1, 1.0, when=w)
    out2, _ = ros.settle([_card("AAA", 10.0)], None, unread=True, when=w)
    assert ros.unread_rider("AAA", w) in out2[0]["directive"]


def test_saturday_brief_counts_thursday_and_words_it_since_the_last_session():
    res = db.build_daily_briefing(
        _tiny_port({"AAA": 5.0}), [], [], [], [], _held(), None, 10000.0, _SAT,
        fragility={"severity": "fragile"}, spy_trend_df=_SPY_DOWN, vix_level=14.0,
        now_et=datetime(2026, 12, 26, 11, 0, tzinfo=_ET),
        trades_df=_sells(("AAA", 1.0, "2026-12-24T19:05:00+00:00")))
    assert [c["ticker"] for c in _ro(res)] == ["BBB", "CCC"]
    assert res["risk_off_done"] == (
        "Risk-off de-risk: no further trim on AAA: the 1 share you sold since the last session "
        "covers the 25% trim. The other sale of AAA on today's Brief stands.")
    assert res["risk_off_hold_items"][0]["directive"] == res["risk_off_done"]
    assert res["risk_off_done_tickers"] == ["AAA"]


# -- risk_off_done_tickers: done / none / unread -----------------------------------------------

def test_done_tickers_done_none_and_unread_states():
    done = _brief(_tiny_port({"AAA": 5.0}),
                  trades_df=_sells(("AAA", 1.0, "2026-12-21T19:05:00+00:00")))
    assert done["risk_off_done_tickers"] == ["AAA"]
    none = _brief(_tiny_port({"AAA": 5.0}),
                  trades_df=_sells(("ZZZ", 1.0, "2026-12-21T19:05:00+00:00")))
    assert none["risk_off_done_tickers"] == []
    assert _brief(_tiny_port({"AAA": 5.0}), trades_df=pd.DataFrame())["risk_off_done_tickers"] == []
    unread = _brief(_tiny_port({"AAA": 5.0}), trades_unread=True)
    assert unread["risk_off_done_tickers"] is None
    assert _brief(_tiny_port({"AAA": 5.0}))["risk_off_done_tickers"] is None   # no journal passed


def test_done_tickers_are_sorted():
    port = _tiny_port({"AAA": 5.0, "BBB": 5.0, "CCC": 5.0})
    res = _brief(port, trades_df=_sells(
        ("CCC", 1.0, "2026-12-21T15:00:00+00:00"), ("AAA", 1.0, "2026-12-21T15:00:00+00:00")))
    assert res["risk_off_done_tickers"] == ["AAA", "CCC"]


# -- an unparseable journal reads as unread (the rider), never a silent unchanged card ----------

def test_a_journal_with_garbage_dates_gets_the_rider_not_a_silent_card():
    bad = pd.DataFrame([{"ticker": "AAA", "action": "SELL", "shares": 1.0, "price": 100.0,
                         "traded_at": "not-a-date"}])
    res = _brief(_tiny_port({"AAA": 5.0}), trades_df=bad)
    aaa, = [c for c in _ro(res) if c["ticker"] == "AAA"]
    assert ros.unread_rider("AAA") in aaa["directive"]
    assert res["risk_off_done_tickers"] is None


def test_the_engine_treats_a_garbage_journal_as_unread():
    bad = pd.DataFrame([{"ticker": "AAA", "action": "SELL", "shares": 1.0, "price": 100.0,
                         "traded_at": "not-a-date"}])
    res = _engine(_tiny_port({"AAA": 5.0}), bad, trades_read=True)
    aaa = [a for a in res["alerts"] if a["kind"] == "risk_off_derisk" and a["ticker"] == "AAA"]
    assert len(aaa) == 1 and ros.unread_rider("AAA") in aaa[0]["directive"]


# -- the Grow Today add gate keeps a done name blocked ------------------------------------------

def test_a_done_name_is_added_to_the_sold_set_grow_today_reads_even_on_a_weekend():
    seen = {}
    real = db._grow_today

    def spy(*a, **kw):
        seen["sold_today"] = kw.get("sold_today")
        return real(*a, **kw)

    with patch.object(db, "_grow_today", spy):
        db.build_daily_briefing(
            _tiny_port({"AAA": 5.0}), [], [], [], [], _held(), None, 10000.0, _SAT,
            fragility={"severity": "fragile"}, spy_trend_df=_SPY_DOWN, vix_level=14.0,
            now_et=datetime(2026, 12, 26, 11, 0, tzinfo=_ET),
            trades_df=_sells(("AAA", 1.0, "2026-12-24T19:05:00+00:00")))
    # tickers_sold_on(today=Sat) is empty: only the done union keeps AAA blocked
    assert "AAA" in seen["sold_today"]


def test_no_done_name_leaves_the_sold_set_as_it_was():
    seen = {}
    real = db._grow_today

    def spy(*a, **kw):
        seen["sold_today"] = kw.get("sold_today")
        return real(*a, **kw)

    with patch.object(db, "_grow_today", spy):
        _brief(_tiny_port({"AAA": 5.0}), trades_df=_sells(("ZZZ", 1.0, "2026-12-21T19:05:00+00:00")))
    assert seen["sold_today"] == {"ZZZ"}


# -- memo_term never raises; posture_pointer with an unread act_today ---------------------------

def test_memo_term_matches_signature_and_never_raises():
    df = _sells(("AAA", 1.0, "2026-12-21T19:05:00+00:00"))
    assert ros.memo_term(df, _MON) == ros.signature({"AAA": 1.0})
    assert ros.memo_term(None, _MON) == ("unread",)
    assert ros.memo_term(df, "not-a-date") == ("err",)


def test_posture_pointer_act_today_none_is_cant_check_not_quiet():
    want = ("info", "No de-risk call here: open 🏠 Home to build today's Act Today.")
    assert ros.posture_pointer({"act_today": None, "risk_off_done": None}) == want
    assert ros.posture_pointer({"risk_off_done": _DONE_AAA}) == want       # key missing
    assert ros.posture_pointer({"act_today": []}) == ("info", "No risk-off trim on 🏠 Act Today today.")


# ═════════════ C1b review round 2 ═════════════

_STALE = ("No de-risk call here: a trade was logged since 🏠 Home built today's Act Today; "
          "open 🏠 Home to rebuild it.")
_UNCHECKED = "🏠 Act Today's de-risk check couldn't run today: open 🏠 Home to rebuild it."


def test_posture_pointer_epoch_boundaries():
    b = _pbrief(["AAA"])
    assert ros.posture_pointer(b, brief_epoch=3, epoch=3)[0] == "warning"      # equal: normal
    assert ros.posture_pointer(b, brief_epoch=3, epoch=4) == ("info", _STALE)  # a trade since
    assert ros.posture_pointer(b, brief_epoch=None, epoch=4)[0] == "warning"   # legacy memo
    assert ros.posture_pointer(b, brief_epoch=3, epoch=None)[0] == "warning"
    assert ros.posture_pointer(b)[0] == "warning"
    # a missing Brief still says no call here, whatever the epochs
    assert ros.posture_pointer(None, brief_epoch=3, epoch=4)[1].startswith("No de-risk call here: open")


def test_posture_pointer_unchecked_check_never_reads_as_quiet():
    unchecked = {"kind": "regime_unread", "short": "de-risk check couldn't run", "text": "x"}
    assert ros.posture_pointer(_pbrief(risk_off_unchecked=unchecked)) == ("info", _UNCHECKED)
    # beats the sub-share line
    assert ros.posture_pointer(_pbrief(sub="SUB", risk_off_unchecked=unchecked)) == ("info", _UNCHECKED)
    # None (the check ran or couldn't fire) + no cards = the quiet line
    assert ros.posture_pointer(_pbrief(risk_off_unchecked=None)) == (
        "info", "No risk-off trim on 🏠 Act Today today.")
    # cards or a done line still lead
    assert ros.posture_pointer(_pbrief(["AAA"], risk_off_unchecked=unchecked))[0] == "warning"
    assert ros.posture_pointer(_pbrief(done=_DONE_AAA, risk_off_unchecked=unchecked)) == (
        "info", _DONE_AAA)


def test_the_real_brief_publishes_risk_off_unchecked_as_a_dict_or_none():
    res = _brief(_tiny_port({"AAA": 5.0}))
    assert res["risk_off_unchecked"] is None or isinstance(res["risk_off_unchecked"], dict)


def test_position_status_badge_ignores_a_hold_entry():
    from stock_analyzer import summary_view as sv
    hold = ros.hold_items([{"ticker": "AAA", "sold": 1.0}])[0]
    below = sv.position_status_badge(reduce_call=hold, weight_pct=5.0, single_name_ceiling=20.0)
    assert below is None
    at = sv.position_status_badge(reduce_call=hold, weight_pct=20.0, single_name_ceiling=20.0)
    assert at == {"label": "CAP⚠", "kind": "concentration"}          # never hides a real CAP
    # a real reduce call still badges as before
    real = sv.position_status_badge(reduce_call={"_source": "act", "kind": "stop_breach"},
                                    weight_pct=5.0, single_name_ceiling=20.0)
    assert real["label"] == "EXIT"


def test_the_what_if_stop_ladder_is_not_told_a_done_name_is_under_reduce():
    assert ('under_reduce=(bool(_hold_rc) and not risk_off_session.is_hold_item(_hold_rc)) '
            'or _an_ar["act_sold"] is True') in _APP_SRC
    assert ("under_reduce=(bool(_wh_rc) and not risk_off_session.is_hold_item(_wh_rc)) "
            "or bool(_wh_br)") in _APP_SRC
    assert "under_reduce=bool(_hold_rc))" not in _APP_SRC
    assert "under_reduce=bool(_wh_rc) or bool(_wh_br)" not in _APP_SRC


def test_the_judge_audit_reads_only_the_active_calls_and_the_posture_call_passes_epochs():
    assert ('set(risk_off_session.split_calls(_jr_rv["calls"])[0].keys())' in _APP_SRC)
    assert 'audit_coherence(_jr, set(_jr_rv["calls"].keys()))' not in _APP_SRC
    i = _APP_SRC.index("risk_off_session.posture_pointer(")
    seg = _APP_SRC[i:i + 700]
    assert 'brief_epoch=_get_or_offline(_ra_ptr_memo, "epoch")' in seg
    assert "epoch=_coord_epoch()" in seg


def test_the_summary_banner_is_a_plain_warning_and_the_73_and_74_reasons_have_no_semicolon():
    i = _APP_SRC.index("_sm_active, _sm_done = risk_off_session.split_calls(_sm_reduce)")
    seg = _APP_SRC[i:i + 900]
    assert "st.warning(" in seg and "unsafe_allow_html" not in seg
    line = next(ln for ln in _APP_SRC.splitlines()
                if "_SYNTH_SCHEMA_VER = " in ln and "bumped:" in ln)
    a6_reason = line.split("; was 80: ")[1].split("; was 79:")[0]   # 80 -> 81 by RiskAdvisorElevatedVsRoom C3: A6 C2 is now "was 80:"
    assert ";" not in a6_reason                                   # the 80 reason (A6 C2)
    ss_reason = line.split("; was 79: ")[1].split("; was 78:")[0]
    assert ";" not in ss_reason                                   # the 79 reason (SellSignalEitherOr)
    c2p_reason = line.split("; was 78: ")[1].split("; was 77:")[0]
    assert ";" not in c2p_reason                                  # the 78 reason (FixedPct C2)
    conc_reason = line.split("; was 77: ")[1].split("; was 76:")[0]
    assert ";" not in conc_reason                                 # the 77 reason (A4 C3b-1)
    ft_reason = line.split("; was 76: ")[1].split("; was 75:")[0]
    assert ";" not in ft_reason                                   # the 76 reason (FixedPctTrimRepeatsAfterLog C1)
    a4_reason = line.split("; was 75: ")[1].split("; was 74:")[0]
    assert ";" not in a4_reason                                   # the 75 reason (A4 C2)
    c2_reason = line.split("; was 74: ")[1].split("; was 73:")[0]
    assert ";" not in c2_reason                                   # the 74 reason (C2)
    reason = line.split("; was 73: ")[1].split("; was 72:")[0]
    assert ";" not in reason                                      # the 73 reason (C1)

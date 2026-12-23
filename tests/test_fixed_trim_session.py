"""FixedPctTrimRepeatsAfterLog C1a (docs/plans/fixed-pct-trim-repeats.md): the unit and wiring tests
for `stock_analyzer/fixed_trim_session.py` and its consumers (`daily_briefing`, `act_trim_fold`,
`brief_trim_merge`, `risk_off_session.is_hold_item`). The Brief-level repros the lead wrote first
live in tests/test_fixed_trim_session_brief.py.
"""
from __future__ import annotations

import inspect
import math
from datetime import date, datetime
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from stock_analyzer import act_trim_fold
from stock_analyzer import brief_trim_merge
from stock_analyzer import daily_briefing as db
from stock_analyzer import earnings_advisor
from stock_analyzer import fixed_trim_session as fts
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import risk_off_session as ros
from stock_analyzer import scoring
from stock_analyzer.constants import (
    COMPOSITE_HOLD,
    DETERIORATION_TRIM_SUGGESTED_PCT,
    STOP_PROFIT_LOCK_PNL_PCT,
    STOP_PROFIT_LOCK_TRIM_PCT,
    STOP_RAISE_MIN_STEP_PCT,
    STOP_TIGHTEN_ATR_MULT,
)
from tests.conftest import make_port_df
from tests.test_b1_c2_conditional_ownership import (
    MON_10, TODAY as _COND_TODAY, _det as _cond_det, _port as _cond_port)

_ET = ZoneInfo("America/New_York")
_MON = date(2026, 12, 21)
_MON_NIGHT = datetime(2026, 12, 21, 21, 37, tzinfo=_ET)
_PCT = DETERIORATION_TRIM_SUGGESTED_PCT
_LOCK_PCT = STOP_PROFIT_LOCK_TRIM_PCT


def _sells(*rows):
    return pd.DataFrame([
        {"ticker": t, "action": "SELL", "shares": sh, "price": 100.0, "traded_at": ts}
        for t, sh, ts in rows])


def _ctx(sold=None, *, unread=False, wired=True, when=ros.TODAY):
    return fts.Ctx(sold=sold, unread=unread, when=when, wired=wired)


# -- net: every state ---------------------------------------------------------------------------

def test_net_not_wired_is_fresh():
    assert fts.net(fts.Ctx(), "AAA", 9, _PCT)["state"] == fts.FRESH
    assert fts.net(None, "AAA", 9, _PCT)["state"] == fts.FRESH
    assert fts.net(_ctx({"AAA": 3.0}, wired=False), "AAA", 9, _PCT)["state"] == fts.FRESH


def test_net_unread_wins_over_a_sale_in_the_map():
    assert fts.net(_ctx({"AAA": 3.0}, unread=True), "AAA", 9, _PCT)["state"] == fts.UNREAD
    assert fts.net(_ctx(None, unread=True), "AAA", 9, _PCT)["state"] == fts.UNREAD


def test_net_a_name_with_no_sale_is_fresh():
    assert fts.net(_ctx({"ZZZ": 3.0}), "AAA", 9, _PCT)["state"] == fts.FRESH
    assert fts.net(_ctx({}), "AAA", 9, _PCT)["state"] == fts.FRESH


def test_net_rest_and_done():
    r = fts.net(_ctx({"AAA": 1.0}), "AAA", 11, _PCT)       # base 12, target 3, 2 left
    assert (r["state"], r["trim_shares"], r["target"], r["sold"]) == (fts.REST, 2, 3, 1.0)
    d = fts.net(_ctx({"AAA": 3.0}), "AAA", 9, _PCT)        # base 12, target 3, none left
    assert (d["state"], d["trim_shares"], d["target"], d["sold"]) == (fts.DONE, 0, 3, 3.0)


def test_net_the_ticker_is_folded():
    assert fts.net(_ctx({"AAA": 3.0}), " aaa ", 9, _PCT)["state"] == fts.DONE


def test_net_unknown_count_is_done_unknown():
    r = fts.net(_ctx({"AAA": None}), "AAA", 9, _PCT)
    assert r["state"] == fts.DONE_UNKNOWN and r["sold"] is None


def test_net_a_sub_share_sale_is_fresh():
    assert fts.net(_ctx({"AAA": 0.5}), "AAA", 9, _PCT)["state"] == fts.FRESH
    assert fts.net(_ctx({"AAA": 0.0}), "AAA", 9, _PCT)["state"] == fts.FRESH


@pytest.mark.parametrize("held", [None, 0, -3, float("nan"), "abc"])
def test_net_no_usable_held_count_is_fresh(held):
    assert fts.net(_ctx({"AAA": 3.0}), "AAA", held, _PCT)["state"] == fts.FRESH


def test_net_a_fractional_held_count():
    # 8.5 held after selling 1.5: base 10, target floor(2.5) = 2, 0.5 left: no whole share, done.
    assert fts.net(_ctx({"AAA": 1.5}), "AAA", 8.5, _PCT)["state"] == fts.DONE
    # 14.5 held after selling 1.0: base 15.5, target floor(3.875) = 3, 2 left.
    r = fts.net(_ctx({"AAA": 1.0}), "AAA", 14.5, _PCT)
    assert (r["state"], r["trim_shares"], r["target"]) == (fts.REST, 2, 3)


@pytest.mark.parametrize("ctx,ticker,held,pct", [
    (None, None, None, None), ("junk", 5, "x", [1]), (_ctx({"AAA": "bad"}), "AAA", 9, _PCT),
    (_ctx({"AAA": float("inf")}), "AAA", 9, _PCT), (_ctx({"AAA": 3.0}), "AAA", 9, None),
    (_ctx({"AAA": 3.0}), "AAA", 9, 0), (_ctx("not a dict"), "AAA", 9, _PCT),
])
def test_net_junk_input_never_raises_and_is_fresh(ctx, ticker, held, pct):
    assert fts.net(ctx, ticker, held, pct)["state"] == fts.FRESH


def test_the_inputs_are_never_mutated():
    sold = {"AAA": 3.0}
    c = _ctx(sold)
    fts.net(c, "AAA", 9, _PCT)
    assert sold == {"AAA": 3.0} and c.done == []


# -- the invariant grid and the parity with risk_off_session.settle -----------------------------

_HELD = [float(h) for h in range(1, 41)] + [2.5, 7.25, 13.75, 22.9]


def _sold_grid(held):
    top = int(math.ceil(held))
    return [float(s) for s in range(0, top + 1)] + [0.5, 1.5, 2.25]


def test_invariant_grid_sold_plus_card_never_exceeds_the_days_target():
    for held in _HELD:
        for s in _sold_grid(held):
            r = fts.net(_ctx({"AAA": s}), "AAA", held, 25.0)
            if s < 1:
                assert r["state"] == fts.FRESH
                continue
            target = math.floor((held + s) * 25.0 / 100.0)
            assert r["target"] == target
            if r["state"] == fts.REST:
                k = r["trim_shares"]
                assert k >= 1
                assert k == math.floor(target - s + 1e-9)
                assert s + k <= max(s, target) + 1e-9
            else:
                assert r["state"] == fts.DONE and r["trim_shares"] == 0
                assert target - s < 1                 # no whole share of the target is left


def test_parity_with_risk_off_session_settle_arithmetic():
    for held in _HELD:
        for s in _sold_grid(held) + [None]:
            card = {"ticker": "AAA", "position_shares": held, "directive": "x", "trim_shares": 99}
            out, done = ros.settle([card], {"AAA": s}, trim_pct=25.0)
            r = fts.net(_ctx({"AAA": s}), "AAA", held, 25.0)
            if r["state"] == fts.REST:
                assert out and out[0]["trim_shares"] == r["trim_shares"] and not done
            elif r["state"] in (fts.DONE, fts.DONE_UNKNOWN):
                assert not out and [d["ticker"] for d in done] == ["AAA"]
                assert done[0]["sold"] == r["sold"]
            else:                                     # FRESH: settle leaves the card as built
                assert out and out[0]["trim_shares"] == 99 and not done


# -- read: the time-context matrix ---------------------------------------------------------------

def test_read_a_sale_logged_after_midnight_utc_counts_on_its_et_day():
    c = fts.read(_sells(("AAA", 3.0, "2026-12-22T02:30:00+00:00")), False, _MON)   # Tue 02:30Z = Mon 21:30 ET
    assert c.sold == {"AAA": 3.0} and c.when == ros.TODAY and c.wired and not c.unread


def test_read_a_saturday_counts_the_session_before_it():
    sat = date(2026, 12, 26)                                  # Fri 12-25 is a holiday: Thu 12-24
    df = _sells(("AAA", 3.0, "2026-12-24T16:00:00+00:00"), ("BBB", 2.0, "2026-12-23T16:00:00+00:00"))
    c = fts.read(df, False, sat)
    assert c.sold == {"AAA": 3.0}
    assert c.when == ros.SINCE_LAST_SESSION
    assert fts.net(c, "AAA", 9, _PCT)["state"] == fts.DONE


def test_read_dst_spring_forward_sunday_counts_the_friday_before_it():
    sun = date(2027, 3, 14)
    c = fts.read(_sells(("AAA", 3.0, "2027-03-12T15:00:00+00:00")), False, sun)
    assert c.sold == {"AAA": 3.0} and c.when == ros.SINCE_LAST_SESSION


def test_read_a_monday_does_not_count_friday():
    for mon, fri_ts in ((_MON, "2026-12-18T19:05:00+00:00"), (date(2027, 3, 15), "2027-03-12T15:00:00+00:00")):
        c = fts.read(_sells(("AAA", 3.0, fri_ts)), False, mon)
        assert c.sold == {} and fts.net(c, "AAA", 9, _PCT)["state"] == fts.FRESH


def test_read_buy_rows_are_ignored_and_cover_a_same_day_sale():
    buy = pd.DataFrame([{"ticker": "AAA", "action": "BUY", "shares": 5.0, "price": 100.0,
                         "traded_at": "2026-12-21T15:00:00+00:00"}])
    assert fts.net(fts.read(buy, False, _MON), "AAA", 9, _PCT)["state"] == fts.FRESH
    both = pd.concat([buy, _sells(("AAA", 3.0, "2026-12-21T16:00:00+00:00"))], ignore_index=True)
    assert fts.net(fts.read(both, False, _MON), "AAA", 9, _PCT)["state"] == fts.FRESH


def test_read_wiring_states():
    assert not fts.read(None, False, _MON).wired                       # no journal, no flag: old behaviour
    u = fts.read(None, True, _MON)
    assert u.wired and u.unread and u.sold is None
    bad = fts.read(pd.DataFrame({"x": [1]}), False, _MON)             # a journal that can't be parsed
    assert bad.wired and bad.unread
    assert fts.read(pd.DataFrame(), False, _MON).sold == {}            # an empty log is readable
    assert not fts.read(_sells(("AAA", 1.0, "2026-12-21T15:00:00+00:00")), False, "junk").wired


# -- wording -------------------------------------------------------------------------------------

def test_done_text_one_name_today_and_since_the_last_session():
    done = [{"kind": fts.KIND_DETERIORATION, "ticker": "AAA", "sold": 3.0, "pct": 25.0}]
    assert fts.done_text(done) == (
        "Deterioration trim: no further trim on AAA today: the 3 shares you sold today cover "
        "today's 25% trim. Hold the rest.")
    assert "since the last session" in fts.done_text(done, ros.SINCE_LAST_SESSION)
    one = [{"kind": fts.KIND_DETERIORATION, "ticker": "AAA", "sold": 1.0, "pct": 25.0}]
    assert "the 1 share you sold today covers today's 25% trim" in fts.done_text(one)


def test_done_text_unknown_count_and_several_names_and_other_sale():
    unk = [{"kind": fts.KIND_DETERIORATION, "ticker": "AAA", "sold": None, "pct": 25.0}]
    assert fts.done_text(unk) == (
        "Deterioration trim: no further trim on AAA today: you sold AAA today (the share count "
        "couldn't be read). Hold the rest.")
    two = [{"kind": fts.KIND_DETERIORATION, "ticker": "AAA", "sold": 3.0, "pct": 25.0},
           {"kind": fts.KIND_DETERIORATION, "ticker": "BBB", "sold": 2.0, "pct": 25.0}]
    t = fts.done_text(two, other_sale=["BBB"])
    assert t.count("Deterioration trim:") == 1
    assert "no further trim on AAA today" in t and "No further trim on BBB today" in t
    assert t.count("Hold the rest.") == 1
    assert "The other sale of BBB on today's Brief stands." in t


def test_done_text_two_names_capitalises_each_sentence_after_the_first():
    two = [{"kind": fts.KIND_DETERIORATION, "ticker": "AAA", "sold": 3.0, "pct": 25.0},
           {"kind": fts.KIND_DETERIORATION, "ticker": "BBB", "sold": None, "pct": 25.0}]
    assert fts.done_text(two) == (
        "Deterioration trim: no further trim on AAA today: the 3 shares you sold today cover "
        "today's 25% trim. Hold the rest. No further trim on BBB today: you sold BBB today "
        "(the share count couldn't be read). Hold the rest.")


# an unreadable share count says so; it never reads as a confirmed cover (reviewer BLOCKING 1)
def test_unknown_count_deterioration_line_today_says_it_could_not_be_read():
    done = [{"kind": fts.KIND_DETERIORATION, "ticker": "AAA", "sold": None, "pct": 25.0}]
    assert fts.done_text(done, ros.TODAY) == (
        "Deterioration trim: no further trim on AAA today: you sold AAA today (the share count "
        "couldn't be read). Hold the rest.")
    assert fts.hold_items(done, ros.TODAY)[0]["directive"].endswith(
        "(the share count couldn't be read). Hold the rest.")


def test_unknown_count_deterioration_line_since_the_last_session():
    done = [{"kind": fts.KIND_DETERIORATION, "ticker": "AAA", "sold": None, "pct": 25.0}]
    assert fts.done_text(done, ros.SINCE_LAST_SESSION) == (
        "Deterioration trim: no further trim on AAA: you sold AAA since the last session (the "
        "share count couldn't be read). Hold the rest.")


def test_unknown_count_line_still_swaps_the_hold_tail_for_another_sale():
    done = [{"kind": fts.KIND_DETERIORATION, "ticker": "AAA", "sold": None, "pct": 25.0}]
    t = fts.done_text(done, ros.TODAY, other_sale=["AAA"])
    assert t.endswith("(the share count couldn't be read). The other sale of AAA on today's "
                      "Brief stands.") and "Hold the rest." not in t


def test_unknown_count_profit_lock_why_today_and_since_the_last_session():
    assert fts.lock_done_text("AAA", None, 25.0, ros.TODAY) == (
        "You sold AAA today (the share count couldn't be read): no further profit-lock trim "
        "today; raise the stop on the rest.")
    assert fts.lock_done_text("AAA", None, 25.0, ros.SINCE_LAST_SESSION) == (
        "You sold AAA since the last session (the share count couldn't be read): no further "
        "profit-lock trim; raise the stop on the rest.")


def test_done_text_ignores_profit_lock_entries_and_is_none_when_empty():
    lock = [{"kind": fts.KIND_PROFIT_LOCK, "ticker": "AAA", "sold": 3.0, "pct": 25.0}]
    assert fts.done_text(lock) is None and fts.done_text([]) is None and fts.done_text(None) is None


def test_hold_items_one_per_name_both_kinds():
    done = [{"kind": fts.KIND_DETERIORATION, "ticker": "AAA", "sold": 3.0, "pct": 25.0},
            {"kind": fts.KIND_PROFIT_LOCK, "ticker": "AAA", "sold": 3.0, "pct": 25.0},
            {"kind": fts.KIND_PROFIT_LOCK, "ticker": "BBB", "sold": None, "pct": 25.0}]
    items = fts.hold_items(done)
    assert [i["ticker"] for i in items] == ["AAA", "BBB"]
    assert all(ros.is_hold_item(i) and i["kind"] == "fixed_trim_done" for i in items)
    assert items[1]["directive"].startswith("Profit-lock trim: no further trim on BBB today")
    for i in items:
        assert "$" not in i["directive"] and "**" not in i["directive"]


def test_done_tickers_three_states():
    done = [{"kind": fts.KIND_DETERIORATION, "ticker": "BBB", "sold": 3.0, "pct": 25.0},
            {"kind": fts.KIND_PROFIT_LOCK, "ticker": "AAA", "sold": 3.0, "pct": 25.0}]
    assert fts.done_tickers(_ctx({"AAA": 3.0}), done) == ["AAA", "BBB"]
    assert fts.done_tickers(_ctx({}), []) == []
    assert fts.done_tickers(_ctx(None, unread=True), []) is None
    assert fts.done_tickers(fts.Ctx(), []) is None


def test_the_hold_kind_is_one_constant_and_a_hold_is_no_active_reduce_call():
    assert fts.HOLD_KIND == ros.FIXED_TRIM_HOLD_KIND == "fixed_trim_done"
    item = fts.hold_items([{"kind": fts.KIND_DETERIORATION, "ticker": "AAA", "sold": 3.0, "pct": 25.0}])[0]
    assert ros.active_reduce_call({"AAA": item}, "AAA") is None
    active, done = ros.split_calls({"AAA": item, "BBB": {"ticker": "BBB", "kind": "stop_breach"}})
    assert list(active) == ["BBB"] and list(done) == ["AAA"]


def test_a_risk_off_hold_item_is_still_a_hold_item():
    assert ros.is_hold_item(ros.hold_items([{"ticker": "AAA", "sold": 1.0}])[0])
    assert not ros.is_hold_item({"kind": "stop_breach"}) and not ros.is_hold_item(None)


def test_new_lines_carry_no_dollar_or_bold_markup():
    texts = [
        fts.det_rest_directive("AAA", 2, 1.0, 25.0, ros.TODAY, "Down 5.0% from its peak."),
        fts.det_rest_directive("AAA", 2, 1.0, 25.0, ros.SINCE_LAST_SESSION, "tail"),
        fts.lock_rest_text("AAA", 1, 1.0, 25.0, ros.TODAY),
        fts.lock_done_text("AAA", 3.0, 25.0, ros.TODAY), fts.lock_done_text("AAA", None, 25.0, ros.TODAY),
        fts.unread_rider("AAA"),
    ]
    for t in texts:
        assert "$" not in t.replace("$P", "") and "**" not in t


# -- the Brief: wiring the lead's file does not cover --------------------------------------------

def _det(shares, tier="TRIM"):
    return {"tier": tier, "ticker": "AAA", "shares": shares, "dd_from_peak_pct": -12.0,
            "peak": 120.0, "trend_ma": 50, "below_ma_count": 3, "rel_strength": -2.0,
            "trim_floor": 10.0, "exit_floor": 20.0, "pnl_pct": 5.0, "weight_pct": 5.0,
            "price": 100.0}


def _brief(port, dets, **kw):
    with patch("stock_analyzer.daily_briefing.deterioration_signals", return_value=dets):
        return db.build_daily_briefing(
            port_df=port, alert_list=[], risk_recs=[], news_items=[], macro_events=[],
            held_data=kw.pop("held_data", {}), scanner_results=None, portfolio_value=100_000.0,
            today=_MON, market_context={"tone": "bull"}, now_et=_MON_NIGHT, **kw)


def _breach_port(held=9.0):
    return make_port_df([{"ticker": "AAA", "weight": 5.0, "shares": held, "pnl_pct": 5.0,
                          "gap_to_stop": -1.0}, {"ticker": "ZZZ", "weight": 5.0, "shares": 10}])


def _alt_acts(res):
    return [(c["kind"], c.get("trim_shares")) for c in res["breach_alternates"]["AAA"]["act"]]


def test_the_breach_alternate_pass_keeps_a_done_deterioration_name_done():
    res = _brief(_breach_port(), [_det(9.0)], trades_df=_sells(("AAA", 3.0, "2026-12-21T19:05:00+00:00")))
    assert _alt_acts(res) == []                                   # restored lists: nothing to trim again
    assert res["fixed_trim_done"] is None                          # the main pass built no trim card
    assert res["fixed_trim_done_tickers"] == []                    # the alternate pass recorded nothing


def test_the_breach_alternate_pass_nets_the_rest_too():
    res = _brief(_breach_port(), [_det(9.0)], trades_df=_sells(("AAA", 1.0, "2026-12-21T19:05:00+00:00")))
    assert _alt_acts(res) == [("deterioration_trim", 1)]          # base 10, 25% = 2, 1 left
    res = _brief(_breach_port(), [_det(9.0)], trades_df=_sells())
    assert _alt_acts(res) == [("deterioration_trim", 2)]          # no sale: as built


def test_a_conditional_stop_on_a_done_deterioration_name_keeps_its_own_card():
    port = _cond_port(105.0)
    det = [_cond_det("TRIM", shares=9)]
    # fresh: the deterioration TRIM owns the name and carries the stop's sentence
    fresh = db._act_today(port, [], [], [], [], _COND_TODAY, deterioration=det, now_et=MON_10)
    assert [c["kind"] for c in fresh if c["ticker"] == "AAA" and c["kind"] != "risk"] == [
        "deterioration_trim"]
    # done: no trim card, so the watch-the-close stop keeps its own card
    ctx = _ctx({"AAA": 3.0})
    items = db._act_today(port, [], [], [], [], _COND_TODAY, deterioration=det, now_et=MON_10,
                          fixed_trim=ctx)
    assert [c["kind"] for c in items if c["ticker"] == "AAA" and c["kind"] != "risk"] == [
        "stop_breach"]
    assert [d["ticker"] for d in ctx.done] == ["AAA"]


def test_a_done_name_joins_the_sold_set_that_blocks_a_buy():
    seen = {}

    def _spy(*a, **kw):
        seen["sold_today"] = kw.get("sold_today")
        return {"tone": "bull", "new_picks": [], "adds": []}
    port = make_port_df([{"ticker": "AAA", "weight": 5.0, "shares": 9.0, "pnl_pct": 5.0},
                         {"ticker": "ZZZ", "weight": 5.0, "shares": 10}])
    with patch("stock_analyzer.daily_briefing._grow_today", side_effect=_spy):
        _brief(port, [_det(9.0)], trades_df=_sells(("AAA", 3.0, "2026-12-21T19:05:00+00:00")))
    assert "AAA" in seen["sold_today"]


def test_a_failure_in_the_netting_keeps_the_cards_with_the_rider_and_reads_no_done_names():
    port = make_port_df([{"ticker": "AAA", "weight": 5.0, "shares": 9.0, "pnl_pct": 5.0},
                         {"ticker": "ZZZ", "weight": 5.0, "shares": 10}])
    real = db._act_today
    calls = []

    def _first_raises(*a, **kw):
        calls.append(kw.get("fixed_trim"))
        if len(calls) == 1:
            raise RuntimeError("boom")
        return real(*a, **kw)
    with patch("stock_analyzer.daily_briefing._act_today", side_effect=_first_raises):
        res = _brief(port, [_det(9.0)], trades_df=_sells(("AAA", 3.0, "2026-12-21T19:05:00+00:00")))
    assert len(calls) == 2 and calls[1].unread and calls[1].wired       # the fallback ctx
    cards = [i for i in res["act_today"] if i.get("kind") == "deterioration_trim"]
    assert len(cards) == 1 and cards[0]["trim_shares"] == 2              # unnetted size, kept
    assert fts.unread_rider("AAA") in cards[0]["directive"]              # "if you already sold ..."
    assert res["fixed_trim_done"] is None and res["fixed_trim_hold_items"] == []
    assert res["fixed_trim_done_tickers"] is None


def test_a_failed_read_of_the_ctx_falls_back_to_the_unwired_cards():
    port = make_port_df([{"ticker": "AAA", "weight": 5.0, "shares": 9.0, "pnl_pct": 5.0},
                         {"ticker": "ZZZ", "weight": 5.0, "shares": 10}])
    real = db._act_today
    n = []

    def _first_raises(*a, **kw):
        n.append(1)
        if len(n) == 1:
            raise RuntimeError("boom")
        return real(*a, **kw)
    with patch("stock_analyzer.daily_briefing._act_today", side_effect=_first_raises), \
         patch.object(fts, "read", return_value=fts.Ctx()):
        res = _brief(port, [_det(9.0)], trades_df=_sells(("AAA", 3.0, "2026-12-21T19:05:00+00:00")))
    cards = [i for i in res["act_today"] if i.get("kind") == "deterioration_trim"]
    assert len(cards) == 1 and fts.unread_rider("AAA") not in cards[0]["directive"]
    assert res["fixed_trim_done_tickers"] is None


def test_a_second_failure_falls_back_to_the_unwired_cards_so_the_brief_still_builds():
    # Lead fix after Opus round 1: the rider attempt runs this module's code too, so a fault
    # there must still end on the cards exactly as built before this module, not a raised Brief.
    port = make_port_df([{"ticker": "AAA", "weight": 5.0, "shares": 9.0, "pnl_pct": 5.0},
                         {"ticker": "ZZZ", "weight": 5.0, "shares": 10}])
    real = db._act_today
    calls = []

    def _two_raise(*a, **kw):
        calls.append(kw.get("fixed_trim"))
        if len(calls) <= 2:
            raise RuntimeError("boom")
        return real(*a, **kw)
    with patch("stock_analyzer.daily_briefing._act_today", side_effect=_two_raise):
        res = _brief(port, [_det(9.0)], trades_df=_sells(("AAA", 3.0, "2026-12-21T19:05:00+00:00")))
    assert len(calls) == 3 and calls[1].unread and not calls[2].wired
    cards = [i for i in res["act_today"] if i.get("kind") == "deterioration_trim"]
    assert len(cards) == 1 and cards[0]["trim_shares"] == 2
    assert res["fixed_trim_done_tickers"] is None


def test_a_failure_on_every_attempt_raises_as_before():
    port = make_port_df([{"ticker": "AAA", "weight": 5.0, "shares": 9.0, "pnl_pct": 5.0}])
    calls = []

    def _always(*a, **kw):
        calls.append(1)
        raise RuntimeError("boom")
    with patch("stock_analyzer.daily_briefing._act_today", side_effect=_always):
        with pytest.raises(RuntimeError):
            _brief(port, [_det(9.0)], trades_df=_sells(("AAA", 3.0, "2026-12-21T19:05:00+00:00")))
    assert len(calls) == 3


def test_the_breach_alternate_review_list_also_runs_keep_riders():
    assert "review_alt = fixed_trim_session.keep_riders(review_alt)" in inspect.getsource(
        db._breach_alternate_pass)


# -- grow_dropoff: a hold entry of either kind reads as a done trim, not a reduce call -------------

def test_grow_dropoff_words_a_fixed_trim_hold_entry_as_a_done_trim():
    from stock_analyzer import grow_dropoff
    surfaced = [{"ticker": "AAA", "first_seen_at": "2026-12-22T14:00:00+00:00",
                 "composite_at_surface": 80.0}]
    hold = fts.hold_items([{"kind": fts.KIND_DETERIORATION, "ticker": "AAA", "sold": 3.0,
                            "pct": 25.0}])
    calls = ros.merge_reduce_calls({}, hold)
    out = {d["ticker"]: d for d in grow_dropoff.derive_dropoffs(surfaced, set(), {}, calls, set())}
    assert out["AAA"]["reason_code"] == "reduce_call"
    assert out["AAA"]["reason_text"] == ("the trim on AAA is done and the rest is held, so there "
                                         "is no add today")


# -- U6 / fold texts ------------------------------------------------------------------------------

def test_fold_tail_texts_are_byte_identical_without_the_carriers():
    lock = {"reason_key": "lock", "trim_shares": 2}
    floor = {"reason_key": "deterioration_floor", "trim_shares": 2}
    assert act_trim_fold._directive_tail(lock) == (
        " At minimum, sell 25% of the position (2 shares) to lock part of the gain.")
    assert act_trim_fold._directive_tail(floor) == (
        " At minimum, trim about 25% of the position (2 shares) into the weakness.")
    assert act_trim_fold._cover_text(lock) == "the profit-lock trim of 25% of the position (2 shares)"
    assert act_trim_fold._cover_text(floor) == "the deterioration trim floor (2 shares)"


def test_fold_tail_texts_for_the_rest_of_a_trim():
    lock = {"reason_key": "lock", "trim_shares": 1, "_rest": 1.0, "_rest_when": ros.TODAY}
    floor = {"reason_key": "deterioration_floor", "trim_shares": 2, "_fold_rest_sold": 1.0,
             "_fold_rest_when": ros.TODAY}
    assert act_trim_fold._directive_tail(lock) == (
        " At minimum, sell 1 more share (the rest of today's 25% profit-lock trim) to lock part "
        "of the gain.")
    assert act_trim_fold._directive_tail(floor) == (
        " At minimum, trim 2 more shares (the rest of today's 25% deterioration trim) into the "
        "weakness.")
    assert act_trim_fold._cover_text(lock) == "the rest of today's 25% profit-lock trim (1 share)"
    assert act_trim_fold._cover_text(floor) == "the rest of today's 25% deterioration trim (2 shares)"
    since = dict(floor, _fold_rest_when=ros.SINCE_LAST_SESSION)
    assert "the rest of the 25% deterioration trim" in act_trim_fold._directive_tail(since)


def test_fold_candidate_reads_the_lock_rest_carriers_from_the_card():
    item = {"action": {"type": "TRIM_AND_TIGHTEN", "trim_shares": 1, "trim_dollars": 100.0},
            "weight": 5.0, "_u6_lock_rest": 1.0, "_u6_lock_rest_when": ros.TODAY}
    c = act_trim_fold._candidate_from_item(item)
    assert c["_rest"] == 1.0 and c["_rest_when"] == ros.TODAY


def _lock_loser(rest=None):
    return {
        "ticker": "AAA", "icon": "📍", "headline": "h", "why": "w", "trigger": "t",
        "action": {"type": "TRIM_AND_TIGHTEN", "trim_shares": 1, "trim_dollars": 100.0,
                   "trim_pct": 11.1, "new_stop": 98.0},
        "_u6_tighten": {"new_stop": 98.0, "why": "stop only"},
        **({"_u6_lock_rest": 1.0, "_u6_lock_rest_when": ros.TODAY} if rest else {}),
    }


def _earn_winner():
    return {
        "ticker": "AAA", "icon": "📅", "headline": "earnings", "why": "base", "trigger": "t",
        "action": {"type": "TRIM_TO_TARGET", "reason_key": "earnings", "trim_shares": 5,
                   "trim_dollars": 500.0, "from_weight": 12.0, "target_weight": 10.0},
        "_u6_trigger_trimmed": "covered", "_u6_trigger_trimmed_no_reentry": "covered",
    }


def test_u6_lock_loser_text_says_the_rest_only_for_a_rest_card():
    out = brief_trim_merge.one_trim_per_name([_earn_winner(), _lock_loser(rest=True)])
    assert "the rest of today's 25% profit-lock trim (1 share)" in out[0]["why"]
    assert "the profit-lock trim of 25% of the position" not in out[0]["why"]
    plain = brief_trim_merge.one_trim_per_name([_earn_winner(), _lock_loser(rest=False)])
    assert "the profit-lock trim of 25% of the position (1 share)" in plain[0]["why"]


# -- the UNREAD rider survives a fold --------------------------------------------------------------

def test_keep_riders_re_appends_a_lost_rider_and_leaves_the_rest_alone():
    rider = fts.unread_rider("AAA")
    act = {"kind": "deterioration_trim", "ticker": "AAA", "directive": "d", "reason": "d w",
           fts.RIDER_KEY: rider}
    out = fts.keep_riders([act, {"kind": "x", "directive": "y"}])
    assert out[0]["directive"].endswith(rider) and rider in out[0]["reason"]
    assert out[1] == {"kind": "x", "directive": "y"}
    assert "directive" in act and act["directive"] == "d"                       # input untouched
    kept = {"directive": f"d {rider}", fts.RIDER_KEY: rider}
    assert fts.keep_riders([kept])[0] is kept                                  # same object: nothing lost
    stop_only = {"action": {"type": "TIGHTEN_ONLY"}, "why": "w", fts.RIDER_KEY: rider}
    assert fts.keep_riders([stop_only])[0] is stop_only                        # no live trim, no rider
    assert fts.keep_riders(None) == [] and fts.keep_riders(["junk", None]) == ["junk", None]


def test_an_unread_rider_survives_a_fold_in_the_brief():
    # deterioration says 9 shares (trim 2); the book row holds 20 (profit-lock trim 5): the lock
    # trim is larger, so the fold grows the deterioration card from its size-free directive text.
    price, gap = 100.0, 2.0
    stop = price * (1 - gap / 100)
    new_stop = stop + price * (STOP_RAISE_MIN_STEP_PCT + 0.5) / 100
    atr = (price - new_stop) / STOP_TIGHTEN_ATR_MULT
    port = make_port_df([{"ticker": "AAA", "weight": 5.0, "price": price, "stop": stop,
                          "gap_to_stop": gap, "shares": 20, "pnl_pct": STOP_PROFIT_LOCK_PNL_PCT + 5}])
    res = _brief(port, [_det(9.0)], held_data={"AAA": {"atr": atr}}, trades_df=None, trades_unread=True)
    card = [i for i in res["act_today"] if i.get("kind") == "deterioration_trim"][0]
    assert card["min_trim"]["trim_shares"] == 5                                # the fold ran
    assert fts.unread_rider("AAA") in card["directive"]                        # and kept the rider


# -- cron parity -----------------------------------------------------------------------------------

def test_the_cron_hands_the_journal_and_the_unread_flag_to_the_same_brief(monkeypatch):
    monkeypatch.setattr(hae.group_cap_surfaces, "read_for_ctx",
                        lambda ctx, today: {"state": "not_applicable"})
    trades = _sells(("AAA", 3.0, "2026-12-21T19:05:00+00:00"))
    ctx = {"ok": True, "errors": [], "trades_read": True, "trades_df": trades,
           "port_df": pd.DataFrame({"Ticker": ["AAA"], "Market Value": [1000.0]}),
           "held_data": {"AAA": {}}, "fragility": None, "spy_6mo": None, "spy_1y": None,
           "vix": None, "holdings_df": pd.DataFrame({"Ticker": ["AAA"]})}
    brief = {"grow_today": {"tone": "bull", "new_picks": [], "sp500_pct": 0.5,
                            "sector_blocked_picks": [], "macro_blocked_picks": [],
                            "composite_skipped": [], "composite_unavailable": []}}
    mock_bdb = MagicMock(return_value=brief)
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.data.fetch_market_indices",
               return_value=[{"short": "S&P 500", "change_pct": 0.5},
                             {"short": "NASDAQ", "change_pct": 0.5}]), \
         patch("stock_analyzer.headless_alert_engine.load_bundle", return_value={}), \
         patch("stock_analyzer.data.curate_news_items", return_value=[]), \
         patch("stock_analyzer.macro_calendar.build_macro_calendar", return_value=[]), \
         patch("stock_analyzer.headless_alert_engine.build_daily_briefing", mock_bdb):
        hae.compute_morning_picks(_MON, scanner_results=pd.DataFrame({"Ticker": ["NVDA"]}))
    kw = mock_bdb.call_args.kwargs
    assert kw["trades_df"] is trades and kw["trades_unread"] is False
    # the same inputs, through the real Brief: the same netting the app shows
    port = make_port_df([{"ticker": "AAA", "weight": 5.0, "shares": 9.0, "pnl_pct": 5.0},
                         {"ticker": "ZZZ", "weight": 5.0, "shares": 10}])
    res = _brief(port, [_det(9.0)], trades_df=kw["trades_df"], trades_unread=kw["trades_unread"])
    assert [i for i in res["act_today"] if i.get("kind") == "deterioration_trim"] == []
    assert res["fixed_trim_done_tickers"] == ["AAA"]
    src = inspect.getsource(hae.compute_morning_picks)
    assert 'trades_df=ctx.get("trades_df")' in src
    assert 'trades_unread=(ctx.get("trades_read") is False)' in src


# -- the earnings pin ----------------------------------------------------------------------------

def test_the_earnings_weak_reduce_cannot_fire_on_a_consistent_row():
    # `scoring.recommendation` labels any score under COMPOSITE_HOLD Sell / Strong Sell, and the EXIT
    # branch returns before the weak-fundamentals REDUCE is reached (register row
    # EarningsWeakReduceUnreachable): a consistent row gets the Sell branch, never that REDUCE.
    # Re-pinned (SellSignalEitherOr): that branch is now ACT_TODAY (the Playbook relays 🏠 Act Today).
    score = float(COMPOSITE_HOLD) - 0.5
    while score >= 0:
        signal = scoring.recommendation(score)["label"]
        assert "Sell" in signal
        action, _prio, detail, _lens = earnings_advisor._recommend_core(
            days=3, score=score, weight=20.0, pnl_pct=0.0, gap_to_stop=None, net_rev=None,
            signal=signal, shares=100.0, market_value=10_000.0, est_move=8.0)
        assert action == "ACT_TODAY" and detail == ""
        score -= 4.0

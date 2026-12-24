"""LeverageLimits B-core, tests FIRST (docs/plans/leverage-limits-b-core-spec.md section F).

This file covers the PURE layer: `leverage_limits` (apply / after_buy / shown_text /
reason_text), `daily_budget.allocate` with the leverage room, the one-voice wording in
`hold_reasons` / `leverage_decision_text` / `budget_view`, the fences and the retirement.
The flow-level items (a trade logged today, late logs, the cron's pass 2, the broker source,
app / cron parity, version pins, Research / Analysis) are in tests/test_leverage_limits_flow.py.

Scenario numbers (every expectation below derives from them):
  basis $10,000 -> limit L = 2.25 -> L x basis = $22,500; the daily budget is 40% = $4,000.
  room = 22,500 - gross; the limit is INCLUSIVE (room <= 0 is "called").

Rule 1 of this pass: the new module is never imported at module top, so a missing
`stock_analyzer.leverage_limits` fails each test for ITS OWN reason, not the whole file.
"""
import ast
import datetime
import html as _html
import importlib
import importlib.util
import itertools
import math
import random
import re
import sys
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import budget_room
from stock_analyzer import budget_view as bv
from stock_analyzer import constants
from stock_analyzer import daily_budget as dbud
from stock_analyzer import effective_capital as ec
from stock_analyzer import entry_day_view as edv
from stock_analyzer import hold_reasons as hr
from stock_analyzer import leverage_decision_text as ldt
from stock_analyzer import notify

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent

L = 2.25                      # the owner's limit (2026-12-21), asserted as a literal
BASIS = 10000.0               # -> L x basis = 22,500
DAY_BUDGET = 4000.0           # 40% of the basis
TAIL = " No trim for leverage today."
TODAY_ISO = "2026-12-23"
JB = "your journal's holdings ÷ net capital"      # basis text kept from the old module
RB = "Robinhood's positions ÷ net capital"
BANNED = ("awareness", "buy calls still show", "until leverage limits are set",
          "resets tomorrow")


def _ll():
    """The new module, imported at call time (rule 1)."""
    return importlib.import_module("stock_analyzer.leverage_limits")


# ------------------------------------------------------------------ helpers
def _ok(basis, source="journal", adj=None, **extra):
    d = {"state": "ok", "basis": basis, "reason": None, "lag_adjustment": 0.0,
         "lag_uncertain": 0.0, "lag_uncertain_tickers": [], "source": source,
         "gap": 0.0, "checked": adj is not None, "journal_net": basis,
         "frame_state": "ok" if adj is not None else None, "frame_adjust": adj}
    d.update(extra)
    return d


def _sz(shares, price):
    return {"shares": shares, "total_cost": round(shares * price, 2),
            "port_pct": 10.0, "capital_pct": 20.0, "risk_budget": 100.0,
            "ceiling_capped": False, "uncapped_shares": shares,
            "stop": price * 0.9, "portfolio_value": 20000.0, "sizing_version": 3}


def _c(tk, comp, shares, price, etf=False, mom=50.0):
    return {"ticker": tk, "composite": comp, "momentum": mom, "is_etf": etf,
            "price": price, "sizing": _sz(shares, price)}


def _basis_at(gross, basis=BASIS):
    """The journal basis through the new `leverage_limits.apply` (spec: allocate is fed apply's
    output)."""
    return _ll().apply(_ok(basis), gross)


def _alloc(gross, cands, logged=None, allocs=None, committed=None, basis=BASIS):
    b = _basis_at(gross, basis)
    kw = {} if committed is None else {"committed": committed}
    return dbud.allocate(b, {} if logged is None else logged,
                         {} if allocs is None else allocs, cands, **kw)


def _lev_basis(room, basis=BASIS, limit=L):
    """A hand-built ok basis carrying the two fields `allocate` reads (used where the test is
    about allocate alone and must fail at HEAD on its own assertion)."""
    return {"state": "ok", "basis": basis, "reason": None, "lag_adjustment": 0.0,
            "leverage_room": room, "leverage_max": limit}


# ===================================================== 1. the limit boundary (inclusive)
def test_the_constant_is_the_owners_2_25():
    assert getattr(constants, "LEVERAGE_LIMIT_X", None) == 2.25


@pytest.mark.parametrize("gross, state, room, over", [
    (22500.0, "called", 0.0, 0.0),        # exactly L x basis: room 0 -> called (inclusive)
    (22600.0, "called", 0.0, 100.0),      # 100 over
    (22499.99, "ok", 0.01, 0.0),          # a cent under: still sized, room 0.01
])
def test_apply_boundary_is_inclusive(gross, state, room, over):
    out = _ll().apply(_ok(BASIS), gross)
    assert out["state"] == state
    assert out["leverage_room"] == pytest.approx(room, abs=1e-6)
    assert out["over_dollars"] == pytest.approx(over, abs=1e-6)
    assert out["leverage_max"] == 2.25
    assert out["leverage_gross"] == pytest.approx(gross)
    assert out["leverage"] == pytest.approx(gross / BASIS)
    if state == "called":
        assert out["called_by"] == "leverage"
        # 22,500 / 10,000 = 2.25 exactly; 22,600 / 10,000 = 2.26
        shown = "2.25" if gross == 22500.0 else "2.26"
        assert out["reason"] == (f"account leverage is {shown}× ({JB}), "
                                 "at or above your 2.25× limit")
    else:
        assert out.get("called_by") is None


def test_apply_ok_result_keeps_the_basis_and_never_mutates_its_input():
    res = _ok(BASIS)
    snap = dict(res)
    out = _ll().apply(res, 20000.0)
    assert res == snap and out is not res
    assert out["state"] == "ok" and out["basis"] == BASIS
    assert out["leverage_room"] == pytest.approx(2500.0)       # 22,500 - 20,000


@pytest.mark.parametrize("res", [
    {"state": "unknown", "basis": None, "reason": "no cash record"},
    {"state": "called", "basis": -50.0, "reason": dbud.CALLED_REASON},
])
def test_only_an_ok_basis_is_examined(res):
    ll = _ll()
    for gross in (20000.0, None, 5.0):
        assert ll.apply(res, gross) == res
    assert ll.apply(res, 20000.0) is not res


def test_apply_never_raises_and_a_failure_on_an_ok_input_reads_unknown():
    ll = _ll()
    for bad in (None, 5, "x", [], {"state": "ok"}, {"state": "ok", "basis": "x"},
                {"state": "ok", "basis": object()}):
        for g in (None, "x", 10.0, object()):
            ll.apply(bad, g)
    assert ll.apply(None, 10000.0) == {}
    assert ll.apply(_ok(object()), 5000.0)["state"] == "unknown"


def test_allocate_at_room_point_01_sizes_nothing_and_names_leverage():
    # gross 22,499.99 -> room 0.01 < one $100 share
    res = _alloc(22499.99, [_c("AAA", 80, 4, 100.0)])
    e = res["per_ticker"]["AAA"]
    assert e["status"] == dbud.BUDGET_EXHAUSTED
    assert e["exhausted_by"] == "leverage_room"
    assert e["leverage_max"] == 2.25


def test_allocate_room_100_cut_to_exactly_the_floor_is_a_partial_cut_by_leverage():
    # gross 22,400 -> room 100 -> 1 share. f255 = 4: 1/4 = 25% = the floor, INCLUSIVE -> partial.
    res = _alloc(22400.0, [_c("AAA", 80, 4, 100.0)])
    e = res["per_ticker"]["AAA"]
    assert e["status"] == dbud.BUDGET_PARTIAL and e["shares"] == 1
    assert e["uncapped_shares"] == 4
    assert e["cut_by"] == "leverage" and e["leverage_max"] == 2.25


def test_allocate_room_100_under_the_floor_is_leverage_floor_and_spends_nothing():
    # f255 = 5: 1/5 = 20% < the 25% floor -> exhausted_by leverage_floor, floor_shares 1
    res = _alloc(22400.0, [_c("AAA", 80, 5, 100.0), _c("BBB", 70, 1, 100.0)])
    e = res["per_ticker"]["AAA"]
    assert e["status"] == dbud.BUDGET_EXHAUSTED
    assert e["exhausted_by"] == "leverage_floor" and e["floor_shares"] == 1
    assert e["uncapped_shares"] == 5 and e["leverage_max"] == 2.25
    # the floor spent nothing: the whole $100 of room passes to the next name
    assert res["per_ticker"]["BBB"]["status"] == dbud.SIZED
    assert res["per_ticker"]["BBB"]["shares"] == 1


def test_allocate_room_99_99_is_under_one_share():
    # gross 22,400.01 -> room 99.99 < $100
    res = _alloc(22400.01, [_c("AAA", 80, 4, 100.0)])
    e = res["per_ticker"]["AAA"]
    assert e["status"] == dbud.BUDGET_EXHAUSTED and e["exhausted_by"] == "leverage_room"


def test_allocate_reports_the_rooms_it_used():
    res = _alloc(20000.0, [_c("AAA", 80, 5, 100.0)])           # room 2,500; a $500 size
    assert res["state"] == "ok"
    assert res["leverage_room"] == pytest.approx(2500.0)
    assert res["leverage_left"] == pytest.approx(2000.0)
    assert res["left"] == pytest.approx(3500.0)                # the day budget keeps its meaning
    called = _alloc(22500.0, [_c("AAA", 80, 5, 100.0)])
    assert called["state"] == "called" and called["leverage_left"] == 0.0
    unknown = dbud.allocate({"state": "unknown", "basis": None, "reason": "no cash record"},
                            {}, {}, [_c("AAA", 80, 5, 100.0)])
    assert "leverage_left" in unknown and unknown["leverage_left"] is None


@pytest.mark.parametrize("lev, limit, held, expect", [
    (2.2496, 2.25, False, "2.2496"),   # rounds to 2.25 at 2 decimals: never printed as the limit
    (2.2496, 2.25, None, "2.2496"),    # held=None means x >= limit: 2.2496 is not held
    (2.25, 2.25, True, "2.25"),
    (2.24, 2.25, None, "2.24"),
    (2.5, 2.25, True, "2.50"),
])
def test_shown_text_exact(lev, limit, held, expect):
    assert _ll().shown_text(lev, limit, held=held) == expect


def test_shown_text_a_held_figure_never_prints_below_the_limit():
    ll = _ll()
    t = ll.shown_text(2.2499999, 2.25, held=True)
    assert float(t) >= 2.25
    assert float(ll.shown_text(2.2499999, 2.25, held=False)) < 2.25
    assert float(ll.shown_text(2.25, 2.25, held=None)) >= 2.25


def test_shown_text_reads_the_constant_when_no_limit_is_given():
    assert _ll().shown_text(2.2496, held=False) == "2.2496"


def test_limit_text():
    ll = _ll()
    assert ll.limit_text() == "2.25" and ll.limit_text(2.25) == "2.25"
    assert ll.limit_text(2.5) == "2.5" and ll.limit_text(3.0) == "3.0"


def test_reason_text_exact():
    assert _ll().reason_text(2.5, "journal") == (
        f"account leverage is 2.50× ({JB}), at or above your 2.25× limit")
    assert _ll().reason_text(2.5, "broker") == (
        f"account leverage is 2.50× ({RB}), at or above your 2.25× limit")


def test_after_buy():
    ll = _ll()
    b = ll.apply(_ok(BASIS), 20000.0)                          # room 2,500
    under = ll.after_buy(b, 2000.0)                            # 22,000 < 22,500
    assert under["leverage"] == pytest.approx(2.2) and under["at_limit"] is False
    assert under["limit"] == 2.25 and under["source"] == "journal"
    assert ll.after_buy(b, 2500.0)["at_limit"] is True         # 22,500 >= 22,500
    assert ll.after_buy(b, 0.0)["at_limit"] is False
    # None unless an ok basis with a finite gross and a finite non-negative amount
    assert ll.after_buy(ll.apply(_ok(BASIS), 22500.0), 100.0) is None      # called
    assert ll.after_buy({"state": "ok", "basis": BASIS}, 100.0) is None    # no gross
    for bad in (-1.0, float("nan"), None, "x"):
        assert ll.after_buy(b, bad) is None


# ===================================================== 2. property: neither room is ever broken
def test_property_no_size_set_breaks_the_leverage_room_or_the_day_budget():
    ll = _ll()
    rng = random.Random(20261223)
    pool = [f"T{i}" for i in range(10)]
    n_ok = n_called = 0
    for _case in range(400):
        basis = rng.uniform(2000.0, 60000.0)
        gross = basis * rng.uniform(0.3, 2.4)                  # ~7% land at or above 2.25
        b = ll.apply(_ok(basis), gross)
        prices = {tk: rng.choice([7.5, 33.0, 100.0, 250.0, 480.0]) for tk in pool}
        cands = []
        for tk in rng.sample(pool, rng.randint(1, 8)):
            if rng.random() < 0.15:
                cands.append({"ticker": tk, "composite": None, "momentum": None,
                              "is_etf": False, "price": prices[tk], "sizing": {}})
            else:
                cands.append(_c(tk, rng.uniform(40, 95), rng.randint(1, 60), prices[tk],
                                etf=rng.random() < 0.2))
        if b["state"] != "ok":
            n_called += 1
            res = dbud.allocate(b, {}, {}, cands)
            assert res["state"] == "called"
            assert all(e["status"] in (dbud.PASSTHROUGH, dbud.BUDGET_EXHAUSTED)
                       for e in res["per_ticker"].values())
            continue
        n_ok += 1
        room = b["leverage_room"]
        logged = {tk: round(rng.uniform(50.0, 0.2 * basis), 2)
                  for tk in rng.sample(pool, rng.randint(0, 3))}
        committed = rng.uniform(0.0, 0.2 * room) if rng.random() < 0.5 else 0.0
        remaining = room - committed
        allocs = {}
        for tk in rng.sample(pool, rng.randint(0, 3)):
            sh = rng.randint(1, 20)
            usd = sh * prices[tk]
            if tk not in logged:
                if usd > remaining:
                    continue                                   # keep the inputs feasible
                remaining -= usd
            allocs[tk] = {"shares": sh, "dollars": usd}        # a logged ticker's is ignored
        res = dbud.allocate(b, logged, allocs, cands, committed=committed)
        assert res["state"] == "ok"
        spent = 0.0
        px = {c["ticker"]: c["price"] for c in cands}
        for tk, e in res["per_ticker"].items():
            if e["status"] in (dbud.SIZED, dbud.BUDGET_PARTIAL):
                assert 1 <= e["shares"] <= e["uncapped_shares"]
                spent += e["shares"] * px[tk]
        assert res["used_list"] == pytest.approx(spent)
        # the leverage room: gross + what is allocated + committed + this list <= L x basis
        assert (b["leverage_gross"] + res["used_allocated"] + committed + res["used_list"]
                <= 2.25 * basis + 1e-6)
        # the day budget: logged + allocated + this list <= the budget (or what was already over)
        assert (res["used_logged"] + res["used_allocated"] + res["used_list"]
                <= max(res["budget"], res["used_logged"] + res["used_allocated"]) + 1e-6)
        assert res["leverage_left"] >= 0.0 and res["left"] >= 0.0
    assert n_ok > 250 and n_called > 5


# ===================================================== 5. allocations
def test_an_unlogged_allocation_consumes_leverage_room():
    allocs = {"X": {"shares": 10, "dollars": 1000.0}}
    # gross 20,000 -> room 2,500; the emailed $1,000 leaves 1,500 (day: 4,000 - 1,000 = 3,000)
    none = _alloc(20000.0, [], allocs=allocs)
    assert none["leverage_room"] == pytest.approx(2500.0)
    assert none["leverage_left"] == pytest.approx(1500.0)
    assert none["used_allocated"] == pytest.approx(1000.0)
    res = _alloc(20000.0, [_c("Y", 80, 20, 100.0)], allocs=allocs)
    y = res["per_ticker"]["Y"]
    # Y wants $2,000: only 1,500 of leverage room -> 15 shares (>= the floor), cut by leverage
    assert y["status"] == dbud.BUDGET_PARTIAL and y["shares"] == 15
    assert y["cut_by"] == "leverage"
    assert res["leverage_left"] == pytest.approx(0.0)


def test_once_logged_an_allocation_counts_through_gross_only():
    # X's $1,000 BUY is logged: gross already holds it (21,000 -> room 1,500) and the allocation
    # is replaced by the logged buy, so nothing is subtracted a second time.
    allocs = {"X": {"shares": 10, "dollars": 1000.0}}
    none = _alloc(21000.0, [], logged={"X": 1000.0}, allocs=allocs)
    assert none["used_allocated"] == 0.0
    assert none["leverage_left"] == pytest.approx(1500.0)
    res = _alloc(21000.0, [_c("Y", 80, 20, 100.0)], logged={"X": 1000.0}, allocs=allocs)
    y = res["per_ticker"]["Y"]
    assert y["shares"] == 15 and y["cut_by"] == "leverage"     # same answer as unlogged above


def test_a_released_allocation_consumes_no_leverage_room():
    allocs = {"X": {"shares": 10, "dollars": 1000.0,
                    "released_at": "2026-12-23T14:50:00+00:00"}}
    res = _alloc(20000.0, [], allocs=allocs)
    assert res["used_allocated"] == 0.0
    assert res["leverage_left"] == pytest.approx(2500.0)


def test_a_reserved_allocation_bigger_than_the_leverage_left_stays_full_size():
    # gross 21,500 -> room 1,000; X is emailed 20 sh / $2,000 (reserved, never re-cut)
    allocs = {"X": {"shares": 20, "dollars": 2000.0}}
    res = _alloc(21500.0, [_c("X", 80, 20, 100.0), _c("Y", 70, 5, 100.0)], allocs=allocs)
    x, y = res["per_ticker"]["X"], res["per_ticker"]["Y"]
    assert x["status"] == dbud.BUDGET_RESERVED and x["shares"] == 20
    assert x["dollars"] == pytest.approx(2000.0)
    # the leverage room is spent (floored at 0): nothing is left for the rest (day left: 2,000)
    assert res["leverage_left"] == 0.0
    assert y["status"] == dbud.BUDGET_EXHAUSTED and y["exhausted_by"] == "leverage_room"


def test_at_the_limit_a_reserved_size_is_withdrawn():
    allocs = {"X": {"shares": 20, "dollars": 2000.0}}
    res = _alloc(22500.0, [_c("X", 80, 20, 100.0)], allocs=allocs)
    assert res["state"] == "called"
    x = res["per_ticker"]["X"]
    assert x["status"] == dbud.BUDGET_EXHAUSTED and x["called_by"] == "leverage"


# ===================================================== 9. unread leverage sizes nothing
@pytest.mark.parametrize("gross", [None, 0.0, float("nan"), "n/a", -5.0])
def test_apply_with_a_gross_that_cannot_be_read_is_unknown(gross):
    out = _ll().apply(_ok(BASIS), gross)
    assert out["state"] == "unknown"
    assert out["reason"] == "account leverage couldn't be measured"
    assert out.get("called_by") is None


@pytest.mark.parametrize("basis", [0.0, -1.0, None])
def test_apply_with_a_non_positive_basis_is_unknown(basis):
    out = _ll().apply(_ok(basis), 3000.0)
    assert out["state"] == "unknown"
    assert out["reason"] == "account leverage couldn't be measured"


@pytest.mark.parametrize("post", [None, "x", 5, []])
def test_a_broker_source_with_no_post_sync_dict_is_unknown(post):
    out = _ll().apply(_ok(BASIS, source="broker", adj=0.0), 20000.0, post_sync=post)
    assert out["state"] == "unknown"
    assert out["reason"] == "account leverage couldn't be measured"


def test_broker_gross_adds_post_sync_buys_and_certain_sells_only():
    ll = _ll()
    post = {"buy": 500.0, "sell": 200.0, "unknown_buy": 100.0, "unknown_sell": 999.0,
            "unknown_tickers": []}
    out = ll.apply(_ok(BASIS, source="broker", adj=1000.0), 21000.0, post_sync=post)
    # 21,000 - 1,000 + 500 + 100 - 200 = 20,400 (an unknown-time SELL is NOT subtracted)
    assert out["leverage_gross"] == pytest.approx(20400.0)
    assert out["leverage"] == pytest.approx(2.04)
    assert out["leverage_room"] == pytest.approx(2100.0)       # 22,500 - 20,400
    zero = {"buy": 0.0, "sell": 0.0, "unknown_buy": 0.0, "unknown_sell": 0.0,
            "unknown_tickers": []}
    j = ll.apply(_ok(BASIS, source="journal", adj=1000.0), 21000.0, post_sync=post)
    assert j["leverage_gross"] == pytest.approx(21000.0)       # a journal source ignores both
    b0 = ll.apply(_ok(BASIS, source="broker", adj=1000.0), 21000.0, post_sync=zero)
    assert b0["state"] == "ok" and b0["leverage_gross"] == pytest.approx(20000.0)


def test_allocate_with_an_ok_basis_that_never_passed_apply_sizes_nothing():
    # no `leverage_room` on an ok basis: fails closed with the unmeasured reason
    basis = {"state": "ok", "basis": BASIS, "reason": None, "lag_adjustment": 0.0}
    res = dbud.allocate(basis, {}, {}, [_c("AAA", 80, 5, 100.0)])
    assert res["state"] == "unknown"
    assert res["reason"] == "account leverage couldn't be measured"
    e = res["per_ticker"]["AAA"]
    assert e["status"] == dbud.BUDGET_UNKNOWN
    assert e["reason"] == "account leverage couldn't be measured"


@pytest.mark.parametrize("committed", [float("nan"), -1.0, float("inf"), "x", None])
def test_a_committed_that_is_not_a_finite_non_negative_number_is_unknown(committed):
    res = dbud.allocate(_lev_basis(5000.0), {}, {}, [_c("AAA", 80, 5, 100.0)],
                        committed=committed)
    assert res["state"] == "unknown"
    assert res["reason"] == "a required input was unavailable"
    assert res["per_ticker"]["AAA"]["status"] == dbud.BUDGET_UNKNOWN


def test_committed_reduces_the_leverage_left():
    res = dbud.allocate(_lev_basis(2500.0), {}, {}, [], committed=1000.0)
    assert res["leverage_left"] == pytest.approx(1500.0)
    assert dbud.allocate(_lev_basis(2500.0), {}, {}, [])["leverage_left"] == pytest.approx(2500.0)


# ===================================================== 18. the room tie / which room binds
def test_a_tie_between_the_rooms_names_leverage():
    # gross 18,500 -> room exactly 4,000 = the day budget; a $5,000 ask is cut to 40 shares
    b = _basis_at(18500.0)
    assert b["leverage_room"] == 4000.0
    res = dbud.allocate(b, {}, {}, [_c("AAA", 80, 50, 100.0)])
    e = res["per_ticker"]["AAA"]
    assert e["status"] == dbud.BUDGET_PARTIAL and e["shares"] == 40
    assert e["cut_by"] == "leverage" and e["leverage_max"] == 2.25


def test_when_the_day_budget_binds_there_is_no_cut_by():
    # leverage 1.50 -> room 7,500 > the day's 4,000: the day binds
    res = _alloc(15000.0, [_c("AAA", 80, 50, 100.0)])
    e = res["per_ticker"]["AAA"]
    assert e["status"] == dbud.BUDGET_PARTIAL and e["shares"] == 40
    assert e.get("cut_by") is None


def test_a_day_floor_keeps_the_remainder_floor_wording():
    # the day budget binds and the cut is under the floor: still remainder_floor, never leverage
    res = _alloc(15000.0, [_c("AAA", 80, 60, 100.0), _c("BBB", 70, 50, 100.0)])
    # AAA 40 shares of 60 (day), BBB: nothing left -> plain exhausted
    assert res["per_ticker"]["AAA"].get("cut_by") is None
    assert res["per_ticker"]["BBB"].get("exhausted_by") != "leverage_room"


def test_apply_to_sizing_carries_the_leverage_flags():
    # room: no size, flagged held by room
    room = _alloc(22499.99, [_c("AAA", 80, 4, 100.0)])["per_ticker"]["AAA"]
    sz = dbud.apply_to_sizing(_sz(4, 100.0), room)
    assert "shares" not in sz and sz["budget_exhausted"] is True
    assert sz["budget_leverage_held"] is True and sz["budget_leverage_by"] == "room"
    assert sz["budget_leverage_max"] == 2.25
    # floor: held by floor, with the shares the room would buy; NOT the day floor's flag
    floor = _alloc(22400.0, [_c("AAA", 80, 5, 100.0)])["per_ticker"]["AAA"]
    sz = dbud.apply_to_sizing(_sz(5, 100.0), floor)
    assert sz["budget_leverage_held"] is True and sz["budget_leverage_by"] == "floor"
    assert sz["budget_floor_shares"] == 1 and sz["budget_full_shares"] == 5
    assert "budget_floor_held" not in sz
    # the limit itself (called)
    called = _alloc(22500.0, [_c("AAA", 80, 5, 100.0)])["per_ticker"]["AAA"]
    sz = dbud.apply_to_sizing(_sz(5, 100.0), called)
    assert sz["budget_leverage_held"] is True and sz["budget_leverage_by"] == "limit"
    assert sz["budget_reason"] == called["reason"]
    # a leverage cut that still leaves a size
    part = _alloc(20000.0, [_c("AAA", 80, 40, 100.0)])["per_ticker"]["AAA"]   # room 2,500
    sz = dbud.apply_to_sizing(_sz(40, 100.0), part)
    assert sz["shares"] == 25 and sz["budget_capped"] is True
    assert sz["budget_leverage_capped"] is True and sz["budget_leverage_max"] == 2.25
    assert sz["budget_uncapped_shares"] == 40
    # a day-bound cut carries no leverage flag
    day = _alloc(15000.0, [_c("AAA", 80, 50, 100.0)])["per_ticker"]["AAA"]
    sz = dbud.apply_to_sizing(_sz(50, 100.0), day)
    assert sz["budget_capped"] is True and "budget_leverage_capped" not in sz


# ===================================================== 8. an unpriced holding lowers the room
def test_dropping_a_holding_price_lowers_the_room_never_raises_it():
    # G = 200 (priced holdings), C = -100 (cash), U = 20 (a holding that has a price today).
    # Priced:   gross 220, net 120 -> room = 2.25 x 120 - 220 = 50
    # Unpriced: gross 200, net 100 -> room = 2.25 x 100 - 200 = 25   (lower, never higher)
    ll = _ll()
    priced = ll.apply(_ok(120.0), 220.0)["leverage_room"]
    unpriced = ll.apply(_ok(100.0), 200.0)["leverage_room"]
    assert priced == pytest.approx(50.0) and unpriced == pytest.approx(25.0)
    assert unpriced < priced
    for u in (1.0, 10.0, 20.0, 80.0):                          # room is increasing in the price
        with_u = ll.apply(_ok(100.0 + u), 200.0 + u)["leverage_room"]
        assert with_u >= unpriced


# ===================================================== 12. golden-rule wording
def _cache(**kw):
    base = {"state": "ok", "day": TODAY_ISO, "called_by": None, "leverage": 2.0,
            "leverage_max": 2.25, "basis_source": "journal", "leverage_left": 1500.0}
    base.update(kw)
    return base


def test_decision_text_not_a_dict():
    assert ldt.decision_text(None, TODAY_ISO) == (
        "No new-position sizes today: today's budget couldn't be checked, so the leverage "
        "limit couldn't be applied." + TAIL)


def test_decision_text_a_cache_from_another_day():
    assert ldt.decision_text(_cache(day="2026-12-22"), TODAY_ISO) == (
        "No leverage decision on new-position sizes: today's budget hasn't been built yet "
        "(open 🏠 Home)." + TAIL)


def test_decision_text_called_by_the_limit_reuses_the_banner():
    c = _cache(state="called", called_by="leverage", leverage=2.5, leverage_left=0.0)
    banner = (f"⛔ Not buying today: account leverage is 2.50× ({JB}), at or above your "
              "2.25× limit. New buys are sized again when leverage is under 2.25×.")
    assert ldt.decision_text(c, TODAY_ISO) == banner + TAIL


def test_decision_text_called_for_another_cause():
    c = _cache(state="called", called_by=None, leverage=None, leverage_left=None,
               reason=dbud.CALLED_REASON)
    assert ldt.decision_text(c, TODAY_ISO) == (
        "⛔ Not buying today: net capital is at or below zero." + TAIL)
    c2 = _cache(state="called", called_by=None, reason="short by $500")
    assert "$" not in ldt.decision_text(c2, TODAY_ISO)


def test_decision_text_ok_with_room_left():
    assert ldt.decision_text(_cache(), TODAY_ISO) == (
        f"New buys aren't held for leverage today: account leverage is 2.00× ({JB}), under "
        "your 2.25× limit, with room for about $1,500 of new buys under it." + TAIL)


def test_decision_text_ok_with_no_room_left():
    assert ldt.decision_text(_cache(leverage_left=0.0), TODAY_ISO) == (
        f"No more new buys for leverage today: account leverage is 2.00× ({JB}), under your "
        "2.25× limit, and today's sizes use the room under it." + TAIL)


def test_decision_text_ok_with_the_room_missing_drops_the_room_clause():
    c = _cache()
    del c["leverage_left"]
    for cache in (c, _cache(leverage_left=None), _cache(leverage_left=float("nan"))):
        got = ldt.decision_text(cache, TODAY_ISO)
        assert got.startswith(
            f"New buys aren't held for leverage today: account leverage is 2.00× ({JB}), "
            "under your 2.25× limit")
        assert "room for" not in got and got.endswith(TAIL)


@pytest.mark.parametrize("kw", [{"leverage": None}, {"leverage": float("nan")},
                                {"state": "unknown", "leverage": None}])
def test_decision_text_unmeasured(kw):
    assert ldt.decision_text(_cache(**kw), TODAY_ISO) == (
        "No leverage decision on new-position sizes: account leverage couldn't be measured."
        + TAIL)


def test_decision_text_mask_hides_every_dollar_figure():
    got = ldt.decision_text(_cache(), TODAY_ISO, mask=True)
    assert "$" not in got and "••••••" in got
    assert got == (
        f"New buys aren't held for leverage today: account leverage is 2.00× ({JB}), under "
        "your 2.25× limit, with room for about •••••• of new buys under it." + TAIL)
    # unmasked still shows it
    assert "$1,500" in ldt.decision_text(_cache(), TODAY_ISO, mask=False)


def test_holds_buys_is_false_only_for_an_ok_cache_with_room_left():
    assert ldt.holds_buys(_cache(), TODAY_ISO) is False
    assert ldt.holds_buys(_cache(leverage_left=0.0), TODAY_ISO) is True
    assert ldt.holds_buys(_cache(leverage_left=None), TODAY_ISO) is True
    assert ldt.holds_buys(_cache(leverage_left=float("nan")), TODAY_ISO) is True
    assert ldt.holds_buys(_cache(state="called", called_by="leverage", leverage_left=0.0),
                          TODAY_ISO) is True
    assert ldt.holds_buys(None, TODAY_ISO) is True


def test_hold_reasons_leverage_why_exact():
    assert hr.leverage_why("room", limit=2.25) == (
        "what's left of the room under your 2.25× leverage limit buys less than one share")
    assert hr.leverage_why("floor", limit=2.25, n=1, m=5) == (
        "the room left under your 2.25× leverage limit buys only 1 of its 5 shares, under "
        f"{constants.BUDGET_PARTIAL_MIN_FRACTION * 100:g}% of its full size")
    assert hr.leverage_why(None, limit=2.25) == (
        "account leverage is at or above your 2.25× limit")
    assert hr.leverage_why() == "account leverage is at or above your 2.25× limit"


def test_hold_reasons_leverage_unsized_why_exact():
    pct = f"{constants.BUDGET_PARTIAL_MIN_FRACTION * 100:g}"
    assert hr.leverage_unsized_why("room", 2.25) == (
        "the room left under your 2.25× leverage limit is under one share")
    assert hr.leverage_unsized_why("floor", 2.25) == (
        f"the room left under your 2.25× leverage limit buys under {pct}% of its full size")
    assert hr.leverage_unsized_why(None, 2.25) == (
        "account leverage is at or above your 2.25× limit")
    assert hr.leverage_unsized_why() == "account leverage is at or above your 2.25× limit"


def test_hold_reasons_leverage_banner_text_exact():
    assert hr.leverage_banner_text(2.5, "journal", 2.25) == (
        f"⛔ Not buying today: account leverage is 2.50× ({JB}), at or above your 2.25× "
        "limit. New buys are sized again when leverage is under 2.25×.")
    assert hr.leverage_banner_text(2.5, "broker", 2.25).count(RB) == 1
    assert hr.leverage_banner_text(None, None, 2.25) == (
        "⛔ Not buying today: account leverage is at or above your 2.25× limit. New buys "
        "are sized again when leverage is under 2.25×.")
    # a held figure never prints below the limit: 2.2504 at 2 decimals is "2.25", which is not
    # below the limit, so it stands
    assert hr.leverage_banner_text(2.2504, "journal", 2.25).startswith(
        f"⛔ Not buying today: account leverage is 2.25× ({JB}), at or above")


def test_hold_reasons_leverage_preview_text_exact():
    assert hr.leverage_preview_text(2.5, "journal", 2.25) == (
        f"Account leverage is 2.50× ({JB}), at or above your 2.25× limit: the app isn't "
        "buying today. This entry is not blocked.")


def test_hold_reasons_leverage_after_buy_text_exact():
    assert hr.leverage_after_buy_text(2.0, "journal", 2.25, False) == (
        f" Account leverage after this buy: about 2.00× ({JB}), under your 2.25× limit.")
    assert hr.leverage_after_buy_text(2.3, "journal", 2.25, True) == (
        f" This buy takes account leverage to about 2.30× ({JB}), at or above your 2.25× "
        "limit: the app sizes no new buys until it is back under. This entry is not blocked.")


def test_hold_reasons_leverage_status_suffix():
    s = hr.leverage_status_suffix(2.0, 2.25, 1500.0)
    assert re.fullmatch(r" · leverage \d\.\d+× of your 2\.25× limit, \$1,500 of room under it", s)
    for args in ((None, 2.25, 1500.0), (2.0, None, 1500.0), (2.0, 2.25, None)):
        assert hr.leverage_status_suffix(*args) == ""


def test_hold_reasons_budget_note_leverage_kinds_exact():
    held = hr.BUDGET_LEVERAGE_HELD
    why = f"account leverage is 2.50× ({JB}), at or above your 2.25× limit"
    assert hr.budget_note(held, {"why": why}) == f"Not buying today: {why}."
    assert hr.budget_note(held, {"kind": "room", "limit": 2.25}) == (
        "Not buying today: what's left of the room under your 2.25× leverage limit buys "
        "less than one share.")
    assert hr.budget_note(held, {"kind": "floor", "limit": 2.25, "n": 1, "m": 5}) == (
        "Not buying today: the room left under your 2.25× leverage limit buys only 1 of its "
        f"5 shares, under {constants.BUDGET_PARTIAL_MIN_FRACTION * 100:g}% of its full size.")
    assert hr.budget_note(held) == (
        "Not buying today: account leverage is at or above your 2.25× limit.")
    # a called exhausted note tagged leverage reads the same
    assert hr.budget_note(hr.BUDGET_EXHAUSTED, {"called": True, "called_by": "leverage",
                                                "why": why}) == f"Not buying today: {why}."


def test_hold_reasons_leverage_capped_note_and_code():
    assert hr.BUDGET_LEVERAGE_CAPPED == "budget_leverage_capped"
    assert hr.BUDGET_LEVERAGE_CAPPED in hr.BUDGET_CODES
    assert hr.budget_note(hr.BUDGET_LEVERAGE_CAPPED, {"n": 15, "m": 20, "limit": 2.25}) == (
        "Sized from the room left under your 2.25× leverage limit — 15 of 20 shares.")


def test_hold_reasons_no_old_leverage_strings_remain():
    src = (ROOT / "stock_analyzer" / "hold_reasons.py").read_text(encoding="utf-8")
    for old in ("until leverage limits are set", "Buy calls still show"):
        assert old not in src, old
    assert not re.search(r"above the[^\n]*limit", src)    # "above the 3.0x limit" wording


# -- the card / footer / scorecard / status-line voices (budget_view, entry_day_view)
def _entry(kind):
    if kind == "room":
        return {"status": dbud.BUDGET_EXHAUSTED, "shares": None, "dollars": None,
                "uncapped_shares": None, "reason": None, "exhausted_by": "leverage_room",
                "leverage_max": 2.25}
    return {"status": dbud.BUDGET_EXHAUSTED, "shares": None, "dollars": None,
            "uncapped_shares": 5, "reason": None, "exhausted_by": "leverage_floor",
            "floor_shares": 1, "leverage_max": 2.25}


def test_card_note_and_unsized_reason_for_a_room_hold():
    sz = dbud.apply_to_sizing(_sz(5, 100.0), _entry("room"))
    assert bv.card_note(sz, "pick") == (
        "Not buying today: what's left of the room under your 2.25× leverage limit buys "
        "less than one share.")
    assert bv.unsized_reason(sz) == (
        "the room left under your 2.25× leverage limit is under one share")


def test_card_note_and_unsized_reason_for_a_floor_hold():
    sz = dbud.apply_to_sizing(_sz(5, 100.0), _entry("floor"))
    pct = f"{constants.BUDGET_PARTIAL_MIN_FRACTION * 100:g}"
    assert bv.card_note(sz, "pick") == (
        "Not buying today: the room left under your 2.25× leverage limit buys only 1 of its "
        f"5 shares, under {pct}% of its full size.")
    assert bv.unsized_reason(sz) == (
        f"the room left under your 2.25× leverage limit buys under {pct}% of its full size")


def test_card_note_for_the_limit_and_for_a_leverage_cut():
    called = _alloc(22500.0, [_c("AAA", 80, 5, 100.0)])["per_ticker"]["AAA"]
    sz = dbud.apply_to_sizing(_sz(5, 100.0), called)
    assert bv.card_note(sz, "pick") == f"Not buying today: {called['reason']}."
    assert bv.unsized_reason(sz) == "account leverage is at or above your 2.25× limit"
    part = _alloc(20000.0, [_c("AAA", 80, 40, 100.0)])["per_ticker"]["AAA"]
    psz = dbud.apply_to_sizing(_sz(40, 100.0), part)
    assert bv.card_note(psz, "pick") == (
        "Sized from the room left under your 2.25× leverage limit — 25 of 40 shares.")


def test_status_line_ends_with_the_leverage_suffix_and_masks_it():
    cache = {"state": "ok", "pct_used": 10.0, "used_logged": 0.0, "used_allocated": 0.0,
             "used_list": 0.0, "left": 3500.0, "leverage": 2.0, "leverage_max": 2.25,
             "leverage_left": 1500.0, "broker_rec": None}
    line = bv.status_line_text(cache)
    assert re.search(r" · leverage \d\.\d+× of your 2\.25× limit, \$1,500 of room under it", line)
    assert "$1,500" not in bv.status_line_text(cache, mask=True)
    bare = dict(cache, leverage=None, leverage_max=None, leverage_left=None)
    assert "leverage" not in bv.status_line_text(bare)


def test_scorecard_no_size_text_states_the_leverage_decision():
    assert edv.scorecard_no_size_text(dbud.BUDGET_EXHAUSTED, True, called_by="leverage") == (
        "— (not buying today: account leverage is at or above your 2.25× limit)")
    assert edv.scorecard_no_size_text(
        dbud.BUDGET_EXHAUSTED, False, exhausted_by="leverage_room") == (
        "— (not buying today: the room left under your 2.25× leverage limit is under one "
        "share)")
    pct = f"{constants.BUDGET_PARTIAL_MIN_FRACTION * 100:g}"
    assert edv.scorecard_no_size_text(
        dbud.BUDGET_EXHAUSTED, False, exhausted_by="leverage_floor") == (
        "— (not buying today: the room left under your 2.25× leverage limit buys under "
        f"{pct}% of its full size)")
    # controls: the day floor and a plain exhausted budget keep their own wording
    assert "budget used" in edv.scorecard_no_size_text(dbud.BUDGET_EXHAUSTED, False)


def test_budget_room_never_calls_a_leverage_cut_the_rooms_emailed_sizes():
    assert budget_room.limited_status("budget_exhausted", "leverage_room") is False
    assert budget_room.limited_status("budget_exhausted", "leverage_floor") is False
    assert budget_room.limited_status("budget_partial", None, "leverage") is False
    assert budget_room.limited_status("budget_partial", None, None) is True
    assert budget_room.limited_status("budget_exhausted", None, None) is True
    assert budget_room.limited_status("budget_exhausted", "released") is False
    assert budget_room.limited_sizing({"budget_capped": True,
                                       "budget_leverage_capped": True}) is False
    assert budget_room.limited_sizing({"budget_capped": True}) is True


# -- buy_preview (the Trade Journal BUY-confirm line)
MON = datetime.date(2026, 11, 16)
NOW_MON = datetime.datetime(2026, 11, 16, 18, 0, tzinfo=datetime.timezone.utc)
_COLS = ["traded_at", "action", "ticker", "shares", "price", "traded_at_time_kind"]


def _inputs(gross, net):
    return ec.budget_inputs(
        gross, net, "levered",
        {"cash_balance": net - gross, "updated_at": "2026-11-16T16:15:00Z"})


def _preview(gross, net, pending):
    return bv.buy_preview(_inputs(gross, net), pd.DataFrame(columns=_COLS), pending, MON,
                          NOW_MON)


def test_buy_preview_at_the_limit_says_the_app_isnt_buying_and_never_blocks():
    # gross 10,000 / net 4,000 = 2.50x: at or above 2.25x
    p = _preview(10000.0, 4000.0, 1000.0)
    assert p["state"] == "leverage"
    assert p["text"] == (
        f"Account leverage is 2.50× ({JB}), at or above your 2.25× limit: the app isn't "
        "buying today. This entry is not blocked.")


def test_buy_preview_under_the_limit_appends_leverage_after_this_buy():
    # gross 10,000 / net 6,000; a $1,000 buy -> (10,000 + 1,000) / 6,000 = 1.8333x
    p = _preview(10000.0, 6000.0, 1000.0)
    assert p["state"] == "ok" and p["at_limit"] is False
    assert p["leverage_after"] == pytest.approx(11000.0 / 6000.0)
    assert p["text"].startswith(
        "Today's new buys including this one: 16.7% of net capital (daily budget 40%).")
    assert p["text"].endswith(
        f" Account leverage after this buy: about 1.83× ({JB}), under your 2.25× limit.")


@pytest.mark.parametrize("pending, shown", [(4000.0, "2.33"),    # 14,000 / 6,000
                                            (3500.0, "2.25")])   # 13,500 / 6,000 = the limit
def test_buy_preview_a_buy_that_takes_leverage_to_the_limit_says_so_and_never_blocks(
        pending, shown):
    p = _preview(10000.0, 6000.0, pending)
    assert p["state"] == "ok" and p["at_limit"] is True
    assert p["text"].endswith(
        f" This buy takes account leverage to about {shown}× ({JB}), at or above your 2.25× "
        "limit: the app sizes no new buys until it is back under. This entry is not blocked.")


def test_buy_preview_a_back_dated_buy_says_nothing():
    p = bv.buy_preview(_inputs(10000.0, 6000.0), pd.DataFrame(columns=_COLS), 1000.0, MON,
                       NOW_MON, pending_traded_at="2026-11-13T15:00:00Z")
    assert p == {"state": "not_today", "text": None}


# -- notify (the morning email): one voice, escaped, no markdown
def _held_budget(**kw):
    b = {"state": "called", "called_by": "leverage", "leverage": 2.5, "leverage_max": 2.25,
         "basis_source": "journal",
         "reason": f"account leverage is 2.50× ({JB}), at or above your 2.25× limit"}
    b.update(kw)
    return b


def test_notify_notes_for_a_leverage_hold_use_the_one_voice():
    called = _alloc(22500.0, [_c("AAA", 80, 5, 100.0)])["per_ticker"]["AAA"]
    sz = dbud.apply_to_sizing(_sz(5, 100.0), called)
    html = notify._budget_notes(sz, _held_budget(), is_pick=True)
    assert _html.escape(f"Not buying today: {called['reason']}.") in html
    room = dbud.apply_to_sizing(_sz(5, 100.0), _entry("room"))
    room_html = notify._budget_notes(room, {"state": "ok"}, is_pick=True)
    assert _html.escape("Not buying today: what's left of the room under your 2.25× leverage "
                        "limit buys less than one share.") in room_html


def test_notify_note_for_a_leverage_cut():
    part = _alloc(20000.0, [_c("AAA", 80, 40, 100.0)])["per_ticker"]["AAA"]
    sz = dbud.apply_to_sizing(_sz(40, 100.0), part)
    html = notify._budget_notes(sz, {"state": "ok"}, is_pick=True)
    assert _html.escape("Sized from the room left under your 2.25× leverage limit — "
                        "25 of 40 shares.") in html
    assert "what's left of today's budget" not in html


def test_notify_banner_in_the_ok_state_ends_with_the_leverage_suffix():
    b = {"state": "ok", "pct_used": 10.0, "used_logged": 0.0, "used_allocated": 0.0,
         "used_list": 0.0, "left": 3500.0, "leverage": 2.0, "leverage_max": 2.25,
         "leverage_left": 1500.0, "basis_source": "journal", "broker_rec": None}
    banner = notify._budget_banner(b, "this list")
    assert re.search(r"· leverage \d\.\d+× of your 2\.25× limit, \$1,500 of room under it",
                     banner)
    held = notify._budget_banner(_held_budget(), "this list")
    assert _html.escape(hr.leverage_banner_text(2.5, "journal", 2.25)) in held


# -- every state: the golden rule (decide, never disclaim), no "sell", no markdown
def _fam_decision_text():
    caches = [None, _cache(day="2026-12-22"),
              _cache(state="called", called_by="leverage", leverage=2.5, leverage_left=0.0),
              _cache(state="called", called_by=None, leverage=None, reason=dbud.CALLED_REASON),
              _cache(), _cache(leverage_left=0.0), _cache(leverage_left=None),
              _cache(leverage=None)]
    return [ldt.decision_text(c, TODAY_ISO) for c in caches]


def _fam_decision_text_masked():
    return [ldt.decision_text(c, TODAY_ISO, mask=True)
            for c in (_cache(), _cache(leverage_left=0.0), None)]


def _fam_hold_reasons():
    out = []
    for kind in ("room", "floor", None):
        out += [hr.leverage_why(kind, limit=2.25, n=1, m=5),
                hr.leverage_unsized_why(kind, 2.25),
                hr.budget_note(hr.BUDGET_LEVERAGE_HELD, {"kind": kind, "limit": 2.25,
                                                         "n": 1, "m": 5})]
    out += [hr.leverage_banner_text(2.5, "journal", 2.25),
            hr.leverage_banner_text(None, None, 2.25),
            hr.leverage_preview_text(2.5, "broker", 2.25),
            hr.leverage_after_buy_text(2.0, "journal", 2.25, False),
            hr.leverage_after_buy_text(2.3, "broker", 2.25, True),
            hr.leverage_status_suffix(2.0, 2.25, 1500.0),
            hr.budget_note(hr.BUDGET_LEVERAGE_CAPPED, {"n": 15, "m": 20, "limit": 2.25})]
    return out


def _fam_buy_preview():
    return [_preview(10000.0, 4000.0, 1000.0)["text"], _preview(10000.0, 6000.0, 1000.0)["text"],
            _preview(10000.0, 6000.0, 4000.0)["text"]]


def _fam_notify():
    out = [notify._budget_banner(_held_budget(), "this list"),
           notify._budget_banner({"state": "ok", "pct_used": 1.0, "used_logged": 0.0,
                                  "used_allocated": 0.0, "used_list": 0.0, "left": 9.0,
                                  "leverage": 2.0, "leverage_max": 2.25,
                                  "leverage_left": 1500.0}, "this list")]
    called = _alloc(22500.0, [_c("AAA", 80, 5, 100.0)])["per_ticker"]["AAA"]
    for sz in (dbud.apply_to_sizing(_sz(5, 100.0), called),
               dbud.apply_to_sizing(_sz(5, 100.0), _entry("room")),
               dbud.apply_to_sizing(_sz(5, 100.0), _entry("floor"))):
        out.append(notify._budget_notes(sz, _held_budget(), is_pick=True))
    part = _alloc(20000.0, [_c("AAA", 80, 40, 100.0)])["per_ticker"]["AAA"]
    out.append(notify._budget_notes(dbud.apply_to_sizing(_sz(40, 100.0), part),
                                    {"state": "ok"}, is_pick=True))
    return out


def _fam_card_and_scorecard():
    out = []
    for kind in ("room", "floor"):
        sz = dbud.apply_to_sizing(_sz(5, 100.0), _entry(kind))
        out += [bv.card_note(sz, "pick"), bv.unsized_reason(sz)]
    out += [edv.scorecard_no_size_text(dbud.BUDGET_EXHAUSTED, True, called_by="leverage"),
            edv.scorecard_no_size_text(dbud.BUDGET_EXHAUSTED, False,
                                       exhausted_by="leverage_room"),
            edv.scorecard_no_size_text(dbud.BUDGET_EXHAUSTED, False,
                                       exhausted_by="leverage_floor")]
    return out


_FAMILIES = {
    "decision_text": _fam_decision_text,
    "decision_text_masked": _fam_decision_text_masked,
    "hold_reasons": _fam_hold_reasons,
    "buy_preview": _fam_buy_preview,
    "notify": _fam_notify,
    "card_and_scorecard": _fam_card_and_scorecard,
}


# `decision_text` also states the net-capital "called" cause, which is not a leverage text
_MAY_OMIT_LEVERAGE = {"decision_text"}


def _texts_of(family):
    texts = _FAMILIES[family]()
    assert texts, family
    for t in texts:
        assert isinstance(t, str) and t.strip(), (family, t)
        if family not in _MAY_OMIT_LEVERAGE:
            # a vacuous pass is not a pass: every text of these families IS a leverage text
            assert "leverage" in t.lower(), (family, t)
    return texts


@pytest.mark.parametrize("family", sorted(_FAMILIES))
def test_no_leverage_text_discloses_instead_of_deciding(family):
    for text in _texts_of(family):
        low = text.lower()
        for banned in BANNED:
            assert banned not in low, (family, banned, text)
        assert "**" not in text, (family, text)


@pytest.mark.parametrize("family", sorted(_FAMILIES))
def test_no_leverage_text_mentions_selling(family):
    # B is buy-side only: no leverage text says "sell" in any case (U1: "No trim for leverage
    # today." is a decision, not a sell rule)
    for text in _texts_of(family):
        assert "sell" not in text.lower(), (family, text)


def test_the_limit_in_every_text_follows_the_constant(monkeypatch):
    ll = _ll()
    monkeypatch.setattr(constants, "LEVERAGE_LIMIT_X", 2.5, raising=False)
    monkeypatch.setattr(ll, "LEVERAGE_LIMIT_X", 2.5, raising=False)
    assert ll.limit_text() == "2.5"
    called = ll.apply(_ok(BASIS), 25000.0)                     # 2.5 x 10,000: at the limit
    assert called["state"] == "called" and called["leverage_max"] == 2.5
    assert "at or above your 2.5× limit" in called["reason"]
    ok = ll.apply(_ok(BASIS), 24999.0)
    assert ok["state"] == "ok" and ok["leverage_room"] == pytest.approx(1.0)
    for text in (hr.leverage_unsized_why("room"), hr.leverage_unsized_why(),
                 hr.leverage_why("room"), hr.leverage_banner_text(2.6, "journal"),
                 hr.leverage_banner_text(None, None)):
        assert "2.5×" in text and "2.25×" not in text, text
    assert "at or above your 2.5× limit" in hr.leverage_banner_text(2.6, "journal")
    assert "under 2.5×" in hr.leverage_banner_text(2.6, "journal")


# ===================================================== 13. fences
_SELL_AND_AWARENESS = ("margin", "equity_drawdown", "daily_budget", "hold_reasons")


def _imports(path):
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods.update(a.name for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            base = n.module or ""
            mods.add(base)
            mods.update(f"{base}.{a.name}" if base else a.name for a in n.names)
    return mods


def test_leverage_limits_imports_only_math_and_the_constant():
    mods = _imports(ROOT / "stock_analyzer" / "leverage_limits.py")
    for m in mods:
        assert m.split(".")[-1] not in _SELL_AND_AWARENESS, m
    roots = {m.split(".")[0] for m in mods}
    assert roots <= {"__future__", "math", "stock_analyzer"}, roots
    sa = {m for m in mods if m.startswith("stock_analyzer")}
    assert all(m.startswith("stock_analyzer.constants") for m in sa), sa


def test_leverage_limits_types_no_limit_literal():
    tree = ast.parse((ROOT / "stock_analyzer" / "leverage_limits.py")
                     .read_text(encoding="utf-8-sig"))
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value, float):
            assert n.value not in (2.25, 1.75, 10.0), "the limit must come from constants.py"


def test_leverage_limits_is_a_gate_file_and_a_margin_fenced_module():
    sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
    try:
        import pre_tool_checks as p
    finally:
        sys.path.pop(0)
    assert "stock_analyzer/leverage_limits.py" in p._GATE_FILES
    assert "stock_analyzer/" + "leverage_" + "stopgap.py" not in p._GATE_FILES
    margin_tests = (ROOT / "tests" / "test_margin.py").read_text(encoding="utf-8")
    assert '"stock_analyzer.leverage_limits"' in margin_tests


def test_reconciled_basis_ends_in_leverage_limits_apply():
    tree = ast.parse((ROOT / "stock_analyzer" / "effective_capital.py")
                     .read_text(encoding="utf-8-sig"))
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "reconciled_basis")
    last = ast.unparse(fn).strip().splitlines()[-1].lstrip()
    assert last.startswith("return leverage_limits.apply("), last


def _allocate_calls(path):
    """[(function node, call node)] of every `<...>daily_budget.allocate(...)` in a file."""
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    out = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for n in ast.walk(fn):
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                    and n.func.attr == "allocate"
                    and "daily_budget" in ast.unparse(n.func.value)):
                out.append((fn, n))
    return out


def test_every_production_allocate_call_is_fed_a_reconciled_basis():
    prod = [p for p in list((ROOT / "stock_analyzer").glob("*.py")) + [ROOT / "app.py",
                                                                       ROOT / "cron_runner.py"]
            if re.search(r"daily_budget\.allocate\(", p.read_text(encoding="utf-8-sig"))]
    seen = {}
    for p in prod:
        calls = {id(n): (fn, n) for fn, n in _allocate_calls(p)}   # innermost fn wins
        if not calls:
            continue                       # a docstring that names it (db.py) is not a call
        seen[p.name] = len(calls)
        for fn, call in calls.values():
            first = call.args[0]
            assert isinstance(first, ast.Name), ast.unparse(call)
            assigns = [a for a in ast.walk(fn)
                       if isinstance(a, ast.Assign)
                       and any(isinstance(t, ast.Name) and t.id == first.id for t in a.targets)]
            assert assigns, (p.name, first.id)
            for a in assigns:
                v = a.value
                from_reconciled = (isinstance(v, ast.Call)
                                   and ast.unparse(v.func).endswith("reconciled_basis"))
                fail_closed = (isinstance(v, ast.Dict) and any(
                    isinstance(k, ast.Constant) and k.value == "state"
                    and isinstance(val, ast.Constant) and val.value == "unknown"
                    for k, val in zip(v.keys, v.values)))
                assert from_reconciled or fail_closed, (p.name, ast.unparse(a))
    # budget_view :185 / :972, headless :2608 / :2624: no other production caller
    assert seen == {"budget_view.py": 2, "headless_alert_engine.py": 2}, seen


# ===================================================== 14. retirement
_OLD_MOD = "leverage_" + "stopgap"
_OLD_CONST = "NEW_BUY_LEVERAGE_" + "STOPGAP_X"


def _hits(paths):
    out = []
    for p in paths:
        text = p.read_text(encoding="utf-8", errors="replace")
        if _OLD_MOD in text or _OLD_CONST in text:
            out.append(str(p.relative_to(ROOT)))
    return out


def test_retired_names_are_gone_from_stock_analyzer():
    assert _hits(sorted((ROOT / "stock_analyzer").glob("*.py"))) == []


def test_retired_names_are_gone_from_app_and_cron_runner():
    assert _hits([ROOT / "app.py", ROOT / "cron_runner.py"]) == []


def test_retired_names_are_gone_from_the_tests():
    paths = [p for p in sorted((ROOT / "tests").rglob("*.py")) if "__pycache__" not in p.parts]
    assert _hits(paths) == []


def test_the_old_module_file_is_deleted_and_the_new_one_exists():
    assert not (ROOT / "stock_analyzer" / f"{_OLD_MOD}.py").exists()
    assert (ROOT / "stock_analyzer" / "leverage_limits.py").exists()


def test_the_old_constant_is_replaced_and_documented():
    assert not hasattr(constants, _OLD_CONST)
    assert getattr(constants, "LEVERAGE_LIMIT_X", None) == 2.25
    arch = (ROOT / "docs" / "architecture.md").read_text(encoding="utf-8")
    assert re.search(r"^\| `LEVERAGE_LIMIT_X` \| 2\.25 \|", arch, re.M)
    assert _OLD_CONST not in arch
    # the constants-doc gate (scripts/check_constants_documented.py) stays clean
    spec = importlib.util.spec_from_file_location(
        "ccd_probe", ROOT / "scripts" / "check_constants_documented.py")
    ccd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ccd)
    allow = ccd.load_allowlist()
    assert [n for n in ccd.undocumented() if n not in allow] == []


# ===================================================== 16. B stays buy-side
_SELL_SIDE = ("exit_advisor", "risk_advisor", "sell_signal_trim", "risk_off_session",
              "fixed_trim_session", "fixed_trim_pace", "concentration_trim", "beta_trim_size",
              "act_sell_cover", "tuneup_decision", "standing_trim_settle", "gate_ledger")


@pytest.mark.parametrize("mod", _SELL_SIDE)
def test_no_sell_side_module_imports_leverage_limits(mod):
    path = ROOT / "stock_analyzer" / f"{mod}.py"
    assert path.exists(), path                                  # a typo must not pass silently
    for m in _imports(path):
        assert m.split(".")[-1] != "leverage_limits", (mod, m)
        assert m.split(".")[-1] != _OLD_MOD, (mod, m)

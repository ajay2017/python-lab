"""ClusterWeightUncapped C5a: the post-trade sector and group rooms (`stock_analyzer/cap_room.py`).

Spec: docs/plans/c5-group-sector-room-spec.md (planner §5 tests 1-16, the adversarial pass wins where
they differ, owner OQ1-OQ3). The core is pure and NOT wired into any production caller: every
`daily_budget.allocate` call without `rooms=` must give exactly today's result (the seeded corpus
digest below, taken from the code as it was before C5a). Limits come from the constants, never typed.
"""
import copy
import hashlib
import html
import itertools
import json
import math
import random
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import cron_runner as cr
from stock_analyzer import budget_room, budget_view as bv, buy_size, cap_room, entry_day_view
from stock_analyzer import daily_budget as db
from stock_analyzer import group_cap as gc
from stock_analyzer import hold_reasons as hr
from stock_analyzer import notify
from stock_analyzer.constants import (
    BUDGET_PARTIAL_MIN_FRACTION,
    GROUP_CEILING,
    SECTOR_CEILING,
)

_ROOT = Path(__file__).resolve().parent.parent
MON = date(2026, 12, 21)          # newest completed session = Fri 2026-12-18
SAT = date(2026, 12, 19)
END = pd.Timestamp("2026-12-18")
UNKNOWN = cap_room.UNKNOWN
FLOOR_PCT = f"{BUDGET_PARTIAL_MIN_FRACTION * 100:g}"

# basis 100k: the day budget (40%) and the leverage room never bind unless a test says so
BR = {"state": "ok", "basis": 100000.0, "reason": None, "leverage_room": 1e9,
      "leverage_max": 2.25}


# ── builders ──────────────────────────────────────────────────────────────────
def _frame(rows):
    """rows: [(ticker, market value, sector)] -> cap_room.frame_of."""
    return cap_room.frame_of(
        pd.DataFrame(rows, columns=["Ticker", "Market Value", "Sector"]))


def _sz(shares, price):
    return {"shares": shares, "total_cost": round(shares * price, 2), "port_pct": 10.0,
            "capital_pct": 20.0, "uncapped_shares": shares, "stop": price * 0.9,
            "portfolio_value": 20000.0}


def _c(tk, comp, shares, price, *, sector="Tech", group=None, etf=False, **kw):
    """A candidate carrying its own stamps: `group` None = joins no held group, a list = the
    held names it could join."""
    return {"ticker": tk, "composite": comp, "momentum": 50.0, "is_etf": etf, "price": price,
            "sizing": _sz(shares, price), "sector": None if etf else sector,
            "group_room": {"set": group, **kw}}


def _alloc(tk, shares, price, *, sector=UNKNOWN, group=UNKNOWN, **extra):
    row = {"shares": shares, "dollars": round(shares * price, 2), **extra}
    if sector is not UNKNOWN:
        row["sector"] = cap_room.EXEMPT_STAMP if sector is None else sector
    if group is not UNKNOWN:
        row["group_set"] = [] if group is None else list(group)
    return row


def _run(cands, rows, *, allocs=None, logged=None, br=BR, committed=0.0, meta=None, extra=None):
    rooms = {"frame": _frame(rows), "meta": meta or {}, "extra_committed": extra}
    return db.allocate(br, logged or {}, allocs or {}, cands, committed=committed, rooms=rooms)


# Tech 34%: 100 dollars of room under the 35% sector cap; Energy fills the book to 10,000.
TECH_34 = [("X", 3400.0, "Tech"), ("Y", 6600.0, "Energy")]


# ═══ the frame / meta / stamps ═══════════════════════════════════════════════
def test_frame_of_ok_maps_other_and_blank_to_none_and_sums_lots():
    f = _frame([("A", 100.0, "Tech"), ("a", 50.0, "Tech"), ("B", 30.0, "Other"),
                ("C", 20.0, ""), ("D", 10.0, None)])
    assert f["state"] == "ok" and f["gross"] == pytest.approx(210.0)
    assert f["mv"]["A"] == pytest.approx(150.0)
    assert f["sector"] == {"A": "Tech", "B": None, "C": None, "D": None}


@pytest.mark.parametrize("bad", [
    None, pd.DataFrame(),
    pd.DataFrame({"Ticker": ["A"], "Market Value": [1.0]}),                       # no Sector
    pd.DataFrame({"Ticker": ["A"], "Market Value": [float("nan")], "Sector": ["T"]}),
    pd.DataFrame({"Ticker": ["A"], "Market Value": [-1.0], "Sector": ["T"]}),
    pd.DataFrame({"Ticker": [""], "Market Value": [5.0], "Sector": ["T"]}),
    pd.DataFrame({"Ticker": ["A"], "Market Value": [0.0], "Sector": ["T"]}),      # gross 0
])
def test_frame_of_unknown_with_a_reason(bad):
    f = cap_room.frame_of(bad)
    assert f["state"] == "unknown" and isinstance(f["reason"], str) and f["reason"]


def test_meta_of_sector_rules():
    fr = _frame([("H", 1000.0, "Tech"), ("O", 1000.0, "Other")])
    stock = {"ticker": "N", "sector": "Health", "group_room": {"set": None}}
    assert cap_room.meta_of(stock, is_etf=False)["sector"] == "Health"
    assert cap_room.meta_of(stock, is_etf=True)["sector"] is None              # an ETF is exempt
    blank = {"ticker": "N", "sector": " ", "group_room": {"set": None}}
    assert cap_room.meta_of(blank, is_etf=False)["sector"] is UNKNOWN          # fails closed
    other = {"ticker": "N", "sector": "Other", "group_room": {"set": None}}
    assert cap_room.meta_of(other, is_etf=False)["sector"] is UNKNOWN
    add = {"ticker": "O", "sector": "Other", "group_room": {"set": ["O"]}}
    assert cap_room.meta_of(add, is_etf=False, frame=fr)["sector"] is None     # an add to Other
    held = {"ticker": "H", "group_room": {"set": ["H"]}}                       # the frame's sector
    assert cap_room.meta_of(held, is_etf=False, frame=fr)["sector"] == "Tech"


def test_meta_of_group_rules():
    mk = lambda gr: cap_room.meta_of({"ticker": "N", "sector": "T", **({} if gr is None else {"group_room": gr})},  # noqa: E731
                                     is_etf=False)
    assert mk(None)["group"] is UNKNOWN                                        # no stamp
    assert mk({"as_of": "x"})["group"] is UNKNOWN                              # no "set" key
    assert mk({"set": "junk"})["group"] is UNKNOWN
    assert mk({"set": None})["group"] is None                                  # joins no held group
    assert mk({"set": []})["group"] is None
    assert mk({"set": ["b", "A"]})["group"] == frozenset({"A", "B"})
    assert mk({"set": ["A"], "worst": True})["group_worst"] is True
    assert cap_room.meta_of("not a dict", is_etf=False)["group"] is UNKNOWN


def test_stamp_fields_round_trip_and_legacy_rows_read_unknown():
    for sec, grp in (("Tech", frozenset({"A"})), (None, None), ("Tech", None),
                     (None, frozenset({"A", "B"}))):
        m = {"sector": sec, "group": grp}
        back = cap_room.meta_from_row(cap_room.stamp_fields(m))
        assert (back["sector"], back["group"]) == (sec, grp)
    assert cap_room.stamp_fields({"sector": UNKNOWN, "group": UNKNOWN}) == {
        "sector": None, "group_set": None}
    for legacy in ({}, {"shares": 3, "dollars": 30.0}, {"sector": None, "group_set": None},
                   {"sector": "Other", "group_set": "x"}, None):
        m = cap_room.meta_from_row(legacy)
        assert m["sector"] is UNKNOWN and m["group"] is UNKNOWN


def test_orphan_meta():
    fr = _frame([("H", 1000.0, "Tech"), ("O", 500.0, "Other")])
    held = cap_room.orphan_meta("H", fr, lambda t: ["H", "K"])
    assert held["sector"] == "Tech" and held["group"] == frozenset({"H", "K"})
    assert cap_room.orphan_meta("H", fr)["group"] is UNKNOWN                   # no component read
    assert cap_room.orphan_meta("O", fr)["sector"] is None                     # held "Other": exempt
    curated = cap_room.orphan_meta("AAPL", fr)                                 # curated map, no provider
    assert curated["sector"] == "Consumer Tech" and curated["group"] is UNKNOWN
    assert cap_room.orphan_meta("ZZQX", fr)["sector"] is UNKNOWN               # unresolved
    assert cap_room.orphan_meta("ZZQX", fr, is_etf=True)["sector"] is None     # an exempt ETF
    assert cap_room.orphan_meta("", fr)["sector"] is UNKNOWN


# ═══ allocate: planner tests 1-12 ═════════════════════════════════════════════
def test_1_boundary_one_share_exact_cap_and_one_cent_less():
    # Tech 34% of 10,000: 100 dollars of room; a 100-dollar share fits exactly (post-trade AT the cap)
    one = _run([_c("A", 80, 1, 100.0)], TECH_34)["per_ticker"]["A"]
    assert one["status"] == "sized" and one["shares"] == 1
    cut = _run([_c("A", 80, 4, 100.0)], TECH_34)["per_ticker"]["A"]            # 1 of 4 = the 25% floor
    assert cut["status"] == "budget_partial" and cut["shares"] == 1
    assert cut["cut_by"] == "sector" and cut["room_label"] == "Tech"
    assert cut["room_cap"] == SECTOR_CEILING and cut["room_at_cap"] is False
    assert cut["room_worst"] is False
    less = _run([_c("A", 80, 4, 100.0)], [("X", 3400.01, "Tech"), ("Y", 6599.99, "Energy")])
    e = less["per_ticker"]["A"]
    assert e["status"] == "budget_exhausted" and e["exhausted_by"] == "sector_room"
    assert e["room_at_cap"] is False and e["room_used"] is False                # nothing else bought
    held = db.apply_to_sizing(_sz(4, 100.0), e)
    assert held["budget_room_used"] is False
    assert hr.room_note_from_sizing(held) == (
        f"Not buying today: the room left in Tech under your {SECTOR_CEILING:g}% sector cap is "
        "under one share.")
    at = _run([_c("A", 80, 4, 100.0)], [("X", 3500.0, "Tech"), ("Y", 6500.0, "Energy")])
    assert at["per_ticker"]["A"]["exhausted_by"] == "sector_room"
    assert at["per_ticker"]["A"]["room_at_cap"] is True


def test_2_the_floor_gives_a_floor_code_spends_nothing_and_the_room_passes_on():
    r = _run([_c("A", 90, 100, 10.0), _c("B", 80, 10, 10.0)], TECH_34)["per_ticker"]
    a = r["A"]                                      # 10 of 100 shares: under the 25% floor
    assert a["status"] == "budget_exhausted" and a["exhausted_by"] == "sector_floor"
    assert (a["floor_shares"], a["uncapped_shares"]) == (10, 100)
    assert r["B"]["status"] == "sized" and r["B"]["shares"] == 10              # the room was still there
    grp = _run([_c("A", 90, 100, 10.0, sector=None, etf=True, group=["X"])], TECH_34)
    assert grp["per_ticker"]["A"]["exhausted_by"] == "group_floor"


def test_3_tie_naming_leverage_group_sector_day():
    # group room == sector room == 100 (X is the only Tech name and the whole group)
    both = _c("T", 80, 3, 150.0, group=["X"])
    e = _run([both], TECH_34)["per_ticker"]["T"]
    assert e["exhausted_by"] == "group_room"                                   # group before sector
    e = _run([_c("T", 80, 3, 150.0, group=None)], TECH_34)["per_ticker"]["T"]
    assert e["exhausted_by"] == "sector_room"
    # leverage room 100 as well: the most account-level room is named
    lev = dict(BR, leverage_room=100.0)
    e = _run([both], TECH_34, br=lev)["per_ticker"]["T"]
    assert e["exhausted_by"] == "leverage_room" and "room_label" not in e
    # day budget 100 (basis 250) ties the sector room: sector is named before day
    day = dict(BR, basis=250.0)
    e = _run([_c("T", 80, 3, 150.0, group=None)], TECH_34, br=day)["per_ticker"]["T"]
    assert e["exhausted_by"] == "sector_room"
    # an exempt ETF that joins no group: only the day budget binds -> the plain exhausted entry
    e = _run([_c("T", 80, 3, 150.0, etf=True, group=None)], TECH_34, br=day)["per_ticker"]["T"]
    assert e["status"] == "budget_exhausted" and "exhausted_by" not in e
    assert db._ROOM_TIE_ORDER == ("leverage", "group", "sector", "day")


def _union_book():
    # held: P1 + P2 (Tech 25%), Q1 (Energy 6%), R (Fin 69%); gross 10,000; cap 3,500
    return [("P1", 1000.0, "Tech"), ("P2", 1500.0, "Tech"), ("Q1", 600.0, "Energy"),
            ("R", 6900.0, "Fin")]


@pytest.mark.parametrize("b_first", [True, False])
def test_4_union_merge_counts_a_bridge_and_a_single_link_candidate_once(b_first):
    bridge = _c("B", 90 if b_first else 70, 4, 100.0, sector="Health", group=["P1", "P2", "Q1"])
    single = _c("C", 70 if b_first else 90, 30, 100.0, sector="Comm", group=["Q1"])
    for order in (None, "reversed"):
        cands = [bridge, single] if order is None else [single, bridge]
        r = _run(cands, _union_book())["per_ticker"]
        sized = {t: e for t, e in r.items() if e["status"] in ("sized", "budget_partial")}
        sets = {"B": {"P1": 1000.0, "P2": 1500.0, "Q1": 600.0}, "C": {"Q1": 600.0}}
        joined = {}
        for t in sized:
            joined.update(sets[t])
        # the merged bucket of everything sized: its held value plus every size stays at the cap
        assert sum(joined.values()) + sum(e["dollars"] for e in sized.values()) <= 3500.0 + 1e-6
        # the one sized first takes the room; the other reads it through Q1
        first, second = ("B", "C") if b_first else ("C", "B")
        assert r[first]["status"] in ("sized", "budget_partial")
        assert r[second]["status"] == "budget_exhausted"
        assert r[second]["exhausted_by"] == "group_room"
        assert r[first] == _run([bridge, single], _union_book())["per_ticker"][first]


def test_5_an_unlogged_allocation_consumes_room_and_a_logged_one_counts_through_mv_only():
    cand = _c("T", 80, 4, 100.0, group=None)
    row = _alloc("M", 2, 100.0, sector="Tech", group=None)                     # 200 dollars
    rows = [("X", 3000.0, "Tech"), ("Y", 7000.0, "Energy")]                    # Tech room 500
    free = _run([cand], rows)["per_ticker"]["T"]
    assert free["status"] == "sized" and free["shares"] == 4
    used = _run([cand], rows, allocs={"M": row})["per_ticker"]["T"]
    assert used["status"] == "budget_partial" and used["shares"] == 3          # 500 - 200 = 300
    assert used["room_holders"] == [{"ticker": "M", "shares": 2}]
    # logged today: the alloc is replaced by the logged buy, which is in the frame's MV already
    logged = _run([cand], rows, allocs={"M": row}, logged={"M": 200.0})["per_ticker"]["T"]
    assert logged["status"] == "sized" and logged["shares"] == 4


def test_6_a_released_allocation_consumes_nothing():
    cand = _c("T", 80, 4, 100.0, group=None)
    rows = [("X", 3000.0, "Tech"), ("Y", 7000.0, "Energy")]
    row = _alloc("M", 2, 100.0, sector="Tech", group=None,
                 released_at="2026-12-21T14:00:00+00:00")
    r = _run([cand], rows, allocs={"M": row})["per_ticker"]["T"]
    assert r["status"] == "sized" and r["shares"] == 4


def test_6b_room_used_is_true_only_when_todays_buys_are_in_the_shortfall():
    # Tech 33% leaves 200 dollars of room; an emailed 100-dollar size in Tech uses half of it
    rows = [("X", 3300.0, "Tech"), ("Y", 6700.0, "Energy")]
    cand = _c("T", 80, 4, 100.0, group=None)
    alone = _run([cand], [("X", 3499.0, "Tech"), ("Y", 6501.0, "Energy")])["per_ticker"]["T"]
    assert alone["exhausted_by"] == "sector_room" and alone["room_used"] is False
    assert "other buys" not in hr.room_note_from_sizing(db.apply_to_sizing(_sz(4, 100.0), alone))
    row = _alloc("M", 1, 100.0, sector="Tech", group=None)                       # emailed, unlogged
    shared = _run([_c("T", 80, 4, 100.0, group=None)], rows, allocs={"M": row})["per_ticker"]["T"]
    assert shared["status"] == "budget_partial" and shared["shares"] == 1
    assert shared["room_used"] is True
    full = _run([_c("T", 80, 4, 100.0, group=None)], [("X", 3300.0, "Tech"), ("Y", 6700.0, "Energy")],
                allocs={"M": _alloc("M", 2, 100.0, sector="Tech", group=None)})["per_ticker"]["T"]
    assert full["status"] == "budget_exhausted" and full["room_used"] is True      # 200 room, all used
    sz = db.apply_to_sizing(_sz(4, 100.0), full)
    assert sz["budget_room_used"] is True
    assert "today's other buys in Tech use the room left" in hr.room_note_from_sizing(sz)
    # carried wording item (1): the HOLDINGS alone leave 20 dollars (under one 100-dollar share), so
    # today's emailed size is not what stopped the buy: "under one share", not "other buys use it"
    tiny = _run([_c("T", 80, 4, 100.0, group=None)], [("X", 3480.0, "Tech"), ("Y", 6520.0, "Energy")],
                allocs={"M": row})["per_ticker"]["T"]                            # 20 left, 100 used
    assert tiny["status"] == "budget_exhausted" and tiny["room_used"] is False
    note = hr.room_note_from_sizing(db.apply_to_sizing(_sz(4, 100.0), tiny))
    assert "other buys" not in note and "is under one share" in note


def test_7_orphans_charge_their_own_bucket_or_every_bucket_and_worst_is_flagged_only_when_it_cut():
    rows = [("X", 3000.0, "Tech"), ("Z", 1000.0, "Energy"), ("Y", 6000.0, "Fin")]   # room 500 / 2500
    tech = _c("T", 80, 5, 100.0, sector="Tech", group=None)                       # 500 dollars
    energy = _c("E", 70, 5, 100.0, sector="Energy", group=None)
    # (a) AAPL: no stamp, curated "Consumer Tech" -> that sector only (its group is unknown)
    aapl = {"AAPL": {"shares": 2, "dollars": 200.0}}
    r = _run([tech, energy], rows, allocs=aapl)["per_ticker"]
    assert r["T"]["status"] == "sized" and r["E"]["status"] == "sized"
    ct = _c("C", 60, 5, 100.0, sector="Consumer Tech", group=None)
    assert _run([ct], rows, allocs=aapl)["per_ticker"]["C"]["shares"] == 5          # 3500 - 200 left
    # (b) a sector nothing resolves: charged to EVERY sector (an unknown sector shrinks Tech)
    zz = {"ZZQX": {"shares": 2, "dollars": 200.0}}
    t = _run([tech], rows, allocs=zz)["per_ticker"]["T"]
    assert t["status"] == "budget_partial" and t["shares"] == 3                      # 500 - 200
    assert t["room_worst"] is True                                                   # the charge cut it
    # (c) a worst-case charge that doesn't change the size flags nothing
    small = {"ZZQX": {"shares": 1, "dollars": 5.0}}
    t = _run([_c("T", 80, 5, 100.0, sector="Tech", group=None)], rows, allocs=small)["per_ticker"]["T"]
    assert t["status"] == "budget_partial" and t["shares"] == 4 and t["room_worst"] is True
    big = _run([_c("T", 80, 2, 100.0, sector="Tech", group=None)], rows, allocs=small)
    assert big["per_ticker"]["T"]["status"] == "sized"                               # not cut: no fields
    assert "room_worst" not in big["per_ticker"]["T"]
    # (d) another room binds tighter than the unknown charge: not worst
    tight = dict(BR, leverage_room=400.0)                                          # 400 - 200 = 200 left
    t = _run([tech], rows, allocs=zz, br=tight)["per_ticker"]["T"]
    assert t["status"] == "budget_partial" and t["cut_by"] == "leverage"
    assert "room_worst" not in t
    # (e) an unknown group is charged to every group
    rows_e = [("X", 3000.0, "Tech"), ("Z", 1000.0, "Energy"), ("Y", 6000.0, "Energy")]
    grp = _c("G", 90, 5, 100.0, sector="Fin", group=["X"])                           # group room 500
    stamped = {"ZZQX": _alloc("ZZQX", 2, 100.0, sector="Energy")}                    # group unknown
    g = _run([grp], rows_e, allocs=stamped)["per_ticker"]["G"]
    assert g["cut_by"] == "group" and g["shares"] == 3 and g["room_worst"] is True


def test_8_an_etf_has_a_group_room_but_no_sector_room_and_an_other_add_has_no_sector_room():
    rows = [("X", 3400.0, "Tech"), ("Y", 6600.0, "Energy")]
    etf = _c("Q", 80, 4, 100.0, etf=True, group=None)
    assert _run([etf], rows)["per_ticker"]["Q"]["status"] == "sized"               # no sector room
    etf_g = _c("Q", 80, 4, 100.0, etf=True, group=["X"])
    e = _run([etf_g], rows)["per_ticker"]["Q"]
    assert e["status"] == "budget_partial" and e["cut_by"] == "group"              # but a group room
    held_other = [("O", 5000.0, "Other"), ("Y", 5000.0, "Energy")]                 # Other is 50%
    add = {"ticker": "O", "composite": 80, "momentum": None, "is_etf": False,
           "price": 100.0, "sizing": _sz(4, 100.0), "sector": "Other",
           "group_room": {"set": None}}
    assert _run([add], held_other)["per_ticker"]["O"]["status"] == "sized"


def test_9_a_missing_stamp_or_sector_gives_budget_unknown_and_markers_pass_through():
    rows = TECH_34
    nostamp = {"ticker": "A", "composite": 80, "momentum": 50.0, "is_etf": False,
               "price": 100.0, "sizing": _sz(2, 100.0), "sector": "Tech"}
    e = _run([nostamp], rows)["per_ticker"]["A"]
    assert e["status"] == "budget_unknown"
    assert e["reason"] == f"its group couldn't be read for the {GROUP_CEILING:g}% group cap"
    nosector = _c("B", 80, 2, 100.0, sector="")
    e = _run([nosector], rows)["per_ticker"]["B"]
    assert e["status"] == "budget_unknown"
    assert e["reason"] == f"its sector couldn't be read for the {SECTOR_CEILING:g}% sector cap"
    marker = {"ticker": "M", "composite": 70, "momentum": 1.0, "is_etf": False, "price": 10.0,
              "sizing": {"ceiling_infeasible": True}}
    assert _run([marker], rows)["per_ticker"]["M"]["status"] == "passthrough"
    # the unknown reason rides apply_to_sizing's budget_unknown flag
    sz = db.apply_to_sizing(nostamp["sizing"], _run([nostamp], rows)["per_ticker"]["A"])
    assert sz["budget_unknown"] is True and "group" in sz["budget_reason"]


def test_10_rooms_none_or_a_bad_frame_make_the_state_unknown():
    cands = [_c("A", 80, 2, 100.0), {"ticker": "M", "composite": 1, "momentum": 1, "is_etf": False,
                                     "price": 10.0, "sizing": {}}]
    for rooms in (None, {"frame": {"state": "unknown", "reason": "x"}, "meta": {}},
                  {"frame": _frame(TECH_34)}, "junk"):
        r = db.allocate(BR, {}, {}, cands, rooms=rooms)
        assert r["state"] == "unknown" and r["reason"] == cap_room.UNMEASURED_REASON
        assert r["per_ticker"]["A"]["status"] == "budget_unknown"
        assert r["per_ticker"]["M"]["status"] == "passthrough"
    called = db.allocate({"state": "called", "basis": 5.0, "reason": "x"}, {}, {}, cands, rooms=None)
    assert called["state"] == "called"                                             # its own cause wins


def test_10_not_wired_is_the_default_and_adds_no_key():
    cands = [_c("A", 80, 4, 100.0), _c("B", 70, 50, 10.0)]
    base = db.allocate(BR, {}, {}, cands)
    assert db.allocate(BR, {}, {}, cands, rooms=cap_room.NOT_WIRED) == base
    assert "rooms" not in base
    for e in base["per_ticker"].values():
        assert not any(k.startswith("room_") for k in e)


def _corpus_case(rng):
    """One seeded allocate() input: (basis result, logged, allocations, candidates, committed)."""
    basis = rng.choice([5000.0, 20000.0, 100000.0, 400000.0])
    lev = rng.choice([1e9, 1e9, basis * 0.5, basis * 0.1, basis * 0.01, 0.0])
    br = {"state": "ok", "basis": basis, "reason": None, "leverage_room": lev,
          "leverage_max": 2.25}
    names = ["AAA", "BBB", "CCC", "DDD", "EEE", "FFF", "GGG", "HHH"]
    logged = {n: round(rng.uniform(100, basis * 0.1), 2)
              for n in rng.sample(names, rng.randint(0, 2))}
    allocs = {}
    for n in rng.sample(names, rng.randint(0, 3)):
        px = rng.choice([10.0, 25.5, 80.0, 150.0])
        sh = rng.randint(1, 30)
        allocs[n] = {"shares": sh, "dollars": round(sh * px, 2)}
        if rng.random() < 0.3:
            allocs[n]["released_at"] = "2026-10-15T14:00:00+00:00"
    cands = []
    for _ in range(rng.randint(1, 7)):
        tk = rng.choice(names)
        px = rng.choice([10.0, 25.5, 80.0, 150.0])
        if rng.random() < 0.15:
            sizing = rng.choice([{}, {"ceiling_infeasible": True}])
        else:
            sh = rng.randint(1, 40)
            sizing = {"shares": sh, "total_cost": round(sh * px, 2), "port_pct": 10.0,
                      "capital_pct": 20.0, "uncapped_shares": sh, "stop": px * 0.9,
                      "portfolio_value": 20000.0}
        cands.append({"ticker": tk, "composite": rng.choice([None, 55.0, 70.0, 82.5]),
                      "momentum": rng.choice([None, 40.0, 60.0]),
                      "is_etf": rng.random() < 0.2,
                      "price": px if rng.random() < 0.92 else rng.choice([None, 0.0]),
                      "sizing": sizing})
    committed = rng.choice([0.0, 0.0, 250.0, 5000.0])
    return br, logged, allocs, cands, committed


def _corpus_digest(n=400, seed=20261224):
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        br, logged, allocs, cands, committed = _corpus_case(rng)
        res = db.allocate(br, logged, allocs, cands, committed=committed)
        sized = {c["ticker"]: db.apply_to_sizing(c["sizing"], res["per_ticker"].get(c["ticker"].upper()))
                 for c in cands}
        out.append([res, sized])
    return hashlib.sha256(json.dumps(out, sort_keys=True, default=repr).encode("utf-8")).hexdigest()


# Taken from `daily_budget.allocate` / `apply_to_sizing` as they were BEFORE C5a (HEAD d2f98314+),
# over this seeded corpus (400 cases: sized / partial / reserved / released / leverage / floor / unknown).
_PRE_C5A_DIGEST = "86c218c4e3783f531e2be55a1f771fcfe986fcb903c7a55b6646a7821da37423"


def test_10_not_wired_is_byte_identical_to_the_pre_c5a_results_on_a_fixed_corpus(monkeypatch):
    # the one deliberate difference since C5a is the stored version stamp (10 -> 11, C5b)
    monkeypatch.setattr(db, "BUDGET_SIZING_VERSION", 10)
    assert _corpus_digest() == _PRE_C5A_DIGEST


def test_11_a_reserved_size_is_charged_exactly_once_and_never_re_sized():
    rows = [("X", 3000.0, "Tech"), ("Y", 7000.0, "Energy")]                        # Tech room 500
    reserved = _c("R", 90, 5, 100.0, sector="Tech", group=None)
    other = _c("T", 80, 5, 100.0, sector="Tech", group=None)
    allocs = {"R": {"shares": 3, "dollars": 300.0}}
    res = _run([reserved, other], rows, allocs=allocs)
    r = res["per_ticker"]["R"]
    assert r["status"] == "budget_reserved" and r["shares"] == 3                   # min(alloc, F-255)
    t = res["per_ticker"]["T"]
    assert t["status"] == "budget_partial" and t["shares"] == 2                    # 500 - 300, not 500 - 600
    tech = next(s for s in res["rooms"]["sectors"] if s["sector"] == "Tech")
    assert tech["committed_pct"] == pytest.approx(500.0 / 10000.0 * 100)           # 300 once + 200 sized
    # even over the cap, a reserved size stays what was emailed
    over = _run([reserved], [("X", 3600.0, "Tech"), ("Y", 6400.0, "Energy")], allocs=allocs)
    assert over["per_ticker"]["R"]["status"] == "budget_reserved"
    assert over["per_ticker"]["R"]["shares"] == 3


def test_12_extra_committed_carries_and_charges_its_buckets():
    rows = [("X", 3000.0, "Tech"), ("Y", 7000.0, "Energy")]
    cand = _c("T", 80, 5, 100.0, sector="Tech", group=None)
    known = {"M": {"sector": "Tech", "group": None}}
    t = _run([cand], rows, meta=known, extra={"M": 200.0})["per_ticker"]["T"]
    assert t["shares"] == 3 and t["room_worst"] is False                           # 500 - 200
    unk = _run([cand], rows, extra={"M": 200.0})["per_ticker"]["T"]                # M unresolvable
    assert unk["shares"] == 3 and unk["room_worst"] is True
    assert db.allocate(BR, {}, {}, [cand], rooms={"frame": _frame(rows), "meta": {},
                                                   "extra_committed": "junk"})["state"] == "unknown"


def test_the_ledger_summary_reads_the_rooms_as_percentages():
    rows = [("X", 3000.0, "Tech"), ("Z", 500.0, "Tech"), ("Y", 6500.0, "Energy")]
    meta = {"M": {"sector": "Tech", "group": frozenset({"X", "Z"})}}
    led = cap_room.Ledger(_frame(rows), meta, {}, {"M": {"shares": 2, "dollars": 100.0}})
    s = led.summary()
    g = s["groups"][0]
    assert g["members"] == ["M", "X", "Z"] and g["used_pct"] == pytest.approx(35.0)
    assert g["committed_pct"] == pytest.approx(1.0) and g["left_pct"] == 0.0
    tech = next(x for x in s["sectors"] if x["sector"] == "Tech")
    assert tech["used_pct"] == pytest.approx(35.0) and tech["left_pct"] == 0.0


# ═══ test 13: the seeded property test ═══════════════════════════════════════
_SECTORS = ["Tech", "Energy", "Health", "Fin", "Comm"]


def _prop_case(rng):
    n_held = rng.randint(3, 8)
    held = [f"H{i}" for i in range(n_held)]
    rows = [(h, round(rng.uniform(300.0, 4000.0), 2), rng.choice(_SECTORS + ["Other"]))
            for h in held]
    comp_of = {h: rng.randint(0, 3) for h in held}

    def members(comps):
        return sorted(h for h in held if comp_of[h] in comps)

    def rand_set():
        if rng.random() < 0.25:
            return None
        return members(rng.sample(range(4), rng.randint(1, 2)))

    cands = []
    added = set()
    for i in range(rng.randint(2, 6)):
        px = rng.choice([5.0, 12.5, 40.0, 111.0])
        sh = rng.randint(1, 200)
        if rng.random() < 0.15 and len(added) < len(held):        # an add to a held name (one each)
            h = rng.choice([x for x in held if x not in added])
            added.add(h)
            cands.append({"ticker": h, "composite": 90 - i, "momentum": 50.0, "is_etf": False,
                          "price": px, "sizing": _sz(sh, px), "sector": "Other",
                          "group_room": {"set": members([comp_of[h]])}})
            continue
        etf = rng.random() < 0.2
        cands.append({"ticker": f"C{i}", "composite": 90 - i, "momentum": 50.0, "is_etf": etf,
                      "price": px, "sizing": _sz(sh, px),
                      "sector": None if etf else (_SECTORS[0] if rng.random() < 0.02 else
                                                  rng.choice(_SECTORS + [""])),
                      "group_room": {"set": rand_set()}})
    allocs = {}
    for j in range(rng.randint(0, 3)):
        px = rng.choice([5.0, 12.5, 40.0])
        sh = rng.randint(1, 60)
        row = {"shares": sh, "dollars": round(sh * px, 2),
               "sector": rng.choice(_SECTORS + [cap_room.EXEMPT_STAMP, None])}
        gs = rand_set()
        row["group_set"] = rng.choice([gs if gs is not None else [], gs if gs is not None else [],
                                       None])
        allocs[f"M{j}"] = row
    if cands and rng.random() < 0.25:                             # an emailed size for a candidate
        c = rng.choice(cands)
        allocs[c["ticker"]] = {"shares": rng.randint(1, 30),
                               "dollars": round(rng.randint(1, 30) * c["price"], 2)}
        allocs[c["ticker"]]["dollars"] = round(allocs[c["ticker"]]["shares"] * c["price"], 2)
    # OQ3: random symmetric links among the non-held picks
    picks = [c["ticker"] for c in cands if c["ticker"] not in held]
    nb = defaultdict(set)
    if rng.random() < 0.7:
        for x, y in itertools.combinations(picks, 2):
            if rng.random() < 0.35:
                nb[x].add(y)
                nb[y].add(x)
    links = {"neighbours": {t: sorted(v) for t, v in nb.items()}, "components": [],
             "worst": sorted(t for t in nb if rng.random() < 0.2)}
    return rows, cands, allocs, links


def _closure_check(frame, cands, allocs, per, meta_c):
    gross = frame["gross"]
    cap_s, cap_g = SECTOR_CEILING / 100.0 * gross, GROUP_CEILING / 100.0 * gross
    new = {t: e["shares"] * next(c["price"] for c in cands if c["ticker"] == t)
           for t, e in per.items() if e["status"] in ("sized", "budget_partial")}
    live = {}
    for t, row in allocs.items():
        m = meta_c[t] if t in meta_c else cap_room.meta_from_row(row)
        live[t] = (row["dollars"], m)
    # sectors
    sec_mv = defaultdict(float)
    for t, mv in frame["mv"].items():
        if frame["sector"].get(t):
            sec_mv[frame["sector"][t]] += mv
    unk_sec = sum(d for d, m in live.values() if m["sector"] is UNKNOWN)
    reserved_s, new_s = defaultdict(float), defaultdict(float)
    for d, m in live.values():
        if isinstance(m["sector"], str):
            reserved_s[m["sector"]] += d
    for t, d in new.items():
        if isinstance(meta_c[t]["sector"], str):
            new_s[meta_c[t]["sector"]] += d
    for s in set(sec_mv) | set(reserved_s) | set(new_s):
        used = sec_mv[s] + reserved_s[s] + unk_sec + new_s[s]
        assert used <= cap_s + 0.05 or new_s[s] == 0, ("sector", s, used, cap_s)
    # groups: replay the run in the allocator's order with an independent closure. A name's edges are
    # the names its set holds that are held or already in S (S = today's live allocations, then every
    # sized candidate): an unbought neighbour carries no dollars and bridges nothing.
    held = set(frame["mv"])
    unk_grp = sum(row["dollars"] for t, row in allocs.items()
                  if (meta_c[t] if t in meta_c else cap_room.meta_from_row(row))["group"] is UNKNOWN)
    S = {}                                                  # ticker -> [dollars, edges]
    live = {t: row for t, row in allocs.items()
            if (meta_c[t] if t in meta_c else cap_room.meta_from_row(row))["group"] is not UNKNOWN}
    for t, row in live.items():
        S[t] = [row["dollars"], None]
    for t, row in live.items():
        g = (meta_c[t] if t in meta_c else cap_room.meta_from_row(row))["group"]
        S[t][1] = frozenset(x for x in (g or ()) if x in held or x in S) | {t}

    def component(seed):
        comp = set(seed)
        changed = True
        while changed:
            changed = False
            for s_t, (_d, edges) in S.items():
                if (s_t in comp or edges & comp) and not (edges | {s_t}) <= comp:
                    comp |= edges | {s_t}
                    changed = True
        return comp

    def used_in(comp):
        return (sum(frame["mv"].get(n, 0.0) for n in comp)
                + sum(S[n][0] for n in comp if n in S) + unk_grp)

    for c in sorted(cands, key=db.candidate_sort_key):
        t = c["ticker"]
        e = per[t]
        if t in allocs or e["status"] not in ("sized", "budget_partial", "budget_exhausted"):
            continue                                        # reserved (charged above) or not sized
        g = meta_c[t]["group"]
        base = frozenset(x for x in (g or ()) if x in held or x in S) | {t}
        room_g = cap_g - used_in(component(base)) if g else None
        price = c["price"]
        if e["status"] != "budget_exhausted":
            dollars = e["shares"] * price
            if room_g is not None:
                assert dollars <= room_g + 0.05, ("group over", t, dollars, room_g)
                if e.get("cut_by") == "group":              # cut exactly to the room, not under it
                    assert abs(e["shares"] - math.floor(room_g / price + 1e-9)) <= 1, (t, e, room_g)
                    assert (e["shares"] + 1) * price > room_g - 0.05, ("over-cut", t, e, room_g)
            S[t] = [dollars, base]
        elif e.get("exhausted_by") == "group_room":
            assert room_g is not None and room_g < price + 0.05, ("not at room", t, room_g, price)
            assert c["sizing"]["shares"] * price > room_g - 0.05, ("fits yet held", t)
        elif e.get("exhausted_by") == "group_floor":
            assert room_g is not None
            assert abs(e["floor_shares"] - math.floor(room_g / price + 1e-9)) <= 1, (t, e, room_g)


def test_13_property_no_bucket_is_sized_past_its_cap():
    rng = random.Random(20261224)
    cuts = linked = 0
    for _ in range(600):
        rows, cands, allocs, links = _prop_case(rng)
        frame = _frame(rows)
        meta = cap_room.apply_links(
            {c["ticker"]: cap_room.meta_of(c, is_etf=c["is_etf"], frame=frame) for c in cands}, links)
        res = db.allocate(dict(BR, basis=1e6), {}, allocs, cands,
                          rooms={"frame": frame, "meta": meta, "extra_committed": None})
        assert res["state"] == "ok"
        _closure_check(frame, cands, allocs, res["per_ticker"], meta)
        linked += bool(links["neighbours"])
        cuts += sum(1 for e in res["per_ticker"].values()
                    if e.get("cut_by") in db.ROOM_CUT_BY or e.get("exhausted_by") in db.ROOM_EXHAUSTED_BY)
        for e in res["per_ticker"].values():                        # the day and leverage rooms hold
            assert e["status"] != "sized" or e["dollars"] <= res["budget"] + 1e-6
        assert res["left"] >= 0 and res["leverage_left"] >= 0
    assert cuts > 100          # firing control: the rooms actually bound in this corpus
    assert linked > 100        # and OQ3 links were in play


# ═══ test 14: the rec-code tables ═════════════════════════════════════════════
def _room_entries():
    held_g = {"status": "budget_exhausted", "exhausted_by": "group_room", "room_label": "the A, B group",
              "room_cap": GROUP_CEILING, "room_at_cap": False, "room_worst": False, "room_holders": []}
    held_s = {"status": "budget_exhausted", "exhausted_by": "sector_floor", "floor_shares": 1,
              "uncapped_shares": 10, "room_label": "Tech", "room_cap": SECTOR_CEILING,
              "room_at_cap": False, "room_worst": False, "room_holders": []}
    cut_g = {"status": "budget_partial", "shares": 2, "dollars": 200.0, "uncapped_shares": 4,
             "cut_by": "group", "room_label": "the A, B group", "room_cap": GROUP_CEILING,
             "room_worst": False}
    cut_s = {"status": "budget_partial", "shares": 2, "dollars": 200.0, "uncapped_shares": 4,
             "cut_by": "sector", "room_label": "Tech", "room_cap": SECTOR_CEILING,
             "room_worst": False}
    return held_g, held_s, cut_g, cut_s


def test_14_a_room_cut_sizing_yields_the_room_code_in_both_tables():
    held_g, held_s, cut_g, cut_s = _room_entries()
    base = _sz(4, 100.0)
    for entry, code in ((held_g, hr.BUDGET_GROUP_HELD), (held_s, hr.BUDGET_SECTOR_HELD),
                        (cut_g, hr.BUDGET_GROUP_CAPPED), (cut_s, hr.BUDGET_SECTOR_CAPPED)):
        sz = db.apply_to_sizing(base, entry)
        assert code in hr.BUDGET_CODES
        # the generic flag a room cut also sets stays set, and the room code still wins
        assert (sz.get("budget_exhausted") or sz.get("budget_capped")) is True
        assert bv.rec_budget_state(sz) == code
    assert (hr.BUDGET_GROUP_HELD, hr.BUDGET_SECTOR_HELD, hr.BUDGET_GROUP_CAPPED,
            hr.BUDGET_SECTOR_CAPPED) == ("budget_group_held", "budget_sector_held",
                                         "budget_group_capped", "budget_sector_capped")


def test_14_precedence_room_held_before_exhausted_and_room_capped_before_capped():
    codes = list(hr.BUDGET_CODES)
    assert codes.index(hr.BUDGET_GROUP_HELD) < codes.index(hr.BUDGET_EXHAUSTED)
    assert codes.index(hr.BUDGET_SECTOR_HELD) < codes.index(hr.BUDGET_EXHAUSTED)
    assert codes.index(hr.BUDGET_GROUP_CAPPED) < codes.index(hr.BUDGET_PARTIAL)
    assert codes.index(hr.BUDGET_SECTOR_CAPPED) < codes.index(hr.BUDGET_PARTIAL)
    assert len(set(codes)) == len(codes) == 10
    both = {"budget_exhausted": True, "budget_room_held": True, "budget_room_kind": "sector"}
    assert bv.rec_budget_state(both) == hr.BUDGET_SECTOR_HELD
    both = {"budget_capped": True, "budget_room_capped": True, "budget_room_kind": "group"}
    assert bv.rec_budget_state(both) == hr.BUDGET_GROUP_CAPPED
    assert bv.rec_budget_state({"budget_unknown": True, "budget_room_held": True,
                                "budget_room_kind": "group"}) == hr.BUDGET_UNKNOWN
    assert bv.rec_budget_state({"budget_leverage_held": True, "budget_room_held": True,
                                "budget_room_kind": "group"}) == hr.BUDGET_LEVERAGE_HELD


_LEGACY_FLAGS = ("budget_unknown", "budget_leverage_held", "budget_exhausted",
                 "budget_leverage_capped", "budget_capped", "budget_reserved")


_ROOM_FLAGS = ("budget_room_held", "budget_room_capped")


def test_14_the_three_rec_tables_are_equal_including_the_room_codes():
    # C5b moved the cron tuple: the app's table, the cron's table and `BUDGET_CODES` agree on every
    # flag combination, room flags included, for both kinds (room-held before exhausted, room-capped
    # before capped; the C5a pin of the gap is retired).
    flags = _LEGACY_FLAGS + _ROOM_FLAGS
    seen = set()
    for kind in ("group", "sector", None):
        for n in range(len(flags) + 1):
            for combo in itertools.combinations(flags, n):
                sz = {f: True for f in combo}
                if kind:
                    sz["budget_room_kind"] = kind
                a, c = bv.rec_budget_state(sz), cr._rec_budget_state(sz)
                assert a == c, (kind, combo)
                if a is not None:
                    seen.add(a)
    assert seen == set(hr.BUDGET_CODES)
    assert cr._rec_budget_state({"budget_room_held": True, "budget_room_kind": "group",
                                 "budget_exhausted": True}) == hr.BUDGET_GROUP_HELD
    assert cr._rec_budget_state({"budget_room_capped": True, "budget_room_kind": "sector",
                                 "budget_capped": True}) == hr.BUDGET_SECTOR_CAPPED


# ═══ test 15: wording ═════════════════════════════════════════════════════════
_FORBIDDEN = ("consider", "awareness", "may", "informational", "$", "**")


def _room_texts():
    out = []
    for code in (hr.BUDGET_GROUP_HELD, hr.BUDGET_SECTOR_HELD):
        for ctx in ({}, {"by": "floor", "n": 1, "m": 10}, {"at_cap": True, "label": "Tech"},
                    {"label": "Tech", "used": True,
                     "holders": [{"ticker": "CVX", "shares": 6}, {"ticker": "WCC", "shares": None}]},
                    {"label": "Tech", "used": False},
                    {"label": "Tech", "used": True, "worst": True}):
            out.append((code, ctx, hr.budget_note(code, ctx)))
    for code in (hr.BUDGET_GROUP_CAPPED, hr.BUDGET_SECTOR_CAPPED):
        for ctx in ({}, {"n": 1, "m": 4, "label": "Tech"}, {"n": 3, "m": 4, "worst": True}):
            out.append((code, ctx, hr.budget_note(code, ctx)))
    for kind in ("group", "sector"):
        for by in ("room", "floor"):
            out.append((kind, by, hr.room_unsized_why(kind, by)))
    return out


def test_15_room_texts_are_plain_decisions_with_limits_from_the_constants():
    for _c1, _c2, text in _room_texts():
        assert text and not text.lower().startswith("none")
        for bad in _FORBIDDEN:
            assert bad not in text.lower(), (bad, text)
    for code, ctx, text in _room_texts():
        if code in (hr.BUDGET_SECTOR_HELD, hr.BUDGET_SECTOR_CAPPED, "sector"):
            assert f"{SECTOR_CEILING:g}% sector cap" in text, text
        if code in (hr.BUDGET_GROUP_HELD, hr.BUDGET_GROUP_CAPPED, "group"):
            assert f"{GROUP_CEILING:g}% group cap" in text, text
    assert f"under {FLOOR_PCT}% of its full size" in hr.budget_note(
        hr.BUDGET_SECTOR_HELD, {"by": "floor", "n": 1, "m": 10})
    assert f"under {FLOOR_PCT}% of its full size" in hr.room_unsized_why("sector", "floor")
    assert hr.room_unsized_why("group", "room").endswith("is under one share")
    # a cap passed in is the one printed (the entry carries it), else the constant
    assert "40% sector cap" in hr.budget_note(hr.BUDGET_SECTOR_CAPPED, {"cap": 40.0, "n": 1, "m": 2})


def test_15_the_three_held_notes_and_the_capped_note_and_the_worst_wording():
    g = hr.BUDGET_GROUP_HELD
    assert hr.budget_note(g, {"at_cap": True, "label": "the A, B group"}) == (
        f"Not buying today: the A, B group is at or above your {GROUP_CEILING:g}% group cap "
        "at today's prices.")
    used = hr.budget_note(g, {"label": "the A, B group", "used": True, "holders": [
        {"ticker": "CVX", "shares": 6}, {"ticker": "WCC", "shares": None}]})
    assert used == (f"Not buying today: today's other buys in the A, B group use the room left under "
                    f"your {GROUP_CEILING:g}% group cap. Emailed, not logged yet: CVX 6 sh, WCC.")
    # nothing bought today is in the bucket: the holdings alone leave under one share, and the note
    # must not blame other buys (BLOCKING 2 of the C5a review)
    alone = hr.budget_note(hr.BUDGET_SECTOR_HELD, {"label": "Tech", "used": False})
    assert alone == (f"Not buying today: the room left in Tech under your {SECTOR_CEILING:g}% sector "
                     "cap is under one share.")
    assert "other buys" not in alone
    assert hr.budget_note(hr.BUDGET_SECTOR_HELD, {"label": "Tech"}) == alone      # unset reads False
    assert hr.budget_note(g, {"by": "floor", "n": 1, "m": 10, "label": "the A, B group"}) == (
        f"Not buying today: the room left in the A, B group under your {GROUP_CEILING:g}% group cap "
        f"buys only 1 of its 10 shares, under {FLOOR_PCT}% of its full size.")
    cap = hr.budget_note(hr.BUDGET_SECTOR_CAPPED, {"n": 1, "m": 4, "label": "Tech"})
    assert cap == (f"Buy 1 share, not 4: cut so Tech stays at or under your "
                   f"{SECTOR_CEILING:g}% sector cap.")
    worst = hr.budget_note(hr.BUDGET_GROUP_CAPPED, {"n": 3, "m": 5, "worst": True,
                                                    "label": "the group it could join (A, B)"})
    assert worst == (f"Buy 3 shares, not 5: cut so the group it could join (A, B) stays at or under "
                     f"your {GROUP_CEILING:g}% group cap. This counts today's other emailed buys as "
                     "if they were in this group.")


def test_15_a_worst_case_set_label_reads_the_group_it_could_join():
    rows = [("A", 2000.0, "Tech"), ("B", 1000.0, "Tech"), ("Y", 7000.0, "Energy")]
    cand = _c("T", 80, 4, 100.0, sector="Comm", group=["A", "B"], worst=True)
    cand["price"] = 400.0                                                          # 1,600 > 500 room
    cand["sizing"] = _sz(4, 400.0)
    e = _run([cand], rows)["per_ticker"]["T"]
    assert e["room_label"] == "the group it could join (A, B, T)"
    plain = _c("T", 80, 4, 400.0, sector="Comm", group=["A", "B"])
    assert _run([plain], rows)["per_ticker"]["T"]["room_label"] == "the A, B, T group"


def test_15_the_card_email_and_scorecard_branches_read_the_room_not_the_day_budget():
    held_g, held_s, cut_g, cut_s = _room_entries()
    base = _sz(4, 100.0)
    for entry in (held_g, held_s, cut_g, cut_s):
        sz = db.apply_to_sizing(base, entry)
        note = hr.room_note_from_sizing(sz)
        assert note and bv.card_note(sz, "pick") == note and bv.card_note(sz, "add") == note
        assert "today's new-position budget" not in note and "Sized from what's left" not in note
        assert html.escape(note) in notify._budget_notes(sz)
        assert budget_room.limited_sizing(sz) is False
    sz = db.apply_to_sizing(base, held_s)
    assert bv.unsized_reason(sz) == hr.room_unsized_why("sector", "floor", SECTOR_CEILING)
    assert bv.unsized_reason(db.apply_to_sizing(base, held_g)) == (
        f"the room left under your {GROUP_CEILING:g}% group cap is under one share")
    assert hr.room_note_from_sizing({"shares": 3}) is None
    ex = db.BUDGET_EXHAUSTED
    assert entry_day_view.scorecard_no_size_text(ex, False, exhausted_by="group_room") == (
        f"— (not buying today: the room left under your {GROUP_CEILING:g}% group cap is under one share)")
    assert entry_day_view.scorecard_no_size_text(ex, False, exhausted_by="sector_floor") == (
        f"— (not buying today: the room left under your {SECTOR_CEILING:g}% sector cap buys under "
        f"{FLOOR_PCT}% of its full size)")
    assert entry_day_view.scorecard_no_size_text(ex, False) == "— (no size today: budget used)"


def test_15_buy_size_why_names_the_room_not_the_day_budget():
    plan = {"state": "ok", "summary": {"left": 50.0}}
    ask = {"ask": {"price": 100.0}}
    row = {"status": "budget_exhausted", "exhausted_by": "sector_room", "room_label": "Tech",
           "room_cap": SECTOR_CEILING, "room_at_cap": False, "room_worst": False,
           "room_holders": []}
    assert buy_size._why(plan, row, ask, "T") == (
        f"the room left under your {SECTOR_CEILING:g}% sector cap is under one share")
    plain = {"status": "budget_exhausted"}
    assert buy_size._why(plan, plain, ask, "T") == "today's room left is less than one share of T"


def test_the_room_flags_are_not_the_day_budgets_room():
    assert "budget_room_held" in budget_room._NOT_THE_ROOM
    assert "budget_room_capped" in budget_room._NOT_THE_ROOM
    for eb in db.ROOM_EXHAUSTED_BY:
        assert budget_room.limited_status(db.BUDGET_EXHAUSTED, eb) is False
    for cb in db.ROOM_CUT_BY:
        assert budget_room.limited_status(db.BUDGET_PARTIAL, None, cb) is False
    assert budget_room.limited_status(db.BUDGET_EXHAUSTED) is True                  # control


# ═══ the Watchlist relay in budget_view._plan ═════════════════════════════════
_COLS = ["traded_at", "action", "ticker", "shares", "price"]
_INPUTS = {"gross_book": 14000.0, "net_capital": 10000.0, "basis_state": "levered",
           "cash_balance": -4000.0, "cash_as_of": "2026-10-16T13:45:00+00:00"}
_TODAY = date(2026, 10, 16)
_NOW = pd.Timestamp("2026-10-16T15:00:00Z").to_pydatetime()


def _ask(tk, comp, shares):
    return {"ticker": tk, "composite": comp, "price": 100.0,
            "ps": {"shares": shares, "risk_budget": 100.0, "actual_risk": shares * 4.0,
                   "risk_per_share": 4.0, "total_cost": shares * 100.0, "portfolio_pct": 5.0,
                   "risk_pct_actual": 0.5, "ceiling_pct": 15.0, "ceiling_capped": False,
                   "uncapped_shares": shares, "uncapped_pct": 17.1, "capital_capped": False,
                   "capital_pct": float(shares)}}


def test_the_plan_relay_carries_the_room_from_the_watchlist_to_analysis(monkeypatch):
    cache = bv.postpass({"grow_today": {"tone": "bull", "new_picks": [], "add_positions": [],
                                        "overflow_picks": []}},
                        _INPUTS, pd.DataFrame(columns=_COLS), {}, _TODAY, _NOW)["cache"]
    frame = _frame([("X", 3000.0, "Tech"), ("Y", 7000.0, "Energy")])           # Tech room 500
    meta = {"W1": {"sector": "Tech", "group": None}, "W2": {"sector": "Tech", "group": None}}
    real = db.allocate
    monkeypatch.setattr(
        db, "allocate",
        lambda *a, **k: real(*a, **{**k, "rooms": {"frame": frame, "meta": meta,
                                                   "extra_committed": None}}))

    def plan(asks, **kw):
        return bv.plan_downstream(_INPUTS, pd.DataFrame(columns=_COLS), {}, cache, _TODAY, _NOW,
                                  asks, **kw)

    asks = [_ask("W1", 90, 4), _ask("W2", 80, 20)]
    wl = plan(asks)["results"]
    assert wl["W1"]["status"] == "sized"
    w2 = wl["W2"]                                  # 100 dollars left of 500 buys 1 of 20: the floor
    assert w2["status"] == "budget_exhausted" and w2["exhausted_by"] == "sector_floor"
    assert (w2["floor_shares"], w2["uncapped_shares"]) == (1, 20)
    assert w2["room_label"] == "Tech" and w2["room_cap"] == SECTOR_CEILING
    assert w2["room_used"] is True                 # W1's size is in the room
    assert w2["note"] == hr.budget_note(hr.BUDGET_SECTOR_HELD, {
        "by": "floor", "n": 1, "m": 20, "label": "Tech", "cap": SECTOR_CEILING})
    assert "buys only 1 of its 20 shares" in w2["note"] and "in Tech" in w2["note"]
    an = plan([_ask("W2", 80, 20)], mirror_gt=True, independent=True, need_wl=True,
              wl_cache=bv.wl_plan_cache(asks, _TODAY, 7), epoch=7)["results"]["W2"]
    assert an["status"] == "budget_exhausted" and an["ps"] is None
    assert an["exhausted_by"] == "sector_floor" and an["note"] == w2["note"]
    # a partial the room cut: scaled size, the room flag, the room note
    meta["W3"] = {"sector": "Tech", "group": None}
    part = plan([_ask("W3", 70, 6)])["results"]["W3"]
    assert part["status"] == "budget_partial" and part["cut_by"] == "sector"
    assert part["ps"]["budget_room_capped"] is True and part["ps"]["budget_capped"] is True
    assert part["note"] == hr.budget_note(hr.BUDGET_SECTOR_CAPPED, {
        "n": 5, "m": 6, "label": "Tech", "cap": SECTOR_CEILING})
    assert "leverage_max" not in part
    assert plan([_ask("W3", 70, 6)])["summary"]["limited"] is False


# ═══ test 16: group_cap's hi_set and the stamp ════════════════════════════════
def _rets(seed, n):
    return np.random.default_rng(seed).normal(0.0, 0.01, n)


def _closes(ret, end=END):
    idx = pd.bdate_range(end=end, periods=len(ret) + 1)
    return pd.Series(100.0 * np.cumprod(1.0 + np.concatenate([[0.0], ret])), index=idx)


def _entry(series, key="df"):
    return {key: pd.DataFrame({"Close": series})}


def _book(families, n=200, noise=0.1, short=None):
    data = {}
    for fi, fam in enumerate(families):
        base = _rets(1000 + fi, n)
        for ti, t in enumerate(fam):
            r = base + noise * _rets(5000 + 17 * fi + ti, n) if len(fam) > 1 else base
            s = _closes(r)
            if short and t in short:
                s = s.iloc[-short[t]:]
            data[t] = _entry(s)
    return data


def _cand_book():
    # F1 = {ANT, CRWD}, F2 = {SNDK}, F3 = {OKTA, X}, F4 = {Y}
    return _book([["ANT", "CRWD"], ["SNDK"], ["OKTA", "X"], ["Y"]])


def _cand_like(fam_seeds, n=200, noise=0.05, seed=9000, bars=None):
    base = sum(_rets(1000 + fi, n) for fi in fam_seeds)
    s = _closes(base + noise * _rets(seed, n))
    if bars:
        s = s.iloc[-bars:]
    return _entry(s)


def _read(data, weights, today=MON):
    return gc.read(data, list(data), weights, today)


def _fill(data, weights, rest=0.5):
    out = dict(weights)
    for t in data:
        out.setdefault(t, rest)
    return out


def _hi_sum(d, weights):
    return sum(weights[t] for t in d["hi_set"])


def test_16_hi_set_matches_the_tickers_behind_hi_in_every_candidate_branch():
    data = _cand_book()
    w = _fill(data, {"ANT": 10.0, "CRWD": 10.0, "SNDK": 20.0, "OKTA": 1.0, "X": 1.0})
    r = _read(data, w)
    d = gc.decide(r, "NEW", held=False, candidate=_cand_like([1]))           # linked to SNDK
    assert d["decision"] == gc.CLEAR and d["hi_set"] == ["SNDK"]
    assert _hi_sum(d, w) == pytest.approx(d["hi"])
    free = gc.decide(r, "FREE", held=False, candidate=_entry(_closes(_rets(77, 200))))
    assert free["decision"] == gc.CLEAR and free["hi_set"] is None and free["hi"] == 0.0
    w2 = _fill(data, {"ANT": 10.0, "CRWD": 10.0, "SNDK": 35.0, "OKTA": 1.0, "X": 1.0})
    held = gc.decide(_read(data, w2), "NEW", held=False, candidate=_cand_like([1]))
    assert held["decision"] == gc.HELD and held["hi_set"] == ["SNDK"]        # the HELD branch too
    # bridging two groups: every held name of both
    data2 = _cand_book()
    r0, r1 = _rets(1000, 200), _rets(1001, 200)
    data2["ANT"] = _entry(_closes(r0 + 0.3 * r1 + 0.1 * _rets(5000, 200)))
    data2["CRWD"] = _entry(_closes(r0 + 0.3 * r1 + 0.1 * _rets(5001, 200)))
    data2["SNDK"] = _entry(_closes(r1 + 0.3 * r0))
    w3 = _fill(data2, {"ANT": 10.0, "CRWD": 10.0, "SNDK": 14.0, "OKTA": 1.0, "X": 1.0})
    br = gc.decide(_read(data2, w3), "BR", held=False, candidate=_cand_like([0, 1]))
    assert br["hi_set"] == ["ANT", "CRWD", "SNDK"] and _hi_sum(br, w3) == pytest.approx(br["hi"])


def test_16_hi_set_is_the_whole_book_while_a_holding_or_a_pair_is_unmeasured():
    data = _cand_book()
    w = _fill(data, {"ANT": 10.0, "CRWD": 10.0, "SNDK": 5.0, "OKTA": 1.0, "X": 1.0, "Y": 1.0})
    r = _read(data, w)
    young = gc.decide(r, "IPO", held=False, candidate=_cand_like([1], bars=10))   # every pair unmeasured
    assert young["decision"] == gc.CLEAR
    assert young["hi_set"] == ["ANT", "CRWD", "OKTA", "SNDK", "X", "Y"]
    assert _hi_sum(young, w) == pytest.approx(young["hi"])
    nd = gc.decide(r, "NODATA", held=False, candidate=None)
    assert nd["hi_set"] == ["ANT", "CRWD", "OKTA", "SNDK", "X", "Y"]
    assert gc.room_stamp(young)["worst"] is True and gc.room_stamp(young)["set"] == young["hi_set"]
    data_y = _book([["ANT", "CRWD"], ["X"], ["YNG"]], short={"YNG": 10})
    wy = {"ANT": 10.0, "CRWD": 10.0, "X": 4.0, "YNG": 10.0}
    ry = _read(data_y, wy)
    for t in ("ANT", "X", "YNG"):                                              # adds, unmeasured book
        d = gc.decide(ry, t, held=True)
        assert d["hi_set"] == ["ANT", "CRWD", "X", "YNG"] and _hi_sum(d, wy) == pytest.approx(d["hi"])


def test_16_an_add_carries_its_component_and_a_singleton_add_is_just_itself():
    data = _book([["ANT", "CRWD"], ["X"], ["Y"]])
    w = _fill(data, {"ANT": 10.0, "CRWD": 10.0, "X": 5.0})
    r = _read(data, w)
    d = gc.decide(r, "ANT", held=True)
    assert d["decision"] == gc.CLEAR and d["hi_set"] == ["ANT", "CRWD"]
    assert _hi_sum(d, w) == pytest.approx(d["hi"])
    s = gc.decide(r, "X", held=True)
    assert s["decision"] == gc.CLEAR and s["hi_set"] == ["X"]                   # a singleton add: {t}
    w2 = _fill(data, {"ANT": 20.0, "CRWD": 15.0})
    firm = gc.decide(_read(data, w2), "ANT", held=True)
    assert firm["decision"] == gc.HELD and firm["hi_set"] == ["ANT", "CRWD"]
    assert gc.decide(r, "NOPE", held=True)["hi_set"] == ["NOPE"]                # not in the read
    assert gc.decide(None, "X", held=True)["hi_set"] is None                    # unread: nothing behind it
    assert gc.decide({"state": "not_applicable"}, "X", held=False)["hi_set"] is None


def test_16_room_stamp_only_for_a_clear_decision_and_never_reads_none_as_no_group():
    data = _cand_book()
    w = _fill(data, {"ANT": 10.0, "CRWD": 10.0, "SNDK": 20.0})
    r = _read(data, w)
    ok = gc.decide(r, "NEW", held=False, candidate=_cand_like([1]))
    assert gc.room_stamp(ok, "2026-12-18") == {"set": ["SNDK"], "as_of": "2026-12-18", "worst": False}
    free = gc.decide(r, "FREE", held=False, candidate=_entry(_closes(_rets(77, 200))))
    assert gc.room_stamp(free)["set"] is None
    w2 = _fill(data, {"ANT": 10.0, "CRWD": 10.0, "SNDK": 35.0})
    assert gc.room_stamp(gc.decide(_read(data, w2), "NEW", held=False,
                                   candidate=_cand_like([1]))) is None          # held: no stamp
    assert gc.room_stamp(gc.decide(None, "A", held=False)) is None              # unread
    assert gc.room_stamp("junk") is None
    # and a name without a stamp reads UNKNOWN downstream, never "no group"
    assert cap_room.meta_of({"ticker": "A", "sector": "T"}, is_etf=False)["group"] is UNKNOWN


# ═══ OQ3: candidates that move together are one group ═══════════════════════
def _chain_data():
    data = _cand_book()
    r1, rA = _rets(1001, 200), _rets(7001, 200)
    a = _entry(_closes(r1 + rA + 0.02 * _rets(8001, 200)))                      # links SNDK and B
    b = _entry(_closes(rA + 0.02 * _rets(8002, 200)))                           # links only A
    return data, a, b


def test_oq3_pair_link_agrees_with_the_group_reads_own_pair_rule():
    data, a, b = _chain_data()
    assert gc.pair_link(a, b, MON)["state"] == "linked"
    assert gc.pair_link(a, data["SNDK"], MON)["state"] == "linked"
    assert gc.pair_link(b, data["SNDK"], MON)["state"] == "clear"
    free = _entry(_closes(_rets(77, 200)))
    assert gc.pair_link(free, a, MON) == {"state": "clear", "corr": None}
    assert gc.pair_link(_cand_like([1], bars=10), a, MON)["state"] == "unmeasured"
    assert gc.pair_link(None, a, MON)["state"] == "unmeasured"
    assert gc.pair_link("junk", a, MON)["state"] == "unmeasured"
    # parity: with `b2` held, the group read's candidate decision links the same pairs
    for cand, other, want in ((a, b, "linked"), (b, data["SNDK"], "clear"), (free, a, "clear")):
        held = dict(data)
        held["OTHER"] = other
        r = _read(held, _fill(held, {}))
        d = gc.decide(r, "CAND", held=False, candidate=cand)
        assert (("OTHER" in [t for t, _c in d["linked_to"]]) == (want == "linked")), want
        got = gc.pair_link(cand, other, MON)
        assert got["state"] == want
        if want == "linked":
            assert got["corr"] == dict(d["linked_to"])["OTHER"]


def test_oq3_link_candidates_gives_direct_neighbours_and_apply_links_adds_only_their_tickers():
    data, a, b = _chain_data()
    free = _entry(_closes(_rets(77, 200)))
    bundles = {"A": a, "B": b, "F": free}
    links = cap_room.link_candidates(["A", "B", "F"], bundles, MON)
    assert links == {"neighbours": {"A": ["B"], "B": ["A"]}, "components": [["A", "B"]],
                     "worst": []}
    sat = cap_room.link_candidates(["A", "B", "F"], bundles, SAT)               # weekend: Friday's bars
    assert sat == links
    meta = {"A": {"sector": "Health", "group": frozenset({"SNDK"}), "group_worst": False},
            "B": {"sector": "Comm", "group": None, "group_worst": False},
            "F": {"sector": "Fin", "group": None, "group_worst": False}}
    merged = cap_room.apply_links(meta, links)
    assert merged["A"]["group"] == frozenset({"SNDK", "B"})
    assert merged["B"]["group"] == frozenset({"A"})        # A's ticker only, never SNDK (A may stay unbought)
    assert merged["F"]["group"] is None
    assert meta["B"]["group"] is None                                           # input never mutated
    # an unread name stays unread and adds nothing
    meta2 = dict(meta, B={"sector": "Comm", "group": UNKNOWN, "group_worst": False})
    assert cap_room.apply_links(meta2, links)["B"]["group"] is UNKNOWN
    assert cap_room.apply_links(meta2, links)["A"]["group"] == frozenset({"SNDK", "B"})


def test_oq3_an_unmeasured_pair_merges_as_the_worst_case_and_is_flagged():
    data, a, b = _chain_data()
    young = _cand_like([1], bars=10)
    links = cap_room.link_candidates(["A", "YNG"], {"A": a, "YNG": young}, MON)
    assert links["components"] == [["A", "YNG"]] and links["worst"] == ["A", "YNG"]
    assert links["neighbours"] == {"A": ["YNG"], "YNG": ["A"]}
    meta = {"A": {"sector": "T", "group": None, "group_worst": False},
            "YNG": {"sector": "T", "group": None, "group_worst": False}}
    assert cap_room.apply_links(meta, links)["YNG"]["group_worst"] is True
    empty = {"neighbours": {}, "components": [], "worst": []}
    assert cap_room.link_candidates(["A"], {"A": a}, MON) == empty
    assert cap_room.link_candidates(None, None, MON) == empty


def _oq3_world(a_first):
    """SNDK (held) is 30% of a 10,000 book; A links SNDK and B, B links only A. Each wants 60 shares
    at 10 (600 dollars); SNDK's group has 500 dollars of room."""
    data, a, b = _chain_data()
    w = _fill(data, {"SNDK": 30.0, "ANT": 2.0, "CRWD": 2.0, "OKTA": 1.0, "X": 1.0, "Y": 1.0})
    rd = _read(data, w)
    stamps = {}
    for tk, bundle in (("A", a), ("B", b)):
        d = gc.decide(rd, tk, held=False, candidate=bundle)
        assert d["decision"] == gc.CLEAR
        stamps[tk] = gc.room_stamp(d)
    assert stamps["A"]["set"] == ["SNDK"] and stamps["B"]["set"] is None
    # the frame the weights describe: gross 10,000, SNDK 30%, the rest of the read's names at their
    # weights, one filler holding (outside the read) making up the book
    rows = [(t, 100.0 * w[t], "Tech" if t == "SNDK" else "Energy") for t in data]
    rows.append(("FILL", 10000.0 - sum(r[1] for r in rows), "Fin"))
    sndk_mv = next(r[1] for r in rows if r[0] == "SNDK")
    room = GROUP_CEILING / 100.0 * 10000.0 - sndk_mv                              # SNDK's group room
    assert room == pytest.approx(500.0)

    def cand(tk, comp, sector):
        return {"ticker": tk, "composite": comp, "momentum": 50.0, "is_etf": False,
                "price": 10.0, "sizing": _sz(60, 10.0), "sector": sector,
                "group_room": stamps[tk]}

    cands = {"A": cand("A", 90 if a_first else 70, "Health"),
             "B": cand("B", 70 if a_first else 90, "Comm")}
    fr = _frame(rows)
    links = cap_room.link_candidates(["A", "B"], {"A": a, "B": b}, MON)

    def run(names, *, linked=True, allocs=None):
        cs = [cands[n] for n in names]
        plain = {c["ticker"]: cap_room.meta_of(c, is_etf=False, frame=fr) for c in cs}
        meta = cap_room.apply_links(plain, links) if linked else plain
        res = db.allocate(dict(BR, basis=1e6), {}, allocs or {}, cs,
                          rooms={"frame": fr, "meta": meta, "extra_committed": None})
        return res["per_ticker"]

    return run, room


def test_oq3_a_first_sizes_a_into_the_room_then_charges_b_to_sndks_group():
    run, room = _oq3_world(True)
    plain = run(["A", "B"], linked=False)
    assert plain["B"]["status"] in ("sized", "budget_partial")                 # B ran past the room
    per = run(["A", "B"])
    a, b = per["A"], per["B"]
    assert a["status"] == "budget_partial" and a["shares"] == 50 and a["cut_by"] == "group"
    assert a["dollars"] <= room + 1e-6
    assert b["status"] == "budget_exhausted" and b["exhausted_by"] == "group_room"
    assert b["room_used"] is True                                              # A's size is in the room


def test_oq3_b_first_gets_the_full_size_and_a_is_the_one_cut():
    run, room = _oq3_world(False)
    per = run(["A", "B"])
    b, a = per["B"], per["A"]
    assert b["status"] == "sized" and b["shares"] == 60                        # B's own bucket fits
    assert a["status"] == "budget_exhausted" and a["exhausted_by"] == "group_room"
    assert a["room_used"] is True


def test_oq3_an_unbought_a_takes_nothing_from_b():
    run, room = _oq3_world(False)
    # A released ("Not buying today"): nothing of A is bought, so B's linked-only-to-A set adds nothing
    row = _alloc("A", 5, 10.0, sector="Health", group=["SNDK"], released_at="2026-12-21T14:00:00+00:00")
    per = run(["B"], allocs={"A": row})
    assert per["B"]["status"] == "sized" and per["B"]["shares"] == 60
    # and A simply not in the run: the same
    assert run(["B"])["B"]["shares"] == 60


def test_oq3_a_name_between_two_others_does_not_merge_them_when_it_is_not_bought():
    # A-Z-B: Z is linked to both but is not bought, so A and B stay two buckets
    rows = [("X", 3000.0, "Tech"), ("FILL", 7000.0, "Fin")]
    fr = _frame(rows)
    ca = _c("A", 90, 60, 10.0, sector="Health", group=["X"])                   # X group room 500
    cb = _c("B", 80, 60, 10.0, sector="Comm", group=None)
    plain = {c["ticker"]: cap_room.meta_of(c, is_etf=False, frame=fr) for c in (ca, cb)}
    links = {"neighbours": {"A": ["Z"], "Z": ["A", "B"], "B": ["Z"]}, "components": [["A", "B", "Z"]],
             "worst": []}
    meta = cap_room.apply_links(plain, links)
    assert meta["A"]["group"] == frozenset({"X", "Z"}) and meta["B"]["group"] == frozenset({"Z"})
    per = db.allocate(dict(BR, basis=1e6), {}, {}, [ca, cb],
                      rooms={"frame": fr, "meta": meta, "extra_committed": None})["per_ticker"]
    assert per["A"]["status"] == "budget_partial" and per["A"]["shares"] == 50     # X's 500 of room
    assert per["B"]["status"] == "sized" and per["B"]["shares"] == 60              # not charged to X


def test_oq3_a_pair_bridging_two_held_groups_charges_the_second_buy_to_both():
    rows = [("X", 2000.0, "Tech"), ("Y", 1500.0, "Energy"), ("FILL", 6500.0, "Fin")]
    fr = _frame(rows)
    ca = _c("A", 90, 50, 10.0, sector="Health", group=["X"])
    cb = _c("B", 80, 60, 10.0, sector="Comm", group=["Y"])
    plain = {c["ticker"]: cap_room.meta_of(c, is_etf=False, frame=fr) for c in (ca, cb)}
    links = {"neighbours": {"A": ["B"], "B": ["A"]}, "components": [["A", "B"]], "worst": []}
    meta = cap_room.apply_links(plain, links)
    per = db.allocate(dict(BR, basis=1e6), {}, {}, [ca, cb],
                      rooms={"frame": fr, "meta": meta, "extra_committed": None})["per_ticker"]
    # A alone with X: 2000 + 500 fits; B then joins X + A + Y: 2000 + 500 + 1500 + 600 is over the cap
    assert per["A"]["status"] == "sized" and per["A"]["shares"] == 50
    assert per["B"]["status"] == "budget_exhausted" and per["B"]["exhausted_by"] == "group_room"


def test_is_blank_sector_reads_other_in_any_case():
    for name in ("Other", "other", "OTHER", "", "nan", "None"):
        assert cap_room._is_blank_sector(name) is True, name
    assert cap_room._is_blank_sector("Tech") is False


# ═══ misc: post_buy, the ledger's failure modes, the gate file ═══════════════
def test_post_buy_percentages_use_the_gross_after_the_buy():
    f = _frame(TECH_34)
    p = cap_room.post_buy(f, "N", "Tech", ["X"], 1000.0)
    assert p["state"] == "ok" and p["gross_after"] == pytest.approx(11000.0)
    assert p["sector"] == pytest.approx((3400.0 + 1000.0) / 11000.0 * 100)
    assert p["group"] == pytest.approx((3400.0 + 1000.0) / 11000.0 * 100)
    e = cap_room.post_buy(f, "N", None, None, 500.0)
    assert e["sector"] is None and e["group"] is None
    # a buy sized to the room lands at or under the cap
    room = SECTOR_CEILING / 100.0 * 10000.0 - 3400.0
    assert cap_room.post_buy(f, "N", "Tech", None, room)["sector"] < SECTOR_CEILING
    for bad in (cap_room.post_buy(None, "N", "Tech", None, 1.0),
                cap_room.post_buy(f, "N", "Tech", None, -1.0),
                cap_room.post_buy(f, "", "Tech", None, 1.0)):
        assert bad == {"state": "unknown"}


def test_the_ledger_never_raises_and_says_when_it_could_not_be_built():
    assert cap_room.Ledger(None, {}, {}, {}).ok is False
    assert cap_room.build_ledger({"frame": None, "meta": {}}, {}, {}) is None
    assert cap_room.build_ledger(None, {}, {}) is None
    led = cap_room.build_ledger({"frame": _frame(TECH_34), "meta": {}}, {}, {})
    assert led is not None and led.ok
    r = led.room_for("T", {"sector": UNKNOWN, "group": UNKNOWN})                 # fails closed
    assert r["group"]["dollars"] == 0.0 and r["sector"]["dollars"] == 0.0
    assert led.room_for("T", {"sector": None, "group": None}) == {"group": None, "sector": None}


def test_cap_room_is_a_gate_file():
    # Tests read only suite inputs (docs/review-policy.md is not one), so the policy-doc reason
    # line is the author's checklist, not pinned here.
    sys.path.insert(0, str(_ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/cap_room.py" in p._GATE_FILES


def test_no_new_constant_the_limits_are_the_existing_ones():
    assert cap_room._CAP == {"group": GROUP_CEILING, "sector": SECTOR_CEILING}
    src = (_ROOT / "stock_analyzer" / "cap_room.py").read_text(encoding="utf-8")
    assert "35" not in src.replace("2026-12-24", "")                              # no typed limit
    assert copy.deepcopy(cap_room.EXEMPT_STAMP) == "(exempt)"

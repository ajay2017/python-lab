"""BuyWindowSplit Part 2 C3a-2: the budget half of the Watchlist lane (not wired to any page).

`daily_budget.candidate_sort_key` gains a `tier`; `budget_view.collect_candidates(include_lane=True)`
offers the lane's ENTER_NOW cards to `allocate`; `postpass` publishes `lane_tickers` (never in
`grow_tickers`); `_plan`'s one-share-count rule reads the union; `watchlist_lane.merge` and
`daily_briefing.lane_sizer` is the F-255 sizer `merge` takes (the briefing itself takes no lane).

The invariants pinned here: no tier anywhere = the order the key always gave; the default / None
paths are byte-identical; locked -> Grow -> Still Ready with an ETF last WITHIN a tier; an emailed
(locked) size is never re-sized and its room is charged; a lane name's room stamps reach the rooms;
a lane name is never a Grow Today ticker (G-40 / the R:R leg read `grow_tickers` only); the gate
ledger / G-32 shadow / reallocation targets never see a lane card; held and sold names never reach
the budget; the input order never changes a result.
"""
import ast
import copy
import datetime
import inspect
import itertools
import pathlib

import pandas as pd
import pytest

from stock_analyzer import budget_view as bv
from stock_analyzer import cap_room, entry_rr_hold, g32_shadow, gate_ledger, realloc_targets
from stock_analyzer import daily_budget as dbud
from stock_analyzer import watchlist_lane as wl
from stock_analyzer.constants import DAILY_NEW_POSITION_BUDGET_PCT
from stock_analyzer.daily_briefing import _position_size_for_render, build_daily_briefing, lane_sizer
from stock_analyzer.market_time import ET

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
_COLS = ["traded_at", "action", "ticker", "shares", "price"]
NO_TRADES = pd.DataFrame(columns=_COLS)
TODAY = datetime.date(2026, 10, 16)                      # a Friday
NOW = datetime.datetime(2026, 10, 16, 13, 50, tzinfo=datetime.timezone.utc)   # 09:50 ET
# net capital 10,000 -> day budget 4,000 (40%); the leverage room never binds these sizes
INPUTS = {"gross_book": 14000.0, "net_capital": 10000.0, "basis_state": "levered",
          "cash_balance": -4000.0, "cash_as_of": "2026-10-16T13:45:00+00:00"}
STAMP = {"set": None, "as_of": None, "worst": False}
BUDGET = 10000.0 * DAILY_NEW_POSITION_BUDGET_PCT / 100.0


def _sizing(shares, price=100.0):
    return {"shares": shares, "total_cost": round(shares * price, 2), "stop": 94.0,
            "uncapped_shares": shares}


def _pick(tk, comp, shares=24, price=100.0, etf=False, sector="Tech"):
    p = {"ticker": tk, "composite_score": comp, "score": 70.0, "price": price,
         "sector": sector, "group_room": dict(STAMP), "sizing": _sizing(shares, price)}
    if etf:
        p["asset_type"] = "etf"
    return p


def _lcard(tk, score, shares=24, price=100.0, *, tier=wl.TIER_STILL_READY, etf=False,
           sector="Tech", **kw):
    c = {"ticker": tk, "action": "ENTER_NOW", "score": score, "price": price, "stop": 94.0,
         "tier": tier, "tier_name": "locked" if tier == wl.TIER_LOCKED else "still_ready",
         "emailed": tier == wl.TIER_LOCKED, "reserved_shares": None, "reserved_dollars": None,
         "is_etf": etf, "sector": sector, "sector_exempt": etf, "group_room": dict(STAMP),
         "sizing": _sizing(shares, price)}
    c.update(kw)
    return c


def _lane(cards, state="ok"):
    return {"state": state, "cards": list(cards), "withdrawn": [], "no_decision": [],
            "cooled": [], "lane_tickers": sorted(c["ticker"] for c in cards), "banner": None}


def _brief(picks=(), lane=None, **grow_kw):
    g = {"tone": "bull", "new_picks": list(picks), "add_positions": [], "overflow_picks": []}
    g.update(grow_kw)
    if lane is not None:
        g["watchlist_lane"] = lane
    return {"act_today": [], "review_list": [], "grow_today": g}


def _post(brief, allocs=None, trades=NO_TRADES, port_df=cap_room.NOT_WIRED, price_map=None):
    return bv.postpass(brief, INPUTS, trades, {} if allocs is None else allocs, TODAY, NOW,
                       price_map, port_df=port_df)


def _per(out):
    return out["cache"]["per_ticker"]


def _lane_card(out, tk):
    return next(c for c in out["brief"]["grow_today"]["watchlist_lane"]["cards"]
                if c["ticker"] == tk)


# ═════════════════ 1. candidate_sort_key: the tier ═════════════════
def _legacy_key(c):
    """The key before C3a-2, spelled out."""
    def _neg(v):
        try:
            n = float(v)
        except (TypeError, ValueError):
            return float("inf")
        return float("inf") if n != n or n in (float("inf"), float("-inf")) else -n
    return (bool(c.get("is_etf")), _neg(c.get("composite")), _neg(c.get("momentum")),
            str(c.get("ticker") or "").upper())


def _legacy_pool():
    rows = []
    comps = [90, 90, 75.5, None, float("nan"), 60]
    moms = [70, None, 70, 70, 10, None]
    for i, (c, m) in enumerate(zip(comps, moms)):
        for etf in (False, True):
            rows.append({"ticker": f"t{i}{'e' if etf else 's'}", "composite": c, "momentum": m,
                         "is_etf": etf})
    rows.append({"ticker": "dup", "composite": 90, "momentum": 70, "is_etf": False})
    rows.append({"ticker": "DUP", "composite": 90, "momentum": 70, "is_etf": False})
    rows.append({})
    return rows


def test_no_tier_anywhere_sorts_exactly_as_the_old_key_did():
    pool = _legacy_pool()
    assert sorted(pool, key=dbud.candidate_sort_key) == sorted(pool, key=_legacy_key)
    for perm in itertools.islice(itertools.permutations(pool[:6]), 40):
        assert sorted(perm, key=dbud.candidate_sort_key) == sorted(perm, key=_legacy_key)


def test_tier_zero_and_an_unreadable_tier_read_as_no_tier():
    base = {"ticker": "A", "composite": 70, "momentum": 1, "is_etf": False}
    k0 = dbud.candidate_sort_key(base)
    for bad in (None, "x", float("nan"), float("inf"), [], {}):
        assert dbud.candidate_sort_key({**base, "tier": bad}) == k0
    assert dbud.candidate_sort_key({**base, "tier": 0}) == k0
    assert k0[0] == 0


def test_a_lower_tier_sorts_first_whatever_the_composite_or_the_etf_flag():
    locked = {"ticker": "L", "composite": 10, "is_etf": True, "tier": wl.TIER_LOCKED}
    grow = {"ticker": "G", "composite": 99, "is_etf": False}
    still = {"ticker": "S", "composite": 99, "is_etf": False, "tier": wl.TIER_STILL_READY}
    assert [c["ticker"] for c in sorted([still, grow, locked], key=dbud.candidate_sort_key)] == [
        "L", "G", "S"]


def test_an_etf_is_last_within_its_tier_and_composite_first_otherwise():
    rows = [{"ticker": "SE", "composite": 99, "is_etf": True, "tier": 1},
            {"ticker": "S2", "composite": 60, "is_etf": False, "tier": 1},
            {"ticker": "S1", "composite": 80, "is_etf": False, "tier": 1},
            {"ticker": "GE", "composite": 99, "is_etf": True},
            {"ticker": "G", "composite": 50, "is_etf": False}]
    assert [c["ticker"] for c in sorted(rows, key=dbud.candidate_sort_key)] == [
        "G", "GE", "S1", "S2", "SE"]


# ═════════════════ 2. collect_candidates(include_lane) ═════════════════
def test_default_and_false_are_byte_identical_whatever_the_grow_dict_carries():
    picks = [_pick("AAA", 80), _pick("BBB", 70, etf=True)]
    plain = _brief(picks)["grow_today"]
    laned = _brief(picks, lane=_lane([_lcard("LLL", 90)]))["grow_today"]
    base = bv.collect_candidates(plain)
    assert bv.collect_candidates(laned) == base
    assert bv.collect_candidates(laned, include_lane=False) == base
    assert bv.collect_candidates(plain, include_lane=True) == base       # no lane key: nothing added
    assert all("tier" not in c and "lane" not in c for c in base)


def test_include_lane_maps_an_enter_now_card_to_an_entry_candidate():
    card = _lcard("LLL", 88.0, 12, 50.0, tier=wl.TIER_LOCKED, sector="Health",
                  sector_exempt=False)
    out = bv.collect_candidates(_brief([_pick("AAA", 80)], lane=_lane([card]))["grow_today"],
                                include_lane=True)
    assert [c["ticker"] for c in out] == ["AAA", "LLL"]          # Grow Today's first
    lane = out[1]
    assert lane["composite"] == 88.0 and lane["momentum"] is None
    assert lane["is_etf"] is False and lane["price"] == 50.0
    assert lane["sizing"] == card["sizing"] and lane["tier"] == wl.TIER_LOCKED
    assert lane["lane"] is True
    assert lane["sector"] == "Health" and lane["sector_exempt"] is False
    assert lane["group_room"] == STAMP and lane["group_room"] is not card["group_room"]


def test_the_price_falls_back_to_the_price_map_then_the_sizing():
    card = _lcard("LLL", 80, 10, 100.0)
    del card["price"]
    g = _brief(lane=_lane([card]))["grow_today"]
    assert bv.collect_candidates(g, {"LLL": 77.0}, include_lane=True)[0]["price"] == 77.0
    assert bv.collect_candidates(g, include_lane=True)[0]["price"] == pytest.approx(100.0)


def test_only_an_ok_lane_with_enter_now_cards_offers_candidates():
    c = _lcard("LLL", 80)
    for state in ("closed", "held", "not_yet", "unread"):
        assert bv.collect_candidates(_brief(lane=_lane([c], state))["grow_today"],
                                     include_lane=True) == []
    held = _lcard("HLD", 80, action="ENTRY_HELD")
    out = bv.collect_candidates(_brief(lane=_lane([c, held]))["grow_today"], include_lane=True)
    assert [x["ticker"] for x in out] == ["LLL"]
    for bad in (None, "x", {"state": "ok"}, {"state": "ok", "cards": None},
                {"state": "ok", "cards": [c, "junk"]}):
        g = _brief()["grow_today"]
        g["watchlist_lane"] = bad
        assert bv.collect_candidates(g, include_lane=True) == []
        assert bv.lane_cards(g) is None


def test_a_name_grow_today_already_decided_is_not_offered_twice():
    g = _brief([_pick("AAA", 80)], lane=_lane([_lcard("AAA", 99), _lcard("BBB", 60)]))["grow_today"]
    out = bv.collect_candidates(g, include_lane=True)
    assert [c["ticker"] for c in out] == ["AAA", "BBB"]
    assert out[0].get("lane") is None and out[1]["lane"] is True


def test_a_card_without_a_tier_is_locked_when_emailed_else_still_ready():
    a = _lcard("AAA", 80, emailed=True)
    del a["tier"]
    b = _lcard("BBB", 80)
    del b["tier"]
    out = bv.collect_candidates(_brief(lane=_lane([a, b]))["grow_today"], include_lane=True)
    assert {c["ticker"]: c["tier"] for c in out} == {"AAA": wl.TIER_LOCKED, "BBB": wl.TIER_STILL_READY}


# ═════════════════ 3. postpass: order, tiers, never in grow_tickers ═════════════════
def test_locked_then_grow_then_still_ready_in_the_budget():
    # LOCK holds 1,000 of the 4,000; G takes 2,400; SR (the highest composite) gets what is left
    brief = _brief([_pick("G", 60)], lane=_lane([
        _lcard("SR", 95, tier=wl.TIER_STILL_READY),
        _lcard("LOCK", 50, tier=wl.TIER_LOCKED)]))
    out = _post(brief, allocs={"LOCK": {"shares": 10, "dollars": 1000.0}})
    per = _per(out)
    assert (per["LOCK"]["status"], per["LOCK"]["shares"]) == (dbud.BUDGET_RESERVED, 10)
    assert (per["G"]["status"], per["G"]["shares"]) == (dbud.SIZED, 24)
    assert (per["SR"]["status"], per["SR"]["shares"]) == (dbud.BUDGET_PARTIAL, 6)
    # control: the same names with no tiers (SR a Grow Today pick) size composite-first
    plain = _post(_brief([_pick("G", 60), _pick("SR", 95), _pick("LOCK", 50)]),
                  allocs={"LOCK": {"shares": 10, "dollars": 1000.0}})
    assert _per(plain)["SR"]["shares"] == 24 and _per(plain)["G"]["shares"] == 6


def test_an_etf_is_last_within_the_still_ready_tier_and_after_grow_todays_etf():
    out = _post(_brief(lane=_lane([_lcard("SRE", 99, etf=True), _lcard("SRS", 60)])))
    assert _per(out)["SRS"]["shares"] == 24 and _per(out)["SRE"]["shares"] == 16
    out = _post(_brief([_pick("GE", 99, etf=True)], lane=_lane([_lcard("SRS", 60)])))
    assert _per(out)["GE"]["shares"] == 24 and _per(out)["SRS"]["shares"] == 16


def test_the_input_order_never_changes_a_result():
    cards = [_lcard("SR1", 95), _lcard("SR2", 70, etf=True), _lcard("LOCK", 40, tier=wl.TIER_LOCKED)]
    picks = [_pick("G1", 60), _pick("G2", 80, etf=True)]
    allocs = {"LOCK": {"shares": 5, "dollars": 500.0}}
    ref = _post(_brief(picks, lane=_lane(cards)), allocs=allocs)
    for pc, cc in itertools.product(itertools.permutations(picks), itertools.permutations(cards)):
        got = _post(_brief(list(pc), lane=_lane(list(cc))), allocs=allocs)
        assert _per(got) == _per(ref)
        assert got["cache"]["lane_tickers"] == ref["cache"]["lane_tickers"]


def test_lane_names_are_never_in_grow_tickers_and_are_in_lane_tickers():
    out = _post(_brief([_pick("AAA", 80)], lane=_lane([_lcard("LLL", 70), _lcard("KKK", 60)])))
    c = out["cache"]
    assert c["grow_tickers"] == ["AAA"]
    assert c["lane_tickers"] == ["KKK", "LLL"]
    assert set(_per(out)) == {"AAA", "KKK", "LLL"}


def test_lane_tickers_none_when_unwired_or_not_ok_empty_list_when_checked_none():
    assert _post(_brief([_pick("AAA", 80)]))["cache"]["lane_tickers"] is None
    for state in ("closed", "held", "not_yet", "unread"):
        c = _post(_brief([_pick("AAA", 80)], lane=_lane([_lcard("LLL", 70)], state)))["cache"]
        assert c["lane_tickers"] is None and c["grow_tickers"] == ["AAA"]
    c = _post(_brief([_pick("AAA", 80)], lane=_lane([])))["cache"]
    assert c["lane_tickers"] == [] and c["grow_tickers"] == ["AAA"]


def test_an_unwired_lane_leaves_the_brief_and_every_other_cache_field_as_before():
    brief = _brief([_pick("AAA", 80), _pick("BBB", 70)])
    out = _post(brief)
    cache = dict(out["cache"])
    assert cache.pop("lane_tickers") is None
    assert [p["ticker"] for p in out["brief"]["grow_today"]["new_picks"]] == ["AAA", "BBB"]
    assert "watchlist_lane" not in out["brief"]["grow_today"]
    assert cache["grow_tickers"] == ["AAA", "BBB"]


def test_the_budget_result_is_applied_to_lane_cards_and_the_input_is_never_mutated():
    brief = _brief([_pick("G", 60)], lane=_lane([_lcard("SR", 95)]))
    before = copy.deepcopy(brief)
    out = _post(brief)
    assert brief == before                                       # postpass never mutates
    sz = _lane_card(out, "SR")["sizing"]
    assert sz["shares"] == 16 and sz["budget_capped"] is True
    assert sz["budget_uncapped_shares"] == 24
    assert sz["sizing_version"] == dbud.BUDGET_SIZING_VERSION
    assert bv.rec_budget_state(sz) is not None
    assert out["cache"]["limited"] is True                       # a lane card the budget cut counts
    assert brief["grow_today"]["watchlist_lane"]["cards"][0]["sizing"] == _sizing(24)


def test_a_card_with_no_sizing_is_a_pass_through_and_spends_nothing():
    c = _lcard("SR", 95)
    c["sizing"] = {}
    out = _post(_brief([_pick("G", 60)], lane=_lane([c])))
    assert _per(out)["SR"]["status"] == dbud.PASSTHROUGH
    assert _per(out)["G"]["shares"] == 24
    assert _lane_card(out, "SR")["sizing"] == {}


# ═════════════════ 4. locked names: never re-sized, room charged ═════════════════
def test_a_locked_lane_name_keeps_its_emailed_size_even_when_f255_would_give_more():
    allocs = {"LOCK": {"shares": 10, "dollars": 1000.0}}
    out = _post(_brief(lane=_lane([_lcard("LOCK", 90, shares=24, tier=wl.TIER_LOCKED)])),
                allocs=allocs)
    e = _per(out)["LOCK"]
    assert (e["status"], e["shares"]) == (dbud.BUDGET_RESERVED, 10) and e["uncapped_shares"] == 24
    sz = _lane_card(out, "LOCK")["sizing"]
    assert sz["shares"] == 10 and sz["budget_reserved"] is True
    c = out["cache"]
    assert c["used_allocated"] == pytest.approx(1000.0)          # charged once
    assert c["used_list"] == pytest.approx(0.0)                  # and it spent nothing new
    # never re-sized UPWARD, and never above today's F-255 size
    small = _post(_brief(lane=_lane([_lcard("LOCK", 90, shares=6, tier=wl.TIER_LOCKED)])),
                  allocs=allocs)
    assert _per(small)["LOCK"]["shares"] == 6


def test_a_locked_lane_name_keeps_its_size_when_the_day_budget_is_gone():
    trades = pd.DataFrame([["2026-10-16T13:00:00+00:00", "BUY", "ZZZ", 38, 100.0]], columns=_COLS)
    out = _post(_brief([_pick("G", 60)],
                       lane=_lane([_lcard("LOCK", 90, tier=wl.TIER_LOCKED)])),
                allocs={"LOCK": {"shares": 10, "dollars": 1000.0}}, trades=trades)
    assert _per(out)["LOCK"]["shares"] == 10
    assert _per(out)["G"]["status"] == dbud.BUDGET_EXHAUSTED


def test_a_released_lane_name_is_not_sized():
    allocs = {"LOCK": {"shares": 10, "dollars": 1000.0, "released_at": "2026-10-16T13:48:00+00:00"}}
    out = _post(_brief(lane=_lane([_lcard("LOCK", 90, tier=wl.TIER_LOCKED)])), allocs=allocs)
    assert _per(out)["LOCK"]["status"] == dbud.BUDGET_EXHAUSTED
    assert _per(out)["LOCK"]["exhausted_by"] == dbud.EXHAUSTED_BY_RELEASED
    assert out["cache"]["used_allocated"] == 0.0


# Tech holds 3,000 of the 10,000 book: 500 dollars of room under the 35% sector cap; Health holds none.
ROWS = [("X", 3000.0, "Tech"), ("Y", 7000.0, "Energy")]


def _df():
    return pd.DataFrame(ROWS, columns=["Ticker", "Market Value", "Sector"])


def test_a_locked_lane_names_room_is_charged_to_its_own_sector():
    allocs = {"LOCK": {"shares": 3, "dollars": 300.0}}
    lock_health = _lcard("LOCK", 90, 3, tier=wl.TIER_LOCKED, sector="Health")
    lock_tech = _lcard("LOCK", 90, 3, tier=wl.TIER_LOCKED, sector="Tech")
    g = _pick("G", 60, shares=4, sector="Tech")                # 400 dollars into Tech's 500 room
    health = _post(_brief([g], lane=_lane([lock_health])), allocs=allocs, port_df=_df())
    tech = _post(_brief([g], lane=_lane([lock_tech])), allocs=allocs, port_df=_df())
    assert _per(health)["G"]["shares"] == 4                    # LOCK's 300 sits in Health
    assert _per(tech)["G"]["shares"] == 2                      # ... or in Tech: 500 - 300 = 200 room
    assert _per(tech)["G"]["cut_by"] == dbud.CUT_BY_SECTOR


def test_a_lane_names_room_stamps_reach_the_rooms_and_the_bucket_stamp():
    lane = _lane([_lcard("LLL", 70, sector="Health")])
    out = _post(_brief([_pick("G", 60)], lane=lane), port_df=_df())
    assert _per(out)["LLL"]["status"] in (dbud.SIZED, dbud.BUDGET_PARTIAL)   # not budget_unknown
    row = out["cache"]["bucket_of"]["LLL"]
    assert row["sector"] == "Health" and row["sector_exempt"] is False and row["group_set"] == []
    # without the stamps the lane name reads "no sector / group read": withheld, not sized
    bare = _lcard("LLL", 70, sector="Health")
    del bare["group_room"]
    out2 = _post(_brief([_pick("G", 60)], lane=_lane([bare])), port_df=_df())
    assert _per(out2)["LLL"]["status"] == dbud.BUDGET_UNKNOWN


def test_a_lane_etf_card_is_sector_exempt_in_the_rooms():
    lane = _lane([_lcard("SPY2", 70, etf=True, sector=None)])
    out = _post(_brief(lane=lane), port_df=_df())
    assert _per(out)["SPY2"]["status"] in (dbud.SIZED, dbud.BUDGET_PARTIAL)
    row = out["cache"]["bucket_of"]["SPY2"]
    assert row["sector_exempt"] is True and row["sector"] is None


def test_grow_rooms_include_lane_is_off_by_default():
    g = _brief([_pick("G", 60)], lane=_lane([_lcard("LLL", 70)]))["grow_today"]
    off = bv.grow_rooms(g, _df())
    on = bv.grow_rooms(g, _df(), include_lane=True)
    assert "LLL" not in off["meta"] and "LLL" in on["meta"] and "G" in off["meta"]
    assert bv.grow_rooms(g, cap_room.NOT_WIRED, include_lane=True) is cap_room.NOT_WIRED


# ═════════════════ 5. _plan: the one-share-count rule reads the union ═════════════════
def _published(brief, **kw):
    return _post(brief, **kw)["cache"]


def _ask(tk, shares, price=100.0, comp=60.0, sector="Tech"):
    return {"ticker": tk, "composite": comp, "price": price,
            "ps": {"shares": shares, "total_cost": shares * price}, "sector": sector,
            "group_room": dict(STAMP)}


def test_a_lane_ticker_ask_mirrors_the_lane_size_through_the_union():
    cache = _published(_brief([_pick("AAA", 80)], lane=_lane([_lcard("LLL", 90)])))
    res = bv.plan_downstream(INPUTS, NO_TRADES, {}, cache, TODAY, NOW, [_ask("LLL", 24)],
                             mirror_gt=True)
    assert res["results"]["LLL"]["status"] == "grow_today_mirror"      # the mirror branch
    assert res["results"]["LLL"]["ps"]["shares"] == cache["per_ticker"]["LLL"]["shares"] == 16
    # control: a cache that doesn't carry the lane is sized by `_plan` itself, not mirrored
    bare = dict(cache, lane_tickers=None)
    res2 = bv.plan_downstream(INPUTS, NO_TRADES, {}, bare, TODAY, NOW, [_ask("LLL", 24)],
                              mirror_gt=True)
    assert res2["results"]["LLL"]["status"] != "grow_today_mirror"


def test_a_plan_with_the_lane_in_the_cache_charges_the_lane_size_to_the_next_ask():
    cache = _published(_brief([_pick("AAA", 80)], lane=_lane([_lcard("LLL", 90)])))
    # AAA 2,400 + LLL 1,600 already charged: 0 left -> an unrelated ask is exhausted
    res = bv.plan_downstream(INPUTS, NO_TRADES, {}, cache, TODAY, NOW, [_ask("ZZZ", 24)])
    assert res["results"]["ZZZ"]["status"] == dbud.BUDGET_EXHAUSTED


def test_the_plan_charges_a_lane_size_to_its_own_bucket_not_as_an_orphan():
    # LLL (Health) holds 300 of Health's room; an ask in Tech keeps its full 400 of Tech's 500
    cache = _published(_brief([], lane=_lane([_lcard("LLL", 90, 3, sector="Health")])),
                       port_df=_df())
    assert cache["bucket_of"]["LLL"]["sector"] == "Health"
    res = bv.plan_downstream(INPUTS, NO_TRADES, {}, cache, TODAY, NOW,
                             [_ask("ZZZ", 4, sector="Tech")], port_df=_df())
    assert res["results"]["ZZZ"]["ps"]["shares"] == 4
    assert "room_unread" not in res["results"]["ZZZ"]


# ═════════════════ 6. G-40 / the R:R leg read grow_tickers only ═════════════════
def test_in_lane_does_not_treat_a_lane_ticker_as_grow_todays():
    cache = _published(_brief([_pick("AAA", 80)], lane=_lane([_lcard("LLL", 70)])))
    assert cache["lane_tickers"] == ["LLL"]
    assert entry_rr_hold.in_lane("AAA", cache, {}, TODAY) is True
    assert entry_rr_hold.in_lane("LLL", cache, {}, TODAY) is False      # G-40 still applies


def test_an_emailed_lane_name_still_meets_g40_because_a_watchlist_row_is_not_grows_lane():
    # C3b-1 (OQ2): the lane name's own scan:watchlist allocation (an unreleased 09:45 email) does
    # not exempt it either; only Grow Today's own emails (scan:morning / intraday) would
    cache = _published(_brief([_pick("AAA", 80)], lane=_lane([_lcard("LLL", 70)])))
    wl = {"LLL": {"shares": 3, "released_at": None, "source": "scan:watchlist"}}
    assert entry_rr_hold.in_lane("LLL", cache, wl, TODAY) is False
    assert entry_rr_hold.watchlist_emailed("LLL", wl) is True
    assert entry_rr_hold.in_lane("AAA", cache, wl, TODAY) is True          # Grow's pick unchanged
    grow = {"LLL": {"shares": 3, "released_at": None, "source": "scan:morning"}}
    assert entry_rr_hold.in_lane("LLL", cache, grow, TODAY) is True


def test_in_lane_source_reads_grow_tickers_and_never_lane_tickers():
    # the `in_lane` function only (C3b-4 added `lane_member`, whose job is to read `lane_tickers`)
    import inspect
    src = inspect.getsource(entry_rr_hold.in_lane)
    assert '"grow_tickers"' in src and "lane_tickers" not in src


# ═════════════════ 7. measurement populations never see the lane ═════════════════
def test_gate_ledger_g32_shadow_and_realloc_targets_ignore_the_lane_key():
    picks = [_pick("AAA", 80)]
    picks[0]["entry_rr"] = {"state": "ok", "rr": 3.0, "entry": 100.0, "stop": 94.0}
    base = _brief(picks)["grow_today"]
    laned = wl.merge(base, _lane([_lcard("LLL", 90), _lcard("KKK", 50, tier=wl.TIER_LOCKED)]))
    assert "watchlist_lane" in laned
    day = datetime.date(2026, 10, 16)
    assert (gate_ledger.build_suppression_rows(laned, rec_date=day, source="app", tone="bull")
            == gate_ledger.build_suppression_rows(base, rec_date=day, source="app", tone="bull"))
    assert (g32_shadow.build_shadow_rows(laned, day, "app")
            == g32_shadow.build_shadow_rows(base, day, "app"))
    # C3b-7 (2026-12-26): realloc_targets now READS the lane (a sized ENTER_NOW card is a target);
    # these cards carry no `rr`, so they are listed as skipped and Grow's own names are unchanged.
    _lt, _bt = realloc_targets.targets(laned, "ZZZ"), realloc_targets.targets(base, "ZZZ")
    assert _lt["names"] == _bt["names"] and _bt["names"]
    assert [s["ticker"] for s in _lt["skipped"]] == ["LLL", "KKK"]
    assert all(s["kind"] == "rr" for s in _lt["skipped"])
    assert "watchlist_lane" not in gate_ledger._BUCKET_LANES
    assert all(key != "watchlist_lane" for key, _, _ in g32_shadow._LANES)


# ═════════════════ 8. watchlist_lane.merge ═════════════════
def test_merge_none_returns_grow_untouched_and_adds_no_key():
    g = _brief([_pick("AAA", 80)])["grow_today"]
    assert wl.merge(g, None) is g
    assert "watchlist_lane" not in wl.merge(g, None, lambda *a: {})
    assert wl.merge(None, _lane([])) is None


def test_merge_is_pure_and_attaches_sizing_from_the_sizer():
    g = _brief([_pick("AAA", 80)])["grow_today"]
    card = _lcard("LLL", 70)
    del card["sizing"]
    lane = _lane([card])
    gb, lb = copy.deepcopy(g), copy.deepcopy(lane)
    seen = []

    def sizer(price, stop, lo, hi):
        seen.append((price, stop, lo, hi))
        return {"shares": 7}

    out = wl.merge(g, lane, sizer)
    assert g == gb and lane == lb and out is not g
    assert seen == [(100.0, 94.0, None, None)]
    assert out["watchlist_lane"]["cards"][0]["sizing"] == {"shares": 7}
    assert out["watchlist_lane"]["cards"] is not lane["cards"]
    assert out["new_picks"] == g["new_picks"] and out["add_positions"] == g["add_positions"]


def test_merge_keeps_a_sizing_the_card_already_has_and_survives_a_failing_sizer():
    kept = _lcard("KKK", 70)
    bare = _lcard("LLL", 70)
    del bare["sizing"]

    def boom(*a):
        raise RuntimeError("x")

    out = wl.merge({"new_picks": []}, _lane([kept, bare]), boom)["watchlist_lane"]["cards"]
    assert out[0]["sizing"] == kept["sizing"] and "sizing_failed" not in out[0]
    assert out[1]["sizing"] is None and out[1]["sizing_failed"] is True
    no_sizer = wl.merge({"new_picks": []}, _lane([bare]))["watchlist_lane"]["cards"][0]
    assert "sizing" not in no_sizer


def test_merge_never_half_reads_a_malformed_lane():
    for bad in ("x", 5, {"state": "ok"}, {"state": "ok", "cards": [1]}, {"cards": None}):
        out = wl.merge({"new_picks": []}, bad)["watchlist_lane"]
        assert out["state"] == wl.STATE_UNREAD and out["cards"] == [] and out["banner"]


def test_a_merge_does_not_change_the_pick_lists_the_budget_publishes_as_grow_tickers():
    g = _brief([_pick("AAA", 80)])["grow_today"]
    merged = wl.merge(g, _lane([_lcard("LLL", 70)]))
    out = bv.postpass({"grow_today": merged}, INPUTS, NO_TRADES, {}, TODAY, NOW)
    assert out["cache"]["grow_tickers"] == ["AAA"] and out["cache"]["lane_tickers"] == ["LLL"]


# ═════════════════ 9. decide -> merge -> postpass: held / sold names, the drop list ═════════════════
DAY = datetime.date(2026, 12, 23)
_AT = "2026-12-23T09:45:10-05:00"
_BEAT = {"lane": "scan", "last_run_at": "2026-12-23T09:46:00-05:00", "status": "ok"}


def _decide(names, *, held=(), sold=(), grow=None, allocs=None):
    payload = {"entries": [{"ticker": t, "score": 70.0} for t in names], "still_ready": [],
               "trend_held": [], "scanner_go_ready": [], "asset_types": {},
               "entries_unchecked": [], "reason": None}
    rec = wl.build_run(payload, False, day=DAY, at_iso=_AT)
    record = wl.read_run({"last_fingerprint": wl.encode_run(rec)}, DAY)
    cards = {t: {"ticker": t, "action": "ENTER_NOW", "score": 70.0, "price": 100.0,
                 "stop": 94.0, "sector": "Tech", "group_room": dict(STAMP)} for t in names}
    g = {"tone": "up", "entry_hold": None, "new_picks": [], "add_positions": [],
         **{k: [] for k in wl._ALWAYS_KEYS}}      # C3b-2: the always-present Grow hold lists
    g.update(grow or {})
    now = ET.localize(datetime.datetime(2026, 12, 23, 10, 0))
    return wl.decide(record, DAY, now, _BEAT, cards, g, set(held), set(sold), allocs or {})


def test_held_and_sold_names_never_become_budget_candidates():
    lane = _decide(["NVDA", "AMD", "TSLA", "META"], held={"NVDA"}, sold={"AMD"})
    assert [c["ticker"] for c in lane["cards"]] == ["META", "TSLA"]
    g = wl.merge({"new_picks": [], "add_positions": []}, lane)
    assert [c["ticker"] for c in bv.collect_candidates(g, include_lane=True)] == ["META", "TSLA"]


def test_a_grow_pick_stays_grows_and_a_released_name_is_not_a_candidate():
    allocs = {"TSLA": {"shares": 2, "dollars": 200.0, "released_at": "2026-12-23T14:50:00+00:00",
                       "source": wl.WATCHLIST_SOURCE}}
    lane = _decide(["NVDA", "TSLA", "META"], grow={"new_picks": [{"ticker": "NVDA"}]},
                   allocs=allocs)
    assert [c["ticker"] for c in lane["cards"]] == ["META"]


def test_an_emailed_decide_card_is_locked_first_and_reserved_through_the_budget():
    allocs = {"TSLA": {"shares": 5, "dollars": 500.0, "source": wl.WATCHLIST_SOURCE,
                       "created_at": "2026-12-23T14:45:20+00:00", "released_at": None}}
    lane = _decide(["META", "TSLA"], allocs=allocs)
    assert [c["ticker"] for c in lane["cards"]] == ["TSLA", "META"]
    g = wl.merge({"tone": "bull", "new_picks": [], "add_positions": [], "overflow_picks": []}, lane,
                 lambda p, s, lo, hi: _sizing(24, p))
    out = bv.postpass({"grow_today": g}, INPUTS, NO_TRADES, allocs, DAY, NOW)
    assert _per(out)["TSLA"]["status"] == dbud.BUDGET_RESERVED and _per(out)["TSLA"]["shares"] == 5
    assert _per(out)["META"]["shares"] == 24
    assert out["cache"]["lane_tickers"] == ["META", "TSLA"] and out["cache"]["grow_tickers"] == []


# ═════════════════ 10. a crash withholds the lane's sizes too ═════════════════
def test_a_crash_withholds_a_lane_cards_size_and_publishes_none(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(dbud, "allocate", boom)
    brief = _brief([_pick("G", 60)], lane=_lane([_lcard("LLL", 70)]))
    out = _post(brief)
    assert out["cache"] is None and out["crashed"]
    card = _lane_card(out, "LLL")
    assert "shares" not in card["sizing"] and card["sizing"]["budget_unknown"] is True
    assert card["action"] == "ENTER_NOW"                         # the call itself is untouched


# ═════════════════ 11. a lane that isn't ok: emailed cards are budgeted, the rest swept ═════════════════
ALLOC10 = {"LOCK": {"shares": 10, "dollars": 1000.0}}


@pytest.mark.parametrize("state", ["unread", "not_yet"])
def test_a_locked_card_in_a_not_ok_lane_is_reserved_not_raw(state):
    out = _post(_brief(lane=_lane([_lcard("LOCK", 90, shares=24, tier=wl.TIER_LOCKED)], state)),
                allocs=ALLOC10)
    sz = _lane_card(out, "LOCK")["sizing"]
    assert sz["shares"] == 10 and sz["budget_reserved"] is True
    assert sz["sizing_version"] == dbud.BUDGET_SIZING_VERSION
    assert _per(out)["LOCK"]["status"] == dbud.BUDGET_RESERVED
    assert out["cache"]["used_allocated"] == pytest.approx(1000.0)
    assert out["cache"]["lane_tickers"] is None          # the lane isn't ok: unknown, never "none"
    assert out["cache"]["grow_tickers"] == []


@pytest.mark.parametrize("state", ["unread", "not_yet"])
def test_a_not_ok_lane_never_offers_a_card_that_is_not_emailed_with_a_live_row(state):
    plain = _lcard("SR", 95)                                           # not emailed
    flagged = _lcard("FLG", 90, tier=wl.TIER_LOCKED)                  # emailed, but no row
    released = _lcard("REL", 80, tier=wl.TIER_LOCKED)                 # emailed, row released
    held = _lcard("HLD", 70, tier=wl.TIER_LOCKED, action="ENTRY_HELD")
    allocs = {"REL": {"shares": 5, "dollars": 500.0, "released_at": "2026-10-16T13:48:00+00:00"},
              "HLD": {"shares": 5, "dollars": 500.0}}
    g = _brief(lane=_lane([plain, flagged, released, held], state))["grow_today"]
    assert bv.lane_offered(g, allocs) == []
    assert bv.collect_candidates(g, include_lane=True, allocs=allocs) == []
    out = _post(_brief([_pick("G", 60)], lane=_lane([plain, flagged, released, held], state)),
                allocs=allocs)
    for tk in ("SR", "FLG", "REL"):                       # a raw size never leaves postpass
        sz = _lane_card(out, tk)["sizing"]
        assert "shares" not in sz and sz["budget_unknown"] is True
        assert sz["budget_reason"] == bv._WHY_LANE_UNBUDGETED
        assert tk not in _per(out)
    assert _per(out)["G"]["shares"] == 24                 # and nothing of theirs was spent


def test_lane_offered_reads_the_live_rows_of_the_strict_allocation_read_only():
    card = _lcard("LOCK", 90, tier=wl.TIER_LOCKED)
    g = _brief(lane=_lane([card], "unread"))["grow_today"]
    assert [c["ticker"] for c in bv.lane_offered(g, ALLOC10)] == ["LOCK"]
    assert [c["ticker"] for c in bv.lane_offered(g, {"lock": ALLOC10["LOCK"]})] == ["LOCK"]
    for bad in (None, "x", [], {"LOCK": "junk"}):
        assert bv.lane_offered(g, bad) == []
    for state in ("closed", "held"):                      # decide returns no card then; still none
        assert bv.lane_offered(_brief(lane=_lane([card], state))["grow_today"], {}) == []
    assert bv.lane_offered(_brief()["grow_today"], ALLOC10) == []
    g2 = _brief()["grow_today"]
    g2["watchlist_lane"] = {"state": "unread", "cards": [card, "junk"]}
    assert bv.lane_offered(g2, ALLOC10) == []


def test_a_lane_card_hidden_by_a_grow_ticker_never_keeps_a_raw_size():
    out = _post(_brief([_pick("AAA", 80)], lane=_lane([_lcard("AAA", 99), _lcard("BBB", 60)])))
    hidden = _lane_card(out, "AAA")["sizing"]
    assert "shares" not in hidden and hidden["budget_unknown"] is True
    assert _per(out)["AAA"]["shares"] == 24                      # Grow Today's own AAA is untouched
    assert _lane_card(out, "BBB")["sizing"]["shares"] == 16
    assert out["cache"]["lane_tickers"] == ["BBB"]


def _scenarios():
    locked = _lcard("LOCK", 90, tier=wl.TIER_LOCKED)
    still = _lcard("SR", 80)
    return [
        (_brief([_pick("G", 60)], lane=_lane([locked, still])), ALLOC10),
        (_brief(lane=_lane([locked, still], "unread")), ALLOC10),
        (_brief(lane=_lane([locked, still], "not_yet")), ALLOC10),
        (_brief(lane=_lane([locked, still], "closed")), ALLOC10),
        (_brief([_pick("LOCK", 70)], lane=_lane([locked, still])), ALLOC10),     # hidden by Grow
        (_brief(lane=_lane([locked, still])),
         {"LOCK": {"shares": 10, "dollars": 1000.0, "released_at": "2026-10-16T13:48:00+00:00"}}),
        (_brief(lane=_lane([locked, still])), None),                             # unreadable allocs
        (_brief(lane=_lane([_lcard("E", 70, etf=True), _lcard("F", 60)])), {}),
    ]


@pytest.mark.parametrize("idx", range(8))
def test_every_lane_card_with_shares_is_budget_stamped(idx):
    brief, allocs = _scenarios()[idx]
    out = _post(brief, allocs=allocs)
    brief_out = out["brief"]["grow_today"]
    cards = brief_out["watchlist_lane"]["cards"]
    assert cards
    for c in cards:
        sz = c["sizing"]
        if "shares" in sz:
            assert sz["sizing_version"] == dbud.BUDGET_SIZING_VERSION, (idx, c["ticker"])
    # a crash path withholds them too
    assert all("shares" not in c["sizing"] for c in bv._withhold_all(brief, "x")[
        "grow_today"]["watchlist_lane"]["cards"])


# ═════════════════ 12. lane_sizer (the briefing no longer takes the lane) ═════════════════
def test_lane_sizer_matches_the_grow_sizing_call():
    size = lane_sizer(100_000.0, 60_000.0)
    got = size(100.0, 94.0, 99.0, 101.0)
    assert got == _position_size_for_render(100_000.0, 100.0, 94.0, 99.0, 101.0, net_capital=60_000.0)
    assert "shares" in got
    assert lane_sizer(100_000.0)(100.0, 94.0, 99.0, 101.0) == _position_size_for_render(
        100_000.0, 100.0, 94.0, 99.0, 101.0, net_capital=None)


def test_lane_sizer_gives_no_size_on_a_non_positive_price_or_portfolio_value():
    assert lane_sizer(100_000.0, None)(0.0, 94.0, None, None) == {}
    assert lane_sizer(100_000.0, None)(-1.0, 94.0, None, None) == {}
    assert lane_sizer(0.0, None)(100.0, 94.0, None, None) == {}
    assert lane_sizer(-5.0, None)(100.0, 94.0, None, None) == {}
    assert lane_sizer(100_000.0, None)(100.0, 0.0, None, None) == {}      # no stop: the sizer's own {}


def test_merge_with_lane_sizer_attaches_the_grow_style_sizing():
    card = _lcard("LLL", 70.0, entry_lo=99.0, entry_hi=101.0)
    del card["sizing"]
    out = wl.merge({"new_picks": []}, _lane([card]), lane_sizer(100_000.0, None))
    assert out["watchlist_lane"]["cards"][0]["sizing"] == _position_size_for_render(
        100_000.0, 100.0, 94.0, 99.0, 101.0, net_capital=None)


def test_build_daily_briefing_takes_no_lane_parameter():
    assert "watchlist_lane" not in inspect.signature(build_daily_briefing).parameters
    tree = ast.parse((ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8"))
    fn = next(n for n in tree.body
              if isinstance(n, ast.FunctionDef) and n.name == "build_daily_briefing")
    names = {a.arg for a in fn.args.args + fn.args.kwonlyargs}
    assert "watchlist_lane" not in names
    # the lane never enters the memoized Brief: no `watchlist_lane` name anywhere in the module body
    # except the sizer's docstring mention
    src_nodes = [n for n in ast.walk(tree) if isinstance(n, (ast.Name, ast.Attribute))
                 and getattr(n, "id", getattr(n, "attr", "")) == "watchlist_lane"]
    assert src_nodes == []

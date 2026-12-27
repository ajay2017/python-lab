"""ClusterWeightUncapped C5c-1: the pure core of the post-trade sector / group rooms for the
three surfaces that size a buy outside Grow Today (📋 Watchlist, 📈 Analysis, 🏠 Research a Stock)
-- NOT wired into app.py yet (C5c-2).

What is pinned here, all through the real functions the pages call (`buy_size.ask_for`,
`budget_view.plan_downstream(..., port_df=df)`, `buy_size.research_gate`):

  T1  (24)  Research says "Buy today" iff Analysis's plan gives the name at least one share, with rooms;
  T2  (25)  a Grow Today pseudo-allocation charges its own bucket(s) once, via `bucket_of`;
  T3  (26)  independent mode gives each ask its own room; the joint (Watchlist) plan does not;
  T4        the Watchlist re-run inside Analysis charges its sizes to their buckets;
  T5        an ETF ask has no sector room and has a group room;
  T6        an unreadable frame withholds every size, with its own reason;
  T7        `port_df` defaults to NOT_WIRED: stamps on the asks change nothing;
  T8        `apply_group` carries the group stamp on a CLEAR decision only;
  T9/T10    `ask_for`, `watchlist_asks` and `wl_plan_cache` copy the stamps only when present;
  T11       an ask's sector is the frame's sector for a curated ticker;
  T12       the time-context matrix (weekend, holiday, DST, a trade logged late);
  T13       `room_unread` never overrides released / no price;
  T14       the seeded property test: no bucket is sized past its cap, in either mode.

No network, no DB; app.py is never imported (its wiring is C5c-2).
"""
import copy
import datetime
import random

import pandas as pd
import pytest

from stock_analyzer import budget_view as bv
from stock_analyzer import buy_size as bs
from stock_analyzer import cap_room, group_cap, portfolio, sector_fit
from stock_analyzer import analysis_fit_hold as afh
from stock_analyzer import group_cap_surfaces as gcs
from stock_analyzer import hold_reasons as hr
from stock_analyzer.asset_type import ASSET_TYPE_ETF
from stock_analyzer.constants import BUDGET_PARTIAL_MIN_FRACTION, GROUP_CEILING, SECTOR_CEILING
from tests.test_cap_room import _closure_check, _prop_case
from tests.test_group_cap_c2a import _firm_read, _free_df
from tests.test_group_cap_c2b import _linked_df, _offering

pytestmark = pytest.mark.fast

_COLS = ["traded_at", "action", "ticker", "shares", "price"]
NO_TRADES = pd.DataFrame(columns=_COLS)
TODAY = datetime.date(2026, 10, 16)                                   # a Friday
NOW = datetime.datetime(2026, 10, 16, 15, 0, tzinfo=datetime.timezone.utc)   # 11:00 ET
EPOCH = 4
# net capital 100,000 -> the day budget is 40,000 and the leverage room is ~85,000: neither binds
# these sizes (150 shares at $100 = 15,000); the rooms do.
INPUTS = {"gross_book": 140000.0, "net_capital": 100000.0, "basis_state": "levered",
          "cash_balance": -40000.0, "cash_as_of": "2026-10-16T13:45:00+00:00"}
NOSET = {"set": None, "as_of": None, "worst": False}              # joins no held group
FLOOR_PCT = f"{BUDGET_PARTIAL_MIN_FRACTION * 100:g}"
KW = dict(held_set=set(), portfolio_value=100000.0, net_capital=80000.0, pdf=None,
          holdings_state="ready", last_held=[])
_MISSING = object()
CLEARS_GROUP = "It clears when 🏠 Home's group check reads it."
CLEARS_SECTOR = "Set its sector in the app to clear it."


# ═══ builders ═════════════════════════════════════════════════════════════════
def _inputs_for(day):
    return dict(INPUTS, cash_as_of=f"{day.isoformat()}T12:00:00+00:00")


def _df(rows):
    return pd.DataFrame(rows, columns=["Ticker", "Market Value", "Sector"])


def _tech_df(tech_mv):
    """Gross 100,000: Tech `tech_mv`, the rest in four other sectors well under the cap."""
    rest = 100000.0 - tech_mv
    return _df([("HT", tech_mv, "Tech"), ("HE", rest * 0.3, "Energy"), ("HH", rest * 0.3, "Health"),
                ("HF", rest * 0.2, "Fin"), ("HC", rest * 0.2, "Comm")])


def _pick(tk, comp, shares, price=100.0, sector="Tech", **kw):
    it = {"ticker": tk, "composite_score": comp, "score": 60.0, "price": price,
          "asset_type": "stock", "sector": sector, "group_room": dict(NOSET),
          "sizing": {"shares": shares, "total_cost": round(shares * price, 2), "stop": 1.0,
                     "uncapped_shares": shares}}
    it.update(kw)
    return it


def _home(df, picks=(), inputs=INPUTS, trades=NO_TRADES, allocs=None, today=TODAY, now=NOW):
    """A REAL Home cache: `postpass` over a brief with `picks`, the rooms wired from `df`."""
    brief = {"grow_today": {"tone": "bull", "new_picks": list(picks), "add_positions": [],
                            "overflow_picks": []}}
    out = bv.postpass(brief, inputs, trades, {} if allocs is None else allocs, today, now, None,
                      port_df=df)
    assert out["cache"] is not None
    return out["cache"]


def _decision(sector="Tech", group=_MISSING, classified=True, sctx=True, **extra):
    d = {"offer_size": True}
    if sctx:
        d["sctx"] = {"sector": sector, "classified": classified, "label_source": "curated",
                     "weight_pct": 10.0}
    if group is not _MISSING:
        d["group_room"] = {"set": group, "as_of": None, "worst": False}
    d.update(extra)
    return d


def _ask_for(tk="NEWT", *, price=100.0, stop=95.0, etf=False, **dec_kw):
    """What the page builds: `ask_for` over a decision carrying the stamps (150 shares at $100)."""
    result = {"current_price": price, "stop": stop, "total": 77.0}
    if etf:
        result["asset_type"] = ASSET_TYPE_ETF
    return bs.ask_for(tk, result, _decision(**dec_kw), **KW)


def _wl_ask(tk, comp, shares, sector="Tech", group=_MISSING, price=100.0):
    a = {"ticker": tk, "composite": comp, "price": price,
         "ps": {"shares": shares, "total_cost": round(shares * price, 2), "uncapped_shares": shares,
                "actual_risk": shares * 4.0, "risk_per_share": 4.0, "portfolio_pct": 5.0,
                "risk_pct_actual": 0.5, "capital_pct": float(shares)}}
    if sector is not None:
        a["sector"] = sector
    if group is not _MISSING:
        a["group_room"] = {"set": group, "as_of": None, "worst": False}
    return a


def _analysis(df, asks, cache=None, wl_asks=(), inputs=INPUTS, trades=NO_TRADES, allocs=None,
              today=TODAY, now=NOW, port_df=_MISSING):
    """Analysis's / Research's plan call, as the pages make it."""
    cache = _home(df, inputs=inputs, today=today, now=now) if cache is None else cache
    return bv.plan_downstream(
        inputs, trades, {} if allocs is None else allocs, cache, today, now, asks,
        mirror_gt=True, independent=True, need_wl=True,
        wl_cache=bv.wl_plan_cache(list(wl_asks), today, EPOCH), epoch=EPOCH,
        port_df=df if port_df is _MISSING else port_df)


def _watchlist(df, asks, cache=None, **kw):
    cache = _home(df) if cache is None else cache
    return bv.plan_downstream(INPUTS, NO_TRADES, {}, cache, TODAY, NOW, asks, port_df=df, **kw)


def _sh(plan, tk):
    r = plan["results"][tk]
    return None if r["ps"] is None else r["ps"]["shares"]


def _research(plan, ask_out, tk):
    return bs.research_gate({"ask": ask_out, "plan": plan, "portfolio_value": 100000.0,
                             "net_capital": 80000.0}, tk)


# ═══ T1 (24): Research "Buy today" iff Analysis sizes one share, with rooms ═════
_T1 = [
    # name, tech market value, ask_for kwargs, expected: ("buy", shares) | ("not", tail) | ("nodec", why)
    ("full_room", 10000.0, {}, ("buy", 150)),
    ("room_cut_above_floor", 25000.0, {}, ("buy", 100)),
    ("room_under_one_share", 34950.0, {}, ("not", hr.room_unsized_why("sector", None))),
    ("at_cap", 35000.0, {}, ("not", hr.room_unsized_why("sector", None))),
    ("floor", 32500.0, {}, ("not", hr.room_unsized_why("sector", "floor"))),
    ("unread_group_stamp", 10000.0, {"group": _MISSING}, ("nodec", cap_room.unknown_reason("group"), CLEARS_GROUP)),
    ("unread_sector", 10000.0, {"sctx": False}, ("nodec", cap_room.unknown_reason("sector"), CLEARS_SECTOR)),
    ("unreadable_frame", None, {}, ("frame", None)),
]


@pytest.mark.parametrize("name,tech_mv,ask_kw,want", _T1, ids=[t[0] for t in _T1])
def test_24_research_buy_today_iff_analysis_sizes_one_share_with_rooms(name, tech_mv, ask_kw, want):
    df = None if tech_mv is None else _tech_df(tech_mv)
    ask_kw = dict({"group": None}, **ask_kw)
    ask_out = _ask_for(**ask_kw)
    assert ask_out["ps"] is not None and ask_out["ps"]["shares"] == 150           # the F-255 size
    home = _home(_tech_df(10000.0))                                              # a built Home cache
    plan = _analysis(df, [ask_out["ask"]], cache=home)
    view = _research(plan, ask_out, "NEWT")
    row = plan["results"]["NEWT"]
    assert (view is None) is bv._is_sized_ps(row["ps"]), (name, view, row)         # the parity property
    kind = want[0]
    if kind == "buy":
        assert view is None and _sh(plan, "NEWT") == want[1]
    elif kind == "not":
        assert view["badge"] == "Not a buy today" and view["tone"] == "amber"
        assert view["title"] == f"Not a buy today — {want[1]}"
    elif kind == "nodec":
        assert view["badge"] == "No decision" and view["tone"] == "grey"
        assert view["title"] == "No decision — " + want[1]
        assert view["body"] == want[2] and "Open 🏠 Home first" not in view["body"]
        assert row["room_unread"] in ("group", "sector")
    else:   # an unreadable frame: every size is withheld, with the frame's own reason on the row
        assert row["status"] == "budget_unknown" and row["ps"] is None
        assert row["note"] == bv._unknown_note(bv.ROOMS_FRAME_WHY) and row["rooms_frame"] is True
        assert view["badge"] == "No decision" and view["tone"] == "grey"
        # the reason once, in the title; the body says what clears it (never the generic line)
        assert view["title"] == "No decision — " + bv.ROOMS_FRAME_WHY
        assert view["body"] == "It clears when 🏠 Home rebuilds your holdings."


def test_24_research_gate_names_the_unread_side_only_from_a_ready_plan():
    """room_unread reads only on a plan that ran (state != unknown): an unknown plan keeps the
    existing "couldn't be checked" view, whatever a row carries."""
    ask_out = _ask_for(group=None)
    row = {"status": "budget_unknown", "ps": None, "note": "n", "room_unread": "group"}
    ok = bs.research_gate({"ask": ask_out, "plan": {"state": "ok", "results": {"NEWT": row}}}, "NEWT")
    assert ok["title"] == "No decision — " + cap_room.unknown_reason("group") and ok["body"] == CLEARS_GROUP
    assert ok["badge"] == "No decision" and ok["tone"] == "grey"
    unk = bs.research_gate({"ask": ask_out, "plan": {"state": "unknown", "reason": "why",
                                                     "results": {"NEWT": row}}}, "NEWT")
    assert unk["title"].startswith("No decision — today's new-position budget couldn't be checked")
    assert unk["body"] == "n"
    bad_kind = dict(row, room_unread="frame")
    other = bs.research_gate({"ask": ask_out, "plan": {"state": "ok", "results": {"NEWT": bad_kind}}},
                             "NEWT")
    assert other["title"].startswith("No decision — today's new-position budget couldn't be checked")


# ═══ T2 (25): a Grow Today pseudo-allocation charges its own buckets once ══════
def _t2_frame():
    # Tech 25,000 (room 10,000); Energy 20,000 (room 15,000); gross 100,000
    return _df([("HT", 25000.0, "Tech"), ("HE", 20000.0, "Energy"), ("HH", 20000.0, "Health"),
                ("HF", 20000.0, "Fin"), ("HC", 15000.0, "Comm")])


def test_25_a_grow_pick_charges_only_its_own_bucket_via_bucket_of():
    df = _t2_frame()
    cache = _home(df, picks=[_pick("GT1", 90, 50)])                    # 5,000 of Tech room
    assert cache["per_ticker"]["GT1"]["status"] == "sized"
    assert cache["bucket_of"]["GT1"] == {"sector": "Tech", "sector_exempt": False, "group_set": []}
    tech = _wl_ask("TECH", 80, 150, sector="Tech", group=None)
    energy = _wl_ask("ENRG", 70, 150, sector="Energy", group=None)
    plan = _analysis(df, [tech, energy], cache=cache)
    assert _sh(plan, "TECH") == 50                       # 10,000 room - GT1's 5,000, charged once
    assert plan["results"]["TECH"]["cut_by"] == "sector"
    assert _sh(plan, "ENRG") == 150                      # Energy's 15,000 room is untouched by GT1
    # control: without the bucket stamp the pseudo-allocation is the orphan rule's worst case,
    # charged to EVERY sector (the cut the stamp removes)
    blind = dict(cache, bucket_of=None)
    cut = _analysis(df, [tech, energy], cache=blind)
    assert _sh(cut, "ENRG") == 100 and cut["results"]["ENRG"]["cut_by"] == "sector"
    assert _sh(cut, "TECH") == 50
    # a missing bucket_of row for the ticker is the same worst case
    cache2 = dict(cache, bucket_of={})
    assert _sh(_analysis(df, [tech, energy], cache=cache2), "ENRG") == 100


def test_25_an_ask_that_is_the_grow_pick_mirrors_it_and_a_second_ask_sees_it_once():
    df = _t2_frame()
    cache = _home(df, picks=[_pick("GT1", 90, 50)])
    gt = _wl_ask("GT1", 90, 150, sector="Tech", group=None)
    second = _wl_ask("TECH2", 80, 150, sector="Tech", group=None)
    plan = _analysis(df, [gt, second], cache=cache)
    assert plan["results"]["GT1"]["status"] == "grow_today_mirror" and _sh(plan, "GT1") == 50
    assert _sh(plan, "TECH2") == 50                      # GT1's 5,000 counts once, not twice


def test_25_an_emailed_name_that_is_also_in_grow_today_is_charged_once():
    df = _t2_frame()
    row = {"shares": 50, "dollars": 5000.0, "source": "scan:morning", "sector": "Tech",
           "sector_exempt": False, "group_set": []}
    cache = _home(df, picks=[_pick("GT1", 90, 50)], allocs={"GT1": row})
    assert cache["per_ticker"]["GT1"]["status"] == "budget_reserved"
    second = _wl_ask("TECH2", 80, 150, sector="Tech", group=None)
    plan = _analysis(df, [second], cache=cache, allocs={"GT1": row})
    assert _sh(plan, "TECH2") == 50


def test_25_a_buy_logged_today_counts_only_through_the_frames_market_value():
    # GT1 was bought today for 5,000: it is IN the frame (Tech 25,000 with it) and in the trade log
    # (before the cash record). The room is 35,000 - 25,000, no further charge for the logged dollars.
    df = _df([("HT", 20000.0, "Tech"), ("GT1", 5000.0, "Tech"), ("HE", 20000.0, "Energy"),
              ("HH", 20000.0, "Health"), ("HF", 20000.0, "Fin"), ("HC", 15000.0, "Comm")])
    bought = pd.DataFrame([{"traded_at": "2026-10-16T13:00:00+00:00", "action": "BUY",
                            "ticker": "GT1", "shares": 50, "price": 100.0}])
    cache = _home(df, picks=[_pick("GT1", 90, 50)], trades=bought)
    ask = _wl_ask("TECH2", 80, 150, sector="Tech", group=None)
    with_trade = _analysis(df, [ask], cache=cache, trades=bought)
    assert _sh(with_trade, "TECH2") == 100               # never 50: the logged buy is not charged again


def test_25_the_room_used_note_never_calls_a_pseudo_allocation_emailed():
    df = _df([("HT", 30000.0, "Tech"), ("HE", 20000.0, "Energy"), ("HH", 20000.0, "Health"),
              ("HF", 15000.0, "Fin"), ("HC", 15000.0, "Comm")])        # Tech room 5,000
    cache = _home(df, picks=[_pick("GT1", 90, 50)])                    # GT1 takes all of it
    ask = _wl_ask("TECH2", 80, 150, sector="Tech", group=None)
    row = _analysis(df, [ask], cache=cache)["results"]["TECH2"]
    assert row["status"] == "budget_exhausted" and row["exhausted_by"] == "sector_room"
    assert row["room_used"] is True and row["room_holders"] == []
    assert "Emailed, not logged yet" not in row["note"]
    assert "today's other buys in Tech use the room" in row["note"]
    # control: a REAL emailed (unlogged) size is named
    real = {"shares": 50, "dollars": 5000.0, "source": "scan:morning", "sector": "Tech",
            "sector_exempt": False, "group_set": []}
    cache_r = _home(df, allocs={"GT1": real})
    named = _analysis(df, [ask], cache=cache_r, allocs={"GT1": real})["results"]["TECH2"]
    assert "Emailed, not logged yet: GT1 50 sh" in named["note"]


# ═══ T3 (26): independent mode gives each ask its own room ═════════════════════
def test_26_independent_mode_gives_each_ask_its_own_room_and_joint_does_not():
    df = _tech_df(25000.0)                                              # Tech room 10,000
    a1 = _wl_ask("TA1", 90, 150, sector="Tech", group=None)
    a2 = _wl_ask("TA2", 80, 150, sector="Tech", group=None)
    ind = _analysis(df, [a1, a2])
    assert _sh(ind, "TA1") == 100 and _sh(ind, "TA2") == 100            # each sized to the room
    joint = _watchlist(df, [a1, a2])
    assert _sh(joint, "TA1") == 100
    r2 = joint["results"]["TA2"]
    assert r2["status"] == "budget_exhausted" and r2["exhausted_by"] == "sector_room"
    assert "today's other buys in Tech use the room left under your" in r2["note"]
    assert "Emailed, not logged yet" not in r2["note"]


# ═══ T4: the Watchlist re-run charges its sizes to their buckets ═══════════════
def test_4_the_watchlist_rerun_charges_its_sizes_and_an_unstamped_ask_charges_nothing():
    df = _tech_df(15000.0)                                              # Tech room 20,000
    w1 = _wl_ask("WL1", 95, 150, sector="Tech", group=None)             # 15,000, sized in full
    w2 = _wl_ask("WL2", 90, 150, sector=None)                           # no stamp at all
    wl_plan = _watchlist(df, [w1, w2])
    assert wl_plan["results"]["WL1"]["status"] == "sized"
    assert wl_plan["results"]["WL2"]["status"] == "budget_unknown" and wl_plan["results"]["WL2"]["ps"] is None
    a = _wl_ask("AN1", 80, 150, sector="Tech", group=None)
    plan = _analysis(df, [a], wl_asks=[w1, w2])
    assert plan["wl_counted"] is True
    assert _sh(plan, "AN1") == 50            # 20,000 - WL1's 15,000; WL2 (not sized) charged nothing
    # control: without the Watchlist's names in the cache Analysis sees the whole room
    assert _sh(_analysis(df, [a]), "AN1") == 150
    # the stamps survived the cache round trip
    cache = bv.wl_plan_cache([w1, w2], TODAY, EPOCH)
    assert cache["asks"][0]["sector"] == "Tech" and cache["asks"][0]["group_room"] == w1["group_room"]
    assert "sector" not in cache["asks"][1] and "group_room" not in cache["asks"][1]


# ═══ T5: an ETF ask has no sector room, has a group room ═══════════════════════
def test_5_an_etf_ask_has_no_sector_room_and_has_a_group_room():
    # Tech is AT its cap (35,000): a stock ask in Tech is held; the ETF's sector is exempt, but its
    # group (W + V = 30,000, room 5,000) still binds.
    df = _df([("HT", 35000.0, "Tech"), ("W", 24000.0, "Fin"), ("V", 6000.0, "Comm"),
              ("HH", 35000.0, "Health")])
    group = ["W", "V"]
    etf_out = _ask_for("QQQE", etf=True, group=group)
    assert etf_out["ask"]["sector_exempt"] is True
    stock_out = _ask_for("STKX", group=group)
    assert "sector_exempt" not in stock_out["ask"]
    plan = _analysis(df, [etf_out["ask"], stock_out["ask"]])
    etf = plan["results"]["QQQE"]
    assert etf["status"] == "budget_partial" and etf["cut_by"] == "group"
    assert etf["ps"]["shares"] == 50                                    # 5,000 of group room
    assert etf["room_label"].startswith("the ")                          # a group, not Tech
    stock = plan["results"]["STKX"]
    assert stock["status"] == "budget_exhausted" and stock["exhausted_by"] == "sector_room"
    assert _research(plan, etf_out, "QQQE") is None                     # 50 shares: Buy today stands


# ═══ T6: an unreadable frame ═══════════════════════════════════════════════════
@pytest.mark.parametrize("bad", [None, pd.DataFrame(columns=["Ticker", "Market Value", "Sector"])],
                         ids=["none", "empty"])
def test_6_an_unreadable_frame_withholds_every_size_with_its_own_reason(bad):
    ask = _wl_ask("AN1", 80, 150, sector="Tech", group=None)
    plan = _analysis(bad, [ask], cache=_home(_tech_df(10000.0)))
    r = plan["results"]["AN1"]                                   # (independent mode: the row carries it)
    assert r["status"] == "budget_unknown" and r["ps"] is None
    assert r["note"] == bv._unknown_note(bv.ROOMS_FRAME_WHY)
    assert bv.home_needed(plan) is False
    # the Watchlist's joint plan is unknown as a whole, with the frame's reason
    wl = _watchlist(bad, [ask], cache=_home(_tech_df(10000.0)))
    assert wl["state"] == "unknown" and wl["reason"] == bv.ROOMS_FRAME_WHY and wl["summary"] is None
    assert wl["results"]["AN1"]["note"] == bv._unknown_note(bv.ROOMS_FRAME_WHY)
    assert bv.home_needed(wl) is False


def test_6_the_reason_text_is_exact_and_a_ps_none_ask_is_not_unknown():
    assert bv.ROOMS_FRAME_WHY == ("the sector and group caps can't be measured until 🏠 Home "
                                  "rebuilds your holdings")
    no_ps = {"ticker": "NOPS", "composite": 50, "price": 100.0, "ps": None}
    for plan in (_analysis(None, [no_ps], cache=_home(_tech_df(10000.0))),
                 _watchlist(None, [no_ps], cache=_home(_tech_df(10000.0)))):
        assert plan["state"] == "ok" and plan["results"]["NOPS"]["status"] == "passthrough"
        assert plan["results"]["NOPS"]["ps"] is None
    # no candidate at all (every ask is a mirror / passthrough) is not a frame failure either
    assert _analysis(None, [], cache=_home(_tech_df(10000.0)))["state"] == "ok"
    assert _watchlist(None, [], cache=_home(_tech_df(10000.0)))["state"] == "ok"


def test_6_a_called_or_unknown_basis_keeps_its_own_reason_and_home_not_loaded_comes_first():
    ask = _wl_ask("AN1", 80, 150, sector="Tech", group=None)
    neg = dict(INPUTS, net_capital=-100.0, cash_balance=-14100.0)
    called = _analysis(None, [ask], cache=_home(_tech_df(10000.0), inputs=neg), inputs=neg)
    assert called["state"] == "called"                                  # not the frame's reason
    nohome = _analysis(None, [ask], cache={"day": "2000-01-01"})
    assert nohome["state"] == "unknown" and nohome["reason"] == bv.HOME_NOT_LOADED_WHY
    assert bv.home_needed(nohome) is True


def test_6_room_unread_note_is_exact_and_the_clauses_live_in_one_place():
    assert bv.room_unread_note("group") == (
        f"No decision on a size: {cap_room.unknown_reason('group')} — "
        "it clears when 🏠 Home's group check reads it.")
    assert bv.room_unread_note("sector") == (
        f"No decision on a size: {cap_room.unknown_reason('sector')} — "
        "set its sector in the app to clear it.")
    assert set(bv.ROOM_UNREAD_CLEARS) == {"group", "sector"}
    assert bv.room_unread_clear_line("group") == CLEARS_GROUP
    assert bv.room_unread_clear_line("sector") == CLEARS_SECTOR
    for kind, clause in bv.ROOM_UNREAD_CLEARS.items():            # both modules read the one dict
        assert bv.room_unread_note(kind).endswith(clause + ".")
        assert bv.room_unread_clear_line(kind)[1:] == clause[1:] + "."
        assert "Open 🏠 Home first" not in bv.room_unread_note(kind)
        assert "35" not in clause                                  # the limit stays in unknown_reason


# ═══ T7: NOT_WIRED is the default ══════════════════════════════════════════════
def test_7_the_signature_defaults_are_not_wired():
    import inspect
    for fn in (bv.plan_downstream, bv._plan):
        assert inspect.signature(fn).parameters["port_df"].default is cap_room.NOT_WIRED


def test_7_not_wired_is_the_default_and_stamps_on_the_asks_change_nothing():
    df = _tech_df(34950.0)                       # a Tech room of 50 dollars: a wired run would hold it
    stamped = _wl_ask("AN1", 80, 150, sector="Tech", group=None)
    bare = {k: v for k, v in stamped.items() if k not in ("sector", "group_room")}
    cache = _home(df)
    base = _analysis(df, [bare], cache=cache, port_df=cap_room.NOT_WIRED)
    assert _sh(base, "AN1") == 150
    for kw in ({}, {"port_df": cap_room.NOT_WIRED}):
        plan = bv.plan_downstream(INPUTS, NO_TRADES, {}, cache, TODAY, NOW, [stamped], mirror_gt=True,
                                  independent=True, need_wl=True,
                                  wl_cache=bv.wl_plan_cache([], TODAY, EPOCH), epoch=EPOCH, **kw)
        assert plan["results"] == base["results"]
        assert "room_unread" not in plan["results"]["AN1"]
        assert plan["state"] == "ok"
    # the wired control: the same ask is held by the room
    wired = _analysis(df, [stamped], cache=cache)
    assert wired["results"]["AN1"]["status"] == "budget_exhausted"


# ═══ T8: apply_group carries the stamp on a CLEAR decision only ════════════════
def test_8_apply_group_carries_room_stamp_on_clear_and_none_on_a_hold():
    r, _ = _firm_read()
    on = _offering()
    cand = {"df": _free_df()}
    clear = afh.apply_group(on, ticker="XYZ", candidate=cand, group_read=r)
    assert clear is not on and "group_room" not in on and clear["offer_size"] is True
    d = gcs.decide_for(r, "XYZ", cand)
    assert d["decision"] == group_cap.CLEAR
    assert clear["group_room"] == group_cap.room_stamp(d, r.get("as_of"))
    assert {k: v for k, v in clear.items() if k not in ("group_room", "group_decision")} == on
    assert clear["group_decision"] == d       # A8 C1-a: the decision rides along
    # lists are copied (the same pattern as the hold branch)
    on2 = _offering(holds=[{"check": "x"}])
    out2 = afh.apply_group(on2, ticker="XYZ", candidate=cand, group_read=r)
    assert out2["holds"] == on2["holds"] and out2["holds"] is not on2["holds"]
    # a hold carries no stamp; neither does a no-op path
    held = afh.apply_group(on, ticker="XYZ", candidate={"df": _linked_df()}, group_read=r)
    assert held["offer_size"] is False and "group_room" not in held
    assert "group_room" not in afh.apply_group(on, ticker="XYZ", candidate=cand, group_read=None)
    off = _offering(offer_size=False)
    assert "group_room" not in afh.apply_group(off, ticker="XYZ", candidate=cand, group_read=r)


# ═══ T9 / T10: the stamps are copied only when present ═════════════════════════
def test_9_ask_for_copies_the_stamps_only_when_its_source_is_present():
    bare = bs.ask_for("NEWT", {"current_price": 100.0, "stop": 95.0, "total": 77.0},
                      {"offer_size": True}, **KW)
    assert set(bare["ask"]) == {"ticker", "composite", "price", "ps"}
    full = _ask_for(group=["X"])
    assert full["ask"]["sector"] == "Tech" and full["ask"]["group_room"] == {
        "set": ["X"], "as_of": None, "worst": False}
    assert "sector_exempt" not in full["ask"]
    # an unclassified sector is None (source present, value None), never the "Other" label
    unc = _ask_for(sector="Other", classified=False, group=None)
    assert unc["ask"]["sector"] is None
    # sctx not a dict: no sector key
    odd = bs.ask_for("NEWT", {"current_price": 100.0, "stop": 95.0, "total": 77.0},
                     {"offer_size": True, "sctx": "x"}, **KW)
    assert "sector" not in odd["ask"]
    etf = _ask_for("QQQE", etf=True, group=None)
    assert etf["ask"]["sector_exempt"] is True
    stock = _ask_for(group=None)
    assert "sector_exempt" not in stock["ask"]
    # the held-add path is an ask too, and carries the same stamps
    held = bs.ask_for("NEWT", {"current_price": 100.0, "stop": 95.0, "total": 77.0},
                      _decision(group=None), **{**KW, "held_set": {"NEWT"}})
    assert held["held"] is True and held["ask"]["sector"] == "Tech"


def test_10_watchlist_asks_and_wl_plan_cache_copy_the_stamps_only_when_present():
    def sizing(price, stop):
        return {"shares": 5, "total_cost": 5 * price}
    recs = [{"ticker": "AAA", "action": "ENTER_NOW", "score": 70, "price": 10.0, "stop": 9.0,
             "sector": "Tech", "sector_exempt": True, "group_room": {"set": ["X"], "as_of": None,
                                                                    "worst": False}},
            {"ticker": "BBB", "action": "ENTER_NOW", "score": 60, "price": 10.0, "stop": 9.0}]
    asks = bv.watchlist_asks(recs, set(), set(), 1000.0, sizing)
    a, b = asks
    assert a["sector"] == "Tech" and a["sector_exempt"] is True and a["group_room"] == recs[0]["group_room"]
    assert set(b) == {"ticker", "composite", "price", "ps"}                       # the old shape
    cache = bv.wl_plan_cache(asks, TODAY, EPOCH)
    ca, cb = cache["asks"]
    assert ca["sector"] == "Tech" and ca["sector_exempt"] is True
    assert ca["group_room"] == a["group_room"] and ca["group_room"] is not a["group_room"]   # a copy
    assert set(cb) == {"ticker", "composite", "price", "ps"}


# ═══ T11: an ask's sector is the frame's sector ═══════════════════════════════
@pytest.mark.parametrize("tk", ["NVDA", "XOM", "JPM"])
def test_11_an_asks_sector_is_the_frames_sector_for_a_curated_ticker(tk):
    frame_df = _df([(tk, 1000.0, portfolio.resolve_sector(tk)), ("HE", 9000.0, "Energy")])
    sctx = sector_fit.sector_gate_context(tk, None, frame_df)
    out = bs.ask_for(tk, {"current_price": 100.0, "stop": 95.0, "total": 77.0},
                     {"offer_size": True, "sctx": sctx}, **KW)
    assert out["ask"]["sector"] == cap_room.frame_of(frame_df)["sector"][tk]


def test_11_a_provider_labelled_ticker_gets_the_frames_sector_too():
    # not in the curated map: the sector comes from the provider label, translated the same way for
    # the gate and for the holdings frame (portfolio.resolve_sector)
    for tk, prov in (("ZZZZ", "Financial Services"), ("ZZZZ", "Technology"), ("QQQQ", "Healthcare")):
        label = portfolio.resolve_sector(tk, prov)
        assert label != "Other", (tk, prov)
        frame_df = _df([(tk, 1000.0, label), ("HE", 9000.0, "Energy")])
        sctx = sector_fit.sector_gate_context(tk, prov, frame_df)
        assert sctx["classified"] is True and sctx["label_source"] != "curated"
        out = bs.ask_for(tk, {"current_price": 100.0, "stop": 95.0, "total": 77.0},
                         {"offer_size": True, "sctx": sctx}, **KW)
        assert out["ask"]["sector"] == cap_room.frame_of(frame_df)["sector"][tk] == label


# ═══ T12: the time-context matrix ═════════════════════════════════════════════
def _day_plan(day, now, *, cache_day=None, trades=NO_TRADES, df=None):
    df = _tech_df(25000.0) if df is None else df
    inputs = _inputs_for(day)
    cday = cache_day or day
    cache = _home(df, inputs=_inputs_for(cday), today=cday, now=_utc(cday.year, cday.month, cday.day)
                  if cache_day else now)
    ask = _wl_ask("AN1", 80, 150, sector="Tech", group=None)
    return _analysis(df, [ask], cache=cache, inputs=inputs, today=day, now=now, trades=trades)


def _utc(y, m, d, h=15, mi=0):
    return datetime.datetime(y, m, d, h, mi, tzinfo=datetime.timezone.utc)


def test_12_saturday_and_a_holiday_size_like_a_weekday():
    ref = _sh(_day_plan(TODAY, NOW), "AN1")
    assert ref == 100
    sat = datetime.date(2026, 12, 19)
    assert _sh(_day_plan(sat, _utc(2026, 12, 19)), "AN1") == ref
    hol = datetime.date(2026, 12, 25)                                  # Fri, NYSE holiday
    assert _sh(_day_plan(hol, _utc(2026, 12, 25)), "AN1") == ref
    dst = datetime.date(2027, 3, 14)                                   # Sun, the US clocks changed
    assert _sh(_day_plan(dst, _utc(2027, 3, 14)), "AN1") == ref


def test_12_a_friday_cache_on_saturday_is_home_not_loaded():
    fri, sat = datetime.date(2026, 12, 18), datetime.date(2026, 12, 19)
    plan = _day_plan(sat, _utc(2026, 12, 19), cache_day=fri)
    assert plan["state"] == "unknown" and plan["reason"] == bv.HOME_NOT_LOADED_WHY
    assert bv.home_needed(plan) is True
    assert plan["results"]["AN1"]["note"] == bv._unknown_note(bv.HOME_NOT_LOADED_WHY)


def test_12_a_buy_logged_late_counts_through_the_frame_once_and_a_late_sell_opens_room():
    # a buy dated YESTERDAY (logged late): in the frame's market value, nothing logged today
    yday = pd.DataFrame([{"traded_at": "2026-10-15T19:00:00+00:00", "action": "BUY", "ticker": "LATE",
                          "shares": 50, "price": 100.0}])
    held_late = _df([("HT", 20000.0, "Tech"), ("LATE", 5000.0, "Tech"), ("HE", 25000.0, "Energy"),
                     ("HH", 25000.0, "Health"), ("HF", 25000.0, "Fin")])
    assert _sh(_day_plan(TODAY, NOW, trades=yday, df=held_late), "AN1") == 100      # 35,000 - 25,000
    assert _sh(_day_plan(TODAY, NOW, df=held_late), "AN1") == 100
    sold_late = _df([("HT", 20000.0, "Tech"), ("HE", 27000.0, "Energy"), ("HH", 27000.0, "Health"),
                     ("HF", 26000.0, "Fin")])                      # gross 100,000, Tech 20,000
    assert _sh(_day_plan(TODAY, NOW, df=sold_late), "AN1") == 150           # a late sell: 15,000 room


# ═══ T13: room_unread never overrides an earlier reason ════════════════════════
def test_13_released_reads_released_and_no_price_reads_no_usable_price_not_room_unread():
    df = _tech_df(10000.0)
    unread = {"ticker": "REL", "composite": 80, "price": 100.0, "ps": _wl_ask("REL", 80, 10)["ps"]}
    released = {"REL": {"shares": 5, "dollars": 500.0, "released_at": "2026-10-16T14:12:00+00:00"}}
    plan = _analysis(df, [unread], cache=_home(df, allocs=released), allocs=released)
    r = plan["results"]["REL"]
    assert r["exhausted_by"] == "released" and "room_unread" not in r
    nop = {"ticker": "NOPX", "composite": 80, "price": None, "ps": _wl_ask("NOPX", 80, 10)["ps"]}
    plan2 = _analysis(df, [nop])
    r2 = plan2["results"]["NOPX"]
    assert r2["status"] == "budget_unknown" and "no usable price" in r2["note"]
    assert "room_unread" not in r2
    # an emailed (reserved) name with an unread stamp is reserved, not "unread"
    emailed = {"EML": {"shares": 5, "dollars": 500.0}}
    plan3 = _analysis(df, [dict(unread, ticker="EML")], cache=_home(df, allocs=emailed), allocs=emailed)
    assert plan3["results"]["EML"]["status"] == "budget_reserved"
    # a plain unread stamp: sector is named before group
    both = _analysis(df, [{"ticker": "UNR", "composite": 80, "price": 100.0,
                           "ps": _wl_ask("UNR", 80, 10)["ps"]}])
    ru = both["results"]["UNR"]
    assert ru["status"] == "budget_unknown" and ru["room_unread"] == "sector"
    assert ru["note"] == bv.room_unread_note("sector") and ru["ps"] is None
    only_group = _analysis(df, [_wl_ask("UNG", 80, 10, sector="Tech")])["results"]["UNG"]
    assert only_group["room_unread"] == "group" and only_group["note"] == bv.room_unread_note("group")


# ═══ (i) the Ledger: a pseudo-allocation charges dollars but names no holder ═══
def test_i_a_pseudo_allocation_is_charged_but_is_not_a_holder():
    frame = cap_room.frame_of(_tech_df(25000.0))
    stamp = {"sector": "Tech", "sector_exempt": False, "group_set": []}
    live = {"GT1": {"shares": 50, "dollars": 5000.0, "pseudo": True, **stamp},
            "EML": {"shares": 10, "dollars": 1000.0, **stamp}}
    led = cap_room.Ledger(frame, {"NEW": {"sector": "Tech", "group": None, "group_worst": False}},
                          {}, live, stamp_rows=live)
    assert led.ok
    room = led.room_for("NEW")["sector"]
    assert room["dollars"] == pytest.approx(10000.0 - 6000.0)            # both are charged
    assert [h["ticker"] for h in room["holders"]] == ["EML"]            # only the emailed one is named
    # an unstamped pseudo-allocation is the worst case: charged everywhere, still no holder
    live2 = {"GT1": {"shares": 50, "dollars": 5000.0, "pseudo": True}}
    led2 = cap_room.Ledger(frame, {"NEW": {"sector": "Tech", "group": None, "group_worst": False}},
                           {}, live2, stamp_rows=live2)
    r2 = led2.room_for("NEW")["sector"]
    assert r2["dollars"] == pytest.approx(5000.0) and r2["holders"] == [] and r2["unknown"] == 5000.0
    # `pseudo` False / missing keeps the holder (the real emailed rule)
    live3 = {"GT1": {"shares": 50, "dollars": 5000.0, "pseudo": False, **stamp}}
    led3 = cap_room.Ledger(frame, {"NEW": {"sector": "Tech", "group": None}}, {}, live3,
                           stamp_rows=live3)
    assert [h["ticker"] for h in led3.room_for("NEW")["sector"]["holders"]] == ["GT1"]


# ═══ T14: the seeded property test ═════════════════════════════════════════════
_T14_INPUTS = {"gross_book": 1.4e6, "net_capital": 1.0e6, "basis_state": "levered",
               "cash_balance": -0.4e6, "cash_as_of": "2026-10-16T13:45:00+00:00"}


def _t14_ask(c):
    a = {"ticker": c["ticker"], "composite": c["composite"], "price": c["price"], "ps": c["sizing"],
         "group_room": c["group_room"]}
    if c["is_etf"]:
        a["sector_exempt"] = True
    else:
        a["sector"] = c["sector"]
    return a


def _t14_item(c):
    return {"ticker": c["ticker"], "composite_score": c["composite"], "score": 50.0,
            "price": c["price"], "asset_type": "etf" if c["is_etf"] else "stock",
            "sector": c["sector"], "group_room": c["group_room"], "sizing": c["sizing"]}


def _per_of(results):
    per = {}
    for t, r in results.items():
        e = {"status": r["status"]}
        if isinstance(r.get("ps"), dict):
            e["shares"] = r["ps"]["shares"]
        for k in ("cut_by", "exhausted_by", "floor_shares"):
            if k in r:
                e[k] = r[k]
        per[t] = e
    return per


def _pseudo_rows(per_ticker, stamps, skip):
    out = {}
    for tk, e in per_ticker.items():
        if (e.get("status") in ("sized", "budget_partial") and tk not in skip
                and (e.get("shares") or 0) >= 1 and (e.get("dollars") or 0) > 0):
            out[tk] = {"shares": e["shares"], "dollars": e["dollars"], "pseudo": True,
                       **(stamps or {}).get(tk, {})}
    return out


def test_14_property_no_bucket_is_sized_past_its_cap_in_either_mode():
    rng = random.Random(20261225)
    cuts = joint_cuts = grow_charged = wl_charged = 0
    for _ in range(320):
        rows, cands, allocs, _links = _prop_case(rng)
        df = _df(rows)
        frame = cap_room.frame_of(df)
        k_grow = rng.randint(0, min(2, len(cands)))
        k_wl = rng.randint(0, min(2, len(cands) - k_grow))
        grow, wl, an = cands[:k_grow], cands[k_grow:k_grow + k_wl], cands[k_grow + k_wl:]
        cache = bv.postpass({"grow_today": {"tone": "bull", "new_picks": [_t14_item(c) for c in grow],
                                            "add_positions": [], "overflow_picks": []}},
                            _T14_INPUTS, NO_TRADES, allocs, TODAY, NOW, None, port_df=df)["cache"]
        assert cache is not None and cache["bucket_of"] is not None
        gpseudo = _pseudo_rows(cache["per_ticker"], cache["bucket_of"], set(allocs))
        grow_charged += bool(gpseudo)
        base_allocs = {**allocs, **gpseudo}
        def metas(items, charged):
            # the names the checked plan decides carry their `meta_of`; every other charged name
            # (an emailed row, a Grow / Watchlist pseudo-allocation) reads its own row's stamp and,
            # for a side the row doesn't carry, the orphan rule (OQ1)
            out = {}
            for t, row in charged.items():
                m, om = cap_room.meta_from_row(row), cap_room.orphan_meta(t, frame)
                out[t] = {"sector": om["sector"] if m["sector"] is cap_room.UNKNOWN else m["sector"],
                          "group": om["group"] if m["group"] is cap_room.UNKNOWN else m["group"],
                          "group_worst": False}
            out.update({c["ticker"]: cap_room.meta_of(c, is_etf=c["is_etf"], frame=frame)
                        for c in items})
            return out
        wl_asks = [_t14_ask(c) for c in wl]
        # the Watchlist's joint plan: every set of sized asks stays under both caps
        wlp = bv.plan_downstream(_T14_INPUTS, NO_TRADES, allocs, cache, TODAY, NOW, wl_asks, port_df=df)
        assert wlp["state"] == "ok"
        if wl:
            _closure_check(frame, wl, base_allocs, _per_of(wlp["results"]), metas(wl, base_allocs))
        joint_cuts += sum(1 for r in wlp["results"].values() if r.get("cut_by") or r.get("exhausted_by"))
        wstamps = {a["ticker"]: cap_room.row_stamp(cap_room.meta_of(a, is_etf=False, frame=frame))
                   for a in wl_asks}
        wpseudo = _pseudo_rows(
            {t: {"status": r["status"], "shares": (r["ps"] or {}).get("shares"),
                 "dollars": (r["ps"] or {}).get("total_cost")} for t, r in wlp["results"].items()},
            wstamps, set(base_allocs))
        wl_charged += bool(wpseudo)
        # Analysis: each ask alone against the same room (Grow + Watchlist charged first)
        an_asks = [_t14_ask(c) for c in an]
        plan = bv.plan_downstream(
            _T14_INPUTS, NO_TRADES, allocs, cache, TODAY, NOW, an_asks, mirror_gt=True,
            independent=True, need_wl=True, wl_cache=bv.wl_plan_cache(wl_asks, TODAY, EPOCH),
            epoch=EPOCH, port_df=df)
        assert plan["state"] == "ok"
        an_allocs = {**base_allocs, **wpseudo}
        for c in an:
            _closure_check(frame, [c], an_allocs, _per_of({c["ticker"]: plan["results"][c["ticker"]]}),
                           metas([c], an_allocs))
            r = plan["results"][c["ticker"]]
            cuts += 1 if (r.get("cut_by") or r.get("exhausted_by")) else 0
    assert cuts > 40 and joint_cuts > 20            # firing controls: the rooms bound in this corpus
    assert grow_charged > 60 and wl_charged > 40    # and Grow / Watchlist charges were in play


# ═══ every sized Grow Today pick has a bucket_of row (never a worst-case pseudo-allocation) ═══
def test_every_sized_grow_pick_has_a_bucket_of_row_with_its_stamp():
    rng = random.Random(20261226)
    sized_seen = 0
    for _ in range(200):
        rows, cands, allocs, _links = _prop_case(rng)
        k = rng.randint(1, min(4, len(cands)))
        grow = cands[:k]
        cache = bv.postpass({"grow_today": {"tone": "bull", "new_picks": [_t14_item(c) for c in grow],
                                            "add_positions": [], "overflow_picks": []}},
                            _T14_INPUTS, NO_TRADES, allocs, TODAY, NOW, None, port_df=_df(rows))["cache"]
        assert cache is not None and isinstance(cache["bucket_of"], dict)
        for tk, e in cache["per_ticker"].items():
            if e["status"] not in ("sized", "budget_partial"):
                continue
            sized_seen += 1
            row = cache["bucket_of"].get(tk)
            assert isinstance(row, dict), (tk, e)
            assert row["sector_exempt"] in (True, False) or row["sector"], (tk, row)   # sector read
            assert isinstance(row["group_set"], list), (tk, row)    # its group was read (a sized pick
            # whose group could not be read is withheld by allocate, never sized)
    assert sized_seen > 100


def test_12_a_buy_logged_today_but_dated_yesterday_is_neither_double_counted_nor_missed():
    # bought in the app today, `traded_at` stamped YESTERDAY (a late entry): it is in the frame's
    # market value, and NOT in today's `logged`. Charged once (by the frame), never twice, never zero.
    ydate = pd.DataFrame([{"traded_at": "2026-10-15T19:30:00+00:00", "action": "BUY", "ticker": "LATE",
                           "shares": 50, "price": 100.0}])
    with_it = _df([("HT", 20000.0, "Tech"), ("LATE", 5000.0, "Tech"), ("HE", 25000.0, "Energy"),
                   ("HH", 25000.0, "Health"), ("HF", 25000.0, "Fin")])       # Tech 25,000 incl. LATE
    without = _df([("HT", 20000.0, "Tech"), ("HE", 25000.0, "Energy"), ("HH", 25000.0, "Health"),
                   ("HF", 25000.0, "Fin"), ("HX", 5000.0, "Fin")])            # same gross, Tech 20,000
    ask = _wl_ask("AN1", 80, 150, sector="Tech", group=None)
    seen = _analysis(with_it, [ask], cache=_home(with_it, trades=ydate), trades=ydate)
    assert _sh(seen, "AN1") == 100                                  # missed would be 150; doubled 50
    assert seen["summary"]["used_logged"] == pytest.approx(0.0)     # not a buy of today
    missed = _analysis(without, [ask], cache=_home(without, trades=ydate), trades=ydate)
    assert _sh(missed, "AN1") == 150                                # the control: not in the frame

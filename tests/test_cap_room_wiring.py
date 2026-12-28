"""ClusterWeightUncapped C5b: the post-trade sector and group rooms WIRED into Home's Grow Today
budget and the cron emails (docs/plans/c5-group-sector-room-spec.md §5 tests 17-23 with the
adversarial fixes, owner OQ1-OQ3).

The pure core is tested in tests/test_cap_room.py. This file pins the wiring:

  A  (17)  AST, both ends: every production `allocate(` passes `rooms=` (no allowlist since C5c-2:
           `_plan`'s call passes the variable `rooms`, NOT_WIRED only when its caller passes no
           `port_df`); every `postpass(` caller passes `port_df=`; every `run_daily_budget(` caller
           passes `room_frame=`; the stamps (`group_room`, `sector`) are on every CLEAR survivor,
           every overflow survivor and every ENTER_NOW card;
  B  (18)  the one-way boundary in both price directions;
  C  (19)  the app (`budget_view.postpass`) and the cron (`_run_daily_budget`) size alike;
  D  (20)  the time-context matrix, incl. the DST two-run property (Mon 2027-03-15);
  E  (21)  the cron's `is`-identity dedupe survives the stamping copies;
  F  (22)  a trend-held day: no candidate reaches allocate, no unknown appears;
  G  (23)  both sizing versions are 11, the golden file moved only by its version;
  H        a missing frame or stamp is `room_unknown` and reddens the lane;
  I        the allocation-row stamps: save / load, the missing-column fallback, the round trip;
  J        the carried wording items (used today, "would be at or above").
"""
import ast
import copy
import datetime
import json
import pathlib
import re
from unittest.mock import patch

import pandas as pd
import pytest

import cron_runner as cr
from stock_analyzer import budget_view as bv
from stock_analyzer import cap_room, daily_briefing, db
from stock_analyzer import daily_budget as dbud
from stock_analyzer import group_cap as gc
from stock_analyzer import group_cap_surfaces as gcs
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import hold_reasons as hr
from stock_analyzer import portfolio, sector_fit, watchlist_card
from stock_analyzer.constants import GROUP_CEILING
from tests import test_cron_daily_budget as tcb
from tests._ast_cache import parse_file_cached, shared_tree
from tests.test_cap_room import (
    BR, MON, UNKNOWN, _alloc, _book, _c, _cand_book, _cand_like, _chain_data, _closes, _entry,
    _fill, _frame, _read, _rets, _run,
)

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
_COLS = ["traded_at", "action", "ticker", "shares", "price"]
NO_TRADES = pd.DataFrame(columns=_COLS)
TODAY = datetime.date(2026, 10, 16)                       # a Friday
NOW = datetime.datetime(2026, 10, 16, 13, 50, tzinfo=datetime.timezone.utc)   # 09:50 ET
# net capital 10,000 -> day budget 4,000; the leverage room (8,500) never binds these sizes
INPUTS = {"gross_book": 14000.0, "net_capital": 10000.0, "basis_state": "levered",
          "cash_balance": -4000.0, "cash_as_of": "2026-10-16T13:45:00+00:00"}
# Tech holds 30% of 10,000: 500 dollars of room under the 35% sector cap
ROWS = [("X", 3000.0, "Tech"), ("Y", 7000.0, "Energy")]
STAMP = {"set": None, "as_of": None, "worst": False}


def _df(rows=ROWS):
    return pd.DataFrame(rows, columns=["Ticker", "Market Value", "Sector"])


def _sizing(shares, price):
    return {"shares": shares, "total_cost": round(shares * price, 2), "stop": 1.0,
            "uncapped_shares": shares}


def _item(tk, comp, shares, price, sector="Tech", **kw):
    it = {"ticker": tk, "composite_score": comp, "score": 60.0, "price": price,
          "asset_type": "stock", "sector": sector, "group_room": dict(STAMP),
          "sizing": _sizing(shares, price)}
    it.update(kw)
    return it


def _brief(items, **grow_kw):
    return {"grow_today": {"tone": "bull", "new_picks": list(items), "add_positions": [],
                           "overflow_picks": [], **grow_kw}}


# ═══ A (17): AST, both ends ══════════════════════════════════════════════════
def _py_files():
    out = [p for p in (ROOT / "stock_analyzer").rglob("*.py") if "__pycache__" not in p.parts]
    return out + [ROOT / "app.py", ROOT / "cron_runner.py"]


def _calls(tree):
    def visit(node, fn):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            fn = node.name
        if isinstance(node, ast.Call):
            yield node, fn
        for ch in ast.iter_child_nodes(node):
            yield from visit(ch, fn)
    yield from visit(tree, None)


def _scan(name_pred):
    out = []
    for p in _py_files():
        src = p.read_text(encoding="utf-8")
        if name_pred.__name__ == "_is_allocate" and "allocate(" not in src:
            continue
        for call, fn in _calls(parse_file_cached(p)):
            if name_pred(call):
                out.append((p.name, fn, {k.arg for k in call.keywords if k.arg}))
    return out


def _is_allocate(call):
    f = call.func
    return (isinstance(f, ast.Attribute) and f.attr == "allocate"
            and isinstance(f.value, ast.Name) and f.value.id in ("daily_budget", "_daily_budget"))


def _is_postpass(call):
    f = call.func
    return (isinstance(f, ast.Attribute) and f.attr == "postpass") or (
        isinstance(f, ast.Name) and f.id == "postpass")


def _is_run_budget(call):
    f = call.func
    return (isinstance(f, ast.Name) and f.id == "run_daily_budget") or (
        isinstance(f, ast.Attribute) and f.attr == "run_daily_budget")


# No production allocate call is exempt from `rooms=` (C5c-2 wired every app caller of `_plan` and
# emptied this allowlist). `_plan` passes the variable `rooms`, which is `cap_room.NOT_WIRED` only
# when a caller passes no `port_df` (the pure default); `_budget_downstream_plan` requires it.
_ROOMS_ALLOWLIST = set()


def _plan_rooms_args():
    """The `rooms=` expression of `_plan`'s allocate call(s), unparsed."""
    out = []
    for call, fn in _calls(parse_file_cached(ROOT / "stock_analyzer" / "budget_view.py")):
        if fn == "_plan" and _is_allocate(call):
            out += [ast.unparse(k.value) for k in call.keywords if k.arg == "rooms"]
    return out


def test_17_every_production_allocate_passes_rooms():
    calls = _scan(_is_allocate)
    assert {(f, fn) for f, fn, _k in calls} >= {
        ("budget_view.py", "postpass"), ("budget_view.py", "_plan"),
        ("headless_alert_engine.py", "_run_daily_budget")}
    # every call passes `rooms=`; `_plan`'s passes the variable `rooms` (NOT_WIRED only without a
    # `port_df`), and nothing is allowlisted
    assert {(f, fn) for f, fn, kw in calls if "rooms" not in kw} == set()
    assert _plan_rooms_args() == ["rooms"]
    assert _ROOMS_ALLOWLIST == set()
    # the cron's two passes both pass it
    assert sum(1 for f, fn, kw in calls if fn == "_run_daily_budget" and "rooms" in kw) == 2


def test_17_every_postpass_caller_passes_port_df():
    calls = _scan(_is_postpass)
    assert ("app.py", "_publish_new_position_budget") in {(f, fn) for f, fn, _k in calls}
    bad = [(f, fn) for f, fn, kw in calls if "port_df" not in kw]
    assert bad == [], bad


def test_17_every_run_daily_budget_caller_passes_room_frame():
    calls = _scan(_is_run_budget)
    assert [fn for f, fn, _k in calls if f == "cron_runner.py"].count("_run_scan") == 1
    assert [fn for f, fn, _k in calls if f == "cron_runner.py"].count("_run_intraday") == 1
    bad = [(f, fn) for f, fn, kw in calls if "room_frame" not in kw]
    assert bad == [], bad


def test_17_the_four_app_callers_pass_the_frame_they_priced():
    tree = shared_tree(ROOT / "app.py")
    seen = []
    for call, fn in _calls(tree):
        if isinstance(call.func, ast.Name) and call.func.id == "_publish_new_position_budget":
            seen.append((fn, [ast.unparse(a) for a in call.args]))
    assert len(seen) == 4, seen
    frames = sorted(a[-1] for _fn, a in seen)
    assert frames == sorted(["port_df", "port_df", "port_df",
                             "st.session_state.get('_port_df_enriched')"]), frames


def test_17_compute_morning_picks_carries_the_frame_in_both_full_returns():
    tree = parse_file_cached(ROOT / "stock_analyzer" / "headless_alert_engine.py")
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "compute_morning_picks")
    rets = [n for n in ast.walk(fn) if isinstance(n, ast.Return) and isinstance(n.value, ast.Dict)]
    keys = [{k.value for k in r.value.keys if isinstance(k, ast.Constant)} for r in rets]
    with_ctx = [k for k in keys if "entry_context" in k]
    assert len(with_ctx) == 2 and all("cap_room_frame" in k for k in with_ctx)


def _grow_read():
    data = _cand_book()
    w = _fill(data, {"ANT": 10.0, "CRWD": 10.0, "SNDK": 20.0, "OKTA": 1.0, "X": 1.0})
    return data, w, _read(data, w)


def test_17_group_pass_survivors_carry_group_room_and_sector_and_inputs_are_untouched():
    data, w, read = _grow_read()
    pick = {"ticker": "NEW", "sector": "Tech", "price": 10.0, "composite_score": 80.0,
            "sizing": _sizing(5, 10.0)}
    add = {"ticker": "X", "sector": "Tech", "score": 80.0, "sizing": _sizing(5, 10.0)}
    grow = {"tone": "bull", "new_picks": [pick], "add_positions": [add]}
    before = copy.deepcopy(grow)
    out = gc.apply_to_grow(grow, read, {"NEW": _cand_like([1])})
    assert grow == before                                          # never mutated
    got_pick, got_add = out["new_picks"][0], out["add_positions"][0]
    assert got_pick is not pick and got_add is not add             # copies
    assert got_pick["group_room"]["set"] == ["SNDK"] and got_pick["sector"] == "Tech"
    assert got_add["group_room"]["set"] == ["OKTA", "X"] and got_add["sector"] == "Tech"   # a held add: its own group
    assert "group_room" not in pick and "group_room" not in add
    assert got_pick["sizing"] is pick["sizing"]                    # only the stamp was added


def test_17_overflow_survivors_carry_the_stamp_too_and_a_held_one_does_not_survive():
    data, w, read = _grow_read()
    over = {"ticker": "NEW", "sector": "Tech", "price": 10.0}
    grow = {"tone": "bull", "overflow_picks": [over]}
    out = gcs.hold_overflow(grow, read, {"NEW": _cand_like([1])})
    assert out["overflow_picks"][0]["group_room"]["set"] == ["SNDK"]
    assert out["overflow_picks"][0] is not over and "group_room" not in over
    w2 = _fill(data, {"ANT": 10.0, "CRWD": 10.0, "SNDK": 35.0})
    held = gcs.hold_overflow(grow, _read(data, w2), {"NEW": _cand_like([1])})
    assert held["overflow_picks"] == [] and len(held["group_held_other"]) == 1


def _card_world(monkeypatch, card, bundle, read):
    monkeypatch.setattr(watchlist_card, "build_watchlist_recommendation", lambda *a, **k: dict(card))
    monkeypatch.setattr(watchlist_card, "watchlist_ticker_ctx", lambda *a, **k: {})
    sctx = {"sector": "Tech", "classified": True, "label_source": "curated", "weight_pct": 1.0}
    return watchlist_card.build_card(
        card["ticker"], bundle, port_df=None, portfolio_beta=None, fit_state=None, run_ctx={},
        news_items=None, grow_lane=None, group_read=read, sector_ctx=sctx)


def test_17_a_watchlist_enter_now_card_carries_group_room_and_sector(monkeypatch):
    data, w, read = _grow_read()
    out = _card_world(monkeypatch, {"ticker": "NEW", "action": "ENTER_NOW"}, _cand_like([1]), read)
    assert out["group_room"]["set"] == ["SNDK"] and out["sector"] == "Tech"
    assert "sector_exempt" not in out
    meta = cap_room.meta_of(out, is_etf=False)
    assert meta["sector"] == "Tech" and meta["group"] == frozenset({"SNDK"})
    # an ETF's entry carries no asset_type: the card says it is sector-exempt
    etf = _cand_like([1])
    etf["asset_type"] = "etf"
    e = _card_world(monkeypatch, {"ticker": "NEW", "action": "ENTER_NOW"}, etf, read)
    assert e["sector_exempt"] is True
    assert cap_room.meta_of(e, is_etf=False)["sector"] is None
    # a card that is not ENTER_NOW is returned untouched; an unwired read stamps no group
    near = {"ticker": "NEW", "action": "NEAR_ENTRY"}
    assert _card_world(monkeypatch, near, _cand_like([1]), read) == near
    nr = _card_world(monkeypatch, {"ticker": "NEW", "action": "ENTER_NOW"}, _cand_like([1]), None)
    assert "group_room" not in nr
    assert cap_room.meta_of(nr, is_etf=False)["group"] is UNKNOWN          # withheld downstream


def test_17_the_grow_item_sector_is_the_frames_sector_for_the_same_ticker():
    # a new pick's sector comes from `gate_sector`, a held name's frame sector from
    # `portfolio.resolve_sector`: the SAME chain, so a pick lands in its holdings' bucket
    for tk, prov in (("NVDA", None), ("NVDA", "Technology"), ("ZZZZ", "Financial Services"),
                     ("ZZZZ", "Technology"), ("ZZZZ", "Watchlist"), ("ZZZZ", None), ("QQQQ", "nan")):
        assert (sector_fit.gate_sector(tk, row_label="Watchlist", provider_sector=prov)
                == portfolio.resolve_sector(tk, prov)), (tk, prov)
        assert (sector_fit.gate_sector(tk, row_label=prov, provider_sector=None)
                == portfolio.resolve_sector(tk, prov)), (tk, prov)
    src = (ROOT / "stock_analyzer" / "portfolio.py").read_text(encoding="utf-8")
    assert '"Sector": resolve_sector(ticker, r.get("sector"))' in src
    dsrc = (ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")
    assert "gate_sector(ticker, row_label=row.get(" in dsrc
    # end to end: a pick whose sector is the held names' sector is charged to that bucket
    frame = cap_room.frame_of(_df([("X", 3000.0, portfolio.resolve_sector("NVDA")),
                                   ("Y", 7000.0, "Energy")]))
    pick = _item("NEW1", 80, 20, 50.0, sector=sector_fit.gate_sector("NVDA"))
    out = bv.postpass(_brief([pick]), INPUTS, NO_TRADES, {}, TODAY, NOW, None, port_df=_df(
        [("X", 3000.0, portfolio.resolve_sector("NVDA")), ("Y", 7000.0, "Energy")]))
    assert out["brief"]["grow_today"]["new_picks"][0]["sizing"]["budget_room_capped"] is True
    assert frame["state"] == "ok"


# ═══ B (18): the one-way boundary, both price directions ══════════════════════
def _hold_world():
    """Names in their own sectors (a sector room never binds); SNDK 20% of the book."""
    data = _cand_book()
    w = {"ANT": 10.0, "CRWD": 10.0, "SNDK": 20.0, "OKTA": 5.0, "X": 5.0, "Y": 50.0}
    return data, w, _read(data, w)


def _frame_at(w, sndk_mult=1.0, y_mult=1.0):
    mv = {t: v * 100.0 for t, v in w.items()}
    mv["SNDK"] *= sndk_mult
    mv["Y"] *= y_mult
    return cap_room.frame_of(pd.DataFrame(
        [(t, v, f"S_{t}") for t, v in mv.items()], columns=["Ticker", "Market Value", "Sector"]))


def _size_new(frame, stamp, shares=200, price=10.0):
    cand = {"ticker": "NEW", "composite": 80, "momentum": 50, "is_etf": False, "price": price,
            "sizing": _sizing(shares, price), "sector": "New", "group_room": stamp}
    res = dbud.allocate(BR, {}, {}, [cand],
                        rooms={"frame": frame, "meta": {}, "extra_committed": None})
    return res["per_ticker"]["NEW"]


def _post_pct(frame, entry, members):
    d = entry.get("dollars") or 0.0
    mv = sum(frame["mv"].get(m, 0.0) for m in members)
    return (mv + d) / (frame["gross"] + d) * 100.0


def test_18_at_the_holds_own_weights_a_cleared_name_has_room_and_is_never_sized_past_the_cap():
    data, w, read = _hold_world()
    d = gc.decide(read, "NEW", held=False, candidate=_cand_like([1]))        # linked to SNDK
    assert d["decision"] == gc.CLEAR and d["hi"] < GROUP_CEILING
    stamp = gc.room_stamp(d)
    # price direction 1: the fresh weights equal the hold's, then higher, then at the cap
    for mult in (1.0, 1.4, 1.6, 1.7, 1.75):
        fr = _frame_at(w, sndk_mult=mult)
        e = _size_new(fr, stamp)
        members = stamp["set"] + ["NEW"]
        if e["status"] in ("sized", "budget_partial"):
            assert _post_pct(fr, e, members) <= GROUP_CEILING + 1e-6, (mult, e)
        else:
            assert e["status"] == "budget_exhausted" and e["exhausted_by"] in (
                "group_room", "group_floor"), (mult, e)
        if mult == 1.0:
            assert e["status"] in ("sized", "budget_partial")                # room > 0 at the hold's weights
    # at 35% exactly of the fresh gross the room is zero: nothing is sized
    big = _frame_at(w, sndk_mult=2.4)
    assert _size_new(big, stamp)["status"] == "budget_exhausted"
    # price direction 2: lower fresh weights give MORE room than the hold saw, still never past the cap
    sizes = []
    for mult in (0.2, 0.5, 1.0):
        fr = _frame_at(w, sndk_mult=mult)
        e = _size_new(fr, stamp)
        sizes.append(e.get("shares") or 0)
        if e.get("dollars"):
            assert _post_pct(fr, e, stamp["set"] + ["NEW"]) <= GROUP_CEILING + 1e-6
    assert sizes == sorted(sizes, reverse=True) and sizes[0] >= sizes[-1]    # more room, never less


# ═══ C (19): app and cron on identical inputs ═════════════════════════════════
def _cron_world(monkeypatch, day_trades=NO_TRADES, allocs=None, store=None):
    monkeypatch.setattr(hae.db, "load_trades_or_none", lambda: day_trades)
    monkeypatch.setattr(hae.db, "load_budget_allocations_or_none",
                        lambda d: dict(allocs) if allocs is not None else (
                            dict(store) if store is not None else {}))
    saved = []

    def _save(rows):
        saved.extend(dict(r) for r in rows)
        if store is not None:
            for r in rows:
                store.setdefault(r["ticker"], _loaded_row(r))
        return {"error": None, "saved": len(rows), "attempted": len(rows), "dropped_invalid": 0}
    monkeypatch.setattr(hae.db, "save_budget_allocations", _save)
    return saved


def _loaded_row(r):
    """What `db.load_budget_allocations_or_none` hands back for a row written with these stamps."""
    return {"shares": r["shares"], "dollars": r["dollars"], "source": r.get("source"),
            "created_at": None, "released_at": None, **db._alloc_stamp_cols(r)}


def _items():
    return [_item("P1", 80, 20, 50.0), _item("P2", 70, 30, 40.0),
            _item("P3", 60, 5, 100.0, sector="Financials")]


def test_19_postpass_and_the_cron_size_every_candidate_alike(monkeypatch):
    frame = cap_room.frame_of(_df())
    app_items = copy.deepcopy(_items())
    app = bv.postpass(_brief(app_items), INPUTS, NO_TRADES, {}, TODAY, NOW, None, port_df=_df())
    app_sizing = {it["ticker"]: it["sizing"] for it in app["brief"]["grow_today"]["new_picks"]}
    assert app_sizing["P1"]["shares"] == 10 and app_sizing["P1"]["budget_room_capped"] is True
    assert app_sizing["P2"]["budget_room_held"] is True and "shares" not in app_sizing["P2"]
    assert app_sizing["P3"]["shares"] == 5                                    # Financials: no room binds
    _cron_world(monkeypatch)
    one = copy.deepcopy(_items())
    hae._run_daily_budget(TODAY, NOW, INPUTS, [("pick", it) for it in one], (), frame)
    assert {it["ticker"]: it["sizing"] for it in one} == app_sizing
    # the same names split across the cron's two passes (the emailed set first)
    two = copy.deepcopy(_items())
    hae._run_daily_budget(TODAY, NOW, INPUTS, [("pick", two[0])],
                          [("pick", two[1]), ("pick", two[2])], frame)
    # (pass 2 names the carried pass-1 buy among the room's `holders`; every size and status is equal)
    def _no_holders(d):
        return {k: {kk: vv for kk, vv in v.items() if kk != "budget_room_holders"} for k, v in d.items()}
    assert _no_holders({it["ticker"]: it["sizing"] for it in two}) == _no_holders(app_sizing)


def test_19_a_missing_stamp_gives_the_same_withheld_size_on_both_sides(monkeypatch):
    items = _items()
    del items[0]["group_room"]
    app = bv.postpass(_brief(copy.deepcopy(items)), INPUTS, NO_TRADES, {}, TODAY, NOW, None,
                      port_df=_df())
    a = {it["ticker"]: it["sizing"] for it in app["brief"]["grow_today"]["new_picks"]}
    _cron_world(monkeypatch)
    cron_items = copy.deepcopy(items)
    res = hae._run_daily_budget(TODAY, NOW, INPUTS, [("pick", it) for it in cron_items], (),
                                cap_room.frame_of(_df()))
    assert {it["ticker"]: it["sizing"] for it in cron_items} == a
    assert a["P1"]["budget_unknown"] is True
    assert "group" in a["P1"]["budget_reason"]
    assert res["budget"]["room_unknown"] == ["P1"]
    assert cap_room.failure_line(res["budget"]["room_unknown"]).startswith("room_unknown:")


def test_19_the_cache_publishes_rooms_and_bucket_of():
    out = bv.postpass(_brief(copy.deepcopy(_items())), INPUTS, NO_TRADES, {}, TODAY, NOW, None,
                      port_df=_df())
    cache = out["cache"]
    assert cache["rooms"]["state"] == "ok"
    tech = next(r for r in cache["rooms"]["sectors"] if r["sector"] == "Tech")
    assert tech["used_pct"] == pytest.approx(30.0) and tech["committed_pct"] == pytest.approx(5.0)
    assert tech["left_pct"] == pytest.approx(0.0)
    assert cache["bucket_of"]["P1"] == {"sector": "Tech", "sector_exempt": False, "group_set": []}
    assert cache["bucket_of"]["P3"]["sector"] == "Financials"
    # unwired (tests only): no rooms, today's sizes, the cache says it has none
    legacy = bv.postpass(_brief(copy.deepcopy(_items())), INPUTS, NO_TRADES, {}, TODAY, NOW)["cache"]
    assert legacy["rooms"] is None and legacy["bucket_of"] is None
    assert legacy["per_ticker"]["P1"]["shares"] == 20


def test_19_an_unreadable_frame_withholds_every_size_and_publishes_none():
    for bad in (None, pd.DataFrame(columns=["Ticker", "Market Value", "Sector"])):
        out = bv.postpass(_brief(copy.deepcopy(_items())), INPUTS, NO_TRADES, {}, TODAY, NOW, None,
                          port_df=bad)
        assert out["cache"] is None
        assert all(it["sizing"].get("budget_unknown")
                   for it in out["brief"]["grow_today"]["new_picks"])


def test_19_oq3_links_merge_candidates_before_the_meta_is_built():
    grow = _brief([_item("A", 80, 5, 10.0, group_room={"set": ["X"], "worst": False}),
                   _item("B", 70, 5, 10.0, group_room={"set": None})])["grow_today"]
    grow["room_links"] = {"neighbours": {"A": ["B"], "B": ["A"]}, "components": [["A", "B"]],
                          "worst": []}
    rooms = bv.grow_rooms(grow, _df())
    assert rooms["meta"]["A"]["group"] == frozenset({"X", "B"})
    assert rooms["meta"]["B"]["group"] == frozenset({"A"})
    assert bv.grow_rooms(grow, cap_room.NOT_WIRED) is cap_room.NOT_WIRED
    assert grow["new_picks"][0]["group_room"] == {"set": ["X"], "worst": False}      # not mutated


def test_19_attach_room_links_measures_the_surviving_not_held_candidates_priced_or_not():
    data, a, b = _chain_data()
    read = _read(data, _fill(data, {"ANT": 10.0, "CRWD": 10.0, "SNDK": 20.0}))
    cands = {"A": a, "B": b}
    grow = {"tone": "bull", "new_picks": [{"ticker": "A", "price": 10.0}, {"ticker": "B", "price": 20.0}],
            "overflow_picks": [{"ticker": "SNDK", "price": 5.0}, {"ticker": "NOPX"}]}
    before = copy.deepcopy(grow)
    out = gcs.attach_room_links(grow, read, cands, MON)
    assert grow == before and "room_links" not in grow
    # C3b-8b: a priceless pick joins (`allocate` can size it off its own sizing); it has no candidate
    # bundle, so its pairs read unmeasured = linked (the worst case). SNDK is held: never measured.
    assert out["room_links"]["neighbours"] == {"A": ["B", "NOPX"], "B": ["A", "NOPX"],
                                               "NOPX": ["A", "B"]}
    assert out["room_links"]["worst"] == ["NOPX"]       # A-B is a confirmed link, NOPX only unmeasured
    one = gcs.attach_room_links({"tone": "bull", "new_picks": [{"ticker": "A", "price": 10.0}]},
                                read, cands, MON)
    assert "room_links" not in one
    held_day = dict(grow, entry_hold={"check": "trend"})
    assert gcs.attach_room_links(held_day, read, cands, MON) is held_day


# ═══ D (20): the time-context matrix ═════════════════════════════════════════
def _et(y, m, d, hh, mm):
    return cr._ET.localize(datetime.datetime(y, m, d, hh, mm))


def _inputs_for(day):
    return dict(INPUTS, cash_as_of=f"{day.isoformat()}T12:00:00+00:00")


def test_20_dst_two_run_property_the_10_45_slot_sees_the_09_45_size_as_committed(monkeypatch):
    # Mon 2027-03-15: the first trading day after the US clocks changed (EDT). Both slots run:
    # 09:45 emails and WRITES P1's size; 10:45 sees it as an allocation and may not pass the room.
    day = datetime.date(2027, 3, 15)
    inputs = _inputs_for(day)
    frame = cap_room.frame_of(_df())
    store: dict = {}
    saved = _cron_world(monkeypatch, store=store)
    run1 = [_item("P1", 80, 20, 50.0)]
    hae._run_daily_budget(day, _et(2027, 3, 15, 9, 45), inputs, [("pick", run1[0])], (), frame)
    assert [r["ticker"] for r in saved] == ["P1"] and saved[0]["shares"] == 10
    assert saved[0]["sector"] == "Tech" and saved[0]["sector_exempt"] is False
    assert saved[0]["group_set"] == [] and saved[0]["sizing_version"] == dbud.BUDGET_SIZING_VERSION
    # 10:45: P1 again (reserved, never re-sized) plus a NEW Tech name: no room left
    run2 = [_item("P1", 80, 20, 50.0), _item("Q", 70, 20, 50.0)]
    res = hae._run_daily_budget(day, _et(2027, 3, 15, 10, 45), inputs,
                                [("pick", run2[0]), ("pick", run2[1])], (), frame)
    p1, q = run2[0]["sizing"], run2[1]["sizing"]
    assert p1.get("budget_reserved") is True and p1["shares"] == 10
    assert q["budget_room_held"] is True and "shares" not in q
    assert res["budget"]["room_unknown"] == []
    assert [r["ticker"] for r in saved] == ["P1"]                       # first writer wins, nothing new
    # together they never pass the room: 500 dollars of Tech room, 500 charged
    assert p1["shares"] * 50.0 <= 3500.0 - 3000.0 + 1e-6


def test_20_an_emailed_name_this_run_does_not_decide_still_charges_its_own_buckets(monkeypatch):
    day = datetime.date(2027, 3, 15)
    frame = cap_room.frame_of(_df())
    stamped = {"P1": _loaded_row({"shares": 10, "dollars": 500.0, "source": "scan:watchlist",
                                  "sector": "Tech", "sector_exempt": False, "group_set": []})}
    _cron_world(monkeypatch, allocs=stamped)
    q = _item("Q", 70, 20, 50.0)
    hae._run_daily_budget(day, _et(2027, 3, 15, 10, 45), _inputs_for(day), [("pick", q)], (), frame)
    assert q["sizing"]["budget_room_held"] is True and q["sizing"]["budget_room_worst"] is False
    # a legacy row (written before the DDL: no stamp keys) is charged worst case: every sector room
    legacy = {"ZZZZ": {"shares": 10, "dollars": 500.0, "source": "scan:watchlist",
                       "created_at": None, "released_at": None}}
    _cron_world(monkeypatch, allocs=legacy)
    q2 = _item("Q", 70, 20, 50.0)
    hae._run_daily_budget(day, _et(2027, 3, 15, 10, 45), _inputs_for(day), [("pick", q2)], (), frame)
    assert q2["sizing"]["budget_room_held"] is True and q2["sizing"]["budget_room_worst"] is True


def test_20_weekend_after_hours_and_late_trades():
    ref = bv.postpass(_brief(copy.deepcopy(_items())), INPUTS, NO_TRADES, {}, TODAY, NOW, None,
                      port_df=_df())
    sat = datetime.date(2026, 10, 17)
    sat_now = datetime.datetime(2026, 10, 17, 15, 0, tzinfo=datetime.timezone.utc)
    wk = bv.postpass(_brief(copy.deepcopy(_items())), INPUTS, NO_TRADES, {}, sat, sat_now, None,
                     port_df=_df())
    # a weekend visit sizes from the same frame and stamps (no assertion about Friday's after-close)
    assert wk["brief"]["grow_today"]["new_picks"][0]["sizing"]["shares"] == 10
    # after hours (16:05 vs 20:00 ET, same day): identical per-ticker results
    for hh, mm in ((21, 5), (1, 0)):
        late = datetime.datetime(2026, 10, 16 + (1 if hh < 9 else 0), hh, mm,
                                 tzinfo=datetime.timezone.utc)
        out = bv.postpass(_brief(copy.deepcopy(_items())), INPUTS, NO_TRADES, {}, TODAY, late, None,
                          port_df=_df())
        assert ({i["ticker"]: i["sizing"] for i in out["brief"]["grow_today"]["new_picks"]}
                == {i["ticker"]: i["sizing"] for i in ref["brief"]["grow_today"]["new_picks"]})


def test_20_a_buy_dated_yesterday_counts_once_through_market_value_and_a_late_sell_opens_room():
    cand = _c("T", 80, 6, 50.0, group=None)
    # P bought yesterday (late logged): in the frame's MV (Tech 33%), no allocation, nothing logged today
    rows = [("P", 3300.0, "Tech"), ("Y", 6700.0, "Energy")]
    once = _run([cand], rows)["per_ticker"]["T"]
    assert once["shares"] == 4                                   # 200 dollars of room, counted once
    # a SELL dated yesterday (late): the frame is lower, the room opens exactly once
    opened = _run([_c("T", 80, 6, 50.0, group=None)],
                  [("P", 3000.0, "Tech"), ("Y", 6700.0, "Energy")])["per_ticker"]["T"]
    assert opened["shares"] == 6 and opened["status"] == "sized"                # 35% of 9,700 - 3,000 = 395 >= 300
    # an emailed size that is logged today is replaced by the logged buy (in the MV), never both
    row = _alloc("T", 4, 50.0, sector="Tech", group=None)
    both = _run([_c("T", 80, 6, 50.0, group=None)], rows, allocs={"T": row},
                logged={"T": 200.0})["per_ticker"]["T"]
    assert both["shares"] == once["shares"] == 4                 # never charged on top: same room as with neither


# ═══ E (21): the cron's `is` dedupe survives the stamping copies ═════════════
def test_21_the_emailed_pick_is_not_also_an_other_after_the_group_pass_copies(monkeypatch):
    grow = {"tone": "bull", "new_picks": [tcb._pick("AAA", 80), tcb._pick("BBB", 70)],
            "add_positions": []}
    out = gc.apply_to_grow(grow, {"state": "not_applicable"})
    picks = out["new_picks"]
    assert all(p is not o for p, o in zip(picks, grow["new_picks"]))          # copies
    calls = []
    real = cr.run_daily_budget

    def spy(*a, **k):
        calls.append((a, k))
        return real(*a, **k)
    monkeypatch.setattr(cr, "run_daily_budget", spy)
    s = tcb.Scan(monkeypatch, picks)
    (args, kw), = calls
    emailed, others = args[3], args[4]
    assert [it for _k, it in emailed] == [picks[0]] and emailed[0][1] is picks[0]
    assert len(others) == 1 and others[0][1] is picks[1]                      # never the emailed one
    assert not any(it is picks[0] for _k, it in others)
    assert kw["room_frame"] is tcb._FRAME
    # the budget-adjusted sizes landed on the very objects the rec log reads
    assert s.rec_row("AAA")["rec_shares"] == 24 and s.rec_row("BBB")["rec_shares"] == 16


# ═══ F (22): a trend-held day ════════════════════════════════════════════════
def test_22_on_a_held_day_no_candidate_reaches_allocate_and_no_unknown_appears():
    grow = {"tone": "bull", "entry_hold": {"check": "trend"}, "new_picks": [],
            "add_positions": [], "overflow_picks": []}
    out = bv.postpass(_brief([], entry_hold={"check": "trend"}), INPUTS, NO_TRADES, {}, TODAY, NOW,
                      None, port_df=_df())
    assert out["cache"]["per_ticker"] == {} and out["cache"]["bucket_of"] == {}
    assert out["cache"]["rooms"]["state"] == "ok"
    assert not any(e.get("status") == "budget_unknown" for e in out["cache"]["per_ticker"].values())
    # the group pass moves nothing on a held day, and the links are not measured
    assert gc.apply_to_grow(grow, {"state": "not_applicable"})["new_picks"] == []
    assert gcs.attach_room_links(grow, {}, {}, MON) is grow
    # the cron: no emailed item, no budget call, no room_unknown
    assert cap_room.unknown_names(bv.grow_rooms(grow, _df()), []) == []


# ═══ G (23): versions and the golden file ════════════════════════════════════
def test_23_versions_are_equal_and_14_and_the_history_lines_are_dated():
    # 13 -> 14 with BuyWindowSplit Part 2 C3b-8b (2026-12-26); versions 11-13's own lines stay pinned
    assert dbud.BUDGET_SIZING_VERSION == daily_briefing.SIZING_FORMULA_VERSION == 14
    src = (ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")
    assert re.search(r"^#\s+11 = ClusterWeightUncapped C5b \(2026-12-24\)", src, re.M)
    assert re.search(r"^#\s+12 = BuyWindowSplit Part 2 C3b-4 \(2026-12-26\)", src, re.M)
    assert re.search(r"^#\s+13 = BuyWindowSplit Part 2 C3b-8a \(2026-12-26\)", src, re.M)
    assert re.search(r"^#\s+14 = BuyWindowSplit Part 2 C3b-8b \(2026-12-26\)", src, re.M)
    assert re.search(r"^#\s+10 = ", src, re.M)                       # a number is never reused
    bsrc = (ROOT / "stock_analyzer" / "daily_budget.py").read_text(encoding="utf-8")
    assert "# Version 11 (ClusterWeightUncapped C5b, 2026-12-24)" in bsrc
    assert "# Version 12 (BuyWindowSplit Part 2 C3b-4, 2026-12-26)" in bsrc
    assert "# Version 13 (BuyWindowSplit Part 2 C3b-8a, 2026-12-26)" in bsrc
    assert "# Version 14 (BuyWindowSplit Part 2 C3b-8b, 2026-12-26)" in bsrc


def test_23_the_golden_file_moved_only_by_its_version():
    text = (ROOT / "tests" / "fixtures" / "grow_today_golden.json").read_text(encoding="utf-8")
    assert set(re.findall(r'"sizing_version":\s*(\d+)', text)) == {"14"}   # 13 until C3b-8b, 12 until C3b-8a, 11 until C3b-4
    assert json.loads(text)


# ═══ H: room_unknown reddens the lane ════════════════════════════════════════
def test_h_a_missing_frame_withholds_every_size_and_reddens_the_scan_lane(monkeypatch):
    ok = tcb.Scan(monkeypatch, [tcb._pick("AAA", 80)], [tcb._entry("WLB", 70)])
    assert ok.rc == 0 and "~16 shares between $99.00 and $101.00" in ok.emails["morning-action"]
    bad = tcb.Scan(monkeypatch, [tcb._pick("AAA", 80)], [tcb._entry("WLB", 70)], frame=None)
    assert bad.rc == 1
    assert "morning-action" in bad.sent                                 # the BUY call email still goes
    assert bad.rec_row("AAA")["rec_budget_state"] == hr.BUDGET_UNKNOWN
    assert bad.written == []


def test_h_no_budget_inputs_and_no_frame_is_no_false_red(monkeypatch):
    # the scan with no scanner results: neither `budget_inputs` nor a frame; the budget stopped for
    # its own reason, so the holdings frame is not what withheld anything
    s = tcb.Scan(monkeypatch, [tcb._pick("AAA", 80)], [], budget_inputs=None, frame=None)
    assert s.rc == 0
    assert not any("room_unknown" in str(n) for n in s.notified)
    _cron_world(monkeypatch)
    out = hae.run_daily_budget(TODAY, NOW, None, [("pick", tcb._pick("AAA", 80))], (),
                               room_frame=None)
    assert not out["budget"]["room_unknown"] and out["budget"]["state"] == "unknown"
    # good inputs and no frame: the frame IS what withheld the size
    out = hae.run_daily_budget(TODAY, NOW, INPUTS, [("pick", tcb._pick("AAA", 80))], (),
                               room_frame=None)
    assert out["budget"]["room_unknown"] == ["frame"]


def test_h_the_no_scanner_results_return_carries_the_frame_of_an_ok_ctx():
    port = _df()
    ctx = {"ok": True, "errors": [], "port_df": port}
    out = hae.compute_morning_picks(TODAY, scanner_results=None, ctx=ctx)
    assert out["errors"] == ["no scanner results"] and out["cap_room_frame"] == cap_room.frame_of(port)
    assert "cap_room_frame" not in hae.compute_morning_picks(TODAY, scanner_results=None)
    bad = hae.compute_morning_picks(TODAY, scanner_results=None, ctx={"ok": False})
    assert "cap_room_frame" not in bad


def test_19_bucket_of_is_none_exactly_when_rooms_is_none():
    items = copy.deepcopy(_items())
    rooms = cap_room.build_rooms(cap_room.frame_of(_df()), items)
    assert cap_room.usable(rooms)
    cands = bv.collect_candidates(_brief(items)["grow_today"])
    assert bv.bucket_of(cands, rooms, {"rooms": {"groups": [], "sectors": []}}) is not None
    assert bv.rooms_cache({"state": "unknown"}, rooms) is None
    assert bv.bucket_of(cands, rooms, {"state": "unknown"}) is None            # usable rooms, no summary
    assert bv.bucket_of(cands, cap_room.NOT_WIRED, {"rooms": {}}) is None


def test_h_a_missing_stamp_reddens_the_lane_and_names_the_ticker(monkeypatch):
    pick = tcb._pick("AAA", 80)
    del pick["group_room"]
    s = tcb.Scan(monkeypatch, [pick], [tcb._entry("WLB", 70)])
    assert s.rc == 1
    assert s.rec_row("AAA")["rec_budget_state"] == hr.BUDGET_UNKNOWN
    assert {r["ticker"] for r in s.written} == {"WLB"}                  # the stamped name was sized


def test_h_the_intraday_lane_reddens_on_a_missing_stamp_and_still_emails(monkeypatch):
    rc, emails, written, _ = tcb._run_intraday(monkeypatch, [tcb._pick("AAA", 80)], allocations={})
    assert rc == 0 and [r["ticker"] for r in written] == ["AAA"]        # control: stamped, sized
    assert written[0]["sector"] == "Tech" and written[0]["group_set"] == []
    pick = tcb._pick("BBB", 80)
    del pick["group_room"]
    rc, emails, written, _ = tcb._run_intraday(monkeypatch, [pick], allocations={})
    assert rc == 1 and "room_unknown" in cr._LAST_LANE_FAILURE_DETAIL and "BBB" in cr._LAST_LANE_FAILURE_DETAIL
    assert "BBB" in emails["intraday-entry"] and written == []          # the call goes out, no size
    src = (ROOT / "cron_runner.py").read_text(encoding="utf-8")
    assert src.count("cap_room.failure_line(") == 2                     # scan and intraday


def test_h_failure_line_and_log_suffix():
    assert cap_room.failure_line(None) is None and cap_room.failure_line([]) is None
    assert "holdings frame" in cap_room.failure_line(["frame"])
    assert "AAA, BBB" in cap_room.failure_line(["AAA", "BBB"])
    assert cap_room.rooms_log_suffix(None) == " · rooms: n/a"
    assert cap_room.rooms_log_suffix({"groups": [], "sectors": []}) == (
        " · rooms: no sector or group charged today")
    summ = {"sectors": [{"sector": "Tech", "used_pct": 30.0, "committed_pct": 5.0, "left_pct": 0.0}],
            "groups": [{"label": "ANT, CRWD", "used_pct": 20.0, "committed_pct": 0.0,
                        "left_pct": 15.0, "worst": True}]}
    line = cap_room.rooms_log_suffix(summ, ["Q"])
    assert "sector Tech 30.0%+5.0% today, 0.0% left" in line
    assert "group ANT, CRWD" in line and "(worst)" in line and line.endswith("room_unknown=Q")


def test_h_carry_names_only_the_logged_names_the_pass_sized():
    res = {"state": "ok", "per_ticker": {
        "A": {"status": "sized", "dollars": 100.0}, "B": {"status": "budget_partial", "dollars": 50.0},
        "C": {"status": "sized", "dollars": 70.0}, "D": {"status": "budget_exhausted"}}}
    assert cap_room.carry(res, {"A": 1.0, "B": 2.0, "D": 3.0}) == {"A": 100.0, "B": 50.0}
    assert cap_room.carry(res, None) == {} and cap_room.carry({"state": "unknown"}, {"A": 1}) == {}
    assert dbud.SIZED == "sized" and dbud.BUDGET_PARTIAL == "budget_partial"


def test_h_pass_two_charges_pass_ones_size_for_a_name_already_logged(monkeypatch):
    recorded = []
    real = hae._daily_budget.allocate

    def spy(*a, **k):
        recorded.append(k.get("rooms"))
        return real(*a, **k)
    monkeypatch.setattr(hae._daily_budget, "allocate", spy)
    logged_df = pd.DataFrame([{"traded_at": "2026-10-16T13:30:00+00:00", "action": "BUY",
                               "ticker": "P1", "shares": 1, "price": 50.0}])
    _cron_world(monkeypatch, day_trades=logged_df)
    p1, q = _item("P1", 80, 4, 50.0), _item("Q", 70, 2, 50.0)
    hae._run_daily_budget(TODAY, NOW, dict(INPUTS, cash_as_of="2026-10-16T13:45:00+00:00"),
                          [("pick", p1)], [("pick", q)], cap_room.frame_of(_df()))
    assert recorded[0]["extra_committed"] is None
    assert recorded[1]["extra_committed"] == {"P1": p1["sizing"]["total_cost"]}


# ═══ I: the allocation-row stamps (db) ═══════════════════════════════════════
class _Res:
    def __init__(self, data):
        self.data = data


class _MissingCol(Exception):
    code = "42703"


def _missing(col):
    return _MissingCol(f"column new_position_budget_allocations.{col} does not exist")


class _Q:
    def __init__(self, c):
        self.c = c

    def upsert(self, records, **kw):
        self.c.upserts.append(records)
        self.c.pending = "upsert"
        return self

    def select(self, cols):
        self.c.selects.append(cols)
        self.c.pending = "select"
        return self

    def eq(self, *a):
        return self

    def order(self, *a, **k):
        return self

    def limit(self, *a):
        return self

    def execute(self):
        script = self.c.script[self.c.pending]
        step = script.pop(0) if len(script) > 1 else script[0]
        if isinstance(step, Exception):
            raise step
        return _Res(step)


class _Client:
    def __init__(self, select=None, upsert=None):
        self.script = {"select": select or [[]], "upsert": upsert or [[]]}
        self.upserts, self.selects, self.pending = [], [], None

    def table(self, name):
        assert name == "new_position_budget_allocations"
        return _Q(self)


@pytest.fixture
def dbfix(monkeypatch):
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "is_readonly", lambda: False)
    monkeypatch.setattr(db, "_alloc_stamp_missing_at", None)
    yield
    db._CLIENT = None


def _wrow(tk="AAPL", **kw):
    r = {"budget_date": "2026-10-15", "ticker": tk, "dollars": 1000.0, "shares": 10, "price": 100.0,
         "composite_score": 80.0, "source": "scan:morning", "basis_dollars": 8000.0,
         "budget_pct": 10.0}
    r.update(kw)
    return r


def test_i_stamps_are_written_uniformly_and_only_when_a_row_carries_one(dbfix):
    c = db._CLIENT = _Client()
    stamp = cap_room.row_stamp({"sector": "Tech", "group": frozenset({"X", "A"})})
    out = db.save_budget_allocations([_wrow("AAPL", **stamp, sizing_version=11), _wrow("MSFT")])
    assert out["saved"] == 2 and out["error"] is None and "stamps_dropped" not in out
    a, m = c.upserts[0]
    assert (a["sector"], a["sector_exempt"], a["group_set"], a["sizing_version"]) == (
        "Tech", False, ["A", "X"], 11)
    assert all(m[k] is None for k in db.BUDGET_ALLOC_STAMP_COLS)     # the keys stay uniform, NULL
    c2 = db._CLIENT = _Client()
    db.save_budget_allocations([_wrow("AAPL")])
    assert not any(k in c2.upserts[0][0] for k in db.BUDGET_ALLOC_STAMP_COLS)   # a legacy batch


def test_i_save_falls_back_without_the_columns_when_the_ddl_is_missing(dbfix):
    c = db._CLIENT = _Client(upsert=[_missing("group_set"), []])
    stamp = cap_room.row_stamp({"sector": None, "group": None})
    out = db.save_budget_allocations([_wrow("AAPL", **stamp, sizing_version=11)])
    assert out["saved"] == 1 and out["error"] is None and out["stamps_dropped"] is True
    assert len(c.upserts) == 2
    assert "sector_exempt" in c.upserts[0][0] and "group_set" in c.upserts[0][0]
    assert not any(k in c.upserts[1][0] for k in db.BUDGET_ALLOC_STAMP_COLS)
    assert c.upserts[1][0]["ticker"] == "AAPL" and c.upserts[1][0]["dollars"] == 1000.0
    # any other error is returned, never retried away
    c3 = db._CLIENT = _Client(upsert=[RuntimeError("boom")])
    bad = db.save_budget_allocations([_wrow("AAPL", **stamp)])
    assert bad["saved"] == 0 and "boom" in bad["error"] and len(c3.upserts) == 1


def test_i_load_reads_the_stamps_and_the_round_trip_keeps_each_state(dbfix):
    rows = [
        {"ticker": "EXM", "shares": 1, "dollars": 100.0, "source": "scan:morning", "created_at": None,
         "released_at": None, "sector": None, "sector_exempt": True, "group_set": ["A"],
         "sizing_version": 11},
        {"ticker": "UNR", "shares": 1, "dollars": 100.0, "source": None, "created_at": None,
         "released_at": None, "sector": None, "sector_exempt": None, "group_set": None,
         "sizing_version": None},
        {"ticker": "EMP", "shares": 1, "dollars": 100.0, "source": None, "created_at": None,
         "released_at": None, "sector": "Tech", "sector_exempt": False, "group_set": [],
         "sizing_version": 11},
        {"ticker": "STR", "shares": 1, "dollars": 100.0, "source": None, "created_at": None,
         "released_at": None, "sector": "Tech", "sector_exempt": False, "group_set": '["B", "A"]',
         "sizing_version": 11},
    ]
    c = db._CLIENT = _Client(select=[rows])
    out = db.load_budget_allocations_or_none("2026-10-15")
    assert c.selects[0].endswith("sector,sector_exempt,group_set,sizing_version")
    m = {t: cap_room.meta_from_row(r) for t, r in out.items()}
    assert m["EXM"]["sector"] is None and m["EXM"]["group"] == frozenset({"A"})       # exempt
    assert m["UNR"]["sector"] is UNKNOWN and m["UNR"]["group"] is UNKNOWN             # unreadable / NULL
    assert m["EMP"]["sector"] == "Tech" and m["EMP"]["group"] is None                 # [] = no group
    assert m["STR"]["group"] == frozenset({"A", "B"})                                 # a JSON string
    assert out["EXM"]["sizing_version"] == 11 and out["UNR"]["sizing_version"] is None


def test_i_the_boolean_marks_an_exempt_row_and_a_sector_named_exempt_is_a_sector():
    ex = cap_room.row_stamp({"sector": None, "group": None})
    assert ex == {"sector": None, "sector_exempt": True, "group_set": []}
    assert cap_room.meta_from_row(ex)["sector"] is None
    named = cap_room.row_stamp({"sector": "(exempt)", "group": frozenset()})
    assert named["sector_exempt"] is False
    assert cap_room.meta_from_row(named)["sector"] == "(exempt)"
    unk = cap_room.row_stamp({"sector": UNKNOWN, "group": UNKNOWN})
    assert unk == {"sector": None, "sector_exempt": None, "group_set": None}
    assert cap_room.meta_from_row(unk) == {"sector": UNKNOWN, "group": UNKNOWN, "group_worst": False}
    assert cap_room.row_stamp("junk")["group_set"] is None


def test_i_load_falls_back_to_the_legacy_select_and_skips_the_wide_one_for_a_while(dbfix):
    legacy = [{"ticker": "AAPL", "shares": 10, "dollars": 1000.0, "source": "scan:morning",
               "created_at": None, "released_at": None}]
    c = db._CLIENT = _Client(select=[_missing("sector_exempt"), legacy, legacy])
    out = db.load_budget_allocations_or_none("2026-10-15")
    assert out == {"AAPL": {"shares": 10.0, "dollars": 1000.0, "source": "scan:morning",
                            "created_at": None, "released_at": None}}               # no stamp keys
    assert c.selects[0].endswith("sizing_version") and not c.selects[1].endswith("sizing_version")
    meta = cap_room.meta_from_row(out["AAPL"])
    assert meta["sector"] is UNKNOWN and meta["group"] is UNKNOWN                   # worst case
    db.load_budget_allocations_or_none("2026-10-15")                                # within the window
    assert not c.selects[2].endswith("sizing_version")
    # any other read error is the offline sentinel, never a fallback
    db._alloc_stamp_missing_at = None
    db._CLIENT = _Client(select=[RuntimeError("down")])
    assert db.load_budget_allocations_or_none("2026-10-15") is None


# ═══ J: the carried wording items ════════════════════════════════════════════
def test_j_a_group_at_the_cap_only_through_a_name_bought_today_says_would_be():
    rows = [("X", 2000.0, "S1"), ("Z", 2000.0, "S2"), ("Y", 6000.0, "S3")]
    cand = _c("T", 80, 4, 100.0, sector="S4", group=["X"])
    meta = {"M": {"sector": "S5", "group": frozenset({"X", "Z"})}}
    e = _run([cand], rows, logged={"M": 100.0}, meta=meta)["per_ticker"]["T"]
    assert e["status"] == "budget_exhausted" and e["exhausted_by"] == "group_room"
    assert e["room_at_cap"] is True and e["room_merged"] is True
    note = hr.room_note_from_sizing(dbud.apply_to_sizing(_sz(4, 100.0), e))
    assert " would be at or above your " in note and f"{GROUP_CEILING:g}% group cap" in note
    # control: the group at the cap on its own says "is"
    own = _run([_c("T", 80, 4, 100.0, sector="S4", group=["X"])],
               [("X", 3500.0, "S1"), ("Y", 6500.0, "S3")])["per_ticker"]["T"]
    assert own["room_at_cap"] is True and own["room_merged"] is False
    own_note = hr.room_note_from_sizing(dbud.apply_to_sizing(_sz(4, 100.0), own))
    assert " is at or above your " in own_note and "would be" not in own_note
    # a sector at the cap is never "merged"
    sec = _run([_c("T", 80, 4, 100.0)], [("X", 3500.0, "Tech"), ("Y", 6500.0, "Energy")])
    assert sec["per_ticker"]["T"]["room_merged"] is False


def _sz(shares, price):
    return {"shares": shares, "total_cost": round(shares * price, 2), "stop": 1.0,
            "uncapped_shares": shares}


def test_j_room_used_means_the_room_would_have_bought_a_share_without_todays_charges():
    rows = [("X", 3499.0, "Tech"), ("Y", 6501.0, "Energy")]
    row = _alloc("M", 1, 100.0, sector="Tech", group=None)
    # the holdings alone leave one dollar: an emailed size is not what stopped the buy
    e = _run([_c("T", 80, 4, 100.0, group=None)], rows, allocs={"M": row})["per_ticker"]["T"]
    assert e["status"] == "budget_exhausted" and e["room_used"] is False
    # a room of two shares, one taken by the emailed size: today's buy did use it
    rows2 = [("X", 3300.0, "Tech"), ("Y", 6700.0, "Energy")]
    f = _run([_c("T", 80, 4, 100.0, group=None)], rows2,
             allocs={"M": _alloc("M", 2, 100.0, sector="Tech", group=None)})["per_ticker"]["T"]
    assert f["status"] == "budget_exhausted" and f["room_used"] is True

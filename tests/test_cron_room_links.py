"""BuyWindowSplit Part 2 C3b-8b (LaneNamesNoRoomLinks / CandidatePairUnmeasured, the cron leg): the scan and
intraday emails link the emailed Watchlist entries and every unreleased allocation into the group room
(docs/plans/buywindowsplit-part2 spec; planner check c3b8b), and Grow Today links a priceless pick.

`headless_alert_engine._run_daily_budget` gains a keyword-only `link_spec`: a link pass that sits after its
own strict allocations read and before `cap_room.build_rooms`, on the same `allocs` the Ledger charges.
The decision (`lane_room_links.link_names` with `also`, `measure`, `extend`) is the one Home runs.

The invariants pinned here: `link_spec=None` is the code that ran before; a Watchlist entry that moves with
a Grow pick shares the group room with it (X + P + W stays under GROUP_CEILING); an unreleased allocation
name links, a released one does not; a missing history is fetched once and then reads linked; every failure
ends in a linked state, never Grow-only; the stamps the rows carry hold the links, so the next run's Ledger
merges through them (AllocOnlyChainUnmerged); no new email text; the versions are 14.
"""
import ast
import copy
import datetime
import json
import pathlib
import re
from contextlib import ExitStack
from unittest import mock

import pandas as pd
import pytest

import cron_runner as cr
from stock_analyzer import cap_room, daily_briefing, db
from stock_analyzer import daily_budget as dbud
from stock_analyzer import group_cap_surfaces
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import lane_room_links as L
from stock_analyzer.constants import GROUP_CEILING
from tests import test_cron_daily_budget as tcb
from tests import test_cron_price_hold as ph
from tests import test_watchlist_entries_headless as wlh
from tests._ast_cache import shared_tree
from tests.test_cap_room import MON, SAT, _closes, _entry, _rets
from tests.test_cap_room_wiring import _cron_world, _df, _item

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
NOW_MON = datetime.datetime(2026, 12, 21, 14, 50, tzinfo=datetime.timezone.utc)      # 09:50 ET
# net capital 10,000 -> day budget 4,000; the leverage room (8,500) never binds these sizes
INPUTS = {"gross_book": 14000.0, "net_capital": 10000.0, "basis_state": "levered",
          "cash_balance": -4000.0, "cash_as_of": "2026-12-21T14:45:00+00:00"}
FRAME = cap_room.frame_of(_df())          # X holds 30% of 10,000 (Tech), Y 70% (Energy)
GRP_X = {"set": ["X"], "as_of": None, "worst": False}     # joins held X's group
FREE = {"set": None, "as_of": None, "worst": False}
CAP = GROUP_CEILING / 100.0 * 10000.0                      # the group's dollar cap on the 10,000 book
ROOM_X = CAP - 3000.0                                      # what X's group can still take (500)


def _p(tk, comp, shares, price=50.0, sector="Health", group=GRP_X, **kw):
    """A Grow pick (kind "pick" / "intraday": composite_score)."""
    return _item(tk, comp, shares, price, sector=sector, group_room=dict(group), **kw)


def _w(tk, score, shares, price=50.0, sector="Financials", group=FREE, **kw):
    """A Watchlist entry (kind "entry": `score` IS the composite)."""
    return _item(tk, 0, shares, price, sector=sector, group_room=dict(group), score=score, **kw)


def _bundles():
    """P, W and P2 share one return stream (linked); E and W1 are independent of it."""
    base = _rets(11, 200)
    return {
        "P": _entry(_closes(base)),
        "W": _entry(_closes(base + 0.02 * _rets(12, 200))),
        "P2": _entry(_closes(base + 0.02 * _rets(13, 200))),
        "E": _entry(_closes(_rets(31, 200))),
        "W1": _entry(_closes(_rets(41, 200))),
    }


def _run(mp, emailed, others=(), *, allocs=None, store=None, spec=None, links=None, today=MON,
         now=NOW_MON, known=(), frame=FRAME):
    saved = _cron_world(mp, allocs=allocs, store=store)
    kw = {} if spec is None else {"link_spec": spec}
    out = hae.run_daily_budget(today, now, INPUTS, emailed, others, room_frame=frame,
                               known_items=list(known), room_links=links, **kw)
    return out, saved


def _spec(grow=None, also=(), bundles=None):
    return {"grow": grow, "also": list(also), "bundles": dict(bundles or {})}


def _dollars(out, tk):
    e = out["per_ticker"].get(tk) or {}
    return e.get("dollars") if e.get("status") in (dbud.SIZED, dbud.BUDGET_PARTIAL) else 0.0


def _row(tk, dollars, shares, *, sector="Financials", group=(), released=None, source="scan:watchlist",
         version=14):
    return {"shares": shares, "dollars": dollars, "source": source, "created_at": None,
            "released_at": released,
            **cap_room.row_stamp({"sector": sector, "group": frozenset(group) if group else None}),
            "sizing_version": version}


# ═════════════════ T7: the 09:45 chain through the real run_daily_budget ═════════════════
def _chain_world(p_shares=20):
    p, w = _p("P", 80, p_shares), _w("W", 70, 20)
    grow = {"new_picks": [p], "overflow_picks": []}
    return p, w, grow


def test_t7_a_watchlist_entry_linked_to_a_grow_pick_shares_the_group_room_with_it(monkeypatch):
    p, w, grow = _chain_world()
    out, saved = _run(monkeypatch, [("pick", copy.deepcopy(p)), ("entry", copy.deepcopy(w))],
                      spec=_spec(grow, ["W"], _bundles()))
    assert out["links_failed"] is None and out["links_line"].startswith("room links: +1 name(s) (W) over 1 Grow")
    dp, dw = _dollars(out, "P"), _dollars(out, "W")
    assert dp > 0 and dp + dw <= ROOM_X + 1e-6, (dp, dw)           # X + P + W stays at or under the cap
    rows = {r["ticker"]: r for r in saved}
    assert set(rows) >= {"P"}
    # control: the same run with no link pass lets the unlinked W take its own full size on top of P
    ctl, _ = _run(monkeypatch, [("pick", copy.deepcopy(p)), ("entry", copy.deepcopy(w))])
    assert "links_line" not in ctl and _dollars(ctl, "W") > dw
    assert _dollars(ctl, "P") + _dollars(ctl, "W") > ROOM_X + 1.0   # the cap was breakable without it


# ═════════════════ T8 / T9: the intraday run against the 09:45 Watchlist rows ═════════════════
def _w_row(released=None, dollars=1000.0, shares=20):
    return {"W": _row("W", dollars, shares, released=released, group=())}


def test_t8_an_intraday_entry_linked_to_a_0945_watchlist_row_counts_that_rows_dollars(monkeypatch):
    p = _p("P", 80, 20)
    grow = {"new_picks": [p], "overflow_picks": []}
    out, _ = _run(monkeypatch, [("intraday", copy.deepcopy(p))], allocs=_w_row(),
                  spec=_spec(grow, [], _bundles()))
    assert out["links_failed"] is None and "(W)" in out["links_line"]
    assert _dollars(out, "P") == 0.0                      # X 3000 + W 1000 is over the cap: no room
    ctl, _ = _run(monkeypatch, [("intraday", copy.deepcopy(p))], allocs=_w_row())
    assert _dollars(ctl, "P") == pytest.approx(ROOM_X)    # unlinked: W's dollars were not counted


def test_t9_a_released_watchlist_row_is_not_linked_and_not_charged(monkeypatch):
    p = _p("P", 80, 20)
    grow = {"new_picks": [p], "overflow_picks": []}
    rel = _w_row(released="2026-12-21T14:48:00+00:00")
    out, _ = _run(monkeypatch, [("intraday", copy.deepcopy(p))], allocs=rel,
                  spec=_spec(grow, [], _bundles()))
    ctl, _ = _run(monkeypatch, [("intraday", copy.deepcopy(p))], allocs=rel)
    assert out["links_line"] == "room links: nothing to add"
    assert _dollars(out, "P") == _dollars(ctl, "P") == pytest.approx(ROOM_X)


# ═════════════════ T10 / T11: a missing history, a failure ═════════════════
def test_t10_a_missing_bundle_is_fetched_once_per_name_then_reads_linked(monkeypatch):
    calls = []

    def _boom(t, period="6mo"):
        calls.append((t, period))
        raise RuntimeError("provider down")
    monkeypatch.setattr(hae, "fetch_price_history", _boom)
    p = _p("P", 80, 20)
    grow = {"new_picks": [p], "overflow_picks": []}
    allocs = {"W": _row("W", 1000.0, 20, group=()), "W1": _row("W1", 100.0, 2, group=())}
    out, _ = _run(monkeypatch, [("intraday", copy.deepcopy(p))], allocs=allocs,
                  spec=_spec(grow, [], {"P": _bundles()["P"]}))
    assert sorted(calls) == [("W", "6mo"), ("W1", "6mo")]            # one attempt per name, not per pair
    assert out["links_failed"] is None                               # a missing history is not a failure
    assert "histories fetched 0, failed 2" in out["links_line"] and "3 unmeasured" in out["links_line"]
    assert _dollars(out, "P") == 0.0                                 # unmeasured = linked: W counted


def test_t10_a_fetched_history_is_used_and_counted(monkeypatch):
    bd = _bundles()
    monkeypatch.setattr(hae, "fetch_price_history", lambda t, period="6mo": bd[t]["df"])
    p = _p("P", 80, 20)
    grow = {"new_picks": [p], "overflow_picks": []}
    out, _ = _run(monkeypatch, [("intraday", copy.deepcopy(p))], allocs={"W1": _row("W1", 100.0, 2, group=())},
                  spec=_spec(grow, [], {"P": bd["P"]}))
    assert "histories fetched 1, failed 0" in out["links_line"] and "1 clear" in out["links_line"]
    assert _dollars(out, "P") == pytest.approx(ROOM_X)               # E and W1 are independent: clear


def test_t11_a_measure_failure_reads_every_pair_linked_and_says_so(monkeypatch):
    def _boom(*_a, **_k):
        raise RuntimeError("measure exploded")
    monkeypatch.setattr(L, "measure", _boom)
    p = _p("P", 80, 20)
    grow = {"new_picks": [p], "overflow_picks": []}
    out, _ = _run(monkeypatch, [("intraday", copy.deepcopy(p))], allocs=_w_row(),
                  spec=_spec(grow, [], _bundles()))
    assert out["links_failed"].startswith("RuntimeError: measure exploded")
    assert out["links_line"].startswith("room links: FAILED (RuntimeError: measure exploded)")
    assert out["links_line"].endswith("-- every pair read linked")
    assert _dollars(out, "P") == 0.0 and out["budget"]["state"] == "ok"       # linked, never Grow-only


def test_t11_the_names_and_the_extension_both_failing_falls_back_to_link_candidates(monkeypatch):
    def _boom(*_a, **_k):
        raise RuntimeError("all gone")
    monkeypatch.setattr(L, "link_names", _boom)
    monkeypatch.setattr(L, "extend", _boom)
    p = _p("P", 80, 20)
    grow = {"new_picks": [p], "overflow_picks": []}
    out, _ = _run(monkeypatch, [("intraday", copy.deepcopy(p))], allocs=_w_row(),
                  spec=_spec(grow, [], _bundles()))
    assert out["links_failed"].startswith("RuntimeError: all gone")
    assert _dollars(out, "P") == 0.0                                  # every pair linked: W counted
    assert out["budget"]["state"] == "ok"


def test_t11_the_helper_never_raises_and_the_last_resort_is_a_hand_built_all_linked_dict(monkeypatch):
    def _boom(*_a, **_k):
        raise RuntimeError("x")
    monkeypatch.setattr(L, "link_names", _boom)
    monkeypatch.setattr(L, "extend", _boom)
    monkeypatch.setattr(cap_room, "link_candidates", _boom)
    links, info = hae._room_links_for_run(
        _spec({"new_picks": [_p("P", 80, 20)]}, ["w"]), {"A": {"dollars": 1.0}}, FRAME,
        [_p("P", 80, 20)], MON)
    assert links["neighbours"] == {"A": ["P", "W"], "P": ["A", "W"], "W": ["A", "P"]}
    assert links["worst"] == ["A", "P", "W"] and info["failed"].startswith("RuntimeError")
    # junk everywhere still returns a pair, never raises
    for junk in (None, "x", 3, {}):
        out = hae._room_links_for_run(junk, junk, junk, junk, MON)
        assert isinstance(out, tuple) and len(out) == 2


def test_t11_the_cron_appends_the_failure_line_and_the_lane_goes_red(monkeypatch):
    def _boom(*_a, **_k):
        raise RuntimeError("measure exploded")
    monkeypatch.setattr(L, "measure", _boom)
    s = tcb.Scan(monkeypatch, [tcb._pick("AAA", 80)], [tcb._entry("WLB", 70)])
    assert s.rc == 1
    detail = " | ".join(str(d) for _lane, d in s.notified)
    assert "room_links: RuntimeError: measure exploded -- every pair read linked (group rooms read the worst case)" in detail


# ═════════════════ T12: the Watchlist run's bundles ═════════════════
def _wl_bundles(spy, names=("AAA", "BBB"), bundle=None):
    cards = {t: {**wlh._wl_card(t), "action": "ENTER_NOW"} for t in names}
    seen: list = []
    with ExitStack() as st:
        P = lambda target, *a, **k: st.enter_context(mock.patch(target, *a, **k))  # noqa: E731
        P("stock_analyzer.watchlist_card.build_card", side_effect=ph._fake_build_card(cards, seen))
        P("stock_analyzer.data.crosscheck_prices", spy)
        P("stock_analyzer.data.crosscheck_validator_degraded", return_value=None)
        return wlh._run_watchlist_entries(watchlist=names, cards=cards, bundle=bundle)


def test_t12_room_bundles_holds_only_the_final_enter_now_cards_frame_only():
    df = pd.DataFrame({"Close": [1.0, 2.0, 3.0]})
    bundle = {"sector": "Technology", "df": df, "news_raw": ["heavy"], "headlines": ["h"]}
    res = _wl_bundles(ph._Spy({"AAA": ph._BAD, "BBB": dict(ph._GOOD)}), bundle=bundle)
    assert ph._t(res["entries"]) == ["BBB"]
    assert list(res["room_bundles"]) == ["BBB"]                   # the price-held AAA is absent
    assert res["room_bundles"]["BBB"] == {"df": df} and res["room_bundles"]["BBB"]["df"] is df
    both = _wl_bundles(ph._Spy(ph._agree("AAA", "BBB")), bundle=bundle)
    assert sorted(both["room_bundles"]) == ["AAA", "BBB"]
    nodf = _wl_bundles(ph._Spy(ph._agree("AAA", "BBB")), bundle={"sector": "Technology"})
    assert nodf["room_bundles"] == {}                              # no frame, no bundle: it is fetched later


def test_t12_the_early_returns_carry_no_room_bundles():
    res = wlh._run_watchlist_entries(watchlist_side_effect=RuntimeError("db"))
    assert "room_bundles" not in res


def test_t12_the_morning_picks_return_the_bundles_grow_measured_with():
    out = ph._engine(ph._Spy(ph._agree(*ph._ALL)))
    rb = out["room_bundles"]
    assert isinstance(rb, dict) and rb
    assert all(k == k.strip().upper() and L.bundle_ok(v) for k, v in rb.items())
    assert "room_bundles" not in hae.compute_morning_picks(ph._GOLDEN_DAY, scanner_results=None)


# ═════════════════ T13: the time-context matrix ═════════════════
def test_t13_a_pair_is_decided_on_sessions_before_today_so_the_day_never_changes_it():
    bd = _bundles()
    names = {"base": ["P"], "extra": ["W"], "pairs": [("P", "W")]}
    ref = L.measure(names["pairs"], bd, MON)
    assert ref == {("P", "W"): "linked"}
    assert L.measure(names["pairs"], bd, SAT) == ref                       # a forced Saturday run
    assert L.measure(names["pairs"], bd, datetime.date(2026, 12, 22)) == ref   # a later weekday (same bars)
    # a today-dated bar that would flip the correlation changes nothing: the cut is strictly before today
    flip = {"P": copy.deepcopy(bd["P"]), "W": copy.deepcopy(bd["W"])}
    for k, sign in (("P", 1.0), ("W", -1.0)):
        flip[k]["df"].loc[pd.Timestamp(MON), "Close"] = float(flip[k]["df"]["Close"].iloc[-1]) * (1 + sign * 0.5)
    assert L.measure(names["pairs"], flip, MON) == ref
    # the half day Thursday 2026-12-24 (and the sessions before it) is an ordinary session end
    end = pd.Timestamp("2026-12-23")
    base = _rets(11, 200)
    xmas = {"P": _entry(_closes(base, end=end)), "W": _entry(_closes(base + 0.02 * _rets(12, 200), end=end))}
    assert L.measure(names["pairs"], xmas, datetime.date(2026, 12, 24)) == ref


def test_t13_a_forced_saturday_run_does_not_crash_and_reads_the_same_links(monkeypatch):
    p, w, grow = _chain_world()
    sat_now = datetime.datetime(2026, 12, 19, 14, 50, tzinfo=datetime.timezone.utc)
    out, _ = _run(monkeypatch, [("pick", copy.deepcopy(p)), ("entry", copy.deepcopy(w))],
                  spec=_spec(grow, ["W"], _bundles()), today=SAT, now=sat_now)
    assert out["links_failed"] is None and "1 linked" in out["links_line"] and "crashed" not in out


def test_t13_the_second_run_of_an_edt_day_links_its_new_pick_to_the_first_runs_watchlist_row(monkeypatch):
    store: dict = {}
    p, w, grow = _chain_world(4)
    bd = _bundles()
    out1, saved1 = _run(monkeypatch, [("pick", copy.deepcopy(p)), ("entry", copy.deepcopy(w))],
                        store=store, spec=_spec(grow, ["W"], bd))
    assert {"P", "W"} <= set(store) and out1["links_failed"] is None
    # 10:45: a new pick P2 (moves with P and W) is the only Grow name; both 09:45 rows are allocation names
    p2 = _p("P2", 75, 20, group=FREE, sector="Utilities")
    grow2 = {"new_picks": [p2], "overflow_picks": []}
    later = NOW_MON + datetime.timedelta(hours=1)
    out2, _ = _run(monkeypatch, [("pick", copy.deepcopy(p2))], store=copy.deepcopy(store),
                   spec=_spec(grow2, [], bd), now=later)
    assert "+2 name(s) (P, W) over 1 Grow" in out2["links_line"] and out2["links_failed"] is None
    ctl, _ = _run(monkeypatch, [("pick", copy.deepcopy(p2))], store=copy.deepcopy(store), now=later)
    assert _dollars(ctl, "P2") > 0.0                       # unlinked, P2 sees a free group
    assert _dollars(out2, "P2") == 0.0                     # linked to the 09:45 rows: X + P + W fill the room


# ═════════════════ T14: an unreadable allocations read ═════════════════
def test_t14_an_unreadable_allocations_read_adds_no_allocation_names_and_withholds_the_sizes(monkeypatch):
    _cron_world(monkeypatch)
    monkeypatch.setattr(hae.db, "load_budget_allocations_or_none", lambda d: None)
    p, w, grow = _chain_world()
    out = hae.run_daily_budget(MON, NOW_MON, INPUTS, [("pick", p), ("entry", w)], (), room_frame=FRAME,
                               link_spec=_spec(grow, ["W"], _bundles()))
    assert out["budget"]["state"] == "unknown" and "crashed" not in out
    assert all(e["status"] == dbud.BUDGET_UNKNOWN for e in out["per_ticker"].values())
    assert isinstance(out["links_line"], str) and out["links_failed"] is None


# ═════════════════ T15: link_spec None is the code that ran before ═════════════════
def test_t15_no_spec_is_identical_and_a_spec_with_nothing_to_add_changes_nothing(monkeypatch):
    p, w, grow = _chain_world()
    base, saved0 = _run(monkeypatch, [("pick", copy.deepcopy(p)), ("entry", copy.deepcopy(w))])
    assert "links_line" not in base and "links_failed" not in base
    same, saved1 = _run(monkeypatch, [("pick", copy.deepcopy(p)), ("entry", copy.deepcopy(w))], spec=None)
    assert same == base and saved1 == saved0
    # a spec with no also name, no allocation and one Grow name: nothing to add, passed links stand
    nothing, saved2 = _run(monkeypatch, [("pick", copy.deepcopy(p))], spec=_spec(grow, [], _bundles()))
    plain, saved3 = _run(monkeypatch, [("pick", copy.deepcopy(p))])
    assert nothing["links_line"] == "room links: nothing to add" and nothing["links_failed"] is None
    assert {k: v for k, v in nothing.items() if not k.startswith("links_")} == plain
    assert saved2 == saved3
    # an unwired room frame makes no pass either
    unwired = hae.run_daily_budget(MON, NOW_MON, INPUTS, [("pick", copy.deepcopy(p))], (),
                                   link_spec=_spec(grow, ["W"], _bundles()))
    assert unwired["links_line"] is None and unwired["links_failed"] is None


# ═════════════════ T16: the group room only shrinks ═════════════════
def test_t16_the_group_room_in_dollars_with_the_links_is_at_most_without(monkeypatch):
    p, w, grow = _chain_world()
    allocs = {"A1": _row("A1", 200.0, 4, sector="Utilities", group=())}
    items = [p, w]
    links, info = hae._room_links_for_run(_spec(grow, ["W"], _bundles()), allocs, FRAME, items, MON)
    assert info["failed"] is None and links["neighbours"]["P"] and "W" in links["neighbours"]["P"]
    plain = cap_room.build_rooms(FRAME, items, None)
    linked = cap_room.build_rooms(FRAME, items, links)
    led0 = cap_room.build_ledger(plain, {}, allocs)
    led1 = cap_room.build_ledger(linked, {}, allocs)
    for tk in ("P", "W"):
        r0 = led0.room_for(tk)["group"]
        r1 = led1.room_for(tk)["group"]
        d0 = r0["dollars"] if r0 else float("inf")
        d1 = r1["dollars"] if r1 else float("inf")
        assert d1 <= d0 + 1e-9, (tk, d0, d1)


# ═════════════════ T17: the written row ═════════════════
def test_t17_the_written_row_carries_the_link_and_version_14(monkeypatch):
    p, w, grow = _chain_world(4)
    out, saved = _run(monkeypatch, [("pick", copy.deepcopy(p)), ("entry", copy.deepcopy(w))],
                      spec=_spec(grow, ["W"], _bundles()))
    rows = {r["ticker"]: r for r in saved}
    assert rows["W"]["sizing_version"] == 14 == rows["P"]["sizing_version"]
    assert "P" in rows["W"]["group_set"]                       # W's stamp holds the pick it moves with
    assert "W" in rows["P"]["group_set"] and "X" in rows["P"]["group_set"]
    legacy, saved0 = _run(monkeypatch, [("pick", copy.deepcopy(p)), ("entry", copy.deepcopy(w))])
    assert all(r["group_set"] == [] or "P" not in r["group_set"] for r in saved0 if r["ticker"] == "W")


# ═════════════════ T18: Grow Today links a priceless pick (see also the flipped wiring tests) ═════════════════
def test_t18_attach_room_links_measures_a_priceless_pick():
    grow = {"tone": "bull", "new_picks": [{"ticker": "A", "price": 10.0}, {"ticker": "NOPX", "price": None}],
            "overflow_picks": []}
    out = group_cap_surfaces.attach_room_links(grow, {"held_weights": {}}, {}, MON)
    assert out is not grow and out["room_links"]["neighbours"] == {"A": ["NOPX"], "NOPX": ["A"]}
    assert out["room_links"]["worst"] == ["A", "NOPX"]          # no bundle at all: unmeasured = linked


# ═════════════════ T19: the cron wiring, pinned on the source ═════════════════
_CRON = ROOT / "cron_runner.py"
_TREE = shared_tree(_CRON)


def _calls_named(name):
    return [n for n in ast.walk(_TREE) if isinstance(n, ast.Call)
            and ((isinstance(n.func, ast.Name) and n.func.id == name)
                 or (isinstance(n.func, ast.Attribute) and n.func.attr == name))]


def _src(node):
    return ast.get_source_segment(_CRON.read_text(encoding="utf-8"), node)


def test_t19_both_run_daily_budget_calls_pass_link_spec_and_log_and_fail_on_it():
    calls = _calls_named("run_daily_budget")
    assert len(calls) == 2
    for c in calls:
        kws = {k.arg for k in c.keywords}
        assert {"room_frame", "known_items", "room_links", "link_spec"} <= kws
    text = _CRON.read_text(encoding="utf-8")
    # scan: `also` from the emailed entries, bundles from both payloads
    assign = next(n for n in ast.walk(_TREE) if isinstance(n, ast.Assign)
                  and any(isinstance(t, ast.Name) and t.id == "_link_spec_now" for t in n.targets))
    seg = _src(assign)
    assert "_emailed_items" in seg and '"entry"' in seg and '"also"' in seg
    assert '_wle_payload.get("room_bundles")' in text and 'payload.get("room_bundles")' in text
    assert "isinstance(_wl_rb, dict)" in seg and "isinstance(_gr_rb, dict)" in seg
    id_assign = next(n for n in ast.walk(_TREE) if isinstance(n, ast.Assign)
                     and any(isinstance(t, ast.Name) and t.id == "_link_spec_id" for t in n.targets))
    assert '"also": []' in _src(id_assign)
    # the log line (one per run, both lanes) and the failure line
    assert '_log(_bud["links_line"])' in text and '_log("intraday " + _id_bud["links_line"])' in text
    assert "failures.append(f\"room_links: " in text and "_id_failures.append(f\"room_links: " in text
    # no offline-sentinel collapse in either new block
    for node in (assign, id_assign):
        s = _src(node)
        assert " or {}" not in s and " or []" not in s


def test_t19_the_link_pass_sits_between_the_allocations_read_and_the_rooms():
    fn = next(n for n in ast.walk(shared_tree(ROOT / "stock_analyzer" / "headless_alert_engine.py"))
              if isinstance(n, ast.FunctionDef) and n.name == "_run_daily_budget")
    src = ast.get_source_segment((ROOT / "stock_analyzer" / "headless_alert_engine.py").read_text(
        encoding="utf-8"), fn)
    a = src.index("db.load_budget_allocations_or_none(today)")
    b = src.index("_room_links_for_run(")
    c = src.index("cap_room.build_rooms(")
    assert a < b < c
    assert "allocs," in src[b:b + 80]                       # the same `allocs` map the Ledger charges
    assert "if wired and link_spec is not None" in src
    helper = next(n for n in ast.walk(shared_tree(ROOT / "stock_analyzer" / "headless_alert_engine.py"))
                  if isinstance(n, ast.FunctionDef) and n.name == "_room_links_for_run")
    assert not [n for n in ast.walk(helper) if isinstance(n, ast.BoolOp) and isinstance(n.op, ast.Or)
                and isinstance(n.values[0], ast.Call) and isinstance(n.values[0].func, ast.Attribute)
                and n.values[0].func.attr == "get"]


def test_t19_the_email_text_is_unchanged_by_the_pass(monkeypatch):
    s = tcb.Scan(monkeypatch, [tcb._pick("AAA", 80)], [tcb._entry("WLB", 70)])
    assert s.rc == 0
    assert "room links" not in s.emails["morning-action"] and "links_line" not in s.emails["morning-action"]


# ═════════════════ T20: the versions ═════════════════
def test_t20_both_sizing_versions_are_14_equal_and_the_golden_carries_only_14():
    assert dbud.BUDGET_SIZING_VERSION == daily_briefing.SIZING_FORMULA_VERSION == 14
    text = (ROOT / "tests" / "fixtures" / "grow_today_golden.json").read_text(encoding="utf-8")
    assert set(re.findall(r'"sizing_version":\s*(\d+)', text)) == {"14"}
    assert json.loads(text)
    src = (ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")
    assert re.search(r"^#\s+14 = BuyWindowSplit Part 2 C3b-8b \(2026-12-26\)", src, re.M)
    bsrc = (ROOT / "stock_analyzer" / "daily_budget.py").read_text(encoding="utf-8")
    assert "# Version 14 (BuyWindowSplit Part 2 C3b-8b, 2026-12-26)" in bsrc


# ═════════════════ T21: the chain through the stamps (AllocOnlyChainUnmerged) ═════════════════
def _t21_world(monkeypatch, *, v13_stamps=False):
    """09:45: W1 (joins X's group) and W2 (moves with W1) are emailed and allocated; the stamps are
    stored. Then the intraday run sizes E, which moves only with W2."""
    r1, r2 = _rets(51, 200), _rets(52, 200)
    bd = {"W1": _entry(_closes(r1)), "W2": _entry(_closes(r1 + r2)), "E": _entry(_closes(r2))}
    w1 = _w("W1", 75, 2, group=GRP_X, sector="Financials")           # $100, joins held X's group
    w2 = _w("W2", 65, 2, group=FREE, sector="Utilities")             # $100, free by itself
    store: dict = {}
    # v13 stamps = the 09:45 run with no link pass: each row knows only its own group stamp
    out1, saved1 = _run(monkeypatch, [("entry", w1), ("entry", w2)], store=store,
                        spec=None if v13_stamps else _spec({}, ["W1", "W2"], bd))
    assert out1.get("links_failed") is None
    assert {"W1", "W2"} == {r["ticker"] for r in saved1}
    e = _p("E", 80, 20, group=FREE, sector="Health")
    grow = {"new_picks": [e], "overflow_picks": []}
    out2, _ = _run(monkeypatch, [("intraday", copy.deepcopy(e))], store=store,
                   spec=_spec(grow, [], bd), now=NOW_MON + datetime.timedelta(hours=2))
    return bd, store, out1, out2


def test_t21_the_intraday_run_merges_through_the_stored_stamps(monkeypatch):
    bd, store, out1, out2 = _t21_world(monkeypatch)
    # E is linked ONLY to W2 (E x W1 is independent); W2's v14 stamp holds W1; W1's holds held X
    assert L.measure([("E", "W1"), ("E", "W2"), ("W1", "W2")], bd, MON) == {
        ("E", "W1"): "clear", ("E", "W2"): "linked", ("W1", "W2"): "linked"}
    assert "W1" in store["W2"]["group_set"] and store["W2"]["sizing_version"] == 14
    assert "X" in store["W1"]["group_set"] and "W2" in store["W1"]["group_set"]
    d1, d2 = _dollars(out1, "W1"), _dollars(out1, "W2")
    assert d1 == pytest.approx(100.0) and d2 == pytest.approx(100.0)
    # E's group merges through W2's stamp to W1 and held X: X 3000 + 100 + 100 = 3200 of 3500
    assert _dollars(out2, "E") == pytest.approx(CAP - 3000.0 - d1 - d2)
    _bd, store13, _o1, ctl = _t21_world(monkeypatch, v13_stamps=True)
    assert store13["W2"]["group_set"] == [] and store13["W2"]["sizing_version"] == 14   # (stamped by this build)
    # with the v13 stamps (no link at 09:45) E links only W2, and W2's row does not reach W1 or X: the gap
    assert _dollars(ctl, "E") > _dollars(out2, "E") + 1.0

"""C4g PlanDownstreamNoLinks: app.py's wiring of the ask's room links (render only; no test imports app.py).

The engine side (`ask_room_links`, `budget_view.plan_downstream(link_states=)`, `page_sizing.plan(link_states=)`)
is tested in tests/test_ask_room_links.py. Here:

* AST pins (through `tests._ast_cache.shared_tree`): `_lane_room_links_brief` calls the extracted
  `_room_link_states`; `_budget_downstream_plan` passes a `link_states` lambda to `page_sizing.plan` that reads
  no clock and keeps the budget argument; 📈 Analysis and the relays seed the asked name's bundle, 📋 Watchlist
  seeds nothing.
* `_room_link_states` and `_budget_downstream_plan` are EXECUTED: their source is cut out of app.py and run
  against a stubbed session and spy loaders, so the memo-only-on-Home-or-6-month rule, the seed-fills-only-
  what-Home-lacks rule, the "load only the missing names" rule, the day memo, the 5-minute fail bucket, the
  never-raises rule and the callable's clock-free hand-over are exercised, not just grepped.
"""
import ast
import datetime
import pathlib
from functools import lru_cache
from types import SimpleNamespace

import pytest

from stock_analyzer import act_today_view, group_cap_surfaces
from stock_analyzer.util import get_or_offline
from tests._ast_cache import shared_tree, source_segment
from tests.test_lane_room_links import _bundles

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parents[1]
_APP = _ROOT / "app.py"
_TREE = shared_tree(_APP)


def _fn(name):
    hits = [n for n in ast.walk(_TREE) if isinstance(n, ast.FunctionDef) and n.name == name]
    assert len(hits) == 1, (name, len(hits))
    return hits[0]


def _name(call):
    f = call.func
    return f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else None)


def _calls(node, name):
    return [n for n in ast.walk(node) if isinstance(n, ast.Call) and _name(n) == name]


def _kw(call, key):
    for k in call.keywords:
        if k.arg == key:
            return k.value
    return None


@lru_cache(maxsize=None)
def _src_of(name):
    return source_segment(_APP.read_text(encoding="utf-8"), _fn(name))


# ═════════════════ (d) AST pins ═════════════════
def test_the_brief_calls_the_extracted_helper_and_measures_nothing_itself():
    fn = _fn("_lane_room_links_brief")
    assert len(_calls(fn, "_room_link_states")) == 1
    assert not _calls(fn, "measure") and not _calls(fn, "load_all")
    assert not _calls(fn, "_parallel_load_all") and not _calls(fn, "candidate_bundles")


def test_the_helper_signature_takes_the_callers_clock_and_reads_none():
    fn = _fn("_room_link_states")
    assert [a.arg for a in fn.args.args] == ["pairs", "today", "grow", "seed", "seed_trusted"]
    assert [a.arg for a in fn.args.kwonlyargs] == ["now"]
    assert fn.args.kw_defaults == [None]                      # `now` is required: no default clock
    assert not _calls(fn, "_now_et") and not _calls(fn, "_today_et")
    assert "date.today" not in ast.unparse(fn) and "utcnow" not in ast.unparse(fn)


def test_the_helper_never_raises_one_outer_try_returning_an_empty_dict():
    fn = _fn("_room_link_states")
    tries = [n for n in fn.body if isinstance(n, ast.Try)]
    assert len(tries) == 1 and len(tries[0].handlers) == 1
    (ret,) = [n for n in ast.walk(tries[0].handlers[0]) if isinstance(n, ast.Return)]
    assert ast.unparse(ret.value) == "{}"
    # the only statements outside the try are the lazy `logging` import and the docstring
    rest = [n for n in fn.body if n is not tries[0]
            and not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
    assert [ast.unparse(n) for n in rest] == ["import logging"]


def test_the_plan_wrapper_passes_a_clock_free_link_states_lambda_and_keeps_every_argument():
    fn = _fn("_budget_downstream_plan")
    (plan,) = [c for c in _calls(fn, "plan") if ast.unparse(c.func) == "page_sizing.plan"]
    lam = _kw(plan, "link_states")
    assert isinstance(lam, ast.Lambda)
    assert [a.arg for a in lam.args.args] == ["_ls_pairs", "_ls_day"]
    (call,) = [c for c in _calls(lam, "_room_link_states")]
    assert [ast.unparse(a) for a in call.args] == ["_ls_pairs", "_ls_day"]
    assert {k.arg: ast.unparse(k.value) for k in call.keywords} == {
        "grow": "_plan_day_grow_today(_ls_day)", "seed": "seed_bundles",
        "seed_trusted": "seed_trusted", "now": "_n"}
    # the callable reads no clock: today is the engine's, `_n` the run's one clock
    for bad in ("_now_et", "_today_et", "now", "today", "utcnow", "datetime", "date"):
        assert not _calls(lam, bad), bad
    # the existing arguments are exactly as they were (tests/test_report_popup_c2_3.py pins args[3])
    assert [ast.unparse(a) for a in plan.args] == [
        "ncap['budget_inputs']", "_budget_strict_trades()", "_budget_strict_allocations()",
        "_get_or_offline(st.session_state, '_new_position_budget_cache')",
        "_n.date()", "_n", "asks"]
    assert {k.arg for k in plan.keywords} == {
        "mode", "port_df", "memo", "epoch", "held", "wl_members", "wl_ready", "link_states"}
    assert [a.arg for a in fn.args.kwonlyargs][-2:] == ["seed_bundles", "seed_trusted"]
    assert [d.value if isinstance(d, ast.Constant) else d
            for d in fn.args.kw_defaults][-2:] == [None, None]


def _plan_calls():
    return _calls(_TREE, "_budget_downstream_plan")


def test_analysis_passes_the_page_bundle_choice_and_which_of_them_are_six_month_bundles():
    (an,) = [c for c in _plan_calls() if ast.unparse(_kw(c, "port_df")) == "_an_rooms_pdf"]
    assert ast.unparse(_kw(an, "seed_bundles")) == "_an_seed"
    assert ast.unparse(_kw(an, "seed_trusted")) == "_an_seed6"
    # the seed is the 6-month `group_bundle`, else the page bundle except on a 3-month page, bound in the
    # same loop as `buy_decision.decide`
    loop = [n for n in ast.walk(_TREE) if isinstance(n, ast.For) and _calls(n, "decide")
            and any(isinstance(t, ast.Subscript) and ast.unparse(t.value) == "_an_seed"
                    for a in ast.walk(n) if isinstance(a, ast.Assign) for t in a.targets)]
    assert len(loop) == 1
    text = ast.unparse(loop[0])
    assert "_an_gbk = _an_book.get('group_bundle')" in text
    # a 6-month group bundle seeds and is trusted; a 3-month page with no 6-month bundle seeds NOTHING
    # (~62 returns can read a pair "clear" that six months reads linked: the helper loads 6mo or reads
    # unmeasured); any other page seeds its bundle, trusted only on a 6-month page
    assert "if _an_gbk:\n        _an_seed[_t] = _an_gbk\n        _an_seed6.add(_t)" in text
    assert "elif period != '3mo':\n        _an_seed[_t] = _r\n        if period == '6mo':\n            _an_seed6.add(_t)" in text
    assert "_an_seed[_t] = _an_gbk if _an_gbk else _r" not in text


def test_the_research_box_relays_a_six_month_load_all_bundle():
    # `_relay_buy_view` seeds the plan's room links with `bundle` as TRUSTED (written to the day memo),
    # so the Research box's bundle must be `load_all`'s 6-month default: no period argument
    loads = [c for c in ast.walk(_TREE) if isinstance(c, ast.Assign)
             and any(isinstance(t, ast.Name) and t.id == "_qr_raw" for t in c.targets)
             and isinstance(c.value, ast.Call) and ast.unparse(c.value.func) == "load_all"]
    assert loads and all(len(a.value.args) == 1 and not a.value.keywords for a in loads)
    assert "MUST be a 6-month `load_all` bundle" in ast.get_docstring(_fn("_relay_buy_view"))


def test_the_relay_seeds_the_asked_names_own_six_month_bundle_and_fetches_nothing():
    (rb,) = [c for c in _plan_calls() if ast.unparse(_kw(c, "port_df")) == "_rb_rooms_pdf"]
    assert ast.unparse(_kw(rb, "seed_bundles")) == "{ticker: bundle}"
    assert ast.unparse(_kw(rb, "seed_trusted")) == "{ticker}"
    assert not _calls(_fn("_relay_buy_view"), "_parallel_load_all")


def test_the_watchlist_seeds_nothing_its_asks_are_only_mirrored_or_reserved():
    (wl,) = [c for c in _plan_calls() if ast.unparse(_kw(c, "port_df")) == "_wl_rooms_pdf"]
    assert _kw(wl, "seed_bundles") is None and _kw(wl, "seed_trusted") is None
    assert len(_plan_calls()) == 3


def test_no_offline_sentinel_collapse_in_the_new_helpers():
    for name in ("_room_link_states", "_plan_day_grow_today", "_budget_downstream_plan"):
        for node in ast.walk(_fn(name)):
            if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
                first = node.values[0]
                assert not (isinstance(first, ast.Call) and _name(first) == "get"), ast.unparse(node)


# ═════════════════ executed: _room_link_states ═════════════════
ET = datetime.timezone(datetime.timedelta(hours=-5))
TODAY = datetime.date(2026, 12, 21)
NOW = datetime.datetime(2026, 12, 21, 10, 3, tzinfo=ET)


def _run(session, pairs, *, seed=None, trusted=None, grow=None, loaded=None, etf_loaded=None,
         today=TODAY, now=NOW):
    """`_room_link_states` cut out of app.py, bound to a stubbed session and spy loaders. Returns
    (states, calls) with calls = {"parallel": [[tickers]], "single": [ticker]}."""
    calls = {"parallel": [], "single": []}

    def _parallel(tickers, period="6mo"):
        calls["parallel"].append(list(tickers))
        return {t: (loaded or {}).get(t) for t in tickers}

    def _single(t):
        calls["single"].append(t)
        return (etf_loaded or {}).get(t)

    ns = {"st": SimpleNamespace(session_state=session), "group_cap_surfaces": group_cap_surfaces,
          "load_all": _single, "_parallel_load_all": _parallel}
    exec(compile(_src_of("_room_link_states"), "<app.py>", "exec"), ns)
    out = ns["_room_link_states"](pairs, today, grow, seed, trusted, now=now)
    return out, calls


def test_a_home_bought_name_and_a_six_month_seed_measure_and_are_memoised():
    bd = _bundles()
    session = {"_grow_composites": {"P": bd["P"]}}
    out, calls = _run(session, [("P", "W")], seed={"W": bd["W"]}, trusted={"W"})
    assert out == {("P", "W"): "linked"}
    assert calls == {"parallel": [], "single": []}                          # the seed fetched nothing
    assert session["_lane_link_pairs_memo"] == {"day": TODAY.isoformat(), "pairs": {("P", "W"): "linked"}}


def test_a_seed_of_another_period_serves_this_run_but_never_the_memo():
    bd = _bundles()
    session = {"_grow_composites": {"P": bd["P"]}}
    out, calls = _run(session, [("P", "W")], seed={"W": bd["W"]}, trusted=None)      # a 1y page bundle
    assert out == {("P", "W"): "linked"} and calls == {"parallel": [], "single": []}
    assert "_lane_link_pairs_memo" not in session
    out2, _ = _run(session, [("P", "W")], seed={"W": bd["W"]}, trusted={"E"})        # not the seeded name
    assert out2 == {("P", "W"): "linked"} and "_lane_link_pairs_memo" not in session
    out3, _ = _run(session, [("P", "W")], seed={"w": bd["W"]}, trusted={"w "})       # normalised: trusted
    assert out3 == {("P", "W"): "linked"} and ("P", "W") in session["_lane_link_pairs_memo"]["pairs"]


def test_a_seed_that_fails_bundle_ok_is_ignored_and_the_name_loads_instead():
    bd = _bundles()
    session = {"_grow_composites": {"P": bd["P"]}}
    out, calls = _run(session, [("P", "W")], seed={"W": {"bad": True}}, trusted={"W"},
                      loaded={"W": bd["W"]})
    assert calls["parallel"] == [["W"]]                                   # the bad seed didn't stand in
    assert out == {("P", "W"): "linked"}
    assert ("P", "W") in session["_lane_link_pairs_memo"]["pairs"]        # the 6-month load is trusted


def test_a_one_year_page_seed_is_measured_but_never_memoised():
    bd = _bundles()
    session = {"_grow_composites": {"P": bd["P"]}}
    out, calls = _run(session, [("P", "W")], seed={"W": bd["W"]}, trusted=set())   # 1y: seeded, untrusted
    assert out == {("P", "W"): "linked"} and calls == {"parallel": [], "single": []}
    assert "_lane_link_pairs_memo" not in session


def test_only_the_trusted_pairs_of_a_mixed_run_reach_the_memo():
    bd = _bundles()
    session = {"_grow_composites": {"P": bd["P"], "W": bd["W"]}}
    out, _ = _run(session, [("P", "P2"), ("P", "W")], seed={"P2": bd["P2"]}, trusted=None)
    assert set(out) == {("P", "P2"), ("P", "W")}
    assert session["_lane_link_pairs_memo"]["pairs"] == {("P", "W"): out[("P", "W")]}


def test_a_seed_fills_only_a_name_home_has_no_bundle_for():
    bd = _bundles()
    session = {"_grow_composites": {"P": bd["P"], "W": bd["W"]}}
    home, _ = _run({"_grow_composites": {"P": bd["P"], "W": bd["W"]}}, [("P", "W")])
    seeded, calls = _run(session, [("P", "W")], seed={"W": bd["E"]}, trusted={"W"})
    assert seeded == home == {("P", "W"): "linked"}                          # E is independent: not used
    assert calls == {"parallel": [], "single": []}


def test_only_the_names_still_missing_load_and_a_loaded_name_counts_as_six_month():
    bd = _bundles()
    session = {"_grow_composites": {}}
    # the asked name is seeded (untrusted); the bought name P loads (a 6-month load): measured, not memoised
    out, calls = _run(session, [("P", "W")], seed={"W": bd["W"]}, trusted=None, loaded={"P": bd["P"]})
    assert calls == {"parallel": [["P"]], "single": []}
    assert out == {("P", "W"): "linked"} and "_lane_link_pairs_memo" not in session
    # the seed is a 6-month bundle too: the pair is memoised
    session2 = {"_grow_composites": {}}
    _run(session2, [("P", "W")], seed={"W": bd["W"]}, trusted={"W"}, loaded={"P": bd["P"]})
    assert session2["_lane_link_pairs_memo"]["pairs"] == {("P", "W"): "linked"}


def test_an_etf_pick_of_todays_grow_list_loads_the_etf_lanes_way():
    bd = _bundles()
    grow = {"new_picks": [{"ticker": "P", "asset_type": "etf"}], "overflow_picks": []}
    out, calls = _run({"_grow_composites": {}}, [("P", "W")], seed={"W": bd["W"]}, trusted={"W"},
                      grow=grow, etf_loaded={"P": bd["P"]})
    assert calls == {"parallel": [], "single": ["P"]}
    assert out == {("P", "W"): "linked"}


def test_a_failed_load_is_unmeasured_never_memoised_and_waits_for_the_next_bucket():
    bd = _bundles()
    session = {"_grow_composites": {}}
    out, c1 = _run(session, [("P", "W")], seed={"W": bd["W"]}, trusted={"W"}, loaded={})
    assert c1["parallel"] == [["P"]] and out == {("P", "W"): "unmeasured"}
    assert "_lane_link_pairs_memo" not in session
    assert session["_lane_link_load_fail"] == {"bucket": f"{TODAY.isoformat()}:{10 * 12 + 0}",
                                               "tickers": {"P"}}
    _o2, c2 = _run(session, [("P", "W")], seed={"W": bd["W"]}, trusted={"W"}, loaded={"P": bd["P"]},
                   now=NOW.replace(minute=4))
    assert c2["parallel"] == []                                              # the caller's `now`: same bucket
    out3, c3 = _run(session, [("P", "W")], seed={"W": bd["W"]}, trusted={"W"}, loaded={"P": bd["P"]},
                    now=NOW.replace(minute=8))
    assert c3["parallel"] == [["P"]] and out3 == {("P", "W"): "linked"}


def test_a_pair_memoised_today_is_reused_and_another_days_memo_is_ignored():
    bd = _bundles()
    session = {"_grow_composites": {},
               "_lane_link_pairs_memo": {"day": TODAY.isoformat(), "pairs": {("P", "W"): "clear"}}}
    out, calls = _run(session, [("P", "W")])
    assert out == {("P", "W"): "clear"} and calls == {"parallel": [], "single": []}
    stale = {"_grow_composites": {"P": bd["P"]},
             "_lane_link_pairs_memo": {"day": "2026-12-18", "pairs": {("P", "W"): "clear"}}}
    out2, _ = _run(stale, [("P", "W")], seed={"W": bd["W"]}, trusted={"W"})
    assert out2 == {("P", "W"): "linked"} and stale["_lane_link_pairs_memo"]["day"] == TODAY.isoformat()


def test_any_error_returns_an_empty_dict_meaning_all_linked():
    bd = _bundles()
    out, _ = _run({"_grow_composites": {"P": bd["P"]}}, [("P", "W")], seed={"W": bd["W"]},
                  trusted={"W"}, today=None)
    assert out == {}
    out2, _ = _run({"_grow_composites": {"P": bd["P"]}}, [("P", "W")], seed={"W": bd["W"]},
                   trusted={"W"}, now=None)
    assert out2 == {}
    out3, _ = _run({"_grow_composites": {"P": bd["P"]}}, None)
    assert out3 == {}


def test_no_pair_needing_measurement_touches_nothing():
    session = {"_grow_composites": {}}
    out, calls = _run(session, [])
    assert out == {} and calls == {"parallel": [], "single": []}
    assert "_lane_link_load_fail" not in session and "_lane_link_pairs_memo" not in session


# ═════════════════ executed: _budget_downstream_plan's callable ═════════════════
def _plan_ns(session, rec):
    """`_memo_grow_today` + `_plan_day_grow_today` + `_budget_downstream_plan` cut out of app.py; `page_sizing.plan` and
    `_room_link_states` are spies, and both clocks raise (the callable must not read either)."""
    def _boom():
        raise AssertionError("the callable read a clock")

    def _plan(*args, **kw):
        rec["args"], rec["kw"] = args, kw
        return {"state": "ok"}

    def _states(pairs, today, **kw):
        rec["states"] = (pairs, today, kw)
        return {tuple(pairs[0]): "linked"}

    ns = {"st": SimpleNamespace(session_state=session), "_get_or_offline": get_or_offline,
          "page_sizing": SimpleNamespace(plan=_plan, MODE_ANALYSIS="analysis",
                                         watchlist_members=lambda *_a: None),
          "_budget_strict_trades": lambda: "trades", "_budget_strict_allocations": lambda: "allocs",
          "is_offline_brief": act_today_view.is_offline_brief, "_coord_epoch": lambda: 7, "_now_et": _boom, "_today_et": _boom, "_room_link_states": _states}
    for n in ("_memo_grow_today", "_plan_day_grow_today", "_budget_downstream_plan"):
        exec(compile(_src_of(n), "<app.py>", "exec"), ns)
    return ns


def _grow_memo(day):
    return {"date": day, "bundle": {"_daily_brief": {"grow_today": {"new_picks": []}}}}


def test_the_callable_hands_the_engines_day_the_runs_clock_and_todays_memo_grow_to_the_helper():
    rec = {}
    session = {"_new_position_budget_cache": {"c": 1}, "_home_synth_cache": _grow_memo(TODAY.isoformat())}
    ns = _plan_ns(session, rec)
    seed = {"W": {"df": 1}}
    ns["_budget_downstream_plan"]({"budget_inputs": "bi"}, ["a"], port_df=None, mode="analysis",
                                  held=set(), now_et=NOW, seed_bundles=seed, seed_trusted={"W"})
    assert rec["args"][3] == {"c": 1} and rec["args"][4] == TODAY and rec["args"][5] is NOW
    assert rec["kw"]["epoch"] == 7 and rec["kw"]["memo"] is session["_home_synth_cache"]
    cb = rec["kw"]["link_states"]
    assert cb([("P", "W")], TODAY) == {("P", "W"): "linked"}              # no clock was read (both raise)
    pairs, day, kw = rec["states"]
    assert pairs == [("P", "W")] and day == TODAY
    assert kw == {"grow": {"new_picks": []}, "seed": seed, "seed_trusted": {"W"}, "now": NOW}


def test_the_memo_grow_is_read_only_from_a_memo_of_the_plans_own_day():
    for memo, want in ((_grow_memo("2026-12-18"), None), (None, None), ({"date": TODAY.isoformat()}, None),
                       ({"date": TODAY.isoformat(), "bundle": None}, None),
                       ({"date": TODAY.isoformat(), "bundle": {"_daily_brief": {"grow_today": "x"}}}, None)):
        rec = {}
        ns = _plan_ns({"_home_synth_cache": memo}, rec)
        ns["_budget_downstream_plan"]({"budget_inputs": "bi"}, [], port_df=None, mode="analysis",
                                      now_et=NOW)
        rec["kw"]["link_states"]([("P", "W")], TODAY)
        assert rec["states"][2]["grow"] is want, memo
        assert rec["states"][2]["seed"] is None and rec["states"][2]["seed_trusted"] is None


def test_a_helper_that_raises_inside_the_callable_is_the_engines_to_catch_not_swallowed_here():
    # `budget_view._ask_room_links` guards the call (a raise reads every pair as linked); the wrapper
    # adds no try of its own, so an error is never turned into a clear
    fn = _fn("_budget_downstream_plan")
    assert not [n for n in ast.walk(fn) if isinstance(n, ast.Try)]

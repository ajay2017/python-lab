"""BuyWindowSplit Part 2 C4c-0 (docs/plans/buy-window-part2-spec.md; design c:/tmp/c4_handoff/c4c_planner.md
Q1 "C4c-0", Q2, Q3 "Home publish", Q6): the app.py prep for the Watchlist sizing mirror.

No test imports app.py, so every end of the wiring is pinned from its parsed tree
(`tests._ast_cache.shared_tree`, read-only):

* the 📋 Watchlist page and 🏠 Home's lane build each card through ONE shared helper
  (`_watchlist_card_for` -> `watchlist_card.build_checked`); the page's input block lives in
  `_watchlist_card_inputs`, render-free;
* the soft sector-overlap caution and its banners / refresh / card line are deleted;
* 🏠 Home stamps `brief_built_at` and `lane` on `_new_position_budget_cache`, from the memo's own
  stamp (never a publish clock);
* `_reload_trades_after_write` carries a watchlist read failure forward;
* `coord_freshness.SURFACE_KEYS["wl"]` no longer lists `_grow_today_sectors_cache`.

No network, no DB.
"""
import ast
from pathlib import Path

import pytest

from stock_analyzer import coord_freshness
from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

_ROOT = Path(__file__).resolve().parent.parent
_APP_PATH = _ROOT / "app.py"
_TREE = shared_tree(_APP_PATH)

_INPUT_KEYS = {
    "held", "trades", "sold_today", "trades_read", "fit_source", "port_df", "port_risk", "group_read",
    "fit_built_at", "hold_rows", "portfolio_beta", "fit_state", "tone_state", "home_state",
    "trend_state", "run_ctx", "memo", "budget_raw", "lane_budget", "allocs", "paused", "today",
}


def _name(call):
    f = call.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        return f.attr
    return None


def _calls(node, name):
    return [n for n in ast.walk(node) if isinstance(n, ast.Call) and _name(n) == name]


def _top_def(name):
    hits = [n for n in _TREE.body if isinstance(n, ast.FunctionDef) and n.name == name]
    assert len(hits) == 1, f"{name} must be one module-level def"
    return hits[0]


def _kw(call, key):
    hits = [k.value for k in call.keywords if k.arg == key]
    return hits[0] if hits else None


def _page_if(label):
    hits = [n for n in ast.walk(_TREE)
            if isinstance(n, ast.If) and isinstance(n.test, ast.Compare)
            and ast.unparse(n.test) == f"page == '{label}'"]
    assert len(hits) == 1, label
    return hits[0]


def _page_nodes(label):
    return [n for stmt in _page_if(label).body for n in ast.walk(stmt)]


def _enclosing_top_def():
    """{id(node): name of the module-level def that holds it, or None} for every node."""
    out = {}
    for top in _TREE.body:
        owner = top.name if isinstance(top, ast.FunctionDef) else None
        for n in ast.walk(top):
            out[id(n)] = owner
    return out


# ── the 📋 Watchlist page ────────────────────────────────────────────────────
def _wl_loop():
    loops = [n for n in _page_nodes("📋 Watchlist") if isinstance(n, ast.For)
             and ast.unparse(n.iter) == "_wl_data.items()"]
    assert len(loops) == 1
    return loops[0]


def test_the_page_builds_each_card_through_one_helper_call_inside_the_loops_try():
    nodes = _page_nodes("📋 Watchlist")
    for name in ("build_watchlist_recommendation", "watchlist_ticker_ctx", "stamp_room",
                 "build_card", "build_checked"):
        assert _calls_in(nodes, name) == [], name
    loop = _wl_loop()
    tries = [n for n in loop.body if isinstance(n, ast.Try)]
    assert len(tries) == 1
    assert len(_calls(tries[0], "_watchlist_card_for")) == 1
    assert len(_calls_in(nodes, "_watchlist_card_for")) == 1
    call = _calls(tries[0], "_watchlist_card_for")[0]
    assert ast.unparse(_kw(call, "sector_ctx")) == "_wl_ctx"
    # the sector context is computed OUTSIDE the try (a failure there still propagates, as before)
    ctx = [c for stmt in loop.body if not isinstance(stmt, ast.Try)
           for c in _calls(stmt, "sector_gate_context")]
    assert len(ctx) == 1
    assert _calls(tries[0], "sector_gate_context") == []
    # the except still discloses the skipped name
    handler_src = ast.unparse(tries[0].handlers[0])
    assert "_wl_skipped.append(str(_wt))" in handler_src


def _calls_in(nodes, name):
    return [n for n in nodes if isinstance(n, ast.Call) and _name(n) == name]


def test_the_page_reads_every_input_through_the_helper_and_rebinds_what_it_still_renders():
    nodes = _page_nodes("📋 Watchlist")
    assert len(_calls_in(nodes, "_watchlist_card_inputs")) == 1
    bound = {t.id: ast.unparse(n.value) for n in nodes if isinstance(n, (ast.Assign, ast.AnnAssign))
             for t in ([n.target] if isinstance(n, ast.AnnAssign) else n.targets)
             if isinstance(t, ast.Name) and t.id.startswith("_wl_")}
    for local, key in (("_wl_held", "held"), ("_wl_trades_read", "trades_read"),
                       ("_wl_sold_today", "sold_today"), ("_wl_fit_source", "fit_source"),
                       ("_wl_port_df", "port_df"), ("_wl_home_state", "home_state"),
                       ("_wl_trend_state", "trend_state"), ("_wl_run_ctx", "run_ctx"),
                       ("_wl_fit_state", "fit_state"), ("_wl_port_beta", "portfolio_beta"),
                       ("_wl_hold_rows", "hold_rows"), ("_wl_fit_built_at", "fit_built_at")):
        assert bound[local] == f"_wl_in['{key}']", local
    # the data load stays on the page (a spinner), and the fit banner / beta note / stale banner too
    assert len(_calls_in(nodes, "_parallel_load_all")) == 1
    assert len(_calls_in(nodes, "banner")) >= 1
    assert _calls_in(nodes, "beta_note")
    assert any(ast.unparse(c).startswith("_render_portfolio_stale_banner(key_suffix='wl')")
               for c in _calls_in(nodes, "_render_portfolio_stale_banner"))


def test_the_page_banners_render_before_the_recommendations_are_built():
    nodes = _page_nodes("📋 Watchlist")
    loop = _wl_loop()
    for name in ("beta_note", "_render_portfolio_stale_banner"):
        assert all(c.lineno < loop.lineno for c in _calls_in(nodes, name)), name
    banner = [c for c in _calls_in(nodes, "banner") if ast.unparse(c.func) == "watchlist_fit_source.banner"]
    assert len(banner) == 1 and banner[0].lineno < loop.lineno


# ── app-wide deletions ───────────────────────────────────────────────────────
def test_app_has_no_direct_card_build_and_no_soft_surface():
    assert _calls(_TREE, "build_watchlist_recommendation") == []
    assert _calls(_TREE, "watchlist_ticker_ctx") == []
    assert _calls(_TREE, "stamp_room") == []
    assert not [n for n in ast.walk(_TREE) if isinstance(n, ast.keyword) and n.arg == "soft"]
    src = _APP_PATH.read_text(encoding="utf-8")
    for dead in ("watchlist_soft", "watchlist_soft_line", "grow_sector_tickers",
                 "watchlist_offline.decide"):
        assert dead not in src, dead
    imported = {a.name for n in _TREE.body if isinstance(n, ast.ImportFrom)
                and n.module == "stock_analyzer.watchlist_advisor" for a in n.names}
    assert imported == {"sort_key_for_action"}


# ── 🏠 Home's lane ───────────────────────────────────────────────────────────
def test_the_home_lane_calls_the_helper_with_no_lane_recheck_and_no_grow_list():
    fn = _top_def("_home_lane_inputs")
    for name in ("build_card", "build_checked", "in_lane", "curate_news_items"):
        assert _calls(fn, name) == [], name
    (call,) = _calls(fn, "_watchlist_card_for")
    assert ast.unparse(_kw(call, "recheck_lane")) == "False"
    assert [ast.unparse(a) for a in call.args] == ["_tk", "_b", "_home_inp"]
    inp = [n for n in ast.walk(fn) if isinstance(n, ast.Assign) and isinstance(n.value, ast.Dict)
           and any(isinstance(t, ast.Name) and t.id == "_home_inp" for t in n.targets)]
    assert len(inp) == 1
    pairs = {k.value: v for k, v in zip(inp[0].value.keys, inp[0].value.values)
             if isinstance(k, ast.Constant)}
    for key in ("lane_budget", "budget_raw"):
        assert isinstance(pairs[key], ast.Constant) and pairs[key].value is None, key
    # Home hands the helper its OWN run's values, never a page read
    assert ast.unparse(pairs["portfolio_beta"]) == "_bf['portfolio_beta']"
    assert ast.unparse(pairs["fit_state"]) == "_bf['fit_state']"
    assert ast.unparse(pairs["run_ctx"]) == "_rctx" and ast.unparse(pairs["held"]) == "_held"
    assert ast.unparse(pairs["allocs"]) == "_allocs" and ast.unparse(pairs["today"]) == "_today"
    assert ast.unparse(pairs["paused"]) == "_paused" and ast.unparse(pairs["group_read"]) == "group_read"
    # `_home_inp` carries only what `_watchlist_card_for` reads
    reads = {n.slice.value for n in ast.walk(_top_def("_watchlist_card_for"))
             if isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name) and n.value.id == "inp"
             and isinstance(n.slice, ast.Constant)}
    assert reads == set(pairs)
    # the try / continue around each card is kept
    assert any(isinstance(n, ast.Try) and _calls(n, "_watchlist_card_for") for n in ast.walk(fn))


def test_the_helper_hands_the_builder_the_inputs_and_the_reader():
    fn = _top_def("_watchlist_card_for")
    assert [a.arg for a in fn.args.args] == ["ticker", "bundle", "inp"]
    assert [a.arg for a in fn.args.kwonlyargs] == ["sector_ctx", "recheck_lane"]
    assert [ast.unparse(d) for d in fn.args.kw_defaults] == ["None", "True"]
    (checked,) = _calls(fn, "build_checked")
    assert ast.unparse(checked.func) == "watchlist_card.build_checked"
    kws = {k.arg: ast.unparse(k.value) for k in checked.keywords}
    assert kws["recheck_lane"] == "recheck_lane" and kws["sector_ctx"] == "sector_ctx"
    assert kws["held"] == "inp['held']" and kws["lane_budget"] == "inp['lane_budget']"
    assert kws["budget_raw"] == "inp['budget_raw']" and kws["allocs"] == "inp['allocs']"
    assert kws["today"] == "inp['today']" and kws["group_read"] == "inp['group_read']"
    assert kws["read_price_check"] == "_read"
    # the headlines are read once, a failure reads None ("couldn't be read")
    assert len(_calls(fn, "curate_news_items")) == 1
    assert any(isinstance(n, ast.Try) for n in ast.walk(fn))


# ── `_watchlist_card_inputs` ─────────────────────────────────────────────────
_RENDER = {"warning", "info", "spinner", "stop", "markdown", "caption", "error", "success", "write",
           "button", "rerun", "toast", "dataframe", "columns", "expander"}


def test_the_inputs_helper_renders_nothing_and_returns_exactly_the_agreed_keys():
    fn = _top_def("_watchlist_card_inputs")
    rendered = [ast.unparse(c) for c in ast.walk(fn) if isinstance(c, ast.Call)
                and isinstance(c.func, ast.Attribute) and isinstance(c.func.value, ast.Name)
                and c.func.value.id == "st" and c.func.attr in _RENDER]
    assert rendered == []
    rets = [n for n in ast.walk(fn) if isinstance(n, ast.Return)]
    assert len(rets) == 1 and isinstance(rets[0].value, ast.Dict)
    assert {k.value for k in rets[0].value.keys} == _INPUT_KEYS
    assert fn.args.args == [] and fn.args.kwonlyargs == []


def test_the_inputs_helper_reads_today_once_and_normalises_the_held_set():
    fn = _top_def("_watchlist_card_inputs")
    assert len(_calls(fn, "_today_et")) == 1
    held = [n for n in ast.walk(fn) if isinstance(n, ast.AnnAssign) and ast.unparse(n.target) == "_held"]
    assert len(held) == 1
    assert ast.unparse(held[0].value) == (
        "{str(_t).strip().upper() for _t in _held_tickers if str(_t).strip()}")
    ret = [n for n in ast.walk(fn) if isinstance(n, ast.Return)][0].value
    pairs = {k.value: ast.unparse(v) for k, v in zip(ret.keys, ret.values)}
    assert pairs["held"] == "_held" and pairs["today"] == "_today"


def test_the_inputs_helper_never_writes_the_self_built_frame_to_session_state():
    fn = _top_def("_watchlist_card_inputs")
    writes = []
    for n in ast.walk(fn):
        if isinstance(n, (ast.Assign, ast.AugAssign)):
            targets = n.targets if isinstance(n, ast.Assign) else [n.target]
            for t in targets:
                if (isinstance(t, ast.Subscript) and isinstance(t.value, ast.Attribute)
                        and t.value.attr == "session_state"):
                    writes.append(ast.unparse(t))
    # the ONLY session write is the shared per-day macro-calendar memo key
    assert writes == ["st.session_state[_mc_key]"]
    assert _calls(fn, "_stamp_coord") == []
    # the self path still loads the held bundles for the frame (period 6mo), never publishing them
    loads = [c for c in _calls(fn, "_parallel_load_all")]
    assert len(loads) == 1 and ast.unparse(_kw(loads[0], "period")) == "'6mo'"


# ── def order ────────────────────────────────────────────────────────────────
def test_the_helpers_are_defined_before_any_module_level_caller_runs():
    # app.py runs top to bottom: a call inside a def body is safe once the def has executed, so the
    # test is about the first caller that RUNS at module level, directly or through
    # `_home_lane_inputs` (its only in-def caller of the helper; it is invoked from the Home page)
    owner = _enclosing_top_def()
    defs = {n: _top_def(n).lineno for n in ("_watchlist_card_inputs", "_watchlist_card_for")}
    for helper, at in defs.items():
        module_level = [c.lineno for c in _calls(_TREE, helper) if owner[id(c)] is None]
        assert module_level, helper
        assert at < min(module_level), helper
        in_defs = {owner[id(c)] for c in _calls(_TREE, helper) if owner[id(c)] is not None}
        # in-def callers: Home's lane builder and (C4c) the lazy Watchlist ready source; nothing else
        assert in_defs <= {"_home_lane_inputs", "_watchlist_ready_source"}, (helper, in_defs)
    lane_calls = [c.lineno for c in _calls(_TREE, "_home_lane_inputs") if owner[id(c)] is None]
    assert lane_calls and min(lane_calls) > max(defs.values())
    # both helpers sit right after `_buy_check_run_ctx`
    assert _top_def("_buy_check_run_ctx").end_lineno < defs["_watchlist_card_inputs"] < defs["_watchlist_card_for"]


# ── Home publish stamps ──────────────────────────────────────────────────────
def _publish_calls():
    owner = _enclosing_top_def()
    return [(owner[id(c)], c) for c in _calls(_TREE, "_publish_new_position_budget")]


def test_publish_has_the_brief_built_at_param_and_stamps_it_and_the_lane_digest():
    fn = _top_def("_publish_new_position_budget")
    # GroupReReadAfterTrade C3 appended `restamp_read` (pinned in test_group_restamp_wiring.py)
    # WatchlistHeldSetIgnoresBroker A1 appended `held_now` (pinned in test_whsib_a1_wiring.py)
    assert [a.arg for a in fn.args.args][-3:] == ["brief_built_at", "restamp_read", "held_now"]
    assert ast.unparse(fn.args.defaults[-3]) == "None"
    stamps = {}
    for n in ast.walk(fn):
        if (isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Subscript)
                and ast.unparse(n.targets[0].value) == "_out['cache']"
                and isinstance(n.targets[0].slice, ast.Constant)):
            # the lane stamp has two writes (the digest, and None from the except); keep the digest
            if n.targets[0].slice.value != "lane" or "digest" in ast.unparse(n.value):
                stamps[n.targets[0].slice.value] = n
    assert {"alloc_tickers", "brief_built_at", "lane"} <= set(stamps)
    assert ast.unparse(stamps["brief_built_at"].value) == (
        "brief_built_at if isinstance(brief_built_at, str) else None")
    assert "watchlist_mirror.digest(" in ast.unparse(stamps["lane"].value)
    assert "grow_today" in ast.unparse(stamps["lane"].value)
    # all three sit inside the one `isinstance(_out.get('cache'), dict)` guard, beside alloc_tickers
    guards = [n for n in ast.walk(fn) if isinstance(n, ast.If)
              and ast.unparse(n.test) == "isinstance(_out.get('cache'), dict)"]
    assert len(guards) == 1
    inside = {id(x) for s in guards[0].body for x in ast.walk(s)}
    assert all(id(stamps[k]) in inside for k in ("alloc_tickers", "brief_built_at"))
    assert any(isinstance(n, ast.Try) and id(stamps["lane"]) in {id(x) for x in ast.walk(n)}
               for n in ast.walk(guards[0]))   # the digest call has its own try -> None


def test_every_publish_caller_passes_a_memo_stamp_never_a_clock():
    sites = _publish_calls()
    assert len(sites) == 4
    by_owner = {}
    for owner, c in sites:
        arg = _kw(c, "brief_built_at")
        assert arg is not None, owner
        by_owner.setdefault(owner, []).append((c, arg))
        # never a publish-time clock
        text = ast.unparse(arg)
        assert "_now_et(" not in text and "datetime.now(" not in text, text
    assert set(by_owner) == {None, "_refresh_portfolio_cache_after_trade", "_release_budget_allocation_ui"}
    home = by_owner[None]
    assert len(home) == 2
    texts = sorted(ast.unparse(arg) for _, arg in home)
    miss = [t for t in texts if t == "_sig_now.isoformat()"]
    hit = [t for t in texts if "built_at_iso" in t]
    assert len(miss) == 1 and len(hit) == 1
    assert "_get_or_offline(_synth_cache, 'built_at_iso')" in hit[0]
    for owner_name, memo, today_flag in (("_refresh_portfolio_cache_after_trade", "_rb_memo", "_rb_today_memo"),
                                         ("_release_budget_allocation_ui", "_rl_memo", "_rl_today_memo")):
        (c, arg), = by_owner[owner_name]
        fn = _top_def(owner_name)
        stamp_var = ast.unparse(arg).split(" if ")[0]
        assert stamp_var in ("_rb_at", "_rl_at") or "built_at_iso" in ast.unparse(arg)
        # the stamp is read from the memo only under the SAME date == today check as the brief
        assigns = {t.id: n for n in ast.walk(fn) if isinstance(n, ast.Assign)
                   for t in n.targets if isinstance(t, ast.Name)}
        at_name = "_rb_at" if owner_name.startswith("_refresh") else "_rl_at"
        at_src = ast.unparse(assigns[at_name].value)
        assert f"_get_or_offline({memo}, 'built_at_iso')" in at_src and f"if {today_flag} else None" in at_src
        brief_name = "_rb_brief" if owner_name.startswith("_refresh") else "_rl_brief"
        assert f"if {today_flag} else None" in ast.unparse(assigns[brief_name].value)
        assert "== _today_et().isoformat()" in ast.unparse(assigns[today_flag].value)


def test_the_memo_dict_carries_the_full_stamp_of_the_clock_the_build_was_keyed_on():
    hits = []
    for n in ast.walk(_TREE):
        if isinstance(n, ast.Dict):
            for k, v in zip(n.keys, n.values):
                if isinstance(k, ast.Constant) and k.value == "built_at_iso":
                    hits.append((n, ast.unparse(v)))
    assert len(hits) == 1 and hits[0][1] == "_sig_now.isoformat()"
    keys = [k.value for k in hits[0][0].keys if isinstance(k, ast.Constant)]
    assert "built_at" in keys and "date" in keys and "epoch" in keys   # beside the existing stamps


# ── `_reload_trades_after_write` ─────────────────────────────────────────────
def test_the_trades_reload_reads_the_watchlist_members_before_classifying_and_passes_none():
    fn = _top_def("_reload_trades_after_write")
    wm = _calls(fn, "watchlist_members")
    cl = _calls(fn, "classify_load_result")
    assert len(wm) == 1 and len(cl) == 1
    assert wm[0].lineno < cl[0].lineno
    assert [ast.unparse(a) for a in wm[0].args] == [
        "st.session_state.get('watchlist')", "st.session_state.get('_db_load_failure')"]
    guard = [n for n in ast.walk(fn) if isinstance(n, ast.If) and wm[0] in list(ast.walk(n.test))]
    assert len(guard) == 1 and ast.unparse(guard[0].test).endswith("is None")
    assert [ast.unparse(s) for s in guard[0].body] == ["_w = None"]       # None, never []
    assert ast.unparse(cl[0].args[1]) == "_w"


# ── coord_freshness ──────────────────────────────────────────────────────────
def test_the_watchlist_surface_no_longer_lists_the_grow_sectors_cache():
    keys = coord_freshness.SURFACE_KEYS["wl"]
    assert "_grow_today_sectors_cache" not in keys
    assert set(keys) == {"_port_risk_cache", "_new_position_budget_cache", "_home_synth_cache",
                         "_group_cap_cache"}
    # its producer and registry entry stay until C4f
    assert "_grow_today_sectors_cache" in coord_freshness.PORTFOLIO_DEPENDENT_KEYS

"""AST pins on app.py for XcheckBuyHold C2 (docs/plans/xcheck-buy-hold.md): the per-ticker price
cross-check read feeds each new-entry decision on 📈 Analysis, 🏠 Research and 📋 Watchlist.

No test imports app.py, so every end of the wiring is pinned from the parsed tree
(`tests._ast_cache.shared_tree`, read-only):

* the per-ticker wrapper (`_price_xcheck_one` / `_price_xcheck_one_ok`) takes ONE ticker, stamps
  `measured_at` with `_now_et()`, and is the only new reader: `save_price_xcheck_history_batch`
  stays at its one call site (Home's batch block);
* 📈 Analysis builds `_an_pc` BEFORE its decide loop, passes `price_check=` into `decide`, and its
  banner reads `price_dispute_hold.split` (the old render-time alarm-worthiness split is gone);
* 🏠 Research passes `price_check=` into `decide`;
* 📋 Watchlist keeps ONE build site (one ctx call, one build, one stamp) run at most twice: pass 0
  has `price_check=_wl_pc` None (not wired), and `_wl_pc` is assigned from `ticker_input` only
  under the guard (ENTER_NOW / ENTRY_HELD, not held; a Grow Today lane name too since
  XcheckGrowTodaySize C3b);
* Home publishes `_xc_bad_prev_tickers` as None (not "checked, none bad") when names are held and
  the cross-check came back with no row at all.

Time-context legs (weekend, DST, early close, straddle) live in `tests/test_price_dispute_hold.py`:
the phase is judged at the measure time inside the pure `ticker_input`, not in this wiring.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest
from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

APP_PY = Path(__file__).resolve().parent.parent / "app.py"


def _tree():
    return shared_tree(APP_PY)


def _page_block(page_label: str, must_contain: str) -> ast.Module:
    """The BODY of the `page == <label>` branch that contains a call to `must_contain`, as a
    throwaway Module (the `orelse` of that If holds every later page)."""
    hits = []
    for n in ast.walk(_tree()):
        if not (isinstance(n, ast.If) and isinstance(n.test, ast.Compare)
                and isinstance(n.test.left, ast.Name) and n.test.left.id == "page"
                and len(n.test.ops) == 1 and isinstance(n.test.ops[0], ast.Eq)
                and isinstance(n.test.comparators[0], ast.Constant)
                and n.test.comparators[0].value == page_label):
            continue
        if any(isinstance(c, ast.Call) and _call_name(c) == must_contain
               for s in n.body for c in ast.walk(s)):
            hits.append(n)
    assert len(hits) == 1, f"expected exactly one `page == {page_label!r}` block with {must_contain}"
    mod = ast.Module(body=hits[0].body, type_ignores=[])
    mod.lineno = hits[0].lineno
    return mod


def _call_name(call: ast.Call) -> str:
    f = call.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        return f.attr
    return ""


def _calls(root, name: str, owner: str | None = None):
    out = []
    for n in ast.walk(root):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        if isinstance(f, ast.Name) and f.id == name and owner is None:
            out.append(n)
        elif (isinstance(f, ast.Attribute) and f.attr == name
              and (owner is None or (isinstance(f.value, ast.Name) and f.value.id == owner))):
            out.append(n)
    return out


def _kw(call: ast.Call, key: str):
    return [k for k in call.keywords if k.arg == key]


def _module_func(name: str) -> ast.FunctionDef:
    hits = [n for n in _tree().body if isinstance(n, ast.FunctionDef) and n.name == name]
    assert len(hits) == 1, f"expected one module-level def {name}"
    return hits[0]


# ── the wrapper ────────────────────────────────────────────────────────────

def test_wrapper_takes_one_ticker_and_stamps_measured_at():
    ok = _module_func("_price_xcheck_one_ok")
    assert [a.arg for a in ok.args.args] == ["ticker"]
    assert [a.arg for a in _module_func("_price_xcheck_one").args.args] == ["ticker"]
    # measured_at is stamped by the app's ET clock, under the "measured_at" key
    stamped = [
        (k, v) for d in ast.walk(ok) if isinstance(d, ast.Dict)
        for k, v in zip(d.keys, d.values)
        if isinstance(k, ast.Constant) and k.value == "measured_at"
    ]
    assert len(stamped) == 1
    assert isinstance(stamped[0][1], ast.Call) and _call_name(stamped[0][1]) == "_now_et"
    # the log line prints once per DISPUTED measurement
    assert _calls(ok, "log_line", owner="price_dispute_hold")


def test_wrapper_failure_wrapper_returns_only_none_and_the_inner_one_never_swallows():
    ok = _module_func("_price_xcheck_one_ok")
    assert not [t for t in ast.walk(ok) if isinstance(t, ast.Try)], \
        "the inner reader must raise, not swallow (a failure is never cached as a result)"
    w = _module_func("_price_xcheck_one")
    handler_returns = [r.value for t in ast.walk(w) if isinstance(t, ast.Try)
                       for h in t.handlers for r in ast.walk(h) if isinstance(r, ast.Return)]
    assert handler_returns and all(
        isinstance(v, ast.Constant) and v.value is None for v in handler_returns)


def test_wrapper_both_levels_are_cached_five_minutes():
    for name in ("_price_xcheck_one_ok", "_price_xcheck_one"):
        fn = _module_func(name)
        deco = [d for d in fn.decorator_list if isinstance(d, ast.Call)
                and isinstance(d.func, ast.Attribute) and d.func.attr == "cache_data"]
        assert len(deco) == 1, name
        ttl = [k for k in deco[0].keywords if k.arg == "ttl"]
        assert ttl and isinstance(ttl[0].value, ast.Constant) and ttl[0].value.value == 300


def test_every_wrapper_call_passes_one_non_tuple_argument():
    calls = _calls(_tree(), "_price_xcheck_one")
    assert len(calls) >= 3, "Analysis, Research and Watchlist each read the wrapper"
    for c in calls:
        assert len(c.args) == 1 and not c.keywords
        assert not isinstance(c.args[0], (ast.Tuple, ast.List, ast.Set))


def test_history_writer_stays_at_its_one_call_site():
    assert len(_calls(_tree(), "save_price_xcheck_history_batch")) == 1


# ── 📈 Analysis ────────────────────────────────────────────────────────────

def _analysis():
    return _page_block("📈 Analysis", "ticker_inputs")


def _an_decide(block):
    hits = [
        n for n in ast.walk(block)
        if isinstance(n, ast.Assign) and len(n.targets) == 1
        and isinstance(n.targets[0], ast.Subscript)
        and isinstance(n.targets[0].value, ast.Name) and n.targets[0].value.id == "_an_entry"
        and isinstance(n.value, ast.Call) and _call_name(n.value) == "decide"
    ]
    assert len(hits) == 1
    return hits[0]


def test_analysis_reads_the_cross_check_before_the_decide_loop():
    block = _analysis()
    decide = _an_decide(block)
    kw = _kw(decide.value, "price_check")
    assert kw and ast.unparse(kw[0].value) == "_an_pc.get(_t)"
    reads = [c for c in _calls(block, "_price_xcheck_one")]
    assert reads, "Analysis must read the per-ticker cross-check"
    assert all(c.lineno < decide.lineno for c in reads)
    # the dict is built once, bound to _an_pc, before the loop
    binds = [n for n in ast.walk(block) if isinstance(n, ast.Assign)
             and any(isinstance(t, ast.Name) and t.id == "_an_pc" for t in n.targets)]
    assert len(binds) == 1 and binds[0].lineno < decide.lineno


def test_analysis_banner_reads_split_and_not_the_render_time_split():
    block = _analysis()
    splits = _calls(block, "split", owner="price_dispute_hold")
    assert len(splits) == 1 and [ast.unparse(a) for a in splits[0].args] == ["_an_pc"]
    names = {n.id for n in ast.walk(block) if isinstance(n, ast.Name)}
    assert "_xcheck_is_alarm_worthy" not in names
    assert "_cached_price_xcheck" not in names
    # the pause flag is read once for the page (the loop and the banner share it)
    assert len(_calls(block, "crosscheck_validator_degraded")) == 1


# ── 🏠 Research ────────────────────────────────────────────────────────────

def test_research_decide_passes_price_check():
    # Batch 1b C3b: Research reaches `decide` through `_relay_buy_view` ->
    # `buy_call_relay.compose` (which hands `price_check` to decide: its unit test). Pin the
    # relay: `compose(` gets `price_check=_rb_pc`, bound before it from the per-ticker wrapper.
    fn = next(n for n in ast.walk(_tree())
              if isinstance(n, ast.FunctionDef) and n.name == "_relay_buy_view")
    hits = [n for n in ast.walk(fn) if isinstance(n, ast.Call) and _call_name(n) == "compose"]
    assert len(hits) == 1
    kw = _kw(hits[0], "price_check")
    assert kw and ast.unparse(kw[0].value) == "_rb_pc"
    # `_rb_pc` is built from the per-ticker wrapper, bound before the compose call
    binds = [n for n in ast.walk(fn) if isinstance(n, ast.Assign)
             and any(isinstance(t, ast.Name) and t.id == "_rb_pc" for t in n.targets)]
    assert len(binds) == 1 and binds[0].lineno < hits[0].lineno
    assert [c for c in _calls(binds[0], "_price_xcheck_one")]
    assert [c for c in _calls(binds[0], "ticker_input", owner="price_dispute_hold")]


# ── 📋 Watchlist ───────────────────────────────────────────────────────────

def _wl_block():
    return _page_block("📋 Watchlist", "watchlist_ticker_ctx")


def test_watchlist_has_one_build_site_and_assigns_the_read_only_under_the_guard():
    block = _wl_block()
    # one build site (the pins on the card build rely on it): ctx, build, stamp each once
    ctx_calls = _calls(block, "watchlist_ticker_ctx")
    assert len(ctx_calls) == 1
    assert len(_calls(block, "build_watchlist_recommendation")) == 1
    assert len(_calls(block, "stamp_room")) == 1
    kw = _kw(ctx_calls[0], "price_check")
    assert kw and ast.unparse(kw[0].value) == "_wl_pc"
    # `_wl_pc` starts None (pass 0 = not wired) and is assigned from ticker_input exactly once,
    # inside an `if` whose test names ENTER_NOW and _wl_held
    assigns = [n for n in ast.walk(block) if isinstance(n, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == "_wl_pc" for t in n.targets)]
    assert len(assigns) == 2
    assert isinstance(assigns[0].value, ast.Constant) and assigns[0].value.value is None
    read = [a for a in assigns if isinstance(a.value, ast.Call)]
    assert len(read) == 1 and _call_name(read[0].value) == "ticker_input"
    guarded = []
    for n in ast.walk(block):
        if isinstance(n, ast.If) and any(x is read[0] for s in n.body for x in ast.walk(s)):
            src = ast.unparse(n.test)
            if "ENTER_NOW" in src and "_wl_held" in src:
                guarded.append(src)
    assert len(guarded) == 1
    # XcheckGrowTodaySize C3b: the read no longer skips a Grow Today lane name (its own DISPUTED read
    # takes it out of the lane), so the guard names ENTER_NOW / ENTRY_HELD, held and the pass only
    assert "ENTRY_HELD" in guarded[0] and "_wl_pass == 0" in guarded[0]
    assert "_wl_lane" not in guarded[0]
    # the wrapper is read only there, never for every ticker; the pause flag once, before the loop
    wrapper_calls = _calls(block, "_price_xcheck_one")
    assert len(wrapper_calls) == 1
    assert any(x is wrapper_calls[0] for x in ast.walk(read[0]))
    assert len(_calls(block, "crosscheck_validator_degraded")) == 1


def test_watchlist_rec_is_appended_after_the_pass_loop_and_before_downstream_reads():
    block = _wl_block()
    appends = [c for c in _calls(block, "append")
               if ast.unparse(c) == "_wl_recs.append(_wl_rec)"]
    assert len(appends) == 1
    loops = [n for n in ast.walk(block) if isinstance(n, ast.For)
             and isinstance(n.target, ast.Name) and n.target.id == "_wl_pass"]
    assert len(loops) == 1 and ast.unparse(loops[0].iter) == "(0, 1)"
    assert appends[0].lineno > loops[0].end_lineno
    downstream = {
        "watchlist_held_cache": _calls(block, "watchlist_held_cache"),
        "build_enter_now_rows": _calls(block, "build_enter_now_rows"),
        "build_watchlist_suppression_rows": _calls(block, "build_watchlist_suppression_rows"),
    }
    for name, calls in downstream.items():
        assert calls, name
        assert all(c.lineno > appends[0].lineno for c in calls), name


# ── 🏠 Home published set ───────────────────────────────────────────────────

def test_home_publishes_none_for_a_no_row_result_with_names_held():
    pubs = [
        n for n in ast.walk(_tree())
        if isinstance(n, ast.Assign) and len(n.targets) == 1
        and isinstance(n.targets[0], ast.Subscript)
        and isinstance(n.targets[0].slice, ast.Constant)
        and n.targets[0].slice.value == "_xc_bad_prev_tickers"
    ]
    assert len(pubs) == 1 and isinstance(pubs[0].value, ast.IfExp)
    test_src = ast.unparse(pubs[0].value.test)
    assert "_xc == {}" in test_src and "held_tickers" in test_src
    assert isinstance(pubs[0].value.body, ast.Constant) and pubs[0].value.body.value is None

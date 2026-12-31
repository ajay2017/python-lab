"""XcheckGrowTodaySize C3b (docs/plans/xcheck-grow-today.md): the app.py wiring of the C3a pieces.

No test imports app.py, so each end of the wiring is pinned from the parsed tree
(`tests._ast_cache.shared_tree`, read-only), and the one piece of logic C3b adds to app.py that can
run alone, Home's `_grow_pc_measure` (the stamped read), is compiled out of the tree and driven
against stubs.

* Home reads Grow Today's prices STAMPED: a held name from the held batch's stamp, any other name
  from the shared per-ticker read; a 09:28 live gap read at 09:31 stays UNCHECKED and a 15:58 gap read
  at 16:02 stays DISPUTED (the reader never uses its own clock);
* the memo: `_synth_hit` calls `price_check_run.memo_stale` OUTSIDE `_synth_sig`; BOTH stores of the
  memoised Brief (the MISS store and the composite-refresh rebuild) write `price_checked` AND
  `price_disputed_at_build` (a missing key reads stale on every rerun: a rebuild loop);
* both Brief builds pass a stamped reader; `_SYNTH_SCHEMA_VER` is 88;
* `_redeploy_buy_check` passes `price_check=` to `decide` and `price_held=` (from `price_held_for`)
  to `in_lane`; the 📋 Watchlist page reads its own price check for Grow Today lane names too and
  re-derives the lane from it;
* the held-lists renderer reads `price_held_picks`, takes `releasable` and draws the amber box after
  the beta / earnings blocks; the release popover is drawn ABOVE the held lists on every path.
"""
from __future__ import annotations

import ast
import pathlib
import re
from datetime import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from stock_analyzer import price_check_run as pcr
from stock_analyzer import price_dispute_hold as pdh
from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
APP_PY = ROOT / "app.py"
ET = ZoneInfo("America/New_York")
MON = (2026, 12, 28)


def _tree():
    return shared_tree(APP_PY)


def _src() -> str:
    return APP_PY.read_text(encoding="utf-8")


def _fn(name: str, *, nested: bool = True) -> ast.FunctionDef:
    hits = [n for n in ast.walk(_tree()) if isinstance(n, ast.FunctionDef) and n.name == name]
    assert len(hits) == 1, f"{name}: {len(hits)} definitions"
    return hits[0]


def _calls(node, name: str, owner: str | None = None) -> list:
    out = []
    for c in ast.walk(node):
        if not isinstance(c, ast.Call):
            continue
        f = c.func
        if isinstance(f, ast.Name) and f.id == name and owner is None:
            out.append(c)
        elif isinstance(f, ast.Attribute) and f.attr == name:
            if owner is None or (isinstance(f.value, ast.Name) and f.value.id == owner):
                out.append(c)
    return out


def _kw(call: ast.Call, name: str):
    return next((k.value for k in call.keywords if k.arg == name), None)


def _at(h, mi, ymd=MON):
    return dt(*ymd, h, mi, tzinfo=ET)


# ── Home's stamped measure: compiled out of app.py and driven against stubs ─────────────────────

def _measure_fn(held_names, batch, one):
    """`_grow_pc_measure` as written in app.py, bound to stubs for the held-name set, the held
    batch's stamped read and the per-ticker read. Returns (fn, call log)."""
    node = next(n for n in ast.walk(_tree())
                if isinstance(n, ast.FunctionDef) and n.name == "_grow_pc_measure")
    log = {"batch": [], "one": []}

    def _batch(key):
        log["batch"].append(key)
        return batch

    def _one(name):
        log["one"].append(name)
        return one.get(name)

    # XcheckRateLimitCachedClean (2026-12-30): a held name reads Home's one held read
    # (`_xc_stamped`); the outer stamped read is stubbed only to prove it is never re-called.
    ns = {"_xc_held_names": set(held_names), "_xc_key": tuple(sorted(held_names)),
          "_xc_stamped": batch,
          "_cached_price_xcheck_stamped": _batch, "_price_xcheck_one": _one}
    mod = ast.Module(body=[node], type_ignores=[])
    ast.fix_missing_locations(mod)
    exec(compile(mod, "app.py", "exec"), ns)
    return ns["_grow_pc_measure"], log


def _entry(name, row, when):
    return {"rows": {name: row}, "measured_at": when}


def test_measure_reads_the_held_batch_once_and_other_names_one_by_one():
    batch = {"rows": {"HELD1": {"prev_ok": True}, "HELD2": {"prev_ok": True}},
             "measured_at": _at(10, 0)}
    fn, log = _measure_fn(
        {"HELD1", "HELD2"}, batch, {"NEW1": {"rows": {}, "measured_at": _at(10, 1)}})
    out = fn(["HELD1", "NEW1", "HELD2"])
    assert out["HELD1"] is batch and out["HELD2"] is batch
    assert out["NEW1"] == {"rows": {}, "measured_at": _at(10, 1)}
    assert log["batch"] == [] and log["one"] == ["NEW1"]   # no second held batch


def test_measure_passes_a_failed_read_through_as_none_not_a_pass():
    fn, _log = _measure_fn({"H"}, None, {})
    out = fn(["H", "N"])
    assert out == {"H": None, "N": None}
    r = pcr.make_reader(None, None, False, measure=fn)
    r.prefetch(["H", "N"])
    assert r.state("H")["state"] == pdh.UNCHECKED and r.state("N")["state"] == pdh.UNCHECKED
    assert r.disputed() == []


def test_a_0928_live_gap_read_at_0931_is_unchecked_and_a_1558_gap_read_at_1602_is_disputed():
    live_bad = {"prev_ok": None, "live_ok": False, "live_gap_pct": 4.2}
    # 09:28 pre-open: the live leg doesn't bind at the stamp, even though "now" is 09:31
    fn, _ = _measure_fn(set(), None, {"AAA": _entry("AAA", live_bad, _at(9, 28))})
    r = pcr.make_reader(None, lambda: _at(9, 31), False, measure=fn)
    r.prefetch(["AAA"])
    assert r.state("AAA")["state"] == pdh.UNCHECKED
    # 15:58 in session: the live leg binds at the stamp, though the clock now reads 16:02
    fn, _ = _measure_fn(set(), None, {"BBB": _entry("BBB", live_bad, _at(15, 58))})
    r = pcr.make_reader(None, lambda: _at(16, 2), False, measure=fn)
    r.prefetch(["BBB"])
    assert r.state("BBB")["state"] == pdh.DISPUTED


def test_measure_feeds_memo_stale_a_changed_dispute_is_stale_and_an_unchanged_one_is_not():
    bad = {"prev_ok": False, "prev_gap_pct": 0.82}
    good = {"prev_ok": True, "prev_gap_pct": 0.01}
    fn, _ = _measure_fn(set(), None, {"AAA": _entry("AAA", bad, _at(10, 0))})
    r = pcr.make_reader(None, None, False, measure=fn)
    r.prefetch(["AAA"])
    assert r.checked() == ["AAA"] and r.disputed() == ["AAA"]
    assert pcr.memo_stale(r.checked(), r.disputed(), fn, False) is False
    cleared, _ = _measure_fn(set(), None, {"AAA": _entry("AAA", good, _at(10, 5))})
    assert pcr.memo_stale(r.checked(), r.disputed(), cleared, False) is True
    # paused: the dispute can no longer be shown -> stale; zero measure calls
    never, nlog = _measure_fn(set(), None, {})
    assert pcr.memo_stale(r.checked(), r.disputed(), never, True) is True
    assert nlog["one"] == [] and nlog["batch"] == []


# ── the memo: memo_stale outside _synth_sig; both stores write both keys ────────────────────────

def _assign_value(name: str) -> ast.AST:
    hits = [n for n in ast.walk(_tree()) if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == name for t in n.targets)]
    assert len(hits) == 1, f"{name}: {len(hits)} assignments"
    return hits[0].value


def test_synth_hit_calls_memo_stale_outside_the_signature():
    hit = ast.unparse(_assign_value("_synth_hit"))
    assert "price_check_run.memo_stale(" in hit
    assert "_synth_cache.get('price_checked')" in hit
    assert "_synth_cache.get('price_disputed_at_build')" in hit
    assert "_grow_pc_measure" in hit and "bool(_xc_validator_down)" in hit
    # outside the signature tuple (the `_new_breach` precedent): the tuple never mentions it
    sig = ast.unparse(_assign_value("_synth_sig"))
    assert "memo_stale" not in sig and "price_checked" not in sig
    # only when the memo exists: `_synth_cache is not None` comes first in the `and`
    assert hit.startswith("_synth_cache is not None and")


def _memo_store_sites():
    """(the memo's dict literal, the composite-refresh subscript store's enclosing Try)."""
    tree = _tree()
    dicts = [n for n in ast.walk(tree) if isinstance(n, ast.Dict)
             and any(isinstance(k, ast.Constant) and k.value == "breached_at_build" for k in n.keys)]
    stores = []
    for n in ast.walk(tree):
        if (isinstance(n, ast.Assign) and len(n.targets) == 1
                and isinstance(n.targets[0], ast.Subscript)
                and isinstance(n.targets[0].slice, ast.Constant)
                and n.targets[0].slice.value == "_daily_brief"
                and "bundle" in ast.unparse(n.targets[0].value)):
            stores.append(n)
    return dicts, stores


def test_every_brief_memo_store_writes_both_price_keys():
    dicts, stores = _memo_store_sites()
    # exactly two store sites exist today: a third one must be added to this pin
    assert len(dicts) == 1, "the MISS memo literal"
    assert len(stores) == 1, "the composite-refresh rebuild's update of the memoised Brief"
    keys = {k.value for k in dicts[0].keys if isinstance(k, ast.Constant)}
    assert {"price_checked", "price_disputed_at_build"} <= keys
    miss = {ast.unparse(k): ast.unparse(v) for k, v in zip(dicts[0].keys, dicts[0].values)
            if isinstance(k, ast.Constant)}
    assert miss["'price_checked'"] == "_pc_miss_reader.checked()"
    assert miss["'price_disputed_at_build'"] == "_pc_miss_reader.disputed()"
    # the HIT rebuild: the same Try body writes both keys onto the memo entry itself
    store = stores[0]
    tries = [n for n in ast.walk(_tree()) if isinstance(n, ast.Try)
             and any(x is store for s in n.body for x in ast.walk(s))]
    body = tries[-1].body       # the innermost enclosing Try
    written = {}
    for s in body:
        for n in ast.walk(s):
            if (isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Subscript)
                    and isinstance(n.targets[0].slice, ast.Constant)
                    and n.targets[0].slice.value in ("price_checked", "price_disputed_at_build")):
                written[n.targets[0].slice.value] = (ast.unparse(n.targets[0].value),
                                                     ast.unparse(n.value))
    assert written == {
        "price_checked": ("st.session_state['_home_synth_cache']", "_pc_hit_reader.checked()"),
        "price_disputed_at_build": ("st.session_state['_home_synth_cache']",
                                    "_pc_hit_reader.disputed()"),
    }


def test_both_brief_builds_pass_a_stamped_reader_built_from_the_measure():
    builds = [c for c in ast.walk(_tree()) if isinstance(c, ast.Call)
              and isinstance(c.func, ast.Name) and c.func.id == "build_daily_briefing"]
    assert len(builds) == 2
    assert sorted(ast.unparse(_kw(b, "price_check_for")) for b in builds) == [
        "_pc_hit_reader", "_pc_miss_reader"]
    for name in ("_pc_hit_reader", "_pc_miss_reader"):
        mk = _assign_value(name)
        assert isinstance(mk, ast.Call) and ast.unparse(mk.func) == "price_check_run.make_reader"
        assert [ast.unparse(a) for a in mk.args] == ["None", "None", "bool(_xc_validator_down)"]
        assert ast.unparse(_kw(mk, "measure")) == "_grow_pc_measure"
        # a fresh reader per build: log=None (no print of its own: the per-ticker read already logs)
        assert _kw(mk, "log") is None


def test_the_held_batch_is_one_stamped_cache_and_home_reads_it_by_the_shared_key():
    assert _assign_value("_xc_key") is not None
    xcs = [ast.unparse(n.value) for n in ast.walk(_tree()) if isinstance(n, ast.Assign)
           and any(isinstance(t, ast.Name) and t.id == "_xc" for t in n.targets)]
    # XcheckStraddleStop (S2b): `_xc` is the `rows` of the ONE stamped read (`_xc_stamped`), the
    # same derivation as `_cached_price_xcheck`
    stamped = [ast.unparse(n.value) for n in ast.walk(_tree()) if isinstance(n, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == "_xc_stamped" for t in n.targets)]
    assert len(stamped) == 1 and "_cached_price_xcheck_stamped(_xc_key)" in stamped[0]
    assert any("_xc_stamped['rows']" in x for x in xcs)
    assert not any("_cached_price_xcheck(tuple(" in x for x in xcs)
    # XcheckRateLimitCachedClean (2026-12-30): only the success read is cached; the wrapper
    # is uncached so a failed or rate-limited read is never pinned.
    assert len(_fn("_cached_price_xcheck_stamped_ok").decorator_list) == 1
    assert not _fn("_cached_price_xcheck_stamped").decorator_list
    stamped_ok = ast.unparse(_fn("_cached_price_xcheck_stamped_ok"))
    assert "'measured_at': _now_et()" in stamped_ok and "crosscheck_prices(" in stamped_ok
    # no second writer of price_xcheck_history appears
    assert len(_calls(_tree(), "save_price_xcheck_history_batch")) == 1


def test_synth_schema_keeps_this_commits_reason_as_was_82_and_81_kept_as_was_81():
    # 82 -> 83 by WatchlistFitBlockHedge + GroupCapUnnamedBehindHold C3, 83 -> 84 by BreachBuildMarginSplit (S2a), 84 -> 85 by MacroTrimRepeatsAfterLog (S3), 85 -> 86 by WithheldCompositeSellUnchecked (S1), 86 -> 87 by FallingNameEnterNow D1 C3+C4: this commit's reason is "was 82"
    line = next(ln for ln in _src().splitlines() if ln.lstrip().startswith("_SYNTH_SCHEMA_VER = "))
    m = re.match(r"\s*_SYNTH_SCHEMA_VER = (\d+)  # bumped: (.*)$", line)
    assert m and m.group(1) == "93"   # 92 -> 93 by D1 C6 (D2); 91 -> 92 by WatchlistHeldSetIgnoresBroker A1; 90 -> 91 by B-W1; 89 -> 90 by DisputeGraceRepeats (S2b day 2); 88 -> 89 by CondClauseNotRebased (B-F)
    assert "; was 82: XcheckGrowTodaySize C3b, " in line
    assert "price_held_picks" in m.group(2).split("; was 82:")[1].split("; was 81:")[0]
    assert "; was 81: RiskAdvisorElevatedVsRoom C3, " in line


# ── the pacing disclosures count the price-held names as shown ──────────────────────────────────

def test_the_pacing_tuple_counts_price_held_picks_as_shown():
    fn = _fn("_render_grow_pacing_disclosures")
    tup = [n for n in ast.walk(fn) if isinstance(n, ast.Tuple)
           and all(isinstance(e, ast.Constant) and isinstance(e.value, str) for e in n.elts)
           and "new_picks" in [e.value for e in n.elts]]
    assert len(tup) == 1
    assert "price_held_picks" in {e.value for e in tup[0].elts}


# ── the held-lists renderer ─────────────────────────────────────────────────────────────────────

def test_the_renderer_reads_the_bucket_and_draws_the_amber_box_with_the_view_lines():
    fn = _fn("_render_grow_held_lists")
    src = ast.unparse(fn)
    assert "grow.get('price_held_picks', [])" in src
    assert "releasable" in [a.arg for a in fn.args.kwonlyargs]
    assert not fn.args.kw_defaults[[a.arg for a in fn.args.kwonlyargs].index("releasable")], \
        "releasable is a required keyword: no caller can forget the popover's tickers"
    view = _calls(fn, "lines", owner="grow_price_held_view")
    assert len(view) == 2          # the price-held box and (D1 C4) the loop drawing the two own-chart boxes
    assert all(ast.unparse(v.args[-1]) == "releasable" for v in view)
    assert "⏸ Price sources disagree (" in APP_TEXT()
    # the box is drawn after the beta / sector-weight / earnings-date block
    text = APP_TEXT()
    assert text.index("⏸ Price sources disagree (") > text.index('("⏸ Earnings date unconfirmed", earnings_unknown_picks)')
    # a line escapes `$` before it is drawn
    assert '_ph["line"].replace("$", chr(92) + "$")' in text


def APP_TEXT() -> str:
    return _src()


def _held_calls():
    return [c for c in ast.walk(_tree()) if isinstance(c, ast.Call)
            and isinstance(c.func, ast.Name) and c.func.id == "_render_grow_held_lists"]


def test_the_trend_path_passes_no_releasable_names_and_the_buying_path_the_popovers():
    calls = sorted(_held_calls(), key=lambda c: c.lineno)
    assert len(calls) == 2
    trend, buying = calls
    assert ast.unparse(_kw(trend, "releasable")) == "[]"
    assert _kw(trend, "context_only").value is True
    assert _kw(buying, "context_only").value is False
    rel = ast.unparse(_kw(buying, "releasable"))
    assert rel.startswith("[_rr['ticker'] for _rr in _rel_now")


def test_the_release_popover_is_drawn_above_the_held_lists_on_every_path():
    fn = _fn("_render_grow_today")
    pop_calls = _calls(fn, "_release_popover")
    # one in the status captions (picks / adds paths), one for the no-picks no-adds path
    assert len(pop_calls) == 2
    status = _fn("_budget_status_captions")
    in_status = [c for c in pop_calls if any(x is c for x in ast.walk(status))]
    assert len(in_status) == 1
    held_buying = max(_held_calls(), key=lambda c: c.lineno)
    outside = [c for c in pop_calls if c not in in_status]
    assert len(outside) == 1 and outside[0].lineno < held_buying.lineno
    # the outside call sits under `if not new_picks and not add_pos:` (the other paths drew it)
    guards = [n for n in ast.walk(fn) if isinstance(n, ast.If)
              and any(x is outside[0] for s in n.body for x in ast.walk(s))]
    assert any(ast.unparse(g.test) == "not new_picks and (not add_pos)" for g in guards)
    # the captions that carry the popover are drawn before the held lists on the picks and adds paths
    caps = [c for c in _calls(fn, "_budget_status_captions")]
    assert len(caps) == 2 and all(c.lineno < held_buying.lineno for c in caps)
    # the one helper every path reads (the status captions and the buying path's no-picks call)
    assert len(_calls(fn, "_releasable_now")) == 2


def test_releasable_is_one_definition_and_the_popover_one_definition():
    fn = _fn("_render_grow_today")
    defs = [n.name for n in ast.walk(fn) if isinstance(n, ast.FunctionDef)]
    assert defs.count("_releasable_now") == 1 and defs.count("_release_popover") == 1
    assert ast.unparse(_fn("_release_popover")).count("st.popover('Not buying these today?')") == 1


# ── _redeploy_buy_check ─────────────────────────────────────────────────────────────────────────

def test_redeploy_buy_check_passes_the_price_check_and_the_price_held_set():
    fn = _fn("_redeploy_buy_check")
    decide = _calls(fn, "decide", owner="redeploy_buy_check")
    assert len(decide) == 1
    assert ast.unparse(_kw(decide[0], "price_check")) == "_rb_pc"
    assert ast.unparse(_kw(decide[0], "held")) == "_rb_held"
    pc = ast.unparse(_assign_in(fn, "_rb_pc"))
    # a Grow Today dict reads no price check; otherwise the shared per-ticker wrapper, pause rule
    assert pc.startswith("None if isinstance(grow_item, dict) else")
    assert "price_dispute_hold.ticker_input(" in pc and "_price_xcheck_one(_rb_tk)" in pc
    assert "None if _rb_paused or not _rb_needs_pc" in pc
    lane = _kw(decide[0], "grow_lane")
    assert isinstance(lane, ast.Call) and lane.func.attr == "in_lane"
    held = _kw(lane, "price_held")
    assert held is not None and ast.unparse(held.func) == "entry_rr_hold.price_held_for"
    args = [ast.unparse(a) for a in held.args]
    assert args == ["_get_or_offline(st.session_state, '_new_position_budget_cache')",
                    "_today", "ticker", "_rb_pc", "_rb_needs_pc"]
    # no collapsed sentinel
    assert ".get('_new_position_budget_cache') or" not in ast.unparse(fn)


def _assign_in(fn, name):
    hits = [n for n in ast.walk(fn) if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == name for t in n.targets)]
    assert len(hits) == 1, name
    return hits[0].value


# ── 📋 Watchlist page ───────────────────────────────────────────────────────────────────────────

# C4c-0: the page's two-pass loop moved into `watchlist_card.build_checked` (the one builder the page and
# Home's lane share), so the page-side pins read that function; the page calls it through
# `_watchlist_card_for` with the default `recheck_lane=True`.
def _checked_fn():
    tree = shared_tree(ROOT / "stock_analyzer" / "watchlist_card.py")
    (fn,) = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "build_checked"]
    return fn


def test_watchlist_reads_its_own_price_check_for_lane_names_and_rederives_the_lane():
    fn = _checked_fn()
    guards = [n for n in ast.walk(fn) if isinstance(n, ast.If) and "ENTER_NOW" in ast.unparse(n.test)]
    assert len(guards) == 1
    test = ast.unparse(guards[0].test)
    assert "ENTER_NOW" in test and "ENTRY_HELD" in test and "held_set" in test
    # a Grow Today lane name is read too on the page (`recheck_lane` True); only Home's lane skips it
    assert "recheck_lane or lane is not True" in test
    # the lane is re-derived from the page's own read: price_held_for(raw cache, today, t, pc, True)
    rel = [c for c in _calls(fn, "price_held_for", owner="entry_rr_hold")
           if [ast.unparse(a) for a in c.args][3:] == ["pc", "True"]]
    assert len(rel) == 1
    assert [ast.unparse(a) for a in rel[0].args] == ["budget_raw", "today", "ticker", "pc", "True"]
    lanes = [n for n in ast.walk(fn) if isinstance(n, ast.Assign)
             and any(isinstance(t, ast.Name) and t.id == "lane2" for t in n.targets)]
    assert len(lanes) == 1 and "in_lane" in ast.unparse(lanes[0].value)
    # the app side: the page asks for the default (re-checking) variant and reads the cross-check once
    page = [n for n in ast.walk(_tree()) if isinstance(n, ast.Call)
            and ast.unparse(n.func) == "_watchlist_card_for"
            and ast.unparse(n).startswith("_watchlist_card_for(_wt, _wd, _wl_in")]
    assert len(page) == 1 and _kw(page[0], "recheck_lane") is None
    helper = [n for n in _tree().body if isinstance(n, ast.FunctionDef) and n.name == "_watchlist_card_for"][0]
    assert "price_dispute_hold.ticker_input(" in ast.unparse(helper) and "_price_xcheck_one(" in ast.unparse(helper)
    assert [ast.unparse(d) for d in helper.args.kw_defaults] == ["None", "True"]


def test_watchlist_first_lane_read_carries_the_cached_price_held_set_with_no_own_read():
    fn = _checked_fn()
    first = [n for n in ast.walk(fn) if isinstance(n, ast.Assign)
             and any(isinstance(t, ast.Name) and t.id == "lane" for t in n.targets)]
    assert len(first) == 1
    seg = ast.unparse(first[0])
    assert "entry_rr_hold.price_held_for(budget_raw, today, ticker, None, False)" in seg
    # the raw cache is read once, with the offline-aware reader (in the page's inputs)
    inputs = [n for n in _tree().body if isinstance(n, ast.FunctionDef) and n.name == "_watchlist_card_inputs"][0]
    assert ("_budget_raw = _get_or_offline(st.session_state, '_new_position_budget_cache')"
            in [ast.unparse(n) for n in ast.walk(inputs) if isinstance(n, ast.Assign)])


def test_a_pass_one_rebuild_is_skipped_only_when_a_lane_name_stays_in_the_lane():
    fn = _checked_fn()
    skips = [n for n in ast.walk(fn) if isinstance(n, ast.If)
             and ast.unparse(n.test) == "lane is True and lane2 is True"]
    assert len(skips) == 1
    assert [ast.unparse(x) for x in skips[0].body] == ["return card"]    # the very pass-0 card
    # any other outcome rebuilds with the new lane and the read
    assert "build_card(ticker, bundle, grow_lane=lane2, price_check=pc" in ast.unparse(fn)



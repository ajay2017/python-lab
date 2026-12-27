"""Batch 1b C3c-3 (docs/plans/batch-1b-golden-rule-legs.md "C3 planner pass"): 🔍 Market Scanner
states the app's call on every row, relayed from 🏠 Home's caches through `_relay_buy_views`
(one run context per page run), the same call 🏠 Research states.

* The Scanner page block (AST / source): the old reconcile badge, the earnings badge and the
  hedge texts are gone; one `_relay_buy_views(surface="scanner")` call sits before the first
  `st.columns(` of the results block; the "sc" banner and the shared earnings line are wired.
* `_relay_buy_views` (AST, plus a harness that execs the function with stubs): the book, run
  context and sizing capital are built once outside the loop; no fetch inside it; each row's
  `held` flag comes from this one place.
* Carry-in 2: every `_relay_buy_view(` call that passes `book=` passes `run=`, the book is a
  Name only ever assigned `_buy_book_inputs()`, and it is never mutated.
* Pure scenarios on the real `buy_decision` (compose + row_call): the texts a Scanner row shows.
* Carry-ins from the C3c-2 review: `earnings_line` is None for a holdings-unknown / unpriced
  decision and for a held ticker with no decision.
* Coordination: the "sc" surface keys, the decision banner, the antipattern phrases.
"""
import ast
import types
from pathlib import Path

import pytest

from stock_analyzer import act_sell_mention as asm
from stock_analyzer import buy_call_relay as bcr
from stock_analyzer import buy_decision as bd
from stock_analyzer import coord_freshness as cf
from stock_analyzer import stale_withhold as sw
from stock_analyzer.util import get_or_offline
from tests._ast_cache import shared_tree, source_segment
from tests.test_buy_call_relay import CLEAR_READ, UNREAD_READ, _compose_real, _pc_states, _vi_for
from tests.test_buy_decision import (
    EPOCH, NOW, ROOM, SIZE_OK, TICKER, TODAY, _book, _bundle, _held_book, _run,
)
from tests.test_trend_hold_a1 import HOLD_S

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
_APP_PATH = ROOT / "app.py"
_APP = _APP_PATH.read_text(encoding="utf-8")
_TREE = shared_tree(_APP_PATH)


# ───────────────────────────── AST helpers ─────────────────────────────────────────────
def _fn(name):
    hits = [n for n in ast.walk(_TREE) if isinstance(n, ast.FunctionDef) and n.name == name]
    assert len(hits) == 1, name
    return hits[0]


def _page_block():
    hits = [n for n in ast.walk(_TREE) if isinstance(n, ast.If)
            and ast.unparse(n.test) == "page == '🔍 Market Scanner'"]
    assert len(hits) == 1
    # the page's own body only: an `elif` chain hangs every later page off `orelse`
    return ast.Module(body=hits[0].body, type_ignores=[])


def _results_block():
    hits = [n for n in ast.walk(_page_block()) if isinstance(n, ast.If)
            and ast.unparse(n.test) == "st.session_state.scanner_results is not None"]
    assert len(hits) == 1
    return hits[0]


def _page_src():
    return "\n".join(source_segment(_APP, s) for s in _page_block().body)


def _calls(root, name, base=None):
    out = []
    for n in ast.walk(root):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        if base is None and isinstance(f, ast.Name) and f.id == name:
            out.append(n)
        elif (base is not None and isinstance(f, ast.Attribute) and f.attr == name
              and isinstance(f.value, ast.Name) and f.value.id == base):
            out.append(n)
    return out


def _kw(call):
    return {k.arg: ast.unparse(k.value) for k in call.keywords}


def _parents(root):
    par = {}
    for n in ast.walk(root):
        for c in ast.iter_child_nodes(n):
            par[c] = n
    return par


def _inside(node, parents, kind):
    cur = node
    while cur in parents:
        cur = parents[cur]
        if isinstance(cur, kind):
            return True
    return False


# ═══════════════════════════ the Scanner page block ════════════════════════════════════
def test_the_scanner_page_has_no_reconcile_lookup_or_earnings_unknown_call():
    src = _page_src()
    for gone in ("reconcile_signals(", "lookup_composite(", "earnings_unknown_hold("):
        assert gone not in src, gone


@pytest.mark.parametrize("phrase", [
    "Avoid initiating", "consider sizing down", "proceed carefully", "not yet fetched",
    "Buy threshold", "appear in both your portfolio", "fast filter", "×25%",
    "Imminent", "not a buy signal", "Scans 88 stocks",
])
def test_the_scanner_page_carries_none_of_the_deleted_voices(phrase):
    assert phrase.lower() not in _page_src().lower()


def test_the_scanner_page_never_reads_the_policy_constants_it_dropped():
    names = {n.id for n in ast.walk(_page_block()) if isinstance(n, ast.Name)}
    assert "EARNINGS_IMMINENT_DAYS" not in names and "COMPOSITE_BUY" not in names


def test_the_scanner_page_relays_once_before_the_first_card_columns():
    block = _results_block()
    relays = _calls(block, "_relay_buy_views")
    assert len(relays) == 1
    assert _kw(relays[0])["surface"] == "'scanner'"
    assert len(_calls(_page_block(), "_relay_buy_views")) == 1
    assert len(_calls(_TREE, "_relay_buy_views")) == 2      # the Scanner's and, since 1b C3d, Catalyst Watch's
    cols = [c for c in ast.walk(block) if isinstance(c, ast.Call)
            and ast.unparse(c.func) == "st.columns"]
    assert cols and relays[0].lineno < min(c.lineno for c in cols)


def test_the_scanner_page_states_the_sc_banner_after_its_title():
    page = _page_block()
    banners = [c for c in _calls(page, "_render_portfolio_stale_banner")]
    assert [_kw(c) for c in banners] == [{"key_suffix": "'sc'"}]
    titles = [c for c in ast.walk(page) if isinstance(c, ast.Call)
              and ast.unparse(c.func) == "st.title"]
    assert titles and titles[0].lineno < banners[0].lineno


def test_the_scanner_page_reads_the_shared_earnings_line_with_the_held_flag():
    calls = _calls(_page_block(), "earnings_line", "buy_call_relay")
    assert len(calls) == 2           # a Top 5 card and a Signal Evidence row
    for c in calls:
        kws = _kw(c)
        assert "decision" in kws and "held" in kws, ast.unparse(c)
    kws = sorted(_kw(c)["held"] for c in calls)
    assert kws == ["_ev_call['held']", "_scx_c['held']"]


def test_the_scanner_page_names_the_age_limit_from_the_constant():
    src = _page_src()
    assert "RELAY_BUNDLE_MAX_AGE_SEC // 60" in src
    assert "RELAY_BUNDLE_MAX_AGE_SEC" in ast.get_docstring(_fn("_relay_buy_views"))


def test_every_top_5_card_interpolation_into_html_goes_through_an_escaper():
    loops = [n for n in ast.walk(_results_block()) if isinstance(n, ast.For)
             and ast.unparse(n.iter) == "enumerate(top5.iterrows())"]
    assert len(loops) == 1
    cards = [c for c in ast.walk(loops[0]) if isinstance(c, ast.Call)
             and ast.unparse(c.func) == "st.markdown"
             and any(k.arg == "unsafe_allow_html" for k in c.keywords)]
    assert len(cards) == 2          # the card, and the earnings line under it
    for call in cards:
        for js in [n for n in ast.walk(call.args[0]) if isinstance(n, ast.JoinedStr)]:
            for fv in [v for v in js.values if isinstance(v, ast.FormattedValue)]:
                assert (isinstance(fv.value, ast.Call) and isinstance(fv.value.func, ast.Name)
                        and fv.value.func.id in ("_safe_html", "_safe_text")), ast.unparse(fv)


def test_the_all_results_table_gets_a_call_and_a_why_column_after_the_ticker():
    src = _page_src()
    assert 'scan_display.insert(_scx_ins, "Today\'s call"' in src
    assert 'scan_display.insert(_scx_ins + 1, "Why"' in src
    assert '"Ticker") + 1' in src


def test_the_evidence_table_headings_and_exact_verdict_map():
    src = _page_src()
    for col in ('"Today\'s call": r["call_cell"]', '"Momentum Score": r["score"]',
                '"Analysts vs momentum": r["verdict"]'):
        assert col in src, col
    for old in ("Confirmed", "Diverging"):
        assert old not in src, old
    assert "_ev_verdict_css.get(v," in src
    # the amber hold cell is read off the shared earnings line, never a day-count literal
    assert "_ev_hold_texts" in src
    assert "days <= 7" not in src and "days <= 14" not in src


def test_the_evidence_rows_name_one_earnings_source_and_no_second_fetch():
    src = _page_src()
    assert "_ev_esrc = _ev_cb if isinstance(_ev_cb, dict) else _bndl" in src
    assert "_ev_comp_data  = _ev_cb if isinstance(_ev_cb, dict) else {}" in src
    assert '_ev_earn  = _ev_esrc.get("earnings")' in src
    assert "_ev_composites" not in src and "_sc_composites" not in src
    # composite weights come from the constant, not 25 / 35 / 30 / 10 literals
    for w in ("technical", "business_quality", "valuation", "sentiment"):
        assert f"COMPOSITE_WEIGHTS['{w}']" in src, w


def test_the_scanner_imports_no_longer_carry_the_reconcile_names():
    imports = [n for n in ast.walk(_TREE) if isinstance(n, ast.ImportFrom)
               and n.module == "stock_analyzer.signal_reconciliation"]
    names = {a.name for n in imports for a in n.names}
    assert "reconcile_signals" not in names and "lookup_composite" not in names
    # nothing in app.py calls them any more
    assert not _calls(_TREE, "reconcile_signals") and not _calls(_TREE, "lookup_composite")


# ═══════════════════════════ `_relay_buy_views` (AST) ══════════════════════════════════
def test_relay_buy_views_builds_the_book_and_run_context_once_outside_any_loop():
    fn = _fn("_relay_buy_views")
    par = _parents(fn)
    books = _calls(fn, "_buy_book_inputs")
    runs = _calls(fn, "_buy_check_run_ctx")
    assert len(books) == 1 and len(runs) == 1
    assert ast.unparse(runs[0]) == (
        "_buy_check_run_ctx(buy_decision.needs_run_ctx(_rbv_relay, _rbv_book['held_set']), "
        "_rbv_book['pdf'])")
    for c in books + runs:
        assert not _inside(c, par, ast.For), ast.unparse(c)
        assert isinstance(par[c], ast.Assign)


def test_relay_buy_views_calls_the_relay_inside_the_loop_with_one_book_and_run():
    fn = _fn("_relay_buy_views")
    par = _parents(fn)
    calls = _calls(fn, "_relay_buy_view")
    assert len(calls) == 1 and _inside(calls[0], par, ast.For)
    kws = _kw(calls[0])
    assert kws["book"] == "_rbv_book" and kws["run"] == "_rbv_run" and kws["surface"] == "surface"
    assert kws["wl_ready"] == "_rbv_ready"      # C4c: the page run's ONE lazy ready source
    assert _calls(fn, "age_row", "buy_call_relay") and _calls(fn, "bundle_for", "buy_call_relay")


def test_relay_buy_views_fetches_nothing():
    fn = _fn("_relay_buy_views")
    for banned in ("load_all", "_parallel_fetch_bundles", "_price_xcheck_one"):
        assert not _calls(fn, banned), banned


def test_relay_buy_views_returns_the_held_flag_beside_the_row_bundle_and_decision():
    src = source_segment(_APP, _fn("_relay_buy_views"))
    assert src.count('"held":') == 2        # the not-analysed entry and the analysed entry
    assert '_last_held_tickers' in src and '_last_held_data' in src
    assert '_rbv_book["held_set"]' in src


# ═══════ carry-in 2: a caller-passed book is the one `_buy_book_inputs()` read ═════════════
def _book_names_passed_to_the_relay():
    out = []
    for c in _calls(_TREE, "_relay_buy_view"):
        kws = {k.arg: k.value for k in c.keywords}
        if "book" in kws:
            out.append((c, kws))
    return out


def _binds(target, name):
    """True when an assignment / loop / with target binds `name` (a Name, a Tuple or List of
    targets, a Starred, at any depth)."""
    if isinstance(target, ast.Name):
        return target.id == name
    if isinstance(target, (ast.Tuple, ast.List)):
        return any(_binds(t, name) for t in target.elts)
    if isinstance(target, ast.Starred):
        return _binds(target.value, name)
    return False


def test_a_caller_passed_book_is_a_name_assigned_only_from_buy_book_inputs_and_never_mutated():
    passed = _book_names_passed_to_the_relay()
    assert passed, "the Scanner relay passes a book"
    for call, kws in passed:
        assert "run" in kws, ast.unparse(call)       # same call passes run=
        node = kws["book"]
        assert isinstance(node, ast.Name), ast.unparse(call)
        name = node.id
        assigns = 0
        for a in ast.walk(_TREE):
            if isinstance(a, ast.Assign) and any(_binds(t, name) for t in a.targets):
                # every binding is a plain `N = _buy_book_inputs()`: a tuple target is refused
                assert all(isinstance(t, ast.Name) for t in a.targets), ast.unparse(a)
                assert ast.unparse(a.value) == "_buy_book_inputs()", ast.unparse(a)
                assigns += 1
            if isinstance(a, ast.AnnAssign) and _binds(a.target, name):
                raise AssertionError(f"{name} bound by an annotated assignment")
            if isinstance(a, ast.NamedExpr) and _binds(a.target, name):
                raise AssertionError(f"{name} bound by a walrus")
            if isinstance(a, ast.AugAssign) and _binds(a.target, name):
                raise AssertionError(f"{name} mutated by augmented assignment")
            if isinstance(a, ast.Subscript) and isinstance(a.ctx, (ast.Store, ast.Del)) \
                    and isinstance(a.value, ast.Name) and a.value.id == name:
                raise AssertionError(f"{name} mutated by a subscript store")
            if isinstance(a, ast.Attribute) and isinstance(a.ctx, (ast.Store, ast.Del)) \
                    and isinstance(a.value, ast.Name) and a.value.id == name:
                raise AssertionError(f"{name} mutated by an attribute store")
            if (isinstance(a, ast.Call) and isinstance(a.func, ast.Attribute)
                    and isinstance(a.func.value, ast.Name) and a.func.value.id == name
                    and a.func.attr in ("update", "pop", "setdefault", "clear", "popitem")):
                raise AssertionError(f"{name}.{a.func.attr}( mutates the book")
            if isinstance(a, (ast.For, ast.AsyncFor, ast.comprehension)) and _binds(a.target, name):
                raise AssertionError(f"{name} is a loop target")
            if isinstance(a, ast.With):
                for item in a.items:
                    if item.optional_vars is not None and _binds(item.optional_vars, name):
                        raise AssertionError(f"{name} is a With target")
            if isinstance(a, ast.ExceptHandler) and a.name == name:
                raise AssertionError(f"{name} is an except-as target")
            if isinstance(a, (ast.Global, ast.Nonlocal)) and name in a.names:
                raise AssertionError(f"{name} declared global / nonlocal")
        assert assigns == 1, f"{name}: expected one `_buy_book_inputs()` assignment, got {assigns}"


def test_the_book_pin_rejects_each_forbidden_binding():
    """The pin is not vacuous: each shape it forbids is caught by `_binds` / the walk above."""
    for src, forbidden in [
        ("b: dict = f()", ast.AnnAssign), ("(b := f())", ast.NamedExpr),
        ("for b in x: pass", ast.For), ("for (a, b) in x: pass", ast.For),
        ("with c as b: pass", ast.With), ("with c as (a, *b): pass", ast.With),
        ("a, b = f()", ast.Assign), ("*b, a = f()", ast.Assign),
    ]:
        tree = ast.parse(src)
        hit = [n for n in ast.walk(tree) if isinstance(n, forbidden)]
        assert hit, src
        n = hit[0]
        if isinstance(n, ast.For):
            assert _binds(n.target, "b"), src
        elif isinstance(n, ast.With):
            assert _binds(n.items[0].optional_vars, "b"), src
        elif isinstance(n, ast.Assign):
            assert _binds(n.targets[0], "b") and not all(
                isinstance(t, ast.Name) for t in n.targets), src
        else:
            assert _binds(n.target, "b"), src


def test_the_relay_pin_is_not_vacuous():
    assert len(_book_names_passed_to_the_relay()) == 1


# ═══════════ `_relay_buy_views` run for real (the function exec'd with stubs) ═══════════
def _load_views(monkey_state, *, book=None, relay_view=None, run_ctx=None, book_raises=False):
    """Exec app.py's `_relay_buy_views` with `st`, the cache readers and the relay stubbed."""
    src = source_segment(_APP, _fn("_relay_buy_views"))
    calls = {"book": 0, "run": 0, "relay": [], "ready": 0}
    the_book = book if book is not None else {"pdf": "PDF", "held_set": set()}

    def _buy_book_inputs():
        calls["book"] += 1
        if book_raises:
            raise RuntimeError("book unreadable")
        return the_book

    def _buy_check_run_ctx(need, pdf):
        calls["run"] += 1
        return run_ctx if run_ctx is not None else {"RUN": True}

    def _relay_buy_view(ticker, bundle, **kw):
        calls["relay"].append((ticker, kw))
        if relay_view is not None:
            return relay_view(ticker, bundle, **kw)
        return {"view": {"badge": "Buy today", "tone": "green", "title": "T", "body": "",
                         "caption": None, "source": None},
                "decision": {"held": False, "for": ticker}}

    def _watchlist_ready_source():
        # BuyWindowSplit Part 2 C4c: ONE lazy source per page run (stands for the app's closure)
        calls["ready"] += 1
        return lambda t: None

    ns = {
        "st": types.SimpleNamespace(session_state=monkey_state),
        "_watchlist_ready_source": _watchlist_ready_source,
        "_get_or_offline": get_or_offline, "buy_call_relay": bcr, "buy_decision": bd,
        "_now_et": lambda: NOW, "_buy_book_inputs": _buy_book_inputs,
        "_buy_check_run_ctx": _buy_check_run_ctx, "_relay_buy_view": _relay_buy_view,
        "_effective_net_capital": lambda pv: {"net": 123.0},
    }
    exec(compile(src, "<relay_buy_views>", "exec"), ns)
    return ns["_relay_buy_views"], calls


def _fresh(label="Buy"):
    return {**_bundle(label), "fetched_at": NOW}


def test_views_nothing_cached_reads_not_analysed_and_builds_no_book():
    fn, calls = _load_views({})
    out = fn(["AAA", "bbb", "AAA", "", None], surface="scanner", portfolio_value=1000)
    assert set(out) == {"AAA", "BBB"}
    for v in out.values():
        assert v["row"] == bcr.row_call(None) and v["bundle"] is None
        assert v["decision"] is None and v["held"] is False
    assert calls["book"] == 0 and calls["run"] == 0 and calls["relay"] == []


def test_views_a_held_ticker_with_no_bundle_is_still_held():
    fn, _ = _load_views({"_last_held_tickers": ["aaa"], "_last_held_data": None})
    out = fn(["AAA", "BBB"], surface="scanner", portfolio_value=1000)
    assert out["AAA"]["held"] is True and out["BBB"]["held"] is False


def test_views_a_stale_bundle_reads_the_age_row_without_a_relay_and_keeps_the_held_flag():
    old = {**_bundle(), "fetched_at": NOW.replace(hour=8)}
    fn, calls = _load_views({"_last_held_data": {"AAA": old}})
    out = fn(["AAA"], surface="scanner", portfolio_value=1000)
    assert out["AAA"]["row"]["call"] == "No decision"
    assert "is from 08:05 ET" in out["AAA"]["row"]["why"]
    assert out["AAA"]["bundle"] is old and out["AAA"]["decision"] is None
    assert out["AAA"]["held"] is True          # a key of Home's held data
    assert calls["relay"] == [] and calls["book"] == 0


def test_views_fresh_rows_share_one_book_and_one_run_context():
    fn, calls = _load_views(
        {"_grow_composites": {"AAA": _fresh(), "BBB": _fresh(), "CCC": _bundle()}},
        book={"pdf": "PDF", "held_set": {"BBB"}}, run_ctx={"RUN": 1})
    out = fn(["AAA", "BBB", "CCC", "ZZZ"], surface="scanner", portfolio_value=1000)
    assert calls["book"] == 1 and calls["run"] == 1
    assert [t for t, _ in calls["relay"]] == ["AAA", "BBB"]
    books = {id(kw["book"]) for _, kw in calls["relay"]}
    runs = {id(kw["run"]) for _, kw in calls["relay"]}
    assert len(books) == 1 and len(runs) == 1
    # C4c: ONE lazy Watchlist-ready source for the whole page run, handed to every row
    assert calls["ready"] == 1
    assert len({id(kw["wl_ready"]) for _, kw in calls["relay"]}) == 1
    assert all(callable(kw["wl_ready"]) for _, kw in calls["relay"])
    assert all(kw["surface"] == "scanner" and kw["net_capital"] == 123.0
               for _, kw in calls["relay"])
    assert out["AAA"]["row"]["call"] == "Buy today" and out["AAA"]["decision"]["for"] == "AAA"
    # CCC has no fetched_at: an unreadable-time row, never a call
    assert "has no readable time" in out["CCC"]["row"]["why"]
    assert out["ZZZ"]["row"] == bcr.row_call(None)
    # BBB is held by the book's held set (the book was read)
    assert out["BBB"]["held"] is True and out["AAA"]["held"] is False


def test_views_an_unreadable_book_leaves_every_relayed_row_at_the_crash_row():
    fn, calls = _load_views({"_grow_composites": {"AAA": _fresh()}}, book_raises=True)
    out = fn(["AAA"], surface="scanner", portfolio_value=1000)
    assert out["AAA"]["row"] == bcr.crash_row() and out["AAA"]["decision"] is None
    assert calls["relay"] == []


def test_views_a_row_that_raises_keeps_the_crash_row_and_the_others_still_decide():
    def relay(ticker, bundle, **kw):
        if ticker == "AAA":
            raise RuntimeError("boom")
        return {"view": {"badge": "Buy today", "tone": "green", "title": "T", "body": "",
                         "caption": None, "source": None}, "decision": {"held": False}}
    fn, _ = _load_views({"_grow_composites": {"AAA": _fresh(), "BBB": _fresh()}},
                        relay_view=relay)
    out = fn(["AAA", "BBB"], surface="scanner", portfolio_value=1000)
    assert out["AAA"]["row"] == bcr.crash_row() and out["AAA"]["decision"] is None
    assert out["BBB"]["row"]["call"] == "Buy today"


def test_views_home_held_data_wins_over_grow_composites():
    held_b, grow_b = _fresh(), _fresh()
    fn, calls = _load_views({"_last_held_data": {"AAA": held_b},
                             "_grow_composites": {"AAA": grow_b}})
    out = fn(["AAA"], surface="scanner", portfolio_value=1000)
    assert out["AAA"]["bundle"] is held_b
    assert calls["relay"][0][1]["book"] is not None


# ═══════ pure scenarios: what a Scanner row shows (compose + row_call, real decide) ═══════
_BUDGET_TODAY = {"state": "ok", "day": TODAY.isoformat(), "reason": None, "called_by": None}


def _row(bundle, book, run=None, *, vi=_vi_for, budget=ROOM, pc="AGREE"):
    out = bcr.compose(TICKER, bundle, book=book, run=run or _run(), price_check=_pc_states()[pc],
                      size_for=lambda d: SIZE_OK, view_inputs_for=vi, budget=budget,
                      today=TODAY, now_et=NOW, epoch=EPOCH)
    return bcr.row_call(out["view"]), out


def test_scenario_not_held_buy_today():
    row, _ = _compose_row_unchecked()
    assert row["call"] == "Buy today"
    assert row["why"].startswith("✅ Buy today — the entry checks pass. Share count: ▶ Analyze")


def _compose_row_unchecked():
    out = _compose_real(_bundle(), _pc_states()["UNCHECKED"])
    return bcr.row_call(out["view"]), out


def test_scenario_trend_held_buy_is_not_an_entry_today():
    row, _ = _row(_bundle(), _book(group_read=CLEAR_READ), _run(trend=HOLD_S))
    assert row["call"] == "Not an entry today" and row["tone"] == "amber"
    assert row["why"].startswith("Not an entry today — held: ")


def test_scenario_withheld_verdict_is_no_decision():
    row, _ = _row({}, _book(group_read=CLEAR_READ))
    assert row["call"] == "No decision" and row["why"] == "No decision — verdict withheld"


def test_scenario_held_add():
    row, _ = _row(_bundle(), _held_book(group_read=CLEAR_READ), budget=_BUDGET_TODAY)
    assert row["call"] == "Add today" and row["cell"] == "🟢 Add today"


def test_scenario_held_with_an_act_today_sell_states_the_sell_under_scanner():
    def vi(d):
        held = d.get("held") is True
        return {"act_note": asm.analysis_plan_note(
                    TICKER, bd.plan_kind(d), frozenset({TICKER}), held=held, reduce_call=False,
                    surface="scanner"),
                "sells_checked": True, "reduce_call": False, "stop_breached": False,
                "withheld_line": None, "withheld_caption": None, "sells": frozenset({TICKER})}
    row, _ = _row(_bundle(), _held_book(group_read=CLEAR_READ), vi=vi)
    assert row["call"] == "Act Today sells" and row["tone"] == "red"
    assert row["why"] == asm.RELAY_SELL_LINE.format(t=TICKER)


def test_scenario_an_unread_group_read_holds_a_not_held_buy():
    row, out = _row(_bundle(), _book(group_read=UNREAD_READ))
    assert out["decision"]["hold"]["check"] == "group_unread"
    assert row["call"] != "Buy today"


def test_scenario_not_analysed_and_a_stale_row():
    assert bcr.row_call(None)["cell"] == "⚪ No decision"
    stale = bcr.age_row(TICKER, {"fetched_at": NOW.replace(hour=8)}, NOW)
    assert stale["call"] == "No decision" and stale["tone"] == "grey"
    assert "is from 08:05 ET; ▶ Analyze for today's call" in stale["why"]


def test_no_scanner_row_text_carries_dollar_or_bold_markup():
    row, _ = _compose_row_unchecked()
    for text in (row["why"], row["cell"], bcr.crash_row()["why"], bcr.row_call(None)["why"]):
        assert "$" not in text and "**" not in text


# ═══════════ carry-ins from the C3c-2 review: earnings_line ═══════════════════════════
def _eb(days_out=3):
    import datetime as dt
    return {**_bundle(), "earnings": (TODAY + dt.timedelta(days=days_out)).isoformat()}


def _not_held_decision(bundle=None, **over):
    book = _book(group_read=CLEAR_READ)
    b = bundle or _bundle()
    dec = bd.decide(ticker=TICKER, bundle=b, sctx=bd.ticker_inputs(TICKER, b, book["pdf"])["sctx"],
                    news_items=None, book=book, run=_run(), today=TODAY, now_et=NOW, epoch=EPOCH,
                    price_check=_pc_states()["AGREE"])
    dec.update(over)
    return dec


def test_earnings_line_is_none_for_a_holdings_unknown_or_unpriced_decision():
    b = _eb(10)
    base = _not_held_decision(b)
    assert bcr.earnings_line(b, TODAY, decision=base) is not None      # control: it can fire
    assert base["held"] is False
    for over in ({"holdings_unknown": True}, {"unpriced": True},
                 {"holdings_unknown": True, "unpriced": True}):
        assert bcr.earnings_line(b, TODAY, decision={**base, **over}) is None, over


def test_earnings_line_is_none_for_a_held_ticker_even_with_no_decision():
    b = _eb(10)
    assert bcr.earnings_line(b, TODAY) is not None                      # control: no flag fires
    assert bcr.earnings_line(b, TODAY, held=False) is not None
    assert bcr.earnings_line(b, TODAY, held=None) is not None
    assert bcr.earnings_line(b, TODAY, held=True) is None
    assert bcr.earnings_line(b, TODAY, decision=None, held=True) is None


def test_the_held_flag_overrides_a_not_held_decision():
    b = _eb(10)
    dec = _not_held_decision(b)
    assert bcr.earnings_line(b, TODAY, decision=dec) is not None
    assert bcr.earnings_line(b, TODAY, decision=dec, held=True) is None


def test_a_stale_hold_or_sell_bundle_with_no_decision_gets_no_earnings_line():
    for label in ("Hold", "Sell", "Strong Sell"):
        b = {**_eb(10), "rec": {"label": label}}
        assert bcr.earnings_line(b, TODAY, decision=None) is None, label
        assert bcr.earnings_line(b, TODAY) is None, label
    # a withheld verdict (a rec with no readable label basis) is no line either
    assert bcr.earnings_line({**_eb(10), "rec": {}}, TODAY) is None


def test_a_stale_buy_bundle_with_no_decision_still_gets_its_line_unless_held():
    for label in ("Buy", "Strong Buy"):
        b = {**_eb(10), "rec": {"label": label}}
        assert bcr.earnings_line(b, TODAY, decision=None) is not None, label
        assert bcr.earnings_line(b, TODAY, decision=None, held=True) is None, label


def test_an_evidence_only_bundle_with_no_verdict_keeps_its_earnings_line():
    ev = {"earnings": (TODAY + __import__("datetime").timedelta(days=10)).isoformat()}
    assert "rec" not in ev and "etf_rec" not in ev
    assert bcr.earnings_line(ev, TODAY, decision=None) is not None
    assert bcr.earnings_line(ev, TODAY, decision=None, held=True) is None


def test_the_held_keyword_is_keyword_only_and_the_module_docstring_names_the_scanner():
    import inspect
    p = inspect.signature(bcr.earnings_line).parameters["held"]
    assert p.kind is inspect.Parameter.KEYWORD_ONLY and p.default is None
    assert "Market Scanner" in bcr.__doc__ and "since C3c" in bcr.__doc__


# ═══════════ coordination: the "sc" surface, its banner, the antipattern phrases ═════════
_SC_KEYS = ("_grow_composites", "_port_risk_cache", "_reduce_calls",
            "_new_position_budget_cache", "_home_synth_cache", "_group_cap_cache")


def test_the_sc_surface_keys_are_pinned_exactly():
    assert cf.SURFACE_KEYS["sc"] == _SC_KEYS
    assert "_wl_budget_plan_cache" not in cf.SURFACE_KEYS["sc"]     # as "an" (A6 C11 N2)
    for k in _SC_KEYS:
        assert k in cf.PORTFOLIO_DEPENDENT_KEYS, k


def test_sc_is_a_decision_surface_not_a_figure_surface():
    assert "sc" in sw.DECISION_SURFACES and "sc" not in sw._FIGURE_SURFACES


def test_the_antipattern_gate_lists_the_two_scanner_hedge_phrases():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "_check_antipatterns_c3c", ROOT / "scripts" / "check_antipatterns.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert "proceed carefully" in mod._DISCLAIMER_PHRASES
    assert "consider sizing down" in mod._DISCLAIMER_PHRASES
    # neither phrase survives anywhere in app.py or the package (they sat only at deleted sites)
    pkg = "\n".join(p.read_text(encoding="utf-8").lower()
                    for p in (ROOT / "stock_analyzer").rglob("*.py"))
    for phrase in ("proceed carefully", "consider sizing down"):
        assert phrase not in _APP.lower()
        assert phrase not in pkg


# ═══════════ review fixes: drill-down caption, column name, User Guide ═════════════════════
def _drilldown_loop():
    loops = [n for n in ast.walk(_results_block()) if isinstance(n, ast.For)
             and ast.unparse(n.iter) == "_ev_rows" and isinstance(n.target, ast.Name)
             and n.target.id == "_evr"]
    assert len(loops) == 1
    return loops[0]


def test_the_drill_down_states_the_calls_reason_right_under_the_header_row():
    loop = _drilldown_loop()
    caps = [c for c in ast.walk(loop) if isinstance(c, ast.Call)
            and ast.unparse(c.func) == "st.caption" and "call_why" in ast.unparse(c)]
    assert len(caps) == 1
    # markdown-escaped: `$` would pair into LaTeX, `**` would bold (the page's inline idiom)
    assert ast.unparse(caps[0]) == (
        "st.caption(_evr['call_why'].replace('$', '\\\\$').replace('**', '\\\\*\\\\*'))")
    # after the ▶ Analyze row, before the composite / score breakdown
    analyze = [c for c in ast.walk(loop) if isinstance(c, ast.Call)
               and ast.unparse(c.func) == "st.button"
               and "_sc_ev_analyze_" in ast.unparse(c)]
    breakdown = [n for n in ast.walk(loop) if isinstance(n, ast.Assign)
                 and any(isinstance(t, ast.Name) and t.id == "_comp_sc" for t in n.targets)]
    assert analyze and breakdown
    assert analyze[0].lineno < caps[0].lineno < breakdown[0].lineno
    assert 'markdown(_evr["call_why"]' not in ast.unparse(loop)      # a caption, not markdown


def test_the_evidence_row_carries_the_calls_why_and_no_decided_flag():
    src = _page_src()
    assert '"call_why":   _ev_call["row"]["why"]' in src
    # ScannerDrilldownVerdictLabel (2026-12-26): the drill-down's composite line no longer reads
    # whether the call was decided (no label beside any call), so the row carries no flag; a
    # decision dict existing never stands in for "decided" (C3c-4, ScannerNoDecisionSecondVoice)
    assert '"call_decided":' not in src
    assert '_ev_call["decision"] is not None' not in src


def test_the_top5_trend_cap_note_shows_only_beside_a_stated_call():
    src = _page_src()
    assert 'if buy_call_relay.call_decided(_scx_c["row"]) else None' in src
    assert '_scx_c["decision"] is not None' not in src
    # no other Scanner gate reads "a decision exists" as "decided"
    assert '["decision"] is not None' not in src


def test_the_composite_line_names_no_verdict_label_beside_any_call():
    # ScannerDrilldownVerdictLabel (2026-12-26): the drill-down's composite is a number in one
    # neutral colour; no engine verdict word and no score-band colour beside the row's call.
    src = _page_src()
    assert "f\"{_comp_sc:.1f}/100</span>\"" in src
    assert "_comp_lbl" not in src
    assert '"comp_label"' not in src
    assert "_comp_clr" not in src


def test_the_evidence_table_names_the_analyst_column_consensus():
    src = _page_src()
    assert '"Analyst consensus": (' in src
    assert '"Analyst":' not in src
    assert 'subset=["Analyst"' not in src


def _guide_text():
    start = _APP.index('elif page == "📖 User Guide":')
    return _APP[start:]


def test_the_user_guide_scanner_sentences():
    g = _guide_text()
    assert 'a Market Scanner row holds the buy until the date is confirmed.' in g
    assert 'a Market Scanner row says "No buy until' not in g
    assert 'a Market Scanner Top 5 card with a call say so' in g
    assert 'a Market Scanner row with a call say so' not in g
    # the age limit is the constant, not a typed number
    assert "{RELAY_MIN} minutes" in g
    assert '.replace("{RELAY_MIN}", str(RELAY_BUNDLE_MAX_AGE_SEC // 60))' in g
    assert "in the last 30 minutes" not in g
    # one name for the page that states the call
    line = next(l for l in g.splitlines() if "Today's call is the same call" in l)
    assert "🏠 Research a Stock" in line and "🔍 Research a Stock" not in line


# ═══════════ C3c-4: `call_decided`, the one test before anything is shown beside a call ═══════
def _rv(decision, **over):
    """The real `buy_decision.research_view` with the plain arguments a row needs."""
    kw = dict(ticker=TICKER, act_note={}, sells_checked=True, reduce_call=False,
              tone_state=None, home_state=None, trend_state=None, built_at=None,
              budget=None, stop_breached=False, size=None, today=TODAY)
    kw.update(over)
    return bd.research_view(decision, **kw)


# Every badge `research_view` can return, each in exactly one list: a new badge that is in
# neither fails `test_every_research_view_badge_is_classified`, so it can't silently default.
_DECIDED_BADGES = frozenset({
    "Act Today sells", "No add today", "Not an add today", "Add today", "Add paused",
    "Not a buy", "Buy today", "Not an entry today", "Not a buy today",
    # BuyWindowSplit Part 2 C4b: the session hold's badges (`page_sizing.session_hold`) state the
    # app's decision (no buy is sized outside the session)
    "Before the open", "Market closed",
})
_NOT_DECIDED_BADGES = frozenset({"No decision", "No add decision"})


def _view_badges():
    """Every first argument of `_view(` in buy_decision.py and buy_size.py (the views
    `research_view` returns via `return gate`), resolved to its string values."""
    out = set()
    for fname in ("buy_decision.py", "buy_size.py"):
        out |= _view_badges_in(ROOT / "stock_analyzer" / fname)
    return out


def _view_badges_in(path):
    tree = shared_tree(path)
    add_badges = {}
    mod_env = {}                    # module-level `NAME = "string"` constants (e.g. `_BADGE_NO`)
    for n in tree.body:
        if (isinstance(n, ast.Assign) and len(n.targets) == 1
                and isinstance(n.targets[0], ast.Name)):
            if n.targets[0].id == "_ADD_BADGES":
                add_badges = ast.literal_eval(n.value)
            elif isinstance(n.value, ast.Constant) and isinstance(n.value.value, str):
                mod_env[n.targets[0].id] = {n.value.value}

    def consts(node, env):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return {node.value}
        if isinstance(node, ast.IfExp):
            return consts(node.body, env) | consts(node.orelse, env)
        if isinstance(node, ast.Name) and node.id in env:
            return env[node.id]
        if (isinstance(node, ast.Call) and ast.unparse(node.func) == "_ADD_BADGES.get"
                and len(node.args) == 2 and add_badges):
            return set(add_badges.values()) | consts(node.args[1], env)
        raise AssertionError(f"unrecognised badge expression in {path.name}: "
                             f"{ast.unparse(node)}")

    out = set()
    for fn in [f for f in ast.walk(tree) if isinstance(f, ast.FunctionDef)]:
        env = dict(mod_env)
        for st in ast.walk(fn):       # names assigned a badge string in this function
            if (isinstance(st, ast.Assign) and len(st.targets) == 1
                    and isinstance(st.targets[0], ast.Name)
                    and st.targets[0].id in ("badge", "unsure")):
                env[st.targets[0].id] = consts(st.value, env)
        for c in ast.walk(fn):
            if (isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
                    and c.func.id == "_view" and fn.name != "_view"):
                out |= consts(c.args[0], env)
    return out


def test_the_badge_collector_is_not_vacuous():
    found = _view_badges()
    assert {"Buy today", "No decision", "No add decision", "Add paused"} <= found
    # buy_size.py's views (reached by `return gate`) are scanned too, `_BADGE_NO` resolved
    sz = _view_badges_in(ROOT / "stock_analyzer" / "buy_size.py")
    assert {"Not a buy today", "No decision"} <= sz


def test_every_research_view_badge_is_classified_exactly_once():
    assert _DECIDED_BADGES.isdisjoint(_NOT_DECIDED_BADGES)
    found = _view_badges()
    assert found == _DECIDED_BADGES | _NOT_DECIDED_BADGES, (
        f"unclassified: {sorted(found - _DECIDED_BADGES - _NOT_DECIDED_BADGES)}; "
        f"gone: {sorted((_DECIDED_BADGES | _NOT_DECIDED_BADGES) - found)}")


def test_the_no_decision_set_is_exactly_the_not_decided_badges():
    assert bcr.NO_DECISION_CALLS == _NOT_DECIDED_BADGES
    assert bcr.NOT_ANALYSED_CALL in bcr.NO_DECISION_CALLS


@pytest.mark.parametrize("badge", sorted(_NOT_DECIDED_BADGES))
def test_call_decided_is_false_for_each_not_decided_badge(badge):
    view = {"badge": badge, "tone": "grey", "title": f"{badge} — x", "body": "",
            "source": None, "caption": None}
    assert bcr.call_decided(bcr.row_call(view)) is False


@pytest.mark.parametrize("badge", sorted(_DECIDED_BADGES))
@pytest.mark.parametrize("tone", ["green", "amber", "grey", "red"])
def test_call_decided_is_true_for_each_decided_badge_whatever_its_tone(badge, tone):
    view = {"badge": badge, "tone": tone, "title": f"{badge} — x", "body": "",
            "source": None, "caption": None}
    assert bcr.call_decided(bcr.row_call(view)) is True


@pytest.mark.parametrize("row", [
    None, {}, "x", 5, [], {"call": None}, {"call": ""}, {"call": 7}, {"call": ["Buy today"]},
    {"call": "No decision"}, {"call": "No add decision"},
])
def test_call_decided_is_false_for_a_missing_or_malformed_row(row):
    assert bcr.call_decided(row) is False


def test_call_decided_never_raises_on_a_hostile_dict():
    class Boom(dict):
        def get(self, *a, **k):
            raise RuntimeError("boom")
    assert bcr.call_decided(Boom(call="Buy today")) is False


def test_call_decided_is_false_for_the_not_analysed_crash_and_age_rows():
    assert bcr.call_decided(bcr.row_call(None)) is False
    assert bcr.call_decided(bcr.crash_row()) is False
    assert bcr.row_call(None)["call"] == bcr.NOT_ANALYSED_CALL
    assert bcr.call_decided(bcr.age_row(TICKER, {"fetched_at": NOW.replace(hour=8)}, NOW)) is False
    assert bcr.call_decided(bcr.age_row(TICKER, {}, NOW)) is False


@pytest.mark.parametrize("over", [
    {"holdings_unknown": True}, {"unpriced": True}, {"decide_crashed": True},
    {"holdings_unknown": True, "unpriced": True},
])
@pytest.mark.parametrize("held", [False, True])
def test_a_decision_dict_that_renders_no_decision_is_not_a_decided_call(over, held):
    # a decision dict exists, yet the row says "No decision": `decision is not None` was wrong
    d = _not_held_decision()
    d.update(over, held=held)
    row = bcr.row_call(_rv(d))
    assert row["call"] == "No decision"
    assert bcr.call_decided(row) is False


def test_a_withheld_verdict_is_not_decided_for_a_held_or_not_held_name():
    assert bcr.call_decided(bcr.row_call(_rv({"basis": "withheld", "held": False}))) is False
    row = bcr.row_call(_rv({"basis": "withheld", "held": True}))
    assert row["call"] == "No add decision" and bcr.call_decided(row) is False


def test_a_budget_that_could_not_be_checked_is_not_decided_for_a_held_add():
    # a held add with an unreadable budget reads "No add decision"
    out = bcr.compose(TICKER, _bundle(), book=_held_book(group_read=CLEAR_READ), run=_run(),
                      price_check=_pc_states()["AGREE"], size_for=lambda d: SIZE_OK,
                      view_inputs_for=_vi_for, budget=None, today=TODAY, now_et=NOW, epoch=EPOCH)
    row = bcr.row_call(out["view"])
    assert row["call"] == "No add decision" and bcr.call_decided(row) is False


def test_call_decided_is_true_for_the_real_decided_scanner_rows():
    row, _ = _compose_row_unchecked()
    assert row["call"] == "Buy today" and bcr.call_decided(row) is True
    row, _ = _row(_bundle(), _book(group_read=CLEAR_READ), _run(trend=HOLD_S))
    assert row["call"] == "Not an entry today" and bcr.call_decided(row) is True
    row, _ = _row(_bundle("Hold"), _book(group_read=CLEAR_READ))
    assert row["call"] == "Not a buy" and bcr.call_decided(row) is True
    row, _ = _row(_bundle(), _held_book(group_read=CLEAR_READ), budget=_BUDGET_TODAY)
    assert row["call"] == "Add today" and bcr.call_decided(row) is True


# ═══════════ C3c-4 follow-up: a held add row keeps Grow Today's reason (the body) ═════════════
def test_body_calls_is_buy_today_and_the_add_badges():
    assert bcr.BODY_CALLS == {"Buy today"} | set(bd._ADD_BADGES.values())
    assert set(bd._ADD_BADGES.values()) == {"Add today", "Add paused", "No add today"}
    # every member is a badge `research_view` really returns, and every one is a decided call
    assert bcr.BODY_CALLS <= _view_badges()
    assert bcr.BODY_CALLS <= _DECIDED_BADGES
    assert bcr.BODY_CALLS.isdisjoint(bcr.NO_DECISION_CALLS)
    # the badges that keep the title only
    for badge in ("Not a buy", "Not an entry today", "Not an add today", "Act Today sells",
                  "Not a buy today", "No decision", "No add decision"):
        assert badge not in bcr.BODY_CALLS, badge


def _held_view(state, reason="Grow Today's reason R", **over):
    d = _not_held_decision()
    d.update(held=True, held_add={"state": state, "reason": reason, "item": {"score": 71}})
    return _rv(d, budget=_BUDGET_TODAY, **over)


@pytest.mark.parametrize("state,badge,title", [
    ("not_called", "No add today", "➕ No add call today"),
    ("paused", "Add paused", "➕ Add — paused in Grow Today today"),
])
def test_a_held_add_row_carries_grow_todays_reason_in_why(state, badge, title):
    view = _held_view(state)
    assert view["badge"] == badge and view["title"] == title
    row = bcr.row_call(view)
    assert row["call"] == badge
    assert row["why"] == f"{title}. Grow Today's reason R"
    assert bcr.call_decided(row) is True


def test_a_held_add_row_with_a_called_add_points_at_the_grow_card_on_home():
    view = _held_view("add")
    assert view["badge"] == "Add today" and view["body"] == bd._ADD_SIZE_TEXT
    row = bcr.row_call(view)
    # a table row sits above no Grow Today card: "card below" reads "card on Home"
    assert row["why"] == f"{view['title']}. {bd._HOLD_ADD_SIZE_TEXT}" and row["cell"] == "🟢 Add today"
    assert "below" not in row["why"]
    assert bcr.call_decided(row) is True


def test_a_held_add_row_keeps_the_caption_after_the_body():
    view = _held_view("not_called", sells_checked=False)
    assert view["caption"]
    assert bcr.row_call(view)["why"] == (
        f"{view['title']}. Grow Today's reason R {view['caption']}")


def test_a_held_add_with_no_reason_is_the_title_only():
    view = _held_view("not_called", reason="")
    assert view["body"] == ""
    assert bcr.row_call(view)["why"] == "➕ No add call today"


def test_not_an_add_today_is_title_only_like_not_an_entry_today_and_stays_decided():
    d = _not_held_decision()
    d.update(held=True, trend_held=True, entry_checked=True, offer_size=False,
             hold={"check": "trend", "reason": "R", "clears_when": "X"}, holds=[])
    view = _rv(d)
    assert view["badge"] == "Not an add today" and view["body"]
    row = bcr.row_call(view)
    assert row["why"] == view["title"]      # the binding reason is in the title
    assert bcr.call_decided(row) is True


def test_not_a_buy_and_not_an_entry_today_rows_are_unchanged_title_only():
    nb = _rv(_not_held_decision(_bundle("Hold")))
    assert nb["badge"] == "Not a buy" and nb["body"] == ""
    assert bcr.row_call(nb)["why"] == nb["title"]
    d = _not_held_decision()
    d.update(offer_size=False, entry_checked=True,
             hold={"check": "trend", "reason": "R", "clears_when": "X"}, holds=[])
    ne = _rv(d)
    assert ne["badge"] == "Not an entry today" and ne["body"]
    assert bcr.row_call(ne)["why"] == ne["title"]
    # a caption still follows the title alone
    assert bcr.row_call({**ne, "caption": "Cap"})["why"] == f"{ne['title']} Cap"


@pytest.mark.parametrize("badge", ["Act Today sells", "No decision", "No add decision",
                                   "Not a buy today"])
def test_the_other_badges_never_append_a_body(badge):
    view = {"badge": badge, "tone": "grey", "title": "T", "body": "B", "caption": None}
    assert bcr.row_call(view)["why"] == "T"


def test_a_title_ending_in_a_full_stop_or_colon_joins_the_body_with_one_space():
    for end in (".", ":"):
        view = {"badge": "Add paused", "tone": "amber", "title": f"Title{end}", "body": "Body",
                "caption": None}
        assert bcr.row_call(view)["why"] == f"Title{end} Body"
    view = {"badge": "Add paused", "tone": "amber", "title": "Title", "body": "Body"}
    assert bcr.row_call(view)["why"] == "Title. Body"
    assert ".." not in bcr.row_call({**view, "title": "Title."})["why"]


def test_an_unhashable_badge_does_not_crash_the_body_test():
    view = {"badge": ["x"], "tone": "grey", "title": "T", "body": "B"}
    assert bcr.row_call(view)["why"] == "T"


# ═══════════ C3c-4 review fixes: the unavailable add call, a capitalised body ═════════════════
def _unknown_view(reason):
    d = _not_held_decision()
    d.update(held=True, held_add={"state": "unknown", "reason": reason, "item": None})
    return _rv(d, budget=_BUDGET_TODAY)


def test_the_add_unavailable_title_is_read_from_sizing_path_not_typed():
    from stock_analyzer import sizing_path as sp
    assert bcr.ADD_UNAVAILABLE_TITLE == sp.add_call_box(None)["title"]
    assert bcr.ADD_UNAVAILABLE_TITLE and "No add decision" not in bcr.BODY_CALLS


@pytest.mark.parametrize("reason", [
    "Grow Today's add call is from 09:40 ET, more than 30 minutes old — use 🔄 Refresh "
    "Signals on 🏠 Home to rebuild it.",
    "No decision on AAA: its sale couldn't be read after your last trade; open 🏠 Home.",
    "Grow Today's add call for today isn't available — open 🏠 Home to build it.",
])
def test_an_unavailable_add_call_row_states_its_reason_and_is_not_decided(reason):
    view = _unknown_view(reason)
    assert view["badge"] == "No add decision" and view["title"] == bcr.ADD_UNAVAILABLE_TITLE
    assert view["body"] == reason
    row = bcr.row_call(view)
    assert row["call"] == "No add decision"
    assert row["why"] == f"{view['title']}. {reason}"
    assert bcr.call_decided(row) is False


def test_an_unavailable_add_call_with_no_reason_reads_the_unknown_reason():
    view = _unknown_view("")
    assert view["body"]                      # add_call_box falls back to its own reason
    assert bcr.row_call(view)["why"] == f"{view['title']}. {view['body']}"


def test_a_withheld_held_view_stays_title_only_whatever_its_body():
    view = _rv({"basis": "withheld", "held": True})
    assert view["badge"] == "No add decision" and view["body"]
    assert view["title"] != bcr.ADD_UNAVAILABLE_TITLE
    row = bcr.row_call(view)
    assert row["why"] == view["title"] and "Signal line" not in row["why"]
    assert bcr.call_decided(row) is False


def test_a_budget_unread_held_add_view_stays_title_only():
    out = bcr.compose(TICKER, _bundle(), book=_held_book(group_read=CLEAR_READ), run=_run(),
                      price_check=_pc_states()["AGREE"], size_for=lambda d: SIZE_OK,
                      view_inputs_for=_vi_for, budget=None, today=TODAY, now_et=NOW, epoch=EPOCH)
    row = bcr.row_call(out["view"])
    assert row["call"] == "No add decision" and row["why"] == out["view"]["title"]


def test_an_appended_body_starts_with_a_capital_and_only_its_first_letter_changes():
    view = _held_view("paused", reason="earnings in 3d")
    assert view["body"] == "earnings in 3d"
    assert bcr.row_call(view)["why"] == "➕ Add — paused in Grow Today today. Earnings in 3d"
    cases = [("Already Capital", "Already Capital"), ("  spaced out", "Spaced out"),
             ("3 days left", "3 days left"), ("éclair, then x", "Éclair, then x")]
    for body, want in cases:
        v = {"badge": "Add paused", "tone": "amber", "title": "T", "body": body}
        assert bcr.row_call(v)["why"] == f"T. {want}", body
    # a Buy today body is capitalised the same way
    v = {"badge": "Buy today", "tone": "green", "title": "T", "body": "share count: x"}
    assert bcr.row_call(v)["why"] == "T. Share count: x"

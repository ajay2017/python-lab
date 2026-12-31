"""BuyWindowSplit Part 2 C4c: the app.py wiring of C4 (docs/plans/one-buy-window.md).

No test imports app.py, so each wiring decision is pinned by its syntax tree (via
`tests._ast_cache.shared_tree`): ONE sizing entry point (`_budget_downstream_plan` is a thin wrapper
over `page_sizing.plan`), the three callers' keywords, ONE clock per page run, the lazy Watchlist
ready source (reads nothing until asked, writes nothing), the 📋 Watchlist page stating the decision
`watchlist_mirror.card_view` makes, and 📈 Analysis's session line. Behavioural: a held add after the
close reads as the session view through `buy_call_relay.compose`, and D1's two session wordings.
No network, no DB."""
import ast
import datetime
import re
from pathlib import Path

import pytest

from stock_analyzer import buy_call_relay as bcr
from stock_analyzer import buy_decision as bd
from stock_analyzer import page_sizing
from stock_analyzer.market_time import ET
from tests._ast_cache import shared_tree, source_segment
from tests.test_buy_decision import (
    EPOCH, NOW, ROOM, TICKER, TODAY, _decide, _held_book,
)
from tests.test_buy_call_relay import _vi_for, _run

pytestmark = pytest.mark.fast

_ROOT = Path(__file__).resolve().parent.parent
_APP_PATH = _ROOT / "app.py"
_APP = _APP_PATH.read_text(encoding="utf-8")
_TREE = shared_tree(_APP_PATH)
_RELAY_SRC = (_ROOT / "stock_analyzer" / "buy_call_relay.py").read_text(encoding="utf-8")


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
    for k in call.keywords:
        if k.arg == key:
            return k.value
    return None


def _src(node):
    return source_segment(_APP, node) or ""


def _plan_calls():
    return _calls(_TREE, "_budget_downstream_plan")


def _page_node(label):
    for n in ast.walk(_TREE):
        if (isinstance(n, ast.If) and isinstance(n.test, ast.Compare)
                and isinstance(n.test.left, ast.Name) and n.test.left.id == "page"
                and len(n.test.comparators) == 1
                and isinstance(n.test.comparators[0], ast.Constant)
                and n.test.comparators[0].value == label):
            return n
    raise AssertionError(f"no `page == {label!r}` branch")


def _wl_page_src():
    node = _page_node("📋 Watchlist")
    # the elif's own body only (the orelse holds every later page)
    lo = node.body[0].lineno
    hi = node.body[-1].end_lineno
    return "\n".join(_APP.splitlines()[lo - 1:hi])


# ───────────────────────── one sizing entry point (W1) ─────────────────────────
def test_budget_downstream_plan_is_a_thin_wrapper_over_page_sizing_plan_once():
    fn = _top_def("_budget_downstream_plan")
    assert len(_calls(fn, "plan")) == 1
    (c,) = _calls(fn, "plan")
    assert isinstance(c.func, ast.Attribute) and _src(c.func.value) == "page_sizing"
    assert not _calls(fn, "plan_downstream")
    sig = [a.arg for a in fn.args.kwonlyargs]
    # C4g: `seed_bundles` / `seed_trusted` feed the `link_states` callable (tests/test_c4g_app_wiring.py)
    assert sig == ["port_df", "mode", "held", "wl_ready", "now_et", "seed_bundles", "seed_trusted"]
    # the membership read and the lazy ready source reach the plan in analysis mode only
    assert _calls(fn, "watchlist_members")
    assert "MODE_ANALYSIS" in _src(_kw(c, "wl_members")) and "MODE_ANALYSIS" in _src(_kw(c, "wl_ready"))


@pytest.mark.parametrize("token", [
    "plan_downstream(", "need_wl", "wl_cache", "mirror_gt", "needs_watchlist", "wl_plan_cache",
    "_wl_budget_plan_cache", "wl_counted", "independent=True", "_an_budget_goto_wl",
])
def test_app_has_none_of_the_retired_plan_names(token):
    assert token not in _APP


def test_three_callers_with_their_modes_and_keywords():
    calls = _plan_calls()
    assert len(calls) == 3
    modes = sorted(_src(_kw(c, "mode")) for c in calls)
    assert modes == ["page_sizing.MODE_ANALYSIS", "page_sizing.MODE_ANALYSIS",
                     "page_sizing.MODE_WATCHLIST"]
    for c in calls:
        assert _kw(c, "port_df") is not None and _kw(c, "held") is not None
        assert _kw(c, "now_et") is not None
        if "ANALYSIS" in _src(_kw(c, "mode")):
            assert _kw(c, "wl_ready") is not None
        else:
            assert _kw(c, "wl_ready") is None


# ───────────────────────── one clock per page run ─────────────────────────
def test_analysis_passes_one_clock_to_the_plan_and_to_research_view():
    (an,) = [c for c in _plan_calls() if _src(_kw(c, "wl_ready")) == "_watchlist_ready_source()"]
    clock = _src(_kw(an, "now_et"))
    assert re.fullmatch(r"_an_\w+", clock)
    rvs = [c for c in _calls(_TREE, "research_view") if _kw(c, "now_et") is not None
           and _src(_kw(c, "ticker")) == "_t"]
    assert len(rvs) == 1 and _src(_kw(rvs[0], "now_et")) == clock
    # that clock is bound once, to the ET clock
    binds = [n for n in ast.walk(_TREE) if isinstance(n, ast.Assign)
             and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)
             and n.targets[0].id == clock and _src(n.value) == "_now_et()"]
    assert len(binds) == 1


def test_relay_passes_one_clock_to_the_plan_and_to_compose():
    fn = _top_def("_relay_buy_view")
    (plan,) = _calls(fn, "_budget_downstream_plan")
    (comp,) = _calls(fn, "compose")
    assert _src(_kw(plan, "now_et")) == "_rb_now" == _src(_kw(comp, "now_et"))
    binds = [n for n in ast.walk(fn) if isinstance(n, ast.Assign)
             and isinstance(n.targets[0], ast.Name) and n.targets[0].id == "_rb_now"]
    assert len(binds) == 1 and _src(binds[0].value) == "now_et if now_et is not None else _now_et()"
    assert _src(_kw(plan, "held")) == '_rb_bk["held_set"]'
    assert _src(_kw(plan, "wl_ready")) == "_rb_ready"
    assert "wl_ready" in [a.arg for a in fn.args.kwonlyargs]


def test_relay_buy_views_builds_one_ready_source_and_passes_it_to_every_row():
    fn = _top_def("_relay_buy_views")
    assert len(_calls(fn, "_watchlist_ready_source")) == 1
    (row,) = _calls(fn, "_relay_buy_view")
    assert _kw(row, "wl_ready") is not None


def test_buy_call_relay_passes_now_et_to_research_view():
    tree = ast.parse(_RELAY_SRC)
    rvs = _calls(tree, "research_view")
    assert len(rvs) == 1
    assert ast.get_source_segment(_RELAY_SRC, _kw(rvs[0], "now_et")) == "now_et"


# ───────────────────────── the lazy ready source ─────────────────────────
def test_ready_source_is_lazy_6mo_and_never_writes_or_renders():
    fn = _top_def("_watchlist_ready_source")
    inner = [n for n in fn.body if isinstance(n, ast.FunctionDef)]
    assert len(inner) == 1
    # the inputs build sits only inside the inner function, never at build time
    outer_calls = [c for n in fn.body if not isinstance(n, ast.FunctionDef)
                   for c in ast.walk(n) if isinstance(c, ast.Call)]
    assert not [c for c in outer_calls if _name(c) == "_watchlist_card_inputs"]
    assert len(_calls(inner[0], "_watchlist_card_inputs")) == 1
    loads = _calls(fn, "_parallel_load_all")
    assert len(loads) == 1 and _src(_kw(loads[0], "period")) == '"6mo"'
    # reads only: no session_state assignment, no st.* render, no rec-log / ledger write
    for n in ast.walk(fn):
        if isinstance(n, (ast.Assign, ast.AugAssign)):
            for t in (n.targets if isinstance(n, ast.Assign) else [n.target]):
                # only the closure's own local dicts may take a subscript write
                if isinstance(t, ast.Subscript):
                    assert isinstance(t.value, ast.Name) and t.value.id in ("_memo", "_state"), _src(t)
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
            assert n.value.id != "st"
    for banned in ("save_recommendations", "save_gate_suppressions", "session_state"):
        assert banned not in _src(fn)
    # an answer is True / False / None from the card's action
    assert 'ENTER_NOW' in _src(fn)


def test_ready_source_is_defined_after_the_card_helpers():
    names = [n.name for n in _TREE.body if isinstance(n, ast.FunctionDef)]
    assert (names.index("_watchlist_card_inputs") < names.index("_watchlist_card_for")
            < names.index("_watchlist_ready_source"))


# ───────────────────────── 📋 Watchlist page ─────────────────────────
@pytest.mark.parametrize("gone", [
    "Use the position sizing panel above to set share count.",
    'delta="Actionable"',
    "Cleared Grow Today's checks today",
    "Share counts below are withheld",
    "are actionable again",
    "it's actionable again",
    "🎯 Actionable",
    "✅ Enter Now",
    "Grow Today + this page",
    '"deterioration_warning": _wl_ct["deterioration_warning"]',     # D1 C6: the caption is retired
    'st.caption(_wr["deterioration_warning"])',
])
def test_watchlist_page_no_longer_says(gone):
    assert gone not in _wl_page_src()


@pytest.mark.parametrize("present", [
    '"✅ Buy now"', "No Watchlist sizes: ", "sizes_label(", "🎯 Ready or near",
    "Grow Today + its 📋 Watchlist block", "back at or near their entry",
    "back at or near its entry", "watchlist_release_offered(", "card_text(",
    '"institutional_lens": _wl_ct["institutional_lens"]',   # WatchlistLensBesideHold app leg
    '"detail": _wl_ct["detail"]',   # WatchlistActionBoxNotDecision: the box body is card_text's detail
])
def test_watchlist_page_says(present):
    assert present in _wl_page_src()


def test_analysis_list_label_is_the_same_block_wording_always():
    an = _src(_page_node("📈 Analysis"))
    assert 'list_label="Grow Today + its 📋 Watchlist block"' in an
    assert "Grow Today + 📋 Watchlist" not in an


def test_log_buy_sits_under_an_if_that_tests_the_view_kind():
    page = _page_node("📋 Watchlist")
    parents = {}
    for p in ast.walk(page):
        for ch in ast.iter_child_nodes(p):
            parents[ch] = p
    btns = [c for c in _calls(page, "_render_trade_button")
            if _src(_kw(c, "trigger")) == '"WATCHLIST_ENTRY"']
    assert len(btns) == 1
    n, tests = btns[0], []
    while n in parents:
        n = parents[n]
        if isinstance(n, ast.If):
            tests.append(_src(n.test))
    assert any("KIND_BUY" in t and "_wl_view_k" in t for t in tests), tests
    assert _src(_kw(btns[0], "shares")) == '_wl_ps["shares"] if _wl_ps else None'


def test_wl_ps_is_never_assigned_from_position_sizing():
    page = _page_node("📋 Watchlist")
    for n in ast.walk(page):
        if isinstance(n, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "_wl_ps" for t in n.targets):
            assert not _calls(n.value, "position_sizing")
            assert "_wl_view_k" in _src(n.value) and "KIND_BUY" in _src(n.value)
    f255 = [n for n in ast.walk(page) if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "_wl_ps_f255" for t in n.targets)]
    assert any(_calls(n.value, "position_sizing") for n in f255)


def test_the_plan_is_computed_before_the_kpi_strip_and_the_rec_log():
    page = _page_node("📋 Watchlist")
    (plan,) = _calls(page, "_budget_downstream_plan")
    metric = [c for c in _calls(page, "metric")
              if c.args and isinstance(c.args[0], ast.Constant) and c.args[0].value == "✅ Buy now"]
    (rec_log,) = _calls(page, "build_enter_now_rows")
    assert len(metric) == 1
    assert plan.lineno < metric[0].lineno
    assert plan.lineno < rec_log.lineno
    # the held-today publish precedes the plan (the plan's own block follows it)
    held_pub = [n for n in ast.walk(page) if isinstance(n, ast.Assign)
                and "_wl_held_cache" in _src(n) and "watchlist_held_cache" in _src(n)]
    assert held_pub and held_pub[0].lineno < plan.lineno
    assert _src(_kw(plan, "now_et")) == "_wl_now"


def test_no_share_view_reads_the_asks_own_reason_and_net_capital():
    page = _page_node("📋 Watchlist")
    (nsv,) = _calls(page, "no_share_view")
    assert _src(nsv.args[1]) == "_cv_reason"
    assert _src(_kw(nsv, "net_capital")) == "_f255_wl_net_cap"
    reason = [n for n in ast.walk(page) if isinstance(n, ast.Assign)
              and any(isinstance(t, ast.Name) and t.id == "_cv_reason" for t in n.targets)]
    srcs = " ".join(_src(n.value) for n in reason)
    assert "net_capital=_f255_wl_net_cap" in srcs and "_f255_wl_pv" in srcs


def test_the_card_badge_is_the_views_badge():
    assert '_a_label = _wl_view_k["badge"]' in _wl_page_src()


def test_release_button_is_not_inside_the_sized_branch():
    page = _page_node("📋 Watchlist")
    for n in ast.walk(page):
        if isinstance(n, ast.If) and _src(n.test) == "_wl_ps":
            assert "watchlist_release_offered" not in "\n".join(_src(b) for b in n.body)
    assert "watchlist_release_offered" in _src(page)


# ───────────────────────── 📈 Analysis ─────────────────────────
def test_analysis_states_the_session_line_before_share_counts_are_withheld():
    src = _src(_page_node("📈 Analysis"))
    a = src.index("page_sizing.SESSION_HELD")
    b = src.index("Share counts are withheld")
    assert a < b
    assert "_an_budget_goto_wl" not in src and "Open Watchlist" not in src


# ───────────────────────── behavioural: a held add after the close ─────────────────────────
_AFTER = datetime.datetime(2026, 12, 21, 16, 30, tzinfo=ET)


def _held_compose(monkeypatch, now_et):
    dec = _decide(book=_held_book())
    assert dec["held"] is True and dec["held_add"]["state"] == "add"
    monkeypatch.setattr(bd, "decide", lambda **k: dec)
    return bcr.compose(
        TICKER, {"rec": {}}, book=_held_book_for_compose(), run=_run(), price_check=None,
        size_for=lambda d: None, view_inputs_for=_vi_for, budget=ROOM, today=TODAY,
        now_et=now_et, epoch=EPOCH)


def _held_book_for_compose():
    from tests.test_buy_call_relay import CLEAR_READ
    return _held_book(group_read=CLEAR_READ)


def test_a_held_add_after_the_close_reads_the_session_never_add_today(monkeypatch):
    out = _held_compose(monkeypatch, _AFTER)
    v = out["view"]
    assert v["by"] == "session"
    assert v["badge"] == "Market closed"
    assert v["badge"] != "Add today"
    assert "after today's 4:00 PM ET close" in v["title"]


def test_the_same_held_add_inside_the_session_is_not_the_session_view(monkeypatch):
    out = _held_compose(monkeypatch, NOW)
    assert out["view"]["by"] != "session"


# ───────────────────────── D1: the session wording promises nothing ─────────────────────────
def _hold(y, m, d, hh, mm):
    return page_sizing.session_hold(datetime.datetime(y, m, d, hh, mm, tzinfo=ET))


def test_after_close_line_has_no_decides_it_promise():
    h = _hold(2026, 12, 21, 16, 30)
    assert h["line"] == "No buy is sized after today's 4:00 PM ET close."
    assert h["title"] == "Market closed — No buy is sized after today's 4:00 PM ET close."


def test_half_day_after_the_early_close_states_the_one_oclock_close():
    assert _hold(2026, 11, 27, 13, 30)["line"] == "No buy is sized after today's 1:00 PM ET close."


@pytest.mark.parametrize("args", [(2026, 12, 25, 12, 0), (2026, 12, 26, 12, 0)])
def test_closed_day_names_the_next_session_without_a_promise(args):
    # Fri 12-25 is a holiday, Sat 12-26 a weekend: both reach Mon Dec 28
    assert _hold(*args)["line"] == (
        "No buy is sized today: the market is closed (next session Mon Dec 28).")


def test_session_hold_wording_never_says_decides_it():
    for args in [(2026, 12, 21, 16, 30), (2026, 11, 27, 13, 30), (2026, 12, 25, 12, 0),
                 (2026, 12, 21, 8, 0)]:
        assert "decides it" not in _hold(*args)["line"]


# ── C4c review round 1 (Opus FIX-FIRST B2, N3, N4, N6) ─────────────────────────────────────────────
def test_relay_views_hand_one_page_clock_to_every_row():
    fn = _top_def("_relay_buy_views")
    binds = [n for n in ast.walk(fn) if isinstance(n, ast.Assign)
             and isinstance(n.targets[0], ast.Name) and n.targets[0].id == "_rbv_now"]
    assert len(binds) == 1 and _src(binds[0].value) == "_now_et()"
    (row,) = _calls(fn, "_relay_buy_view")
    assert _src(_kw(row, "now_et")) == "_rbv_now"


def test_watchlist_unknown_line_speaks_only_when_no_card_is_a_buy():
    # B2: a Home-mirrored buy survives an unknown page budget; the page line must not sit beside it
    hits = [n for n in ast.walk(_TREE) if isinstance(n, ast.If)
            and "No Watchlist sizes: " in _src(n)
            and '_wl_bplan["state"] == "unknown"' in _src(n.test)]
    assert hits, "the unknown-state page line moved"
    assert all("_wl_n_buy == 0" in _src(n.test) for n in hits)


def test_a_ready_card_with_no_view_of_its_own_fails_closed_to_grey():
    # N4: never the green "Ready to Enter" badge without a decision view
    assigns = [n for n in ast.walk(_TREE) if isinstance(n, ast.Assign)
               and isinstance(n.targets[0], ast.Name) and n.targets[0].id == "_wl_view_k"]
    assert len(assigns) == 1
    assert "watchlist_mirror.card_view(None)" in _src(assigns[0].value)


def test_watchlist_banner_reads_the_page_clock():
    # N6: the banner's after-close leg reads the same instant as the plan
    calls = [c for c in _calls(_TREE, "watchlist_banner") if _kw(c, "after_close") is not None]
    assert calls and all("_wl_now" in _src(_kw(c, "after_close")) for c in calls)


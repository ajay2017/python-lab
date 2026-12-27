"""A8 C2-3 (c:/tmp/a8_handoff/c2_3_spec.md): the 📄 Full report popup on 🏠 Research a Stock.

app.py is render-only wiring over `research_report.build_core` / `build_evidence` and
`research_report_html`. No test imports app.py, so every end of the wiring is pinned from its parsed tree
(`tests._ast_cache.shared_tree`, read-only):

* `_report_dialog` is a module-level `st.dialog`, defined before the Research box, called under the
  "📄 Full report ↗" button with the box's own `_qr_t` / `_qr_raw` / `_qr_rl`;
* it never reads the book or the decision a second time (no `_relay_buy_view(s)`, no `load_all`);
* the strict journal read, the fail-closed mask, the un-masked download, the `_pending_page` route and the
  DB-first Watchlist add;
* `_relay_buy_view` hands back the cross-check and clock it read; one budget cache read for the size and
  the report's budget row;
* `_report_bars_ok` / `_report_bars` (the move table's two single-symbol frames);
* `coord_freshness.SURFACE_KEYS["rp"]`; the quick_research "Analyst target" bullet is gone.

No network, no DB.
"""
import ast
from pathlib import Path

import pytest

from stock_analyzer import coord_freshness as cf
from stock_analyzer import quick_research as qr
from stock_analyzer import stale_withhold as sw
from tests._ast_cache import shared_tree
from tests.test_quick_research import _base_data

pytestmark = pytest.mark.fast

_ROOT = Path(__file__).resolve().parent.parent
_TREE = shared_tree(_ROOT / "app.py")


def _fn(name):
    hits = [n for n in _TREE.body if isinstance(n, ast.FunctionDef) and n.name == name]
    assert len(hits) == 1, name
    return hits[0]


def _calls(node):
    return [n for n in ast.walk(node) if isinstance(n, ast.Call)]


def _name_of(call):
    f = call.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        return f.attr
    return None


def _dotted(node):
    return ast.unparse(node)


def _kw(call, name):
    for k in call.keywords:
        if k.arg == name:
            return k.value
    return None


def _is_str(node, value):
    return isinstance(node, ast.Constant) and node.value == value


def _is_budget_read(node):
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == "_get_or_offline" and len(node.args) == 2
            and _dotted(node.args[0]) == "st.session_state"
            and _is_str(node.args[1], "_new_position_budget_cache"))


# ── 1. the dialog ───────────────────────────────────────────────────────────────────────────
def test_1_the_dialog_is_a_module_level_st_dialog_defined_before_the_research_box():
    fn = _fn("_report_dialog")
    assert [a.arg for a in fn.args.args] == ["t", "raw", "rl"]
    decos = [d for d in fn.decorator_list if isinstance(d, ast.Call)
             and _dotted(d.func) == "st.dialog"]
    assert len(decos) == 1
    assert _is_str(decos[0].args[0], "📄 Full report")
    assert _is_str(_kw(decos[0], "width"), "large")
    sites = [c for c in _calls(_TREE)
             if isinstance(c.func, ast.Name) and c.func.id == "_report_dialog"]
    assert len(sites) == 1
    assert fn.lineno < sites[0].lineno


# ── 2. the Research box ─────────────────────────────────────────────────────────────────────
def test_2_the_research_box_opens_the_dialog_under_its_own_button():
    ifs = [n for n in ast.walk(_TREE) if isinstance(n, ast.If)
           and isinstance(n.test, ast.Call) and _dotted(n.test.func) == "st.button"
           and n.test.args and _is_str(n.test.args[0], "📄 Full report ↗")]
    assert len(ifs) == 1
    assert _is_str(_kw(ifs[0].test, "key"), "_qr_report_btn")
    body_calls = [c for s in ifs[0].body for c in _calls(s)
                  if isinstance(c.func, ast.Name) and c.func.id == "_report_dialog"]
    assert len(body_calls) == 1
    assert [_dotted(a) for a in body_calls[0].args] == ["_qr_t", "_qr_raw", "_qr_rl"]
    assert not body_calls[0].keywords


# ── 3. one decision: the box's ──────────────────────────────────────────────────────────────
def test_3_the_dialog_never_reads_the_decision_or_the_book_again():
    names = {_name_of(c) for c in _calls(_fn("_report_dialog"))}
    assert not names & {"_relay_buy_view", "_relay_buy_views", "load_all", "_buy_book_inputs"}
    # no second group-cap read: the display-only group line reads the decision's own `group_read`
    cache_reads = [c for c in _calls(_fn("_report_dialog")) if _name_of(c) == "_get_or_offline"
                   and len(c.args) == 2 and _is_str(c.args[1], "_group_cap_cache")]
    assert not cache_reads


def test_3b_the_group_line_is_computed_only_for_a_name_not_held_from_the_decisions_group_read():
    fn = _fn("_report_dialog")
    dec = [c for c in _calls(fn) if _name_of(c) == "decide_for"]
    assert len(dec) == 1
    assert _dotted(dec[0].args[0]) == "_rp_book['group_read']"
    guards = [n for n in ast.walk(fn) if isinstance(n, ast.If)
              and any(c is dec[0] for c in ast.walk(n))]
    assert guards and _dotted(guards[-1].test) == "_rp_held is False"


def test_3c_the_home_row_read_has_the_same_shape_as_analysis():
    fn = _fn("_report_dialog")
    ar = [c for c in _calls(fn) if _name_of(c) == "analysis_read"]
    assert len(ar) == 1
    assert _dotted(ar[0].args[0]) == "_verified_act_today_read()"
    assert _dotted(ar[0].args[1]) == "_rp_rc_raw"
    assert _dotted(_kw(ar[0], "frame_current")) == "_frame_current()"
    assert _dotted(_kw(ar[0], "held")) == "bool(_rp_held)"
    assert _dotted(_kw(ar[0], "decision")) == "_rp_dec"
    # `_reduce_calls` is read only when its coordination state is "ready" (the Analysis read)
    src = ast.unparse(fn)
    assert ("_rp_rc_raw = _get_or_offline(st.session_state, '_reduce_calls') "
            "if _coord_cache_state('_reduce_calls') == 'ready' else None") in src


# ── 4. the dialog's reads and writes ────────────────────────────────────────────────────────
def test_4_the_dialog_reads_the_strict_journal_the_privacy_state_and_the_home_row_only_from_home_inputs():
    fn = _fn("_report_dialog")
    calls = _calls(fn)
    # trades_df= is the strict read
    ev = [c for c in calls if _name_of(c) == "build_evidence"]
    assert len(ev) == 1
    tv = _kw(ev[0], "trades_df")
    assert tv is not None
    # either the call itself or the local it is bound to, which is bound to the strict read
    strict = [c for c in calls if _name_of(c) == "_budget_strict_trades"]
    assert len(strict) == 1
    bound = {t.id for a in ast.walk(fn) if isinstance(a, ast.Assign) and a.value is strict[0]
             for t in a.targets if isinstance(t, ast.Name)}
    assert (isinstance(tv, ast.Call) and _name_of(tv) == "_budget_strict_trades") or \
        (isinstance(tv, ast.Name) and tv.id in bound)
    # the mask reads Hide values and fails closed to masked
    gets = [c for c in calls if _dotted(c.func) == "st.session_state.get"
            and c.args and _is_str(c.args[0], "_privacy")]
    assert len(gets) == 1 and len(gets[0].args) == 2 and gets[0].args[1].value is True
    rb = [c for c in calls if _name_of(c) == "render_body"]
    assert len(rb) == 1 and isinstance(_kw(rb[0], "mask"), ast.Name)
    # the download is never tied to a rerun, and its document is rendered unmasked (no mask= at all)
    dl = [c for c in calls if _name_of(c) == "download_button"]
    assert len(dl) == 1 and _is_str(_kw(dl[0], "on_click"), "ignore")
    rd = [c for c in calls if _name_of(c) == "render_document"]
    assert len(rd) == 1 and _kw(rd[0], "mask") is None
    # the page banner, suffix "rp"
    ban = [c for c in calls if _name_of(c) == "_render_portfolio_stale_banner"]
    assert len(ban) == 1 and _is_str(_kw(ban[0], "key_suffix"), "rp")
    # home_row comes from home_inputs and from nowhere else
    assert len([c for c in calls if _name_of(c) == "home_inputs"]) == 1
    for c in calls:
        hr = _kw(c, "home_row")
        if hr is not None:
            assert _dotted(hr) == "_rp_home['home_row']"
    assert len([c for c in calls if _kw(c, "home_row") is not None]) == 2
    # the cross-check, the clock and the group read are the decision's own
    for n in ("rl['price_check']", "rl['now_et']", "rl['book']"):
        assert n in ast.unparse(fn), n


def test_4b_the_dialog_never_assigns_nav_page():
    fn = _fn("_report_dialog")
    for n in ast.walk(fn):
        if isinstance(n, (ast.Assign, ast.AugAssign)):
            for t in (n.targets if isinstance(n, ast.Assign) else [n.target]):
                if isinstance(t, ast.Subscript) and _dotted(t.value) == "st.session_state":
                    assert not _is_str(t.slice, "nav_page")
    assigned = {t.slice.value for n in ast.walk(fn) if isinstance(n, ast.Assign)
                for t in n.targets if isinstance(t, ast.Subscript)
                and _dotted(t.value) == "st.session_state" and isinstance(t.slice, ast.Constant)}
    assert assigned == {"_pending_page", "_analysis_ticker", "_nav_origin"}


def test_4c_the_dialog_renders_the_renderers_output_with_st_html_and_no_dynamic_unsafe_html():
    fn = _fn("_report_dialog")
    assert not [k for c in _calls(fn) for k in c.keywords if k.arg == "unsafe_allow_html"]
    html = [c for c in _calls(fn) if _dotted(c.func) == "st.html"]
    assert len(html) == 1 and _name_of(html[0].args[0]) == "render_body"
    assert _is_str(_kw(html[0].args[0], "chart_html"), None) or \
        (isinstance(_kw(html[0].args[0], "chart_html"), ast.Constant)
         and _kw(html[0].args[0], "chart_html").value is None)


# ── 5. the Watchlist add ────────────────────────────────────────────────────────────────────
def test_5_the_watchlist_add_saves_first_appends_only_on_success_and_respects_read_only():
    fn = _fn("_report_dialog")
    btns = [n for n in ast.walk(fn) if isinstance(n, ast.If) and isinstance(n.test, ast.Call)
            and _dotted(n.test.func) == "st.button" and _is_str(_kw(n.test, "key"), "_rp_wl")]
    assert len(btns) == 1
    btn = btns[0]
    ro = _kw(btn.test, "disabled")
    assert ro is not None and isinstance(ro, ast.Name)
    assert "_readonly" in ast.unparse(fn)
    saves = [c for c in _calls(btn) if _dotted(c.func) == "db.add_to_watchlist"]
    assert len(saves) == 1
    appends = [c for c in _calls(btn) if isinstance(c.func, ast.Attribute) and c.func.attr == "append"]
    assert len(appends) == 1
    assert saves[0].lineno < appends[0].lineno
    # the append sits inside the save's success branch
    ok_ifs = [n for n in ast.walk(btn) if isinstance(n, ast.If)
              and any(c is saves[0] for c in ast.walk(n.test))]
    assert len(ok_ifs) == 1
    assert any(c is appends[0] for s in ok_ifs[0].body for c in ast.walk(s))
    assert not any(c is appends[0] for s in ok_ifs[0].orelse for c in ast.walk(s))
    # the failure branch states it and touches nothing
    assert "the Watchlist save failed" in ast.unparse(ok_ifs[0].orelse[0])


def test_5b_the_analyze_button_routes_through_pending_page():
    fn = _fn("_report_dialog")
    src = ast.unparse(fn)
    assert "st.session_state['_pending_page'] = '📈 Analysis'" in src
    assert "st.session_state['nav_page']" not in src


# ── 6. the relay's two additive keys ────────────────────────────────────────────────────────
def test_6_the_relay_hands_back_the_cross_check_and_the_clock_it_read():
    fn = _fn("_relay_buy_view")
    final = fn.body[-1].value      # the function's own last statement (not the nested `_rb_size_for`)
    assert isinstance(fn.body[-1], ast.Return) and isinstance(final, ast.Dict)
    keys = [k.value if isinstance(k, ast.Constant) else None for k in final.keys]
    assert keys == [None, "book", "run", "price_check", "now_et"]
    vals = dict(zip(keys, (ast.unparse(v) for v in final.values)))
    assert vals["price_check"] == "_rb_pc" and vals["now_et"] == "_rb_now"


# ── 7. one budget read ──────────────────────────────────────────────────────────────────────
def test_7_the_size_and_the_report_read_one_budget_cache():
    book = _fn("_buy_book_inputs")
    ret = [n for n in ast.walk(book) if isinstance(n, ast.Return)][-1].value
    pairs = {k.value: v for k, v in zip(ret.keys, ret.values) if isinstance(k, ast.Constant)}
    assert _is_budget_read(pairs["budget"])
    compose = [c for c in _calls(_fn("_relay_buy_view")) if _name_of(c) == "compose"]
    assert len(compose) == 1 and _is_budget_read(_kw(compose[0], "budget"))
    plan = [c for c in _calls(_fn("_budget_downstream_plan")) if _dotted(c.func) == "page_sizing.plan"]
    assert len(plan) == 1 and _is_budget_read(plan[0].args[3])


# ── 8. the move table's frames ──────────────────────────────────────────────────────────────
def test_8_report_bars_ok_downloads_through_the_session_end_and_raises_on_a_bad_read():
    fn = _fn("_report_bars_ok")
    assert any(_dotted(d).startswith("st.cache_data") for d in fn.decorator_list)
    dl = [c for c in _calls(fn) if _name_of(c) == "_retry"]
    assert len(dl) == 1
    assert "yf_watch.watched('research_report', yf.download)" in ast.unparse(dl[0].args[0])
    assert "market_trend.history_start(" in ast.unparse(_kw(dl[0], "start"))
    end = ast.unparse(_kw(dl[0], "end"))
    assert "+ timedelta(days=1)" in end   # end is exclusive: no partial bar for today
    assert isinstance(_kw(dl[0], "threads"), ast.Constant) and _kw(dl[0], "threads").value is False
    raises = [n for n in ast.walk(fn) if isinstance(n, ast.Raise)]
    assert len(raises) >= 4   # empty download, no columns for the symbol, no Close column, no as-of close
    # no finite close ON the as-of session raises (a 1-hour cache must never keep a Yahoo-lag gap)
    src = ast.unparse(fn)
    assert "pd.Timestamp(_rb_as_of)" in src and ".notna().any()" in src


def test_8b_report_bars_turns_any_failure_into_none():
    fn = _fn("_report_bars")
    assert any(_dotted(d).startswith("st.cache_data") for d in fn.decorator_list)
    tries = [n for n in ast.walk(fn) if isinstance(n, ast.Try)]
    assert len(tries) == 1 and len(tries[0].handlers) == 1
    handler = tries[0].handlers[0]
    assert _dotted(handler.type) == "Exception"
    rets = [n for n in handler.body if isinstance(n, ast.Return)]
    assert len(rets) == 1 and isinstance(rets[0].value, ast.Constant) and rets[0].value.value is None
    assert any(_name_of(c) == "_report_bars_ok" for c in _calls(tries[0].body[0]))


def test_8c_the_dialog_fetches_only_through_report_bars_and_only_on_an_aware_clock():
    src = ast.unparse(_fn("_report_dialog"))
    assert "_report_bars(" in src and "_report_bars_ok(" not in src
    assert "_rp_now.tzinfo is not None" in src
    assert "'^GSPC'" in src


# ── 9. the freshness surface ────────────────────────────────────────────────────────────────
def test_9_the_report_surface_reads_the_same_caches_as_the_scanner():
    assert cf.SURFACE_KEYS["rp"] == cf.SURFACE_KEYS["sc"]
    for k in cf.SURFACE_KEYS["rp"]:
        assert k in cf.PORTFOLIO_DEPENDENT_KEYS
    assert "rp" in sw.DECISION_SURFACES and "rp" not in sw._FIGURE_SURFACES


# ── 10. no second voice beside the call ─────────────────────────────────────────────────────
def test_10_research_key_context_states_no_analyst_target():
    data = _base_data([100.0, 100.0, 100.0])
    data["financials"] = {"analyst_target": 120.0, "short_pct_float": None}
    data["val_pt_choice"] = {"target": 120.0, "source": "provider"}
    data["upside_tag"] = "Yahoo Finance mean, 31 analysts"
    result = qr.research_ticker("XYZ", data)
    for b in result["bullets"]:
        assert "Analyst target" not in b
        assert "🎯" not in b
        assert "31 analysts" not in b
    assert result["analyst_target"] == pytest.approx(120.0)   # the data keys stay

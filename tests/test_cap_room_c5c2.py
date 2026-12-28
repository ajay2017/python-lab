"""ClusterWeightUncapped C5c-2: the post-trade sector / group rooms WIRED into 📋 Watchlist,
📈 Analysis and 🏠 Research a Stock, plus the AddPrefillRawSize and AnalysisPlanGapsShowSize (b)
fixes that ride with it.

The pure core is tested in tests/test_cap_room_c5c.py. This file pins:

  W1  AST: every `_budget_downstream_plan(` call passes `port_df=`, the helper requires it (keyword-only,
      no default) and forwards it; every `plan_downstream(` / `_plan(` call in budget_view passes it;
  W2  Analysis and Research make the same call (same kwargs), each `port_df` local reads
      `<frame> if _frame_current() else None`; the Watchlist's reads `<frame> if (source is not Home or
      _frame_current()) else None` (its truth table is evaluated from the app's own expression);
  W3  the Watchlist card build is wrapped in `watchlist_card.stamp_room(`;
  W4  parity: in a Home market-data outage (stale frame) the Watchlist and Analysis both withhold;
  W5  `_an_sizing` returns the full F-255 size for nothing: a plan with no row reads MISSING_ROW_NOTE;
  W6  the Drill-Down Add prefill (`analysis_verdict_line.budgeted_add_button`) is Home's budgeted
      per-ticker count, hidden with the Grow card's own reason when there is none;
  W7  the widened sentence is in all five sources and the old one is gone;
  W8  the review notes: the frame early return needs the trade log and the emailed sizes; the ask's
      `group_room` is a copy.

No network, no DB; app.py is read only through tests._ast_cache (never imported).
"""
import ast
import datetime
import pathlib

import pandas as pd
import pytest

from stock_analyzer import analysis_verdict_line as avl
from stock_analyzer import budget_view as bv
from stock_analyzer import buy_size as bs
from stock_analyzer import daily_budget, watchlist_fit_source
from tests._ast_cache import shared_tree
from tests.test_cap_room_c5c import (
    EPOCH, INPUTS, NO_TRADES, NOW, TODAY, _analysis, _ask_for, _decision, _home, _pick, _sh,
    _tech_df, _wl_ask, _watchlist,
)

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
APP = ROOT / "app.py"
_SENT = "📋 Watchlist, 📈 Analysis, 🏠 Research or a buy email"


def _app_tree():
    return shared_tree(APP)


def _calls_named(tree, name):
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            if (isinstance(f, ast.Name) and f.id == name) or (
                    isinstance(f, ast.Attribute) and f.attr == name):
                out.append(node)
    return out


def _kw(call):
    return {k.arg: k.value for k in call.keywords if k.arg}


def _assign_value(tree, target):
    hits = [n for n in ast.walk(tree) if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == target for t in n.targets)]
    assert len(hits) == 1, (target, len(hits))
    return hits[0].value


def _is_frame_current_call(node):
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == "_frame_current")


# ═══ W1: every call passes port_df ════════════════════════════════════════════
def test_w1_every_budget_downstream_plan_call_passes_port_df_and_the_helper_requires_it():
    tree = _app_tree()
    calls = _calls_named(tree, "_budget_downstream_plan")
    assert len(calls) == 3, len(calls)   # Research, Analysis, Watchlist
    assert all("port_df" in _kw(c) for c in calls)
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "_budget_downstream_plan")
    kwonly = {a.arg: d for a, d in zip(fn.args.kwonlyargs, fn.args.kw_defaults)}
    assert "port_df" in kwonly and kwonly["port_df"] is None      # keyword-only, no default
    # C4c: the wrapper forwards it to `page_sizing.plan`, the one sizing entry point
    fwd = [c for c in _calls_named(fn, "plan") if "port_df" in _kw(c)]
    assert len(fwd) == 1 and ast.unparse(_kw(fwd[0])["port_df"]) == "port_df"


def test_w1_every_plan_downstream_and_plan_call_in_budget_view_passes_port_df():
    tree = ast.parse((ROOT / "stock_analyzer" / "budget_view.py").read_text(encoding="utf-8"))
    for name in ("plan_downstream", "_plan"):
        calls = _calls_named(tree, name)
        assert calls, name
        assert all("port_df" in _kw(c) for c in calls), name


# ═══ W2: Analysis / Research / Watchlist wiring ═══════════════════════════════
def test_w2_analysis_and_research_make_the_same_call_with_a_current_frame_only():
    tree = _app_tree()
    plan_calls = _calls_named(tree, "_budget_downstream_plan")
    by_port = {ast.unparse(_kw(c)["port_df"]): c for c in plan_calls}
    an, qr = by_port["_an_rooms_pdf"], by_port["_rb_rooms_pdf"]   # Research: `_relay_buy_view` (C3b)
    # C4c: the same analysis-mode call (the page's held set, the lazy ready source, the run's clock)
    # C4g: both also seed the asked name's own bundle for the plan's room links
    assert set(_kw(an)) == set(_kw(qr)) == {"port_df", "mode", "held", "wl_ready", "now_et",
                                            "seed_bundles", "seed_trusted"}
    assert ast.unparse(_kw(an)["mode"]) == ast.unparse(_kw(qr)["mode"]) == "page_sizing.MODE_ANALYSIS"
    for local, frame in (("_an_rooms_pdf", "_an_pdf"), ("_rb_rooms_pdf", "_rb_bk['pdf']")):
        v = _assign_value(tree, local)
        assert isinstance(v, ast.IfExp) and _is_frame_current_call(v.test)
        assert ast.unparse(v.body) == frame
        assert isinstance(v.orelse, ast.Constant) and v.orelse.value is None


def _wl_expr():
    v = _assign_value(_app_tree(), "_wl_rooms_pdf")
    assert isinstance(v, ast.IfExp)
    return v


def test_w2_the_watchlist_measures_rooms_on_its_own_frame_unless_home_is_stale():
    tree = _app_tree()
    v = _wl_expr()
    assert ast.unparse(v.body) == "_wl_port_df"
    assert isinstance(v.orelse, ast.Constant) and v.orelse.value is None
    plan = [c for c in _calls_named(tree, "_budget_downstream_plan")
            if ast.unparse(_kw(c)["port_df"]) == "_wl_rooms_pdf"]
    assert len(plan) == 1
    # the truth table, evaluated from the app's own expression
    code = compile(ast.Expression(v), "<wl_rooms_pdf>", "eval")
    frame = object()
    home = watchlist_fit_source.SOURCE_HOME
    for source in (home, watchlist_fit_source.SOURCE_SELF, watchlist_fit_source.SOURCE_FLAT):
        for current in (True, False):
            env = {"_wl_fit_source": source, "_frame_current": lambda c=current: c,
                   "watchlist_fit_source": watchlist_fit_source, "_wl_port_df": frame}
            got = eval(code, {"__builtins__": {}}, env)
            want = frame if (source != home or current) else None
            assert got is want, (source, current)


# ═══ W3: the Watchlist card is stamped ════════════════════════════════════════
def test_w3_the_app_watchlist_card_build_is_wrapped_in_stamp_room():
    # C4c-0: app.py builds no card itself (the page and Home's lane go through `_watchlist_card_for`
    # -> `watchlist_card.build_checked` -> `build_card`), so the stamp is inside the one builder
    tree = _app_tree()
    assert _calls_named(tree, "build_watchlist_recommendation") == []
    assert _calls_named(tree, "stamp_room") == []
    card_tree = shared_tree(pathlib.Path(__file__).resolve().parent.parent
                            / "stock_analyzer" / "watchlist_card.py")
    build_card = next(n for n in ast.walk(card_tree)
                      if isinstance(n, ast.FunctionDef) and n.name == "build_card")
    builds = _calls_named(build_card, "build_watchlist_recommendation")
    stamps = _calls_named(build_card, "stamp_room")
    assert len(builds) == 1 and len(stamps) == 1
    assert [ast.unparse(a) for a in stamps[0].args] == [
        "card", "ticker", "bundle", "sector_ctx", "group_read"]
    # the stamped card is the advisor's, and it is what build_card returns
    assert any(isinstance(n, ast.Assign) and n.value is builds[0] and ast.unparse(n.targets[0]) == "card"
               for n in ast.walk(build_card))
    assert any(isinstance(n, ast.Return) and n.value is stamps[0] for n in ast.walk(build_card))


# ═══ W4: parity in a Home market-data outage ══════════════════════════════════
def test_w4_a_stale_frame_withholds_the_watchlist_and_analysis_alike():
    df = _tech_df(10000.0)
    cache = _home(df, picks=[_pick("GT1", 80, 50, sector="Energy")])
    wl = [_wl_ask("WL1", 70, 150, sector="Tech", group=None)]
    an = [_wl_ask("AN1", 65, 150, sector="Tech", group=None)]
    # the same frame: both size
    ok_wl = bv.plan_downstream(INPUTS, NO_TRADES, {}, cache, TODAY, NOW, wl, port_df=df)
    ok_an = _analysis(df, an, cache=cache)
    # (C4d: Analysis no longer re-runs the Watchlist's asks, so AN1 is sized alone against Tech's room)
    assert _sh(ok_wl, "WL1") == 150 and _sh(ok_an, "AN1") == 150
    # Home's rebuild couldn't load market data: both pages hand the planner no frame
    bad_wl = bv.plan_downstream(INPUTS, NO_TRADES, {}, cache, TODAY, NOW, wl, port_df=None)
    bad_an = _analysis(df, an, cache=cache, port_df=None)
    assert bad_wl["state"] == "unknown" and bad_wl["reason"] == bv.ROOMS_FRAME_WHY
    assert bad_wl["results"]["WL1"]["ps"] is None
    assert bad_an["results"]["AN1"]["ps"] is None
    assert bad_an["results"]["AN1"]["rooms_frame"] is True
    # Analysis never shows a count when the frame is unread
    assert bad_an["results"]["AN1"]["note"] == bv._unknown_note(bv.ROOMS_FRAME_WHY)


def test_w4_a_grow_today_name_keeps_grow_todays_size_on_a_stale_frame():
    # the User Guide's "(a 🏠 Grow Today name still shows Grow Today's size)": the mirror is
    # assigned before the frame check, so only the Analysis-only name is withheld
    df = _tech_df(10000.0)
    cache = _home(df, picks=[_pick("GT1", 80, 50, sector="Energy")])
    asks = [_wl_ask("GT1", 80, 150, sector="Energy"),
            _wl_ask("AN1", 65, 150, sector="Tech", group=None)]
    bad = _analysis(df, asks, cache=cache, port_df=None)
    assert bad["results"]["GT1"]["status"] == "grow_today_mirror"
    assert _sh(bad, "GT1") == 50
    assert bad["results"]["AN1"]["ps"] is None
    assert bad["results"]["AN1"]["rooms_frame"] is True


# ═══ W5: AnalysisPlanGapsShowSize (b) ═════════════════════════════════════════
def test_w5_missing_row_note_is_public_and_exact():
    assert bv.MISSING_ROW_NOTE == bv._unknown_note("no budget result for this ticker")
    assert "no budget result for this ticker" in bv.MISSING_ROW_NOTE


def test_w5_an_sizing_returns_no_size_when_the_plan_has_no_row():
    tree = _app_tree()
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_an_sizing")
    rets = [ast.unparse(n.value) for n in ast.walk(fn) if isinstance(n, ast.Return)]
    assert "(None, _f, _budget_view.MISSING_ROW_NOTE)" in rets
    assert "(_f, _f, None)" not in rets      # the raw F-255 size is never the plan-less answer


# ═══ W6: the Drill-Down Add prefill is Home's budgeted count ═══════════════════
def _btn_shown():
    return {"show": True, "shares": 150, "caption": None}


def _held_add(raw):
    return {"state": "add", "item": {"ticker": "AAA", "sizing": dict(raw)}}


RAW = {"shares": 150, "total_cost": 15000.0, "stop": 1.0, "uncapped_shares": 150}


def _cache(entry, state="ok", **kw):
    c = {"state": state, "day": TODAY.isoformat(), "grow_tickers": ["AAA"],
         "per_ticker": {"AAA": entry} if entry is not None else {}}
    c.update(kw)
    return c


def test_w6_the_prefill_equals_the_budgeted_count_on_the_grow_card():
    # a real Home cache: a sector-cut pick sized 100 of 150
    cache = _home(_tech_df(25000.0), picks=[_pick("AAA", 80, 150)])
    entry = cache["per_ticker"]["AAA"]
    assert entry["status"] == "budget_partial" and entry["shares"] == 100
    out = avl.budgeted_add_button("aaa", _btn_shown(), _held_add(RAW), cache, TODAY)
    assert out == {"show": True, "shares": 100, "caption": None}
    assert out["shares"] == daily_budget.apply_to_sizing(RAW, entry)["shares"]
    # a full room: the raw count is the budgeted count
    full = _home(_tech_df(10000.0), picks=[_pick("AAA", 80, 150)])
    assert avl.budgeted_add_button("AAA", _btn_shown(), _held_add(RAW), full, TODAY)["shares"] == 150


def test_w6_a_reserved_entry_shows_its_count():
    entry = {"status": daily_budget.BUDGET_RESERVED, "shares": 120, "dollars": 12000.0,
             "uncapped_shares": 150, "reason": None}
    out = avl.budgeted_add_button("AAA", _btn_shown(), _held_add(RAW), _cache(entry), TODAY)
    assert out["show"] is True and out["shares"] == 120


@pytest.mark.parametrize("name, entry, state, why", [
    ("exhausted", {"status": "budget_exhausted", "exhausted_by": None, "shares": None},
     "ok", "today's new-position budget is used up"),
    ("called", {"status": "budget_exhausted", "exhausted_by": None, "shares": None},
     "called", "net capital is at or below zero"),
    ("released", {"status": "budget_exhausted", "exhausted_by": "released",
                  "released_at": "2026-10-16T10:00:00-04:00", "shares": None},
     "ok", "you marked it Not buying today"),
])
def test_w6_no_usable_count_hides_the_button_with_the_grow_cards_reason(name, entry, state, why):
    out = avl.budgeted_add_button("AAA", _btn_shown(), _held_add(RAW), _cache(entry, state=state),
                                  TODAY)
    assert out == {"show": False, "shares": None, "caption": f"No add today: {why}."}


def test_w6_a_missing_entry_hides_the_button_with_no_add_decision():
    out = avl.budgeted_add_button("AAA", _btn_shown(), _held_add(RAW), _cache(None, state="ok"),
                                  TODAY)
    assert out == {"show": False, "shares": None,
                   "caption": "No add decision: today's Grow Today budget has no size for it — "
                              "open 🏠 Home to rebuild today's budget."}


@pytest.mark.parametrize("cache", [
    None, "x", {}, {"state": "ok", "day": "2026-10-15", "grow_tickers": ["AAA"], "per_ticker": {}},
    {"state": "ok", "day": TODAY.isoformat(), "grow_tickers": None, "per_ticker": {}},
    {"state": "ok", "day": TODAY.isoformat(), "grow_tickers": [], "per_ticker": None},
])
def test_w6_an_unknown_budget_hides_the_button(cache):
    out = avl.budgeted_add_button("AAA", _btn_shown(), _held_add(RAW), cache, TODAY)
    assert out == {"show": False, "shares": None,
                   "caption": "No add decision: today's budget couldn't be checked — open 🏠 Home "
                              "to rebuild it."}


def test_w6_a_hidden_button_is_returned_unchanged_and_nothing_raises():
    hidden = {"show": False, "shares": None, "caption": "📒 Add button hidden — x."}
    assert avl.budgeted_add_button("AAA", hidden, _held_add(RAW), None, TODAY) is hidden
    assert avl.budgeted_add_button("AAA", None, None, None, TODAY) is None
    # a malformed held add under a known cache reads as "no size", never raises
    out = avl.budgeted_add_button("AAA", _btn_shown(), None, _cache({"status": "sized", "shares": 5}),
                                  TODAY)
    assert out["show"] is False


def test_w6_the_drilldown_reads_the_budget_through_the_pure_helper():
    tree = _app_tree()
    calls = [c for c in _calls_named(tree, "budgeted_add_button")]
    assert len(calls) == 1
    assert ast.unparse(calls[0].args[0]) == "sel"
    assert ast.unparse(calls[0].args[1]) == "_ps_ab"
    cache_arg = ast.unparse(calls[0].args[3])
    assert "_new_position_budget_cache" in cache_arg and "_get_or_offline" in cache_arg
    # the button's prefill is the helper's: `_ps_ab` is reassigned from it before `_render_trade_button`
    src = APP.read_text(encoding="utf-8")
    assert src.index("_ps_ab = analysis_verdict_line.budgeted_add_button(") < src.index(
        'key_suffix="drill_buy"')


# ═══ W7: the widened sentence ═════════════════════════════════════════════════
def _constants(path):
    tree = ast.parse(path.read_text(encoding="utf-8")) if path != APP else _app_tree()
    return [" ".join(n.value.split()) for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)]


_SOURCES = [ROOT / "stock_analyzer" / n for n in
            ("cluster_watch.py", "sector_no_trim.py", "sector_trigger_text.py",
             "concentration_recs.py")] + [APP]


@pytest.mark.parametrize("path", _SOURCES, ids=lambda p: p.name)
def test_w7_the_widened_sentence_is_in_every_source(path):
    assert any(_SENT in s for s in _constants(path)), path.name


def test_w7_no_source_keeps_the_old_sentence():
    files = [p for p in (ROOT / "stock_analyzer").rglob("*.py")] + [APP, ROOT / "cron_runner.py"]
    for p in files:
        for s in _constants(p):
            assert "Grow Today or a buy email" not in s, p.name
            assert "emailed and sized buys" not in s, p.name
            assert "still check the caps only before the trade" not in s, p.name


def test_w7_the_wording_lines_the_lead_fixed():
    from stock_analyzer import sector_no_trim, sector_trigger_text
    # sector_no_trim names 📈 Grow Today (what Health shows); the other sources keep 🏠
    assert any("Any size 📈 Grow Today, " + _SENT in s
               for s in _constants(ROOT / "stock_analyzer" / "sector_no_trim.py"))
    assert any("Any size 🏠 Grow Today, " + _SENT in s
               for s in _constants(ROOT / "stock_analyzer" / "concentration_recs.py"))
    assert sector_no_trim and sector_trigger_text   # imported: the modules still load


# ═══ W8: the review notes ═════════════════════════════════════════════════════
def test_w8_the_frame_early_return_needs_the_trade_log_and_the_emailed_sizes():
    df = _tech_df(10000.0)
    cache = _home(df)
    asks = [_wl_ask("WL1", 70, 150, sector="Tech", group=None)]
    # trade log read OK + allocations read OK + no frame: the rooms reason, marked
    ok = bv.plan_downstream(INPUTS, NO_TRADES, {}, cache, TODAY, NOW, asks, port_df=None)
    assert ok["reason"] == bv.ROOMS_FRAME_WHY and ok["results"]["WL1"]["rooms_frame"] is True
    # emailed sizes unreadable (None): allocate's own reason, not the frame's
    no_allocs = bv.plan_downstream(INPUTS, NO_TRADES, None, cache, TODAY, NOW, asks, port_df=None)
    assert no_allocs["reason"] != bv.ROOMS_FRAME_WHY
    assert "rooms_frame" not in no_allocs["results"]["WL1"]
    # trade log unreadable (None): likewise
    no_trades = bv.plan_downstream(INPUTS, None, {}, cache, TODAY, NOW, asks, port_df=None)
    assert no_trades["reason"] != bv.ROOMS_FRAME_WHY
    assert "rooms_frame" not in no_trades["results"]["WL1"]


def test_w8_research_titles_an_independent_frame_failure_once_and_says_what_clears_it():
    df = _tech_df(10000.0)
    ask_out = _ask_for(group=None)
    plan = _analysis(df, [ask_out["ask"]], port_df=None)
    view = bs.research_gate({"ask": ask_out, "plan": plan, "portfolio_value": 100000.0,
                             "net_capital": 80000.0}, "NEWT")
    assert view["title"] == "No decision — " + bv.ROOMS_FRAME_WHY
    assert view["body"] == "It clears when 🏠 Home rebuilds your holdings."


def test_w8_the_asks_group_room_is_a_copy_of_the_decisions():
    decision = _decision(group=None)
    result = {"current_price": 100.0, "stop": 95.0, "total": 77.0}
    out = bs.ask_for("NEWT", result, decision, held_set=set(), portfolio_value=100000.0,
                     net_capital=80000.0, pdf=None, holdings_state="ready", last_held=[])
    assert out["ask"]["group_room"] == decision["group_room"]
    assert out["ask"]["group_room"] is not decision["group_room"]
    decision["group_room"]["set"] = "mutated"
    assert out["ask"]["group_room"]["set"] is None

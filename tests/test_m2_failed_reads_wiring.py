"""M2 (failed reads on display pages) wiring pins: AST on app.py (no test imports it).

C2 NewsSlotColdAllClear + SidebarNewsOverwrite, C3 XcUnreadReadsClean.
"""
import ast
from pathlib import Path

import pytest

from tests._ast_cache import parse_file_cached

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
_TREE = parse_file_cached(ROOT / "app.py")


def _calls(dotted):
    return [c for c in ast.walk(_TREE) if isinstance(c, ast.Call)
            and ast.unparse(c.func) == dotted]


def _sub_assigns(key):
    """Every `st.session_state["<key>"] = ...` in app.py."""
    return [n for n in ast.walk(_TREE) if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Subscript) and ast.unparse(t.value) == "st.session_state"
                    and isinstance(t.slice, ast.Constant) and t.slice.value == key
                    for t in n.targets)]


def _reads_key_via_get(key):
    """`st.session_state.get("<key>"...)` calls anywhere in app.py."""
    return [c for c in _calls("st.session_state.get")
            if c.args and isinstance(c.args[0], ast.Constant) and c.args[0].value == key]


def _offline_reads(key):
    return [c for c in _calls("_get_or_offline")
            if len(c.args) == 2 and ast.unparse(c.args[0]) == "st.session_state"
            and isinstance(c.args[1], ast.Constant) and c.args[1].value == key]


# ── C2 ───────────────────────────────────────────────────────────────────────
def test_every_held_news_slot_reads_with_get_or_offline():
    fills = _calls("_fill_news_slot")
    assert len(fills) >= 13
    held = [c for c in fills if "_sidebar_news" in ast.unparse(c)]
    assert len(held) == 12
    for c in held:
        assert ast.unparse(c.args[1]) == "_get_or_offline(st.session_state, '_sidebar_news')", c.lineno
    # no `.get("_sidebar_news", [])` default form left anywhere
    assert not [c for c in _reads_key_via_get("_sidebar_news") if len(c.args) > 1]


def test_no_reader_collapses_sidebar_news_with_or():
    for c in _reads_key_via_get("_sidebar_news"):
        raise AssertionError(f"line {c.lineno}: read _sidebar_news via .get; use _get_or_offline")


def test_analysis_writes_its_own_key_not_the_held_news_key():
    # Only Home writes `_sidebar_news`: the held-list build, its LLM rescore, and the
    # no-holdings `[]`. Analysis writes `_analysis_news` (two assignments).
    home_writes = _sub_assigns("_sidebar_news")
    assert len(home_writes) == 3
    analysis = _sub_assigns("_analysis_news")
    assert len(analysis) == 2
    # Analysis's writes are all far below Home's (a different page block)
    assert min(a.lineno for a in analysis) > max(h.lineno for h in home_writes)


def test_analysis_fills_its_slot_with_its_own_list_and_scope_text():
    fills = [c for c in _calls("_fill_news_slot") if len(c.args) == 3]
    assert len(fills) == 1
    assert ast.unparse(fills[0].args[1]) == "_news"
    assert ast.unparse(fills[0].args[2]) == "'No news found for the analysed ticker(s).'"


def test_fill_news_slot_distinguishes_not_loaded_from_none_found():
    fn = next(n for n in _TREE.body if isinstance(n, ast.FunctionDef) and n.name == "_fill_news_slot")
    src = ast.unparse(fn)
    assert "items is None" in src and "not loaded this session" in src
    assert "empty_text" in [a.arg for a in fn.args.args]


def test_home_with_no_holdings_publishes_an_empty_held_news_list():
    src = ast.unparse(_TREE)
    assert "st.session_state['_sidebar_news'] = []" in src


def test_empty_held_news_list_is_published_only_when_there_are_no_holdings():
    # Review fix: the `else:` of `if held_data:` also runs when holdings exist but every
    # bundle failed to load; `[]` there would read "checked, no news". The `[]` must sit
    # under an `if not held_tickers:` (the no-holdings check), not directly in that else.
    empties = [n for n in _sub_assigns("_sidebar_news")
               if isinstance(n.value, ast.List) and not n.value.elts]
    assert len(empties) == 1
    parent = next(p for p in ast.walk(_TREE) if isinstance(p, ast.If) and empties[0] in p.body)
    assert isinstance(parent.test, ast.UnaryOp) and isinstance(parent.test.op, ast.Not)
    assert ast.unparse(parent.test.operand) == "held_tickers"
    # ... and that guard itself sits in the else of `if held_data:`
    outer = next(p for p in ast.walk(_TREE) if isinstance(p, ast.If) and parent in p.orelse)
    assert ast.unparse(outer.test) == "held_data"


def test_portfolio_overview_news_card_and_ask_and_premarket_use_get_or_offline():
    offline = _offline_reads("_sidebar_news")
    # Portfolio Overview card, Ask context, premarket summary inputs, 12 slot fills
    assert len(offline) >= 12 + 3
    src = ast.unparse(_TREE)
    assert "not loaded this session" in src
    assert "_ni_news = _get_or_offline(st.session_state, '_sidebar_news')" in src


# ── C3 ───────────────────────────────────────────────────────────────────────
def test_every_xc_bad_prev_reader_uses_get_or_offline():
    assert not _reads_key_via_get("_xc_bad_prev_tickers"), \
        "a reader still uses st.session_state.get(...) for the cross-check set"
    assert len(_offline_reads("_xc_bad_prev_tickers")) == 4   # holdings table, Live Prices, Summary movers, Summary top 6


def test_xc_unread_publishes_none_and_home_keeps_its_local_set():
    pubs = _sub_assigns("_xc_bad_prev_tickers")
    assert len(pubs) == 1
    val = ast.unparse(pubs[0].value)
    assert "None if" in val and "_xc_unread" in val and "_xc_validator_down" in val
    assert "else _xc_bad_prev_tickers" in val


def test_each_xc_reader_says_so_when_unread():
    src = ast.unparse(_TREE)
    assert src.count("home_dock.XC_UNREAD_NOTE") == 4


def test_price_strip_runs_after_the_xc_publish_and_before_day_shock_reads_its_prices():
    # Review fix: a cold first Home run must publish the cross-check set before the strip
    # reads it (else the strip says "not cross-checked" for a check that ran this run),
    # and Day Shock reads the `_live_prices` the strip writes, so the strip stays before it.
    strip = [c for c in _calls("_price_strip") if ast.unparse(c) == "_price_strip(held_tickers)"]
    assert len(strip) == 1
    pub = _sub_assigns("_xc_bad_prev_tickers")[0]
    shock_read = next(n for n in ast.walk(_TREE) if isinstance(n, ast.Assign)
                      and any(isinstance(t, ast.Name) and t.id == "_live_for_shock" for t in n.targets))
    assert pub.lineno < strip[0].lineno < shock_read.lineno


def test_summary_holdings_table_drops_its_duplicate_xc_note():
    fn = next(n for n in _TREE.body if isinstance(n, ast.FunctionDef) and n.name == "_render_holdings_table")
    assert [a.arg for a in fn.args.args] == ["port_df", "show_xc_note"]
    assert ast.unparse(fn.args.defaults[0]) == "True"
    assert "if _hxc_unread and show_xc_note:" in ast.unparse(fn)
    calls = _calls("_render_holdings_table")
    assert len(calls) == 1        # only 🧾 Summary renders the shared table
    assert [(k.arg, ast.unparse(k.value)) for k in calls[0].keywords] == [("show_xc_note", "False")]


def test_margin_sweep_names_its_fallback_beta_holdings():
    src = ast.unparse(_TREE)
    assert "beta_fallback_note(collect_beta_fallbacks(_mg_all_shocks))" in src

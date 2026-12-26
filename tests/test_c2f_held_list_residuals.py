"""A7 C2f (GrowHeldListResiduals): every held name on Grow Today draws somewhere, trend day too.
AST pins on app.py (no test imports it); they describe app.py AFTER the build.

Before: (a) on a trend-hold day `_render_grow_today` returned before the composite-unavailable
banners, yet `composite_unavailable` was counted in `_grow_shown`, so those names showed
nowhere; (b) most held blocks drew only the first 3-6 names and said at most "(+N more)".
After: (a) the banners live in `_render_grow_comp_unavail`, called on both paths; (b) every
capped block reaches its rows through `held_list_view.split` and draws the rest in a collapsed
"...and N more" expander (`_render_held_rest`, plain captions, no HTML).
"""
import ast
from pathlib import Path

import pytest

from tests._ast_cache import shared_tree, source_segment

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
_APP = (ROOT / "app.py").read_text(encoding="utf-8")
_TREE = shared_tree(ROOT / "app.py")

# Names the old code sliced with an integer upper bound; each must go through held_list_view.split.
_CAPPED_NAMES = {
    "cooldown_adds", "deterioration_blocked", "conc_blocked", "cluster_blocked", "pair_blocked",
    "sector_blocked", "_bg_items", "blocked_adds", "macro_blocked", "etf_screened",
    "comp_skipped", "news_skipped", "earnings_waiting", "_ut_tickers", "_unavail_tickers"}


def _fns(name):
    return [n for n in ast.walk(_TREE) if isinstance(n, ast.FunctionDef) and n.name == name]


def _one_fn(name):
    fns = _fns(name)
    assert len(fns) == 1, (
        f"app.py must define `{name}` exactly once (found {len(fns)}): the C2f build adds/keeps it")
    return fns[0]


def _grow_today():
    return _one_fn("_render_grow_today")


def _entry_hold_if():
    ifs = [n for n in ast.walk(_grow_today()) if isinstance(n, ast.If)
           and ast.unparse(n.test) == "isinstance(_entry_hold_ui, dict)"]
    assert len(ifs) == 1
    return ifs[0]


def _calls_named(scope, name):
    return [c for c in ast.walk(scope) if isinstance(c, ast.Call)
            and isinstance(c.func, ast.Name) and c.func.id == name]


def _split_calls(scope):
    """Calls of `held_list_view.split(...)`: attr `split` on Name `held_list_view`."""
    return [c for c in ast.walk(scope) if isinstance(c, ast.Call)
            and isinstance(c.func, ast.Attribute) and c.func.attr == "split"
            and isinstance(c.func.value, ast.Name) and c.func.value.id == "held_list_view"]


def _inside(node, outer):
    return outer.lineno <= node.lineno <= outer.end_lineno


# 1 ── one definition, two calls, both inside _render_grow_today ─────────────
def test_comp_unavail_helper_defined_once_and_called_twice_in_grow_today():
    _one_fn("_render_grow_comp_unavail")
    gt = _grow_today()
    calls = _calls_named(gt, "_render_grow_comp_unavail")
    assert len(calls) == 2, (
        "the build must call `_render_grow_comp_unavail(comp_unavail)` exactly twice inside "
        "`_render_grow_today`: once on the trend-hold path, once at the old buying-day site")
    # no caller anywhere else in app.py
    assert len(_calls_named(_TREE, "_render_grow_comp_unavail")) == 2, (
        "`_render_grow_comp_unavail` must have no caller outside `_render_grow_today`")


def test_comp_unavail_called_on_the_trend_path_before_the_held_lists_and_once_outside():
    entry_if = _entry_hold_if()
    gt = _grow_today()
    calls = _calls_named(gt, "_render_grow_comp_unavail")
    inside = [c for c in calls if _inside(c, entry_if)]
    outside = [c for c in calls if not _inside(c, entry_if)]
    assert len(inside) == 1 and len(outside) == 1, (
        "the build must call `_render_grow_comp_unavail` once inside the "
        "`isinstance(_entry_hold_ui, dict)` branch and once outside it (the buying-day path)")
    held_inside = [c for c in _calls_named(entry_if, "_render_grow_held_lists")]
    assert len(held_inside) == 1, "the trend branch must keep its one `_render_grow_held_lists` call"
    assert inside[0].lineno < held_inside[0].lineno, (
        "on the trend path the build must call `_render_grow_comp_unavail(...)` BEFORE "
        "`_render_grow_held_lists(_disp, ..., context_only=True)`, so the banners draw above the lists")


def test_comp_unavail_helper_is_defined_before_its_caller():
    assert _one_fn("_render_grow_comp_unavail").lineno < _grow_today().lineno, (
        "the build must define `_render_grow_comp_unavail` beside `_render_grow_held_lists`, "
        "before `_render_grow_today`")


# 2 ── the Retry button key appears once, inside the helper ──────────────────
def test_retry_key_occurs_once_in_app_and_inside_the_comp_unavail_helper():
    assert _APP.count("_db_grow_retry_comp") == 1, (
        "the build must move the composite-fetch Retry button into `_render_grow_comp_unavail` "
        "so `_db_grow_retry_comp` appears in app.py exactly once (it renders at most once per run)")
    fn = _one_fn("_render_grow_comp_unavail")
    assert "_db_grow_retry_comp" in source_segment(_APP, fn), (
        "`_db_grow_retry_comp` must live inside `_render_grow_comp_unavail`")


# 3 ── no integer-capped slice of a held bucket; rows come from held_list_view.split ──
def _bad_slices(fn):
    bad = []
    for n in ast.walk(fn):
        if (isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name)
                and n.value.id in _CAPPED_NAMES and isinstance(n.slice, ast.Slice)
                and isinstance(n.slice.upper, ast.Constant)
                and isinstance(n.slice.upper.value, int)
                and not isinstance(n.slice.upper.value, bool)):
            bad.append(f"{n.value.id}[:{n.slice.upper.value}] at app.py line {n.lineno}")
    return bad


def test_no_capped_slice_of_a_held_bucket_in_the_two_renderers():
    held = _one_fn("_render_grow_held_lists")
    unavail = _one_fn("_render_grow_comp_unavail")
    bad = _bad_slices(held) + _bad_slices(unavail)
    assert not bad, (
        "the build must replace every integer-capped slice of a held bucket with "
        "`shown, rest = held_list_view.split(items, K)` plus `_render_held_rest(...)`; "
        f"still sliced: {bad}")


def test_every_capped_block_reaches_its_rows_through_held_list_view_split():
    held = _one_fn("_render_grow_held_lists")
    unavail = _one_fn("_render_grow_comp_unavail")
    n_held, n_unavail = len(_split_calls(held)), len(_split_calls(unavail))
    assert n_held >= 10, (
        f"`_render_grow_held_lists` must call `held_list_view.split` at least 10 times "
        f"(cooldown, deterioration, conc, cluster, pair, sector, beta/unknown/fit/earnings loop, "
        f"risk-advisor, macro, comp_skipped, news, earnings_waiting); found {n_held}")
    assert n_unavail >= 2, (
        f"`_render_grow_comp_unavail` must call `held_list_view.split` at least twice (tech-only "
        f"and other banners); found {n_unavail}")


# 4 ── every _render_held_rest call passes a literal / loop-index key; literals are unique ──
def _rest_key(call):
    for k in call.keywords:
        if k.arg == "key":
            return k.value
    if len(call.args) >= 2:
        return call.args[1]
    return None


def test_render_held_rest_keys_are_literal_or_loop_index_fstrings_and_unique():
    _one_fn("_render_held_rest")
    calls = _calls_named(_TREE, "_render_held_rest")
    assert calls, (
        "the build must call `_render_held_rest(lines, key)` from the capped blocks "
        "(none found in app.py)")
    literals = []
    for c in calls:
        key = _rest_key(c)
        assert key is not None, (
            f"`_render_held_rest` call at app.py line {c.lineno} must pass a key")
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            literals.append(key.value)
        else:
            assert isinstance(key, ast.JoinedStr), (
                f"`_render_held_rest` key at app.py line {c.lineno} must be a string literal or an "
                f"f-string with the loop index, not `{ast.unparse(key)}`")
            assert any(isinstance(v, ast.Constant) and isinstance(v.value, str)
                       and v.value.startswith("_gt_rest_") for v in key.values), (
                f"the f-string key at app.py line {c.lineno} must start with `_gt_rest_`")
    assert len(literals) == len(set(literals)), (
        "the literal `_render_held_rest` keys must be unique (duplicate widget key): "
        f"{sorted(k for k in set(literals) if literals.count(k) > 1)}")


# 5 ── the old overflow-note plumbing is gone ────────────────────────────────
@pytest.mark.parametrize("gone", [
    "_cs_rest_txt", "_uo_more", "_ut_more", "_mb_extra", "more in affected sectors"])
def test_old_overflow_note_strings_are_gone(gone):
    assert gone not in _APP, (
        f"the build must delete `{gone}` from app.py: its count-only overflow note is replaced by "
        f"the `_render_held_rest` expander that lists every name")


# 6 ── the rest rows are plain captions, no HTML ─────────────────────────────
def test_render_held_rest_has_no_unsafe_allow_html():
    fn = _one_fn("_render_held_rest")
    seg = source_segment(_APP, fn)
    assert "unsafe_allow_html" not in seg, (
        "`_render_held_rest` must draw plain `st.caption` rows only (no `unsafe_allow_html`), so "
        "the UNSAFE_HTML_DYNAMIC baseline gains no site")
    assert "st.expander" in seg and "st.caption" in seg, (
        "`_render_held_rest` must draw the rest in a collapsed `st.expander` of `st.caption` rows")

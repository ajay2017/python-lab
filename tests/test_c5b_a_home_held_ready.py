"""D1 C5b-A (FallingNameEnterNow, docs/plans/falling-name-hold.md; spec
c:/tmp/planner_1229/d1_c5_build_spec.md §7): 🏠 Home's `_home_lane_inputs` adds the run record's
`held_ready` tickers (the Ready 📋 names the 9:45 scan held, a held card or an unbuilt one) to the
names it builds Watchlist cards for, so `watchlist_lane._decide` states each one's call instead of
"no Watchlist card could be built".

Both ends are pinned (memory ast_test_pins_one_end): the producer key `build_run` writes in
watchlist_lane.py, and the consumer read inside app.py's ok-record branch, which adds to `_names`
the same way the `ready` loop does (a list only, a non-empty string ticker only).

No network, no DB, no streamlit; app.py is never imported (its source is parsed).
"""
from __future__ import annotations

import ast
import pathlib

import pytest

from tests._ast_cache import parse_file_cached

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _func(tree: ast.Module, name: str) -> ast.FunctionDef:
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(f"{name} not found")


def _str_consts(node: ast.AST) -> set[str]:
    return {n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)}


def test_producer_build_run_writes_held_ready():
    tree = parse_file_cached(ROOT / "stock_analyzer" / "watchlist_lane.py")
    assert "held_ready" in _str_consts(_func(tree, "build_run"))


def _ok_branch(fn: ast.FunctionDef) -> ast.If:
    """The `if isinstance(_record, dict) and _record.get("status") == "ok" and isinstance(_inner, dict):`
    branch that reads the record's ready names."""
    for node in ast.walk(fn):
        if isinstance(node, ast.If) and "ready" in _str_consts(node) and "ok" in _str_consts(node.test):
            return node
    raise AssertionError("ok-record branch not found in _home_lane_inputs")


def test_consumer_reads_held_ready_inside_ok_branch():
    fn = _func(parse_file_cached(ROOT / "app.py"), "_home_lane_inputs")
    branch = _ok_branch(fn)
    reads = [n for n in ast.walk(branch)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get"
             and isinstance(n.func.value, ast.Name) and n.func.value.id == "_inner"
             and n.args and isinstance(n.args[0], ast.Constant) and n.args[0].value == "held_ready"]
    assert len(reads) == 1, "held_ready must be read once, from the decoded record, inside the ok branch"


def test_held_ready_loop_adds_to_names_like_ready():
    """The held_ready loop guards a list, a dict item and a non-empty string ticker, and adds the
    upper-cased ticker to `_names` (so the existing held / sold / Grow subtraction and `_key` cover it)."""
    fn = _func(parse_file_cached(ROOT / "app.py"), "_home_lane_inputs")
    branch = _ok_branch(fn)
    loops = [n for n in ast.walk(branch) if isinstance(n, ast.For)
             and isinstance(n.iter, ast.IfExp) and isinstance(n.iter.body, ast.Name)
             and n.iter.body.id == "_hr"]
    assert len(loops) == 1
    src = ast.unparse(loops[0])
    assert "isinstance(_it, dict)" in src
    assert "isinstance(_t, str) and _t.strip()" in src
    assert "_names.add(_t.strip().upper())" in src
    assert "isinstance(_hr, list)" in ast.unparse(loops[0].iter)


def test_held_ready_loop_skips_unbuilt_rows():
    """An unbuilt row (its data couldn't be loaded at the 9:45 scan) carries "unbuilt": True; Home
    states it as no decision whatever its live card says (D1 C5 fix B2), so the loop loads no card
    for it: the skip comes before the ticker is added."""
    fn = _func(parse_file_cached(ROOT / "app.py"), "_home_lane_inputs")
    loops = [n for n in ast.walk(_ok_branch(fn)) if isinstance(n, ast.For)
             and isinstance(n.iter, ast.IfExp) and isinstance(n.iter.body, ast.Name)
             and n.iter.body.id == "_hr"]
    assert len(loops) == 1
    first = loops[0].body[0]
    assert isinstance(first, ast.If) and isinstance(first.body[0], ast.Continue)
    assert "_it.get('unbuilt') is True" in ast.unparse(first.test)

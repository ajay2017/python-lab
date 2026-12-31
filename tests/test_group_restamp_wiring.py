"""GroupReReadAfterTrade chunk 3 (lane A): the app.py wiring of `group_restamp.restamp`.

The engine (`stock_analyzer/group_restamp.py`) is pinned in tests/test_group_restamp.py. This file
pins the app.py end by AST (app.py is never imported): the trade path reads the group ONCE before it
publishes the budget and feeds both from that one read (B1), the publish re-stamps before the
post-pass and marks the cache only from an "ok" read, and the release path re-stamps only when the
memo's epoch is not the current one (B2). No network, no DB.
"""
from __future__ import annotations

import ast
import pathlib

import pytest

from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
_TREE = shared_tree(ROOT / "app.py")


def _fn(name):
    return next(n for n in ast.walk(_TREE) if isinstance(n, ast.FunctionDef) and n.name == name)


def _calls(node, dotted):
    return [n for n in ast.walk(node) if isinstance(n, ast.Call) and ast.unparse(n.func) == dotted]


def _names(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


# ── 1. the trade path: ONE read, before the publish, feeding both ───────────────────────────
def test_trade_path_reads_once_before_the_publish_and_feeds_both_from_it():
    fn = _fn("_refresh_portfolio_cache_after_trade")
    reads = _calls(fn, "group_cap.read")
    assert len(reads) == 1, "the post-trade group read is made once"
    publishes = _calls(fn, "_publish_new_position_budget")
    assert len(publishes) == 1
    assert reads[0].lineno < publishes[0].lineno

    kw = {k.arg: k.value for k in publishes[0].keywords}
    assert "restamp_read" in kw and isinstance(kw["restamp_read"], ast.Name)
    read_name = kw["restamp_read"].id

    # the read is assigned to that same name (inside its own try: a failure is None)
    assigns = [n for n in ast.walk(fn) if isinstance(n, ast.Assign) and n.value is reads[0]]
    assert len(assigns) == 1
    assert [t.id for t in assigns[0].targets if isinstance(t, ast.Name)] == [read_name]
    handler = next(n for n in ast.walk(fn) if isinstance(n, ast.Try) and assigns[0] in n.body)
    assert f"{read_name} = None" in ast.unparse(handler.handlers[0])

    # `_group_cap_cache` is published from that same name, never a second read
    cache_assigns = [
        n for n in ast.walk(fn) if isinstance(n, ast.Assign)
        and ast.unparse(n.targets[0]) == "st.session_state['_group_cap_cache']"
        and any(isinstance(c, ast.Call) and ast.unparse(c.func) == "group_cap_surfaces.cache_entry"
                for c in ast.walk(n.value))]
    assert len(cache_assigns) == 1
    entry = _calls(cache_assigns[0], "group_cap_surfaces.cache_entry")[0]
    assert isinstance(entry.args[0], ast.Name) and entry.args[0].id == read_name
    assert read_name in _names(cache_assigns[0].value.test)    # `... if <read> is not None else None`


# ── 2. the publish: re-stamp before the post-pass, marker only from an "ok" re-stamp ─────────
def test_publish_restamps_before_postpass_and_marks_only_under_the_marker():
    fn = _fn("_publish_new_position_budget")
    args = fn.args
    defaults = dict(zip([a.arg for a in args.args][-len(args.defaults):], args.defaults))
    assert "restamp_read" in defaults
    assert isinstance(defaults["restamp_read"], ast.Name) and defaults["restamp_read"].id == "_NO_RESTAMP"
    assert [a.arg for a in args.args][-2:] == ["restamp_read", "held_now"]   # A1 appended `held_now`

    restamps = _calls(fn, "group_restamp.restamp")
    postpasses = _calls(fn, "_budget_view.postpass")
    assert len(restamps) == 1 and len(postpasses) == 1
    assert restamps[0].lineno < postpasses[0].lineno

    # the re-stamp runs only when the keyword was wired (`restamp_read is not _NO_RESTAMP`)
    guard = next(n for n in ast.walk(fn) if isinstance(n, ast.If) and restamps[0] in ast.walk(n))
    assert "_NO_RESTAMP" in ast.unparse(guard.test) and "restamp_read" in ast.unparse(guard.test)

    # the marker: "ok" read AND an ok re-stamp
    marker_assigns = [n for n in ast.walk(fn) if isinstance(n, ast.Assign)
                      and any(isinstance(t, ast.Name) and t.id == "_marker" for t in n.targets)]
    assert len(marker_assigns) == 2 and ast.unparse(marker_assigns[0].value) == "False"
    marker_src = ast.unparse(marker_assigns[1].value)
    assert "'ok'" in marker_src and "restamp_read" in marker_src and "_r.get('ok') is True" in marker_src

    # "group_stamp_epoch" is assigned only under an `if _marker`, from the current epoch
    stamp_assigns = [n for n in ast.walk(fn) if isinstance(n, ast.Assign)
                     and "group_stamp_epoch" in ast.unparse(n.targets[0])]
    assert len(stamp_assigns) == 1
    assert ast.unparse(stamp_assigns[0].value) == "_coord_epoch()"
    guard = next(n for n in ast.walk(fn) if isinstance(n, ast.If) and stamp_assigns[0] in n.body)
    assert ast.unparse(guard.test) == "_marker"
    assert stamp_assigns[0].lineno > postpasses[0].lineno


def test_no_restamp_sentinel_is_a_module_level_object():
    nodes = [n for n in _TREE.body if isinstance(n, ast.Assign)
             and any(isinstance(t, ast.Name) and t.id == "_NO_RESTAMP" for t in n.targets)]
    assert len(nodes) == 1 and ast.unparse(nodes[0].value) == "object()"


# ── 3. the release path: B2, re-stamp only when the memo epoch is not the current one ────────
def test_release_path_restamps_only_in_the_memo_epoch_mismatch_branch():
    fn = _fn("_release_budget_allocation_ui")
    # the memo's epoch is read, and compared with the coordination epoch
    src = ast.unparse(fn)
    assert "_get_or_offline(_rl_memo, 'epoch')" in src
    reads = _calls(fn, "group_cap_surfaces.read_from_cache")
    assert len(reads) == 1
    # `restamp_read` is never a literal keyword of the publish call: it arrives only through `**kw`
    publishes = _calls(fn, "_publish_new_position_budget")
    assert len(publishes) == 1
    assert all(k.arg != "restamp_read" for k in publishes[0].keywords)
    splat = [k.value for k in publishes[0].keywords if k.arg is None]
    assert len(splat) == 1 and isinstance(splat[0], ast.Name)
    kw_name = splat[0].id
    # the only place that fills it is the branch guarded by the epoch comparison
    fills = [n for n in ast.walk(fn) if isinstance(n, ast.Assign)
             and ast.unparse(n.targets[0]) == f"{kw_name}['restamp_read']"]
    assert len(fills) == 1 and fills[0].value is reads[0]
    guard = next(n for n in ast.walk(fn) if isinstance(n, ast.If) and fills[0] in n.body)
    test_src = ast.unparse(guard.test)
    assert test_src.startswith("not (") and "_coord_epoch()" in test_src and "_rl_ep" in test_src
    assert "bool" in test_src                                   # a bool epoch is not an epoch
    assert fills[0].lineno > min(n.lineno for n in ast.walk(fn) if isinstance(n, ast.Assign)
                                 and ast.unparse(n.targets[0]) == "_rl_ep")
    # the kw dict starts empty (default = not wired = today's behaviour)
    init = [n for n in ast.walk(fn) if isinstance(n, ast.Assign)
            and ast.unparse(n.targets[0]) == kw_name and ast.unparse(n.value) == "{}"]
    assert len(init) == 1
    # the read of Home's group cache is read through the offline-aware helper, never a bare `or {}`
    assert "_get_or_offline(st.session_state, '_group_cap_cache')" in ast.unparse(reads[0])


def test_only_the_trade_and_release_paths_pass_restamp_read():
    passing = set()
    for fn in (n for n in ast.walk(_TREE) if isinstance(n, ast.FunctionDef)):
        for c in _calls(fn, "_publish_new_position_budget"):
            if any(k.arg == "restamp_read" for k in c.keywords):
                passing.add(fn.name)
    assert passing == {"_refresh_portfolio_cache_after_trade"}
    # ...and the release path supplies it only through the guarded dict (pinned above)
    rel = _fn("_release_budget_allocation_ui")
    assert "restamp_read" in ast.unparse(rel)


# ── review pin gaps (chunk 3 review notes 3) ────────────────────────────────────────────────
def test_trade_path_reads_the_group_after_the_epoch_bump():
    """The read and the cache's epoch come after `_bump_coord_epoch()`, so the marker and the
    `_group_cap_cache` entry share the post-trade epoch."""
    fn = _fn("_refresh_portfolio_cache_after_trade")
    bumps = [c.lineno for c in _calls(fn, "_bump_coord_epoch")]
    read = _calls(fn, "group_cap.read")[0].lineno
    entry = _calls(fn, "group_cap_surfaces.cache_entry")[0].lineno
    # the success-path bump is the one before the read (the outage / except bumps sit elsewhere)
    assert any(b < read for b in bumps)
    assert read < entry


def test_publish_returns_early_with_a_none_cache_when_the_restamp_gives_no_grow():
    fn = _fn("_publish_new_position_budget")
    src = ast.unparse(fn)
    i = src.index("group_restamp.restamp(")
    tail = src[i:i + 900]
    assert "is None" in tail
    j = tail.index("is None")
    seg = tail[j:j + 300]
    assert "st.session_state['_new_position_budget_cache'] = None" in seg
    assert "return" in seg

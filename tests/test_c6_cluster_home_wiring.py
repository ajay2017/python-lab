"""N1 C6 chunk 2 / C4a -- app.py wiring pins for the 🏠 Home correlated-group cap line.

No app.py import: AST only, and the tree is parsed INSIDE the test functions
through `tests._ast_cache.shared_tree` (never at module level).

The decision (the group, its weight against the cap, the wording) is in
stock_analyzer/group_cap.py and stock_analyzer/cluster_watch.py (tests/test_cluster_watch.py,
tests/test_group_cap_c4a.py). These tests pin only the wiring: the line is
`cluster_watch.group_line` over the read `group_cap_surfaces.read_from_cache` takes
from `_group_cap_cache`, the text reaches a plain st.caption inside the
placeholder's container, the placeholder sits after the leverage one, and
`_home_notice("cluster", ...)` is called.
"""
from __future__ import annotations

import ast
import pathlib

import pytest
from tests._ast_cache import shared_tree

pytestmark = [pytest.mark.fast, pytest.mark.xdist_group(name="c6_cluster_home_wiring_ast")]

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP_PY = _ROOT / "app.py"


def _app():
    tree = shared_tree(_APP_PY)
    src = _APP_PY.read_text(encoding="utf-8-sig")
    return tree, src


def _is_name_assign(node, name):
    return (isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == name for t in node.targets))


def _calls(tree, owner, attr):
    return [n for n in ast.walk(tree)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == attr and isinstance(n.func.value, ast.Name)
            and n.func.value.id == owner]


def _cluster_with(tree):
    hits = []
    for n in ast.walk(tree):
        if not isinstance(n, ast.With):
            continue
        for it in n.items:
            c = it.context_expr
            if (isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
                    and c.func.attr == "container"
                    and isinstance(c.func.value, ast.Name)
                    and c.func.value.id == "_alert_ph_cluster"):
                hits.append(n)
    return hits


def test_the_line_is_the_group_line_over_the_published_group_cap_read():
    tree, src = _app()
    feeder = [n for n in ast.walk(tree) if _is_name_assign(n, "_cl_text")]
    assert [ast.unparse(n.value) for n in feeder] == [
        "cluster_watch.group_line(group_cap_surfaces.read_from_cache("
        "_get_or_offline(st.session_state, '_group_cap_cache'), _today_et(), _coord_epoch(), "
        "missing_why=\"the group check didn't complete this run\"), "
        "budget=_get_or_offline(st.session_state, '_new_position_budget_cache'), today=_today_et())"]
    # the retired N1 C6 read (a matrix recomputation beside the cap's own read) is gone
    assert not [n for n in ast.walk(tree) if _is_name_assign(n, "_cl_weights")]
    assert not [n for n in ast.walk(tree) if _is_name_assign(n, "_cl_read")]


def test_its_text_reaches_a_plain_caption_inside_the_placeholder_container():
    tree, src = _app()
    assert len(_calls(tree, "cluster_watch", "group_line")) == 2   # Home + the 🕸 tab
    withs = _cluster_with(tree)
    assert len(withs) == 1
    body_src = "\n".join(ast.unparse(s) for s in withs[0].body)
    assert "st.caption(_cl_text.replace('$', '\\\\$'))" in body_src
    # navigation uses the _pending_page indirection, never nav_page
    assert "st.session_state['_pending_page'] = '🧩 Intelligence'" in body_src
    assert "nav_page" not in body_src.replace("_pending_page", "")
    # plain text only: no HTML, no colour in the block
    assert "unsafe_allow_html" not in ast.unparse(withs[0])


def test_no_unsafe_html_in_the_cluster_block_source():
    tree, src = _app()
    start = src.index("# ClusterWeightUncapped C4a: the correlated-group cap's decision on EVERY Home render")
    end = src.index('_home_notice("cluster", "caption")', start)
    block = src[start:end]
    assert "unsafe_allow_html" not in block
    assert "group_cap_surfaces.read_from_cache(" in block


def test_placeholder_is_declared_right_after_the_leverage_one():
    tree, _ = _app()
    for n in ast.walk(tree):
        body = getattr(n, "body", None)
        if not isinstance(body, list):
            continue
        for i, stmt in enumerate(body):
            if _is_name_assign(stmt, "_alert_ph_leverage"):
                assert i + 1 < len(body)
                assert _is_name_assign(body[i + 1], "_alert_ph_cluster"), (
                    "`_alert_ph_cluster = st.empty()` must be the statement right after "
                    "`_alert_ph_leverage = st.empty()`")
                nxt = body[i + 1]
                assert ast.unparse(nxt.value) == "st.empty()"
                return
    pytest.fail("_alert_ph_leverage declaration not found")


def test_home_notice_cluster_is_called_after_the_container_fill_at_caption_tier():
    tree, _ = _app()
    notice = [n for n in ast.walk(tree)
              if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
              and n.func.id == "_home_notice" and n.args
              and isinstance(n.args[0], ast.Constant) and n.args[0].value == "cluster"]
    assert len(notice) == 1
    assert [a.value for a in notice[0].args] == ["cluster", "caption"]
    withs = _cluster_with(tree)
    assert withs and notice[0].lineno > withs[0].lineno
    # the call sits OUTSIDE any If of its own: it is the statement right after the
    # container fill, in the same body (the line renders on every Home run)
    for n in ast.walk(tree):
        body = getattr(n, "body", None)
        if not isinstance(body, list):
            continue
        for i, stmt in enumerate(body):
            if isinstance(stmt, ast.Expr) and stmt.value is notice[0]:
                assert i > 0 and body[i - 1] is withs[0]
                return
    pytest.fail("the _home_notice('cluster', ...) statement was not found in a body")


def test_the_fill_sits_after_the_leverage_fill_and_the_publish_of_the_cache():
    tree, src = _app()
    lev_fill = src.index("with _alert_ph_leverage.container():")
    cluster_fill = src.index("with _alert_ph_cluster.container():")
    assert lev_fill < cluster_fill
    # the read comes from `_group_cap_cache`, which the synthesis block publishes earlier in the
    # same Home run (a failed read publishes None: the line then says the check couldn't run)
    read = src.index("cluster_watch.group_line(group_cap_surfaces.read_from_cache(")
    # pinned on HOME's synthesis publish (the `_gc_pub_read` one), not the trade republisher near
    # the top of the file, which also assigns `_group_cap_cache`
    publish = src.index("_gc_pub_read, day=_sig_now.date()")
    assert publish < read


def test_the_old_trim_sentence_is_gone_from_the_correlation_clusters_tab():
    _, src = _app()
    assert "trimming within your biggest cluster" not in src
    assert "To reduce clustered co-movement risk" not in src
    assert "No group decision: the app has no cap on correlated groups yet." not in src
    assert "this is awareness only." not in src


def test_cluster_watch_is_imported_in_app_py():
    tree, _ = _app()
    assert any(isinstance(n, ast.ImportFrom) and n.module == "stock_analyzer"
               and any(a.name == "cluster_watch" for a in n.names)
               for n in tree.body)

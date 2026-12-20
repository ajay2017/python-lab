"""N1 C6 chunk 2 -- app.py wiring pins for the 🏠 Home largest-correlated-group line.

No app.py import: AST only, and the tree is parsed INSIDE the test functions
through `tests._ast_cache.shared_tree` (never at module level).

The decision (which group, its strict combined weight, the wording) is in
stock_analyzer/cluster_watch.py and is tested in tests/test_cluster_watch.py.
These tests pin only the wiring: the read gets Home's own matrix / coverage /
unchecked list and a weights dict from port_df, the text reaches a plain
st.caption inside the placeholder's container, the placeholder sits after the
leverage one, and `_home_notice("cluster", ...)` is called.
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


def test_the_read_gets_homes_matrix_coverage_unchecked_and_a_port_df_weights_dict():
    tree, src = _app()
    calls = _calls(tree, "cluster_watch", "largest_cluster_read")
    assert len(calls) == 1
    args = [ast.unparse(a) for a in calls[0].args]
    assert args == ["corr_df", "_cl_weights", "_corr_cov", "_corr_unchecked"]
    # weights come from this render's port_df Weight (%), keyed by Ticker
    assigns = [n for n in ast.walk(tree) if _is_name_assign(n, "_cl_weights")]
    unparsed = [ast.unparse(n.value) for n in assigns]
    assert "dict(zip(port_df['Ticker'], port_df['Weight (%)']))" in unparsed
    # a failed weights build reads as unknown (None), never as an empty / zero mapping
    assert "None" in unparsed


def test_its_text_reaches_a_plain_caption_inside_the_placeholder_container():
    tree, src = _app()
    assert len(_calls(tree, "cluster_watch", "cluster_read_text")) == 1
    withs = _cluster_with(tree)
    assert len(withs) == 1
    body_src = "\n".join(ast.unparse(s) for s in withs[0].body)
    assert "st.caption(_cl_text)" in body_src
    # navigation uses the _pending_page indirection, never nav_page
    assert "st.session_state['_pending_page'] = '🧩 Intelligence'" in body_src
    assert "nav_page" not in body_src.replace("_pending_page", "")
    # plain text only: no HTML, no colour in the block or its feeder lines
    assert "unsafe_allow_html" not in body_src
    assert "unsafe_allow_html" not in ast.unparse(withs[0])
    # the _cl_text feeder is the pure text builder over the read
    feeder = [n for n in ast.walk(tree) if _is_name_assign(n, "_cl_text")]
    assert [ast.unparse(n.value) for n in feeder] == [
        "cluster_watch.cluster_read_text(_cl_read)"]


def test_no_unsafe_html_in_the_cluster_block_source():
    tree, src = _app()
    start = src.index("# N1 C6: the largest correlated group, one awareness line")
    end = src.index('_home_notice("cluster", "caption")', start)
    block = src[start:end]
    assert "unsafe_allow_html" not in block
    assert "_corr_cov" in block and "_corr_unchecked" in block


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


def test_the_fill_sits_after_the_leverage_fill_and_the_read_follows_the_synth_paths():
    tree, src = _app()
    lev_fill = src.index("with _alert_ph_leverage.container():")
    cluster_fill = src.index("with _alert_ph_cluster.container():")
    assert lev_fill < cluster_fill
    # both memo paths assign the inputs earlier in the file than the read
    read = src.index("cluster_watch.largest_cluster_read(")
    assert src.index("_corr_unchecked      = _b.get(\"_corr_unchecked\")") < read
    assert src.index("_corr_unchecked = _crb[\"corr_unchecked\"]") < read


def test_the_old_trim_sentence_is_gone_from_the_correlation_clusters_tab():
    _, src = _app()
    assert "trimming within your biggest cluster" not in src
    assert "To reduce clustered co-movement risk" not in src
    assert "No group decision: the app has no cap on correlated groups yet." in src
    assert "this is awareness only." not in src


def test_cluster_watch_is_imported_in_app_py():
    tree, _ = _app()
    assert any(isinstance(n, ast.ImportFrom) and n.module == "stock_analyzer"
               and any(a.name == "cluster_watch" for a in n.names)
               for n in tree.body)

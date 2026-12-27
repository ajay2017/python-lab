"""A7 C2g (ScanDropUnnamed, Scanner leg): source / AST pins for the app.py wiring.

The pure `scan_coverage.empty_scan_line` is unit-tested in tests/test_scan_coverage.py; this file
pins the two ends in app.py (the call and that its line is rendered):

* the Scanner page's empty-scan branch and Home's Refresh Signals empty branch each render
  `scan_coverage.empty_scan_line(...)` (st.error / st.warning) with their own button label;
  both old literals are gone;
* the Scanner page's "All Results" block reads `scan_coverage.sector_view(` from the UNFILTERED
  `st.session_state.scanner_results` (never `filtered`), surface SCANNER, and renders its `line`
  with st.caption right after the "All Results" subheader.
"""
import ast
from pathlib import Path

import pytest

from tests._ast_cache import shared_tree, source_segment

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
_APP_PATH = ROOT / "app.py"
_APP = _APP_PATH.read_text(encoding="utf-8")
_TREE = shared_tree(_APP_PATH)

_OLD_SCANNER = "Scan returned no results. Check connection."
_OLD_HOME = "Scanner returned no results — check your connection and try again."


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


def _attr_calls(root, base, attr):
    return [n for n in ast.walk(root) if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute) and n.func.attr == attr
            and isinstance(n.func.value, ast.Name) and n.func.value.id == base]


def _kw(call):
    return {k.arg: ast.unparse(k.value) for k in call.keywords}


def _rendered_by(call_root, outer_attr):
    """The `st.<outer_attr>(...)` Call whose first argument is exactly `call_root`."""
    for n in ast.walk(_TREE):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr == outer_attr and isinstance(n.func.value, ast.Name)
                and n.func.value.id == "st" and n.args and n.args[0] is call_root):
            return n
    return None


def _empty_calls():
    calls = _attr_calls(_TREE, "scan_coverage", "empty_scan_line")
    return {ast.unparse(c.args[0]): c for c in calls}


# ─────────────────────────────── the old literals ────────────────────────────────────────
def test_both_old_no_results_strings_are_gone():
    assert _OLD_SCANNER not in _APP
    assert _OLD_HOME not in _APP


# ─────────────────────────────── the two empty branches ──────────────────────────────────
def test_exactly_two_empty_scan_line_calls_one_per_surface():
    calls = _attr_calls(_TREE, "scan_coverage", "empty_scan_line")
    assert len(calls) == 2
    assert set(_empty_calls()) == {"results_df", "_fresh_results"}


def test_scanner_empty_branch_renders_the_line_with_st_error_and_its_button_label():
    call = _empty_calls()["results_df"]
    kw = _kw(call)
    assert kw["retry"] == "'🔍 Scan Now'"
    assert kw["prior_shown"] == "st.session_state.scanner_results is not None"
    assert _rendered_by(call, "error") is not None
    # the call sits on the Scanner page, inside the `run_scan` branch's else
    assert call in list(ast.walk(_page_block()))
    assert 'run_scan = st.button("🔍 Scan Now"' in _page_src()


def test_home_empty_branch_renders_the_line_with_st_warning_and_its_button_label():
    call = _empty_calls()["_fresh_results"]
    # Home has no selection control: an empty request reads "the scan list was empty" (review)
    assert _kw(call) == {"retry": "'🔄 Refresh Signals'", "selectable": "False"}
    assert _rendered_by(call, "warning") is not None
    assert '"🔄 Refresh Signals",' in _APP
    assert call not in list(ast.walk(_page_block()))


def test_the_scanner_empty_branch_does_not_replace_the_older_frame():
    """The older frame stays below on an empty re-scan, which is what `prior_shown` states:
    `_set_scanner_results` is only called on the non-empty path."""
    runs = [n for n in ast.walk(_page_block()) if isinstance(n, ast.If)
            and ast.unparse(n.test) == "run_scan"]
    assert len(runs) == 1
    inner = [n for n in runs[0].body if isinstance(n, ast.If)
             and ast.unparse(n.test) == "not results_df.empty"]
    assert len(inner) == 1
    assert "_set_scanner_results" in ast.unparse(ast.Module(body=inner[0].body, type_ignores=[]))
    assert "_set_scanner_results" not in ast.unparse(
        ast.Module(body=inner[0].orelse, type_ignores=[]))


# ─────────────────────────────── the not-ranked caption ──────────────────────────────────
def test_scanner_page_reads_sector_view_from_the_unfiltered_frame():
    calls = _attr_calls(_page_block(), "scan_coverage", "sector_view")
    assert len(calls) == 1
    call = calls[0]
    assert ast.unparse(call.args[0]) == "st.session_state.scanner_results"
    kw = _kw(call)
    assert kw["surface"] == "scan_coverage.SURFACE_SCANNER"
    assert "universe_all" in kw
    for node in ast.walk(call):
        assert not (isinstance(node, ast.Name) and node.id == "filtered")


def test_not_ranked_line_is_rendered_with_st_caption_right_after_the_all_results_subheader():
    block = _results_block()
    body = block.body
    sub_idx = [i for i, s in enumerate(body)
               if isinstance(s, ast.Expr) and isinstance(s.value, ast.Call)
               and ast.unparse(s.value.func) == "st.subheader"
               and "All Results" in ast.unparse(s.value)]
    assert len(sub_idx) == 1
    i = sub_idx[0]
    nxt = body[i + 1]
    assert isinstance(nxt, ast.Assign) and "scan_coverage.sector_view(" in ast.unparse(nxt)
    var = ast.unparse(nxt.targets[0])
    after = body[i + 2]
    assert isinstance(after, ast.If) and ast.unparse(after.test) == f"{var}['line']"
    assert [ast.unparse(s) for s in after.body] == [f"st.caption({var}['line'])"]

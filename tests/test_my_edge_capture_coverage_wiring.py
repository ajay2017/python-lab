"""EnterNow (lane B engine, owner E2 2026-12-29), lane A app.py leg: 🎯 My Edge → 🧭 Self vs
Engine shows the capture-coverage line from `self_track_record.capture_coverage_caption`.

`n_coverage_limited` no longer counts buys whose Grow read / checks couldn't run at capture;
those are `n_coverage_capture`, shown (not graded) through this caption. Without the call
they would vanish from the page with no line. AST / source pins only (no test imports app.py).
"""
import ast
import pathlib

import pytest

from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

_APP = pathlib.Path(__file__).resolve().parents[1] / "app.py"
_TREE = shared_tree(_APP)


def _calls(name):
    return [n for n in ast.walk(_TREE) if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute) and n.func.attr == name]


def test_self_vs_engine_calls_capture_coverage_caption_once_with_the_summary_count():
    calls = _calls("capture_coverage_caption")
    assert len(calls) == 1
    c = calls[0]
    assert ast.unparse(c.func.value) == "_stv"
    assert [ast.unparse(a) for a in c.args] == ["_stv_summary.get('n_coverage_capture')"]


def test_the_caption_renders_only_when_present_and_sits_after_the_coverage_limited_line():
    call = _calls("capture_coverage_caption")[0]
    # the assignment target, then an `if <target>: st.caption(<target>)`
    assigns = [n for n in ast.walk(_TREE) if isinstance(n, ast.Assign) and n.value is call]
    assert len(assigns) == 1
    name = assigns[0].targets[0].id
    ifs = [n for n in ast.walk(_TREE) if isinstance(n, ast.If)
           and isinstance(n.test, ast.Name) and n.test.id == name]
    assert len(ifs) == 1
    body = ifs[0].body
    assert len(body) == 1 and ast.unparse(body[0]) == f"st.caption({name})"
    # placed after the Buy-Side n_coverage_limited caption, before the D5(ii) rule-change line
    lim = [n for n in ast.walk(_TREE) if isinstance(n, ast.If)
           and "_stv_summary['n_coverage_limited']" in ast.unparse(n.test)]
    assert len(lim) == 1
    rr = _calls("rule_reclassified_caption")
    assert len(rr) == 1
    assert lim[0].lineno < call.lineno < rr[0].lineno

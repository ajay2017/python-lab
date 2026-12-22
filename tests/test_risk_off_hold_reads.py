"""RiskOffHoldReadAsReduceCall (M · money, logged 2026-12-22 from an owner SNDK screenshot).

RiskOffRepeatsAfterLog C1 (`5ed4da68`) merges hold entries (kind `risk_off_done`: a name whose
risk-off trim is done, or held across sessions since C2) into `_reduce_calls` so adds stay paused.
Every reader must split them out: a hold entry is NOT a reduce / exit call. Four app.py readers
missed it, so 📈 Analysis's Decision line read "No add today — SNDK has an open Reduce/Exit call."
for a name with no open sell call. These tests pin the one helper every reader goes through.
"""
import ast
from pathlib import Path

from stock_analyzer import risk_off_session as ros
from tests._ast_cache import shared_tree
from tests.test_buy_decision import TICKER, _decide, _held_book, _rv

_APP = Path(__file__).parent.parent / "app.py"
_TREE = shared_tree(_APP)

_HOLD = {"ticker": "SNDK", "kind": ros.HOLD_KIND, "action": ros.HOLD_ACTION}
_TRIM = {"ticker": "OKTA", "kind": "risk_off_derisk", "action": "TRIM — Risk-Off"}
_EXIT = {"ticker": "SNOW", "kind": "deterioration", "action": "EXIT"}


def test_a_hold_entry_is_no_reduce_call():
    assert ros.active_reduce_call({"SNDK": _HOLD}, "SNDK") is None


def test_a_real_reduce_or_exit_call_is_returned():
    calls = {"OKTA": _TRIM, "SNOW": _EXIT, "SNDK": _HOLD}
    assert ros.active_reduce_call(calls, "OKTA") is _TRIM
    assert ros.active_reduce_call(calls, "snow") is _EXIT       # ticker case and space folded
    assert ros.active_reduce_call(calls, " snow ") is _EXIT


def test_a_name_with_no_entry_or_an_unreadable_map_is_none():
    assert ros.active_reduce_call({"OKTA": _TRIM}, "META") is None
    assert ros.active_reduce_call(None, "OKTA") is None
    assert ros.active_reduce_call([], "OKTA") is None
    assert ros.active_reduce_call({"OKTA": _TRIM}, None) is None


def test_the_helper_never_raises_on_odd_entries():
    assert ros.active_reduce_call({"OKTA": None}, "OKTA") is None
    assert ros.active_reduce_call({"OKTA": "TRIM"}, "OKTA") == "TRIM"   # a legacy non-dict entry is a call


# ── wiring pins: app.py is never imported, so the readers are pinned by AST ──
def _fn(name):
    for n in ast.walk(_TREE):
        if isinstance(n, ast.FunctionDef) and n.name == name:
            return n
    raise AssertionError(f"{name} not in app.py")


def _is_active_call(node):
    return (isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "active_reduce_call"
            and getattr(getattr(node.func, "value", None), "id", None) == "risk_off_session")


def test_decision_view_inputs_reads_the_active_reduce_call():
    fn = _fn("_decision_view_inputs")
    assigns = [n for n in ast.walk(fn) if isinstance(n, ast.Assign)
               and any(getattr(t, "id", None) == "_vi_reduce" for t in n.targets)]
    assert len(assigns) == 1
    assert any(_is_active_call(c) for c in ast.walk(assigns[0].value))


def test_earnings_flag_tests_the_active_call_not_map_membership():
    flags = [n for n in ast.walk(_TREE) if isinstance(n, ast.Assign)
             and any(getattr(t, "id", None) == "_flag" for t in n.targets)
             and isinstance(n.value, ast.IfExp)
             and isinstance(n.value.body, ast.Constant) and n.value.body.value == "🚫"]
    assert len(flags) == 1
    assert _is_active_call(flags[0].value.test)
    assert "_ct in _sm_reduce_map" not in ast.unparse(_TREE)


def test_the_earnings_legend_caption_tests_the_active_call_too():
    src = ast.unparse(_TREE)
    assert "any((_ct in _sm_reduce_map" not in src
    assert "any((risk_off_session.active_reduce_call(_sm_reduce, _ct)" in src


def test_research_view_with_no_open_call_never_says_reduce_exit():
    # a held name whose only entry is a hold item: the page passes reduce_call=False
    d = _decide(book=_held_book())
    v = _rv(d, reduce=False)
    assert "open Reduce/Exit call" not in (v["title"] or "")
    assert "open Reduce/Exit call" not in (v["body"] or "")
    assert _rv(d, reduce=True)["title"] == f"No add today — {TICKER} has an open Reduce/Exit call."

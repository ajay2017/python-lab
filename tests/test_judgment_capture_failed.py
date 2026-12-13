"""R7 C11 JudgeOpinionsPartialFresh: a failed witness build is recorded by name so The
Judge can say its verdict leaves that witness out (a partial set no longer reads complete).

Pure helpers in `judgment_opinion` + AST wiring pins on app.py (no test imports app.py)."""
import ast
from pathlib import Path

import pytest

from stock_analyzer import coord_freshness as cf
from stock_analyzer import judgment_opinion as jo
from tests._ast_cache import parse_file_cached

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent


# ── pure helpers ─────────────────────────────────────────────────────────────
def test_record_appends_in_order_and_dedupes():
    assert jo.record_capture_failure([], ["concentration_gate"]) == ["concentration_gate"]
    got = jo.record_capture_failure(["concentration_gate"], ["fragility_gauge", "concentration_gate"])
    assert got == ["concentration_gate", "fragility_gauge"]


def test_record_never_mutates_and_treats_none_as_empty():
    start = ["a"]
    out = jo.record_capture_failure(start, ["b"])
    assert start == ["a"] and out == ["a", "b"] and out is not start
    assert jo.record_capture_failure(None, ["b"]) == ["b"]
    assert jo.record_capture_failure(None, []) == []


def test_note_is_none_when_nothing_failed_or_offline():
    assert jo.capture_failed_note(None) is None
    assert jo.capture_failed_note([]) is None
    assert jo.capture_failed_note(()) is None


def test_note_names_the_witnesses_with_the_plan_wording():
    assert jo.capture_failed_note(["concentration_gate"]) == (
        "This run couldn't capture: concentration_gate. "
        "The verdict below leaves them out.")
    assert jo.capture_failed_note(["concentration_gate", "fragility_gauge"]) == (
        "This run couldn't capture: concentration_gate, fragility_gauge. "
        "The verdict below leaves them out.")


def test_note_without_a_verdict_drops_the_leaves_them_out_sentence():
    assert jo.capture_failed_note(["fragility_gauge"], verdict_shown=False) == (
        "This run couldn't capture: fragility_gauge.")
    assert jo.capture_failed_note([], verdict_shown=False) is None


def test_the_page_passes_whether_a_verdict_is_shown():
    src = ast.unparse(_tree())
    assert "verdict_shown=_jo_today is not None and len(_jo_today) > 0" in src


def test_batch_witnesses_are_the_five_sources_the_batch_builds():
    assert jo.BATCH_WITNESSES == (
        "fragility_gauge", "exit_advisor", "composite_score",
        "scanner_momentum", "verdict_reconciliation")
    assert jo.CONCENTRATION_WITNESS == "concentration_gate"


# ── registry (CLAUDE.md coordination rules) ──────────────────────────────────
def test_key_is_registered_like_the_opinions_list():
    a = cf.PORTFOLIO_DEPENDENT_KEYS["_judgment_opinions_today"]
    b = cf.PORTFOLIO_DEPENDENT_KEYS["_judgment_capture_failed"]
    assert (b["producer"], b["tier"]) == (a["producer"], a["tier"])
    assert b.get("why")
    assert "_judgment_capture_failed" in cf.SURFACE_KEYS["judge"]
    assert cf._DIMENSION_LABELS["_judgment_capture_failed"] == cf._DIMENSION_LABELS[
        "_judgment_opinions_today"]


# ── app.py wiring ────────────────────────────────────────────────────────────
_TREE = None


def _tree():
    global _TREE
    if _TREE is None:
        _TREE = parse_file_cached(ROOT / "app.py")
    return _TREE


def _handlers_recording(witness_const):
    """`except` handlers whose body records `witness_const` into the failed list."""
    out = []
    for n in ast.walk(_tree()):
        if isinstance(n, ast.ExceptHandler):
            src = ast.unparse(n)
            if "_judgment_capture_failed" in src and witness_const in src:
                out.append(n)
    return out


def test_the_list_resets_beside_the_opinions_list():
    assigns = [n for n in ast.walk(_tree()) if isinstance(n, ast.Assign)
               and ast.unparse(n.targets[0]) in (
                   "st.session_state['_judgment_opinions_today']",
                   "st.session_state['_judgment_capture_failed']")]
    # the reset is the assignment whose value is the empty list
    by_key = {ast.unparse(a.targets[0]): a for a in assigns if ast.unparse(a.value) == "[]"}
    assert ast.unparse(by_key["st.session_state['_judgment_capture_failed']"].value) == "[]"
    assert ast.unparse(by_key["st.session_state['_judgment_opinions_today']"].value) == "[]"
    # adjacent lines: reset together, once per Home run
    gap = abs(by_key["st.session_state['_judgment_capture_failed']"].lineno
              - by_key["st.session_state['_judgment_opinions_today']"].lineno)
    assert gap <= 2


def test_both_witness_builds_record_a_failure_and_none_is_a_bare_pass():
    assert len(_handlers_recording("CONCENTRATION_WITNESS")) == 1
    assert len(_handlers_recording("BATCH_WITNESSES")) == 1
    for n in ast.walk(_tree()):
        if isinstance(n, ast.Try) and "build_opinion" in ast.unparse(n):
            for h in n.handlers:
                assert not (len(h.body) == 1 and isinstance(h.body[0], ast.Pass)), (
                    "a witness build's except must record the failure, never pass")


def test_save_still_precedes_append_no_reorder():
    src = ast.unparse(_tree())
    i = src.index("db.save_judgment_opinions_batch([_jo_conc_opinion])")
    assert src.index("_judgment_opinions_today'].append(_jo_conc_opinion)") > i


def test_the_judge_page_shows_the_note_from_the_pure_builder():
    assert "judgment_opinion.capture_failed_note" in ast.unparse(_tree()) or \
        "_jo_capture_failed_note" in ast.unparse(_tree())
    src = ast.unparse(_tree())
    assert "_get_or_offline(st.session_state, '_judgment_capture_failed')" in src

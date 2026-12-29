"""S6 card leg (UntimedFillDoubleCounted, lane A): app.py's wiring of the BUY confirm card's untimed-fill note.

The decision lives in `stock_analyzer.sync_timing.untimed_buy_note_for_entry` (tested in its own file); no
test imports app.py. These are AST / source pins over app.py (through `tests._ast_cache.shared_tree`):

* the card calls the `_for_entry` wrapper once, inside `if _pending_buy:`, after the budget preview, with the
  SAME cash stamp the preview read (`_pb_nc["budget_inputs"]["cash_as_of"]`) and the staged record's fields;
* it is guarded by the staged `hand_entry` flag, which the staging site sets from `not _is_broker_trade` and
  which never enters the record sent to `db.save_trade`;
* app.py carries no note text and never calls the un-wrapped helper; the note's `$` is escaped;
* Cancel on the BUY card restores notes, trigger and thesis (owner Q3, 2026-12-28).
"""
import ast
import pathlib
import re

import pytest

from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parents[1]
_APP = _ROOT / "app.py"
_TREE = shared_tree(_APP)
_SRC = _APP.read_text(encoding="utf-8")

_FOR_ENTRY = "untimed_buy_note_for_entry"


def _fname(call):
    f = call.func
    return f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else None)


def _calls(node, name):
    return [n for n in ast.walk(node) if isinstance(n, ast.Call) and _fname(n) == name]


def _u(node):
    return ast.unparse(node)


def _pending_buy_block():
    hits = [n for n in ast.walk(_TREE)
            if isinstance(n, ast.If) and isinstance(n.test, ast.Name) and n.test.id == "_pending_buy"]
    assert len(hits) == 1, len(hits)
    return hits[0]


def _the_call():
    calls = _calls(_TREE, _FOR_ENTRY)
    assert len(calls) == 1, len(calls)
    return calls[0]


def _cancel_branch():
    hits = []
    for n in ast.walk(_TREE):
        if isinstance(n, ast.If) and isinstance(n.test, ast.Call):
            for k in n.test.keywords:
                if (k.arg == "key" and isinstance(k.value, ast.Constant)
                        and k.value.value == "_tj_cancel_buy"):
                    hits.append(n)
    assert len(hits) == 1, len(hits)
    return hits[0]


def _session_assign(node, key):
    """The Assign nodes under `node` that store st.session_state[key]."""
    out = []
    for n in ast.walk(node):
        if isinstance(n, ast.Assign):
            for t in n.targets:
                if (isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant)
                        and t.slice.value == key and "session_state" in _u(t.value)):
                    out.append(n)
    return out


# 1 ── the call sits on the BUY confirm card, after the preview, on the preview's own cash stamp
def test_the_card_calls_the_wrapper_once_inside_the_buy_block_after_the_preview():
    block = _pending_buy_block()
    call = _the_call()
    assert call in list(ast.walk(block))
    prev = _calls(block, "buy_preview")
    assert len(prev) == 1
    assert call.lineno > prev[0].lineno


def test_the_call_reads_the_previews_cash_stamp_and_the_staged_records_fields():
    call = _the_call()
    assert len(call.args) == 6
    assert _u(call.args[5]) == "_pb_nc['budget_inputs']['cash_as_of']"
    assert "_pending_buy" in _u(call.args[3]) and "traded_at" in _u(call.args[3])
    assert "_pending_buy" in _u(call.args[4]) and "fill_time_typed" in _u(call.args[4])
    assert {k.arg for k in call.keywords} == {"notes", "broker_txn_id"}
    assert "fmt_usd" not in {k.arg for k in call.keywords}


def test_the_preview_cash_holder_is_initialised_before_its_try():
    block = _pending_buy_block()
    inits = [n for n in ast.walk(block) if isinstance(n, ast.Assign)
             and any(isinstance(t, ast.Name) and t.id == "_pb_nc" for t in n.targets)
             and isinstance(n.value, ast.Constant) and n.value.value is None]
    assert len(inits) == 1
    prev = _calls(block, "buy_preview")[0]
    assert inits[0].lineno < prev.lineno


# 2 ── hand entries only; the flag rides the staged dict, never the record
def test_the_call_is_guarded_by_the_staged_hand_entry_flag():
    block = _pending_buy_block()
    call = _the_call()
    guards = [n for n in ast.walk(block) if isinstance(n, ast.If) and call in list(ast.walk(n))
              and "hand_entry" in _u(n.test)]
    assert guards, "the wrapper call is not under a hand_entry guard"
    g = _u(guards[-1].test)
    assert ".get('hand_entry') is True" in g
    # the flag is read off the staged BUY entry dict
    assigns = [n for n in ast.walk(block) if isinstance(n, ast.Assign)
               and "_tj_pending_entry_buy" in _u(n.value)]
    assert assigns, "the card does not read _tj_pending_entry_buy"


def test_the_staging_site_sets_hand_entry_from_not_is_broker_trade():
    sets = []
    for n in ast.walk(_TREE):
        if isinstance(n, ast.Assign):
            for t in n.targets:
                if (isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant)
                        and t.slice.value == "hand_entry"):
                    sets.append((t, n))
    assert len(sets) == 1
    t, n = sets[0]
    assert _u(t.value) == "_entry_stage"
    assert _u(n.value) == "not _is_broker_trade"
    # set before the BUY / SELL stores read it, in the same block
    stores = _session_assign(_TREE, "_tj_pending_entry_buy")
    assert stores and all(n.lineno < s.lineno for s in stores)


def test_hand_entry_never_enters_the_saved_record():
    consts = [n for n in ast.walk(_TREE) if isinstance(n, ast.Constant) and n.value == "hand_entry"]
    # exactly two uses: the staging subscript and the card's .get guard
    assert len(consts) == 2, len(consts)
    for n in ast.walk(_TREE):
        if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant) \
                and n.slice.value == "hand_entry":
            assert _u(n.value) != "record"
        if isinstance(n, ast.Dict):
            assert "hand_entry" not in [getattr(k, "value", None) for k in n.keys]


# 3 ── no note text, no un-wrapped helper in app.py
def test_app_never_calls_the_unwrapped_helper_and_carries_no_note_text():
    assert not _calls(_TREE, "untimed_buy_note")
    assert "UNTIMED_BUY_NOTE" not in _SRC
    # No copy of the note: none of the engine constant's own fixed fragments (the text
    # between its {placeholders}) appears in app.py; a paraphrase in the User Guide is fine.
    from stock_analyzer.sync_timing import UNTIMED_BUY_NOTE
    frags = [f for f in re.split(r"\{[a-z_]+\}", UNTIMED_BUY_NOTE) if len(f) >= 20]
    assert frags
    for frag in frags:
        assert frag not in _SRC, frag


# 4 ── the note's $ is escaped
def test_the_rendered_note_escapes_dollar_signs():
    block = _pending_buy_block()
    infos = []
    for n in ast.walk(block):
        if isinstance(n, ast.Call) and _fname(n) == "info" and len(n.args) == 1:
            a = n.args[0]
            if (isinstance(a, ast.Call) and isinstance(a.func, ast.Attribute)
                    and a.func.attr == "replace" and isinstance(a.func.value, ast.Name)
                    and a.func.value.id == "_pb_s6"):
                infos.append(a)
    assert len(infos) == 1
    a = infos[0]
    assert [c.value for c in a.args] == ["$", "\\$"]
    # and that name is what the wrapper call was assigned to
    assigns = [n for n in ast.walk(block) if isinstance(n, ast.Assign) and n.value is _the_call()]
    assert assigns and assigns[0].targets[0].id == "_pb_s6"


# 5 ── Cancel restores what the owner typed
def test_buy_cancel_restores_notes_trigger_and_thesis():
    br = _cancel_branch()
    prefills = _session_assign(br, "_tj_prefill")
    assert len(prefills) == 1
    d = prefills[0].value
    assert isinstance(d, ast.Dict)
    keys = [k.value for k in d.keys]
    for want in ("ticker", "action", "shares", "price", "trigger", "notes", "user_thesis"):
        assert want in keys, want
    vals = {k.value: _u(v) for k, v in zip(d.keys, d.values)}
    # the record stores the selectbox value under `trigger_type` (not `trigger`)
    assert vals["trigger"] == "_pending_buy.get('trigger_type') or 'MANUAL'"
    assert vals["notes"] == "_pb_notes or ''"
    assert vals["user_thesis"] == "_pb_thesis or ''"
    seed = _session_assign(br, "_tj_thesis_seed")
    pend = _session_assign(br, "_tj_thesis_seed_pending")
    assert len(seed) == 1 and len(pend) == 1
    assert _u(seed[0].value) == "_pb_thesis or ''"
    assert isinstance(pend[0].value, ast.Constant) and pend[0].value.value is True
    # the BUY cancel only: it must not be the SELL cancel
    assert "_tj_pending_buy" in _u(br)
    assert "_tj_pending_sell" not in _u(br)

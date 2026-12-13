"""R7 C8 (TJDup f/u 2): a duplicate check that RAISED reads as its own info finding,
distinct from "the journal couldn't be read"; it never blocks the save."""
from stock_analyzer import trade_confirm as tc


def test_check_error_shape():
    assert tc.check_error() == {"state": "error", "hard": [], "matches": []}


def test_check_error_text_is_exact():
    assert tc.TITLE_CHECK_ERROR == (
        "Couldn't check for a duplicate: the check itself failed. "
        "Look at the trade history before confirming.")


def test_gate_for_check_error_is_one_info_block_that_never_blocks():
    g = tc.confirm_gate(tc.check_error())
    assert g["hard"] is False
    assert g["needs_tick"] is False
    assert g["tick_label"] == ""
    assert g["blocks"] == [{"level": "info", "title": tc.TITLE_CHECK_ERROR, "lines": []}]


def test_check_error_differs_from_unreadable_journal():
    assert tc.confirm_gate(tc.check_error()) != tc.confirm_gate(None)
    assert tc.confirm_gate(None)["blocks"][0]["title"] == tc.TITLE_UNCHECKED


def test_check_error_keeps_entry_findings_appended():
    ef = [{"kind": "x", "severity": "tick", "text": "Check the time"}]
    g = tc.confirm_gate(tc.check_error(), entry_findings=ef)
    assert g["blocks"][0]["title"] == tc.TITLE_CHECK_ERROR
    assert g["needs_tick"] is True      # the entry tick still applies; the dup finding adds none
    assert g["hard"] is False

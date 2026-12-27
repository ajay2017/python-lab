"""A8 R1 / C2-1: ``verdict_distance`` is the pure Buy-line / held-line distance math.

``compute`` (the old "What would change this signal?" tier ladder and pillar levers) was deleted
in A8 C2-1: 📈 Analysis now reads ``research_report.change_lines``, the same code path as the
report. The boundary helpers (``buy_boundary`` / ``held_boundaries`` / ``buy_line`` /
``held_lines``) are tested in ``tests/test_c1a_report_plumbing.py``; the wiring pins for the
Analysis expander are in ``tests/test_change_lines_n1.py``.
"""
from __future__ import annotations

import pathlib
import sys

from stock_analyzer import constants as C
from stock_analyzer import verdict_distance as vd

_ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_compute_is_gone():
    assert not hasattr(vd, "compute")


def test_module_uses_the_constants_module_values():
    assert vd.COMPOSITE_BUY is C.COMPOSITE_BUY
    assert vd.COMPOSITE_SELL is C.COMPOSITE_SELL
    assert vd.COMPOSITE_HOLD is C.COMPOSITE_HOLD
    assert vd.COMPOSITE_STRONG_BUY is C.COMPOSITE_STRONG_BUY


def test_module_is_a_gate_file():
    sys.path.insert(0, str(_ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/verdict_distance.py" in p._GATE_FILES

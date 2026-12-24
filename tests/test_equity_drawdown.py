"""Tests for stock_analyzer.equity_drawdown (LeverageLimits C0, 2026-12-24): the flow-adjusted
equity series moved unchanged out of the retired leverage_giveback module."""
import ast
import math
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import equity_drawdown as ED

pytestmark = pytest.mark.fast

_SRC = Path(__file__).resolve().parent.parent / "stock_analyzer" / "equity_drawdown.py"


def _rows(*pairs):
    return [{"snapshot_date": d, "net_equity": e} for d, e in pairs]


def test_none_flows_is_unchecked_and_passes_raw_equity_through():
    adjusted, flows_checked = ED.flow_adjusted_equity_series(
        _rows(("2026-09-10", 1000.0), ("2026-09-11", 900.0)), None)
    assert flows_checked is False
    assert adjusted == [1000.0, 900.0]


def test_empty_flows_is_checked_and_unadjusted():
    adjusted, flows_checked = ED.flow_adjusted_equity_series(
        _rows(("2026-09-10", 1000.0), ("2026-09-11", 900.0)), [])
    assert flows_checked is True
    assert adjusted == [1000.0, 900.0]


def test_empty_rows():
    assert ED.flow_adjusted_equity_series([], None) == ([], False)
    assert ED.flow_adjusted_equity_series([], []) == ([], True)


def test_withdrawal_is_added_back_from_its_date_on():
    rows = _rows(("2026-09-10", 10000.0), ("2026-09-11", 9900.0), ("2026-09-15", 8000.0))
    flows = [{"flow_date": "2026-09-14", "flow_type": "withdrawal", "amount": 2000.0}]
    adjusted, _ = ED.flow_adjusted_equity_series(rows, flows)
    assert adjusted == [10000.0, 9900.0, 10000.0]


def test_deposit_boost_is_removed_from_its_date_on():
    rows = _rows(("2026-09-10", 10000.0), ("2026-09-14", 12000.0), ("2026-09-15", 11000.0))
    flows = [{"flow_date": "2026-09-14", "flow_type": "Deposit", "amount": 2000.0}]
    adjusted, _ = ED.flow_adjusted_equity_series(rows, flows)
    assert adjusted == [10000.0, 10000.0, 9000.0]


def test_flow_on_or_before_the_window_start_is_not_counted():
    rows = _rows(("2026-09-10", 10000.0), ("2026-09-11", 10000.0))
    flows = [{"flow_date": "2026-09-10", "flow_type": "deposit", "amount": 500.0},
             {"flow_date": "2026-09-01", "flow_type": "withdrawal", "amount": 700.0}]
    adjusted, _ = ED.flow_adjusted_equity_series(rows, flows)
    assert adjusted == [10000.0, 10000.0]


def test_baseline_unknown_and_unreadable_flows_are_excluded_never_guessed():
    rows = _rows(("2026-09-10", 10000.0), ("2026-09-12", 10000.0))
    flows = [{"flow_date": "2026-09-11", "flow_type": "baseline", "amount": 999.0},
             {"flow_date": "2026-09-11", "flow_type": "transfer", "amount": 999.0},
             {"flow_date": None, "flow_type": "deposit", "amount": 999.0},
             {"flow_date": "2026-09-11", "flow_type": "deposit", "amount": float("nan")},
             {"flow_date": "2026-09-11", "flow_type": "deposit", "amount": "x"}]
    adjusted, flows_checked = ED.flow_adjusted_equity_series(rows, flows)
    assert flows_checked is True
    assert adjusted == [10000.0, 10000.0]


def test_null_and_nan_equity_rows_stay_none_never_zero():
    df = pd.DataFrame([
        {"snapshot_date": "2026-09-10", "net_equity": 1000.0},
        {"snapshot_date": "2026-09-11", "net_equity": None},
        {"snapshot_date": "2026-09-12", "net_equity": 950.0},
    ])
    adjusted, _ = ED.flow_adjusted_equity_series(df.to_dict("records"), [])
    assert adjusted[0] == 1000.0 and adjusted[1] is None and adjusted[2] == 950.0


def test_parse_date_and_num_helpers():
    assert ED._parse_date("2026-09-10") == date(2026, 9, 10)
    assert ED._parse_date(pd.Timestamp("2026-09-10 15:00")) == date(2026, 9, 10)
    assert ED._parse_date(None) is None
    assert ED._parse_date(pd.NaT) is None  # fixed in C4 (a NaT is a datetime subclass)
    assert ED._num("3.5") == 3.5
    for bad in (None, float("nan"), math.inf, -math.inf, "x"):
        assert ED._num(bad) is None


def test_module_never_imports_margin_streamlit_or_the_limit_modules():
    tree = ast.parse(_SRC.read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
            names.update(a.name for a in node.names)
    for banned in ("margin", "streamlit", "leverage_limits", "daily_budget"):
        assert not any(banned in n for n in names), banned


def test_equity_drawdown_is_a_gate_file_and_a_margin_fenced_module():
    import sys
    root = _SRC.parent.parent
    sys.path.insert(0, str(root / ".claude" / "hooks"))
    try:
        import pre_tool_checks as p
    finally:
        sys.path.pop(0)
    assert "stock_analyzer/equity_drawdown.py" in p._GATE_FILES
    margin_tests = (root / "tests" / "test_margin.py").read_text(encoding="utf-8")
    assert '"stock_analyzer.equity_drawdown"' in margin_tests


def test_the_retired_giveback_constants_have_no_reader_left():
    root = _SRC.parent.parent
    for name in ("LEVERAGE_GIVEBACK_MIN_HISTORY_DAYS", "LEVERAGE_GIVEBACK_CONFIRM_DAYS"):
        for path in [*(root / "stock_analyzer").glob("*.py"), root / "app.py",
                     root / "cron_runner.py"]:
            assert name not in path.read_text(encoding="utf-8"), (name, path.name)


def test_retired_leverage_giveback_module_is_gone():
    assert not (_SRC.parent / "leverage_giveback.py").exists()

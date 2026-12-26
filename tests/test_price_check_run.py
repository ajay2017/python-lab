"""XcheckGrowTodaySize C1 (docs/plans/xcheck-buy-hold.md): `price_check_run.make_reader`, the per-run
price cross-check reader Grow Today's slot-fill loops consult.

Pure apart from the injected callables: no network, no DB, no live clock, no streamlit.
The decision rules themselves (DISPUTED / AGREE / UNCHECKED) are `price_dispute_hold.ticker_input`'s
and are pinned in tests/test_price_dispute_hold.py; here only the READER is pinned: how many calls it
makes, what a failure reads as, and what it logs.
"""
from __future__ import annotations

import ast
import pathlib
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from stock_analyzer import price_check_run as pcr
from stock_analyzer import price_dispute_hold as pdh
from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
ET = ZoneInfo("America/New_York")
OPEN_AT = datetime(2026, 12, 28, 10, 30, tzinfo=ET)          # a Monday, market open

_BAD = {"prev_ok": False, "prev_gap_pct": 0.82}               # prior-close leg over its limit
_GOOD = {"prev_ok": True, "prev_gap_pct": 0.01}


class _Spy:
    """A crosscheck callable that records each call's ticker list."""

    def __init__(self, rows=None, raises=None):
        self.rows = rows if rows is not None else {}
        self.raises = raises
        self.calls: list = []

    def __call__(self, tickers):
        self.calls.append(list(tickers))
        if self.raises is not None:
            raise self.raises
        return {t: self.rows[t] for t in tickers if t in self.rows}


def _reader(spy, *, paused=False, log=None, now=lambda: OPEN_AT):
    return pcr.make_reader(spy, now, paused, log)


def test_prefetch_is_one_batch_call_and_state_reads_the_memo():
    spy = _Spy({"AAA": _GOOD, "BBB": _BAD})
    r = _reader(spy)
    r.prefetch(["AAA", "BBB", "CCC"])
    assert spy.calls == [["AAA", "BBB", "CCC"]]
    assert r.state("AAA")["state"] == pdh.AGREE
    assert r.state("BBB")["state"] == pdh.DISPUTED
    assert r.state("CCC")["state"] == pdh.UNCHECKED          # no row for it
    assert spy.calls == [["AAA", "BBB", "CCC"]]              # no further call: all memoised


def test_prefetch_skips_names_already_read_and_dedupes_and_cleans():
    spy = _Spy({"AAA": _GOOD, "BBB": _GOOD})
    r = _reader(spy)
    r.prefetch(["aaa", " AAA ", "AAA"])
    r.prefetch(["AAA", "BBB"])
    assert spy.calls == [["AAA"], ["BBB"]]
    r.prefetch(["AAA", "BBB"])
    assert len(spy.calls) == 2                                # nothing new to read


def test_a_name_never_prefetched_costs_one_per_name_call_then_is_memoised():
    spy = _Spy({"AAA": _GOOD, "REFILL": _BAD})
    r = _reader(spy)
    r.prefetch(["AAA"])
    assert r.state("REFILL")["state"] == pdh.DISPUTED
    assert spy.calls == [["AAA"], ["REFILL"]]
    assert r.state("refill")["state"] == pdh.DISPUTED         # case-insensitive memo hit
    assert len(spy.calls) == 2


def test_the_measured_at_stamp_is_the_clock_at_the_call_and_drives_the_live_leg():
    # a live-leg dispute counts only while the market was OPEN at the measure time
    live_bad = {"live_ok": False, "live_gap_pct": 4.2}
    after_close = datetime(2026, 12, 28, 17, 0, tzinfo=ET)
    open_r = _reader(_Spy({"AAA": live_bad}), now=lambda: OPEN_AT)
    closed_r = _reader(_Spy({"AAA": live_bad}), now=lambda: after_close)
    assert open_r.state("AAA")["state"] == pdh.DISPUTED
    assert open_r.state("AAA")["measured_at"] == OPEN_AT
    assert closed_r.state("AAA")["state"] == pdh.UNCHECKED    # off-hours live gap is latency


def test_an_exception_reads_the_asked_names_unchecked_and_is_not_retried():
    spy = _Spy(raises=RuntimeError("provider down"))
    r = _reader(spy)
    r.prefetch(["AAA", "BBB"])
    assert [r.state("AAA")["state"], r.state("BBB")["state"]] == [pdh.UNCHECKED, pdh.UNCHECKED]
    assert spy.calls == [["AAA", "BBB"]]                      # never retried inside the run
    assert r.disputed() == []


def test_an_exception_on_a_per_name_read_is_unchecked_and_memoised():
    spy = _Spy(raises=ValueError("boom"))
    r = _reader(spy)
    assert r.state("AAA")["state"] == pdh.UNCHECKED
    assert r.state("AAA")["state"] == pdh.UNCHECKED
    assert spy.calls == [["AAA"]]


def test_an_empty_or_non_dict_result_is_unchecked_for_every_name():
    for bad in ({}, None, [1, 2]):
        r = pcr.make_reader(lambda t, _b=bad: _b, lambda: OPEN_AT, False)
        r.prefetch(["AAA", "BBB"])
        assert r.state("AAA")["state"] == pdh.UNCHECKED
        assert r.state("BBB")["state"] == pdh.UNCHECKED


def test_paused_reads_unchecked_with_zero_calls():
    spy = _Spy({"AAA": _BAD})
    r = _reader(spy, paused=True)
    r.prefetch(["AAA", "BBB"])
    assert r.state("AAA")["state"] == pdh.UNCHECKED
    assert r.state("ZZZ")["state"] == pdh.UNCHECKED
    assert spy.calls == []
    assert r.disputed() == []


def test_a_clock_that_raises_never_raises_and_the_prior_close_leg_still_disputes():
    def _boom():
        raise RuntimeError("clock")

    r = pcr.make_reader(_Spy({"AAA": _BAD}), _boom, False)
    assert r.state("AAA")["state"] == pdh.DISPUTED            # prior-close leg: any hour
    assert r.state("AAA")["measured_at"] is None


def test_log_is_called_once_per_disputed_name_with_the_shared_line():
    lines: list = []
    spy = _Spy({"AAA": _BAD, "BBB": _GOOD})
    r = _reader(spy, log=lines.append)
    r.prefetch(["AAA", "BBB"])
    r.state("AAA")
    r.state("AAA")
    r.state("BBB")
    assert lines == [pdh.log_line("AAA", r.state("AAA"))]
    assert lines[0].startswith("[xcheck-hold] AAA leg=prev ")


def test_a_log_that_raises_never_raises():
    def _boom(_line):
        raise RuntimeError("log")

    r = _reader(_Spy({"AAA": _BAD}), log=_boom)
    assert r.state("AAA")["state"] == pdh.DISPUTED


def test_disputed_is_the_sorted_disputed_set_only():
    spy = _Spy({"ZED": _BAD, "AAA": _BAD, "MID": _GOOD})
    r = _reader(spy)
    r.prefetch(["ZED", "AAA", "MID", "NONE"])
    assert r.disputed() == ["AAA", "ZED"]


def test_unusable_tickers_never_raise_and_never_call():
    spy = _Spy({"AAA": _GOOD})
    r = _reader(spy)
    r.prefetch([None, "", 7, "  "])
    r.prefetch("AAA")                                         # a bare string is not a list
    assert r.state(None)["state"] == pdh.UNCHECKED
    assert r.state("")["state"] == pdh.UNCHECKED
    assert spy.calls == []


# ── structure: pure, no streamlit / network, no clock of its own ─────────────────────────
def test_the_module_is_pure_and_a_gate_file():
    tree = shared_tree(ROOT / "stock_analyzer" / "price_check_run.py")
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            mods.add(n.module or "")
            mods |= {f"{n.module}.{a.name}" for a in n.names}
    assert not any(m.split(".")[0] in ("streamlit", "requests", "yfinance", "supabase") for m in mods)
    src = (ROOT / "stock_analyzer" / "price_check_run.py").read_text(encoding="utf-8")
    assert "datetime.now" not in src and "utcnow" not in src and "today(" not in src
    import sys
    sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
    try:
        import pre_tool_checks as p
    finally:
        sys.path.pop(0)
    assert "stock_analyzer/price_check_run.py" in {s.replace("\\", "/") for s in p._GATE_FILES}

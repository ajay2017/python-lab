"""HistoryHoleInvisible (owner 2026-12-23, option F): the wiring around the gap shadow.
The writers (floor and carry) never store a result held at a gap, the long-history
re-read treats a frame whose last bar is inside a shadow as stale, and `build_held_stops`
carries the three new fields end to end. The pure rule is in tests/test_history_holes.py."""
import ast
import pathlib
from datetime import date

import numpy as np
import pandas as pd
import pytest

from stock_analyzer import constants as C
from stock_analyzer import data
from stock_analyzer import held_stop_carry as hc
from stock_analyzer import held_stop_floor as hf
from stock_analyzer import held_stop_wiring as hw
from stock_analyzer import stale_history_refetch as r
from tests.test_held_stop_carry import held_result
from tests.test_held_stop_floor import Scenario, wrapped as floor_wrapped

N = C.HELD_STOP_GAP_SHADOW_BARS
M = pd.Timestamp("2026-12-22")


# ── floor writer ──────────────────────────────────────────────────────────────
def test_floor_writer_writes_a_valid_full_result_and_nothing_when_gap_held():
    sc = Scenario()
    w = floor_wrapped(sc.floored(100), sc.ep, sc.avg)
    assert w["basis"] == "full" and w["gap_held"] is False
    assert len(hf.rows_to_write({"AAA": w}, sc.days[100])) == 1
    # a hand-built full + gap_held result (the skip pins the intent, beyond the basis rule)
    assert hf.rows_to_write({"AAA": {**w, "gap_held": True}}, sc.days[100]) == []


def test_floor_note_names_the_gap_when_the_result_is_gap_held():
    sc = Scenario()
    saved = sc.row_at(100)
    row = {**saved, "stop": round(saved["stop"] + 3.0, 2)}
    res = sc.full(101)
    for held, text, other in ((False, "Today's figure from the shorter history was", "missing-day gap"),
                              (True, "Today's figure, with the trailing part held at the missing-day gap, was",
                               "shorter history")):
        out = hf.apply_floor({**res, "basis": "partial", "gap_held": held}, {sc.start: row},
                             ep=sc.ep, avg_cost=sc.avg, frame=sc.df.iloc[:101],
                             as_of=sc.days[101], readable=True)
        assert out["floor"]["state"] == hf.APPLIED
        assert text in out["floor"]["note"] and other not in out["floor"]["note"]


# ── carry writer ──────────────────────────────────────────────────────────────
def test_carry_writer_refuses_a_gap_held_partial_and_prior_session_result():
    ok, d0 = held_result(basis="partial", ticker="AAA")
    assert len(hc.rows_to_write({"AAA": ok}, d0, journal_sigs={"AAA": (3, 17)},
                                avg_costs={"AAA": 50.0}, prior_rows={},
                                session_closes={"AAA": 100.0}, journal_readable=True,
                                carry_readable=True)) == 1
    held = {**ok, "gap_held": True}
    assert hc.rows_to_write({"AAA": held}, d0, journal_sigs={"AAA": (3, 17)},
                            avg_costs={"AAA": 50.0}, prior_rows={}, session_closes={"AAA": 100.0},
                            journal_readable=True, carry_readable=True) == []
    ps, d0 = held_result()                                       # prior_session
    assert ps["basis"] == "prior_session"
    for flag, n in ((False, 1), (True, 0)):
        rows = hc.rows_to_write({"AAA": {**ps, "gap_held": flag}}, d0,
                                journal_sigs={"AAA": (3, 17)}, avg_costs={"AAA": 50.0},
                                prior_rows={}, session_closes={"AAA": 100.0},
                                journal_readable=True, carry_readable=True)
        assert len(rows) == n


# ── the long-history re-read ──────────────────────────────────────────────────
AS_OF = date(2026, 12, 24)
STEP = C.HELD_STOP_STALE_REFETCH_SEC
KEY = ("OKTA", "2y")


def _frame(days):
    idx = pd.DatetimeIndex([pd.Timestamp(d) for d in days])
    px = np.arange(len(idx), dtype=float) + 100.0
    return pd.DataFrame({"Open": px, "High": px + 1, "Low": px - 1, "Close": px}, index=idx)


def _sessions(start, end):
    return [d for d in pd.date_range(start, end) if data.is_trading_day(d.date())]


GAPPED = _frame([d for d in _sessions("2026-11-02", "2026-12-23") if d != M])
FILLED = _frame(_sessions("2026-11-02", "2026-12-23"))
OLD_GAP = _frame([d for d in _sessions("2025-09-01", "2026-12-23")
                  if d != pd.Timestamp("2025-10-15")])           # more than N bars ago


class _Fetch:
    def __init__(self, *answers):
        self.answers, self.by_bucket, self.calls = list(answers), {}, []

    def __call__(self, bucket):
        self.calls.append(bucket)
        if bucket not in self.by_bucket:
            self.by_bucket[bucket] = self.answers.pop(0)
        return self.by_bucket[bucket].copy()


def test_a_gapped_frame_is_stale_and_re_read_until_the_day_is_filled():
    assert hw._fresh(GAPPED, AS_OF)                    # the last-bar rule alone passes it
    assert not r._is_fresh_frame(GAPPED, AS_OF) and r._is_fresh_frame(FILLED, AS_OF)
    state, f = {}, _Fetch(GAPPED, FILLED)
    assert len(r.get_history(state, KEY, AS_OF, 1000.0, f)) == len(GAPPED)
    assert r.get_history(state, KEY, AS_OF, 1000.0 + STEP - 1, f).shape == GAPPED.shape
    assert f.calls == [0, 0]                           # not due yet: a cache hit
    got = r.get_history(state, KEY, AS_OF, 1000.0 + STEP, f)
    assert len(got) == len(FILLED) and f.calls[-1] == 1
    # the filled frame replaces it and is kept all day
    r.get_history(state, KEY, AS_OF, 1000.0 + 10 * STEP, f)
    assert f.calls == [0, 0, 1, 1]


def test_a_gap_older_than_the_shadow_is_fresh_and_never_re_read():
    assert r._is_fresh_frame(OLD_GAP, AS_OF)
    state, f = {}, _Fetch(OLD_GAP)
    r.get_history(state, KEY, AS_OF, 1000.0, f)
    r.get_history(state, KEY, AS_OF, 1000.0 + 5 * STEP, f)
    assert f.calls == [0, 0]


# ── build_held_stops end to end ───────────────────────────────────────────────
def _long_gapped():
    days = [d for d in _sessions("2026-01-02", "2026-12-23") if d != M]
    idx = pd.DatetimeIndex(days)
    close = 100 * np.exp(np.cumsum(np.full(len(idx), 0.002)))
    df = pd.DataFrame({"Open": close, "High": close * 1.005, "Low": close * 0.995,
                       "Close": close}, index=idx)
    return df


def test_build_held_stops_gap_held_end_to_end_and_the_floor_writer_stores_nothing():
    df = _long_gapped()
    start = date(2026, 8, 3)
    px = float(df.loc[pd.Timestamp(start), "Close"])
    shares = 10.0
    h = [{"Ticker": "AAA", "Shares": 10, "Shares Exact": shares, "Avg Cost ($)": px}]
    trades = pd.DataFrame([{"id": 1, "ticker": "AAA", "action": "BUY", "shares": shares,
                            "price": px, "traded_at": f"{start.isoformat()}T14:00:00+00:00"}])
    out = hw.build_held_stops(h, {}, trades, AS_OF, fetch_history=lambda t, p: df.copy(),
                              floors={}, carry={})["AAA"]
    assert out["basis"] == "partial" and out["gap_held"] is True
    assert out["history_gaps"] == (date(2026, 12, 22),)
    assert out["gap_sessions_left"] == N
    assert hf.rows_to_write({"AAA": out}, AS_OF) == []
    assert hc.rows_to_write({"AAA": out}, AS_OF, journal_sigs={"AAA": (1, 1)},
                            avg_costs={"AAA": px}, prior_rows={}, session_closes={"AAA": px},
                            journal_readable=True, carry_readable=True) == []


# ── pins ──────────────────────────────────────────────────────────────────────
def test_policy_reads_the_shadow_constant():
    src = pathlib.Path(hw.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_policy")
    names = {n.attr for n in ast.walk(fn) if isinstance(n, ast.Attribute)}
    assert "HELD_STOP_GAP_SHADOW_BARS" in names
    assert hw._policy()["gap_shadow_bars"] == C.HELD_STOP_GAP_SHADOW_BARS


@pytest.mark.parametrize("path", ["held_stop_floor", "held_stop_carry"])
def test_both_writers_skip_a_gap_held_result(path):
    src = pathlib.Path(f"stock_analyzer/{path}.py").read_text(encoding="utf-8")
    assert 'r.get("gap_held")' in src

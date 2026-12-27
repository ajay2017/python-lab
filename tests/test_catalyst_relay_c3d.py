"""Batch 1b C3d-1: the pure leg of 🔔 Catalyst Watch's relayed call.

`buy_call_relay.calendar_row` (an undecided row inside the earnings hold states the hold), the
"catalyst" relay surface in `act_sell_mention`, and the time-context matrix through
`catalyst_watch.build_catalyst_watch`. The page wiring is C3d-2 / C3d-3 and is not tested here.
"""
import ast
import inspect
from datetime import date

import pytest

from stock_analyzer import act_sell_mention as asm
from stock_analyzer import buy_call_relay as bcr
from stock_analyzer import catalyst_watch, entry_eligibility, market_time

HOLD_CELL = "🟠 Not an entry today"


def _view(badge, title="T", tone="green", body=None):
    return {"badge": badge, "title": title, "tone": tone, "body": body}


def _relayed(row, held=False):
    return {"row": row, "bundle": None, "decision": None, "held": held}


NOT_ANALYSED = _relayed(bcr.row_call(None))
AGE = _relayed(bcr.age_row("AAA", {"fetched_at": "2020-01-01T00:00:00+00:00"},
                           market_time.now_et()))
CRASH = _relayed(bcr.crash_row())
UNDECIDED = {"not analysed": NOT_ANALYSED, "age_row": AGE, "crash_row": CRASH}
DECIDED = {
    "Buy today": bcr.row_call(_view("Buy today", "Buy today", "green")),
    "Not an entry today": bcr.row_call(_view("Not an entry today", "Not an entry today", "amber")),
    "Not a buy": bcr.row_call(_view("Not a buy", "Not a buy", "grey")),
}


def _hold_why(d):
    return ("No buy until the report is out (earnings today)" if d == 0
            else f"No buy until the report is out (earnings in {d}d)")


# ═══════════════════════════ calendar_row ═══════════════════════════════════════════════
@pytest.mark.parametrize("name", list(DECIDED))
def test_a_decided_row_is_unchanged_at_report_day(name):
    row = DECIDED[name]
    out = bcr.calendar_row(_relayed(row), 0)
    assert out == {**row, "source": "relay"}


def test_a_held_row_is_unchanged_at_report_day():
    out = bcr.calendar_row(_relayed(bcr.row_call(None), held=True), 0)
    assert out == {**bcr.row_call(None), "source": "relay"}


def test_a_held_row_is_unchanged_even_with_a_decided_call():
    row = bcr.row_call(_view("Add today", "Add today", "green"))
    assert bcr.calendar_row(_relayed(row, held=True), 1) == {**row, "source": "relay"}


@pytest.mark.parametrize("which", list(UNDECIDED))
@pytest.mark.parametrize("d", [0, 1, 7])
def test_an_undecided_row_in_the_hold_reads_the_hold(which, d):
    out = bcr.calendar_row(UNDECIDED[which], d)
    assert out == {"call": "Not an entry today", "why": _hold_why(d), "tone": "amber",
                   "cell": HOLD_CELL, "source": "earnings_hold"}
    assert bcr.CALENDAR_HOLD_CALL == "Not an entry today"


@pytest.mark.parametrize("which", list(UNDECIDED))
@pytest.mark.parametrize("d", [8, -1, None, "3", True, 3.0])
def test_outside_the_hold_or_unreadable_days_the_relayed_no_decision_row_stands(which, d):
    relayed = UNDECIDED[which]
    out = bcr.calendar_row(relayed, d)
    assert out == {**relayed["row"], "source": "relay"}
    assert not bcr.call_decided(out)


@pytest.mark.parametrize("d", [None, "3", True, 3.0, -1])
def test_a_decided_row_ignores_unreadable_days(d):
    row = DECIDED["Buy today"]
    assert bcr.calendar_row(_relayed(row), d) == {**row, "source": "relay"}


def test_the_hold_why_is_exactly_the_earnings_line_hold_wording():
    r = entry_eligibility.check_earnings({"earnings_days": 3, "bundle": None})
    assert bcr.calendar_row(NOT_ANALYSED, 3)["why"] == f"No buy until the report is out ({r['reason']})"
    # earnings_line's hold text for the same days is the very same string.
    bundle = {"earnings": "2026-12-29"}
    line = bcr.earnings_line(bundle, date(2026, 12, 26), decision=None, held=None)
    assert line == {"text": bcr.calendar_row(NOT_ANALYSED, 3)["why"], "tone": "amber"}


def test_parity_sweep_hold_iff_check_earnings_holds():
    for d in range(-2, 16):
        r = entry_eligibility.check_earnings({"earnings_days": d, "bundle": None})
        held = isinstance(r, dict) and r.get("kind") == "hold" and r.get("check") == "earnings"
        out = bcr.calendar_row(NOT_ANALYSED, d)
        assert (out["source"] == "earnings_hold") is held, d


def test_a_ten_day_radar_window_holds_only_inside_the_imminent_edge():
    today = date(2026, 12, 21)
    rows = [{"ticker": f"T{i}", "date": f"2026-12-{21 + i}", "when": ""} for i in range(0, 11)]
    got = catalyst_watch.build_catalyst_watch(
        {r["ticker"] for r in rows}, set(), set(), {}, rows, {}, set(), today, window_days=10)
    assert [r["days"] for r in got] == list(range(0, 11))
    imminent = entry_eligibility.EARNINGS_IMMINENT_DAYS
    for r in got:
        out = bcr.calendar_row(NOT_ANALYSED, r["days"])
        assert (out["source"] == "earnings_hold") is (r["days"] <= imminent)


def test_the_hold_edge_follows_the_constant_check_earnings_reads(monkeypatch):
    monkeypatch.setattr(entry_eligibility, "EARNINGS_IMMINENT_DAYS", 10)
    for d in (8, 9, 10):
        assert bcr.calendar_row(NOT_ANALYSED, d)["source"] == "earnings_hold"
    assert bcr.calendar_row(NOT_ANALYSED, 11)["source"] == "relay"


def test_calendar_row_names_no_window_constant_and_no_literal_seven_and_calls_check_earnings():
    fn = next(n for n in ast.parse(inspect.getsource(bcr)).body
              if isinstance(n, ast.FunctionDef) and n.name == "calendar_row")
    names = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
    names |= {n.attr for n in ast.walk(fn) if isinstance(n, ast.Attribute)}
    assert "CATALYST_WATCH_WINDOW_DAYS" not in names and "EARNINGS_IMMINENT_DAYS" not in names
    ints = [n.value for n in ast.walk(fn) if isinstance(n, ast.Constant)
            and isinstance(n.value, int) and not isinstance(n.value, bool)]
    assert 7 not in ints
    assert any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
               and n.func.attr == "check_earnings"
               and isinstance(n.func.value, ast.Name) and n.func.value.id == "entry_eligibility"
               for n in ast.walk(fn))


@pytest.mark.parametrize("relayed", [None, [], {}, {"row": None}, {"row": "x"}, 5,
                                     {"row": {"call": 5}, "held": "yes"}])
@pytest.mark.parametrize("d", [0, 5, None, "x", object()])
def test_calendar_row_never_raises(relayed, d):
    out = bcr.calendar_row(relayed, d)
    assert set(out) == {"call", "why", "tone", "cell", "source"}


def test_a_malformed_relayed_value_is_the_not_analysed_row():
    assert bcr.calendar_row(None, 0) == {**bcr.row_call(None), "source": "relay"}
    assert bcr.calendar_row({"row": "x"}, 0) == {**bcr.row_call(None), "source": "relay"}


def test_no_text_carries_a_dollar_sign_or_bold_markers():
    outs = [bcr.calendar_row(r, d) for r in UNDECIDED.values() for d in (0, 1, 7, 8, None)]
    outs += [bcr.calendar_row(_relayed(r), 0) for r in DECIDED.values()]
    for o in outs:
        for k in ("call", "why", "cell"):
            assert "$" not in o[k] and "**" not in o[k], (k, o[k])


# ─── time context: days come from build_catalyst_watch's own date math ───────────────────────
def _days(today, report):
    rows = [{"ticker": "AAA", "date": report, "when": ""}]
    got = catalyst_watch.build_catalyst_watch(
        {"AAA"}, set(), set(), {}, rows, {}, set(), today, window_days=14)
    return got[0]["days"] if got else None


@pytest.mark.parametrize("today, report, days, holds", [
    (date(2026, 12, 26), "2026-12-28", 2, True),     # Saturday visit, Monday report
    (date(2026, 12, 25), "2026-12-28", 3, True),     # holiday Friday visit
    (date(2027, 3, 14), "2027-03-21", 7, True),      # Sunday DST change day, week later
    (date(2027, 3, 14), "2027-03-22", 8, False),     # one day beyond the hold
    (date(2026, 11, 1), "2026-11-08", 7, True),      # Sunday fall-back day
])
def test_time_context_days_and_hold(today, report, days, holds):
    assert _days(today, report) == days
    out = bcr.calendar_row(NOT_ANALYSED, days)
    assert (out["source"] == "earnings_hold") is holds
    if holds:
        assert out["why"] == _hold_why(days)


# ═══════════════════════════ the "catalyst" relay surface ════════════════════════════════
@pytest.mark.parametrize("verdict", ["buy", "hold", "sell", "withheld"])
def test_catalyst_surface_states_the_relay_sell_line(verdict):
    n = asm.analysis_plan_note("AAA", verdict, {"AAA"}, held=True, surface="catalyst")
    assert n["line"] == asm.RELAY_SELL_LINE.format(t="AAA")
    assert (n["act_sell"], n["show_add"]) == (True, False)


def test_catalyst_surface_covered_has_no_line():
    assert asm.analysis_plan_note("AAA", "buy", {"AAA"}, held=True, covered=True,
                                  surface="catalyst")["line"] is None


def test_catalyst_surface_not_held_or_not_sold_equals_the_default_surface():
    for sells, held in ((frozenset(), True), ({"AAA"}, False)):
        assert asm.analysis_plan_note("AAA", "buy", sells, held=held, surface="catalyst") == \
            asm.analysis_plan_note("AAA", "buy", sells, held=held)


def test_relay_surfaces_are_scanner_and_catalyst():
    assert asm.RELAY_SURFACES == frozenset({"scanner", "catalyst"})


def test_the_module_docstring_names_all_three_surfaces():
    doc = bcr.__doc__
    assert "Market Scanner" in doc and "since C3c" in doc
    assert "Catalyst Watch" in doc and "since C3d" in doc

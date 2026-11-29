"""
Tests for stock_analyzer/gate_ledger_readout.py — Gate Suppression Ledger
READOUT half (F-259 Phase 2).

Covers the invariants this feature depends on being correct
(docs/plans/gate-suppression-ledger.md §5/§5a):
  1. Two-floor banding boundary — N_min AND K both required to leave "building"
  2. K is load-bearing even when N_min is far exceeded (one ticker, many rows)
  3. Maturity boundary — exact horizon match matures; one session short doesn't
  4. counterfactual=False excluded from every evaluable count
  5. G-01 restricted to source='app' (defends against a cron row even though
     this shouldn't occur in real data — cron always passes risk_recs=[])
  6. G-23 (__MARKET__) excluded, tagged market_wide, NEVER reaches
     forward_alpha_at_horizon
  7. New-pick-lane composite filter (>= buy evaluable, < buy excluded, None
     excluded+tallied separately) vs add-lane (no filter at all)
  8. A matured-but-unpriceable row is excluded from the mean, tallied separately
  9. load_gate_suppressions() offline contract at the db.py level
 10. Import-isolation redline — never imported by a decision/sizing module
 11. Reuse invariant — forward_alpha_at_horizon is the SOLE alpha source;
     this module writes no arithmetic of its own
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from stock_analyzer import db
from stock_analyzer import gate_ledger_readout as glr
from stock_analyzer.constants import (
    COMPOSITE_BUY,
    GATE_LEDGER_MIN_CALLS,
    GATE_LEDGER_FIRM_CALLS,
    GATE_LEDGER_MIN_TICKERS,
)
from stock_analyzer.predictive_analytics import _advance_trading_days

pytestmark = pytest.mark.fast

REC_DATE = date(2026, 1, 5)
HORIZON = 30
TARGET_DATE = _advance_trading_days(REC_DATE, HORIZON)
ALMOST_MATURE_DATE = _advance_trading_days(REC_DATE, HORIZON - 1)


# ─── builders ───────────────────────────────────────────────────────────────

def _row(**over):
    base = {
        "ticker": "AAA",
        "gate_id": "G-04",
        "lane": "add_winner",
        "source": "app",
        "counterfactual": True,
        "tone": "bull",
        "rec_date": REC_DATE,
        "price_at_suppress": 100.0,
        "composite_score": 70.0,
        "momentum_score": 80.0,
        "sector": "Technology",
        "gate_value": None,
        "gate_threshold": None,
        "reason": "test",
    }
    base.update(over)
    return base


def _graded_row(ticker, gate_id="G-04", status=None, alpha=1.0, rec_date=REC_DATE):
    status = status or glr.STATUS_MATURED_EVALUABLE
    return {
        "ticker": ticker,
        "gate_id": gate_id,
        "status": status,
        "alpha_pct": alpha if status == glr.STATUS_MATURED_EVALUABLE else None,
        "rec_date": rec_date,
    }


def _n_rows(n, distinct, gate_id="G-04"):
    """n pre-graded matured_evaluable rows cycling among `distinct` tickers."""
    # one distinct rec_date per row, so each row is its own call
    return [
        _graded_row(f"T{i % distinct}", gate_id=gate_id, alpha=float(i),
                    rec_date=date.fromordinal(REC_DATE.toordinal() + i))
        for i in range(n)
    ]


def _spy_flat(d1, d2, price=100.0):
    return {d1: price, d2: price}


def _never_called_close_fn(*_a, **_kw):
    raise AssertionError(
        "historical_close_fn must not be called for an excluded/unmatured row "
        "-- maturity/scope must be checked BEFORE any fetch"
    )


# ─── 1/2. banding — two floors, both required; K is load-bearing ───────────

def test_band_building_when_n_below_floor_but_distinct_meets_floor():
    enriched = _n_rows(GATE_LEDGER_MIN_CALLS - 1, GATE_LEDGER_MIN_TICKERS)
    out = glr.grade_by_gate(
        enriched, gate_ids=("G-04",), min_calls=GATE_LEDGER_MIN_CALLS,
        firm_calls=GATE_LEDGER_FIRM_CALLS, min_tickers=GATE_LEDGER_MIN_TICKERS,
    )
    assert out[0]["band"] == "building"


def test_band_building_when_k_floor_bites_even_though_n_floor_cleared():
    enriched = _n_rows(GATE_LEDGER_MIN_CALLS, GATE_LEDGER_MIN_TICKERS - 1)
    out = glr.grade_by_gate(
        enriched, gate_ids=("G-04",), min_calls=GATE_LEDGER_MIN_CALLS,
        firm_calls=GATE_LEDGER_FIRM_CALLS, min_tickers=GATE_LEDGER_MIN_TICKERS,
    )
    assert out[0]["band"] == "building"


def test_band_early_at_exact_both_floors_boundary():
    enriched = _n_rows(GATE_LEDGER_MIN_CALLS, GATE_LEDGER_MIN_TICKERS)
    out = glr.grade_by_gate(
        enriched, gate_ids=("G-04",), min_calls=GATE_LEDGER_MIN_CALLS,
        firm_calls=GATE_LEDGER_FIRM_CALLS, min_tickers=GATE_LEDGER_MIN_TICKERS,
    )
    assert out[0]["band"] == "early"


def test_band_firm_at_firm_calls_boundary():
    enriched = _n_rows(GATE_LEDGER_FIRM_CALLS, GATE_LEDGER_MIN_TICKERS)
    out = glr.grade_by_gate(
        enriched, gate_ids=("G-04",), min_calls=GATE_LEDGER_MIN_CALLS,
        firm_calls=GATE_LEDGER_FIRM_CALLS, min_tickers=GATE_LEDGER_MIN_TICKERS,
    )
    assert out[0]["band"] == "firm"


def test_k_is_load_bearing_one_ticker_recorded_repeatedly_stays_building():
    """30 rows, all the same ticker -- n=30 >> min_calls, but distinct=1 <<
    min_tickers, so the gate must stay 'building', not evaluable."""
    enriched = _n_rows(30, 1)
    out = glr.grade_by_gate(
        enriched, gate_ids=("G-04",), min_calls=GATE_LEDGER_MIN_CALLS,
        firm_calls=GATE_LEDGER_FIRM_CALLS, min_tickers=GATE_LEDGER_MIN_TICKERS,
    )
    assert out[0]["n_matured_evaluable"] == 30
    assert out[0]["n_distinct_tickers_evaluable"] == 1
    assert out[0]["band"] == "building"


# ─── mean_alpha_pct collapses to one alpha per episode, not per day ────────

def test_mean_alpha_pct_collapses_to_earliest_episode_alpha_not_the_raw_mean():
    """One gate, one ticker suppressed 12 consecutive days, evaluable, with a
    spread of alpha values chosen so the EARLIEST-dated value is NOT equal to
    the 12-day mean (ruling out a coincidental pass). mean_alpha_pct must
    equal the earliest episode's alpha alone; n_matured_evaluable (the raw
    row count) and n_distinct_tickers_evaluable are DELIBERATELY untouched by
    this collapse — proving the alpha collapsed while the banding-relevant
    counts did not."""
    rows = [
        _graded_row("AAA", gate_id="G-04", alpha=float(i), rec_date=date(2026, 1, i))
        for i in range(1, 13)   # 12 consecutive days, same ticker, alphas 1.0..12.0
    ]
    out = glr.grade_by_gate(
        rows, gate_ids=("G-04",), min_calls=1, firm_calls=2, min_tickers=1,
    )
    assert out[0]["n_matured_evaluable"] == 12
    assert out[0]["n_distinct_tickers_evaluable"] == 1
    # Earliest-dated day's alpha (day 1 -> 1.0), not the 12-day mean (6.5).
    assert out[0]["mean_alpha_pct"] == pytest.approx(1.0)
    assert out[0]["n_alpha_episodes"] == 1


def test_banding_regression_unaffected_by_the_mean_alpha_collapse():
    """Banding (building/early/firm) is DELIBERATELY untouched by this
    change — regression-pinned on a fixture that clears both floors, with a
    spread of alpha values per ticker so a broken collapse implementation
    would not silently also break this assertion."""
    distinct = GATE_LEDGER_MIN_TICKERS
    n = GATE_LEDGER_FIRM_CALLS
    enriched = [
        _graded_row(f"T{i % distinct}", gate_id="G-04", alpha=float(i),
                    rec_date=date(2026, 1, i + 1))
        for i in range(n)
    ]
    out = glr.grade_by_gate(
        enriched, gate_ids=("G-04",), min_calls=GATE_LEDGER_MIN_CALLS,
        firm_calls=GATE_LEDGER_FIRM_CALLS, min_tickers=GATE_LEDGER_MIN_TICKERS,
    )
    assert out[0]["band"] == "firm"
    assert out[0]["n_matured_evaluable"] == n
    assert out[0]["n_distinct_tickers_evaluable"] == distinct


# ─── 3. maturity boundary ───────────────────────────────────────────────────

def test_maturity_boundary_exact_horizon_matures():
    rows = [_row(rec_date=REC_DATE, price_at_suppress=100.0)]

    def _close_fn(t, start, end):
        # rec-date close 100 (the readout is close -> close since 2026-11-28), forward 110
        return 100.0 if start == REC_DATE else 110.0

    out = glr.enrich_and_grade(
        rows, today=TARGET_DATE, spy_close_by_date=_spy_flat(REC_DATE, TARGET_DATE),
        historical_close_fn=_close_fn,
        horizon_trading_days=HORIZON, composite_buy=COMPOSITE_BUY,
    )
    assert out[0]["status"] == glr.STATUS_MATURED_EVALUABLE
    assert out[0]["alpha_pct"] == pytest.approx(10.0)


def test_maturity_boundary_one_session_short_is_not_matured():
    rows = [_row(rec_date=REC_DATE)]
    out = glr.enrich_and_grade(
        rows, today=ALMOST_MATURE_DATE, spy_close_by_date={},
        historical_close_fn=_never_called_close_fn,
        horizon_trading_days=HORIZON, composite_buy=COMPOSITE_BUY,
    )
    assert out[0]["status"] == glr.STATUS_NOT_MATURED
    assert out[0]["alpha_pct"] is None


# ─── 4. counterfactual=False excluded ───────────────────────────────────────

def test_counterfactual_false_excluded_from_every_evaluable_count():
    rows = [_row(counterfactual=False)]
    out = glr.enrich_and_grade(
        rows, today=TARGET_DATE, spy_close_by_date={},
        historical_close_fn=_never_called_close_fn,
        horizon_trading_days=HORIZON, composite_buy=COMPOSITE_BUY,
    )
    assert out[0]["status"] == glr.STATUS_EXCLUDED_COUNTERFACTUAL_FALSE
    assert out[0]["alpha_pct"] is None

    graded = glr.grade_by_gate(
        out, gate_ids=("G-04",), min_calls=1, firm_calls=2, min_tickers=1,
    )
    assert graded[0]["n_matured_evaluable"] == 0
    assert graded[0]["n_excluded_counterfactual_false"] == 1


def test_counterfactual_none_also_excluded():
    """DB rows can carry a NULL counterfactual (unexpected legacy state) --
    only an explicit True is binding evidence."""
    rows = [_row(counterfactual=None)]
    out = glr.enrich_and_grade(
        rows, today=TARGET_DATE, spy_close_by_date={},
        historical_close_fn=_never_called_close_fn,
        horizon_trading_days=HORIZON, composite_buy=COMPOSITE_BUY,
    )
    assert out[0]["status"] == glr.STATUS_EXCLUDED_COUNTERFACTUAL_FALSE


# ─── 5. G-01 restricted to source='app' ─────────────────────────────────────

def test_g01_over_cron_source_never_enters_evaluable_tally():
    """Structurally shouldn't occur (cron always passes risk_recs=[]), but
    the readout must defend against it anyway (§5, F1)."""
    rows = [_row(gate_id="G-01", lane="add_winner", source="cron", counterfactual=True)]
    out = glr.enrich_and_grade(
        rows, today=TARGET_DATE, spy_close_by_date={},
        historical_close_fn=_never_called_close_fn,
        horizon_trading_days=HORIZON, composite_buy=COMPOSITE_BUY,
    )
    assert out[0]["status"] == glr.STATUS_EXCLUDED_SOURCE_MISMATCH

    graded = glr.grade_by_gate(
        out, gate_ids=("G-01",), min_calls=1, firm_calls=2, min_tickers=1,
    )
    assert graded[0]["n_matured_evaluable"] == 0


def test_g01_over_app_source_is_not_excluded_for_source_reasons():
    rows = [_row(gate_id="G-01", lane="add_winner", source="app", counterfactual=True)]
    out = glr.enrich_and_grade(
        rows, today=TARGET_DATE, spy_close_by_date=_spy_flat(REC_DATE, TARGET_DATE),
        historical_close_fn=lambda t, s, e: 90.0,
        horizon_trading_days=HORIZON, composite_buy=COMPOSITE_BUY,
    )
    assert out[0]["status"] == glr.STATUS_MATURED_EVALUABLE


# ─── 6. G-23 market-wide — excluded, never priced ──────────────────────────

def test_g23_market_wide_row_is_tagged_and_never_fetched():
    rows = [_row(
        ticker="__MARKET__", gate_id="G-23", lane="tone", counterfactual=True,
        composite_score=None, price_at_suppress=None,
    )]
    out = glr.enrich_and_grade(
        rows, today=TARGET_DATE, spy_close_by_date={},
        historical_close_fn=_never_called_close_fn,
        horizon_trading_days=HORIZON, composite_buy=COMPOSITE_BUY,
    )
    assert out[0]["status"] == glr.STATUS_MARKET_WIDE

    graded = glr.grade_by_gate(
        out, gate_ids=("G-23",), min_calls=1, firm_calls=2, min_tickers=1,
    )
    assert graded[0]["market_wide"] is True
    assert "n_matured_evaluable" not in graded[0]


def test_g23_never_reaches_forward_alpha_at_horizon(monkeypatch):
    calls = []

    def _fake_forward_alpha(ticker, *a, **kw):
        calls.append(ticker)
        return 5.0

    monkeypatch.setattr(glr, "forward_alpha_at_horizon", _fake_forward_alpha)
    rows = [_row(ticker="__MARKET__", gate_id="G-23", lane="tone")]
    glr.enrich_and_grade(
        rows, today=TARGET_DATE, spy_close_by_date={},
        historical_close_fn=lambda *a, **k: 100.0,
        horizon_trading_days=HORIZON, composite_buy=COMPOSITE_BUY,
    )
    assert calls == []
    assert "__MARKET__" not in calls


# ─── 7. new-pick-lane composite filter vs add-lane (no filter) ─────────────

def test_new_pick_lane_composite_at_or_above_buy_is_evaluable():
    rows = [_row(gate_id="G-07", lane="new_pick", composite_score=COMPOSITE_BUY)]
    out = glr.enrich_and_grade(
        rows, today=TARGET_DATE, spy_close_by_date=_spy_flat(REC_DATE, TARGET_DATE),
        historical_close_fn=lambda t, s, e: 110.0,
        horizon_trading_days=HORIZON, composite_buy=COMPOSITE_BUY,
    )
    assert out[0]["status"] == glr.STATUS_MATURED_EVALUABLE


def test_new_pick_lane_composite_below_buy_is_excluded():
    rows = [_row(gate_id="G-07", lane="new_pick", composite_score=COMPOSITE_BUY - 1)]
    out = glr.enrich_and_grade(
        rows, today=TARGET_DATE, spy_close_by_date={},
        historical_close_fn=_never_called_close_fn,
        horizon_trading_days=HORIZON, composite_buy=COMPOSITE_BUY,
    )
    assert out[0]["status"] == glr.STATUS_EXCLUDED_LOW_COMPOSITE


def test_new_pick_lane_null_composite_excluded_and_tallied_separately():
    rows = [_row(gate_id="G-07", lane="new_pick", composite_score=None)]
    out = glr.enrich_and_grade(
        rows, today=TARGET_DATE, spy_close_by_date={},
        historical_close_fn=_never_called_close_fn,
        horizon_trading_days=HORIZON, composite_buy=COMPOSITE_BUY,
    )
    assert out[0]["status"] == glr.STATUS_EXCLUDED_NULL_COMPOSITE

    graded = glr.grade_by_gate(
        out, gate_ids=("G-07",), min_calls=1, firm_calls=2, min_tickers=1,
    )
    assert graded[0]["n_excluded_null_composite"] == 1
    assert graded[0]["n_excluded_low_composite"] == 0


def test_add_lane_gate_with_null_composite_is_still_evaluable():
    """Add-lane gates (G-01/G-04/G-09/G-20/G-24) get NO composite filter --
    reaching an add-lane suppression site already proves the name would
    have been an add regardless of composite (§5a-1)."""
    rows = [_row(gate_id="G-04", lane="add_winner", composite_score=None)]
    out = glr.enrich_and_grade(
        rows, today=TARGET_DATE, spy_close_by_date=_spy_flat(REC_DATE, TARGET_DATE),
        historical_close_fn=lambda t, s, e: 105.0,
        horizon_trading_days=HORIZON, composite_buy=COMPOSITE_BUY,
    )
    assert out[0]["status"] == glr.STATUS_MATURED_EVALUABLE


# ─── 8. matured but unpriceable ─────────────────────────────────────────────

def test_matured_row_with_no_entry_price_is_unpriceable_not_evaluable():
    rows = [_row(price_at_suppress=None)]
    out = glr.enrich_and_grade(
        rows, today=TARGET_DATE, spy_close_by_date=_spy_flat(REC_DATE, TARGET_DATE),
        historical_close_fn=lambda t, s, e: 110.0,
        horizon_trading_days=HORIZON, composite_buy=COMPOSITE_BUY,
    )
    assert out[0]["status"] == glr.STATUS_MATURED_UNPRICEABLE
    assert out[0]["alpha_pct"] is None

    graded = glr.grade_by_gate(
        out, gate_ids=("G-04",), min_calls=1, firm_calls=2, min_tickers=1,
    )
    assert graded[0]["n_matured_unpriceable"] == 1
    assert graded[0]["n_matured_evaluable"] == 0
    assert graded[0]["mean_alpha_pct"] is None


def test_matured_row_with_missing_forward_close_is_unpriceable():
    rows = [_row(price_at_suppress=100.0)]
    out = glr.enrich_and_grade(
        rows, today=TARGET_DATE, spy_close_by_date=_spy_flat(REC_DATE, TARGET_DATE),
        historical_close_fn=lambda t, s, e: None,
        horizon_trading_days=HORIZON, composite_buy=COMPOSITE_BUY,
    )
    assert out[0]["status"] == glr.STATUS_MATURED_UNPRICEABLE


# ─── 8b. grade_by_gate must surface EVERY exclusion reason, not just some ──
# Regression class caught from a live screenshot 2026-08-30: G-20 showed
# "0 still maturing" on a real production pull with 5 real, recorded
# suppressions -- all correctly non-binding (counterfactual=False), and
# therefore correctly excluded from the evaluable tally, but with NO on-screen
# trace that they existed at all. "Never fired" and "fired repeatedly, always
# non-binding" rendered identically. grade_by_gate() computes these counts;
# these tests pin that it actually returns them (app.py's render loop is what
# was fixed to display them -- these tests protect the DATA side of that fix
# from silently regressing again).

def test_grade_by_gate_tallies_counterfactual_false_exclusions_separately():
    enriched = [
        _graded_row("AAA", status=glr.STATUS_EXCLUDED_COUNTERFACTUAL_FALSE),
        _graded_row("BBB", status=glr.STATUS_EXCLUDED_COUNTERFACTUAL_FALSE),
        _graded_row("CCC", status=glr.STATUS_MATURED_EVALUABLE),
    ]
    out = glr.grade_by_gate(
        enriched, gate_ids=("G-04",), min_calls=GATE_LEDGER_MIN_CALLS,
        firm_calls=GATE_LEDGER_FIRM_CALLS, min_tickers=GATE_LEDGER_MIN_TICKERS,
    )
    assert out[0]["n_excluded_counterfactual_false"] == 2
    # The evaluable tally must NOT also count them -- they are reported
    # separately, never folded into "still maturing" or "evaluable".
    assert out[0]["n_matured_evaluable"] == 1
    assert out[0]["n_not_matured"] == 0


def test_a_gate_that_only_ever_fired_non_binding_is_distinguishable_from_never_fired():
    """The exact production shape that motivated this fix: every row for a
    gate is non-binding. Without n_excluded_counterfactual_false, this is
    indistinguishable from a gate with zero rows at all."""
    never_fired = glr.grade_by_gate(
        [], gate_ids=("G-20",), min_calls=GATE_LEDGER_MIN_CALLS,
        firm_calls=GATE_LEDGER_FIRM_CALLS, min_tickers=GATE_LEDGER_MIN_TICKERS,
    )[0]
    fired_but_all_non_binding = glr.grade_by_gate(
        [_graded_row("LLY", gate_id="G-20", status=glr.STATUS_EXCLUDED_COUNTERFACTUAL_FALSE)],
        gate_ids=("G-20",), min_calls=GATE_LEDGER_MIN_CALLS,
        firm_calls=GATE_LEDGER_FIRM_CALLS, min_tickers=GATE_LEDGER_MIN_TICKERS,
    )[0]
    # Both show "building" with 0 evaluable/0 maturing -- that part is
    # legitimately identical. The exclusion count is what must differ.
    assert never_fired["n_excluded_counterfactual_false"] == 0
    assert fired_but_all_non_binding["n_excluded_counterfactual_false"] == 1
    assert never_fired != fired_but_all_non_binding


def test_grade_by_gate_tallies_low_composite_exclusions_separately():
    enriched = [
        _graded_row("AAA", gate_id="G-07", status=glr.STATUS_EXCLUDED_LOW_COMPOSITE),
        _graded_row("BBB", gate_id="G-07", status=glr.STATUS_MATURED_EVALUABLE),
    ]
    out = glr.grade_by_gate(
        enriched, gate_ids=("G-07",), min_calls=GATE_LEDGER_MIN_CALLS,
        firm_calls=GATE_LEDGER_FIRM_CALLS, min_tickers=GATE_LEDGER_MIN_TICKERS,
    )
    assert out[0]["n_excluded_low_composite"] == 1
    assert out[0]["n_matured_evaluable"] == 1


def test_grade_by_gate_tallies_source_mismatch_exclusions_separately():
    enriched = [
        _graded_row("AAA", gate_id="G-01", status=glr.STATUS_EXCLUDED_SOURCE_MISMATCH),
    ]
    out = glr.grade_by_gate(
        enriched, gate_ids=("G-01",), min_calls=GATE_LEDGER_MIN_CALLS,
        firm_calls=GATE_LEDGER_FIRM_CALLS, min_tickers=GATE_LEDGER_MIN_TICKERS,
    )
    assert out[0]["n_excluded_source_mismatch"] == 1


def test_all_four_exclusion_reasons_are_present_keys_on_every_non_market_wide_gate():
    """Every gate's output dict must carry all four exclusion-count keys,
    even at zero -- app.py's render checks `.get(key)` truthiness, so a
    MISSING key would silently render nothing (indistinguishable from a
    present zero) rather than raising, which would hide a future regression
    exactly like the one this test file section exists to catch."""
    out = glr.grade_by_gate(
        [], gate_ids=("G-04",), min_calls=GATE_LEDGER_MIN_CALLS,
        firm_calls=GATE_LEDGER_FIRM_CALLS, min_tickers=GATE_LEDGER_MIN_TICKERS,
    )[0]
    for key in (
        "n_excluded_null_composite", "n_excluded_low_composite",
        "n_excluded_counterfactual_false", "n_excluded_source_mismatch",
    ):
        assert key in out


# ─── 9. load_gate_suppressions() offline contract ──────────────────────────

class _FakeExecResult:
    def __init__(self, data):
        self.data = data


class _FakeQueryBuilder:
    """Mimics the .select().order().range().execute() chain
    load_gate_suppressions() builds."""

    def __init__(self, rows=None, raise_on_execute=False):
        self._rows = rows if rows is not None else []
        self._raise = raise_on_execute
        self._range = None

    def select(self, *_a, **_kw):
        return self

    def order(self, *_a, **_kw):
        return self

    def range(self, start, end):
        self._range = (start, end)
        return self

    def execute(self):
        if self._raise:
            raise RuntimeError("simulated transient Supabase failure")
        if self._range is not None:
            start, end = self._range
            return _FakeExecResult(self._rows[start:end + 1])
        return _FakeExecResult(self._rows)


class _FakeClient:
    def __init__(self, rows=None, raise_on_execute=False):
        self._rows = rows
        self._raise = raise_on_execute

    def table(self, _name):
        return _FakeQueryBuilder(self._rows, self._raise)


def test_load_gate_suppressions_no_creds_returns_none(monkeypatch):
    monkeypatch.setattr(db, "has_db", lambda: False)
    assert db.load_gate_suppressions() is None


def test_load_gate_suppressions_query_failure_returns_none(monkeypatch):
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "_client", lambda: _FakeClient(raise_on_execute=True))
    assert db.load_gate_suppressions() is None


def test_load_gate_suppressions_genuine_empty_result_returns_empty_list_not_none(monkeypatch):
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "_client", lambda: _FakeClient(rows=[]))
    out = db.load_gate_suppressions()
    assert out is not None
    assert out == []


def test_load_gate_suppressions_returns_real_rows(monkeypatch):
    rows = [{"ticker": "AAPL", "gate_id": "G-04", "rec_date": "2026-01-05"}]
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "_client", lambda: _FakeClient(rows=rows))
    out = db.load_gate_suppressions()
    assert out == rows


def test_load_gate_suppressions_paginates_past_page_size(monkeypatch):
    """2026-09-22 data-foundation pass: PostgREST's own server-side default
    row cap on an unpaginated `.select()` (already confirmed live on
    model_predictions and recommendations) applies identically here. A
    result set bigger than one page must still come back whole via
    `.range()` looping, not silently capped at the first page."""
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "_GATE_SUPPRESSIONS_PAGE_SIZE", 2)
    rows = [{"ticker": f"T{i}", "gate_id": "G-04", "rec_date": "2026-01-05"} for i in range(5)]
    monkeypatch.setattr(db, "_client", lambda: _FakeClient(rows=rows))
    out = db.load_gate_suppressions()
    assert len(out) == 5
    assert [r["ticker"] for r in out] == [f"T{i}" for i in range(5)]


# ─── 10. import-isolation redline ───────────────────────────────────────────

def test_gate_ledger_readout_never_imported_by_decision_or_sizing_modules():
    """This module is a RETROSPECTIVE MEASUREMENT and must be a dead end --
    it must never feed risk_advisor, exit_advisor, daily_briefing, scoring,
    or any sizing path (constants.py's GATE_LEDGER_* redline).

    risk.py is the actual live sizing engine (position_sizing /
    sizing_unavailable_reason, F-249/F-255's net_capital/max_capital cap) --
    it is neither "risk_advisor.py" nor *sizing*.py-named, so an earlier
    version of this test's file list missed it entirely, leaving the single
    highest-stakes property this test exists to enforce unchecked (Opus
    review finding, 2026-08-30). portfolio.py/ranking.py added as
    defense-in-depth since they also feed pick/sizing decisions."""
    repo = Path(__file__).parent.parent / "stock_analyzer"
    named = [
        "risk_advisor.py", "exit_advisor.py", "daily_briefing.py", "scoring.py",
        "risk.py", "portfolio.py", "ranking.py",
    ]
    sizing_named = [p.name for p in repo.glob("*sizing*.py")]
    checked = sorted(set(named) | set(sizing_named))
    for fname in checked:
        path = repo / fname
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        assert "gate_ledger_readout" not in text, (
            f"{fname} must never import/reference gate_ledger_readout -- this "
            "is a dead-end retrospective measurement module by design."
        )


# ─── 11. reuse invariant — no second alpha calculation ─────────────────────

def test_reuse_invariant_forward_alpha_result_flows_through_unchanged(monkeypatch):
    sentinel = -12.34
    calls = []

    def _fake_forward_alpha(*args, **kwargs):
        calls.append(args)
        return sentinel

    anchors = []

    def _recording(*args, **kwargs):
        anchors.append(kwargs.get("anchor", "surface"))
        return _fake_forward_alpha(*args, **kwargs)

    monkeypatch.setattr(glr, "forward_alpha_at_horizon", _recording)
    rows = [_row()]
    out = glr.enrich_and_grade(
        rows, today=TARGET_DATE, spy_close_by_date={},
        historical_close_fn=lambda *a, **k: 100.0,
        horizon_trading_days=HORIZON, composite_buy=COMPOSITE_BUY,
    )
    # two reads of the SAME function: the rec-date-close anchor (decides the status
    # and `alpha_pct`) and the call-time-price one (`alpha_pct_surface`, legacy headline)
    assert len(calls) == 2 and anchors == ["close", "surface"]
    assert out[0]["status"] == glr.STATUS_MATURED_EVALUABLE
    assert out[0]["alpha_pct"] == sentinel
    assert out[0]["alpha_pct_surface"] == sentinel


# ─── readout_footnotes() ────────────────────────────────────────────────────

def test_readout_footnotes_g20_flags_bull_day_only_undercount():
    notes = glr.readout_footnotes("G-20")
    assert len(notes) == 1
    assert "bull" in notes[0].lower()


def test_readout_footnotes_g23_flags_no_instrument():
    notes = glr.readout_footnotes("G-23")
    assert len(notes) == 1
    assert "instrument" in notes[0].lower() or "market" in notes[0].lower()


def test_readout_footnotes_g26_flags_earlier_gate_precedence_and_g25_cession():
    notes = glr.readout_footnotes("G-26")
    assert len(notes) == 2
    assert any("earlier gate" in n.lower() for n in notes)
    assert any("g-25" in n.lower() for n in notes)


def test_readout_footnotes_g07_discloses_pre_trust_rows_and_row_vs_ticker_counts():
    notes = glr.readout_footnotes("G-07")
    assert len(notes) == 1
    assert "2026-10-15" in notes[0]
    assert "one row per ticker" not in notes[0]
    assert "**" not in notes[0] and "$" not in notes[0]


def test_readout_footnotes_g16_discloses_pre_trust_rows():
    notes = glr.readout_footnotes("G-16")
    assert len(notes) == 1
    assert "2026-10-15" in notes[0]
    assert "**" not in notes[0] and "$" not in notes[0]


def test_readout_footnotes_unknown_gate_returns_empty():
    assert glr.readout_footnotes("G-04") == []
    assert glr.readout_footnotes("G-99") == []


# ─── roadmap B2 (2026-09-13) — new-lane smoke tests ─────────────────────────
# The readout needs ZERO code changes for the 5 new gates (G-02/G-05/G-06/
# G-13/G-18): enrich_and_grade only branches on lane == "new_pick", and
# grade_by_gate never reads lane at all. These pin that a mixed population
# including the two new lanes ("downgrade", "add_suppressed") doesn't crash
# and that every row still gets exactly one status.

def test_downgrade_lane_row_bypasses_new_pick_composite_filter():
    """A 'downgrade'-lane row (G-05/G-06/G-13) must NOT be subjected to the
    new_pick composite floor -- that filter is keyed on lane=='new_pick'
    literally, so a null/low composite on a downgrade row must still reach
    maturity/pricing like any add-lane row does."""
    rows = [_row(gate_id="G-13", lane="downgrade", composite_score=None)]
    out = glr.enrich_and_grade(
        rows, today=TARGET_DATE, spy_close_by_date=_spy_flat(REC_DATE, TARGET_DATE),
        historical_close_fn=lambda t, s, e: 105.0,
        horizon_trading_days=HORIZON, composite_buy=COMPOSITE_BUY,
    )
    assert out[0]["status"] == glr.STATUS_MATURED_EVALUABLE


def test_add_suppressed_lane_row_reaches_maturity_pricing_normally():
    rows = [_row(gate_id="G-02", lane="add_suppressed", composite_score=None)]
    out = glr.enrich_and_grade(
        rows, today=TARGET_DATE, spy_close_by_date=_spy_flat(REC_DATE, TARGET_DATE),
        historical_close_fn=lambda t, s, e: 105.0,
        horizon_trading_days=HORIZON, composite_buy=COMPOSITE_BUY,
    )
    assert out[0]["status"] == glr.STATUS_MATURED_EVALUABLE


def test_mixed_population_including_new_lanes_every_row_gets_one_status():
    """No row is ever dropped -- the invariant must hold for the new lanes
    too, in a population mixed with the original 9-site lanes."""
    rows = [
        _row(gate_id="G-04", lane="add_winner", ticker="AAA"),
        _row(gate_id="G-07", lane="new_pick", ticker="BBB", composite_score=COMPOSITE_BUY),
        _row(gate_id="G-02", lane="add_suppressed", ticker="CCC"),
        _row(gate_id="G-05", lane="downgrade", ticker="DDD"),
        _row(gate_id="G-06", lane="downgrade", ticker="EEE"),
        _row(gate_id="G-13", lane="downgrade", ticker="FFF"),
        _row(gate_id="G-18", lane="add_suppressed", ticker="GGG"),
    ]
    out = glr.enrich_and_grade(
        rows, today=TARGET_DATE, spy_close_by_date=_spy_flat(REC_DATE, TARGET_DATE),
        historical_close_fn=lambda t, s, e: 105.0,
        horizon_trading_days=HORIZON, composite_buy=COMPOSITE_BUY,
    )
    assert len(out) == len(rows)
    assert all(r.get("status") for r in out)

    graded = glr.grade_by_gate(
        out, gate_ids=("G-02", "G-05", "G-06", "G-13", "G-18"),
        min_calls=GATE_LEDGER_MIN_CALLS, firm_calls=GATE_LEDGER_FIRM_CALLS,
        min_tickers=GATE_LEDGER_MIN_TICKERS,
    )
    # One independent headline per new gate_id, in the requested order.
    assert [g["gate_id"] for g in graded] == ["G-02", "G-05", "G-06", "G-13", "G-18"]
    for g in graded:
        assert g["n_matured_evaluable"] == 1


# ─── one call per distinct (ticker, rec_date), owner decision 2026-10-18 ────

def _grade(rows, gid="G-04", min_calls=GATE_LEDGER_MIN_CALLS,
           firm_calls=GATE_LEDGER_FIRM_CALLS, min_tickers=GATE_LEDGER_MIN_TICKERS):
    return glr.grade_by_gate(
        rows, gate_ids=(gid,), min_calls=min_calls, firm_calls=firm_calls,
        min_tickers=min_tickers,
    )[0]


def _src(row, source):
    r = dict(row)
    r["source"] = source
    return r


def _dup(rows):
    """Each row recorded twice: once by the app, once by the cron."""
    return [_src(r, "app") for r in rows] + [_src(r, "cron") for r in rows]


def test_app_and_cron_rows_same_ticker_day_count_as_one_call():
    rows = _dup([_graded_row("AAA")])
    out = _grade(rows)
    assert out["n_matured_evaluable"] == 1
    assert out["n_matured_evaluable_rows"] == 2


def test_same_ticker_different_days_count_separately():
    rows = [_graded_row("AAA", rec_date=date(2026, 1, 5)),
            _graded_row("AAA", rec_date=date(2026, 1, 6))]
    assert _grade(rows)["n_matured_evaluable"] == 2


def test_ticker_case_and_whitespace_do_not_split_a_call():
    rows = [_graded_row("aaa"), _graded_row(" AAA ")]
    out = _grade(rows)
    assert out["n_matured_evaluable"] == 1
    assert out["n_distinct_tickers_evaluable"] == 1


def test_duplicated_calls_at_min_calls_are_early_not_firm():
    # Raw rows (2x) cross the firm bar; calls do not.
    n = GATE_LEDGER_MIN_CALLS
    assert 2 * n >= GATE_LEDGER_FIRM_CALLS > n
    out = _grade(_dup(_n_rows(n, GATE_LEDGER_MIN_TICKERS)))
    assert out["n_matured_evaluable"] == n
    assert out["n_matured_evaluable_rows"] == 2 * n
    assert out["band"] == "early"


def test_duplicated_calls_one_below_min_calls_stay_building():
    n = GATE_LEDGER_MIN_CALLS - 1
    assert 2 * n >= GATE_LEDGER_MIN_CALLS
    out = _grade(_dup(_n_rows(n, GATE_LEDGER_MIN_TICKERS)))
    assert out["n_matured_evaluable"] == n
    assert out["band"] == "building"


def test_mixed_status_call_counts_once_as_evaluable():
    rows = [_src(_graded_row("AAA"), "app"),
            _src(_graded_row("AAA", status=glr.STATUS_MATURED_UNPRICEABLE), "cron")]
    out = _grade(rows)
    assert out["n_matured_evaluable"] == 1
    assert out["n_matured_unpriceable"] == 0


def test_counterfactual_true_app_and_false_cron_count_once_as_evaluable():
    rows = [_src(_graded_row("AAA"), "app"),
            _src(_graded_row("AAA", status=glr.STATUS_EXCLUDED_COUNTERFACTUAL_FALSE), "cron")]
    out = _grade(rows)
    assert out["n_matured_evaluable"] == 1
    assert out["n_excluded_counterfactual_false"] == 0


def test_rows_without_ticker_or_parseable_date_are_individual_calls():
    no_ticker = [_graded_row("", rec_date=REC_DATE), _graded_row("", rec_date=REC_DATE)]
    assert _grade(no_ticker)["n_matured_evaluable"] == 2
    bad_date = [_graded_row("AAA", rec_date="not-a-date"),
                _graded_row("AAA", rec_date="not-a-date")]
    assert _grade(bad_date)["n_matured_evaluable"] == 2


def test_not_matured_pair_counts_as_one_call():
    rows = _dup([_graded_row("AAA", status=glr.STATUS_NOT_MATURED)])
    out = _grade(rows)
    assert out["n_not_matured"] == 1


def test_mean_alpha_unchanged_by_duplication():
    base = [_graded_row("AAA", alpha=2.0), _graded_row("BBB", alpha=4.0)]
    single = _grade(base)["mean_alpha_pct"]
    doubled = _grade(_dup(base))["mean_alpha_pct"]
    assert single == doubled == pytest.approx(3.0)


def test_precedence_order_below_the_evaluated_statuses():
    order = [glr.STATUS_EXCLUDED_LOW_COMPOSITE, glr.STATUS_EXCLUDED_NULL_COMPOSITE,
             glr.STATUS_EXCLUDED_COUNTERFACTUAL_FALSE, glr.STATUS_EXCLUDED_SOURCE_MISMATCH]
    keys = {
        glr.STATUS_EXCLUDED_LOW_COMPOSITE: "n_excluded_low_composite",
        glr.STATUS_EXCLUDED_NULL_COMPOSITE: "n_excluded_null_composite",
        glr.STATUS_EXCLUDED_COUNTERFACTUAL_FALSE: "n_excluded_counterfactual_false",
        glr.STATUS_EXCLUDED_SOURCE_MISMATCH: "n_excluded_source_mismatch",
    }
    for i, hi in enumerate(order):
        for lo in order[i + 1:]:
            out = _grade([_graded_row("AAA", status=hi), _graded_row("AAA", status=lo)])
            assert out[keys[hi]] == 1, (hi, lo)
            assert out[keys[lo]] == 0, (hi, lo)


def test_g01_app_nonbinding_plus_cron_binding_reads_counterfactual_false():
    rows = [_graded_row("AAA", gate_id="G-01", status=glr.STATUS_EXCLUDED_COUNTERFACTUAL_FALSE),
            _graded_row("AAA", gate_id="G-01", status=glr.STATUS_EXCLUDED_SOURCE_MISMATCH)]
    out = _grade(rows, gid="G-01")
    assert out["n_excluded_counterfactual_false"] == 1
    assert out["n_excluded_source_mismatch"] == 0


def test_g01_app_evaluable_plus_cron_source_mismatch_counts_one_evaluable():
    rows = [_graded_row("AAA", gate_id="G-01"),
            _graded_row("AAA", gate_id="G-01", status=glr.STATUS_EXCLUDED_SOURCE_MISMATCH)]
    out = _grade(rows, gid="G-01")
    assert out["n_matured_evaluable"] == 1
    assert out["n_excluded_source_mismatch"] == 0

"""A4 C3b-2: the `conc_trim` rec_events history row, and `single_name_concentration` retired.

Written by the lead BEFORE the code (TDD; docs/plans/tuneup-sell.md "C3 build spec", owner
answers 2026-12-22):
- Q4: the >18% Act Today trim gets a NEW rec_type (`conc_trim`) starting at its ship date,
  never a widened `rebal_trim`; no backfill; no METRICS_VERSION bump.
- Q2: `single_name_concentration` stops being captured at the C3b ship
  (`rec_events_readout.RETIRED_REC_TYPES`); its old rows still mature and grade.
- Q2 (C3 answers): `conc_trim` skips a ticker `rebal_trim` emitted or skipped in the same run,
  so the two types never both record the same name in a run (and no conc_trim row at all
  when that dedup read fails).
- The row mirrors the live Act Today card: it is built from
  `concentration_trim.decide` (never a second copy of the rule) and only where the live card is
  a sized trim (outside earnings week, ≥ 1 share, a price to size it).
"""
from __future__ import annotations

import datetime

import pandas as pd
import pytest

from stock_analyzer import concentration_trim, trim_sizing
from stock_analyzer import rec_events_capture as rec
from stock_analyzer import rec_events_readout as ro
from stock_analyzer.constants import (
    REBALANCE_TRIM_PNL_PCT,
    SINGLE_NAME_CEILING,
    SINGLE_NAME_TRIM_TRIGGER,
)

FIRED = datetime.date(2026, 12, 23)
FIRED_S = "2026-12-23"


def _row(t, w, shares=100, price=50.0, pnl=5.0, score=70.0):
    return {"Ticker": t, "Weight (%)": w, "Shares": shares, "Shares Exact": shares,
            "Price": price, "Market Value": shares * price if price == price else 0.0,
            "P&L (%)": pnl, "Score": score, "Score Available": True}


def _df(*rows):
    return pd.DataFrame(list(rows))


def _build(df, rebal=None, days=None):
    return rec._build_conc_trim_rows(df, FIRED_S, set(rebal or ()), dict(days or {}))


# ── the generator ─────────────────────────────────────────────────────────────

def test_a_sized_trim_outside_the_window_writes_one_conc_trim_row():
    rows = _build(_df(_row("aaa", 20.0)))
    assert len(rows) == 1
    r = rows[0]
    n = trim_sizing.shares_to_trim(100, 20.0, SINGLE_NAME_CEILING)
    assert r["rec_type"] == "conc_trim"
    assert r["ticker"] == "AAA"
    assert r["fired_date"] == FIRED_S
    assert r["source"] == rec._SOURCE
    assert r["metric_name"] == "single_name_pct"
    assert r["metric_before"] == pytest.approx(20.0)
    assert r["metric_predicted_after"] == pytest.approx(SINGLE_NAME_CEILING)
    assert r["rec_dollars"] == pytest.approx(n * 50.0)
    assert r["price_at_rec"] is None
    assert r["sector"] is None and r["candidates"] is None and r["corr_coverage_n"] is None


@pytest.mark.parametrize("row,days", [
    (_row("EDGE", SINGLE_NAME_TRIM_TRIGGER), {}),      # exactly 18.0: no live card
    (_row("MID", 16.0), {}),                           # 15-18: no trim
    (_row("ERN", 20.0), {"ERN": 3}),                   # earnings week: the earnings rule owns it
    (_row("SUB", 19.0, shares=4), {}),                 # under one share: "No trim today"
    (_row("UNR", None), {}),                           # unread weight
    (_row("NOPX", 20.0, price=float("nan")), {}),      # no price: no live card, no row
])
def test_no_row_where_the_live_card_sizes_no_trim(row, days):
    assert _build(_df(row), days=days) == []


def test_window_keys_match_case_insensitively():
    assert _build(_df(_row("ern", 20.0)), days={"ERN": 3}) == []


def test_the_row_uses_the_live_decision_not_a_copy(monkeypatch):
    calls = []
    real = concentration_trim.decide

    def spy(*a, **k):
        calls.append(a)
        return real(*a, **k)

    monkeypatch.setattr(concentration_trim, "decide", spy)
    _build(_df(_row("AAA", 20.0)))
    assert calls, "conc_trim capture must call concentration_trim.decide"


def test_a_ticker_rebal_trim_recorded_this_run_gets_no_conc_trim_row():
    assert _build(_df(_row("AAA", 20.0), _row("BBB", 21.0)), rebal={"AAA"}) == [
        r for r in _build(_df(_row("BBB", 21.0)))]


@pytest.mark.parametrize("bad", [None, pd.DataFrame(), "not a frame"])
def test_empty_or_bad_frame_is_no_rows(bad):
    assert rec._build_conc_trim_rows(bad, FIRED_S, set(), {}) == []


# ── the orchestrator ──────────────────────────────────────────────────────────

def _orchestrate(monkeypatch, df, actions):
    monkeypatch.setattr(rec, "rebalance_actions", lambda port_df, **_kw: actions)
    monkeypatch.setattr(rec, "diversification_recommendations", lambda *a, **kw: [])
    return rec.build_rec_event_rows(FIRED, df, {}, {}, None, None, {}, {}, 50_000.0)


def test_rebal_trim_and_conc_trim_split_one_run_without_double_credit(monkeypatch):
    big_gain = REBALANCE_TRIM_PNL_PCT + 10.0
    df = _df(_row("AAA", 22.0, pnl=big_gain), _row("BBB", 20.0, pnl=5.0))
    rows = _orchestrate(monkeypatch, df, [
        {"type": "trim", "ticker": "AAA", "weight": 22.0, "pnl": big_gain, "trim_val": 1000.0},
    ])
    by = {(r["rec_type"], r["ticker"]) for r in rows}
    assert ("rebal_trim", "AAA") in by
    assert ("conc_trim", "BBB") in by
    assert ("conc_trim", "AAA") not in by          # one sale, one row


def test_a_skipped_rebal_trim_still_dedups_conc_trim(monkeypatch):
    big_gain = REBALANCE_TRIM_PNL_PCT + 10.0
    df = _df(_row("AAA", 22.0, pnl=big_gain))
    rows = _orchestrate(monkeypatch, df, [
        {"type": "trim", "ticker": "AAA", "weight": 22.0, "pnl": big_gain, "trim_val": 0.0,
         "trim_shares": 0},
    ])
    assert ("conc_trim", "AAA") not in {(r["rec_type"], r["ticker"]) for r in rows}


def test_single_name_concentration_is_retired_and_writes_no_row(monkeypatch):
    assert "single_name_concentration" in ro.RETIRED_REC_TYPES
    rows = _orchestrate(monkeypatch, _df(_row("BBB", 20.0, score=80.0)), [])
    assert "single_name_concentration" not in {r["rec_type"] for r in rows}


def test_un_retiring_brings_single_name_concentration_back(monkeypatch):
    monkeypatch.setattr(ro, "RETIRED_REC_TYPES", {})
    rows = _orchestrate(monkeypatch, _df(_row("BBB", 20.0, score=80.0)), [])
    assert "single_name_concentration" in {r["rec_type"] for r in rows}


def test_a_raising_conc_trim_generator_blanks_no_other_generator(monkeypatch):
    big_gain = REBALANCE_TRIM_PNL_PCT + 10.0

    def boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(rec, "_build_conc_trim_rows", boom)
    rows = _orchestrate(monkeypatch, _df(_row("AAA", 22.0, pnl=big_gain)), [
        {"type": "trim", "ticker": "AAA", "weight": 22.0, "pnl": big_gain, "trim_val": 1000.0},
    ])
    assert ("rebal_trim", "AAA") in {(r["rec_type"], r["ticker"]) for r in rows}


# ── the readout and its readers ───────────────────────────────────────────────

def test_retirement_date_is_an_iso_date_on_or_after_the_c3b_ship():
    d = datetime.date.fromisoformat(ro.RETIRED_REC_TYPES["single_name_concentration"])
    assert d >= datetime.date(2026, 12, 22)


def test_conc_trim_is_a_graded_sell_confirmed_by_the_act_today_button():
    assert "conc_trim" in ro._TRIM_TYPES
    assert ro._DIRECTION_FOR_TYPE["conc_trim"] == "SELL"
    # Act Today's sell button logs trigger "RECOMMENDATION" (app.py _render_sell_per_act_today)
    assert ro._CONFIRMING_TRIGGER["conc_trim"] == "RECOMMENDATION"


def test_conc_trim_grades_on_the_single_name_substrate():
    from stock_analyzer.predictive_analytics import _advance_trading_days
    r = {"rec_type": "conc_trim", "metric_predicted_after": SINGLE_NAME_CEILING}
    target = _advance_trading_days(FIRED, 20)
    out = ro._compute_outcome(r, FIRED, 20, {
        target.isoformat(): {"max_single_name_pct": 16.0, "top_sector_pct": 30.0}}, None, None)
    assert out["predicted"] == pytest.approx(SINGLE_NAME_CEILING)
    assert out["realized_max_single_name_pct"] == pytest.approx(16.0)


def test_conc_trim_footnotes_name_the_population_rebal_trim_misses():
    notes = ro.readout_footnotes("conc_trim")
    assert notes and any("rebal" in n.lower() or "rebalancer trim" in n.lower() for n in notes)
    assert ro.retired_caption("conc_trim") is None
    assert ro.retired_caption("single_name_concentration").startswith("Retired ")


def test_a_sale_after_the_act_today_trim_is_not_read_as_unprompted():
    from stock_analyzer import debrief_unprompted, performance_review
    assert "conc_trim" in debrief_unprompted.SELL_ASK_TYPES
    assert "conc_trim" in performance_review._REC_TYPES


def test_the_app_readout_labels_conc_trim():
    import pathlib
    src = pathlib.Path(__file__).resolve().parents[1].joinpath("app.py").read_text(encoding="utf-8")
    assert '"conc_trim":' in src


def test_a_failed_earnings_read_writes_no_conc_trim_row(monkeypatch):
    # fail closed: the live card's earnings window couldn't be checked, so no row is recorded
    def boom(*a, **k):
        raise RuntimeError("earnings read failed")

    monkeypatch.setattr(rec, "earnings_days_by_ticker", boom)
    rows = _orchestrate(monkeypatch, _df(_row("BBB", 20.0)), [])
    assert "conc_trim" not in {r["rec_type"] for r in rows}


def test_a_failed_rebal_trim_dedup_read_writes_no_conc_trim_row(monkeypatch):
    # fail closed: without rebal_trim's emitted + skipped set, conc_trim could record a name
    # rebal_trim owns, and both rows would survive the collapse
    def boom(*a, **k):
        raise KeyError("P&L (%)")

    big_gain = REBALANCE_TRIM_PNL_PCT + 10.0
    df = _df(_row("AAA", 22.0, pnl=big_gain), _row("BBB", 20.0, pnl=5.0))
    monkeypatch.setattr(rec, "rebalance_actions", boom)
    monkeypatch.setattr(rec, "diversification_recommendations", lambda *a, **kw: [])
    rows = rec.build_rec_event_rows(FIRED, df, {}, {}, None, None, {}, {}, 50_000.0)
    assert "conc_trim" not in {r["rec_type"] for r in rows}


def test_a_non_finite_price_writes_no_conc_trim_row():
    assert _build(_df(_row("INF", 20.0, price=float("inf")))) == []


def test_the_footnote_makes_no_one_sale_one_row_claim():
    notes = " ".join(ro.readout_footnotes("conc_trim"))
    assert "one sale credits" not in notes
    assert "same run" in notes


def test_a_sale_after_a_conc_trim_row_reads_engine_aligned():
    from stock_analyzer import self_track_record as stv
    from stock_analyzer.constants import SELF_TRACK_SELL_RELIABLE_LOG_START, SELF_TRACK_SELL_SIGNAL_WINDOW_DAYS
    sell_day = datetime.date(2026, 12, 23)
    trade = {"id": 1, "ticker": "AAA", "traded_at": sell_day.isoformat(), "action": "SELL",
             "shares": 10.0, "price": 100.0, "user_thesis": ""}
    ev = pd.DataFrame([{"rec_type": "conc_trim", "ticker": "AAA",
                        "fired_date": sell_day.isoformat()}])
    r = stv.classify_sells(
        pd.DataFrame([trade]), pd.DataFrame(columns=["ticker", "signal_date", "signal_type"]),
        SELF_TRACK_SELL_RELIABLE_LOG_START, SELF_TRACK_SELL_SIGNAL_WINDOW_DAYS,
        rec_events_df=ev)[0]
    assert r["bucket"] == "engine_aligned" and r["matched_call"] == "conc_trim"


def test_conc_trim_is_a_self_track_record_sell_call_with_a_coverage_label():
    from stock_analyzer import debrief_unprompted, self_track_record as stv
    assert "conc_trim" in stv._SELL_EVENT_TYPES
    assert ("conc_trim", "Act Today single-name trims", "events") in stv._COVERAGE_LABELS
    assert "conc_trim" in stv.matched_call_coverage(None, None)
    assert debrief_unprompted.SELL_ASK_TYPES.count("conc_trim") == 1   # inherited, not repeated

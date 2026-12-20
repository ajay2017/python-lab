"""YfBatchDropsTicker C3: the pre-registered readout (`yf_drop_readout`) and its CLI.

Pure aggregation over `yf_watch_hourly` row dicts (CSV values arrive as strings). The
verdict boundaries are the owner's D5 values, pre-registered 2026-12-19.
"""
from __future__ import annotations

import importlib.util
import json
import pathlib

import pytest

from stock_analyzer import yf_drop_readout as ydr

pytestmark = [pytest.mark.fast]

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_ALL_16 = {
    "sector_returns", "factor_etfs", "scorecard_ohlc", "monthly_spy", "benchmark_mirror",
    "macro_regime", "cross_asset", "market_trend", "historical_close", "market_indices",
    "live_prices", "scanner_sectors", "scanner_movers", "stress_drawdowns",
    "stress_window", "ticker_liveness",
}


def _row(site="sector_returns", day="2026-12-21", hour=10, calls=1, isolated=0, outage=0,
         dt=None, sets=None, inflight=1, eligible=None, **kw):
    """One hourly row. `sets` = isolated_sets; `eligible` defaults to `calls`."""
    r = {"hour_label": f"{day}T{hour:02d}-0500", "service": "cron-scan", "site": site,
         "calls": calls, "raised": 0, "batch_empty": 0, "tickers_req": calls * 5,
         "absent": 0, "all_nan": 0, "stale": 0, "drop_calls": isolated + outage,
         "isolated_calls": isolated, "outage_calls": outage, "inflight_max": inflight,
         "eligible_calls": calls if eligible is None else eligible,
         "dropped_tickers": dt if dt is not None else {},
         "isolated_sets": sets if sets is not None else {}}
    r.update(kw)
    return r


def _iso_row(n_calls=1, sig="A", **kw):
    """n_calls isolated calls, each dropping exactly `sig` (comma-joined tickers)."""
    dt = {t: n_calls for t in sig.split(",")}
    return _row(calls=n_calls, isolated=n_calls, dt=dt, sets={sig: n_calls}, **kw)


def _v(rows, site="sector_returns"):
    return ydr.verdict(ydr.aggregate(rows)[site])


# ── the pre-registered values ───────────────────────────────────────────────
def test_pre_registered_values_and_sites():
    assert ydr.MIN_CALLS == 50
    assert ydr.PERSISTENT_SHARE == 0.8
    assert ydr.ISOLATED_CALL_PCT == 2.0
    assert ydr.ISOLATED_SESSIONS == 3
    assert set(ydr.DECISION_SITES) == {
        "sector_returns", "market_indices", "macro_regime", "cross_asset", "factor_etfs",
        "live_prices", "scanner_sectors", "scanner_movers", "market_trend"}
    assert set(ydr.DECISION_SITES) <= _ALL_16


def test_the_module_docstring_states_the_trigger_before_data():
    doc = ydr.__doc__
    assert "PRE-REGISTERED 2026-12-19" in doc and "2027-01-08" in doc
    assert "BUILD the re-request helper" in doc and "NOT ENOUGH DATA" in doc
    assert "eligible" in doc and "isolated signature" in doc
    assert "false BUILD" in doc and "LOWER BOUND" not in doc


# ── verdict boundaries (denominator = eligible calls) ───────────────────────
def test_under_50_eligible_calls_is_not_enough_data_even_with_many_drops():
    assert _v([_iso_row(49)]) == ydr.NOT_ENOUGH
    assert _v([_row(calls=50)]) == ydr.NO_HELPER
    # 100 calls but only 49 eligible (single-ticker checks): still not enough.
    assert _v([_row(calls=100, eligible=49)]) == ydr.NOT_ENOUGH


def test_two_percent_of_eligible_calls_is_the_boundary():
    def rows(eligible, n_iso):
        return [_iso_row(n_iso), _row(hour=11, calls=eligible - n_iso)]
    assert _v(rows(50, 1)) == ydr.BUILD            # exactly 2.0%
    assert _v(rows(51, 1)) == ydr.NO_HELPER        # 1.96%
    assert _v(rows(100, 2)) == ydr.BUILD
    assert _v(rows(100, 1)) == ydr.NO_HELPER
    # Non-eligible calls do not dilute the percentage: 1 isolated of 50 eligible = 2%
    # even though the site made 500 calls in all.
    assert _v([_iso_row(1), _row(hour=11, calls=500, eligible=49)]) == ydr.BUILD


def test_three_distinct_sessions_is_the_boundary():
    def rows(days):
        return [_iso_row(1, day=d) for d in days] + [_row(day="2026-12-30", calls=597)]
    # 1 per day, far under 2%: only the session count can trigger.
    assert _v(rows(["2026-12-21", "2026-12-22"])) == ydr.NO_HELPER
    assert _v(rows(["2026-12-21", "2026-12-22", "2026-12-23"])) == ydr.BUILD
    # Three drops on ONE session do not count as three sessions.
    assert _v([_iso_row(1, hour=h) for h in (10, 11, 12)]
              + [_row(day="2026-12-30", calls=1000)]) == ydr.NO_HELPER


def test_outage_calls_and_raised_never_trigger():
    assert _v([_row(calls=100, outage=50)]) == ydr.NO_HELPER
    assert _v([_row(calls=100, raised=30, batch_empty=30)]) == ydr.NO_HELPER


# ── persistent tickers and co-occurrence ────────────────────────────────────
def _dead_rows(n_calls=100, dead_in=None):
    """n_calls one-call hours, each an isolated call that dropped DEAD (in `dead_in`)."""
    dead_in = n_calls if dead_in is None else dead_in
    rows = []
    for i in range(n_calls):
        day = f"2026-12-{10 + i // 24:02d}"
        if i < dead_in:
            rows.append(_iso_row(1, "DEAD", day=day, hour=i % 24))
        else:
            rows.append(_row(day=day, hour=i % 24))
    return rows


def test_a_ticker_dropped_in_80_percent_of_eligible_calls_is_persistent_and_excluded():
    s = ydr.aggregate(_dead_rows(100, 80))["sector_returns"]
    assert s["persistent"] == ["DEAD"]
    assert s["isolated_nonpersistent"] == 0 and s["sessions"] == 0
    assert ydr.verdict(s) == ydr.NO_HELPER


def test_a_ticker_dropped_in_79_percent_is_not_persistent():
    s = ydr.aggregate(_dead_rows(100, 79))["sector_returns"]
    assert s["persistent"] == [] and s["isolated_nonpersistent"] == 79
    assert ydr.verdict(s) == ydr.BUILD


def test_persistent_denominator_is_eligible_calls_not_all_calls():
    # DEAD in 40 of 50 eligible calls (80%) although the site made 200 calls in all.
    rows = _dead_rows(50, 40) + [_row(day="2026-12-30", calls=150, eligible=0)]
    assert ydr.aggregate(rows)["sector_returns"]["persistent"] == ["DEAD"]


def test_a_dead_ticker_alone_in_every_call_is_no_helper_needed():
    assert _v(_dead_rows(100, 100)) == ydr.NO_HELPER


def test_co_occurrence_dead_plus_a_live_drop_counts_as_non_persistent():
    # 100 eligible calls, all isolated, DEAD in every one; OTHER also dropped in 5 of them
    # on 5 different ET dates: 5 non-persistent isolated calls = 5%, 5 sessions -> BUILD.
    rows = [_iso_row(1, "DEAD,OTHER", day=f"2026-12-{10 + i:02d}") for i in range(5)]
    rows += [_iso_row(1, "DEAD", day=f"2026-12-{15 + i // 24:02d}", hour=i % 24)
             for i in range(95)]
    s = ydr.aggregate(rows)["sector_returns"]
    assert s["eligible_calls"] == 100
    assert s["persistent"] == ["DEAD"]
    assert s["isolated_nonpersistent"] == 5 and s["sessions"] == 5
    assert ydr.verdict(s) == ydr.BUILD


def test_more_overflow_is_never_counted_and_never_persistent():
    rows = [_row(calls=100, isolated=3, dt={"+more": 100}, sets={"+more": 3})]
    s = ydr.aggregate(rows)["sector_returns"]
    assert s["persistent"] == [] and s["isolated_nonpersistent"] == 0 and s["sessions"] == 0


def test_a_signature_of_only_persistent_tickers_is_excluded():
    rows = [_iso_row(1, "DEAD,GONE", day=f"2026-12-{10 + i // 24:02d}", hour=i % 24)
            for i in range(60)]
    s = ydr.aggregate(rows)["sector_returns"]
    assert s["persistent"] == ["DEAD", "GONE"] and s["isolated_nonpersistent"] == 0


# ── aggregation details ─────────────────────────────────────────────────────
def test_csv_strings_and_json_columns_are_normalised():
    r = {k: str(v) for k, v in _row(calls=60, isolated=2, dt={"AAA": 2},
                                    sets={"AAA": 2}).items()
         if k not in ("dropped_tickers", "isolated_sets")}
    r["dropped_tickers"] = json.dumps({"AAA": 2})
    r["isolated_sets"] = json.dumps({"AAA": 2})
    s = ydr.aggregate([r])["sector_returns"]
    assert s["calls"] == 60 and s["eligible_calls"] == 60
    assert s["isolated_calls"] == 2 and s["isolated_nonpersistent"] == 2
    bad = dict(r, isolated_sets="{not json", eligible_calls="x")
    sb = ydr.aggregate([bad])["sector_returns"]
    assert sb["eligible_calls"] == 0 and sb["isolated_nonpersistent"] == 0
    assert ydr.normalize_row({"site": "", "hour_label": "2026-12-21T10-0500"}) is None
    assert ydr.normalize_row("nope") is None


def test_by_kind_and_inflight_shares():
    rows = [
        _row(calls=10, isolated=1, absent=1, inflight=2, dt={"A": 1}, sets={"A": 1}),
        _row(hour=11, calls=10, all_nan=2, stale=3, drop_calls=2, inflight=1),
        _row(hour=12, calls=10, inflight=3),
    ]
    s = ydr.aggregate(rows)["sector_returns"]
    assert (s["absent"], s["all_nan"], s["stale"]) == (1, 2, 3)
    assert s["rows"] == 3 and s["inflight_multi_rows"] == 2
    assert s["drop_rows"] == 2 and s["inflight_multi_drop_rows"] == 1


def test_report_gives_verdicts_only_to_decision_feeding_sites():
    rows = [_row(site="sector_returns", calls=60), _row(site="stress_window", calls=60, isolated=30)]
    text = ydr.report(rows)
    assert "stress_window (report only)" in text
    assert "sector_returns (decision-feeding)" in text
    verdict_block = text.split("D5 verdicts")[1]
    assert "  sector_returns: no helper needed" in verdict_block
    assert "stress_window" not in verdict_block
    assert "  market_indices: NOT ENOUGH DATA" in verdict_block      # no rows at all
    assert "Step 3: not decided" in verdict_block


def test_report_step3_lines():
    def rows_for(calls, n_iso):
        return [_iso_row(n_iso, site=s) if n_iso else _row(site=s)
                for s in ydr.DECISION_SITES] + [
            _row(site=s, hour=12, calls=calls) for s in ydr.DECISION_SITES]
    assert "Step 3: close it" in ydr.report(rows_for(60, 0))
    assert "Step 3: BUILD the shared re-request helper" in ydr.report(rows_for(60, 5))
    assert ydr.report([]).strip().endswith("No rows.")


# ── CLI ─────────────────────────────────────────────────────────────────────
def _cli():
    spec = importlib.util.spec_from_file_location("yf_drop_readout_cli",
                                                  _ROOT / "scripts" / "yf_drop_readout.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_cli_reads_a_csv_and_prints_the_report(tmp_path, capsys):
    import csv
    p = tmp_path / "rows.csv"
    cols = ["hour_label", "hour_start", "service", "proc_started_at", "site", "calls", "raised",
            "batch_empty", "tickers_req", "absent", "all_nan", "stale", "drop_calls",
            "isolated_calls", "outage_calls", "inflight_max", "dropped_tickers",
            "isolated_sets", "eligible_calls"]
    with p.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        r = _row(calls=60, isolated=2, dt={"AAA": 2}, sets={"AAA": 2})
        r["dropped_tickers"] = json.dumps(r["dropped_tickers"])
        r["isolated_sets"] = json.dumps(r["isolated_sets"])
        w.writerow(r)
    assert _cli().main(["yf_drop_readout.py", str(p)]) == 0
    out = capsys.readouterr().out
    assert "  sector_returns: BUILD the re-request helper" in out     # 2 of 60 calls = 3.3%


def test_cli_usage_and_missing_file(tmp_path, capsys):
    cli = _cli()
    assert cli.main(["x"]) == 2
    assert cli.main(["x", str(tmp_path / "nope.csv")]) == 2

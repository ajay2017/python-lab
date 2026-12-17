"""ExitSignalFlicker C2 (docs/plans/exit-signal-flicker.md): scripts/exit_flicker_readout.py, the
CSV-driven runner. I/O only; every price comes from an injected loader, so no network.
"""
import importlib.util
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from tests.test_exit_flicker_readout import _CRASH, _END, _SS, raw_frame

pytestmark = pytest.mark.fast

_ROOT = Path(__file__).resolve().parent.parent
_SPEC = importlib.util.spec_from_file_location("exit_flicker_readout_script",
                                               _ROOT / "scripts" / "exit_flicker_readout.py")
S = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(S)

_SIGHT_COLS = ["id", "seen_at", "session_date", "phase", "price_session", "source", "ticker", "assessed",
               "tier", "risk_off", "price", "price_cached", "dd_from_peak_pct", "basis"]
_SIG_COLS = ["id", "ticker", "signal_date", "signal_type", "price_at_signal", "dd_from_peak_pct",
             "pnl_pct", "below_ma_count", "rel_strength", "surfaced_at"]
_TRADE_COLS = ["id", "ticker", "action", "shares", "price", "traded_at", "asset_type"]


def write_inputs(d: Path, *, sightings=(), signals=(), trades=None):
    trades = trades if trades is not None else [
        [1, "AAA", "BUY", 10, 100.0, "2026-11-20 15:00:00+00", "stock"],
        [2, "RY.TO", "BUY", 5, 50.0, "2026-11-20 15:00:00+00", "stock"]]
    pd.DataFrame(list(sightings), columns=_SIGHT_COLS).to_csv(d / "sightings.csv", index=False)
    pd.DataFrame(list(signals), columns=_SIG_COLS).to_csv(d / "exit_signals.csv", index=False)
    pd.DataFrame(list(trades), columns=_TRADE_COLS).to_csv(d / "trades.csv", index=False)
    return d


def fake_fetch(calls=None):
    def fetch(symbol, start, end):
        if calls is not None:
            calls.append((symbol, start, end))
        if symbol == "SPY":
            return raw_frame(_SS, np.full(200, 500.0))
        if symbol == "AAA":
            return raw_frame(_SS, _CRASH)
        return None
    return fetch


def run(argv, capsys, *, today=date(2027, 1, 12), fetch=None):
    code = S.main(argv, fetch=fetch or fake_fetch(), today=today)
    cap = capsys.readouterr()
    return code, cap.out, cap.err


# ── inputs ───────────────────────────────────────────────────────────────────

def test_parse_expect_and_errors():
    assert S.parse_expect("sightings=3,signals=4,trades=5") == {"sightings": 3, "signals": 4, "trades": 5}
    for bad in ("sightings=3,signals=4", "sightings=3,signals=4,trades=x", "sightings=1,sightings=1,trades=1",
                "foo=1,signals=1,trades=1", "sightings,signals,trades"):
        with pytest.raises(ValueError):
            S.parse_expect(bad)


def test_load_csvs_reads_text_booleans_and_numeric_trade_columns(tmp_path):
    write_inputs(tmp_path, sightings=[[1, "t", "2026-12-14", "pre_open", "2026-12-11", "cron_premarket", "AAA",
                                       "true", "EXIT", "false", 100.0, "false", 12.0, "full"]])
    fr = S.load_csvs(tmp_path)
    assert fr["sightings"]["assessed"].tolist() == ["true"] and fr["sightings"]["price_cached"].tolist() == ["false"]
    assert fr["trades"]["shares"].tolist() == [10, 5] and fr["trades"]["id"].dtype.kind in "if"


def test_missing_file_aborts(tmp_path, capsys):
    write_inputs(tmp_path)
    (tmp_path / "exit_signals.csv").unlink()
    with pytest.raises(SystemExit) as e:
        S.main(["--from-csv", str(tmp_path), "--validate-only"], fetch=fake_fetch(), today=date(2026, 12, 22))
    assert "exit_signals.csv" in str(e.value)


def test_expect_mismatch_aborts_before_any_price_fetch(tmp_path, capsys):
    write_inputs(tmp_path)
    calls = []
    code, out, err = run(["--from-csv", str(tmp_path), "--validate-only", "--expect", "sightings=0,signals=0,trades=3"],
                         capsys, today=date(2026, 12, 22), fetch=fake_fetch(calls))
    assert code == 2 and "trades: 2 rows read, 3 expected" in err and out == "" and calls == []
    assert S.check_expect({"sightings": [], "signals": [], "trades": [1, 2]},
                          {"sightings": 0, "signals": 0, "trades": 2}) is None
    assert S.check_expect({"sightings": [], "signals": [], "trades": [1]}, None) is None


def test_counted_read_requires_expect(tmp_path, capsys):
    write_inputs(tmp_path)
    code, out, err = run(["--from-csv", str(tmp_path), "--counted-read", "2027-01-12"], capsys)
    assert code == 2 and "mandatory" in err


def test_counted_read_validation_unlisted_and_future(tmp_path, capsys):
    write_inputs(tmp_path)
    exp = ["--expect", "sightings=0,signals=0,trades=2"]
    code, _, err = run(["--from-csv", str(tmp_path), "--counted-read", "2027-01-13", *exp], capsys)
    assert code == 2 and "not a pre-set" in err
    code, _, err = run(["--from-csv", str(tmp_path), "--counted-read", "2027-02-15", *exp], capsys, today=date(2027, 1, 20))
    assert code == 2 and "future" in err
    code, _, err = run(["--from-csv", str(tmp_path), "--counted-read", "nope", *exp], capsys)
    assert code == 2 and "Bad date" in err


def test_real_run_before_the_first_counted_read_is_refused_without_validate_only(tmp_path, capsys):
    write_inputs(tmp_path)
    calls = []
    code, out, err = run(["--from-csv", str(tmp_path)], capsys, today=date(2027, 1, 11), fetch=fake_fetch(calls))
    assert code == 2 and "only with --validate-only" in err and calls == [] and out == ""
    code, out, err = run(["--from-csv", str(tmp_path), "--since", "2026-09-01"], capsys, today=date(2026, 12, 22))
    assert code == 2 and "only with --validate-only" in err


def test_csv_out_inside_the_repo_is_refused(tmp_path, capsys):
    write_inputs(tmp_path)
    inside = _ROOT / "tests" / "exit_flicker_record.csv"   # never written: refused (a docs/ path here reads as a non-suite-input to the hook scan)
    code, out, err = run(["--from-csv", str(tmp_path), "--csv-out", str(inside)], capsys)
    assert code == 2 and "inside the repository" in err
    assert S.inside_repo(_ROOT / "scripts" / "x.csv") and not S.inside_repo(tmp_path / "x.csv")
    assert not S.DEFAULT_OUT_DIR.resolve().is_relative_to(_ROOT.resolve())


def test_script_drops_the_anthropic_key(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    write_inputs(tmp_path)
    run(["--from-csv", str(tmp_path), "--counted-read", "bad"], capsys)
    import os
    assert "ANTHROPIC_API_KEY" not in os.environ


# ── runs ─────────────────────────────────────────────────────────────────────

def test_validate_only_prints_header_coverage_and_v_and_no_b(tmp_path, capsys):
    write_inputs(tmp_path)
    calls = []
    code, out, err = run(["--from-csv", str(tmp_path), "--validate-only"], capsys, today=date(2026, 12, 22),
                         fetch=fake_fetch(calls))
    assert code == 0
    assert "Run kind: validate-only" in out and "foreign-suffix excluded 1" in out
    assert "REPLAY VALIDATION (V): NOT MET" in out and "UNMEASURED" in out
    assert out.strip().splitlines()[-1] == "VERDICT (validate-only, close-basis): REPLAY NOT VALIDATED (validate-only)"
    for banned in ("B TABLE", "EPISODES", "Q1", "Q2", "C1 floors", "dollar-weighted"):
        assert banned not in out
    symbols = {c[0] for c in calls}
    assert symbols == {"SPY", "AAA"}                                   # the foreign name is never fetched
    for _, start, end in calls:
        assert start < date(2026, 11, 20) and end == date(2026, 12, 23)  # history before the first day; to today + 1


def test_counted_run_prints_the_pre_registered_blocks_and_the_exact_verdict_line(tmp_path, capsys):
    write_inputs(tmp_path)
    out_csv = tmp_path / "rec" / "flicker.csv"
    code, out, err = run(["--from-csv", str(tmp_path), "--counted-read", "2027-01-12",
                          "--expect", "sightings=0,signals=0,trades=2", "--csv-out", str(out_csv)], capsys)
    assert code == 0
    for block in ("Run kind: counted read 2027-01-12", "REPLAY VALIDATION (V)", "EPISODES ", "Q1 RUN LENGTH",
                  "INTRADAY (descriptive", "B TABLE", "C1 floors", "Q2 THE OWNER'S SALES"):
        assert block in out
    assert "have no read of the action session yet; 0 episode start(s) skipped (S1 inside a post-sale freeze on a re-buy)" in out
    assert out.strip().splitlines()[-1] == "VERDICT (counted read 2027-01-12, close-basis): REPLAY NOT VALIDATED"
    rec = pd.read_csv(out_csv)
    assert rec["ticker"].tolist() == ["AAA"] and rec.loc[0, "s1"] == "2026-12-02"
    assert {"h10_status", "h10_b", "h10_b_close", "h20_t_star"} <= set(rec.columns)
    assert (tmp_path / "rec" / "flicker_prices.csv").is_file()


def test_since_and_ticker_runs_print_figures_with_no_verdict(tmp_path, capsys):
    write_inputs(tmp_path)
    code, out, _ = run(["--from-csv", str(tmp_path), "--since", "2026-09-01", "--csv-out", str(tmp_path / "o.csv")], capsys)
    assert code == 0 and out.strip().splitlines()[-1].endswith("no verdict (not the pre-registered population)")
    assert "criteria not judged: not the pre-registered population" in out
    code, out, _ = run(["--from-csv", str(tmp_path), "--ticker", "ZZZ", "--csv-out", str(tmp_path / "o2.csv")], capsys)
    assert "EPISODES 0" in out and out.strip().splitlines()[-1].endswith("no verdict (not the pre-registered population)")


def test_informational_run_is_never_a_counted_verdict(tmp_path, capsys):
    write_inputs(tmp_path)
    code, out, _ = run(["--from-csv", str(tmp_path), "--csv-out", str(tmp_path / "i.csv")], capsys)
    assert code == 0
    assert out.strip().splitlines()[-1] == "VERDICT (informational, close-basis): INFORMATIONAL — not counted"
    assert "Outcome if this were a counted read:" in out


def test_no_history_ticker_is_counted_and_reads_unread(tmp_path, capsys):
    write_inputs(tmp_path, trades=[[1, "AAA", "BUY", 10, 100.0, "2026-11-20 15:00:00+00", "stock"],
                                   [2, "ZZZ", "BUY", 5, 50.0, "2026-11-20 15:00:00+00", "stock"]])
    code, out, _ = run(["--from-csv", str(tmp_path), "--csv-out", str(tmp_path / "n.csv")], capsys)
    assert code == 0 and "no Yahoo history 1" in out


def test_exit_sightings_recorded_by_the_cron_validate_the_replay_end_to_end(tmp_path, capsys):
    # ten recorded EXIT ticker-sessions on AAA's crash sessions, the replay agrees on them
    exit_days = [d for d in _SS if date(2026, 12, 2) <= d <= date(2026, 12, 10)]
    rows = [[i, "t", str(d), "pre_open", str(d), "cron_premarket", "AAA", "true", "EXIT", "false",
             round(float(_CRASH[_SS.index(d)]), 2), "false", 30.0, "full"] for i, d in enumerate(exit_days)]
    assert len(rows) == 7                                            # below the 10-day floor: V stays NOT MET
    write_inputs(tmp_path, sightings=rows)
    code, out, _ = run(["--from-csv", str(tmp_path), "--validate-only"], capsys, today=date(2026, 12, 22))
    assert code == 0 and "recall 100.0% (7/7" in out and "REPLAY VALIDATION (V): NOT MET" in out
    assert "precision 100.0%" in out
    assert _END == date(2026, 12, 10)

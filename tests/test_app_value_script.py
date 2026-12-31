"""AppValueReadout: scripts/app_value_readout.py, the CSV-driven runner for the T1 / P readout.
Plumbing only: every plan value and pinned choice is in stock_analyzer/app_value_readout.py (tested in
test_app_value_readout.py). The CSVs are written into tmp_path, every price comes from an injected
`fetch` and "now" is injected, so no network, no DB and no clock."""
import importlib.util
import io
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import app_value_readout as m
from stock_analyzer.constants import NYSE_HOLIDAYS
from stock_analyzer.market_time import ET

pytestmark = pytest.mark.fast

_ROOT = Path(__file__).resolve().parent.parent
_SPEC = importlib.util.spec_from_file_location("app_value_readout_script",
                                               _ROOT / "scripts" / "app_value_readout.py")
S = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(S)

HOL = NYSE_HOLIDAYS
_SNAP_COLS = ["snapshot_date", "gross_book", "cash_balance", "net_equity", "leverage", "cash_as_of",
              "journal_max_trade_id", "book_positions", "original_gross_book", "repaired_at"]
_FLOW_COLS = ["id", "flow_date", "flow_type", "amount"]
_INC_COLS = ["id", "snaptrade_txn_id", "event_type", "raw_code", "ticker", "amount", "event_date"]
_TRADE_COLS = ["id", "ticker", "action", "shares", "price", "traded_at", "broker_txn_id",
               "fill_time_typed", "trigger_type", "notes"]
_SIG_COLS = ["ticker", "signal_type", "signal_date"]
_EVT_COLS = ["rec_type", "ticker", "fired_date"]


def D(s):
    return date.fromisoformat(s)


def now_et(day, hh=9, mm=0):
    return ET.localize(datetime(day.year, day.month, day.day, hh, mm))


def sessions(start, end):
    d, out = start, []
    while d <= end:
        if d.weekday() < 5 and d.isoformat() not in HOL:
            out.append(d)
        d += timedelta(days=1)
    return out


def snap_rows(cut, *, skip=()):
    """One post-close usable row per session from the base to `cut`, equity wobbling a little."""
    rows = []
    for i, d in enumerate(sessions(m.WINDOW_BASE, cut)):
        if d in skip:
            continue
        ne = 10000.0 * (1.0 + 0.002 * ((i * 7) % 5 - 2))
        rows.append({"snapshot_date": d.isoformat(), "gross_book": ne * 2, "cash_balance": -ne,
                     "net_equity": ne, "leverage": 2.0,
                     "cash_as_of": _utc_stamp(d),
                     "journal_max_trade_id": "", "book_positions": "", "original_gross_book": "",
                     "repaired_at": ""})
    return rows


def _utc_stamp(d, hh=17, mm=0):
    return (ET.localize(datetime(d.year, d.month, d.day, hh, mm)).astimezone(timezone.utc)
            .strftime("%Y-%m-%dT%H:%M:%S.000000Z"))


def interest_rows(cut, *, skip_months=()):
    """One margin-interest charge in every month that ends by `cut`."""
    out, n = [], 0
    d = D("2026-09-01")
    while True:
        month_end = (d.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        if month_end > cut:
            break
        if d.strftime("%Y-%m") not in skip_months:
            n += 1
            out.append({"id": str(n), "snaptrade_txn_id": f"t{n}", "event_type": "interest",
                        "raw_code": "MINT", "ticker": "", "amount": "-25.00",
                        "event_date": (month_end - timedelta(days=1)).isoformat()})
        d = month_end + timedelta(days=1)
    return out


def write_dir(tmp_path, *, snaps, flows=(), income=(), trades=(), signals=(), events=()):
    for name, cols, rows in (("account_snapshots.csv", _SNAP_COLS, snaps),
                             ("account_flows.csv", _FLOW_COLS, flows),
                             ("income_events.csv", _INC_COLS, income),
                             ("trades.csv", _TRADE_COLS, trades),
                             ("exit_signals.csv", _SIG_COLS, signals),
                             ("rec_events.csv", _EVT_COLS, events)):
        pd.DataFrame(list(rows), columns=cols).to_csv(tmp_path / name, index=False)
    return tmp_path


def expect_of(tmp_path):
    names = {"snapshots": "account_snapshots.csv", "flows": "account_flows.csv",
             "income": "income_events.csv", "trades": "trades.csv", "signals": "exit_signals.csv",
             "events": "rec_events.csv"}
    return ",".join(f"{k}={len(pd.read_csv(tmp_path / v, dtype=str, keep_default_na=False))}"
                    for k, v in names.items())


def make_fetch(price=None, *, missing=(), calls=None):
    """fetch(symbol, start, end): every session in [start, end) with Adj Close `price(symbol, day)`."""
    price = price or (lambda sym, d: 100.0)

    def fetch(symbol, start, end):
        if calls is not None:
            calls.append(symbol)
        days = [d for d in sessions(start, end - timedelta(days=1)) if (symbol, d) not in set(missing)]
        if not days:
            return None
        adj = [price(symbol, d) for d in days]
        return pd.DataFrame({"Close": adj, "Adj Close": adj},
                            index=pd.DatetimeIndex([pd.Timestamp(d) for d in days]))
    return fetch


def full_dir(tmp_path, cut, **kw):
    kw.setdefault("snaps", snap_rows(cut))
    kw.setdefault("income", interest_rows(cut))
    return write_dir(tmp_path, **kw)


def run(tmp_path, now, *, extra=("--margin-call", "no"), fetch=None, holidays=None, capsys=None):
    rc = S.main(["--from-csv", str(tmp_path), "--expect", expect_of(tmp_path), *extra],
                fetch=fetch or make_fetch(), now=now, holidays=holidays or HOL)
    out = capsys.readouterr() if capsys is not None else None
    return rc, out


# -- inputs ---------------------------------------------------------------------

def test_parse_expect_needs_all_six_keys_and_nothing_else():
    assert S.parse_expect("snapshots=1,flows=2,income=3,trades=4,signals=5,events=6") == {
        "snapshots": 1, "flows": 2, "income": 3, "trades": 4, "signals": 5, "events": 6}
    for bad in ("snapshots=1", "snapshots=1,flows=2,income=3,trades=4,signals=5,events=6,x=1",
                "snapshots=1,snapshots=2,income=3,trades=4,signals=5,events=6", "garbage"):
        with pytest.raises(ValueError):
            S.parse_expect(bad)


def test_a_missing_file_aborts_naming_it(tmp_path):
    write_dir(tmp_path, snaps=[])
    (tmp_path / "trades.csv").unlink()
    with pytest.raises(SystemExit) as e:
        S.load_csvs(tmp_path)
    assert "trades.csv" in str(e.value) and "Nothing was computed" in str(e.value)


def test_expect_mismatch_exits_2_with_both_numbers(tmp_path, capsys):
    full_dir(tmp_path, D("2026-09-16"))
    rc = S.main(["--from-csv", str(tmp_path), "--expect",
                 "snapshots=999,flows=0,income=0,trades=0,signals=0,events=0"],
                fetch=make_fetch(), now=now_et(D("2027-02-16")), holidays=HOL)
    err = capsys.readouterr().err
    assert rc == 2 and "Nothing was computed" in err and "999 expected" in err


def test_expect_is_required_and_a_bad_expect_exits_2(tmp_path, capsys):
    full_dir(tmp_path, D("2026-09-16"))
    with pytest.raises(SystemExit):
        S.main(["--from-csv", str(tmp_path)])
    capsys.readouterr()
    assert S.main(["--from-csv", str(tmp_path), "--expect", "snapshots=1"]) == 2


def _drop_column(tmp_path, fname, col):
    p = tmp_path / fname
    df = pd.read_csv(p, dtype=str, keep_default_na=False)
    df.drop(columns=[col]).to_csv(p, index=False)


@pytest.mark.parametrize("fname,col", [
    ("account_snapshots.csv", "journal_max_trade_id"), ("account_snapshots.csv", "book_positions"),
    ("account_snapshots.csv", "repaired_at"), ("income_events.csv", "raw_code"),
    ("income_events.csv", "snaptrade_txn_id"), ("account_flows.csv", "amount"),
    ("trades.csv", "notes"), ("trades.csv", "broker_txn_id"), ("exit_signals.csv", "signal_date"),
    ("rec_events.csv", "fired_date"), ("account_snapshots.csv", "leverage"),
    ("account_snapshots.csv", "gross_book"), ("account_snapshots.csv", "cash_balance"),
    ("trades.csv", "shares"), ("trades.csv", "price")])
def test_a_missing_required_column_aborts_with_no_output(tmp_path, capsys, fname, col):
    full_dir(tmp_path, D("2027-02-12"))
    _drop_column(tmp_path, fname, col)
    for now in (now_et(D("2027-02-16")), now_et(D("2027-02-10"))):          # at a read and before it
        rc, out = run(tmp_path, now, capsys=capsys)
        assert rc == 2 and out.out == ""
        assert fname in out.err and col in out.err and "Nothing was computed" in out.err


def test_fill_time_typed_stays_optional(tmp_path, capsys):
    full_dir(tmp_path, D("2027-02-12"))
    _drop_column(tmp_path, "trades.csv", "fill_time_typed")
    rc, out = run(tmp_path, now_et(D("2027-02-16")), capsys=capsys)
    assert rc == 0 and "DECISION" in out.out


def test_margin_call_maybe_is_rejected_by_argparse(tmp_path):
    full_dir(tmp_path, D("2026-09-16"))
    with pytest.raises(SystemExit) as e:
        S.main(["--from-csv", str(tmp_path), "--expect", expect_of(tmp_path), "--margin-call", "maybe"])
    assert e.value.code == 2


def test_csv_coercion_of_snapshots_empty_numerics_and_text():
    df = pd.DataFrame([{"snapshot_date": "2026-09-10", "gross_book": "", "cash_balance": " ",
                        "net_equity": "10000.5", "leverage": "NaN", "cash_as_of": "2026-09-10T21:00:00.000000Z",
                        "journal_max_trade_id": "", "book_positions": "", "original_gross_book": "",
                        "repaired_at": ""}])
    out = S.snapshots_frame(df).to_dict("records")[0]
    assert out["net_equity"] == 10000.5
    assert pd.isna(out["gross_book"]) and pd.isna(out["cash_balance"]) and pd.isna(out["leverage"])
    assert out["cash_as_of"] == "2026-09-10T21:00:00.000000Z" and out["repaired_at"] is None
    assert out["book_positions"] is None


def trades_csv(rows):
    return pd.DataFrame(rows, columns=_TRADE_COLS).astype(str)


def test_csv_coercion_of_trades_fill_time_typed_and_z_timestamps():
    base = {"ticker": "AAA", "action": "BUY", "shares": "1", "price": "10", "broker_txn_id": "",
            "trigger_type": "", "notes": ""}
    df = trades_csv([dict(base, id="1", traded_at="2026-10-05T19:30:00.123456Z", fill_time_typed="t"),
                     dict(base, id="2", traded_at="2026-10-06T19:30:00.000000Z", fill_time_typed="false"),
                     dict(base, id="3", traded_at="2026-10-07T19:30:00.000000Z", fill_time_typed="")])
    out = S.trades_frame(df)
    assert list(out["fill_time_typed"]) == [True, False, None]
    assert list(out["id"]) == [1, 2, 3] and out["shares"].tolist() == [1.0, 1.0, 1.0]
    assert pd.to_datetime(out["traded_at"], utc=True, format="ISO8601").notna().all()


def test_an_imported_midnight_utc_trade_is_reanchored_before_masking():
    row = {"id": "1", "ticker": "AAA", "action": "BUY", "shares": "1", "price": "10",
           "traded_at": "2026-10-05T00:00:00.000000Z", "broker_txn_id": "RH-1", "fill_time_typed": "false",
           "trigger_type": "", "notes": ""}
    out = S.trades_frame(trades_csv([row]))
    assert out["traded_at"].iloc[0] != "2026-10-05T00:00:00.000000Z"
    assert bool(out["traded_at_time_known"].iloc[0]) is False
    typed = S.trades_frame(trades_csv([dict(row, fill_time_typed="true")]))
    assert typed["traded_at"].iloc[0] == "2026-10-05T00:00:00.000000Z"      # a typed fill is never moved


def test_a_header_only_trades_file_is_read_and_empty_not_unreadable():
    out = S.trades_frame(pd.DataFrame(columns=_TRADE_COLS))
    assert len(out) == 0 and {"id", "traded_at"} <= set(out.columns)


# -- read dates ----------------------------------------------------------------------

def test_before_the_first_read_it_is_a_pre_read_check_with_coverage_only(tmp_path, capsys):
    cut = D("2027-02-12")
    full_dir(tmp_path, cut)
    calls = []
    rc, out = run(tmp_path, now_et(D("2027-02-14")), capsys=capsys, fetch=make_fetch(calls=calls),
                  extra=())
    text = out.out
    assert rc == 0 and text.startswith("APP-VALUE PRE-READ CHECK")
    assert "cumulative" not in text and "DECISION" not in text and not re.search(r"\bSE\b", text)
    assert "PASS at" not in text and "§2" not in text and "Mirror" not in text
    assert "coverage:" in text and "data through Fri 2027-02-12" in text
    assert "QQQ" not in calls                                    # only the SPY bar that dates the cut


def test_a_pre_read_check_does_not_need_the_margin_call_answer(tmp_path, capsys):
    full_dir(tmp_path, D("2026-12-31"))
    rc, out = run(tmp_path, now_et(D("2027-01-05")), extra=(), capsys=capsys)
    assert rc == 0 and "PRE-READ CHECK" in out.out


def test_the_0215_read_is_a_holiday_run_that_reads_data_through_friday(tmp_path, capsys):
    full_dir(tmp_path, D("2027-02-12"))
    rc, out = run(tmp_path, now_et(D("2027-02-15"), 9, 0), capsys=capsys)
    lines = out.out.splitlines()
    assert rc == 0 and "read 2027-02-15 · data through Fri 2027-02-12" in lines[1]
    assert "2027-02-12" in out.out


def test_a_later_run_reads_the_same_cut_and_the_same_result(tmp_path, capsys):
    full_dir(tmp_path, D("2027-02-12"))
    rc1, a = run(tmp_path, now_et(D("2027-02-16"), 9, 12), capsys=capsys)
    rc2, b = run(tmp_path, now_et(D("2027-03-01"), 17, 30), capsys=capsys)
    body = lambda t: [ln for ln in t.splitlines() if not ln.startswith("read ")]    # noqa: E731
    assert rc1 == rc2 == 0 and "data through Fri 2027-02-12" in b.out.splitlines()[1]
    assert body(a.out) == body(b.out)


def test_the_0630_read_cuts_at_the_0629_session(tmp_path, capsys):
    full_dir(tmp_path, D("2027-06-29"))
    rc, out = run(tmp_path, now_et(D("2027-06-30"), 9, 0), capsys=capsys)
    assert rc == 0 and "read 2027-06-30 · data through Tue 2027-06-29" in out.out.splitlines()[1]


def test_a_holiday_list_that_ends_before_the_cut_aborts(tmp_path, capsys):
    full_dir(tmp_path, D("2027-02-12"))
    short = tuple(h for h in HOL if str(h).startswith("2026"))
    rc, out = run(tmp_path, now_et(D("2027-02-16")), holidays=short, capsys=capsys)
    assert rc == 2 and "holiday list ends 2026" in out.err and "Nothing was computed" in out.err


# -- the report -----------------------------------------------------------------------

def test_the_first_line_after_the_header_is_the_decision_row(tmp_path, capsys):
    full_dir(tmp_path, D("2027-02-12"))
    rc, out = run(tmp_path, now_et(D("2027-02-16")), capsys=capsys)
    lines = out.out.splitlines()
    assert lines[0].startswith("APP-VALUE READ") and lines[2] == ""
    assert lines[3].startswith("DECISION (§4 row ")
    assert lines[4].startswith("  because: P PASS (owner: no margin call or forced liquidation "
                               "2026-09-10 to 2027-02-12)")
    row = int(re.match(r"DECISION \(§4 row (\d)\)", lines[3]).group(1))
    assert lines[3].endswith(m.DECISION_ROWS[row])


def test_a_computable_read_prints_the_figures_for_both_benchmarks_and_the_vote(tmp_path, capsys):
    full_dir(tmp_path, D("2027-02-12"))
    rc, out = run(tmp_path, now_et(D("2027-02-16")), capsys=capsys)
    t = out.out
    assert rc == 0
    for x in ("SPY", "QQQ"):
        assert re.search(rf"vs {x}: cumulative active [+-]\d+\.\d\d% · SE \d+\.\d\d% · PASS at ", t)
    assert "vote (the lower of the two): " in t and "benchmark closes used (Adj Close): SPY 2026-09-10" in t
    assert "possible double-counted income postings (CSV vs live sync, interest or fee, not recognised as one): 0" in t
    assert "margin interest added back: $" in t and "deposits / withdrawals used: none in the window" in t
    assert "P: PASS (owner answer --margin-call no)" in t
    assert "pinned choices in force: P1-P16" in t


def test_not_computable_prints_the_reasons_and_no_t1_figure(tmp_path, capsys):
    cut = D("2027-02-12")
    full_dir(tmp_path, cut, income=interest_rows(cut, skip_months=("2026-12",)))
    rc, out = run(tmp_path, now_et(D("2027-02-16")), capsys=capsys)
    t = out.out
    assert rc == 0 and t.splitlines()[3].startswith("DECISION (§4 row 4)")
    assert "T1 NOT COMPUTABLE: margin interest not recorded for 2026-12" in t
    assert "cumulative active" not in t and not re.search(r"\bSE\b", t) and "PASS at" not in t
    assert "benchmark closes used" not in t and "Mirror" not in t and "graded" not in t
    assert "P: PASS (owner answer --margin-call no)" in t


def test_p_fail_prints_row_1_and_still_labels_t1(tmp_path, capsys):
    full_dir(tmp_path, D("2027-02-12"))
    rc, out = run(tmp_path, now_et(D("2027-02-16")), extra=("--margin-call", "yes"), capsys=capsys)
    t = out.out
    assert rc == 0 and t.splitlines()[3] == f"DECISION (§4 row 1): {m.DECISION_ROWS[1]}"
    assert "because: P FAIL (owner: a margin call or forced liquidation happened in the window)" in t
    assert "(no effect on the decision: row 1 matched first)" in t


def test_p_fail_beats_a_not_computable_t1(tmp_path, capsys):
    cut = D("2027-02-12")
    full_dir(tmp_path, cut, income=interest_rows(cut, skip_months=("2026-12",)))
    rc, out = run(tmp_path, now_et(D("2027-02-16")), extra=("--margin-call", "yes"), capsys=capsys)
    assert rc == 0 and out.out.splitlines()[3].startswith("DECISION (§4 row 1)")
    assert "T1: NOT COMPUTABLE (no effect on the decision: row 1 matched first)" in out.out


def test_a_missing_margin_call_answer_at_a_read_exits_2_with_the_window(tmp_path, capsys):
    full_dir(tmp_path, D("2027-02-12"))
    rc, out = run(tmp_path, now_et(D("2027-02-16")), extra=(), capsys=capsys)
    assert rc == 2
    assert ("P needs the owner's answer: --margin-call yes|no for the window "
            "2026-09-10 to 2027-02-12") in out.err and "Nothing was computed" in out.err


def test_the_last_read_adds_the_nothing_pre_registered_line_on_row_4(tmp_path, capsys):
    cut = D("2027-06-29")
    full_dir(tmp_path, cut, income=interest_rows(cut, skip_months=("2026-12",)))
    rc, out = run(tmp_path, now_et(D("2027-06-30")), capsys=capsys)
    lines = out.out.splitlines()
    assert lines[3].startswith("DECISION (§4 row 4)")
    assert lines[4] == "  This read applies only if the 2027-02-15 read selected row 4."
    assert lines[5] == "  no read after 2027-06-30 is pre-registered"


def test_every_0630_output_says_it_applies_only_after_a_row_4_first_read(tmp_path, capsys):
    cut = D("2027-06-29")
    full_dir(tmp_path, cut)
    for extra in (("--margin-call", "yes"), ("--margin-call", "no")):
        rc, out = run(tmp_path, now_et(D("2027-06-30")), extra=extra, capsys=capsys)
        assert rc == 0 and "  This read applies only if the 2027-02-15 read selected row 4." in out.out
    rc, out = run(tmp_path, now_et(D("2027-02-16")), extra=("--margin-call", "no"), capsys=capsys)
    assert "This read applies only" not in out.out


def test_a_benchmark_bar_missing_at_an_interval_endpoint_aborts(tmp_path, capsys):
    full_dir(tmp_path, D("2027-02-12"))
    rc, out = run(tmp_path, now_et(D("2027-02-16")), fetch=make_fetch(missing=[("QQQ", D("2026-10-14"))]),
                  capsys=capsys)
    assert rc == 2 and "no QQQ close for 2026-10-14" in out.err and "Nothing was computed" in out.err
    assert out.out == ""


def test_a_failed_benchmark_download_aborts(tmp_path, capsys):
    full_dir(tmp_path, D("2027-02-12"))
    rc, out = run(tmp_path, now_et(D("2027-02-16")), fetch=lambda s, a, b: None, capsys=capsys)
    assert rc == 2 and "No SPY history downloaded" in out.err


def test_an_unreadable_flow_row_aborts_the_run(tmp_path, capsys):
    cut = D("2027-02-12")
    flows = [{"id": "4", "flow_date": "2026-11-02", "flow_type": "deposit", "amount": "NaN"}]
    full_dir(tmp_path, cut, flows=flows)
    rc, out = run(tmp_path, now_et(D("2027-02-16")), capsys=capsys)
    assert rc == 2 and "flow row id 4" in out.err and "Nothing was computed" in out.err


def test_a_deposit_in_the_window_contradicts_the_owner_and_stops_the_run(tmp_path, capsys):
    cut = D("2027-02-12")
    flows = [{"id": "1", "flow_date": "2026-09-10", "flow_type": "baseline", "amount": "10000"},
             {"id": "2", "flow_date": "2026-11-02", "flow_type": "deposit", "amount": "500"}]
    full_dir(tmp_path, cut, flows=flows)
    for now in (now_et(D("2027-02-16")), now_et(D("2027-02-10"))):             # at a read and before it
        rc, out = run(tmp_path, now, capsys=capsys)
        assert rc == 2 and out.out == ""
        assert "contradicts the owner's statement of no deposits or withdrawals" in out.err
        assert "2026-11-02 +500.00" in out.err and "Nothing was computed" in out.err


def test_a_baseline_row_alone_does_not_contradict_the_owner(tmp_path, capsys):
    cut = D("2027-02-12")
    flows = [{"id": "1", "flow_date": "2026-09-10", "flow_type": "baseline", "amount": "10000"}]
    full_dir(tmp_path, cut, flows=flows)
    rc, out = run(tmp_path, now_et(D("2027-02-16")), capsys=capsys)
    assert rc == 0 and "DECISION" in out.out


def test_the_output_survives_a_cp1252_console(tmp_path, monkeypatch):
    full_dir(tmp_path, D("2027-02-12"))
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252", errors="strict"))
    rc = S.main(["--from-csv", str(tmp_path), "--expect", expect_of(tmp_path), "--margin-call", "no"],
                fetch=make_fetch(), now=now_et(D("2027-02-16")), holidays=HOL)
    sys.stdout.flush()
    assert rc == 0 and "DECISION (§4 row" in raw.getvalue().decode("utf-8")


# -- section 2 ---------------------------------------------------------------------------

def test_a_matured_engine_aligned_sale_is_graded_and_nine_or_fewer_is_no_read(tmp_path, capsys):
    cut = D("2027-02-12")
    trades = [
        {"id": "1", "ticker": "AAA", "action": "BUY", "shares": "10", "price": "50", "traded_at":
         "2026-09-20T15:00:00.000000Z", "broker_txn_id": "", "fill_time_typed": "true",
         "trigger_type": "", "notes": ""},
        {"id": "2", "ticker": "AAA", "action": "SELL", "shares": "10", "price": "52", "traded_at":
         "2026-10-15T19:30:00.000000Z", "broker_txn_id": "", "fill_time_typed": "true",
         "trigger_type": "", "notes": ""}]
    signals = [{"ticker": "AAA", "signal_type": "EXIT", "signal_date": "2026-10-14"}]

    def price(sym, d):
        k = (d - D("2026-01-01")).days
        wobble = (k * 7) % 5
        return 100.0 + wobble if sym in ("SPY", "QQQ") else 50.0 + 2.0 * wobble + (k % 3) * 0.1

    full_dir(tmp_path, cut, trades=trades, signals=signals)
    rc, out = run(tmp_path, now_et(D("2027-02-16")), fetch=make_fetch(price), capsys=capsys)
    t = out.out
    assert rc == 0
    assert "§2 context, no vote: Act Today sales (F-256 engine_aligned), 30 sessions after the sale" in t
    assert "1 sales in the window; 1 matured; 1 graded, 0 unpriced or no beta" in t
    assert "fewer than 10 graded sales: no read" in t
    assert "limit: the benchmark leg carries the account's leverage (about 2.0x)" in t
    assert "§3 context, no vote (record beside this verdict):" in t and "Benchmark Mirror" in t


def test_a_sale_with_no_engine_call_is_not_in_section_2(tmp_path, capsys):
    cut = D("2027-02-12")
    trades = [{"id": "2", "ticker": "AAA", "action": "SELL", "shares": "10", "price": "52",
               "traded_at": "2026-10-15T19:30:00.000000Z", "broker_txn_id": "", "fill_time_typed": "true",
               "trigger_type": "", "notes": ""}]
    full_dir(tmp_path, cut, trades=trades)
    rc, out = run(tmp_path, now_et(D("2027-02-16")), capsys=capsys)
    assert rc == 0 and "0 sales in the window; 0 matured; 0 graded" in out.out


# -- the export -------------------------------------------------------------------------------

_SQL = _ROOT / "docs" / "sql" / "readonly-app-value-export.sql"


def _queries():
    text = "\n".join(ln for ln in _SQL.read_text(encoding="utf-8").splitlines()
                     if not ln.strip().startswith("--"))
    return [q.strip() for q in text.split(";") if q.strip()]


def test_export_sql_has_the_six_queries_and_their_counts():
    qs = _queries()
    assert len(qs) == 12
    joined = "\n".join(qs)
    for table, key in (("account_daily_snapshots", "snapshots"), ("account_flows", "flows"),
                       ("snaptrade_income_events", "income"), ("trades", "trades"),
                       ("exit_signals", "signals"), ("rec_events", "events")):
        assert f"FROM {table}" in joined and f"count(*) AS {key}" in joined
    header = _SQL.read_text(encoding="utf-8")
    for name in S.CSV_FILES.values():
        assert name in header
    assert "snapshots=N,flows=N,income=N,trades=N,signals=N,events=N" in header


def test_export_sql_is_read_only_and_names_tables_that_exist():
    assert not re.search(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE)\b", "\n".join(_queries()), re.I)
    db = (_ROOT / "stock_analyzer" / "db.py").read_text(encoding="utf-8")
    for table in ("account_daily_snapshots", "account_flows", "snaptrade_income_events", "exit_signals",
                  "rec_events"):
        assert table in db
    assert "notes" in "\n".join(_queries()) and "deliberate exception" in _SQL.read_text(encoding="utf-8")

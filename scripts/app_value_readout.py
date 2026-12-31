#!/usr/bin/env python3
"""Read-only: the app-value test readout, T1 / P (docs/plans/app-value-test.md, frozen 2026-12-31).

Plumbing only. Every plan value, every pinned choice (P1 to P16) and all the pure logic live in
stock_analyzer/app_value_readout.py (pinned 2026-12-31, before any data was seen; never edited after).
This script loads the owner's CSV exports, fetches SPY / QQQ Adj Close from Yahoo Finance and prints.
Nothing is wired, nothing changes a decision the app makes, nothing is written to the database or to
disk. The six inputs are CSVs the OWNER exports from the Supabase SQL editor
(docs/sql/readonly-app-value-export.sql); no credentials are needed and none are read. Makes no LLM
calls (ANTHROPIC_API_KEY is dropped before anything runs). Needs network for Yahoo Finance only: run it
from a normal shell, never the app.

The output selects one of four BUILDING decisions in plan section 4 (it never changes what the app
recommends). The decision row is printed first, verbatim.

Usage:
    python scripts/app_value_readout.py --from-csv DIR \\
        --expect snapshots=N,flows=N,income=N,trades=N,signals=N,events=N [--margin-call yes|no]

DIR holds account_snapshots.csv, account_flows.csv, income_events.csv, trades.csv, exit_signals.csv and
rec_events.csv; a missing file aborts. `--expect` takes the six counts from the export's count queries
and is MANDATORY: a capped or partial download aborts the run instead of reading as fewer rows.
`--margin-call yes|no` is the owner's answer to "did a margin call or forced liquidation happen in the
window" (nothing in the database records one); it is required at a read and optional before it.

Reads: on or after 2027-02-15 and, if that is CAN'T TELL, on or after 2027-06-30. Before 2027-02-15 a
run is a PRE-READ CHECK: coverage only, no figure and no decision. A run on or after a read date reads
THAT read's data (cut at the latest NYSE session strictly before the read date), so every run until the
next read date gives the same result.

Every input problem aborts with "Nothing was computed." (exit 2); an input problem is never a verdict.
Owner fact (2026-12-31): no deposits or withdrawals since 2026-09-10. An export that holds one dated in
the window contradicts it and aborts.
"""
from __future__ import annotations

import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

if __name__ == "__main__":
    os.environ.pop("ANTHROPIC_API_KEY", None)   # no LLM spend, before any app import

import argparse  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from scripts import etf_up_day_readout as _etf  # noqa: E402  (fetch / calendar plumbing, reused)
from stock_analyzer import app_value_readout as m  # noqa: E402
from stock_analyzer import benchmark_mirror as _mirror  # noqa: E402
from stock_analyzer import exit_flicker_readout as _flicker  # noqa: E402
from stock_analyzer import self_track_record as _str  # noqa: E402
from stock_analyzer.constants import (  # noqa: E402
    SELF_TRACK_SELL_RELIABLE_LOG_START, SELF_TRACK_SELL_SIGNAL_WINDOW_DAYS)
from stock_analyzer.market_time import ET  # noqa: E402
from stock_analyzer.trade_time import normalize_traded_at  # noqa: E402

CSV_FILES = {"snapshots": "account_snapshots.csv", "flows": "account_flows.csv",
             "income": "income_events.csv", "trades": "trades.csv",
             "signals": "exit_signals.csv", "events": "rec_events.csv"}
EXPECT_KEYS = tuple(CSV_FILES)
# Data-fetch plumbing, not a decision value: the beta needs 121 sessions of history before a sale
# (exit_flicker_readout.BETA_WINDOW_RETURNS), about 175 calendar days; this is the fetch margin.
FETCH_LOOKBACK_DAYS = 260

_SNAP_NUMERIC = ("gross_book", "cash_balance", "net_equity", "leverage", "original_gross_book",
                 "journal_max_trade_id")
_SNAP_TEXT = ("cash_as_of", "book_positions", "repaired_at")
# Required columns per export (the SQL file's names). A missing one aborts: a defaulted column would
# silently switch off a check (the journal mask, the import re-anchor, the interest rule). Only
# `fill_time_typed` is optional (db.py backfills it).
_SNAP_REQUIRED = ("snapshot_date", "gross_book", "cash_balance", "net_equity", "leverage", "cash_as_of",
                  "journal_max_trade_id", "book_positions", "repaired_at")
_TRADES_REQUIRED = ("id", "ticker", "action", "shares", "price", "traded_at", "broker_txn_id", "notes")
_FLOWS_REQUIRED = ("id", "flow_date", "flow_type", "amount")
_INCOME_REQUIRED = ("snaptrade_txn_id", "event_type", "raw_code", "ticker", "amount", "event_date")
_SIGNALS_REQUIRED = ("ticker", "signal_type", "signal_date")
_EVENTS_REQUIRED = ("rec_type", "ticker", "fired_date")
_REQUIRED = {"snapshots": _SNAP_REQUIRED, "flows": _FLOWS_REQUIRED, "income": _INCOME_REQUIRED,
             "trades": _TRADES_REQUIRED, "signals": _SIGNALS_REQUIRED, "events": _EVENTS_REQUIRED}


# -- inputs -------------------------------------------------------------------

def parse_expect(text: str) -> dict:
    """`snapshots=N,flows=N,income=N,trades=N,signals=N,events=N` -> {name: int}. Raises ValueError
    on anything else (all six keys are mandatory)."""
    out: dict = {}
    for part in str(text).split(","):
        k, sep, v = part.partition("=")
        k = k.strip()
        if not sep or k not in EXPECT_KEYS or k in out:
            raise ValueError(f"--expect must be {','.join(k + '=N' for k in EXPECT_KEYS)} (got {text!r})")
        out[k] = int(v)
    if set(out) != set(EXPECT_KEYS):
        raise ValueError(f"--expect must name all of {', '.join(EXPECT_KEYS)} (got {text!r})")
    return out


def load_csvs(directory: Path) -> dict:
    """The six owner exports as DataFrames, every column read as text (empty string = missing). A
    missing or unreadable file raises SystemExit naming it."""
    out = {}
    for name, fname in CSV_FILES.items():
        path = Path(directory) / fname
        if not path.is_file():
            raise SystemExit(f"Missing input file: {path}. Nothing was computed.")
        try:
            out[name] = pd.read_csv(path, dtype=str, keep_default_na=False)
        except (OSError, ValueError, pd.errors.ParserError) as e:
            raise SystemExit(f"Could not read {path}: {e}. Nothing was computed.")
    return out


def check_expect(data: dict, expect: dict) -> "str | None":
    """An error message when a CSV's row count differs from its `--expect` count, else None."""
    bad = [f"{k}: {len(data[k])} rows read, {n} expected" for k, n in expect.items()
           if len(data[k]) != n]
    if bad:
        return ("--expect mismatch (" + "; ".join(bad) + "): the download is partial, capped or "
                "the wrong file. Nothing was computed.")
    return None


def _require(df: pd.DataFrame, cols, name: str) -> None:
    missing = [c for c in cols if c not in df.columns]
    if missing:
        raise SystemExit(f"{CSV_FILES[name]} lacks the column(s) {', '.join(missing)}. "
                         "Nothing was computed.")


def check_columns(data: dict) -> None:
    """Every export carries its required columns, before anything is read or fetched."""
    for name, cols in _REQUIRED.items():
        _require(data[name], cols, name)


def _opt_float(v) -> "float | None":
    s = str(v).strip()
    if not s:
        return None
    try:
        x = float(s)
    except ValueError:
        return None
    return x if x == x and abs(x) != float("inf") else None


def _opt_text(v) -> "str | None":
    s = str(v).strip()
    return s or None


def _tri(v) -> "bool | None":
    """`fill_time_typed` text -> True / False / None (trade_time._tri_state accepts only real booleans)."""
    s = str(v).strip().lower()
    if s in ("true", "t"):
        return True
    if s in ("false", "f"):
        return False
    return None


def snapshots_frame(df: pd.DataFrame) -> pd.DataFrame:
    """account_snapshots.csv text -> the frame `exclude_stale_rows` reads: numeric columns as float
    (empty -> None), timestamps and `book_positions` as text (empty -> None)."""
    _require(df, _SNAP_REQUIRED, "snapshots")
    recs = []
    for r in df.to_dict("records"):
        rec = dict(r)
        for c in _SNAP_NUMERIC:
            if c in rec:
                rec[c] = _opt_float(rec[c])
        for c in _SNAP_TEXT:
            if c in rec:
                rec[c] = _opt_text(rec[c])
        recs.append(rec)
    return pd.DataFrame(recs, columns=list(df.columns))


def trades_frame(df: pd.DataFrame) -> pd.DataFrame:
    """trades.csv text -> the frame `db.load_trades_or_none` would hand the app: typed columns, then
    `trade_time.normalize_traded_at` (so an imported midnight-UTC trade is re-anchored BEFORE the
    journal mask replays it). A header-only file is "read and empty", not unreadable."""
    _require(df, _TRADES_REQUIRED, "trades")
    cols = list(df.columns)
    if "fill_time_typed" not in cols:
        cols.append("fill_time_typed")          # db.py backfills None for a column the DB lacks
    recs = []
    for r in df.to_dict("records"):
        rec = dict(r)
        f = _opt_float(rec.get("id"))
        rec["id"] = None if f is None else int(f)
        rec["shares"] = _opt_float(rec.get("shares"))
        rec["price"] = _opt_float(rec.get("price"))
        rec["fill_time_typed"] = _tri(rec.get("fill_time_typed", ""))
        for c in ("notes", "broker_txn_id", "trigger_type"):
            if c in rec:
                rec[c] = _opt_text(rec[c])
        recs.append(rec)
    out = pd.DataFrame(recs, columns=cols)
    return normalize_traded_at(out)


# -- prices -------------------------------------------------------------------

def price_book(frame) -> dict:
    """{date: {"close": Adj Close}} from a fetched frame, in the shape exit_flicker_readout.beta reads."""
    out: dict = {}
    if frame is None or "Adj Close" not in frame.columns:
        return out
    for ts in frame.index:
        v = _etf.adj_close_on(frame, ts.date())
        if v is not None:
            out[ts.date()] = {"close": v}
    return out


def bench_closes(frame, days) -> dict:
    """{date: Adj Close} for the dates in `days` the frame has a bar for (a missing bar is left out,
    so the pure module's P6 gap check sees it)."""
    out = {}
    for d in days:
        v = _etf.adj_close_on(frame, d)
        if v is not None:
            out[d] = v
    return out


# -- the readout --------------------------------------------------------------

def analyze(data: dict, *, fetch, now: datetime, holidays, margin_call: "str | None") -> dict:
    """Everything the report prints. Raises SystemExit / InputError on an input problem (nothing is
    then computed): a holiday list that does not reach the read, a failed SPY / QQQ download, a missing
    benchmark bar at an interval endpoint, an unreadable flow row, an export that contradicts the
    owner's no-flows statement, or a missing `--margin-call` at a read."""
    today = now.date()
    check_columns(data)
    _etf.check_holiday_cover(_etf.prior_session(today, holidays), holidays)
    read = m.current_read(today)
    cut: date
    if read is not None:
        cut = _etf.data_cut(now, holidays, False, read)    # a read's cut never depends on a bar
        _etf.check_holiday_cover(cut, holidays)
        if margin_call is None:
            raise SystemExit(f"P needs the owner's answer: --margin-call yes|no for the window "
                             f"{m.WINDOW_BASE.isoformat()} to {cut.isoformat()}. Nothing was computed.")

    spy_start = m.WINDOW_BASE - timedelta(days=FETCH_LOOKBACK_DAYS)
    end = today + timedelta(days=1)
    spy = _etf._clean(fetch("SPY", spy_start, end))
    if spy is None:
        raise SystemExit("No SPY history downloaded. Nothing was computed.")
    if read is None:
        cut = _etf.data_cut(now, holidays, _etf.adj_close_on(spy, today) is not None, None)
        _etf.check_holiday_cover(cut, holidays)

    acct = snapshots_frame(data["snapshots"])
    trades = trades_frame(data["trades"])
    flows = data["flows"].to_dict("records")
    income = data["income"].to_dict("records")

    bad = m.flows_contradicting_owner(m.validate_flows(flows), cut)
    if bad:
        listed = ", ".join(f"{d.isoformat()} {a:+.2f}" for d, a in bad)
        raise SystemExit(f"The export contradicts the owner's statement of no deposits or "
                         f"withdrawals since {m.WINDOW_BASE.isoformat()} (found: {listed}). "
                         "Nothing was computed.")

    rep: dict = {"now": now, "today": today, "read": read, "cut": cut, "margin_call": margin_call}
    if read is None:
        rep["coverage"] = m.coverage(acct, trades, flows, income, cut)
        return rep

    qqq = _etf._clean(fetch("QQQ", m.WINDOW_BASE, end))
    if qqq is None:
        raise SystemExit("No QQQ history downloaded. Nothing was computed.")
    frames = {"SPY": spy, "QQQ": qqq}
    days = [m.WINDOW_BASE] + m.window_sessions(cut)
    bench = {x: bench_closes(frames[x], days) for x in m.BENCHMARKS}
    t1 = m.compute_t1(acct, trades, flows, income, bench, cut, read=read)
    rep["t1"] = t1
    rep["p_fail"] = margin_call == "yes"
    if t1["computable"]:
        rep["context2"] = _section2(trades, data, t1, spy, fetch, cut)
        rep["mirror"] = _mirror_line(t1, flows, frames, cut)
    return rep


def _section2(trades, data: dict, t1: dict, spy, fetch, cut: date) -> dict:
    """Plan section 2 context, no vote: F-256 engine_aligned sales graded 30 sessions after the sale."""
    classified = _str.classify_sells(trades, data["signals"], SELF_TRACK_SELL_RELIABLE_LOG_START,
                                     SELF_TRACK_SELL_SIGNAL_WINDOW_DAYS, data["events"])
    if classified is None:
        return {"offline": True}
    sales = m.context_sales(classified, t1["usable"], cut)
    mature = [s for s in sales if s["mature"]]
    spy_px = price_book(spy)
    frames = {}
    for tk in sorted({s["ticker"] for s in mature}):
        start = min(s["sell_date"] for s in mature if s["ticker"] == tk) - timedelta(days=FETCH_LOOKBACK_DAYS)
        frames[tk] = _etf._clean(fetch(tk, start, cut + timedelta(days=1)))
    graded, listed = [], []
    for s in mature:
        fr = frames.get(s["ticker"])
        px = price_book(fr)
        b = _flicker.beta(px, spy_px, s["sell_date"]) if px else None
        g = m.sale_grade(_etf.adj_close_on(fr, s["sell_date"]), _etf.adj_close_on(fr, s["end"]),
                         _etf.adj_close_on(spy, s["sell_date"]), _etf.adj_close_on(spy, s["end"]),
                         s["lev"], b)
        (graded if g is not None else listed).append(dict(s, grade=g, beta=b))
    levs = [s["lev"] for s in graded if s["lev"] is not None]
    return {"offline": False, "n_sales": len(sales), "n_mature": len(mature), "graded": graded,
            "listed": listed, "summary": m.context_summary([s["grade"] for s in graded]),
            "avg_lev": (sum(levs) / len(levs)) if levs else None}


def _mirror_line(t1: dict, flows: list, frames: dict, cut: date) -> "dict | None":
    """Benchmark Mirror from the 09-10 net equity (report only): the account's last usable net equity
    vs what the same flows would be worth in SPY / QQQ (benchmark_mirror.build_shadow_portfolio)."""
    usable = t1["usable"]
    base = usable.get(m.WINDOW_BASE)
    if base is None:
        return None
    anchor = {"flow_type": "baseline", "flow_date": m.WINDOW_BASE.isoformat(),
              "amount": str(base["net_equity"])}
    real = [f for f in flows if str(f.get("flow_type") or "").strip().lower() != "baseline"]
    last = max(usable)
    out = {"account": m._num(usable[last].get("net_equity")), "account_date": last, "mirrors": {}}
    for x in m.BENCHMARKS:
        prices = {d.isoformat(): v["close"] for d, v in price_book(frames[x]).items()
                  if d >= m.WINDOW_BASE}
        out["mirrors"][x] = _mirror.build_shadow_portfolio([anchor] + real, prices, last)["shadow_ending_value"]
    return out


# -- render -------------------------------------------------------------------

def _pct(x, signed=True) -> str:
    return "n/a" if x is None else f"{100.0 * x:{'+' if signed else ''}.2f}%"


def _usd(x) -> str:
    return "n/a" if x is None else f"${x:,.2f}"


def _day(d: date) -> str:
    return d.strftime("%a %Y-%m-%d")


def _flows_text(cov: dict) -> str:
    if not cov["flows_used"] and not cov["flows_unused"]:
        return "none in the window"
    parts = [f"{d.isoformat()} {a:+.2f}" for d, a in cov["flows_used"]]
    parts += [f"{d.isoformat()} {a:+.2f} (not used: outside every measured interval)"
              for d, a in cov["flows_unused"]]
    return "; ".join(parts)


def _coverage_lines(cov: dict, cut: date) -> "list[str]":
    pct = cov["bridged_pct"]
    gap = cov["gap_months"]
    gap_txt = (f"margin interest NOT recorded for {', '.join(gap)} (📄 Reports' interest coverage)"
               if gap else f"interest recorded for every levered month that ended by {cut.isoformat()}")
    out = [f"  coverage: {cov['n_sessions']} sessions; {cov['n_bridged']} bridged "
           f"({'n/a' if pct is None else f'{pct:.1f}%'}, NOT COMPUTABLE above {m.MAX_BRIDGED_PCT}%); {gap_txt}"]
    if cov["bridged"]:
        out.append("  bridged: " + "; ".join(f"{d.isoformat()} {why}" for d, why in cov["bridged"]))
    out.append(f"  deposits / withdrawals used: {_flows_text(cov)}")
    used = cov["interest_used"]
    if used:
        out.append(f"  margin interest added back: {_usd(cov['interest_total'])} over {len(used)} postings "
                   f"(first {min(d for d, _ in used).isoformat()}, last {max(d for d, _ in used).isoformat()})")
    else:
        out.append("  margin interest added back: none in a measured interval")
    if cov["interest_unused"]:
        out.append(f"  margin interest dated inside the window but outside every measured interval "
                   f"(not used): {len(cov['interest_unused'])} postings")
    out.append(f"  possible double-counted income postings (CSV vs live sync, interest or fee, not "
               f"recognised as one): {cov['interest_near_duplicates']}")
    out.append(f"  account records: {cov['repaired_used']} repaired rows used; "
               f"{len(cov['left_out_dates'])} left out (journal mismatch); "
               f"{len(cov['ignored_non_session'])} dated on a non-session"
               + (f" ({', '.join(d.isoformat() for d in cov['ignored_non_session'])})"
                  if cov["ignored_non_session"] else ""))
    return out


def _header(rep: dict) -> "list[str]":
    now, read, cut = rep["now"], rep["read"], rep["cut"]
    return [f"APP-VALUE READ (docs/plans/app-value-test.md, approved and frozen 2026-12-31)",
            f"read {read.isoformat()} · data through {_day(cut)} · run {now.strftime('%Y-%m-%d %H:%M %Z')}",
            ""]


def render_pre_read(rep: dict) -> "list[str]":
    """The PRE-READ CHECK: coverage only. No figure, no grade, no decision (P13)."""
    cov, cut, now = rep["coverage"], rep["cut"], rep["now"]
    first = m.READ_DATES[0].isoformat()
    out = [f"APP-VALUE PRE-READ CHECK: no T1 figure and no decision before {first} "
           "(first read on or after it)",
           f"run {now.strftime('%Y-%m-%d %H:%M %Z')} · data through {_day(cut)}"]
    out += _coverage_lines(cov, cut)
    return out


def render(rep: dict) -> "list[str]":
    """The printed report: plain text lines. The decision comes first (plan section 4, verbatim)."""
    if rep["read"] is None:
        return render_pre_read(rep)
    t1, cut, read = rep["t1"], rep["cut"], rep["read"]
    p_fail = rep["p_fail"]
    row, text = m.decision_row(p_fail, t1["vote"])
    window = f"{m.WINDOW_BASE.isoformat()} to {cut.isoformat()}"
    p_txt = ("P FAIL (owner: a margin call or forced liquidation happened in the window)" if p_fail else
             f"P PASS (owner: no margin call or forced liquidation {window})")
    out = _header(rep)
    out.append(f"DECISION (§4 row {row}): {text}")
    if read == m.READ_DATES[-1]:
        out.append(f"  This read applies only if the {m.READ_DATES[0].isoformat()} read selected row 4.")
        if row == 4:
            out.append(f"  no read after {m.READ_DATES[-1].isoformat()} is pre-registered")
    if p_fail:
        out.append(f"  because: {p_txt}")
    elif t1["computable"]:
        out.append(f"  because: {p_txt} · T1 {t1['vote']} (the lower of {' and '.join(m.BENCHMARKS)})")
    else:
        out.append(f"  because: {p_txt} · T1 NOT COMPUTABLE: {'; '.join(t1['reasons'])}")
    out.append("")

    tag = " (no effect on the decision: row 1 matched first)" if p_fail else ""
    if t1["computable"]:
        out.append("T1: the account against the benchmark at the account's own prior-day leverage, "
                   "margin interest added back" + tag)
        for x in m.BENCHMARKS:
            f = t1["per_bench"][x]
            out.append(f"  vs {x}: cumulative active {_pct(f['cum'])} · SE {_pct(f['se'], False)} · "
                       f"PASS at {_pct(f['pass_line'])} or more · FAIL at {_pct(f['fail_line'])} or less "
                       f"-> {f['verdict']}")
        out.append(f"  vote (the lower of the two): {t1['vote']}")
    else:
        out.append("T1: NOT COMPUTABLE" + tag + "; no figure is shown (pinned P14)")
        for why in t1["reasons"]:
            out.append(f"  {why}")
    out += _coverage_lines(t1, cut)
    if t1["computable"]:
        top = t1["largest"]
        out.append(f"  largest single-interval actives vs {m.BENCHMARKS[0]} (report only): "
                   + "; ".join(f"{r['v'].isoformat()} {_pct(r['active'])}"
                               + (f" ({r['k']} sessions)" if r["k"] > 1 else "") for r in top))
        out.append("  benchmark closes used (Adj Close): " + "; ".join(
            f"{x} {u.isoformat()} {cu:.2f} -> {v.isoformat()} {cv:.2f}"
            for x, (u, cu, v, cv) in t1["closes"].items()))
    out.append("")
    out.append(f"P: {'FAIL' if p_fail else 'PASS'} (owner answer --margin-call {rep['margin_call']})")
    out.append("")
    out += _context_lines(rep)
    out.append("")
    out.append("pinned choices in force: P1-P16 (stock_analyzer/app_value_readout.py docstring)")
    return out


def _context_lines(rep: dict) -> "list[str]":
    t1 = rep["t1"]
    if not t1["computable"]:
        return ["§2 and §3 context: not shown while T1 is NOT COMPUTABLE (pinned P14)"]
    c = rep["context2"]
    out = ["§2 context, no vote: Act Today sales (F-256 engine_aligned), "
           f"{m.CONTEXT_HORIZON_SESSIONS} sessions after the sale vs SPY x leverage x beta"]
    if c.get("offline"):
        out.append("  exit_signals could not be classified: not graded")
    else:
        s = c["summary"]
        out.append(f"  {c['n_sales']} sales in the window; {c['n_mature']} matured; {s['n']} graded, "
                   f"{len(c['listed'])} unpriced or no beta (listed, not imputed)")
        for r in c["listed"]:
            out.append(f"    not graded: {r['ticker']} sold {r['sell_date'].isoformat()}")
        if s["read"]:
            out.append(f"  mean {s['mean']:+.2f}% · median {s['median']:+.2f}% · "
                       f"{s['share_protected_pct']:.0f}% protected money")
        else:
            out.append(f"  {s['text']}")
        lev = c["avg_lev"]
        out.append("  limit: the benchmark leg carries the account's leverage"
                   + (f" (about {lev:.1f}x)" if lev is not None else "")
                   + ", so in a rising market a sale reads as protective more easily (plan §2 as frozen)")
    out.append("")
    out.append("§3 context, no vote (record beside this verdict):")
    mir = rep.get("mirror")
    if mir is None:
        out.append("  Benchmark Mirror: not shown (the 2026-09-10 record is not usable)")
    else:
        out.append(f"  Benchmark Mirror from the 09-10 net equity (report only): account "
                   f"{_usd(mir['account'])} on {mir['account_date'].isoformat()} · "
                   + " · ".join(f"{x} mirror {_usd(v)}" for x, v in mir["mirrors"].items()))
    out.append("  app buy calls vs SPY: run scripts/enter_now_regime_readout.py (30-session section); "
               "the plan's 2026-12 read was 84 episodes, 44% beat SPY, median -1.36 pp")
    out.append("  🧭 Self vs Engine: read it on 🎯 My Edge, labelled \"measured to today, 5-day maturity\"")
    out.append(f"  cost line: margin interest in the window {_usd(t1['interest_total'])}; record agent / "
               f"plan usage and owner hours per week since {m.WINDOW_BASE.strftime('%m-%d')}")
    return out


# -- main ---------------------------------------------------------------------

def main(argv=None, *, fetch=None, now: "datetime | None" = None, holidays=None) -> int:
    os.environ.pop("ANTHROPIC_API_KEY", None)   # no LLM spend
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--from-csv", required=True, help="directory with the six exported CSVs")
    ap.add_argument("--expect", required=True,
                    help="snapshots=N,flows=N,income=N,trades=N,signals=N,events=N (the count queries)")
    ap.add_argument("--margin-call", choices=("yes", "no"), default=None,
                    help="owner's answer: a margin call or forced liquidation in the window (required at a read)")
    args = ap.parse_args(argv)

    try:
        expect = parse_expect(args.expect)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    if now is None:
        from stock_analyzer.market_time import now_et
        now = now_et()
    elif now.tzinfo is None:
        now = ET.localize(now)
    else:
        now = now.astimezone(ET)
    if holidays is None:
        from stock_analyzer.constants import NYSE_HOLIDAYS
        holidays = NYSE_HOLIDAYS

    try:
        data = load_csvs(Path(args.from_csv))
        err = check_expect(data, expect)
        if err:
            print(err, file=sys.stderr)
            return 2
        rep = analyze(data, fetch=fetch or _etf.fetch_yahoo, now=now, holidays=holidays,
                      margin_call=args.margin_call)
    except SystemExit as e:
        if isinstance(e.code, str):
            print(e.code, file=sys.stderr)
            return 2
        raise
    except m.InputError as e:
        print(f"{e}. Nothing was computed.", file=sys.stderr)
        return 2
    for line in render(rep):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

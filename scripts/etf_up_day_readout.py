#!/usr/bin/env python3
"""Read-only: the G-41 fund up-day SHADOW readout (EtfBuyBarSplit Q2).

Plumbing only. The rule, every pre-registered value and all the pure logic live in
stock_analyzer/etf_up_day_readout.py (pre-registered 2026-12-29, before any data was seen; never
edited after). This script loads the owner's CSV exports, prices the episodes from Yahoo Finance
and prints. Nothing is wired, nothing changes a decision, nothing is written to the database or
to disk. The three inputs are CSVs the OWNER exports from the Supabase SQL editor
(docs/sql/readonly-etf-up-day-export.sql); no credentials are needed and none are read. Makes no
LLM calls (ANTHROPIC_API_KEY is dropped before anything runs). Needs network for Yahoo Finance
only: run it from a normal shell, never the app.

A RELAX verdict WIRES NOTHING. It only licenses a planner design, the owner's decision and an
Opus-reviewed build.

Usage:
    python scripts/etf_up_day_readout.py --from-csv DIR --expect g41=N,picks=N

DIR holds g41_rows.csv, grow_picks.csv and etf_registry.csv; a missing file aborts. `--expect`
takes the two counts from the export's count queries and is MANDATORY: a capped or partial
download aborts the run instead of reading as fewer rows.

Reads (module docstring): on or after 2027-02-15, on or after 2027-06-30, sunset 2027-12-31
(closes as KEEP). Before 2027-02-15 a run is a PRE-READ CHECK: it prints the figures and
no verdict. A run on or after a read date reads THAT read's data: the data is cut at the latest
NYSE session strictly before the read date, so every run until the next read date gives the same
verdict (no interim peeks at fresher data).

The registry file is TODAY's registry. It feeds only the reported same-group line, never the
verdict (a group edited since a session shifts that line, not the verdict).

Plumbing interpretations (cite at a read):
  (i)   A same-day pick matches on ticker + rec_date + rec_type new_pick with ANY asset_type. The
        ticker is a registry fund, so legacy NULL typing cannot drop a pick; the count of matches
        not typed 'etf' is printed. This only adds cost-0 episodes, so it leans KEEP.
  (ii)  The read-date data cut: last close = the earlier of the clock rule and the latest NYSE
        session strictly before the current read date (READ_DATES).
  (iii) Fund prices are fetched only for matured episodes (an immature episode is never priced).
  (iv)  The same-group line uses TODAY's registry and is reported only, never in the verdict.
"""
from __future__ import annotations

import os
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path

if __name__ == "__main__":
    os.environ.pop("ANTHROPIC_API_KEY", None)   # no LLM spend, before any app import

import argparse  # noqa: E402
import json  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from stock_analyzer import etf_up_day_readout as m  # noqa: E402
from stock_analyzer import exit_flicker_readout as _flicker  # noqa: E402
from stock_analyzer.market_time import ET  # noqa: E402

CSV_FILES = {"g41": "g41_rows.csv", "picks": "grow_picks.csv", "registry": "etf_registry.csv"}
EXPECT_KEYS = ("g41", "picks")

# The pre-registered read dates (stock_analyzer/etf_up_day_readout.py docstring "Reads": on or
# after 2027-02-15, on or after 2027-06-30, sunset 2027-12-31). Dates, not decision thresholds.
# A run before the first is a pre-read check that prints figures and no verdict.
READ_DATES = (date(2027, 2, 15), date(2027, 6, 30), date(2027, 12, 31))
PRE_READ_LINE = (f"PRE-READ CHECK (first read on or after {READ_DATES[0].isoformat()}): "
                 "no verdict")
# The export's first pick date (docs/sql/readonly-etf-up-day-export.sql query 2): a kept fund
# session before it could have a same-day pick the export does not carry.
PICKS_EXPORT_FLOOR = date(2026, 12, 29)
CLOSE_FINAL_ET = time(16, 15)   # after this, today's bar may count as the last close (if Yahoo has it)
PICK_TYPE = "new_pick"


# -- inputs -------------------------------------------------------------------

def parse_expect(text: str) -> dict:
    """`g41=N,picks=N` -> {name: int}. Raises ValueError on anything else."""
    out: dict = {}
    for part in str(text).split(","):
        k, sep, v = part.partition("=")
        k = k.strip()
        if not sep or k not in EXPECT_KEYS or k in out:
            raise ValueError(f"--expect must be g41=N,picks=N (got {text!r})")
        out[k] = int(v)
    if set(out) != set(EXPECT_KEYS):
        raise ValueError(f"--expect must name both g41 and picks (got {text!r})")
    return out


def load_csvs(directory: Path) -> dict:
    """The three owner exports as lists of dicts, every column read as text. A missing or
    unreadable file raises SystemExit naming it. The pure module's coercers already read an
    empty string as missing (None), so the strings pass through unchanged."""
    out = {}
    for name, fname in CSV_FILES.items():
        path = Path(directory) / fname
        if not path.is_file():
            raise SystemExit(f"Missing input file: {path}. Nothing was computed.")
        try:
            df = pd.read_csv(path, dtype=str, keep_default_na=False)
        except (OSError, ValueError, pd.errors.ParserError) as e:
            raise SystemExit(f"Could not read {path}: {e}. Nothing was computed.")
        out[name] = df.to_dict("records")
    return out


def check_expect(data: dict, expect: dict) -> "str | None":
    """An error message when a CSV's row count differs from its `--expect` count, else None."""
    bad = [f"{k}: {len(data[k])} rows read, {n} expected" for k, n in expect.items()
           if len(data[k]) != n]
    if bad:
        return ("--expect mismatch (" + "; ".join(bad) + "): the download is partial, capped or "
                "the wrong file. Nothing was computed.")
    return None


def registry_groups(rows) -> "dict | None":
    """{group: [UPPER tickers]} from the etf_registry export, or None when it can't be read.
    Reported only; never in the verdict."""
    try:
        payload = json.loads(str((rows or [])[0].get("payload") or ""))
        if not isinstance(payload, dict):
            return None
        return {str(g): [str(t).strip().upper() for t in (members or []) if str(t).strip()]
                for g, members in payload.items()}
    except (IndexError, AttributeError, TypeError, ValueError):
        return None


# -- calendar -----------------------------------------------------------------

def is_session(d: date, holidays) -> bool:
    return d.weekday() < 5 and d.isoformat() not in {str(h) for h in holidays}


def prior_session(today: date, holidays) -> date:
    """The latest NYSE session strictly before `today`."""
    d = today - timedelta(days=1)
    for _ in range(15):
        if is_session(d, holidays):
            return d
        d -= timedelta(days=1)
    raise SystemExit("No NYSE session found in the 15 days before today (is the holiday list "
                     "wrong?). Nothing was computed.")


def check_holiday_cover(d: date, holidays) -> None:
    """Fail closed when `d` is past the last year the holiday list covers: a missing holiday
    shifts every session count."""
    years = set()
    for h in holidays:
        try:
            years.add(int(str(h)[:4]))
        except ValueError:
            continue
    last = max(years) if years else None
    if last is None or d.year > last:
        raise SystemExit(f"the NYSE holiday list ends {last}; extend it before reading "
                         f"(needed through {d.isoformat()}). Nothing was computed.")


def current_read(today: date) -> "date | None":
    """The latest pre-registered read date on or before `today`, or None before the first."""
    due = [r for r in READ_DATES if r <= today]
    return max(due) if due else None


def last_close_date(now: datetime, holidays, spy_has_today: bool) -> date:
    """The latest session whose close is final: the latest session before today, or today itself
    when it is a session, `now` is at or after 16:15 ET and the SPY download has a bar dated
    today (an intraday bar never counts as a close)."""
    today = now.date()
    if (is_session(today, holidays) and now.time() >= CLOSE_FINAL_ET and spy_has_today):
        return today
    return prior_session(today, holidays)


def data_cut(now: datetime, holidays, spy_has_today: bool, read: "date | None") -> date:
    """The last close the readout may use: the clock rule, capped at the latest NYSE session
    strictly before the current read date (so a run after a read reads that read's data)."""
    last = last_close_date(now, holidays, spy_has_today)
    if read is None:
        return last
    return min(last, prior_session(read, holidays))


# -- prices -------------------------------------------------------------------

def fetch_yahoo(symbol: str, start: date, end: date):
    """One Yahoo history for `symbol`: auto_adjust=False, actions=True, through data._retry,
    the index normalised to ET session dates (duplicates dropped, last kept). None when empty
    or unavailable."""
    import yfinance as yf

    from stock_analyzer.data import _retry
    try:
        df = _retry(yf.Ticker(symbol).history, start=start.isoformat(), end=end.isoformat(),
                    auto_adjust=False, actions=True)
    except Exception:
        return None
    if df is None or df.empty:
        return None
    df = df.copy()
    df.index = _flicker.session_index(df.index)
    return df[~df.index.duplicated(keep="last")]


def _clean(df):
    """A fetched frame with a unique, normalised index, or None."""
    if df is None or getattr(df, "empty", True):
        return None
    return df[~df.index.duplicated(keep="last")]


def adj_close_on(df, d: date):
    """Adj Close on session `d`, or None when the frame, the bar or the column is missing, or the
    value is NaN / not finite."""
    if df is None or "Adj Close" not in df.columns:
        return None
    ts = pd.Timestamp(d)
    if ts not in df.index:
        return None
    v = df.loc[ts, "Adj Close"]
    return None if isinstance(v, pd.Series) else m._num(v)       # NaN is no bar


# -- the readout --------------------------------------------------------------

def analyze(data: dict, *, fetch, now: datetime, holidays) -> dict:
    """Everything the report prints, computed from the three exports. Raises SystemExit on a
    holiday list that does not reach the read, or a failed SPY download."""
    today = now.date()
    check_holiday_cover(prior_session(today, holidays), holidays)
    read = current_read(today)

    rows = [r for r in data["g41"] if m.keep_row(r)]
    kept = m.collapse_sessions(rows)
    bull = m.bull_marker_dates(rows)
    flat = m.flat_session_counts(rows, kept)
    picks = [r for r in data["picks"]
             if str(r.get("rec_type") or "").strip().lower() == PICK_TYPE]
    groups = registry_groups(data.get("registry"))

    rep: dict = {
        "now": now, "today": today, "g41_rows": len(data["g41"]), "kept_rows": len(rows),
        "bull_markers": len(bull), "flat": flat, "fund_sessions": len(kept),
        "episodes": [], "unpriceable": [], "costs": [], "registry_ok": groups is not None,
        "spy_checked": False, "spy_has_today": False, "read": read,
    }
    if kept and min(kept) < PICKS_EXPORT_FLOOR:
        raise SystemExit(f"The earliest kept fund session {min(kept).isoformat()} is before the picks "
                         f"export floor {PICKS_EXPORT_FLOOR.isoformat()} (query 2 of "
                         "docs/sql/readonly-etf-up-day-export.sql starts there): a same-day pick "
                         "could be missing. Nothing was computed.")
    if not kept:
        rep["last_close"] = data_cut(now, holidays, False, read)
        rep["stats"] = m.verdict([])[1]
        rep["verdict"] = m.verdict([])[0]
        return rep

    first_all = min(kept)
    spy = _clean(fetch("SPY", first_all, today + timedelta(days=1)))
    if spy is None:
        raise SystemExit("No SPY history downloaded. Nothing was computed.")
    rep["spy_checked"] = True
    spy_has_today = adj_close_on(spy, today) is not None
    rep["spy_has_today"] = spy_has_today
    last_close = data_cut(now, holidays, spy_has_today, read)
    check_holiday_cover(last_close, holidays)
    rep["last_close"] = last_close

    sessions = m.nyse_sessions(first_all, last_close, holidays)
    eps = m.build_episodes(kept, bull, sessions)

    def _pick_on(day, ticker):
        return [p for p in picks
                if m._to_date(p.get("rec_date")) == day and m._ticker(p.get("ticker")) == ticker]

    for ep in eps:
        ep["mature"] = m.is_mature(ep["first_session"], last_close, sessions)
        same = _pick_on(ep["first_session"], ep["ticker"])
        ep["same_day_pick"] = bool(same)
        ep["same_day_untyped"] = sum(
            1 for p in same if str(p.get("asset_type") or "").strip().lower() != "etf")
        ep["cost"] = None
        ep["ended_with_pick"] = None
        if ep["mature"] and ep["comparison"] is not None:
            at_end = {m._ticker(p.get("ticker")) for p in picks
                      if m._to_date(p.get("rec_date")) == ep["comparison"]}
            same_fund = ep["ticker"] in at_end
            sibling = None if groups is None else bool(
                (at_end - {ep["ticker"]}) & {t for members in groups.values()
                                             if ep["ticker"] in members for t in members})
            ep["ended_with_pick"] = {
                "same_fund": same_fund,
                "group_only": None if sibling is None else (sibling and not same_fund),
                "either": None if sibling is None else (sibling or same_fund),
            }
    matured = [e for e in eps if e["mature"] and e["comparison"] is not None]
    frames: dict = {}
    for tk in sorted({e["ticker"] for e in matured}):
        start = min(e["first_session"] for e in matured if e["ticker"] == tk) - timedelta(days=7)
        frames[tk] = _clean(fetch(tk, start, today + timedelta(days=1)))
    for e in matured:
        df = frames.get(e["ticker"])
        e["cost"] = m.episode_cost(adj_close_on(df, e["first_session"]),
                                   adj_close_on(df, e["comparison"]),
                                   grow_picked_same_day=e["same_day_pick"])
        if e["cost"] is None:
            rep["unpriceable"].append(e)
    rep["episodes"] = eps
    rep["costs"] = [e["cost"] for e in matured if e["cost"] is not None]
    rep["verdict"], rep["stats"] = m.verdict(rep["costs"])
    return rep


def _f(v, suffix="", nd=2) -> str:
    return "n/a" if v is None else f"{v:.{nd}f}{suffix}"


def render(rep: dict) -> "list[str]":
    """The printed report: plain text lines."""
    eps = rep["episodes"]
    matured = [e for e in eps if e["mature"] and e["comparison"] is not None]
    priced = [e for e in matured if e["cost"] is not None]
    s = rep["stats"]
    same_day = [e for e in matured if e["same_day_pick"]]
    read_line = (f"read {rep['read'].isoformat()}, data through {rep['last_close'].isoformat()}"
                 if rep["read"] is not None else
                 f"no read date reached (first {READ_DATES[0].isoformat()}), data through "
                 f"{rep['last_close'].isoformat()}")
    out = [
        f"G-41 FUND UP-DAY SHADOW READOUT; read at {rep['now'].strftime('%Y-%m-%d %H:%M %Z')}; "
        f"last close {rep['last_close'].isoformat()}"
        + ("" if rep["spy_checked"] else " (no kept fund session: today's bar not checked)"),
        read_line,
        f"rows: g41 {rep['g41_rows']}, kept after the 10:45 ET filter {rep['kept_rows']}, "
        f"markers bull {rep['bull_markers']} / flat {rep['flat']['flat_sessions']}, "
        f"fund sessions kept {rep['fund_sessions']}",
        f"pre-registered: CAP {m.CAP_SESSIONS} sessions, MATURITY {m.MATURITY_SESSIONS} sessions, "
        f"MIN episodes {m.MIN_EPISODES}, MIN mean cost {m.MIN_MEAN_COST_PCT}%, MIN t {m.MIN_T}",
        "",
        f"EPISODES total {len(eps)}, matured {len(matured)}, priced {len(priced)}, "
        f"unpriceable {len(rep['unpriceable'])}, capped (no bull marker within {m.CAP_SESSIONS} "
        f"sessions) {sum(1 for e in matured if e['capped'])}",
        f"same-day-pick episodes (matured, cost 0): {len(same_day)}; "
        f"of the matched new_pick rows on matured episodes, not typed 'etf' (NULL or stock): "
        f"{sum(e['same_day_untyped'] for e in same_day)}",
    ]
    if not eps:
        out.append("No kept fund session: nothing to read.")
    for e in rep["unpriceable"]:
        out.append(f"  UNPRICEABLE {e['ticker']} first {e['first_session'].isoformat()} "
                   f"comparison {e['comparison'].isoformat()}: not imputed, not counted")
    if priced:
        out.append("")
        out.append("first session | fund | comparison | capped | members | cost")
    for e in priced:
        out.append(f"{e['first_session'].isoformat()} | {e['ticker']} | {e['comparison'].isoformat()} | "
                   f"{'yes' if e['capped'] else 'no'} | {len(e['members'])} | {e['cost']:+.2f}%")
    out += [
        "",
        f"STATS (matured, priced episodes): n {s['n']}, mean {_f(s['mean'], '%')}, sd {_f(s['sd'], '%')}, "
        f"se {_f(s['se'], '%')}, t {_f(s['t'])}",
        f"median {_f(s['median'], '%')}, share > 0 {_f(s['share_positive'], '%', 0)}; no-cost baseline "
        f"median {s['baseline_median_pct']:+.2f}% / share > 0 {s['baseline_share_positive_pct']:.0f}% "
        "(reference only, never in the verdict)",
        f"flat trend-clear sessions {rep['flat']['flat_sessions']}, of which held a fund "
        f"{rep['flat']['flat_with_fund']}",
    ]
    ended = [e["ended_with_pick"] for e in matured if e["ended_with_pick"]]
    same_fund = sum(1 for x in ended if x["same_fund"])
    if rep["registry_ok"]:
        group_txt = (f"a same-group fund only {sum(1 for x in ended if x['group_only'])}; "
                     f"either {sum(1 for x in ended if x['either'])} (today's registry)")
    else:
        group_txt = "same-group fund not read (registry unreadable)"
    out.append(f"episodes that ended with Grow picking: that fund {same_fund}; {group_txt}, "
               f"of {len(matured)} matured")
    out.append("")
    if rep["read"] is None:
        out.append(PRE_READ_LINE)
    else:
        out.append(read_line)
        out.append(f"VERDICT: {rep['verdict']}")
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
    ap.add_argument("--from-csv", required=True, help="directory with g41_rows.csv, grow_picks.csv, etf_registry.csv")
    ap.add_argument("--expect", required=True, help="g41=N,picks=N (the export's count queries)")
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

    data = load_csvs(Path(args.from_csv))
    err = check_expect(data, expect)
    if err:
        print(err, file=sys.stderr)
        return 2

    rep = analyze(data, fetch=fetch or fetch_yahoo, now=now, holidays=holidays)
    for line in render(rep):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

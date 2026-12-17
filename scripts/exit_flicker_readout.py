#!/usr/bin/env python3
"""Read-only: would requiring TWO close-basis EXIT reads in a row have helped, on average?

The pre-registered ExitSignalFlicker measurement (docs/plans/exit-signal-flicker.md, committed
2026-12-16 before this readout existed). Nothing is wired, nothing changes a decision, nothing is
written to the database. The three inputs are CSVs the OWNER exports from the Supabase SQL editor
(docs/sql/readonly-exit-flicker-export.sql); no credentials are needed and none are read. Makes no
LLM calls (ANTHROPIC_API_KEY is dropped before anything runs). Needs network for Yahoo Finance
only: run it from a normal shell, never the app.

A PASS WIRES NOTHING. It only licenses a planner design, the owner's decision and an Opus-reviewed
build.

Usage:
    python scripts/exit_flicker_readout.py --from-csv DIR --validate-only
    python scripts/exit_flicker_readout.py --from-csv DIR --counted-read 2027-01-12 \\
        --expect sightings=N,signals=N,trades=N
    python scripts/exit_flicker_readout.py --from-csv DIR --counted-read 2027-02-15 --confirming-read \\
        --expect sightings=N,signals=N,trades=N
    python scripts/exit_flicker_readout.py --from-csv DIR --since 2026-09-01     # figures, no verdict

DIR holds sightings.csv, exit_signals.csv and trades.csv; a missing file aborts. `--expect` takes
the three counts from the export's count queries and is MANDATORY with --counted-read: a capped or
partial download aborts the run instead of reading as fewer rows.

Before 2027-01-12, real data runs only with --validate-only (replay fixes are allowed only from that
output): it prints the header, coverage and the replay validation block, no forward return, no B and
no verdict besides "REPLAY VALIDATED / NOT VALIDATED". A verdict counts only with --counted-read on
a pre-set checkpoint (2027-01-12, 2027-02-15, 2027-03-31, 2027-06-30; listed and not in the future);
the read is evaluated AS OF that checkpoint. --since / --ticker print figures with "no verdict".

All the logic is in stock_analyzer.exit_flicker_readout; this script reads the CSVs and Yahoo and
prints. One Yahoo history per symbol (auto_adjust=False, actions=True, through data._retry) feeds
both R(t) (the frame Yahoo served on t) and the adjusted forward prices. The download runs to today
(not only to the checkpoint) because a split AFTER the checkpoint must be known to un-adjust the
bars; the readout only ever reads bars dated on or before the checkpoint. --csv-out (default
~/drishta-readouts/exit_flicker_<run-date>.csv, never inside the repo) records every episode's
figures plus the adjusted prices used, so a later run can be compared with this one.
"""
from __future__ import annotations

import os
import sys
from datetime import date, timedelta
from pathlib import Path

if __name__ == "__main__":
    os.environ.pop("ANTHROPIC_API_KEY", None)   # no LLM spend, before any app import

import argparse  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from stock_analyzer import exit_flicker_readout as x  # noqa: E402

CSV_FILES = {"sightings": "sightings.csv", "signals": "exit_signals.csv", "trades": "trades.csv"}
DEFAULT_OUT_DIR = Path.home() / "drishta-readouts"
HISTORY_MONTHS = 7                 # R(t) needs 6 months of bars before t; one more for the slice edge
BETA_CALENDAR_DAYS = 200           # 121 sessions of adjusted closes before S1 for the beta


# -- inputs -------------------------------------------------------------------

def parse_expect(text: str) -> dict:
    """`sightings=N,signals=N,trades=N` -> {name: int}. Raises ValueError on anything else."""
    out: dict = {}
    for part in str(text).split(","):
        k, sep, v = part.partition("=")
        k = k.strip()
        if not sep or k not in CSV_FILES or k in out:
            raise ValueError(f"--expect must be sightings=N,signals=N,trades=N (got {text!r})")
        out[k] = int(v)
    if set(out) != set(CSV_FILES):
        raise ValueError(f"--expect must name all of sightings, signals, trades (got {text!r})")
    return out


def load_csvs(directory: Path) -> dict:
    """The three owner exports as DataFrames, every column read as text (booleans arrive as
    "true" / "false" / ""), `id` / `shares` / `price` numeric on trades. A missing file or an
    unreadable one raises SystemExit naming it."""
    out = {}
    for name, fname in CSV_FILES.items():
        path = Path(directory) / fname
        if not path.is_file():
            raise SystemExit(f"Missing input file: {path}. Nothing was computed.")
        try:
            out[name] = pd.read_csv(path, dtype=str, keep_default_na=False)
        except (OSError, ValueError, pd.errors.ParserError) as e:
            raise SystemExit(f"Could not read {path}: {e}. Nothing was computed.")
    t = out["trades"]
    for col in ("ticker", "action", "traded_at"):
        if col not in t.columns:
            raise SystemExit(f"{Path(directory) / CSV_FILES['trades']} has no {col!r} column.")
    for col in ("id", "shares", "price"):
        if col in t.columns:
            t[col] = pd.to_numeric(t[col], errors="coerce")
    return out


def check_expect(frames: dict, expect: dict | None) -> str | None:
    """An error message when a CSV's row count differs from its `--expect` count, else None."""
    if expect is None:
        return None
    bad = [f"{k}: {len(frames[k])} rows read, {n} expected" for k, n in expect.items()
           if len(frames[k]) != n]
    if bad:
        return ("--expect mismatch (" + "; ".join(bad) + "): the download is partial, capped or "
                "the wrong file. Nothing was computed.")
    return None


def inside_repo(path: Path) -> bool:
    """True when `path` resolves to somewhere inside this repository."""
    try:
        Path(path).expanduser().resolve().relative_to(ROOT.resolve())
        return True
    except ValueError:
        return False


# -- prices -------------------------------------------------------------------

def fetch_yahoo(symbol: str, start: date, end: date):
    """One Yahoo history for `symbol`: auto_adjust=False, actions=True (raw OHLC, Adj Close and
    Stock Splits), through data._retry, the index normalised to ET session dates. None when empty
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
    df.index = x.session_index(df.index)
    return df[~df.index.duplicated(keep="last")]


def history_start(first_day: date) -> date:
    """Where a symbol's history must begin: seven months of chart before its first held day,
    plus the beta window."""
    return (pd.Timestamp(first_day) - pd.DateOffset(months=HISTORY_MONTHS)
            - pd.Timedelta(days=BETA_CALENDAR_DAYS)).date()


# -- output -------------------------------------------------------------------

def write_record(path: Path, episodes: list[dict], prices: dict, spy_px: dict) -> None:
    """The per-episode record and, beside it, the adjusted prices the episodes were graded on."""
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for ep in episodes:
        base = {"ticker": ep["ticker"], "s1": ep["s1"], "a": ep["a"], "group": ep.get("group"),
                "run_length": ep["run_length"], "lookback_unread": ep["lookback_unread"],
                "beta": ep.get("beta")}
        for h, r in ep.get("res", {}).items():
            base.update({f"h{h}_status": r["status"], f"h{h}_b": r["b"], f"h{h}_b_beta": r["b_beta"],
                         f"h{h}_b_close": r["b_close"], f"h{h}_t_star": r["t_star"]})
        rows.append(base)
    pd.DataFrame(rows).to_csv(path, index=False)
    wanted = {ep["ticker"] for ep in episodes}
    prow = []
    for sym, book in [("SPY", spy_px)] + [(t, prices.get(t, {})) for t in sorted(wanted)]:
        for d, v in sorted(book.items()):
            prow.append({"symbol": sym, "session": d, "adj_open": v["open"], "adj_close": v["close"]})
    pd.DataFrame(prow).to_csv(path.with_name(path.stem + "_prices.csv"), index=False)


# -- main ---------------------------------------------------------------------

def main(argv=None, *, fetch=None, today: date | None = None) -> int:
    os.environ.pop("ANTHROPIC_API_KEY", None)   # no LLM spend
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--from-csv", required=True, help="directory with sightings.csv, exit_signals.csv, trades.csv")
    ap.add_argument("--expect", default="", help="sightings=N,signals=N,trades=N (mandatory with --counted-read)")
    ap.add_argument("--counted-read", default="", help="a pre-set checkpoint, YYYY-MM-DD (evaluated AS OF it)")
    ap.add_argument("--confirming-read", action="store_true", help="the confirming read (needs --counted-read, after the first)")
    ap.add_argument("--validate-only", action="store_true", help="header, coverage and the replay validation only")
    ap.add_argument("--since", default="", help="first S1 date, YYYY-MM-DD (figures only: no verdict)")
    ap.add_argument("--ticker", default="", help="one ticker (figures only: no verdict)")
    ap.add_argument("--csv-out", default="", help="episode record path (default ~/drishta-readouts/, never inside the repo)")
    args = ap.parse_args(argv)

    if today is None:
        from stock_analyzer.market_time import today_et
        today = today_et()
    try:
        counted = date.fromisoformat(args.counted_read) if args.counted_read else None
        since = date.fromisoformat(args.since) if args.since else None
    except ValueError as e:
        print(f"Bad date: {e}", file=sys.stderr)
        return 2
    err = x.validate_counted_read(counted, today, args.confirming_read)
    if err:
        print(err, file=sys.stderr)
        return 2
    if not args.validate_only and today < x.COUNTED_READS[0]:
        print(f"Real data runs only with --validate-only before {x.COUNTED_READS[0]}: the replay may be "
              "fixed only from the validation output, and no forward return or verdict may be read "
              "before the first counted read (docs/plans/exit-signal-flicker.md).", file=sys.stderr)
        return 2
    expect = None
    if args.expect:
        try:
            expect = parse_expect(args.expect)
        except ValueError as e:
            print(str(e), file=sys.stderr)
            return 2
    if counted is not None and expect is None:
        print("--expect sightings=N,signals=N,trades=N is mandatory with --counted-read.", file=sys.stderr)
        return 2
    out_path = Path(args.csv_out).expanduser() if args.csv_out else \
        DEFAULT_OUT_DIR / f"exit_flicker_{today}.csv"
    if inside_repo(out_path):
        print(f"--csv-out {out_path} is inside the repository; the record must stay outside it.", file=sys.stderr)
        return 2

    frames = load_csvs(Path(args.from_csv))
    err = check_expect(frames, expect)
    if err:
        print(err, file=sys.stderr)
        return 2

    checkpoint = counted or today
    journal, jcounts = x.prepare_trades(frames["trades"], as_of=checkpoint)
    ticker_filter = args.ticker.strip().upper()
    tickers_all = sorted(set(journal["_tk"]))
    foreign = [t for t in tickers_all if x.is_foreign(t)]
    tickers = [t for t in tickers_all if t not in foreign]
    if not tickers:
        print("No readable journal rows. Nothing to read.")
        return 0

    fetch = fetch or fetch_yahoo
    end = today + timedelta(days=1)           # end is exclusive
    first_day = {t: min(journal[journal["_tk"] == t]["_day"]) for t in tickers}
    print(f"Fetching Yahoo history for {len(tickers) + 1} symbols ...", file=sys.stderr)
    spy_raw = fetch("SPY", history_start(min(first_day.values())), end)
    if spy_raw is None:
        raise SystemExit("No SPY history downloaded. Nothing was computed.")
    raws = {t: fetch(t, history_start(first_day[t]), end) for t in tickers}
    no_history = [t for t in tickers if raws[t] is None]

    print(f"Replaying {len(tickers) - len(no_history)} tickers ...", file=sys.stderr)
    spy_cache: dict = {}
    replays = {t: x.replay_close_tiers(journal, t, raws[t], spy_raw, checkpoint=checkpoint, spy_cache=spy_cache)
               for t in tickers}
    v = x.validate_replay(frames["sightings"], frames["signals"], replays,
                          {t: r for t, r in raws.items() if r is not None}, as_of=checkpoint)
    coverage = {"tickers replayed": len(tickers) - len(no_history), "foreign-suffix excluded": len(foreign),
                "no Yahoo history": len(no_history), "journal rows unparseable": jcounts["unparseable"],
                "journal rows after the checkpoint": jcounts["after_as_of"]}
    population = x.population_ok(since, ticker_filter)
    for line in x.header_lines(today, counted_read=counted, checkpoint=checkpoint, coverage=coverage,
                               validate_only=args.validate_only, population=population,
                               confirming=args.confirming_read):
        print(line)
    print()
    for line in x.validation_lines(v, hours=x.surfaced_hour_distribution(frames["signals"])):
        print(line)
    if args.validate_only:
        print()
        for line in x.verdict_lines({}, counted_read=counted, confirming=False, population=population,
                                    validate_only=True, v_met=v["met"]):
            print(line)
        return 0

    adj = {t: x.adjusted_prices(raws[t], checkpoint) for t in tickers if raws[t] is not None}
    spy_px = x.adjusted_prices(spy_raw, checkpoint)
    skipped: dict = {}
    # scope the replays before the call so the skipped count matches the episodes on a --ticker run
    episodes = x.build_episodes({t: r for t, r in replays.items() if not ticker_filter or t == ticker_filter},
                                checkpoint=checkpoint, since=since or x.WINDOW_START, skipped=skipped)
    if ticker_filter:
        episodes = [e for e in episodes if e["ticker"] == ticker_filter]
    x.grade_episodes(episodes, replays, adj, spy_px, checkpoint)
    prim = x.EXIT_FLICKER_READ_HORIZON
    counts = x.status_counts(episodes, prim)
    print()
    print(f"EPISODES {len(episodes)} (S1 on or after {since or x.WINDOW_START}); at h={prim}: "
          f"graded {counts['ok']}, not matured {counts['immature']}, censored {counts['censored']} "
          f"(an unread session in the window), unpriced {counts['unpriced']}; "
          f"{sum(1 for e in episodes if e['lookback_unread'])} had an unread session in the quiet lookback; "
          f"{sum(1 for e in episodes if e['group'] is None)} have no read of the action session yet; "
          f"{skipped.get('frozen_held_s1', 0)} episode start(s) skipped (S1 inside a post-sale freeze on a re-buy)")
    starts = x.recorded_episode_starts(v["recorded"])
    print()
    for line in x.q1_lines(episodes, recorded_only=len(starts)):
        print(line)
    flips = x.intraday_flips(frames["sightings"], frames["signals"], as_of=checkpoint)
    print()
    print("INTRADAY (descriptive, no threshold rides on it): " + flips["line"])
    print(f"  {flips['with_intraday']} (ticker, session) pairs had an intraday read; {flips['both_brackets']} had both "
          "premarket brackets (that session's, and the next session's close-basis read)")
    print(f"  before {x.SIGHTINGS_START}: {flips['early_intraday_only']} of {flips['early_total']} intraday-surfaced "
          "EXIT rows had no pre-open EXIT row on the next session (depends on when the owner visited)")
    print()
    for line in x.table_lines(episodes):
        print(line)
    rows10 = x.graded_rows(episodes, prim)
    rows20 = x.graded_rows(episodes, x.EXIT_FLICKER_READ_CONFIRM_HORIZON)
    res = x.verdict(rows10, rows20, v)
    print()
    if population:
        for line in x.criteria_lines(res):
            print(line)
    else:
        print("criteria not judged: not the pre-registered population")
    q2 = x.q2_rows(journal, x.q2_recorded(frames["sightings"], frames["signals"], as_of=checkpoint),
                   {t: r for t, r in raws.items() if r is not None}, adj, spy_px, replays, checkpoint)
    print()
    for line in x.q2_lines(q2):
        print(line)
    print()
    for line in x.verdict_lines(res, counted_read=counted, confirming=args.confirming_read, population=population):
        print(line)
    write_record(out_path, episodes, adj, spy_px)
    print(f"record written: {out_path} (+ {out_path.stem}_prices.csv)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Read-only: entry-timing C0, which ENTRY_STRETCH_MAX_ATR (3.0 or 3.5) does the data pick?

No database, no LLM (ANTHROPIC_API_KEY is dropped before any app import), nothing is
written, nothing is wired. Reads the Enter Now base-rate export, makes ONE batched Yahoo
download and prints the pre-registered report (rules: the module docstring of
stock_analyzer/entry_stretch_readout.py and docs/plans/entry-timing.md "C0").

Usage:
    python scripts/entry_stretch_readout.py C:\\tmp\\enter_now_2026-12-15.csv

Price at the call = the call-day Open (Q1); the prior completed close is a cross-check
only. A ticker missing from the download, or with no bar on its rec_date, is counted as
unread / missing history.
"""
from __future__ import annotations

import os

if __name__ == "__main__":
    os.environ.pop("ANTHROPIC_API_KEY", None)   # no LLM spend, before any app import

import csv  # noqa: E402
import sys  # noqa: E402
from datetime import date, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from stock_analyzer import entry_stretch as es  # noqa: E402
from stock_analyzer import entry_stretch_readout as esr  # noqa: E402
from stock_analyzer import held_stop  # noqa: E402

_COLS = ["Open", "High", "Low", "Close"]


def _download(tickers: list[str], start: date, today: date):
    """One batched Yahoo download (dividend-adjusted). SystemExit when empty."""
    import yfinance as yf

    from stock_analyzer.data import _retry

    raw = _retry(
        yf.download, tickers, start=start.isoformat(),
        end=(today + timedelta(days=1)).isoformat(),   # end is exclusive
        auto_adjust=True, progress=False, threads=True, group_by="ticker",
    )
    if raw is None or raw.empty:
        raise SystemExit("Yahoo download came back empty. Nothing was computed.")
    return raw


def _frame_for(raw, ticker: str):
    """The ticker's OHLC frame (tz-naive DatetimeIndex, all-NaN rows dropped) or None."""
    import pandas as pd

    try:
        if isinstance(raw.columns, pd.MultiIndex):
            if ticker not in raw.columns.get_level_values(0):
                return None
            df = raw[ticker]
        else:
            df = raw          # a one-ticker download can come back flat
        if any(c not in df.columns for c in _COLS):
            return None
        df = df[_COLS].dropna(how="all")
        return df if len(df) else None
    except Exception:
        return None


def _cut(df, rec_date: date):
    """Bars dated on or after rec_date - 6 calendar months (the app's 6mo history)."""
    import pandas as pd

    floor = pd.Timestamp(rec_date) - pd.DateOffset(months=6)
    return df[df.index >= floor]


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    if len(argv) != 2:
        print("usage: python scripts/entry_stretch_readout.py <enter_now_export.csv>")
        return 2
    path = Path(argv[1])
    if not path.is_file():
        print(f"not a file: {path}")
        return 2
    with path.open(newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    episodes = esr.first_calls(rows)
    if not episodes:
        print("No episodes (episode_id + rec_date) found in the CSV. Nothing to read.")
        return 1

    import pandas as pd

    from stock_analyzer.market_time import today_et

    today = today_et()
    dates = {str(e["episode_id"]).strip(): date.fromisoformat(str(e["rec_date"]).strip()[:10])
             for e in episodes}
    tickers = sorted({str(e.get("ticker") or "").strip().upper() for e in episodes} - {""})
    print(f"Reading {len(episodes)} episodes across {len(tickers)} tickers (read-only), run {today}",
          file=sys.stderr)
    raw = _download(tickers, min(dates.values()) - timedelta(days=200), today)

    frames: dict[str, object] = {}       # episode_id -> the cut frame (None = missing)
    stretch_open: dict[str, float | None] = {}
    stretch_prior: dict[str, float | None] = {}
    missing_eps, missing_tickers = 0, set()
    for e in episodes:
        eid = str(e["episode_id"]).strip()
        t = str(e.get("ticker") or "").strip().upper()
        rec = dates[eid]
        full = _frame_for(raw, t)
        df = _cut(full, rec) if full is not None else None
        bars = held_stop.completed_bars(df, date(2100, 1, 1)) if df is not None else None
        call_ts = pd.Timestamp(rec)
        if bars is None or call_ts not in bars.index:
            missing_eps += 1
            missing_tickers.add(t)
            frames[eid], stretch_open[eid], stretch_prior[eid] = None, None, None
            continue
        frames[eid] = df
        stretch_open[eid] = es.stretch_atr(df, rec, bars.loc[call_ts, "Open"])
        prior = held_stop.completed_bars(df, rec)
        stretch_prior[eid] = (es.stretch_atr(df, rec, prior["Close"].iloc[-1])
                              if len(prior) else None)

    per_candidate = {}
    for cand in esr.CANDIDATES:
        rows_c = esr.classify(episodes, stretch_open, cand)
        x_rows = esr.classify(episodes, stretch_prior, cand)
        f = esr.field_name(cand)
        held = [(frames[str(r["episode_id"]).strip()], dates[str(r["episode_id"]).strip()])
                for r in rows_c if r[f] == "hold"]
        per_candidate[cand] = esr.summarise_candidate(
            rows_c, cand, xcheck_rows=x_rows, wait=esr.wait_cost(held, cand))
    meta = {"n_episodes": len(episodes), "n_tickers": len(tickers),
            "missing_episodes": missing_eps, "missing_tickers": len(missing_tickers),
            "first_date": min(dates.values()).isoformat(),
            "last_date": max(dates.values()).isoformat()}
    for line in esr.format_report(per_candidate, meta):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

#!/usr/bin/env python3
"""Read-only: do journal BUYs made within 30 days of a loss sale of the same name do worse?

The pre-registered re-buy-after-loss test (docs/plans/entry-holds-batch-a.md, Q7, committed
2026-12-02 before this readout existed). Nothing is wired, nothing changes a decision,
nothing is written (`db.set_readonly(True)`). Makes no LLM calls (ANTHROPIC_API_KEY is dropped
before any app import, only when run as a script). Needs Supabase credentials in the
environment (the same ones Railway uses) and network for Yahoo Finance: run it from a normal
shell, not locally without them.

A PASS WIRES NOTHING. It only licenses designing a re-buy hold (planner, the owner's
decision, an Opus-reviewed build).

Usage:
    python scripts/rebuy_after_loss_readout.py                          # informational
    python scripts/rebuy_after_loss_readout.py --counted-read 2027-02-15
    python scripts/rebuy_after_loss_readout.py --counted-read 2027-03-31 --confirming-read
    python scripts/rebuy_after_loss_readout.py --since 2026-09-01       # figures, no verdict

The verdict prints ONLY for the pre-registered population: every journal BUY (no --since) and
the default episode gap. `--since` or a non-default `--episode-gap` prints the figures with
"no verdict (not the pre-registered population)".

A verdict counts only when asked for a pre-set checkpoint with `--counted-read YYYY-MM-DD`
(2027-02-15, then each calendar quarter-end to 2027-12-31; the date must be listed and not in
the future). The read is then evaluated AS OF that checkpoint: only buys dated on or before
it, maturity judged at it, so a late run reproduces the read (2027-02-15 is a market holiday).
No flag = an informational run, even on a checkpoint date. `--confirming-read` needs
`--counted-read` with a date after the first checkpoint. The script cannot check that the read
is listed under CLAUDE.md "Dated gates" or that the question is still open.

All the logic is in stock_analyzer.rebuy_after_loss_readout; this script reads the journal and
prices, and prints. Alpha is `predictive_analytics.forward_alpha_at_horizon(..., anchor="close")`
(both legs close to close), from the close of the first buy's date (the next session's close
when that date is not a trading day), at GATE_LEDGER_HORIZON_TRADING_DAYS and
ENTRY_REGIME_GO_LIVE_EARLY_HORIZON. Prices are one batched Yahoo download with
auto_adjust=True; the forward close comes from providers.orchestrator.get_historical_close.
"""
from __future__ import annotations

import os

if __name__ == "__main__":
    os.environ.pop("ANTHROPIC_API_KEY", None)   # no LLM spend, before any app import

import argparse  # noqa: E402
import sys  # noqa: E402
from datetime import date, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from stock_analyzer import enter_now_readout as eno  # noqa: E402
from stock_analyzer import rebuy_after_loss_readout as rb  # noqa: E402
from stock_analyzer.constants import (  # noqa: E402
    ENTRY_REGIME_GO_LIVE_EARLY_HORIZON, GATE_LEDGER_HORIZON_TRADING_DAYS,
)

HEADLINE_HORIZON = GATE_LEDGER_HORIZON_TRADING_DAYS
EARLY_HORIZON = ENTRY_REGIME_GO_LIVE_EARLY_HORIZON


# -- prices -------------------------------------------------------------------

def _download_closes(call_dates: list[date], today: date):
    """One batched Yahoo download of every symbol the readout reads (SPY for the alpha,
    the S&P / Nasdaq / VIX / trend funds for rule A at the buy date). Raises SystemExit
    when empty."""
    import pandas as pd
    import yfinance as yf

    from stock_analyzer import market_trend
    from stock_analyzer.data import _retry

    symbols: list[str] = []
    for s in ["SPY", "^GSPC", "^IXIC", "^VIX"] + market_trend.trend_symbols():
        if s not in symbols:
            symbols.append(s)
    start = min(call_dates) - timedelta(days=400)
    raw = _retry(
        yf.download, symbols, start=start.isoformat(),
        end=(today + timedelta(days=1)).isoformat(),   # end is exclusive
        auto_adjust=True, progress=False, threads=True,
    )
    if raw is None or raw.empty:
        raise SystemExit("Yahoo download came back empty. Nothing was computed.")
    close = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw[["Close"]]
    close = close.copy()
    close.index = [pd.Timestamp(x).date() for x in close.index]
    return close


def _memoised_close_fn():
    """providers.orchestrator.get_historical_close with a per-(ticker, start, end) memo."""
    from stock_analyzer.providers.orchestrator import get_historical_close
    memo: dict = {}

    def fn(ticker, start, end):
        key = (ticker, start, end)
        if key not in memo:
            try:
                memo[key] = get_historical_close(ticker, start, end)
            except Exception:
                memo[key] = None
        return memo[key]
    return fn


def _asset_types(tickers) -> dict[str, str]:
    """{ticker: 'stock' | 'etf' | 'unknown'} from Yahoo's quoteType (exploratory split only)."""
    import yfinance as yf

    from stock_analyzer import asset_type
    out = {}
    for t in sorted(set(tickers)):
        try:
            out[t] = asset_type.from_quote_type(yf.Ticker(t).info.get("quoteType"))
        except Exception:
            out[t] = "unknown"
    return out


# -- main ---------------------------------------------------------------------

def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--since", default="",
                    help="first buy date, YYYY-MM-DD (figures only: no verdict)")
    ap.add_argument("--episode-gap", type=int, default=eno.EPISODE_GAP_SESSIONS,
                    help="NYSE sessions between buys that still count as one episode "
                         "(a non-default gap prints no verdict)")
    ap.add_argument("--counted-read", default="",
                    help="a pre-set checkpoint, YYYY-MM-DD: evaluate the read AS OF that date "
                         "(it must be listed and not in the future). No flag = informational.")
    ap.add_argument("--confirming-read", action="store_true",
                    help="this is the confirming read after a first all-MET pass "
                         "(needs --counted-read, dated after the first checkpoint)")
    args = ap.parse_args()

    from stock_analyzer.market_time import today_et
    today = today_et()
    try:
        counted = date.fromisoformat(args.counted_read) if args.counted_read else None
    except ValueError:
        print(f"--counted-read {args.counted_read!r} is not a YYYY-MM-DD date.", file=sys.stderr)
        return 2
    err = rb.validate_counted_read(counted, today, args.confirming_read)
    if err:
        print(err, file=sys.stderr)
        return 2
    as_of = counted or today

    from stock_analyzer import db
    db.set_readonly(True)
    if not db.has_db():
        print("No Supabase credentials (SUPABASE_URL/SUPABASE_KEY) -- cannot run.")
        return 1

    from stock_analyzer import market_trend
    from stock_analyzer.predictive_analytics import forward_alpha_at_horizon

    since = date.fromisoformat(args.since) if args.since else None
    trades = db.load_trades_or_none()
    if trades is None:
        raise SystemExit("Could not read the trade journal from Supabase. Nothing was computed.")

    # The cell of a buy needs the whole journal up to the as-of date (its window reaches back
    # before `since`); `since` only narrows which buys are graded.
    cls = rb.classify_buys(trades, today=as_of)
    for line in rb.header_lines(today, since=since, gap=args.episode_gap, counted_read=counted):
        print(line)
    for line in rb.integrity_lines(cls):
        print(line)
    selected = rb.select_buys(cls["buys"], as_of=as_of, since=since)
    if not selected:
        print("No journal buys found. Nothing to read.")
        return 0

    closes = _download_closes([b["anchor_date"] for b in selected], today)
    for need in ("SPY", "^GSPC"):
        if need not in closes.columns or closes[need].dropna().empty:
            raise SystemExit(f"No {need} closes downloaded. Nothing was computed.")
    spy_close = closes["SPY"].dropna()
    spx_close = closes["^GSPC"].dropna()
    vix_close = closes["^VIX"].dropna() if "^VIX" in closes.columns else None
    spy_by_date = {d: float(v) for d, v in spy_close.items()}
    close_fn = _memoised_close_fn()
    trend_memo: dict = {}

    def trend_fn(as_of_):
        if as_of_ not in trend_memo:
            try:
                trend_memo[as_of_] = market_trend.compute_trend(closes, as_of=as_of_)
            except Exception:
                trend_memo[as_of_] = None
        return trend_memo[as_of_]

    # Close -> close from the anchor session's close, as the other readouts read alpha.
    def alpha_fn(ticker, rec_date, price, horizon):
        return forward_alpha_at_horizon(ticker, rec_date, price, horizon, spy_by_date, close_fn,
                                        anchor="close")

    def return_fn(ticker, rec_date, price, horizon):
        return eno.forward_return_pct(ticker, rec_date, price, horizon, close_fn, anchor="close")

    def grade_fn(call, horizon, as_of_):
        # maturity is judged at the as-of date, before any price is fetched
        status, alpha = eno.grade_call(call, horizon, as_of_, alpha_fn)
        ret = eno.grade_return(call, horizon, as_of_, return_fn) if status == "graded" else None
        return status, alpha, ret

    print(f"Pricing episodes at horizons {HEADLINE_HORIZON} and {EARLY_HORIZON}, as of {as_of} ...",
          file=sys.stderr)
    asm = rb.assemble(cls, grade_fn, as_of=as_of, since=since, gap=args.episode_gap)
    rows, buys, res = asm["rows"], asm["buys"], asm["res"]
    print(f"journal buys {len(buys)} (SPLIT rows are not buys), episodes {len(rows)} "
          f"(gap {args.episode_gap} sessions, cut at every sale and at a re-buy that follows a non-re-buy)")

    types = _asset_types(r["ticker"] for r in rows)
    for r in rows:
        try:
            r["rule_a"] = eno.classify_call(
                {"ticker": r["ticker"], "rec_date": r["buy_date"]}, spy_close=spy_close,
                spx_close=spx_close, vix_close=vix_close, trend_fn=trend_fn)["rule_a"]
        except Exception:
            r["rule_a"] = "unknown"
        r["asset_type"] = types.get(r["ticker"], "unknown")

    print()
    pre_registered = rb.population_ok(args.episode_gap, since)
    for line in rb.check_lines(res, show_criteria=pre_registered):
        print(line)
    print()
    for line in rb.verdict_for(res, episode_gap=args.episode_gap, since=since,
                               counted_read=counted, confirming=args.confirming_read):
        print(line)
    for line in rb.exploratory_lines(buys, rows, rows, cls["lots"], cls["same_day_pairs"]):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

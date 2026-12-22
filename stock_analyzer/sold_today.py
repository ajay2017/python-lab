"""Which tickers were SOLD on a given ET trading day — the one shared rule.

A just-exited position must never immediately re-surface as a BUY the same
day: the exit advisor stops watching a ticker the moment it leaves the
portfolio, so nothing downstream remembers the exit unless it is read back
from the trade log. Three surfaces need that memory — the Daily Brief's
new-pick / add-to-winner block (`daily_briefing`), the 📋 Watchlist page's
ENTER NOW card, and the cron's "Ready to Enter" email
(`headless_alert_engine.compute_watchlist_entries`) — and they must agree on
what "sold today" means (America/New_York date of `traded_at`, `action ==
SELL`), so the parsing lives here once.

Three-state return, because two of the three callers decide differently on
"couldn't check" than on "checked, nothing sold":
  None   — the trade log is unavailable or unparseable (offline sentinel)
  set()  — read fine, no SELL today
  {...}  — the upper-cased tickers with a SELL today

Pure: no I/O, no Streamlit.
"""
from __future__ import annotations

from datetime import date

import pandas as pd

_REQUIRED_COLUMNS = ("traded_at", "action", "ticker")


def _et_trade_dates(trades_df):
    """(UTC timestamps, America/New_York dates) of `traded_at` -- the ONE
    "what ET day is this trade" rule, shared with `daily_budget` so the two
    can never disagree on "today". May raise; callers own their fail-safe."""
    traded_at = pd.to_datetime(trades_df["traded_at"], utc=True, errors="coerce",
                               format="ISO8601")
    return traded_at, traded_at.dt.tz_convert("America/New_York").dt.date


def tickers_sold_on(trades_df, day: date) -> "set[str] | None":
    if trades_df is None:
        return None
    if getattr(trades_df, "empty", True):
        # An empty but readable trade log genuinely has no SELL today.
        # (`load_trades_or_none` returns None — not an empty frame — on a
        # failed read, so an empty frame here is a real empty log.)
        return set()
    if any(c not in trades_df.columns for c in _REQUIRED_COLUMNS):
        return None
    try:
        _, traded_date = _et_trade_dates(trades_df)
        mask = (trades_df["action"].astype(str).str.upper() == "SELL") & (traded_date == day)
        return {
            str(t).strip().upper() for t in trades_df.loc[mask, "ticker"]
            if pd.notna(t) and str(t).strip()
        }
    except Exception:
        return None


def shares_sold_between(trades_df, first: date, last: date) -> "dict[str, float | None] | None":
    """Shares SOLD per ticker on the ET trading days `first`..`last` inclusive
    (RiskOffRepeatsAfterLog C1: the risk-off trim is netted against these).

    Same three states as `tickers_sold_on`: None = the log is unavailable or unparseable;
    {} = read fine, no SELL in the window; {T: n} = whole or fractional shares sold, summed
    over every SELL of T in the window. A SELL row whose count can't be read (no `shares`
    column, NaN, non-numeric, or not above zero) makes that ticker's value None ("sold,
    count unknown"); None wins over a number for the same ticker."""
    if trades_df is None:
        return None
    if getattr(trades_df, "empty", True):
        return {}
    if any(c not in trades_df.columns for c in _REQUIRED_COLUMNS):
        return None
    try:
        _, traded_date = _et_trade_dates(trades_df)
        mask = ((trades_df["action"].astype(str).str.upper() == "SELL")
                & (traded_date >= first) & (traded_date <= last))
        rows = trades_df.loc[mask]
        shares = (pd.to_numeric(rows["shares"], errors="coerce")
                  if "shares" in rows.columns else None)
        out: "dict[str, float | None]" = {}
        for i, t in enumerate(rows["ticker"]):
            if pd.isna(t) or not str(t).strip():
                continue
            key = str(t).strip().upper()
            n = None
            if shares is not None:
                v = shares.iloc[i]
                if pd.notna(v) and float(v) > 0:
                    n = float(v)
            if n is None:
                out[key] = None
            elif key not in out:
                out[key] = n
            elif out[key] is not None:
                out[key] = out[key] + n
        return out
    except Exception:
        return None


def net_shares_sold_between(trades_df, first: date, last: date) -> "dict[str, float | None] | None":
    """Net shares SOLD per ticker on the ET trading days `first`..`last` inclusive: the SELLs
    `shares_sold_between` counts, less the BUYs of the same ticker in the same window (RiskOffRepeats
    carry-the-rest, owner 2026-12-22: sell 5 / buy 2 = sold 3; a same-day buy-back is no sale).

    Same three states as `shares_sold_between`. Per ticker with a SELL in the window:
      None   an unknown SELL count (it wins, as there);
      0.0    a BUY count that can't be read (a buy of unknown size might offset the whole sale:
             nothing is counted as sold), or BUYs that cover the SELLs (never negative);
      n > 0  SELLs less BUYs.
    A ticker with BUYs only is absent."""
    sold = shares_sold_between(trades_df, first, last)
    if not sold:
        return sold
    try:
        _, traded_date = _et_trade_dates(trades_df)
        mask = ((trades_df["action"].astype(str).str.upper() == "BUY")
                & (traded_date >= first) & (traded_date <= last))
        rows = trades_df.loc[mask]
        shares = (pd.to_numeric(rows["shares"], errors="coerce")
                  if "shares" in rows.columns else None)
        bought: "dict[str, float | None]" = {}
        for i, t in enumerate(rows["ticker"]):
            if pd.isna(t) or not str(t).strip():
                continue
            key = str(t).strip().upper()
            n = None
            if shares is not None:
                v = shares.iloc[i]
                if pd.notna(v) and float(v) > 0:
                    n = float(v)
            if n is None:
                bought[key] = None
            elif key not in bought:
                bought[key] = n
            elif bought[key] is not None:
                bought[key] = bought[key] + n
        out: "dict[str, float | None]" = {}
        for key, s in sold.items():
            if s is None:
                out[key] = None
            elif key in bought:
                out[key] = 0.0 if bought[key] is None else max(0.0, s - bought[key])
            else:
                out[key] = s
        return out
    except Exception:
        return None

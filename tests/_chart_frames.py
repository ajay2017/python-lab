"""Chart fixtures shared by the suites whose Grow Today candidates must carry a READABLE own chart.

D1 C3: while the S&P 500 trend reads clear, `build_daily_briefing` turns the own-chart slot gate on,
and a candidate with no readable daily history is an abstention (`deterioration_unread_picks`), never
a pick. A suite that runs the clear-trend path through `build_daily_briefing` therefore gives its
candidates a chart that reads CLEAR (`with_clear_charts`). Plain data helpers: no tests here.
"""
from __future__ import annotations

import pandas as pd

TODAY = pd.Timestamp("2026-10-15").date()          # the golden day (Thu 2026-10-15)

YOUNG_READ = {"state": "young", "why": None, "sma": None, "peak": None, "peak_session": None,
              "atr": None, "below_ma_count": None, "n_bars": 10, "as_of": "2026-10-15"}


def frame(n=70, level=100.0, end="2026-10-14", partial_today=None):
    """`n` completed sessions flat at `level` ending the day before the golden day (SMA 100, peak
    100, ATR 1.0, so the EXIT line is the base 12%). `partial_today` appends a bar dated that day."""
    idx = pd.bdate_range(end=end, periods=n)
    c = pd.Series([level] * n, index=idx, dtype=float)
    df = pd.DataFrame({"Open": c, "High": c + 0.5, "Low": c - 0.5, "Close": c})
    if partial_today is not None:
        df.loc[pd.Timestamp(TODAY)] = [partial_today, partial_today + 0.5, partial_today - 0.5,
                                       partial_today]
    return df


def clear_df():
    """A chart that reads CLEAR at a price near 100."""
    return frame()


def with_clear_df(composites, df=None):
    """`composites` with a readable, clear chart on every bundle (never mutates the input)."""
    return {t: {**b, "df": (clear_df() if df is None else df)} for t, b in composites.items()}


def with_clear_charts(s):
    """A golden scenario dict with a clear chart on every composite and every ETF candidate bundle.
    Each chart is flat AT THE CANDIDATE'S OWN PRICE (the scanner row's, default 50.0 as in
    `_scanner_df`; a mover's; an ETF bundle's `current_price`), so no name reads a drop."""
    out = dict(s)
    px = {str(r["ticker"]): float(r.get("price", 50.0)) for r in (s.get("rows") or [])}
    px.update({str(m["ticker"]): float(m["price"]) for m in (s.get("movers") or [])})
    out["composites"] = {t: {**b, "df": frame(level=px.get(str(t), 100.0))}
                         for t, b in s["composites"].items()}
    if s.get("etf"):
        out["etf"] = [{**c, "bundle": {**c["bundle"],
                                       "df": frame(level=float(c["bundle"].get("current_price")
                                                               or 100.0))}}
                      for c in s["etf"]]
    return out

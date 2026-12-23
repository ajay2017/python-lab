"""The one network read of the market trend (F-319 inputs), shared by every caller.

``fetch(as_of)`` downloads the two indices and the sector funds up to the as-of
close and runs ``market_trend.compute_trend``. It RAISES on an empty download or
an unreadable result, so a caching wrapper (app.py's ``st.cache_data``) never
stores a failure for the hour. ``fetch_or_none(as_of)`` turns the failure into
None (= couldn't read; never an empty-looking result) for the callers that want
a three-state answer: the cron lanes and the trend hold.

Moved verbatim from app.py's ``_trend_result_ok`` (entry-holds Batch A1, A1-1)
so the dock tiles, 🌐 Macro, the banner and the entry hold read ONE source. This
module decides nothing: no threshold, no gate. It needs the network (yfinance),
so it is not a gate file; the decision lives in ``trend_hold`` / ``entry_regime``.
"""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

from stock_analyzer import market_trend


class TrendUnread(RuntimeError):
    """The trend couldn't be computed from a download. ``cause`` (IndexReadMissingSession C4)
    is ``index_move.trend_cause``'s dict when the S&P 500 has no close ON the as-of session,
    else None. Still a RuntimeError, so a caching wrapper never stores the failure."""

    def __init__(self, msg, cause=None):
        super().__init__(msg)
        self.cause = cause


def fetch(as_of: date) -> dict:
    """One batch download of the indices + sector funds up to the as-of close, then
    market_trend.compute_trend. RAISES on an empty download or an unreadable result
    (``TrendUnread`` when the result isn't computable, carrying the cause when it is a
    missing S&P 500 as-of close). `as_of` is a date (the last completed NYSE session)."""
    import yfinance as yf
    from stock_analyzer.data import _retry
    from stock_analyzer import yf_watch
    raw = _retry(
        yf_watch.watched("market_trend", yf.download), market_trend.trend_symbols(),
        start=market_trend.history_start(as_of).isoformat(),
        end=(as_of + timedelta(days=1)).isoformat(),  # end is exclusive: no partial bar for today
        auto_adjust=True, progress=False, threads=True,
    )
    if raw is None or raw.empty:
        raise RuntimeError("empty download")
    close = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw[["Close"]]
    res = market_trend.compute_trend(close, as_of=as_of)
    if res is None:
        from stock_analyzer import index_move        # lazy: pulls in the provider package
        raise TrendUnread("trend not computable from the download",
                          cause=index_move.trend_cause(close, as_of))
    return res


def fetch_or_none(as_of: date) -> "dict | None":
    """``fetch`` with any failure turned into None (couldn't read). Never raises."""
    try:
        return fetch(as_of)
    except Exception as _e:   # noqa: BLE001 - a failed read is None, never a crash
        print(f"[market_trend] trend read failed for {as_of}: {type(_e).__name__}: {_e}")
        return None


def fetch_read(as_of: date) -> dict:
    """``{"result", "cause"}``: ``result`` is ``fetch``'s dict, or None when the trend couldn't
    be read; ``cause`` is ``index_move.trend_cause``'s dict when the S&P 500 has no close ON
    ``as_of`` (the one failure we can prove), else None. Never raises. ``fetch_or_none`` is
    unchanged (its callers don't show a cause)."""
    try:
        return {"result": fetch(as_of), "cause": None}
    except TrendUnread as _e:
        print(f"[market_trend] trend read failed for {as_of}: {type(_e).__name__}: {_e}")
        return {"result": None, "cause": _e.cause}
    except Exception as _e:   # noqa: BLE001 - a failed read is None, never a crash
        print(f"[market_trend] trend read failed for {as_of}: {type(_e).__name__}: {_e}")
        return {"result": None, "cause": None}

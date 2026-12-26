"""
yfinance provider — the default primary source.

This is the existing yfinance fetch logic lifted verbatim out of `data.py` and
placed behind the `DataProvider` interface. Behaviour is intentionally
IDENTICAL to the pre-provider code (same retry/backoff, same api_health
recording under the "yahoo_finance" source, same canonical return shapes), so
introducing the seam is a no-op until the orchestrator wires in other
providers. See `base.py` for the canonical schemas.
"""

import math
import time
import concurrent.futures
from datetime import datetime, timedelta
import yfinance as yf
from yfinance.const import _BASE_URL_ as _YF_BASE_URL
from yfinance.data import YfData as _YfData
import pandas as pd
import pytz

from stock_analyzer import api_health as _ah
from stock_analyzer.constants import (
    DATA_YF_REQUEST_TIMEOUT_SEC, NYSE_HOLIDAYS, NEWS_SEARCH_FETCH_COUNT,
)
from stock_analyzer import news_feed as _nf
from stock_analyzer import yf_watch
from stock_analyzer import earnings_date as _earnings_date
from stock_analyzer.providers._util import classify_error
from stock_analyzer.providers.base import (
    DataProvider, ProviderUnavailable,
    CAP_LIVE_PRICE, CAP_HISTORY, CAP_BUNDLE, CAP_INDICES, CAP_RISK_FREE,
)

_ET = pytz.timezone("America/New_York")


def _is_trading_day(d) -> bool:
    """True if `d` is a regular NYSE session day. Duplicated from
    `stock_analyzer.data.is_trading_day` rather than imported — `data.py`
    imports THIS module, so importing `data` back here would cycle. Same
    NYSE_HOLIDAYS source underneath, so the two can't drift on which days
    count."""
    return d.weekday() < 5 and d.isoformat() not in NYSE_HOLIDAYS

def _prior_trading_day(d):
    """The NYSE trading day immediately before `d`: the first trading day found walking back
    from d - 1 (bounded, so a long outage can't loop). None when none is found in the bound.
    Uses this module's own `_is_trading_day` (the same calendar as the stale-bar guard)."""
    for _ in range(10):
        d = d - timedelta(days=1)
        if _is_trading_day(d):
            return d
    return None


def _is_prior_session(prior, last) -> bool:
    """True when `prior` is the trading day immediately before `last`."""
    p = _prior_trading_day(last)
    return p is not None and p == prior


_INDICES = [
    ("^DJI",  "DOW",     "Dow Jones"),
    ("^GSPC", "S&P 500", "S&P 500"),
    ("^IXIC", "NASDAQ",  "Nasdaq Comp"),
]
# Public: the tile short names the dock's Markets tab expects (M2 C1 IndexTileVanishes),
# so the strip can name a tile `market_indices` dropped instead of silently omitting it.
INDEX_SHORTS = tuple(short for _, short, _ in _INDICES)


def _call_with_timeout(fn, args, kwargs, timeout: float):
    """Run fn in a worker thread, bounded by a wall-clock `timeout` (seconds).

    yfinance exposes no request-level timeout, so a TCP-level hang would block
    until the OS socket timeout (minutes) or — in the headless cron — the 15-min
    job kill. Bounding each call lets the orchestrator fail over (Finnhub for live
    prices) instead. On breach we ABANDON the worker (shutdown(wait=False)) rather than
    block on it — a hung socket would make wait=True re-block here; the orphaned
    thread dies with the process / OS socket timeout. Exceptions raised inside fn
    (e.g. a 429) propagate unchanged via .result(), so the retry logic below still
    sees them.
    """
    ex = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        return ex.submit(fn, *args, **kwargs).result(timeout=timeout)
    finally:
        ex.shutdown(wait=False)


def _retry(fn, *args, retries: int = 3, backoff: float = 1.0, **kwargs):
    """Retry fn on Yahoo Finance 429 / rate-limit errors with linear backoff.

    Backoff is intentionally small (default 1.0s, sleep = backoff * attempt+1
    so total wait <= ~3s across all retries). Each attempt is wrapped in a
    wall-clock timeout (DATA_YF_REQUEST_TIMEOUT_SEC) since yfinance has no
    request-level timeout knob and could otherwise hang on a TCP-level failure.
    A timeout is NOT retried (it already waited the full budget — retrying just
    multiplies the stall); it is recorded and raised so the orchestrator fails
    over. Other non-rate-limit exceptions also raise immediately; only 429-style
    errors sleep and retry.
    """
    for attempt in range(retries):
        try:
            return _call_with_timeout(fn, args, kwargs, DATA_YF_REQUEST_TIMEOUT_SEC)
        except concurrent.futures.TimeoutError:
            _ah.record("yahoo_finance", "error", msg=f"timeout >{DATA_YF_REQUEST_TIMEOUT_SEC}s")
            raise
        except Exception as exc:
            ev = classify_error(exc)
            _ah.record("yahoo_finance", ev, msg=str(exc)[:120])
            if ev == "rate_limit" and attempt < retries - 1:
                time.sleep(backoff * (attempt + 1))
                continue
            raise


class YFinanceProvider(DataProvider):
    name = "yahoo_finance"
    capabilities = frozenset({
        CAP_LIVE_PRICE, CAP_HISTORY, CAP_BUNDLE, CAP_INDICES, CAP_RISK_FREE,
    })

    # yfinance needs no key — always configured.
    def is_configured(self) -> bool:
        return True

    # ── History ──────────────────────────────────────────────────────────────
    def price_history(self, ticker: str, period: str = "6mo") -> pd.DataFrame:
        def _fetch():
            df = yf.Ticker(ticker).history(period=period)
            df.index = pd.to_datetime(df.index)
            # Strip NaN-Close bars at the boundary so every consumer of this frame
            # sees the same invariant as the FMP path (fmp_provider.price_history)
            # and the indicator layer — a NaN Close is truthy and has slipped past
            # max()/.iloc[-1]/$-format guards on the live path before.
            if "Close" in df.columns:
                df = df[df["Close"].notna()]
            return df
        return _retry(_fetch)

    def price_history_unadjusted(self, ticker: str, period: str) -> pd.DataFrame:
        """OHLCV with `auto_adjust=False`: yfinance 1.3.0 then leaves Open / High /
        Low / Close as Yahoo's raw chart values (split-adjusted, dividend-
        UNadjusted) and keeps a separate "Adj Close"; `auto_adjust=True` (the
        default `price_history` uses) overwrites OHLC with Adj-scaled values, so
        every ex-dividend date re-adjusts all past closes. The held stop needs
        history that doesn't move after the fact. Same frame shape and NaN-Close
        strip as `price_history`; raises on a transport failure like it."""
        def _fetch():
            df = yf.Ticker(ticker).history(period=period, auto_adjust=False)
            df.index = pd.to_datetime(df.index)
            if "Close" in df.columns:
                df = df[df["Close"].notna()]
            return df
        return _retry(_fetch)

    def session_range_unadjusted(self, ticker: str, session_date) -> dict | None:
        """{"low", "high"} of the session dated `session_date` (an ET `date`), or
        None. Yahoo can publish a session's High / Low before (or without) its
        Close, and `price_history` / `price_history_unadjusted` strip every NaN-Close
        bar, so a bought-today fill can't be range-checked from them. This fetch
        keeps such rows and ignores Close entirely. Yahoo only, on the same
        split-adjusted, dividend-unadjusted basis as `price_history_unadjusted`
        (`auto_adjust=False`). It reads a 5-day window, so it only covers the last
        ~5 sessions. The row's date is its ET session date (tz-aware index converted
        to America/New_York; tz-naive taken as exchange-local, as held_stop does);
        several matching rows give the min Low / max High. None when there is no
        matching row or the Low / High aren't finite, positive and ordered. A
        transport failure raises like `price_history_unadjusted`."""
        def _fetch():
            return yf.Ticker(ticker).history(period="5d", auto_adjust=False)
        df = _retry(_fetch)
        if df is None or len(df) == 0 or "Low" not in df.columns or "High" not in df.columns:
            return None
        idx = pd.DatetimeIndex(pd.to_datetime(df.index))
        if idx.tz is not None:
            idx = idx.tz_convert(_ET).tz_localize(None)
        rows = df[idx.normalize() == pd.Timestamp(session_date)]
        if len(rows) == 0:
            return None
        lo, hi = rows["Low"].min(), rows["High"].max()
        try:
            lo, hi = float(lo), float(hi)
        except (TypeError, ValueError):
            return None
        if not (math.isfinite(lo) and math.isfinite(hi)) or lo <= 0 or hi <= 0 or lo > hi:
            return None
        return {"low": lo, "high": hi}

    def historical_close(self, ticker: str, start, end) -> float | None:
        """First close on/after `start` within [start, end] — an arbitrary
        historical window (unlike price_history's period-relative-to-today),
        used to anchor a Research Scorecard analyst-coverage row to its
        article_date. Never raises for "no data found"; only a genuine
        transport failure propagates (caught by the failover orchestrator)."""
        def _fetch():
            df = yf_watch.watched("historical_close", yf.download)(
                ticker, start=str(start), end=str(end),
                auto_adjust=True, progress=False, multi_level_index=False,
            )
            if df is None or df.empty or "Close" not in df.columns:
                return None
            price = float(df["Close"].iloc[0])
            if price != price or price <= 0:   # NaN guard (NaN != NaN)
                return None
            return price
        return _retry(_fetch)

    # ── News (yf.Search, filtered) ────────────────────────────────────────────
    def search_news(self, ticker: str, now_ts: float | None = None,
                    keep: int | None = _nf.NEWS_KEEP_PER_TICKER) -> tuple[list, str]:
        """(items, news_status) for one ticker. Never raises. `status` is `ok` /
        `none` / `error` -- see stock_analyzer/news_feed.py. A response with NO
        `news` key (the retired-endpoint 404 shape) is `error`, not `none`.
        Each fetch is recorded under api_health's "yahoo_news" source (🩺 check ③):
        success when the response had a `news` key (ok/none), error otherwise."""
        items, status, _names = self.search_news_with_names(ticker, now_ts, keep)
        return items, status

    def search_news_with_names(self, ticker: str, now_ts: float | None = None,
                               keep: int | None = _nf.NEWS_KEEP_PER_TICKER
                               ) -> tuple[list, str, list]:
        """`search_news` plus the company names the same Search response carries for
        this ticker (feeds the headline-relevance filter). `status` is computed on
        the tagged items exactly as `search_news` does."""
        items, status, names = self._search_news_fetch(ticker, now_ts, keep)
        if status == _nf.NEWS_STATUS_ERROR:
            _ah.record("yahoo_news", "error", "no `news` key / non-200 / exception")
        else:
            _ah.record("yahoo_news", "success")
        return items, status, names

    def _search_news_fetch(self, ticker: str, now_ts: float | None = None,
                           keep: int | None = _nf.NEWS_KEEP_PER_TICKER
                           ) -> tuple[list, str, list]:
        try:
            # NOT yf.Search: its fetch goes through YfData.cache_get, an lru_cache on a
            # process-wide singleton, so a long-lived process (the Railway app) would
            # serve each ticker's FIRST response -- error-shaped ones included -- for
            # its whole life. Issue the same GET through the uncached YfData.get
            # (same shared session + crumb). Params mirror yfinance 1.3.0 Search.search().
            params = {
                "q": ticker,
                "quotesCount": 1,
                "enableFuzzyQuery": False,
                "newsCount": NEWS_SEARCH_FETCH_COUNT,
                "quotesQueryId": "tss_match_phrase_query",
                "newsQueryId": "news_cie_vespa",
                "listsCount": 0,
                "enableCb": False,
                "enableNavLinks": False,
                "enableResearchReports": False,
                "enableCulturalAssets": False,
                "recommendedCount": 0,
            }
            # Search defaults to a 30s timeout but runs inside the bundle's single
            # DATA_YF_REQUEST_TIMEOUT_SEC budget: a slow news call must time out
            # well before it, or it would fail the WHOLE bundle (-> last-saved-copy fallback).
            r = _YfData().get(
                url=f"{_YF_BASE_URL}/v1/finance/search", params=params,
                timeout=max(1, DATA_YF_REQUEST_TIMEOUT_SEC // 4),
            )
            if getattr(r, "status_code", 200) != 200:
                return [], _nf.NEWS_STATUS_ERROR, []
            # Raw parsed JSON with a missing `news` key intact (the retired-endpoint
            # 404 shape is `{"message": "Not Found"}`) -> status "error", not "none".
            resp = r.json()
            kept = _nf.filter_search_news(resp.get("news") if isinstance(resp, dict) else None,
                                          ticker, now_ts, keep=keep)
            return kept, _nf.search_news_status(resp, kept), _nf.search_quote_names(resp, ticker)
        except Exception:
            return [], _nf.NEWS_STATUS_ERROR, []

    # ── Bundle (history + info + news + earnings + revisions) ─────────────────
    def bundle(self, ticker: str, period: str = "6mo") -> dict:
        """Single yf.Ticker session — fetches history, info, news and earnings in one go."""
        def _fetch():
            t = yf.Ticker(ticker)
            hist = t.history(period=period)
            hist.index = pd.to_datetime(hist.index)
            if "Close" in hist.columns:        # same NaN-Close boundary strip as price_history
                hist = hist[hist["Close"].notna()]
            info = {}
            try:
                info = t.info or {}
                # yfinance's .info is lazy-loaded and occasionally returns a sparse
                # dict on the first call (missing industry / marketCap / longBusinessSummary).
                # A single retry against a fresh Ticker handle resolves this for most
                # tickers without forcing a slow retry on every call.
                if info and not info.get("longBusinessSummary") and not info.get("industry"):
                    try:
                        info_retry = yf.Ticker(ticker).info or {}
                        if info_retry.get("longBusinessSummary") or info_retry.get("industry"):
                            info = info_retry
                    except Exception:
                        pass
            except Exception:
                pass
            # News: yfinance's Ticker.news hit a Yahoo endpoint that now answers a
            # silent 404, so the feed comes from yf.Search filtered on relatedTickers
            # (docs/plans/news-feed-restore.md). Its own try: a news error never fails
            # or retries the bundle -- it just reads news_status == "error".
            # keep=None: every relevantly-TAGGED item (<= NEWS_SEARCH_FETCH_COUNT) so the
            # bundle loader's relevance filter runs BEFORE the per-ticker cap.
            news, news_status, news_names = self.search_news_with_names(ticker, keep=None)
            earnings = None
            # earnings_status (docs/plans/entry-fail-closed.md C1; read by
            # buy_check_state.earnings_state, nothing holds on it yet). Shapes seen
            # by the 2026-11-25 P0 probe: a dated stock -> dict with a dated
            # "Earnings Date" list; a fresh IPO -> dict whose "Earnings Date" is []
            # ("no_date": Yahoo answered, nothing announced); ETFs and a bogus
            # symbol -> a bare {} (ETFs are n/a by asset_type in earnings_state,
            # so a bare {} on a stock reads "failed"). Starts "failed": a non-dict,
            # a raise (incl. a non-subscriptable `dates`) or an unparseable first
            # date never reaches the assignments below. An unparseable first date
            # is "failed", not "no_date": Yahoo gave a value we can't read, which
            # is not the same as announcing nothing.
            earnings_status = "failed"
            # earnings_dates (buy-check C3a): EVERY parseable date Yahoo lists (it can
            # hold a [past, future] estimated range), sorted unique ISO strings, for
            # `earnings_date.resolve`. `earnings` above keeps the first date as before.
            earnings_dates = []
            try:
                cal = t.calendar
                if isinstance(cal, dict):
                    dates = cal.get("Earnings Date") or cal.get("earningsDate")
                    if dates:
                        earnings = str(dates[0])[:10]
                        try:
                            earnings_dates = _earnings_date.yahoo_dates(list(dates))
                        except Exception:
                            earnings_dates = []
                        try:
                            datetime.strptime(earnings, "%Y-%m-%d")
                            earnings_status = "date"
                        except ValueError:
                            pass
                    elif "Earnings Date" in cal or "earningsDate" in cal:
                        earnings_status = "no_date"
            except Exception:
                pass

            revisions = {}
            try:
                upg = t.upgrades_downgrades
                if upg is not None and not upg.empty:
                    upg = upg.copy()
                    window_days = 90
                    try:
                        upg.index = pd.to_datetime(upg.index, utc=True)
                        cutoff = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=90)
                        recent = upg[upg.index >= cutoff]
                    except Exception:
                        recent = upg.head(20)
                        window_days = None  # undated fallback: not a 90-day window
                    actions = recent["Action"].str.lower() if not recent.empty else pd.Series([], dtype=str)
                    ups   = int(actions.isin(["up", "init"]).sum())
                    downs = int((actions == "down").sum())
                    maint = int(actions.isin(["main", "reit"]).sum())
                    revisions = {
                        "upgrades_90d":   ups,
                        "downgrades_90d": downs,
                        "maintained_90d": maint,
                        "net":            ups - downs,
                        "window_days":    window_days,
                        "latest": [
                            {
                                "firm":       str(row.get("Firm", "")),
                                "to_grade":   str(row.get("ToGrade", "")),
                                "from_grade": str(row.get("FromGrade", "")),
                                "action":     str(row.get("Action", "")),
                            }
                            for _, row in upg.head(5).iterrows()
                        ],
                    }
            except Exception:
                pass

            return {
                "history": hist, "info": info, "news": news,
                "news_status": news_status, "news_names": news_names,
                "earnings": earnings, "earnings_status": earnings_status,
                "earnings_dates": earnings_dates,
                "revisions": revisions,
            }

        result = _retry(_fetch)
        _ah.record("yahoo_finance", "success")
        return result

    def info(self, ticker: str) -> dict:
        """Lightweight .info fetch (no history) — backs data.fetch_financials."""
        return _retry(lambda: yf.Ticker(ticker).info or {})

    def next_earnings(self, ticker: str) -> str | None:
        """Light next-earnings-date fetch (yf.Ticker.calendar, no history/info) —
        'YYYY-MM-DD' or None. Lets Catalyst Watch cover universe names cheaply
        when the FMP market-wide calendar isn't available, without the full bundle.
        Buy-check C3a: the EARLIEST listed date on or after today (ET), never a date that
        has passed (Yahoo keeps a past one on file for weeks); None when there is none."""
        def _fetch():
            cal = yf.Ticker(ticker).calendar
            if isinstance(cal, dict):
                dates = cal.get("Earnings Date") or cal.get("earningsDate")
                if dates:
                    today_iso = datetime.now(_ET).date().isoformat()
                    future = [d for d in _earnings_date.yahoo_dates(list(dates))
                              if d >= today_iso]
                    return future[0] if future else None
            return None
        try:
            return _retry(_fetch)
        except Exception:
            return None

    # ── Market indices ────────────────────────────────────────────────────────
    def market_indices(self) -> list[dict]:
        try:                                    # lazy: measurement only (IndexBarLag);
            from stock_analyzer import index_bar  # an import failure never breaks the read
        except Exception:
            index_bar = None
        try:                                    # lazy (data imports the providers): the
            from stock_analyzer import index_move  # one-session guard (IndexReadMissingSession)
        except Exception:
            index_move = None
        results = []
        gapped: dict = {}                       # short -> missing sessions, for the raise below
        try:
            tickers = [t for t, _, _ in _INDICES]
            raw = _retry(
                yf_watch.watched("market_indices", yf.download), tickers,
                period="2d", auto_adjust=True, progress=False, threads=True,
            )
            close = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw[["Close"]]
            _now = datetime.now(_ET)
            _expected = index_bar.expected_session(_now) if index_bar else None
            for ticker, short, full in _INDICES:
                try:
                    if ticker not in close.columns:
                        # Don't silently fall back to the first column — that would
                        # re-label one index's prices as another (e.g. NASDAQ shown
                        # as DOW). Skip; the batch-level success/empty is recorded
                        # after the loop. No per-index "empty" record — it polluted
                        # the circuit-breaker counters (M7).
                        continue
                    col = close[ticker].dropna()
                    # A day move is exactly ONE session: the last two valid bars must be
                    # adjacent NYSE sessions (index_move.one_session_move). A one-bar series
                    # or a pair with a session missing between them has no move: omit the row
                    # rather than make up a 0.0% move or label a multi-day move as today's (a
                    # missing S&P row reads as tone_available False, which holds new buys --
                    # buy-check C4b). The same module failing to import fails the row closed.
                    if index_move is None:
                        continue
                    mv = index_move.one_session_move(col.index, col.values, _expected,
                                                     today=_now.date())
                    if not mv["ok"]:
                        gapped[short] = mv["missing"]
                        continue
                    price  = mv["price"]
                    prev   = mv["prev"]
                    change = price - prev
                    change_pct = change / prev * 100 if prev else 0.0
                    _bar = mv["bar_session"]
                    _bar_iso = _bar.isoformat() if _bar is not None else None
                    _prev_bar = mv["prev_session"]
                    results.append({
                        "short":      short,
                        "full":       full,
                        "price":      price,
                        "change":     change,
                        "change_pct": round(change_pct, 2),
                        "fetched_at": datetime.now(_ET).strftime("%H:%M ET"),
                        # ET session date of the last bar (IndexBarLag, measurement only)
                        "bar_session": _bar_iso,
                        # ET session date of the bar the move is measured from (additive)
                        "prev_bar_session": _prev_bar.isoformat() if _prev_bar is not None else None,
                    })
                except Exception:
                    continue
        except Exception as _e:
            _ah.record("yahoo_finance", "error", msg=str(_e)[:80])
        if results and index_bar is not None:
            try:
                _lag = index_bar.lag_line(results, datetime.now(_ET))
                if _lag is not None:
                    print(_lag)
            except Exception:
                pass
        if results:
            _ah.record("yahoo_finance", "success")
        else:
            _ah.record("yahoo_finance", "empty")
        # AFTER the try/except above (its own `except Exception` would swallow this raise and
        # record "error"): no row at all and at least one index skipped for a gap raises the
        # typed cause, a ProviderUnavailable, so the orchestrator and every consumer treat it
        # exactly like any other failed index read.
        if not results and gapped and index_move is not None:
            raise index_move.IndexMoveGap(gapped)
        return results

    # ── Live prices (batch) ─────────────────────────────────────────────────
    def live_prices(self, tickers: list[str]) -> dict[str, dict]:
        results = {}
        if not tickers:
            return results
        try:
            raw = _retry(
                yf_watch.watched("live_prices", yf.download), tickers,
                # auto_adjust=False: `Close` stays split-adjusted but dividend-UNadjusted
                # (an extra `Adj Close` column holds the adjusted series), so prev_close /
                # change_pct sit on the same raw basis as Finnhub's pc / dp. With
                # auto_adjust=True an ex-dividend session's prev_close differed from
                # Finnhub's by the dividend and read as a false cross-check dispute.
                # `raw["Close"]` below still selects the raw close (XcheckBuyHold C0 R1).
                period="2d", auto_adjust=False, progress=False, threads=True,
            )
            close = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw[["Close"]]
            for t in tickers:
                try:
                    if t not in close.columns:
                        # Same trap as market_indices: a missing ticker would
                        # silently inherit the first column's prices, writing e.g.
                        # NVDA prices under INTC. Skip the ticker. Do NOT record a
                        # per-ticker "empty" health event — a few missing names in an
                        # otherwise-good batch is a coverage gap, not a provider fault;
                        # per-ticker records polluted the circuit-breaker counters and
                        # could keep a healthy source "red" (M7). One batch-level
                        # success/empty is recorded after the loop.
                        continue
                    col = close[t].dropna()
                    if len(col) < 1:
                        continue
                    price = float(col.iloc[-1])
                    # prev_close: None when only one bar is available (can't know the
                    # prior close) rather than falling back to the live price — a
                    # fabricated prev==price disarms the cross-check's strict
                    # settled-close leg and reports a false 0.0% day-change (M2).
                    prev  = float(col.iloc[-2]) if len(col) >= 2 else None
                    # prev_close: also None when the batch's last bar is stale by a
                    # full session on an actual trading day. yfinance's daily-bar
                    # publish can lag Finnhub's real-time rollover right around the
                    # open, so col still ends at yesterday's bar while Finnhub has
                    # already moved "prior close" forward — col.iloc[-2] is then TWO
                    # sessions back, not one, and the strict prev-close cross-check
                    # misreads a real day-over-day move as sources disagreeing
                    # (2026-08-31: APP/CRM/DELL/MSFT/NVDA/SHOP/UBER/WDAY all fired a
                    # false "Price unverified" alarm this way). On a non-trading day
                    # (weekend/holiday) the last bar legitimately IS the prior
                    # session, so the bar is expected to be the last trading day's
                    # (see `_expected` below), not today's.
                    # Computed once, for both the prev blank below and the record's
                    # `bar_stale` flag (XcheckBuyHold C0 R2): the orchestrator skips the live
                    # cross-check leg for a stale bar, since "price" is then yesterday's close.
                    _today = datetime.now(_ET).date()
                    _bar_date = col.index[-1].date()
                    # The session the last bar SHOULD be: today on a trading day, else the
                    # trading day before today (an off-day visit expects the last session, so a
                    # dropped last-session row reads stale too). Nothing found in the bounded
                    # walk-back = stale: it fails to unchecked.
                    _expected = _today if _is_trading_day(_today) else _prior_trading_day(_today)
                    _bar_stale = bool(_expected is None or _bar_date < _expected)
                    if prev is not None and _bar_stale:
                        prev = None
                    # prev_close: also None when the bar before the last is not the trading day
                    # immediately before it. A row Yahoo dropped (the 2026-12-22 hole) leaves
                    # col.iloc[-2] two sessions back, and the strict prev-close leg would then
                    # compare two different sessions against Finnhub's one-session-back `pc`.
                    # Independent of `bar_stale` (XcheckBuyHold C0 same-class fix).
                    if prev is not None and not _is_prior_session(col.index[-2].date(), _bar_date):
                        prev = None
                    results[t] = {
                        "price":      round(price, 2),
                        "prev_close": round(prev, 2) if prev is not None else None,
                        "change_pct": round((price - prev) / prev * 100, 2) if prev else None,
                        "fetched_at": datetime.now(_ET).strftime("%H:%M:%S ET"),
                        "source":     "yahoo_finance",
                        "bar_date":   _bar_date.isoformat(),
                        "bar_stale":  _bar_stale,
                    }
                except Exception:
                    continue
        except Exception as _e:
            _ah.record("yahoo_finance", "error", msg=str(_e)[:80])
        if results:
            _ah.record("yahoo_finance", "success")
        else:
            _ah.record("yahoo_finance", "empty")
        return results

    # ── Risk-free rate (13-week T-bill ^IRX) ──────────────────────────────────
    def risk_free_rate(self) -> float:
        """Annualised risk-free rate from ^IRX. Raises ProviderUnavailable on
        any error so the orchestrator can fall back to the caller's default."""
        try:
            hist = _retry(lambda: yf.Ticker("^IRX").history(period="5d"))
            if hist is not None and not hist.empty:
                rate = round(float(hist["Close"].iloc[-1]) / 100, 4)
                # Sanity-bound: a bad/zero ^IRX close would feed a 0.0 / negative
                # risk-free rate into Sharpe / valuation math. Accept only a
                # plausible value (0 < r < 25%); otherwise fall through so the
                # orchestrator uses the caller's default rather than scoring on a
                # garbage rate.
                if 0 < rate < 0.25:
                    return rate
        except Exception as exc:
            raise ProviderUnavailable(str(exc)) from exc
        raise ProviderUnavailable("^IRX returned no / implausible data")

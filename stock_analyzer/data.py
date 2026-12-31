import yfinance as yf
import pandas as pd
from datetime import datetime, date, timedelta, timezone
import re
import pytz

from stock_analyzer import constants as _C
from stock_analyzer.providers.base import ProviderUnavailable
from stock_analyzer.providers.yfinance_provider import YFinanceProvider, _retry
from stock_analyzer.providers import orchestrator as _orch

_ET = pytz.timezone("America/New_York")

# Primary (yfinance) provider, used directly whenever the multi-source layer is
# OFF so behaviour is byte-for-byte the pre-provider code. When
# constants.DATA_MULTISOURCE_ENABLED is True, the public fetch_* functions route
# through `_orch` (failover chain yfinance → Finnhub (FMP left it 2026-10-27) + price cross-check).
_PRIMARY = YFinanceProvider()


def crosscheck_price(ticker: str, primary_price: float,
                     primary_prev_close: float | None = None) -> dict | None:
    """Deliberate single-ticker price cross-check (see orchestrator.crosscheck_price).
    Returns None when the layer is off so callers can guard on one truthiness check."""
    if not _C.DATA_MULTISOURCE_ENABLED:
        return None
    return _orch.crosscheck_price(ticker, primary_price, primary_prev_close)


def crosscheck_against(source: str, ticker: str, primary_price: float,
                       primary_prev_close: float | None = None) -> dict | None:
    """Deliberate single-ticker price cross-check against a NAMED independent
    source (see orchestrator.crosscheck_against) — for callers whose own
    primary reading isn't the live-price chain's configured primary (e.g.
    premarket.py's fast_info). Returns None when the layer is off."""
    if not _C.DATA_MULTISOURCE_ENABLED:
        return None
    return _orch.crosscheck_against(source, ticker, primary_price, primary_prev_close)


def crosscheck_prices(tickers: list[str]) -> dict[str, dict]:
    """Batch price cross-check for held positions (see orchestrator.crosscheck_batch).
    Returns {} when the layer is off."""
    if not _C.DATA_MULTISOURCE_ENABLED:
        return {}
    return _orch.crosscheck_batch(tickers)


def crosscheck_source_names() -> list[str]:
    """The two sources `crosscheck_batch` calls (the live-price primary and the validator, its
    `_live_price_providers()[0]` / `[1]`), so a caller can read their api_health `rate_limits`
    around one `crosscheck_prices` call (XcheckRateLimitCachedClean). `[]` when the layer is off
    or the chain can't be read."""
    if not _C.DATA_MULTISOURCE_ENABLED:
        return []
    try:
        return [p.name for p in _orch._live_price_providers()[:2]]
    except Exception:
        return []


def crosscheck_validator_degraded() -> str | None:
    """Name of the price source whose failure is pausing the live-price
    cross-check (the primary first, then the validator), else None. Lets the UI
    show a 'cross-check paused' note (see orchestrator._failing_now)."""
    if not _C.DATA_MULTISOURCE_ENABLED:
        return None
    return _orch.live_price_validator_degraded()


def divergence_widened(today_gap_pct: float | None, prior_gap_pct: float | None,
                        min_widen_pp: float = 1.0) -> bool:
    """
    True if today's cross-check gap is at least min_widen_pp percentage points
    larger than the prior recorded gap. False if either value is None (can't
    compare), or if the gap has narrowed/stayed flat. Never raises.

    min_widen_pp is a display-annotation threshold, not a policy/gate value —
    it decides whether to APPEND a sentence to an existing banner, nothing more.
    """
    try:
        if today_gap_pct is None or prior_gap_pct is None:
            return False
        # float() coerce defensively — Supabase can return numeric columns as
        # JSON strings under some client configs; a bare subtraction would then
        # raise and silently drop the annotation via the except below. Coercing
        # here keeps the annotation robust without weakening the "never raises,
        # display-only" contract.
        return (float(today_gap_pct) - float(prior_gap_pct)) >= min_widen_pp
    except Exception:
        return False


DEFAULT_TICKERS = {
    "Micron Technology": "MU",
    "AMD": "AMD",
    "Intel": "INTC",
    "NVIDIA": "NVDA",
    "Qualcomm": "QCOM",
    "Texas Instruments": "TXN",
    "Broadcom": "AVGO",
    "Applied Materials": "AMAT",
}


def fetch_price_history(ticker: str, period: str = "6mo") -> pd.DataFrame:
    if _C.DATA_MULTISOURCE_ENABLED:
        return _orch.get_history(ticker, period)
    return _PRIMARY.price_history(ticker, period)


def fetch_unadjusted_history(ticker: str, period: str) -> pd.DataFrame | None:
    """Split-adjusted, dividend-UNadjusted OHLCV from Yahoo only (no provider
    failover: no other provider offers the same basis, and mixing bases would
    break the held stop's only-moves-up invariant). Never raises; None on any
    failure or an empty frame."""
    try:
        df = _PRIMARY.price_history_unadjusted(ticker, period)
    except Exception:
        return None
    if df is None or len(df) == 0 or "Close" not in df.columns:
        return None
    return df


def fetch_session_range(ticker: str, session_date) -> dict | None:
    """{"low", "high"} of one ET session from Yahoo only (no provider failover: no
    other provider offers the same split-adjusted, dividend-unadjusted basis, and
    mixing bases would skew the held stop's fill check). It exists because Yahoo can
    publish today's High / Low without a Close and the history fetches strip such
    bars. Never raises; None on any failure or when the range isn't usable."""
    try:
        return _PRIMARY.session_range_unadjusted(ticker, session_date)
    except Exception:
        return None


def finnhub_quote_ready() -> bool:
    """True when the Finnhub provider is configured (a key is present) and serves live
    prices. Never raises: any fault reads as not ready."""
    try:
        return _orch.live_provider("finnhub") is not None
    except Exception:
        return False


def fetch_finnhub_quote_or_none(ticker: str) -> dict | None:
    """Finnhub's raw /quote answer `{"c","pc","t","h","l","o"}` for one ticker, or None.
    Finnhub only: no provider failover (a Yahoo price would not be a second source for the
    premarket behind-close guard). Never raises; None on any failure, an unconfigured key
    or a quote without a positive `c`."""
    try:
        prov = _orch.live_provider("finnhub")
        if prov is None:
            return None
        return prov.quote_or_none(ticker)
    except Exception:
        return None


def fetch_ticker_bundle(ticker: str, period: str = "6mo") -> dict:
    """Single session — fetches history, info, news, earnings and revisions in one go."""
    if _C.DATA_MULTISOURCE_ENABLED:
        return _orch.get_bundle(ticker, period)
    return _PRIMARY.bundle(ticker, period)


def fetch_market_indices() -> list[dict]:
    """Fetch DOW, S&P 500 and NASDAQ last price + daily change."""
    if _C.DATA_MULTISOURCE_ENABLED:
        return _orch.get_market_indices()
    return _PRIMARY.market_indices()


def fetch_live_prices(tickers: list[str], realtime: bool = True) -> dict[str, dict]:
    """
    Lightweight batch fetch of current prices only — bypasses the full history load.
    Returns {ticker: {"price": float, "prev_close": float|None, "change_pct": float|None, "fetched_at": str}}.
    prev_close / change_pct are None when the source omits the prior close (never
    fabricated as prev==price — that would disarm the cross-check's strict leg; M2).
    `realtime=False` is for bulk historical valuation lookups: the multi-source
    layer then skips the real-time (per-ticker, rate-limited) provider and starts
    from Yahoo's single batched download.
    """
    if _C.DATA_MULTISOURCE_ENABLED:
        if not realtime:
            return _orch.get_live_prices(tickers, realtime=False)
        return _orch.get_live_prices(tickers)
    return _PRIMARY.live_prices(tickers)


def fetch_earnings_calendar(from_date: str, to_date: str) -> list[dict]:
    """Market-wide upcoming earnings for a date range (Catalyst Watch). Only the
    multi-source layer's FMP provider serves this; returns [] when the layer is
    off or no provider offers it, so the caller degrades gracefully."""
    if _C.DATA_MULTISOURCE_ENABLED:
        return _orch.get_earnings_calendar(from_date, to_date)
    return []


def fetch_next_earnings(ticker: str) -> str | None:
    """Light next-earnings-date for one ticker ('YYYY-MM-DD' or None) via yfinance.
    Per-name fallback for Catalyst Watch when the market-wide FMP calendar is
    unavailable — covers universe names without a full bundle load."""
    return _PRIMARY.next_earnings(ticker)


def is_market_holiday(d: date) -> bool:
    """True if `d` is a full-day NYSE closure (per the hardcoded calendar)."""
    return d.isoformat() in _C.NYSE_HOLIDAYS


def is_trading_day(d: date) -> bool:
    """True if `d` is a regular NYSE session day — weekday AND not a holiday.
    Early-close (half) days are still trading days. The single source of truth
    for 'is the market supposed to be open today'; any new date logic that skips
    weekends should use this so it skips holidays too."""
    return d.weekday() < 5 and not is_market_holiday(d)


def previous_trading_day(d: date) -> date:
    """The last NYSE session strictly BEFORE `d` (skips weekends and holidays).
    `d` itself need not be a trading day."""
    p = d - timedelta(days=1)
    while not is_trading_day(p):
        p -= timedelta(days=1)
    return p


def trading_sessions_between(a: date, b: date) -> int:
    """Number of NYSE sessions in the half-open span (earlier, later] — the
    earlier date is excluded, the later included. Order-independent.

    0 for the same date, for Fri -> Sat / Sun, and for a trading day -> the
    holiday after it; 1 for Fri -> Mon, and Wed 2026-11-25 -> Fri 2026-11-27
    (Thanksgiving 11-26 is skipped). Calendar day != trading day, so this is
    the honest "how many sessions apart" for a journal date comparison."""
    lo, hi = (a, b) if a <= b else (b, a)
    n = 0
    d = lo + timedelta(days=1)
    while d <= hi:
        if is_trading_day(d):
            n += 1
        d += timedelta(days=1)
    return n


def _early_close_hour(d: date) -> float | None:
    """ET hour the NYSE closes early on `d` (e.g. 13.0 = 1pm), else None."""
    return _C.NYSE_EARLY_CLOSES.get(d.isoformat())


def market_status() -> dict:
    """Returns current NYSE market status and a human-readable label.

    Holiday-aware: consults the hardcoded NYSE calendar (constants.NYSE_HOLIDAYS
    / NYSE_EARLY_CLOSES) so it no longer shows "Market Open" on a closed holiday.
    `calendar_stale` is True once the system year passes the last hardcoded year
    (MARKET_CALENDAR_LAST_YEAR) — the holiday set can't be trusted past then, so
    callers should surface a "update the calendar" warning rather than silently
    treat future holidays as open.
    """
    now_et   = datetime.now(_ET)
    today    = now_et.date()
    weekday  = now_et.weekday()          # 0=Mon … 4=Fri
    hour     = now_et.hour + now_et.minute / 60
    stale    = now_et.year > _C.MARKET_CALENDAR_LAST_YEAR
    early_hr = _early_close_hour(today)

    if weekday >= 5:
        label, color, is_open = "Market Closed (Weekend)", "#888", False
    elif is_market_holiday(today):
        label, color, is_open = "Market Closed (Holiday)", "#888", False
    elif early_hr is not None and hour >= early_hr:
        # Half-day: traded this morning, now closed for the early-close holiday.
        label, color, is_open = "Market Closed (Early Close)", "#888", False
    elif 9.5 <= hour < 16.0:
        label, color, is_open = "Market Open", "#00C851", True
    elif 4.0 <= hour < 9.5:
        label, color, is_open = "Pre-Market", "#ffbb33", False
    elif 16.0 <= hour < 20.0:
        label, color, is_open = "After-Hours", "#ffbb33", False
    else:
        label, color, is_open = "Market Closed", "#888", False

    return {
        "label":         label,
        "color":         color,
        "is_open":       is_open,
        "time_et":       now_et.strftime("%H:%M ET"),
        "calendar_stale": stale,
    }


def fetch_spy(period: str = "6mo") -> pd.DataFrame:
    return fetch_price_history("SPY", period)


def fetch_tlt(period: str = "3mo") -> pd.DataFrame:
    """iShares 20-Year Treasury ETF — proxy for long-rate sensitivity."""
    return fetch_price_history("TLT", period)


def fetch_vix(period: str = "1mo") -> pd.DataFrame:
    """CBOE Volatility Index (^VIX) price history — the fear gauge.

    Used by the risk-off de-risk overlay (exit-discipline Phase 2) for the
    volatility regime leg. Same provider path as fetch_spy."""
    return fetch_price_history("^VIX", period)


def fetch_risk_free_rate(fallback: float = 0.045) -> float:
    """
    Return the current annualised risk-free rate from the 13-week T-bill (^IRX).
    ^IRX quotes in percentage points (e.g. 5.25 = 5.25%), so the provider
    divides by 100. Falls back to `fallback` on any provider failure.
    """
    try:
        if _C.DATA_MULTISOURCE_ENABLED:
            return _orch.get_risk_free_rate()
        return _PRIMARY.risk_free_rate()
    except ProviderUnavailable:
        return fallback


def fetch_financials_from_info(info: dict) -> dict:
    """Extract financials from a pre-fetched .info dict — no extra API call."""
    fcf = info.get("freeCashflow")
    mkt_cap = info.get("marketCap")
    fcf_yield = round(fcf / mkt_cap * 100, 2) if fcf and mkt_cap and mkt_cap > 0 else None

    short_pct = info.get("shortPercentOfFloat")

    return {
        # Core valuation
        "pe_ratio":         info.get("trailingPE"),
        "forward_pe":       info.get("forwardPE"),
        "eps":              info.get("trailingEps"),
        "forward_eps":      info.get("forwardEps"),
        "market_cap":       mkt_cap,
        # Cash flow (primary institutional metric)
        "free_cashflow":    fcf,
        "fcf_yield":        fcf_yield,
        # Growth & quality
        "revenue_growth":   info.get("revenueGrowth"),
        "earnings_growth":  info.get("earningsGrowth"),
        "profit_margins":   info.get("profitMargins"),
        "return_on_equity": info.get("returnOnEquity"),
        "current_ratio":    info.get("currentRatio"),
        # Balance sheet
        "debt_to_equity":   info.get("debtToEquity"),
        # Price targets
        "52_week_high":     info.get("fiftyTwoWeekHigh"),
        "52_week_low":      info.get("fiftyTwoWeekLow"),
        "analyst_target":   info.get("targetMeanPrice"),
        "target_high":      info.get("targetHighPrice"),
        "target_low":       info.get("targetLowPrice"),
        "target_median":    info.get("targetMedianPrice"),
        # Analyst consensus
        "recommendation":           info.get("recommendationMean"),
        "num_analyst_opinions":     info.get("numberOfAnalystOpinions"),
        # Smart money signals
        "short_pct_float":          round(short_pct * 100, 1) if short_pct else None,
        "short_ratio":              info.get("shortRatio"),
        "held_pct_institutions":    round(info.get("heldPercentInstitutions", 0) * 100, 1)
                                    if info.get("heldPercentInstitutions") else None,
        "held_pct_insiders":        round(info.get("heldPercentInsiders", 0) * 100, 1)
                                    if info.get("heldPercentInsiders") else None,
    }


def fetch_etf_facts_from_info(info: dict) -> dict:
    """Extract fund-level facts from a pre-fetched .info dict for an ETF/fund
    ticker. Every value is optional/None-safe via .get() — no arithmetic that
    assumes presence. Field-verification status (live-probed against real
    SPY/TLT .info dicts, 2026-09-27 — do not re-derive from memory):

    VERIFIED PRESENT: quoteType, longName/shortName, category, fundFamily,
    netExpenseRatio (PERCENT units, e.g. 0.0945 == 0.0945%), totalAssets,
    navPrice, yield (FRACTION units, e.g. 0.0098 == 0.98% -- do NOT compare
    directly against netExpenseRatio without converting one to match the
    other's units), ytdReturn, legalType, trailingAnnualDividendYield
    (FRACTION units, same caveat as yield).

    VERIFIED ABSENT for both probed tickers -- do not read these:
    expenseRatio, annualReportExpenseRatio, beta (all None; beta must come
    from this app's own price-derived risk.py, never .info).

    NOT YET VERIFIED -- extract defensively (.get(), never assume present)
    if you add these later, but do not let Phase 2 rely on them without a
    fresh live check: constituent/look-through holdings, premium/discount to
    NAV, inception date, multi-year returns.
    """
    return {
        "quote_type":                     info.get("quoteType"),
        "name":                           info.get("longName") or info.get("shortName"),
        "category":                       info.get("category"),
        "fund_family":                    info.get("fundFamily"),
        "net_expense_ratio":              info.get("netExpenseRatio"),
        "total_assets":                   info.get("totalAssets"),
        "nav_price":                      info.get("navPrice"),
        "distribution_yield":             info.get("yield"),
        "ytd_return":                     info.get("ytdReturn"),
        "legal_type":                     info.get("legalType"),
        "trailing_annual_dividend_yield": info.get("trailingAnnualDividendYield"),
    }


def fetch_etf_lookthrough(ticker: str) -> dict | None:
    """Fetch real sector look-through + top-holdings data for an ETF via
    yfinance's `funds_data` API — a DIFFERENT surface than `.info` (a separate
    network call, never reuse an already-fetched `.info` dict for this).

    ETF-support Phase 3a (`docs/plans/etf-multi-asset-support.md`). Three-state
    contract, same offline-sentinel discipline as every other cache-backed
    provider call in this codebase:
      - Provider failure (network error, invalid/delisted ticker -> HTTPError,
        confirmed in the live probe) -> None (offline sentinel — caller must
        never read this as "no equity exposure").
      - Fetched successfully but the fund has no equity sector exposure (a
        bond ETF like TLT -- confirmed empty in the live probe) -> a PRESENT,
        non-None dict with empty contents:
        {"sector_weightings": {}, "top_holdings": [], "fetched_at": <iso>}.
        This must NEVER be confused with a fetch failure, and consumers must
        NEVER read an empty dict as "diversified" or default it to any bucket.
      - Fetched with real equity sector data ->
        {"sector_weightings": {<yfinance keys>: <float fraction>, ...},
         "top_holdings": [{"ticker": str, "weight": float}, ...],
         "fetched_at": <iso>}.
        `top_holdings` is read from `funds_data.top_holdings` (a DataFrame
        indexed by ticker symbol with a "Holding Percent" column).

    Catches broad exceptions around the yfinance call (network/HTTP/parsing) —
    this must never raise into a caller; any unexpected failure collapses to
    None, same as every other provider call in this codebase.
    """
    try:
        fd = yf.Ticker(ticker).funds_data
        sector_weightings = dict(fd.sector_weightings or {})
        top_holdings: list[dict] = []
        _th_df = fd.top_holdings
        if _th_df is not None and not _th_df.empty:
            for sym, row in _th_df.iterrows():
                weight = row.get("Holding Percent")
                top_holdings.append({
                    "ticker": str(sym),
                    "weight": float(weight) if weight is not None else None,
                })
        return {
            "sector_weightings": sector_weightings,
            "top_holdings":      top_holdings,
            "fetched_at":        datetime.now(timezone.utc).isoformat(),
        }
    except Exception:
        return None


def fetch_financials(ticker: str) -> dict:
    """Fetch financials by ticker — prefer fetch_ticker_bundle for batch loads."""
    info = _PRIMARY.info(ticker)
    return fetch_financials_from_info(info)


# ── Curated news ──────────────────────────────────────────────────────────────

_TIER1 = frozenset([
    "reuters", "associated press", "ap", "wall street journal", "wsj",
    "financial times", "bloomberg", "cnbc", "barron's", "barrons",
])
_TIER2 = frozenset([
    "marketwatch", "yahoo finance", "seeking alpha", "zacks", "benzinga",
    "the motley fool", "motley fool", "forbes", "business insider",
    "investing.com", "thestreet", "nasdaq",
])


def publisher_tier(publisher) -> int:
    """Source-credibility tier: 1 (wire/major), 2 (known finance outlet), 3 (other).

    An entry matches only on non-alphanumeric boundaries, never as a bare
    substring: "ap" matches "AP" / "AP News" but not "AppleInsider" or
    "TheWrap". Tier feeds Act Today critical news, so a mislabelled source
    could create a card.
    """
    pub_l = str(publisher or "").lower()
    if not pub_l:
        return 3
    for tier, entries in ((1, _TIER1), (2, _TIER2)):
        for e in entries:
            if re.search(rf"(?<![a-z0-9]){re.escape(e)}(?![a-z0-9])", pub_l):
                return tier
    return 3


# Sidebar / top-N held headlines; display count, not policy.
HELD_NEWS_DISPLAY_COUNT = 20


def _parse_news_item(item: dict) -> tuple[str, str, str, int]:
    """
    Extract (title, publisher, url, unix_ts) from a yfinance news item.
    Handles both the old flat structure (yfinance <1.3) and the new nested
    content structure (yfinance 1.3.x: item["content"]["title"], etc.).
    """
    content = item.get("content") or {}
    title = (item.get("title") or content.get("title") or "").strip()
    publisher = (
        item.get("publisher") or
        content.get("provider", {}).get("displayName") or
        "Unknown"
    )
    url = (
        item.get("link") or
        content.get("canonicalUrl", {}).get("url") or
        content.get("clickThroughUrl", {}).get("url") or
        ""
    )
    ts = item.get("providerPublishTime") or 0
    if not ts:
        pub_date = content.get("pubDate") or ""
        if pub_date:
            try:
                dt = datetime.fromisoformat(pub_date.replace("Z", "+00:00"))
                ts = int(dt.timestamp())
            except Exception:
                ts = 0
    return title, publisher, url, ts


# Headlines read per ticker from a bundle's news_raw (plumbing, not policy).
_NEWS_PER_TICKER = 8


def title_key(title) -> str:
    """The headline de-dup key (shared by curate_news_items and dedupe_titles)."""
    return str(title or "").lower()[:70]


def dedupe_titles(items) -> list:
    """Keep the first occurrence of each headline title, order preserved.

    Turns the per-ticker decision list back into the title-unique list the
    sidebar shows (a headline naming several holdings appears once).

    Parity with the old title-only sidebar list holds when a shared
    headline's copies share the ts//1800 bucket and tier; otherwise the list
    is sorted fresher/higher-tier first, so that copy is the one kept.
    """
    seen: set[str] = set()
    out: list = []
    for it in items:
        key = title_key(it.get("title"))
        if key in seen:
            continue
        seen.add(key)
        out.append(it)
    return out


def curate_news_items(data_by_ticker: dict, max_items: int | None = HELD_NEWS_DISPLAY_COUNT,
                      *, per_ticker: bool = False) -> list[dict]:
    """
    Build curated news from already-fetched load_all() results — zero extra API calls.
    data_by_ticker: {ticker: load_all_result_dict, ...}  (each must have "news_raw" key)
    max_items=None returns the full sorted list (no cap).
    per_ticker=False (default, display lists): a headline appears once in total.
    per_ticker=True (decision paths): once PER ticker, so a headline naming
    several holdings reaches each of them (safe since the relevance filter
    keeps a headline only on tickers its title names).
    """
    from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
    _va = SentimentIntensityAnalyzer()

    seen: set = set()
    items: list[dict] = []

    for ticker, r in data_by_ticker.items():
        for item in (r.get("news_raw") or [])[:_NEWS_PER_TICKER]:
            title, publisher, url, ts = _parse_news_item(item)
            if not title:
                continue
            key = (ticker, title_key(title)) if per_ticker else title.lower()[:70]
            if key in seen:
                continue
            seen.add(key)

            tier = publisher_tier(publisher)

            compound = _va.polarity_scores(title)["compound"]
            label = ("Positive" if compound >= 0.05 else
                     "Negative" if compound <= -0.05 else "Neutral")

            items.append({
                "ticker":    ticker,
                "title":     title,
                "url":       url,
                "publisher": publisher,
                "ts":        ts,
                "compound":  round(compound, 2),
                "label":     label,
                "tier":      tier,
            })

    # Sort by recency first; within the same 30-minute window, prefer higher-tier sources
    items.sort(key=lambda x: (-(x["ts"] // 1800), x["tier"]))
    return items if max_items is None else items[:max_items]


def curate_brief_news(held_data: dict | None, candidates: dict | None,
                      held_news: list | None = None) -> list[dict]:
    """The `news_items` both Daily Brief builds pass (app and cron), so they
    cannot drift (audit 2026-10-11 B-M7, fixed 2026-10-13).

    Both parts are built with per_ticker=True: a headline naming several
    holdings is kept once PER ticker (the relevance filter keeps it only on
    tickers its title names).

    Two parts, the candidate part capped, the held part uncapped:
      * HELD news -- `held_news` when given (the app passes its FINAL held
        list, i.e. after the suppress-only LLM rescore when an Anthropic key
        is set, so Act Today keeps that false-positive filter), else
        `curate_news_items(held_data, max_items=None)` -- EVERY held headline,
        uncapped (the cron, which has never rescored). Recency is enforced by
        the Brief's news window (held_news_check), not by a top-N cut.
        Act Today's critical-news check and the Review List read only held
        tickers from this.
      * CANDIDATE news -- every not-held new-pick candidate's headlines (up
        to _NEWS_PER_TICKER each, raw VADER), for _cross_reference layer 3
        and reconcile_signals, which turn a candidate's own negative news
        into a "Skip — Negative News" call.

    Why not one merged list: curate_news_items keeps the max_items MOST
    RECENT across every ticker, so merging let fresh candidate headlines
    push a held stock's negative news out of the 20 -- the cron did exactly
    that. And the app passed held news only, so a candidate's own negative
    news never reached the cross-check.

    Each ticker keeps its own headlines: a headline shared by a held and a
    candidate ticker appears once per ticker. If the candidate part can't be
    built (malformed news_raw), this returns the held part alone -- the pre-fix behaviour -- rather than raising inside
    the Brief build and taking Act Today offline with it.
    """
    held_data = held_data or {}
    held = (list(held_news) if held_news is not None
            else curate_news_items(held_data, max_items=None, per_ticker=True))
    try:
        cand_src = {t: b for t, b in (candidates or {}).items()
                    if t not in held_data and isinstance(b, dict)}
        if not cand_src:
            return held
        cand = curate_news_items(cand_src, max_items=_NEWS_PER_TICKER * len(cand_src),
                                 per_ticker=True)
        # No held-vs-candidate headline de-dup (held-news-coverage D-E): a
        # headline shared with a held name stays on the candidate too.
        return held + cand
    except Exception as exc:
        # Logged, not silent: falling back means layer 3 is OFF for every
        # candidate this build -- the very gap this helper exists to close.
        import warnings
        warnings.warn(f"curate_brief_news: candidate news unavailable ({type(exc).__name__}); "
                      "using held news only")
        return held

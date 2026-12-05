"""
Pre-market intelligence: US futures, global indices, stock movers, economic events.

Designed to run during 4:00–9:29 AM ET on weekdays.  All fetches use yfinance
fast_info (single HTTP request per ticker) to stay within free-tier rate limits.
Results are meant to be cached by the caller for ~5 minutes (ttl=300).

fast_info stays the primary read for movers/futures deliberately — it's the
only source in the chain with real pre/post-market ticks (the multi-source
orchestrator's yfinance leg reads settled daily bars via yf.download, which
has no "today" row before the open, so swapping the source would go BLIND
pre-market, not more correct). Movers instead get a deliberate cross-check
via data.crosscheck_against("finnhub", ...) — validates fast_info's read
against Finnhub's real-time quote specifically (named explicitly, NOT the
generic data.crosscheck_price(), which auto-picks "whichever provider isn't
the configured chain's primary" and — since Finnhub IS that primary — would
skip Finnhub and validate Yahoo fast_info against Yahoo's own daily-bar path,
a same-vendor near-no-op). A disagreement never drops the mover; it surfaces
as "unverified" instead of reaching the Pre-Market Stance narrative unchallenged.
"""
import pytz
from datetime import datetime

import pandas as pd
import yfinance as yf

from stock_analyzer import api_health as _ah
from stock_analyzer import data as _data
from stock_analyzer.constants import PREMARKET_FUTURES_TONE_PCT, PREMARKET_MOVER_MIN_PCT

_ET = pytz.timezone("America/New_York")

# ── US index futures ─────────────────────────────────────────────────────────
_US_FUTURES = {
    "ES=F":  {"name": "S&P 500",      "icon": "🇺🇸"},
    "NQ=F":  {"name": "Nasdaq 100",   "icon": "💻"},
    "YM=F":  {"name": "Dow Jones",    "icon": "🏭"},
    "RTY=F": {"name": "Russell 2000", "icon": "📊"},
}

# ── Global indices (overnight read) ─────────────────────────────────────────
_GLOBAL_INDICES = {
    "^N225":  {"name": "Nikkei 225",     "flag": "🇯🇵"},
    "^HSI":   {"name": "Hang Seng",      "flag": "🇭🇰"},
    "^GDAXI": {"name": "DAX",            "flag": "🇩🇪"},
    "^FTSE":  {"name": "FTSE 100",       "flag": "🇬🇧"},
    "^FCHI":  {"name": "CAC 40",         "flag": "🇫🇷"},
}


# ── Helpers ──────────────────────────────────────────────────────────────────

def is_premarket_at(now_et) -> bool:
    """True on an NYSE trading day between 4:00 AM and 9:29 AM ET (pure; the clock is
    passed in). False on a weekend AND on an NYSE holiday (the session is closed, so
    there is no pre-market to narrate), and for anything that isn't an aware datetime.
    Never raises."""
    try:
        if now_et.tzinfo is None or now_et.tzinfo.utcoffset(now_et) is None:
            return False
        now = now_et.astimezone(_ET)
        if not _data.is_trading_day(now.date()):
            return False
        h = now.hour + now.minute / 60
        return 4.0 <= h < 9.5
    except Exception:
        return False


def is_premarket() -> bool:
    """True on trading days (not weekends, not NYSE holidays) between 4:00 AM and
    9:29 AM ET."""
    return is_premarket_at(datetime.now(_ET))


def _pct(price, prev) -> float | None:
    if price and prev and float(prev) > 0:
        return round((float(price) - float(prev)) / float(prev) * 100, 2)
    return None


def _fast(sym: str) -> tuple[float | None, float | None]:
    """Return (last_price, previous_close) via fast_info."""
    try:
        fi = yf.Ticker(sym).fast_info
        return getattr(fi, "last_price", None), getattr(fi, "previous_close", None)
    except Exception as exc:
        _ah.record("yahoo_finance", "error", msg=f"pm fast_info {sym}: {str(exc)[:80]}")
        return None, None


# ── Fetch functions ───────────────────────────────────────────────────────────

def fetch_futures() -> list[dict]:
    """S&P 500 / Nasdaq / Dow / Russell futures with % change."""
    rows = []
    for sym, meta in _US_FUTURES.items():
        price, prev = _fast(sym)
        chg = _pct(price, prev)
        if price is not None:
            rows.append({
                "symbol":  sym,
                "name":    meta["name"],
                "icon":    meta["icon"],
                "price":   round(price, 2),
                "chg_pct": chg if chg is not None else 0.0,
            })
    return rows


def futures_tone(futures: list[dict]) -> str:
    """Derive expected open direction from ES=F change."""
    es = next((f for f in futures if f["symbol"] == "ES=F"), None)
    if es is None:
        return "flat"
    chg = es["chg_pct"]
    if chg >= PREMARKET_FUTURES_TONE_PCT:
        return "bull"
    if chg <= -PREMARKET_FUTURES_TONE_PCT:
        return "bear"
    return "flat"


def fetch_global_markets() -> list[dict]:
    """Overnight % change for major global indices using 2-day history."""
    rows = []
    for sym, meta in _GLOBAL_INDICES.items():
        try:
            hist = yf.Ticker(sym).history(period="5d", auto_adjust=True)
            hist = hist.dropna(subset=["Close"])
            if len(hist) >= 2:
                prev  = float(hist["Close"].iloc[-2])
                close = float(hist["Close"].iloc[-1])
                chg   = _pct(close, prev)
                if chg is not None:
                    rows.append({
                        "symbol":  sym,
                        "name":    meta["name"],
                        "flag":    meta["flag"],
                        "price":   round(close, 2),
                        "chg_pct": chg,
                    })
        except Exception as exc:
            _ah.record("yahoo_finance", "error", msg=f"pm global {sym}: {str(exc)[:80]}")
    return sorted(rows, key=lambda x: x["chg_pct"], reverse=True)


def fetch_premarket_movers(
    tickers: list[str],
    held_data: dict,
) -> list[dict]:
    """
    Pre-market % change for held + watchlist stocks.
    Uses the last Close from held_data as the prior close baseline (most accurate),
    falls back to fast_info.previous_close.
    Only returns movers with |chg| >= PREMARKET_MOVER_MIN_PCT.

    Each qualifying mover is passed through data.crosscheck_against("finnhub", ...)
    (deliberate, not auto-run on every ticker — only the ones we're about to
    show) against Finnhub's real-time quote specifically. A disagreement never
    drops the mover — never silently filter — it's tagged xcheck_ok=False so
    the UI/narrative can flag it as unverified instead of asserting a
    possibly-wrong move as fact.
    """
    movers = []
    for sym in tickers:
        price, fi_prev = _fast(sym)
        if price is None:
            continue
        # Prefer the known close from already-loaded history
        prev = None
        hd = held_data.get(sym, {})
        df = hd.get("df")
        if df is None:
            df = hd.get("history")
        if df is not None and not df.empty and "Close" in df.columns:
            prev = float(df["Close"].iloc[-1])
        if prev is None:
            prev = fi_prev
        chg = _pct(price, prev)
        if chg is not None and abs(chg) >= PREMARKET_MOVER_MIN_PCT:
            try:
                xcheck = _data.crosscheck_against("finnhub", sym, price, prev)
            except Exception:
                xcheck = None
            movers.append({
                "ticker":             sym,
                "pre_price":          round(price, 2),
                "prev_close":         round(float(prev), 2) if prev else None,
                "chg_pct":            chg,
                "is_held":            sym in held_data,
                "xcheck_ok":          xcheck.get("ok") if xcheck else None,
                "xcheck_source":      xcheck.get("source") if xcheck else None,
                "xcheck_other_price": xcheck.get("other_price") if xcheck else None,
            })
    return sorted(movers, key=lambda x: abs(x["chg_pct"]), reverse=True)[:12]


# ── Main entry point ──────────────────────────────────────────────────────────

def build_premarket_brief(
    held_tickers: list[str],
    watchlist: list[str],
    held_data: dict,
    macro_events: list[dict],
    today,
) -> dict:
    """
    Orchestrate all pre-market data into a single dict.

    Returns:
        tone          : 'bull' | 'bear' | 'flat'
        futures       : list[dict]  — US index futures
        global_markets: list[dict]  — overnight global index moves
        movers        : list[dict]  — pre-market movers from portfolio + watchlist
        events        : list[dict]  — today's HIGH/MEDIUM macro events
        as_of         : str         — "HH:MM AM/PM ET"
    """
    futures       = fetch_futures()
    tone          = futures_tone(futures)
    global_mkts   = fetch_global_markets()
    all_tickers   = list(dict.fromkeys(held_tickers + watchlist))
    movers        = fetch_premarket_movers(all_tickers, held_data)
    today_events  = [
        e for e in (macro_events or [])
        if e.get("date") == today and e.get("impact") in ("HIGH", "MEDIUM")
    ]
    return {
        "tone":            tone,
        "futures":         futures,
        "global_markets":  global_mkts,
        "movers":          movers,
        "events":          today_events,
        "as_of":           datetime.now(_ET).strftime("%I:%M %p ET"),
    }

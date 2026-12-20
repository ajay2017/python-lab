import pandas as pd
from stock_analyzer.constants import TECHNICAL_MIN_BARS
from stock_analyzer.indicators import sma, ema, rsi, macd, bbands, obv


def compute_indicators(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    # Drop bars with no Close before computing anything. A degraded/partial
    # trailing bar (a market-holiday or mid-outage row) carries a NaN Close;
    # left in, it does two kinds of silent damage: (a) df["Close"].iloc[-1]
    # becomes NaN — which is *truthy* in Python, so it sails past every
    # `if price:` guard downstream and sprays "$nan" through the Trade Plan;
    # and (b) it NaN-poisons that row's RSI/SMA/MACD/Bollinger, so
    # technical_score (which reads df.iloc[-1] behind pd.notna gates) silently
    # computes on a reduced signal set and distorts the verdict. A bar without
    # a Close is not a tradeable bar. Mirrors the same notna() filter applied on
    # the cached path in db.load_bundle_cache (single source of truth for the
    # rule: no Close → not a bar).
    if "Close" in df.columns:
        df = df[df["Close"].notna()]
    close  = df["Close"]
    volume = df["Volume"]
    high   = df["High"]
    low    = df["Low"]

    df["SMA_20"] = sma(close, 20)
    df["SMA_50"] = sma(close, 50)
    df["EMA_20"] = ema(close, 20)
    df["RSI"]    = rsi(close, 14)

    macd_line, signal_line, histogram = macd(close, 12, 26, 9)
    df["MACD"]        = macd_line
    df["MACD_signal"] = signal_line
    df["MACD_hist"]   = histogram

    bb_upper, bb_mid, bb_lower = bbands(close, 20, 2.0)
    df["BB_upper"] = bb_upper
    df["BB_mid"]   = bb_mid
    df["BB_lower"] = bb_lower

    df["OBV"] = obv(close, volume)

    return df


# Legs that must be present for the technical pillar to count as measured.
# Volume is deliberately excluded: four warmed-up legs with no volume data is a
# real reading. This is leg plumbing, not a policy threshold.
_REQUIRED_LEGS = ("RSI", "MACD", "Bollinger", "MA Trend")


def technical_coverage(df: pd.DataFrame, signals: dict) -> dict:
    """How much real data stood behind a ``technical_score`` result.

    ``bars`` = finite, non-NaN Close values; ``legs`` = signals computed;
    ``available`` = enough bars (``TECHNICAL_MIN_BARS``) AND every required leg
    present. Pure; the score itself is unchanged.
    """
    bars = 0
    if df is not None and "Close" in getattr(df, "columns", ()):
        close = pd.to_numeric(df["Close"], errors="coerce")
        bars = int(close.notna().sum() - close.isin([float("inf"), float("-inf")]).sum())
    sig = signals or {}
    available = bars >= TECHNICAL_MIN_BARS and all(k in sig for k in _REQUIRED_LEGS)
    return {"bars": bars, "legs": len(sig), "available": bool(available)}


def technical_breakdown(df: pd.DataFrame) -> list[dict]:
    """Per-leg technical points, in the order the legs are evaluated.

    One dict per leg that computed (RSI, MACD, MA Trend, Bollinger, Volume):
    ``leg`` (the signals key), ``text`` (the signal string), ``points`` awarded,
    ``max`` (the leg's share of the denominator), ``scored`` and ``objective``
    (always False here). A leg with missing data is absent. An empty df has no
    legs. ``technical_score`` is derived from this list.
    """
    legs: list[dict] = []

    def _leg(name: str, text: str, pts: int, mx: int) -> None:
        legs.append({"leg": name, "text": text, "points": pts, "max": mx,
                     "scored": True, "objective": False})

    if df.empty:
        return legs

    latest = df.iloc[-1]
    prev   = df.iloc[-2] if len(df) > 1 else latest

    # RSI
    rsi_val = latest.get("RSI")
    if pd.notna(rsi_val):
        if rsi_val < 30:
            _leg("RSI", f"{rsi_val:.1f} — Oversold (bullish)", 18, 20)
        elif rsi_val < 45:
            _leg("RSI", f"{rsi_val:.1f} — Below midrange (mildly bullish)", 14, 20)
        elif rsi_val < 55:
            _leg("RSI", f"{rsi_val:.1f} — Neutral", 10, 20)
        elif rsi_val < 70:
            _leg("RSI", f"{rsi_val:.1f} — Above midrange (mildly bearish)", 6, 20)
        else:
            _leg("RSI", f"{rsi_val:.1f} — Overbought (bearish)", 2, 20)

    # MACD histogram
    hist     = latest.get("MACD_hist")
    prev_hist = prev.get("MACD_hist")
    if pd.notna(hist) and pd.notna(prev_hist):
        if hist > 0 and hist > prev_hist:
            _leg("MACD", "Positive and rising (bullish)", 20, 20)
        elif hist > 0:
            _leg("MACD", "Positive but declining (neutral)", 14, 20)
        elif hist < 0 and hist > prev_hist:
            _leg("MACD", "Negative but improving (cautious)", 8, 20)
        else:
            _leg("MACD", "Negative and falling (bearish)", 2, 20)

    # Price vs moving averages
    sma20 = latest.get("SMA_20")
    sma50 = latest.get("SMA_50")
    close = latest["Close"]
    if pd.notna(sma20) and pd.notna(sma50):
        if close > sma20 > sma50:
            _leg("MA Trend", "Price > SMA20 > SMA50 (strong uptrend)", 20, 20)
        elif close > sma20:
            _leg("MA Trend", "Price > SMA20 (short-term bullish)", 14, 20)
        elif close > sma50:
            _leg("MA Trend", "Price > SMA50 only (weakening)", 8, 20)
        else:
            _leg("MA Trend", "Price below both MAs (downtrend)", 2, 20)

    # Bollinger Band position
    bb_upper = latest.get("BB_upper")
    bb_lower = latest.get("BB_lower")
    if pd.notna(bb_upper) and pd.notna(bb_lower):
        band_range = bb_upper - bb_lower
        if band_range > 0:
            pos = (close - bb_lower) / band_range
            if pos < 0.2:
                _leg("Bollinger", f"Near lower band ({pos:.0%}) — potential bounce", 18, 20)
            elif pos < 0.4:
                _leg("Bollinger", f"Lower half ({pos:.0%}) — mildly bullish", 14, 20)
            elif pos < 0.6:
                _leg("Bollinger", f"Mid band ({pos:.0%}) — neutral", 10, 20)
            elif pos < 0.8:
                _leg("Bollinger", f"Upper half ({pos:.0%}) — mildly bearish", 6, 20)
            else:
                _leg("Bollinger", f"Near upper band ({pos:.0%}) — potential reversal", 2, 20)

    # Volume trend
    if "Volume" in df.columns:
        vol_recent = df["Volume"].iloc[-5:].mean()
        vol_avg    = df["Volume"].iloc[-20:].mean()
        if vol_avg > 0:
            ratio = vol_recent / vol_avg
            if ratio > 1.5:
                _leg("Volume", f"{ratio:.1f}x avg — strong interest", 20, 20)
            elif ratio > 1.1:
                _leg("Volume", f"{ratio:.1f}x avg — above average", 14, 20)
            elif ratio > 0.9:
                _leg("Volume", f"{ratio:.1f}x avg — normal", 10, 20)
            else:
                _leg("Volume", f"{ratio:.1f}x avg — low interest", 5, 20)

    return legs


def technical_score(df: pd.DataFrame) -> tuple[float, dict]:
    """Returns score 0–100 and a dict of signal details. Higher = more bullish.

    The returned score is a PLACEHOLDER whenever
    ``technical_coverage(df, signals)["available"]`` is False: an empty df
    returns 50.0, and a short history computes from partial legs on indicator
    warm-up noise. It must never be read as a measurement without the bundle's
    ``t_available`` flag.
    """
    # An empty df (df.iloc[-1] would IndexError) hits the same "nothing
    # computed" outcome the max_pts==0 branch below already returns for a
    # non-empty-but-all-NaN bar — same sentinel, just reached earlier.
    if df.empty:
        return 50.0, {}

    breakdown = technical_breakdown(df)
    signals = {e["leg"]: e["text"] for e in breakdown}
    points  = sum(e["points"] for e in breakdown)
    max_pts = sum(e["max"] for e in breakdown)

    score = (points / max_pts * 100) if max_pts > 0 else 50
    return round(score, 1), signals

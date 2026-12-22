"""Entry stretch: how far a price sits above its 20-day average, in ATRs.

UNWIRED in C0 (docs/plans/entry-timing.md). It feeds only the read-only readout
(`entry_stretch_readout`, `scripts/entry_stretch_readout.py`) and changes no gate,
recommendation or number the app shows. C1 makes this the live check's measure, so the
readout measures exactly what goes live.

    stretch = (price - SMA20) / ATR14

Both averages are read from COMPLETED daily bars only (`held_stop.completed_bars`: bars
dated before `as_of`, so today's partial bar never enters), against the price passed in.
No threshold lives here: the caller passes it (C1: `ENTRY_STRETCH_MAX_ATR`).

Pure, no I/O, never raises: anything that can't be measured reads None / "unread", and
"unread" is never "clear".
"""
from __future__ import annotations

import math
from datetime import date

from stock_analyzer import held_stop, indicators

SMA_BARS = 20
ATR_BARS = 14


def _finite_positive(x) -> float | None:
    if isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and v > 0 else None


def stretch_atr(df, as_of: date, price) -> float | None:
    """(price - SMA20) / ATR14 over the completed bars before `as_of`, or None.

    None when: fewer than 20 completed bars, `price` is not a finite positive number,
    the SMA20 or ATR14 is NaN, ATR <= 0, or the frame is unusable."""
    try:
        px = _finite_positive(price)
        if px is None or df is None:
            return None
        bars = held_stop.completed_bars(df, as_of)
        if len(bars) < SMA_BARS:
            return None
        sma = float(indicators.sma(bars["Close"], SMA_BARS).iloc[-1])
        atr = float(indicators.atr(bars["High"], bars["Low"], bars["Close"], ATR_BARS).iloc[-1])
        if not (math.isfinite(sma) and math.isfinite(atr)) or atr <= 0:
            return None
        out = (px - sma) / atr
        return out if math.isfinite(out) else None
    except Exception:
        return None


def stretch_verdict(stretch, max_atr) -> str:
    """"unread" when the stretch is None or not finite; "hold" when it is strictly
    above `max_atr`; otherwise "clear"."""
    try:
        if stretch is None or isinstance(stretch, bool):
            return "unread"
        s = float(stretch)
        if not math.isfinite(s):
            return "unread"
        return "hold" if s > float(max_atr) else "clear"
    except Exception:
        return "unread"

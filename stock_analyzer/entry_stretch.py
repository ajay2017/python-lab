"""Entry stretch: how far a price sits above its 20-day average, in ATRs.

C0 (docs/plans/entry-timing.md) built the measure for the read-only readout
(`entry_stretch_readout`, `scripts/entry_stretch_readout.py`). B3 / C1 makes it the live
check: `entry_result` is what `entry_eligibility.check_stretch` returns, so the readout
measures exactly what goes live. A not-held new entry OUTSIDE Grow Today's lane is HELD while
the stretch is strictly above `ENTRY_STRETCH_MAX_ATR`; a stretch that can't be measured holds
as the abstention `stretch_unread`, never a pass.

    stretch = (price - SMA20) / ATR14

Both averages are read from COMPLETED daily bars only (`held_stop.completed_bars`: bars
dated before `as_of`, so today's partial bar never enters), against the price passed in.
`stretch_atr` / `stretch_verdict` take the threshold as an argument (the C0 readout passes
it); the live check imports `ENTRY_STRETCH_MAX_ATR`. Never import `entry_rr_hold`,
`budget_view` or `watchlist_advisor` here (an import cycle through `entry_eligibility`): the
caller computes Grow Today's lane and passes it in.

Pure, no I/O, never raises: anything that can't be measured reads None / "unread", and
"unread" is never "clear".
"""
from __future__ import annotations

import math
from datetime import date

import pandas as pd

from stock_analyzer import held_stop, indicators
from stock_analyzer.asset_type import ASSET_TYPE_ETF
from stock_analyzer.constants import (
    ENTRY_STRETCH_ATR_BARS,
    ENTRY_STRETCH_MAX_ATR,
    ENTRY_STRETCH_SMA_BARS,
)
from stock_analyzer.rr_readout import fmt_ratio_vs

SMA_BARS = ENTRY_STRETCH_SMA_BARS
ATR_BARS = ENTRY_STRETCH_ATR_BARS

CHECK_STRETCH = "stretch"
CHECK_UNREAD = "stretch_unread"

_LANE_DETAIL = "🏠 Grow Today decides this name's entry"
_CLEARS_UNREAD = ("its daily price history and price can be read — re-checked every time "
                  "you open this page")
_WHY_TEXT = {
    "no_history": "no daily price history",
    "short_history": f"fewer than {SMA_BARS} completed daily bars",
    "no_price": "no current price",
    "no_average": "its 20-day average or ATR couldn't be computed",
    "error": "the measure failed",
}


def _finite_positive(x) -> float | None:
    if isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and v > 0 else None


def _unread(why: str) -> dict:
    return {"state": "unread", "stretch": None, "sma": None, "atr": None, "why": why}


def measure(df, as_of: date, price) -> dict:
    """``{"state": "ok"|"unread", "stretch", "sma", "atr", "why"}`` over the completed bars
    before `as_of` (`why` is None when ok).

    Unread `why` codes: ``no_history`` (df None, not a frame, or missing High / Low /
    Close), ``short_history`` (fewer than `SMA_BARS` completed bars), ``no_price`` (not a
    finite positive number), ``no_average`` (NaN SMA / ATR or ATR <= 0), ``error``. Never
    raises."""
    try:
        if not isinstance(df, pd.DataFrame) or not {"High", "Low", "Close"} <= set(df.columns):
            return _unread("no_history")
        bars = held_stop.completed_bars(df, as_of)
        if len(bars) < SMA_BARS:
            return _unread("short_history")
        px = _finite_positive(price)
        if px is None:
            return _unread("no_price")
        sma = float(indicators.sma(bars["Close"], SMA_BARS).iloc[-1])
        atr = float(indicators.atr(bars["High"], bars["Low"], bars["Close"], ATR_BARS).iloc[-1])
        if not (math.isfinite(sma) and math.isfinite(atr)) or atr <= 0:
            return _unread("no_average")
        out = (px - sma) / atr
        if not math.isfinite(out):
            return _unread("no_average")
        return {"state": "ok", "stretch": out, "sma": sma, "atr": atr, "why": None}
    except Exception:
        return _unread("error")


def stretch_atr(df, as_of: date, price) -> float | None:
    """(price - SMA20) / ATR14 over the completed bars before `as_of`, or None.

    None when: fewer than 20 completed bars, `price` is not a finite positive number,
    the SMA20 or ATR14 is NaN, ATR <= 0, or the frame is unusable. Exactly
    ``measure(...)["stretch"]``."""
    return measure(df, as_of, price)["stretch"]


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


def fmt_over(stretch, max_atr) -> str:
    """A stretch printed so it never reads as the limit it is past: the fewest of 1, 2 or 3
    decimals whose rounded value is STRICTLY greater than `max_atr` (3.52 -> "3.52", 3.56 ->
    "3.6", 4.0 -> "4.0", 3.501 -> "3.501"); when none of the three is, "just over <max>"
    (3.5001). For a stretch above `max_atr` only."""
    try:
        s = float(stretch)
        m = float(max_atr)
        for d in (1, 2, 3):
            txt = f"{s:.{d}f}"
            if float(txt) > m:
                return txt
        return f"just over {m:g}"
    except Exception:
        return "n/a"


def _unread_hold(why: str) -> dict:
    return {"kind": "hold", "check": CHECK_UNREAD, "gate_id": None,
            "reason": f"the price stretch couldn't be measured ({_WHY_TEXT.get(why, _WHY_TEXT['error'])})",
            "clears_when": _CLEARS_UNREAD, "gate_value": None,
            "gate_threshold": ENTRY_STRETCH_MAX_ATR}


def entry_result(bundle, as_of: date, grow_lane) -> dict:
    """The live entry-stretch check for one name; never raises. One of four results:

    * in lane (`grow_lane` True): a ``passed`` note, Grow Today decides this name's entry;
    * unread: a ``hold`` ``stretch_unread`` (an abstention: no gate id, no ledger row);
    * a ``hold`` ``stretch`` when the stretch is strictly above `ENTRY_STRETCH_MAX_ATR`,
      stating the price at which it clears (exact for today: the SMA and ATR are completed-bar
      values, only the price moves);
    * otherwise a ``passed`` note with the stretch.

    A fund's hold carries ``same_check`` None (no other surface applies this check to a fund:
    the Watchlist has no fund branch), the `entry_rr_hold._fund_hold` precedent."""
    try:
        if grow_lane is True:
            return {"kind": "passed", "check": CHECK_STRETCH, "lane": True,
                    "detail": _LANE_DETAIL}
        b = bundle if isinstance(bundle, dict) else None
        m = measure(None if b is None else b.get("df"), as_of,
                    None if b is None else b.get("current_price"))
        if m["state"] != "ok":
            return _unread_hold(m["why"])
        s = m["stretch"]
        mx = ENTRY_STRETCH_MAX_ATR
        if s > mx:
            price = float(b["current_price"])
            p_star = m["sma"] + mx * m["atr"]
            pct = (p_star / price - 1) * 100
            inside = ("less than 0.1% below today's price" if pct > -0.05 else f"{pct:+.1f}%")
            h = {"kind": "hold", "check": CHECK_STRETCH, "gate_id": None,
                 "reason": (f"the price is {fmt_over(s, mx)} ATRs above its 20-day average, "
                            f"past the {mx:g} ATR entry limit"),
                 "clears_when": (f"the price is at or below about {p_star:.2f} ({inside}), "
                                 f"where it is {mx:g} ATRs above its 20-day average; the "
                                 "level moves with each session's close"),
                 "gate_value": s, "gate_threshold": mx}
            if b.get("asset_type") == ASSET_TYPE_ETF:
                h["same_check"] = None
            return h
        side = "above" if s >= 0 else "below"
        return {"kind": "passed", "check": CHECK_STRETCH, "stretch": s,
                "detail": (f"{fmt_ratio_vs(abs(s), mx)} ATRs {side} its 20-day average — "
                           f"inside the {mx:g} ATR entry limit")}
    except Exception:
        return _unread_hold("error")

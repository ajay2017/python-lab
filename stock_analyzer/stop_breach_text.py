"""Wording for a stop-breach card's "why" line.

A breach fires when the stored `Gap to Stop (%)` (rounded to
`GAP_TO_STOP_ROUND_DECIMALS` in portfolio.build_portfolio_df) is <= 0, so a
price a hair ABOVE the stop (gap rounds to +0.0%) still counts as breached.
It also fires, with `close_breach=True`, when the last close the app has broke
the stop and the live price sits above it inside `STOP_RECOVERY_MARGIN_PCT`
(`stop_breach_timing.margin_close_breach`). "below the stop" is false for both
cases; this module picks the sentence that matches the price/stop relation
without changing the breach test itself.
The sentence avoids "closed" because the in-app Brief passes a LIVE intraday
price (only the premarket cron and after-close runs use a close). The stop
label is trimmed of a trailing "stop" because portfolio.py's stop types can
already end in it ("ATR Stop"), which would read "the ATR Stop stop".
Pure; shared by daily_briefing and headless_alert_engine so they can't drift.
"""
from __future__ import annotations

import math

from stock_analyzer.constants import GAP_TO_STOP_ROUND_DECIMALS, STOP_RECOVERY_MARGIN_PCT


def _finite(x) -> bool:
    try:
        return x is not None and math.isfinite(float(x))
    except (TypeError, ValueError):
        return False


def _money(x) -> str:
    try:
        return f"{float(x):.2f}"
    except (TypeError, ValueError):
        return "n/a"


def _label(stop_type) -> str:
    """Stop-type label without a trailing word "stop" (case-insensitive)."""
    t = "" if stop_type is None else str(stop_type).strip()
    if t.lower() == "stop":
        return ""
    if t.lower().endswith(" stop"):
        t = t[:-5].rstrip()
    return t


def breach_why(price, stop, stop_type, gap, close_breach=False) -> str:
    """The "why" sentence for a stop breach (see module docstring).

    `close_breach` (BreachBuildMarginSplit): the card stands on the last close the app has (on
    a stale row, older than the last completed session) at or below the stop while the live
    price is above it, inside the recovery margin; the sentence says that instead of "a gap
    that rounds to 0".  False (default) leaves every other caller unchanged."""
    try:
        gap_txt = f"{float(gap):+.{GAP_TO_STOP_ROUND_DECIMALS}f}"
    except (TypeError, ValueError):
        gap_txt = "n/a"
    label = _label(stop_type)
    stop_phrase = f"the {label} stop" if label else "the stop"
    if _finite(price) and _finite(stop) and float(price) >= float(stop):
        if close_breach:
            return (
                f"Price ${_money(price)} is just above {stop_phrase} "
                f"${_money(stop)} (gap {gap_txt}%), within the "
                f"{STOP_RECOVERY_MARGIN_PCT:g}% recovery margin, and the last "
                f"close the app has was at or below it, so the breach stands."
            )
        return (
            f"Price ${_money(price)} is at or just above {stop_phrase} "
            f"${_money(stop)} (gap {gap_txt}%): a gap that rounds to 0 "
            f"counts as a breach."
        )
    return (
        f"Price ${_money(price)} is below {stop_phrase} "
        f"${_money(stop)} (gap {gap_txt}%)."
    )


def live_breach_caption(live_px, stop) -> str | None:
    """Caption for a confirmed (active) stop breach at the live price.

    `util.stop_recovery_state` keeps a breach active until the live price is
    more than STOP_RECOVERY_MARGIN_PCT above the stop, so the live price can be
    at or slightly above the stop; "still below" is false there.
    """
    if not (_finite(live_px) and _finite(stop)):
        return None
    px, st_ = float(live_px), float(stop)
    if px <= 0 or st_ <= 0:
        return None
    if px < st_:
        return f"⚠️ Breach confirmed at live price ${px:.2f} — still below stop ${st_:.2f}."
    return (
        f"⚠️ Live price ${px:.2f} is at or just above the stop ${st_:.2f}, "
        f"within the {STOP_RECOVERY_MARGIN_PCT:g}% recovery margin, so the breach still stands."
    )


def stop_noun(stop_type) -> str:
    """The stop's own name as a noun phrase for a sentence ("your <noun> $X").
    The label never doubles the word "stop": a held-stop label such as
    "Trailing Stop" becomes "trailing stop", a profit-lock tier ("Protect 25%
    gain") a parenthetical, "Prior-close ATR" "prior-close ATR stop"."""
    t = "" if stop_type is None else str(stop_type).strip()
    if not t or t == "Stop Unavailable":
        return "stop"
    if t == "Manual":
        return "manual stop"
    if t in ("Entry Stop", "Trailing Stop"):
        return t[:-5].lower() + " stop"
    if t == "ATR Stop":
        return "ATR stop"
    if t == "Prior-close ATR":
        return "prior-close ATR stop"
    if t == "Fallback Stop":
        return "fallback stop"
    if t == "Carried Stop":
        return "carried stop"
    return f"profit-lock stop ({t})"


# The Brief claim in the Signals breach line; signals_headline swaps it out
# when the Brief is unavailable or the breach has resolved.
BRIEF_SELL_CLAUSE = "Today's Brief says sell at the next open"


def alert_breach_msg(ticker, gap, stop, timing=None) -> str:
    """Signals Active Alerts line for a stop at or past the price (gap <= 0,
    the rounded gap the breach rule uses). Exactly one `$`, so Streamlit's
    markdown never pairs two as LaTeX.

    `timing` (a `stop_breach_timing.decide` result): the line then says WHEN the Brief
    calls the sale ("breached intraday" when only today's price is below the stop).
    `timing=None` keeps the legacy "sell at the next open" clause."""
    try:
        g = float(gap)
    except (TypeError, ValueError):
        g = 0.0
    where = (f"is {abs(g):.{GAP_TO_STOP_ROUND_DECIMALS}f}% below its stop" if g < 0
             else "is at or just above its stop")
    if timing is None:
        return (f"⛔ **{ticker}** {where} ${_money(stop)} — breached; "
                + BRIEF_SELL_CLAUSE)
    from stock_analyzer import stop_breach_timing as _sbt
    breached = "breached intraday" if _sbt.is_watch_close(timing) else "breached"
    return (f"⛔ **{ticker}** {where} ${_money(stop)} — {breached}; "
            f"Today's Brief says {_sbt.clause(timing)}")

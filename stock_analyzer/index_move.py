"""A day move spans exactly ONE NYSE session (IndexReadMissingSession; owner 2026-12-23,
U1-U6 as recommended; spec c:/tmp/yahoo_lag/index_read_planner_spec.md).

``market_indices`` used to take ``iloc[-1]`` and ``iloc[-2]`` of a 2-day download with no check
that the two bars were consecutive sessions. When Yahoo drops a session (12-22 was absent from
every symbol on 2026-12-23) the two bars can be days apart and the code would label a
multi-day move as today's: +0.40% "flat" instead of the true +0.83% "bull", or a -1% day
hidden inside a two-day move that reads flat, not bear. This module makes "the last two valid
bars are adjacent sessions" an explicit, positive, fail-closed test.

* ``one_session_move(index, closes, expected, today)``: ``ok`` is True only when the last two
  valid bars P and L satisfy ``P == previous_trading_day(L)`` (and L is itself a session).
  Anything else, including any exception, is ``ok`` False. The decision never reads
  ``missing``; it only NAMES the gap for wording. It deliberately does not use
  ``history_holes.missing_sessions`` to decide: that returns None on an error (unchecked), which a
  caller could mistake for "no gap" (fails open).
* ``ticker_day_move`` / ``session_span`` / ``nyse_calendar_applies`` (IndexDayChangeSiblings,
  owner 2026-12-23, Q1-Q7 as recommended): the same one-session test for a single name, for the
  three sibling readers (the movers scan, 🏠 Research a ticker's Price line, the EOD SPY
  pullback). A plain US symbol is held to NYSE adjacency; a foreign symbol keeps the two-bar
  read (its own calendar), so a Korean holiday never reads as a missing NYSE close.
* ``IndexMoveGap`` is a ``ProviderUnavailable`` carrying the cause, so the orchestrator's
  failover control flow and all six consumers' ``except Exception`` stay unchanged.
* ``trend_cause`` names the one trend failure we can prove: the S&P 500 has no close ON the
  as-of session.

Pure: no clock (the caller passes ``expected`` and ``today``), no streamlit, no db, no network.
Nothing is compared against a policy value: "a day move is one session" is a definition,
not a policy value. ``data`` is looked up at CALL time (``_previous_trading_day`` /
``_is_trading_day``): ``data`` imports the providers and the provider imports this module
lazily, so a module-level import of ``data`` here would be a cycle risk.
"""
from __future__ import annotations

import math
from datetime import date, timedelta

from stock_analyzer import index_bar
from stock_analyzer.providers.base import ProviderUnavailable

# A loop guard for NAMING a gap (never a decision): two bars further apart than this many
# calendar days are not walked, so the cause names nothing and the generic text shows.
_NAME_WALK_DAYS = 10


def _previous_trading_day(d: date) -> date:
    from stock_analyzer import data as _data
    return _data.previous_trading_day(d)


def _is_trading_day(d: date) -> bool:
    from stock_analyzer import data as _data
    return _data.is_trading_day(d)


def _fail(bars=(), missing=()) -> dict:
    last = bars[-1][0] if bars else None
    prev = bars[-2][0] if len(bars) >= 2 else None
    return {"ok": False, "price": None, "prev": None, "bar_session": last,
            "prev_session": prev, "missing": tuple(missing)}


def _valid_bars(index, closes) -> list:
    """[(ET session date, close)] sorted by date, one per date (the last wins), finite
    positive closes only. Raises on a shape it can't read (the caller fails closed)."""
    if len(index) != len(closes):
        raise ValueError("index and closes differ in length")
    by_day = {}
    for ts, c in zip(index, closes):
        d = index_bar.bar_session(ts)
        if d is None:
            continue
        try:
            v = float(c)
        except (TypeError, ValueError):
            continue
        if math.isfinite(v) and v > 0:
            by_day[d] = v
    return sorted(by_day.items())


def _name_gap(bars, expected, today) -> tuple:
    """The sessions to NAME as missing (wording only; the decision never reads this)."""
    try:
        if len(bars) >= 2:
            p, l = bars[-2][0], bars[-1][0]
            if (l - p).days > _NAME_WALK_DAYS:
                return ()
            days = []
            d = p + timedelta(days=1)
            while d < l:
                if _is_trading_day(d):
                    days.append(d)
                d += timedelta(days=1)
            out = tuple(days)
        elif len(bars) == 1:
            l = bars[0][0]
            if isinstance(expected, date) and l < expected:
                out = (expected,)
            elif isinstance(expected, date) and l == expected:
                out = (_previous_trading_day(l),)
            else:
                out = ()
        else:
            out = ()
        if isinstance(today, date):
            # a session that is today's own never reads as a missing close: Yahoo may simply
            # not have rolled the day yet (just after the open)
            out = tuple(d for d in out if d < today)
        return out
    except Exception:
        return ()


def one_session_move(index, closes, expected=None, today=None) -> dict:
    """``{"ok", "price", "prev", "bar_session", "prev_session", "missing"}`` for a bar series.

    ``index`` holds the bar labels (tz-aware labels are read in ET, naive ones as the session
    date) and ``closes`` the closes, same length. Non-finite and non-positive closes are not
    bars; dates are sorted and de-duplicated. ``ok`` is True iff there are at least two valid
    bars, the last two are P and L, L is a trading day and ``P == previous_trading_day(L)``;
    then ``price`` / ``prev`` are L's and P's closes. Any other shape, and any exception, is
    ``ok`` False with ``price`` / ``prev`` None (fail closed).

    ``missing`` (wording only): the trading days strictly between P and L; with ONE bar L,
    ``(expected,)`` when L is before the expected session or ``(previous_trading_day(L),)``
    when L is the expected session; else ``()``. ``today`` (optional): a missing session on
    or after it is never named. Never raises."""
    try:
        bars = _valid_bars(index, closes)
    except Exception:
        return _fail()
    try:
        if len(bars) >= 2:
            (p_day, p_px), (l_day, l_px) = bars[-2], bars[-1]
            if _is_trading_day(l_day) and p_day == _previous_trading_day(l_day):
                return {"ok": True, "price": l_px, "prev": p_px, "bar_session": l_day,
                        "prev_session": p_day, "missing": ()}
    except Exception:
        return _fail(bars)
    return _fail(bars, _name_gap(bars, expected, today))


# ── a single name's day move (IndexDayChangeSiblings) ───────────────────────

def nyse_calendar_applies(ticker) -> bool:
    """True for a plain US symbol (``[A-Z]{1,5}`` with an optional ``-XX`` class suffix), the
    one shape NYSE adjacency is a fact for. A foreign listing (``SHOP.TO``, ``000660.KS``) or
    a crypto pair (``BTC-USD``) trades on its own calendar, so it keeps the two-bar read.
    ``.fullmatch`` on the upper-cased symbol, with the ONE regex ``protective_coverage``
    owns (looked up at call time: that module imports ``data``). Never raises."""
    try:
        if not isinstance(ticker, str):
            return False
        from stock_analyzer.protective_coverage import _US_SYMBOL
        return _US_SYMBOL.fullmatch(ticker.strip().upper()) is not None
    except Exception:
        return False


def _finite_closes(closes) -> list:
    """The finite, positive closes in order (dates ignored); raises on a shape it can't read."""
    out = []
    for c in closes:
        try:
            v = float(c)
        except (TypeError, ValueError):
            continue
        if math.isfinite(v) and v > 0:
            out.append(v)
    return out


def _ticker_move(state, *, pct=None, price=None, prev=None, bar_session=None,
                 prev_session=None, missing=(), cause=None, checked=False) -> dict:
    return {"state": state, "pct": pct, "price": price, "prev": prev,
            "bar_session": bar_session, "prev_session": prev_session,
            "missing": tuple(missing), "cause": cause, "calendar_checked": checked}


def ticker_day_move(ticker, index, closes, today=None) -> dict:
    """One ticker's day move, the named-session way. ``{"state", "pct", "price", "prev",
    "bar_session", "prev_session", "missing", "cause", "calendar_checked"}``.

    ``state``: ``ok`` (a measured move), ``gap`` (two or more closes that are NOT adjacent
    NYSE sessions, or an undated series: no move is claimed; ``cause`` names the missing
    session when it can, else says the last two closes aren't consecutive sessions), or
    ``short`` (fewer than two usable closes). A plain US symbol is read through
    ``one_session_move`` (``calendar_checked`` True); any other symbol keeps the last two
    finite closes with no NYSE claim (``calendar_checked`` False). Never raises."""
    name = str(ticker)
    try:
        finite = _finite_closes(closes)
    except Exception:
        return _ticker_move("short")
    if len(finite) < 2:
        return _ticker_move("short")
    try:
        bars = _valid_bars(index, closes)
    except Exception:
        bars = []
    if not nyse_calendar_applies(ticker):
        if len(bars) >= 2:
            (p_day, p_px), (l_day, l_px) = bars[-2], bars[-1]
        else:
            p_day, l_day, p_px, l_px = None, None, finite[-2], finite[-1]
        return _ticker_move("ok", pct=(l_px / p_px - 1) * 100, price=l_px, prev=p_px,
                            bar_session=l_day, prev_session=p_day, checked=False)
    mv = one_session_move(index, closes, None, today)
    if mv["ok"]:
        return _ticker_move("ok", pct=(mv["price"] / mv["prev"] - 1) * 100,
                            price=mv["price"], prev=mv["prev"], bar_session=mv["bar_session"],
                            prev_session=mv["prev_session"], checked=True)
    missing = mv["missing"]
    cause = (cause_text({name: missing}) if missing else None) \
        or f"{name}'s last two closes aren't consecutive sessions"
    return _ticker_move("gap", bar_session=mv["bar_session"], prev_session=mv["prev_session"],
                        missing=missing, cause=cause, checked=True)


def session_span(ticker, index, closes, back) -> "dict | None":
    """The move across the last ``back`` valid bars, with the TRUE session count it spans.

    ``{"pct", "sessions", "start_session", "bar_session"}`` or None (fewer than ``back + 1``
    valid dated bars, or any error). Valid bars only (NaN / non-positive rows are not bars). A
    plain US symbol's ``sessions`` is the NYSE sessions in (start, last] (a dropped session
    makes 5 bars span 6); any other symbol's is ``back``. Never raises."""
    try:
        bars = _valid_bars(index, closes)
        if len(bars) < back + 1 or back < 1:
            return None
        (s_day, s_px), (l_day, l_px) = bars[-(back + 1)], bars[-1]
        if nyse_calendar_applies(ticker):
            from stock_analyzer import data as _data
            sessions = _data.trading_sessions_between(s_day, l_day)
        else:
            sessions = back
        return {"pct": (l_px / s_px - 1) * 100, "sessions": sessions,
                "start_session": s_day, "bar_session": l_day}
    except Exception:
        return None


# ── wording + the typed exception ────────────────────────────────────────────

def _fmt_days(days) -> str:
    from stock_analyzer import market_trend
    names = [market_trend.fmt_session(d) for d in days]
    if len(names) == 1:
        return names[0]
    return ", ".join(names[:-1]) + " or " + names[-1]


fmt_days = _fmt_days        # the public name the sibling readers use


def cause_text(missing_by_short) -> "str | None":
    """"Yahoo has no S&P 500 close for Tue Dec 22" (two days: "for Mon Dec 21 or Tue Dec 22"),
    from ``{short: (dates...)}``. The S&P 500 is named when it is gapped; else the first
    gapped index. None when no index has a named day. The ONE wording source. Never raises."""
    try:
        if not isinstance(missing_by_short, dict):
            return None
        gapped = {k: tuple(v) for k, v in missing_by_short.items()
                  if isinstance(v, (list, tuple)) and v}
        if not gapped:
            return None
        short = "S&P 500" if "S&P 500" in gapped else next(iter(gapped))
        return f"Yahoo has no {short} close for {_fmt_days(sorted(gapped[short]))}"
    except Exception:
        return None


class IndexMoveGap(ProviderUnavailable):
    """Every index's day move was unreadable because a trading session is missing from
    Yahoo's history. A ``ProviderUnavailable``, so the orchestrator's failover and every
    consumer's ``except Exception`` behave exactly as for any other index failure.
    ``str(e)`` is the cause text (the cron's "market tone fetch failed: {e}" reads it)."""

    def __init__(self, missing_by_short=None):
        self.missing_by_short = missing_by_short if isinstance(missing_by_short, dict) else {}
        self.cause_text = cause_text(self.missing_by_short)
        super().__init__(self.cause_text or "no index has a one-session move")


# ── the trend's missing as-of close ──────────────────────────────────────────

def trend_cause(close_frame, as_of) -> "dict | None":
    """``{"session": as_of, "last_session": <the last valid ^GSPC date before as_of, or
    None>}`` when the S&P 500 has no valid close ON ``as_of``; None in every other case
    (no frame, no ^GSPC column, the close exists), so the generic text stays. Never raises."""
    try:
        if close_frame is None or "^GSPC" not in close_frame.columns or not isinstance(as_of, date):
            return None
        col = close_frame["^GSPC"]
        days = [d for d, _ in _valid_bars(col.index, col.values)]
        if as_of in days:
            return None
        before = [d for d in days if d < as_of]
        return {"session": as_of, "last_session": before[-1] if before else None}
    except Exception:
        return None


def trend_cause_text(cause) -> "str | None":
    """"Yahoo has no S&P 500 close for Tue Dec 22" from a ``trend_cause`` dict, else None."""
    try:
        if not isinstance(cause, dict) or not isinstance(cause.get("session"), date):
            return None
        return f"Yahoo has no S&P 500 close for {_fmt_days([cause['session']])}"
    except Exception:
        return None

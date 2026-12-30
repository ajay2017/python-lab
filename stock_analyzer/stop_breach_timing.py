"""When a breached stop turns into a sale: split by cause, by clock (StopBreachNextOpenInSession).

WHY (owner decision 2026-12-08)
-------------------------------
A held stop is built from COMPLETED sessions only (`held_stop`), so it is fixed for the whole
session.  A live price can sit below it intraday, and until now every such reading said
"sell at the next open" even at 10:30 on a day the stock might still close back above the
stop.  The owner's rule, split by CAUSE:

  (a) the stop broke at a COMPLETED close and the market is open -> sell now (today's open
      has already passed);
  (b) only today's live price is below the stop (the last completed close was above it) ->
      watch the close; if it closes below, sell at the next open;
  (c) before the open -> today's open; after the close, on a weekend or a holiday -> the
      next open, with its date.

A last close the app could not confirm in session is CONDITIONAL wording ("sell now if
Monday's close was at or below the stop then in force ... otherwise only if today closes
below"): the owner chose that over guessing either way.

EQUIVALENCE ARGUMENT (why today's held stop stands in for "the stop at that close")
-----------------------------------------------------------------------------------
`held_stop.compute_held_stop` builds the stop for session D only from bars before D
(`completed_bars` drops bars dated as_of).  The trailing component a bar s adds is
Close_s - HELD_TRAIL_ATR_MULT x ATR_s, strictly below Close_s; the ratchet floor is
avg x (1 + floor_pct), and every `STOP_RATCHET_LEVELS` floor_pct is below its own
threshold, so the floor sits strictly below the high-water close that earned it.  Hence a
close C_s breaches stop_{s+1} exactly when it breached stop_s (test-pinned over random
walks in tests/test_held_stop.py).  On the buy day the app shows the `_buy_day` stop
(`held_stop_wiring._one` routes `ep.start >= as_of` there): fill - initial_mult x ATR at
the last completed session, the same value the entry anchor takes the next session, so the
argument holds from the first close of the episode (test-pinned against `_buy_day`).

The argument does NOT hold, and is handled here, for:

  * a MANUAL stop set after that close: the stop that stood then was `auto_stop`;
  * a position bought TODAY (`stop_since` after the previous trading day): no stop of it
    stood at the last close -> INTRADAY;
  * a position that began after the last readable close (a stale frame) -> UNKNOWN;
  * a `prior_session` basis with no applied carry: that stop is rebuilt every day as the
    prior close minus a multiple of ATR, so it is always below its own prior close and a
    close breach can't be seen from it.  A gap above zero is then UNKNOWN, never INTRADAY
    (a gap at or below zero is still a close breach).

RESIDUALS (named, not handled; today's stop may differ from the stop at the last close):
a floor lapse; a partial-basis ATR re-seed on a rolling frame; a vendor dividend
re-adjustment of past closes; a manual stop re-saved after the close (`set_at` is rewritten
on every save, so the comparison falls back to `auto_stop`); an ADD on the last-close day or
today restarting the ratchet window (`episode["last_buy"]`), which can lower today's stop
(a close that broke the old, higher stop then reads "watch the close", still a breach, only
softer timing wording); and a buy-day fill that `_buy_day` rejected but the next session's
entry anchor accepts (errs toward a sale).

FALLBACK: a clock that is not an aware datetime, or any exception, gives NO_CLOCK and the
legacy text ("Sell all S at the next open - mechanical stop rule.").  Whenever the app can't
confirm what stood at the last close (close unread, frame older than the previous trading
day with the close above the stop, an unreadable manual set time, a rebuilt `prior_session`
stop) the cause is UNKNOWN (CHECK_CLOSE in session).

Pure: the clock is always passed in.  No streamlit, no db, no network, no new constants.
No function here raises.
"""
from __future__ import annotations

import math
from datetime import date

import pandas as pd

from stock_analyzer import session_phase
from stock_analyzer.act_today_precedence import gap_to_stop_pct
from stock_analyzer.constants import STOP_RECOVERY_MARGIN_PCT
from stock_analyzer.data import previous_trading_day
from stock_analyzer.market_time import ET
from stock_analyzer.text_fmt import share_word
from stock_analyzer.util import stop_recovery_state

# cause of a breach
CLOSE, INTRADAY, UNKNOWN = "close", "intraday", "unknown"
# what to do and when
SELL_NOW, WATCH_CLOSE, TODAY_OPEN, NEXT_OPEN, CHECK_CLOSE, NO_CLOCK = (
    "sell_now", "watch_close", "today_open", "next_open", "check_close", "no_clock")

_WHENS = (SELL_NOW, WATCH_CLOSE, TODAY_OPEN, NEXT_OPEN, CHECK_CLOSE, NO_CLOCK)


# ── small parsers ────────────────────────────────────────────────────────────
def _num(v) -> "float | None":
    """A finite float, or None (None / NaN / inf / text)."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _to_date(v) -> "date | None":
    """A date from a date, datetime, Timestamp or ISO string; None when unreadable.
    A tz-aware value is read as its ET calendar day."""
    try:
        if v is None:
            return None
        if isinstance(v, float) and math.isnan(v):
            return None
        ts = pd.Timestamp(v)
        if pd.isna(ts):
            return None
        if ts.tzinfo is not None:
            ts = ts.tz_convert(ET)
        return ts.date()
    except Exception:
        return None


def _clean(v):
    """NaN / NaT / pd.NA -> None; anything else unchanged."""
    try:
        if v is None:
            return None
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return v


def _day(d: date) -> str:
    """'Tue Dec 8' (no %-d: it breaks on Windows)."""
    return f"{d:%a} {d:%b} {d.day}"


def _result_cause(cause, close_session=None, check_session=None, reason="") -> dict:
    return {"cause": cause, "close_session": close_session,
            "check_session": check_session, "reason": reason}


# ── the cause of a breach ────────────────────────────────────────────────────
def breach_cause(*, stop, last_close, last_session, expected_session, stop_type,
                 auto_stop, manual_set_at, stop_since, today,
                 stop_basis=None, carried=None) -> dict:
    """Why the stop reads breached, for a pre-open or in-session clock.

    Returns ``{"cause", "close_session", "check_session", "reason"}``; cause is CLOSE (the
    last completed close was at or below the stop that stood then), INTRADAY (it was above,
    or no stop of this position stood at it) or UNKNOWN (the app can't confirm what stood
    at that close).  `expected_session` is the previous trading day; `stop_basis` /
    `carried` are the row's "Stop Basis" / "Stop Carried" (a float only when a carry
    applied).  Never raises."""
    try:
        ls = _to_date(last_session)
        ss = _to_date(stop_since)
        # 1. when the position began relative to the last completed close
        if ss is not None:
            if ((expected_session is not None and ss > expected_session)
                    or (expected_session is None and today is not None and ss >= today)):
                return _result_cause(
                    INTRADAY,
                    reason="bought today: no stop of this position stood at the last close")
            if ls is not None and ss > ls:
                return _result_cause(
                    UNKNOWN, check_session=expected_session,
                    reason="the position began after the last readable close")
        # 2. the last completed close must be readable and be a completed session
        c = _num(last_close)
        if c is None or c <= 0 or ls is None:
            return _result_cause(UNKNOWN, check_session=expected_session,
                                 reason="last completed close not readable")
        if expected_session is not None and ls > expected_session:
            return _result_cause(UNKNOWN, check_session=expected_session,
                                 reason="last session is not a completed session")
        # 3. the stop that stood at that close
        is_manual = str(stop_type) == "Manual"
        stop_at_close = _num(stop)
        if is_manual:
            set_at = pd.to_datetime(manual_set_at, utc=True, format="ISO8601",
                                    errors="coerce")
            if pd.isna(set_at):
                return _result_cause(UNKNOWN, check_session=expected_session,
                                     reason="manual stop set time not readable")
            if set_at >= session_phase.session_close(ls):
                stop_at_close = _num(auto_stop)
                if stop_at_close is None:
                    return _result_cause(
                        INTRADAY, reason="manual stop set after that close; no automatic "
                                         "stop stood then")
        if stop_at_close is None or stop_at_close <= 0:
            return _result_cause(UNKNOWN, check_session=expected_session,
                                 reason="stop not readable")
        # 4-6. the same rounding as the live Gap to Stop
        g = gap_to_stop_pct(c, stop_at_close)
        if g is None:
            return _result_cause(UNKNOWN, check_session=expected_session,
                                 reason="gap not computable")
        if g <= 0:
            return _result_cause(CLOSE, close_session=ls,
                                 reason="the last completed close was at or below the stop")
        if not is_manual and stop_basis == "prior_session" and _num(carried) is None:
            return _result_cause(
                UNKNOWN, check_session=expected_session,
                reason="the stop is rebuilt from the prior close each day, so the stop "
                       "that stood at that close is not known")
        if expected_session is None or ls == expected_session:
            return _result_cause(INTRADAY,
                                 reason="the last completed close was above the stop")
        return _result_cause(UNKNOWN, check_session=expected_session,
                             reason="last close is older than the previous session")
    except Exception:
        return _result_cause(UNKNOWN, check_session=expected_session,
                             reason="breach cause could not be read")


# ── the decision ─────────────────────────────────────────────────────────────
def _no_clock(reason="no usable clock") -> dict:
    return {"when": NO_CLOCK, "cause": None, "phase": session_phase.UNKNOWN, "today": None,
            "close_session": None, "check_session": None, "next_session": None,
            "reason": reason}


def decide(now_et, *, stop, last_close, last_session, stop_type=None, auto_stop=None,
           manual_set_at=None, stop_since=None, stop_basis=None, carried=None) -> dict:
    """``{"when", "cause", "phase", "today", "close_session", "check_session",
    "next_session", "reason"}`` for a breached stop at the clock reading `now_et`.

    `when` is SELL_NOW / WATCH_CLOSE / TODAY_OPEN / NEXT_OPEN / CHECK_CLOSE, or NO_CLOCK for
    a clock that is not an aware datetime or any exception.  Never raises."""
    try:
        ph = session_phase.phase(now_et)
        p = ph["phase"]
        if p == session_phase.UNKNOWN:
            return _no_clock()
        today = now_et.astimezone(ET).date()
        nxt = ph.get("next_session")
        base = {"phase": p, "today": today, "close_session": None, "check_session": None,
                "next_session": nxt, "cause": None, "reason": ""}
        if p in (session_phase.AFTER_CLOSE, session_phase.CLOSED_DAY):
            if nxt is None:
                return _no_clock("next session not found")
            return {**base, "when": NEXT_OPEN,
                    "reason": "market closed: the next open is the first chance to sell"}
        cd = breach_cause(stop=stop, last_close=last_close, last_session=last_session,
                          expected_session=previous_trading_day(today),
                          stop_type=stop_type, auto_stop=auto_stop,
                          manual_set_at=manual_set_at, stop_since=stop_since, today=today,
                          stop_basis=stop_basis, carried=carried)
        cause = cd["cause"]
        base.update(cause=cause, close_session=cd["close_session"],
                    check_session=cd["check_session"], reason=cd["reason"])
        if p == session_phase.PRE_OPEN:
            when = WATCH_CLOSE if cause == INTRADAY else TODAY_OPEN
        else:  # open
            when = {CLOSE: SELL_NOW, INTRADAY: WATCH_CLOSE}.get(cause, CHECK_CLOSE)
        if when in (WATCH_CLOSE, CHECK_CLOSE) and nxt is None:
            return _no_clock("next session not found")
        return {**base, "when": when}
    except Exception:
        return _no_clock("decision could not be made")


def close_breached(row, now_et) -> bool:
    """True only when the LAST COMPLETED close broke the stop that stood at it (BreachBuildMarginSplit).

    The stop rule's own basis is a completed close, so a name whose last close was at or below
    the stop is a breach even while the live price sits a hair above it (inside the recovery
    margin).  Reads the row like `decide_for_row` and asks `breach_cause` with `today` = the ET
    day of `now_et` and `expected_session` = the previous trading day, for a pre-open, in-session,
    weekend and holiday clock alike (on those the row's "Stop Last Session" IS that session: the
    held stop is built from bars before the ET as_of day).

    AFTER THE CLOSE of a trading day the row still ends at the previous session (today's bar is
    never in it), so it cannot show today's close; the most recent completed close is today's,
    which the live price stands for, and a caller reaching here with a gap above zero has today's
    close above the stop.  That is False, not a verdict read off yesterday's close.

    False for a clock that is not an aware datetime, an UNKNOWN or INTRADAY cause, or any
    exception.  Never raises."""
    try:
        p = session_phase.phase(now_et)["phase"]
        if p in (session_phase.UNKNOWN, session_phase.AFTER_CLOSE):
            return False
        today = now_et.astimezone(ET).date()

        def g(k):
            try:
                return _clean(row.get(k))
            except Exception:
                return None
        cd = breach_cause(stop=g("Stop"), last_close=g("Stop Last Close"),
                          last_session=g("Stop Last Session"),
                          expected_session=previous_trading_day(today),
                          stop_type=g("Stop Type"), auto_stop=g("Auto Stop"),
                          manual_set_at=g("Manual Stop Set At"), stop_since=g("Stop Since"),
                          today=today, stop_basis=g("Stop Basis"), carried=g("Stop Carried"))
        return cd["cause"] == CLOSE
    except Exception:
        return False


def margin_close_breach(gap, row, now_et) -> bool:
    """True when a gap ABOVE the stop but inside `STOP_RECOVERY_MARGIN_PCT` is still a breach:
    the view keeps such a card active (`util.stop_recovery_state` "active") and the last
    completed close was at or below the stop (`close_breached`).  False for a gap at or below
    zero (the caller's own `gap <= 0` test builds that card), a gap outside the margin, or an
    unreadable gap.  Never raises."""
    try:
        g = _num(gap)
        if g is None or g <= 0:
            return False
        if stop_recovery_state(g, STOP_RECOVERY_MARGIN_PCT) != "active":
            return False
        return close_breached(row, now_et)
    except Exception:
        return False


def row_breach_cause(row, now_et, *, last_close=None) -> "dict | None":
    """`breach_cause` for a portfolio row at `now_et`, read the way `close_breached` reads it
    (XcheckStraddleStop S2b): today = the ET day of `now_et`, expected_session = the previous
    trading day. `last_close` (another source's close for the SAME session) replaces the row's
    "Stop Last Close"; every other input is the row's. None for a clock that is not an aware
    datetime, an after-close clock (the row cannot show today's close) or any exception.
    Never raises."""
    try:
        p = session_phase.phase(now_et)["phase"]
        if p in (session_phase.UNKNOWN, session_phase.AFTER_CLOSE):
            return None
        today = now_et.astimezone(ET).date()

        def g(k):
            try:
                return _clean(row.get(k))
            except Exception:
                return None
        return breach_cause(stop=g("Stop"),
                            last_close=last_close if last_close is not None else g("Stop Last Close"),
                            last_session=g("Stop Last Session"),
                            expected_session=previous_trading_day(today),
                            stop_type=g("Stop Type"), auto_stop=g("Auto Stop"),
                            manual_set_at=g("Manual Stop Set At"), stop_since=g("Stop Since"),
                            today=today, stop_basis=g("Stop Basis"), carried=g("Stop Carried"))
    except Exception:
        return None


def close_label(d, today) -> str:
    """Public wrapper of `_close_label`: "Monday's close" for the previous trading day, else
    "the close on Thu Dec 3"; "the last close" when unreadable."""
    return _close_label(d, today)


def decide_for_row(row, now_et, *, stop=None) -> dict:
    """`decide` for a portfolio row (pandas Series or dict).

    Reads "Stop" (or the `stop` override), "Stop Type", "Auto Stop", "Stop Since",
    "Stop Last Close", "Stop Last Session", "Manual Stop Set At", "Stop Basis" and
    "Stop Carried"; a missing column or a NaN reads as None.  Never raises."""
    try:
        def g(k):
            try:
                return _clean(row.get(k))
            except Exception:
                return None
        return decide(now_et,
                      stop=stop if stop is not None else g("Stop"),
                      last_close=g("Stop Last Close"),
                      last_session=g("Stop Last Session"),
                      stop_type=g("Stop Type"),
                      auto_stop=g("Auto Stop"),
                      manual_set_at=g("Manual Stop Set At"),
                      stop_since=g("Stop Since"),
                      stop_basis=g("Stop Basis"),
                      carried=g("Stop Carried"))
    except Exception:
        return _no_clock("row could not be read")


# ── text ─────────────────────────────────────────────────────────────────────
def _valid(t) -> bool:
    return isinstance(t, dict) and t.get("when") in _WHENS


def _shares(shares_text) -> str:
    s = str(shares_text).strip()
    return f"{s} {share_word(s)}"


def _close_label(d, today) -> str:
    """'Monday's close' for the previous trading day, else 'the close on Thu Dec 3'."""
    try:
        if d is None:
            return "the last close"
        if today is not None and d == previous_trading_day(today):
            return f"{d:%A}'s close"
        return f"the close on {_day(d)}"
    except Exception:
        return "the last close"


def _when_open(t) -> str:
    """'tomorrow's open (Tue Dec 8)' when the next session is the next calendar day, else
    'the next open (Mon Dec 14)'."""
    nxt, today = t.get("next_session"), t.get("today")
    if nxt is None:
        return "the next open"
    if today is not None and (nxt - today).days == 1:
        return f"tomorrow's open ({_day(nxt)})"
    return f"the next open ({_day(nxt)})"


def _next_open_dated(t) -> str:
    nxt = t.get("next_session")
    return f"the next open ({_day(nxt)})" if nxt is not None else "the next open"


_LEGACY = "Sell all {s} at the next open — mechanical stop rule."


def _closed_check_close(t) -> bool:
    """True for a CHECK_CLOSE decision read on a closed market (after the close, or a weekend /
    holiday).  `decide` never returns that pair itself (a closed market is NEXT_OPEN there); it
    is reached only through `breach_retime`, which re-words a CHECK_CLOSE card built in session
    and read after the close.  Today's close is then unread by the page, so the words stay
    conditional but never say "now"."""
    return (t.get("when") == CHECK_CLOSE
            and t.get("phase") in (session_phase.AFTER_CLOSE, session_phase.CLOSED_DAY))


def directive(t, shares_text) -> str:
    """The sentence that tells the owner what to do and when."""
    try:
        s = _shares(shares_text)
        if not _valid(t):
            return _LEGACY.format(s=s)
        w, today = t["when"], t.get("today")
        if w == SELL_NOW:
            return (f"Sell all {s} now: the stop broke at "
                    f"{_close_label(t.get('close_session'), today)} and today's open "
                    f"has passed.")
        if w == WATCH_CLOSE:
            lead = ("Below the stop before the open; if today closes below"
                    if t.get("phase") == session_phase.PRE_OPEN
                    else "Below the stop intraday; if it closes below")
            return f"{lead}, sell all {s} at {_when_open(t)}."
        if w == TODAY_OPEN:
            return f"Sell all {s} at today's open — mechanical stop rule."
        if w == NEXT_OPEN:
            return f"Sell all {s} at {_next_open_dated(t)} — mechanical stop rule."
        if _closed_check_close(t):
            lab = _close_label(t.get("check_session"), today)
            return (f"Sell all {s} at {_next_open_dated(t)} if {lab} or today's close was at or "
                    f"below the stop then in force; the app couldn't confirm {lab} and this "
                    f"page hasn't read today's — open 🏠 Home to re-check.")
        if w == CHECK_CLOSE:
            return (f"Sell all {s} now if {_close_label(t.get('check_session'), today)} "
                    f"was at or below the stop then in force; the app couldn't confirm it. "
                    f"If it closed above, sell at {_when_open(t)} only if today closes below.")
        return _LEGACY.format(s=s)
    except Exception:
        return _LEGACY.format(s=str(shares_text))


def is_watch_close(t) -> bool:
    """True when `t` is a valid decision whose call is "watch the close" (below the stop
    only on today's live price).  Never raises."""
    try:
        return _valid(t) and t.get("when") == WATCH_CLOSE
    except Exception:
        return False


def trigger(t) -> str:
    """Why this is (or is not yet) the exit signal."""
    try:
        w = t.get("when") if _valid(t) else None
        if w == WATCH_CLOSE:
            return "Not the exit signal yet: today's close decides it."
        if w == CHECK_CLOSE:
            return ("The app couldn't confirm whether the last close broke the stop, so an "
                    "intraday dip can't be told from a close below it.")
    except Exception:
        pass
    return "Already breached — this is the exit signal, not a watch."


def action(t) -> str:
    """The card's action label."""
    try:
        if _valid(t) and t.get("when") == WATCH_CLOSE:
            return "WATCH THE CLOSE — Below Stop Intraday"
    except Exception:
        pass
    return "SELL — Stop Breached"


def clause(t) -> str:
    """A short mid-sentence phrase for the action; never contains a dollar sign."""
    try:
        if not _valid(t):
            return "sell at the next open"
        w, today = t["when"], t.get("today")
        if w == SELL_NOW:
            return f"sell now (the stop broke at {_close_label(t.get('close_session'), today)})"
        if w == WATCH_CLOSE:
            return f"sell at {_when_open(t)} only if it closes below the stop"
        if w == TODAY_OPEN:
            return "sell at today's open"
        if w == NEXT_OPEN:
            return f"sell at {_next_open_dated(t)}"
        if _closed_check_close(t):
            lab = _close_label(t.get("check_session"), today)
            return (f"sell at {_next_open_dated(t)} if {lab} or today's close was at or below "
                    f"the stop then in force (the app couldn't confirm it)")
        if w == CHECK_CLOSE:
            return (f"sell now if {_close_label(t.get('check_session'), today)} was at or "
                    f"below the stop then in force (the app couldn't confirm it), otherwise "
                    f"only if today closes below")
    except Exception:
        pass
    return "sell at the next open"


def email_directive(t, ticker, shares_text, stop) -> str:
    """The email's directive.  For a sell-at-an-open / sell-now call with a known stop it
    keeps the live re-check sentence: 🏠 Home treats the breach as resolved once the price
    is more than STOP_RECOVERY_MARGIN_PCT above the stop.  Otherwise `directive`."""
    try:
        if not _valid(t) or t["when"] not in (TODAY_OPEN, NEXT_OPEN, SELL_NOW):
            return directive(t, shares_text)
        sv = _num(stop)
        tk = str(ticker or "").strip().upper()
        if sv is None or sv <= 0 or not tk or str(shares_text).strip() in ("", "0"):
            return directive(t, shares_text)
        s = _shares(shares_text)
        y = sv * (1 + STOP_RECOVERY_MARGIN_PCT / 100.0)
        tail = (f"(the stop ${sv:.2f} + {STOP_RECOVERY_MARGIN_PCT:g}%). "
                f"Above that, 🏠 Home treats the breach as resolved — check it first.")
        w = t["when"]
        if w == SELL_NOW:
            return f"Sell all {s} now while {tk} is at or below ${y:.2f} {tail}"
        when = "today's open" if w == TODAY_OPEN else _next_open_dated(t)
        return f"Sell all {s} at {when} only if {tk} is still at or below ${y:.2f} {tail}"
    except Exception:
        return directive(t, shares_text)


def analysis_headline(t, withheld) -> str:
    """The 📈 Analysis banner headline for a breached held name.  Outside WATCH_CLOSE it is
    the text the page carried before this module (`withheld` = no composite verdict)."""
    try:
        if _valid(t) and t.get("when") == WATCH_CLOSE:
            return "⛔ Below the stop intraday — exit signal only on a close below"
    except Exception:
        pass
    return ("⛔ Stop breached — exit signal" if withheld
            else "⛔ Stop breached — exit signal, not an add")

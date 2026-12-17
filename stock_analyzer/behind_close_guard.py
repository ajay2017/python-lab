"""Premarket behind-close guard: judge a held stop on a second source's price for the
session Yahoo's history is missing (PremarketBehindPrevCloseGuard).

Why this exists (docs/plans/premarket-behind-close-guard.md; owner Q1 = B, 2026-12-16):
the 08:00 ET premarket email judges held stops on the bundle's last daily close.  Yahoo
sometimes publishes the last session with a blank Close (every held name ended 12-14
until about 08:25 ET on 2026-12-16).  A name that closed BELOW its stop on that missing
session M is then not named in the email, and the lane only goes red (`held_price_behind`).
For a held name exactly ONE session behind, this module decides whether Finnhub's quote
pins down M's close well enough to judge the stop on it:

  * the quote's own timestamp `t` (never the UTC date) names the session it describes;
  * if Finnhub has already rolled to the session after M, `pc` IS M's official close;
  * otherwise, if `t` falls inside M's regular hours, `c` is M's last regular-session
    trade (owner Q1 = B: it can differ from the official close by a few cents, the email
    says so and its own directive absorbs that);
  * either price must sit inside Yahoo's High / Low for M, or it is not used.

The guard is used ONLY for the breach decision and its wording.  It writes nothing, adds
no constant and changes no stored row, frame or stop.  Every function here is pure (the
clock is `now_et`, passed in), never raises, and returns the safest loud value: a failed
check is UNCHECKED ("couldn't check"), never "used", and a name the guard does not use
keeps today's behaviour exactly.

Three states, plus a reason:
  USED       the price was verified; the stop is judged on it.
  NOT_USED   a verified reason it can't be used: too_far_behind, wrong_session,
             outside_hours, outside_range, breached_on_older_close (the history's own close
             is already at or below the stop: that breach stands, the guard adds nothing).
  UNCHECKED  couldn't be checked: quote_unavailable, bad_timestamp, range_unavailable,
             bad_input, source_not_configured, no_stop, no_gap (the row's "Gap to Stop (%)"
             isn't a readable number).

Dates in user text read "Tue Dec 15" from fixed tuples (no `%-d`, no locale strftime).
"""
from __future__ import annotations

import math
from datetime import date, datetime, timezone

from stock_analyzer import act_today_precedence
from stock_analyzer.data import is_trading_day, previous_trading_day
from stock_analyzer.market_time import ET
from stock_analyzer.trade_entry_checks import session_hours

USED, NOT_USED, UNCHECKED = "used", "not_used", "unchecked"
OFFICIAL_CLOSE, LAST_TRADE = "official_close", "last_trade"

_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


# ---------------------------------------------------------------- small helpers

def _num(v):
    """A finite float, or None (None / NaN / inf / text / bool)."""
    try:
        if isinstance(v, bool):
            return None
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _is_date(d) -> bool:
    return isinstance(d, date) and not isinstance(d, datetime)


def _aware(dt) -> bool:
    return isinstance(dt, datetime) and dt.tzinfo is not None and dt.utcoffset() is not None


def _to_date(v):
    """A date from a date or an ISO string; None when unreadable."""
    try:
        if _is_date(v):
            return v
        if isinstance(v, str):
            return date.fromisoformat(v[:10])
    except Exception:
        pass
    return None


def _day(d) -> str:
    """'Tue Dec 15' from a date or an ISO string; never %-d."""
    dd = _to_date(d)
    if dd is None:
        return "an unknown date" if d is None else str(d)
    return f"{_DAYS[dd.weekday()]} {_MONTHS[dd.month - 1]} {dd.day}"


def _usd(x) -> str:
    v = _num(x)
    return f"${v:.2f}" if v is not None else "an unreadable price"


def _sessions(n) -> str:
    try:
        n = int(n)
    except Exception:
        return "an unknown number of sessions"
    return "1 session" if n == 1 else f"{n} sessions"


def _result(state, reason, *, price=None, basis=None, session=None, quote_session=None,
            quote_at=None, low=None, high=None) -> dict:
    return {"state": state, "reason": reason, "price": price, "basis": basis,
            "session": session, "quote_session": quote_session, "quote_at": quote_at,
            "low": low, "high": high}


# ---------------------------------------------------------------- the decision

def pick_close(quote, *, missing_session, now_et) -> dict:
    """Which Finnhub field, if any, is the missing session's close.

    Returns `{"state", "reason", "price", "basis", "session", "quote_session",
    "quote_at", "low", "high"}`.  `state` is None when a candidate was found (`price` is
    finite and above zero, `basis` is OFFICIAL_CLOSE or LAST_TRADE), else NOT_USED /
    UNCHECKED with the reason.  The range is not looked at here.  Never raises."""
    try:
        if not _is_date(missing_session) or not _aware(now_et):
            return _result(UNCHECKED, "bad_input",
                           session=missing_session if _is_date(missing_session) else None)
        m = missing_session
        if not isinstance(quote, dict):
            return _result(UNCHECKED, "quote_unavailable", session=m)
        t = _num(quote.get("t"))
        if t is None or t <= 0:
            return _result(UNCHECKED, "bad_timestamp", session=m)
        try:
            quote_at = datetime.fromtimestamp(t, timezone.utc).astimezone(ET)
        except (OverflowError, OSError, ValueError):
            return _result(UNCHECKED, "bad_timestamp", session=m)
        if quote_at > now_et:
            return _result(UNCHECKED, "bad_timestamp", session=m, quote_at=quote_at)
        s = quote_at.date()                 # the ET date of the stamp, never the UTC date
        today = now_et.astimezone(ET).date()
        kw = {"session": m, "quote_session": s, "quote_at": quote_at}
        if is_trading_day(s) and s <= today and previous_trading_day(s) == m:
            field, basis = "pc", OFFICIAL_CLOSE      # Finnhub has rolled: pc IS m's close
        elif s == m:
            hours = session_hours(m)
            if hours is not None and hours[0] <= quote_at <= hours[1]:
                field, basis = "c", LAST_TRADE       # owner Q1 = B
            else:
                return _result(NOT_USED, "outside_hours", **kw)
        else:
            return _result(NOT_USED, "wrong_session", **kw)
        price = _num(quote.get(field))
        if price is None or price <= 0:
            return _result(UNCHECKED, "quote_unavailable", basis=basis, **kw)
        return _result(None, None, price=price, basis=basis, **kw)
    except Exception:
        return _result(UNCHECKED, "bad_input")


def decide(*, quote, session_range, missing_session, sessions_behind, now_et) -> dict:
    """Is Finnhub's price for the missing session usable for a stop breach check?

    `session_range` is Yahoo's `{"low", "high"}` for the missing session (None = couldn't
    read).  Returns the `_result` dict above with `state` USED / NOT_USED / UNCHECKED.
    Never raises."""
    try:
        if isinstance(sessions_behind, bool) or not isinstance(sessions_behind, int):
            return _result(UNCHECKED, "bad_input",
                           session=missing_session if _is_date(missing_session) else None)
        if sessions_behind != 1:
            return _result(NOT_USED, "too_far_behind",
                           session=missing_session if _is_date(missing_session) else None)
        pk = pick_close(quote, missing_session=missing_session, now_et=now_et)
        if pk["state"] is not None:
            return pk
        kw = {k: pk[k] for k in ("price", "basis", "session", "quote_session", "quote_at")}
        lo = hi = None
        if isinstance(session_range, dict):
            lo, hi = _num(session_range.get("low")), _num(session_range.get("high"))
        if lo is None or hi is None or lo > hi:
            return _result(UNCHECKED, "range_unavailable", low=lo, high=hi, **kw)
        if round(lo, 2) <= round(kw["price"], 2) <= round(hi, 2):
            return _result(USED, None, low=lo, high=hi, **kw)
        return _result(NOT_USED, "outside_range", low=lo, high=hi, **kw)
    except Exception:
        return _result(UNCHECKED, "bad_input")


def _row_stop(port_df, ticker):
    """(row as a plain dict | None, finite stop above zero | None) for a ticker."""
    try:
        if port_df is None or getattr(port_df, "empty", True):
            return None, None
        if "Ticker" not in port_df.columns:
            return None, None
        hit = port_df[port_df["Ticker"].astype(str).str.strip().str.upper() == ticker]
        if len(hit) == 0:
            return None, None
        row = hit.iloc[0].to_dict()
        stop = _num(row.get("Stop"))
        return row, (stop if stop is not None and stop > 0 else None)
    except Exception:
        return None, None


def _call(fn, *args):
    """A fetcher call; an exception reads as None."""
    try:
        return fn(*args)
    except Exception:
        return None


def check_behind(coverage, port_df, *, now_et, fetch_quote, fetch_range, quote_ready):
    """Run the guard for every `behind` name.

    None when `coverage` is None or anything raised (couldn't run); `{}` when there are no
    behind names (no fetch is made); otherwise `{TICKER: result}`, each result the `decide`
    dict plus `ticker`, `sessions_behind` and `last_bar`.  A name with no usable stop is
    `no_stop`; a row whose "Gap to Stop (%)" is unreadable `no_gap` and one already at or
    below its stop on the history's close `breached_on_older_close` (neither fetches; the
    engine only consults the guard for a name above its stop); with the source not set up, `source_not_configured` (neither fetch is
    called); more than one session behind, `too_far_behind` (no fetch either).  The range
    is fetched only when the quote already gave a candidate price.  Never raises."""
    try:
        if coverage is None:
            return None
        behind = coverage.get("behind")
        behind = behind if isinstance(behind, list) else []
        if not behind:
            return {}
        m = _to_date(coverage.get("expected_session"))
        out: dict = {}
        for b in behind:
            t = str(b.get("ticker") or "").strip().upper()
            if not t:
                continue
            sb = b.get("sessions_behind")
            extra = {"ticker": t, "sessions_behind": sb, "last_bar": b.get("last_bar")}
            _row, stop = _row_stop(port_df, t)
            # the engine's own read of the row's gap (`_f`: finite float, else unreadable)
            gap = _num(_row.get("Gap to Stop (%)")) if isinstance(_row, dict) else None
            if stop is None:
                res = _result(UNCHECKED, "no_stop", session=m)
            elif gap is None:
                res = _result(UNCHECKED, "no_gap", session=m)
            elif gap <= 0:
                # already breached on the history's close: the engine never consults the guard
                # for it, so a USED check here would make the footer contradict the alert
                res = _result(NOT_USED, "breached_on_older_close", session=m)
            elif m is None:
                res = _result(UNCHECKED, "bad_input")
            elif isinstance(sb, bool) or not isinstance(sb, int) or sb != 1:
                # too far behind (or an unreadable count): decided with no fetch at all
                res = decide(quote=None, session_range=None, missing_session=m,
                             sessions_behind=sb, now_et=now_et)
            elif not quote_ready:
                res = _result(UNCHECKED, "source_not_configured", session=m)
            else:
                q = _call(fetch_quote, t)
                rng = None
                if pick_close(q, missing_session=m, now_et=now_et)["state"] is None:
                    rng = _call(fetch_range, t, m)
                res = decide(quote=q, session_range=rng, missing_session=m,
                             sessions_behind=sb, now_et=now_et)
            res.update(extra)
            out[t] = res
        return out
    except Exception:
        return None


def breach_view(checks, ticker, row):
    """A stop breach judged on the guard's price, or None.

    Only a USED check whose price breaches the row's Stop (the same `is_stop_breached`
    rule the live pages use) returns anything: `{"price", "gap", "basis", "session",
    "row"}`.  `row` is a LOCAL copy of the portfolio row with "Stop Last Close" set to the
    guard price and "Stop Last Session" to the missing session, so `stop_breach_timing`
    reads that close; the caller's frame is never touched.  Never raises."""
    try:
        if not isinstance(checks, dict):
            return None
        t = str(ticker or "").strip().upper()
        chk = checks.get(t)
        if not isinstance(chk, dict) or chk.get("state") != USED:
            return None
        price = _num(chk.get("price"))
        m = chk.get("session")
        if price is None or price <= 0 or not _is_date(m):
            return None
        if hasattr(row, "to_dict"):
            local = dict(row.to_dict())
        else:
            local = dict(row)
        stop = _num(local.get("Stop"))
        if stop is None or stop <= 0:
            return None
        if not act_today_precedence.is_stop_breached(price, stop):
            return None
        gap = act_today_precedence.gap_to_stop_pct(price, stop)
        if gap is None:
            return None
        local["Stop Last Close"] = price
        local["Stop Last Session"] = m.isoformat()
        return {"price": price, "gap": gap, "basis": chk.get("basis"), "session": m,
                "row": local}
    except Exception:
        return None


# ---------------------------------------------------------------------- wording

def _what(check) -> str:
    """"Finnhub's Tue Dec 15 close" / "Finnhub's last Tue Dec 15 trade"."""
    d = _day(check.get("session"))
    if check.get("basis") == LAST_TRADE:
        return f"Finnhub's last {d} trade"
    return f"Finnhub's {d} close"


def alert_note(check, last_bar):
    """Sentence appended to a guard-judged alert's `why`, or None unless the check is USED."""
    try:
        if not isinstance(check, dict) or check.get("state") != USED:
            return None
        ends = f"the price history still ends {_day(last_bar)}" if last_bar else \
            "the price history still ends earlier"
        price = _usd(check.get("price"))
        if check.get("basis") == LAST_TRADE:
            return (f"Judged on {_what(check)} ({price}; the official close can differ by a "
                    f"few cents): {ends}, so check the live price before acting.")
        return (f"Judged on {_what(check)} ({price}): {ends}, so check the live price "
                "before acting.")
    except Exception:
        return None


def failure_item_suffix(check):
    """'stop checked on Finnhub's Tue Dec 15 close $231.75' for the lane failure's item, or
    None unless the check is USED."""
    try:
        if not isinstance(check, dict) or check.get("state") != USED:
            return None
        return f"stop checked on {_what(check)} {_usd(check.get('price'))}"
    except Exception:
        return None


def _reason_text(check):
    r = check.get("reason")
    d = _day(check.get("session"))
    if r in ("quote_unavailable", "bad_timestamp"):
        return "Finnhub's quote couldn't be read"
    if r == "source_not_configured":
        return "Finnhub isn't set up for this job"
    if r == "wrong_session":
        qs = check.get("quote_session")
        return (f"Finnhub's quote is from {_day(qs)}" if qs is not None
                else "Finnhub's quote is from another session")
    if r == "outside_hours":
        return f"Finnhub's last trade is stamped outside the {d} session"
    if r == "outside_range":
        return (f"Finnhub's {_usd(check.get('price'))} is outside Yahoo's {d} range "
                f"{_usd(check.get('low'))} to {_usd(check.get('high'))}")
    if r == "range_unavailable":
        return f"Yahoo has no {d} high / low"
    if r == "too_far_behind":
        return "more than one session is missing"
    return None          # no_stop, no_gap, breached_on_older_close, bad_input: nothing to say


def footer_sentence(check, last_bar):
    """The email footer text for a checked behind name, or None.

    USED: the whole replacement line (it names the ticker, so the check must carry
    `ticker` and `sessions_behind`, as `check_behind` adds).  NOT_USED / UNCHECKED: only the
    suffix " A second source couldn't confirm the Tue Dec 15 close (<reason>)." that the
    caller appends to today's line; None for `no_stop` / `no_gap` /
    `breached_on_older_close` / `bad_input`."""
    try:
        if not isinstance(check, dict):
            return None
        if check.get("state") == USED:
            d = _day(check.get("session"))
            t = check.get("ticker") or "This name"
            return (f"{t}'s price history ends {_day(last_bar)}, "
                    f"{_sessions(check.get('sessions_behind'))} before the {d} close this "
                    f"check needs. Its stop was checked on {_what(check)} "
                    f"({_usd(check.get('price'))}, inside Yahoo's {d} range "
                    f"{_usd(check.get('low'))} to {_usd(check.get('high'))}) instead; its "
                    "exit and risk-off checks used the older close. Check the live price before acting.")
        why = _reason_text(check)
        if why is None:
            return None
        return f" A second source couldn't confirm the {_day(check.get('session'))} close ({why})."
    except Exception:
        return None


def log_lines(checks) -> list:
    """One plain cron-log line per checked name; [] for None or `{}`."""
    try:
        if not isinstance(checks, dict) or not checks:
            return []
        out = []
        for t in sorted(checks):
            c = checks[t]
            px = _num(c.get("price"))
            out.append(
                f"behind-close guard: {t} state={c.get('state')} "
                f"reason={c.get('reason') or '-'} basis={c.get('basis') or '-'} "
                f"price={f'{px:.2f}' if px is not None else '-'}")
        return out
    except Exception:
        return []

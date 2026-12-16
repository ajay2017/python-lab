"""Gate module: the FMP earnings-calendar cross-check behind the resolved earnings
date (buy-check C3a, docs/plans/entry-fail-closed-c3-spec.md; owner amendments
2026-11-27 after the P1 probe; FmpXcheckRailway 2026-11-30).

`earnings_date.resolve` needs a second opinion on Yahoo's date. This module reads it
from FMP's market-wide earnings calendar with exactly TWO calls (the free plan accepts
a window up to 90 days ahead, but refused a 30-day `from` with HTTP 402 on 2026-11-30,
so the past window is EARNINGS_REPORTED_CLEAR_DAYS = 14):
  * past   [today - EARNINGS_REPORTED_CLEAR_DAYS, today - 1]  -> rows with an actual EPS
  * future [today, today + EARNINGS_XCHECK_HORIZON_DAYS]      -> upcoming report dates

`calendar_index(today)` returns, never raising:
  {"state": "ok" | "partial" | "failed", "as_of_day": iso, "fetched_at": ET iso,
   "error": str | None, "counts": {"upcoming": n_rows, "reported": n_rows_with_actual},
   "by_ticker": {SYMBOL: {"upcoming": [iso, ...], "reported": iso | None,
                          "when": {iso: "bmo" | "amc"}}}}
  `when` (key absent when no upcoming row carries a usable report time) maps an upcoming
  date to FMP's report timing: "bmo" (before the open) or "amc" (after the close); an
  unknown timing ("dmh", "--", empty) or two rows that disagree on one date leave NO entry
  (report-day earnings #25, docs/plans/report-day-earnings.md).
  ok       both calls answered.
  partial  the PAST call failed, the future one answered: the upcoming dates are usable,
           but no `reported` is read (every entry has reported None), so a name whose
           date on file passed recently still reads unconfirmed. `error` names the past
           window's failure.
  failed   the FUTURE call failed (the past one may have too): no usable index.
A failed index is never an empty one, and a partial one never reads ok, because "no
row" would then pass for a name whose half of the window was never fetched.
`reported` is set only from a row with a finite actual EPS.

A call that fails with a TRANSIENT error (429, 5xx, a timeout or connection error) is
retried ONCE after EARNINGS_XCHECK_RETRY_PAUSE_SEC; a plan / auth / config error (402,
401, a missing key) never is. The error text names the exception type and HTTP status
(or its message with any URL query stripped), never the API key.

FMP's free plan covers a fixed sample of about 70 large names, so an ok index with no
row for a symbol says nothing about that symbol (see `earnings_date`).

The index is cached per process: keyed by the ET day (it refetches at ET midnight), kept
EARNINGS_XCHECK_CACHE_TTL_SEC after a good read and EARNINGS_XCHECK_FAIL_RETRY_SEC after
a partial or failed one; a lock makes `load_all`'s worker threads share ONE fetch.
`_fetch_rows` (the network call) and `_pause` (the retry sleep) are the seams: tests
replace them (tests/conftest.py makes the default `_fetch_rows` raise).
`health_line` is the display-only Data Health text for a partial or failed index.
The returned dict is shared: callers must treat it as read-only.
"""
from __future__ import annotations

import math
import re
import threading
import time
from datetime import date, datetime, timedelta

import requests

from stock_analyzer.constants import (
    EARNINGS_PAST_DATE_HOLD_DAYS,
    EARNINGS_REPORTED_CLEAR_DAYS, EARNINGS_XCHECK_CACHE_TTL_SEC,
    EARNINGS_XCHECK_FAIL_RETRY_SEC, EARNINGS_XCHECK_HORIZON_DAYS,
    EARNINGS_XCHECK_RETRY_PAUSE_SEC,
)
from stock_analyzer.market_time import now_et, today_et

_LOCK = threading.Lock()
_CACHE: dict = {}          # {"day": iso, "index": dict, "expires": monotonic seconds}
_LAST: "dict | None" = None


def _clock() -> float:
    """Monotonic seconds (a seam so tests can age the cache)."""
    return time.monotonic()


def _fetch_rows(from_date: str, to_date: str):
    """The one network seam: FMP calendar rows [{ticker, date, when, eps_actual}] for the
    inclusive window. RAISES the provider's own error (so the caller can read the HTTP
    status off it), or a RuntimeError when no provider is configured or none answered a
    list. Never called without the lock held."""
    from stock_analyzer.providers import orchestrator
    return orchestrator.get_earnings_calendar_rows_or_raise(from_date, to_date)


def _pause(seconds) -> None:
    """The retry pause (a seam so tests never sleep)."""
    time.sleep(seconds)


def reset_cache() -> None:
    """Forget the cached index and the last one (tests; never needed in production)."""
    global _LAST
    with _LOCK:
        _CACHE.clear()
        _LAST = None


def _parse_iso(raw) -> "date | None":
    try:
        return datetime.strptime(str(raw)[:10], "%Y-%m-%d").date()
    except Exception:
        return None


def _finite(v) -> bool:
    try:
        if v is None or isinstance(v, bool):
            return False
        return math.isfinite(float(v))
    except Exception:
        return False


def _status_of(exc) -> "int | None":
    """The HTTP status carried by `exc` (`exc.response.status_code`) or by its
    `__cause__` (the provider wraps the requests error), else None. Never raises."""
    for e in (exc, getattr(exc, "__cause__", None)):
        try:
            code = getattr(getattr(e, "response", None), "status_code", None)
            if isinstance(code, int) and not isinstance(code, bool):
                return code
        except Exception:
            continue
    return None


def _is_transient(exc) -> bool:
    """True for a failure worth ONE retry: HTTP 429 or 5xx, or (no status) a requests
    timeout / connection error on `exc` or its `__cause__`. Everything else (402, 401,
    404, a missing key, an empty body) is never retried. No message sniffing."""
    try:
        code = _status_of(exc)
        if code is not None:
            return code == 429 or 500 <= code <= 599
        kinds = (requests.Timeout, requests.ConnectionError)
        return isinstance(exc, kinds) or isinstance(getattr(exc, "__cause__", None), kinds)
    except Exception:
        return False


def _describe(exc) -> str:
    """A short, key-safe cause: "Type: HTTP 402" with a status, else "Type: message" with
    every URL query (where the apikey sits) removed, cut to 120 chars. Never raises."""
    try:
        code = _status_of(exc)
        if code is not None:
            return f"{type(exc).__name__}: HTTP {code}"
        msg = re.sub(r"\?\S*", "", str(exc))
        return f"{type(exc).__name__}: {msg[:120]}"
    except Exception:
        return type(exc).__name__


def _fetch_window(frm: str, to: str) -> "tuple[list | None, str | None]":
    """One window: (rows, None) or (None, why). A transient failure is retried ONCE after
    EARNINGS_XCHECK_RETRY_PAUSE_SEC; any other failure is not. Never raises."""
    try:
        try:
            rows = _fetch_rows(frm, to)
        except Exception as e1:  # noqa: BLE001
            if not _is_transient(e1):
                return None, _describe(e1)
            _pause(EARNINGS_XCHECK_RETRY_PAUSE_SEC)
            try:
                rows = _fetch_rows(frm, to)
            except Exception as e2:  # noqa: BLE001
                return None, f"attempt 1: {_describe(e1)}; attempt 2: {_describe(e2)}"
        if not isinstance(rows, list):
            return None, "an earnings-calendar call returned nothing usable"
        return rows, None
    except Exception as exc:  # noqa: BLE001
        return None, _describe(exc)


def _timing_tag(raw) -> str:
    """FMP's report-time hint as "bmo" (before the open), "amc" (after the close) or ""
    (unknown: "dmh", "--", empty, None, anything else). Same synonyms as
    `catalyst_watch._when_label`. Never raises."""
    try:
        w = str(raw if raw is not None else "").strip().lower()
        if w in ("bmo", "before market open", "pre", "premarket"):
            return "bmo"
        if w in ("amc", "after market close", "post", "aftermarket"):
            return "amc"
        return ""
    except Exception:
        return ""


def _failed_index(day_iso: str, error: str) -> dict:
    return {"state": "failed", "as_of_day": day_iso, "fetched_at": now_et().isoformat(),
            "error": str(error)[:300], "counts": {"upcoming": 0, "reported": 0},
            "by_ticker": {}}


def _build(today: date) -> dict:
    """Fetch both windows and build the index. Never raises."""
    day_iso = today.isoformat()
    try:
        past_from = today - timedelta(days=EARNINGS_REPORTED_CLEAR_DAYS)
        past_to = today - timedelta(days=1)
        fut_to = today + timedelta(days=EARNINGS_XCHECK_HORIZON_DAYS)
        past_rows, past_err = _fetch_window(past_from.isoformat(), past_to.isoformat())
        fut_rows, fut_err = _fetch_window(today.isoformat(), fut_to.isoformat())
        if fut_rows is None:
            why = f"future window: {fut_err}"
            if past_rows is None:
                why += f"; past window: {past_err}"
            return _failed_index(day_iso, why)
        by: dict = {}
        n_up = n_rep = 0
        conflicted: set = set()      # (symbol, iso) whose rows disagree on the timing
        for r in fut_rows:
            if not isinstance(r, dict):
                continue
            d = _parse_iso(r.get("date"))
            sym = str(r.get("ticker") or "").strip().upper()
            if d is None or not sym or not (today <= d <= fut_to):
                continue
            ent = by.setdefault(sym, {"upcoming": [], "reported": None})
            if d.isoformat() not in ent["upcoming"]:
                ent["upcoming"].append(d.isoformat())
            tag = _timing_tag(r.get("when"))
            if tag and (sym, d.isoformat()) not in conflicted:
                wmap = ent.setdefault("when", {})
                prev = wmap.get(d.isoformat())
                if prev is None:
                    wmap[d.isoformat()] = tag
                elif prev != tag:     # two rows disagree: conflicting = unknown
                    del wmap[d.isoformat()]
                    if not wmap:
                        ent.pop("when", None)
                    conflicted.add((sym, d.isoformat()))
            n_up += 1
        if past_rows is not None:
            for r in past_rows:
                if not isinstance(r, dict) or not _finite(r.get("eps_actual")):
                    continue
                d = _parse_iso(r.get("date"))
                sym = str(r.get("ticker") or "").strip().upper()
                if d is None or not sym or not (past_from <= d <= past_to):
                    continue
                ent = by.setdefault(sym, {"upcoming": [], "reported": None})
                if ent["reported"] is None or d.isoformat() > ent["reported"]:
                    ent["reported"] = d.isoformat()
                n_rep += 1
        for ent in by.values():
            ent["upcoming"].sort()
        partial = past_rows is None
        return {"state": "partial" if partial else "ok", "as_of_day": day_iso,
                "fetched_at": now_et().isoformat(),
                "error": f"past window: {past_err}" if partial else None,
                "counts": {"upcoming": n_up, "reported": n_rep}, "by_ticker": by}
    except Exception as exc:  # noqa: BLE001 - a failed read is a failed index, never raised
        return _failed_index(day_iso, _describe(exc))


def calendar_index(today=None) -> dict:
    """The cached cross-check index for the ET day `today` (default `today_et()`); see
    the module docstring. Never raises."""
    global _LAST
    try:
        d = today if isinstance(today, date) and not isinstance(today, datetime) else today_et()
    except Exception:
        d = today_et()
    day_iso = d.isoformat()
    try:
        with _LOCK:
            now = _clock()
            if _CACHE.get("day") == day_iso and now < _CACHE.get("expires", 0.0):
                return _CACHE["index"]
            idx = _build(d)
            ttl = (EARNINGS_XCHECK_CACHE_TTL_SEC if idx.get("state") == "ok"
                   else EARNINGS_XCHECK_FAIL_RETRY_SEC)
            _CACHE.update({"day": day_iso, "index": idx, "expires": now + ttl})
            _LAST = idx
            return idx
    except Exception as exc:  # noqa: BLE001
        return _failed_index(day_iso, _describe(exc))


def last_index() -> "dict | None":
    """The most recent index this process built (None before the first). Never fetches."""
    return _LAST


def _time_text(iso) -> str:
    try:
        dt = datetime.fromisoformat(str(iso))
        return f"{dt:%I:%M %p}".lstrip("0") + " ET"
    except Exception:
        return "unknown time"


def log_line(index=None) -> str:
    """The cron log line for an index (default `last_index()`):
    "earnings cross-check: ok, N upcoming / M reported rows (fetched 9:44 AM ET)",
    "earnings cross-check: partial, N upcoming rows (...); past window couldn't be read
    (...)", or "earnings cross-check: couldn't be read (...); names whose date on file
    passed in the last N days read unconfirmed" (a label only; the buy hold is C3b) (or
    "not run" when there is no index). Never raises."""
    try:
        idx = index if index is not None else _LAST
        if not isinstance(idx, dict):
            return "earnings cross-check: not run in this process"
        if idx.get("state") == "ok":
            c = idx.get("counts")
            c = c if isinstance(c, dict) else {}
            return (f"earnings cross-check: ok, {c.get('upcoming', 0)} upcoming / "
                    f"{c.get('reported', 0)} reported rows "
                    f"(fetched {_time_text(idx.get('fetched_at'))})")
        err = str(idx.get("error") or "no detail")[:240]
        if idx.get("state") == "partial":
            c = idx.get("counts")
            c = c if isinstance(c, dict) else {}
            return (f"earnings cross-check: partial, {c.get('upcoming', 0)} upcoming rows "
                    f"(fetched {_time_text(idx.get('fetched_at'))}); past window couldn't "
                    f"be read ({err}); recent reports can't be confirmed, so names whose "
                    f"date on file passed in the last {EARNINGS_PAST_DATE_HOLD_DAYS} days "
                    f"read unconfirmed")
        # C3a review: label only (the hold ships in C3b), so say what the read means.
        return (f"earnings cross-check: couldn't be read ({err}); names whose date on "
                f"file passed in the last {EARNINGS_PAST_DATE_HOLD_DAYS} days read unconfirmed")
    except Exception:
        return "earnings cross-check: log line failed"


def health_line(index=None) -> "str | None":
    """The Data Health warning for an index (default `last_index()`), or None when the
    index is ok or absent (FmpXcheckRailway). Plain text for `st.warning`. Display only:
    nothing reads it for a decision. Never raises."""
    try:
        idx = index if index is not None else _LAST
        if not isinstance(idx, dict) or idx.get("state") not in ("failed", "partial"):
            return None
        err = str(idx.get("error") or "no detail")[:120]
        n = EARNINGS_PAST_DATE_HOLD_DAYS
        tail = (f"so names whose earnings date on file passed in the last {n} days read "
                f"Unconfirmed, and new buys in them wait until a next date is confirmed or "
                f"the date on file is more than {n} days old.")
        if idx.get("state") == "partial":
            return (f"Earnings cross-check: FMP's past window couldn't be read ({err}). "
                    f"Recent reports can't be confirmed, {tail}")
        return (f"Earnings cross-check: the FMP earnings calendar couldn't be read ({err}). "
                f"Upcoming dates aren't cross-checked and recent reports can't be "
                f"confirmed, {tail}")
    except Exception:
        return None

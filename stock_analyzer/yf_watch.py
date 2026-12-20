"""yf_watch -- measurement-only watch on every ``yf.download`` batch call (F-353 step 2).

WHY: a batch ``yf.download`` of N tickers can return a frame in which a few names are
missing (no column) or all-NaN while the call itself "succeeds". Several decision-feeding
readouts (sector returns, market indices, macro regime, ...) silently work from that
partial frame. Before building a re-request helper (YfBatchDropsTicker step 3) we need
two weeks of counts: how often does a batch drop names, how many, which ones, and is it
tied to concurrent downloads. docs/plans/yf-batch-drops.md "C3" + "C3 AMENDMENT" is the spec.

MEASUREMENT ONLY. Nothing here gates, alerts, records an api_health event or changes a
caller's result: ``watched(site, download_fn)`` returns a closure that calls
``download_fn(*args, **kwargs)`` and returns the very same object (``is``), or re-raises
the very same exception. Every inspection, print and save is wrapped so that it can
never raise out of the closure. The download function is handed in by the site at CALL
time (``yf_watch.watched("scanner_sectors", yf.download)(...)``), so a test that
monkeypatches ``yf.download`` keeps working.

Per call: a capped set of ``[yf-drop]`` log lines. Per (ET hour, site): counters. When
the first call of a later ET hour arrives, the finished hour is printed as ``[yf-calls]``
lines and saved to ``yf_watch_hourly`` (docs/sql/yf-watch-hourly.sql) on a short-lived
daemon thread named ``yf-watch-save`` -- the save never runs inside a caller's
``_call_with_timeout`` budget. ``flush()`` (cron_runner.main's finally) saves
SYNCHRONOUSLY, then waits a short while for any rollover save still running, so a cron
process's exit does not lose its last hours. A straggler call whose clock reads an
EARLIER hour than the current bucket is counted into the current bucket (never rolled
back, never republished).

Definitions (shared with stock_analyzer/yf_drop_readout.py):
  * dropped ticker (HARD drop): a requested ticker whose frame has no column (``absent``)
    or a Close column that is all NaN (``all_nan``). Every drop count below (drop_calls,
    isolated_calls, outage_calls, dropped_tickers, isolated_sets) uses hard drops only.
  * stale: a Close that is NaN on the frame's LAST index row while the column has data.
    Counted in the ``stale`` column and shown in the ``[yf-drop]`` lines (the line's
    ``dropped=`` is the hard-drop count), but it is NOT a drop: a stale-only call is not a
    drop call, not isolated and not an outage.
  * batch_empty: the call returned None or a frame with no rows. Counted as an outage
    call (no per-ticker kind is known), not as a drop call.
  * isolated call: 1 <= n_hard < requested and (2 * n_hard < requested or requested == 2).
    Any other call with n_hard >= 1 (including every requested ticker dropped) is an
    outage call. A raised call is counted in ``raised`` only. (``_call_with_timeout``
    timeouts are raised outside the closure, so they are NOT counted in ``raised``.)
  * eligible call: requested >= 2 and a non-empty frame came back (raised and batch-empty
    calls are not eligible): the only calls that CAN be isolated.
  * ``dropped_tickers``: {ticker: eligible calls it was hard-dropped in} (a single-ticker
    call's drop is counted in drop_calls / outage_calls / the kind columns but NOT here,
    so it cannot inflate a ticker's persistence share); ``isolated_sets``:
    {"T1,T2": isolated calls that dropped exactly that sorted set}. Each holds at most 100
    keys; once full, a new key only adds to ``"+more"`` (a count of events, not of
    distinct keys).
  * ``inflight_max`` is DIAGNOSTIC only: the peak number of concurrent watched downloads
    a call saw. An entry older than the yfinance request timeout is ignored and pruned
    (an abandoned worker must not inflate it forever).
"""
from __future__ import annotations

import itertools
import os
import re
import threading
import time

import pandas as pd

from stock_analyzer import market_time
from stock_analyzer.constants import DATA_YF_REQUEST_TIMEOUT_SEC

# Plumbing, not policy: bounds the log volume of one pathological call.
_MAX_DROP_LINES_PER_CALL = 25
# Plumbing: bounds the size of one JSONB cell.
_MAX_DROPPED_TICKER_KEYS = 100
# Plumbing: how long flush() waits for rollover saves still running.
_FLUSH_JOIN_TIMEOUT_SEC = 5.0
_MORE_KEY = "+more"
_HARD_KINDS = ("absent", "all_nan")

_INT_FIELDS = ("calls", "raised", "batch_empty", "tickers_req", "absent", "all_nan",
               "stale", "drop_calls", "isolated_calls", "outage_calls", "inflight_max",
               "eligible_calls")

# Captured once at import: tells two runs of one cron lane in one hour apart.
_PROC_STARTED_AT = market_time.now_et()

_now_fn = market_time.now_et
_save_fn = None            # None -> the lazy db.save_yf_watch_hourly default
_monotonic = time.monotonic

_active_lock = threading.Lock()
_active: dict = {}         # token -> [monotonic start, peak concurrent downloads seen]
_tokens = itertools.count(1)

_state_lock = threading.Lock()
_counters: dict = {}       # site -> counter dict (all belong to the current hour)
_current_hour_start = None  # aware datetime of the current bucket's hour
_current_label: "str | None" = None
_save_threads: list = []


# ── test seams ───────────────────────────────────────────────────────────────
def _reset_for_tests(now_fn=None, save_fn=None) -> None:
    """Clear all state and set the injected clock / save function (None = defaults)."""
    global _now_fn, _save_fn, _current_hour_start, _current_label
    with _state_lock:
        _counters.clear()
        _save_threads.clear()
        _current_hour_start = None
        _current_label = None
    with _active_lock:
        _active.clear()
    _now_fn = now_fn if now_fn is not None else market_time.now_et
    _save_fn = save_fn


# ── request / frame inspection ───────────────────────────────────────────────
def _requested(args, kwargs) -> list:
    """Requested tickers from args[0] or tickers=; upper-cased, de-duplicated, in order."""
    src = args[0] if args else kwargs.get("tickers")
    if src is None:
        return []
    if isinstance(src, str):
        items = [p for p in re.split(r"[\s,]+", src) if p]
    else:
        try:
            items = [str(p) for p in src]
        except Exception:  # noqa: BLE001
            return []
    return list(dict.fromkeys(p.strip().upper() for p in items if p and p.strip()))


def _is_empty_batch(result) -> bool:
    if result is None:
        return True
    try:
        return bool(result.empty)
    except Exception:  # noqa: BLE001 - not frame-like: not classifiable, not "empty"
        return False


def _close_frame(result):
    """(close_frame, flat_close_series). A MultiIndex frame yields a ticker-per-column
    Close frame (either column level may hold "Close"); a flat frame yields its Close
    series. (None, None) when there is no readable Close."""
    cols = result.columns
    if isinstance(cols, pd.MultiIndex):
        for lvl in range(cols.nlevels):
            if "Close" in cols.get_level_values(lvl):
                close = result.xs("Close", axis=1, level=lvl)
                if isinstance(close, pd.Series):
                    close = close.to_frame()
                return close, None
        return None, None
    if "Close" in cols:
        col = result["Close"]
        if isinstance(col, pd.DataFrame):   # duplicated "Close" label
            col = col.iloc[:, 0]
        return None, col
    return None, None


def _classify(result, requested: list) -> "tuple[dict, list]":
    """({ticker: kind}, universe) for the tickers the frame was judged against.
    kind is absent / all_nan / stale. ({}, requested) when the frame can't be read."""
    close, flat = _close_frame(result)
    dropped: dict = {}
    if close is not None:
        have = {str(c).upper(): c for c in close.columns}
        universe = list(requested) or list(have)
        for t in universe:
            col = have.get(t)
            if col is None:
                dropped[t] = "absent"
                continue
            s = close[col]
            if hasattr(s, "columns"):          # duplicated ticker label
                s = s.iloc[:, 0]
            if s.isna().all():
                dropped[t] = "all_nan"
            elif len(s) and bool(pd.isna(s.iloc[-1])):
                dropped[t] = "stale"
        return dropped, universe
    # Flat frame: only classifiable for a single ticker.
    if len(requested) == 1:
        if flat is None or flat.isna().all():
            dropped[requested[0]] = "all_nan"
        elif len(flat) and bool(pd.isna(flat.iloc[-1])):
            dropped[requested[0]] = "stale"
    return dropped, list(requested)


# ── in-flight tracking ───────────────────────────────────────────────────────
def _enter() -> "tuple | None":
    """(token, yf_lock_busy) or None. Never raises."""
    try:
        busy = "?"
        try:
            import yfinance.shared as _ys
            busy = "1" if _ys._LOCK.locked() else "0"
        except Exception:  # noqa: BLE001
            busy = "?"
        token = next(_tokens)
        now = _monotonic()
        with _active_lock:
            for k in [k for k, v in _active.items()
                      if now - v[0] > DATA_YF_REQUEST_TIMEOUT_SEC]:
                del _active[k]                 # an abandoned worker: ignore and prune
            n = len(_active) + 1
            for v in _active.values():
                if v[1] < n:
                    v[1] = n
            _active[token] = [now, n]
        return token, busy
    except Exception:  # noqa: BLE001
        return None


def _leave(ctx) -> int:
    """Remove this call from the active set; return its peak. Never raises."""
    if ctx is None:
        return 0
    try:
        with _active_lock:
            v = _active.pop(ctx[0], None)
        return int(v[1]) if v else 1
    except Exception:  # noqa: BLE001
        return 0


# ── output ───────────────────────────────────────────────────────────────────
def _ascii(v) -> str:
    return re.sub(r"[^A-Za-z0-9^.=_+\-]", "?", str(v))


def _emit(line: str) -> None:
    try:
        print(line, flush=True)
    except Exception:  # noqa: BLE001
        pass


def _drop_lines(site, requested_n, dropped, n_hard, batch_empty, peak, busy, ms, at) -> list:
    base = (f"req={requested_n} dropped={n_hard} inflight={peak} yf_lock_busy={busy} "
            f"ms={ms} at={at}")
    if batch_empty:
        return [f"[yf-drop] site={site} ticker=* kind=batch_empty {base}"]
    lines = []
    for i, (t, kind) in enumerate(dropped.items()):
        if i >= _MAX_DROP_LINES_PER_CALL:
            lines.append(f"[yf-drop] site={site} ticker=+{len(dropped) - i} kind=more {base}")
            break
        lines.append(f"[yf-drop] site={site} ticker={_ascii(t)} kind={kind} {base}")
    return lines


# ── hourly counters ──────────────────────────────────────────────────────────
def _new_counter(hour_start) -> dict:
    c = {k: 0 for k in _INT_FIELDS}
    c["hour_start"] = hour_start.isoformat()
    c["dropped_tickers"] = {}
    c["isolated_sets"] = {}
    return c


def _cap_add(d: dict, key: str) -> None:
    """d[key] += 1, holding at most _MAX_DROPPED_TICKER_KEYS keys; new keys past the cap
    add to the "+more" key instead."""
    if key in d:
        d[key] += 1
    elif sum(1 for k in d if k != _MORE_KEY) < _MAX_DROPPED_TICKER_KEYS:
        d[key] = 1
    else:
        d[_MORE_KEY] = d.get(_MORE_KEY, 0) + 1


def _rows_from(label: str, items: list) -> list:
    """Row dicts (the yf_watch_hourly shape) from [(site, counter), ...]."""
    service = os.environ.get("RAILWAY_SERVICE_NAME") or "local"
    started = _PROC_STARTED_AT.isoformat()
    rows = []
    for site, c in items:
        row = {"hour_label": label, "hour_start": c["hour_start"], "service": service,
               "proc_started_at": started, "site": site}
        for k in _INT_FIELDS:
            row[k] = int(c[k])
        row["dropped_tickers"] = dict(c["dropped_tickers"])
        row["isolated_sets"] = dict(c["isolated_sets"])
        rows.append(row)
    return rows


def _calls_line(row: dict) -> str:
    return (f"[yf-calls] hour={row['hour_label']} site={row['site']} calls={row['calls']} "
            f"raised={row['raised']} batch_empty={row['batch_empty']} "
            f"req={row['tickers_req']} absent={row['absent']} all_nan={row['all_nan']} "
            f"stale={row['stale']}")


def _default_save(rows: list) -> bool:
    from stock_analyzer import db   # lazy: no import cycle, no DB work at import
    return bool(db.save_yf_watch_hourly(rows))


def _save_rows(rows: list) -> None:
    """Save and report. Never raises; one FAILED line on False / exception."""
    try:
        fn = _save_fn or _default_save
        ok = fn(rows)
        if not ok:
            _emit(f"[yf-watch] save FAILED rows={len(rows)}")
    except Exception as exc:  # noqa: BLE001
        _emit(f"[yf-watch] save FAILED rows={len(rows)} err={_ascii(type(exc).__name__)}")


def _publish(rows: list, *, synchronous: bool) -> None:
    """Print the [yf-calls] lines and save the rows (a daemon thread unless synchronous)."""
    try:
        if not rows:
            return
        for r in rows:
            _emit(_calls_line(r))
        if synchronous:
            _save_rows(rows)
        else:
            t = threading.Thread(target=_save_rows, args=(rows,), daemon=True,
                                 name="yf-watch-save")
            with _state_lock:     # registered BEFORE start so a racing flush() joins it
                _save_threads[:] = [x for x in _save_threads if x.is_alive() or x is t]
                _save_threads.append(t)
            t.start()
    except Exception:  # noqa: BLE001
        pass


def _record(site, req_n, raised, batch_empty, dropped, hard, peak) -> list:
    """Update the counters; return the finished hour's rows when this call starts a LATER
    hour (else []). A straggler from an earlier hour counts into the current bucket.
    Never raises past the caller's try."""
    global _current_hour_start, _current_label
    finished: list = []
    with _state_lock:
        now = _now_fn()
        hour_start = now.replace(minute=0, second=0, microsecond=0)
        if _current_hour_start is None or hour_start > _current_hour_start:
            if _counters:
                finished = _rows_from(_current_label, sorted(_counters.items()))
                _counters.clear()
            _current_hour_start = hour_start
            _current_label = now.strftime("%Y-%m-%dT%H%z")
        c = _counters.get(site)
        if c is None:
            c = _counters[site] = _new_counter(_current_hour_start)
        c["calls"] += 1
        if peak > c["inflight_max"]:
            c["inflight_max"] = int(peak)
        if raised:
            c["raised"] += 1
            return finished
        c["tickers_req"] += req_n
        if batch_empty:
            c["batch_empty"] += 1
            c["outage_calls"] += 1
            return finished
        if req_n >= 2:
            c["eligible_calls"] += 1
        for kind in dropped.values():
            c[kind] += 1                      # absent / all_nan / stale columns
        n_hard = len(hard)
        if n_hard:
            c["drop_calls"] += 1
            if n_hard < req_n and (n_hard * 2 < req_n or req_n == 2):
                c["isolated_calls"] += 1
                _cap_add(c["isolated_sets"], ",".join(sorted(hard)))
            else:
                c["outage_calls"] += 1
            if req_n >= 2:        # eligible calls only: the readout's persistence denominator
                for t in hard:
                    _cap_add(c["dropped_tickers"], t)
    return finished


def _finish(site, args, kwargs, result, exc, t0, ctx) -> None:
    """Everything after the download. Never raises."""
    peak = _leave(ctx)
    try:
        ms = int((_monotonic() - t0) * 1000)
        raised = exc is not None
        requested: list = []
        dropped: dict = {}
        batch_empty = False
        try:
            requested = _requested(args, kwargs)
            if not raised:
                batch_empty = _is_empty_batch(result)
                if not batch_empty:
                    dropped, requested = _classify(result, requested)
        except Exception:  # noqa: BLE001 - inspection failure: count the call, nothing more
            dropped, batch_empty = {}, False
        hard = [t for t, k in dropped.items() if k in _HARD_KINDS]
        if (dropped or batch_empty) and not raised:
            try:
                at = _now_fn().isoformat()
                busy = ctx[1] if ctx else "?"
                for line in _drop_lines(site, len(requested), dropped, len(hard),
                                        batch_empty, peak, busy, ms, at):
                    _emit(line)
            except Exception:  # noqa: BLE001
                pass
        finished = _record(site, len(requested), raised, batch_empty, dropped, hard, peak)
        if finished:
            _publish(finished, synchronous=False)
    except Exception:  # noqa: BLE001
        pass


# ── public API ───────────────────────────────────────────────────────────────
def watched(site: str, download_fn):
    """A callable that runs ``download_fn(*args, **kwargs)`` and returns exactly its
    result (or re-raises exactly its exception), counting and logging the call."""
    def _wrapped(*args, **kwargs):
        ctx = _enter()
        t0 = _monotonic()
        try:
            result = download_fn(*args, **kwargs)
        except BaseException as exc:
            _finish(site, args, kwargs, None, exc, t0, ctx)
            raise
        _finish(site, args, kwargs, result, None, t0, ctx)
        return result
    return _wrapped


def flush() -> None:
    """Print and save the held hour synchronously, then wait up to
    _FLUSH_JOIN_TIMEOUT_SEC for any rollover save still running. For a cron process's
    exit. Never raises."""
    global _current_hour_start, _current_label
    try:
        with _state_lock:
            rows = _rows_from(_current_label, sorted(_counters.items())) if _counters else []
            _counters.clear()
            _current_hour_start = None
            _current_label = None
            threads = [t for t in _save_threads if t.is_alive()]
        _publish(rows, synchronous=True)
        deadline = _monotonic() + _FLUSH_JOIN_TIMEOUT_SEC
        for t in threads:
            if t is not threading.current_thread():
                t.join(max(0.0, deadline - _monotonic()))
    except Exception:  # noqa: BLE001
        pass

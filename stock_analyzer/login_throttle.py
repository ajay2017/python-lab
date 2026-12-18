"""Login throttle for the password form (N1 C3, LoginThrottle).

Why this module exists: the failed-login count used to live in
``st.session_state``, so every new browser session started the count again and
the public login rested on password strength alone. This store is process-level
(a module dict behind a lock; Streamlit runs every session in a thread of ONE
process) and keyed by the visitor's client key, not by the session.

Two layers, all values from ``constants.py``:
  * per client key: a delay from the ``LOGIN_DELAY_AFTER_FAILS``-th failure and
    a lock at the ``LOGIN_LOCK_AFTER_FAILS``-th (the old per-visitor behaviour);
  * an overall backstop: ``LOGIN_GLOBAL_LOCK_AFTER_FAILS`` failures across ALL
    keys inside ``LOGIN_GLOBAL_WINDOW_SEC`` lock the password form for every
    client for ``LOGIN_GLOBAL_LOCK_SEC``. This is what still protects the
    login when the client key is spoofed or rotated.

Pure: no Streamlit, no hidden clock. Every call takes ``now`` (epoch seconds),
so tests are deterministic. The store is in memory only: a redeploy or restart
resets it, which is acceptable for a throttle (the remember-me cookie path
runs before this and is never throttled).

``check`` returns ``{"locked": bool, "retry_in": int, "scope": "client" |
"global" | None}``. ``record_failure`` returns that plus ``delay_sec`` and
``fails`` (the client's failure count including this one).
"""
from __future__ import annotations

import math
import threading
from typing import Mapping

from stock_analyzer.constants import (
    LOGIN_DELAY_AFTER_FAILS,
    LOGIN_DELAY_SEC,
    LOGIN_GLOBAL_LOCK_AFTER_FAILS,
    LOGIN_GLOBAL_LOCK_SEC,
    LOGIN_GLOBAL_WINDOW_SEC,
    LOGIN_LOCK_AFTER_FAILS,
    LOGIN_LOCK_SEC,
)

_UNKNOWN_KEY = "unknown"

_lock = threading.Lock()
# key -> {"fails": int, "locked_until": float, "last_fail": float}
_clients: dict[str, dict] = {}
_global_fail_times: list[float] = []
_global_locked_until: float = 0.0


def reset() -> None:
    """Empty the store (tests; also a clean-slate hook)."""
    global _global_locked_until
    with _lock:
        _clients.clear()
        _global_fail_times.clear()
        _global_locked_until = 0.0


def store_size() -> int:
    """Number of client keys currently held (tests / bounded-memory check)."""
    with _lock:
        return len(_clients)


def global_failure_count() -> int:
    """Failures currently held in the global window (tests)."""
    with _lock:
        return len(_global_fail_times)


def _first_value(headers, name: str):
    """Case-insensitive header read that never raises; None when absent."""
    try:
        for k, v in headers.items():
            if isinstance(k, str) and k.lower() == name and isinstance(v, str):
                return v
    except Exception:
        return None
    return None


def client_key(headers: Mapping | None, fallback_ip: str | None) -> str:
    """Identify the visitor behind the password form.

    Order: ``X-Real-IP``; else the RIGHT-MOST ``X-Forwarded-For`` entry (the hop
    our own proxy appended; the left-most entries are client-supplied and
    spoofable); else ``fallback_ip``; else ``"unknown"``. Blank values are
    skipped. Never raises.

    A key can still be spoofed or rotated by a client that reaches the app
    without our proxy; the overall cap (``LOGIN_GLOBAL_LOCK_AFTER_FAILS``)
    protects the login even then.
    """
    if headers:
        real = _first_value(headers, "x-real-ip")
        if real and real.strip():
            return real.strip()
        fwd = _first_value(headers, "x-forwarded-for")
        if fwd:
            parts = [p.strip() for p in fwd.split(",") if p.strip()]
            if parts:
                return parts[-1]
    if isinstance(fallback_ip, str) and fallback_ip.strip():
        return fallback_ip.strip()
    return _UNKNOWN_KEY


def _prune(now: float) -> None:
    """Drop what can no longer matter. Caller holds ``_lock``."""
    global _global_locked_until
    cutoff = now - LOGIN_GLOBAL_WINDOW_SEC
    if any(t <= cutoff for t in _global_fail_times):
        _global_fail_times[:] = [t for t in _global_fail_times if t > cutoff]
    if _global_locked_until and _global_locked_until <= now:
        _global_locked_until = 0.0
    keep_for = max(LOGIN_LOCK_SEC, LOGIN_GLOBAL_WINDOW_SEC, LOGIN_GLOBAL_LOCK_SEC)
    for k in [k for k, e in _clients.items()
              if e["locked_until"] <= now and now - e["last_fail"] >= keep_for]:
        del _clients[k]


def _state(key: str, now: float) -> dict:
    """Lock state for ``key`` at ``now``. Caller holds ``_lock``; pruned first."""
    if _global_locked_until > now:
        return {"locked": True, "retry_in": math.ceil(_global_locked_until - now),
                "scope": "global"}
    e = _clients.get(key)
    if e and e["locked_until"] > now:
        return {"locked": True, "retry_in": math.ceil(e["locked_until"] - now),
                "scope": "client"}
    return {"locked": False, "retry_in": 0, "scope": None}


def lock_message(state: Mapping) -> str:
    """The visitor-facing text for a locked state from ``check`` /
    ``record_failure`` (a per-client lock vs the form-wide pause)."""
    n = int(state.get("retry_in") or 0)
    if state.get("scope") == "global":
        return f"Sign-in is paused after many failed attempts. Try again in {n}s."
    return f"Too many failed attempts. Try again in {n}s."


def check(key: str, now: float) -> dict:
    """Is the form locked for ``key`` at ``now``? The global lock wins."""
    with _lock:
        _prune(now)
        return _state(key, now)


def record_failure(key: str, now: float) -> dict:
    """Count one failed login for ``key`` at ``now``.

    A failure that arrives while already locked is not counted and does not
    extend the lock (two threads can pass ``check`` before either records).
    """
    global _global_locked_until
    with _lock:
        _prune(now)
        st = _state(key, now)
        if st["locked"]:
            return {**st, "delay_sec": 0, "fails": 0}

        _global_fail_times.append(now)
        if len(_global_fail_times) >= LOGIN_GLOBAL_LOCK_AFTER_FAILS:
            _global_locked_until = now + LOGIN_GLOBAL_LOCK_SEC
            _global_fail_times.clear()

        e = _clients.setdefault(key, {"fails": 0, "locked_until": 0.0, "last_fail": now})
        e["fails"] += 1
        e["last_fail"] = now
        fails = e["fails"]
        if fails >= LOGIN_LOCK_AFTER_FAILS:
            e["locked_until"] = now + LOGIN_LOCK_SEC
            e["fails"] = 0          # the count restarts once the lock lapses

        st = _state(key, now)
        delay = 0 if st["locked"] else (LOGIN_DELAY_SEC if fails >= LOGIN_DELAY_AFTER_FAILS else 0)
        return {**st, "delay_sec": delay, "fails": fails}


def record_success(key: str) -> None:
    """A correct password clears that client's count (not the global window)."""
    with _lock:
        _clients.pop(key, None)

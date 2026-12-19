"""Process-level tally of ``llm.complete`` results, per role and per (role, model).

System Trust's "AI models" section reads the per-role tally (``snapshot``). No
Streamlit import. The counters are process-level, not ``st.session_state``, because
the owner decision (D2-3) is "seen by this process": a session_state counter would
see only one browser session and reset on every refresh. Cron lanes run in their own
processes and tally too: each cron run writes its by-(role, model) tally
(``snapshot_by_model``) to the ``llm_role_health`` table at the end of the run
(``cron_runner._flush_llm_health``), and System Trust shows both (this process above,
the cron lanes' last days from the table below it).
"""
from __future__ import annotations

import contextlib
import copy
import threading

_lock = threading.Lock()
_tally: dict = {}
_by_model: dict = {}
# Scoped tally (LLM-1 Part B item 1): while a `scope(name)` is open, the by-(role, model)
# counts go to `_by_scope[name]` instead of `_by_model`, so a cron lane's own production
# tally stays free of the monthly check's calls. The per-role `_tally` counts everything.
_scope: str | None = None
_by_scope: dict = {}


def _blank() -> dict:
    return {"calls": 0, "errors": 0, "last_error": None, "last_error_at": None,
            "input_tokens": 0, "output_tokens": 0, "fell_back": 0,
            "last_model": None}


def _blank_by_model() -> dict:
    return {"calls": 0, "errors": 0, "refused": 0, "cut_off": 0, "api_errors": 0,
            "fell_back": 0, "input_tokens": 0, "output_tokens": 0, "last_error": None}


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def record(role, result) -> None:
    """Count one result for ``role``. Never raises."""
    try:
        from stock_analyzer import llm_health, market_time
        failed = not result.ok
        stamp = market_time.now_et().isoformat(timespec="seconds") if failed else None
        usage = getattr(result, "usage", None)
        tin = tout = None
        if isinstance(usage, dict):
            tin, tout = _int(usage.get("input_tokens")), _int(usage.get("output_tokens"))
        flags = llm_health.classify(result)
        model = getattr(result, "requested_model", None) or getattr(result, "model", None) \
            or "unknown"
        with _lock:
            row = _tally.setdefault(role, _blank())
            row["calls"] += 1
            if failed:
                row["errors"] += 1
                row["last_error"] = result.error
                row["last_error_at"] = stamp
            if tin is not None:
                row["input_tokens"] += tin
            if tout is not None:
                row["output_tokens"] += tout
            if getattr(result, "fell_back", False):
                row["fell_back"] += 1
            row["last_model"] = result.model
            bucket = _by_model if _scope is None else _by_scope.setdefault(_scope, {})
            bm = bucket.setdefault((role, model), _blank_by_model())
            bm["calls"] += 1
            for k, v in flags.items():
                bm[k] += v
            if tin is not None:
                bm["input_tokens"] += tin
            if tout is not None:
                bm["output_tokens"] += tout
            if failed:
                bm["last_error"] = result.error
    except Exception:  # noqa: BLE001 - observability must never break a call
        pass


def snapshot() -> dict:
    """A deep copy: role -> counters."""
    with _lock:
        return copy.deepcopy(_tally)


def snapshot_by_model() -> dict:
    """A deep copy: (role, model) -> counters (calls, errors, refused, cut_off,
    api_errors, fell_back, input_tokens, output_tokens, last_error). ``model`` is the
    model asked for."""
    with _lock:
        return copy.deepcopy(_by_model)


def snapshot_by_scope() -> dict:
    """A deep copy: scope -> {(role, model): counters}, for calls made inside a `scope`."""
    with _lock:
        return copy.deepcopy(_by_scope)


@contextlib.contextmanager
def scope(name):
    """Tag every ``record`` made while open with ``name`` (process-global, under ``_lock``):
    those calls land in ``snapshot_by_scope()[name]`` and NOT in ``snapshot_by_model()``.
    The previous scope is restored in a ``finally``.

    Only for a cron sub-job running alone in its process, never the app (a process-global
    scope would capture another session's calls). Any future cron sub-job that makes
    non-production calls must use it, or its calls count as the lane's own."""
    global _scope
    if not isinstance(name, str) or not name:
        raise ValueError("llm_usage.scope needs a non-empty str name")
    with _lock:
        prev = _scope
        _scope = name
    try:
        yield
    finally:
        with _lock:
            _scope = prev


def reset() -> None:
    """For tests."""
    global _scope
    with _lock:
        _tally.clear()
        _by_model.clear()
        _by_scope.clear()
        _scope = None

"""Per-role LLM health from the cron lanes (LLM-1 Part B item 2).

Pure: no Streamlit, no DB import. A cron lane's process tallies every ``llm.complete``
result by (role, requested model) in ``llm_usage``; at the end of the run
``cron_runner._flush_llm_health`` turns that tally into ``llm_role_health`` rows
(``rows_for_run``). 🩺 System Trust reads the last ``LLM_HEALTH_WINDOW_DAYS`` days
back and renders ``summarize`` / ``status_line`` / ``table_rows``. Every threshold is
in ``constants``; all the wording lives here so ``app.py`` only renders.
Plan: docs/plans/llm-model-routing.md §18.2 item 2. DDL: docs/sql/llm-role-health.sql.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from stock_analyzer import constants as C
from stock_analyzer import market_time

# Internal plumbing (not a decision value): the stored last-error text is cut to this.
LAST_ERROR_MAX_CHARS = 300

_COUNTERS = ("calls", "errors", "refused", "cut_off", "api_errors", "fell_back",
             "input_tokens", "output_tokens")


def classify(result) -> dict:
    """0/1 flags for one ``llm.LLMResult`` (duck-typed). Never raises.

    errors: no usable reply. refused: stop_reason "refusal". cut_off: the reply hit
    max_tokens (a narrative reply still counts as ok). api_errors: no reply at all
    (exception, HTTP error, timeout, no key: errored with no stop_reason).
    fell_back: a refusal fallback model served the reply."""
    out = {"errors": 0, "refused": 0, "cut_off": 0, "api_errors": 0, "fell_back": 0}
    try:
        failed = getattr(result, "ok", None) is False
        stop = getattr(result, "stop_reason", None)
        out["errors"] = 1 if failed else 0
        out["refused"] = 1 if stop == "refusal" else 0
        out["cut_off"] = 1 if getattr(result, "truncated", False) is True else 0
        out["api_errors"] = 1 if (failed and stop is None) else 0
        out["fell_back"] = 1 if getattr(result, "fell_back", False) is True else 0
    except Exception:  # noqa: BLE001 - observability must never break a call
        return {"errors": 0, "refused": 0, "cut_off": 0, "api_errors": 0, "fell_back": 0}
    return out


def _nonneg_int(v) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else 0


def rows_for_run(tally, *, lane, ran_at) -> list[dict]:
    """One ``llm_role_health`` row per (role, model) with calls > 0, from
    ``llm_usage.snapshot_by_model()``. ``ran_at`` is the run's ET-aware start;
    ``run_date`` is its ET date. Sorted by (role, model). Never raises (a bad
    tally, lane or clock gives [])."""
    try:
        if not isinstance(tally, dict) or not lane or not isinstance(ran_at, datetime) \
                or ran_at.tzinfo is None:
            return []
        run_date = ran_at.astimezone(market_time.ET).date().isoformat()
        rows: list[dict] = []
        for key, c in tally.items():
            if not (isinstance(key, tuple) and len(key) == 2 and isinstance(c, dict)):
                continue
            role, model = key
            calls = _nonneg_int(c.get("calls"))
            if not role or calls <= 0:
                continue
            err = c.get("last_error")
            rows.append({
                "ran_at": ran_at.isoformat(),
                "run_date": run_date,
                "lane": str(lane),
                "role": str(role),
                "model": str(model) if model else "unknown",
                "calls": calls,
                "errors": _nonneg_int(c.get("errors")),
                "refused": _nonneg_int(c.get("refused")),
                "cut_off": _nonneg_int(c.get("cut_off")),
                "api_errors": _nonneg_int(c.get("api_errors")),
                "fell_back": _nonneg_int(c.get("fell_back")),
                "input_tokens": _nonneg_int(c.get("input_tokens")),
                "output_tokens": _nonneg_int(c.get("output_tokens")),
                "last_error": str(err)[:LAST_ERROR_MAX_CHARS] if err else None,
            })
        rows.sort(key=lambda r: (r["role"], r["model"]))
        return rows
    except Exception:  # noqa: BLE001
        return []


def _row_date(v):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return date.fromisoformat(str(v)[:10])


def _row_when(v):
    """A sortable ET-aware datetime from a stored ``ran_at`` (ISO string)."""
    dt = v if isinstance(v, datetime) else datetime.fromisoformat(str(v))
    if dt.tzinfo is None:
        dt = market_time.ET.localize(dt)
    return dt.astimezone(market_time.ET)


def window_start(today, window_days=C.LLM_HEALTH_WINDOW_DAYS) -> date:
    """First ET date of the window ending ``today`` (inclusive): the one place the
    window math lives, used by ``summarize`` and by the page's read."""
    return today - timedelta(days=window_days - 1)


def heading(window_days=C.LLM_HEALTH_WINDOW_DAYS) -> str:
    """The System Trust heading for the cron table."""
    return f"Cron lanes, last {window_days} days"


def summarize(rows, *, today, window_days=C.LLM_HEALTH_WINDOW_DAYS):
    """Group stored rows by (role, lane, model) over the window. ``rows=None`` (the
    table couldn't be read) -> None. ``today`` is an ET date; rows whose run_date is in
    [today - (window_days - 1), today] count. Malformed rows are skipped. Sorted: warn
    first, then role, lane, model."""
    if rows is None:
        return None
    try:
        first = window_start(today, window_days)
        groups: dict = {}
        for r in rows:
            try:
                d = _row_date(r["run_date"])
                if not (first <= d <= today):
                    continue
                key = (str(r["role"]), str(r["lane"]), str(r["model"]))
                when = _row_when(r["ran_at"])
                vals = {k: _nonneg_int(r.get(k)) for k in _COUNTERS}
                err = r.get("last_error")
            except Exception:  # noqa: BLE001 - skip a malformed row silently
                continue
            g = groups.setdefault(key, {
                "role": key[0], "lane": key[1], "model": key[2], "runs": 0,
                **{k: 0 for k in _COUNTERS},
                "last_error": None, "last_ran_at": None, "_err_at": None})
            g["runs"] += 1
            for k in _COUNTERS:
                g[k] += vals[k]
            if g["last_ran_at"] is None or when > g["last_ran_at"]:
                g["last_ran_at"] = when
            if err and (g["_err_at"] is None or when > g["_err_at"]):
                g["_err_at"], g["last_error"] = when, str(err)
        out = []
        for g in groups.values():
            g.pop("_err_at")
            g["error_pct"] = (g["errors"] / g["calls"] * 100.0) if g["calls"] else 0.0
            if g["calls"] < C.LLM_HEALTH_MIN_CALLS:
                g["level"] = "few"
            elif g["error_pct"] >= C.LLM_HEALTH_ERROR_WARN_PCT:
                g["level"] = "warn"
            else:
                g["level"] = "ok"
            out.append(g)
        out.sort(key=lambda g: (g["level"] != "warn", g["role"], g["lane"], g["model"]))
        return out
    except Exception:  # noqa: BLE001
        return None


def status_line(summary, *, window_days=C.LLM_HEALTH_WINDOW_DAYS) -> tuple[str, str]:
    """(level, text): unknown / info / warn / ok. All wording lives here."""
    if summary is None:
        return ("unknown", "Couldn't read the cron LLM health table (llm_role_health), "
                           "so cron model errors are not checked here.")
    if not summary:
        return ("info", f"No cron LLM calls recorded in the last {window_days} days. If a "
                        "lane ran and called a model, check its log for "
                        "'llm_role_health: write FAILED'.")
    warns = [g for g in summary if g.get("level") == "warn"]
    judged = [g for g in summary if g.get("level") in ("warn", "ok")]
    # A group below the call floor is never judged, so its errors must still be
    # named: "no role at or above 5%" would otherwise read 19 of 19 failed as clean.
    few_failing = [g for g in summary if g.get("level") == "few" and g.get("errors")]
    few_text = ""
    if few_failing:
        few_text = " Too few calls to judge: " + "; ".join(
            f"{g['role']} on the {g['lane']} lane ({g['errors']} of {g['calls']} failed)"
            for g in few_failing) + "."
    if warns:
        parts = [
            f"{g['role']} on the {g['lane']} lane ({g['model']}): {g['errors']} of "
            f"{g['calls']} calls failed ({g['error_pct']:.1f}%) in the last {window_days} days."
            for g in warns]
        parts.append(f"Warns at {C.LLM_HEALTH_ERROR_WARN_PCT:g}% with at least "
                     f"{C.LLM_HEALTH_MIN_CALLS} calls.")
        return ("warn", " ".join(parts) + few_text)
    if not judged:
        return ("ok", f"Cron LLM calls, last {window_days} days: no role has "
                      f"{C.LLM_HEALTH_MIN_CALLS} or more calls yet, so none is judged."
                      + few_text)
    return ("ok", f"Cron LLM calls, last {window_days} days: no role with at least "
                  f"{C.LLM_HEALTH_MIN_CALLS} calls is at or above "
                  f"{C.LLM_HEALTH_ERROR_WARN_PCT:g}% errors." + few_text)


_STATUS_LABEL = {"warn": "⚠️ warn", "few": "too few calls", "ok": "ok"}


def table_rows(summary) -> list[dict]:
    """Display dicts for ``st.dataframe``."""
    out = []
    for g in summary or []:
        last = g.get("last_ran_at")
        out.append({
            "Role": g["role"],
            "Lane": g["lane"],
            "Model": g["model"],
            "Runs": g["runs"],
            "Calls": g["calls"],
            "Errors": g["errors"],
            "Error %": f"{g['error_pct']:.1f}%",
            "Refused": g["refused"],
            "Cut off": g["cut_off"],
            "No reply": g["api_errors"],
            "Fallbacks": g["fell_back"],
            "Tokens in/out": f"{g['input_tokens']:,} / {g['output_tokens']:,}",
            "Last error": g.get("last_error") or "—",
            "Last run (ET)": last.strftime("%Y-%m-%d %H:%M") if last is not None else "—",
            "Status": _STATUS_LABEL.get(g.get("level"), "ok"),
        })
    return out

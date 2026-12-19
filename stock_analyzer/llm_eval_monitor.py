"""The decision-role eval runner, shared by `scripts/llm_role_eval.py` and the
monthly decision-role check (LLM-1 Part B item 1, F-352, docs/plans/llm-model-routing.md).

Moved out of the script so the cron lane and the script run ONE sampler and ONE
eval path. `eval_role` is pure orchestration over the engine in `llm_role_eval`: it reads
the sample (through the injected db / news_intelligence / premortem_monitor modules),
runs `ev.eval_score` / `ev.eval_filter` / `ev.eval_trigger` and returns the result.
It never writes anything (no cache, trades, reference tables or eval rows); the
script saves its own eval row.

The rest of the module is the monthly check (C2): it runs each role's CURRENT model against
itself on recent inputs (`run_role`), turns the metrics into one of clean / finding /
couldn't run (`score_verdict` / `filter_verdict` / `trigger_verdict`; never "clean" on a
failed read), decides which roles are due (`due_roles`, an ET-calendar-day age, no market
calendar), writes one row per role through an injected `save` (`run_due`) and builds every
sentence 🩺 System Trust and the finding email show (`view`, `summary_for`). Measurement
only: nothing here feeds a gate, a recommendation or a score, and nothing switches a model.
Import-light: no streamlit.

Every limit lives in constants.py (`LLM_EVAL_*`, `LLM_MONITOR_*`) and is read here or in
the engine.
"""
from __future__ import annotations

import dataclasses
import json
import math
import os
import random
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from stock_analyzer import constants as C
from stock_analyzer import llm, llm_role_eval as ev, llm_usage, market_time, sentiment_cache

FIXTURE = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "premortem_trigger_cases.json"
SAMPLE_SEED = 20261101   # fixed: --max-rows picks the same rows every run
WORKERS = 3   # production's own rescore pool is 3 (news_intelligence._RESCORE_WORKERS)


def current_setting(role: str) -> llm.RoleSetting:
    """What production resolves for `role` now."""
    try:
        from stock_analyzer import llm_decision_settings as lds  # C4's module: lazy
        rs = lds.current_setting().get(role)
        if rs is not None:
            return rs
    except Exception:  # noqa: BLE001
        pass
    return llm.resolved_setting(role) or llm.code_default_setting(role)


def score_cumulative() -> float:
    try:
        from stock_analyzer import llm_decision_settings as lds
        entry = lds.get_snapshot().entries.get(llm.ROLE_SCORE)
        return lds.score_cumulative_for(entry, sentiment_cache.score_date_today())
    except Exception:  # noqa: BLE001
        return C.LLM_SCORE_CODE_DEFAULT_SHIFT_PTS  # the no-entry total, not 0


def window(today_utc: date | None = None) -> tuple[str, str]:
    """(since, until) ISO dates of the stored-score lookback; today excluded."""
    # UTC: the cache's own score_date basis (sentiment_cache.score_date_today)
    today = today_utc or date.fromisoformat(sentiment_cache.score_date_today())
    return ((today - timedelta(days=C.LLM_EVAL_SCORE_LOOKBACK_DAYS)).isoformat(),
            (today - timedelta(days=1)).isoformat())   # today excluded


def score_sample(rows, current: llm.RoleSetting) -> list:
    """The cache rows produced by ``current`` (``sentiment_cache.row_matches``: a
    NULL model reads as Haiku 4.5, not as whatever ``CODE_DEFAULTS`` says today)."""
    return [r for r in rows if sentiment_cache.row_matches(r, current)]


def sample_rows(items, n):
    """`n` items at random (fixed seed) from `items`, in their original order; all of
    them when `n` is falsy or >= len. Returns (sample, total)."""
    items = list(items)
    total = len(items)
    if not n or n >= total:
        return items, total
    idx = sorted(random.Random(SAMPLE_SEED).sample(range(total), n))
    return [items[i] for i in idx], total


def recording_complete(tally):
    """(real, wrapped) llm.complete: the wrapper records every call in `tally`."""
    real = llm.complete

    def wrapped(*a, **kw):
        r = real(*a, **kw)
        try:
            tally.record(r)
        except Exception:  # noqa: BLE001 - never break a call over bookkeeping
            pass
        return r
    return real, wrapped


def eval_role(role, *, db_mod, ni_mod, pm_mod, api_key, current, candidate, tally,
              max_rows=None, log=print, workers=WORKERS, today_utc=None, fixture_path=None):
    """Run one role's eval. Returns ``(EvalResult, None)`` or ``(None, reason)`` when an
    input couldn't be read; any other exception propagates to the caller."""
    # Same-thread reads of the last llm.complete result (see ev.CallTally).
    kinds = {"failure_kind": lambda: ev.classify_failure(tally.last()),
             "failure_info": lambda: ev.call_info(tally.last())}
    total = None
    window_used = None
    if role == llm.ROLE_EXTRACT_TRIGGER:
        try:
            fixture = json.loads(Path(fixture_path or FIXTURE).read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return None, "couldn't read the labelled fixture (tests/fixtures/premortem_trigger_cases.json)."
        real = db_mod.load_premortem_trigger_rows()
        if real is None:
            return None, "couldn't read trades (premortem rows)."
        total = len(fixture) + len(real)
        if max_rows:
            fixture, real = fixture[:max_rows], real[:max_rows]
        log(f"fixture cases {len(fixture)}, real trades with a commitment {len(real)}")
        res = ev.eval_trigger(
            fixture, real,
            lambda text, setting: pm_mod.extract_trigger_outcome(text, api_key, setting=setting)["raw"],
            candidate=candidate, workers=workers, **kinds)
    else:
        since, until = window(today_utc)
        window_used = [since, until]
        rows = db_mod.load_sentiment_cache_sample(since, until)
        if rows is None:
            return None, "couldn't read sentiment_llm_cache."
        log(f"cache rows {since}..{until}: {len(rows)}")
        if role == llm.ROLE_SCORE:
            rows = score_sample(rows, current)
            log(f"rows produced by the current entry ({current.model}, {current.effort}): {len(rows)}")
            rows, total = sample_rows(rows, max_rows)
            if max_rows:
                log(f"sampled {len(rows)} of {total}")
            history = db_mod.load_score_history_composites(since, until)
            if history is None:
                return None, "couldn't read score_history."
            res = ev.eval_score(
                rows, history,
                lambda hl, ticker, setting: ni_mod.rescore_headlines_llm(
                    hl, api_key, ticker, setting=setting),
                current=current, candidate=candidate,
                cumulative_shift_pts=score_cumulative(), workers=workers, **kinds)
        else:
            # `headlines` is a JSON list or NULL; a NULL (or any non-list) row has no headlines.
            heads = []
            for r in rows:
                hl = r.get("headlines")
                if not isinstance(hl, list):
                    continue
                heads.extend({"ticker": r.get("ticker"), "title": h.get("headline")}
                             for h in hl if isinstance(h, dict))
            # Select the NEGATIVE headlines first, then sample those: sampling all
            # headlines before the selection left only a handful of negatives.
            # eval_filter's own selection is idempotent on already-shaped items.
            heads = ev.select_negative_headlines(heads)
            log(f"negative headlines: {len(heads)}")
            heads, total = sample_rows(heads, max_rows)
            if max_rows:
                log(f"sampled {len(heads)} of {total}")
            res = ev.eval_filter(
                heads,
                lambda items, setting: ni_mod.llm_score_batch(items, api_key, setting=setting),
                current=current, candidate=candidate, workers=workers, **kinds)

    res.metrics["sample_total"] = total
    res.metrics["max_rows"] = max_rows or None
    if window_used is not None:
        res.metrics["window"] = window_used
    return res, None


# ═══════════════════════════════════════════════════════════════════════════════
# The monthly decision-role check (LLM-1 Part B item 1, F-352)
# Every public entry point below except `eval_role` never raises.
# ═══════════════════════════════════════════════════════════════════════════════
USAGE_SCOPE = "monitor"   # llm_usage scope: the check's calls tally as lane "<lane>-monitor"
# Cheapest role first, so a run killed mid-way most likely loses the score re-score.
ROLE_ORDER = (llm.ROLE_EXTRACT_TRIGGER, llm.ROLE_FILTER, llm.ROLE_SCORE)
VERDICT_CLEAN, VERDICT_FINDING, VERDICT_COULDNT_RUN = "clean", "finding", "couldnt_run"
# Plumbing, not a decision value: a finding's detail list is cut to this many lines.
MAX_FINDING_LINES = 25

# The role -> rows cap is read from constants at call time (None = the whole input).
_NOT_CHECKED_MSG = ("Couldn't read the monthly check table (llm_role_monitor_runs), so a change "
                    "in the decision-role models is not checked here.")
_SETTINGS_UNREADABLE = "couldn't read the decision-role settings, so the model in use is unknown"
_SWITCH_NOTE = "Nothing was switched; models change only in ⚙️ App Settings after a passing eval."


def settings_readable() -> bool:
    """True when the decision-role settings could be read (a saved row, or none saved yet);
    False when unreadable or invalid, so production's model for a role is unknown. Never
    raises."""
    try:
        from stock_analyzer import llm_decision_settings as lds
        return lds.get_snapshot().state in (lds.STATE_OK, lds.STATE_NO_ROW)
    except Exception:  # noqa: BLE001
        return False


def current_settings() -> dict:
    """role -> the `llm.RoleSetting` production resolves now, for each role in ROLE_ORDER.
    `{}` when the settings can't be read (`settings_readable()`): the code-default fallback of
    `current_setting` is a guess then, and `view` must not read it as "the model changed".
    A role that can't be resolved is left out. Never raises."""
    try:
        if not settings_readable():
            return {}
        out: dict = {}
        for role in ROLE_ORDER:
            try:
                out[role] = current_setting(role)
            except Exception:  # noqa: BLE001
                continue
        return out
    except Exception:  # noqa: BLE001
        return {}


# ── verdicts ────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Verdict:
    verdict: str
    reason: str | None
    findings: tuple[str, ...]


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _finite(v) -> bool:
    return (isinstance(v, (int, float)) and not isinstance(v, bool)
            and math.isfinite(float(v)))


def _fnum(v, spec: str) -> str:
    """`format(v, spec)` for a finite number, else "?" (a missing metric never raises)."""
    return format(float(v), spec) if _finite(v) else "?"


def _couldnt(reason: str) -> Verdict:
    return Verdict(VERDICT_COULDNT_RUN, reason, ())


def _api_reason(problem: dict) -> str:
    """The could-not-run reason for an API problem (`ev.api_problem`; its error text is
    already key-masked)."""
    text = (f"{problem.get('failures')} of {problem.get('calls')} calls failed at the API "
            f"({_fnum(problem.get('pct'), '.1f')}%, over {C.LLM_EVAL_MAX_FAILURE_PCT:g}%)")
    top = problem.get("top")
    if isinstance(top, list) and top:
        try:
            (status, err), _n = top[0]
            text += f"; top: status {status}: {err}"
        except Exception:  # noqa: BLE001
            pass
    return text


def score_verdict(metrics, *, api_problem) -> Verdict:
    """score: a finding when today's re-score moved the composite by more than
    LLM_MONITOR_SCORE_MAX_DRIFT_PTS on average (signed); couldn't run on an API problem, a
    sample under LLM_EVAL_SCORE_MIN_TICKER_DAYS or an unmeasurable shift. The boundary is clean."""
    try:
        if api_problem:
            return _couldnt(_api_reason(api_problem))
        n = metrics.get("sample_n")
        if not _is_int(n) or n < C.LLM_EVAL_SCORE_MIN_TICKER_DAYS:
            return _couldnt(f"only {n} stored ticker-days were re-scored in all three runs, "
                            f"fewer than {C.LLM_EVAL_SCORE_MIN_TICKER_DAYS} needed")
        d = metrics.get("mean_shift_current")
        if not _finite(d):
            return _couldnt("the average composite move could not be measured")
        d = float(d)
        if abs(d) <= C.LLM_MONITOR_SCORE_MAX_DRIFT_PTS:
            return Verdict(VERDICT_CLEAN, None, ())
        win = metrics.get("window")
        span = (f" ({win[0]} to {win[1]}, UTC)" if isinstance(win, (list, tuple)) and len(win) == 2
                else "")
        first = (f"Re-scoring {n} stored ticker-days{span} today moved the composite by "
                 f"{d:+.2f} pts on average (limit ±{C.LLM_MONITOR_SCORE_MAX_DRIFT_PTS:g}): the "
                 "model or the score prompt changed since they were scored.")
        second = (f"Average size of the move {_fnum(metrics.get('mean_abs_current'), '.2f')} pts "
                  f"vs {_fnum(metrics.get('self_spread'), '.2f')} pts between two runs today")
        hist = metrics.get("history_rows")
        if _is_int(hist) and hist > 0:
            second += (f"; {_fnum(metrics.get('band_cross_current_pct'), '.1f')}% of {hist} "
                       "ticker-days with a stored composite would change band.")
        else:
            second += "."
        return Verdict(VERDICT_FINDING, None, (first, second))
    except Exception as exc:  # noqa: BLE001
        return _couldnt(f"the verdict could not be computed ({type(exc).__name__})")


def filter_verdict(metrics, *, api_problem) -> Verdict:
    """filter: never a finding. Couldn't run on an API problem or fewer than
    LLM_EVAL_FILTER_MIN_HEADLINES headlines compared in all three runs; else clean (the
    numbers are shown, nothing is judged: the model is checked against itself)."""
    try:
        if api_problem:
            return _couldnt(_api_reason(api_problem))
        m = metrics.get("compared_n")
        if not _is_int(m) or m < C.LLM_EVAL_FILTER_MIN_HEADLINES:
            return _couldnt(f"only {m} of {metrics.get('sample_n')} negative headlines were "
                            f"scored in all three runs, fewer than "
                            f"{C.LLM_EVAL_FILTER_MIN_HEADLINES}")
        return Verdict(VERDICT_CLEAN, None, ())
    except Exception as exc:  # noqa: BLE001
        return _couldnt(f"the verdict could not be computed ({type(exc).__name__})")


def _trigger_value(d) -> str:
    """A compact reading of an expected / stored / extracted trigger dict."""
    if not isinstance(d, dict):
        return "no parseable reply"
    if d.get("checkable") is False:
        return "not checkable"
    price = d.get("price_level", d.get("price"))
    direction = d.get("direction")
    if _finite(price) and direction in ("above", "below"):
        return f"{direction} {float(price):g}"
    if direction == "not_checkable":
        return "not checkable"
    return "no trigger"


def trigger_verdict(metrics, *, api_problem) -> Verdict:
    """extract_trigger: a finding on any failed limit of `ev.trigger_failures` (the same
    limits an eval must pass: invented price, reversed direction, wrong price, misses, real
    disagreements, parse failures), listing the cases; couldn't run on an API problem or an
    empty fixture."""
    try:
        if api_problem:
            return _couldnt(_api_reason(api_problem))
        fixture_n = metrics.get("fixture_n")
        if not _is_int(fixture_n) or fixture_n <= 0:
            return _couldnt("the labelled fixture is empty")
        fails = ev.trigger_failures(metrics)
        if not fails:
            return Verdict(VERDICT_CLEAN, None, ())
        lines = list(fails)
        outcomes = metrics.get("fixture_outcomes")
        for o in outcomes if isinstance(outcomes, list) else ():
            if isinstance(o, dict):
                lines.append(f"Labelled example {o.get('id')}, run {o.get('run')}: "
                             f"{o.get('class')}; expected {_trigger_value(o.get('expected'))}, "
                             f"got {_trigger_value(o.get('got'))}")
        disagreements = metrics.get("real_disagreements")
        for d in disagreements if isinstance(disagreements, list) else ():
            if isinstance(d, dict) and not d.get("unlabelled"):
                lines.append(f"Trade {d.get('trade_id')}, run {d.get('run')}: {d.get('class')}; "
                             f"stored {_trigger_value(d.get('stored'))}, model now "
                             f"{_trigger_value(d.get('candidate'))}")
        if len(lines) > MAX_FINDING_LINES:
            extra = len(lines) - MAX_FINDING_LINES
            lines = lines[:MAX_FINDING_LINES] + [f"… and {extra} more"]
        return Verdict(VERDICT_FINDING, None, tuple(lines))
    except Exception as exc:  # noqa: BLE001
        return _couldnt(f"the verdict could not be computed ({type(exc).__name__})")


_VERDICT_FNS = {llm.ROLE_SCORE: score_verdict, llm.ROLE_FILTER: filter_verdict,
                llm.ROLE_EXTRACT_TRIGGER: trigger_verdict}


def summary_for(role, verdict, metrics, reason) -> str:
    """The one line System Trust and the email show for a role's check. Never raises and
    never returns an empty string."""
    try:
        if verdict == VERDICT_COULDNT_RUN:
            return f"Couldn't run: {reason}"
        m = metrics if isinstance(metrics, dict) else {}
        if role == llm.ROLE_SCORE:
            return (f"Re-scored {m.get('sample_n')} stored ticker-days three times: composite "
                    f"moved {_fnum(m.get('mean_shift_current'), '+.2f')} pts on average vs the "
                    f"stored scores (limit ±{C.LLM_MONITOR_SCORE_MAX_DRIFT_PTS:g}); average move "
                    f"{_fnum(m.get('mean_abs_current'), '.2f')} vs "
                    f"{_fnum(m.get('self_spread'), '.2f')} pts between two runs today.")
        if role == llm.ROLE_FILTER:
            fails = [m.get(k) for k in ("failure_pct_c1", "failure_pct_c2",
                                        "failure_pct_candidate") if _finite(m.get(k))]
            worst = _fnum(max(fails), ".1f") if fails else "?"
            return (f"Scored {m.get('sample_n')} negative headlines three times "
                    f"({m.get('compared_n')} compared): between two runs "
                    f"{_fnum(m.get('loosen_noise_pct'), '.1f')}% got a less severe alert tier and "
                    f"{_fnum(m.get('tighten_noise_pct'), '.1f')}% a more severe one; up to "
                    f"{worst}% got no score in a run.")
        if role == llm.ROLE_EXTRACT_TRIGGER:
            return (f"{m.get('fixture_n')} labelled examples, twice: "
                    f"{m.get('fixture_wrong_price')} wrong prices, {m.get('fixture_misses')} "
                    f"missed (limit {C.LLM_EVAL_TRIGGER_MAX_MISSES}), {m.get('invented')} "
                    f"invented, {m.get('wrong_direction')} reversed; {m.get('real_n')} past "
                    f"trades: {m.get('real_other')} disagreements with the stored trigger "
                    f"(limit {C.LLM_EVAL_TRIGGER_MAX_REAL_DISAGREE}).")
    except Exception:  # noqa: BLE001
        pass
    return f"{role}: {verdict}"


# ── one role ────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class RoleRun:
    role: str
    model: str | None
    effort: str | None
    verdict: str
    summary: str
    findings: tuple
    reason: str | None
    sample_n: int | None
    sample_total: int | None
    metrics: dict
    duration_sec: float | None
    finished_at: datetime
    saved: bool | None = None   # set by `run_due` after the row write; None = not attempted


def _mask_key(v, key):
    """`v` with every occurrence of `key` in any string replaced by "***" (the mask
    `ev.api_problem` uses), recursively through dicts, lists and tuples. No-op for an empty key."""
    if not key:
        return v
    if isinstance(v, str):
        return v.replace(key, "***")
    if isinstance(v, dict):
        return {(_mask_key(k, key) if isinstance(k, str) else k): _mask_key(x, key)
                for k, x in v.items()}
    if isinstance(v, list):
        return [_mask_key(x, key) for x in v]
    if isinstance(v, tuple):
        return tuple(_mask_key(x, key) for x in v)
    return v


def run_role(role, *, api_key, log, db_mod=None, ni_mod=None, pm_mod=None, workers=WORKERS,
             clock=time.monotonic, now=market_time.now_et) -> RoleRun:
    """Check one role's CURRENT model against itself on recent inputs. Never raises and never
    returns "clean" for a check that failed to run: an unreadable setting, an unreadable
    input, an API problem, a too-small sample or any exception is `couldnt_run`."""
    t0 = clock()
    cur = None
    res = None
    verdict = _couldnt("the check did not complete")
    metrics: dict = {}
    real = None
    try:
        if not settings_readable():
            verdict = _couldnt(_SETTINGS_UNREADABLE)
        else:
            cur = current_setting(role)
            max_rows = {llm.ROLE_SCORE: C.LLM_MONITOR_SCORE_MAX_ROWS,
                        llm.ROLE_FILTER: C.LLM_MONITOR_FILTER_MAX_HEADLINES,
                        llm.ROLE_EXTRACT_TRIGGER: None}[role]
            if db_mod is None:
                from stock_analyzer import db as db_mod
            if ni_mod is None:
                from stock_analyzer import news_intelligence as ni_mod
            if pm_mod is None:
                from stock_analyzer import premortem_monitor as pm_mod
            tally = ev.CallTally()
            real, wrapped = recording_complete(tally)
            llm.complete = wrapped
            try:
                res, why = eval_role(role, db_mod=db_mod, ni_mod=ni_mod, pm_mod=pm_mod,
                                     api_key=api_key, current=cur, candidate=cur, tally=tally,
                                     max_rows=max_rows, log=log, workers=workers)
            finally:
                llm.complete = real
            if res is None:
                verdict = _couldnt(why or "an input could not be read")
            else:
                metrics = _mask_key(dict(res.metrics), api_key)   # never store the raw key
                problem = ev.api_problem(res.metrics, key=api_key)
                verdict = _VERDICT_FNS[role](res.metrics, api_problem=problem)
    except Exception as exc:  # noqa: BLE001 - never "clean" when the check itself broke
        verdict = _couldnt(f"the check itself failed ({type(exc).__name__})")
    t1 = clock()
    sample_n = res.sample_n if res is not None and _is_int(res.sample_n) else None
    total = metrics.get("sample_total")
    return RoleRun(
        role=role, model=getattr(cur, "model", None), effort=getattr(cur, "effort", None),
        verdict=verdict.verdict,
        summary=summary_for(role, verdict.verdict, metrics, verdict.reason),
        findings=tuple(verdict.findings), reason=verdict.reason,
        sample_n=sample_n, sample_total=total if _is_int(total) else None,
        metrics=metrics, duration_sec=max(0.0, float(t1 - t0)), finished_at=now())


# ── the stored row ──────────────────────────────────────────────────────────────
def _json_safe(v):
    """`v` as plain JSON values: a non-finite float is None, a tuple a list, a key a str."""
    if isinstance(v, bool) or v is None or isinstance(v, (int, str)):
        return v
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if isinstance(v, dict):
        return {str(k): _json_safe(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set, frozenset)):
        return [_json_safe(x) for x in v]
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    return str(v)


def _limits_for(role) -> dict:
    names = {llm.ROLE_SCORE: ("LLM_MONITOR_SCORE_MAX_DRIFT_PTS", "LLM_EVAL_SCORE_MIN_TICKER_DAYS",
                              "LLM_EVAL_MAX_FAILURE_PCT"),
             llm.ROLE_FILTER: ("LLM_EVAL_FILTER_MIN_HEADLINES", "LLM_EVAL_MAX_FAILURE_PCT"),
             llm.ROLE_EXTRACT_TRIGGER: tuple(sorted(
                 k for k in dir(C) if k.startswith("LLM_EVAL_TRIGGER_"))) + (
                 "LLM_EVAL_MAX_FAILURE_PCT",)}[role]
    return {k: getattr(C, k) for k in names}


def row_for(run, *, ran_at, code_sha):
    """The `llm_role_monitor_runs` row for a `RoleRun`, or None for a naive `ran_at` (the ET
    date would be a guess). `ran_at` is the maintenance run's start, shared by its roles."""
    try:
        if not isinstance(ran_at, datetime) or ran_at.tzinfo is None:
            return None
        return {
            "ran_at": ran_at.isoformat(),
            "run_date": ran_at.astimezone(market_time.ET).date().isoformat(),
            "finished_at": run.finished_at.isoformat(),
            "duration_sec": run.duration_sec,
            "role": run.role, "model": run.model, "effort": run.effort,
            "verdict": run.verdict, "summary": run.summary,
            "findings": [str(f) for f in run.findings],
            "reason": run.reason,
            "sample_n": run.sample_n, "sample_total": run.sample_total,
            "metrics": _json_safe(run.metrics),
            "limits": _json_safe(_limits_for(run.role)),
            "criteria_version": C.LLM_EVAL_CRITERIA_VERSION,
            "code_sha": code_sha or None,
        }
    except Exception:  # noqa: BLE001
        return None


# ── which roles are due ─────────────────────────────────────────────────────────
def _entry(latest, role):
    e = latest.get(role) if isinstance(latest, dict) else None
    return e if isinstance(e, dict) else {}


def _row_date(row):
    """The ISO `run_date` of a stored row as a date, or None when missing / unparseable."""
    try:
        return date.fromisoformat(str(row.get("run_date"))[:10])
    except Exception:  # noqa: BLE001
        return None


def due_roles(latest, *, today: date):
    """The roles (in ROLE_ORDER) whose newest COMPLETED check is missing, has an unreadable
    date or is at least LLM_MONITOR_EVERY_DAYS ET calendar days old; None when `latest` is
    None (the table couldn't be read: nothing is spent). A future-dated row is not due. The
    age is a plain calendar-day difference: a Saturday that is a market holiday still runs."""
    if latest is None or not isinstance(latest, dict):
        return None
    out = []
    for role in ROLE_ORDER:
        vr = _entry(latest, role).get("verdict_row")
        d = _row_date(vr) if isinstance(vr, dict) else None
        if d is None or (today - d).days >= C.LLM_MONITOR_EVERY_DAYS:
            out.append(role)
    return tuple(out)


def run_due(now_et, *, api_key, load_latest, save, log, on_start=None, run=run_role):
    """Run every due role, save one row each. Returns the RoleRuns, [] when nothing is due
    or None when the table couldn't be read (nothing is spent). Never raises: an exception is
    logged and the runs finished so far are returned."""
    runs: list = []
    try:
        today = now_et.astimezone(market_time.ET).date()
        try:
            latest = load_latest()
        except Exception:  # noqa: BLE001
            latest = None
        due = due_roles(latest, today=today)
        if due is None:
            log("couldn't read llm_role_monitor_runs — skipped, nothing spent")
            return None
        if not due:
            log("not due")
            return []
        if on_start is not None:
            try:
                on_start(due)
            except Exception:  # noqa: BLE001 - bookkeeping only
                pass
        sha = os.environ.get("RAILWAY_GIT_COMMIT_SHA") or None
        with llm_usage.scope(USAGE_SCOPE):
            for role in due:
                r = run(role, api_key=api_key, log=log)
                runs.append(r)
                row = row_for(r, ran_at=now_et, code_sha=sha)
                try:
                    stored = bool(row) and bool(save(row))
                except Exception:  # noqa: BLE001
                    stored = False
                try:
                    runs[-1] = dataclasses.replace(r, saved=stored)
                except Exception:  # noqa: BLE001 - a fake run without the field: leave it
                    pass
                if stored:
                    log(f"{role}: {r.verdict} — saved")
                else:
                    log(f"{role}: {r.verdict} — llm_role_monitor_runs: write FAILED "
                        "(table missing or DB error)")
        return runs
    except Exception as exc:  # noqa: BLE001
        try:
            log(f"run_due: {type(exc).__name__} (ignored — runs so far returned)")
        except Exception:  # noqa: BLE001
            pass
        return runs


def has_finding(runs) -> bool:
    try:
        return any(r.verdict == VERDICT_FINDING for r in runs or ())
    except Exception:  # noqa: BLE001
        return False


def email_items(runs) -> list:
    """One dict per role checked in the run, for `notify.render_llm_monitor_email`."""
    out = []
    try:
        for r in runs or ():
            out.append({"role": r.role, "model": r.model, "effort": r.effort,
                        "verdict": r.verdict, "summary": r.summary,
                        "findings": list(r.findings), "reason": r.reason,
                        "saved": getattr(r, "saved", None)})
    except Exception:  # noqa: BLE001
        pass
    return out


# ── what 🩺 System Trust shows ─────────────────────────────────────────────────
def heading() -> str:
    return "Monthly decision-role check"


def explainer() -> str:
    return (f"Every {C.LLM_MONITOR_EVERY_DAYS} days the Saturday maintenance run re-runs each "
            "decision role's current model on recent inputs. score: today's re-scores against "
            f"the scores stored over the last {C.LLM_EVAL_SCORE_LOOKBACK_DAYS} UTC days; a move "
            "means the model or the score prompt changed, not that scores got better or worse. "
            "filter: three runs over recent negative headlines; shows the model still answers "
            "and how much its alert tiers vary run to run, not whether they are right. "
            "extract_trigger: labelled examples (ground truth) and your past trades' stored "
            "triggers. A finding emails you; nothing is switched automatically.")


@dataclass(frozen=True)
class RoleLine:
    role: str
    level: str          # ok | info | warn | unknown
    text: str
    details: tuple = ()


def _ident(model, effort) -> str:
    return f"{model}, effort {effort}" if effort else f"{model}"


def _role_line(role, entry, today, current) -> RoleLine:
    vr, lr = entry.get("verdict_row"), entry.get("last_row")
    bad = RoleLine(role, "unknown", f"{role}: the latest monthly check row is malformed or "
                   "has an unknown verdict, so it is not trusted.")
    if vr is None:
        if lr is None:
            return RoleLine(role, "info", f"{role}: no monthly check has run yet. It runs in the "
                            "Saturday maintenance run; if a Saturday has passed, check the "
                            "cron-maintenance log for 'llm_role_monitor_runs: write FAILED'.")
        if isinstance(lr, dict) and lr.get("verdict") == VERDICT_COULDNT_RUN and lr.get("reason"):
            return RoleLine(role, "warn", f"{role}: no monthly check has completed yet. Last "
                            f"attempt {_row_date_text(lr)} couldn't run: {lr.get('reason')}. "
                            "It retries each Saturday.")
        return bad
    if not isinstance(vr, dict) or vr.get("verdict") not in (VERDICT_CLEAN, VERDICT_FINDING):
        return bad
    d = _row_date(vr)
    if d is None:
        return bad
    age = max(0, (today - d).days)   # a future-dated row reads as checked today
    date_txt = d.isoformat()
    model, effort = vr.get("model"), vr.get("effort")
    summary = str(vr.get("summary") or "")
    later = ""
    if isinstance(lr, dict) and lr.get("verdict") == VERDICT_COULDNT_RUN:
        later = (f" A later attempt on {_row_date_text(lr)} couldn't run: {lr.get('reason')}. "
                 "It retries each Saturday.")
    lines = vr.get("findings")
    lines = [str(x) for x in lines] if isinstance(lines, list) else []
    if age >= C.LLM_MONITOR_STALE_DAYS:
        stale = (f"{role}: last completed check {date_txt}, {age} days ago "
                 f"(due every {C.LLM_MONITOR_EVERY_DAYS}, flagged at {C.LLM_MONITOR_STALE_DAYS}).")
        if vr.get("verdict") == VERDICT_CLEAN:
            return RoleLine(role, "warn", f"{stale} {summary}{later}")
        if not lines:
            return bad
        return RoleLine(role, "warn", f"{stale} FINDING. {lines[0]}{later}", tuple(lines[1:]))
    cur = current.get(role) if isinstance(current, dict) else None
    if cur is not None and (getattr(cur, "model", None), getattr(cur, "effort", None)) != (
            model, effort):
        old = f"{model} (effort {effort})" if effort else f"{model}"
        new = (f"{getattr(cur, 'model', None)} (effort {getattr(cur, 'effort', None)})"
               if getattr(cur, "effort", None) else f"{getattr(cur, 'model', None)}")
        return RoleLine(role, "info", f"{role}: last check {date_txt} was on {old}; the role now "
                        f"runs {new}. The next monthly check covers it.{later}")
    head = f"{role} ({_ident(model, effort)})"
    if vr.get("verdict") == VERDICT_CLEAN:
        return RoleLine(role, "ok", f"{head} · checked {date_txt}: {summary}{later}")
    if not lines:
        return bad
    drift = " See Score drift vs VADER below for when it began." if role == llm.ROLE_SCORE else ""
    return RoleLine(role, "warn", f"{head} · {date_txt}: FINDING. {lines[0]} {_SWITCH_NOTE}"
                    f"{drift}{later}", tuple(lines[1:]))


def _row_date_text(row) -> str:
    d = _row_date(row)
    return d.isoformat() if d is not None else "an unknown date"


def view(latest, *, today: date, current) -> list:
    """One `RoleLine` per decision role (ROLE_ORDER), or a single "unknown" line when the
    table couldn't be read. A malformed row reads "unknown" for its role, never "ok". Never
    raises."""
    try:
        if latest is None or not isinstance(latest, dict):
            return [RoleLine("all", "unknown", _NOT_CHECKED_MSG)]
        out = []
        for role in ROLE_ORDER:
            try:
                out.append(_role_line(role, _entry(latest, role), today, current))
            except Exception:  # noqa: BLE001
                out.append(RoleLine(role, "unknown", f"{role}: the latest monthly check row "
                                    "could not be read, so it is not trusted."))
        return out
    except Exception:  # noqa: BLE001
        return [RoleLine("all", "unknown", "The monthly decision-role check could not be "
                         "summarised, so a change in the decision-role models is not checked here.")]

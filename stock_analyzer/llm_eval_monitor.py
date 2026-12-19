"""The decision-role eval runner, shared by `scripts/llm_role_eval.py` and (in C2) the
monthly decision-role check (LLM-1 Part B item 1, docs/plans/llm-model-routing.md).

Moved out of the script so the cron lane and the script run ONE sampler and ONE
eval path. Pure orchestration over the engine in `llm_role_eval`: it reads the
sample (through the injected db / news_intelligence / premortem_monitor modules),
runs `ev.eval_score` / `ev.eval_filter` / `ev.eval_trigger` and returns the result.
It never writes anything (no cache, trades, reference tables or eval rows); the
script saves its own `llm_role_evals` row. Import-light: no streamlit.

Every limit lives in constants.py (`LLM_EVAL_*`) and is read inside the engine.
"""
from __future__ import annotations

import json
import random
from datetime import date, timedelta
from pathlib import Path

from stock_analyzer import constants as C
from stock_analyzer import llm, llm_role_eval as ev, sentiment_cache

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

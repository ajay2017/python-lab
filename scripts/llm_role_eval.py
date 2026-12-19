#!/usr/bin/env python3
"""Run the decision-role eval (docs/plans/llm-model-routing.md section 17.3).

Chunk C2. App Settings may switch `score` / `filter` / `extract_trigger` to a new
model only after a stored PASSING eval of that exact model + effort. This script
runs that eval and, unless --no-save, stores one `llm_role_evals` row.

Side effects: reads `sentiment_llm_cache`, `score_history`, `trades`; makes real
Anthropic calls (score: about 3 per sampled row; filter: 3 passes over the
negative headlines in batches of 25; extract_trigger: 2 per fixture case / trade);
writes ONLY one `llm_role_evals` row (never the score cache, trades or
reference_tables). Needs SUPABASE_URL, SUPABASE_KEY and an Anthropic key in the
environment (run from a normal shell). Running with --model equal to the current
model is allowed: that is the engine check.

Usage:
    python scripts/llm_role_eval.py --role score --model claude-haiku-5-5
    python scripts/llm_role_eval.py --role filter --model claude-haiku-5-5 --no-save
    python scripts/llm_role_eval.py --role extract_trigger --model claude-haiku-5-5 --max-rows 5
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from stock_analyzer import constants as C  # noqa: E402
from stock_analyzer import llm, llm_eval_monitor as mon, llm_role_eval as ev  # noqa: E402

# The runner moved to stock_analyzer/llm_eval_monitor.py (shared with the monthly check);
# these names stay here so this script's callers and tests are unchanged. Only FIXTURE and
# WORKERS are passed through to `mon.eval_role`; patching `_score_cumulative`, `_window`,
# `SAMPLE_SEED` or `sample_rows` on this script no longer reaches the runner, so patch
# `stock_analyzer.llm_eval_monitor` instead.
FIXTURE = mon.FIXTURE
SAMPLE_SEED = mon.SAMPLE_SEED
WORKERS = mon.WORKERS
MAX_DISAGREEMENT_LINES = 20
MAX_DIAGNOSTIC_LINES = 20


def _die(msg: str, code: int = 2):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def _code_sha() -> str | None:
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, timeout=10,
                             cwd=str(Path(__file__).resolve().parent.parent))
        sha = out.stdout.decode("utf-8", "replace").strip()
        return sha if out.returncode == 0 and sha else None
    except Exception:  # noqa: BLE001
        return None


_current_setting = mon.current_setting
_score_cumulative = mon.score_cumulative
_window = mon.window
score_sample = mon.score_sample
sample_rows = mon.sample_rows
_recording_complete = mon.recording_complete


def _print_report(res: ev.EvalResult, role: str) -> None:
    print()
    print(f"=== {role} eval: {'PASS' if res.passed else 'FAIL'} ===")
    print(f"model {res.model}  effort {res.effort}  criteria v{res.criteria_version}  "
          f"sample_n {res.sample_n}  baseline: {res.baseline}")
    print("capabilities hash:", res.capabilities_hash[:16], "...")
    if res.metrics.get("max_rows"):
        print(f"subsample {min(res.metrics['max_rows'], res.metrics.get('sample_total') or 0)} "
              f"of {res.metrics.get('sample_total')}")
    print()
    print(f"{'metric':44} {'value':>10}   {'limit':>8}  constant")
    for key, const, limit, label in ev.limit_table(role):
        v = res.metrics.get(key)
        print(f"{label:44} {ev._fmt(v):>10}   {ev._fmt(limit):>8}  {const}")
    print()
    if role == llm.ROLE_SCORE:
        hr = res.metrics.get("history_rows", 0)
        print(f"  history_rows (sampled rows with a score_history composite): {hr}"
              + ("   <-- 0: band crossings cannot be measured" if not hr else ""))
    extras = {k: v for k, v in res.metrics.items()
              if k not in {k2 for k2, *_ in ev.limit_table(role)} and k not in ("real_disagreements", "fixture_outcomes",
                                                       "failure_diagnostics", "api_errors_top")}
    for k, v in extras.items():
        print(f"  {k}: {v if not isinstance(v, float) else round(v, 4)}")
    for c in res.metrics.get("fixture_outcomes", []) or []:
        print(f"  fixture case {c['id']} run {c['run']} {c['class']}: expected "
              f"{c['expected']} got {c['got']} | text: {c['text']}")
    dis = res.metrics.get("real_disagreements", []) or []
    for d in dis[:MAX_DISAGREEMENT_LINES]:
        print(f"  real-trade disagreement: trade {d['trade_id']} run {d['run']} "
              f"{d['class']}: stored {d['stored']} vs candidate {d['candidate']} "
              f"| text: {d.get('text', '')}")
    if len(dis) > MAX_DISAGREEMENT_LINES:
        print(f"  ... and {len(dis) - MAX_DISAGREEMENT_LINES} more")
    diag = res.metrics.get("failure_diagnostics", []) or []
    n_fail = (res.metrics.get("api_failures_unrecovered", 0) or 0) + (res.metrics.get("model_failures", 0) or 0)
    for g in diag[:MAX_DIAGNOSTIC_LINES]:
        who = (f"trade {g['trade_id']} ({g.get('source')}) len {g.get('commitment_len')} "
               f"'{g.get('commitment')}'" if "trade_id" in g else
               f"{g.get('ticker')} {g.get('score_date') or g.get('title') or ''}")
        print(f"  failed call [{g.get('kind')}] {who} run {g.get('run')}: "
              f"stop_reason {g.get('stop_reason')} status {g.get('status')} error {g.get('error')}")
    if n_fail > min(len(diag), MAX_DIAGNOSTIC_LINES):
        print(f"  ... and {n_fail - min(len(diag), MAX_DIAGNOSTIC_LINES)} more failed calls (not shown)")
    if res.failures:
        print("\nFailed limits:")
        for f in res.failures:
            print("  -", f)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--role", required=True,
                    choices=[llm.ROLE_SCORE, llm.ROLE_FILTER, llm.ROLE_EXTRACT_TRIGGER])
    ap.add_argument("--model", required=True)
    ap.add_argument("--effort", default=None)
    ap.add_argument("--max-rows", type=int, default=None,
                    help="cap the sampled rows (quick try; the min-sample limit will then fail)")
    ap.add_argument("--no-save", action="store_true")
    args = ap.parse_args(argv)

    for var in ("SUPABASE_URL", "SUPABASE_KEY"):
        if not os.environ.get(var):
            _die(f"{var} is not set in the environment.")
    api_key = llm.resolve_anthropic_key(environ=os.environ)
    if not api_key:
        _die("no Anthropic key found (ANTHROPIC_API_KEY).")

    if args.effort and args.effort not in llm.ALLOWED_EFFORTS:
        _die(f"effort {args.effort!r} is not allowed (allowed: "
             f"{list(llm.ALLOWED_EFFORTS)}).")
    caps, err, _kind = llm.retrieve_model(api_key, args.model)
    if caps is None:
        _die(f"couldn't retrieve model {args.model!r} from the Models API: {err}")
    if args.effort and args.effort not in (caps.get("efforts") or []):
        _die(f"model {args.model!r} doesn't list effort {args.effort!r} "
             f"(supports {caps.get('efforts')}).")
    candidate = llm.RoleSetting(model=args.model, effort=args.effort, capabilities=caps)
    current = _current_setting(args.role)
    print(f"role {args.role}: current {current.model} (effort {current.effort}) -> "
          f"candidate {candidate.model} (effort {candidate.effort})")

    from stock_analyzer import db
    from stock_analyzer import news_intelligence as ni, premortem_monitor as pm

    tally = ev.CallTally()
    real_complete, llm.complete = _recording_complete(tally)
    try:
        res = _run_eval(args, db, ni, pm, api_key, current, candidate, tally)
    finally:
        llm.complete = real_complete

    rows_t = tally.rows()
    # Only UNRECOVERED API failures count (the engine's own tally of final calls);
    # refusals, timeouts, cut-offs and unparseable replies are a FAIL, not "no verdict".
    problem = ev.api_problem(res.metrics, key=api_key)
    if problem:
        print()
        print("API / connection problem: no verdict")
        print(f"{problem['failures']} of {problem['calls']} calls failed at the API after "
              f"any retry ({problem['pct']:.1f}%, limit {C.LLM_EVAL_MAX_FAILURE_PCT}%). Nothing saved.")
        for (status, err), n in problem["top"]:
            print(f"  {n} x status {status}: {err}")
        return 3

    _print_report(res, args.role)
    bad = ev.api_failures(rows_t)
    if bad:
        (status, err), n = ev.top_api_errors(bad, api_key, 1)[0]
        print(f"\nAPI errors (raw, incl. any a retry recovered): {len(bad)} of {len(rows_t)} "
              f"calls; top: {n} x status {status}: {err}")
    if args.no_save:
        print("\n--no-save: nothing stored.")
    else:
        eval_id = db.save_llm_role_eval(res.to_row(ran_by="script", code_sha=_code_sha()))
        if eval_id is None:
            print("\nWARNING: the eval row was NOT saved (DDL missing, read-only or DB error).")
            return 1
        print(f"\nSaved llm_role_evals id {eval_id}.")
    return 0 if res.passed else 1


def _run_eval(args, db, ni, pm, api_key, current, candidate, tally):
    # FIXTURE / WORKERS are passed through so a patch of this module's globals still
    # reaches the moved runner.
    res, why = mon.eval_role(args.role, db_mod=db, ni_mod=ni, pm_mod=pm, api_key=api_key,
                             current=current, candidate=candidate, tally=tally,
                             max_rows=args.max_rows, log=print, workers=WORKERS,
                             fixture_path=FIXTURE)
    if res is None:
        _die(why, 1)
    return res


if __name__ == "__main__":
    sys.exit(main())

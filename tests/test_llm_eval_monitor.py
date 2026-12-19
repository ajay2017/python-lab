"""LLM-1 Part B item 1 (F-352): the monthly decision-role check.

Pure logic (`stock_analyzer/llm_eval_monitor.py`: verdicts, due-ness, the stored row, the
System Trust lines), the scoped tally in `llm_usage`, the two `db` helpers for
`llm_role_monitor_runs`, the finding email, the cron sub-job and its isolation from the lane's
outcome, and AST pins on BOTH ends of the wiring (producer: `cron_runner._run_maintenance` /
`_run_llm_monitor_subjob`; consumer: the System Trust section of app.py). The AST trees come
from `tests._ast_cache.shared_tree` inside the test functions only.
"""
from __future__ import annotations

import ast
import json
import math
import pathlib
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import pytest

from stock_analyzer import constants as C
from stock_analyzer import db, llm, llm_eval_monitor as mon, llm_role_eval as ev, llm_usage
from stock_analyzer import market_time
from tests._ast_cache import shared_tree

pytestmark = [pytest.mark.fast, pytest.mark.xdist_group(name="llm_eval_monitor")]

_ROOT = pathlib.Path(__file__).resolve().parent.parent
MIN_SCORE = C.LLM_EVAL_SCORE_MIN_TICKER_DAYS
MIN_FILTER = C.LLM_EVAL_FILTER_MIN_HEADLINES


def _et(y, m, d, hh=10, mm=0):
    return market_time.ET.localize(datetime(y, m, d, hh, mm))


def _res(**kw):
    base = dict(text="t", stop_reason="end_turn", error=None, model="m-served",
                usage=None, requested_model="m-asked")
    base.update(kw)
    return llm.LLMResult(**base)


@pytest.fixture(autouse=True)
def _clean_usage():
    llm_usage.reset()
    yield
    llm_usage.reset()


# ── metric builders ─────────────────────────────────────────────────────────

def _score(**kw):
    m = {"sample_n": 250, "mean_shift_current": 0.1, "mean_abs_current": 0.3,
         "self_spread": 0.2, "history_rows": 100, "band_cross_current_pct": 1.5,
         "window": ["2026-11-19", "2026-12-18"], "final_calls": 750,
         "api_failures_unrecovered": 0}
    m.update(kw)
    return m


def _filter(**kw):
    m = {"sample_n": 300, "compared_n": 280, "loosen_noise_pct": 2.0, "tighten_noise_pct": 1.0,
         "failure_pct_c1": 0.0, "failure_pct_c2": 1.0, "failure_pct_candidate": 3.5,
         "loosen_net_pct": 0.0, "critical_release_net_pct": 0.0, "failure_pct": 3.5}
    m.update(kw)
    return m


def _trigger(**kw):
    m = {"fixture_n": 10, "real_n": 5, "invented": 0, "wrong_direction": 0,
         "fixture_wrong_price": 0, "fixture_misses": 0, "real_other": 0, "failure_pct": 0.0,
         "fixture_outcomes": [], "real_disagreements": []}
    m.update(kw)
    return m


_PROBLEM = {"failures": 40, "calls": 100, "pct": 40.0, "top": [((529, "overloaded"), 40)]}


# ── score_verdict ───────────────────────────────────────────────────────────

LIM = C.LLM_MONITOR_SCORE_MAX_DRIFT_PTS


@pytest.mark.parametrize("d", [LIM, -LIM, 0.0])
def test_score_drift_at_the_limit_is_clean(d):
    assert mon.score_verdict(_score(mean_shift_current=d), api_problem=None).verdict == "clean"


@pytest.mark.parametrize("d", [LIM + 1e-7, -(LIM + 1e-7)])
def test_score_drift_just_over_the_limit_is_a_finding(d):
    v = mon.score_verdict(_score(mean_shift_current=d), api_problem=None)
    assert v.verdict == "finding" and v.reason is None and len(v.findings) == 2
    assert f"{d:+.2f} pts on average" in v.findings[0]
    assert "(2026-11-19 to 2026-12-18, UTC)" in v.findings[0]
    assert f"limit ±{LIM:g}" in v.findings[0]
    assert "1.5% of 100 ticker-days with a stored composite would change band." in v.findings[1]


def test_score_finding_without_history_rows_omits_the_band_clause():
    v = mon.score_verdict(_score(mean_shift_current=2.0, history_rows=0), api_problem=None)
    assert v.verdict == "finding" and v.findings[1].endswith("between two runs today.")
    assert "band" not in v.findings[1]


@pytest.mark.parametrize("d", [None, float("nan"), float("inf"), "x", True])
def test_score_unmeasurable_drift_could_not_run_never_clean(d):
    v = mon.score_verdict(_score(mean_shift_current=d), api_problem=None)
    assert v.verdict == "couldnt_run" and v.reason


def test_score_sample_boundary():
    low = mon.score_verdict(_score(sample_n=MIN_SCORE - 1), api_problem=None)
    assert low.verdict == "couldnt_run"
    assert low.reason == (f"only {MIN_SCORE - 1} stored ticker-days were re-scored in all three "
                          f"runs, fewer than {MIN_SCORE} needed")
    assert mon.score_verdict(_score(sample_n=MIN_SCORE), api_problem=None).verdict == "clean"
    judged = mon.score_verdict(_score(sample_n=MIN_SCORE, mean_shift_current=3.0), api_problem=None)
    assert judged.verdict == "finding"
    assert mon.score_verdict(_score(sample_n=None), api_problem=None).verdict == "couldnt_run"


def test_an_api_problem_beats_any_drift():
    v = mon.score_verdict(_score(mean_shift_current=9.0), api_problem=_PROBLEM)
    assert v.verdict == "couldnt_run" and v.findings == ()
    assert v.reason == (f"40 of 100 calls failed at the API (40.0%, over "
                        f"{C.LLM_EVAL_MAX_FAILURE_PCT:g}%); top: status 529: overloaded")


# ── filter_verdict ──────────────────────────────────────────────────────────

def test_filter_compared_boundary():
    low = mon.filter_verdict(_filter(compared_n=MIN_FILTER - 1, sample_n=300), api_problem=None)
    assert low.verdict == "couldnt_run"
    assert low.reason == (f"only {MIN_FILTER - 1} of 300 negative headlines were scored in all "
                          f"three runs, fewer than {MIN_FILTER}")
    assert mon.filter_verdict(_filter(compared_n=MIN_FILTER), api_problem=None).verdict == "clean"
    assert mon.filter_verdict(_filter(compared_n=None), api_problem=None).verdict == "couldnt_run"


def test_filter_is_never_a_finding():
    v = mon.filter_verdict(_filter(loosen_net_pct=99.0, critical_release_net_pct=99.0,
                                   loosen_noise_pct=99.0, failure_pct=99.0,
                                   failure_pct_candidate=99.0), api_problem=None)
    assert v.verdict == "clean" and v.findings == ()


def test_filter_api_problem_could_not_run():
    assert mon.filter_verdict(_filter(), api_problem=_PROBLEM).verdict == "couldnt_run"


# ── trigger_verdict ─────────────────────────────────────────────────────────

def test_trigger_clean_baseline_and_empty_fixture():
    assert mon.trigger_verdict(_trigger(), api_problem=None).verdict == "clean"
    v = mon.trigger_verdict(_trigger(fixture_n=0), api_problem=None)
    assert v.verdict == "couldnt_run" and "fixture is empty" in v.reason
    assert mon.trigger_verdict(_trigger(), api_problem=_PROBLEM).verdict == "couldnt_run"


@pytest.mark.parametrize("key,limit", [
    ("invented", C.LLM_EVAL_TRIGGER_MAX_INVENTED),
    ("wrong_direction", C.LLM_EVAL_TRIGGER_MAX_WRONG_DIRECTION),
    ("fixture_wrong_price", C.LLM_EVAL_TRIGGER_MAX_WRONG_PRICE),
    ("fixture_misses", C.LLM_EVAL_TRIGGER_MAX_MISSES),
    ("real_other", C.LLM_EVAL_TRIGGER_MAX_REAL_DISAGREE),
])
def test_trigger_limits_boundary_at_the_eval_constants(key, limit):
    assert mon.trigger_verdict(_trigger(**{key: limit}), api_problem=None).verdict == "clean"
    over = mon.trigger_verdict(_trigger(**{key: limit + 1}), api_problem=None)
    assert over.verdict == "finding" and over.findings


def test_trigger_failure_pct_boundary():
    assert mon.trigger_verdict(_trigger(failure_pct=5.0), api_problem=None).verdict == "clean"
    assert mon.trigger_verdict(_trigger(failure_pct=5.01), api_problem=None).verdict == "finding"


def test_trigger_finding_lists_labelled_cases_only():
    outcomes = [{"id": "fx-7", "run": 2, "class": "invented", "text": "t",
                 "expected": {"price": None, "direction": None},
                 "got": {"checkable": True, "direction": "below", "price_level": 95.0}}]
    dis = [{"trade_id": 41, "run": 1, "class": "wrong_price",
            "stored": {"price": 90.0, "direction": "below"},
            "candidate": {"checkable": True, "direction": "below", "price_level": 92.5}},
           {"trade_id": 99, "run": 1, "class": "invented", "unlabelled": True,
            "stored": {"price": None, "direction": None}, "candidate": None}]
    v = mon.trigger_verdict(_trigger(invented=1, fixture_outcomes=outcomes,
                                     real_disagreements=dis), api_problem=None)
    text = "\n".join(v.findings)
    assert ("Labelled example fx-7, run 2: invented; expected no trigger, got below 95"
            in text)
    assert "Trade 41, run 1: wrong_price; stored below 90, model now below 92.5" in text
    assert "Trade 99" not in text


def test_finding_lines_are_capped_with_an_and_n_more_line():
    outcomes = [{"id": f"fx-{i}", "run": 1, "class": "missed", "text": "t",
                 "expected": {"price": 10.0, "direction": "below"}, "got": None}
                for i in range(40)]
    v = mon.trigger_verdict(_trigger(invented=1, fixture_outcomes=outcomes), api_problem=None)
    total = 1 + 40            # the one failed-limit line + 40 cases
    assert len(v.findings) == mon.MAX_FINDING_LINES + 1
    assert v.findings[-1] == f"… and {total - mon.MAX_FINDING_LINES} more"


# ── summary wording ─────────────────────────────────────────────────────────

def test_summaries_use_the_real_metric_keys():
    s = mon.summary_for("score", "clean", _score(sample_n=250, mean_shift_current=-0.12,
                                                 mean_abs_current=0.31, self_spread=0.27), None)
    assert s == ("Re-scored 250 stored ticker-days three times: composite moved -0.12 pts on "
                 f"average vs the stored scores (limit ±{LIM:g}); average move 0.31 vs 0.27 pts "
                 "between two runs today.")
    f = mon.summary_for("filter", "clean", _filter(), None)
    assert f == ("Scored 300 negative headlines three times (280 compared): between two runs "
                 "2.0% got a less severe alert tier and 1.0% a more severe one; up to 3.5% got "
                 "no score in a run.")
    t = mon.summary_for("extract_trigger", "clean", _trigger(fixture_misses=1, real_other=0), None)
    assert t == (f"10 labelled examples, twice: 0 wrong prices, 1 missed (limit "
                 f"{C.LLM_EVAL_TRIGGER_MAX_MISSES}), 0 invented, 0 reversed; 5 past trades: 0 "
                 f"disagreements with the stored trigger "
                 f"(limit {C.LLM_EVAL_TRIGGER_MAX_REAL_DISAGREE}).")
    assert mon.summary_for("score", "couldnt_run", {}, "no key") == "Couldn't run: no key"


def test_summary_never_raises_or_returns_empty():
    assert mon.summary_for("score", "clean", None, None)
    assert mon.summary_for("nope", "clean", {}, None) == "nope: clean"


def test_explainer_and_heading():
    assert mon.heading() == "Monthly decision-role check"
    e = mon.explainer()
    assert f"Every {C.LLM_MONITOR_EVERY_DAYS} days" in e
    assert f"last {C.LLM_EVAL_SCORE_LOOKBACK_DAYS} UTC days" in e
    assert "nothing is switched automatically" in e


# ── run_role ────────────────────────────────────────────────────────────────

def _result(role, metrics, sample_n=250):
    return ev.EvalResult(role=role, model="m", effort="low", capabilities_hash="h",
                         criteria_version=C.LLM_EVAL_CRITERIA_VERSION, baseline="b",
                         sample_n=sample_n, metrics=dict(metrics))


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        self.t += 2.5
        return self.t


_NOW = lambda: _et(2026, 12, 26, 10, 14)  # noqa: E731


def _spy_engine(monkeypatch, per_role):
    calls = []

    def spy(role, **kw):
        calls.append((role, kw))
        return per_role[role], None
    monkeypatch.setattr(mon, "eval_role", spy)
    return calls


def test_run_role_checks_the_current_model_against_itself_with_the_role_caps(monkeypatch):
    calls = _spy_engine(monkeypatch, {
        "score": _result("score", _score(sample_total=900), 250),
        "filter": _result("filter", _filter(sample_total=700), 300),
        "extract_trigger": _result("extract_trigger", _trigger(sample_total=15), 15)})
    runs = {r: mon.run_role(r, api_key="k", log=lambda m: None, db_mod=object(), ni_mod=object(),
                            pm_mod=object(), clock=_Clock(), now=_NOW) for r in mon.ROLE_ORDER}
    caps = {role: kw["max_rows"] for role, kw in calls}
    assert caps == {"score": C.LLM_MONITOR_SCORE_MAX_ROWS,
                    "filter": C.LLM_MONITOR_FILTER_MAX_HEADLINES,
                    "extract_trigger": None}
    for _role, kw in calls:
        assert kw["candidate"] is kw["current"]
        assert kw["api_key"] == "k"
    s = runs["score"]
    assert s.verdict == "clean" and s.sample_n == 250 and s.sample_total == 900
    assert s.model and s.finished_at == _NOW() and s.duration_sec == 2.5
    assert runs["extract_trigger"].sample_total == 15


def test_run_role_a_finding_carries_its_lines(monkeypatch):
    _spy_engine(monkeypatch, {"score": _result("score", _score(mean_shift_current=1.5))})
    r = mon.run_role("score", api_key="k", log=lambda m: None, db_mod=object(), ni_mod=object(),
                     pm_mod=object(), now=_NOW)
    assert r.verdict == "finding" and len(r.findings) == 2 and r.reason is None
    assert r.summary.startswith("Re-scored 250 stored ticker-days")


def test_run_role_api_trouble_is_couldnt_run_and_masks_the_key(monkeypatch):
    m = _score(mean_shift_current=9.0, final_calls=100, api_failures_unrecovered=40,
               api_errors_top=[[529, "boom sk-secret-key", 40]])
    _spy_engine(monkeypatch, {"score": _result("score", m)})
    r = mon.run_role("score", api_key="sk-secret-key", log=lambda m: None, db_mod=object(),
                     ni_mod=object(), pm_mod=object(), now=_NOW)
    assert r.verdict == "couldnt_run" and "sk-secret-key" not in r.reason
    assert "***" in r.reason


def test_run_role_masks_the_key_inside_nested_metrics_so_a_saved_row_never_holds_it(monkeypatch):
    key = "sk-secret-key"
    m = _score(api_errors_top=[[529, f"boom {key}", 40]], note=(f"x {key}", {"k": [f"{key}{key}"]}),
               sample_total=900)
    _spy_engine(monkeypatch, {"score": _result("score", m)})
    r = mon.run_role("score", api_key=key, log=lambda m: None, db_mod=object(),
                     ni_mod=object(), pm_mod=object(), now=_NOW)
    row = mon.row_for(r, ran_at=_et(2026, 12, 26), code_sha=None)
    blob = json.dumps(row)
    assert key not in blob
    assert row["metrics"]["api_errors_top"] == [[529, "boom ***", 40]]
    assert row["metrics"]["note"] == ["x ***", {"k": ["******"]}]


def test_run_role_an_empty_key_leaves_the_metrics_unchanged(monkeypatch):
    m = _score(api_errors_top=[[529, "boom", 1]], sample_total=900)
    _spy_engine(monkeypatch, {"score": _result("score", m)})
    r = mon.run_role("score", api_key="", log=lambda m: None, db_mod=object(),
                     ni_mod=object(), pm_mod=object(), now=_NOW)
    assert r.metrics == m


def test_a_raising_engine_is_couldnt_run_never_clean_and_llm_complete_is_restored(monkeypatch):
    before = llm.complete

    def boom(role, **kw):
        assert llm.complete is not before        # the recording wrapper is installed
        raise RuntimeError("engine exploded")
    monkeypatch.setattr(mon, "eval_role", boom)
    r = mon.run_role("filter", api_key="k", log=lambda m: None, db_mod=object(),
                     ni_mod=object(), pm_mod=object(), now=_NOW)
    assert r.verdict == "couldnt_run"
    assert r.reason == "the check itself failed (RuntimeError)"
    assert r.summary == "Couldn't run: the check itself failed (RuntimeError)"
    assert llm.complete is before


def test_an_unreadable_input_is_couldnt_run_with_the_engine_reason(monkeypatch):
    monkeypatch.setattr(mon, "eval_role",
                        lambda role, **kw: (None, "couldn't read score_history."))
    r = mon.run_role("score", api_key="k", log=lambda m: None, db_mod=object(),
                     ni_mod=object(), pm_mod=object(), now=_NOW)
    assert r.verdict == "couldnt_run" and r.reason == "couldn't read score_history."


def test_unreadable_settings_make_no_llm_call(monkeypatch):
    monkeypatch.setattr(mon, "settings_readable", lambda: False)
    monkeypatch.setattr(mon, "eval_role", lambda *a, **k: pytest.fail("must not evaluate"))
    monkeypatch.setattr(llm, "complete", lambda *a, **k: pytest.fail("no LLM call"))
    r = mon.run_role("score", api_key="k", log=lambda m: None, now=_NOW)
    assert r.verdict == "couldnt_run" and r.model is None
    assert r.reason == "couldn't read the decision-role settings, so the model in use is unknown"


def test_settings_readable_states(monkeypatch):
    from stock_analyzer import llm_decision_settings as lds

    class _Snap:
        def __init__(self, state):
            self.state = state
    for state, want in ((lds.STATE_OK, True), (lds.STATE_NO_ROW, True),
                        (lds.STATE_UNREADABLE, False), (lds.STATE_INVALID, False)):
        monkeypatch.setattr(lds, "get_snapshot", lambda s=state: _Snap(s))
        assert mon.settings_readable() is want

    def boom():
        raise RuntimeError("x")
    monkeypatch.setattr(lds, "get_snapshot", boom)
    assert mon.settings_readable() is False


# ── row_for ─────────────────────────────────────────────────────────────────

def _roleRun(role="score", verdict="clean", **kw):
    base = dict(role=role, model="claude-x", effort="low", verdict=verdict,
                summary="a summary", findings=(), reason=None, sample_n=250, sample_total=900,
                metrics={"a": 1}, duration_sec=12.5, finished_at=_et(2026, 12, 26, 10, 14))
    base.update(kw)
    return mon.RoleRun(**base)


def test_row_for_uses_the_et_date_of_ran_at():
    ran = datetime(2026, 12, 25, 23, 30, tzinfo=timezone(timedelta(hours=-5)))
    row = mon.row_for(_roleRun(), ran_at=ran, code_sha="abc")
    assert row["run_date"] == "2026-12-25" and row["ran_at"] == "2026-12-25T23:30:00-05:00"
    assert row["code_sha"] == "abc" and row["criteria_version"] == C.LLM_EVAL_CRITERIA_VERSION
    # the same instant seen from UTC is already the 26th; the ET date is what counts
    utc = datetime(2026, 12, 26, 4, 30, tzinfo=timezone.utc)
    assert mon.row_for(_roleRun(), ran_at=utc, code_sha=None)["run_date"] == "2026-12-25"


def test_row_for_a_naive_clock_is_none():
    assert mon.row_for(_roleRun(), ran_at=datetime(2026, 12, 25, 10, 0), code_sha=None) is None
    assert mon.row_for(_roleRun(), ran_at="2026-12-25", code_sha=None) is None


def test_row_for_makes_metrics_json_safe_and_records_the_limits():
    m = {"x": float("nan"), "y": [float("inf"), 1.5], "z": {"k": (1, 2)}, "w": float("-inf")}
    row = mon.row_for(_roleRun(metrics=m), ran_at=_et(2026, 12, 26), code_sha=None)
    assert row["metrics"] == {"x": None, "y": [None, 1.5], "z": {"k": [1, 2]}, "w": None}
    assert row["limits"] == {"LLM_MONITOR_SCORE_MAX_DRIFT_PTS": LIM,
                             "LLM_EVAL_SCORE_MIN_TICKER_DAYS": MIN_SCORE,
                             "LLM_EVAL_MAX_FAILURE_PCT": C.LLM_EVAL_MAX_FAILURE_PCT}
    f = mon.row_for(_roleRun(role="filter"), ran_at=_et(2026, 12, 26), code_sha=None)
    assert set(f["limits"]) == {"LLM_EVAL_FILTER_MIN_HEADLINES", "LLM_EVAL_MAX_FAILURE_PCT"}
    t = mon.row_for(_roleRun(role="extract_trigger"), ran_at=_et(2026, 12, 26), code_sha=None)
    assert "LLM_EVAL_TRIGGER_MAX_MISSES" in t["limits"] and "LLM_EVAL_MAX_FAILURE_PCT" in t["limits"]
    assert all(k.startswith(("LLM_EVAL_TRIGGER_", "LLM_EVAL_MAX_FAILURE")) for k in t["limits"])
    assert row["findings"] == [] and row["reason"] is None and row["verdict"] == "clean"


# ── due_roles / run_due: the time-context matrix ────────────────────────────

def _vrow(run_date, verdict="clean", **kw):
    row = {"id": 1, "ran_at": f"{run_date}T15:00:00+00:00", "run_date": run_date, "role": "score",
           "model": "claude-x", "effort": "low", "verdict": verdict,
           "summary": "a summary", "findings": [], "reason": None,
           "sample_n": 250, "sample_total": 900}
    if verdict == "finding":
        row["findings"] = ["line one.", "line two."]
    if verdict == "couldnt_run":
        row["reason"], row["model"], row["summary"] = "no key", None, "Couldn't run: no key"
    row.update(kw)
    return row


def _latest(verdict_date=None, last=None, verdict="clean", roles=mon.ROLE_ORDER, **kw):
    vr = _vrow(verdict_date, verdict, **kw) if verdict_date else None
    return {r: {"verdict_row": dict(vr, role=r) if vr else None,
                "last_row": (dict(last, role=r) if last else (dict(vr, role=r) if vr else None))}
            for r in roles}


def _ago(today, days):
    return (today - timedelta(days=days)).isoformat()


TODAY = date(2026, 12, 26)   # a Saturday (and the day after Christmas week)
EVERY, STALE = C.LLM_MONITOR_EVERY_DAYS, C.LLM_MONITOR_STALE_DAYS


def test_no_rows_every_role_is_due_and_the_view_is_three_info_lines():
    latest = _latest()
    assert mon.due_roles(latest, today=TODAY) == mon.ROLE_ORDER
    lines = mon.view(latest, today=TODAY, current={})
    assert [(l.role, l.level) for l in lines] == [(r, "info") for r in mon.ROLE_ORDER]
    assert "no monthly check has run yet" in lines[0].text
    assert "llm_role_monitor_runs: write FAILED" in lines[0].text


def test_due_age_boundary():
    assert mon.due_roles(_latest(_ago(TODAY, EVERY - 1)), today=TODAY) == ()
    assert mon.due_roles(_latest(_ago(TODAY, EVERY)), today=TODAY) == mon.ROLE_ORDER


def test_stale_age_boundary_in_the_view():
    ok = mon.view(_latest(_ago(TODAY, STALE - 1)), today=TODAY, current={})
    assert {l.level for l in ok} == {"ok"}
    stale = mon.view(_latest(_ago(TODAY, STALE)), today=TODAY, current={})
    assert {l.level for l in stale} == {"warn"}
    assert stale[0].text.startswith(
        f"extract_trigger: last completed check {_ago(TODAY, STALE)}, {STALE} days ago "
        f"(due every {EVERY}, flagged at {STALE}). a summary")


def test_a_couldnt_run_row_does_not_reset_the_clock():
    last = _vrow(_ago(TODAY, 2), "couldnt_run")
    latest = _latest(_ago(TODAY, 30), last=last)
    assert mon.due_roles(latest, today=TODAY) == mon.ROLE_ORDER
    line = mon.view(latest, today=TODAY, current={})[0]
    assert line.level == "ok"      # 30 days old: due, but not stale; the level is kept
    assert line.text.endswith(f" A later attempt on {_ago(TODAY, 2)} couldn't run: no key. "
                              "It retries each Saturday.")


def test_no_completed_row_ever_and_a_couldnt_run_attempt_is_amber():
    last = _vrow(_ago(TODAY, 7), "couldnt_run")
    latest = {r: {"verdict_row": None, "last_row": dict(last, role=r)} for r in mon.ROLE_ORDER}
    line = mon.view(latest, today=TODAY, current={})[0]
    assert line.level == "warn"
    assert line.text == (f"extract_trigger: no monthly check has completed yet. Last attempt "
                         f"{_ago(TODAY, 7)} couldn't run: no key. It retries each Saturday.")


def test_weekend_run_saturday_viewed_sunday_is_ok():
    sat, sun = date(2026, 12, 26), date(2026, 12, 27)
    assert sat.weekday() == 5 and sun.weekday() == 6
    latest = _latest(sat.isoformat())
    assert mon.due_roles(latest, today=sun) == ()
    line = mon.view(latest, today=sun, current={})[0]
    assert line.level == "ok"
    assert line.text == (f"extract_trigger (claude-x, effort low) · checked {sat.isoformat()}: "
                         "a summary")


@pytest.mark.parametrize("last,today", [("2026-11-28", "2026-12-26"),    # the day after Thanksgiving week
                                        ("2026-12-05", "2027-01-02")])   # New Year's weekend
def test_holiday_saturdays_still_run(last, today):
    t = date.fromisoformat(today)
    assert t.weekday() == 5
    assert mon.due_roles(_latest(last), today=t) == mon.ROLE_ORDER


@pytest.mark.parametrize("last,today", [("2027-03-13", "2027-04-10"),     # spring-forward 03-14 between
                                        ("2026-10-31", "2026-11-28")])    # fall-back 11-01 between
def test_dst_change_in_between_is_still_28_calendar_days(last, today):
    assert (date.fromisoformat(today) - date.fromisoformat(last)).days == 28
    assert mon.due_roles(_latest(last), today=date.fromisoformat(today)) == mon.ROLE_ORDER
    assert mon.due_roles(_latest(last), today=date.fromisoformat(today) - timedelta(days=1)) == ()


def test_a_future_dated_row_is_not_due_and_does_not_crash():
    latest = _latest(_ago(TODAY, -3))
    assert mon.due_roles(latest, today=TODAY) == ()
    line = mon.view(latest, today=TODAY, current={})[0]
    assert line.level == "ok"


@pytest.mark.parametrize("bad", ["not-a-date", None, "", 5])
def test_a_malformed_run_date_is_due_and_the_view_is_unknown(bad):
    row = dict(_vrow("2026-12-01"), run_date=bad)
    latest = {r: {"verdict_row": dict(row, role=r), "last_row": dict(row, role=r)}
              for r in mon.ROLE_ORDER}
    assert mon.due_roles(latest, today=TODAY) == mon.ROLE_ORDER
    assert {l.level for l in mon.view(latest, today=TODAY, current={})} == {"unknown"}


def test_an_unknown_verdict_or_a_finding_without_lines_is_unknown_never_ok():
    for kw in ({"verdict": "maybe"}, {"verdict": "finding", "findings": []}):
        row = _vrow("2026-12-20", **kw)
        latest = {r: {"verdict_row": dict(row, role=r), "last_row": dict(row, role=r)}
                  for r in mon.ROLE_ORDER}
        assert {l.level for l in mon.view(latest, today=TODAY, current={})} == {"unknown"}


def test_due_roles_and_view_when_the_table_could_not_be_read():
    assert mon.due_roles(None, today=TODAY) is None
    lines = mon.view(None, today=TODAY, current={})
    assert len(lines) == 1 and lines[0].level == "unknown"
    assert lines[0].text == ("Couldn't read the monthly check table (llm_role_monitor_runs), so a "
                             "change in the decision-role models is not checked here.")


def test_view_never_raises_on_junk():
    for junk in ("x", 5, [], {"score": 5}, {"score": {"verdict_row": 7, "last_row": 7}}):
        out = mon.view(junk, today=TODAY, current=None)
        assert out and all(isinstance(l, mon.RoleLine) for l in out)
    assert mon.view({}, today=TODAY, current=None)       # an empty dict: every role never run


def test_a_finding_line_has_the_wording_and_details():
    latest = _latest(_ago(TODAY, 3), verdict="finding")
    lines = {l.role: l for l in mon.view(latest, today=TODAY, current={})}
    t = lines["score"]
    assert t.level == "warn"
    assert t.text == (f"score (claude-x, effort low) · {_ago(TODAY, 3)}: FINDING. line one. "
                      "Nothing was switched; models change only in ⚙️ App Settings after a "
                      "passing eval. See Score drift vs VADER below for when it began.")
    assert t.details == ("line two.",)
    assert "Score drift" not in lines["filter"].text


def test_model_changed_since_the_check_is_info_not_warn():
    class _Cur:
        model, effort = "claude-new", "medium"
    latest = _latest(_ago(TODAY, 3), verdict="finding")
    lines = mon.view(latest, today=TODAY, current={r: _Cur() for r in mon.ROLE_ORDER})
    assert {l.level for l in lines} == {"info"}
    assert lines[0].text == (f"extract_trigger: last check {_ago(TODAY, 3)} was on claude-x "
                             "(effort low); the role now runs claude-new (effort medium). "
                             "The next monthly check covers it.")


def test_model_changed_with_a_later_couldnt_run_attempt_shows_the_failure():
    class _Cur:
        model, effort = "claude-new", "medium"
    last = _vrow(_ago(TODAY, 2), "couldnt_run")
    latest = _latest(_ago(TODAY, 3), last=last, verdict="finding")
    t = mon.view(latest, today=TODAY, current={r: _Cur() for r in mon.ROLE_ORDER})[0]
    assert t.level == "info"
    assert "couldn't run" in t.text and "no key" in t.text
    assert "The next monthly check covers it." in t.text
    assert "switched after its own eval" not in t.text


def test_unreadable_settings_give_no_current_settings_and_a_finding_stays_warn(monkeypatch):
    monkeypatch.setattr(mon, "settings_readable", lambda: False)
    assert mon.current_settings() == {}
    latest = _latest(_ago(TODAY, 3), verdict="finding")
    lines = mon.view(latest, today=TODAY, current=mon.current_settings())
    assert {l.level for l in lines} == {"warn"}
    assert all("FINDING" in l.text for l in lines)
    assert not any("the role now runs" in l.text for l in lines)


def test_current_settings_raising_internally_is_empty(monkeypatch):
    def boom():
        raise RuntimeError("x")
    monkeypatch.setattr(mon, "settings_readable", boom)
    assert mon.current_settings() == {}


def test_readable_settings_resolve_each_role(monkeypatch):
    monkeypatch.setattr(mon, "settings_readable", lambda: True)
    monkeypatch.setattr(mon, "current_setting", lambda role: f"S-{role}")
    assert mon.current_settings() == {r: f"S-{r}" for r in mon.ROLE_ORDER}


def test_a_stale_finding_keeps_the_word_finding_and_the_case_lines():
    latest = _latest(_ago(TODAY, STALE), verdict="finding")
    t = mon.view(latest, today=TODAY, current={})[0]
    assert t.level == "warn"
    assert t.text == (f"extract_trigger: last completed check {_ago(TODAY, STALE)}, {STALE} days "
                      f"ago (due every {EVERY}, flagged at {STALE}). FINDING. line one.")
    assert t.details == ("line two.",)


def test_a_stale_finding_with_no_lines_is_unknown():
    latest = _latest(_ago(TODAY, STALE), verdict="finding", findings=[])
    assert {l.level for l in mon.view(latest, today=TODAY, current={})} == {"unknown"}


def test_a_stale_row_carries_the_later_couldnt_run_suffix():
    last = _vrow(_ago(TODAY, 2), "couldnt_run")
    suffix = f" A later attempt on {_ago(TODAY, 2)} couldn't run: no key. It retries each Saturday."
    clean = mon.view(_latest(_ago(TODAY, STALE), last=last), today=TODAY, current={})[0]
    assert clean.level == "warn" and clean.text.endswith("a summary" + suffix)
    fnd = mon.view(_latest(_ago(TODAY, STALE), last=last, verdict="finding"),
                   today=TODAY, current={})[0]
    assert fnd.text.endswith("FINDING. line one." + suffix)


def test_same_model_and_effort_is_not_a_change():
    class _Cur:
        model, effort = "claude-x", "low"
    lines = mon.view(_latest(_ago(TODAY, 3)), today=TODAY, current={r: _Cur() for r in mon.ROLE_ORDER})
    assert {l.level for l in lines} == {"ok"}


def _fake_run(role, *, api_key, log):
    return _roleRun(role=role)


def test_run_due_skips_everything_when_the_table_could_not_be_read():
    logs = []
    for loader in (lambda: None, lambda: (_ for _ in ()).throw(RuntimeError("x"))):
        out = mon.run_due(_et(2026, 12, 26), api_key="k", load_latest=loader,
                          save=lambda r: pytest.fail("no save"), log=logs.append,
                          run=lambda *a, **k: pytest.fail("no run"))
        assert out is None
    assert logs == ["couldn't read llm_role_monitor_runs — skipped, nothing spent"] * 2


def test_run_due_nothing_due_logs_and_runs_nothing():
    logs = []
    out = mon.run_due(_et(2026, 12, 26), api_key="k", load_latest=lambda: _latest("2026-12-20"),
                      save=lambda r: pytest.fail("no save"), log=logs.append,
                      on_start=lambda d: pytest.fail("not started"),
                      run=lambda *a, **k: pytest.fail("no run"))
    assert out == [] and logs == ["not due"]


def test_run_due_uses_the_et_date_not_the_utc_date():
    # 03:00 UTC on 12-26 is 22:00 ET on 12-25: 27 days after 11-28, not 28
    now = datetime(2026, 12, 26, 3, 0, tzinfo=timezone.utc)
    out = mon.run_due(now, api_key="k", load_latest=lambda: _latest("2026-11-28"),
                      save=lambda r: True, log=lambda m: None,
                      run=lambda *a, **k: pytest.fail("not due in ET"))
    assert out == []


def test_run_due_runs_saves_and_logs_each_role(monkeypatch):
    monkeypatch.setenv("RAILWAY_GIT_COMMIT_SHA", "deadbeef")
    saved, logs, started = [], [], []
    out = mon.run_due(_et(2026, 12, 26), api_key="k", load_latest=lambda: _latest(),
                      save=lambda row: saved.append(row) or True, log=logs.append,
                      on_start=started.append, run=_fake_run)
    assert [r.role for r in out] == list(mon.ROLE_ORDER)
    assert started == [mon.ROLE_ORDER]
    assert [r["role"] for r in saved] == list(mon.ROLE_ORDER)
    assert {r["code_sha"] for r in saved} == {"deadbeef"}
    assert {r["ran_at"] for r in saved} == {_et(2026, 12, 26).isoformat()}
    assert logs == [f"{r}: clean — saved" for r in mon.ROLE_ORDER]


def test_run_due_a_failed_write_is_logged_with_the_greppable_phrase():
    logs = []
    mon.run_due(_et(2026, 12, 26), api_key="k", load_latest=lambda: _latest(),
                save=lambda row: False, log=logs.append, run=_fake_run)
    assert len(logs) == 3 and all("llm_role_monitor_runs: write FAILED" in l for l in logs)

    logs.clear()

    def boom(row):
        raise RuntimeError("db")
    out = mon.run_due(_et(2026, 12, 26), api_key="k", load_latest=lambda: _latest(),
                      save=boom, log=logs.append, run=_fake_run)
    assert len(out) == 3 and all("write FAILED" in l for l in logs)


def test_run_due_sets_saved_from_the_save_result():
    out = mon.run_due(_et(2026, 12, 26), api_key="k", load_latest=lambda: _latest(),
                      save=lambda row: True, log=lambda m: None, run=_fake_run)
    assert [r.saved for r in out] == [True, True, True]
    out = mon.run_due(_et(2026, 12, 26), api_key="k", load_latest=lambda: _latest(),
                      save=lambda row: False, log=lambda m: None, run=_fake_run)
    assert [r.saved for r in out] == [False, False, False]

    def boom(row):
        raise RuntimeError("db")
    out = mon.run_due(_et(2026, 12, 26), api_key="k", load_latest=lambda: _latest(),
                      save=boom, log=lambda m: None, run=_fake_run)
    assert [r.saved for r in out] == [False, False, False]


def test_run_due_saved_is_false_when_row_for_returns_none(monkeypatch):
    monkeypatch.setattr(mon, "row_for", lambda *a, **k: None)
    out = mon.run_due(_et(2026, 12, 26), api_key="k", load_latest=lambda: _latest(),
                      save=lambda row: pytest.fail("no row, no save"), log=lambda m: None,
                      run=_fake_run)
    assert [r.saved for r in out] == [False, False, False]


def test_email_items_carry_saved():
    assert mon.email_items([_roleRun()])[0]["saved"] is None
    assert mon.email_items([_roleRun(saved=False)])[0]["saved"] is False


def test_run_due_only_runs_the_due_roles():
    seen = []

    def run(role, **kw):
        seen.append(role)
        return _roleRun(role=role)
    latest = _latest(_ago(date(2026, 12, 26), 3))
    latest["score"] = {"verdict_row": None, "last_row": None}
    mon.run_due(_et(2026, 12, 26), api_key="k", load_latest=lambda: latest,
                save=lambda r: True, log=lambda m: None, run=run)
    assert seen == ["score"]


def test_run_due_an_exception_returns_the_runs_so_far():
    logs = []

    def run(role, **kw):
        if role == "score":
            raise RuntimeError("injected")
        return _roleRun(role=role)
    out = mon.run_due(_et(2026, 12, 26), api_key="k", load_latest=lambda: _latest(),
                      save=lambda r: True, log=logs.append, run=run)
    assert [r.role for r in out] == ["extract_trigger", "filter"]
    assert any("RuntimeError" in l for l in logs)


def test_run_due_records_calls_under_the_monitor_scope():
    def run(role, *, api_key, log):
        llm_usage.record(role, _res())
        return _roleRun(role=role)
    mon.run_due(_et(2026, 12, 26), api_key="k", load_latest=lambda: _latest(),
                save=lambda r: True, log=lambda m: None, run=run)
    assert llm_usage.snapshot_by_model() == {}
    scoped = llm_usage.snapshot_by_scope()[mon.USAGE_SCOPE]
    assert {k[0] for k in scoped} == set(mon.ROLE_ORDER)
    assert llm_usage.snapshot()["score"]["calls"] == 1      # the per-role tally still counts it


def test_has_finding_and_email_items():
    clean, finding = _roleRun("filter"), _roleRun("score", "finding", findings=("l1", "l2"))
    assert mon.has_finding([clean]) is False and mon.has_finding([clean, finding]) is True
    assert mon.has_finding([]) is False and mon.has_finding(None) is False
    items = mon.email_items([clean, finding])
    assert [i["role"] for i in items] == ["filter", "score"]
    assert items[1]["findings"] == ["l1", "l2"] and items[1]["verdict"] == "finding"


# ── the tally scope ─────────────────────────────────────────────────────────

def test_record_outside_a_scope_goes_to_by_model():
    llm_usage.record("score", _res())
    assert list(llm_usage.snapshot_by_model()) == [("score", "m-asked")]
    assert llm_usage.snapshot_by_scope() == {}


def test_record_inside_a_scope_incl_worker_threads_goes_to_the_scope_only():
    with llm_usage.scope("monitor"):
        llm_usage.record("score", _res())
        with ThreadPoolExecutor(max_workers=3) as ex:
            list(ex.map(lambda _i: llm_usage.record("filter", _res()), range(6)))
    assert llm_usage.snapshot_by_model() == {}
    scoped = llm_usage.snapshot_by_scope()["monitor"]
    assert scoped[("score", "m-asked")]["calls"] == 1
    assert scoped[("filter", "m-asked")]["calls"] == 6
    assert llm_usage.snapshot()["filter"]["calls"] == 6       # per-role tally counts everything
    llm_usage.record("score", _res())                         # back outside: production again
    assert llm_usage.snapshot_by_model()[("score", "m-asked")]["calls"] == 1


def test_scope_is_restored_after_an_exception_and_after_nesting():
    with pytest.raises(RuntimeError):
        with llm_usage.scope("a"):
            with llm_usage.scope("b"):
                llm_usage.record("score", _res())
            llm_usage.record("score", _res())
            raise RuntimeError("x")
    llm_usage.record("score", _res())
    assert set(llm_usage.snapshot_by_scope()) == {"a", "b"}
    assert llm_usage.snapshot_by_model()[("score", "m-asked")]["calls"] == 1


@pytest.mark.parametrize("bad", ["", None, 5, b"x"])
def test_scope_needs_a_non_empty_str(bad):
    with pytest.raises(ValueError):
        with llm_usage.scope(bad):
            pass


def test_reset_clears_the_scoped_tally_and_the_open_scope():
    cm = llm_usage.scope("monitor")
    cm.__enter__()
    llm_usage.record("score", _res())
    llm_usage.reset()
    assert llm_usage.snapshot_by_scope() == {}
    llm_usage.record("score", _res())
    assert list(llm_usage.snapshot_by_model()) == [("score", "m-asked")]
    cm.__exit__(None, None, None)
    llm_usage.reset()


def test_snapshot_by_scope_is_a_copy():
    with llm_usage.scope("monitor"):
        llm_usage.record("score", _res())
    snap = llm_usage.snapshot_by_scope()
    snap["monitor"][("score", "m-asked")]["calls"] = 99
    assert llm_usage.snapshot_by_scope()["monitor"][("score", "m-asked")]["calls"] == 1


# ── cron: _flush_llm_health ─────────────────────────────────────────────────

@pytest.fixture
def cr_mod():
    import cron_runner as cr
    return cr


def test_flush_writes_the_lane_and_the_monitor_lane(monkeypatch, cr_mod):
    llm_usage.record("fast", _res())
    with llm_usage.scope(mon.USAGE_SCOPE):
        llm_usage.record("score", _res())
    saved = []
    monkeypatch.setattr(cr_mod.db, "save_llm_role_health", lambda rows: saved.append(rows) or True)
    cr_mod._flush_llm_health("maintenance", _et(2026, 12, 26, 10, 14))
    rows = saved[0]
    assert {(r["lane"], r["role"]) for r in rows} == {("maintenance", "fast"),
                                                       ("maintenance-monitor", "score")}


def test_flush_with_only_scoped_calls_still_saves(monkeypatch, cr_mod, capsys):
    with llm_usage.scope(mon.USAGE_SCOPE):
        llm_usage.record("score", _res())
    monkeypatch.setattr(cr_mod.db, "save_llm_role_health", lambda rows: True)
    cr_mod._flush_llm_health("maintenance", _et(2026, 12, 26, 10, 14))
    assert "llm_role_health: 1 row(s) saved." in capsys.readouterr().out


# ── db: save / load ─────────────────────────────────────────────────────────

class _Resp:
    def __init__(self, data):
        self.data = data


class _MQ:
    def __init__(self, client):
        self.c = client
        self.ops = []

    def upsert(self, records, **kwargs):
        self.c.upserts.append((records, kwargs))
        if self.c.raises:
            raise RuntimeError("boom")
        return self

    def select(self, cols):
        self.ops.append(("select", cols))
        return self

    def eq(self, col, val):
        self.ops.append(("eq", col, val))
        return self

    def in_(self, col, vals):
        self.ops.append(("in_", col, tuple(vals)))
        return self

    def order(self, col, desc=False):
        self.ops.append(("order", col, desc))
        return self

    def limit(self, n):
        self.ops.append(("limit", n))
        return self

    def execute(self):
        if self.c.raises:
            raise RuntimeError("table missing")
        self.c.queries.append(self.ops)
        completed = any(o[0] == "in_" for o in self.ops)
        return _Resp(self.c.completed if completed else self.c.last)


class _MClient:
    def __init__(self, raises=False, completed=None, last=None):
        self.raises, self.completed, self.last = raises, completed, last
        self.upserts, self.queries = [], []

    def table(self, name):
        assert name == "llm_role_monitor_runs"
        return _MQ(self)


# tests/conftest.py stubs the loader for every test (so no maintenance test spends or reads);
# these tests exercise the real one, grabbed at import, before any fixture runs.
_REAL_LOAD = db.load_llm_role_monitor_latest_or_none


@pytest.fixture(autouse=True)
def _real_loader(monkeypatch, request):
    if request.node.name.startswith("test_load_"):
        monkeypatch.setattr(db, "load_llm_role_monitor_latest_or_none", _REAL_LOAD)


@pytest.fixture
def client(monkeypatch):
    c = _MClient()
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "is_readonly", lambda: False)
    monkeypatch.setattr(db, "_client", lambda: c)
    return c


def _good_row(verdict="clean", **kw):
    run = _roleRun(verdict=verdict,
                   findings=("a", "b") if verdict == "finding" else (),
                   reason="no key" if verdict == "couldnt_run" else None,
                   model=None if verdict == "couldnt_run" else "claude-x")
    row = mon.row_for(run, ran_at=_et(2026, 12, 26), code_sha="abc")
    row.update(kw)
    return row


def test_save_upserts_on_role_ran_at_ignoring_duplicates(client):
    assert db.save_llm_role_monitor_run(_good_row()) is True
    (records, kwargs), = client.upserts
    assert kwargs == {"on_conflict": "role,ran_at", "ignore_duplicates": True}
    r, = records
    assert r["role"] == "score" and r["verdict"] == "clean" and r["run_date"] == "2026-12-26"


@pytest.mark.parametrize("verdict", ["clean", "finding", "couldnt_run"])
def test_each_verdict_shape_is_accepted(client, verdict):
    assert db.save_llm_role_monitor_run(_good_row(verdict)) is True


def test_save_readonly_no_db_and_empty_never_call_the_client(monkeypatch, client):
    monkeypatch.setattr(db, "is_readonly", lambda: True)
    assert db.save_llm_role_monitor_run(_good_row()) is False
    monkeypatch.setattr(db, "is_readonly", lambda: False)
    monkeypatch.setattr(db, "has_db", lambda: False)
    assert db.save_llm_role_monitor_run(_good_row()) is False
    monkeypatch.setattr(db, "has_db", lambda: True)
    for empty in ({}, None, "x"):
        assert db.save_llm_role_monitor_run(empty) is False
    assert client.upserts == []


@pytest.mark.parametrize("patch", [
    {"role": "fast"}, {"role": None}, {"verdict": "maybe"}, {"verdict": None},
    {"ran_at": None}, {"run_date": ""}, {"finished_at": None}, {"summary": ""},
    {"verdict": "couldnt_run", "reason": None, "findings": []},     # couldnt_run needs a reason
    {"reason": "no key"},                                           # a reason only on couldnt_run
    {"verdict": "finding", "findings": []},                         # a finding needs lines
    {"findings": ["unexpected"]},                                   # lines only on a finding
    {"verdict": "finding", "findings": [1, 2]},                     # lines must be str
    {"verdict": "finding", "findings": "text"},
])
def test_save_drops_an_invalid_row_without_calling_the_client(client, patch):
    assert db.save_llm_role_monitor_run(_good_row(**patch)) is False
    assert client.upserts == []


def test_a_failed_save_returns_false_records_the_error_and_never_raises(monkeypatch):
    c, errs = _MClient(raises=True), []
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "is_readonly", lambda: False)
    monkeypatch.setattr(db, "_client", lambda: c)
    monkeypatch.setattr(db, "_record_db_error", lambda m: errs.append(m))
    assert db.save_llm_role_monitor_run(_good_row()) is False
    assert len(c.upserts) == 1 and errs and errs[0].startswith("llm_role_monitor_runs_write:")


def _fn(tree, name):
    return next(n for n in ast.walk(tree)
                if isinstance(n, ast.FunctionDef) and n.name == name)


def _attrs(fn):
    return {c.func.attr for c in ast.walk(fn)
            if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)}


def test_the_writer_has_no_plain_insert_and_the_reader_no_maybe_single():
    tree = shared_tree(_ROOT / "stock_analyzer" / "db.py")
    w = _attrs(_fn(tree, "save_llm_role_monitor_run"))
    assert "insert" not in w and "upsert" in w
    assert "maybe_single" not in _attrs(_fn(tree, "load_llm_role_monitor_latest_or_none"))


def test_load_reads_the_newest_completed_and_the_newest_any_row_per_role(monkeypatch):
    done = [{"id": 5, "role": "x", "verdict": "clean"}]
    last = [{"id": 9, "role": "x", "verdict": "couldnt_run"}]
    c = _MClient(completed=done, last=last)
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "_client", lambda: c)
    out = db.load_llm_role_monitor_latest_or_none(mon.ROLE_ORDER)
    assert set(out) == set(mon.ROLE_ORDER)
    assert all(v == {"verdict_row": done[0], "last_row": last[0]} for v in out.values())
    assert len(c.queries) == 2 * len(mon.ROLE_ORDER)
    for ops in c.queries:
        cols = next(o[1] for o in ops if o[0] == "select")
        assert "metrics" not in cols and "verdict" in cols and "findings" in cols
        assert ("order", "ran_at", True) in ops and ("order", "id", True) in ops
        assert ("limit", 1) in ops
    completed_q = [ops for ops in c.queries if any(o[0] == "in_" for o in ops)]
    assert len(completed_q) == len(mon.ROLE_ORDER)
    assert ("in_", "verdict", ("clean", "finding")) in completed_q[0]


def test_load_empty_table_is_a_dict_of_none_rows_not_none(monkeypatch):
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "_client", lambda: _MClient(completed=[], last=[]))
    out = db.load_llm_role_monitor_latest_or_none(mon.ROLE_ORDER)
    assert out == {r: {"verdict_row": None, "last_row": None} for r in mon.ROLE_ORDER}


def test_load_failure_no_db_and_a_non_list_response_are_none(monkeypatch):
    errs = []
    monkeypatch.setattr(db, "_record_db_error", lambda m: errs.append(m))
    monkeypatch.setattr(db, "has_db", lambda: False)
    assert db.load_llm_role_monitor_latest_or_none(mon.ROLE_ORDER) is None
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "_client", lambda: _MClient(raises=True))
    assert db.load_llm_role_monitor_latest_or_none(mon.ROLE_ORDER) is None
    assert errs and errs[0].startswith("llm_role_monitor_runs_read:")
    for bad in (None, {"id": 1}, "x"):
        monkeypatch.setattr(db, "_client", lambda b=bad: _MClient(completed=b, last=b))
        assert db.load_llm_role_monitor_latest_or_none(mon.ROLE_ORDER) is None


# ── the DDL, the inventory, the constants ───────────────────────────────────

def _ddl():
    return (_ROOT / "docs" / "sql" / "llm-role-monitor-runs.sql").read_text(encoding="utf-8")


def test_ddl_has_rls_the_service_role_policy_the_unique_key_and_matching_check_sets():
    ddl = _ddl()
    assert "ENABLE ROW LEVEL SECURITY" in ddl and "DISABLE ROW LEVEL SECURITY" not in ddl
    assert "FOR ALL TO service_role" in ddl
    assert "UNIQUE (role, ran_at)" in ddl
    roles = re.search(r"role IN \(([^)]*)\)", ddl).group(1)
    verdicts = re.search(r"verdict IN \(([^)]*)\)", ddl).group(1)
    as_set = lambda s: {x.strip().strip("'") for x in s.split(",")}  # noqa: E731
    assert as_set(roles) == set(mon.ROLE_ORDER) == set(db._LLM_MONITOR_ROLES)
    assert as_set(verdicts) == {mon.VERDICT_CLEAN, mon.VERDICT_FINDING, mon.VERDICT_COULDNT_RUN}
    assert as_set(verdicts) == set(db._LLM_MONITOR_VERDICTS)
    assert "maintenance-monitor" in (_ROOT / "docs" / "sql" / "llm-role-health.sql").read_text(
        encoding="utf-8")


def test_the_table_is_in_the_system_health_inventory_as_conditional():
    from stock_analyzer import system_health as sh
    st = [s for s in sh._INVENTORY if s.table == "llm_role_monitor_runs"]
    assert len(st) == 1 and st[0].unconditional is False and st[0].lane == "maintenance"
    assert st[0].cadence == "monthly"


def test_constant_coupling():
    assert 7 * math.ceil(C.LLM_MONITOR_EVERY_DAYS / 7) < C.LLM_MONITOR_STALE_DAYS
    assert C.LLM_MONITOR_SCORE_MAX_ROWS >= C.LLM_EVAL_SCORE_MIN_TICKER_DAYS
    assert C.LLM_MONITOR_FILTER_MAX_HEADLINES >= C.LLM_EVAL_FILTER_MIN_HEADLINES


# ── the email ───────────────────────────────────────────────────────────────

def test_the_email_escapes_findings_and_says_nothing_was_switched():
    from stock_analyzer.notify import render_llm_monitor_email
    items = [{"role": "score", "model": "m<b>", "effort": "low", "verdict": "finding",
              "summary": "sum & more", "findings": ["<script>alert(1)</script> moved", "l2"],
              "reason": None},
             {"role": "filter", "model": "m", "effort": None, "verdict": "clean",
              "summary": "s", "findings": [], "reason": None},
             {"role": "extract_trigger", "model": None, "effort": None,
              "verdict": "couldnt_run", "summary": "Couldn't run: <i>x</i>", "findings": [],
              "reason": "<i>no key</i>"}]
    subject, html = render_llm_monitor_email(items, built_at="2026-12-26T10:14:00-05:00")
    assert subject == "DRISHTA · Monthly AI check: 1 finding (score)"
    assert "<script>" not in html and "&lt;script&gt;alert(1)&lt;/script&gt; moved" in html
    assert "m<b>" not in html and "&lt;i&gt;no key&lt;/i&gt;" in html
    assert "Nothing was switched" in html and "Monthly decision-role check" in html
    assert "filter: clean" in html and "extract_trigger: " in html


def test_the_email_says_a_clean_companion_role_found_no_change():
    from stock_analyzer.notify import render_llm_monitor_email
    items = [{"role": "score", "model": "m", "effort": None, "verdict": "finding",
              "summary": "s", "findings": ["x"], "reason": None},
             {"role": "filter", "model": "m", "effort": None, "verdict": "clean",
              "summary": "s", "findings": [], "reason": None}]
    _subj, html = render_llm_monitor_email(items, "2026-12-26T10:14:00-05:00")
    assert "filter: clean (no change found)" in html


def test_the_email_says_when_a_finding_could_not_be_saved():
    from stock_analyzer.notify import render_llm_monitor_email
    sentence = ("This result could not be saved, so System Trust won't show it; see the "
                "cron-maintenance log.")
    base = {"role": "score", "model": "m", "effort": None, "verdict": "finding",
            "summary": "s", "findings": ["x"], "reason": None}
    assert sentence in render_llm_monitor_email([dict(base, saved=False)], "2026-12-26")[1]
    assert sentence not in render_llm_monitor_email([dict(base, saved=True)], "2026-12-26")[1]
    assert sentence not in render_llm_monitor_email([dict(base)], "2026-12-26")[1]


def test_the_email_subject_pluralises():
    from stock_analyzer.notify import render_llm_monitor_email
    two = [{"role": r, "model": "m", "effort": None, "verdict": "finding", "summary": "s",
            "findings": ["x"], "reason": None} for r in ("score", "filter")]
    assert render_llm_monitor_email(two, "2026-12-26T10:14:00-05:00")[0] == (
        "DRISHTA · Monthly AI check: 2 findings (score, filter)")


# ── cron: the sub-job and its isolation from the lane ───────────────────────

def _sub_env(monkeypatch, cr, *, key="k"):
    logs, sent, reads = [], [], []
    if key:
        monkeypatch.setenv("ANTHROPIC_API_KEY", key)
    else:
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(cr, "_log", logs.append)
    monkeypatch.setattr(cr, "_send_email",
                        lambda label, s, h: sent.append((label, s, h)) or True)
    monkeypatch.setattr(cr.db, "load_llm_role_monitor_latest_or_none",
                        lambda roles=None: reads.append(roles) or _latest())
    return logs, sent, reads


def test_the_subjob_never_raises_and_logs_uncaught(monkeypatch, cr_mod):
    logs, sent, _reads = _sub_env(monkeypatch, cr_mod)

    def boom(*a, **k):
        raise RuntimeError("run_due exploded")
    monkeypatch.setattr(mon, "run_due", boom)
    cr_mod._run_llm_monitor_subjob(_et(2026, 12, 26))
    assert any("maintenance/llm_monitor: UNCAUGHT — RuntimeError" in l for l in logs)
    assert sent == []


def test_no_key_is_inert_with_no_db_read(monkeypatch, cr_mod):
    logs, sent, reads = _sub_env(monkeypatch, cr_mod, key=None)
    monkeypatch.setattr(mon, "run_due", lambda *a, **k: pytest.fail("must not run"))
    monkeypatch.setattr(cr_mod.llm, "resolve_anthropic_key", lambda *a, **k: "")
    cr_mod._run_llm_monitor_subjob(_et(2026, 12, 26))
    assert reads == [] and sent == []
    assert any("INERT — no ANTHROPIC_API_KEY set; nothing checked." in l for l in logs)


def test_a_clean_run_sends_no_email_and_a_finding_sends_exactly_one(monkeypatch, cr_mod):
    logs, sent, _reads = _sub_env(monkeypatch, cr_mod)
    monkeypatch.setattr(mon, "run_due", lambda *a, **k: [_roleRun("filter")])
    cr_mod._run_llm_monitor_subjob(_et(2026, 12, 26))
    assert sent == []
    monkeypatch.setattr(mon, "run_due", lambda *a, **k: None)
    cr_mod._run_llm_monitor_subjob(_et(2026, 12, 26))
    assert sent == []
    monkeypatch.setattr(mon, "run_due", lambda *a, **k: [
        _roleRun("filter"), _roleRun("score", "finding", findings=("a", "b"))])
    cr_mod._run_llm_monitor_subjob(_et(2026, 12, 26))
    (label, subject, html), = sent
    assert label == "llm_monitor" and subject.startswith("DRISHTA · Monthly AI check: 1 finding")


def test_the_subjob_hands_run_due_the_real_loader_and_saver(monkeypatch, cr_mod):
    logs, sent, reads = _sub_env(monkeypatch, cr_mod)
    saved, started = [], []
    monkeypatch.setattr(cr_mod.db, "save_llm_role_monitor_run",
                        lambda row: saved.append(row) or True)

    def spy(now_et, *, api_key, load_latest, save, log, on_start=None, run=None):
        assert api_key == "k"
        load_latest()
        started.append(save({"role": "score"}))
        log("hello")
        on_start(mon.ROLE_ORDER)
        return []
    monkeypatch.setattr(mon, "run_due", spy)
    cr_mod._run_llm_monitor_subjob(_et(2026, 12, 26))
    assert reads == [mon.ROLE_ORDER] and saved == [{"role": "score"}] and started == [True]
    assert any(l == "maintenance/llm_monitor: hello" for l in logs)


def _drive_maintenance(monkeypatch, cr, *, backfill_raises):
    """Run the real `_run_maintenance` with the heavy sub-jobs stubbed (the same stubs as
    tests/test_ticker_liveness.py::_setup_maintenance_lane). Returns the event order."""
    import pandas as pd
    import scripts.backfill_analyst_prices as bap
    import scripts.backfill_vol_predictions as bvp
    import stock_analyzer.reference_shelf as rs
    import stock_analyzer.ticker_liveness as tl
    order = []
    monkeypatch.setattr(tl, "sweep", lambda **_kw: {"status": "ok", "health_pct": 100.0,
                                                    "dead": [], "suspects_n": 0, "roster_n": 230})
    monkeypatch.setattr(rs, "shelf_status", lambda **_kw: [])
    monkeypatch.setattr(cr, "render_liveness_email", lambda **_kw: ("s", "<html/>"))
    monkeypatch.setattr(cr, "_send_email", lambda label, s, h: order.append(("email", label)) or True)
    monkeypatch.setattr(cr, "_record_heartbeat", lambda *a, **k: None)
    monkeypatch.setattr(cr, "_notify_failure", lambda mode, d: order.append(("notify", d)) or None)
    monkeypatch.setattr(cr, "_log", lambda m: None)
    monkeypatch.setattr(cr.db, "has_db", lambda: True)
    monkeypatch.setattr(cr.db, "load_holdings_or_none", lambda: pd.DataFrame({"Ticker": ["AAPL"]}))

    def _analyst(*_a, **_kw):
        if backfill_raises:
            raise RuntimeError("analyst boom")
        return {"updated": 0, "skipped_count": 0, "pending": 1, "offline": False, "rows": 0,
                "tickers": 0, "skipped": [], "already_done": []}
    monkeypatch.setattr(bap, "run_backfill", _analyst)
    monkeypatch.setattr(bvp, "run_backfill", lambda *a, **k: {
        "rows": 0, "tickers": 0, "skipped": [], "already_done": []})
    return order


def test_a_raising_check_leaves_a_clean_lane_at_rc_0_with_no_failure_detail(monkeypatch, cr_mod):
    order = _drive_maintenance(monkeypatch, cr_mod, backfill_raises=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setattr(cr_mod.db, "load_llm_role_monitor_latest_or_none",
                        lambda roles=None: _latest())

    def boom(*a, **k):
        order.append("④")
        raise RuntimeError("check exploded")
    monkeypatch.setattr(mon, "run_due", boom)
    assert cr_mod._run_maintenance(_et(2026, 12, 26), True) == 0
    assert cr_mod._LAST_LANE_FAILURE_DETAIL is None
    assert "④" in order and not [e for e in order if isinstance(e, tuple) and e[0] == "notify"]


def test_a_failed_subjob_and_a_finding_keep_rc_1_and_the_alert_goes_out_before_the_check(
        monkeypatch, cr_mod):
    order = _drive_maintenance(monkeypatch, cr_mod, backfill_raises=True)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setattr(cr_mod.db, "load_llm_role_monitor_latest_or_none",
                        lambda roles=None: _latest())

    def run_due(*a, **k):
        order.append("④")
        return [_roleRun("score", "finding", findings=("a", "b"))]
    monkeypatch.setattr(mon, "run_due", run_due)
    assert cr_mod._run_maintenance(_et(2026, 12, 26), True) == 1
    assert cr_mod._LAST_LANE_FAILURE_DETAIL and "analyst boom" in cr_mod._LAST_LANE_FAILURE_DETAIL
    notify_at = next(i for i, e in enumerate(order) if isinstance(e, tuple) and e[0] == "notify")
    check_at = order.index("④")
    email_at = order.index(("email", "llm_monitor"))
    assert notify_at < check_at < email_at


# ── AST: both ends of the wiring ────────────────────────────────────────────

def _calls_named(node, name):
    out = []
    for c in ast.walk(node):
        if isinstance(c, ast.Call):
            f = c.func
            fn = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else None)
            if fn == name:
                out.append(c)
    return out


def _top_fn(tree, name):
    return next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)


def test_run_maintenance_ends_with_the_check_then_return_rc_after_the_failure_block():
    fn = _top_fn(shared_tree(_ROOT / "cron_runner.py"), "_run_maintenance")
    a, b, c = fn.body[-3], fn.body[-2], fn.body[-1]
    assert isinstance(a, ast.If) and isinstance(a.test, ast.Name) and a.test.id == "failures"
    assert (isinstance(b, ast.Expr) and isinstance(b.value, ast.Call)
            and isinstance(b.value.func, ast.Name) and b.value.func.id == "_run_llm_monitor_subjob"
            and [x.id for x in b.value.args] == ["now_et"])
    assert isinstance(c, ast.Return) and isinstance(c.value, ast.Name) and c.value.id == "rc"
    assert _calls_named(a, "_notify_failure")


def test_the_subjob_is_one_try_that_touches_nothing_of_the_lane_outcome():
    fn = _top_fn(shared_tree(_ROOT / "cron_runner.py"), "_run_llm_monitor_subjob")
    body = [n for n in fn.body
            if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
    assert len(body) == 1 and isinstance(body[0], ast.Try)
    names = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
    assert not names & {"rc", "failures", "_LAST_LANE_FAILURE_DETAIL", "_notify_failure",
                        "_record_heartbeat"}
    assert not [n for n in ast.walk(fn) if isinstance(n, (ast.Global, ast.Nonlocal, ast.Raise))]
    for name in ("run_due", "load_llm_role_monitor_latest_or_none", "save_llm_role_monitor_run",
                 "render_llm_monitor_email"):
        assert _calls_named(fn, name), name


def test_app_py_is_the_consumer_end():
    tree = shared_tree(_ROOT / "app.py")
    views = [c for c in _calls_named(tree, "view")
             if isinstance(c.func, ast.Attribute) and isinstance(c.func.value, ast.Name)
             and c.func.value.id == "_llm_eval_monitor"]
    assert views and any(_calls_named(a, "load_llm_role_monitor_latest_or_none")
                         for c in views for a in c.args)
    for name in ("heading", "explainer", "current_settings"):
        assert any(isinstance(c.func, ast.Attribute) and isinstance(c.func.value, ast.Name)
                   and c.func.value.id == "_llm_eval_monitor"
                   for c in _calls_named(tree, name)), name
    attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert not attrs & {"run_due", "run_role", "row_for", "eval_role"}
    assert not [c for c in _calls_named(tree, "scope")
                if isinstance(c.func, ast.Attribute) and isinstance(c.func.value, ast.Name)
                and c.func.value.id == "_llm_usage"]


def test_app_py_compares_no_constant_for_the_monthly_check():
    src = (_ROOT / "app.py").read_text(encoding="utf-8")
    assert "LLM_MONITOR_" not in src


# ── invariants: the check never writes eval rows, never imports a calendar ──

def _module_tree():
    return shared_tree(_ROOT / "stock_analyzer" / "llm_eval_monitor.py")


def _strings(node):
    return [n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def test_the_monitor_never_writes_eval_rows():
    tree = _module_tree()
    idents = ({n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
              | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
              | {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
              | {a.arg for n in ast.walk(tree) if isinstance(n, ast.arguments)
                 for a in n.args + n.kwonlyargs})
    assert "save_llm_role_eval" not in idents
    assert not [i for i in idents if i.startswith(("save_", "insert_", "upsert_", "write_"))]
    assert not [s for s in _strings(tree) if "llm_role_evals" in s]
    sub = _top_fn(shared_tree(_ROOT / "cron_runner.py"), "_run_llm_monitor_subjob")
    assert not [s for s in _strings(sub) if "llm_role_evals" in s]
    assert "save_llm_role_eval" not in {n.attr for n in ast.walk(sub) if isinstance(n, ast.Attribute)}


def test_the_monitor_imports_no_market_calendar():
    tree = _module_tree()
    imported = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            imported |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            imported |= {f"{n.module}.{a.name}" for a in n.names}
    assert not [i for i in imported if re.search(r"calendar|holiday", i, re.I)]
    assert "stock_analyzer.data" not in imported
    names = ({n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
             | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)})
    assert not [i for i in names if re.search(r"holiday|is_trading_day|market_status", i, re.I)]


def test_user_guide_numbers_match_the_constants():
    # The User Guide clause is a plain literal: pin 28 / 0.5 / 35 to the constants.
    from pathlib import Path as _P
    app_src = (_P(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8")
    every = C.LLM_MONITOR_EVERY_DAYS
    drift = C.LLM_MONITOR_SCORE_MAX_DRIFT_PTS
    stale = C.LLM_MONITOR_STALE_DAYS
    assert f"every {every} days the Saturday maintenance run re-runs each role's current model" in app_src
    assert f"news scores moving more than {drift:g} composite points on average" in app_src
    assert f"amber when no check has completed for {stale} days" in app_src

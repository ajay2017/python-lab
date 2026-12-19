"""Batch LLM-1 commit A2 (docs/plans/llm-model-routing.md section 18.1): the code
defaults moved to the 5.5 models (2026-12-19). Unlike ``test_llm_code_default_setting``
(value-independent, monkeypatched), these tests pin the REAL values, so a later
edit of ``llm.CODE_DEFAULTS`` / ``CODE_DEFAULT_EFFORTS`` has to be deliberate."""
import json
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pytest

from stock_analyzer import ai_models_settings as ams
from stock_analyzer import constants as C
from stock_analyzer import debate_agent as da
from stock_analyzer import llm, reference_data, sentiment_cache
from stock_analyzer import llm_decision_settings as lds
from stock_analyzer import llm_settings

H45 = llm.HAIKU_4_5
H55 = "claude-haiku-5-5"
S55 = "claude-sonnet-5-5"
RS = llm.RoleSetting
NOW = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
TODAY = "2026-12-19"
MSG = [{"role": "user", "content": "hi"}]

# What production runs (owner SQL 2026-12-19): the code default must equal it, so a
# missing / unreadable / reset App Settings row changes nothing.
PRODUCTION_PAIRS = {
    "fast": (H55, None),
    "deep": (S55, None),
    "extract": (S55, None),
    "score": (H55, "low"),             # eval #12
    "extract_trigger": (H55, "medium"),  # eval #14
    "filter": (H45, None),             # no saved entry; evals #15 / #16 failed
    "extract_strong": ("claude-opus-4-8", None),   # code-only until the D2-1 check
}


# ---- the table ----------------------------------------------------------------
def test_code_defaults_never_fall_back_to_a_4x_model_except_filter_and_extract_strong():
    four_x = {r for r, m in llm.CODE_DEFAULTS.items()
              if llm.profile_for(m) in (llm.PROFILE_LEGACY, llm.PROFILE_OPUS_4X)}
    assert four_x == {llm.ROLE_FILTER, llm.ROLE_EXTRACT_STRONG}, (
        "owner rule (plan llm-model-routing.md section 18): a code default never "
        "falls back to a 4.x model except filter (until an eval passes) and "
        "extract_strong (until the D2-1 broker-import check)")


def test_every_role_has_a_default_and_nothing_else():
    assert set(llm.CODE_DEFAULTS) == set(llm.ROLES)


@pytest.mark.parametrize("role,pair", sorted(PRODUCTION_PAIRS.items()))
def test_code_default_pair_equals_what_production_runs(role, pair):
    d = llm.code_default_setting(role)
    assert (d.model, d.effort) == pair
    assert d.capabilities is None


def test_legacy_and_opus_4x_defaults_carry_no_effort():
    for role, model in llm.CODE_DEFAULTS.items():
        if llm.profile_for(model) in (llm.PROFILE_LEGACY, llm.PROFILE_OPUS_4X):
            assert llm.code_default_setting(role).effort is None, role


def _entry(role):
    d = llm.code_default_setting(role)
    e = {"model": d.model, "effort": d.effort, "capabilities": None, "checked_at": None}
    if role == llm.ROLE_SCORE:
        e["effective_from"] = "2026-11-10"
    return e


@pytest.mark.parametrize("role", sorted(llm.EDITABLE_ROLES))
def test_editable_role_defaults_pass_the_app_settings_validator(role):
    assert llm_settings.validate_role_entry(role, _entry(role)) == []


@pytest.mark.parametrize("role", sorted(llm.DECISION_ROLES))
def test_decision_role_defaults_validate_with_no_eval_id(role):
    # at_default: the code-default pair itself needs no eval behind it
    assert lds.validate_role_entry(role, _entry(role)) == []


@pytest.mark.parametrize("role", ["fast", "deep", "extract", "score", "extract_trigger"])
def test_fallback_request_equals_the_saved_row_request(role):
    """The modern defaults send the same request from the code default as from a
    saved row holding the same pair (no behaviour change on a fallback)."""
    pair = PRODUCTION_PAIRS[role]

    class _F:
        def __init__(self):
            self.requests = []

        def __call__(self, **kw):
            outer = self

            class _M:
                @staticmethod
                def create(**req):
                    outer.requests.append(req)
                    return NS(content=[NS(type="text", text="ok")], stop_reason="end_turn",
                              usage=NS(input_tokens=1, output_tokens=1))
            return NS(messages=_M, beta=NS(messages=_M))

    def req(setting):
        f = _F()
        r = llm.complete(role, api_key="k", messages=MSG, max_tokens=50,
                         client_factory=f, setting=setting)
        assert r.ok, r.error
        return f.requests[0]

    fallback = req({})
    assert fallback == req({role: RS(pair[0], pair[1], None)})
    assert fallback["model"] == pair[0]
    assert "temperature" not in fallback
    assert fallback["output_config"] == {"effort": pair[1] or "low"}


# ---- no re-score on a fallback ------------------------------------------------
def test_unreadable_decision_row_resolves_the_score_pair_production_wrote(monkeypatch):
    monkeypatch.setattr(lds, "_default_loader", lambda: ("unreadable", None))
    lds.invalidate()
    try:
        e = sentiment_cache.resolve_score_entry(TODAY)
    finally:
        lds.invalidate()
    assert (e.model, e.effort) == (H55, "low")
    # rows the cron already stored under the live entry still match: no re-score
    assert sentiment_cache.row_matches({"model": H55, "effort": "low"}, e)
    # a NULL-model row is Haiku 4.5 with no effort: it was never a match since 11-02
    assert not sentiment_cache.row_matches({"model": None, "effort": None}, e)
    assert not sentiment_cache.row_matches({"model": H45, "effort": None}, e)


def test_provider_raising_resolves_the_same_pair(monkeypatch):
    def boom(score_date=None):
        raise RuntimeError("x")
    monkeypatch.setattr(lds, "current_setting", boom)
    e = sentiment_cache.resolve_score_entry(TODAY)
    assert (e.model, e.effort) == (H55, "low")


# ---- Save / Reset surfaces ----------------------------------------------------
def _test_ok(entry):
    return {"key": ams.candidate_key(entry), "ok": True, "fell_back": False,
            "model_source": "setting", "format_ok": True, "site": "x",
            "served_model": entry["model"], "error": None}


def test_saving_the_score_default_pair_with_no_stored_entry_is_already_the_default():
    cand = {"model": H55, "effort": "low", "capabilities": None, "checked_at": None}
    ok, why = ams.can_save_decision("score", cand, _test_ok(cand), None, None, NOW)
    assert (ok, why) == (False, f"{H55} (effort low) is already the code default for score")


def test_saving_the_extract_trigger_default_pair_is_already_the_default():
    cand = {"model": H55, "effort": "medium", "capabilities": None, "checked_at": None}
    ok, why = ams.can_save_decision("extract_trigger", cand, _test_ok(cand), None, None, NOW)
    assert not ok and "is already the code default for extract_trigger" in why


def test_the_same_score_model_at_another_effort_is_not_the_default():
    cand = {"model": H55, "effort": "medium", "capabilities": None, "checked_at": None}
    ok, why = ams.can_save_decision("score", cand, _test_ok(cand), None, None, NOW)
    assert not ok and "already the code default" not in why   # refused for want of an eval


# ---- debate with no App Settings row -------------------------------------------
def test_debate_with_no_app_settings_row_runs_every_call_on_haiku_5_5(monkeypatch):
    monkeypatch.delenv("DRISHTA_LLM_MODEL_FAST", raising=False)
    monkeypatch.delenv("DRISHTA_LLM_MODEL_EXTRACT", raising=False)
    monkeypatch.setattr(llm_settings, "current_setting", lambda: None)
    calls = []

    class _Reply:
        ok = True
        text = json.dumps({"verdict": "contested", "key_dispute": "x",
                           "bull_case_score": 50, "bear_case_score": 50, "grounded": True})

    def _fake(role, **kw):
        calls.append({"role": role, **kw})
        return _Reply()

    monkeypatch.setattr(llm, "complete", _fake)
    da.run_debate({"ticker": "AAPL"}, "entry", api_key="fake-key")
    assert len(calls) == 5
    assert [c["role"] for c in calls] == ["fast"] * 4 + ["extract"]
    for c in calls:
        assert c["model"] == "claude-haiku-5-5"


# ---- the drift-total constant is coupled to the score default -----------------
def test_score_shift_constant_is_coupled_to_the_score_default():
    assert (llm.CODE_DEFAULTS[llm.ROLE_SCORE],
            llm.CODE_DEFAULT_EFFORTS.get(llm.ROLE_SCORE)) == ("claude-haiku-5-5", "low"), (
        "re-measure constants.LLM_SCORE_CODE_DEFAULT_SHIFT_PTS when the score code "
        "default moves")
    assert C.LLM_SCORE_CODE_DEFAULT_SHIFT_PTS == 0.0453, (
        "re-measure constants.LLM_SCORE_CODE_DEFAULT_SHIFT_PTS when the score code "
        "default moves")


# ---- the first cron `llm:` line after deploy ----------------------------------
def _row(payload):
    norm = lds.canonicalize(payload)
    return {"payload": norm,
            "payload_hash": reference_data.payload_hash_for(lds.TABLE_NAME, norm),
            "as_of": "2026-11-01", "updated_by": "t"}


def test_resolution_summary_with_the_live_shaped_entries(monkeypatch):
    caps = {"efforts": ["low", "medium", "high", "xhigh", "max"], "max_tokens": 128000,
            "thinking_types": ["adaptive"], "max_input_tokens": 1000000,
            "structured_outputs": True}
    payload = {"version": 1, "roles": {
        "score": {"model": H55, "prior": None, "effort": "low", "eval_id": 12,
                  "capabilities": caps, "checked_at": "2026-11-01T17:26:42.591561-05:00",
                  "effective_from": "2026-11-02", "criteria_version": 2,
                  "cumulative_before": 0, "cumulative_shift_pts": 0.0453},
        "extract_trigger": {"model": H55, "effort": "medium", "eval_id": 14,
                            "capabilities": caps,
                            "checked_at": "2026-11-03T20:22:20.872773-05:00",
                            "criteria_version": 2},
    }}
    assert lds.validate_payload(payload) == []   # the live shape is valid under the code
    monkeypatch.setattr(lds, "_default_loader", lambda: ("ok", _row(payload)))
    lds.invalidate()
    try:
        out = lds.resolution_summary()
    finally:
        lds.invalidate()
    assert ("score=claude-haiku-5-5 (setting, from 2026-11-02, "
            "prior claude-haiku-4-5-20251001)") in out
    assert f"filter={H45} (code)" in out
    assert "extract_trigger=claude-haiku-5-5 (setting)" in out

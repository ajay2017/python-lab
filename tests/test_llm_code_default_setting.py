"""Batch LLM-1 commit A1 (docs/plans/llm-model-routing.md section 18.1): the code
default carries an effort (``llm.CODE_DEFAULT_EFFORTS`` / ``code_default_setting``),
so the code default is a (model, effort) pair everywhere it is a fallback.

A1 moves no model, so these tests are value-independent: they monkeypatch
``llm.CODE_DEFAULTS`` / ``llm.CODE_DEFAULT_EFFORTS`` to the shape the later move
will have, and prove each fallback site reads the pair."""
import importlib.util
import types
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from stock_analyzer import ai_models_settings as ams
from stock_analyzer import ai_models_view as view
from stock_analyzer import constants as C
from stock_analyzer import llm, reference_data, sentiment_cache
from stock_analyzer import llm_decision_settings as lds

ROOT = Path(__file__).resolve().parent.parent
H45 = llm.HAIKU_4_5
H55 = "claude-haiku-5-5"
S55 = "claude-sonnet-5-5"
RS = llm.RoleSetting
MSG = [{"role": "user", "content": "hi"}]
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
TODAY = "2026-11-20"

# the shape the later move will give the table
NEW_DEFAULTS = {"score": H55, "extract_trigger": H55, "fast": H55}
NEW_EFFORTS = {"score": "low", "extract_trigger": "medium"}


def _patch_defaults(monkeypatch, defaults=None, efforts=None):
    monkeypatch.setattr(llm, "CODE_DEFAULTS", types.MappingProxyType(
        {**llm.CODE_DEFAULTS, **(NEW_DEFAULTS if defaults is None else defaults)}))
    monkeypatch.setattr(llm, "CODE_DEFAULT_EFFORTS", types.MappingProxyType(
        dict(NEW_EFFORTS if efforts is None else efforts)))


class _Factory:
    """A fake ``anthropic.Anthropic``: records every request, answers one text."""

    def __init__(self):
        self.requests = []

    def __call__(self, **kw):
        outer = self

        class _Msgs:
            @staticmethod
            def create(**req):
                outer.requests.append(req)
                return NS(content=[NS(type="text", text="ok")], stop_reason="end_turn",
                          usage=NS(input_tokens=1, output_tokens=1))

        return NS(messages=_Msgs, beta=NS(messages=_Msgs))


def _request(role, **kw):
    f = _Factory()
    r = llm.complete(role, api_key="k", messages=MSG, max_tokens=50,
                     client_factory=f, **kw)
    assert r.ok, r.error
    return f.requests[0]


# ---- code_default_setting -----------------------------------------------------
@pytest.mark.parametrize("role", sorted(llm.ROLES))
def test_code_default_setting_is_the_model_and_its_effort(role):
    d = llm.code_default_setting(role)
    assert d == RS(llm.CODE_DEFAULTS[role], llm.CODE_DEFAULT_EFFORTS.get(role), None)


@pytest.mark.parametrize("role", sorted(llm.ROLES))
def test_code_default_setting_carries_a_patched_effort(monkeypatch, role):
    monkeypatch.setattr(llm, "CODE_DEFAULT_EFFORTS", types.MappingProxyType({role: "medium"}))
    assert llm.code_default_setting(role).effort == "medium"
    assert llm.code_default_setting(role).capabilities is None


def test_code_default_setting_unknown_role_raises():
    with pytest.raises(ValueError):
        llm.code_default_setting("nope")


def test_default_efforts_only_name_roles_and_never_a_non_effort_profile():
    for role, effort in llm.CODE_DEFAULT_EFFORTS.items():
        assert role in llm.ROLES
        assert effort in llm.ALLOWED_EFFORTS
        # legacy / opus-4x requests never carry an effort field
        assert llm.profile_for(llm.CODE_DEFAULTS[role]) in (
            llm.PROFILE_KNOWN_MODERN, llm.PROFILE_GENERIC)


# ---- the request on the code-default path ------------------------------------
@pytest.mark.parametrize("role,pair", [
    ("score", (H55, "low")), ("extract_trigger", (H55, "medium")), ("fast", (H55, None))])
def test_fallback_request_equals_the_saved_row_request(monkeypatch, role, pair):
    _patch_defaults(monkeypatch)
    fallback = _request(role, setting={})
    saved = _request(role, setting={role: RS(pair[0], pair[1], None)})
    assert fallback == saved
    assert fallback["output_config"] == {"effort": pair[1] or "low"}


def test_complete_without_a_setting_sends_the_code_default_effort(monkeypatch):
    _patch_defaults(monkeypatch)
    # no decision row (the autouse stub reads "no_row"): the code default's effort
    assert _request("extract_trigger")["output_config"] == {"effort": "medium"}
    assert _request("score")["output_config"] == {"effort": "low"}


def test_explicit_decision_model_equal_to_the_default_uses_its_effort(monkeypatch):
    _patch_defaults(monkeypatch)
    req = _request("extract_trigger", model=H55, setting={})
    assert req["output_config"] == {"effort": "medium"}
    # a saved entry for the same model still wins
    req = _request("extract_trigger", model=H55,
                   setting={"extract_trigger": RS(H55, "high", None)})
    assert req["output_config"] == {"effort": "high"}


def test_code_source_for_an_editable_role_uses_the_default_effort(monkeypatch):
    _patch_defaults(monkeypatch, defaults={"deep": S55}, efforts={"deep": "high"})
    assert _request("deep", setting={})["output_config"] == {"effort": "high"}
    # env and an explicit model stay effort None
    monkeypatch.setenv("DRISHTA_LLM_MODEL_DEEP", S55)
    assert _request("deep", setting={})["output_config"] == {"effort": "low"}
    monkeypatch.delenv("DRISHTA_LLM_MODEL_DEEP")
    assert _request("deep", model=S55, setting={})["output_config"] == {"effort": "low"}


# ---- sentiment_cache ----------------------------------------------------------
def test_resolve_score_entry_unreadable_row_is_the_code_default_pair(monkeypatch):
    _patch_defaults(monkeypatch)

    def boom(score_date=None):
        raise RuntimeError("x")
    monkeypatch.setattr(lds, "current_setting", boom)
    e = sentiment_cache.resolve_score_entry(TODAY)
    assert e == RS(H55, "low", None)
    assert sentiment_cache.row_matches({"model": H55, "effort": "low"}, e)
    # a NULL-model row is Haiku 4.5 with no effort: not a match, so it re-scores
    assert not sentiment_cache.row_matches({"model": None, "effort": None}, e)
    assert not sentiment_cache.row_matches({"model": H55, "effort": None}, e)


def test_legacy_cache_model_does_not_follow_the_default(monkeypatch):
    _patch_defaults(monkeypatch)
    assert sentiment_cache.LEGACY_CACHE_MODEL == H45


# ---- llm_decision_settings: the None prior ------------------------------------
def _score_entry(**kw):
    e = {"model": S55, "effort": "low", "capabilities": None, "checked_at": None,
         "eval_id": 7, "criteria_version": 2, "effective_from": "2026-11-02",
         "prior": None, "cumulative_shift_pts": 0.0453, "cumulative_before": 0.0}
    e.update(kw)
    return e


def _row(payload):
    norm = lds.canonicalize(payload)
    return {"payload": norm,
            "payload_hash": reference_data.payload_hash_for(lds.TABLE_NAME, norm),
            "as_of": "2026-11-01", "updated_by": "t"}


def test_none_prior_reads_as_the_legacy_model_even_when_the_default_moved(monkeypatch):
    _patch_defaults(monkeypatch)
    e = _score_entry(effective_from="2026-11-10", prior=None)
    assert lds.score_entry_for(e, "2026-11-09") == RS(H45, None, None)
    assert lds.score_entry_for(e, "2026-11-10").model == S55   # the entry itself
    assert lds.score_entry_for(e, "2026-11-11").model == S55
    # a non-dict prior is the same as a missing one
    assert lds.score_entry_for(_score_entry(effective_from="2026-11-10", prior="x"),
                               "2026-11-09") == RS(H45, None, None)


def test_resolution_summary_prints_the_legacy_prior_for_a_none_prior(monkeypatch):
    _patch_defaults(monkeypatch)
    payload = {"version": 1, "roles": {"score": _score_entry()}}
    monkeypatch.setattr(lds, "_default_loader", lambda: ("ok", _row(payload)))
    lds.invalidate()
    out = lds.resolution_summary()
    assert f"prior {H45}" in out and f"prior {H55}" not in out
    assert f"score={S55} (setting, from 2026-11-02" in out


# ---- score_cumulative_for / reset_role ----------------------------------------
def test_score_cumulative_for_no_entry_is_the_constant(monkeypatch):
    monkeypatch.setattr(C, "LLM_SCORE_CODE_DEFAULT_SHIFT_PTS", 0.31)
    assert lds.score_cumulative_for(None, "2026-11-20") == 0.31
    assert lds.score_cumulative_for("junk", "2026-11-20") == 0.31
    # an entry is unaffected by it
    assert lds.score_cumulative_for(_score_entry(), "2026-11-20") == 0.0453


def test_reset_score_with_a_live_entry_writes_the_default_pair_and_constant(monkeypatch):
    _patch_defaults(monkeypatch)
    monkeypatch.setattr(C, "LLM_SCORE_CODE_DEFAULT_SHIFT_PTS", 0.31)
    cur = _score_entry()
    out = lds.reset_role({"version": 1, "roles": {"score": cur}}, "score", NOW)
    e = out["roles"]["score"]
    assert (e["model"], e["effort"]) == (H55, "low")
    assert e["prior"] == {"model": S55, "effort": "low", "capabilities": None}
    assert e["cumulative_before"] == 0.0453      # what resolves today
    assert e["cumulative_shift_pts"] == 0.31     # the code default's own total
    assert e["effective_from"] == "2026-11-21"
    assert lds.validate_payload(out) == []


def test_reset_score_with_a_none_prior_entry_pending_keeps_the_legacy_prior(monkeypatch):
    _patch_defaults(monkeypatch)
    pending = _score_entry(effective_from="2026-11-25", prior=None, cumulative_before=0.2)
    out = lds.reset_role({"version": 1, "roles": {"score": pending}}, "score", NOW)
    e = out["roles"]["score"]
    assert e["prior"] == {"model": H45, "effort": None, "capabilities": None}
    assert e["cumulative_before"] == 0.2


def test_reset_score_without_a_current_entry_writes_the_default_prior(monkeypatch):
    _patch_defaults(monkeypatch)
    monkeypatch.setattr(C, "LLM_SCORE_CODE_DEFAULT_SHIFT_PTS", 0.31)
    out = lds.reset_role({"version": 1, "roles": {}}, "score", NOW)
    e = out["roles"]["score"]
    assert e["prior"] == {"model": H55, "effort": "low", "capabilities": None}
    assert e["cumulative_before"] == 0.31 and e["cumulative_shift_pts"] == 0.31
    assert (e["model"], e["effort"]) == (H55, "low")
    assert lds.validate_payload(out) == []


# ---- validate_role_entry: at_default is a pair --------------------------------
def _entry(model, effort, **kw):
    e = {"model": model, "effort": effort, "capabilities": None, "checked_at": None}
    e.update(kw)
    return e


def test_score_at_default_pair_needs_no_eval(monkeypatch):
    _patch_defaults(monkeypatch)
    ok = _entry(H55, "low", effective_from="2026-11-10")
    assert lds.validate_role_entry("score", ok) == []
    bad = lds.validate_role_entry("score", _entry(H55, "high", effective_from="2026-11-10"))
    assert any("eval_id is required" in m and f"{H55} / low" in m for m in bad)
    assert lds.validate_role_entry("score", _entry(
        H55, "high", effective_from="2026-11-10", eval_id=3, criteria_version=2)) == []
    # the default model with no effort is NOT the default pair either
    assert lds.validate_role_entry("score", _entry(H55, None, effective_from="2026-11-10"))


def test_extract_trigger_at_default_pair_needs_no_eval(monkeypatch):
    _patch_defaults(monkeypatch)
    assert lds.validate_role_entry("extract_trigger", _entry(H55, "medium")) == []
    assert lds.validate_role_entry("extract_trigger", _entry(H55, "high"))
    assert lds.validate_role_entry("extract_trigger", _entry(H55, "low"))


def test_filter_on_another_model_needs_an_eval(monkeypatch):
    _patch_defaults(monkeypatch)       # filter stays on Haiku 4.5, no effort
    assert lds.validate_role_entry("filter", _entry(H55, None))
    assert lds.validate_role_entry("filter", _entry(H45, "low"))
    assert lds.validate_role_entry("filter", _entry(H45, None)) == []


# ---- ai_models_settings --------------------------------------------------------
def _snapshot(entries):
    return lds.Snapshot(lds.STATE_OK, entries, (), "2026-11-01", "owner")


def test_can_reset_decision_compares_the_pair(monkeypatch):
    _patch_defaults(monkeypatch)
    same = _score_entry(model=H55, effort="low", eval_id=None, criteria_version=None,
                        effective_from="2026-11-10")
    ok, why = ams.can_reset_decision("score", _snapshot({"score": same}), NOW)
    assert not ok and "code default" in why
    other_effort = dict(same, effort="high", eval_id=7, criteria_version=2)
    assert ams.can_reset_decision("score", _snapshot({"score": other_effort}), NOW)[0]
    # still pending: offered even at the default pair
    pending = dict(same, effective_from="2026-11-25")
    assert ams.can_reset_decision("score", _snapshot({"score": pending}), NOW)[0]


def test_stored_pair_and_resolved_today_pair_fall_back_to_the_default_pair(monkeypatch):
    _patch_defaults(monkeypatch)
    assert ams._stored_pair("score", None) == (H55, "low")
    assert ams._stored_pair("extract_trigger", None) == (H55, "medium")
    assert ams._stored_pair("filter", None) == (llm.CODE_DEFAULTS["filter"], None)
    assert ams._resolved_today_pair("score", None, TODAY) == (H55, "low")
    # a malformed entry resolves to the default pair
    assert ams._resolved_today_pair("score", {"effective_from": 1}, TODAY) == (H55, "low")


def test_build_decision_entry_prior_is_never_none(monkeypatch):
    _patch_defaults(monkeypatch)
    entry = {"model": S55, "effort": "low", "capabilities": None, "checked_at": None}
    ev = {"id": 7, "criteria_version": C.LLM_EVAL_CRITERIA_VERSION,
          "metrics": {"mean_shift_net": 0.2}}
    out = ams.build_decision_entry("score", entry, ev, None, NOW)
    assert out["prior"] == {"model": H55, "effort": "low", "capabilities": None}
    legacy = _score_entry(effective_from="2026-11-25", prior=None)
    out = ams.build_decision_entry("score", entry, ev, legacy, NOW)
    assert out["prior"] == {"model": H45, "effort": None, "capabilities": None}


def test_decision_role_view_default_comes_from_the_default_pair(monkeypatch):
    _patch_defaults(monkeypatch)
    empty = lds.build_snapshot(lds.STATE_NO_ROW, None)
    v = ams.decision_role_view("extract_trigger", empty, NOW)
    assert (v["model"], v["effort"], v["source"]) == (H55, "medium", llm.SOURCE_CODE)
    v = ams.decision_role_view("filter", empty, NOW)
    assert (v["model"], v["effort"]) == (llm.CODE_DEFAULTS["filter"], None)


def test_decision_role_view_none_prior_line_names_the_legacy_model(monkeypatch):
    _patch_defaults(monkeypatch)
    snap = _snapshot({"score": _score_entry()})
    v = ams.decision_role_view("score", snap, NOW)
    assert v["prior_line"] == f"Prior model: {H45} (the code default when it was saved)"


# ---- ai_models_view grey note --------------------------------------------------
def test_grey_note_only_when_the_pair_differs(monkeypatch):
    _patch_defaults(monkeypatch)
    same = _entry(H55, "low", eval_id=None, criteria_version=None)
    _, _, grey = view._decision_extras("score", dict(same, effective_from="2026-11-10"),
                                       TODAY)
    assert grey == []
    diff = _entry(H55, "high", eval_id=7, criteria_version=2)
    _, _, grey = view._decision_extras("score", dict(diff, effective_from="2026-11-10"),
                                       TODAY)
    assert grey == [f"score: Saved model {H55} / high differs from the code-default "
                    f"fallback {H55} / low"]
    # default pair without an effort: no " / " suffix on either side
    _, _, grey = view._decision_extras("filter", _entry(H55, None, eval_id=7,
                                                        criteria_version=2), TODAY)
    assert grey == [f"filter: Saved model {H55} differs from the code-default "
                    f"fallback {llm.CODE_DEFAULTS['filter']}"]
    # a pending switch gets no note
    _, _, grey = view._decision_extras("score", dict(diff, effective_from="2026-12-01"),
                                       TODAY)
    assert grey == []


# ---- scripts/llm_role_eval.py --------------------------------------------------
def test_eval_script_current_setting_falls_back_to_the_default_pair(monkeypatch):
    _patch_defaults(monkeypatch)
    spec = importlib.util.spec_from_file_location(
        "llm_role_eval_script_a1", ROOT / "scripts" / "llm_role_eval.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    monkeypatch.setattr(lds, "current_setting", lambda *a, **k: {})
    monkeypatch.setattr(llm, "resolved_setting", lambda role: None)
    assert script._current_setting("score") == RS(H55, "low", None)
    assert script._current_setting("extract_trigger") == RS(H55, "medium", None)
    assert script._current_setting("filter") == RS(llm.CODE_DEFAULTS["filter"], None, None)

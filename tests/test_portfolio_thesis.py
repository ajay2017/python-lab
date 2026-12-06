"""Tests for stock_analyzer/portfolio_thesis.py — the weekly "State of the
Portfolio" standing thesis (see docs/plans/state-of-portfolio-standing-thesis.md).

Locked invariants under test:
  - §5.8 no-point-forecast: claims/prose carry only portfolio-scoped enums/
    counts, never a per-ticker price/return/target field.
  - "AI narrates, never originates": no LLM import anywhere in the module.
  - Offline discipline: compose_thesis(None/falsy, ...) -> None; each claim
    degrades to "unavailable" independently on its OWN missing source.
  - Grading is a stability ledger, never a right/wrong score: grade_prior
    returns None with no prior; otherwise per-claim held/shifted/not_comparable
    only (never a single aggregate pass/fail).
  - Never raises on malformed/wrong-type input.
"""
from datetime import date

import pytest

from stock_analyzer import portfolio_thesis as pth
from stock_analyzer import home_risk_synthesis as hrs
from stock_analyzer.constants import (
    COMPOSITE_BUY,
    PORTFOLIO_THESIS_BASELINE_LOOKBACK_DAYS,
    SECTOR_CEILING,
    SINGLE_NAME_CEILING,
)

pytestmark = pytest.mark.fast

TODAY = date(2026, 8, 6)  # a Thursday — ISO week 32 of 2026


def _full_bundle(**overrides):
    bundle = {
        "rag_label": "Monitor",
        "div_label": "Moderate",
        "structural_new_clusters": [],
        # Commit 1 of 3 (correlation_claim_verified) — default to a VERIFIED
        # reading (every held ticker priced, a comfortably-above-floor
        # sample) so every pre-existing fixture in this file still exercises
        # a real "diversified"/"elevated"/"concentrated_cluster" verdict
        # rather than universally degrading to "unavailable".
        "corr_unchecked": [],
        "corr_coverage": {"n_obs": 125},
        "holdings_scores": [70, 80, 40, 55, 90, 30, 60, 68],
        "grow_today": {"new_picks": [], "add_positions": [], "overflow_picks": []},
    }
    bundle.update(overrides)
    return bundle


def _gt(**buckets):
    """A grow_today dict with every posture-relevant bucket present (empty by default)."""
    g = {"new_picks": [], "add_positions": [], "overflow_picks": []}
    g.update(buckets)
    return g


def _full_acct_gate(**overrides):
    g = {"max_name_wt": 10.0, "max_sector_wt": 20.0}
    g.update(overrides)
    return g


# ── PORTFOLIO_THESIS_BASELINE_LOOKBACK_DAYS sanity (constant exists, locked value) ──

def test_baseline_lookback_constant_is_14_days():
    assert PORTFOLIO_THESIS_BASELINE_LOOKBACK_DAYS == 14


# ── No-LLM invariant — enforced by import-absence ───────────────────────────

def test_module_source_has_no_llm_client_import():
    """AST-based check (not a bare substring match — the module's own docstring
    legitimately *mentions* "anthropic" in prose explaining the invariant, so
    a naive `"anthropic" not in src` would false-fail on its own documentation).
    Walks the actual import statements only. Also robust to sys.modules-based
    checks giving a false negative because some OTHER module in the same test
    session already imported anthropic/openai."""
    import ast
    import inspect

    src = inspect.getsource(pth)
    tree = ast.parse(src)
    imported_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_names.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_names.add(node.module.split(".")[0])
    assert "anthropic" not in imported_names
    assert "openai" not in imported_names


def test_module_import_does_not_pull_in_anthropic():
    """Belt-and-suspenders: importing this module alone must not require the
    anthropic package to be installed (it has zero LLM dependency)."""
    import subprocess
    import sys
    from pathlib import Path
    # A fresh interpreter, not an in-process reload: under xdist another test on the same
    # worker may already have imported `anthropic` (via stock_analyzer.llm), which made the
    # old `"anthropic" not in sys.modules` check fail by test order alone.
    code = ("import sys, stock_analyzer.portfolio_thesis; "
            "sys.exit(1 if 'anthropic' in sys.modules else 0)")
    res = subprocess.run([sys.executable, "-c", code],
                         cwd=str(Path(__file__).resolve().parents[1]),
                         capture_output=True, timeout=120)
    assert res.returncode == 0, res.stderr.decode("utf-8", "replace")[-2000:]


# ── compose_thesis offline discipline ───────────────────────────────────────

def test_compose_thesis_none_bundle_returns_none():
    assert pth.compose_thesis(None, _full_acct_gate(), {}, today=TODAY) is None


def test_compose_thesis_falsy_empty_dict_bundle_returns_none():
    assert pth.compose_thesis({}, _full_acct_gate(), {}, today=TODAY) is None


def test_compose_thesis_wrong_type_bundle_returns_none_not_raise():
    for bad in ["not a dict", 123, [1, 2, 3], object()]:
        assert pth.compose_thesis(bad, _full_acct_gate(), {}, today=TODAY) is None


def test_compose_thesis_valid_bundle_returns_full_shape():
    out = pth.compose_thesis(_full_bundle(), _full_acct_gate(), {}, today=TODAY)
    assert out is not None
    assert out["v"] == 4
    assert out["thesis_date"] == TODAY.isoformat()
    assert set(pth.CLAIM_KEYS) <= set(out["claims"].keys())
    assert isinstance(out["prose"], str) and out["prose"]
    iso_year, iso_week, _ = TODAY.isocalendar()
    assert out["iso_year"] == iso_year
    assert out["iso_week"] == iso_week


# ── Per-claim independence — one missing source degrades ONLY its own claim ──

def test_concentration_unavailable_when_acct_gate_none_others_still_resolve():
    out = pth.compose_thesis(_full_bundle(), None, {}, today=TODAY)
    assert out["claims"]["concentration"] == "unavailable"
    assert out["claims"]["risk_posture"] == "Monitor"
    assert out["claims"]["correlation_structure"] != "unavailable"
    assert out["claims"]["action_posture"] != "unavailable"
    assert isinstance(out["claims"]["holdings_health"], dict)


def test_risk_posture_unavailable_when_rag_label_missing_others_still_resolve():
    out = pth.compose_thesis(
        _full_bundle(rag_label=None), _full_acct_gate(), {}, today=TODAY,
    )
    assert out["claims"]["risk_posture"] == "unavailable"
    assert out["claims"]["concentration"] != "unavailable"


def test_risk_posture_unavailable_on_unrecognized_label():
    out = pth.compose_thesis(
        _full_bundle(rag_label="Something Else"), _full_acct_gate(), {}, today=TODAY,
    )
    assert out["claims"]["risk_posture"] == "unavailable"


def test_risk_posture_unavailable_when_fed_the_real_incomplete_banner_label():
    """2026-10-10 — classify_risk_banner's new 4th state
    (RISK_BANNER_INCOMPLETE_LABEL, "Check Incomplete") is not one of
    pth._VALID_RAG_LABELS ({"All Clear", "Monitor", "Action Required"}), so
    _classify_risk_posture falls through to "unavailable" -- correct, but
    only by accident (the label was never added to _VALID_RAG_LABELS on
    purpose). Feeds the REAL classify_risk_banner output through rather than
    a hardcoded string, so a future rename of the label constant fails this
    test instead of silently breaking the fallthrough it relies on.

    Do NOT add the incomplete label to _VALID_RAG_LABELS to "properly"
    support it -- "unavailable" is the correct, intended claim for an
    unverified correlation reading; this test exists to PIN the accident,
    not to invite fixing it.
    """
    real_label, _ = hrs.classify_risk_banner(
        0, 0, 50.0, corr_unchecked=[], corr_coverage={"n_obs": 0},
    )
    assert real_label == hrs.RISK_BANNER_INCOMPLETE_LABEL
    out = pth.compose_thesis(
        _full_bundle(rag_label=real_label), _full_acct_gate(), {}, today=TODAY,
    )
    assert out["claims"]["risk_posture"] == "unavailable"


def test_risk_posture_unavailable_when_fed_the_real_withheld_record_label():
    """2026-10-10, chunk 2 of the F-290..F-294 sequence's record-side close
    — `home_risk_synthesis.risk_banner_record_label` (NOT `classify_risk_
    banner`) is what `app.py` now feeds into `bundle["rag_label"]`. A
    Monitor-tier result driven ONLY by an unverified div_score (no alerts at
    all) must come back `None` from the record function and degrade to
    "unavailable" here -- never persist "Monitor" as a real claim just
    because that string happens to pass `_VALID_RAG_LABELS`.

    Anti-vacuous positive control, same inputs minus the thin sample: the
    SCREEN label for these same alert counts/score is genuinely "Monitor"
    (proving the inputs really do escalate), and a VERIFIED version of the
    same record call persists "Monitor" for real -- isolating verification
    status, not the escalation itself, as what triggers withholding.
    """
    _n_danger, _n_warning, _score = 0, 1, 99.0
    _unverified = {"corr_unchecked": [], "corr_coverage": {"n_obs": 0}}
    _verified   = {"corr_unchecked": [], "corr_coverage": {"n_obs": 125}}

    screen_label, _ = hrs.classify_risk_banner(
        _n_danger, _n_warning, _score, **_unverified,
    )
    assert screen_label == "Monitor"

    record_label = hrs.risk_banner_record_label(
        _n_danger, _n_warning, _score, **_unverified,
    )
    assert record_label is None

    out = pth.compose_thesis(
        _full_bundle(rag_label=record_label), _full_acct_gate(), {}, today=TODAY,
    )
    assert out["claims"]["risk_posture"] == "unavailable"

    # Positive control: the SAME inputs, verified, persist "Monitor" for real.
    record_label_verified = hrs.risk_banner_record_label(
        _n_danger, _n_warning, _score, **_verified,
    )
    assert record_label_verified == "Monitor"
    out_verified = pth.compose_thesis(
        _full_bundle(rag_label=record_label_verified), _full_acct_gate(), {}, today=TODAY,
    )
    assert out_verified["claims"]["risk_posture"] == "Monitor"


def test_correlation_unavailable_when_div_label_missing():
    out = pth.compose_thesis(
        _full_bundle(div_label=None), _full_acct_gate(), {}, today=TODAY,
    )
    assert out["claims"]["correlation_structure"] == "unavailable"
    assert out["claims"]["risk_posture"] != "unavailable"


def test_holdings_health_unavailable_when_scores_missing():
    out = pth.compose_thesis(
        _full_bundle(holdings_scores=None), _full_acct_gate(), {}, today=TODAY,
    )
    assert out["claims"]["holdings_health"] == "unavailable"
    assert out["claims"]["risk_posture"] != "unavailable"


def test_holdings_health_unavailable_when_scores_empty_list():
    out = pth.compose_thesis(
        _full_bundle(holdings_scores=[]), _full_acct_gate(), {}, today=TODAY,
    )
    assert out["claims"]["holdings_health"] == "unavailable"


def test_action_posture_unavailable_when_grow_today_missing():
    out = pth.compose_thesis(
        _full_bundle(grow_today=None), _full_acct_gate(), {}, today=TODAY,
    )
    assert out["claims"]["action_posture"] == "unavailable"
    assert out["claims"]["risk_posture"] != "unavailable"


def test_action_posture_unavailable_when_reduce_calls_none():
    out = pth.compose_thesis(_full_bundle(), _full_acct_gate(), None, today=TODAY)
    assert out["claims"]["action_posture"] == "unavailable"
    assert out["claims"]["risk_posture"] != "unavailable"


# ── Claim classification correctness ────────────────────────────────────────

def test_concentration_within_when_below_both_ceilings():
    out = pth.compose_thesis(
        _full_bundle(), {"max_name_wt": 5.0, "max_sector_wt": 10.0}, {}, today=TODAY,
    )
    assert out["claims"]["concentration"] == "within"


def test_concentration_single_name_elevated_at_ceiling_boundary():
    out = pth.compose_thesis(
        _full_bundle(),
        {"max_name_wt": SINGLE_NAME_CEILING, "max_sector_wt": 5.0},
        {}, today=TODAY,
    )
    assert out["claims"]["concentration"] == "single_name_elevated"


def test_concentration_sector_elevated_at_ceiling_boundary():
    out = pth.compose_thesis(
        _full_bundle(),
        {"max_name_wt": 5.0, "max_sector_wt": SECTOR_CEILING},
        {}, today=TODAY,
    )
    assert out["claims"]["concentration"] == "sector_elevated"


def test_correlation_diversified_for_well_diversified_label():
    out = pth.compose_thesis(
        _full_bundle(div_label="Well Diversified"), _full_acct_gate(), {}, today=TODAY,
    )
    assert out["claims"]["correlation_structure"] == "diversified"


def test_correlation_elevated_for_moderate_or_high_correlation_risk():
    for label in ("Moderate", "High Correlation Risk"):
        out = pth.compose_thesis(
            _full_bundle(div_label=label), _full_acct_gate(), {}, today=TODAY,
        )
        assert out["claims"]["correlation_structure"] == "elevated"


def test_correlation_concentrated_cluster_overrides_when_new_cluster_formed():
    out = pth.compose_thesis(
        _full_bundle(div_label="Well Diversified", structural_new_clusters=[{"tickers": ["A", "B"]}]),
        _full_acct_gate(), {}, today=TODAY,
    )
    assert out["claims"]["correlation_structure"] == "concentrated_cluster"


def test_correlation_unavailable_when_structural_clusters_none_even_with_valid_div_label():
    # Surface-proprioception F-260 finding #5: structural_new_clusters=None means
    # the cluster scan was offline this session -- must NOT fall through to a
    # div_label-only "diversified" verdict just because div_label is valid.
    # This is the only claim that gets persisted into a durable weekly ledger,
    # so a fabricated "diversified" here would poison next week's grading baseline.
    out = pth.compose_thesis(
        _full_bundle(div_label="Well Diversified", structural_new_clusters=None),
        _full_acct_gate(), {}, today=TODAY,
    )
    assert out["claims"]["correlation_structure"] == "unavailable"


def test_correlation_unavailable_when_structural_clusters_wrong_type():
    for bad in ["not a list", 42, {}]:
        out = pth.compose_thesis(
            _full_bundle(div_label="Moderate", structural_new_clusters=bad),
            _full_acct_gate(), {}, today=TODAY,
        )
        assert out["claims"]["correlation_structure"] == "unavailable"


# ── correlation_claim_verified gate (Commit 1 of 3) — "screens disclose, ───
# ── records withhold": a correlation claim is only ever persisted from a ───
# ── matrix that covered every holding. Each pair below varies exactly ONE ──
# ── input and asserts the control's ACTUAL value, not merely that the two ──
# ── differ. ──────────────────────────────────────────────────────────────

def test_correlation_unavailable_when_partner_unpriced_t1_diversified_control():
    control = pth.compose_thesis(
        _full_bundle(div_label="Well Diversified"), _full_acct_gate(), {}, today=TODAY,
    )
    assert control["claims"]["correlation_structure"] == "diversified"

    treatment = pth.compose_thesis(
        _full_bundle(div_label="Well Diversified", corr_unchecked=["CCC"]),
        _full_acct_gate(), {}, today=TODAY,
    )
    assert treatment["claims"]["correlation_structure"] == "unavailable"


def test_correlation_unavailable_when_partner_unpriced_t2_elevated_control():
    control = pth.compose_thesis(
        _full_bundle(div_label="Moderate"), _full_acct_gate(), {}, today=TODAY,
    )
    assert control["claims"]["correlation_structure"] == "elevated"

    treatment = pth.compose_thesis(
        _full_bundle(div_label="Moderate", corr_unchecked=["CCC"]),
        _full_acct_gate(), {}, today=TODAY,
    )
    assert treatment["claims"]["correlation_structure"] == "unavailable"


def test_correlation_t3_strict_ordering_unverified_wins_over_new_cluster():
    """Owner-ratified strict ordering: on a partial-coverage day the claim is
    "unavailable" even when a new cluster WAS detected -- never
    "concentrated_cluster". Control (full coverage, same new cluster) still
    correctly reports the cluster, pinning that the ordering check -- not
    some other difference -- is what flips the verdict."""
    bundle_kwargs = dict(
        div_label="Well Diversified",
        structural_new_clusters=[{"tickers": ["A", "B"]}],
    )
    control = pth.compose_thesis(
        _full_bundle(**bundle_kwargs, corr_unchecked=[]),
        _full_acct_gate(), {}, today=TODAY,
    )
    assert control["claims"]["correlation_structure"] == "concentrated_cluster"

    treatment = pth.compose_thesis(
        _full_bundle(**bundle_kwargs, corr_unchecked=["CCC"]),
        _full_acct_gate(), {}, today=TODAY,
    )
    assert treatment["claims"]["correlation_structure"] == "unavailable"


def test_correlation_t4_missing_corr_unchecked_or_coverage_key_is_unavailable():
    full = _full_bundle(div_label="Well Diversified")

    missing_unchecked = dict(full)
    del missing_unchecked["corr_unchecked"]
    out = pth.compose_thesis(missing_unchecked, _full_acct_gate(), {}, today=TODAY)
    assert out["claims"]["correlation_structure"] == "unavailable"

    missing_coverage = dict(full)
    del missing_coverage["corr_coverage"]
    out = pth.compose_thesis(missing_coverage, _full_acct_gate(), {}, today=TODAY)
    assert out["claims"]["correlation_structure"] == "unavailable"


def test_correlation_t5_n_obs_boundary():
    from stock_analyzer.portfolio import CORR_MIN_OBS_TRUSTED

    at_floor = pth.compose_thesis(
        _full_bundle(div_label="Well Diversified", corr_coverage={"n_obs": CORR_MIN_OBS_TRUSTED}),
        _full_acct_gate(), {}, today=TODAY,
    )
    assert at_floor["claims"]["correlation_structure"] == "diversified"

    below_floor = pth.compose_thesis(
        _full_bundle(div_label="Well Diversified", corr_coverage={"n_obs": CORR_MIN_OBS_TRUSTED - 1}),
        _full_acct_gate(), {}, today=TODAY,
    )
    assert below_floor["claims"]["correlation_structure"] == "unavailable"


def test_correlation_t6_other_four_claims_unaffected_by_coverage_gate():
    control = pth.compose_thesis(
        _full_bundle(grow_today=_gt(new_picks=[{"ticker": "AAA"}])),
        _full_acct_gate(), {"AAA": {"reason": "trim"}}, today=TODAY,
    )
    treatment = pth.compose_thesis(
        _full_bundle(grow_today=_gt(new_picks=[{"ticker": "AAA"}]), corr_unchecked=["CCC"]),
        _full_acct_gate(), {"AAA": {"reason": "trim"}}, today=TODAY,
    )
    for key in ("risk_posture", "concentration", "holdings_health", "action_posture"):
        assert control["claims"][key] == treatment["claims"][key]
        assert control["claims"][key] != "unavailable"
    # Only the correlation claim itself moved.
    assert control["claims"]["correlation_structure"] != "unavailable"
    assert treatment["claims"]["correlation_structure"] == "unavailable"


def test_correlation_t7_compose_thesis_schema_version_is_4():
    out = pth.compose_thesis(_full_bundle(), _full_acct_gate(), {}, today=TODAY)
    assert out["v"] == 4


def test_correlation_t8_grade_prior_not_comparable_vs_held():
    prior = pth.compose_thesis(
        _full_bundle(div_label="Well Diversified"), _full_acct_gate(), {}, today=TODAY,
    )
    assert prior["claims"]["correlation_structure"] == "diversified"

    this_week_partial = pth.compose_thesis(
        _full_bundle(div_label="Well Diversified", corr_unchecked=["CCC"]),
        _full_acct_gate(), {}, today=TODAY,
    )
    ledger = pth.grade_prior(this_week_partial, prior)
    assert ledger["correlation_structure"]["status"] == "not_comparable"

    this_week_control = pth.compose_thesis(
        _full_bundle(div_label="Well Diversified"), _full_acct_gate(), {}, today=TODAY,
    )
    ledger_control = pth.grade_prior(this_week_control, prior)
    assert ledger_control["correlation_structure"]["status"] == "held"


def test_correlation_t9_prose_reflects_unavailable_not_diversified():
    out = pth.compose_thesis(
        _full_bundle(div_label="Well Diversified", corr_unchecked=["CCC"]),
        _full_acct_gate(), {}, today=TODAY,
    )
    assert "Correlation structure is unavailable this week." in out["prose"]
    assert "Correlation structure is diversified." not in out["prose"]


def test_holdings_health_counts_are_correct():
    scores = [COMPOSITE_BUY, COMPOSITE_BUY - 1, COMPOSITE_BUY + 10, 10]
    out = pth.compose_thesis(
        _full_bundle(holdings_scores=scores), _full_acct_gate(), {}, today=TODAY,
    )
    health = out["claims"]["holdings_health"]
    assert health == {"n_buy_plus": 2, "n_below": 2, "n_total": 4}


def test_action_posture_de_risking_when_reduce_calls_present():
    out = pth.compose_thesis(
        _full_bundle(grow_today=_gt(new_picks=[{"ticker": "AAA"}])),
        _full_acct_gate(), {"AAA": {"reason": "trim"}}, today=TODAY,
    )
    assert out["claims"]["action_posture"] == "de_risking"


def test_action_posture_deploying_only_from_gated_grow_today_buckets_no_reduce():
    # Reversed from `..._deploying_when_buy_candidates_present_no_reduce`: the
    # retired scanner list no longer drives "deploying"; Grow Today's gated
    # new_picks / add_positions do.
    scanner_only = pth.compose_thesis(
        _full_bundle(buy_candidates=[{"ticker": "AAA"}], grow_today=_gt()),
        _full_acct_gate(), {}, today=TODAY,
    )
    assert scanner_only["claims"]["action_posture"] == "holding"
    picks = pth.compose_thesis(
        _full_bundle(buy_candidates=[{"ticker": "AAA"}],
                     grow_today=_gt(new_picks=[{"ticker": "AAA"}])),
        _full_acct_gate(), {}, today=TODAY,
    )
    assert picks["claims"]["action_posture"] == "deploying"
    adds = pth.compose_thesis(
        _full_bundle(grow_today=_gt(add_positions=[{"ticker": "AAA"}])),
        _full_acct_gate(), {}, today=TODAY,
    )
    assert adds["claims"]["action_posture"] == "deploying"


def test_action_posture_overflow_only_is_not_deploying():
    out = pth.compose_thesis(
        _full_bundle(grow_today=_gt(overflow_picks=[{"ticker": "AAA"}])),
        _full_acct_gate(), {}, today=TODAY,
    )
    assert out["claims"]["action_posture"] == "holding"


def test_action_posture_unavailable_when_grow_today_buckets_missing_or_malformed():
    for gt in ({}, {"new_picks": []}, {"add_positions": []},
               {"new_picks": None, "add_positions": []}):
        out = pth.compose_thesis(
            _full_bundle(grow_today=gt), _full_acct_gate(), {}, today=TODAY,
        )
        assert out["claims"]["action_posture"] == "unavailable"


def test_grade_prior_action_posture_not_comparable_across_v3_to_v4_only():
    this_week = pth.compose_thesis(
        _full_bundle(grow_today=_gt(new_picks=[{"ticker": "AAA"}])),
        _full_acct_gate(), {}, today=TODAY,
    )
    assert this_week["v"] == 4
    prior_v3 = {"v": 3, "claims": dict(this_week["claims"])}
    ledger = pth.grade_prior(this_week, prior_v3)
    assert ledger["action_posture"]["status"] == "not_comparable"
    for key in ("risk_posture", "concentration", "correlation_structure", "holdings_health"):
        assert ledger[key]["status"] == "held"
    # Control: a v4 prior is graded normally.
    prior_v4 = {"v": 4, "claims": dict(this_week["claims"])}
    assert pth.grade_prior(this_week, prior_v4)["action_posture"]["status"] == "held"


def test_action_posture_holding_when_neither():
    out = pth.compose_thesis(
        _full_bundle(grow_today=_gt()), _full_acct_gate(), {}, today=TODAY,
    )
    assert out["claims"]["action_posture"] == "holding"


# ── §5.8 invariant — no per-ticker price/return field anywhere in output ────

def test_no_per_ticker_price_or_return_field_in_claims_or_prose():
    out = pth.compose_thesis(
        _full_bundle(grow_today=_gt(new_picks=[{"ticker": "AAA", "price": 123.45}])),
        _full_acct_gate(), {"BBB": {"reason": "trim", "price": 55.0}}, today=TODAY,
    )
    claims_str = str(out["claims"])
    # No dollar-figure-looking price leaked into the claims dict.
    assert "123.45" not in claims_str
    assert "55.0" not in claims_str
    assert "AAA" not in claims_str
    assert "BBB" not in claims_str
    assert "AAA" not in out["prose"]
    assert "BBB" not in out["prose"]
    assert "123.45" not in out["prose"]


# ── prose composition sanity — deterministic, no hedging "will" language ───

def test_prose_contains_no_forward_forecast_language():
    out = pth.compose_thesis(_full_bundle(), _full_acct_gate(), {}, today=TODAY)
    assert " will " not in out["prose"].lower()


def test_prose_cites_engine_trust_only_when_firm_band_provided():
    out_with = pth.compose_thesis(
        _full_bundle(), _full_acct_gate(), {},
        engine_trust={"band": "firm", "acted_alpha": 3.2}, today=TODAY,
    )
    assert "Engine Track Record" in out_with["prose"]

    out_building = pth.compose_thesis(
        _full_bundle(), _full_acct_gate(), {},
        engine_trust={"band": "building", "acted_alpha": None}, today=TODAY,
    )
    assert "Engine Track Record" not in out_building["prose"]

    out_none = pth.compose_thesis(
        _full_bundle(), _full_acct_gate(), {}, engine_trust=None, today=TODAY,
    )
    assert "Engine Track Record" not in out_none["prose"]


# ── grade_prior — no prior -> None (never fabricate a grade) ────────────────

def test_grade_prior_none_when_no_prior():
    this_week = pth.compose_thesis(_full_bundle(), _full_acct_gate(), {}, today=TODAY)
    assert pth.grade_prior(this_week, None) is None


def test_grade_prior_none_when_prior_is_empty_dict():
    this_week = pth.compose_thesis(_full_bundle(), _full_acct_gate(), {}, today=TODAY)
    assert pth.grade_prior(this_week, {}) is None


def test_grade_prior_none_when_this_week_missing():
    prior = pth.compose_thesis(_full_bundle(), _full_acct_gate(), {}, today=TODAY)
    assert pth.grade_prior(None, prior) is None


# ── grade_prior — per-claim held/shifted/not_comparable, never aggregate ────

def test_grade_prior_held_on_identical_claims():
    this_week = pth.compose_thesis(_full_bundle(), _full_acct_gate(), {}, today=TODAY)
    prior = pth.compose_thesis(_full_bundle(), _full_acct_gate(), {}, today=TODAY)
    ledger = pth.grade_prior(this_week, prior)
    for key in pth.CLAIM_KEYS:
        assert ledger[key]["status"] == "held"
        assert ledger[key]["from"] == ledger[key]["to"]


def test_grade_prior_shifted_with_correct_from_to():
    prior = pth.compose_thesis(
        _full_bundle(rag_label="All Clear"), _full_acct_gate(), {}, today=TODAY,
    )
    this_week = pth.compose_thesis(
        _full_bundle(rag_label="Monitor"), _full_acct_gate(), {}, today=TODAY,
    )
    ledger = pth.grade_prior(this_week, prior)
    assert ledger["risk_posture"]["status"] == "shifted"
    assert ledger["risk_posture"]["from"] == "All Clear"
    assert ledger["risk_posture"]["to"] == "Monitor"


def test_grade_prior_not_comparable_when_either_side_unavailable_never_held_or_shifted():
    prior = pth.compose_thesis(
        _full_bundle(rag_label=None), _full_acct_gate(), {}, today=TODAY,
    )
    this_week = pth.compose_thesis(
        _full_bundle(rag_label="Monitor"), _full_acct_gate(), {}, today=TODAY,
    )
    ledger = pth.grade_prior(this_week, prior)
    assert ledger["risk_posture"]["status"] == "not_comparable"
    assert ledger["risk_posture"]["status"] not in ("held", "shifted")


def test_grade_prior_not_comparable_when_both_sides_unavailable():
    prior = pth.compose_thesis(
        _full_bundle(rag_label=None), _full_acct_gate(), {}, today=TODAY,
    )
    this_week = pth.compose_thesis(
        _full_bundle(rag_label=None), _full_acct_gate(), {}, today=TODAY,
    )
    ledger = pth.grade_prior(this_week, prior)
    assert ledger["risk_posture"]["status"] == "not_comparable"


def test_grade_prior_never_a_single_aggregate_pass_fail():
    """The ledger must be a per-claim dict keyed by CLAIM_KEYS — never a
    single bool/score summarizing all 5 claims at once."""
    this_week = pth.compose_thesis(_full_bundle(), _full_acct_gate(), {}, today=TODAY)
    prior = pth.compose_thesis(_full_bundle(rag_label="All Clear"), _full_acct_gate(), {}, today=TODAY)
    ledger = pth.grade_prior(this_week, prior)
    assert isinstance(ledger, dict)
    assert set(ledger.keys()) == set(pth.CLAIM_KEYS)
    for v in ledger.values():
        assert isinstance(v, dict)
        assert v["status"] in ("held", "shifted", "not_comparable")


def test_grade_prior_holdings_health_dict_equality_held():
    scores = [COMPOSITE_BUY + 5, COMPOSITE_BUY - 5]
    this_week = pth.compose_thesis(
        _full_bundle(holdings_scores=scores), _full_acct_gate(), {}, today=TODAY,
    )
    prior = pth.compose_thesis(
        _full_bundle(holdings_scores=scores), _full_acct_gate(), {}, today=TODAY,
    )
    ledger = pth.grade_prior(this_week, prior)
    assert ledger["holdings_health"]["status"] == "held"


def test_grade_prior_holdings_health_dict_shifted():
    this_week = pth.compose_thesis(
        _full_bundle(holdings_scores=[COMPOSITE_BUY + 5]), _full_acct_gate(), {}, today=TODAY,
    )
    prior = pth.compose_thesis(
        _full_bundle(holdings_scores=[COMPOSITE_BUY - 5]), _full_acct_gate(), {}, today=TODAY,
    )
    ledger = pth.grade_prior(this_week, prior)
    assert ledger["holdings_health"]["status"] == "shifted"


# ── never-raise on malformed/wrong-type input ───────────────────────────────

def test_grade_prior_never_raises_on_malformed_input():
    for bad_prior in ["not a dict", 123, [1, 2], object()]:
        assert pth.grade_prior({"claims": {}}, bad_prior) is None
    for bad_this in ["not a dict", 123, [1, 2], object()]:
        assert pth.grade_prior(bad_this, {"claims": {}}) is None


def test_grade_prior_never_raises_when_claims_key_missing_or_malformed():
    assert pth.grade_prior({}, {"claims": {}}) is None  # falsy this_week
    ledger = pth.grade_prior({"claims": "not a dict"}, {"claims": {"risk_posture": "Monitor"}})
    assert ledger is not None
    for v in ledger.values():
        assert v["status"] == "not_comparable"


def test_compose_thesis_never_raises_on_malformed_acct_gate_or_reduce_calls():
    for bad in ["nope", 123, [1, 2, 3], object()]:
        out = pth.compose_thesis(_full_bundle(), bad, bad, today=TODAY)
        assert out is not None  # bundle itself is valid, so compose still returns a dict
        assert out["claims"]["concentration"] == "unavailable"


# ── should_skip_weekly_write ─────────────────────────────────────────────
# The once-per-ISO-week write guard's decision, extracted so app.py's caller
# is render-only wiring. A failed read (None) must skip the write, never
# permit it — the offline-sentinel-collapse class this function exists to
# close (load_portfolio_thesis_or_none's own docstring names this exact bug).

def test_skip_weekly_write_true_when_read_failed():
    assert pth.should_skip_weekly_write(None, 2026, 35) is True


def test_skip_weekly_write_false_when_genuinely_empty():
    assert pth.should_skip_weekly_write([], 2026, 35) is False


def test_skip_weekly_write_true_when_matching_row_present():
    rows = [{"iso_year": 2026, "iso_week": 35, "thesis_date": "2026-08-24"}]
    assert pth.should_skip_weekly_write(rows, 2026, 35) is True


def test_skip_weekly_write_false_when_only_other_weeks_present():
    rows = [{"iso_year": 2026, "iso_week": 34, "thesis_date": "2026-08-17"}]
    assert pth.should_skip_weekly_write(rows, 2026, 35) is False


def test_skip_weekly_write_matches_year_and_week_together_not_either_alone():
    # Same iso_week number from a DIFFERENT iso_year must not false-positive.
    rows = [{"iso_year": 2025, "iso_week": 35, "thesis_date": "2025-08-25"}]
    assert pth.should_skip_weekly_write(rows, 2026, 35) is False


def _v4_this_week():
    return pth.compose_thesis(
        _full_bundle(grow_today=_gt(new_picks=[{"ticker": "AAA"}])),
        _full_acct_gate(), {}, today=TODAY,
    )


def test_grade_prior_db_shaped_prior_schema_version_3_not_comparable_for_posture():
    this_week = _v4_this_week()
    prior = {"schema_version": 3, "claims": dict(this_week["claims"])}
    ledger = pth.grade_prior(this_week, prior)
    assert ledger["action_posture"]["status"] == "not_comparable"
    assert ledger["action_posture"]["reason"] == "version_boundary"
    for key in ("risk_posture", "concentration", "correlation_structure", "holdings_health"):
        assert ledger[key]["status"] == "held"
        assert "reason" not in ledger[key]


def test_grade_prior_versionless_prior_fails_closed_for_posture():
    this_week = _v4_this_week()
    ledger = pth.grade_prior(this_week, {"claims": dict(this_week["claims"])})
    assert ledger["action_posture"]["status"] == "not_comparable"
    for key in ("risk_posture", "concentration", "correlation_structure", "holdings_health"):
        assert ledger[key]["status"] == "held"


def test_grade_prior_non_int_version_fails_closed_with_version_unknown_reason():
    this_week = _v4_this_week()
    for bad in ("4", 4.0):
        ledger = pth.grade_prior(this_week, {"v": bad, "claims": dict(this_week["claims"])})
        assert ledger["action_posture"]["status"] == "not_comparable"
        assert ledger["action_posture"]["reason"] == "version_unknown"


def test_grade_prior_reasons_are_distinct():
    this_week = _v4_this_week()
    claims = dict(this_week["claims"])
    assert pth.grade_prior(this_week, {"v": 3, "claims": claims})["action_posture"]["reason"] == "version_boundary"
    assert pth.grade_prior(this_week, {"claims": claims})["action_posture"]["reason"] == "version_unknown"


def test_row_version_v_wins_over_schema_version():
    this_week = _v4_this_week()
    claims = dict(this_week["claims"])
    # v=4 (graded) beats schema_version=3 (would be boundary)
    ledger = pth.grade_prior(this_week, {"v": 4, "schema_version": 3, "claims": claims})
    assert ledger["action_posture"]["status"] == "held"
    # and the reverse: v=3 beats schema_version=4
    ledger = pth.grade_prior(this_week, {"v": 3, "schema_version": 4, "claims": claims})
    assert ledger["action_posture"]["reason"] == "version_boundary"


def test_grade_prior_v4_prior_graded_normally_via_either_key():
    this_week = _v4_this_week()
    for prior in ({"v": 4, "claims": dict(this_week["claims"])},
                  {"schema_version": 4, "claims": dict(this_week["claims"])}):
        ledger = pth.grade_prior(this_week, prior)
        assert ledger["action_posture"]["status"] == "held"
        assert "reason" not in ledger["action_posture"]


def test_prose_deploying_wording():
    out = _v4_this_week()
    assert "Grow Today has an active buy or add call this week." in out["prose"]

"""Tests for stock_analyzer/home_risk_synthesis.py (F-260 Phase 3, Units A & B).

This module is a byte-identical lift of Home's memo-miss correlation/
diversification block (Unit A) and risk-metrics/fragility/high-beta/risk-
advisor block (Unit B) out of app.py — a file with zero test coverage of its
own. The point of the lift is that the offline-sentinel discipline (failure
returns `None`/empty shapes, never a fabricated value) can finally be asserted
directly instead of only verified by inline reading.
"""
import ast
import re
from pathlib import Path
from tests._ast_cache import parse_file_cached

import pandas as pd
from unittest.mock import MagicMock

from stock_analyzer import home_risk_synthesis as hrs
from stock_analyzer.constants import DIVERSIFY_WELL_PCT, DIVERSIFY_MODERATE_PCT
import pytest

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
APP_PY = ROOT / "app.py"


def _hist(n, start=100.0, step=1.0, first="2026-01-05"):
    """n daily bars on business days from `first`, date-indexed like every real
    provider frame (a bare RangeIndex reads as ONE session to the session-dated
    correlation builder, CorrYoung C1)."""
    return {"df": pd.DataFrame(
        {"Close": [start + step * i for i in range(n)]},
        index=pd.bdate_range(first, periods=n),
    )}


def _held_data():
    # Three real-shaped, non-degenerate price histories so
    # correlation_matrix/diversification_score actually compute something.
    return {
        "AAA": _hist(60, start=100.0, step=1.0),
        "BBB": _hist(60, start=200.0, step=-0.6),
        "CCC": _hist(60, start=50.0, step=0.3),
    }


def _port_df(tickers=("AAA", "BBB", "CCC"), sector="Technology"):
    n = len(tickers)
    return pd.DataFrame({
        "Ticker":       list(tickers),
        "Sector":       [sector] * n,
        "Market Value": [10_000.0] * n,
        "Weight (%)":   [100.0 / n] * n,
        "Score":        [70.0] * n,
        "Signal":       ["BUY"] * n,
        "P&L (%)":      [5.0] * n,
    })


class TestHappyPath:
    def test_bundle_shape_when_computation_succeeds(self):
        held = _held_data()
        port_df = _port_df()
        # Explicit (empty is fine) sector_candidates/discovery_universe — App
        # Settings Commit 3 made diversifying_candidate_pool's own params
        # required, so leaving these at build_correlation_bundle's own None
        # default would now raise inside the pool call (caught two frames up
        # as the div_recs=None offline sentinel) instead of exercising the
        # real "computed successfully" path this test is named for.
        bundle = hrs.build_correlation_bundle(
            port_df, held, 50_000.0,
            sector_candidates={}, discovery_universe={},
        )

        assert set(bundle) == {
            "corr_df", "div", "div_score", "avg_corr", "risk_pairs",
            "div_label", "corr_coverage", "div_recs", "corr_unchecked",
        }
        assert not bundle["corr_df"].empty
        assert isinstance(bundle["div"], dict)
        assert bundle["div_score"] is not None
        assert bundle["avg_corr"] is not None
        assert isinstance(bundle["risk_pairs"], list)
        assert bundle["div_label"] in (
            "Well Diversified", "Moderate", "High Correlation Risk",
        )
        assert bundle["corr_coverage"] is not None
        assert isinstance(bundle["div_recs"], list)
        # held_tickers wasn't passed -- None is correct ("not checked"), not
        # a fabricated [].
        assert bundle["corr_unchecked"] is None

    def test_corr_unchecked_empty_when_held_tickers_all_priced(self):
        held = _held_data()
        bundle = hrs.build_correlation_bundle(
            _port_df(), held, 50_000.0,
            sector_candidates={}, discovery_universe={},
            held_tickers=["AAA", "BBB", "CCC"],
        )
        assert bundle["corr_unchecked"] == []

    def test_corr_unchecked_names_a_held_ticker_missing_from_held_data(self):
        # Independent-variable test: same fixture as the happy path above,
        # with only "DDD" added to held_tickers (never priced) -- everything
        # else about the bundle (corr_df, div_score, etc.) is untouched.
        held = _held_data()
        bundle = hrs.build_correlation_bundle(
            _port_df(), held, 50_000.0,
            sector_candidates={}, discovery_universe={},
            held_tickers=["AAA", "BBB", "CCC", "DDD"],
        )
        assert bundle["corr_unchecked"] == ["DDD"]
        assert not bundle["corr_df"].empty  # the rest of the bundle is unaffected


class TestCorrelationChainFailure:
    def test_offline_sentinel_shape_exactly(self, monkeypatch):
        """A raise anywhere in the corr->coverage->score->label chain must
        yield the EXACT sentinel shape — never a fabricated partial value."""
        monkeypatch.setattr(
            hrs, "correlation_matrix",
            lambda held_data: (_ for _ in ()).throw(RuntimeError("boom")),
        )
        bundle = hrs.build_correlation_bundle(
            _port_df(), _held_data(), 50_000.0, held_tickers=["AAA", "BBB", "CCC"],
        )

        assert bundle["corr_df"].empty is True
        assert bundle["div"] == {"score": None, "avg_correlation": None, "risk_pairs": []}
        assert bundle["div_score"] is None
        assert bundle["avg_corr"] is None
        assert bundle["risk_pairs"] == []
        assert bundle["div_label"] == "Unavailable"
        assert bundle["corr_coverage"] is None
        # A real held_tickers list was passed, so a naive implementation
        # might compute corr_unchecked from the (empty) fallback corr_df and
        # report every ticker as "unchecked" -- must stay None (couldn't
        # check at all), never a fabricated populated list.
        assert bundle["corr_unchecked"] is None

    def test_failure_downstream_of_correlation_matrix_still_yields_the_same_sentinel(self, monkeypatch):
        """Same invariant, but the raise happens on `correlation_coverage` —
        the SECOND call in the chain, after `correlation_matrix` itself
        already succeeded. Pins that the whole chain (matrix through label)
        shares ONE try/except, not that only the first call is guarded — a
        future edit that narrowed the try to wrap just `correlation_matrix`
        would pass the sibling test above (which fails at the first call)
        but must fail THIS one, since `corr_df` would otherwise stay
        populated from the succeeded matrix call while the rest of the
        sentinel shape went missing."""
        monkeypatch.setattr(
            hrs, "correlation_coverage",
            lambda held_data: (_ for _ in ()).throw(RuntimeError("boom")),
        )
        bundle = hrs.build_correlation_bundle(
            _port_df(), _held_data(), 50_000.0, held_tickers=["AAA", "BBB", "CCC"],
        )

        assert bundle["corr_df"].empty is True, (
            "a successfully-computed corr_df must still be RESET to empty — "
            "the except branch resets the whole shape, it doesn't preserve "
            "partial progress from earlier calls in the same try"
        )
        assert bundle["div"] == {"score": None, "avg_correlation": None, "risk_pairs": []}
        assert bundle["div_score"] is None
        assert bundle["avg_corr"] is None
        assert bundle["risk_pairs"] == []
        assert bundle["div_label"] == "Unavailable"
        assert bundle["corr_coverage"] is None
        assert bundle["corr_unchecked"] is None


class TestDiversificationRecommendationsFailure:
    def test_div_recs_sentinel_is_none_not_empty_list(self, monkeypatch):
        """The correlation chain succeeds normally; only the recommendations
        call fails. Its offline sentinel must be `None`, NOT `[]` — this is
        the exact invariant the module docstring calls out, because every
        sibling cache's contract is "`None` means offline, `[]` means checked
        and genuinely nothing to recommend". Collapsing the two would make a
        real "nothing to add" indistinguishable from "we never checked"."""
        monkeypatch.setattr(
            hrs, "diversification_recommendations",
            lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("boom")),
        )
        bundle = hrs.build_correlation_bundle(_port_df(), _held_data(), 50_000.0)

        # Correlation chain must have succeeded (it was not touched).
        assert not bundle["corr_df"].empty
        assert bundle["div_score"] is not None

        # The load-bearing assertion: `is None`, never `== []` / `not x`.
        assert bundle["div_recs"] is None, (
            "div_recs must be the None offline sentinel on failure, not an "
            "empty list — `not bundle['div_recs']` would pass for both and "
            "hide a regression to the wrong sentinel"
        )


class TestDiversificationLabelBands:
    """DIVERSIFY_WELL_PCT/DIVERSIFY_MODERATE_PCT (constants.py) are the
    42/30 diversification-label bands, promoted from bare literals to named
    constants 2026-09-01 (same values, not a policy change — audit Medium
    finding) — these boundary tests pin the bands exactly as they exist
    today, byte-identical to the inline app.py block this module replaced."""

    def _bundle_at_score(self, monkeypatch, score):
        monkeypatch.setattr(
            hrs, "diversification_score",
            lambda corr_df, weights=None: {
                "score": score, "avg_correlation": 0.1, "risk_pairs": [],
            },
        )
        return hrs.build_correlation_bundle(_port_df(), _held_data(), 50_000.0)

    def test_exactly_well_pct_is_well_diversified(self, monkeypatch):
        bundle = self._bundle_at_score(monkeypatch, DIVERSIFY_WELL_PCT)
        assert bundle["div_label"] == "Well Diversified"

    def test_just_under_well_pct_is_moderate(self, monkeypatch):
        bundle = self._bundle_at_score(monkeypatch, DIVERSIFY_WELL_PCT - 0.01)
        assert bundle["div_label"] == "Moderate"

    def test_exactly_moderate_pct_is_moderate(self, monkeypatch):
        bundle = self._bundle_at_score(monkeypatch, DIVERSIFY_MODERATE_PCT)
        assert bundle["div_label"] == "Moderate"

    def test_just_under_moderate_pct_is_high_correlation_risk(self, monkeypatch):
        bundle = self._bundle_at_score(monkeypatch, DIVERSIFY_MODERATE_PCT - 0.01)
        assert bundle["div_label"] == "High Correlation Risk"


class TestClassifyRiskBanner:
    """classify_risk_banner extracted from app.py's Home risk-banner RAG
    classification (2026-09-01, a POLICY_DECISION_IN_RENDER antipattern-gate
    finding — promoting the 42/30 bounds to named constants made the
    comparison newly detectable as a policy decision living in render code).
    Either signal (alert counts or div_score) can independently escalate.

    2026-10-10 addendum: classify_risk_banner now also requires a VERIFIED
    correlation reading (portfolio.correlation_claim_verified) before it will
    return "All Clear" — an all-NaN matrix (a held ticker with a short/non-
    overlapping history) makes diversification_score fall back to exactly
    50.0 off ZERO shared observations, which used to clear DIVERSIFY_WELL_PCT
    and render a fabricated green banner. (CorrYoung Q4, 2026-11-25, later
    narrowed the two div_score escalation legs to a TRUSTED sample; the alert
    legs are unchanged.) Every "Check Incomplete" test below
    pairs its inputs with the verified (**VER) equivalent in the SAME test,
    per this repo's anti-vacuous-test rule: three straight sibling-gate
    commits (F-291/F-292/F-294) shipped tests that could not actually
    distinguish the old and new behaviour."""

    # Shared coverage/unchecked fixtures threaded through every call below.
    VER   = {"corr_unchecked": [],      "corr_coverage": {"n_obs": 125}}
    THIN0 = {"corr_unchecked": [],      "corr_coverage": {"n_obs": 0}}
    T19   = {"corr_unchecked": [],      "corr_coverage": {"n_obs": 19}}
    T20   = {"corr_unchecked": [],      "corr_coverage": {"n_obs": 20}}
    MISS  = {"corr_unchecked": ["BBB"], "corr_coverage": {"n_obs": 125}}
    UNK   = {"corr_unchecked": None,    "corr_coverage": {"n_obs": 125}}

    def test_any_danger_alert_is_action_required_regardless_of_div_score(self):
        label, color = hrs.classify_risk_banner(1, 0, 99.0, **self.VER)
        assert (label, color) == ("Action Required", "#ff4444")

    def test_div_score_below_moderate_is_action_required_with_no_alerts(self):
        label, _ = hrs.classify_risk_banner(0, 0, DIVERSIFY_MODERATE_PCT - 0.01, **self.VER)
        assert label == "Action Required"

    def test_any_warning_alert_is_monitor_regardless_of_div_score(self):
        label, color = hrs.classify_risk_banner(0, 1, 99.0, **self.VER)
        assert (label, color) == ("Monitor", "#ffbb33")

    def test_div_score_between_moderate_and_well_is_monitor_with_no_alerts(self):
        label, _ = hrs.classify_risk_banner(0, 0, DIVERSIFY_WELL_PCT - 0.01, **self.VER)
        assert label == "Monitor"

    def test_no_alerts_and_well_diversified_is_all_clear(self):
        label, color = hrs.classify_risk_banner(0, 0, DIVERSIFY_WELL_PCT, **self.VER)
        assert (label, color) == ("All Clear", "#00C851")

    def test_unverified_none_div_score_with_no_alerts_is_check_incomplete(self):
        # div_score can be the offline sentinel (corr matrix unavailable).
        # This REVERSES the pre-2026-10-10 expectation on purpose: a None
        # div_score means "couldn't check", which is itself the unverified
        # case -- it must no longer read as an affirmative "All Clear".
        # Must still never crash on a None comparison.
        label, color = hrs.classify_risk_banner(0, 0, None, **self.VER)
        assert (label, color) == (
            hrs.RISK_BANNER_INCOMPLETE_LABEL, hrs.RISK_BANNER_INCOMPLETE_COLOR,
        )
        # Positive control: identical alerts + fixture, a real finite score
        # -> All Clear. Proves VER is not what produced the result above.
        assert hrs.classify_risk_banner(0, 0, 99.0, **self.VER)[0] == "All Clear"

    def test_danger_outranks_warning(self):
        label, _ = hrs.classify_risk_banner(1, 5, 99.0, **self.VER)
        assert label == "Action Required"

    def test_all_nan_matrix_score_50_is_check_incomplete_not_all_clear(self):
        # The headline case this fix exists for: a thin/all-NaN matrix makes
        # diversification_score fall back to exactly 50.0, which clears
        # DIVERSIFY_WELL_PCT (42.0). n_obs == 0 is the real-world shape.
        label, color = hrs.classify_risk_banner(0, 0, 50.0, **self.THIN0)
        assert (label, color) == (
            hrs.RISK_BANNER_INCOMPLETE_LABEL, hrs.RISK_BANNER_INCOMPLETE_COLOR,
        )
        # Same inputs, but a verified sample -> genuinely All Clear.
        label2, color2 = hrs.classify_risk_banner(0, 0, 50.0, **self.VER)
        assert (label2, color2) == ("All Clear", "#00C851")

    def test_n_obs_boundary_at_corr_min_obs_trusted(self):
        label, _ = hrs.classify_risk_banner(0, 0, 99.0, **self.T19)
        assert label == hrs.RISK_BANNER_INCOMPLETE_LABEL
        label2, _ = hrs.classify_risk_banner(0, 0, 99.0, **self.T20)
        assert label2 == "All Clear"

    def test_missing_held_ticker_is_check_incomplete_even_with_good_n_obs(self):
        label, _ = hrs.classify_risk_banner(0, 0, 99.0, **self.MISS)
        assert label == hrs.RISK_BANNER_INCOMPLETE_LABEL
        # Positive control: IDENTICAL inputs under a verified fixture
        # -> All Clear, so verification is the only variable.
        assert hrs.classify_risk_banner(0, 0, 99.0, **self.VER)[0] == "All Clear"

    def test_unchecked_none_must_not_read_as_checked_clean(self):
        # corr_unchecked=None means "couldn't check this run" -- must not be
        # collapsed into the empty-list "checked, nothing missing" case.
        label, _ = hrs.classify_risk_banner(0, 0, 99.0, **self.UNK)
        assert label == hrs.RISK_BANNER_INCOMPLETE_LABEL
        # Positive control: IDENTICAL inputs under a verified fixture
        # -> All Clear, so verification is the only variable.
        assert hrs.classify_risk_banner(0, 0, 99.0, **self.VER)[0] == "All Clear"

    def test_nan_div_score_is_check_incomplete_not_all_clear(self):
        # NaN < 30 and NaN < 42 are both False in Python, so a naive
        # comparison-only implementation would fall through NaN straight to
        # "All Clear" -- math.isfinite must catch this.
        label, _ = hrs.classify_risk_banner(0, 0, float("nan"), **self.VER)
        assert label == hrs.RISK_BANNER_INCOMPLETE_LABEL
        # Positive control: identical alerts + fixture, a real finite score
        # -> All Clear. Isolates isfinite() as the cause above.
        assert hrs.classify_risk_banner(0, 0, 99.0, **self.VER)[0] == "All Clear"

    def test_ordering_verification_check_runs_after_both_escalations(self):
        # The load-bearing ordering: the verification check still runs AFTER
        # the escalation legs. CorrYoung Q4 (2026-11-25) narrows the SCORE legs
        # to a TRUSTED sample (a thin sample's score is noise in both
        # directions), but a TRUSTED partial reading (a name missing from the
        # matrix) must still escalate, and the alert legs always do.
        label_b, _ = hrs.classify_risk_banner(
            0, 0, DIVERSIFY_WELL_PCT - 0.01, **self.MISS,
        )
        assert label_b == "Monitor"
        label_a, _ = hrs.classify_risk_banner(
            0, 0, DIVERSIFY_MODERATE_PCT - 0.01, **self.MISS,
        )
        assert label_a == "Action Required"
        # Same two score inputs, fully verified -> same labels.
        label_a2, _ = hrs.classify_risk_banner(
            0, 0, DIVERSIFY_MODERATE_PCT - 0.01, **self.VER,
        )
        assert label_a2 == label_a == "Action Required"
        label_b2, _ = hrs.classify_risk_banner(
            0, 0, DIVERSIFY_WELL_PCT - 0.01, **self.VER,
        )
        assert label_b2 == label_b == "Monitor"
        # A THIN sample no longer lets the score escalate (it falls through to
        # Check Incomplete), while its alert legs still do.
        thin_a, _ = hrs.classify_risk_banner(
            0, 0, DIVERSIFY_MODERATE_PCT - 0.01, **self.T19,
        )
        assert thin_a == hrs.RISK_BANNER_INCOMPLETE_LABEL
        assert hrs.classify_risk_banner(
            1, 0, DIVERSIFY_MODERATE_PCT - 0.01, **self.T19)[0] == "Action Required"

    def test_q4_table_score_legs_need_a_trusted_sample(self):
        """CorrYoung Q4: (alerts, score, fixture) -> label."""
        THIN = {"corr_unchecked": [], "corr_coverage": {"n_obs": 5}}
        UNKNOWN_SAMPLE = {"corr_unchecked": [], "corr_coverage": {"n_obs": None}}
        TRUSTED_ANT_UNCHECKED = {"corr_unchecked": ["ANT"], "corr_coverage": {"n_obs": 125}}
        cases = [
            # thin sample, score 36 (a Monitor-band score): Check Incomplete
            ((0, 0, 36.0, THIN), hrs.RISK_BANNER_INCOMPLETE_LABEL),
            # unknown sample, score 25 (an Action-band score): Check Incomplete
            ((0, 0, 25.0, UNKNOWN_SAMPLE), hrs.RISK_BANNER_INCOMPLETE_LABEL),
            # trusted, ANT unchecked, score 36: the partial reading still escalates
            ((0, 0, 36.0, TRUSTED_ANT_UNCHECKED), "Monitor"),
            # trusted and full, score 25: Action Required
            ((0, 0, 25.0, self.VER), "Action Required"),
            # thin sample + a danger alert: the alert leg still escalates
            ((1, 0, 99.0, THIN), "Action Required"),
            # thin sample + a warning alert: Monitor
            ((0, 1, 99.0, THIN), "Monitor"),
            # verified, healthy score: All Clear
            ((0, 0, 50.0, self.VER), "All Clear"),
        ]
        for (n_d, n_w, score, fx), expected in cases:
            assert hrs.classify_risk_banner(n_d, n_w, score, **fx)[0] == expected, (
                n_d, n_w, score, fx)

    def test_alerts_escalate_even_when_correlation_entirely_unverified(self):
        label_a, _ = hrs.classify_risk_banner(1, 0, 99.0, **self.THIN0)
        assert label_a == "Action Required"
        label_b, _ = hrs.classify_risk_banner(0, 1, 99.0, **self.THIN0)
        assert label_b == "Monitor"

    def test_incomplete_label_and_color_are_renderer_safe(self):
        # The chip is interpolated into raw unsafe_allow_html (app.py ~7127)
        # -- the label must carry no markdown/HTML-special characters, and
        # the color must be a real 6-digit hex distinct from the other 3.
        import re
        label = hrs.RISK_BANNER_INCOMPLETE_LABEL
        for bad in ("**", "$", "<", ">"):
            assert bad not in label
        assert re.fullmatch(r"#[0-9a-fA-F]{6}", hrs.RISK_BANNER_INCOMPLETE_COLOR)
        assert hrs.RISK_BANNER_INCOMPLETE_COLOR != "#00C851"

    def test_missing_keyword_args_raises_type_error(self):
        with pytest.raises(TypeError):
            hrs.classify_risk_banner(0, 0, 99.0)


class TestRiskBannerRecordLabel:
    """risk_banner_record_label -- the RECORD-grade sibling of
    classify_risk_banner (2026-10-10, chunk 2 of the F-290..F-294 sequence's
    record-side close). This is what the weekly thesis is allowed to
    PERSIST; classify_risk_banner above remains what the Home screen chip
    may DISPLAY. The gap this closes: a Monitor/Action-Required driven ONLY
    by an unverified div_score (no danger/warning alerts) must not persist
    as a real claim just because the string happens to pass
    portfolio_thesis._VALID_RAG_LABELS.

    Reuses the exact fixtures pinned in TestClassifyRiskBanner above
    (VER/THIN0/T19/T20/MISS/UNK) so results are directly comparable to the
    screen-label behaviour already under test there. Every withhold (None)
    assertion below pairs with a contrasting non-withheld result in the SAME
    test, per this repo's anti-vacuous-test rule -- three straight
    sibling-gate commits (F-291/F-292/F-294) shipped tests that could not
    actually distinguish the two outcomes.
    """

    VER   = TestClassifyRiskBanner.VER
    THIN0 = TestClassifyRiskBanner.THIN0
    T19   = TestClassifyRiskBanner.T19
    T20   = TestClassifyRiskBanner.T20
    MISS  = TestClassifyRiskBanner.MISS
    UNK   = TestClassifyRiskBanner.UNK

    @pytest.mark.parametrize("n_danger,n_warning,score,expected", [
        (1, 0, 99.0, "Action Required"),
        (0, 1, 99.0, "Monitor"),
        (0, 0, 99.0, "All Clear"),
    ])
    def test_r1_verified_record_matches_screen_label_every_tier(
        self, n_danger, n_warning, score, expected,
    ):
        # Kills: a record function that always returns None (or always some
        # other constant) regardless of a VERIFIED reading.
        record = hrs.risk_banner_record_label(n_danger, n_warning, score, **self.VER)
        screen, _ = hrs.classify_risk_banner(n_danger, n_warning, score, **self.VER)
        assert record == expected == screen

    def test_r2_danger_persists_even_fully_unverified(self):
        # Kills: withholding on every unverified day, including the top tier
        # that needs no correlation evidence to already be correct.
        record = hrs.risk_banner_record_label(1, 0, 99.0, **self.THIN0)
        assert record == "Action Required"
        # Contrast, same (fully unverified) fixture: a WARNING-only reading
        # IS withheld -- isolating "n_danger alone survives" as the reason,
        # not "THIN0 happens to not withhold."
        record_warning = hrs.risk_banner_record_label(0, 1, 99.0, **self.THIN0)
        assert record_warning is None

    def test_r3_div_score_driven_escalation_without_alerts_is_withheld(self):
        # CorrYoung Q4: on an unverified (T19, n_obs=19) sample the score no
        # longer escalates the SCREEN either; the warning alert alone gives
        # "Monitor". The record is still withheld (n_danger is 0): an
        # unverified div_score alone is never a persistable claim.
        score = DIVERSIFY_MODERATE_PCT - 0.01
        record = hrs.risk_banner_record_label(0, 1, score, **self.T19)
        assert record is None
        screen, _ = hrs.classify_risk_banner(0, 1, score, **self.T19)
        assert screen == "Monitor"
        # Positive control: the SAME score, VERIFIED, persists for real --
        # isolating verification status as the only variable.
        record_verified = hrs.risk_banner_record_label(0, 1, score, **self.VER)
        assert record_verified == "Action Required"

    def test_r4_monitor_tier_div_score_without_alerts_is_withheld(self):
        score = DIVERSIFY_WELL_PCT - 0.01
        record = hrs.risk_banner_record_label(0, 0, score, **self.MISS)
        assert record is None
        screen, _ = hrs.classify_risk_banner(0, 0, score, **self.MISS)
        assert screen == "Monitor"
        # Positive control: the SAME score, VERIFIED, persists "Monitor" for
        # real -- proves record == screen is reachable, just not here.
        record_verified = hrs.risk_banner_record_label(0, 0, score, **self.VER)
        assert record_verified == "Monitor"

    def test_r5_all_nan_matrix_score_50_is_withheld_not_all_clear(self):
        # The headline all-NaN failure mode this whole sequence exists for:
        # a thin/all-NaN matrix makes diversification_score fall back to
        # exactly 50.0 off ZERO shared observations, clearing
        # DIVERSIFY_WELL_PCT (42.0). Must not persist "All Clear".
        record = hrs.risk_banner_record_label(0, 0, 50.0, **self.THIN0)
        assert record is None
        # Positive control: same score, verified sample -> genuinely All Clear.
        record_verified = hrs.risk_banner_record_label(0, 0, 50.0, **self.VER)
        assert record_verified == "All Clear"

    def test_r5b_unchecked_none_must_not_read_as_checked_clean(self):
        # corr_unchecked=None means "couldn't check this run" -- must not be
        # collapsed into the empty-list "checked, nothing missing" case.
        record = hrs.risk_banner_record_label(0, 0, 99.0, **self.UNK)
        assert record is None
        # Positive control: identical alerts/score, verified -> All Clear.
        record_verified = hrs.risk_banner_record_label(0, 0, 99.0, **self.VER)
        assert record_verified == "All Clear"

    def test_never_returns_the_screen_only_check_incomplete_string(self):
        # A withheld record is None; "Check Incomplete" is purely a display
        # state and has no business in a persisted claim.
        for n_danger, n_warning, score, fx in (
            (0, 0, 50.0, self.THIN0),
            (0, 1, DIVERSIFY_MODERATE_PCT - 0.01, self.T19),
            (0, 0, DIVERSIFY_WELL_PCT - 0.01, self.MISS),
            (0, 0, 99.0, self.UNK),
        ):
            assert hrs.risk_banner_record_label(n_danger, n_warning, score, **fx) \
                != hrs.RISK_BANNER_INCOMPLETE_LABEL


def _parse_app_py() -> ast.Module:
    return parse_file_cached(APP_PY)


def test_app_py_calls_classify_risk_banner_once_with_safe_keyword_names():
    """AST wiring test (app.py has no import-level test coverage otherwise).

    Must find EXACTLY one call site, and it must pass `corr_unchecked=` and
    `corr_coverage=` as keywords whose values are bare Name nodes
    (`_corr_unchecked` / `_corr_cov`) -- never an `ast.BoolOp` (an `X or Y`
    fallback), which would launder the None/offline sentinel into a
    fabricated "checked, clean" reading. `check_antipatterns.py` cannot see
    this shape (its sentinel rule matches a `.get(...)` call, not a bare
    keyword argument), so this is the only guard against a future edit
    reintroducing an `or []`/`or {}` at the call site.
    """
    tree = _parse_app_py()
    calls = [
        n for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "classify_risk_banner"
    ]
    assert len(calls) == 1, (
        f"expected exactly one classify_risk_banner call site, found "
        f"{len(calls)} (lines {[c.lineno for c in calls]})"
    )
    call = calls[0]
    kw_by_name = {kw.arg: kw.value for kw in call.keywords}
    assert "corr_unchecked" in kw_by_name, (
        "classify_risk_banner call is missing the corr_unchecked= keyword"
    )
    assert "corr_coverage" in kw_by_name, (
        "classify_risk_banner call is missing the corr_coverage= keyword"
    )
    for kw_name, expected_name in (
        ("corr_unchecked", "_corr_unchecked"), ("corr_coverage", "_corr_cov"),
    ):
        val = kw_by_name[kw_name]
        assert isinstance(val, ast.Name) and val.id == expected_name, (
            f"{kw_name}= must be the bare name `{expected_name}`, found "
            f"{ast.dump(val)} at line {call.lineno}"
        )
        assert not isinstance(val, ast.BoolOp), (
            f"{kw_name}= must not be an `or` fallback -- that launders the "
            "None/offline sentinel into a fabricated verified reading"
        )


def test_app_py_summary_reads_record_label_not_screen_label():
    """AST wiring test, 2026-10-10 chunk 2 -- the Summary page's thesis
    dict must feed `compose_thesis` the RECORD-grade label
    (`_sm_bundle.get("_rag_record_label")`), never the screen-only
    `_rag_label` chip label and never an `or` fallback between the two
    (either of which would launder a withheld record back into a
    fabricated real claim). Also confirms the synth-cache bundle dict
    literal actually defines the `_rag_record_label` key this reader
    depends on, so the two can never silently drift apart.
    """
    tree = _parse_app_py()

    pth_bundle_dicts = [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id == "_pth_bundle"
        and isinstance(node.value, ast.Dict)
    ]
    assert len(pth_bundle_dicts) == 1, (
        f"expected exactly one `_pth_bundle = {{...}}` dict literal, found "
        f"{len(pth_bundle_dicts)}"
    )
    pth_dict = pth_bundle_dicts[0]
    rag_label_values = [
        v for k, v in zip(pth_dict.keys, pth_dict.values)
        if isinstance(k, ast.Constant) and k.value == "rag_label"
    ]
    assert len(rag_label_values) == 1, (
        "expected exactly one \"rag_label\" key in the _pth_bundle dict literal"
    )
    rag_val = rag_label_values[0]
    assert not isinstance(rag_val, ast.BoolOp), (
        "\"rag_label\" must not be an `or` fallback -- that would launder "
        "a withheld record label back into a fabricated real one"
    )
    assert (
        isinstance(rag_val, ast.Call)
        and isinstance(rag_val.func, ast.Attribute)
        and rag_val.func.attr == "get"
        and isinstance(rag_val.func.value, ast.Name)
        and rag_val.func.value.id == "_sm_bundle"
        and len(rag_val.args) == 1
        and isinstance(rag_val.args[0], ast.Constant)
        and rag_val.args[0].value == "_rag_record_label"
    ), (
        "\"rag_label\" must read `_sm_bundle.get(\"_rag_record_label\")` "
        f"exactly, found {ast.dump(rag_val)}"
    )

    # The PRODUCER end. Asserting only that the key EXISTS is too weak: a
    # one-line mutation storing the screen label under it
    # (`"_rag_record_label": _rag_label`) silently undoes the whole change
    # and was found to survive this file in review (2026-10-10, chunk 2
    # FIX-FIRST). The VALUE must be the record-grade local.
    record_key_values = [
        v
        for node in ast.walk(tree)
        if isinstance(node, ast.Dict)
        for k, v in zip(node.keys, node.values)
        if isinstance(k, ast.Constant) and k.value == "_rag_record_label"
    ]
    assert len(record_key_values) == 1, (
        f"expected exactly one dict literal defining \"_rag_record_label\", "
        f"found {len(record_key_values)}"
    )
    stored = record_key_values[0]
    assert isinstance(stored, ast.Name) and stored.id == "_rag_record_label", (
        "the \"_rag_record_label\" bundle key must store the bare record-grade "
        f"local `_rag_record_label`, found {ast.dump(stored)} -- storing "
        "`_rag_label` there would persist the SCREEN label as a real claim"
    )


def test_app_py_computes_record_label_via_the_record_function():
    """AST wiring test, PRODUCER end (2026-10-10 chunk 2 FIX-FIRST).

    The consumer-end test above pins what Summary READS. This pins what
    app.py WRITES. Without it, `_rag_record_label = _rag_label` -- never
    calling `risk_banner_record_label` at all -- survives the whole suite,
    because app.py has no import-level test coverage and the consumer test
    only checks the name it reads, not how that name was produced.

    Same keyword-safety rule as the classify_risk_banner call site: the two
    correlation arguments must be bare Names, never an `or` fallback that
    would launder the offline sentinel into a verified reading.
    """
    tree = _parse_app_py()
    calls = [
        n for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "risk_banner_record_label"
    ]
    assert len(calls) == 1, (
        f"expected exactly one risk_banner_record_label call site, found "
        f"{len(calls)} (lines {[c.lineno for c in calls]})"
    )
    call = calls[0]

    assigns = [
        n for n in ast.walk(tree)
        if isinstance(n, ast.Assign) and n.value is call
    ]
    assert len(assigns) == 1, (
        "the risk_banner_record_label call must be assigned directly to a name"
    )
    targets = assigns[0].targets
    assert (
        len(targets) == 1
        and isinstance(targets[0], ast.Name)
        and targets[0].id == "_rag_record_label"
    ), (
        "risk_banner_record_label's result must be bound to "
        f"`_rag_record_label`, found {ast.dump(assigns[0])}"
    )

    kw_by_name = {kw.arg: kw.value for kw in call.keywords}
    for kw_name, expected_name in (
        ("corr_unchecked", "_corr_unchecked"), ("corr_coverage", "_corr_cov"),
    ):
        assert kw_name in kw_by_name, (
            f"risk_banner_record_label call is missing the {kw_name}= keyword"
        )
        val = kw_by_name[kw_name]
        assert not isinstance(val, ast.BoolOp), (
            f"{kw_name}= must not be an `or` fallback -- that launders the "
            "None/offline sentinel into a fabricated verified reading"
        )
        assert isinstance(val, ast.Name) and val.id == expected_name, (
            f"{kw_name}= must be the bare name `{expected_name}`, found "
            f"{ast.dump(val)} at line {call.lineno}"
        )


# ---------------------------------------------------------------------------
# Unit B — build_risk_bundle
# ---------------------------------------------------------------------------

_SPY_STUB = pd.DataFrame({"Close": [400.0, 401.0, 402.0]})


def _call_risk_bundle(
    *, port_df=None, held_data=None, h_rets=None,
    total_val=50_000.0, gate_denom=50_000.0, trades_df=None,
    spy_df=_SPY_STUB, rfr=0.04, beta_elevated=1.2, beta_ceiling=1.8,
    fragility_pullback_pct=-10.0,
):
    """Shared call-shape helper — every test supplies its own monkeypatches
    on `hrs` before calling this, then this just wires the args positionally
    the same way app.py's call site does."""
    return hrs.build_risk_bundle(
        port_df if port_df is not None else _port_df(),
        held_data if held_data is not None else _held_data(),
        h_rets if h_rets is not None else {"AAA": 0.01, "BBB": -0.02, "CCC": 0.03},
        total_val, gate_denom, trades_df,
        spy_df, rfr, beta_elevated, beta_ceiling, fragility_pullback_pct,
    )


class TestRiskBundleHappyPath:
    def test_bundle_shape_when_computation_succeeds(self, monkeypatch):
        h_rets = {"AAA": 0.01, "BBB": -0.02, "CCC": 0.03}
        monkeypatch.setattr(
            hrs, "compute_portfolio_risk_metrics",
            lambda pdf, hd, spy, rfr, **kw: {"beta": 1.1, "sharpe": 0.8},
        )
        monkeypatch.setattr(
            hrs, "run_scenario",
            lambda sc, pdf, hd, beta, custom_spy_move=None: {"portfolio_loss_pct": -6.6},
        )
        monkeypatch.setattr(
            hrs, "assess_fragility",
            lambda res, beta, elevated, ceiling, pullback: {"severity": "elevated"},
        )
        monkeypatch.setattr(hrs, "high_beta_share", lambda positions, threshold: 42.0)
        monkeypatch.setattr(
            hrs, "build_risk_advisor_recommendations",
            lambda pdf, hd, pr, hr, tv, gate_denom, trades_df, trades_unread: [
                {"title": "Trim XYZ", "priority": "HIGH"},
                {"title": "Watch ABC", "priority": "MEDIUM"},
            ],
        )

        bundle = _call_risk_bundle(h_rets=h_rets)

        assert set(bundle) == {
            "port_risk", "fragility", "highbeta_share",
            "risk_advisor_recs", "risk_high_alerts", "concentration_recs", "h_rets",
            "risk_coverage",
        }
        assert bundle["port_risk"] == {"beta": 1.1, "sharpe": 0.8}
        assert bundle["fragility"] == {"severity": "elevated"}
        assert bundle["highbeta_share"] == 42.0
        assert bundle["risk_advisor_recs"] == [
            {"title": "Trim XYZ", "priority": "HIGH"},
            {"title": "Watch ABC", "priority": "MEDIUM"},
        ]
        assert bundle["risk_high_alerts"] == ["Trim XYZ"], (
            "only HIGH-priority titles belong in risk_high_alerts"
        )
        assert bundle["h_rets"] is h_rets, (
            "h_rets is passed straight through — the bundle stays the single "
            "source of truth for what this call computed"
        )


def _young_book(young_pct, n_young=10):
    """AAA / BBB with 126 closes plus a young name YNG with n_young closes."""
    import numpy as np

    def _frame(n, seed):
        rng = np.random.default_rng(seed)
        vals = 100.0 * np.cumprod(1 + rng.normal(0.0005, 0.012, n))
        idx = pd.bdate_range(end="2026-11-20", periods=n)
        return {"df": pd.DataFrame({"Close": vals, "High": vals + 1, "Low": vals - 1}, index=idx)}

    big = 100.0 - young_pct
    port = pd.DataFrame([
        {"Ticker": "AAA", "Sector": "X", "Weight (%)": big * 0.6, "Market Value": big * 600},
        {"Ticker": "BBB", "Sector": "X", "Weight (%)": big * 0.4, "Market Value": big * 400},
        {"Ticker": "YNG", "Sector": "X", "Weight (%)": young_pct, "Market Value": young_pct * 1000},
    ])
    held = {"AAA": _frame(126, 1), "BBB": _frame(126, 2), "YNG": _frame(n_young, 7)}
    return port, held


class TestRiskBundleCoverage:
    """RiskOffUnchecked C4 fix round: the bundle carries the coverage of the
    risk build, filled even when port_risk is None (the case the disclosure
    exists for)."""

    def test_unmeasured_coverage_when_port_risk_is_none(self):
        from stock_analyzer.constants import PORTFOLIO_RISK_UNMEASURED_MAX_PCT
        port, held = _young_book(PORTFOLIO_RISK_UNMEASURED_MAX_PCT + 5.0)
        bundle = _call_risk_bundle(port_df=port, held_data=held)
        assert bundle["port_risk"] is None
        cov = bundle["risk_coverage"]
        assert isinstance(cov, dict) and cov["state"] == "unmeasured"
        assert [x["ticker"] for x in cov["left_out"]] == ["YNG"]

    def test_partial_coverage_when_a_young_holding_is_left_out(self):
        port, held = _young_book(5.0)
        bundle = _call_risk_bundle(port_df=port, held_data=held)
        assert isinstance(bundle["port_risk"], dict)
        cov = bundle["risk_coverage"]
        assert isinstance(cov, dict) and cov["state"] == "partial"

    def test_coverage_is_none_when_the_metrics_call_raises(self, monkeypatch):
        monkeypatch.setattr(
            hrs, "compute_portfolio_risk_metrics",
            lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("boom")),
        )
        bundle = _call_risk_bundle()
        assert bundle["port_risk"] is None
        assert bundle["risk_coverage"] is None


def test_home_passes_the_bundle_coverage_not_one_read_from_port_risk():
    """Both build_daily_briefing call sites on Home pass risk_coverage= the bare
    name `_risk_coverage` (restored from the memo bundle on a HIT, taken from the
    risk bundle on a MISS); never `_port_risk.get("coverage")`, which is None
    exactly when the disclosure matters (port_risk None)."""
    src = APP_PY.read_text(encoding="utf-8")
    assert '_port_risk.get("coverage")' not in src
    tree = parse_file_cached(APP_PY)
    vals = []
    for n in ast.walk(tree):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                and n.func.id == "build_daily_briefing"):
            for kw in n.keywords:
                if kw.arg == "risk_coverage":
                    vals.append(kw.value)
    assert len(vals) == 2, "both Home call sites pass risk_coverage="
    assert all(isinstance(v, ast.Name) and v.id == "_risk_coverage" for v in vals)
    assert re.search(r'_risk_coverage\s*=\s*_rb\["risk_coverage"\]', src)
    assert re.search(r'_risk_coverage\s*=\s*_b\.get\("risk_coverage"\)', src)
    assert re.search(r'"risk_coverage":\s*_risk_coverage', src)


class TestPortRiskFailureCascade:
    """The real dependency: fragility reads port_risk's beta, computed in
    THIS call. A port_risk failure must cascade into fragility, and must
    short-circuit the risk-advisor block before it is ever called."""

    def _setup_failing_port_risk(self, monkeypatch, advisor_spy=None):
        monkeypatch.setattr(
            hrs, "compute_portfolio_risk_metrics",
            lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("boom")),
        )
        # Independent try block — give it a normal stub so a later assertion
        # can prove the failure did NOT bleed into it.
        monkeypatch.setattr(hrs, "high_beta_share", lambda positions, threshold: 10.0)
        monkeypatch.setattr(
            hrs, "build_risk_advisor_recommendations",
            advisor_spy if advisor_spy is not None else MagicMock(),
        )

    def test_port_risk_none_cascades_into_fragility_and_advisor_sentinels(self, monkeypatch):
        self._setup_failing_port_risk(monkeypatch)
        bundle = _call_risk_bundle()

        assert bundle["port_risk"] is None
        assert bundle["fragility"] is None, (
            "fragility depends on port_risk's beta — a port_risk failure "
            "must cascade rather than compute a reading from stale data"
        )
        assert bundle["risk_advisor_recs"] is None
        assert bundle["risk_high_alerts"] is None
        assert bundle["highbeta_share"] == 10.0, (
            "high-beta share is an independent try block — a port_risk "
            "failure must not take it down too"
        )

    def test_advisor_is_never_called_when_port_risk_is_none(self, monkeypatch):
        """The 2026-08-04 invariant, explicitly: calling the advisor on a
        None port_risk can itself return a falsy [], which would then get
        cached as "checked, no risk" instead of the honest "never checked".
        The guard must short-circuit BEFORE the call, not merely discard
        its result afterward."""
        advisor_spy = MagicMock()
        self._setup_failing_port_risk(monkeypatch, advisor_spy=advisor_spy)

        _call_risk_bundle()

        assert advisor_spy.call_count == 0


class TestRiskAdvisorFailureModes:
    def _setup_healthy_port_risk(self, monkeypatch):
        monkeypatch.setattr(
            hrs, "compute_portfolio_risk_metrics",
            lambda pdf, hd, spy, rfr, **kw: {"beta": 1.1},
        )

    def test_advisor_returns_none_yields_both_caches_none_no_crash(self, monkeypatch):
        self._setup_healthy_port_risk(monkeypatch)
        monkeypatch.setattr(
            hrs, "build_risk_advisor_recommendations",
            lambda *a, **kw: None,
        )

        bundle = _call_risk_bundle()

        assert bundle["port_risk"] == {"beta": 1.1}
        assert bundle["risk_advisor_recs"] is None
        assert bundle["risk_high_alerts"] is None

    def test_advisor_raises_yields_both_caches_none(self, monkeypatch):
        self._setup_healthy_port_risk(monkeypatch)
        monkeypatch.setattr(
            hrs, "build_risk_advisor_recommendations",
            lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("boom")),
        )

        bundle = _call_risk_bundle()

        assert bundle["risk_advisor_recs"] is None
        assert bundle["risk_high_alerts"] is None


class TestHighBetaShareIsolation:
    def test_high_beta_share_failure_is_independent_of_the_other_three_blocks(self, monkeypatch):
        """high_beta_share raising must not cascade into, or be caused by,
        port_risk / fragility / risk-advisor — and their success must not
        mask a real failure here either."""
        monkeypatch.setattr(
            hrs, "compute_portfolio_risk_metrics",
            lambda pdf, hd, spy, rfr, **kw: {"beta": 1.1},
        )
        monkeypatch.setattr(
            hrs, "run_scenario",
            lambda sc, pdf, hd, beta, custom_spy_move=None: {"portfolio_loss_pct": -6.6},
        )
        monkeypatch.setattr(
            hrs, "assess_fragility",
            lambda res, beta, elevated, ceiling, pullback: {"severity": "elevated"},
        )
        monkeypatch.setattr(
            hrs, "high_beta_share",
            lambda positions, threshold: (_ for _ in ()).throw(RuntimeError("boom")),
        )
        monkeypatch.setattr(
            hrs, "build_risk_advisor_recommendations",
            lambda *a, **kw: [{"title": "Trim XYZ", "priority": "HIGH"}],
        )

        bundle = _call_risk_bundle()

        assert bundle["highbeta_share"] is None
        assert bundle["port_risk"] == {"beta": 1.1}
        assert bundle["fragility"] == {"severity": "elevated"}
        assert bundle["risk_advisor_recs"] == [{"title": "Trim XYZ", "priority": "HIGH"}]


class TestFragilityInternalBranching:
    def test_beta_available_and_nonempty_port_df_computes_fragility_via_scenario(self, monkeypatch):
        monkeypatch.setattr(
            hrs, "compute_portfolio_risk_metrics",
            lambda pdf, hd, spy, rfr, **kw: {"beta": 1.3},
        )
        scenario_spy = MagicMock(return_value={"portfolio_loss_pct": -7.0})
        monkeypatch.setattr(hrs, "run_scenario", scenario_spy)
        monkeypatch.setattr(
            hrs, "assess_fragility",
            lambda res, beta, elevated, ceiling, pullback: {"severity": "elevated", "loss": res},
        )
        monkeypatch.setattr(hrs, "high_beta_share", lambda positions, threshold: 0.0)
        monkeypatch.setattr(hrs, "build_risk_advisor_recommendations", lambda *a, **kw: None)

        bundle = _call_risk_bundle(fragility_pullback_pct=-10.0)

        assert bundle["fragility"] == {
            "severity": "elevated", "loss": {"portfolio_loss_pct": -7.0},
        }
        assert scenario_spy.call_count == 1
        # custom_spy_move must be threaded through as the fragility pullback pct.
        assert scenario_spy.call_args.kwargs.get("custom_spy_move") == -10.0

    def test_beta_missing_yields_none_via_else_branch_not_exception(self, monkeypatch):
        """port_risk present but beta is None/missing must hit the `else:
        _fragility = None` branch — proven by asserting run_scenario is
        never called, not merely that the end result happens to be None
        (which an accidentally-broadened except could also produce)."""
        monkeypatch.setattr(
            hrs, "compute_portfolio_risk_metrics",
            lambda pdf, hd, spy, rfr, **kw: {"beta": None},
        )
        scenario_spy = MagicMock()
        monkeypatch.setattr(hrs, "run_scenario", scenario_spy)
        monkeypatch.setattr(hrs, "high_beta_share", lambda positions, threshold: 0.0)
        monkeypatch.setattr(hrs, "build_risk_advisor_recommendations", lambda *a, **kw: None)

        bundle = _call_risk_bundle()

        assert bundle["fragility"] is None
        assert scenario_spy.call_count == 0, (
            "beta missing must skip the scenario call entirely (the else "
            "branch), not attempt it and swallow a resulting exception"
        )


class TestSpyOrRfrIoFailureFallback:
    """app.py's call site wraps `_cached_spy("6mo")`/`_get_rfr()` in its own
    try/except and falls back to `spy_df=None, rfr=None` on failure — added
    2026-08-31 after an Opus review caught that the extraction had silently
    narrowed the ORIGINAL exception scope (both I/O calls used to sit inside
    the same try as `compute_portfolio_risk_metrics`, so an rfr-fetch failure
    degraded to `port_risk=None`; the first extraction draft resolved both
    calls unguarded at the app.py call site, so the same failure would have
    crashed Home's render instead). This test pins that `rfr=None` specifically
    (the one call NOT already unconditionally called earlier in the same
    page-build function, unlike `_cached_spy`) still correctly cascades to a
    fully-offline bundle when it reaches `build_risk_bundle` un-mocked —
    i.e. real `compute_portfolio_risk_metrics`, not a stub, so this proves the
    ACTUAL function raises on `rfr=None` rather than silently accepting it."""

    def test_rfr_none_degrades_to_a_fully_offline_bundle(self):
        bundle = hrs.build_risk_bundle(
            _port_df(), _held_data(), {}, 50_000.0, 50_000.0, pd.DataFrame(),
            _SPY_STUB, None,  # rfr=None — the app.py fallback value
            1.2, 1.8, -10.0,
        )
        assert bundle["port_risk"] is None
        assert bundle["fragility"] is None
        assert bundle["risk_advisor_recs"] is None
        assert bundle["risk_high_alerts"] is None


# ── Flat (zero-variance) holding, 2026-10-13 ─────────────────────────────────

class TestFlatHoldingWithOneRealPartner:
    """AAA moves, FLAT's price never does (e.g. a constant-NAV fund), on a
    fully trusted 60-bar sample. There is no finite pair, so
    diversification_score now returns no score. Before 2026-10-13 it scored a
    fabricated 50.0 that verified, read "Well Diversified" / All Clear, and
    rescaled to a perfect 100 in the Health score."""

    def _bundle(self):
        held = {"AAA": _hist(60, start=100.0, step=1.0), "FLAT": _hist(60, start=1.0, step=0.0)}
        return hrs.build_correlation_bundle(
            _port_df(("AAA", "FLAT")), held, 20_000.0,
            sector_candidates={}, discovery_universe={}, held_tickers=["AAA", "FLAT"],
        )

    def test_no_score_but_the_matrix_and_coverage_survive(self):
        # Pins the label fix: an unguarded `div_score >= ...` on None would
        # raise into the except path and blank corr_df AND corr_coverage.
        b = self._bundle()
        assert b["div_score"] is None and b["avg_corr"] is None
        assert b["div_label"] == "Unavailable"
        assert not b["corr_df"].empty
        assert isinstance(b["corr_coverage"], dict) and b["corr_coverage"]["n_obs"] == 59
        assert b["corr_unchecked"] == []

    def test_risk_pill_reads_check_incomplete_not_all_clear(self):
        b = self._bundle()
        label, _ = hrs.classify_risk_banner(
            0, 0, b["div_score"],
            corr_unchecked=b["corr_unchecked"], corr_coverage=b["corr_coverage"],
        )
        assert label == hrs.RISK_BANNER_INCOMPLETE_LABEL

    def test_health_sub_score_is_withheld_not_a_perfect_100(self):
        from stock_analyzer import portfolio_health as ph
        b = self._bundle()
        sub = ph._diversification_score_sub(
            b["div_score"], b["avg_corr"], b["corr_coverage"], b["corr_unchecked"],
        )
        assert sub["score"] is None


def test_risk_analysis_renders_the_flat_note_from_correlation_flat():
    """Both ends of the new Risk Analysis caption (feedback_ast_test_pins_one_end):
    correlation_flat_note is called on correlation_flat(...)'s result, and
    the note it returns is what reaches st.caption."""
    tree = parse_file_cached(APP_PY)
    notes = [n for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
             and n.func.id == "correlation_flat_note"]
    assert len(notes) == 1, "expected exactly one correlation_flat_note call in app.py"
    arg = notes[0].args[0]
    assert isinstance(arg, ast.Call) and isinstance(arg.func, ast.Name) \
        and arg.func.id == "correlation_flat"
    assert len(arg.args) == 3, "correlation_flat needs the coverage to tell flat from thin"
    kw = {k.arg: k.value for k in notes[0].keywords}
    assert "scored" in kw, "the note must know whether a score exists (no figures otherwise)"
    # ...and it must be `<x> is not None`, never a constant: scored=True would
    # give the 2-holding flat book a sentence about figures that don't exist.
    sc = kw["scored"]
    assert isinstance(sc, ast.Compare) and len(sc.ops) == 1 and isinstance(sc.ops[0], ast.IsNot) \
        and isinstance(sc.comparators[0], ast.Constant) and sc.comparators[0].value is None
    # ...and that call's result is what _corr_flat_note holds.
    assigns = [n for n in ast.walk(tree) if isinstance(n, ast.Assign) and n.value is notes[0]]
    assert len(assigns) == 1 and [t.id for t in assigns[0].targets] == ["_corr_flat_note"]
    captions = [n for n in ast.walk(tree)
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr == "caption" and n.args
                and isinstance(n.args[0], ast.Name) and n.args[0].id == "_corr_flat_note"]
    assert captions, "the flat note must reach st.caption"

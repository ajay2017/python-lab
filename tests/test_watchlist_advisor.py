"""
Tests for stock_analyzer/watchlist_advisor.py — previously zero test
coverage despite containing an actual portfolio-risk GATE
(_portfolio_risk_gate) that can downgrade a stock-level ENTER_NOW call.
"""
from stock_analyzer.constants import (
    COMPOSITE_BUY,
    COMPOSITE_HOLD,
    RR_ENTRY_MIN,
    WATCHLIST_READINESS_SCORE_PARTIAL,
    WATCHLIST_READINESS_RR_PARTIAL,
    WATCHLIST_READINESS_EARN_CLEAR_DAYS,
    WATCHLIST_READINESS_EARN_NEAR_DAYS,
    WATCHLIST_NEAR_ZONE_PCT,
    WATCHLIST_APPROACHING_ZONE_PCT,
    DETERIORATION_TREND_MA,
    PORTFOLIO_BETA_CEILING,
    PORTFOLIO_BETA_ELEVATED,
    SECTOR_CEILING,
    SECTOR_ELEVATED,
    TICKER_BETA_HIGH,
)
from stock_analyzer.watchlist_advisor import (
    _f,
    _card,
    _earn_days_until,
    _pct_from_entry,
    _portfolio_risk_gate,
    build_watchlist_recommendation,
    sort_key_for_action,
)
import pytest

pytestmark = pytest.mark.fast


# ─── Small helpers ────────────────────────────────────────────────────────────

def test_f_none_defaults_to_zero():
    assert _f(None) == 0.0


def test_f_nan_defaults_to_zero():
    assert _f(float("nan")) == 0.0


def test_f_valid_numeric_string_converts():
    assert _f("12.5") == 12.5


def test_f_unparseable_string_defaults():
    assert _f("not a number") == 0.0


def test_earn_days_until_none_returns_none():
    assert _earn_days_until(None) is None


def test_earn_days_until_malformed_string_returns_none():
    assert _earn_days_until("not-a-date") is None


def test_pct_from_entry_zero_entry_hi_returns_none():
    assert _pct_from_entry(100.0, 0) is None


def test_pct_from_entry_none_entry_hi_returns_none():
    assert _pct_from_entry(100.0, None) is None


def test_pct_from_entry_computes_correctly():
    assert _pct_from_entry(105.0, 100.0) == 5.0


# ─── _portfolio_risk_gate ─────────────────────────────────────────────────────

def test_gate_no_portfolio_ctx_returns_none():
    assert _portfolio_risk_gate(1.2, None) is None


def test_gate_empty_portfolio_ctx_returns_none():
    assert _portfolio_risk_gate(1.2, {}) is None


def test_gate_hard_breach_sector_at_ceiling():
    ctx = {"sector_weight_pct": 36.0, "sector_of_ticker": "Technology"}
    gate = _portfolio_risk_gate(1.0, ctx)
    assert gate is not None
    assert gate["severity"] == "hard"
    assert gate["kind"] == "sector"


def test_gate_no_breach_sector_just_under_ceiling():
    ctx = {"sector_weight_pct": 34.9, "sector_of_ticker": "Technology"}
    gate = _portfolio_risk_gate(1.0, ctx)
    assert gate is None or gate["severity"] != "hard"


def test_gate_hard_breach_beta():
    ctx = {"portfolio_beta": 1.5}  # > PORTFOLIO_BETA_CEILING (1.4)
    gate = _portfolio_risk_gate(2.0, ctx)  # ticker_beta > TICKER_BETA_CRITICAL (1.8)
    assert gate is not None
    assert gate["severity"] == "hard"
    assert gate["kind"] == "beta"


def test_gate_no_beta_breach_when_portfolio_beta_missing():
    ctx = {"portfolio_beta": None}
    assert _portfolio_risk_gate(2.0, ctx) is None


def test_gate_no_beta_breach_when_ticker_beta_missing():
    ctx = {"portfolio_beta": 1.5}
    assert _portfolio_risk_gate(None, ctx) is None


def test_gate_soft_sector_elevated():
    ctx = {"sector_weight_pct": 26.0, "sector_of_ticker": "Technology"}  # >= 25.0 elevated, < 35 ceiling
    gate = _portfolio_risk_gate(1.0, ctx)
    assert gate is not None
    assert gate["severity"] == "soft"


def test_gate_soft_beta_elevated_pair():
    ctx = {"portfolio_beta": 1.35}  # > PORTFOLIO_BETA_ELEVATED (1.3), < CEILING (1.4)
    gate = _portfolio_risk_gate(1.6, ctx)  # > TICKER_BETA_HIGH (1.5), < CRITICAL (1.8)
    assert gate is not None
    assert gate["severity"] == "soft"


def test_gate_soft_active_high_risk_alerts():
    ctx = {"active_high_risk_alerts": ["Concentration Risk"]}
    gate = _portfolio_risk_gate(1.0, ctx)
    assert gate is not None
    assert gate["severity"] == "soft"
    assert "Concentration Risk" in gate["reason"]


def test_high_risk_alert_caution_does_not_read_as_a_precondition():
    """It said "resolve in Portfolio → Risk Advisor first." — a blocking
    instruction — on a card this function deliberately KEEPS at ENTER_NOW,
    whose action block says "Open the position". Two opposing imperatives, no
    way to tell which governed. Found on a production screenshot 2026-08-28.

    The fix is the copy, not the severity: making it genuinely blocking would
    suppress every watchlist entry for as long as any HIGH alert stands, which
    is an investment-policy decision and not this one."""
    gate = _portfolio_risk_gate(1.0, {"active_high_risk_alerts": ["Concentration Risk"]})
    reason = gate["reason"]
    assert "Risk Advisor first" not in reason
    # Still names the alert, and still points at where to clear it.
    assert "Concentration Risk" in reason
    # The destination must be a page that EXISTS. There is no nav page named
    # "Risk Advisor" — verified against app.py's nav; the real path is
    # 🔗 Risk Analysis → Action Plan. Sending a user to a page name the app
    # does not have is a small fabrication, and it was copied verbatim at two
    # other sites, so pin the correct one rather than just "some pointer".
    assert "Risk Analysis" in reason
    assert "Risk Advisor" not in reason
    # But offers a way to PROCEED, like its three siblings do.
    assert " or " in reason
    # Not the sector concern's exact affordance: the two commonly co-occur and
    # are joined into one string, so identical wording read as two independent
    # halvings.
    assert "half-size" not in reason


def test_no_soft_concern_reads_as_a_blocking_precondition():
    """The CLASS, not the one string. Every soft concern rides on a card whose
    action stays ENTER_NOW, so each must state its condition and then offer a
    way to proceed — the pattern the three original siblings established
    ("consider a half-size entry", "use conservative sizing", "pick the
    higher-conviction setup, or wait a day"). A bare imperative here silently
    contradicts the recommendation it is attached to.

    HONEST SCOPE (narrowed after Opus review, 2026-08-28). This is a VOCABULARY
    proxy, not the invariant its name suggests. It genuinely regresses the bug
    it was written for — the old copy contained none of these words, verified by
    mutation — and it survives a rewrite of the wording, so it is not a plain
    change-detector. But it does NOT prove the class: "reduce exposure or
    de-risk first." and "Consider closing the position first." are both flat
    preconditions that would PASS. The invariant is not lexically testable in
    either direction — the current copy itself contains "before opening" — so a
    negative-keyword check would be equally brittle.

    Claiming more than this would make it the thing it is guarding against: a
    test that reads as a ratchet while proving something weaker."""
    _AFFORDANCES = ("consider", "conservative", "half-size", " or ")
    cases = {
        "sector":      {"sector_of_ticker": "Tech", "sector_weight_pct": SECTOR_ELEVATED},
        "beta":        {"portfolio_beta": PORTFOLIO_BETA_ELEVATED + 0.01},
        "high_alerts": {"active_high_risk_alerts": ["Concentration Risk"]},
        "grow_today":  {"sector_of_ticker": "Energy", "grow_today_sectors": {"Energy"}},
    }
    for label, ctx in cases.items():
        gate = _portfolio_risk_gate(TICKER_BETA_HIGH + 0.01, ctx)
        assert gate is not None, f"{label} produced no gate — test premise is stale"
        assert gate["severity"] == "soft", f"{label} is not soft; re-check this test"
        reason = gate["reason"].lower()
        assert any(a in reason for a in _AFFORDANCES), (
            f"{label} soft concern offers no way to proceed: {gate['reason']!r}"
        )


def test_gate_soft_same_sector_as_grow_today():
    ctx = {"sector_of_ticker": "Energy", "grow_today_sectors": {"Energy"}}
    gate = _portfolio_risk_gate(1.0, ctx)
    assert gate is not None
    assert gate["severity"] == "soft"


def test_gate_all_clear_returns_none():
    ctx = {
        "sector_weight_pct": 5.0, "sector_of_ticker": "Technology",
        "portfolio_beta": 0.9, "active_high_risk_alerts": [],
        "grow_today_sectors": set(),
    }
    assert _portfolio_risk_gate(1.0, ctx) is None


def test_gate_hard_breach_takes_priority_over_soft_concerns():
    # Sector at hard ceiling AND beta elevated -- must return the hard breach,
    # not merge both into a "soft" bucket.
    ctx = {
        "sector_weight_pct": 40.0, "sector_of_ticker": "Technology",
        "portfolio_beta": 1.35,
    }
    gate = _portfolio_risk_gate(1.6, ctx)
    assert gate["severity"] == "hard"
    assert gate["kind"] == "sector"


# ─── build_watchlist_recommendation — action classification ─────────────────

def _base_data(**overrides):
    data = {
        "total": 70.0,
        "rec": {"label": "Buy"},
        "current_price": 100.0,
        "entry_lo": 95.0,
        "entry_hi": 100.0,
        "stop": 90.0,
        "targets": {"base": 130.0},
        "earnings": None,
    }
    data.update(overrides)
    return data


def test_remove_on_low_score():
    rec = build_watchlist_recommendation("XYZ", _base_data(total=30.0))
    assert rec["action"] == "REMOVE"
    assert rec["priority"] == "HIGH"


def test_remove_card_score_never_rounds_up_to_the_hold_floor():
    # 43.7 is below COMPOSITE_HOLD (44); ":.0f" printed "44 — below the 44 threshold".
    from stock_analyzer.constants import COMPOSITE_HOLD
    score = COMPOSITE_HOLD - 0.3
    rec = build_watchlist_recommendation("XYZ", _base_data(total=score))
    assert rec["action"] == "REMOVE"
    text = " ".join(rec["conditions_missing"])
    assert f"Score {score:.1f}/100 — below the {COMPOSITE_HOLD:.0f} threshold" in text
    assert f"Score {COMPOSITE_HOLD:.0f}/100" not in text


# ─── Data-availability gate (2026-08-04 audit finding) ───────────────────────

def test_data_unavailable_withholds_instead_of_remove():
    """A low fabricated score with fundamentals unavailable must NOT issue a
    REMOVE call — it's a data outage, not a broken thesis."""
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(total=30.0, fundamentals_available=False)
    )
    assert rec["action"] == "DATA_UNAVAILABLE"
    assert rec["priority"] == "MEDIUM"


def test_data_unavailable_withholds_instead_of_enter_now():
    """A high fabricated score with valuation unavailable must NOT issue an
    ENTER_NOW call — same failure mode, other pillar."""
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(total=80.0, val_available=False)
    )
    assert rec["action"] == "DATA_UNAVAILABLE"


def test_data_available_both_flags_true_scores_normally():
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(total=30.0, fundamentals_available=True, val_available=True)
    )
    assert rec["action"] == "REMOVE"


def test_data_availability_flags_default_true_for_legacy_bundles():
    """Bundles built before this fix have neither key — must not be gated."""
    rec = build_watchlist_recommendation("XYZ", _base_data(total=30.0))
    assert rec["action"] == "REMOVE"


def test_remove_on_sell_signal_even_with_decent_score():
    rec = build_watchlist_recommendation("XYZ", _base_data(total=50.0, rec={"label": "Sell"}))
    assert rec["action"] == "REMOVE"


def test_remove_on_strong_sell_signal():
    rec = build_watchlist_recommendation("XYZ", _base_data(total=50.0, rec={"label": "Strong Sell"}))
    assert rec["action"] == "REMOVE"


def test_hold_off_earnings_when_imminent_and_score_good():
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(total=60.0, earnings="2026-08-01")
    )
    # today is mocked implicitly via _today_et() at call time; use a date
    # comfortably within 7 days by computing dynamically instead:
    from datetime import date, timedelta
    soon = (date.today() + timedelta(days=3)).isoformat()
    rec = build_watchlist_recommendation("XYZ", _base_data(total=60.0, earnings=soon))
    assert rec["action"] == "HOLD_OFF_EARNINGS"


def test_enter_now_when_all_conditions_align():
    rec = build_watchlist_recommendation("XYZ", _base_data())
    assert rec["action"] == "ENTER_NOW"
    assert rec["portfolio_caution"] is None


def test_enter_now_downgrades_to_near_entry_on_hard_portfolio_breach():
    ctx = {"sector_weight_pct": 40.0, "sector_of_ticker": "Technology"}
    rec = build_watchlist_recommendation("XYZ", _base_data(), portfolio_ctx=ctx)
    assert rec["action"] == "NEAR_ENTRY"
    assert rec["portfolio_caution"] is not None
    assert "35" in rec["portfolio_caution"] or "%" in rec["portfolio_caution"]


def test_enter_now_keeps_action_but_adds_soft_caution():
    ctx = {"sector_weight_pct": 27.0, "sector_of_ticker": "Technology"}
    rec = build_watchlist_recommendation("XYZ", _base_data(), portfolio_ctx=ctx)
    assert rec["action"] == "ENTER_NOW"
    assert rec["portfolio_caution"] is not None


def test_enter_now_never_files_a_soft_caution_as_a_pending_condition():
    """A soft concern is NOT an unmet condition — this branch is reached
    precisely because every condition passed, and the card says so in its own
    summary ("All conditions align for opening a position") and its action
    ("READY TO ENTER").

    It used to put the same caution string into conditions_missing as well, so
    the renderer filed it under "⏳ Conditions pending" beside both of those
    claims. Three statements from one branch, two contradicting the third.
    Seen on a production screenshot 2026-08-28.

    The caution is NOT lost: portfolio_caution carries the identical text into
    an amber banner above, which is the more prominent of the two surfaces."""
    ctx = {"sector_weight_pct": SECTOR_ELEVATED + 2.0, "sector_of_ticker": "Technology"}
    rec = build_watchlist_recommendation("XYZ", _base_data(), portfolio_ctx=ctx)
    assert rec["action"] == "ENTER_NOW"
    assert rec["conditions_missing"] == []
    # Still disclosed, just once and in the right place. Pins the sector FIGURE:
    # `or "%" in ...` would be near-tautological, since 3 of the 4 soft strings
    # contain a percent sign.
    assert rec["portfolio_caution"]
    assert f"{SECTOR_ELEVATED + 2.0:.0f}" in rec["portfolio_caution"]


def test_a_downgraded_card_DOES_still_list_its_blocker():
    """The mirror of the test above — proof the fix was scoped to the branch
    where the claim was false, not applied blindly. A HARD breach genuinely IS
    an unmet condition, so NEAR_ENTRY must keep populating conditions_missing;
    emptying it there would hide the reason the call was downgraded."""
    ctx = {"sector_weight_pct": SECTOR_CEILING + 5.0, "sector_of_ticker": "Technology"}
    rec = build_watchlist_recommendation("XYZ", _base_data(), portfolio_ctx=ctx)
    assert rec["action"] == "NEAR_ENTRY"
    assert rec["conditions_missing"], "a downgraded card must say what blocked it"
    # Assert WHAT it says, not merely that something is there — a non-empty
    # check would still pass if the blocker text were replaced by something
    # unrelated, which is the very failure this test claims to guard.
    assert any("Portfolio fit" in c for c in rec["conditions_missing"])


def test_enter_now_requires_validated_rr_not_just_present_price():
    # No target price at all -> rr stays None -> ENTER_NOW's rr gate fails,
    # so this must NOT enter even though score/zone conditions are met.
    rec = build_watchlist_recommendation("XYZ", _base_data(targets={}))
    assert rec["action"] != "ENTER_NOW"


def test_near_entry_in_zone_missing_target_gets_distinct_copy_not_approaching():
    # Regression test for the 2026-07-27 flagged UX gap (fixed 2026-07-28):
    # price is ALREADY inside the zone (entry_lo=95 <= 100 <= entry_hi=100)
    # but there's no target price at all, so rr stays None and ENTER_NOW's
    # gate fails. The generic NEAR_ENTRY "Approaching Entry Zone (+0.0% above
    # zone)" copy was actively misleading here -- price isn't approaching
    # anything, it already arrived; the real blocker is the missing target.
    rec = build_watchlist_recommendation("XYZ", _base_data(targets={}))
    assert rec["action"] == "NEAR_ENTRY"
    assert rec["title"] == "XYZ — R:R Not Validated (No Price Target)"
    assert "no validated price target" in rec["summary"]


def test_near_entry_in_zone_low_rr_gets_distinct_copy_not_approaching():
    # Same distinct-copy branch, but the target price IS known -- R:R is just
    # below the RR_ENTRY_MIN floor rather than missing entirely.
    rec = build_watchlist_recommendation("XYZ", _base_data(targets={"base": 115.0}))
    # base=115, price=100, stop=90 -> rr = (115-100)/(100-90) = 1.5 < RR_ENTRY_MIN(2.0)
    assert rec["action"] == "NEAR_ENTRY"
    assert rec["title"] == "XYZ — R:R Below 2:1 at Today's Price"
    assert "1.5" in rec["summary"]
    assert "below the 2:1 minimum" in rec["summary"]


def test_near_entry_in_zone_rr_just_below_min_does_not_round_up_to_min():
    # base=119.7 -> rr = 1.97: must print 1.97, never "2.0:1 ... below the 2:1".
    rec = build_watchlist_recommendation("XYZ", _base_data(targets={"base": 119.7}))
    assert rec["action"] == "NEAR_ENTRY"
    assert "1.97:1" in rec["summary"]
    assert "2.0:1" not in rec["summary"]


def test_near_entry_in_zone_low_rr_prints_one_decimal_when_unambiguous():
    rec = build_watchlist_recommendation("XYZ", _base_data(targets={"base": 115.0}))
    assert "1.5:1" in rec["summary"]


def test_near_entry_generic_approaching_copy_unaffected_when_out_of_zone():
    # The distinct in-zone branch must NOT swallow the ordinary "price above
    # zone, R:R would be fine if you were at the right price" case.
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(current_price=105.0, entry_lo=90.0, entry_hi=100.0)
    )
    assert rec["action"] == "NEAR_ENTRY"
    # B3 C2: the card states the call (not an entry today), not a pullback hint
    assert "Not an Entry Today" in rec["title"]


def test_near_entry_when_price_moderately_above_zone():
    # price 5% above entry_hi of 100 -> pct_above=5, not near_zone (<= WATCHLIST_NEAR_ZONE_PCT, 3) but <= WATCHLIST_APPROACHING_ZONE_PCT (8)
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(current_price=105.0, entry_lo=90.0, entry_hi=100.0)
    )
    assert rec["action"] == "NEAR_ENTRY"


# ─── Entry-zone proximity boundaries (named 2026-10-28, values unchanged) ────
# _pct_from_entry does not round: (price - hi) / hi * 100. With hi=100 the
# prices 103.0 / 108.0 give exactly 3.0 / 8.0 in float, so "exactly" is real.

def test_zone_proximity_constant_values_pinned():
    assert WATCHLIST_NEAR_ZONE_PCT == 3.0
    assert WATCHLIST_APPROACHING_ZONE_PCT == 8.0


def test_near_zone_boundary_enter_now_at_exactly_3pct_above():
    assert _pct_from_entry(103.0, 100.0) == WATCHLIST_NEAR_ZONE_PCT
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(current_price=103.0, entry_lo=90.0, entry_hi=100.0))
    assert rec["action"] == "ENTER_NOW"


def test_near_zone_boundary_not_enter_now_just_above_3pct():
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(current_price=103.01, entry_lo=90.0, entry_hi=100.0))
    assert rec["action"] != "ENTER_NOW"
    assert rec["action"] == "NEAR_ENTRY"


def test_approaching_boundary_near_entry_at_exactly_8pct_above():
    assert _pct_from_entry(108.0, 100.0) == WATCHLIST_APPROACHING_ZONE_PCT
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(current_price=108.0, entry_lo=90.0, entry_hi=100.0))
    assert rec["action"] == "NEAR_ENTRY"
    assert "within 8% of entry zone" in " ".join(rec["conditions_met"])


def test_approaching_boundary_not_near_entry_just_above_8pct():
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(current_price=108.01, entry_lo=90.0, entry_hi=100.0))
    assert rec["action"] != "NEAR_ENTRY"


# ─── Gate Suppression Ledger fields (roadmap B2, 2026-09-13) ─────────────────
# `suppression_kind`/`gate_value`/`gate_threshold` are additive card fields
# consumed by gate_ledger.build_watchlist_suppression_rows. The single most
# important invariant here: the ORDINARY "approaching zone" NEAR_ENTRY card
# (no R:R involved) must NEVER carry a suppression_kind — only the hard
# portfolio-breach (G-05/G-06) and in-zone-R:R (G-13) branches do.

def test_ordinary_enter_now_card_has_no_suppression_kind():
    rec = build_watchlist_recommendation("XYZ", _base_data())
    assert rec["action"] == "ENTER_NOW"
    assert rec["suppression_kind"] is None
    assert rec["gate_value"] is None
    assert rec["gate_threshold"] is None


def test_approaching_zone_near_entry_card_has_no_suppression_kind():
    """LOAD-BEARING: the approaching-zone branch (watchlist_advisor.py NEAR ENTRY block,
    `pct_above <= WATCHLIST_APPROACHING_ZONE_PCT` (8), no R:R involved) emits action=NEAR_ENTRY but must NEVER
    be mistaken for a G-13 downgrade — it is a plain price-distance state,
    not a suppression. A gate_ledger builder that inferred a row from
    action=="NEAR_ENTRY" alone (without also checking suppression_kind) would
    wrongly record a G-13 row here every single day this branch fires."""
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(current_price=105.0, entry_lo=90.0, entry_hi=100.0)
    )
    assert rec["action"] == "NEAR_ENTRY"
    # B3 C2: the card states the call (not an entry today), not a pullback hint
    assert "Not an Entry Today" in rec["title"]
    assert rec["suppression_kind"] is None
    assert rec["gate_value"] is None
    assert rec["gate_threshold"] is None


def test_g13_in_zone_low_rr_card_carries_suppression_kind_rr():
    rec = build_watchlist_recommendation("XYZ", _base_data(targets={"base": 115.0}))
    assert rec["action"] == "NEAR_ENTRY"
    assert rec["title"] == "XYZ — R:R Below 2:1 at Today's Price"
    assert rec["suppression_kind"] == "rr"
    assert rec["gate_value"] == pytest.approx(1.5)   # (115-100)/(100-90)
    from stock_analyzer.constants import RR_ENTRY_MIN
    assert rec["gate_threshold"] == pytest.approx(RR_ENTRY_MIN)


def test_g13_in_zone_missing_target_card_carries_suppression_kind_rr():
    rec = build_watchlist_recommendation("XYZ", _base_data(targets={}))
    assert rec["action"] == "NEAR_ENTRY"
    assert rec["suppression_kind"] == "rr"
    assert rec["gate_value"] is None   # rr stays None -- no target at all


def test_g05_sector_hard_breach_card_carries_suppression_kind_sector():
    ctx = {"sector_weight_pct": 40.0, "sector_of_ticker": "Technology"}
    rec = build_watchlist_recommendation("XYZ", _base_data(), portfolio_ctx=ctx)
    assert rec["action"] == "NEAR_ENTRY"
    assert rec["suppression_kind"] == "sector"
    assert rec["gate_value"] == pytest.approx(40.0)
    assert rec["gate_threshold"] == pytest.approx(SECTOR_CEILING)


def test_g05_sector_at_exact_ceiling_fires_but_elevated_does_not():
    """Boundary: SECTOR_CEILING (35.0, hard) fires the downgrade;
    SECTOR_ELEVATED (25.0, soft) keeps ENTER_NOW with a caution only —
    the roadmap B2 framing correction (§8a) pins this distinction."""
    ctx_hard = {"sector_weight_pct": SECTOR_CEILING, "sector_of_ticker": "Technology"}
    rec_hard = build_watchlist_recommendation("XYZ", _base_data(), portfolio_ctx=ctx_hard)
    assert rec_hard["action"] == "NEAR_ENTRY"
    assert rec_hard["suppression_kind"] == "sector"

    ctx_soft = {"sector_weight_pct": SECTOR_ELEVATED, "sector_of_ticker": "Technology"}
    rec_soft = build_watchlist_recommendation("XYZ", _base_data(), portfolio_ctx=ctx_soft)
    assert rec_soft["action"] == "ENTER_NOW"
    assert rec_soft["suppression_kind"] is None


def test_g06_beta_hard_breach_card_carries_suppression_kind_beta():
    ctx = {"portfolio_beta": 1.5}   # > PORTFOLIO_BETA_CEILING (1.4)
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(risk_metrics={"beta": 2.0}), portfolio_ctx=ctx
    )  # ticker_beta 2.0 > TICKER_BETA_CRITICAL (1.8)
    assert rec["action"] == "NEAR_ENTRY"
    assert rec["suppression_kind"] == "beta"
    # Decided 2026-09-13 (§8d.2): store the ticker-beta leg only; the
    # portfolio-beta leg stays narrated in `reason`/`portfolio_caution` text.
    assert rec["gate_value"] == pytest.approx(2.0)
    from stock_analyzer.constants import TICKER_BETA_CRITICAL
    assert rec["gate_threshold"] == pytest.approx(TICKER_BETA_CRITICAL)


def test_g06_beta_both_legs_required_ticker_beta_alone_not_enough():
    """Compound gate: portfolio beta alone over ceiling, but ticker beta at
    exactly the critical threshold (not strictly above) -- must NOT fire."""
    ctx = {"portfolio_beta": 1.5}
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(risk_metrics={"beta": 1.8}), portfolio_ctx=ctx
    )  # ticker_beta == TICKER_BETA_CRITICAL (1.8), not > -- gate uses strict >
    assert rec["suppression_kind"] is None


def test_g06_beta_both_legs_required_portfolio_beta_alone_not_enough():
    """Compound gate: ticker beta over critical, but portfolio beta at
    exactly the ceiling (not strictly above) -- must NOT fire."""
    ctx = {"portfolio_beta": PORTFOLIO_BETA_CEILING}
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(risk_metrics={"beta": 2.0}), portfolio_ctx=ctx
    )
    assert rec["suppression_kind"] is None


# ─── Hole 1 fix: sector_classified / sector_label_source (D1/D2, 2026-09-30) ─
# sector_gate_spec.md — the Watchlist sector ceiling used to sum the RAW
# provider sector label against port_df["Sector"], which is curated via
# portfolio.resolve_sector, so a mapped name's weight landed in the wrong
# bucket and the hard >= SECTOR_CEILING downgrade could never fire.

def test_sector_classified_false_downgrades_with_kind_sector_unknown():
    ctx = {"sector_classified": False, "sector_weight_pct": 0.0}
    rec = build_watchlist_recommendation("XYZ", _base_data(), portfolio_ctx=ctx)
    assert rec["action"] == "NEAR_ENTRY"
    assert rec["suppression_kind"] == "sector_unknown"
    assert rec["gate_value"] is None
    assert rec["gate_threshold"] == pytest.approx(SECTOR_CEILING)


def test_sector_unknown_card_never_claims_a_breach_or_advises_a_position():
    """Review FIX-FIRST 2026-09-30: the unknown-sector downgrade reused the
    breach card ("would breach a portfolio risk limit", "trim the
    over-concentrated sector", "open ... a small half/quarter position").
    Nothing was breached, and owner decision D1 is "not recommended today"."""
    ctx = {"sector_classified": False, "sector_weight_pct": 0.0}
    rec = build_watchlist_recommendation("XYZ", _base_data(), portfolio_ctx=ctx)
    text = " ".join(str(rec.get(k) or "") for k in ("title", "summary", "detail")).lower()
    for banned in ("would breach", "limit breached", "trim", "half", "quarter", "small position", "portfolio fit blocks"):
        assert banned not in text, banned
    assert "couldn't run" in text


def test_sector_classified_true_does_not_trigger_unknown_gate():
    ctx = {"sector_classified": True, "sector_weight_pct": 5.0, "sector_of_ticker": "Energy"}
    rec = build_watchlist_recommendation("XYZ", _base_data(), portfolio_ctx=ctx)
    assert rec["action"] == "ENTER_NOW"
    assert rec["suppression_kind"] is None


def test_sector_classified_default_true_for_legacy_callers():
    """A ctx with no sector_classified key at all (every pre-this-change
    caller/test) must be completely unaffected -- default True."""
    ctx = {"sector_weight_pct": 5.0, "sector_of_ticker": "Energy"}
    rec = build_watchlist_recommendation("XYZ", _base_data(), portfolio_ctx=ctx)
    assert rec["action"] == "ENTER_NOW"
    assert rec["suppression_kind"] is None


def test_sector_unknown_not_in_watchlist_kind_ledger_map():
    """gate_ledger._WATCHLIST_KIND deliberately has no 'sector_unknown' entry
    -- it's a data abstention, not a ledgered policy gate ('never guess a gate
    id'). build_watchlist_suppression_rows must therefore emit NO row for it."""
    from stock_analyzer.gate_ledger import build_watchlist_suppression_rows, _WATCHLIST_KIND
    assert "sector_unknown" not in _WATCHLIST_KIND

    ctx = {"sector_classified": False}
    rec = build_watchlist_recommendation("XYZ", _base_data(), portfolio_ctx=ctx)
    assert rec["suppression_kind"] == "sector_unknown"
    rows = build_watchlist_suppression_rows(
        [rec], rec_date="2026-09-30", source="app", sector_by_ticker={"XYZ": "Other"}
    )
    assert rows == []


def test_regression_old_raw_ctx_weight_zero_gives_enter_now_helper_ctx_differs():
    """Pins the bug this fix closes: the OLD raw-provider-label path summed a
    mapped ticker's weight against the WRONG bucket, landing at weight 0.0 and
    letting ENTER_NOW through even at a real sector breach. The NEW helper
    (sector_fit.sector_gate_context, exercised via headless/app callers) feeds
    the CORRECT curated weight and must downgrade instead."""
    _raw_ctx = {"sector_weight_pct": 0.0, "sector_of_ticker": "Technology"}
    raw_rec = build_watchlist_recommendation("XYZ", _base_data(), portfolio_ctx=_raw_ctx)
    assert raw_rec["action"] == "ENTER_NOW"

    _helper_ctx = {
        "sector_weight_pct": SECTOR_CEILING, "sector_of_ticker": "Semiconductors",
        "sector_classified": True, "sector_label_source": "curated",
    }
    helper_rec = build_watchlist_recommendation("XYZ", _base_data(), portfolio_ctx=_helper_ctx)
    assert helper_rec["action"] == "NEAR_ENTRY"
    assert helper_rec["suppression_kind"] == "sector"


# ─── Grow-overlap soft caution must never match UNCLASSIFIED_SECTOR/"" ───────

def test_grow_overlap_fires_for_a_real_classified_sector():
    ctx = {"sector_of_ticker": "Semiconductors", "grow_today_sectors": {"Semiconductors"}}
    gate = _portfolio_risk_gate(1.0, ctx)
    assert gate is not None
    assert gate["severity"] == "soft"
    assert "Semiconductors" in gate["reason"]


def test_grow_overlap_never_fires_on_blank_sector_vs_other_bucket():
    from stock_analyzer.constants import UNCLASSIFIED_SECTOR
    ctx = {"sector_of_ticker": "", "grow_today_sectors": {UNCLASSIFIED_SECTOR}}
    gate = _portfolio_risk_gate(1.0, ctx)
    assert gate is None


def test_grow_overlap_never_fires_when_sector_of_ticker_is_unclassified():
    from stock_analyzer.constants import UNCLASSIFIED_SECTOR
    ctx = {"sector_of_ticker": UNCLASSIFIED_SECTOR, "grow_today_sectors": {UNCLASSIFIED_SECTOR}}
    gate = _portfolio_risk_gate(1.0, ctx)
    assert gate is None


# ─── D2: soft caption when the sector came from the provider label only ─────

def test_d2_caption_appears_for_provider_label_source():
    ctx = {
        "sector_weight_pct": 5.0, "sector_of_ticker": "Industrials",
        "sector_label_source": "provider",
    }
    gate = _portfolio_risk_gate(1.0, ctx)
    assert gate is not None
    assert gate["severity"] == "soft"
    assert "provider label" in gate["reason"]
    assert "Industrials" in gate["reason"]
    assert "curated sector map" in gate["reason"]


def test_d2_caption_absent_for_curated_label_source():
    ctx = {
        "sector_weight_pct": 5.0, "sector_of_ticker": "Semiconductors",
        "sector_label_source": "curated",
    }
    gate = _portfolio_risk_gate(1.0, ctx)
    assert gate is None, "a curated-only classification must carry no D2 caption"


def test_d2_caption_absent_when_label_source_key_missing():
    """Legacy callers that never set sector_label_source must be unaffected."""
    ctx = {"sector_weight_pct": 5.0, "sector_of_ticker": "Technology"}
    gate = _portfolio_risk_gate(1.0, ctx)
    assert gate is None


def test_wait_entry_when_price_far_above_zone():
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(current_price=120.0, entry_lo=90.0, entry_hi=100.0)
    )
    assert rec["action"] == "WAIT_ENTRY"


def test_wait_catalyst_for_middling_score():
    rec = build_watchlist_recommendation("XYZ", _base_data(total=50.0))
    assert rec["action"] == "WAIT_CATALYST"


def test_readiness_pct_is_higher_for_enter_now_than_wait_catalyst():
    enter = build_watchlist_recommendation("XYZ", _base_data())
    wait = build_watchlist_recommendation("XYZ", _base_data(total=50.0))
    assert enter["readiness_pct"] > wait["readiness_pct"]


def test_conditions_missing_never_contains_empty_strings():
    # _card() filters falsy entries out of conditions_met/conditions_missing
    rec = build_watchlist_recommendation("XYZ", _base_data())
    assert all(c for c in rec["conditions_met"])
    assert all(c for c in rec["conditions_missing"])


# ─── sort_key_for_action ──────────────────────────────────────────────────────

def test_sort_key_puts_enter_now_first():
    assert sort_key_for_action("ENTER_NOW") == 0


def test_sort_key_puts_near_entry_second():
    # Rank is relational, not absolute: ENTRY_HELD (shared-entry-check chunk 3)
    # sits between ENTER_NOW and NEAR_ENTRY, so NEAR_ENTRY is no longer rank 1.
    assert (sort_key_for_action("ENTER_NOW") < sort_key_for_action("ENTRY_HELD")
            < sort_key_for_action("NEAR_ENTRY") < sort_key_for_action("REMOVE"))


def test_sort_key_ranks_enter_now_ahead_of_remove_and_hold_off():
    # The watchlist page's actionability fix: opportunities must outrank
    # thesis-broken/earnings-hold in the default display order.
    assert sort_key_for_action("ENTER_NOW") < sort_key_for_action("REMOVE")
    assert sort_key_for_action("ENTER_NOW") < sort_key_for_action("HOLD_OFF_EARNINGS")
    assert sort_key_for_action("NEAR_ENTRY") < sort_key_for_action("REMOVE")
    assert sort_key_for_action("NEAR_ENTRY") < sort_key_for_action("HOLD_OFF_EARNINGS")


def test_sort_key_orders_remove_ahead_of_hold_off_earnings():
    assert sort_key_for_action("REMOVE") < sort_key_for_action("HOLD_OFF_EARNINGS")


def test_sort_key_orders_hold_off_ahead_of_wait_states():
    assert sort_key_for_action("HOLD_OFF_EARNINGS") < sort_key_for_action("WAIT_ENTRY")
    assert sort_key_for_action("HOLD_OFF_EARNINGS") < sort_key_for_action("WAIT_CATALYST")


def test_sort_key_orders_wait_entry_ahead_of_wait_catalyst():
    assert sort_key_for_action("WAIT_ENTRY") < sort_key_for_action("WAIT_CATALYST")


def test_sort_key_unknown_action_sorts_last():
    known_ranks = [
        sort_key_for_action(a)
        for a in (
            "ENTER_NOW", "NEAR_ENTRY", "REMOVE",
            "HOLD_OFF_EARNINGS", "WAIT_ENTRY", "WAIT_CATALYST",
        )
    ]
    assert sort_key_for_action("SOMETHING_UNRECOGNIZED") > max(known_ranks)


# ── The advisor must not claim a UI affordance exists (2026-08-28) ───────────
# The ENTER NOW copy used to end "Use the position sizing below to calibrate
# shares" — but that panel is WITHHELD whenever the portfolio value is unknown
# (F-261 refuses to size against a book it cannot measure), so a cold session
# was told to use something that was not on screen. Verified live from an owner
# screenshot. An advisor cannot see its own renderer; the concrete pointer now
# lives at the render layer, gated on the panel actually having rendered.

def _emitted_strings():
    """String CONSTANTS from the module AST, not a grep of the file.

    Deliberate: the comment explaining this fix necessarily contains the old
    phrase, and a substring search over the source could be made to pass or
    fail by that comment alone. Python `#` comments are absent from the AST.
    (Docstrings ARE ast.Constant nodes, so the explanation must stay a comment.)
    """
    import ast
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent
    src = (root / "stock_analyzer" / "watchlist_advisor.py").read_text(encoding="utf-8")
    return [n.value for n in ast.walk(ast.parse(src))
            if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def test_no_emitted_string_points_at_a_ui_element():
    joined = " ".join(_emitted_strings()).lower()
    for phrase in ("sizing below", "the panel below", "see below to calibrate"):
        assert phrase not in joined, phrase


def test_the_imperative_is_still_issued():
    """The app decides, it does not inform — removing the false pointer must
    not soften the call itself."""
    assert any("Open the position" in s for s in _emitted_strings())


# ─── deterioration_warning — warn-only pre-purchase disclosure ───────────────
# 2026-09-16, ENVA incident follow-on to the 2026-09-11 ON/F-39i Grow Today
# fix: Watchlist's ENTER_NOW had zero visibility into what exit_advisor would
# already say about a candidate's own chart. This block proves the disclosure
# fires on a genuinely bad chart, stays silent on a healthy/missing one, never
# changes the action/score/rr, and is scoped to the clean ENTER_NOW branch only.

def _det_df():
    """80-bar flat-then-crash — an ENVA-shape fixture: ~23% drawdown from a
    still-in-window peak (~$130) down to the current price ($100), ending
    below its 50-day trend MA. Real depth + a broken trend, not a trivial
    1-bar wiggle — this is exactly the shape the deep-drawdown EXIT shortcut
    exists for (classify_deterioration_tier: dd_from_peak_pct >= exit_floor
    AND trend_broken_now, no multi-session confirmation required).

    Crucially: with the OLD code (pre-this-change), build_watchlist_recommendation
    never even looked at `data["df"]` on the ENTER_NOW branch — this exact
    fixture would have produced action=ENTER_NOW with NO warning at all, the
    same blind spot the real ENVA trade fell into. That is what this fixture
    is chosen to prove is now closed.
    """
    import pandas as pd
    head = [130.0] * 70
    tail = [125.0, 120.0, 115.0, 110.0, 105.0, 102.0, 100.0, 100.0, 100.0, 100.0]
    close = pd.Series([float(c) for c in head + tail])
    sma = close.rolling(DETERIORATION_TREND_MA).mean()
    return pd.DataFrame({"Close": close, f"SMA_{DETERIORATION_TREND_MA}": sma})


def test_enter_now_deteriorating_chart_gets_warning_but_still_enters():
    """The core warn-only guarantee: a genuinely deteriorating candidate chart
    must still return ENTER_NOW (never suppressed), annotated with a non-None
    deterioration_warning."""
    rec = build_watchlist_recommendation("XYZ", _base_data(df=_det_df()))
    assert rec["action"] == "ENTER_NOW"
    assert rec["deterioration_warning"] is not None
    assert "XYZ" in rec["deterioration_warning"]
    assert "own recent price action" in rec["deterioration_warning"]
    # No markdown/math-mode leakage — plain text safe for both st.caption()
    # and an escaped HTML email context.
    assert "**" not in rec["deterioration_warning"]
    assert "$" not in rec["deterioration_warning"]


def test_enter_now_healthy_chart_has_no_warning():
    """A healthy/rising df on an otherwise-identical ENTER_NOW candidate must
    not trigger the disclosure — proves this isn't a blanket caption. Ends
    exactly at _base_data's current_price (100.0) via a monotonic rise, so
    the peak equals the current price (no drawdown at all) and the trend MA
    sits below it (trend not broken) — the genuinely healthy case, on the
    SAME price basis the deteriorating fixture above uses."""
    import pandas as pd
    close = pd.Series([80.0 + (100.0 - 80.0) * i / 79 for i in range(80)])
    healthy_df = pd.DataFrame({"Close": close, f"SMA_{DETERIORATION_TREND_MA}": close.rolling(DETERIORATION_TREND_MA).mean()})
    rec = build_watchlist_recommendation("XYZ", _base_data(df=healthy_df))
    assert rec["action"] == "ENTER_NOW"
    assert rec["deterioration_warning"] is None


def test_enter_now_missing_df_has_no_warning_and_does_not_raise():
    """No `df` key at all (the shape of every pre-existing test fixture in
    this file) must fail safe to no warning, not an exception — and must not
    change the action. Regression guard for the whole pre-existing suite."""
    rec = build_watchlist_recommendation("XYZ", _base_data())  # no "df" key
    assert rec["action"] == "ENTER_NOW"
    assert rec["deterioration_warning"] is None


def test_enter_now_df_missing_trend_column_has_no_warning_and_does_not_raise():
    """`df` present but missing the SMA_<DETERIORATION_TREND_MA> trend column
    candidate_deterioration_flag needs — assess_holding's own guard must
    degrade to no signal, not raise."""
    import pandas as pd
    df_no_ma = pd.DataFrame({"Close": [100.0] * 80})   # no SMA_50 column
    rec = build_watchlist_recommendation("XYZ", _base_data(df=df_no_ma))
    assert rec["action"] == "ENTER_NOW"
    assert rec["deterioration_warning"] is None


def test_remove_card_never_carries_a_deterioration_warning():
    """Scope isolation: REMOVE must not compute/carry the warning even when
    given the same deteriorating df fixture used to prove the ENTER_NOW case."""
    rec = build_watchlist_recommendation("XYZ", _base_data(total=30.0, df=_det_df()))
    assert rec["action"] == "REMOVE"
    assert rec.get("deterioration_warning") is None


def test_hold_off_earnings_card_never_carries_a_deterioration_warning():
    from datetime import date, timedelta
    soon = (date.today() + timedelta(days=3)).isoformat()
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(total=60.0, earnings=soon, df=_det_df())
    )
    assert rec["action"] == "HOLD_OFF_EARNINGS"
    assert rec.get("deterioration_warning") is None


def test_data_unavailable_card_never_carries_a_deterioration_warning():
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(total=30.0, fundamentals_available=False, df=_det_df())
    )
    assert rec["action"] == "DATA_UNAVAILABLE"
    assert rec.get("deterioration_warning") is None


def test_hard_breach_downgraded_near_entry_never_carries_a_deterioration_warning():
    """The hard-breach downgrade branch is a DIFFERENT return path from the
    clean ENTER_NOW pass-through — it must not carry the warning either, even
    though it is adjacent to the branch that does."""
    ctx = {"sector_weight_pct": 40.0, "sector_of_ticker": "Technology"}
    rec = build_watchlist_recommendation("XYZ", _base_data(df=_det_df()), portfolio_ctx=ctx)
    assert rec["action"] == "NEAR_ENTRY"
    assert rec.get("deterioration_warning") is None


def test_deterioration_warning_uses_enter_now_verdict_phrase():
    """Watchlist's caption must describe its own verdict ('ENTER NOW'), not
    Grow Today's ('a buy') — the two surfaces share the helper, not the wording."""
    rec = build_watchlist_recommendation("XYZ", _base_data(df=_det_df()))
    assert rec["deterioration_warning"] is not None
    assert "rates it ENTER NOW" in rec["deterioration_warning"]


# ─── C3: rr_target_note carries the bundle's targets["base_note"] ───────────

def test_rr_target_note_mirrors_bundle_base_note():
    note = "Base target: Yahoo Finance mean, 31 analysts"
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(targets={"base": 130.0, "base_note": note}))
    assert rec["rr_target_note"] == note
    kw = build_watchlist_recommendation(
        "XYZ", data=_base_data(targets={"base": 130.0, "base_note": note}))
    assert kw["rr_target_note"] == note


def test_rr_target_note_none_when_absent():
    assert build_watchlist_recommendation("XYZ", _base_data())["rr_target_note"] is None
    assert build_watchlist_recommendation(
        "XYZ", _base_data(targets=None))["rr_target_note"] is None


# ─── G-32 C4: Watchlist R:R is unrounded (no 1.995+ -> "2.00") ────────────────

def test_rr_1996_is_not_enter_now_and_is_unrounded():
    # price 100 / stop 90 / target 119.96 -> R:R 1.996 (round(.,2) was 2.0)
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(targets={"base": 119.96}))
    assert rec["action"] != "ENTER_NOW"
    assert rec["rr"] == pytest.approx(1.996)


def test_rr_exactly_two_to_one_still_enter_now_with_float_noise():
    # (384.25, 381.21, 390.33) computes 1.99999999999998 in raw float
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(current_price=384.25, entry_lo=380.0, entry_hi=385.0,
                          stop=381.21, targets={"base": 390.33}))
    assert rec["rr"] == 2.0
    assert rec["action"] == "ENTER_NOW"


def test_rr_none_when_stop_not_below_price():
    rec = build_watchlist_recommendation("XYZ", _base_data(stop=100.0))
    assert rec["rr"] is None
    assert rec["action"] != "ENTER_NOW"


def test_rr_none_when_target_not_above_price():
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(targets={"base": 95.0}))
    assert rec["rr"] is None
    assert rec["action"] != "ENTER_NOW"


# ─── Readiness % partial-credit boundaries (display/sort only) ───────────────
def _readiness(score=40, rr=None, earn_days=None, action="WAIT_CATALYST"):
    # WAIT_CATALYST = +5 action points; baseline below adds those.
    return _card(
        "XYZ", action, score, "Hold", 100.0, 95.0, 100.0, 90.0, rr,
        earn_days, "t", "s", "d", [], [], "i",
    )["readiness_pct"]


def test_readiness_constants_pin_todays_values():
    assert WATCHLIST_READINESS_SCORE_PARTIAL == 55
    assert WATCHLIST_READINESS_RR_PARTIAL == 1.5
    assert WATCHLIST_READINESS_EARN_CLEAR_DAYS == 14
    assert WATCHLIST_READINESS_EARN_NEAR_DAYS == 7


def test_readiness_score_boundaries():
    # earn_days None = +10, action WAIT_CATALYST = +5 -> base 15
    assert _readiness(score=COMPOSITE_BUY) == 15 + 35
    assert _readiness(score=WATCHLIST_READINESS_SCORE_PARTIAL) == 15 + 20
    assert _readiness(score=54.9) == 15 + 10   # still >= COMPOSITE_HOLD
    assert _readiness(score=COMPOSITE_HOLD - 0.1) == 15


def test_readiness_rr_boundaries():
    base = _readiness(rr=None)  # 15
    assert _readiness(rr=RR_ENTRY_MIN) == base + 20
    assert _readiness(rr=1.99) == base + 10
    assert _readiness(rr=1.5) == base + 10
    assert _readiness(rr=1.49) == base


def test_readiness_earnings_boundaries():
    # score 40 (< COMPOSITE_HOLD) so only action (+5) and earnings count
    assert _readiness(earn_days=None) == 5 + 10
    assert _readiness(earn_days=15) == 5 + 10
    assert _readiness(earn_days=14) == 5 + 5
    assert _readiness(earn_days=8) == 5 + 5
    assert _readiness(earn_days=7) == 5


def test_g13_low_rr_ok_pullback_card_text_and_key():
    # price 100, stop 90, base 115 -> rr 1.5; p* = 115 - 2*10 = 95 (-5.0%)
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(targets={"base": 115.0, "base_source": "analyst"}))
    assert rec["action"] == "NEAR_ENTRY"
    assert rec["suppression_kind"] == "rr"
    assert rec["rr_pullback"]["state"] == "ok"
    assert rec["rr_pullback"]["price"] == pytest.approx(95.0)
    assert "about $95.00 (-5.0%)" in rec["summary"]
    assert "Set a price alert at about $95.00" in rec["detail"]
    assert "not a buy order" in rec["detail"]
    assert "analyst target stays put while the stop trails" in rec["detail"]
    assert "Refresh analyst targets" not in rec["detail"]
    assert any("reaches 2:1 at about $95.00" in c for c in rec["conditions_missing"])
    # B3 C2: the zone is no "condition met" (ZoneConditionVacuous): only score and signal
    assert not any("entry zone" in c.lower() for c in rec["conditions_met"])


def test_g13_tiny_pullback_pct_is_not_printed_as_zero():
    # base 119.9 -> rr 1.99; p* = 119.9 - 20 = 99.9 (-0.1%): at the -0.05 cut it prints
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(targets={"base": 119.9, "base_source": "analyst"}))
    assert rec["rr_pullback"]["state"] == "ok"
    assert "(-0.1%)" in rec["summary"]
    # base 119.99 -> p* = 99.99 (-0.01%): under the cut, worded instead
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(targets={"base": 119.99, "base_source": "analyst"}))
    assert rec["rr_pullback"]["state"] == "ok"
    assert "less than 0.1% below today's price" in rec["summary"]
    assert "-0.0%" not in rec["summary"]


def test_g13_low_rr_beyond_stop_text():
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(targets={"base": 105.0, "base_source": "analyst"}))
    assert rec["action"] == "NEAR_ENTRY"
    assert rec["rr_pullback"]["state"] == "beyond_stop"
    assert "past today's stop level" in rec["summary"]
    assert "price alert" not in rec["detail"]


@pytest.mark.parametrize("targets,sentence", [
    ({"base": 115.0, "base_source": "resistance", "analyst_target": 95.0},
     "This name trades at or above its analyst target, so its base target is rebuilt from today's price"),
    ({"base": 115.0, "base_source": "momentum", "analyst_target": 100.0},
     "This name trades at or above its analyst target, so its base target is rebuilt from today's price"),
    ({"base": 115.0, "base_source": "flat", "analyst_target": None},
     "No analyst target qualified for this name, so its base target is rebuilt from today's price"),
    ({"base": 115.0, "base_source": "flat", "analyst_target": 0},
     "No analyst target qualified for this name, so its base target is rebuilt from today's price"),
    ({"base": 115.0},
     "Where this name's base target came from isn't recorded, so no pullback price is shown."),
    ({"base": 115.0, "base_source": ""},
     "Where this name's base target came from isn't recorded, so no pullback price is shown."),
])
def test_g13_non_analyst_target_moves_card(targets, sentence):
    rec = build_watchlist_recommendation("XYZ", _base_data(targets=targets))
    assert rec["action"] == "NEAR_ENTRY"
    assert rec["suppression_kind"] == "rr"
    assert rec["rr_pullback"]["state"] == "target_moves"
    assert rec["rr_pullback"]["price"] is None
    assert sentence in rec["summary"]
    assert "No pullback price is shown for this target type." in rec["detail"]
    assert "trades at or above" not in rec["detail"] and "qualified" not in rec["detail"]
    assert "price alert" not in rec["detail"]
    assert "Refresh analyst targets" not in rec["detail"]
    assert not any("reaches 2:1" in c for c in rec["conditions_missing"])


def test_g13_no_target_keeps_refresh_advice_and_no_pullback():
    rec = build_watchlist_recommendation("XYZ", _base_data(targets={}))
    assert rec["title"] == "XYZ — R:R Not Validated (No Price Target)"
    assert rec["rr_pullback"] is None
    assert "Refresh analyst targets" in rec["detail"]
    assert "today's price" not in rec["detail"]
    assert rec["suppression_kind"] == "rr"


def test_g13_bad_stop_with_target_says_cant_be_computed():
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(stop=100.0, targets={"base": 115.0, "base_source": "analyst"}))
    assert rec["action"] == "NEAR_ENTRY"
    assert rec["rr"] is None
    assert rec["title"] == "XYZ — R:R Can't Be Computed"


# ── WATCHLIST_CONSTRUCTIVE_SCORE (HOLD_OFF_EARNINGS bar, named 2026-10-28) ──

def test_constructive_score_value_pinned():
    from stock_analyzer.constants import WATCHLIST_CONSTRUCTIVE_SCORE, COMPOSITE_BUY
    assert WATCHLIST_CONSTRUCTIVE_SCORE == 55
    # HOLD_OFF precedes ENTER_NOW, so it only shields every entry-eligible
    # name inside the earnings window while this holds.
    assert WATCHLIST_CONSTRUCTIVE_SCORE <= COMPOSITE_BUY


def _earn_in(days):
    from datetime import timedelta
    from stock_analyzer.market_time import today_et
    return (today_et() + timedelta(days=days)).isoformat()


def test_hold_off_earnings_fires_at_constructive_score_boundary():
    rec = build_watchlist_recommendation("XYZ", _base_data(total=55.0, earnings=_earn_in(3)))
    assert rec["action"] == "HOLD_OFF_EARNINGS"


def test_hold_off_earnings_not_below_constructive_score():
    rec = build_watchlist_recommendation("XYZ", _base_data(total=54.9, earnings=_earn_in(3)))
    assert rec["action"] == "WAIT_CATALYST"


def test_remove_card_alert_text_cites_constructive_score():
    rec = build_watchlist_recommendation("XYZ", _base_data(total=30.0))
    assert rec["action"] == "REMOVE"
    assert "recovers above 55 —" in rec["detail"]


# ── G-13 lens split + HOLD_OFF copy below COMPOSITE_BUY (2026-10-29) ──

def test_g13_low_rr_card_uses_low_rr_lens_not_refresh_lens():
    from stock_analyzer.watchlist_advisor import _G13_LOW_RR_LENS
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(targets={"base": 115.0, "base_source": "analyst"}))
    assert rec["title"] == f"XYZ — R:R Below {RR_ENTRY_MIN:g}:1 at Today's Price"
    assert rec["institutional_lens"] == _G13_LOW_RR_LENS
    assert "Refresh the data" not in rec["institutional_lens"]
    assert "requires a real target" not in rec["institutional_lens"]
    assert not any("not validated" in c.lower() for c in rec["conditions_missing"])


def test_g13_no_target_card_keeps_refresh_lens():
    from stock_analyzer.watchlist_advisor import _G13_LENS
    rec = build_watchlist_recommendation("XYZ", _base_data(targets={}))
    assert rec["institutional_lens"] == _G13_LENS
    assert "Refresh the data" in rec["institutional_lens"]


def test_g13_cant_compute_bad_stop_card_does_not_claim_no_target():
    from stock_analyzer.watchlist_advisor import _G13_NO_RR_LENS
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(stop=100.0, targets={"base": 115.0, "base_source": "analyst"}))
    text = " ".join([rec["summary"], rec["detail"]] + list(rec["conditions_missing"]))
    assert "at or below its stop" in text
    assert "no validated price target" not in text
    assert "Refresh analyst targets" not in text
    assert rec["institutional_lens"] == _G13_NO_RR_LENS


def test_g13_cant_compute_no_upside_says_no_room_to_target():
    from stock_analyzer.watchlist_advisor import _G13_NO_RR_LENS
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(targets={"base": 95.0, "base_source": "analyst"}))
    assert rec["title"] == "XYZ — R:R Can't Be Computed"
    assert "no room to the target" in rec["detail"]
    assert rec["institutional_lens"] == _G13_NO_RR_LENS


def test_g13_no_target_card_keeps_no_target_text():
    rec = build_watchlist_recommendation("XYZ", _base_data(targets={}))
    assert "no validated price target" in rec["summary"]
    assert "Refresh analyst targets" in rec["detail"]
    assert rec["conditions_missing"][0].startswith("Risk/reward not validated")


def _hold_off_text(rec):
    return " ".join(
        [rec["title"], rec["summary"], rec["detail"]]
        + list(rec["conditions_met"])
    )


def test_hold_off_at_buy_score_keeps_good_setup_copy():
    rec = build_watchlist_recommendation("XYZ", _base_data(total=70.0, earnings=_earn_in(3)))
    assert rec["action"] == "HOLD_OFF_EARNINGS"
    assert "Good Setup" in rec["title"]
    assert f"clears the {COMPOSITE_BUY:.0f} Buy bar" in rec["summary"]
    assert "Buy threshold" in rec["conditions_met"][0]


def test_hold_off_below_buy_score_does_not_overclaim():
    rec = build_watchlist_recommendation("XYZ", _base_data(total=60.0, earnings=_earn_in(3)))
    assert rec["action"] == "HOLD_OFF_EARNINGS"
    assert "Constructive, But Earnings" in rec["title"]
    txt = _hold_off_text(rec)
    for bad in ("is strong", "is solid", "above threshold"):
        assert bad not in txt
    assert "Buy threshold" in rec["conditions_missing"][0]


def test_hold_off_just_below_buy_never_reads_buy_score():
    rec = build_watchlist_recommendation("XYZ", _base_data(total=64.6, earnings=_earn_in(3)))
    assert rec["action"] == "HOLD_OFF_EARNINGS"
    assert "64.6/100" in rec["summary"]
    assert "65/100" not in _hold_off_text(rec)


def test_score_txt_boundaries():
    from stock_analyzer.watchlist_advisor import _score_txt
    assert _score_txt(70.0) == "70"
    assert _score_txt(64.6) == "64.6"
    assert _score_txt(64.4) == "64"
    assert _score_txt(65.0) == "65"
    assert _score_txt(64.96) == "64.9"


def test_hold_off_at_exactly_composite_buy_reads_good_setup():
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(total=float(COMPOSITE_BUY), earnings=_earn_in(3)))
    assert rec["action"] == "HOLD_OFF_EARNINGS"
    assert "Good Setup" in rec["title"]
    assert f"clears the {COMPOSITE_BUY:.0f} Buy bar" in rec["summary"]


# ─── entry-fail-closed C2a: fit_unknown / beta_unknown hard abstentions ──────
# Only when the caller passes a `fit_state` in portfolio_ctx (the cron and, since
# C2b, the app's Watchlist do). Placed AFTER the G-05 / G-06 breaches.
from stock_analyzer.constants import TICKER_BETA_CRITICAL as _TBC  # noqa: E402
from stock_analyzer.gate_ledger import build_watchlist_suppression_rows  # noqa: E402

_READY = {"state": "ready", "unpriced_sectors": set()}
_FLAT = {"state": "flat", "unpriced_sectors": None}
_UNKNOWN = {"state": "unknown", "unpriced_sectors": None}


def test_fit_state_unknown_holds_with_kind_fit_unknown_hard():
    gate = _portfolio_risk_gate(1.0, {"fit_state": _UNKNOWN})
    assert gate["severity"] == "hard" and gate["kind"] == "fit_unknown"
    assert gate["gate_value"] is None and gate["gate_threshold"] is None
    assert "$" not in gate["reason"] and "**" not in gate["reason"]
    assert "next scan or page load" in gate["reason"]


def test_fit_state_flat_lets_enter_now_through_even_with_unread_betas():
    assert _portfolio_risk_gate(None, {"fit_state": _FLAT, "portfolio_beta": None}) is None
    assert _portfolio_risk_gate(2.5, {"fit_state": _FLAT, "portfolio_beta": None}) is None


def test_fit_state_ready_with_both_betas_read_and_no_breach_passes():
    assert _portfolio_risk_gate(1.0, {"fit_state": _READY, "portfolio_beta": 1.0}) is None


@pytest.mark.parametrize("bad", [None, "ready", 5, {}, {"state": "weird"}, {"state": None}])
def test_fit_state_key_present_but_unreadable_fails_closed(bad):
    gate = _portfolio_risk_gate(1.0, {"fit_state": bad, "portfolio_beta": 1.0})
    assert gate["kind"] == "fit_unknown"


def test_g05_boundary_unchanged_and_still_binds_before_fit_unknown():
    for state in (_READY, _UNKNOWN):
        at = _portfolio_risk_gate(
            1.0, {"fit_state": state, "sector_weight_pct": SECTOR_CEILING,
                  "sector_of_ticker": "Technology"})
        assert at["kind"] == "sector", state          # 35.0 holds, as G-05
    just_under = _portfolio_risk_gate(
        1.0, {"fit_state": _READY, "portfolio_beta": 1.0,
              "sector_weight_pct": SECTOR_CEILING - 0.01, "sector_of_ticker": "Technology"})
    assert just_under is None or just_under["severity"] != "hard"      # 34.99 passes


def test_real_beta_breach_still_binds_before_beta_unknown_and_fit_unknown():
    ctx = {"fit_state": _READY, "portfolio_beta": PORTFOLIO_BETA_CEILING + 0.1}
    assert _portfolio_risk_gate(_TBC + 0.2, ctx)["kind"] == "beta"
    # even with the fit leg unknown the evaluable breach (both betas read) binds first
    ctx2 = {"fit_state": _UNKNOWN, "portfolio_beta": PORTFOLIO_BETA_CEILING + 0.1}
    assert _portfolio_risk_gate(_TBC + 0.2, ctx2)["kind"] == "beta"


def test_sector_unknown_still_binds_before_the_new_abstentions():
    ctx = {"fit_state": _UNKNOWN, "sector_classified": False}
    assert _portfolio_risk_gate(1.0, ctx)["kind"] == "sector_unknown"


def test_beta_unknown_ticker_beta_over_critical_with_port_beta_unread_holds():
    ctx = {"fit_state": _READY, "portfolio_beta": None}
    gate = _portfolio_risk_gate(1.81, ctx)
    assert gate["severity"] == "hard" and gate["kind"] == "beta_unknown"
    assert "portfolio's beta couldn't be computed" in gate["reason"]
    assert _portfolio_risk_gate(1.80, ctx) is None            # strict >, as G-06


def test_beta_unknown_port_beta_over_ceiling_with_ticker_beta_unread_holds():
    gate = _portfolio_risk_gate(None, {"fit_state": _READY, "portfolio_beta": 1.41})
    assert gate["kind"] == "beta_unknown"
    assert "this name's beta couldn't be read" in gate["reason"]
    assert _portfolio_risk_gate(None, {"fit_state": _READY, "portfolio_beta": 1.40}) is None


def test_beta_unknown_both_unread_holds_and_says_neither_was_read():
    gate = _portfolio_risk_gate(None, {"fit_state": _READY, "portfolio_beta": None})
    assert gate["kind"] == "beta_unknown"
    assert "neither" in gate["reason"]


def test_beta_unknown_nan_ticker_beta_is_unread_not_a_pass():
    gate = _portfolio_risk_gate(float("nan"), {"fit_state": _READY, "portfolio_beta": None})
    assert gate["kind"] == "beta_unknown"


# absent `fit_state` key = today's decisions exactly. Literal expected shapes
# (severity, kind-if-hard) per (ctx, ticker_beta), written from the pre-C2a rules.
_LEGACY_TABLE = [
    (None, 1.0, None),
    ({}, 2.0, None),
    ({"portfolio_beta": None}, 2.0, None),
    ({"portfolio_beta": 1.5}, None, None),
    ({"portfolio_beta": 1.5}, 1.8, ("soft", None)),    # ticker beta not > CRITICAL: only the soft pair
    ({"portfolio_beta": 1.5}, 2.0, ("hard", "beta")),
    ({"portfolio_beta": 1.4}, 2.0, ("soft", None)),    # port beta not > CEILING: only the soft pair
    ({"sector_weight_pct": 36.0, "sector_of_ticker": "Technology"}, 1.0, ("hard", "sector")),
    ({"sector_weight_pct": 35.0, "sector_of_ticker": "Technology"}, 1.0, ("hard", "sector")),
    ({"sector_weight_pct": 34.99, "sector_of_ticker": "Technology"}, 1.0, ("soft", None)),
    ({"sector_classified": False}, 1.0, ("hard", "sector_unknown")),
    ({"sector_classified": False, "sector_weight_pct": 40.0}, 1.0, ("hard", "sector")),
    ({"portfolio_beta": 1.35}, 1.6, ("soft", None)),
    ({"active_high_risk_alerts": ["Concentration Risk"]}, 1.0, ("soft", None)),
]


def _shape(gate):
    if gate is None:
        return None
    return (gate["severity"], gate["kind"] if gate["severity"] == "hard" else None)


@pytest.mark.parametrize("ctx, tb, expected", _LEGACY_TABLE)
def test_absent_fit_state_key_keeps_todays_decision(ctx, tb, expected):
    assert _shape(_portfolio_risk_gate(tb, ctx)) == expected


def _beta_unread_could_bind(ctx, tb):
    """The two table rows whose unread beta leg could bind G-06: by design they
    become `beta_unknown` once a fit_state is passed (tested above)."""
    pb = ctx.get("portfolio_beta")
    return ((pb is None and tb is not None and tb > _TBC)
            or (tb is None and pb is not None and pb > PORTFOLIO_BETA_CEILING))


@pytest.mark.parametrize(
    "ctx, tb, expected",
    [r for r in _LEGACY_TABLE if r[0] and not _beta_unread_could_bind(r[0], r[1])])
def test_a_ready_fit_state_with_betas_read_matches_the_legacy_decision(ctx, tb, expected):
    """A fit_state that says "ready" must not change a decision whose betas were
    both read or can't bind: the only new holds are the two abstentions."""
    c = dict(ctx)
    c["fit_state"] = _READY
    assert _shape(_portfolio_risk_gate(tb, c)) == expected


def test_the_gate_does_not_mutate_its_context():
    ctx = {"portfolio_beta": 1.5, "fit_state": dict(_READY)}
    snap = {"portfolio_beta": 1.5, "fit_state": dict(_READY)}
    _portfolio_risk_gate(2.0, ctx)
    assert ctx == snap


def test_fit_unknown_card_is_a_near_entry_hold_with_no_ledger_row():
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(risk_metrics={"beta": 1.0}),
        portfolio_ctx={"fit_state": _UNKNOWN})
    assert rec["action"] == "NEAR_ENTRY"
    assert rec["suppression_kind"] == "fit_unknown"
    assert "Portfolio Fit Couldn't Be Checked" in rec["title"]
    assert "breach" not in rec["summary"].lower()
    assert "Do not open the position at full size" not in rec["detail"]
    assert "**" not in rec["detail"] and "**" not in rec["summary"]
    rows = build_watchlist_suppression_rows(
        [rec], rec_date="2026-11-25", source="cron")
    assert rows == []                                   # a data abstention: no ledger row


def test_beta_unknown_card_is_a_near_entry_hold_with_no_ledger_row():
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(risk_metrics={"beta": 1.9}),
        portfolio_ctx={"fit_state": _READY, "portfolio_beta": None})
    assert rec["action"] == "NEAR_ENTRY"
    assert rec["suppression_kind"] == "beta_unknown"
    assert "Portfolio Beta Couldn't Be Checked" in rec["title"]
    assert build_watchlist_suppression_rows([rec], rec_date="2026-11-25", source="cron") == []


def test_flat_fit_state_keeps_the_clean_enter_now_card():
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(), portfolio_ctx={"fit_state": _FLAT})
    assert rec["action"] == "ENTER_NOW"
    assert rec["suppression_kind"] is None


def test_real_g05_card_still_ledgers_when_fit_state_is_passed():
    rec = build_watchlist_recommendation(
        "XYZ", _base_data(risk_metrics={"beta": 1.0}),
        portfolio_ctx={"fit_state": _READY, "portfolio_beta": 1.0,
                       "sector_weight_pct": SECTOR_CEILING, "sector_of_ticker": "Technology"})
    assert rec["suppression_kind"] == "sector"
    rows = build_watchlist_suppression_rows([rec], rec_date="2026-11-25", source="cron")
    assert [r["gate_id"] for r in rows] == ["G-05"]


def test_new_kinds_have_held_labels_in_plain_words():
    from stock_analyzer.entry_eligibility import HELD_KIND_LABELS, held_label
    assert HELD_KIND_LABELS["fit_unknown"] == "portfolio fit couldn't be checked"
    assert HELD_KIND_LABELS["beta_unknown"] == "portfolio beta couldn't be checked"
    assert held_label({"hold_kind": "fit_unknown"}) == "Held: portfolio fit couldn't be checked"
    for v in HELD_KIND_LABELS.values():
        assert "$" not in v and "**" not in v

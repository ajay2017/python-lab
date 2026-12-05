"""Home's correlation/diversification + risk-metrics producers — extracted
from app.py.

WHY THIS EXISTS (F-260 Phase 3, Unit A — docs/plans/surface-proprioception.md,
"Still unbuilt: Phase 3")
-------------------------------------------------------------------------------
`app.py` is 38k+ lines and no test imports it, so a conditional living there is
verifiable only by reading it or by screenshot. This block computed the
correlation matrix, the diversification score/label, and the diversification
ADD/REDUCE recommendations inline in Home's memo-miss branch, publishing all
six coordination caches (`_corr_df_cache`, `_div_score_cache`, `_avg_corr_cache`,
`_risk_pairs_cache`, `_div_label_cache`, `_corr_coverage_cache`) plus
`_div_recs_cache` straight from that scope. The offline-sentinel discipline was
already correct — a failure returns `None`/empty shapes, never a fabricated
value — but that correctness was only ever confirmed by inline reading. Lifting
it here, byte-identical, means the sentinel behaviour can finally be asserted
by a test instead of re-verified by eye every time the surrounding code shifts.

`app.py` calls `build_correlation_bundle()` and republishes the returned dict
into session_state; all decision logic — including the exact except-branch
sentinel shapes and the `DIVERSIFY_WELL_PCT`/`DIVERSIFY_MODERATE_PCT`
diversification-label bands (promoted from a hardcoded 42/30 literal to
`constants.py`, 2026-09-01 audit Medium finding — same values, not a policy
change) — lives here now, unchanged from what it read the day this file was
created.

One invariant worth calling out explicitly: `div_recs`'s failure sentinel is
`None`, NOT `[]` — deliberately, matching every sibling cache's "`None` means
offline, not means genuinely nothing" contract (see CLAUDE.md's coordination
cache registry). Do not "simplify" that to `[]`.

UNIT B — `build_risk_bundle()`
-------------------------------------------------------------------------------
Same motivation, same byte-identical-lift discipline, applied to the second
half of the same memo-miss branch: portfolio-level risk metrics (beta, Sharpe,
Sortino, VaR, CVaR, max drawdown), the fragility gauge, the high-beta cluster
share, and the Risk Advisor recommendation list. Four separate try/except
blocks, kept separate here exactly as they were inline — they fail
independently except for one REAL dependency the extraction must preserve:
fragility reads `_port_risk`'s beta, so a `port_risk` failure must cascade
into a `fragility` failure too, in the same call, in the same order.

The single most important invariant this extraction must never regress is the
2026-08-04 safety branch inside the risk-advisor block: when `port_risk` is
`None` (offline), the advisor is not merely discarded after being called — it
is **never called at all**. Calling it on a `None`/insufficient `port_risk`
can itself return a falsy `[]` (a real, distinguishable "checked, found
nothing"), which would then get cached as "checked, no risk" instead of the
honest "we never checked" `None` sentinel. The `if _port_risk is None:` guard
exists specifically to short-circuit before that call happens.
"""
from __future__ import annotations

import math

import pandas as pd

from stock_analyzer.portfolio import (
    correlation_matrix,
    correlation_coverage,
    correlation_unchecked,
    correlation_claim_verified,
    correlation_sample_state,
    CORR_SAMPLE_THIN,
    CORR_SAMPLE_TRUSTED,
    diversification_score,
    diversification_recommendations,
)
from stock_analyzer.constants import DIVERSIFY_WELL_PCT, DIVERSIFY_MODERATE_PCT
from stock_analyzer.risk import compute_portfolio_risk_metrics
from stock_analyzer.stress_test import SCENARIOS, run_scenario, assess_fragility
from stock_analyzer.concentration import high_beta_share
from stock_analyzer import concentration_recs as _concentration_recs
from stock_analyzer.risk_advisor import build_risk_advisor_recommendations
from stock_analyzer import sell_check_notice as _sell_check_notice

# Display strings for classify_risk_banner's new neutral fourth state — NOT
# decision thresholds, so these deliberately do NOT live in constants.py
# (that file is reserved for gate/threshold values the owner sets as
# investment policy; this is just label/color text).
RISK_BANNER_INCOMPLETE_LABEL = "Check Incomplete"
RISK_BANNER_INCOMPLETE_COLOR = "#9ca3af"


def _f(v, default=0.0):
    """Best-effort float coerce — returns `default` on None / non-numeric.

    Local mirror of the `_f` helper used at this call site in app.py (and in
    most `stock_analyzer` modules) rather than importing app.py's copy, which
    would create a backwards dependency from this pure module onto the UI.
    """
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def build_correlation_bundle(
    port_df, held_data, portfolio_value,
    sector_candidates: "dict | None" = None,
    discovery_universe: "dict | None" = None,
    held_tickers: "list | None" = None,
) -> dict:
    """Correlation matrix + diversification score/label/recs for Home.

    Returns a dict with keys `corr_df`, `div`, `div_score`, `avg_corr`,
    `risk_pairs`, `div_label`, `corr_coverage`, `div_recs`, `corr_unchecked`
    — the caller republishes these into the matching `_*_cache` session_state
    keys.

    `held_tickers` (disclosure-only follow-on to G-25/G-26, docs/plans/
    pair-add-gate.md): threaded straight into `portfolio.correlation_unchecked`
    so the returned `corr_unchecked` names any held ticker missing from the
    matrix this run. Omitting it (the default) leaves `corr_unchecked` as
    `None` — "not checked" is the correct sentinel for a caller that didn't
    ask, not a fabricated `[]`. A crash inside the try block below also
    leaves it `None`, never `[]`.

    `sector_candidates` / `discovery_universe` (App Settings, docs/plans/
    app-settings.md): the resolved reference-table payloads for the
    Diversification Advisor's ADD candidate pool, threaded straight through
    to `diversification_recommendations`/`diversifying_candidate_pool`.

    IMPORTANT — kept `None`-by-default here for unit-test convenience only;
    NOT an offline-sentinel parameter. As of App Settings Commit 3,
    `diversifying_candidate_pool`'s own `sector_candidates`/
    `discovery_universe` parameters are REQUIRED (the module-level
    `_SECTOR_CANDIDATES`/`DISCOVERY_UNIVERSE` dicts they used to fall back to
    were deleted) — so passing a bare `None` through from here no longer
    silently serves stale code data; it raises an `AttributeError` two calls
    down, which is caught by this function's own try/except and surfaces as
    the `div_recs = None` offline sentinel. The REAL Home caller must still
    never rely on that path: on an unavailable `reference_data.resolve_universe`
    it must render its own fail-loud banner (this module has no Streamlit
    access to do that itself) and pass an explicit `{}`, which correctly
    starves `diversifying_candidate_pool`'s pool to empty rather than
    tripping the exception path.
    """
    try:
        corr_df      = correlation_matrix(held_data)
        # F-246: computed HERE, beside the matrix and from the same
        # held_data, then published/memoized alongside it. Computing it at
        # render time instead would describe a DIFFERENT held_data whenever
        # the synthesis memo serves a corr_df built on an earlier run (the
        # memo signature keys on holdings/date, not on price histories), so
        # a thin matrix whose histories have since recovered would render as
        # "sample is fine" — the exact inverse of what this figure is for.
        # Same producer-threaded shape F-230's `n_window_days` uses.
        _corr_cov    = correlation_coverage(held_data)
        _weights_map = dict(zip(port_df["Ticker"], port_df["Weight (%)"])) if not corr_df.empty else None
        div          = diversification_score(corr_df, _weights_map)
        div_score    = div["score"]
        avg_corr     = div["avg_correlation"]
        risk_pairs   = div["risk_pairs"]
        if correlation_sample_state(_corr_cov) == CORR_SAMPLE_THIN:
            # CorrYoung C3 (Q4): a score built on a thin sample is noise in both
            # directions, so it is not published at all (score / average None,
            # label "Unavailable"). `risk_pairs` is kept as is: the add gates
            # and PAIR_RISK_WITHHELD still read it. diversification_recommendations
            # reads only `risk_pairs` from this dict, so it gets the same copy.
            div = dict(div, score=None, avg_correlation=None)
            div_score = None
            avg_corr  = None
        # div_score is None on a NON-empty matrix when no pair has a finite
        # correlation (diversification_score's no-finite-pair rule,
        # 2026-10-13). Labelled here rather than raising: a TypeError would
        # fall to the except below and blank corr_df AND _corr_cov, losing
        # the "sample too thin" disclosure and the matrix for every consumer.
        _div_label   = ("Unavailable" if div_score is None
                        else "Well Diversified" if div_score >= DIVERSIFY_WELL_PCT
                        else "Moderate" if div_score >= DIVERSIFY_MODERATE_PCT
                        else "High Correlation Risk")
        # Disclosure-only (G-25/G-26 follow-on) — computed from the SAME
        # corr_df this render just built, never a second independent read.
        # correlation_unchecked() itself returns None when held_tickers is
        # None, so omitting the kwarg already degrades correctly here.
        _corr_unchecked = correlation_unchecked(corr_df, held_tickers)
    except Exception:
        corr_df    = pd.DataFrame()
        div        = {"score": None, "avg_correlation": None, "risk_pairs": []}
        div_score  = avg_corr = None
        risk_pairs = []
        _div_label = "Unavailable"
        _corr_cov  = None    # offline sentinel — never a fabricated count
        _corr_unchecked = None  # offline sentinel — never a fabricated []

    try:
        div_recs = diversification_recommendations(
            port_df, corr_df, div,
            sector_candidates=sector_candidates,
            discovery_universe=discovery_universe,
            portfolio_value=portfolio_value,
            # audit A-H2: the SAME coverage computed beside this matrix
            # (None on the except path above -> PAIR_RISK_WITHHELD).
            corr_coverage=_corr_cov,
        )
    except Exception:
        div_recs = None  # offline sentinel, not [] — matches sibling cache contract

    return {
        "corr_df": corr_df,
        "div": div,
        "div_score": div_score,
        "avg_corr": avg_corr,
        "risk_pairs": risk_pairs,
        "div_label": _div_label,
        "corr_coverage": _corr_cov,
        "div_recs": div_recs,
        "corr_unchecked": _corr_unchecked,
    }


def build_risk_bundle(
    port_df, held_data, h_rets, total_val, gate_denom, trades_df,
    spy_df, rfr, beta_elevated, beta_ceiling, fragility_pullback_pct,
    *, trades_unread: bool = False,
) -> dict:
    """Portfolio risk metrics + fragility + high-beta share + Risk Advisor
    recs for Home.

    `spy_df`/`rfr` and the three policy constants (`beta_elevated`,
    `beta_ceiling`, `fragility_pullback_pct`) are taken as plain arguments —
    this module has no Streamlit/session_state access and no import surface
    onto `constants.py` of its own; the caller resolves those and controls
    the I/O, exactly as `build_correlation_bundle` takes `portfolio_value`
    as a plain argument rather than reaching into session_state.

    Returns a dict with keys `port_risk`, `fragility`, `highbeta_share`,
    `risk_advisor_recs`, `risk_high_alerts`, `concentration_recs`, `h_rets`,
    `risk_coverage` — the caller republishes the first five into the matching `_*_cache`
    session_state keys (`concentration_recs` is wired by sell-check 3C C2b). `h_rets`
    is passed straight through (it is also a parameter) so the bundle stays
    the single source of truth for what this call computed, matching the
    `_home_synth_cache` memo bundle's own shape.

    `trades_unread` (TrimSameDayBuyUnread): True when the caller's `trades_df` came from a
    failed journal read; it goes to both the advisor and the concentration build, which then
    say a trimmed name may have been bought today (disclosure only).

    Real dependency preserved across the first two try blocks: fragility
    reads `port_risk`'s beta, computed via THIS call, in THIS order — a
    `port_risk` failure must cascade into a `fragility` failure too.
    """
    # Portfolio-level risk metrics (Beta, Sharpe, Sortino, VaR, CVaR, Max Drawdown)
    # `_cov` is filled even when the metrics come back None (a young holding
    # above the unmeasured cap), so the RiskOffUnchecked note can say why.
    _cov: dict = {}
    try:
        _port_risk = compute_portfolio_risk_metrics(
            port_df, held_data, spy_df, rfr, coverage_out=_cov)
    except Exception:
        _port_risk = None  # offline sentinel, not {} — matches sibling cache contract

    # Fragility gauge — how a ROUTINE pullback would hit THIS book. Pre-emptive
    # exposure, NOT a forecast of when a pullback comes. Reuses the stress-test
    # "Mild Correction" engine + cached portfolio beta; severity reuses the
    # PORTFOLIO_BETA_ELEVATED / _CEILING policy bands. None on failure (not {})
    # so the render can show "offline" rather than fabricate a calm reading.
    try:
        _frag_beta = _port_risk.get("beta") if _port_risk else None
        if _frag_beta is not None and not port_df.empty:
            _mild_sc  = next((s for s in SCENARIOS if s["id"] == "mild_correction"), None)
            _mild_res = (
                run_scenario(_mild_sc, port_df, held_data, _frag_beta,
                             custom_spy_move=fragility_pullback_pct)
                if _mild_sc else {}
            )
            _fragility = assess_fragility(
                _mild_res, _frag_beta,
                beta_elevated, beta_ceiling, fragility_pullback_pct,
            )
        else:
            _fragility = None
    except Exception:
        _fragility = None

    # High-beta cluster share (Part 2b) — standing "correlated exposure" read:
    # what % of the book sits in high-beta (β ≥ PORTFOLIO_BETA_ELEVATED) names.
    # A cheap, honest proxy for the "ten tech names that all fall together"
    # risk that per-name diversification hides. Computed here where port_df +
    # per-name betas are both in scope; rendered under the fragility gauge.
    try:
        _hb_positions = [
            (_f(_r.get("Weight (%)")),
             (held_data.get(_r["Ticker"]) or {}).get("risk_metrics", {}).get("beta"))
            for _, _r in port_df.iterrows()
        ]
        _highbeta_share = high_beta_share(_hb_positions, beta_elevated)
    except Exception:
        _highbeta_share = None

    # Risk Advisor recommendations — generated from portfolio risk metrics.
    # Cache HIGH-priority alert titles so other pages (e.g. Watchlist) can gate
    # ENTER_NOW recommendations against active portfolio risk state. On a build
    # failure publish None (offline sentinel), NOT [] — an empty list reads as
    # "no active HIGH risks" and the Watchlist's risk-alert caution silently
    # vanishes (fail-open). None trips the Watchlist's existing offline banner so
    # the disabled gate is visible (house contract: producers fail to None).
    try:
        if _port_risk is None:
            # _port_risk offline (insufficient data or a build failure) —
            # propagate the offline sentinel rather than calling the
            # advisor, which would otherwise return [] on a falsy
            # port_risk and get cached as a false "checked, no risk"
            # (2026-08-04 audit finding).
            _risk_advisor_recs = None
            _risk_high_alerts = None
        else:
            _risk_advisor_recs = build_risk_advisor_recommendations(
                port_df, held_data, _port_risk, h_rets, total_val,
                gate_denom=gate_denom,
                trades_df=trades_df,
                trades_unread=trades_unread,
            )
            # build_risk_advisor_recommendations can itself return the
            # offline sentinel (empty port_df / invalid portfolio_value,
            # separate from the _port_risk-is-None case handled above) —
            # must check before iterating, or a None result crashes here.
            if _risk_advisor_recs is None:
                _risk_high_alerts = None
            else:
                _risk_high_alerts = [
                    r.get("title", "") for r in _risk_advisor_recs if r.get("priority") == "HIGH"
                ]
    except Exception:
        _risk_advisor_recs = None
        _risk_high_alerts = None

    # Concentration recs (sell-check 3C, C2a): the sector Hard Cap / Elevated, single-name
    # ceiling and unclassified cards need only weights, sectors, scores, prices, trades and
    # the portfolio value, never beta or returns, so they run when the risk metrics could
    # not be measured. With the full list this is its filtered slice (guaranteed identical
    # to a fresh build); without it, a build of its own in its own try. None on a failure
    # or an unbuildable book (offline sentinel, not []). `risk_advisor_recs` /
    # `risk_high_alerts` above stay None when unmeasured: never publish a partial list
    # into them (the Watchlist caution, the Overview cross-check and the nav badge read
    # those and must keep saying "can't run").
    try:
        if _risk_advisor_recs is not None:
            _concentration = _concentration_recs.filter_full(_risk_advisor_recs)
        else:
            _concentration = _concentration_recs.build(
                port_df, held_data, total_val,
                gate_denom=gate_denom,
                trades_df=trades_df,
                trades_unread=trades_unread,
            )
    except Exception:
        _concentration = None

    return {
        "port_risk": _port_risk,
        "fragility": _fragility,
        "highbeta_share": _highbeta_share,
        "risk_advisor_recs": _risk_advisor_recs,
        "risk_high_alerts": _risk_high_alerts,
        "concentration_recs": _concentration,
        "h_rets": h_rets,
        # Coverage of THIS risk build (None when it was never filled): the
        # Brief's RiskOffUnchecked disclosure reads it, never a gate.
        "risk_coverage": _cov or None,
    }


def _div_leg_verified(div_score, corr_unchecked, corr_coverage) -> bool:
    """Is `div_score` both a real finite number AND backed by a correlation
    matrix that actually covered every held ticker with a trustworthy sample
    (`portfolio.correlation_claim_verified`)? Used only to gate the "All
    Clear" state below — never the escalation legs (the alert legs always
    fire; the score legs need a TRUSTED sample, see classify_risk_banner)."""
    try:
        if div_score is None or not math.isfinite(float(div_score)):
            return False
    except (TypeError, ValueError):
        return False
    return correlation_claim_verified(corr_unchecked, corr_coverage)


def classify_risk_banner(
    n_danger: int, n_warning: int, div_score: "float | None", *,
    corr_unchecked, corr_coverage,
) -> "tuple[str, str]":
    """Home's top-of-page risk-banner RAG classification: (label, hex color).

    `n_danger`/`n_warning` are alert-level counts from `alerts()`'s
    independent bearish-signal heuristics; `div_score` is this module's own
    `build_correlation_bundle()["div_score"]`. Either signal alone can
    escalate the banner — a clean diversification score doesn't mask an
    active danger alert, and a clean alert list doesn't mask a
    correlation-risk book. Extracted from app.py 2026-09-01 (a
    `POLICY_DECISION_IN_RENDER` antipattern-gate finding — promoting the
    42/30 bounds to named constants made the comparison newly detectable as
    a policy decision living in render code): same logic, byte-identical to
    the inline block it replaced.

    FOURTH STATE (added after the commit chain closing F-291/F-292/F-293/
    F-294, 2026-10-09/10): an all-NaN correlation matrix — a held ticker with
    a short/non-overlapping price history collapses the listwise
    intersection to zero shared observations — makes `diversification_score`
    fall back to `avg_corr = 0.0` and score exactly 50.0, which clears
    `DIVERSIFY_WELL_PCT` (42.0) and would otherwise render a green "All
    Clear" off ZERO real observations. In that exact failure mode
    `corr_unchecked == []` too (every ticker genuinely IS a column in the
    matrix — it just has no usable data), so a coverage-only guard cannot
    catch it; only the `n_obs` floor inside `correlation_claim_verified`
    does.

    The owner-ratified screen rule this encodes: **"All Clear" is an
    affirmative claim that requires full, trustworthy coverage, and the
    diversification score escalates the banner only when the correlation
    sample is TRUSTED** (`correlation_sample_state` == trusted; CorrYoung Q4,
    2026-11-25). A thin sample's score is noise in both directions (it can
    read as moving together or as independent on a few chance days), so it
    neither escalates nor clears: it falls through to "Check Incomplete". An
    UNKNOWN sample (no readable `n_obs`) is treated the same. A TRUSTED but
    partial reading (a young holding left out, or a name missing from the
    matrix) still escalates: the pairs that were measured rest on a real
    sample. The `n_danger` / `n_warning` alert legs are unchanged and always
    escalate; they do not depend on the correlation sample.

    ORDERING IS LOAD-BEARING: pair alerts (`n_danger` / `n_warning`) are
    checked FIRST, then the trusted-sample score legs, and the verification
    check runs only AFTER the escalation `if` blocks, never before. Checking
    it first would silently remove live escalations on a partial matrix --
    reproduced as a blocking review finding on the sibling gate F-294
    (`pair_add_gate.py`), where coverage-first ordering removed real
    suppressions whenever `n_obs` was thin but a pair was still genuinely
    dangerous. An unverified fall-through is downgraded to a neutral
    `RISK_BANNER_INCOMPLETE_LABEL`/`_COLOR` rather than a fabricated "All
    Clear".

    `corr_unchecked`/`corr_coverage` are keyword-only with NO default — a
    call site that forgets to pass them must raise `TypeError` immediately,
    never silently fall back to the old (score-only) behaviour.
    """
    _trusted = correlation_sample_state(corr_coverage) == CORR_SAMPLE_TRUSTED
    if n_danger > 0 or (_trusted and div_score is not None and div_score < DIVERSIFY_MODERATE_PCT):
        return "Action Required", "#ff4444"
    if n_warning > 0 or (_trusted and div_score is not None and div_score < DIVERSIFY_WELL_PCT):
        return "Monitor", "#ffbb33"
    if not _div_leg_verified(div_score, corr_unchecked, corr_coverage):
        return RISK_BANNER_INCOMPLETE_LABEL, RISK_BANNER_INCOMPLETE_COLOR
    return "All Clear", "#00C851"


def risk_banner_record_label(
    n_danger: int, n_warning: int, div_score: "float | None", *,
    corr_unchecked, corr_coverage,
) -> "str | None":
    """The RECORD-grade sibling of `classify_risk_banner` — what the weekly
    thesis (`portfolio_thesis.compose_thesis`) is allowed to PERSIST as
    `risk_posture`, as opposed to what the screen chip may DISPLAY this run.

    Project rule: **screens disclose, records withhold.** A caption on Home
    is corrected by the very next render; a persisted weekly baseline is not
    — next week's HELD/SHIFTED grade compares against whatever this function
    returned today, so a fabricated claim here doesn't just mislead once, it
    corrupts the comparison for a full week.

    `None` means "withhold" — the caller must map it to the thesis's own
    "unavailable" claim, exactly like every other sentinel in this bundle.
    `None` is NOT "all clear" and must never be read as one.

    Why this can't just call `classify_risk_banner` and use its result
    unconditionally: that function's "All Clear"/"Monitor"/"Action Required"
    for a *verified* reading are exactly right to persist, but its own
    "Check Incomplete" fourth state is only ever withheld here because
    `portfolio_thesis._classify_risk_posture` degrades anything outside
    `_VALID_RAG_LABELS` to "unavailable" by accident (see T11/`test_risk_posture_unavailable_on_unrecognized_label`).
    That accident covers the fully-unverified div_score case (None score, or
    a verified-score check that fails) but NOT the gap this function closes:
    a `Monitor`/`Action Required` driven ONLY by an UNVERIFIED `div_score`
    (no danger/warning alerts at all) still comes back from
    `classify_risk_banner` as a real-looking label string — "Monitor" or
    "Action Required" — which IS in `_VALID_RAG_LABELS` and would persist as
    a genuine claim despite resting on a matrix F-291's own
    `correlation_claim_verified` refuses to trust. Since CorrYoung Q4 only a
    TRUSTED partial reading (a holding missing from the matrix, sample still
    trusted) can escalate on the score alone; a thin or unknown sample falls
    through to "Check Incomplete" and never reaches that string.

    So this function re-derives the verdict directly from the escalation
    tiers rather than trusting `classify_risk_banner`'s string output:

    - `n_danger > 0` is the ONLY tier that survives an unverified matrix,
      and it does so unconditionally. It is the top tier of the banner, so
      the correct label is already fixed by `n_danger` alone regardless of
      what the (unverified) correlation leg would have contributed — there
      is no more-severe tier an unverified div_score could have pushed it
      to. Persisting "Action Required" here is not a judgment call made on
      unreliable data; it's a judgment call that doesn't need the
      unreliable data at all.

    - An `n_warning`-only escalation, by contrast, IS withheld (returns
      `None`) when the div_score leg is unverified. A warning-tier result
      says "nothing worse than Monitor fired today" — but that is only a LOWER
      BOUND on an unverified matrix: the true full-coverage div_score could
      sit below `DIVERSIFY_MODERATE_PCT`, which would have made the honest
      label `Action Required`. Persisting "Monitor" in that case would be an understatement
      dressed up as a measurement, which is exactly the class this project's
      F-290 through F-294 sequence exists to stop.

    - A verified div_score (`_div_leg_verified` true) persists whatever
      `classify_risk_banner` returns outright — that includes "All Clear",
      which is only reachable when verified in the first place.

    This never returns `"Check Incomplete"` — a withheld record is `None`;
    the string is purely a screen-side display state and has no business in
    a persisted claim.
    """
    if _div_leg_verified(div_score, corr_unchecked, corr_coverage):
        return classify_risk_banner(
            n_danger, n_warning, div_score,
            corr_unchecked=corr_unchecked, corr_coverage=corr_coverage,
        )[0]
    if n_danger > 0:
        return "Action Required"
    return None


def chip_after_sell_checks(label, color, its, *, brief_offline,
                           broker_only_n=None) -> "tuple[str, str]":
    """The risk chip as DISPLAYED on Home, stepped down for an unchecked sell side (sell-inputs
    notice, RiskChipAllClearUnchecked; owner U2). `label` / `color` are `classify_risk_banner`'s
    result; `its` is `sell_check_notice.items(Brief)` (None = no Brief read); `brief_offline` is
    True when the Brief is offline / not built.

    "All Clear" is an affirmative claim, and it would sit above a header saying a sell check
    couldn't run (or the Brief couldn't be built at all). It becomes the neutral "Check Incomplete"
    state when the Brief is offline, `its` is None, or `sell_check_notice.header_short(its)` has
    something to say, or when `broker_only_n` (the count of positions only Robinhood holds, from
    the same map Home's header reads; ChipBrokerOnlyGreen) is an int of at least 1: no stop or exit
    check runs on those shares and the header says so, so the chip must not read green beside it.
    None = the broker check couldn't run: no step-down from that leg (the header says nothing then
    either). Every other label passes through untouched. Render-time only: never feed the
    result to `risk_banner_record_label` or the memo bundle (records withhold on their own rule).
    Never raises."""
    try:
        if label == "All Clear" and (
                brief_offline or its is None
                or _sell_check_notice.header_short(its) is not None
                or (isinstance(broker_only_n, int) and not isinstance(broker_only_n, bool)
                    and broker_only_n >= 1)):
            return RISK_BANNER_INCOMPLETE_LABEL, RISK_BANNER_INCOMPLETE_COLOR
    except Exception:
        pass
    return label, color

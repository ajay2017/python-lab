"""State of the Portfolio — standing thesis (weekly stability ledger).

Pure, deterministic composition of 5 portfolio-scoped claims from ALREADY-
DECIDED existing sources (never a new computation) — see
docs/plans/state-of-portfolio-standing-thesis.md for the full design.

**No LLM anywhere in this module** — enforced by import-absence: this file
must never import `anthropic`/`openai` or any LLM client. `compose_thesis()`
only copies and classifies values its callers already computed elsewhere in
the app; `grade_prior()` only compares two such snapshots. This is the
"AI narrates, never originates" redline (already drawn on Portfolio Q&A,
F-225) applied here as a structural guarantee rather than a policy note.

**Never a predictive score.** `grade_prior()` produces a stability/consistency
ledger — HELD / SHIFTED / not_comparable per claim, never a "was last week's
read right?" verdict. This avoids §5.8's point-forecast prohibition
(docs/plans/next-evolution-strategy.md).

Both public functions are pure (no Streamlit/DB/network I/O) and defensive:
malformed/missing input degrades a claim to `"unavailable"` (or the whole
call to `None`) rather than raising.
"""
from __future__ import annotations

from datetime import date

from stock_analyzer.constants import COMPOSITE_BUY, SECTOR_CEILING, SINGLE_NAME_CEILING
from stock_analyzer.market_time import today_et
from stock_analyzer.portfolio import correlation_claim_verified

# The 5 graded claims, in the fixed order they're rendered/graded. Holding this
# as a tuple (not re-derived from a dict's key order) keeps compose_thesis's
# output and grade_prior's ledger in lockstep even if a future claim is added.
CLAIM_KEYS: tuple[str, ...] = (
    "risk_posture",
    "concentration",
    "correlation_structure",
    "holdings_health",
    "action_posture",
)

_VALID_RAG_LABELS = {"All Clear", "Monitor", "Action Required"}
_VALID_DIV_LABELS = {"Well Diversified", "Moderate", "High Correlation Risk"}


# ── Per-claim classifiers — each independently defensive: a missing/malformed
# input for THIS claim's own source degrades only this claim to "unavailable",
# never raises, and never blanks out the other 4 claims. ────────────────────

def _classify_risk_posture(bundle: dict) -> str:
    label = bundle.get("rag_label")
    return label if label in _VALID_RAG_LABELS else "unavailable"


def _classify_concentration(acct_gate) -> str:
    if not isinstance(acct_gate, dict):
        return "unavailable"
    name_wt   = acct_gate.get("max_name_wt")
    sector_wt = acct_gate.get("max_sector_wt")
    if name_wt is None or sector_wt is None:
        return "unavailable"
    try:
        name_wt   = float(name_wt)
        sector_wt = float(sector_wt)
    except (TypeError, ValueError):
        return "unavailable"
    if name_wt >= SINGLE_NAME_CEILING:
        return "single_name_elevated"
    if sector_wt >= SECTOR_CEILING:
        return "sector_elevated"
    return "within"


def _classify_correlation(bundle: dict) -> str:
    div_label = bundle.get("div_label")
    if div_label not in _VALID_DIV_LABELS:
        return "unavailable"
    # structural_new_clusters is None when the cluster scan itself was offline
    # this session (surface-proprioception F-260 finding #5) -- distinct from
    # `[]` (scan ran, nothing new). Falling through to a div_label-only verdict
    # here would assert "diversified" for a check that never ran, and that
    # verdict gets PERSISTED via save_portfolio_thesis, becoming next week's
    # HELD/SHIFTED grading baseline -- the only claim in this module that can
    # poison a durable record. Matches _classify_concentration/
    # _classify_action_posture's own pattern: a missing required sub-input
    # degrades the WHOLE claim to "unavailable", never a partial verdict.
    new_clusters = bundle.get("structural_new_clusters")
    if not isinstance(new_clusters, (list, tuple)):
        return "unavailable"
    # Coverage/sample-floor gate -- same "poison a durable record" reasoning
    # as the structural-clusters guard above, closing the second half of the
    # gap: `_close_series_map` can silently drop a held ticker whose history
    # never loaded (portfolio.correlation_unchecked), and even with full
    # coverage a too-thin shared sample can produce a well-formed matrix that
    # clears a diversification threshold from near-zero real observations
    # (portfolio.CORR_MIN_OBS_TRUSTED). `correlation_claim_verified()` is the
    # single predicate every persisting site uses for this -- screens
    # disclose (F-290), records withhold. Placed BEFORE the new-cluster check
    # below by deliberate ordering: on a partial-coverage day the claim is
    # "unavailable" even when a new cluster was detected, never
    # "concentrated_cluster" -- the invariant is one sentence, the
    # correlation claim is only ever persisted from a matrix that covered
    # every holding.
    if not correlation_claim_verified(bundle.get("corr_unchecked"), bundle.get("corr_coverage")):
        return "unavailable"
    if len(new_clusters) > 0:
        return "concentrated_cluster"
    if div_label == "Well Diversified":
        return "diversified"
    return "elevated"   # "Moderate" or "High Correlation Risk"


def _classify_holdings_health(bundle: dict):
    scores = bundle.get("holdings_scores")
    if not isinstance(scores, (list, tuple)) or len(scores) == 0:
        return "unavailable"
    try:
        numeric = [float(s) for s in scores if s is not None]
    except (TypeError, ValueError):
        return "unavailable"
    if not numeric:
        return "unavailable"
    n_total    = len(numeric)
    n_buy_plus = sum(1 for s in numeric if s >= COMPOSITE_BUY)
    return {"n_buy_plus": n_buy_plus, "n_below": n_total - n_buy_plus, "n_total": n_total}


def _classify_action_posture(bundle: dict, reduce_calls) -> str:
    # Keys off Grow Today's GATED buckets, never the retired ungated
    # `buy_candidates` scanner list (non-empty almost daily, so "deploying" was
    # close to the default). `overflow_picks` (cleared the checks but not
    # picked, unsized) is deliberately NOT read: pacing-held names are not a
    # deployment. grow_today None / missing buckets = not checked ->
    # "unavailable", never "holding".
    grow_today = bundle.get("grow_today")
    if not isinstance(grow_today, dict):
        return "unavailable"
    new_picks     = grow_today.get("new_picks")
    add_positions = grow_today.get("add_positions")
    if not isinstance(new_picks, (list, tuple)) or not isinstance(add_positions, (list, tuple)):
        return "unavailable"
    if not isinstance(reduce_calls, dict):
        return "unavailable"
    if len(reduce_calls) > 0:
        return "de_risking"
    if len(new_picks) > 0 or len(add_positions) > 0:
        return "deploying"
    return "holding"


def _build_prose(claims: dict, engine_trust, today: date) -> str:
    """Plain-template composition of the classified claims above — no LLM,
    no invented facts, no per-ticker detail. Matches the plan doc's worked
    example tone: state the classified facts plainly, never hedge with a
    forward "will"."""
    date_str = today.strftime("%b %d")
    parts: list[str] = []

    # "alert level", not "risk posture". This claim is `rag_label` — a count of
    # danger-level Active Alerts — while 🧾 Summary's Portfolio Health zone
    # separately renders `exit_advisor.market_risk_posture()` under the name
    # "Risk Posture". Both appear on one screen with different values, and the
    # shared name made "Action Required" read as a contradiction of "nothing to
    # act on today" rather than as a different measurement
    # (feedback_pillar_label_collision). The claim KEY is unchanged, so
    # persisted rows and the ledger's held/shifted grading are unaffected.
    risk = claims["risk_posture"]
    if risk == "unavailable":
        parts.append(f"As of {date_str}, alert level is unavailable this week.")
    else:
        parts.append(f"As of {date_str}, your alert level is {risk}.")

    conc = claims["concentration"]
    if conc == "unavailable":
        parts.append("Concentration read is unavailable this week.")
    elif conc == "within":
        parts.append("Concentration sits within both single-name and sector ceilings.")
    elif conc == "single_name_elevated":
        parts.append(f"A single name is elevated above the {SINGLE_NAME_CEILING:.0f}% ceiling.")
    elif conc == "sector_elevated":
        parts.append(f"A sector is at or above the {SECTOR_CEILING:.0f}% sector cap; 🔗 Risk Analysis states today's decision on it.")

    corr = claims["correlation_structure"]
    if corr == "unavailable":
        parts.append("Correlation structure is unavailable this week.")
    elif corr == "diversified":
        parts.append("Correlation structure is diversified.")
    elif corr == "elevated":
        parts.append("Correlation is running elevated.")
    elif corr == "concentrated_cluster":
        parts.append("A new correlated cluster has formed since the last check.")

    health = claims["holdings_health"]
    if not isinstance(health, dict):
        parts.append("Holdings composite-health is unavailable this week.")
    else:
        n_total, n_buy, n_below = health["n_total"], health["n_buy_plus"], health["n_below"]
        if n_below > 0:
            parts.append(
                f"Of {n_total} holdings, {n_buy} remain at Buy or better and "
                f"{n_below} have slipped below the entry bar."
            )
        else:
            parts.append(f"Of {n_total} holdings, all {n_buy} remain at Buy or better.")

    action = claims["action_posture"]
    if action == "unavailable":
        parts.append("Action posture is unavailable this week.")
    elif action == "de_risking":
        parts.append("Active reduce call(s) are in place — a de-risking week.")
    elif action == "deploying":
        parts.append("Grow Today has an active buy or add call this week.")
    else:
        parts.append("No new deployments and no active reduce calls — a hold-and-watch week.")

    # Cited as context only, never graded — mirrors the plan doc's "Engine
    # Track Record" citation line. Silently omitted (not a new fetch) when
    # the caller doesn't have it cheaply in scope, or when it's still building.
    if isinstance(engine_trust, dict):
        band  = engine_trust.get("band")
        alpha = engine_trust.get("acted_alpha")
        if band and band != "building" and alpha is not None:
            try:
                parts.append(
                    f"Context: Engine Track Record is {band} at {float(alpha):+.1f}pp vs S&P."
                )
            except (TypeError, ValueError):
                pass

    return " ".join(parts)


def compose_thesis(
    bundle: dict | None,
    acct_gate: dict | None,
    reduce_calls: dict | None,
    engine_trust: dict | None = None,
    today: date | None = None,
) -> dict | None:
    """Compose this week's 5-claim standing thesis from already-decided inputs.

    `bundle` carries the claims sourced from Home's synthesis bundle:
      - "rag_label": the bundle's `_rag_record_label` (All Clear / Monitor /
        Action Required / None) -- the RECORD-grade sibling of the screen
        chip's `_rag_label`, from `home_risk_synthesis.risk_banner_record_label`.
        `None` means withheld (an unverified div_score drove a Monitor/Action
        Required with no DANGER alert to pin the top tier) and must degrade to "unavailable" below, the
        same as any other value outside `_VALID_RAG_LABELS` -- never the
        screen-only `_rag_label`, which can show a real-looking label the
        matrix hasn't actually verified.
      - "div_label": the bundle's `_div_label` (Well Diversified / Moderate / High Correlation Risk)
      - "structural_new_clusters": the `_structural_alert_cache` list (None when
        offline, [] when checked with nothing new, else the newly-formed clusters)
      - "corr_unchecked": `portfolio.correlation_unchecked()`'s output (None when
        couldn't check, [] when every held ticker entered the matrix, else the
        list of held tickers that didn't) -- together with "corr_coverage",
        feeds `correlation_claim_verified()`'s persist/withhold decision
      - "corr_coverage": `portfolio.correlation_coverage()`'s output dict (or
        None) -- the sample-size half of the same persist/withhold decision
      - "holdings_scores": list of composite Scores for currently held positions
      - "grow_today": the Daily Brief's `grow_today` dict (None when the brief
        is offline); only its `new_picks` / `add_positions` buckets are read

    `acct_gate` carries the concentration inputs: {"max_name_wt", "max_sector_wt"}
    (both %, equity-weight basis — the SAME basis the concentration-discipline
    gate uses elsewhere in the app).

    `reduce_calls` is the `_reduce_calls` dict ({ticker: reduce_call_item}).

    `engine_trust` is optional context (never graded) — e.g.
    {"band": ..., "acted_alpha": ...} from Engine Track Record's headline.

    Returns None if `bundle` is missing/malformed (mirrors the
    `_home_synth_cache is None` "offline this session" contract — never
    compose a hollow thesis from a known-missing bundle). Each of the 5
    claims independently degrades to "unavailable" when its OWN source is
    missing — one missing input never blanks out the other 4.
    """
    if not isinstance(bundle, dict) or not bundle:
        return None
    if today is None:
        today = today_et()

    try:
        claims = {
            "risk_posture":          _classify_risk_posture(bundle),
            "concentration":         _classify_concentration(acct_gate),
            "correlation_structure": _classify_correlation(bundle),
            "holdings_health":       _classify_holdings_health(bundle),
            "action_posture":        _classify_action_posture(bundle, reduce_calls),
        }
        prose = _build_prose(claims, engine_trust, today)
        iso_year, iso_week, _ = today.isocalendar()
        return {
            # v3 (was 2): "rag_label" now feeds risk_banner_record_label's
            # output, not the screen-only classify_risk_banner label -- a
            # Monitor/Action-Required persisted on a day that previously
            # persisted a real-looking label can now correctly land as
            # "unavailable" instead (Definition-of-Done #8: a reader of an
            # old row needs to know which rule produced it). Re-confirmed no
            # production code branches on schema_version/"v" -- only two test
            # assertions do (grep across app.py/db.py/tests, 2026-10-10).
            # v4 (was 3): `action_posture` now keys off Grow Today's gated
            # new_picks/add_positions instead of the ungated `buy_candidates`
            # scanner list, so a v3 "deploying" is not the same measurement
            # as a v4 one -- grade_prior returns not_comparable for that
            # claim only across the v3->v4 boundary.
            "v":           4,
            "thesis_date": today.isoformat(),
            "iso_year":    int(iso_year),
            "iso_week":    int(iso_week),
            "claims":      claims,
            "prose":       prose,
        }
    except Exception:
        # Defensive backstop — no known path raises past the per-claim guards
        # above, but a composer must never crash the page it's rendered on.
        return None


def _row_version(row: dict):
    """`v` (a composed record) else `schema_version` (a DB row); plain None check."""
    v = row.get("v")
    if v is None:
        v = row.get("schema_version")
    return v


def grade_prior(this_week: dict | None, prior_week: dict | None) -> dict | None:
    """Stability ledger: per-claim HELD / SHIFTED / not_comparable, comparing
    `this_week["claims"]` to `prior_week["claims"]`.

    Returns None if `prior_week` is None/falsy (caller renders "first standing
    view of the record — nothing to compare yet", never a fabricated grade).

    Per claim (never a single aggregate pass/fail):
      - either side "unavailable"      -> not_comparable
      - action_posture across a v<4 -> v>=4 boundary -> not_comparable
        (reason "version_boundary")
      - action_posture when the prior record's version is unknown (missing or
        non-int) -> not_comparable, FAIL CLOSED (reason "version_unknown");
        every saved row carries a version, so unknown means a wiring gap
      - identical non-"unavailable"    -> held
      - different non-"unavailable"    -> shifted (with from/to)
    """
    if not isinstance(prior_week, dict) or not prior_week:
        return None
    if not isinstance(this_week, dict) or not this_week:
        return None
    try:
        this_claims  = this_week.get("claims")
        prior_claims = prior_week.get("claims")
        this_claims  = this_claims if isinstance(this_claims, dict) else {}
        prior_claims = prior_claims if isinstance(prior_claims, dict) else {}

        # action_posture changed meaning at v4 (see compose_thesis). FAIL
        # CLOSED: a prior whose version is unknown (missing or non-int) is
        # never graded for this claim -- every saved row has carried a version
        # (stored as the `schema_version` column, which the app may pass as
        # either `v` or `schema_version`), so unknown only means a wiring gap.
        this_ver  = _row_version(this_week)
        prior_ver = _row_version(prior_week)
        posture_reason = None
        if not isinstance(prior_ver, int):
            posture_reason = "version_unknown"
        elif isinstance(this_ver, int) and prior_ver < 4 <= this_ver:
            posture_reason = "version_boundary"

        ledger: dict[str, dict] = {}
        for key in CLAIM_KEYS:
            this_v  = this_claims.get(key, "unavailable")
            prior_v = prior_claims.get(key, "unavailable")
            if this_v == "unavailable" or prior_v == "unavailable":
                status = "not_comparable"
            elif key == "action_posture" and posture_reason is not None:
                ledger[key] = {"status": "not_comparable", "from": prior_v, "to": this_v,
                               "reason": posture_reason}
                continue
            elif this_v == prior_v:
                status = "held"
            else:
                status = "shifted"
            ledger[key] = {"status": status, "from": prior_v, "to": this_v}
        return ledger
    except Exception:
        return None


def should_skip_weekly_write(recent_rows: "list[dict] | None", iso_year: int, iso_week: int) -> bool:
    """True if this week's thesis write should be SKIPPED — either a row for
    (iso_year, iso_week) already exists in `recent_rows`, or the duplicate-
    guard read itself failed (`recent_rows is None`, e.g. a DB outage or
    missing credentials).

    A failed read must never be read as "no thesis written yet this week" —
    that would risk a duplicate weekly row landing on a transient hiccup,
    the exact offline-sentinel-collapse `load_portfolio_thesis_or_none()`
    exists to prevent. Skipping is safe either way: a genuinely-still-needed
    write simply lands on the next successful visit this week, and the DB's
    own UNIQUE(iso_year, iso_week) + upsert is a second backstop against a
    real duplicate row regardless."""
    if recent_rows is None:
        return True
    return any(
        r.get("iso_year") == iso_year and r.get("iso_week") == iso_week
        for r in recent_rows
    )

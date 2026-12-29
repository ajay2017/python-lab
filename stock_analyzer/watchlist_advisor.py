"""
Watchlist Buy Readiness Advisor.

For each ticker on the watchlist, generates a structured buy recommendation:
when conditions are right to open a position, when to wait, and when to remove
the ticker because the thesis is broken.
"""

import pytz as _pytz
from datetime import date as _date, datetime as _datetime

_ET = _pytz.timezone("America/New_York")


def _today_et() -> _date:
    """ET-localized today (Streamlit Cloud runs UTC)."""
    return _datetime.now(_ET).date()


from stock_analyzer.constants import (
    PORTFOLIO_BETA_CEILING,
    TICKER_BETA_CRITICAL,
    SECTOR_CEILING,
    SINGLE_NAME_CEILING,
    COMPOSITE_BUY,
    COMPOSITE_HOLD,
    RR_ENTRY_MIN,
    EARNINGS_IMMINENT_DAYS,
    WATCHLIST_READINESS_SCORE_PARTIAL,
    WATCHLIST_READINESS_RR_PARTIAL,
    WATCHLIST_READINESS_EARN_CLEAR_DAYS,
    WATCHLIST_READINESS_EARN_NEAR_DAYS,
    WATCHLIST_NEAR_ZONE_PCT,
    WATCHLIST_APPROACHING_ZONE_PCT,
    WATCHLIST_CONSTRUCTIVE_SCORE,
)
from stock_analyzer import exit_advisor
from stock_analyzer import own_chart_hold as _own_chart
from stock_analyzer.score_text import composite_score_text
from stock_analyzer import entry_rr
from stock_analyzer import rr_pullback
from stock_analyzer.rr_readout import fmt_ratio_vs
from stock_analyzer import asset_type as _asset_type_mod
from stock_analyzer import entry_eligibility as _entry_elig
from stock_analyzer import buy_check_state as _buy_check_state
from stock_analyzer import beta_fit_gate as _beta_fit_gate
from stock_analyzer import group_cap as _group_cap
from stock_analyzer import group_cap_surfaces as _group_cap_surfaces
from stock_analyzer import sector_unpriced as _sector_unpriced
from stock_analyzer.pillar_availability import (
    technical_clause, technical_history_short, verdict_basis, withheld_split,
)


def _f(val, default=0.0):
    if val is None:
        return default
    try:
        f = float(val)
        return default if (f != f) else f
    except (TypeError, ValueError):
        return default


_ACTION_PRIORITY = {
    "REMOVE":             "HIGH",
    "HOLD_OFF_EARNINGS":  "MEDIUM",
    "DATA_UNAVAILABLE":   "MEDIUM",
    "ENTER_NOW":          "READY",   # own label — never share "OK" with risk_advisor's "nothing to flag"
    "ENTRY_HELD":         "MONITOR", # "HELD TODAY": ready on its own numbers, held by a shared entry check
    "NEAR_ENTRY":         "MONITOR",
    "WAIT_ENTRY":         "MONITOR",
    "WAIT_CATALYST":      "MONITOR",
}

# Watchlist page display order: actionable opportunities first, then
# thesis-broken/earnings-hold, then the passive waiting states. Deliberately
# NOT the same ordering as _ACTION_PRIORITY (which ranks REMOVE/HOLD_OFF_EARNINGS
# above ENTER_NOW) — that ordering buried the page's most actionable names
# under a wall of earnings-hold cards.
_ACTION_SORT_RANK = {
    "ENTER_NOW":          0,
    "ENTRY_HELD":         1,   # directly under ENTER_NOW (shared-entry-check D12)
    "NEAR_ENTRY":         2,
    "REMOVE":             3,
    "HOLD_OFF_EARNINGS":  4,
    "DATA_UNAVAILABLE":   5,
    "WAIT_ENTRY":         6,
    "WAIT_CATALYST":      7,
}


def sort_key_for_action(action: str) -> int:
    """Display-order rank for a watchlist action (lower sorts first)."""
    return _ACTION_SORT_RANK.get(action, 8)


def _earn_days_until(earn_str: str | None) -> int | None:
    if not earn_str:
        return None
    try:
        return (_datetime.strptime(str(earn_str)[:10], "%Y-%m-%d").date() - _today_et()).days
    except Exception:
        return None


def _pct_from_entry(price: float, entry_hi: float) -> float | None:
    if not entry_hi or entry_hi <= 0:
        return None
    return (price - entry_hi) / entry_hi * 100


def _score_txt(score: float) -> str:
    """Score as display text that never rounds across a composite band edge
    (64.6 must not read "65"); see score_text.composite_score_text."""
    return composite_score_text(score)


# Card wording for the two "a fit check couldn't run" abstentions of
# `_portfolio_risk_gate` (entry-fail-closed C2a). Keyed by the gate's `kind`.
_FIT_ABSTENTION_COPY = {
    "fit_unknown": {
        "title":   "Portfolio Fit Couldn't Be Checked",
        "summary": "your holdings couldn't be loaded or priced, so the portfolio-fit checks couldn't run.",
        "missing": "Portfolio fit couldn't be checked — your holdings weren't available",
    },
    "beta_unknown": {
        "title":   "Portfolio Beta Couldn't Be Checked",
        "summary": "the portfolio-beta check couldn't run.",
        "missing": "Portfolio beta couldn't be checked — a beta value was unavailable",
    },
    # buy-check C5 (chunk A): a holding in this name's sector couldn't be priced.
    "fit_unpriced": {
        "title":   "Sector Weight Incomplete",
        "summary": "a holding in its sector couldn't be priced, so the sector-concentration check couldn't be trusted.",
        "missing": "Sector weight incomplete — a holding in this sector couldn't be priced",
    },
}


def beta_unknown_why(port_beta, ticker_beta) -> str:
    """The clause that says WHICH beta leg couldn't be read (the `beta_unknown`
    abstention of `_portfolio_risk_gate`; also read by `analysis_fit_hold` so the
    📈 Analysis hold says the same thing)."""
    _pb_read = _buy_check_state.beta_or_none(port_beta) is not None
    _tb_read = _buy_check_state.beta_or_none(ticker_beta) is not None
    if not _pb_read and not _tb_read:
        return ("neither your portfolio's beta nor this name's beta could be "
                "read, so the portfolio-beta check couldn't run.")
    _what = ("your portfolio's beta couldn't be computed" if not _pb_read
             else "this name's beta couldn't be read")
    return (f"{_what}, and the beta that was read is already past its "
            "limit, so the unread one could have blocked this entry.")


def portfolio_fit_hold(ticker_beta, portfolio_ctx: dict | None,
                       ticker: str | None = None) -> dict | None:
    """The portfolio-fit gate's result when it is a HARD hold (G-05 sector cap,
    unknown sector, G-06 beta, or an abstention: fit / beta / sector weight couldn't
    be checked), else None. The one public route to `_portfolio_risk_gate` for other
    surfaces (📈 Analysis, AnalysisSizesHeld), so they can't drift from the
    Watchlist. Soft concerns return None. Same arguments as the gate."""
    gate = _portfolio_risk_gate(ticker_beta, portfolio_ctx, ticker)
    if isinstance(gate, dict) and gate.get("severity") == "hard":
        return gate
    return None


def _portfolio_risk_gate(ticker_beta, portfolio_ctx: dict | None,
                         ticker: str | None = None) -> dict | None:
    """
    Check whether portfolio risk state breaches limits for opening a new
    position. ENTER_NOW from this advisor only sees the single stock; it must
    also respect the portfolio it would be opened into.

    Returns None if all clear, else:
      {"severity": "hard"|"soft", "kind": "sector"|"beta"|"mixed",
       "reason": <user-facing explanation>}

    Hard breach → downgrade ENTER_NOW to NEAR_ENTRY.
    Soft concern → keep ENTER_NOW but surface a caution banner.
    """
    if not portfolio_ctx:
        return None

    sector_wt    = _f(portfolio_ctx.get("sector_weight_pct"))
    port_beta    = portfolio_ctx.get("portfolio_beta")
    sector_name  = portfolio_ctx.get("sector_of_ticker") or "this sector"

    # ── Hard breach: sector ≥ ceiling ────────────────────────────────────────
    if sector_wt >= SECTOR_CEILING:
        return {
            "severity": "hard",
            "kind":     "sector",
            "reason": (
                f"{sector_name} is already at **{sector_wt:.0f}%** of your portfolio. "
                f"Opening here would push concentration beyond the {SECTOR_CEILING:.0f}% "
                "institutional single-sector ceiling — a single sector shock could swamp the rest of the book."
            ),
            # Gate Suppression Ledger (roadmap B2, 2026-09-13) — G-05's
            # structured gate_value/gate_threshold columns.
            "gate_value":     sector_wt,
            "gate_threshold": SECTOR_CEILING,
        }

    # ── Hard breach: sector unknown (D1, sector_gate_spec.md, 2026-09-30) ───
    # `sector_classified is False` means the ticker is not in TICKER_SECTORS
    # AND neither a usable row label nor the provider's own label resolved —
    # the sector ceiling check above, and Grow Today's macro-sector gate,
    # could not run AT ALL for this ticker (not "ran and measured 0%").
    # FAIL CLOSED: treat an unrunnable gate as a reason to pause, same as a
    # breached one, rather than letting ENTER_NOW fire on an unchecked check.
    # Default True keeps every legacy caller/test (no sector_classified key at
    # all) unaffected.
    #
    # Deliberately NOT in gate_ledger._WATCHLIST_KIND: this is a data
    # abstention (we don't know, so we don't guess), not a ledgered policy
    # gate — the Gate Suppression Ledger only grades gates that evaluated a
    # real threshold breach, and build_watchlist_suppression_rows' own
    # `_WATCHLIST_KIND.get(kind)` -> None already skips an unrecognised kind
    # by design ("never guess a gate id").
    if portfolio_ctx.get("sector_classified", True) is False:
        return {
            "severity": "hard",
            "kind":     "sector_unknown",
            "reason": (
                "This ticker's sector couldn't be classified, so the sector "
                "concentration ceiling and Grow Today's macro-sector checks "
                "couldn't run against it — that's a reason to pause, not a "
                "green light."
            ),
            "gate_value":     None,
            "gate_threshold": SECTOR_CEILING,
        }

    # ── Hard breach: high portfolio beta + critical ticker beta ─────────────
    # The comparison lives in `beta_fit_gate.breached` (beta-gate C1) so Grow Today
    # and the cron emails apply the same predicate. Both legs are known readable
    # inside the branch; format the `beta_or_none` floats. A non-numeric string
    # beta used to raise TypeError at the `>`; it now reads as unread and falls
    # to the C2a beta_unknown branch below when the unread leg could bind. When
    # it can't, the raw value still reaches the soft branch below, which compares
    # `port_beta` / `ticker_beta` as-is (not hardened for a string; producers hand
    # it a float or None). +inf also reads as unread now (it used to hard-block).
    if _beta_fit_gate.breached(port_beta, ticker_beta):
        port_beta = _buy_check_state.beta_or_none(port_beta)
        ticker_beta = _buy_check_state.beta_or_none(ticker_beta)
        return {
            "severity": "hard",
            "kind":     "beta",
            "reason": (
                f"Portfolio beta is already **{port_beta:.2f}** (above the {PORTFOLIO_BETA_CEILING:.1f} risk-team ceiling). "
                f"Adding a β **{ticker_beta:.2f}** name compounds market sensitivity — "
                "in a 10% correction this position would amplify the existing drag, not diversify it."
            ),
            # G-06's compound gate is (port_beta, ticker_beta) — decided
            # 2026-09-13 to store the per-instrument leg only; the
            # portfolio-beta leg stays narrated in `reason` above, never in
            # the structured columns (docs/plans/gate-suppression-ledger.md §8d.2).
            "gate_value":     ticker_beta,
            "gate_threshold": TICKER_BETA_CRITICAL,
        }

    # ── Hard abstentions: a fit check that could not run (entry-fail-closed C2a) ──
    # Only when the caller passes a `fit_state` (the cron and, since C2b, the app's
    # Watchlist do): an absent key is today's behaviour exactly. Placed AFTER
    # the G-05 / G-06 breaches above so a real breach still binds first and is still
    # ledgered. Like `sector_unknown`, deliberately NOT in gate_ledger._WATCHLIST_KIND:
    # a data abstention (we couldn't check), not a policy gate that measured a breach.
    if "fit_state" in portfolio_ctx:
        _fs = portfolio_ctx["fit_state"]
        _fs_state = _fs.get("state") if isinstance(_fs, dict) else None
        if _fs_state not in (_buy_check_state.FIT_READY, _buy_check_state.FIT_FLAT):
            # "unknown", or a fit_state we can't read: fail closed.
            return {
                "severity": "hard",
                "kind":     "fit_unknown",
                "reason": (
                    "Your holdings couldn't be loaded or priced for this check, so how "
                    "this name would fit your book (sector concentration and portfolio "
                    "beta) couldn't be checked. That is a reason to pause, not a green "
                    "light. It re-runs at the next scan or page load."
                ),
                "gate_value":     None,
                "gate_threshold": None,
            }
        # buy-check C5 (chunk A): a holding in this name's sector (or one whose sector
        # the app can't name) couldn't be priced, so the sector weight above reads low
        # and the G-05 check can't be trusted for it. After the real breach and the
        # sector_unknown / fit_unknown abstentions (they bind first), before
        # beta_unknown. An abstention, not a ledgered gate (not in
        # gate_ledger._WATCHLIST_KIND).
        if _fs_state == _buy_check_state.FIT_READY:
            _unpriced_hold = _sector_unpriced.decide(
                portfolio_ctx.get("sector_of_ticker"), _fs.get("unpriced"),
                lane="watchlist")
            if _unpriced_hold is not None:
                return {
                    "severity": "hard",
                    "kind":     _sector_unpriced.CHECK,
                    "reason":   _unpriced_hold["reason"]
                                + ". That is a reason to pause, not a green light.",
                    "gate_value":     None,
                    "gate_threshold": None,
                }
        # An empty book (flat) has no portfolio beta to breach: nothing to compute.
        if (_fs_state == _buy_check_state.FIT_READY
                and _buy_check_state.beta_leg_could_bind(port_beta, ticker_beta)):
            _why = beta_unknown_why(port_beta, ticker_beta)
            return {
                "severity": "hard",
                "kind":     "beta_unknown",
                "reason": (
                    f"The portfolio-beta check couldn't run: {_why} That is a reason "
                    "to pause, not a green light. It re-runs at the next scan or page load."
                ),
                "gate_value":     None,
                "gate_threshold": None,
            }

    # ── Soft concerns: warn but keep ENTER_NOW ───────────────────────────────
    # The three size hedges that stood here (a sector-band half-size line, a beta-pair
    # conservative-sizing line and an active-HIGH-alert line) were deleted per owner
    # Q6 2026-12-21 / A6 C9a-1 (U1 2026-12-24): the card's ENTER_NOW and its size are the decision, with no
    # replacement text and no size multiplier. G-05 / G-06 / LEVERAGE_LIMIT_X and the
    # drawdown tier stay hard above; the 25-35% sector band's size bound is group-cap
    # C5c (lane A, before tripwire (i)).
    soft: list[str] = []
    # D2 (sector_gate_spec.md, 2026-09-30): the sector was classified only via
    # the provider's own label (ticker not in TICKER_SECTORS) — the ceiling
    # check above ran, but against a label the curated map has never vetted,
    # so a sector split across several curated buckets (e.g. "Technology")
    # could undercount against this one ticker's true peer group.
    _label_src = portfolio_ctx.get("sector_label_source")
    if _label_src == "provider":
        soft.append(
            f"Sector taken from the provider label ({sector_name}); the curated "
            "sector ceiling may undercount. Add this ticker to the curated "
            "sector map for an exact check."
        )
    elif _label_src == "translated":
        # macro-sector-gate plan C3: the provider label was translated to a
        # curated one (sector_vocab.to_curated), so the ceiling and macro checks
        # ran against the curated bucket; only the ticker's own entry is missing.
        _raw_lbl = str(portfolio_ctx.get("sector_provider_label") or "").strip()
        _mapped = (f"{_raw_lbl} → {sector_name}"
                   if _raw_lbl and _raw_lbl.lower() != str(sector_name).lower() else sector_name)
        soft.append(
            f"Sector taken from the provider label ({_mapped}); add it to the "
            "curated sector map to confirm."
        )

    if soft:
        return {"severity": "soft", "kind": "mixed", "reason": " ".join(soft)}

    return None


def build_watchlist_recommendation(*args, **kwargs) -> dict:
    """Public entry point: `_build_watchlist_recommendation` plus the one-line
    note saying where the Base target (and so the R:R) came from. Sets only
    `rr_target_note`; every other field is the inner function's."""
    card = _build_watchlist_recommendation(*args, **kwargs)
    data = kwargs.get("data") if "data" in kwargs else (args[1] if len(args) > 1 else None)
    targets = data.get("targets") if isinstance(data, dict) else None
    note = targets.get("base_note") if isinstance(targets, dict) else None
    if isinstance(card, dict):
        card["rr_target_note"] = note if isinstance(note, str) and note else None
    return card


def _build_watchlist_recommendation(
    ticker: str,
    data: dict,
    portfolio_ctx: dict | None = None,
    spy_df=None,
    entry_ctx: dict | None = None,
    group_read: dict | None = None,
) -> dict:
    """
    Returns a recommendation dict for a single watchlist candidate.

    group_read (optional, ClusterWeightUncapped C2b): the correlated-group read of the book
    (`group_cap.read`, or Home's published one). None = not wired: byte-identical output (the cron
    passes its own read since C3). A dict runs `group_cap_surfaces.decide_for` as the LAST step of the
    ENTER_NOW branch, after the portfolio-fit gate and the shared entry check, so a name an
    earlier gate held never reaches it: a hold or a no-decision becomes a NEAR_ENTRY card with
    suppression_kind "group" (G-39) / "group_unmeasured" / "group_unread" (no ledger row).

    entry_ctx (optional, shared-entry-check chunk 3): None is the legacy path
    (byte-identical output). A dict {"tone_state", "macro_map", "news",
    "sector"} runs entry_eligibility.entry_check inside the ENTER_NOW branch,
    AFTER the portfolio-fit hard gates. A held name becomes the new action
    ENTRY_HELD (never ENTER_NOW, no sizing keys); an eligible one stays
    ENTER_NOW and gains `entry_unchecked` ("couldn't run" notes) and
    `entry_passed` ({check, detail} notes for checks that ran and cleared, e.g.
    the news check). If the check
    itself raises, fail CLOSED: ENTRY_HELD with hold_kind "check_failed".

    portfolio_ctx (optional): {
        "sector_of_ticker": str, "sector_weight_pct": float,
        "portfolio_beta": float | None,
    }
    When supplied, ENTER_NOW is gated against portfolio-level risk state so the
    advisor never blindly says "enter" while a hard concentration or beta limit
    is breached. The soft concern that remains is the provider-label lines (the
    Grow Today sector overlap was deleted with F-393, C4d).

    spy_df (optional): benchmark history, ACCEPTED BUT UNUSED since D1 C2 (G-42): the warn-only
        pre-purchase deterioration caption on the clean ENTER_NOW branch (2026-09-16, ENVA incident
        follow-on to F-39i's Grow Today fix) is now read by `own_chart_hold` from the completed bars
        before `entry_ctx["as_of"]`, with no benchmark, so it is the SAME read as the own-chart BUY
        hold (a buy card never carries an EXIT-tier line). `entry_ctx` None / no `as_of` = no caption.

    Keys: ticker, action, priority, score, signal, price, entry_lo, entry_hi,
          stop, rr, earn_days, ps, title, readiness_pct, summary, detail,
          conditions_met, conditions_missing, institutional_lens,
          portfolio_caution (str | None — soft warning rendered inside the card)
          deterioration_warning (str | None — set ONLY on the clean ENTER_NOW
          pass-through; awareness only, never suppresses or changes the call)
    """
    score       = _f(data.get("total"))
    rec_label   = str((data.get("rec") or {}).get("label", ""))
    price       = _f(data.get("current_price"))
    entry_lo    = data.get("entry_lo")
    entry_hi    = data.get("entry_hi")
    stop        = _f(data.get("stop"))
    targets     = data.get("targets") or {}
    earn_str    = data.get("earnings")
    t_signals   = data.get("t_signals") or {}
    f_signals   = data.get("f_signals") or {}
    revisions   = data.get("revisions") or {}

    earn_days   = _earn_days_until(earn_str)
    earn_soon   = earn_days is not None and 0 <= earn_days <= EARNINGS_IMMINENT_DAYS

    # Data-availability gate: when fundamentals, valuation or the technical
    # trend could not be measured, `score` is a fabricated neutral-ish blend
    # with zero real signal behind that leg — issuing REMOVE (score < 44) or
    # ENTER_NOW off that would be a data-outage artifact presented as an
    # investment verdict (2026-08-04 audit finding; Technical added
    # 2026-10-15). Mirrors the Analysis page's own "Verdict withheld" gate.
    # The decision is the ONE shared pillar_availability.verdict_basis; the
    # card names WHICH pillar(s) are missing. This lane has no ETF branch, so
    # anything but "equity" is withheld (an ETF keeps landing here as today).
    # Default True so legacy bundles without any flag aren't gated.
    if verdict_basis(data) != "equity":
        _t_missing, _other_missing = withheld_split(data)
        # An ETF can never get a verdict on this lane (no ETF branch here),
        # so a "re-check once more sessions have accrued" card would be false
        # for it: an ETF keeps today's fundamentals/valuation wording.
        if data.get("asset_type") == _asset_type_mod.ASSET_TYPE_ETF:
            _t_missing = False
        _tech_clause = technical_clause(data.get("t_bars"))
        _hist_short = technical_history_short(data.get("t_bars"))
        _fund_detail = (
            f"We couldn't get {ticker}'s fundamental or valuation data from any "
            "source right now. Rather than issue a Remove or Enter Now call off "
            "a fabricated neutral score, the app is holding the verdict. "
            "Re-check in a few minutes — data sources typically recover — or "
            "verify manually before acting. This is a data gap, not a change "
            "in the thesis."
        )
        if _t_missing and not _other_missing and _hist_short:
            _title = f"{ticker} — Can't Assess Right Now (price history too short)"
            _summary = (
                f"{_tech_clause[0].upper()}{_tech_clause[1:]}, so the composite "
                "score isn't trustworthy — no REMOVE or ENTER_NOW call is being "
                "made on it."
            )
            _detail = (
                f"We don't have enough price history for {ticker} to measure its "
                "trend. Rather than issue a Remove or Enter Now call off a "
                "fabricated neutral score, the app is holding the verdict. "
                "Re-check once more trading sessions have accrued, or verify "
                "manually before acting. This is a data gap, not a change in "
                "the thesis."
            )
            _missing_line = "Price history too short to measure the technical trend"
        elif _t_missing and not _other_missing:
            _title = f"{ticker} — Can't Assess Right Now (technical reading unavailable)"
            _summary = (
                f"{_tech_clause[0].upper()}{_tech_clause[1:]}, so the composite "
                "score isn't trustworthy — no REMOVE or ENTER_NOW call is being "
                "made on it."
            )
            _detail = (
                f"We couldn't compute a required technical reading for {ticker} "
                "from its recent prices (for example, a flat or halted quote). "
                "Rather than issue a Remove or Enter Now call off a fabricated "
                "neutral score, the app is holding the verdict. Re-check later or "
                "verify manually before acting. This is a data gap, not a change "
                "in the thesis."
            )
            _missing_line = "A required technical reading couldn't be computed from recent prices"
        elif _t_missing:
            _title = f"{ticker} — Can't Assess Right Now (data unavailable)"
            _summary = (
                "Fundamentals and/or valuation data couldn't be sourced from any "
                f"provider this session, and also {_tech_clause}, so the "
                "composite score isn't trustworthy — no REMOVE or ENTER_NOW call "
                "is being made on it."
            )
            _detail = (
                f"{_fund_detail} "
                + ("Its price history is also too short to measure the trend."
                   if _hist_short else
                   "A required technical reading also couldn't be computed from "
                   "its recent prices.")
            )
            _missing_line = (
                "Fundamentals and/or valuation data unavailable from all providers, "
                + ("and price history too short to measure the technical trend"
                   if _hist_short else
                   "and a required technical reading couldn't be computed from "
                   "recent prices")
            )
        else:
            _title = f"{ticker} — Can't Assess Right Now (data unavailable)"
            _summary = (
                "Fundamentals and/or valuation data couldn't be sourced from any "
                "provider this session, so the composite score isn't trustworthy — "
                "no REMOVE or ENTER_NOW call is being made on it."
            )
            _detail = _fund_detail
            _missing_line = "Fundamentals and/or valuation data unavailable from all providers"
        return _card(
            ticker, "DATA_UNAVAILABLE", score, rec_label, price, entry_lo, entry_hi,
            stop, None, earn_days,
            title=_title,
            summary=_summary,
            detail=_detail,
            conditions_met=[],
            conditions_missing=[_missing_line],
            institutional_lens=(
                "A verdict built on missing data is worse than no verdict at all — "
                "it looks confident while measuring nothing. The discipline here is "
                "the same one the Analysis page applies: withhold the call rather "
                "than guess."
            ),
        )

    # Risk/reward
    base_target = _f(targets.get("base")) if targets.get("base") else None
    # G-32 C4: the unrounded (6-dp canonical) measure, so 1.996 is not "2.00".
    _rr_m = entry_rr.measure(price, stop, base_target)
    rr = _rr_m["rr"] if _rr_m["state"] == "ok" else None

    # Entry zone analysis
    in_zone  = False
    near_zone = False
    pct_above = None
    if price and entry_hi and entry_lo:
        in_zone   = entry_lo <= price <= entry_hi
        pct_above = _pct_from_entry(price, entry_hi)
        near_zone = pct_above is not None and pct_above <= WATCHLIST_NEAR_ZONE_PCT

    net_rev = int(_f(revisions.get("net", 0)))

    # ── REMOVE ────────────────────────────────────────────────────────────────
    if "Sell" in rec_label or "Strong Sell" in rec_label or score < COMPOSITE_HOLD:
        return _card(
            ticker, "REMOVE", score, rec_label, price, entry_lo, entry_hi,
            stop, rr, earn_days,
            title=f"{ticker} — Thesis Broken (score {_score_txt(score)}/100)",
            summary=(
                f"Composite score {_score_txt(score)}/100 with a **{rec_label}** signal. "
                "The thesis that put this on the watchlist has not materialised — "
                "or conditions have deteriorated since you added it."
            ),
            detail=(
                f"Score {_score_txt(score)}/100 and a {rec_label} signal means both technical "
                "and fundamental signals are warning you away. "
                "There is no thesis to wait on here. "
                "**Remove from watchlist.** If you still believe in the long-term story, "
                f"set a price alert for when the composite score recovers above {WATCHLIST_CONSTRUCTIVE_SCORE:g} — "
                "then re-evaluate from scratch with fresh data."
            ),
            conditions_met=[],
            conditions_missing=[
                f"Score {_score_txt(score)}/100 — below the {COMPOSITE_HOLD:.0f} threshold for any buy consideration",
                f"Signal: {rec_label} — active bearish signal",
            ],
            institutional_lens=(
                "Institutional framework for watchlist management: a stock on your watchlist is a "
                "'thesis in progress.' When the composite signal turns bearish, the thesis has failed. "
                "Keeping a broken-thesis stock on the watchlist introduces cognitive bias — "
                "you start hoping for recovery rather than waiting for a genuine setup. "
                "The cost of removing is zero; the cost of anchoring to a broken thesis is real. "
                "Remove it. You can always re-add when conditions improve."
            ),
        )

    # ── HOLD OFF — EARNINGS IMMINENT ─────────────────────────────────────────
    if earn_soon and score >= WATCHLIST_CONSTRUCTIVE_SCORE:
        _s = _score_txt(score)
        _is_buy = score >= COMPOSITE_BUY
        return _card(
            ticker, "HOLD_OFF_EARNINGS", score, rec_label, price, entry_lo, entry_hi,
            stop, rr, earn_days,
            title=(
                f"{ticker} — Good Setup, But Earnings in {earn_days}d" if _is_buy
                else f"{ticker} — Constructive, But Earnings in {earn_days}d"
            ),
            summary=(
                (
                    f"Score {_s}/100 clears the {COMPOSITE_BUY:.0f} Buy bar and the setup looks constructive. "
                    f"But earnings are {earn_days} day(s) away — opening a position now "
                    "means your first session is a binary earnings event."
                ) if _is_buy else (
                    f"Score {_s}/100 is constructive but below the {COMPOSITE_BUY:.0f} Buy bar, "
                    f"and earnings are {earn_days} day(s) away — opening a position now "
                    "means your first session is a binary earnings event."
                )
            ),
            detail=(
                (
                    f"The technical and fundamental picture is solid (score {_s}/100). "
                    if _is_buy else
                    f"The picture is constructive but not yet a Buy (score {_s}/100; a Buy needs {COMPOSITE_BUY:.0f}). "
                )
                + f"However, with earnings in {earn_days} day(s), the next major move "
                "is determined by whether the company beats or misses consensus — "
                "not by any of the signals that drove this score. "
                "**Wait for the earnings report. Then evaluate the post-earnings setup.** "
                "A beat-and-raise typically creates a new entry opportunity on the post-print "
                "pullback. A miss gives you data that may change the thesis entirely."
            ),
            conditions_met=[
                (
                    f"Score {_s}/100 — above the {COMPOSITE_BUY:.0f} Buy threshold" if _is_buy
                    else f"Score {_s}/100 — at or above the {WATCHLIST_CONSTRUCTIVE_SCORE:.0f} constructive-setup bar"
                ),
                f"Signal: {rec_label}",
            ],
            conditions_missing=(
                [] if _is_buy else
                [f"Score below the {COMPOSITE_BUY:.0f} Buy threshold — a Watchlist Enter Now after earnings still needs it"]
            ) + [
                f"Earnings in {earn_days}d — binary risk makes entry timing poor",
                "Wait for post-earnings price action to establish new entry zone",
            ],
            institutional_lens=(
                "Opening a new position into an earnings event is paying for uncertainty twice — "
                "you haven't validated the thesis yet, and you're immediately facing a binary outcome. "
                "Institutional PM approach: 'New positions get established after confirmation, not before binary events.' "
                "If the report is strong, you'll have a clear thesis and better information. "
                "If it's weak, you'll have avoided a potentially significant loss on a brand-new position. "
                "Patience here is not timidity — it's precision."
            ),
        )

    # ── ENTER NOW ─────────────────────────────────────────────────────────────
    # R:R must be VALIDATED (>= 2:1), not merely "unknown." A missing R:R means
    # we don't have a target price — that's incomplete homework, not a green light.
    if score >= COMPOSITE_BUY and (in_zone or near_zone) and rr is not None and rr >= RR_ENTRY_MIN:
        # Portfolio risk gate: ENTER_NOW from this advisor only sees the single
        # stock — it must also respect portfolio-level concentration and beta.
        ticker_beta = (data.get("risk_metrics") or {}).get("beta")
        gate        = _portfolio_risk_gate(ticker_beta, portfolio_ctx, ticker)

        if gate and gate["severity"] == "hard" and gate["kind"] == "sector_unknown":
            # Data abstention, NOT a breach (owner decision D1, 2026-09-30):
            # the ticker's sector couldn't be classified, so the sector-ceiling
            # check couldn't run. Fail closed: no entry today. The breach card's
            # "trim the sector / open a small position" advice would be false
            # here, so this branch has its own copy.
            return _card(
                ticker, "NEAR_ENTRY", score, rec_label, price, entry_lo, entry_hi,
                stop, rr, earn_days,
                title=f"{ticker} — Setup Ready, But Sector Check Couldn't Run",
                summary=(
                    f"Score {_score_txt(score)}/100 — the stock-level setup is a go. "
                    "But this ticker's sector couldn't be identified, so the sector-concentration "
                    "check couldn't run. It isn't recommended today."
                ),
                detail=(
                    f"{gate['reason']} "
                    "Nothing was breached; the check simply had no sector to test. "
                    "It will re-evaluate automatically once the sector is known (for example, "
                    "after the ticker is added to the curated sector map)."
                ),
                conditions_met=[
                    f"Score {_score_txt(score)}/100 — above {COMPOSITE_BUY:.0f} threshold",
                    f"Signal: {rec_label}",
                    f"R:R {rr:.1f}:1 — above {RR_ENTRY_MIN:.0f}:1 minimum" if rr else "Risk/reward acceptable",
                ],
                conditions_missing=[
                    "Sector unknown — the sector-concentration check couldn't run",
                ],
                institutional_lens=(
                    "A portfolio-fit check that can't run is not a pass. When a required input "
                    "is missing, the disciplined default is to wait rather than enter on an "
                    "unverified fit."
                ),
                portfolio_caution=gate["reason"],
                # No gate id is ledgered for this kind (gate_ledger._WATCHLIST_KIND
                # has no "sector_unknown" entry): a data abstention, not a policy gate.
                suppression_kind=gate["kind"],
                gate_value=gate.get("gate_value"),
                gate_threshold=gate.get("gate_threshold"),
            )

        if gate and gate["severity"] == "hard" and gate["kind"] in _FIT_ABSTENTION_COPY:
            # Data abstention, NOT a breach (entry-fail-closed C2a): the portfolio-fit
            # (or beta) check couldn't run, so a Buy isn't called today. Same shape as
            # the sector_unknown card above; the breach card's "trim the sector /
            # open a small position" advice would be false here. No gate id is
            # ledgered for these kinds (not in gate_ledger._WATCHLIST_KIND).
            _cp = _FIT_ABSTENTION_COPY[gate["kind"]]
            return _card(
                ticker, "NEAR_ENTRY", score, rec_label, price, entry_lo, entry_hi,
                stop, rr, earn_days,
                title=f"{ticker} — Setup Ready, But {_cp['title']}",
                summary=(
                    f"Score {_score_txt(score)}/100 — the stock-level setup is a go. "
                    f"But {_cp['summary']} It isn't recommended today."
                ),
                detail=(
                    f"{gate['reason']} "
                    "Nothing was breached; the check simply couldn't run. "
                    "It will re-evaluate automatically the next time it can."
                ),
                conditions_met=[
                    f"Score {_score_txt(score)}/100 — above {COMPOSITE_BUY:.0f} threshold",
                    f"Signal: {rec_label}",
                    f"R:R {rr:.1f}:1 — above {RR_ENTRY_MIN:.0f}:1 minimum" if rr else "Risk/reward acceptable",
                ],
                conditions_missing=[_cp["missing"]],
                institutional_lens=(
                    "A portfolio-fit check that can't run is not a pass. When a required input "
                    "is missing, the disciplined default is to wait rather than enter on an "
                    "unverified fit."
                ),
                portfolio_caution=gate["reason"],
                suppression_kind=gate["kind"],
                gate_value=gate.get("gate_value"),
                gate_threshold=gate.get("gate_threshold"),
            )

        if gate and gate["severity"] == "hard":
            # Hard breach — downgrade to NEAR_ENTRY. WatchlistFitBlockHedge (2026-12-28): the card
            # states the hold and when it lifts; the half/quarter-size and trim / reduce-beta
            # alternatives were a second voice beside the decision and are gone.
            _r = str(gate["reason"]).strip()
            if not _r.endswith((".", "!", "?")):
                _r += "."
            _fit_card = _card(
                ticker, "NEAR_ENTRY", score, rec_label, price, entry_lo, entry_hi,
                stop, rr, earn_days,
                title=f"{ticker} — Setup Ready, But Portfolio Fit Blocks Entry",
                summary=(
                    f"Score {_score_txt(score)}/100 — the stock-level setup is a go. "
                    "However, opening this position now would breach a portfolio risk limit."
                ),
                detail=f"Not buying today: {_r} It is reconsidered when the breach clears.",
                conditions_met=[
                    f"Score {_score_txt(score)}/100 — above {COMPOSITE_BUY:.0f} threshold",
                    f"Signal: {rec_label}",
                    f"R:R {rr:.1f}:1 — above {RR_ENTRY_MIN:.0f}:1 minimum" if rr else "Risk/reward acceptable",
                ],
                conditions_missing=[
                    f"Portfolio fit: {gate['reason']}",
                ],
                institutional_lens=(
                    "Stock-level signals and portfolio-level fit are two separate filters. "
                    "A stock can be a perfect entry in isolation and a poor decision relative to "
                    "what you already own. Institutional risk frameworks apply both gates: "
                    "thesis confirmation first, portfolio fit second. "
                    "When the fit gate fails, the discipline is to wait. "
                    "Skipping this check is how concentration and beta drift quietly accumulate."
                ),
                portfolio_caution=gate["reason"],
                # Gate Suppression Ledger (roadmap B2, 2026-09-13) — this is
                # the ONLY branch that emits G-05/G-06 (discriminated by
                # gate["kind"]); every other card leaves these None.
                suppression_kind=gate["kind"],
                gate_value=gate.get("gate_value"),
                gate_threshold=gate.get("gate_threshold"),
            )
            # GroupCapUnnamedBehindHold C3 (display only): when the correlated-group cap would
            # ALSO hold this name, the card names it. Nothing else on the card changes.
            if group_read is not None:
                _g_line = _group_also_line(group_read, ticker, data)
                if _g_line:
                    _fit_card["conditions_missing"].append(_g_line)
            return _fit_card

        soft_caution = gate["reason"] if (gate and gate["severity"] == "soft") else None

        # Pre-purchase deterioration warning (2026-09-16, ENVA incident
        # follow-on to the 2026-09-11 ON/F-39i Grow Today fix) — warn-only,
        # never suppresses or downgrades this ENTER_NOW call. Describes the
        # CANDIDATE STOCK's own chart, not a position (the user doesn't own
        # it yet). Scoped to this clean pass-through branch only — the
        # hard-breach-downgraded NEAR_ENTRY case above and every other
        # action branch deliberately do not compute this.
        # Shared new-entry check (chunk 3): AFTER the hard fit gates above, so a
        # G-05/G-06/G-13 downgrade keeps precedence. Only this branch is
        # affected (D9) — REMOVE/NEAR_ENTRY/WAIT/HOLD_OFF_EARNINGS are untouched.
        # Computed BEFORE the hold decision so a held card carries them too
        # (chunk-3 review item 6). Pure; the legacy path's output is unchanged.
        # D1 C2 (R4): the candidate's chart line is read from the SAME completed-bar read the
        # own-chart hold (G-42) uses, so a buy card never carries an EXIT-tier line and the page,
        # Home and the cron can't disagree. `as_of` None (no entry ctx, not wired) = no line, never
        # the old reader (which read today's partial bar and the bundle's SMA column).
        _chart_as_of = entry_ctx.get("as_of") if isinstance(entry_ctx, dict) else None
        _cand_det = _own_chart.candidate_flag(_own_chart.read(data.get("df"), _chart_as_of), price)
        _det_warning = exit_advisor.candidate_deterioration_caption(
            _cand_det, ticker, verdict_phrase="ENTER NOW",
        )
        # The chart description with no verdict clause: 📋 Watchlist shows it instead of the
        # ENTER NOW caption on a Ready card that is not a sized buy today
        # (WatchlistDetCaptionEnterNow; `watchlist_mirror.card_text`).
        _det_chart_only = exit_advisor.candidate_deterioration_caption(
            _cand_det, ticker, verdict_phrase=None,
        )
        # A held card is not an ENTER NOW call: same flag, its own phrase.
        _det_warning_held = exit_advisor.candidate_deterioration_caption(
            _cand_det, ticker, verdict_phrase="ready on its own numbers",
        )

        _entry_unchecked = None
        _entry_passed = None
        if entry_ctx is not None:
            try:
                _chk = _entry_elig.entry_check(
                    bundle=data,
                    tone_state=entry_ctx.get("tone_state"),
                    sector=entry_ctx.get("sector"),
                    macro_map=entry_ctx.get("macro_map"),
                    news=entry_ctx.get("news"),
                    earnings_days=earn_days,
                    gate_ids={"tone": "G-29", "macro": "G-28", "trend": "G-37",
                              "stretch": "G-40", "deterioration": "G-42"},
                    ticker=ticker,
                    news_read_failed=entry_ctx.get("news_read_failed", False),
                    # Buy-check C5 chunk B: False = the surface's strict journal read
                    # failed (a `trades_unread` abstention; no ledger row, so no
                    # _HOLD_SUPPRESSION_KIND entry). None = not wired: no hold.
                    trades_read=entry_ctx.get("trades_read"),
                    # Entry-holds Batch A1: the S&P 500 trend hold (G-37 when it is the
                    # sole hold; `trend_unread` is an abstention, no row). None = not
                    # wired: no hold.
                    trend_state=entry_ctx.get("trend_state"),
                    # B3 / entry timing C1: the price-stretch hold (G-40 when it is the
                    # sole hold; `stretch_unread` is an abstention, no row). `as_of` None =
                    # not wired: no hold. `grow_lane` True = Grow Today's own name.
                    as_of=entry_ctx.get("as_of"),
                    grow_lane=entry_ctx.get("grow_lane"),
                    # XcheckBuyHold C1: the two price sources disagree (an abstention: no
                    # gate id, no ledger row of its own). None = not wired: no hold.
                    price_check=entry_ctx.get("price_check"),
                )
            except Exception:
                _chk = None   # fail CLOSED: _entry_held_card builds check_failed
            _held_args = (score, rec_label, price, entry_lo, entry_hi,
                          stop, rr, earn_days, in_zone)
            # A card built with no usable check result (a crashed or malformed check) is a
            # check_failed card: it never carries the EXIT-tier chart line (a second voice beside a
            # held card whose own-chart check never ran), whatever the chart reads.
            _det_held_blind = (None if (isinstance(_cand_det, dict)
                                        and _cand_det.get("tier") == exit_advisor.EXIT)
                               else _det_warning_held)
            try:
                _held_card = _entry_held_card(
                    ticker, _chk, *_held_args,
                    portfolio_caution=soft_caution,
                    deterioration_warning=(_det_warning_held if isinstance(_chk, dict)
                                           else _det_held_blind),
                )
                _unchk = None if _chk is None else _chk.get("unchecked")
                _entry_unchecked = [] if _unchk is None else list(_unchk)
                _pass = None if _chk is None else _chk.get("passed")
                _entry_passed = [] if _pass is None else [dict(p) for p in _pass]
            except Exception:
                # A malformed check result must still be a VISIBLE held card,
                # never a dropped name (chunk-3 review item 2).
                _held_card = _entry_held_card(
                    ticker, None, *_held_args,
                    portfolio_caution=soft_caution, deterioration_warning=_det_held_blind,
                )
            if _held_card is not None:
                # GroupCapUnnamedBehindHold C3 (display only): when the correlated-group cap would
                # ALSO hold this name, the card names it in `group_also_held` (a str). It is never
                # added to `holds` / `conditions_missing`, so no check that decides from those
                # (the banner's held-only-by lists, the cron's trend-held record) changes, and the
                # binding hold, `hold_kind`, `suppression_kind` and the gate columns are untouched.
                if group_read is not None and isinstance(_held_card, dict):
                    _g_line = _group_also_line(group_read, ticker, data)
                    if _g_line:
                        _held_card["group_also_held"] = _g_line
                return _held_card

        # ClusterWeightUncapped C2b: the correlated-group cap is the LAST step, so a name an
        # earlier gate held (fit, trend, tone, macro, news, earnings) never reaches it and its
        # card and ledger row are unchanged. None = not wired.
        if group_read is not None:
            _group_card = _group_held_card(
                ticker, data, group_read, score, rec_label, price, entry_lo, entry_hi,
                stop, rr, earn_days, in_zone)
            if _group_card is not None:
                return _group_card

        # Buy-check C3b: when the earnings check passed WITH a note (no date announced,
        # or it just reported), the card says so instead of "No imminent earnings risk".
        _earn_pass = next((p.get("detail") for p in (_entry_passed or [])
                           if isinstance(p, dict) and p.get("check") == "earnings"
                           and p.get("detail")), None)
        # C2 (B3): a stretch check that RAN and measured says so (the in-lane note has no
        # `stretch` figure and is skipped: Grow Today decides that name's entry).
        _stretch_pass = next((p.get("detail") for p in (_entry_passed or [])
                              if isinstance(p, dict) and p.get("check") == "stretch"
                              and p.get("stretch") is not None and p.get("detail")), None)
        # An eligible ENTER_NOW can still carry `entry_unchecked` notes (a check that could
        # not run, e.g. news unread): the summary says "ran pass", never "every check passes".
        _n_unchk = len(_entry_unchecked) if _entry_unchecked else 0
        _enter_tail = (
            f". The entry checks that ran pass ({_n_unchk} couldn't run, named below): "
            "open the position today."
            if _n_unchk else ". Every entry check passes: open the position today."
        )
        _enter_card = _card(
            ticker, "ENTER_NOW", score, rec_label, price, entry_lo, entry_hi,
            stop, rr, earn_days,
            title=f"{ticker} — Ready to Enter",
            summary=(
                f"Score {_score_txt(score)}/100"
                + (f" · R:R {rr:.1f}:1" if rr else "")
                + _enter_tail
            ),
            detail=(
                f"The setup you were waiting for has arrived. Score {_score_txt(score)}/100 confirms "
                f"the thesis is intact. "
                # C2 (B3): the call is stated, not the zone as a condition; the zone stays as the
                # range the entry is made in (ENTER_NOW needs a zone, so lo / hi are present).
                + (f"Enter within today's range of ${entry_lo:.2f}–${entry_hi:.2f}. "
                   if entry_lo and entry_hi else "")
                + (f"Risk/reward is {rr:.1f}:1 — well above the {RR_ENTRY_MIN:.0f}:1 minimum. " if rr else "")
                # Deliberately does NOT say "use the position sizing below": that
                # panel is WITHHELD whenever the portfolio value is unknown
                # (F-261 refuses to size against a book it cannot measure), and
                # a cold session reaching this card was shown an instruction to
                # use something that was not on screen — verified live
                # 2026-08-28. An advisor must not assert that a UI affordance
                # exists; it cannot see its own renderer. Same root-cause family
                # as the **bold**-into-raw-HTML leak fixed in the same commit:
                # a string authored for one context, emitted into another.
                + f"**Open the position**, sized to your risk rules. "
                "Place the ATR stop immediately on entry — do not hold without a stop."
            ),
            conditions_met=[
                f"Score {_score_txt(score)}/100 — above {COMPOSITE_BUY:.0f} threshold",
                f"Signal: {rec_label}",
                # C2 (B3): the stretch check's own pass line when it ran and measured; nothing
                # for a name in Grow Today's lane or an unwired check (the zone is no condition).
                (f"Price {_stretch_pass}" if _stretch_pass else ""),
                f"R:R {rr:.1f}:1 — above {RR_ENTRY_MIN:.0f}:1 minimum" if rr else "Risk/reward acceptable",
                (f"Earnings: {_earn_pass}" if _earn_pass else "No imminent earnings risk")
                if not earn_soon else "",
            ],
            # Deliberately EMPTY on this branch (2026-08-28). It used to carry
            # `f"Portfolio fit caution: {soft_caution}"` — the same string
            # already passed to `portfolio_caution` below — so the card filed a
            # SOFT caution under the renderer's "⏳ Conditions pending" header
            # while simultaneously saying its summary's old "all conditions align" line for opening a
            # position" in its own summary and "READY TO ENTER" as its action.
            # Three claims, two of them contradicting the third, from one
            # branch. A soft concern by definition is NOT an unmet condition:
            # this branch is reached precisely because every condition passed.
            #
            # Nothing is lost by dropping it. `portfolio_caution` renders the
            # same caution text in an amber banner ABOVE this section (not
            # byte-identical — the deleted entry carried a "Portfolio fit
            # caution: " prefix — but the same information). Review traced the
            # reachability rather than assuming it: both `continue`s in the
            # render loop precede BOTH renders, so they skip symmetrically, and
            # the banner draws at FULL WIDTH in the container body while this
            # section sat inside the left column of a 2-column split. The
            # surface kept is strictly more reachable than the one removed.
            # `conditions_missing` had no
            # other content here — so the section (and its misleading header)
            # simply does not render now. app.py ~23183 is its only consumer;
            # it does not reach the email path.
            conditions_missing=[],
            institutional_lens=(
                "The hardest discipline in investing is not the analysis — it's the execution. "
                "When a watchlist stock finally hits its entry zone with a confirmed thesis, "
                "the tendency is to hesitate: 'Maybe I should wait a bit longer.' "
                "Professional traders call this 'entry paralysis' — it's the flip side of chasing. "
                "You did the work by building the watchlist. The setup you planned for is here. "
                "Execute the plan. Adjust the stop as the position matures."
            ),
            portfolio_caution=soft_caution,
            deterioration_warning=_det_warning,
        )
        if _entry_unchecked is not None:
            _enter_card["entry_unchecked"] = _entry_unchecked
        if _entry_passed is not None:
            _enter_card["entry_passed"] = _entry_passed
        if _det_chart_only is not None:
            _enter_card["deterioration_chart_only"] = _det_chart_only
        return _enter_card

    # ── NEAR ENTRY — price already in zone, R:R not yet validated ───────────
    # ENTER_NOW requires rr is not None and rr >= RR_ENTRY_MIN. When price is
    # already IN the entry zone but that condition fails (no target price at
    # all, or a computed R:R below the minimum), pct_above is <= 0 (at/below
    # entry_hi) -- the generic "Approaching Entry Zone (+0.0% above zone)" /
    # approaching-the-zone copy (a pullback is awaited) just below is actively wrong here:
    # price isn't approaching anything, it already arrived. The real blocker
    # is R:R, not price distance -- say that instead. Found 2026-07-27 while
    # writing regression tests, fixed 2026-07-28 (see project_test_automation
    # memory / docs/plans/test-automation.md).
    if score >= COMPOSITE_BUY and in_zone and (rr is None or rr < RR_ENTRY_MIN):
        if rr is not None:
            rr_reason = f"R:R is only {fmt_ratio_vs(rr, RR_ENTRY_MIN)}:1 — below the {RR_ENTRY_MIN:.0f}:1 minimum"
        elif base_target is None:
            rr_reason = "no validated price target, so risk/reward can't be computed"
        elif _rr_m.get("why") == "stop_not_below_entry":
            rr_reason = "today's price is at or below its stop, so risk/reward can't be computed"
        elif _rr_m.get("state") == "no_upside":
            rr_reason = "price is at or above its base target, so there's no room to the target"
        else:
            rr_reason = "the price or stop needed for risk/reward is missing"
        if rr is None:
            _nt_title = (
                f"{ticker} — R:R Not Validated (No Price Target)"
                if base_target is None else f"{ticker} — R:R Can't Be Computed"
            )
            return _card(
                ticker, "NEAR_ENTRY", score, rec_label, price, entry_lo, entry_hi,
                stop, rr, earn_days,
                title=_nt_title,
                summary=f"Score {_score_txt(score)}/100. Not an entry today: {rr_reason}.",
                detail=(
                    (
                        f"The thesis is solid (score {_score_txt(score)}/100, {rec_label}), but {rr_reason}. "
                        "Refresh analyst targets (or set one manually) and re-check before opening "
                        "the position — entering without a validated R:R is incomplete homework, "
                        "not a green light."
                    ) if base_target is None else (
                        f"The thesis is solid (score {_score_txt(score)}/100, {rec_label}), but {rr_reason}. "
                        "Re-check on 📈 Analysis before opening the position — an entry without "
                        "a computable R:R isn't a green light."
                    )
                ),
                conditions_met=[
                    f"Score {_score_txt(score)}/100 — above {COMPOSITE_BUY:.0f} threshold",
                    f"Signal: {rec_label}",
                ],
                conditions_missing=[
                    f"Risk/reward not validated — {rr_reason}"
                    if base_target is None else
                    f"Risk/reward can't be computed — {rr_reason}",
                ],
                institutional_lens=_G13_LENS if base_target is None else _G13_NO_RR_LENS,
                # Gate Suppression Ledger (roadmap B2, 2026-09-13) — this branch
                # is G-13 specifically (in-zone, R:R not validated). The separate
                # "approaching zone" NEAR_ENTRY branch below (no R:R involved)
                # must NEVER set this — that is the load-bearing boundary a test
                # asserts directly.
                suppression_kind="rr",
                gate_value=rr,
                gate_threshold=RR_ENTRY_MIN,
            )
        _pb = rr_pullback.pullback_to_rr(price, stop, base_target, targets.get("base_source"))
        _pb_ok = _pb["state"] == "ok"
        _pb_summary = ""
        if _pb_ok:
            # -0.05: display-rounding boundary for the .1f format (avoids printing
            # "-0.0%"), not a decision threshold.
            _pb_where = (
                f" ({_pb['pct']:.1f}%)" if _pb["pct"] <= -0.05
                else ", less than 0.1% below today's price"
            )
            _pb_summary = (
                f" R:R reaches {RR_ENTRY_MIN:g}:1 if price pulls back to about "
                f"${_pb['price']:.2f}{_pb_where}."
            )
        elif _pb["state"] == "beyond_stop":
            _pb_summary = (
                f" Reaching {RR_ENTRY_MIN:g}:1 would take a pullback past today's stop "
                "level, so this isn't a near-term entry."
            )
        elif _pb["state"] == "target_moves":
            _chosen = targets.get("analyst_target")
            _chosen_ok = (
                entry_rr._finite(_chosen) and float(_chosen) > 0
            )
            if _chosen_ok:
                _pb_summary = (
                    " This name trades at or above its analyst target, so its base target "
                    "is rebuilt from today's price (nearest resistance, momentum or a flat "
                    "placeholder) and can fall with it: a pullback doesn't reliably lift "
                    "R:R, so there's no pullback price to watch."
                )
            elif targets.get("base_source"):
                _pb_summary = (
                    " No analyst target qualified for this name, so its base target is "
                    "rebuilt from today's price (nearest resistance, momentum or a flat "
                    "placeholder) and can fall with it: a pullback doesn't reliably lift "
                    "R:R, so there's no pullback price to watch."
                )
            else:
                _pb_summary = (
                    " Where this name's base target came from isn't recorded, so no "
                    "pullback price is shown."
                )
        if _pb["state"] in ("ok", "beyond_stop"):
            _pb_explain = (
                "A pullback raises R:R here because the analyst target stays put while the "
                "stop trails the price at the same ATR distance: the risk stays about the "
                "same and the room to the target grows."
            )
        elif _pb["state"] == "target_moves":
            _pb_explain = "No pullback price is shown for this target type."
        else:
            _pb_explain = ""
        _pb_detail = (
            f" Set a price alert at about ${_pb['price']:.2f}. It's an estimate: the target "
            "and ATR move daily, and if price gets there the app re-checks the score and "
            "every gate before calling an entry; it is not a buy order."
            if _pb_ok else ""
        )
        return _card(
            ticker, "NEAR_ENTRY", score, rec_label, price, entry_lo, entry_hi,
            stop, rr, earn_days,
            title=f"{ticker} — R:R Below {RR_ENTRY_MIN:g}:1 at Today's Price",
            summary=f"Score {_score_txt(score)}/100, but {rr_reason}." + _pb_summary,
            detail=(
                f"The thesis is solid (score {_score_txt(score)}/100, {rec_label}), but {rr_reason}: "
                "the target is too close for today's price. "
                + _pb_explain
                + _pb_detail
            ),
            conditions_met=[
                f"Score {_score_txt(score)}/100 — above {COMPOSITE_BUY:.0f} threshold",
                f"Signal: {rec_label}",
            ],
            conditions_missing=[
                f"Risk/reward too low — {rr_reason}",
                (f"R:R reaches {RR_ENTRY_MIN:g}:1 at about ${_pb['price']:.2f}" if _pb_ok else ""),
            ],
            institutional_lens=_G13_LOW_RR_LENS,
            # Gate Suppression Ledger — same G-13 contract as the branch above.
            suppression_kind="rr",
            gate_value=rr,
            gate_threshold=RR_ENTRY_MIN,
            rr_pullback=_pb,
        )

    # ── NEAR ENTRY ───────────────────────────────────────────────────────────
    # The live entry zone is centred on today's price (bundle_loader → targets.entry_zone), so this and WAIT_ENTRY below rarely fire; R:R (G-13 above) is what holds back a name that has run. Kept as a safety net for a zone not built from today's price.
    if score >= COMPOSITE_BUY and pct_above is not None and pct_above <= WATCHLIST_APPROACHING_ZONE_PCT:
        return _card(
            ticker, "NEAR_ENTRY", score, rec_label, price, entry_lo, entry_hi,
            stop, rr, earn_days,
            title=f"{ticker} — Not an Entry Today ({pct_above:+.1f}% above today's entry zone)",
            summary=(
                f"Score {_score_txt(score)}/100 and a {rec_label} signal, but the price is "
                f"{abs(pct_above):.1f}% above today's entry zone. Not an entry today."
            ),
            detail=(
                f"The thesis is solid (score {_score_txt(score)}/100, {rec_label}). "
                f"Price at ${price:.2f} is {abs(pct_above):.1f}% above the entry zone top "
                f"(${entry_hi:.2f}). The app calls an entry only inside the zone or within "
                f"{WATCHLIST_NEAR_ZONE_PCT:g}% of its top, with R:R at or above "
                f"{RR_ENTRY_MIN:g}:1; it re-checks every time you open this page."
            ),
            conditions_met=[
                f"Score {_score_txt(score)}/100 — above {COMPOSITE_BUY:.0f} threshold",
                f"Signal: {rec_label}",
                f"Thesis intact — within {WATCHLIST_APPROACHING_ZONE_PCT:g}% of entry zone",
            ],
            conditions_missing=[
                f"Price {abs(pct_above):.1f}% above the entry zone — not an entry today",
                (f"R:R {fmt_ratio_vs(rr, RR_ENTRY_MIN)}:1 — currently below {RR_ENTRY_MIN:.0f}:1 target at this price" if rr and rr < RR_ENTRY_MIN else ""),
            ],
            institutional_lens=(
                "An entry is called only when price, score and R:R line up on the same day. "
                "Above the zone the stop sits further from the entry and R:R falls, so the app "
                "holds the call and re-checks it each visit."
            ),
        )

    # ── WAIT FOR ENTRY ───────────────────────────────────────────────────────
    if score >= COMPOSITE_BUY:
        dist_str = f"{abs(pct_above):.1f}% above entry zone" if pct_above is not None else "above entry zone"
        return _card(
            ticker, "WAIT_ENTRY", score, rec_label, price, entry_lo, entry_hi,
            stop, rr, earn_days,
            title=f"{ticker} — Strong Thesis, Wrong Price ({dist_str})",
            summary=(
                f"Score {_score_txt(score)}/100 confirms the thesis is intact, but the price is "
                f"{dist_str}. Not an entry today."
            ),
            detail=(
                f"Everything about {ticker} looks right at the fundamental and technical level "
                f"(score {_score_txt(score)}/100, {rec_label}). "
                "The problem is price: the stock has moved away from the entry zone, "
                "which means your stop would be set further from current price and "
                "your risk/reward is now worse than when you added it to the watchlist. "
                "Not an entry today; the app re-checks every time you open this page."
            ),
            conditions_met=[
                f"Score {_score_txt(score)}/100 — above {COMPOSITE_BUY:.0f} threshold",
                f"Signal: {rec_label}",
                "Thesis intact",
            ],
            conditions_missing=[
                f"Price {dist_str} — entry R:R no longer optimal",
            ],
            institutional_lens=(
                "The watchlist is where patience creates alpha. Institutional PMs explicitly separate "
                "'I like this stock' from 'I like this stock AT THIS PRICE.' "
                "A stock with a great thesis trading 15% above your entry zone is not a buy — "
                "the app calls the entry only when the price is back at the zone, not before. "
                "The patience to wait for the right price is what separates disciplined investors "
                "from those who are always buying tops and selling bottoms. "
                "The app holds the call until the price is back at the zone."
            ),
        )

    # ── WAIT FOR CATALYST ────────────────────────────────────────────────────
    return _card(
        ticker, "WAIT_CATALYST", score, rec_label, price, entry_lo, entry_hi,
        stop, rr, earn_days,
        title=f"{ticker} — Monitoring for Catalyst (score {_score_txt(score)}/100)",
        summary=(
            f"Score {_score_txt(score)}/100 — above the remove threshold but not yet at "
            f"conviction level ({COMPOSITE_BUY:.0f}+). Mixed signals suggest waiting for a clearer setup."
        ),
        detail=(
            f"Score {_score_txt(score)}/100 places {ticker} in the 'monitoring' zone — "
            "fundamentals and technical signals are mixed. "
            "This is not a clear buy setup yet. "
            f"**Keep on watchlist and wait for one of:** a composite score break above {COMPOSITE_BUY:.0f}, "
            "a positive earnings surprise that re-rates the fundamentals, "
            "or a sector rotation that confirms the thesis. "
            "The stock is worth watching but does not yet meet the bar for capital deployment."
        ),
        conditions_met=[
            f"Score {_score_txt(score)}/100 — above remove threshold",
            "Thesis partially supported",
        ],
        conditions_missing=[
            f"Score {_score_txt(score)}/100 — needs to reach {COMPOSITE_BUY:.0f}+ for conviction entry",
            f"Signal {rec_label} — needs Buy or Strong Buy",
            "No specific catalyst confirmed yet",
        ],
        institutional_lens=(
            "A 'monitoring' position on the watchlist is intentional capital preservation. "
            "Institutional approach: the watchlist is not just a holding area — it's an active "
            "queue of theses at various stages of validation. "
            f"A score below {COMPOSITE_BUY:.0f} means the market hasn't yet confirmed your thesis. "
            "Deploying capital before confirmation is speculation; waiting for confirmation is investing. "
            "The catalysts to watch for: analyst rating changes turning positive, "
            "a sector re-rating, or a technical breakout above a well-defined resistance level. "
            "Until one of those arrives, the watchlist is the right home for this name."
        ),
    )


def _card(
    ticker, action, score, signal, price, entry_lo, entry_hi,
    stop, rr, earn_days, title, summary, detail,
    conditions_met, conditions_missing, institutional_lens,
    portfolio_caution: str | None = None,
    # Gate Suppression Ledger (roadmap B2, 2026-09-13) — additive, default
    # None so every ordinary card (that never goes through a suppression
    # branch) is unaffected. Only the hard-breach (G-05/G-06) and in-zone-R:R
    # (G-13) branches set these. Consumed by
    # gate_ledger.build_watchlist_suppression_rows.
    suppression_kind: str | None = None,
    gate_value: float | None = None,
    gate_threshold: float | None = None,
    # Warn-only pre-purchase deterioration disclosure (2026-09-16, ENVA
    # incident follow-on to F-39i) — set ONLY by the clean ENTER_NOW
    # pass-through branch. Additive display string; never influences action,
    # score, rr, or any gate/suppression field above.
    deterioration_warning: str | None = None,
    # R:R-pullback estimate (2026-10-28) — additive, display-only; set ONLY by
    # the G-13 branch. The dict from rr_pullback.pullback_to_rr, or None.
    rr_pullback: dict | None = None,
) -> dict:
    priority = _ACTION_PRIORITY.get(action, "MONITOR")

    # Readiness score 0–100: how close is this to a full green-light?
    pts = 0
    if score >= COMPOSITE_BUY:    pts += 35
    elif score >= WATCHLIST_READINESS_SCORE_PARTIAL: pts += 20
    elif score >= COMPOSITE_HOLD: pts += 10
    if action in ("ENTER_NOW",):       pts += 35
    elif action in ("ENTRY_HELD",):    pts += 25   # below ENTER_NOW: held, not ready to act on
    elif action in ("NEAR_ENTRY",):    pts += 25
    elif action in ("WAIT_ENTRY",):    pts += 15
    elif action in ("WAIT_CATALYST",): pts += 5
    if rr and rr >= RR_ENTRY_MIN:     pts += 20
    elif rr and rr >= WATCHLIST_READINESS_RR_PARTIAL: pts += 10
    if earn_days is None or earn_days > WATCHLIST_READINESS_EARN_CLEAR_DAYS: pts += 10
    elif earn_days > WATCHLIST_READINESS_EARN_NEAR_DAYS: pts += 5
    readiness_pct = min(100, pts)

    return {
        "ticker":             ticker,
        "action":             action,
        "priority":           priority,
        "score":              score,
        "signal":             signal,
        "price":              price,
        "entry_lo":           entry_lo,
        "entry_hi":           entry_hi,
        "stop":               stop,
        "rr":                 rr,
        "earn_days":          earn_days,
        "readiness_pct":      readiness_pct,
        "title":              title,
        "summary":            summary,
        "detail":             detail,
        "conditions_met":     [c for c in conditions_met if c],
        "conditions_missing": [c for c in conditions_missing if c],
        "institutional_lens":       institutional_lens,
        "portfolio_caution":  portfolio_caution,
        "suppression_kind":   suppression_kind,
        "gate_value":         gate_value,
        "gate_threshold":     gate_threshold,
        "deterioration_warning": deterioration_warning,
        "rr_pullback":        rr_pullback,
    }


_G13_LENS = (
    "Price being right is necessary but not sufficient. A validated risk/reward "
    "ratio requires a real target, not just an entry zone. Institutional desks "
    "never size a position off price alone — target, stop, and entry all have to "
    "line up before capital moves. Refresh the data before entering; don't skip the check."
)

_G13_LOW_RR_LENS = (
    "A target isn't enough on its own: at today's price the room to it is too "
    "small for the risk to the stop. Institutional desks size off target, stop and "
    f"entry together, and here they don't line up yet. Below {RR_ENTRY_MIN:g}:1, each "
    f"dollar at risk to the stop has less than {RR_ENTRY_MIN:g} dollars of room to "
    "the target, so the trade doesn't pay enough for being wrong. The app holds the entry until they do."
)

_G13_NO_RR_LENS = (
    "A target is only half the check: risk/reward also needs a stop below today's "
    "price and room up to the target. When either is missing the ratio can't confirm "
    "the entry, so institutional desks wait rather than size a position off price alone."
)

_HOLD_SUPPRESSION_KIND = {"tone": "entry_tone", "macro": "entry_macro",
                          "trend": "entry_trend", "stretch": "entry_stretch",
                          "deterioration": "entry_deterioration"}


def _hold_suppression_kind(kind, holds, chart_asset=None) -> "str | None":
    """The ledger kind of an ENTRY_HELD card. G-28 / G-29 follow the binding hold; the
    trend hold (G-37) is ledgered ONLY when every hold on the card is the trend, the stretch
    or the stretch abstention (B3: a trend + stretch name still counts in the would-have-been
    Enter Now population, so the G-37 cell is unchanged while the trend binds); a name also
    held by another abstention or a policy hold writes no G-37 row. The stretch hold (G-40) is
    ledgered ONLY when it is the sole hold; `stretch_unread` writes nothing. XcheckBuyHold C1: a
    `price_dispute` hold is a data abstention that never changes either rule (it is allowed
    beside the trend and the stretch), so every G-37 / G-40 ledger row is the same as it was
    without the dispute. D1 C2: the own-chart hold (G-42) never changes either rule: `deterioration`
    and `deterioration_unread` are allowed beside the trend and the stretch, so every G-37 / G-40 row
    is the same as before. The own-chart hold itself is ledgered ONLY when every hold on the card is
    `deterioration` or `price_dispute` (the stretch rule, so a name stacked behind another hold writes
    that hold's row, never a second one) and the card is not a FUND (`chart_asset` "etf": the ledger
    has no asset-type column, so a fund hold writes no row and the retire read stays stocks-only,
    R2); `deterioration_unread` writes nothing."""
    sk = _HOLD_SUPPRESSION_KIND.get(kind)
    if kind == "trend" and not all(
            h.get("check") in ("trend", "stretch", "stretch_unread", "price_dispute",
                               "deterioration", "deterioration_unread")
            for h in holds):
        return None
    if kind == "stretch" and not all(
            h.get("check") in ("stretch", "price_dispute", "deterioration",
                               "deterioration_unread") for h in holds):
        return None
    if kind == "deterioration" and (chart_asset == "etf" or not all(
            h.get("check") in ("deterioration", "price_dispute") for h in holds)):
        return None
    return sk


_GROUP_CARD_COPY = {
    _group_cap.CHECK_GROUP: {
        "title":   "Setup Ready, But the Correlated-Group Cap Holds It",
        "missing": "Correlated-group cap",
        "lens": (
            "A stock can be a perfect entry in isolation and still move with holdings that "
            "already fill your group cap, so buying it would add to the same bet. The app "
            "holds the entry until the group is under the cap."
        ),
    },
    _group_cap.CHECK_GROUP_UNMEASURED: {
        "title":   "Setup Ready, No Group Decision",
        "missing": "No group decision",
        "lens": (
            "A group check that can't measure every holding the name could join is not a pass. "
            "The app holds the entry until it can."
        ),
    },
    _group_cap.CHECK_GROUP_UNREAD: {
        "title":   "Setup Ready, No Group Decision",
        "missing": "No group decision",
        "lens": (
            "A group check that can't run is not a pass. The app holds the entry until it can."
        ),
    },
}


def _group_decision(group_read, ticker, data) -> dict:
    """The group cap's decision for `ticker` (fail CLOSED: a raise or a non-dict is the unread
    decision). Shared by `_group_held_card` and `_group_also`."""
    try:
        d = _group_cap_surfaces.decide_for(group_read, ticker, data)
    except Exception:
        d = _group_cap._unread_decision(str(ticker).strip().upper(), "the group check didn't complete")
    if not isinstance(d, dict):
        d = _group_cap._unread_decision(str(ticker).strip().upper(), "the group check didn't complete")
    return d


def _group_also(d) -> "dict | None":
    """None for a CLEAR group decision; else a hold-shaped dict naming the group hold, for a
    card an earlier gate already holds (GroupCapUnnamedBehindHold C3: display only, the group
    never becomes the binding hold). Same kind / clause resolution as `_group_held_card`: an
    unknown check is the unread hold; the clause is `group_cap_surfaces.clause(d)` or the reason."""
    if not isinstance(d, dict):
        d = _group_cap._unread_decision("", "the group check didn't complete")
    if d.get("decision") == _group_cap.CLEAR:
        return None
    kind = d.get("check")
    if kind not in _GROUP_CARD_COPY:
        kind = _group_cap.CHECK_GROUP_UNREAD
    reason = str(d.get("reason") or "").strip()
    clause = _group_cap_surfaces.clause(d) or reason
    return {
        "check": kind, "gate_id": None,
        "reason": f"{_GROUP_CARD_COPY[kind]['missing']}: {clause}",
        "clears_when": d.get("clears_when") or "",
        "gate_value": None, "gate_threshold": None,
    }


def _group_also_line(group_read, ticker, data) -> "str | None":
    """The display-only group line behind an earlier hold (GroupCapUnnamedBehindHold C3), or None
    for CLEAR. Never raises: display-only code must never cost the binding card (or its ledger
    row); any failure reads as the unread decision's line, and if even that fails, no line."""
    try:
        g = _group_also(_group_decision(group_read, ticker, data))
        return g["reason"] if g else None
    except Exception:
        try:
            g = _group_also(_group_cap._unread_decision(
                str(ticker).strip().upper(), "the group check didn't complete"))
            return g["reason"] if g else None
        except Exception:
            return None


def _group_held_card(ticker, data, group_read, score, rec_label, price, entry_lo, entry_hi,
                     stop, rr, earn_days, in_zone):
    """The NEAR_ENTRY card when the correlated-group cap holds a would-be ENTER_NOW, else None
    (CLEAR). `group_read` is a non-None group read; `data` is this ticker's bundle (read for its
    close frame). Fail CLOSED: a decision that raises reads as the unread decision, a hold. The
    card states the call and what clears it; only a firm hold (G-39) carries a gate value and
    threshold, the two no-decision kinds write no ledger row."""
    d = _group_decision(group_read, ticker, data)
    # Fail CLOSED (C3): only an explicit CLEAR returns None; a non-dict or malformed decision is
    # the unread hold, never a pass.
    if d.get("decision") == _group_cap.CLEAR:
        return None
    kind = d.get("check")
    if kind not in _GROUP_CARD_COPY:   # an unknown check is the unread hold (and counted as one)
        kind = _group_cap.CHECK_GROUP_UNREAD
    copy_ = _GROUP_CARD_COPY[kind]
    # Only a HELD decision with its own check is a firm (ledgered) hold.
    firm = d.get("decision") == _group_cap.HELD and kind == _group_cap.CHECK_GROUP
    reason = str(d.get("reason") or "").strip()
    clears = str(d.get("clears_when") or "").strip().rstrip(".")
    caution = reason + (f" Clears when {clears}." if clears else "")
    clause = _group_cap_surfaces.clause(d) or reason
    cap = group_read.get("cap") if isinstance(group_read, dict) else None
    return _card(
        ticker, "NEAR_ENTRY", score, rec_label, price, entry_lo, entry_hi,
        stop, rr, earn_days,
        title=f"{ticker} — {copy_['title']}",
        summary=(
            f"Score {_score_txt(score)}/100 — the stock-level setup is a go. "
            f"{reason}"
        ),
        detail=caution,
        conditions_met=[
            f"Score {_score_txt(score)}/100 — above {COMPOSITE_BUY:.0f} threshold",
            f"Signal: {rec_label}",
            f"R:R {rr:.1f}:1 — above {RR_ENTRY_MIN:.0f}:1 minimum" if rr else "Risk/reward acceptable",
        ],
        conditions_missing=[f"{copy_['missing']}: {clause}"],
        institutional_lens=copy_["lens"],
        portfolio_caution=caution,
        suppression_kind=kind,
        gate_value=d.get("lo") if firm else None,
        gate_threshold=cap if firm else None,
    )


def _entry_held_card(ticker, chk, score, rec_label, price, entry_lo, entry_hi,
                     stop, rr, earn_days, in_zone,
                     portfolio_caution=None, deterioration_warning=None):
    """ENTRY_HELD card when the shared entry check holds a would-be ENTER_NOW,
    else None (eligible). ``chk is None`` means the check raised: fail CLOSED
    (hold_kind "check_failed", no suppression_kind, so no ledger row).

    Carries NO sizing keys: the card has no share count, dollar size or budget
    field, so nothing downstream can size, email or capture it as ENTER_NOW.
    """
    chart_raw = None      # D1 C2: the raw own-chart hold (`_norm` below drops its extra keys)
    if chk is None:
        binding = {
            "check": "check_failed", "gate_id": None,
            "reason": "entry check couldn't run",
            "clears_when": "the entry check can run again — reload the page",
            "gate_value": None, "gate_threshold": None,
        }
        holds, unchecked, passed = [binding], [], []
    else:
        if chk["eligible"]:
            return None
        _h = chk.get("holds")
        holds = [] if _h is None else list(_h)
        chart_raw = next((h for h in holds if isinstance(h, dict)
                          and h.get("check") == _own_chart.CHECK_HOLD), None)
        binding = chk.get("binding")
        _u = chk.get("unchecked")
        unchecked = [] if _u is None else list(_u)
        _p = chk.get("passed")
        passed = [] if _p is None else list(_p)
        if binding is None:
            binding = holds[0] if holds else {}
        # A hold missing a key keeps the card visible: read with defaults.
        _norm = lambda h: {
            "check": h.get("check") or "check_failed",
            "gate_id": h.get("gate_id"),
            "reason": h.get("reason") or "entry check held this name",
            "clears_when": h.get("clears_when") or "the entry check passes — reload the page",
            "gate_value": h.get("gate_value"),
            "gate_threshold": h.get("gate_threshold"),
        }
        holds = [_norm(h) for h in holds]
        binding = _norm(binding)

    kind = binding["check"]
    reason = binding["reason"]
    # XcheckBuyHold C1: beside a price dispute (binding or not) the setup can't be called "ready
    # on its own numbers": the price they read is the disputed one.
    _disputed = any(h["check"] == "price_dispute" for h in holds)
    # D1 C2 (F2): ANY own-chart EXIT hold on the card, binding or not, keys the title, the detail and
    # the lens (the `_disputed` pattern): a name whose own chart reads EXIT is never "ready on its own
    # numbers" (the numbers are the problem), whichever hold happens to bind. It also carries no
    # `deterioration_warning` caption (the hold says it).
    _chart = chart_raw is not None
    if _chart:
        deterioration_warning = None
    card = _card(
        ticker, "ENTRY_HELD", score, rec_label, price, entry_lo, entry_hi,
        stop, rr, earn_days,
        title=(f"{ticker} — Own Chart Reads EXIT, Held Today" if _chart
               else f"{ticker} — Price Unconfirmed, Held Today" if _disputed
               else f"{ticker} — Ready on Its Own Numbers, Held Today"),
        summary=(
            f"Score {_score_txt(score)}/100"
            + (f" · R:R {rr:.1f}:1" if rr else "")
            + f". Held today: {reason}."
        ),
        detail=(
            (f"{ticker}'s own chart reads EXIT, so a new entry isn't called today. " if _chart
             else f"{ticker}'s two price sources disagree, so the setup can't be confirmed today. "
             if _disputed else
             f"The stock-level setup is a go (score {_score_txt(score)}/100, {rec_label}). ")
            + f"A shared new-entry check holds it today: {reason}. "
            f"It clears when: {binding['clears_when']}."
            + (f" Its own chart clears when: {chart_raw.get('clears_when')}."
               if _chart and chart_raw.get("clears_when")
               and chart_raw.get("clears_when") != binding["clears_when"] else "")
        ),
        conditions_met=[
            f"Score {_score_txt(score)}/100 — above {COMPOSITE_BUY:.0f} threshold",
            f"Signal: {rec_label}",
            f"R:R {rr:.1f}:1 — above {RR_ENTRY_MIN:.0f}:1 minimum" if rr else "",
        ],
        conditions_missing=[h["reason"] for h in holds],
        institutional_lens=(
            ("A new entry is called only when every entry check agrees. A name whose own chart "
             "reads EXIT is held until its price clears the line, and it is re-checked every time."
             if _chart else
             "A new entry is called only when every entry check agrees. A setup that is "
             "right on its own numbers but held by the market, the calendar, the news, the data "
             "or how far its price has run is deferred, not rejected — it is re-checked every "
             "time.")
        ),
        suppression_kind=_hold_suppression_kind(
            kind, holds, chart_asset=(chart_raw.get("asset") if _chart else None)),
        gate_value=binding.get("gate_value"),
        gate_threshold=binding.get("gate_threshold"),
        portfolio_caution=portfolio_caution,
        deterioration_warning=deterioration_warning,
    )
    card["hold_kind"] = kind
    card["holds"] = [dict(h) for h in holds]
    card["hold_reason"] = reason
    card["clears_when"] = binding["clears_when"]
    card["entry_unchecked"] = [dict(u) for u in unchecked]   # one key name (item 5)
    card["entry_passed"] = [dict(p) for p in passed]
    card["group_also_held"] = None   # set by the caller when the group cap also holds the name (C3)
    # D1 C2 (F3): what the own-chart hold carries that `_norm` drops (so the held cards' `holds` and
    # their goldens are unchanged): the clear price (Home / the cron relay it), the asset marker (a
    # fund's hold writes no ledger row) and the hold's own words. None = no own-chart hold.
    card["chart_hold"] = (None if not _chart else {
        "clear_price": chart_raw.get("clear_price"), "asset": chart_raw.get("asset"),
        "reason": chart_raw.get("reason"), "clears_when": chart_raw.get("clears_when")})
    return card

"""
Daily Briefing module.

Synthesizes all available intelligence into three prioritized action buckets:
  - Act Today      : stop triggers, sell signals, critical news, today's macro, REDUCE flags
  - Buy Candidates : scanner picks + add-to-winner, each with a multi-signal confidence verdict
  - Review Before Close : approaching stops, near-term earnings, weak large positions,
                          warning news, upcoming macro catalysts

Confidence verdict system (Buy Candidates)
------------------------------------------
Each candidate is cross-referenced across every available signal layer:
  Layer 1 — Technical setup   (scanner: RSI, trend, momentum)
  Layer 2 — Composite signal  (port_df Signal/Score — held positions only)
  Layer 3 — News sentiment    (news_items avg compound for ticker)
  Layer 4 — Earnings risk     (held_data earnings date)
  Layer 5 — Analyst revisions (held_data revisions.net — held only)

Verdict tiers:
  Confirmed  — all available layers agree (green)
  Mixed      — 1 soft conflict (amber)
  Conflicted — hard conflict: composite ≠ technical OR strong negative news (red)
  Caution    — earnings within 7 days regardless of other signals (amber)
"""

import logging
import math
from datetime import date, datetime as _dt, timedelta

import pandas as pd

from stock_analyzer import trim_sizing as _trim_sizing
from stock_analyzer import trim_landing as _trim_landing   # R4 C8: where a whole-share trim lands (the card prints it beside the target)
from stock_analyzer import stop_breach_text as _stop_breach_text
from stock_analyzer import stop_proximity as _stop_proximity   # R7 C1: the at-risk band, decided once
from stock_analyzer import stop_breach_timing as _stop_breach_timing
from stock_analyzer import stop_price_dispute as _stop_price_dispute
from stock_analyzer import revision_flag as _revision_flag
from stock_analyzer import earnings_stop_cover as _esc
from stock_analyzer import report_window as _report_window   # #25: has a name reporting today already reported?
from stock_analyzer import concentration_band as _concentration_band
from stock_analyzer import report_date_once as _report_date_once   # ReportDayAhead: the report date printed once
from stock_analyzer.constants import (
    COMPOSITE_BUY,
    COMPOSITE_STRONG_BUY,
    COMPOSITE_HIGH_CONVICTION,
    COMPOSITE_BUY_FLAT_DAY,
    SINGLE_NAME_CEILING,
    SINGLE_NAME_TRIM_TRIGGER,
    NET_CAPITAL_POSITION_CAP_PCT,
    SECTOR_CEILING,
    UNCLASSIFIED_SECTOR,
    MARKET_TONE_BULL_PCT,
    MACRO_IMMINENT_DAYS,
    EARNINGS_IMMINENT_DAYS,
    EARNINGS_CRITICAL_DAYS,
    EARNINGS_MANAGEABLE_DAYS,
    RISK_PCT_PER_TRADE,
    ADD_WINNER_MIN_GAP_PCT,
    ADD_WINNER_COOLDOWN_DAYS,
    APPROACHING_STOP_GAP_PCT,
    POSITION_AT_RISK_GAP_PCT,
    LARGE_POSITION_WEIGHT_PCT,
    WEAK_CONVICTION_SCORE,
    NEWS_SENTIMENT_CRITICAL,
    NEWS_SENTIMENT_NEGATIVE,
    NEWS_SENTIMENT_POSITIVE,
    NEWS_CRITICAL_MIN_HEADLINES,
    STOP_PROFIT_LOCK_PNL_PCT,
    STOP_PROFIT_LOCK_TRIM_PCT,
    STOP_TIGHTEN_ATR_MULT,
    STOP_TIGHTEN_MIN_GAIN_PCT,
    STOP_RAISE_MIN_STEP_PCT,
    EARNINGS_OVERWEIGHT_TRIM_PCT,
    EARNINGS_OVERWEIGHT_TRIM_CEILING_PCT,
    EARNINGS_OVERWEIGHT_TOLERANCE_PP,
    EARNINGS_OVERWEIGHT_TRIM_TO_PCT,
    WEAK_LARGE_TRIM_TO_PCT,
    MACRO_AFFECTED_TRIM_THRESHOLD_PCT,
    MACRO_AFFECTED_TRIM_REDUCTION_PP,
    MACRO_BROAD_EXPOSURE_PCT,
    MOVER_MAX_PICKS,
    GROW_MAX_PICKS_BULL,
    GROW_MAX_PICKS_DEFAULT,
    GROW_CANDIDATE_OVERFETCH,
    ATR_STOP_MULT,
    DETERIORATION_TRIM_SUGGESTED_PCT,
    ETF_MAX_PICKS,
    CORR_HIGH_PAIRS_THRESHOLD,
    CORR_DANGER_PAIRS_THRESHOLD,
    CORR_MIN_OBS_TRUSTED,
    TOLERANCE_WATCH,
)
from stock_analyzer.risk import position_sizing, sizing_unavailable_reason
from stock_analyzer.targets import entry_zone
from stock_analyzer.signal_reconciliation import (
    reconcile_signals,
    lookup_composite,
)
from stock_analyzer.portfolio import WITHHELD_SIGNAL
from stock_analyzer.position_lifecycle import classify_position_state
from stock_analyzer.sector_fit import gate_sector
from stock_analyzer import exit_advisor
from stock_analyzer import exit_signal_capture
from stock_analyzer import risk_off_check
from stock_analyzer import young_coverage
from stock_analyzer import protective_coverage
from stock_analyzer import decision_bucket
from stock_analyzer.predictive_analytics import divergence_at_entry
from stock_analyzer.personalized_discovery import score_candidate_match
from stock_analyzer import asset_type
from stock_analyzer.pillar_availability import unmeasured_pillars, verdict_basis
from stock_analyzer import etf_candidates as etf_candidates_mod
from stock_analyzer import pair_add_gate
from stock_analyzer import corr_window
from stock_analyzer import entry_eligibility
from stock_analyzer import price_dispute_hold as _price_dispute_hold   # XcheckGrowTodaySize C1: a name whose two price sources disagree is held from a new entry
from stock_analyzer import own_chart_hold   # D1 C3: a name whose OWN chart reads EXIT is held from a new entry (G-42g)
from stock_analyzer.entry_eligibility import data_trust_hold, macro_block_map
from stock_analyzer import macro_sector_gate as _macro_sector_gate
from stock_analyzer.analyst_intel import trustworthy_composite
from stock_analyzer import held_news_check
from stock_analyzer import news_card_text   # B2 C1: the news / watch card sentences (stop fact, det Watch line, pointer)
from stock_analyzer import act_sell_cover
from stock_analyzer import risk_off_pace
from stock_analyzer import risk_off_pool
from stock_analyzer import risk_off_session
from stock_analyzer import fixed_trim_session   # FixedPctTrimRepeatsAfterLog C1: fixed-percent trims net against logged sales
from stock_analyzer import fixed_trim_pace   # FixedPctTrimRepeatsAfterLog C2: the same trims count every sale since the name's last high
from stock_analyzer import sold_today as sold_today_mod
from stock_analyzer import sell_card_owner
from stock_analyzer import sell_signal_trim   # SellSignalEitherOr: the Sell signal is one sized trim; a Strong Sell before earnings exits
from stock_analyzer import conditional_exit   # B1: a watch-the-close stop is a conditional exit, not a sale
from stock_analyzer import macro_trim_target
from stock_analyzer import macro_trim_pace   # S3 MacroTrimRepeatsAfterLog: one pre-event trim per event, net of the logged sales
from stock_analyzer import macro_affected   # B2 C2: the macro "Affected" wording, shared with act_today_view
from stock_analyzer import held_trim_owner
from stock_analyzer import brief_trim_merge
from stock_analyzer import act_trim_fold
from stock_analyzer import concentration_trim   # A4 C3b-1: the >18% Act Today single-name trim (Review section 2b)
from stock_analyzer import breach_recovery
from stock_analyzer import concentration_recs as concentration_recs_mod
from stock_analyzer import risk_advisor as _risk_advisor
from stock_analyzer import beta_fit_gate
from stock_analyzer import sector_unpriced
from stock_analyzer import buy_check_state
from stock_analyzer import earnings_date
from stock_analyzer import act_window as _act_window
from stock_analyzer import market_time as _market_time
from stock_analyzer import scan_freshness
from stock_analyzer import tone_freshness
from stock_analyzer import macro_read
from stock_analyzer import broker_held   # WatchlistHeldSetIgnoresBroker: the held-for-buys hold
from stock_analyzer import journal_read
from stock_analyzer import trend_hold
from stock_analyzer import group_cap_surfaces   # ClusterWeightUncapped C2a: the correlated-group cap, a final pass after the trend hold
from stock_analyzer import corr_add_unread
from stock_analyzer.score_text import composite_score_text
from stock_analyzer.text_fmt import share_word
from stock_analyzer import g32_shadow
from stock_analyzer.news_feed import brief_news_disclosure


# ── helpers ──────────────────────────────────────────────────────────────────

def _f(val, default=0.0):
    if val is None:
        return default
    try:
        v = float(val)
        return default if v != v else v
    except (TypeError, ValueError):
        return default


def _action_dict(item) -> dict:
    """A Review item's `action` when it is a dict, else {} (an Act-lane card's `action` is a
    string headline). Explicit type check, not `... or {}` (the offline-sentinel antipattern)."""
    a = item.get("action") if isinstance(item, dict) else None
    return a if isinstance(a, dict) else {}


def _ledger_composite(composites, ticker):
    """Composite to record on a gate-ledger row, or None when the bundle's
    `total` would not have been trusted for a buy decision (stale, stale
    fundamentals, or an unmeasured bq/val/technical pillar). Reuses the one
    shared `analyst_intel.trustworthy_composite` predicate. A None is later counted
    by the retrospective ledger as a null-composite exclusion, never graded.

    The ETF check is the one leg the Grow Today loop has (its unconditional ETF
    `continue`) that the shared predicate lacks: an ETF's equity `total` is never
    a stock-buy composite, even if its fundamentals flags happen to read True."""
    bundle = (composites or {}).get(ticker)
    if isinstance(bundle, dict) and bundle.get("asset_type") == asset_type.ASSET_TYPE_ETF:
        return None
    return trustworthy_composite(bundle)


# Provenance marker for the SIZING FORMULA, persisted alongside every suggested
# size (recommendations.rec_sizing_version) so a future formula change can never
# be silently compared against sizes produced under the old one.
#   1 = the retired _suggest_size era (hardcoded trend-bucket stops, NO
#       concentration cap). Never actually persisted — nothing captured sizes
#       before F-249 — so a NULL in the DB means "pre-capture", not "version 1".
#   2 = F-249: ceiling-capped risk.position_sizing() off the ATR stop.
#   3 = F-255: adds the SEPARATE net-capital cap (NET_CAPITAL_POSITION_CAP_PCT)
#       on top of the existing gross-book ceiling — inert (identical to v2's
#       output) whenever the caller doesn't pass net_capital.
#   4 = adds the daily new-position budget
#       (daily_budget.BUDGET_SIZING_VERSION): a stored rec_shares now also
#       depends on the day's other candidates and today's logged buys.
#   5 = S-D: SINGLE_NAME_CEILING / NET_CAPITAL_POSITION_CAP_PCT bind on the whole position after an add (existing holding value counted); add_winner rec_shares change meaning.
#   6 = U7 C3: F-255 net capital and the F-306 budget basis are the LOWER of the journal figure and Robinhood's positions snapshot (broker_frame); rec_shares and budget_allocations.basis_dollars can be lower than the journal alone gives.
#   7 = BuyWindowSplit 1a (2026-12-03): a budget-cut size under BUDGET_PARTIAL_MIN_FRACTION of its F-255 size is no size, and its room passes to the next candidate, so a stored rec_shares can be None where v6 stored a sliver and a later name can be larger.
#   8 = LeverageLimits B-core (2026-12-23): sizes also fit the leverage room (`LEVERAGE_LIMIT_X` x the budget's net-capital basis - gross), so a stored rec_shares can be smaller or None where v7 sized it.
#   9 = LeverageLimits C5 (2026-12-24): a broker cash row whose own SnapTrade refresh stamp is more than SNAPTRADE_HOLDINGS_REFRESH_STALE_HOURS before its save ages from the stamp, lowers a journal basis by the BUYs since it and raises the broker leverage gross by those Robinhood's positions are short of; a broker row with no stamp withholds every size.
#  10 = LeverageLimits C4 (2026-12-24): drawdown tier.
#  11 = ClusterWeightUncapped C5b (2026-12-24): sizes also fit the post-trade sector and group rooms (`cap_room`: SECTOR_CEILING / GROUP_CEILING), so a stored rec_shares can be smaller or None where v10 sized it.
#  12 = BuyWindowSplit Part 2 C3b-4 (2026-12-26): an emailed Watchlist name is a budget candidate charged to its own card's buckets, so a Grow Today pick's room cut can change; cron rows stamped 12 carry no cron sizing change.
#  13 = BuyWindowSplit Part 2 C3b-8a (2026-12-26): Home links Watchlist lane and emailed-allocation names into the group room (`lane_room_links`), so a Grow Today pick's group room cut, and a lane size, can change; cron rows stamped 13 carry no cron sizing change.
#  14 = BuyWindowSplit Part 2 C3b-8b (2026-12-26): the scan and intraday emails link the emailed Watchlist entries and every unreleased allocation into the group room, and Grow Today links a priceless pick, so an emailed size can be smaller or None where v13 sized it.
# Bump this whenever the formula changes; do NOT reuse a number.
SIZING_FORMULA_VERSION = 14


def _position_size_for_render(
    portfolio_value: float,
    price: float,
    stop: float,
    entry_lo,
    entry_hi,
    net_capital: float | None = None,
    existing_value: float = 0.0,
) -> dict:
    """Wrap position_sizing() into renderer-compatible keys.

    Calls the ceiling-capped position_sizing() from risk.py (the same function
    used by Analysis, Watchlist Advisor, etc.) and maps its output to the dict
    shape the Grow Today renderers (app.py) and cron emails (notify.py) expect.

    Five states, deliberately distinct:
      - ``{}``                  — a required input is MISSING (price <= 0 or
                                  stop <= 0). Nothing to explain; the caller
                                  simply has no data yet.
      - ``portfolio_unknown``   — price and stop are valid but portfolio_value is
                                  non-positive. No honest size exists. The account
                                  may be perfectly adequate; the app just does not
                                  know it (🏠 Home not yet visited this session).
      - ``ceiling_infeasible``  — inputs are fine but one share alone breaches
                                  the single-name cap. Account-size constraint.
      - ``capital_infeasible``  — inputs are fine but one share alone breaches
                                  the SEPARATE net-capital cap (F-255). Only
                                  reachable when `net_capital` is supplied;
                                  every existing caller that omits it can never
                                  hit this branch. An account-size constraint,
                                  just on net capital rather than gross book.
      - ``stop_infeasible``     — inputs are fine but price is at/below the stop.
    S-D (2026-10-19) adds two more, only reachable when `existing_value` is
    not 0 (an add to a held name; the caps bind on the WHOLE position):
      - ``room_infeasible``     — the existing holding already leaves less than
                                  one whole share of room under the ceiling
                                  (``room_binding`` "ceiling") or STRICTLY below
                                  the net-capital cap ("capital"). Carries the
                                  existing / one-more-share percentages.
      - ``holding_unknown``     — `existing_value` is not a finite number >= 0
                                  (never coerced to 0 — that would size a held
                                  name as a fresh one).
    On a sized add, room_capped / room_binding / post_portfolio_pct /
    post_capital_pct / existing_value are copied through. With
    existing_value == 0 the output is byte-identical to before S-D.
    These markers carry NO ``shares`` key, so a renderer gating its size text
    on ``shares`` can never print "0 shares"; they exist so a card that already
    says BUY never shows a blank size with no reason.

    Carries ceiling_capped and uncapped_shares so the render layer can show a
    disclosure when the single-name cap binds. When `net_capital` is supplied,
    also carries capital_capped/capital_pct for the same disclosure on the
    net-capital cap. `net_capital=None` (the default) makes the whole net-
    capital cap inert — output is byte-identical to before F-255.
    """
    if not (price > 0 and stop > 0):
        return {}
    # Why no size, if there is no size. Asks the shared detector rather than
    # re-deriving either predicate here — a second copy drifts the moment
    # position_sizing's own guards change.
    _reason = sizing_unavailable_reason(
        portfolio_value, price, stop, max_position_pct=SINGLE_NAME_CEILING,
        net_capital=net_capital, max_capital_pct=NET_CAPITAL_POSITION_CAP_PCT,
        existing_value=existing_value,
    )
    if _reason == "holding":
        return {
            "holding_unknown": True,
            "sizing_version": SIZING_FORMULA_VERSION,
        }
    if _reason in ("room_ceiling", "room_capital"):
        _ex = float(existing_value)
        _cap_basis = _reason == "room_capital"
        _den = net_capital if _cap_basis else portfolio_value
        return {
            "room_infeasible": True,
            "room_binding": "capital" if _cap_basis else "ceiling",
            "existing_value": round(_ex, 2),
            "existing_gross_pct": round(_ex / portfolio_value * 100, 1),
            "existing_capital_pct": (
                round(_ex / net_capital * 100, 1) if net_capital and net_capital > 0 else None
            ),
            "one_more_pct": round((_ex + price) / _den * 100, 1),
            "cap_pct": NET_CAPITAL_POSITION_CAP_PCT if _cap_basis else SINGLE_NAME_CEILING,
            "portfolio_value": round(portfolio_value, 2),
            "sizing_version": SIZING_FORMULA_VERSION,
        }
    if _reason == "ceiling":
        # One share alone breaches the single-name cap, so no honest size
        # exists. Surface an explicit marker rather than an empty dict so the
        # render layer can say WHY instead of silently dropping the line.
        # Carries no "shares" key on purpose — every renderer gates its size
        # text on shares, so a marker can never print "0 shares".
        return {
            "ceiling_infeasible": True,
            "one_share_pct": round(price / portfolio_value * 100, 1),
            "portfolio_value": round(portfolio_value, 2),
            "sizing_version": SIZING_FORMULA_VERSION,
        }
    if _reason == "capital":
        # One share alone breaches the SEPARATE net-capital cap (or net_capital
        # is already <= 0 / margin-called). Only reachable when net_capital
        # was supplied and positive-or-called — every existing caller that
        # passes net_capital=None never routes here.
        return {
            "capital_infeasible": True,
            "one_share_capital_pct": (
                round(price / net_capital * 100, 1) if net_capital and net_capital > 0 else None
            ),
            "net_capital": round(net_capital, 2) if net_capital is not None else None,
            "portfolio_value": round(portfolio_value, 2),
            "sizing_version": SIZING_FORMULA_VERSION,
        }
    if _reason == "portfolio":
        # Portfolio value is unknown or non-positive — no honest size exists.
        # Carries NO shares key (same convention as the other infeasible markers:
        # every renderer gates its size text on `shares`, so a marker can never
        # print "0 shares"). Also carries NO one_share_pct or portfolio_value —
        # both would require dividing by or reporting the very number we don't have.
        return {
            "portfolio_unknown": True,
            "sizing_version": SIZING_FORMULA_VERSION,
        }
    if _reason == "stop":
        # Today's price is at or below the ATR stop for this name. Same marker
        # pattern: no shares key, but an explicit reason so the card explains
        # itself instead of rendering a buy with a blank size (the silent-filter
        # case the Opus review flagged as blocking).
        return {
            "stop_infeasible": True,
            "stop_at": round(stop, 2),
            "portfolio_value": round(portfolio_value, 2),
            "sizing_version": SIZING_FORMULA_VERSION,
        }
    raw = position_sizing(
        portfolio_value, RISK_PCT_PER_TRADE, price, stop,
        max_position_pct=SINGLE_NAME_CEILING,
        net_capital=net_capital, max_capital_pct=NET_CAPITAL_POSITION_CAP_PCT,
        existing_value=existing_value,
    )
    if raw is None:
        # Unreachable today: position_sizing delegates the identical predicate
        # with identical arguments to sizing_unavailable_reason above, so both
        # of its None causes were already branched on. Kept as defence-in-depth
        # against the two drifting apart — not a live route.
        return {}
    out = {
        "shares":          raw["shares"],
        "total_cost":      raw["total_cost"],
        "stop":            round(stop, 2),
        "stop_pct":        round((price - stop) / price * 100, 1),
        "port_pct":        raw["portfolio_pct"],
        "risk_budget":     raw["risk_budget"],
        "entry_lo":        entry_lo,
        "entry_hi":        entry_hi,
        "ceiling_capped":  raw.get("ceiling_capped", False),
        "uncapped_shares": raw.get("uncapped_shares", raw["shares"]),
        # Provenance for persistence (Phase 2). Travels WITH the size so the
        # stored basis can never disagree with the basis it was computed from.
        "portfolio_value": round(portfolio_value, 2),
        "sizing_version":  SIZING_FORMULA_VERSION,
    }
    if net_capital is not None:
        out["capital_capped"] = raw.get("capital_capped", False)
        out["capital_pct"]    = raw.get("capital_pct")
    if "room_capped" in raw:
        # Only present when existing_value > 0 (S-D): leaves the fresh-pick
        # output byte-identical.
        for _k in ("existing_value", "post_portfolio_pct", "post_capital_pct",
                   "room_capped", "room_binding"):
            if _k in raw:
                out[_k] = raw[_k]
        # Carried so a later budget trim can recompute post_capital_pct.
        out["net_capital"] = round(net_capital, 2) if net_capital is not None else None
    return out


def lane_sizer(portfolio_value, net_capital=None):
    """The F-255 sizer a Watchlist lane card gets (BuyWindowSplit Part 2 C3a-2): a function
    `(price, stop, entry_lo, entry_hi) -> sizing dict` for `watchlist_lane.merge`, the same
    `_position_size_for_render` call Grow Today's picks use (a fresh name: no `existing_value`),
    with the same guard `_grow_today` applies: `{}` (no size, nothing to explain) when the price or
    the portfolio value is not positive. The Home wiring (C3b) merges the lane outside the memoized
    Brief, so the sizer is built where the portfolio value and net capital are known."""
    def _size(price, stop, entry_lo, entry_hi):
        return (_position_size_for_render(portfolio_value, price, stop, entry_lo, entry_hi,
                                          net_capital=net_capital)
                if price > 0 and portfolio_value > 0 else {})
    return _size


def _gate_wt(row) -> float:
    """Weight a concentration GATE compares against the 15%/35% ceilings.

    Reads "Gate Weight (%)" and falls back to "Weight (%)" when the column is
    absent (non-app callers like the headless cron). As of the 2026-07-09
    equity-basis policy (reqs G-19), app.py sets "Gate Weight (%)" == equity
    "Weight (%)", so both are the same equity weight; the column is kept as the
    seam so callers are unchanged if the basis is ever revisited.
    """
    _gw = row.get("Gate Weight (%)")
    # NaN-safe (`_gw == _gw` is False for NaN): a NaN gate weight falls back to
    # the equity column, matching _f's own NaN handling — strict parity with the
    # equity-basis path when Market Value is missing.
    return _f(_gw if (_gw is not None and _gw == _gw) else row.get("Weight (%)"), 0)


def _gate_wt_col(port_df) -> str:
    """Column name the sector gate sums — gate-basis if present, else equity."""
    return "Gate Weight (%)" if "Gate Weight (%)" in port_df.columns else "Weight (%)"


def _has_positions(port_df) -> bool:
    """True only when port_df is a usable frame with a Ticker column.

    `port_df is not None` is NOT sufficient: build_portfolio_df returns a
    0x0 DataFrame with NO columns for a zero-holdings book, so a bare
    port_df["Ticker"] raises KeyError rather than yielding an empty result.

    The None branch is DEFENSIVE ONLY — build_portfolio_df never returns None,
    and None must never be adopted as an "unreadable book" sentinel here: this
    would collapse it to "nothing held", which is the offline-sentinel fail-open
    CLAUDE.md warns about. Unreadable is handled upstream by outage_gate.decide.
    """
    return port_df is not None and not port_df.empty and "Ticker" in port_df.columns


def _held_tickers(port_df) -> set:
    """Held-ticker set, empty for a zero-holdings book. See _has_positions."""
    return set(port_df["Ticker"].tolist()) if _has_positions(port_df) else set()


def _port_rows(port_df, ticker: str):
    """Rows for one ticker, or an empty frame when there is no book to match
    against. Callers all branch on .empty, so an empty frame is the correct
    "not held" answer — never a fabricated row.
    """
    if not _has_positions(port_df):
        return pd.DataFrame()
    return port_df[port_df["Ticker"] == ticker]


def _days_until(date_str: str, today: date) -> int | None:
    try:
        d = date.fromisoformat(str(date_str)[:10])
        return (d - today).days
    except Exception:
        return None


# Risk-Advisor rec types that are slow-moving statistical metrics (6-month
# Sharpe / beta / volatility / drawdown / tail risk) rather than time-boxed
# decisions. These route to the Brief's "Portfolio Tune-up" awareness lane
# instead of Act Today — §2B: Act Today = decisions to make TODAY; a Sharpe drag
# is a standing portfolio-quality issue, not a same-day call. Concentration
# breaches are NOT here — they stay in Act (structural, user-flagged act-worthy).
_TUNEUP_RISK_TYPES = frozenset({"beta", "sharpe", "volatility", "drawdown", "tail_risk", "single_name_concentration"})


def _portfolio_tuneup(risk_recs: list | None,
                      sell_cover: dict | None = None, earnings_days: dict | None = None,
                      port_df=None, deferred_out: dict | None = None) -> list[dict]:
    """Slow-moving risk-metric recommendations surfaced as standing 'Portfolio
    Tune-up' items (awareness), not Act Today decisions. HIGH or MEDIUM only —
    OK/LOW aren't improvements to make. Shape is render-ready for app.py.

    BriefSkipSizeBlind B-C3 (docs/plans/brief-skip-size-blind-b3-spec.md): the beta and
    Sharpe cards are NOT filtered here any more. They used to be dropped (beta, whole) or
    chip-filtered (Sharpe) against every ticker carrying any non-news Act / Review card,
    silently, whatever its size, and at build time (a stop breach that later recovered kept
    the card hidden). Both now pass through intact; `tuneup_cover.reconcile_trim_drivers`
    settles them on Home against the live Act Today view's sell sizes, with a visible
    line. The beta card carries `subject` (the name its text sells, risk_advisor's
    `beta_levers.trim.ticker`, which skips names bought today; not `root_tickers[0]`) and
    `trim_shares` (the beta card's trim in whole shares; None = unknown). The Sharpe card names no
    subject: its chips are every root ticker.

    EW C3 (docs/plans/earnings-week-trim-c3-spec.md): a single_name_concentration
    card whose ticker a Brief sell names AND COVERS is dropped (`sell_cover` =
    act_sell_cover.sell_cover_summary over the FINAL act / review lists; DeferSizeBlind:
    a sell smaller than the card's own `trim_shares`, or of unknown size, does not
    cover it); the visible reason AND the dropped card are written to
    `deferred_out[TICKER] = {"text", "card"}` (the caller's dict, an out-parameter so
    the return stays a plain list; `held_trim_owner.reconcile_tuneup` restores the card
    on Home when the view no longer shows a covering sell). A partial / unknown card is
    KEPT with no note here: Home's reconcile adds `act_cover_note` from the live view.
    The card carries `subject` and `trim_shares` so that reconcile can re-decide it. A
    name in earnings week with no earnings-week decision keeps its card plus an
    `earnings_note` key. Every other case keeps the card exactly as before."""
    out: list[dict] = []
    for rec in (risk_recs or []):
        if rec.get("type") not in _TUNEUP_RISK_TYPES:
            continue
        if rec.get("priority") not in ("HIGH", "MEDIUM"):
            continue
        rtype = rec.get("type")
        rt = rec.get("root_tickers", []) or []
        tickers = [r.get("ticker") for r in rt if r.get("ticker")]
        card = {
            "type":           rtype,
            "priority":       rec.get("priority"),
            "title":          rec.get("title", "Portfolio metric"),
            "problem":        rec.get("problem", ""),
            "recommendation": rec.get("recommendation", ""),
            "tickers":        tickers,
        }
        if rtype == "beta":
            # Q9: the subject is the name the card's text sells (`beta_levers.trim.ticker`),
            # not `root_tickers[0]`; None when there is no honest trim candidate today.
            _bl = rec.get("beta_levers")
            _bt = _bl.get("trim") if isinstance(_bl, dict) else None
            _bsub = str(_bt.get("ticker") or "").strip().upper() if isinstance(_bt, dict) else ""
            card["subject"] = _bsub or None
            card["trim_shares"] = rec.get("trim_shares")
        if rtype == "single_name_concentration" and rt and rt[0].get("ticker"):
            _sn = str(rt[0]["ticker"]).upper()
            _inp = held_trim_owner.book_inputs(port_df, _sn)
            # The card's own whole-share size (risk_advisor `trim_shares`; None for a
            # legacy rec / no price) so Home can compare it with an Act Today sell.
            card["subject"] = _sn
            card["trim_shares"] = rec.get("trim_shares")
            _d = held_trim_owner.tuneup_single_name_disposition(
                _sn, sell_cover, earnings_days or {},
                _inp["weight_pct"], _inp["n_positions"], _inp["shares"],
                card["trim_shares"])
            # The card as it would show with NO live sell (what Home restores if
            # the view demotes the sell): its earnings note, if any, is part of it.
            _d0 = held_trim_owner.tuneup_single_name_disposition(
                _sn, {}, earnings_days or {},
                _inp["weight_pct"], _inp["n_positions"], _inp["shares"],
                card["trim_shares"])
            if _d0["state"] == "earnings_note":
                card["earnings_note"] = _d0["text"]
            if _d["state"] == "brief_owns":
                # The payload carries the dropped card: Home settles this against
                # the Act Today VIEW (a recovered stop breach is demoted out of Act
                # Today after this build), restoring the card if the sell isn't live.
                if deferred_out is not None:
                    deferred_out[_sn] = {"text": _d["text"], "card": card}
                continue
        out.append(card)
    return out


def _trim_targets(risk_recs: list | None) -> dict[str, dict]:
    """
    Extract tickers Risk Advisor is recommending the user trim.

    Only beta and sharpe recs concretely identify trim targets (volatility,
    drawdown, and tail-risk recs instead recommend adding diversifiers).
    Returns {ticker: {"reason": rec_type, "title": rec_title, "priority": priority}}.
    """
    if not risk_recs:
        return {}
    targets: dict[str, dict] = {}
    for rec in risk_recs:
        pri = rec.get("priority")
        if pri not in ("HIGH", "MEDIUM"):
            continue
        rec_type = rec.get("type", "")
        if rec_type not in ("beta", "sharpe"):
            continue
        # R4 C1: root_tickers PLUS the name the beta card sells (it can rank 4th or lower)
        for t in _risk_advisor.trim_target_tickers(rec):
            if t in targets:
                continue
            targets[t] = {
                "reason":   rec_type,
                "title":    rec.get("title", ""),
                "priority": pri,
            }
    return targets


# ── Cross-reference engine ────────────────────────────────────────────────────

# The reconciled verdict's label for the negative-news skip, exactly as
# signal_reconciliation.reconcile_signals emits it (no structured flag exists
# there). G-30 (chunk 7b / N-B2) keys on it; pinned by a test against the real
# reconcile_signals output so a label edit there cannot silently drop the rows.
_NEGATIVE_NEWS_SKIP_LABEL = "❌ Skip — Negative News"


def _ticker_news_avg(news_items, ticker: str):
    """Mean compound of the Brief's headlines for `ticker`; None when none."""
    _tn = [n for n in (news_items or []) if str(n.get("ticker", "")).upper() == ticker]
    return sum(n.get("compound", 0) for n in _tn) / len(_tn) if _tn else None


def _cross_reference(ticker: str, scanner_row: dict, port_df, news_items: list,
                     held_data: dict, today: date,
                     earnings_lookup: dict | None = None,
                     composites: dict | None = None,
                     is_mover: bool = False,
                     scanner_row_is_synthetic: bool = False) -> dict:
    """
    Cross-check a buy candidate across all available signal layers.

    earnings_lookup (optional): {ticker: earnings_date_str}. Sourced from BOTH
       held_data and pre-fetched composites, so the earnings risk check applies
       to non-held new picks too.
    composites (optional): {ticker: load_all() bundle} for pre-fetched scanner
       picks. When present, lets the composite signal participate in the verdict
       for non-held candidates too — without this, every new pick collapses to
       "Verify — Run Analysis First" even when the composite already exists in
       session_state (the TSLA-shows-as-buy-but-Stock-Analysis-says-sell case).

    Returns a dict with:
      verdict             — 'confirmed' | 'mixed' | 'conflicted' | 'caution' | 'unverified'
      verdict_label       — display string (the legacy tier badge)
      verdict_color       — hex colour
      verdict_one_liner   — explicit resolution sentence (NEW — surfaces should
                            render this prominently; the central reconciliation
                            engine populates it consistently across all callers)
      verdict_reconciled  — full dict from reconcile_signals() — has its own
                            verdict tier ('go'/'verify'/'caution'/'skip')
      agreed              — list of supporting signals
      conflicts           — list of conflicting signals
      layers_checked      — int
      is_held             — bool
      composite_available — bool (now True whenever ANY source has composite)
    """
    agreed:    list[str] = []
    conflicts: list[str] = []

    # ── Determine whether ticker is held (composite signal available) ─────────
    is_held = False
    if port_df is not None and not port_df.empty:
        is_held = not port_df[port_df["Ticker"] == ticker].empty

    # ── Layer 1: Momentum setup (real scanner rows only) ──────────────────────
    # scanner_row_is_synthetic=True means this is a fabricated dict from the
    # add-winner path (port_df["Signal"]/["Score"]), not an actual scanner read.
    # Omit Layer 1 entirely — absence of a momentum reading ≠ confirmation;
    # same precedent as Layer 3's "No news available" comment below.
    scan_sig   = str(scanner_row.get("Signal", ""))
    scan_score = _f(scanner_row.get("Score", 0))     # kept as-is: feeds reconcile_signals
    rsi        = _f(scanner_row.get("RSI"), None)     # None-preserving: RSI 0 ≠ RSI missing
    trend      = str(scanner_row.get("Trend", ""))
    if not scanner_row_is_synthetic:
        if scan_sig or scan_score:
            _l1 = (
                f"Momentum: {scan_sig} ({scan_score:.0f}/100)" if scan_sig
                else f"Momentum: {scan_score:.0f}/100"
            )
            if trend:
                _l1 += f" · {trend}"
            if rsi is not None:
                _l1 += f" · RSI {rsi:.0f}"
            agreed.append(_l1)
        # else: neither signal nor score — omit (data absence ≠ confirmation)

    # ── Layer 2: Composite signal — held OR pre-fetched scanner pick ─────────
    # Previously this only consulted port_df (held positions). That left every
    # non-held candidate falling through to "Verify First" even when composite
    # was pre-fetched into composites dict. Now we look at both sources.
    comp_sig, comp_scr = lookup_composite(ticker, port_df, composites)
    composite_conflict   = False
    composite_available  = comp_sig is not None or comp_scr is not None
    # 1b C3a: a withheld composite verdict is "no decision", not an available composite. It
    # must never read "confirmed": it lands on the unverified tier (the conflicts line is
    # excluded from the "mixed" test below so the tier stays "unverified", not "mixed").
    composite_withheld = comp_sig == WITHHELD_SIGNAL
    _WITHHELD_LINE = (
        "Composite signal: verdict withheld — a pillar couldn't be measured, "
        "so no buy decision on this name"
    )
    if composite_withheld:
        composite_available = False
        conflicts.append(_WITHHELD_LINE)
    if composite_available:
        buy_words       = ("Strong Buy", "Buy")
        hold_sell_words = ("Hold", "Sell", "Avoid", "Weak")
        _sig_disp = comp_sig or "n/a"
        _scr_disp = f"{composite_score_text(comp_scr)}/100" if comp_scr is not None else "—"
        if comp_sig and any(w in comp_sig for w in buy_words):
            agreed.append(f"Composite signal: {_sig_disp} ({_scr_disp})")
        elif comp_sig and any(w in comp_sig for w in hold_sell_words):
            conflicts.append(
                f"Composite signal: {_sig_disp} ({_scr_disp}) — "
                "technicals say Buy but full multi-factor analysis is more cautious"
            )
            composite_conflict = True
        else:
            agreed.append(f"Composite signal: {_sig_disp} ({_scr_disp})")

    # ── Layer 3: News sentiment ───────────────────────────────────────────────
    ticker_news = [n for n in (news_items or []) if str(n.get("ticker", "")).upper() == ticker]
    sentiment_conflict = False
    if ticker_news:
        avg_compound  = sum(n.get("compound", 0) for n in ticker_news) / len(ticker_news)
        best_headline = max(ticker_news, key=lambda n: abs(n.get("compound", 0)))
        if avg_compound <= NEWS_SENTIMENT_NEGATIVE:
            conflicts.append(
                f"News sentiment: Negative (avg {avg_compound:+.2f}) — "
                f"\"{(best_headline.get('title') or best_headline.get('headline') or '')[:60]}\""
            )
            sentiment_conflict = True
        elif avg_compound >= NEWS_SENTIMENT_POSITIVE:
            agreed.append(f"News sentiment: Positive (avg {avg_compound:+.2f})")
        else:
            agreed.append(f"News sentiment: Neutral (avg {avg_compound:+.2f})")
    # No news available — don't add to agreed (absence of data ≠ confirmation)

    # ── Layer 4: Earnings risk ────────────────────────────────────────────────
    # Earnings date is looked up from a UNION of held_data + earnings_lookup so
    # non-held new picks are also screened. Previously the check fired only on
    # held positions, so a brand-new scanner pick with earnings tomorrow could
    # be marked "Confirmed" with no caution.
    earnings_conflict = False
    earn_days = None
    earn_date = None
    if earnings_lookup and ticker in earnings_lookup:
        earn_date = earnings_lookup[ticker]
    elif held_data and ticker in held_data:
        earn_date = (held_data[ticker] or {}).get("earnings")
    if earn_date:
        earn_days = _days_until(earn_date, today)
        if earn_days is not None and 0 <= earn_days <= EARNINGS_IMMINENT_DAYS:
            label = "today" if earn_days == 0 else f"in {earn_days}d"
            conflicts.append(
                f"Earnings {label} ({earn_date}) — binary event risk; "
                "signals may not hold post-release"
            )
            earnings_conflict = True
        elif earn_days is not None and EARNINGS_IMMINENT_DAYS < earn_days <= EARNINGS_MANAGEABLE_DAYS:
            agreed.append(f"Earnings in {earn_days}d — manageable window")

    # ── Layer 5: Analyst revisions (held positions with held_data) ────────────
    if held_data and ticker in held_data:
        revs = ((held_data[ticker] or {}).get("revisions") or {})
        net  = revs.get("net")
        if net is not None:
            if net >= 2:
                agreed.append(f"Analyst revisions: +{net} net upgrades (90d)")
            elif net <= -2:
                conflicts.append(f"Analyst revisions: {net} net downgrades (90d)")
            else:
                agreed.append(f"Analyst revisions: flat ({net:+d} net)")

    # ── Verdict ───────────────────────────────────────────────────────────────
    layers = len(agreed) + len(conflicts)

    # Earnings within 7 days is a binary risk event. When combined with other signal
    # conflicts it must ESCALATE severity, not override to a lower "caution" level.
    if earnings_conflict and (composite_conflict or sentiment_conflict):
        verdict       = "conflicted"
        verdict_label = "❌ Conflicted — Earnings + Signal Conflict"
        verdict_color = "#ef4444"
    elif composite_conflict and sentiment_conflict:
        verdict       = "conflicted"
        verdict_label = "❌ Conflicted — Multiple Conflicts"
        verdict_color = "#ef4444"
    elif composite_conflict:
        verdict       = "conflicted"
        verdict_label = "❌ Conflicted — Composite vs Technical"
        verdict_color = "#ef4444"
    elif earnings_conflict:
        verdict       = "caution"
        verdict_label = f"⚠️ Caution — Earnings Within {EARNINGS_IMMINENT_DAYS} Days"
        verdict_color = "#f59e0b"
    elif sentiment_conflict:
        verdict       = "mixed"
        verdict_label = "⚠️ Mixed — Negative News"
        verdict_color = "#f59e0b"
    elif [c for c in conflicts if c != _WITHHELD_LINE]:
        verdict       = "mixed"
        verdict_label = "⚠️ Mixed"
        verdict_color = "#f59e0b"
    elif not composite_available:
        # Composite signal isn't loaded for this ticker — can't issue
        # "Confirmed" regardless of held status. The "Verify" amber treatment
        # surfaces the data gap. Held vs non-held only changes the message
        # (the user knows whether they own it or not), not the verdict tier.
        verdict       = "unverified"
        verdict_label = (
            "🔍 No decision — verdict withheld" if composite_withheld else
            "🔍 Verify — Composite Signal Missing" if is_held else
            "🔍 Verify — Run Analysis First"
        )
        verdict_color = "#f59e0b"   # amber — action required, not a green light
    else:
        # Composite IS available, no conflicts above — full Confirmed regardless
        # of whether the user already holds the position. Previously this branch
        # only fired for is_held=True, leaving non-held picks at "Unverified"
        # even when the pre-fetched composite cleared the gate. That made every
        # new scanner pick look amber on the Brief and stored an "Unverified"
        # verdict in the recommendations log for things that were actually
        # fully confirmed.
        verdict       = "confirmed"
        # Compact form (Consistency #6) — this legacy field only ever renders as a
        # small nowrap badge (app.py Grow Today / scanner-picks pills), never as a
        # card headline; the verbose one-liner for that role is verdict_one_liner.
        # "Signals Agree" not bare "Confirmed" — echoes reconcile_signals()'s own
        # "Go — All Signals Agree" label (which this compact form is a fallback
        # for) and avoids colliding with thesis_cluster.py's unrelated
        # cluster-match "Confirmed" (2026-08-04 UX audit CA4).
        verdict_label = "✅ Signals Agree"
        verdict_color = "#22c55e"

    # ── Central reconciliation — populates the explicit one-liner the UI ─────
    # surfaces render alongside the tier badge. Calling reconcile_signals here
    # keeps the resolution copy consistent everywhere: same wording in Daily
    # Briefing, Grow Today, Market Scanner, and Watchlist.
    _news_compound = _ticker_news_avg(news_items, ticker)
    _reconciled = reconcile_signals(
        ticker=ticker,
        momentum_score=scan_score,
        momentum_signal=scan_sig,
        composite_score=comp_scr,
        composite_signal=comp_sig,
        is_held=is_held,
        is_mover=is_mover,
        earnings_days=earn_days,
        news_sentiment=_news_compound,
        momentum_available=not scanner_row_is_synthetic,
    )

    return {
        "verdict":             verdict,
        "verdict_label":       verdict_label,
        "verdict_color":       verdict_color,
        "verdict_one_liner":   _reconciled["one_liner"],
        "verdict_reconciled":  _reconciled,
        "agreed":              agreed,
        "conflicts":           conflicts,
        "layers_checked":      layers,
        "earn_days":           earn_days,
        "is_held":             is_held,
        "composite_available": composite_available,
    }


# ── Grow Today ───────────────────────────────────────────────────────────────

def _add_entry_ok(row) -> bool:
    """The ONE add-to-winner entry rule: a held "Strong Buy" whose composite
    clears COMPOSITE_BUY and whose gap to stop is at least ADD_WINNER_MIN_GAP_PCT.

    Shared by _grow_today's bull-day add loop AND its adds_paused disclosure
    (non-bull days), so the two can never disagree about who "would qualify".
    """
    return (
        "Strong Buy" in str(row.get("Signal", ""))
        and _f(row.get("Score"), 0) >= COMPOSITE_BUY
        and _f(row.get("Gap to Stop (%)"), 0) >= ADD_WINNER_MIN_GAP_PCT
    )


def _thesis(ticker: str, scanner_row: dict, is_sector_leader: bool) -> str:
    parts = []
    trend  = str(scanner_row.get("Trend", ""))
    mom_1m = _f(scanner_row.get("1M Momentum", 0))
    mom_3m = _f(scanner_row.get("3M Momentum", 0))
    rsi    = _f(scanner_row.get("RSI", 50))

    if "Strong Uptrend" in trend:
        parts.append("price above both 20d and 50d MAs — primary trend intact")
    elif "Uptrend" in trend:
        parts.append("price above 20d MA — trend building")

    if mom_1m > 10:
        parts.append(f"1M momentum +{mom_1m:.1f}% — strong recent acceleration")
    elif mom_1m > 5:
        parts.append(f"1M momentum +{mom_1m:.1f}%")

    if mom_3m > 20:
        parts.append(f"3M momentum +{mom_3m:.1f}% — sustained move")

    if 40 <= rsi <= 60:
        parts.append("RSI in ideal entry zone (not overbought)")
    elif rsi < 40:
        parts.append(f"RSI {rsi:.0f} — oversold, mean-reversion potential")
    elif rsi > 70:
        # round(rsi) > 70 prints whole ("RSI 75"); 70 < rsi <= 70.5 keeps a decimal so the
        # line never reads "RSI 70 — above 70".
        _rsi_txt = f"{rsi:.0f}" if round(rsi) > 70 else f"{rsi:.1f}"
        parts.append(f"RSI {_rsi_txt} — above 70")

    if is_sector_leader:
        parts.append("sector leading the market today — institutional tailwind")

    return (". ".join(parts).capitalize() + ".") if parts else "Momentum and trend aligned."



def _recently_added(ticker, held_data, cooldown: int = ADD_WINNER_COOLDOWN_DAYS) -> bool:
    """True when the user added shares to `ticker` within the cooldown window —
    used to suppress repeat add-to-winner nudges right after they acted on one
    (the PATH case). days_since_last_buy is the age of the newest still-held lot
    (attached in app.py). None (no trade journal) → False (calm, not blind)."""
    d = (held_data or {}).get(ticker) or (held_data or {}).get(str(ticker).upper()) or {}
    dslb = d.get("days_since_last_buy")
    return dslb is not None and dslb < cooldown


def _expired_macro_series(today) -> "list[dict] | None":
    """Thin wrapper around reference_shelf.expired_macro_series for use inside
    _grow_today.

    Return contract (critical — do not collapse):
      ``None``  — could not verify (import error, parse failure, any exception).
                  This is NOT "nothing expired".  A caller that treats None as []
                  silently turns "we don't know" into "we checked and it's fine."
      ``[]``    — verified, nothing expired.
      list      — one or more expired recurring series.

    G-07 never reads this value: the new-pick suppression in _grow_today uses
    macro_calendar directly and runs BEFORE this call.  A failure here can never
    remove a suppression; it can only mean the UI annotation is missing.
    """
    try:
        from stock_analyzer import reference_shelf as _rs
        return _rs.expired_macro_series(today)
    except Exception:
        return None


def _grow_today(port_df, scanner_results, news_items, held_data, today,
                portfolio_value: float, market_context: dict,
                act_today: list | None = None,
                review_list: list | None = None,
                composites: dict | None = None,
                risk_recs: list | None = None,
                earnings_lookup: dict | None = None,
                macro_events: list | None = None,
                movers: list | None = None,
                deterioration: list | None = None,
                winner_profile: dict | None = None,
                net_capital: float | None = None,
                sold_today: set | None = None,
                spy_df=None,
                etf_candidates: list | None = None,
                cluster_add_blocks: dict | None = None,
                pair_add_blocks: dict | None = None,
                corr_unchecked: list | None = None,
                corr_coverage: dict | None = None,
                beta_fit: dict | None = None,
                scan_state: dict | None = None,
                macro_unread: bool = False,
                trades_unread: bool = False,
                held_extra: "set | frozenset | None" = None,
                held_unread: "str | None" = None,
                corr_gate_wired: bool = False,
                risk_off_held: set | None = None,
                trim_held: "set | frozenset | None" = None,
                price_check_for=None,
                chart_as_of=None) -> dict:
    """
    Build growth-oriented action list calibrated to today's market tone.

    market_context keys: sp500_pct, nasdaq_pct, tone ('bull'|'bear'|'flat'),
                         leading_sectors [{"sector", "etf", "return_1w"}],
                         tone_available (False = the S&P read failed) and
                         tone_read_at (aware ET datetime of that read). Buy-check
                         C4b: an unread market, or a read that isn't today's
                         session (pre-open / closed day), HOLDS every pick, ETF
                         pick and add through `tone_freshness.grow_entry_hold`
                         (returned as `entry_hold`; None when not held).
    macro_unread: buy-check C4m. True = the macro-event calendar couldn't be read
                         (`macro_events` was None, not []): the day is held
                         whole (`entry_hold.check == "macro_unread"`) after the
                         bear branch, because an unread calendar can't say which
                         sector. The default False (every direct caller / test)
                         changes nothing; `build_daily_briefing` is the one
                         production caller and passes `macro_read.events_unread`.
    trades_unread: buy-check C5 chunk B (SoldTodayLeak). True = the trade journal
                         couldn't be read, so `sold_today` can't be trusted (an
                         empty set would read as "nothing sold"): the day is held
                         whole (`entry_hold.check == "trades_unread"`) after the
                         macro hold and before the not-today hold. The default
                         False changes nothing; `build_daily_briefing` is the one
                         production caller.
    held_extra: WatchlistHeldSetIgnoresBroker B-b. The full set of names held for NEW buys (the
                         journal's RAW holdings, priced or not, today's logged buys, and the names
                         Robinhood holds that the journal doesn't: `broker_held.held_for_buys`). Joined
                         into this function's held set at the ONE place it is built, so a new pick, a
                         mover, a lead and an ETF pick never name one of them. Adds and held-news read
                         `port_df` and are unchanged. None (the default) changes nothing.
    held_unread: WatchlistHeldSetIgnoresBroker B-b. The reason that set couldn't be built
                         ("holdings_unread" / "bad_ticker" / "trades_unread", `broker_held.WHY_*`):
                         the day is held whole (`entry_hold.check == "held_unread"`) after the
                         trades_unread hold and before the not-today hold. None (the default) changes
                         nothing.
    risk_off_held: RiskOffCompoundsAcrossSessions C2. Tickers whose next risk-off trim is held
                         across sessions (`risk_off_pace.pace`): no card today, but no new pick or
                         add either (`_act_blocked`, and an add's CARD pause labelled
                         `decision_bucket.RISK_OFF_HOLD_LABEL`). They do NOT join `sold_today`.
                         None (the default, not wired) changes nothing.
    trim_held: FixedPctTrimRepeatsAfterLog C2. Tickers whose deterioration / profit-lock trim is
                         held because sales since the name's last high cover it: no card today, but
                         no new pick or add either (`_act_blocked`, and an add's CARD pause labelled
                         `decision_bucket.TRIM_HOLD_LABEL`). They do NOT join `sold_today`. None /
                         empty (the default) changes nothing.
    price_check_for: XcheckGrowTodaySize C1. A `price_check_run.make_reader` reader (prefetch /
                         state). A new pick, mover or ETF pick whose two price sources DISAGREE
                         (`price_dispute_hold`) is held where the slots fill: no size, no sector slot,
                         never an overflow name, recorded in `price_held_picks` (check
                         "price_dispute", no gate id, no ledger row), and the next confirmed
                         candidate fills the slot. A name the check couldn't run on is sized with
                         `price_unchecked` (the "couldn't be checked" note). A held add rides
                         `entry_held_adds` (check "price_dispute") on a bull day. Nothing is read on a
                         held or bear day. None (the default, not wired) changes nothing but adds the
                         always-present `price_held_picks` key ([]).
    chart_as_of: D1 C3 (G-42g). The ON / OFF switch of the own-chart gate (the name is kept; the
                         date itself is not read). The read of every candidate always uses `today`
                         (`own_chart_hold.read`: completed bars before it). Every candidate carries
                         `chart_read` (the one read, JSON-safe) whatever the value; when it is not
                         None, a
                         new pick, mover or ETF pick whose own chart reads EXIT
                         (`own_chart_hold.result_from`) is held where the slots fill, like
                         `price_check_for`: no size, no sector slot, never an overflow name, in
                         `deterioration_held_picks` (G-42g for a stock, no gate id for a fund), and
                         the next candidate fills the slot. A name that never reached a slot (a
                         sector-slot, pick-cap or mover-cap leftover) is decided by the same read
                         and, when held, is listed there too with no gate id (it was not a would-be
                         pick, so no ledger row) and is not an overflow name. A chart that can't be read is an
                         abstention in `deterioration_unread_picks` (no gate id, no ledger row),
                         never a pass. `build_daily_briefing` passes it only while the S&P 500
                         trend reads clear; None (the default, not wired, and every trend-held day)
                         holds nothing: every bucket, `trend_held_picks` included, is unchanged.
                         Both keys are always present ([]).
    corr_gate_wired: entry-holds Batch A1 (CorrNoneProceeds, owner Q5 2026-11-29). True =
                         the caller built the G-26 / G-25 correlation maps (🏠 Home): a
                         ``pair_add_blocks`` or ``cluster_add_blocks`` of None then means
                         "couldn't be built" and HOLDS the add (``"CORR_UNREAD"`` in
                         `_add_block_gate`: `entry_held_adds`, check "corr_unread", no gate
                         id, no ledger row; `corr_add_unread.decide`). The default False
                         (the cron, which has never built the maps, every direct caller and
                         test) leaves a None map as "not wired": the add proceeds, byte-
                         identical to before. Must be exactly True to arm.
    act_today  : output of _act_today — tickers flagged here are excluded.
    review_list: output of _review_list — tickers flagged here (e.g. earnings-
                 overweight or weak-large-position TRIM_TO_TARGET) are ALSO
                 excluded. Without this, a review-origin trim never suppressed
                 a same-day add-to-winner pick on the same ticker (2026-07-30
                 coordination-gap fix; earnings-overweight-trim is review-origin,
                 not act_today-origin, so it silently slipped past the earlier
                 act_today-only check).
    composites : {ticker: load_all() result} for top scanner picks — used to
                 validate conviction using the full composite score so the label
                 reflects more than just momentum.
    risk_recs  : Risk Advisor recommendations — tickers flagged for trim (beta
                 or sharpe root_tickers) are suppressed from add-to-winner so
                 the briefing never tells the user to trim X and add to X.
    deterioration : output of deterioration_signals() — a held ticker carrying
                 an active WATCH tier is SUPPRESSED from add-to-winner (moved to
                 deterioration_blocked_adds with a visible reason), not annotated:
                 the app must not nudge to ADD to a name showing early
                 deterioration, even on a Strong Buy composite. WATCH is
                 entry-price-agnostic, which is why this is the principled add
                 gate. (Changed 2026-07-21; was annotate-only, which read as
                 "add more to a name I'm telling you is weakening" — the FSLR case.)
    winner_profile : output of personalized_discovery.build_winner_profile() — the
                 composite/momentum band + top sectors of the user's own REALIZED
                 winning entries. None when there isn't enough history yet (never
                 fabricated at low N). Attached to new_picks ONLY (not
                 add_positions — an add-to-winner is a call already made once, not
                 a fresh entry decision) as pick["personalized_match"]. Diagnostic
                 annotation only, same as "divergence" above — never gates,
                 re-scores, or re-ranks; the pick has already cleared every gate.
    net_capital : optional (F-255) — equity after margin debit, threaded straight
                 into every _position_size_for_render call so new-pick and
                 add-to-winner sizing both respect the SEPARATE net-capital cap.
                 None (the default, and every caller before F-255) leaves sizing
                 byte-identical to the pre-F-255 output.
    spy_df      : no longer read here (D1 C3, 2026-12-29): a candidate's own-chart line
                 comes from `own_chart_hold` (completed bars, no benchmark), so the
                 TRIM tier can't appear on a candidate. Kept so every caller still binds.
    etf_candidates : optional (ETF-support Phase 2b) — list of
                 {"ticker", "group", "bundle", ...} dicts resolved by
                 etf_candidates_mod.resolve_etf_candidates() with each
                 not-held candidate's bundle already attached by the caller
                 (app.py / headless_alert_engine.py), or a {"kind":
                 "held_group", "reason": ...} screen-out entry. `None` (the
                 default, and every caller before Phase 2b) or `[]` is a
                 clean no-op — byte-identical new_picks/every other return
                 key to the pre-Phase-2b output, `etf_screened_out == []`.
                 A SEPARATE candidate pool from curated_rows/mover_rows —
                 never truncated by or subjected to the equity fundamentals
                 gate, capped at its own ETF_MAX_PICKS allowance.
    cluster_add_blocks : optional (G-25, docs/plans/cluster-add-gate.md) —
                 cluster_add_gate.add_block_map() output: {TICKER: {...}} for
                 held tickers that are themselves an endpoint of a newly-
                 formed warning-tier correlation pair since the owner's last
                 acknowledged Structural Scan. `None` (the default, and every
                 caller before G-25) leaves add_positions/every other key
                 byte-identical to the pre-G-25 output — this is the
                 regression-safety net. Checked with `is not None`, never
                 `or {}`: a `None` here means "couldn't check" (D4 fail-open
                 — the add proceeds, uncaptioned as blocked) and collapsing
                 it to `{}` would be indistinguishable from "checked, nothing
                 new," the offline-sentinel-collapse bug class this project
                 has a dedicated antipattern gate for.
    pair_add_blocks : optional (G-26, owner decisions 2026-10-08) —
                 pair_add_gate.add_block_map() output: {TICKER: {...}} for
                 held tickers sitting at the danger-tier end of a STANDING
                 correlated pair (CORR_DANGER_PAIRS_THRESHOLD), independent
                 of whether a PAIR_RISK trim card exists for it. Checked
                 BEFORE cluster_add_blocks (G-25) — a pair that is both a
                 new cluster pairing and already at danger tier records
                 under G-26, never G-25. UNLIKE G-25, this has no
                 acknowledge/override path: the pause lasts for as long as
                 the pair stays at danger tier and both names are held.
                 `None` (the default, and every caller before G-26) leaves
                 every existing key byte-identical to the pre-G-26 output —
                 checked `is not None`, never `or {}`.
    corr_unchecked : optional (disclosure-only G-25/G-26 follow-on,
                 docs/plans/pair-add-gate.md's fail-open-blind-spot fix) —
                 portfolio.correlation_unchecked() output: the list of held
                 tickers missing from this render's correlation matrix (an
                 unpriceable holding's PARTNER could still proceed with an
                 add suggestion, uncaptioned, unless this is disclosed).
                 PASSTHROUGH ONLY — this function never reads it in any
                 skip/suppress decision; it is carried unchanged onto
                 `grow_today["corr_unchecked"]` on every return path
                 (including the bear-day early return) purely so the render
                 layer can show a disclosure caption. `None` (the default,
                 and every caller before this follow-on) leaves every
                 existing key byte-identical.
    corr_coverage : optional (CorrYoung C3b) -- portfolio.correlation_coverage()
                 output for the SAME matrix. Read ONLY for the Q2 hold: a held
                 name listed in corr_coverage["left_out"] (too little price
                 history, or none) has no measured correlation, so its add is
                 held with a visible reason (`entry_held_adds`, check
                 "corr_unmeasured", no ledger row). The thin-sample hold itself
                 comes from the "sample" tag on the G-26 / G-25 block entries.
                 `None` (the default; the cron passes nothing) leaves every
                 key byte-identical.
    beta_fit   : optional (beta-gate C2, G-06 on Grow Today) --
                 {"portfolio_beta": float | None, "fit_state": the
                 buy_check_state.fit_state result}. Read ONLY through
                 beta_fit_gate.decide: a high-beta buy onto a high-beta book is
                 held (`beta_blocked_picks` / `beta_blocked_adds`, ledgered as
                 G-06), and a buy whose beta couldn't be checked, where the unread
                 leg could bind, is held as "couldn't check" (`beta_unknown_picks`;
                 an add rides `entry_held_adds`; an ETF rides `etf_screened_out`).
                 `None` (the default: not wired, tests only) skips every beta
                 check and leaves every pre-existing key byte-identical. A
                 non-dict reads as {} (fit unknown -> hold).
                 `fit_state["unpriced"]` (buy-check C5, chunk A) is also read, ONLY
                 through sector_unpriced.decide: a pick or add in the sector of a
                 holding the frame left out for want of a price (or in ANY classified
                 sector when that holding's sector can't be named) is held as
                 "couldn't check" (`fit_unpriced_picks`; an add rides
                 `entry_held_adds` with check "fit_unpriced"). It runs after every
                 policy gate (a real G-16 breach binds first, with its ledger row),
                 has no gate id and writes no ledger row; an ETF pick is never
                 held by it. An absent / None / empty `unpriced` changes nothing.
    scan_state : optional (beta-gate C3, ScanCacheAnyAge) -- a
                 scan_freshness.decide result for the saved scan that feeds
                 `scanner_results`. Anything but "fresh" (stale, unknown, or a
                 non-dict) HOLDS the scan: the curated and mover pools are not
                 evaluated, so no pick, overflow / flat-day pick or new_pick
                 budget use comes from a scan that isn't today's post-open one;
                 every qualifying scan name is listed unsized in
                 `unevaluated_leads` and `scan_hold` carries the banner text.
                 The ETF lane and the add lanes don't use the scan and are
                 untouched. `None` (the default: not wired, tests only) leaves
                 every pre-existing key byte-identical; `scan_hold` is always
                 present (None when not wired or fresh).
    """
    tone        = market_context.get("tone", "flat")
    sp500_pct   = _f(market_context.get("sp500_pct", 0))
    nasdaq_pct  = _f(market_context.get("nasdaq_pct", 0))
    lead_secs   = market_context.get("leading_sectors", [])
    lead_names  = {ls.get("sector", "") for ls in lead_secs}
    held_tickers = _held_tickers(port_df)
    if held_extra is not None:
        # B-b: the names held for a NEW buy that the priced book doesn't list (an unpriced holding,
        # today's logged buys, a Robinhood-only name). Upper-cased like the scanner / candidate names.
        held_tickers = held_tickers | {str(t).strip().upper() for t in held_extra if str(t).strip()}

    # ── Cross-reference the Brief to block conflicting picks ──────────────────
    # Any ticker already flagged ANYWHERE in today's Brief (act_today OR
    # review_list — sell, stop, risk reduce, or a review-origin trim) must not
    # appear in Grow Today — contradicting signals in the same briefing is
    # dangerous. (Chunk 7a: held-name ADDS no longer read this set -- they use
    # decision_bucket.add_blocking_cards, news WATCH excluded, owner N-A
    # 2026-10-18; new picks / leads / ETF held-group keep this broad set.)
    # decision_bucket.all_flagged_tickers() is the canonical broad
    # set (2026-07-29 audit H6) and resolves ticker=None/action.trim_ticker
    # macro-card shapes correctly, which a naive `.get("ticker")` loop misses.
    _act_blocked: set = decision_bucket.all_flagged_tickers(act_today, review_list)
    # Tickers sold this session must never immediately re-appear as buys.
    if sold_today:
        _act_blocked |= sold_today
    # RiskOffCompoundsAcrossSessions C2: a name whose next risk-off trim is held (sold on an
    # earlier session, SPY not 5% lower) has no card today but must not come back as a new pick
    # or an add either. None (not wired, every caller before C2) changes nothing.
    if risk_off_held:
        _act_blocked |= {str(_h).upper() for _h in risk_off_held}
    # FixedPctTrimRepeatsAfterLog C2: the same for a fixed-percent trim held by an earlier session's
    # sale (no card today, no buy of the name either).
    if trim_held:
        _act_blocked |= {str(_h).upper() for _h in trim_held}
    _act_risk_flags: list[str] = []
    for _ai in (act_today or []):
        _action = str(_ai.get("action", ""))
        if "RISK —" in _action:
            _act_risk_flags.append(_action.replace("RISK — ", ""))
    risk_banner = _act_risk_flags[:3] if _act_risk_flags else None

    # Risk Advisor trim targets — used to suppress add-to-winner conflicts.
    _trim_set = _trim_targets(risk_recs)

    # Drift-trim set: positions overweight enough that the equal-weight
    # rebalancer would flag them for trim. Adding to a position the rebalance
    # logic would trim creates a same-day contradiction. Default target =
    # 100/N (equal weight); trim threshold = target + 5pp.
    _drift_trim_set: set = set()
    if port_df is not None and not port_df.empty:
        _n_pos = len(port_df)
        if _n_pos > 0:
            _eq_target = 100.0 / _n_pos
            _trim_floor = _eq_target + TOLERANCE_WATCH   # the Rebalancer's action band
            for _, _row in port_df.iterrows():
                if _f(_row.get("Weight (%)"), 0) > _trim_floor:
                    _drift_trim_set.add(str(_row["Ticker"]).upper())

    # Macro gate — hard-suppress new picks in sectors with imminent HIGH-impact
    # macro events. Opening a fresh position into a known binary catalyst is
    # exactly the institutional anti-pattern this gate prevents.
    # Lifted to entry_eligibility (shared new-entry check); clock read stays here.
    try:
        import pytz as _pytz
        _now_et_dt = _dt.now(_pytz.timezone("America/New_York"))
    except Exception:
        _now_et_dt = None                                  # keep gate on
    _macro_map = macro_block_map(macro_events, today, _now_et_dt)
    # None (macro_events unread) leaves this per-pick map empty; the unread
    # calendar is held for the WHOLE day by `macro_unread` below (buy-check C4m),
    # so no pick is ever called on it.
    _macro_blocked_sectors: set = set(_macro_map["sectors"]) if _macro_map else set()
    _macro_block_reasons:   dict = dict(_macro_map["reasons"]) if _macro_map else {}

    # Sector concentration gate — sectors already AT/ABOVE the hard cap. Opening
    # or adding to a position in such a sector deepens a concentration the cap
    # exists to stop (the ESTC case: a Strong-Buy add surfaced while its sector
    # was 44% over the 35% cap). Since RiskAdvisorElevatedVsRoom (2026-12-25) the
    # cap holds buys and the Risk Advisor trims only from SECTOR_TRIM_TRIGGER, so
    # the hold stands alone: no add while the sector is at the cap. Mirrors the
    # macro gate. The weight is the RAW market-value share (concentration_band),
    # so it reads the same side of the cap as the dollars and the advisor do.
    _breached_sectors: set = set()
    _sector_wt_map: dict = {}
    if port_df is not None and not port_df.empty and "Weight (%)" in port_df.columns:
        _sec_wt = port_df.groupby("Sector")[_gate_wt_col(port_df)].sum()
        # "Other" is a classification artifact (unclassified holdings), not a
        # real correlated sector — exclude it so picks/adds aren't suppressed by
        # a phantom cap breach. Mirrors risk_advisor's UNCLASSIFIED_SECTOR exclusion.
        _sector_wt_map = {str(_s): _f(_w, 0) for _s, _w in _sec_wt.items()
                          if str(_s) != UNCLASSIFIED_SECTOR}
        _raw_sec = _concentration_band.raw_sector_pcts(port_df)
        if _raw_sec is not None:
            _sector_wt_map = dict(_raw_sec)
        _breached_sectors = {_s for _s, _w in _sector_wt_map.items()
                             if _w >= SECTOR_CEILING}

    # Deterioration WATCH map (hoisted above the bear early return: the
    # adds_paused disclosure below reads it, and so does the G-20 pre-pass).
    _watch_by_ticker: dict = {
        str(d["ticker"]).upper(): d for d in (deterioration or []) if d.get("tier") == "WATCH"
    }

    # Add-lane CARD set (chunk 7a, owner decision N-A Option 2, 2026-10-18):
    # any Act Today card (incl. critical news), any Review card EXCEPT a news
    # WATCH, or a sale today. A Review news WATCH is an ENTRY decision (below),
    # not a card block; the add card carries a note instead.
    _add_cards: dict = decision_bucket.add_blocking_cards(
        act_today, review_list, sold_today, held=risk_off_held, trim_held=trim_held)
    _review_news_watch: dict = decision_bucket.review_news_watch_by_ticker(review_list)

    _entry_memo: dict = {}
    # XcheckGrowTodaySize C1 (owner Q1: a held add is held on a price dispute too): the price
    # cross-check reads an add ONLY on a bull day's full evaluation. It is switched on after every
    # early return below (held / bear days call `_adds_paused_list` and must read nothing) and
    # never on a flat day (adds are paused there; no add is decided).
    _price_adds_on = {"on": False}

    def _entry_verdict(_r) -> dict:
        """The shared new-entry check for ONE held name's add -- exactly stale
        data, negative news and imminent earnings (no tone: the bull loop only
        runs on bull days; no macro: owner decision N-C). Memoised per ticker so
        the bull loop and adds_paused read the same verdict. A crash fails
        CLOSED (a hold), never open."""
        _t = str(_r["Ticker"])
        _tu = _t.upper()
        if _tu in _entry_memo:
            return _entry_memo[_tu]
        try:
            _b = (held_data or {}).get(_t)
            if not _b:
                _b = None
            _ed = None
            if earnings_lookup and _t in earnings_lookup:
                _ed = earnings_lookup[_t]
            elif isinstance(_b, dict):
                _ed = _b.get("earnings")
            _edays = _days_until(_ed, today) if _ed else None
            _nitems = [n for n in (news_items or [])
                       if str(n.get("ticker", "")).upper() == _tu]
            _checks = (entry_eligibility.check_stale,
                       entry_eligibility.check_news,
                       entry_eligibility.check_earnings)
            _pc = None
            if price_check_for is not None and _price_adds_on["on"]:
                # No `grow_lane` is passed (None): an add is held, not Grow Today's own emailed
                # pick, so the check applies (`price_dispute_hold.entry_result` exempts only True).
                _checks = _checks + (entry_eligibility.check_price_dispute,)
                _pc = price_check_for.state(_t)
            _v = entry_eligibility.entry_check(
                bundle=_b,
                news=entry_eligibility.news_ctx_from_items(_nitems),
                earnings_days=_edays,
                ticker=_t,
                checks=_checks,
                price_check=_pc,
            )
        except Exception:
            _h = {"check": "check_failed", "gate_id": None,
                  "reason": "entry check couldn't run",
                  "clears_when": "the entry check can run again — reload the page",
                  "gate_value": None, "gate_threshold": None}
            _v = {"eligible": False, "holds": [_h], "binding": _h,
                  "unchecked": [], "passed": []}
        _entry_memo[_tu] = _v
        return _v

    def _is_thin(_entry) -> bool:
        """A G-26 / G-25 block entry tagged "thin" (CorrYoung C3): the pair was
        read on too few shared returns, so it holds the add as CORR_UNMEASURED
        rather than binding as the gate."""
        return isinstance(_entry, dict) and _entry.get("sample") == "thin"

    def _corr_unmeasured(_tu: str) -> "dict | None":
        """Why this ticker's correlation can't be measured, or None. Three
        cases, in order: a thin G-26 pair entry, a thin G-25 cluster entry, and
        (Q2) a ticker left out of the matrix (`corr_coverage["left_out"]`:
        short_history or no_prices). Returns {"kind", "reason", "clears_when",
        "gate_value", "gate_threshold"}. Plain text, no dollar signs."""
        _thin_clears = (f"when the correlation sample reaches {CORR_MIN_OBS_TRUSTED} "
                        "shared daily returns")
        if pair_add_blocks is not None and _tu in pair_add_blocks and _is_thin(pair_add_blocks[_tu]):
            _e = pair_add_blocks[_tu]
            return {"kind": "thin_pair", "reason": pair_add_gate.describe_reason(_e),
                    "clears_when": _thin_clears,
                    "gate_value": _e.get("n_obs"), "gate_threshold": CORR_MIN_OBS_TRUSTED}
        if cluster_add_blocks is not None and _tu in cluster_add_blocks and _is_thin(cluster_add_blocks[_tu]):
            _e = cluster_add_blocks[_tu]
            _n = _e.get("n_obs")
            _count = (f"only {_n} shared daily return{'' if _n == 1 else 's'}"
                      if isinstance(_n, int) and not isinstance(_n, bool)
                      else "too few shared daily returns")
            _plist = _e.get("partners")
            _names = ", ".join(sorted({
                str(p[0]).upper() for p in (_plist if isinstance(_plist, list) else [])
                if isinstance(p, (list, tuple)) and p
            })) or "its partner"
            return {"kind": "thin_cluster",
                    "reason": (
                        f"New-cluster check with {_names} couldn't be measured: {_count} "
                        f"({CORR_MIN_OBS_TRUSTED} needed). Add paused until it can be "
                        "(a Structural Scan can't be saved on this sample); this is "
                        "not a finding that they move together."),
                    "clears_when": _thin_clears,
                    "gate_value": _n, "gate_threshold": CORR_MIN_OBS_TRUSTED}
        # RAW left_out list (no n_returns filter): a name the coverage lists as
        # left out is held even when its count is unreadable.
        for _lo in corr_window.raw_left_out(corr_coverage):
            if str(_lo["ticker"]).strip().upper() != _tu:
                continue
            _need = corr_window.need_of(corr_coverage)
            if _lo.get("reason") == "short_history":
                _nr = _lo.get("n_returns")
                if isinstance(_nr, bool) or not isinstance(_nr, (int, float)) or not math.isfinite(_nr):
                    return {"kind": "short_history_unreadable",
                            "reason": (
                                f"{_tu}'s correlation with your other holdings can't be measured: "
                                f"too little price history ({_need} needed). Add held until it can be."),
                            "clears_when": f"when {_tu} has {_need} daily returns of price history",
                            "gate_value": None, "gate_threshold": _need}
                _nr = int(_nr)
                return {"kind": "short_history",
                        "reason": (
                            f"{_tu}'s correlation with your other holdings can't be measured: "
                            f"only {_nr} daily return{'' if _nr == 1 else 's'} of price "
                            f"history ({_need} needed). Add held until it can be."),
                        "clears_when": f"when {_tu} has {_need} daily returns of price history",
                        "gate_value": _nr, "gate_threshold": _need}
            return {"kind": "no_prices",
                    "reason": (
                        f"{_tu}'s correlation with your other holdings can't be measured: "
                        "no usable price history this run. Add held until it can be."),
                    "clears_when": f"when {_tu}'s price history loads",
                    "gate_value": None, "gate_threshold": _need}
        return None

    def _beta_decision(_ticker_beta) -> "dict | None":
        """The ONE G-06 / couldn't-check decision (beta_fit_gate.decide) for a
        candidate with this beta. None when `beta_fit` is None (not wired)."""
        if beta_fit is None:
            return None
        _bf = beta_fit if isinstance(beta_fit, dict) else {}
        return beta_fit_gate.decide(
            port_beta=_bf.get("portfolio_beta"),
            ticker_beta=_ticker_beta,
            fit_state=_bf.get("fit_state"),
        )

    # buy-check C5 (chunk A): the unpriced-holdings map the book was built with
    # (`fit_state["unpriced"]`), or None when beta_fit isn't wired / carries no map.
    _unpriced = None
    if isinstance(beta_fit, dict):
        _bf_fs = beta_fit.get("fit_state")
        if isinstance(_bf_fs, dict) and isinstance(_bf_fs.get("unpriced"), dict):
            _unpriced = _bf_fs["unpriced"]

    def _unpriced_decision(_sector, lane: str) -> "dict | None":
        """The C5 hold (sector_unpriced.decide) for a candidate in `_sector`, or
        None. An abstention: callers run it after every policy gate."""
        if not _unpriced:
            return None
        return sector_unpriced.decide(_sector, _unpriced, lane=lane)

    def _bundle_beta(_b):
        """A bundle's risk_metrics beta (the Watchlist's read), None when absent."""
        if not isinstance(_b, dict):
            return None
        _rm = _b.get("risk_metrics")
        return _rm.get("beta") if isinstance(_rm, dict) else None

    def _add_beta_decision(_r) -> "dict | None":
        """The G-06 decision for ONE held name's add (same held_data key lookup the
        entry check and the add sizing use)."""
        return _beta_decision(_bundle_beta((held_data or {}).get(str(_r["Ticker"]))))

    def _add_block_gate(_r) -> "str | None":
        """THE add-gate decision, in the order the bull loop applies it. Returns
        None (nothing blocks), "CARD" (a card in today's Brief or a sale today),
        the gate id that holds the add (G-20 WATCH, G-24 cooldown, G-16 sector
        cap, G-01 risk trim, G-04 single-name ceiling, G-09 drift trim, G-26
        danger pair, G-25 new cluster), "ENTRY" (the shared entry check:
        stale data / negative news / imminent earnings) -- checked after every
        existing gate so their buckets and ledger rows are unchanged -- or
        "G-06" (beta-gate C2, after ENTRY: high book beta AND high ticker beta),
        "CORR_UNMEASURED" (CorrYoung C3b, after G-06: the correlation couldn't
        be measured, either a thin G-26 / G-25 entry, which then does NOT bind
        as the gate, or a left-out ticker, Q2; a hold, no ledger row),
        "CORR_UNREAD" (entry-holds Batch A1, right after CORR_UNMEASURED: the caller
        built the correlation maps (`corr_gate_wired`) and a G-26 / G-25 map came back
        None, so the pauses never ran; a hold, no ledger row) or
        "BETA_UNKNOWN" (beta-gate C2: the portfolio beta couldn't be
        checked and the unread leg could bind; a hold, no ledger row) or
        "FIT_UNPRICED" (buy-check C5, last: a holding in this name's sector
        couldn't be priced, so the sector cap can't be trusted; a hold, no ledger
        row). Shared by the bull add loop (which records the bucket per gate) and
        adds_paused, so the two cannot diverge."""
        _t = str(_r["Ticker"])
        _tu = _t.upper()
        if _tu in _add_cards:
            return "CARD"
        if _tu in _watch_by_ticker:
            return "G-20"
        if _recently_added(_t, held_data):
            return "G-24"
        if str(_r.get("Sector", "")) in _breached_sectors:
            return "G-16"
        if _tu in _trim_set:
            return "G-01"
        if _gate_wt(_r) >= SINGLE_NAME_CEILING:
            return "G-04"
        if _tu in _drift_trim_set:
            return "G-09"
        if pair_add_blocks is not None and _tu in pair_add_blocks and not _is_thin(pair_add_blocks[_tu]):
            return "G-26"
        if cluster_add_blocks is not None and _tu in cluster_add_blocks and not _is_thin(cluster_add_blocks[_tu]):
            return "G-25"
        _ev = _entry_verdict(_r)
        if not _ev["eligible"]:
            # Buy-check C3b: an ENTRY hold made ONLY of data abstentions (an unconfirmed
            # earnings date) must not hide a measured G-06 breach: test it first so the
            # ledgered hold keeps its bucket and row. Any policy hold (stale, news,
            # imminent earnings, a crashed check) keeps "ENTRY" exactly as before.
            _ev_holds = _ev.get("holds")
            if (isinstance(_ev_holds, list) and _ev_holds
                    and all(isinstance(_h, dict)
                            and _h.get("check") in entry_eligibility._ABSTENTION_CHECKS
                            for _h in _ev_holds)):
                _bd0 = _add_beta_decision(_r)
                if _bd0 is not None and _bd0["state"] == beta_fit_gate.STATE_BLOCKED:
                    return "G-06"
            return "ENTRY"
        _bd = _add_beta_decision(_r)
        if _bd is not None and _bd["state"] == beta_fit_gate.STATE_BLOCKED:
            return "G-06"
        if _corr_unmeasured(_tu) is not None:
            return "CORR_UNMEASURED"
        if corr_add_unread.decide(pair_add_blocks, cluster_add_blocks, corr_gate_wired) is not None:
            return "CORR_UNREAD"
        if _bd is not None and _bd["state"] == beta_fit_gate.STATE_UNKNOWN:
            return "BETA_UNKNOWN"
        if _unpriced_decision(str(_r.get("Sector", "")), "add") is not None:
            return "FIT_UNPRICED"
        return None

    def _adds_paused_list() -> list[dict]:
        """OP-07 disclosure: on a non-bull day, held names that WOULD qualify
        for an add-to-winner (the shared `_add_entry_ok` rule) and that
        `_add_block_gate` does not hold. Ticker + composite only -- never a
        size."""
        out: list[dict] = []
        if port_df is None or port_df.empty:
            return out
        for _, _r in port_df.iterrows():
            if not _add_entry_ok(_r) or _add_block_gate(_r) is not None:
                continue
            out.append({"ticker": str(_r["Ticker"]), "composite_score": _f(_r.get("Score"), 0)})
        out.sort(key=lambda x: (-x["composite_score"], x["ticker"]))
        return out

    def _unevaluated_leads(evaluated: set) -> list[dict]:
        """Scanner names Grow Today did NOT evaluate today: momentum >=
        COMPOSITE_BUY, not held, not already flagged, and not in `evaluated`
        (the working set actually run through the gates). Ticker + momentum
        only -- they carry NO verdict and are never buy calls."""
        out: list[dict] = []
        if scanner_results is None or scanner_results.empty:
            return out
        _seen: set = set()
        for _, _r in scanner_results.iterrows():
            _t = str(_r["Ticker"])
            _tu = _t.upper()
            _m = _f(_r.get("Score"), 0)
            if (_m < COMPOSITE_BUY or _t in held_tickers or _t in _act_blocked
                    or _tu in evaluated or _tu in _seen):
                continue
            _seen.add(_tu)
            out.append({"ticker": _t, "momentum_score": _m})
        out.sort(key=lambda x: (-x["momentum_score"], x["ticker"]))
        return out

    # Beta-gate C3 (ScanCacheAnyAge): the saved scan sizes picks only when
    # scan_freshness says it is today's post-open scan. A non-dict reads as held.
    _scan_held = scan_state is not None and (
        not isinstance(scan_state, dict)
        or scan_state.get("state") != scan_freshness.STATE_FRESH
    )

    def _scan_hold_out() -> dict | None:
        """The `scan_hold` return value: None unless the scan is held; strings
        only, so the memoised / locked Brief stays JSON-safe."""
        if not _scan_held:
            return None
        _sd = scan_state if isinstance(scan_state, dict) else {}

        def _iso(v):
            return v.isoformat() if hasattr(v, "isoformat") else None

        return {
            "state":         _sd.get("state"),
            "why":           _sd.get("why"),
            "scanned_at_et": _iso(_sd.get("scanned_at_et")),
            "scan_session":  _iso(_sd.get("scan_session")),
            "next_session":  _iso(_sd.get("next_session")),
            "banner":        scan_freshness.hold_banner(_sd),
        }

    # Buy-check C4b: the market move couldn't be read (never a flat day), or the
    # read isn't today's session (pre-open / closed day, owner U2). An unread
    # market holds every entry BEFORE the bear branch (a bear tone can't be
    # trusted on a failed read); a not-today read lets the bear branch stand
    # (protection is the same on a last-session bear read) and holds otherwise.
    _entry_hold = tone_freshness.grow_entry_hold(market_context, today)

    def _entry_hold_return() -> dict:
        """The early return of a held day: the bear return's shape with every
        pick / add / ETF list empty, `entry_hold` carrying the strings, and
        `tone` left as the caller's (a failed read reads "flat", never a made-up
        reading). No gate-ledger rows can come from it (gate_ledger returns [])."""
        _unread = _entry_hold["check"] == tone_freshness.CHECK_UNREAD
        return {
            "tone":          tone,
            "sp500_pct":     None if _unread else sp500_pct,
            "tone_available": market_context.get("tone_available"),
            "entry_hold":    _entry_hold,
            "message":       None,
            "new_picks":                  [],
            "add_positions":              [],
            "risk_blocked_adds":          [],
            "concentration_blocked_adds": [],
            "sector_blocked_adds":        [],
            "card_blocked_adds":          [],
            "entry_held_adds":            [],
            "room_blocked_adds":          [],
            "sector_blocked_picks":       [],
            "sector_unknown_picks":       [],
            "macro_blocked_picks":        [],
            "composite_skipped":          [],
            "composite_unavailable":      [],
            "news_skipped":               [],
            "earnings_waiting":           [],
            "etf_screened_out":           [],
            "beta_blocked_picks":         [],
            "beta_unknown_picks":         [],
            "beta_blocked_adds":          [],
            "fit_unpriced_picks":         [],
            "earnings_unknown_picks":     [],
            "price_held_picks":           [],
            "deterioration_held_picks":   [],
            "deterioration_unread_picks": [],
            "scan_hold":                  _scan_hold_out(),
            "overflow_picks":             [],
            "flat_day_held":              [],
            "unevaluated_leads":          _unevaluated_leads(set()),
            "adds_paused":                _adds_paused_list(),
            "cluster_blocked_adds":       [],
            "cluster_gate_checked":       cluster_add_blocks is not None,
            "pair_blocked_adds":          [],
            "pair_gate_checked":          pair_add_blocks is not None,
            "corr_unchecked":             corr_unchecked,
            "risk_banner":                risk_banner,
            "macro_coverage_expired":     _expired_macro_series(today),
        }

    if _entry_hold is not None and _entry_hold["check"] == tone_freshness.CHECK_UNREAD:
        return _entry_hold_return()

    # On bear days — no new entries, return protection message
    if tone == "bear":
        # macro_coverage_expired is built AFTER all suppression decisions so it
        # is physically impossible for the gate to read it.  On the bear path,
        # new_picks == [] regardless of coverage, so the render condition
        # `macro_expired and new_picks` is provably False.
        _bear_expired = _expired_macro_series(today)
        # GrowTodayStaleToday (Grow Today leg): a read from an earlier session
        # (pre-open / weekend / holiday) says "in the last session (Wed Nov 25)",
        # never "today". No read time (legacy context) keeps "today".
        _bear_when = tone_freshness.session_phrase(
            {"as_of": market_context.get("tone_read_at")}) or "today"
        return {
            "tone":          "bear",
            "sp500_pct":     sp500_pct,
            "tone_available": market_context.get("tone_available"),
            "entry_hold":    None,
            "message":       (
                # ToneFlipCaptionWrongRule (owner 2026-12-28): the hold, no advice.
                f"S&P 500 {sp500_pct:+.2f}% {_bear_when}: new buys and adds are held."
            ),
            "new_picks":                  [],
            "add_positions":              [],
            "risk_blocked_adds":          [],
            "concentration_blocked_adds": [],
            "sector_blocked_adds":        [],
            # Chunk 7a: a bear day suppresses every add outright, so neither
            # the CARD nor the ENTRY bucket can have anything to record.
            "card_blocked_adds":          [],
            "entry_held_adds":            [],
            # G-31 (S-D): always a list, never omitted; a bear day has no adds.
            "room_blocked_adds":          [],
            "sector_blocked_picks":       [],
            "sector_unknown_picks":       [],
            "macro_blocked_picks":        [],
            "composite_skipped":          [],
            "composite_unavailable":      [],
            "news_skipped":               [],
            "earnings_waiting":           [],
            "etf_screened_out":           [],
            # Beta-gate C2: always present as lists; a bear day picks and adds nothing.
            "beta_blocked_picks":         [],
            "beta_unknown_picks":         [],
            "beta_blocked_adds":          [],
            # Buy-check C5: always present as a list; a bear day picks nothing.
            "fit_unpriced_picks":         [],
            # Buy-check C3b: always present as a list; a bear day picks nothing.
            "earnings_unknown_picks":     [],
            # XcheckGrowTodaySize C1: always present as a list; a bear day picks nothing.
            "price_held_picks":           [],
            # D1 C3: always present as lists; a bear day picks nothing.
            "deterioration_held_picks":   [],
            "deterioration_unread_picks": [],
            # Beta-gate C3: always present (None when not wired or fresh).
            "scan_hold":                  _scan_hold_out(),
            # Grow Today owns every buy (2026-10-15): on a bear day nothing is
            # picked, so nothing can be pacing-held or flat-day-held; the
            # scanner names are ALL unevaluated and the would-qualify adds are
            # disclosed as paused. Always present, never omitted.
            "overflow_picks":             [],
            "flat_day_held":              [],
            "unevaluated_leads":          _unevaluated_leads(set()),
            "adds_paused":                _adds_paused_list(),
            # G-25: always a list, never omitted, even on this early return —
            # a bear day suppresses every add-to-winner lane outright (the
            # loop below never runs), so there is nothing for the cluster
            # gate to have blocked.
            "cluster_blocked_adds":       [],
            "cluster_gate_checked":       cluster_add_blocks is not None,
            # G-26: same "always present, never omitted" posture as G-25
            # above — a bear day suppresses every add-to-winner lane outright
            # (the loop below never runs), so this function's own
            # pair_blocked_adds bucket is necessarily [].
            "pair_blocked_adds":          [],
            "pair_gate_checked":          pair_add_blocks is not None,
            # Disclosure-only follow-on — passthrough, unchanged, never read
            # in any decision above (the add loop never runs on a bear day
            # anyway, so there is nothing for this to have gated even if it
            # were read).
            "corr_unchecked":             corr_unchecked,
            "risk_banner":                risk_banner,
            # LATE construction: built after every suppression decision so the
            # gate above can never read this value.
            "macro_coverage_expired":     _bear_expired,
        }

    # U2: a read that isn't today's session (and isn't bear) holds ETF picks, adds
    # and the scan's picks until today's open.
    # Buy-check C4m: an unread macro calendar holds the whole day (it can't say
    # which sector). After the bear branch (the G-23 row stands) and before the
    # not-today hold, whose "returns after the open" it merges into one banner.
    if macro_unread:
        _entry_hold = macro_read.grow_hold(tone_hold=_entry_hold)
        return _entry_hold_return()

    # Buy-check C5 chunk B (SoldTodayLeak): an unreadable trade journal can't say which
    # names were sold today, so it holds the whole day (merging a not-today hold's
    # "returns after the open"). Order: tone_unread -> bear (G-23 row) -> macro_unread
    # -> trades_unread -> tone_not_today.
    if trades_unread:
        _entry_hold = journal_read.grow_hold(tone_hold=_entry_hold)
        return _entry_hold_return()

    # WatchlistHeldSetIgnoresBroker B-b: a held set that couldn't be built (the holdings or the
    # journal unread, or a holdings row with no readable ticker) can't say which names are already
    # held, so it holds the whole day too. Order: ... -> trades_unread -> held_unread -> tone_not_today.
    if held_unread:
        _entry_hold = broker_held.grow_hold(held_unread, tone_hold=_entry_hold)
        return _entry_hold_return()

    if _entry_hold is not None:
        return _entry_hold_return()

    # Score threshold: higher bar on flat days, standard on bull days
    min_score   = COMPOSITE_BUY if tone == "bull" else COMPOSITE_BUY_FLAT_DAY
    max_picks   = GROW_MAX_PICKS_BULL if tone == "bull" else GROW_MAX_PICKS_DEFAULT

    new_picks: list[dict] = []
    _confirmed_picks: list[dict] = []
    _unverified_picks: list[dict] = []
    macro_blocked_picks: list[dict] = []
    sector_blocked_picks: list[dict] = []   # new picks suppressed — sector over hard cap
    # D1 (sector_gate_spec.md, 2026-09-30) — FAIL CLOSED: a pick whose sector
    # couldn't be classified at all (not in TICKER_SECTORS and no usable row/
    # provider label) is held out of new_picks entirely, same posture as a
    # composite fetch failure. No gate_id — this is a data abstention, not a
    # ledgered policy gate, so it is never added to the gate_ledger key map.
    sector_unknown_picks: list[dict] = []
    composite_skipped:  list[dict] = []
    # Picks where the composite fetch FAILED (load_all raised / not in cache).
    # Distinct from composite_skipped (where composite loaded but < BUY).
    # Kept out of new_picks entirely so we never surface a half-validated
    # recommendation; the Brief renders an aggregate banner with a Refresh
    # button so the user can retry the data load.
    composite_unavailable: list[dict] = []
    # Picks whose RECONCILED verdict is "skip" (F-302) -- most often "❌ Skip
    # — Negative News". Held out of new_picks like composite_skipped.
    news_skipped: list[dict] = []
    # Picks whose reconciled verdict is "caution" -- earnings within
    # EARNINGS_IMMINENT_DAYS, "Wait for the post-print setup" (F-303). Held
    # out like news_skipped; they come back once the print has passed.
    earnings_waiting: list[dict] = []
    # Beta-gate C2: G-06 on new picks (ledgered) and the "couldn't check" hold
    # (no gate id, no ledger row).
    beta_blocked_picks: list[dict] = []
    beta_unknown_picks: list[dict] = []
    # Buy-check C5 (chunk A): a pick in the sector of a holding the frame left out
    # for want of a price (no gate id, no ledger row, never an ETF pick).
    fit_unpriced_picks: list[dict] = []
    # Buy-check C3b: a pick whose next earnings date couldn't be confirmed (no gate id,
    # no ledger row). Checked after the beta and unpriced holds, before sizing.
    earnings_unknown_picks: list[dict] = []
    # XcheckGrowTodaySize C1: a pick whose two price sources disagree, held where the slots fill
    # (see `_price_gate`). No gate id, no ledger row, no sizing, no _g32_pick_src entry.
    price_held_picks: list[dict] = []
    _price_held_t: set[str] = set()
    # D1 C3: the own-chart hold (G-42g), held where the slots fill (see `_chart_gate`). Two buckets,
    # because every consumer keys on the bucket: a firm hold (policy veto) and the abstention.
    deterioration_held_picks: list[dict] = []
    deterioration_unread_picks: list[dict] = []
    _chart_held_t: set[str] = set()

    # The price cross-check reads a day's picks only on a full evaluation: this point is past every
    # early return (held, bear, macro / trades unread, not-today), so a weekend, holiday, pre-open
    # or after-close visit never reaches the reader. Adds are read on a bull day only.
    if price_check_for is not None and tone == "bull":
        _price_adds_on["on"] = True

    def _price_gate(_p: dict, _kind: str) -> bool:
        """The price cross-check at a slot fill (XcheckGrowTodaySize C1). True = HELD: the pick
        is recorded in `price_held_picks` (the F-385 reason and clears_when, no size) and the
        caller skips it, so the next confirmed candidate fills the slot. An unchecked name stays
        a pick and carries `price_unchecked` (the "couldn't be checked" note); an agreeing name
        is untouched. No reader wired: False, nothing read. Never raises."""
        if price_check_for is None:
            return False
        _tk = _p["ticker"]
        try:
            _res = _price_dispute_hold.entry_result(
                price_check_for.state(_tk), ticker=_tk, grow_lane=False)
        except Exception:
            # an unreadable state is the "couldn't be checked" note, never a hold, never a pass
            _res = _price_dispute_hold.entry_result({}, ticker=_tk, grow_lane=False)
        if _res is None:
            return False
        if _res.get("check") != _price_dispute_hold.CHECK_PRICE_DISPUTE:
            _p["price_unchecked"] = _res
            return False
        if _tk not in _price_held_t:
            _price_held_t.add(_tk)
            price_held_picks.append({
                "ticker": _tk, "reason": _res["reason"], "clears_when": _res["clears_when"],
                "check": _price_dispute_hold.CHECK_PRICE_DISPUTE, "gate_id": None,
                "kind": _kind, "composite_score": _p.get("composite_score"),
            })
        _g32_pick_src.pop(str(_tk).upper(), None)
        return True

    def _chart_result(_p: dict):
        """`own_chart_hold.result_from` for one candidate (None = retired / not wired); an error is
        an abstention, never a pass. Never raises."""
        if chart_as_of is None:
            return None
        try:
            return own_chart_hold.result_from(
                _p.get("chart_read"), _p.get("price"), _p.get("asset_type"))
        except Exception:
            return own_chart_hold._unread_hold("error")

    def _chart_holds(_p: dict) -> bool:
        """The same decision as `_chart_gate`, recorded nowhere (the price prefetch skips a name
        the slot fill will hold, so a refill costs no extra per-name read)."""
        _res = _chart_result(_p)
        return _res is not None and _res.get("kind") != "passed"

    def _chart_gate(_p: dict, _kind: str, ledgered: bool = True) -> bool:
        """The own-chart hold at a slot fill (D1 C3, G-42g). True = HELD: the pick is recorded in
        `deterioration_held_picks` (a read of EXIT) or `deterioration_unread_picks` (the chart
        couldn't be read) and the caller skips it, so the next candidate fills the slot; it takes no
        sector slot, no pick slot, no size, and is no overflow name. A young listing or a clear
        read passes. `chart_as_of` None (not wired, or a trend-held day): False, nothing decided.
        An error is an abstention, never a pass. `ledgered` False (a name that never reached a
        slot: a pacing leftover) records the item with gate id None, so no G-42g row is written
        for it (it was not a would-be pick). Never raises."""
        _res = _chart_result(_p)
        if _res is None or _res.get("kind") == "passed":
            return False
        _tk = _p["ticker"]
        _firm = _res.get("check") == own_chart_hold.CHECK_HOLD
        if _tk not in _chart_held_t:
            _chart_held_t.add(_tk)
            (deterioration_held_picks if _firm else deterioration_unread_picks).append({
                "ticker": _tk, "kind": _kind, "check": _res.get("check"),
                "reason": _res.get("reason"), "clears_when": _res.get("clears_when"),
                "clear_price": _res.get("clear_price"),
                "composite_score": _p.get("composite_score"),
                "momentum_score": _p.get("score"), "price": _p.get("price"),
                "sector": _p.get("sector"),
                "gate_value": _res.get("gate_value"), "gate_threshold": _res.get("gate_threshold"),
                "counterfactual": True,
                # a fund's hold writes no ledger row (gate_suppressions has no asset_type column);
                # nor does an overflow name (not a would-be pick: the G-42g cell stays equal to the
                # `new_pick` population)
                "gate_id": ("G-42g" if (ledgered and _firm and _res.get("asset") != "etf")
                            else None),
            })
        _g32_pick_src.pop(str(_tk).upper(), None)
        return True

    # Build ONE candidate pool from two sources so the user sees a single
    # "New Positions to Initiate" list regardless of where a ticker came from:
    #   (a) curated scanner picks — qualify on momentum Score ≥ min_score
    #   (b) movers — qualify on today's 1-day gain (applied upstream in
    #       scan_movers); NOT momentum-gated, since a fresh breakout may not
    #       show in 1M/3M momentum yet.
    # Both then face the SAME gates below (act-today block, macro suppression,
    # cross-ref verdict, composite ≥ BUY, sector diversity) and compete for the
    # SAME max_picks cap. This is what stops the flat-day contradiction where
    # the main section said "no new entries" while a separate Movers section
    # listed four. Movers are a SOURCE of candidates, not a parallel pipeline.
    def _sector_bonus(sector: str) -> int:
        # Checks EVERY alias a leading ETF represents, not just its single
        # display "sector" name -- SECTOR_ETF has 3 keys sharing one ETF
        # (IGV: AI & Cloud / AI & Data / Enterprise Tech), so a candidate in
        # any of those SECTOR_UNIVERSE buckets must be reachable when that
        # ETF leads, not just the first-key-wins display name. "aliases"
        # falls back to ["sector"] for a market_context dict cached before
        # this field existed (e.g. across a redeploy boundary).
        return 5 if any(
            alias in str(sector)
            for ls in lead_secs
            for alias in (ls.get("aliases") or [ls.get("sector", "")])
        ) else 0

    # Curated pool — momentum-gated, ranked by momentum + sector bonus, then
    # truncated to a working set for sector-diversity selection.
    curated_rows: list[dict] = []
    # Beta-gate C3: a held scan (not today's post-open one) is not evaluated at
    # all, so curated_rows / mover_rows stay empty and every qualifying scan
    # name falls through to unevaluated_leads below.
    if (not _scan_held and scanner_results is not None
            and not scanner_results.empty):
        _curated = scanner_results[
            (scanner_results["Score"] >= min_score) &
            (~scanner_results["Ticker"].isin(held_tickers))
        ]
        for _, r in _curated.iterrows():
            d = dict(r)
            # RANKING-ONLY (2026-09-30): this reads the row's raw "Sector"
            # label straight from scanner_results, deliberately NOT the
            # gate_sector-resolved value computed later per-candidate below —
            # a sort-order nudge toward today's leading sector is a different,
            # lower-stakes concern than the hard sector-ceiling/macro gates,
            # which must use the curated/provider-resolved sector instead.
            d["_rank"]       = _f(d.get("Score", 0)) + _sector_bonus(d.get("Sector", ""))
            d["_is_mover"]   = False
            d["_day_change"] = None
            curated_rows.append(d)
    curated_rows.sort(key=lambda d: d.get("_rank", 0), reverse=True)
    curated_rows = curated_rows[: max_picks * GROW_CANDIDATE_OVERFETCH]

    # Mover pool — kept SEPARATE so it isn't truncated out by higher-ranked
    # curated names and isn't subject to the curated momentum bar or the
    # flat-day verdict gate. Ranked by composite (their quality signal).
    mover_rows: list[dict] = []
    _seen_ct = {str(d.get("Ticker", "")).upper() for d in curated_rows}
    for m in ([] if _scan_held else (movers or [])):
        mt = str(m.get("ticker", "")).upper()
        if not mt or mt in held_tickers or mt in _seen_ct:
            continue
        _sector = str(m.get("sector", ""))
        mover_rows.append({
            "Ticker":       mt,
            "Price":        _f(m.get("price")),
            "Sector":       _sector,
            "Trend":        str(m.get("trend", "")),
            "Signal":       str(m.get("scanner_signal", "")),
            "Score":        _f(m.get("score")),          # momentum (may be modest)
            "RSI":          _f(m.get("rsi", 50)),
            "1M Momentum":  _f(m.get("mom_1m", 0)),
            "3M Momentum":  _f(m.get("mom_3m", 0)),
            "_rank":        _f(m.get("composite_score")),
            "_is_mover":    True,
            "_day_change":  _f(m.get("day_change")),
        })
        _seen_ct.add(mt)
    mover_rows.sort(key=lambda d: d.get("_rank", 0), reverse=True)

    # Scanner names that never reached the gates below (flat day: momentum under
    # the flat-day bar or past the working-set truncation; bull day: only the
    # truncation). Listed by name with momentum only -- no verdict.
    unevaluated_leads = _unevaluated_leads(
        {str(d.get("Ticker", "")).upper() for d in curated_rows}
        | {str(d.get("Ticker", "")).upper() for d in mover_rows}
    )
    # Pacing-only leftovers: cleared EVERY check but lost to the pick cap, the
    # 1-per-sector rule or the mover cap. Unsized by construction.
    overflow_picks: list[dict] = []
    # G-32 C2 shadow inputs (measure-only): ticker -> (bundle, lane price, lane
    # stop) recorded where each lane sizes. Read only by the final shadow
    # attach below; never by a routing decision.
    _g32_pick_src: dict = {}
    _g32_add_src: dict = {}
    # Curated picks the flat-day check holds back (verdict not fully confirmed).
    flat_day_held: list[dict] = []

    _mover_picks: list[dict] = []

    if curated_rows or mover_rows:
        for row in curated_rows + mover_rows:
            ticker   = str(row["Ticker"])
            price    = _f(row.get("Price", 0))
            # Hoisted ahead of sector resolution (2026-09-30, Hole 2 fix) so
            # gate_sector can fall back to the REAL provider sector already
            # sitting in the composite bundle when the row's own "Sector" is
            # a placeholder (scanner.py tags every watchlist extra
            # "Watchlist" — display-only, never a real sector). The later
            # uses of _comp_data below are unchanged.
            _comp_data = (composites or {}).get(ticker, {})
            sector   = gate_sector(ticker, row_label=row.get("Sector", ""),
                                   provider_sector=_comp_data.get("sector"))
            trend    = str(row.get("Trend", ""))
            # Reuses _sector_bonus's own alias-aware match rather than
            # re-implementing the same first-key-wins-only check here --
            # this exact duplicated check (pre-fix) would otherwise have
            # kept disagreeing with the ranking bonus after the alias fix
            # above: a pick could get the +5 rank bonus but still render
            # without its "leading sector" badge, or vice versa.
            is_leader = bool(_sector_bonus(sector))
            is_mover  = bool(row.get("_is_mover"))
            day_change = row.get("_day_change")

            # Skip if Act Today already has an action on this ticker
            if ticker in _act_blocked:
                continue

            # Macro gate — hard-suppress if sector has an imminent HIGH-impact
            # macro event. Opening into a known binary catalyst is the
            # anti-pattern; surface the suppression so the user knows.
            _macro_dec = _macro_sector_gate.decide(sector, _macro_map)
            # "blocked" is decided on set membership: a blocked state with an
            # empty reason is still a hold (decide never returns an empty one).
            _macro_block = (_macro_dec["event_reason"]
                            if _macro_dec["state"] == "blocked" else None)
            # An unmatched sector label vs a non-empty block set can't be checked:
            # remembered here, abstained on at the D1 point below (after every
            # data-quality / composite gate, which still win).
            _macro_unknown = _macro_dec["state"] == "unknown"
            if _macro_block:
                macro_blocked_picks.append({
                    "ticker": ticker, "sector": sector,
                    "score":  _f(row.get("Score", 0)),
                    "reason": _macro_block,
                    "gate_id":        "G-07",
                    "counterfactual": True,
                    "gate_value":     None,
                    "gate_threshold": MACRO_IMMINENT_DAYS,
                    "price":          price,
                    "composite_score": _ledger_composite(composites, ticker),
                    "momentum_score":  _f(row.get("Score"), None),
                })
                continue

            # Sector concentration gate — same rationale as macro: don't open a
            # fresh position in a sector already over the hard cap.
            if sector in _breached_sectors:
                sector_blocked_picks.append({
                    "ticker": ticker, "sector": sector,
                    "score":  _f(row.get("Score", 0)),
                    "reason": f"{sector} sector already ≥ {SECTOR_CEILING:.0f}% hard cap",
                    "gate_id":        "G-16",
                    "counterfactual": True,
                    "gate_value":     _sector_wt_map.get(sector),
                    "gate_threshold": SECTOR_CEILING,
                    "price":          price,
                    "composite_score": _ledger_composite(composites, ticker),
                    "momentum_score":  _f(row.get("Score"), None),
                })
                continue

            xref = _cross_reference(ticker, row, port_df, news_items, held_data, today,
                                    earnings_lookup=earnings_lookup, composites=composites,
                                    is_mover=is_mover)

            # Hard conflicts are never recommended -- but they are no longer
            # dropped SILENTLY here (F-302 follow-up, 2026-10-14). A legacy
            # "conflicted" pick runs on through the data-quality and composite
            # gates below so it lands in the bucket that names its reason: a
            # Hold/Sell composite is a composite below the Buy bar
            # (composite_skipped), a stale/missing one is composite_unavailable,
            # and anything left is held out into news_skipped after the
            # reconciled-skip check. Since 2026-10-18 negative news (with or
            # without imminent earnings) is a reconciled skip at any momentum,
            # so that last branch is a defensive backstop. It can never reach
            # sizing or new_picks.
            _legacy_conflicted = xref["verdict"] == "conflicted"
            # Flat-day high-conviction suppression — CURATED ONLY. A composite-Buy
            # mover up 5%+ today is itself the "clearer direction" the flat-day
            # caution waits for, so movers are exempt from this gate (they still
            # face the composite gate, macro gate, act-today block below, and are
            # never reached on bear days due to the early return).
            _flat_hold_item = None
            if tone == "flat" and not is_mover and xref["verdict"] not in ("confirmed", "unverified"):
                # No longer silent (OP-07): name it, say why, and -- only where
                # the data supports it -- when it could clear. The earnings date
                # is derivable from xref["earn_days"]; every other verdict has
                # no single clearing event, so clears_when stays None.
                _fd_earn = xref.get("earn_days")
                _fd_comp = _ledger_composite(composites, ticker)
                _fd_earn_date = None
                _fd_clears = None
                # Only a name that would otherwise qualify (trusted composite at
                # the Buy bar) gets a clearing hint; earn_days == 0 still counts
                # as imminent, so the hold lifts the day AFTER the date.
                if (xref["verdict"] == "caution" and _fd_earn is not None
                        and _fd_comp is not None and _fd_comp >= COMPOSITE_BUY):
                    _fd_earn_date = (today + timedelta(days=_fd_earn)).isoformat()
                    _fd_clears = f"after earnings ({_fd_earn_date}), if it still qualifies"
                _fd_why = str(xref.get("verdict_label") or xref["verdict"])
                if xref["conflicts"]:
                    _fd_why += " — " + "; ".join(str(c) for c in xref["conflicts"])
                # The item is only STAGED here. It is committed to
                # flat_day_held after the data-quality and composite gates
                # below, so a name those gates would reject on ANY day (a sub-
                # Buy composite, or an unmeasured/stale one) lands in the
                # bucket that names its real reason instead of being blamed on
                # the flat market (2026-10-15: a 57 sat above a 62 in
                # "composite says no"). Only a name that would otherwise
                # qualify stays held by the flat-day check.
                _flat_hold_item = {
                    "ticker":          ticker,
                    "sector":          sector,
                    "momentum_score":  _f(row.get("Score", 0)),
                    "composite_score": _fd_comp,
                    "verdict":         xref["verdict"],
                    "reason":          _fd_why,
                    "clears_when":     _fd_clears,
                    "earnings_date":   _fd_earn_date,
                    "earn_days":       _fd_earn,
                }

            _base_thesis = _thesis(ticker, row, is_leader)
            # Movers lead with today's move (their entry trigger), then the
            # standard trend/momentum thesis.
            thesis = (
                f"Up {day_change:+.1f}% today — breakout outside your core universe. {_base_thesis}"
                if is_mover and day_change is not None else _base_thesis
            )

            # Validate conviction using full composite score when available.
            # Scanner score measures momentum only; composite includes fundamentals
            # and sentiment — a pick can score 100 on momentum but 63 composite.
            # _comp_data itself is hoisted above (before sector resolution).
            _composite_score = _f(_comp_data.get("total")) if _comp_data else None
            _composite_label = str((_comp_data.get("rec") or {}).get("label", "")) if _comp_data else ""

            # ETF/fund new-pick exclusion (ETF-support Phase 2, F-279 §11) —
            # belt-and-suspenders: an ETF must never become new-pick eligible
            # this phase ("existing holdings only, no new-pick eligibility"),
            # even if a future data change made fundamentals_available/
            # val_available accidentally True for it. Today those flags are
            # already False for every ETF (the fundamentals-metric-count gate
            # below already catches it), so this is redundant on purpose, not
            # the load-bearing guard — an explicit, deliberate invariant.
            if _comp_data.get("asset_type") == asset_type.ASSET_TYPE_ETF:
                composite_unavailable.append({
                    "ticker":         ticker,
                    "sector":         sector,
                    "momentum_score": _f(row.get("Score", 0)),
                })
                continue

            # Staleness gate: if the bundle was served from the Supabase cache
            # fallback (stale_as_of is not None), the composite could reflect data
            # up to BUNDLE_CACHE_MAX_AGE_DAYS (5) old. That is too stale to back
            # a new-position recommendation — a deteriorating ticker can appear
            # composite-healthy on 5-day-old fundamentals and then score Sell on a
            # fresh Analysis fetch minutes later (the INTC incident, 2026-07-14).
            if data_trust_hold(_comp_data) is not None:
                composite_unavailable.append({
                    "ticker":         ticker,
                    "sector":         sector,
                    "momentum_score": _f(row.get("Score", 0)),
                })
                continue

            # Fundamentals/Valuation gate: if the composite was computed on a
            # fabricated neutral-50 fundamental OR valuation leg (no real data
            # from any source), the verdict isn't trustworthy — hold it OUT of
            # new_picks exactly like a failed fetch. Otherwise the Brief can
            # surface a "new position to initiate" whose Analysis page
            # withholds its verdict (the PINS/HUBS mismatch, and — since
            # 2026-08-04 — the same class for Valuation's own availability flag).
            # Since 2026-10-15 the Technical pillar is held to the same bar
            # (t_available — too little price history reads a neutral-ish
            # technical leg too). All three legs are decided by the ONE shared
            # pillar_availability.verdict_basis (this is the stock new-pick
            # lane, so anything but "equity" is held out); "missing" names
            # which pillar(s) so the render can say why. Default True so legacy
            # bundles without any flag aren't gated.
            if _comp_data and verdict_basis(_comp_data) != "equity":
                composite_unavailable.append({
                    "ticker":         ticker,
                    "sector":         sector,
                    "momentum_score": _f(row.get("Score", 0)),
                    "missing":        unmeasured_pillars(_comp_data),
                })
                continue

            # Exclude picks where composite is known and below the Buy threshold.
            # Scanner score measures momentum only — composite (technical + fundamental
            # + sentiment) is the authoritative signal. A 100/100 momentum score with
            # a sub-COMPOSITE_BUY composite is not a high-conviction entry.
            #
            # Record the rejection so the Brief can render a visible "Filtered Out"
            # bucket — silent drops leave the user wondering why a hot momentum
            # ticker isn't being recommended. This is the TSLA case: Momentum 90
            # but composite 48.8 Hold.
            if _composite_score is not None and _composite_score < COMPOSITE_BUY:
                composite_skipped.append({
                    "ticker":          ticker,
                    "sector":          sector,
                    "momentum_score":  _f(row.get("Score", 0)),
                    "composite_score": _composite_score,
                    "composite_label": _composite_label or "Hold",
                    # Display-only: a mover was caught by today's breakout, not
                    # a momentum score, so the render must not say "Momentum".
                    "is_mover":        is_mover,
                    "day_change":      day_change,
                })
                continue

            # Composite fetch failed — pick is held out of new_picks entirely.
            # Surfacing a half-validated card next to high-conviction picks led to
            # user-visible contradictions (e.g. INTC presented as a new position
            # to initiate while Analysis page rated it Sell at 38.3). Per the
            # "decides, not informs" posture: if we can't validate, we don't
            # recommend. The Brief renders an aggregate "Pending Verification"
            # banner with a Refresh button so the user can retry the fetch.
            if _composite_score is None:
                composite_unavailable.append({
                    "ticker":         ticker,
                    "sector":         sector,
                    "momentum_score": _f(row.get("Score", 0)),
                })
                continue

            # Flat-day hold commits here: the name cleared the data-quality
            # and composite gates above; held by the flat-day verdict check.
            if _flat_hold_item is not None:
                flat_day_held.append(_flat_hold_item)
                continue

            # Sector-unknown gate (D1, sector_gate_spec.md, 2026-09-30) — FAIL
            # CLOSED. Deliberately placed AFTER every ETF/stale/fundamentals/
            # composite gate above (ordering invariant: those always win) and
            # BEFORE the conviction tier below, so a pick that already failed
            # on real data quality is attributed to THAT reason, never masked
            # by a sector abstention. A ticker that is neither in TICKER_
            # SECTORS nor carries a usable row/provider label means the
            # sector ceiling and macro-sector checks above could not run
            # against it at all — that is a reason to withhold the
            # recommendation, not a green light. No gate_id: a data
            # abstention, not a ledgered policy gate.
            if sector == UNCLASSIFIED_SECTOR or _macro_unknown:
                sector_unknown_picks.append({
                    "ticker":          ticker,
                    "sector":          sector,
                    "score":           _f(row.get("Score", 0)),
                    # "basis" lets the banner word each case truthfully: an
                    # "Other" name had neither check run; a macro_unknown name's
                    # sector ceiling DID run (macro-sector-gate plan C2).
                    "basis":           (_macro_sector_gate.BASIS_UNCLASSIFIED
                                        if sector == UNCLASSIFIED_SECTOR
                                        else _macro_sector_gate.BASIS_MACRO_UNKNOWN),
                    "reason":          ("Sector unknown — the sector ceiling and macro sector checks couldn't run"
                                        if sector == UNCLASSIFIED_SECTOR
                                        else _macro_dec["reason"]),
                    "price":           price,
                    "composite_score": _composite_score,
                    "momentum_score":  _f(row.get("Score"), None),
                })
                continue

            # Reconciled-skip hold-out (F-302, 2026-10-14). The legacy filter
            # above drops only xref["verdict"] == "conflicted", but the card
            # renders reconcile_signals()' verdict -- so a "❌ Skip — Negative
            # News" pick (legacy "mixed") used to reach New Positions WITH a
            # share size and get rec-logged as a new_pick, grading the Engine
            # Track Record on a call the card itself said to skip. The morning
            # email was already go-only (cron_runner), so it never listed them.
            # Placed after every data-quality gate so a pick that failed on
            # real data is still attributed to THAT reason. Held out into a
            # visible bucket, never silently dropped.
            _rv = xref.get("verdict_reconciled")
            if isinstance(_rv, dict) and _rv.get("verdict") == "skip":
                _rv_item = {
                    "ticker":          ticker,
                    "sector":          sector,
                    "momentum_score":  _f(row.get("Score", 0)),
                    "composite_score": _composite_score,
                    "label":           str(_rv.get("label") or "❌ Skip"),
                    "one_liner":       str(_rv.get("one_liner") or ""),
                    "is_mover":        is_mover,
                }
                # G-30 (chunk 7b / N-B2): only the negative-news skip is ledgered.
                # The "Signals Disagree" skip is a different gate and the
                # legacy-conflicted branch below stays unlabelled.
                if _rv_item["label"] == _NEGATIVE_NEWS_SKIP_LABEL:
                    _nav = _ticker_news_avg(news_items, ticker)
                    _rv_item.update({
                        "gate_id":        "G-30",
                        "counterfactual": True,
                        "gate_value":     _nav,
                        "gate_threshold": NEWS_SENTIMENT_NEGATIVE,
                        "price":          price,
                        "reason":         _rv_item["one_liner"],
                    })
                news_skipped.append(_rv_item)
                continue
            if _legacy_conflicted:
                news_skipped.append({
                    "ticker":          ticker,
                    "sector":          sector,
                    "momentum_score":  _f(row.get("Score", 0)),
                    "composite_score": _composite_score,
                    "label":           str(xref.get("verdict_label") or "❌ Conflicted"),
                    "one_liner":       "; ".join(str(c) for c in xref["conflicts"]),
                    "is_mover":        is_mover,
                })
                continue
            # Earnings-wait hold-out (F-303, owner decision 2026-10-14). The
            # card says "Wait for the post-print setup", so the app must not
            # list it as a New Position with a share size -- nor log it as a
            # new_pick for the Engine Track Record. The go-only emails already
            # left it out. After this check, every pick left is reconciled "go".
            if isinstance(_rv, dict) and _rv.get("verdict") == "caution":
                earnings_waiting.append({
                    "ticker":          ticker,
                    "sector":          sector,
                    "momentum_score":  _f(row.get("Score", 0)),
                    "composite_score": _composite_score,
                    "label":           str(_rv.get("label") or "⚠️ Caution"),
                    "one_liner":       str(_rv.get("one_liner") or ""),
                    "earn_days":       xref.get("earn_days"),
                    "is_mover":        is_mover,
                })
                continue

            # G-06 portfolio beta (beta-gate C2) -- checked AFTER every policy and
            # data-quality gate above so their buckets and ledger rows stay
            # byte-identical, and BEFORE sizing. blocked: ledgered; unknown: a hold
            # with no gate id. No sizing, no _g32_pick_src entry for either.
            _bd = _beta_decision(_bundle_beta(_comp_data))
            if _bd is not None and _bd["state"] != beta_fit_gate.STATE_PASS:
                _bd_txt = beta_fit_gate.hold_text(_bd, ticker, lane="pick")
                _bd_item = {
                    "ticker":          ticker,
                    "sector":          sector,
                    "score":           _f(row.get("Score", 0)),
                    "momentum_score":  _f(row.get("Score"), None),
                    "composite_score": _composite_score,
                    "is_mover":        is_mover,
                    "reason":          _bd_txt["reason"],
                    "clears_when":     _bd_txt["clears_when"],
                    "gate_id":         None,
                    "counterfactual":  True,
                    "gate_value":      None,
                    "gate_threshold":  None,
                    "price":           price,
                    "port_beta":       _bd["port_beta"],
                    "ticker_beta":     _bd["ticker_beta"],
                }
                if _bd["state"] == beta_fit_gate.STATE_BLOCKED:
                    _bd_item.update({
                        "gate_id":        "G-06",
                        "gate_value":     _bd["gate_value"],
                        "gate_threshold": _bd["gate_threshold"],
                    })
                    beta_blocked_picks.append(_bd_item)
                else:
                    _bd_item["kind"] = _bd["kind"]
                    beta_unknown_picks.append(_bd_item)
                continue

            # Buy-check C5 (chunk A): a holding in this pick's sector (or one whose
            # sector can't be named) couldn't be priced, so the sector weight the
            # G-16 check read is low. LAST of the policy gates (a real G-16 breach
            # above binds first with its ledger row; the beta hold above binds
            # first), before sizing. No gate id, no ledger row, no sizing, no
            # _g32_pick_src entry. An ETF pick never reaches this lane (it left the
            # stock lane at the ETF exclusion above).
            _up = _unpriced_decision(sector, "pick")
            if _up is not None:
                fit_unpriced_picks.append({
                    "ticker":          ticker,
                    "sector":          sector,
                    "score":           _f(row.get("Score", 0)),
                    "momentum_score":  _f(row.get("Score"), None),
                    "composite_score": _composite_score,
                    "is_mover":        is_mover,
                    "reason":          _up["reason"],
                    "clears_when":     _up["clears_when"],
                    "kind":            sector_unpriced.CHECK,
                    "unpriced":        list(_up["tickers"]),
                    "gate_id":         None,
                    "counterfactual":  True,
                    "gate_value":      None,
                    "gate_threshold":  None,
                    "price":           price,
                })
                continue

            # Buy-check C3b: the next earnings date couldn't be confirmed (the Yahoo date
            # on file has passed with no FMP confirmation, a read failed, or the data is
            # a saved copy), so a buy could land just before a report. AFTER the G-06
            # beta hold and the unpriced-sector hold (their buckets / ledger rows stay
            # byte-identical; an imminent KNOWN date was caught above as earnings_waiting)
            # and before sizing. No gate id, no ledger row, no sizing, no _g32_pick_src
            # entry. A bundle with no `earnings_resolved` stamp holds nothing.
            _eu = buy_check_state.earnings_unknown_hold(_comp_data, xref.get("earn_days"))
            if _eu is not None:
                earnings_unknown_picks.append({
                    "ticker":          ticker,
                    "sector":          sector,
                    "score":           _f(row.get("Score", 0)),
                    "momentum_score":  _f(row.get("Score"), None),
                    "composite_score": _composite_score,
                    "is_mover":        is_mover,
                    "reason":          _eu["reason"],
                    "clears_when":     _eu["clears_when"],
                    "kind":            buy_check_state.CHECK_EARNINGS_UNKNOWN,
                    "gate_id":         None,
                    "counterfactual":  True,
                    "gate_value":      None,
                    "gate_threshold":  None,
                    "price":           price,
                })
                continue

            # Conviction tier: drives the label shown on the card.
            # "high" requires the same bar as Strong Buy (no looser tier here —
            # previously a custom 68 magic number existed that called scores
            # 68-74 "high conviction" even though they don't clear COMPOSITE_
            # STRONG_BUY=75; that asymmetry contradicted scoring.py's label).
            if _composite_score is None:
                conviction = "unverified"
            elif _composite_score >= COMPOSITE_HIGH_CONVICTION:
                conviction = "high"
            elif _composite_score >= COMPOSITE_BUY:
                conviction = "moderate"
            else:
                conviction = "low"

            # Entry Timing (F-220 Phase 2) — momentum vs composite divergence at
            # the moment this pick fires. Diagnostic annotation only, never a
            # gate: the pick has already cleared every gate above (composite,
            # staleness, fundamentals, macro, sector, act-today) by this point.
            # Grow Today's own render (app.py) decides whether/how to caption it.
            _divergence = divergence_at_entry({
                "momentum_score": _f(row.get("Score", 0)), "composite_score": _composite_score,
            })

            # Sizing — computed here, after the composite gate, so _comp_data is
            # guaranteed non-empty. Uses the ATR stop from the bundle (same source
            # as the stop ladder shown on the Analysis page) and the ceiling-capped
            # position_sizing() that every other sizing surface uses.
            # Stop on the SAME price basis as the size. `_comp_data["stop"]` sits
            # ATR_STOP_MULT x ATR below the BUNDLE's last close, but `price` here is
            # the scanner row's quote — for movers (up 5%+ intraday) those diverge.
            # Above the stale stop that only over-states risk_per_share and
            # under-sizes (safe); BELOW it, risk_per_share goes negative and the
            # size vanished with no explanation on the primary buy surface. Deriving
            # the stop from the bundle's ATR against the live price keeps
            # risk_per_share exactly ATR_STOP_MULT x ATR and makes stop_pct honest.
            # Falls back to the bundle's own stop when ATR is unavailable.
            _pick_atr  = _f(_comp_data.get("atr"))
            # Fall back on the RESULT, not the input: a name whose ATR is >= half
            # its price yields a NON-POSITIVE derived stop, which would trip the
            # adapter's missing-input guard and render a BUY with no size and no
            # caption — the same silent shape this fix exists to remove.
            _atr_stop  = round(price - ATR_STOP_MULT * _pick_atr, 2) if _pick_atr > 0 else 0.0
            _pick_stop = _atr_stop if _atr_stop > 0 else _f(_comp_data.get("stop"))
            # Entry zone on the SAME live-price basis as the stop and the size.
            # The bundle's own entry_lo/hi are derived from its last close, so for
            # a mover the zone could sit entirely BELOW the current quote while the
            # card headline said BUY — and the emails' "only act if price is still
            # inside $X-$Y" guard would then contradict their own headline.
            _pick_lo, _pick_hi = (
                entry_zone(price, _pick_atr) if _pick_atr > 0
                else (_comp_data.get("entry_lo"), _comp_data.get("entry_hi"))
            )
            sizing = (
                _position_size_for_render(
                    portfolio_value, price, _pick_stop, _pick_lo, _pick_hi,
                    net_capital=net_capital,
                )
                if price > 0 and portfolio_value > 0 else {}
            )

            # Pre-purchase deterioration warning (2026-09-11 ON incident
            # follow-up) — warn-only, never suppresses or reorders the pick.
            # Describes the CANDIDATE STOCK's own chart, not a position (the
            # user doesn't own it yet), so this is a genuinely different,
            # correct use of the ~3-month fallback window than the age_days=0
            # bug fixed in exit_advisor._peak_window_bars above (a candidate
            # has no entry date at all, vs. that fix's known-age-zero case).
            # D1 C3 (R4): the ONE own-chart read (completed bars, no benchmark) every surface shares:
            # it is the chart line below AND what `_chart_gate` decides on, so a buy card never
            # carries an EXIT line beside a pick. Always read, whatever the trend state.
            _chart_read = own_chart_hold.stats_json(own_chart_hold.read(_comp_data.get("df"), today))
            _cand_det = own_chart_hold.candidate_flag(_chart_read, price)
            _cand_det_warning = exit_advisor.candidate_deterioration_caption(
                _cand_det, ticker, verdict_phrase="a buy",
            )

            _g32_pick_src[ticker.upper()] = (_comp_data, price, _pick_stop)
            pick = {
                "ticker":          ticker,
                "score":           _f(row.get("Score", 0)),    # momentum / scanner score
                "composite_score":      _composite_score,           # full composite, or None
                "composite_label":      _composite_label,
                "composite_fetched_at": _comp_data.get("fetched_at"),
                "conviction":           conviction,
                "sector":          sector,
                "price":           price,
                "trend":           trend,
                "scanner_signal":  str(row.get("Signal", "")),
                "is_leader":       is_leader,
                "is_mover":        is_mover,
                "day_change":      day_change,
                "thesis":          thesis,
                "sizing":          sizing,
                # The ATR the stop was built from (None when unreadable): the 11:30
                # lane logs the dip in ATRs from it (beta-gate C4, measurement only).
                "atr":             _pick_atr if _pick_atr > 0 else None,
                "xref":            xref,
                "divergence":      _divergence,
                "deterioration_warning": _cand_det_warning,
                "chart_read":      _chart_read,
            }
            if is_mover:
                _mover_picks.append(pick)
            elif xref["verdict"] == "confirmed":
                _confirmed_picks.append(pick)
            else:
                _unverified_picks.append(pick)

        # XcheckGrowTodaySize C1: ONE batch price read of the names the two selection loops below
        # would pick if nothing were disputed (the first max_picks by the sector rule, then the
        # first MOVER_MAX_PICKS movers). A refill after a dispute costs one per-name read in
        # `_price_gate`. Not wired (None): nothing is read.
        if price_check_for is not None:
            _pf_names: list[str] = []
            _pf_sectors: set[str] = set()
            for _pf in _confirmed_picks + _unverified_picks:
                _pfs = _pf.get("sector", "")
                if _pfs and _pfs in _pf_sectors:
                    continue
                if _chart_holds(_pf):       # D1 C3: held at its slot, so never read for its price
                    continue
                _pf_names.append(_pf["ticker"])
                if _pfs:
                    _pf_sectors.add(_pfs)
                if len(_pf_names) >= max_picks:
                    break
            _pf_movers = 0
            for _pf in _mover_picks:
                if _pf["ticker"] in _pf_names or _chart_holds(_pf):
                    continue
                _pf_names.append(_pf["ticker"])
                _pf_movers += 1
                if _pf_movers >= MOVER_MAX_PICKS:
                    break
            try:
                price_check_for.prefetch(_pf_names)
            except Exception:
                pass

        # Curated selection: confirmed before unverified, 1-per-sector so all
        # slots don't land in the same sector, capped at max_picks. A name whose two price
        # sources disagree is held HERE (`_price_gate`): it takes no sector slot and no pick
        # slot, so the next confirmed candidate fills it.
        _seen_sectors: set[str] = set()
        for _pick in _confirmed_picks + _unverified_picks:
            _ps = _pick.get("sector", "")
            if _ps and _ps in _seen_sectors:
                continue
            # D1 C3: the own-chart hold binds before the price abstention (a name both EXIT and
            # disputed lands in the chart bucket only)
            if _chart_gate(_pick, "pick"):
                continue
            if _price_gate(_pick, "pick"):
                continue
            new_picks.append(_pick)
            if _ps:
                _seen_sectors.add(_ps)
            if len(new_picks) >= max_picks:
                break

        # Mover selection: OWN allowance (MOVER_MAX_PICKS), independent of the
        # curated cap. No sector-diversity constraint — multiple breakouts in
        # one sector is itself a signal (a sector-wide move), and forcing
        # 1-per-sector would hide most of them (the HUBS/ESTC/ADBE/INTU case,
        # all Technology). Ranked by composite (already sorted). Deduped
        # against anything already chosen.
        _already = {p["ticker"] for p in new_picks}
        _movers_added = 0
        for _pick in _mover_picks:
            if _pick["ticker"] in _already:
                continue
            if _chart_gate(_pick, "mover"):
                continue
            if _price_gate(_pick, "mover"):
                continue
            new_picks.append(_pick)
            _movers_added += 1
            if _movers_added >= MOVER_MAX_PICKS:
                break

        # Pacing leftovers (stocks only; the ETF lane has its own cap). Built
        # AFTER both selections from picks that cleared every gate, so they are
        # disjoint from new_picks and from every held-out bucket by
        # construction. SIZING IS DELIBERATELY NOT COPIED -- "not a second buy
        # list". Reason code: sector_slot when an already-chosen pick holds the
        # candidate's sector, else pick_cap; mover_cap for breakouts past
        # MOVER_MAX_PICKS.
        _picked_t = {p["ticker"] for p in new_picks}

        def _overflow_item(_p: dict, _why: str) -> dict:
            return {
                "ticker":          _p["ticker"],
                "sector":          _p.get("sector"),
                "composite_score": _p.get("composite_score"),
                "momentum_score":  _p.get("score"),
                "price":           _p.get("price"),
                "reason":          _why,
                "verdict":         _p["xref"].get("verdict"),
                "is_mover":        bool(_p.get("is_mover")),
            }

        # XcheckGrowTodaySize C1: a price-held name is never a pacing leftover (it was held, not
        # out-paced); `price_held_picks` states it. D1 C3: nor is an own-chart-held name
        # (`deterioration_held_picks` / `deterioration_unread_picks` state it).
        for _pick in _confirmed_picks + _unverified_picks:
            if (_pick["ticker"] in _picked_t or _pick["ticker"] in _price_held_t
                    or _pick["ticker"] in _chart_held_t):
                continue
            # D1 C3: a leftover that never reached a slot is decided by the same read; a held one
            # is listed in the chart buckets (no gate id, no ledger row), never as "also cleared"
            if _chart_gate(_pick, "overflow", ledgered=False):
                continue
            _ps = _pick.get("sector", "")
            overflow_picks.append(_overflow_item(
                _pick, "sector_slot" if (_ps and _ps in _seen_sectors) else "pick_cap"))
        for _pick in _mover_picks:
            if (_pick["ticker"] in _picked_t or _pick["ticker"] in _price_held_t
                    or _pick["ticker"] in _chart_held_t):
                continue
            if _chart_gate(_pick, "overflow_mover", ledgered=False):
                continue
            overflow_picks.append(_overflow_item(_pick, "mover_cap"))

        # Personalized Discovery — flag which of TODAY's already-gated new_picks
        # resemble the user's own REALIZED winning entries. new_picks ONLY (not
        # add_positions below — an add-to-winner is a call already made once,
        # not a fresh entry decision). None-safe: score_candidate_match() returns
        # an empty match when winner_profile is None (not enough history yet).
        for _pick in new_picks:
            _pick["personalized_match"] = score_candidate_match(
                _pick.get("composite_score"), _pick.get("score"),
                _pick.get("sector"), winner_profile,
            )

    # ── ETF new-pick candidates (ETF-support Phase 2b) ────────────────────────
    # Deliberately OUTSIDE the `if curated_rows or mover_rows:` wrapper above —
    # a day with zero stock candidates must not silently skip the ETF pool too.
    # A SEPARATE pool from curated_rows/mover_rows: never truncated by, or
    # subject to, the equity fundamentals/staleness/composite gates those two
    # pools go through above (an ETF has no fundamentals leg at all — see
    # etf_scoring.py) — it has its own gate (etf_newpick_eligible) and its own
    # allowance (ETF_MAX_PICKS), decided entirely in docs/plans/
    # etf-multi-asset-support.md's "Phase 2b" section. A clean no-op when
    # `etf_candidates` is falsy (None/[]): etf_screened_out stays [] and
    # new_picks is untouched, so every pre-Phase-2b caller is byte-identical.
    etf_screened_out: list[dict] = []
    # EtfBuyBarSplit C4 (G-41): the up-day SHADOW count. None = the ETF lane did not run (the key
    # is then ABSENT from the returned dict, so a ledger writer can tell "lane didn't run" from
    # "ran, nothing held back"); a list once it ran. Never read by any decision below.
    etf_up_day_shadow: "list[dict] | None" = None
    if etf_candidates:
        etf_up_day_shadow = []
        _etf_eligible: list[dict] = []
        # Case-insensitive on BOTH sides -- _act_blocked/sold_today are
        # expected to already be uppercase from their real producers
        # (decision_bucket.all_flagged_tickers / build_daily_briefing's own
        # `.upper()` construction of _sold_today), but a defensive uppercase
        # here means a stray lowercase entry on either side can never slip a
        # just-sold/already-flagged ticker past this check.
        _act_blocked_upper = {str(x).upper() for x in _act_blocked}
        # Sold-today-then-sibling-reopens guard: resolve_etf_candidates() only
        # sees the CURRENT holdings set (computed by the caller before today's
        # actions), so a group member sold/acted-on today already drops out of
        # "held" there -- meaning its untouched siblings would sail through as
        # normal candidates rather than D-G held_group screen-outs, even
        # though the position just closed today (the exact same-day
        # wash-sale-adjacent pattern `sold_today` exists to prevent
        # elsewhere). Build a group -> acted-ticker map from THIS pool so the
        # loop below can screen out the rest of a group the instant any
        # member is act-blocked, without re-deriving group membership.
        _etf_act_blocked_group_ticker: dict = {}
        for _ec0 in etf_candidates:
            _t0 = str(_ec0.get("ticker", "")).strip().upper()
            if not _t0 or _t0 not in _act_blocked_upper or _ec0.get("kind") == "held_group":
                continue
            _g0 = _ec0.get("group")
            if _g0 and _g0 not in _etf_act_blocked_group_ticker:
                _etf_act_blocked_group_ticker[_g0] = _t0
        for _ec in etf_candidates:
            _et = str(_ec.get("ticker", "")).strip().upper()
            if not _et:
                continue

            # [D-G] Already-held-group screen-out — emitted directly by the
            # caller's resolve_etf_candidates(); no further checks apply.
            if _ec.get("kind") == "held_group":
                etf_screened_out.append({
                    "ticker": _et,
                    "group":  _ec.get("group"),
                    "kind":   "held_group",
                    "reason": _ec.get("reason", ""),
                })
                continue

            # Same Act-Today cross-reference block every stock candidate
            # already respects — silent skip, matching the stock path.
            if _et in _act_blocked_upper:
                continue

            # Sold-today sibling screen-out (see map build above) — a
            # not-yet-blocked ticker whose group sibling WAS acted on today.
            _etf_act_group = _ec.get("group")
            if _etf_act_group in _etf_act_blocked_group_ticker:
                etf_screened_out.append({
                    "ticker": _et,
                    "group":  _etf_act_group,
                    "kind":   "held_group",
                    "reason": (
                        f"{_etf_act_blocked_group_ticker[_etf_act_group]} was acted on "
                        f"today (same {_etf_act_group} exposure)"
                    ),
                })
                continue

            _ebundle = _ec.get("bundle")
            # G-41 shadow (EtfBuyBarSplit C4): on a non-bull day (only flat reaches here) count the
            # fund that cleared every other fund leg and was held back ONLY by the up-day rule.
            # Measure-only: it never touches new_picks / etf_screened_out, and a failure here
            # skips the shadow item, never the live lane.
            if tone != "bull":
                try:
                    _sh_ok, _sh_why = etf_candidates_mod.etf_newpick_eligible(_ebundle, "bull")
                    if _sh_ok and not etf_candidates_mod.etf_macro_block_reason(
                            _macro_blocked_sectors, _macro_block_reasons):
                        etf_up_day_shadow.append({
                            "ticker":          _et,
                            "group":           _ec.get("group"),
                            "gate_id":         "G-41",
                            "composite_score": _ebundle.get("etf_total"),
                            "price":           _f(_ebundle.get("current_price")),
                            "gate_value":      sp500_pct,
                            "gate_threshold":  MARKET_TONE_BULL_PCT,
                            "counterfactual":  True,
                            "reason":          "only the up-day rule held it",
                        })
                except Exception:
                    pass
            _eligible, _why = etf_candidates_mod.etf_newpick_eligible(_ebundle, tone)
            if not _eligible:
                # Suppress the trivial "bull days only" noise on every
                # flat/down day — on those tones EVERY candidate fails check
                # 8 of etf_newpick_eligible trivially, which would spam a
                # useless reason into the UI daily. Other reasons (macro/AUM/
                # composite/staleness) still surface, but only on a bull day
                # (the only tone this feature ever actually fires in).
                if tone == "bull" and _why != etf_candidates_mod.REASON_BULL_DAYS_ONLY:
                    etf_screened_out.append({
                        "ticker": _et,
                        "group":  _ec.get("group"),
                        "kind":   "ineligible",
                        "reason": _why,
                    })
                continue

            # [D-M] Macro gate — decided on SET MEMBERSHIP, never on whether
            # the reason text is truthy (fails CLOSED, unlike the stock
            # path's own `if _macro_block:` check above).
            _macro_reason = etf_candidates_mod.etf_macro_block_reason(
                _macro_blocked_sectors, _macro_block_reasons,
            )
            if _macro_reason:
                # Deliberately NOT added to macro_blocked_picks (gate_ledger's
                # G-07 lane): an ETF's own alpha is ~0 by construction against
                # itself and would corrupt that gate's evaluable-verdict math.
                etf_screened_out.append({
                    "ticker": _et,
                    "group":  _ec.get("group"),
                    "kind":   "macro",
                    "reason": _macro_reason,
                })
                continue

            # TRAP B: never let the cross-reference step read the bundle's
            # own `rec`/`total` directly — for an ETF bundle those are the
            # FABRICATED equity composite (same bug class Phase 2 already
            # fixed elsewhere), not the real `etf_rec`/`etf_total`. Build a
            # small local SHADOW dict and pass THAT instead; the original
            # bundle dict is never mutated (Phase 2's established
            # anti-mutation design — tests pin this with a deep-copy
            # comparison).
            _etf_total = _ebundle.get("etf_total")
            # Explicit is-None check (not `... or {}`) -- etf_newpick_eligible
            # already confirmed etf_total is a real finite value above, and
            # bundle_loader only ever produces a None etf_rec when etf_total
            # is itself None, so this is a defensive fallback, not a real
            # sentinel collapse; written this way anyway to read unambiguously
            # and stay clear of the OFFLINE_SENTINEL_COLLAPSE antipattern shape.
            _etf_rec = _ebundle.get("etf_rec")
            if _etf_rec is None:
                _etf_rec = {}
            # The synthetic scanner_row's "Score" feeds reconcile_signals()'s
            # own `momentum_score` parameter, which — unlike the visible
            # "Momentum" line (omitted via scanner_row_is_synthetic=True) —
            # is NOT gated on momentum_available: it still drives the Signals
            # Disagree branch. Using the real etf_total (already confirmed
            # >= COMPOSITE_STRONG_BUY by etf_newpick_eligible above) rather
            # than a literal 0 keeps that branch live without fabricating a
            # visible momentum reading. The negative-news skip no longer
            # depends on momentum_score at all, so it still vetoes this pick
            # on a bad-news day either way.
            _shadow_composites = {_et: {"rec": _etf_rec, "total": _etf_total}}
            _etf_xref = _cross_reference(
                _et, {"Ticker": _et, "Score": _f(_etf_total, 0), "Signal": ""}, port_df, news_items,
                held_data, today, earnings_lookup=earnings_lookup,
                composites=_shadow_composites, is_mover=False,
                scanner_row_is_synthetic=True,
            )
            # Defensive backstop only — should never fire given etf_total
            # already cleared COMPOSITE_STRONG_BUY in etf_newpick_eligible,
            # but left in rather than removed per the stock path's own
            # precedent for this exact check.
            if _etf_xref["verdict"] == "conflicted":
                continue

            # F-302 — same reconciled-skip hold-out as the stock lane, so
            # negative news vetoes an ETF pick; without this the card read
            # "Skip" while the pick was still sized into new_picks. Routed into this lane's own
            # visible screen-out bucket, like its macro/AUM/held-group reasons.
            _etf_rv = _etf_xref.get("verdict_reconciled")
            if isinstance(_etf_rv, dict) and _etf_rv.get("verdict") == "skip":
                etf_screened_out.append({
                    "ticker": _et,
                    "group":  _ec.get("group"),
                    "kind":   "skip_verdict",
                    # Label only: this lane calls reconcile_signals with
                    # momentum_available=False, whose one-liner is add-to-
                    # winner wording ("Hold off adding") -- wrong for a
                    # not-held ETF.
                    "reason": str(_etf_rv.get("label") or "❌ Skip"),
                })
                continue
            # F-303 -- same earnings-wait hold-out as the stock lane.
            if isinstance(_etf_rv, dict) and _etf_rv.get("verdict") == "caution":
                etf_screened_out.append({
                    "ticker": _et,
                    "group":  _ec.get("group"),
                    "kind":   "earnings_wait",
                    "reason": str(_etf_rv.get("label") or "⚠️ Caution"),
                })
                continue
            # G-06 portfolio beta on the ETF lane (beta-gate C2, U2): after every
            # existing screen-out. No ledger row for either outcome (ETF-lane
            # precedent: an ETF's own alpha against itself would corrupt the math).
            _etf_bd = _beta_decision(_bundle_beta(_ebundle))
            if _etf_bd is not None and _etf_bd["state"] != beta_fit_gate.STATE_PASS:
                _etf_bd_txt = beta_fit_gate.hold_text(_etf_bd, _et, lane="etf")
                etf_screened_out.append({
                    "ticker": _et,
                    "group":  _ec.get("group"),
                    "kind":   ("beta" if _etf_bd["state"] == beta_fit_gate.STATE_BLOCKED
                               else "beta_unknown"),
                    "reason": _etf_bd_txt["reason"],
                })
                continue

            # reconcile_signals()'s own momentum_available=False "go" wording
            # ("...there is no separate scanner momentum reading for a
            # position you already hold") is correct for the add-to-winner
            # path it was written for, but wrong here: this is a NOT-HELD new
            # ETF pick, not an add to an existing position. Overwrite with
            # ETF-appropriate wording for the branch this pool actually
            # reaches in practice (composite already cleared Strong Buy, no
            # earnings concept for a fund, so "go" is the realistic outcome
            # unless negative news or an imminent macro event intervenes —
            # both already screened above or still correctly worded by
            # reconcile_signals itself for the "skip"/"caution" tiers).
            _etf_reconciled = _etf_xref.get("verdict_reconciled")
            if isinstance(_etf_reconciled, dict) and _etf_reconciled.get("verdict") == "go":
                _etf_reconciled["one_liner"] = (
                    f"ETF composite {_f(_etf_total, 0):.0f} ({_etf_rec.get('label', '')}) "
                    "cleared the Strong Buy bar — "
                    f"{_etf_rec.get('rationale') or 'technical + cost checks confirm this entry'}."
                )

            # Sizing — same ATR-stop/entry-zone/_position_size_for_render
            # sequence the stock new-pick path uses above (price derived from
            # the SAME bundle as atr/stop here, since an ETF candidate has no
            # separate live scanner-row quote to diverge from — but the same
            # ATR-derivation-with-fallback shape is kept for consistency and
            # so an ATR-unavailable ETF still degrades to the bundle's own
            # last-close stop/entry-zone rather than silently sizing nothing).
            _etf_price = _f(_ebundle.get("current_price"))
            _etf_atr   = _f(_ebundle.get("atr"))
            _etf_atr_stop = (
                round(_etf_price - ATR_STOP_MULT * _etf_atr, 2) if _etf_atr > 0 else 0.0
            )
            _etf_stop = _etf_atr_stop if _etf_atr_stop > 0 else _f(_ebundle.get("stop"))
            _etf_lo, _etf_hi = (
                entry_zone(_etf_price, _etf_atr) if _etf_atr > 0
                else (_ebundle.get("entry_lo"), _ebundle.get("entry_hi"))
            )
            _etf_sizing = (
                _position_size_for_render(
                    portfolio_value, _etf_price, _etf_stop, _etf_lo, _etf_hi,
                    net_capital=net_capital,
                )
                if _etf_price > 0 and portfolio_value > 0 else {}
            )
            # D1 C3 (R4): the same one read as the stock lane (see `_chart_read` above).
            _etf_chart_read = own_chart_hold.stats_json(own_chart_hold.read(_ebundle.get("df"), today))
            _etf_det = own_chart_hold.candidate_flag(_etf_chart_read, _etf_price)
            _etf_det_warning = exit_advisor.candidate_deterioration_caption(
                _etf_det, _et, verdict_phrase="a buy",
            )
            _g32_pick_src.setdefault(str(_et).upper(), (_ebundle, _etf_price, _etf_stop))
            _etf_label = str(_etf_rec.get("label", ""))
            # Derived, not hardcoded -- etf_newpick_eligible's own bar is
            # COMPOSITE_STRONG_BUY, which today equals COMPOSITE_HIGH_
            # CONVICTION, so this is always "high" in practice, but deriving
            # it from the real constant (same comparison the stock path uses
            # just above) prevents silent drift if either threshold ever
            # moves independently of the other.
            _etf_conviction = "high" if _f(_etf_total, 0) >= COMPOSITE_HIGH_CONVICTION else "moderate"
            _etf_eligible.append({
                "ticker":               _et,
                # No independent momentum/scanner score exists for a
                # registry-sourced ETF candidate -- None (not 0.0) so a
                # renderer can tell "no momentum reading" from "scored a
                # literal zero" and skip the Momentum badge rather than
                # printing a fabricated "Momentum 0/100".
                "score":                None,
                "composite_score":      _etf_total,
                "composite_label":      _etf_label,
                "composite_fetched_at": _ebundle.get("fetched_at"),
                "conviction":           _etf_conviction,
                "sector":               UNCLASSIFIED_SECTOR,   # truthfully — never a fabricated sector
                "price":                _etf_price,
                "trend":                "",
                "scanner_signal":       "",
                "is_leader":            False,
                "is_mover":             False,
                "day_change":           None,
                "thesis": (
                    f"ETF composite {_etf_total:.1f} ({_etf_label}) — "
                    f"{_etf_rec.get('rationale', '')}"
                ),
                "sizing":               _etf_sizing,
                "atr":                  _etf_atr if _etf_atr > 0 else None,   # beta-gate C4: logged only
                "xref":                 _etf_xref,
                "divergence":           None,   # momentum/composite divergence concept doesn't apply here
                "deterioration_warning": _etf_det_warning,
                "chart_read":           _etf_chart_read,
                "asset_type":           asset_type.ASSET_TYPE_ETF,
                "etf_group":            _ec.get("group"),
                # An ETF has no "winner profile" match concept (the profile is
                # built from realized STOCK entries) — None/None/UNCLASSIFIED_
                # SECTOR makes score_candidate_match() a guaranteed no-op
                # (every comparison branch requires a non-None value or a
                # real, non-UNCLASSIFIED sector) rather than reusing this
                # pick's own real composite/momentum, which could coincidentally
                # land inside a profile band and imply a match that has no
                # actual conceptual basis.
                "personalized_match": score_candidate_match(None, None, UNCLASSIFIED_SECTOR, winner_profile),
            })

        # Deterministic tie-break — highest composite first, ticker
        # alphabetical on exact ties (VOO/IVV routinely score identically).
        _etf_eligible.sort(key=lambda d: (-_f(d.get("composite_score"), 0), d["ticker"]))
        _etf_already = {p["ticker"] for p in new_picks}
        _etf_picks_made = 0
        # XcheckGrowTodaySize C1: ONE batch price read of the ETF pick(s) the loop would take if
        # nothing were disputed (the stock names were read above); a refill is one per-name read.
        if price_check_for is not None:
            _pf_etf = [_e["ticker"] for _e in _etf_eligible
                       if _e["ticker"] not in _etf_already
                       and not _chart_holds(_e)][:ETF_MAX_PICKS]
            try:
                price_check_for.prefetch(_pf_etf)
            except Exception:
                pass
        for _ep in _etf_eligible:
            if _ep["ticker"] in _etf_already:
                continue
            if _etf_picks_made >= ETF_MAX_PICKS:
                break
            if _chart_gate(_ep, "etf"):
                continue
            if _price_gate(_ep, "etf"):
                continue
            new_picks.append(_ep)
            _etf_already.add(_ep["ticker"])
            _etf_picks_made += 1

    # Add-to-winner: held Strong Buy, Score ≥ COMPOSITE_BUY (65), Gap ≥ 8%
    # — only on bull days. Composite bar aligned with new-pick threshold
    # (was 68; raised the bar on adds and lowered the bar on new picks created
    # an asymmetric system where it was easier to start a position than to add
    # to one you'd already vetted — backwards from "press your winners.")
    add_positions:     list[dict] = []
    risk_blocked_adds: list[dict] = []
    concentration_blocked_adds: list[dict] = []
    sector_blocked_adds: list[dict] = []   # adds suppressed — sector over hard cap
    cooldown_adds:     list[dict] = []     # adds suppressed — recently added (post-act cooldown)
    deterioration_blocked_adds: list[dict] = []  # adds suppressed — active early-deterioration WATCH
    cluster_blocked_adds: list[dict] = []  # adds suppressed — new correlation cluster (G-25)
    pair_blocked_adds: list[dict] = []  # adds suppressed — standing danger-tier correlated pair (G-26)
    card_blocked_adds: list[dict] = []  # adds paused by a Brief card / sale today (chunk 7a, no ledger row)
    entry_held_adds:   list[dict] = []  # adds held by the shared entry check (stale / news / earnings)
    room_blocked_adds: list[dict] = []  # adds with no room left under the whole-position caps (G-31, S-D)
    beta_blocked_adds: list[dict] = []  # adds held by G-06 portfolio beta (beta-gate C2)

    def _review_news_note(_t: str):
        """Note for an add card whose ticker has a Review news WATCH (which no
        longer pauses the add). None when there is no such card."""
        _c = _review_news_watch.get(_t.upper())
        if _c is None:
            return None
        _nc = entry_eligibility.news_ctx_from_items(
            [n for n in (news_items or []) if str(n.get("ticker", "")).upper() == _t.upper()])
        return {
            "headline":       _c.get("headline"),
            "n_negative":     _c.get("news_n_negative"),
            "window_label":   _c.get("news_window_label"),
            "news_headline":  _c.get("news_headline"),
            "worst_compound": _c.get("news_compound"),
            "news_avg":       None if _nc is None else _nc["compound"],
            "news_n":         None if _nc is None else _nc["n"],
        }
    # Deterioration WATCH — SUPPRESS add-to-winner (see docstring; changed
    # 2026-07-21 from annotate-only). `_watch_by_ticker` is built above, ahead
    # of the bear early return, because adds_paused reads it too.
    # Pre-populate deterioration_blocked_adds for ALL held WATCH names on every
    # non-bear day (bear returns above this point and carries no such key).
    # In bull mode the inner loop below also catches them (and continues past add);
    # on a flat day the inner loop is skipped, so this pre-pass is what still
    # writes the flat-day G-20 ledger rows (counterfactual=False) and feeds
    # the app.py dedup. (Before 2026-10-15 it also kept WATCH names out of the
    # retired scanner buy-candidates lane -- the FSLR Protect-mode repro, 2026-07-23.)
    if port_df is not None:
        for _, _wr in port_df.iterrows():
            _wt = str(_wr["Ticker"]).upper()
            _dw_pre = _watch_by_ticker.get(_wt)
            if _dw_pre and not any(x["ticker"].upper() == _wt for x in deterioration_blocked_adds):
                deterioration_blocked_adds.append({
                    "ticker":  str(_wr["Ticker"]),
                    "score":   _f(_wr.get("Score"), 0),
                    "pnl_pct": _f(_wr.get("P&L (%)")),
                    "gap":     _f(_wr.get("Gap to Stop (%)"), 0),
                    "reason":  (
                        f"Down {_dw_pre['dd_from_peak_pct']:.1f}% from its "
                        f"${_dw_pre['peak']:.2f} peak, below SMA{_dw_pre['trend_ma']} — "
                        "early deterioration Watch. Don't add to a weakening name."
                    ),
                    "gate_id":        "G-20",
                    "counterfactual": False,
                    "gate_value":     _dw_pre["dd_from_peak_pct"],
                    "gate_threshold": None,
                    "price":          _f(_wr.get("Price"), None),
                    "composite_score": _f(_wr.get("Score"), None),
                    "momentum_score":  None,
                })
    # XcheckGrowTodaySize C2 (C1 review): the bull-day adds that reach the shared entry check are
    # read in ONE batch, so a clear bull day costs one call for every add instead of one per add.
    # The names are the held rows that clear the add rule (`_add_entry_ok`); a name an earlier gate
    # holds is read too (one batch, no extra call) and simply never asked for. `_entry_verdict`'s
    # per-name read stays the fallback for a name outside the batch.
    if (tone == "bull" and port_df is not None and price_check_for is not None
            and _price_adds_on["on"]):
        try:
            price_check_for.prefetch([str(_pr["Ticker"]) for _, _pr in port_df.iterrows()
                                      if _add_entry_ok(_pr)])
        except Exception:
            pass
    if tone == "bull" and port_df is not None:
        for _, row in port_df.iterrows():
            sig = str(row.get("Signal", ""))
            gap = _f(row.get("Gap to Stop (%)"), 0)
            scr = _f(row.get("Score"), 0)
            if _add_entry_ok(row):
                ticker  = str(row["Ticker"])
                sector  = str(row.get("Sector", ""))
                _gate = _add_block_gate(row)
                # A card in today's Brief (Act Today / Review, not a news WATCH)
                # or a sale today pauses the add. Recorded -- never silent --
                # but with no gate id and no ledger row (the card itself is the
                # disclosure; chunk 7a).
                if _gate == "CARD":
                    # A name already in the G-20 bucket keeps that render + ledger
                    # row; never list it in two places.
                    if any(x["ticker"].upper() == ticker.upper()
                           for x in deterioration_blocked_adds):
                        continue
                    _cl = _add_cards.get(ticker.upper(), "")
                    card_blocked_adds.append({
                        "ticker":     ticker,
                        "score":      scr,
                        "where":      ("Act Today" if _cl.startswith("Act Today")
                                       else "Monitoring" if _cl.startswith("Monitoring")
                                       else "sold" if _cl == "sold today"
                                       else "Card"),
                        "card_label": _cl,
                    })
                    continue
                # Early-deterioration WATCH — an active WATCH on a held name
                # (below its trend MA, drawing down from its peak) means the app
                # must NOT nudge to ADD, even on a Strong Buy composite. This was
                # previously annotate-only, which read as "add more to a name I'm
                # telling you is weakening" (the FSLR 2026-07-21 case). WATCH is
                # entry-price-agnostic, so this is the principled add gate; the
                # suppression is surfaced (never silent) via deterioration_blocked_adds.
                _dw = _watch_by_ticker.get(ticker.upper())
                if _gate == "G-20":
                    # Pre-pass (above) always inserted this ticker first; in bull
                    # mode upgrade counterfactual to True in-place (A2). Reaching
                    # here proves G-20 is the BINDING constraint — the ticker
                    # cleared _act_blocked + Strong Buy + COMPOSITE_BUY + gap.
                    _dw_existing_idx = next(
                        (i for i, x in enumerate(deterioration_blocked_adds)
                         if x["ticker"].upper() == ticker.upper()), -1
                    )
                    if _dw_existing_idx < 0:
                        # Not yet present (edge: pure bull path, pre-pass skipped).
                        deterioration_blocked_adds.append({
                            "ticker":  ticker,
                            "score":   scr,
                            "pnl_pct": _f(row.get("P&L (%)")),
                            "gap":     gap,
                            "reason":  (
                                f"Down {_dw['dd_from_peak_pct']:.1f}% from its "
                                f"${_dw['peak']:.2f} peak, below SMA{_dw['trend_ma']} — "
                                "early deterioration Watch. Don't add to a weakening name."
                            ),
                            "gate_id":        "G-20",
                            "counterfactual": True,
                            "gate_value":     _dw["dd_from_peak_pct"],
                            "gate_threshold": None,
                            "price":          _f(row.get("Price"), None),
                            "composite_score": _f(row.get("Score"), None),
                            "momentum_score":  None,
                        })
                    else:
                        # Already present from pre-pass — upgrade to binding (A2).
                        deterioration_blocked_adds[_dw_existing_idx]["counterfactual"] = True
                        if deterioration_blocked_adds[_dw_existing_idx].get("gate_value") is None:
                            deterioration_blocked_adds[_dw_existing_idx]["gate_value"] = (
                                _dw["dd_from_peak_pct"]
                            )
                    continue
                # Post-add cooldown — you already acted on this add recently; let
                # the new shares settle before nudging to add more (anti-churn).
                if _gate == "G-24":
                    _dslb = ((held_data or {}).get(ticker) or {}).get("days_since_last_buy")
                    cooldown_adds.append({
                        "ticker":  ticker,
                        "score":   scr,
                        "pnl_pct": _f(row.get("P&L (%)")),
                        "days_since_last_buy": _dslb,
                        "reason":  (
                            f"Added within the last {ADD_WINNER_COOLDOWN_DAYS} days "
                            f"({_dslb}d ago) — letting the new shares settle before "
                            "suggesting more."
                        ),
                        "gate_id":        "G-24",
                        "counterfactual": True,
                        "gate_value":     _dslb,
                        "gate_threshold": ADD_WINNER_COOLDOWN_DAYS,
                        "price":          _f(row.get("Price"), None),
                        "composite_score": _f(row.get("Score"), None),
                        "momentum_score":  None,
                    })
                    continue
                # Sector concentration gate — don't add to a position whose sector
                # is at or over the hard cap (buys are held there; a trim comes only
                # from SECTOR_TRIM_TRIGGER, RiskAdvisorElevatedVsRoom).
                if _gate == "G-16":
                    sector_blocked_adds.append({
                        "ticker":  ticker,
                        "sector":  sector,
                        "weight":  _f(row.get("Weight (%)"), 0),
                        "score":   scr,
                        "pnl_pct": _f(row.get("P&L (%)")),
                        "gap":     gap,
                        "reason":  (
                            f"{sector} sector ≥ {SECTOR_CEILING:.0f}% hard cap — "
                            "no add while it is there. A Strong Buy here is a "
                            "KEEP, not an add."
                        ),
                        "gate_id":        "G-16",
                        "counterfactual": True,
                        "gate_value":     _sector_wt_map.get(sector),
                        "gate_threshold": SECTOR_CEILING,
                        "price":          _f(row.get("Price"), None),
                        "composite_score": _f(row.get("Score"), None),
                        "momentum_score":  None,
                    })
                    continue
                # Skip — and record — if Risk Advisor is recommending trim on this ticker
                _trim_info = _trim_set.get(ticker.upper())
                if _gate == "G-01":
                    risk_blocked_adds.append({
                        "ticker":   ticker,
                        "reason":   _trim_info["reason"],
                        "title":    _trim_info["title"],
                        "priority": _trim_info["priority"],
                        "score":    scr,
                        "pnl_pct":  _f(row.get("P&L (%)")),
                        "gap":      gap,
                        "gate_id":        "G-01",
                        "counterfactual": True,
                        "gate_value":     None,
                        "gate_threshold": None,
                        "price":          _f(row.get("Price"), None),
                        "composite_score": _f(row.get("Score"), None),
                        "momentum_score":  None,
                    })
                    continue
                # Single-name ceiling — hard suppress if current weight ≥ ceiling.
                # No matter how strong the signal, additional concentration here
                # creates asymmetric idiosyncratic risk that the institutional
                # framework caps at SINGLE_NAME_CEILING.
                _cur_wt = _gate_wt(row)
                if _gate == "G-04":
                    concentration_blocked_adds.append({
                        "ticker":    ticker,
                        "weight":    _cur_wt,
                        "score":     scr,
                        "pnl_pct":   _f(row.get("P&L (%)")),
                        "gap":       gap,
                        "reason":    (
                            f"Adds held: position at {_cur_wt:.1f}% of portfolio "
                            f"(≥ {SINGLE_NAME_CEILING:.0f}% single-name ceiling)."
                        ),
                        "gate_id":        "G-04",
                        "counterfactual": True,
                        "gate_value":     _cur_wt,
                        "gate_threshold": SINGLE_NAME_CEILING,
                        "price":          _f(row.get("Price"), None),
                        "composite_score": _f(row.get("Score"), None),
                        "momentum_score":  None,
                    })
                    continue
                # Drift-trim conflict — Rebalancer would trim this position to
                # target; the briefing must not simultaneously recommend adding.
                if _gate == "G-09":
                    concentration_blocked_adds.append({
                        "ticker":    ticker,
                        "weight":    _cur_wt,
                        "score":     scr,
                        "pnl_pct":   _f(row.get("P&L (%)")),
                        "gap":       gap,
                        "reason":    (
                            f"Adds held: position at {_cur_wt:.1f}% is more than "
                            f"{TOLERANCE_WATCH:.0f}pp over its equal weight."
                        ),
                        "gate_id":        "G-09",
                        "counterfactual": True,
                        "gate_value":     _cur_wt,
                        "gate_threshold": None,
                        "price":          _f(row.get("Price"), None),
                        "composite_score": _f(row.get("Score"), None),
                        "momentum_score":  None,
                    })
                    continue
                # G-26 — standing danger-tier correlated pair
                # (CORR_DANGER_PAIRS_THRESHOLD), owner decisions ratified
                # 2026-10-08. Checked BEFORE G-25: a pair that is BOTH a new
                # cluster pairing AND already at danger tier records here,
                # never under G-25. UNLIKE G-25, there is no acknowledge/
                # override — this pause persists for as long as the pair
                # stays at danger tier and both names are held; trimming the
                # weaker name does not lift it on its own. `is not None`,
                # never `or {}` — None means "couldn't check" (fail-open: the
                # add proceeds below, uncaptioned), {} / a miss means
                # "checked, this ticker isn't on a standing danger pair."
                if _gate == "G-26":
                    _pab = pair_add_blocks[ticker.upper()]
                    pair_blocked_adds.append({
                        "ticker":    ticker,
                        "score":     scr,
                        "pnl_pct":   _f(row.get("P&L (%)")),
                        "gap":       gap,
                        "sector":    sector,
                        "reason":    pair_add_gate.describe_reason(_pab),
                        "gate_id":        "G-26",
                        "counterfactual": True,
                        "gate_value":     _pab.get("max_corr"),
                        "gate_threshold": CORR_DANGER_PAIRS_THRESHOLD,
                        "price":          _f(row.get("Price"), None),
                        "composite_score": _f(row.get("Score"), None),
                        "momentum_score":  None,
                        "partners":          _pab.get("partners", []),
                    })
                    continue
                # G-25 — new correlation cluster since the owner's last
                # acknowledged Structural Scan. Checked immediately after G-09,
                # before any other per-candidate computation, per
                # docs/plans/cluster-add-gate.md. `is not None`, never `or {}`
                # — None means "couldn't check" (D4 fail-open: the add
                # proceeds below, uncaptioned), [] / a miss means "checked,
                # this ticker isn't on a new pair's endpoints."
                if _gate == "G-25":
                    _cab = cluster_add_blocks[ticker.upper()]
                    _cab_partners_str = ", ".join(
                        f"{p}({c:+.2f})" for p, c in (_cab.get("partners", []))
                    )
                    cluster_blocked_adds.append({
                        "ticker":    ticker,
                        "score":     scr,
                        "pnl_pct":   _f(row.get("P&L (%)")),
                        "gap":       gap,
                        "sector":    sector,
                        "reason":    (
                            f"New correlation pairing with {_cab_partners_str} since your last "
                            f"Structural Scan ({_cab.get('baseline_scan_date')}) — add paused "
                            "until you review the cluster. No trim on this cluster."
                        ),
                        "gate_id":        "G-25",
                        "counterfactual": True,
                        "gate_value":     _cab.get("max_new_corr"),
                        "gate_threshold": CORR_HIGH_PAIRS_THRESHOLD,
                        "price":          _f(row.get("Price"), None),
                        "composite_score": _f(row.get("Score"), None),
                        "momentum_score":  None,
                        "partners":          _cab.get("partners", []),
                        "baseline_scan_date": _cab.get("baseline_scan_date"),
                    })
                    continue
                # ENTRY (chunk 7a) -- the shared entry check, LAST so every
                # gate above keeps its bucket and ledger rows. gate_id is G-30
                # ONLY when the binding hold (first in holds) is news; a stale /
                # earnings / check_failed binding hold stays unledgered.
                _entry_v = _entry_verdict(row)
                if _gate == "ENTRY":
                    _eb = _entry_v["binding"] or {}
                    entry_held_adds.append({
                        "ticker":    ticker,
                        "score":     scr,
                        "pnl_pct":   _f(row.get("P&L (%)")),
                        "gap":       gap,
                        "sector":    sector,
                        "check":     _eb.get("check"),
                        "reason":    _eb.get("reason"),
                        "clears_when": _eb.get("clears_when"),
                        "holds":     list(_entry_v["holds"]),
                        "unchecked": list(_entry_v["unchecked"]),
                        "gate_id":        "G-30" if _eb.get("check") == "news" else None,
                        "counterfactual": True,
                        "gate_value":     _eb.get("gate_value"),
                        "gate_threshold": _eb.get("gate_threshold"),
                        "price":          _f(row.get("Price"), None),
                        "composite_score": _f(row.get("Score"), None),
                        "momentum_score":  None,
                    })
                    continue
                # CORR_UNMEASURED (CorrYoung C3b) -- AFTER the ENTRY check, so an
                # ENTRY-held name keeps its own bucket. A hold, not a finding:
                # shares the entry_held_adds bucket and its renderer, with no
                # gate id (so no ledger row).
                if _gate == "CORR_UNMEASURED":
                    _cu = _corr_unmeasured(ticker.upper())
                    entry_held_adds.append({
                        "ticker":    ticker,
                        "score":     scr,
                        "pnl_pct":   _f(row.get("P&L (%)")),
                        "gap":       gap,
                        "sector":    sector,
                        "check":     "corr_unmeasured",
                        "reason":    _cu["reason"],
                        "clears_when": _cu["clears_when"],
                        "holds":     [],
                        "unchecked": [],
                        "gate_id":        None,
                        "counterfactual": True,
                        "gate_value":     _cu["gate_value"],
                        "gate_threshold": _cu["gate_threshold"],
                        "price":          _f(row.get("Price"), None),
                        "composite_score": _f(row.get("Score"), None),
                        "momentum_score":  None,
                    })
                    continue
                # CORR_UNREAD (entry-holds Batch A1, CorrNoneProceeds) -- right after
                # CORR_UNMEASURED: the correlation maps were wired but one came back
                # None, so the G-26 / G-25 pauses never ran. A hold, not a finding:
                # entry_held_adds with no gate id (so no ledger row).
                if _gate == "CORR_UNREAD":
                    _cr = corr_add_unread.decide(pair_add_blocks, cluster_add_blocks,
                                                 corr_gate_wired)
                    entry_held_adds.append({
                        "ticker":    ticker,
                        "score":     scr,
                        "pnl_pct":   _f(row.get("P&L (%)")),
                        "gap":       gap,
                        "sector":    sector,
                        "check":     corr_add_unread.CHECK_UNREAD,
                        "reason":    _cr["reason"],
                        "clears_when": _cr["clears_when"],
                        "holds":     [],
                        "unchecked": [],
                        "gate_id":        None,
                        "counterfactual": True,
                        "gate_value":     None,
                        "gate_threshold": None,
                        "price":          _f(row.get("Price"), None),
                        "composite_score": _f(row.get("Score"), None),
                        "momentum_score":  None,
                    })
                    continue
                # G-06 (beta-gate C2) -- AFTER the ENTRY check, so every earlier
                # gate keeps its bucket and ledger row.
                if _gate == "G-06":
                    _abd = _add_beta_decision(row)
                    _abd_txt = beta_fit_gate.hold_text(_abd, ticker, lane="add")
                    beta_blocked_adds.append({
                        "ticker":    ticker,
                        "score":     scr,
                        "pnl_pct":   _f(row.get("P&L (%)")),
                        "gap":       gap,
                        "sector":    sector,
                        "reason":    _abd_txt["reason"],
                        "clears_when": _abd_txt["clears_when"],
                        "gate_id":        "G-06",
                        "counterfactual": True,
                        "gate_value":     _abd["gate_value"],
                        "gate_threshold": _abd["gate_threshold"],
                        "price":          _f(row.get("Price"), None),
                        "composite_score": _f(row.get("Score"), None),
                        "momentum_score":  None,
                        "port_beta":       _abd["port_beta"],
                        "ticker_beta":     _abd["ticker_beta"],
                    })
                    continue
                # BETA_UNKNOWN (beta-gate C2) -- a hold, not a finding: shares the
                # entry_held_adds bucket and renderer with no gate id (no ledger row).
                if _gate == "BETA_UNKNOWN":
                    _abd = _add_beta_decision(row)
                    _abd_txt = beta_fit_gate.hold_text(_abd, ticker, lane="add")
                    entry_held_adds.append({
                        "ticker":    ticker,
                        "score":     scr,
                        "pnl_pct":   _f(row.get("P&L (%)")),
                        "gap":       gap,
                        "sector":    sector,
                        "check":     "beta_unknown",
                        "reason":    _abd_txt["reason"],
                        "clears_when": _abd_txt["clears_when"],
                        "holds":     [],
                        "unchecked": [],
                        "gate_id":        None,
                        "counterfactual": True,
                        "gate_value":     None,
                        "gate_threshold": None,
                        "price":          _f(row.get("Price"), None),
                        "composite_score": _f(row.get("Score"), None),
                        "momentum_score":  None,
                    })
                    continue
                # FIT_UNPRICED (buy-check C5, chunk A) -- LAST of the add holds: a
                # holding in this name's sector couldn't be priced, so the sector cap
                # can't be trusted for it. A hold, not a finding: shares the
                # entry_held_adds bucket and renderer with no gate id (no ledger row).
                if _gate == "FIT_UNPRICED":
                    _fu = _unpriced_decision(sector, "add")
                    entry_held_adds.append({
                        "ticker":    ticker,
                        "score":     scr,
                        "pnl_pct":   _f(row.get("P&L (%)")),
                        "gap":       gap,
                        "sector":    sector,
                        "check":     sector_unpriced.CHECK,
                        "reason":    _fu["reason"],
                        "clears_when": _fu["clears_when"],
                        "holds":     [],
                        "unchecked": [],
                        "gate_id":        None,
                        "counterfactual": True,
                        "gate_value":     None,
                        "gate_threshold": None,
                        "price":          _f(row.get("Price"), None),
                        "composite_score": _f(row.get("Score"), None),
                        "momentum_score":  None,
                    })
                    continue
                price   = _f(row.get("Price", 0))
                # Same alias-aware match as _sector_bonus/is_leader above --
                # this is the add-to-winner lane's own copy of the identical
                # first-key-wins-only bug (pre-fix), reused rather than
                # re-duplicated so the two lanes can't silently diverge again.
                is_lead = bool(_sector_bonus(sector))
                # Sizing — source the ATR stop from held_data (same bundle shape as
                # composites). If no stop is available, degrade to {} — never invent
                # or estimate a stop (spec item 2).
                # NOTE: the add lane deliberately stays on the bundle's
                # last-close ATR stop rather than re-deriving against the live
                # price as the new-pick lane does. The gap >= ADD_WINNER_MIN_GAP_PCT
                # gate above measures from the HELD stop (#26 C3), which can sit
                # below this ATR stop, so price > stop is NOT guaranteed here;
                # when it fails, `_position_size_for_render` (via
                # `risk.sizing_unavailable_reason`) returns stop_infeasible (no
                # size, with a reason). Don't "unify the lanes" without re-reading that
                # gate; and per memory project_stop_ladder_and_display the ATR
                # basis here is a policy decision (the ratchet stop would sit
                # higher, suggest MORE shares, and over-buy into strength).
                _held_bundle = (held_data or {}).get(ticker, {})
                _held_stop = _f(_held_bundle.get("stop"))
                # S-D (owner decision D1): the caps bind on the WHOLE position,
                # so the holding's own market value goes in. A missing/NaN value
                # is passed as NaN (-> holding_unknown, no size), NEVER as 0.0,
                # which would size a held name as a fresh one.
                _existing_mv = _f(row.get("Market Value"), None)
                sizing = (
                    _position_size_for_render(
                        portfolio_value, price, _held_stop,
                        _held_bundle.get("entry_lo"), _held_bundle.get("entry_hi"),
                        net_capital=net_capital,
                        existing_value=(float("nan") if _existing_mv is None else _existing_mv),
                    )
                    if price > 0 and portfolio_value > 0 else {}
                )
                # Room check LAST (after ENTRY and sizing) so every earlier gate
                # keeps its own bucket and ledger row.
                if sizing.get("room_infeasible"):
                    _rb = sizing.get("room_binding")
                    if _rb == "capital":
                        _now_p = sizing.get("existing_capital_pct")
                        _basis_txt, _cap_c = "of your net capital", NET_CAPITAL_POSITION_CAP_PCT
                    else:
                        _now_p = sizing.get("existing_gross_pct")
                        _basis_txt, _cap_c = "of your book", SINGLE_NAME_CEILING
                    room_blocked_adds.append({
                        "ticker":    ticker,
                        "score":     scr,
                        "pnl_pct":   _f(row.get("P&L (%)")),
                        "gap":       gap,
                        "sector":    sector,
                        "weight":    _cur_wt,
                        "reason":    (
                            f"You already hold {_now_p:.1f}% {_basis_txt} "
                            f"(cap {_cap_c:.0f}%) — one more share would make it "
                            f"{sizing['one_more_pct']:.1f}%. "
                            "No add while the whole position is at the cap."
                        ),
                        "room_binding":         _rb,
                        "existing_gross_pct":   sizing.get("existing_gross_pct"),
                        "existing_capital_pct": sizing.get("existing_capital_pct"),
                        "gate_id":        "G-31",
                        "counterfactual": True,
                        "gate_value":     _now_p,
                        "gate_threshold": _cap_c,
                        "price":          _f(row.get("Price"), None),
                        "composite_score": _f(row.get("Score"), None),
                        "momentum_score":  None,
                    })
                    continue
                # Honest P&L framing — the composite is entry-price-agnostic, so a
                # Strong Buy add candidate can be up OR down vs the user's entry.
                # State the real P&L with a single correct sign (the old copy hard-
                # coded "Already profitable (+{:+.1f})", printing a false "+-10.8%"
                # on a losing position). (Change 3, FSLR 2026-07-21.)
                _pnl_v = _f(row.get("P&L (%)"))
                _pnl_phrase = (
                    f"Up {_pnl_v:.1f}% vs entry" if _pnl_v > 0
                    else f"Down {abs(_pnl_v):.1f}% vs entry" if _pnl_v < 0
                    else "At breakeven vs entry"
                )
                _g32_add_src[ticker.upper()] = (
                    (held_data or {}).get(ticker), price,
                    _held_stop if _held_stop > 0 else None)
                add_positions.append({
                    "ticker":    ticker,
                    "score":     scr,
                    "signal":    sig,
                    "pnl_pct":   _pnl_v,
                    "gap":       gap,
                    "sector":    sector,
                    "is_leader": is_lead,
                    "thesis":    (
                        f"{_pnl_phrase}, {gap:.1f}% above stop — Strong Buy, "
                        "adds within existing position."
                        + (" Sector leading today." if is_lead else "")
                    ),
                    "sizing":    sizing,
                    # Chunk 7a: a Review news WATCH no longer pauses the add --
                    # the add card says so. {headline, n_negative, window_label,
                    # news_headline, worst_compound, news_avg, news_n} or None (no such card).
                    "review_news_note": _review_news_note(ticker),
                    # What the entry check cleared / couldn't run, so the
                    # "News checked" line can render on every add card.
                    "entry_passed":    list(_entry_v["passed"]),
                    "entry_unchecked": list(_entry_v["unchecked"]),
                })
        add_positions.sort(key=lambda x: (-x["score"], -x["gap"]))

    # G-32 C2 shadow: measure-only, read by cron_runner's g32_shadow capture; never routes.
    # Runs after every routing decision; a failure here can't touch an item or the lists.
    for _g32_items, _g32_src in ((new_picks, _g32_pick_src),
                                 (add_positions, _g32_add_src),
                                 (overflow_picks, _g32_pick_src)):
        for _g32_it in _g32_items:
            try:
                _g32_b, _g32_e, _g32_s = _g32_src.get(
                    str(_g32_it.get("ticker", "")).upper(), (None, None, None))
                _g32_it["entry_rr"] = g32_shadow.shadow_measure(_g32_b, _g32_e, _g32_s)
            except Exception:
                try:
                    _g32_it["entry_rr"] = {"rr": None, "state": "unknown", "why": "no_bundle"}
                except Exception:
                    pass

    return {
        "tone":                       tone,
        "entry_hold":                 None,
        "message":                    None,
        "new_picks":                  new_picks,
        "add_positions":              add_positions,
        "risk_blocked_adds":          risk_blocked_adds,
        "concentration_blocked_adds": concentration_blocked_adds,
        "sector_blocked_adds":        sector_blocked_adds,
        "cooldown_adds":              cooldown_adds,
        "deterioration_blocked_adds": deterioration_blocked_adds,
        # Chunk 7a: CARD (Brief card / sold today; no gate id, no ledger row)
        # and ENTRY (shared entry check) add pauses -- always present.
        "card_blocked_adds":          card_blocked_adds,
        "entry_held_adds":            entry_held_adds,
        # G-31 (S-D) -- no room left under the whole-position caps.
        "room_blocked_adds":          room_blocked_adds,
        # G-25 — see cluster_add_blocks docstring above. cluster_gate_checked
        # is True only when cluster_add_blocks was actually resolved this run
        # (not None) — lets the render layer distinguish "checked, nothing
        # blocked" from "couldn't check" (D4 fail-open).
        "cluster_blocked_adds":       cluster_blocked_adds,
        "cluster_gate_checked":       cluster_add_blocks is not None,
        # G-26 — see pair_add_blocks docstring above. pair_gate_checked is
        # True only when pair_add_blocks was actually resolved this run (not
        # None).
        "pair_blocked_adds":         pair_blocked_adds,
        "pair_gate_checked":         pair_add_blocks is not None,
        # Disclosure-only follow-on — passthrough, unchanged, never read in
        # any suppression decision above.
        "corr_unchecked":            corr_unchecked,
        "sector_blocked_picks":       sector_blocked_picks,
        "sector_unknown_picks":       sector_unknown_picks,
        "macro_blocked_picks":        macro_blocked_picks,
        "composite_skipped":          composite_skipped,
        "composite_unavailable":      composite_unavailable,
        "news_skipped":               news_skipped,
        "earnings_waiting":           earnings_waiting,
        "etf_screened_out":           etf_screened_out,
        # G-41 shadow count: PRESENT only when the ETF lane ran (a list, [] = ran, nothing
        # held back by the up-day rule alone); ABSENT otherwise, unlike etf_screened_out.
        **({"etf_up_day_shadow": etf_up_day_shadow} if etf_up_day_shadow is not None else {}),
        # Beta-gate C2 (G-06 on Grow Today): always lists, never omitted.
        # beta-unknown ADDS ride entry_held_adds (check "beta_unknown").
        "beta_blocked_picks":         beta_blocked_picks,
        "beta_unknown_picks":         beta_unknown_picks,
        "beta_blocked_adds":          beta_blocked_adds,
        # Buy-check C5 (chunk A): always a list, never omitted. A held name's add
        # in the unpriced sector rides entry_held_adds (check "fit_unpriced").
        "fit_unpriced_picks":         fit_unpriced_picks,
        # Buy-check C3b: always a list, never omitted. A held name's add with an
        # unconfirmed earnings date rides entry_held_adds (check "earnings_unknown").
        "earnings_unknown_picks":     earnings_unknown_picks,
        # XcheckGrowTodaySize C1: always a list, never omitted. A new pick, mover or ETF pick whose
        # two price sources disagree (no gate id, no ledger row, no size); [] when the reader is
        # not wired or nothing disagrees. A held ADD rides entry_held_adds (check "price_dispute").
        "price_held_picks":           price_held_picks,
        # D1 C3: always lists, never omitted. A new pick, mover or ETF pick whose own chart reads
        # EXIT is held where the slots fill (G-42g for a stock; a fund carries no gate id);
        # `deterioration_unread_picks` is the abstention (its chart couldn't be read: no gate id,
        # no ledger row). [] when `chart_as_of` is None (not wired / a trend-held day).
        "deterioration_held_picks":   deterioration_held_picks,
        "deterioration_unread_picks": deterioration_unread_picks,
        # Beta-gate C3: always present (None when not wired or fresh).
        "scan_hold":                  _scan_hold_out(),
        # Grow Today owns every buy (2026-10-15, OP-07 "gate the call, never
        # the candidate"). None of these four is a gate: overflow_picks are
        # pacing-held (no size), flat_day_held names the flat-day holds,
        # unevaluated_leads carry NO verdict, adds_paused is non-bull only.
        "overflow_picks":             overflow_picks,
        "flat_day_held":              flat_day_held,
        "unevaluated_leads":          unevaluated_leads,
        "adds_paused":                [] if tone == "bull" else _adds_paused_list(),
        "risk_banner":                risk_banner,
        "sp500_pct":                  sp500_pct,
        # None when the context carries no flag; False = Home's index read failed
        # (Grow Today then holds every entry: `entry_hold`, buy-check C4b); read
        # by entry_posture.
        "tone_available":             market_context.get("tone_available"),
        "nasdaq_pct":                 nasdaq_pct,
        "leading_sectors":            lead_secs,
        # LATE construction: built after every suppression decision so the G-07
        # macro gate above can never read this value.  None means "could not
        # verify"; [] means "verified, nothing expired".  Never gates a pick.
        "macro_coverage_expired":     _expired_macro_series(today),
    }


def _earnings_unconfirmed_items(port_df, held_data, act_today, deterioration=None) -> list:
    """Held names whose next earnings date couldn't be confirmed AND whose weight is above
    the earnings-week line (buy-check C3b, owner Q6: one Review caption, never a trade).

    A name qualifies when its bundle's `earnings_resolved.state` is "failed" (a Yahoo date
    that has passed with no confirmation, a failed read, or a saved copy), it isn't fully
    exited in today's Act Today (a stop breach / deterioration exit sells it all), and
    `trim_sizing.earnings_week_decision` would trim at least one whole share if the report
    were this week. Each item is {ticker, on_file, weight, floor_pct, reason, line}; `line`
    is `earnings_date.held_unconfirmed_line` (None -> the name isn't listed). No trade and
    no Act card come from it. A bundle with no `earnings_resolved` stamp (legacy) is
    skipped. Returns [] when nothing qualifies or on any error (a caption, not a gate)."""
    out: list = []
    try:
        if port_df is None or getattr(port_df, "empty", True) or not isinstance(held_data, dict):
            return []
        _full_exit = risk_off_pool.full_exit_names(act_today, deterioration)
        _n_pos = len(port_df)
        for ticker, data in held_data.items():
            er = data.get("earnings_resolved") if isinstance(data, dict) else None
            if not isinstance(er, dict) or er.get("state") != earnings_date.STATE_FAILED:
                continue
            if str(ticker).upper() in _full_exit:
                continue
            pm = _port_rows(port_df, ticker)
            if pm.empty:
                continue
            weight = _f(pm["Weight (%)"].iloc[0])
            dec = _trim_sizing.earnings_week_decision(
                weight, _n_pos, _trim_sizing.exact_shares(pm.iloc[0]))
            if dec is None or dec["trim_shares"] < 1:
                continue
            line = earnings_date.held_unconfirmed_line(ticker, er, weight, dec["floor_pct"])
            if line is None:
                continue
            out.append({"ticker": str(ticker), "on_file": er.get("yahoo_date"),
                        "weight": weight, "floor_pct": dec["floor_pct"],
                        "reason": er.get("reason"), "line": line})
        return out
    except Exception:
        return []


# ── Act Today ─────────────────────────────────────────────────────────────────

def deterioration_signals(
    port_df, held_data, spy_df=None, *, split_flagged: set[str] | None = None,
) -> list[dict]:
    """Held-position deterioration signals (exit_advisor) for every holding.

    Returns the list of non-None payloads (tier WATCH/TRIM/EXIT) — TRIM/EXIT feed
    Act Today, WATCH feeds the Review awareness lane. Pure pass-through to
    exit_advisor.assess_holding; all inputs come from data the brief already has
    (port_df row + held_data[t]'s df/atr/position_age_days + the SPY benchmark).

    `split_flagged` (finding D1): tickers whose stored `avg_cost` is currently
    unreliable (an unaccounted stock split, per split_detector.detect_split_
    adjustment). classify_deterioration_tier's `escalate` leg reads price vs
    avg_cost directly (`exit_advisor.py`) — a forward split can escalate an
    otherwise-legitimate, price-history-real TRIM into an unwarranted EXIT
    without any actual deterioration. ALL tiers are withheld for a flagged
    ticker, not only EXIT: every dollar figure a directive would render
    (P&L, dollar-risk) is built on the same uncorrected avg_cost, so even a
    split-safe WATCH/TRIM would still print wrong numbers. Owner-confirmed
    tradeoff (2026-09-13) — this can suppress a genuinely real signal on that
    one ticker until the split is corrected on 🏠 Home; the caller MUST
    disclose this (split_detector.split_withheld_message), never drop it
    silently. Default `None` (empty set) reproduces today's behaviour
    exactly, so every other caller is unaffected.
    """
    if port_df is None or getattr(port_df, "empty", True):
        return []
    flagged = split_flagged or set()
    out: list[dict] = []
    for _, row in port_df.iterrows():
        ticker = str(row.get("Ticker", "")).upper()
        if ticker in flagged:
            continue
        data = (held_data or {}).get(ticker, {}) or {}
        payload = exit_advisor.assess_holding(
            ticker,
            data.get("df"),
            spy_df,
            price=_f(row.get("Price"), None),
            atr=data.get("atr"),
            avg_cost=_f(row.get("Avg Cost"), None),
            shares=_trim_sizing.exact_shares(row),
            pnl_pct=_f(row.get("P&L (%)"), None),
            weight_pct=_f(row.get("Weight (%)"), None),
            age_days=data.get("position_age_days"),
            # Material-add re-anchor (Phase 1.1): when the user averaged in
            # materially, clip the peak window to "since the add" so a stale
            # pre-add high can't fabricate a false EXIT. None → spans the whole
            # holding (oldest lot), as before.
            peak_window_days=data.get("material_add_age_days"),
            peak_since=data.get("peak_since"),
        )
        if payload:
            # LadderPeakJournal: where the peak came from (None on a legacy bundle), so a
            # card on a fallback peak can say so (`sell_card_owner.peak_caveat`).
            payload["peak_basis"] = data.get("peak_basis")
            out.append(payload)
    return out


def _act_today(port_df, alert_list, risk_recs, news_items, macro_events, today,
               deterioration: list | None = None,
               premortem_triggers: list | None = None,
               news_window_start_ts: float | None = None,
               news_window_label: str | None = None,
               skip_breach=None, now_et=None, fixed_trim=None,
               sell_signal_view=None, stop_disputes=None) -> list[dict]:
    """
    Build the Act Today list. Each item carries a structured directive so the
    UI renders a concrete ACT/Why/Trigger block (matching Review Before Close)
    rather than a prose one-liner.

    item shape:
      priority  : "critical" | "high"
      icon, ticker, action (headline)
      kind      : "stop_breach" | "deterioration_exit" | "sell_signal" | "deterioration_trim"
                  | "critical_news" | "macro" | "risk" (| "premortem_triggered")
      directive : the concrete action line (what to do)
      why       : 1-line rationale
      trigger   : escalation / confirmation condition
      risk_flags: [{title, recommendation, problem}] — populated for kind="risk";
                  multiple flags on one ticker are merged into a single card
      weight, pnl_pct

    After building the flat list, items are CONSOLIDATED per-ticker so a ticker
    has at most one non-risk card: a mechanical exit (stop breach / deterioration EXIT /
    Sell signal, in that order: `sell_card_owner.owner_kind`, owner ruling 7) WINS over the
    softer news / deterioration-TRIM cards on that name. A Sell on an EXIT-tier name builds
    no Sell card: the EXIT card carries it as `sell_also`. The `risk` card
    is NOT one of them (brief-consolidation C1, owner 2026-11-27, reversing F-22a):
    its ticker is the sector's largest holding, an attribution, so it stays beside
    a same-name exit. Multiple risk flags on one ticker merge into one risk card.

    skip_breach (BriefBreachRestore): an optional set of upper-cased tickers whose
    section-1 stop-breach row is NOT built, so sections 2 / 2.5 / 3 and the
    consolidation produce that name's other calls as a no-breach build would. Only
    `_breach_alternate_pass` passes it; None (the default) leaves the output
    byte-identical.

    now_et (StopBreachNextOpenInSession): the clock the stop-breach card's timing is decided
    at (`stop_breach_timing`); None reads `market_time.now_et()`. The card's `kind` stays
    "stop_breach" in every case; only its action / directive / trigger wording change.

    B1 (`conditional_exit`): a stop that is below only on today's live price with the last close
    above it ("watch the close") sells nothing today. When the same name has a definite sell
    (deterioration EXIT > Sell > deterioration TRIM) that card owns the name and carries the
    stop's sentence (`stop_watch`, appended to `trigger`); the stop card is dropped
    (`conditional_exit.fold`, after section 2.5). A conditional stop with no such owner keeps its
    own card.

    fixed_trim (FixedPctTrimRepeatsAfterLog C1; a `fixed_trim_session.Ctx`, None = off and every
    card byte-identical): the deterioration TRIM card is netted against the name's logged sales in
    today's sale window: the rest of the 25% (REST), no card and a done entry on the Ctx (DONE),
    or the built card with a conditional rider (UNREAD, the journal couldn't be read).

    sell_signal_view (SellSignalEitherOr; `sell_signal_trim.read_view`, None = off): each held
    name's earnings date, report-day state and last material-buy anchor, so a Sell signal is ONE
    sized trim (kind "sell_signal") and a Strong Sell inside the earnings window is a full exit
    (kind "sell_signal_exit"). A None view reads every name as an unconfirmed date: the trim,
    never an exit.

    stop_disputes (XcheckStraddleStop S2b; `stop_price_dispute.disputed_stops`, None / {} = today's
    behaviour): a held name whose two price sources disagree around its stop gets its section-1 card
    from the record. A close breach still sells (`card` sell) and is built even when the live gap is
    above the band. A live-only breach or a disputed last close is a watch-the-close card (`card`
    watch). The item carries the record under `stop_price_dispute.RECORD_KEY`. A record whose card
    can't be built falls back to today's build.
    """
    items: list[dict] = []
    _now = now_et if now_et is not None else _market_time.now_et()

    # 1 — Stop-loss breaches (Gap to Stop ≤ 0, or a close breach with the live price within
    # STOP_RECOVERY_MARGIN_PCT above the stop)
    for _, row in port_df.iterrows():
        gap = _f(row.get("Gap to Stop (%)"), None)
        if gap is None:
            continue
        if skip_breach and str(row["Ticker"]).upper() in skip_breach:
            continue
        # XcheckStraddleStop (S2b): the two price sources disagree around this stop during the
        # session: the record decides the card (a close breach sells and is never demoted; a
        # live-only breach or a disputed last close is a watch-the-close card). A record whose
        # card can't be built falls through to today's build.
        _dispute = (stop_disputes.get(str(row["Ticker"]).strip().upper())
                    if isinstance(stop_disputes, dict) else None)
        if isinstance(_dispute, dict):
            _d_shares = _trim_sizing.exact_shares(row)
            _d_parts = _stop_price_dispute.card_parts(
                row, _dispute, _trim_sizing.fmt_shares(_d_shares), _now)
            if _d_parts is not None:
                items.append({
                    "priority": "critical",
                    "icon":     "🛑",
                    "ticker":   row["Ticker"],
                    "kind":     "stop_breach",
                    "action":   _d_parts["action"],
                    "directive": _d_parts["directive"],
                    "why":      _d_parts["why"],
                    "trigger":  _d_parts["trigger"],
                    "weight":   _f(row.get("Weight (%)")),
                    "pnl_pct":  _f(row.get("P&L (%)")),
                    "shares":   _d_shares,
                    "breach_timing": _d_parts["breach_timing"],
                    _stop_price_dispute.RECORD_KEY: dict(_dispute),
                })
                continue
        # BreachBuildMarginSplit: a gap above zero but inside the recovery margin is still a
        # breach when the last completed close broke the stop (the view keeps it active).
        _margin_close = (gap > 0
                         and _stop_breach_timing.margin_close_breach(gap, row, _now))
        if gap <= 0 or _margin_close:
            _shares = _trim_sizing.exact_shares(row)
            _bt = _stop_breach_timing.decide_for_row(row, _now)
            items.append({
                "priority": "critical",
                "icon":     "🛑",
                "ticker":   row["Ticker"],
                "kind":     "stop_breach",
                "action":   _stop_breach_timing.action(_bt),
                "directive": _stop_breach_timing.directive(
                    _bt, _trim_sizing.fmt_shares(_shares)),
                "why": _stop_breach_text.breach_why(
                    _f(row.get("Price")), _f(row.get("Stop")),
                    row.get("Stop Type", ""), gap, close_breach=_margin_close,
                ),
                "trigger": _stop_breach_timing.trigger(_bt),
                "weight":  _f(row.get("Weight (%)")),
                "pnl_pct": _f(row.get("P&L (%)")),
                "shares":  _shares,
                "breach_timing": _bt,
            })

    # 2 — Sell / Avoid signals on held positions. One name, one sell card (owner ruling 7,
    # sell-cards Batch 3): a deterioration EXIT outranks a Sell (`sell_card_owner.owner_kind`:
    # stop_breach > deterioration_exit > sell_signal > deterioration_trim), so a Sell on an
    # EXIT-tier name builds no card here; section 2.5 builds the EXIT card and the Sell
    # reason rides on it (`_sell_riders`, `sell_also`). A split-flagged name has no
    # deterioration payload (withheld upstream), so its Sell still shows.
    # B1 (conditional_exit): a stop that is below only on today's live price, with the last
    # close above it ("watch the close"), sells nothing today. It qualifies `breached` for
    # `owner_kind` and is ignored by the same-name guards below, so a definite sell owns the name
    # and `conditional_exit.fold` (after section 2.5) carries the stop's sentence on that card.
    _cond_now = conditional_exit.conditional_tickers(items)
    _breached_now = {str(i["ticker"]).upper() for i in items if i.get("kind") == "stop_breach"}
    _definite_now = _breached_now - _cond_now
    _exit_tier = sell_card_owner.exit_tier_tickers(deterioration)
    _sell_riders: dict[str, dict] = {}
    _sell_tickers: set[str] = set()
    for _, row in port_df.iterrows():
        sig = str(row.get("Signal", ""))
        if not sell_card_owner.is_sell_signal(sig):
            continue
        _tk_up = str(row["Ticker"]).upper()
        _sell_tickers.add(_tk_up)
        if row["Ticker"] in {i["ticker"] for i in items
                             if not conditional_exit.is_conditional(i)}:
            continue
        _owner = sell_card_owner.owner_kind(
            breached=_tk_up in _breached_now, sell_signal=True,
            det_tier="EXIT" if _tk_up in _exit_tier else None,
            breach_conditional=_tk_up in _cond_now and _tk_up not in _definite_now)
        if _owner != "sell_signal":
            _rider = sell_card_owner.sell_rider(sig, _f(row.get("Score"), None))
            if _rider is not None:
                _sell_riders[_tk_up] = _rider
            continue
        # SellSignalEitherOr: one decision, a sized trim (or, for a Strong Sell inside the earnings
        # window, a full exit), netted against the sales since the last material buy. The clock is
        # the build's own (`_now`), never the wall clock.
        _ss_ent = (sell_signal_view.get(_tk_up) if isinstance(sell_signal_view, dict) else None)
        _ss_dec = sell_signal_trim.decide(row["Ticker"], row, _ss_ent, fixed_trim, _now)
        _ss_card = sell_signal_trim.build_card(
            row["Ticker"], row, _ss_dec,
            cond_stop=_tk_up in _cond_now and _tk_up not in _definite_now,
            stop_usable=sell_signal_trim.stop_usable(row), now_et=_now)
        if _ss_dec["mode"] in (sell_signal_trim.MODE_SUBSHARE, sell_signal_trim.MODE_UNREAD):
            # no card, and the Brief says why (a visible line, never a silent drop); the name
            # keeps its Sell ownership, so no deterioration TRIM appears beside it
            if fixed_trim is not None and _ss_dec.get("line"):
                fixed_trim.sell_lines.append(_ss_dec["line"])
        elif _ss_dec["mode"] in (sell_signal_trim.MODE_DONE, sell_signal_trim.MODE_DONE_UNKNOWN):
            # the Sell trim is covered by sales since the last buy: the name leaves the Sell set,
            # so section 2.5 builds (and nets) its deterioration TRIM. A conditional-only Sell card
            # ("if it hasn't reported yet, ...") sells nothing today, so it doesn't keep the name
            # either: `_consolidate_act_today` folds its leg onto that TRIM card (one name, one card)
            _sell_tickers.discard(_tk_up)
        if _ss_card is not None:
            items.append(_ss_card)
        elif (_ss_dec["mode"] in (sell_signal_trim.MODE_EXIT, sell_signal_trim.MODE_TRIM,
                                  sell_signal_trim.MODE_REST) and fixed_trim is not None):
            # the decision was a sale but its card couldn't be built: say so, never a silent drop
            fixed_trim.sell_lines.append(sell_signal_trim.nocard_line(_tk_up))
        # the Playbook relay's source: what each decided Sell name got (a conditional-only card,
        # covered, sub-share, a failed card build). A failure here makes the whole map unreadable
        # (None), never a partial one.
        if fixed_trim is not None and fixed_trim.sell_outcomes is not None:
            try:
                fixed_trim.sell_outcomes[_tk_up] = sell_signal_trim.outcome(_ss_dec, _ss_card)
            except Exception:   # noqa: BLE001
                fixed_trim.sell_outcomes = None

    # 2.5 — Held-position deterioration (TRIM / EXIT). Fills the gap between
    # "Hold" and a score-collapse "Sell (<30)": a name down from its peak and
    # below trend, before the composite ever reacts. WATCH tier is awareness-only
    # → it goes to the Review lane, not here. Dedup: a stop_breach or a sell_signal
    # already added above wins (single-surface), so skip a ticker already present;
    # the one exception is the EXIT tier, which outranks a Sell (section 2 built no
    # Sell card for it), so the EXIT card is built here and carries the Sell as a rider.
    _existing = {i["ticker"] for i in items
                 if not conditional_exit.is_conditional(i) and not _report_window.is_conditional_trim(i)}
    for d in (deterioration or []):
        if d.get("tier") not in ("TRIM", "EXIT"):
            continue
        if d["ticker"] in _existing:
            continue
        _d_up = str(d["ticker"]).upper()
        _d_kind = "deterioration_exit" if d["tier"] == "EXIT" else "deterioration_trim"
        if sell_card_owner.owner_kind(
                breached=_d_up in _breached_now, sell_signal=_d_up in _sell_tickers,
                det_tier=d["tier"],
                breach_conditional=_d_up in _cond_now and _d_up not in _definite_now) != _d_kind:
            continue
        _is_exit = d["tier"] == "EXIT"
        _pnl = d.get("pnl_pct") or 0.0
        _wt = d.get("weight_pct") or 0.0
        # d["shares"] is the exact (fractional) count from exit_advisor.py; 0
        # means the share count is unknown, which would otherwise combine with
        # the max(1, ...) floor below to read "1 of 0 shares," or "Sell all 0
        # shares" on the EXIT side. Fall back to a share-count-free phrasing
        # rather than show a self-contradictory quantity on either branch.
        _det_n = _trim_sizing.fraction_trim_shares(d["shares"], DETERIORATION_TRIM_SUGGESTED_PCT)
        # FixedPctTrimRepeatsAfterLog C1: net the 25% against today's logged sales. DONE = no card
        # (a done entry on the Ctx), REST = the shares still left, UNREAD = as built + a rider.
        # C2: the same netting over every net sale since the name's last high (`peak_session`);
        # with no pace wired it is C1 byte for byte.
        _ft_net = (fixed_trim_pace.net(fixed_trim, d["ticker"], d["shares"],
                                       DETERIORATION_TRIM_SUGGESTED_PCT, d.get("peak_session"),
                                       fixed_trim_session.KIND_DETERIORATION)
                   if (fixed_trim is not None and not _is_exit) else None)
        _ft_state = _ft_net["state"] if _ft_net is not None else fixed_trim_session.FRESH
        if _ft_state in (fixed_trim_session.DONE, fixed_trim_session.DONE_UNKNOWN):
            # `when` only when it isn't the build's C1 word, `payload` always (the tier is the
            # record: a covered name still gets its exit_signals row and judgment opinion)
            fixed_trim.record(fixed_trim_session.KIND_DETERIORATION, d["ticker"],
                              _ft_net["sold"], DETERIORATION_TRIM_SUGGESTED_PCT,
                              when=(_ft_net["when"] if _ft_net["when"] != fixed_trim.when
                                    else None),
                              payload=d)
            continue
        if _ft_state == fixed_trim_session.REST:
            _det_n = _ft_net["trim_shares"]
        _det_sh = _trim_sizing.fmt_shares(d["shares"])
        if d["shares"] > 0 and _det_n >= 1:
            _trim_qty_clause = f" ({_det_n} of {_det_sh} {share_word(_det_sh)})"
        elif d["shares"] >= 1:
            _trim_qty_clause = (
                f" (at {_det_sh} {share_word(_det_sh)} a {DETERIORATION_TRIM_SUGGESTED_PCT:.0f}% "
                f"trim is under one share; the smallest real trim is 1 share, "
                f"{100.0 / d['shares']:.0f}% of the position, or exit)"
            )
        elif d["shares"] > 0:
            # Whole position is under one share: 1 share is more than the position.
            _trim_qty_clause = (
                f" (at {_det_sh} shares the whole position is under one share, "
                f"so no whole-share trim is sized; the real choices are hold or exit)"
            )
        else:
            _trim_qty_clause = ""
        # R6 C1 (ExitSignalsDepthOnlyRs): None = relative strength couldn't be measured;
        # say so rather than print the classifier's 0.0 stand-in as "+0.0pp".
        _rs_text = (f"rel-strength {d['rel_strength']:+.1f}pp"
                    if d.get("rel_strength") is not None else "rel-strength not measured")
        _why_text = (
            f"Drawdown {d['dd_from_peak_pct']:.1f}% (trigger "
            f"{d['trim_floor']:.0f}%/{d['exit_floor']:.0f}%), {d['below_ma_count']}/3 "
            f"sessions below SMA{d['trend_ma']}, {_rs_text}. "
            f"P&L {_pnl:+.1f}%, weight {_wt:.1f}%."
        )
        # Owner ruling 7: a Sell on this EXIT-tier name rides on the card.
        _rider = _sell_riders.get(_d_up) if _is_exit else None
        if _rider is not None:
            _why_text += " " + sell_card_owner.rider_text(_rider)
        # LadderPeakJournal: a peak on a fallback basis is disclosed, never hidden (U8).
        _peak_note = sell_card_owner.peak_caveat(d.get("peak_basis"), d["ticker"])
        if _peak_note:
            _why_text += " " + _peak_note
        _det_card = {
            "priority": "high",
            "icon":     "📉" if _is_exit else "✂️",
            "ticker":   d["ticker"],
            "kind":     "deterioration_exit" if _is_exit else "deterioration_trim",
            # D2 (SellSignalEitherOr, owner 2026-12-22): a full exit is a SELL, said as one
            "action":   "SELL — Deterioration Exit" if _is_exit else "TRIM — Deterioration",
            "directive": (
                (f"Sell all {_det_sh} {share_word(d['shares'])} of {d['ticker']}. "
                 if d["shares"] > 0 else f"Sell all of {d['ticker']}. ")
                + f"Down {d['dd_from_peak_pct']:.1f}% from its ${d['peak']:.2f} peak and below "
                  f"the {d['trend_ma']}-day trend."
                if _is_exit else
                f"Trim into the weakness — an approximate {DETERIORATION_TRIM_SUGGESTED_PCT:.0f}% "
                f"reduction{_trim_qty_clause} is a reasonable floor. Down {d['dd_from_peak_pct']:.1f}% "
                f"from its ${d['peak']:.2f} peak, below the {d['trend_ma']}-day trend, and "
                f"lagging the market."
            ),
            # R4 C7 (BriefSkipSizeBlindTidy 2): the same directive without its own size
            # clause; `act_trim_fold.apply_payload` starts from it when a larger same-name
            # trim grows the card, so the card states one size. Unused otherwise.
            **({} if _is_exit else {act_trim_fold.FOLDED_DIRECTIVE_KEY: (
                f"Trim into the weakness. Down {d['dd_from_peak_pct']:.1f}% "
                f"from its ${d['peak']:.2f} peak, below the {d['trend_ma']}-day trend, and "
                f"lagging the market.")}),
            "why": _why_text,
            "trigger": (f"Sell {_act_window.act_by_phrase(_now)}." if _is_exit else
                        "If it keeps closing below the trend and breaks support, exit the rest."),
            "weight":  d.get("weight_pct"),
            "pnl_pct": d.get("pnl_pct"),
            "dollar_risk": d.get("dollar_risk"),
            # Carried forward so the exit-signal capture block (app.py) can
            # persist them to exit_signals — previously dropped here, which
            # meant every deterioration_exit/deterioration_trim row was
            # written with these columns NULL despite exit_advisor.py already
            # computing them.
            "price": d.get("price"),
            "dd_from_peak_pct": d.get("dd_from_peak_pct"),
            "below_ma_count": d.get("below_ma_count"),
            "rel_strength": d.get("rel_strength"),
            # Only meaningful for the EXIT tier — a full-position quantity the
            # directive already names ("Sell all N shares"). TRIM's
            # directive text now names an approximate suggested quantity too
            # (DETERIORATION_TRIM_SUGGESTED_PCT), but this structured field
            # stays None for TRIM by design — it's a full-position exit count,
            # not a partial-trim one — so the UI must keep gating any sell-log
            # button on kind == "deterioration_exit", not just this field's presence.
            "shares": d.get("shares") if _is_exit else None,
            # DeferSizeBlind: the TRIM tier's whole-share suggestion as a structured
            # count (the directive text above prints the same number), so a standing
            # surface can compare its own trim with this sale. 0 = no whole-share trim
            # is sized (unknown / sub-share position) or an EXIT (`shares` carries it).
            # Not persisted: the exit_signals capture reads named keys only.
            "trim_shares": (_det_n if (not _is_exit and d["shares"] > 0 and _det_n >= 1)
                            else 0),
            # Sell-cards Batch 3: the Sell signal that rides on this EXIT card
            # ({signal, score}), present only when the name also reads Sell.
            **({"sell_also": _rider} if _rider is not None else {}),
        }
        if _ft_state == fixed_trim_session.REST:
            # the rest of the 25% (today's, or the window's since its last high): the same tail as
            # the built directive, a new head
            _det_card["directive"] = fixed_trim_session.det_rest_directive(
                str(d["ticker"]).upper(), _det_n, _ft_net["sold"], DETERIORATION_TRIM_SUGGESTED_PCT,
                _ft_net["when"],
                f"Down {d['dd_from_peak_pct']:.1f}% from its ${d['peak']:.2f} peak, below the "
                f"{d['trend_ma']}-day trend, and lagging the market.")
            fixed_trim.record_rest(d["ticker"], _det_n, fixed_trim_session.KIND_DETERIORATION)
        elif (_ft_state == fixed_trim_session.UNREAD and d["shares"] > 0 and _det_n >= 1):
            _ft_rider = (_ft_net.get("rider")
                         or fixed_trim_session.unread_rider(str(d["ticker"]).upper(),
                                                            fixed_trim.when))
            _det_card["directive"] = f"{_det_card['directive']} {_ft_rider}"
            _det_card[fixed_trim_session.RIDER_KEY] = _ft_rider
        if (_ft_net is not None and _ft_state in (fixed_trim_session.FRESH,
                                                  fixed_trim_session.REST)
                and _ft_net.get("rider")):
            # a split that dropped earlier sales: the rider stays on the card (a fold keeps it)
            _det_card["directive"] = f"{_det_card['directive']} {_ft_net['rider']}"
            _det_card[fixed_trim_session.RIDER_KEY] = _ft_net["rider"]
        items.append(_det_card)

    # 2.55 — B1 fold: a conditional ("watch the close") stop whose name has a definite
    # same-name sell (deterioration EXIT > Sell > deterioration TRIM) is dropped and its one
    # sentence rides on that card (`stop_watch`, appended to `trigger`). A conditional stop with
    # no such owner keeps its own card. Runs here, before every later reader of `items`
    # (critical news, macro, risk, `_consolidate_act_today`) and so before the Brief's
    # risk-off / consolidation / cover readers of the Act list.
    items = conditional_exit.fold(items)

    # 2.6 — Pre-Commitment Enforcement (docs/plans/premortem-enforcement.md):
    # a fired pre-commitment trigger is a genuinely DIFFERENT reason from the
    # algorithm's own deterioration read above — the investor's own stated
    # condition, not exit_advisor's technical tier — so this section
    # DELIBERATELY does NOT dedupe against tickers already in `items` the way
    # section 2.5 does (2026-08-03 user-confirmed Q4: show both cards on the
    # same ticker, never merge — never a new gate, purely an audit/confront).
    for pmt in (premortem_triggers or []):
        _pmt_ticker = pmt["ticker"]
        _pmt_prow = _port_rows(port_df, _pmt_ticker)
        _pmt_weight = _f(_pmt_prow.iloc[0].get("Weight (%)"), None) if not _pmt_prow.empty else None
        _pmt_pnl    = _f(_pmt_prow.iloc[0].get("P&L (%)"), None) if not _pmt_prow.empty else None
        _pmt_dir_word = "below" if pmt["direction"] == "below" else "above"
        # One freshness per number (PremortemPrice): quote the SAME price the
        # same-name stop card prints (the book row's Price). The monitor's
        # `current_price` is the last daily close of the history bars, an older
        # bar; it is only the fallback, and is then worded as a close.
        _pmt_live = (_f(_pmt_prow.iloc[0].get("Price"), None)
                     if not _pmt_prow.empty else None)
        if _pmt_live is not None and math.isfinite(_pmt_live) and _pmt_live > 0:
            _pmt_price_text = f"the price is currently ${_pmt_live:.2f}."
        else:
            _pmt_price_text = f"the last close was ${pmt['current_price']:.2f}."
        items.append({
            "priority": "high",
            "icon":     "🎯",
            "ticker":   _pmt_ticker,
            "kind":     "premortem_triggered",
            "action":   "YOUR OWN COMMITMENT FIRED",
            "directive": (
                f"You said you'd exit if it broke {_pmt_dir_word} "
                f"${pmt['trigger_price']:.2f}. It happened on "
                f"{pmt['first_breach_date']} — {pmt['days_since']} day(s) ago. "
                f"You're still holding. What's changed?"
            ),
            "why": (
                f"Your Pre-Mortem exit commitment for this position stated a "
                f"{_pmt_dir_word} ${pmt['trigger_price']:.2f} trigger; "
                f"{_pmt_price_text}"
            ),
            "trigger": (
                "This is your own stated condition, not the algorithm's — "
                "reconsider or explicitly recommit."
            ),
            "weight":  _pmt_weight,
            "pnl_pct": _pmt_pnl,
        })

    # 3 — Critical news on held positions (compound ≤ NEWS_SENTIMENT_CRITICAL, tier ≤ 2,
    #     minimum NEWS_CRITICAL_MIN_HEADLINES qualifying headlines per ticker)
    held_tickers = _held_tickers(port_df)
    if news_window_start_ts is None or news_window_label is None:
        _nw = held_news_check.news_window_start(today)
        news_window_start_ts = _nw.timestamp()
        news_window_label = held_news_check.window_label(_nw)
    _crit_by_ticker = held_news_check.critical_news_by_ticker(
        news_items or [], held_tickers, news_window_start_ts)

    # A premortem card is a prompt, not a sell: it must not hide the name's critical-news
    # card (R4 C6). Every other kind in `items` here (stop_breach, deterioration_exit /
    # _trim, sell_signal) is a real reduce call and still owns the name.
    _carded = {i["ticker"] for i in items if i.get("kind") not in _NON_SELL_ACT_KINDS}
    # B2 C1 (PremortemNewsHoldWording): a name whose fired pre-mortem card sits beside the news
    # card is not told "Hold for now" (`news_card_text.directive`).
    _pmt_names = {str(i.get("ticker") or "").upper() for i in items
                  if i.get("kind") == "premortem_triggered"}
    # B2 C1 (CriticalNewsHidesDetWatch): only a WATCH tier can sit under a news card (a TRIM /
    # EXIT tier builds its own Act card above, so the name is already in `_carded`). A settling
    # name has no WATCH payload at all (`exit_advisor.classify_deterioration_tier`).
    _det_watch_by_t = {
        str(d.get("ticker") or "").upper(): d for d in (deterioration or [])
        if isinstance(d, dict) and d.get("tier") == "WATCH"
    }
    for ticker, _crit_items in _crit_by_ticker.items():
        if ticker not in _carded:
            pm = _port_rows(port_df, ticker)
            row = pm.iloc[0] if not pm.empty else {}
            _worst = _crit_items[0]
            _n = len(_crit_items)
            # NewsWatchStopAdvice: state the stop in force from the same port_df columns the 📍
            # card reads, never advise a tighter one.
            _stop_sentence = news_card_text.stop_fact(
                _f(row.get("Stop"), None) if hasattr(row, "get") else None,
                _f(row.get("Gap to Stop (%)"), None) if hasattr(row, "get") else None,
                row.get("Stop Type") if hasattr(row, "get") else None)
            _trigger = "Price −3% intraday or further headline deterioration → re-evaluate."
            _dw = _det_watch_by_t.get(str(ticker).upper())
            _dw_line = news_card_text.det_watch_line(_dw) if _dw is not None else ""
            if _dw_line:
                _trigger = f"{_trigger} {_dw_line}"
            _crit_card = {
                "priority": "high",
                "icon":     "🚨",
                "ticker":   ticker,
                "kind":     "critical_news",
                "action":   "Watch — Critical News",
                "directive": news_card_text.directive(
                    _stop_sentence, premortem=str(ticker).upper() in _pmt_names),
                "why": (
                    f"{_n} headline{'s' if _n != 1 else ''} from tier-1/2 sources "
                    f"since {news_window_label} "
                    f"(worst {_worst.get('compound', 0):+.2f}): "
                    f"\"{(_worst.get('title') or _worst.get('headline', 'news alert'))[:80]}\" "
                    "— material, but not a mechanical sell."
                ),
                "trigger": _trigger,
                "weight":  _f(row.get("Weight (%)") if hasattr(row, "get") else 0),
                "pnl_pct": _f(row.get("P&L (%)") if hasattr(row, "get") else 0),
                "news_headline": str(_worst.get("title") or _worst.get("headline") or "news alert")[:140],
                "news_compound": _f(_worst.get("compound", 0)),
            }
            if _dw_line:
                # The hidden Watch's state, structured, for the exit_signals capture
                # (`exit_signal_capture.watch_payloads`); a news-only key (decision_bucket).
                _crit_card["det_watch"] = news_card_text.det_watch_payload(_dw)
            items.append(_crit_card)

    # 4 — Today's HIGH-impact macro events
    from stock_analyzer.macro_calendar import HIGH as MC_HIGH
    today_macro = [e for e in (macro_events or []) if e.get("date") == today and e.get("impact") == MC_HIGH]
    for ev in today_macro:
        _affected = _affected_text(ev.get("affected_tickers", [])) or "broad market"
        items.append({
            "priority": "high",
            "icon":     "🌐",
            "ticker":   None,
            "kind":     "macro",
            "action":   f"MACRO — {ev.get('event', 'Economic Event')}",
            "directive": (
                "Hold through the print — no new entries in affected names until it clears."
            ),
            "why": (
                f"{ev.get('category','Economic')} release today. Affected: {_affected}."
            ),
            "trigger": (
                ev.get("playbook_note")
                or _MACRO_TRIGGER_FALLBACK
            ),
            "weight":  None,
            "pnl_pct": None,
            # Raw list + category kept so the outer builder can re-filter "Affected"
            # against tickers already carrying an Act Today reduce call (2026-07-29
            # audit follow-up: this card's own "Affected: GD, CRWD" list otherwise
            # restates names that already have their own SELL/TRIM card, reading
            # like a contradictory second opinion rather than the same call).
            "_affected_all": list(ev.get("affected_tickers", [])),
            "_event_category": ev.get("category", "Economic"),
            # Release timing for the render-time post-release swap
            # (macro_release.refresh_macro_card); the Brief is memoized.
            "_event_date": ev.get("date"),
            "_event_time_et": ev.get("time_et"),
        })

    # 5 — HIGH-priority risk advisor flags
    for rec in (risk_recs or []):
        if rec.get("priority") != "HIGH":
            continue
        # Slow-moving metric drags (Sharpe/beta/vol/drawdown/tail) are NOT
        # same-day decisions — they go to the Portfolio Tune-up awareness lane
        # (_portfolio_tuneup), not Act Today. (single_name_concentration is
        # MEDIUM + in _TUNEUP_RISK_TYPES, so it never reaches this HIGH loop.)
        if rec.get("type") in _TUNEUP_RISK_TYPES:
            continue
        rt = rec.get("root_tickers", [])
        # risk recs already carry rich directive text in `recommendation`; keep it
        # as a flag entry so multiple flags on one ticker can merge.
        _flag = {
            "title":          rec.get("title", "Risk Alert"),
            "recommendation": rec.get("recommendation", rec.get("problem", "")),
            "problem":        rec.get("problem", ""),
        }
        # Rebalance-plan payload rides ON THE FLAG (not the item top-level) so it
        # survives _consolidate_act_today, which keeps only the primary item's
        # keys but gathers ALL flags across a merged ticker group of risk items.
        # The render (app.py _render_act_card) keys off flag["rec_type"].
        if rec.get("type") == "sector_concentration":
            _flag["rec_type"]           = "sector_concentration"
            # Additive (brief-consolidation C1): the sector name + every member
            # holding, so the card can name which members Act Today already sells.
            _flag["sector"]             = rec.get("sector")
            _sm_raw = rec.get("sector_members")
            _flag["sector_members"]     = _sm_raw if isinstance(_sm_raw, list) else []
            # C1b: the "🕐 Held back from today's plan" caption (app.py) reads this off
            # the flag; it was never copied, so the caption was always empty.
            _ter_raw = rec.get("trim_excluded_recent")
            _flag["trim_excluded_recent"] = _ter_raw if isinstance(_ter_raw, list) else []
            _flag["trim_candidates"]    = rec.get("trim_candidates", []) or []
            _flag["redeploy_sectors"]   = rec.get("redeploy_sectors", []) or []
            _flag["trim_target_pp"]     = rec.get("trim_target_pp")
            _flag["trim_target_dollar"] = rec.get("trim_target_dollar")
            _flag["trim_target_denom"]  = rec.get("trim_target_denom")
            # Additive (SectorTrimCashDenom): the sector's market value and the basis
            # the trim was sized on (cash), so `sector_cap_cover` nets on the same basis.
            # Absent on a legacy memoized flag -> the card is not netted.
            _flag["sector_value"]       = rec.get("sector_value")
            _flag["trim_basis"]         = rec.get("trim_basis")
            # Additive (sell-check 3C U2 / L1): the sector's members with no composite
            # score (not in the trim order) and the plain-text note that says so. A legacy
            # rec without them reads [] / None.
            _tu_raw = rec.get("trim_unscored")
            _flag["trim_unscored"]      = _tu_raw if isinstance(_tu_raw, list) else []
            _flag["trim_unscored_note"] = rec.get("trim_unscored_note")
        items.append({
            "priority": "high",
            "icon":     "⚠️",
            "ticker":   rt[0]["ticker"] if rt else None,
            "kind":     "risk",
            "action":   f"RISK — {rec.get('title','Risk Alert')}",
            "risk_flags": [_flag],
            "weight":  None,
            "pnl_pct": None,
        })

    return _consolidate_act_today(items, port_df)


# Act Today kinds whose `ticker` is NOT a name being sold. A `risk` card's ticker is an
# attribution (sector_concentration's largest holding, which the conviction-ranked trim
# plan may not trim at all); a `premortem_triggered` card is the investor's own "your exit
# condition fired, what's changed?" prompt, never a sell. Neither may silence that name's
# own deterioration Watch, negative-news Watch or critical-news card (R4 C6).
_NON_SELL_ACT_KINDS = frozenset({"risk", "premortem_triggered"})

# Kinds that represent a mechanical exit decision — these suppress softer
# advisories (news monitors) on the same ticker; NOT the `risk` card (the sector
# Hard Cap card's ticker is an attribution, brief-consolidation C1). A deterioration
# EXIT is mechanical too since sell-cards Batch 3 (owner ruling 7: it outranks a Sell
# on the same name, `sell_card_owner.owner_kind`); the deterioration TRIM stays out:
# it is the gentler tripwire, suppressed BY stop_breach / deterioration_exit /
# sell_signal (deduped at build time), never the other way round.
_MECHANICAL_KINDS = {"stop_breach", "deterioration_exit", "sell_signal_exit", "sell_signal"}

# Display ordering within Act Today (lower = higher up). Mirrors the exit
# hierarchy: a breached stop first, then a deterioration EXIT (U7, owner 2026-11-29:
# above a bare composite Sell), then a composite Sell, then the TRIM tier, then
# everything else. Also the tie-break among same-priority mechanical cards on one name.
_KIND_RANK = {
    "stop_breach":         0,
    "deterioration_exit":  1,
    "sell_signal_exit":    1,   # SellSignalEitherOr: a Strong Sell exit ties a deterioration EXIT (the two never share a name)
    "sell_signal":         2,
    "deterioration_trim":  3,
    "premortem_triggered": 3,  # your own stated exit condition fired — same tier as
                               # deterioration_trim: a real decision due, not a mechanical stop
    "risk_off_derisk":     4,   # lowest-priority reduce (market-wide overlay, not name-specific)
}


def _consolidate_act_today(items: list[dict], port_df) -> list[dict]:
    """Collapse Act Today items so each ticker appears at most once.

    - Ticker-less items (macro) pass through unchanged.
    - `premortem_triggered` items ALSO pass through unchanged despite having a
      ticker (docs/plans/premortem-enforcement.md, user-confirmed Q4): it is a
      genuinely different reason from the algorithm's own reduce/risk read on
      that same ticker, and the merge logic below would otherwise silently
      drop it (picked or not as the ticker's single "primary" card) — the
      exact double-surface bug this exemption exists to prevent.
    - A `kind == "risk"` item with a ticker is grouped ONLY with other `risk`
      items on that ticker (brief-consolidation C1, owner 2026-11-27 Q1; reverses
      F-22a "a mechanical exit suppresses the risk card"). Its flags merge into one
      "RISK — N flags on T" card, emitted beside whatever non-risk card the same
      ticker has. Why: the only HIGH risk rec that reaches Act Today is the sector
      Hard Cap card, and its ticker is an ATTRIBUTION (the sector's largest holding),
      not a decision on that name, so "you don't trim what you're exiting" doesn't
      apply: exiting one member doesn't clear the sector breach.
    - For each remaining (non-risk) ticker: if a mechanical-exit item exists, emit
      only the highest-priority mechanical one (drop news — moot if exiting).
    - Otherwise the highest-priority item becomes the card. A non-risk card never
      carries `risk_flags` (they stay on the risk card).
    """
    passthrough = [
        it for it in items
        if not it.get("ticker") or it.get("kind") == "premortem_triggered"
    ]
    by_ticker: dict[str, list[dict]] = {}
    risk_by_ticker: dict[str, list[dict]] = {}
    for it in items:
        if it.get("kind") == "premortem_triggered":
            continue  # exempted above — never merged with same-ticker items
        t = it.get("ticker")
        if not t:
            continue
        if it.get("kind") == "risk":
            risk_by_ticker.setdefault(str(t).upper(), []).append(it)
        else:
            by_ticker.setdefault(str(t).upper(), []).append(it)

    _pri_rank = {"critical": 0, "high": 1}
    consolidated: list[dict] = []
    # Risk cards: same-ticker risk items merge with each other only.
    for ticker, group in risk_by_ticker.items():
        pm = _port_rows(port_df, ticker)
        w  = _f(pm["Weight (%)"].iloc[0]) if pm is not None and not pm.empty else None
        p  = _f(pm["P&L (%)"].iloc[0]) if pm is not None and not pm.empty else None
        group.sort(key=lambda x: _pri_rank.get(x["priority"], 9))
        primary = dict(group[0])
        all_flags: list[dict] = []
        for it in group:
            all_flags.extend(it.get("risk_flags", []) or [])
        if all_flags:
            primary["risk_flags"] = all_flags
            if len(all_flags) > 1:
                primary["action"] = f"RISK — {len(all_flags)} flags on {ticker}"
        primary["weight"]  = w if w is not None else primary.get("weight")
        primary["pnl_pct"] = p if p is not None else primary.get("pnl_pct")
        consolidated.append(primary)
    for ticker, group in by_ticker.items():
        # Pull weight/pnl from port_df so merged cards always have them.
        pm = _port_rows(port_df, ticker)
        w  = _f(pm["Weight (%)"].iloc[0]) if pm is not None and not pm.empty else None
        p  = _f(pm["P&L (%)"].iloc[0]) if pm is not None and not pm.empty else None

        mechanical = [it for it in group if it.get("kind") in _MECHANICAL_KINDS]
        # SellSignalEitherOr (fix round 1b, B3): a conditional-only Sell card ("if it hasn't
        # reported yet, ...") sells nothing today, so an uncovered deterioration TRIM on the same
        # name is the name's one card and the conditional leg rides on it
        # (`sell_signal_trim.fold_conditional`, k' = k - d). Only when nothing outranks both.
        _cond_only = [it for it in mechanical
                      if it.get("kind") == "sell_signal" and _report_window.is_conditional_trim(it)]
        _det_trims = [it for it in group if it.get("kind") == "deterioration_trim"]
        if len(mechanical) == 1 and len(_cond_only) == 1 and _det_trims:
            _det_trims.sort(key=lambda x: _pri_rank.get(x["priority"], 9))
            try:
                _folded = sell_signal_trim.fold_conditional(_det_trims[0], _cond_only[0])
            except Exception:  # noqa: BLE001
                _folded = {"sell_signal_fold_error": True}
            if not _folded.get("sell_signal_fold_error"):
                primary = dict(_folded)
                primary["weight"]  = w if w is not None else primary.get("weight")
                primary["pnl_pct"] = p if p is not None else primary.get("pnl_pct")
                consolidated.append(primary)
                continue
            # the one sanctioned two-card case: the fold failed, so every sale stays shown
            for _keep in (_det_trims[0], _cond_only[0]):
                _kept = dict(_keep)
                _kept["weight"]  = w if w is not None else _kept.get("weight")
                _kept["pnl_pct"] = p if p is not None else _kept.get("pnl_pct")
                consolidated.append(_kept)
            continue
        if mechanical:
            # Mechanical wins. Highest priority (critical before high), and if
            # tied, the exit hierarchy: stop_breach, deterioration_exit, sell_signal.
            mechanical.sort(key=lambda x: (
                _pri_rank.get(x["priority"], 9),
                _KIND_RANK.get(x.get("kind"), 4),
            ))
            primary = dict(mechanical[0])
            primary["weight"]  = w if w is not None else primary.get("weight")
            primary["pnl_pct"] = p if p is not None else primary.get("pnl_pct")
            consolidated.append(primary)
            continue

        # No mechanical exit — the highest-priority softer item is the card.
        group.sort(key=lambda x: _pri_rank.get(x["priority"], 9))
        primary = dict(group[0])
        primary["weight"]  = w if w is not None else primary.get("weight")
        primary["pnl_pct"] = p if p is not None else primary.get("pnl_pct")
        consolidated.append(primary)

    # Back-compat: synthesize a flat `reason` string on every item from the
    # structured fields. Older consumers (premarket movers tooltip; quick_research's
    # _position_facts does not read it) read item["reason"] directly — keep it
    # populated so they don't KeyError on the new structured shape.
    def _synth_reason(it: dict) -> str:
        if it.get("reason"):
            return it["reason"]
        parts = []
        if it.get("directive"):
            parts.append(it["directive"])
        elif it.get("risk_flags"):
            parts.append(" ".join(f.get("recommendation", "") for f in it["risk_flags"]))
        if it.get("why"):
            parts.append(it["why"])
        return " ".join(p for p in parts if p).strip()

    out = passthrough + consolidated
    for it in out:
        it["reason"] = _synth_reason(it)

    # Critical first; then by the exit hierarchy (stop > EXIT > Sell > TRIM >
    # other); then by dollar risk desc (largest exposure first, weight as
    # fallback). None values sort last within each band.
    out.sort(key=lambda x: (
        0 if x["priority"] == "critical" else 1,
        _KIND_RANK.get(x.get("kind"), 4),
        -(x.get("dollar_risk") or 0),
        -(x.get("weight") or 0),
    ))
    return out


# ── Review Before Close ────────────────────────────────────────────────────────

# Moved to trim_sizing.earnings_overweight_floor (single source, 2026-10-25); the
# alias keeps the old name importable.
_dynamic_overweight_floor = _trim_sizing.earnings_overweight_floor


_log = logging.getLogger(__name__)


def _under_reduce_tighten(ticker, gap, pnl_pct, new_stop) -> tuple[dict, str]:
    """The stop-only action + why for a name whose Act Today reduce call already
    covers the sale. ONE source for the in-section `_under_reduce` branch and for
    brief_trim_merge's demoted-stop wording (U6), so the two cannot drift.
    `under_reduce` marks a stop-only card that points at another card's sale, so
    `stale_withhold` withholds it after a trade unless a full exit on the name still stands."""
    action = {"type": "TIGHTEN_ONLY", "new_stop": new_stop, "under_reduce": True}
    why = (
        f"Gap {gap:.1f}% above stop; P&L {pnl_pct:+.1f}%. Today's Brief "
        f"already says to reduce {ticker}, so this only tightens the "
        "stop on the shares you keep."
    )
    return action, why


def _macro_trim_rows(rows_df) -> list[dict]:
    """The affected holdings as plain rows for `macro_trim_target.pick` (data prep only)."""
    has_avail = "Score Available" in rows_df.columns
    out = []
    for _, r in rows_df.iterrows():
        sc = r["Score"]
        avail = True
        if has_avail:
            v = r["Score Available"]
            avail = False if pd.isna(v) else bool(v)
        out.append({
            "ticker": str(r["Ticker"]),
            "score": None if pd.isna(sc) else _f(sc),
            "score_available": avail,
            "weight": _f(r["Weight (%)"]),
            "price": _f(r["Price"]),
        })
    return out


def _review_list(port_df, news_items, macro_events, held_data, today,
                 portfolio_value: float = 0.0,
                 act_today: list | None = None,
                 deterioration: list | None = None,
                 news_window_start_ts: float | None = None,
                 news_window_label: str | None = None,
                 macro_exclude=None,
                 now_et=None,
                 fixed_trim=None,
                 macro_trades=None,
                 macro_trades_unread: bool = False) -> list[dict]:
    """
    Build the Review Before Close list.

    Each item carries:
      headline — one-line description of the trigger
      action   — structured directive dict (type + quantitative fields)
      why      — 1-line rationale (refs numbers from the trigger)
      trigger  — what condition tomorrow escalates this to ACT

    The renderer (app.py) formats action into a display string and, for
    weak-large items, appends "reallocate to" alternatives sourced from
    the brief's new_picks / add_positions (two complementary buckets).

    portfolio_value is required to compute dollar amounts for trim
    directives; passed in by build_daily_briefing.

    Side effect (BriefSkipSizeBlind): for a ticker under a PARTIAL reduce Act Today card
    (`deterioration_trim` or `sell_signal`), the largest same-name Review trim (profit-lock,
    earnings-week, weak-large, or the deterioration floor under a Sell) is folded onto that
    act dict (`min_trim` with its `reason_key`, plus text appended to its `directive` /
    `why` / `reason`) when it sells more than the card does, instead of emitting a second
    card (`act_trim_fold`). The act dict is the same object build_daily_briefing returns
    as `act_today`; it is only written when the fold ran and chose a payload.

    macro_exclude (BriefBreachRestore): an optional set of upper-cased tickers the macro
    pre-event trim must not pick, on top of the names whose Act Today sale already covers
    the trim (brief-consolidation C3). Only
    `_breach_alternate_pass` passes it; None (the default) leaves the output
    byte-identical.

    now_et (#25, report-day earnings; an aware ET datetime, None = no report-window logic):
    the clock a name reporting TODAY, or a session or more ahead (ReportDayAhead), is judged at
    (`report_window.state`). OPEN (after-close reporter, before the close; or the last session
    before a before-open / unknown-timing report): the earnings-week trim stays, its deadline
    reads "before today's close". MAYBE (timing unknown): the sized trim stays, worded as a
    condition. OUT / CLOSED (a day-ahead CLOSED name has no session left): the name leaves the
    earnings-week rule for now; its card is a Watch with the phrase and no trim. A day-ahead
    OPEN / MAYBE card is "medium" priority whatever its days (an MLK-Friday last-session trim must
    not sort below day-3 items). None leaves every card byte-identical.

    macro_trades / macro_trades_unread (S3 MacroTrimRepeatsAfterLog): the trade journal and
    whether it couldn't be read. The macro pre-event trim is ONE trim per event: every SELL of an
    affected-sector name dated in the event's window counts toward it (`macro_trim_pace`), so a
    followed trim is not sized again. `macro_trades=None` with `macro_trades_unread=False` (a caller
    with no journal) leaves the card byte-identical; unread keeps the full trim plus a rider.
    """
    items: list[dict] = []
    held_tickers = _held_tickers(port_df)
    # Tickers already surfaced in Act Today — the news-warning block below
    # excludes them so a ticker's negative-news risk shows ONCE, on the
    # higher-priority surface, instead of appearing as a Critical-News ACT here
    # AND a "no action today" WATCH below (the DELL split-brain). Mirrors the
    # act_today dedup that _grow_today already does.
    # R4 C6: the `risk` attribution card and the premortem prompt are not sells
    # (`_NON_SELL_ACT_KINDS`), so they leave this set; a real sell, critical news and
    # macro still silence the Watches.
    # B2 C1: a ticker-less card (the macro card) contributes no name; `str(None)` used to put
    # "NONE" in the set.
    _act_sell_tickers = {
        str(a.get("ticker") or "").upper() for a in (act_today or [])
        if a.get("kind") not in _NON_SELL_ACT_KINDS
    } - {""}
    # Tickers under a reduce call ON THAT NAME in Act Today: the reduce card
    # owns the sell decision, so the stop, earnings and weak-large sections below
    # defer to it (a full exit) or are folded into it (a partial reduce) instead of
    # issuing a second, contradicting card. Only kinds whose `ticker` IS the name
    # being reduced count: a `risk` card's ticker is an attribution
    # (sector_concentration's largest holding, which the conviction-ranked trim
    # plan may not trim at all), so it must not silence that name's own trim or
    # stop card. risk_off_derisk isn't in act_today yet at this point.
    # `_exit_tickers` (exit kinds only) drives the ⛔ Exit lifecycle badge, so a
    # deterioration TRIM name isn't badged Exit.
    _exit_tickers = {
        str(a.get("ticker", "")).upper() for a in (act_today or [])
        if a.get("kind") in decision_bucket.EXIT_KINDS
    }
    # SellSignalEitherOr: a Sell-signal Act card that already carries the "if it hasn't reported
    # yet, sell ..." clause owns the MAYBE report-day call, so the earnings Review card below
    # (a second, conditional trim of the same name) is not built.
    _ss_conditional_tickers = {
        str(a.get("ticker", "")).upper() for a in (act_today or [])
        if isinstance(a, dict) and (sell_signal_trim.REPORT_EXIT_KEY in a
                                    or sell_signal_trim.REPORT_TRIM_KEY in a)
    }
    # BriefSkipSizeBlind: a FULL exit (the whole position goes) still replaces every
    # Review trim on the name; a PARTIAL reduce (a 25% floor, an unsized Sell) no longer
    # does: the sections below build the name's trims, tag them, and
    # `act_trim_fold.fold_with_riders` settles them into the Act card's `min_trim` (largest wins).
    # Sell-cards Batch 3: the ONE full-exit rule (`risk_off_pool.full_exit_names`: an Act
    # stop_breach / deterioration_exit card, or a deterioration payload at tier EXIT), the
    # same set the risk-off pool and the earnings caption read.
    _full_exit_tickers = set(risk_off_pool.full_exit_names(act_today, deterioration))
    _fold_tickers = {
        str(a.get("ticker", "")).upper() for a in (act_today or [])
        if a.get("kind") in act_trim_fold.PARTIAL_REDUCE_KINDS
    } - _full_exit_tickers
    from stock_analyzer.macro_calendar import HIGH as MC_HIGH, affected_sectors as _aff_sectors

    # 0 — Deterioration WATCH (awareness only). The early tripwire: a held name
    # down ≥ WATCH_DD% from its peak and below trend, but not yet at the
    # TRIM/EXIT action thresholds. Lives here (not Act Today) so it informs
    # without demanding a same-day trade — the calm-advisor split (§2B). Deduped
    # against Act Today so a name escalated to TRIM/EXIT doesn't also WATCH here.
    for d in (deterioration or []):
        if d.get("tier") != "WATCH":
            continue
        if str(d["ticker"]).upper() in _act_sell_tickers:
            continue
        # LadderPeakJournal: a peak on a fallback basis is disclosed on the WATCH card too.
        _watch_peak_note = sell_card_owner.peak_caveat(d.get("peak_basis"), d["ticker"])
        items.append({
            "priority": "low",
            "icon":     "👁️",
            "ticker":   d["ticker"],
            "headline": (
                f"down {d['dd_from_peak_pct']:.1f}% from ${d['peak']:.2f} peak, "
                f"below SMA{d['trend_ma']}"
            ),
            "action":   {"type": "DETERIORATION_WATCH"},
            "why": (
                f"Early deterioration: drawdown {d['dd_from_peak_pct']:.1f}%, below the "
                f"{d['trend_ma']}-day trend. Not an action yet — watching for follow-through."
                + (" " + _watch_peak_note if _watch_peak_note else "")
            ),
            "trigger": "A 2-of-3 close below the trend with market underperformance → TRIM.",
            "weight":  d.get("weight_pct"),
            "lifecycle": "",
            # Carried forward so the exit-signal capture block (app.py) can
            # persist them to exit_signals for the WATCH signal_type — same
            # gap as the Act Today deterioration items above.
            "pnl_pct": d.get("pnl_pct"),
            "price": d.get("price"),
            "dd_from_peak_pct": d.get("dd_from_peak_pct"),
            "below_ma_count": d.get("below_ma_count"),
            "rel_strength": d.get("rel_strength"),
        })

    # 1 — Approaching stop (0–8% gap)
    # Action policy:
    #   - If gap critical (within POSITION_AT_RISK_GAP_PCT) AND P&L < profit-lock threshold:
    #     just tighten stop.
    #   - If gap critical AND P&L ≥ profit-lock threshold: trim partial AND tighten.
    #   - If gap is above POSITION_AT_RISK_GAP_PCT and up to APPROACHING_STOP_GAP_PCT:
    #     tighten stop only (still room to run).
    # New stop = price − STOP_TIGHTEN_ATR_MULT × ATR.
    #
    # Suppression: if the current active stop (manual override or ratchet) is
    # already at or tighter than the recommended new_stop, don't re-fire — the
    # user has already actioned (manual_stops table) or the ratchet has already
    # provided equivalent protection. Closes the loop the user's "Mark Done"
    # button opens.
    #
    # R7 C1 (AtRiskBriefSilent): an at-risk name (gap within POSITION_AT_RISK_GAP_PCT, the same
    # band Signals flags red: `stop_proximity.in_at_risk_band`) whose card is suppressed by
    # either rule above is NOT silent: it gets one Awareness WATCH saying the stop needs no
    # change today. Not for a name an Act card already fully exits or breaches. The profit-lock
    # trim stays suppressed with the card (Q1b).
    _breach_tickers = {
        str(a.get("ticker", "")).upper() for a in (act_today or [])
        if a.get("kind") == "stop_breach"
    }
    # A critical-news Act card on the name already states the stop in force (B2 C1: "your
    # <stop>: $X, N% below", no tightening advice; it points at the 📍 card when one exists): a
    # second Awareness item on the same stop is redundant on the same screen, so that name gets
    # none. (Until B2 C1 the card asked for a tighter manual stop, and "the stop needs no
    # change" would have contradicted it.)
    _crit_news_tickers = {
        str(a.get("ticker", "")).upper() for a in (act_today or [])
        if a.get("kind") == "critical_news"
    }
    # XcheckStraddleStop (S2b): a name with a price-dispute stop card (or a dispute rider folded
    # onto its sell card) has its stop call on Act Today: no approaching-stop or at-risk item.
    _dispute_names = _stop_price_dispute.disputed_tickers(act_today)
    _at_risk_aware: set = set()
    for _, row in port_df.iterrows():
        gap = _f(row.get("Gap to Stop (%)"), None)
        if gap is None:
            continue
        if not (0 < gap <= APPROACHING_STOP_GAP_PCT):
            continue
        ticker = str(row["Ticker"])
        if ticker.upper() in _dispute_names:
            continue
        # BreachBuildMarginSplit: a name whose stop breach stands inside the recovery margin
        # (gap above zero, last close at or below the stop) has its Act card: one name, one call.
        # Keyed on the same test the card was built on, so no other path changes.
        if (ticker.upper() in _breach_tickers
                and _stop_breach_timing.margin_close_breach(
                    gap, row, now_et if now_et is not None else _market_time.now_et())):
            continue
        price  = _f(row.get("Price"))
        shares = _trim_sizing.exact_shares(row)
        pnl_pct = _f(row.get("P&L (%)"))
        weight  = _f(row.get("Weight (%)"))
        current_stop = _f(row.get("Stop"))
        atr_val = _f((held_data or {}).get(ticker, {}).get("atr")) if held_data else 0.0
        new_stop = round(price - STOP_TIGHTEN_ATR_MULT * atr_val, 2) if (price and atr_val) else None
        # Suppress if current stop already meets the recommendation. A 1-cent
        # buffer absorbs floating-point rounding so a manual stop set at exactly
        # the recommended level doesn't keep re-firing on rounding noise.
        # R7 C1: the at-risk band is decided BEFORE the two skips (it used to be after them,
        # so an at-risk name with a suppressed card read as silence in the Brief).
        is_critical = _stop_proximity.in_at_risk_band(gap)
        _skip_reason = None
        if new_stop is not None and current_stop >= new_stop - 0.01:
            _skip_reason = _stop_proximity.REASON_MEETS
        # Minimum-step gate: the recommended stop trails price, so without this
        # every small up-tick re-fires a "raise stop" for a trivial amount (TSLA
        # 2026-10-27: +$1.59 ≈ 0.4% on a manual stop set that morning). Applies
        # to the critical band too; the profit-lock trim rides on the same card,
        # so it is skipped with it (as the meets-it check above already does).
        elif (new_stop is not None and price > 0
                and (new_stop - current_stop) < price * STOP_RAISE_MIN_STEP_PCT / 100):
            _skip_reason = _stop_proximity.REASON_MIN_STEP
        if _skip_reason is not None:
            _tk_up = ticker.upper()
            if (is_critical and _tk_up not in _full_exit_tickers
                    and _tk_up not in _breach_tickers and _tk_up not in _crit_news_tickers
                    and _tk_up not in _at_risk_aware):
                _at_risk_aware.add(_tk_up)
                items.append(_stop_proximity.awareness_item(
                    ticker, gap, current_stop, row.get("Stop Type", ""), weight, pnl_pct,
                    reason=_skip_reason,
                    lifecycle=classify_position_state(
                        (held_data or {}).get(ticker, {}).get("position_age_days"),
                        pnl_pct, gap, has_exit_signal=_tk_up in _exit_tickers,
                        has_trim_signal=sell_card_owner.is_sell_signal(row.get("Signal"))),
                ))
            continue
        # Lifecycle / settling grace: a freshly-opened position (held <
        # POSITION_SETTLING_DAYS) sits at its normal entry-to-stop distance by
        # construction — don't nudge it to tighten while it's still finding its
        # feet. Exits and critical-gap (within POSITION_AT_RISK_GAP_PCT, inclusive) items are unaffected (precedence in
        # classify_position_state + the `not is_critical` guard). age None (no
        # journal) never yields "settling" → management is never silenced blind.
        _under_reduce = ticker.upper() in _full_exit_tickers
        _lifecycle = classify_position_state(
            (held_data or {}).get(ticker, {}).get("position_age_days"),
            pnl_pct, gap, has_exit_signal=ticker.upper() in _exit_tickers,
            has_trim_signal=sell_card_owner.is_sell_signal(row.get("Signal")),
        )
        if _lifecycle == "settling" and not is_critical:
            continue
        # Profit-aware gate: a position that still has ROOM (gap above POSITION_AT_RISK_GAP_PCT) with no
        # gain to protect yet is NOT nudged to tighten — that's premature
        # micromanagement. A freshly-opened/flat position sits above its
        # own ATR stop by construction (between POSITION_AT_RISK_GAP_PCT and APPROACHING_STOP_GAP_PCT) (the MSFT case: gap 6.2%, P&L -0.0%);
        # tightening toward break-even removes the room the wider entry stop
        # deliberately gave it and reads as day-trading churn. Let the original
        # stop work until there's an actual gain to lock. CRITICAL-gap (within POSITION_AT_RISK_GAP_PCT,
        # about to be stopped out) positions still surface regardless of P&L.
        if not is_critical and pnl_pct < STOP_TIGHTEN_MIN_GAIN_PCT:
            continue
        lock_profits = pnl_pct >= STOP_PROFIT_LOCK_PNL_PCT
        if is_critical and lock_profits:
            trim_shares = _trim_sizing.fraction_trim_shares(shares, STOP_PROFIT_LOCK_TRIM_PCT)
        else:
            trim_shares = 0
        # U6 carrier: what this card becomes if another Review trim on the same
        # name sells at least as much (brief_trim_merge reads it, then drops it).
        _u6_ur_action, _u6_ur_why = _under_reduce_tighten(ticker, gap, pnl_pct, new_stop)
        _ft_extra: dict = {}   # FixedPctTrimRepeatsAfterLog C1 carriers / rider for this card
        if _under_reduce:
            # Today's Brief already says to reduce this name: this card only
            # manages the stop on the shares that are kept.
            action, why = _u6_ur_action, _u6_ur_why
        elif is_critical and lock_profits and trim_shares >= 1:
            trim_dollars = round(trim_shares * price, 0)
            action = {
                "type":         "TRIM_AND_TIGHTEN",
                "trim_shares":  trim_shares,
                "trim_dollars": trim_dollars,
                "trim_pct":     STOP_PROFIT_LOCK_TRIM_PCT,
                "new_stop":     new_stop,
            }
            why = (
                f"Gap critical ({gap:.1f}%, within {POSITION_AT_RISK_GAP_PCT:g}%) and P&L +{pnl_pct:.1f}% above "
                f"{STOP_PROFIT_LOCK_PNL_PCT:.0f}% — lock part of the gain, tighten stop on the rest."
            )
            # FixedPctTrimRepeatsAfterLog C1: net the 25% against today's logged sales. DONE = the
            # stop leg only (the sale covers the trim), REST = the shares still left, UNREAD = as
            # built + a conditional rider.
            # C2: the same netting over every net sale since the high close ("Stop HW Session"),
            # C1 byte for byte when no pace is wired.
            _lk = (fixed_trim_pace.net(fixed_trim, ticker, shares, STOP_PROFIT_LOCK_TRIM_PCT,
                                       row.get("Stop HW Session"),
                                       fixed_trim_session.KIND_PROFIT_LOCK)
                   if fixed_trim is not None else None)
            _lk_state = _lk["state"] if _lk is not None else fixed_trim_session.FRESH
            _lk_t = ticker.upper()
            if _lk_state in (fixed_trim_session.DONE, fixed_trim_session.DONE_UNKNOWN):
                # no payload: the profit-lock is not a deterioration tier
                fixed_trim.record(fixed_trim_session.KIND_PROFIT_LOCK, ticker, _lk["sold"],
                                  STOP_PROFIT_LOCK_TRIM_PCT,
                                  when=(_lk["when"] if _lk["when"] != fixed_trim.when else None))
                action = {"type": "TIGHTEN_ONLY", "new_stop": new_stop}
                why = (
                    f"Gap critical ({gap:.1f}%, within {POSITION_AT_RISK_GAP_PCT:g}%) and P&L "
                    f"+{pnl_pct:.1f}%. " + fixed_trim_session.lock_done_text(
                        _lk_t, _lk["sold"], STOP_PROFIT_LOCK_TRIM_PCT, _lk["when"])
                )
            elif _lk_state == fixed_trim_session.REST:
                _lk_k = _lk["trim_shares"]
                action = {
                    "type":         "TRIM_AND_TIGHTEN",
                    "trim_shares":  _lk_k,
                    "trim_dollars": round(_lk_k * price, 0),
                    "trim_pct":     100.0 * _lk_k / shares,
                    "new_stop":     new_stop,
                }
                why = why + " " + fixed_trim_session.lock_rest_text(
                    _lk_t, _lk_k, _lk["sold"], STOP_PROFIT_LOCK_TRIM_PCT, _lk["when"])
                _ft_extra = {"_u6_lock_rest": _lk["sold"], "_u6_lock_rest_when": _lk["when"]}
                fixed_trim.record_rest(ticker, _lk_k, fixed_trim_session.KIND_PROFIT_LOCK)
            elif _lk_state == fixed_trim_session.UNREAD:
                _lk_rider = (_lk.get("rider")
                             or fixed_trim_session.unread_rider(_lk_t, fixed_trim.when))
                why = f"{why} {_lk_rider}"
                _ft_extra = {fixed_trim_session.RIDER_KEY: _lk_rider}
            if (_lk is not None and _lk_state in (fixed_trim_session.FRESH,
                                                  fixed_trim_session.REST) and _lk.get("rider")):
                # a split that dropped earlier sales: the rider stays on the card (a fold keeps it)
                why = f"{why} {_lk['rider']}"
                _ft_extra = {**_ft_extra, fixed_trim_session.RIDER_KEY: _lk["rider"]}
        elif is_critical and lock_profits:
            # A profit-lock trim that floors to 0 shares (2026-10-23 rule: no
            # sub-share trim calls): tighten only, and say why without the
            # "still has room" wording, which a critical gap contradicts.
            action = {"type": "TIGHTEN_ONLY", "new_stop": new_stop}
            why = (
                f"Gap critical ({gap:.1f}%, within {POSITION_AT_RISK_GAP_PCT:g}%) and P&L +{pnl_pct:.1f}%. A "
                f"{STOP_PROFIT_LOCK_TRIM_PCT:.0f}% trim is under one share, so only "
                "the stop is tightened."
            )
        else:
            action = {"type": "TIGHTEN_ONLY", "new_stop": new_stop}
            why = (
                f"Gap {gap:.1f}% above stop; P&L {pnl_pct:+.1f}%. "
                "Tighten stop to protect downside; position still has room."
            )
        items.append({
            "priority": "medium" if is_critical else "low",
            "icon":     "📍",
            "ticker":   ticker,
            "headline": f"gap {gap:.1f}% above {_stop_breach_text.stop_noun(row.get('Stop Type', ''))}, P&L {pnl_pct:+.1f}%",
            "action":   action,
            "why":      why,
            "trigger":  "A close below the stop = full exit at the next open.",
            "weight":   weight,
            "lifecycle": _lifecycle,
            "_u6_tighten": {"new_stop": new_stop, "why": _u6_ur_why},
            **_ft_extra,
            **({act_trim_fold.FOLD_KEY: ticker.upper(), "_fold_gap": gap,
                "_fold_pnl": pnl_pct} if ticker.upper() in _fold_tickers else {}),
        })

    # 2 — Earnings within 7 days
    # Action policy (EW C2: ONE decision, trim_sizing.earnings_week_decision):
    #   - Weight > dynamic overweight floor (position-count-aware — see
    #     _dynamic_overweight_floor) → trim to TRIM_TO_PCT (10%).
    #   - Floor ≥ weight > SINGLE_NAME_TRIM_TRIGGER (N ≤ 7 only) → the standing
    #     trim to SINGLE_NAME_CEILING: earnings week never sizes looser than the
    #     week before.
    #   - Otherwise WATCH; nothing is due before the report.
    # Skips only names an Act card FULLY exits (`_full_exit_tickers`), never an
    # attribution-only `risk` card or a critical-news hold (U5); a name under a partial
    # reduce is built and tagged for `act_trim_fold`.
    seen_earn: set = set()
    _n_pos = len(port_df) if port_df is not None else 0
    _overweight_floor = _dynamic_overweight_floor(_n_pos)
    for ticker, data in (held_data or {}).items():
        earn_date = (data or {}).get("earnings")
        if not earn_date or ticker in seen_earn:
            continue
        days = _days_until(earn_date, today)
        if days is None or not (0 <= days <= EARNINGS_IMMINENT_DAYS):
            continue
        seen_earn.add(ticker)
        if str(ticker).upper() in _full_exit_tickers:
            continue
        pm = _port_rows(port_df, ticker)
        if pm.empty:
            continue
        weight = _f(pm["Weight (%)"].iloc[0])
        shares_raw = _trim_sizing.exact_shares(pm.iloc[0])
        price  = _f(pm["Price"].iloc[0])
        label  = "TODAY" if days == 0 else f"in {days}d"
        # #25: a name reporting TODAY (or, ReportDayAhead, a session or more ahead) is judged by
        # its report window (None = neither, or no clock: every line below reads exactly as before).
        _rw = _trim_sizing.day0_report_state(data, earn_date, days, now_et)
        _rw_phrase = _rw.get("phrase") if _rw is not None else None
        if _rw_phrase and not _report_window.pre_report_applies(_rw):
            # OUT / CLOSED: the earnings-week rule is over for today (as it reads tomorrow).
            # A Watch with the owner's phrase: no trim, no trigger, no U6 / fold carriers (the
            # merge and the fold must not turn it back into a trim or drop it beside an Act sell).
            _rf_line = _revision_flag.flag_line(_revision_flag.read(data))
            items.append({
                "priority": "low",
                "icon":     "📅",
                "ticker":   ticker,
                "headline": _report_date_once.brief_headline(
                    label, earn_date, _rw_phrase, weight, ahead=bool(_rw and _rw.get("ahead"))),
                "action":   {"type": "WATCH"},
                "why":      f"{_rw_phrase[:1].upper() + _rw_phrase[1:]}. {_report_window.NO_LONGER_APPLIES}",
                "trigger":  "",
                "weight":   weight,
                "report_window": _rw["state"],
                "report_phrase": _rw_phrase,
                **({"revision_flag_line": _rf_line} if _rf_line else {}),
            })
            continue
        _deadline = _report_window.deadline_text(_rw) if _rw is not None else "before the report"
        _edec = _trim_sizing.earnings_week_decision(weight, _n_pos, shares_raw)
        _floor = _edec["floor_pct"] if _edec is not None else _overweight_floor
        # Finding #23: the Trigger line looks at the stop, same decision as
        # the 🔔 Playbook (earnings_stop_cover). None gap stays None.
        _esc_sector = str(pm["Sector"].iloc[0]) if "Sector" in pm.columns else "Other"
        _esc_gap = _f(pm["Gap to Stop (%)"].iloc[0], None) if "Gap to Stop (%)" in pm.columns else None
        _esc_rm = (data or {}).get("risk_metrics")
        _esc_est = _esc.estimate_earnings_move(
            _esc_rm if isinstance(_esc_rm, dict) else {}, _esc_sector)
        _esc_state = _esc.stop_cover_state(_esc_gap, _esc_est)
        if _edec is not None and _edec["trim_shares"] >= 1:
            trim_shares  = _edec["trim_shares"]
            trim_dollars = round(trim_shares * price, 0)
            action = {
                "type":           "TRIM_TO_TARGET",
                "trim_shares":    trim_shares,
                "trim_dollars":   trim_dollars,
                "from_weight":    weight,
                "target_weight":  _edec["target_pct"],
                # R4 C8: the floored share count lands above the target; same book as
                # earnings_week_decision sized (shares_raw, weight, trim_shares).
                "landing_weight": _trim_landing.landing_weight(
                    shares_raw, weight, trim_shares),
                "reason_key":     "earnings",
            }
            if _rw_phrase:
                # #25: the state travels with the sized trim, so the fold's Act-card text and
                # `app._fmt_action` word it the same way (OPEN deadline / MAYBE condition).
                action["report_state"] = _rw["state"]
                if _rw["state"] == _report_window.MAYBE:
                    action["report_conditional"] = True
                    action["report_phrase"] = _rw_phrase
            if _edec["basis"] == "standing_in_window":
                why = (
                    f"Weight {weight:.1f}% is at or under your {_floor:.1f}% "
                    f"position-count-adjusted earnings-week line (N={_n_pos} positions) "
                    f"but over the {SINGLE_NAME_TRIM_TRIGGER:.0f}% single-name trigger, "
                    f"so the standing trim to {SINGLE_NAME_CEILING:.0f}% applies "
                    f"{_deadline}: earnings week never sizes looser than the week before."
                )
            else:
                why = (
                    f"Weight {weight:.1f}% × binary earnings risk above your "
                    f"{_floor:.1f}% position-count-adjusted threshold "
                    f"(N={_n_pos} positions). Trim to size-down the binary event exposure."
                )
            if _rw is not None and _rw["state"] == _report_window.MAYBE:
                why = (
                    f"{_rw_phrase[:1].upper() + _rw_phrase[1:]}. "
                    + _report_window.conditional_trim_text(
                        f"trim {trim_shares} {'share' if trim_shares == 1 else 'shares'} "
                        "before the report")
                    + f" {why}"
                )
            trigger = _esc.brief_earnings_trigger(_esc_state, _esc_gap, _esc_est, trimmed=True)
        elif _edec is not None:
            action = {"type": "WATCH"}
            if _edec["basis"] == "standing_in_window":
                why = (
                    f"Weight {weight:.1f}% is over the {SINGLE_NAME_TRIM_TRIGGER:.0f}% "
                    f"single-name trigger by less than one share at today's price, "
                    f"so no trim is sized (N={_n_pos} positions)."
                )
            else:
                why = (
                    f"Weight {weight:.1f}% is over the {_floor:.1f}% "
                    f"position-count-adjusted line by less than one share at today's "
                    f"price, so no trim is sized (N={_n_pos} positions)."
                )
            trigger = _esc.brief_earnings_trigger(_esc_state, _esc_gap, _esc_est, trimmed=False)
        else:
            action = {"type": "WATCH"}
            if weight >= SINGLE_NAME_CEILING:
                why = (
                    f"Weight {weight:.1f}% is at or under the {_floor:.1f}% "
                    f"position-count-adjusted earnings-week line (N={_n_pos} positions), "
                    f"so the earnings-week rule sizes nothing {_deadline}; it is over the "
                    f"{SINGLE_NAME_CEILING:.0f}% single-name ceiling (standing work)."
                )
            else:
                why = (
                    f"Weight {weight:.1f}% within tolerance "
                    f"(≤ {_floor:.1f}% position-count-adjusted threshold, "
                    f"N={_n_pos} positions). Existing sizing already conservative for the binary risk."
                )
            trigger = _esc.brief_earnings_trigger(_esc_state, _esc_gap, _esc_est, trimmed=False)
        if _rw_phrase and action.get("type") == "WATCH" and _rw["state"] == _report_window.MAYBE:
            why = f"{_rw_phrase[:1].upper() + _rw_phrase[1:]}. {why}"      # a Watch has no trim to word
        if action.get("report_conditional") and str(ticker).upper() in _ss_conditional_tickers:
            continue      # the Sell-signal Act card already carries this name's MAYBE clause
        # U6 carriers: the Trigger this card gets if today's Act Today trim of the
        # name (from another section) covers it; the no-re-entry variant is for a
        # name sold on a low score. Read and dropped by brief_trim_merge.
        _u6_trig = _esc.brief_earnings_trigger(
            _esc_state, _esc_gap, _esc_est, trimmed=True)
        _u6_trig_nre = _esc.brief_earnings_trigger(
            _esc_state, _esc_gap, _esc_est, trimmed=True, reentry=False)
        # Rating-change Watch flag (shared rule/wording): its own field, never
        # appended to `why` (the Snapshot caps `why`), never changes the
        # action, sizing or priority.
        _rf_line = _revision_flag.flag_line(_revision_flag.read(data))
        items.append({
            "priority": ("medium" if days <= EARNINGS_CRITICAL_DAYS
                         or _report_window.ahead_pre_report(_rw) else "low"),
            "icon":     "📅",
            "ticker":   ticker,
            "headline": _report_date_once.brief_headline(
                label, earn_date, _rw_phrase, weight, ahead=bool(_rw and _rw.get("ahead"))),
            "action":   action,
            "why":      why,
            "trigger":  trigger,
            "weight":   weight,
            **({"report_window": _rw["state"], "report_phrase": _rw_phrase} if _rw_phrase else {}),
            **({"revision_flag_line": _rf_line} if _rf_line else {}),
            "_u6_kind": "earnings",
            "_u6_trigger_trimmed": _u6_trig,
            "_u6_trigger_trimmed_no_reentry": _u6_trig_nre,
            **({act_trim_fold.FOLD_KEY: str(ticker).upper(), "_fold_label": label}
               if str(ticker).upper() in _fold_tickers else {}),
        })

    # 2b — Single-name concentration (A4 C3b-1; owner T2 2026-12-21, Q1 2026-12-22): a held name
    # strictly above SINGLE_NAME_TRIM_TRIGGER is trimmed back to SINGLE_NAME_CEILING outside
    # earnings week (the earnings section above owns the name inside it), whatever its gain or
    # score. `concentration_trim` decides and sizes it from current holdings (so it nets a logged
    # sale itself); the same-name merges (`act_trim_fold`, `brief_trim_merge`) settle it with the
    # other trims. A failure leaves no card and never raises into the caller's retry loop.
    try:
        items += concentration_trim.review_items(
            port_df,
            _trim_sizing.earnings_days_by_ticker(held_data, today, now_et=now_et),
            full_exit=_full_exit_tickers, fold_tickers=_fold_tickers,
            now_et=now_et or _market_time.now_et())
    except Exception as _conc_e:   # noqa: BLE001 - no card, never a Brief fault
        _log.warning("single-name concentration trim failed, no card: %s: %s",
                     type(_conc_e).__name__, _conc_e)

    # 3 — Weak large positions (weight ≥ LARGE_POSITION_WEIGHT_PCT, Score < WEAK_CONVICTION_SCORE)
    # Action: trim to WEAK_LARGE_TRIM_TO_PCT (below re-flag threshold).
    # Alternatives are wired in by the renderer (app.py has access to new_picks/add_positions).
    for _, row in port_df.iterrows():
        weight = _f(row.get("Weight (%)"))
        score  = _f(row.get("Score"))
        if not bool(row.get("Score Available", True)):
            # Score is fabricated-neutral withheld (fundamentals unavailable
            # from any provider — a fund/ETF or a stock mid-data-outage; see
            # portfolio.build_portfolio_df). _f() coerces the withheld NaN
            # Score to 0.0, which would otherwise ALWAYS satisfy
            # `score < WEAK_CONVICTION_SCORE` below and fire a false
            # "weak conviction, trim" card off a number nobody measured.
            # Fail-open default True: a legacy row missing this column
            # entirely (before this flag existed) must not be skipped.
            continue
        if not (weight >= LARGE_POSITION_WEIGHT_PCT and score < WEAK_CONVICTION_SCORE):
            continue
        ticker = str(row["Ticker"])
        price  = _f(row.get("Price"))
        _shares_raw = _trim_sizing.exact_shares(row)
        _sized = portfolio_value > 0 and price > 0 and _shares_raw > 0
        if _sized:
            # Floored whole shares (owner 2026-10-23: never round a sub-share
            # excess up to 1); dollars reconciled to N x price.
            trim_shares  = _trim_sizing.shares_to_trim(
                _shares_raw, weight, WEAK_LARGE_TRIM_TO_PCT)
            trim_dollars = round(trim_shares * price, 0)
        else:
            trim_dollars, trim_shares = 0, 0
        if ticker.upper() in _full_exit_tickers:
            # A full exit for this name is already in Act Today: it sells the whole
            # position, so this weak-large card is dropped. A partial reduce (a floor or
            # an unsized Sell) is folded instead: the card is built and tagged below.
            continue
        _fold_tag = ({act_trim_fold.FOLD_KEY: ticker.upper()}
                     if ticker.upper() in _fold_tickers else {})
        if trim_shares < 1:
            # No whole-share trim can be sized (price / portfolio value
            # unavailable, or the excess is under one share at today's price):
            # say that instead of a 0-share trade.
            _wl_why_tail = (
                f"The weight is over the {WEAK_LARGE_TRIM_TO_PCT:.1f}% "
                "target by less than one share at today's price, so no trim is sized."
                if _sized else
                "The share count, price or portfolio value is unavailable, so no trim can be sized."
            )
            _wl_trigger = (
                "No trade sized today — re-check if the weight grows or the score falls into Sell."
                if _sized else
                "No trade sized — re-check once prices and portfolio value load."
            )
            items.append({
                "priority": "medium",
                "icon":     "🔍",
                "ticker":   ticker,
                "headline": f"large weak holding — {weight:.1f}% weight, score {composite_score_text(score, WEAK_CONVICTION_SCORE)}/100",
                "action":   {"type": "WATCH"},
                "why": (
                    f"Weight {weight:.1f}% ≥ {LARGE_POSITION_WEIGHT_PCT:.0f}% AND score "
                    f"{composite_score_text(score, WEAK_CONVICTION_SCORE)} < {WEAK_CONVICTION_SCORE} — a large position with weak "
                    f"conviction. {_wl_why_tail}"
                ),
                "trigger": _wl_trigger,
                "weight":  weight,
                "_u6_kind": "weak_large",
                "_u6_score": score,
                **_fold_tag,
            })
            continue
        items.append({
            "priority": "medium",
            "icon":     "🔍",
            "ticker":   ticker,
            "headline": f"large weak holding — {weight:.1f}% weight, score {composite_score_text(score, WEAK_CONVICTION_SCORE)}/100",
            "action":   {
                "type":          "TRIM_TO_TARGET",
                "trim_shares":   trim_shares,
                "trim_dollars":  trim_dollars,
                "from_weight":   weight,
                "target_weight": WEAK_LARGE_TRIM_TO_PCT,
                # R4 C8: the floored share count lands above the target; same book
                # shares_to_trim sized (_shares_raw, weight, trim_shares).
                "landing_weight": _trim_landing.landing_weight(
                    _shares_raw, weight, trim_shares),
                "reason_key":    "weak_large",
            },
            "why": (
                f"Weight {weight:.1f}% ≥ {LARGE_POSITION_WEIGHT_PCT:.0f}% AND score "
                f"{composite_score_text(score, WEAK_CONVICTION_SCORE)} < {WEAK_CONVICTION_SCORE} "
                "— a large position with weak "
                "conviction. Free capital for higher-conviction names."
            ),
            "trigger": f"Already flagged — act {_act_window.act_by_phrase(_market_time.now_et())}, don't wait.",
            "weight":  weight,
            "_u6_kind": "weak_large",
            "_u6_score": score,
            **_fold_tag,
        })

    # 4 — Warning news on held positions: any in-window headline ≤ NEWS_SENTIMENT_WARN on a
    #     held name without an Act Today card (held_news_check.warning_news_by_ticker, D-C)
    # Always WATCH — one negative headline below critical threshold doesn't warrant a
    # quantitative action. Trigger condition tells the user what would escalate.
    # Tickers already carrying an ACTIONABLE card — in Act Today, OR a stop /
    # trim ACT in the Review blocks above. A negative-news WATCH for them is
    # redundant: its only escalation is "tighten stop on this position", which
    # is moot when the position is already being acted on (NVDA had a raise-stop
    # ACT and a news WATCH). Earnings WATCH (a distinct scheduled catalyst, e.g.
    # AVGO) is type "WATCH", so it does NOT suppress — genuinely different items
    # still coexist; only same-dimension/redundant info is collapsed.
    #
    # B2 C1 (DetWatchSilencesNews): a deterioration Watch ("Not an action yet") is not an
    # ACTIONABLE card, so it must not silence the name's negative-news Watch. A name whose only
    # silencer is a DETERIORATION_WATCH (`_det_only`) is taken out of the exclusion; its headline
    # is held in `_det_news_pending` and folded onto that Watch after the macro trim and U6 have
    # run (below), so a card that is added later still silences it (one card per name, owner
    # 2026-12-09). A TIGHTEN_ONLY, TRIM or macro trim on the name keeps silencing the news.
    # "NONE" fix: a ticker-less item contributes no name.
    _wt = risk_off_pool._WATCH_TYPES
    _det_names = {
        str(it.get("ticker") or "").upper() for it in items
        if _action_dict(it).get("type") == "DETERIORATION_WATCH"
    }
    _non_watch_names = {
        str(it.get("ticker") or "").upper() for it in items
        if _action_dict(it).get("type") not in _wt
    }
    _det_only = _det_names - set(_act_sell_tickers) - _non_watch_names - {""}
    _actioned = (set(_act_sell_tickers) | {
        str(it.get("ticker") or "").upper() for it in items
        if _action_dict(it).get("type") != "WATCH"
    }) - _det_only - {""}
    _det_news_pending: dict = {}
    if news_window_start_ts is None or news_window_label is None:
        _nw = held_news_check.news_window_start(today)
        news_window_start_ts = _nw.timestamp()
        news_window_label = held_news_check.window_label(_nw)
    _warn = held_news_check.warning_news_by_ticker(
        news_items or [], held_tickers, news_window_start_ts, exclude=_actioned)
    for ticker, _w in _warn.items():
        _item = _w["item"]
        sent = _item.get("compound", 0)
        n_neg = _w["n_negative"]
        need = max(1, NEWS_CRITICAL_MIN_HEADLINES - _w["n_act_qualifying"])
        headline_text = (_item.get("title") or _item.get("headline") or "news")[:80]
        if str(ticker).upper() in _det_only:
            _det_news_pending[str(ticker).upper()] = {
                "headline": str(_item.get("title") or _item.get("headline") or "news")[:140],
                "note_headline": headline_text,
                "compound": _f(sent), "n_negative": n_neg, "window_label": news_window_label,
            }
            continue
        _lead = (
            f"One negative headline since {news_window_label} (sentiment {sent:+.2f})."
            if n_neg == 1 else
            f"{n_neg} negative headlines since {news_window_label} (worst {sent:+.2f})."
        )
        items.append({
            "priority": "low",
            "icon":     "📰",
            "ticker":   ticker,
            "watch_kind": "news",   # discriminator: a negative-news WATCH (vs an earnings/scheduled WATCH)
            "headline": (
                f"negative headline{'s' if n_neg != 1 else ''} since "
                f"{news_window_label} (worst {sent:+.2f}): \"{headline_text}\""
            ),
            "action":   {"type": "WATCH"},
            "why":      f"{_lead} Not enough alone for an Act Today card — wait for confirmation.",
            "trigger":  (
                f"{need} more tier-1/2 headline{'s' if need != 1 else ''} at or below "
                f"{NEWS_SENTIMENT_CRITICAL:+.2f} since {news_window_label} "
                "→ Act Today critical news."
            ),
            "weight":   0,
            "news_headline": str(_item.get("title") or _item.get("headline") or "news")[:140],
            "news_compound": _f(sent),
            # Structured, so a consumer (the add card's "Also in Review" note)
            # never parses the headline prose.
            "news_n_negative": n_neg,
            "news_window_label": news_window_label,
        })

    # BriefSkipSizeBlind: settle the tagged Review trims on names under a PARTIAL Act
    # reduce into that Act card's `min_trim` (the largest sale wins), before U6 so the
    # merge sees one sell per name. Q7: the deterioration TRIM floor that `_act_today`
    # drops under a Sell rides along as a candidate. On any failure every Review trim
    # is kept (carriers stripped), so every sell stays visible.
    _fold_extra: dict = {}
    try:
        for _ft in sorted(_fold_tickers):
            _fa = act_trim_fold.act_item_for(act_today, _ft)
            if _fa is None or _fa.get("kind") != "sell_signal":
                continue
            _fd = next((d for d in (deterioration or [])
                        if d.get("tier") == "TRIM"
                        and str(d.get("ticker", "")).upper() == _ft), None)
            if _fd is None:
                continue
            _fd_sh = _f(_fd.get("shares"))
            _fd_n = _trim_sizing.fraction_trim_shares(_fd_sh, DETERIORATION_TRIM_SUGGESTED_PCT)
            if not (_fd_sh > 0 and _fd_n >= 1):
                continue
            # FixedPctTrimRepeatsAfterLog C1: the floor is the same 25%, netted against today's
            # logged sales. DONE drops it (the Sell card stands alone), REST sizes the shares
            # still left and carries the sale count so the fold text names the rest.
            # C2: counted since the name's last high (`peak_session`), C1 when no pace is wired.
            _fd_net = (fixed_trim_pace.net(fixed_trim, _ft, _fd_sh,
                                           DETERIORATION_TRIM_SUGGESTED_PCT,
                                           _fd.get("peak_session"),
                                           fixed_trim_session.KIND_DETERIORATION)
                       if fixed_trim is not None else None)
            _fd_state = _fd_net["state"] if _fd_net is not None else fixed_trim_session.FRESH
            if _fd_state in (fixed_trim_session.DONE, fixed_trim_session.DONE_UNKNOWN):
                continue
            if _fd_state == fixed_trim_session.REST:
                _fd_n = _fd_net["trim_shares"]
            _fd_px = _fd.get("price")
            if not (isinstance(_fd_px, (int, float)) and math.isfinite(_fd_px) and _fd_px > 0):
                _fpr = _port_rows(port_df, _ft)
                _fd_px = _f(_fpr["Price"].iloc[0], None) if not _fpr.empty else None
            # B-F (FixedFloorUnreadNoRider): the floor's own "if you already sold" rider (the split
            # rider when the net carries one, else the unread rider for an unreadable journal), so
            # a floor that wins the fold puts it on the Act card (`act_trim_fold` reads it).
            _fd_rider = None
            if _fd_net is not None:
                _fd_rider = _fd_net.get("rider")
                if not _fd_rider and _fd_state == fixed_trim_session.UNREAD:
                    _fd_rider = fixed_trim_session.unread_rider(_ft, _fd_net["when"])
            _fold_extra[_ft] = [{
                "reason_key": "deterioration_floor",
                "trim_shares": _fd_n,
                **({fixed_trim_session.RIDER_KEY: _fd_rider} if _fd_rider else {}),
                # No price, or a Price of 0, gives no dollar figure (R4 C7: it read 0.0).
                "trim_dollars": (round(_fd_n * _fd_px, 0)
                                 if _fd_px is not None and math.isfinite(_fd_px)
                                 and _fd_px > 0 else None),
                "from_weight": _fd.get("weight_pct"),
                "target_weight": None,
                "_fold_dd": _fd.get("dd_from_peak_pct"),
                **({"_fold_rest_sold": _fd_net["sold"], "_fold_rest_when": _fd_net["when"]}
                   if _fd_state == fixed_trim_session.REST else {}),
            }]
        items, _fold_payloads, _fold_riders, _fold_covers = act_trim_fold.fold_full(
            items, act_today, extra_candidates=_fold_extra)
    except Exception as _e:  # noqa: BLE001 — fail toward showing every sell
        _log.warning("brief act-trim fold failed, keeping every Review trim: %s: %s",
                     type(_e).__name__, _e)
        items = act_trim_fold.strip_carriers(items)
        _fold_payloads = {}
        _fold_riders = {}
        _fold_covers = frozenset()
    for _ft, _fp in _fold_payloads.items():
        act_trim_fold.apply_payload(act_trim_fold.act_item_for(act_today, _ft), _fp)
    # R4 C7: a dropped earnings card's Trigger / rating-change line ride on the Act card.
    for _ft, _fr in _fold_riders.items():
        act_trim_fold.apply_rider(act_trim_fold.act_item_for(act_today, _ft), _fr)
    # A6 C1c: an Act card whose sale also settles a book-rule trim is book-level after a trade.
    for _ft in _fold_covers:
        act_trim_fold.apply_covers_book(act_trim_fold.act_item_for(act_today, _ft))

    # 5 — Upcoming macro events (1–3 days)
    # Action policy:
    #   - Compute user's exposure to affected sectors from port_df.
    #   - If exposure > MACRO_AFFECTED_TRIM_THRESHOLD_PCT → recommend trimming
    #     the lowest-conviction holding in the affected sectors (the largest
    #     one when no affected score is measured -- audit B-M6) by
    #     MACRO_AFFECTED_TRIM_REDUCTION_PP percentage points of portfolio.
    #   - Else → WATCH (exposure within tolerance).
    # Brief consolidation C3 (MacroTrimDefer, owner 2026-11-27): this section runs
    # AFTER the BriefSkipSizeBlind fold above, so the Act cover it reads already
    # carries a folded `min_trim`, and `macro_trim_target.pick` passes a name over
    # only when today's Act Today call sells at least as much of it as the trim
    # would (the card names each name it passed over).
    _macro_cover = act_sell_cover.sell_cover_summary(act_today, [])
    for ev in (macro_events or []):
        ev_date = ev.get("date")
        if not ev_date or ev.get("impact") != MC_HIGH:
            continue
        days = _days_until(ev_date, today)
        if days is None or not (1 <= days <= MACRO_IMMINENT_DAYS):
            continue

        # Compute user's exposure to the event's affected sectors.
        ev_affected_sectors = set(_aff_sectors(ev.get("category", "")))
        if "__ALL__" in ev_affected_sectors:
            # Event affects everything — exposure check is "all your equity."
            exposure_pct = 100.0
            sector_rows  = port_df.copy()
        else:
            sector_rows  = port_df[port_df["Sector"].isin(ev_affected_sectors)] if not port_df.empty else port_df
            exposure_pct = _f(sector_rows["Weight (%)"].sum()) if not sector_rows.empty else 0.0

        affected_tickers_str = _affected_text(ev.get("affected_tickers", [])) or "macro-sensitive"
        playbook = ev.get("playbook_note") or ""

        # Broad macro print (NFP / CPI / Fed) — the affected sectors cover most
        # of the book, so a bounded single-name trim wouldn't meaningfully cut
        # the exposure; it just reads as pre-event churn (§2B). Downgrade to a
        # "hold through, mind your stops" awareness WATCH. The sized trim is
        # reserved for sector-CONCENTRATED events below.
        _is_broad = exposure_pct >= MACRO_BROAD_EXPOSURE_PCT

        # Pick the trim target. A name already being SOLD in full (or by at least
        # the trim's own size) in Act Today is passed over; any other Act card on
        # the name (critical news, premortem, the sector card's attribution, a
        # smaller sell) leaves it eligible, and the trim says so. If the pick
        # itself raises, no trim is shown and the card says it couldn't be sized.
        _pick = None
        _pick_failed = False
        # B2 C2 (MacroAff leg 2): the pieces of the card's wording `macro_affected.
        # refresh_after_recovery` re-reads when a stop breach it counted as a sale recovers live.
        _m_why_base = None
        _m_skipped = None
        _m_beside = ""
        _m_all_covered = None
        # S3: this event's one trim, net of the sales already logged in its window.
        _pn = {"state": macro_trim_pace.FRESH}
        _pace_done = False
        if (not _is_broad and exposure_pct > MACRO_AFFECTED_TRIM_THRESHOLD_PCT
                and not sector_rows.empty and portfolio_value > 0):
            if macro_trades is not None or macro_trades_unread:
                _pn = macro_trim_pace.net(
                    MACRO_AFFECTED_TRIM_REDUCTION_PP, portfolio_value,
                    None if macro_trades_unread else macro_trim_pace.sales_in_window(
                        macro_trades, ev_date, today, ev_affected_sectors,
                        macro_trim_pace.held_sector_map(port_df)))
            _pace_done = _pn["state"] == macro_trim_pace.DONE
            try:
                _pick = None if _pace_done else macro_trim_target.pick(
                    _macro_trim_rows(sector_rows), _macro_cover, portfolio_value,
                    exclude=macro_exclude or (),
                    reduction_pp=(_pn["remaining_pp"]
                                  if _pn["state"] == macro_trim_pace.REST else None))
            except Exception as _e:  # noqa: BLE001 — fail toward no trade, said out loud
                _log.warning("brief macro trim target failed: %s: %s",
                             type(_e).__name__, _e)
                _pick_failed = True

        if _is_broad:
            action = {
                "type":          "WATCH",
                "from_exposure": exposure_pct,
                "threshold":     MACRO_AFFECTED_TRIM_THRESHOLD_PCT,
                "broad":         True,
            }
            why = (
                f"This event touches {exposure_pct:.0f}% of your portfolio — a broad "
                "macro print, not a sector-specific shock. A token single-name trim "
                "wouldn't materially reduce that exposure, so no pre-event trim is "
                "sized; your stops stay in place. Sized de-risking is reserved for "
                "events that hit a concentrated sector you can actually prune."
            )
        elif _pace_done:
            # S3: the sales logged in the event's window already cover its one trim.
            action = {
                "type":          "WATCH",
                "from_exposure": exposure_pct,
                "threshold":     MACRO_AFFECTED_TRIM_THRESHOLD_PCT,
                "pace":          "done",
            }
            why = macro_trim_pace.done_why(
                _pn, MACRO_AFFECTED_TRIM_REDUCTION_PP,
                f"{ev.get('event', 'Macro event')} ({ev_date})")
        elif _pick is not None and _pick["target"] is not None:
            # The weakest affected name not already sold in Act Today (or, with no
            # measured score among them, the largest -- see macro_trim_target).
            # 2026-10-11 audit B-M6: rank ONLY measured scores. A withheld
            # score is NaN (fundamentals unavailable -- see
            # portfolio.build_portfolio_df's "Score Available"). With no
            # measured name the trim still fires (protection must not go
            # quiet mid-outage, same posture as the H3 concentration card),
            # on the LARGEST affected position, and says why (owner decision
            # 2026-10-12).
            _conviction_unmeasured = _pick["conviction_unmeasured"]
            weakest     = _pick["target"]
            weak_ticker = str(weakest["ticker"])
            weak_score  = None if _conviction_unmeasured else _f(weakest["score"])
            weak_price  = _f(weakest["price"])
            # Trim by MACRO_AFFECTED_TRIM_REDUCTION_PP percentage points of portfolio,
            # capped at the position's own weight, floored to whole shares, dollars
            # reconciled to shares x price (macro_trim_target.size_trim).
            reduction_pp = _pick["sizing"]["reduction_pp"]
            trim_dollars = _pick["sizing"]["trim_dollars"]
            trim_shares  = _pick["sizing"]["trim_shares"]
            new_exposure = max(0.0, exposure_pct - reduction_pp)
            if _pn["state"] == macro_trim_pace.REST and weak_price > 0 and trim_shares < 1:
                # S3: what is left of the event's one trim is under one share of the pick: no
                # trim is sized, and the line says what is left (the sales do not "cover" it).
                action = {
                    "type":          "WATCH",
                    "from_exposure": exposure_pct,
                    "threshold":     MACRO_AFFECTED_TRIM_THRESHOLD_PCT,
                    "pace":          "done",
                }
                why = macro_trim_pace.rest_under_share_why(
                    _pn, MACRO_AFFECTED_TRIM_REDUCTION_PP,
                    f"{ev.get('event', 'Macro event')} ({ev_date})",
                    weak_ticker, weak_price)
            elif weak_price <= 0 or trim_shares < 1:
                # No whole-share trim can be sized (price unavailable, or the
                # target trim is under one share): WATCH, never a 0-share trade.
                # (Two `$` in `why` are safe: the Review card is ONE raw-HTML
                # block (starts with <div, no blank lines), so Streamlit does
                # no `$...$` math parsing inside it. `util.safe_html` itself
                # leaves `$` alone.)
                action = {
                    "type":          "WATCH",
                    "from_exposure": exposure_pct,
                    "threshold":     MACRO_AFFECTED_TRIM_THRESHOLD_PCT,
                }
                if weak_price <= 0:
                    why = (
                        f"Affected-sector exposure {exposure_pct:.1f}% > "
                        f"{MACRO_AFFECTED_TRIM_THRESHOLD_PCT:.0f}% trim threshold, but "
                        f"{weak_ticker}'s price is unavailable, so no trim can be "
                        "sized. Re-check once prices load."
                    )
                else:
                    _one_share_pp = weak_price / portfolio_value * 100
                    why = (
                        f"Affected-sector exposure {exposure_pct:.1f}% > "
                        f"{MACRO_AFFECTED_TRIM_THRESHOLD_PCT:.0f}% trim threshold, but the "
                        f"{reduction_pp:g}pp trim (≈${trim_dollars:,.0f}) "
                        f"is under one share of {weak_ticker} (≈${weak_price:,.0f}/share), so "
                        f"no trim is sized; the smallest real trim is 1 share ≈ "
                        f"{_one_share_pp:.1f}% of the book."
                    )
            else:
                action = {
                    "type":           "PROTECTIVE_TRIM",
                    "trim_ticker":    weak_ticker,
                    "trim_shares":    trim_shares,
                    "trim_dollars":   trim_dollars,
                    "from_exposure":  exposure_pct,
                    "to_exposure":    new_exposure,
                    "reduction_pp":   reduction_pp,
                    "weakest_score":  weak_score,
                    "conviction_unmeasured": _conviction_unmeasured,
                }
                why = (
                    f"Affected-sector exposure {exposure_pct:.1f}% > "
                    f"{MACRO_AFFECTED_TRIM_THRESHOLD_PCT:.0f}% trim threshold. "
                    + (
                        "Conviction is unmeasured for every affected holding not "
                        "already sold in today's Act Today call (fundamentals "
                        "unavailable), so the weakest name can't be ranked — "
                        "trimming the largest remaining affected position instead."
                        if _conviction_unmeasured else
                        "Trimming weakest holding first preserves higher-conviction names."
                    )
                )
                # Say which names were passed over (their Act sale already covers
                # this trim) and, if the target is itself sold in Act Today but not
                # by enough, how the two sales relate (macro_trim_target wording).
                _extra = [macro_trim_target.skipped_sentence(_s["ticker"], _s["reason"])
                          for _s in _pick["skipped_ahead"]]
                _beside = act_sell_cover.beside_note(
                    _pick["beside"], weak_ticker, "pre-event trim")
                _m_why_base = why
                _m_skipped = [{"ticker": str(_s["ticker"]), "reason": _s["reason"],
                               "trim_shares": _pick["sizes"].get(str(_s["ticker"]).strip().upper())}
                              for _s in _pick["skipped_ahead"]]
                _m_beside = _beside or ""
                if _beside:
                    _extra.append(_beside)
                if _extra:
                    why = why + " " + " ".join(_extra)
                # S3: said LAST, so `macro_affected._rewrite_trim_why` (which re-reads the text
                # up to the beside sentence) keeps it on a recovery.
                if _pn["state"] == macro_trim_pace.REST:
                    action["pace"] = "rest"
                    action["pace_sold_dollars"] = _pn["sold_dollars"]
                    why = why + " " + macro_trim_pace.rest_sentence(
                        _pn, MACRO_AFFECTED_TRIM_REDUCTION_PP)
                elif _pn["state"] == macro_trim_pace.UNREAD:
                    why = why + " " + macro_trim_pace.unread_rider(
                        MACRO_AFFECTED_TRIM_REDUCTION_PP, _pn.get("target_dollars"),
                        macro_trim_pace.window_start(ev_date))
        elif _pick is not None and _pick["all_covered"]:
            # Over threshold, but every affected holding already has an Act Today
            # sale at least as large as this trim — defer to those instead of
            # issuing a second sale on the same name.
            action = {
                "type":          "WATCH",
                "from_exposure": exposure_pct,
                "threshold":     MACRO_AFFECTED_TRIM_THRESHOLD_PCT,
            }
            _m_names = sorted(str(t) for t in sector_rows["Ticker"])
            why = macro_trim_target.all_covered_why(exposure_pct, _affected_text(_m_names))
            _m_all_covered = {"exposure_pct": exposure_pct, "names": _m_names,
                              "trim_shares": dict(_pick["sizes"])}
        elif _pick_failed:
            action = {
                "type":          "WATCH",
                "from_exposure": exposure_pct,
                "threshold":     MACRO_AFFECTED_TRIM_THRESHOLD_PCT,
            }
            why = (
                f"Affected-sector exposure {exposure_pct:.1f}% > "
                f"{MACRO_AFFECTED_TRIM_THRESHOLD_PCT:.0f}% trim threshold, but the "
                "pre-event trim couldn't be sized today, so none is shown."
            )
        else:
            action = {
                "type":          "WATCH",
                "from_exposure": exposure_pct,
                "threshold":     MACRO_AFFECTED_TRIM_THRESHOLD_PCT,
            }
            why = (
                f"Affected-sector exposure {exposure_pct:.1f}% ≤ "
                f"{MACRO_AFFECTED_TRIM_THRESHOLD_PCT:.0f}% trim threshold — within tolerance, "
                "no pre-event trim warranted."
            )

        _macro_item = {
            "priority": "low",
            "icon":     "🌐",
            "ticker":   None,
            "event":    ev.get("event", "Macro event"),
            "headline": (
                f"{ev.get('event','Macro event')} in {days}d ({ev_date}) · "
                f"affected: {affected_tickers_str}"
            ),  # rebuilt by _rewrite_macro_affected once the reduce set is final
            "action":   action,
            "why":      why,
            "trigger":  (
                playbook
                if playbook
                else _MACRO_TRIGGER_FALLBACK
            ),
            "weight":   None,
            # Full list kept (private keys, no watch_kind) so the outer builder
            # can drop names already carrying a reduce call and rebuild the
            # headline (MacroAff, `_rewrite_macro_affected`).
            "_affected_all": list(ev.get("affected_tickers", [])),
            "_headline_head": f"{ev.get('event','Macro event')} in {days}d ({ev_date})",
            "_u6_event_date": str(ev_date),
        }
        if _m_why_base is not None:
            _macro_item["_macro_why_base"] = _m_why_base
            _macro_item["_macro_skipped"] = _m_skipped
            _macro_item["_macro_beside"] = _m_beside
        if _m_all_covered is not None:
            _macro_item["_macro_all_covered"] = _m_all_covered
        items.append(_macro_item)

    # U6: one Act trim per name. The sections above size independently, so one
    # name can carry several Act trims (or an Act trim beside a Watch that says
    # "sizes nothing"); the largest sale by shares wins and the rest become
    # non-trade cards (brief_trim_merge). Runs before the news dedup so that sees
    # the final actioned set. On any failure the unmerged list is kept (every sell
    # stays visible), carriers stripped, and the failure is logged.
    try:
        items = brief_trim_merge.one_trim_per_name(items)
    except Exception as _e:  # noqa: BLE001 — fail toward showing every sell
        _log.warning("brief one-trim-per-name merge failed, keeping the unmerged "
                     "Review list: %s: %s", type(_e).__name__, _e)
        items = brief_trim_merge.strip_carriers(items)

    # Final-pass news-WATCH dedup. The inline check above suppresses a
    # negative-news WATCH for any ticker actioned by an EARLIER block or Act
    # Today. But the macro pre-event trim runs AFTER the news block and carries
    # its target in action.trim_ticker (the item-level ticker is None), so a
    # macro trim of a name that also has mild negative news would slip through
    # as a double-surface (MSFT: NFP "trim" in Act + news WATCH in Awareness).
    # Re-derive the full actioned set (incl. trim_ticker) and drop any redundant
    # negative-news WATCH. Only news-WATCH is removed (watch_kind=="news");
    # earnings/scheduled WATCHes are distinct catalysts and are preserved.
    _actioned_final = set(_act_sell_tickers)
    for _it in items:
        _ia = _it.get("action") or {}
        if _ia.get("type") == "WATCH":
            continue
        _itk = str(_it.get("ticker") or _ia.get("trim_ticker") or "").upper()
        if _itk:
            _actioned_final.add(_itk)
    items = [
        _it for _it in items
        if not (
            _it.get("watch_kind") == "news"
            and str(_it.get("ticker") or "").upper() in _actioned_final
        )
    ]

    # B2 C1 (DetWatchSilencesNews): fold the held negative headline onto the name's deterioration
    # Watch, unless a real silencer now exists. The silencers are recomputed here, from the final
    # list: every item that is not a Watch type (a TIGHTEN_ONLY, a Review trim, the macro
    # pre-event trim by `action.trim_ticker`), plus the Act Today sells. The Watch itself is not
    # one. The headline is stored in its own `det_news_*` keys, never `watch_kind="news"` (that
    # would make `is_news_only_card` / `brief_news_flags` treat the Watch as news-only and drop it
    # from the risk-off / Tune-up exclusion sets); the risk-off loop in `build_daily_briefing`
    # moves it onto a risk-off trim when one lands.
    if _det_news_pending:
        _real_silencers = set(_act_sell_tickers)
        for _it in items:
            _ia = _action_dict(_it)
            if _ia.get("type") in _wt:
                continue
            _itk = str(_it.get("ticker") or _ia.get("trim_ticker") or "").upper()
            if _itk:
                _real_silencers.add(_itk)
        for _it in items:
            _ia = _action_dict(_it)
            _itk = str(_it.get("ticker") or "").upper()
            _p = _det_news_pending.get(_itk)
            if (_ia.get("type") != "DETERIORATION_WATCH" or _p is None
                    or _itk in _real_silencers or "det_news_headline" in _it):
                continue
            _note = news_card_text.det_news_note(
                _p["note_headline"], _p["compound"], _p["n_negative"], _p["window_label"])
            _it["det_news_headline"] = _p["headline"]
            _it["det_news_compound"] = _p["compound"]
            _it["det_news_n_negative"] = _p["n_negative"]
            _it["det_news_window_label"] = _p["window_label"]
            _it["det_news_note"] = _note
            _it["why"] = f"{str(_it.get('why') or '').strip()} {_note}".strip()

    pri_order = {"medium": 0, "low": 1}
    items.sort(key=lambda x: (pri_order.get(x.get("priority","low"), 1), -(x.get("weight") or 0)))
    return items


# B2 C2: the "Affected" text builders live in `macro_affected` (build and `act_today_view` share
# one wording); these names stay for the call sites and tests that import them from here.
_affected_text = macro_affected.affected_text


_MACRO_TRIGGER_FALLBACK = (
    "Hawkish surprise → your stops are the exit plan, though a gap can open "
    "below one; dovish → reconsider adds."
)


_left_out_clause = macro_affected.left_out_clause


def _rewrite_macro_review_items(review: list[dict], reduced: set[str]) -> None:
    """MacroAff: rebuild the Monitoring macro item's headline from the affected
    list minus names already carrying a reduce call, in place.

    The card's own ``action.trim_ticker`` is kept (a pre-event trim card must
    name the name it trims). Review macro items are found by the private
    ``_affected_all`` key (review items carry no ``kind``)."""
    for it in review:
        if "_affected_all" not in it or "_headline_head" not in it:
            continue
        affected_all = it["_affected_all"] if isinstance(it["_affected_all"], list) else []
        if not affected_all:
            continue  # "macro-sensitive" headline — nothing to filter
        _act = it.get("action")
        own = str(_act.get("trim_ticker", "")).upper() if isinstance(_act, dict) else ""
        dropped = [t for t in affected_all
                   if str(t).upper() != own and str(t).upper() in reduced]
        # B2 C2: the names left off, kept so `act_today_view` can list one again when its
        # breach recovers live (`macro_affected.refresh_after_recovery`).
        it["_affected_dropped"] = dropped
        it["headline"] = macro_affected.review_headline(
            it["_headline_head"], affected_all, dropped)


def _rewrite_macro_affected(act: list[dict], reduced: set[str],
                            review: list[dict] | None = None) -> None:
    """Strip tickers already carrying an Act Today reduce card out of every
    macro item's "Affected" list, in place.

    A macro card's "Affected: GD, CRWD" restates names that already have their
    own SELL/TRIM card elsewhere in Act Today — read together, "hold through
    the print" for a ticker with a same-day mechanical stop-breach SELL looks
    like a contradictory second opinion rather than the same call (2026-07-29
    audit follow-up). `reduced` is the act+review set of names with a real sale,
    computed by the caller via `act_sell_cover.sell_cover_summary` (brief-
    consolidation C3: a sector-attribution card no longer counts).

    This is a deliberate enumeration-level trim, not a full single-surface
    dedup (memory feedback_single_surface_priority): macro exposure and a
    stock-specific stop-breach/trim are genuinely different dimensions, and a
    partially-trimmed name (e.g. review-origin TRIM_TO_TARGET) still holds a
    residual position that IS exposed to today's print. We drop it from the
    enumeration anyway because the card's own directive — "no new entries" —
    is moot for a name already being sold/trimmed, and the reduce card itself
    already carries the caution; the macro event's existence still surfaces
    via the card itself, only the restated ticker name is removed.
    """
    if review:
        _rewrite_macro_review_items(review, reduced)
    for it in act:
        if it.get("kind") != "macro":
            continue
        affected_all = it.get("_affected_all", [])
        if not affected_all:
            continue  # broad-market card ("Affected: broad market.") — nothing to filter
        dropped = [t for t in affected_all if str(t).upper() in reduced]
        category = it.get("_event_category", "Economic")
        it["_affected_dropped"] = dropped        # B2 C2: see `_rewrite_macro_review_items`
        it["why"] = macro_affected.act_why(category, affected_all, dropped)
        # `_act_today()`'s consolidation step already synthesized `reason` from
        # the original (unfiltered) directive+why for back-compat consumers
        # (quick_research, premarket movers) — keep it in sync so it can't
        # silently carry the stale, unfiltered ticker list.
        if it.get("reason"):
            it["reason"] = f"{it.get('directive', '')} {it['why']}".strip()


# ── Public API ─────────────────────────────────────────────────────────────────

def _breach_alternate_pass(port_df, alert_list, risk_recs, news_items, macro_events,
                           held_data, today, portfolio_value, act, deterioration,
                           premortem_triggers, news_ts, news_label, now_et=None, review=None,
                           fixed_trim=None, sell_signal_view=None,
                           macro_trades=None, macro_trades_unread=False):
    """BriefBreachRestore: T's other per-name calls with the breach rows skipped.

    fixed_trim (FixedPctTrimRepeatsAfterLog C1): the build's `fixed_trim_session.Ctx`, forked so
    this counterfactual re-run nets the same sold map (a followed deterioration / profit-lock trim
    stays done in the restored lists) without recording a second set of done names.

    A stop breach on T makes the main pass skip T's sell signal, deterioration EXIT / TRIM,
    critical news, risk card and every Review card. When the live price recovers,
    `act_today_view` demotes the breach and would show nothing on T. This second,
    counterfactual pass builds what a no-breach build would have said about each breached
    name, stored under `breach_alternates` ({T: {"act", "review"}}) for
    `breach_recovery.augment` alone to read: the raw act / review lists and every raw
    reader of them are never touched. Cross-name picks (the macro pre-event trim via
    `macro_exclude`, risk-off, the macro affected list, Grow Today, the Tune-up) stay as
    built (owner Q2).

    B1: for a CONDITIONAL ("watch the close") stop the alternates keep only the calls that stop
    hides (critical news, the deterioration WATCH, the news WATCH): its sell, EXIT / TRIM and
    earnings-week / weak-large trims are built beside it in the main pass
    (`breach_recovery.alternates_for(conditional=)`), so a recovery adds no duplicate. `act` /
    `review` are the FINAL lists (after the risk-off trims and the macro trim): a conditional
    name with a same-day sale there (`sold=`) gets its restored WATCHes marked `covered_by`, so a
    recovery never shows a plain "watching" Watch beside that trim.

    No second call when nothing is breached ({}); None when the pass raised (the main lists
    are unchanged, the view reports the names unchecked). Shared inputs (`port_df`,
    `held_data`, `deterioration`, `news_items`, `premortem_triggers`, `risk_recs`) are
    only read by `_act_today` / `_review_list`. `_review_list` DOES mutate its `act_today`
    argument's partial-reduce dict (the folded `min_trim`, `act_trim_fold`), but `act_alt` is a fresh list
    of fresh dicts, so the main Brief's items are not touched.
    """
    breach = breach_recovery.breach_tickers(act)
    if not breach:
        return {}
    # XcheckStraddleStop (S2b): no stop_disputes here: a dispute card's name is in `breach` and skipped; a demotable day-2 sale (DisputeGraceRepeats) restores its alternates on a recovery like any breach.
    _alt_ft = fixed_trim.fork() if isinstance(fixed_trim, fixed_trim_session.Ctx) else None
    try:
        act_alt = _act_today(
            port_df, alert_list, risk_recs, news_items, macro_events, today,
            deterioration=deterioration, premortem_triggers=premortem_triggers,
            news_window_start_ts=news_ts, news_window_label=news_label,
            skip_breach=breach, now_et=now_et, fixed_trim=_alt_ft,
            sell_signal_view=sell_signal_view)
        review_alt = _review_list(
            port_df, news_items, macro_events, held_data, today,
            portfolio_value=portfolio_value, act_today=act_alt,
            deterioration=deterioration, news_window_start_ts=news_ts,
            news_window_label=news_label, macro_exclude=breach, now_et=now_et,
            fixed_trim=_alt_ft, macro_trades=macro_trades,
            macro_trades_unread=macro_trades_unread)
        act_alt = fixed_trim_session.keep_riders(act_alt)
        review_alt = fixed_trim_session.keep_riders(review_alt)
        news_card_text.point_to_stop_card(act_alt, review_alt)
        _cond = conditional_exit.conditional_tickers(act)
        _cover = act_sell_cover.sell_cover_summary(act, review)
        _sold = frozenset(t for t in _cond if act_sell_cover.cover_for(_cover, t) is not None)
        return breach_recovery.alternates_for(
            breach, act_alt, review_alt, conditional=_cond, sold=_sold)
    except Exception as exc:
        _log.warning(
            "brief breach-alternate pass failed, nothing restorable on a recovery: %s: %s",
            type(exc).__name__, exc)
        return None


def build_daily_briefing(
    port_df,
    alert_list:      list,
    risk_recs:       list,
    news_items:      list,
    macro_events:    "list | None",
    held_data:       dict,
    scanner_results,
    portfolio_value: float,
    today:           date,
    market_context:  dict | None = None,
    grow_composites: dict | None = None,
    movers:          list | None = None,
    spy_df:          object | None = None,
    fragility:       dict | None = None,
    spy_trend_df:    object | None = None,
    vix_level:       float | None = None,
    winner_profile:  dict | None = None,
    trades_df:       object | None = None,
    net_capital:     float | None = None,
    etf_candidates:  list | None = None,
    cluster_add_blocks: dict | None = None,
    pair_add_blocks: dict | None = None,
    corr_unchecked: list | None = None,
    news_feed: dict | None = None,
    risk_coverage: dict | None = None,
    corr_coverage: dict | None = None,
    beta_fit: dict | None = None,
    scan_state: dict | None = None,
    trades_unread: bool = False,
    held_extra: "set | frozenset | None" = None,
    held_unread: "str | None" = None,
    split_flagged: set | None = None,
    trend_state: dict | None = None,
    corr_gate_wired: bool = False,
    concentration_recs: list | None = None,
    benchmark_stale: list | None = None,
    sell_inputs: dict | None = None,
    now_et=None,
    group_read: dict | None = None,
    risk_off_signals: object | None = None,
    risk_off_signals_unread: bool = False,
    price_check_for: object | None = None,
    stop_disputes: dict | None = None,
) -> dict:
    """
    Build a Start-Your-Day briefing synthesising all available intelligence.

    macro_events:    the macro calendar. ``[]`` = checked, none; ``None`` = the
                     calendar couldn't be read (buy-check C4m): Grow Today holds
                     the whole day (`macro_unread`); the protective cards read it
                     as no events (they stay).
    grow_composites: optional dict {ticker: load_all() result} pre-fetched for top
                     scanner picks so _grow_today can validate conviction using the
                     full composite score, not just the momentum scanner score.
    winner_profile:  optional personalized_discovery.build_winner_profile() output,
                     passed straight through to _grow_today (see its own docstring).
    trades_df:       optional full trade journal (db.load_trades()) — feeds
                     Pre-Commitment Enforcement (docs/plans/premortem-
                     enforcement.md); omitted or None degrades to no
                     premortem_triggered cards, never an error.
    net_capital:     optional (F-255) equity after margin debit, passed straight
                     through to _grow_today's SEPARATE net-capital sizing cap.
                     None (the default, and every caller before F-255) leaves
                     sizing byte-identical to the pre-F-255 output.
    etf_candidates:  optional (ETF-support Phase 2b) — passed straight through
                     to _grow_today's SEPARATE ETF new-pick candidate pool.
                     None (the default, and every caller before Phase 2b)
                     leaves new_picks/every other key byte-identical to the
                     pre-Phase-2b output.
    cluster_add_blocks: optional (G-25, docs/plans/cluster-add-gate.md) —
                     passed straight through to _grow_today's bull-day add
                     loop. None (the default, and every caller before
                     G-25) leaves every existing output byte-identical.
    pair_add_blocks: optional (G-26, owner decisions 2026-10-08) — passed
                     straight through to _grow_today's bull-day add loop,
                     checked BEFORE cluster_add_blocks. None (the default,
                     and every caller before G-26) leaves every existing
                     output byte-identical.
    corr_unchecked:  optional (disclosure-only G-25/G-26 follow-on,
                     docs/plans/pair-add-gate.md) — portfolio.
                     correlation_unchecked() output, passed straight through
                     to _grow_today, which carries it unchanged onto
                     grow_today["corr_unchecked"]. Never read in any
                     skip/suppress decision here or in _grow_today — pure
                     passthrough for a render-layer disclosure caption. None
                     (the default, and every caller before this follow-on)
                     leaves every existing output byte-identical.
    news_feed:       optional `news_feed.feed_state()` result (news-feed-restore
                     chunk 3b). Disclosure-only: never read by any gate here.
                     When it shows an outage, or a partial line for ANY unavailable
                     name (one to four names are named; five or more are counted),
                     the result gains `news_feed_disclosure` ({"level", "text"}) for
                     the Home banner; otherwise (None, or no unavailable name) the key
                     is absent and the output is byte-identical to a build without it.
    risk_coverage:   optional (RiskListwiseYoung C4) the `coverage` dict of the
                     same book-risk build `fragility` came from; read only to
                     word the `risk_off_unchecked` disclosure. Never read by a
                     gate. None (the default) leaves the note's coverage clause out.
    corr_coverage:   optional (CorrYoung C3b) `portfolio.correlation_coverage()`
                     of the same matrix `cluster_add_blocks` / `pair_add_blocks`
                     came from, passed straight through to _grow_today, which
                     reads only its `left_out` list (the Q2 add hold). None (the
                     default, and the cron) leaves every output byte-identical.
    beta_fit:        optional (beta-gate C2, G-06 on Grow Today)
                     {"portfolio_beta": float | None, "fit_state": dict}, passed
                     straight through to _grow_today (see its docstring). None
                     (the default: not wired, tests only) skips every beta check.
    scan_state:      optional (beta-gate C3, ScanCacheAnyAge) a
                     `scan_freshness.decide` result, passed straight through to
                     _grow_today (see its docstring): anything but "fresh" holds
                     the saved scan's picks and movers (listed unsized as leads,
                     `scan_hold` carries the banner). None (the default: not
                     wired, tests only) changes nothing.
    trades_unread:   optional (buy-check C5 chunk B, SoldTodayLeak) True when the
                     caller's strict read of the trade journal failed. Grow Today
                     then holds the whole day (`entry_hold.check == "trades_unread"`).
                     Independent of `trades_df`: a `trades_df` that is not None but
                     can't be parsed (`sold_today.tickers_sold_on` returns None) is
                     treated as unread too. `trades_df=None` with `trades_unread=False`
                     (every caller before C5 and the tests) changes nothing.
    held_extra / held_unread: optional (WatchlistHeldSetIgnoresBroker B-b), passed to
                     `_grow_today` (see there): the full held-for-new-buys set (journal holdings,
                     today's logged buys, Robinhood-only names), or the reason it couldn't be built
                     (Grow Today then holds the whole day). Both None (every caller before this
                     build and the tests) changes nothing.

    split_flagged:   optional (sell-cards Batch 3, SplitFlagApp) tickers whose stored
                     cost basis is unreliable (an unaccounted stock split that 🏠 Home's
                     detector found and the owner hasn't dismissed). Passed to
                     `deterioration_signals`, which withholds every deterioration tier for
                     them (finding D1); the result's `split_withheld` lists them so Home can
                     say so (`split_detector.split_withheld_message`). A composite Sell on
                     such a name still shows its Sell card. None (the default, the cron
                     and every caller before Batch 3) withholds nothing.

    trend_state:     optional (entry-holds Batch A1) `trend_hold.state_from`'s result.
                     Applied as a FINAL pass over the fully evaluated Grow Today
                     (`trend_hold.apply_to_grow`): while the S&P 500 trend label reads
                     Weakening or Falling (or couldn't be read) every new pick, ETF pick
                     and add is held (`entry_hold.check` "trend" / "trend_unread"; the
                     would-be calls move to `trend_held_picks` / `trend_held_adds`).
                     None (the default: not wired, tests, any caller before A1) changes
                     nothing but adds the always-present `trend_*` keys.
    group_read:      optional (ClusterWeightUncapped C2a) `group_cap.read`'s result, the
                     correlated-group read of the book. Applied as a FINAL pass after the
                     trend pass (`group_cap_surfaces.apply_grow_safely`): a new pick, ETF
                     pick or add that joins a group at or above `GROUP_CEILING` (or whose
                     group can't be decided, or when the read is unread) moves to
                     `group_held_picks` / `group_held_adds` (gate id G-39g only for a firm
                     hold), and an overflow name it holds moves to `group_held_other`. A
                     day already held (entry_hold set, trend hold included, or a bear tone)
                     moves nothing. None (the default: not wired, tests; the cron passes its
                     own read since C3) changes nothing and adds no group key: the output is byte-identical.
    price_check_for: optional (XcheckGrowTodaySize C1) a `price_check_run.make_reader` reader.
                     Passed to `_grow_today` (see its docstring) ONLY while the S&P 500 trend
                     state reads clear: a trend hold, an unreadable trend and a not-wired trend
                     state (None) read nothing, so the G-37g trend-held population is never
                     changed by a price glitch. None (the default: not wired, tests, the cron
                     until C2) changes nothing but adds the always-present `price_held_picks` key.
    stop_disputes:   optional (XcheckStraddleStop S2b) `stop_price_dispute.disputed_stops` output,
                     passed to `_act_today`. None (the default, the cron and every caller before
                     S2b) leaves the output byte-identical.
    corr_gate_wired: optional (entry-holds Batch A1, CorrNoneProceeds) passed straight
                     through to _grow_today (see its docstring): True arms the hold on an
                     add whose G-26 / G-25 correlation map is None. The default False
                     (the cron, tests) leaves every output byte-identical.
    risk_off_signals / risk_off_signals_unread: optional (RiskOffCompoundsAcrossSessions C2,
                     `risk_off_pace`) the exit_signals frame (`db.load_exit_signals_or_none`) the
                     risk-off pace reads its anchor rows from, and True when that read failed.
                     Wired = a frame, or the unread flag. Each risk-off card is then paced against
                     the name's SELLs on EARLIER sessions (a name trimmed earlier and SPY not 5%
                     lower is held: no card, a line in `risk_off_done`, a hold entry in
                     `risk_off_hold_items`, a name in `risk_off_held_tickers`, and add-paused). None
                     + False (the default: not wired, the tests) leaves every output byte-identical
                     except `risk_off_held_tickers` = None.

    concentration_recs: optional (sell-check 3C, C2a) `concentration_recs.build` / `.filter_full`
                     output (the sector Hard Cap / Elevated, single-name ceiling and
                     unclassified cards). Read ONLY when `risk_recs` is None (the portfolio
                     risk couldn't be measured or built): the effective list is then this
                     one, for every internal use of `risk_recs` (Act Today, Portfolio
                     Tune-up, the breach-alternate pass, Grow Today's trim targets).
                     `risk_recs` not None, `[]` included (the cron's path), wins and this
                     is ignored. None (the default) changes nothing. Never a partial list
                     published into `_risk_advisor_recs_cache`.
    benchmark_stale: optional (sell-check 3C C8, BenchmarkBarAge) the stale regime legs
                     from `benchmark_age.regime_inputs(...)["stale"]`. `spy_trend_df` /
                     `vix_level` must already be the EFFECTIVE inputs from that call (a
                     stale clear leg dropped). Echoed as the result's `benchmark_stale`
                     for `sell_check_notice`; it changes no card. None (the default) = none.
    sell_inputs:     optional ((1b) SellInputsNotice) what the caller knows about the sell
                     checks' inputs, {"manual_stops_unread": bool, "stopless": [{ticker, reason,
                     bars, need}], "unpriced": dict | {} | None, "spy_6mo_stale": {last_bar,
                     sessions_old} | None, "macro_unread": bool (R7 C1: the macro-event calendar
                     couldn't be read; absent = not wired, says nothing)}. Echoed unchanged as the
                     result's `sell_inputs` for `sell_check_notice` to word; it changes no card and
                     is read by no gate. None (the default: not wired, the cron, tests) = nothing
                     is said for those inputs.

    Returns dict with: act_today, review_list, grow_today, portfolio_tuneup,
    split_withheld (sorted tickers, always present), tuneup_unchecked_note (always
    present; None unless the full risk advisor list is None while holdings exist),
    sell_inputs (the kwarg, echoed; None when not wired), premortem_unread (always present;
    True when the trade journal couldn't be read (`trades_unread`, or a `trades_df` that can't be
    parsed) while the book has holdings, so the Pre-Mortem triggers were not checked: False
    otherwise, incl. the legacy `trades_df=None, trades_unread=False` shape).
    Grow Today owns every new-position and add-to-winner suggestion (the
    scanner-only "More Buy Candidates" lane was retired
    2026-10-15 -- docs/plans/grow-today-owns-buys.md).
    """
    ctx    = market_context or {"tone": "flat", "sp500_pct": 0, "nasdaq_pct": 0, "leading_sectors": [],
                              "tone_available": False}

    # Sell-check 3C (C2a): when the full risk advisor list is None (portfolio risk
    # unmeasured / not built) the concentration-only list stands in for every internal use
    # of it. `risk_recs` not None (the cron's `[]` too) is used as given, untouched.
    _tuneup_note = concentration_recs_mod.tuneup_note(
        risk_recs, concentration_recs,
        risk_coverage, port_df is not None and not getattr(port_df, "empty", True))
    if risk_recs is None:
        risk_recs = concentration_recs

    # Build a unified earnings_lookup from held_data + grow_composites so the
    # earnings-risk check in _cross_reference applies to non-held new picks too.
    earnings_lookup: dict = {}
    for _t, _d in (held_data or {}).items():
        _ed = (_d or {}).get("earnings")
        if _ed:
            earnings_lookup[_t] = _ed
    for _t, _d in (grow_composites or {}).items():
        _ed = (_d or {}).get("earnings")
        if _ed:
            earnings_lookup.setdefault(_t, _ed)

    # Held-position deterioration (exit_advisor) — computed once, fed to both
    # Act Today (TRIM/EXIT) and the Review awareness lane (WATCH).
    _split_flagged = {str(t).strip().upper() for t in (split_flagged or ()) if str(t).strip()}
    deterioration = (
        deterioration_signals(port_df, held_data, spy_df, split_flagged=_split_flagged)
        if _split_flagged else deterioration_signals(port_df, held_data, spy_df))

    # Pre-Commitment Enforcement (docs/plans/premortem-enforcement.md) — pure
    # Python, zero LLM cost; degrades to [] on any missing/malformed input
    # (no trades_df, no held_data, DDL not yet applied) rather than erroring.
    from stock_analyzer.premortem_monitor import detect_premortem_triggers
    premortem_triggers = detect_premortem_triggers(trades_df, held_data, today)

    # Tickers with a SELL trade today — block from new-pick and add-to-winner so
    # a just-exited position never immediately re-surfaces as a BUY in the same
    # session (the exit advisor stops watching a ticker the moment it leaves the
    # portfolio, so _act_blocked alone has no memory of the exit).
    # The parsing rule is shared with the 📋 Watchlist page and the cron's
    # "Ready to Enter" email (stock_analyzer/sold_today.py) so all three
    # agree on what "sold today" means. Buy-check C5 chunk B (SoldTodayLeak): a
    # journal that couldn't be read ("couldn't check", None) is NOT "nothing sold":
    # `_trades_unread` holds Grow Today's whole day. A caller that passes no journal at
    # all (`trades_df=None`, not flagged unread) keeps the old posture, an empty set.
    from stock_analyzer.sold_today import tickers_sold_on
    _sold_today_or_none = tickers_sold_on(trades_df, today)
    _sold_today: set[str] = set() if _sold_today_or_none is None else _sold_today_or_none
    _trades_unread = bool(trades_unread) or (
        trades_df is not None and _sold_today_or_none is None)
    # (1b) K4: the same unread journal also blinds the Pre-Mortem triggers
    # (`detect_premortem_triggers` returns [] on a missing / empty frame). Only worth saying with
    # holdings: an empty book has no commitments to check.
    _premortem_unread = bool(
        _trades_unread and port_df is not None and not getattr(port_df, "empty", True))

    # ONE recency window for both news checks (the same `news_window_start(today)`
    # Home's LLM rescore uses -- docs/plans/held-news-coverage.md D-A).
    _news_window = held_news_check.news_window_start(today)
    _news_ts     = _news_window.timestamp()
    _news_label  = held_news_check.window_label(_news_window)
    # FixedPctTrimRepeatsAfterLog C1: ONE sold map for every fixed-percent trim (the deterioration
    # TRIM card and its fold floor, the profit-lock trim) AND the risk-off settle below, read once
    # before the cards are built. A Ctx with no journal and no unread flag is not wired: the cards
    # come out exactly as before. Any failure while netting falls back to the unnetted cards.
    _ft = fixed_trim_session.read(trades_df, _trades_unread, today)
    # C2: the journal's per-session flows (every sale since a name's last high count toward its
    # fixed-percent trim). None = C1 only; with an earlier anchor that reads UNREAD plus the rider.
    try:
        _ft.pace = fixed_trim_pace.read(trades_df, today)
    except Exception:   # noqa: BLE001
        _ft.pace = None
    # One call site per builder (a loop of up to three attempts): the second attempt runs on the
    # fallback Ctx set below (a readable journal reads as unread: the cards carry the conditional
    # rider; the risk-off settle below still nets against the real sold map and computes its own
    # unread flag from `_trades_unread` / its sold map, never from `_ft.unread`); the third, only if that fails too, on an unwired Ctx (the cards exactly as built
    # before this module), so a fault in this module never takes the Brief down.
    # SellSignalEitherOr: each held name's earnings date / report-day state / last material-buy
    # anchor, read ONCE with the build's own clock (the wall clock when none is passed, as
    # `_act_today` does), so the cron and the app place a day-0 report the same way. None (a
    # failed read) makes every name an unconfirmed date: the trim, never an exit.
    _ssv = sell_signal_trim.read_view(held_data, today, now_et or _market_time.now_et())
    for _ft_attempt in (1, 2, 3):
        try:
            act    = _act_today(port_df, alert_list, risk_recs, news_items, macro_events, today,
                                deterioration=deterioration,
                                premortem_triggers=premortem_triggers,
                                news_window_start_ts=_news_ts,
                                news_window_label=_news_label,
                                now_et=now_et, fixed_trim=_ft, sell_signal_view=_ssv,
                                stop_disputes=stop_disputes)
            review = _review_list(port_df, news_items, macro_events, held_data, today,
                                  portfolio_value=portfolio_value, act_today=act,
                                  deterioration=deterioration,
                                  news_window_start_ts=_news_ts,
                                  news_window_label=_news_label,
                                  now_et=now_et, fixed_trim=_ft,
                                  macro_trades=trades_df,
                                  macro_trades_unread=_trades_unread)
            # A fold rewrites a deterioration directive from its size-free text: re-append a lost
            # "couldn't check" rider so an unread journal never reads as clean.
            act = fixed_trim_session.keep_riders(act)
            review = fixed_trim_session.keep_riders(review)
            break
        except Exception as _ft_e:   # noqa: BLE001 - fail toward the unnetted cards
            if _ft_attempt == 3 or (_ft_attempt == 2 and not _ft.wired):
                raise
            _log.warning("fixed-percent trim netting failed, keeping unnetted cards: %s: %s",
                         type(_ft_e).__name__, _ft_e)
            # A readable journal stays readable to the risk-off settle (the real sold map), but the
            # fixed-percent cards come back unnetted WITH the conditional rider and no done names
            # (`unread`): a failed netting never reads as "nothing was sold". An unwired ctx
            # (`read` itself failed, or no journal at all) falls back to the unwired behaviour.
            _ft = (fixed_trim_session.Ctx(sold=_ft.sold, unread=True, when=_ft.when, wired=True,
                                          win_first=_ft.win_first)
                   if _ft_attempt == 1 and _ft.wired else fixed_trim_session.Ctx())
    # B2 C1 (NewsWatchStopAdvice): a news card beside the name's own 📍 stop card points at it.
    news_card_text.point_to_stop_card(act, review)

    # Risk-off protective de-risk (exit-discipline Phase 2) — computed AFTER act +
    # review. Only arms when the book is fragile AND the market is in a risk-off
    # regime; otherwise returns []. These are the lowest-priority reduce, so they
    # append to the end of Act Today. _grow_today runs after this block so it sees
    # the complete act list and cannot surface an ADD for a ticker that risk-off just
    # flagged for TRIM.
    # Brief consolidation C2 (RiskOffTrimShift; owner 2026-11-27, Q4): the pool skips
    # ONLY names whose whole position is already being sold (a stop breach, a
    # deterioration EXIT: `risk_off_pool.full_exit_names`), the same set as the 08:00
    # email, so Home and the email name the same top-beta names. A smaller sell or a
    # Watch no longer moves the trim to a lower-beta name; `settle_brief` below
    # reconciles the two cards on the name instead.
    # H6 reversed by owner 2026-11-27 (brief-consolidation Q5): the 2026-07-29 audit's
    # H6 kept the trim off any name with a Watch card; now the Watch reads "covered by
    # today's Act Today trim of T" and the trim stays on the real top-beta name.
    _risk_off = exit_advisor.assess_risk_off_derisk(
        port_df, held_data,
        fragility=fragility, spy_trend_df=spy_trend_df, vix_level=vix_level,
        exclude_tickers=risk_off_pool.full_exit_names(act, deterioration),
    )
    # RiskOffCompoundsAcrossSessions C2: a name whose risk-off trim was sold on an EARLIER session
    # is proposed again only when SPY is 5% below that session's close (or 40 sessions later); until
    # then it gets no card and a visible line. Runs BEFORE C1's settle (which owns today's window),
    # on the assess output, so nothing is promoted from the next contributor. Not wired (no signals
    # frame and no unread flag) keeps every card as built. Any failure keeps every card.
    _ro_held: list = []
    _ro_held_tickers = None   # None = not wired, or the pace inputs couldn't all be read
    if risk_off_signals is not None or risk_off_signals_unread:
        try:
            _risk_off, _ro_held, _ro_checked = risk_off_pace.pace(
                _risk_off, trades_df=trades_df, journal_unread=_trades_unread,
                signals_df=risk_off_signals, signals_unread=bool(risk_off_signals_unread),
                spy_df=spy_trend_df, today=today)
            if _ro_checked:
                _ro_held_tickers = sorted(h["ticker"] for h in _ro_held)
        except Exception as _ro_pace_e:   # noqa: BLE001 - fail-safe: keep every card
            _ro_held = []
            _ro_held_tickers = None
            _log.warning("risk-off pace failed, keeping unpaced cards: %s", _ro_pace_e)
    # RiskOffRepeatsAfterLog C1: net each card against the name's logged SELLs in today's sale
    # window (a followed trim is not proposed again; a part-sale leaves the rest of the 25%; an
    # unread journal keeps the card with a conditional rider). Runs BEFORE `split_subshare` and
    # never promotes the next contributor. Any failure keeps the unsettled cards.
    _ro_done: list = []
    _ro_done_tickers = None   # None = the sold-today count couldn't be read
    _ro_when = risk_off_session.when_word(today)
    try:
        if _ft.wired:
            _ro_sold = _ft.sold   # the one sold map read above (FixedPctTrimRepeatsAfterLog C1)
        else:
            _ro_first, _ro_last = risk_off_session.sale_window(today)
            _ro_sold = sold_today_mod.net_shares_sold_between(trades_df, _ro_first, _ro_last)
        # A journal that was passed but can't be parsed (`_ro_sold` None) is unread too: the
        # cards keep, with the conditional rider, never a silent unchanged card.
        _ro_unread = _trades_unread or (trades_df is not None and _ro_sold is None)
        _risk_off, _ro_done = risk_off_session.settle(
            _risk_off, _ro_sold, unread=_ro_unread, when=_ro_when)
        # C2: settle's remainder clause replaces the directive; a pace rider (a check that
        # couldn't run) is re-appended so the remainder never reads as an unconditional trim.
        _risk_off = risk_off_pace.keep_riders(_risk_off)
        if not _ro_unread and _ro_sold is not None:
            _ro_done_tickers = sorted(d["ticker"] for d in _ro_done)
    except Exception as _ro_sess_e:   # noqa: BLE001 - fail-safe: keep every card
        _ro_done = []
        _ro_done_tickers = None
        _log.warning("risk-off session settle failed, keeping unsettled cards: %s", _ro_sess_e)
    # A name whose trim today's sales cover stays add-blocked even when its sale is dated the
    # session before (a weekend / holiday visit): union the done names into the sold set.
    if _ro_done:
        _sold_today = _sold_today | {str(d["ticker"]).upper() for d in _ro_done}
    # The same for a fixed-percent trim today's sales cover (deterioration / profit-lock). A C2 entry
    # (its own `when`: the sale was in an earlier session) does NOT join: it is held below instead
    # (`_ft_held`, no add / pick, the "trim hold" label), never a "sold today".
    if _ft.done:
        _sold_today = _sold_today | {str(d["ticker"]).upper() for d in _ft.done
                                     if not d.get("when")}
    _ft_held = sorted({str(d["ticker"]).upper() for d in _ft.done if d.get("when")})
    # Batch 1d (RiskOffEitherOr): the card is the trim only, so a name whose 25% is under one
    # whole share has no sale to propose and gets no card (no surface proposes a 0-share trim,
    # owner 2026-10-23). The drop is never silent: `risk_off_subshare` below names it. No
    # backfill from the next contributor.
    _risk_off, _ro_subshare = exit_advisor.split_subshare(_risk_off)
    # Reconcile each kept risk-off card with its name's other sells / Watch, before the
    # news folds below. Any failure keeps the unsettled lists (never drops a card).
    if _risk_off:
        try:
            _risk_off, review = risk_off_pool.settle_brief(_risk_off, act, review)
        except Exception as _ro_settle_e:   # noqa: BLE001 - fail-safe: keep every card
            _log.warning("risk-off settle failed, keeping unsettled cards: %s", _ro_settle_e)
    # RiskOffUnchecked: a None fragility on a risk-off day made the call above
    # return [] silently; disclose it (never changes a card). Never raises. An
    # empty book has nothing to de-risk, so nothing was missed.
    _ro_unchecked = (
        risk_off_check.derisk_unchecked(
            fragility, spy_trend_df, vix_level, coverage=risk_coverage)
        if port_df is not None and not getattr(port_df, "empty", True) else None
    )
    # Sell-check 3C C5 (YoungUnprotected, U5): while the de-risk check is armed, the held
    # names whose beta is unmeasured (a young listing) were never ranked for the trim.
    # Disclosure only: never changes a card. None when not armed or nobody is unranked.
    _yc_assess = young_coverage.assess(held_data, port_df)
    _yc_armed = young_coverage.derisk_armed(fragility, spy_trend_df, vix_level)
    _ro_unranked = young_coverage.risk_off_unranked_text(_yc_assess, _yc_armed)
    if _risk_off:
        # Where a risk-off TRIM lands, the same name's news WATCH is redundant:
        # drop it and carry its headline on the risk-off card (same `why` note
        # style as decision_bucket._reconcile_act's fold) so the news isn't lost.
        _ro_by_t = {}
        for _ro in _risk_off:
            _rt = decision_bucket._ticker(_ro)
            if _rt and _rt not in _ro_by_t:
                _ro_by_t[_rt] = _ro
        def _fold_news(_ro, _hl):
            _hl = str(_hl or "").strip()
            _note = ("⚠ Also flagged on recent negative headlines"
                     + (f" (\"{_hl}\")" if _hl else "")
                     + " — already factored into this reduce; it isn't a separate 'hold'.")
            _ro["why"] = f"{str(_ro.get('why', '')).strip()}  {_note}".strip()
            # R4 C3: the same text as a structured key (appended when a second news fold
            # lands on this card), so the Act Today view can carry it onto a same-name sale.
            _prev = str(_ro.get(decision_bucket.NEWS_FOLD_NOTE_KEY) or "").strip()
            _ro[decision_bucket.NEWS_FOLD_NOTE_KEY] = f"{_prev}  {_note}".strip()

        _kept_review = []
        for _it in review:
            _rt = decision_bucket._ticker(_it)
            if _it.get("watch_kind") == "news" and _rt in _ro_by_t:
                _fold_news(_ro_by_t[_rt], _it.get("news_headline"))
                continue
            if _it.get("det_news_headline") and _rt in _ro_by_t:
                # B2 C1 (DetWatchSilencesNews): the headline folded onto this deterioration
                # Watch moves to the risk-off trim, so it shows once (the DELL rule). The Watch
                # keeps its `covered_by` (settle_brief) and loses only the news note.
                _fold_news(_ro_by_t[_rt], _it.get("det_news_headline"))
                _it = dict(_it)
                _it["why"] = news_card_text.without_note(_it.get("why"), _it.get("det_news_note"))
                for _dk in ("det_news_headline", "det_news_compound", "det_news_n_negative",
                            "det_news_window_label", "det_news_note"):
                    _it.pop(_dk, None)
            _kept_review.append(_it)
        review = _kept_review
        # The Act critical-news card ("Hold for now") must not sit beside a
        # "Trim - Risk-Off" on the same name, whatever BUCKET_CRITICAL_NEWS_IS_ACT
        # says: fold it into the risk-off card the same way.
        _kept_act = []
        for _it in act:
            _rt = decision_bucket._ticker(_it)
            if str(_it.get("kind", "")) == "critical_news" and _rt in _ro_by_t:
                _fold_news(_ro_by_t[_rt], _it.get("news_headline"))
                # Keep any risk flags merged onto the news card (a sector breach):
                # only the hold read is redundant, not the flag.
                _as_risk = decision_bucket.critical_news_as_risk(_it)
                if _as_risk is not None:
                    _kept_act.append(_as_risk)
                continue
            _kept_act.append(_it)
        act = _kept_act
        act = act + _risk_off
    # The macro card's "Affected" list strips only names already carrying a
    # reduce call (SELL / TRIM, same canon as the Act-bucket reconciler),
    # including a risk-off TRIM appended just above, so this runs once `act`
    # and `review` are final. A WATCH-only name stays listed: the macro card is
    # its only mention of the print (2026-10-29 live check, GDP card hid ~10
    # Watch-only names).
    # Brief consolidation C3: the SAME "sells" canon as the macro trim target (a risk
    # attribution / news hold / Watch is no sale), so a name whose only Act card is the
    # sector card's attribution stays listed.
    _reduced = set(act_sell_cover.sell_cover_summary(act, review))
    _rewrite_macro_affected(act, _reduced, review)
    grow   = _grow_today(port_df, scanner_results, news_items, held_data, today, portfolio_value, ctx,
                         act_today=act, review_list=review, composites=grow_composites or {},
                         risk_recs=risk_recs,
                         earnings_lookup=earnings_lookup, macro_events=macro_events,
                         macro_unread=macro_read.events_unread(macro_events),
                         trades_unread=_trades_unread,
                         held_extra=held_extra,
                         held_unread=held_unread,
                         deterioration=deterioration,
                         movers=movers,
                         winner_profile=winner_profile,
                         net_capital=net_capital,
                         sold_today=_sold_today,
                         spy_df=spy_df,
                         etf_candidates=etf_candidates,
                         cluster_add_blocks=cluster_add_blocks,
                         pair_add_blocks=pair_add_blocks,
                         corr_unchecked=corr_unchecked,
                         corr_coverage=corr_coverage,
                         beta_fit=beta_fit,
                         scan_state=scan_state,
                         corr_gate_wired=corr_gate_wired,
                         risk_off_held=({str(_h["ticker"]).upper() for _h in _ro_held}
                                        if _ro_held else None),
                         trim_held=(frozenset(_ft_held) if _ft_held else None),
                         price_check_for=(price_check_for
                                          if trend_hold.status(trend_state) == trend_hold.STATE_CLEAR
                                          else None),
                         # D1 C3 (G-42g): the own-chart hold decides only on a clear-trend day; a
                         # trend-held day moves the unchanged picks to `trend_held_picks` (G-37g)
                         chart_as_of=(today
                                      if trend_hold.status(trend_state) == trend_hold.STATE_CLEAR
                                      else None))
    # Entry-holds Batch A1: the S&P 500 trend hold, a final pass over the fully
    # evaluated Grow Today (never an early return, so there is something to ledger).
    # An add card has no price of its own: a held add takes its held row's Price, as the
    # G-06g add rows do (`_f(row.get("Price"), None)`).
    _held_prices = {}
    if port_df is not None:
        for _, _pr in port_df.iterrows():
            _held_prices[str(_pr["Ticker"]).upper()] = _f(_pr.get("Price"), None)
    grow = trend_hold.apply_to_grow(grow, trend_state, add_prices=_held_prices)
    # ClusterWeightUncapped C2a: the correlated-group cap, a final pass AFTER the trend pass so
    # it adds nothing on a trend-held day (the G-37 / G-37g populations stay unchanged). None =
    # not wired: byte-identical output. Never unfiltered: see `apply_grow_safely`. C4b: the greyed
    # trend-held cards carry the group cap's would-be hold as a display-only line (the ledgered
    # trend records and every group_held_* list stay untouched).
    if group_read is not None:
        _group_cands = group_cap_surfaces.candidate_bundles(grow_composites, etf_candidates)
        grow = group_cap_surfaces.apply_grow_safely(grow, group_read, _group_cands, _held_prices)
        grow = group_cap_surfaces.hold_overflow(grow, group_read, _group_cands)
        # C5b (OQ3): candidates that move together are one group in the post-trade room
        grow = group_cap_surfaces.attach_room_links(grow, group_read, _group_cands, today)
        grow = group_cap_surfaces.annotate_trend_held(grow, group_read, _group_cands)
    # EW C3: a single-name card on a name the Brief SELLS defers to that sell (with a
    # visible caption via `portfolio_tuneup_deferred`); never raw reduce_call keys.
    # DeferSizeBlind: only to a sell that COVERS the card's own trim (sell_cover).
    _tuneup_deferred: dict = {}
    tuneup = _portfolio_tuneup(
        risk_recs,
        sell_cover=act_sell_cover.sell_cover_summary(act, review),
        earnings_days=_trim_sizing.earnings_days_by_ticker(held_data, today, now_et=now_et),
        port_df=port_df, deferred_out=_tuneup_deferred)
    # News flags for OTHER surfaces (Rebalancer ADD cross-check), from the SAME
    # detectors/inputs/window the cards use but NOT from the cards: a held name
    # whose news card was de-duplicated away (another card/Act item) still has the
    # headline, and must still be flagged.
    _nf_held = _held_tickers(port_df)
    _nf_crit = held_news_check.critical_news_by_ticker(news_items or [], _nf_held, _news_ts)
    _nf_warn = held_news_check.warning_news_by_ticker(
        news_items or [], _nf_held, _news_ts, exclude=set(_nf_crit))
    _breach_alts = _breach_alternate_pass(
        port_df, alert_list, risk_recs, news_items, macro_events, held_data, today,
        portfolio_value, act, deterioration, premortem_triggers, _news_ts, _news_label,
        now_et=now_et, review=review, fixed_trim=_ft, sell_signal_view=_ssv,
        macro_trades=trades_df, macro_trades_unread=_trades_unread)
    _det_basis = protective_coverage.deterioration_basis(spy_df)
    # R6 C2 (ExitSignalFlicker): what this build saw of every held name, for the
    # `exit_tier_sightings` capture. Computed here, inside a try, so a fault in this
    # additive capture input can never take the whole Brief offline: None on any failure.
    # risk_off is NULL for every name when the de-risk check could not run (`_ro_unchecked`
    # is the disclosure dict; `assess_risk_off_derisk` is unwrapped above, so a raise there
    # fails the whole build and no key is written), and for a name not ranked for today's
    # trim (armed day, beta unmeasured: `_yc_assess`, the names behind `_ro_unranked`).
    _ro_unranked_names = exit_signal_capture.unranked_tickers(_yc_assess, _yc_armed)
    try:
        _exit_sighting_inputs = exit_signal_capture.sighting_inputs(
            port_df, held_data, deterioration,
            split_flagged=_split_flagged,
            risk_off_tickers={decision_bucket._ticker(_ro_card) for _ro_card in _risk_off},
            risk_off_checked=_ro_unchecked is None and _ro_unranked_names is not None,
            risk_off_unranked=(_ro_unranked_names if _ro_unranked_names is not None else ()),
            basis=_det_basis, built_at=now_et)
    except Exception as _es_e:   # noqa: BLE001 - additive capture input, never a Brief fault
        _log.warning("exit sighting inputs failed, key left None: %s", _es_e)
        _exit_sighting_inputs = None
    # SellSignalEitherOr: the names whose FINAL Act Today card carries an "if it hasn't reported yet,
    # sell ..." leg (read off the report keys, any kind: a leg folded onto a deterioration TRIM card
    # counts, a leg the fold dropped as already met does not). Computed ONCE, before every done /
    # hold line below: such a name points at that card, never "Hold the rest.".
    _ss_cond_names = {
        str(a.get("ticker") or "").upper() for a in act
        if isinstance(a, dict) and (sell_signal_trim.REPORT_EXIT_KEY in a
                                    or sell_signal_trim.REPORT_TRIM_KEY in a)} - {""}
    # One voice per name: a done (C1) or held (C2) name that also carries another Act Today sell
    # card (a deterioration trim, which isn't a full exit) says that sale stands, not "Hold the
    # rest". Decided on the FINAL act / review lists, with the same sale canon `settle_brief` reads.
    _ro_other_sale = risk_off_pace.names_with_other_sale(
        act, review, [d["ticker"] for d in _ro_done] + [h["ticker"] for h in _ro_held])
    _ro_done_text, _ro_hold_items = risk_off_pace.settle_lines(
        _ro_done, _ro_held, _ro_other_sale, when=_ro_when, conditional=_ss_cond_names)
    # FixedPctTrimRepeatsAfterLog C1: the same one-voice rule for a done fixed-percent trim, on the
    # FINAL lists. Never raises into the Brief: a failure leaves the three keys at "no read".
    _ft_other: frozenset = frozenset()   # defined before the try: the Sell-signal line reads it too
    try:
        _ft_done = list(_ft.done)
        _ft_other = risk_off_pace.names_with_other_sale(
            act, review, [d["ticker"] for d in _ft_done])
        _ft_text = fixed_trim_session.done_text(_ft_done, _ft.when, _ft_other,
                                                conditional=_ss_cond_names)
        _ft_hold = fixed_trim_session.hold_items(_ft_done, _ft.when, _ft_other,
                                                 conditional=_ss_cond_names)
        _ft_tickers = fixed_trim_session.done_tickers(_ft, _ft_done)
        # C2: the names held by an earlier session's sale, the deterioration tier rows of every
        # done / held name (option (c): the tier is the record), and the cards sized to "k more"
        _ft_held_out = sorted({d["ticker"] for d in _ft_done if d.get("when")})
        _ft_tier_rows = fixed_trim_session.tier_rows(_ft_done)
        _ft_rest = dict(_ft.rest)
    except Exception as _ft_l_e:   # noqa: BLE001
        _log.warning("fixed-percent trim done lines failed: %s: %s",
                     type(_ft_l_e).__name__, _ft_l_e)
        _ft_text, _ft_hold, _ft_tickers = None, [], None
        _ft_held_out, _ft_tier_rows, _ft_rest = None, None, None
    # SellSignalEitherOr: the Sell-signal "no further trim" lines, the "no card, and why" lines
    # (a sub-share hold, an unreadable share count) and each name's report-day state (the
    # Playbook relay's MAYBE test). None = not readable (a missing list / view), never an empty
    # stand-in; the lists are `[]` when the build checked and found none.
    _ss_outcomes_pre = getattr(_ft, "sell_outcomes", None)
    # One voice per name: a covered Sell beside another Act Today sale says that sale stands
    # (`_ft_other` is computed from every done kind), and a covered name with its own conditional-
    # only Sell card points at that card for the rest instead of "Hold the rest.".
    # (`_ss_cond_names`, computed above the risk-off / fixed-trim lines, is the same set)
    _ss_done = sell_signal_trim.done_text(_ft, _ft_other, _ss_cond_names)
    _ss_lines = getattr(_ft, "sell_lines", None)
    if _ss_lines is None:
        _ss_sub = None
    else:
        _ss_sub = list(_ss_lines)
    if _ssv is None:
        _ss_states = None
    else:
        _ss_states = sell_signal_trim.view_states(_ssv)
    # {TICKER: outcome} for every Sell name decided (None = the recording failed or no Ctx)
    _ss_outcomes = _ss_outcomes_pre
    _result = {"act_today": act, "review_list": review,
               "breach_alternates": _breach_alts,
               "grow_today": grow, "portfolio_tuneup": tuneup,
               "portfolio_tuneup_deferred": _tuneup_deferred,
               "risk_off_unchecked": _ro_unchecked,
               # Sell-check 3C C5 (YoungUnprotected): the "not ranked for today's de-risk
               # trim" caption text, or None (not armed / nobody unranked). Always present.
               "risk_off_unranked": _ro_unranked,
               # Batch 1d (RiskOffEitherOr): why a top-beta name got no risk-off card (25% of it
               # is under one whole share), or None when nobody was dropped. Always present;
               # Home captions it beside `risk_off_unranked`. Never a card, never a gate.
               "risk_off_subshare": exit_advisor.risk_off_subshare_text(_ro_subshare),
               # RiskOffRepeatsAfterLog C1: the "no further trim today" line for names whose
               # trim today's logged sales already cover (None = none). Always present.
               # C2: the held names' line rides here too ("no further trim on T yet", from a trim
               # sold on an earlier session), joined after the done line.
               "risk_off_done": _ro_done_text,
               # The done tickers, sorted: [] = the sold read worked and nothing is done, None =
               # the sold-today count couldn't be read (unread / unparseable journal, or no
               # journal passed). Always present.
               "risk_off_done_tickers": _ro_done_tickers,
               # The same names as hold entries Home merges into `_reduce_calls` (C1b), so an
               # off-Brief add gate keeps pausing a name whose trim today's sales cover. Always
               # present; [] when none.
               "risk_off_hold_items": _ro_hold_items,
               # RiskOffCompoundsAcrossSessions C2: the names whose next trim is held across
               # sessions, sorted ([] = checked, none; None = not wired, or the journal / the
               # record of risk-off trims couldn't be read). Always present.
               "risk_off_held_tickers": _ro_held_tickers,
               # FixedPctTrimRepeatsAfterLog C1: the deterioration "no further trim today" line
               # (None = none; the profit-lock card explains itself), the hold entries for both
               # fixed-percent trims (merged into `_reduce_calls` by C1b), and the done names
               # (sorted; [] = checked, none; None = the sold count couldn't be read, or not
               # wired). Always present.
               "fixed_trim_done": _ft_text,
               "fixed_trim_hold_items": _ft_hold,
               "fixed_trim_done_tickers": _ft_tickers,
               # FixedPctTrimRepeatsAfterLog C2: the names whose trim an EARLIER session's sale
               # holds (sorted; [] = none; None = the done lines above failed). They stay add- /
               # pick-paused (`Act Today · trim hold`). Always present.
               "fixed_trim_held_tickers": _ft_held_out,
               # C2 option (c): one row per deterioration done / held name (price, dd_from_peak_pct,
               # pnl_pct, below_ma_count, rel_strength), so a covered name still gets its
               # exit_signals TRIM row and judgment opinion (`exit_signal_capture.
               # covered_trim_payloads`). None = the done lines failed. Always present.
               "fixed_trim_tier_rows": _ft_tier_rows,
               # C2: {TICKER: k} for every deterioration / profit-lock card sized to "k more
               # shares" this build, so the 09:45 email box can say how many are left. None = the
               # done lines failed. Always present.
               "fixed_trim_rest": _ft_rest,
               # SellSignalEitherOr: the Sell-signal "no further trim" lines (list[str]; [] = none),
               # the "no Sell card, and why" lines (list[str]), and {TICKER: report_window state}
               # for the Playbook's relay of the Act Today call (None = the earnings read failed).
               # Always present; rendered by app.py with the "✂️ " caption prefix.
               "sell_signal_done": _ss_done,
               "sell_signal_subshare": _ss_sub,
               "sell_signal_view_states": _ss_states,
               # {TICKER: {mode, card: None | "definite" | "conditional", cond, line}} for every Sell
               # name that reached the Sell-signal decision, so the Playbook relays a conditional-only,
               # covered or sub-share name for what it is (None = couldn't be built; {} = none decided).
               # Always present.
               "sell_signal_outcomes": _ss_outcomes,
               # Sell-check 3C C4b (DetSpyFail-Home): "full" when the S&P 500 6-month history
               # the deterioration check's relative-strength leg needs was readable, else
               # "depth_only" (drawdown depth alone was judged). Always present; the
               # `sell_check_notice` module words it. Same predicate the cron reports.
               "deterioration_basis": _det_basis,
               # R6 C2 (ExitSignalFlicker): what this build saw of every held name (its
               # tier, or an explicit "assessed, no tier", or "could not assess"), stamped
               # with THIS build's clock (`now_et`, the one the memo signature was keyed on,
               # never the render clock). The app turns it into `exit_tier_sightings` rows
               # (`exit_signal_capture.sighting_rows`). None when `now_et` is not an aware
               # datetime, there are no holdings, or the build above failed. Additive; no
               # card or gate reads it.
               "exit_sighting_inputs": _exit_sighting_inputs,
               # Sell-check 3C C8 (BenchmarkBarAge): the stale regime legs
               # (`benchmark_age.regime_inputs(...)["stale"]`), passed straight through
               # for `sell_check_notice` to word; `spy_trend_df` / `vix_level` here are
               # already the effective inputs. None when the caller passed none.
               "benchmark_stale": benchmark_stale,
               # (1b) SellInputsNotice: what the caller knows about the sell checks' inputs
               # (unpriced holdings, unread manual stops, stopless holdings, an old 6-month S&P
               # 500 frame), passed straight through for `sell_check_notice` to word. None =
               # not wired. Display only: no card or gate reads it.
               "sell_inputs": sell_inputs,
               # (1b) K4: the trade journal couldn't be read, so the Pre-Mortem triggers weren't
               # checked (see `_premortem_unread`). Always present.
               "premortem_unread": _premortem_unread,
               # Whether the de-risk check produced trim cards (the settled `_risk_off` list is
               # non-empty). `sell_check_notice` words a KEPT stale leg as its own item only
               # then ("before acting on a de-risk trim" needs a trim). Always present; a Brief
               # memoised before the key reads as not armed.
               "risk_off_armed": bool(_risk_off),
               # Sell-check 3C: why the risk-metric Tune-up checks are off (None when the
               # full advisor list exists or there are no holdings); Home shows it as a
               # caption beside the Tune-up block. Always present.
               "tuneup_unchecked_note": _tuneup_note,
               # SplitFlagApp: the names whose deterioration signals were withheld
               # (always present, sorted); Home discloses them, never silently.
               "split_withheld": sorted(_split_flagged & {str(t).upper() for t in _held_tickers(port_df)}),
               # Buy-check C3b (Q6): held names with an unconfirmed earnings date over the
               # earnings-week line; one Review caption, no trade (render-only).
               "earnings_unconfirmed": _earnings_unconfirmed_items(
                   port_df, held_data, act, deterioration),
               "news_flags": held_news_check.news_flags_from_detectors(_nf_crit, _nf_warn)}
    _nf_disclosure = brief_news_disclosure(news_feed)
    if _nf_disclosure is not None:
        _result["news_feed_disclosure"] = _nf_disclosure
    return _result

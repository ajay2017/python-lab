"""
rec_events — capture half (Recommendation-Outcomes-Measurement Phase 1b,
docs/plans/recommendation-outcomes-measurement.md §10/§11).

Pure. No Streamlit, no DB, no network I/O — every price this module needs is
dependency-injected via the optional `price_fn` callback, mirroring the
convention `gate_ledger_readout.py`'s docstring documents for its own
price/SPY dependencies. Called once per EOD cron run (`cron_runner.py`,
immediately after step 1c's `build_portfolio_risk_snapshot` call) with that
SAME run's already-computed `port_df` / `port_risk` / `held_data`, plus
`db.load_trades()` and the already-resolved `sector_candidates` /
`discovery_universe` reference payloads — no second fetch of any kind.

Six independent generators (two are retired, see below: beta_trim since A4 C1R
2026-12-22, single_name_concentration since A4 C3b-2 2026-12-22), one row (or list of rows) per rec_type, EACH
wrapped in its own try/except in `build_rec_event_rows` so one generator's
failure can never blank the others (mirrors
`risk_metric_history.build_portfolio_risk_snapshot`'s isolation pattern):

  - `rebal_trim`   — from `portfolio.rebalance_actions()`'s "trim" branch
                     (oversized + profitable position). One row per
                     over-threshold ticker that day.
  - `conc_trim`    — (A4 C3b-2, 2026-12-22) 🏠 Act Today's >18% single-name trim,
                     built from `concentration_trim.decide` (never a second copy
                     of the rule). Records the calls `rebal_trim` doesn't (gain
                     at or under `REBALANCE_TRIM_PNL_PCT`): DEDUPED against
                     rebal_trim's emitted AND skipped tickers in the same run
                     (and skipped entirely when that dedup read fails).
  - `beta_trim`    — RETIRED 2026-12-22 (A4 C1R): no new rows. Reproduces (does NOT import) `risk_advisor.py`'s beta-
                     card top-contributor trim pick, reading `port_df`/
                     `port_risk`/`held_data` directly, so `risk_advisor.py`
                     itself stays untouched (a `_GATE_FILES` member — no
                     reason to pull it into this review). At most one row per
                     day (the beta card names exactly one trim candidate).
  - `diversify_add`— from `portfolio.diversification_recommendations()`'s
                     "ADD" entries. One row per underweight diversifying
                     sector that day, `ticker` = the FIRST (highest-priority,
                     roster-before-discovery-bucket) candidate in that
                     sector's surfaced pool.
  - `single_name_concentration` (2026-09-21 app-review Part 2 #1) — RETIRED
                     2026-12-22 (A4 C3b-2): no new rows (`rec_events_readout.
                     RETIRED_REC_TYPES`); old rows still mature and grade.
                     reproduces (does NOT import) `risk_advisor.py`'s
                     conviction-INDEPENDENT single-name-overweight branch
                     (`risk_advisor.py::build_risk_advisor_recommendations`'s
                     single-name-concentration block — cited by name, not a
                     line range, since that range has already drifted once):
                     a ticker over
                     `SINGLE_NAME_CEILING` with score >= `WEAK_CONVICTION_
                     SCORE`. DEDUPED against `rebal_trim`'s same-run output
                     (see `build_rec_event_rows`) — a ticker that is BOTH
                     oversized+profitable (rebal_trim's own trigger) AND
                     oversized+strong-conviction (this trigger) would
                     otherwise get two rows crediting one real SELL, the
                     exact `rebal_trim`/`beta_trim` conflation class §11
                     already ratified against. This type measures only its
                     genuine non-overlapping gap: oversized names rebal_trim
                     structurally misses (not yet profitable). At most one
                     row per ticker per day; a day can have several.
  - `sector_concentration` (2026-09-21 app-review Part 2 #1) — reproduces
                     (does NOT import) `risk_advisor.py`'s sector-
                     concentration branch (`risk_advisor.py:692-881`). At
                     most ONE row per day — like the live card, this names
                     only the single WORST (highest-raw-share) real sector,
                     never every sector over threshold. Fires only at or above
                     `SECTOR_TRIM_TRIGGER` on the RAW market-value share
                     (`concentration_band.raw_sector_pcts`), the same rule that makes
                     🏠 Act Today trim the sector (RiskAdvisorElevatedVsRoom,
                     owner 2026-12-25); older rows fired from 25% and are
                     graded only from 35% (see `rec_events_readout.TRIGGER_REGIMES`). `ticker` = the
                     lowest-conviction trim candidate in that sector (same
                     ranking the live card uses); the FULL trim-candidate
                     ticker list rides in `candidates` so attribution can
                     credit a SELL of ANY of them, not just the first.

Both new types are EQUITY-basis only (no `gate_denom` scaling) — under
current policy (`risk_advisor.py`'s own `_acct_f` comment, 2026-07-09) the
live cards' basis-scaling factor is always 1.0, so `portfolio_value` is
derived directly from `port_df["Market Value"].sum()` here rather than
threading a second policy-basis parameter through `cron_runner.py` for a
value that never actually changes today.

NULL-preserving contract (this project has shipped and fixed the fabricated-
neutral bug class twice — feedback_sentinel_is_present /
feedback_overloaded_producer_state): every numeric field is `None` when its
input is unavailable, NEVER a fabricated 0/neutral. `diversification_recommendations`
is called with a dummy `corr_df`/`div_result` — both parameters are unused by
its ADD-generation code path (confirmed against HEAD; `corr_df` isn't
referenced anywhere in the function body, and `div_result` is only consulted
by the REDUCE/PAIR_RISK branches, which this module never reads) — so no
second correlation-matrix computation is needed here. `avg_pairwise_corr` /
`corr_coverage_n` for the diversify_add rows are read from the SAME EOD run's
already-computed `portfolio_risk_snapshots`-shaped row (risk_metric_history.
build_portfolio_risk_snapshot's return value) rather than recomputed a second
time.
"""
from __future__ import annotations

import math
from datetime import date
from typing import Callable

import pandas as pd

from stock_analyzer import beta_trim_size
from stock_analyzer import concentration_band
from stock_analyzer import concentration_trim
from stock_analyzer import trim_sizing
from stock_analyzer.sector_trim_size import cash_trim_dollars
from stock_analyzer.constants import (
    BETA_TRIM_MAX_FRACTION,
    PORTFOLIO_BETA_ELEVATED,
    REBALANCE_TRIM_PNL_PCT,
    SECTOR_ELEVATED,
    SECTOR_TRIM_TRIGGER,
    SINGLE_NAME_CEILING,
    SINGLE_NAME_TRIM_TRIGGER,
    UNCLASSIFIED_SECTOR,
    WEAK_CONVICTION_SCORE,
)
from stock_analyzer.portfolio import diversification_recommendations, rebalance_actions
from stock_analyzer import rec_events_readout
from stock_analyzer.trim_sizing import earnings_days_by_ticker, exact_shares

_SOURCE = "cron"


def _safe_float(x) -> "float | None":
    """NaN/None/non-numeric-safe float coerce — never a fabricated 0."""
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return None if v != v else v  # NaN check


def _fired_date_str(fired_date) -> str:
    return fired_date.isoformat() if hasattr(fired_date, "isoformat") else str(fired_date)[:10]


# ── rebal_trim ───────────────────────────────────────────────────────────────

def _build_rebal_trim_rows(
    port_df, fired_date_str: str, skipped_out: "set[str] | None" = None,
    earnings_days: "dict[str, int] | None" = None,
    failed_out: "list | None" = None,
) -> "list[dict]":
    """One row per `rebalance_actions()` "trim" action that day.

    A trim whose `trim_shares` is a number < 1 is SKIPPED (no row): the app
    made no sell call, so a row would record a call it didn't make. Its ticker
    is added to `skipped_out` (when given) so the caller can still keep it in
    the `single_name_concentration` dedup set. A missing / non-numeric
    `trim_shares` keeps the row.

    `metric_before` = the ticker's current portfolio weight; `metric_predicted_
    after` = the action's `target_weight` (the target the trim rec is sized
    against: `EARNINGS_OVERWEIGHT_TRIM_TO_PCT` in earnings week via
    `earnings_days`, else `SINGLE_NAME_CEILING`);
    `rec_dollars` = the recommended trim amount (`trim_val`).

    A trim action counts only when it meets the PRE-EXISTING trigger (weight >
    SINGLE_NAME_TRIM_TRIGGER and P&L > REBALANCE_TRIM_PNL_PCT): since EW C2 an
    earnings-week trim also fires at any P&L, and since A4 C3a-ii (2026-12-22) the
    standing trim card does too; the capture keeps the pre-existing gain filter, so
    the row's meaning is unchanged and counting those would change this history
    table's meaning (DoD #8). Such an action emits no row and joins
    neither `skipped_out` nor any other dedup set.
    """
    if port_df is None or getattr(port_df, "empty", True):
        return []
    try:
        actions = rebalance_actions(port_df, earnings_days=earnings_days)
    except Exception as exc:
        if failed_out is not None:
            failed_out.append(exc)      # the caller's conc_trim dedup read failed: it fails closed
        return []

    rows: "list[dict]" = []
    for act in actions or []:
        if act.get("type") != "trim":
            continue
        _w, _pnl = _safe_float(act.get("weight")), _safe_float(act.get("pnl"))
        if _w is None or _pnl is None or not (
                _w > SINGLE_NAME_TRIM_TRIGGER and _pnl > REBALANCE_TRIM_PNL_PCT):
            continue
        ticker = str(act.get("ticker", "") or "").strip().upper()
        if not ticker:
            continue
        _ts = act.get("trim_shares")
        if isinstance(_ts, (int, float)) and not isinstance(_ts, bool) and _ts == _ts and _ts < 1:
            if skipped_out is not None:
                skipped_out.add(ticker)
            continue
        rows.append({
            "rec_type":               "rebal_trim",
            "ticker":                 ticker,
            "sector":                 None,
            "fired_date":             fired_date_str,
            "source":                 _SOURCE,
            "metric_name":            "single_name_pct",
            "metric_before":          _safe_float(act.get("weight")),
            "metric_predicted_after": _safe_float(act.get("target_weight", SINGLE_NAME_CEILING)),
            "rec_dollars":            _safe_float(act.get("trim_val")),
            "price_at_rec":           None,
            "candidates":             None,
            "corr_coverage_n":        None,
        })
    return rows


# ── conc_trim ────────────────────────────────────────────────────────────────

def _build_conc_trim_rows(
    port_df, fired_date_str: str, rebal_trim_tickers: "set[str] | None",
    earnings_days: "dict[str, int] | None",
) -> "list[dict]":
    """One row per held name 🏠 Act Today's >18% single-name trim sizes (A4 C3b-2).

    Mirrors `concentration_trim.review_items`: the row exists only where the live card is a
    sized trim (`concentration_trim.decide` state "trim": outside earnings week, at least one
    share, and a price to size it). It records the calls `rebal_trim` does not (gain at or
    under `REBALANCE_TRIM_PNL_PCT`): a ticker in `rebal_trim_tickers` (rebal_trim's emitted +
    skipped set this run) gets no row, so the two types never both record the same name in a run.

    Known gaps: it cannot see Act Today's full exits, so a full-exit name still gets a row;
    it takes no `now_et`, so the report-day window (day 0) can differ from the app the same
    way `rebal_trim` does.

    `metric_before` = the weight; `metric_predicted_after` = `SINGLE_NAME_CEILING`;
    `rec_dollars` = the trim shares at the day's price.
    """
    try:
        if port_df is None or not hasattr(port_df, "iterrows") or len(port_df) == 0:
            return []
        days_map = {str(k).upper(): v for k, v in (earnings_days or {}).items()}
        skip = {str(t).strip().upper() for t in (rebal_trim_tickers or ())}
    except Exception:
        return []

    rows: "list[dict]" = []
    for _, row in port_df.iterrows():
        try:
            ticker = str(row["Ticker"] or "").strip().upper()
            if not ticker or ticker in skip:
                continue
            price = _safe_float(row.get("Price"))
            if price is None or not math.isfinite(price) or price <= 0:
                continue
            d = concentration_trim.decide(
                row.get("Weight (%)"), trim_sizing.exact_shares(row), days_map.get(ticker))
            if d["state"] != "trim":
                continue
            rows.append({
                "rec_type":               "conc_trim",
                "ticker":                 ticker,
                "sector":                 None,
                "fired_date":             fired_date_str,
                "source":                 _SOURCE,
                "metric_name":            "single_name_pct",
                "metric_before":          _safe_float(d["weight_pct"]),
                "metric_predicted_after": _safe_float(SINGLE_NAME_CEILING),
                "rec_dollars":            _safe_float(d["trim_shares"] * price),
                "price_at_rec":           None,
                "candidates":             None,
                "corr_coverage_n":        None,
            })
        except Exception:
            continue
    return rows


# ── beta_trim ────────────────────────────────────────────────────────────────

def _bought_today_tickers(trades_df, today: date) -> "set[str]":
    """Same-day BUY tickers, ET-dated — reproduces risk_advisor.py's
    `_bought_today` construction verbatim (not imported, per this module's
    own no-risk_advisor-import discipline)."""
    out: "set[str]" = set()
    if trades_df is None or getattr(trades_df, "empty", True):
        return out
    for _, tr in trades_df.iterrows():
        if str(tr.get("action", "") or "").strip().upper() != "BUY":
            continue
        ta = tr.get("traded_at")
        if ta is None:
            continue
        # format="ISO8601" — trades.traded_at genuinely mixes microsecond vs
        # second precision; utc=True ALONE does not fix that (silent NaT on
        # the non-matching rows). See feedback_pandas_mixed_tz_parsing.
        ta_ts = pd.to_datetime(ta, utc=True, format="ISO8601", errors="coerce")
        if pd.isna(ta_ts):
            continue
        ta_date = ta_ts.tz_convert("America/New_York").date()
        if ta_date == today:
            out.add(str(tr.get("ticker", "") or "").strip().upper())
    return out


def _beta_tr_map(port_df, held_data: dict) -> "dict[str, dict]":
    """Per-ticker {beta, weight, market_value, price, shares} — reproduces
    risk_advisor.py's `tr_map` construction (the beta / weight / market-value legs
    and the price / share count the beta trim is sized on; this module doesn't need
    the other risk_advisor fields). `price` is None when unusable (the card reads
    that as 0.0); `shares` is `trim_sizing.exact_shares(row)` (0.0 = unknown)."""
    m: "dict[str, dict]" = {}
    if port_df is None or getattr(port_df, "empty", True):
        return m
    held_data = held_data or {}
    for _, row in port_df.iterrows():
        t = row.get("Ticker")
        if not t:
            continue
        bundle = held_data.get(t)
        rm = bundle.get("risk_metrics") if isinstance(bundle, dict) else None
        rm = rm if isinstance(rm, dict) else {}
        m[t] = {
            "beta":         _safe_float(rm.get("beta")),
            "weight":       _safe_float(row.get("Weight (%)")) or 0.0,
            "market_value": _safe_float(row.get("Market Value")) or 0.0,
            "price":        _safe_float(row.get("Price")),
            "shares":       exact_shares(row),
        }
    return m


def _build_beta_trim_row(
    port_df, port_risk, held_data, trades_df, fired_date: date,
) -> "dict | None":
    """Reproduces risk_advisor.py's beta-card trim (B2 C2: the pick is `beta_trim_size.pick`,
    the ONE pick the card also calls: names strictly above the book's beta, unrounded, ranked by
    weight x (beta - book beta), a same-day BUY skipped), then the card's own sized trim
    (`beta_trim_size.size`, shared with the card: the smaller of BETA_TRIM_MAX_FRACTION
    and the target-reaching whole-share sale; R6 C3) for the predicted new beta and the
    whole-share dollars — WITHOUT importing risk_advisor.py. A trim whose shown drop is 0.00
    (`beta_trim_size.shows_no_change`) is no trim, so no row, as on the card.

    Only fires when the live card itself would fire (beta > PORTFOLIO_
    BETA_ELEVATED, i.e. `beta_priority` HIGH/MEDIUM) and at least one
    contributor is above the book's beta and not bought today. Returns None
    otherwise — a day with no qualifying beta trim writes no beta_trim row, not
    a fabricated one.
    """
    if not port_risk or port_df is None or getattr(port_df, "empty", True):
        return None
    beta = _safe_float(port_risk.get("beta"))
    if beta is None or beta <= PORTFOLIO_BETA_ELEVATED:
        return None

    tr_map = _beta_tr_map(port_df, held_data or {})
    contribs = []
    for t, tr in tr_map.items():
        b, w = tr["beta"], tr["weight"]
        if b is not None and b > 0 and w > 0:
            contribs.append({
                "ticker": t, "beta": b, "weight": w,
                "market_value": tr["market_value"], "price": tr["price"],
                "shares": tr["shares"], "_contrib": b * w / 100,
            })
    if not contribs:
        return None

    bought_today = _bought_today_tickers(trades_df, fired_date)
    trim_row = beta_trim_size.pick(contribs, beta, bought_today)["row"]
    if trim_row is None:
        return None

    # pv on Home's total_val basis (the card's own portfolio_value): the book's market value.
    try:
        pv = float(port_df["Market Value"].sum())
    except Exception:
        pv = 0.0
    if not (pv > 0):        # also NaN: the card itself returns offline (no recs) without a value
        return None
    sz = beta_trim_size.size(
        beta, pv, PORTFOLIO_BETA_ELEVATED, trim_row["beta"], trim_row["market_value"],
        trim_row["weight"], trim_row["price"], trim_row["shares"], BETA_TRIM_MAX_FRACTION,
    )
    if beta_trim_size.shows_no_change(beta, sz["new_beta"]):
        return None                      # the card shows "no trim" for this book: no row
    new_beta = sz["new_beta"]
    trim_dollar = sz["trim_dollar"]

    return {
        "rec_type":               "beta_trim",
        "ticker":                 trim_row["ticker"],
        "sector":                 None,
        "fired_date":             _fired_date_str(fired_date),
        "source":                 _SOURCE,
        "metric_name":            "portfolio_beta",
        "metric_before":          beta,
        "metric_predicted_after": new_beta,
        "rec_dollars":            _safe_float(trim_dollar),
        "price_at_rec":           None,
        "candidates":             None,
        "corr_coverage_n":        None,
    }


# ── diversify_add ────────────────────────────────────────────────────────────

def _build_diversify_add_rows(
    port_df,
    sector_candidates: "dict | None",
    discovery_universe: "dict | None",
    portfolio_value: "float | None",
    avg_pairwise_corr: "float | None",
    corr_coverage_n: "int | None",
    fired_date_str: str,
    price_fn: "Callable[[str], float | None] | None" = None,
) -> "list[dict]":
    """One row per underweight diversifying sector's ADD rec that day.

    `ticker` = the FIRST candidate in that sector's surfaced pool (roster
    names first, by `diversifying_candidate_pool`'s own ordering). `metric_
    before` = the book's current avg_pairwise_corr (from the SAME EOD run's
    `portfolio_risk_snapshots` row — not recomputed); `metric_predicted_after`
    is always None — no "expected correlation after add" formula exists yet
    (confirmed against HEAD; `portfolio.expected_beta_after_add` covers beta
    only). `price_at_rec` is resolved via the caller-injected `price_fn` (a
    non-held ticker has no price in `port_df`/`held_data` — this module makes
    no fetch of its own).
    """
    if port_df is None or getattr(port_df, "empty", True):
        return []
    try:
        recs = diversification_recommendations(
            port_df, pd.DataFrame(), {},
            sector_candidates=sector_candidates or {},
            discovery_universe=discovery_universe or {},
            portfolio_value=portfolio_value if portfolio_value else 50_000.0,
            # div_result={} above carries no risk_pairs, so no PAIR_RISK /
            # PAIR_RISK_WITHHELD rec can be built and no sample is consulted.
            corr_coverage=None,
        )
    except Exception:
        return []

    rows: "list[dict]" = []
    for rec in recs or []:
        if rec.get("type") != "ADD":
            continue
        _raw_candidates = rec.get("candidates")
        candidates = [
            str(c).strip().upper()
            for c in (_raw_candidates if isinstance(_raw_candidates, list) else [])
            if c
        ]
        if not candidates:
            continue
        ticker = candidates[0]

        price_at_rec = None
        if price_fn is not None:
            try:
                price_at_rec = _safe_float(price_fn(ticker))
            except Exception:
                price_at_rec = None

        rows.append({
            "rec_type":               "diversify_add",
            "ticker":                 ticker,
            "sector":                 rec.get("sector"),
            "fired_date":             fired_date_str,
            "source":                 _SOURCE,
            "metric_name":            "avg_pairwise_corr",
            "metric_before":          _safe_float(avg_pairwise_corr),
            "metric_predicted_after": None,
            "rec_dollars":            None,
            "price_at_rec":           price_at_rec,
            "candidates":             candidates,
            "corr_coverage_n":        corr_coverage_n,
        })
    return rows


# ── single_name_concentration ───────────────────────────────────────────────

def _build_single_name_conc_rows(
    port_df, trades_df, fired_date: date, fired_date_str: str,
    rebal_trim_tickers: "set[str] | None" = None,
) -> "list[dict]":
    """One row per ticker over SINGLE_NAME_CEILING with score >=
    WEAK_CONVICTION_SCORE, OR a withheld/unmeasured score — reproduces (does
    NOT import) risk_advisor.py's conviction-independent single-name-overweight
    branch (`risk_advisor.py::build_risk_advisor_recommendations`'s
    single-name-concentration block — cited by name, not a line range, which
    has already drifted once), EQUITY-basis only (no gate_denom
    scaling — see module docstring).

    `rebal_trim_tickers`: tickers `_build_rebal_trim_rows` already emitted
    THIS SAME RUN — skipped here to avoid crediting one real SELL with two
    rows (this type and rebal_trim can both fire on an oversized+profitable+
    strong-conviction name). Same-day-BUY exclusion mirrors
    `_bought_today_tickers`.

    A row is skipped when the excess is under one share (a positive Price and
    `floor(excess_pp / 100 * pv / price + 1e-9) == 0`, the card's own rule,
    `concentration_recs.py`'s `_trim_shares`, on the UNROUNDED excess; R6 C3): the live
    card then shows no trim, so there is no call to record (2026-10-23). A missing /
    non-positive price keeps the row.
    """
    if port_df is None or getattr(port_df, "empty", True):
        return []
    rebal_trim_tickers = rebal_trim_tickers or set()
    bought_today = _bought_today_tickers(trades_df, fired_date)
    try:
        pv = float(port_df["Market Value"].sum())
    except Exception:
        pv = 0.0
    if not pv or pv <= 0:
        return []

    rows: "list[dict]" = []
    for _, row in port_df.iterrows():
        ticker = str(row.get("Ticker", "") or "").strip().upper()
        if not ticker or ticker in rebal_trim_tickers or ticker in bought_today:
            continue
        w = _safe_float(row.get("Weight (%)")) or 0.0
        # None-preserving — a withheld/NaN composite (fundamentals unavailable,
        # or an ETF with no cost data) must still fire this row, matching the
        # live card's fix (2026-10-02 audit H3): the ceiling is a pure SIZE
        # limit, independent of whether conviction could be measured at all.
        # Coercing a withheld score to 0.0 (the previous behavior here) would
        # always fail `score < WEAK_CONVICTION_SCORE` and silently EXCLUDE an
        # oversized withheld holding from capture — the same fail-open the
        # live card had, just in the historical-grading path instead.
        score_raw = _safe_float(row.get("Score"))
        if w < SINGLE_NAME_CEILING:
            continue
        if not (score_raw is None or score_raw >= WEAK_CONVICTION_SCORE):
            continue
        excess_pp = w - SINGLE_NAME_CEILING
        _px = _safe_float(row.get("Price"))
        # the card's floor on the unrounded excess (the rounded dollars can read one share
        # short or long at the boundary: 2 sh @ $271.10)
        if _px and _px > 0 and math.floor(excess_pp / 100.0 * pv / _px + 1e-9) == 0:
            continue
        rows.append({
            "rec_type":               "single_name_concentration",
            "ticker":                 ticker,
            "sector":                 None,
            "fired_date":             fired_date_str,
            "source":                 _SOURCE,
            "metric_name":            "single_name_pct",
            "metric_before":          _safe_float(w),
            "metric_predicted_after": _safe_float(SINGLE_NAME_CEILING),
            "rec_dollars":            _safe_float(round(excess_pp / 100.0 * pv)),
            "price_at_rec":           None,
            "candidates":             None,
            "corr_coverage_n":        None,
        })
    return rows


# ── sector_concentration ─────────────────────────────────────────────────────

def _build_sector_conc_rows(port_df, trades_df, fired_date: date, fired_date_str: str) -> "list[dict]":
    """At most ONE row per day — reproduces (does NOT import) risk_advisor.py's
    sector-concentration branch (risk_advisor.py:692-881), EQUITY-basis only.
    Like the live card, this names only the single WORST (highest raw
    market-value share) real sector (UNCLASSIFIED_SECTOR excluded, same as the live card — a
    concentration "breach" on the unclassified catch-all is a data-hygiene
    artifact, not a real correlated-sector risk), never every sector over
    threshold. `ticker` = the lowest-conviction trim candidate (score_raw
    ascending, same-day-BUY excluded); the FULL trim-candidate ticker list
    rides in `candidates` so attribution can credit a SELL of ANY of them.
    Fires at SECTOR_TRIM_TRIGGER on the raw market-value share (the live
    card's own HIGH threshold: the one point where 🏠 Act Today trims the
    sector). The live MEDIUM "Buys Held, No Trim" and OK cards have no row:
    nothing is recommended there. No row when there are zero score-eligible,
    not-same-day-bought candidates in the worst sector (nothing to attribute).
    """
    if port_df is None or getattr(port_df, "empty", True):
        return []
    bought_today = _bought_today_tickers(trades_df, fired_date)

    sector_holdings: "dict[str, list[dict]]" = {}
    for _, row in port_df.iterrows():
        ticker = str(row.get("Ticker", "") or "").strip().upper()
        if not ticker:
            continue
        sec = str(row.get("Sector", "") or "").strip() or UNCLASSIFIED_SECTOR
        w = _safe_float(row.get("Weight (%)")) or 0.0
        sector_holdings.setdefault(sec, []).append({
            "ticker":    ticker,
            "weight":    w,
            "market_value": _safe_float(row.get("Market Value")) or 0.0,
            "score_raw": _safe_float(row.get("Score")),
        })

    _raw = concentration_band.raw_sector_pcts(port_df)
    if not _raw:
        return []
    top_sec, top_pct = max(_raw.items(), key=lambda x: x[1])
    if top_pct < SECTOR_TRIM_TRIGGER:
        return []

    try:
        pv = float(port_df["Market Value"].sum())
    except Exception:
        pv = 0.0
    if not pv or pv <= 0:
        return []

    trim_eligible = sorted(
        (h for h in sector_holdings.get(top_sec, []) if h["score_raw"] is not None),
        key=lambda h: h["score_raw"],
    )
    candidates = [h["ticker"] for h in trim_eligible if h["ticker"] not in bought_today]
    if not candidates:
        return []

    # SectorTrimCashDenom: the same cash-basis size the live card gives (equity basis,
    # rounded UP like `risk_advisor`'s trim_target_dollar); None when it can't be sized.
    # Rows written before 2026-11-28 carry the old reinvest-basis figure (no reader and
    # no version column; the cutover date is recorded in docs/architecture.md).
    top_value = sum(h["market_value"] for h in sector_holdings.get(top_sec, []))
    cash_x = cash_trim_dollars(top_value, pv, SECTOR_ELEVATED, denom_shrinks=True)
    return [{
        "rec_type":               "sector_concentration",
        "ticker":                 candidates[0],
        "sector":                 top_sec,
        "fired_date":             fired_date_str,
        "source":                 _SOURCE,
        "metric_name":            "top_sector_pct",
        "metric_before":          _safe_float(top_pct),
        "metric_predicted_after": _safe_float(SECTOR_ELEVATED),
        "rec_dollars":            (_safe_float(math.ceil(cash_x))
                                   if cash_x is not None else None),
        "price_at_rec":           None,
        "candidates":             candidates,
        "corr_coverage_n":        None,
    }]


# ── orchestrator ─────────────────────────────────────────────────────────────

def build_rec_event_rows(
    fired_date: date,
    port_df,
    port_risk,
    held_data: "dict | None",
    trades_df,
    risk_snapshot: "dict | None",
    sector_candidates: "dict | None",
    discovery_universe: "dict | None",
    portfolio_value: "float | None",
    *,
    price_fn: "Callable[[str], float | None] | None" = None,
) -> "list[dict]":
    """Build every rec_events row for one EOD cron run.

    `risk_snapshot` is the SAME run's already-computed `portfolio_risk_
    snapshots`-shaped row (risk_metric_history.build_portfolio_risk_snapshot's
    return value) — reused for the diversify_add rows' `avg_pairwise_corr`/
    `corr_coverage_n`, never recomputed. Each of the six generators is
    independently try/excepted so one's failure can never blank the others
    (mirrors build_portfolio_risk_snapshot's own per-metric isolation).
    Returns [] (never None) when nothing qualifies today — an empty capture
    day is a real, complete answer, not a failure.

    `single_name_concentration` runs AFTER `rebal_trim` specifically so its
    dedup set (the tickers rebal_trim already emitted this run) is available
    — see `_build_single_name_conc_rows`'s own docstring.
    """
    fired_date_str = _fired_date_str(fired_date)
    risk_snapshot = risk_snapshot or {}
    rows: "list[dict]" = []
    rebal_trim_tickers: "set[str]" = set()
    # None = the earnings read failed: then no conc_trim row is written (the live card's window
    # couldn't be checked, so a row could record a trim the app never showed). Fail closed.
    _ed: "dict[str, int] | None" = None
    # True only when the rebal_trim dedup set was read cleanly: a failed read would let conc_trim
    # record names rebal_trim owns, and both rows would survive the collapse. Fail closed.
    _rebal_ok = False

    try:
        _rebal_skipped: "set[str]" = set()
        _rebal_failed: list = []
        _fd = fired_date.date() if hasattr(fired_date, "hour") else fired_date
        _ed = earnings_days_by_ticker(held_data, _fd)
        rebal_rows = _build_rebal_trim_rows(
            port_df, fired_date_str, _rebal_skipped,
            earnings_days=_ed, failed_out=_rebal_failed,
        )
        # Skipped (unsized) trims stay in the dedup set so no new
        # single_name_concentration row appears where none was written before.
        rebal_trim_tickers = {r["ticker"] for r in rebal_rows} | _rebal_skipped
        rows.extend(rebal_rows)
        _rebal_ok = not _rebal_failed
    except Exception:
        pass

    # A4 C3b-2: Act Today's >18% trim; skips every ticker rebal_trim emitted or skipped.
    if _ed is not None and _rebal_ok:
        try:
            rows.extend(_build_conc_trim_rows(port_df, fired_date_str, rebal_trim_tickers, _ed))
        except Exception:
            pass

    # A4 C1R: a retired type gets no new row (its existing rows still mature and grade).
    if "beta_trim" not in rec_events_readout.RETIRED_REC_TYPES:
        try:
            beta_row = _build_beta_trim_row(port_df, port_risk, held_data, trades_df, fired_date)
            if beta_row is not None:
                rows.append(beta_row)
        except Exception:
            pass

    try:
        rows.extend(_build_diversify_add_rows(
            port_df, sector_candidates, discovery_universe, portfolio_value,
            risk_snapshot.get("avg_pairwise_corr"), risk_snapshot.get("corr_coverage_n"),
            fired_date_str, price_fn=price_fn,
        ))
    except Exception:
        pass

    # A4 C3b-2: a retired type gets no new row (its existing rows still mature and grade).
    if "single_name_concentration" not in rec_events_readout.RETIRED_REC_TYPES:
        try:
            rows.extend(_build_single_name_conc_rows(
                port_df, trades_df, fired_date, fired_date_str,
                rebal_trim_tickers=rebal_trim_tickers,
            ))
        except Exception:
            pass

    try:
        rows.extend(_build_sector_conc_rows(port_df, trades_df, fired_date, fired_date_str))
    except Exception:
        pass

    return rows

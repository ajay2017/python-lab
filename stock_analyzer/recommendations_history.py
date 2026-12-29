"""
Recommendations History — retrospective on every pick Today's Brief has surfaced.

Reads the `recommendations` table (populated at brief-build time by app.py) and
cross-references it with the `trades` table to compute:
  - which recs got acted on (same-day trade with trigger_type='RECOMMENDATION')
  - realized + MTM outcome for acted recs (lifted from Trade Review's accounting)
  - "would-have-gained" outcome for missed recs (price_at_surface → current_price)
  - rollup metrics: action rate by period, by rec_type, by sector
  - composite-at-rec vs eventual outcome (the substrate for the eventual AI
    predictive layer — see project_ai_integration_strategy memory)

Pure logic — no Streamlit, no DB or API calls. Caller supplies:
  - recs_df         (pandas DataFrame from db.load_recommendations)
  - trades_df       (pandas DataFrame from db.load_trades)
  - current_prices  ({ticker: latest_price})
  - today           date — for marking still-open recs

All match windows are SAME-DAY: a rec is "acted" only when a trade with the
same ticker exists on the same calendar date in NY ET with
trigger_type='RECOMMENDATION'. Looser windows risk overstating action rate
and conflating distinct decisions.
"""

from datetime import date, datetime
from collections import defaultdict
from stock_analyzer.constants import COMPOSITE_STRONG_BUY, COMPOSITE_BUY, COMPOSITE_HOLD
from stock_analyzer.market_time import ET
from stock_analyzer.sector_labels import canonical_sector
from stock_analyzer.trade_day import et_day
from stock_analyzer.trade_entry_checks import session_hours
from stock_analyzer.util import (
    bq_score_or_none,
    t_score_or_none,
    val_score_or_none,
    sentiment_value_or_none,
)


def _f(v, default=0.0):
    if v is None:
        return default
    try:
        x = float(v)
        return default if x != x else x
    except (TypeError, ValueError):
        return default


def _to_date(v) -> date | None:
    if v is None:
        return None
    try:
        return v.date() if hasattr(v, "date") else date.fromisoformat(str(v)[:10])
    except Exception:
        return None


def _spy_return_pct(spy_close_by_date: dict | None, start_d: date | None,
                    today: date) -> float | None:
    """SPY % return from `start_d` to `today`, using the nearest trading-day
    close on-or-before each date. Returns None when the benchmark series is
    missing or doesn't cover the window. `spy_close_by_date` is {date: close}.
    The benchmark is the regime adjustment: a rec's alpha = its outcome minus
    this, so a down-market loss that still beat SPY reads as positive alpha.
    """
    if not spy_close_by_date or start_d is None:
        return None

    def _close_on_or_before(d: date):
        keys = [k for k in spy_close_by_date if k <= d]
        if not keys:
            return None
        return spy_close_by_date[max(keys)]

    p0 = _close_on_or_before(start_d)
    p1 = _close_on_or_before(today)
    if p0 is None or p1 is None or p0 <= 0:
        return None
    return (p1 - p0) / p0 * 100.0


# ── Capture (Watchlist ENTER_NOW rows) ──────────────────────────────────────

def build_enter_now_rows(recs: list[dict], held_tickers: set, rec_date,
                         sector_by_ticker: dict,
                         bundles_by_ticker: dict | None = None,
                         now_et: datetime | None = None,
                         lane_calls: dict | None = None) -> list[dict]:
    """
    Build `recommendations`-table rows for every ENTER_NOW card surfaced by
    📋 Watchlist this session, so that verdict gets graded through this same
    Recommendations History pipeline as new_pick/add_winner/buy_candidate —
    previously the one Watchlist action never persisted or measured.

    `now_et` (tz-aware, the caller's ET clock; WatchlistPreOpenFirstWriter,
    2026-11-28): on an NYSE trading day, before that day's open
    (`trade_entry_checks.session_hours`, `NYSE_REGULAR_OPEN_ET`) it returns [] —
    a pre-open page visit built its cards from the prior session's data and must
    not become the day's row (the first writer wins the upsert), which belongs to
    the 09:45 cron. At or after the open, on a weekend or on a holiday it changes
    nothing (the DB's own non-trading-day drop is untouched). None (the default,
    every other caller) keeps today's behaviour. A naive `now_et` is a caller bug
    and raises ValueError (it would be read in the server's zone).

    Filters to `action == "ENTER_NOW"` only. Every other action (NEAR_ENTRY,
    WAIT_ENTRY, WAIT_CATALYST, REMOVE, HOLD_OFF_EARNINGS, DATA_UNAVAILABLE)
    produces zero rows — only a fully-cleared entry call is worth grading.

    D1 (locked, not re-litigated here): already-held tickers are INCLUDED, not
    excluded. `match_recs_to_trades` already uses a uniform same-day
    RECOMMENDATION-trade match for every rec_type, and `compute_outcomes`
    derives alpha from the matched trade's own fill price/share count, never
    the position's blended cost basis — so an add-to-existing call is graded
    correctly with zero changes to either function. The only real gap is that
    fresh vs. add-to-existing calls would be indistinguishable in the pool, so
    `already_held` records which case this was, computed HERE from the
    caller's own held-ticker set (the reliable source at capture time) —
    never reconstructed later from trade history.

    `held_tickers` is matched case-insensitively. `sector_by_ticker` is looked
    up by the ticker's upper-cased form (the caller is expected to key it that
    way); an unmapped ticker resolves to "".

    `bundles_by_ticker` ({ticker: scored bundle}) supplies the five pillar
    columns. Added 2026-09-13 (data-integrity finding D8): a live check found
    100% of enter_now rows carried NULL t_score/bq_score/val_score/s_score/
    avg_sent, because this row literal simply never emitted them — unlike the
    new_pick writer, which has since 2026-08-01. Those columns feed F-225
    Portfolio Q&A's rec-outcome "why" answers, so without them an ENTER_NOW
    call can be graded but never explained. Grading itself is unaffected:
    `compute_outcomes` derives alpha from price and trades, never pillars.

    Lookup mirrors the new_pick writer verbatim (`app.py` ~5790-5813) so the
    two rec_types cannot drift: upper-cased key first, raw key as fallback, and
    `bq_score` falls back to the legacy `f_score` alias. OPTIONAL by design —
    omit it and every pillar column lands NULL, which is exactly today's
    behaviour, so this parameter cannot break an existing caller.

    Blank-provenance fields (`conviction`, `verdict`, `thesis`) match the
    `buy_candidate` capture convention in app.py — the Watchlist card's prose
    lives in `summary`/`detail`, deliberately not truncated into these columns.

    `lane_calls` ({TICKER upper: tag}, Watchlist lane call 2026-12-28; the cron's capture passes it):
    each row carries `lane_call` and `email_call` (the cron writes the same value to both,
    `watchlist_lane_call.email_call_for`). A ticker missing from the dict is `grow_unread`, never NULL
    (a post-ship writer never writes NULL). None (the default, every other caller) adds no key, so
    their batches stay byte-identical (`db.save_recommendations` then sends neither column).

    Never raises on its data; empty input or no ENTER_NOW cards returns [].
    """
    if now_et is not None:
        if not isinstance(now_et, datetime) or now_et.tzinfo is None:
            raise ValueError("now_et must be a timezone-aware datetime")
        _now = now_et.astimezone(ET)
        _hours = session_hours(_now.date())
        if _hours is not None and _now < _hours[0]:
            return []
    held_upper = {str(t).strip().upper() for t in (held_tickers or set())}
    sector_map = sector_by_ticker or {}
    bundle_map = bundles_by_ticker or {}
    rows: list[dict] = []
    for card in (recs or []):
        if not isinstance(card, dict) or card.get("action") != "ENTER_NOW":
            continue
        tk = card.get("ticker")
        tk_upper = str(tk).strip().upper()
        # Explicit `is None`, not `a or b or {}` — the bug-class
        # check_antipatterns exists to catch, and it flagged the first draft of
        # this line. The real safety here is the isinstance guard, not the
        # key chain: a TRUTHY non-dict (a stray string) passed the old `or`
        # chain and then raised AttributeError on `.get()`, aborting the entire
        # capture into the caller's except with attempted=0 — one malformed
        # bundle silently costing every row. Covered by
        # test_build_enter_now_rows_missing_or_malformed_bundle_is_not_a_crash.
        _b = bundle_map.get(tk_upper)
        if _b is None:
            _b = bundle_map.get(tk)
        if not isinstance(_b, dict):
            _b = {}
        rows.append({
            "ticker":           tk,
            "rec_date":         rec_date,
            "rec_type":         "enter_now",
            "price_at_surface": card.get("price"),
            "composite_score":  card.get("score"),
            "momentum_score":   None,
            "sector":           sector_map.get(tk_upper, ""),
            "conviction":       "",
            "verdict":          "",
            "thesis":           "",
            # Pillar capture (D8). Absent bundle -> every column None, i.e. the
            # pre-2026-09-13 behaviour, never a fabricated zero.
            #
            # bq_score/val_score/s_score/avg_sent are further sanitized (D24):
            # a bundle whose bq_available/val_available is False, or whose
            # sentiment was scored on zero headlines, carries a FABRICATED
            # neutral (fundamentals.py / valuation.py / sentiment.py) rather
            # than a real measurement. Persisting that as if measured would
            # let F-225 Portfolio Q&A assert "valuation 50" for a name whose
            # valuation was never actually scored. t_score follows the same
            # rule via t_available (C1 flag, C3 consumer, 2026-10-15): a
            # technical score that is unmeasured (too little history, or a
            # required reading couldn't be computed) is nulled, not
            # persisted as a measurement. Absent flag -> value kept (legacy).
            "s_score":          sentiment_value_or_none(_b.get("s_score"), _b),
            "avg_sent":         sentiment_value_or_none(_b.get("avg_sent"), _b),
            "t_score":          t_score_or_none(_b.get("t_score"), _b),
            "bq_score":         bq_score_or_none(_b.get("bq_score", _b.get("f_score")), _b),
            "val_score":        val_score_or_none(_b.get("val_score"), _b),
            "already_held":     tk_upper in held_upper,
            # Asset-type tag (R6 C9, EtfWeightsVersion), raw from the bundle
            # ("stock" / "etf"; None when the bundle is absent or lacks it, which
            # reads as "stock" downstream via asset_type.normalize). Going forward
            # only, no backfill. NOT folded into `weights_version`: the writer
            # (db.save_recommendations) stamps that with the equity
            # COMPOSITE_WEIGHTS_VERSION on EVERY row, ETF rows included, while an
            # ETF's composite is built under constants.ETF_COMPOSITE_WEIGHTS_VERSION
            # (1 at HEAD). Predictive Analytics scopes ETFs out on `asset_type`,
            # not on `weights_version`. Before any bump of
            # ETF_COMPOSITE_WEIGHTS_VERSION, add an `etf_weights_version` column
            # (DoD #8).
            "asset_type":       _b.get("asset_type"),
        })
        if lane_calls is not None:
            from stock_analyzer import watchlist_lane_call as _wlc   # lazy: it imports watchlist_lane
            _tag = _wlc.email_call_for(lane_calls.get(tk_upper))
            rows[-1]["lane_call"] = _tag
            rows[-1]["email_call"] = _wlc.email_call_for(_tag)
    return rows


# ── Match recs to trades ────────────────────────────────────────────────────

# Rec-type credit precedence when >1 same-day rec for the same ticker would
# otherwise be double-credited by ONE real matched trade (locked decision —
# docs/plans/data-foundation-strategy.md §2 A4): new_pick beats enter_now
# beats add_winner beats buy_candidate. Any unrecognized rec_type sorts last.
_REC_TYPE_CREDIT_RANK = {
    "new_pick": 0, "enter_now": 1, "add_winner": 2, "buy_candidate": 3,
    # Unsized "cleared every check, held back only by pacing" record: never
    # outranks a real pick or entry on the same ticker/day.
    "overflow_pick": 4,
}


def _dedup_acted_credit(matched: list[dict]) -> None:
    """
    Mutates `matched` in place — the recs-side dedup `match_recs_to_trades`
    itself was missing. The trade side is already deduped (first trade per
    (ticker, date) wins, via `trade_lookup.setdefault` above), but N rec rows
    for the SAME (ticker, rec_date) all look up the SAME `trade_lookup` entry
    and all land `acted_on=True` pointing at the identical trade — e.g. a
    same-day `new_pick` and `enter_now` for one name both get credited with
    the one real buy. Within any group of >1 acted rows sharing a (ticker,
    rec_date), keep `acted_on=True`/`acted_trade` on exactly ONE winner
    (`_REC_TYPE_CREDIT_RANK` precedence; tie-break earliest `surfaced_at`,
    then `id`) and force every other row in the group to `acted_on=False`,
    `acted_trade=None`.

    Does NOT touch the trade-side dedup or the same-day/UTC date semantics
    above — both are correct as-is.
    """
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for rec in matched:
        if rec.get("acted_on") and rec.get("acted_trade") is not None:
            groups[(rec["ticker"], rec["rec_date"])].append(rec)

    for group in groups.values():
        if len(group) <= 1:
            continue

        def _sort_key(rec):
            return (
                _REC_TYPE_CREDIT_RANK.get(rec.get("rec_type"), 99),
                str(rec.get("surfaced_at") or ""),
                rec.get("id") if rec.get("id") is not None else -1,
            )

        winner = min(group, key=_sort_key)
        for rec in group:
            if rec is not winner:
                rec["acted_on"] = False
                rec["acted_trade"] = None


def match_recs_to_trades(recs_df, trades_df) -> list[dict]:
    """
    For each recommendation, find a same-day trade with the same ticker and
    trigger_type='RECOMMENDATION'. Returns a list of dicts (one per rec)
    enriched with `acted_on`, `acted_trade` (the matching trade row or None),
    and normalized fields suitable for downstream consumption.

    SAME-DAY semantics: rec_date must equal traded_at's **ET** calendar date,
    read through `trade_day.et_day` (-> `trade_time.et_trade_date`). Acting a
    day later is treated as a distinct decision, not as following the
    recommendation. Only the TRADE's `traded_at` is read that way; `rec_date`
    is a plain date column and still goes through `_to_date` above.

    History: this said "in NY ET" until 2026-08-23 while the code took
    `str(v)[:10]`, the UTC date, and the docstring was changed to say UTC with a
    warning not to convert to ET. That warning held only while imported trades
    landed at midnight UTC (= the prior ET evening). `trade_time.normalize_traded_at`
    now re-anchors MARKED import rows (a broker_txn_id or an import notes marker) at load (`db.load_trades_or_none`, the one choke
    point every trades read passes through) to 16:00 ET on the same calendar day,
    so the ET date is right for imported rows. It is also right for a real
    19:00-19:59 EST fill, which the UTC reading dated one day late (row
    UtcDateTradedAtReaders: a `2026-12-10T19:30:00-05:00` fill missed a rec
    dated 12-10 and matched one dated 12-11).
    """
    if recs_df is None or len(recs_df) == 0:
        return []

    # Build a lookup: (ticker, date) → trade dict, restricted to RECOMMENDATION trigger
    trade_lookup: dict[tuple[str, date], dict] = {}
    if trades_df is not None and len(trades_df) > 0:
        for _, t in trades_df.iterrows():
            trig = str(t.get("trigger_type", "") or "").strip().upper()
            if trig != "RECOMMENDATION":
                continue
            td = et_day(t.get("traded_at"))
            tk = str(t.get("ticker", "")).strip().upper()
            if td is None or not tk:
                continue
            key = (tk, td)
            # Same-day, same-ticker, multiple RECOMMENDATION trades: keep the
            # first one (chronologically earliest by id, since trades_df is
            # ordered by traded_at desc — reverse to get earliest first).
            trade_lookup.setdefault(key, {
                "id":            t.get("id"),
                "action":        str(t.get("action", "") or ""),
                "shares":        _f(t.get("shares")),
                "price":         _f(t.get("price")),
                "cost_basis":    _f(t.get("cost_basis")),
                "realized_pnl":  _f(t.get("realized_pnl")),
                "traded_at":     t.get("traded_at"),
            })

    matched: list[dict] = []
    for _, r in recs_df.iterrows():
        rd  = _to_date(r.get("rec_date"))
        tk  = str(r.get("ticker", "")).strip().upper()
        key = (tk, rd) if rd is not None else None
        trade = trade_lookup.get(key) if key else None
        matched.append({
            "id":               r.get("id"),
            "ticker":           tk,
            "rec_date":         rd,
            "rec_type":         str(r.get("rec_type", "") or ""),
            "surfaced_at":      r.get("surfaced_at"),
            "price_at_surface": _f(r.get("price_at_surface"), None) if r.get("price_at_surface") is not None else None,
            "composite_score":  r.get("composite_score"),
            "momentum_score":   r.get("momentum_score"),
            # One sector vocabulary for every reader (sector_labels.py):
            # writers stored curated, raw-provider and scanner-bucket labels
            # (incl. a "Watchlist" placeholder). Canonicalised here, at the
            # shared read point, so stored data is never rewritten; the
            # stored label is kept as `sector_raw`.
            "sector":           canonical_sector(tk, r.get("sector")),
            "sector_raw":       str(r.get("sector", "") or ""),
            "conviction":       str(r.get("conviction", "") or ""),
            "verdict":          str(r.get("verdict", "") or ""),
            "thesis":           str(r.get("thesis", "") or ""),
            "acted_on":         trade is not None,
            "acted_trade":      trade,
            # Additive pass-throughs (None when the column is absent / NULL).
            # Predictive Analytics scopes on these: weights_version so a
            # composite from an older weight regime is never banded with a
            # current one, asset_type so an ETF (a different composite
            # formula) is never banded with a stock. Kept RAW here — the
            # None-vs-current / None-vs-stock decisions belong to the
            # consumer (predictive_analytics.prepare_population), not to
            # this matcher.
            "weights_version":  _opt_int(r.get("weights_version")),
            "asset_type":       _opt_str(r.get("asset_type")),
        })
    _dedup_acted_credit(matched)
    return matched


def _opt_int(v) -> int | None:
    """None/NaN/unparseable -> None, else int. A pandas int column with a
    NULL in it arrives as float64 (2.0 / NaN), so this normalizes both."""
    if v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if x != x:   # NaN
        return None
    return int(x)


def _opt_str(v) -> str | None:
    """None/NaN/blank -> None, else the stripped string."""
    if v is None:
        return None
    if isinstance(v, float) and v != v:
        return None
    s = str(v).strip()
    return s or None


# ── Outcome computation ─────────────────────────────────────────────────────

def compute_outcomes(matched: list[dict], current_prices: dict[str, float] | None,
                     today: date, spy_close_by_date: dict | None = None,
                     min_days: int = 0) -> list[dict]:
    """
    Add outcome fields to each matched rec:
      - outcome_pct      : float | None
                            • Acted BUY:  (current - trade.price) / trade.price * 100
                            • Acted SELL: realized_pnl / cost_basis * 100
                            • Missed:    (current - price_at_surface) / price_at_surface * 100
                            • None when no price reference
      - outcome_dollars  : float | None — share-aware where possible (acted) or
                            normalized to $1000 notional for missed (so cross-ticker
                            comparison isn't dominated by price level)
      - outcome_label    : 'win' | 'loss' | 'flat' | 'unknown'
      - days_since       : int — days from rec_date to today
      - spy_return_pct   : float | None — SPY % over rec_date→today (the regime
                            benchmark). None for acted SELLs (realized P&L spans an
                            unknown holding period that can't be benchmarked to a
                            single window) and when the SPY series is missing.
      - alpha_pct        : float | None — outcome_pct − spy_return_pct. This is the
                            regime-adjusted read: did the rec beat the market over
                            the same window? None whenever either input is None.
      - outcome_maturing : bool — True when the rec is younger than `min_days`
                            (calendar). Such recs are kept for display but excluded
                            from the scorecard aggregates (one session of wiggle
                            isn't an outcome). See REC_SCORE_MIN_DAYS.
      - alpha_unavailable_reason : str | None — WHY alpha_pct is None, recorded at
                            the branch that caused it. None whenever alpha_pct is
                            not None. One of "acted_sell_unbenchmarkable" (the
                            deliberate case above), "no_current_price" (the live
                            price fetch missed this ticker), "no_entry_reference"
                            (no price_at_surface on a missed rec, or a
                            non-positive trade price on an acted one), or one of
                            three DISTINCT benchmark causes: "no_spy_series" (no
                            series passed, or an empty one because the caller's
                            fetch failed), "no_rec_date" (no date to benchmark
                            from), "no_spy_window" (a real series that genuinely
                            doesn't reach this rec). `_spy_return_pct` collapses
                            all three into one None; they are separated here
                            because reporting an OUTAGE as "outside the series"
                            blames the user's data for a provider failure.
                            Recorded rather than re-derived
                            downstream: a consumer re-deriving these conditions
                            would drift from this function's real logic the first
                            time a branch here changes. Tallied by
                            `ungraded_reasons`.

    Pure read of current_prices / spy_close_by_date; no fetches. Caller is
    responsible for ensuring current_prices has every relevant ticker and that
    spy_close_by_date ({date: close}) covers the rec date range.
    """
    current_prices = current_prices or {}
    out: list[dict] = []
    for r in matched:
        rec = dict(r)   # don't mutate caller's data
        cur = current_prices.get(rec["ticker"])
        cur = float(cur) if (cur is not None and float(cur) > 0) else None
        # Set at whichever branch below forces alpha_pct to None; stays None when
        # alpha is computable. See the docstring — recorded here, never
        # re-derived by a consumer.
        rec["alpha_unavailable_reason"] = None

        if rec["acted_on"] and rec["acted_trade"]:
            t = rec["acted_trade"]
            t_action = t["action"].upper()
            if "SELL" in t_action:
                # Realized P&L authoritative from journal
                cost_b = t["cost_basis"] or (t["price"] * t["shares"])
                rec["outcome_pct"]     = (t["realized_pnl"] / cost_b * 100.0) if cost_b > 0 else None
                rec["outcome_dollars"] = round(t["realized_pnl"], 2)
            else:
                # BUY — mark to market on actual position
                if cur is not None and t["price"] > 0:
                    pct  = (cur - t["price"]) / t["price"] * 100.0
                    rec["outcome_pct"]     = pct
                    rec["outcome_dollars"] = round((cur - t["price"]) * t["shares"], 2)
                else:
                    rec["outcome_pct"]     = None
                    rec["outcome_dollars"] = None
                    rec["alpha_unavailable_reason"] = (
                        "no_current_price" if cur is None else "no_entry_reference"
                    )
        else:
            # Missed — what would-have-gained against price_at_surface
            pas = rec.get("price_at_surface")
            if pas is not None and pas > 0 and cur is not None:
                pct = (cur - pas) / pas * 100.0
                rec["outcome_pct"]     = pct
                # Normalize to $1000 notional so cross-ticker comparison is meaningful
                rec["outcome_dollars"] = round(pct / 100.0 * 1000.0, 2)
            else:
                rec["outcome_pct"]     = None
                rec["outcome_dollars"] = None
                # Both can be missing at once. A missing CURRENT price is
                # reported in that case, deliberately: it is the bucket that
                # carries a survivorship-bias direction, so attributing an
                # ambiguous row to it over-alarms rather than under-alarms —
                # the safe direction for a diagnostic.
                rec["alpha_unavailable_reason"] = (
                    "no_current_price" if cur is None else "no_entry_reference"
                )

        # Label
        op = rec["outcome_pct"]
        if op is None:
            rec["outcome_label"] = "unknown"
        elif op > 0.5:
            rec["outcome_label"] = "win"
        elif op < -0.5:
            rec["outcome_label"] = "loss"
        else:
            rec["outcome_label"] = "flat"

        # Days since rec_date
        rd = rec["rec_date"]
        rec["days_since"] = (today - rd).days if rd is not None else None

        # Regime benchmark + alpha. SELL outcomes are realized P&L over an
        # unknown holding period, so a single rec_date→today SPY window can't
        # fairly benchmark them — leave alpha None for those.
        is_sell_acted = bool(
            rec["acted_on"] and rec["acted_trade"]
            and "SELL" in rec["acted_trade"]["action"].upper()
        )
        if is_sell_acted:
            rec["spy_return_pct"] = None
            rec["alpha_pct"]      = None
            # Assigned unconditionally, not conditionally like the branch below:
            # a realized SELL is unbenchmarkable regardless of price
            # availability, so this is always the binding reason. (The acted-SELL
            # path above never enters the price branches that set a reason, so
            # there is nothing here to overwrite — but stating the reason
            # unconditionally keeps that independent of how that path evolves.)
            rec["alpha_unavailable_reason"] = "acted_sell_unbenchmarkable"
        else:
            spy_ret = _spy_return_pct(spy_close_by_date, rd, today)
            rec["spy_return_pct"] = round(spy_ret, 2) if spy_ret is not None else None
            rec["alpha_pct"] = (
                round(rec["outcome_pct"] - spy_ret, 2)
                if (rec["outcome_pct"] is not None and spy_ret is not None) else None
            )
            # Only if a price reason was not already recorded. A missing price
            # is per-ticker and actionable; a benchmark problem is one global
            # fact, so the price cause is the more useful attribution when both
            # hold.
            #
            # The three benchmark causes are kept SEPARATE because they are
            # physically different and _spy_return_pct collapses all three into
            # one None. Conflating them mislabels a provider OUTAGE as the
            # user's data being out of range: app.py's Predictive Analytics page
            # swallows a failed SPY fetch into an EMPTY DICT, and at least one
            # caller passes no series at all — in which case every mature row
            # would have read "dated outside the SPY series", blaming the
            # recommendation dates for a fetch failure. That is the
            # offline-sentinel-vs-empty-container class from CLAUDE.md, and it
            # would be worse than an unexplained count: the total reconciles
            # while the stated reason is false.
            if rec["alpha_pct"] is None and rec["alpha_unavailable_reason"] is None:
                if not spy_close_by_date:
                    rec["alpha_unavailable_reason"] = "no_spy_series"
                elif rd is None:
                    rec["alpha_unavailable_reason"] = "no_rec_date"
                else:
                    rec["alpha_unavailable_reason"] = "no_spy_window"

        # Maturity: too young to grade (one session of wiggle isn't an outcome).
        ds = rec["days_since"]
        rec["outcome_maturing"] = (ds is not None and ds < min_days)

        out.append(rec)
    return out


def ungraded_reasons(enriched: list[dict]) -> dict:
    """Why do MATURE recommendations fail to produce an `alpha_pct`?

    📊 Predictive Analytics showed "814 outcomes available → 344 used in this
    analysis" while its caption explained only the 64 excluded for immaturity.
    ~470 rows vanished with no stated reason, and every figure on that page —
    all six lenses and all four directive cards — rests on the survivors.

    Why that is more than a tidiness problem: `alpha_pct` is None whenever the
    live price fetch missed the ticker, and a failed lookup correlates with
    DELISTED / ACQUIRED / RENAMED names. That is a **non-random** exclusion,
    i.e. survivorship bias in an alpha measurement. The counts here are what
    make the difference between "benign, by design" and "the page overstates"
    answerable from the UI instead of by argument — same reason F-246 shipped a
    correlation observation count and F-247 a captured-day count.

    Buckets are mutually exclusive, sum to `n_ungraded`, and are TALLIED from
    the `alpha_unavailable_reason` that `compute_outcomes` records at the branch
    responsible. Nothing is re-derived here: a consumer re-deriving those
    conditions would drift from that function the first time a branch changes,
    which is precisely the class of defect this measurement exists to expose.

      acted_sell         — DELIBERATE, not a defect. Realized P&L spans an
                           unknown holding period, so a single rec_date→today
                           SPY window cannot fairly benchmark it.
      no_current_price   — the bias-carrying bucket. `tickers_no_price` names
                           them (sorted, deduplicated) so the list can be
                           eyeballed for dead tickers.
      no_entry_reference — no `price_at_surface` on a missed rec, or a
                           non-positive trade price on an acted one. A logging
                           gap; carries no particular bias direction.
      no_spy_series      — the caller passed no benchmark series, or an empty one
                           because its fetch failed. **A provider outage, not a
                           property of the recommendations**, and kept separate
                           from `no_spy_window` for exactly that reason: the
                           Predictive Analytics page swallows a failed SPY fetch
                           into an empty dict, so lumping these together would
                           have told the user every rec was "dated outside the
                           SPY series" during an outage. The exclusion is then
                           perfectly UNIFORM — the least biased case possible —
                           so it must never feed a non-randomness claim.
      no_rec_date        — the rec carries no date to benchmark from.
      no_spy_window      — a real series that genuinely does not reach this rec.
      unexplained        — **MUST be 0.** Non-zero means `compute_outcomes`
                           grew a None path this taxonomy does not know about,
                           so the other buckets no longer account for the
                           total. Surfaced rather than silently absorbed.

    Counts MATURE rows only — immature ones are already explained by the
    existing caption, and folding them in here would double-count the one
    exclusion the page always disclosed.
    """
    mature = [r for r in enriched if not r.get("outcome_maturing")]
    ungraded = [r for r in mature if r.get("alpha_pct") is None]

    tally = {
        "acted_sell": 0, "no_current_price": 0, "no_entry_reference": 0,
        "no_spy_series": 0, "no_rec_date": 0, "no_spy_window": 0,
        "unexplained": 0,
    }
    _KNOWN = {
        "acted_sell_unbenchmarkable": "acted_sell",
        "no_current_price":           "no_current_price",
        "no_entry_reference":         "no_entry_reference",
        "no_spy_series":              "no_spy_series",
        "no_rec_date":                "no_rec_date",
        "no_spy_window":              "no_spy_window",
    }
    no_price_tickers: set[str] = set()
    # Root-cause detail for `no_entry_reference` SPECIFICALLY, because that is
    # the bucket with an open question: on the live book it is 469 of 470, and
    # static analysis could not identify which writer produced them. `rec_type`
    # narrows the writer (the cron scan logs ONLY "new_pick" and has no
    # buy_candidate list at all, so a buy_candidate-heavy split means the
    # interactive path), and the date span answers the decision-relevant
    # question — whether the gap is still open or already closed. Deliberately
    # not generalised to every bucket: this is detail for a live investigation,
    # not a permanent per-bucket schema.
    ner_by_type: dict[str, int] = {}
    ner_dates: list[date] = []
    for r in ungraded:
        reason = r.get("alpha_unavailable_reason")
        bucket = _KNOWN.get(reason, "unexplained") if isinstance(reason, str) else "unexplained"
        tally[bucket] += 1
        if bucket == "no_current_price" and r.get("ticker"):
            no_price_tickers.add(str(r["ticker"]).strip().upper())
        elif bucket == "no_entry_reference":
            rt = str(r.get("rec_type") or "unknown").strip() or "unknown"
            ner_by_type[rt] = ner_by_type.get(rt, 0) + 1
            rd = r.get("rec_date")
            # isinstance, not a truthiness or hasattr check: rec_date can be
            # None on a legacy row, and datetime subclasses date so both work
            # for min/max.
            if isinstance(rd, date):
                ner_dates.append(rd)

    return {
        "n_mature":   len(mature),
        "n_graded":   len(mature) - len(ungraded),
        "n_ungraded": len(ungraded),
        **tally,
        # Rows dropped for a reason that is NOT by-design. The comparison the
        # caller renders against `n_graded` is deliberately a comparison of two
        # measured quantities ("more discarded than used"), not a tuned
        # constant — this module introduces no thresholds.
        #
        # NOTE for the caller: a large `n_droppable` does NOT by itself imply a
        # biased sample. Only `no_current_price` carries a bias direction;
        # `no_entry_reference` is a logging gap and a `no_spy_series` outage
        # excludes rows UNIFORMLY, which is the least biased case there is. Any
        # non-randomness claim must be gated on `no_current_price`, not on this.
        "n_droppable": tally["no_current_price"] + tally["no_entry_reference"]
                       + tally["no_spy_series"] + tally["no_rec_date"]
                       + tally["no_spy_window"] + tally["unexplained"],
        "tickers_no_price": sorted(no_price_tickers),
        # See the comment above the loop — investigation detail for the one
        # bucket whose root cause is open. Empty dict / None when that bucket is
        # empty, never a fabricated zero-date.
        "no_entry_reference_by_rec_type": dict(sorted(ner_by_type.items())),
        "no_entry_reference_earliest": min(ner_dates) if ner_dates else None,
        "no_entry_reference_latest":   max(ner_dates) if ner_dates else None,
    }


# ── Rollup metrics ──────────────────────────────────────────────────────────

def summary_stats(enriched: list[dict]) -> dict:
    """
    Headline metrics across the supplied recs (already filtered by caller for
    the desired date range / rec_type / etc.):

      n_total          : int
      n_acted          : int
      action_rate      : float (0–100) — n_acted / n_total
      n_wins / losses  : among priced outcomes
      best_pct / worst : largest gain / largest loss outcome
      avg_acted_pct    : mean outcome_pct for MATURE acted with priced outcome
      avg_missed_pct   : mean outcome_pct for MATURE missed with priced outcome
      missed_alpha     : avg_missed_pct - avg_acted_pct (positive = leaving money on table).
                         A RAW-return gap, not alpha: shown as the "missed-return gap";
                         the stored key keeps its name so saved reports still read.
      avg_acted_alpha  : mean alpha_pct (vs SPY) for mature acted — the regime-
                         adjusted read of whether acting beat the market
      avg_missed_alpha : mean alpha_pct (vs SPY) for mature missed
      n_maturing       : count of recs too young to grade (excluded from the
                         outcome means; still counted in n_total / n_acted)

    Action rate (n_acted / n_total) counts ALL recs — acting is known the day a
    rec surfaces. Only the OUTCOME aggregates exclude maturing recs (an outcome
    needs time to mean anything).
    """
    n_total    = len(enriched)
    n_acted    = sum(1 for r in enriched if r.get("acted_on"))
    n_maturing = sum(1 for r in enriched if r.get("outcome_maturing"))
    # Outcome aggregates: priced AND mature only.
    priced   = [r for r in enriched
                if r.get("outcome_pct") is not None and not r.get("outcome_maturing")]
    wins     = [r for r in priced if r["outcome_label"] == "win"]
    losses   = [r for r in priced if r["outcome_label"] == "loss"]
    acted_priced  = [r for r in priced if r["acted_on"]]
    missed_priced = [r for r in priced if not r["acted_on"]]

    def _mean(items, key="outcome_pct"):
        vals = [it[key] for it in items if it.get(key) is not None]
        if not vals:
            return None
        return round(sum(vals) / len(vals), 2)

    avg_acted   = _mean(acted_priced)
    avg_missed  = _mean(missed_priced)
    missed_alpha = (
        round(avg_missed - avg_acted, 2)
        if (avg_missed is not None and avg_acted is not None) else None
    )
    avg_acted_alpha  = _mean(acted_priced,  "alpha_pct")
    avg_missed_alpha = _mean(missed_priced, "alpha_pct")
    # Combined alpha across ALL graded (mature + priced) recs — acted or not.
    # The "did this band/verdict beat SPY?" read, regardless of whether the user
    # acted. Used by the AI Insights entry-quality-by-band bar (by_composite_band).
    avg_alpha = _mean(priced, "alpha_pct")

    best  = max(priced, key=lambda r: r["outcome_pct"]) if priced else None
    worst = min(priced, key=lambda r: r["outcome_pct"]) if priced else None

    def _bw(r):
        return {
            "ticker":      r["ticker"],
            "rec_date":    r["rec_date"],
            "outcome_pct": round(r["outcome_pct"], 2),
            "alpha_pct":   r.get("alpha_pct"),
            "acted_on":    r["acted_on"],
        }

    return {
        "n_total":      n_total,
        "n_acted":      n_acted,
        "n_maturing":   n_maturing,
        "action_rate":  round(n_acted / n_total * 100.0, 1) if n_total else None,
        "n_priced":     len(priced),
        "n_wins":       len(wins),
        "n_losses":     len(losses),
        "avg_acted_pct":    avg_acted,
        "avg_missed_pct":   avg_missed,
        "missed_alpha":     missed_alpha,
        "avg_acted_alpha":  avg_acted_alpha,
        "avg_missed_alpha": avg_missed_alpha,
        "avg_alpha":        avg_alpha,
        "best":  _bw(best)  if best  else None,
        "worst": _bw(worst) if worst else None,
    }


def by_rec_type(enriched: list[dict]) -> dict:
    """
    Action-rate + avg-outcome rollup keyed by rec_type
    ('new_pick' | 'add_winner' | 'buy_candidate').
    """
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in enriched:
        groups[r["rec_type"]].append(r)
    out = {}
    for rt, items in groups.items():
        out[rt] = summary_stats(items)
    return out


def _verdict_bucket(v: str) -> str:
    """Normalize the stored verdict string into a display bucket."""
    s = (v or "").strip().lower()
    if "confirm" in s:
        # "Engine-Confirmed" not bare "Confirmed" — matches
        # intelligence_report.py's qualifier for this same cross-check-verdict
        # concept, distinct from thesis_cluster.py's unrelated "Cluster
        # Confirmed" (2026-08-04 UX audit CA4/C5).
        return "Engine-Confirmed"
    if "conflict" in s:
        return "Conflicted"
    if "caution" in s:
        return "Caution"
    if "mixed" in s:
        return "Mixed"
    if "unverified" in s or "verify" in s:
        return "Unverified"
    return "Other / blank"


# Stable display order for the by-verdict rollup (best → worst signal quality).
_VERDICT_ORDER = ["Engine-Confirmed", "Conflicted", "Caution", "Mixed", "Unverified", "Other / blank"]


def by_verdict(enriched: list[dict]) -> list[dict]:
    """
    Action-rate + outcome + alpha rollup keyed by verdict bucket. This is the
    engine-quality view: it judges the App's actual recommendations
    (Engine-Confirmed) apart from the awareness feed it deliberately surfaces
    but steers you away from (Conflicted / Caution). Returns a list ordered
    best→worst signal quality so the table reads top-down.
    """
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in enriched:
        groups[_verdict_bucket(r.get("verdict"))].append(r)
    out: list[dict] = []
    for bucket in _VERDICT_ORDER:
        items = groups.get(bucket)
        if not items:
            continue
        out.append({"verdict": bucket, **summary_stats(items)})
    return out


def by_composite_band(enriched: list[dict]) -> list[dict]:
    """
    Bucket recs by composite_score band (Strong Buy / Buy / Hold-ish / None)
    so the user can see whether higher-composite recs actually convert and
    perform better than lower-composite ones.

    Bands: ≥75 (Strong Buy), 65–74 (Buy), 44–64 (Hold-zone), <44 (Sell-zone),
    None (not scored).
    """
    bands = [
        (f"Strong Buy (≥{COMPOSITE_STRONG_BUY})",             lambda c: c is not None and c >= COMPOSITE_STRONG_BUY),
        (f"Buy ({COMPOSITE_BUY}–{COMPOSITE_STRONG_BUY - 1})", lambda c: c is not None and COMPOSITE_BUY <= c < COMPOSITE_STRONG_BUY),
        (f"Hold zone ({COMPOSITE_HOLD}–{COMPOSITE_BUY - 1})", lambda c: c is not None and COMPOSITE_HOLD <= c < COMPOSITE_BUY),
        (f"Sell zone (<{COMPOSITE_HOLD})",                     lambda c: c is not None and c < COMPOSITE_HOLD),
        ("Unscored",                                           lambda c: c is None),
    ]
    out: list[dict] = []
    for label, pred in bands:
        bucket = [r for r in enriched if pred(r.get("composite_score"))]
        if not bucket:
            continue
        stats = summary_stats(bucket)
        out.append({"band": label, **stats})
    return out


def distinct_missed(enriched: list[dict], rec_types: tuple = ("new_pick",)) -> list[dict]:
    """
    Collapse MISSED **actionable** recommendations to one row per distinct ticker —
    the honest "new positions you were told to initiate but skipped" view.

    `rec_types` scopes what counts as actionable. Default = ("new_pick",): only names
    surfaced as "New Positions to Initiate" (they cleared all gates). The awareness-
    only "More Buy Candidates" feed (rec_type 'buy_candidate', incl. Conflicted /
    Unverified names the App steers you *away* from) is excluded — skipping those is
    correct behaviour, not a missed opportunity. Pass rec_types=None for all types.

    A ticker counts as missed only if NONE of its surfacings (ANY rec_type) were acted
    on — so a name you bought on a day it surfaced as a buy_candidate is not wrongly
    flagged. But the representative outcome and n_surfaced come from the ACTIONABLE
    surfacings only, taken from the EARLIEST priced + mature one (the first time the
    App told you to initiate it = the full opportunity window). Younger-than-maturity
    surfacings are ignored for the outcome but still counted toward n_surfaced.

    `outcome_dollars` here is per-$1k NOTIONAL (compute_outcomes normalises missed
    recs to $1000) — the honest cross-ticker magnitude, NOT a portfolio-level claim
    (you cannot buy every surfaced name; capital + concentration caps + gates bind).

    Returns rows sorted by alpha_pct desc (biggest missed winners first), each:
        ticker, first_rec_date, n_surfaced, verdict, outcome_pct, alpha_pct,
        outcome_dollars (per-$1k), outcome_label
    Tickers with no actionable priced + mature surfacing are skipped (can't grade).
    """
    by_tk: dict[str, list[dict]] = defaultdict(list)
    for r in enriched:
        by_tk[r["ticker"]].append(r)

    rows: list[dict] = []
    for tk, items in by_tk.items():
        if any(r.get("acted_on") for r in items):
            continue   # acted on via ANY surfacing → not a missed name
        # Actionable surfacings only (default: New Positions to Initiate).
        pool = [r for r in items if (rec_types is None or r.get("rec_type") in rec_types)]
        gradable = [
            r for r in pool
            if r.get("outcome_pct") is not None
            and not r.get("outcome_maturing")
            and r.get("rec_date") is not None
        ]
        if not gradable:
            continue
        rep = min(gradable, key=lambda r: r["rec_date"])
        rows.append({
            "ticker":          tk,
            "first_rec_date":  rep["rec_date"],
            "n_surfaced":      len(pool),
            "verdict":         rep.get("verdict") or "",
            "outcome_pct":     round(rep["outcome_pct"], 2),
            "alpha_pct":       rep.get("alpha_pct"),
            "outcome_dollars": rep.get("outcome_dollars"),
            "outcome_label":   rep.get("outcome_label"),
        })

    rows.sort(
        key=lambda x: (x["alpha_pct"] if x["alpha_pct"] is not None else x["outcome_pct"]),
        reverse=True,
    )
    return rows


def missed_split(distinct_rows: list[dict]) -> dict:
    """
    Summarise distinct-missed names into 'missed winners' (rose — a process miss)
    vs 'dodged losers' (fell — discretion paid off), with magnitudes. Split on
    outcome_label (win/loss by ±0.5%); alpha is the regime-adjusted companion read.

    All dollar figures are per-$1k notional (see distinct_missed) — selection
    quality, never a portfolio-level "you would have gained X%" counterfactual.
    """
    winners = [r for r in distinct_rows if r.get("outcome_label") == "win"]
    dodged  = [r for r in distinct_rows if r.get("outcome_label") == "loss"]
    flats   = [r for r in distinct_rows if r.get("outcome_label") == "flat"]

    def _avg(items, key):
        vals = [it[key] for it in items if it.get(key) is not None]
        return round(sum(vals) / len(vals), 2) if vals else None

    biggest_miss  = max(distinct_rows, key=lambda r: r["outcome_pct"]) if distinct_rows else None
    biggest_dodge = min(distinct_rows, key=lambda r: r["outcome_pct"]) if distinct_rows else None

    return {
        "n_distinct":       len(distinct_rows),
        "n_winners":        len(winners),
        "n_dodged":         len(dodged),
        "n_flat":           len(flats),
        "avg_winner_pct":   _avg(winners, "outcome_pct"),
        "avg_winner_alpha": _avg(winners, "alpha_pct"),
        "avg_dodged_pct":   _avg(dodged, "outcome_pct"),
        "avg_dodged_alpha": _avg(dodged, "alpha_pct"),
        "avg_per_1k":       _avg(distinct_rows, "outcome_dollars"),
        "biggest_miss":     biggest_miss,
        "biggest_dodge":    biggest_dodge,
    }


def signal_flow(enriched: list[dict], rec_types: tuple = ("new_pick",)) -> dict:
    """
    Distinct-ticker funnel for the signal-flow Sankey:
        actionable recs → acted / missed → win / loss / flat-or-open

    Consistent with `distinct_missed` and the rest of the page:
    - **Distinct by TICKER**, not instance counts — a name surfaced 15× counts once
      (avoids the surfacings-vs-distinct inflation).
    - Scoped to `rec_types` (default ("new_pick",) = New Positions to Initiate); the
      awareness-only buy_candidate feed is excluded.
    - **Acted** if the ticker was acted on via ANY surfacing (same safeguard as
      distinct_missed — a name bought on a buy-candidate day isn't called missed).
    - Win/loss counted on **MATURE** outcomes only (`outcome_maturing` excluded, per
      REC_SCORE_MIN_DAYS); maturing / ungraded tickers fall into 'flat-or-open' so the
      Sankey can never disagree with the win/loss aggregates elsewhere on the page.
      Representative = earliest mature surfacing (acted: earliest mature acted one).

    Returns a flat dict of counts:
        n_total, n_acted, n_missed,
        acted_win, acted_loss, acted_flat,
        missed_win, missed_loss, missed_flat
    """
    acted_tickers = {r["ticker"] for r in enriched if r.get("acted_on")}
    by_tk: dict[str, list[dict]] = defaultdict(list)
    for r in enriched:
        if rec_types is None or r.get("rec_type") in rec_types:
            by_tk[r["ticker"]].append(r)

    out = {
        "n_total": 0, "n_acted": 0, "n_missed": 0,
        "acted_win": 0, "acted_loss": 0, "acted_flat": 0,
        "missed_win": 0, "missed_loss": 0, "missed_flat": 0,
    }

    def _bucket(items, acted: bool):
        mature = [
            r for r in items
            if r.get("outcome_pct") is not None
            and not r.get("outcome_maturing")
            and r.get("rec_date") is not None
        ]
        pool = [r for r in mature if r.get("acted_on")] if acted else mature
        pool = pool or mature
        rep = min(pool, key=lambda r: r["rec_date"]) if pool else None
        return rep["outcome_label"] if rep else None

    for tk, items in by_tk.items():
        out["n_total"] += 1
        if tk in acted_tickers:
            out["n_acted"] += 1
            lbl = _bucket(items, acted=True)
            out["acted_win"]  += lbl == "win"
            out["acted_loss"] += lbl == "loss"
            out["acted_flat"] += lbl not in ("win", "loss")
        else:
            out["n_missed"] += 1
            lbl = _bucket(items, acted=False)
            out["missed_win"]  += lbl == "win"
            out["missed_loss"] += lbl == "loss"
            out["missed_flat"] += lbl not in ("win", "loss")

    return out


def skipped_names_avg_alpha(enriched: list[dict], rec_types: tuple = ("new_pick",)) -> "float | None":
    """Average alpha vs SPY (percentage points) of the names counted as SKIPPED in
    `signal_flow` (the monthly "Names you skipped" tile).

    Population, stated plainly: every matured, priced surfacing in `rec_types` scope
    (`outcome_pct` present, not `outcome_maturing`, `alpha_pct` present) of a ticker
    that was NEVER acted on via ANY surfacing of ANY rec_type in `enriched` (the acted
    set is built exactly as `signal_flow` builds it, over the full set).  A name bought
    on one day of its run therefore contributes none of its other surfacings, unlike
    `summary_stats["avg_missed_alpha"]`, which averages per-surfacing `acted_on=False`.
    Rounded to 2 dp like `summary_stats`; None when no such surfacing exists."""
    acted_tickers = {r["ticker"] for r in enriched if r.get("acted_on")}
    vals = [
        r["alpha_pct"] for r in enriched
        if (rec_types is None or r.get("rec_type") in rec_types)
        and r["ticker"] not in acted_tickers
        and r.get("outcome_pct") is not None
        and not r.get("outcome_maturing")
        and r.get("alpha_pct") is not None
    ]
    if not vals:
        return None
    return round(sum(vals) / len(vals), 2)


def report_viz_snapshot(enriched: list[dict], rec_types: tuple = ("new_pick",)) -> dict:
    """
    Everything the F-4 Monthly report's THREE visuals need, computed from ONE
    full (all-rec_type) enriched set so the decision-flow Sankey, the alpha-by-band
    bar, and the ranked missed-opportunity bar can never disagree with each other,
    with the headline counts, or with the Recommendations History page.

    Pass the FULL enriched (every rec_type in the window): `signal_flow` and
    `distinct_missed` detect "acted on via ANY surfacing" across rec_types (so a name
    bought on a buy-candidate day isn't mislabelled missed) and then scope the COUNTED
    names to `rec_types`. `by_composite_band` has no rec_type arg, so it is scoped here.

    That "acted via ANY surfacing" safeguard (and the "matches Recommendations
    History" promise) holds only for the older reports. The monthly report
    (`monthly_entry_calls.build_month`, C4b) passes ONLY the judged rows
    (acted / not acted by the shared entry-call rule, named in `rec_types` =
    `entry_call_action.ENTRY_CALL_REC_TYPES`), and replaces `bands` with the
    engine view; a bought call there is credited by a BUY in its own window only.

    The return is JSON-serialisable (ints, floats, strings, None) so it can be FROZEN
    alongside the saved report (db column `viz_json`) and re-rendered verbatim later —
    making a monthly report an immutable dated artifact rather than a live recompute
    that drifts as prices move and names mature. The app re-renders this same shape on
    the live-fallback path for reports saved before freezing.

        {
          "flow":         {n_total, n_acted, n_missed,
                           acted_win/loss/flat, missed_win/loss/flat},   # signal_flow
          "bands":        [{"band": str, "avg_alpha": float}, ...],      # scoped, avg_alpha not None
          "missed":       [{"ticker": str, "outcome_pct": float}, ...],  # distinct missed, for the bar
          "missed_split": {n_distinct, n_winners, n_dodged, n_flat},     # JSON-safe scalars only
        }
    """
    flow   = signal_flow(enriched, rec_types=rec_types)
    scoped = [r for r in enriched if rec_types is None or r.get("rec_type") in rec_types]
    bands  = [
        {"band": b["band"], "avg_alpha": b["avg_alpha"]}
        for b in by_composite_band(scoped)
        if b.get("avg_alpha") is not None
    ]
    missed_rows = distinct_missed(enriched, rec_types=rec_types)
    missed = [
        {"ticker": r["ticker"], "outcome_pct": r["outcome_pct"]}
        for r in missed_rows
    ]
    split = missed_split(missed_rows)
    # Keep only JSON-safe scalars from the split (biggest_miss/dodge carry date objects).
    missed_split_safe = {
        "n_distinct": split["n_distinct"],
        "n_winners":  split["n_winners"],
        "n_dodged":   split["n_dodged"],
        "n_flat":     split["n_flat"],
    }
    return {
        "flow":         flow,
        "bands":        bands,
        "missed":       missed,
        "missed_split": missed_split_safe,
    }


def engine_trust_by_band(enriched: list[dict]) -> list[dict]:
    """
    Action rate and alpha quality broken down by composite score band.

    Answers: "Did you trust the engine more at 75+ vs 65-74, and were you
    right to?" — the key self-awareness question for systematic investing.

    Bands:
      < 65   — below buy threshold (should not have been acted on; interesting if so)
      65–74  — BUY tier
      75+    — STRONG BUY tier

    Returns list of band dicts sorted by band floor ascending.  Each dict:
      band_label      — str display label
      band_floor      — int (for sorting)
      n_recs          — int  (mature + priced; excludes maturing rows)
      n_acted         — int
      action_rate     — float %
      avg_alpha_acted — float | None  (avg alpha_pct for acted rows with alpha)
      avg_alpha_passed— float | None  (avg alpha_pct for passed rows with alpha)
      edge_comment    — str plain-English read of the alpha comparison
    """
    def _band(score):
        try:
            s = float(score)
        except (TypeError, ValueError):
            return None
        if s < COMPOSITE_BUY:
            return (0, f"Below {COMPOSITE_BUY} (sub-threshold)")
        if s < COMPOSITE_STRONG_BUY:
            return (COMPOSITE_BUY, f"{COMPOSITE_BUY}–{COMPOSITE_STRONG_BUY - 1} (BUY)")
        return (COMPOSITE_STRONG_BUY, f"{COMPOSITE_STRONG_BUY}+ (Strong BUY)")

    # ETF rows excluded (ETF-support Phase 2b) — same filter
    # predictive_analytics.prepare_population already applies: an ETF
    # composite is a technical+cost blend with no fundamentals leg, not
    # comparable to the stock composite this band breakdown measures trust
    # against. None/anything-else normalizes to "stock" (asset_type.normalize).
    from stock_analyzer.asset_type import ASSET_TYPE_ETF, normalize as _asset_normalize

    buckets: dict[int, dict] = {}
    for r in enriched:
        if r.get("outcome_maturing"):
            continue
        if _asset_normalize(r.get("asset_type")) == ASSET_TYPE_ETF:
            continue
        result = _band(r.get("composite_score"))
        if result is None:
            continue
        floor, label = result
        if floor not in buckets:
            buckets[floor] = {
                "band_label":   label,
                "band_floor":   floor,
                "_n":           0,
                "_acted":       0,
                "_alpha_acted": [],
                "_alpha_passed":[],
            }
        b = buckets[floor]
        b["_n"] += 1
        alpha = r.get("alpha_pct")
        if r["acted_on"]:
            b["_acted"] += 1
            if alpha is not None:
                b["_alpha_acted"].append(float(alpha))
        else:
            if alpha is not None:
                b["_alpha_passed"].append(float(alpha))

    rows = []
    for floor, b in sorted(buckets.items()):
        n      = b["_n"]
        acted  = b["_acted"]
        ar     = round(acted / n * 100, 1) if n else 0.0
        aa     = round(sum(b["_alpha_acted"])  / len(b["_alpha_acted"]),  1) if b["_alpha_acted"]  else None
        ap     = round(sum(b["_alpha_passed"]) / len(b["_alpha_passed"]), 1) if b["_alpha_passed"] else None

        if aa is not None and ap is not None:
            if aa > ap:
                edge = f"Acting on this band delivered {aa - ap:+.1f}pp more alpha than passing — engine was right."
            elif ap > aa:
                edge = f"Passing on this band outperformed acting by {ap - aa:.1f}pp — you may be over-trusting the engine here."
            else:
                edge = "Acting and passing produced similar alpha — no clear edge signal."
        elif aa is not None:
            edge = f"Acted rows: avg {aa:+.1f}pp alpha. (No passed rows with outcomes to compare.)"
        elif ap is not None:
            edge = f"Passed rows: avg {ap:+.1f}pp alpha. (No acted rows with outcomes to compare.)"
        else:
            edge = "Insufficient outcome data to draw conclusions."

        rows.append({
            "band_label":       b["band_label"],
            "band_floor":       floor,
            "n_recs":           n,
            "n_acted":          acted,
            "action_rate":      ar,
            "avg_alpha_acted":  aa,
            "avg_alpha_passed": ap,
            "edge_comment":     edge,
        })

    return rows


def collapse_recs_by_ticker(
    enriched: list[dict], rec_types: tuple | None = ("new_pick",)
) -> list[dict]:
    """
    THE DEDUP INVARIANT, applied to this module's own row shape. The
    premarket cron writes one `new_pick` row per ticker, every single day it
    still qualifies — a name that stays a top pick for two weeks contributes
    ~10-14 rows for one real "should I buy this" decision. Feeding that raw
    list to `summary_stats`/`by_rec_type` double/N-counts one real decision,
    and — because a persistently-surfaced name and a briefly-surfaced one
    bias `missed_alpha`/`action_rate` unevenly — the distortion isn't a flat
    inflation, it's a persistence-weighted skew
    (`docs/plans/data-foundation-strategy.md` §2 A1).

    Mirrors `protective_track_record.collapse_by_ticker`'s earliest-anchor
    pattern (its own module docstring calls this "THE DEDUP INVARIANT"), not
    a shared generic module — this project's own control #1 explicitly
    rejects a premature shared abstraction across these three call sites.

    Membership scope: the distinct set of tickers having >=1 row whose
    `rec_type` is in `rec_types` (ALL tickers, if `rec_types is None`).

    Acted detection is CROSS-REC_TYPE, computed over the FULL input —
    `acted_tickers = {r["ticker"] for r in enriched if r.get("acted_on")}` —
    not the scoped subset. This is deliberate: a ticker eventually bought via
    a DIFFERENT rec_type's surfacing (e.g. bought on a day it was only a
    `buy_candidate`, not that day's `new_pick`) must not still pollute the
    missed pool with its earlier not-yet-acted `new_pick` days. Mirrors
    `distinct_missed`'s own "acted on via ANY surfacing" guard.

    For each scoped ticker, ONE representative row is picked (candidate pool
    grouped over the FULL input, not just the scoped rec_types):
      - ACTED arm (ticker in `acted_tickers`): candidate pool = that
        ticker's rows with `acted_on=True` (may be a different rec_type than
        the scope — the real trade outcome lives on whichever row was
        acted, regardless of which rec_type surfaced it). Anchor = earliest
        dated + priced (`outcome_pct is not None`) row, else earliest dated
        row, else the pool's first row — the same three-tier anchor as
        `protective_track_record.collapse_by_ticker`. `acted_on` is forced
        True on the representative.
      - MISSED arm (never acted): candidate pool = that ticker's rows within
        `rec_types` only. Same three-tier anchor. `acted_on` is forced False.

    Maturity is NOT filtered here — `outcome_maturing`/`outcome_pct`/
    `alpha_pct`/`rec_date`/`composite_score`/`verdict` are kept verbatim
    from the representative row; that stays `summary_stats`'s job, unchanged.

    Returns one dict per scoped ticker (order not guaranteed).
    """
    acted_tickers = {r["ticker"] for r in enriched if r.get("acted_on")}

    by_ticker_all: dict[str, list[dict]] = defaultdict(list)
    for r in enriched:
        tk = r.get("ticker")
        if tk:
            by_ticker_all[tk].append(r)

    scoped_tickers = {
        r["ticker"] for r in enriched
        if r.get("ticker") and (rec_types is None or r.get("rec_type") in rec_types)
    }

    def _anchor(pool: list[dict]) -> dict:
        dated = [r for r in pool if r.get("rec_date") is not None]
        priced_dated = [r for r in dated if r.get("outcome_pct") is not None]
        if priced_dated:
            return min(priced_dated, key=lambda r: r["rec_date"])
        if dated:
            return min(dated, key=lambda r: r["rec_date"])
        return pool[0]

    out: list[dict] = []
    for tk in scoped_tickers:
        rows = by_ticker_all[tk]
        if tk in acted_tickers:
            pool = [r for r in rows if r.get("acted_on")]
            rep = dict(_anchor(pool))
            rep["acted_on"] = True
        else:
            pool = [r for r in rows if rec_types is None or r.get("rec_type") in rec_types]
            rep = dict(_anchor(pool))
            rep["acted_on"] = False
        out.append(rep)
    return out


def engine_trust_headline(
    enriched: list[dict],
    min_calls: int,
    firm_calls: int,
) -> dict:
    """
    Compact trust-headline for the 🎯 Engine Track Record pointer card on the
    🧾 Summary page.  Scopes to ``rec_type == "new_pick"`` only —
    ``buy_candidate`` and ``add_winner`` are excluded from the headline.

    Operates on *enriched* — the output of :func:`compute_outcomes`; the
    caller is responsible for running the full ``match_recs_to_trades`` →
    ``compute_outcomes`` chain.  ``min_calls`` and ``firm_calls`` drive
    the band classification.

    Collapses to ONE representative row per distinct ticker first
    (`collapse_recs_by_ticker`, scoped to ``rec_types=("new_pick",)``) before
    computing anything else — the cron writes one row per ticker per day it
    stays a top pick, so an uncollapsed population double/N-counts one real
    decision and persistence-weights `missed_alpha` specifically (see
    `collapse_recs_by_ticker`'s docstring / `docs/plans/data-foundation-
    strategy.md` §2 A1). `acted_alpha`/`missed_alpha`/`n_acted_mature`/
    `since_date`/`band` are all now measured over distinct TICKERS, not rows.

    Returns a dict:
        acted_alpha    float | None — avg alpha_pct for mature acted new_pick
                                      tickers (sourced from summary_stats, not
                                      reimplemented)
        missed_alpha   float | None — avg alpha_pct for mature missed new_pick
                                      tickers
        n_acted_mature int          — count of DISTINCT acted new_pick tickers
                                      that are both mature AND have a priced
                                      outcome — the same population that
                                      summary_stats uses for avg_acted_alpha,
                                      so band classification, caption count,
                                      and alpha all describe one consistent
                                      set of calls
        since_date     date | None  — earliest rec_date across the collapsed
                                      representative set
        band           str          — "building" | "early" | "firm"
    """
    _empty: dict = {
        "acted_alpha":    None,
        "missed_alpha":   None,
        "n_acted_mature": 0,
        "since_date":     None,
        "band":           "building",
    }
    if not enriched:
        return _empty

    # ETF rows excluded (ETF-support Phase 2b) — same filter
    # predictive_analytics.prepare_population already applies to this exact
    # population. Filtered BEFORE the ticker collapse so an ETF surfacing can
    # never anchor or otherwise influence a stock ticker's representative row.
    from stock_analyzer.asset_type import ASSET_TYPE_ETF, normalize as _asset_normalize
    enriched = [r for r in enriched if _asset_normalize(r.get("asset_type")) != ASSET_TYPE_ETF]
    if not enriched:
        return _empty

    # One representative row per distinct new_pick ticker — see docstring.
    reps = collapse_recs_by_ticker(enriched, rec_types=("new_pick",))
    if not reps:
        return _empty

    # Aggregate via the existing summary_stats helper — no reimplementation of
    # outcome / alpha math.
    stats = summary_stats(reps)

    # n_acted_mature: acted TICKERS that have cleared the maturity window AND
    # have a priced outcome — the identical population that summary_stats
    # uses for avg_acted_alpha, so band classification, caption count, and
    # alpha all describe one consistent set of calls.  Unpriced acted reps (no
    # current price available) are excluded so they cannot inflate the band
    # or count beyond what the alpha is actually computed from.
    n_acted_mature = sum(
        1 for r in reps
        if r.get("acted_on") and not r.get("outcome_maturing")
        and r.get("outcome_pct") is not None
    )

    # since_date: earliest rec_date across the collapsed representative set.
    rec_dates = [r["rec_date"] for r in reps if r.get("rec_date") is not None]
    since_date = min(rec_dates) if rec_dates else None

    # Band classification based on how many matured acted calls we have.
    if n_acted_mature < min_calls:
        band = "building"
    elif n_acted_mature < firm_calls:
        band = "early"
    else:
        band = "firm"

    return {
        "acted_alpha":    stats.get("avg_acted_alpha"),
        "missed_alpha":   stats.get("avg_missed_alpha"),
        "n_acted_mature": n_acted_mature,
        "since_date":     since_date,
        "band":           band,
    }


def daily_volume(enriched: list[dict]) -> list[dict]:
    """
    For the recs-per-day chart: count of recs surfaced per rec_date, split
    by acted vs not. Returns list of {date, total, acted, missed} sorted by date.
    """
    by_day: dict[date, dict] = defaultdict(lambda: {"total": 0, "acted": 0, "missed": 0})
    for r in enriched:
        d = r.get("rec_date")
        if d is None:
            continue
        by_day[d]["total"] += 1
        if r["acted_on"]:
            by_day[d]["acted"] += 1
        else:
            by_day[d]["missed"] += 1
    return [
        {"date": d, **counts}
        for d, counts in sorted(by_day.items(), key=lambda x: x[0])
    ]


def trend_hold_notice(suppressions, start, end, trades=None) -> str | None:
    """RecHistoryTrendHoldSilent: the one line 📜 Recommendations History shows when
    the S&P 500 trend hold kept names from getting a buy call in the selected range.

    `suppressions` = `db.load_gate_suppressions()` rows (list of dicts or a frame;
    None = couldn't be read). Counts DISTINCT tickers with a binding (truthy
    `counterfactual`) G-37 / G-37g ledger row whose `rec_date` is in [start, end]
    (inclusive, plain dates). A Watchlist-lane G-37 row counts only when `trades` (the
    journal) shows no shares of the name at the start of that row's day: the ledger
    also keeps G-37 rows for names already held (an add isn't a would-be NEW buy call).
    A Grow Today add-lane G-37g row is the reverse: it counts only for a name held at
    the start of its day (a row for a flat name can only follow a same-day buy). An
    unknowable position (`trades` None / unreadable) is not counted for either lane;
    Grow Today new-pick G-37g rows always count. Returns:
      - None when the ledger was read and no name was held (nothing to say);
      - the "couldn't be read" line, with no count, when the ledger is None or can't
        be read (never "0 held");
      - the count line otherwise.
    Carries no trend label or date: the ledger rows don't hold one.
    """
    # Imported here: gate_held_buys -> entry_call_action -> this module.
    from stock_analyzer.gate_held_buys import (
        TREND_HOLD_GATES, _gate_id_text, _ledger_rows, _call_date, _norm_text,
        _truthy_flag, counts_given_position)
    rows = _ledger_rows(suppressions)
    if rows is None:
        return ("⚪ The hold ledger couldn't be read, so this page can't say whether "
                "the S&P 500 trend hold kept any names from getting a buy call in "
                "this range.")
    d0, d1 = _to_date(start), _to_date(end)
    names = set()
    for r in rows:
        if _gate_id_text(r.get("gate_id")) not in TREND_HOLD_GATES:
            continue
        if not _truthy_flag(r.get("counterfactual")):
            continue
        d = _call_date(r.get("rec_date"))
        tk = _norm_text(r.get("ticker"))
        if d is None or not tk:
            continue
        if (d0 is not None and d < d0) or (d1 is not None and d > d1):
            continue
        if not counts_given_position(_norm_text(r.get("lane")).lower(), tk, d, trades):
            continue
        names.add(tk)
    if not names:
        return None
    return (f"{len(names)} name(s) were held back by the S&P 500 trend hold on at least "
            "one day in this range (no buy call on those days). See 🛑 The Road Not Taken.")


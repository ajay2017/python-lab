"""
Gate Suppression Ledger — READOUT half (F-259 Phase 2).

The capture half (`gate_ledger.py` + `db.save_gate_suppressions`) already
ships and writes one row per gate-suppressed pick/add. This module answers
the question the capture half exists to eventually answer: **did the app's
own restraint help or hurt**, measured per-gate as forward alpha vs SPY over
the pre-registered `GATE_LEDGER_HORIZON_TRADING_DAYS` window
(`docs/plans/gate-suppression-ledger.md` §5).

Pure — no Streamlit, no DB, no network I/O. All price/SPY history is
dependency-injected by the caller (app.py's `_cached_spy` /
`_cached_historical_close`), mirroring
`predictive_analytics.forward_alpha_at_horizon`'s own pattern exactly — this
module reuses that function rather than writing a second alpha calculation
(§5: "do not write a second alpha").

**Redline (constants.py's GATE_LEDGER_* block): this is a RETROSPECTIVE
MEASUREMENT of the app's own past restraint. It feeds NO gate, NO
recommendation, NO composite, NO sizing path — awareness only. Every
threshold comparison in this feature lives HERE, never in app.py:
check_antipatterns.py's POLICY_DECISION_IN_RENDER rule fails a NEW
constants.py comparison landing in app.py/cron_runner.py.**

Two functions do the work:
  - `enrich_and_grade()` — per-row maturity + scope classification + alpha.
  - `grade_by_gate()`    — per-gate aggregation into a headline verdict,
                           mirroring `protective_track_record.protective_
                           headline`'s exact banding structure (with an
                           added distinct-ticker floor, §5's "K").
Plus `readout_footnotes()` — the §5a per-gate caveats a screen showing a
gate's number must disclose alongside it, so a bare count can't be
misread.

Scope filters applied per row (§5 / §5a — see each check's comment for the
citation):
  - `counterfactual != True`            → context, not evidence (§5, F3)
  - `gate_id == "G-01" and source != "app"` → a verdict over an empty set (§5, F1)
  - `ticker == "__MARKET__"` (G-23)      → no per-ticker instrument to price (§5a-3)
  - `lane == "new_pick"` rows additionally require `composite_score >= composite_buy`
    (§5a-1) — a NULL composite is excluded but counted SEPARATELY
    (`excluded_null_composite`), never silently folded either way. Add-lane
    rows (`lane == "add_winner"`) get NO composite filter: reaching an
    add-lane gate site already proves the name would have been an add.

No row is ever dropped from `enrich_and_grade`'s output — every row gets a
`status` tag, even an excluded one, so the counts a screen shows always sum
back to the input population.
"""
from __future__ import annotations

from datetime import date
from typing import Callable

from stock_analyzer import gate_registry
from stock_analyzer.constants import CORR_DANGER_PAIRS_THRESHOLD
from stock_analyzer.predictive_analytics import _advance_trading_days, forward_alpha_at_horizon

# ── row status tags ─────────────────────────────────────────────────────────
STATUS_NOT_MATURED = "not_matured"
STATUS_MATURED_UNPRICEABLE = "matured_unpriceable"
STATUS_MATURED_EVALUABLE = "matured_evaluable"
STATUS_EXCLUDED_COUNTERFACTUAL_FALSE = "excluded_counterfactual_false"
STATUS_EXCLUDED_SOURCE_MISMATCH = "excluded_source_mismatch"
STATUS_EXCLUDED_LOW_COMPOSITE = "excluded_low_composite"
STATUS_EXCLUDED_NULL_COMPOSITE = "excluded_null_composite"
STATUS_MARKET_WIDE = "market_wide"
# EtfBuyBarSplit C4: a G-41 shadow-count row (a fund, or the per-session `__MARKET__` marker).
# Never priced, never graded by alpha; read by stock_analyzer/etf_up_day_readout.py instead.
STATUS_SHADOW = "shadow"

_MARKET_TICKER = "__MARKET__"
_G01 = "G-01"
_G23 = "G-23"
_NEW_PICK_LANE = "new_pick"

# G06LaneMerged (readout-definitions batch 2, 2026-11-28): Grow Today's portfolio-beta
# holds are ledgered as "G-06g"; the same holds written before that split were
# written as "G-06" (lane new_pick / add_winner) next to the Watchlist's own G-06
# downgrades (lane "downgrade"). The readout re-labels the old rows so the two are
# graded apart.
_G06 = "G-06"
_G06G = "G-06g"
_GROW_TODAY_LANES = (_NEW_PICK_LANE, "add_winner")
# First calendar day "G-06g" rows were written as such (the day of the split;
# earlier Grow Today beta holds were stored as G-06).
G06G_FIRST_WRITTEN = "2026-11-29"


def _to_date(v) -> "date | None":
    """Best-effort date coerce — mirrors recommendations_history._to_date."""
    if v is None:
        return None
    try:
        return v.date() if hasattr(v, "date") else date.fromisoformat(str(v)[:10])
    except Exception:
        return None


def _norm_ticker(v) -> str:
    """Upper-stripped ticker — the one normalization every call/ticker count uses."""
    return str(v or "").strip().upper()


def _safe_float(x) -> "float | None":
    """NaN/None/non-numeric-safe float coerce. Used for composite_score (a
    filter input) and price_at_suppress (fed to forward_alpha_at_horizon,
    which already no-ops on a falsy/non-positive price, but a raw
    Decimal/str from the DB client must not raise before it gets there)."""
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    if v != v:   # NaN
        return None
    return v


def relabel_grow_today_beta_rows(rows: "list[dict] | None") -> "list[dict]":
    """Rows with every Grow Today beta hold carrying the id `G-06g`.

    A row stored as `G-06` in the `new_pick` / `add_winner` lane is a Grow Today
    hold (the Watchlist's G-06 downgrades use lane `downgrade`), so it is copied
    with `gate_id` `G-06g`; every other row passes through unchanged. Idempotent
    (a row already `G-06g` is left alone); the input is never mutated.
    """
    out: "list[dict]" = []
    for row in rows or []:
        if row.get("gate_id") == _G06 and row.get("lane") in _GROW_TODAY_LANES:
            row = dict(row)
            row["gate_id"] = _G06G
        out.append(row)
    return out


def enrich_and_grade(
    rows: "list[dict]",
    *,
    today: date,
    spy_close_by_date: dict,
    historical_close_fn: "Callable[[str, date, date], float | None]",
    horizon_trading_days: int,
    composite_buy: float,
) -> "list[dict]":
    """
    Classify + grade every gate_suppressions row, one at a time.

    Order of checks (each returns immediately on match — a row gets exactly
    one status):
      0. Shadow count (`gate_registry.is_shadow_row`: lane "shadow" / G-41, fund
         row or `__MARKET__` marker) → `shadow`. Never priced.
      1. Market-wide (`ticker == "__MARKET__"`, i.e. G-23) → `market_wide`.
         Never reaches `forward_alpha_at_horizon` — there is no instrument.
      2. Non-binding (`counterfactual is not True`) → `excluded_counterfactual_false`.
      3. G-01 over a non-`app` source → `excluded_source_mismatch`.
      4. New-pick lane (`lane == "new_pick"`) below/without a composite:
         `excluded_null_composite` (composite_score is None/non-numeric) or
         `excluded_low_composite` (composite_score < composite_buy).
      5. Maturity — `rec_date + horizon_trading_days` trading sessions vs
         `today`, checked BEFORE any fetch (mirrors
         `judgment_grading.grade_ticker_opinion`'s exact pattern) so "not
         matured yet" is never confused with a fetch failure below.
         → `not_matured` when still in the future (or `rec_date` is
         unparseable — treated as never-yet-matured rather than a fabricated
         evaluable state).
      6. Priced via `forward_alpha_at_horizon` (reused verbatim, not
         reimplemented), anchored at the rec-date CLOSE (`anchor="close"`,
         AlphaAnchorMismatch 2026-11-28: both legs run close -> close).
         `None` → `matured_unpriceable` (a genuine data gap:
         missing/non-positive `price_at_suppress`, or the rec-date close, the
         forward close or the SPY window couldn't be found) — counted
         separately from "not yet matured". Otherwise → `matured_evaluable`,
         with `alpha_pct` set to the (already dependency-injected, already
         rounded) result. The pre-amendment, call-time-price alpha is kept
         beside it as `alpha_pct_surface` (the legacy headline only; it never
         decides a status).

    Returns one dict per input row — the original fields plus `status` (one
    of the tags above) and `alpha_pct` (`None` for every status except
    `matured_evaluable`) and `alpha_pct_surface` (the call-time-price alpha, set
    only on a row that reached pricing). No row is ever dropped. Grow Today beta
    rows stored as `G-06` come out as `G-06g` (`relabel_grow_today_beta_rows`).
    """
    out: "list[dict]" = []
    for row in relabel_grow_today_beta_rows(rows):
        r = dict(row)
        r["alpha_pct"] = None
        r["alpha_pct_surface"] = None

        ticker = str(r.get("ticker", "") or "").strip().upper()
        gate_id = r.get("gate_id")
        lane = r.get("lane")
        source = r.get("source")
        counterfactual = r.get("counterfactual")

        # 0. A shadow-count row (G-41, lane "shadow") is a measurement of its own, never an
        #    alpha call: tagged first (the marker's ticker is `__MARKET__` too) and never priced.
        if gate_registry.is_shadow_row(r):
            r["status"] = STATUS_SHADOW
            out.append(r)
            continue

        # 1. Market-wide — no per-ticker instrument to price, ever (§5a-3).
        if ticker == _MARKET_TICKER or gate_id == _G23:
            r["status"] = STATUS_MARKET_WIDE
            out.append(r)
            continue

        # 2. Non-binding rows are context, not evidence (§5, F3).
        if counterfactual is not True:
            r["status"] = STATUS_EXCLUDED_COUNTERFACTUAL_FALSE
            out.append(r)
            continue

        # 3. G-01 is only meaningful over source='app' rows (§5, F1) — a
        #    cron row means risk_advisor recs were never even computed.
        if gate_id == _G01 and source != "app":
            r["status"] = STATUS_EXCLUDED_SOURCE_MISMATCH
            out.append(r)
            continue

        # 4. New-pick-lane composite filter (§5a-1). Add-lane rows
        #    (lane == "add_winner") and the never-reached tone lane get no
        #    such filter — reaching an add-lane site already proves the
        #    name would have been an add regardless of composite.
        if lane == _NEW_PICK_LANE:
            _cs = _safe_float(r.get("composite_score"))
            if _cs is None:
                r["status"] = STATUS_EXCLUDED_NULL_COMPOSITE
                out.append(r)
                continue
            if _cs < composite_buy:
                r["status"] = STATUS_EXCLUDED_LOW_COMPOSITE
                out.append(r)
                continue

        # 5. Maturity — checked before any fetch.
        rec_date = _to_date(r.get("rec_date"))
        if rec_date is None:
            r["status"] = STATUS_NOT_MATURED
            out.append(r)
            continue
        target_date = _advance_trading_days(rec_date, horizon_trading_days)
        if target_date > today:
            r["status"] = STATUS_NOT_MATURED
            out.append(r)
            continue

        # 6. Matured — price it. Reuses forward_alpha_at_horizon verbatim;
        #    this module never computes its own return/alpha arithmetic.
        _entry = _safe_float(r.get("price_at_suppress"))
        alpha = forward_alpha_at_horizon(
            ticker, rec_date, _entry,
            horizon_trading_days, spy_close_by_date, historical_close_fn,
            anchor="close",
        )
        r["alpha_pct_surface"] = forward_alpha_at_horizon(
            ticker, rec_date, _entry,
            horizon_trading_days, spy_close_by_date, historical_close_fn,
        )
        if alpha is None:
            r["status"] = STATUS_MATURED_UNPRICEABLE
            out.append(r)
            continue

        r["status"] = STATUS_MATURED_EVALUABLE
        r["alpha_pct"] = alpha
        out.append(r)

    return out


def _collapse_evaluable_by_ticker(evaluable: "list[dict]") -> "list[dict]":
    """
    LEGACY definition (kept for the "pre-2026-11-28" headline): one representative
    row per distinct ticker among the given rows, the earliest-dated row EVER
    (falling back to the group's first row when none parse as a date). A ticker
    suppressed in two separate episodes months apart still contributed only its
    first one (LedgerMeanFirstEpisode); `_collapse_evaluable_by_episode` is the
    current definition.
    """
    by_ticker: "dict[str, list[dict]]" = {}
    for r in evaluable:
        tk = _norm_ticker(r.get("ticker"))
        if not tk:
            continue
        by_ticker.setdefault(tk, []).append(r)

    out: "list[dict]" = []
    for rows in by_ticker.values():
        dated = [r for r in rows if _to_date(r.get("rec_date")) is not None]
        rep = min(dated, key=lambda r: _to_date(r["rec_date"])) if dated else rows[0]
        out.append(rep)
    return out


def _collapse_evaluable_by_episode(evaluable: "list[dict]") -> "list[dict]":
    """
    One representative row per (ticker, EPISODE) among already-`matured_evaluable`
    rows of ONE gate, so `mean_alpha_pct` measures one alpha per suppressed
    episode, not one per day a suppression persisted
    (`docs/plans/data-foundation-strategy.md` §2 A2) and not one per ticker ever
    (LedgerMeanFirstEpisode, 2026-11-28: a name suppressed again weeks later is a
    new episode and now counts).

    An episode is the SAME rule `enter_now_readout.group_episodes` uses: a
    ticker's rows at most `enter_now_readout.EPISODE_GAP_SESSIONS` NYSE sessions
    apart (measured from the previous row) are one episode; the representative is
    its earliest row (first in input order on a same-day tie, e.g. an app row and
    a cron row). A ticker whose rows have no parseable date is one episode
    represented by its first row; undated rows of a ticker that has dated ones
    are ignored, as in the legacy collapse.

    Scope is intentionally narrow: this only sets `mean_alpha_pct`'s input
    population. The call COUNTS and the banding (one call per distinct
    (ticker, rec_date), owner decision 2026-10-18) are computed separately by
    `_count_calls_by_status`.
    """
    # Lazy: enter_now_readout pulls the data / entry-regime import chain, which the
    # rest of this (otherwise light) module never needs.
    from stock_analyzer import enter_now_readout as eno

    by_ticker: "dict[str, list[dict]]" = {}
    for r in evaluable:
        tk = _norm_ticker(r.get("ticker"))
        if not tk:
            continue
        by_ticker.setdefault(tk, []).append(r)

    out: "list[dict]" = []
    for tk, rows in by_ticker.items():
        calls = []
        for r in rows:
            d = _to_date(r.get("rec_date"))
            if d is not None:
                calls.append({"ticker": tk, "rec_date": d, "_row": r})
        if not calls:
            out.append(rows[0])
            continue
        for ep in eno.group_episodes(calls, eno.EPISODE_GAP_SESSIONS):
            out.append(ep["first"]["_row"])
    return out


# Highest-precedence first. A call (one ticker on one day) can carry rows in
# several statuses when the app and the cron both recorded it; a call that was
# evaluated in any source is an evaluated call, so it counts once under the
# first status in this order that any of its rows has. Counterfactual-false
# outranks source-mismatch: for G-01 the only source that can evaluate it (app)
# said non-binding, so "non-binding" is the truer label than "wrong source".
_STATUS_PRECEDENCE = (
    STATUS_MATURED_EVALUABLE,
    STATUS_MATURED_UNPRICEABLE,
    STATUS_NOT_MATURED,
    STATUS_EXCLUDED_LOW_COMPOSITE,
    STATUS_EXCLUDED_NULL_COMPOSITE,
    STATUS_EXCLUDED_COUNTERFACTUAL_FALSE,
    STATUS_EXCLUDED_SOURCE_MISMATCH,
)


def _count_calls_by_status(gate_rows: "list[dict]") -> "dict[str, int]":
    """Group a gate's rows into CALLS keyed by (ticker, rec_date) and count each
    call once, under its highest-precedence status (`_STATUS_PRECEDENCE`).

    The `gate_suppressions` upsert key includes `source`, so an app row and a
    cron row for the same ticker/day/gate are two rows but ONE decision. A row
    with no ticker or an unparseable rec_date is its own call (unique key) —
    never merged with anything. Statuses outside the precedence tuple
    (market_wide) are ignored.
    """
    best: "dict[object, int]" = {}
    for i, r in enumerate(gate_rows):
        status = r.get("status")
        if status not in _STATUS_PRECEDENCE:
            continue
        tk = _norm_ticker(r.get("ticker"))
        d = _to_date(r.get("rec_date"))
        key = (tk, d) if (tk and d is not None) else ("__row__", i)
        rank = _STATUS_PRECEDENCE.index(status)
        if key not in best or rank < best[key]:
            best[key] = rank
    counts = {st: 0 for st in _STATUS_PRECEDENCE}
    for rank in best.values():
        counts[_STATUS_PRECEDENCE[rank]] += 1
    return counts


def grade_by_gate(
    enriched: "list[dict]",
    *,
    gate_ids: "tuple[str, ...]",
    min_calls: int,
    firm_calls: int,
    min_tickers: int,
) -> "list[dict]":
    """
    Aggregate `enrich_and_grade`'s output into one summary dict per gate id,
    in the SAME order as `gate_ids` (never re-sorted — a stable, predictable
    render order matters more than any ranking here).

    Banding mirrors `protective_track_record.protective_headline`'s exact
    if/elif/else structure, with one addition: TWO floors gate the
    building → early transition (§5's "N_min" and "K"), not just one — a
    gate needs both `min_calls` matured-evaluable CALLS (one per distinct
    (ticker, rec_date); owner decision 2026-10-18) AND `min_tickers`
    distinct tickers to leave "building". Only `min_calls`/`firm_calls`
    gate the early → firm transition; `min_tickers` never re-enters there
    (once a gate has cleared both floors once, later concentration in one
    ticker doesn't demote it back to "building").

    G-23 (market-wide, no per-ticker instrument — §5a-3) is handled as a
    special minimal case: no banding, no mean alpha, never counted toward
    the "no gate produced a verdict" retirement tally.
    """
    out: "list[dict]" = []
    for gid in gate_ids:
        # A shadow gate (G-41) is a count, not an alpha-graded restraint: no summary dict, so no
        # card and no "building" band is ever drawn for it (EtfBuyBarSplit C4).
        if gid in gate_registry.SHADOW_GATE_IDS:
            continue
        gate_rows = [r for r in enriched if r.get("gate_id") == gid]
        gate_description = gate_registry.GATE_IDS.get(gid, "")

        if gid == _G23:
            out.append({
                "gate_id": gid,
                "gate_description": gate_description,
                "market_wide": True,
            })
            continue

        evaluable = [r for r in gate_rows if r.get("status") == STATUS_MATURED_EVALUABLE]
        # Every count is in CALLS (one per distinct ticker/rec_date), so the
        # card's numbers share a unit (owner decision 2026-10-18).
        _calls = _count_calls_by_status(gate_rows)
        n_matured_evaluable = _calls[STATUS_MATURED_EVALUABLE]
        n_matured_evaluable_rows = len(evaluable)
        n_distinct_tickers_evaluable = len({
            _norm_ticker(r.get("ticker")) for r in evaluable if _norm_ticker(r.get("ticker"))
        })
        n_not_matured = _calls[STATUS_NOT_MATURED]
        n_matured_unpriceable = _calls[STATUS_MATURED_UNPRICEABLE]
        n_excluded_null_composite = _calls[STATUS_EXCLUDED_NULL_COMPOSITE]
        n_excluded_low_composite = _calls[STATUS_EXCLUDED_LOW_COMPOSITE]
        n_excluded_counterfactual_false = _calls[STATUS_EXCLUDED_COUNTERFACTUAL_FALSE]
        n_excluded_source_mismatch = _calls[STATUS_EXCLUDED_SOURCE_MISMATCH]

        # Two floors, both required to leave "building" (§5's N_min and K).
        if n_matured_evaluable < min_calls or n_distinct_tickers_evaluable < min_tickers:
            band = "building"
        elif n_matured_evaluable < firm_calls:
            band = "early"
        else:
            band = "firm"

        # mean_alpha_pct is measured over ONE representative row per (ticker,
        # episode), not over every matured_evaluable row — a persisted multi-day
        # suppression must not average into this mean once per day it persisted,
        # and a name suppressed again in a later episode counts again
        # (LedgerMeanFirstEpisode). The banding above counts one call per
        # (ticker, rec_date) — owner decision 2026-10-18 — so an app row and a
        # cron row for the same decision are one call.
        _collapsed_evaluable = _collapse_evaluable_by_episode(evaluable)
        n_alpha_episodes = len(_collapsed_evaluable)
        mean_alpha_pct = (
            round(sum(r["alpha_pct"] for r in _collapsed_evaluable) / n_alpha_episodes, 2)
            if n_alpha_episodes else None
        )
        # The pre-2026-11-28 definition, kept so the next look can compare it with
        # the old headline: the first-ever row per ticker, alpha anchored at the
        # call-time price. Only rows that reached pricing carry `alpha_pct_surface`.
        _legacy_rows = _collapse_evaluable_by_ticker([
            r for r in gate_rows
            if r.get("status") in (STATUS_MATURED_EVALUABLE, STATUS_MATURED_UNPRICEABLE)
            and r.get("alpha_pct_surface") is not None
        ])
        n_alpha_tickers_legacy = len(_legacy_rows)
        mean_alpha_pct_legacy = (
            round(sum(r["alpha_pct_surface"] for r in _legacy_rows) / n_alpha_tickers_legacy, 2)
            if n_alpha_tickers_legacy else None
        )

        since_dates = [d for d in (_to_date(r.get("rec_date")) for r in gate_rows) if d is not None]
        since_date = min(since_dates) if since_dates else None

        out.append({
            "gate_id": gid,
            "gate_description": gate_description,
            "market_wide": False,
            "n_matured_evaluable": n_matured_evaluable,
            # Raw evaluable row count (app + cron rows counted separately) —
            # additive, for a future caption; not rendered.
            "n_matured_evaluable_rows": n_matured_evaluable_rows,
            "n_distinct_tickers_evaluable": n_distinct_tickers_evaluable,
            "n_not_matured": n_not_matured,
            "n_matured_unpriceable": n_matured_unpriceable,
            "n_excluded_null_composite": n_excluded_null_composite,
            "n_excluded_low_composite": n_excluded_low_composite,
            "n_excluded_counterfactual_false": n_excluded_counterfactual_false,
            "n_excluded_source_mismatch": n_excluded_source_mismatch,
            # Collapsed-episode count mean_alpha_pct is actually averaged over
            # (>= n_distinct_tickers_evaluable: a ticker with two episodes
            # contributes two representatives).
            "n_alpha_episodes": n_alpha_episodes,
            "band": band,
            "mean_alpha_pct": mean_alpha_pct,
            # The pre-2026-11-28 headline (first-ever row per ticker, call-time
            # price anchor) and the ticker count it averaged over; None-safe.
            "mean_alpha_pct_legacy": mean_alpha_pct_legacy,
            "n_alpha_tickers_legacy": n_alpha_tickers_legacy,
            "since_date": since_date,
        })

    return out


def readout_footnotes(gate_id: str) -> "list[str]":
    """0-2 short caveats a screen showing `gate_id`'s number must disclose
    alongside it (§5a) — found by the Opus reviewer BEFORE any readout data
    existed, specifically because a naive reading of the raw count would
    draw a confident wrong conclusion. Every other gate id returns []."""
    if gate_id == _G06G:
        return [
            f"{_G06G} rows before {G06G_FIRST_WRITTEN} were written as {_G06} (this readout "
            f"re-labels them); a same-day cron Watchlist {_G06} row may be missing for "
            "those days (upsert collision).",
        ]
    if gate_id == "G-20":
        return [
            "This gate's binding (counterfactual=true) count is a bull-day-only "
            "undercount: the in-loop upgrade only fires when tone == 'bull', and "
            "the table is first-writer-wins, so an intraday flat→bull tone flip "
            "keeps the morning's non-binding row and discards the later binding "
            "one. A low count here must not be read as ‘the gate rarely binds.’",
        ]
    if gate_id == "G-26":
        return [
            "This gate only records when no EARLIER gate (G-20/G-24/G-16/"
            "G-01/G-04/G-09) already matched the same ticker in that render "
            "— a name caught by an earlier gate never reaches this one, so a "
            "low G-26 count does not mean standing danger-tier pairs are rare.",
            "G-25 cedes any pair that is ALSO at danger tier to this gate "
            "from G-26's ship date (2026-10-08) onward — a new cluster "
            f"pairing that happens to already be ≥ {CORR_DANGER_PAIRS_THRESHOLD:.2f} "
            "records here, never under G-25.",
        ]
    if gate_id == "G-25":
        return [
            "From G-26's ship date (2026-10-08) onward this gate CEDES any "
            f"pair already at ≥ {CORR_DANGER_PAIRS_THRESHOLD:.2f} to G-26, which is "
            "checked first — so a drop in this gate's count from that date "
            "is a re-attribution, not evidence that new clusters stopped "
            "forming. Rows written BEFORE that date were never subject to "
            "the cede and are directly comparable only among themselves.",
            "One ticker can legitimately hold BOTH a G-25 and a G-26 row "
            "from around the 2026-10-08 deploy, because the ledger's upsert "
            "key includes gate_id — the same day's suppression recorded "
            "under the old attribution and the new one is not a duplicate "
            "write bug.",
        ]
    _PRE_TRUST_NOTE = (
        "New-pick rows before 2026-10-15 recorded the composite before it was checked "
        "for stale data or an unmeasured pillar."
    )
    if gate_id == "G-07":
        return [
            _PRE_TRUST_NOTE + " The graded ones (composite at or above the "
            "Buy bar) were all long-listed large caps with no ETFs, so no "
            "contamination is evident, but they can't be re-verified.",
        ]
    if gate_id == "G-16":
        return [_PRE_TRUST_NOTE]
    if gate_id == "G-30":
        return [
            "Rows start with the first trading day after this gate shipped "
            "(2026-10-19 at the earliest). The add lane alone is tiny — it "
            "needs a bull day, a held Strong Buy with room above its stop and "
            "bad news at once — so the new-pick Skips carry the measurement. "
            "The add lane and curated new picks are effectively bull-day only: "
            "on a flat day a curated pick with negative news is held as a "
            "flat-day name before the Skip check, so it writes no row. Movers "
            "skip the flat-day check, so a mover's Skip can write a row on a "
            "flat day (app rows only; the cron scans no movers). A new pick "
            "with bad news and earnings within a few days counts here, not as "
            "an earnings wait, so the earnings hold would have kept some of "
            "these names out anyway. Only headlines whose title names the "
            "company count (F-309 was already live, so every row uses it). "
            "Scorer: new-pick rows and every cron row use raw VADER on the "
            "candidate's own headlines. App add-lane rows use the held "
            "headlines after the suppress-only LLM noise filter whenever the "
            "web service has an Anthropic key — and the key has been live in "
            "Railway since 2026-07-14 (first sentiment_llm_cache row; owner "
            "confirmed 2026-10-19), so every G-30 row was written with it on: "
            "no scorer change inside this gate's data. If the key is ever "
            "removed, date that change here (docs/plans/anthropic-key-enable.md).",
            "Pre-registered rule (written before any data): no review before "
            "this gate reaches the firm band. If the skipped and held names' "
            "forward alpha vs SPY is then positive and distinguishable from "
            "zero, the lead brings a proposal to narrow or drop the news check "
            "— an owner decision, never automatic. If it is not firm within 12 "
            "months of the first row, keep the check and record that its value "
            "was unmeasurable.",
        ]
    if gate_id == "G-31":
        return [
            "Live since 2026-10-20 (S-D). Expected to bind often: at ~2.6× "
            "leverage any holding above ~9.6% of the book is already ≥ 25% of "
            "net capital, so a high call count here mostly reflects leverage, "
            "not a strict gate.",
        ]
    if gate_id == "G-23":
        return [
            "Market-wide restraint (ticker=‘__MARKET__’) — there is no single "
            "instrument to price, so this gate is excluded from the evaluable "
            "tally by design, not because it hasn't produced enough data.",
        ]
    return []

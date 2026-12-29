"""Gate Suppression Ledger — capture-half builder.

Pure. No DB, no Streamlit, no clock reads. Takes `today` as an argument.
Called by cron_runner._run_scan (source="cron") and app.py (source="app")
after each Grow Today build.

Naming / lane semantics:
  - "new_pick"   : sites 1-2 (macro_blocked_picks, sector_blocked_picks)
  - "add_winner" : sites 3-9 (all add-to-winner suppression buckets)
  - "tone"       : G-23 bear-day synthetic row
  - "downgrade"      : G-05/G-06/G-13 (roadmap B2, 2026-09-13) — the name
    still renders, just weaker (Watchlist ENTER_NOW downgraded to
    NEAR_ENTRY). Alpha here does NOT mean "cost of not showing it" — the
    card was shown, just with a caveat.
  - "add_suppressed" : G-02/G-18 (roadmap B2) — a true suppression, same
    claim shape as "add_winner": the add vanished entirely (Rebalancer ADD,
    or Analysis's add-to-position sizing block).

sentinel contract — MUST branch `is None` vs `[]`:
  - grow is None  → offline; return [] (gates never ran — do not record)
  - grow is {}    → gates ran; no bucket key → no rows for that bucket
  - bucket is []  → gates ran; bucket checked and found nothing
  Both {} and [] yield no rows, but they are semantically distinct and
  must remain reachable separately in tests.

Roadmap B2 (2026-09-13): three additional pure builders below —
`build_watchlist_suppression_rows`, `build_rebalance_suppression_rows`,
`build_analysis_stop_suppression_row` — cover G-02/G-05/G-06/G-13/G-18, none
of which flow through `grow_today` (they live in watchlist_advisor.py,
rebalancer.py, and inline in app.py's Analysis page). `build_suppression_rows`
above is untouched by this addition. All 5 gate id literals are centralized
here (see `_WATCHLIST_KIND`) so tests/test_gate_registry.py's literal scan of
this file continues to cover them.
"""
from __future__ import annotations

from datetime import datetime

from stock_analyzer import gate_registry
from stock_analyzer.constants import (
    DETERIORATION_EXIT_DD_CEILING, DETERIORATION_EXIT_DD_PCT, DETERIORATION_TREND_MA,
    ENTRY_STRETCH_MAX_ATR, MARKET_TONE_BEAR_PCT, MARKET_TONE_BULL_PCT)
from stock_analyzer.market_time import ET
from stock_analyzer.trade_entry_checks import session_hours

# Bucket name → lane label.
_BUCKET_LANES: dict[str, str] = {
    "macro_blocked_picks":       "new_pick",
    "sector_blocked_picks":      "new_pick",
    "sector_blocked_adds":       "add_winner",
    "risk_blocked_adds":         "add_winner",
    "concentration_blocked_adds": "add_winner",
    "cooldown_adds":             "add_winner",
    "deterioration_blocked_adds": "add_winner",
    # G-25 (2026-10-06, docs/plans/cluster-add-gate.md) -- flows through
    # grow_today like G-20/G-24, so it gets a labelled bucket entry here
    # rather than a new standalone builder (unlike G-02/05/06/13/18, which
    # needed separate builders because they don't flow through grow_today).
    "cluster_blocked_adds":      "add_winner",
    # G-26 (2026-10-08, owner decisions ratified same day) — standing
    # danger-tier correlated pair, checked BEFORE G-25 in daily_briefing.py.
    # Same "flows through grow_today" shape as cluster_blocked_adds, so it
    # gets a labelled bucket entry here too, not a new standalone builder.
    # NOTE: grow_today's pacing / no-verdict disclosure lists ("overflow_picks",
    # "flat_day_held", "unevaluated_leads", "adds_paused") are DELIBERATELY NOT
    # added here — they are not gates, and must never produce a
    # gate_suppressions row (pinned in tests/test_gate_ledger.py).
    "pair_blocked_adds":         "add_winner",
    # G-30 (chunk 7b / N-B2, 2026-10-18) -- negative news. entry_held_adds only
    # carries a gate_id when the binding hold is news (stale/earnings/check_failed
    # items stay unlabelled and are skipped above); news_skipped only when the
    # reconciled "Skip -- Negative News" verdict fired (legacy-conflicted and
    # "Signals Disagree" skips stay unlabelled). Held vs not-held partition, so
    # one ticker is never in both lanes on a day.
    "entry_held_adds":           "add_winner",
    "news_skipped":              "new_pick",
    # G-31 (S-D, 2026-10-19) -- the add leaves no room under the whole-position
    # single-name / net-capital cap. Flows through grow_today like G-25/G-26.
    "room_blocked_adds":         "add_winner",
    # G-06 extended to Grow Today (beta-gate C2): a high-beta buy onto a high-beta
    # book. `beta_unknown_picks` is deliberately NOT listed: no gate id, no ledger
    # row (a "couldn't check" hold, not a measured breach). Likewise
    # `fit_unpriced_picks` (buy-check C5: a holding in the pick's sector couldn't be
    # priced) and an `entry_held_adds` item with check "fit_unpriced" (gate_id None,
    # skipped above): abstentions, never ledgered. Likewise `earnings_unknown_picks`
    # (buy-check C3b: the next earnings date couldn't be confirmed) and an
    # `entry_held_adds` item with check "earnings_unknown": no gate id, no ledger row.
    # Likewise `price_held_picks` (XcheckGrowTodaySize C1: the pick's two price sources
    # disagree) and an `entry_held_adds` item with check "price_dispute": no gate id, no
    # ledger row (an abstention; pinned in the tests).
    "beta_blocked_picks":        "new_pick",
    "beta_blocked_adds":         "add_winner",
    # G-37g (entry-holds Batch A1, 2026-11-30): the S&P 500 trend hold on Grow Today.
    # `trend_hold.apply_to_grow` moves the would-be new picks (ETF picks included) and
    # adds out of `new_picks` / `add_positions` into these two buckets, with the item's
    # gate_id "G-37g" ONLY for a hold (a `trend_unread` abstention carries None: skipped
    # above). `trend_held_other` (overflow / flat-day names) is deliberately NOT listed:
    # a pacing / flat-day hold is not a would-have-been call (pinned in the tests).
    "trend_held_picks":          "new_pick",
    "trend_held_adds":           "add_winner",
    # G-39g (ClusterWeightUncapped C2a, 2026-12-20): the correlated-group cap on Grow Today.
    # `group_cap.apply_to_grow` moves a held pick / add into these two buckets with gate_id
    # "G-39g" ONLY for a firm hold (a no-decision / unread hold carries None: skipped above).
    # `group_held_other` (overflow names) is deliberately NOT listed: not a would-have-been call.
    "group_held_picks":          "new_pick",
    "group_held_adds":           "add_winner",
    # G-41 (EtfBuyBarSplit C4, 2026-12-29): the fund up-day rule's SHADOW count. Lane "shadow" is
    # measure-only: never graded by alpha, never a held call (gate_registry.SHADOW_GATE_IDS).
    # Written ONLY by the cron on a day with no entry hold (see build_suppression_rows), plus one
    # `__MARKET__` marker row per such session whenever the bucket key is present.
    "etf_up_day_shadow":         gate_registry.SHADOW_LANE,
    # G-42g (D1 C3, 2026-12-29): the own-chart hold on Grow Today (a would-be new pick held while its
    # own chart reads EXIT; the next candidate fills the slot). The item carries gate_id "G-42g" ONLY
    # for a stock's firm hold; a fund's hold carries None (gate_suppressions has no asset_type
    # column; the ETF-lane precedent) and `deterioration_unread_picks` (an abstention) is
    # deliberately NOT listed: no gate id, no ledger row. Both skipped above on a None gate id.
    "deterioration_held_picks":  "new_pick",
}

# Readout-definitions batch 2 (G06LaneMerged, 2026-11-28): Grow Today's beta holds
# carry the item's own "G-06" (the Watchlist card's id), but the ledger records them
# under "G-06g" so the two populations are graded apart. Keyed by bucket, applied
# only to an item that already has a gate id (an unlabelled item is still skipped).
_BUCKET_GATE_ID: dict[str, str] = {
    "beta_blocked_picks": "G-06g",
    "beta_blocked_adds":  "G-06g",
    "trend_held_picks":   "G-37g",
    "trend_held_adds":    "G-37g",
    "group_held_picks":   "G-39g",
    "group_held_adds":    "G-39g",
}

# `entry_hold.check` values of a Grow Today hold that is a FINAL PASS over a fully
# evaluated day (trend_hold.apply_to_grow): the gates all ran, so the ledger rows of
# the other buckets stand. Every other entry_hold is an early return with no decision.
_FULL_EVALUATION_HOLD_CHECKS = ("trend", "trend_unread")

_MAX_REASON_LEN = 300


def build_suppression_rows(
    grow: "dict | None",
    *,
    rec_date,
    source: str,
    tone: "str | None" = None,
    sp500_pct: "float | None" = None,
) -> "list[dict]":
    """Build the rows to upsert into gate_suppressions.

    Parameters
    ----------
    grow:
        The grow_today dict returned by build_daily_briefing, or None when
        offline.  `None` means the gates never ran — return [] without
        recording anything.
    rec_date:
        The briefing date (date object or ISO string).
    source:
        "cron" or "app" — goes into the dedup key.
    tone:
        Market tone from the brief ("bull" | "flat" | "bear" | None).
    sp500_pct:
        S&P 500 same-day % change — used for the G-23 bear-day row.
    """
    # Offline: gates never ran. Recording "nothing suppressed" would be a lie.
    if grow is None:
        return []

    rec_date_str = (
        rec_date.isoformat() if hasattr(rec_date, "isoformat") else str(rec_date)[:10]
    )

    # Buy-check C4b: a day Grow Today HELD every entry (the market move couldn't
    # be read, or isn't today's session) made no gate decision at all, so there is
    # nothing to ledger -- not even a G-23 row, whatever `tone` the caller passes
    # (a failed read is not a bear read).
    # Entry-holds Batch A1: the trend hold is the one exception -- a final pass over a
    # fully evaluated day, so its buckets (G-37g) and every other bucket still ledger.
    if (isinstance(grow.get("entry_hold"), dict)
            and grow["entry_hold"].get("check") not in _FULL_EVALUATION_HOLD_CHECKS):
        return []

    # Bear day: the add + pick lane early-returns before any bucket is built,
    # so all buckets are absent (not just empty). Emit exactly ONE synthetic row
    # for the tone gate — the binding suppression that day.
    if tone == "bear":
        return [
            {
                "ticker":          "__MARKET__",
                "gate_id":         "G-23",
                "lane":            "tone",
                "counterfactual":  True,
                "gate_value":      sp500_pct,
                "gate_threshold":  MARKET_TONE_BEAR_PCT,
                "tone":            "bear",
                "composite_score": None,
                "momentum_score":  None,
                "sector":          None,
                "price_at_suppress": None,
                "reason":          None,
                "rec_date":        rec_date_str,
                "source":          source,
            }
        ]

    rows: list[dict] = []

    # G-41 (EtfBuyBarSplit C4): the shadow lane is written by ONE writer (the cron, which runs
    # every trading day without the app being opened) and only on a day with no entry hold at
    # all (a trend / trend_unread day holds the fund anyway, so counting it would be noise).
    _shadow_day = source == "cron" and grow.get("entry_hold") is None

    for bucket_name, lane in _BUCKET_LANES.items():
        bucket = grow.get(bucket_name)
        # Both None (key absent) and [] yield no rows; both are valid — the
        # caller's tests must reach each path to prove this is branched, not
        # collapsed.
        if not bucket:
            continue
        if lane == gate_registry.SHADOW_LANE and not _shadow_day:
            continue
        for item in bucket:
            gate_id = item.get("gate_id")
            if gate_id is None:
                # F4: never infer gate_id from the bucket name. Skip unlabelled
                # items — a missing label means step 2 missed a site, and a wrong
                # id is worse than a missing row.
                continue
            gate_id = _BUCKET_GATE_ID.get(bucket_name, gate_id)

            ticker = str(item.get("ticker", "")).strip().upper()
            if not ticker:
                continue

            # price_at_suppress: NULL when <= 0, per price_at_surface convention.
            # The producer stores the price as "price" (added at all 9 sites).
            _price = item.get("price")
            try:
                price_val: "float | None" = float(_price) if _price is not None else None
                if price_val is not None and price_val <= 0:
                    price_val = None
            except (TypeError, ValueError):
                price_val = None

            # reason: free text, truncated to 300 chars. Nothing may ever parse it.
            _reason = item.get("reason")
            reason = str(_reason)[:_MAX_REASON_LEN] if _reason is not None else None

            # Scores are explicit at the producer (daily_briefing.py sites 1-9).
            # Read directly; never infer from lane or the generic "score" key.
            composite_score = item.get("composite_score")
            momentum_score  = item.get("momentum_score")

            rows.append({
                "ticker":           ticker,
                "gate_id":          gate_id,
                "lane":             lane,
                "counterfactual":   item.get("counterfactual"),
                "gate_value":       item.get("gate_value"),
                "gate_threshold":   item.get("gate_threshold"),
                "tone":             tone,
                "composite_score":  composite_score,
                "momentum_score":   momentum_score,
                "sector":           item.get("sector"),
                "price_at_suppress": price_val,
                "reason":           reason,
                "rec_date":         rec_date_str,
                "source":           source,
            })

    # G-41 per-session MARKER (owner 2026-12-29): one `__MARKET__` row whenever the fund lane ran
    # on a cron bull / flat session with no entry hold, even with no fund held back. It lets the
    # readout tell "a flat day with no fund" from "the cron didn't run", and gives the readout
    # Grow's own 09:45 up-day read as the comparison day. Key PRESENT (even []) = the lane ran;
    # key absent = it didn't, so no marker. The unique key (ticker, rec_date, gate_id, source)
    # keeps it to one per session. A bear day returned above with G-23 only.
    if _shadow_day and tone in ("bull", "flat") and "etf_up_day_shadow" in grow:
        rows.append({
            "ticker":          "__MARKET__",
            "gate_id":         "G-41",
            "lane":            gate_registry.SHADOW_LANE,
            "counterfactual":  False,
            "gate_value":      sp500_pct,
            "gate_threshold":  MARKET_TONE_BULL_PCT,
            "tone":            tone,
            "composite_score": None,
            "momentum_score":  None,
            "sector":          None,
            "price_at_suppress": None,
            "reason":          None,
            "rec_date":        rec_date_str,
            "source":          source,
        })

    return rows


# ── Roadmap B2 (2026-09-13): G-02/G-05/G-06/G-13/G-18 builders ─────────────
#
# All 5 gate id literals are centralized here — never scattered across
# watchlist_advisor.py / rebalancer.py / app.py — so
# tests/test_gate_registry.py's literal scan of this file continues to catch
# a typo'd id with zero test-file changes.

# Watchlist card `suppression_kind` -> gate id. G-05/G-06 share one
# hard-breach card shape at watchlist_advisor.py (discriminated only by
# `gate["kind"]`); G-13 is the separate in-zone-R:R downgrade card. An
# ordinary NEAR_ENTRY card (e.g. the "approaching zone" branch) carries no
# `suppression_kind` at all and must never reach a row — see the builder's
# own guard below.
_WATCHLIST_KIND: dict[str, str] = {
    "sector": "G-05",
    "beta":   "G-06",
    "rr":     "G-13",
    # Shared new-entry check (docs/plans/shared-entry-check.md chunk 3): carried
    # by ENTRY_HELD cards only. stale/news/earnings/check_failed holds never
    # set a suppression_kind, so they never ledger (D3).
    "entry_macro": "G-28",
    "entry_tone":  "G-29",
    # Entry-holds Batch A1 (2026-11-30): the S&P 500 trend hold, written ONLY when the
    # trend is the sole hold on the card (watchlist_advisor._hold_suppression_kind).
    "entry_trend": "G-37",
    # ClusterWeightUncapped C2a (2026-12-20): the correlated-group cap on the Watchlist (inert
    # until C2b sends kind "group"). "group_unmeasured" / "group_unread" are deliberately NOT
    # here: a no-decision / couldn't-run hold writes no row.
    "group": "G-39",
    # B3 / entry timing C1 (2026-12): the price-stretch hold, written ONLY when the stretch is
    # the sole hold on the card (watchlist_advisor._hold_suppression_kind). `stretch_unread` is
    # deliberately NOT here: an abstention writes no row.
    "entry_stretch": "G-40",
    # D1 C2 (2026-12-29): the own-chart EXIT hold, written ONLY when it is the sole hold on the card
    # (or beside a price dispute) and the card is a stock (watchlist_advisor._hold_suppression_kind).
    # `deterioration_unread` is deliberately NOT here: an abstention writes no row.
    "entry_deterioration": "G-42",
}

# Short, fixed reason text per suppression_kind — the watchlist card itself
# already carries a long user-facing narrative (title/summary/detail); this
# is the ledger's own compact record, same shape as G-01's hardcoded reason.
_WATCHLIST_REASON: dict[str, str] = {
    "sector": "Sector at hard ceiling — ENTER_NOW downgraded to NEAR_ENTRY.",
    "beta":   "Portfolio beta + ticker beta both breached — ENTER_NOW downgraded to NEAR_ENTRY.",
    "rr":     "ENTER_NOW without a validated R:R — downgraded to NEAR_ENTRY.",
    "entry_macro": "Imminent HIGH macro event in the sector — Watchlist ENTER_NOW held today.",
    "entry_tone":  "Bear-day market tone — Watchlist ENTER_NOW deferred today.",
    "entry_trend": "S&P 500 trend Weakening or Falling — Watchlist ENTER_NOW held today.",
    "group": "Correlated group at or above the group cap — ENTER_NOW downgraded to NEAR_ENTRY.",
    "entry_stretch": (f"Price more than {ENTRY_STRETCH_MAX_ATR:g} ATRs above its 20-day average — "
                      "Watchlist ENTER_NOW held today."),
    "entry_deterioration": (f"Own chart reads EXIT (a {DETERIORATION_EXIT_DD_PCT:g}-"
                            f"{DETERIORATION_EXIT_DD_CEILING:g}% drop from its 3-month high, ATR-scaled, "
                            f"and under its {DETERIORATION_TREND_MA}-day average) — "
                            "Watchlist ENTER_NOW held today."),
}

# Action each ledgered kind rides on: the three fit gates downgrade to
# NEAR_ENTRY; the two entry-check kinds ride ENTRY_HELD cards.
_WATCHLIST_ACTION: dict[str, str] = {
    "entry_macro": "ENTRY_HELD",
    "entry_tone":  "ENTRY_HELD",
    "entry_trend": "ENTRY_HELD",
    "entry_stretch": "ENTRY_HELD",
    "entry_deterioration": "ENTRY_HELD",
}

# The two entry-check kinds describe a deferred NEW entry, so a ticker already in
# the portfolio can never be one (chunk 5, lead decision: measurement integrity).
# `held_tickers` filters ONLY these kinds; G-05/06/13 are untouched. `entry_trend` is
# deliberately NOT here (owner ruling 6, entry-holds Batch A1): the trend hold keeps a
# held ticker's row so the entry-regime readout's hold cell is not thinned by it.
# `entry_stretch` (B3, lead decision: measurement integrity) IS here: a held ticker is not a
# would-be NEW entry, and the Watchlist lane of Bought-while-held counts only not-held names.
# `entry_deterioration` (D1 C2) IS here too, for the same reason: a held ticker is not a would-be NEW entry.
_ENTRY_HOLD_KINDS = ("entry_macro", "entry_tone", "entry_stretch", "entry_deterioration")

# Short wording for the email's "(deferred yesterday — <reason>)" note, keyed by the
# ledger gate id (derived from _WATCHLIST_KIND -- no new id literals here).
WATCHLIST_HOLD_LABELS: dict[str, str] = {
    _WATCHLIST_KIND["entry_macro"]: "macro event",
    _WATCHLIST_KIND["entry_tone"]:  "market risk-off",
    _WATCHLIST_KIND["entry_trend"]: "market trend",
    _WATCHLIST_KIND["entry_stretch"]: "price stretched",
    _WATCHLIST_KIND["entry_deterioration"]: "own chart reads EXIT",
}


def build_watchlist_suppression_rows(
    recs: "list[dict] | None",
    *,
    rec_date,
    source: str,
    sector_by_ticker: "dict | None" = None,
    held_tickers: "set | list | None" = None,
    now_et: "datetime | None" = None,
) -> "list[dict]":
    """Build G-05/G-06/G-13 (NEAR_ENTRY downgrades) and G-28/G-29/G-37/G-40/G-42 (ENTRY_HELD
    holds) rows from Watchlist recommendation cards.

    `now_et` (tz-aware, the caller's ET clock; entry-holds Batch A1, the
    WatchlistPreOpenFirstWriter precedent): on an NYSE trading day, before that day's
    open, NO row of any kind is written (G-05/06/13 fit downgrades, G-28 / G-29 /
    G-37 holds) -- a pre-open page visit built its cards from the prior session's data,
    the ledger keeps the first write of the day, and the 09:45 cron owns the day's row.
    Batch A1 dropped only `entry_trend`; R3 ReadoutDefsTidy (1) extended it to every
    kind (owner Q3 2026-12-05; population footnote in docs/plans/entry-regime-check.md).
    At or after the open, on a weekend or a holiday, and for None (every other caller,
    incl. the cron) nothing changes. A naive `now_et` is a caller bug and raises
    ValueError.

    `held_tickers` (optional): tickers already in the portfolio. G-28/G-29 rows
    are NOT written for them -- a held name cannot be a deferred NEW entry, and
    such a row would be graded as a suppressed buy. G-05/06/13 are unaffected.
    None / empty = no filtering (legacy behaviour).

    `recs`: the list build_watchlist_recommendation() produces, one dict per
    ticker. Only a card that was actually downgraded or held carries a
    `suppression_kind` key (set at watchlist_advisor.py's hard-breach,
    in-zone-R:R and shared-entry-check hold sites) — an ordinary
    ENTER_NOW/WAIT_*/REMOVE/DATA_UNAVAILABLE card has no such key and is
    skipped. G-05/06/13 need `action == "NEAR_ENTRY"` AND a fit kind; G-28
    (macro, `entry_macro`) and G-29 (bear-day, `entry_tone`) need
    `action == "ENTRY_HELD"`. A hold bound by stale/news/earnings/check_failed
    carries no `suppression_kind` and records no row (plan D3).

    Sentinel: `recs` is None or [] → return [] (a missing/empty session means
    the gates never ran this pass — recording "nothing suppressed" would be
    a lie, same reasoning as build_suppression_rows' `grow is None` branch).
    """
    if not recs:
        return []

    rec_date_str = (
        rec_date.isoformat() if hasattr(rec_date, "isoformat") else str(rec_date)[:10]
    )
    sector_by_ticker = sector_by_ticker or {}
    _held = {str(t).strip().upper() for t in (held_tickers or []) if str(t).strip()}

    _pre_open = False
    if now_et is not None:
        if not isinstance(now_et, datetime) or now_et.tzinfo is None:
            raise ValueError("now_et must be a timezone-aware datetime")
        _now = now_et.astimezone(ET)
        _hours = session_hours(_now.date())
        _pre_open = _hours is not None and _now < _hours[0]

    if _pre_open:
        return []

    rows: list[dict] = []
    for card in recs:
        kind = card.get("suppression_kind")
        if not kind:
            continue
        if card.get("action") != _WATCHLIST_ACTION.get(kind, "NEAR_ENTRY"):
            continue
        gate_id = _WATCHLIST_KIND.get(kind)
        if gate_id is None:
            # Unknown suppression_kind — never guess a gate id (F4 precedent
            # from build_suppression_rows above: a wrong id is worse than a
            # missing row).
            continue

        ticker = str(card.get("ticker", "")).strip().upper()
        if not ticker:
            continue
        if kind in _ENTRY_HOLD_KINDS and ticker in _held:
            continue

        # price_at_suppress: NULL when <= 0, per price_at_surface convention.
        _price = card.get("price")
        try:
            price_val: "float | None" = float(_price) if _price is not None else None
            if price_val is not None and price_val <= 0:
                price_val = None
        except (TypeError, ValueError):
            price_val = None

        rows.append({
            "ticker":            ticker,
            "gate_id":           gate_id,
            "lane":              "downgrade",
            "counterfactual":    True,
            "gate_value":        card.get("gate_value"),
            "gate_threshold":    card.get("gate_threshold"),
            # G-29 is the bear-day deferral: record the tone it fired on.
            "tone":              "bear" if kind == "entry_tone" else None,
            "composite_score":   card.get("score"),
            "momentum_score":    None,
            "sector":            sector_by_ticker.get(ticker),
            "price_at_suppress": price_val,
            "reason":            _WATCHLIST_REASON.get(kind),
            "rec_date":          rec_date_str,
            "source":            source,
        })

    return rows


def build_rebalance_suppression_rows(
    risk_blocked_adds: "list[dict] | None",
    *,
    rec_date,
    source: str,
) -> "list[dict]":
    """Build G-02 rows from the Rebalancer's `risk_blocked_adds` bucket.

    `risk_blocked_adds`: rebalancer.build_rebalance_plan()'s
    "risk_blocked_adds" list — ADDs suppressed because Risk Advisor is
    already recommending a TRIM on the same ticker. A set-membership gate,
    like G-01 — no scalar gate_value/gate_threshold (gate_value=None,
    gate_threshold=None, matching G-01's own shape).

    Sentinel: `risk_blocked_adds` is None or [] → return [] (nothing to
    record — either the plan never ran, or genuinely nothing was blocked;
    the caller cannot distinguish the two from this bucket alone, same as
    every other bucket in build_suppression_rows).
    """
    if not risk_blocked_adds:
        return []

    rec_date_str = (
        rec_date.isoformat() if hasattr(rec_date, "isoformat") else str(rec_date)[:10]
    )

    rows: list[dict] = []
    for item in risk_blocked_adds:
        ticker = str(item.get("ticker", "")).strip().upper()
        if not ticker:
            continue

        _price = item.get("price")
        try:
            price_val: "float | None" = float(_price) if _price is not None else None
            if price_val is not None and price_val <= 0:
                price_val = None
        except (TypeError, ValueError):
            price_val = None

        _reason = item.get("reason")
        reason = str(_reason)[:_MAX_REASON_LEN] if _reason is not None else None

        rows.append({
            "ticker":            ticker,
            "gate_id":           "G-02",
            "lane":              "add_suppressed",
            "counterfactual":    True,
            "gate_value":        None,
            "gate_threshold":    None,
            "tone":              None,
            "composite_score":   item.get("composite_score"),
            "momentum_score":    None,
            "sector":            item.get("sector"),
            "price_at_suppress": price_val,
            "reason":            reason,
            "rec_date":          rec_date_str,
            "source":            source,
        })

    return rows


def build_analysis_stop_suppression_row(
    *,
    ticker: str,
    price,
    composite_score,
    stop,
    gap_pct,
    sector,
    rec_date,
    source: str,
) -> "dict | None":
    """Build one G-18 row from the Analysis page's stop-breach block.

    G-18: a held position with a breached stop suppresses the Analysis
    page's "add to position" sizing block (the red "⛔ Stop breached" banner
    already renders unconditionally — this call only CAPTURES that it fired).
    gate_value=price (the price that breached the stop), gate_threshold=stop.

    Sentinel: empty/blank `ticker` → return None (nothing to record — never
    a partial row).
    """
    ticker = str(ticker or "").strip().upper()
    if not ticker:
        return None

    rec_date_str = (
        rec_date.isoformat() if hasattr(rec_date, "isoformat") else str(rec_date)[:10]
    )

    # price_at_suppress: NULL when <= 0, per price_at_surface convention.
    try:
        price_val: "float | None" = float(price) if price is not None else None
        if price_val is not None and price_val <= 0:
            price_val = None
    except (TypeError, ValueError):
        price_val = None

    _gap_str = f"{gap_pct:+.1f}%" if isinstance(gap_pct, (int, float)) else "n/a"
    reason = (
        f"Held position stop breached (gap {_gap_str}) — add-on sizing suppressed."
    )[:_MAX_REASON_LEN]

    return {
        "ticker":            ticker,
        "gate_id":           "G-18",
        "lane":              "add_suppressed",
        "counterfactual":    True,
        "gate_value":        price,
        "gate_threshold":    stop,
        "tone":              None,
        "composite_score":   composite_score,
        "momentum_score":    None,
        "sector":            sector,
        "price_at_suppress": price_val,
        "reason":            reason,
        "rec_date":          rec_date_str,
        "source":            source,
    }

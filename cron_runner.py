#!/usr/bin/env python3
"""
Headless alert cron entry point (exit-discipline Phase 3 + pullback Phase 2 +
Today's-P&L EOD snapshot). Scheduled via 7 dedicated Railway native Cron Job
services (project `endearing-magic`: cron-premarket/cron-scan/cron-intraday/
cron-eod/cron-thesis/cron-maintenance/cron-broker), migrated off GitHub
Actions on 2026-08-07 after a platform-wide GitHub Actions incident
(2026-08-06) exposed the `schedule` trigger's documented best-effort delivery
(delayed/dropped runs under load). .github/workflows/alerts.yml is now
workflow_dispatch-only — manual re-runs / ad hoc testing only, no longer the
scheduled entry point. See memory `project_cron_railway_migration` for the
full history and per-service config.

SEVEN modes (one per ET trading day/week each):
  • premarket (~08:00 ET) — recompute PROTECTIVE signals (stop / EXIT / risk-off)
    and email only when the action set changed. (exit-discipline Phase 3)
  • scan (~09:45 ET, post-open) — run the sector scanner headlessly and persist
    the result to scanner_cache so the Home buy-candidate / Grow-Today new-pick
    lists populate on a COLD load without the user running the ~20s scanner.
  • intraday (~11:30 ET) — mid-morning pullback entry-window check.
  • eod (~16:30 ET, post-close) — (a) write today's daily_snapshot so the
    Today's-P&L baseline is deterministic even on unviewed days; (b) a REACTIVE
    pullback email if the market actually fell ≥ threshold today. (pullback P2 +
    Today's-P&L EOD)
  • thesis (~18:00 ET Sunday) — AI thesis reviews for all open positions that
    have a user_thesis written at BUY entry (one LLM call per position, saves
    to thesis_reviews table; inert without ANTHROPIC_API_KEY), followed by the
    weekly debrief and (first Sunday of the month only) the monthly report.
  • maintenance (Saturday) — idempotent reference-data backfills (analyst
    anchor prices, vol-forecast history) plus the ticker-liveness/reference-
    shelf sweep. Never touches a gate or the composite score.
  • broker (any cadence the Railway service is set to) — SnapTrade (Robinhood)
    balance sync + transaction import; dormant until the user completes the
    one-time connect flow. Position drift is computed live in the app, not
    here. (docs/plans/snaptrade-broker-integration.md)

Mode = $ALERT_RUN_MODE if it's one of scan|intraday|thesis|debrief|monthly|
maintenance|broker — set directly as a fixed per-service variable on those
Railway services (or via the workflow_dispatch mode input on a manual GitHub
run) — else derived from the ET hour (≥12:00 ET ⇒ eod, else premarket);
premarket/eod are never taken as a direct override value, only ever
hour-derived, so those two Railway services set no ALERT_RUN_MODE at all.
All output → stdout (the Railway/Actions deploy log). Ships INERT: no
RESEND_API_KEY ⇒ compute + log, send nothing.

EXIT CODES (updated 2026-08-16, 2026-12-08). Returns 1, not 0, when:
  • a Sunday thesis-lane sub-job raises (thesis/debrief/monthly), or
  • ANY lane finds Supabase unreadable — see _handle_db_unavailable.
The second case is why every lane can now exit non-zero. Previously a DB
outage made every lane log one line, return 0 and record a HEALTHY
heartbeat, so an outage was indistinguishable from "nothing to report" —
including on the pre-market protective lane, whose whole job is to tell
you about stop breaches and EXIT signals. A non-zero exit makes Railway's
own run list say so too, and feeds main()'s status="failed" heartbeat.
Exits 143 (128 + SIGTERM) when Railway stops the run mid-flight (a redeploy or
manual stop): _on_sigterm emails, pings healthchecks /log and writes a
status="failed" heartbeat, then exits via os._exit. A SIGTERM that lands during
the end-of-run reporting is ignored so the final heartbeat completes.
A weekly lane (thesis, maintenance) run on its off day without ALERT_FORCE=1
returns 0 and writes NOTHING (no heartbeat, no healthcheck ping): see
stock_analyzer/cron_fire_day.py.

Env: SUPABASE_URL/SUPABASE_KEY (service-role) · FINNHUB_API_KEY/FMP_API_KEY/
FRED_API_KEY (optional providers) · RESEND_API_KEY/ALERT_EMAIL_TO/ALERT_EMAIL_FROM
· ALERT_RUN_MODE (scan|intraday|thesis|debrief|monthly|maintenance|broker) ·
ALERT_FORCE=1 (bypass guards) · ALERT_TEST_EMAIL=1 (synthetic delivery test) ·
ALERT_PROTECTIVE_ROW=1 / EOD lane uses row 2 in alert_state. The broker lane
additionally needs SNAPTRADE_CLIENT_ID/SNAPTRADE_CONSUMER_KEY — a Personal
SnapTrade API key (not Commercial), which has no separate per-user
credential — see stock_analyzer/snaptrade_client.py.
"""

import hashlib
import math
import os
import signal
import sys
import threading
import time
from datetime import datetime, timedelta

import pytz

from stock_analyzer import broker_connection
from stock_analyzer import broker_held   # WatchlistHeldSetIgnoresBroker B-f: the held-set log / footer / failure line
from stock_analyzer import broker_orders
from stock_analyzer import broker_sync
from stock_analyzer import cron_fire_day
from stock_analyzer import db
from stock_analyzer import effective_capital as _effective_capital
from stock_analyzer import healthcheck_ping
from stock_analyzer import snaptrade_client
from stock_analyzer import trade_time
from stock_analyzer import yf_watch
from stock_analyzer.account import compute_account_snapshot
from stock_analyzer.constants import (
    ALERT_EMAIL_HOUR_ET, ALERT_EOD_HOUR_ET, SNAPTRADE_SYNC_MAX_TXN_LOOKBACK_DAYS,
    CRON_INTRADAY_START_HOUR_ET, MARGIN_MAINTENANCE_RATE, ACCOUNT_CASH_STALE_DAYS,
    ACCOUNT_SNAPSHOT_REPAIR_LOOKBACK_DAYS, ENTRY_STRETCH_MAX_ATR,
)
from stock_analyzer import account_snapshot_autorepair as _acct_autorepair
from stock_analyzer.risk_metric_history import build_portfolio_risk_snapshot
from stock_analyzer.rec_events_capture import build_rec_event_rows
from stock_analyzer.data import is_trading_day, trading_sessions_between
from stock_analyzer.util import safe_html, sentiment_value_or_none
from stock_analyzer.headless_alert_engine import (
    compute_protective_alerts, compute_eod, compute_morning_picks,
    compute_watchlist_entries, _build_context, run_daily_budget,
)
from stock_analyzer import hold_reasons
from stock_analyzer import earnings_xcheck
from stock_analyzer import eod_session_closes as _eod_session_closes
from stock_analyzer import held_stop_carry as _held_stop_carry
from stock_analyzer import held_stop_floor as _held_stop_floor
from stock_analyzer import held_stop_view as _held_stop_view
from stock_analyzer import held_stop_wiring as _held_stop_wiring
from stock_analyzer import stop_basis_notice as _stop_basis_notice
from stock_analyzer import journal_read
from stock_analyzer import llm
from stock_analyzer import llm_health
from stock_analyzer import llm_usage
from stock_analyzer import budget_room
from stock_analyzer import cap_room   # ClusterWeightUncapped C5b: the post-trade sector / group rooms
from stock_analyzer import macro_read
from stock_analyzer import morning_email
from stock_analyzer import trend_hold
from stock_analyzer import group_cap   # ClusterWeightUncapped C3: the check names the Watchlist log line reads
from stock_analyzer import group_cap_surfaces
from stock_analyzer import news_feed
from stock_analyzer import watchlist_lane
from stock_analyzer import watchlist_lane_checks
from stock_analyzer import watchlist_lane_call   # WatchlistLaneCall: the D-B log line
from stock_analyzer import email_day_call   # HeldDayEmailBuyWords: what the email states for the names it prints no size for
from stock_analyzer import email_held_list   # D1 C5: the 📋 names the email is not buying, each with its call
from stock_analyzer import watchlist_card_call   # D1 C5: `is_called`, for the held rows' decision
from stock_analyzer import entry_stretch   # B3 C2: fmt_over prints a stretch past the limit as it is
from stock_analyzer import exit_signal_capture
from stock_analyzer import behind_close_guard
from stock_analyzer import protective_coverage
from stock_analyzer import pullback_book
from stock_analyzer import protective_resend as _protective_resend
from stock_analyzer import regime_read
from stock_analyzer import young_coverage
from stock_analyzer import benchmark_age
from stock_analyzer import risk_window
from stock_analyzer import scan_freshness as _scan_freshness
from stock_analyzer import owner_sectors
from stock_analyzer import cron_reach_lines
from stock_analyzer import sector_coverage
from stock_analyzer import sector_unpriced
from stock_analyzer import tone_freshness as _tone_freshness
from stock_analyzer import wash_sale_note
from stock_analyzer.notify import (
    render_alert_email, render_test_email, render_pullback_email,
    render_daily_action_email, render_intraday_entry_email, send_email_resend,
    render_db_outage_email, render_liveness_email,
    render_data_quality_email, render_llm_monitor_email,
)

_ET = pytz.timezone("America/New_York")
_PROTECTIVE_ROW = 1   # alert_state lane: pre-market protective dedup
_EOD_ROW = 2          # alert_state lane: EOD pullback dedup
_BUY_ROW = 3          # alert_state lane: morning buy-list dedup
_INTRADAY_ROW = 4     # alert_state lane: intraday pullback entry dedup
_DB_OUTAGE_ROW = 5    # alert_state lane: DB-unreachable notice dedup (self-creates on upsert)
_BROKER_FAILURE_ROW = 6  # alert_state lane: broker-lane failure-email dedup (self-creates on upsert)
_WATCHLIST_ENTRIES_ROW = 7  # retired 2026-12 (1c one morning email); kept so a revert resumes the old dedup
_ACCT_REPAIR_REFUSAL_ROW = 9  # alert_state lane: N1 structural repair-refusal dedup (self-creates on upsert)
_PROTECTIVE_OPEN_ROW = 10  # alert_state lane: premarket open protective calls {key: first day, shares} for the daily re-send (JSON in last_fingerprint, self-creates on upsert)
_MORNING_SENT_ROW = 11  # alert_state lane: morning email: the buy names last sent today, for the NEW SINCE tag (JSON in last_fingerprint, self-creates on upsert)
_BROKER_CONN_ROW = 12  # alert_state lane: #34c connection email dedup (sorted reasons or "clear" in last_fingerprint, self-creates on upsert)
_WATCHLIST_RUN_ROW = 13  # alert_state lane: the scan's Watchlist run record, a shadow write (JSON in last_fingerprint, self-creates on upsert; BuyWindowSplit Part 2 C2, stock_analyzer/watchlist_lane.py)

_EARNINGS_MOVE_RESCHEDULE_LOOKOUT_DAYS = 120  # _mature_earnings_predictions' reschedule-backstop fetch window (F-234 Phase 2) -- wide enough to see the ~90-day-out genuine next print, so it's never mistaken for EARNINGS_MOVE_MIN_NEXT_GAP_DAYS's postponement signal; a fetch-window size, not an investment-policy value, hence local here rather than in constants.py

# Plain-language lane names + what a DB outage actually cost, for the outage
# email. Kept here rather than in each lane so the wording can't drift.
_LANE_OUTAGE_TEXT: dict[str, tuple[str, str]] = {
    "premarket":   ("pre-market protective scan",
                    "Stop breaches, deterioration EXIT signals and risk-off trims were NOT evaluated today."),
    "eod":         ("end-of-day snapshot",
                    "Today's closing snapshot was NOT saved, and the pullback check did NOT run."),
    "scan":        ("morning market scan",
                    "The buy-candidate scan did NOT run — no picks were evaluated."),
    "intraday":    ("intraday pullback check",
                    "The intraday entry check did NOT run."),
    "thesis":      ("weekly thesis review",
                    "The weekly thesis review did NOT run."),
    "debrief":     ("weekly debrief",
                    "The weekly debrief was NOT produced."),
    "monthly":     ("monthly decision review",
                    "The monthly report was NOT produced."),
    "maintenance": ("weekly data backfills",
                    "The weekly reference-data backfills did NOT run."),
    "broker":      ("SnapTrade broker sync",
                    "The Robinhood balance/transaction sync did NOT run."),
    "watchlist-entries": ("📋 Watchlist part of the morning email",
                    "The Watchlist check did NOT run this scan; any morning email that went out said so."),
}


def _rec_budget_state(sz) -> "str | None":
    """The daily-budget status a (budget-adjusted) sizing dict carries, as the
    `recommendations.rec_budget_state` code; None when the budget did not touch
    it (so a non-budget row keeps its pre-budget key set -- PostgREST rejects
    unknown/mixed keys, and db.save_recommendations only adds the key when a
    row of the batch carries a value)."""
    if not isinstance(sz, dict):
        return None
    # ClusterWeightUncapped C5b: the post-trade room codes read BEFORE the generic flag a room cut
    # also sets (budget_room_held before budget_exhausted, budget_room_capped before budget_capped):
    # the same precedence as budget_view.rec_budget_state, so an app-written and a cron-written row agree.
    _kind = sz.get("budget_room_kind")
    for _flag, _code in (("budget_unknown", hold_reasons.BUDGET_UNKNOWN),
                         ("budget_leverage_held", hold_reasons.BUDGET_LEVERAGE_HELD),
                         ("budget_room_held", hold_reasons.room_code(_kind, True)),
                         ("budget_exhausted", hold_reasons.BUDGET_EXHAUSTED),
                         ("budget_leverage_capped", hold_reasons.BUDGET_LEVERAGE_CAPPED),
                         ("budget_room_capped", hold_reasons.room_code(_kind, False)),
                         ("budget_capped", hold_reasons.BUDGET_PARTIAL),
                         ("budget_reserved", hold_reasons.BUDGET_RESERVED)):
        if sz.get(_flag):
            return _code
    return None


def _released_today(today) -> "set | None":
    """Tickers the owner marked "Not buying today" (BuyWindowSplit 1b), from today's
    allocations. None when that read fails: nothing is left out (the budget's own strict
    read fails the same way, so every size is withheld -- this fails closed on size)."""
    rel = budget_room.released(db.load_budget_allocations_or_none(today))
    if rel is None:
        _log("budget: released read failed — nothing left out")
        return None
    return {r["ticker"] for r in rel}


def _leave_out_released(items, released):
    """`items` without the names marked "Not buying today" (they stay out of the email
    entirely: an allocation write is first-writer-wins, so a fresh size for a released
    name would be shown but never saved). Logs what was left out."""
    kept, left = budget_room.drop_released(items, released)
    if left:
        _log("budget: left out of this email (marked Not buying today): " + ", ".join(left))
    return kept


def _build_new_pick_rows(picks: list[dict], rec_date) -> list[dict]:
    """Pure row-shaping helper (Self Track Record — cron coverage fix): turn
    today's `new_picks` list from compute_morning_picks into the same row
    shape app.py's interactive path builds for save_recommendations (app.py
    ~line 4763), minus the pillar-score columns (s_score/avg_sent/t_score/
    bq_score/val_score) — those live in session_state caches
    (_grow_composites / _last_held_data) that only exist in a live
    interactive session; they're optional/nullable columns on save, so
    leaving them unset here is safe, not a data loss. Skips any pick with no
    ticker. No local dedup — db.save_recommendations' own upsert
    (on_conflict="ticker,rec_date,rec_type", ignore_duplicates=True) is the
    idempotency guarantee, so calling this twice for the same day and
    feeding both outputs to save_recommendations is safe by construction."""
    rows: list[dict] = []
    for p in picks:
        tk = p.get("ticker")
        if not tk:
            continue
        # Explicit is-None/type check rather than `p.get("xref") or {}` — the
        # antipattern gate (check_antipatterns.py OFFLINE_SENTINEL_COLLAPSE)
        # flags that idiom regardless of context; here "xref" simply may not
        # be a dict, not a producer-cache offline signal, but the fix is the
        # same either way per CLAUDE.md's recurring-defect-gate guidance.
        _xref = p.get("xref")
        _verdict = _xref.get("verdict") if isinstance(_xref, dict) else None
        _row = {
            "ticker":           str(tk),
            "rec_date":         rec_date,
            "rec_type":         "new_pick",
            "price_at_surface": p.get("price"),
            "composite_score":  p.get("composite_score"),
            "momentum_score":   p.get("score"),
            "sector":           p.get("sector", ""),
            "conviction":       p.get("conviction", ""),
            "verdict":          _verdict or "",
            "thesis":           p.get("thesis", ""),
            # Asset-type plumbing (ETF-support Phase 2b). A stock pick has no
            # "asset_type" key on its pick dict today -- .get(..., "stock")
            # makes that explicit instead of implicitly absent. Reads back
            # equivalently via asset_type.normalize() for every existing
            # stock pick, though the raw stored value changes: a pre-Phase-2b
            # row persisted NULL for this column, this writes the literal
            # string "stock" -- not byte-identical storage, just an
            # equivalent read-back.
            "asset_type":       p.get("asset_type", "stock"),
        }
        # Sizing capture (F-249 Phase 2) — unlike the pillar scores above, this
        # IS available on the cron path: compute_morning_picks runs the same
        # _grow_today, so each pick already carries the sizing dict the cards
        # and emails render from. Absent dict => columns stay NULL. Built into
        # the row before appending rather than mutating rows[-1], so a future
        # `continue` landing between the two cannot silently drop the capture.
        # NOTE: this lane does NOT usually win the day. Measured 2026-08-23:
        # the owner opens the app around 09:26-09:32 ET while this lane's own
        # scanner_cache row is stamped 10:46 ET, and the upsert ignores
        # duplicates — so the interactive session is normally the first writer
        # and these rows are the FALLBACK for tickers nobody looked at first.
        _s = p.get("sizing")
        if isinstance(_s, dict) and _s:
            _row.update({
                "rec_shares":          _s.get("shares"),
                "rec_stop":            _s.get("stop"),
                "rec_portfolio_value": _s.get("portfolio_value"),
                "rec_sizing_version":  _s.get("sizing_version"),
            })
            # Daily new-position budget (docs/plans/daily-new-position-budget.md):
            # rec_shares above is already the SHOWN size (NULL when the budget
            # withheld it); the status says why. Key added only when set.
            _bst = _rec_budget_state(_s)
            if _bst:
                _row["rec_budget_state"] = _bst
        rows.append(_row)
    return rows


def _morning_pick_sort_key(p: dict) -> tuple:
    """Sort key for the morning-action email's high-conviction pick list
    (ETF-support Phase 2b, Opus-review follow-up): a STOCK pick always
    leads, never an ETF one. An ETF new-pick is ALWAYS composite >=
    COMPOSITE_STRONG_BUY by construction (its own eligibility bar), while a
    stock pick only needs COMPOSITE_BUY and typically lands 65-74 -- a raw
    composite sort would let an ETF pick crowd out every stock idea as the
    #1 email headline on most bull days, exactly what the separate
    ETF_MAX_PICKS allowance exists to prevent (see docs/plans/
    etf-multi-asset-support.md "Phase 2b"). `False < True` sorts a stock
    pick (asset_type != "etf") ahead of an ETF one; composite descending is
    still the tiebreaker WITHIN each group. Mirrors app.py's matching
    `new_picks.sort` fix for the Grow Today card ordering."""
    return (p.get("asset_type") == "etf", -float(p.get("composite_score") or 0))


def _log(msg: str) -> None:
    print(f"[alerts-cron] {msg}", flush=True)


def _dedup_state_or_log(row_id: int, lane: str) -> dict:
    """Read `alert_state` for `row_id`, logging when the read itself failed
    instead of silently collapsing it via `... or {}` (2026-09-24 app
    review, Q2 — the antipattern gate's OFFLINE_SENTINEL_COLLAPSE rule
    widened to catch this exact shape). `db.load_alert_state()` already
    returns `None` on a genuine failure (DB offline / table missing) per
    its own docstring; the bug was only that every one of the 5 call sites
    threw that signal away with `or {}`.

    Deliberately NOT a fail-closed fix like J1/A1: the functional behavior
    is unchanged either way (proceed as if nothing was sent yet). A dedup
    check failing open risks a DUPLICATE email if this alert was already
    sent earlier today, never a MISSING one — the safe direction, unlike
    J1's protective-exclusion check, where failing open could recommend a
    buy on a name under an active protective call. Suppressing the whole
    lane here (the J1 pattern) would trade a rare, harmless duplicate for a
    missing legitimate alert, which is the wrong direction for THIS check.
    The fix here is observability (a log line a human can find), not a
    behavior change.
    """
    state = db.load_alert_state(row_id)
    if state is None:
        _log(f"{lane}: dedup-state read failed or row/table absent -- "
             "proceeding as if nothing was sent yet today (may re-send if "
             "this alert already went out earlier).")
        return {}
    return state


def _fingerprint(alerts: list[dict]) -> str:
    """Stable hash of the protective SET — by (kind, ticker), not wording, so a
    re-phrased directive doesn't re-trigger an email. Empty set → 'none'."""
    if not alerts:
        return "none"
    keys = sorted(f"{a.get('kind')}:{a.get('ticker')}" for a in alerts)
    return hashlib.sha1("|".join(keys).encode("utf-8")).hexdigest()[:16]


def _send_email(label: str, subject: str, html: str) -> bool:
    """Send via Resend; log the outcome (never the key). Returns sent bool.
    Inert (logs only) when RESEND_API_KEY is absent."""
    api_key = os.environ.get("RESEND_API_KEY", "")
    to      = os.environ.get("ALERT_EMAIL_TO", "")
    sender  = os.environ.get("ALERT_EMAIL_FROM", "")
    if not api_key:
        _log(f"INERT: would send {label} email '{subject}' (no RESEND_API_KEY) — skip.")
        return False
    ok, detail = send_email_resend(api_key=api_key, sender=sender, to=to,
                                   subject=subject, html=html)
    _log(f"{label} email send {'OK' if ok else 'FAILED'} → {to or '(no ALERT_EMAIL_TO)'}"
         + (f" · {detail}" if detail else ""))
    return ok


def _notify_failure(mode: str, detail: str) -> bool:
    """In-script dead-man's-switch — GitHub Actions had a workflow-level
    `if: failure()` step for this; Railway's native Cron Jobs have no
    equivalent, so a lane that raises or returns non-zero would otherwise
    fail completely silently (see memory project_cron_railway_migration).
    Reuses the same Resend path as every other email here — INERT without
    RESEND_API_KEY, and this function itself must NEVER raise, since it's
    always called from inside an except block right before the original
    failure is re-raised; a second exception here would clobber that
    traceback instead of just failing to notify.

    Returns True only when the email was actually sent (False when inert or on
    any error), so a caller can defer bookkeeping that must follow delivery
    (N1 C6b: the refusal-alarm fingerprint)."""
    try:
        subject = f"⚠️ DRISHTA cron FAILED — {mode}"
        html = (
            f"<p>The <b>{mode}</b> cron lane failed.</p>"
            f"<p><b>Error:</b> {detail or '(no detail captured)'}</p>"
            f"<p>Check the <code>cron-{mode}</code> Railway service's Deploy Logs "
            f"for details.</p>"
        )
        return bool(_send_email("cron-failure", subject, html))
    except Exception as exc:
        _log(f"cron-failure notify: UNCAUGHT — {str(exc)[:160]} (original failure still propagates)")
        return False


def _notify_broker_failure(now_et, detail: str) -> None:
    """Dedup wrapper around `_notify_failure("broker", ...)` — at most one
    failure email per day, even if the `broker` lane is scheduled to run
    more than once daily. Added 2026-08-21 as the prerequisite this lane's
    own comments called out before increasing cron frequency past daily:
    without it, an ongoing SnapTrade outage would send one email per
    scheduled run instead of one per day. Mirrors `_handle_db_unavailable`'s
    dedup shape but keyed to its own alert_state row (`_BROKER_FAILURE_ROW`)
    since this covers SnapTrade-side failures, not DB outages (those already
    route through `_handle_db_unavailable`/`_DB_OUTAGE_ROW`). Fails OPEN on
    any dedup-read/write error — a duplicate email is far cheaper than a
    silently swallowed failure. Never raises."""
    today_str = now_et.date().isoformat()
    try:
        state = db.load_alert_state(_BROKER_FAILURE_ROW)
        # NB: deliberately NOT `... or {}` — an offline None must mean "no
        # dedup available, send", not "nothing sent today".
        if state is not None and state.get("last_emailed_date") == today_str:
            _log("broker: failure email already sent today — skip (dedup)")
            return
    except Exception as exc:
        _log(f"broker: failure dedup read failed ({str(exc)[:80]}) — sending anyway")

    delivered = False
    try:
        delivered = bool(_notify_failure("broker", detail))
    except Exception as exc:
        # _notify_failure's own contract is "never raises" (it wraps its body
        # in try/except) — this is belt-and-suspenders so a future change to
        # it can't turn this dedup wrapper into a new way for the broker lane
        # to blow up.
        _log(f"broker: failure notify UNCAUGHT — {str(exc)[:120]}")

    if not delivered:
        # N1 C6b: marking an undelivered alarm as sent would swallow it for the
        # rest of the day. Not recorded, so the next run alarms again.
        _log("broker: failure email not delivered — dedup not recorded")
        return
    try:
        db.save_alert_state(
            emailed_date=today_str, fingerprint="broker", row_id=_BROKER_FAILURE_ROW,
        )
    except Exception:
        pass   # dedup is best-effort; the email already went out


_NEWS_FAILURE_ROW = 8   # alert_state lane: news-only failure-email dedup, once per ET day across lanes (self-creates on upsert)


def _repair_failure_lines(result, now_et) -> tuple:
    """`(lines, pending_fingerprint)`. Heartbeat failure lines for an N1
    auto-repair result, with the daily
    alarm deduped for STRUCTURAL refusals (split, oversell, unexplained book,
    no book, no rate: they won't fix themselves). Errors, failed writes and
    transient refusals (missing close) flip the heartbeat every run; a
    structural (snapshot_date, kind) flips it only the first run it appears,
    then is log-only ("still standing"): Reports and the Debrief name the
    excluded day persistently (account_row_trust). The saved fingerprint is the
    CURRENT structural set, so a refusal that clears and later recurs alarms
    again. An unreadable alert_state fails OPEN (alarm), like
    `_notify_broker_failure`.

    The fingerprint is saved only once the alarm for it was DELIVERED (C6b): when
    a structural key outside `prior` is alarming now, the set is returned as
    `pending_fingerprint` and the caller passes it to `_commit_repair_fingerprint`
    after `_notify_failure` returned True; if the email failed, nothing was saved
    and the next run alarms again. When nothing new needs alarming (no structural
    key outside `prior`) the set is saved immediately and `pending_fingerprint`
    is None. Never raises."""
    try:
        current = set(_acct_autorepair.structural_refusal_keys(result))
        prior: set = set()
        try:
            state = db.load_alert_state(_ACCT_REPAIR_REFUSAL_ROW)
            # NB: deliberately NOT `... or {}` -- an offline None means "no dedup
            # available, alarm", not "nothing alarmed before".
            if state is not None and state.get("last_fingerprint") is not None:
                prior = set(str(state["last_fingerprint"]).split(";")) - {""}
        except Exception as exc:  # noqa: BLE001
            _log(f"account_snapshot_repair: dedup read failed ({str(exc)[:80]}) — alarming")
        suppress = current & prior
        for line in _acct_autorepair.standing_lines(result, suppress):
            _log(line)
        lines = _acct_autorepair.failure_lines(result, suppress_keys=suppress)
        pending = None
        if result.get("ok"):
            fingerprint = ";".join(sorted(current))
            if current - prior:
                pending = fingerprint    # a new (date, kind) is alarming: save after delivery
            else:
                _commit_repair_fingerprint(fingerprint, now_et)
        return lines, pending
    except Exception as exc:  # noqa: BLE001 -- never blocks the lane
        return [f"account_snapshot_repair: {str(exc)[:120]}"], None


def _commit_repair_fingerprint(fingerprint, now_et) -> None:
    """Save the refusal-alarm fingerprint (alert_state row 9). A None fingerprint
    is a no-op. Best-effort: a failed save only means the next run alarms again.
    Never raises."""
    if fingerprint is None:
        return
    try:
        db.save_alert_state(
            emailed_date=now_et.date().isoformat(),
            fingerprint=fingerprint,
            row_id=_ACCT_REPAIR_REFUSAL_ROW)
    except Exception:  # noqa: BLE001
        pass


def _news_feed_check(*feeds) -> "str | None":
    """Log a PARTIAL feed (no failure) and return the one outage failure line, or
    None. The lane still does its work and sends its emails either way."""
    for f in feeds:
        if isinstance(f, dict) and f.get("partial"):
            _n_un = len(f["unavailable"]) if isinstance(f.get("unavailable"), list) else 0
            _log(f"news feed PARTIAL -- {_n_un} bundle(s) had no live news status "
                 f"({f.get('with_news')} of {f.get('checked')} live returned headlines); "
                 f"feed degraded, not down -- no failure raised.")
    line = news_feed.outage_failure(*feeds)
    if line:
        _log(f"NEWS FEED OUTAGE — {line}")
    return line


def _held_check_log(payload, lane) -> None:
    """WatchlistHeldSetIgnoresBroker B-f: the run's held-for-buys log line (journal + today's buys +
    Robinhood-only names, the anchor, the connection caveat; or "Robinhood unread: journal only").
    Log only: it changes no send gate, fingerprint, size or lane result. Never raises."""
    try:
        hc = payload.get("held_check") if isinstance(payload, dict) else None
        if isinstance(hc, dict) and isinstance(hc.get("log"), str) and hc["log"]:
            _log(f"{lane}: {hc['log']}")
    except Exception:  # noqa: BLE001
        pass


def _held_footer_lines(*payloads) -> list:
    """WatchlistHeldSetIgnoresBroker B-f: the email footer lines (one per name a lane would have
    offered that Robinhood alone kept out) from each payload's `held_check`, de-duplicated in order.
    [] when there is nothing to say. They ride only on an email already being sent: never part of a
    send gate, a subject, a preview or a fingerprint. Never raises."""
    out: list = []
    try:
        for p in payloads:
            hc = p.get("held_check") if isinstance(p, dict) else None
            lines = hc.get("lines") if isinstance(hc, dict) else None
            for ln in (lines if isinstance(lines, list) else []):
                if isinstance(ln, str) and ln and ln not in out:
                    out.append(ln)
    except Exception:  # noqa: BLE001
        return out
    return out


def _entry_hold_text(hold) -> str:
    """Log wording for the Grow Today `diag["entry_hold"]` check name (buy-check
    C4b): why the run's new picks were held."""
    if hold == _tone_freshness.CHECK_UNREAD:
        return "market move couldn't be read — new picks held (G-34)"
    if hold == macro_read.CHECK_UNREAD:
        # buy-check C4m: the macro calendar couldn't be read.
        return "macro calendar couldn't be read — new picks held (G-34)"
    if hold == journal_read.CHECK_UNREAD:
        # buy-check C5 chunk B: the trade journal couldn't be read.
        return "trade journal couldn't be read — new picks held (G-34)"
    if hold == trend_hold.CHECK_TREND:
        # entry-holds Batch A1: the S&P 500 trend label is a hold label (G-37g on Grow Today).
        return f"S&P 500 trend is {trend_hold.HOLD_LABELS_TEXT} — new picks held (G-37g)"
    if hold == trend_hold.CHECK_UNREAD:
        # entry-holds Batch A1: the S&P 500 trend couldn't be read (an abstention).
        return "S&P 500 trend couldn't be read — new picks held (G-34)"
    if hold == broker_held.CHECK_HELD_UNREAD:
        # WatchlistHeldSetIgnoresBroker B-b: the set of names already held couldn't be built.
        return "the names you already hold couldn't be read — new picks held"
    return "the market read isn't today's session — new picks held (G-34)"


def _entry_trend_line(payload) -> "str | None":
    """The scan / intraday log line for the run's S&P 500 trend (entry-holds Batch A1):
    "entry trend: state=hold label=weakening as_of=2026-11-23", from
    `payload["diag"]["trend_hold"]` (the `trend_hold.state_from` dict), else None (a
    payload with no trend read, or a malformed one). Pure; never raises."""
    try:
        d = payload.get("diag") if isinstance(payload, dict) else None
        t = d.get("trend_hold") if isinstance(d, dict) else None
        if not isinstance(t, dict):
            return None
        return (f"entry trend: state={t.get('state') or 'n/a'} "
                f"label={t.get('spx_label') or 'n/a'} as_of={t.get('as_of') or 'n/a'}")
    except Exception:  # noqa: BLE001
        return None


def _tone_unread_failure(payload) -> "str | None":
    """The lane-failure line (owner U3, 2026-11-27) when this run's S&P 500 read
    failed: `payload["diag"]["entry_hold"] == "tone_unread"`, else None. A
    `tone_not_today` hold (only a forced pre-open / closed-day run) is not a
    failed read and raises nothing. Pure; never raises."""
    try:
        d = payload.get("diag") if isinstance(payload, dict) else None
        hold = d.get("entry_hold") if isinstance(d, dict) else None
        if hold == _tone_freshness.CHECK_UNREAD:
            return ("tone_unread: the S&P 500 read failed — no buy-list or Watchlist "
                    "Enter Now this run")
    except Exception:  # noqa: BLE001
        pass
    return None


def _names_shown(names) -> str:
    """Up to ten names, then "+N more" (scan-log helper)."""
    names = [str(n) for n in names]
    return ", ".join(names[:10]) + (f", +{len(names) - 10} more" if len(names) > 10 else "")


def _log_watchlist_earnings_read(payload) -> None:
    """One read-only scan-log line over the watchlist bundles' earnings read
    (entry-fail-closed C1): "watchlist earnings read: N date, M no_date, K failed
    (X, Y), J n/a". Buy-check C3a (a payload that carries the `reported` count): "N date,
    N reported, N reported_unconfirmed, N no_date (X), N failed (past_unconfirmed: CRWD;
    read_failed: ...), N n/a", then the FMP cross-check's own line
    (`earnings_xcheck.log_line`). Nothing reads it for a decision. Never raises: a
    counting error is logged and the lane carries on."""
    try:
        es = payload.get("earnings_states") if isinstance(payload, dict) else None
        if not isinstance(es, dict):
            _log("watchlist earnings read: not counted (payload carried no count)")
            return
        c = es["counts"]
        failed = list(es["failed_tickers"])
        if "reported" in c:
            no_date = es.get("no_date_tickers")
            no_date = list(no_date) if isinstance(no_date, (list, tuple)) else []
            by_reason = es.get("failed_by_reason")
            if not isinstance(by_reason, dict):
                by_reason = {}
            if by_reason:
                failed_txt = "; ".join(f"{r}: {_names_shown(v)}" for r, v in by_reason.items())
            else:
                failed_txt = _names_shown(failed)
            _log(f"watchlist earnings read: {c['date']} date, {c['reported']} reported, "
                 f"{c['reported_unconfirmed']} reported_unconfirmed, {c['no_date']} no_date"
                 + (f" ({_names_shown(no_date)})" if no_date else "")
                 + f", {c['failed']} failed" + (f" ({failed_txt})" if failed else "")
                 + f", {c['not_applicable']} n/a")
        else:
            shown = _names_shown(failed)
            _log(f"watchlist earnings read: {c['date']} date, {c['no_date']} no_date, "
                 f"{c['failed']} failed" + (f" ({shown})" if failed else "")
                 + f", {c['not_applicable']} n/a")
        _log(earnings_xcheck.log_line())
    except Exception as exc:  # noqa: BLE001
        _log(f"watchlist earnings read: count FAILED - {str(exc)[:120]} - continuing.")


def _watchlist_checks_held_line(payload) -> "str | None":
    """The scan-log line for names the Watchlist HELD because a buy check couldn't
    run (entry-fail-closed C2a): "watchlist: N held, a check couldn't run
    (fit_unknown: X, Y; beta_unknown: Z; fit_unpriced: U; tone_unread: W; macro_unread: V;
    trades_unread: T; earnings_unknown: E; trend_unread: R; stretch_unread: S;
    deterioration_unread: D; group_unread: G; group_unmeasured: M)",
    or None when there is nothing to say (no `checks_held` in the payload, or none held). Pure;
    never raises (a malformed payload reads as None)."""
    try:
        ch = payload.get("checks_held") if isinstance(payload, dict) else None
        if not isinstance(ch, dict):
            return None
        parts, n = [], 0
        for kind in ("fit_unknown", "beta_unknown", sector_unpriced.CHECK,
                     "tone_unread", macro_read.CHECK_UNREAD, journal_read.CHECK_UNREAD,
                     "earnings_unknown", trend_hold.CHECK_UNREAD, "stretch_unread",
                     "deterioration_unread",
                     group_cap.CHECK_GROUP_UNREAD, group_cap.CHECK_GROUP_UNMEASURED):
            raw = ch.get(kind)
            tickers = [str(t) for t in raw] if isinstance(raw, (list, tuple)) else []
            if tickers:
                n += len(tickers)
                parts.append(f"{kind}: {', '.join(tickers)}")
        if not n:
            return None
        return f"watchlist: {n} held, a check couldn't run ({'; '.join(parts)})"
    except Exception:  # noqa: BLE001
        return None


def _log_watchlist_checks_held(payload) -> None:
    """Log `_watchlist_checks_held_line` when it has something to say. Additive and
    exception-safe: it never touches the lane's failures or exit code."""
    try:
        line = _watchlist_checks_held_line(payload)
        if line:
            _log(line)
    except Exception as exc:  # noqa: BLE001
        try:
            _log(f"watchlist held-checks line FAILED - {str(exc)[:120]} - continuing.")
        except Exception:  # noqa: BLE001
            pass       # a broken logger must never change the lane's outcome


def _log_beta_unread(payload, lane: str) -> None:
    """CronBetaUnreadAppReads step 1: when the run's book beta was unread, log why
    (`payload["beta_unread_why"]`, from `beta_read_cause.why`): "<lane>: book beta unread: <why>".
    Additive and exception-safe: it never touches the lane's failures or exit code."""
    try:
        why = payload.get("beta_unread_why") if isinstance(payload, dict) else None
        if isinstance(why, str) and why.strip():
            _log(f"{lane}: book beta unread: {why}")
    except Exception as exc:  # noqa: BLE001
        try:
            _log(f"{lane} beta-unread line FAILED - {str(exc)[:120]} - continuing.")
        except Exception:  # noqa: BLE001
            pass       # a broken logger must never change the lane's outcome


def _watchlist_beta_read_line(payload) -> "str | None":
    """The scan-log line for a run whose BOOK beta was read but a held name's own beta was not
    (CronBetaUnreadAppReads step 1): "watchlist: book beta read 1.58; the held names' own beta was
    unread (GNRC, AMAT)". None unless the payload's `checks_held["beta_unknown"]` has names, the
    book-beta cause `beta_unread_why` is None and `portfolio_beta` is a finite number. Pure;
    never raises."""
    try:
        if not isinstance(payload, dict) or payload.get("beta_unread_why") is not None:
            return None
        ch = payload.get("checks_held")
        raw = ch.get("beta_unknown") if isinstance(ch, dict) else None
        tickers = [str(t) for t in raw] if isinstance(raw, (list, tuple)) else []
        beta = payload.get("portfolio_beta")
        if (not tickers or isinstance(beta, bool) or not isinstance(beta, (int, float))
                or not math.isfinite(beta)):
            return None
        return (f"watchlist: book beta read {beta:.2f}; the held names' own beta was unread "
                f"({', '.join(tickers)})")
    except Exception:  # noqa: BLE001
        return None


def _log_watchlist_beta_read(payload) -> None:
    """Log `_watchlist_beta_read_line` when it has something to say. Additive and
    exception-safe: it never touches the lane's failures or exit code."""
    try:
        line = _watchlist_beta_read_line(payload)
        if line:
            _log(line)
    except Exception as exc:  # noqa: BLE001
        try:
            _log(f"watchlist beta-read line FAILED - {str(exc)[:120]} - continuing.")
        except Exception:  # noqa: BLE001
            pass       # a broken logger must never change the lane's outcome


def _watchlist_stretch_line(payload) -> "str | None":
    """The scan-log line for the not-held Watchlist names the price-stretch check firmly held
    (B3 / entry timing C1, `payload["stretch_held"]`: ``[{"ticker", "stretch"}]``):
    "watchlist: N held by the price-stretch check (T 4.2, U 3.8)", or None when there are none
    or the payload is malformed. Pure; never raises."""
    try:
        held = payload.get("stretch_held") if isinstance(payload, dict) else None
        if not isinstance(held, (list, tuple)):
            return None
        parts = []
        for h in held:
            if not isinstance(h, dict) or not str(h.get("ticker") or "").strip():
                continue
            st = h.get("stretch")
            ok = isinstance(st, (int, float)) and not isinstance(st, bool) and math.isfinite(st)
            # fmt_over: a stretch just past the limit never prints as the limit (3.52 -> "3.52", not "3.5")
            parts.append(f"{h['ticker']} {entry_stretch.fmt_over(st, ENTRY_STRETCH_MAX_ATR)}" if ok else str(h["ticker"]))
        if not parts:
            return None
        return f"watchlist: {len(parts)} held by the price-stretch check ({', '.join(parts)})"
    except Exception:  # noqa: BLE001
        return None


def _log_watchlist_stretch(payload) -> None:
    """Log `_watchlist_stretch_line` when it has something to say. Additive and
    exception-safe: it never touches the lane's failures or exit code."""
    try:
        line = _watchlist_stretch_line(payload)
        if line:
            _log(line)
    except Exception as exc:  # noqa: BLE001
        try:
            _log(f"watchlist stretch line FAILED - {str(exc)[:120]} - continuing.")
        except Exception:  # noqa: BLE001
            pass       # a broken logger must never change the lane's outcome


def _watchlist_chart_held_line(payload) -> "str | None":
    """The scan-log line for the not-held Watchlist names whose own chart reads EXIT (D1 C2, G-42,
    `payload["chart_held"]`: ``[{"ticker", "dd", "clear_price", "behind"}]``): "watchlist: N held by the
    own-chart check (T 15.2% under its high, clears at 88.01; ...)", then, for a name that is ALSO behind
    another hold (`behind` = their gate ids), "; also behind G-37 / G-40: U (G-37), V (G-40)". None when
    there are none or the payload is malformed. Pure; never raises. Plain numbers only: no constant is
    compared here."""
    try:
        held = payload.get("chart_held") if isinstance(payload, dict) else None
        if not isinstance(held, (list, tuple)):
            return None
        parts, stacked, gates = [], [], set()
        for h in held:
            if not isinstance(h, dict) or not str(h.get("ticker") or "").strip():
                continue
            tk = str(h["ticker"]).strip()
            dd, cp = h.get("dd"), h.get("clear_price")
            bits = [tk]
            if isinstance(dd, (int, float)) and not isinstance(dd, bool) and math.isfinite(dd):
                bits.append(f"{dd:.1f}% under its high")
            txt = " ".join(bits)
            if isinstance(cp, (int, float)) and not isinstance(cp, bool) and math.isfinite(cp):
                txt += f", clears at {cp:.2f}"
            _bl = h.get("behind")
            behind = [str(g) for g in (_bl if isinstance(_bl, (list, tuple)) else ()) if str(g).strip()]
            if behind:
                stacked.append(f"{tk} ({'/'.join(behind)})")
                gates.update(behind)
            parts.append(txt)
        if not parts:
            return None
        line = f"watchlist: {len(parts)} held by the own-chart check ({'; '.join(parts)})"
        if stacked:
            line += f"; also behind {' / '.join(sorted(gates))}: {', '.join(stacked)}"
        return line
    except Exception:  # noqa: BLE001
        return None


def _watchlist_chart_young_line(payload) -> "str | None":
    """The scan-log line for the not-held Watchlist names that PASSED the own-chart check as a young
    listing on a Buy verdict (D1 C2 R10 L1, `payload["chart_young"]`): "watchlist: N own-chart young
    passes on Buy verdicts (A, B)". A Buy verdict on under 50 completed sessions is itself suspicious
    (a truncated feed or a NaN-Close gap fails open here). None when there are none or the payload is
    malformed. Pure; never raises."""
    try:
        raw = payload.get("chart_young") if isinstance(payload, dict) else None
        tickers = [str(t).strip() for t in raw if str(t).strip()] if isinstance(raw, (list, tuple)) else []
        if not tickers:
            return None
        return f"watchlist: {len(tickers)} own-chart young passes on Buy verdicts ({', '.join(tickers)})"
    except Exception:  # noqa: BLE001
        return None


def _log_watchlist_chart(payload) -> None:
    """Log the two own-chart lines when they have something to say. Additive and exception-safe: it
    never touches the lane's failures or exit code."""
    for fn, what in ((_watchlist_chart_held_line, "own-chart held"),
                     (_watchlist_chart_young_line, "own-chart young")):
        try:
            line = fn(payload)
            if line:
                _log(line)
        except Exception as exc:  # noqa: BLE001
            try:
                _log(f"watchlist {what} line FAILED - {str(exc)[:120]} - continuing.")
            except Exception:  # noqa: BLE001
                pass       # a broken logger must never change the lane's outcome


def _log_watchlist_d_b(payload) -> None:
    """Log the D-B line (`watchlist_lane_call.d_b_log_line`): the Watchlist names that are NEW today
    because yesterday's email did not call them (Grow Today held them, or a check couldn't run), plus any
    unknown call values read as seen. Log only and exception-safe: it never touches the lane's failures
    or exit code. It is what the owner's live check reads."""
    try:
        if isinstance(payload, dict):
            # only a name that is ALSO a new entry this run is "new today" (never an overclaim for a
            # name that isn't Ready today); an unreadable entries list claims nothing
            _entries = payload.get("entries")
            _today_new = [str(e.get("ticker", "")) for e in _entries
                          if isinstance(e, dict)] if isinstance(_entries, list) else []
            line = watchlist_lane_call.d_b_log_line(
                payload.get("prior_not_called"), payload.get("prior_unknown_calls"),
                today_new=_today_new)
            if line:
                _log(line)
    except Exception as exc:  # noqa: BLE001
        try:
            _log(f"watchlist D-B line FAILED - {str(exc)[:120]} - continuing.")
        except Exception:  # noqa: BLE001
            pass       # a broken logger must never change the lane's outcome


def _grow_price_line(payload, lane: str) -> "str | None":
    """The scan / intraday log line for Grow Today's price cross-check (XcheckGrowTodaySize C2):
    "scan: price_held=N" (the new picks, movers and ETF picks held because their two price
    sources disagree; a held add is not counted, its `[xcheck-hold]` line is the record; the
    engine's `diag["price_held"]`). None when the payload carries no count
    (a failed build, an older engine). Log only: a held or unchecked name never reddens the lane.
    Pure; never raises."""
    try:
        d = payload.get("diag") if isinstance(payload, dict) else None
        n = d.get("price_held") if isinstance(d, dict) else None
        if isinstance(n, bool) or not isinstance(n, int):
            return None
        return f"{lane}: price_held={n}"
    except Exception:  # noqa: BLE001
        return None


def _watchlist_price_line(payload) -> "str | None":
    """The scan-log line for the Watchlist's price cross-check (XcheckGrowTodaySize C2):
    "watchlist price_held=N unchecked=M" (the not-held, non-lane Ready names whose two price
    sources disagree / that couldn't be checked; `payload["price_held"]` / `["price_unchecked"]`).
    None when either list is absent. Log only. Pure; never raises."""
    try:
        if not isinstance(payload, dict):
            return None
        held, unch = payload.get("price_held"), payload.get("price_unchecked")
        if not isinstance(held, (list, tuple)) or not isinstance(unch, (list, tuple)):
            return None
        return f"watchlist price_held={len(held)} unchecked={len(unch)}"
    except Exception:  # noqa: BLE001
        return None


def _log_price_lines(*lines) -> None:
    """Log each non-empty price-check line. Additive and exception-safe: it never touches the
    lane's failures or exit code."""
    try:
        for line in lines:
            if line:
                _log(line)
    except Exception as exc:  # noqa: BLE001
        try:
            _log(f"price-check line FAILED - {str(exc)[:120]} - continuing.")
        except Exception:  # noqa: BLE001
            pass       # a broken logger must never change the lane's outcome


def _watchlist_group_lines(payload) -> list:
    """The scan-log lines for the Watchlist's correlated-group cap (ClusterWeightUncapped C3):
    "watchlist: N held by the correlated-group cap (X, Y)" when the cap firmly held not-held
    names (`payload["group_held"]`), and "watchlist group cap: source=own state=ok reason=n/a"
    when the Watchlist built its own read (`payload["group_cap"]["source"] == "own"`, the run
    had no shared one). [] otherwise. Pure; never raises."""
    try:
        if not isinstance(payload, dict):
            return []
        lines = []
        held = payload.get("group_held")
        names = [str(t) for t in held] if isinstance(held, (list, tuple)) else []
        if names:
            lines.append(f"watchlist: {len(names)} held by the correlated-group cap "
                         f"({', '.join(names)})")
        g = payload.get("group_cap")
        if isinstance(g, dict) and g.get("source") == "own":
            lines.append(f"watchlist group cap: source=own state={g.get('state') or 'n/a'} "
                         f"reason={g.get('reason') or 'n/a'}")
        return lines
    except Exception:  # noqa: BLE001
        return []


def _log_watchlist_group(payload) -> None:
    """Log `_watchlist_group_lines`. Additive and exception-safe: it never touches the lane's
    failures or exit code."""
    try:
        for line in _watchlist_group_lines(payload):
            _log(line)
    except Exception as exc:  # noqa: BLE001
        try:
            _log(f"watchlist group-cap line FAILED - {str(exc)[:120]} - continuing.")
        except Exception:  # noqa: BLE001
            pass       # a broken logger must never change the lane's outcome


def _entry_group_log(payload) -> None:
    """Log the run's correlated-group read ("entry group cap: ...", every run that has one) and,
    when a group bucket holds a name, the held-names line (ClusterWeightUncapped C3). The read is
    `payload["entry_context"]["group_read"]`; a payload without one logs nothing. Additive and
    exception-safe."""
    try:
        ec = payload.get("entry_context") if isinstance(payload, dict) else None
        read = ec.get("group_read") if isinstance(ec, dict) else None
        if isinstance(read, dict):
            _log(group_cap_surfaces.log_line(read))
        held = group_cap_surfaces.held_line(payload.get("grow") if isinstance(payload, dict) else None)
        if held:
            _log(held)
    except Exception as exc:  # noqa: BLE001
        try:
            _log(f"entry group-cap line FAILED - {str(exc)[:120]} - continuing.")
        except Exception:  # noqa: BLE001
            pass       # a broken logger must never change the lane's outcome


def _notify_lane_failure(lane: str, now_et, failures) -> None:
    """`_notify_failure` for a lane's accumulated failures. A run whose ONLY
    failures are news-feed outages emails at most once per ET day across lanes
    (EDT runs both DST slots of premarket/scan/intraday, so a sustained outage
    would otherwise send ~6 a day); the heartbeat is red every run regardless.
    Any other failure in the list emails exactly as before. Fails OPEN on a dedup
    read/write error. Never raises."""
    detail = "; ".join(failures)
    news_only = bool(failures) and all(str(f).startswith("news feed:") for f in failures)
    if not news_only:
        _notify_failure(lane, detail)
        return
    today_str = now_et.date().isoformat()
    try:
        state = db.load_alert_state(_NEWS_FAILURE_ROW)
        if state is not None and state.get("last_emailed_date") == today_str:
            _log(f"{lane}: news-feed failure email already sent today -- skip (dedup)")
            return
    except Exception as exc:
        _log(f"{lane}: news failure dedup read failed ({str(exc)[:80]}) -- sending anyway")
    if not _notify_failure(lane, detail):
        # N1 C6b: an undelivered email must not mark the day as alarmed.
        _log(f"{lane}: news-feed failure email not delivered -- dedup not recorded")
        return
    try:
        db.save_alert_state(emailed_date=today_str, fingerprint="news_feed",
                            row_id=_NEWS_FAILURE_ROW)
    except Exception:
        pass


def _record_heartbeat(lane: str, now_et, status: str = "ok", detail: str | None = None) -> None:
    """Write one cron_heartbeat row (System Proprioception Phase 1) so the
    owner-only 🩺 System Trust page can prove each Railway lane is firing.
    OBSERVABILITY ONLY — nothing reads this for a decision. Called at the END
    of every lane invocation (including a DAILY lane's trading-day-skip no-op —
    a skip is still proof the scheduler fired the service; an off-day run of a
    WEEKLY lane is not a run and writes nothing, see cron_fire_day). Like _notify_failure, this
    must NEVER raise: a heartbeat write failure can't be allowed to affect the
    lane's real work or its exit code. Inert (returns False) until the
    cron_heartbeat table's one-time DDL is applied — see stock_analyzer/db.py.
    It also pings healthchecks.io (healthcheck_ping) first, so an external
    monitor notices a lane that stops firing."""
    try:
        _hc = healthcheck_ping.ping(lane, status, detail)
        if _hc != "off":
            _log(f"healthcheck {lane}={status} ping {_hc}")
    except Exception as exc:  # noqa: BLE001 - must never affect the lane
        # Type name only: an exception's text could carry the ping URL (the key).
        _log(f"healthcheck {lane}: UNCAUGHT — {type(exc).__name__} (ignored — lane unaffected)")
    try:
        ok = db.save_cron_heartbeat(lane, status=status, detail=detail, ran_at=now_et.isoformat())
        _log(f"heartbeat {lane}={status}"
             + ("" if ok else " (NOT saved — DB offline / table not created)"))
    except Exception as exc:
        _log(f"heartbeat {lane}: UNCAUGHT — {str(exc)[:120]} (ignored — lane unaffected)")


# ── SIGTERM handling (ThesisLaneKilledByDeploy, owner decision 2026-12-08) ─────
# Railway stops a running cron container with SIGTERM on a redeploy / manual
# stop. Without a handler the run died with no email, no heartbeat and no log
# line (the Sun 2026-12-06 thesis lane). main() arms this around the dispatch;
# a SIGTERM mid-run emails, pings healthchecks /log and writes a status="failed"
# heartbeat (one parallel burst under a hard time budget), then exits 143.
# Nothing is rolled back: thesis_reviews rows insert one at a time after the LLM
# batch, weekly_debriefs / monthly_reports upsert, and alert_state fingerprints
# are written only after the email. No atexit anywhere (os._exit skips it).
_RUN_STATE: dict | None = None
# Local plumbing, not a decision threshold: how long the handler waits for the
# email + heartbeat before exiting anyway (Railway's own kill grace is short).
_SIGTERM_REPORT_BUDGET_S = 10
_hard_exit = os._exit   # module-level so tests can patch it


def _sigterm_say(line: str) -> None:
    """Log from inside the handler. os.write, not print: the interrupted code
    may be mid-print, and a reentrant buffered write would raise."""
    try:
        os.write(1, f"[alerts-cron] {line}\n".encode("utf-8", "replace"))
    except Exception:  # noqa: BLE001 - the handler must never raise
        pass


def _hhmm_et(value) -> str:
    try:
        return value.astimezone(_ET).strftime("%H:%M") if value.tzinfo else value.strftime("%H:%M")
    except Exception:  # noqa: BLE001
        return "?"


def _sigterm_detail(state: dict) -> str:
    """The failure detail for a killed run (<= 200 chars), built from _RUN_STATE.
    `_LAST_LANE_FAILURE_DETAIL` is NOT the carrier (sub-jobs reset it at entry);
    it is appended only when a sub-job has already set one."""
    try:
        from stock_analyzer import market_time as _mt
        killed = _hhmm_et(_mt.now_et())
    except Exception:  # noqa: BLE001
        killed = "?"
    lane = state.get("lane") or "unknown"
    started = _hhmm_et(state.get("started"))
    head = f"killed by SIGTERM at {killed} ET (Railway redeploy/stop); started {started} ET"
    if lane == "thesis":
        order = ("thesis", "debrief", "monthly")
        _d = state.get("done")
        done = list(_d) if _d is not None else []
        step = state.get("step")
        not_run = [j for j in order if j not in done and j != step]
        detail = f"{head}; in progress: {step or 'none'}"
        if not_run:
            detail += f"; not run: {', '.join(not_run)}"
        if done:
            detail += f"; done: {', '.join(done)}"
    else:
        detail = f"{head}; the {lane} run did not finish"
    _n = state.get("notes")
    notes = list(_n) if _n is not None else []
    if notes:
        detail += f"; earlier: {'; '.join(notes)}"
    if _LAST_LANE_FAILURE_DETAIL is not None:
        detail += f"; {_LAST_LANE_FAILURE_DETAIL}"
    return detail[:200]


def _on_sigterm(signum, frame) -> None:
    """SIGTERM handler. Never raises."""
    try:
        state = _RUN_STATE
        if state is None:
            return
        if state.get("finished"):
            _sigterm_say("SIGTERM during end-of-run reporting — letting it finish")
            return
        if state.get("terminating"):
            return
        state["terminating"] = True
        lane = state.get("lane") or "unknown"
        started = state.get("started")
        detail = _sigterm_detail(state)
        _sigterm_say(f"{lane}: {detail}")

        outcome = {"email": False, "heartbeat": False}

        def _email():
            try:
                _notify_failure(lane, detail)
                outcome["email"] = True
            except Exception as exc:  # noqa: BLE001
                _sigterm_say(f"sigterm email: UNCAUGHT — {type(exc).__name__}")

        def _beat():
            try:
                _record_heartbeat(lane, started, status="failed", detail=detail)
                outcome["heartbeat"] = True
            except Exception as exc:  # noqa: BLE001
                _sigterm_say(f"sigterm heartbeat: UNCAUGHT — {type(exc).__name__}")

        threads = [threading.Thread(target=_email, daemon=True),
                   threading.Thread(target=_beat, daemon=True)]
        for t in threads:
            t.start()
        deadline = time.monotonic() + _SIGTERM_REPORT_BUDGET_S
        for t in threads:
            t.join(max(0.0, deadline - time.monotonic()))
        _sigterm_say(f"sigterm report: email={'done' if outcome['email'] else 'NOT finished'} "
                     f"heartbeat={'done' if outcome['heartbeat'] else 'NOT finished'}")
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:  # noqa: BLE001
            pass
        _hard_exit(128 + int(signum))
    except SystemExit:
        raise
    except BaseException:  # noqa: BLE001 - last resort: never raise out of a handler
        try:
            _hard_exit(128 + 15)
        except BaseException:  # noqa: BLE001
            pass


def _arm_sigterm(lane: str, now_et):
    """Install the SIGTERM handler and the run state; returns the previous
    handler for `_disarm_sigterm`. Off the main thread (or anywhere signal
    handling isn't possible) it logs one line and carries on unarmed (None)."""
    global _RUN_STATE
    try:
        _RUN_STATE = {"lane": lane, "started": now_et, "step": lane, "done": [],
                      "notes": [], "finished": False, "terminating": False}
        return signal.signal(signal.SIGTERM, _on_sigterm)
    except Exception as exc:  # noqa: BLE001 - arming must never fail a lane
        _RUN_STATE = None
        _log(f"sigterm: not armed — {type(exc).__name__}")
        return None


def _disarm_sigterm(prev) -> None:
    """Restore the previous SIGTERM handler (when one was captured) and clear
    the run state. Never raises."""
    global _RUN_STATE
    try:
        if prev is not None:
            signal.signal(signal.SIGTERM, prev)
    except Exception:  # noqa: BLE001
        pass
    _RUN_STATE = None


def _run_test_email(now_et) -> int:
    """Synthetic delivery test (any mode) — proves Resend → inbox, leaves dedup
    state untouched so a later real alert still sends."""
    payload = compute_protective_alerts(today=now_et.date(), now_et=now_et)
    n = len(payload.get("alerts", []))
    subject, html = render_test_email(n, payload.get("built_at", now_et.date().isoformat()))
    _send_email("TEST", subject, html)
    _log("test mode — dedup state untouched; done.")
    return 0


def _capture_exit_sightings(payload, source: str) -> None:
    """R6 C2 (ExitSignalFlicker step 1): save this run's `exit_tier_sightings` rows
    (`payload["exit_sighting_inputs"]`, stamped with the run clock by the engine). One log
    line either way: the row count, or "skipped (<why>)". NEVER raises and never touches a
    lane's exit code, heartbeat or failure email: a missing table or a failed write only
    costs this run's sightings, the lane's own work is unaffected."""
    try:
        inputs = payload.get("exit_sighting_inputs") if isinstance(payload, dict) else None
        if inputs is None:
            why = ("the deterioration check failed" if isinstance(payload, dict)
                   and payload.get("deterioration_error") is not None
                   else "no sighting inputs this run")
            _log(f"exit_tier_sightings: skipped ({why}).")
            return
        rows = exit_signal_capture.sighting_rows(inputs, source=source)
        if not rows:
            _log("exit_tier_sightings: skipped (no rows: a closed day or an unreadable clock).")
            return
        if db.save_exit_tier_sightings(rows):
            _log(f"exit_tier_sightings captured ({len(rows)} rows, source={source}).")
        else:
            _log(f"exit_tier_sightings: save returned False for {len(rows)} row(s), "
                 f"source={source} — not a lane failure.")
    except Exception as _es_err:   # noqa: BLE001 - a capture fault must not move a lane
        _log(f"exit_tier_sightings: skipped (raised {type(_es_err).__name__}: "
             f"{str(_es_err)[:120]}) — not a lane failure.")


def _install_owner_sectors(now_et):
    """SectorSetInApp: read the owner-set sector table ONCE at the start of a lane run,
    install it as the process copy and pin it for this run, so every reader
    (`portfolio.resolve_sector` and the gates behind it) sees one map. Never raises.

    A failed read is NOT a lane failure: it never reaches `failures`, the return code or the
    failure email. The lane falls back to the provider-label chain (as before the feature);
    the emails that make a buy call say so (`_owner_sectors_email_line`). Each lane reads
    once at its start, so a row written mid-run applies from the next run (plan scenario 15).
    Returns the installed snapshot."""
    prev = owner_sectors.snapshot()
    try:
        try:
            result = db.load_owner_sectors_or_none()
            snap = owner_sectors.next_snapshot(prev, result, now_et)
        except Exception as exc:   # noqa: BLE001 - the copy must install whatever happens
            _log(f"owner_sectors: loader raised {type(exc).__name__}: {str(exc)[:120]}")
            result = None
            snap = owner_sectors.next_snapshot(prev, None, now_et)
        if result is None:
            _log("owner_sectors: READ FAILED — provider labels used")
        else:
            _log(f"owner_sectors: {len(result)} row(s)")
        owner_sectors.install(snap)
        owner_sectors.pin_for_run(snap)
        return snap
    except Exception as exc:   # noqa: BLE001 - never a lane failure
        _log(f"owner_sectors: install failed ({type(exc).__name__}: {str(exc)[:120]}) — "
             "provider labels used")
        return prev


def _owner_sectors_email_line(now_et, *, holdings_df=None, held_data=None, candidates=()):
    """SectorSetInApp (U2): the one failed-read line for a lane's email, or None.

    None unless the installed copy's last read failed (`stale_copy` / `no_copy`), so a
    run whose read worked costs nothing here (no DB read at all). Otherwise the scope is
    every name the email speaks about that is NOT on the curated map and is not a fund:
    the held names (`holdings_df`, read from the DB when the lane has no frame) plus the
    names it offers as buys (`candidates`: dicts with "ticker" and optionally "asset_type").
    A name an earlier copy placed stays in scope (that copy may be out of date).
    The fallback each name gets comes from `sector_coverage.classify_held`, with Yahoo's
    label from the held bundle (`held_data`) else the sector cache (one DB read per
    uncurated name; never `load_all` or a network call). Never raises: a failure here is
    logged and reads as no line, so it can never cost the lane its email."""
    try:
        snap = owner_sectors.snapshot()
        if owner_sectors.status(snap) not in ("stale_copy", "no_copy"):
            return None
        from stock_analyzer.portfolio import TICKER_SECTORS as _curated
        if holdings_df is None:
            holdings_df = db.load_holdings_or_none()
        held = []
        if holdings_df is not None and "Ticker" in getattr(holdings_df, "columns", ()):
            held = [str(t).strip().upper() for t in holdings_df["Ticker"].tolist() if str(t).strip()]
        asset_types = dict(sector_coverage.asset_types_from_df(holdings_df))
        cand = []
        for c in (candidates or ()):
            tk = str((c or {}).get("ticker") or "").strip().upper()
            if not tk:
                continue
            cand.append(tk)
            if tk not in asset_types and c.get("asset_type") is not None:
                asset_types[tk] = c.get("asset_type")
        names = sorted(set(held) | set(cand))
        labels = sector_coverage.provider_labels_for(
            names, curated=_curated, held_data=held_data,
            cache_loader=db.load_sector_cache)
        entries = sector_coverage.classify_held(
            names, asset_types=asset_types, provider_labels=labels,
            owner_snap=snap, curated=_curated)
        not_scoped = ("curated", "curated_owner_agree", "curated_owner_disagree", "fund")
        scope = {e["ticker"]: e for e in entries
                 if e["held"] and e["category"] not in not_scoped}
        return sector_coverage.failed_read_notice(snap, sorted(scope), scope, now_et)
    except Exception as exc:   # noqa: BLE001 - a notice must never fail the lane
        _log(f"owner_sectors: email line skipped (raised {type(exc).__name__}: "
             f"{str(exc)[:120]}) — no line this run.")
        return None


def _run_premarket(now_et, force: bool) -> int:
    # 2026-10-11 audit D-M2: this lane returned 0 unconditionally, so every
    # write below could fail with the heartbeat still green. Same contract as
    # `_run_eod`: genuine failures accumulate in `failures`, flip the return
    # code, set _LAST_LANE_FAILURE_DETAIL (reset here so a prior run's
    # string can't be misread as this one's) and send the failure email.
    global _LAST_LANE_FAILURE_DETAIL
    _LAST_LANE_FAILURE_DETAIL = None
    failures: list[str] = []
    today_str = now_et.date().isoformat()
    if not force:
        if not is_trading_day(now_et.date()):
            _log("premarket: not an ET trading day — skip.")
            return 0
        if now_et.hour < ALERT_EMAIL_HOUR_ET:
            _log(f"premarket: too early (ET hour {now_et.hour} < {ALERT_EMAIL_HOUR_ET}) — skip.")
            return 0
    state = _dedup_state_or_log(_PROTECTIVE_ROW, "premarket")

    payload = compute_protective_alerts(today=now_et.date(), now_et=now_et)
    # A DB outage must NOT read as "no protective actions today" — that is the
    # silent success this branch exists to remove. Checked BEFORE the alert
    # count is logged, so the log can't claim a clean scan either.
    if payload.get("reason") == "db_unavailable":
        return _handle_db_unavailable(
            "premarket", now_et,
            "; ".join(payload.get("errors", [])) or "holdings unreadable")
    alerts = payload.get("alerts", [])
    for e in payload.get("errors", []):
        _log(f"engine note: {e}")
    # Sell-check-unread C4: which held names / checks this scan did not really run.
    # The two payload keys are always present on a real engine payload (coverage None
    # = couldn't verify); an older payload shape or a total outage has neither, and
    # that must not read as an "unverified" failure, so everything below is keyed on
    # the key being present.
    if "coverage" in payload:
        for _cl in protective_coverage.log_lines(payload.get("coverage")):
            _log(_cl)
        # PremarketBehindPrevCloseGuard: what the second-source check did for each behind name
        # (log only; nothing here is written anywhere).
        for _cl in behind_close_guard.log_lines(payload.get("behind_close_checks")):
            _log(_cl)
    if "regime_read" in payload:
        _log(regime_read.log_text(payload.get("regime_read"))
             + f" (book {payload.get('fragility_severity') or 'unmeasured'})")
    # A total PRICE outage (holdings read fine, nothing could be priced) is
    # not a quiet day: no stop, deterioration or risk-off check ran at all,
    # yet `alerts` is [] exactly as on a clean scan, so it used to log
    # "nothing to act on", save dedup state as a legitimately empty run and
    # report green. Owner decision 2026-10-12: fail the lane (standard
    # failure email, red heartbeat) and do NOT save dedup state. In EDT the
    # 09:00 ET slot then retries; in EST 08:00 ET is the only slot that runs
    # (the 07:00 one is too early), so an EST outage means no protective scan
    # that day -- only the failure email. Same two reasons D-M1 guards in
    # `_run_eod`.
    _price_outage_reason = payload.get("reason")
    _price_outage = _price_outage_reason in ("no_bundles", "empty_port_df")
    if _price_outage:
        failures.append(f"price_outage: {_price_outage_reason} -- protective scan ran "
                        f"without prices; stops / exits NOT checked")
        _log(f"PROTECTIVE SCAN RAN WITHOUT PRICES ({_price_outage_reason}) — "
             f"stops and exits were NOT checked; this is not a clean day.")
    # Held names the scan did not really check (unpriced / saved copy / history behind),
    # a missing S&P 500 6-month history, a raised engine: red + failure email, no
    # tolerance (U-A / U-B / U-D / U-F). Disclosure only: every computed alert is
    # still sent below (U-H). A total outage keeps its own line above.
    _cov_check = (not _price_outage) and "coverage" in payload
    _cov_failures: list[str] = []
    if _cov_check:
        _cov_failures = protective_coverage.lane_failures(
            payload.get("coverage"), lane="premarket",
            deterioration_basis=payload.get("deterioration_basis"),
            deterioration_error=payload.get("deterioration_error"),
            risk_off_error=payload.get("risk_off_error"),
            close_checks=payload.get("behind_close_checks"))
        failures.extend(_cov_failures)
    # Unreadable manual stops (2026-10-30): the scan DID run (auto stops and every
    # computed alert still go out below) but manually-stopped names were checked
    # against the auto stop only, so a real breach may be missing. Red heartbeat
    # + failure email; deliberately NOT part of `_price_outage` (no suppression).
    if payload.get("manual_stops_unreadable"):
        failures.append("manual_stops_unreadable -- manual stops could not be read; "
                        "stop breaches on manually-stopped names may be missing "
                        "(protective alerts that were computed were still sent)")
    # Held-stop engine (finding #26 C3): when EVERY holding is on a prior-close /
    # unavailable stop (journal unreadable, or no long history for anyone) the
    # stops this scan judged against are not the real ones. The alerts it did
    # compute are still sent below; the lane goes red and emails the failure.
    if payload.get("held_stops_failed"):
        failures.append(f"held_stops_failed -- {payload['held_stops_failed']}; every holding was "
                        "checked against a prior-close stop, not the held stop "
                        "(protective alerts that were computed were still sent)")
    # Saved full-history floors (#26 C3c, U4 refined 2026-11-16): red only when the
    # floors could not be read AND at least one name is on a partial (fallback) basis,
    # the one case a floor could have lifted. Alerts are still sent (as above).
    _floor_readable = payload.get("held_stop_floors_readable")
    _floor_fail = _held_stop_floor.lane_failure(payload.get("held_stops"), _floor_readable is True)
    if _floor_fail:
        failures.append(f"held_stop_floor: {_floor_fail}; stops may be lower than the saved "
                        "full-history stops (protective alerts that were computed were still sent)")
    elif _floor_readable is False:
        _log("held_stop_floor: saved floors could not be read; no holding is on a partial "
             "stop basis, so nothing was lowered by it.")
    # Saved carried stops (SlidingStop C3), the same rule: red only when the carried
    # stops could not be read AND at least one name is on a partial / prior-close basis
    # (the only bases a carry can lift). Alerts are still sent (as above).
    _carry_readable = payload.get("held_stop_carry_readable")
    _carry_fail = _held_stop_carry.lane_failure(payload.get("held_stops"), _carry_readable is True)
    if _carry_fail:
        failures.append(f"held_stop_carry: {_carry_fail}; stops may be lower than the carried "
                        "stops (protective alerts that were computed were still sent)")
    elif _carry_readable is False:
        _log("held_stop_carry: saved carried stops could not be read; no holding is on a "
             "partial / prior-close stop basis, so nothing was lowered by it.")
    # Stop basis (SlidingStop C4, U4 / U5): a journal fault that leaves a name on a
    # prior-close stop. Red only when the carry is NOT holding it (a slow decline would
    # never trigger that stop); a carried name rides in the footer only. Disclosure
    # only: alerts that were computed are still sent. Never an Act Today item.
    # R5 C5: a fault in this disclosure block must never stop the alert email. On any
    # exception the rows / drops / footer lines are empty, the lane records the failure
    # (red) and the email still goes out.
    try:
        _sb_rows = _stop_basis_notice.rows(payload.get("held_stops"))
        _sb_drops = _stop_basis_notice.drop_rows(payload.get("held_stops"))
        _sb_fail = _stop_basis_notice.lane_failure(_sb_rows)
        _sb_lines = _stop_basis_notice.email_lines(_sb_rows, _sb_drops)
        # The row log formats r['ticker'] / r['tier']: inside the try, so a malformed row
        # is the same recorded failure, never a crash before the email.
        if _sb_rows or _sb_drops:
            _log("held_stop_basis: " + (", ".join(f"{r['ticker']}={r['tier']}" for r in _sb_rows)
                                        or "(no journal-fault stop)")
                 + (f"; stop dropped back onto the full history: "
                    f"{', '.join(d['ticker'] for d in _sb_drops)}" if _sb_drops else ""))
    except Exception as _sb_exc:
        _sb_rows, _sb_drops, _sb_fail, _sb_lines = [], [], None, []
        failures.append(f"held_stop_basis: notice failed ({type(_sb_exc).__name__})")
        _log(f"held_stop_basis: notice failed ({type(_sb_exc).__name__}: {str(_sb_exc)[:80]})")
    if _sb_fail:
        failures.append("held_stop_basis: " + _sb_fail
                        + " (protective alerts that were computed were still sent)")
        _log("held_stop_basis: " + _sb_fail)
    # Per-name degradation is logged above ("engine note: held stop on a limited
    # basis ...") and rides in the email footer below.
    # held-stop notes escape "$" for Streamlit markdown; the email footer is plain text
    # YahooCloseLagNoFallback C2: the footer prints `held_stop_footer_lines` when the payload
    # has it (a per-name statement for a behind / gap stop), else `held_stop_notes`. The
    # fingerprint items below still come from `held_stop_notes`, so a change in the footer's
    # words never re-sends the email.
    _footer_lines = [_held_stop_wiring.plain_text_note(_n)
                     for _n in (payload["held_stop_footer_lines"]
                                if isinstance(payload.get("held_stop_footer_lines"), list)
                                else payload.get("held_stop_notes", []))]
    _footer_items = [{"kind": "footer", "ticker": _protective_resend.footer_key(_n)}
                     for _n in payload.get("held_stop_notes", [])]
    _recalc_line = _held_stop_view.email_notice_line(now_et.date())
    if _recalc_line:
        _footer_lines.insert(0, _recalc_line)
    # the Stop-basis lines go after the per-name held-stop notes (they are not repeated)
    _footer_lines.extend(_sb_lines)
    # Sell-check-unread C4: the unchecked / saved-copy / behind names and the depth-only
    # line ride in the alert email's footer (before the risk coverage / de-risk lines).
    if _cov_check:
        _footer_lines.extend(protective_coverage.email_lines(
            payload.get("coverage"), lane="premarket",
            deterioration_basis=payload.get("deterioration_basis"),
            close_checks=payload.get("behind_close_checks")))
    # Sell-check 3C C5 (YoungUnprotected, U4): the held names the deterioration exit and the
    # de-risk trim can't assess for lack of history. A standing condition, not a failure:
    # footer lines (only ever sent with an email that goes for another reason) and one log
    # line every run. NEVER a `_footer_items` entry (that feeds the fingerprint and the
    # send decision), never a lane failure. An older payload without the key logs nothing.
    if "young_coverage" in payload:
        _young = payload.get("young_coverage")
        _log(young_coverage.log_line(_young))
        _footer_lines.extend(young_coverage.email_lines(
            _young, payload.get("young_coverage_armed")))
    # R5 C9b (ManualStopSplit, owner Q1: "adjust on read WITH a visible line"): one plain
    # line per manual stop read in today's share prices (set before a split) and one per
    # stop that couldn't be checked for a split. Footer lines only, so they ride with an
    # email that goes for another reason: NEVER a `_footer_items` entry (fingerprint / send
    # decision), never a lane failure. A payload without the key reads as no lines.
    _footer_lines.extend(str(_l) for _l in payload.get("manual_stop_split_lines", []) if _l)
    # Sell-check 3C C8 (BenchmarkBarAge, U6): a VIX / S&P 500 bar older than the previous
    # trading session never reads as a CLEAR regime leg (the engine already dropped it; a
    # tripped one is kept). One log line every run ("fresh" when none), from the well-formed
    # entries only (a malformed one can't crash the lane). The footer note and the failure-line
    # suffix come with the de-risk disclosure below. NEVER a `_footer_items` entry
    # (fingerprint / send decision). An older payload without the key logs nothing.
    _bm_stale, _bm_dropped, _bm_kept = None, [], []
    if "benchmark_stale" in payload:
        _bm_stale = payload.get("benchmark_stale")
        _bm_dropped, _bm_kept = benchmark_age.split(_bm_stale)
        _log("benchmark age: " + (
            "; ".join(f"{e['leg']} last bar {e['last_bar']} ({e['sessions_old']} sessions old, "
                      f"{'kept' if e['kept'] else 'dropped'})" for e in _bm_dropped + _bm_kept)
            or "fresh"))
    # (1b) SellInputsNotice C4 (U3, DetSpy6moBarAge): the S&P 500 6-month history the deterioration
    # exits read was last updated before the previous trading session. Disclosure only: the exits
    # are unchanged. One log line every run (a separate line with its own prefix, so the line above
    # and its substring tests are unchanged), the footer note only when stale. NEVER a lane failure, NEVER a `_footer_items` entry, and never
    # a reason to send an email (the footer only rides an email sent for another reason). An older
    # payload without the key logs nothing and adds no footer. The log names what it could not
    # measure (depth-only basis, or no dated last bar) instead of calling it fresh; a failed
    # exit check gets no footer (its exits never ran, and the lane is already red for it).
    if "spy_6mo_age" in payload:
        _spy6_age = payload.get("spy_6mo_age")
        _spy6_note = benchmark_age.exit_note(_spy6_age)
        _spy6_failed = payload.get("deterioration_error") is not None   # same test as lane_failures
        if _spy6_note:
            _spy6_log = (f"last bar {_spy6_age['last_bar']} ({_spy6_age['sessions_old']} sessions old)"
                         + ("; exit check failed, no footer" if _spy6_failed else ""))
        elif payload.get("deterioration_basis") == "depth_only":
            _spy6_log = "n/a (depth-only)"
        else:
            _spy6_log = "fresh or undated"
        _log("6-month S&P age: " + _spy6_log)
        if _spy6_note and not _spy6_failed:
            _footer_lines.append("⚠ " + _spy6_note)
    # RiskListwiseYoung C2: how much of the book the risk series covered. One log
    # line every run; the footer note only when the beta could not be measured.
    _risk_cov = payload.get("risk_coverage")
    _log(risk_window.coverage_log_text(_risk_cov))
    _ro_unchecked = payload.get("risk_off_unchecked")
    # The RiskOffUnchecked text below can already end with this coverage note; the
    # note is skipped only when that text contains it (so it isn't printed twice).
    if isinstance(_risk_cov, dict) and _risk_cov.get("state") == "unmeasured":
        _risk_cov_note = risk_window.coverage_note(_risk_cov)
        _ro_in_text = (str(_ro_unchecked.get("text") or "")
                       if isinstance(_ro_unchecked, dict) else "")
        if _risk_cov_note and _risk_cov_note not in _ro_in_text:
            _footer_lines.append(_risk_cov_note)
    # RiskOffUnchecked (C4): a risk-off day with the portfolio beta unmeasured made
    # the de-risk check return nothing silently. Disclosure only: alerts that were
    # computed are still sent; the lane goes red + emails the failure (precedent:
    # held_stops_failed / manual_stops_unreadable).
    if isinstance(_ro_unchecked, dict):
        _ro_text = str(_ro_unchecked.get("text") or "")
        _log("RISK-OFF DE-RISK NOT CHECKED: " + _ro_text)
        _footer_lines.append(_ro_text)
        # A leg dropped for age is why the check reads it as unread: say so on the failure line
        # (otherwise "VIX couldn't be read" when it was read but old).
        _bm_drop_note = benchmark_age.note(_bm_dropped, icon=False)
        failures.append("risk_off_unchecked -- " + _ro_text
                        + (" " + _bm_drop_note if _bm_drop_note else ""))
    # Batch 1d (RiskOffEitherOr): a top-beta name whose 25% trim is under one whole share got no
    # risk-off alert; say so in the footer. Disclosure only: not a failure, no red lane, never a
    # reason to send an email (an older payload without the key adds nothing).
    _ro_subshare = payload.get("risk_off_subshare")
    if isinstance(_ro_subshare, str) and _ro_subshare:
        _log("RISK-OFF NO TRIM (under one share): " + _ro_subshare)
        _footer_lines.append("🛡️ " + _ro_subshare)
    # RiskOffRepeatsAfterLog C1 / C2: a name whose risk-off trim today's logged sales already cover,
    # or whose next trim is held across sessions (`risk_off_pace`). Disclosure only, like the line
    # above: never a failure, never a reason to send.
    _ro_done = payload.get("risk_off_done")
    if isinstance(_ro_done, str) and _ro_done:
        _log("RISK-OFF NO FURTHER TRIM: " + _ro_done)
        _footer_lines.append("🛡️ " + _ro_done)
    # The stale-bar note rides the footer only where it matters: a de-risk disclosure above, or
    # a risk-off trim in this run's alerts (a calm book with a stale bar says nothing).
    _bm_note = benchmark_age.note(_bm_dropped + _bm_kept)
    if _bm_note is not None and (
            isinstance(_ro_unchecked, dict)
            or any(a.get("kind") == "risk_off_derisk" for a in alerts if isinstance(a, dict))):
        _footer_lines.append(_bm_note)
    _log(f"computed {len(alerts)} protective alert(s): "
         + (", ".join(f"{a.get('kind')}/{a.get('ticker')}" for a in alerts) or "(none)"))
    # A dead news feed (docs/plans/news-feed-restore.md, D-4): the lane still does
    # all its work and sends its emails -- this only turns the heartbeat red.
    _news_line = _news_feed_check(payload.get("news_feed"))
    if _news_line:
        failures.append(_news_line)

    # exit_signals capture — closes the gap where WATCH/TRIM/EXIT/RISK_OFF signal
    # history only existed for days the app was opened (app.py's own MISS-path
    # capture). Idempotent upsert on (ticker, signal_date, signal_type), so this
    # is safe even if an interactive session also captures the same day.
    exit_signal_rows = []
    for d in payload.get("all_deterioration_signals", []):
        tier = d.get("tier")
        if tier not in ("WATCH", "TRIM", "EXIT"):
            continue
        exit_signal_rows.append({
            "ticker": d.get("ticker"), "signal_date": today_str, "signal_type": tier,
            "composite_score": d.get("composite_score"),
            "price_at_signal": d.get("price"),
            "dd_from_peak_pct": d.get("dd_from_peak_pct"),
            "pnl_pct": d.get("pnl_pct"),
            "below_ma_count": d.get("below_ma_count"),
            "rel_strength": d.get("rel_strength"),
        })
    for c in payload.get("risk_off_signals", []):
        exit_signal_rows.append({
            "ticker": c.get("ticker"), "signal_date": today_str, "signal_type": "RISK_OFF",
            "composite_score": c.get("composite_score"),
            "price_at_signal": c.get("price"),
            "dd_from_peak_pct": c.get("dd_from_peak_pct"),
            "pnl_pct": c.get("pnl_pct"),
            "below_ma_count": c.get("below_ma_count"),
            "rel_strength": c.get("rel_strength"),
        })
    # Sell-check-unread C5 (ExitSignalsCachedPrice): a signal computed from a saved
    # price copy is STILL recorded. These rows are read by live protective surfaces
    # (the 09:45 email's "handle exits before entering new positions" block via
    # _resolve_exit_alerts_for_email, its fingerprint, the Trade Journal's "matches an
    # active TRIM signal" caption) and by exit_velocity (composite_score), so dropping
    # them would hide a computed exit (U-H). R6 C1: the saved copy's price-derived
    # columns are NOT recorded (exit_signal_capture.scrub_for_saved_copy), so
    # protective_track_record never anchors a measured outcome on a stale price.
    # YahooNaN (U-D promoted 2026-12-15): a name whose price history ends before the
    # session judged (`behind`) is scrubbed the same way as a saved copy.
    # Coverage unknown (None / absent) = nothing to scrub (an unverified run keeps recording).
    _cached_sig = set(protective_coverage.stale_price_tickers(payload.get("coverage")))
    if _cached_sig:
        _cached_rows = sorted({str(r.get("ticker") or "").strip().upper()
                               for r in exit_signal_rows
                               if str(r.get("ticker") or "").strip().upper() in _cached_sig})
        exit_signal_rows = [
            exit_signal_capture.scrub_for_saved_copy(
                r, str(r.get("ticker") or "").strip().upper() in _cached_sig)
            for r in exit_signal_rows
        ]
        if _cached_rows:
            _log(f"exit_signals: {len(_cached_rows)} name(s) recorded without price fields "
                 f"(computed from a saved price copy or a price history that ends before "
                 f"the last session): {', '.join(_cached_rows)}")
    if exit_signal_rows and not is_trading_day(now_et.date()):
        # Only reachable under ALERT_FORCE=1 (the trading-day gate above is
        # skipped when forced). db.save_exit_signals_batch drops non-trading-
        # day rows and returns False -- which must not read as a write
        # failure, redden the heartbeat and send a failure email.
        _log(f"exit_signals: {len(exit_signal_rows)} row(s) not recorded -- "
             f"{today_str} is not a trading day (forced run).")
    elif exit_signal_rows:
        if db.save_exit_signals_batch(exit_signal_rows):
            _log(f"exit_signals captured ({len(exit_signal_rows)} rows, date={today_str}).")
        else:
            _log(f"exit_signals: WRITE FAILED for {len(exit_signal_rows)} row(s), "
                 f"date={today_str} — see warnings log.")
            failures.append("exit_signals")

    # R6 C2: the per-build tier sightings (a tier going away is a row too). Own helper:
    # a failed or skipped save never reaches `failures`.
    _capture_exit_sightings(payload, "cron_premarket")

    # Analyst-target consensus snapshot — log-only Phase 1, no alert wired yet.
    # Reuses the bundles already loaded for the checks above (zero extra API cost).
    target_rows = payload.get("analyst_target_snapshots", [])
    if target_rows:
        if db.save_analyst_target_snapshots_batch(target_rows):
            _log(f"analyst_target_snapshots captured ({len(target_rows)} rows, date={today_str}).")
        else:
            _log(f"analyst_target_snapshots: WRITE FAILED for {len(target_rows)} row(s), "
                 f"date={today_str} — see warnings log.")
            failures.append("analyst_target_snapshots")

    # Score history capture — roadmap B1, log-only, no readout/gate yet.
    # Reuses the bundles already loaded above (zero extra API cost).
    score_history_rows = payload.get("score_history", [])
    if score_history_rows:
        if db.save_score_history_batch(score_history_rows):
            _log(f"score_history captured ({len(score_history_rows)} rows, date={today_str}).")
        else:
            _log(f"score_history: WRITE FAILED for {len(score_history_rows)} row(s), "
                 f"date={today_str} — see warnings log.")
            failures.append("score_history")

    # Velocity check — detect WATCH tickers whose composite score is accelerating
    # toward TRIM. Silently skips when exit_signals has < 2 days of WATCH history
    # for a ticker; fills in naturally as data accumulates post-2026-07-21 launch.
    velocity_alerts: list[dict] = []
    # R1-A (VelocityUnread): computed BEFORE the try so a failed read / crash below can say
    # how many WATCH names lost their acceleration check (none = no alert was possible).
    _watch_tickers = watchlist_lane_checks.watch_tickers(payload.get("all_deterioration_signals"))
    try:
        from stock_analyzer.exit_velocity import find_accelerating_watches
        from stock_analyzer.constants import (
            EXIT_VELOCITY_LOOKBACK_DAYS, EXIT_VELOCITY_DROP_THRESHOLD,
        )
        # 2026-09-24 app review K1: was db.load_exit_signals(), whose own
        # except branch returns the same empty DataFrame on a genuine read
        # failure as on a real zero-row result -- indistinguishable from
        # "insufficient history" below. Swapped to the _or_none variant so a
        # failed read logs distinctly. Same fail-safe direction as before
        # (an outage still collapses to velocity_alerts=[], no false alert,
        # never a false one) -- this is an observability fix, not a
        # fail-open/fail-closed behavior change.
        _signals_hist = db.load_exit_signals_or_none(days_back=EXIT_VELOCITY_LOOKBACK_DAYS)
        if _signals_hist is None:
            _log("velocity check: exit-signals history read failed -- skipping "
                 "(may miss a real acceleration alert this run).")
            _vf = watchlist_lane_checks.velocity_failure(_watch_tickers, True)
            if _vf:
                failures.append(_vf)
        elif _watch_tickers and not _signals_hist.empty:
            velocity_alerts = find_accelerating_watches(
                _signals_hist, _watch_tickers,
                EXIT_VELOCITY_LOOKBACK_DAYS, EXIT_VELOCITY_DROP_THRESHOLD,
            )
            if velocity_alerts:
                _log("velocity alerts: " + ", ".join(
                    f"{v['ticker']} ({v['delta']:+.1f}pt over {v['n_days']}d)"
                    for v in velocity_alerts
                ))
            else:
                _log(f"velocity check: {len(_watch_tickers)} WATCH ticker(s), none accelerating.")
        else:
            _log("velocity check: no WATCH tickers or insufficient history — skip.")
    except Exception as _ve:
        _log(f"velocity check failed: {str(_ve)[:80]} — continuing without.")
        _vf = watchlist_lane_checks.velocity_failure(_watch_tickers, False, _ve)
        if _vf:
            failures.append(_vf)

    # D1: tickers whose deterioration signals were withheld this run (an
    # unaccounted split makes their cost basis unreliable). Must be treated
    # as reportable on its own -- a split-withheld-only run that fell
    # through the same "nothing to act on" gate as a genuinely quiet day
    # would send no email and disclose nothing, exactly the silent-filter
    # this finding exists to close.
    split_withheld = payload.get("split_withheld", [])
    if split_withheld:
        _log("split signal(s) withheld: " + ", ".join(split_withheld))

    # Sell-cards Batch 3 (BrokerOnlyUnprotected, owner U3 / U4): positions Robinhood holds
    # that the journal lacks have no stop / ladder / risk-off check. They are reportable on
    # their own (the email is sent even when this is all it has), re-sent daily like an open
    # call (Batch 1's decision reads the pseudo-alerts), and NEVER a lane failure (a journal
    # gap, not an engine fault). `broker_only` None = the Robinhood check couldn't run.
    _broker_only = payload.get("broker_only")
    _bo_items = _protective_resend.broker_only_items(_broker_only)
    if _bo_items:
        _log("broker-only positions (no journal lot): "
             + ", ".join(i["ticker"] for i in _bo_items))
    elif "broker_only" in payload and _broker_only is None:
        _log("broker share-count check: not checked this run (no snapshot or the read failed).")

    # Combined fingerprint includes velocity tickers AND split-withheld
    # tickers so either a new acceleration or a newly-detected/newly-cleared
    # split triggers a re-send even when the hard-alert set is unchanged.
    _fp_input = (
        alerts
        + [{"kind": "velocity", "ticker": v["ticker"]} for v in velocity_alerts]
        + [{"kind": "split_withheld", "ticker": t} for t in split_withheld]
        # a later slot that re-prices a name changes the fingerprint and still sends
        + [{"kind": "coverage_gap", "ticker": t}
           for t in protective_coverage.gap_tickers(payload.get("coverage"))]
        # HeldStopFooterNoAlert: a held-stop note (a young holding with no automatic
        # stop yet) is reportable on its own, once per changed set, never daily
        + _footer_items
        # BrokerOnlyUnprotected: a Robinhood-only position is reportable on its own
        + _bo_items
    )
    fp = _fingerprint(_fp_input)
    sent = False
    _resend = None
    _nothing_to_send = not (alerts or velocity_alerts or split_withheld or _footer_items
                            or _bo_items)
    if _price_outage:
        _log("no protective email — the scan could not run (see failure email).")
    elif _nothing_to_send:
        if isinstance(payload.get("risk_off_unchecked"), dict):
            # Not an all-clear: the de-risk check couldn't run (failure logged above).
            _log("no protective alert — no alert email (the de-risk check couldn't "
                 "run: see the failure above).")
        elif _cov_failures:
            # Not an all-clear: a held name or a check wasn't really run (failure above).
            _log("no protective alert — a check didn't run, see the failure above.")
        else:
            _log("nothing to act on — no email.")
    else:
        # ProtectiveEmailOncePerSet: an open hard call is re-sent every trading day and
        # when it gets larger; a velocity / split / footer-only set stays once per set.
        # A saved open-map that can't be read decodes to None (no day number, still sends).
        _open_state = db.load_alert_state(_PROTECTIVE_OPEN_ROW)
        _prior_open = (_protective_resend.decode_open(_open_state.get("last_fingerprint"))
                       if _open_state is not None else None)
        _resend = _protective_resend.decide(
            alerts + _bo_items, today=now_et.date(),
            last_emailed_date=state.get("last_emailed_date"),
            last_fp=state.get("last_fingerprint"), fp=fp, prior_open=_prior_open,
            sessions_between=trading_sessions_between)
        _log(f"protective resend: reason={_resend['reason']} send={_resend['send']} "
             f"day_n={_resend['day_n'] or '(none)'}")
        if not _resend["send"] and not force:
            _log(f"unchanged since last send (fp={fp}) — no email (anti-spam).")
        else:
            # U6: the Robinhood check couldn't run and the email carries a share-sized
            # alert: one footer line (added after the fingerprint, so a failing read
            # never re-sends by itself).
            _bk_unchecked = payload.get("broker_unchecked_line")
            # SectorSetInApp (U2): this lane's email (a protective email: it has no buy
            # candidates) says so when the owner's sector settings couldn't be read, for the
            # held names that fall back to Yahoo's label. A footer line, as the other
            # disclosures here: it rides an email sent for another reason, never a send reason.
            _os_line = _owner_sectors_email_line(now_et)
            subject, html = render_alert_email(
                alerts, payload.get("built_at", today_str), velocity_alerts=velocity_alerts,
                split_withheld=split_withheld,
                footer_lines=(_footer_lines + ([_bk_unchecked] if _bk_unchecked else [])
                              + ([_os_line] if _os_line else [])),
                broker_only=(_broker_only if _bo_items else None),
                day_n=_resend["day_n"],
                first_emailed={k: v.get("since") for k, v in _resend["open"].items()},
                resend_reason=_resend["reason"] if _resend["send"] else None,
                footer_tickers=(sorted({i["ticker"] for i in _footer_items})
                                if _footer_items else None),
            )
            sent = _send_email("protective", subject, html)
            if not sent:
                # EmailSendFailGreen: a decided-to-send email that never left must turn
                # the lane red (08:00 is the only slot in EST, nothing else retries).
                failures.append("premarket_email_not_delivered -- the protective email was "
                                "not delivered (send failed, or no API key / address); "
                                "dedup state not saved")

    if _price_outage:
        # Not a legitimately empty run: leave dedup state alone so a later
        # slot (EDT only -- see above) that CAN price the book sends normally.
        _log("state NOT saved — the scan did not run; a later slot (if any today) can retry.")
    elif sent or _nothing_to_send:
        # Save dedup state ONLY on a real send or a legitimately empty run — so a
        # transient Resend failure is retried by the later DST slot rather than
        # silently suppressed (matches buy-lane dedup contract).
        if db.save_alert_state(today_str, fp, _PROTECTIVE_ROW):
            _log(f"state saved (row={_PROTECTIVE_ROW}, date={today_str}, fp={fp}).")
        else:
            _log("state NOT saved (DB offline / table missing) — dedup degrades to always-send.")
        # The open-map rides the same condition (an empty run saves an empty map, which
        # is how a cleared call drops out and a returning one restarts at day 1).
        if db.save_alert_state(
                today_str,
                _protective_resend.encode_open(_resend["open"] if _resend is not None else {}),
                _PROTECTIVE_OPEN_ROW):
            _log(f"state saved (row={_PROTECTIVE_OPEN_ROW}, open protective calls).")
        else:
            _log("open-calls state NOT saved (DB offline / table missing) — day numbers "
                 "will be missing from the next re-send.")
    else:
        _log("email not sent — state NOT saved so later slot can retry.")
    if failures:
        _LAST_LANE_FAILURE_DETAIL = "; ".join(failures)
        _notify_lane_failure("premarket", now_et, failures)
    _log(f"premarket done · sent={sent}"
         + (f" · FAILURES={len(failures)}" if failures else ""))
    return 1 if failures else 0


def _eod_held_stop_floors(payload, now_et) -> list[str]:
    """EOD writer for the saved held-stop floors (#26 C3c). Returns the failure
    lines for `_run_eod` (empty = fine); NEVER raises and never blocks the lane's
    other steps. It saves the EFFECTIVE AUTO result `payload["held_stops"]` as of the
    ET date `now_et.date()` (stop(D), built from sessions before D, not a stop from a
    just-closed bar that may still be revised), NEVER `port_df["Stop"]`, so a manual
    stop can't leak into the floor. A non-trading day writes nothing. Unreadable
    saved floors: no write (it would overwrite rows it never saw) and a failure."""
    try:
        as_of = now_et.date()
        if not is_trading_day(as_of):
            _log("held_stop_floor: not an ET trading day; nothing to write.")
            return []
        held_stops = payload.get("held_stops")
        if not isinstance(held_stops, dict):
            _log("held_stop_floor: no held stops in the payload (no book or no prices); "
                 "nothing to write.")
            return []
        if payload.get("held_stop_floors_readable") is not True:
            _log("held_stop_floor: NOT written; the saved floors could not be read "
                 "(if the table is new: apply docs/sql/held-stop-floors.sql).")
            return ["held_stop_floor: floors could not be read; not written "
                    "(if the table is new: apply docs/sql/held-stop-floors.sql)"]
        rows = _held_stop_floor.rows_to_write(held_stops, as_of)
        # C3cFloorBug: a floor check that RAISED keeps today's stop but is never written,
        # so that name's saved floor would go stale silently. A code defect: red.
        bug = []
        for _t, _h in sorted(held_stops.items(), key=lambda kv: str(kv[0])):
            _fl = _h.get("floor") if isinstance(_h, dict) else None
            if (isinstance(_fl, dict)
                    and str(_fl.get("reason") or "").startswith(_held_stop_wiring.FLOOR_CHECK_FAILED)):
                _log(f"held_stop_floor: {_t} floor check failed ({_fl.get('reason')}); "
                     "today's stop kept, nothing saved for it.")
                bug.append(str(_t))
        bug_fail = ([f"held_stop_floor: floor check failed for {', '.join(bug)}"] if bug else [])
        # One line per name whose saved floor bound on a FULL-history day, with the
        # amount (saved - computed); no size filter, so a big one is never hidden.
        for _t, _h in sorted(held_stops.items(), key=lambda kv: str(kv[0])):
            _fl = _h.get("floor") if isinstance(_h, dict) else None
            if (isinstance(_fl, dict) and _fl.get("state") == _held_stop_floor.APPLIED
                    and _h.get("basis") == "full"):
                try:
                    _diff = float(_fl["value"]) - float(_fl["computed"])
                    _log(f"held_stop_floor: {_t} saved floor bound on a full-history day: "
                         f"saved {float(_fl['value']):.2f} vs computed {float(_fl['computed']):.2f} "
                         f"(+{_diff:.2f})")
                except (KeyError, TypeError, ValueError):
                    _log(f"held_stop_floor: {_t} saved floor bound on a full-history day "
                         "(amount unreadable)")
        if not rows:
            _log("held_stop_floor: nothing to write (no full-basis stop with a complete episode).")
            return bug_fail
        _ok, _detail = db.save_held_stop_floors(rows)
        if _ok:
            _log(f"held_stop_floor: wrote {len(rows)} row(s) ({', '.join(r['ticker'] for r in rows)}).")
            return bug_fail
        _log(f"held_stop_floor: NOT written; {_detail}")
        return ["held_stop_floor: " + str(_detail)] + bug_fail
    except Exception as e:  # noqa: BLE001
        _log(f"held_stop_floor FAILED; {str(e)[:120]}; continuing.")
        return [f"held_stop_floor: {str(e)[:120]}"]


def _eod_held_stop_carry(payload, now_et) -> list[str]:
    """EOD writer for the saved carried held stops (SlidingStop C3). Returns the
    failure lines for `_run_eod` (empty = fine); NEVER raises and never blocks the
    lane's other steps. Like `_eod_held_stop_floors` it saves the EFFECTIVE AUTO
    result `payload["held_stops"]` (never `port_df["Stop"]`, so a manual stop can't
    leak in) as of the ET date `now_et.date()`; a non-trading day writes nothing.
    FAIL CLOSED: unreadable saved rows or an unreadable journal write nothing (the
    write would overwrite rows it never saw / lapse-check against nothing) and fail.
    Then it sweeps the rows of sold positions (`held_stop_carry.sweep_tickers`),
    after the save and even when no row was written."""
    try:
        as_of = now_et.date()
        if not is_trading_day(as_of):
            _log("held_stop_carry: not an ET trading day; nothing to write.")
            return []
        held_stops = payload.get("held_stops")
        if not isinstance(held_stops, dict):
            _log("held_stop_carry: no held stops in the payload (no book or no prices); "
                 "nothing to write.")
            return []
        if payload.get("held_stop_carry_readable") is not True:
            _log("held_stop_carry: NOT written; the saved carried stops could not be read "
                 "(if the table is new: apply docs/sql/held-stop-carry.sql).")
            return ["held_stop_carry: carried stops could not be read; not written "
                    "(if the table is new: apply docs/sql/held-stop-carry.sql)"]
        if payload.get("held_stop_journal_readable") is not True:
            _log("held_stop_carry: NOT written; the trade journal could not be read.")
            return ["held_stop_carry: the trade journal could not be read; not written"]
        failures: list[str] = []
        # a forced mid-session run would pass a partial bar: before the close the map is
        # empty, so the seed guard blocks every seed while a valid row still advances
        session_closes, _after_close = _eod_session_closes.session_closes_for_write(
            payload.get("held_stop_session_closes"), now_et)
        if not _after_close:
            _log("held_stop_carry: forced before the close; no new carried stop is "
                 "seeded today.")
        _prior = payload.get("held_stop_carry")
        _sigs = payload.get("held_stop_journal_sigs")
        # Sell-check-unread C5 (U-E): a saved-copy name whose stop fell back to the
        # cached 6-month frame (basis partial / prior_session) must not advance or
        # seed a saved row from that frame (an advance needs no today-dated bar, and a
        # cached frame can carry an intraday-partial one). This also applies when
        # the stop itself came from a fresh 1y frame: the seed guard's session
        # close (held_stop_session_closes) is read from the cached bundle. Only a
        # FULL-basis stop (fresh long history, no cache fallback, and exempt from
        # the seed guard) still writes. The sweep below reads
        # `held_tickers`, so a skipped name is never swept as sold.
        # YahooNaN (U-D promoted 2026-12-15): only a SAVED COPY is skipped here, not a
        # `behind` name (also in `eod_withheld`): a behind name's stop is built only
        # from bars before `as_of` (held_stop.py), and the seed guard already blocks a
        # seed without a today-dated bar (headless_alert_engine.py), so it still advances
        # its carry row; skipping it would let the row lapse next session. Unknown
        # coverage -> [] -> nothing skipped (the same as an absent eod_withheld).
        _wh = set(protective_coverage.cached_tickers(payload.get("coverage")))
        _skip_carry = sorted(
            str(t).strip().upper() for t, h in held_stops.items()
            if str(t).strip().upper() in _wh
            and not (isinstance(h, dict) and h.get("basis") == "full"))
        _write_stops = held_stops
        if _skip_carry:
            _write_stops = {t: h for t, h in held_stops.items()
                            if str(t).strip().upper() not in _skip_carry}
            _log(f"held_stop_carry: not written for saved-copy name(s): "
                 f"{', '.join(_skip_carry)}.")
        rows = _held_stop_carry.rows_to_write(
            _write_stops, as_of,
            journal_sigs=_sigs if isinstance(_sigs, dict) else {},
            avg_costs={},
            prior_rows=_prior if isinstance(_prior, dict) else {},
            session_closes=session_closes,
            journal_readable=True, carry_readable=True)
        # A carry check that RAISED keeps today's stop but is never written (a code
        # defect, like C3cFloorBug): red.
        bug = _held_stop_carry.carry_check_failures(held_stops)
        for _t in bug:
            _h = held_stops.get(_t)
            _c = _h.get("carry") if isinstance(_h, dict) else None
            _log(f"held_stop_carry: {_t} carry check failed "
                 f"({_c.get('reason') if isinstance(_c, dict) else '?'}); "
                 "today's stop kept, nothing saved for it.")
        if bug:
            failures.append(f"held_stop_carry: carry check failed for {', '.join(bug)}")
        # One line per name whose carried stop bound today, with the amount.
        for _t, _h in sorted(held_stops.items(), key=lambda kv: str(kv[0])):
            _c = _h.get("carry") if isinstance(_h, dict) else None
            if isinstance(_c, dict) and _c.get("state") == _held_stop_carry.APPLIED:
                try:
                    _diff = float(_c["value"]) - float(_c["computed"])
                    _log(f"held_stop_carry: {_t} carried stop bound ({_h.get('basis')}): "
                         f"carried {float(_c['value']):.2f} vs computed {float(_c['computed']):.2f} "
                         f"(+{_diff:.2f})")
                except (KeyError, TypeError, ValueError):
                    _log(f"held_stop_carry: {_t} carried stop bound ({_h.get('basis')}) "
                         "(amount unreadable)")
        if rows:
            _ok, _detail = db.save_held_stop_carry(rows)
            if _ok:
                _log(f"held_stop_carry: wrote {len(rows)} row(s) "
                     f"({', '.join(r['ticker'] for r in rows)}).")
            else:
                _log(f"held_stop_carry: NOT written; {_detail}")
                failures.append("held_stop_carry: " + str(_detail))
        else:
            _log("held_stop_carry: nothing to write.")
        # Sweep: saved - held. `held` is known only from a real ticker list; None
        # (held or saved unknown) deletes nothing.
        _held_list = payload.get("held_tickers")
        held = ({str(t).strip().upper() for t in _held_list}
                if isinstance(_held_list, list) else None)
        saved = db.load_held_stop_carry_tickers_or_none()
        to_del = _held_stop_carry.sweep_tickers(saved, held)
        if to_del is None:
            _log("held_stop_carry: sweep skipped (held or saved set unknown).")
        elif to_del:
            _ok, _detail = db.delete_held_stop_carry(sorted(to_del))
            if _ok:
                _log(f"held_stop_carry: swept {len(to_del)} sold position(s) "
                     f"({', '.join(sorted(to_del))}); {_detail}.")
            else:
                _log(f"held_stop_carry: sweep NOT done; {_detail}")
                failures.append("held_stop_carry: " + str(_detail))
        return failures
    except Exception as e:  # noqa: BLE001
        _log(f"held_stop_carry FAILED; {str(e)[:120]}; continuing.")
        return [f"held_stop_carry: {str(e)[:120]}"]


def _run_eod(now_et, force: bool) -> int:
    # Reset at the top, mirroring `_run_maintenance`'s own established
    # pattern -- otherwise a stale detail string from a PRIOR failed run
    # (this lane's or read directly rather than through the dispatcher)
    # could linger and be misread as describing the current run.
    global _LAST_LANE_FAILURE_DETAIL
    _LAST_LANE_FAILURE_DETAIL = None

    today_str = now_et.date().isoformat()
    if not force:
        if not is_trading_day(now_et.date()):
            _log("eod: not an ET trading day — skip.")
            return 0
        if now_et.hour < ALERT_EOD_HOUR_ET:
            _log(f"eod: too early (ET hour {now_et.hour} < {ALERT_EOD_HOUR_ET}) — wait for post-close slot.")
            return 0

    payload = compute_eod(today=now_et.date())
    if payload.get("reason") == "db_unavailable":
        return _handle_db_unavailable(
            "eod", now_et,
            "; ".join(payload.get("errors", [])) or "holdings unreadable")
    for e in payload.get("errors", []):
        _log(f"engine note: {e}")
    # Sell-check-unread C5: the EOD price coverage, every run. A saved-copy name AND a
    # fresh read whose last bar is before the session (U-D promoted 2026-12-15,
    # YahooNaN) both go through `eod_withheld` below. Keyed on the key being present:
    # an older payload shape logs nothing.
    if "coverage" in payload:
        for _cl in protective_coverage.log_lines(payload.get("coverage")):
            _log(_cl)

    # 2026-09-21 app-review Defect #2 fix: every write step below used to
    # log its own failure but never propagated it into this function's
    # return code, which always returned 0 unconditionally (unless the
    # WHOLE run was blocked by a full DB outage above) -- so a heartbeat of
    # "ok" could coexist with several of these writes having silently
    # failed all along. `failures` mirrors the `_run_maintenance` lane's
    # own pattern exactly (the established precedent for "isolated
    # sub-job failures must flip the heartbeat, not just get logged").
    # Only a write that SHOULD have succeeded and didn't goes in this list
    # -- a write that's legitimately conditional (e.g. 0 qualifying
    # rec_events rows today, no held tickers for sentiment) is never a
    # failure and must never be added here.
    failures: list[str] = []

    # 2026-10-11 audit D-M1: a total PRICE-provider outage (every bundle
    # failed, or the portfolio frame came back empty) is not the same thing
    # as an empty book. `snapshot_rows` is [] either way, but on these two
    # reasons the holdings WERE read and simply couldn't be priced -- so
    # writing steps 1b-1d would persist a fabricated book (gross_book=0,
    # net_equity = -margin debit) into permanent history, and the fresh row
    # would also satisfy System Trust's freshness check while the lane
    # reported green. Skip those three writes and flip the heartbeat. A
    # genuine `no_holdings` (an all-cash account) is real and still writes.
    _book_outage_reason = payload.get("reason")
    _book_outage = _book_outage_reason in ("no_bundles", "empty_port_df")
    if _book_outage:
        failures.append(f"price_outage: {_book_outage_reason} -- account/risk/rec_events "
                        f"snapshots skipped")
    # NB: no `manual_stops_unreadable` failure here (2026-10-30 review): no EOD
    # write depends on stops; the engine-note loop above already logs it.

    # PARTIAL price outage (D-M1 review follow-up; owner decision 3A',
    # 2026-10-12): some holdings read fine but could not be priced, so
    # `rows` silently omits them and every book-derived number below is
    # understated (one missing ~$3k name turns 3.15x leverage into ~4.4x).
    # "Records withhold": skip the account row (gross_book is NOT NULL, so
    # it can't be blanked without a DDL change, and the cash alone says
    # nothing), blank the risk row's book-derived fields, and fail the
    # lane. Any missing holding counts -- no tolerance, so no new constant.
    # `held_tickers` is the raw book from _build_context, captured BEFORE
    # any price fetch; if it is absent, coverage can't be verified and the
    # book is treated as unverified too (same rule as risk_metric_history).
    # The PRICED set comes from port_df, not snapshot_rows: build_portfolio_df
    # keeps a real price for every holding it could price, but stores
    # int(shares), so a sub-1-share lot has Shares == 0 and compute_eod's
    # `sh > 0` filter drops it from snapshot_rows -- reading that as
    # "unpriced" would flag a fractional DRIP lot every day (review
    # blocking #2). snapshot_rows is added too, as a strict subset.
    _priced = {str(r.get("ticker", "")).upper() for r in payload.get("snapshot_rows", [])}
    _pdf = payload.get("port_df")
    if _pdf is not None and not getattr(_pdf, "empty", True) \
            and "Ticker" in _pdf.columns and "Price" in _pdf.columns:
        import pandas as _pd_eod
        _px = _pd_eod.to_numeric(_pdf["Price"], errors="coerce")
        _priced |= {str(t).strip().upper() for t in _pdf.loc[_px > 0, "Ticker"]}
    _held_raw = payload.get("held_tickers")
    if _book_outage or _book_outage_reason == "no_holdings":
        # Total outage is handled above; `no_holdings` is a real empty book
        # (D-M1) -- compute_eod returns early without held_tickers there, so
        # it must not read as "coverage unverified" (review blocking #1).
        _unpriced: "list | None" = []
    elif isinstance(_held_raw, (list, tuple)):
        _unpriced = sorted({str(t).strip().upper() for t in _held_raw if str(t).strip()} - _priced)
    else:
        _unpriced = None
    # Sell-check-unread C5 (U-E): a saved-copy name has a port_df price, so it is in
    # `_priced` above; the engine withheld it from every book figure, so it counts
    # as unpriced here (the existing records-withhold rule then skips the account row
    # and blanks the risk row; `held_tickers` keeps it from being swept as sold).
    # YahooNaN (U-D promoted 2026-12-15): a US name whose price history ends before the
    # session is withheld the same way (strict: a missing bar is withheld every EOD).
    # `eod_withheld` is read only when present as a list (an older payload has none);
    # an unverified held list (`_unpriced is None`) stays as it is.
    _withheld_raw = payload.get("eod_withheld")
    _withheld = (sorted({str(t).strip().upper() for t in _withheld_raw if str(t).strip()})
                 if isinstance(_withheld_raw, list) else [])
    # R7 C2: the pre-merge list (held names with NO price). A saved-copy name has a
    # port_df price and is inside the pullback book figure, so the pullback caveat
    # needs the two kinds apart.
    _unpriced_no_px = _unpriced
    if isinstance(_unpriced, list) and _withheld:
        _unpriced = sorted(set(_unpriced) | set(_withheld))
    _partial_outage = _unpriced is None or bool(_unpriced)
    # Sell-check-unread C5 review: compute_eod couldn't build the price coverage
    # (an internal fault) although the held list is real, so nothing was withheld
    # and a saved-copy price may be recorded tonight. Red, never silent (the
    # premarket's held_coverage_unverified rule). Keyed on the key being present:
    # an older payload shape has no coverage at all.
    _held_coverage_unverified = bool(
        "coverage" in payload and payload.get("coverage") is None
        and not _book_outage and isinstance(_held_raw, (list, tuple)) and _held_raw)
    if _held_coverage_unverified:
        failures.append("held_coverage_unverified -- the EOD couldn't check which held "
                        "names had no confirmed close (saved copy or price history "
                        "behind), so tonight's records may carry a stale price for some "
                        "names")
    if _partial_outage:
        _shown = ([f"{t} ({protective_coverage.eod_withheld_reason(payload.get('coverage'), t)})"
                   if t in _withheld else t for t in _unpriced]
                  if _unpriced is not None else [])
        _what = ("held-ticker list unavailable, coverage unverified" if _unpriced is None
                 else f"{len(_unpriced)} holding(s) unpriced: {', '.join(_shown[:8])}"
                      + (" ..." if len(_unpriced) > 8 else ""))
        failures.append(f"partial_price_outage: {_what} -- account snapshot skipped, "
                        f"risk-row book metrics withheld, rec_events capture skipped, "
                        f"vol-forecast PORTFOLIO row skipped. To recover today's rows once "
                        f"prices load, re-run the eod lane the same evening with "
                        f"ALERT_FORCE=1 (the writes are idempotent by date)")
        _log(f"PARTIAL PRICE OUTAGE — {_what}; not recording an understated book.")

    # 1. Today's-P&L baseline: write today's snapshot (idempotent upsert). Makes
    # the baseline deterministic even on days the app isn't opened post-close.
    rows = payload.get("snapshot_rows", [])
    if not rows:
        _log("daily_snapshot skipped — no positions in payload.")
    # held_tickers is the holdings-table list (compute_eod payload), so a
    # holding left out of `rows` because it failed to price -- the 3A'
    # partial-outage case above -- is kept, not swept as sold. Passed
    # through as-is: None (list unavailable) makes the writer skip the sweep.
    elif db.save_daily_snapshot(now_et.date(), rows, held_tickers=_held_raw
                                if isinstance(_held_raw, (list, tuple)) else None):
        _log(f"daily_snapshot written ({len(rows)} positions, date={today_str}).")
    else:
        _log(f"daily_snapshot NOT written ({len(rows)} rows; DB offline / table missing).")
        failures.append("daily_snapshot")

    # 1a. N1 automatic repair of PAST account_daily_snapshots rows (a trade
    # reached the journal after the row was written). Runs from stored /
    # historical closes, so it is independent of today's book or price outage;
    # never touches today's row; a problem flips the heartbeat but never blocks
    # the day's writes below (docs/plans/account-snapshot-repair.md C5).
    _repair_pending = None     # fingerprint to save once the failure email is delivered (C6b)
    try:
        _repair_res = _acct_autorepair.run_auto_repair(
            db, now_et.date(), now_et,
            lookback_days=ACCOUNT_SNAPSHOT_REPAIR_LOOKBACK_DAYS)
        _log(_acct_autorepair.summary_line(_repair_res))
        _repair_lines, _repair_pending = _repair_failure_lines(_repair_res, now_et)
        failures.extend(_repair_lines)
    except Exception as e:  # noqa: BLE001
        _log(f"account_snapshot_repair FAILED — {str(e)[:120]} — continuing.")
        failures.append(f"account_snapshot_repair: {str(e)[:120]}")

    # 1a2. Saved held-stop floors (#26 C3c): the effective AUTO stops, full basis only.
    failures.extend(_eod_held_stop_floors(payload, now_et))
    # 1a3. Saved carried held stops (SlidingStop C3): the effective AUTO stops on
    # full / partial / prior-close basis, plus the sweep of sold positions.
    failures.extend(_eod_held_stop_carry(payload, now_et))

    if _book_outage:
        _log(f"account_daily_snapshot / portfolio_risk_snapshot / rec_events SKIPPED — "
             f"price outage ({_book_outage_reason}); not writing a book that could not "
             f"be priced (date={today_str}).")
    else:
        # 1b. Account-level leverage/margin-cushion history — reuses the SAME
        # `rows` (snapshot_rows) just written above, no second fetch. Feeds the
        # Account page's "Leverage & Margin Cushion" chart. Never gates anything
        # — history/awareness only. A failed write is logged distinctly from a
        # successful one so a silent DB-offline day doesn't read like a normal
        # no-op (see model_predictions steps below for the same convention).
        if _partial_outage:
            # 3A' (see above): an understated gross_book can't be stored as
            # NULL, and the cash alone says nothing -- skip the day's row.
            _log(f"account_daily_snapshot SKIPPED — partial price outage; not writing "
                 f"an understated book (date={today_str}).")
        else:
            try:
                _acct_cash_rec = db.load_account_cash()
                # gross_book = exact shares x close summed over book_positions
                # (Market Value only as a fallback), not a re-sum of the
                # int(shares)-truncated rows -- see compute_eod.
                _acct_row = compute_account_snapshot(
                    now_et.date(), rows, _acct_cash_rec,
                    MARGIN_MAINTENANCE_RATE, ACCOUNT_CASH_STALE_DAYS, now_et,
                    gross_book=payload.get("gross_book"),
                )
                # N1 provenance (docs/plans/account-snapshot-repair.md C4).
                # NEVER add original_gross_book / repaired_at here: the merge-
                # upsert would wipe a repair's set-once value on a re-run.
                _acct_row["journal_max_trade_id"] = payload.get("journal_max_trade_id")
                _acct_row["book_positions"] = payload.get("book_positions")
                if _acct_row["journal_max_trade_id"] is None:
                    failures.append("account_snapshot_provenance: journal max trade id "
                                    "unreadable -- row written as legacy (never checked "
                                    "for late trades)")
                if _acct_row["book_positions"] is None:
                    failures.append("account_snapshot_provenance: book_positions "
                                    "unavailable -- a late trade will flag this row but "
                                    "it can't be repaired")
                _acct_save_info: dict = {}
                if db.save_account_daily_snapshot(_acct_row, info=_acct_save_info):
                    if _acct_save_info.get("provenance_dropped"):
                        failures.append("account_snapshot_provenance: columns missing, "
                                        "provenance dropped (apply "
                                        "docs/sql/account-snapshot-provenance.sql)")
                    # Also log the old truncated-share row sum, so the size of
                    # the 2026-10-12 regime step (X = fractional remainders the
                    # history used to omit) is measurable from the first run.
                    _row_sum = sum(float(r.get("shares") or 0) * float(r.get("close_price") or 0)
                                   for r in rows)
                    _log(f"account_daily_snapshot written (gross_book=${_acct_row['gross_book']:,.0f}, "
                         f"truncated-share sum=${_row_sum:,.0f}, "
                         f"leverage={_acct_row['leverage']}, "
                         f"journal_max_trade_id={_acct_row['journal_max_trade_id']}, "
                         f"book={'none' if _acct_row['book_positions'] is None else str(len(_acct_row['book_positions'])) + ' positions'}, "
                         f"date={today_str}).")
                else:
                    _log(f"account_daily_snapshot NOT written (DB offline / table missing, date={today_str}).")
                    failures.append("account_daily_snapshot")
            except Exception as e:
                _log(f"account_daily_snapshot FAILED — {str(e)[:120]} — continuing.")
                failures.append(f"account_daily_snapshot: {str(e)[:120]}")

        # 1c. Portfolio-level risk-metric history (Recommendation-Outcomes-
        # Measurement Phase 1a — docs/plans/recommendation-outcomes-measurement.md
        # §10/§11). Reuses the SAME `payload` from this run's own compute_eod call
        # above — `port_df`/`port_risk` were already computed for the fragility
        # read inside _build_context, `held_data` was already loaded for the
        # sentiment snapshot below — no second fetch of any kind. Feeds the
        # Account page's "Portfolio Risk Trend" chart. Never gates anything —
        # history/awareness only, same posture as 1b above. A failed write is
        # logged distinctly from a successful one so a silent DB-offline day
        # doesn't read like a normal no-op.
        try:
            # held_tickers=payload.get("held_tickers") deliberately has no `or`
            # fallback -- an `or` would silently convert a legitimate empty list
            # (or a cold-start None) into something else and defeat the
            # None/[]/list three-state contract correlation_unchecked relies on
            # (2026-10-09, correlation-verification follow-on to G-25/G-26).
            _log(risk_window.coverage_log_text(payload.get("risk_coverage")))
            _risk_diag: dict = {}
            _risk_row = build_portfolio_risk_snapshot(
                now_et.date(), payload.get("port_df"), payload.get("port_risk"),
                payload.get("held_data", {}),
                held_tickers=payload.get("held_tickers"), diagnostics=_risk_diag,
            )
            if _partial_outage:
                # 3A': beta, top sector and concentration were computed on a
                # book missing some holdings. All four columns are nullable.
                # The correlation fields are judged separately by the builder:
                # withheld when a holding's bundle failed (it is then missing
                # from the matrix), but a bundle that loaded history without a
                # current price stays in the matrix, so that reading can still
                # verify and persist -- correctly, since its returns are real.
                # corr_coverage_n stays: it is a true fact about the inputs.
                for _k in ("portfolio_beta", "top_sector", "top_sector_pct",
                           "max_single_name_pct"):
                    _risk_row[_k] = None
                _log(f"portfolio_risk_snapshot: book-derived metrics withheld — partial "
                     f"price outage (date={today_str}).")
            if _risk_diag.get("corr_withheld"):
                _log(f"portfolio_risk_snapshot: correlation reading withheld as "
                     f"unverified (unchecked={_risk_diag.get('corr_unchecked')}, "
                     f"n_obs={_risk_diag.get('corr_n_obs')}, date={today_str}) — "
                     f"row still written with avg_pairwise_corr/diversification_score NULL.")
            if db.save_portfolio_risk_snapshot(_risk_row):
                _log(f"portfolio_risk_snapshot written (beta={_risk_row['portfolio_beta']}, "
                     f"top_sector={_risk_row['top_sector']}, date={today_str}).")
            else:
                _log(f"portfolio_risk_snapshot NOT written (DB offline / table missing, date={today_str}).")
                failures.append("portfolio_risk_snapshot")
        except Exception as e:
            _log(f"portfolio_risk_snapshot FAILED — {str(e)[:120]} — continuing.")
            failures.append(f"portfolio_risk_snapshot: {str(e)[:120]}")
            _risk_row = None

        # 1d. rec_events capture (Recommendation-Outcomes-Measurement Phase 1b —
        # docs/plans/recommendation-outcomes-measurement.md §10/§11). Reuses the
        # SAME `payload`/`_risk_row` this run already computed above — no second
        # fetch of port_df/port_risk/held_data/avg_pairwise_corr/corr_coverage_n.
        # Never gates anything — retrospective attribution capture only. A
        # failed write is logged distinctly from a successful no-op, same
        # convention as 1b/1c above.
        # R6 C5 (owner decision Q2): skipped on a partial price outage, the same
        # rule as the risk row's book metrics above. The capture reads the same
        # understated book and saved-copy prices, so a night that is missing a
        # name must not record it. No failure line of its own: the
        # partial_price_outage line already names the recovery (an ALERT_FORCE=1
        # re-run the same evening writes normally).
        if _partial_outage:
            _log(f"rec_events: skipped — partial price outage (same rule as the risk "
                 f"row's book metrics) (date={today_str}).")
        else:
            try:
                from stock_analyzer.reference_data import resolve_universe_or_none
                _re_sc, _, _re_sc_err = resolve_universe_or_none("sector_candidates")
                _re_du, _, _re_du_err = resolve_universe_or_none("discovery_universe")
                if _re_sc_err:
                    _log(f"rec_events: sector_candidates unavailable this run ({_re_sc_err}) — using {{}}.")
                if _re_du_err:
                    _log(f"rec_events: discovery_universe unavailable this run ({_re_du_err}) — using {{}}.")

                def _rec_events_price_fn(ticker: str):
                    import stock_analyzer.data as _data
                    hist = _data.fetch_price_history(ticker, period="5d")
                    if hist is None or hist.empty or "Close" not in hist.columns:
                        return None
                    closes = hist["Close"].dropna()
                    return float(closes.iloc[-1]) if len(closes) else None

                _re_trades_df = db.load_trades()
                _re_rows = build_rec_event_rows(
                    now_et.date(),
                    payload.get("port_df"), payload.get("port_risk"),
                    payload.get("held_data", {}), _re_trades_df, _risk_row,
                    _re_sc or {}, _re_du or {},
                    None,  # portfolio_value: not needed by the ADD-generation path this
                           # capture reads (add_dollars is not a persisted field) —
                           # see rec_events_capture._build_diversify_add_rows.
                    price_fn=_rec_events_price_fn,
                )
                if not _re_rows:
                    _log("rec_events: 0 qualifying row(s) this run — nothing to write.")
                else:
                    _re_result = db.save_rec_events(_re_rows)
                    if _re_result.get("saved"):
                        _log(f"rec_events written ({_re_result['saved']} row(s), date={today_str}).")
                    else:
                        _log(f"rec_events NOT written ({len(_re_rows)} candidate row(s); "
                             f"DB offline / table missing — {_re_result.get('error')}).")
                        failures.append("rec_events")
            except Exception as e:
                _log(f"rec_events FAILED — {str(e)[:120]} — continuing.")
                failures.append(f"rec_events: {str(e)[:120]}")

    # 2. Sentiment snapshot: persist VADER + Finnhub readings for all held tickers
    # so Tier 3 sentiment-vs-price-move analysis has a growing daily series.
    _held_bundles = payload.get("held_data") or {}
    _snap_sentiment_rows: list = []
    if _held_bundles:
        _snap_sentiment_rows = []
        for _stk, _sb in _held_bundles.items():
            if not isinstance(_sb, dict):
                continue
            _finnhub_sent: dict = {}
            try:
                from stock_analyzer.news_sentiment import fetch_sentiment_for_tickers as _fsft
                _finnhub_sent = _fsft([_stk]).get(_stk, {})
            except Exception:
                pass
            # A bundle with zero headlines carries avg_sent=0.0 / s_score=50.0
            # -- a fabricated neutral, not a reading (170 such rows were found
            # 2026-10-14). sentiment_value_or_none withholds it as None, the
            # same rule recommendations_history already applies.
            _snap_sentiment_rows.append({
                "ticker":         _stk,
                "vader_compound": sentiment_value_or_none(_sb.get("avg_sent"), _sb),
                "vader_score":    sentiment_value_or_none(_sb.get("s_score"), _sb),
                "headline_count": len(_sb.get("headlines") or []),
                "bullish_pct":    _finnhub_sent.get("bullish_pct"),
                "bearish_pct":    _finnhub_sent.get("bearish_pct"),
                "buzz_score":     _finnhub_sent.get("buzz_score"),
                "company_score":  _finnhub_sent.get("company_score"),
                "vs_sector_pp":   _finnhub_sent.get("vs_sector_pp"),
                "source":         "cron",
            })
        # db.save_sentiment_snapshot() applies its OWN second filter
        # internally (db.py:1682-1684: drops any row where BOTH
        # vader_compound and bullish_pct are None) and returns False when
        # that empties the payload (db.py:1699-1700) -- indistinguishable
        # from a real DB failure by return value alone. Mirror that filter
        # HERE too (2026-09-21 review finding on this same fix), or a
        # low-news day combined with a Finnhub outage (every bundle present
        # but no usable reading) would over-alert a healthy DB as "failed".
        _snap_sentiment_writable = [
            r for r in _snap_sentiment_rows
            if r["vader_compound"] is not None or r["bullish_pct"] is not None
        ]
        if not _snap_sentiment_writable:
            # held_data existed but either every bundle was malformed
            # (non-dict) or none carried a usable sentiment reading --
            # legitimate nothing-to-write, not a DB failure. Must be
            # checked BEFORE calling save_sentiment_snapshot(), which
            # returns False for both "empty payload" and a real DB
            # failure, so this can't be told apart from the return value.
            _log("sentiment_snapshot skipped — no usable bundles/readings in held_data.")
        elif db.save_sentiment_snapshot(now_et.date(), _snap_sentiment_writable):
            _log(f"sentiment_snapshot written ({len(_snap_sentiment_writable)} tickers, date={today_str}).")
        else:
            _log("sentiment_snapshot NOT written (DB offline / table missing).")
            failures.append("sentiment_snapshot")
    else:
        _log("sentiment_snapshot skipped — no held_data in payload.")

    # 3. Daily regime persistence — one row/day, portfolio-independent, so a
    # future "regime changed since yesterday" annotation has a real day-over-day
    # series instead of only ever the current session's ephemeral cache.
    _regime_tag = None
    try:
        from stock_analyzer.macro_calendar import detect_macro_regime
        regime = detect_macro_regime(os.environ.get("FRED_API_KEY") or None)
        _regime_tag = regime.get("regime")
        if db.save_daily_regime(now_et.date(), regime):
            _log(f"daily_regime written (regime={regime.get('regime')}, date={today_str}).")
        else:
            _log("daily_regime NOT written (DB offline / table missing).")
            failures.append("daily_regime")
    except Exception as e:
        # detect_macro_regime() itself fails SOFT internally on missing/
        # unreachable provider data (falls back to _NEUTRAL_REGIME,
        # source="fallback") -- an exception reaching here means something
        # genuinely broke, not a routine "FRED was slow today", so this is
        # a real failure, same reasoning the maintenance lane's own comment
        # uses for its liveness-sweep exception handler.
        _log(f"daily_regime detection failed: {str(e)[:120]}")
        failures.append(f"daily_regime: {str(e)[:120]}")

    # 4. Reactive pullback email — once per qualifying down-day (row 2 dedup).
    pb = payload.get("pullback")
    sent = False
    _pb_unread = False
    if not pb:
        # IndexDayChangeSiblings: "clear" and "couldn't read" are different logs. An unread
        # check (SPY unreadable, a session missing, tonight's bar not there yet) is never
        # "no qualifying pullback"; the lane stays green (a blip must not red the lane).
        if "pullback_check" not in payload:             # an older payload shape
            _log("no qualifying pullback today.")
        else:
            _pb_chk = payload.get("pullback_check")
            if _pb_chk is None:
                _log("pullback check not run: this run priced no holdings; "
                     "no pullback email tonight.")
            elif isinstance(_pb_chk, dict) and _pb_chk.get("state") == "unread":
                _pb_cause = _pb_chk.get("cause")
                if not _pb_cause:
                    _pb_cause = "the S&P 500's last two closes couldn't be read"
                _log(f"pullback check not run: {_pb_cause}; no pullback email tonight.")
                _pb_unread = True
            else:
                _log("no qualifying pullback today.")
    else:
        _log(f"pullback: S&P {pb.get('index_pct')}% · book~{pb.get('book_implied_pct')}% "
             f"({pb.get('severity')}).")
        state = _dedup_state_or_log(_EOD_ROW, "pullback")
        if state.get("last_emailed_date") == today_str and not force:
            _log("pullback already emailed today — skip.")
        else:
            # R7 C2: keep the "~N%" book line but say what it was measured on when a
            # held name had no live close (the same facts `_partial_outage` uses).
            _pb_book = pullback_book.state(
                held=(list(_held_raw) if isinstance(_held_raw, (list, tuple)) else None),
                unpriced=_unpriced_no_px, saved_copy=_withheld,
                coverage_unverified=_held_coverage_unverified)
            if _pb_book["caveat"]:
                _pb_why = []
                if _pb_book["unverified"]:
                    _pb_why.append("prices couldn't be confirmed for every holding")
                if _pb_book["names"]:
                    _pb_why.append(f"{len(_pb_book['names'])} holding(s) had no live closing "
                                   f"price: {', '.join(_pb_book['names'][:8])}")
                if _pb_book["saved"]:
                    _pb_why.append("no confirmed close tonight (saved copy or price "
                                   "history behind): " + ", ".join(_pb_book["saved"][:8]))
                _log("pullback: book line caveated -- " + "; ".join(_pb_why) + ".")
            subject, html = render_pullback_email(
                pb, payload.get("built_at", today_str), book_state=_pb_book)
            sent = _send_email("pullback", subject, html)
            # Save dedup state ONLY on a real send — so a transient Resend failure
            # (key present, send errored) is retried by the later DST slot rather
            # than silently suppressed for the day (matches the premarket/buy-lane
            # contract above). Inert/no-key also won't save → harmless.
            if sent and db.save_alert_state(today_str, "pullback", _EOD_ROW):
                _log(f"state saved (row={_EOD_ROW}, date={today_str}).")
            elif not sent:
                _log("pullback email not sent (inert/failed) — state NOT saved so later slot can retry.")
                failures.append("pullback_email_not_delivered -- the pullback email was not "
                                "delivered (send failed, or no API key / address)")

    # 5. Predictive Modeling Shadow Layer (Phase 1, F-234) — LIVE vol forecast.
    # MEASUREMENT-ONLY: writes one quarantined model_predictions row per held
    # ticker + the portfolio aggregate. Feeds NO gate/recommendation/composite —
    # see docs/plans/predictive-modeling-shadow-layer.md. Reuses the SAME 6mo
    # bars this run's _build_context already fetched (payload["held_data"][t]
    # ["df"]["Close"]) — no new fetch. Skips (writes nothing) for any ticker
    # whose bars are too thin/unavailable, rather than logging a guessed
    # forecast from a known-offline bundle (design doc §1.6b, mockup state 3).
    # R6 C5: on a partial price outage no PORTFOLIO aggregate row is written (the
    # book is incomplete); a saved-copy name is skipped inside the writer.
    if _partial_outage:
        _log(f"vol_forecast_ewma: PORTFOLIO row skipped — partial price outage "
             f"(date={today_str}).")
    try:
        _pred_result = _write_live_vol_predictions(
            now_et, payload, _regime_tag, partial_outage=_partial_outage)
        _pred_n, _pred_saved, _pred_err = (
            _pred_result["candidates"], _pred_result["saved"], _pred_result["error"],
        )
        if _pred_err is not None:
            _log(f"model_predictions (live): WRITE FAILED after computing "
                 f"{_pred_n} candidate row(s) — {_pred_err}.")
            failures.append(f"model_predictions (live): {_pred_err}")
        elif _pred_n == 0:
            _log("model_predictions (live): 0 candidate row(s) this run "
                 "(no held tickers with sufficient bars) — nothing to write.")
        else:
            _log(f"model_predictions (live): {_pred_saved} row(s) written.")
    except Exception as e:
        _log(f"model_predictions (live) FAILED — {str(e)[:120]} — continuing.")
        failures.append(f"model_predictions (live): {str(e)[:120]}")

    # 6. Predictive Modeling Shadow Layer — maturation. Independent of step 5
    # (a PRIOR day's live/backfill prediction can mature today even if today's
    # live forecast above failed). A maturing ticker may no longer be held, so
    # this step fetches its own targeted price history rather than reusing
    # payload["held_data"] (which only covers CURRENTLY held tickers).
    try:
        _mat_result = _mature_vol_predictions(now_et)
        _mat_n, _mat_saved, _mat_err = (
            _mat_result["candidates"], _mat_result["saved"], _mat_result["error"],
        )
        if _mat_err is not None:
            _log(f"model_predictions (maturation): FAILED "
                 f"({_mat_n} candidate row(s) computed) — {_mat_err}.")
            failures.append(f"model_predictions (maturation): {_mat_err}")
        elif _mat_n == 0:
            _log("model_predictions (maturation): 0 candidate row(s) due this run "
                 "— nothing to mature.")
        else:
            _log(f"model_predictions (maturation): {_mat_saved} row(s) matured.")
    except Exception as e:
        _log(f"model_predictions (maturation) FAILED — {str(e)[:120]} — continuing.")
        failures.append(f"model_predictions (maturation): {str(e)[:120]}")

    # 7. Predictive Modeling Shadow Layer — Phase 2 (F-234) — LIVE earnings-move
    # prediction. MEASUREMENT-ONLY, same quarantine as steps 5/6: writes ONE
    # model_predictions row (model_name="earnings_move_v1") for a held ticker
    # once its scheduled print falls inside EARNINGS_MOVE_LEAD_DAYS, reusing
    # `_estimate_move`'s already-live heuristic as predicted_value and a
    # trailing-K median of this ledger's OWN past matured rows as
    # baseline_value. Independent of steps 5/6 (a different model_name, a
    # different table scope) — its own try/except so a failure here can
    # never break the vol path above or the buy-list email.
    try:
        _emp_result = _write_live_earnings_predictions(now_et, payload, _regime_tag)
        _emp_n, _emp_saved, _emp_err = (
            _emp_result["candidates"], _emp_result["saved"], _emp_result["error"],
        )
        if _emp_err is not None:
            _log(f"model_predictions (earnings, live): WRITE FAILED after computing "
                 f"{_emp_n} candidate row(s) — {_emp_err}.")
            failures.append(f"model_predictions (earnings, live): {_emp_err}")
        elif _emp_n == 0:
            _log("model_predictions (earnings, live): 0 candidate row(s) this run "
                 f"(skip_unknown_timing={_emp_result.get('skip_unknown_timing', 0)}, "
                 f"skip_survivorship={_emp_result.get('skip_survivorship', 0)}) — nothing to write.")
        else:
            _log(f"model_predictions (earnings, live): {_emp_saved} row(s) written "
                 f"(skip_unknown_timing={_emp_result.get('skip_unknown_timing', 0)}, "
                 f"skip_survivorship={_emp_result.get('skip_survivorship', 0)}).")
    except Exception as e:
        _log(f"model_predictions (earnings, live) FAILED — {str(e)[:120]} — continuing.")
        failures.append(f"model_predictions (earnings, live): {str(e)[:120]}")

    # 7b. Earnings rating-change flag shadow (finding #22, 2026-10-30).
    # MEASURE-ONLY: one row per held name inside the earnings window, flagged,
    # unflagged and unknown, so the flag can be judged before it may size a
    # trim. Missing table (DDL applied by hand) = a logged skip, not a failure.
    try:
        from stock_analyzer import revision_flag as _rf
        from stock_analyzer import trim_sizing as _rf_tsz
        _rf_pdf = payload.get("port_df")
        _rf_held = payload.get("held_data")
        # Sell-check-unread C5 (U-E): a row records the port_df price, so a saved-copy
        # name is left out (never recorded as today's reading).
        if _withheld and _rf_pdf is not None and "Ticker" in getattr(_rf_pdf, "columns", []):
            _rf_pdf = _rf_pdf[~_rf_pdf["Ticker"].astype(str).str.strip().str.upper().isin(_withheld)]
            if isinstance(_rf_held, dict):
                _rf_held = {k: v for k, v in _rf_held.items()
                            if str(k).strip().upper() not in _withheld}
        if (_rf_pdf is None or getattr(_rf_pdf, "empty", True)
                or not isinstance(_rf_held, dict) or not _rf_held):
            _log("revision shadow: no portfolio / held data — nothing to record.")
        else:
            _rf_ctx = db.load_earnings_context_batch([str(t).upper() for t in _rf_held])
            _rf_rows = _rf.build_shadow_rows(
                _rf_pdf, _rf_held, _rf_ctx, now_et.date(), now_et, "cron")
            _rf_res = db.save_earnings_revision_shadow(_rf_rows)
            if _rf_res.get("missing_table"):
                _log("revision shadow: table not created yet — skipped")
            else:
                _rf_inwin = sum(
                    1 for _t, _d in _rf_held.items()
                    if _rf_tsz.in_earnings_window(
                        _rf_tsz.days_to_earnings(
                            _d.get("earnings") if isinstance(_d, dict) else None,
                            now_et.date())))
                _log(f"revision shadow: in_window={_rf_inwin} built={len(_rf_rows)} "
                     f"saved={_rf_res.get('saved', 0)}/"
                     f"{_rf_res.get('attempted', 0)} row(s)"
                     + (f" — {_rf_res.get('error')}" if _rf_res.get("error") else ""))
                _rf_err_msg = _rf_res.get("error")
                if _rf_err_msg and not str(_rf_err_msg).startswith("compat"):
                    failures.append(f"revision shadow: {str(_rf_err_msg)[:120]}")
    except Exception as _rf_err:
        _log(f"revision shadow: FAILED — {str(_rf_err)[:120]} — continuing.")
        failures.append(f"revision shadow: {str(_rf_err)[:120]}")

    # 8. Predictive Modeling Shadow Layer — Phase 2 maturation. Independent of
    # step 7 (a PRIOR day's live prediction can mature today even if today's
    # live write above failed). Also runs the reschedule backstop: a frozen
    # event_date whose real next-earnings date has since moved gets its
    # pending row withdrawn rather than silently scored against a stale date.
    try:
        _emm_result = _mature_earnings_predictions(now_et)
        _emm_n, _emm_saved, _emm_wd, _emm_err = (
            _emm_result["candidates"], _emm_result["matured"],
            _emm_result["withdrawn"], _emm_result["error"],
        )
        if _emm_err is not None:
            _log(f"model_predictions (earnings, maturation): FAILED "
                 f"({_emm_n} candidate row(s) computed) — {_emm_err}.")
            failures.append(f"model_predictions (earnings, maturation): {_emm_err}")
        elif _emm_n == 0 and _emm_wd == 0:
            _log("model_predictions (earnings, maturation): 0 candidate row(s) due "
                 "this run — nothing to mature or withdraw.")
        else:
            _log(f"model_predictions (earnings, maturation): {_emm_saved} row(s) "
                 f"matured, {_emm_wd} withdrawn (reschedule).")
    except Exception as e:
        _log(f"model_predictions (earnings, maturation) FAILED — {str(e)[:120]} — continuing.")
        failures.append(f"model_predictions (earnings, maturation): {str(e)[:120]}")

    if failures:
        # Surfaced two ways, deliberately, mirroring `_run_maintenance`'s own
        # established convention: the email is the immediate dead-man's-
        # switch, and _LAST_LANE_FAILURE_DETAIL is what makes the heartbeat
        # read "failed" on 🩺 System Trust instead of a false "ok" -- closing
        # the 2026-09-21 app-review's Defect #2 (this lane previously
        # returned 0 unconditionally regardless of how many of the writes
        # above actually failed). `global` already declared at the top of
        # this function.
        _LAST_LANE_FAILURE_DETAIL = "; ".join(failures)
        if _notify_failure("eod", _LAST_LANE_FAILURE_DETAIL):
            _commit_repair_fingerprint(_repair_pending, now_et)

    _log(f"eod done · snapshot={bool(rows)} · sentiment={bool(_snap_sentiment_rows)} · pullback_sent={sent}"
         + (" · pullback=unread" if _pb_unread else "")
         + (f" · FAILURES={len(failures)}" if failures else ""))
    return 1 if failures else 0


def _write_live_vol_predictions(now_et, payload: dict, regime_tag: str | None,
                                *, partial_outage: bool = False) -> dict:
    """Compute + persist one 'live' model_predictions row per held ticker +
    the portfolio aggregate, from the bars already fetched by this EOD run's
    _build_context (payload['held_data'][t]['df']) — NO new fetch.

    Returns {"candidates": int, "saved": int, "error": str | None} —
    NOT a bare count — so the caller can distinguish a genuine no-op
    (nothing held, or every held ticker's bars too thin for a forecast:
    candidates == 0, error is None) from a real write failure (candidates
    were computed but db.save_model_predictions_batch returned falsy:
    candidates > 0, saved == 0, error set). A bare int made these two cases
    log identically as "0 row(s) written", silently hiding a failed write
    behind a legitimate no-op. Never raises; the caller already wraps this
    call in its own try/except for defense in depth.

    R6 C5: a saved-copy name (`payload["eod_withheld"]`, read only when it is a list)
    gets no per-ticker row and does not enter the portfolio aggregate, and
    `partial_outage=True` (the EOD's `_partial_outage`) writes no PORTFOLIO row at
    all: the aggregate is built from an incomplete book. The caller logs that skip."""
    import pandas as pd

    from stock_analyzer.constants import VOL_FORECAST_EWMA_LAMBDA, VOL_FORECAST_HORIZON_DAYS
    from stock_analyzer.vol_forecast import forecast_vol_ewma, realized_vol

    held_data = payload.get("held_data", {})
    if not held_data:
        return {"candidates": 0, "saved": 0, "error": None}

    # Normalized to the ET *date* at midnight, NOT now_et.isoformat() (wall-
    # clock time) — the EOD lane is demonstrably re-entrant within a day (any
    # post-close slot, or a `force` re-run; the daily_snapshot step a few
    # lines above this one upserts keyed by date for exactly this reason). A
    # wall-clock made_at would defeat the (model_name, model_version, scope,
    # ticker, made_at) upsert key on a same-day re-run, INSERTING a second,
    # 0-day-stride duplicate row per ticker instead of upserting the same
    # one — inflating n_matured with fully-redundant observations.
    made_at = datetime.combine(now_et.date(), datetime.min.time(), tzinfo=now_et.tzinfo).isoformat()
    rows: list[dict] = []
    returns_by_ticker: dict[str, "pd.Series"] = {}
    _wh_raw = payload.get("eod_withheld")
    _withheld_vol = ({str(w).strip().upper() for w in _wh_raw}
                     if isinstance(_wh_raw, list) else set())

    for t, bundle in held_data.items():
        if not isinstance(bundle, dict):
            continue
        if str(t).strip().upper() in _withheld_vol:
            continue        # saved-copy price: never recorded as today's reading
        df = bundle.get("df")
        if df is None or getattr(df, "empty", True) or "Close" not in df.columns:
            continue
        closes = df["Close"].dropna()
        rets = closes.pct_change(fill_method=None).dropna()
        if rets.empty:
            continue
        returns_by_ticker[t] = rets
        forecast = forecast_vol_ewma(rets, lam=VOL_FORECAST_EWMA_LAMBDA)
        baseline = realized_vol(rets.tail(VOL_FORECAST_HORIZON_DAYS))
        if forecast is None or baseline is None:
            continue
        rows.append({
            "model_name":      "vol_forecast_ewma",
            "model_version":   "v1",
            "scope":           "ticker",
            "ticker":          t,
            "made_at":         made_at,
            "horizon_days":    VOL_FORECAST_HORIZON_DAYS,
            "target_metric":   "realized_vol_20d_annualized",
            "predicted_value": forecast,
            "baseline_value":  baseline,
            "regime_at_make":  regime_tag,
            "source":          "live",
        })

    # Portfolio aggregate — a weighted return series built from the SAME bars
    # above, weights from this run's own snapshot_rows (shares x close_price at
    # this EOD's build), never a re-fetch or a re-derivation of holdings.
    snapshot_rows = payload.get("snapshot_rows", [])
    market_values: dict[str, float] = {}
    for r in snapshot_rows:
        t = str(r.get("ticker") or "").upper()
        mv = (r.get("shares") or 0) * (r.get("close_price") or 0)
        if t and mv and mv > 0:
            market_values[t] = mv
    total_mv = sum(market_values.values())
    usable = [t for t in market_values if t in returns_by_ticker]
    if total_mv > 0 and usable and not partial_outage:
        aligned = pd.DataFrame({t: returns_by_ticker[t] for t in usable}).dropna()
        if not aligned.empty:
            weights = pd.Series({t: market_values[t] for t in aligned.columns}, dtype=float)
            weights = weights / weights.sum()
            port_rets = (aligned * weights).sum(axis=1)
            p_forecast = forecast_vol_ewma(port_rets, lam=VOL_FORECAST_EWMA_LAMBDA)
            p_baseline = realized_vol(port_rets.tail(VOL_FORECAST_HORIZON_DAYS))
            if p_forecast is not None and p_baseline is not None:
                rows.append({
                    "model_name":      "vol_forecast_ewma",
                    "model_version":   "v1",
                    "scope":           "portfolio",
                    "ticker":          "PORTFOLIO",
                    "made_at":         made_at,
                    "horizon_days":    VOL_FORECAST_HORIZON_DAYS,
                    "target_metric":   "realized_vol_20d_annualized",
                    "predicted_value": p_forecast,
                    "baseline_value":  p_baseline,
                    "regime_at_make":  regime_tag,
                    "source":          "live",
                })

    if not rows:
        return {"candidates": 0, "saved": 0, "error": None}
    if db.save_model_predictions_batch(rows):
        return {"candidates": len(rows), "saved": len(rows), "error": None}
    return {
        "candidates": len(rows), "saved": 0,
        "error": "db.save_model_predictions_batch returned False "
                 "(readonly, missing table, or query error — see warnings log)",
    }


def _trading_days_elapsed(start_date, end_date) -> int:
    """Count ET trading sessions strictly AFTER `start_date` up to and
    including `end_date` — used to decide whether a model_predictions row's
    `horizon_days` (trading days) has fully elapsed. A simple day-by-day walk
    is deliberate here (never a large range in practice — this table gains
    one row per held ticker + portfolio per day, so a pending row is at most
    ~horizon_days+few trading days old before this catches it)."""
    n = 0
    d = start_date
    while d < end_date:
        d = d + timedelta(days=1)
        if is_trading_day(d):
            n += 1
    return n


def _mature_vol_predictions(now_et) -> dict:
    """Find `model_predictions` rows whose horizon has fully elapsed
    (trading-day aware) and write their realized outcome. Fetches a fresh,
    targeted price history per maturing ticker — deliberately NOT this run's
    held-tickers bar context, since a maturing prediction's ticker may no
    longer be held. PORTFOLIO-scope rows are left unmatured for now (this
    cron does not reconstruct historical portfolio weights; same scoping
    limit as the backfill script — design doc §1.6b).

    Returns {"candidates": int, "saved": int, "error": str | None} —
    NOT a bare count — mirroring _write_live_vol_predictions: a genuine
    no-op (nothing pending, or nothing yet due/realizable: candidates == 0,
    error is None) is distinguished from a real write failure (updates were
    computed but db.mature_model_predictions_batch returned falsy:
    candidates > 0, saved == 0, error set) AND from a READ failure
    (load_unmatured_model_predictions returned None — db unreachable, no
    credentials, or a query error). The read-failure case used to collapse
    into the same {"candidates": 0, "error": None} shape as "genuinely
    nothing pending", so an outage during maturation logged identically to
    a quiet day with nothing due — the read side of the same offline-
    sentinel-collapse class the write side was already guarded against.
    Never raises; the caller wraps this call in its own try/except for
    defense in depth."""
    import pandas as pd

    from stock_analyzer import data as _data
    from stock_analyzer.vol_forecast import realized_vol

    pending = db.load_unmatured_model_predictions(model_name="vol_forecast_ewma")
    if pending is None:
        return {
            "candidates": 0, "saved": 0,
            "error": "load_unmatured_model_predictions returned None "
                     "(db unreachable, no credentials, or query error — see warnings log)",
        }
    if pending.empty:
        return {"candidates": 0, "saved": 0, "error": None}

    today = now_et.date()
    updates: list[dict] = []

    for _, row in pending.iterrows():
        ticker = str(row.get("ticker") or "").upper()
        if row.get("scope") == "portfolio" or ticker == "PORTFOLIO":
            continue
        try:
            made_at_raw = str(row.get("made_at"))
            made_date = datetime.fromisoformat(made_at_raw.replace("Z", "+00:00")).date()
        except Exception:
            continue
        horizon = row.get("horizon_days")
        if horizon is None:
            continue
        try:
            horizon_int = int(horizon)
        except (TypeError, ValueError):
            continue
        if _trading_days_elapsed(made_date, today) < horizon_int:
            continue  # not due yet

        try:
            hist = _data.fetch_price_history(ticker, period="3mo")
            if hist is None or hist.empty or "Close" not in hist.columns:
                continue
            closes = hist["Close"].dropna()
            # pct_change() on the FULL series first, then filter to the
            # forward window — filtering closes to (made_date, today] before
            # computing pct_change would drop the made_date -> made_date+1
            # return (no predecessor left inside the filtered slice), silently
            # scoring one fewer trading day than the stated horizon. Mirrors
            # the same full-series-then-slice order _write_live_vol_predictions
            # already uses for its baseline.
            rets_full = closes.pct_change(fill_method=None).dropna()
            idx_dates = pd.to_datetime(rets_full.index).date
            # Cap the upper edge to exactly `horizon_int` forward returns —
            # NOT to `today`. If a cron slot gets skipped (this project has
            # a documented multi-week cron-outage precedent), maturation
            # runs late and an uncapped (made_date, today] window would
            # silently score realized vol over MORE than the stated horizon,
            # making late-matured live rows non-comparable to the backfill
            # script's always-exactly-`horizon`-day rows. `rets_full` is
            # chronological-ascending, so `.head(horizon_int)` on the
            # forward-filtered slice = the earliest `horizon_int` returns
            # after made_date — identical to the old behaviour when
            # maturation runs on time, protective only when it's late.
            forward = rets_full[idx_dates > made_date].head(horizon_int)
            if len(forward) < horizon_int:
                continue  # window not fully realized yet (or fetch too short) — retry later
            realized = realized_vol(forward)
        except Exception:
            realized = None
        if realized is None:
            continue

        predicted = row.get("predicted_value")
        baseline = row.get("baseline_value")
        abs_error = abs(float(predicted) - realized) if predicted is not None else None
        baseline_abs_error = abs(float(baseline) - realized) if baseline is not None else None
        updates.append({
            "id":                 row.get("id"),
            "realized_value":     realized,
            "scored_at":          now_et.isoformat(),
            "abs_error":          abs_error,
            "baseline_abs_error": baseline_abs_error,
        })

    if not updates:
        return {"candidates": 0, "saved": 0, "error": None}
    if db.mature_model_predictions_batch(updates):
        return {"candidates": len(updates), "saved": len(updates), "error": None}
    return {
        "candidates": len(updates), "saved": 0,
        "error": "db.mature_model_predictions_batch returned False "
                 "(readonly, missing table, or query error — see warnings log)",
    }


def _parse_features_snapshot(raw) -> dict:
    """`features_snapshot` arrives from Supabase as either a dict (already
    JSON-decoded by supabase-py) or a raw JSON string, depending on client
    version/config — parse defensively either way. Never raises; a
    malformed/unrecognized value degrades to `{}` rather than blowing up
    the earnings-move write/maturation loops."""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw:
        try:
            import json
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return {}


def _write_live_earnings_predictions(now_et, payload: dict, regime_tag: str | None) -> dict:
    """Compute + persist one 'live' `model_predictions` row (model_name=
    'earnings_move_v1') per held ticker whose scheduled earnings print falls
    inside `EARNINGS_MOVE_LEAD_DAYS`, reusing `earnings_advisor._estimate_move`
    (already live on the Earnings Playbook) as `predicted_value` and a
    trailing-`EARNINGS_MOVE_BASELINE_K` median of this ledger's OWN past
    matured rows for the same ticker as `baseline_value`.

    Returns {"candidates": int, "saved": int, "error": str | None,
    "skip_unknown_timing": int, "skip_survivorship": int} — the base
    {"candidates","saved","error"} shape other tests key on, extended with
    two observability counters (not yet rendered anywhere, but never
    silently lost). Never raises; the caller already wraps this call in its
    own try/except for defense in depth."""
    from datetime import date as _date

    from stock_analyzer.constants import (
        EARNINGS_MOVE_BASELINE_K, EARNINGS_MOVE_LEAD_DAYS, EARNINGS_MOVE_TARGET_METRIC,
    )
    from stock_analyzer import earnings_move_forecast as _emf
    from stock_analyzer.earnings_advisor import _estimate_move
    from stock_analyzer.portfolio import resolve_sector

    held_data = payload.get("held_data", {})
    base_result = {"candidates": 0, "saved": 0, "error": None,
                   "skip_unknown_timing": 0, "skip_survivorship": 0}
    if not held_data:
        return base_result

    today = now_et.date()
    made_at = datetime.combine(now_et.date(), datetime.min.time(), tzinfo=now_et.tzinfo).isoformat()

    # ONE read for the existence/reschedule check across ALL held tickers —
    # not per ticker.
    pending = db.load_unmatured_model_predictions(model_name="earnings_move_v1")
    if pending is None:
        return {
            **base_result,
            "error": "load_unmatured_model_predictions returned None "
                     "(db unreachable, no credentials, or query error — see warnings log)",
        }
    pending_by_ticker: dict[str, dict] = {}
    if not pending.empty:
        for _, prow in pending.iterrows():
            ptk = str(prow.get("ticker") or "").upper()
            if not ptk:
                continue
            snap = _parse_features_snapshot(prow.get("features_snapshot"))
            frozen_event_date = snap.get("event_date")
            # Only a still-upcoming frozen event counts for dedup — a stale
            # pending row whose event already passed is a maturation-lane
            # concern, not a reason to block a genuinely new event here.
            if frozen_event_date and str(frozen_event_date) > today.isoformat():
                pending_by_ticker[ptk] = {
                    "id": prow.get("id"), "event_date": str(frozen_event_date),
                }

    # ONE read of this ledger's OWN past matured rows, for the trailing-K
    # baseline — also across ALL held tickers, not per ticker. A wide
    # days_back keeps this valid even after a couple of years of live-only
    # accrual (quarterly cadence, so K=6 needs ~1.5+ years at steady state).
    matured = db.load_model_predictions(model_name="earnings_move_v1", days_back=3650)
    if matured is None:
        return {
            **base_result,
            "error": "load_model_predictions returned None "
                     "(db unreachable, no credentials, or query error — see warnings log)",
        }
    matured_by_ticker: dict[str, list] = {}
    if not matured.empty and "realized_value" in matured.columns:
        m = matured[matured["realized_value"].notna()].copy()
        if not m.empty and "made_at" in m.columns:
            m = m.sort_values("made_at")
        for _, mrow in m.iterrows():
            mtk = str(mrow.get("ticker") or "").upper()
            rv = mrow.get("realized_value")
            if not mtk or rv is None:
                continue
            try:
                matured_by_ticker.setdefault(mtk, []).append(float(rv))
            except (TypeError, ValueError):
                continue

    rows: list[dict] = []
    skip_unknown_timing = 0
    skip_survivorship = 0

    for raw_t, bundle in held_data.items():
        t = str(raw_t).upper()
        if not isinstance(bundle, dict):
            continue

        try:
            event_date, when = _emf.resolve_upcoming_earnings(t, today, EARNINGS_MOVE_LEAD_DAYS)
        except Exception:
            continue
        if event_date is None:
            continue

        try:
            event_d = _date.fromisoformat(event_date)
        except Exception:
            continue
        days_until = _trading_days_elapsed(today, event_d)

        existing = pending_by_ticker.get(t)
        if existing is not None:
            if existing["event_date"] == event_date:
                continue  # same event already has a pending row -- no duplicate write
            # Rescheduled: withdraw the stale pending row, then fall through
            # to (re-)evaluate write-eligibility for the fresh date.
            db.withdraw_unmatured_model_prediction(existing["id"])

        if not _emf.is_write_eligible(days_until, EARNINGS_MOVE_LEAD_DAYS):
            continue

        if when not in ("bmo", "amc"):
            skip_unknown_timing += 1
            continue

        past_moves = matured_by_ticker.get(t, [])
        baseline = _emf.baseline_from_history(past_moves, EARNINGS_MOVE_BASELINE_K)
        if baseline is None:
            skip_survivorship += 1
            continue

        rm = bundle.get("risk_metrics")
        if rm is None:
            rm = {}
        sector = resolve_sector(t, bundle.get("sector"))
        try:
            predicted = _estimate_move(rm, sector)
        except Exception:
            continue

        baseline_moves_used = past_moves[-EARNINGS_MOVE_BASELINE_K:]
        rows.append({
            "model_name":      "earnings_move_v1",
            "model_version":   "v1",
            "scope":           "ticker",
            "ticker":          t,
            "made_at":         made_at,
            "horizon_days":    days_until,
            "target_metric":   EARNINGS_MOVE_TARGET_METRIC,
            "predicted_value": predicted,
            "baseline_value":  baseline,
            "regime_at_make":  regime_tag,
            "features_snapshot": {
                "event_date": event_date, "bmo_amc": when,
                "days_until_at_make": days_until,
                "baseline_moves": baseline_moves_used,
            },
            "source": "live",
        })

    if not rows:
        return {"candidates": 0, "saved": 0, "error": None,
                "skip_unknown_timing": skip_unknown_timing,
                "skip_survivorship": skip_survivorship}
    if db.save_model_predictions_batch(rows):
        return {"candidates": len(rows), "saved": len(rows), "error": None,
                "skip_unknown_timing": skip_unknown_timing,
                "skip_survivorship": skip_survivorship}
    return {
        "candidates": len(rows), "saved": 0,
        "error": "db.save_model_predictions_batch returned False "
                 "(readonly, missing table, or query error — see warnings log)",
        "skip_unknown_timing": skip_unknown_timing,
        "skip_survivorship": skip_survivorship,
    }


def _mature_earnings_predictions(now_et) -> dict:
    """Find `earnings_move_v1` `model_predictions` rows that are due to
    mature (their frozen `event_date` is at least 1 trading day in the
    past) and write their realized outcome. Also runs the reschedule
    backstop: a fresh `resolve_upcoming_earnings` lookup that finds a next
    print materially sooner than the frozen date means that date was a
    postponement, not a real print — the row is withdrawn, never matured
    against the wrong date.

    Returns {"candidates": int, "matured": int, "withdrawn": int, "error":
    str | None} — mirrors `_mature_vol_predictions`'s shape (a read
    failure is distinguished from genuinely nothing pending). Never
    raises; the caller wraps this call in its own try/except for defense
    in depth."""
    from stock_analyzer import data as _data
    from stock_analyzer import earnings_move_forecast as _emf
    from stock_analyzer.constants import EARNINGS_MOVE_MIN_NEXT_GAP_DAYS

    pending = db.load_unmatured_model_predictions(model_name="earnings_move_v1")
    if pending is None:
        return {
            "candidates": 0, "matured": 0, "withdrawn": 0,
            "error": "load_unmatured_model_predictions returned None "
                     "(db unreachable, no credentials, or query error — see warnings log)",
        }
    if pending.empty:
        return {"candidates": 0, "matured": 0, "withdrawn": 0, "error": None}

    today = now_et.date()
    updates: list[dict] = []
    withdrawn = 0

    for _, row in pending.iterrows():
        ticker = str(row.get("ticker") or "").upper()
        if not ticker or ticker == "PORTFOLIO":
            continue

        snap = _parse_features_snapshot(row.get("features_snapshot"))
        frozen_event_date = snap.get("event_date")
        frozen_when = str(snap.get("bmo_amc") or "")
        if not frozen_event_date:
            continue  # malformed row -- nothing safe to do with it

        try:
            event_d = datetime.strptime(str(frozen_event_date)[:10], "%Y-%m-%d").date()
        except Exception:
            continue
        if _trading_days_elapsed(event_d, today) < 1:
            # Not yet due to mature -- the print is still upcoming (or today).
            # The reschedule backstop below MUST NOT run yet: for a
            # still-upcoming row, a fresh resolve_upcoming_earnings() lookup
            # legitimately returns THIS SAME frozen date (gap_days == 0),
            # which is_reschedule would misread as "rescheduled" and withdraw
            # -- destroying the row before it ever has a chance to mature.
            # Confirmed live via direct reproduction (Opus review, 2026-09-07):
            # every pending row was withdrawn the same run it was written,
            # every day, keeping the ledger permanently empty. Only once the
            # print date is in the past can a fresh lookup no longer return
            # the frozen date itself, so the reschedule check is safe only
            # here, after this gate.
            continue

        try:
            fresh_next, _fresh_when = _emf.resolve_upcoming_earnings(
                ticker, today, _EARNINGS_MOVE_RESCHEDULE_LOOKOUT_DAYS)
        except Exception:
            fresh_next = None

        if _emf.is_reschedule(str(frozen_event_date), fresh_next, EARNINGS_MOVE_MIN_NEXT_GAP_DAYS):
            row_id = row.get("id")
            if row_id is not None and db.withdraw_unmatured_model_prediction(row_id):
                withdrawn += 1
            continue  # never mature a rescheduled row

        try:
            hist = _data.fetch_price_history(ticker, period="3mo")
        except Exception:
            hist = None
        try:
            realized = _emf.realized_move(hist, str(frozen_event_date)[:10], frozen_when)
        except Exception:
            realized = None
        if realized is None:
            continue  # post-print bar not yet available, or bad timing -- retry later

        predicted = row.get("predicted_value")
        baseline = row.get("baseline_value")
        abs_error = abs(float(predicted) - realized) if predicted is not None else None
        baseline_abs_error = abs(float(baseline) - realized) if baseline is not None else None
        updates.append({
            "id":                 row.get("id"),
            "realized_value":     realized,
            "scored_at":          now_et.isoformat(),
            "abs_error":          abs_error,
            "baseline_abs_error": baseline_abs_error,
        })

    if not updates:
        return {"candidates": 0, "matured": 0, "withdrawn": withdrawn, "error": None}
    if db.mature_model_predictions_batch(updates):
        return {"candidates": len(updates), "matured": len(updates),
                "withdrawn": withdrawn, "error": None}
    return {
        "candidates": len(updates), "matured": 0, "withdrawn": withdrawn,
        "error": "db.mature_model_predictions_batch returned False "
                 "(readonly, missing table, or query error — see warnings log)",
    }


def _wash_notes_for_email(tickers, now_et) -> "dict[str, str] | None":
    """{TICKER: wash-sale note} for the names an email is about to recommend (entry-holds
    A2-3). Awareness only, so it can never fail a lane: an unreadable journal, or any
    exception, gives None (the email goes out without the notes) and one log line.
    Also None when no name has a note, so the caller forwards `wash_notes` only when
    there is something to say (a note-free run renders byte-identically). The buy is
    dated by `wash_sale_note.effective_buy_date` (the next session when run on a
    non-trading day); the note is never masked in an email."""
    names = [t for t in dict.fromkeys(str(x or "").strip().upper() for x in (tickers or [])) if t]
    if not names:
        return None
    try:
        trades = db.load_trades_or_none()
        if trades is None:
            _log("wash-sale note: the trade journal could not be read — emailing without wash notes.")
            return None
        return wash_sale_note.notes_for_tickers(
            trades, names, wash_sale_note.effective_buy_date(now_et)) or None
    except Exception as _wn_err:
        _log(f"wash-sale note: FAILED — {str(_wn_err)[:120]} — emailing without wash notes.")
        return None


def _resolve_exit_alerts_for_email(today_str: str) -> tuple[list[dict], bool]:
    """Fetch today's EXIT/TRIM signals for the morning-action email.

    Returns (exit_alerts, check_failed). `check_failed=True` means the
    exit_signals read itself failed (no DB credentials, or a raised
    exception) — distinct from a genuine zero-row day. Uses
    `db.load_exit_signals_or_none()`, NOT `db.load_exit_signals()`: the
    latter's own docstring says its except branch "returns the same empty
    DataFrame either way" on failure or on a genuine zero-row result, which
    is exactly the fabricated-all-clear this helper exists to avoid (2026-09-24
    app review, Top-5 #1 / A1) — the caller must be able to disclose "could
    not check" rather than silently rendering as if the check succeeded and
    found nothing, on the one email that also tells the user to deploy new
    capital.
    """
    try:
        signals_df = db.load_exit_signals_or_none(days_back=1)
        if signals_df is None:
            return [], True
        if (signals_df.empty
                or "signal_date" not in signals_df.columns
                or "signal_type" not in signals_df.columns):
            return [], False
        _today_rows = signals_df[
            (signals_df["signal_date"].astype(str) == today_str) &
            (signals_df["signal_type"].isin(["EXIT", "TRIM"]))
        ]
    except Exception:
        return [], True
    # A scrubbed (saved-copy) row's NULL price fields read back as NaN once another row
    # in the frame holds a number (pandas); the email box tests `is not None`, so NaN must
    # become None here (R6 C1) or the box prints "nan% P&L".
    return _today_rows.astype(object).where(_today_rows.notna(), None).to_dict("records"), False


def _daily_action_fingerprint(
    top_pick: "dict | None", exit_alerts: list[dict], exit_check_unavailable: bool = False,
    new_ready: "list[str] | None" = None,
) -> str:
    """Stable hash of the morning email (1c: pick and/or Watchlist): top ticker+score +
    any EXIT/TRIM set (+ the newly Ready Watchlist names). Re-fires when the top pick
    changes, exit signals change or a NEW Watchlist name appears; silent when only
    secondary picks shuffle or the Still Ready names change. Also re-fires when the
    exit-check STATE changes (clean <-> failed) — a day where the check starts failing (or
    recovers) is itself a legitimate re-fire condition, not something dedup should mask
    against yesterday's fingerprint (2026-09-24 app review, A1). The key lives in
    `morning_email.fingerprint`; a pick-only key is byte-identical to the pre-1c hash."""
    return morning_email.fingerprint(
        top_pick, exit_alerts, exit_check_unavailable,
        [] if new_ready is None else new_ready)


def _run_scan(now_et, force: bool) -> int:
    """Mid-morning headless run (~9:45 ET): (1) sector scan → persist to
    scanner_cache so the Home buy-candidate / Grow-Today lists populate on a COLD
    load without the user running the ~20s scanner; (2) email the high-conviction
    "New Positions to Initiate" (Go — composite confirms) so the user can act from
    mobile; (3) the same email also carries any watchlist ticker newly clearing
    ENTER_NOW (BuyWindowSplit 1c, one morning email: it used to be a second,
    separate "Watchlist Ready to Enter" email), a "Still Ready" names line, and
    the exits box -- sent when there is a top pick OR a newly Ready Watchlist
    name, never for Still Ready names alone. Post-open gated (today's price
    action must be real). Persist is inert until the scanner_cache table
    exists; the email is inert without RESEND_API_KEY. Exits non-zero when
    Supabase is unreadable (see _handle_db_unavailable) or when one of its
    writes fails (D-M2)."""
    # 2026-10-11 audit D-M2: same failure contract as `_run_eod` -- a write
    # that SHOULD have succeeded and didn't flips the return code and the
    # heartbeat, instead of being log-only. Collected and reported at the
    # end so the morning email below still goes out first.
    global _LAST_LANE_FAILURE_DETAIL
    _LAST_LANE_FAILURE_DETAIL = None
    failures: list[str] = []
    today_str = now_et.date().isoformat()
    if not force:
        if not is_trading_day(now_et.date()):
            _log("scan: not an ET trading day — skip.")
            return 0
        # Post-open only — scanning pre-open scores on a stale/forming bar and the
        # buy list must reflect today's action. (DST: the earlier UTC slot lands
        # pre-open in winter and is skipped here; the later slot runs post-open.)
        if now_et.hour < 9 or (now_et.hour == 9 and now_et.minute < 30):
            _log(f"scan: too early (ET {now_et.strftime('%H:%M')} — pre-open) — wait for post-open slot.")
            return 0
    from stock_analyzer.scanner import scan_sectors
    from stock_analyzer.reference_data import resolve_universe_or_none

    # App Settings (docs/plans/app-settings.md Commit 2) — the scan universe
    # now reads ONLY through the DB-backed resolver, never SECTOR_UNIVERSE
    # directly. Unavailable routes through the SAME _handle_db_unavailable
    # mechanism F-239 already uses for every other DB outage in this lane —
    # not a second, bespoke path — so the owner gets one consistent "what
    # didn't run and why" email regardless of which read failed.
    _su_payload, _su_as_of, _su_err = resolve_universe_or_none("sector_universe")
    if _su_err:
        return _handle_db_unavailable("scan", now_et, f"sector_universe: {_su_err}")
    try:
        results_df = scan_sectors(
            list(_su_payload.keys()), period="6mo", universe=_su_payload,
        )
    except Exception as e:
        # A blind run, not a quiet one (owner decision 2026-10-12, D-M2 review
        # NB-8): no buy list, no watchlist check, no cold-load cache today.
        _log(f"scan: scan_sectors error — {str(e)[:120]}")
        _LAST_LANE_FAILURE_DETAIL = f"scan_blind: scan_sectors raised {str(e)[:160]}"
        _notify_failure("scan", _LAST_LANE_FAILURE_DETAIL)
        return 1
    n = 0 if results_df is None or results_df.empty else len(results_df)
    if n == 0:
        _log("scan: no results (provider miss from datacenter IP?) — nothing persisted.")
        _LAST_LANE_FAILURE_DETAIL = ("scan_blind: the sector scan returned no results "
                                     "(price provider miss?) -- no buy list or watchlist check today")
        _notify_failure("scan", _LAST_LANE_FAILURE_DETAIL)
        return 1
    if db.save_scanner_cache(results_df, now_et.date(), source="cron"):
        _log(f"scan: persisted {n} results (date={today_str}).")
    else:
        _log(f"scan: NOT persisted ({n} results; DB offline / table missing / read-only).")
        failures.append("scanner_cache")

    # ── The morning email — top scan pick + Watchlist names (1c) ────────────────
    sent = False
    _wl_in_email = 0   # Watchlist cards the email actually carried (0 when it fell back to the pick alone)
    # Built once and shared with compute_watchlist_entries below (perf fix,
    # 2026-09-28): both independently reloaded the whole held-ticker book
    # (bundles + SPY/VIX/risk-free-rate) via their own _build_context() call
    # for the SAME `today`, serially, with no threading in this lane —
    # doubling the scan lane's external-API cost and duration for identical
    # inputs. Each function still builds its own ctx when called without one
    # (e.g. the separate `intraday` lane), so this is additive, not a behavior
    # change to either function's contract.
    _scan_ctx = _build_context(now_et.date())
    # B2-lite C2: which sector-scan names weren't ranked (scan_coverage decides; held names
    # left out). A mostly-unread scan reds the lane; a smaller partial read is logged and named
    # in the email. Never aborts the lane or blocks the email.
    try:
        _reach = cron_reach_lines.scan_reach(
            results_df, universe_all=cron_reach_lines.universe_tickers(_su_payload),
            held=(_scan_ctx.get("held_tickers") if isinstance(_scan_ctx, dict) else None))
        if _reach["outage"]:   # before the logs: a log failure must never drop an outage
            failures.append(_reach["failure_detail"])
        _log(_reach["log_line"])
        _log(cron_reach_lines.LEADING_LIFT_LOG)
    except Exception as _reach_err:
        _log(f"scan reach: FAILED — {str(_reach_err)[:120]}")
        _reach = None
    payload = compute_morning_picks(today=now_et.date(), scanner_results=results_df, ctx=_scan_ctx)
    # A DB outage returns an empty picks list — the tone-gate explainer below would
    # attribute that to market conditions, which is confidently wrong under an outage.
    # Checked before the error-log loop so no misleading engine notes print either.
    if payload.get("reason") == "db_unavailable":
        _rc = _handle_db_unavailable(
            "scan", now_et,
            "; ".join(payload.get("errors", [])) or "holdings unreadable")
        if failures:   # keep an earlier write failure visible (D-M2 review NB-2)
            _LAST_LANE_FAILURE_DETAIL = (f"{_LAST_LANE_FAILURE_DETAIL}; also: "
                                         f"{'; '.join(failures)}")[:300]
        return _rc
    for e in payload.get("errors", []):
        _log(f"engine note: {e}")
    # U7 C4: which net capital the sizes below were built from (journal, or
    # Robinhood's positions when they said less).
    _log(payload.get("net_capital_check") or "net capital source=n/a frame=not computed")
    _held_check_log(payload, "scan")   # WatchlistHeldSetIgnoresBroker B-f: log only
    _log_beta_unread(payload, "picks")   # CronBetaUnreadAppReads step 1: log only
    picks = payload.get("picks", [])

    # High-conviction = the green "✅ Go — Composite Confirms" set. Key on the SAME
    # field the Home badge reads — the reconciliation engine's verdict
    # (xref.verdict_reconciled.verdict == "go", signal_reconciliation.py) — so the
    # email can't silently drift from the badge if either detector changes.
    # Composite must be present. Excludes unverified / movers-only / conflicted noise.
    hi = [p for p in picks
          if ((p.get("xref") or {}).get("verdict_reconciled") or {}).get("verdict") == "go"
          and p.get("composite_score") is not None]
    _log(f"morning picks: {len(picks)} new pick(s), {len(hi)} high-conviction (Go): "
         + (", ".join(str(p.get("ticker")) for p in hi) or "(none)"))
    _log_price_lines(_grow_price_line(payload, "scan"))   # XcheckGrowTodaySize C2: log only
    # Sort so a STOCK pick always leads, never an ETF one -- see
    # _morning_pick_sort_key's own docstring for the full rationale.
    hi.sort(key=_morning_pick_sort_key)

    # ── Watchlist entries — computed BEFORE the budget pass ─────────────────
    # (daily new-position budget, docs/plans/daily-new-position-budget.md: the
    # Go pick and the watchlist entries are sized in ONE joint composite-first
    # allocation, so both must be known first.) Own try: a failure leaves the
    # entries empty and drops only the Watchlist part of the morning email (which
    # then says so) -- the picks are still allocated and emailed. A db_unavailable
    # verdict is remembered and handled AFTER the morning email, exactly where it
    # was handled before this reorder.
    _wle_payload = None
    _wle_entries: list = []
    # D1 C5: the held Ready cards and the unbuilt names the engine lists (None = couldn't be known, or
    # the payload never carried them): the email lists them below its buy cards; they enter no gate
    _wle_held = None
    _wle_unbuilt = None
    _wle_outage_detail = None
    _wle_crashed = False
    try:
        _wle_scanner_go = {
            str(p.get("ticker")).strip().upper() for p in hi if p.get("ticker")
        }
        _wle_payload = compute_watchlist_entries(
            today=now_et.date(), scanner_go_tickers=_wle_scanner_go, ctx=_scan_ctx,
            # ONE tone/macro read per run (shared-entry-check chunk 5): the
            # same reads Grow Today used above. None (compute_morning_picks
            # failed before making them) -> the watchlist computation makes its
            # own live read rather than skipping the check.
            entry_context=payload.get("entry_context"),
            # XcheckGrowTodaySize C2: the one price cross-check reader of the run (Grow Today's), so
            # a name it already read costs the Watchlist no second call. None -> its own.
            price_reader=payload.get("price_reader"),
            # B3 (entry timing C1): the two reads `entry_rr_hold.in_lane` needs, so a name that is
            # Grow Today's own call today is never stretch-held here (the app Watchlist reads the
            # same lane). An allocations read that failed is None: the lane is unknown, the
            # stretch check applies.
            grow_lane={"grow": payload.get("grow"),
                       "allocs": db.load_budget_allocations_or_none(now_et.date())},
        )
        if _wle_payload.get("reason") == "db_unavailable":
            _wle_outage_detail = (
                "; ".join(_wle_payload.get("errors", [])) or "watchlist/holdings unreadable")
        elif _wle_payload.get("reason") == "held_unreadable":
            # WatchlistHeldSetIgnoresBroker v3.1 D6: a holdings row has no readable ticker, so no
            # Watchlist name can be called (every one is held). NOT a database outage: the lane goes
            # red through `watchlist_lane_checks.lane_failures` (its own line), the morning email says
            # so in its amber box, and none of the entry-check logs below apply (no entries).
            for e in _wle_payload.get("errors", []):
                _log(f"watchlist-entries engine note: {e}")
            _held_check_log(_wle_payload, "scan watchlist")
        else:
            for e in _wle_payload.get("errors", []):
                _log(f"watchlist-entries engine note: {e}")
            _log_watchlist_earnings_read(_wle_payload)
            _log_watchlist_checks_held(_wle_payload)
            _log_beta_unread(_wle_payload, "watchlist")   # CronBetaUnreadAppReads step 1
            _log_watchlist_beta_read(_wle_payload)
            _log_watchlist_group(_wle_payload)
            _log_watchlist_stretch(_wle_payload)
            _log_watchlist_chart(_wle_payload)   # D1 C2 (G-42): own-chart holds and young passes
            _log_watchlist_d_b(_wle_payload)    # WatchlistLaneCall: new today because the email left it out
            _log_price_lines(_watchlist_price_line(_wle_payload))   # XcheckGrowTodaySize C2
            _held_check_log(_wle_payload, "scan watchlist")   # WatchlistHeldSetIgnoresBroker B-f
            # Explicit `is None` rather than `or []` so a genuine offline
            # sentinel can never be silently collapsed into "checked, nothing new".
            _wle_entries = _wle_payload.get("entries")
            if _wle_entries is None:
                _wle_entries = []
            _wle_held = _wle_payload.get("held_ready")      # D1 C5: keep None, never `or []`
            _wle_unbuilt = _wle_payload.get("unbuilt")
    except Exception as _wle_err:
        _log(f"watchlist-entries: FAILED — {str(_wle_err)[:120]} — continuing "
             "(buy-list email unaffected).")
        _wle_payload = None
        _wle_entries = []
        _wle_crashed = True
        # WatchlistComputeGreen (2026-11-30): a crashed run is not a quiet "nothing
        # newly actionable" day -- it fails the lane (red heartbeat + failure email).
        failures.append(f"watchlist_entries_crashed -- {type(_wle_err).__name__}: "
                        f"{str(_wle_err)[:120]} -- no Watchlist names in the morning email this "
                        "run (it says so when it goes out), and the "
                        "Enter Now capture may not have run")
    # 1c: how the Watchlist part ended (ok / crashed / db_unavailable / transitions_unchecked);
    # the one morning email says so in an amber box instead of going quiet about it.
    _wl_state = morning_email.watchlist_state(_wle_payload, _wle_crashed)
    # R1-A (WatchlistQuietFailures): a check that couldn't be read and held Ready names out of
    # the email, or an Enter Now baseline that didn't save, fails the lane (red heartbeat +
    # failure email), like the crash line above. It changes no email: `failures` is read only
    # by the lane's failure notice.
    failures.extend(watchlist_lane_checks.lane_failures(_wle_payload, _wle_crashed))

    # BuyWindowSplit Part 2 C2: the Watchlist run record, a SHADOW write (nothing reads it yet: no
    # email, size or call changes with it). Its own try: a failed write reddens the lane but never
    # stops the run. Only on an ET trading day (a `--force` run on a weekend or holiday writes
    # nothing). A later run that did not finish never replaces a same-day ok record
    # (`watchlist_lane.merge_run`); the EDT 10:45 ok run overwrites the 09:45 one.
    if is_trading_day(now_et.date()):
        try:
            _wlr_read = watchlist_lane.read_run(
                db.load_alert_state_strict(_WATCHLIST_RUN_ROW), now_et.date())
            _wlr_new = watchlist_lane.build_run(
                _wle_payload, _wle_crashed, day=now_et.date(), at_iso=now_et.isoformat())
            if _wlr_read["status"] == "offline" and _wlr_new["state"] != "ok":
                # an earlier ok record can't be ruled out: writing could downgrade it
                raise RuntimeError("the earlier record could not be read (DB read failed)")
            _wlr_prev = (_wlr_read["record"] if _wlr_read["status"] in watchlist_lane.STATES
                         else None)
            _wlr_rec = watchlist_lane.merge_run(_wlr_prev, _wlr_new)
            if not db.save_alert_state(now_et.date().isoformat(),
                                       watchlist_lane.encode_run(_wlr_rec), _WATCHLIST_RUN_ROW):
                raise RuntimeError("the record did not save (DB offline / write failed)")
        except Exception as _wlr_err:
            _log(f"scan: watchlist run record NOT saved — {str(_wlr_err)[:120]}")
            failures.append(f"watchlist_run_record_unsaved -- {str(_wlr_err)[:120]} "
                            "(BuyWindowSplit Part 2 shadow record; no email or size reads it yet)")
        else:
            # after a good save, in the else: a log failure can never read as "unsaved"
            try:
                _wlr_n = lambda k: (len(_wlr_rec[k]) if isinstance(_wlr_rec.get(k), list)  # noqa: E731
                                    else "unread")
                _wlr_kept = (f"; kept the earlier ok record (this run: {_wlr_new.get('state')})"
                             if _wlr_rec is not _wlr_new else "")
                _log(f"scan: watchlist run record saved (row {_WATCHLIST_RUN_ROW}): "
                     f"state={_wlr_rec.get('state')}, ready={_wlr_n('ready')}, "
                     f"trend_held={_wlr_n('trend_held')}{_wlr_kept}.")
            except Exception:
                pass

    # ── Daily new-position budget (cap the SUM of a day's new buys) ─────────
    # EMAILED = the sizes this run pushes: the #1 pick (the only Go pick whose
    # email card shows a share count) + every watchlist entry; sized jointly,
    # composite-first, from what is left after logged buys and earlier
    # allocations, then WRITTEN (first writer wins). OTHER picks are sized
    # afterwards from what is left, for the rec-log only (never written).
    # Strict reads inside run_daily_budget; any unreadable input withholds the
    # size (the BUY call stands). Runs BEFORE the rec-log below so rec_shares
    # is the size actually shown.
    _bud = None
    # BuyWindowSplit 1b: a name the owner marked "Not buying today" stays OUT of the email
    # (and so out of the emailed set, which is the only thing written as an allocation).
    # Only what feeds the email is filtered: `picks` / rec-log rows, overflow, G-32 and both
    # gate ledgers, the Enter Now capture (inside compute_watchlist_entries), `_wle_payload`,
    # `_wle_scanner_go` and the 0-pick diagnostics keep reading the unfiltered lists, so
    # measurement doesn't change. A released top pick still reaches the budget as an "other"
    # (never emailed), so its rec-log row gets no size (`allocate` marks it released).
    _rel = _released_today(now_et.date())
    _wle_had_entries = bool(_wle_entries)
    _wle_n_listed = len(_wle_entries)
    _hi_email = _leave_out_released(hi, _rel)
    _wle_entries = _leave_out_released(_wle_entries, _rel)
    _wle_released_n = _wle_n_listed - len(_wle_entries)
    # D1 C5: a name the owner marked "Not buying today" is not listed as held either
    if isinstance(_wle_held, list):
        _wle_held = _leave_out_released(_wle_held, _rel)
    if isinstance(_wle_unbuilt, list):
        _wle_unbuilt = [_it["ticker"] for _it in _leave_out_released(
            [{"ticker": _ub} for _ub in _wle_unbuilt], _rel)]
    _pre_grow = list(_wle_entries)      # D1 C5: the entries `leave_out_grow_held` may drop, kept to word them
    # C5a: the email applies Grow Today's holds, exactly as 🏠 Home's Watchlist lane does
    # (`watchlist_lane.email_gate`): a name Grow holds (a per-name veto, a held day, or holds that
    # couldn't be read: fail closed, owner 12-27) is neither sized nor allocated nor listed, so Home
    # never withdraws an emailed name and the room never stays locked behind one. Filtered AFTER the
    # release filter and the run record / Enter Now capture above, so measurement is unchanged. The
    # Grow read is the same `payload["grow"]` the engine got at `grow_lane=` above.
    _grow_gate = watchlist_lane.email_gate(payload.get("grow"))
    # C5aResiduals (1): an unread Grow read is not a hold, so no log line says "held" for it
    _grow_left_phrase = ("can't be checked against 🏠 Grow Today's holds"
                         if _grow_gate["state"] == "unread" else "is held by 🏠 Grow Today")
    _sr_all = (_wle_payload.get("still_ready")
               if _wl_state == "ok" and isinstance(_wle_payload, dict) else None)
    _wle_entries, _wle_grow_left = morning_email.leave_out_grow_held(_wle_entries, _grow_gate)
    if isinstance(_sr_all, list):
        _sr_email, _sr_grow_left = morning_email.leave_out_grow_held(_sr_all, _grow_gate)
    else:
        _sr_email, _sr_grow_left = _sr_all, []
    # BWS Part 2 C5b: the email LISTS the Watchlist names in 🏠 Home's lane order
    # (`watchlist_lane.lane_sort_key`: ETFs last, higher score first, a missing score last, then
    # ticker), not in watchlist-table order. Entries sort as emailed (locked) cards, Still Ready as
    # the unsized tier. Done after the Grow filter and before `_emailed_items`, the subject, the
    # preview and the render. Display order only: the budget re-sorts by its own key
    # (`daily_budget.allocate`), so this order moves no size; the pick stays first in the list.
    _wl_asset_types = _wle_payload.get("asset_types") if isinstance(_wle_payload, dict) else None
    _wle_entries = morning_email.watchlist_order(
        _wle_entries, _wl_asset_types, watchlist_lane.TIER_LOCKED)
    if isinstance(_sr_email, list):
        _sr_email = morning_email.watchlist_order(
            _sr_email, _wl_asset_types, watchlist_lane.TIER_STILL_READY)
    _grow_left_all = list(dict.fromkeys(_wle_grow_left + _sr_grow_left))
    # D1 C5: every name Grow Today left out is LISTED (held or no decision, with Grow's own reason), never
    # dropped silently. Display only: the gate, the budget and the sent names above are untouched.
    _grow_items = email_held_list.grow_held(
        email_held_list.left_out(
            [_pre_grow, budget_room.drop_released(_sr_all, _rel)[0] if isinstance(_sr_all, list) else []],
            _grow_left_all),
        _grow_gate, payload.get("grow"))
    if _grow_left_all:
        _gw_why = (_grow_gate["state"] + (f": {_grow_gate['why']}" if _grow_gate.get("why") else "")
                   if _grow_gate["state"] != "ok" else "a per-name risk hold")
        _log("morning email: 📋 Watchlist names "
             + ("can't be checked against 🏠 Grow Today's holds" if _grow_gate["state"] == "unread"
                else "held by 🏠 Grow Today") + f" ({_gw_why}): " + ", ".join(_grow_left_all))
        if _grow_gate["state"] == "unread" and _wl_state == "ok":
            failures.append("watchlist_grow_holds_unread -- " + ", ".join(_grow_left_all)
                            + " -- 🏠 Grow Today decides them when you open it")
            _wl_state = "grow_unread"   # the box renders; still_ready goes None; subject flagged
    _emailed_items = ([("pick", _hi_email[0])] if _hi_email else []) + [("entry", e) for e in _wle_entries]
    # Dedupe WITHIN the others only: a non-Go pick whose ticker is also an
    # emailed Watchlist entry must still be passed (as an "other") so its own
    # sizing dict -- and the rec-log row built from it -- gets the budget-adjusted
    # size. Pass 2 sees the pass-1 allocation, so it consumes nothing new.
    _other_keys: set = set()
    _other_items = []
    for _p in picks:
        _pk = str(_p.get("ticker") or "").strip().upper()
        if _pk and _pk not in _other_keys and not any(_p is it for _k, it in _emailed_items):
            _other_keys.add(_pk)
            _other_items.append(("pick", _p))
    if _emailed_items or _other_items:
        # C5b: the post-trade sector / group rooms. `known_items` = the rest of what this run decided
        # (every Go pick, the overflow picks), so an emailed size for a name this pass doesn't size
        # still resolves its buckets; a missing frame or stamp reddens the lane (`room_unknown`).
        _ov_now, _links_now = cap_room.grow_extras(payload)
        # BuyWindowSplit Part 2 C3b-8b: the emailed Watchlist entries and every unreleased allocation
        # join Grow's picks in the group room (the link pass inside the budget pass; the bundles are
        # the ones this run already loaded, a missing one is fetched once there).
        _wl_rb = _wle_payload.get("room_bundles") if isinstance(_wle_payload, dict) else None
        _gr_rb = payload.get("room_bundles")
        _link_spec_now = {
            "grow": payload.get("grow"),
            "also": [str(_e.get("ticker")) for _k, _e in _emailed_items
                     if _k == "entry" and isinstance(_e, dict) and _e.get("ticker")],
            "bundles": {**(_wl_rb if isinstance(_wl_rb, dict) else {}),
                        **(_gr_rb if isinstance(_gr_rb, dict) else {})}}
        _bud = run_daily_budget(now_et.date(), now_et, payload.get("budget_inputs"),
                                _emailed_items, _other_items,
                                room_frame=payload.get("cap_room_frame"),
                                known_items=list(hi) + _ov_now,
                                room_links=_links_now, link_spec=_link_spec_now)
        _b = _bud["budget"]
        _log(f"budget: state={_b.get('state')} pct_used={_b.get('pct_used')} "
             f"left={_b.get('left')} written={_bud.get('written')}"
             + (f" · reason={_b.get('reason')}" if _b.get("reason") else "")
             + _effective_capital.budget_log_suffix(_b)
             + cap_room.rooms_log_suffix(_b.get("rooms"), _b.get("room_unknown")))
        if isinstance(_bud.get("links_line"), str):
            _log(_bud["links_line"])
        if _bud.get("links_failed"):
            failures.append(f"room_links: {_bud['links_failed']} -- every pair read linked "
                            "(group rooms read the worst case)")
        if _bud.get("crashed"):
            failures.append(f"budget: {_bud['crashed']}")
        if _bud.get("save_failed"):
            failures.append(f"budget_allocations: {_bud.get('save_error')}")
        if _bud.get("stamps_dropped"):
            _log("budget: the allocation room-stamp columns are missing (DDL not applied) -- "
                 "today's emailed sizes were saved without them and read worst case")
        _room_fail = cap_room.failure_line(_b.get("room_unknown"))
        if _room_fail:
            _log(f"ROOM UNKNOWN — {_room_fail}")
            failures.append(_room_fail)
    _budget_for_email = _bud["budget"] if _bud else None

    # ── Recommendation logging (Self Track Record — cron coverage fix) ─────────
    # The interactive app only logs a "new_pick" row when a real Streamlit
    # session visits Home and builds Grow Today (app.py ~line 4763). On a day
    # nobody opens the app, this headless scan is the ONLY place a New
    # Positions to Initiate pick gets surfaced at all — so without this,
    # `recommendations` silently under-covers those days and every BUY that
    # matches one of today's picks would wrongly read as "no rec on file"
    # (see SELF_TRACK_RELIABLE_LOG_START). Only "new_pick" is logged by choice —
    # compute_morning_picks passes port_df and held_data into build_daily_briefing,
    # so add_winner rows ARE computed headless, but this lane persists only the
    # new_pick rows (and there is no buy_candidate list at all). save_recommendations is an idempotent upsert
    # (on_conflict="ticker,rec_date,rec_type", ignore_duplicates=True), so a
    # same-day interactive re-write later can't double-count. Wrapped so a DB
    # hiccup here can NEVER abort the scan or block the higher-priority
    # buy-list email built below.
    try:
        _rec_rows = _build_new_pick_rows(picks, now_et.date())
        if _rec_rows:
            _rec_save_result = db.save_recommendations(_rec_rows)
            _log(f"rec log: saved={_rec_save_result.get('saved', 0)}/"
                 f"{_rec_save_result.get('attempted', 0)} new_pick row(s)"
                 + (f" — {_rec_save_result.get('error')}" if _rec_save_result.get("error") else ""))
            # `error` is the failure signal, not saved < attempted: the upsert
            # ignores duplicates by design, so a short count can be normal.
            if _rec_save_result.get("error"):
                failures.append(f"recommendations: {str(_rec_save_result['error'])[:120]}")
        else:
            _log("rec log: no new_pick rows to save today.")
    except Exception as _rec_log_err:
        _log(f"rec log: FAILED — {str(_rec_log_err)[:120]} — continuing (email unaffected).")
        failures.append(f"recommendations: {str(_rec_log_err)[:120]}")

    # ── Overflow-pick rows (grow-today-owns-buys P3b) ─────────────────────────
    # Names that cleared every Grow Today check but were held back only by
    # pacing. Own save call (a distinct key set: hold_reason) and own
    # try/except so a failure here turns the heartbeat red but can never
    # touch the new_pick save above or the emails below. A brief without the
    # key (legacy / compute failure) yields no rows and no DB call.
    try:
        from stock_analyzer.overflow_rows import build_overflow_rec_rows
        _of_grow = payload.get("grow")
        _of_picks = _of_grow.get("overflow_picks") if isinstance(_of_grow, dict) else None
        _of_rows = build_overflow_rec_rows(_of_picks, now_et.date())
        if _of_rows:
            _of_res = db.save_recommendations(_of_rows)
            _log(f"rec log: saved={_of_res.get('saved', 0)}/"
                 f"{_of_res.get('attempted', 0)} overflow_pick row(s)"
                 + (f" — {_of_res.get('error')}" if _of_res.get("error") else ""))
            if _of_res.get("error"):
                failures.append(f"overflow rec log: {str(_of_res['error'])[:120]}")
    except Exception as _of_err:
        _log(f"rec log: overflow_pick FAILED — {str(_of_err)[:120]} — continuing.")
        failures.append(f"overflow rec log: {str(_of_err)[:120]}")

    # ── G-32 shadow capture (C2, measure-only) ────────────────────────────────
    # Entry R:R of every Grow Today pick / add / overflow name, for a later
    # outcome analysis. Own try/except: never aborts the scan or blocks the
    # emails. A missing table (DDL applied by hand) is a skip, not a failure,
    # so the heartbeat doesn't go red before the owner creates it.
    try:
        from stock_analyzer import g32_shadow
        _g32_rows = g32_shadow.build_shadow_rows(payload.get("grow"), now_et.date(), "cron")
        _g32_res = db.save_g32_shadow(_g32_rows)
        if _g32_res.get("missing_table"):
            _log("g32 shadow: table not created yet — skipped")
        else:
            _log(f"g32 shadow: saved={_g32_res.get('saved', 0)}/"
                 f"{_g32_res.get('attempted', 0)} row(s)"
                 + (f" — {_g32_res.get('error')}" if _g32_res.get("error") else ""))
            _g32_err_msg = _g32_res.get("error")
            if _g32_err_msg and not str(_g32_err_msg).startswith("compat"):
                failures.append(f"g32 shadow: {str(_g32_err_msg)[:120]}")
    except Exception as _g32_err:
        _log(f"g32 shadow: FAILED — {str(_g32_err)[:120]} — continuing.")
        failures.append(f"g32 shadow: {str(_g32_err)[:120]}")

    # ── Gate Suppression Ledger (W5 capture — cron source) ────────────────────
    # Persist which gates fired today so restraint can be graded later.
    # source="cron" is in the dedup key: G-01 is structurally unreachable here
    # (build_daily_briefing is called with risk_recs=[]) — that is plan finding
    # F1 and is exactly why source is part of the unique constraint. Must NEVER
    # abort the scan or block the buy-list email built below.
    try:
        from stock_analyzer.gate_ledger import build_suppression_rows
        _gl_diag = payload.get("diag")
        _gl_tone  = _gl_diag.get("tone") if _gl_diag is not None else None
        _gl_sp500 = _gl_diag.get("sp500_pct") if _gl_diag is not None else None
        _gl_grow  = payload.get("grow")   # None when compute_morning_picks failed
        _gl_rows  = build_suppression_rows(
            _gl_grow,
            rec_date=now_et.date(),
            source="cron",
            tone=_gl_tone,
            sp500_pct=_gl_sp500,
        )
        _gl_result = db.save_gate_suppressions(_gl_rows)
        _log(f"gate ledger: saved={_gl_result.get('saved', 0)}/"
             f"{_gl_result.get('attempted', 0)} suppression row(s)"
             + (f" — {_gl_result.get('error')}" if _gl_result.get("error") else ""))
        # The "compat:" path (an old client without ignore_duplicates) writes
        # every row and reports it as an `error` note -- a success, not a
        # failure (db.save_gate_suppressions; D-M2 review NB-3).
        _gl_err_msg = _gl_result.get("error")
        if _gl_err_msg and not str(_gl_err_msg).startswith("compat"):
            failures.append(f"gate_suppressions: {str(_gl_err_msg)[:120]}")
    except Exception as _gl_err:
        _log(f"gate ledger: FAILED — {str(_gl_err)[:120]} — continuing (email unaffected).")
        failures.append(f"gate_suppressions: {str(_gl_err)[:120]}")

    # ── Watchlist gate-ledger rows (shared-entry-check D4, cron source) ───────
    # G-05/06/13 downgrades and G-28/G-29 holds from today's Watchlist cards, so
    # deferral costs are graded on days nobody opens the page. The rows are
    # built in compute_watchlist_entries (G-28/G-29 never for a held ticker).
    # Same failure contract as the Grow Today ledger write above: a failed write
    # reds the heartbeat, but never blocks either email.
    try:
        _wlgl_rows = (_wle_payload.get("gate_ledger_rows")
                      if isinstance(_wle_payload, dict) else None)
        if _wlgl_rows:
            _wlgl_result = db.save_gate_suppressions(_wlgl_rows)
            _log(f"watchlist gate ledger: saved={_wlgl_result.get('saved', 0)}/"
                 f"{_wlgl_result.get('attempted', 0)} row(s)"
                 + (f" — {_wlgl_result.get('error')}" if _wlgl_result.get("error") else ""))
            _wlgl_err_msg = _wlgl_result.get("error")
            if _wlgl_err_msg and not str(_wlgl_err_msg).startswith("compat"):
                failures.append(f"watchlist_gate_suppressions: {str(_wlgl_err_msg)[:120]}")
    except Exception as _wlgl_err:
        _log(f"watchlist gate ledger: FAILED — {str(_wlgl_err)[:120]} — continuing (email unaffected).")
        failures.append(f"watchlist_gate_suppressions: {str(_wlgl_err)[:120]}")

    if not hi:
        # Self-explaining 0: a 0-pick run almost always means the tone gate, not a
        # fault. Flat tape raises the new-pick bar to 78 (bull = 65); bear suppresses
        # new entries outright. So "0 picks" next to a Home page showing morning
        # picks (scored 65–77) is the bar moving, not a broken scan.
        d = payload.get("diag") or {}
        _tone = d.get("tone", "?")
        _sp = d.get("sp500_pct")
        _spr = f"{_sp:+.2f}%" if isinstance(_sp, (int, float)) else "n/a"
        if d.get("entry_hold"):
            # Buy-check C4b: checked before the tone wording (a failed read's
            # tone is "flat", never a reading).
            _why = _entry_hold_text(d.get("entry_hold"))
        elif _tone == "bear":
            _why = f"tone=bear (S&P {_spr}) — new entries suppressed on a risk-off tape"
        elif d.get("bar") is not None:
            _why = (f"tone={_tone} (S&P {_spr}) · new-pick bar={d['bar']}"
                    + (" (flat-day — bull-day bar=65)" if _tone == "flat" else ""))
            _drop = []
            if d.get("sector_blocked"):    _drop.append(f"{d['sector_blocked']} sector-capped")
            if d.get("macro_blocked"):     _drop.append(f"{d['macro_blocked']} macro-gated")
            if d.get("composite_short"):   _drop.append(f"{d['composite_short']} below Buy(65)")
            if d.get("composite_unavail"): _drop.append(f"{d['composite_unavail']} no composite")
            if d.get("sector_unknown"):    _drop.append(f"{d['sector_unknown']} sector unknown")
            if d.get("news_skipped"):      _drop.append(f"{d['news_skipped']} signal-check skip")
            if d.get("earnings_waiting"):  _drop.append(f"{d['earnings_waiting']} waiting on earnings")
            if d.get("beta_blocked"):      _drop.append(f"{d['beta_blocked']} portfolio-beta hold")
            if d.get("beta_unknown"):      _drop.append(f"{d['beta_unknown']} beta couldn't be checked")
            # Buy-check C5 (chunk A): a holding in the pick's sector couldn't be priced.
            if d.get("fit_unpriced"):      _drop.append(f"{d['fit_unpriced']} sector weight incomplete")
            # Buy-check C3b: the pick's next earnings date couldn't be confirmed.
            if d.get("earnings_unknown"):  _drop.append(f"{d['earnings_unknown']} earnings date unconfirmed")
            # ClusterWeightUncapped C3: held by the correlated-group cap / no group decision.
            if d.get("group_held"):        _drop.append(f"{d['group_held']} correlated-group cap")
            if d.get("group_nodecision"):  _drop.append(f"{d['group_nodecision']} no group decision")
            # XcheckGrowTodaySize C2: the pick's two price sources disagree (held, no size).
            if d.get("price_held"):        _drop.append(f"{d['price_held']} held (price sources disagree)")
            # D1 C3 (G-42g): held because the name's own chart reads EXIT / couldn't be read.
            if d.get("chart_held"):        _drop.append(f"{d['chart_held']} own chart reads EXIT")
            if d.get("chart_unread"):      _drop.append(f"{d['chart_unread']} own chart unread")
            if _drop:
                _why += " · dropped: " + ", ".join(_drop)
        else:
            _why = f"tone={_tone} (S&P {_spr})"
        _log(f"no high-conviction buy setups · {_why}.")

    # ── The one morning email (BuyWindowSplit 1c) ────────────────────────────
    # One email carries the top scan pick AND the Watchlist's newly Ready names; it goes
    # out when either exists. Still Ready names alone never send one (they are display
    # only), and a trend-hold day (both lists empty) sends nothing, as before.
    # BuyEmailExitBoxBlind: the exit box reads today's protective set at THIS run's prices
    # (stop breaches included, a recovered one dropped) plus the saved TRIM rows. A failed
    # re-check falls back to the saved rows and discloses it. R6 C2 (owner): computed ONCE
    # here, before the send decision, so every scan run (not only an email day) records the
    # sightings; the box below reads this same payload.
    try:
        _box_payload = compute_protective_alerts(today=now_et.date(), ctx=_scan_ctx, now_et=now_et)
    except Exception as _box_err:
        _log(f"exit box: protective re-check raised — {str(_box_err)[:120]}")
        _box_payload = None
    # This re-check is a second sighting of every held name's tier (intraday flips with no
    # app visit). A failed re-check has no inputs to save; a failed save never moves the lane.
    if _box_payload is not None:
        _capture_exit_sightings(_box_payload, "cron_scan")
    _will_send = bool(_hi_email) or bool(_wle_entries)
    if not _will_send:
        _rel_dropped = bool(hi and not _hi_email) or _wle_released_n > 0
        if _wle_grow_left and _rel_dropped:
            # C5a, mixed: some names released by the owner, the rest held by Grow Today
            _log("morning email: every top pick and newly Ready Watchlist name was marked Not "
                 "buying today or " + _grow_left_phrase + " (" + ", ".join(_wle_grow_left)
                 + ") — no email.")
        elif _wle_grow_left:
            # C5a: the Grow gate alone emptied the Watchlist list (and there is no pick)
            _log("morning email: every newly Ready Watchlist name " + _grow_left_phrase + " ("
                 + ", ".join(_wle_grow_left) + ") — no email.")
        elif hi or _wle_had_entries:
            # BuyWindowSplit 1b: there were names, but every one was marked "Not buying today".
            _log("morning email: every top pick and newly Ready Watchlist name was marked "
                 "Not buying today — no email.")
        else:
            _log("morning email: no top pick and no newly Ready Watchlist name — no email.")
    else:
        top_pick   = _hi_email[0] if _hi_email else None
        other_picks = _hi_email[1:]

        # Pull today's EXIT/TRIM signals from the premarket run so the email can
        # warn the user to handle exits before entering any new position.
        # `_resolve_exit_alerts_for_email` distinguishes a genuine zero-row day
        # from a failed read (2026-09-24 app review, A1) — a failure must
        # disclose "could not check" in the email itself, not silently render
        # as if the check succeeded and found nothing.
        exit_alerts, exit_check_unavailable = _resolve_exit_alerts_for_email(today_str)
        # BuyEmailExitBoxBlind: the box reads the protective re-check computed above
        # (before the send decision) plus the saved TRIM rows.
        # ProtectiveEmailTidy (1): a name breached at 08:00 that now trades inside the
        # recovery band has no engine alert but is still a breach on 🏠 Home; today's saved
        # open-map (row 10, dated today) plus this run's book gaps keep it in the box.
        # `load_alert_state` never raises: None = no row or a failed read, so today's
        # breaches can't be known and the box discloses it; a row merely not dated today
        # (no premarket run yet) stays silent.
        _bx_state = db.load_alert_state(_PROTECTIVE_OPEN_ROW)
        _bx_breached = _protective_resend.open_breach_tickers(_bx_state, now_et.date())
        # An unpriced holding drops out of the priced frame: its gap is "unknown" (kept by
        # the hysteresis), never "gone from the book".
        _bx_gaps = _protective_resend.book_gaps(
            _scan_ctx.get("port_df") if isinstance(_scan_ctx, dict) else None,
            held_tickers=_scan_ctx.get("held_tickers") if isinstance(_scan_ctx, dict) else None)
        # "Re-checked at this run's prices" only when every leg ran and every held name
        # was priced (ProtectiveEmailTidy 2 / 3), never on a partial read.
        _box_rechecked = _protective_resend.box_rechecked(_box_payload)
        _box_engine_down = _protective_resend.protective_read_failed(_box_payload)
        # B1: a name breached at 08:00 with no alert now takes its stop-breach timing from its
        # book row, so a watch-the-close stop is labelled as one, not "STOP BREACHED".
        _bx_timings = _protective_resend.book_timings(
            _scan_ctx.get("port_df") if isinstance(_scan_ctx, dict) else None, now_et)
        # FixedPctTrimRepeatsAfterLog C2: what this run's Brief settled for the fixed-percent trims.
        # A saved TRIM row for a covered / held name leaves the box (never EXIT, stop or RISK-OFF
        # items), a part-followed trim says how many shares are left, and the Brief's own line
        # prints once under the box. None (the Brief couldn't be read) leaves the box as saved.
        _bx_ft = payload.get("fixed_trim") if isinstance(payload, dict) else None
        _bx_ft = _bx_ft if isinstance(_bx_ft, dict) else {}
        _bx_settled = _bx_ft.get("settled")
        exit_alerts, exit_check_unavailable = _protective_resend.exit_box_items(
            _box_payload, exit_alerts, exit_check_unavailable,
            breached_today=_bx_breached, gaps=_bx_gaps, timings=_bx_timings,
            trim_settled=(set(_bx_settled) if isinstance(_bx_settled, (list, tuple, set)) else None),
            trim_rest=(_bx_ft.get("rest") if isinstance(_bx_ft.get("rest"), dict) else None))
        if _bx_state is None:
            _log("exit box: today's open-breach row (alert_state 10) could not be read — "
                 "an 08:00 breach inside the recovery band may be missing; disclosing it.")
            exit_check_unavailable = True
        if _box_engine_down:
            _log("exit box: the protective re-check could not fully run — keeping what it "
                 "computed, filling in from the 8am exit_signals rows and disclosing it.")
        elif not _box_rechecked:
            _log("exit box: part of the book was not freshly priced this run — the box is "
                 "disclosed as not fully re-checked.")
        if exit_check_unavailable:
            _log("exit box: part of the exit check could not run (the saved exit_signals read, "
                 "the re-check or the open-breach row) — email will disclose 'could not "
                 "check', not omit the section.")
        elif exit_alerts:
            _log(f"exit alerts in email: " + ", ".join(
                f"{a.get('ticker')}/{a.get('signal_type')}" for a in exit_alerts
            ))

        # HeldDayEmailBuyWords (owner 2026-12-29, Q3 = b'): a morning with at least one counted part
        # (the top pick, every new 📋 card, every OTHER row), none of them a buy and every one held by a
        # FIRM per-name cap (one share over the single-name / net-capital cap, or its sector / group at
        # the ceiling), is left unsent: after CaptureBuyUnsizedSeen such a name is "new" every day it
        # clears. Decided HERE, after the exit box (any exit item, an exit check that couldn't run or a
        # Watchlist that couldn't be checked always sends), and before any dedup / sent-record read or
        # write. The Still Ready line never counts. A skip writes nothing and logs ONE line.
        _send_gate = email_day_call.send_gate(
            top_pick, _wle_entries, other_picks, _budget_for_email,
            exit_items=exit_alerts, exit_check_unavailable=exit_check_unavailable,
            watchlist_ok=(_wl_state == "ok"))

        # NEW SINCE tags (a later-slot re-send): the buy names today's earlier send carried,
        # from alert_state row 11. A display aid -- an unread row means no tag, never a
        # missing email.
        _names = morning_email.buy_names(top_pick, _wle_entries)
        _sent_state = db.load_alert_state(_MORNING_SENT_ROW)
        if _sent_state is None:
            _log(f"morning email: row {_MORNING_SENT_ROW} (buy names last sent today) was not "
                 "read or does not exist yet — no NEW SINCE tags this run.")
        _at, _new = morning_email.new_since(_sent_state, today_str, _names)
        _new_tags = morning_email.new_tags(_at, _new)

        fp = _daily_action_fingerprint(
            top_pick, exit_alerts, exit_check_unavailable,
            new_ready=sorted(str(e.get("ticker") or "").strip().upper()
                             for e in _wle_entries if str(e.get("ticker") or "").strip()))
        state = _dedup_state_or_log(_BUY_ROW, "morning-action")
        if _send_gate["skip"]:
            _log(_send_gate["line"])
        elif (state.get("last_emailed_date") == today_str
                and state.get("last_fingerprint") == fp and not force):
            _log(f"morning action unchanged since last send (fp={fp}) — no email.")
        else:
            # Buy-check C5 (chunk A): one amber line when part of the book couldn't be
            # priced this run; forwarded ONLY then, so a fully priced run renders (and
            # is called) exactly as before. The pick run and the Watchlist run read the
            # same book; the Watchlist's line wins when both have one (ONE box).
            _unpriced_kw = {}
            _pick_unpriced = sector_unpriced.email_line(payload.get("fit_state"))
            _wl_unpriced = (sector_unpriced.email_line(_wle_payload.get("fit_state"))
                            if isinstance(_wle_payload, dict) else None)
            _book_unpriced = _wl_unpriced if _wl_unpriced else _pick_unpriced
            if _book_unpriced:
                _unpriced_kw["book_unpriced_line"] = _book_unpriced
            if _box_rechecked:
                _unpriced_kw["exits_rechecked"] = True
            # C2: the Brief's "no further trim" line (a followed / held fixed-percent trim);
            # forwarded ONLY when there is one, so every other run renders exactly as before.
            if isinstance(_bx_ft.get("text"), str) and _bx_ft.get("text"):
                _unpriced_kw["exit_note"] = _bx_ft["text"]
            # A box that lists exits but couldn't vouch for the whole check says so.
            if exit_alerts and exit_check_unavailable:
                _unpriced_kw["exits_partial"] = True
            # Entry-holds A2-3: a wash-sale note under each emailed name sold at a loss in
            # the last 30 days; forwarded ONLY when there is one. ONE call over the pick,
            # the other buys and the Watchlist cards.
            _wash = _wash_notes_for_email(
                ([top_pick.get("ticker")] if top_pick else [])
                + [p.get("ticker") for p in other_picks]
                + [c.get("ticker") for c in _wle_entries], now_et)
            if _wash:
                _unpriced_kw["wash_notes"] = _wash
            # SectorSetInApp (U2): one amber line when the owner's sector settings couldn't be
            # read this run; forwarded ONLY then. Scope: uncurated held names + this email's
            # pick / other buys / Watchlist cards. Never raises (a failure = no line).
            _os_line = _owner_sectors_email_line(
                now_et,
                holdings_df=(_scan_ctx.get("holdings_df") if isinstance(_scan_ctx, dict) else None),
                held_data=(_scan_ctx.get("held_data") if isinstance(_scan_ctx, dict) else None),
                candidates=([top_pick] if top_pick else []) + list(other_picks) + list(_wle_entries))
            if _os_line:
                _unpriced_kw["owner_sectors_line"] = _os_line
            # B2-lite C2: the scan names that weren't ranked, and where the breakout movers are
            # decided; each forwarded ONLY when there is something to say. Neither enters the
            # subject, the preview or the fingerprint (the DST re-send class).
            _reach_line = cron_reach_lines.email_line(_reach, watchlist_ok=(_wl_state == "ok"))
            if _reach_line is not None:
                _unpriced_kw["scan_reach_line"] = _reach_line
            if top_pick is not None:
                _unpriced_kw["movers_line"] = cron_reach_lines.MOVERS_LINE
            # WatchlistHeldSetIgnoresBroker B-f: one footer line per name the picks or Watchlist lane
            # would have offered that Robinhood alone kept out; forwarded ONLY when there is one, and
            # only on this email (already being sent). Never in a gate, subject, preview or fingerprint.
            _held_lines = _held_footer_lines(payload, _wle_payload)
            if _held_lines:
                _unpriced_kw["held_footer_lines"] = _held_lines
            # CronSectorClaim: forward which fit leg ran ONLY when the Watchlist payload
            # carries it; a payload without the keys renders as before.
            _wl_kw = {}
            if isinstance(_wle_payload, dict):
                _wl_kw = {k: _wle_payload[k] for k in ("entry_run", "fit_read", "beta_read")
                          if _wle_payload.get(k) is not None}
                _wl_kw["gate_degraded"] = _wle_payload.get("gate_degraded", False)
            _sells = morning_email.sell_tickers(exit_alerts)
            _watch = morning_email.watch_tickers(exit_alerts)   # B1: watch-the-close stops
            _sizes = morning_email.sizes_shown(top_pick, _wle_entries)
            _wl_unchecked = _wl_state != "ok"
            # EmailUnsizedReadyOpenNow (Q2 = A') + HeldDayEmailBuyWords: the subject and preview group
            # the top pick and each Watchlist name by what its CARD states
            # (`email_day_call.subject_kinds`), never by a share count, so a "no decision" name never
            # reads "Not buying". A sized OTHER buy joins the Buy group only when nothing else in it is
            # a buy (`subject_buy_names`), so the subject never reads "Not buying AAA" on an email that
            # holds a buy. Display only: `_names`, `_new`, the fingerprint and the sent record below
            # are unchanged.
            _wl_kinds = email_day_call.subject_kinds(top_pick, _wle_entries, _budget_for_email)
            _subject_names = email_day_call.subject_buy_names(
                _names, _wl_kinds, other_picks, _budget_for_email)
            subject = morning_email.subject(
                _sells, _subject_names, sizes_shown=_sizes,
                watchlist_unchecked=_wl_unchecked, new_names=_new, watch_tickers=_watch,
                kinds=_wl_kinds)
            preview = morning_email.preview(
                _sells, morning_email.buy_rows(top_pick, _wle_entries),
                watchlist_unchecked=_wl_unchecked, new_since_at=_at, new_names=_new,
                watch_tickers=_watch, kinds=_wl_kinds)
            _sent_names = _names
            _wl_in_email = len(_wle_entries)
            html = None
            # D1 C5 (Q2 b): the held 📋 list the email prints below its buy cards. Only when the Watchlist
            # part is "ok" (any other state's box already says no name is listed: one statement), and only
            # for a payload that carries the engine's `held_ready` key (a held_ready of None is "couldn't be
            # listed", never an empty list). It never reaches the gate, the names, the fingerprint, the
            # subject or the preview above.
            _held_view = None
            try:
                if _wl_state == "ok" and isinstance(_wle_payload, dict) and "held_ready" in _wle_payload:
                    _hv_cards = [] if _wle_held is None else _wle_held
                    _hv_unbuilt = [] if _wle_unbuilt is None else _wle_unbuilt
                    _held_view = email_held_list.listing(
                        _hv_cards, _grow_items, _hv_unbuilt, held_unread=_wle_held is None,
                        called=watchlist_card_call.is_called(_budget_for_email))
                    _hv_line = email_held_list.summary_line(_held_view)
                    if _hv_line:
                        _log(_hv_line)
            except Exception as _hv_err:
                _held_view = None
                _log(f"morning email: held list NOT built — {str(_hv_err)[:120]}")
            try:
                subject, html = render_daily_action_email(
                    top_pick=top_pick,
                    exit_alerts=exit_alerts,
                    other_picks=other_picks,
                    built_at=payload.get("built_at", today_str),
                    book_drift=payload.get("book_drift"),
                    macro_coverage_expired=payload.get("macro_coverage"),
                    exit_check_unavailable=exit_check_unavailable,
                    budget=_budget_for_email,
                    news_feed=payload.get("news_feed"),
                    watchlist_entries=_wle_entries,
                    still_ready=(_sr_email if _wl_state == "ok" else None),
                    watchlist_state=_wl_state,
                    subject_line=subject,
                    preview_text=preview,
                    new_tags=_new_tags,
                    list_label="this email",
                    slot_time=budget_room.clock_et(now_et),
                    watchlist_held=_held_view,
                    **_wl_kw,
                    **_unpriced_kw,
                )
            except Exception as _mail_err:
                # Isolation: the Watchlist section of the email must never cost the owner
                # the pick. Log + fail the lane, then send the pick on its own with the
                # "couldn't be checked" box; with no pick there is nothing to send.
                _log(f"morning email: render FAILED — {str(_mail_err)[:120]} — "
                     + ("falling back to the pick alone." if top_pick else "nothing to send."))
                failures.append("morning_email_watchlist_section_crashed -- "
                                f"{type(_mail_err).__name__}: {str(_mail_err)[:120]}")
                if top_pick:
                    _sent_names = morning_email.buy_names(top_pick, [])
                    _wl_in_email = 0
                    # The Watchlist part isn't shown here, so the reach line drops its clause.
                    _reach_fallback_kw = {}
                    _reach_fb_line = cron_reach_lines.email_line(_reach, watchlist_ok=False)
                    if _reach_fb_line is not None:
                        _reach_fallback_kw["scan_reach_line"] = _reach_fb_line
                    subject = morning_email.subject(
                        _sells, _sent_names, sizes_shown=morning_email.sizes_shown(top_pick, []),
                        watchlist_unchecked=True, new_names=[], watchlist_not_shown=True,
                        watch_tickers=_watch, kinds=_wl_kinds)
                    preview = morning_email.preview(
                        _sells, morning_email.buy_rows(top_pick, []),
                        watchlist_unchecked=True, new_since_at=None, new_names=[],
                        watchlist_not_shown=True, watch_tickers=_watch, kinds=_wl_kinds)
                    subject, html = render_daily_action_email(
                        top_pick=top_pick,
                        exit_alerts=exit_alerts,
                        other_picks=other_picks,
                        built_at=payload.get("built_at", today_str),
                        book_drift=payload.get("book_drift"),
                        macro_coverage_expired=payload.get("macro_coverage"),
                        exit_check_unavailable=exit_check_unavailable,
                        budget=_budget_for_email,
                        news_feed=payload.get("news_feed"),
                        watchlist_entries=[],
                        still_ready=None,
                        watchlist_state="render_crashed",
                        # D1 C5: every 📋 name this email isn't showing (the held rows too)
                        unchecked_names=list(dict.fromkeys(
                            morning_email.buy_names(None, _wle_entries)
                            + email_held_list.names(_held_view))),
                        # N4: "although today's budget counts their sizes" is true of the entry names only,
                        # never of a held / unbuilt name (no size is budgeted for it), so the clause is
                        # dropped whenever a held / unbuilt name sits in the same box
                        unchecked_budget_counts=(morning_email.sizes_shown(None, _wle_entries)
                                                 and not email_held_list.names(_held_view)),
                        subject_line=subject,
                        preview_text=preview,
                        new_tags=None,
                        list_label="this email",
                        **{**_unpriced_kw, **_reach_fallback_kw},
                    )
            if html is not None:
                sent = _send_email("morning-action", subject, html)
                # Save dedup state ONLY on a real send — so a transient Resend failure
                # (key present, send errored) is retried by the later DST slot rather
                # than silently suppressed. (Inert/no-key also won't save → harmless.)
                if sent and db.save_alert_state(today_str, fp, _BUY_ROW):
                    _log(f"action state saved (row={_BUY_ROW}, date={today_str}, fp={fp}).")
                if sent:
                    # The names this email carried + its ET time, for the next slot's
                    # NEW SINCE tag. A display aid: a failed write is logged, never fatal.
                    if db.save_alert_state(
                            today_str,
                            morning_email.encode_sent(_sent_names, budget_room.clock_et(now_et)),
                            _MORNING_SENT_ROW):
                        _log(f"morning email names saved (row={_MORNING_SENT_ROW}, "
                             f"date={today_str}, names={','.join(_sent_names)}).")
                    else:
                        _log(f"morning email: names NOT saved (row={_MORNING_SENT_ROW}) — "
                             "a later slot will not tag new names.")
                else:
                    _log("morning email not sent (inert/failed) — state NOT saved (later slot may retry).")
                    failures.append("morning_email_not_delivered -- the morning email (top pick "
                                    "and/or 📋 Watchlist names) was not delivered (send failed, "
                                    "or no API key / address)")

    # U3 (buy-check C4b): a run whose S&P 500 read failed held every buy; that is a
    # failed lane, not a quiet one (red heartbeat + failure email, the news-outage
    # precedent below).
    _tone_fail = _tone_unread_failure(payload)
    if _tone_fail:
        _log(f"TONE UNREAD — {_tone_fail}")
        failures.append(_tone_fail)
    # C4m (owner Q2): an unreadable macro calendar held every buy: a failed lane too.
    # The Watchlist's own run read (`entry_run.macro_available`) counts as well.
    _wle_run = _wle_payload.get("entry_run") if isinstance(_wle_payload, dict) else None
    _macro_fail = macro_read.failure_line(payload.get("entry_context"), _wle_run)
    if _macro_fail:
        _log(f"MACRO UNREAD — {_macro_fail}")
        failures.append(_macro_fail)
    # C5 chunk B (owner QB2): an unreadable trade journal held every buy: a failed lane
    # too. Grow Today's own hold (`diag.entry_hold`) or the Watchlist run's strict read
    # (`entry_run.trades_available`) counts; one line either way.
    _journal_fail = journal_read.failure_line(payload, _wle_run)
    if _journal_fail:
        _log(f"JOURNAL UNREAD — {_journal_fail}")
        failures.append(_journal_fail)
    # WatchlistHeldSetIgnoresBroker B-b: the set of names already held couldn't be built (the holdings
    # or journal unread, or a holdings row with no readable ticker): Grow Today held every buy, a failed
    # lane like the journal hold. A Robinhood leg that couldn't be read is NOT this: the journal set
    # decides and the log line says so.
    _held_fail = broker_held.failure_line(payload)
    if _held_fail:
        _log(f"HELD SET UNREAD — {_held_fail}")
        failures.append(_held_fail)
    # Entry-holds Batch A1: the run's S&P 500 trend (one log line) and, when it couldn't be
    # read, a failed lane too (like the macro calendar). A hold is not a failure, and a
    # trend-held day sends no pick / Watchlist email because its lists are empty (Q4).
    _trend_line = _entry_trend_line(payload)
    if _trend_line:
        _log(_trend_line)
    _trend_fail = trend_hold.failure_line(payload, _wle_run)
    if _trend_fail:
        _log(f"TREND UNREAD — {_trend_fail}")
        failures.append(_trend_fail)
    # ClusterWeightUncapped C3: the run's correlated-group read (one log line every run, plus
    # the held names) and, when it couldn't run, a failed lane too (the tone / macro / journal /
    # trend precedent), on a trend-held day as well. Grow Today's own read or the Watchlist's
    # counts. A firm hold or a no-decision is not a failure.
    _entry_group_log(payload)
    _group_fail = group_cap_surfaces.failure_line(payload, _wle_payload)
    if _group_fail:
        _log(f"GROUP UNREAD — {_group_fail}")
        failures.append(_group_fail)

    # ── Watchlist DB outage ────────────────────────────────────────────────────
    # The Watchlist's own ENTER_NOW email is retired (1c: its names ride the one morning
    # email above, which already went out saying "couldn't be checked" when it had a
    # pick). A db_unavailable verdict is still handled HERE -- after the morning email and
    # the tone / macro / journal / trend failure lines -- through the same outage path.
    if _wle_outage_detail is not None:
        _rc = _handle_db_unavailable("watchlist-entries", now_et, _wle_outage_detail)
        if failures:   # keep an earlier write failure visible (D-M2 review NB-2)
            _LAST_LANE_FAILURE_DETAIL = (f"{_LAST_LANE_FAILURE_DETAIL}; also: "
                                         f"{'; '.join(failures)}")[:300]
        return _rc

    # One news-outage line per lane run however many payloads saw it (D-4); the
    # emails above have already gone out.
    _news_line = _news_feed_check(
        payload.get("news_feed"), (_wle_payload or {}).get("news_feed"))
    if _news_line:
        failures.append(_news_line)
    if failures:
        _LAST_LANE_FAILURE_DETAIL = "; ".join(failures)
        _notify_lane_failure("scan", now_et, failures)
    _log(f"scan done · persisted={n} · morning_sent={sent} · watchlist_in_email={_wl_in_email if sent else 0}"
         + (f" · FAILURES={len(failures)}" if failures else ""))
    return 1 if failures else 0


def _run_intraday(now_et, force: bool) -> int:
    """Mid-morning intraday pullback window (~11:30 ET): fire when a morning
    go-verdict pick has pulled back from its open by PULLBACK_ENTRY_DIP_PCT
    while SPY is NOT in freefall (SPY intraday drop ≤ PULLBACK_SPY_MAX_DOWN).

    Requires scanner_cache to have been written by the earlier _run_scan() step.
    Deduplicates via _INTRADAY_ROW (row 4) so each qualifying name fires at most
    once per day. Inert without RESEND_API_KEY.

    Daily new-position budget: a name already allocated this morning reuses its
    allocation; a NEW name is sized from what is left and written (source
    'intraday'). The email shows the share count for every name it allocates
    (owner decision 2026-10-16, `f331739`), so an allocation always means a size
    was shown, plus the budget status line and a per-entry note. A failed
    allocation write fails the lane (red
    heartbeat) after the email has gone out."""
    global _LAST_LANE_FAILURE_DETAIL
    _LAST_LANE_FAILURE_DETAIL = None
    _id_failures: list[str] = []
    today_str = now_et.date().isoformat()
    if not force:
        if not is_trading_day(now_et.date()):
            _log("intraday: not an ET trading day — skip.")
            return 0
        # Only run after opening volatility has settled (≥ CRON_INTRADAY_START_HOUR_ET).
        # This lane fires via a fixed-UTC dual-slot schedule with no native ET/DST
        # awareness (15:30/16:30 UTC), so this floor also decides WHICH of the two
        # daily firings is the real one — decided with the user 2026-08-25 to lock
        # the real run at ~11:30 ET in both EST and EDT (see constants.py).
        if now_et.hour < CRON_INTRADAY_START_HOUR_ET:
            _log(f"intraday: too early (ET hour {now_et.hour} < {CRON_INTRADAY_START_HOUR_ET}) — skip.")
            return 0

    # Load the scanner_cache written by this morning's _run_scan step.
    cache = db.load_scanner_cache()
    if cache is None:
        # load_scanner_cache() returns None for BOTH "DB offline" and "no scan run yet" —
        # probe before logging so we don't misattribute an outage to a missing scan.
        _detail = _db_unavailable_detail()
        if _detail:
            return _handle_db_unavailable("intraday", now_et, _detail)
        _log("intraday: no scanner_cache available — run scan first.")
        return 0
    scanner_df = cache.get("df")
    if scanner_df is None or (hasattr(scanner_df, "empty") and scanner_df.empty):
        _log("intraday: scanner_cache is empty — skip.")
        return 0
    # Sanity: only use a scan taken at or after today's 09:30 ET open (an earlier
    # session's prices size the wrong picks). The one rule is scan_freshness.decide
    # (beta-gate C3, ScanCacheAnyAge); an unreadable or date-only scanned_at reads
    # as not usable, never as fresh. `force` still bypasses.
    _scan_dec = _scan_freshness.decide(cache, now_et)
    if _scan_dec["state"] != _scan_freshness.STATE_FRESH and not force:
        _scan_at = _scan_dec["scanned_at_et"]
        _log(f"intraday: scanner_cache not usable ({_scan_dec['why']}; scanned "
             f"{_scan_freshness.fmt_dt(_scan_at) if _scan_at else repr(cache.get('scanned_at'))}) — skip.")
        return 0

    # Re-derive go-verdict picks from the cached scan (mirrors what _run_scan does).
    payload = compute_morning_picks(today=now_et.date(), scanner_results=scanner_df)
    for e in payload.get("errors", []):
        _log(f"engine note: {e}")
    _log(payload.get("net_capital_check") or "net capital source=n/a frame=not computed")
    _held_check_log(payload, "intraday")   # WatchlistHeldSetIgnoresBroker B-f: log only
    _log_beta_unread(payload, "picks")   # CronBetaUnreadAppReads step 1: log only
    _log_price_lines(_grow_price_line(payload, "intraday"))   # XcheckGrowTodaySize C2: log only
    _news_line = _news_feed_check(payload.get("news_feed"))
    if _news_line:
        _id_failures.append(_news_line)
    # U3 (buy-check C4b): a held day (the S&P 500 read failed) says so instead of
    # reading like "none pulled back enough", and a failed read reddens the lane.
    _id_diag = payload.get("diag")
    _id_hold = _id_diag.get("entry_hold") if isinstance(_id_diag, dict) else None
    if _id_hold:
        _log(f"intraday: {_entry_hold_text(_id_hold)}")
        _id_tone_fail = _tone_unread_failure(payload)
        if _id_tone_fail:
            _id_failures.append(_id_tone_fail)
    # C4m (owner Q2): an unreadable macro calendar held every pick: a failed lane.
    _id_macro_fail = macro_read.failure_line(payload.get("entry_context"))
    if _id_macro_fail:
        _log(f"MACRO UNREAD — {_id_macro_fail}")
        _id_failures.append(_id_macro_fail)
    # C5 chunk B (owner QB2): an unreadable trade journal held every pick: a failed lane.
    _id_journal_fail = journal_read.failure_line(payload)
    if _id_journal_fail:
        _log(f"JOURNAL UNREAD — {_id_journal_fail}")
        _id_failures.append(_id_journal_fail)
    # WatchlistHeldSetIgnoresBroker B-b: an unbuildable held set held every pick: a failed lane too.
    _id_held_fail = broker_held.failure_line(payload)
    if _id_held_fail:
        _log(f"HELD SET UNREAD — {_id_held_fail}")
        _id_failures.append(_id_held_fail)
    # Entry-holds Batch A1: the run's S&P 500 trend (log line) and an unreadable one is a
    # failed lane, like the macro calendar.
    _id_trend_line = _entry_trend_line(payload)
    if _id_trend_line:
        _log(_id_trend_line)
    _id_trend_fail = trend_hold.failure_line(payload)
    if _id_trend_fail:
        _log(f"TREND UNREAD — {_id_trend_fail}")
        _id_failures.append(_id_trend_fail)
    # ClusterWeightUncapped C3: the run's correlated-group read (log) and an unread one is a
    # failed lane (the intraday lane has no Watchlist payload).
    _entry_group_log(payload)
    _id_group_fail = group_cap_surfaces.failure_line(payload, None)
    if _id_group_fail:
        _log(f"GROUP UNREAD — {_id_group_fail}")
        _id_failures.append(_id_group_fail)
    picks = payload.get("picks", [])
    go_picks = [
        p for p in picks
        if ((p.get("xref") or {}).get("verdict_reconciled") or {}).get("verdict") == "go"
        and p.get("composite_score") is not None
        and str(p.get("ticker") or "").strip()
    ]
    if not go_picks:
        _log("intraday: no go-verdict picks in today's scan — skip.")
        if _id_failures:   # a news outage must still redden the heartbeat
            _LAST_LANE_FAILURE_DETAIL = "; ".join(_id_failures)
            _notify_lane_failure("intraday", now_et, _id_failures)
            return 1
        return 0
    _log(f"intraday: {len(go_picks)} go-verdict pick(s) to check: "
         + ", ".join(str(p.get("ticker")) for p in go_picks))

    # Fetch live intraday prices for the qualifying tickers + SPY.
    from stock_analyzer.intraday_entry import fetch_intraday_prices, compute_intraday_entries
    from stock_analyzer import intraday_entry as _intraday_entry
    from stock_analyzer.constants import PULLBACK_ENTRY_DIP_PCT, PULLBACK_SPY_MAX_DOWN

    pick_tickers = [str(p.get("ticker")).upper() for p in go_picks]
    all_tickers  = pick_tickers + ["SPY"]
    price_data   = fetch_intraday_prices(all_tickers)
    spy_data     = price_data.pop("SPY", None)
    _log(f"intraday: prices fetched for {len(price_data)}/{len(pick_tickers)} pick(s)"
         + (f" · SPY: cur={spy_data.get('current'):.2f} open={spy_data.get('open'):.2f}"
            if spy_data else " · SPY: unavailable"))

    # Check qualifying pullback entries. A pick below its own stop, with no stop,
    # or with no live price is excluded and named (G-35, beta-gate C4); the
    # drop-in-ATRs on each candidate is logged measurement only.
    _id_res  = compute_intraday_entries(go_picks, price_data, spy_data,
                                        PULLBACK_ENTRY_DIP_PCT, PULLBACK_SPY_MAX_DOWN)
    entries  = _id_res["entries"]
    excluded = _id_res["excluded"]
    _log(_intraday_entry.candidates_log_line(_id_res))
    _log(_intraday_entry.excluded_log_line(_id_res))
    # BuyWindowSplit 1b: a name marked "Not buying today" is left out of the email.
    _id_before = len(entries)
    entries = _leave_out_released(entries, _released_today(now_et.date()))
    sent = False
    if not entries and _id_before:
        _log("intraday: every qualifying entry was marked Not buying today — no email.")
    elif not entries:
        _log(f"intraday: no tickers qualify ({_intraday_entry.no_entry_reason(_id_res)}).")
    else:
        _log("intraday pullback entries: "
             + ", ".join(f"{e.get('ticker')} ({e.get('intraday_drop_pct'):+.1f}%)" for e in entries))
        # Dedup: fingerprint on (ticker, date) pairs so the same entry set doesn't
        # re-fire when the cron re-runs (DST dual-slot or FORCE re-test).
        _fp_keys = sorted(f"{str(e.get('ticker')).upper()}:{today_str}" for e in entries)
        fp = hashlib.sha1("|".join(_fp_keys).encode("utf-8")).hexdigest()[:16]
        state = _dedup_state_or_log(_INTRADAY_ROW, "intraday")
        if (state.get("last_emailed_date") == today_str
                and state.get("last_fingerprint") == fp and not force):
            _log(f"intraday: same entries already sent today (fp={fp}) — skip.")
        else:
            spy_drop_pct = None
            if spy_data:
                _sc = spy_data.get("current")
                _so = spy_data.get("open")
                if _sc and _so and _so > 0:
                    spy_drop_pct = round((_sc - _so) / _so * 100, 2)
            # C5b: the entries inherit the go-picks' group / sector stamps (`{**go_pick, ...}`);
            # this lane never computes the Watchlist, so 09:45's Watchlist allocations resolve from
            # their own row stamps. A missing frame or stamp reddens the lane (`room_unknown`).
            _ov_id, _links_id = cap_room.grow_extras(payload)
            # C3b-8b: the 09:45 / 10:45 allocation rows (Watchlist names, a Grow pick that left the
            # lists) are linked into the entries' group room; the entries are Grow's own picks, so
            # `also` is empty. The bundles are the ones this run's Grow Today measured with.
            _id_rb = payload.get("room_bundles")
            _link_spec_id = {"grow": payload.get("grow"), "also": [],
                             "bundles": dict(_id_rb) if isinstance(_id_rb, dict) else {}}
            _id_bud = run_daily_budget(now_et.date(), now_et, payload.get("budget_inputs"),
                                       [("intraday", _e) for _e in entries],
                                       room_frame=payload.get("cap_room_frame"),
                                       known_items=list(picks) + _ov_id,
                                       room_links=_links_id, link_spec=_link_spec_id)
            _id_b = _id_bud["budget"]
            _log(f"intraday budget: state={_id_b.get('state')} left={_id_b.get('left')} "
                 f"written={_id_bud.get('written')}"
                 + (f" · reason={_id_b.get('reason')}" if _id_b.get("reason") else "")
                 + _effective_capital.budget_log_suffix(_id_b)
                 + cap_room.rooms_log_suffix(_id_b.get("rooms"), _id_b.get("room_unknown")))
            if isinstance(_id_bud.get("links_line"), str):
                _log("intraday " + _id_bud["links_line"])
            if _id_bud.get("links_failed"):
                _id_failures.append(f"room_links: {_id_bud['links_failed']} -- every pair read "
                                    "linked (group rooms read the worst case)")
            if _id_bud.get("crashed"):
                _id_failures.append(f"budget: {_id_bud['crashed']}")
            if _id_bud.get("save_failed"):
                _id_failures.append(f"budget_allocations: {_id_bud.get('save_error')}")
            if _id_bud.get("stamps_dropped"):
                _log("intraday budget: the allocation room-stamp columns are missing (DDL not "
                     "applied) -- saved without them")
            _id_room_fail = cap_room.failure_line(_id_b.get("room_unknown"))
            if _id_room_fail:
                _log(f"ROOM UNKNOWN — {_id_room_fail}")
                _id_failures.append(_id_room_fail)
            # IntradayNoUnpricedLine: the same amber line the 09:45 emails carry, from the
            # fit state this run's own compute built; forwarded ONLY when non-empty.
            _id_unpriced_kw = {}
            _id_unpriced = sector_unpriced.email_line(payload.get("fit_state"))
            if _id_unpriced:
                _id_unpriced_kw["book_unpriced_line"] = _id_unpriced
            # Entry-holds A2-3: forwarded only when an entry has a wash-sale note.
            _id_wash = _wash_notes_for_email([e.get("ticker") for e in entries], now_et)
            if _id_wash:
                _id_unpriced_kw["wash_notes"] = _id_wash
            # SectorSetInApp (U2): the failed-read line, forwarded ONLY when there is one.
            # This lane loads no held bundles (cache labels), and reads the holdings itself.
            _id_os_line = _owner_sectors_email_line(now_et, candidates=entries)
            if _id_os_line:
                _id_unpriced_kw["owner_sectors_line"] = _id_os_line
            # WatchlistHeldSetIgnoresBroker B-f: the held footer (this email is already being sent;
            # never in the fingerprint above or any send gate); forwarded ONLY when there is a line.
            _id_held_lines = _held_footer_lines(payload)
            if _id_held_lines:
                _id_unpriced_kw["held_footer_lines"] = _id_held_lines
            subject, html = render_intraday_entry_email(
                entries=entries,
                spy_drop=spy_drop_pct,
                built_at=today_str,
                book_drift=payload.get("book_drift"),
                macro_coverage_expired=payload.get("macro_coverage"),
                budget=_id_b,
                excluded=excluded,
                **_id_unpriced_kw,
            )
            sent = _send_email("intraday-entry", subject, html)
            if sent and db.save_alert_state(today_str, fp, _INTRADAY_ROW):
                _log(f"intraday state saved (row={_INTRADAY_ROW}, date={today_str}, fp={fp}).")
            elif not sent:
                _log("intraday email not sent (inert/failed) — state NOT saved (later slot may retry).")
                _id_failures.append("intraday_email_not_delivered -- the intraday entry email "
                                    "was not delivered (send failed, or no API key / address)")
    _log(f"intraday done · entries={len(entries)} · sent={sent}"
         + (f" · FAILURES={len(_id_failures)}" if _id_failures else ""))
    if _id_failures:
        _LAST_LANE_FAILURE_DETAIL = "; ".join(_id_failures)
        _notify_lane_failure("intraday", now_et, _id_failures)
        return 1
    return 0


def _run_thesis(now_et, force: bool) -> int:
    """Sunday evening: AI thesis review for all open positions with a user thesis.
    One LLM call per position. Inert without ANTHROPIC_API_KEY."""
    # 2026-10-11 audit D-M2: a failed save_thesis_review used to be log-only
    # (a paid LLM review lost while the lane returned 0). Now it fails the
    # lane. NB main()'s thesis wrapper treats a sub-job's non-zero return as
    # an outage that already emailed, so this function sends its own
    # failure email -- otherwise the heartbeat would go red with no message.
    global _LAST_LANE_FAILURE_DETAIL
    _LAST_LANE_FAILURE_DETAIL = None
    if not force and now_et.weekday() != 6:   # 6 = Sunday
        _log("thesis: not Sunday — skip.")
        return 0

    api_key = llm.resolve_anthropic_key()
    if not api_key:
        _log("thesis: INERT — no ANTHROPIC_API_KEY set. Add it to Railway → Variables to activate.")
        return 0

    from stock_analyzer import thesis_advisor as _ta
    from stock_analyzer import thesis_review_status as _thesis_review_status
    from stock_analyzer.headless_alert_engine import _build_context

    # Load open positions via the shared headless data-prep path
    today = now_et.date()
    try:
        ctx = _build_context(today)
    except Exception as e:
        _log(f"thesis: _build_context failed — {str(e)[:120]}")
        # A blind run, not a quiet one (owner decision 2026-10-12, D-M2
        # review NB-8): the weekly review simply didn't happen.
        _LAST_LANE_FAILURE_DETAIL = f"thesis_blind: _build_context raised {str(e)[:160]}"
        _notify_failure("thesis", _LAST_LANE_FAILURE_DETAIL)
        return 1

    if not ctx.get("ok"):
        # _build_context sets reason="db_unavailable" when holdings can't be read —
        # treat that as an outage (email owner) rather than a silent skip.
        if ctx.get("reason") == "db_unavailable":
            return _handle_db_unavailable(
                "thesis", now_et,
                "; ".join(ctx.get("errors", [])) or "holdings unreadable")
        _log(f"thesis: context load failed — {'; '.join(ctx.get('errors', []))}")
        # `no_holdings` is a real empty book (nothing to review, stay quiet);
        # a price outage means the review couldn't run.
        if ctx.get("reason") in ("no_bundles", "empty_port_df"):
            _LAST_LANE_FAILURE_DETAIL = (f"thesis_blind: price outage ({ctx.get('reason')}) "
                                         f"-- weekly thesis review did not run")
            _notify_failure("thesis", _LAST_LANE_FAILURE_DETAIL)
            return 1
        return 0

    held_data   = ctx.get("held_data", {})
    _thesis_port_df = ctx.get("port_df")
    open_tickers = set(held_data.keys())

    # Load trades and find BUYs with a thesis for open positions
    trades_df = db.load_trades()
    if trades_df.empty or "user_thesis" not in trades_df.columns:
        _log("thesis: no trades with user_thesis found — add theses via Trade Journal.")
        return 0

    import pandas as _pd_cr
    from stock_analyzer import thesis_episode as _te
    # N1 C2 (ThesisRebuyOldThesis, owner RA-4 option A 2026-12-18): a held name is
    # reviewed only against a thesis written for its CURRENT holding episode (since
    # the last full exit). A re-bought name with no thesis on the new buy drops out
    # (named in the coverage log below); it is never reviewed against the old one.
    _hd = ctx.get("holdings_df")
    _held_cov = (
        [str(t).strip().upper() for t in _hd["Ticker"].tolist() if str(t).strip()]
        if _hd is not None and not _hd.empty and "Ticker" in _hd.columns else [])
    # None (holdings unreadable) -> no shares for any name -> every episode "unknown"
    _ep_shares = _te.held_shares_map(_hd)
    if _ep_shares is None:
        _ep_shares = {}
    _episodes = {
        _t: _te.episode_thesis(_t, trades_df, _ep_shares.get(_t))
        for _t in sorted(set(_held_cov) | set(open_tickers))
    }
    _thesis_candidates = trades_df[
        (trades_df["action"] == "BUY") &
        (trades_df["user_thesis"].notna()) &
        (trades_df["user_thesis"].astype(str).str.strip() != "") &
        (trades_df["ticker"].astype(str).str.upper().isin(open_tickers))
    ].copy()
    _n_thesis_buys_held = len(_thesis_candidates)   # thesis BUYs of held names, any episode
    _ep_keep = _pd_cr.Series(False, index=_thesis_candidates.index)
    _cand_tk = _thesis_candidates["ticker"].astype(str).str.upper()
    _cand_th = _thesis_candidates["user_thesis"].astype(str).str.strip()
    _cand_ts = _thesis_candidates["traded_at"].astype(str)
    for _t, _er in _episodes.items():
        if _er["status"] == "ok":
            _ep_keep |= ((_cand_tk == _t) & (_cand_th == _er["thesis"])
                         & (_cand_ts == str(_er["traded_at"])))
    _thesis_candidates = _thesis_candidates[_ep_keep].copy()
    _thesis_candidates["_sort_ts"] = _pd_cr.to_datetime(
        _thesis_candidates["traded_at"], errors="coerce", utc=True, format="ISO8601"
    )
    buys_with_thesis = (
        _thesis_candidates
        .sort_values("_sort_ts", ascending=False)
        .drop(columns=["_sort_ts"])
        .drop_duplicates(subset="ticker")
    )

    # Coverage log (ThesisReviewStuckOct11): which held names this run could NOT
    # review, and why -- a name with no thesis on any BUY, or whose price bundle
    # failed to load, otherwise simply never shows up. Log-only; a failure here
    # must never change the lane's rc.
    try:
        _thesis_cov = [t for t, r in _episodes.items() if r["status"] == "ok"]
        _cov = _thesis_review_status.lane_coverage(
            _held_cov, list(open_tickers), _thesis_cov, ctx.get("errors", []))
        # lane_coverage's no_thesis = held names with no thesis for THIS holding;
        # split off the ones that had a thesis in the past / couldn't be checked.
        _eps_none = {t: r for t, r in _episodes.items()
                     if r["status"] == "none_this_episode" and r.get("prior")}
        _eps_unknown = sorted(t for t, r in _episodes.items()
                              if r["status"] == "unknown")
        _never = [t for t in _cov["no_thesis"]
                  if t not in _eps_none and t not in _eps_unknown]
        if _never:
            _log("thesis: held, no thesis on any BUY (not reviewed): "
                 + ", ".join(_never))
        if _eps_none:
            _log("thesis: held, no thesis for this holding (not reviewed): "
                 + ", ".join(f"{t} ({_te.prior_short(r['prior'])})"
                             for t, r in sorted(_eps_none.items())))
        if _eps_unknown:
            _log("thesis: held, couldn't check which thesis belongs to this "
                 "holding (not reviewed): " + ", ".join(_eps_unknown))
        if _cov["bundle_failed"]:
            _log("thesis: held with a thesis, price data failed (not reviewed): "
                 + "; ".join(f"{t} [{why}]" for t, why in _cov["bundle_failed"]))
        if _cov["other_errors"]:
            _log(f"thesis: context notes ({len(_cov['other_errors'])}): "
                 + "; ".join(_cov["other_errors"])[:300])
    except Exception:  # noqa: BLE001 - a log line must never change the lane's rc
        _log("thesis: coverage log FAILED — continuing")

    if buys_with_thesis.empty:
        if _n_thesis_buys_held:
            # Thesis BUYs exist for held names, but none belongs to a current holding
            # (a re-bought name, or an episode that couldn't be placed): not "no thesis yet".
            _log("thesis: no held name has a thesis for its current holding — skip.")
        else:
            _log("thesis: no open positions have a user thesis yet — skip.")
        return 0

    # Idempotency guard (2026-09-29 fix) -- see thesis_advisor.already_reviewed_today's
    # own docstring for the live production finding that motivated this: this
    # lane can fire more than once on the same Sunday with nothing to stop
    # it, and every extra firing silently paid for a second LLM call and
    # wrote a second near-identical row per position. One read, reused for
    # every candidate below rather than one query per ticker.
    _existing_reviews = db.load_thesis_reviews()
    _already_done = [
        t for t in buys_with_thesis["ticker"].astype(str).str.upper().tolist()
        if _ta.already_reviewed_today(t, _existing_reviews, today)
    ]
    if _already_done:
        _log(f"thesis: {len(_already_done)} position(s) already reviewed today, "
             f"skipping (duplicate lane firing?): {', '.join(_already_done)}")
        buys_with_thesis = buys_with_thesis[
            ~buys_with_thesis["ticker"].astype(str).str.upper().isin(_already_done)
        ]
    if buys_with_thesis.empty:
        _log("thesis: all open positions with a thesis were already reviewed today — skip.")
        return 0

    _log(f"thesis: reviewing {len(buys_with_thesis)} position(s): "
         + ", ".join(buys_with_thesis["ticker"].astype(str).str.upper()))

    # Chunk B evidence-snapshot capture: today's erosion score/label for
    # every candidate in ONE round-trip (batch loader), not one call per
    # ticker — mirrors the existing Home "Thesis Under Pressure" batching
    # precedent (audit H9). Never raises; a missing/failed lookup degrades
    # to {} and every ticker's own snapshot below reads None for
    # erosion_score/erosion_label independently — one ticker's miss can
    # never affect another's.
    _snapshot_erosion = db.load_thesis_erosion_cache_batch(
        buys_with_thesis["ticker"].astype(str).str.upper().tolist(), str(today)
    )

    # Build positions list for batch review
    positions = []
    snapshot_map: dict = {}
    _no_evidence: list = []
    for _, row in buys_with_thesis.iterrows():
        ticker = str(row["ticker"]).upper()
        # Bundle evidence via the shared extractor (same path as the app's
        # on-demand review) — reads financials/df/headlines, not indicators/
        # revenue_growth/news, so the weekly review actually sees current data.
        ev = _ta.bundle_evidence(held_data.get(ticker, {}))
        # R6 C6 (Batch5aTidy): no evidence loaded (every leg None / NaN, no headlines)
        # = no review and no save, the same refusal as the app's on-demand
        # Re-evaluate. A verdict built from nothing is not a review.
        if _ta.evidence_is_empty(ev):
            _log(f"thesis review: {ticker} skipped — no evidence loaded (no review, no save)")
            _no_evidence.append(ticker)
            continue
        # Enrich with newest saved analyst coverage (if any)
        _cov_cron = db.load_analyst_coverage(ticker=ticker, limit=1)
        _ac_cons_cron: dict = {}
        if not _cov_cron.empty:
            _acr_cron = _cov_cron.iloc[0]
            def _pj_cron(v):    # defensive jsonb parse
                import json as _cj
                if isinstance(v, str):
                    try:
                        return _cj.loads(v)
                    except Exception:
                        return []
                return v or []
            _ac_cons_cron = {
                "consensus_rating": _acr_cron.get("consensus_rating"),
                "avg_pt":           _acr_cron.get("avg_pt"),
                "n_firms":          len(_pj_cron(_acr_cron.get("analysts"))),
                "as_of":            str(_acr_cron.get("article_date")),
                "thesis":           _pj_cron(_acr_cron.get("thesis")),
            }
        positions.append({
            "ticker":      ticker,
            # TJDate C3b: the BUY's ET date (the UTC [:10] slice dated a fill
            # after ~19:00 ET one day late); ET today when unreadable, the same
            # fallback as the app's Thesis Review save paths.
            "trade_date":  (trade_time.et_trade_date(row.get("traded_at")) or today).isoformat(),
            "user_thesis": str(row["user_thesis"]),
            "inputs":      _ta.build_review_inputs(
                technical=ev["technical"],
                fundamentals=ev["fundamentals"],
                news_headlines=ev["news_headlines"],
                analyst_consensus=_ac_cons_cron,
                as_of=today.isoformat(),
                earnings=_ta.earnings_view(held_data.get(ticker, {}), today),
            ),
        })

        # Chunk B evidence-snapshot capture (raw capture only — no diff
        # logic here; Chunk C, separately built and reviewed, reads this
        # back later). pt_signal and regime are deliberately left None in
        # this cron lane: detect_pt_cut needs its own
        # load_analyst_target_snapshots() fetch per ticker, and this lane
        # has no live macro-regime computation reachable from
        # headless_alert_engine._build_context — adding either would add
        # new I/O cost/risk to a live protective cron lane for a Chunk-B
        # nice-to-have snapshot field, out of scope for this chunk.
        _erosion_row = _snapshot_erosion.get(ticker)
        if _erosion_row is None:
            # A missing ticker here already means "no scored row today" per
            # load_thesis_erosion_cache_batch's own contract (which itself
            # collapses "offline" and "nothing to report" into the same {}
            # at the batch level -- see that function's docstring). An
            # explicit `is None` check here (not `or {}`) avoids the
            # OFFLINE_SENTINEL_COLLAPSE antipattern shape while preserving
            # identical behavior -- this ticker's erosion fields correctly
            # read as unknown/None below, independent of every other
            # ticker's own lookup.
            _erosion_row = {}
        # 2026-10-02 review M9: held_data[ticker]["total"] is the raw
        # pre-resolution bundle score (load_bundle's own output) -- it does
        # NOT go through portfolio.build_portfolio_df's withhold/ETF
        # resolution, so a withheld holding's fabricated neutral-50 (or an
        # ETF's stock-pillar-shaped total) could persist into this snapshot
        # and later disagree with the app-written snapshot (app.py ~40270),
        # which reads the resolved port_df["Score"] instead. Resolve from
        # the SAME port_df _build_context already returned, NaN-safe exactly
        # like the app-side producer, so cron and app can never disagree.
        _composite = None
        if _thesis_port_df is not None and not _thesis_port_df.empty:
            _comp_row = _thesis_port_df[_thesis_port_df["Ticker"] == ticker]
            if not _comp_row.empty:
                _comp_raw = _comp_row.iloc[0].get("Score")
                _composite = None if _pd_cr.isna(_comp_raw) else float(_comp_raw)
        snapshot_map[ticker] = _ta.build_snapshot(
            evidence=ev,
            composite=_composite,
            erosion_score=_erosion_row.get("erosion_score"),
            erosion_label=_erosion_row.get("erosion_label"),
            pt_signal=None,
            analyst_latest=(
                {"latest_article_date": _ac_cons_cron.get("as_of"),
                 "consensus_rating": _ac_cons_cron.get("consensus_rating")}
                if _ac_cons_cron else None
            ),
            regime=None,
        )

    if _no_evidence:
        _log(f"thesis: skipped {len(_no_evidence)} position(s) with no evidence: "
             + ", ".join(_no_evidence))
    if not positions:
        # Every candidate had no evidence: the weekly review did not happen. A blind
        # run, never a healthy one (same path as `thesis_blind` above: main()'s thesis
        # wrapper treats a non-zero return as already emailed, so email here).
        _LAST_LANE_FAILURE_DETAIL = (f"thesis_blind: no evidence loaded for any of "
                                     f"{len(_no_evidence)} position(s), 0 reviews")
        _notify_failure("thesis", _LAST_LANE_FAILURE_DETAIL)
        _log("thesis done · reviewed=0 · saved=0 · NO EVIDENCE FOR ANY POSITION")
        return 1

    _dropped: list = []
    results = _ta.run_batch_review(positions, api_key=api_key, dropped=_dropped)
    _log(f"thesis: LLM returned {len(results)} review(s).")
    if _dropped:
        # Which names the LLM layer dropped, and why (log-only: the partial-drop
        # rule below is unchanged -- a partial drop is not saved and the lane
        # stays green).
        _log("thesis: review dropped (not saved; lane stays green): "
             + "; ".join(f"{t} [{why}]" for t, why in _dropped))

    saved = 0
    for rec in results:
        rec["evidence_snapshot"] = snapshot_map.get(rec["ticker"])
        if db.save_thesis_review(rec):
            saved += 1
            _log(f"  {rec['ticker']}: {rec['status']} — saved.")
        else:
            _log(f"  {rec['ticker']}: {rec['status']} — save FAILED (DB offline?).")

    _failed = len(results) - saved
    # run_batch_review drops a position whose LLM call failed, so zero
    # results for a non-empty batch means NO review happened at all (owner
    # decision 2026-10-12, D-M2 review NB-8). A partial drop is logged above
    # by count but does not fail the run.
    _all_llm_failed = bool(positions) and not results
    if _all_llm_failed:
        _LAST_LANE_FAILURE_DETAIL = (f"thesis_blind: every LLM review call failed "
                                     f"({len(positions)} position(s), 0 reviews)")
        _notify_failure("thesis", _LAST_LANE_FAILURE_DETAIL)
    elif _failed:
        _LAST_LANE_FAILURE_DETAIL = (f"thesis_reviews: {_failed} of {len(results)} "
                                     f"paid review(s) not saved")
        _notify_failure("thesis", _LAST_LANE_FAILURE_DETAIL)
    _log(f"thesis done · reviewed={len(results)} · saved={saved}"
         + (f" · FAILED={_failed}" if _failed else "")
         + (" · ALL LLM CALLS FAILED" if _all_llm_failed else ""))
    return 1 if (_failed or _all_llm_failed) else 0


def _run_debrief(now_et, force: bool) -> int:
    """Sunday evening: generate weekly portfolio debrief via LLM and email it.
    Runs after thesis reviews in the same Sunday cron slot. Numbers come from the
    period_attribution engine (the same figures as 📄 Reports → Performance Review → Last
    week); the lane runs whenever the engine's inputs are readable -- there is no
    minimum-snapshot-days floor."""
    global _LAST_LANE_FAILURE_DETAIL
    if not force and now_et.weekday() != 6:   # 6 = Sunday
        _log("debrief: not Sunday — skip.")
        return 0

    api_key = llm.resolve_anthropic_key()
    if not api_key:
        _log("debrief: INERT — no ANTHROPIC_API_KEY set.")
        return 0

    from stock_analyzer import debrief_advisor as _da
    from stock_analyzer import debrief_entry_calls as _dec
    from stock_analyzer import debrief_standing as _ds
    from stock_analyzer import notify as _notify
    from stock_analyzer import period_attribution as _pa
    from stock_analyzer import period_inputs as _pi
    from stock_analyzer import thesis_review_status as _thesis_review_status
    from stock_analyzer.constants import LEVERAGE_LIMIT_X

    # N1 pre-step: repair stale PAST account_daily_snapshots rows (a Friday fill
    # confirmed on Saturday) before the engine reads them. Never stops the
    # debrief: a problem only flips the heartbeat at the final return.
    _repair_pending = None     # fingerprint to save once a failure email is delivered (C6b)
    try:
        _repair_res = _acct_autorepair.run_auto_repair(
            db, now_et.date(), now_et,
            lookback_days=ACCOUNT_SNAPSHOT_REPAIR_LOOKBACK_DAYS)
        _log(_acct_autorepair.summary_line(_repair_res))
        _repair_failures, _repair_pending = _repair_failure_lines(_repair_res, now_et)
    except Exception as e:  # noqa: BLE001
        _log(f"account_snapshot_repair FAILED — {str(e)[:120]} — continuing.")
        _repair_failures = [f"account_snapshot_repair: {str(e)[:120]}"]

    def _notify_debrief_failure(detail):
        """Every failure detail below carries `_repair_failures`, so a delivered
        email is also the delivered refusal alarm: only then save its fingerprint."""
        if _notify_failure("debrief", detail):
            _commit_repair_fingerprint(_repair_pending, now_et)

    # The last completed Mon-Sun week; a `force` retry on a different calendar day
    # must land on the SAME week_ending as the original run (resolve_period's
    # last_week ends on the most recent Sunday on or before today -- the same
    # formula as market_time.most_recent_sunday).
    week_start, week_ending = _pa.resolve_period("last_week", now_et.date())

    inputs = _pi.load_engine_inputs(db, week_start, week_ending)
    _offline = [k for k in ("trades_df", "account_snapshots_df", "daily_snapshots_df")
                if inputs.get(k) is None]
    if _offline:
        # A None read is a failed read, never "nothing happened": probe whether
        # the whole DB is down (outage email) or just these reads failed.
        _detail = _db_unavailable_detail()
        if _detail:
            return _handle_db_unavailable("debrief", now_et, _detail)
        _LAST_LANE_FAILURE_DETAIL = f"debrief_inputs_offline: {', '.join(_offline)}"
        _log(f"debrief: engine inputs unreadable ({', '.join(_offline)}) — no debrief written.")
        if _repair_failures:     # N1 C5: keep the repair problem visible too
            _LAST_LANE_FAILURE_DETAIL += "; " + "; ".join(_repair_failures)
        _notify_debrief_failure(_LAST_LANE_FAILURE_DETAIL)
        return 1

    # Thesis reviews feed the "BROKEN thesis" line. A failed read (None) must
    # not collapse to "no broken theses" in a saved, emailed debrief.
    try:
        reviews_df = db.load_thesis_reviews_or_none()
    except Exception:
        reviews_df = None
    if reviews_df is None:
        _detail = _db_unavailable_detail()
        if _detail:
            return _handle_db_unavailable("debrief", now_et, _detail)
        _LAST_LANE_FAILURE_DETAIL = "debrief_inputs_offline: thesis_reviews"
        _log("debrief: thesis reviews unreadable — no debrief written.")
        if _repair_failures:     # N1 C5: keep the repair problem visible too
            _LAST_LANE_FAILURE_DETAIL += "; " + "; ".join(_repair_failures)
        _notify_debrief_failure(_LAST_LANE_FAILURE_DETAIL)
        return 1
    held = None
    _holdings_df = None
    try:
        _holdings_df = db.load_holdings_or_none()
        if _holdings_df is not None:
            held = {str(t).upper() for t in _holdings_df["Ticker"]}
    except Exception:
        held = None
    if held is None:
        _log("debrief: holdings lookup failed — broken-thesis list not "
             "limited to current holdings.")
    # BROKEN theses: latest review per ticker, current holdings only. None =
    # the reviews frame had no usable shape: same as an unreadable read.
    # N1 C2b (rule C): reviews written for an EARLIER position of a re-bought name are
    # scoped out first, from the SAME trades read the debrief engine uses and the
    # holdings read above. A scope that can't be built = None = unscoped.
    _reviews_scoped = reviews_df
    try:
        from stock_analyzer import thesis_episode as _te_wd
        _reviews_scoped = _thesis_review_status.scope_to_holding(
            reviews_df, _te_wd.review_scope(inputs["trades_df"], _holdings_df))
    except Exception as e:  # noqa: BLE001 - unscoped is the safe fallback
        _log(f"debrief: thesis review scoping failed ({str(e)[:80]}) — unscoped.")
    broken_theses = _thesis_review_status.debrief_broken(_reviews_scoped, held)
    if broken_theses is None:
        _LAST_LANE_FAILURE_DETAIL = "debrief_inputs_offline: thesis_reviews"
        _log("debrief: thesis reviews unusable (missing columns) — no debrief written.")
        if _repair_failures:     # N1 C5: keep the repair problem visible too
            _LAST_LANE_FAILURE_DETAIL += "; " + "; ".join(_repair_failures)
        _notify_debrief_failure(_LAST_LANE_FAILURE_DETAIL)
        return 1

    # Load recommendations for the week. DebRecs: the _or_none read, because the
    # lenient db.load_recommendations() returns an EMPTY frame on a failed read and
    # the saved debrief then said "No actionable signals were surfaced this week."
    # None is passed on as recs_unavailable (disclosed in the debrief, lane failure).
    # The load reaches back to `recs_load_start(week_start)` (the earliest call whose
    # decision window still reaches this week, and last week's calls) so a call that
    # was still open at last Sunday is carried over and judged; calls after
    # `week_ending` are never loaded (acted-rule C3).
    _recs_from = _dec.recs_load_start(week_start)
    _log(f"debrief: recommendations lookback starts {_recs_from} "
         f"(week {week_start} to {week_ending}).")
    recs_df   = db.load_recommendations_or_none(start_date=_recs_from, end_date=week_ending)
    recs_unavailable = recs_df is None
    if recs_unavailable:
        _log("debrief: recommendations lookup failed — this week's debrief will "
             "disclose its entry-signal section as unavailable (this is NOT a "
             "genuinely quiet week; check DB connectivity).")
        _repair_failures = list(_repair_failures) + [
            "debrief: recommendations unreadable — entry signals disclosed as unavailable"]
    trades_df = inputs["trades_df"]
    # The gate-suppression ledger, read only to tell an Enter Now call the app held
    # later the same day ("withdrawn") from one the owner skipped. A failed read
    # (None) claims no withdrawn call: those calls then read as before, and the
    # debrief still goes out (not a lane failure).
    gate_suppressions = db.load_gate_suppressions()
    if gate_suppressions is None:
        _log("debrief: gate_suppressions lookup failed — Enter Now calls the app held "
             "later the same day are judged as before (no 'withdrawn' claim this week).")
    # Full recommendation history for behavioral fingerprint patterns (all-time).
    # Optional enrichment (build_debrief_package handles None), so a failed read
    # is logged but is not a lane failure.
    all_recs_df = db.load_recommendations_or_none()
    if all_recs_df is None:
        _log("debrief: full recommendation history lookup failed — the "
             "behavioural-pattern block falls back to this week's "
             "recommendations only (or is skipped if those failed too).")
    # Protective (WATCH/TRIM/EXIT) signals for the week — the symmetric
    # counterpart to recs_df above. days_back=10 comfortably covers the
    # 7-day window; build_debrief_package does the exact date filtering.
    # Uses load_exit_signals_or_none() (the lenient load_exit_signals() returns an
    # empty frame on a failed read, which would read as a quiet week). Deb: a None
    # read is passed on as exit_signals_unavailable, so the saved / emailed debrief
    # SAYS its protective section is missing, and the lane reports a failure
    # (heartbeat + notification). The debrief itself still saves and sends,
    # degraded and disclosed -- never blocked.
    # R7 C6: reach EXIT_SIGNAL_ACT_WINDOW_DAYS further back so a sale early in the
    # week can be checked against the signals before it (exit_signals_covered_from
    # below tells the package how far the frame reaches).
    exit_signals_df = db.load_exit_signals_or_none(
        days_back=_da.exit_signal_days_back(now_et.date(), week_start))
    exit_signals_unavailable = exit_signals_df is None
    if exit_signals_unavailable:
        _log("debrief: exit_signals lookup failed — this week's debrief will "
             "disclose its protective-signal section as unavailable (this is "
             "NOT a genuinely quiet week; check DB connectivity).")
        # rides the same failure list every later return path already appends,
        # so the heartbeat flips and the one failure email names it
        _repair_failures = list(_repair_failures) + [
            "debrief: exit_signals unreadable — protective section disclosed as unavailable"]

    # Trim / concentration / add cards (rec_events), read only by the "trades made
    # without an app signal" check: a sale one of those cards asked for is not
    # unprompted. None = unreadable -> the debrief says it couldn't check against
    # the cards (never a claim), and the lane reports it like the other inputs.
    rec_events = db.load_rec_events()
    if rec_events is None:
        _log("debrief: rec_events lookup failed — trades are not checked against "
             "the trim / add cards this week (disclosed in the debrief).")
        _repair_failures = list(_repair_failures) + [
            "debrief: rec_events unreadable — trade-vs-card check disclosed as unavailable"]

    # SPY closes by date -- same provider path as Reports' _cached_spy("2y")
    # (data.fetch_spy); None on any failure so the account result stays
    # independent of an SPY outage (SPY just reads as unknown).
    spy_by_date = None
    try:
        from stock_analyzer.data import fetch_spy
        spy_by_date = _pi.spy_closes_by_date(fetch_spy("2y"))
    except Exception:
        spy_by_date = None

    core = _pi.compute_period_core(
        inputs, week_start, week_ending,
        spy_prices_by_date=spy_by_date, leverage_limit=LEVERAGE_LIMIT_X,
    )

    # Batch 1b C2a: the reads behind section 4 (the app's standing sell decisions) and the
    # Patterns verdict. A read that fails is None (never an empty stand-in): the debrief
    # still saves and sends, section 4 says "No decision" for what could not be read, and
    # the lane reports it like the other unavailable inputs. A crash = not supplied.
    try:
        _standing = _ds.load_inputs(db, trades_df, inputs["daily_snapshots_df"],
                                    week_start, week_ending)
        _standing_unread = [k for k in ("sightings", "carry", "manual", "holdings",
                                        "closes", "track") if _standing.get(k) is None]
        if _standing_unread:
            _log("debrief: standing sell decisions could not read "
                 f"{', '.join(_standing_unread)} — disclosed as No decision in section 4.")
            _repair_failures = list(_repair_failures) + [
                f"debrief_standing: {', '.join(_standing_unread)} unread"]
    except Exception as _se:  # noqa: BLE001
        _standing = None
        _log(f"debrief: standing sell decisions failed ({type(_se).__name__}) — section 4 "
             "says it was generated without the protective check.")
        _repair_failures = list(_repair_failures) + [
            f"debrief_standing: failed ({type(_se).__name__}) — section 4 not supplied"]

    # Build data package and call LLM
    package = _da.build_debrief_package(
        week_ending   = week_ending,
        core          = core,
        recs_df       = recs_df,
        trades_df     = trades_df,
        broken_theses = broken_theses,
        all_recs_df   = all_recs_df,
        exit_signals_df = exit_signals_df,
        exit_signals_unavailable = exit_signals_unavailable,
        recs_unavailable = recs_unavailable,
        suppressions  = gate_suppressions,
        unprompted_check = True,
        exit_signals_from = _da.exit_signals_covered_from(week_start),
        rec_events    = rec_events,
        standing_inputs = _standing,
    )
    if (isinstance(package.get("standing"), dict)
            and package["standing"].get("kind") == "error"):
        # the decision itself failed: section 4 prints the fallback line, so the lane is red
        _log("debrief: standing sell decisions could not be built — fallback line in section 4.")
        _repair_failures = list(_repair_failures) + ["debrief_standing: decision failed"]
    _unp = package.get("unprompted")
    if isinstance(_unp, dict) and _unp.get("failed"):
        # the check itself raised (not a read): disclosed in the debrief, lane red
        _log("debrief: the unprompted-trade check failed; disclosed in the debrief.")
        _repair_failures = list(_repair_failures) + [
            "debrief: trade-vs-signal check failed — disclosed as unavailable"]
    if package.get("recs_status") == "unavailable" and not recs_unavailable:
        # the read worked but the entry-call module failed (or the frame was unusable):
        # the debrief still goes out disclosed, and the lane goes red like any other
        # unavailable input (same list the later failure paths and the heartbeat use)
        _log(f"debrief: entry-call module failed ({package.get('entry_error') or 'unusable recs frame'}); "
             "entry signals not judged")
        _repair_failures = list(_repair_failures) + [
            "debrief: entry-call check failed — entry signals disclosed as unavailable"]
    _log(f"debrief: result_status={package.get('result_status')} · "
         f"recs loaded (from lookback)={'unreadable' if recs_unavailable else len(recs_df)} · "
         f"account={package.get('performance_pct')} · SPY={package.get('spy_pct')}")

    result = _da.generate_debrief(package, api_key)
    if result is None:
        # A paid generation that produced nothing is a failed lane, not a quiet
        # one (mirrors the thesis lane's D-M2 contract): flip the return code and
        # the heartbeat instead of a green 0.
        _LAST_LANE_FAILURE_DETAIL = ("debrief_blind: no debrief generated "
                                     + ("(LLM call failed)" if package.get("narratable")
                                        else "(engine result not narratable)"))
        _log(f"debrief: {_LAST_LANE_FAILURE_DETAIL}")
        if _repair_failures:     # N1 C5: keep the repair problem visible too
            _LAST_LANE_FAILURE_DETAIL += "; " + "; ".join(_repair_failures)
        _notify_debrief_failure(_LAST_LANE_FAILURE_DETAIL)
        return 1

    # Prior week's debrief, for the email's week-over-week alpha trend — loaded
    # BEFORE this week's save below, so it can't accidentally read back the row
    # this run is about to write. Deterministic delta computed in notify.py, not
    # narrated by the LLM (arithmetic belongs in code, not in a text generation).
    prior_debrief = None
    try:
        _prior_df = db.load_weekly_debriefs(limit=1)
        if _prior_df is not None and not _prior_df.empty:
            _prior_row = _prior_df.iloc[0]
            if str(_prior_row.get("week_ending")) != str(result["week_ending"]):
                prior_debrief = _prior_row.to_dict()
    except Exception as _pe:
        _log(f"debrief: prior-week lookup failed — {str(_pe)[:80]} — trend line omitted.")

    saved = db.save_weekly_debrief(result)
    _log(f"debrief: saved={saved} · week_ending={result['week_ending']} · "
         f"perf={result.get('performance_pct')} · alpha={result.get('alpha_pct')}")

    # Email
    resend_key = os.environ.get("RESEND_API_KEY", "").strip()
    email_to   = os.environ.get("ALERT_EMAIL_TO", "").strip()
    email_from = os.environ.get("ALERT_EMAIL_FROM", "").strip()
    if resend_key and email_to and email_from:
        # Account scorecard block (docs/plans/account-scorecard.md C3): its own
        # longer-window reads via the loader the Summary card shares -- the week-scoped
        # `inputs` above must not be reused. `spy_by_date` is the same 2y SPY
        # closes dict (not week-scoped). Any failure -> no block, never blocks the email.
        scorecard_lines = None
        try:
            from stock_analyzer import scorecard as _scorecard
            from stock_analyzer import scorecard_inputs as _scorecard_inputs
            _sc_since, _sc_lev, _sc_tax = _scorecard_inputs.compute(
                db, now_et.date(), spy_by_date)
            scorecard_lines = _scorecard.email_lines(_sc_since, _sc_lev, _sc_tax)
            _log(f"debrief: scorecard since={_sc_since.get('state')} "
                 f"lev={_sc_lev.get('state')} tax={_sc_tax.get('state')}")
        except Exception as _sce:  # noqa: BLE001
            scorecard_lines = None
            _log(f"debrief: scorecard skipped — {type(_sce).__name__}")
        html    = _notify.render_debrief_email(
            result, prior=prior_debrief, period=package,
            scorecard_lines=scorecard_lines,
        )
        subject = f"DRISHTA Weekly Debrief — week of {result['week_ending']}"
        ok, detail = _notify.send_email_resend(
            api_key=resend_key, sender=email_from, to=email_to,
            subject=subject, html=html,
        )
        _log(f"debrief: email {'sent' if ok else 'FAILED'}" + (f" — {detail}" if detail else ""))
        if ok:
            try:
                db._client().table("weekly_debriefs").update(
                    {"email_sent": True, "email_sent_at": now_et.isoformat()}
                ).eq("week_ending", str(result["week_ending"])).execute()
            except Exception:
                pass
    else:
        _log("debrief: no Resend credentials — debrief saved but not emailed.")

    if not saved:
        # weekly_debriefs has no freshness check, so an unsaved debrief (e.g. the
        # metrics_version column missing) would otherwise leave a green heartbeat.
        _LAST_LANE_FAILURE_DETAIL = ("weekly_debriefs: save failed "
                                     "(metrics_version / decision_sections_version column "
                                     "missing? apply the DDL)")
        if _repair_failures:     # N1 C5: keep the repair problem visible too
            _LAST_LANE_FAILURE_DETAIL += "; " + "; ".join(_repair_failures)
        _notify_debrief_failure(_LAST_LANE_FAILURE_DETAIL)
        return 1
    if _repair_failures:
        _LAST_LANE_FAILURE_DETAIL = ("debrief saved; "
                                     + "; ".join(_repair_failures))
        _notify_debrief_failure(_LAST_LANE_FAILURE_DETAIL)
        return 1
    return 0


def _run_monthly_report(now_et, force: bool) -> int:
    """First Sunday of the month: generate the monthly Decision Review (AI)
    (F-4) via LLM and email it. Runs after the weekly debrief in the same
    Sunday cron lane. v1 grades engine entry quality (Q0) + signal discipline (Q1).
    Inert without ANTHROPIC_API_KEY."""
    import datetime as _dt
    global _LAST_LANE_FAILURE_DETAIL

    # First-Sunday-of-month gate (Sunday AND day-of-month ≤ 7). force bypasses.
    if not force and not (now_et.weekday() == 6 and now_et.day <= 7):
        _log("monthly: not the first Sunday of the month — skip.")
        return 0

    api_key = llm.resolve_anthropic_key()
    if not api_key:
        _log("monthly: INERT — no ANTHROPIC_API_KEY set.")
        return 0

    from stock_analyzer import intelligence_report as _ir
    from stock_analyzer import notify as _notify
    from stock_analyzer.constants import MONTHLY_REPORT_MIN_GRADED
    from stock_analyzer import report_periods as _rp
    from stock_analyzer import entry_call_action as eca

    # The previous CALENDAR month (owner U12, 2026-11-17), also on `force`: the
    # first-Sunday run of month M covers the 1st..last day of M-1, so there is
    # no gap or overlap between reports, and a `force` retry on any later day
    # of M lands on the SAME period_end (the upsert key) as the original run.
    # (The old window was most_recent_sunday - 28 days, which left a gap
    # whenever first Sundays were 5 weeks apart.) There is no already-sent
    # guard here: a re-run re-saves the row and emails again, as before.
    period_start, period_end = _rp.monthly_period(now_et.date())
    # Outcomes are measured TO the run date: stock outcomes use live prices, so the
    # SPY benchmark, days_since and outcome_maturing must stop at the same date
    # (not at period_end, which is already in the past on a calendar-month report).
    as_of = now_et.date()

    # _or_none loaders (offline contract): a failed read is None, never an
    # empty frame -- an unreadable journal would otherwise grade every name
    # "missed", and an unreadable rec log would read as "nothing to report".
    # The load reaches back to `recs_load_start(period_start)` (the earliest call whose
    # decision window still reaches the period), so a buy an earlier month's call
    # already credited is never labelled "bought outside the window"; `build_month`
    # still judges only the calls dated period_start..period_end.
    from stock_analyzer import debrief_entry_calls as _dec_m
    recs_df   = db.load_recommendations_or_none(
        start_date=_dec_m.recs_load_start(period_start), end_date=period_end)
    trades_df = db.load_trades_or_none()

    _offline = [n for n, d in (("recommendations", recs_df), ("trades", trades_df))
                if d is None]
    if _offline:
        # Probe whether the whole DB is down (outage email) or only these reads
        # failed; either way the lane FAILS: no report saved, no email.
        _detail = _db_unavailable_detail()
        if _detail:
            return _handle_db_unavailable("monthly", now_et, _detail)
        _LAST_LANE_FAILURE_DETAIL = f"monthly_inputs_offline: {', '.join(_offline)}"
        _log(f"monthly: {', '.join(_offline)} unreadable — no report written.")
        _notify_failure("monthly", _LAST_LANE_FAILURE_DETAIL)
        return 1

    if recs_df.empty:
        # A non-None empty frame is a genuine zero-row read, but keep the
        # probe: it is cheap and tells "nothing to report yet" apart from a
        # DB that went away between the read and now.
        _detail = _db_unavailable_detail()
        if _detail:
            return _handle_db_unavailable("monthly", now_et, _detail)
        _log(f"monthly: no recommendations in {period_start}→{period_end} — nothing to report yet.")
        return 0

    # Current prices for the rec tickers (marks open BUYs + missed-rec would-have-gained).
    prices: dict = {}
    try:
        from stock_analyzer.data import fetch_live_prices
        tickers = sorted({
            str(t).strip().upper() for t in recs_df["ticker"].dropna().tolist() if str(t).strip()
        })
        if tickers:
            # fetch_live_prices' return type is always `dict[str, dict]`,
            # never None (providers/orchestrator.py::get_live_prices always
            # returns its accumulator dict); a raised exception is caught by
            # the enclosing except below, which logs "live-price fetch failed
            # ... degrades gracefully". So no `or {}` (it was redundant; the
            # 2026-09-24 baseline decision recorded that, removed 2026-10-25).
            # Bulk rec-ticker universe: Yahoo's batched download, not the real-
            # time Finnhub budget the live app shares (provider-investigation P3).
            px = fetch_live_prices(tickers, realtime=False)
            prices = {t: float(d.get("price", 0)) for t, d in px.items() if d and d.get("price")}
    except Exception as e:
        _log(f"monthly: live-price fetch failed ({str(e)[:80]}) — graded outcomes degrade gracefully.")

    # SPY close-by-date series for the regime/alpha benchmark.
    spy_by_date: dict = {}
    try:
        import yfinance as yf
        spy = yf_watch.watched("monthly_spy", yf.download)("SPY", start=str(period_start - _dt.timedelta(days=5)),
                          end=str(as_of + _dt.timedelta(days=1)),
                          progress=False, auto_adjust=True)
        if spy is not None and not spy.empty and "Close" in spy.columns:
            for idx, row in spy.iterrows():
                d = idx.date() if hasattr(idx, "date") else None
                try:
                    _c_raw = row["Close"]
                    # yf.download gives a one-element Series for a single ticker
                    # (MultiIndex columns); float(Series) is a FutureWarning.
                    if hasattr(_c_raw, "iloc"):
                        _c_raw = _c_raw.iloc[0]
                    c = float(_c_raw)
                except (TypeError, ValueError, IndexError):
                    c = None
                if d is not None and c and c > 0:
                    spy_by_date[d] = c
    except Exception:
        pass

    # Weekly debriefs for the trajectory line: only the weeks that belong to THIS
    # period (majority-of-week rule, report_periods.weekly_rows_for_period), not the
    # newest few. limit=60 reaches back over a year, so a forced run for an older
    # month still finds its weeks.
    weekly_rows: list = []
    try:
        wdf = db.load_weekly_debriefs(limit=60)
        if wdf is not None and not wdf.empty:
            weekly_rows = _rp.weekly_rows_for_period(
                wdf.to_dict("records"), period_start, period_end)
    except Exception:
        pass

    # The gate-suppression ledger tells an Enter Now call the app held later the same
    # day ("withdrawn") from one the owner skipped. None (a failed read) claims no
    # withdrawn call: the report judges as before and still goes out (not a lane failure).
    gate_suppressions = db.load_gate_suppressions()
    if gate_suppressions is None:
        _log("monthly: gate_suppressions lookup failed — Enter Now calls the app held "
             "later the same day are judged as before (no 'withdrawn' claim).")
    package = _ir.build_report_package(
        period_start=period_start, period_end=period_end,
        recs_df=recs_df, trades_df=trades_df,
        current_prices=prices, spy_close_by_date=spy_by_date,
        weekly_rows=weekly_rows, min_graded=MONTHLY_REPORT_MIN_GRADED,
        as_of=as_of, suppressions=gate_suppressions,
    )
    # Fail closed: an input the judgement couldn't read is a failed lane, never a
    # quiet "nothing to report" or an "all skipped" report. A package with no
    # `judge_state` key reads as not-ok.
    _judge_state = package.get("judge_state")
    if _judge_state != "ok":
        _LAST_LANE_FAILURE_DETAIL = f"monthly_unjudgeable: {_judge_state}"
        _log(f"monthly: {_LAST_LANE_FAILURE_DETAIL} — no report written.")
        _notify_failure("monthly", _LAST_LANE_FAILURE_DETAIL)
        return 1
    _log(f"monthly: {package['n_surfaced']} name(s) · acted={package['n_acted']} · "
         f"skipped={package['n_missed']} · open={package['n_open']} · "
         f"unknown={package['n_unknown']} · withdrawn={package.get('n_withdrawn', 0)} · "
         f"graded={package['n_graded']} · "
         f"q0_ready={package['q0_ready']} · "
         f"engine_alpha={package.get('engine_alpha_pct')} · "
         f"rule=v{eca.ACTED_RULE_VERSION} cutoff={period_end}")

    result = _ir.generate_report(package, api_key)
    if result is None:
        if not package.get("has_data"):
            _log("monthly: no data in the window — skip.")
            return 0
        # A paid generation that produced nothing is a failed lane, not a quiet
        # one (B4b; mirrors the debrief lane above).
        _model, _source = llm.resolved_with_source(llm.ROLE_DEEP)
        _LAST_LANE_FAILURE_DETAIL = ("monthly_blind: no report generated "
                                     f"(LLM call failed; deep={_model} ({_source}))")
        _log(f"monthly: {_LAST_LANE_FAILURE_DETAIL}")
        _notify_failure("monthly", _LAST_LANE_FAILURE_DETAIL)
        return 1

    saved = db.save_monthly_report(result)
    _log(f"monthly: saved={saved} · period={result['period_start']}→{result['period_end']} · "
         f"engine_alpha={result.get('engine_alpha_pct')}")

    # Email
    resend_key = os.environ.get("RESEND_API_KEY", "").strip()
    email_to   = os.environ.get("ALERT_EMAIL_TO", "").strip()
    email_from = os.environ.get("ALERT_EMAIL_FROM", "").strip()
    if resend_key and email_to and email_from:
        html    = _notify.render_intelligence_email(result)
        subject = f"DRISHTA Monthly Decision Review — {result['period_end']}"
        ok, detail = _notify.send_email_resend(
            api_key=resend_key, sender=email_from, to=email_to, subject=subject, html=html,
        )
        _log(f"monthly: email {'sent' if ok else 'FAILED'}" + (f" — {detail}" if detail else ""))
        if ok:
            try:
                db._client().table("monthly_reports").update(
                    {"email_sent": True, "email_sent_at": now_et.isoformat()}
                ).eq("period_end", str(result["period_end"])).execute()
            except Exception:
                pass
    else:
        _log("monthly: no Resend credentials — report saved but not emailed.")

    return 0


# Set by a lane that handles its own sub-job failures and signals them via a
# non-zero RETURN rather than by raising (_run_maintenance, _run_eod and --
# since D-M2, 2026-10-12 -- _run_premarket, _run_scan and _run_thesis).
# main() reads it so the heartbeat carries a reason, not a bare "failed".
# Lanes that raise are unaffected — main()'s except-branch records their detail
# directly from the exception.
_LAST_LANE_FAILURE_DETAIL: str | None = None


def _db_unavailable_detail() -> str | None:
    """Human-readable detail when Supabase can't be read AT ALL, else None.

    Body moved to `db.unavailable_detail()` on 2026-08-17 so the outage EMAIL
    (this lane) and the in-app outage BANNER explain the same fault in the same
    words — two independent wordings for one condition is how they drift apart.
    The probe rationale (re-read HOLDINGS, not a synthetic `select 1`) lives
    with the implementation there.

    Kept as a thin alias rather than inlined at the 8 call sites: those sites
    read `cr.db.*` under test patching, and the indirection keeps this lane's
    call graph legible. Called ONLY after a lane's DB-derived input already came
    back empty/None, so it adds no round trip to the healthy path. Never raises.
    """
    return db.unavailable_detail()


def _handle_db_unavailable(lane: str, now_et, detail: str) -> int:
    """Email the owner that `lane` could not reach the database, then fail the run.

    Exists because the alternative is the silent success this whole change
    removes: a lane that can't read the book logs one line, returns 0, and the
    heartbeat reports healthy — indistinguishable from "nothing to report".

    Dedup is honest about its own limits: you cannot dedup a DB-outage alert IN
    the DB. So it dedups exactly when the DB is well enough to dedup (a partial
    outage → one email per day) and FAILS OPEN when it isn't (a total outage →
    one email per lane invocation, max ~4 on a weekday). More email means a
    worse outage, which is self-explaining. A dedup read returning None means
    SEND — never skip.

    Never raises: a failure to notify must not mask the original fault.
    """
    global _LAST_LANE_FAILURE_DETAIL
    label, what_did_not_run = _LANE_OUTAGE_TEXT.get(
        lane, (lane, f"The {lane} lane did NOT run."))
    _LAST_LANE_FAILURE_DETAIL = f"db_unavailable: {detail}"[:300]
    _log(f"{lane}: DB UNAVAILABLE — {detail}")

    today_str = now_et.date().isoformat()
    already: set[str] = set()
    try:
        state = db.load_alert_state(_DB_OUTAGE_ROW)
        # NB: deliberately NOT `... or {}` — an offline None must mean "no dedup
        # available, send", not "nothing sent today".
        if state is not None and state.get("last_emailed_date") == today_str:
            already = {p for p in str(state.get("last_fingerprint") or "").split("|") if p}
            if lane in already:
                _log(f"{lane}: outage email already sent today — skip (dedup)")
                return 1
    except Exception as exc:
        _log(f"{lane}: outage dedup read failed ({str(exc)[:80]}) — sending anyway")

    try:
        subject, html = render_db_outage_email(
            lane=lane, lane_label=label, what_did_not_run=what_did_not_run,
            detail=detail, built_at=now_et.isoformat(),
        )
        _send_email(f"db-outage/{lane}", subject, html)
    except Exception as exc:
        _log(f"{lane}: outage email FAILED to send — {str(exc)[:120]}")

    try:
        db.save_alert_state(
            emailed_date=today_str,
            fingerprint="|".join(sorted(already | {lane})),
            row_id=_DB_OUTAGE_ROW,
        )
    except Exception:
        pass   # dedup is best-effort; the email already went out
    return 1


def _run_maintenance(now_et, force: bool) -> int:
    """Saturday housekeeping: idempotent data backfills that keep the ledgers
    complete without needing a human at a shell.

    Exists because the 2026-08-15 Railway cutover removed the only practical
    place to run one-off maintenance scripts. Railway's Console is NOT the
    app's environment (minimal PATH, no app deps, unset LD_LIBRARY_PATH →
    numpy fails on libz.so.1), and the Streamlit Cloud terminal these scripts
    were originally written for is now a dormant fallback. Rather than chase
    the console's quirks, the backfills became a lane the existing cron
    infrastructure picks up — the takeaway recorded in memory
    `project_railway_migration`.

    Runs Saturday to stay clear of the Sunday thesis lane's LLM work. Each
    sub-job is isolated so one's failure can't suppress the others, matching
    the thesis lane's discipline. MEASUREMENT-ONLY: no sub-job feeds a gate,
    a recommendation, or the composite score — ①/② fill in historical anchor
    values on rows that already exist or should exist; ③ (added 2026-09-28,
    docs/plans/data-maintenance-framework.md Phase 1) only DETECTS orphaned
    cache rows / duplicate inserts / stuck state transitions and emails a
    report — it deletes or changes nothing. ④ (LLM-1 Part B item 1, F-352;
    `_run_llm_monitor_subjob`) re-runs each decision role's current model on recent
    inputs when its monthly check is due and emails only a finding; it runs LAST,
    after the failure email, and can never change rc, the failure detail or the
    heartbeat, except a redeploy kill while it runs, which the SIGTERM handler
    reports as a failed lane.
    """
    global _LAST_LANE_FAILURE_DETAIL
    _LAST_LANE_FAILURE_DETAIL = None

    if not force and now_et.weekday() != 5:   # 5 = Saturday
        _log("maintenance: not Saturday — skip.")
        return 0

    rc = 0
    failures: list[str] = []
    # Bound here, unconditionally, so sub-job ③ below can safely read it via
    # `(_ru_du or {})` even if sub-job ⓪'s own try block raises before ever
    # reaching the line that assigns it (an import failure or the
    # sector_universe resolve, both of which precede it) — without this,
    # that early raise would leave _ru_du unbound, and ③'s reference to it
    # would throw a NameError, misattributed as a "data_quality" lane failure
    # rather than the real ⓪-side cause (2026-09-28 Opus review finding).
    _ru_du: "dict | None" = None

    # ⓪ ticker-liveness sweep — MUST remain before sub-jobs ① and ②.
    #
    # Ordering is load-bearing: ① can `return _handle_db_unavailable(...)` early
    # (see lines below at "if summary.get('offline')" and the DB-probe fallback).
    # Placing the sweep after those paths would let a Supabase outage silently
    # starve the roster-rot check — exactly the silent-failure class F-239 fixed.
    # The LIVENESS PROBE itself needs no DB (it hits provider data sources
    # directly) — but as of App Settings Commit 2, the THREE ROSTERS it
    # sweeps are now DB-backed reference tables, so resolving them is a light
    # single-row-per-table read. A resolution failure here must NOT abort
    # sub-job ⓪ or cascade into sub-job ①'s own DB-outage handling — this is
    # a chore/awareness check, not a decision path, so an unavailable roster
    # degrades to an empty `{}` for THAT roster only (logged, not silent) and
    # the sweep still runs on whatever resolved.
    try:
        # Imported inside the function for the same patchability reason as ① — the
        # name resolves from the module attribute at call time, letting tests patch
        # `stock_analyzer.ticker_liveness.sweep` and
        # `stock_analyzer.reference_shelf.shelf_status` without binding at import.
        from stock_analyzer import ticker_liveness as _tl
        from stock_analyzer import reference_shelf as _rs
        from stock_analyzer.reference_data import resolve_universe_or_none

        _ru_su, _, _ru_su_err = resolve_universe_or_none("sector_universe")
        _ru_du, _, _ru_du_err = resolve_universe_or_none("discovery_universe")
        _ru_sc, _, _ru_sc_err = resolve_universe_or_none("sector_candidates")
        for _ru_name, _ru_err in (
            ("sector_universe", _ru_su_err),
            ("discovery_universe", _ru_du_err),
            ("sector_candidates", _ru_sc_err),
        ):
            if _ru_err:
                _log(f"maintenance/liveness: {_ru_name} unavailable this run "
                     f"({_ru_err}) — swept with an empty roster for it")

        _sweep = _tl.sweep(
            sector_universe=_ru_su or {},
            discovery_universe=_ru_du or {},
            sector_candidates=_ru_sc or {},
        )
        _shelf = _rs.shelf_status(today=now_et.date())

        _shelf_down = [r for r in _shelf if r.get("severity") == "down"]
        _shelf_warn = [r for r in _shelf
                       if r.get("severity") in ("warn", "unknown")]

        # Email only on a finding.  Dead ticker is a chore, not a lane failure;
        # do NOT append to `failures` — that sets rc=1 → _LAST_LANE_FAILURE_DETAIL
        # → the 🩺 System Trust heartbeat reads "failed", training the user to
        # ignore a red heartbeat.  The informational email is the correct signal.
        _send_liveness = (
            _sweep is None                                      # batch raised
            or (_sweep is not None
                and _sweep.get("status") == "inconclusive")    # provider degraded
            or (_sweep is not None
                and bool(_sweep.get("dead")))                  # confirmed dead name(s)
            or (_sweep is not None
                and bool(_sweep.get("unconfirmed")))           # kept, no dead call (couldn't date / check)
            or bool(_shelf_down)                               # expired table
        )

        if _send_liveness:
            # Shelf-warn rows (approaching-expiry) go in ONLY when we're already
            # emailing for another reason — not as a standalone weekly nag.
            _subj, _html = render_liveness_email(
                sweep=_sweep,
                shelf_down=_shelf_down,
                shelf_warn=_shelf_warn,
                built_at=now_et.isoformat(),
            )
            _send_email("liveness", _subj, _html)
            _log(
                f"maintenance: liveness email sent — "
                f"sweep={'None' if _sweep is None else _sweep.get('status')} "
                f"dead={len(_sweep.get('dead', [])) if _sweep else '?'} "
                f"unconfirmed={len(_sweep.get('unconfirmed', [])) if _sweep else '?'} "
                f"shelf_down={len(_shelf_down)}"
            )
        else:
            _hp = _sweep.get("health_pct", 0.0) if _sweep else 0.0
            _log(
                f"maintenance: liveness clean — health={_hp:.1f}%, dead=0, "
                f"no shelf issues"
            )
    except Exception as exc:
        # An exception HERE means the check itself broke — that IS a lane failure.
        # It is distinct from "the check found something": a dead ticker is never
        # an exception, it is a result inside a healthy _sweep dict.
        _log(f"maintenance/liveness: UNCAUGHT — {str(exc)[:160]}")
        failures.append(f"liveness: {str(exc)[:160]}")
        rc = 1

    # ① analyst_coverage anchor prices — self-limiting (only NULL rows), so
    #    this costs one cheap query once the table is caught up.
    try:
        # Imported INSIDE the function on purpose: the name resolves from the
        # module attribute at call time, which is what lets the tests patch
        # `scripts.backfill_analyst_prices.run_backfill`. Hoisting this to the
        # top of the file would bind the function object at import time and
        # silently gut those tests — they would still pass, against unstubbed
        # code. Don't "tidy" it upward.
        from scripts.backfill_analyst_prices import run_backfill as _analyst_backfill
        summary = _analyst_backfill(log=lambda m: _log(f"maintenance/analyst: {m}"))
        # Both backfills hit the same Supabase DB — if the analyst backfill reports
        # offline, the vol backfill would fail identically; email and exit rather than
        # logging silently and blundering into the second sub-job with no DB.
        if summary.get("offline"):
            return _handle_db_unavailable(
                "maintenance", now_et, "no Supabase credentials — backfills skipped")
        # The `offline` flag alone is NOT enough: run_backfill sets it only when
        # has_db() is False, and has_db() checks that credentials EXIST, not
        # that Supabase is reachable. The dominant outage class (client raises /
        # RLS blocks / table unreadable) degrades load_analyst_coverage to an
        # empty frame, so it arrives here as a cheerful "nothing to backfill".
        # Probe when there was genuinely nothing to do — a healthy caught-up
        # table returns None from the probe, so this cannot false-positive.
        if not summary.get("updated") and not summary.get("pending"):
            _detail = _db_unavailable_detail()
            if _detail:
                return _handle_db_unavailable("maintenance", now_et, _detail)
        _log(f"maintenance: analyst anchor prices — {summary['updated']} updated, "
             f"{summary['skipped_count']} skipped")
    except Exception as exc:
        _log(f"maintenance/analyst: UNCAUGHT — {str(exc)[:160]}")
        failures.append(f"analyst_prices: {str(exc)[:160]}")
        rc = 1

    # ② model_predictions historical backfill — skip_existing=True so a
    #    recurring run only does real work for holdings added since the last
    #    one, instead of re-fetching 5y of history for every ticker weekly.
    try:
        # Imported inside the function for the same patchability reason as ①.
        from scripts.backfill_vol_predictions import run_backfill as _vol_backfill
        summary = _vol_backfill(skip_existing=True,
                                log=lambda m: _log(f"maintenance/vol: {m}"))
        _log(f"maintenance: vol backfill — {summary['rows']} row(s) written across "
             f"{summary['tickers']} held ticker(s), "
             f"{len(summary['already_done'])} already done")
    except Exception as exc:
        _log(f"maintenance/vol: UNCAUGHT — {str(exc)[:160]}")
        failures.append(f"vol_predictions: {str(exc)[:160]}")
        rc = 1

    # ③ data-quality / maintenance findings (F1 orphan-cache, F2a-c
    #    duplicate-insert, F4 state-transition — docs/plans/data-maintenance-
    #    framework.md, Phase 1). DETECTION ONLY — nothing here deletes or
    #    changes a row. Mirrors sub-job ⓪'s posture exactly: a finding is a
    #    standing chore, not a lane failure, so it must NEVER be appended to
    #    `failures` (that would set rc=1 → the 🩺 System Trust cron-heartbeat
    #    reads "failed" over a run that behaved exactly as designed). Only an
    #    uncaught exception from the check machinery itself is a real
    #    failures.append(...) case.
    try:
        from stock_analyzer import data_maintenance as _dm
        from stock_analyzer import db as _dq_db

        # 2026-10-02 review M1: preserve None (not set()/{}) on a failed
        # read -- a collapsed empty set reads identically to "genuinely not
        # held/watchlisted/discovered" to check_orphan_cache_rows, so every
        # held ticker with an aging cache row would be silently misreported
        # as an undisclosed orphan whenever ANY ONE of these three loads
        # fails, not just the one that actually failed.
        _dq_held_df = _dq_db.load_holdings_or_none()
        _dq_held = (
            set(_dq_held_df["Ticker"].astype(str).str.upper())
            if _dq_held_df is not None else None
        )
        _dq_wl = _dq_db.load_watchlist_or_none()
        _dq_watchlist = (
            {str(t).strip().upper() for t in _dq_wl} if _dq_wl is not None else None
        )
        # Reuse sub-job ⓪'s already-resolved discovery_universe payload
        # rather than a second fetch (`_ru_du` is set above, before ①/②).
        # `_ru_du` is already None-preserving (resolve_universe_or_none) --
        # don't collapse it via `or {}` here, same reasoning as above.
        _dq_discovery = (
            {str(t).strip().upper() for bucket in _ru_du.values() for t in bucket}
            if _ru_du is not None else None
        )

        # SectorSetInApp: check 7 also needs each held name's asset type (a fund can't be given a
        # sector), Yahoo's sector (the sector cache: no bundles in this lane) and the owner copy.
        from stock_analyzer import owner_sectors as _dq_os
        from stock_analyzer import sector_coverage as _dq_sc
        from stock_analyzer.portfolio import TICKER_SECTORS as _dq_curated

        _dq_labels = (
            _dq_sc.provider_labels_for(
                _dq_held, curated=_dq_curated, held_data=None,
                cache_loader=_dq_db.load_sector_cache)
            if _dq_held is not None else {}
        )
        _dq_findings = _dm.run_all_checks(
            _dq_held, _dq_watchlist, _dq_discovery,
            asset_types=_dq_sc.asset_types_from_df(_dq_held_df),
            provider_labels=_dq_labels,
            owner_snap=_dq_os.snapshot(),
        )
        _dq_warn = [f for f in _dq_findings if f.get("severity") == "warn"]
        _dq_unknown = [f for f in _dq_findings if f.get("severity") in ("unknown", "down")]

        # Email only on a finding — an all-clean run is silent, same posture
        # as the liveness sub-job above.
        if _dq_warn or _dq_unknown:
            _dq_subj, _dq_html = render_data_quality_email(
                findings=_dq_findings, built_at=now_et.isoformat(),
            )
            _send_email("data_quality", _dq_subj, _dq_html)
            _log(
                f"maintenance: data-quality email sent — "
                f"warn={len(_dq_warn)} unknown={len(_dq_unknown)}"
            )
        else:
            _log(
                f"maintenance: data-quality clean — {len(_dq_findings)} "
                "check(s), no findings"
            )
    except Exception as exc:
        # An exception HERE means the check machinery itself broke — that IS
        # a lane failure, distinct from "the check found something".
        _log(f"maintenance/data_quality: UNCAUGHT — {str(exc)[:160]}")
        failures.append(f"data_quality: {str(exc)[:160]}")
        rc = 1

    if failures:
        # Surfaced two ways, deliberately: the email is the immediate
        # dead-man's-switch, and _LAST_LANE_FAILURE_DETAIL is what makes the
        # heartbeat read "failed" on 🩺 System Trust instead of a false "ok".
        # This lane returns non-zero rather than raising (so one sub-job's
        # failure can't suppress the other), which means main()'s except-branch
        # never sees it — without this the success path would record status="ok"
        # over a run where both backfills blew up.
        _LAST_LANE_FAILURE_DETAIL = "; ".join(failures)
        _notify_failure("maintenance", _LAST_LANE_FAILURE_DETAIL)

    # ④ monthly decision-role check: AFTER the failure email so a ⓪–③ failure alert isn't
    # delayed by the check's ~15 min of LLM calls; measurement-only (never touches rc), except a
    # redeploy kill while it runs, which the SIGTERM handler reports as a failed lane (rows
    # already saved stay; the role in progress is due again).
    _run_llm_monitor_subjob(now_et)
    return rc


def _run_llm_monitor_subjob(now_et) -> None:
    """④ LLM-1 Part B item 1 (F-352): monthly decision-role check. MEASUREMENT-ONLY. Never raises and never
    reads or changes rc, `failures`, `_LAST_LANE_FAILURE_DETAIL` or the heartbeat; a finding is an email.
    Except a redeploy kill while it runs, which the SIGTERM handler reports as a failed lane (rows
    already saved stay; the role in progress is due again)."""
    try:
        from stock_analyzer import llm_eval_monitor as _lem

        def _say(m):
            _log(f"maintenance/llm_monitor: {m}")

        api_key = llm.resolve_anthropic_key()
        if not api_key:
            _say("INERT — no ANTHROPIC_API_KEY set; nothing checked.")
            return

        def _started(_roles):
            if _RUN_STATE is not None:
                _RUN_STATE["notes"].append("④ LLM decision-role check started (⓪–③ finished)")

        def _load():
            return db.load_llm_role_monitor_latest_or_none(_lem.ROLE_ORDER)

        def _save(row):
            return db.save_llm_role_monitor_run(row)   # a CALL, so the inventory-completeness test sees it

        runs = _lem.run_due(now_et, api_key=api_key, load_latest=_load, save=_save, log=_say, on_start=_started)
        if runs and _lem.has_finding(runs):
            _subj, _html = render_llm_monitor_email(_lem.email_items(runs), built_at=now_et.isoformat())
            _send_email("llm_monitor", _subj, _html)
    except Exception as exc:  # noqa: BLE001 - never a lane failure
        try:
            _log(f"maintenance/llm_monitor: UNCAUGHT — {type(exc).__name__} (ignored — lane unaffected)")
        except Exception:  # noqa: BLE001
            pass


def _save_conn_state(now_et, fingerprint) -> bool:
    """Save the #34c connection dedup fingerprint; True only when it was stored.
    A raise or a False from `db.save_alert_state` both read as not saved."""
    try:
        return bool(db.save_alert_state(emailed_date=now_et.date().isoformat(),
                                        fingerprint=fingerprint,
                                        row_id=_BROKER_CONN_ROW))
    except Exception:
        return False


def _maybe_email_broker_connection(v, prev_v, now_et) -> None:
    """#34c C2b: email the owner when SnapTrade's Robinhood connection needs a
    look, deduped by `broker_connection.email_decision` on alert_state row
    `_BROKER_CONN_ROW`. Bookkeeping: never raises, never changes the lane's rc.

    The dedup fingerprint is saved only AFTER `_send_email` returned True, so an
    undelivered email is retried on the next run; the "clear" marker is saved
    with no email. Unknown and partial-read-only verdicts do nothing."""
    try:
        try:
            state = db.load_alert_state(_BROKER_CONN_ROW)
        except Exception:
            state = None   # unreadable stored state sends: a repeat email costs less than a silenced one
        prior = state.get("last_fingerprint") if isinstance(state, dict) else None
        d = broker_connection.email_decision(v, prior, prev_v)
        if d["send"]:
            c = broker_connection.email_content(v)
            html = "<p>" + "<br>".join(
                safe_html(line) for line in str(c["body"]).split("\n")) + "</p>"
            sent = _send_email("broker-connection", c["subject"], html)
            if sent and d["fingerprint"]:
                if _save_conn_state(now_et, d["fingerprint"]):
                    _log(f"broker: connection email sent ({d['fingerprint']})")
                else:
                    _log("broker: connection email sent but the dedup state was not "
                         "saved — the next run may re-send")
            else:
                _log("broker: connection email not delivered — dedup not recorded")
        elif d["fingerprint"]:
            if _save_conn_state(now_et, d["fingerprint"]):
                _log(f"broker: connection clear recorded ({d['fingerprint']}), no email")
            else:
                _log("broker: connection clear was not recorded (the dedup state "
                     "write failed); no email")
        elif isinstance(v, dict) and v.get("email_reasons"):
            _log("broker: connection email suppressed (dedup: already emailed this state)")
        else:
            _log("broker: connection email — nothing to send")
    except Exception as exc:
        _log("broker: connection email step failed (UNCAUGHT — "
             f"{broker_connection.scrub_error(exc) or type(exc).__name__}; "
             "ignored, bookkeeping only)")


def _record_broker_connection_status(now_et, *, accounts,
                                     positions_read_ok, snapshot_saved,
                                     positions_sig, error=None) -> None:
    """#34c C1: append one `broker_connection_status` row for this run (SnapTrade's
    own connection / refresh health; docs/plans/broker-connection-alarm-34c.md).

    Capture plus (C2b) the connection email, and bookkeeping like the config stamp
    in `_run_broker` ③: it can never change the lane's rc, raise or fail the lane.
    One extra SnapTrade GET (`list_connections`). `run_started_at` is the lane's
    `now_et`; `checked_at` is taken here, once the row is built, so a snapshot
    saved earlier in the run always has `captured_at <= checked_at`. The row is
    built by the pure `broker_connection.summarize_status`. C2b: the PREVIOUS row
    is read before the insert, this run is decided on the in-memory row
    (`now = checked_at`), the row is inserted, then
    `_maybe_email_broker_connection` runs whether or not the insert succeeded."""
    try:
        connections = snaptrade_client.list_connections()
        checked_at = datetime.now(_ET)
        row = broker_connection.summarize_status(
            accounts=accounts,
            connections=connections,
            run_started_at=now_et,
            checked_at=checked_at,
            positions_read_ok=positions_read_ok,
            snapshot_saved=snapshot_saved,
            positions_sig=positions_sig,
            error=error,
        )
        summary = broker_connection.log_summary(row)
        try:
            prev_row = db.load_latest_broker_connection_status()
        except Exception:
            prev_row = None
        v = broker_connection.decide(row, now=checked_at)
        # A missing / unreadable previous row stays None (NOT decide(None)): it must
        # SEND, and email_decision treats only a dict in state "unknown" as "unknown".
        prev_v = (broker_connection.decide(
            prev_row, now=broker_connection.parse_holdings_stamp(prev_row.get("checked_at")))
            if isinstance(prev_row, dict) else None)
        try:
            if db.save_broker_connection_status(row):
                _log(f"broker: connection status saved ({summary})")
            else:
                _log(f"broker: connection status NOT saved ({summary}) — DDL "
                     "docs/sql/broker-connection-status.sql not applied, or the "
                     "write failed; ignored, bookkeeping only")
        except Exception as exc:
            _log("broker: connection status NOT saved (UNCAUGHT — "
                 f"{broker_connection.scrub_error(exc) or type(exc).__name__}; "
                 "ignored, bookkeeping only)")
        _maybe_email_broker_connection(v, prev_v, checked_at)
    except Exception as exc:
        _log("broker: connection status NOT saved (UNCAUGHT — "
             f"{broker_connection.scrub_error(exc) or type(exc).__name__}; "
             "ignored, bookkeeping only)")


def _run_broker(now_et, force: bool) -> int:
    """SnapTrade broker sync (Robinhood) — the 7th cron lane
    (docs/plans/snaptrade-broker-integration.md). Balance sync + transaction
    import, plus a broker-side position snapshot.

    That snapshot was added 2026-08-23. This docstring previously said drift
    "is computed LIVE at app-render time ... so there is nothing for this lane
    to write for it" — which described the design rather than justifying it,
    and stopped being true once 🏠 Home needed the answer. Home cannot afford a
    live read (1 + N-accounts SnapTrade calls at 15s each = a 90s worst-case
    stall on the most-rerun page), and the account-selection loop below ALREADY
    fetches every account's positions just to count them, so persisting them
    costs zero additional API calls. Only the BROKER side is stored; the book
    side is diffed live on every render so a user's fix clears the warning
    immediately rather than waiting for tomorrow's run.

    Dormant (returns 0, no email, no heartbeat failure) until the user
    completes the one-time SnapTrade connect flow — an unconfigured
    integration is a normal not-yet-set-up state, the same posture as "no
    RESEND_API_KEY" elsewhere in this file, not a lane failure.

    Isolated per sub-job like the maintenance lane so one's failure can't
    suppress the other. A genuine Supabase outage (as opposed to SnapTrade
    itself being unreachable) still routes through _handle_db_unavailable so
    it gets the same outage email/dedup as every other lane, rather than a
    generic "cron lane failed" message that would obscure which system is
    actually down.
    """
    global _LAST_LANE_FAILURE_DETAIL
    _LAST_LANE_FAILURE_DETAIL = None

    if not snaptrade_client.has_snaptrade():
        _log("broker: SnapTrade not configured (credentials not set) — skip.")
        return 0

    accounts = snaptrade_client.list_accounts()
    if accounts is None:
        # Failure email is deduped to 1/day via _notify_broker_failure — see
        # its docstring; safe even if this lane is scheduled more than once
        # daily (2026-08-21, closes the gap the 2026-08-17 review flagged).
        _detail = "SnapTrade unreachable — could not list connected accounts"
        _LAST_LANE_FAILURE_DETAIL = _detail
        _log(f"broker: {_detail}")
        _notify_broker_failure(now_et, _detail)
        _record_broker_connection_status(
            now_et, accounts=None, positions_read_ok=None,
            snapshot_saved=None, positions_sig=None, error=_detail)
        return 1
    if not accounts:
        _log("broker: SnapTrade connected but no brokerage accounts linked — nothing to sync.")
        _record_broker_connection_status(
            now_et, accounts=accounts, positions_read_ok=None,
            snapshot_saved=None, positions_sig=None)
        return 0

    # Single-user app connecting one Robinhood account — sync the first;
    # log (don't silently ignore) if SnapTrade ever reports more than one.
    # Find the main brokerage account — the one with the most confirmed equity
    # positions. SnapTrade may link auxiliary accounts (credit card, crypto,
    # IRA, managed) alongside the main trading account; confirmed 2026-08-18
    # diagnostic: 5 accounts linked — Credit Card (0 pos), Crypto (0 pos),
    # IRA (0 pos), Managed (0 pos), Individual (15 pos). accounts[0] was the
    # credit card, so the original `accounts[0]` sync wrote credit-card cash
    # and ignored 84 credit-card POSDEBIT transactions instead of stock trades.
    #
    # Selection invariants (Opus reviewer, 2026-08-18):
    # - None (read failed / timeout) is NEVER treated as 0 (confirmed empty);
    #   collapsing them would silently select the wrong account on a transient
    #   timeout, corrupting account_cash (feeds the concentration gate).
    # - If every read fails: refuse to sync — notify + return 1.
    # - If all valid reads return 0 positions (user sold everything): proceed
    #   with the first account that returned a valid response (deterministic by
    #   SnapTrade list order; a legitimately all-cash account should still sync
    #   its balance). This is the deliberate policy: "all-zero but valid" is
    #   not the same failure mode as "all reads timed out".
    _best_count: int = -1   # -1 = no valid response seen yet
    _best_id: str | None = None
    _pos_by_account: dict[str, list] = {}   # account_id -> raw positions
    _pos_read_failed = False                # any account we could NOT read
    for _a in accounts:
        _aid = _a.get("id")
        if not _aid:
            # An account we never attempted is just as unread as one that timed
            # out. Without this the snapshot would be written as "complete"
            # while silently missing that account's positions — the exact
            # fabrication the write invariant exists to prevent.
            _pos_read_failed = True
            continue
        _aname = _a.get("name") or _a.get("institution_name") or "?"
        _apos = snaptrade_client.get_account_positions(_aid)
        if _apos is None:
            _log(f"broker: account {_aname!r} ({_aid}) — positions read failed; skipping for selection")
            _pos_read_failed = True
            continue  # unknown — do not treat as 0
        _pcount = len(_apos)
        # Keep the payload instead of discarding it. This loop already
        # pays for every account's positions read purely to pick the main
        # account, so persisting a broker-side snapshot for Home's drift
        # warning costs ZERO additional SnapTrade calls.
        _pos_by_account[str(_aid)] = _apos
        _log(f"broker: account {_aname!r} ({_aid}) — {_pcount} positions")
        if _pcount > _best_count:
            _best_count = _pcount
            _best_id = _aid

    if _best_id is None:
        _detail = (
            "positions read failed for every linked account — cannot safely "
            "select which account to sync; skipping to avoid writing wrong "
            "account's balance"
        )
        _LAST_LANE_FAILURE_DETAIL = _detail
        _log(f"broker: {_detail}")
        _notify_broker_failure(now_et, _detail)
        _record_broker_connection_status(
            now_et, accounts=accounts, positions_read_ok=False,
            snapshot_saved=False, positions_sig=None, error=_detail)
        return 1

    account_id = _best_id
    _log(f"broker: selected account {account_id!r} ({_best_count} positions) for sync")

    rc = 0
    failures: list[str] = []

    # ⓪ broker-side position snapshot — feeds 🏠 Home's drift warning without
    # putting a SnapTrade call on its render path. Uses the payloads the
    # selection loop above already fetched, so no extra API cost.
    #
    # HARD INVARIANT: write ONLY when EVERY linked account responded.
    #
    # "At least one responded" is NOT sufficient, and assuming it was is the
    # trap here. The real account topology is one heavy brokerage account plus
    # several empty auxiliaries (credit card / crypto / IRA / managed). The
    # heavy one is the slowest read and so the likeliest to hit
    # SNAPTRADE_REQUEST_TIMEOUT_SEC — and if ONLY it fails, the empty
    # auxiliaries still satisfy `_best_id is not None`, we'd aggregate to `{}`,
    # and upserting that over the last good row would tell Home the broker
    # holds NOTHING. Every real holding would render as fabricated `app_only`
    # drift ("overstated by ~$24,503") on a perfectly correct book, and the
    # known-good snapshot would be gone.
    #
    # `all_accounts_ok=False` does not rescue that: in the drift branch it only
    # adds "some accounts didn't respond, so there may be MORE" — the opposite
    # of the truth when the drift shown is entirely invented.
    #
    # Skipping is the safe direction. The prior snapshot simply ages past
    # SNAPTRADE_BALANCE_STALE_HOURS into Home's "no mismatch as of <date> — not
    # re-checked since", which is visible, dated, and never fabricated. This
    # also matches what the live Account panel already does for the same
    # condition; the persistence path must not be weaker than the path it
    # mirrors, or the two surfaces disagree about the same underlying fault.
    _snapshot_saved = False             # for the connection-status row below
    _snapshot_sig: str | None = None    # positions signature of the map this run built
    try:
        if _pos_read_failed:
            _log(f"broker: position snapshot NOT saved — "
                 f"{len(accounts) - len(_pos_by_account)} of {len(accounts)} account(s) "
                 f"unreadable. A partial snapshot would fabricate app_only drift for "
                 f"every holding in the unread account; keeping the prior snapshot.")
        else:
            # No `or {}` here: this branch runs only when NO read failed, so
            # every payload is a real list and normalize_positions (which
            # returns None only for a None input) cannot return None. `or {}`
            # would also be the offline-sentinel-collapse the repo's own gate
            # blocks.
            _snap_positions: dict[str, float] = {}
            # Broker ground-truth kind map (Phase 1 ETF support, F-279 §11) —
            # same source payloads as normalize_positions above, computed
            # alongside it at zero extra SnapTrade cost. First account where
            # a ticker resolves wins; a later account re-reporting the same
            # ticker never overwrites it (mirrors position_kinds' own
            # within-account precedence one level up, across accounts).
            _snap_kinds: dict[str, str] = {}
            for _apos in _pos_by_account.values():
                _norm = broker_sync.normalize_positions(_apos)
                for _tk, _sh in _norm.items():
                    _snap_positions[_tk] = _snap_positions.get(_tk, 0.0) + _sh
                _kinds = broker_sync.position_kinds(_apos)
                for _tk, _kd in _kinds.items():
                    if _tk not in _snap_kinds:
                        _snap_kinds[_tk] = _kd
            _snapshot_sig = broker_connection.positions_sig(_snap_positions)
            if db.save_broker_position_snapshot(
                _snap_positions,
                account_ids=sorted(_pos_by_account),
                all_accounts_ok=True,
                kinds=_snap_kinds,
            ):
                _snapshot_saved = True
                _log(f"broker: position snapshot saved — {len(_snap_positions)} ticker(s) "
                     f"across {len(_pos_by_account)} account(s)")
            else:
                # Non-fatal and deliberately NOT rc=1: the snapshot is
                # awareness-only and Home renders "not checked" without it.
                # Failing the lane would suppress the balance and transaction
                # sync, which are the load-bearing jobs.
                _log("broker: position snapshot not saved (DDL not applied yet, or DB write failed).")
    except Exception as exc:
        _log(f"broker/snapshot: UNCAUGHT — {str(exc)[:160]}")

    # #34c C1: one connection-status row per run, written here (right after the
    # snapshot save, so `captured_at <= checked_at`) so it also covers the guard
    # return and the DB-outage return below. Bookkeeping: never changes rc.
    _record_broker_connection_status(
        now_et, accounts=accounts,
        positions_read_ok=not _pos_read_failed, snapshot_saved=_snapshot_saved,
        positions_sig=_snapshot_sig)

    # Guard (2026-08-24 review): refuse balance/transaction sync when account
    # selection is ambiguous. If EVERY account that responded shows 0
    # positions AND at least one account's read failed, the failed read could
    # have been the real heavy brokerage account (the slowest read, per the
    # comment above) — proceeding would sync balance/transactions against an
    # empty auxiliary account, silently overwriting account_cash (feeds
    # _leverage_cache / the margin-awareness surface) with the wrong value.
    # Does NOT fire when some account read returned real positions (_best_count
    # > 0 — the legitimate main-account-selected case) or when every account
    # read succeeded and all are genuinely empty (_pos_read_failed False — a
    # real all-cash account should still sync).
    if _pos_read_failed and _best_count == 0:
        _detail = (
            "every account with a confirmed read shows 0 positions, but at "
            "least one other account's read failed — cannot rule out that "
            "the failed read was the real brokerage account; skipping "
            "balance/transaction sync to avoid overwriting account_cash "
            "with an empty auxiliary account's balance"
        )
        _LAST_LANE_FAILURE_DETAIL = _detail
        _log(f"broker: {_detail}")
        _notify_broker_failure(now_et, _detail)
        return 1

    # ① balance sync — writes account_cash.
    try:
        raw_balance = snaptrade_client.get_account_balance(account_id)
        mapped = broker_sync.map_balances_to_cash(raw_balance)
        if mapped is None:
            failures.append("balance: SnapTrade balance unavailable/unparseable")
            rc = 1
        else:
            # C5-2a/2b: the SELECTED account's own SnapTrade holdings refresh stamp rides
            # on the cash row (docs/plans/c5-frozen-cash.md); `cash_as_of` reads it for every
            # size. No stamp = every new-position size is withheld, so it is a lane failure
            # (below, after the save). The lookup and the log lines have their own try: neither
            # may skip the save.
            try:
                _sel = next((a for a in accounts
                             if str(a.get("id")) == str(account_id)), None)
                _as_of = broker_connection.holdings_stamp(_sel)
            except Exception as _exc:
                _as_of = None
                _log(f"broker: stamp lookup failed — {str(_exc)[:120]}")
            _ci: dict = {}
            if db.save_account_cash(mapped["cash_balance"], note=mapped["note"],
                                    as_of=_as_of.isoformat() if _as_of else None,
                                    info=_ci):
                _log(f"broker: balance synced — cash_balance={mapped['cash_balance']}")
                try:
                    if _as_of is not None:
                        _log(f"broker: SnapTrade cash copy stamp "
                             f"{_as_of.astimezone(_ET):%a %b %d, %I:%M %p} ET, "
                             f"{(datetime.now(_ET) - _as_of).total_seconds() / 3600:.1f} h "
                             f"before the save")
                    else:
                        _log("broker: no SnapTrade holdings refresh stamp for the synced "
                             "account (every new-position size is withheld until a sync "
                             "records one)")
                    if _ci.get("as_of_dropped"):
                        _log("broker: cash stamp NOT stored (apply "
                             "docs/sql/c5-account-cash-broker-as-of.sql)")
                except Exception as _exc:
                    _log(f"broker: stamp log line failed — {str(_exc)[:120]}")
                if _as_of is None:
                    failures.append(
                        "balance: no SnapTrade holdings refresh stamp for the synced "
                        "account; every new-position size is withheld until a sync "
                        "records one")
                    rc = 1
                if _ci.get("as_of_dropped"):
                    # Once the 36 h floor binds, a silently dropped stamp would age the floor
                    # unseen: the column is missing (the DDL was applied), so say so.
                    failures.append(
                        "balance: the cash row's refresh stamp wasn't stored (the "
                        "broker_as_of column is missing); apply "
                        "docs/sql/c5-account-cash-broker-as-of.sql")
                    rc = 1
            else:
                _detail = _db_unavailable_detail()
                if _detail:
                    return _handle_db_unavailable("broker", now_et, _detail)
                failures.append("balance: save_account_cash failed")
                rc = 1
    except Exception as exc:
        _log(f"broker/balance: UNCAUGHT — {str(exc)[:160]}")
        failures.append(f"balance: {str(exc)[:160]}")
        rc = 1

    # ② transaction import — pending imports / income events / flows / dedup
    #    backfill. Order matters: read trades BEFORE writing anything this
    #    pass, so Tier-2 content-match sees only rows from prior syncs.
    #    NOTE (2026-08-17 review): this sub-job has no explicit DB-outage
    #    probe of its own — it relies on sub-job ① above as the outage
    #    sentinel, same as _run_maintenance's ① (analyst backfill) covers ②
    #    (vol backfill). Don't reorder ① after ② without re-adding an
    #    equivalent probe.
    #    What a mid-run outage beginning AFTER ① does here (R6 C6, checked write
    #    by write; the loader/writer names are in the code below):
    #      - REPORTED (failure line + rc=1): the trades read
    #        (`load_trades_or_none()` None: ② is skipped), the SnapTrade activities
    #        fetch (None), the close of pending imports already in the journal
    #        (`close_linked_pending_imports` None), and any exception in ②.
    #      - NOT reported: the SnapTrade orders read and its join (R7J, owner Q6: a
    #        failure or exception is one log line and fills keep their
    #        order-placement dates), the `executed_at` backfill read
    #        (`load_pending_imports_missing_executed_or_none`: None logs "backfill
    #        read failed") and write (`set_pending_import_executed_at`: False just
    #        counts as not backfilled),
    #        `load_snaptrade_income_events()` (a failed read is [],
    #        which only turns the income cross-path dedup off), and the writes
    #        `save_snaptrade_pending_imports`, `save_snaptrade_income_events`,
    #        `backfill_trade_broker_txn_id` and `save_account_flows`, whose failure
    #        reads as 0 / False and logs "0 synced" or a short count. A failed
    #        pending-imports save and a possibly-truncated window are each logged
    #        and withhold the completed-sync stamp (below); the others leave no
    #        trace but the count. The next fire re-syncs the same bounded window
    #        (writes use ignore_duplicates, the backfill re-runs its match), so a
    #        missed write is retried rather than lost.
    _txn_sync_clean = False     # set only when every part of ② below completed
    try:
        raw_txns = snaptrade_client.get_account_activities(
            account_id, SNAPTRADE_SYNC_MAX_TXN_LOOKBACK_DAYS
        )
        # STRICT read: the lenient db.load_trades() returns an EMPTY frame on a
        # read failure, so every fill in the window would look unlogged and be
        # re-queued as a pending import. None = could not read -> skip ②.
        existing_trades = db.load_trades_or_none()
        if existing_trades is None:
            _log("broker/transactions: trades table unreadable — skipped (no classify, no writes)")
            failures.append(
                "transactions: trades table unreadable — skipped so already-logged "
                "fills aren't re-queued as pending"
            )
            rc = 1
            classified = None
            # R6 C6: a failed activities fetch (None) must not hide behind the
            # trades-read failure; report both when both failed. A single failure
            # keeps its single line (the fetch-only case is the `classified is None`
            # branch below).
            if raw_txns is None:
                _log("broker/transactions: SnapTrade activities also unavailable")
                failures.append("transactions: SnapTrade activities unavailable")
        else:
            existing_income_events = db.load_snaptrade_income_events()
            # R7J: activities date a fill by its order PLACEMENT, so read the orders
            # (one more GET) to learn when each fill executed. Only when the
            # activities came back with something to date and the trades read
            # worked (this branch). {} = the read worked and nothing joined; None =
            # the orders read failed, which (owner Q6) is a log line and the old
            # order-time dating: no rc=1, the completed-sync stamp is not withheld.
            executed_by_txn = None
            _n_fills = 0
            if raw_txns:
                # ANY exception here (the fetch or the join) is the same fallback:
                # the sync must never fail because of the orders read (owner Q6).
                try:
                    _n_fills = sum(
                        1 for _t in raw_txns
                        if str((_t.get("type") if hasattr(_t, "get") else getattr(_t, "type", None)) or ""
                               ).strip().upper() in ("BUY", "SELL"))
                    executed_by_txn = broker_orders.executed_times_by_txn(
                        raw_txns,
                        snaptrade_client.get_account_orders(
                            account_id, SNAPTRADE_SYNC_MAX_TXN_LOOKBACK_DAYS),
                    )
                except Exception as _oexc:  # noqa: BLE001 - orders must never fail the sync
                    _log(f"broker/transactions: orders step raised {type(_oexc).__name__}")
                    executed_by_txn = None
                if executed_by_txn is None:
                    _log(f"broker/transactions: orders unavailable: {_n_fills} "
                         "fills dated by order time")
            classified = broker_sync.classify_transactions(
                raw_txns, existing_trades, existing_income_events=existing_income_events,
                executed_by_txn=executed_by_txn,
            )
        if existing_trades is None:
            pass  # already reported above
        elif classified is None:
            failures.append("transactions: SnapTrade activities unavailable")
            rc = 1
        else:
            n_pending = db.save_snaptrade_pending_imports(classified["new_pending"])
            # save_snaptrade_pending_imports returns the rows ATTEMPTED (0 when the
            # write failed or the DB is off), so 0 with a txn-id'd record to save
            # is a failed save, not "nothing new". (Its old-library fallback also
            # reads 0 for a batch that was all already-recorded; that withholds
            # the stamp, the safe direction.)
            _pending_expected = sum(
                1 for _r in classified["new_pending"] if _r.get("snaptrade_txn_id"))
            _pending_save_failed = _pending_expected > 0 and not n_pending
            n_income = db.save_snaptrade_income_events(classified["income_events"])
            _backfilled_ids: list[str] = []
            for bf in classified["backfill_broker_txn_id"]:
                if db.backfill_trade_broker_txn_id(bf["trade_id"], bf["broker_txn_id"]):
                    _backfilled_ids.append(str(bf["broker_txn_id"]))
            # R7J: give Robinhood's fill time to pending rows saved before it was
            # known (they stay NULL until a later fire's join matches them). Only
            # rows whose txn this pass's join matched; set_pending_import_executed_at
            # never touches status and only fills a NULL, so a logged or dismissed
            # row keeps its state. A failed read or write just retries next fire.
            _exec_backfilled = 0
            if executed_by_txn:
                _since = (now_et.date()
                          - timedelta(days=SNAPTRADE_SYNC_MAX_TXN_LOOKBACK_DAYS)).isoformat()
                _missing = db.load_pending_imports_missing_executed_or_none(_since)
                if _missing is None:
                    _log("broker/transactions: executed_at backfill read failed — skipped")
                else:
                    for _row in _missing:
                        _tid = str(_row.get("snaptrade_txn_id"))
                        _when = executed_by_txn.get(_tid)
                        if _when is None:
                            continue
                        _iso = _when if isinstance(_when, str) else _when.isoformat()
                        if db.set_pending_import_executed_at(_tid, _iso):
                            _exec_backfilled += 1
            if executed_by_txn is not None:
                _log(f"broker/transactions: orders: {len(executed_by_txn)} of {_n_fills} "
                     f"fills got Robinhood's fill time; {_exec_backfilled} backfilled")
            # Close pending rows whose fill is already linked to a journal row
            # (Tier 1 this fetch, or just backfilled by Tier 2) — a stale
            # "pending" row logged later would double-count holdings (HoldDup).
            _link_ids = list(dict.fromkeys(
                [str(t) for t in classified["linked_txn_ids"]] + _backfilled_ids
            ))
            n_closed = 0
            _close_failed = False
            if _link_ids:
                _closed = db.close_linked_pending_imports(_link_ids)
                if _closed is None:
                    _close_failed = True
                    failures.append(
                        "transactions: couldn't close pending imports already in the journal"
                    )
                    rc = 1
                else:
                    n_closed = _closed
            # Batched, deduped upsert (2026-08-24 review) — the prior per-item
            # db.add_account_flow() loop had no dedup key, so re-scanning this
            # same 90-day window twice daily re-inserted every real deposit/
            # withdrawal on every run, inflating net_contributed_capital.
            n_flows = db.save_account_flows(classified["flows"])
            _log(
                f"broker: transactions synced — {n_pending} pending, "
                f"{n_income} income events, {len(classified['backfill_broker_txn_id'])} "
                f"backfilled, closed {n_closed} linked pending, {n_flows} flows, "
                f"ignored={classified['ignored']}"
            )
            # TJDate C2b: this pass fetched, queued and closed everything it
            # should have, so the Trade Journal may say "compared with fills
            # synced <now>". Any failed part leaves the earlier stamp as it was.
            # The client reads ONE page: a result as long as the page limit may be
            # a truncated window, which a "completed sync" stamp must not vouch for.
            _txns_truncated = (isinstance(raw_txns, list)
                               and len(raw_txns) >= snaptrade_client.ACTIVITIES_PAGE_LIMIT)
            _txn_sync_clean = not (_pending_save_failed or _close_failed or _txns_truncated)
            if _pending_save_failed:
                _log("broker/transactions: pending imports not saved — "
                     "completed-sync stamp withheld")
            if _txns_truncated:
                _log(f"broker/transactions: {len(raw_txns)} activities reached the "
                     f"{snaptrade_client.ACTIVITIES_PAGE_LIMIT}-row page limit (window may be "
                     "truncated) — completed-sync stamp withheld")
    except Exception as exc:
        _log(f"broker/transactions: UNCAUGHT — {str(exc)[:160]}")
        failures.append(f"transactions: {str(exc)[:160]}")
        rc = 1

    # ③ bookkeeping only — never contributes to `failures`/rc; a missed
    #    last_full_sync_at stamp doesn't lose user data, it only makes the
    #    next SNAPTRADE_BALANCE_STALE_HOURS staleness check slightly less
    #    precise.
    try:
        db.save_snaptrade_config(status="connected", last_full_sync_at=now_et.isoformat())
    except Exception as exc:
        _log(f"broker/config: UNCAUGHT — {str(exc)[:160]} (ignored — bookkeeping only)")
    # The "completed transaction sync" stamp (TJDate C2b) is separate from
    # last_full_sync_at above, which is written whatever happened: it is stamped
    # only when ② ran to the end cleanly, and a missed stamp is bookkeeping too
    # (the journal then reads the previous completed sync, i.e. "not compared
    # yet", the conservative way). Taken from the lane's start time, so it can't
    # claim fills newer than the fetch.
    if _txn_sync_clean:
        try:
            if not db.save_snaptrade_txn_synced_at(now_et.isoformat()):
                _log("broker: transaction-sync stamp not saved (DDL "
                     "docs/sql/snaptrade-config-txn-sync.sql not applied, or the "
                     "write failed) — ignored, bookkeeping only")
        except Exception as exc:
            _log(f"broker/txn-sync-stamp: UNCAUGHT — {str(exc)[:160]} (ignored — bookkeeping only)")

    if failures:
        _LAST_LANE_FAILURE_DETAIL = "; ".join(failures)
        _notify_broker_failure(now_et, _LAST_LANE_FAILURE_DETAIL)
    return rc


def _flush_llm_health(lane, now_et) -> None:
    """LLM-1 Part B item 2: write this run's per-(role, model) LLM tally to `llm_role_health`
    and log exactly one line. Never raises and never touches the lane's rc / heartbeat: a
    missing table, a DB error or a lane that made no LLM call is only a log line."""
    try:
        rows = llm_health.rows_for_run(llm_usage.snapshot_by_model(), lane=lane, ran_at=now_et)
        # Calls made inside a `llm_usage.scope` (the monthly check) are the lane "<lane>-<scope>".
        for _sc, _t in sorted(llm_usage.snapshot_by_scope().items()):
            rows += llm_health.rows_for_run(_t, lane=f"{lane}-{_sc}", ran_at=now_et)
        if not rows:
            _log("llm_role_health: skipped (no LLM calls this run).")
        elif db.save_llm_role_health(rows):
            _log(f"llm_role_health: {len(rows)} row(s) saved.")
        else:
            _log("llm_role_health: write FAILED (table missing or DB error; lane unaffected).")
    except Exception as exc:  # noqa: BLE001 - never a lane failure
        try:
            _log(f"llm_role_health: UNCAUGHT — {type(exc).__name__} (ignored — lane unaffected)")
        except Exception:  # noqa: BLE001
            pass


def main() -> int:
    force = os.environ.get("ALERT_FORCE", "") == "1"
    test_email = os.environ.get("ALERT_TEST_EMAIL", "") == "1"
    now_et = datetime.now(_ET)
    # Derive mode from ET hour; named overrides bypass time-inference.
    _mode_override = os.environ.get("ALERT_RUN_MODE", "").strip().lower()
    mode = _mode_override if _mode_override in ("scan", "intraday", "thesis", "debrief",
                                                "monthly", "maintenance", "broker") else (
        "eod" if now_et.hour >= 12 else "premarket"
    )
    _log(f"start · {now_et.isoformat()} ET · mode={mode} · force={force} · test_email={test_email} · pid={os.getpid()}")
    try:
        from stock_analyzer import llm_decision_settings, llm_settings
        _log("llm: " + llm_settings.resolution_summary()
             + " · " + llm_decision_settings.resolution_summary())
    except Exception:  # noqa: BLE001 - a log line must never fail a lane
        pass

    if test_email:
        return _run_test_email(now_et)

    # An off-day run of a weekly lane (thesis not on Sunday, maintenance not on
    # Saturday) without ALERT_FORCE=1 is not a run: no sub-job, no heartbeat, no
    # healthcheck ping, so a missed Sunday stays visible on 🩺 System Trust
    # (owner decision 2026-12-08). Daily lanes and the manual debrief / monthly
    # modes always count. See stock_analyzer/cron_fire_day.py.
    if not cron_fire_day.counts_as_run(mode, now_et, force):
        _log(cron_fire_day.off_day_line(mode, now_et))
        return 0

    # SectorSetInApp: the owner-set sector copy, read once, for EVERY lane that does work
    # (every reader of `portfolio.resolve_sector` below sees it). After the off-day return so
    # an off-day run never reads the DB; before the thesis branch and the job. Never raises
    # and a failed read is not a lane failure.
    _install_owner_sectors(now_et)

    # Every non-thesis mode dispatches exactly one job per invocation.
    _job_name, _job_fn = {
        "scan":        ("scan",        _run_scan),
        "intraday":    ("intraday",    _run_intraday),
        "debrief":     ("debrief",     _run_debrief),
        "monthly":     ("monthly",     _run_monthly_report),
        "eod":         ("eod",         _run_eod),
        "maintenance": ("maintenance", _run_maintenance),
        "broker":      ("broker",      _run_broker),
    }.get(mode, ("premarket", _run_premarket))
    # SIGTERM handler (Railway redeploy/stop): armed after the lane is known,
    # disarmed in the `finally` below. See _on_sigterm.
    _lane = "thesis" if mode == "thesis" else _job_name
    _prev_sigterm = _arm_sigterm(_lane, now_et)
    try:
        if mode == "thesis":
            # Sunday lane: thesis review → weekly debrief → (first Sunday only) monthly
            # report. Isolate each lane so one's uncaught exception can't take down the
            # others (the monthly report, last in line, is the most valuable of the three).
            # A non-zero aggregate exit lets Actions mark the run failed → feeds the
            # failure notification (dead-man's-switch).
            rc = 0
            _failures: list[str] = []
            # Sub-job return codes are CAPTURED, not discarded. Each of the three can
            # now return 1 from _handle_db_unavailable, and dropping that would send
            # 1-3 outage emails and then record status="ok" — the exact silent
            # success this whole change removes, on the one lane where three
            # detectors fire at once. Kept SEPARATE from `_failures` so a DB outage
            # doesn't also trigger _notify_failure's "the lane crashed, read the
            # traceback" email on top of the outage email: two different messages
            # about the same fault would be noise, and the outage email is the
            # accurate one.
            _outages: list[str] = []
            for _job, _fn in (("thesis", _run_thesis), ("debrief", _run_debrief),
                              ("monthly", _run_monthly_report)):
                if _RUN_STATE is not None:
                    _RUN_STATE["step"] = _job
                try:
                    if _fn(now_et, force):
                        rc = 1
                        _outages.append(_job)
                        if _RUN_STATE is not None:
                            _RUN_STATE["notes"].append(f"{_job} outage")
                except Exception as exc:
                    _log(f"{_job}: UNCAUGHT — {str(exc)[:160]}")
                    rc = 1
                    _failures.append(f"{_job}: {str(exc)[:160]}")
                    if _RUN_STATE is not None:
                        _RUN_STATE["notes"].append(f"{_job} failed")
                if _RUN_STATE is not None:
                    _RUN_STATE["done"].append(_job)
            # From here the run is over and only reports: a SIGTERM now must let the
            # final heartbeat finish rather than kill it half-written.
            if _RUN_STATE is not None:
                _RUN_STATE["finished"] = True
            if _failures:
                _notify_failure(mode, "; ".join(_failures))
            _detail = "; ".join(_failures) or (
                f"{_LAST_LANE_FAILURE_DETAIL} (sub-jobs: {', '.join(_outages)})"
                if _outages else None)
            _record_heartbeat("thesis", now_et,
                              status="failed" if rc else "ok",
                              detail=_detail)
            return rc

        # Wrap the single job in the same log-then-fail discipline as the thesis
        # lane above (2026-08-04 audit finding: these used to call their _run_X
        # function unguarded — a crash still fails the GitHub Actions run either
        # way, but bypassed this module's own _log() so the failure reason never
        # made it into the run log / dedup state, only a raw traceback in
        # Actions' own output).
        try:
            rc = _job_fn(now_et, force)
        except Exception as exc:
            _log(f"{_job_name}: UNCAUGHT — {str(exc)[:160]}")
            if _RUN_STATE is not None:
                _RUN_STATE["finished"] = True
            # Fire the human alert BEFORE the heartbeat: _record_heartbeat does a
            # network upsert, so if the DB is the thing that's down, doing it first
            # would delay the dead-man's-switch email behind a connection timeout.
            _notify_failure(_job_name, str(exc)[:160])
            _record_heartbeat(_job_name, now_et, status="failed", detail=str(exc)[:160])
            raise
        if _RUN_STATE is not None:
            _RUN_STATE["finished"] = True
        # Status must track the return code, not merely "we got here without an
        # exception". Two things now report by RETURNING non-zero rather than
        # raising — a DB outage in any lane (_handle_db_unavailable) and the
        # maintenance lane's isolated sub-job failures — and recording either as
        # "ok" would show a green heartbeat for a run that actually failed,
        # defeating the dead-man's-switch the heartbeat exists to provide.
        # (Before 2026-08-16 every dispatched lane returned 0 unconditionally, so
        # this branch was unreachable; it is now the normal outage path.)
        if rc:
            _record_heartbeat(_job_name, now_et, status="failed",
                              detail=_LAST_LANE_FAILURE_DETAIL)
        else:
            _record_heartbeat(_job_name, now_et, status="ok")
        return rc
    finally:
        # After the heartbeat on purpose (every _record_heartbeat above has already run),
        # and it can never change rc, the heartbeat or the exception being raised. A run
        # killed by SIGTERM / os._exit loses its counts (accepted, plan §18.2).
        try:
            _flush_llm_health(_lane, now_et)
        except Exception:  # noqa: BLE001 - nothing here may touch the lane's outcome
            pass
        # YfBatchDropsTicker measurement (F-353): save the held hour of yfinance batch
        # counts synchronously (a cron process's exit would lose it). Measurement only.
        try:
            yf_watch.flush()
        except Exception:  # noqa: BLE001 - nothing here may touch the lane's outcome
            pass
        _disarm_sigterm(_prev_sigterm)


if __name__ == "__main__":
    sys.exit(main())

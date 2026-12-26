"""System proprioception — pipeline-trust health checks (Phase 1).

OWNER-ONLY DIAGNOSTIC. Every function here is READ-ONLY and INFORMING: it
reports the operational state of the data pipeline and changes NO gate, NO
recommendation, NO composite, NO threshold. It answers one question — *can I
trust what the app told me today?* — and nothing more.

Pull-based / render-time: nothing here depends on its own background job having
run (the "who watches the watcher" constraint from
docs/plans/system-proprioception.md). Every value is read live at call time from
a store that already exists.

Seven checks:
  ① cron liveness      — reads `cron_heartbeat` (written by each cron_runner lane)
  ② data-store health  — existence (a missing table = the DDL-catcher) + freshness
  ③ provider health    — reads `api_health` (session-scoped provider call stats)
  ④ in-session caches   — which session_state producer caches populated this run
  ⑤ reference shelf life — is any hand-maintained reference table overdue for refresh
  ⑥ write outcomes      — did today's interactive ledger writes actually save
  ⑦ data quality        — orphan-cache / duplicate-insert / state-transition
                           findings from `data_maintenance.py` (Phase 1, detection
                           only — docs/plans/data-maintenance-framework.md)

Severity vocabulary:
  "ok"      (🟢) — healthy / fresh.
  "warn"    (🟡) — degraded but the app still has the input (stale row, provider
                   on a backup, weekly lane a touch late, or a lane's last-good
                   heartbeat predates its expected fire — possibly a write that
                   silently failed during a total DB outage). Amber, never
                   suppresses.
  "down"    (🔴) — the input is provably GONE: a missing data store (the DDL bug),
                   a lane that ran and FAILED, or a provider still actively
                   erroring (its most recent call did NOT succeed — a resolved
                   burst re-grades to "warn", see check_providers()). The classes
                   that mean the app may be deciding blind. EXCEPTION: a provider
                   whose every recorded failure this session is a quota/plan-limit
                   (HTTP 402) event also re-grades to "warn" — a free-tier plan
                   boundary is permanent and non-actionable, not an incident (see
                   check_providers()).
  "unknown" (⚪) — not observed yet this session (no provider call made, a lane
                   with no heartbeat row yet, a page not visited). NEVER counted
                   as degraded — silence is not failure.

Never raises. A proprioception layer that can crash the page it reports on is
worse than none, so every check swallows its own errors and returns a structured
result. The recency windows below are OBSERVABILITY thresholds (how stale is
"stale"), not investment-policy boundaries — deliberately local to this module
rather than in constants.py, which is reserved for values that move a decision.

DELIBERATE EXCEPTION (F-238, 2026-08-15): check ⑤'s reference-data shelf lives
live in `constants.py` (`REFERENCE_SHELF_LIFE_DAYS` / `REFERENCE_HORIZON_MIN_DAYS`)
rather than here, even though they are observability values by the rule above.
Two reasons the user accepted when shown the conflict: Hard Rule #1 is stated
without an observability carve-out, and — the deciding one — those values are
keyed to a registry in `stock_analyzer/reference_shelf.py`, so keeping keys and
values in one visible place is what lets a test assert that no table can be
registered without a shelf life. Don't "fix" one convention to match the other.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from stock_analyzer import broker_connection as _bc

# ── Recency windows (observability, not investment policy) ────────────────────
_DAILY_LANE_OK_HOURS   = 30      # a daily lane seen within 30h is healthy
_DAILY_LANE_WARN_DAYS  = 4       # 30h..4d = amber; older = red
_WEEKLY_LANE_OK_DAYS   = 8       # a weekly lane seen within 8d is healthy
_WEEKLY_LANE_WARN_DAYS = 16      # 8..16d = amber; older = red

# Substrings that mark a PostgREST/Postgres "table does not exist" — the
# DDL-catcher. Matched case-insensitively against the caught exception text.
_MISSING_TABLE_MARKERS = (
    "could not find the table",   # PostgREST PGRST205 schema-cache miss
    "does not exist",             # Postgres 42P01 "relation ... does not exist"
    "pgrst205",
    "42p01",
)


# ── The inventory: which cron lane writes which data store, and how ───────────
# Single source of truth for check ②. `unconditional=True` means the lane writes
# this store on EVERY trading period (its absence today, once due, is a real
# problem); `unconditional=False` means the write is conditional (e.g.
# exit_signals only when deterioration exists) so absence is legitimate and we
# check EXISTENCE only, never freshness. `date_col`/`expected_hour_et` are set
# ONLY for the unconditional dailies whose column names are confirmed in code —
# every other store is existence-only, so a column-name assumption can never
# misreport it.
@dataclass(frozen=True)
class _Store:
    table: str
    label: str            # plain business language (headline)
    lane: str
    cadence: str          # "daily" | "weekly" | "monthly"
    unconditional: bool
    date_col: str | None = None
    expected_hour_et: int | None = None


_INVENTORY: tuple[_Store, ...] = (
    # Unconditional dailies — existence AND freshness (confirmed date columns).
    # `expected_hour_et` is the wall-clock ET hour AFTER which today's row is
    # expected to exist. It MUST clear the lane's actual fire+write time WITH
    # margin, or the check false-ambers every trading day during the owner's
    # active window. The Railway crons fire at FIXED UTC times chosen for EST
    # (see memory project_cron_railway_migration), so in EDT they land ~1h
    # later: cron-scan 14:45 UTC = 09:45 EST / 10:45 EDT; cron-eod 21:30 UTC =
    # 16:30 EST / 17:30 EDT. These hours carry the same "lower-bound only, ~1h
    # later in EDT is harmless" slack the migration's own gates use — expecting
    # a row a couple hours after the latest possible write, never before.
    # NOTE: model_predictions.made_at is a UTC timestamptz (parsed [:10]),
    # whereas regime_date/snapshot_date are ET logical dates — near-midnight ET
    # the UTC date can be a day AHEAD, but only ever in the safe (>=) direction,
    # so it can never false-stale. model_predictions is unconditional=True on
    # the assumption the vol-forecast lane writes ≥1 row every eod; a rare
    # no-holdings day would amber (informing-only, acceptable).
    _Store("daily_regime",      "Market regime read",             "eod",  "daily", True,  "regime_date",   19),
    _Store("daily_snapshots",   "Daily P&L snapshot",             "eod",  "daily", True,  "snapshot_date", 19),
    _Store("model_predictions", "Volatility forecast (Model Lab)","eod",  "daily", True,  "made_at",       19),
    _Store("scanner_cache",     "Market scan cache",              "scan", "daily", True,  "scan_date",     12),
    # portfolio_risk_snapshots (Recommendation-Outcomes-Measurement Phase 1a,
    # 2026-09-15): the EOD cron writes one row every trading day, reusing that
    # same run's already-computed port_df/port_risk — same unconditional
    # posture as daily_snapshots/model_predictions right above.
    _Store("portfolio_risk_snapshots", "Portfolio risk metrics snapshot", "eod", "daily", True, "snapshot_date", 19),
    # account_daily_snapshots (F-266, 2026-09-10): the EOD cron writes one row
    # every trading day (leverage.compute_account_snapshot), same unconditional
    # posture as portfolio_risk_snapshots right above — gross_book is always
    # populated even when cash_balance/leverage/cushion are NULL (stale/missing
    # cash). 2026-09-21 audit Medium #1: this table shipped 11 days before this
    # row did, with zero System Trust visibility in between.
    # Since 2026-10-12 NOT unconditional: the EOD lane deliberately SKIPS this
    # row when any holding can't be priced (D-M1 total outage; 3A' partial
    # outage) rather than store an understated book, and fails the run. So a
    # stale/amber freshness reading here can be an honest skipped day -- the
    # eod lane's own red heartbeat names which.
    _Store("account_daily_snapshots",  "Account leverage/cushion snapshot", "eod", "daily", True, "snapshot_date", 19),
    # Conditional writes — EXISTENCE only (the DDL-catcher); absence is legitimate.
    _Store("exit_signals",              "Protective exit scan",          "premarket", "daily",   False),
    _Store("analyst_target_snapshots",  "Analyst price-target history",  "premarket", "daily",   False),
    # score_history (Investor Maturity Roadmap B1 / F-269, 2026-09-13): written
    # by the premarket lane alongside analyst_target_snapshots right above,
    # same conditional posture — capture-only, no readout/gate reads this yet,
    # so absence on a no-holdings day is legitimate. 2026-09-21 audit Medium #1:
    # this table shipped 8 days before this row did, with zero System Trust
    # visibility in between.
    _Store("score_history",             "Score history capture",         "premarket", "daily",   False),
    _Store("recommendations",           "Buy recommendations log",       "scan",      "daily",   False),
    _Store("sentiment_history",         "Sentiment snapshot",            "eod",       "daily",   False),
    _Store("weekly_debriefs",           "Weekly debrief",                "thesis",    "weekly",  False),
    _Store("monthly_reports",           "Monthly decision review (AI)",  "thesis",    "monthly", False),
    _Store("thesis_reviews",            "AI thesis reviews",             "thesis",    "weekly",  False),
    # Existence-only on purpose. Its DDL is applied BY HAND, so until that
    # happens the broker lane logs a skip and 🏠 Home's drift banner silently
    # says "not checked" forever — a feature that looks fine while doing
    # nothing. Registering it here is what makes that state visible.
    _Store("broker_position_snapshot",  "Broker position snapshot",      "broker",    "daily",   False),
    # #34c C1 (2026-11-21): one append-only status row per broker run (SnapTrade's own
    # connection / refresh health). DDL applied by hand, so existence-only for the
    # same reason as the snapshot row above; absence before the first run is legitimate.
    _Store("broker_connection_status",  "Broker connection status",      "broker",    "daily",   False),
    # 2026-08-30 data-integrity audit: 7 tables that cron/the app actively
    # write to had ZERO visibility here — any of them could silently stop
    # being written with no signal anywhere in the app, not even "unknown".
    # All existence-only, same rationale as the block above.
    _Store("gate_suppressions",          "Gate suppression ledger",                   "scan",   "daily", False),
    # G-32 C2 shadow capture (measure-only): conditional like gate_suppressions; the
    # cron skips cleanly until the owner applies the DDL, and this row is what shows it.
    _Store("g32_shadow",                 "G-32 entry R:R shadow (measure-only)",      "scan",   "daily", False),
    # Earnings rating-change flag shadow (finding #22, 2026-10-30): EOD cron, conditional
    # (rows only on days a held name is in the earnings window); DDL applied by hand.
    _Store("earnings_revision_shadow",   "Earnings rating-change flag shadow (measure-only)", "eod", "daily", False),
    # Saved held-stop floors (#26 C3c, 2026-11-16): EOD cron, conditional (rows only for
    # held names with a full-history stop that night; a nightly re-write of a continuing
    # episode upserts the same key); DDL applied by hand. Existence-only.
    _Store("held_stop_floors",           "Saved held-stop floors",                    "eod",    "daily", False),
    # Carried held stops (SlidingStop C2, 2026-11-25): EOD cron, conditional (one row per
    # held name, overwritten nightly, but a night with nothing held, or where the seed
    # guard / a journal read failure skips every name, writes nothing); DDL applied by
    # hand. Existence-only.
    _Store("held_stop_carry",            "Carried held stops",                        "eod",    "daily", False),
    # rec_events (Recommendation-Outcomes-Measurement Phase 1b, 2026-09-17):
    # written by the EOD cron alongside portfolio_risk_snapshots, but
    # CONDITIONAL like gate_suppressions above — a day with no qualifying
    # rebal_trim/beta_trim/diversify_add call writes nothing, and that
    # absence is legitimate, not a failure. Existence-only.
    _Store("rec_events",                 "Recommendation outcome events",             "eod",    "daily", False),
    # exit_tier_sightings (R6 C2, ExitSignalFlicker step 1, 2026-12-10): one row per held
    # name per build, written by the premarket lane (cron_premarket) and the 09:45 / 10:45
    # scan lane's protective re-check (cron_scan), and ALSO by the app on every Brief build
    # whose tier map changed (source 'app'). Conditional like exit_signals (nothing is
    # written on a holiday or a no-holdings day, or when the deterioration check failed);
    # DDL applied by hand (docs/sql/exit-tier-sightings.sql), so existence-only is what
    # makes an un-applied table visible. Premarket is the lane that writes it first.
    _Store("exit_tier_sightings",        "Exit-tier sightings (flicker capture)",     "premarket", "daily", False),
    _Store("account_cash",               "Account cash balance",                      "broker", "daily", False),
    _Store("account_flows",              "Account deposits/withdrawals",              "broker", "daily", False),
    _Store("snaptrade_pending_imports",  "Broker transactions pending confirmation",  "broker", "daily", False),
    _Store("snaptrade_income_events",    "Broker dividend/interest/fee events",       "broker", "daily", False),
    _Store("snaptrade_config",           "Broker connection config",                  "broker", "daily", False),
    # judgment_grades ("The Judge", F-227's grading harness) has NO cron lane —
    # it is written ONLY via a manual "▶ Run grading" button in the app, same
    # category as analyst_coverage's primary write path or thesis_erosion_cache.
    # `lane` is a pure display/grouping label here (see `_probe_store` and
    # `check_data_stores` below): it is never looked up against `_LANES` or
    # `by_lane` (those only exist inside check_cron_liveness, keyed off
    # cron_heartbeat rows, a completely separate structure), so an
    # unrecognized value cannot break or silently no-op anything — "interactive"
    # is simply the honest label, not a real lane. Confirmed MISSING from
    # production entirely as of 2026-08-30 (`relation "judgment_grades" does
    # not exist`) — registering it here is what finally makes that visible.
    _Store("judgment_grades",            "Judge grading harness",                     "interactive", "daily", False),
    # owner_sectors (SectorSetInApp, 2026-12-19): the sectors the OWNER set in the app for names
    # not on the curated map, written only by the 🩺 ⑦ setter / 📒 Log Trade prompt (like
    # judgment_grades, no cron lane: "interactive" is a display label). Existence-only on
    # purpose: an empty table is legitimate (nothing set yet), and a missing table must read
    # red because the resolver then runs on provider labels alone (docs/sql/owner-sectors.sql,
    # applied by hand).
    _Store("owner_sectors",              "Your sector settings",                      "interactive", "daily", False),
    # llm_role_health (LLM-1 Part B item 2, 2026-12-19): one row per cron lane run per
    # (role, model) that made an LLM call, written at the end of the run by ANY lane
    # (cron_runner._flush_llm_health, after the heartbeat). Conditional like exit_signals: a
    # run with no LLM call writes nothing, so absence is legitimate; DDL applied by hand
    # (docs/sql/llm-role-health.sql), so existence-only is what makes an un-applied table
    # visible. Premarket is the lane that calls a model first.
    _Store("llm_role_health",            "Cron LLM health per role",                  "premarket", "daily", False),
    # yf_watch_hourly (YfBatchDropsTicker step 2, F-353, 2026-12-19): hourly counts of Yahoo
    # batch drops per call site, written by ANY cron lane at an hour rollover / at its exit
    # (cron_runner.main's finally -> yf_watch.flush) and by the app at an hour rollover.
    # Measurement only (read by scripts/yf_drop_readout.py, nothing else). Conditional: a run
    # with no yfinance call writes nothing; DDL applied by hand (docs/sql/yf-watch-hourly.sql),
    # so existence-only is what makes an un-applied table visible. Lane "premarket" like
    # llm_role_health / exit_tier_sightings, the other multi-writer stores: the lane that
    # downloads from Yahoo first.
    _Store("yf_watch_hourly",            "Yahoo batch-drop measurement",              "premarket", "daily", False),
    # llm_role_monitor_runs (LLM-1 Part B item 1, F-352): one row per decision role per monthly
    # check, written by the Saturday maintenance lane (cron_runner._run_llm_monitor_subjob).
    # Conditional: a not-due check writes nothing, so absence is legitimate (the card itself
    # says "no monthly check has run yet"); DDL applied by hand (docs/sql/llm-role-monitor-runs.sql),
    # so existence-only is what makes an un-applied table visible.
    _Store("llm_role_monitor_runs",      "Monthly AI decision-role check",            "maintenance", "monthly", False),
)


# ── The cron lanes (check ①) ──────────────────────────────────────────────────
@dataclass(frozen=True)
class _Lane:
    key: str
    label: str
    kind: str   # "daily" | "weekly"
    # Expected-fire tightening (2026-08-21, closes the "row survives a total DB
    # outage" gap — see the block comment below the table). Empty tuple = don't
    # grade this lane's freshness beyond the existing age-window logic above;
    # any non-empty tuple opts the lane into the "row exists but predates the
    # expected fire" check inside check_cron_liveness().
    fire_hours_et: tuple[int, ...] = ()
    fire_weekday: int | None = None   # date.weekday(): Mon=0..Sun=6; weekly lanes only
    # Daily lane whose Railway cron is weekday-only (`* * 1-5`): grade its age
    # with the Sat/Sun time removed (`_weekday_age`), so a normal weekend gap
    # doesn't read "later than daily cadence". Daily lanes only.
    weekdays_only: bool = False


# `fire_hours_et` / `fire_weekday` values below are ET-native and ALREADY carry
# margin past each lane's actual Railway-dashboard cron fire+write time (same
# "expect a row a couple hours after the latest possible write, never before"
# posture as the `expected_hour_et` column in `_INVENTORY` above). Railway Cron
# Job schedules are dashboard-managed, NOT repo-managed (see the ⚠️ note in
# docs/architecture.md's cron table and memory `project_cron_railway_migration`)
# — these hours are a DUPLICATE of that real source of truth, confirmed against
# the live Railway dashboard by the user on 2026-08-21, and must be updated by
# hand if a schedule is ever changed there. They deliberately do NOT need a
# per-lane DST adjustment: because they are ET-native (not fixed-UTC, unlike the
# Railway cron expressions themselves) and already margined, the ~1h seasonal
# drift a fixed-UTC cron shows across EST/EDT is absorbed by the same margin
# automatically — nothing here needs touching twice a year.
#
#   lane key      | fire_hours_et | fire_weekday
#   premarket     | (10,)         | —
#   scan          | (12,)         | —
#   intraday      | (13,)         | —   (weekdays_only: Railway `1-5`)
#   eod           | (19,)         | —   (weekdays_only: Railway `1-5`)
#   thesis        | (20,)         | 6 (Sunday)
#   maintenance   | (10,)         | 5 (Saturday)
#   broker        | (12, 18)      | —
_LANES: tuple[_Lane, ...] = (
    _Lane("premarket",   "Pre-market protective scan", "daily",  fire_hours_et=(10,)),
    _Lane("scan",        "Morning market scan",        "daily",  fire_hours_et=(12,)),
    # intraday (`30 15,16 * * 1-5`) and eod (`30 21 * * 1-5`) are weekday-only on
    # Railway (DEVELOPMENT.md cron table); premarket / scan / broker fire daily.
    # Weekday holidays need nothing extra: the cron still fires Mon-Fri and the
    # lane exits early with a heartbeat on a non-trading day.
    _Lane("intraday",    "Intraday pullback check",    "daily",  fire_hours_et=(13,), weekdays_only=True),
    _Lane("eod",         "End-of-day snapshot",        "daily",  fire_hours_et=(19,), weekdays_only=True),
    _Lane("thesis",      "Weekly thesis & debrief",    "weekly", fire_hours_et=(20,), fire_weekday=6),
    # Saturday housekeeping (cron_runner._run_maintenance): idempotent data
    # backfills. Registered here so a silent death is visible on 🩺 System
    # Trust — a lane that writes heartbeats nobody grades is a lane that can
    # stop firing unnoticed, which defeats the dead-man's-switch.
    _Lane("maintenance", "Weekly data backfills",      "weekly", fire_hours_et=(10,), fire_weekday=5),
    # SnapTrade broker sync (cron_runner._run_broker, F-244). "daily" matches
    # SNAPTRADE_BALANCE_STALE_HOURS=25's implicit cadence assumption. Same
    # registration rationale as `maintenance` above. Two distinct pre-setup
    # states, both safe: before the `broker` Railway cron service is even
    # scheduled, no row ever exists and this reads "unknown" (⚪); once it IS
    # scheduled but SnapTrade credentials aren't configured yet, _run_broker
    # returns 0 and the dispatcher still writes a fresh status="ok" heartbeat
    # every fire (the dormant no-op is a genuine successful run), so the lane
    # reads green — never "down" either way (2026-08-17 review finding: the
    # original comment here conflated these two states).
    #
    # fire_hours_et corrected 2026-08-24 (measured, not guessed): the
    # cron-broker Railway service's real Cron Schedule is "0 16,21 * * *"
    # (16:00 and 21:00 UTC) -- confirmed from the dashboard, not inferred.
    # In EDT that's 12:00/17:00 ET; in EST it's 11:00/16:00 ET. The previous
    # (14, 19) was never verified against the dashboard and didn't match
    # either -- two real captures (2026-08-23 17:02 ET, 2026-08-24 12:02 ET)
    # each landed ~2min after the true 17:00/12:00 ET slots. This did NOT
    # cause a wrong health signal: the deadline check below only uses
    # max(fire_hours_et), and 19 already safely exceeded the true max in
    # both DST states (17 EDT / 16 EST), so it was inaccurate documentation,
    # not a live bug. Using (12, 18) rather than the literal (12, 17): this
    # file's own header design principle (see the lane-table comment above)
    # is that the deadline should sit PAST each lane's fire+write time, not
    # exactly at it -- 17 would land exactly at the true EDT fire instant
    # (write lands ~17:02), leaving zero margin the way eod=(19,) has margin
    # past its own fire time. 18 restores that margin while still safely
    # exceeding the EST-equivalent max of 16 (Opus review finding, 2026-08-24).
    # 2026-11-01 (owner, U8 of docs/plans/account-snapshot-repair.md): the
    # schedule moved to "15 16,21 * * *" (12:15/17:15 ET EDT, 11:15/16:15 ET
    # EST) so the EST evening cash read lands 15 minutes after the 16:00 ET close;
    # (12, 18) still sits past both slots, so no change here.
    _Lane("broker",      "SnapTrade broker sync",       "daily", fire_hours_et=(12, 18)),
)


# ── Providers (check ③) ───────────────────────────────────────────────────────
_PROVIDERS: tuple[tuple[str, str], ...] = (
    ("finnhub",       "Live prices — Finnhub (primary)"),
    ("yahoo_finance", "Live prices — Yahoo Finance (secondary)"),
    ("fmp",           "Earnings calendar + profile — FMP"),
    ("supabase",      "Database — Supabase"),
    ("fred",          "Macro data — FRED"),
    # F-244: api_health.py has recorded a "snaptrade" source since the
    # broker-sync feature shipped, but this display list is the ONLY thing
    # that puts a source in front of the user — adding to api_health's
    # internal _stats dict does nothing on its own (found live, 2026-08-17:
    # a user hit "Couldn't reach SnapTrade" with no error detail visible
    # anywhere because this row was missing).
    ("snaptrade",     "Broker sync — SnapTrade"),
    # News feed (docs/plans/news-feed-restore.md): Yahoo retired the endpoint the
    # old feed used and every consumer read "no news" for weeks. A missing `news`
    # key records an error here, so 5 in a row grades red.
    ("yahoo_news",    "News feed — Yahoo Search"),
)


# ── In-session producer caches (check ④) ──────────────────────────────────────
# Keys that follow the None-on-failure offline contract. Read via
# util.get_or_offline so an offline None is preserved (never collapsed).
_CACHES: tuple[tuple[str, str], ...] = (
    ("_port_df_enriched",          "Portfolio holdings"),
    ("_risk_advisor_recs_cache",   "Risk alerts"),
    ("_corr_df_cache",             "Correlation analysis"),
    ("_actions_cache",             "Act-Today actions"),
    ("_div_recs_cache",            "Diversification advice"),
)


# ── Interactive write-outcome diagnostics (check ⑥) ────────────────────────────
# All dicts are shaped {"attempted": int, "saved": int, "error": str | None},
# written only on the APP-interactive path (Grow Today build in app.py) inside
# their own try/except. The cron lane's equivalent writes (cron_runner.py) have
# no Streamlit session to publish into — their outcome is console-logged only,
# not surfaced here.
_WRITE_OUTCOMES: tuple[tuple[str, str], ...] = (
    ("_rec_log_save_result",     "Buy recommendations log"),
    # grow-today-owns-buys: the "also cleared" (overflow_pick) rows are saved in
    # their OWN call, so a failure there must not hide behind a green buy log.
    ("_overflow_rec_save_result", "Also-cleared (overflow) log"),
    ("_gate_ledger_save_result", "Gate suppression ledger"),
    # Written on the Watchlist page, not Grow Today — "unknown" here is the
    # expected common case on any session that hasn't visited 📋 Watchlist yet.
    ("_wl_rec_save_result",      "Watchlist Ready-to-Enter log"),
    # Roadmap B2 (2026-09-13) — the 3 new gate-ledger capture sites, each on a
    # different page than the original _gate_ledger_save_result (which is
    # Grow Today's own 9-site capture). "unknown" is the expected common case
    # on any session that hasn't visited that specific page yet — same
    # reasoning as _wl_rec_save_result above. Added proactively (the reviewer
    # who shipped B2 flagged this as the exact dead-diagnostic shape System
    # Trust check 6 was built to close for the original key) rather than left
    # as a silent gap to be rediscovered later.
    ("_wl_gate_ledger_save_result", "Watchlist gate suppression capture (G-05/06/13)"),
    ("_rb_gate_ledger_save_result", "Rebalancer gate suppression capture (G-02)"),
    ("_an_gate_ledger_save_result", "Analysis gate suppression capture (G-18)"),
    # BuyWindowSplit Part 2 C3b-6 (2026-12-26): 🏠 Home's 📋 Watchlist lane writes its held /
    # downgraded cards with the page's builder. "unknown" is the expected case on a session where
    # Home built no lane card (before the open, after the close, a trend-hold or bear day, a Grow
    # Today day hold) -- same reasoning as the per-page keys above.
    ("_wl_lane_gate_ledger_save_result",
     "Home Watchlist-lane gate suppression capture (G-05/06/13/28/39/40)"),
)


# ── helpers ───────────────────────────────────────────────────────────────────
def _is_missing_table(exc: Exception) -> bool:
    s = str(exc).lower()
    return any(m in s for m in _MISSING_TABLE_MARKERS)


def _parse_date(v: Any) -> date | None:
    """Lenient date parse — handles a bare 'YYYY-MM-DD' or a full timestamptz
    ('YYYY-MM-DDTHH:MM:SS+00:00', e.g. model_predictions.made_at)."""
    if v is None:
        return None
    try:
        return date.fromisoformat(str(v)[:10])
    except Exception:
        return None


def _last_expected_daily_date(expected_hour_et: int) -> date | None:
    """The most recent trading day on which an unconditional daily lane firing
    at ~`expected_hour_et` should have written by now. If today is a trading day
    and that hour has passed, it's today; otherwise the most recent prior
    trading day. Returns None if the trading-calendar helper is unavailable."""
    try:
        from stock_analyzer import market_time
        from stock_analyzer.data import is_trading_day
    except Exception:
        return None
    try:
        now = market_time.now_et()
        d = market_time.today_et()
        if is_trading_day(d) and now.hour >= expected_hour_et:
            return d
        d = d - timedelta(days=1)
        # Bound the walk-back so a broken calendar can never loop forever.
        for _ in range(10):
            if is_trading_day(d):
                return d
            d = d - timedelta(days=1)
        return d
    except Exception:
        return None


def _last_expected_weekly_date(fire_weekday: int, expected_hour_et: int) -> date | None:
    """The most recent calendar date matching `fire_weekday` (Mon=0..Sun=6) that
    is on/before today — i.e. the weekly lane's expected fire date. Self-derives
    ET "now" via `market_time.now_et()` (mirrors `_last_expected_daily_date`
    exactly — NOT handed a `now` from the caller) so this can never be fed a
    non-ET fallback clock; returns None if `market_time` won't import, same as
    the daily helper. Calendar-weekday based, NOT trading-day based
    (thesis/maintenance run on Sun/Sat, non-trading days by design). If today
    IS that weekday but the expected hour hasn't passed yet, the fire hasn't
    happened today, so "expected" steps back to last week's occurrence. Never
    raises — returns None on any error."""
    try:
        from stock_analyzer import market_time
    except Exception:
        return None
    try:
        now = market_time.now_et()
        d = now.date()
        delta_days = (d.weekday() - fire_weekday) % 7
        candidate = d - timedelta(days=delta_days)
        if candidate == d and now.hour < expected_hour_et:
            candidate = candidate - timedelta(days=7)
        return candidate
    except Exception:
        return None


def _age(now: datetime, ts: datetime) -> timedelta:
    return now - ts


def _weekday_age(now: datetime, ran: datetime) -> timedelta:
    """`now - ran` minus the real elapsed time that falls on Saturday or Sunday
    (ET calendar days), for lanes whose cron is weekday-only. Both inputs must be
    tz-aware; day boundaries are ET-localized midnights so a DST weekend counts
    its true 25h/23h. Never negative. Beyond 30 days the weekend share is
    irrelevant (the lane is dead either way) so the raw age is returned."""
    from datetime import time as _time

    from stock_analyzer.market_time import ET

    age = now - ran
    if age <= timedelta(0):
        return timedelta(0)
    if age > timedelta(days=30):
        return age
    now_et, ran_et = now.astimezone(ET), ran.astimezone(ET)
    weekend = timedelta(0)
    d = ran_et.date()
    while d <= now_et.date():
        if d.weekday() >= 5:
            start = ET.localize(datetime.combine(d, _time.min))
            end = ET.localize(datetime.combine(d + timedelta(days=1), _time.min))
            lo, hi = max(start, ran_et), min(end, now_et)
            if hi > lo:
                weekend += hi - lo
        d += timedelta(days=1)
    return max(age - weekend, timedelta(0))


# ── ① cron liveness ───────────────────────────────────────────────────────────
def check_cron_liveness() -> list[dict]:
    """Read cron_heartbeat and grade each lane's recency. A lane with no
    heartbeat row yet is 'unknown' (not 'down') — silence right after this
    feature ships, or before a lane's first run, is not a failure. A lane whose
    latest run recorded status='failed' is 'down'.

    Lanes with `fire_hours_et` configured get an additional tightening: an
    otherwise-'ok' row that predates the lane's expected fire (this daily
    hour, or this week's `fire_weekday`+hour) downgrades to 'warn' — this
    catches a heartbeat write that silently failed during a total DB outage
    (the last-good row survives and would otherwise read fresh for up to
    _DAILY_LANE_OK_HOURS/_WEEKLY_LANE_OK_DAYS after the real failure). Only
    ever 'ok' → 'warn'; never overrides 'down'/'unknown'/'failed'."""
    from stock_analyzer import db

    try:
        heartbeats = db.load_cron_heartbeats()
    except Exception:
        heartbeats = None  # load_cron_heartbeats catches internally, but never trust a dep to
    if heartbeats is None:
        # Store unavailable — DB offline OR the cron_heartbeat DDL isn't applied.
        return [{
            "key": lane.key, "label": lane.label, "severity": "unknown",
            "last_run": None, "status": None,
            "detail": "heartbeat unavailable — DB offline, or the cron_heartbeat "
                      "table has not been created (apply its one-time DDL)",
        } for lane in _LANES]

    by_lane = {}
    for row in heartbeats:
        if isinstance(row, dict) and row.get("lane"):
            by_lane[str(row["lane"])] = row

    try:
        from stock_analyzer import market_time
        now = market_time.now_et()
    except Exception:
        now = datetime.now().astimezone()

    out: list[dict] = []
    for lane in _LANES:
        row = by_lane.get(lane.key)
        if row is None:
            out.append({
                "key": lane.key, "label": lane.label, "severity": "unknown",
                "last_run": None, "status": None,
                "detail": "no heartbeat recorded yet",
            })
            continue
        status = str(row.get("status") or "ok")
        raw = row.get("last_run_at")
        ran = None
        try:
            ran = datetime.fromisoformat(str(raw))
        except Exception:
            ran = None

        if ran is None:
            severity, detail = "unknown", "heartbeat present but timestamp unparseable"
        elif status == "failed":
            severity = "down"
            detail = f"last run FAILED — {str(row.get('detail') or '')[:120]}".rstrip(" —")
        else:
            try:
                age = _age(now, ran)
            except Exception:
                age = None
            if age is None:
                severity, detail = "unknown", "could not compute age"
            elif lane.kind == "weekly":
                if age <= timedelta(days=_WEEKLY_LANE_OK_DAYS):
                    severity, detail = "ok", f"fired {_ago(age)}"
                elif age <= timedelta(days=_WEEKLY_LANE_WARN_DAYS):
                    severity, detail = "warn", f"last fired {_ago(age)} — later than weekly cadence"
                else:
                    severity, detail = "down", f"last fired {_ago(age)} — weekly lane appears dead"
            else:  # daily
                graded = age
                note = ""
                if lane.weekdays_only:
                    try:
                        graded = _weekday_age(now, ran)
                    except Exception:
                        graded = age
                    if graded != age:
                        note = " (weekend not counted)"
                if graded <= timedelta(hours=_DAILY_LANE_OK_HOURS):
                    severity, detail = "ok", f"fired {_ago(age)}{note}"
                elif graded <= timedelta(days=_DAILY_LANE_WARN_DAYS):
                    severity, detail = "warn", f"last fired {_ago(age)}{note} — later than daily cadence"
                else:
                    severity, detail = "down", f"last fired {_ago(age)}{note} — daily lane appears dead"

            # Tightening (2026-08-21): the age-window grading above trusts the
            # last-known-good row's AGE, but during a total DB outage the
            # heartbeat write itself fails to save — the last-good row survives
            # and this lane would read "ok" for up to _DAILY_LANE_OK_HOURS /
            # _WEEKLY_LANE_OK_DAYS after a real failure, even though the
            # failure already fired an outage email through a DB-independent
            # channel (found live 2026-08-16: the `maintenance` lane read green
            # for days after a real outage). Only ever downgrades "ok" → "warn"
            # — never touches "down"/"unknown"/"failed", and never runs for a
            # lane with no `fire_hours_et` configured. Wrapped defensively so
            # this new logic can only ever leave the base result unchanged, not
            # make it worse.
            if severity == "ok" and lane.fire_hours_et:
                try:
                    if lane.fire_weekday is not None:
                        expected = _last_expected_weekly_date(
                            lane.fire_weekday, max(lane.fire_hours_et))
                    else:
                        expected = _last_expected_daily_date(max(lane.fire_hours_et))
                    # `ran` may round-trip from Supabase as UTC even though the
                    # write was ET-native (timestamptz) — normalize to ET so this
                    # compares against `expected` (always ET-native) on the same
                    # calendar date; otherwise an evening ET fire (eod/broker/
                    # thesis) can read a day later in UTC and mask a genuine
                    # single-period miss, worst in EST (winter).
                    from stock_analyzer import market_time as _mt
                    ran_et_date = ran.astimezone(_mt.ET).date()
                    if expected is not None and ran_et_date < expected:
                        severity = "warn"
                        detail = (
                            f"last good heartbeat is from {ran.date()}, but a run was "
                            f"expected by now — a scheduled fire may have failed without "
                            f"recording (a DB outage, or the run was killed, e.g. by a "
                            f"redeploy); check the lane's Railway Deploy Logs and your email."
                        )
                except Exception:
                    pass

        out.append({
            "key": lane.key, "label": lane.label, "severity": severity,
            "last_run": str(raw) if raw is not None else None,
            "status": status, "detail": detail,
        })
    return out


def _ago(age: timedelta) -> str:
    secs = max(0, int(age.total_seconds()))
    if secs < 3600:
        return f"{secs // 60}m ago"
    if secs < 86400:
        return f"{secs // 3600}h ago"
    return f"{secs // 86400}d ago"


# ── ② data-store existence + freshness (the DDL-catcher) ──────────────────────
def _probe_store(store: _Store) -> dict:
    from stock_analyzer import db

    base = {"table": store.table, "label": store.label, "lane": store.lane,
            "cadence": store.cadence, "severity": "unknown", "state": "unknown",
            "latest": None, "detail": "", "age_checked": False,
            "unconditional": store.unconditional}
    if not db.has_db():
        # DELIBERATE ASYMMETRY with check ③, which grades the same condition
        # "down" (see check_providers). Not an inconsistency to harmonise:
        # ② reports whether a STORE exists and is fresh, and with no
        # credentials it genuinely CANNOT know — "unknown" is the honest answer.
        # ③ reports whether the DATABASE is reachable, and "no credentials" is a
        # definite answer to that. ③ is stating the reason ② has to abstain.
        # Both are pinned by tests; "fixing" either to match the other reopens
        # the green-over-blind hole closed on 2026-08-17.
        base["state"], base["detail"] = "offline", "database unreachable"
        return base
    try:
        client = db._client()
        select_cols = store.date_col or "*"
        q = client.table(store.table).select(select_cols)
        if store.date_col:
            q = q.order(store.date_col, desc=True)
        rows = q.limit(1).execute().data
    except Exception as exc:
        if _is_missing_table(exc):
            base["state"], base["severity"] = "missing", "down"
            base["detail"] = "data store does not exist — setup step (DDL) not applied?"
        else:
            base["state"], base["severity"] = "error", "unknown"
            base["detail"] = str(exc)[:120]
        return base

    if not rows:
        base["state"] = "empty"
        # An unconditional daily with zero rows once due is mildly concerning
        # (amber); a conditional store with no rows yet is entirely normal.
        base["severity"] = "warn" if store.unconditional else "unknown"
        base["detail"] = "table exists, no rows yet"
        return base

    base["state"] = "present"
    latest = rows[0].get(store.date_col) if (store.date_col and isinstance(rows[0], dict)) else None
    base["latest"] = latest

    if store.unconditional and store.date_col and store.expected_hour_et is not None:
        latest_d = _parse_date(latest)
        expected = _last_expected_daily_date(store.expected_hour_et)
        if latest_d is None:
            base["severity"], base["detail"] = "unknown", "present (latest date unreadable)"
        elif expected is None:
            base["severity"], base["detail"] = "ok", f"latest {latest_d.isoformat()}"
        elif latest_d >= expected:
            base["severity"], base["detail"] = "ok", f"fresh — latest {latest_d.isoformat()}"
            base["age_checked"] = True
        else:
            base["age_checked"] = True
            base["severity"] = "warn"
            base["detail"] = f"stale — latest {latest_d.isoformat()}, expected {expected.isoformat()}"
    else:
        base["severity"] = "ok"
        _ld = _parse_date(latest)
        base["detail"] = f"exists — latest {_ld.isoformat()}" if _ld else "exists"
    return base


def check_data_stores() -> list[dict]:
    """Probe every store in the inventory. Never raises."""
    out: list[dict] = []
    for store in _INVENTORY:
        try:
            out.append(_probe_store(store))
        except Exception as exc:  # defense in depth — one bad probe can't sink the check
            out.append({"table": store.table, "label": store.label, "lane": store.lane,
                        "cadence": store.cadence, "severity": "unknown", "state": "error",
                        "latest": None, "detail": str(exc)[:120], "age_checked": False,
                        "unconditional": store.unconditional})
    return out


# ── ③ provider health ─────────────────────────────────────────────────────────
def check_providers() -> list[dict]:
    """Session-scoped provider health from api_health. A provider with zero
    calls this session is 'unknown' (⚪), not degraded."""
    try:
        from stock_analyzer import api_health
    except Exception:
        return []
    level_map = {"green": "ok", "yellow": "warn", "red": "down", "gray": "unknown"}
    out: list[dict] = []
    for source, label in _PROVIDERS:
        try:
            # Supabase special-case (2026-08-17). Without it this check showed a
            # fully GREEN 🩺 System Trust over an app that could read nothing:
            # with no credentials nothing ever CALLS Supabase, so calls == 0 →
            # "unknown" → which ranks 0 → chip_severity rolls up to "ok".
            # `has_db()` is a CREDENTIALS check, not reachability (db.py) — the
            # special-case is defensible only because credentials-missing
            # provably means the app can read nothing. Do NOT let this drift
            # into "has_db() means the DB is up"; that conflation already cost
            # us once in F-239.
            #
            # The reachable-but-broken case is handled SEPARATELY, in db.py's
            # `_record_db_error`. An earlier version of this comment claimed it
            # "needs no help here … real errors already grade this row red" —
            # that was WRONG, and a live outage test on 2026-08-17 disproved it:
            # db.py recorded every failure as a bare "error", and api_health
            # reaches red at auth_errors >= 1, rate_limits >= 3, or FIVE
            # consecutive plain errors,
            # so a wrong service-role key rendered this row AMBER over a
            # database that could not be read at all. db.py now classifies
            # 401/403/RLS as an "auth" event, which is red on the first
            # occurrence. Both halves are needed: this one for credentials
            # ABSENT, that one for credentials WRONG.
            # Function-level import, matching check_cron_liveness/_probe_store.
            if source == "supabase":
                from stock_analyzer import db as _db
                if not _db.has_db():
                    out.append({
                        "source": source, "label": label, "severity": "down",
                        "detail": "no Supabase credentials (SUPABASE_URL / "
                                  "SUPABASE_KEY not set) — the app cannot read "
                                  "holdings, trades or watchlist",
                    })
                    continue
            h = api_health.get_health(source)
            _lvl = h.get("level")
            severity = level_map.get(_lvl, "unknown") if isinstance(_lvl, str) else "unknown"
            calls = h.get("calls", 0) or 0
            if calls == 0:
                severity = "unknown"
                # Say WHY there were no calls. The bare "no calls this session"
                # is exactly the ambiguity that hid the green-over-blind defect
                # above: it read identically whether the provider was merely
                # unused or structurally unreachable.
                detail = ("credentials present, no calls recorded this session"
                          if source == "supabase" else "no calls this session")
            else:
                # api_health's "red" is a cumulative session-lifetime read (e.g.
                # rate_limits >= 3 never decays) — it can stay red long after the
                # provider actually recovered. consec_err == 0 means the MOST
                # RECENT call succeeded, so re-grade that as "warn" (recovered),
                # matching this module's own vocabulary ("warn = degraded but the
                # app still has the input... provider on a backup") instead of
                # showing a stale alarm for a live page.
                recovered = severity == "down" and (h.get("consec_err", 0) or 0) == 0
                if recovered:
                    severity = "warn"
                # `recovered` and `quota_only` below cannot both fire for the same
                # row: a quota-only history can only reach "down" via
                # consecutive_errors >= 5 (quotas alone caps at "yellow" in
                # api_health.get_health()), and any success resets that counter to
                # 0 — dropping the level straight to "yellow" before this function
                # ever sees "down". So a quota-only source with a trailing success
                # never reaches this block as "down" in the first place; `recovered`
                # is checked first purely for readability, not because ordering
                # matters here (test_providers_quota_then_success_recovers_without_
                # quota_wording pins this).
                # Quota-only degradation (2026-09-15, confirmed against FMP's own
                # support chat): FMP's free tier DOES include live quotes, but
                # restricts them to a small allowlist of symbols (~87, e.g.
                # AAPL/TSLA/AMZN) — any other ticker's quote call 402s ("Payment
                # Required") every single time, forever. That's a structural plan
                # boundary, not a fixable fault: no retry/backoff/key-rotation
                # clears it, and it will recur every session for a book that
                # doesn't happen to hold one of the allowlisted names. Grading
                # that identically to a misconfigured key (auth) or a genuine
                # rate-limit burst — both real, actionable incidents — trains the
                # owner to distrust a permanently-amber-at-worst backup source.
                # classify_error() already tags 402/"payment required"/"plan
                # limit" as its own "quota" event distinct from "error"/"auth"/
                # "rate_limit" — this only changes how THIS check reports that
                # existing classification. Gated on EVERY other failure class
                # being zero so a genuinely mixed fault (quota errors alongside
                # real parse/auth/rate-limit/generic errors) still reads "down".
                # Deliberately does NOT touch api_health.py's own "level", so
                # orchestrator._is_red()'s circuit-breaker (which skips a red
                # provider as a cross-check validator) is completely unaffected —
                # this is a DISPLAY-only re-grade, matching this module's
                # read-only/informing-only contract.
                #
                # Written against the FMP case above, but deliberately NOT
                # scoped to source == "fmp" — the same reasoning (a pure run of
                # 402s is a plan/billing boundary, never a fixable fault) applies
                # to any provider, including a primary. If Finnhub's own key ever
                # hits a billing wall, it should read "warn" here too, exactly
                # like a recovered burst does — the circuit-breaker still
                # red-skips it either way (see above).
                quota_only = (
                    severity == "down"
                    and (h.get("quotas", 0) or 0) > 0
                    and (h.get("auth_errors", 0) or 0) == 0
                    and (h.get("rate_limits", 0) or 0) == 0
                    and (h.get("errors", 0) or 0) == 0
                    and (h.get("parse_errors", 0) or 0) == 0
                )
                if quota_only:
                    severity = "warn"
                detail = f"{h.get('successes', 0)}/{calls} ok · last success {h.get('freshness', '—')}"
                if severity in ("warn", "down") and h.get("last_error"):
                    detail += f" · {str(h.get('last_error'))[:80]}"
                if recovered:
                    detail += " · recovered — most recent call succeeded"
                elif quota_only:
                    detail += (" · plan/quota limit — a known, expected free-tier "
                               "boundary, not an outage")
        except Exception as exc:
            severity, detail = "unknown", str(exc)[:120]
        out.append({"source": source, "label": label, "severity": severity, "detail": detail})
    return out


def check_broker_connection() -> list[dict]:
    """③ row for SnapTrade's own Robinhood connection / refresh health (#34c C2a).

    Reads the latest `broker_connection_status` row the broker cron wrote (never
    calls SnapTrade) and lets `broker_connection.decide` grade it: down for a
    disabled link or unavailable holdings, warn for a stale refresh / fills lag /
    partial read / a row the cron stopped refreshing, unknown (ranks 0) when it
    couldn't be checked. Always returns exactly one row: any exception here is
    caught and reported as an unknown row, so the row can't vanish."""
    try:
        from stock_analyzer import db as _db
        from stock_analyzer import market_time
        status = _db.load_latest_broker_connection_status()
        verdict = _bc.decide(status, now=market_time.now_et())
        return [_bc.system_trust_row(verdict)]
    except Exception:
        return [{"source": "broker_connection", "label": _bc.SYSTEM_TRUST_LABEL,
                 "severity": "unknown",
                 "detail": "Connection health not checked: the check itself failed"}]


# ── ④ in-session producer caches ──────────────────────────────────────────────
def check_caches(session_state: Any = None) -> list[dict]:
    """Report which producer caches populated this run. Read via
    util.get_or_offline so an offline None is preserved. None → 'unknown'
    (a page may simply not have been visited yet this session, or Home is still
    populating them further down the same cold run), a real value → 'ok'. This
    check emits ONLY 'ok'/'unknown' — never 'warn'/'down' — so it can't elevate
    the chip anyway (unknown ranks 0). compute_health() still excludes it from
    the chip rollup explicitly: forward-defense so that if this check ever grew
    a degraded severity, a legitimately-unset-on-a-cold-run cache still couldn't
    false-positive the top-of-Home chip."""
    from stock_analyzer import util

    container: Any = session_state
    if container is None:
        try:
            import streamlit as st
            container = st.session_state
        except Exception:
            container = {}

    out: list[dict] = []
    for key, label in _CACHES:
        try:
            val = util.get_or_offline(container, key)
            loaded = val is not None
        except Exception:
            loaded = False
            val = None
        out.append({
            "key": key, "label": label,
            "severity": "ok" if loaded else "unknown",
            "loaded": loaded,
            "detail": "loaded this run" if loaded else "not loaded this session",
        })
    return out


# ── ⑥ interactive write-outcome diagnostics ────────────────────────────────────
def check_write_outcomes(session_state: Any = None) -> list[dict]:
    """Grade the outcome of writes the app ATTEMPTS on the current interactive
    render (Grow Today build) — distinct from check ② (does a table exist and
    look fresh at all) because this answers "did TODAY's attempt actually
    succeed", closing the gap where a silently swallowed write failure was
    indistinguishable from a healthy no-op.

    Severity:
      key ABSENT from session_state -> 'unknown' (not attempted this session —
        Grow Today hasn't built yet, a Locked Setup guard skipped the write, or
        a read-only session where the write is never attempted). Must NEVER
        read as "no gate fired" / "nothing to record" — that is a materially
        different, ATTEMPTED-and-confirmed-clean state (see below).
      key present, error truthy -> 'down' (attempted and failed — exactly the
        class this check exists to surface).
      key present, error falsy, saved < attempted -> 'warn' (partial upsert;
        some rows silently dropped).
      key present, error falsy, attempted > 0, saved >= attempted -> 'ok'.
      key present, error falsy, attempted == 0 -> 'ok', "nothing to record" —
        an attempted, CONFIRMED-clean run, not the same as unknown/absent.
    Never raises."""
    container: Any = session_state
    if container is None:
        try:
            import streamlit as st
            container = st.session_state
        except Exception:
            container = {}

    out: list[dict] = []
    for key, label in _WRITE_OUTCOMES:
        try:
            result = container.get(key) if hasattr(container, "get") else None
        except Exception:
            result = None
        try:
            if result is None:
                out.append({"key": key, "label": label, "severity": "unknown",
                            "detail": "not attempted this session"})
                continue
            attempted = int(result.get("attempted") or 0)
            saved = int(result.get("saved") or 0)
            error = result.get("error")
            if error:
                severity, detail = "down", f"write failed — {str(error)[:120]}"
            elif attempted and saved < attempted:
                severity, detail = "warn", f"partial write — saved {saved}/{attempted}"
            elif attempted:
                severity, detail = "ok", f"saved {saved}/{attempted}"
            else:
                severity, detail = "ok", "nothing to record this run"
        except Exception as exc:
            severity, detail = "unknown", f"could not grade — {str(exc)[:120]}"
        out.append({"key": key, "label": label, "severity": severity, "detail": detail})
    return out


# ── rollup ────────────────────────────────────────────────────────────────────
_SEVERITY_RANK = {"ok": 0, "unknown": 0, "warn": 1, "down": 2}


def _worst(*severities: str) -> str:
    worst = "ok"
    for s in severities:
        if _SEVERITY_RANK.get(s, 0) > _SEVERITY_RANK.get(worst, 0):
            worst = s
    return worst


# ── ⑤ reference-data shelf life ───────────────────────────────────────────────
def check_reference_data() -> list[dict]:
    """Grade hand-maintained static reference tables for staleness.

    Thin adapter over `reference_shelf.shelf_status()` into this module's row
    shape. AWARENESS ONLY, and reported OFF the Home chip (see compute_health)
    — a stale table is a chore to schedule, not an incident to react to.

    Each row states the CONSEQUENCE, not just an age: per
    `feedback_recommendation_transparency`, never surface a bare number the
    user has to interpret."""
    try:
        from stock_analyzer.reference_shelf import shelf_status
        rows = shelf_status()
    except Exception:
        return []

    out: list[dict] = []
    for row in rows or []:
        detail = row.get("detail") or ""
        consequence = row.get("consequence") or ""
        if row.get("severity") in ("warn", "down") and consequence:
            detail = f"{detail} — {consequence}"
        out.append({
            "key":      row.get("key"),
            "label":    row.get("label"),
            "severity": row.get("severity", "unknown"),
            "detail":   detail,
            "location": row.get("location"),
        })
    return out


# ── ⑦ data-quality / maintenance findings ─────────────────────────────────────
def check_data_quality(session_state: Any = None) -> list[dict]:
    """Thin adapter over `data_maintenance.run_all_checks()` into this
    module's row shape (F1 orphan-cache / F2a-c duplicate-insert / F4
    state-transition findings, docs/plans/data-maintenance-framework.md,
    Phase 1). AWARENESS ONLY, and reported OFF the Home chip AND off
    chip_severity/pipeline (see compute_health) — an accumulating orphaned
    cache row or an accidental duplicate paste is a standing chore to clean
    up, not an incident to react to; same reasoning as check ⑤'s exclusion.

    Resolves held/watchlist/discovery-universe tickers the same defensive
    way `cron_runner.py`'s own sub-job ⓪ does: a failed resolution degrades
    to `None` for THAT roster only (2026-10-02 review M1 — a collapsed
    empty set() here reads identically to "genuinely not held/watchlisted/
    discovered" to the orphan-cache check, silently misreporting a held
    ticker with an aging cache row as an undisclosed orphan whenever any
    ONE of these three reads fails), never aborts the whole check.
    `session_state` (SectorSetInApp) is read only for the Home bundle cache
    `_last_held_data` (Yahoo sector / industry per held name, via
    `util.get_or_offline`); a name with no bundle there falls back to the
    sector cache.
    """
    try:
        from stock_analyzer import db
        from stock_analyzer import data_maintenance
        from stock_analyzer.reference_data import resolve_universe_or_none

        held_df = db.load_holdings_or_none()
        held = (
            set(held_df["Ticker"].astype(str).str.upper())
            if held_df is not None else None
        )

        wl = db.load_watchlist_or_none()
        watchlist = {str(t).strip().upper() for t in wl} if wl is not None else None

        du_payload, _, _du_err = resolve_universe_or_none("discovery_universe")
        discovery = (
            {str(t).strip().upper() for bucket in du_payload.values() for t in bucket}
            if du_payload is not None else None
        )

        # SectorSetInApp: ⑦'s sector row also needs each held name's asset type (a fund can't be
        # given a sector), Yahoo's sector / industry (the Home bundle when this session has one,
        # else the sector cache) and the owner-settings copy. Curated names need no label.
        from stock_analyzer import owner_sectors, sector_coverage
        from stock_analyzer.portfolio import TICKER_SECTORS
        from stock_analyzer.util import get_or_offline

        provider_labels = (
            sector_coverage.provider_labels_for(
                held, curated=TICKER_SECTORS,
                held_data=get_or_offline(session_state, "_last_held_data"),
                cache_loader=db.load_sector_cache)
            if held is not None else {}
        )
        return data_maintenance.run_all_checks(
            held, watchlist, discovery,
            asset_types=sector_coverage.asset_types_from_df(held_df),
            provider_labels=provider_labels,
            owner_snap=owner_sectors.snapshot(),
        )
    except Exception as exc:
        return [{
            "key": "data_quality_error", "label": "Data-quality checks",
            "severity": "unknown",
            "detail": f"could not run — {str(exc)[:160]}",
        }]


def compute_health(session_state: Any = None, include_quality: bool = False) -> dict:
    """Run all seven checks and roll up a chip severity. Never raises.

    `chip_severity` is the worst of checks ①②③⑥ (cron / data stores /
    providers / write outcomes). Two checks are reported on the page but
    deliberately EXCLUDED from the chip:

      ④ session caches — excluded to avoid cold-load false positives.
      ⑤ reference-data shelf life — excluded because it is a STANDING
        CONDITION, not a transient fault. Every other check reports something
        that is either broken now or fine now; a stale ticker universe stays
        stale for weeks until a human does manual work. Rolling it into the
        chip would park a permanent amber on Home that the user cannot clear
        today — and they would learn to ignore the chip that ALSO says "a cron
        lane has died." Desensitizing the safety instrument costs far more than
        the drift being reported.

    A 7th check, ⑦ data-quality / maintenance findings (`check_data_quality`,
    F1/F2a-c/F4), is ALSO excluded from the chip and `pipeline`, for the same
    "standing chore, not an incident" reasoning as ⑤ — an orphaned cache row
    or an accidental duplicate paste accumulates over weeks and is cleaned up
    on the owner's own schedule, not something the Home chip should ever
    flip amber over.

    `include_quality` (2026-10-02 review M3): check ⑦ is a real DB scan
    (paginated reads across 8 cache tables plus 3 sibling duplicate-insert
    checks) that is excluded from the chip and shown nowhere except the
    🩺 System Trust page itself — yet `get_health()` was unconditionally
    computing and discarding it on every Home cold-load/5-minute refresh.
    Default `False` so Home's hot-path call skips it entirely; the System
    Trust page passes `include_quality=True` to actually see it. Returns
    `None` for "quality" (never `[]`) when skipped — `check_data_quality`
    itself always returns a NON-EMPTY list when it runs (one row per check:
    12 on a normal run — one per orphan-cache table plus the 4 duplicate
    checks — and 5 when the held/watchlist/discovery rosters are offline;
    a single error row if it raises — corrected
    2026-10-13, the earlier "at least 8 rows" predated the 2026-10-02 M1
    roster fix), so `None` is an unambiguous "not requested this call",
    not a collapsed offline read.

    Returns "ok" | "warn" | "down"; the Home chip renders only for
    "warn"/"down"."""
    try:
        from stock_analyzer import market_time
        computed_at = market_time.now_et().isoformat()
    except Exception:
        computed_at = None

    def _safe(fn, *args):
        try:
            return fn(*args)
        except Exception:
            return []

    lanes = _safe(check_cron_liveness)
    stores = _safe(check_data_stores)
    providers = _safe(check_providers) + _safe(check_broker_connection)
    caches = _safe(check_caches, session_state)
    reference = _safe(check_reference_data)
    writes = _safe(check_write_outcomes, session_state)
    quality = _safe(check_data_quality, session_state) if include_quality else None

    # NB: `reference`, `caches` and `quality` are deliberately absent from
    # `pipeline` — see the docstring. The guarantee is structural, not merely
    # test-asserted: none of these three lists is ever appended below, so no
    # severity any of them produces can reach chip_severity/n_warn/n_down
    # regardless of how degraded it reads. `writes` is, by contrast,
    # DELIBERATELY INCLUDED: unlike ④/⑤/⑦ it is a same-session pass/fail
    # signal, not a cold-load cache (④) or a standing chore (⑤/⑦) — it can
    # legitimately emit warn/down for a real swallowed write failure, which
    # is precisely the class of problem the Home chip exists to surface.
    pipeline = [x["severity"] for x in lanes] + \
               [x["severity"] for x in stores] + \
               [x["severity"] for x in providers] + \
               [x["severity"] for x in writes]
    chip = _worst(*pipeline) if pipeline else "ok"

    n_down = sum(1 for s in pipeline if s == "down")
    n_warn = sum(1 for s in pipeline if s == "warn")

    return {
        "lanes": lanes,
        "stores": stores,
        "providers": providers,
        "caches": caches,
        "reference": reference,
        "writes": writes,
        "quality": quality,
        "chip_severity": chip,
        "n_down": n_down,
        "n_warn": n_warn,
        "computed_at": computed_at,
    }


def get_health(force: bool = False, ttl_sec: int = 300, include_quality: bool = False) -> dict:
    """Session-memoized compute_health — recompute at most once per `ttl_sec`
    so the Home chip doesn't re-probe the DB on every rerun. Falls back to a
    direct compute when there's no Streamlit session (tests / headless).

    `include_quality` (2026-10-02 review M3) is forwarded to compute_health
    so Home's hot-path call (no args) never pays for check ⑦'s DB scan,
    while 🩺 System Trust's call (`include_quality=True`) actually gets it.
    A cache entry built WITHOUT quality must not be served to a caller that
    now wants it — tracked via the cached data's own "quality" key (`None`
    means "not computed", never collapsed via `or`), so Home building the
    cache first can't silently starve System Trust of check ⑦ for the rest
    of the TTL window."""
    try:
        import streamlit as st
        from stock_analyzer import market_time
        now = market_time.now_et().timestamp()
        cache = st.session_state.get("_system_health_cache")
        _cache_has_quality = (
            isinstance(cache, dict)
            and isinstance(cache.get("data"), dict)
            and cache["data"].get("quality") is not None
        )
        if (not force and isinstance(cache, dict)
                and (now - cache.get("_ts", 0)) < ttl_sec
                and (not include_quality or _cache_has_quality)):
            return cache["data"]
        data = compute_health(st.session_state, include_quality=include_quality)
        st.session_state["_system_health_cache"] = {"_ts": now, "data": data}
        return data
    except Exception:
        # No Streamlit session (tests / headless) — compute directly, unmemoized.
        return compute_health(include_quality=include_quality)

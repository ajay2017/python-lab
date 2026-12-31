"""
Persistence layer — reads/writes holdings, watchlist, and trades to Supabase.

SECURITY MODEL (single-user, server-side Streamlit Cloud):
    - Streamlit secret `[supabase] key` MUST be the secret/service-role key
      (sb_secret_* in the new key format, or the legacy service_role JWT),
      NOT the publishable/anon key. The secret key bypasses RLS and stays
      server-side only (Streamlit secrets are never sent to the browser).
    - RLS is ENABLED on all three tables in the public schema with a single
      policy per table that grants ALL operations to the service_role.
      Anon/authenticated roles have no matching policy, so a leaked
      publishable key cannot access data — defense in depth.

One-time SQL to set up RLS (run in Supabase SQL Editor):

    ALTER TABLE public.holdings        ENABLE ROW LEVEL SECURITY;
    ALTER TABLE public.watchlist       ENABLE ROW LEVEL SECURITY;
    ALTER TABLE public.trades          ENABLE ROW LEVEL SECURITY;
    ALTER TABLE public.recommendations ENABLE ROW LEVEL SECURITY;
    ALTER TABLE public.manual_stops    ENABLE ROW LEVEL SECURITY;
    ALTER TABLE public.fundamentals_cache ENABLE ROW LEVEL SECURITY;
    ALTER TABLE public.sector_cache       ENABLE ROW LEVEL SECURITY;

    DROP POLICY IF EXISTS "Allow all (service role)" ON public.holdings;
    DROP POLICY IF EXISTS "Allow all (service role)" ON public.watchlist;
    DROP POLICY IF EXISTS "Allow all (service role)" ON public.trades;
    DROP POLICY IF EXISTS "Allow all (service role)" ON public.recommendations;
    DROP POLICY IF EXISTS "Allow all (service role)" ON public.manual_stops;
    DROP POLICY IF EXISTS "Allow all (service role)" ON public.fundamentals_cache;
    DROP POLICY IF EXISTS "Allow all (service role)" ON public.sector_cache;

    CREATE POLICY "Allow all (service role)" ON public.holdings
        FOR ALL TO service_role USING (true) WITH CHECK (true);
    CREATE POLICY "Allow all (service role)" ON public.watchlist
        FOR ALL TO service_role USING (true) WITH CHECK (true);
    CREATE POLICY "Allow all (service role)" ON public.trades
        FOR ALL TO service_role USING (true) WITH CHECK (true);
    CREATE POLICY "Allow all (service role)" ON public.recommendations
        FOR ALL TO service_role USING (true) WITH CHECK (true);
    CREATE POLICY "Allow all (service role)" ON public.manual_stops
        FOR ALL TO service_role USING (true) WITH CHECK (true);
    CREATE POLICY "Allow all (service role)" ON public.fundamentals_cache
        FOR ALL TO service_role USING (true) WITH CHECK (true);
    CREATE POLICY "Allow all (service role)" ON public.sector_cache
        FOR ALL TO service_role USING (true) WITH CHECK (true);

Table schema (run once if tables don't exist):

    create table if not exists holdings (
        id         bigint primary key generated always as identity,
        ticker     text    not null unique,
        shares     numeric not null check (shares > 0),
        avg_cost   numeric not null check (avg_cost > 0),
        updated_at timestamptz default now()
    );

If the holdings table predates the unique constraint, run this once to
add it (required for save_holdings' upsert path — without the constraint
the atomic upsert + sweep pattern degrades to delete-then-insert):

    ALTER TABLE public.holdings
        ADD CONSTRAINT holdings_ticker_unique UNIQUE (ticker);

    create table if not exists watchlist (
        id       bigint primary key generated always as identity,
        ticker   text not null unique,
        added_at timestamptz default now()
    );

    create table if not exists trades (
        id               bigint primary key generated always as identity,
        ticker           text    not null,
        action           text    not null,
        shares           numeric not null check (shares > 0),
        price            numeric not null check (price > 0),
        cost_basis       numeric,
        realized_pnl     numeric,
        notes            text,
        trigger_type     text default 'MANUAL',
        signal_seen      text,
        followed_signal  text,
        deviation_reason text,
        lesson           text,
        lesson_category  text,
        traded_at        timestamptz default now()
    );

If trades table already exists, run this once to add the decision-journal columns:

    ALTER TABLE trades ADD COLUMN IF NOT EXISTS signal_seen      text;
    ALTER TABLE trades ADD COLUMN IF NOT EXISTS followed_signal  text;
    ALTER TABLE trades ADD COLUMN IF NOT EXISTS deviation_reason text;
    ALTER TABLE trades ADD COLUMN IF NOT EXISTS lesson           text;
    ALTER TABLE trades ADD COLUMN IF NOT EXISTS lesson_category  text;

Decision-context capture (Concept E, Phase 1 — added 2026-07-17). A frozen,
schema-versioned snapshot of the state of the world at each interactive Buy/Sell
write (composite verdict seen, macro regime, portfolio beta/concentration,
active-recommendation load). Optional: until the column exists, save_trade drops
it and retries, so trade logging runs exactly as before (the snapshot ships
inert until DDL is applied). Never written by broker/screenshot/split imports or
the recalculate_from_trades replay — retroactive/batch writes carry no live
decision context.

    ALTER TABLE trades ADD COLUMN IF NOT EXISTS decision_context jsonb;

Pre-Mortem Protocol (Concept C, Phase 1 — added 2026-07-17). Before a
prospective LIVE Buy writes, the investor is shown an app-generated case
against the trade (composite pillar concern, portfolio-concentration impact,
macro/earnings context) and must write a falsifiable pre-commitment before the
trade is recorded. premortem_case_against stores the 3 generated
counterarguments (jsonb; None if the LLM call failed — the pre-commitment
field, not the LLM output, is the hard requirement). premortem_commitment
stores the investor's own required text. Optional: until these columns exist,
save_trade drops them and retries, so trade logging runs exactly as before
(inert until DDL is applied). Never written by broker/screenshot/split imports,
the recalculate_from_trades replay, or any SELL — scoped to prospective LIVE
Buy decisions only (exit friction is bad; entry friction is the point).

    ALTER TABLE trades ADD COLUMN IF NOT EXISTS premortem_case_against jsonb;
    ALTER TABLE trades ADD COLUMN IF NOT EXISTS premortem_commitment   text;

Pre-Commitment Enforcement (docs/plans/premortem-enforcement.md — added
2026-08-03). Extracts a structured, checkable price trigger from the free-text
premortem_commitment above (LLM, ONE-SHOT at BUY-submission time —
stock_analyzer/premortem_monitor.py::extract_trigger()) so a daily,
zero-LLM-cost check (detect_premortem_triggers()) can confront the investor
with a dedicated Act Today card when the stated condition has actually fired
and they're still holding. premortem_trigger_direction is 'below', 'above', or
'not_checkable' (the commitment stated no explicit numeric price — a
qualitative condition like "if guidance disappoints" can never be
mechanically checked, so this is a genuine, permanent state, not "not yet
attempted"; distinguished from the pre-extraction state where BOTH columns
are NULL). premortem_trigger_price is the RAW (pre-split) price the investor
stated — detect_premortem_triggers() divides it by the ticker's cumulative
split ratio since the governing lot's buy_date (tax_advisor._build_open_lots)
before comparing to current price history. Optional: until these columns
exist, save_trade drops them and retries (inert until DDL is applied). Same
scope as premortem_commitment — LIVE Buy only, never broker/screenshot/split
imports, recalculate_from_trades, or any SELL. Extraction is one-shot and
never retried (the trades grid is delete-only — app.py:21225-21248 — so a
failed extraction stays unmonitored for that trade, same fail-open posture as
every other best-effort AI surface in this app).

    ALTER TABLE trades ADD COLUMN IF NOT EXISTS premortem_trigger_price     numeric;
    ALTER TABLE trades ADD COLUMN IF NOT EXISTS premortem_trigger_direction text;

Idempotency key (2026-08-04 audit finding — added same day). A retried/
double-submitted interactive save (e.g. an impatient double-click on
"Confirm" past the session-state dedup guard) could create a duplicate
trade row with no DB-level backstop, unlike recommendations/daily_snapshots
which use real unique-constraint upserts. idempotency_key is a UUID
generated ONCE at record-staging time (app.py, when the review card is
built) and reused verbatim if the same staged record is submitted twice —
a UNIQUE index rejects the second insert as a no-op instead of creating a
second row. Deliberately NOT a blanket unique constraint on business
columns (ticker/action/shares/price/traded_at): broker_import.py's
classify_against_existing already correctly allows multiple identical-
content rows for legitimate same-day multi-fills via its own
existing_count allowance, and a table-wide constraint would break that.
Broker/screenshot/split-import writes never set this column — Postgres
unique indexes don't enforce uniqueness across NULLs, so those paths are
unaffected. Optional: until the column/index exist, save_trade drops the
key and retries, so trade logging runs exactly as before (the backstop
ships inert until DDL is applied).

    ALTER TABLE trades ADD COLUMN IF NOT EXISTS idempotency_key text;
    CREATE UNIQUE INDEX IF NOT EXISTS trades_idempotency_key_unique
        ON trades (idempotency_key) NULLS DISTINCT;
    -- NULLS DISTINCT is Postgres's default (multiple NULLs never collide) —
    -- stated explicitly so a future Postgres default change or a copy-paste
    -- into a NULLS NOT DISTINCT context can't silently break the
    -- broker/screenshot/split-import exemption this design depends on.

Recommendations log (added 2026-05-26 — first-seen capture of every pick
surfaced by Today's Brief so you can audit the App's recommendation
history over time):

    create table if not exists recommendations (
        id               bigint primary key generated always as identity,
        ticker           text not null,
        rec_date         date not null,
        rec_type         text not null,          -- 'new_pick' | 'add_winner' | 'buy_candidate' | 'enter_now'
        surfaced_at      timestamptz default now(),
        price_at_surface numeric,                -- price snapshot at first-surface (for would-have-gained math)
        composite_score  numeric,
        momentum_score   numeric,
        sector           text,
        conviction       text,                   -- 'high' | 'moderate' | 'unverified' | NULL
        verdict          text,                   -- 'confirmed' | 'mixed' | 'caution' | 'unverified' | NULL
        thesis           text,
        constraint recommendations_unique_per_day
            unique (ticker, rec_date, rec_type)
    );

    create index if not exists recommendations_rec_date_idx
        on public.recommendations (rec_date desc);

If recommendations table already exists (created before 2026-05-26), run
this once to add the price_at_surface column for the History page:

    alter table public.recommendations
        add column if not exists price_at_surface numeric;

Pillar-score capture (added 2026-08-01, feeds Portfolio Q&A's rec-outcome
"why" answers — see docs/plans/portfolio-qa.md). Before this, only the bare
composite_score was persisted; the 4-pillar breakdown that explains WHY a
score landed where it did was computed in memory at brief-build time
(app.py's t_score/bq_score/val_score/s_score) and discarded. Optional: until
these columns exist, save_recommendations drops them and retries, so the
recommendation log keeps working exactly as before (inert until DDL is
applied). Forward-only — existing rows stay NULL, nothing is backfilled.

    ALTER TABLE public.recommendations ADD COLUMN IF NOT EXISTS t_score  numeric;
    ALTER TABLE public.recommendations ADD COLUMN IF NOT EXISTS bq_score numeric;
    ALTER TABLE public.recommendations ADD COLUMN IF NOT EXISTS val_score numeric;

Sizing capture (F-249 Phase 2, added 2026-08-23 — plan
docs/plans/sizing-calibration.md). Records WHAT SIZE the app suggested at the
moment it surfaced a recommendation, so Phase 3 can later measure the take rate
(actual shares bought / suggested shares) and the risk-per-trade that implies.
None of this was recoverable retroactively: the suggested share count was
computed at render time and discarded, the trend bucket that drove the old
formula was never recorded, and F-249 changed the formula anyway — so a backfill
would splice two different investment policies onto one axis. Forward-only, and
rec_sizing_version exists so a future formula change can never be silently
compared across the boundary. Optional/inert until applied, exactly like the
pillar scores above. Semantics worth knowing when querying:
  * rec_sizing_version NOT NULL with rec_shares NULL  = captured, and the app
    deliberately suggested NO size (one share over the single-name ceiling, or
    price at/below the ATR stop).
  * all four NULL = pre-capture; OR a rec_type that never carries a size
    (buy_candidate rows never do — only new_pick and add_winner); OR a
    required sizing INPUT was unavailable, so the engine produced no sizing
    dict at all (no bundle stop for a held name, or no portfolio value). That
    third case is reachable post-DDL, so "all NULL" does not imply "before the
    cutoff" — Phase 3 must filter on a non-null rec_shares, not on rec_date.
  * FIRST WRITER OF THE DAY WINS (the upsert ignores duplicates), and on most
    days that is the 9:30 ET cron scan lane, not the interactive session. So
    the captured size is the MORNING-SCAN suggestion, not an intraday
    recompute at the price the user actually traded at. That is the better
    take-rate denominator — stable and single-valued — but it is not "what was
    on screen when I clicked buy".

    ALTER TABLE public.recommendations ADD COLUMN IF NOT EXISTS rec_shares          numeric;
    ALTER TABLE public.recommendations ADD COLUMN IF NOT EXISTS rec_stop            numeric;
    ALTER TABLE public.recommendations ADD COLUMN IF NOT EXISTS rec_portfolio_value numeric;
    ALTER TABLE public.recommendations ADD COLUMN IF NOT EXISTS rec_sizing_version  integer;

Watchlist ENTER_NOW capture (added 2026-09-09 — grades 📋 Watchlist's
ENTER_NOW verdict through this same Recommendations History pipeline, closing
the gap where it was the only rec_type never persisted/measured). Fresh
entries and add-to-existing calls are both captured (a deliberate decision —
match_recs_to_trades/compute_outcomes already grade an add-to-existing
correctly off the matched trade's own fill price/shares, never the position's
blended cost basis), so `already_held` records WHICH case a given row was —
whether the ticker was already a holding at the moment the ENTER_NOW card was
captured — for provenance only, not to change how the row is graded. NULL for
every existing row and every other rec_type (this column is only ever set by
the enter_now capture path). Optional/inert until applied, exactly like the
pillar-score and sizing columns above.

    ALTER TABLE public.recommendations ADD COLUMN IF NOT EXISTS already_held boolean;

Watchlist lane call (added 2026-12-28, EnterNowCapturesGrowVetoed + GrowHeldNotNewNextDay): what the
Watchlist lane CALLED on an enter_now name that day (stock_analyzer/watchlist_lane_call.py owns the
vocabulary and the two readers). `lane_call` is the grading tag (the cron and, later, the 📋 Watchlist
page write it); `email_call` is the CRON's call (the D-B "newly Ready" diff reads it), filled by
`update_enter_now_email_call` on a row the page wrote first. Both NULL = a legacy row (before this
column). Optional/inert until applied, like every column above; a missing column is stripped on a
PGRST204 and `save_recommendations` reports it in `stripped` (the cron reddens the lane).

    ALTER TABLE public.recommendations ADD COLUMN IF NOT EXISTS lane_call text;
    ALTER TABLE public.recommendations ADD COLUMN IF NOT EXISTS email_call text;

Composite-weights version stamp (added 2026-09-23 — Phase 4 of the
data-foundation strategy, docs/plans/data-foundation-strategy.md). COMPOSITE_WEIGHTS
has changed its actual weight VALUES exactly once in this project's history
(commit 6dc1197, 2026-07-09, splitting the 3-pillar formula into the current
4-pillar one), and no row persisted before this column existed says which
regime produced its composite_score. weights_version stamps
constants.COMPOSITE_WEIGHTS_VERSION at the shared write boundary in
save_recommendations — unconditionally, for every row, regardless of what the
caller's own record dict supplies — so a future weight change can never be
silently compared against a historical score produced under the old weights.
NULL on a row means "not-yet-backfilled" (a state that should only exist
between this deploy and the owner running the backfill UPDATE below), NOT
"unknown regime" — mirroring rec_sizing_version's own NULL semantics above: a
reader hitting NULL should fall back to `rec_date < '2026-07-09'` as the
regime signal. Optional/inert until applied, exactly like the pillar-score and
sizing columns above. Forward-only capture; the historical backfill is a
separate one-time pair of UPDATEs the owner runs by hand once the column
exists:

    ALTER TABLE public.recommendations ADD COLUMN IF NOT EXISTS weights_version integer;
    UPDATE public.recommendations SET weights_version = 1 WHERE rec_date <  '2026-07-09';
    UPDATE public.recommendations SET weights_version = 2 WHERE rec_date >= '2026-07-09';

Manual stops (added 2026-05-29 — user-set stop overrides recorded when
the Brief's "raise stop" recommendation is actioned. Without this the
recommendation re-fires every render because the system has no record
the user acted on it):

    create table if not exists manual_stops (
        id            bigint primary key generated always as identity,
        ticker        text not null unique,
        stop_price    numeric not null check (stop_price > 0),
        set_at        timestamptz default now(),
        note          text,
        source_action text                            -- e.g. 'review_tighten_only' / 'review_trim_and_tighten' / 'manual'
    );

    -- R5 C9c (ManualStopSplit; run 2026-12-09, docs/sql/manual-stops-split-adjusted.sql):
    -- which split a stop was adjusted for. Additive; the loader selects * so it works
    -- before and after this runs.
    alter table public.manual_stops
        add column if not exists split_adjusted_through date,   -- ET ex-date of the latest split stop_price was adjusted for
        add column if not exists split_adjusted_from numeric    -- stop_price before that adjustment (audit)
            check (split_adjusted_from is null or split_adjusted_from > 0);

    -- Last-known-good fundamentals fallback (load_all serves this when the live
    -- .info leg is sparse and the profile-only FMP refill can't, bounded by
    -- FUNDAMENTALS_CACHE_MAX_AGE_DAYS). Optional: until created, the app runs
    -- live-only exactly as before (load/save degrade to no-ops).
    create table if not exists fundamentals_cache (
        ticker      text primary key,
        financials  jsonb not null,
        fetched_at  timestamptz not null default now()
    );

    -- Last-known sector fallback (bundle_loader write-throughs a live .info
    -- sector and reads this when .info comes back sparse). Sector is near-static
    -- so a cached value never goes stale. Optional: until created, load/save
    -- no-op and an unmapped holding on a thin-.info day falls to "Other" as before.
    create table if not exists sector_cache (
        ticker     text primary key,
        sector     text not null,
        updated_at timestamptz not null default now()
    );

    -- Daily snapshots — Tier B day-over-day P&L baseline (added 2026-06-09).
    -- Prior-close snapshot of held positions; the positions day-P&L =
    --   current marked value − this baseline value + today's trade cash.
    -- Optional: until created, load_recent_snapshots returns empty and
    -- save_daily_snapshot no-ops, so the app runs exactly as before (the
    -- held-only "Today's P&L (held)" mark). Written once per trading day when
    -- the market is CLOSED, so close_price is the final settled close.
    create table if not exists public.daily_snapshots (
        snapshot_date date    not null,
        ticker        text    not null,
        shares        numeric not null check (shares > 0),
        close_price   numeric not null check (close_price > 0),
        created_at    timestamptz default now(),
        primary key (snapshot_date, ticker)
    );
    alter table public.daily_snapshots enable row level security;
    drop policy if exists "Allow all (service role)" on public.daily_snapshots;
    create policy "Allow all (service role)" on public.daily_snapshots
        for all to service_role using (true) with check (true);

    -- Last-known-good bundle cache — data-resilience fallback (added 2026-06-10).
    -- load_all write-throughs the raw history + info here on every successful
    -- fetch; when the history/bundle providers (Yahoo only now) ALL fail it serves
    -- this aged copy (with a staleness banner) instead of "Could not load".
    -- Optional: until created, load returns None / save no-ops, so the app keeps
    -- today's fail-loud behaviour. System cache (not user data) — but gated by
    -- the read-only guard anyway since it's a write.
    create table if not exists public.bundle_cache (
        ticker       text primary key,
        history_json text not null,
        info         jsonb,
        fetched_at   timestamptz not null default now()
    );
    alter table public.bundle_cache enable row level security;
    drop policy if exists "Allow all (service role)" on public.bundle_cache;
    create policy "Allow all (service role)" on public.bundle_cache
        for all to service_role using (true) with check (true);

    -- scanner_cache: single-row (id=1) snapshot of the LATEST sector scan, so the
    -- Home buy-candidate / Grow-Today new-pick lists populate on a COLD load
    -- WITHOUT the user running the ~20s scanner. The GitHub Actions cron writes it
    -- post-open each trading day (mode=scan); a manual full scan refreshes it too.
    -- The whole scan DataFrame is stored as JSON so Home reconstructs
    -- scanner_results EXACTLY (every column preserved). Until created, load returns
    -- None and the app behaves exactly as today (candidates empty until a manual
    -- scan). System cache (not user data) — gated by the read-only guard anyway.
    create table if not exists public.scanner_cache (
        id           integer primary key,        -- always 1 (single user)
        results_json text not null,
        scan_date    date,
        source       text,                        -- 'cron' | 'app'
        scanned_at   timestamptz not null default now()
    );
    alter table public.scanner_cache enable row level security;
    drop policy if exists "Allow all (service role)" on public.scanner_cache;
    create policy "Allow all (service role)" on public.scanner_cache
        for all to service_role using (true) with check (true);

    -- alert_state: single-row (id=1) dedup state for the protective-alert cron
    -- (exit-discipline Phase 3). Until created, load returns None / save no-ops,
    -- so the cron degrades to "always send" (no double-send guard) but still works.
    create table if not exists public.alert_state (
        id                 integer primary key,
        last_emailed_date  text,
        last_fingerprint   text,
        updated_at         timestamptz not null default now()
    );
    alter table public.alert_state enable row level security;
    drop policy if exists "Allow all (service role)" on public.alert_state;
    create policy "Allow all (service role)" on public.alert_state
        for all to service_role using (true) with check (true);

    -- account_cash: single-row (id=1) NET cash balance for account-level views
    -- (account-baseline v1; v4 allows NEGATIVE = a margin debit, so the column is
    -- signed numeric). Until created, load returns None and the app behaves exactly
    -- as today (equity-only, with a nudge to set cash). The same table the
    -- Robinhood MCP sync would later auto-populate.
    create table if not exists public.account_cash (
        id            integer primary key,
        cash_balance  numeric not null default 0,
        note          text,
        updated_at    timestamptz not null default now(),
        broker_as_of  timestamptz   -- selected account's SnapTrade holdings refresh stamp (docs/sql/c5-account-cash-broker-as-of.sql); NULL = hand entry or not recorded; read by cash_as_of.decide
    );
    alter table public.account_cash enable row level security;
    drop policy if exists "Allow all (service role)" on public.account_cash;
    create policy "Allow all (service role)" on public.account_cash
        for all to service_role using (true) with check (true);

    -- account_flows: external cash-flow ledger for growth-vs-contributions
    -- (account-baseline v2). Rows: 'baseline' (opening contributed-capital
    -- anchor), 'deposit' (+), 'withdrawal' (-). amount is always POSITIVE; the
    -- type carries the sign. Until created, load returns [] and the growth view
    -- stays hidden (cash + total-value v1 still works). The same ledger a broker
    -- sync would later auto-populate from transfer history.
    create table if not exists public.account_flows (
        id          bigint generated always as identity primary key,
        flow_date   date not null,
        flow_type   text not null,
        amount      numeric not null,
        note        text,
        created_at  timestamptz not null default now()
    );
    alter table public.account_flows enable row level security;
    drop policy if exists "Allow all (service role)" on public.account_flows;
    create policy "Allow all (service role)" on public.account_flows
        for all to service_role using (true) with check (true);

    -- account_daily_snapshots: ONE row per calendar day of account-level
    -- leverage/margin-cushion history (the daily_snapshots table has real
    -- per-ticker history; the live leverage/call-distance readout on the
    -- Account page has never persisted anything until this table). Written
    -- once per trading day by the EOD cron, reusing that SAME run's
    -- daily_snapshots rows — never a second fetch. cash_balance/net_equity/
    -- leverage/cushion/call_distance_pct are all NULL when the account_cash
    -- record is missing or stale (> ACCOUNT_CASH_STALE_DAYS old) at write
    -- time — staleness must be VISIBLE as a gap in this history, never
    -- backfilled with a guess. gross_book and maintenance_rate are always
    -- populated (they don't depend on cash at all). No backfill is possible
    -- once this ships — the daily cash/margin figures were never recorded
    -- before now, so this history starts from ship date forward only.
    -- Optional: until created, load returns None / save no-ops, so the EOD
    -- cron step degrades to a logged no-op and the Account page's new
    -- Leverage & Margin Cushion chart shows its "not enough data yet" state,
    -- exactly like Capital Trend does before daily_snapshots accumulates.
    create table if not exists public.account_daily_snapshots (
        snapshot_date     date    not null primary key,
        gross_book        numeric not null check (gross_book >= 0),
        cash_balance      numeric,          -- signed; negative = margin debit; NULL = cash unknown/stale at write
        net_equity        numeric,          -- gross_book + cash_balance; NULL unless cash fresh
        leverage          numeric,          -- gross_book / net_equity when net_equity > 0; else NULL
        cushion           numeric,          -- $ cushion, verbatim from margin.call_distance(); NULL when no debit / cash unknown / stale
        call_distance_pct numeric,          -- % decline to a call (call_distance sign convention); NULL same rule as cushion
        maintenance_rate  numeric not null, -- constants.MARGIN_MAINTENANCE_RATE frozen at write time
        cash_as_of        timestamptz,      -- the account_cash.updated_at the cash came from; NULL when no record
        created_at        timestamptz default now()
    );
    alter table public.account_daily_snapshots enable row level security;
    drop policy if exists "Allow all (service role)" on public.account_daily_snapshots;
    create policy "Allow all (service role)" on public.account_daily_snapshots
        for all to service_role using (true) with check (true);

    -- analyst_coverage: Ideas Inbox — one row per analyst research article
    -- (Phase 1: capture + review; awareness context only, never a gate).
    -- Ships INERT until this DDL is applied; load returns empty DataFrame.
    create table if not exists analyst_coverage (
        id               bigint primary key generated always as identity,
        ticker           text not null,
        company          text,
        article_date     date not null,
        report_type      text,
        analysts         jsonb not null default '[]'::jsonb,
        consensus_rating text,
        avg_pt           numeric,
        high_pt          numeric,
        low_pt           numeric,
        thesis           jsonb default '[]'::jsonb,
        catalysts        jsonb default '[]'::jsonb,
        risks            jsonb default '[]'::jsonb,
        raw_text         text,
        source           text default 'cnbc_pro',
        created_at       timestamptz default now()
    );
    alter table analyst_coverage enable row level security;
    create policy "service_role_all_analyst_coverage" on analyst_coverage
        for all to service_role using (true) with check (true);

    -- api_quota_log: daily API call counter per provider (Option 2 data health).
    -- Ships INERT until this DDL + function are applied; get_daily_quota returns
    -- None and the chip hides the field; soft-cap gate stays open (fail-safe).
    create table if not exists api_quota_log (
        provider   text    not null,
        log_date   date    not null default current_date,
        call_count integer not null default 0,
        primary key (provider, log_date)
    );
    alter table api_quota_log enable row level security;
    create policy "service_role_all_api_quota_log" on api_quota_log
        for all to service_role using (true) with check (true);

    -- Atomic increment (avoids read-modify-write race under concurrent requests)
    create or replace function public.increment_api_quota(p_provider text)
    returns void language plpgsql as $$
    begin
        insert into public.api_quota_log (provider, log_date, call_count)
        values (p_provider, current_date, 1)
        on conflict (provider, log_date)
        do update set call_count = public.api_quota_log.call_count + 1;
    end;
    $$;

    -- thesis_erosion_cache: daily adversarial erosion score per held ticker
    -- (Thesis Red Team Agent, Phase 1 — shipped 2026-07-23). One row per
    -- (ticker, score_date). score_date is ET ISO date from _today_et().
    -- counter_evidence is null in Phase 1; populated with Haiku bear-case
    -- bullets in Phase 2. signals_snapshot MUST include composite_today for
    -- the 5-session-ago composite lookback used in future rows.
    -- Optional: until created, load returns None / save no-ops; the Red Team
    -- tab shows only live-computed (non-cached) scores on trading days.
    create table if not exists public.thesis_erosion_cache (
        ticker           text        NOT NULL,
        score_date       text        NOT NULL,
        erosion_score    numeric     NOT NULL,
        erosion_label    text        NOT NULL,
        counter_evidence jsonb,
        signals_snapshot jsonb       NOT NULL,
        created_at       timestamptz DEFAULT now(),
        PRIMARY KEY (ticker, score_date)
    );
    alter table public.thesis_erosion_cache enable row level security;
    drop policy if exists "Allow all (service role)" on public.thesis_erosion_cache;
    create policy "Allow all (service role)" on public.thesis_erosion_cache
        for all to service_role using (true) with check (true);

    -- debate_cache: stores Bull vs Bear structured debate results per (ticker, debate_type, debate_date).
    -- debate_type: 'entry' (from Grow Today) | 'exit' (Phase 2, Exit Advisor).
    -- debate_date: ET ISO date string from _today_et(). transcript = [{round, agent, text}] list.
    -- Until table created: load returns None, save no-ops.
    create table if not exists public.debate_cache (
        ticker          text        NOT NULL,
        debate_type     text        NOT NULL,
        debate_date     text        NOT NULL,
        verdict         text,
        key_dispute     text,
        bull_case_score numeric,
        bear_case_score numeric,
        grounded        boolean,
        transcript      jsonb       NOT NULL,
        corpus_snapshot jsonb       NOT NULL,
        created_at      timestamptz DEFAULT now(),
        PRIMARY KEY (ticker, debate_type, debate_date)
    );
    alter table public.debate_cache enable row level security;
    drop policy if exists "Allow all (service role)" on public.debate_cache;
    create policy "Allow all (service role)" on public.debate_cache
        for all to service_role using (true) with check (true);

    -- structural_scan_cache: daily portfolio-level structural vulnerability
    -- narrative (Structural Vulnerability Scanner, Phase 1). ONE row per
    -- scan_date (ET ISO date via _today_et()) — this is a portfolio-wide
    -- synthesis, not per-ticker. blast_radius/cluster_snapshot/risk_budget_snapshot
    -- are the exact evidence used to generate narrative, kept for audit.
    -- narrative is null if the Haiku call failed — a failed/empty result is
    -- NEVER written (the caller only calls save when narrative succeeded), so a
    -- transient failure can be retried immediately rather than caching a
    -- placeholder for the rest of the day.
    -- Until table created: load returns None, save no-ops; the tab still renders
    -- the quantitative Blast Radius panel live and shows the generate button.
    create table if not exists public.structural_scan_cache (
        scan_date            text        NOT NULL,
        narrative            text,
        blast_radius         jsonb       NOT NULL,
        cluster_snapshot     jsonb       NOT NULL,
        risk_budget_snapshot jsonb       NOT NULL,
        created_at           timestamptz DEFAULT now(),
        PRIMARY KEY (scan_date)
    );
    alter table public.structural_scan_cache enable row level security;
    drop policy if exists "Allow all (service role)" on public.structural_scan_cache;
    create policy "Allow all (service role)" on public.structural_scan_cache
        for all to service_role using (true) with check (true);

    -- price_xcheck_history: persists the already-shipped price cross-check result
    -- (orchestrator.crosscheck_price/crosscheck_batch) once per Eastern trading
    -- day per held ticker (Information Asymmetry Detector, Phase 1). ONE row per
    -- (ticker, check_date). Written from the interactive Home page path (day-
    -- deduped via a session flag), NOT from cron — the premarket cron path never
    -- calls the cross-provider validator today, so writing from cron would add a
    -- new per-ticker second-provider fetch every run; the interactive path
    -- already computes this for free every 5 minutes via _cached_price_xcheck.
    -- Enables a day-over-day "widened since X" annotation on the existing red
    -- banner — impossible before this table existed (the prior check was a
    -- 5-minute TTL cache with zero history).
    -- Until table created: load returns None, save no-ops; the banner renders
    -- exactly as it does today, with no trend annotation.
    -- ESDP O4 F10: primary_pc / other_pc (each source's prior close) and measured_at (when the
    -- reading was taken) let the stop-dispute lag read say WHICH side lagged; the write is
    -- phase-aware (stock_analyzer/xcheck_history_write.py). Existing DBs:
    -- docs/sql/price-xcheck-history-prev-closes.sql; without it the save strips the three columns.
    create table if not exists public.price_xcheck_history (
        ticker           text        NOT NULL,
        check_date       text        NOT NULL,
        primary_source   text,
        validator_source text,
        prev_gap_pct     numeric,
        live_gap_pct     numeric,
        ok               boolean     NOT NULL,
        created_at       timestamptz DEFAULT now(),
        primary_pc       numeric,
        other_pc         numeric,
        measured_at      timestamptz,
        PRIMARY KEY (ticker, check_date)
    );
    alter table public.price_xcheck_history
        add column if not exists primary_pc  numeric,
        add column if not exists other_pc    numeric,
        add column if not exists measured_at timestamptz;
    alter table public.price_xcheck_history enable row level security;
    drop policy if exists "Allow all (service role)" on public.price_xcheck_history;
    create policy "Allow all (service role)" on public.price_xcheck_history
        for all to service_role using (true) with check (true);

    -- stop_dispute_closes (DisputeGraceRepeats, S2b day 2; owner A' 2026-12-30): the record that
    -- lets the SECOND consecutive disputed close be decided. One row per (ticker, close_session,
    -- writer): in the session after close_session the two price sources put that held name's last
    -- close on either side of its stop. Written insert-if-absent by the app (writer 'app'; the
    -- read-only viewer never writes), never updated or deleted, and listed as protected in
    -- data_maintenance. Which writers the day-2 read counts: STOP_DISPUTE_DAY2_WRITERS in
    -- constants.py. Until the table exists: save fails (recorded as a Supabase error) and the load
    -- returns None, so a second disputed close reads as a fresh watch. Existing DBs:
    -- docs/sql/stop-dispute-closes.sql (applied by the owner 2026-12-31).
    CREATE TABLE IF NOT EXISTS public.stop_dispute_closes (
        ticker          TEXT        NOT NULL,
        close_session   DATE        NOT NULL,
        seen_session    DATE        NOT NULL,
        kind            TEXT        NOT NULL DEFAULT 'prior_close',
        writer          TEXT        NOT NULL DEFAULT 'app',
        stop            NUMERIC,
        primary_close   NUMERIC,
        history_close   NUMERIC,
        primary_label   TEXT,
        validator_label TEXT,
        measured_at     TIMESTAMPTZ,
        written_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (ticker, close_session, writer),
        CONSTRAINT stop_dispute_closes_kind   CHECK (kind = 'prior_close'),
        CONSTRAINT stop_dispute_closes_writer CHECK (writer IN ('app', 'cron')),
        CONSTRAINT stop_dispute_closes_order  CHECK (seen_session > close_session)
    );
    ALTER TABLE public.stop_dispute_closes ENABLE ROW LEVEL SECURITY;
    DROP POLICY IF EXISTS "Allow all (service role)" ON public.stop_dispute_closes;
    CREATE POLICY "Allow all (service role)" ON public.stop_dispute_closes
        FOR ALL TO service_role USING (true) WITH CHECK (true);

    -- regime_scenario_cache: daily portfolio-level regime-aware adversarial
    -- scenario narrative (Regime-Aware Adversarial Stress Testing, Phase 1).
    -- ONE row per scan_date (ET ISO date via _today_et()) — portfolio-wide, not
    -- per-ticker. Composes structural_scanner.blast_radius() + macro_calendar's
    -- FRED regime detector + cross_asset's USD signal into one Haiku-narrated
    -- compound scenario. scenario_narrative is null only if the Haiku call
    -- failed, but a failed/empty result is NEVER written (the caller only calls
    -- save when scenario_narrative succeeded), so a transient failure can be
    -- retried immediately rather than caching a placeholder for the rest of the
    -- day. Until table created: load returns None, save no-ops; the expander
    -- still shows the generate button.
    create table if not exists public.regime_scenario_cache (
        scan_date             text        NOT NULL,
        scenario_narrative    text,
        indicator_watchlist   jsonb,
        blast_radius_snapshot jsonb       NOT NULL,
        regime_snapshot       jsonb       NOT NULL,
        cross_asset_snapshot  jsonb       NOT NULL,
        created_at            timestamptz DEFAULT now(),
        PRIMARY KEY (scan_date)
    );
    alter table public.regime_scenario_cache enable row level security;
    drop policy if exists "Allow all (service role)" on public.regime_scenario_cache;
    create policy "Allow all (service role)" on public.regime_scenario_cache
        for all to service_role using (true) with check (true);

    -- catalyst_stress_cache: daily portfolio-level Catalyst-Specific Stress
    -- narrative (D4, Agentic Intelligence Roadmap v2). ONE row per scan_date —
    -- portfolio-wide, not per-ticker. Same shape/degradation contract as
    -- regime_scenario_cache above: narrative is NEVER written on a failed/empty
    -- Haiku call, so a transient failure can be retried immediately. Until
    -- table created: load returns None, save no-ops; the expander still shows
    -- the generate button.
    create table if not exists public.catalyst_stress_cache (
        scan_date             text        NOT NULL,
        narrative             text,
        ranked_snapshot       jsonb       NOT NULL,
        blast_radius_snapshot jsonb       NOT NULL,
        clusters_snapshot     jsonb       NOT NULL,
        created_at            timestamptz DEFAULT now(),
        PRIMARY KEY (scan_date)
    );
    alter table public.catalyst_stress_cache enable row level security;
    drop policy if exists "Allow all (service role)" on public.catalyst_stress_cache;
    create policy "Allow all (service role)" on public.catalyst_stress_cache
        for all to service_role using (true) with check (true);

    -- thesis_cluster_cache: daily portfolio-level Hidden Same-Bet Detector
    -- result (Agentic Intelligence Roadmap v2, D1). ONE row per scan_date —
    -- portfolio-wide, not per-ticker. Semantically clusters held positions'
    -- saved buy theses (Haiku) to find groups secretly betting on the same
    -- underlying assumption, then classifies each cluster unverified/
    -- possible/confirmed against correlation_clusters() in pure Python
    -- (never an LLM judgment call). clusters is an empty JSON array when
    -- Haiku found no shared assumption — a VALID result, not a failure; a
    -- genuine failure (no API key, timeout, malformed response) is never
    -- written (the caller only calls save when the Haiku call succeeded),
    -- so a transient failure can be retried immediately rather than caching
    -- a placeholder for the rest of the day. Until table created: load
    -- returns None, save no-ops; the section still shows the generate button.
    create table if not exists public.thesis_cluster_cache (
        scan_date       text        NOT NULL,
        clusters        jsonb       NOT NULL,
        thesis_snapshot jsonb       NOT NULL,
        truncated       boolean     DEFAULT false,
        created_at      timestamptz DEFAULT now(),
        PRIMARY KEY (scan_date)
    );
    alter table public.thesis_cluster_cache enable row level security;
    drop policy if exists "Allow all (service role)" on public.thesis_cluster_cache;
    create policy "Allow all (service role)" on public.thesis_cluster_cache
        for all to service_role using (true) with check (true);

    -- missed_opportunity_cache: daily portfolio-level Missed-Opportunity
    -- Pattern result (Agentic Intelligence Roadmap v2, O1). ONE row per
    -- scan_date — portfolio-wide, not per-ticker. Finds a descriptive
    -- pattern across engine "new_pick" recommendations never acted on
    -- (Haiku), verified in pure Python against a closed set of categorical
    -- fields (sector/price_band/composite_band/verdict/outcome_label) — a
    -- non-conforming ticker is dropped from its pattern, never rendered as
    -- if it fit. patterns is an empty JSON array when Haiku found no
    -- coherent pattern — a VALID result, not a failure; a genuine failure
    -- (no API key, timeout, malformed response) is never written (the
    -- caller only calls save when the Haiku call succeeded), so a
    -- transient failure can be retried immediately rather than caching a
    -- placeholder for the rest of the day. Until table created: load
    -- returns None, save no-ops; the section still shows the generate button.
    create table if not exists public.missed_opportunity_cache (
        scan_date       text        NOT NULL,
        patterns        jsonb       NOT NULL,
        missed_snapshot jsonb       NOT NULL,
        created_at      timestamptz DEFAULT now(),
        PRIMARY KEY (scan_date)
    );
    alter table public.missed_opportunity_cache enable row level security;
    drop policy if exists "Allow all (service role)" on public.missed_opportunity_cache;
    create policy "Allow all (service role)" on public.missed_opportunity_cache
        for all to service_role using (true) with check (true);

    -- Phase 1 ETF support (docs/plans/etf-multi-asset-support.md §11, F-279).
    -- Nullable asset_type discriminator ("stock" | "etf") on the three tables
    -- that key a decision to a specific instrument, NULL -> "stock" backfilled
    -- at read time via stock_analyzer.asset_type.normalize (same convention
    -- as every other legacy-column backfill in this file). Every write path
    -- degrades gracefully pre-DDL via the existing "optional column, drop and
    -- retry" mechanism, so applying this at any time is safe and needs no
    -- coordinated deploy. `kinds` on broker_position_snapshot is the broker's
    -- own ground-truth {TICKER: asset_type} map (SnapTrade instrument.kind),
    -- additive to the existing `positions` payload.
    ALTER TABLE public.holdings        ADD COLUMN IF NOT EXISTS asset_type text;
    ALTER TABLE public.trades          ADD COLUMN IF NOT EXISTS asset_type text;
    ALTER TABLE public.recommendations ADD COLUMN IF NOT EXISTS asset_type text;
    ALTER TABLE public.broker_position_snapshot ADD COLUMN IF NOT EXISTS kinds jsonb;

    -- SnapTrade broker integration (Robinhood sync via SnapTrade REST
    -- middleware — docs/plans/snaptrade-broker-integration.md). Three new
    -- tables + one trades column. Until this DDL is applied, has_snaptrade()
    -- checks env credentials only (unaffected) but every load/save below
    -- no-ops / returns None or [] exactly like every other optional table in
    -- this file, so the app runs exactly as before.

    -- snaptrade_config: single-row (id=1) connection state — NEVER the
    -- Client ID / Consumer Key themselves (a Personal SnapTrade API key,
    -- Railway env vars only, per the plan's "Credential storage" section).
    create table if not exists public.snaptrade_config (
        id                        integer primary key,
        brokerage_authorization_id text,
        status                    text not null default 'disconnected',
        connected_at              timestamptz,
        last_full_sync_at         timestamptz,
        last_txn_sync_at          timestamptz,   -- last COMPLETED transaction sync (TJDate C2b)
        constraint snaptrade_config_single_row check (id = 1)
    );
    -- Existing installs: docs/sql/snaptrade-config-txn-sync.sql (idempotent).
    alter table public.snaptrade_config add column if not exists last_txn_sync_at timestamptz;
    alter table public.snaptrade_config enable row level security;
    drop policy if exists "Allow all (service role)" on public.snaptrade_config;
    create policy "Allow all (service role)" on public.snaptrade_config
        for all to service_role using (true) with check (true);

    -- broker_position_snapshot: single-row (id=1) capture of what the BROKER
    -- reported holding, so 🏠 Home can warn that Portfolio Value disagrees with
    -- the broker WITHOUT putting a SnapTrade call on its render path (1 +
    -- N-accounts calls at 15s each = a 90s worst-case stall on the app's most
    -- rerun page). The `broker` cron already fetches these payloads to pick the
    -- main account and discards them, so persisting costs ZERO extra API calls.
    --
    -- Only the BROKER side is stored. The book side is diffed live on every
    -- render, so correcting a mis-logged trade clears the warning immediately
    -- instead of nagging until tomorrow's cron — that asymmetry is the whole
    -- design, not an implementation detail.
    --
    -- SINGLE-ROW JSONB, not per-ticker rows, and this is load-bearing: a
    -- per-ticker table admits a PARTIAL write, and a ticker missing from it
    -- reads as "the broker doesn't hold it" ⇒ a FABRICATED drift on a correct
    -- book. Delete-then-insert is worse (a crash mid-way empties the table and
    -- every holding reads app_only). A single-row upsert is atomic.
    -- `all_accounts_ok` false means some linked account didn't respond at
    -- capture time, so a clean diff cannot rule out drift in the unread one.
    create table if not exists public.broker_position_snapshot (
        id              integer primary key,
        positions       jsonb   not null,
        account_ids     jsonb,
        all_accounts_ok boolean not null default false,
        captured_at     timestamptz not null default now(),
        constraint broker_position_snapshot_single_row check (id = 1)
    );
    alter table public.broker_position_snapshot enable row level security;
    drop policy if exists "Allow all (service role)" on public.broker_position_snapshot;
    create policy "Allow all (service role)" on public.broker_position_snapshot
        for all to service_role using (true) with check (true);

    -- snaptrade_pending_imports: a notification/reminder queue, NEVER a
    -- source of truth — Option A trade-log flow means a row here only
    -- becomes a real `trades` row when the user completes the Log Trade form
    -- (thesis/pre-mortem/decision context), never auto-written by the cron.
    create table if not exists public.snaptrade_pending_imports (
        id                bigint generated always as identity primary key,
        snaptrade_txn_id  text not null,
        ticker            text not null,
        action            text not null check (action in ('BUY', 'SELL')),
        shares            numeric not null check (shares > 0),
        price             numeric not null check (price > 0),
        trade_date        date not null,
        raw_json          jsonb,
        status            text not null default 'pending',  -- 'pending' | 'logged' | 'dismissed'
        fetched_at        timestamptz not null default now(),
        executed_at       timestamptz,  -- R7J: Robinhood's fill time (UTC); NULL = unknown. trade_date stays the order PLACEMENT ET date. DDL: docs/sql/snaptrade-pending-imports-executed-at.sql
        unique (snaptrade_txn_id)
    );
    alter table public.snaptrade_pending_imports enable row level security;
    drop policy if exists "Allow all (service role)" on public.snaptrade_pending_imports;
    create policy "Allow all (service role)" on public.snaptrade_pending_imports
        for all to service_role using (true) with check (true);

    -- snaptrade_income_events: dividends/interest/fees — DISPLAY/TREND ONLY.
    -- Deliberately NEVER read by stock_analyzer/account.py's Modified Dietz
    -- return math (that would inflate net_contributed_capital and suppress
    -- reported growth% — see the plan's "Modified Dietz integrity" section).
    -- Only account_flows (below) may feed that calculation.
    create table if not exists public.snaptrade_income_events (
        id                bigint generated always as identity primary key,
        snaptrade_txn_id  text,             -- SnapTrade activity id for dedup; null for
                                            -- broker feeds that don't expose a stable id.
                                            -- Partial unique index below (WHERE NOT NULL).
        event_type        text not null check (event_type in ('dividend', 'interest', 'fee')),
        ticker            text,             -- null for account-level interest/fees
        amount            numeric not null,
        event_date        date not null,
        fetched_at        timestamptz not null default now()
    );
    create unique index if not exists snaptrade_income_events_txn_id_unique
        on public.snaptrade_income_events (snaptrade_txn_id)
        where snaptrade_txn_id is not null;
    alter table public.snaptrade_income_events enable row level security;
    drop policy if exists "Allow all (service role)" on public.snaptrade_income_events;
    create policy "Allow all (service role)" on public.snaptrade_income_events
        for all to service_role using (true) with check (true);

    -- trades.broker_txn_id: Tier-1 exact-match dedup key for the SnapTrade
    -- sync (Tier-2 is the same content-match key F-87 CSV import already
    -- uses — see broker_sync.classify_transactions). NULLS DISTINCT is
    -- Postgres's default (same reasoning as trades_idempotency_key_unique
    -- above) so existing manual/CSV rows with no broker_txn_id never collide.
    -- Optional: until this column/index exist, save_trade drops the key and
    -- retries (same graceful-degradation pattern as every other optional
    -- trades column), so trade logging runs exactly as before.
    ALTER TABLE trades ADD COLUMN IF NOT EXISTS broker_txn_id text;
    CREATE UNIQUE INDEX IF NOT EXISTS trades_broker_txn_id_unique
        ON trades (broker_txn_id) NULLS DISTINCT;

    -- situational_category (F-233 V2 — Self Track Record): buy-time "what kind
    -- of read was this?" tag, one of decision_journal.SITUATIONAL_CATEGORIES.
    -- BUY-only, optional free-form journal input — never gates/sizes/suppresses
    -- a recommendation. Optional: until this column exists, save_trade drops
    -- it and retries, same graceful-degradation pattern as every other
    -- optional trades column.
    ALTER TABLE trades ADD COLUMN IF NOT EXISTS situational_category text;

    -- snaptrade_income_events.snaptrade_txn_id: added post-ship to dedup
    -- re-fetches of the same 90-day window (the original table lacked this
    -- column; ALTER + partial index are idempotent on subsequent runs).
    ALTER TABLE public.snaptrade_income_events
        ADD COLUMN IF NOT EXISTS snaptrade_txn_id text;
    CREATE UNIQUE INDEX IF NOT EXISTS snaptrade_income_events_txn_id_unique
        ON public.snaptrade_income_events (snaptrade_txn_id)
        WHERE snaptrade_txn_id IS NOT NULL;

    -- account_flows.snaptrade_txn_id: added post-ship (2026-08-24 review) to
    -- dedup re-fetches of the same 90-day window, mirroring the
    -- snaptrade_income_events fix above exactly. Without this, every
    -- CONTRIBUTION/WITHDRAWAL SnapTrade reports gets re-inserted on every
    -- broker-cron run (2x/day) for as long as it stays inside the lookback
    -- window, inflating net_contributed_capital and silently understating
    -- reported account growth%. save_account_flows() below is inert (no-ops)
    -- until this migration is applied.
    --
    -- MANUAL FOLLOW-UP after applying this (Opus reviewer, 2026-08-24): this
    -- migration only stops FUTURE duplication. Pre-fix duplicate rows already
    -- in account_flows have snaptrade_txn_id = NULL, so the partial unique
    -- index does not match them — the fix does not retroactively collapse
    -- them, and net_contributed_capital stays inflated until they are
    -- manually reviewed/deleted. Query
    -- `select flow_date, flow_type, amount, count(*) from account_flows
    --  where note = 'Synced via SnapTrade (Robinhood)' group by 1,2,3
    --  having count(*) > 1;` to find candidates, then delete all but one row
    -- per group before/after applying the ALTER above.
    ALTER TABLE public.account_flows
        ADD COLUMN IF NOT EXISTS snaptrade_txn_id text;
    CREATE UNIQUE INDEX IF NOT EXISTS account_flows_txn_id_unique
        ON public.account_flows (snaptrade_txn_id)
        WHERE snaptrade_txn_id IS NOT NULL;

    -- snaptrade_income_events MINT reclassification (one-time data fix,
    -- 2026-09-11): broker_sync._RH_INCOME_CODES["MINT"] was "fee" and is now
    -- "interest" — MINT's real Description on the owner's RH statement is
    -- "Aggregated Margin Rate" (real margin interest charged), confirmed
    -- against 8 real rows Jan-Aug 2026 totaling $277.11. The code fix only
    -- affects rows imported AFTER this change; the 8 rows already imported
    -- under the old "fee" mapping need this one-time UPDATE. The WHERE
    -- clause matches on the dedup key's own :MINT: segment
    -- (csv:{event_date}:{trans_code}:{ticker_or_empty}:{signed_cents}, e.g.
    -- "csv:2026-01-15:MINT::-3659") rather than event_type='fee' alone, so it
    -- cannot touch a GOLD row that happens to already be event_type='fee'.
    -- Does NOT touch GMPC — that code is separately flagged as possibly also
    -- miscategorized but unconfirmed, and is explicitly out of scope here.
    UPDATE public.snaptrade_income_events
    SET event_type = 'interest'
    WHERE event_type = 'fee'
      AND snaptrade_txn_id LIKE 'csv:%:MINT:%';

    -- snaptrade_income_events.raw_code (2026-09-11, F-268 cross-path dedup
    -- follow-on): the original code as recorded at ingestion time — the
    -- Robinhood CSV `Trans Code` (e.g. "CDIV") or the SnapTrade live-sync
    -- `type` (e.g. "DIVIDEND"). event_type alone collapses both vocabularies
    -- into one of three coarse buckets, which is not enough to tell a real
    -- cash dividend apart from a manufactured/substitute dividend, or plain
    -- interest apart from margin interest -- see broker_sync.
    -- income_event_subtype() for the canonical mapping this feeds.
    -- Backward-compatible: legacy rows load with raw_code = NULL, and
    -- income_event_subtype() falls back to event_type for those.
    ALTER TABLE public.snaptrade_income_events
        ADD COLUMN IF NOT EXISTS raw_code text;

    -- Backfill CSV-sourced rows only -- their raw code is already embedded
    -- in the deterministic id (csv:{event_date}:{code}:{ticker}:{cents}), so
    -- this is a pure re-derivation, not a guess. Live-sync rows (real
    -- SnapTrade UUIDs, no code embedded) are left raw_code IS NULL
    -- permanently -- that's fine, see the fallback above.
    UPDATE public.snaptrade_income_events
    SET raw_code = split_part(snaptrade_txn_id, ':', 3)
    WHERE raw_code IS NULL AND snaptrade_txn_id LIKE 'csv:%';

    -- MANUAL FOLLOW-UP after applying the above (handled separately, not by
    -- this commit): existing duplicate income-event rows already in the
    -- table (12 found 2026-09-11 -- see project_snaptrade_broker_integration
    -- memory) are NOT retroactively collapsed by this migration. That is a
    -- one-time cleanup query, run once by hand after raw_code is backfilled.

    -- portfolio_risk_snapshots: ONE row per calendar day of portfolio-level
    -- risk-metric history (Recommendation-Outcomes-Measurement Phase 1a --
    -- docs/plans/recommendation-outcomes-measurement.md §10/§11). Answers the
    -- owner's own live question ("is beta actually coming down over time") as
    -- a chart, independent of any attribution to a specific recommendation --
    -- that attribution is Phase 1b/2, deliberately NOT this table's job.
    -- Written once per trading day by the EOD cron
    -- (risk_metric_history.build_portfolio_risk_snapshot), reusing that SAME
    -- run's already-computed port_df/port_risk/held_data -- never a second
    -- fetch. Mirrors account_daily_snapshots (F-266) exactly: NULL-preserving
    -- on producer failure, never a fabricated 0/neutral value (the
    -- feedback_sentinel_is_present / feedback_overloaded_producer_state bug
    -- class this project has already been bitten by twice). No backfill is
    -- possible once this ships -- history starts from ship date forward only.
    -- Optional: until created, load returns None / save no-ops, so the EOD
    -- cron step degrades to a logged no-op and the Account page's new
    -- Portfolio Risk Trend chart shows its "not enough data yet" state,
    -- exactly like Leverage & Margin Cushion does before this table
    -- accumulates. Awareness-only -- no rec/scoring/sizing engine may read
    -- this table (see §10's "Awareness-only redline").
    create table if not exists public.portfolio_risk_snapshots (
        snapshot_date          date    not null primary key,
        portfolio_beta         numeric,  -- NULL when insufficient price history (risk.compute_portfolio_risk_metrics returns None)
        top_sector             text,     -- NULL when Sector column unavailable/empty
        top_sector_pct         numeric,  -- % of gate-weight basis in top_sector
        max_single_name_pct    numeric,  -- largest single position's % of gate-weight basis
        avg_pairwise_corr      numeric,  -- portfolio.diversification_score()'s avg_correlation; NULL when <2 usable price histories
        diversification_score  numeric,  -- portfolio.diversification_score()'s score (0-100); NULL under the same condition
        corr_coverage_n        integer,  -- portfolio.correlation_coverage()'s n_obs; NULL when coverage unavailable
        created_at             timestamptz default now()
    );
    -- Since 2026-10-09 (correlation-claim-verification follow-on to G-25/
    -- G-26 -- "screens disclose, records withhold"): avg_pairwise_corr and
    -- diversification_score are ALSO NULL whenever the EOD cron could not
    -- VERIFY the correlation reading -- a held ticker missing from the
    -- matrix entirely, OR a non-empty-but-fully-NaN matrix from a too-thin
    -- overlapping sample (portfolio.correlation_claim_verified /
    -- risk_metric_history.build_portfolio_risk_snapshot's `held_tickers`
    -- kwarg) -- not just the pre-existing <2-usable-histories condition
    -- above. corr_coverage_n is STILL recorded in that case: it is a true
    -- fact about held_data's own inputs, not a derived claim, so it is
    -- never withheld by this check.
    alter table public.portfolio_risk_snapshots enable row level security;
    drop policy if exists "Allow all (service role)" on public.portfolio_risk_snapshots;
    create policy "Allow all (service role)" on public.portfolio_risk_snapshots
        for all to service_role using (true) with check (true);

    -- rec_events: Recommendation-Outcomes-Measurement Phase 1b/2 (docs/plans/
    -- recommendation-outcomes-measurement.md §10/§11) -- one row per rebal_
    -- trim / beta_trim / diversify_add call FIRED that day, written by the
    -- EOD cron (rec_events_capture.build_rec_event_rows) reusing that SAME
    -- run's already-computed port_df/port_risk/held_data/portfolio_risk_
    -- snapshots row -- never a second fetch. A ticker whose call persists
    -- across multiple daily runs gets one row PER DAY here (the readout half,
    -- rec_events_readout.collapse_by_rec_ticker, collapses to one row per
    -- (rec_type, ticker) ever, earliest-anchored -- same shape as
    -- gate_suppressions/exit_signals). First-writer-wins upsert (ignore_
    -- duplicates=True) so a same-day cron re-run is idempotent. NULL-
    -- preserving on producer failure, never a fabricated 0/neutral (the
    -- feedback_sentinel_is_present / feedback_overloaded_producer_state bug
    -- class this project has already been bitten by twice). Awareness-only --
    -- no rec/scoring/sizing engine may read this table (same redline as
    -- portfolio_risk_snapshots above). Applied BY HAND in Supabase (same
    -- pattern as every other table in this file) -- until then, save no-ops
    -- and load returns None, so the EOD cron step degrades to a logged no-op
    -- and the readout page shows its "not enough data yet" state.
    create table if not exists public.rec_events (
        rec_type                text    not null,  -- 'rebal_trim' | 'beta_trim' | 'diversify_add'
        ticker                  text    not null,   -- the NAMED ticker (trim target, or ADD candidate)
        sector                  text,               -- ADD target sector context; NULL for single-name types
        fired_date              date    not null,   -- rec-fire (capture) date, ET
        source                  text    not null default 'cron',
        metric_name             text,               -- 'single_name_pct' | 'portfolio_beta' | 'avg_pairwise_corr'
        metric_before           numeric,            -- NULL-preserving, never fabricated 0
        metric_predicted_after  numeric,            -- nullable -- no formula exists yet for diversify_add
        rec_dollars             numeric,
        price_at_rec            numeric,            -- ADD only; NULL when unavailable
        candidates              jsonb,              -- ADD only -- the full surfaced candidate pool
        corr_coverage_n         integer,            -- ADD only
        created_at              timestamptz default now(),
        primary key (rec_type, ticker, fired_date, source)
    );
    alter table public.rec_events enable row level security;
    drop policy if exists "Allow all (service role)" on public.rec_events;
    create policy "Allow all (service role)" on public.rec_events
        for all to service_role using (true) with check (true);

    -- G-32 C2 shadow capture (2026-10-23, docs/plans/grow-today-rr-gate.md) --
    -- one row per Grow Today pick / add / overflow name per scan day, written
    -- by the scan cron (g32_shadow.build_shadow_rows). MEASURE-ONLY: nothing
    -- reads this table to route, size or gate anything; it exists so the
    -- outcomes of names above/below RR_ENTRY_MIN can be analysed in 4-6 weeks.
    -- First-writer-wins upsert. Applied BY HAND in Supabase -- until then
    -- save_g32_shadow reports missing_table and the cron logs a skip.
    create table if not exists public.g32_shadow (
        id           bigserial primary key,
        rec_date     date not null,
        lane         text not null,          -- pick | add | overflow
        ticker       text not null,
        source       text not null,          -- 'cron'
        entry        numeric, stop numeric, base numeric, base_source text,
        rr           numeric, rr_state text,
        lane_entry   numeric, lane_stop numeric, rr_lane numeric,
        composite    numeric, is_mover boolean, asset_type text,
        rr_min       numeric,
        captured_at  timestamptz not null default now(),
        unique (rec_date, lane, ticker, source)
    );
    alter table public.g32_shadow enable row level security;
    drop policy if exists "Allow all (service role)" on public.g32_shadow;
    create policy "Allow all (service role)" on public.g32_shadow
        for all to service_role using (true) with check (true);

    -- Earnings rating-change flag shadow (finding #22, 2026-10-30,
    -- revision_flag.build_shadow_rows): one row per held name inside the
    -- earnings window per EOD run -- flagged, unflagged AND unknown (the
    -- unflagged are the control group). MEASURE-ONLY: nothing reads it to size
    -- or gate. First-writer-wins upsert. Applied BY HAND in Supabase -- until
    -- then save_earnings_revision_shadow reports missing_table (a logged skip).
    create table if not exists public.earnings_revision_shadow (
      id bigserial primary key,
      capture_date date not null, ticker text not null, source text not null,
      earnings_date date not null, days_until integer,
      rev_state text not null, net_rev integer, ups_90 integer, downs_90 integer, window_days integer,
      flag_net integer, flagged boolean,
      weight_pct numeric, shares numeric, price numeric,
      composite numeric, score_available boolean,
      beat_rate_pct numeric, reaction text, ctx_state text,
      partial_trim_pct numeric, would_trim_shares integer, rule_version text,
      captured_at timestamptz not null default now(),
      unique (capture_date, ticker, source));
    alter table public.earnings_revision_shadow enable row level security;
    drop policy if exists "Allow all (service role)" on public.earnings_revision_shadow;
    create policy "Allow all (service role)" on public.earnings_revision_shadow
      for all to service_role using (true) with check (true);
"""

import math
import os
import re
import time

import streamlit as st
import pandas as pd

_DEFAULT_WATCHLIST = ["NVDA", "AMD", "INTC", "MU"]

# Read-only viewer mode. When enabled, every USER/OWNER-data write function
# below becomes a safe no-op — the security backstop behind the UI's disabled
# controls (a missed UI gate still cannot mutate data). Set once at startup by
# app.py after resolving the viewer's identity.
#
# EXEMPT — deliberately NOT gated. These are system caches (not user data) that
# populate AUTOMATICALLY during a normal page render, so warming them on a
# viewer's visit is harmless and desirable. The full list, so the exemption
# stops drifting (it was written naming only the first, then grew to 12 by
# 2026-08-28 — six of which were not this class at all):
#     save_fundamentals_cache, save_sector_cache, save_sentiment_llm_cache,
#     save_etf_lookthrough_cache (ETF-support Phase 3a)
#         (bundle_loader, on load)
#     save_price_xcheck_history_batch  (app.py, on render; no LLM, and the
#         upsert is idempotent on (ticker, check_date))
#     save_alert_state       (cron-only; no viewer code path reaches it)
#     increment_daily_quota  (an .rpc() counter — observability, never a gate)
#
# save_thesis_erosion_cache was on this list until 2026-08-28 and should not
# have been: it is automatic-on-render, but "automatic" was being used as a
# proxy for "harmless", and those two diverge exactly there — it pays for a
# Haiku call and stores prose. Automatic is the TRIGGER; harmless is the
# CRITERION. Do not conflate them again.
#
# NOT exempt, and gated as of 2026-08-28: the six LLM-narrative caches
# (save_debate_cache, save_structural_scan_cache, save_regime_scenario_cache,
# save_catalyst_stress_cache, save_thesis_cluster_cache,
# save_missed_opportunity_cache). The "harmless cache warming" rationale does
# not transfer to them: they are button-triggered rather than automatic, each
# write costs a paid model call, and they persist model-authored PROSE that the
# owner subsequently reads as content on their own decision surfaces. A viewer
# authoring content the owner reads is a different thing from a viewer warming
# a fundamentals lookup. Two of the six (_mo_gen_btn, _hsb_gen_btn) were also
# missing the UI `disabled=` their four siblings carry, so BOTH defence layers
# were absent at the same point — exactly the case this backstop exists for.
#
# Adding the guard is safe for the owner and for cron: none of the six is
# reachable from cron_runner.py, and cron never calls set_readonly() at all
# (module-global _READONLY stays False there).
#
# Stored in st.session_state (per-browser-session), NOT as a bare module
# global — Streamlit runs every active session's script in its own thread
# within the SAME process, so a module global here would be shared/racy
# across concurrent sessions: an owner's rerun setting it False could land
# between a read-only viewer's write call being gated and executed, letting
# a non-owner write succeed (2026-08-04 audit finding). `_READONLY` remains
# only as the fallback for callers outside a Streamlit session (the headless
# cron never calls set_readonly() at all, so it's always False there).
# Scope, stated honestly: the session_state read only happens on a thread with
# a ScriptRunContext. app.py's ThreadPoolExecutor workers (bundle loads) carry
# none, so a write reached from a worker reads the process-wide `_READONLY` —
# unchanged by the 2026-09-30 ctx check, which only stopped the headless path
# logging a warning per call. Attach add_script_run_ctx to those executors if a
# user-data writer is ever reached from one.
_READONLY = False


def _has_script_ctx() -> bool:
    """True only inside a live Streamlit script run. Checked BEFORE touching
    st.session_state because, outside one (the headless cron), every access
    logs a red `missing ScriptRunContext!` warning — ~20 per premarket run,
    one per DB write, burying real failures in the Railway logs. Without a
    context session_state is an empty stand-in anyway, so skipping it changes
    nothing: the `_READONLY` fallback was already the answer there."""
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx
        return get_script_run_ctx(suppress_warning=True) is not None
    except Exception:
        return False


def set_readonly(flag: bool) -> None:
    global _READONLY
    _READONLY = bool(flag)
    if not _has_script_ctx():
        return  # no active Streamlit session (e.g. headless cron) — fallback stands
    try:
        import streamlit as _st
        _st.session_state["_db_readonly"] = bool(flag)
    except Exception:
        pass

def is_readonly() -> bool:
    if _has_script_ctx():
        try:
            import streamlit as _st
            if "_db_readonly" in _st.session_state:
                return bool(_st.session_state["_db_readonly"])
        except Exception:
            pass
    return _READONLY


# Auth-fault detection for Supabase failures. Split into TEXT tokens and a
# CODE regex on purpose — an earlier version matched bare "401"/"403" as
# substrings, which a review caught as a live hazard: PostgREST echoes payload
# values back in constraint errors, so `Key (id)=(1401) already exists` or any
# figure containing 401/403 would have been graded an auth fault. That matters
# more than a cosmetic misgrade because `auth_errors` NEVER decays within a
# session and `check_providers`' recovered re-grade only returns down→warn,
# never →ok — so one false positive pins the sidebar red and the provider row
# amber until the process restarts. Trading a false-amber for a sticky
# false-red would have been a worse bug than the one being fixed.
#
# The text list also covers wire formats the first pass missed: PostgREST
# returns JWSError/"invalid signature" for a structurally-valid but wrongly
# signed key (no "401", no "jwt"), and "permission denied" is the usual RLS
# prose alongside code 42501.
#
# "rls" is deliberately NOT a token — it is a substring of "urls".
_AUTH_TEXT = (
    "row-level security", "permission denied", "jwt", "jws",
    "invalid signature", "api key", "apikey", "unauthorized",
    "not authorized", "42501",
)
_AUTH_CODE_RE = re.compile(r"(?:code|status(?:_code)?|http|error)\D{0,4}(401|403)(?!\d)")


def _record_db_error(msg: str) -> None:
    """Record a Supabase failure, classifying AUTH faults as such.

    Why this exists (found 2026-08-17 by a live outage test on the dormant
    Streamlit deploy): every call site recorded a bare `"error"`, and
    api_health grades a source red at `auth_errors >= 1`, `rate_limits >= 3`,
    or FIVE consecutive plain errors. So a wrong service-role key — the single
    most likely real-world credential fault, and the one that broke the Railway
    cutover — rendered 🩺 System Trust **amber**, "decisions still have their
    inputs", over a database that could not be read at all. api_health already
    had full `"auth"` support; db.py simply never used it.

    Classified by message because supabase-py surfaces PostgREST failures as
    generic exceptions. See `_AUTH_TEXT` / `_AUTH_CODE_RE` for why the code
    match is context-anchored rather than a bare substring.
    """
    from stock_analyzer import api_health as _ah
    low = str(msg).lower()
    is_auth = any(t in low for t in _AUTH_TEXT) or bool(_AUTH_CODE_RE.search(low))
    _ah.record("supabase", "auth" if is_auth else "error", msg=str(msg)[:120])


def _supabase_creds() -> tuple[str, str]:
    """(url, key) for Supabase — env first, then st.secrets.

    Env (`SUPABASE_URL` / `SUPABASE_KEY`) is checked FIRST so the headless cron
    (GitHub Actions, no Streamlit runtime) works; the Streamlit app falls through
    to `st.secrets`. Mirrors the dual-source pattern in providers/_util. The key
    must be the service-role/secret key in both contexts — RLS stays on (the env
    path does NOT weaken security; it's the same key class)."""
    url = os.environ.get("SUPABASE_URL", "")
    key = os.environ.get("SUPABASE_KEY", "")
    if url and key:
        return url, key
    try:
        sec = st.secrets.get("supabase", {})
        return sec.get("url", "") or "", sec.get("key", "") or ""
    except Exception:
        return "", ""


def has_db() -> bool:
    """True when usable Supabase credentials are present (env or st.secrets)."""
    url, key = _supabase_creds()
    return bool(url) and bool(key) and not url.startswith("https://your-project")


# ── API quota tracking ────────────────────────────────────────────────────────

def increment_daily_quota(provider: str) -> None:
    """Atomically +1 today's call count for provider in Supabase.
    Silent on failure — quota tracking is observability, never a gate."""
    if not has_db():
        return
    try:
        _client().rpc("increment_api_quota", {"p_provider": provider}).execute()
    except Exception:
        pass


def run_impossible_states_q0(closed_dates) -> dict:
    """Run the impossible-states audit (docs/sql/impossible-states-function.sql,
    `public.impossible_states_q0(p_closed date[])`) via rpc. READ-ONLY: the
    function body is a single SELECT.

    Returns {"rows": list[dict] | None, "error": str | None}. `rows is None`
    = the audit did NOT run (no DB, function not yet applied, call failed),
    never an empty list, so a caller can't read "couldn't check" as "clean".
    `closed_dates` is the NYSE closed-day list (constants.NYSE_HOLIDAYS) the
    weekend/holiday check uses, passed in so the SQL keeps no calendar copy.

    Read-only-guarded although the function only reads: every `.rpc()` caller
    in this module is held to the guard-or-exempt rule
    (tests/test_db_readonly.py), and the only callers (System Trust, which a
    viewer can't open, and the cron, never read-only) lose nothing by it.
    """
    if is_readonly():
        return {"rows": None, "error": "read-only session"}
    if not has_db():
        return {"rows": None, "error": "no database configured"}
    try:
        res = _client().rpc(
            "impossible_states_q0",
            {"p_closed": sorted(str(d)[:10] for d in closed_dates)},
        ).execute()
        data = getattr(res, "data", None)
        if not isinstance(data, list):
            return {"rows": None, "error": f"unexpected rpc payload: {type(data).__name__}"}
        return {"rows": data, "error": None}
    except Exception as exc:
        return {"rows": None, "error": str(exc)[:200]}


def get_daily_quota(provider: str) -> int | None:
    """Return today's call count for provider from Supabase.
    Returns None when DB is unavailable (chip hides the field); 0 when table
    exists but no row yet for today."""
    if not has_db():
        return None
    try:
        import pytz as _pytz
        import datetime as _dt
        today = _dt.datetime.now(_pytz.timezone("America/New_York")).date()
        rows = (
            _client()
            .table("api_quota_log")
            .select("call_count")
            .eq("provider", provider)
            .eq("log_date", str(today))
            .limit(1)
            .execute()
        ).data or []
        return int(rows[0]["call_count"]) if rows else 0
    except Exception:
        return None


# Process-level singleton (was @st.cache_resource). A plain module global caches
# the client across Streamlit reruns (same process) AND works headless, where the
# Streamlit cache decorators have no runtime. The DB client is genuinely a
# per-process singleton, so this is strictly simpler with identical app behaviour.
_CLIENT = None


def _client():
    global _CLIENT
    if _CLIENT is None:
        from supabase import create_client
        url, key = _supabase_creds()
        _CLIENT = create_client(url, key)
    return _CLIENT


# ── Holdings ──────────────────────────────────────────────────────────────────

_HOLDINGS_COLS = ["Ticker", "Shares", "Avg Cost ($)", "Asset Type"]


def load_holdings_or_none() -> "pd.DataFrame | None":
    """Holdings, or `None` (the offline sentinel) when the table could not be
    read AT ALL — no credentials, or the query raised.

    An EMPTY DataFrame from this function means something specific and
    different: the `holdings` table was read successfully and is genuinely
    empty. Same contract, and same reason, as `load_recommendations_or_none`.

    This distinction is load-bearing for the headless cron. `load_holdings()`
    below collapses both cases to an empty frame, so until this function
    existed a Supabase outage was indistinguishable from "the user owns
    nothing" — every protective lane logged one line, returned success, and
    sent no email while stop-breach and EXIT checks silently did not run. The
    nastiest variant is a PARTIAL outage (only `holdings` unreadable, e.g. a
    dropped RLS policy or a PGRST205 schema-cache miss on that one table):
    there the heartbeat write still succeeds, so 🩺 System Trust shows a fresh,
    genuinely green row over a scan that checked nothing.

    Never raises.
    """
    from stock_analyzer import api_health as _ah
    if not has_db():
        return None
    try:
        rows = _client().table("holdings").select("*").order("ticker").execute().data
        _ah.record("supabase", "success")
        if rows:
            from stock_analyzer import asset_type as _at
            df_full = pd.DataFrame(rows)
            if "asset_type" not in df_full.columns:
                df_full["asset_type"] = None  # DDL not yet applied — legacy shape
            df = df_full[["ticker", "shares", "avg_cost", "asset_type"]].copy()
            df.columns = _HOLDINGS_COLS
            df["Shares"] = df["Shares"].astype(float)
            df["Avg Cost ($)"] = df["Avg Cost ($)"].astype(float)
            # NULL/missing backfills to "stock" — never "etf" (see asset_type.
            # normalize's fail-safe-default docstring). Only an actually-loaded
            # row with a NULL column gets backfilled; a genuine read FAILURE
            # is handled by the except branch below and still returns None.
            df["Asset Type"] = df["Asset Type"].apply(_at.normalize)
            return df
        # Read succeeded, table is genuinely empty — NOT the same as unreadable.
        return pd.DataFrame(columns=_HOLDINGS_COLS)
    except Exception as e:
        err = str(e)
        _record_db_error(err[:120])
        if "row-level security" in err.lower() or "rls" in err.lower() or "42501" in err:
            st.error(
                "⛔ Supabase RLS is blocking reads. The `[supabase] key` "
                "secret must be the **service-role / secret key** "
                "(starts with `sb_secret_` or is the legacy service_role JWT) — "
                "not the publishable/anon key. Update `SUPABASE_KEY` in "
                "Railway → Variables, then Redeploy the service."
            )
        else:
            st.error(f"⛔ DB read error: {err}")
        return None


def load_watchlist_or_none() -> "list[str] | None":
    """Watchlist, or `None` (the offline sentinel) when it could not be read.

    An EMPTY list means the `watchlist` table was read successfully and is
    genuinely empty. Same contract as `load_holdings_or_none`.

    **Why this exists is sharper than the holdings case.** `load_watchlist()`
    below returns `list(_DEFAULT_WATCHLIST)` when there are no credentials — so
    a blind app doesn't merely show nothing, it shows the user a watchlist
    **they never created, presented as theirs**. An empty portfolio is a wrong
    absence; a fabricated watchlist is a wrong *assertion*, which is worse and
    is the exact class `project_fundamentals_gate` exists to forbid. Never
    raises.
    """
    from stock_analyzer import api_health as _ah
    if not has_db():
        return None
    try:
        rows = _client().table("watchlist").select("ticker").execute().data
        _ah.record("supabase", "success")
        # Read succeeded — an empty table is a real answer, not an absence.
        return [r["ticker"] for r in rows] if rows else []
    except Exception as e:
        _record_db_error(str(e)[:120])
        return None


def _read_all_pages(build, page_size: int, *,
                    dedupe_key: "str | tuple | None" = "id") -> list:
    """Every row of a paged PostgREST read. `build()` returns a FRESH ordered
    select builder each call (no .range applied). Advances by the number of rows
    actually returned and stops only on an EMPTY page, so a server-side
    max-rows cap below `page_size` can't truncate the read (TrPage). Raises on
    any page failure (callers keep their own except contracts). When
    `dedupe_key` is set and present on a row, a repeated key (another writer
    inserted between pages and shifted the offsets) is kept once, first seen.
    A TUPLE of column names is a composite key (the tuple of the row's values),
    used only when every column is present and not None.

    Cost: one extra (empty) request per read. A short page can't be told apart
    from a server-side cap, so the only safe end-of-table signal is an empty
    page; stopping on `len(page) < page_size` is exactly the bug this replaces.
    """
    rows: list = []
    seen: set = set()
    start = 0
    for _ in range(10_000):
        page = build().range(start, start + page_size - 1).execute().data
        if not page:
            return rows
        # A page that is not a list (a malformed response, or a test double such
        # as a MagicMock, which is truthy, iterates empty and has len 0) can never
        # end the read: it would run all 10,000 pages (B3 C1: 1.5 GB per call under
        # a MagicMock client). Treat it as a failed read; callers keep their contract.
        if not isinstance(page, list):
            raise TypeError(f"paged read returned {type(page).__name__}, not a list")
        for row in page:
            key = None
            if dedupe_key and isinstance(row, dict):
                if isinstance(dedupe_key, tuple):
                    vals = tuple(row.get(c) for c in dedupe_key)
                    key = vals if all(v is not None for v in vals) else None
                else:
                    key = row.get(dedupe_key)
            if key is not None:
                if key in seen:
                    continue
                seen.add(key)
            rows.append(row)
        start += len(page)
    raise RuntimeError("pagination did not terminate")


# PostgREST's server-side row cap -- see _RECOMMENDATIONS_PAGE_SIZE's docstring.
_TRADES_PAGE_SIZE = 1000


def load_trades_or_none() -> "pd.DataFrame | None":
    """Trades, or `None` (the offline sentinel) when the table could not be read.

    An EMPTY frame means the table was read and is genuinely empty — the state
    of a brand-new journal. Same contract and reason as
    `load_holdings_or_none`; collapsing the two would let a Supabase outage
    render My Edge / Prior Trades / Behavioral Fingerprint as "you have no
    history" rather than "we could not read your history". Never raises.

    THIS is the strict implementation and `load_trades()` is the thin lenient
    wrapper — deliberately that way round, matching holdings. The first attempt
    inverted it (this function called `load_trades()` and caught exceptions) and
    was actively harmful: `load_trades()` swallows its own errors and returns an
    empty frame, so the `except` was unreachable AND every failed read recorded
    `api_health "success"`. That resets `consecutive_errors`, which feeds
    `system_health.check_providers`' recovered re-grade — i.e. a broken `trades`
    table would have downgraded a genuine "down" to "warn" on the very provider
    row this change exists to harden. Don't re-invert it.
    """
    from stock_analyzer import api_health as _ah
    if not has_db():
        return None
    try:
        # Paginated via .range() (PostgREST caps an unpaginated select, which
        # would silently drop the OLDEST trades -- every replay depends on
        # them). A failure on ANY page raises into the except below -> None,
        # never a partial frame. `id` is the unique tie-breaker so page
        # boundaries are stable across the per-page re-executions.
        rows = _read_all_pages(
            lambda: (
                _client().table("trades")
                .select("*")
                .order("traded_at", desc=True).order("id", desc=True)
            ),
            _TRADES_PAGE_SIZE,
            dedupe_key="id",
        )
        _ah.record("supabase", "success")
        if not rows:
            # Read succeeded, journal is genuinely empty — NOT unreadable.
            return pd.DataFrame(columns=_TRADE_COLS)
        df = pd.DataFrame(rows)
        # Backfill columns for rows pre-dating each feature addition
        for col in ("signal_seen", "followed_signal", "deviation_reason",
                    "lesson", "lesson_category", "user_thesis", "thesis_source",
                    "decision_context", "premortem_case_against",
                    "premortem_commitment", "premortem_trigger_price",
                    "premortem_trigger_direction", "situational_category",
                    "fill_time_typed"):
            if col not in df.columns:
                df[col] = None
        # asset_type backfills to "stock" (never "etf") via asset_type.
        # normalize, not a bare None — same NULL-means-legacy contract as
        # every other loader touched by Phase 1 (F-279 §11).
        if "asset_type" not in df.columns:
            df["asset_type"] = None
        from stock_analyzer import asset_type as _at
        df["asset_type"] = df["asset_type"].apply(_at.normalize)
        # Re-anchor imported trades that carry a date but no time. They land as
        # midnight UTC, which is the PRIOR EVENING in ET, so every
        # tz_convert("America/New_York") reader dated them a day early — a wrong
        # Today's-P&L figure and a whiplash suppression that failed open. Done
        # HERE because this is the single choke point every reader passes
        # through; the alternative was ~20 call sites that fail in two opposite
        # directions. Provenance-gated and fail-closed — see trade_time.py.
        # Isolated from the read's except: this shim is PURE LOGIC, and letting
        # its exceptions fall through would record a DB error, render "⛔ Trades
        # read error" and return the offline sentinel — which F-243's outage
        # gate escalates to refusing to render the portfolio at all. A shim bug
        # would be misdiagnosed as a Supabase outage. Fail open to the unrepaired
        # frame instead: a day-early import date is far better than a fake outage.
        try:
            from stock_analyzer.trade_time import normalize_traded_at
            return normalize_traded_at(df)
        except Exception as _tt_err:          # noqa: BLE001 — never mask a real read
            print(f"trade_time.normalize_traded_at failed, using raw frame: {_tt_err}")
            return df
    except Exception as e:
        err = str(e)
        _record_db_error(err[:120])
        if "row-level security" in err.lower() or "42501" in err:
            st.error(
                "⛔ Supabase RLS is blocking the trades table. The `[supabase] "
                "key` secret must be the **service-role / secret key** "
                "(bypasses RLS), not the publishable/anon key. Update "
                "`SUPABASE_KEY` in Railway → Variables, then Redeploy."
            )
        else:
            st.error(f"⛔ Trades read error: {err}")
        return None


def unavailable_detail() -> "str | None":
    """Human-readable detail when Supabase can't be read AT ALL, else None.

    Moved here from `cron_runner._db_unavailable_detail` on 2026-08-17 so the
    outage EMAIL and the in-app outage BANNER give the same explanation of the
    same fault — two independent wordings for one condition is how they drift.

    Deliberately re-reads HOLDINGS rather than issuing a synthetic `select 1`:
    holdings is the input every protective decision depends on, so a PARTIAL
    outage that breaks only that table (a dropped RLS policy, a PGRST205
    schema-cache miss) is caught too — a probe against another table would
    happily succeed and report health. Never raises.
    """
    try:
        if not has_db():
            return "no Supabase credentials (SUPABASE_URL / SUPABASE_KEY not set)"
        if load_holdings_or_none() is None:
            return "holdings table could not be read from Supabase"
    except Exception as exc:
        return f"Supabase read raised: {str(exc)[:160]}"
    return None


def should_attempt_db_reload(last_failed_at: "float | None", now_ts: float) -> bool:
    """Should the app retry the initial DB load after a failure?

    Pure — takes `time.time()` epoch seconds, does no I/O and reads no clock, so
    it is testable and can't drift with timezone handling. (Epoch floats, NOT
    `datetime.now()`, which `check_antipatterns.py` flags.)

    Bounds the retry so an outage doesn't cost three Supabase reads with client
    timeouts on EVERY widget interaction. The boundary is INCLUSIVE — at exactly
    `DB_RELOAD_RETRY_SEC` elapsed we retry — and is asserted exactly in tests
    rather than reasoned about; the 2026-08-04 Critical was an off-by-one of
    this shape that a design review had waved through as harmless.
    """
    from stock_analyzer.constants import DB_RELOAD_RETRY_SEC
    if last_failed_at is None:
        return True
    return (now_ts - float(last_failed_at)) >= DB_RELOAD_RETRY_SEC


def classify_load_result(h, w, t, now: float) -> "dict | None":
    """Classify app.py's initial `_or_none` load results into a
    `_db_load_failure` record, or None on full success. Extracted 2026-08-25
    from app.py (queued as a F-243 reviewer non-blocking finding, 2026-08-17)
    so the scope decision is unit-testable — a test asserting "trades
    unreadable => scope == 'partial'" would have caught F-243's own
    shipped-then-fixed defect (trades-alone failing was being classified the
    same as holdings failing, forcing a full-page block for a partial-only
    outage where the book on screen is still correct).

    Pure — `now` is the caller's `time.time()` read, not computed here, so a
    test can assert the exact "at" value. `h`/`w`/`t` are the already-called
    `load_holdings_or_none()`/`load_watchlist_or_none()`/`load_trades_or_none()`
    results; this function does no I/O of its own.

    - `h is None` (holdings unreadable): the book itself may be misrepresented
      — HARD scope. `w`/`t` are irrelevant here (the caller never attempts
      them when holdings fails, same as before this extraction). The detail
      string is built from a cheap `has_db()` check only — NOT `unavailable_
      detail()`, which would re-read holdings a second time purely to word
      the message, even though the caller's own read (that produced this
      `h is None`) already confirmed the failure. Fixed 2026-09-01 (F-243
      cosmetic follow-up): this used to call `unavailable_detail()` here,
      silently violating this docstring's own "no I/O of its own" claim and
      costing one extra Supabase read per failed-load retry cycle.
    - `w is None or t is None` with `h` present: the book is correct, only
      history/watchlist surfaces would look emptier than they are — SOFT
      ("partial") scope.
    - All three present: no failure, return None.
    """
    if h is None:
        detail = ("no Supabase credentials (SUPABASE_URL / SUPABASE_KEY not set)"
                  if not has_db() else "holdings table could not be read from Supabase")
        return {"at": now, "detail": detail, "scope": "holdings"}
    missing = [name for name, v in (("watchlist", w), ("trade history", t)) if v is None]
    if missing:
        return {"at": now, "detail": f"could not read: {', '.join(missing)}", "scope": "partial"}
    return None


def load_holdings() -> pd.DataFrame:
    """Holdings, with an empty frame on ANY failure.

    Contract deliberately UNCHANGED — the interactive app assigns this straight
    into `st.session_state.holdings_df`, which is read throughout `app.py`, and
    those call sites legitimately treat "no holdings" and "couldn't load" the
    same way (there is nothing to render either way).

    A caller that must NOT conflate the two — anything that decides whether to
    act, alert, or report success — needs `load_holdings_or_none()`.
    """
    df = load_holdings_or_none()
    return df if df is not None else pd.DataFrame(columns=_HOLDINGS_COLS)


def save_holdings(df: pd.DataFrame, *, allow_empty: bool = False) -> bool:
    """Persist the holdings DataFrame to Supabase. Returns True on success.

    Atomic-ish replace: upsert every current row on the ticker unique key,
    then sweep tickers no longer in the DataFrame. Order matters — upsert
    first so a transient failure leaves the prior data intact, never wipes.
    Requires UNIQUE(ticker) on holdings (see one-time SQL at module top).

    HoldWipe guard: a frame with no valid rows is REFUSED (returns False,
    no DB call) unless `allow_empty=True`. An empty frame sweeps every
    holdings row AND every manual_stops row (owner-entered, can't be
    rebuilt), so a failed upstream read that degrades to an empty frame must
    never become an all-rows sweep. Pass `allow_empty=True` only from a
    caller that KNOWS the book is empty (a successful read of the journal
    that replays to zero shares, or the sale of the last position).
    """
    if is_readonly(): return False  # read-only viewer: no-op
    from stock_analyzer import api_health as _ah
    from stock_analyzer import asset_type as _at
    if not has_db():
        return False

    # Build + validate records up front. Failure here never touches the DB.
    records = []
    seen: set[str] = set()
    for _, row in df.iterrows():
        ticker   = str(row.get("Ticker", "")).strip().upper()
        try:
            shares   = float(row.get("Shares", 0) or 0)
            avg_cost = float(row.get("Avg Cost ($)", 0) or 0)
        except (TypeError, ValueError):
            continue
        if ticker and shares > 0 and avg_cost > 0 and ticker not in seen:
            records.append({
                "ticker": ticker, "shares": shares, "avg_cost": avg_cost,
                "asset_type": _at.normalize(row.get("Asset Type")),
            })
            seen.add(ticker)

    if not records and not allow_empty:
        print("[save_holdings] refused: empty holdings would delete every holdings row and every manual stop; pass allow_empty=True only for a deliberate sell-everything")
        return False

    try:
        client = _client()
        if records:
            try:
                client.table("holdings").upsert(records, on_conflict="ticker").execute()
            except Exception as _e_up:
                # Graceful degradation: `asset_type` may not exist yet in
                # Supabase (DDL not applied) — same "optional column, drop
                # and retry once" pattern as save_trade's `_optional` cascade.
                if "asset_type" in str(_e_up):
                    client.table("holdings").upsert(
                        [{k: v for k, v in r.items() if k != "asset_type"} for r in records],
                        on_conflict="ticker",
                    ).execute()
                else:
                    raise
        # Sweep tickers no longer present. Idempotent — a partial failure here
        # leaves stale rows (recoverable on next save) but never destroys the
        # current truth.
        kept = list(seen)
        sweep = client.table("holdings").delete()
        if kept:
            sweep = sweep.not_.in_("ticker", kept)
        else:
            sweep = sweep.neq("ticker", "")
        sweep.execute()
        # Symmetric sweep on manual_stops — a stop override for a ticker no
        # longer held is an orphan (the override only applies to active
        # positions). Wrapped in its own try so a missing manual_stops table
        # (user hasn't run the one-time DDL yet) doesn't fail the holdings
        # save that already succeeded.
        try:
            ms_sweep = client.table("manual_stops").delete()
            if kept:
                ms_sweep = ms_sweep.not_.in_("ticker", kept)
            else:
                ms_sweep = ms_sweep.neq("ticker", "")
            ms_sweep.execute()
        except Exception:
            pass
        _ah.record("supabase", "success")
        return True
    except Exception as e:
        err = str(e)
        _record_db_error(err[:120])
        if "row-level security" in err.lower() or "42501" in err:
            st.error(
                "⛔ Supabase RLS is blocking writes. The Streamlit secret "
                "`[supabase] key` must be the service-role / secret key "
                "(bypasses RLS), not the publishable/anon key."
            )
        else:
            st.error("⛔ Failed to save holdings — see Data Health tab for details.")
        return False


# ── Daily snapshots (Tier B day-over-day P&L baseline) ─────────────────────────
# Optional table. Until created, load returns empty and save no-ops, so the
# day-P&L degrades to the held-only mark exactly as before. See DDL at module top.

def load_recent_snapshots(days: int = 10) -> pd.DataFrame:
    """Most-recent daily snapshots (newest first). Empty on any error / missing
    table — the day-P&L then falls back to the held-only mark, never crashes."""
    empty = pd.DataFrame(columns=["snapshot_date", "ticker", "shares", "close_price"])
    if not has_db():
        return empty
    try:
        rows = (
            _client().table("daily_snapshots")
            .select("snapshot_date,ticker,shares,close_price")
            .order("snapshot_date", desc=True)
            .limit(max(1, days) * 200)   # days × generous max plausible positions
            .execute().data
        )
        if not rows:
            return empty
        df = pd.DataFrame(rows)
        df["shares"]      = df["shares"].astype(float)
        df["close_price"] = df["close_price"].astype(float)
        return df
    except Exception:
        # Optional enhancement table — degrade silently (no error banner) so a
        # not-yet-created table doesn't nag; core P&L still renders (held mark).
        return empty


# PostgREST's own server-side default row cap on an unpaginated `.select()`
# -- see _RECOMMENDATIONS_PAGE_SIZE's docstring for the full history. Both
# bounds default to None here (a genuine full-table scan when called
# unfiltered), and this table hasn't grown past the cap yet, but the fix is
# identical and cheap enough to apply ahead of that, not after.
_DAILY_SNAPSHOTS_PAGE_SIZE = 1000


def _load_daily_snapshots_all_pages(start_date=None, end_date=None) -> list:
    """Shared paginated query for load_daily_snapshots()/
    load_daily_snapshots_or_none() -- builds the same
    .select().gte().lte().order() chain both functions used before
    pagination, then pages through every row via `.range()` (mirrors
    _load_recommendations_all_pages) instead of a single unbounded
    `.execute()`. Raises on failure -- callers keep their own distinct
    except-branch contracts (empty DataFrame vs None).

    Orders by (snapshot_date, ticker), not snapshot_date alone -- the PK is
    (snapshot_date, ticker), so EVERY multi-ticker day ties on snapshot_date
    alone. `.range()` pagination re-executes the query per page; without a
    unique tie-breaker, Postgres does not guarantee the same tie order
    across those separate executions, which can silently skip or duplicate
    a row at a page boundary once this table exceeds one page (Opus review
    finding, 2026-09-23 -- caught before this table's ~923 rows crossed the
    1000-row page boundary, not after).

    Chained `.order()` calls DO combine: postgrest 2.29.0 (pinned via
    supabase==2.29.0) appends to the existing `order` param, producing
    `snapshot_date.asc,ticker.asc` -- read from that wheel's
    base_request_builder.order source 2026-10-13 (audit 2026-10-11 Low-D
    had flagged it as assumed-not-tested). Same for every two-column sort
    in this module; re-check on a supabase bump."""
    def _build():
        q = _client().table("daily_snapshots").select("*")
        if start_date is not None:
            q = q.gte("snapshot_date", str(start_date)[:10])
        if end_date is not None:
            q = q.lte("snapshot_date", str(end_date)[:10])
        return q.order("snapshot_date", desc=False).order("ticker")

    # PK is (snapshot_date, ticker): no `id` column, so the composite PK is the
    # dedupe key. A past-dated row written mid-read (the N1 C7 repair does exactly
    # that) shifts the offsets and could otherwise be returned twice (TrPage f/u 4).
    return _read_all_pages(_build, _DAILY_SNAPSHOTS_PAGE_SIZE,
                           dedupe_key=("snapshot_date", "ticker"))


def load_daily_snapshots(start_date=None, end_date=None) -> "pd.DataFrame":
    """Load daily portfolio snapshots for a date range.
    Returns DataFrame with columns: snapshot_date, ticker, shares, close_price.

    Paginates in `_DAILY_SNAPSHOTS_PAGE_SIZE`-row pages (`.range()`) rather
    than one unbounded `.execute()` -- see _RECOMMENDATIONS_PAGE_SIZE's
    docstring.
    """
    import pandas as pd
    empty = pd.DataFrame(columns=["snapshot_date", "ticker", "shares", "close_price"])
    if not has_db():
        return empty
    try:
        rows = _load_daily_snapshots_all_pages(start_date, end_date)
        return pd.DataFrame(rows) if rows else empty
    except Exception:
        return empty


def load_daily_snapshots_or_none(start_date=None, end_date=None) -> "pd.DataFrame | None":
    """
    Same query as load_daily_snapshots(), but distinguishes a genuine
    zero-row result (returns an empty DataFrame) from a failed load --
    missing credentials or a raised exception during the query (returns
    None). load_daily_snapshots() itself cannot make this distinction (its
    except branch returns the same empty DataFrame either way), which is
    fine for its existing consumers (judgment_grading, the F-247 Alpha
    Attribution readiness panel, Self Track Record, Predictive Analytics,
    structural trend analysis, Weekly Debrief -- all of which already
    degrade gracefully to "no history yet") but unsafe for a consumer where
    "load failed" must never be treated as "zero snapshots exist" -- the
    offline-sentinel-collapse bug class.
    """
    import pandas as pd
    empty = pd.DataFrame(columns=["snapshot_date", "ticker", "shares", "close_price"])
    if not has_db():
        return None
    try:
        rows = _load_daily_snapshots_all_pages(start_date, end_date)
        return pd.DataFrame(rows) if rows else empty
    except Exception:
        return None


def _warn_non_trading(writer: str, n: int) -> None:
    """Leave a log trail when a market-day writer drops weekend/holiday-dated
    rows (write_guards.split_non_trading_rows) -- a write-side drop, so a
    warning rather than a UI banner."""
    if n:
        import warnings
        warnings.warn(f"{writer}: {n} row(s) dated on a non-trading day not recorded")


def save_daily_snapshot(snapshot_date, rows: list[dict], *,
                        held_tickers: "list[str] | tuple[str, ...] | None") -> bool:
    """Upsert the snapshot for `snapshot_date` (today's held positions at the
    final, market-closed close price). Sweeps tickers no longer held for that
    date so a same-day exit doesn't linger. Read-only viewers no-op; a missing
    table degrades to a silent no-op (returns False).

    `held_tickers` (required, keyword-only) is EVERY currently-held ticker,
    priced or not -- from the holdings table, never from `rows` or port_df,
    both of which have already lost any holding that failed to price. The
    sweep deletes only tickers neither written nor held
    (write_guards.snapshot_sweep_keep): until 2026-10-14 it deleted anything
    not in `rows`, so one failed price recorded a held position as sold.
    `None` = "couldn't establish the held set": the rows are still upserted
    but nothing is deleted."""
    if is_readonly(): return False  # read-only viewer: no-op
    if not has_db():
        return False
    _date = str(snapshot_date)
    records = []
    seen: set[str] = set()
    for r in rows:
        tk = str(r.get("ticker", "")).strip().upper()
        try:
            sh = float(r.get("shares") or 0)
            px = float(r.get("close_price") or 0)
        except (TypeError, ValueError):
            continue
        if tk and sh > 0 and px > 0 and tk not in seen:
            records.append({"snapshot_date": _date, "ticker": tk,
                            "shares": sh, "close_price": px})
            seen.add(tk)
    if not records:
        return False
    try:
        client = _client()
        client.table("daily_snapshots").upsert(
            records, on_conflict="snapshot_date,ticker"
        ).execute()
        # Sweep tickers for THIS date that are no longer held (idempotent; a
        # partial failure leaves a stale row, recoverable next write).
        from stock_analyzer.write_guards import snapshot_sweep_keep
        _keep = snapshot_sweep_keep(seen, held_tickers)
        if _keep is None:
            import warnings
            warnings.warn("save_daily_snapshot: held set unknown -- sweep skipped, "
                          "no rows deleted for " + _date)
        else:
            client.table("daily_snapshots").delete().eq(
                "snapshot_date", _date
            ).not_.in_("ticker", _keep).execute()
        return True
    except Exception:
        return False


def save_daily_regime(regime_date, regime: dict) -> bool:
    """Upsert the day's detected macro regime into daily_regime (one row per
    calendar day, portfolio-independent). Read-only viewers no-op; a missing
    table degrades to a silent no-op (returns False). Never fabricates a
    regime — `regime` must come from a real `detect_macro_regime()` call."""
    if is_readonly(): return False  # read-only viewer: no-op
    if not has_db():
        return False
    if not regime or not regime.get("regime"):
        return False
    record = {
        "regime_date": str(regime_date)[:10],
        "regime": regime.get("regime"),
        "label": regime.get("label"),
        "confidence": regime.get("confidence"),
        "fed_trend": regime.get("fed_trend"),
        "cpi_yoy": regime.get("cpi_yoy"),
        "source": regime.get("source"),
    }
    try:
        _client().table("daily_regime").upsert(
            [record], on_conflict="regime_date"
        ).execute()
        return True
    except Exception:
        return False


def load_daily_regime(days_back: int = 90) -> "pd.DataFrame":
    """Load persisted daily regime detections from the last `days_back` days.
    Returns DataFrame with columns: regime_date, regime, label, confidence,
    fed_trend, cpi_yoy, source. Empty DataFrame on failure/absence."""
    import pandas as pd
    from datetime import timedelta
    from stock_analyzer.market_time import today_et
    empty = pd.DataFrame(columns=[
        "regime_date", "regime", "label", "confidence", "fed_trend", "cpi_yoy", "source",
    ])
    if not has_db():
        return empty
    try:
        start = (today_et() - timedelta(days=days_back)).isoformat()
        rows = (
            _client().table("daily_regime").select("*")
            .gte("regime_date", start)
            .order("regime_date", desc=False).execute().data
        )
        return pd.DataFrame(rows) if rows else empty
    except Exception:
        return empty


def save_sentiment_snapshot(snap_date, rows: list[dict]) -> bool:
    """Upsert daily sentiment readings into sentiment_history.

    rows: list of dicts with keys: ticker, vader_compound, vader_score,
    headline_count, bullish_pct, bearish_pct, buzz_score, company_score,
    vs_sector_pp, source.  Upserts on (ticker, snap_date); last writer wins
    intraday. Silently no-ops in READONLY mode or when DB is offline.
    """
    if is_readonly():
        return False
    if not has_db() or not rows:
        return False
    _date = snap_date.isoformat() if hasattr(snap_date, "isoformat") else str(snap_date)[:10]
    payload = []
    seen: set[str] = set()
    for r in rows:
        tk = str(r.get("ticker", "")).strip().upper()
        if not tk or tk in seen:
            continue
        # Require at least one sentiment reading to be present
        if r.get("vader_compound") is None and r.get("bullish_pct") is None:
            continue
        seen.add(tk)
        payload.append({
            "ticker":          tk,
            "snap_date":       _date,
            "vader_compound":  r.get("vader_compound"),
            "vader_score":     r.get("vader_score"),
            "headline_count":  r.get("headline_count"),
            "bullish_pct":     r.get("bullish_pct"),
            "bearish_pct":     r.get("bearish_pct"),
            "buzz_score":      r.get("buzz_score"),
            "company_score":   r.get("company_score"),
            "vs_sector_pp":    r.get("vs_sector_pp"),
            "source":          str(r.get("source") or "cron"),
        })
    if not payload:
        return False
    try:
        _client().table("sentiment_history").upsert(
            payload, on_conflict="ticker,snap_date"
        ).execute()
        return True
    except Exception as e:
        from stock_analyzer import api_health as _ah
        _record_db_error(f"sentiment_snapshot_upsert: {str(e)[:100]}")
        return False


# ── Last-known-good bundle cache (data-resilience) ─────────────────────────────
# Optional table. Until created, load returns None and save no-ops, so load_all
# keeps its honest "Could not load" failure exactly as before. See DDL at top.

def _json_safe(obj):
    """Recursively coerce to JSON-serializable: NaN/inf → None, numpy/pandas
    scalars → python native, anything exotic → str. Keeps Supabase's JSON
    encoder from choking on yfinance .info or fundamentals dicts. Never raises."""
    import math
    if obj is None or isinstance(obj, bool) or isinstance(obj, (int, str)):
        return obj
    # pandas' missing-value sentinels -> None. The str() fallback below would
    # otherwise store the literal '<NA>' / 'NaT' (2026-10-13 review).
    if obj is pd.NA or obj is pd.NaT:
        return None
    if isinstance(obj, float):
        if type(obj) is not float and hasattr(obj, "item"):   # np.float64 etc.
            try:
                obj = float(obj.item())
            except Exception:
                return None
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if hasattr(obj, "item"):  # numpy / pandas scalar
        try:
            return _json_safe(obj.item())
        except Exception:
            return None
    try:
        return str(obj)
    except Exception:
        return None



def _sanitize_for_write(payload, writer: str):
    """`_json_safe` at a writer's upsert boundary (audit 2026-10-11 Low-D):
    one NaN/±inf or unencodable value (a numpy int, pd.NA) used to fail the
    WHOLE request and lose every row in it; now it is stored as NULL. Because
    that turns a loud failure into a quiet NULL, it WARNS naming every key a
    non-None value was nulled in, so the day's log still shows it. Accepts a
    dict or a list of dicts; returns the same shape."""
    rows = payload if isinstance(payload, list) else [payload]
    clean = [_json_safe(r) for r in rows]
    nulled = sorted({
        str(k) for r, c in zip(rows, clean) if isinstance(r, dict) and isinstance(c, dict)
        for k, v in r.items() if v is not None and c.get(str(k)) is None
    })
    if nulled:
        import warnings
        warnings.warn(f"{writer}: non-finite/unencodable value(s) stored as NULL in {nulled}")
    return clean if isinstance(payload, list) else clean[0]


_TICKER_LAST_TOUCHED_PAGE_SIZE = 1000
# -- see _RECOMMENDATIONS_PAGE_SIZE's docstring for the full history. None
# of the 7 tables this generic reader serves has grown past the cap yet,
# but the fix is identical and cheap enough to apply ahead of that, not after.


def load_ticker_last_touched(table_name: str, date_col: str) -> "list[dict] | None":
    """Generic reader for the data-maintenance orphan-cache sweep (F1) --
    returns [{"ticker": ..., "last_touched": <raw date/timestamp string>}, ...]
    for every row's ticker+date_col in `table_name`. NOT deduped or
    aggregated -- caller computes the most-recent-per-ticker. Returns None
    on any failure (offline sentinel: no creds, table missing, exception) --
    never an empty list collapsed from a real failure. `table_name`/`date_col`
    must come from data_maintenance.py's own fixed registry, never external
    input -- this function does not validate them.

    Paginates in `_TICKER_LAST_TOUCHED_PAGE_SIZE`-row pages (`.range()`,
    mirrors _load_recommendations_all_pages) rather than one unbounded
    `.execute()` -- 2026-10-02 review finding (M2): this is a generic reader
    shared across 7 heterogeneous cache tables (`data_maintenance._ORPHAN_
    CACHE_TABLES`), some with `ticker` as their sole PK (one row per ticker:
    bundle_cache, fundamentals_cache, sector_cache, etf_lookthrough_cache)
    and some keyed on (ticker, date_col) with many rows per ticker over time
    (thesis_erosion_cache, debate_cache, sentiment_llm_cache) -- the prior
    "confirmed small" claim doesn't hold uniformly or permanently across all
    7. Orders by (ticker, date_col) -- a genuine total order for the
    single-PK tables (ticker alone is already unique there), and for the
    history-style tables ties only if two rows share the exact same ticker
    AND date_col value, which the cache's own upsert-on-conflict semantics
    are designed to prevent.
    """
    if not has_db():
        return None
    try:
        # No `id` in the select (ticker + date_col only) -> no dedupe key.
        return _read_all_pages(
            lambda: (
                _client().table(table_name).select(f"ticker,{date_col}")
                .order("ticker").order(date_col)
            ),
            _TICKER_LAST_TOUCHED_PAGE_SIZE,
            dedupe_key=None,
        )
    except Exception:
        return None


def save_bundle_cache(ticker: str, bundle: dict) -> bool:
    """Write-through the last-known-good raw bundle (history + info) so load_all
    can serve aged-but-real data when providers are down. Read-only viewers
    no-op; a missing table degrades to a silent no-op. NEVER raises (callers wrap
    too) — cache I/O must not break the load_all success path."""
    if is_readonly(): return False  # read-only viewer: no-op
    # Instrumented under the "bundle_cache" Data Health source so seeding is
    # finally visible (it was a fully-silent except: pass — a broken table / RLS
    # / serialization / missing-context write was invisible). has_db() is inside
    # the try so a credential/context failure is RECORDED, not swallowed.
    from stock_analyzer import api_health as _ah
    try:
        if not has_db():
            _ah.record("bundle_cache", "error", msg="save: has_db()=False (no creds/context)")
            return False
        hist = bundle.get("history")
        if hist is None or getattr(hist, "empty", True):
            return False  # empty history — nothing worth caching (not an error)
        record = {
            "ticker":       str(ticker).strip().upper(),
            "history_json": hist.to_json(orient="split", date_format="iso"),
            "info":         _json_safe(bundle.get("info") or {}),
            "fetched_at":   pd.Timestamp.now(tz="UTC").isoformat(),
        }
        _client().table("bundle_cache").upsert(record, on_conflict="ticker").execute()
        _ah.record("bundle_cache", "save")   # a save is not a serve: kept out of calls/successes
        return True
    except Exception as e:
        _ah.record("bundle_cache", "error", msg=f"save: {str(e)[:100]}")
        return False


def load_bundle_cache(ticker: str, max_age_days: int) -> dict | None:
    """Return the cached raw bundle for `ticker` if present and within
    max_age_days, else None. Reconstructs the history DataFrame. Graceful —
    returns None on missing table / parse error / staleness; news, earnings and
    revisions come back EMPTY (fallback mode degrades those, never live).
    `fetched_at` is the full stored UTC timestamp (ISO), not a date."""
    # Instrumented under "bundle_cache": "success" = served last-known-good,
    # "empty" = queried but nothing usable (no row / too stale), "error" =
    # has_db/RLS/parse failure. This is what disambiguates "cache empty (seeding
    # starved)" from "cache present but unreadable" when providers are down.
    from stock_analyzer import api_health as _ah
    try:
        if not has_db():
            _ah.record("bundle_cache", "error", msg="load: has_db()=False (no creds/context)")
            return None
        rows = (
            _client().table("bundle_cache")
            .select("history_json,info,fetched_at")
            .eq("ticker", str(ticker).strip().upper())
            .limit(1).execute().data
        )
        if not rows:
            _ah.record("bundle_cache", "empty")   # never seeded for this ticker
            return None
        row = rows[0]
        fetched = pd.to_datetime(row.get("fetched_at"), utc=True, errors="coerce")
        if pd.isna(fetched):
            _ah.record("bundle_cache", "empty")
            return None
        age_days = (pd.Timestamp.now(tz="UTC") - fetched).days
        if age_days > max_age_days:
            _ah.record("bundle_cache", "empty")   # seeded but too stale to trust
            return None
        from io import StringIO
        hist = pd.read_json(StringIO(row["history_json"]), orient="split")
        # Drop any bar with a NaN/missing Close. A trailing partial/placeholder
        # bar serializes to null and round-trips back as NaN, which makes the
        # last close (→ current_price downstream) NaN and crashed the target
        # math (max() of an empty set). A bar with no close isn't a usable price.
        if "Close" in hist.columns:
            hist = hist[hist["Close"].notna()]
        if hist.empty:
            _ah.record("bundle_cache", "empty")
            return None
        hist.index = pd.to_datetime(hist.index)
        _ah.record("bundle_cache", "success")     # served last-known-good
        return {
            "bundle": {
                "history":   hist,
                "info":      row.get("info") or {},
                "news":      [],
                "earnings":  {},
                "revisions": {},
            },
            # The full stored UTC timestamp, NOT `.date()`: the bare UTC date reads a day
            # ahead for a copy saved after 7 PM ET. Callers that print a day convert it to
            # the ET date (`bundle_loader._et_date_str`).
            "fetched_at": fetched.isoformat(),
            "age_days":   int(age_days),
        }
    except Exception as e:
        _ah.record("bundle_cache", "error", msg=f"load: {str(e)[:100]}")
        return None


# ── Watchlist ─────────────────────────────────────────────────────────────────

def load_watchlist() -> list[str]:
    if has_db():
        try:
            rows = _client().table("watchlist").select("ticker").execute().data
            return [r["ticker"] for r in rows] if rows else []
        except Exception as e:
            st.warning(f"Could not load watchlist — using empty list until restored. ({e})")
            return []
    return list(_DEFAULT_WATCHLIST)


def load_watchlist_added_dates() -> dict[str, str]:
    """Return {ticker: added_at (ISO date string)} for every watchlist row.
    Separate from load_watchlist() (which returns a flat list and had callers
    throughout app.py expecting that shape) — used only by O4 Watchlist
    Resurrection. Missing/unreadable rows are simply absent from the dict
    (never fabricated as "very stale" or "never stale"). Returns {} on any
    failure — graceful degradation, never raises."""
    if not has_db():
        return {}
    try:
        from datetime import datetime
        import pytz
        _et = pytz.timezone("America/New_York")
        rows = _client().table("watchlist").select("ticker,added_at").execute().data
        result: dict[str, str] = {}
        for r in (rows or []):
            t = str(r.get("ticker") or "").strip().upper()
            added = r.get("added_at")
            if not (t and added):
                continue
            try:
                _dt = datetime.fromisoformat(str(added).replace("Z", "+00:00"))
                if _dt.tzinfo is None:
                    _dt = pytz.utc.localize(_dt)
                result[t] = _dt.astimezone(_et).date().isoformat()
            except (TypeError, ValueError):
                continue
        return result
    except Exception:
        return {}


# ── Trades ───────────────────────────────────────────────────────────────────

_TRADE_COLS = ["id", "ticker", "action", "shares", "price",
               "cost_basis", "realized_pnl", "notes", "trigger_type",
               "signal_seen", "followed_signal", "deviation_reason", "lesson",
               "lesson_category", "traded_at", "user_thesis", "thesis_source",
               "decision_context", "premortem_case_against", "premortem_commitment",
               "premortem_trigger_price", "premortem_trigger_direction",
               "broker_txn_id", "situational_category", "asset_type",
               "fill_time_typed"]


def load_trades() -> pd.DataFrame:
    """Trades, with an empty (but correctly-COLUMNED) frame on ANY failure.

    Lenient wrapper over `load_trades_or_none` — the strict version owns the
    read, the api_health recording and the RLS message, so there is exactly one
    implementation and a failed read can never be recorded as a success. Callers
    that must distinguish "no trades" from "couldn't read trades" use the strict
    one; the ~40 call sites that just want a frame to iterate use this.

    The empty frame always carries `_TRADE_COLS`, which downstream consumers
    index into — never a bare `pd.DataFrame()`.
    """
    df = load_trades_or_none()
    return df if df is not None else pd.DataFrame(columns=_TRADE_COLS)


def save_trade(record: dict) -> bool:
    """True when the trade is in the journal (saved now, or already there under
    the same idempotency key / broker_txn_id); False when it could not be saved.
    Callers that apply holdings after the save and whose record can carry a
    `broker_txn_id` use `save_trade_result` instead (R6 C7, HoldDup)."""
    return save_trade_result(record) != "failed"


def save_trade_result(record: dict) -> str:
    """Insert one `trades` row. -> "saved" | "already_logged" | "failed".

    "already_logged" is ONLY a unique violation on the `broker_txn_id` key: that
    exact Robinhood fill is already a journal row, so the caller must NOT apply
    it to holdings a second time (HoldDup). An idempotency-key duplicate (a
    double-clicked Confirm whose first insert already won) stays "saved", as
    before, so the caller applies holdings again. That is safe only because a
    rerun that cut the first press short before it updated the session's
    `holdings_df` re-applies from the same starting book. A narrow window remains
    when the cut comes after that update: the same class as HoldDup, not fixed
    here. The optional-column retry below drops only the columns the latest error
    names (one retry per newly named column, bounded), and drops `broker_txn_id`
    or `idempotency_key` only when the error says that column is missing, so it
    never inserts a keyless twin on an unrelated error. "failed" = nothing was
    written (read-only viewer, no DB, or an insert error, which also shows st.error)."""
    if is_readonly(): return "failed"  # read-only viewer: no-op
    if not has_db():
        return "failed"

    def _unique_violation_result(err_str: str) -> str | None:
        # DB-level idempotency backstop (2026-08-04 audit finding): a unique-
        # violation naming trades_idempotency_key_unique means this exact
        # staged record (same UUID, generated once at app.py record-staging
        # time) was already inserted — e.g. a double-clicked Confirm past the
        # session-state dedup guard. The first insert already won; treat the
        # retry as an idempotent no-op success, not an error.
        if "trades_idempotency_key_unique" in err_str or (
            "idempotency_key" in err_str
            and ("duplicate key" in err_str or "23505" in err_str)
        ):
            return "saved"
        # Same idempotency backstop for the SnapTrade dedup key: a unique-
        # violation naming trades_broker_txn_id_unique means this exact
        # broker transaction was already logged (e.g. the cron re-synced an
        # overlapping window). Treat as an idempotent no-op (R6 C7: reported as
        # "already_logged" so the caller leaves holdings alone) — checked
        # BEFORE the drop-and-retry block below (2026-08-17 review finding: a
        # bare substring match there once stripped the key on this very error and
        # inserted a duplicate with no dedup key; since B3 C1 the retry's
        # key-column guard refuses that drop too). Re-checked on every retry error.
        if "trades_broker_txn_id_unique" in err_str or (
            "broker_txn_id" in err_str
            and ("duplicate key" in err_str or "23505" in err_str)
        ):
            return "already_logged"
        return None

    try:
        _client().table("trades").insert(record).execute()
        return "saved"
    except Exception as e:
        _dup = _unique_violation_result(str(e))
        if _dup is not None:
            return _dup
        # Graceful degradation: additive optional columns (thesis_source, F-5;
        # decision_context, Concept E; premortem_case_against/premortem_commitment,
        # Concept C; idempotency_key, 2026-08-04; broker_txn_id, SnapTrade
        # integration) may not exist yet in Supabase (DDL not applied). Each
        # retry drops ONLY the optional columns the latest error names (PostgREST
        # names one missing column per error, so several missing columns take
        # several retries, at most len(_optional)). The two key columns are
        # dropped only when the error says the column is MISSING (B3 C1,
        # SaveTradeKeylessRetry); any other error naming them is a real failure.
        _optional = ("thesis_source", "decision_context",
                     "premortem_case_against", "premortem_commitment",
                     "premortem_trigger_price", "premortem_trigger_direction",
                     "lesson_category", "idempotency_key", "broker_txn_id",
                     "situational_category", "asset_type", "fill_time_typed")
        _key_cols = ("idempotency_key", "broker_txn_id")
        _missing_markers = ("PGRST204", "Could not find the", "schema cache",
                            "does not exist", "42703")
        _dropped: set = set()
        for _ in range(len(_optional)):
            _err_str = str(e)
            _is_missing = any(m in _err_str for m in _missing_markers)
            # A key column goes only when THIS error says that exact column is
            # missing (PGRST204 "'c' column", Postgres 42703 'column "c"'), never
            # because a hint or a failing-row detail elsewhere in the text names it.
            _named = {c for c in _optional
                      if c in _err_str and c in record and c not in _dropped
                      and (c not in _key_cols
                           or (_is_missing and (f"'{c}' column" in _err_str
                                                or f'column "{c}"' in _err_str)))}
            if not _named:
                break
            _dropped |= _named
            try:
                _client().table("trades").insert(
                    {k: v for k, v in record.items() if k not in _dropped}
                ).execute()
                return "saved"
            except Exception as e2:
                e = e2
                _dup = _unique_violation_result(str(e))
                if _dup is not None:
                    return _dup
        from stock_analyzer import api_health as _ah
        _record_db_error(str(e)[:120])
        st.error(f"⛔ Failed to save trade: {str(e)[:300]}")
        return "failed"


def delete_trade(trade_id: int) -> bool:
    if is_readonly(): return False  # read-only viewer: no-op
    if not has_db():
        return False
    try:
        _client().table("trades").delete().eq("id", int(trade_id)).execute()
        return True
    except Exception as e:
        from stock_analyzer import api_health as _ah
        _record_db_error(str(e)[:120])
        st.error("⛔ Failed to delete trade — see Data Health tab for details.")
        return False


def update_trade_realized_pnl(trade_id: int, realized_pnl: float,
                               cost_basis: float | None = None) -> bool:
    """
    Update an existing SELL trade's realized_pnl (and optionally cost_basis).
    Used by recalculate_from_trades() to correct stale figures stored on rows
    that were saved when holdings_df was in a corrupted state.
    """
    if is_readonly(): return False  # read-only viewer: no-op
    if not has_db():
        return False
    try:
        update_record = {"realized_pnl": float(realized_pnl)}
        if cost_basis is not None:
            update_record["cost_basis"] = float(cost_basis)
        res = _client().table("trades").update(update_record).eq("id", int(trade_id)).execute()
        # a 0-row update (the id matched no row) is not a write
        return bool(getattr(res, "data", None))
    except Exception as e:
        from stock_analyzer import api_health as _ah
        _record_db_error(str(e)[:120])
        st.error(f"⛔ Failed to update trade {trade_id} — see Data Health tab for details.")
        return False


# ── Thesis Reviews (AI Insights — F-1) ───────────────────────────────────────

_THESIS_REVIEW_COLS = ["id", "ticker", "trade_date", "reviewed_at",
                       "status", "summary", "inputs_hash", "created_at",
                       "evidence_snapshot"]

# PostgREST's server-side row cap -- see _RECOMMENDATIONS_PAGE_SIZE's docstring.
# thesis_reviews had 298 rows on 2026-12-12 (R7 C2b: growth-proofing, nothing
# was truncated yet). Ordered (reviewed_at desc, id desc): `reviewed_at` alone
# can tie, `id` (the primary key) makes the page boundaries deterministic.
_THESIS_REVIEWS_PAGE_SIZE = 1000


def load_thesis_reviews() -> pd.DataFrame:
    """Return all thesis reviews, most-recent first. Empty DataFrame when table
    does not exist yet (inert until DDL is applied in Supabase)."""
    empty = pd.DataFrame(columns=_THESIS_REVIEW_COLS)
    if not has_db():
        return empty
    try:
        rows = _read_all_pages(
            lambda: (
                _client().table("thesis_reviews")
                .select("*")
                .order("reviewed_at", desc=True).order("id", desc=True)
            ),
            _THESIS_REVIEWS_PAGE_SIZE,
            dedupe_key="id",
        )
        if rows:
            df = pd.DataFrame(rows)
            for col in _THESIS_REVIEW_COLS:
                if col not in df.columns:
                    df[col] = None
            return df
        return empty
    except Exception:
        return empty


def load_thesis_reviews_or_none(ticker: "str | None" = None) -> "pd.DataFrame | None":
    """Same query as load_thesis_reviews(), but distinguishes a genuine
    zero-row result (returns an empty DataFrame) from a failed load --
    missing credentials or a raised exception during the query (returns
    None). load_thesis_reviews() itself cannot make this distinction (its
    except branch returns the same empty DataFrame either way), which is
    fine for its existing callers (cron_runner.py's weekly idempotency
    check, thesis_advisor.already_reviewed_today -- both only care whether
    a row exists, not whether "zero rows" means offline or genuinely none)
    but unsafe for the 🧵 Thesis page (Chunk B), which must distinguish "DB
    offline" from "no review on record yet for this ticker" rather than
    collapsing both into the same disclosed reason -- the offline-sentinel-
    collapse bug class.

    load_thesis_reviews() itself is left completely unmodified by this
    addition -- this is a new, additive sibling only.

    Optional server-side `ticker` filter narrows to one ticker (case-
    insensitive, matching the uppercase convention every writer already
    saves) instead of the caller filtering client-side. Ordered by
    reviewed_at desc, id desc, same as load_thesis_reviews().
    """
    empty = pd.DataFrame(columns=_THESIS_REVIEW_COLS)
    if not has_db():
        return None
    try:
        def _build():
            q = _client().table("thesis_reviews").select("*")
            if ticker:
                q = q.eq("ticker", ticker.strip().upper())
            return q.order("reviewed_at", desc=True).order("id", desc=True)

        rows = _read_all_pages(_build, _THESIS_REVIEWS_PAGE_SIZE, dedupe_key="id")
        if not rows:
            return empty
        df = pd.DataFrame(rows)
        for col in _THESIS_REVIEW_COLS:
            if col not in df.columns:
                df[col] = None
        return df
    except Exception:
        return None


def save_thesis_review(record: dict) -> bool:
    if is_readonly():
        return False
    if not has_db():
        return False
    # Sanitize immediately before the write: evidence_snapshot can carry a
    # NaN composite (a withheld holding's honest-NaN Score, portfolio.py:
    # 589-634) buried in a nested dict, which raises inside httpx's JSON
    # encoder (allow_nan=False) before any network call — the except block
    # below doesn't match that error, so the review is silently never
    # persisted even though the user already saw it and an LLM call was
    # already paid for. See 2026-10-02 review C1.
    record = _json_safe(record)
    try:
        _client().table("thesis_reviews").insert(record).execute()
        return True
    except Exception as e:
        _err_str = str(e)
        _low = _err_str.lower()
        # Graceful degradation: evidence_snapshot (Chunk B — F-1 change-
        # tracking foundation) may not exist yet in Supabase (DDL not
        # applied). Mirrors save_trade()'s single-generation drop-and-retry
        # pattern (~line 2074) — this table has exactly ONE optional column
        # today, so save_recommendations()'s heavier _COL_GENERATIONS
        # cascade (built for several independently-added columns) is not
        # warranted here. Matches on the column name appearing in the error
        # OR PostgREST's generic missing-column wording ("does not exist" /
        # "could not find the" / PGRST204) — the same two signals
        # save_recommendations()'s _col_missing() checks, since a bare
        # substring match on the column name alone is not guaranteed to
        # survive a future PostgREST wording change (see that function's
        # own 2026-08-07 finding).
        _optional = ("evidence_snapshot",)
        _named_in_error = any(c in _err_str for c in _optional)
        _generic_missing_col = (
            "does not exist" in _low
            or "could not find the" in _low
            or "pgrst204" in _low
        )
        if (_named_in_error or _generic_missing_col) and any(c in record for c in _optional):
            _to_drop = {c for c in _optional if c in record}
            try:
                _client().table("thesis_reviews").insert(
                    {k: v for k, v in record.items() if k not in _to_drop}
                ).execute()
                return True
            except Exception as e2:
                e = e2
        from stock_analyzer import api_health as _ah
        _record_db_error(str(e)[:120])
        return False


def update_user_thesis(ticker: str, thesis: str) -> bool:
    """Update user_thesis on the most recent BUY trade for `ticker`."""
    if is_readonly():
        return False
    if not has_db():
        return False
    try:
        resp = (
            _client()
            .table("trades")
            .select("id")
            .eq("ticker", ticker.upper())
            .eq("action", "BUY")
            .order("traded_at", desc=True)
            .limit(1)
            .execute()
        )
        rows = resp.data if resp else []
        if not rows:
            return False
        trade_id = rows[0]["id"]
        res = _client().table("trades").update({"user_thesis": thesis.strip()}).eq("id", trade_id).execute()
        # a 0-row update (the id matched no row) is not a write
        return bool(getattr(res, "data", None))
    except Exception as e:
        from stock_analyzer import api_health as _ah
        _record_db_error(str(e)[:120])
        return False


# ── Weekly Debriefs (AI Insights — F-3) ──────────────────────────────────────

_WEEKLY_DEBRIEF_COLS = [
    "id", "week_ending", "generated_at", "performance_pct", "spy_pct",
    "alpha_pct", "section_facts", "section_decisions", "section_patterns",
    "section_watchnext", "email_sent", "email_sent_at", "metrics_version",
    # which acted rule wrote the entry-signal bullets (NULL / 1 = the old same-day
    # any-trade rule; ACTED_RULE_VERSION = the shared entry-call rule). None-safe on read.
    "acted_rule_version",
    # which hand wrote sections 3 (verdict) and 4: NULL = the AI wrote them; 1 =
    # debrief_standing.SECTIONS_VERSION (the app's standing sell decisions + Patterns verdict).
    # No compat retry on save: a missing column fails the save loudly (DDL:
    # docs/sql/weekly-debriefs-decision-sections-version.sql).
    "decision_sections_version",
]


def load_weekly_debriefs_or_none(limit: int = 4) -> "pd.DataFrame | None":
    """Same query as `load_weekly_debriefs`, but `None` (the offline sentinel)
    when the table could not be read, so "no debrief for this week" is never
    confused with "couldn't check". An EMPTY frame means the read succeeded and
    there are no rows. Never raises."""
    import pandas as pd
    if not has_db():
        return None
    try:
        rows = (
            _client()
            .table("weekly_debriefs")
            .select("*")
            .order("week_ending", desc=True)
            .limit(limit)
            .execute()
            .data
        )
        return pd.DataFrame(rows) if rows else pd.DataFrame(columns=_WEEKLY_DEBRIEF_COLS)
    except Exception:
        return None


def load_weekly_debriefs(limit: int = 4) -> "pd.DataFrame":
    """Load the most recent weekly debriefs, newest first. Lenient: a failed
    read degrades to the same empty frame as "none yet" (display callers);
    use `load_weekly_debriefs_or_none` where that distinction matters."""
    import pandas as pd
    df = load_weekly_debriefs_or_none(limit)
    return pd.DataFrame(columns=_WEEKLY_DEBRIEF_COLS) if df is None else df


def save_weekly_debrief(record: dict) -> bool:
    """Upsert a weekly debrief record (unique on week_ending)."""
    if is_readonly():
        return False
    if not has_db():
        return False
    try:
        _client().table("weekly_debriefs").upsert(
            record, on_conflict="week_ending"
        ).execute()
        return True
    except Exception as e:
        from stock_analyzer import api_health as _ah
        _record_db_error(str(e)[:120])
        return False


# ── Monthly Intelligence Reports (AI Insights — F-4) ─────────────────────────

_MONTHLY_REPORT_COLS = [
    "id", "period_start", "period_end", "generated_at", "engine_alpha_pct",
    "acted_count", "missed_count", "section_entry_quality",
    "section_signal_discipline", "section_thesis", "section_patterns",
    "viz_json", "email_sent", "email_sent_at",
]


def load_monthly_reports_or_none(limit: int = 3) -> "pd.DataFrame | None":
    """Same query as `load_monthly_reports`, but `None` (the offline sentinel)
    when the table could not be read (including "table not created yet"), so
    "no report for this period" is never confused with "couldn't check". An
    EMPTY frame means the read succeeded and there are no rows. Never raises."""
    import pandas as pd
    if not has_db():
        return None
    try:
        rows = (
            _client()
            .table("monthly_reports")
            .select("*")
            .order("period_end", desc=True)
            .limit(limit)
            .execute()
            .data
        )
        return pd.DataFrame(rows) if rows else pd.DataFrame(columns=_MONTHLY_REPORT_COLS)
    except Exception:
        return None


def load_monthly_reports(limit: int = 3) -> "pd.DataFrame":
    """Load the most recent monthly intelligence reports, newest first. Empty
    DataFrame when the table does not exist yet (inert until DDL is applied).
    Lenient; use `load_monthly_reports_or_none` where a failed read must be
    told apart from "none yet"."""
    import pandas as pd
    df = load_monthly_reports_or_none(limit)
    return pd.DataFrame(columns=_MONTHLY_REPORT_COLS) if df is None else df


def save_monthly_report(record: dict) -> bool:
    """Upsert a monthly intelligence report (unique on period_end)."""
    if is_readonly():
        return False
    if not has_db():
        return False
    try:
        _client().table("monthly_reports").upsert(
            record, on_conflict="period_end"
        ).execute()
        return True
    except Exception as e:
        from stock_analyzer import api_health as _ah
        _record_db_error(str(e)[:120])
        return False


# ── Analyst Coverage (AI Insights — Ideas Inbox) ─────────────────────────────

_ANALYST_COVERAGE_COLS = [
    "id", "ticker", "company", "article_date", "report_type",
    "analysts", "consensus_rating", "avg_pt", "high_pt", "low_pt",
    "thesis", "catalysts", "risks", "raw_text", "source", "created_at",
    "price_at_article_date", "composite_score_at_save",
]


def save_analyst_coverage(record: dict) -> bool:
    """Insert one analyst-coverage record. Append-only (each article is a distinct row)."""
    if is_readonly():
        return False
    if not has_db():
        return False
    try:
        _client().table("analyst_coverage").insert(record).execute()
        return True
    except Exception as e:
        from stock_analyzer import api_health as _ah
        _record_db_error(str(e)[:120])
        return False


# PostgREST's own server-side default row cap on an unpaginated `.select()`
# -- see _RECOMMENDATIONS_PAGE_SIZE's docstring for the full history. Used
# ONLY by the `limit=None` ("give me everything") path below -- a real int
# `limit` (including the default 100) keeps the original single-`.limit()`
# call, never paginates.
_ANALYST_COVERAGE_PAGE_SIZE = 1000


def _load_analyst_coverage_all_pages(ticker: str | None, days: int | None) -> list:
    """Shared paginated query for load_analyst_coverage()/
    load_analyst_coverage_or_none() when `limit=None` -- pages through every
    row via `.range()` (mirrors _load_recommendations_all_pages) instead of
    a single `.limit(N).execute()` capped at a guessed magic number (5000,
    then 10000 -- callers were always trying to say "give me everything").
    Raises on failure -- callers keep their own distinct except-branch
    contracts (empty DataFrame vs None).

    Orders by (article_date desc, id desc), not article_date alone -- two
    articles saved the same day tie on article_date, and `.range()`
    pagination re-executes the query per page, so a tie with no unique
    secondary key is not guaranteed to sort the same way across those
    separate executions (Opus review finding, 2026-09-23 -- see
    _DAILY_SNAPSHOTS_PAGE_SIZE's docstring for the general shape). This
    table has an unused `id` PK sitting right there, so use it."""
    from datetime import datetime, timedelta
    import pytz
    # Cutoff computed once, so every page of one read shares the same bound
    # (it used to be re-derived per page).
    cutoff = None
    if days:
        _et = pytz.timezone("America/New_York")
        cutoff = (datetime.now(tz=_et) - timedelta(days=days)).date().isoformat()

    def _build():
        q = _client().table("analyst_coverage").select("*")
        if ticker:
            q = q.eq("ticker", ticker.strip().upper())
        if cutoff is not None:
            q = q.gte("article_date", cutoff)
        return q.order("article_date", desc=True).order("id", desc=True)

    return _read_all_pages(_build, _ANALYST_COVERAGE_PAGE_SIZE, dedupe_key="id")


def load_analyst_coverage(
    ticker: str | None = None,
    days: int | None = None,
    limit: int | None = 100,
) -> "pd.DataFrame":
    """Load analyst coverage rows, newest first. Empty DataFrame on any failure or missing table.

    ticker  — filter to a single ticker (optional).
    days    — restrict to articles with article_date >= today_ET − days (optional).
    limit   — max rows returned (default 100). Pass `limit=None` for the
              FULL table, paginated via `.range()` in
              `_ANALYST_COVERAGE_PAGE_SIZE` chunks rather than a single
              `.limit(N)` call -- several callers needed "give me
              everything" and were guessing an ever-bigger magic number
              (5000, then 10000) instead of a real unbounded mode. A real
              int here (including this default of 100) behaves EXACTLY as
              before: a single non-paginating `.limit(limit).execute()`.
    """
    import pandas as pd
    empty = pd.DataFrame(columns=_ANALYST_COVERAGE_COLS)
    if not has_db():
        return empty
    try:
        if limit is None:
            rows = _load_analyst_coverage_all_pages(ticker, days)
        else:
            q = _client().table("analyst_coverage").select("*")
            if ticker:
                q = q.eq("ticker", ticker.strip().upper())
            if days:
                from datetime import datetime, timedelta
                import pytz
                _et = pytz.timezone("America/New_York")
                cutoff = (datetime.now(tz=_et) - timedelta(days=days)).date().isoformat()
                q = q.gte("article_date", cutoff)
            rows = q.order("article_date", desc=True).limit(limit).execute().data
        if not rows:
            return empty
        df = pd.DataFrame(rows)
        for col in _ANALYST_COVERAGE_COLS:
            if col not in df.columns:
                df[col] = None
        return df
    except Exception:
        return empty


def load_analyst_coverage_or_none(
    ticker: str | None = None,
    days: int | None = None,
    limit: int | None = 100,
) -> "pd.DataFrame | None":
    """
    Same query as load_analyst_coverage(), but distinguishes a genuine
    zero-row result (returns an empty DataFrame) from a failed load --
    missing credentials or a raised exception during the query (returns
    None). load_analyst_coverage() itself cannot make this distinction (its
    except branch returns the same empty DataFrame either way), which is
    fine for its existing consumers (Ideas Inbox, Research Scorecard, My
    Edge, Predictive Analytics, the analyst-vs-engine calibration matrix --
    all of which already degrade gracefully to "no coverage yet") but unsafe
    for a consumer where "load failed" must never be treated as "zero
    coverage rows exist" -- the offline-sentinel-collapse bug class.

    `limit` follows load_analyst_coverage()'s same contract: a real int
    (including the default 100) is a single non-paginating `.limit()` call,
    byte-identical to before; `limit=None` pages through the full table.
    """
    import pandas as pd
    empty = pd.DataFrame(columns=_ANALYST_COVERAGE_COLS)
    if not has_db():
        return None
    try:
        if limit is None:
            rows = _load_analyst_coverage_all_pages(ticker, days)
        else:
            q = _client().table("analyst_coverage").select("*")
            if ticker:
                q = q.eq("ticker", ticker.strip().upper())
            if days:
                from datetime import datetime, timedelta
                import pytz
                _et = pytz.timezone("America/New_York")
                cutoff = (datetime.now(tz=_et) - timedelta(days=days)).date().isoformat()
                q = q.gte("article_date", cutoff)
            rows = q.order("article_date", desc=True).limit(limit).execute().data
        if not rows:
            return empty
        df = pd.DataFrame(rows)
        for col in _ANALYST_COVERAGE_COLS:
            if col not in df.columns:
                df[col] = None
        return df
    except Exception:
        return None


def delete_analyst_coverage(row_id) -> bool:
    """Delete a single analyst-coverage record by id."""
    if is_readonly():
        return False
    if not has_db():
        return False
    try:
        _client().table("analyst_coverage").delete().eq("id", row_id).execute()
        return True
    except Exception as e:
        from stock_analyzer import api_health as _ah
        _record_db_error(str(e)[:120])
        return False


def update_analyst_coverage_price(row_id, price: float) -> bool:
    """Backfill price_at_article_date on one existing analyst-coverage row.
    Used by scripts/backfill_analyst_prices.py; awareness-only, never gates."""
    if is_readonly():
        return False
    if not has_db():
        return False
    try:
        res = _client().table("analyst_coverage").update({"price_at_article_date": price}).eq("id", row_id).execute()
        # a 0-row update (the id matched no row) is not a write
        return bool(getattr(res, "data", None))
    except Exception as e:
        from stock_analyzer import api_health as _ah
        _record_db_error(str(e)[:120])
        return False


# ── Earnings Context (Phase 1 — pre-earnings playbook enrichment) ─────────────

def save_earnings_context(records: list[dict]) -> None:
    """Bulk upsert earnings_context rows on (ticker, article_date).
    Ships inert if the table doesn't exist yet (graceful degradation)."""
    if is_readonly() or not has_db() or not records:
        return
    try:
        _client().table("earnings_context").upsert(
            records, on_conflict="ticker,article_date"
        ).execute()
    except Exception as e:
        from stock_analyzer import api_health as _ah
        _record_db_error(str(e)[:120])


def load_earnings_context(ticker: str, max_age_days: int = 30) -> dict | None:
    """Return the most recent earnings_context row for ticker within max_age_days.
    Returns None on any failure or missing table (graceful degradation)."""
    if not has_db():
        return None
    try:
        from datetime import datetime, timedelta
        import pytz
        _et = pytz.timezone("America/New_York")
        cutoff = (datetime.now(tz=_et) - timedelta(days=max_age_days)).date().isoformat()
        rows = (
            _client()
            .table("earnings_context")
            .select("*")
            .eq("ticker", ticker.strip().upper())
            .gte("article_date", cutoff)
            .order("article_date", desc=True)
            .limit(1)
            .execute()
            .data
        )
        return rows[0] if rows else None
    except Exception:
        return None


def load_all_earnings_context() -> dict[str, list[dict]]:
    """Fetch ALL earnings_context rows with no date cutoff, grouped by ticker.
    Returns {ticker_upper: [row, ...]} oldest-first per ticker. Used by the
    Workflow ROI classifier which needs to match historical BUY trades against
    research saved anywhere in the app's lifetime (not just the recent window).
    Returns {} on any failure (graceful degradation)."""
    if not has_db():
        return {}
    try:
        rows = (
            _client()
            .table("earnings_context")
            .select("*")
            .order("article_date", desc=False)
            .execute()
            .data
        ) or []
        result: dict[str, list[dict]] = {}
        for row in rows:
            t = (row.get("ticker") or "").strip().upper()
            if t:
                result.setdefault(t, []).append(row)
        return result
    except Exception:
        return {}


def load_earnings_context_batch(tickers: list[str], max_age_days: int = 30) -> dict[str, dict]:
    """Fetch earnings_context rows for all tickers in one query.
    Returns {ticker: row} — missing tickers are absent from the dict.
    Returns {} on any failure (graceful degradation)."""
    if not has_db() or not tickers:
        return {}
    try:
        from datetime import datetime, timedelta
        import pytz
        _et = pytz.timezone("America/New_York")
        cutoff = (datetime.now(tz=_et) - timedelta(days=max_age_days)).date().isoformat()
        upper_tickers = [t.strip().upper() for t in tickers]
        rows = (
            _client()
            .table("earnings_context")
            .select("*")
            .in_("ticker", upper_tickers)
            .gte("article_date", cutoff)
            .order("article_date", desc=True)
            .execute()
            .data
        )
        result: dict[str, dict] = {}
        for row in (rows or []):
            t = (row.get("ticker") or "").strip().upper()
            if t and t not in result:
                result[t] = row
        return result
    except Exception:
        return {}


# ── Earnings Results (Phase 2 — post-earnings F-1 thesis checkpoint) ──────────

def save_earnings_results(records: list[dict]) -> None:
    """Bulk upsert earnings_results rows on (ticker, report_date).
    Ships inert if the table doesn't exist yet (graceful degradation)."""
    if is_readonly() or not has_db() or not records:
        return
    try:
        _client().table("earnings_results").upsert(
            records, on_conflict="ticker,report_date"
        ).execute()
    except Exception as e:
        from stock_analyzer import api_health as _ah
        _record_db_error(str(e)[:120])


def load_earnings_result(ticker: str, lookback_days: int = 90) -> dict | None:
    """Return the most recent earnings_results row for ticker within lookback_days.
    Returns None on any failure or missing table (graceful degradation)."""
    if not has_db():
        return None
    try:
        from datetime import datetime, timedelta
        import pytz
        _et = pytz.timezone("America/New_York")
        cutoff = (datetime.now(tz=_et) - timedelta(days=lookback_days)).date().isoformat()
        rows = (
            _client()
            .table("earnings_results")
            .select("*")
            .eq("ticker", ticker.strip().upper())
            .gte("report_date", cutoff)
            .order("report_date", desc=True)
            .limit(1)
            .execute()
            .data
        )
        return rows[0] if rows else None
    except Exception:
        return None


def recalculate_from_trades(trades_df: pd.DataFrame) -> dict:
    """
    Replay every trade chronologically to derive the truthful holdings table
    plus the correct realized_pnl for each SELL row. Use this whenever the
    trades table has been modified in a way that could put holdings out of
    sync — most commonly after deleting trades, since holdings updates are
    incremental and don't auto-revert on delete.

    The bug this catches: bad SELL rows reduce holdings_df.Shares at save
    time. Deleting those SELLs removes the trade row but leaves Shares in
    the corrupted state — and the next legitimate SELL then auto-fills its
    cost_basis from the wrong avg_cost, producing wrong realized_pnl (e.g.
    NFLX +$177 when it should have been negative).

    Returns:
      {
        "holdings_df":             pd.DataFrame with columns
                                    [Ticker, Shares, Avg Cost ($), Asset Type]
                                    ("etf" when ANY trade row for the ticker
                                    carries asset_type "etf", else "stock"; a
                                    trades frame with no asset_type column
                                    reads all "stock"),
        "realized_pnl_corrections": dict mapping trade_id → corrected
                                    realized_pnl for SELL rows whose stored
                                    value differs from the replay result,
        "warnings":                 list[str] — SELLs encountered with no
                                    prior BUY in the trades table (history
                                    gap, can't compute correct cost basis),
      }
    """
    from stock_analyzer import asset_type as _at
    holdings: dict[str, dict] = {}                # ticker → {shares, avg_cost}
    corrections: dict[int, dict] = {}             # trade_id → {realized_pnl, cost_basis}
    warnings: list[str] = []
    etf_tickers: set[str] = set()                 # any trade row (BUY/SELL/SPLIT) says "etf"

    if trades_df is None or trades_df.empty:
        return {
            "holdings_df":              pd.DataFrame(columns=["Ticker", "Shares", "Avg Cost ($)", "Asset Type"]),
            "realized_pnl_corrections": {},
            "warnings":                 [],
        }

    # Chronological replay — oldest first so cost basis builds up correctly.
    # format='ISO8601' + utc=True handles mixed-precision timestamp strings
    # in the same column: raw-SQL inserts (rebaseline rows, no microseconds)
    # vs Python-SDK inserts (default `now()`, microsecond precision). Without
    # format='ISO8601', pandas infers format from the first row only, and
    # errors='coerce' silently turns the non-matching rows into NaT — which
    # then sort last via na_position='last' and trigger spurious "no prior
    # BUY" drift warnings on later SELLs.
    df = trades_df.copy()
    df["_sort_ts"] = pd.to_datetime(
        df["traded_at"], errors="coerce", utc=True, format="ISO8601"
    )
    df = df.sort_values(["_sort_ts", "id"], ascending=True, na_position="last")

    for _, row in df.iterrows():
        ticker = str(row.get("ticker", "")).upper().strip()
        action = str(row.get("action", "")).upper()
        # RbAsset (B3 C1): collected BEFORE the share/price skip, so any row that
        # names the ticker counts, and a rebuild re-saves an ETF as an ETF.
        if ticker and _at.normalize(row.get("asset_type")) == _at.ASSET_TYPE_ETF:
            etf_tickers.add(ticker)
        try:
            shares = float(row.get("shares") or 0)
            price  = float(row.get("price")  or 0)
        except (TypeError, ValueError):
            continue
        if not ticker or shares <= 0 or price <= 0:
            continue

        # Stock-split adjustment rows OVERWRITE the holding state rather than
        # accumulating. The Apply-Split handler in the Portfolio page inserts a
        # row with action='SPLIT', shares=adjusted_total_shares, price=
        # adjusted_avg_cost — exactly the new state of the holding after the
        # split. Without this branch, a Rebuild after a split would replay the
        # pre-split BUYs and overwrite the user's approved post-split holdings.
        if "SPLIT" in action:
            if shares > 0 and price > 0:
                holdings[ticker] = {"shares": shares, "avg_cost": price}
            continue

        if "BUY" in action:
            if ticker in holdings:
                h = holdings[ticker]
                new_shares = h["shares"] + shares
                if new_shares > 0:
                    h["avg_cost"] = (h["shares"] * h["avg_cost"] + shares * price) / new_shares
                    h["shares"]   = new_shares
            else:
                holdings[ticker] = {"shares": shares, "avg_cost": price}

        elif "SELL" in action:
            trade_id = row.get("id")
            if ticker in holdings:
                h               = holdings[ticker]
                correct_basis   = h["avg_cost"]
                correct_pnl     = round((price - correct_basis) * shares, 2)
                stored_pnl      = None
                try:
                    stored_pnl  = float(row.get("realized_pnl") or 0)
                except (TypeError, ValueError):
                    stored_pnl  = None
                stored_basis    = None
                try:
                    stored_basis = float(row.get("cost_basis") or 0)
                except (TypeError, ValueError):
                    stored_basis = None
                # Record a correction only when the stored figures actually differ —
                # avoid no-op DB writes on already-correct rows.
                needs_pnl_fix   = stored_pnl   is None or abs(stored_pnl   - correct_pnl)   > 0.01
                needs_basis_fix = stored_basis is None or abs(stored_basis - correct_basis) > 0.01
                if trade_id is not None and (needs_pnl_fix or needs_basis_fix):
                    corrections[int(trade_id)] = {
                        "realized_pnl":     correct_pnl,
                        "cost_basis":       round(correct_basis, 4),
                        "stored_pnl":       stored_pnl,
                        "stored_basis":     stored_basis,
                    }
                new_shares = h["shares"] - shares
                # Over-sell detection: a SELL larger than the open position
                # would silently drive shares negative and delete the row,
                # leaving no breadcrumb that the trade history is internally
                # inconsistent. Surface it as a warning and clamp at 0.
                if new_shares < -1e-6:
                    warnings.append(
                        f"SELL {ticker} {shares:.4f}sh exceeds current {h['shares']:.4f}sh "
                        f"on hand — trade history is internally inconsistent. "
                        f"Position closed; the over-sold {abs(new_shares):.4f}sh delta is unaccounted for."
                    )
                    new_shares = 0.0
                h["shares"] = new_shares
                if h["shares"] <= 1e-6:
                    del holdings[ticker]
            else:
                warnings.append(
                    f"SELL {ticker} {shares:.0f}sh @ ${price:.2f} has no prior BUY "
                    "in the trade history — cost basis can't be computed."
                )

    holdings_list = [
        {"Ticker": tk, "Shares": h["shares"], "Avg Cost ($)": round(h["avg_cost"], 4),
         "Asset Type": _at.ASSET_TYPE_ETF if tk in etf_tickers else _at.ASSET_TYPE_STOCK}
        for tk, h in holdings.items()
    ]
    holdings_df = pd.DataFrame(
        holdings_list, columns=["Ticker", "Shares", "Avg Cost ($)", "Asset Type"])

    return {
        "holdings_df":              holdings_df,
        "realized_pnl_corrections": corrections,
        "warnings":                 warnings,
    }


# ── Recommendations log ──────────────────────────────────────────────────────
#
# Every pick surfaced by Today's Brief (new_picks, add_positions, buy_candidates)
# is first-seen-captured here so we can answer questions like "how often did the
# App recommend X over the last month" and "which recs got acted on." Stored
# with a unique constraint on (ticker, rec_date, rec_type) so re-renders of the
# Brief during the same day don't create duplicates — only the first surface
# of each (ticker, type) on a given date is recorded.

_REC_COLS = ["id", "ticker", "rec_date", "rec_type", "surfaced_at",
             "price_at_surface", "composite_score", "momentum_score",
             "sector", "conviction", "verdict", "thesis", "weights_version",
             "asset_type"]


def save_scanner_cache(results_df, scan_date, source: str = "cron") -> bool:
    """Upsert the single-row (id=1) latest-scan snapshot.

    Stores the WHOLE scan DataFrame as JSON (orient="split") so Home can
    reconstruct `scanner_results` exactly — every column preserved, no schema
    mapping to drift. Written by the headless cron (source="cron") post-open and
    by a manual full scan (source="app"). System cache, but honours the read-only
    guard (it's a write). Best-effort; never raises.
    """
    if is_readonly():
        return False
    if not has_db() or results_df is None or getattr(results_df, "empty", True):
        return False
    try:
        _date = (scan_date.isoformat() if hasattr(scan_date, "isoformat")
                 else (str(scan_date)[:10] if scan_date else None))
        record = {
            "id":           1,
            "results_json": results_df.to_json(orient="split", date_format="iso"),
            "scan_date":    _date,
            "source":       str(source)[:16],
            "scanned_at":   pd.Timestamp.now(tz="UTC").isoformat(),
        }
        _client().table("scanner_cache").upsert(record, on_conflict="id").execute()
        return True
    except Exception:
        return False


def load_scanner_cache_result() -> tuple:
    """The saved scan with the read's outcome kept, so a failed read is not
    mistaken for "no saved scan" (R7 C9, ScannerHydrateFailSilent):
      ("ok", payload)   the payload `load_scanner_cache` returns
      ("none", None)    genuinely nothing saved: no DB configured (not a failed
                        read of a saved scan), no row, empty results_json, or an
                        empty frame
      ("failed", None)  the read or the parse raised (network, table, bad JSON)
    Never raises."""
    if not has_db():
        return ("none", None)
    try:
        from io import StringIO
        rows = (
            _client().table("scanner_cache")
            .select("results_json,scan_date,source,scanned_at")
            .eq("id", 1).limit(1).execute().data
        )
        if not rows:
            return ("none", None)
        row = rows[0]
        _json = row.get("results_json")
        if not _json:
            return ("none", None)
        df = pd.read_json(StringIO(_json), orient="split")
        if df is None or df.empty:
            return ("none", None)
        return ("ok", {
            "df":         df,
            "scan_date":  row.get("scan_date"),
            "source":     row.get("source"),
            "scanned_at": row.get("scanned_at"),
        })
    except Exception:
        return ("failed", None)


def load_scanner_cache() -> dict | None:
    """Return {"df": DataFrame, "scan_date": str|None, "source": str|None,
    "scanned_at": str|None} for the latest persisted scan, or None (DB offline /
    table missing / no scan yet / parse error). Never raises — None means "no
    persisted scan", so the app behaves exactly as today (empty until a manual
    scan). Callers that must tell "none saved" from "couldn't read" use
    `load_scanner_cache_result`."""
    status, payload = load_scanner_cache_result()
    return payload if status == "ok" else None


def save_recommendations(records: list[dict]) -> dict:
    """
    Persist new recommendations.

    Returns a diagnostic dict:
      {"attempted": N, "saved": M, "error": str | None}

    `attempted` counts records that passed normalization (had a ticker, date,
    and rec_type). `saved` is len(attempted) on success — supabase-py with
    ignore_duplicates=True doesn't tell us how many rows were actual inserts
    vs ignored, but a non-zero number here means the request didn't error
    out. `error` is a short string on failure (None on success).

    The DB defaults `surfaced_at` to now() — don't set it client-side so the
    first-seen timestamp is server-authoritative.
    """
    from stock_analyzer.constants import COMPOSITE_WEIGHTS_VERSION
    if is_readonly(): return {"attempted": 0, "saved": 0, "error": "read-only", "stripped": []}  # read-only viewer: no-op
    if not records or not has_db():
        return {"attempted": 0, "saved": 0, "error": None, "stripped": []}
    # A recommendation dated on a weekend/holiday describes a session that
    # never happened (the app recorded 250+ of these on weekend visits until
    # 2026-10-14). Dropped here, at the one write boundary every caller
    # shares. All-dropped reads as attempted=0 -- "nothing to record", which
    # System Trust grades ok, never as a failed write.
    from stock_analyzer.write_guards import split_non_trading_rows
    records, _non_trading = split_non_trading_rows(records, "rec_date")
    _warn_non_trading("save_recommendations", _non_trading)
    if not records:
        return {"attempted": 0, "saved": 0, "error": None,
                "skipped_non_trading": _non_trading, "stripped": []}
    def _pos_num(x):
        """float(x) if it is a usable positive number, else None."""
        try:
            v = float(x) if x is not None else None
        except (TypeError, ValueError):
            return None
        if v is None or not math.isfinite(v) or v <= 0:   # NaN AND ±inf (Low-D)
            return None
        return v

    def _int_or_none(x):
        try:
            return int(x) if x is not None else None
        except (TypeError, ValueError):
            return None

    def _bool_or_none(x):
        try:
            return bool(x) if x is not None else None
        except (TypeError, ValueError):
            return None

    # Overflow-pick provenance (grow-today-owns-buys D3/N5). A key is added
    # ONLY when at least one row in the batch carries a value, so every
    # pre-existing caller (new_pick, add_winner, ...) still sends row dicts
    # WITHOUT these keys -- PostgREST rejects an unknown column outright. When
    # any row carries one, the key goes on EVERY row of the batch (None
    # elsewhere) so the batch's key set is uniform.
    # lane_call / email_call (Watchlist lane call, 2026-12-28) ride the same rule: a key is sent only
    # when some row of the batch carries a value, then on every row of the batch.
    _hold_keys = tuple(k for k in ("hold_reason", "rec_budget_state", "lane_call", "email_call")
                       if any(x.get(k) is not None for x in records))
    payload = []
    for r in records:
        tk = str(r.get("ticker", "")).strip().upper()
        rt = str(r.get("rec_type", "")).strip()
        rd = r.get("rec_date")
        if not tk or not rt or rd is None:
            continue
        rd_str = rd.isoformat() if hasattr(rd, "isoformat") else str(rd)[:10]
        # price_at_surface is what the rec was priced at when first seen.
        # Coerce defensively — a zero or negative price isn't useful, store
        # NULL in that case so downstream "would-have-gained" math can skip it.
        _pas = r.get("price_at_surface")
        try:
            _pas = float(_pas) if _pas is not None else None
            if _pas is not None and _pas <= 0:
                _pas = None
        except (TypeError, ValueError):
            _pas = None
        payload.append({
            "ticker":           tk,
            "rec_date":         rd_str,
            "rec_type":         rt,
            "price_at_surface": _pas,
            "composite_score":  r.get("composite_score"),
            "momentum_score":   r.get("momentum_score"),
            "sector":           r.get("sector"),
            "conviction":       r.get("conviction"),
            "verdict":          r.get("verdict"),
            "thesis":           (str(r.get("thesis") or "")[:600]) or None,
            "s_score":          r.get("s_score"),
            "avg_sent":         r.get("avg_sent"),
            "t_score":          r.get("t_score"),
            "bq_score":         r.get("bq_score"),
            "val_score":        r.get("val_score"),
            # Sizing capture (F-249 Phase 2). Coerced like price_at_surface —
            # a non-numeric or non-positive suggestion is stored NULL rather
            # than poisoning the take-rate arithmetic Phase 3 will run on it.
            "rec_shares":          _pos_num(r.get("rec_shares")),
            "rec_stop":            _pos_num(r.get("rec_stop")),
            "rec_portfolio_value": _pos_num(r.get("rec_portfolio_value")),
            "rec_sizing_version":  _int_or_none(r.get("rec_sizing_version")),
            # Watchlist ENTER_NOW capture (2026-09-09). Provenance only — never
            # None-coalesced to False, so "not recorded" stays distinguishable
            # from "recorded, not held" once the column exists.
            "already_held":        _bool_or_none(r.get("already_held")),
            # Composite-weights version stamp (Phase 4 data-foundation
            # strategy, 2026-09-23). Stamped from constants.COMPOSITE_WEIGHTS_VERSION
            # directly — NEVER read from `r` — so this is a shared write-boundary
            # guarantee that holds for every caller uniformly, with zero
            # build-site changes required. See db.py's header docstring for
            # the NULL-means-"not-yet-backfilled" semantics.
            "weights_version":     COMPOSITE_WEIGHTS_VERSION,
            # Asset-type plumbing (Phase 1 ETF support, F-279 §11). No
            # existing caller passes this yet — it reads NULL until a future
            # phase wires a real value, which normalizes to "stock" on read
            # (never "etf") via asset_type.normalize, same fail-safe default
            # as every other Phase 1 loader.
            "asset_type":          r.get("asset_type"),
        })
        for _hk in _hold_keys:
            _hv = r.get(_hk)
            payload[-1][_hk] = str(_hv)[:200] if _hv is not None else None
    if not payload:
        return {"attempted": 0, "saved": 0, "error": None, "stripped": []}
    # Writer-boundary sanitize (audit 2026-10-11 Low-D): composite_score and
    # the pillar sub-scores pass through raw from callers, so ONE NaN/±inf
    # (or a numpy int, which JSON can't encode) used to fail the whole day's
    # batch. Non-finite -> None (NULL, the same "not measured" every reader
    # already handles), warned by key; numpy numbers -> native.
    payload = _sanitize_for_write(payload, "save_recommendations")

    # Columns that require an ALTER TABLE DDL before they exist. FIVE GENERATIONS
    # (F-179 sentiment, the 2026-08-01 pillar-score cols, F-249 sizing,
    # already_held, and 2026-09-23's weights_version), stripped independently —
    # most of these already exist in production; only the newest pending its own
    # DDL is actually missing at any given time. A column-missing error must
    # strip ONLY the columns actually still missing — stripping an unrelated,
    # already-working generation too on one column's missing error would
    # silently stop persisting that unrelated data for the entire window until
    # its own DDL is applied, with no error surfaced (saved=N, error=None) to
    # reveal the loss.
    _LANE_CALL_COLS = frozenset(("lane_call", "email_call"))
    _HOLD_COLS = frozenset(("hold_reason", "rec_budget_state"))
    _ASSET_TYPE_COLS = frozenset(("asset_type",))
    _WEIGHTS_VERSION_COLS = frozenset(("weights_version",))
    _ENTER_NOW_COLS = frozenset(("already_held",))
    _F249_SIZING_COLS = frozenset(("rec_shares", "rec_stop",
                                   "rec_portfolio_value", "rec_sizing_version"))
    _QA_PILLAR_COLS = frozenset(("t_score", "bq_score", "val_score"))
    _F179_COLS      = frozenset(("s_score", "avg_sent"))
    _OPTIONAL_COLS  = (_LANE_CALL_COLS | _HOLD_COLS | _ASSET_TYPE_COLS | _WEIGHTS_VERSION_COLS | _ENTER_NOW_COLS
                       | _F249_SIZING_COLS | _QA_PILLAR_COLS | _F179_COLS)
    # NEWEST GENERATION FIRST. The strip cascade peels one generation at a time
    # in this order, so a "rec_shares is missing" error cannot also discard the
    # pillar scores and sentiment that are already working in production. Append
    # new generations to the FRONT, never extend an existing frozenset.
    _COL_GENERATIONS = (_LANE_CALL_COLS, _HOLD_COLS, _ASSET_TYPE_COLS, _WEIGHTS_VERSION_COLS, _ENTER_NOW_COLS,
                        _F249_SIZING_COLS, _QA_PILLAR_COLS, _F179_COLS)

    def _upsert(rows):
        try:
            _client().table("recommendations").upsert(
                rows,
                on_conflict="ticker,rec_date,rec_type",
                ignore_duplicates=True,
            ).execute()
            return True, None
        except TypeError:
            return None, "compat"   # ignore_duplicates unsupported — try insert
        except Exception as exc:
            return False, str(exc)

    def _insert(rows):
        try:
            _client().table("recommendations").insert(rows).execute()
            return True, None
        except Exception as exc:
            return False, str(exc)

    def _strip(rows, cols):
        return [{k: v for k, v in row.items() if k not in cols} for row in rows]

    def _col_missing(err_str):
        low = (err_str or "").lower()
        # PostgREST's actual missing-column wording is "Could not find the
        # 'X' column of 'Y' in the schema cache" (code PGRST204) — NOT "does
        # not exist" / "unknown column". Those two were the only patterns
        # checked here until a live PGRST204 on 2026-08-07 slipped past this
        # match entirely, so the strip-and-retry cascade below never
        # triggered and every pillar-score-bearing recommendation row failed
        # outright (saved=0) instead of degrading gracefully.
        # Note: PGRST204 can also fire transiently when a column DOES exist
        # but PostgREST's schema cache hasn't refreshed yet post-DDL — this
        # still strips the pillar scores for that one request (saved=N,
        # error=None). Acceptable: it only ever drops the optional score
        # columns, never the row itself that F-233 depends on.
        return ("does not exist" in low or "unknown column" in low
                or "could not find the" in low or "pgrst204" in low) and \
               any(c in low for c in _OPTIONAL_COLS)

    def _missing_generation(err_str):
        """The generation containing the column PostgREST actually NAMED.

        Targeted, not positional. Peeling generations blind (newest-first)
        would strip the sizing columns on a `bq_score`-missing error — data
        that is working, discarded because something unrelated is absent, which
        is the precise failure this cascade exists to prevent. PostgREST names
        the offending column, so use it.
        """
        low = (err_str or "").lower()
        if not _col_missing(err_str):
            return None
        for generation in _COL_GENERATIONS:
            if any(c in low for c in generation):
                return generation
        return None

    def _with_retry(call_fn, rows):
        """call_fn(rows); on a column-missing error strip ONLY the generation
        that error names, and retry — repeating if the retry then reveals a
        DIFFERENT missing generation (e.g. a fresh DB with no DDL applied).

        Stripping every optional column on the first failure would silently
        stop persisting already-working data (sentiment, pillar scores, sizing)
        for the entire window, and report success while doing it
        (saved=N, error=None). Returns (ok, err, rows_used).
        """
        ok, err = call_fn(rows)
        stripped, used = set(), rows
        for _ in range(len(_COL_GENERATIONS)):
            if ok is not False:
                return ok, err, used
            generation = _missing_generation(err)
            # `<=` is subset: guards against re-stripping a generation we have
            # already removed, which would otherwise spin without progress.
            if generation is None or generation <= stripped:
                return ok, err, used
            stripped |= generation
            used = _strip(rows, stripped)
            ok, err = call_fn(used)
        # Last-resort floor. Targeting is a strict improvement over the old
        # blind newest-first peel, but it can terminate in a hard saved=0 if the
        # error string ever names a column from a NEWER generation than the one
        # actually missing (e.g. a PostgREST hint mentioning a column that does
        # exist). Unlikely — supabase-py stringifies a single-column PGRST204
        # with hint: None — and it fails loudly rather than silently. Even so,
        # the pre-targeting code had an unconditional strip-everything stage,
        # and dropping that floor would be a regression in resilience for a
        # log the recommendation history depends on.
        if ok is False and _col_missing(err) and stripped != _OPTIONAL_COLS:
            used = _strip(rows, _OPTIONAL_COLS)
            ok, err = call_fn(used)
        return ok, err, used

    # ignore_duplicates compat (TypeError) is a client-library signature issue,
    # independent of which columns are present — it would raise on the very
    # first attempt below, before any stripping, so it's detected once here.
    def _stripped_cols(sent):
        """The optional columns the cascade dropped: keys of the batch that the retried rows lack."""
        have = set().union(*(r.keys() for r in sent)) if sent else set()
        want = set().union(*(r.keys() for r in payload))
        return sorted(want - have)

    ok, err, used = _with_retry(_upsert, payload)
    if ok is True:
        return {"attempted": len(used), "saved": len(used), "error": None,
                "stripped": _stripped_cols(used)}
    if ok is None:                  # TypeError compat path — fall through to insert
        ok2, err2, used2 = _with_retry(_insert, used)
        if ok2 is True:
            return {"attempted": len(used2), "saved": len(used2), "error": None,
                    "stripped": _stripped_cols(used2)}
        from stock_analyzer import api_health as _ah
        _record_db_error(f"rec_log_insert: {(err2 or '')[:100]}")
        return {"attempted": len(payload), "saved": 0, "error": (err2 or "")[:200],
                "stripped": _stripped_cols(used2)}
    # ok is False — upsert (including the missing-column retry cascade) still errored
    from stock_analyzer import api_health as _ah
    _record_db_error(f"rec_log_upsert: {(err or '')[:100]}")
    return {"attempted": len(payload), "saved": 0, "error": (err or "")[:200],
            "stripped": _stripped_cols(used)}


def update_enter_now_email_call(rec_date, calls: dict) -> dict:
    """The cron's call on today's Enter Now rows, written onto rows the 📋 Watchlist page wrote FIRST
    (`save_recommendations` keeps the first writer, ON CONFLICT DO NOTHING, so a page row written before
    the 09:45 capture holds a NULL `email_call` the cron's save can no longer set). `calls` is
    {TICKER: value}, the cron's `watchlist_lane_call.email_call_for` values.

    Returns {"updated": int, "error": str | None}; never raises.
    - read-only or no database -> {"updated": 0, "error": None}, no DB call.
    - A column-scoped UPDATE of `email_call` ONLY, on rows where rec_type = 'enter_now', rec_date =
      `rec_date` and the ticker is in `calls` (upper-cased); no other column is touched and no row is
      ever inserted.
    - UPGRADE-ONLY: a stored NULL takes any cron value; a stored value in the D-B "not called" class
      (grow_vetoed, unchecked, ...) is upgraded ONLY to a grading-`call` value (`buy`, `scanner_go`: the
      email then did call the name), never to held / protective / sold_today (a later buy or sale of
      the name is not an email call). A seen value is never changed, so `buy` never becomes
      `grow_vetoed`. Values outside the cron vocabulary are skipped.
    - A PGRST204 naming `email_call` is {"updated": 0, "error": "column missing"}.
    - No matching row (including a weekend / holiday `rec_date`, which `save_recommendations` never
      stores) is {"updated": 0, "error": None}."""
    out = {"updated": 0, "error": None}
    try:
        if is_readonly() or not has_db():
            return out
        from stock_analyzer import watchlist_lane_call as _wlc
        rd = rec_date.isoformat() if hasattr(rec_date, "isoformat") else str(rec_date)[:10]
        by_val: dict = {}
        for tk, val in (calls or {}).items():
            t = str(tk or "").strip().upper()
            v = _wlc.normalize_tag(val)
            if t and v in _wlc.CRON_VALUES:
                by_val.setdefault(v, []).append(t)
        not_called = sorted(_wlc.NOT_CALLED_VALUES)
        n = 0
        for val, tks in sorted(by_val.items()):
            base = (_client().table("recommendations").update({"email_call": val})
                    .eq("rec_type", "enter_now").eq("rec_date", rd).in_("ticker", sorted(set(tks))))
            queries = [base.is_("email_call", "null")]                 # NULL -> any cron value
            if val in _wlc.UPGRADE_TARGET_VALUES:                      # not called -> a call
                queries.append(
                    _client().table("recommendations").update({"email_call": val})
                    .eq("rec_type", "enter_now").eq("rec_date", rd).in_("ticker", sorted(set(tks)))
                    .in_("email_call", not_called))
            for q in queries:
                res = q.execute()
                rows = getattr(res, "data", None)
                n += len(rows) if isinstance(rows, list) else 0
        out["updated"] = n
        return out
    except Exception as exc:
        low = str(exc).lower()
        if ("pgrst204" in low or "could not find the" in low or "does not exist" in low) \
                and "email_call" in low:
            return {"updated": 0, "error": "column missing"}
        try:
            _record_db_error(f"enter_now_email_call_update: {str(exc)[:100]}")
        except Exception:
            pass
        return {"updated": out["updated"], "error": f"raised: {exc}"[:160]}


def save_gate_suppressions(rows: list[dict]) -> dict:
    """Persist gate-suppression rows to gate_suppressions (UPSERT ONLY).

    Returns {"attempted": N, "saved": M, "error": str | None}.

    Hard rules:
    - is_readonly() → immediate no-op (read-only viewer must never write).
    - not rows or not has_db() → clean no-op.
    - UPSERT only (on_conflict="ticker,rec_date,gate_id,source",
      ignore_duplicates=True). NO plain .insert() fallback — copying
      save_recommendations' TypeError fallback would expose this table to the
      same unbounded-reinsert bug account_flows suffered 2026-08-24 (plan F5).
    - Does NOT set suppressed_at client-side; the DB default owns it (same
      reasoning as surfaced_at in save_recommendations).
    - Drops rows missing ticker / rec_date / gate_id / source.
    - Never raises; catches broadly and returns the error string.
    """
    if is_readonly():
        return {"attempted": 0, "saved": 0, "error": "read-only"}
    if not rows or not has_db():
        return {"attempted": 0, "saved": 0, "error": None}
    # Weekend/holiday-dated suppressions are not market-day calls (same
    # reasoning and contract as save_recommendations, 2026-10-14).
    from stock_analyzer.write_guards import split_non_trading_rows
    rows, _non_trading = split_non_trading_rows(rows, "rec_date")
    _warn_non_trading("save_gate_suppressions", _non_trading)
    if not rows:
        return {"attempted": 0, "saved": 0, "error": None,
                "skipped_non_trading": _non_trading}

    def _pos_num_gs(x):
        """float if strictly positive, else None — mirrors _pos_num / price_at_surface."""
        try:
            v = float(x) if x is not None else None
        except (TypeError, ValueError):
            return None
        if v is None or not math.isfinite(v) or v <= 0:   # NaN AND ±inf (Low-D)
            return None
        return v

    def _safe_float_gs(x):
        """NaN/numpy-safe float coerce; PERMITS <= 0 — for gate_value, thresholds, scores."""
        try:
            v = float(x) if x is not None else None
        except (TypeError, ValueError):
            return None
        if v is None or not math.isfinite(v):   # NaN AND ±inf (Low-D)
            return None
        return v

    payload: list[dict] = []
    for r in rows:
        tk  = str(r.get("ticker", "")).strip().upper()
        gid = str(r.get("gate_id", "")).strip()
        rd  = r.get("rec_date")
        src = str(r.get("source", "")).strip()
        if not tk or not gid or rd is None or not src:
            continue
        rd_str = rd.isoformat() if hasattr(rd, "isoformat") else str(rd)[:10]

        payload.append({
            "ticker":           tk,
            "gate_id":          gid,
            "rec_date":         rd_str,
            "source":           src,
            "lane":             r.get("lane"),
            "counterfactual":   r.get("counterfactual"),
            "tone":             r.get("tone"),
            "price_at_suppress": _pos_num_gs(r.get("price_at_suppress")),
            "composite_score":  _safe_float_gs(r.get("composite_score")),
            "momentum_score":   _safe_float_gs(r.get("momentum_score")),
            "sector":           r.get("sector"),
            "gate_value":       _safe_float_gs(r.get("gate_value")),
            "gate_threshold":   _safe_float_gs(r.get("gate_threshold")),
            "reason":           (str(r.get("reason") or "")[:300]) or None,
        })

    if not payload:
        return {"attempted": 0, "saved": 0, "error": None}
    # The float fields are coerced above, but lane/counterfactual/tone/sector
    # pass through raw: a numpy bool_ counterfactual (JSON can't encode it)
    # failed the WHOLE batch -- lost ledger rows the 12-month retirement
    # review depends on. Same boundary sanitize as the other writers (Low-D).
    payload = _sanitize_for_write(payload, "save_gate_suppressions")

    # Upsert only. No .insert() fallback — see plan finding F5 and the
    # account_flows unbounded-reinsert bug (2026-08-24).
    # TypeError compat: some deployed supabase-py versions raise TypeError on
    # `ignore_duplicates`. Retry WITHOUT ignore_duplicates (still an upsert) so
    # the unique constraint still deduplicates — but that flips first-writer-wins
    # to last-writer-wins for the duplicate row. This is an acceptable tradeoff:
    # the data is a snapshot, and the later write is more recent. Record it in
    # the error string so the cron _log line surfaces it.
    try:
        _client().table("gate_suppressions").upsert(
            payload,
            on_conflict="ticker,rec_date,gate_id,source",
            ignore_duplicates=True,
        ).execute()
        return {"attempted": len(payload), "saved": len(payload), "error": None}
    except TypeError:
        # ignore_duplicates kwarg unsupported — retry without it (still upsert;
        # tradeoff: last-writer-wins instead of first-writer-wins on duplicates).
        try:
            _client().table("gate_suppressions").upsert(
                payload,
                on_conflict="ticker,rec_date,gate_id,source",
            ).execute()
            return {"attempted": len(payload), "saved": len(payload),
                    "error": "compat: ignore_duplicates unsupported (last-writer-wins)"}
        except Exception as exc2:
            _record_db_error(f"gate_suppressions_upsert_compat: {str(exc2)[:100]}")
            return {"attempted": len(payload), "saved": 0, "error": str(exc2)[:200]}
    except Exception as exc:
        _record_db_error(f"gate_suppressions_upsert: {str(exc)[:100]}")
        return {"attempted": len(payload), "saved": 0, "error": str(exc)[:200]}


def save_g32_shadow(rows: list[dict]) -> dict:
    """Persist G-32 shadow rows to g32_shadow (UPSERT ONLY, measure-only data).

    Returns {"attempted": N, "saved": M, "error": str | None}, plus
    "missing_table": True when the table's DDL hasn't been applied yet (a
    skip, not a failure: saved=0, error=None). Mirrors save_gate_suppressions:
    read-only no-op, weekend/holiday rows dropped, non-finite -> None, upsert
    on (rec_date, lane, ticker, source) first-writer-wins, never raises.
    """
    if is_readonly():
        return {"attempted": 0, "saved": 0, "error": "read-only"}
    if not rows or not has_db():
        return {"attempted": 0, "saved": 0, "error": None}
    from stock_analyzer.write_guards import split_non_trading_rows
    rows, _non_trading = split_non_trading_rows(rows, "rec_date")
    _warn_non_trading("save_g32_shadow", _non_trading)
    if not rows:
        return {"attempted": 0, "saved": 0, "error": None,
                "skipped_non_trading": _non_trading}

    _num_cols = ("entry", "stop", "base", "rr", "lane_entry", "lane_stop",
                 "rr_lane", "composite", "rr_min")
    payload: list[dict] = []
    for r in rows:
        tk = str(r.get("ticker", "") or "").strip().upper()
        lane = str(r.get("lane", "") or "").strip()
        src = str(r.get("source", "") or "").strip()
        rd = r.get("rec_date")
        if not tk or not lane or not src or rd is None:
            continue
        item = {
            "rec_date":    rd.isoformat() if hasattr(rd, "isoformat") else str(rd)[:10],
            "lane":        lane,
            "ticker":      tk,
            "source":      src,
            "base_source": r.get("base_source"),
            "rr_state":    r.get("rr_state"),
            "is_mover":    None if r.get("is_mover") is None else bool(r.get("is_mover")),
            "asset_type":  r.get("asset_type"),
        }
        for c in _num_cols:
            try:
                v = float(r.get(c)) if r.get(c) is not None else None
            except (TypeError, ValueError):
                v = None
            item[c] = v if v is not None and math.isfinite(v) else None
        payload.append(item)
    if not payload:
        return {"attempted": 0, "saved": 0, "error": None}
    payload = _sanitize_for_write(payload, "save_g32_shadow")

    def _missing(exc) -> bool:
        try:
            from stock_analyzer.system_health import _is_missing_table
            return bool(_is_missing_table(exc))
        except Exception:
            return False   # can't tell -> treat as a real error, never a skip

    on_conflict = "rec_date,lane,ticker,source"
    try:
        _client().table("g32_shadow").upsert(
            payload, on_conflict=on_conflict, ignore_duplicates=True,
        ).execute()
        return {"attempted": len(payload), "saved": len(payload), "error": None}
    except TypeError:
        try:
            _client().table("g32_shadow").upsert(
                payload, on_conflict=on_conflict,
            ).execute()
            return {"attempted": len(payload), "saved": len(payload),
                    "error": "compat: ignore_duplicates unsupported (last-writer-wins)"}
        except Exception as exc2:
            if _missing(exc2):
                return {"attempted": len(payload), "saved": 0, "error": None,
                        "missing_table": True}
            _record_db_error(f"g32_shadow_upsert_compat: {str(exc2)[:100]}")
            return {"attempted": len(payload), "saved": 0, "error": str(exc2)[:200]}
    except Exception as exc:
        if _missing(exc):
            return {"attempted": len(payload), "saved": 0, "error": None,
                    "missing_table": True}
        _record_db_error(f"g32_shadow_upsert: {str(exc)[:100]}")
        return {"attempted": len(payload), "saved": 0, "error": str(exc)[:200]}


def save_earnings_revision_shadow(rows: list[dict]) -> dict:
    """Persist earnings rating-change shadow rows (UPSERT ONLY, measure-only).

    Same contract as save_g32_shadow: {"attempted", "saved", "error"} plus
    "missing_table": True when the DDL isn't applied yet (a skip, not a
    failure). Read-only no-op, non-trading rows dropped, non-finite -> None,
    upsert on (capture_date, ticker, source) first-writer-wins, never raises.
    """
    if is_readonly():
        return {"attempted": 0, "saved": 0, "error": "read-only"}
    if not rows or not has_db():
        return {"attempted": 0, "saved": 0, "error": None}
    from stock_analyzer.write_guards import split_non_trading_rows
    rows, _non_trading = split_non_trading_rows(rows, "capture_date")
    _warn_non_trading("save_earnings_revision_shadow", _non_trading)
    if not rows:
        return {"attempted": 0, "saved": 0, "error": None,
                "skipped_non_trading": _non_trading}

    _num_cols = ("net_rev", "ups_90", "downs_90", "window_days", "flag_net",
                 "days_until", "weight_pct", "shares", "price", "composite",
                 "beat_rate_pct", "partial_trim_pct", "would_trim_shares")
    _int_cols = {"net_rev", "ups_90", "downs_90", "window_days", "flag_net",
                 "days_until", "would_trim_shares"}
    _bool_cols = ("flagged", "score_available")
    payload: list[dict] = []
    for r in rows:
        tk = str(r.get("ticker", "") or "").strip().upper()
        src = str(r.get("source", "") or "").strip()
        cd = r.get("capture_date")
        ed = r.get("earnings_date")
        if not tk or not src or cd is None or ed is None or not r.get("rev_state"):
            continue
        item = {
            "capture_date":  cd.isoformat() if hasattr(cd, "isoformat") else str(cd)[:10],
            "ticker":        tk,
            "source":        src,
            "earnings_date": ed.isoformat() if hasattr(ed, "isoformat") else str(ed)[:10],
            "rev_state":     r.get("rev_state"),
            "reaction":      r.get("reaction"),
            "ctx_state":     r.get("ctx_state"),
            "rule_version":  r.get("rule_version"),
        }
        for c in _bool_cols:
            item[c] = None if r.get(c) is None else bool(r.get(c))
        for c in _num_cols:
            try:
                v = float(r.get(c)) if r.get(c) is not None else None
            except (TypeError, ValueError):
                v = None
            v = v if v is not None and math.isfinite(v) else None
            item[c] = int(v) if (v is not None and c in _int_cols) else v
        payload.append(item)
    if not payload:
        return {"attempted": 0, "saved": 0, "error": None}
    payload = _sanitize_for_write(payload, "save_earnings_revision_shadow")

    def _missing(exc) -> bool:
        try:
            from stock_analyzer.system_health import _is_missing_table
            return bool(_is_missing_table(exc))
        except Exception:
            return False   # can't tell -> treat as a real error, never a skip

    on_conflict = "capture_date,ticker,source"
    try:
        _client().table("earnings_revision_shadow").upsert(
            payload, on_conflict=on_conflict, ignore_duplicates=True,
        ).execute()
        return {"attempted": len(payload), "saved": len(payload), "error": None}
    except TypeError:
        try:
            _client().table("earnings_revision_shadow").upsert(
                payload, on_conflict=on_conflict,
            ).execute()
            return {"attempted": len(payload), "saved": len(payload),
                    "error": "compat: ignore_duplicates unsupported (last-writer-wins)"}
        except Exception as exc2:
            if _missing(exc2):
                return {"attempted": len(payload), "saved": 0, "error": None,
                        "missing_table": True}
            _record_db_error(f"earnings_revision_shadow_upsert_compat: {str(exc2)[:100]}")
            return {"attempted": len(payload), "saved": 0, "error": str(exc2)[:200]}
    except Exception as exc:
        if _missing(exc):
            return {"attempted": len(payload), "saved": 0, "error": None,
                    "missing_table": True}
        _record_db_error(f"earnings_revision_shadow_upsert: {str(exc)[:100]}")
        return {"attempted": len(payload), "saved": 0, "error": str(exc)[:200]}


# PostgREST's own server-side default row cap on an unpaginated `.select()`
# -- see _RECOMMENDATIONS_PAGE_SIZE's docstring for the full history
# (confirmed live truncation on model_predictions 2026-09-04, on
# recommendations 2026-09-22). This table hasn't grown past the cap yet, but
# the fix is identical and cheap enough to apply ahead of that, not after.
_GATE_SUPPRESSIONS_PAGE_SIZE = 1000


def load_gate_suppressions() -> list[dict] | None:
    """Read every gate_suppressions row (no date filter — the readout module
    filters/matures rows itself). Returns None on ANY failure (no
    credentials, missing table, or a raised query exception) — an offline
    sentinel, never collapsed into "genuinely no suppressions". This
    feature's entire purpose is distinguishing "the ledger has nothing" from
    "we couldn't check the ledger", so this loader has no lenient sibling —
    it IS the `_or_none`-shaped one from day one (see
    load_exit_signals_or_none for the same contract over a different table).

    Paginates in `_GATE_SUPPRESSIONS_PAGE_SIZE`-row pages (`.range()`,
    ordered by `id` for a stable, non-overlapping cursor) rather than one
    unbounded `.select("*")` -- mirrors _load_recommendations_all_pages.
    """
    if not has_db():
        return None
    try:
        return _read_all_pages(
            lambda: _client().table("gate_suppressions").select("*").order("id"),
            _GATE_SUPPRESSIONS_PAGE_SIZE,
            dedupe_key="id",
        )
    except Exception:
        return None


# ── Daily new-position budget allocations (chunk 2, docs/plans/daily-new-position-budget.md) ──
# "A size was pushed to the owner today." Push surfaces (cron emails) WRITE; the
# app only READS. FIRST WRITER WINS -- an allocation is never overwritten.
# Full DDL + verify query: docs/sql/new-position-budget-allocations.sql (the
# OWNER applies it). RLS: FOR ALL TO service_role.
#
# CREATE TABLE IF NOT EXISTS new_position_budget_allocations (
#     budget_date      DATE        NOT NULL,
#     ticker           TEXT        NOT NULL,
#     dollars          NUMERIC     NOT NULL CHECK (dollars > 0 AND dollars < 'Infinity'),
#     shares           NUMERIC,
#     price            NUMERIC,
#     composite_score  NUMERIC,
#     source           TEXT        NOT NULL
#                      CHECK (source IN ('scan:morning', 'scan:watchlist', 'intraday')),
#     basis_dollars    NUMERIC,
#     budget_pct       NUMERIC,
#     created_at       TIMESTAMPTZ DEFAULT NOW(),
#     released_at      TIMESTAMPTZ NULL,   -- BuyWindowSplit 1b: owner "Not buying today"; docs/sql/new-position-budget-allocations-released-at.sql
#     PRIMARY KEY (budget_date, ticker)
# );
# ALTER TABLE new_position_budget_allocations ENABLE ROW LEVEL SECURITY;
# CREATE POLICY "Allow all (service role)" ON public.new_position_budget_allocations
#     FOR ALL TO service_role USING (true) WITH CHECK (true);
_BUDGET_ALLOC_SOURCES = ("scan:morning", "scan:watchlist", "intraday")


def _budget_day_iso(x) -> "str | None":
    """ET calendar day as 'YYYY-MM-DD', or None when it can't be trusted.
    Plain date -> itself. tz-aware datetime -> converted to America/New_York
    first (a UTC 01:00 stamp is the PREVIOUS ET day; sending the raw timestamp
    lets Postgres keep the UTC day and the read misses the row -> {} -> budget
    unlocked, a fail-open). NAIVE datetime -> rejected (its zone is unknown;
    a naive datetime.now() in the UTC container is exactly this). String
    (whitespace stripped) -> a bare YYYY-MM-DD is itself; a longer timestamp
    string is parsed and handled like a datetime (offset -> ET, naive ->
    rejected); anything unparseable -> None."""
    from datetime import date as _date, datetime as _dt
    try:
        if isinstance(x, str):
            xs = x.strip()
            if len(xs) > 10:
                # A timestamp string: parse it and take the datetime branch
                # (offset -> converted to ET; naive -> rejected). Truncating to
                # 10 chars would keep the UTC day (01:00Z is the PREVIOUS ET day).
                if xs[-1] in "Zz":
                    xs = xs[:-1] + "+00:00"   # py < 3.11 compat
                x = _dt.fromisoformat(xs)
        if isinstance(x, _dt):
            if x.tzinfo is None or x.utcoffset() is None:
                return None
            from stock_analyzer.market_time import ET
            return x.astimezone(ET).date().isoformat()
        if isinstance(x, _date):
            return x.isoformat()
        if isinstance(x, str):
            return _date.fromisoformat(x.strip()).isoformat()
    except (ValueError, TypeError, OverflowError):
        return None
    return None


# ClusterWeightUncapped C5b (docs/plans/c5-group-sector-room-spec.md, owner OQ1): the room stamps an
# emailed allocation carries, added by docs/sql/new-position-budget-allocations-room-stamps.sql.
# Until the owner applies it both the writer and the loader retry WITHOUT the columns (the C5-2a
# precedent, `ACCOUNT_CASH_AS_OF_COL`): a row written then, or read then, has no stamp keys, and
# `cap_room.meta_from_row` reads such a row as UNKNOWN (charged worst case), never as "no bucket".
BUDGET_ALLOC_STAMP_COLS = ("sector", "sector_exempt", "group_set", "sizing_version")
_ALLOC_STAMP_REPROBE_S = 900   # private plumbing, not policy: how long a missing-column read skips the wide select
_alloc_stamp_missing_at = None   # time.monotonic() of the last missing-column error, else None


def _alloc_stamp_col_error(e: Exception) -> bool:
    """True when `e` is a missing-column error that NAMES one of the room-stamp columns."""
    t = str(e).lower()
    return _is_missing_column_error(e) and any(c in t for c in BUDGET_ALLOC_STAMP_COLS)


def _alloc_stamp_cols(r: dict) -> dict:
    """The sanitized stamp columns of one allocation row (writer side): sector = a stripped string
    or None, sector_exempt = a real bool or None, group_set = a sorted list of upper-case tickers
    (an empty list stays empty: it means "joins no held group") or None, sizing_version = an int
    or None. A value of the wrong type is None (= not recorded, read as worst case)."""
    sec = r.get("sector")
    sec = sec.strip() or None if isinstance(sec, str) else None
    ex = r.get("sector_exempt")
    ex = ex if isinstance(ex, bool) else None
    gs = r.get("group_set")
    if isinstance(gs, (list, tuple, set, frozenset)):
        gs = sorted({str(x).strip().upper() for x in gs if str(x).strip()})
    else:
        gs = None
    sv = r.get("sizing_version")
    sv = sv if isinstance(sv, int) and not isinstance(sv, bool) else None
    return {"sector": sec, "sector_exempt": ex, "group_set": gs, "sizing_version": sv}


def save_budget_allocations(rows: list[dict]) -> dict:
    """Persist pushed-size allocations to new_position_budget_allocations.

    EVERY return path carries the full key set:
    {"attempted": N, "saved": M, "error": str | None, "dropped_invalid": D,
     "skipped_non_trading": T, "inserted": int | None}.
    "saved" counts rows SENT to an ignore-duplicates upsert (a row that already
    existed is silently kept as-is by the DB, which is the point). "inserted"
    is BEST-EFFORT: PostgREST with ignore-duplicates returns only the rows
    actually inserted, so len(res.data) when that is a list, else None
    (unknown) -- never treat None as 0.

    - is_readonly() -> no-op with error "read-only"; no rows / no DB -> clean no-op.
    - budget_date goes through _budget_day_iso (ET day; naive datetime or
      unparseable string -> row dropped + counted in dropped_invalid).
    - Weekend/holiday budget_date rows are dropped (write_guards), no DB call
      if nothing remains.
    - ticker upper-cased (None/"" -> dropped); dollars must be finite and > 0
      (else dropped, counted in dropped_invalid); an unknown source drops too.
      shares/price/composite/basis/pct are finite floats or NULL.
    - C5b: a row may carry the room stamps (`sector`, `sector_exempt`, `group_set`,
      `sizing_version`; `_alloc_stamp_cols`). They are written only when some row of the batch
      carries one (every row of the batch then gets all four, so the keys stay uniform); if the
      columns don't exist yet (DDL not applied) the upsert is retried ONCE without them and the
      result carries `stamps_dropped` True (a key present only then).
    - UPSERT with on_conflict="budget_date,ticker", ignore_duplicates=True
      (FIRST WRITER WINS). Deliberately NO TypeError fallback to a plain
      upsert: that would flip to last-writer-wins and overwrite a size the
      owner was already shown. An unsupported kwarg surfaces as an error.
    - A missing table surfaces as error (never a silent "saved 0"). Never raises.
    """
    def _ret(attempted=0, saved=0, error=None, dropped=0, nontrading=0, inserted=None):
        return {"attempted": attempted, "saved": saved, "error": error,
                "dropped_invalid": dropped, "skipped_non_trading": nontrading,
                "inserted": inserted}

    if is_readonly():
        return _ret(error="read-only")
    if not rows or not has_db():
        return _ret()

    def _fin(x, positive=False):
        try:
            v = float(x) if x is not None else None
        except (TypeError, ValueError):
            return None
        if v is None or not math.isfinite(v) or (positive and v <= 0):
            return None
        return v

    dropped = 0
    normalized: list[dict] = []
    for r in rows:
        day = _budget_day_iso(r.get("budget_date"))
        if day is None:
            dropped += 1
            continue
        normalized.append({**r, "budget_date": day})
    from stock_analyzer.write_guards import split_non_trading_rows
    normalized, _non_trading = split_non_trading_rows(normalized, "budget_date")
    _warn_non_trading("save_budget_allocations", _non_trading)

    payload: list[dict] = []
    stamped = any(k in r for r in normalized for k in BUDGET_ALLOC_STAMP_COLS)
    for r in normalized:
        tk = str(r.get("ticker") or "").strip().upper()
        src = str(r.get("source") or "").strip()
        dollars = _fin(r.get("dollars"), positive=True)
        if not tk or dollars is None or src not in _BUDGET_ALLOC_SOURCES:
            dropped += 1
            continue
        payload.append({**(_alloc_stamp_cols(r) if stamped else {}),
            "budget_date":     r["budget_date"],
            "ticker":          tk,
            "dollars":         dollars,
            "shares":          _fin(r.get("shares")),
            "price":           _fin(r.get("price")),
            "composite_score": _fin(r.get("composite_score")),
            "source":          src,
            "basis_dollars":   _fin(r.get("basis_dollars")),
            "budget_pct":      _fin(r.get("budget_pct")),
        })
    if not payload:
        return _ret(dropped=dropped, nontrading=_non_trading)
    payload = _sanitize_for_write(payload, "save_budget_allocations")

    def _upsert(rows_):
        return _client().table("new_position_budget_allocations").upsert(
            rows_, on_conflict="budget_date,ticker", ignore_duplicates=True,
        ).execute()

    global _alloc_stamp_missing_at
    stamps_dropped = False
    try:
        try:
            res = _upsert(payload)
        except Exception as exc:
            if not (stamped and _alloc_stamp_col_error(exc)):
                raise
            # DDL not applied: the same first-writer-wins upsert without the stamp columns
            _alloc_stamp_missing_at = time.monotonic()
            print("new_position_budget_allocations: room-stamp columns missing (DDL not applied); "
                  "writing without them -- apply docs/sql/new-position-budget-allocations-room-stamps.sql")
            payload = [{k: v for k, v in p.items() if k not in BUDGET_ALLOC_STAMP_COLS}
                       for p in payload]
            stamps_dropped = True
            res = _upsert(payload)
        data = getattr(res, "data", None)
        out = _ret(len(payload), len(payload), None, dropped, _non_trading,
                   len(data) if isinstance(data, list) else None)
        if stamps_dropped:
            out["stamps_dropped"] = True
        return out
    except Exception as exc:
        _record_db_error(f"budget_allocations_upsert: {str(exc)[:100]}")
        return _ret(len(payload), 0, str(exc)[:200], dropped, _non_trading)


_BUDGET_ALLOC_PAGE_SIZE = 1000


def load_budget_allocations_or_none(day) -> dict | None:
    """Allocations pushed on ET date `day` (date, tz-aware datetime, or ISO
    string -- see _budget_day_iso), shaped
    {TICKER: {"shares": float | None, "dollars": float, "source": str | None,
    "created_at": str | None, "released_at": str | None}}. `daily_budget.allocate()`
    reads shares, dollars and `released_at`; `created_at` (stripped, empty -> None)
    is display-only (the Watchlist's "Emailed at 9:45 AM"). `source` (stripped,
    empty -> None) decides the lane per ticker: since BuyWindowSplit Part 2 C3b-1
    (2026-12-25) `entry_rr_hold.in_lane` counts only `scan:morning` / `intraday` rows as
    Grow Today's, and since C3b-4 (2026-12-26) 🏠 Home's 📋 Watchlist lane reads
    `scan:watchlist` rows as its emailed names (also budget_room's "held by" line). A
    missing or bad `source` or `created_at` NEVER makes the read None. A missing `source`
    adds no name to the 📋 Watchlist lane and `in_lane` reads it as unknown, so the Grow
    Today skip never applies; the row still counts as used budget and still locks that
    name's size.
    Released rows (BuyWindowSplit 1b: the owner tapped "Not buying today") STAY in
    the map with `released_at` set (stripped; blank / missing -> None):
    `daily_budget.allocate` and `budget_room.holders` treat them as consuming
    nothing, so every surface agrees by construction. A NON-blank `released_at`
    that is not a readable timestamp makes the whole read None (we can't tell
    whether that room is free, so the budget is unknown and sizes are withheld).
    Offline-sentinel contract: None
    on ANY failure (no DB, untrustworthy `day` incl. naive datetime, missing table,
    raised query, a result at the page cap -- truncation would undercount the
    used budget, a fail-open -- or a malformed row: missing ticker or
    non-finite / <= 0 dollars, which also warns naming it); {} only when the
    read SUCCEEDED and there are no rows. Never collapse the two: {} means
    "nothing pushed today" and unlocks the whole budget."""
    if not has_db() or day is None:
        return None
    d = _budget_day_iso(day)
    if d is None:
        return None
    try:
        data = _load_budget_allocation_rows(d)
        if data is None or len(data) >= _BUDGET_ALLOC_PAGE_SIZE:
            return None
        out: dict = {}
        for r in data:
            tk = str(r.get("ticker") or "").strip().upper()
            try:
                dollars = float(r.get("dollars"))
            except (TypeError, ValueError):
                dollars = float("nan")
            if not tk or not math.isfinite(dollars) or dollars <= 0:
                import warnings
                warnings.warn(f"load_budget_allocations_or_none: malformed row {r!r} -- treating the day as unreadable")
                return None
            sh = r.get("shares")
            sh = float(sh) if sh is not None else None
            if sh is not None and not math.isfinite(sh):
                return None
            # Display-only fields: stripped string, blank / missing -> None.
            src = str(r.get("source") or "").strip() or None
            ts = str(r.get("created_at") or "").strip() or None
            rel = str(r.get("released_at") or "").strip() or None
            if rel is not None:
                # Decision-bearing (a released row frees room): a stamp we can't
                # read fails the whole read closed rather than guess.
                try:
                    if pd.isna(pd.to_datetime(rel, utc=True)):
                        return None
                except Exception:
                    return None
            out[tk] = {"shares": sh, "dollars": dollars, "source": src,
                       "created_at": ts, "released_at": rel}
            # C5b: the room stamps, only when the columns were selected (a key absent = the DDL
            # isn't applied; present with None = SQL NULL; both read UNKNOWN downstream). A
            # `group_set` that isn't a list (a JSON string is parsed; anything else) reads None.
            if any(k in r for k in BUDGET_ALLOC_STAMP_COLS):
                gs = r.get("group_set")
                if isinstance(gs, str):
                    try:
                        import json as _json
                        gs = _json.loads(gs)
                    except Exception:
                        gs = None
                out[tk] = {**out[tk], **_alloc_stamp_cols({**r, "group_set": gs})}   # (a dict merge, not a DB write)
        return out
    except Exception:
        return None


def _load_budget_allocation_rows(d):
    """`new_position_budget_allocations` rows of ET day `d` (an ISO string), selecting the C5b
    room-stamp columns when they exist. A missing-column error NAMING a stamp column retries the
    legacy select (and skips the wide one for `_ALLOC_STAMP_REPROBE_S`); any other error
    propagates to the caller's own except (None, the offline sentinel)."""
    global _alloc_stamp_missing_at
    legacy = "ticker,shares,dollars,source,created_at,released_at"
    wide = legacy + "," + ",".join(BUDGET_ALLOC_STAMP_COLS)

    def _q(cols):
        return (_client().table("new_position_budget_allocations").select(cols)
                .eq("budget_date", d).order("ticker")
                .limit(_BUDGET_ALLOC_PAGE_SIZE).execute().data)

    t0 = _alloc_stamp_missing_at     # read once: another thread may clear the flag between reads
    if t0 is not None and time.monotonic() - t0 < _ALLOC_STAMP_REPROBE_S:
        return _q(legacy)
    try:
        rows = _q(wide)
    except Exception as e:
        if _alloc_stamp_col_error(e):
            _alloc_stamp_missing_at = time.monotonic()
            print("new_position_budget_allocations: room-stamp columns missing (DDL not applied); "
                  "reading the legacy columns")
            return _q(legacy)
        raise
    _alloc_stamp_missing_at = None
    return rows


def release_budget_allocation(day, ticker, now_et) -> dict:
    """Mark today's emailed size for `ticker` as released by the owner ("Not
    buying today", BuyWindowSplit 1b): sets `released_at` on the existing
    new_position_budget_allocations row, so the room it held frees up.

    Returns {"ok": bool, "updated": int | None, "error": str | None}; never raises.
    - read-only -> ok False, error "read-only", no DB call; no database -> "no database".
    - `now_et` must be tz-aware ("clock has no time zone" otherwise); `day` must be
      the ET day of `now_et` ("only today's sizes can be released") and a trading day
      ("not a trading day"); an empty ticker -> "no ticker".
    - UPDATE only (never an INSERT, so it can't create an ET-tomorrow or fabricated
      allocation), filtered on budget_date + ticker + `released_at IS NULL`. ok True
      with updated 0 is the idempotent case (already released, or no such row);
      `updated` is len(res.data) when that is a list, else None (unknown)."""
    def _ret(ok, updated, error):
        return {"ok": ok, "updated": updated, "error": error}

    try:
        if is_readonly():
            return _ret(False, 0, "read-only")
        if not has_db():
            return _ret(False, None, "no database")
        if getattr(now_et, "tzinfo", None) is None or now_et.utcoffset() is None:
            return _ret(False, None, "clock has no time zone")
        from stock_analyzer.market_time import ET
        from stock_analyzer.data import is_trading_day
        today = now_et.astimezone(ET).date()
        d = _budget_day_iso(day)
        if d is None or d != today.isoformat():
            return _ret(False, None, "only today's sizes can be released")
        if not is_trading_day(today):
            return _ret(False, None, "not a trading day")
        tk = str(ticker or "").strip().upper()
        if not tk:
            return _ret(False, None, "no ticker")
        from datetime import timezone as _tz
        stamp = now_et.astimezone(_tz.utc).isoformat()
        res = (
            _client().table("new_position_budget_allocations")
            .update({"released_at": stamp})
            .eq("budget_date", d).eq("ticker", tk).is_("released_at", "null")
            .execute()
        )
        rows = getattr(res, "data", None)
        return _ret(True, len(rows) if isinstance(rows, list) else None, None)
    except Exception as exc:
        try:
            _record_db_error(f"budget_allocation_release: {str(exc)[:100]}")
        except Exception:
            pass
        return _ret(False, None, f"raised: {exc}"[:160])


# ── Persisted held-stop floors (#26 C3c, docs/plans/held-stop-floor-c3c-spec.md) ──
# One row per (ticker, episode_start): the last FULL-basis auto stop, written by
# the EOD lane only (the app never writes), read by the app and the cron so a
# fallback-frame day can't lower a stop. Full DDL + verify query:
# docs/sql/held-stop-floors.sql (the OWNER applies it). RLS: FOR ALL TO
# service_role. Row keys are exactly `held_stop_floor.rows_to_write`'s output.
_HELD_STOP_FLOORS_PAGE_SIZE = 1000
_HELD_STOP_FLOORS_DATE_COLS = ("episode_start", "as_of", "stop_set_on", "last_buy",
                               "ref_session", "bind_session")
_HELD_STOP_FLOORS_NUM_COLS = ("stop", "first_buy_price", "split_ratio", "avg_cost",
                              "ref_close", "bind_close")
_HELD_STOP_FLOORS_DDL_HINT = "apply docs/sql/held-stop-floors.sql"


def _held_stop_floors_missing_table(exc) -> bool:
    """True when `exc` says the table isn't there (DDL not applied yet)."""
    try:
        from stock_analyzer.system_health import _is_missing_table
        return bool(_is_missing_table(exc))
    except Exception:
        return False   # can't tell -> a real error, never a silent skip


def load_held_stop_floors_or_none(tickers) -> "dict | None":
    """Saved held-stop floors for `tickers`, shaped
    {TICKER: {episode_start (date): row}} -- what `held_stop_floor.apply_floor`
    consumes (`row` keeps every table column; the date columns episode_start /
    as_of / stop_set_on / last_buy / ref_session / bind_session are
    `datetime.date` or None, the numeric columns stop / first_buy_price /
    split_ratio / avg_cost / ref_close / bind_close are float or None).

    Offline-sentinel contract: None on ANY failure (no DB, missing table,
    network / auth error, `tickers=None` (nothing was asked: couldn't check), or
    a row with no usable ticker / episode_start / as_of, which also warns and is
    recorded as a Supabase error); {} when `tickers` is empty (no DB call) or
    when the read SUCCEEDED and nothing is saved for them. Never collapse the
    two: None means "couldn't check" (the floor stays inert and the premarket
    lane may go red), {} means "checked, no floor". Tickers are upper-cased and
    de-duplicated. Two rows for one (ticker, episode_start) can't exist under
    the primary key; defensively the one with the latest as_of wins. Never
    raises."""
    if tickers is None:
        return None
    names = sorted({str(t).strip().upper() for t in tickers
                    if t is not None and str(t).strip()})
    if not names:
        return {}
    if not has_db():
        return None
    try:
        rows = _read_all_pages(
            lambda: (
                _client().table("held_stop_floors").select("*")
                .in_("ticker", names).order("ticker").order("episode_start")
            ),
            _HELD_STOP_FLOORS_PAGE_SIZE,
            dedupe_key=None,
        )
        from datetime import date as _date
        out: dict = {}
        for r in rows:
            tk = str(r.get("ticker") or "").strip().upper() if isinstance(r, dict) else ""
            row = dict(r) if isinstance(r, dict) else {}
            row["ticker"] = tk
            for c in _HELD_STOP_FLOORS_DATE_COLS:
                v = row.get(c)
                if v is None:
                    continue
                try:
                    row[c] = _date.fromisoformat(str(v)[:10])
                except ValueError:
                    row[c] = None
            for c in _HELD_STOP_FLOORS_NUM_COLS:
                v = row.get(c)
                try:
                    f = float(v) if v is not None else None
                except (TypeError, ValueError):
                    f = None
                row[c] = f if f is not None and math.isfinite(f) else None
            if not tk or row.get("episode_start") is None or row.get("as_of") is None:
                import warnings
                warnings.warn(f"load_held_stop_floors_or_none: malformed row {r!r} -- "
                              "treating the saved floors as unreadable")
                _record_db_error(f"held_stop_floors_read: malformed row {str(r)[:80]}")
                return None
            by_start = out.setdefault(tk, {})
            prev = by_start.get(row["episode_start"])
            if prev is None or row["as_of"] >= prev["as_of"]:
                by_start[row["episode_start"]] = row
        return out
    except Exception as exc:
        if not _held_stop_floors_missing_table(exc):
            _record_db_error(f"held_stop_floors_read: {str(exc)[:100]}")
        return None


def save_held_stop_floors(rows) -> "tuple[bool, str]":
    """Upsert `held_stop_floor.rows_to_write` rows into `held_stop_floors`.
    Returns (ok, detail); `detail` is a short human-readable line for the EOD
    log / failure list. The EOD lane is the only caller (the app never writes).

    - is_readonly() -> (False, "read-only ...") with no client call (nothing was
      written); no credentials -> (False, ...); empty / None `rows` -> (True,
      "no rows to write") with no call.
    - Each row gets a fresh tz-aware `written_at` (a merge-duplicates upsert only
      updates the columns it sends, so without it every re-write would keep the
      first insert's timestamp), goes through `_sanitize_for_write`, and its date
      values go out as ISO strings. ONE batched upsert, on_conflict="ticker,episode_start", so a
      same-evening re-run rewrites the same row.
    - A missing table returns (False, detail) with detail containing
      "apply docs/sql/held-stop-floors.sql" (the caller surfaces it red) and is
      NOT recorded as a Supabase API error; any other failure is recorded and
      returned as (False, "held_stop_floors upsert failed: ..."). Never raises.
    """
    if is_readonly():
        return False, "read-only session: held_stop_floors not written"
    if not rows:
        return True, "no rows to write"
    if not has_db():
        return False, "no database credentials: held_stop_floors not written"
    try:
        from datetime import date as _date, datetime as _dt, timezone as _tz
        written_at = _dt.now(_tz.utc).isoformat()
        payload = []
        for r in rows:
            item = dict(r)
            item["written_at"] = written_at
            for c in _HELD_STOP_FLOORS_DATE_COLS:
                v = item.get(c)
                if isinstance(v, _dt):
                    item[c] = v.date().isoformat()
                elif isinstance(v, _date):
                    item[c] = v.isoformat()
            payload.append(item)
        payload = _sanitize_for_write(payload, "save_held_stop_floors")
        _client().table("held_stop_floors").upsert(
            payload, on_conflict="ticker,episode_start",
        ).execute()
        return True, f"wrote {len(payload)} row(s)"
    except Exception as exc:
        if _held_stop_floors_missing_table(exc):
            return False, (f"held_stop_floors table is missing -- "
                           f"{_HELD_STOP_FLOORS_DDL_HINT} ({str(exc)[:100]})")
        _record_db_error(f"held_stop_floors_upsert: {str(exc)[:100]}")
        return False, f"held_stop_floors upsert failed: {str(exc)[:200]}"


# ── Carried held stops (SlidingStop C2, docs/plans/sliding-stop.md section 6) ──
# One row per held ticker (PRIMARY KEY ticker; the EOD lane overwrites it every
# night), written by the EOD lane only, read by the app and the premarket lane.
# Full DDL + verify query: docs/sql/held-stop-carry.sql (the OWNER applies it).
# RLS: FOR ALL TO service_role. Row keys are exactly
# `held_stop_carry.rows_to_write`'s output.
_HELD_STOP_CARRY_PAGE_SIZE = 1000
_HELD_STOP_CARRY_DATE_COLS = ("as_of", "stop_set_on", "ref_session", "bind_session")
_HELD_STOP_CARRY_NUM_COLS = ("stop", "avg_cost", "ref_close", "bind_close")
_HELD_STOP_CARRY_INT_COLS = ("journal_buy_count", "journal_buy_max_id")
_HELD_STOP_CARRY_DDL_HINT = "apply docs/sql/held-stop-carry.sql"


def _held_stop_carry_missing_table(exc) -> bool:
    """True when `exc` says the table isn't there (DDL not applied yet)."""
    try:
        from stock_analyzer.system_health import _is_missing_table
        return bool(_is_missing_table(exc))
    except Exception:
        return False   # can't tell -> a real error, never a silent skip


def load_held_stop_carry_or_none(tickers) -> "dict | None":
    """Saved carried held stops for `tickers`, shaped {TICKER: row} -- what
    `held_stop_carry.apply_carry` consumes per ticker (`row` keeps every table
    column; as_of / stop_set_on / ref_session / bind_session are `datetime.date`
    or None, stop / avg_cost / ref_close / bind_close are float or None,
    journal_buy_count / journal_buy_max_id are int or None).

    Offline-sentinel contract: None on ANY failure (no DB, missing table,
    network / auth error, `tickers=None` (nothing was asked: couldn't check), or
    a row with no usable ticker / as_of, which also warns and is recorded as a
    Supabase error); {} when `tickers` is empty (no DB call) or when the read
    SUCCEEDED and nothing is saved for them. Never collapse the two: None means
    "couldn't check" (the carry stays inert and the premarket lane may go red),
    {} means "checked, no carried stop". Tickers are upper-cased and
    de-duplicated. Two rows for one ticker can't exist under the primary key;
    defensively the one with the latest as_of wins. Never raises."""
    if tickers is None:
        return None
    names = sorted({str(t).strip().upper() for t in tickers
                    if t is not None and str(t).strip()})
    if not names:
        return {}
    if not has_db():
        return None
    try:
        rows = _read_all_pages(
            lambda: (
                _client().table("held_stop_carry").select("*")
                .in_("ticker", names).order("ticker")
            ),
            _HELD_STOP_CARRY_PAGE_SIZE,
            dedupe_key=None,
        )
        from datetime import date as _date
        out: dict = {}
        for r in rows:
            tk = str(r.get("ticker") or "").strip().upper() if isinstance(r, dict) else ""
            row = dict(r) if isinstance(r, dict) else {}
            row["ticker"] = tk
            for c in _HELD_STOP_CARRY_DATE_COLS:
                v = row.get(c)
                if v is None:
                    continue
                try:
                    row[c] = _date.fromisoformat(str(v)[:10])
                except ValueError:
                    row[c] = None
            for c in _HELD_STOP_CARRY_NUM_COLS:
                v = row.get(c)
                try:
                    f = float(v) if v is not None else None
                except (TypeError, ValueError):
                    f = None
                row[c] = f if f is not None and math.isfinite(f) else None
            for c in _HELD_STOP_CARRY_INT_COLS:
                v = row.get(c)
                try:
                    f = float(v) if v is not None else None
                except (TypeError, ValueError):
                    f = None
                row[c] = (int(f) if f is not None and math.isfinite(f) and f == int(f)
                          else None)
            if not tk or row.get("as_of") is None:
                import warnings
                warnings.warn(f"load_held_stop_carry_or_none: malformed row {r!r} -- "
                              "treating the saved carried stops as unreadable")
                _record_db_error(f"held_stop_carry_read: malformed row {str(r)[:80]}")
                return None
            prev = out.get(tk)
            if prev is None or row["as_of"] >= prev["as_of"]:
                out[tk] = row
        return out
    except Exception as exc:
        if not _held_stop_carry_missing_table(exc):
            _record_db_error(f"held_stop_carry_read: {str(exc)[:100]}")
        return None


def load_held_stop_carry_tickers_or_none() -> "set[str] | None":
    """Every ticker with a saved carried stop (upper-cased), for the EOD sweep of
    sold positions only (`held_stop_carry.sweep_tickers`). One unfiltered
    `select("ticker")` (the table holds one row per held name).

    Offline-sentinel contract: None on ANY failure (no DB, missing table, network /
    auth error), which also records a Supabase error except for a missing table
    (like `load_held_stop_carry_or_none`); `set()` when the read SUCCEEDED and
    nothing is saved. Never collapse the two: the sweep deletes nothing on None.
    Never raises."""
    if not has_db():
        return None
    try:
        rows = _read_all_pages(
            lambda: _client().table("held_stop_carry").select("ticker").order("ticker"),
            _HELD_STOP_CARRY_PAGE_SIZE,
            dedupe_key=None,
        )
        return {str(r.get("ticker") or "").strip().upper()
                for r in rows if isinstance(r, dict) and str(r.get("ticker") or "").strip()}
    except Exception as exc:
        if not _held_stop_carry_missing_table(exc):
            _record_db_error(f"held_stop_carry_read: {str(exc)[:100]}")
        return None


def save_held_stop_carry(rows) -> "tuple[bool, str]":
    """Upsert `held_stop_carry.rows_to_write` rows into `held_stop_carry`.
    Returns (ok, detail); `detail` is a short human-readable line for the EOD
    log / failure list. The EOD lane is the only caller (the app never writes).

    - is_readonly() -> (False, "read-only ...") with no client call (nothing was
      written); empty / None `rows` -> (True, "nothing to save") with no call; no
      credentials -> (False, ...).
    - Each row gets a fresh tz-aware `written_at` (a merge-duplicates upsert only
      updates the columns it sends, so without it every re-write would keep the
      first insert's timestamp), goes through `_sanitize_for_write`, and its date
      values go out as ISO strings. ONE batched upsert, on_conflict="ticker", so
      each night overwrites the ticker's row.
    - A missing table returns (False, detail) with detail containing
      "apply docs/sql/held-stop-carry.sql" (the caller surfaces it red) and is
      NOT recorded as a Supabase API error; any other failure is recorded and
      returned as (False, "held_stop_carry upsert failed: ..."). Never raises.
    """
    if is_readonly():
        return False, "read-only session: held_stop_carry not written"
    if not rows:
        return True, "nothing to save"
    if not has_db():
        return False, "no database credentials: held_stop_carry not written"
    try:
        from datetime import date as _date, datetime as _dt, timezone as _tz
        written_at = _dt.now(_tz.utc).isoformat()
        payload = []
        for r in rows:
            item = dict(r)
            item["written_at"] = written_at
            for c in _HELD_STOP_CARRY_DATE_COLS:
                v = item.get(c)
                if isinstance(v, _dt):
                    item[c] = v.date().isoformat()
                elif isinstance(v, _date):
                    item[c] = v.isoformat()
            payload.append(item)
        payload = _sanitize_for_write(payload, "save_held_stop_carry")
        _client().table("held_stop_carry").upsert(
            payload, on_conflict="ticker",
        ).execute()
        return True, f"wrote {len(payload)} row(s)"
    except Exception as exc:
        if _held_stop_carry_missing_table(exc):
            return False, (f"held_stop_carry table is missing -- "
                           f"{_HELD_STOP_CARRY_DDL_HINT} ({str(exc)[:100]})")
        _record_db_error(f"held_stop_carry_upsert: {str(exc)[:100]}")
        return False, f"held_stop_carry upsert failed: {str(exc)[:200]}"


def delete_held_stop_carry(tickers) -> "tuple[bool, str]":
    """Delete the saved carried stops of `tickers` (the EOD sweep of sold
    positions: `held_stop_carry.sweep_tickers`). Returns (ok, detail).

    - is_readonly() -> (False, "read-only ...") with no client call; None / empty
      `tickers` -> (True, "nothing to delete") with no call (callers pass None when
      the held set is unknown: a lingering row is recoverable, a deleted held
      name's carry is not); no credentials -> (False, ...).
    - Tickers are upper-cased and de-duplicated; ONE delete filtered by
      `ticker IN (...)` (never an unfiltered delete).
    - A missing table returns (False, detail) with "apply docs/sql/held-stop-carry.sql"
      and is NOT recorded as an API error; any other failure is recorded and
      returned as (False, "held_stop_carry delete failed: ..."). Never raises.
    """
    if is_readonly():
        return False, "read-only session: held_stop_carry not deleted"
    names = sorted({str(t).strip().upper() for t in (tickers or [])
                    if t is not None and str(t).strip()})
    if not names:
        return True, "nothing to delete"
    if not has_db():
        return False, "no database credentials: held_stop_carry not deleted"
    try:
        _client().table("held_stop_carry").delete().in_("ticker", names).execute()
        return True, f"deleted {len(names)} ticker(s)"
    except Exception as exc:
        if _held_stop_carry_missing_table(exc):
            return False, (f"held_stop_carry table is missing -- "
                           f"{_HELD_STOP_CARRY_DDL_HINT} ({str(exc)[:100]})")
        _record_db_error(f"held_stop_carry_delete: {str(exc)[:100]}")
        return False, f"held_stop_carry delete failed: {str(exc)[:200]}"


def load_gate_holds_on_day_or_none(day, gate_ids) -> dict | None:
    """{TICKER: gate_id} for the `gate_suppressions` rows recorded on ET date
    `day` for any of `gate_ids`, by an app or cron source -- the email's
    "(deferred yesterday — ...)" note (shared-entry-check D5, display only). One
    day's rows only (cheap), never the whole table.

    None on ANY failure (no DB, untrustworthy `day` -- see _budget_day_iso,
    missing table, raised query, a result at the page cap); {} only when the
    read SUCCEEDED and nothing matched. Never collapse the two: a caller that
    can't read this must say nothing, never claim "not held". A ticker with
    several matching rows keeps the first in gate_id order (deterministic)."""
    if not has_db() or day is None:
        return None
    d = _budget_day_iso(day)
    if d is None:
        return None
    try:
        ids = {str(g) for g in (gate_ids or [])}
        data = (
            _client().table("gate_suppressions")
            .select("ticker,gate_id,source")
            .eq("rec_date", d).in_("gate_id", sorted(ids))
            .order("gate_id").order("ticker")
            .limit(_GATE_SUPPRESSIONS_PAGE_SIZE).execute().data
        )
        if data is None or len(data) >= _GATE_SUPPRESSIONS_PAGE_SIZE:
            return None
        out: dict = {}
        for r in data:
            tk = str(r.get("ticker") or "").strip().upper()
            gid = str(r.get("gate_id") or "")
            if (tk and gid in ids and r.get("source") in ("cron", "app")
                    and tk not in out):
                out[tk] = gid
        return out
    except Exception:
        return None


# PostgREST's own server-side default row cap on an unpaginated `.select()`.
# Both load_recommendations() and load_recommendations_or_none() page in
# chunks of this size via `.range()` rather than relying on a single call,
# which silently truncates past this ceiling -- the same failure mode
# `_MODEL_PREDICTIONS_PAGE_SIZE` already guards against on model_predictions
# (confirmed live 2026-09-04 there; recommendations confirmed live at 1473
# rows on 2026-09-22, also past the cap). Because the query orders
# surfaced_at DESCENDING, an unpaginated truncation silently drops the
# OLDEST rows, not the newest.
_RECOMMENDATIONS_PAGE_SIZE = 1000


def _load_recommendations_all_pages(start_date=None, end_date=None) -> list[dict]:
    """Shared paginated query for load_recommendations()/
    load_recommendations_or_none() -- builds the same
    .select().gte().lte().order() chain both functions used before pagination,
    then pages through every row via `.range()` (mirrors
    load_model_predictions's loop) instead of a single unbounded `.execute()`.
    Raises on failure -- callers keep their own distinct except-branch
    contracts (empty DataFrame vs None).

    Orders by (surfaced_at desc, id desc) -- 2026-10-02 review finding (H1):
    `surfaced_at` defaults to now() server-side (see its column default
    above), so every row written by one save_recommendations() batch call
    shares an identical timestamp, and `.range()` re-executes the query per
    page with no guaranteed stable tie order across those separate
    executions -- the same non-unique-sort-key class already fixed for
    daily_snapshots/analyst_coverage/rec_events (commit 0f583fe). `id` is
    the table's own auto-generated primary key (see _REC_COLS above), always
    unique, so it's a genuine total order alongside surfaced_at -- this
    changes tie-breaking only among rows sharing the exact same surfaced_at,
    never reorders rows with distinct timestamps."""
    def _build():
        # Rebuilt fresh on every page (`_read_all_pages` calls this each time)
        # rather than reusing one builder across `.range()` calls -- makes
        # correctness independent of whether the client library treats
        # `.range()` as replacing or accumulating bounds on a shared builder.
        q = _client().table("recommendations").select("*")
        if start_date is not None:
            sd = start_date.isoformat() if hasattr(start_date, "isoformat") else str(start_date)[:10]
            q = q.gte("rec_date", sd)
        if end_date is not None:
            ed = end_date.isoformat() if hasattr(end_date, "isoformat") else str(end_date)[:10]
            q = q.lte("rec_date", ed)
        return q.order("surfaced_at", desc=True).order("id", desc=True)

    return _read_all_pages(_build, _RECOMMENDATIONS_PAGE_SIZE, dedupe_key="id")


def _backfill_lane_call_cols(df) -> None:
    """`lane_call` / `email_call` read None on a table that doesn't have the columns yet (NULL = a
    legacy row: graded as a call, read as seen), exactly the `asset_type` precedent below."""
    for c in ("lane_call", "email_call"):
        if c not in df.columns:
            df[c] = None


def load_recommendations(start_date=None, end_date=None) -> pd.DataFrame:
    """
    Read recommendation history. No date filter applied when start_date/
    end_date are both None (full history) -- callers wanting a bounded
    window must pass explicit dates. Returns a DataFrame ordered by
    surfaced_at descending. Degrades to an EMPTY DataFrame both when no recs
    exist and when the query itself fails -- the two are indistinguishable
    here by design (existing consumers all treat "empty" as a harmless
    "nothing to show" state). A consumer that must NOT conflate "zero recs"
    with "load failed" needs load_recommendations_or_none() instead.
    """
    empty = pd.DataFrame(columns=_REC_COLS)
    if not has_db():
        return empty
    try:
        rows = _load_recommendations_all_pages(start_date, end_date)
        if not rows:
            return empty
        df = pd.DataFrame(rows)
        _backfill_lane_call_cols(df)
        return df
    except Exception:
        return empty


def load_recommendations_or_none(start_date=None, end_date=None) -> pd.DataFrame | None:
    """
    Same query as load_recommendations(), but distinguishes a genuine
    zero-row result (returns an empty DataFrame) from a failed load --
    missing credentials or a raised exception during the query (returns
    None). load_recommendations() itself cannot make this distinction (its
    except branch returns the same empty DataFrame either way), which is
    fine for its existing consumers but unsafe for a consumer where "load
    failed" must never be treated as "zero recommendations exist" (e.g.
    Self Track Record's classify_buys, which would otherwise silently
    misclassify every app-aligned BUY as self-initiated on a transient
    Supabase hiccup -- the offline-sentinel-collapse bug class).
    """
    empty = pd.DataFrame(columns=_REC_COLS)
    if not has_db():
        return None
    try:
        rows = _load_recommendations_all_pages(start_date, end_date)
        if not rows:
            return empty
        df = pd.DataFrame(rows)
        # asset_type backfills to "stock" (never "etf") — same NULL-means-
        # legacy contract as every other Phase 1 loader (F-279 §11). A
        # genuine read FAILURE is handled by the except branch below and
        # still returns None, never confused with this backfill.
        from stock_analyzer import asset_type as _at
        if "asset_type" not in df.columns:
            df["asset_type"] = None
        df["asset_type"] = df["asset_type"].apply(_at.normalize)
        _backfill_lane_call_cols(df)
        return df
    except Exception:
        return None


# Nullable exit_signals columns eligible for coalesce-on-write (see
# save_exit_signals_batch). Not a policy threshold — just the set of
# optional columns this table happens to have.
_EXIT_SIGNAL_NULLABLE_COLS = (
    "price_at_signal", "dd_from_peak_pct", "pnl_pct", "below_ma_count", "rel_strength",
    "composite_score",
)


def save_exit_signals_batch(signals: list[dict]) -> bool:
    """Persist exit signals emitted by the Daily Brief for Behavioral Fingerprint
    exit-side analysis.

    Idempotent: upserts on (ticker, signal_date, signal_type) — repeated same-day
    Brief builds are no-ops.  Never raises — a capture failure must never break
    the Brief itself.

    Returns True iff the upsert itself actually executed; False for readonly
    mode, no signals, no db, or a raised exception during the upsert (the
    pre-read merge below is best-effort and does NOT affect this return value
    — its own failure only means the batch upserts as-is, not that the write
    failed). Mirrors save_model_predictions_batch's contract: the cron
    caller used to log "captured" unconditionally right after calling this,
    which claimed success even when the upsert below silently failed via
    warnings.warn() — the same log-collapses-failure-into-success shape as
    the model_predictions maturation bug fixed the same week.

    Each dict in `signals` must have at minimum: ticker, signal_date, signal_type.
    All other columns (composite_score, price_at_signal, dd_from_peak_pct,
    pnl_pct, below_ma_count, rel_strength) are nullable and may be omitted.

    Coalesce-on-write: a same-day rebuild that (for whatever reason) re-derives
    a row with a NULL in one of the nullable columns must never clobber a
    non-null value a prior build already captured for that same (ticker,
    signal_date, signal_type) key — the upsert's "last write wins" default
    would otherwise silently blank a previously-captured value.  Before the
    upsert, read any existing rows matching this batch's keys and fill any
    incoming NULL from the existing non-null value (last-NON-NULL wins: a
    genuine new non-null value still overwrites). The pre-read is best-effort
    — if it fails (DB offline, etc.) the batch is upserted as-is rather than
    dropping the write entirely; losing a write is worse than the rare
    possible clobber in that one failure case.
    """
    if is_readonly():
        return False
    if not signals:
        return False
    if not has_db():
        return False
    # Weekend/holiday-dated exit signals describe no session (2026-10-14).
    # All-dropped returns False, the same "nothing executed" as an empty
    # batch above. The cron, the only caller that reads the return, checks
    # is_trading_day itself before calling (its ALERT_FORCE=1 path can run on
    # a closed day), so a correct drop never reads there as a failed write.
    from stock_analyzer.write_guards import split_non_trading_rows
    signals, _non_trading = split_non_trading_rows(signals, "signal_date")
    _warn_non_trading("save_exit_signals_batch", _non_trading)
    if not signals:
        return False

    # Sanitize BEFORE the pre-read coalesce merge below, not after (Opus
    # review, 2026-10-02 confirmation pass on review C1's own fix): the
    # merge's "don't clobber a prior non-null value" check is `s.get(col) is
    # None`, and a raw NaN is not None, so sanitizing afterward let a NaN
    # skip the merge entirely and then get coerced straight to NULL —
    # silently overwriting a same-day non-null value a PRIOR build already
    # saved. Sanitizing first means a NaN already reads as None by the time
    # the merge runs, so it correctly qualifies for "fill from the existing
    # row" like any other missing value. Side benefit: `_json_safe` returns
    # new dicts, so the merge loop below no longer mutates the caller's own
    # `signals` list in place.
    _safe_signals = [_json_safe(s) for s in signals]

    try:
        tickers = sorted({str(s["ticker"]) for s in _safe_signals if s.get("ticker")})
        dates   = sorted({str(s["signal_date"]) for s in _safe_signals if s.get("signal_date")})
        types   = sorted({str(s["signal_type"]) for s in _safe_signals if s.get("signal_type")})
        if tickers and dates and types:
            cols = "ticker,signal_date,signal_type," + ",".join(_EXIT_SIGNAL_NULLABLE_COLS)
            # Paged (B3 C1, TrPage f/u): an unpaged select is silently capped at
            # PostgREST's row limit. A page failure lands in the except below.
            def _build_existing():
                return (
                    _client().table("exit_signals").select(cols)
                    .in_("ticker", tickers)
                    .in_("signal_date", dates)
                    .in_("signal_type", types)
                    .order("ticker").order("signal_date").order("signal_type")
                )

            existing_rows = _read_all_pages(
                _build_existing, _EXIT_SIGNALS_PAGE_SIZE,
                dedupe_key=("ticker", "signal_date", "signal_type"),
            )
            existing_by_key = {
                (r.get("ticker"), str(r.get("signal_date")), r.get("signal_type")): r
                for r in existing_rows
            }
            for s in _safe_signals:
                key = (s.get("ticker"), str(s.get("signal_date")), s.get("signal_type"))
                existing = existing_by_key.get(key)
                if not existing:
                    continue
                for col in _EXIT_SIGNAL_NULLABLE_COLS:
                    if s.get(col) is None and existing.get(col) is not None:
                        s[col] = existing[col]
    except Exception as e:
        import warnings
        warnings.warn(f"save_exit_signals_batch: pre-read merge skipped ({e}); upserting batch as-is")

    try:
        _client().table("exit_signals").upsert(
            _safe_signals,
            on_conflict="ticker,signal_date,signal_type",
        ).execute()
        return True
    except Exception as e:
        import warnings
        warnings.warn(f"save_exit_signals_batch: {e}")
        return False


# PostgREST's own server-side default row cap on an unpaginated `.select()`
# -- see _RECOMMENDATIONS_PAGE_SIZE's docstring for the full history. This
# table hasn't grown past the cap yet, but the fix is identical and cheap
# enough to apply ahead of that, not after.
_EXIT_SIGNALS_PAGE_SIZE = 1000


def _load_exit_signals_all_pages(days_back: int) -> list:
    """Shared paginated query for load_exit_signals()/
    load_exit_signals_or_none() -- builds the same .select().gte() chain
    both functions used before pagination, then pages through every row via
    `.range()` (mirrors _load_recommendations_all_pages) instead of a single
    unbounded `.execute()`. Raises on failure -- callers keep their own
    distinct except-branch contracts (empty DataFrame vs None)."""
    from datetime import timedelta
    from stock_analyzer.market_time import today_et
    cutoff = (today_et() - timedelta(days=days_back)).isoformat()
    return _read_all_pages(
        lambda: (
            _client().table("exit_signals").select("*")
            .gte("signal_date", cutoff)
            .order("id")
        ),
        _EXIT_SIGNALS_PAGE_SIZE,
        dedupe_key="id",
    )


def load_exit_signals(days_back: int = 365) -> pd.DataFrame:
    """Read persisted exit signals going back days_back calendar days.

    Returns a DataFrame (column names match the exit_signals table, snake_case)
    on success, or an empty DataFrame on any exception.
    Uses the same date-filter pattern as load_recommendations().

    Paginates in `_EXIT_SIGNALS_PAGE_SIZE`-row pages (`.range()`) rather than
    one unbounded `.execute()` -- see _RECOMMENDATIONS_PAGE_SIZE's docstring.
    """
    if not has_db():
        return pd.DataFrame()
    try:
        rows = _load_exit_signals_all_pages(days_back)
        return pd.DataFrame(rows) if rows else pd.DataFrame()
    except Exception:
        return pd.DataFrame()


def load_exit_signals_or_none(days_back: int = 365) -> pd.DataFrame | None:
    """
    Same query as load_exit_signals(), but distinguishes a genuine zero-row
    result (returns an empty DataFrame) from a failed load -- missing
    credentials or a raised exception during the query (returns None).
    load_exit_signals() itself cannot make this distinction (its except
    branch returns the same empty DataFrame either way), which is fine for
    its existing consumers (app.py, cron_runner.py, debrief_advisor.py) but
    unsafe for a consumer where "load failed" must never be treated as "zero
    exit signals exist" (Self Track Record's classify_sells, which would
    otherwise silently misclassify every engine-called SELL as self-initiated
    on a transient Supabase hiccup -- the offline-sentinel-collapse bug
    class). Does NOT touch load_exit_signals() or any of its callers.
    """
    if not has_db():
        return None
    try:
        rows = _load_exit_signals_all_pages(days_back)
        return pd.DataFrame(rows) if rows else pd.DataFrame()
    except Exception:
        return None


def save_analyst_target_snapshots_batch(snapshots: list[dict]) -> bool:
    """Persist a daily analyst-consensus-target snapshot per held ticker.

    Idempotent: upserts on (ticker, snapshot_date) — repeated same-day cron
    runs are no-ops. Never raises — a capture failure must never break the
    premarket cron. Log-only (Phase 1): no alert reads this table yet.

    Each dict in `snapshots` must have at minimum: ticker, snapshot_date.
    target_mean/num_analysts/info_source are nullable and may be omitted.

    Returns True iff the upsert itself actually executed; False for readonly
    mode, no snapshots, no db, or a raised exception — same contract as
    save_exit_signals_batch/save_model_predictions_batch, so the cron caller
    can distinguish a real capture from a write that silently failed via
    warnings.warn() (previously logged as "captured" either way).
    """
    if is_readonly():
        return False
    if not snapshots:
        return False
    if not has_db():
        return False
    try:
        # Writer-boundary sanitize (Low-D): NaN/±inf -> NULL (warned by key),
        # numpy numbers -> native; see _sanitize_for_write.
        _client().table("analyst_target_snapshots").upsert(
            _sanitize_for_write(snapshots, "save_analyst_target_snapshots_batch"),
            on_conflict="ticker,snapshot_date",
        ).execute()
        return True
    except Exception as e:
        import warnings
        warnings.warn(f"save_analyst_target_snapshots_batch: {e}")
        return False


# PostgREST's own server-side default row cap on an unpaginated `.select()`
# -- see _RECOMMENDATIONS_PAGE_SIZE's docstring for the full history. This
# table hasn't grown past the cap yet, but the fix is identical and cheap
# enough to apply ahead of that, not after.
_ANALYST_TARGET_SNAPSHOTS_PAGE_SIZE = 1000


def load_analyst_target_snapshots(days_back: int = 365) -> pd.DataFrame:
    """Read persisted analyst target snapshots going back days_back calendar days.

    Returns a DataFrame (column names match the analyst_target_snapshots
    table, snake_case) on success, or an empty DataFrame on any exception.

    Paginates in `_ANALYST_TARGET_SNAPSHOTS_PAGE_SIZE`-row pages (`.range()`,
    ordered by `id` for a stable cursor) rather than one unbounded
    `.execute()` -- see _RECOMMENDATIONS_PAGE_SIZE's docstring.
    """
    try:
        from datetime import timedelta
        from stock_analyzer.market_time import today_et
        cutoff = (today_et() - timedelta(days=days_back)).isoformat()
        all_rows = _read_all_pages(
            lambda: (
                _client().table("analyst_target_snapshots").select("*")
                .gte("snapshot_date", cutoff)
                .order("id")
            ),
            _ANALYST_TARGET_SNAPSHOTS_PAGE_SIZE,
            dedupe_key="id",
        )
        return pd.DataFrame(all_rows) if all_rows else pd.DataFrame()
    except Exception:
        return pd.DataFrame()


def save_score_history_batch(rows: list[dict]) -> bool:
    """Persist a daily composite/pillar snapshot per held ticker (roadmap B1,
    docs/plans/score-history-capture.md §1a) — capture-only, nothing reads
    this table yet.

    Idempotent: upserts on (ticker, score_date) — repeated same-day cron runs
    are no-ops. Never raises — a capture failure must never break the
    premarket cron.

    Modeled on save_analyst_target_snapshots_batch, NOT save_exit_signals_batch
    -- deliberately NO coalesce-on-write pre-read. In exit_signals a NULL means
    "this build didn't derive it" and is worth resurrecting from a prior run;
    here a NULL means "not measurable this run" (val_available/bq_available
    was False), which IS the information the whole table exists to preserve.
    Coalescing would let a later honest NULL be silently overwritten by an
    earlier run's fabricated-neutral-free reading, poisoning the exact signal
    §4.1/§4.2 of the plan doc were written to protect. Last write wins, NULLs
    included.

    Returns True iff the upsert itself actually executed; False for readonly
    mode, no rows, no db, or a raised exception during the upsert.
    """
    if is_readonly():
        return False
    if not rows:
        return False
    if not has_db():
        return False
    try:
        # Writer-boundary sanitize (audit 2026-10-11 Low-D): NaN/±inf -> NULL
        # (warned by key), numpy numbers -> native; see _sanitize_for_write.
        _client().table("score_history").upsert(
            _sanitize_for_write(rows, "save_score_history_batch"),
            on_conflict="ticker,score_date",
        ).execute()
        return True
    except Exception as e:
        import warnings
        warnings.warn(f"save_score_history_batch: {e}")
        return False


def load_score_history(days_back: int = 365, limit: int = 5000) -> pd.DataFrame:
    """Read persisted score history going back days_back calendar days.

    Returns a DataFrame (column names match the score_history table,
    snake_case) on success, or an empty DataFrame on any exception. `limit`
    is passed explicitly and set well above any realistic row count — this
    project has hit the default-limit=100 silent-truncation class twice
    already (db.load_analyst_coverage, db.load_model_predictions).
    """
    if not has_db():
        return pd.DataFrame()
    try:
        from datetime import timedelta
        from stock_analyzer.market_time import today_et
        cutoff = (today_et() - timedelta(days=days_back)).isoformat()
        rows = (
            _client()
            .table("score_history")
            .select("*")
            .gte("score_date", cutoff)
            .limit(limit)
            .execute()
            .data
        )
        return pd.DataFrame(rows) if rows else pd.DataFrame()
    except Exception:
        return pd.DataFrame()


# ── Judgment-layer opinions (Phase 0, log-only — see docs/plans/judgment-layer.md) ──
# Ships inert until the DDL below is applied — degrades silently, same convention
# as analyst_target_snapshots. RLS: FOR ALL TO service_role.
#
# CREATE TABLE IF NOT EXISTS judgment_opinions (
#     id           BIGINT PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
#     source       TEXT NOT NULL,
#     dimension    TEXT NOT NULL,
#     ticker       TEXT NOT NULL,   -- '_PORTFOLIO' sentinel for portfolio-wide opinions
#     signal_date  DATE NOT NULL,
#     signal       NUMERIC NOT NULL,
#     label        TEXT,
#     confidence   NUMERIC NOT NULL,
#     as_of        TIMESTAMPTZ NOT NULL,
#     is_live      BOOLEAN NOT NULL DEFAULT TRUE,
#     evidence     TEXT,
#     advisory     BOOLEAN NOT NULL DEFAULT FALSE,
#     created_at   TIMESTAMPTZ DEFAULT NOW(),
#     CONSTRAINT judgment_opinions_unique UNIQUE (source, dimension, ticker, signal_date)
# );
#
# ALTER TABLE judgment_opinions ENABLE ROW LEVEL SECURITY;
# CREATE POLICY "service_role_all_judgment_opinions" ON judgment_opinions
#     FOR ALL TO service_role USING (true) WITH CHECK (true);
def save_judgment_opinions_batch(opinions: list[dict]) -> None:
    """Persist Phase-0 judgment-layer opinions (log-only; nothing reads this yet).

    Idempotent: upserts on (source, dimension, ticker, signal_date) — repeated
    same-day Home renders are no-ops. Never raises — a capture failure must
    never break Home. Each dict must be shaped by
    stock_analyzer.judgment_opinion.build_opinion(); this function only adds
    signal_date (derived from as_of) and the ticker sentinel for portfolio-wide
    opinions before writing.
    """
    if is_readonly():
        return
    if not opinions:
        return
    if not has_db():
        return
    try:
        rows = []
        for _op in opinions:
            _row = dict(_op)
            _row["ticker"] = _row.get("ticker") or "_PORTFOLIO"
            _row["signal_date"] = str(_row["as_of"])[:10]
            rows.append(_row)
        _client().table("judgment_opinions").upsert(
            rows,
            on_conflict="source,dimension,ticker,signal_date",
        ).execute()
    except Exception as e:
        import warnings
        warnings.warn(f"save_judgment_opinions_batch: {e}")


# PostgREST's own server-side default row cap on an unpaginated `.select()`
# -- see _RECOMMENDATIONS_PAGE_SIZE's docstring for the full history. This
# table hasn't grown past the cap yet, but the fix is identical and cheap
# enough to apply ahead of that, not after.
_JUDGMENT_OPINIONS_PAGE_SIZE = 1000


def load_judgment_opinions(days_back: int = 365) -> pd.DataFrame:
    """Read persisted judgment-layer opinions going back days_back calendar days.

    Returns a DataFrame (column names match the judgment_opinions table,
    snake_case) on success, or an empty DataFrame on any exception. Nothing
    consumes this yet (Phase 0) — it exists so Phase 2's grading harness has
    history to read once it's built.

    Paginates in `_JUDGMENT_OPINIONS_PAGE_SIZE`-row pages (`.range()`,
    ordered by `id` for a stable cursor) rather than one unbounded
    `.execute()` -- see _RECOMMENDATIONS_PAGE_SIZE's docstring.
    """
    try:
        from datetime import timedelta
        from stock_analyzer.market_time import today_et
        cutoff = (today_et() - timedelta(days=days_back)).isoformat()
        all_rows = _read_all_pages(
            lambda: (
                _client().table("judgment_opinions").select("*")
                .gte("signal_date", cutoff)
                .order("id")
            ),
            _JUDGMENT_OPINIONS_PAGE_SIZE,
            dedupe_key="id",
        )
        return pd.DataFrame(all_rows) if all_rows else pd.DataFrame()
    except Exception:
        return pd.DataFrame()


# ── Judgment-layer grades (Phase 2, see docs/plans/judgment-layer.md) ───────────
# Ships inert until the DDL below is applied — degrades silently, same convention
# as judgment_opinions/analyst_target_snapshots. RLS: FOR ALL TO service_role.
#
# CREATE TABLE IF NOT EXISTS judgment_grades (
#     id             BIGINT PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
#     source         TEXT NOT NULL,
#     dimension      TEXT NOT NULL,
#     ticker         TEXT NOT NULL,   -- '_PORTFOLIO' sentinel, matches judgment_opinions
#     signal_date    DATE NOT NULL,
#     horizon_days   INT NOT NULL,
#     opinion_signal NUMERIC NOT NULL,
#     realized_pct   NUMERIC,         -- ticker alpha vs SPY, or portfolio alpha vs SPY
#     correct        BOOLEAN,         -- sign(realized_pct) == sign(opinion_signal); NULL if realized_pct is NULL
#     graded_at      TIMESTAMPTZ NOT NULL,
#     created_at     TIMESTAMPTZ DEFAULT NOW(),
#     CONSTRAINT judgment_grades_unique UNIQUE (source, dimension, ticker, signal_date)
# );
#
# ALTER TABLE judgment_grades ENABLE ROW LEVEL SECURITY;
# CREATE POLICY "service_role_all_judgment_grades" ON judgment_grades
#     FOR ALL TO service_role USING (true) WITH CHECK (true);
def save_judgment_grades_batch(grades: list[dict]) -> None:
    """Persist Phase-2 judgment-layer grades (one row per graded opinion).

    Idempotent: upserts on (source, dimension, ticker, signal_date) — matches
    judgment_opinions' natural key, one grade per opinion. Never raises — a
    capture failure must never break the Judge page. Each dict must be shaped
    by stock_analyzer.judgment_grading's grade_ticker_opinion()/
    grade_portfolio_opinion() output.
    """
    if is_readonly():
        return
    if not grades:
        return
    if not has_db():
        return
    try:
        _client().table("judgment_grades").upsert(
            grades,
            on_conflict="source,dimension,ticker,signal_date",
        ).execute()
    except Exception as e:
        import warnings
        warnings.warn(f"save_judgment_grades_batch: {e}")


# PostgREST's own server-side default row cap on an unpaginated `.select()`
# -- see _RECOMMENDATIONS_PAGE_SIZE's docstring for the full history. This
# table hasn't grown past the cap yet, but the fix is identical and cheap
# enough to apply ahead of that, not after.
_JUDGMENT_GRADES_PAGE_SIZE = 1000


def load_judgment_grades(days_back: int = 365) -> pd.DataFrame:
    """Read persisted judgment-layer grades going back days_back calendar days.

    Returns a DataFrame (column names match the judgment_grades table,
    snake_case) on success, or an empty DataFrame on any exception. Consumed by
    the Judge page's track-record display and (eventually) Phase 3's
    evidence-based weighting.

    Paginates in `_JUDGMENT_GRADES_PAGE_SIZE`-row pages (`.range()`, ordered
    by `id` for a stable cursor) rather than one unbounded `.execute()` --
    see _RECOMMENDATIONS_PAGE_SIZE's docstring.
    """
    try:
        from datetime import timedelta
        from stock_analyzer.market_time import today_et
        cutoff = (today_et() - timedelta(days=days_back)).isoformat()
        all_rows = _read_all_pages(
            lambda: (
                _client().table("judgment_grades").select("*")
                .gte("signal_date", cutoff)
                .order("id")
            ),
            _JUDGMENT_GRADES_PAGE_SIZE,
            dedupe_key="id",
        )
        return pd.DataFrame(all_rows) if all_rows else pd.DataFrame()
    except Exception:
        return pd.DataFrame()


# ── State of the Portfolio standing thesis (Summary page — see
# docs/plans/state-of-portfolio-standing-thesis.md) ──────────────────────────
# Ships inert until the DDL below is applied — degrades silently, same
# convention as judgment_opinions/analyst_target_snapshots. RLS: FOR ALL TO
# service_role. One row per ISO week; a second write in the same ISO week
# overwrites (idempotent) rather than duplicating.
#
# CREATE TABLE IF NOT EXISTS portfolio_thesis (
#     id             BIGINT PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
#     thesis_date    DATE NOT NULL,
#     iso_year       INT NOT NULL,
#     iso_week       INT NOT NULL,
#     schema_version INT NOT NULL,
#     claims         JSONB NOT NULL,
#     prose          TEXT NOT NULL,
#     created_at     TIMESTAMPTZ DEFAULT NOW(),
#     CONSTRAINT portfolio_thesis_unique UNIQUE (iso_year, iso_week)
# );
#
# ALTER TABLE portfolio_thesis ENABLE ROW LEVEL SECURITY;
# CREATE POLICY "service_role_all_portfolio_thesis" ON portfolio_thesis
#     FOR ALL TO service_role USING (true) WITH CHECK (true);
def save_portfolio_thesis(record: dict) -> bool:
    """Upsert one standing-thesis row, keyed by (iso_year, iso_week).

    Idempotent: a second write in the same ISO week overwrites rather than
    duplicating — the once-per-ISO-week write guard on the Summary page is a
    coarse app-side check; this UNIQUE(iso_year, iso_week) upsert is the real
    backstop. Never raises — a capture failure must never break the Summary
    page. `record` must be shaped by
    stock_analyzer.portfolio_thesis.compose_thesis()'s output
    ({"v", "thesis_date", "iso_year", "iso_week", "claims", "prose"}).
    """
    if is_readonly():
        return False
    if not record:
        return False
    if not has_db():
        return False
    try:
        import json
        row = {
            "thesis_date":    record["thesis_date"],
            "iso_year":       int(record["iso_year"]),
            "iso_week":       int(record["iso_week"]),
            "schema_version": int(record.get("v", 1)),
            "claims":         json.dumps(record.get("claims", {})),
            "prose":          record.get("prose", ""),
        }
        _client().table("portfolio_thesis").upsert(
            row, on_conflict="iso_year,iso_week",
        ).execute()
        return True
    except Exception as e:
        import warnings
        warnings.warn(f"save_portfolio_thesis: {e}")
        return False


def load_portfolio_thesis(lookback_days: int) -> list[dict]:
    """Read persisted standing-thesis rows within `lookback_days` calendar
    days, most-recent-first.

    Returns [] on any DB failure or table-not-yet-created (this table needs
    the DDL above applied manually) — same "ships inert until DDL" contract
    as judgment_opinions/analyst_target_snapshots, so a pre-DDL session never
    crashes the Summary page.
    """
    if not has_db():
        return []
    try:
        from datetime import timedelta

        from stock_analyzer.market_time import today_et
        cutoff = (today_et() - timedelta(days=lookback_days)).isoformat()
        rows = (
            _client()
            .table("portfolio_thesis")
            .select("*")
            .gte("thesis_date", cutoff)
            .order("thesis_date", desc=True)
            .execute()
            .data
        )
        return rows or []
    except Exception:
        return []


def load_portfolio_thesis_or_none(lookback_days: int) -> "list[dict] | None":
    """
    Same query as load_portfolio_thesis(), but distinguishes a genuine
    zero-row result (returns an empty list) from a failed load -- missing
    credentials or a raised exception during the query (returns None).
    load_portfolio_thesis() itself cannot make this distinction (its except
    branch returns the same empty list either way, by the same "ships inert
    until DDL" contract as judgment_opinions/analyst_target_snapshots),
    which is fine for its existing consumer (Summary's standing-thesis card,
    which degrades gracefully either way) but unsafe for a consumer where
    "load failed" must never be treated as "no thesis written this week" --
    e.g. the F-232 weekly "already written this week" guard, which would
    otherwise silently permit a duplicate weekly thesis on a transient
    Supabase hiccup -- the offline-sentinel-collapse bug class.
    """
    if not has_db():
        return None
    try:
        from datetime import timedelta

        from stock_analyzer.market_time import today_et
        cutoff = (today_et() - timedelta(days=lookback_days)).isoformat()
        rows = (
            _client()
            .table("portfolio_thesis")
            .select("*")
            .gte("thesis_date", cutoff)
            .order("thesis_date", desc=True)
            .execute()
            .data
        )
        return rows or []
    except Exception:
        return None


# ── Price cross-check history (ticker × date) ────────────────────────────────
# System cache → NOT _READONLY-gated (mirrors sector_cache / sentiment_llm_cache).
# A viewer-only session still benefits from a warm cross-check history rather
# than silently losing that day's row (2026-07-29 audit Medium finding — this
# was gated with no documented rationale, unlike every sibling recomputable
# cache in this file).

# ESDP O4 F10 (docs/sql/price-xcheck-history-prev-closes.sql): the two sources' prior closes and the
# measurement time. A DB without the DDL strips them and retries; each once-per-process record below
# is one log line in the day's 🩺 health (never repeated).
_XCHECK_NEW_COLS = ("primary_pc", "other_pc", "measured_at")
_xcheck_newcols_recorded = False
_xcheck_insert_only_compat_recorded = False


def _xcheck_stamp_iso(v):
    """`measured_at` as an ISO str for the JSON payload: an aware datetime -> isoformat; a naive
    datetime -> None; a str only when it parses as an aware datetime (kept as given); else None.
    Never raises."""
    from datetime import datetime
    try:
        if isinstance(v, datetime):
            return v.isoformat() if v.tzinfo is not None and v.tzinfo.utcoffset(v) is not None else None
        if isinstance(v, str):
            d = datetime.fromisoformat(v.strip())
            return v if d.tzinfo is not None and d.tzinfo.utcoffset(d) is not None else None
    except (ValueError, TypeError, OverflowError):
        return None
    return None


def save_price_xcheck_history_batch(rows: list[dict], insert_only: bool = False) -> None:
    """Persist today's price cross-check result per held ticker.

    Idempotent: upserts on (ticker, check_date) — repeated writes same day
    are no-ops in effect (overwrite with the same day's latest value).
    `insert_only` (ESDP O4 Q2a, see `xcheck_history_write.write_mode`) writes a row only when the
    day has none (`ignore_duplicates=True`: an evening reading never replaces the in-session one).
    Rows may carry `primary_pc`, `other_pc` and `measured_at` (coerced to an aware ISO str, else
    None); an error naming one of those columns (DDL not applied) strips them and retries once, in
    the same mode. A TypeError from the builder call `.upsert(..., ignore_duplicates=True)` (an old
    client) writes nothing and never falls back to a plain upsert. Never raises.
    """
    global _xcheck_newcols_recorded
    if not rows:
        return
    if not has_db():
        return
    payload = []
    for r in rows:
        r = dict(r)
        if "measured_at" in r:
            r["measured_at"] = _xcheck_stamp_iso(r["measured_at"])
        payload.append(r)

    def _attempt(batch) -> None:
        global _xcheck_insert_only_compat_recorded
        tbl = _client().table("price_xcheck_history")
        if insert_only:
            try:
                q = tbl.upsert(batch, on_conflict="ticker,check_date", ignore_duplicates=True)
            except TypeError as exc:
                if not _xcheck_insert_only_compat_recorded:
                    _xcheck_insert_only_compat_recorded = True
                    _record_db_error(f"price_xcheck_history_insert_only_compat: {exc}"[:200])
                return
        else:
            q = tbl.upsert(batch, on_conflict="ticker,check_date")
        q.execute()

    try:
        try:
            _attempt(payload)
        except Exception as exc:
            if not (_is_missing_column_error(exc)
                    and any(c in str(exc).lower() for c in _XCHECK_NEW_COLS)):
                raise
            if not _xcheck_newcols_recorded:
                _xcheck_newcols_recorded = True
                _record_db_error("price_xcheck_history_newcols")
            _attempt([{k: v for k, v in r.items() if k not in _XCHECK_NEW_COLS} for r in payload])
    except Exception:
        pass


def load_price_xcheck_history(ticker: str, before_date: str, days_back: int = 21) -> dict | None:
    """Return the most recent row for `ticker` strictly before `before_date`,
    within the last `days_back` calendar days, or None if no such row exists
    (table absent, DB offline, or genuinely no prior history yet). Never raises.
    """
    if not ticker or not has_db():
        return None
    try:
        from datetime import date, timedelta
        cutoff = (date.fromisoformat(before_date) - timedelta(days=days_back)).isoformat()
        rows = (
            _client()
            .table("price_xcheck_history")
            .select("*")
            .eq("ticker", ticker)
            .lt("check_date", before_date)
            .gte("check_date", cutoff)
            .order("check_date", desc=True)
            .limit(1)
            .execute()
            .data
        )
        return rows[0] if rows else None
    except Exception:
        return None


def save_stop_dispute_closes(rows: list[dict]) -> dict:
    """Insert-if-absent prior-close straddle records (DisputeGraceRepeats, owner A' 2026-12-30).

    Returns {"attempted": N, "saved": M, "error": str | None}; error is None ONLY when the upsert
    ran without raising, and saved is len(payload) then (never len(response data): an ignored
    duplicate returns no rows and still counts as saved).

    Hard rules:
    - is_readonly() -> {"error": "read-only"}: the viewer never writes a decision input, so a
      viewer visit cannot enable the owner's day-2 sale.
    - no DB -> {"error": "no database"}, never a clean None (a failed write is not "recorded").
    - UPSERT only (on_conflict="ticker,close_session,writer", ignore_duplicates=True: first writer
      wins). NO plain .insert(). The TypeError compat retry without ignore_duplicates is allowed
      (as in save_gate_suppressions) and is reported as "compat: ...", which still counts as saved.
    - writer is always 'app'. Rows missing ticker / close_session / seen_session are dropped, as are
      rows dated on a non-trading day; a dropped row is simply not written (so not recorded).
    - No delete or update function exists for this table.
    - Never raises; a failure is recorded for System Trust and returned as the error string.
    """
    if is_readonly():
        return {"attempted": 0, "saved": 0, "error": "read-only"}
    if not has_db():
        return {"attempted": 0, "saved": 0, "error": "no database"}
    if not rows:
        return {"attempted": 0, "saved": 0, "error": None}

    def _pos(x):
        """float if finite and strictly positive (a bool is not a price), else None."""
        try:
            if isinstance(x, bool) or x is None:
                return None
            v = float(x)
        except (TypeError, ValueError):
            return None
        return v if math.isfinite(v) and v > 0 else None

    def _iso(d):
        if d is None:
            return None
        return d.isoformat() if hasattr(d, "isoformat") else (str(d)[:10] or None)

    def _lab(x):
        s = str(x).strip()[:40] if x is not None else ""
        return s or None

    try:
        from stock_analyzer.write_guards import split_non_trading_rows
        clean: list[dict] = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            tk = str(r.get("ticker") or "").strip().upper()
            cs, ss = _iso(r.get("close_session")), _iso(r.get("seen_session"))
            if not tk or not cs or not ss:
                continue
            clean.append({
                "ticker": tk, "close_session": cs, "seen_session": ss,
                "kind": "prior_close", "writer": "app",
                "stop": _pos(r.get("stop")), "primary_close": _pos(r.get("primary_close")),
                "history_close": _pos(r.get("history_close")),
                "primary_label": _lab(r.get("primary_label")),
                "validator_label": _lab(r.get("validator_label")),
                # The full aware stamp (S2b passes an ISO str): the same coercion as the cross-check
                # history (_xcheck_stamp_iso); _iso would cut it to a date, read as midnight UTC.
                "measured_at": _xcheck_stamp_iso(r.get("measured_at")),
            })
        clean, _n1 = split_non_trading_rows(clean, "close_session")
        clean, _n2 = split_non_trading_rows(clean, "seen_session")
        _warn_non_trading("save_stop_dispute_closes", _n1 + _n2)
        if not clean:
            return {"attempted": 0, "saved": 0, "error": None}
        payload = _sanitize_for_write(clean, "save_stop_dispute_closes")
    except Exception as exc:
        _record_db_error(f"stop_dispute_closes_prepare: {str(exc)[:100]}")
        return {"attempted": 0, "saved": 0, "error": str(exc)[:200]}

    try:
        _client().table("stop_dispute_closes").upsert(
            payload, on_conflict="ticker,close_session,writer", ignore_duplicates=True,
        ).execute()
        return {"attempted": len(payload), "saved": len(payload), "error": None}
    except TypeError:
        # ignore_duplicates unsupported: retry as a plain upsert. A later straddle of the same close
        # then rewrites the audit columns; the row's existence, all the decision reads, is unchanged.
        try:
            _client().table("stop_dispute_closes").upsert(
                payload, on_conflict="ticker,close_session,writer",
            ).execute()
            return {"attempted": len(payload), "saved": len(payload),
                    "error": "compat: ignore_duplicates unsupported (last-writer-wins)"}
        except Exception as exc2:
            _record_db_error(f"stop_dispute_closes_upsert_compat: {str(exc2)[:100]}")
            return {"attempted": len(payload), "saved": 0, "error": str(exc2)[:200]}
    except Exception as exc:
        _record_db_error(f"stop_dispute_closes_upsert: {str(exc)[:100]}")
        return {"attempted": len(payload), "saved": 0, "error": str(exc)[:200]}


def load_stop_dispute_prior_or_none(tickers, close_session: str, seen_session: str) -> "frozenset | None":
    """The ONE shared day-2 reader: upper-cased tickers holding a prior_close row for
    (close_session, seen_session) written by a counted writer (`STOP_DISPUTE_DAY2_WRITERS`).

    frozenset() when none (or no tickers); None when the read could not run (no DB, missing table,
    any error). Never raises. Allowed for the read-only viewer."""
    try:
        tks = [str(t).strip().upper() for t in (tickers or ()) if isinstance(t, str) and t.strip()]
        if not tks:
            return frozenset()
        if not has_db():
            return None
        from stock_analyzer.constants import STOP_DISPUTE_DAY2_WRITERS
        data = (
            _client()
            .table("stop_dispute_closes")
            .select("ticker")
            .in_("ticker", tks)
            .eq("close_session", close_session)
            .eq("seen_session", seen_session)
            .eq("kind", "prior_close")
            .in_("writer", list(STOP_DISPUTE_DAY2_WRITERS))
            .execute()
            .data
        )
        return frozenset(str(r["ticker"]).strip().upper() for r in (data or [])
                         if isinstance(r, dict) and isinstance(r.get("ticker"), str))
    except Exception:
        return None


# ── Predictive Modeling Shadow Layer — model_predictions ledger (Phase 1, ──
# F-234, MEASUREMENT-ONLY). Ships inert until the DDL below is applied —
# degrades silently, same "ships inert" convention as
# judgment_opinions/analyst_target_snapshots/portfolio_thesis. RLS: FOR ALL
# TO service_role. See docs/architecture.md §6.31 for the full DDL and
# docs/plans/predictive-modeling-shadow-layer.md for the design. Writers are
# the cron (`cron_runner.py`) and the one-off backfill script
# (`scripts/backfill_vol_predictions.py`) ONLY — there is no interactive
# user-write path for this table, so the `is_readonly()` guards below are
# precautionary defense-in-depth (consistent with every other writer in this
# file), not load-bearing for this particular table.
_MODEL_PREDICTIONS_COLS = [
    "id", "model_name", "model_version", "scope", "ticker", "made_at",
    "horizon_days", "target_metric", "predicted_value", "predicted_low",
    "predicted_high", "baseline_value", "regime_at_make", "features_snapshot",
    "realized_value", "scored_at", "abs_error", "baseline_abs_error",
    "source", "created_at",
]

# PostgREST's own server-side default row cap on an unpaginated `.select()`.
# `load_model_predictions` pages in chunks of this size via `.range()` rather
# than relying on a single call, which silently truncates past this ceiling.
_MODEL_PREDICTIONS_PAGE_SIZE = 1000


def save_model_predictions_batch(rows: list[dict]) -> bool:
    """Upsert new prediction rows into `model_predictions`. Idempotent on
    (model_name, model_version, scope, ticker, made_at) — a rerun of the
    backfill script, or the daily cron re-firing, never duplicates. Never
    raises: a pre-DDL "relation does not exist" error is caught identically
    to any other failure — logged and reported via the return value, never
    surfaced as an exception to the caller."""
    if is_readonly():
        return False
    if not rows:
        return False
    if not has_db():
        return False
    try:
        _client().table("model_predictions").upsert(
            rows, on_conflict="model_name,model_version,scope,ticker,made_at",
        ).execute()
        return True
    except Exception as e:
        import warnings
        warnings.warn(f"save_model_predictions_batch: {e}")
        return False


def load_model_predictions(model_name: str | None = None, days_back: int = 400) -> "pd.DataFrame | None":
    """Read `model_predictions` rows with `made_at` within the trailing
    `days_back` calendar days, optionally filtered to one `model_name`.

    Returns `None` (the offline sentinel) on ANY failure — no credentials,
    the table not yet existing (pre-DDL), or a raised query exception — kept
    distinct from a genuinely empty DataFrame (the query succeeded, zero
    rows exist yet). The 🔬 Model Lab page's own offline-state banner
    depends on this distinction: `None` renders "producer offline" (mockup
    state 3), an empty-but-real DataFrame renders "warming up" (mockup
    state 2) via `prediction_scoring.score_predictions()`'s own n=0 read.

    Paginates in `_MODEL_PREDICTIONS_PAGE_SIZE`-row pages (`.range()`, ordered
    by `id` for a stable, non-overlapping cursor) rather than one unbounded
    `.select("*")` — PostgREST silently caps an unpaginated select at its
    server-side default row limit (1000), and this table's 5-year-per-ticker
    backfill plus daily live accrual passed that ceiling within a month of
    shipping (confirmed live 2026-09-04: 1524 rows for one `model_name`
    within the 400-day window, while the page reported only ~1000 of them —
    silently WRONG skill/matured-count numbers on the one page whose entire
    purpose is honest measurement, not a crash to notice)."""
    if not has_db():
        return None
    try:
        from datetime import timedelta

        from stock_analyzer.market_time import today_et
        cutoff = (today_et() - timedelta(days=days_back)).isoformat()
        def _build():
            q = _client().table("model_predictions").select("*").gte("made_at", cutoff)
            if model_name:
                q = q.eq("model_name", model_name)
            return q.order("id")

        all_rows = _read_all_pages(_build, _MODEL_PREDICTIONS_PAGE_SIZE, dedupe_key="id")
        return pd.DataFrame(all_rows) if all_rows else pd.DataFrame(columns=_MODEL_PREDICTIONS_COLS)
    except Exception:
        return None


def load_unmatured_model_predictions(model_name: str | None = None) -> "pd.DataFrame | None":
    """Read every `model_predictions` row not yet matured (`realized_value
    IS NULL`), optionally filtered to one `model_name` — the maturation
    cron's own input query. Unbounded by date (the table is small by
    construction: one row per held ticker + the portfolio aggregate, per
    day) — the caller decides which of the returned rows are actually due
    for maturation (trading-day-aware; see `cron_runner._trading_days_elapsed`).

    Returns `None` on ANY failure (offline sentinel), matching
    `load_model_predictions` — a transient failure here must never be
    silently treated as "nothing pending"."""
    if not has_db():
        return None
    try:
        # Paged (B3 C1, TrPage f/u): PostgREST silently caps an unpaginated select
        # at its server-side row limit; see _RECOMMENDATIONS_PAGE_SIZE's docstring.
        # Ordered by the primary key so the page boundaries are deterministic.
        def _build():
            q = _client().table("model_predictions").select("*").is_("realized_value", "null")
            if model_name:
                q = q.eq("model_name", model_name)
            return q.order("id")

        rows = _read_all_pages(_build, _MODEL_PREDICTIONS_PAGE_SIZE, dedupe_key="id")
        return pd.DataFrame(rows) if rows else pd.DataFrame(columns=_MODEL_PREDICTIONS_COLS)
    except Exception:
        return None


def has_backfilled_predictions(model_name: str, model_version: str,
                               ticker: str) -> "bool | None":
    """True if `ticker` already has at least one `source='backfill'` row for
    this (model_name, model_version) at ticker scope.

    Exists so the `maintenance` cron lane can skip tickers whose historical
    backfill is already done. Without it the lane would re-fetch the full
    PREDICTION_BACKFILL_PERIOD (5y) of price history for every held ticker on
    every run and re-upsert near-identical rows — correct, thanks to the
    unique-constraint upsert, but pointlessly expensive against the provider
    quota.

    Returns `None` on ANY failure (offline sentinel — no credentials, pre-DDL
    table, or a raised query exception), kept distinct from a genuine `False`
    ("checked, and this ticker has no backfill rows"). The caller is expected
    to treat `None` as "unknown → do the work anyway": the backfill is
    idempotent, so a redundant run costs API calls, whereas wrongly skipping
    leaves a permanent hole in the ledger."""
    if not has_db():
        return None
    try:
        rows = (
            _client().table("model_predictions")
            .select("id")
            .eq("model_name", model_name)
            .eq("model_version", model_version)
            .eq("scope", "ticker")
            .eq("ticker", ticker)
            .eq("source", "backfill")
            .limit(1)
            .execute()
            .data
        )
        return bool(rows)
    except Exception:
        return None


def mature_model_predictions_batch(updates: list[dict]) -> bool:
    """Write maturation results for already-existing `model_predictions`
    rows, keyed by `id`. Each dict must have at minimum `id` and
    `realized_value`; `scored_at`/`abs_error`/`baseline_abs_error` are
    written when present in the dict, left untouched otherwise. Never
    raises — a capture failure here must never break the cron's other
    steps; the caller (`cron_runner`) also wraps its own call in
    try/except for defense in depth."""
    if is_readonly():
        return False
    if not updates:
        return False
    if not has_db():
        return False
    try:
        for u in updates:
            row_id = u.get("id")
            if row_id is None:
                continue
            patch = {k: v for k, v in u.items() if k != "id"}
            if not patch:
                continue
            _client().table("model_predictions").update(patch).eq("id", row_id).execute()
        return True
    except Exception as e:
        import warnings
        warnings.warn(f"mature_model_predictions_batch: {e}")
        return False


def withdraw_unmatured_model_prediction(row_id: int) -> bool:
    """Delete ONE `model_predictions` row by id, but ONLY while it is still
    unmatured (`realized_value IS NULL`). Used to withdraw a Phase 2
    (earnings-move) prediction whose frozen earnings `event_date` was
    rescheduled (leakage guard, design doc §Phase 2 — a reschedule must
    invalidate the row, never silently re-key it) — never to remove a
    matured/scored row. The `realized_value IS NULL` filter makes the
    delete race-safe against the maturation cron: if maturation happened to
    land first, this no-ops (0 rows) instead of erasing a scored outcome.

    Readonly-guarded, has_db-guarded, never raises; returns True on a
    successful delete call (including a 0-row no-op), False on failure."""
    if is_readonly() or not has_db() or row_id is None:
        return False
    try:
        _client().table("model_predictions").delete() \
            .eq("id", row_id).is_("realized_value", "null").execute()
        return True
    except Exception as e:
        import warnings
        warnings.warn(f"withdraw_unmatured_model_prediction: {e}")
        return False


# ── Cron heartbeat (System Proprioception Phase 1 — pipeline liveness) ─────────
# One row per cron lane, upserted at the END of every lane invocation by
# cron_runner.main(). OBSERVABILITY ONLY — nothing reads this for a decision,
# gate, recommendation, or composite; it exists so the owner-only 🩺 System
# Trust page can prove each Railway cron lane is actually firing (the whole
# motivation for the GitHub Actions → Railway migration was execution
# certainty). One-time DDL (apply once via the Supabase dashboard, same
# convention as model_predictions / daily_regime — see docs/architecture.md):
#
#   create table if not exists cron_heartbeat (
#     lane        text primary key,
#     last_run_at timestamptz not null,
#     status      text not null default 'ok',   -- 'ok' | 'failed'
#     detail      text,
#     updated_at  timestamptz not null default now()
#   );
#   alter table cron_heartbeat enable row level security;
#   create policy "cron_heartbeat service_role all" on cron_heartbeat
#     for all to service_role using (true) with check (true);

def save_cron_heartbeat(lane: str, status: str = "ok",
                        detail: str | None = None, ran_at: str | None = None) -> bool:
    """Upsert one heartbeat row for a cron `lane` (one row per lane, last run
    wins). `ran_at` is an ISO-8601 string — cron_runner passes its own ET-aware
    `now_et.isoformat()`; when omitted, an ET-aware timestamp is used (never a
    naive `utcnow()`). Never raises: a pre-DDL "relation does not exist" is
    caught like any other failure and reported via the return value, because a
    heartbeat write must never break the lane's real work. Read-only viewers
    no-op (only the headless cron writes heartbeats; the app only reads them)."""
    if is_readonly():
        return False
    if not has_db() or not lane:
        return False
    try:
        if ran_at is None:
            import pytz as _pytz
            from datetime import datetime as _dt
            ran_at = _dt.now(_pytz.timezone("America/New_York")).isoformat()
        row = {
            "lane":        str(lane),
            "last_run_at": ran_at,
            "status":      str(status or "ok"),
            "detail":      (str(detail)[:200] if detail else None),
        }
        _client().table("cron_heartbeat").upsert(row, on_conflict="lane").execute()
        return True
    except Exception:
        return False


def load_cron_heartbeats() -> "list[dict] | None":
    """Return every cron-lane heartbeat row, or `None` (the offline sentinel)
    on ANY failure — no credentials, the table not yet created (pre-DDL), or a
    raised query error. `None` = "heartbeat store unavailable" (the 🩺 System
    Trust page shows liveness as unverifiable), kept distinct from `[]` (table
    exists, no lane has written yet)."""
    if not has_db():
        return None
    try:
        rows = _client().table("cron_heartbeat").select("*").execute().data
        return rows or []
    except Exception:
        return None


def _clean_watchlist_tickers(tickers: list[str]) -> list[str]:
    """Strip, upper-case, drop blanks, dedupe preserving order."""
    cleaned: list[str] = []
    seen: set[str] = set()
    for t in tickers:
        u = t.strip().upper()
        if u and u not in seen:
            cleaned.append(u)
            seen.add(u)
    return cleaned


def add_to_watchlist(tickers: list[str]) -> bool:
    """Upsert ONLY the named tickers into the watchlist; never touches another row.

    WLWipe: a failed startup read degrades the session watchlist to `[]`. The old
    full-replace save (upsert + sweep of every row not in the list) fed from that
    list would delete every row and its `added_at`. Writes are therefore
    intent-only: add upserts just the tickers named here, and
    `remove_from_watchlist` deletes just the tickers named there. Neither ever
    sweeps. An empty / all-blank list is a no-op that makes no DB call.
    """
    if is_readonly(): return False  # read-only viewer: no-op
    cleaned = _clean_watchlist_tickers(tickers)
    if not cleaned:
        return False
    if not has_db():
        return False
    try:
        _client().table("watchlist").upsert(
            [{"ticker": t} for t in cleaned], on_conflict="ticker"
        ).execute()
        return True
    except Exception as e:
        _record_db_error(str(e)[:120])
        st.error("⛔ Failed to save watchlist — see Data Health tab for details.")
        return False


def remove_from_watchlist(tickers: list[str]) -> bool:
    """Delete ONLY the named tickers from the watchlist; never touches another row.

    WLWipe: see `add_to_watchlist`. An empty / all-blank list returns False with
    no DB call, so this can never issue an unfiltered delete.
    """
    if is_readonly(): return False  # read-only viewer: no-op
    cleaned = _clean_watchlist_tickers(tickers)
    if not cleaned:
        return False
    if not has_db():
        return False
    try:
        _client().table("watchlist").delete().in_("ticker", cleaned).execute()
        return True
    except Exception as e:
        _record_db_error(str(e)[:120])
        st.error("⛔ Failed to remove from watchlist — see Data Health tab for details.")
        return False


# ── Manual stops ──────────────────────────────────────────────────────────────
# User-set stop overrides recorded when the Brief's "raise stop" recommendation
# is actioned. build_portfolio_df merges these on top of the ATR-derived stop
# so all downstream consumers (Brief, Analysis, Scorecard, risk advisor) see
# the user's chosen value rather than the computed default. Without this,
# the same recommendation re-fires every render because the system has no
# record the user acted on it.

def load_manual_stops() -> dict:
    """Lenient wrapper over `load_manual_stops_or_none`: `{}` on ANY failure.

    WARNING: `{}` here means BOTH "no manual stops" and "could not read them" —
    a failed read silently drops every working stop. Decision paths (Brief,
    Signals, the pre-market protective cron) must use the strict
    `load_manual_stops_or_none` and surface a banner / lane failure on None.
    """
    r = load_manual_stops_or_none()
    return {} if r is None else r


def _manual_stop_iso_date(v):
    """A `datetime.date` from the ISO text of a date column (or a date), else None.
    Never raises: a malformed value must not fail the whole manual-stops load."""
    try:
        from datetime import date as _date, datetime as _dt
        if isinstance(v, _dt):
            return v.date()
        if isinstance(v, _date):
            return v
        if isinstance(v, str) and v.strip():
            return _date.fromisoformat(v.strip()[:10])
    except (TypeError, ValueError):
        pass
    return None


def _manual_stop_audit_price(v):
    """The audit price as a positive finite float, else None (never raises)."""
    try:
        x = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return x if x == x and 0 < x < float("inf") else None


def load_manual_stops_or_none() -> "dict | None":
    """Return {ticker: {"stop_price", "set_at", "note", "source_action",
    "split_adjusted_through", "split_adjusted_from"}}, or `None` (the offline sentinel)
    when the table could not be read.

    `split_adjusted_through` (a `date`) / `split_adjusted_from` (a float) are the R5 C9c
    audit columns: None when absent (the select is `*`, so this works before the DDL),
    null or malformed. A bad value there never fails the load.

    `{}` means the table was read and holds no (valid) manual stops. `None`
    means the read failed (exception) OR there is no DB at all (`has_db()`
    False) — same convention as `load_trades_or_none` / `load_holdings_or_none`.
    Never raises.
    """
    if not has_db():
        return None
    try:
        rows = (
            _client().table("manual_stops")
            .select("*")
            .execute().data
        )
        out: dict = {}
        for r in (rows or []):
            t = str(r.get("ticker", "")).upper().strip()
            try:
                sp = float(r.get("stop_price") or 0)
            except (TypeError, ValueError):
                continue
            if not t or sp <= 0:
                continue
            out[t] = {
                "stop_price":    sp,
                "set_at":        r.get("set_at"),
                "note":          r.get("note") or "",
                "source_action": r.get("source_action") or "",
                "split_adjusted_through": _manual_stop_iso_date(r.get("split_adjusted_through")),
                "split_adjusted_from":    _manual_stop_audit_price(r.get("split_adjusted_from")),
            }
        return out
    except Exception:
        return None


def save_manual_stop(ticker: str, stop_price: float,
                     note: str | None = None,
                     source_action: str | None = None) -> bool:
    """Upsert a manual stop for the ticker. Returns True on success.

    A stop the owner saves is in its own day's share prices, so the R5 C9c audit
    columns (`split_adjusted_through` / `split_adjusted_from`) are set to null: no stale
    "was $X" and no earlier adjustment date carried over. If the upsert fails ONLY
    because PostgREST says those columns don't exist (the DDL not run; `_is_missing_column_error`
    and the error names `split_adjusted_*`), it is retried once without them.
    """
    if is_readonly(): return False  # read-only viewer: no-op
    t = str(ticker or "").upper().strip()
    try:
        sp = float(stop_price)
    except (TypeError, ValueError):
        return False
    if not t or sp <= 0 or not has_db():
        return False
    try:
        from datetime import datetime, timezone
        record = {
            "ticker":        t,
            "stop_price":    sp,
            "set_at":        datetime.now(timezone.utc).isoformat(),
            "note":          (note or "").strip() or None,
            "source_action": (source_action or "").strip() or None,
            "split_adjusted_through": None,
            "split_adjusted_from":    None,
        }
        try:
            _client().table("manual_stops").upsert(record, on_conflict="ticker").execute()
        except Exception as _col_err:
            if not (_is_missing_column_error(_col_err)
                    and "split_adjusted" in str(_col_err)):
                raise
            # PostgREST says the new columns are unknown (a missing-column error that names
            # them; an error that merely echoes the payload does not match): save without
            # them (the old shape)
            record.pop("split_adjusted_through", None)
            record.pop("split_adjusted_from", None)
            _client().table("manual_stops").upsert(record, on_conflict="ticker").execute()
        return True
    except Exception as e:
        from stock_analyzer import api_health as _ah
        _record_db_error(str(e)[:120])
        st.error(f"⛔ Failed to save manual stop for {t} — see Data Health tab for details.")
        return False


def adjust_manual_stop_for_split(ticker: str, expected_price: float, new_price: float,
                                 adjusted_through) -> "bool | None":
    """Compare-and-set the stop of one ticker to its split-adjusted price (R5 C9c,
    ManualStopSplit; `manual_stop_split.write_values` builds the arguments).

    Updates `stop_price` / `split_adjusted_through` (the ET ex-date, a date) /
    `split_adjusted_from` (= `expected_price`, the audit) only where the row's
    `stop_price` is still `expected_price`; `set_at`, `note` and `source_action` are left
    alone. True = a row was updated; False = no row matched (the stop changed or was
    cleared since it was read); None = the write failed, no DB, bad arguments or the
    read-only viewer. Never raises and never shows an error: the caller says what
    happened.
    """
    if is_readonly(): return None  # read-only viewer: no-op
    t = str(ticker or "").upper().strip()
    try:
        exp = float(expected_price)
        new = float(new_price)
        thr = _manual_stop_iso_date(adjusted_through)
    except (TypeError, ValueError, OverflowError):
        return None
    if (not t or thr is None or not has_db()
            or not (exp == exp and 0 < exp < float("inf"))
            or not (new == new and 0 < new < float("inf"))):
        return None
    try:
        res = (
            _client().table("manual_stops")
            .update({"stop_price": new,
                     "split_adjusted_through": thr.isoformat(),
                     "split_adjusted_from": exp})
            .eq("ticker", t)
            .eq("stop_price", exp)
            .execute()
        )
        return bool(res.data)
    except Exception as e:
        _record_db_error(str(e)[:120])
        return None


def clear_manual_stop(ticker: str) -> bool:
    """Remove the manual stop override for the ticker (revert to ATR)."""
    if is_readonly(): return False  # read-only viewer: no-op
    t = str(ticker or "").upper().strip()
    if not t or not has_db():
        return False
    try:
        _client().table("manual_stops").delete().eq("ticker", t).execute()
        return True
    except Exception as e:
        from stock_analyzer import api_health as _ah
        _record_db_error(str(e)[:120])
        st.error(f"⛔ Failed to clear manual stop for {t} — see Data Health tab for details.")
        return False


def load_fundamentals_cache(ticker: str) -> dict | None:
    """Return the last-known-good fundamentals for a ticker, or None.

    Shape: {"financials": {...}, "fetched_at": "<iso>"}. Returns None when the
    DB is offline, the table doesn't exist yet, or there's no row — so the
    feature degrades to current behaviour (live-only) until the table is
    created. Never raises: a cache miss must not break the data path.
    """
    t = str(ticker or "").upper().strip()
    if not t or not has_db():
        return None
    try:
        rows = (
            _client().table("fundamentals_cache")
            .select("financials,fetched_at")
            .eq("ticker", t).limit(1).execute().data
        )
        if not rows:
            return None
        row = rows[0]
        fin = row.get("financials")
        if not isinstance(fin, dict) or not fin:
            return None
        return {"financials": fin, "fetched_at": row.get("fetched_at")}
    except Exception:
        return None


def load_fundamentals_cache_or_none(ticker: str) -> dict | None:
    """Three-state read of the fundamentals cache, for the write-through guard
    (R6 C4). Same table and columns as `load_fundamentals_cache`, which the fallback
    path keeps using.

    None = the read FAILED (exception); {} = no row, a malformed row (financials not
    a non-empty dict), or no DB (the save is a no-op then anyway); dict =
    {"financials": {...}, "fetched_at": "<iso>"}. Never raises."""
    t = str(ticker or "").upper().strip()
    if not t or not has_db():
        return {}
    try:
        rows = (
            _client().table("fundamentals_cache")
            .select("financials,fetched_at")
            .eq("ticker", t).limit(1).execute().data
        )
        if not rows:
            return {}
        row = rows[0]
        fin = row.get("financials")
        if not isinstance(fin, dict) or not fin:
            return {}
        return {"financials": fin, "fetched_at": row.get("fetched_at")}
    except Exception:
        return None


def save_fundamentals_cache(ticker: str, financials: dict) -> bool:
    """Upsert the last-known-good fundamentals for a ticker (write-through on a
    successful live fetch). Best-effort: a failure (e.g. table not created yet)
    is swallowed so it never disrupts the data path."""
    t = str(ticker or "").upper().strip()
    if not t or not financials or not has_db():
        return False
    try:
        from datetime import datetime, timezone
        record = {
            "ticker":     t,
            "financials": _json_safe(financials),
            "fetched_at": datetime.now(timezone.utc).isoformat(),
        }
        _client().table("fundamentals_cache").upsert(record, on_conflict="ticker").execute()
        return True
    except Exception:
        return False


def load_etf_lookthrough_cache(ticker: str) -> dict | None:
    """Return the last-known ETF sector look-through + top-holdings payload
    for a ticker, or None.

    Shape: {"payload": {...the dict fetch_etf_lookthrough returned...},
    "fetched_at": "<iso>"}. Returns None when the DB is offline, the table
    doesn't exist yet, or there's no row — so the feature degrades to a live
    fetch every time until the table is created. Never raises: a cache miss
    must not break the data path."""
    t = str(ticker or "").upper().strip()
    if not t or not has_db():
        return None
    try:
        rows = (
            _client().table("etf_lookthrough_cache")
            .select("payload,updated_at")
            .eq("ticker", t).limit(1).execute().data
        )
        if not rows:
            return None
        row = rows[0]
        payload = row.get("payload")
        if not isinstance(payload, dict):
            return None
        return {"payload": payload, "fetched_at": row.get("updated_at")}
    except Exception:
        return None


def save_etf_lookthrough_cache(ticker: str, payload: dict) -> bool:
    """Upsert the last-known ETF sector look-through + top-holdings payload
    for a ticker (write-through on a successful live fetch). System cache,
    not user data -> NOT _READONLY-gated (mirrors save_fundamentals_cache /
    save_sector_cache — a read-only viewer still benefits from a warm cache).
    Best-effort: a failure (e.g. table not created yet) is swallowed so it
    never disrupts the data path."""
    t = str(ticker or "").upper().strip()
    if not t or not isinstance(payload, dict) or not has_db():
        return False
    try:
        from datetime import datetime, timezone
        record = {
            "ticker":     t,
            "payload":    _json_safe(payload),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        _client().table("etf_lookthrough_cache").upsert(record, on_conflict="ticker").execute()
        return True
    except Exception:
        return False


def load_sector_cache(ticker: str) -> str | None:
    """Return the last-known sector for a ticker, or None.

    Sector is a near-static attribute, so a cached value is always safe to reuse
    as the fallback when a live yfinance `.info` fetch comes back sparse (Yahoo's
    recurring thin-.info days). Without it, an unmapped holding collapses to the
    "Other" catch-all AND drops out of the sector-concentration gate (which
    excludes "Other" by design). Returns None when the DB is offline, the table
    doesn't exist yet, or there's no row — so the app degrades to live-only
    behaviour until the table is created. Never raises."""
    t = str(ticker or "").upper().strip()
    if not t or not has_db():
        return None
    try:
        rows = (
            _client().table("sector_cache")
            .select("sector")
            .eq("ticker", t).limit(1).execute().data
        )
        if not rows:
            return None
        sec = rows[0].get("sector")
        return sec if (isinstance(sec, str) and sec.strip()) else None
    except Exception:
        return None


def save_sector_cache(ticker: str, sector: str) -> bool:
    """Upsert the last-known sector for a ticker (write-through when a live .info
    fetch returned a real sector). System data, not user data → NOT _READONLY-
    gated (mirrors save_fundamentals_cache — a read-only viewer still benefits
    from a warm cache). Best-effort: a failure (e.g. table not created yet) is
    swallowed so it never disrupts the data path."""
    t   = str(ticker or "").upper().strip()
    sec = str(sector or "").strip()
    if not t or not sec or not has_db():
        return False
    try:
        from datetime import datetime, timezone
        record = {
            "ticker":     t,
            "sector":     sec,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        _client().table("sector_cache").upsert(record, on_conflict="ticker").execute()
        return True
    except Exception:
        return False


# ── Owner-set sectors (SectorSetInApp, docs/plans/sector-set-in-app.md) ──────
# One row per ticker the OWNER placed in a curated sector (docs/sql/owner-sectors.sql).
# The pure copy / resolver lives in `owner_sectors`; these are only the table I/O.

_OWNER_SECTORS_COLS = ("sector", "provider_sector", "provider_industry",
                       "suggested_sector", "set_via", "created_at", "updated_at")


def load_owner_sectors_or_none() -> "dict | None":
    """{TICKER: {sector, provider_sector, provider_industry, suggested_sector,
    set_via, created_at, updated_at}} for every `owner_sectors` row.

    Offline-sentinel contract: None on ANY failure (no DB, missing table, network /
    auth error, a response that is not a list), which records a Supabase error when
    the query raised; {} when the read SUCCEEDED and the table is empty. Never
    collapse the two: None keeps the caller's last good copy, {} clears it
    (`owner_sectors.next_snapshot`). A row whose ticker is blank or not already
    `strip().upper()` (the DDL forbids it), or whose sector is not a non-blank
    string, is skipped. A non-curated sector STRING is kept: ⑦ flags it and
    `owner_sectors.lookup` refuses it. One unpaged select: the table holds one row
    per owner-set name. Never raises, never calls st.error / st.warning."""
    if not has_db():
        return None
    try:
        data = _client().table("owner_sectors").select("*").order("ticker").execute().data
        if not isinstance(data, list):
            return None
        out: dict = {}
        for r in data:
            if not isinstance(r, dict):
                continue
            tk = r.get("ticker")
            if not isinstance(tk, str) or not tk or tk != tk.strip().upper():
                continue
            sec = r.get("sector")
            if not isinstance(sec, str) or not sec.strip():
                continue
            out[tk] = {c: r.get(c) for c in _OWNER_SECTORS_COLS}
        return out
    except Exception as exc:
        _record_db_error(f"owner_sectors_read: {str(exc)[:100]}")
        return None


def insert_owner_sector(ticker, sector, *, set_via, provider_sector=None,
                        provider_industry=None, suggested_sector=None,
                        curated, is_fund, held_or_buying) -> dict:
    """Insert ONE owner-set sector row. Returns {"ok", "error", "reason", "row"}
    with error None | "readonly" | "invalid" | "exists" | "failed".

    Order: read-only session -> "readonly"; `owner_sectors.validate_set` false ->
    "invalid" (`reason` = its reason code); no credentials -> "failed"; then
    `.insert()`. NEVER an upsert: a row that already exists must surface as
    "exists" (another tab got there first), not be overwritten. The first two
    make no client call. `created_at` / `updated_at` are not sent (DB defaults).
    A duplicate key (Postgres 23505) is "exists" and is not recorded as an API
    error; any other exception is "failed" (`reason` = the message) and recorded.
    On success `row` is the inserted row (the DB's copy when it echoes one, else
    what was sent), ticker normalised `strip().upper()`. Never raises."""
    if is_readonly():
        return {"ok": False, "error": "readonly", "reason": None, "row": None}
    from stock_analyzer import owner_sectors as _os
    ok, reason = _os.validate_set(ticker, sector, curated=curated, is_fund=is_fund,
                                  held_or_buying=held_or_buying, set_via=set_via)
    if not ok:
        return {"ok": False, "error": "invalid", "reason": reason, "row": None}
    if not has_db():
        return {"ok": False, "error": "failed", "reason": "no_db", "row": None}
    payload = {
        "ticker": str(ticker).strip().upper(),
        "sector": sector,
        "provider_sector": provider_sector,
        "provider_industry": provider_industry,
        "suggested_sector": suggested_sector,
        "set_via": set_via,
    }
    try:
        data = _client().table("owner_sectors").insert(payload).execute().data
    except Exception as exc:
        msg = str(exc)
        if getattr(exc, "code", None) == "23505" or "23505" in msg or "duplicate key" in msg.lower():
            return {"ok": False, "error": "exists", "reason": None, "row": None}
        _record_db_error(f"owner_sectors_insert: {msg[:100]}")
        return {"ok": False, "error": "failed", "reason": msg[:200], "row": None}
    row = dict(payload)
    if isinstance(data, list) and data and isinstance(data[0], dict):
        row = dict(data[0])
        row["ticker"] = str(row.get("ticker") or payload["ticker"]).strip().upper()
    return {"ok": True, "error": None, "reason": None, "row": row}


def delete_owner_sector(ticker, expected_sector) -> dict:
    """Remove one owner-set sector row, only if it still says `expected_sector`
    (compare-and-delete: `ticker` AND `sector` both filter the delete, so a row
    another tab changed or removed is never deleted by a stale screen). Returns
    {"ok", "error"} with error None | "readonly" | "changed" | "failed".

    Read-only session -> "readonly" with no client call. A blank ticker or
    `expected_sector` -> "failed" with no call (never an unfiltered delete); no
    credentials -> "failed". supabase-py returns the deleted rows by default, so an
    empty `data` means nothing matched -> "changed". Any exception -> "failed",
    recorded. Never raises."""
    if is_readonly():
        return {"ok": False, "error": "readonly"}
    tk = str(ticker or "").strip().upper()
    if not tk or not isinstance(expected_sector, str) or not expected_sector.strip():
        return {"ok": False, "error": "failed"}
    if not has_db():
        return {"ok": False, "error": "failed"}
    try:
        data = (_client().table("owner_sectors").delete()
                .eq("ticker", tk).eq("sector", expected_sector).execute().data)
    except Exception as exc:
        _record_db_error(f"owner_sectors_delete: {str(exc)[:100]}")
        return {"ok": False, "error": "failed"}
    if not isinstance(data, list) or not data:
        return {"ok": False, "error": "changed"}
    return {"ok": True, "error": None}


# ── LLM sentiment day-cache (ticker × date) ─────────────────────────────────
# Persists the bidirectional LLM-rescored headlines and their avg_sent so the
# Streamlit app and the headless cron runner always read the same composite
# for a given ticker on a given UTC day. System cache → NOT _READONLY-gated
# (mirrors sector_cache). One row per (ticker, score_date).

def _is_missing_column_error(e: Exception) -> bool:
    """True when a PostgREST error says a column doesn't exist (DDL not applied).
    Checks the error's ``code`` (Postgres 42703 / PostgREST PGRST204) first, then
    falls back to matching the message text."""
    if getattr(e, "code", None) in {"42703", "PGRST204"}:
        return True
    t = str(e).lower()
    return "42703" in t or "pgrst204" in t or (
        "column" in t and ("does not exist" in t or "could not find" in t))


def load_sentiment_llm_cache(ticker: str, score_date: str) -> dict | None:
    """Return {"headlines", "avg_sent", "model", "effort", "served_model"} for
    ticker/date, or None. model / effort / served_model are None on a row written
    before the provenance columns existed (a NULL model = Haiku 4.5).

    None means cache miss (table not created yet, DB offline, or no row for today)
    — caller should run the LLM and then call save_sentiment_llm_cache. When the
    provenance columns are missing (DDL not applied) it retries the legacy select so
    that never turns every load into a miss. Never raises.
    """
    t = str(ticker or "").upper().strip()
    if not t or not has_db():
        return None

    def _read(cols: str):
        return (
            _client().table("sentiment_llm_cache")
            .select(cols)
            .eq("ticker", t)
            .eq("score_date", score_date)
            .limit(1).execute().data
        )

    try:
        try:
            rows = _read("headlines,avg_sent,model,effort,served_model")
        except Exception as e:
            if not _is_missing_column_error(e):
                raise
            print("load_sentiment_llm_cache: provenance columns missing "
                  f"({type(e).__name__}); using the legacy select (DDL may be missing).")
            rows = _read("headlines,avg_sent")
        if not rows:
            return None
        row = rows[0]
        if not isinstance(row.get("headlines"), list):
            return None
        return {"headlines": row["headlines"], "avg_sent": float(row["avg_sent"]),
                "model": row.get("model"), "effort": row.get("effort"),
                "served_model": row.get("served_model")}
    except Exception:
        return None


def save_sentiment_llm_cache(
    ticker: str, score_date: str, headlines: list, avg_sent: float,
    *, model: str, effort: str | None = None,
    served_model: str | None = None,
) -> bool:
    """Upsert LLM-rescored headlines + avg_sent for ticker/date, with the model /
    effort / served_model that produced them (``model`` is required: an unlabelled
    row reads as Haiku 4.5).

    Best-effort — a failure (table not created yet, RLS issue) is swallowed so
    it never disrupts the load_bundle success path. The feature degrades to
    per-request VADER on every failure; the next run retries the DB write. When the
    upsert fails on a missing provenance column it retries without those keys ONLY
    for (``sentiment_cache.LEGACY_CACHE_MODEL``, no effort), the pair an unlabelled
    row already means; any other model's row is not written (returns False) so it
    is never stored unlabelled.
    """
    t = str(ticker or "").upper().strip()
    if not t or not has_db():
        return False
    try:
        from datetime import datetime, timezone
        import json as _json
        row = {
            "ticker":     t,
            "score_date": score_date,
            "headlines":  _json.loads(_json.dumps(headlines)),  # ensure JSON-safe
            "avg_sent":   round(float(avg_sent), 6),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        # All three keys always (None -> NULL), so an overwrite never leaves the
        # previous model's effort / served_model on the row.
        prov = {"model": model, "effort": effort, "served_model": served_model}
        # no on_conflict: PostgREST uses PRIMARY KEY (ticker, score_date) automatically
        try:
            _client().table("sentiment_llm_cache").upsert({**row, **prov}).execute()
        except Exception as e:
            from stock_analyzer import sentiment_cache
            if not (_is_missing_column_error(e)
                    and (model, effort) == (sentiment_cache.LEGACY_CACHE_MODEL, None)):
                raise
            print("save_sentiment_llm_cache: provenance columns missing "
                  f"({type(e).__name__}); saving without them (DDL may be missing).")
            _client().table("sentiment_llm_cache").upsert(row).execute()
        return True
    except Exception:
        return False


# ── LLM decision-role eval (docs/plans/llm-model-routing.md section 17.3) ─────
# Readers for stock_analyzer.llm_role_eval's inputs + the one table it may write
# (`llm_role_evals`, DDL in docs/sql/llm-decision-roles.sql). Nothing here writes
# the score cache, trades or reference_tables. Every reader returns None (the
# offline sentinel) when it could not read, never an empty container.

_EVAL_PAGE = 1000


def _eval_paged(build, dedupe_key: "str | None" = None) -> list:
    """All rows of a query: `build()` returns a fresh select; paged by .range().
    Thin wrapper over `_read_all_pages` (TrPage). `dedupe_key` is set only by a
    caller whose select includes a unique `id`."""
    return _read_all_pages(build, _EVAL_PAGE, dedupe_key=dedupe_key)


def save_llm_role_eval(row: dict) -> "int | None":
    """Insert one `llm_role_evals` row; returns its new id, or None on any failure
    (read-only session, no DB, DDL not applied, RLS). Never raises."""
    if is_readonly() or not row or not has_db():
        return None
    try:
        import json as _json
        res = (
            _client().table("llm_role_evals")
            .insert(_json.loads(_json.dumps(row, default=str)))
            .execute().data
        )
        return int(res[0]["id"]) if res else None
    except Exception as e:
        import warnings
        warnings.warn(f"save_llm_role_eval: {e}")
        return None


def load_latest_llm_role_eval(role: str, model: str, effort: "str | None") -> "dict | None":
    """The newest stored eval row for (role, model, effort), passed or not, or None
    (none stored, DB offline, table missing). Never raises."""
    if not role or not model or not has_db():
        return None
    try:
        q = (
            _client().table("llm_role_evals").select("*")
            .eq("role", role).eq("model", model)
        )
        q = q.eq("effort", effort) if effort else q.is_("effort", "null")
        rows = q.order("ran_at", desc=True).order("id", desc=True).limit(1).execute().data
        return rows[0] if rows else None
    except Exception:
        return None


def load_sentiment_cache_sample(since_date: str, until_date: str) -> "list | None":
    """`sentiment_llm_cache` rows with since_date <= score_date <= until_date, as dicts
    {ticker, score_date, headlines, avg_sent, model, effort}. When the provenance
    columns don't exist yet (DDL not applied) it retries without them and returns
    model / effort as None (legacy select), with a printed warning. None = unreadable."""
    if not has_db():
        return None

    def _read(cols: str) -> list:
        return _eval_paged(lambda: (
            _client().table("sentiment_llm_cache").select(cols)
            .gte("score_date", since_date).lte("score_date", until_date)
            .order("score_date").order("ticker")
        ))

    try:
        try:
            rows = _read("ticker,score_date,headlines,avg_sent,model,effort")
        except Exception as e:
            print(f"load_sentiment_cache_sample: first read failed "
                  f"({type(e).__name__}); retrying without model/effort columns "
                  f"(DDL may be missing).")
            rows = _read("ticker,score_date,headlines,avg_sent")
            for r in rows:
                r["model"] = None
                r["effort"] = None
        return [r for r in rows if isinstance(r.get("headlines"), list)]
    except Exception:
        return None


def count_sentiment_cache_models(score_date: str) -> "dict | None":
    """{model: row count} of the `sentiment_llm_cache` rows for one ``score_date``;
    a NULL / empty model is counted under "legacy (Haiku 4.5)". Proof that every
    process switched to a new score model (System Trust). One select of the model
    column. None = unreadable (incl. the provenance column missing), never {}."""
    if not has_db():
        return None
    try:
        rows = _eval_paged(lambda: (
            _client().table("sentiment_llm_cache").select("ticker,model")
            .eq("score_date", score_date).order("ticker")
        ))
        out: dict = {}
        for r in rows:
            key = (r.get("model") if isinstance(r, dict) else None) or "legacy (Haiku 4.5)"
            out[key] = out.get(key, 0) + 1
        return out
    except Exception:
        return None


def load_score_history_composites(since_date: str, until_date: str) -> "dict | None":
    """{(ticker, score_date): composite} from `score_history` for the date range
    (rows with a NULL composite skipped), or None when unreadable."""
    if not has_db():
        return None
    try:
        rows = _eval_paged(lambda: (
            _client().table("score_history").select("ticker,score_date,composite")
            .gte("score_date", since_date).lte("score_date", until_date)
            .order("score_date").order("ticker")
        ))
        out = {}
        for r in rows:
            try:
                out[(str(r["ticker"]).upper(), str(r["score_date"])[:10])] = float(r["composite"])
            except (TypeError, ValueError, KeyError):
                continue
        return out
    except Exception:
        return None


def load_premortem_trigger_rows() -> "list | None":
    """Trades with a non-empty `premortem_commitment`, as dicts {id, ticker,
    premortem_commitment, premortem_trigger_price (float|None),
    premortem_trigger_direction (str|None)}. None = unreadable."""
    if not has_db():
        return None
    try:
        rows = _eval_paged(lambda: (
            _client().table("trades")
            .select("id,ticker,premortem_commitment,premortem_trigger_price,"
                    "premortem_trigger_direction")
            .not_.is_("premortem_commitment", "null")
            .order("id")
        ), dedupe_key="id")
        out = []
        for r in rows:
            if not str(r.get("premortem_commitment") or "").strip():
                continue
            try:
                price = float(r.get("premortem_trigger_price"))
            except (TypeError, ValueError):
                price = None
            out.append({
                "id": r.get("id"), "ticker": r.get("ticker"),
                "premortem_commitment": r["premortem_commitment"],
                "premortem_trigger_price": price,
                "premortem_trigger_direction": r.get("premortem_trigger_direction"),
            })
        return out
    except Exception:
        return None


# ── Thesis Red Team Agent — erosion score day-cache (ticker × date) ──────────
# Persists the daily quantitative erosion score (Phase 1) and — in Phase 2 —
# optional Haiku counter-evidence bullets. READ-ONLY-GATED as of 2026-08-28:
# the "system cache, same as sentiment_llm_cache / sector_cache" call this
# comment used to make was correct for Phase 1 (a pure quantitative score) and
# was never revisited when Phase 2 bolted a PAID Haiku narrative onto it. The
# saved counter_evidence is model-authored prose the owner reads, and it feeds
# debate_agent.build_exit_corpus via app.py's Challenge-This-Exit path — so a
# viewer's generation would reach a verdict the owner uses to decide whether to
# honour an exit. The real cost guard is at the app.py call site (the paid call
# precedes this write); this is defence-in-depth. One row per
# (ticker, score_date); score_date is the ET date string from _today_et().
# signals_snapshot MUST include composite_today for the 5-session-ago delta
# lookback used in future rows. Degrades gracefully when table is absent.

def load_thesis_erosion_cache(ticker: str, score_date: str) -> dict | None:
    """Return cached erosion result for (ticker, score_date) or None.

    None means cache miss (table not created yet, DB offline, or no row for
    this date) — caller should compute and call save_thesis_erosion_cache.
    Never raises.
    """
    t = str(ticker or "").upper().strip()
    if not t or not has_db():
        return None
    try:
        rows = (
            _client()
            .table("thesis_erosion_cache")
            .select("erosion_score,erosion_label,counter_evidence,signals_snapshot")
            .eq("ticker", t)
            .eq("score_date", score_date)
            .limit(1)
            .execute()
            .data
        )
        return rows[0] if rows else None
    except Exception:
        return None


def load_thesis_erosion_cache_batch(tickers: list[str], score_date: str) -> dict[str, dict]:
    """Return {ticker: cached_row} for every ticker with a scored row on score_date.

    Batched sibling of load_thesis_erosion_cache() — one round-trip instead of one
    per ticker. Added 2026-07-29 (audit H9) to close an N-Supabase-calls-per-Home-
    rerun loop in the "Thesis Under Pressure" Daily Brief annotation (F-196 Phase 3).
    Tickers with no scored row today are simply absent from the returned dict.
    Never raises; returns {} on any failure or if the DB is offline.
    """
    ts = sorted({str(t or "").upper().strip() for t in (tickers or []) if str(t or "").strip()})
    if not ts or not has_db():
        return {}
    try:
        rows = (
            _client()
            .table("thesis_erosion_cache")
            .select("ticker,erosion_score,erosion_label,counter_evidence,signals_snapshot")
            .in_("ticker", ts)
            .eq("score_date", score_date)
            .execute()
            .data
        )
        return {r["ticker"]: r for r in (rows or []) if r.get("ticker")}
    except Exception:
        return {}


def save_thesis_erosion_cache(
    ticker, score_date, erosion_score, erosion_label, signals_snapshot,
    counter_evidence=None
):
    """Upsert erosion score row. Best-effort — never raises.

    counter_evidence is None in Phase 1; populated with validated Haiku
    bear-case bullets in Phase 2. signals_snapshot must include
    composite_today for the 5-session lookback used by future rows.
    """
    t = str(ticker or "").upper().strip()
    # Paid LLM-narrative cache — NOT the harmless-cache-warming class.
    # Defence-in-depth only: the real guard is at the app.py call site,
    # since the Haiku call precedes this write (2026-08-28 review).
    if is_readonly(): return  # read-only viewer: no-op
    if not t or not has_db():
        return
    try:
        _client().table("thesis_erosion_cache").upsert({
            "ticker":           t,
            "score_date":       score_date,
            "erosion_score":    erosion_score,
            "erosion_label":    erosion_label,
            "counter_evidence": counter_evidence,
            "signals_snapshot": signals_snapshot,
        }).execute()
    except Exception:
        pass


# ── Alert-cron dedup state (single row, id=1) ────────────────────────────────
# Used ONLY by the headless email-alerts cron (exit-discipline Phase 3) to (a)
# fire at most once per ET trading day and (b) skip an email whose protective set
# is unchanged since the last send. System state, NOT user data → not _READONLY-
# gated (the cron runs outside the app anyway). Degrades to "always send" if the
# table is absent — the feature works before the DDL, just without dedup.

def load_alert_state(row_id: int = 1) -> dict | None:
    """Return {"last_emailed_date": "<YYYY-MM-DD>", "last_fingerprint": "<hex>"}
    or None (DB offline / table missing / no row). `row_id` selects the cron lane:
    1 = pre-market protective run, 2 = EOD pullback run (independent dedup, same
    table — no extra DDL). Never raises."""
    if not has_db():
        return None
    try:
        rows = (
            _client().table("alert_state")
            .select("last_emailed_date,last_fingerprint")
            .eq("id", row_id).limit(1).execute().data
        )
        if not rows:
            return None
        row = rows[0]
        return {
            "last_emailed_date": row.get("last_emailed_date"),
            "last_fingerprint":  row.get("last_fingerprint"),
        }
    except Exception:
        return None


def load_alert_state_strict(row_id: int) -> dict | None:
    """Like `load_alert_state`, but the three outcomes stay apart (BuyWindowSplit Part 2 C2:
    the Watchlist run record must tell "no row yet" from "the DB couldn't be read"):
    {"last_emailed_date", "last_fingerprint"} when the row exists, `{}` when it does not,
    None when there is no DB or the read raised. Never raises."""
    if not has_db():
        return None
    try:
        rows = (
            _client().table("alert_state")
            .select("last_emailed_date,last_fingerprint")
            .eq("id", row_id).limit(1).execute().data
        )
        if not rows:
            return {}
        row = rows[0]
        return {
            "last_emailed_date": row.get("last_emailed_date"),
            "last_fingerprint":  row.get("last_fingerprint"),
        }
    except Exception:
        return None


def save_alert_state(emailed_date: str, fingerprint: str, row_id: int = 1) -> bool:
    """Upsert a cron lane's dedup state (row_id 1=protective, 2=EOD pullback).
    Best-effort; swallows failures."""
    if not has_db():
        return False
    try:
        from datetime import datetime, timezone
        record = {
            "id":                row_id,
            "last_emailed_date": str(emailed_date),
            "last_fingerprint":  str(fingerprint),
            "updated_at":        datetime.now(timezone.utc).isoformat(),
        }
        _client().table("alert_state").upsert(record, on_conflict="id").execute()
        return True
    except Exception:
        return False


# LeverageLimits C5-2a (docs/plans/c5-frozen-cash.md): the selected account's SnapTrade
# holdings refresh stamp rides on the cash row. The column is added by
# docs/sql/c5-account-cash-broker-as-of.sql; until it is applied both loaders retry the
# legacy select and return the dict WITHOUT the key (cash_as_of.decide -> "legacy"). A
# present None means SQL NULL and reads UNREAD there, so the key is never added blindly.
ACCOUNT_CASH_AS_OF_COL = "broker_as_of"     # == cash_as_of.AS_OF_KEY (pinned by a test)
_AS_OF_REPROBE_S = 900   # private plumbing, not policy: how long a missing-column read skips the wide select
_as_of_missing_at = None   # time.monotonic() of the last missing-column error, else None
_ACCOUNT_CASH_COLS = "cash_balance,note,updated_at"


def _load_account_cash_rows():
    """The `account_cash` id=1 `.data` (a list, or None), selecting the stamp column
    when it exists. A missing-column error NAMING the stamp column retries the legacy
    select (and skips the wide one for `_AS_OF_REPROBE_S`); any other error propagates
    to the caller's own except, so its None / lenient semantics are unchanged."""
    global _as_of_missing_at
    sel_legacy = _ACCOUNT_CASH_COLS
    sel_wide = f"{_ACCOUNT_CASH_COLS},{ACCOUNT_CASH_AS_OF_COL}"

    def _q(cols):
        return (_client().table("account_cash").select(cols)
                .eq("id", 1).limit(1).execute().data)

    t0 = _as_of_missing_at     # read once: another thread may clear the flag between reads
    if t0 is not None and time.monotonic() - t0 < _AS_OF_REPROBE_S:
        return _q(sel_legacy)
    try:
        rows = _q(sel_wide)
    except Exception as e:
        if _is_missing_column_error(e) and ACCOUNT_CASH_AS_OF_COL in str(e).lower():
            _as_of_missing_at = time.monotonic()
            print("account_cash: broker_as_of column missing (DDL not applied); "
                  "reading the legacy columns")
            return _q(sel_legacy)
        raise
    _as_of_missing_at = None
    return rows


def load_account_cash() -> dict | None:
    """Return {"cash_balance": float, "note": str|None, "updated_at": str} for the
    single account-cash row, or None (DB offline / table missing / no row set yet).
    None means "cash unknown" — the app then behaves exactly as today (equity-only).
    Plus `broker_as_of` (str | None) ONLY when the column exists: key absent = column
    absent (pre-DDL, LEGACY to `cash_as_of.decide`); key present with None = SQL NULL.
    Never raises."""
    if not has_db():
        return None
    try:
        rows = _load_account_cash_rows()
        if not rows:
            return None
        row = rows[0]
        out = {
            "cash_balance": float(row.get("cash_balance") or 0.0),
            "note":         row.get("note"),
            "updated_at":   row.get("updated_at"),
        }
        if ACCOUNT_CASH_AS_OF_COL in row:
            out[ACCOUNT_CASH_AS_OF_COL] = row[ACCOUNT_CASH_AS_OF_COL]
        return out
    except Exception:
        return None


def load_account_cash_or_none() -> "dict | None":
    """Three-state account-cash read: None = couldn't read (no DB / query failed / a row
    whose `cash_balance` is missing or not a finite number -- garbage is not "no row");
    {} = read fine, no cash row set yet; else {"cash_balance", "note", "updated_at"}
    exactly as `load_account_cash` (which is unchanged and still collapses all of these to
    None), with `broker_as_of` under the same rule: key absent = column absent (pre-DDL),
    present None = SQL NULL. Same query. Never raises."""
    if not has_db():
        return None
    try:
        rows = _load_account_cash_rows()
        if rows is None:
            return None
        if not rows:
            return {}
        row = rows[0]
        bal = float(row.get("cash_balance"))
        if not math.isfinite(bal):
            return None
        out = {
            "cash_balance": bal,
            "note":         row.get("note"),
            "updated_at":   row.get("updated_at"),
        }
        if ACCOUNT_CASH_AS_OF_COL in row:
            out[ACCOUNT_CASH_AS_OF_COL] = row[ACCOUNT_CASH_AS_OF_COL]
        return out
    except Exception:
        return None


def save_account_cash(cash_balance: float, note: str | None = None, *,
                      as_of: "str | None" = None, info: "dict | None" = None) -> bool:
    """Upsert the single account-cash row (id=1). USER data → honours the
    read-only viewer guard. Best-effort; swallows failures.

    `as_of` is the SnapTrade holdings refresh stamp (ISO-8601 UTC string) of the account
    the figure came from, written to `broker_as_of`; None (the default, a hand entry, or
    a non-string) writes NULL. If the column does not exist yet (DDL not applied) the
    upsert is retried ONCE without it and `info["as_of_dropped"]` is set True."""
    if is_readonly(): return False  # read-only viewer: no-op
    if not has_db():
        return False
    try:
        from datetime import datetime, timezone
        bal = float(cash_balance)
        if not math.isfinite(bal):
            return False  # NaN / inf would be written as garbage the strict loader rejects
        record = {
            "id":           1,
            "cash_balance": bal,
            "note":         (str(note) if note else None),
            "updated_at":   datetime.now(timezone.utc).isoformat(),
            ACCOUNT_CASH_AS_OF_COL: (as_of if isinstance(as_of, str) else None),
        }
        try:
            _client().table("account_cash").upsert(record, on_conflict="id").execute()
        except Exception as e:
            if not (_is_missing_column_error(e)
                    and ACCOUNT_CASH_AS_OF_COL in str(e).lower()):
                raise
            print("account_cash: broker_as_of not stored (column missing) — apply "
                  "docs/sql/c5-account-cash-broker-as-of.sql")
            record.pop(ACCOUNT_CASH_AS_OF_COL)
            _client().table("account_cash").upsert(record, on_conflict="id").execute()
            if info is not None:
                info["as_of_dropped"] = True
        return True
    except Exception:
        return False


# ── Account daily snapshots (leverage/margin-cushion history) ─────────────────
# Optional table. Written once/day by the EOD cron via
# stock_analyzer.account.compute_account_snapshot(); until created, load
# returns None and save no-ops, so the app behaves exactly as before (the
# live-only leverage readout, no history chart). See DDL at module top.

# Columns added by docs/sql/account-snapshot-provenance.sql (N1). Optional until
# the owner applies the DDL; save_account_daily_snapshot drops them on a
# missing-column error.
_ACCOUNT_SNAPSHOT_PROVENANCE_COLS = (
    "journal_max_trade_id", "book_positions", "original_gross_book", "repaired_at",
)


def save_account_daily_snapshot(row: dict, *, info: "dict | None" = None) -> bool:
    """Upsert one account_daily_snapshots row, keyed on `snapshot_date`
    (idempotent — a same-day re-run of the EOD lane, e.g. via `force`,
    overwrites rather than duplicates). USER data → honours the read-only
    viewer guard. Never raises: a pre-DDL "relation does not exist" error is
    caught identically to any other failure — reported via the return value
    only, matching save_model_predictions_batch's contract shape.

    `info` (optional out-param): when the provenance-column fallback retry
    SUCCEEDS, `info["provenance_dropped"]` is set to the sorted list of keys
    that were dropped, so a caller can tell a True that lost provenance from a
    clean True. Untouched on a normal success and on any failure. The return
    value is unchanged."""
    if is_readonly(): return False  # read-only viewer: no-op
    if not has_db():
        return False
    if not row or not row.get("snapshot_date"):
        return False
    try:
        # Writer-boundary sanitize (audit 2026-10-11 Low-D): NaN/±inf -> NULL
        # (warned by key), numpy numbers -> native; see _sanitize_for_write.
        _client().table("account_daily_snapshots").upsert(
            _sanitize_for_write(row, "save_account_daily_snapshot"), on_conflict="snapshot_date",
        ).execute()
        return True
    except Exception as e:
        import warnings
        # Graceful degradation (N1 provenance columns): if the DDL in
        # docs/sql/account-snapshot-provenance.sql isn't applied yet, the
        # upsert names a missing column. Same detection as save_trade's
        # optional-column block: drop ALL four provenance keys and retry
        # once, so the day's row is never lost.
        _err_str = str(e)
        _any_prov = any(c in _err_str for c in _ACCOUNT_SNAPSHOT_PROVENANCE_COLS)
        if _any_prov:
            _to_drop = {c for c in _ACCOUNT_SNAPSHOT_PROVENANCE_COLS if c in row}
            warnings.warn(
                "save_account_daily_snapshot: provenance columns missing "
                "(apply docs/sql/account-snapshot-provenance.sql); "
                "retrying without them"
            )
            try:
                _client().table("account_daily_snapshots").upsert(
                    _sanitize_for_write(
                        {k: v for k, v in row.items() if k not in _to_drop},
                        "save_account_daily_snapshot",
                    ),
                    on_conflict="snapshot_date",
                ).execute()
                if info is not None:
                    info["provenance_dropped"] = sorted(_to_drop)
                return True
            except Exception as e2:
                e = e2
        warnings.warn(f"save_account_daily_snapshot: {e}")
        return False


def account_snapshot_provenance_available() -> "bool | None":
    """True when the four N1 provenance columns exist on account_daily_snapshots,
    False when the probe names a missing column (the DDL in
    docs/sql/account-snapshot-provenance.sql isn't applied), None when the
    probe failed for any other reason (can't tell). A backfill must check this
    first: `save_account_daily_snapshot` silently drops the provenance keys on
    a missing-column error, which would lose `original_gross_book` for good.
    Never raises."""
    if not has_db():
        return None
    try:
        _client().table("account_daily_snapshots").select(
            ",".join(_ACCOUNT_SNAPSHOT_PROVENANCE_COLS)
        ).limit(1).execute()
        return True
    except Exception as e:
        msg = str(e)
        if any(c in msg for c in _ACCOUNT_SNAPSHOT_PROVENANCE_COLS):
            return False
        return None


_ACCOUNT_SNAPSHOT_REPAIR_COLS = (
    "gross_book", "net_equity", "leverage", "cushion", "call_distance_pct",
    "book_positions", "journal_max_trade_id", "original_gross_book", "repaired_at",
)


def apply_account_snapshot_repair(snapshot_date, fields: dict) -> bool:
    """UPDATE one account_daily_snapshots row (keyed on `snapshot_date`) with a
    planned repair. Writes ONLY gross_book, net_equity, leverage, cushion,
    call_distance_pct, book_positions, journal_max_trade_id,
    original_gross_book and repaired_at: never cash_balance, cash_as_of or
    maintenance_rate (any other key in `fields` is ignored).

    `original_gross_book` is set ONCE: the row is read first and the key is
    dropped from the update when the stored value is already non-NULL (an
    `.is_("original_gross_book", "null")` filter would instead make the whole
    update a silent no-op, losing the other repaired fields). The row must
    exist (an UPDATE of a missing row would report success while writing
    nothing). USER data: the read-only viewer is a no-op. Never raises; True
    only when the update call succeeded."""
    if is_readonly():
        return False
    if not has_db() or not snapshot_date or not isinstance(fields, dict):
        return False
    try:
        payload = {k: fields[k] for k in _ACCOUNT_SNAPSHOT_REPAIR_COLS if k in fields}
        if not payload:
            return False
        key = str(snapshot_date)[:10]
        cur = (
            _client().table("account_daily_snapshots")
            .select("original_gross_book")
            .eq("snapshot_date", key)
            .limit(1)
            .execute().data
        )
        if not cur:
            return False
        if cur[0].get("original_gross_book") is not None:
            payload.pop("original_gross_book", None)
        res = _client().table("account_daily_snapshots").update(
            _sanitize_for_write(payload, "apply_account_snapshot_repair")
        ).eq("snapshot_date", key).execute()
        # An UPDATE that matched no row returns empty data: a failure, never
        # a silent success.
        return bool(getattr(res, "data", None))
    except Exception as e:
        import warnings
        warnings.warn(f"apply_account_snapshot_repair: {e}")
        return False


def repair_daily_snapshot_rows(snapshot_date, upserts, deletes) -> "bool | None":
    """Reconcile one past date's per-ticker `daily_snapshots` rows with a
    repaired account row's book (N1 C7, `snapshot_row_repair.plan_snapshot_rows`).
    The N1 repairs fix `account_daily_snapshots` but never touched these rows, so
    they kept the pre-repair book (wrong per-stock breakdown and Today's-P&L
    baseline, and the weekly impossible-states check C7).

    Upserts `upserts` ([{ticker, shares, close_price}], on (snapshot_date,
    ticker)) and deletes EXACTLY the tickers in `deletes` for that date, never a
    sweep. Refuses (False) a date that is not strictly before today ET: the EOD
    lane writes today's rows. Also False for a read-only viewer, an unreadable
    date or a malformed record (shares / close not > 0, as in
    `save_daily_snapshot`); None when there is no DB or any call raised (the
    upsert runs first, so a failure never deletes); True on success."""
    if is_readonly():
        return False
    if not has_db():
        return None
    from datetime import date as _date
    from stock_analyzer.market_time import today_et
    key = str(snapshot_date)[:10]
    try:
        if _date.fromisoformat(key) >= today_et():
            return False
    except ValueError:
        return False
    records = []
    for r in (upserts or []):
        try:
            tk = str(r.get("ticker", "")).strip().upper()
            sh, px = float(r.get("shares")), float(r.get("close_price"))
        except (AttributeError, TypeError, ValueError):
            return False
        if not tk or not sh > 0 or not px > 0:     # also rejects NaN
            return False
        records.append({"snapshot_date": key, "ticker": tk, "shares": sh, "close_price": px})
    gone = sorted({str(t).strip().upper() for t in (deletes or []) if str(t).strip()})
    if not records and not gone:
        return True
    try:
        client = _client()
        if records:
            client.table("daily_snapshots").upsert(
                records, on_conflict="snapshot_date,ticker").execute()
        if gone:
            client.table("daily_snapshots").delete().eq(
                "snapshot_date", key).in_("ticker", gone).execute()
        return True
    except Exception as e:
        import warnings
        warnings.warn(f"repair_daily_snapshot_rows: {e}")
        return None


def load_max_trade_id_or_none() -> "int | None":
    """The highest `trades.id` as an int (0 for a successfully read, empty
    journal), or None on ANY failure (no credentials, a raised query, a
    non-numeric id). The EOD
    cron records it BEFORE reading holdings as the row's provenance; None means
    "couldn't read", which the caller writes as NULL (legacy) provenance.
    Never raises."""
    if not has_db():
        return None
    try:
        data = (
            _client().table("trades")
            .select("id")
            .order("id", desc=True)
            .limit(1)
            .execute().data
        )
        if isinstance(data, list) and not data:
            return 0          # read succeeded: an empty journal has no trades yet
        if not data:
            return None       # a None .data is an anomaly, not an empty journal
        return int(data[0]["id"])
    except Exception:
        return None


# PostgREST's server-side row cap -- see _RECOMMENDATIONS_PAGE_SIZE's docstring.
# account_daily_snapshots had 66 rows and portfolio_risk_snapshots 63 on
# 2026-12-12 (R7 C2b: growth-proofing). Both have `snapshot_date` as their
# PRIMARY KEY, so ordering by it alone is already unique and deterministic.
_ACCOUNT_SNAPSHOTS_PAGE_SIZE = 1000
_RISK_SNAPSHOTS_PAGE_SIZE = 1000


def load_account_daily_snapshots(start_date=None, end_date=None) -> "pd.DataFrame | None":
    """Load account_daily_snapshots for an optional date range, oldest-first.

    Returns None (the offline sentinel) on ANY failure — no credentials, a
    pre-DDL missing table, or a raised query exception — kept distinct from a
    genuine empty DataFrame (the query succeeded, zero rows exist yet).
    Mirrors load_daily_snapshots_or_none()'s None-vs-empty distinction
    exactly, for the same reason: a consumer here (the Leverage & Margin
    Cushion chart) must never mistake "load failed" for "no history yet"."""
    if not has_db():
        return None
    try:
        def _build():
            q = _client().table("account_daily_snapshots").select("*")
            if start_date is not None:
                q = q.gte("snapshot_date", str(start_date)[:10])
            if end_date is not None:
                q = q.lte("snapshot_date", str(end_date)[:10])
            return q.order("snapshot_date", desc=False)

        rows = _read_all_pages(_build, _ACCOUNT_SNAPSHOTS_PAGE_SIZE,
                               dedupe_key="snapshot_date")
        return pd.DataFrame(rows) if rows else pd.DataFrame(
            columns=["snapshot_date", "gross_book", "cash_balance", "net_equity",
                     "leverage", "cushion", "call_distance_pct", "maintenance_rate",
                     "cash_as_of", "created_at"]
        )
    except Exception:
        return None


# ── Portfolio risk-metric history (Recommendation-Outcomes-Measurement Phase 1a) ──
# Optional table. Written once/day by the EOD cron via
# stock_analyzer.risk_metric_history.build_portfolio_risk_snapshot(); until
# created, load returns None and save no-ops, so the app behaves exactly as
# before (no history chart, live-only readouts elsewhere unaffected). See DDL
# at module top. Mirrors save_account_daily_snapshot / load_account_daily_snapshots
# exactly — same upsert-on-date-key, same None-vs-empty-DataFrame contract.

def save_portfolio_risk_snapshot(row: dict) -> bool:
    """Upsert one portfolio_risk_snapshots row, keyed on `snapshot_date`
    (idempotent — a same-day re-run of the EOD lane, e.g. via `force`,
    overwrites rather than duplicates). USER data → honours the read-only
    viewer guard. Never raises: a pre-DDL "relation does not exist" error is
    caught identically to any other failure — reported via the return value
    only, matching save_account_daily_snapshot's contract shape."""
    if is_readonly(): return False  # read-only viewer: no-op
    if not has_db():
        return False
    if not row or not row.get("snapshot_date"):
        return False
    try:
        # Writer-boundary sanitize (audit 2026-10-11 Low-D): NaN/±inf -> NULL
        # (warned by key), numpy numbers -> native; see _sanitize_for_write.
        _client().table("portfolio_risk_snapshots").upsert(
            _sanitize_for_write(row, "save_portfolio_risk_snapshot"), on_conflict="snapshot_date",
        ).execute()
        return True
    except Exception as e:
        import warnings
        warnings.warn(f"save_portfolio_risk_snapshot: {e}")
        return False


def load_portfolio_risk_snapshots(start_date=None, end_date=None) -> "pd.DataFrame | None":
    """Load portfolio_risk_snapshots for an optional date range, oldest-first.

    Returns None (the offline sentinel) on ANY failure — no credentials, a
    pre-DDL missing table, or a raised query exception — kept distinct from a
    genuine empty DataFrame (the query succeeded, zero rows exist yet).
    Mirrors load_account_daily_snapshots's None-vs-empty distinction exactly,
    for the same reason: a consumer here (the Portfolio Risk Trend chart) must
    never mistake "load failed" for "no history yet"."""
    if not has_db():
        return None
    try:
        def _build():
            q = _client().table("portfolio_risk_snapshots").select("*")
            if start_date is not None:
                q = q.gte("snapshot_date", str(start_date)[:10])
            if end_date is not None:
                q = q.lte("snapshot_date", str(end_date)[:10])
            return q.order("snapshot_date", desc=False)

        rows = _read_all_pages(_build, _RISK_SNAPSHOTS_PAGE_SIZE,
                               dedupe_key="snapshot_date")
        return pd.DataFrame(rows) if rows else pd.DataFrame(
            columns=["snapshot_date", "portfolio_beta", "top_sector",
                     "top_sector_pct", "max_single_name_pct", "avg_pairwise_corr",
                     "diversification_score", "corr_coverage_n", "created_at"]
        )
    except Exception:
        return None


# ── rec_events (Recommendation-Outcomes-Measurement Phase 1b/2) ─────────────
# Optional table — see DDL at module top. Mirrors save_gate_suppressions /
# load_gate_suppressions exactly: upsert-only (first-writer-wins,
# ignore_duplicates=True, TypeError-compat fallback), None (never []) on any
# read failure.

def save_rec_events(rows: "list[dict]") -> dict:
    """Persist rec_events rows to rec_events (UPSERT ONLY).

    Returns {"attempted": N, "saved": M, "error": str | None}.

    Hard rules (mirrors save_gate_suppressions):
    - is_readonly() → immediate no-op (read-only viewer must never write).
    - not rows or not has_db() → clean no-op.
    - UPSERT only (on_conflict="rec_type,ticker,fired_date,source",
      ignore_duplicates=True). NO plain .insert() fallback.
    - Drops rows missing rec_type / ticker / fired_date / source.
    - Never raises; catches broadly and returns the error string.
    """
    if is_readonly():
        return {"attempted": 0, "saved": 0, "error": "read-only"}
    if not rows or not has_db():
        return {"attempted": 0, "saved": 0, "error": None}

    def _safe_float_re(x):
        try:
            v = float(x) if x is not None else None
        except (TypeError, ValueError):
            return None
        if v is None or not math.isfinite(v):   # NaN AND ±inf (Low-D)
            return None
        return v

    def _safe_int_re(x):
        """Plain-int coerce for corr_coverage_n — tolerates a numpy int64
        (from a DataFrame read) without raising; None-preserving."""
        if x is None:
            return None
        try:
            return int(x)
        except (TypeError, ValueError):
            return None

    payload: list[dict] = []
    for r in rows:
        rt  = str(r.get("rec_type", "") or "").strip()
        tk  = str(r.get("ticker", "") or "").strip().upper()
        fd  = r.get("fired_date")
        src = str(r.get("source", "") or "").strip()
        if not rt or not tk or fd is None or not src:
            continue
        fd_str = fd.isoformat() if hasattr(fd, "isoformat") else str(fd)[:10]

        payload.append({
            "rec_type":               rt,
            "ticker":                 tk,
            "sector":                 r.get("sector"),
            "fired_date":             fd_str,
            "source":                 src,
            "metric_name":            r.get("metric_name"),
            "metric_before":          _safe_float_re(r.get("metric_before")),
            "metric_predicted_after": _safe_float_re(r.get("metric_predicted_after")),
            "rec_dollars":            _safe_float_re(r.get("rec_dollars")),
            "price_at_rec":           _safe_float_re(r.get("price_at_rec")),
            "candidates":             r.get("candidates"),
            "corr_coverage_n":        _safe_int_re(r.get("corr_coverage_n")),
        })

    if not payload:
        return {"attempted": 0, "saved": 0, "error": None}

    try:
        _client().table("rec_events").upsert(
            payload,
            on_conflict="rec_type,ticker,fired_date,source",
            ignore_duplicates=True,
        ).execute()
        return {"attempted": len(payload), "saved": len(payload), "error": None}
    except TypeError:
        # ignore_duplicates kwarg unsupported on this supabase-py version —
        # retry without it (still an upsert; tradeoff: last-writer-wins).
        try:
            _client().table("rec_events").upsert(
                payload,
                on_conflict="rec_type,ticker,fired_date,source",
            ).execute()
            return {"attempted": len(payload), "saved": len(payload),
                    "error": "compat: ignore_duplicates unsupported (last-writer-wins)"}
        except Exception as exc2:
            _record_db_error(f"rec_events_upsert_compat: {str(exc2)[:100]}")
            return {"attempted": len(payload), "saved": 0, "error": str(exc2)[:200]}
    except Exception as exc:
        _record_db_error(f"rec_events_upsert: {str(exc)[:100]}")
        return {"attempted": len(payload), "saved": 0, "error": str(exc)[:200]}


# ── exit_tier_sightings (R6 C2, ExitSignalFlicker step 1) ───────────────────
# Optional table -- DDL in docs/sql/exit-tier-sightings.sql. One row per held ticker per
# Brief / cron build (`exit_signal_capture.sighting_rows`), so a tier going away is an
# explicit row. Write-only here: the readout is a later step. Until the table exists the
# save just returns False (and records the error); the callers never fail on it.

_EXIT_TIER_SIGHTINGS_PAGE_SIZE = 1000
_EXIT_TIER_SIGHTINGS_COLS = [
    "id", "seen_at", "session_date", "phase", "price_session", "source", "ticker",
    "assessed", "tier", "risk_off", "price", "price_cached", "dd_from_peak_pct", "basis",
]


def load_exit_tier_sightings_or_none(start, end) -> "pd.DataFrame | None":
    """Every `exit_tier_sightings` row whose `session_date` is in [start, end] (inclusive),
    all sources, ordered by the unique `id`, paged (`_read_all_pages`). Read by the weekly
    debrief's standing sell decisions (`debrief_standing`).

    Offline-sentinel contract: None on ANY failure (no DB, missing table, network / auth
    error); an EMPTY frame (the table's columns) when the read SUCCEEDED and no row falls in
    the window. Never collapse the two. A missing table records no Supabase error (the DDL
    may not be applied yet), a real error does. Never raises."""
    import pandas as pd
    if not has_db():
        return None
    try:
        s, e = str(start)[:10], str(end)[:10]
        rows = _read_all_pages(
            lambda: (
                _client().table("exit_tier_sightings").select("*")
                .gte("session_date", s).lte("session_date", e).order("id")
            ),
            _EXIT_TIER_SIGHTINGS_PAGE_SIZE,
        )
        return pd.DataFrame(rows) if rows else pd.DataFrame(columns=_EXIT_TIER_SIGHTINGS_COLS)
    except Exception as exc:
        if not _held_stop_carry_missing_table(exc):
            _record_db_error(f"exit_tier_sightings_read: {str(exc)[:100]}")
        return None


def save_exit_tier_sightings(rows: "list[dict]") -> bool:
    """Persist exit_tier_sightings rows (UPSERT ONLY). True iff the upsert executed.

    - is_readonly() / no DB / no rows -> False (nothing is written).
    - json-safe: non-finite floats -> None, dates and datetimes -> isoformat.
    - on_conflict="source,ticker,seen_at", ignore_duplicates=True (first writer wins, so a
      replayed build adds nothing). NO plain insert and no compat retry.
    - Drops rows missing ticker / source / seen_at / session_date / phase / assessed.
    - Never raises: any failure returns False after recording the error."""
    if is_readonly():
        return False
    if not rows or not has_db():
        return False

    def _iso(v):
        if v is None:
            return None
        if hasattr(v, "isoformat"):
            return v.isoformat()
        return str(v)

    def _day(v):
        if v is None:
            return None
        if hasattr(v, "date") and callable(v.date):   # a datetime: its date part
            return v.date().isoformat()
        return v.isoformat() if hasattr(v, "isoformat") else str(v)[:10]

    def _num(v):
        try:
            x = float(v) if v is not None else None
        except (TypeError, ValueError):
            return None
        return x if x is not None and math.isfinite(x) else None

    payload: list[dict] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        tk = str(r.get("ticker") or "").strip().upper()
        src = str(r.get("source") or "").strip()
        seen, sd = _iso(r.get("seen_at")), _day(r.get("session_date"))
        ph = str(r.get("phase") or "").strip()
        if not (tk and src and seen and sd and ph) or r.get("assessed") is None:
            continue
        pc = r.get("price_cached")
        ro = r.get("risk_off")
        payload.append({
            "seen_at": seen,
            "session_date": sd,
            "phase": ph,
            "price_session": _day(r.get("price_session")),
            "source": src,
            "ticker": tk,
            "assessed": bool(r.get("assessed")),
            "tier": r.get("tier") or None,
            # True / False / None (None = the de-risk check could not run): never coerced
            "risk_off": ro if isinstance(ro, bool) else None,
            "price": _num(r.get("price")),
            "price_cached": pc if isinstance(pc, bool) else None,
            "dd_from_peak_pct": _num(r.get("dd_from_peak_pct")),
            "basis": r.get("basis") or None,
        })
    if not payload:
        return False
    try:
        _client().table("exit_tier_sightings").upsert(
            payload,
            on_conflict="source,ticker,seen_at",
            ignore_duplicates=True,
        ).execute()
        return True
    except Exception as exc:
        _record_db_error(f"exit_tier_sightings_upsert: {str(exc)[:100]}")
        return False


# ── llm_role_health (LLM-1 Part B item 2) ───────────────────────────────────
# Optional table -- DDL in docs/sql/llm-role-health.sql (applied by hand). One row per
# cron lane run per (role, model) that made an LLM call (`llm_health.rows_for_run`),
# written at the end of the run AFTER the heartbeat; 🩺 System Trust reads the last
# LLM_HEALTH_WINDOW_DAYS days. Until the table exists the save returns False (and
# records the error) and the load returns None; neither ever fails a lane or a page.

_LLM_ROLE_HEALTH_INTS = ("calls", "errors", "refused", "cut_off", "api_errors",
                         "fell_back", "input_tokens", "output_tokens")
_LLM_ROLE_HEALTH_PAGE_SIZE = 1000


def save_llm_role_health(rows: "list[dict]") -> bool:
    """Persist llm_role_health rows (UPSERT ONLY). True iff the upsert executed.

    - is_readonly() / no DB / no rows -> False (nothing is written).
    - on_conflict="lane,ran_at,role,model", ignore_duplicates=True (first writer wins, so
      a replayed flush adds nothing). NO plain insert and no compat retry.
    - Drops rows missing lane / ran_at / run_date / role / model, or with calls <= 0.
    - Never raises: any failure returns False after recording the error."""
    if is_readonly():
        return False
    if not rows or not has_db():
        return False
    from stock_analyzer.llm_health import LAST_ERROR_MAX_CHARS as _LAST_ERROR_MAX_CHARS

    def _iso(v):
        if v is None:
            return None
        return v.isoformat() if hasattr(v, "isoformat") else (str(v) or None)

    def _int(v):
        return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0

    payload: list[dict] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        lane = str(r.get("lane") or "").strip()
        role = str(r.get("role") or "").strip()
        model = str(r.get("model") or "").strip()
        ran_at, run_date = _iso(r.get("ran_at")), _iso(r.get("run_date"))
        calls = _int(r.get("calls"))
        if not (lane and role and model and ran_at and run_date) or calls <= 0:
            continue
        err = r.get("last_error")
        rec = {"ran_at": ran_at, "run_date": run_date[:10], "lane": lane, "role": role,
               "model": model,
               "last_error": str(err)[:_LAST_ERROR_MAX_CHARS] if err else None}
        for k in _LLM_ROLE_HEALTH_INTS:
            rec[k] = _int(r.get(k))
        payload.append(rec)
    if not payload:
        return False
    try:
        _client().table("llm_role_health").upsert(
            payload,
            on_conflict="lane,ran_at,role,model",
            ignore_duplicates=True,
        ).execute()
        return True
    except Exception as exc:
        _record_db_error(f"llm_role_health_write: {str(exc)[:100]}")
        return False


def load_llm_role_health_or_none(since_date: str) -> "list[dict] | None":
    """`llm_role_health` rows with run_date >= `since_date` (an ISO `YYYY-MM-DD`), oldest
    run first, or None.

    Offline-sentinel contract: None on ANY failure (no DB, missing table, network /
    auth error, a response that is not a list), which records a Supabase error when the
    query raised; [] when the read SUCCEEDED and nothing is in the window. Every page via
    `_read_all_pages` so a server-side row cap can't truncate the window. Never raises."""
    if not has_db():
        return None
    try:
        rows = _read_all_pages(
            lambda: (_client().table("llm_role_health").select("*")
                     .gte("run_date", str(since_date)[:10])
                     .order("ran_at").order("id")),
            _LLM_ROLE_HEALTH_PAGE_SIZE,
        )
        return [r for r in rows if isinstance(r, dict)]
    except Exception as exc:
        _record_db_error(f"llm_role_health_read: {str(exc)[:100]}")
        return None


# ── yf_watch_hourly (YfBatchDropsTicker step 2, F-353) ──────────────────────
# Optional table -- DDL in docs/sql/yf-watch-hourly.sql (applied by hand). One row per
# (service, yfinance call site, ET hour, process) written by `yf_watch` when an hour
# rolls over and at a cron process's exit. MEASUREMENT ONLY: nothing but
# scripts/yf_drop_readout.py (via docs/sql/yf-watch-export.sql) reads it. Until the table
# exists the save returns False (and records the error); it never fails a lane or a page.

_YF_WATCH_HOURLY_INTS = ("calls", "raised", "batch_empty", "tickers_req", "absent",
                         "all_nan", "stale", "drop_calls", "isolated_calls",
                         "outage_calls", "inflight_max", "eligible_calls")
_YF_WATCH_HOURLY_MAPS = ("dropped_tickers", "isolated_sets")
_YF_WATCH_HOURLY_TEXT = ("hour_label", "service", "site")
_YF_WATCH_HOURLY_TIMES = ("hour_start", "proc_started_at")


def save_yf_watch_hourly(rows: "list[dict]") -> bool:
    """Persist yf_watch_hourly rows (UPSERT ONLY). True iff the upsert executed.

    - is_readonly() / no DB / no rows -> False (nothing is written).
    - on_conflict="service,site,hour_label,proc_started_at", ignore_duplicates=True (first
      writer wins, so a replayed flush adds nothing). NO plain insert.
    - Drops rows missing hour_label / hour_start / service / proc_started_at / site.
      Counts are coerced to non-negative ints (the table CHECKs >= 0);
      dropped_tickers and isolated_sets must be dicts (str keys, non-negative int
      values; anything else is dropped), else {}.
    - Never raises: any failure returns False after recording the error."""
    if is_readonly():
        return False
    if not rows or not has_db():
        return False

    def _iso(v):
        if v is None:
            return None
        return v.isoformat() if hasattr(v, "isoformat") else (str(v) or None)

    def _int(v):
        return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0

    payload: list[dict] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        text = {k: str(r.get(k) or "").strip() for k in _YF_WATCH_HOURLY_TEXT}
        times = {k: _iso(r.get(k)) for k in _YF_WATCH_HOURLY_TIMES}
        if not all(text.values()) or not all(times.values()):
            continue
        rec = {**text, **times}
        for k in _YF_WATCH_HOURLY_INTS:
            rec[k] = _int(r.get(k))
        for k in _YF_WATCH_HOURLY_MAPS:
            m = r.get(k)
            rec[k] = ({str(mk): mv for mk, mv in m.items()
                       if isinstance(mv, int) and not isinstance(mv, bool) and mv >= 0}
                      if isinstance(m, dict) else {})
        payload.append(rec)
    if not payload:
        return False
    try:
        _client().table("yf_watch_hourly").upsert(
            payload,
            on_conflict="service,site,hour_label,proc_started_at",
            ignore_duplicates=True,
        ).execute()
        return True
    except Exception as exc:
        _record_db_error(f"yf_watch_hourly_write: {str(exc)[:100]}")
        return False


# ── llm_role_monitor_runs (LLM-1 Part B item 1, F-352) ──────────────────────
# Optional table -- DDL in docs/sql/llm-role-monitor-runs.sql (applied by hand). One row per
# decision role per monthly check run (`llm_eval_monitor.row_for`), written by the Saturday
# maintenance lane; 🩺 System Trust reads the newest completed (clean / finding) row and the
# newest row of any verdict per role. Until the table exists the save returns False (and
# records the error) and the load returns None; neither ever fails a lane or a page.

_LLM_MONITOR_ROLES = ("score", "filter", "extract_trigger")
_LLM_MONITOR_VERDICTS = ("clean", "finding", "couldnt_run")
_LLM_MONITOR_READ_COLS = ("id,ran_at,run_date,role,model,effort,verdict,summary,findings,"
                          "reason,sample_n,sample_total")   # never `metrics`: forensics only


def save_llm_role_monitor_run(row: "dict") -> bool:
    """Persist one llm_role_monitor_runs row (UPSERT ONLY). True iff the upsert executed.

    - is_readonly() / no DB / an empty row -> False (nothing is written).
    - A row that breaks the table's own rules (role / verdict outside the sets, a missing
      ran_at / run_date / finished_at / summary, a reason without couldnt_run or the reverse,
      findings that aren't a list of str or aren't non-empty exactly for a finding) is dropped:
      False, and the client is never called.
    - on_conflict="role,ran_at", ignore_duplicates=True (first writer wins, so a replayed run
      adds nothing). NO plain insert.
    - Never raises: any failure returns False after recording the error."""
    if is_readonly():
        return False
    if not row or not isinstance(row, dict) or not has_db():
        return False
    role, verdict = row.get("role"), row.get("verdict")
    findings = row.get("findings")
    if findings is None:
        findings = []
    if (role not in _LLM_MONITOR_ROLES or verdict not in _LLM_MONITOR_VERDICTS
            or not (row.get("ran_at") and row.get("run_date") and row.get("finished_at")
                    and row.get("summary"))
            or (verdict == "couldnt_run") != bool(row.get("reason"))
            or not isinstance(findings, list) or not all(isinstance(f, str) for f in findings)
            or (verdict == "finding") != bool(findings)):
        return False
    try:
        import json as _json
        rec = _json.loads(_json.dumps({**row, "findings": findings}, default=str))
        _client().table("llm_role_monitor_runs").upsert(
            [rec],
            on_conflict="role,ran_at",
            ignore_duplicates=True,
        ).execute()
        return True
    except Exception as exc:
        _record_db_error(f"llm_role_monitor_runs_write: {str(exc)[:100]}")
        return False


def load_llm_role_monitor_latest_or_none(roles) -> "dict | None":
    """`{role: {"verdict_row": dict | None, "last_row": dict | None}}` for each of `roles`:
    the newest COMPLETED (clean / finding) row and the newest row of any verdict, or None.

    Offline-sentinel contract: None on ANY failure (no DB, missing table, network / auth
    error, a response that is not a list), which records a Supabase error when a query
    raised; a dict whose rows are None when the read SUCCEEDED and a role has no row yet
    (an empty table is NOT None). Two one-row queries per role, never `metrics`, no
    `maybe_single`. Never raises."""
    if not has_db():
        return None
    try:
        out: dict = {}
        for role in roles:
            def _newest(completed_only: bool):
                q = (_client().table("llm_role_monitor_runs").select(_LLM_MONITOR_READ_COLS)
                     .eq("role", role))
                if completed_only:
                    q = q.in_("verdict", ["clean", "finding"])
                data = (q.order("ran_at", desc=True).order("id", desc=True)
                        .limit(1).execute().data)
                if not isinstance(data, list):
                    raise ValueError("llm_role_monitor_runs: response data is not a list")
                return data[0] if data and isinstance(data[0], dict) else None
            out[role] = {"verdict_row": _newest(True), "last_row": _newest(False)}
        return out
    except Exception as exc:
        _record_db_error(f"llm_role_monitor_runs_read: {str(exc)[:100]}")
        return None


# PostgREST's own server-side default row cap on an unpaginated `.select()`
# -- see _RECOMMENDATIONS_PAGE_SIZE's docstring for the full history. This
# table hasn't grown past the cap yet, but the fix is identical and cheap
# enough to apply ahead of that, not after.
_REC_EVENTS_PAGE_SIZE = 1000


def load_rec_events() -> "list[dict] | None":
    """Read every rec_events row (no date filter — the readout module
    collapses/matures rows itself). Returns None on ANY failure (no
    credentials, missing table, or a raised query exception) — an offline
    sentinel, never collapsed into "genuinely no rec_events". Mirrors
    load_gate_suppressions's contract exactly.

    Paginates in `_REC_EVENTS_PAGE_SIZE`-row pages (`.range()`, ordered by
    the table's own unique key (rec_type, ticker, fired_date, source) --
    rec_events has no `id` column, and `fired_date` ALONE ties across every
    ticker that fired the same rec_type the same day, which a `.range()`
    re-execute-per-page loop cannot safely tie-break without a unique
    ORDER BY (Opus review finding, 2026-09-23 -- see
    _DAILY_SNAPSHOTS_PAGE_SIZE's docstring for the general shape of this
    bug). Ordering the full unique key makes cross-page pagination
    deterministic, rather than one unbounded `.select("*")`."""
    if not has_db():
        return None
    try:
        # rec_events has no `id` column: the composite primary key is the
        # dedupe key, so a row repeated across a page boundary (another writer
        # inserted between pages and shifted the offsets) is kept once.
        return _read_all_pages(
            lambda: (
                _client().table("rec_events").select("*")
                .order("fired_date").order("ticker").order("rec_type").order("source")
            ),
            _REC_EVENTS_PAGE_SIZE,
            dedupe_key=("rec_type", "ticker", "fired_date", "source"),
        )
    except Exception:
        return None


# PostgREST's server-side row cap -- see _RECOMMENDATIONS_PAGE_SIZE's docstring.
# account_flows had 1 row on 2026-12-12 (R7 C2b: growth-proofing). Ordered
# (flow_date, id): `flow_date` ties across same-day flows, `id` (the primary
# key) makes the page boundaries deterministic.
_ACCOUNT_FLOWS_PAGE_SIZE = 1000


def load_account_flows() -> list[dict]:
    """Return the external cash-flow ledger [{id, flow_date, flow_type, amount,
    note}], oldest-first, or [] (DB offline / table missing / no rows). [] means
    "no flows yet" → the growth view stays hidden. Never raises."""
    if not has_db():
        return []
    try:
        rows = _read_all_pages(
            lambda: (
                _client().table("account_flows")
                .select("id,flow_date,flow_type,amount,note")
                .order("flow_date", desc=False).order("id", desc=False)
            ),
            _ACCOUNT_FLOWS_PAGE_SIZE,
            dedupe_key="id",
        )
        out = []
        for r in rows:
            out.append({
                "id":        r.get("id"),
                "flow_date": r.get("flow_date"),
                "flow_type": r.get("flow_type"),
                "amount":    float(r.get("amount") or 0.0),
                "note":      r.get("note"),
            })
        return out
    except Exception:
        return []


def load_account_flows_for_dedup_check() -> "list[dict] | None":
    """Read account_flows including snaptrade_txn_id, for the data-maintenance
    duplicate detector (F2a backstop) to isolate manual entries
    (snaptrade_txn_id IS NULL) from broker-synced ones. None on any failure
    (offline sentinel) -- distinct from load_account_flows(), which collapses
    a failure to [] and doesn't carry snaptrade_txn_id at all.
    """
    if not has_db():
        return None
    try:
        return _read_all_pages(
            lambda: (
                _client().table("account_flows")
                .select("id,flow_date,flow_type,amount,note,snaptrade_txn_id,created_at")
                .order("flow_date", desc=False).order("id", desc=False)
            ),
            _ACCOUNT_FLOWS_PAGE_SIZE,
            dedupe_key="id",
        )
    except Exception:
        return None


def add_account_flow(flow_date: str, flow_type: str, amount: float,
                     note: str | None = None) -> bool:
    """Insert one cash-flow row (baseline / deposit / withdrawal). `amount` is
    stored POSITIVE (the type carries the sign). USER data → honours the
    read-only viewer guard. Best-effort; swallows failures.

    Write-time dedup guard (F2a, docs/plans/data-maintenance-framework.md):
    before inserting, checks recent MANUAL rows (snaptrade_txn_id IS NULL)
    for an exact (flow_date, flow_type, amount, note) match whose own
    created_at is within ACCOUNT_FLOW_DEDUP_WINDOW_SEC seconds of now.
    account_flows' own CREATE TABLE statement (this file, ~line 416-423)
    defines `created_at timestamptz not null default now()`, so this reads a
    real column rather than approximating recency via `id` order. A match is
    rejected as a likely double-click duplicate (returns False,
    indistinguishable from any other rejected/failed write to existing
    callers). A genuinely repeated flow entered outside the window (e.g. two
    real deposits made days apart) is NOT blocked. Never blocks against a
    broker-synced row (those always carry a non-null snaptrade_txn_id) — see
    stock_analyzer.util.is_duplicate_account_flow for the pure decision
    logic this delegates to."""
    if is_readonly(): return False  # read-only viewer: no-op
    if not has_db():
        return False
    try:
        record = {
            "flow_date": str(flow_date),
            "flow_type": str(flow_type),
            "amount":    abs(float(amount)),
            "note":      (str(note) if note else None),
        }
        from stock_analyzer.constants import ACCOUNT_FLOW_DEDUP_WINDOW_SEC
        recent = load_account_flows_for_dedup_check()
        if recent is not None:
            from stock_analyzer.util import is_duplicate_account_flow
            if is_duplicate_account_flow(record, recent, ACCOUNT_FLOW_DEDUP_WINDOW_SEC):
                return False
        _client().table("account_flows").insert(record).execute()
        return True
    except Exception:
        return False


def save_account_flows(rows: list[dict]) -> int:
    """Upsert broker-sourced cash-flow rows (from broker_sync.classify_transactions'
    `flows` list). Rows carrying a `snaptrade_txn_id` are upserted via the
    partial unique index — re-fetching the same 90-day window on every cron
    run is a no-op for those rows. Rows without an id (None) are dropped, not
    inserted — without a snaptrade_txn_id we cannot dedup, so inserting would
    silently re-inflate net_contributed_capital on every sync (2026-08-24
    review finding). Mirrors save_snaptrade_income_events exactly. Returns the
    number of rows attempted. Read-only-viewer gated — costs the cron nothing
    since is_readonly() resolves False there. Inert (returns 0) until the
    account_flows.snaptrade_txn_id migration above has been applied."""
    if is_readonly(): return 0  # read-only viewer: no-op
    if not has_db() or not rows:
        return 0
    try:
        records = [
            {
                "snaptrade_txn_id": r["snaptrade_txn_id"],
                "flow_date":        r["flow_date"],
                "flow_type":        r["flow_type"],
                "amount":           abs(float(r["amount"])),
                "note":             "Synced via SnapTrade (Robinhood)",
            }
            for r in rows if r.get("snaptrade_txn_id")
        ]
        if not records:
            return 0
        _client().table("account_flows").upsert(
            records,
            on_conflict="snaptrade_txn_id",
            ignore_duplicates=True,
        ).execute()
        return len(records)
    except Exception:
        return 0


def delete_account_flow(flow_id) -> bool:
    """Delete one cash-flow row by id. USER data → honours the read-only viewer
    guard. Best-effort; swallows failures."""
    if is_readonly(): return False  # read-only viewer: no-op
    if not has_db():
        return False
    try:
        _client().table("account_flows").delete().eq("id", flow_id).execute()
        return True
    except Exception:
        return False


# ── SnapTrade broker integration (docs/plans/snaptrade-broker-integration.md) ─
# snaptrade_config: single-row (id=1) connection state — never the Client ID /
# Consumer Key themselves (Railway env vars only, per the plan's "Credential
# storage" section; a Personal SnapTrade API key, not Commercial).

def load_snaptrade_config() -> dict | None:
    """Return the single snaptrade_config row, or None (DB offline / table
    missing / not yet connected). None means "connection state unknown" —
    the setup UI shows the not-connected flow either way."""
    if not has_db():
        return None
    try:
        rows = (
            _client().table("snaptrade_config")
            .select("brokerage_authorization_id,status,connected_at,last_full_sync_at")
            .eq("id", 1).limit(1).execute().data
        )
        if not rows:
            return None
        row = rows[0]
        return {
            "brokerage_authorization_id": row.get("brokerage_authorization_id"),
            "status":                     row.get("status") or "disconnected",
            "connected_at":               row.get("connected_at"),
            "last_full_sync_at":          row.get("last_full_sync_at"),
        }
    except Exception:
        return None


def save_snaptrade_config(status: str, brokerage_authorization_id: str | None = None,
                          connected_at: str | None = None,
                          last_full_sync_at: str | None = None) -> bool:
    """Upsert the single snaptrade_config row (id=1). Only non-None fields in
    the call are updated (a status-only save from the cron doesn't clobber
    connected_at). Best-effort; swallows failures.

    Read-only-viewer gated: `is_readonly()` resolves False in the headless
    `broker` cron (no Streamlit session → falls through to the `_READONLY`
    module default, which the cron never sets True), so this costs the cron
    nothing — but a live viewer session CAN reach this (the Account page's
    connect/disconnect controls), and this repo's read-only-viewer model
    relies on the db-layer guard as the backstop even if a UI gate is missed
    (2026-08-17 review finding; see project_readonly_viewer)."""
    if is_readonly(): return False  # read-only viewer: no-op
    if not has_db():
        return False
    try:
        record: dict = {"id": 1, "status": str(status)}
        if brokerage_authorization_id is not None:
            record["brokerage_authorization_id"] = brokerage_authorization_id
        if connected_at is not None:
            record["connected_at"] = connected_at
        if last_full_sync_at is not None:
            record["last_full_sync_at"] = last_full_sync_at
        _client().table("snaptrade_config").upsert(record, on_conflict="id").execute()
        return True
    except Exception:
        return False


def load_snaptrade_txn_synced_at_or_none() -> "datetime | None":
    """When the `broker` cron last COMPLETED its transaction sync (step ②), as a
    tz-aware datetime, or None.

    None = no DB, any read error (including the `last_txn_sync_at` column not
    existing yet: docs/sql/snaptrade-config-txn-sync.sql), no config row, or a
    null value, so the caller says "no completed sync on record" rather than
    claiming a comparison. Selects ONLY that column, on purpose: adding it to
    `load_snaptrade_config`'s select would make the whole Account page read fail
    until the DDL is applied. Never raises.
    """
    if not has_db():
        return None
    try:
        rows = (
            _client().table("snaptrade_config")
            .select("last_txn_sync_at")
            .eq("id", 1).limit(1).execute().data
        )
        if not rows:
            return None
        v = rows[0].get("last_txn_sync_at")
        if not v:
            return None
        ts = pd.to_datetime(v, utc=True, errors="coerce", format="ISO8601")
        if ts is None or pd.isna(ts):
            return None
        return ts.to_pydatetime()
    except Exception:
        return None


def save_snaptrade_txn_synced_at(iso: str) -> bool:
    """Stamp `snaptrade_config.last_txn_sync_at` (id=1) with `iso` once the cron's
    transaction sync completed cleanly. Writes only that column (plus the id), so
    it can't clobber the connection state. Best-effort bookkeeping: False on any
    failure (no DB, read-only viewer, the column missing, a write error), never
    raises. Read-only-viewer gated like `save_snaptrade_config` (costs the
    headless cron nothing)."""
    if is_readonly(): return False  # read-only viewer: no-op
    if not has_db():
        return False
    try:
        _client().table("snaptrade_config").upsert(
            {"id": 1, "last_txn_sync_at": str(iso)}, on_conflict="id").execute()
        return True
    except Exception:
        return False


# snaptrade_pending_imports: a notification/reminder queue, NEVER a source of
# truth (Option A trade-log flow — see plan doc). A row here becomes a real
# `trades` row only when the user completes the Log Trade form.

def load_snaptrade_pending_imports(status: str = "pending") -> list[dict]:
    """Return pending-import rows for the given status, newest-first, or []
    (DB offline / table missing / none). [] means "nothing pending" — a
    real, positive result, not an unknown (the caller should not distinguish
    this from an offline read; the Account page section simply renders
    nothing to log, same as an empty broker account)."""
    if not has_db():
        return []
    try:
        rows = (
            _client().table("snaptrade_pending_imports")
            .select("id,snaptrade_txn_id,ticker,action,shares,price,trade_date,raw_json,status,fetched_at")
            .eq("status", status)
            .order("trade_date", desc=True).order("id", desc=True)
            .execute().data
        )
        return rows or []
    except Exception:
        return []


# Same server-side row cap as `_TRADES_PAGE_SIZE` (PostgREST's max-rows).
_PENDING_FILLS_PAGE_SIZE = 1000


def _read_pending_pages(cols: str, apply) -> list:
    """Every page of a `snaptrade_pending_imports` read: `cols` plus `executed_at`
    (R7J: Robinhood's fill time), where `apply(q)` adds the filters and order to a
    select builder. When PostgREST says `executed_at` doesn't exist (the DDL
    docs/sql/snaptrade-pending-imports-executed-at.sql not applied) the read is
    repeated without it and each row carries `executed_at: None`. Any other error
    raises, so the callers' None-on-failure contracts are unchanged."""
    def _read(c: str) -> list:
        return _read_all_pages(
            lambda: apply(_client().table("snaptrade_pending_imports").select(c)),
            _PENDING_FILLS_PAGE_SIZE,
            dedupe_key="id",
        )
    try:
        return _read(cols + ",executed_at")
    except Exception as e:
        if not _is_missing_column_error(e):
            raise
        print("snaptrade_pending_imports: executed_at column missing "
              f"({type(e).__name__}); reading without it (DDL may be missing).")
        rows = _read(cols)
        for r in rows:
            if isinstance(r, dict):
                r.setdefault("executed_at", None)
        return rows


def load_snaptrade_pending_imports_or_none() -> "list | None":
    """Every `status = 'pending'` import row, newest first, for 📥 Pending Imports
    (TJDate U9), or None.

    STRICT, unlike `load_snaptrade_pending_imports` (which returns [] on any
    failure, so an outage read as "No pending imports"): [] means "read, nothing is
    pending", None means "couldn't read" (no DB, or any page failed). No date bound.
    Same columns and order as the lenient loader (`id`, `snaptrade_txn_id`, `ticker`,
    `action`, `shares`, `price`, `trade_date`, `raw_json`, `status`, `fetched_at`, plus
    `executed_at` from R7J (None before the DDL); by
    `trade_date` then `id`, newest first), every page via `_read_all_pages` so a
    server-side cap can't truncate the read (TrPage). The lenient loader stays for
    `data_maintenance`.
    """
    if not has_db():
        return None
    try:
        return _read_pending_pages(
            "id,snaptrade_txn_id,ticker,action,shares,price,trade_date,raw_json,status,fetched_at",
            lambda q: q.eq("status", "pending")
                       .order("trade_date", desc=True).order("id", desc=True),
        )
    except Exception:
        return None


def load_snaptrade_pending_fills_or_none(since_date: str) -> "list | None":
    """Pending broker fills dated `since_date` (an ISO `YYYY-MM-DD`) or later, for
    the Trade Journal's log-time comparison with Robinhood's own fills (TJDate
    C2b), or None.

    STRICT, unlike `load_snaptrade_pending_imports` (which returns [] on a
    failure): [] means "read, and nothing is pending", None means "couldn't read"
    (no DB, or any page failed). The caller must not read None as clean. Only
    `status = 'pending'` rows (a logged or dismissed fill is not a candidate),
    newest first, every page via `_read_all_pages` so a server-side cap can't
    truncate the read (TrPage). Columns: id, snaptrade_txn_id, ticker, action,
    shares, price, trade_date, raw_json, executed_at (R7J; None before the DDL).
    The caller drops rows already linked to
    a journal row (`trade_entry_checks.unlinked_fills`).
    """
    if not has_db():
        return None
    try:
        return _read_pending_pages(
            "id,snaptrade_txn_id,ticker,action,shares,price,trade_date,raw_json",
            lambda q: q.eq("status", "pending")
                       .gte("trade_date", str(since_date))
                       .order("trade_date", desc=True).order("id", desc=True),
        )
    except Exception:
        return None


def load_snaptrade_fills_or_none(since_date: str) -> "list | None":
    """Every broker fill dated `since_date` (an ISO `YYYY-MM-DD`) or later, of ANY
    status (pending, dismissed, logged), for the journal-vs-Robinhood matcher
    (TJDate C5, `journal_broker_match`), or None.

    STRICT like `load_snaptrade_pending_fills_or_none`: [] means "read, no fills",
    None means "couldn't read" (no DB, or any page failed). NO status filter: the
    status is the owner's workflow state, not a fact about the fill (owner D3), and
    "linked" is decided only by `trades.broker_txn_id`. Newest first, every page
    via `_read_all_pages` (TrPage). Columns: id, snaptrade_txn_id, ticker, action,
    shares, price, trade_date, raw_json, status, executed_at (R7J; None before the
    DDL). The C2b pending-only loader stays
    as it is.
    """
    if not has_db():
        return None
    try:
        return _read_pending_pages(
            "id,snaptrade_txn_id,ticker,action,shares,price,trade_date,raw_json,status",
            lambda q: q.gte("trade_date", str(since_date))
                       .order("trade_date", desc=True).order("id", desc=True),
        )
    except Exception:
        return None


def save_snaptrade_pending_imports(rows: list[dict]) -> int:
    """Insert new pending-import candidates (from broker_sync.classify_transactions'
    `new_pending` list), ignoring conflicts on the snaptrade_txn_id unique
    constraint so a re-fetch of the same activity window is a true no-op.

    Deliberately NOT a merge-upsert: a plain upsert() would overwrite
    `status` back to 'pending' on every conflicting row, silently un-logging
    a trade the user already completed via "Log This Trade" (or un-dismissing
    a row they dismissed) every time the cron re-syncs an overlapping window
    — a 2026-08-17 review finding. `ignore_duplicates=True` (INSERT ... ON
    CONFLICT DO NOTHING) makes a re-fetch touch nothing on an existing row.

    Returns the number of rows attempted (not a per-row success count — this
    is a best-effort batch write, same posture as save_holdings). Read-only-
    viewer gated — see save_snaptrade_config's rationale; this costs the
    cron nothing since is_readonly() resolves False there."""
    if is_readonly(): return 0  # read-only viewer: no-op
    if not has_db() or not rows:
        return 0
    records = [{
        "snaptrade_txn_id": r["snaptrade_txn_id"],
        "ticker":           r["ticker"],
        "action":           r["action"],
        "shares":           r["shares"],
        "price":            r["price"],
        "trade_date":       r["trade_date"],
        "raw_json":         r.get("raw_json"),
        "status":           "pending",
    } for r in rows if r.get("snaptrade_txn_id")]
    if not records:
        return 0
    # R7J: Robinhood's fill time rides along only when classify_transactions
    # produced it (its rows carry the key only when the orders read worked), so a
    # run without orders writes exactly the pre-R7J record.
    _kept = [r for r in rows if r.get("snaptrade_txn_id")]
    _with_exec = any("executed_at" in r for r in _kept)
    if _with_exec:
        for rec, r in zip(records, _kept):
            rec["executed_at"] = r.get("executed_at")
    try:
        return _save_pending_records(records, raise_missing_exec=_with_exec)
    except Exception as e:
        if not (_with_exec and _is_missing_column_error(e)):
            return 0
    # `executed_at` doesn't exist yet (DDL not applied): save without it, so a
    # pending import is never lost to a missing optional column.
    print("save_snaptrade_pending_imports: executed_at column missing; "
          "saving without it (DDL may be missing).")
    for rec in records:
        rec.pop("executed_at", None)
    try:
        return _save_pending_records(records, raise_missing_exec=False)
    except Exception:
        return 0


def _save_pending_records(records: list[dict], *, raise_missing_exec: bool) -> int:
    """The write inside `save_snaptrade_pending_imports`. Swallows failures (0)
    as before, except a missing-column error while `raise_missing_exec` is set,
    which is re-raised so the caller can retry without `executed_at`."""
    if is_readonly(): return 0  # read-only viewer: no-op (the caller guards too)
    try:
        _client().table("snaptrade_pending_imports").upsert(
            records, on_conflict="snaptrade_txn_id", ignore_duplicates=True,
        ).execute()
        return len(records)
    except TypeError:
        # Older supabase-py without ignore_duplicates support (same compat
        # path as save_recommendations) — insert one at a time, treating a
        # unique-violation on an existing row as "already recorded", not a
        # failure, rather than falling back to a status-clobbering upsert.
        saved = 0
        for rec in records:
            try:
                _client().table("snaptrade_pending_imports").insert(rec).execute()
                saved += 1
            except Exception as e2:
                if raise_missing_exec and _is_missing_column_error(e2):
                    raise
                _err = str(e2)
                if "snaptrade_txn_id" in _err and (
                    "duplicate key" in _err or "23505" in _err
                ):
                    continue
        return saved
    except Exception as e:
        if raise_missing_exec and _is_missing_column_error(e):
            raise
        return 0


def load_pending_imports_missing_executed_or_none(since_date: str) -> "list | None":
    """R7J: the `snaptrade_pending_imports` rows (any status) dated `since_date`
    (an ISO `YYYY-MM-DD`) or later whose `executed_at` is still NULL, so the broker
    cron can backfill Robinhood's fill time onto fills saved before it was known.
    Columns: id, snaptrade_txn_id, trade_date, status.

    None = couldn't read (no DB, or any page failed). [] = read, none missing; it
    is also returned, with one log line, when the `executed_at` column doesn't
    exist yet (the DDL docs/sql/snaptrade-pending-imports-executed-at.sql is not
    applied), because nothing can be backfilled then. Every page via
    `_read_all_pages`."""
    if not has_db():
        return None
    try:
        return _read_all_pages(
            lambda: (
                _client().table("snaptrade_pending_imports")
                .select("id,snaptrade_txn_id,trade_date,status")
                .is_("executed_at", "null")
                .gte("trade_date", str(since_date))
                .order("trade_date", desc=True).order("id", desc=True)
            ),
            _PENDING_FILLS_PAGE_SIZE,
            dedupe_key="id",
        )
    except Exception as e:
        if _is_missing_column_error(e):
            print("load_pending_imports_missing_executed_or_none: executed_at "
                  "column missing; nothing to backfill (DDL may be missing).")
            return []
        return None


def set_pending_import_executed_at(txn_id, executed_at_iso: str) -> bool:
    """R7J: set `executed_at` on ONE existing `snaptrade_pending_imports` row,
    found by `snaptrade_txn_id`, only while it is still NULL. The payload is
    exactly `{"executed_at": ...}`: it never touches `status`, so a row the owner
    already logged or dismissed keeps that state (the 2026-08-17 no-clobber rule
    of `save_snaptrade_pending_imports`). True when a row was updated; False for
    no match (already set, or no such id), a missing column (DDL not applied), a
    failure, no DB, or the read-only viewer. Best-effort, like
    `backfill_trade_broker_txn_id`."""
    if is_readonly(): return False  # read-only viewer: no-op
    if not has_db() or txn_id is None or not str(txn_id).strip():
        return False
    try:
        res = (
            _client().table("snaptrade_pending_imports")
            .update({"executed_at": str(executed_at_iso)})
            .eq("snaptrade_txn_id", str(txn_id))
            .is_("executed_at", "null")
            .execute()
        )
        return bool(res.data)
    except Exception:
        return False


def mark_snaptrade_pending_import_logged(pending_id) -> bool:
    """Flip one pending-import row to status='logged' after the user saves
    its pre-filled Log Trade form. USER-triggered write → honours the
    read-only viewer guard. Best-effort; swallows failures."""
    if is_readonly(): return False  # read-only viewer: no-op
    if not has_db():
        return False
    try:
        res = _client().table("snaptrade_pending_imports").update(
            {"status": "logged"}
        ).eq("id", pending_id).execute()
        # a 0-row update (the id matched no row) is not a write
        return bool(getattr(res, "data", None))
    except Exception:
        return False


def close_linked_pending_imports(txn_ids) -> "int | None":
    """Flip still-'pending' import rows to 'logged' for broker fills that are
    ALREADY linked to a journal row (the sync saw their id on a `trades` row, or
    just backfilled it by Tier-2 content match).

    Why (HoldDup): a pending row whose fill is already in the journal stays
    "pending" forever, and logging it from Pending Imports would add the same
    fill again and double-count holdings. Only rows with `status = 'pending'`
    are touched, so a dismissed or already-logged row is never rewritten.

    Returns the number of rows updated (0 for no ids / read-only viewer), or
    None when the write could not be made (no DB, or any chunk raised) so the
    caller can report it rather than read it as "nothing to close". Chunks of
    100 ids keep each `in_` filter URL short.
    """
    if is_readonly(): return 0  # read-only viewer: no-op
    if not has_db():
        return None
    ids = [str(t) for t in (txn_ids or []) if t is not None and str(t).strip()]
    if not ids:
        return 0
    closed = 0
    try:
        for i in range(0, len(ids), 100):
            chunk = ids[i:i + 100]
            res = (
                _client().table("snaptrade_pending_imports")
                .update({"status": "logged"})
                .eq("status", "pending")
                .in_("snaptrade_txn_id", chunk)
                .execute()
            )
            closed += len(res.data or [])
    except Exception:
        return None
    return closed


def dismiss_snaptrade_pending_import(pending_id) -> bool:
    """Flip one pending-import row to status='dismissed' — the user's manual
    escape hatch for a broker activity that's already logged in `trades` but
    didn't auto-link via classify_transactions' two-tier dedup (e.g. a 1-cent
    price mismatch between the app's own recorded fill and SnapTrade's
    reported price defeats the Tier-2 exact content-match key). Deliberately
    does NOT attempt to backfill broker_txn_id onto the existing trade row —
    doing that automatically risks linking the wrong trade if the user is
    mistaken; the user is only asserting 'not a new trade', not identifying
    which existing row it is. No un-dismiss path in the UI. A fat-fingered
    dismiss of a genuinely-new trade is meant to be caught by Pending Imports'
    journal comparison (TJDate U9: `pending_import_verdict` decides and U9b wires
    it into the buttons: "Already logged" needs a tick when the comparison says
    the fill is not in the journal). The C5 matcher already compares dismissed fills too (owner D3), so a
    dismissed-but-unlogged fill reads "not in your journal" there;
    💰 Account → 🧾 Journal vs Robinhood lists such fills (TJDate U8b), and
    `scripts/journal_broker_match_dry_run.py` still prints them. Position Drift (Robinhood-only / qty
    mismatch against raw holdings) remains the backstop. USER-triggered write → honours
    the read-only viewer guard. Best-effort; swallows failures."""
    if is_readonly(): return False  # read-only viewer: no-op
    if not has_db():
        return False
    try:
        res = _client().table("snaptrade_pending_imports").update(
            {"status": "dismissed"}
        ).eq("id", pending_id).execute()
        # a 0-row update (the id matched no row) is not a write
        return bool(getattr(res, "data", None))
    except Exception:
        return False


def backfill_trade_broker_txn_id(trade_id, broker_txn_id: str) -> bool:
    """Attach a SnapTrade transaction id onto an EXISTING trades row that
    content-matched but had no broker_txn_id yet (broker_sync.
    classify_transactions' Tier-2 dedup — e.g. a trade originally entered via
    F-87 CSV import). Called by the `broker` cron lane, never by a live
    viewer session directly, but gated anyway (same reasoning as
    save_snaptrade_config: costs the cron nothing, closes the write path for
    any future caller). Best-effort; swallows failures — a missed backfill
    just means Tier-2 content-match runs again next sync, not data loss."""
    if is_readonly(): return False  # read-only viewer: no-op
    if not has_db():
        return False
    try:
        res = _client().table("trades").update(
            {"broker_txn_id": str(broker_txn_id)}
        ).eq("id", trade_id).execute()
        # R6 C7: a 0-row update (the id matched no row) is NOT a backfill, so
        # the cron must not read it as one and close that pending import.
        return bool(res.data)
    except Exception:
        return False


# snaptrade_income_events: dividends/interest/fees — DISPLAY/TREND ONLY.
# Deliberately never read by account.py's Modified Dietz return math.

# PostgREST's server-side row cap -- see _RECOMMENDATIONS_PAGE_SIZE's docstring.
# 52 rows on 2026-12-12 (R7 C2b: growth-proofing). Both loaders order
# (event_date, id): `event_date` ties across same-day events, `id` (the
# primary key) makes the page boundaries deterministic.
_INCOME_EVENTS_PAGE_SIZE = 1000


def load_snaptrade_income_events(since_date: str | None = None) -> list[dict]:
    """Return income events (dividend/interest/fee), oldest-first, optionally
    filtered to event_date >= since_date, or [] (DB offline / table missing /
    none yet). [] means "no events in range" — never distinguished from
    offline by callers; this feeds a trend chart, not a gate."""
    if not has_db():
        return []
    try:
        # select("*") rather than a named column list: `raw_code` is a new,
        # optional column (2026-09-11) that may not exist yet in a session
        # running against a DB the manual ALTER hasn't been applied to. An
        # explicit list naming a not-yet-existing column would 500 on every
        # call until the migration runs; select("*") degrades gracefully
        # instead — rows simply omit the key, and callers use `.get("raw_code")`.
        def _build():
            q = _client().table("snaptrade_income_events").select("*")
            if since_date:
                q = q.gte("event_date", since_date)
            return q.order("event_date", desc=False).order("id", desc=False)

        return _read_all_pages(_build, _INCOME_EVENTS_PAGE_SIZE, dedupe_key="id")
    except Exception:
        return []


def load_snaptrade_income_events_or_none(since_date: str | None = None) -> "list[dict] | None":
    """Same rows/filters as load_snaptrade_income_events(), but `None` (the
    offline sentinel) on ANY failure -- no DB, read-only/no creds, or a raised
    exception on any page -- and `[]` only when the read succeeded and found
    nothing. For consumers where "couldn't read" must never read as "no
    income events". Paginated via `.range()`; ordered by (event_date, id) so
    page boundaries are stable. Never raises."""
    if not has_db():
        return None
    try:
        def _build():
            q = _client().table("snaptrade_income_events").select("*")
            if since_date:
                q = q.gte("event_date", since_date)
            return q.order("event_date", desc=False).order("id", desc=False)

        return _read_all_pages(_build, _INCOME_EVENTS_PAGE_SIZE, dedupe_key="id")
    except Exception:
        return None


def save_snaptrade_income_events(rows: list[dict]) -> int:
    """Upsert income-event rows (from broker_sync.classify_transactions'
    `income_events` list). Rows carrying a `snaptrade_txn_id` are upserted
    via the partial unique index — re-fetching the same 90-day window on
    every cron run is a no-op for those rows. Rows without an id (None) are
    dropped, not inserted (2026-08-24 correction: without an id we cannot
    dedup a future re-fetch, so inserting would silently re-inflate the
    trend chart on every sync — same convention as save_account_flows).
    This table is DISPLAY/TREND ONLY — never a gate or return calculation.
    Returns the number of rows attempted. Read-only-
    viewer gated — see save_snaptrade_config's rationale; this costs the
    cron nothing since is_readonly() resolves False there."""
    if is_readonly(): return 0  # read-only viewer: no-op
    if not has_db() or not rows:
        return 0
    try:
        # Drop id-less rows: without a snaptrade_txn_id we cannot dedup, so
        # re-inserting would silently re-inflate the trend chart on every sync.
        # Matches save_snaptrade_pending_imports' convention (line ~3750).
        records = [
            {
                "snaptrade_txn_id": r["snaptrade_txn_id"],
                "event_type":       r["event_type"],
                "raw_code":         r.get("raw_code"),
                "ticker":           r.get("ticker"),
                "amount":           r["amount"],
                "event_date":       r["event_date"],
            }
            for r in rows if r.get("snaptrade_txn_id")
        ]
        if not records:
            return 0
        try:
            resp = _client().table("snaptrade_income_events").upsert(
                records,
                on_conflict="snaptrade_txn_id",
                ignore_duplicates=True,
            ).execute()
        except Exception as e:
            # Graceful degradation: `raw_code` (2026-09-11) is an additive
            # optional column that may not exist yet (manual ALTER pending).
            # Drop it and retry once, same convention as save_trade's
            # optional-column backstop — never lose the whole write over one
            # not-yet-migrated column.
            if "raw_code" not in str(e):
                raise
            resp = _client().table("snaptrade_income_events").upsert(
                [{k: v for k, v in r.items() if k != "raw_code"} for r in records],
                on_conflict="snaptrade_txn_id",
                ignore_duplicates=True,
            ).execute()
        return len(records)
    except Exception:
        return 0


def save_income_events_from_csv(rows: list[dict]) -> int:
    """Upsert CSV-sourced income-event rows into snaptrade_income_events and
    return the count of rows that were NEW (not already present).

    All rows from broker_sync.parse_robinhood_csv_income() carry a synthetic
    snaptrade_txn_id (prefix `csv:`), so unlike save_snaptrade_income_events
    there is no id-less row to drop — every row is dedup-safe to upsert.

    Uses ON CONFLICT DO NOTHING (ignore_duplicates=True); Supabase returns
    only the actually-inserted rows in resp.data, so len(resp.data) is the
    count of new rows (not dupes). Returns 0 on any failure or empty input.
    This table is DISPLAY/TREND ONLY — never a gate or return calculation."""
    if is_readonly(): return 0
    if not has_db() or not rows:
        return 0
    try:
        records = [
            {
                "snaptrade_txn_id": r["snaptrade_txn_id"],
                "event_type":       r["event_type"],
                "raw_code":         r.get("raw_code"),
                "ticker":           r.get("ticker"),
                "amount":           r["amount"],
                "event_date":       r["event_date"],
            }
            for r in rows
        ]
        try:
            resp = _client().table("snaptrade_income_events").upsert(
                records,
                on_conflict="snaptrade_txn_id",
                ignore_duplicates=True,
            ).execute()
        except Exception as e:
            # Graceful degradation: same optional-column backstop as
            # save_snaptrade_income_events above — `raw_code` may not exist
            # yet (manual ALTER pending).
            if "raw_code" not in str(e):
                raise
            resp = _client().table("snaptrade_income_events").upsert(
                [{k: v for k, v in r.items() if k != "raw_code"} for r in records],
                on_conflict="snaptrade_txn_id",
                ignore_duplicates=True,
            ).execute()
        return len(resp.data) if resp.data else 0
    except Exception:
        return 0


# ── Multi-Agent Debate — Bull vs Bear day-cache (ticker × debate_type × date) ─
# Persists structured debate results (transcript + Judge verdict) per
# (ticker, debate_type, debate_date). debate_type = 'entry' (Phase 1, Grow
# Today) | 'exit' (Phase 2, Exit Advisor). debate_date is the ET ISO date
# string from _today_et(). System cache → NOT _READONLY-gated (same
# classification as sentiment_llm_cache / sector_cache). Degrades gracefully
# when table is absent: load returns None, save no-ops.

def load_debate_cache(ticker: str, debate_type: str, debate_date: str) -> dict | None:
    """Return cached debate result for (ticker, debate_type, debate_date) or None.

    None means cache miss (table not created yet, DB offline, or no row for
    this date/type) — caller should run the debate and call save_debate_cache.
    Never raises.
    """
    t = str(ticker or "").upper().strip()
    if not t or not has_db():
        return None
    try:
        rows = (
            _client()
            .table("debate_cache")
            .select("verdict,key_dispute,bull_case_score,bear_case_score,grounded,transcript")
            .eq("ticker", t)
            .eq("debate_type", debate_type)
            .eq("debate_date", debate_date)
            .limit(1)
            .execute()
            .data
        )
        return rows[0] if rows else None
    except Exception:
        return None


def save_debate_cache(
    ticker, debate_type, debate_date,
    verdict, key_dispute,
    bull_case_score, bear_case_score,
    grounded, transcript, corpus_snapshot,
):
    """Upsert debate result row. Best-effort — never raises.

    transcript is the [{round, agent, text}] list from run_debate().
    corpus_snapshot is the build_entry_corpus() dict persisted for audit.
    """
    # LLM-narrative cache: NOT the 'harmless cache warming' class the
    # exemption above covers. Each write costs a paid model call and
    # persists model-authored prose the OWNER later reads as content.
    if is_readonly(): return  # read-only viewer: no-op
    t = str(ticker or "").upper().strip()
    if not t or not has_db():
        return
    try:
        _client().table("debate_cache").upsert({
            "ticker":          t,
            "debate_type":     debate_type,
            "debate_date":     debate_date,
            "verdict":         verdict,
            "key_dispute":     key_dispute,
            "bull_case_score": bull_case_score,
            "bear_case_score": bear_case_score,
            "grounded":        grounded,
            "transcript":      transcript,
            "corpus_snapshot": corpus_snapshot,
        }).execute()
    except Exception:
        pass


def load_debate_verdicts(tickers: list[str]) -> pd.DataFrame:
    """Return every debate_cache row for the given tickers (both debate_types,
    all dates) — used by D3 Signal Coherence Auditor to pick the most recent
    verdict per ticker across entry/exit debates. Empty DataFrame on any
    failure or empty input (graceful degradation, never raises)."""
    cols = ["ticker", "debate_type", "debate_date", "verdict"]
    empty = pd.DataFrame(columns=cols)
    if not has_db() or not tickers:
        return empty
    try:
        upper_tickers = [t.strip().upper() for t in tickers]
        rows = (
            _client()
            .table("debate_cache")
            .select("ticker,debate_type,debate_date,verdict")
            .in_("ticker", upper_tickers)
            .order("debate_date", desc=True)
            .execute()
            .data
        )
        return pd.DataFrame(rows) if rows else empty
    except Exception:
        return empty


def load_all_debates(limit: int = 200) -> list[dict]:
    """Return up to `limit` most recent debate_cache rows, most recent first
    (debate_date, then created_at as a tiebreak within the same date), for
    the AI Insights Debate Log tab (Multi-Agent Debate Phase 3).

    Excludes corpus_snapshot (large audit-only payload, not needed for
    display — same exclusion load_debate_cache already makes for its own
    single-row read). Never raises — degrades to [] on any failure (table
    absent, DB offline), which the tab renders as "no debates yet."
    """
    if not has_db():
        return []
    try:
        rows = (
            _client()
            .table("debate_cache")
            .select("ticker,debate_type,debate_date,verdict,key_dispute,"
                     "bull_case_score,bear_case_score,grounded,transcript")
            .order("debate_date", desc=True)
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
            .data
        )
        return rows or []
    except Exception:
        return []


# ── Structural Vulnerability Scanner — daily portfolio-level cache ──────────
# Persists the Blast Radius Map + generated narrative for one ET calendar day.
# ONE row per scan_date (no ticker key — portfolio-wide synthesis, not a
# per-position score). System cache → NOT _READONLY-gated (same
# classification as debate_cache / sentiment_llm_cache). Degrades gracefully
# when table is absent: load returns None, save no-ops.

def load_structural_scan_cache(scan_date: str) -> dict | None:
    """Return cached structural scan result for scan_date or None.

    None means cache miss (table not created yet, DB offline, or no row for
    this date) — caller should compute and show the generate button.
    Never raises.
    """
    if not scan_date or not has_db():
        return None
    try:
        rows = (
            _client()
            .table("structural_scan_cache")
            .select("narrative,blast_radius,cluster_snapshot,risk_budget_snapshot")
            .eq("scan_date", scan_date)
            .limit(1)
            .execute()
            .data
        )
        return rows[0] if rows else None
    except Exception:
        return None


def save_structural_scan_cache(scan_date, narrative, blast_radius, cluster_snapshot, risk_budget_snapshot):
    """Upsert structural scan row. Best-effort — never raises.

    Caller must only invoke this when narrative is non-None (a successful
    Haiku call) — never cache a failed/empty result.
    """
    # LLM-narrative cache: NOT the 'harmless cache warming' class the
    # exemption above covers. Each write costs a paid model call and
    # persists model-authored prose the OWNER later reads as content.
    if is_readonly(): return  # read-only viewer: no-op
    if not scan_date or not has_db():
        return
    try:
        _client().table("structural_scan_cache").upsert({
            "scan_date":            scan_date,
            "narrative":            narrative,
            "blast_radius":         blast_radius,
            "cluster_snapshot":     cluster_snapshot,
            "risk_budget_snapshot": risk_budget_snapshot,
        }).execute()
    except Exception:
        pass


def load_structural_scan_baseline(as_of_date: str) -> dict | None:
    """Return the most recent structural_scan_cache row with scan_date <=
    as_of_date, or None (no scan has ever run, table absent, or DB offline).

    Deliberately <=, not < -- once today's own narrative has been generated,
    today's own snapshot IS the correct comparison baseline (comparing live
    clusters against themselves correctly yields zero new pairs, clearing the
    Home "Structural alert" banner for the day). Using strict < would keep
    comparing against a stale prior day even after the user has reviewed
    today's scan. See docs/plans/structural-scanner-phase2.md.

    Only cluster_snapshot + scan_date are needed by Phase 2 -- narrative and
    the other JSONB columns from that historical row are not read here.
    Never raises.
    """
    if not as_of_date or not has_db():
        return None
    try:
        rows = (
            _client()
            .table("structural_scan_cache")
            .select("scan_date,cluster_snapshot")
            .lte("scan_date", as_of_date)
            .order("scan_date", desc=True)
            .limit(1)
            .execute()
            .data
        )
        return rows[0] if rows else None
    except Exception:
        return None


def load_structural_scan_baseline_state(as_of_date: str) -> dict | None:
    """Three-state twin of load_structural_scan_baseline(), for G-25's
    cluster-add gate (cluster_add_gate.py). The existing loader above is
    UNCHANGED (still correct, still unit-tested on its own contract), but as
    of G-25 it has no remaining app.py caller -- the Home "Structural alert"
    banner and the G-25 gate both now read THIS function's result (the same
    shared object, so the two can never disagree). Left in place rather than
    deleted since its two-state contract (dict | None) is still a reasonable
    primitive other future callers could reuse, and deleting a working,
    tested function isn't this change's job.

    Returns exactly one of:
      - None                                    -- DB unreachable, the query
        raised, or the row's cluster_snapshot isn't a list (couldn't check --
        D4's fail-open sentinel, never collapsed into "no scan has run").
      - {"status": "none"}                      -- query succeeded, zero rows
        (no scan has ever been generated).
      - {"status": "ok", "scan_date": ...,
         "cluster_snapshot": [...]}              -- a real baseline exists.

    Same "most recent scan on or before as_of_date" semantics as the sibling
    loader (see its own docstring for why <=, not <). Never raises.
    """
    if not as_of_date or not has_db():
        return None
    try:
        rows = (
            _client()
            .table("structural_scan_cache")
            .select("scan_date,cluster_snapshot")
            .lte("scan_date", as_of_date)
            .order("scan_date", desc=True)
            .limit(1)
            .execute()
            .data
        )
        if not rows:
            return {"status": "none"}
        row = rows[0]
        snapshot = row.get("cluster_snapshot")
        if not isinstance(snapshot, list):
            return None  # malformed row -- couldn't check, not "no scan"
        return {"status": "ok", "scan_date": row.get("scan_date"), "cluster_snapshot": snapshot}
    except Exception:
        return None


# ── Regime-Aware Adversarial Stress Testing — daily portfolio-level cache ───
# Persists the compound scenario narrative + indicator watchlist for one ET
# calendar day. ONE row per scan_date (no ticker key — portfolio-wide
# synthesis, not a per-position score). System cache → NOT _READONLY-gated
# (same classification as debate_cache / sentiment_llm_cache /
# structural_scan_cache). Degrades gracefully when table is absent: load
# returns None, save no-ops.

def load_regime_scenario_cache(scan_date: str) -> dict | None:
    """Return cached regime scenario result for scan_date or None.

    None means cache miss (table not created yet, DB offline, or no row for
    this date) — caller should compute and show the generate button.
    Never raises.
    """
    if not scan_date or not has_db():
        return None
    try:
        rows = (
            _client()
            .table("regime_scenario_cache")
            .select("scenario_narrative,indicator_watchlist,blast_radius_snapshot,regime_snapshot,cross_asset_snapshot")
            .eq("scan_date", scan_date)
            .limit(1)
            .execute()
            .data
        )
        return rows[0] if rows else None
    except Exception:
        return None


def save_regime_scenario_cache(scan_date, scenario_narrative, indicator_watchlist,
                                blast_radius_snapshot, regime_snapshot, cross_asset_snapshot):
    """Upsert regime scenario row. Best-effort — never raises.

    Caller must only invoke this when scenario_narrative is non-None (a
    successful Haiku call) — never cache a failed/empty result.
    """
    # LLM-narrative cache: NOT the 'harmless cache warming' class the
    # exemption above covers. Each write costs a paid model call and
    # persists model-authored prose the OWNER later reads as content.
    if is_readonly(): return  # read-only viewer: no-op
    if not scan_date or not has_db():
        return
    try:
        _client().table("regime_scenario_cache").upsert({
            "scan_date":             scan_date,
            "scenario_narrative":    scenario_narrative,
            "indicator_watchlist":   indicator_watchlist,
            "blast_radius_snapshot": blast_radius_snapshot,
            "regime_snapshot":       regime_snapshot,
            "cross_asset_snapshot":  cross_asset_snapshot,
        }).execute()
    except Exception:
        pass


# ── Catalyst-Specific Stress — daily portfolio-level cache (D4) ────────────
# Persists the catalyst narrative + ranked candidates for one ET calendar day.
# ONE row per scan_date (no ticker key). System cache → NOT _READONLY-gated
# (same classification as regime_scenario_cache / structural_scan_cache).
# Degrades gracefully when table is absent: load returns None, save no-ops.

def load_catalyst_stress_cache(scan_date: str) -> dict | None:
    """Return cached catalyst stress result for scan_date or None.

    None means cache miss (table not created yet, DB offline, or no row for
    this date) — caller should compute and show the generate button.
    Never raises.
    """
    if not scan_date or not has_db():
        return None
    try:
        rows = (
            _client()
            .table("catalyst_stress_cache")
            .select("narrative,ranked_snapshot,blast_radius_snapshot,clusters_snapshot")
            .eq("scan_date", scan_date)
            .limit(1)
            .execute()
            .data
        )
        return rows[0] if rows else None
    except Exception:
        return None


def save_catalyst_stress_cache(scan_date, narrative, ranked_snapshot,
                                blast_radius_snapshot, clusters_snapshot):
    """Upsert catalyst stress row. Best-effort — never raises.

    Caller must only invoke this when narrative is non-None (a successful
    Haiku call) — never cache a failed/empty result.
    """
    # LLM-narrative cache: NOT the 'harmless cache warming' class the
    # exemption above covers. Each write costs a paid model call and
    # persists model-authored prose the OWNER later reads as content.
    if is_readonly(): return  # read-only viewer: no-op
    if not scan_date or not has_db():
        return
    try:
        _client().table("catalyst_stress_cache").upsert({
            "scan_date":             scan_date,
            "narrative":             narrative,
            "ranked_snapshot":       ranked_snapshot,
            "blast_radius_snapshot": blast_radius_snapshot,
            "clusters_snapshot":     clusters_snapshot,
        }).execute()
    except Exception:
        pass


# ── Hidden Same-Bet Detector — daily portfolio-level cache (D1) ────────────
# Persists the thesis-cluster classification result for one ET calendar day.
# ONE row per scan_date (no ticker key — portfolio-wide synthesis). System
# cache → NOT _READONLY-gated (same classification as debate_cache /
# structural_scan_cache / regime_scenario_cache — a recomputable analytical
# narrative, not user-authored data). Degrades gracefully when table is
# absent: load returns None, save no-ops.

def load_thesis_cluster_cache(scan_date: str) -> dict | None:
    """Return cached thesis-cluster result for scan_date or None.

    None means cache miss (table not created yet, DB offline, or no row for
    this date) — caller should compute and show the generate button.
    Never raises.
    """
    if not scan_date or not has_db():
        return None
    try:
        rows = (
            _client()
            .table("thesis_cluster_cache")
            .select("clusters,thesis_snapshot,truncated")
            .eq("scan_date", scan_date)
            .limit(1)
            .execute()
            .data
        )
        return rows[0] if rows else None
    except Exception:
        return None


def save_thesis_cluster_cache(scan_date, clusters, thesis_snapshot, truncated=False):
    """Upsert thesis-cluster row. Best-effort — never raises.

    Caller must only invoke this when the Haiku call succeeded (clusters is
    a list, possibly empty — "no shared assumption found" is a valid,
    cacheable result) — never cache a genuine failure (None from
    generate_thesis_clusters). truncated records whether any thesis text
    was cut for the prompt, so the render can note it consistently on both
    the generation and cache-hit paths (not just the moment of generation).
    """
    # LLM-narrative cache: NOT the 'harmless cache warming' class the
    # exemption above covers. Each write costs a paid model call and
    # persists model-authored prose the OWNER later reads as content.
    if is_readonly(): return  # read-only viewer: no-op
    if not scan_date or not has_db():
        return
    try:
        _client().table("thesis_cluster_cache").upsert({
            "scan_date":       scan_date,
            "clusters":        clusters,
            "thesis_snapshot": thesis_snapshot,
            "truncated":       bool(truncated),
        }).execute()
    except Exception:
        pass


# ── Missed-Opportunity Pattern — daily portfolio-level cache (O1) ──────────
# Persists the pattern-detection result for one ET calendar day. ONE row per
# scan_date (no ticker key — portfolio-wide synthesis). System cache → NOT
# _READONLY-gated (same classification as debate_cache / structural_scan_cache
# / thesis_cluster_cache — a recomputable analytical narrative, not
# user-authored data). Degrades gracefully when table is absent: load
# returns None, save no-ops.

def load_missed_opportunity_cache(scan_date: str) -> dict | None:
    """Return cached missed-opportunity-pattern result for scan_date or None.

    None means cache miss (table not created yet, DB offline, or no row for
    this date) — caller should compute and show the generate button.
    Never raises.
    """
    if not scan_date or not has_db():
        return None
    try:
        rows = (
            _client()
            .table("missed_opportunity_cache")
            .select("patterns,missed_snapshot")
            .eq("scan_date", scan_date)
            .limit(1)
            .execute()
            .data
        )
        return rows[0] if rows else None
    except Exception:
        return None


def save_missed_opportunity_cache(scan_date, patterns, missed_snapshot):
    """Upsert missed-opportunity-pattern row. Best-effort — never raises.

    Caller must only invoke this when the Haiku call succeeded (patterns is
    a list, possibly empty — "no coherent pattern found" is a valid,
    cacheable result) — never cache a genuine failure (None from
    generate_missed_opportunity_patterns).
    """
    # LLM-narrative cache: NOT the 'harmless cache warming' class the
    # exemption above covers. Each write costs a paid model call and
    # persists model-authored prose the OWNER later reads as content.
    if is_readonly(): return  # read-only viewer: no-op
    if not scan_date or not has_db():
        return
    try:
        _client().table("missed_opportunity_cache").upsert({
            "scan_date":       scan_date,
            "patterns":        patterns,
            "missed_snapshot": missed_snapshot,
        }).execute()
    except Exception:
        pass


# ── broker_position_snapshot: what the BROKER reported holding ──────────────
# Captured by the `broker` cron (which already fetches these payloads to pick
# the main account and previously discarded them, so this costs ZERO extra
# SnapTrade calls) and consumed by 🏠 Home, which re-diffs it against the LIVE
# book on every render. Only the broker side is persisted — see the DDL comment
# for why that asymmetry is the design and not an accident.

def _mt_now_et():
    """ET-aware now, imported lazily to keep db.py free of a hard
    market_time dependency at module import."""
    from stock_analyzer.market_time import now_et
    return now_et()


def load_broker_position_snapshot() -> dict | None:
    """The single broker_position_snapshot row, or None.

    None means UNKNOWN — DB offline, table not yet created (the DDL is applied
    by hand, same convention as snaptrade_config), or no capture has run. The
    caller MUST render that as "not checked", never as "no drift":
    `broker_sync.decide_drift_banner` returns state "unknown" for it.

    An empty `positions` dict is a genuinely DIFFERENT thing — the broker
    responded and holds nothing — and is returned as `{}`, not None. Collapsing
    the two would let an outage read as an all-cash account, which would flag
    every holding as drift.

    `kinds` (Phase 1 ETF support, F-279 §11) is a `{TICKER: asset_type}` map
    derived from the broker's own `instrument.kind`, additive to `positions` —
    a missing/empty `kinds` means "kind unknown for these tickers", NOT "the
    whole snapshot is unknown" (that's still governed by the `positions is
    None` check below, unaffected). Pre-DDL, the `kinds` column doesn't exist
    yet — the select degrades to the original column list so this feature
    keeps working exactly as it did before Phase 1 added the column.
    """
    if not has_db():
        return None
    try:
        try:
            rows = (
                _client().table("broker_position_snapshot")
                .select("positions,account_ids,all_accounts_ok,captured_at,kinds")
                .eq("id", 1).limit(1).execute().data
            )
        except Exception as _e_sel:
            if "kinds" in str(_e_sel).lower():
                rows = (
                    _client().table("broker_position_snapshot")
                    .select("positions,account_ids,all_accounts_ok,captured_at")
                    .eq("id", 1).limit(1).execute().data
                )
            else:
                raise
        if not rows:
            return None
        row = rows[0]
        positions = row.get("positions")
        if positions is None:
            return None          # unreadable payload — unknown, not "no drift"
        _kinds_raw = row.get("kinds")
        if _kinds_raw is None:
            _kinds_raw = {}
        return {
            "positions":       {str(k).upper(): float(v) for k, v in dict(positions).items()},
            "account_ids":     row.get("account_ids"),
            "all_accounts_ok": bool(row.get("all_accounts_ok", False)),
            "captured_at":     row.get("captured_at"),
            "kinds":           {str(k).upper(): str(v) for k, v in dict(_kinds_raw).items()},
        }
    except Exception:
        return None


def save_broker_position_snapshot(positions: dict, account_ids=None,
                                  all_accounts_ok: bool = False,
                                  kinds: "dict | None" = None) -> bool:
    """Upsert the single broker_position_snapshot row (id=1).

    CALLER INVARIANT, and the highest-consequence rule in this feature: do NOT
    call this when every account read failed. An empty snapshot tells Home the
    broker holds nothing, which turns every real holding into a fabricated
    `app_only` drift on a perfectly correct book. "Unknown" must stay absent,
    not be written as empty. This function cannot distinguish the two, so the
    cron guards it — `positions={}` here is reserved for a genuinely all-cash
    account that responded successfully.

    Read-only-viewer gated at the db layer for the same reason as
    `save_snaptrade_config`: `is_readonly()` is False in the headless cron, so
    this costs it nothing, while a live viewer session can never write.

    `kinds` (Phase 1 ETF support, F-279 §11) is an optional `{TICKER:
    asset_type}` map from `broker_sync.position_kinds()` — additive, `None`
    by default so an existing caller (there is only one, the `broker` cron)
    that hasn't been updated to pass it keeps writing exactly as before.
    Degrades gracefully pre-DDL via the same drop-and-retry pattern as
    `save_trade`'s `_optional` columns.
    """
    if is_readonly(): return False  # read-only viewer: no-op
    if not has_db():
        return False
    if positions is None:
        return False                 # never write "unknown" as a row
    _row = {
        "id":              1,
        "positions":       {str(k).upper(): float(v) for k, v in dict(positions).items()},
        "account_ids":     list(account_ids) if account_ids else None,
        "all_accounts_ok": bool(all_accounts_ok),
        # Explicit, not the column default: `default now()` fires only
        # on INSERT, so an upsert over an existing row would keep the
        # ORIGINAL capture time and the staleness check would trust a
        # fresh snapshot as old (or worse, an old one as fresh).
        "captured_at":     _mt_now_et().isoformat(),
    }
    if kinds is not None:
        _row["kinds"] = {str(k).upper(): str(v) for k, v in dict(kinds).items()}
    try:
        _client().table("broker_position_snapshot").upsert(
            _row,
            on_conflict="id",
        ).execute()
        return True
    except Exception as e:
        _err = str(e)
        if "kinds" in _row and "kinds" in _err:
            try:
                _row2 = {k: v for k, v in _row.items() if k != "kinds"}
                _client().table("broker_position_snapshot").upsert(
                    _row2, on_conflict="id",
                ).execute()
                return True
            except Exception as e2:
                e = e2
        _record_db_error(str(e)[:120])
        return False


# ── broker_connection_status (#34c C1, docs/plans/broker-connection-alarm-34c.md) ──
# Append-only: one row per broker cron run, written by `_run_broker` with
# SnapTrade's own connection / refresh health. Capture only; no reader decides
# anything from it yet. DDL: docs/sql/broker-connection-status.sql (applied by hand).

def save_broker_connection_status(row: dict) -> bool:
    """Insert one `broker_connection_status` row. Bookkeeping: False on any
    failure (no DB, table missing, a write error, a non-dict row), never raises.
    Read-only-viewer gated like `save_broker_position_snapshot` (costs the
    headless cron nothing)."""
    if is_readonly(): return False  # read-only viewer: no-op
    if not has_db():
        return False
    if not isinstance(row, dict):
        return False
    try:
        _client().table("broker_connection_status").insert(dict(row)).execute()
        return True
    except Exception as e:
        _record_db_error(str(e)[:120])
        return False


def load_latest_broker_connection_status() -> dict | None:
    """The newest `broker_connection_status` row (by `checked_at`), or None.

    None means UNKNOWN: DB offline, the table not yet created, or no run has
    recorded a row. It must never be read as "connection healthy"."""
    if not has_db():
        return None
    try:
        rows = (
            _client().table("broker_connection_status")
            .select("*").order("checked_at", desc=True).limit(1).execute().data
        )
        if not rows:
            return None
        return dict(rows[0])
    except Exception:
        return None


# ── App Settings — reference_tables / reference_table_history (Commit 1 of ──
# 3, 2026-09-01, data layer only). Ships INERT until the DDL in
# docs/sql/app_settings_ddl.sql is applied by hand — same "ships inert"
# convention as model_predictions/analyst_target_snapshots. The consumer,
# stock_analyzer.reference_data.resolve_universe(), is not wired into any
# decision path in this commit — nothing calls these functions yet. See
# docs/plans/app-settings.md for the full design and the content-hash
# "snooze-button" mechanism save_reference_table() implements below.

def load_reference_table(name: str) -> "dict | None":
    """Read the current row for `name` from `reference_tables`.

    Returns `None` (the offline sentinel) on ANY failure — no credentials,
    the table not yet existing (pre-DDL), RLS misconfigured, or a raised
    query exception — matching every other `load_*` function in this file
    (see `load_model_predictions`). A found row is a dict with at least
    `payload`, `as_of`, `payload_hash`, `updated_by`.
    """
    if not name or not has_db():
        return None
    try:
        rows = (
            _client()
            .table("reference_tables")
            .select("*")
            .eq("name", name)
            .limit(1)
            .execute()
            .data
        )
        return rows[0] if rows else None
    except Exception:
        return None


def load_reference_table_status(name: str) -> "tuple[str, dict | None]":
    """Same query as `load_reference_table`, but tells "no row" apart from
    "couldn't read". Returns `("ok", row)`, `("no_row", None)` or
    `("unreadable", None)` (no name, no credentials, or any exception).
    """
    if not name or not has_db():
        return "unreadable", None
    try:
        rows = (
            _client()
            .table("reference_tables")
            .select("*")
            .eq("name", name)
            .limit(1)
            .execute()
            .data
        )
        if rows:
            return "ok", rows[0]
        return "no_row", None
    except Exception:
        return "unreadable", None


def load_reference_table_history(name: str, limit: int = 50) -> "list[dict] | None":
    """Read up to `limit` history rows for `name`, newest first.

    Returns `None` (offline sentinel) on ANY failure and `[]` on a genuine
    zero-row result — a table that has never been edited yet is a real,
    different state from "couldn't check", same distinction as
    `load_portfolio_thesis_or_none`.
    """
    if not name or not has_db():
        return None
    try:
        rows = (
            _client()
            .table("reference_table_history")
            .select("*")
            .eq("name", name)
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
            .data
        )
        return rows or []
    except Exception:
        return None


def save_reference_table(name: str, payload: dict, updated_by: str) -> dict:
    """Upsert `name`'s current row in `reference_tables`, implementing the
    content-hash "snooze-button" mechanism from docs/plans/app-settings.md:
    `as_of` moves ONLY when the canonicalized payload actually differs from
    what's already stored — a save with an unchanged payload is a no-op
    that leaves `as_of` alone. Canonicalization (sorted buckets, sorted +
    upper-cased tickers) is delegated to
    `stock_analyzer.reference_data.canonicalize` so reordering tickers is
    never mistaken for a real edit. Canonicalization, the content hash and
    pre-save validation dispatch per table name through
    `reference_data.canonicalize_for` / `payload_hash_for` /
    `validate_for_save` (the `llm_models` row has its own; every other table
    is unchanged). An invalid payload is refused before any write.

    Never raises — any DB failure during the write is reported via the
    return value, matching `save_model_predictions_batch`'s try/except
    shape. Returns exactly one of:
      {"status": "no_change"}
      {"status": "saved", "as_of": "<ISO date>"}
      {"status": "error", "detail": "<str(exception) or a guard reason>"}
    """
    if is_readonly():
        return {"status": "error", "detail": "read-only session"}
    if not name:
        return {"status": "error", "detail": "no table name given"}
    if not has_db():
        return {"status": "error", "detail": "no database connection"}
    try:
        from stock_analyzer import reference_data
        from stock_analyzer.market_time import today_et

        # Per-table validation (fail closed: an invalid payload writes
        # nothing). Existing tables have none, so they behave as before.
        errors = reference_data.validate_for_save(name, payload)
        if errors:
            return {"status": "error",
                    "detail": "invalid payload: " + "; ".join(errors)}

        normalized = reference_data.canonicalize_for(name, payload)
        new_hash = reference_data.payload_hash_for(name, normalized)

        existing = load_reference_table(name)
        if existing is not None and existing.get("payload_hash") == new_hash:
            return {"status": "no_change"}

        as_of = today_et().isoformat()
        row = {
            "name":         name,
            "payload":      normalized,
            "payload_hash": new_hash,
            "as_of":        as_of,
            "updated_by":   updated_by,
        }
        _client().table("reference_tables").upsert(row, on_conflict="name").execute()
        _client().table("reference_table_history").insert({
            "name":         name,
            "payload":      normalized,
            "payload_hash": new_hash,
            "as_of":        as_of,
            "updated_by":   updated_by,
        }).execute()
        return {"status": "saved", "as_of": as_of}
    except Exception as e:
        return {"status": "error", "detail": str(e)}

-- =====================================================================
-- DRISHTA -- yf_watch_hourly (YfBatchDropsTicker step 2, measurement only)
-- Written 2026-12-19 (docs/plans/yf-batch-drops.md "C3 AMENDMENT", owner D6:
-- Railway keeps logs 7 days, so the hourly counts are kept in a table).
--
-- Purpose: one row per (service, yfinance call site, ET hour, process) with
-- that hour's yf.download counts: calls, calls that raised, empty batches,
-- tickers requested, tickers dropped by kind (absent column / all-NaN Close),
-- last-bar-only gaps (`stale`, counted on their own, NOT a drop), calls with
-- any drop, isolated-drop calls (1 <= dropped < requested, and dropped < half
-- of requested or exactly 1 of 2), outage calls (every other call with a drop,
-- or an empty batch), the peak number of concurrent downloads, and which
-- tickers were dropped in eligible calls (>= 2 requested, frame returned):
-- {ticker: calls dropped in}, at most 100 keys, then "+more".
--
-- MEASUREMENT ONLY: no gate, alert or health event reads this table. Only
-- scripts/yf_drop_readout.py reads it (via docs/sql/yf-watch-export.sql), for
-- the pre-registered step-3 read on or after Fri 2027-01-08. A missing table
-- or a failed write prints a "[yf-watch] save FAILED" line and records a
-- Supabase write error (seen on 🩺 System Trust); it never changes a
-- decision, a cron lane's result or a price/score the app shows.
-- Amendment B2 (bottom of this file, 2026-12-19) set these definitions and
-- added two columns: isolated_sets, eligible_calls.
--
-- Owner runs this manually in the Supabase SQL editor (whole file, once),
-- BEFORE the C3 commit is pushed.
-- ALREADY APPLIED by the owner on 2026-12-19 (~20:30 ET; verify returned
-- rls_on true | policies 1 | rows 0); kept here as the record.
-- Idempotent: safe to re-run. RLS stays ON with a service_role policy (never
-- disable it).
-- =====================================================================

CREATE TABLE IF NOT EXISTS public.yf_watch_hourly (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    hour_label       TEXT        NOT NULL,          -- ET hour bucket, "%Y-%m-%dT%H%z" (e.g. 2026-12-21T09-0500)
    hour_start       TIMESTAMPTZ NOT NULL,          -- start of that ET hour
    service          TEXT        NOT NULL,          -- RAILWAY_SERVICE_NAME, else "local"
    proc_started_at  TIMESTAMPTZ NOT NULL,          -- process start (yf_watch import time): two runs of one lane in one hour stay apart
    site             TEXT        NOT NULL,          -- one of the 16 watched call sites (sector_returns, live_prices, ...)
    calls            INTEGER     NOT NULL DEFAULT 0,
    raised           INTEGER     NOT NULL DEFAULT 0, -- calls where yf.download raised
    batch_empty      INTEGER     NOT NULL DEFAULT 0, -- calls that returned None or no rows
    tickers_req      INTEGER     NOT NULL DEFAULT 0, -- tickers requested, summed over calls
    absent           INTEGER     NOT NULL DEFAULT 0, -- drop kind: no column for the ticker
    all_nan          INTEGER     NOT NULL DEFAULT 0, -- drop kind: Close column all NaN
    stale            INTEGER     NOT NULL DEFAULT 0, -- NOT a drop: Close NaN on the frame's last bar only (timing)
    drop_calls       INTEGER     NOT NULL DEFAULT 0, -- calls with >= 1 dropped ticker
    isolated_calls   INTEGER     NOT NULL DEFAULT 0, -- 1 <= dropped < requested and (dropped < half, or 1 of 2)
    outage_calls     INTEGER     NOT NULL DEFAULT 0, -- any other call with a drop, or an empty batch
    inflight_max     INTEGER     NOT NULL DEFAULT 0, -- peak concurrent watched downloads seen by a call this hour
    dropped_tickers  JSONB       NOT NULL DEFAULT '{}'::jsonb, -- {ticker: eligible calls it was dropped in}
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT yf_watch_hourly_unique UNIQUE (service, site, hour_label, proc_started_at),
    CONSTRAINT yf_watch_hourly_counts_chk CHECK (
        calls >= 0 AND raised >= 0 AND batch_empty >= 0 AND tickers_req >= 0
        AND absent >= 0 AND all_nan >= 0 AND stale >= 0
        AND drop_calls >= 0 AND isolated_calls >= 0 AND outage_calls >= 0
        AND inflight_max >= 0),
    CONSTRAINT yf_watch_hourly_tickers_obj CHECK (jsonb_typeof(dropped_tickers) = 'object')
);
CREATE INDEX IF NOT EXISTS yf_watch_hourly_hour_idx ON public.yf_watch_hourly (hour_start);
ALTER TABLE public.yf_watch_hourly ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS "service_role_all_yf_watch_hourly" ON public.yf_watch_hourly;
CREATE POLICY "service_role_all_yf_watch_hourly" ON public.yf_watch_hourly
    FOR ALL TO service_role USING (true) WITH CHECK (true);


-- =====================================================================
-- VERIFY (run after the block above; expect: true | 1 | 0)
-- =====================================================================
SELECT
    (SELECT relrowsecurity FROM pg_class WHERE oid = 'public.yf_watch_hourly'::regclass) AS rls_on,
    (SELECT count(*) FROM pg_policies WHERE schemaname = 'public' AND tablename = 'yf_watch_hourly') AS policies,
    (SELECT count(*) FROM public.yf_watch_hourly) AS rows;


-- =====================================================================
-- AMENDMENT B2 (2026-12-19, Opus review FIX-FIRST, owner approved ~21:45 ET)
-- Run THIS BLOCK ALONE (the table above already exists), BEFORE the C3 push.
-- Idempotent: safe to re-run.
-- ALREADY APPLIED by the owner on 2026-12-19 (~22:00 ET; verify returned
-- new_checks 2, so both CHECKs, and with them both columns, exist).
--
-- isolated_sets:  {"T1,T2": n} -- for each isolated call (some but not most of
--                 the requested tickers dropped), the sorted, comma-joined set of
--                 tickers it dropped, with the number of calls that dropped that
--                 exact set this hour. Lets the readout tell an isolated call
--                 that dropped only a dead (persistent) ticker from one that also
--                 dropped a live one. At most 100 keys, then "+more": n.
-- eligible_calls: calls that requested >= 2 tickers and returned a frame (the
--                 only calls that CAN be isolated): the denominator of the
--                 pre-registered 2% test, so single-ticker checks don't dilute it.
-- "Dropped" in every count is a ticker with no column or an all-NaN Close; a
-- Close that is NaN only on the last bar is counted in `stale` alone.
-- =====================================================================
ALTER TABLE public.yf_watch_hourly
    ADD COLUMN IF NOT EXISTS isolated_sets  JSONB   NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS eligible_calls INTEGER NOT NULL DEFAULT 0;
ALTER TABLE public.yf_watch_hourly DROP CONSTRAINT IF EXISTS yf_watch_hourly_isolated_sets_obj;
ALTER TABLE public.yf_watch_hourly ADD CONSTRAINT yf_watch_hourly_isolated_sets_obj
    CHECK (jsonb_typeof(isolated_sets) = 'object');
ALTER TABLE public.yf_watch_hourly DROP CONSTRAINT IF EXISTS yf_watch_hourly_eligible_chk;
ALTER TABLE public.yf_watch_hourly ADD CONSTRAINT yf_watch_hourly_eligible_chk
    CHECK (eligible_calls >= 0);

-- VERIFY B2 (expect two rows: eligible_calls | integer | 0  and
--            isolated_sets | jsonb | '{}'::jsonb; then: 2)
SELECT column_name, data_type, column_default
  FROM information_schema.columns
 WHERE table_schema = 'public' AND table_name = 'yf_watch_hourly'
   AND column_name IN ('isolated_sets', 'eligible_calls')
 ORDER BY column_name;
SELECT count(*) AS new_checks FROM pg_constraint
 WHERE conrelid = 'public.yf_watch_hourly'::regclass
   AND conname IN ('yf_watch_hourly_isolated_sets_obj', 'yf_watch_hourly_eligible_chk');

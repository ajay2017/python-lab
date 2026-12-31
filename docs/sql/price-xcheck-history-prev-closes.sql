-- =====================================================================
-- DRISHTA — price_xcheck_history: each source's prior close + the measurement time
-- ESDP O4 F10 / Q2a  ·  Spec: c:/tmp/planner_1230/esdp_o4_v11.md section 3.1  ·  Written 2026-12-30
--
-- RUN THIS BEFORE THE PUSH that ships F10 (owner-run, once, in the Supabase SQL editor).
-- Additive and idempotent: three nullable columns, IF NOT EXISTS, no data touched. RLS is
-- unchanged (the table's FOR ALL TO service_role policy already covers new columns).
--
-- PURPOSE: the daily cross-check row stored only the gap |Finnhub - Yahoo| / Finnhub, which
-- cannot say WHICH side lagged. F10 stores both prior closes and the time the reading was
-- taken, so the pre-open stop-dispute lag read can test each side on its own.
--   primary_pc   Finnhub's prior close (the primary source), to the cent
--   other_pc     the validator's prior close (Yahoo), to the cent
--   measured_at  when the reading was taken (aware, stored as timestamptz)
--
-- Pushed BEFORE this DDL: the save strips the three columns on the column-missing error and
-- retries (the row still lands); a `price_xcheck_history_newcols` error shows in the sidebar's
-- Data Health -> Supabase last error until a later Supabase error overwrites it (🩺 System Trust
-- stays green), so the read-only count in docs/live-checks.md is the real guard; one trading day of exact-test data is lost. Apply this, then it fills from the next write.
-- =====================================================================

ALTER TABLE public.price_xcheck_history
    ADD COLUMN IF NOT EXISTS primary_pc  NUMERIC,
    ADD COLUMN IF NOT EXISTS other_pc    NUMERIC,
    ADD COLUMN IF NOT EXISTS measured_at TIMESTAMPTZ;

-- ---------------------------------------------------------------------
-- VERIFY (READ-ONLY): the three columns should be listed, all nullable.
-- ---------------------------------------------------------------------
SELECT
    column_name,
    data_type,
    is_nullable
FROM information_schema.columns
WHERE table_schema = 'public'
  AND table_name = 'price_xcheck_history'
  AND column_name IN ('primary_pc', 'other_pc', 'measured_at')
ORDER BY column_name;

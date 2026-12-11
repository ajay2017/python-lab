-- =====================================================================
-- DRISHTA -- exit_tier_sightings (R6 C2, ExitSignalFlicker step 1)
-- Written 2026-12-10 (docs/plans/r6-history-rows.md, section 2 "A1" / chunk C2).
--
-- Purpose: one row per held ticker per Brief / cron build, so a deterioration
-- tier going away is an explicit row (assessed = true, tier NULL) and a name the
-- check could not read is assessed = false (never read as "cleared"). Written by
-- the premarket lane (source cron_premarket), the scan lane's protective
-- re-check (cron_scan) and the app (app, on a changed tier map). Write-only
-- until the later readout steps. No version column: the deterioration tier rule
-- is held fixed for the whole capture window (plan, capture-window rule).
--
-- Owner runs this manually in the Supabase SQL editor. ALREADY APPLIED by the
-- owner on 2026-12-10 (~19:45 ET, "Success, no rows"); kept here as the record.
-- Idempotent: safe to re-run. RLS stays ON with a service_role policy (never
-- disable it). A missing table only logs on a write, it never fails a lane.
-- =====================================================================

CREATE TABLE IF NOT EXISTS public.exit_tier_sightings (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    seen_at          TIMESTAMPTZ NOT NULL,          -- build time (the Brief's own build clock / the cron run)
    session_date     DATE        NOT NULL,          -- ET date of seen_at
    phase            TEXT        NOT NULL,          -- session_phase: pre_open | open | after_close
    price_session    DATE,                          -- session the prices belong to (pre_open = last close)
    source           TEXT        NOT NULL,          -- app | cron_premarket | cron_scan
    ticker           TEXT        NOT NULL,
    assessed         BOOLEAN     NOT NULL,          -- false = withheld (split flag / unpriced): absence is not "cleared"
    tier             TEXT,                          -- WATCH | TRIM | EXIT | NULL (assessed, no tier or not assessable)
    risk_off         BOOLEAN     NOT NULL DEFAULT FALSE,
    price            NUMERIC,
    price_cached     BOOLEAN,                       -- bundle was a saved copy
    dd_from_peak_pct NUMERIC,
    basis            TEXT,                          -- full | depth_only
    CONSTRAINT exit_tier_sightings_unique UNIQUE (source, ticker, seen_at),
    CONSTRAINT exit_tier_sightings_tier_chk CHECK (tier IS NULL OR tier IN ('WATCH','TRIM','EXIT')),
    CONSTRAINT exit_tier_sightings_source_chk CHECK (source IN ('app','cron_premarket','cron_scan'))
);
CREATE INDEX IF NOT EXISTS exit_tier_sightings_day_idx ON public.exit_tier_sightings (session_date, ticker);
ALTER TABLE public.exit_tier_sightings ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS "service_role_all_exit_tier_sightings" ON public.exit_tier_sightings;
CREATE POLICY "service_role_all_exit_tier_sightings" ON public.exit_tier_sightings
    FOR ALL TO service_role USING (true) WITH CHECK (true);


-- =====================================================================
-- A1b (2026-12-11, owner runs before C2 deploys)
-- Why: risk_off must be able to say "the de-risk check couldn't run" (NULL), so a
-- morning with portfolio beta unmeasured is not recorded as "not named" (FALSE).
-- True = the name carries a risk-off trim; False = the check ran and did not name it;
-- NULL = the check could not run. Run after the A1 block above; idempotent.
-- =====================================================================
ALTER TABLE public.exit_tier_sightings ALTER COLUMN risk_off DROP NOT NULL, ALTER COLUMN risk_off DROP DEFAULT;

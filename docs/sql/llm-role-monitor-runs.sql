-- =====================================================================
-- DRISHTA -- llm_role_monitor_runs (LLM-1 Part B item 1, monthly decision-role check)
-- Written 2026-12-19 (docs/plans/llm-model-routing.md section 18.2, item 1; F-352).
--
-- Purpose: one row per decision role (score | filter | extract_trigger) per
-- monthly check run, written by the Saturday maintenance lane
-- (cron_runner._run_llm_monitor_subjob -> llm_eval_monitor.run_due). The check
-- re-runs the role's CURRENT model on recent inputs and records a verdict:
-- clean | finding | couldnt_run, one summary line, the finding lines (finding
-- only) and the reason (couldnt_run only). 🩺 System Trust -> AI models ->
-- "Monthly decision-role check" reads the newest completed (clean / finding)
-- row and the newest row of any verdict per role. A not-due check writes
-- nothing. Insert-only (upsert with ignore_duplicates); a missing table or a
-- failed write only logs "llm_role_monitor_runs: write FAILED", it never changes
-- the lane's exit code or heartbeat.
--
-- Owner runs this manually in the Supabase SQL editor (whole file, once).
-- Idempotent: safe to re-run. RLS stays ON with a service_role policy (never
-- disable it).
-- =====================================================================

CREATE TABLE IF NOT EXISTS public.llm_role_monitor_runs (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ran_at           TIMESTAMPTZ NOT NULL,   -- the maintenance run's start (ET-aware); shared by the roles of one run
    run_date         DATE        NOT NULL,   -- ET date of ran_at: the due / stale clock
    finished_at      TIMESTAMPTZ NOT NULL,   -- when this role's check ended
    duration_sec     REAL,                   -- this role's own run time
    role             TEXT        NOT NULL,
    model            TEXT,                   -- production's model, checked against itself; NULL only when unresolved
    effort           TEXT,
    verdict          TEXT        NOT NULL,   -- clean | finding | couldnt_run
    summary          TEXT        NOT NULL,   -- the one line System Trust / the email show
    findings         JSONB       NOT NULL DEFAULT '[]'::jsonb,  -- list of strings; non-empty iff finding
    reason           TEXT,                   -- why it couldn't run (couldnt_run only)
    sample_n         INTEGER,
    sample_total     INTEGER,
    metrics          JSONB       NOT NULL DEFAULT '{}'::jsonb,  -- EvalResult.metrics (forensics; not read by the page)
    limits           JSONB       NOT NULL DEFAULT '{}'::jsonb,  -- the limit values in force (which regime made the row)
    criteria_version INTEGER     NOT NULL,   -- LLM_EVAL_CRITERIA_VERSION at run time
    code_sha         TEXT,                   -- RAILWAY_GIT_COMMIT_SHA when present
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT llm_role_monitor_runs_unique UNIQUE (role, ran_at),
    CONSTRAINT llm_role_monitor_runs_role_chk CHECK (role IN ('score','filter','extract_trigger')),
    CONSTRAINT llm_role_monitor_runs_verdict_chk CHECK (verdict IN ('clean','finding','couldnt_run')),
    CONSTRAINT llm_role_monitor_runs_reason_chk CHECK ((verdict = 'couldnt_run') = (reason IS NOT NULL AND length(reason) > 0)),
    CONSTRAINT llm_role_monitor_runs_findings_chk CHECK (jsonb_typeof(findings) = 'array'
        AND ((verdict = 'finding') = (jsonb_array_length(findings) > 0))),
    CONSTRAINT llm_role_monitor_runs_model_chk CHECK (verdict = 'couldnt_run' OR model IS NOT NULL),
    CONSTRAINT llm_role_monitor_runs_counts_chk CHECK ((sample_n IS NULL OR sample_n >= 0)
        AND (sample_total IS NULL OR sample_total >= 0) AND (duration_sec IS NULL OR duration_sec >= 0)),
    CONSTRAINT llm_role_monitor_runs_summary_chk CHECK (length(summary) > 0)
);
CREATE INDEX IF NOT EXISTS llm_role_monitor_runs_role_ran_idx ON public.llm_role_monitor_runs (role, ran_at DESC, id DESC);
ALTER TABLE public.llm_role_monitor_runs ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS "service_role_all_llm_role_monitor_runs" ON public.llm_role_monitor_runs;
CREATE POLICY "service_role_all_llm_role_monitor_runs" ON public.llm_role_monitor_runs
    FOR ALL TO service_role USING (true) WITH CHECK (true);


-- =====================================================================
-- VERIFY (run after the block above; expect: true | 1 | 0)
-- =====================================================================
SELECT
    (SELECT relrowsecurity FROM pg_class WHERE oid = 'public.llm_role_monitor_runs'::regclass) AS rls_on,
    (SELECT count(*) FROM pg_policies WHERE schemaname = 'public' AND tablename = 'llm_role_monitor_runs') AS policies,
    (SELECT count(*) FROM public.llm_role_monitor_runs) AS rows;

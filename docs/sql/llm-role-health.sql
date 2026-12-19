-- =====================================================================
-- DRISHTA -- llm_role_health (LLM-1 Part B item 2, per-role LLM health from cron)
-- Written 2026-12-19 (docs/plans/llm-model-routing.md section 18.2, item 2).
--
-- Purpose: one row per cron lane run per (role, model) that made at least one
-- LLM call, with that run's counts (calls, errors, refusals, cut-off replies,
-- API / no-reply errors, refusal fallbacks, tokens) and the last error text
-- (already API-key-redacted by llm._err_text). 🩺 System Trust → AI models
-- reads the last LLM_HEALTH_WINDOW_DAYS days. Insert-only; a cron lane writes
-- it AFTER its heartbeat, and a missing table or failed write only logs a line,
-- it never changes the lane's exit code or heartbeat.
--
-- Owner runs this manually in the Supabase SQL editor (whole file, once).
-- ALREADY APPLIED by the owner on 2026-12-19 (~15:00 ET; verify returned
-- rls_on true | policies 1 | rows 0); kept here as the record.
-- Idempotent: safe to re-run. RLS stays ON with a service_role policy (never
-- disable it).
-- =====================================================================

CREATE TABLE IF NOT EXISTS public.llm_role_health (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ran_at         TIMESTAMPTZ NOT NULL,          -- the lane run's start clock (ET-aware)
    run_date       DATE        NOT NULL,          -- ET date of ran_at
    lane           TEXT        NOT NULL,          -- premarket | scan | intraday | eod | thesis | maintenance | maintenance-monitor | broker | debrief | monthly
    role           TEXT        NOT NULL,          -- llm role: fast | deep | extract | extract_strong | score | filter | extract_trigger
    model          TEXT        NOT NULL,          -- the model ASKED for (requested_model)
    calls          INTEGER     NOT NULL,
    errors         INTEGER     NOT NULL DEFAULT 0, -- every call with no usable reply
    refused        INTEGER     NOT NULL DEFAULT 0, -- stop_reason = refusal
    cut_off        INTEGER     NOT NULL DEFAULT 0, -- stop_reason = max_tokens (narrative replies still count as ok)
    api_errors     INTEGER     NOT NULL DEFAULT 0, -- no reply at all: exception, timeout, HTTP error, no key
    fell_back      INTEGER     NOT NULL DEFAULT 0, -- a refusal fallback model served the reply
    input_tokens   BIGINT      NOT NULL DEFAULT 0,
    output_tokens  BIGINT      NOT NULL DEFAULT 0,
    last_error     TEXT,                           -- last error text this run (redacted, at most 300 chars)
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT llm_role_health_unique UNIQUE (lane, ran_at, role, model),
    CONSTRAINT llm_role_health_counts_chk CHECK (
        calls > 0 AND errors >= 0 AND errors <= calls
        AND refused >= 0 AND refused <= calls
        AND cut_off >= 0 AND cut_off <= calls
        AND api_errors >= 0 AND api_errors <= calls
        AND fell_back >= 0 AND fell_back <= calls
        AND input_tokens >= 0 AND output_tokens >= 0)
);
CREATE INDEX IF NOT EXISTS llm_role_health_day_idx ON public.llm_role_health (run_date);
ALTER TABLE public.llm_role_health ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS "service_role_all_llm_role_health" ON public.llm_role_health;
CREATE POLICY "service_role_all_llm_role_health" ON public.llm_role_health
    FOR ALL TO service_role USING (true) WITH CHECK (true);


-- =====================================================================
-- VERIFY (run after the block above; expect: true | 1 | 0)
-- =====================================================================
SELECT
    (SELECT relrowsecurity FROM pg_class WHERE oid = 'public.llm_role_health'::regclass) AS rls_on,
    (SELECT count(*) FROM pg_policies WHERE schemaname = 'public' AND tablename = 'llm_role_health') AS policies,
    (SELECT count(*) FROM public.llm_role_health) AS rows;

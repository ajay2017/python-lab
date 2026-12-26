-- =====================================================================
-- DRISHTA -- record which hand wrote each weekly debrief's section 4 and Patterns verdict
-- Written 2026-12-26 (batch 1b C2a, docs/plans/batch-1b-golden-rule-legs.md).
--
-- Purpose: from C2a on, section 4 of the weekly debrief is the APP's "Standing sell
-- decisions" (built from stored data, `stock_analyzer/debrief_standing.py`) and the
-- Patterns section opens with Track Record's verdict. Older debriefs had the AI write
-- "One thing to watch" and the Patterns text, so those rows are not comparable. This
-- column says which hand wrote the row:
--     1    = debrief_standing.SECTIONS_VERSION (the app's standing sell decisions)
--     null = written before this column existed (the AI wrote the sections)
-- No default and no backfill: stored rows are never rewritten. Readers treat null as the
-- old wording and label it "(old wording)".
--
-- Owner applies this manually in the Supabase SQL editor. Idempotent: safe to
-- re-run. No RLS change (the table keeps its service_role policy); never disable RLS.
--
-- HARD ORDERING RULE: apply this ALTER and run the verify query below BEFORE C2a
-- deploys. `db.save_weekly_debrief` has no drop-and-retry, so once C2a sends
-- `decision_sections_version`, a save against a table WITHOUT the column fails: the
-- Sunday debrief row is not saved and the cron lane goes red. Until C2a ships nothing
-- writes the column, so applying it early is harmless.
-- =====================================================================

ALTER TABLE public.weekly_debriefs ADD COLUMN IF NOT EXISTS decision_sections_version INTEGER;

-- Verify (read-only): expect 1 row, data_type = integer, is_nullable = YES.
SELECT column_name, data_type, is_nullable
FROM information_schema.columns
WHERE table_schema = 'public'
  AND table_name = 'weekly_debriefs'
  AND column_name = 'decision_sections_version';

-- Verify (read-only): RLS still on and the service_role policy unchanged.
-- Expect relrowsecurity = true and one policy for {service_role}, cmd ALL.
SELECT c.relrowsecurity, p.polname, p.polcmd,
       array(SELECT rolname FROM pg_roles r WHERE r.oid = ANY(p.polroles)) AS roles
FROM pg_class c
LEFT JOIN pg_policy p ON p.polrelid = c.oid
WHERE c.oid = 'public.weekly_debriefs'::regclass;

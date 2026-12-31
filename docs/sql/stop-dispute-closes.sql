-- =====================================================================
-- DRISHTA -- stop_dispute_closes (DisputeGraceRepeats, S2b day 2)
-- Written 2026-12-30/31 (owner A' 2026-12-30; lane B ESDP adversarial A6: writer column).
-- Spec: c:/tmp/planner_1230/dgr_build_spec.md
--
-- Purpose: the record that lets the SECOND consecutive disputed close be decided. One row per
-- (ticker, close_session, writer): "in the session after close_session, the two price sources
-- put that held name's last close on either side of its stop". Day 2 reads it: when the close
-- before the one now disputed was also recorded, the close the stop rule checks (the Yahoo
-- unadjusted history close) decides; without a row the second close is a fresh watch.
--   close_session  the completed session whose close the two sources put around the stop
--   seen_session   the session in which the app measured it (the next trading day)
--   writer         'app' (the interactive Home page) or 'cron'; which writers the day-2 read
--                  counts is STOP_DISPUTE_DAY2_WRITERS in stock_analyzer/constants.py
--   stop .. validator_label, measured_at: audit trail only; no decision reads them
--
-- Insert-if-absent (first writer wins); the app never updates or deletes a row, and
-- data_maintenance lists the table as protected (never pruned).
--
-- Owner runs this manually in the Supabase SQL editor (whole file, once), BEFORE the commit
-- that ships DisputeGraceRepeats is pushed.
-- ALREADY APPLIED by the owner on 2026-12-31 (verify returned rls_on true | policies 1 |
-- rows 0); kept here as the record.
-- Idempotent: safe to re-run. RLS stays ON with a service_role policy (never disable it).
-- =====================================================================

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

-- ---------------------------------------------------------------------
-- VERIFY (READ-ONLY): expect rls_on true, policies 1, rows 0 on a fresh table.
-- ---------------------------------------------------------------------
SELECT relrowsecurity AS rls_on,
       (SELECT count(*) FROM pg_policies WHERE tablename = 'stop_dispute_closes') AS policies,
       (SELECT count(*) FROM public.stop_dispute_closes) AS rows
FROM pg_class WHERE relname = 'stop_dispute_closes';

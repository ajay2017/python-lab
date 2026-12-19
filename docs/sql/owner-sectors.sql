-- owner_sectors -- SectorSetInApp (docs/bug-register.md row SectorSetInApp;
-- planner 2026-12-18, owner approved Q1-Q12 as recommended).
-- One row per ticker: a sector the OWNER chose for a held (or being-bought)
-- name that is NOT in portfolio.TICKER_SECTORS. Read by one resolver that
-- every reader uses (app and cron lanes). Precedence:
--   curated TICKER_SECTORS -> owner_sectors -> translated provider label
--   -> raw provider label -> "Other".
-- So a row here can never move a curated name: once code curates a ticker,
-- the code wins and 🩺 System Trust ⑦ flags any disagreement (nothing here
-- is deleted automatically).
-- Written only from the app (🩺 System Trust ⑦ setter, 📒 Log Trade prompt).
-- The OWNER applies this in the Supabase SQL editor, BEFORE the build ships.
--
-- The sector CHECK list is the curated vocabulary
-- (stock_analyzer/sector_vocab.py CURATED_SECTORS, 18 labels on 2026-12-19).
-- "Other" and any provider label are refused by the database as well as by
-- the app. If a curated label is ever added or renamed, this CHECK must be
-- re-applied in the same change (a test pins this file's list to
-- CURATED_SECTORS).

CREATE TABLE IF NOT EXISTS owner_sectors (
    ticker            TEXT        PRIMARY KEY
                      CHECK (ticker <> '' AND ticker = upper(btrim(ticker))),
    sector            TEXT        NOT NULL
                      CHECK (sector IN (
                          'AI & Cloud',
                          'AI & Data',
                          'Clean Energy',
                          'Communications',
                          'Consumer Staples & Retail',
                          'Consumer Tech',
                          'Cybersecurity',
                          'Defense',
                          'EV & Auto',
                          'Energy',
                          'Enterprise Tech',
                          'Financials',
                          'Healthcare',
                          'Industrials',
                          'Materials',
                          'Real Estate',
                          'Semiconductors',
                          'Utilities'
                      )),
    provider_sector   TEXT,       -- Yahoo's sector label when set (audit only; never read by a gate)
    provider_industry TEXT,       -- Yahoo's industry label when set (audit only)
    suggested_sector  TEXT,       -- the pre-filled suggestion shown, NULL = none was offered
    set_via           TEXT        NOT NULL
                      CHECK (set_via IN ('system_trust', 'log_trade')),
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE owner_sectors ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS "Allow all (service role)" ON public.owner_sectors;
CREATE POLICY "Allow all (service role)" ON public.owner_sectors
    FOR ALL TO service_role USING (true) WITH CHECK (true);

-- Verify (expect: relrowsecurity = true, 1 policy row, service_role can insert,
-- 0 rows before the first set):
SELECT relname, relrowsecurity FROM pg_class WHERE relname = 'owner_sectors';
SELECT policyname, roles, cmd FROM pg_policies WHERE tablename = 'owner_sectors';
SELECT has_table_privilege('service_role', 'public.owner_sectors', 'INSERT') AS service_role_can_insert;
SELECT COUNT(*) AS owner_sectors_rows FROM owner_sectors;

-- Optional guard check (expect: ERROR, new row violates check constraint;
-- nothing is written). Run it alone if you want to see the guard work:
-- INSERT INTO owner_sectors (ticker, sector, set_via) VALUES ('TEST', 'Other', 'system_trust');

-- Rollback (only if this must be undone before the build ships; the app
-- does not read the table until then):
-- DROP TABLE IF EXISTS owner_sectors;

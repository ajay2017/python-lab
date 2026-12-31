-- =====================================================================
-- App-value test readout (T1 / P): owner CSV export (READ-ONLY)
-- Readout: scripts/app_value_readout.py over stock_analyzer/app_value_readout.py
-- (plan docs/plans/app-value-test.md, frozen 2026-12-31; every value and pinned choice P1 to P16
-- is fixed before any data is seen and never moved after).
--
-- The owner runs each numbered query ALONE in the Supabase SQL editor and
-- downloads its result as CSV into one folder, with exactly these names:
--   1 -> account_snapshots.csv   2 -> account_flows.csv   3 -> income_events.csv
--   4 -> trades.csv              5 -> exit_signals.csv    6 -> rec_events.csv
-- Then runs the matching count queries (1c to 6c) and passes the six numbers
-- to the script as
--   --expect snapshots=N,flows=N,income=N,trades=N,signals=N,events=N
-- (mandatory: a capped or partial download aborts the run instead of reading
-- as fewer rows).
--
-- Nothing here writes. Timestamps are emitted as UTC ISO-8601 with microseconds
-- and a trailing Z, so pandas parses them and trade_time.normalize_traded_at's
-- midnight / microsecond fingerprints survive.
-- Query 2 exports amount as text so a Postgres NaN stays visible (the script
-- aborts on an unreadable flow row). Query 3 exports ALL income events, because
-- the interest-coverage rule reads the whole canonical list.
-- Query 4 exports `notes` ON PURPOSE: trade_time.normalize_traded_at's
-- import-provenance test reads it, and re-encoding its marker list in SQL
-- would drift. The script never prints it. This is a deliberate exception to
-- the "no free text" precedent of readonly-etf-up-day-export.sql.
-- If `fill_time_typed` does not exist in the trades table, drop it from query 4;
-- the script backfills None, as db.py does.
-- Queries 5 and 6 start at 2026-09-01: the window base (2026-09-10) minus more
-- than the 5-day signal window.
-- When: on or after each read date (2027-02-15, 2027-06-30). A run before
-- 2027-02-15 is a PRE-READ CHECK: it prints coverage only, no figure and no decision.
-- =====================================================================

-- 1 -> account_snapshots.csv  (every row; the script applies the window)
SELECT snapshot_date, gross_book, cash_balance, net_equity, leverage,
       to_char(cash_as_of  AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS cash_as_of,
       journal_max_trade_id, book_positions::text AS book_positions,
       original_gross_book,
       to_char(repaired_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS repaired_at
FROM account_daily_snapshots ORDER BY snapshot_date;

-- 1c.
SELECT count(*) AS snapshots FROM account_daily_snapshots;

-- 2 -> account_flows.csv  (no note column)
SELECT id, flow_date, flow_type, amount::text AS amount
FROM account_flows ORDER BY flow_date, id;

-- 2c.
SELECT count(*) AS flows FROM account_flows;

-- 3 -> income_events.csv  (all rows: the coverage rule reads the whole canonical list)
SELECT id, snaptrade_txn_id, event_type, raw_code, ticker, amount::text AS amount, event_date
FROM snaptrade_income_events ORDER BY event_date, id;

-- 3c.
SELECT count(*) AS income FROM snaptrade_income_events;

-- 4 -> trades.csv  (the whole journal: masking replays from the first trade)
SELECT id, ticker, action, shares, price,
       to_char(traded_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS traded_at,
       broker_txn_id, fill_time_typed, trigger_type, notes
FROM trades ORDER BY traded_at, id;

-- 4c.
SELECT count(*) AS trades FROM trades;

-- 5 -> exit_signals.csv
SELECT ticker, signal_type, signal_date FROM exit_signals
WHERE signal_type IN ('EXIT','TRIM','RISK_OFF') AND signal_date >= DATE '2026-09-01'
ORDER BY signal_date, ticker;

-- 5c.
SELECT count(*) AS signals FROM exit_signals
WHERE signal_type IN ('EXIT','TRIM','RISK_OFF') AND signal_date >= DATE '2026-09-01';

-- 6 -> rec_events.csv
SELECT rec_type, ticker, fired_date FROM rec_events
WHERE rec_type IN ('rebal_trim','beta_trim','conc_trim') AND fired_date >= DATE '2026-09-01'
ORDER BY fired_date, ticker;

-- 6c.
SELECT count(*) AS events FROM rec_events
WHERE rec_type IN ('rebal_trim','beta_trim','conc_trim') AND fired_date >= DATE '2026-09-01';

-- =====================================================================
-- G-41 fund up-day shadow readout: owner CSV export (READ-ONLY)
-- Readout: scripts/etf_up_day_readout.py over stock_analyzer/etf_up_day_readout.py
-- (rule and values pre-registered 2026-12-29, never moved after data is seen).
--
-- The owner runs each numbered query ALONE in the Supabase SQL editor and
-- downloads its result as CSV into one folder, with exactly these names:
--   1 -> g41_rows.csv     2 -> grow_picks.csv     3 -> etf_registry.csv
-- Then runs the matching count queries (1c / 2c) and passes the two numbers
-- to the script as  --expect g41=N,picks=N
-- (mandatory: a capped or partial download aborts the run instead of reading
-- as fewer rows). Query 3 is one row and has no count.
--
-- Nothing here writes. No notes or free text are exported: only the columns
-- the readout reads.
-- When: on or after each read date (2027-02-15, 2027-06-30; sunset 2027-12-31).
-- A run before 2027-02-15 is a PRE-READ CHECK: it confirms rows and prices
-- and prints no verdict.
-- =====================================================================

-- 1. Every G-41 shadow row (fund rows and the __MARKET__ marker). The 10:45 ET
--    filter, the source / lane filter and the one-fund-per-session collapse are
--    applied by the script, never here.
SELECT id, rec_date, ticker, gate_id, source, lane, tone, composite_score,
       gate_value, gate_threshold, suppressed_at
FROM gate_suppressions
WHERE gate_id = 'G-41'
ORDER BY rec_date, ticker;

-- 1c.
SELECT count(*) AS g41 FROM gate_suppressions WHERE gate_id = 'G-41';

-- 2. Every Grow new pick since the shadow began (2026-12-29). Every new pick is
--    exported, not only asset_type 'etf': legacy NULL typing is matched to the
--    fund by ticker in the script (it reports how many matches are not typed 'etf').
SELECT ticker, rec_date, rec_type, asset_type
FROM recommendations
WHERE rec_type = 'new_pick' AND rec_date >= DATE '2026-12-29'
ORDER BY rec_date, ticker;

-- 2c.
SELECT count(*) AS picks FROM recommendations
WHERE rec_type = 'new_pick' AND rec_date >= DATE '2026-12-29';

-- 3. The fund registry as it stands TODAY ({group: [tickers]}). It is used only
--    for the reported "same-group fund" line, never for the verdict (a group
--    edited since a session would shift that line, not the verdict).
SELECT name, payload::text AS payload, as_of
FROM reference_tables
WHERE name = 'etf_registry';

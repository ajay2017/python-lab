-- =====================================================================
-- ExitSignalFlicker readout: owner CSV export (READ-ONLY)
-- Plan: docs/plans/exit-signal-flicker.md (pre-registered 2026-12-16).
--
-- The owner runs each numbered query ALONE in the Supabase SQL editor and
-- downloads its result as CSV into one folder, with exactly these names:
--   1 -> sightings.csv     2 -> exit_signals.csv     3 -> trades.csv
-- Then runs the matching count query (1c / 2c / 3c) and passes the three
-- numbers to the script as  --expect sightings=N,signals=N,trades=N
-- (mandatory for a counted read: a capped or partial download aborts the run
-- instead of reading as fewer rows).
--
-- Nothing here writes. No notes or free text are exported: only the columns
-- the replay reads (exit_advisor inputs come from Yahoo prices, not from here).
-- When: ~2026-12-22 (validate-only run) and on/after each counted-read date.
-- =====================================================================

-- 1. Every held-name tier sighting since the capture began (2026-12-11).
SELECT id, seen_at, session_date, phase, price_session, source, ticker,
       assessed, tier, risk_off, price, price_cached, dd_from_peak_pct, basis
FROM exit_tier_sightings
ORDER BY seen_at, ticker;

-- 1c.
SELECT count(*) AS sightings FROM exit_tier_sightings;

-- 2. Recorded deterioration / risk-off signals since the cron capture began
--    (2026-07-21). Rows before 2026-11-01 are informational only (finding #29).
SELECT id, ticker, signal_date, signal_type, price_at_signal, dd_from_peak_pct,
       pnl_pct, below_ma_count, rel_strength, surfaced_at
FROM exit_signals
WHERE signal_date >= DATE '2026-07-01'
ORDER BY signal_date, ticker, signal_type;

-- 2c.
SELECT count(*) AS signals FROM exit_signals WHERE signal_date >= DATE '2026-07-01';

-- 3. The trade journal, only the columns the position replay reads
--    (db.recalculate_from_trades, tax_advisor._build_open_lots, trade_day.et_day).
SELECT id, ticker, action, shares, price, traded_at, asset_type
FROM trades
ORDER BY traded_at, id;

-- 3c.
SELECT count(*) AS trades FROM trades;

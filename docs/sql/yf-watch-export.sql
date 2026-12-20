-- =====================================================================
-- DRISHTA -- yf_watch_hourly export (YfBatchDropsTicker step 2 read)
-- Written 2026-12-19 (docs/plans/yf-batch-drops.md "C3 AMENDMENT").
--
-- Purpose: one read-only SELECT of every yf_watch_hourly row since a date, for the
-- pre-registered step-3 read on or after Fri 2027-01-08. Run it in the Supabase SQL
-- editor, then use "Download CSV" on the result and pass the file to:
--     python scripts/yf_drop_readout.py <the-downloaded.csv>
--
-- (Needs the AMENDMENT B2 columns from docs/sql/yf-watch-hourly.sql.)
-- BEFORE RUNNING: edit the date literal on the WHERE line below (the first day of
-- the measurement; the DDL was applied before the C3 push, so use that day, e.g.
-- '2026-12-21'). Read-only: changes nothing.
-- =====================================================================

SELECT
    hour_label, hour_start, service, proc_started_at, site,
    calls, raised, batch_empty, tickers_req, absent, all_nan, stale,
    drop_calls, isolated_calls, outage_calls, inflight_max, dropped_tickers,
    isolated_sets, eligible_calls
FROM public.yf_watch_hourly
WHERE hour_start >= '2026-12-21'::timestamptz   -- <== EDIT THIS DATE
ORDER BY hour_start, site;

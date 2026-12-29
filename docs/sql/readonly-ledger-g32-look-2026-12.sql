-- =====================================================================
-- READ-ONLY. Gate Suppression Ledger look + G-32 shadow readout (2026-12).
-- Nothing here writes. Run each numbered query ALONE in the Supabase SQL
-- editor. Written 2026-12-17; can be run any day (no date is hard-coded
-- except the population-event split dates below).
--
-- The third piece of the ~12-22 sitting is separate on purpose:
--   docs/sql/readonly-exit-flicker-export.sql  (three CSVs with fixed names
--   for scripts/exit_flicker_readout.py; pre-registered, don't merge it here).
--
-- PART A  Gate Suppression Ledger (docs/plans/gate-suppression-ledger.md).
--   The 🛑 The Road Not Taken page is the authoritative readout (trading-day
--   horizon GATE_LEDGER_HORIZON_TRADING_DAYS = 30; floors GATE_LEDGER_MIN_CALLS
--   = 8, GATE_LEDGER_FIRM_CALLS = 15, GATE_LEDGER_MIN_TICKERS = 5). These
--   queries only show capture health and counts behind the page.
--   "Matured" below is an APPROXIMATION (rec_date at least 45 calendar days ago).
--
-- PART B  G-32 shadow (docs/plans/grow-today-rr-gate.md, table g32_shadow,
--   DDL docs/architecture.md §6.51). Measure-only R:R of every Grow Today
--   pick / add / overflow name per scan day. B2 is downloaded as CSV
--   (g32_shadow.csv): the lead prices the forward returns from Yahoo locally
--   (read-only), as in the 2026-10-23 dry-run outcome analysis.
--   Population events (criteria unchanged): 2026-11-26 (beta gate) and
--   2026-11-27 (no calls on tone-unread / pre-open / closed-day builds);
--   B1 splits counts there.
-- =====================================================================

-- A1. Per gate / source / counterfactual: rows, calls (one per ticker +
--     rec_date), tickers, first / last date, approx-matured calls.
select gate_id,
       source,
       counterfactual,
       count(*)                                              as rows,
       count(distinct (ticker, rec_date))                    as calls,
       count(distinct ticker)                                as tickers,
       min(rec_date)                                         as first_date,
       max(rec_date)                                         as last_date,
       count(distinct (ticker, rec_date))
         filter (where rec_date <= current_date - 45)        as calls_matured_approx
from public.gate_suppressions
group by gate_id, source, counterfactual
order by gate_id, source, counterfactual;

-- A2. Has G-20's counterfactual = true (binding) row ever been observed?
select rec_date, ticker, source, lane, tone, composite_score, gate_value, gate_threshold
from public.gate_suppressions
where gate_id = 'G-20' and counterfactual is true
order by rec_date desc
limit 20;

-- A3. Is capture still alive? Rows per source over the last 14 days.
-- Since 2026-12-29 (03f26e30) the cron also writes G-41 shadow rows (lane 'shadow', a fund count
-- plus one __MARKET__ marker per session); they are not suppressions, so they are left out here.
select rec_date, source, count(*) as rows, count(distinct gate_id) as gates
from public.gate_suppressions
where rec_date >= current_date - 14 and lane is distinct from 'shadow'
group by rec_date, source
order by rec_date desc, source;

-- B1. G-32 shadow summary: per lane / R:R state / population period.
select lane,
       rr_state,
       case when rec_date < date '2026-11-26' then '1: before 11-26'
            when rec_date = date '2026-11-26' then '2: 11-26'
            else '3: from 11-27' end                         as period,
       count(*)                                              as rows,
       count(distinct ticker)                                as tickers,
       count(distinct rec_date)                              as days,
       min(rec_date)                                         as first_date,
       max(rec_date)                                         as last_date,
       round(avg(rr), 2)                                     as avg_rr
from public.g32_shadow
group by lane, rr_state, period
order by lane, rr_state, period;

-- B2. Every shadow row (download as g32_shadow.csv).
select id, rec_date, lane, ticker, source, entry, stop, base, base_source,
       rr, rr_state, lane_entry, lane_stop, rr_lane, composite, is_mover,
       asset_type, rr_min, captured_at
from public.g32_shadow
order by rec_date, lane, ticker;

-- B2c. Row count for B2 (the CSV must have exactly this many rows).
select count(*) as g32_rows from public.g32_shadow;

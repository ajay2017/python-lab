-- =====================================================================
-- DRISHTA — Robinhood fill time on pending imports (bug register
-- OvernightFillSession), R7J DDL. Written 2026-12-13
-- (docs/plans/r7j-overnight-fill.md).
--
-- Purpose: store Robinhood's own fill time (SnapTrade orders `time_executed`)
-- for each synced fill, so the app can date a fill by when it filled rather than
-- by when the order was placed. `trade_date` is unchanged: it stays the ET date of
-- the order PLACEMENT. NULL means the fill time is unknown (orders read failed, no
-- exact order match, or a row synced before this column existed); those rows keep
-- the order-time fallback rule.
--
-- Owner applies this manually in the Supabase SQL editor, BEFORE R7J chunk C2
-- (the cron that writes the column) deploys. Idempotent: safe to re-run. Adds one
-- nullable column; no existing row changes; no RLS change (the table keeps its
-- service_role policy). Until it is applied, the app and the cron run exactly as
-- today (fill times are simply not stored).
-- =====================================================================

alter table public.snaptrade_pending_imports
    add column if not exists executed_at timestamptz;

comment on column public.snaptrade_pending_imports.executed_at is
    'Robinhood fill time (SnapTrade orders time_executed), UTC. NULL = unknown; trade_date stays the order PLACEMENT ET date.';

-- Verify: expect 1 row (executed_at, timestamp with time zone, YES).
select column_name, data_type, is_nullable
from information_schema.columns
where table_schema = 'public'
  and table_name = 'snaptrade_pending_imports'
  and column_name = 'executed_at';

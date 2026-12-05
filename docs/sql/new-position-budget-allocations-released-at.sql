-- new_position_budget_allocations.released_at -- BuyWindowSplit Part 1b
-- ("Not buying today", owner release R3; docs/plans/one-buy-window.md, "1b. Owner
-- release"). One nullable column: when the owner tapped "Not buying today" on an
-- emailed size, that allocation stops counting against today's budget. NULL = not
-- released (every existing row). Additive and backward-compatible; RLS unchanged
-- (the table keeps its "Allow all (service role)" policy).
--
-- The OWNER applies this in the Supabase SQL editor BEFORE the 1b code deploys:
-- 1b reads released_at, and deploying first would make that read fail and withhold
-- every size for the day (fails closed, but a bad day).

ALTER TABLE public.new_position_budget_allocations
    ADD COLUMN IF NOT EXISTS released_at TIMESTAMPTZ NULL;

-- Verify (expect: one row, data_type "timestamp with time zone", is_nullable YES;
-- RLS still true with 1 policy; every existing row released_at NULL):
SELECT column_name, data_type, is_nullable
FROM information_schema.columns
WHERE table_schema = 'public'
  AND table_name = 'new_position_budget_allocations'
  AND column_name = 'released_at';
SELECT relname, relrowsecurity FROM pg_class WHERE relname = 'new_position_budget_allocations';
SELECT policyname, roles, cmd FROM pg_policies WHERE tablename = 'new_position_budget_allocations';
SELECT COUNT(*) AS rows_total, COUNT(released_at) AS rows_released
FROM public.new_position_budget_allocations;

-- new_position_budget_allocations: room stamps -- ClusterWeightUncapped C5b + SectorCapPreTradeOnly
-- (docs/plans/c5-group-sector-room-spec.md, owner OQ1 2026-12-24). When an emailed size is
-- written, the row records the sector and the correlated group the buy was decided under, so
-- the post-trade sector and group rooms can charge today's unbought emailed sizes to the right
-- buckets. A row without stamps (every row written before C5b) is charged worst case: against
-- every group room, and against every sector room when its sector can't be read from the
-- curated map. Additive and backward-compatible; RLS unchanged (the table keeps its "Allow all
-- (service role)" policy).
--
--   sector         TEXT NULL     the buy's sector; NULL = not recorded (legacy row or unreadable)
--   sector_exempt  BOOLEAN NULL  TRUE = no sector room applies (an ETF, or an add to an
--                                 unclassified holding); NULL = not recorded
--   group_set      JSONB NULL    sorted list of the held tickers the buy joins; [] = joins no held
--                                 group; NULL = not recorded / unreadable (JSONB keeps [] and NULL
--                                 apart through the Supabase client)
--   sizing_version INT NULL      daily_budget.BUDGET_SIZING_VERSION at write time (DoD #8: tells
--                                 rows written under the room regime from older ones)
--
-- The OWNER applies this in the Supabase SQL editor BEFORE the C5b code deploys.

ALTER TABLE public.new_position_budget_allocations
    ADD COLUMN IF NOT EXISTS sector         TEXT    NULL,
    ADD COLUMN IF NOT EXISTS sector_exempt  BOOLEAN NULL,
    ADD COLUMN IF NOT EXISTS group_set      JSONB   NULL,
    ADD COLUMN IF NOT EXISTS sizing_version INT     NULL;

-- Verify (expect: four rows, data types text / boolean / jsonb / integer, all is_nullable YES;
-- RLS still true with 1 policy; every existing row has all four NULL):
SELECT column_name, data_type, is_nullable
FROM information_schema.columns
WHERE table_schema = 'public'
  AND table_name = 'new_position_budget_allocations'
  AND column_name IN ('sector', 'sector_exempt', 'group_set', 'sizing_version')
ORDER BY column_name;
SELECT relname, relrowsecurity FROM pg_class WHERE relname = 'new_position_budget_allocations';
SELECT policyname, roles, cmd FROM pg_policies WHERE tablename = 'new_position_budget_allocations';
SELECT COUNT(*) AS rows_total, COUNT(sector) AS with_sector, COUNT(sector_exempt) AS with_exempt,
       COUNT(group_set) AS with_group, COUNT(sizing_version) AS with_version
FROM public.new_position_budget_allocations;

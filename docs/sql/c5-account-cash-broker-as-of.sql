-- C5-2 (docs/plans/c5-frozen-cash.md). Apply AFTER C5-2a deploys, outside the 11:15 / 16:15 ET broker runs.
BEGIN;
ALTER TABLE public.account_cash ADD COLUMN IF NOT EXISTS broker_as_of timestamptz;
-- the existing broker row reads "current" until the next sync writes a real stamp
UPDATE public.account_cash SET broker_as_of = updated_at
 WHERE id = 1 AND broker_as_of IS NULL AND btrim(note) = 'Synced via SnapTrade (Robinhood)';
COMMIT;
NOTIFY pgrst, 'reload schema';
-- Check: SELECT updated_at, broker_as_of, note FROM public.account_cash;

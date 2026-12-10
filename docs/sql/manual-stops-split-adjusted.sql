-- R5 C9c (ManualStopSplit): record which split a manual stop has been adjusted for.
-- Plan: docs/plans/r5-c9-manual-stop-split.md. Owner decision 2026-12-09 (Q2): run once,
-- before C9c deploys. Additive only: the app's loader selects *, so it works before and
-- after this runs. RLS is unchanged (the FOR ALL TO service_role policy covers new columns).
alter table public.manual_stops
  add column if not exists split_adjusted_through date,
  add column if not exists split_adjusted_from numeric
    check (split_adjusted_from is null or split_adjusted_from > 0);
comment on column public.manual_stops.split_adjusted_through is
  'ET ex-date of the latest split stop_price was adjusted for; units are as of the later of this and set_at''s ET date.';
comment on column public.manual_stops.split_adjusted_from is 'stop_price before the latest split adjustment (audit).';
notify pgrst, 'reload schema';

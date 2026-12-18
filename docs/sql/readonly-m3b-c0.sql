-- =====================================================================
-- READ-ONLY. M3b C0 probe: TJDate Phase 2 v1 (docs/plans/m3-history.md §5).
-- Nothing here writes. Run each numbered query ALONE in the Supabase SQL
-- editor and screenshot or paste the result. Written 2026-12-18; can be run
-- any day (windows are relative to current_date, which is the database's UTC
-- date, so a run after 19:00 ET reads one day further on: harmless here).
--
-- What C0 decides (plan §0 and Q8):
--   (a) how many recent Robinhood fills carry the real fill time
--       (snaptrade_pending_imports.executed_at). v1 one-click covers only
--       REDATE_FILLED / SPLIT_FILLED (journal_broker_match.py:86-87); a fill
--       with only a placement time stays display-only.
--   (b) whether any account_daily_snapshots row inside the 35-day repair
--       lookback (ACCOUNT_SNAPSHOT_REPAIR_LOOKBACK_DAYS = 35) is a legacy row
--       (NULL journal_max_trade_id or book_positions). A correction whose span
--       crosses such a row is blocked.
--   (c) the held_stop_carry rows. A correction re-keys a carry only when the
--       avg cost is equal to the cent, else it is blocked.
--   (d) NOT SQL: a screenshot of 💰 Account → 🧾 Journal vs Robinhood (any new
--       mismatch since the 2026-12-10 journal fixes?).
-- If (a) shows few real fill times and (d) shows no new mismatch, deferring
-- B2 / B3 (the DDL function and the UI) is a fair owner call; B1 can still ship.
-- =====================================================================

-- A1. Fills from the last 35 days, by status: how many have Robinhood's fill
--     time, and how many are not linked to a journal row. v1 never corrects a
--     linked row, so "unlinked_with_fill_time" is the one-click population.
select p.status,
       count(*)                                                       as fills,
       count(p.executed_at)                                           as with_fill_time,
       count(*) - count(p.executed_at)                                as placement_time_only,
       count(*) filter (where t.id is null)                           as unlinked,
       count(*) filter (where t.id is null and p.executed_at is not null)
                                                                      as unlinked_with_fill_time,
       min(p.trade_date)                                              as first_trade_date,
       max(p.trade_date)                                              as last_trade_date
from public.snaptrade_pending_imports p
left join public.trades t on t.broker_txn_id = p.snaptrade_txn_id
where p.trade_date >= current_date - 35
group by p.status
order by p.status;

-- A2. The same 35 days, per fill: placement date vs fill time (ET), so an
--     overnight or next-session fill is visible. Unlinked rows first.
select p.id,
       p.status,
       p.ticker,
       p.action,
       p.shares,
       p.price,
       p.trade_date                                                   as placed_et_date,
       to_char(p.executed_at at time zone 'America/New_York',
               'YYYY-MM-DD HH24:MI')                                  as filled_et,
       (p.executed_at at time zone 'America/New_York')::date
         <> p.trade_date                                              as fill_date_differs,
       t.id                                                           as journal_trade_id
from public.snaptrade_pending_imports p
left join public.trades t on t.broker_txn_id = p.snaptrade_txn_id
where p.trade_date >= current_date - 35
order by (t.id is not null), p.trade_date desc, p.ticker, p.id;

-- B1. Account rows from the last 40 days: provenance present? (legacy = NULL
--     journal_max_trade_id or book_positions). Expect no legacy rows after
--     2026-11-02 (C4 shipped); any 'LEGACY' line inside the window matters.
select snapshot_date,
       case when journal_max_trade_id is null or book_positions is null
            then 'LEGACY' else 'ok' end                               as provenance,
       journal_max_trade_id,
       book_positions is null                                         as no_book,
       repaired_at,
       original_gross_book,
       gross_book,
       cash_as_of
from public.account_daily_snapshots
where snapshot_date >= current_date - 40
order by snapshot_date desc;

-- C1. Every carried held stop (one row per held ticker).
select ticker,
       as_of,
       stop,
       stop_set_on,
       source_basis,
       binding,
       avg_cost,
       journal_buy_count,
       journal_buy_max_id,
       ref_session,
       written_at
from public.held_stop_carry
order by ticker;

-- D. Not SQL: in the app, 💰 Account → 🧾 Journal vs Robinhood. Screenshot the
--    whole section (summary line plus any items).

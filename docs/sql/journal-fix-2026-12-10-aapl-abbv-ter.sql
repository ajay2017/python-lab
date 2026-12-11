-- =====================================================================
-- DRISHTA — one-off journal correction: AAPL #523 to its real day and price,
-- two more SELL prices, three links
-- Written 2026-12-10 (docs/bug-register.md row TJDate; R6). Source: the
-- owner's 🧾 Journal vs Robinhood screenshot of 2026-12-10 (A5 of
-- docs/plans/r6-history-rows.md) and the owner's confirmation the same
-- evening: "AAPL was sold on Dec 3 at $345". An Opus planner risk check the
-- same evening chose ONE reviewed SQL over the app's Log + Delete path (the
-- app logs the new row first, so the Dec 4+ account rows' journal_max_trade_id
-- moves past it, and a deletion alone never triggers a repair; it would also
-- lose #523's owner-written fields). The planner sketched DELETE + INSERT; the
-- lead chose an in-place UPDATE instead (next paragraph).
-- Opus review 2026-12-10: SHIP, 0 blocking (agreed the in-place UPDATE: a new
-- id would touch AAPL on every row since 12-03 and drop #523's id-keyed links);
-- its non-blocking items applied: step g's full log line, Mon-Thu runs, the
-- running oversell check (guard 8), minute-level order-time compare (guard 3),
-- the residuals below, step e against step a's table, STEP 0d's
-- original_gross_book, the UNDO's re-Rebuild.
--
-- Why:
--   AAPL #523  journal SELL 4 @ 349.00 on Fri 12-04 (ET). Robinhood: SELL 4
--              @ 345.00 on Thu 12-03 (one record, shown "already logged").
--              The journal is a day late AND 4.00 a share high.
--   ABBV #521  journal SELL 3 @ 286.47 on 12-03. Robinhood: 285.50.
--   TER  #499  journal SELL 6 @ 225.27 on 11-17. Robinhood: 225.55.
--   Net realized P&L effect: AAPL -16.00, ABBV -2.91, TER +1.68.
--   The Dec 3 account row (account_daily_snapshots) was written with
--   journal_max_trade_id 522 and cash read at 16:19 ET; its book holds AAPL
--   4 @ close 346.85, but Robinhood had already sold them, so that day's
--   gross book and net equity read about 1,387.40 (4 x 346.85) high.
--
-- Why AAPL is an in-place UPDATE (not the 11-11 DELETE + INSERT pattern):
--   the nightly account-row repair (account_snapshot_repair, EOD lane) counts
--   a trade as "late" for a past row only by id > journal_max_trade_id AND
--   traded_at <= cash_as_of. #523's id is ALREADY above the Dec 3 row's 522,
--   so moving its time to the 12-03 fill makes it late there: stored 4 plus
--   the late -4 equals the journal's 0, a "late full exit", and AAPL leaves
--   the Dec 3 book (gross 1,387.40 lower). The 12-04 row was written with
--   journal_max_trade_id 530 (later rows with higher ids), so #523 is not late
--   for any of them, and their stored AAPL (none) equals the journal's either
--   way. (11-11 needed new ids because the moved row's id was BELOW the
--   target row's max id.) The UPDATE keeps the id, idempotency_key and every owner-written field, so
--   nothing has to be copied. Guard 8 checks the account rows after the change
--   and rolls back otherwise. Price changes don't touch account rows (they
--   value shares at the close).
--
-- Residuals, accepted (nothing repairs them): the 12-03 portfolio_risk_snapshots
-- row, and any rec_events / held-stop rows written on 12-03, still count AAPL.
-- Between the DO block and the next repair run, 📊 Reports and the Weekly
-- Debrief list 12-03 as "left out" (stale_details has no lookback): expected,
-- not a fault; it clears once the repair applies.
--
-- What the DO block does (any failed check rolls the whole block back):
--   (v_fill = Robinhood's "Filled" time, 12-03 10:56 ET, owner 12-10.)
--   1. #523 / #521 / #499 still hold exactly the values above, unlinked;
--   2. exactly one Robinhood AAPL SELL 4 record on 12-03 (price within a cent
--      of 345.00), exactly one ABBV SELL record on 12-03 (3 shares, 285.50),
--      exactly one TER SELL record on 11-17 (6 shares, 225.55); none of the
--      three ids is on a trade already (a re-run refuses here or at 1);
--   3. v_fill is on 12-03 ET, not before the minute of Robinhood's order, not at
--      exactly midnight UTC; #521 / #499 aren't at midnight UTC either (a
--      linked midnight time is re-anchored to 16:00 ET, moving its ET date);
--   4. the Dec 3 account row has provenance, a book holding AAPL 4, a stored
--      close on every other position, a stored maintenance rate (cash known),
--      and NO trade late for it today (else the repair could refuse the row);
--   5. no AAPL SPLIT row; 6. no account row whose cutoff is at or after
--      v_fill has provenance but no book (a "no_book" refusal);
--   7. makes the change: all three take Robinhood's price and link; #523 also
--      moves to v_fill with fill_time_typed = true. Shares unchanged. The
--      three SELLs' stored realized P&L is stale until the app's Rebuild;
--   8. then: no account row other than 12-03 reads AAPL-stale, and on 12-03
--      the stored AAPL plus the late AAPL trades equal the journal (the
--      repair applies, never "unexplained"), and AAPL's running total never
--      goes below zero up to the 12-03 cutoff (the app refuses an oversell).
--
-- OWNER STEPS, in order. Run MONDAY to THURSDAY between 18:00 and 23:00 ET
-- (after that day's 16:30 EOD; the next day's EOD repairs 12-03. On a Friday
-- the Sunday debrief's repair step would run first instead; for the same
-- reason not on 12-24 or 12-31, the evenings before a market holiday). Deadline: by the
-- evening of 2027-01-06 (ACCOUNT_SNAPSHOT_REPAIR_LOOKBACK_DAYS 35 from 12-03);
-- best before 12-22 (TER leaves the matcher's 35-day lookback).
-- The Supabase SQL editor shows only the LAST statement's result when
-- several run at once, so run each step alone.
--   a. In 📒 Trade Journal, open "⚠️ Fix drift between trades and holdings",
--      click "Run rebuild now" (preview only, writes nothing), note any SELL
--      corrections it already lists AND the "Recomputed holdings" table's avg
--      cost per ticker (a screenshot is fine), then Cancel. If #523, #521 or
--      #499 is already listed, or any warning names AAPL, stop and tell the
--      lead.
--   b. Run STEP 0, 0b, 0c and 0d, each alone; SAVE all four (STEP 0 is the
--      undo record). Check each against its expectation; anything else:
--      stop and tell the lead.
--   c. Highlight the DO block and Run (expect "APPLIED: ...").
--   d. Run VERIFY 1 alone.
--   e. Repeat step a's preview, then check, BEFORE "✅ Apply rebuild":
--        - beyond whatever step a showed, exactly THREE new SELL corrections:
--          #523 AAPL realized 16.00 lower, #521 ABBV 2.91 lower, #499 TER
--          1.68 higher (each to within a cent; basis equal to STEP 0's
--          cost_basis to the cent: a SELL's price and a move between two
--          days with no AAPL BUY in between can't change average cost);
--        - no Removed, Added or Shares-changed lines;
--        - the "Recomputed holdings" table's avg cost for EVERY ticker equals
--          step a's to the cent.
--      If anything else appears, Cancel and tell the lead. Otherwise
--      "✅ Apply rebuild".
--   f. Run VERIFY 2 alone.
--   g. After the NEXT EOD run (16:30 ET the next weekday), the cron-eod log's
--      line should read "account_snapshot_repair: checked … · applied
--      2026-12-03 (gross <old> -> <old - 1,387.40>, trades to #523) · refused
--      <the same count as the previous night's line> · snapshot rows applied
--      2026-12-03 (snapshot rows: 2026-12-03 -AAPL)". If any other date is
--      applied, or another ticker appears in the snapshot-rows part, tell the
--      lead. Then run VERIFY 3 alone.
--   Note: Weekly Debrief / Monthly report text already generated keeps the
--   old figures until regenerated; Tax, Performance Review and Self Track
--   Record read trades live (Self Track Record now sees the AAPL sale on
--   12-03, not 12-04).
-- =====================================================================


-- STEP 0 (read-only; run alone and SAVE: the undo record, every column).
-- Expect 3 rows: 499 TER SELL 6 @ 225.27 (ET 11-17), 521 ABBV SELL 3 @ 286.47
-- (ET 12-03), 523 AAPL SELL 4 @ 349.00 (ET 12-04); broker_txn_id NULL on all.
select *, traded_at at time zone 'America/New_York' as et_time
  from public.trades where id in (499, 521, 523) order by id;


-- STEP 0b (read-only; run alone and SAVE): Robinhood's records. Expect one
-- AAPL SELL 4 @ 345.00 on 12-03 (maybe also a separate 1-share AAPL SELL:
-- fine), one ABBV SELL 3 @ 285.50 on 12-03, one TER SELL 6 @ 225.55 on 11-17;
-- on_trade 0 on all three; status 'dismissed' or 'logged' (if 'pending',
-- tell the lead). rh_order_et is Robinhood's ORDER time, not the fill.
select p.snaptrade_txn_id, p.ticker, p.action, p.shares, p.price,
       p.raw_json->>'price' as raw_price, p.trade_date, p.status,
       (p.raw_json->>'trade_date')::timestamptz at time zone 'America/New_York' as rh_order_et,
       (select count(*) from public.trades t
         where t.broker_txn_id = p.snaptrade_txn_id) as on_trade
  from public.snaptrade_pending_imports p
 where upper(p.action) = 'SELL'
   and ((upper(p.ticker) = 'AAPL' and p.trade_date between date '2026-12-01' and date '2026-12-05')
     or (upper(p.ticker) = 'ABBV' and p.trade_date = date '2026-12-03')
     or (upper(p.ticker) = 'TER'  and p.trade_date = date '2026-11-17'))
 order by p.ticker, p.trade_date, p.shares;


-- STEP 0c (read-only; run alone and SAVE: the before-picture of everything
-- the app's Rebuild can rewrite: every holding, every SELL's stored cost
-- basis / realized P&L).
select 'H' as k, ticker, shares, avg_cost, asset_type,
       null::bigint as id, null::numeric as cost_basis, null::numeric as realized_pnl
  from public.holdings
union all
select 'S', ticker, shares, price, null, id, cost_basis, realized_pnl
  from public.trades where upper(action) = 'SELL'
 order by 1, 2, 6;


-- STEP 0d (read-only; run alone and SAVE): account rows from 12-02 on.
-- Expect 12-03: journal_max_trade_id 522, aapl_book 4, aapl_close 346.85,
-- has_book true, no_close_others 0, maintenance_rate not empty, repaired
-- false, original_gross_book empty, cash_as_of_et 2026-12-03 16:19. From
-- 12-04 on: aapl_book empty.
select snapshot_date, journal_max_trade_id, book_positions is not null as has_book,
       book_positions->'AAPL'->>'shares' as aapl_book,
       book_positions->'AAPL'->>'close'  as aapl_close,
       (select count(*) from jsonb_each(coalesce(book_positions, '{}'::jsonb)) e
         where e.key <> 'AAPL' and (e.value->>'close') is null) as no_close_others,
       gross_book, original_gross_book, cash_balance, maintenance_rate,
       repaired_at is not null as repaired,
       cash_as_of at time zone 'America/New_York' as cash_as_of_et
  from public.account_daily_snapshots
 where snapshot_date >= date '2026-12-02'
 order by snapshot_date;


-- DO block (run alone).
do $$
declare
    -- Robinhood's "Filled" time for the AAPL SELL 4 (Account -> History ->
    -- the order -> "Filled"): 10:56 AM ET on 12-03, from the owner 2026-12-10
    -- (Robinhood shows minutes only; EST, UTC-5).
    v_fill      constant timestamptz := timestamptz '2026-12-03 10:56:00-05:00';
    n           int;
    v_aapl_txn  text;  v_aapl_px numeric;  v_aapl_order timestamptz;
    v_abbv_txn  text;  v_abbv_px numeric;
    v_ter_txn   text;  v_ter_px  numeric;
    v_cut       timestamptz;
    v_max       bigint;
    v_stored    numeric;  v_delta numeric;  v_replay numeric;  v_low numeric;
begin
    -- 1. the three journal rows still hold exactly the screenshot's values, unlinked
    select count(*) into n from public.trades
     where id = 523 and upper(ticker) = 'AAPL' and upper(action) = 'SELL'
       and abs(shares - 4) < 1e-6 and abs(price - 349.00) < 0.005 and broker_txn_id is null
       and (traded_at at time zone 'America/New_York')::date = date '2026-12-04';
    if n <> 1 then raise exception 'AAPL #523 SELL 4 @ 349.00 on 12-04 (unlinked): expected 1 row, found %', n; end if;

    select count(*) into n from public.trades
     where id = 521 and upper(ticker) = 'ABBV' and upper(action) = 'SELL'
       and abs(shares - 3) < 1e-6 and abs(price - 286.47) < 0.005 and broker_txn_id is null
       and (traded_at at time zone 'America/New_York')::date = date '2026-12-03';
    if n <> 1 then raise exception 'ABBV #521 SELL 3 @ 286.47 on 12-03 (unlinked): expected 1 row, found %', n; end if;

    select count(*) into n from public.trades
     where id = 499 and upper(ticker) = 'TER' and upper(action) = 'SELL'
       and abs(shares - 6) < 1e-6 and abs(price - 225.27) < 0.005 and broker_txn_id is null
       and (traded_at at time zone 'America/New_York')::date = date '2026-11-17';
    if n <> 1 then raise exception 'TER #499 SELL 6 @ 225.27 on 11-17 (unlinked): expected 1 row, found %', n; end if;

    -- 2. Robinhood's records: one each, the screenshot's price within a cent
    select count(*) into n from public.snaptrade_pending_imports
     where upper(ticker) = 'AAPL' and upper(action) = 'SELL' and abs(shares - 4) < 1e-6
       and trade_date = date '2026-12-03';
    if n <> 1 then raise exception 'expected exactly 1 Robinhood AAPL SELL 4 record on 12-03, found %', n; end if;
    select snaptrade_txn_id, price, (raw_json->>'trade_date')::timestamptz
      into v_aapl_txn, v_aapl_px, v_aapl_order
      from public.snaptrade_pending_imports
     where upper(ticker) = 'AAPL' and upper(action) = 'SELL' and abs(shares - 4) < 1e-6
       and trade_date = date '2026-12-03';
    if abs(v_aapl_px - 345.00) > 0.01 then
        raise exception 'Robinhood AAPL SELL 4 on 12-03 is at %, not 345.00: not applying', v_aapl_px; end if;

    select count(*) into n from public.snaptrade_pending_imports
     where upper(ticker) = 'ABBV' and upper(action) = 'SELL' and trade_date = date '2026-12-03';
    if n <> 1 then raise exception 'expected exactly 1 Robinhood ABBV SELL record on 12-03, found %', n; end if;
    select snaptrade_txn_id, price into v_abbv_txn, v_abbv_px
      from public.snaptrade_pending_imports
     where upper(ticker) = 'ABBV' and upper(action) = 'SELL' and trade_date = date '2026-12-03'
       and abs(shares - 3) < 1e-6;
    if v_abbv_txn is null or abs(v_abbv_px - 285.50) > 0.01 then
        raise exception 'Robinhood ABBV SELL on 12-03 is not 3 shares @ 285.50 (found %): not applying', v_abbv_px; end if;

    select count(*) into n from public.snaptrade_pending_imports
     where upper(ticker) = 'TER' and upper(action) = 'SELL' and trade_date = date '2026-11-17';
    if n <> 1 then raise exception 'expected exactly 1 Robinhood TER SELL record on 11-17, found %', n; end if;
    select snaptrade_txn_id, price into v_ter_txn, v_ter_px
      from public.snaptrade_pending_imports
     where upper(ticker) = 'TER' and upper(action) = 'SELL' and trade_date = date '2026-11-17'
       and abs(shares - 6) < 1e-6;
    if v_ter_txn is null or abs(v_ter_px - 225.55) > 0.01 then
        raise exception 'Robinhood TER SELL on 11-17 is not 6 shares @ 225.55 (found %): not applying', v_ter_px; end if;

    -- 2b. none of the three ids is on a trade already
    select count(*) into n from public.trades
     where broker_txn_id in (v_aapl_txn, v_abbv_txn, v_ter_txn);
    if n <> 0 then raise exception 'a Robinhood id is already on % trade row(s): not applying', n; end if;

    -- 3. the fill time, and no linked row at exactly midnight UTC
    if (v_fill at time zone 'America/New_York')::date <> date '2026-12-03' then
        raise exception 'v_fill % is not on 12-03 ET: not applying', v_fill; end if;
    if (v_fill at time zone 'UTC')::time = time '00:00:00' then
        raise exception 'v_fill is exactly midnight UTC (the app would re-anchor it): not applying'; end if;
    if v_aapl_order is not null
       and (v_aapl_order at time zone 'UTC')::time <> time '00:00:00'
       and v_fill < date_trunc('minute', v_aapl_order) then
        raise exception 'v_fill % is before Robinhood''s order time %: not applying', v_fill, v_aapl_order; end if;
    select count(*) into n from public.trades
     where id in (499, 521) and (traded_at at time zone 'UTC')::time = time '00:00:00';
    -- (#523 gets v_fill, checked above)
    if n <> 0 then raise exception '% row(s) to link have traded_at exactly 00:00:00 UTC: not applying', n; end if;

    -- 4. the Dec 3 account row can be repaired
    select cash_as_of, journal_max_trade_id into v_cut, v_max
      from public.account_daily_snapshots where snapshot_date = date '2026-12-03';
    if v_max is null then
        raise exception 'the 12-03 account row is missing or has no journal_max_trade_id: not applying'; end if;
    select count(*) into n from public.account_daily_snapshots
     where snapshot_date = date '2026-12-03'
       and book_positions is not null
       and abs(coalesce((book_positions->'AAPL'->>'shares')::numeric, 0) - 4) < 0.001
       and (cash_balance is null or maintenance_rate is not null)
       and not exists (select 1 from jsonb_each(book_positions) e
                        where e.key <> 'AAPL' and (e.value->>'close') is null);
    if n <> 1 then
        raise exception 'the 12-03 account row lacks a book with AAPL 4, a close on every other position, or a maintenance rate: not applying'; end if;

    -- 4b. nothing is late for the 12-03 row today (times as the app sets them:
    --     an import stored at exactly midnight UTC reads 16:00 ET that day,
    --     trade_time.normalize_traded_at; non-positive shares / price skipped)
    with mt as (
        select id,
               case when traded_at = (((traded_at at time zone 'UTC')::date)::timestamp at time zone 'UTC')
                     and (coalesce(btrim(broker_txn_id), '') not in ('', 'None', 'nan')
                          or lower(coalesce(notes, '')) like any (array['%robinhood import%',
                                                                       '%rh text import%',
                                                                       '%rh screenshot%']))
                    -- trade_time.IMPORT_NOTE_MARKERS; 16:00 = IMPORTED_TRADE_ANCHOR_ET_HOUR
                    then (((traded_at at time zone 'UTC')::date) + time '16:00') at time zone 'America/New_York'
                    else traded_at end as ts
          from public.trades where shares > 0 and price > 0
    )
    select count(*) into n from mt
     where mt.id > v_max
       and case when v_cut is not null then mt.ts <= v_cut
                else (mt.ts at time zone 'America/New_York')::date <= date '2026-12-03' end;
    if n <> 0 then
        raise exception '% trade(s) are already late for the 12-03 account row: not applying (tell the lead)', n; end if;

    -- 5. no AAPL SPLIT row (the repair refuses on a split after the row)
    select count(*) into n from public.trades
     where upper(ticker) = 'AAPL' and upper(action) like '%SPLIT%';
    if n <> 0 then raise exception 'found % AAPL SPLIT row(s): not applying', n; end if;

    -- 6. no account row #523 becomes late for lacks a book (only 12-03 should
    --    qualify: later rows have journal_max_trade_id >= 523; guard 8 checks)
    select count(*) into n from public.account_daily_snapshots
     where journal_max_trade_id is not null and journal_max_trade_id < 523
       and book_positions is null
       and case when cash_as_of is not null then cash_as_of >= v_fill
                else snapshot_date >= date '2026-12-03' end;
    if n <> 0 then
        raise exception '% account row(s) from 12-03 on have provenance but no book_positions: not applying', n; end if;

    -- 7. the change
    update public.trades set price = v_abbv_px, broker_txn_id = v_abbv_txn where id = 521;
    update public.trades set price = v_ter_px,  broker_txn_id = v_ter_txn  where id = 499;

    update public.trades
       set price = v_aapl_px, traded_at = v_fill, broker_txn_id = v_aapl_txn, fill_time_typed = true
     where id = 523;

    -- 8. post-change: AAPL is stale only on 12-03, and there the late trades
    --    explain the gap (stored + late = journal, 0.001 = BROKER_DRIFT_SHARE_TOL)
    with mt as (
        select id, upper(action) as act, shares,
               case when traded_at = (((traded_at at time zone 'UTC')::date)::timestamp at time zone 'UTC')
                     and (coalesce(btrim(broker_txn_id), '') not in ('', 'None', 'nan')
                          or lower(coalesce(notes, '')) like any (array['%robinhood import%',
                                                                       '%rh text import%',
                                                                       '%rh screenshot%']))
                    then (((traded_at at time zone 'UTC')::date) + time '16:00') at time zone 'America/New_York'
                    else traded_at end as ts
          from public.trades
         where upper(ticker) = 'AAPL' and shares > 0 and price > 0
    )
    select count(*) into n from public.account_daily_snapshots a
     where a.journal_max_trade_id is not null
       and a.snapshot_date <> date '2026-12-03'
       and exists (select 1 from mt
                    where mt.id > a.journal_max_trade_id
                      and case when a.cash_as_of is not null then mt.ts <= a.cash_as_of
                               else (mt.ts at time zone 'America/New_York')::date <= a.snapshot_date end)
       and (a.book_positions is null
            or abs(coalesce((a.book_positions->'AAPL'->>'shares')::numeric, 0)
                   - (select coalesce(sum(case when mt.act like '%BUY%'  then mt.shares
                                               when mt.act like '%SELL%' then -mt.shares
                                               else 0 end), 0)
                        from mt
                       where case when a.cash_as_of is not null then mt.ts <= a.cash_as_of
                                  else (mt.ts at time zone 'America/New_York')::date <= a.snapshot_date end)
                  ) > 0.001);
    if n <> 0 then
        raise exception '% account row(s) other than 12-03 would read AAPL-stale: not applying', n; end if;

    with mt as (
        select id, upper(action) as act, shares,
               case when traded_at = (((traded_at at time zone 'UTC')::date)::timestamp at time zone 'UTC')
                     and (coalesce(btrim(broker_txn_id), '') not in ('', 'None', 'nan')
                          or lower(coalesce(notes, '')) like any (array['%robinhood import%',
                                                                       '%rh text import%',
                                                                       '%rh screenshot%']))
                    then (((traded_at at time zone 'UTC')::date) + time '16:00') at time zone 'America/New_York'
                    else traded_at end as ts
          from public.trades
         where upper(ticker) = 'AAPL' and shares > 0 and price > 0
    ),
    inside as (
        select *,
               sum(case when act like '%BUY%' then shares when act like '%SELL%' then -shares else 0 end)
                   over (order by ts, id) as running
          from mt
         where case when v_cut is not null then mt.ts <= v_cut
                    else (mt.ts at time zone 'America/New_York')::date <= date '2026-12-03' end
    )
    select coalesce(sum(case when act like '%BUY%' then shares when act like '%SELL%' then -shares else 0 end), 0),
           coalesce(sum(case when id > v_max then
                                 case when act like '%BUY%' then shares when act like '%SELL%' then -shares else 0 end
                             else 0 end), 0),
           coalesce(min(running), 0)
      into v_replay, v_delta, v_low
      from inside;
    v_stored := 4;
    -- account_snapshot_repair._replay clamps an oversell at any point and the
    -- repair then refuses; the running minimum catches one the plain sum hides
    if v_low < -0.000001 then   -- _replay's _FLAT_EPS
        raise exception 'the journal oversells AAPL by 12-03 (running total %): not applying', v_low; end if;
    if abs(v_stored - v_replay) > 0.001 and abs(v_stored + v_delta - v_replay) > 0.001 then
        raise exception '12-03: stored AAPL 4 plus late % does not equal the journal''s %: the repair would refuse, not applying',
            v_delta, v_replay; end if;
    if abs(v_stored - v_replay) <= 0.001 then
        raise exception '12-03: the journal still shows AAPL 4 at the 16:19 cutoff after the change: not applying (tell the lead)'; end if;

    raise notice 'APPLIED: #521 ABBV -> % (txn %), #499 TER -> % (txn %), #523 AAPL -> SELL 4 @ % at % ET (txn %); 12-03 AAPL: stored 4, journal %, repairs at the next EOD',
        v_abbv_px, v_abbv_txn, v_ter_px, v_ter_txn, v_aapl_px,
        v_fill at time zone 'America/New_York', v_aapl_txn, v_replay;
end $$;


-- VERIFY 1 (read-only; run alone, right after the DO block): expect #499 TER
-- 6 @ 225.55 (11-17) and #521 ABBV 3 @ 285.50 (12-03), linked, shares and
-- times as STEP 0; #523 AAPL SELL 4 @ 345.00 at the Filled time on 12-03,
-- linked, fill_time_typed true; cost_basis / realized_pnl / trigger / lesson
-- as STEP 0 (realized is corrected by the Rebuild). No other AAPL row moved.
select id, ticker, action, shares, price, cost_basis, realized_pnl, fill_time_typed,
       traded_at at time zone 'America/New_York' as et_time, broker_txn_id,
       trigger_type, lesson_category, decision_context is not null as has_ctx
  from public.trades
 where id in (499, 521, 523)
    or (upper(ticker) = 'AAPL'
        and (traded_at at time zone 'America/New_York')::date between date '2026-12-02' and date '2026-12-05')
 order by traded_at, id;


-- VERIFY 2 (read-only; run alone, AFTER "✅ Apply rebuild"): expect
-- cost_basis equal to STEP 0's on all three (to the cent); realized_pnl =
-- STEP 0's minus 16.00 (#523), minus 2.91 (#521), plus 1.68 (#499), each to
-- within a cent. Holdings avg_cost = step a's Recomputed holdings avg cost.
select id, ticker, action, shares, price, cost_basis, realized_pnl
  from public.trades where id in (499, 521, 523) order by id;


-- VERIFY 3 (read-only; run alone, after the next EOD): expect 12-03 repaired
-- true, aapl_book empty, journal_max_trade_id 523,
-- original_gross_book = STEP 0d's gross_book, and gross_book 1,387.40 lower.
-- Rows from 12-04 on: unchanged from STEP 0d.
select snapshot_date, journal_max_trade_id, book_positions->'AAPL'->>'shares' as aapl_book,
       original_gross_book, gross_book, net_equity, leverage,
       repaired_at is not null as repaired
  from public.account_daily_snapshots
 where snapshot_date >= date '2026-12-02'
 order by snapshot_date;


-- UNDO (only if needed, and BEFORE the next EOD run; after it, tell the lead,
-- since the 12-03 repair isn't undone by this). Put the three rows back from
-- STEP 0 (traded_at and fill_time_typed for #523 exactly as STEP 0 shows them):
-- update public.trades set price = 286.47, broker_txn_id = null where id = 521;
-- update public.trades set price = 225.27, broker_txn_id = null where id = 499;
-- update public.trades set price = 349.00, broker_txn_id = null,
--        traded_at = '<STEP 0 traded_at>', fill_time_typed = <STEP 0 value> where id = 523;
-- If "✅ Apply rebuild" already ran, run the Rebuild again after the undo (else
-- the three SELLs keep the corrected realized P&L).
-- =====================================================================

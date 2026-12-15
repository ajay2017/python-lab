-- =====================================================================
-- APPLIED by the owner Fri 2026-12-11 ~19:45 ET (steps a-f matched); step g
-- verified Mon 2026-12-14 ~05:15 ET (the 11-19 account snapshot repaired at
-- the Sun 12-13 18:03 ET thesis pre-step: ANT 15, max id 545); step h seen
-- 12-14 ~05:25 ET (Journal vs Robinhood: no differences). Do not re-run.
-- =====================================================================
-- DRISHTA — one-off journal correction: split ANT #506 into its five real
-- Robinhood fills (15 shares on Thu 11-19, 2 on Fri 11-20)
-- Written 2026-12-10 (docs/bug-register.md row TJDate; R6 A5). Source: the
-- owner's 🧾 Journal vs Robinhood page (#506 "matches 5 Robinhood fills"), the
-- owner's read-only queries Q1 / Q2 and Robinhood's ANT history screenshot,
-- all 2026-12-10. Opus planner: PROCEED WITH CHANGES (every change adopted
-- below); Opus review: see the commit. The held_stop_carry re-key (12-11,
-- owner's choice): Opus planner PROCEED WITH CHANGES (adopted), Opus reviewer
-- SHIP.
--
-- Why:
--   #506 is one journal row, BUY 17 @ 104.36 at Fri 11-20 09:49 ET (logged
--   then; fill_time_typed false). Robinhood filled it as five orders:
--     Thu 11-19  IPO allocation 1 @ 83.00   (record 11fd159d…, ordered 11-18 18:33)
--     Thu 11-19  market         5 @ 112.62  (cc7e353f…, ordered 11-19 11:50)
--     Thu 11-19  limit          5 @ 110.00  (648522d5…, ordered 11:51)
--     Thu 11-19  limit          4 @ 100.00  (5944ab1f…, ordered 12:04)
--     Fri 11-20  limit          2 @ 88.98   (71e7738a…, ordered 11-20 09:37)
--   15 shares were held on 11-19, but the journal starts ANT on 11-20, so the
--   11-19 account row holds no ANT. Total cost is the same (17 shares, ~1,774),
--   and all 17 were held before the 11-24 SELL 15 (#509), so realized P&L moves
--   by cents at most (Robinhood's raw prices vs #506's rounded average).
--
-- What changes (any failed check rolls the whole block back):
--   five new rows, oldest first, one per fill, at Robinhood's raw fill price;
--   the four 11-19 rows at 16:00:00 ET 11-19 and the 11-20 row at 16:00:00 ET
--   11-20, fill_time_typed false: the app's own "time unknown" placeholder
--   (trade_time.is_placeholder_time), as on linked #514. Robinhood's Filled
--   TIMES aren't known; if the owner supplies them, the lead swaps them in
--   with fill_time_typed true before applying.
--   Links: the four 11-19 / 11-20 records placed on their fill day are linked
--   (broker_txn_id). The IPO allocation row is NOT linked: its record is dated
--   by its order (11-18), so the matcher would call a linked row a "date
--   differs" difference on Home (bug register OvernightFillSession); unlinked,
--   it reads as "dates differ; the journal may be right".
--   trigger_type / asset_type / notes go on all five; every other
--   owner-written field of #506 goes on the LATEST fill (11-20), the 11-11
--   rule (plan decision U7'); idempotency_key is never copied. Then #506 is
--   deleted.
--
-- Account rows: the nightly repair counts a trade as late for a row by id >
--   journal_max_trade_id AND traded_at <= cash_as_of, and can't see deleted
--   rows. The new ids are above every row's max id, so they are late for the
--   11-19 row (cash read after 16:00 that day, checked) and every row after.
--   On 11-19 the stored ANT (none) plus the late +15 equals the journal's 15:
--   the repair adds ANT 15 at the 11-19 close. From 11-20 on, the journal's
--   ANT total at each row's cutoff is unchanged (5 rows replace #506), so the
--   stored books already match. Guard 7 checks exactly that after the change.
--   One exception it catches: an ANT trade that is ALREADY late for a row
--   (the 12-10 hand-logged BUY 2 @ 116, if it was entered after that day's
--   EOD read). Then the repair would see stored + (17 new + 2) against a gap
--   of 2 and refuse the row ("unexplained"). STEP 0e shows it in advance; if
--   so, apply after the next EOD run has repaired that row by itself.
--
-- What does NOT change (planner + reviewer, 2026-12-10): ANT's computed held
--   stop (the entry leg is dropped either way; same ratchet and trailing
--   legs); no held_stop_floors row can exist yet (guarded). Nothing keys on
--   the first-buy date for young listings. ANT's SAVED stop (held_stop_carry,
--   written from the 12-11 EOD run on): its key is the all-time (count, max
--   id) of ANT's BUY / SPLIT rows (held_stop_carry.py journal_buy_sig) plus
--   the average cost to the cent. This change moves the (count, max id), which
--   alone would lapse the saved row: ANT's stop would fall back to that day's
--   computed level, which can be lower, losing the ratchet the carry saved
--   (on a young listing the carry is what floors the stop). So the DO block
--   re-keys the row in the same transaction (guard 5b, step 6b; owner
--   2026-12-11): only a row carrying today's exact fingerprint, moved to the
--   new one; its stop, dates, basis and average cost are left as written. The
--   average cost stays 103.79 at the cent (below), so it doesn't lapse either.
-- What DOES change: realized P&L by cents (the Rebuild: #509 SELL 15 @ 79.86
--   about -367.50 -> -367.46, average 1,774.08 / 17 = 104.3576 instead of
--   104.36; #524 by about half a cent; ANT's holding average cost about
--   103.79 to two decimals either way: after #524 the 5 left carry the
--   blended average, then #535 3 @ 118 and the 12-10 2 @ 116; STEP 0c shows
--   the stored figure). The FIFO tax view: none of the 17 is still open (by
--   FIFO, #509 sells the four 11-19 lots and #524 the 11-20 lot), so about
--   $31 moves between them (#509 about -398.22, #524 about +335.74; was
--   -367.50 / +304.98), both short-term in 2026, net the same to a few
--   cents. The 11-19 account row gains ANT 15 at the 11-19 close;
--   Self Track Record counts five ANT buys, not one; November's decision
--   quality counts four more; the re-buy-after-loss readout dates ANT from
--   11-19. Stored history (recommendations, rec_events, weekly_debriefs,
--   monthly reports) is never rewritten: STEP 0f records what referred to ANT
--   in those weeks. Don't regenerate a November report until after the EOD
--   run that repairs the 11-19 row.
-- Display: Ticker History reads the FIRST BUY, so the 11-19 IPO row shows no
--   thesis; #506's thesis / pre-mortem / decision fields sit on the 11-20 row.
--
-- OWNER STEPS (each step alone in the Supabase SQL editor). Any evening
--   18:00-23:00 ET (never Sunday 18:00-20:00, the thesis lane), and by Tue
--   12-22: the 11-19 row stays in the repair's 35-day lookback only through the
--   12-24 EOD run.
--   a. STEP 0, 0b, 0c, 0d, 0e, 0f: run each, send the output. The lead checks
--      0e before c: ant_late must be empty on every row. On 12-11 the 12-10
--      row listed #537 (the BUY 2 @ 116, timed 15:58, entered after that
--      row's read), so the run waits for the 12-11 EOD to repair that row,
--      then 0e is re-run: expect ant_late empty and one 'C' row (re-keyed by
--      the DO block; see "What does NOT change").
--   b. In 📒 Trade Journal, open "⚠️ Fix drift between trades and holdings",
--      click "Run rebuild now" (preview only, writes nothing), note any SELL
--      it already lists. Don't apply.
--   c. The DO block: expect "Success. No rows returned". An error changes
--      nothing: send its message. If guard 7 names a date other than 11-19,
--      don't retry; send it.
--   d. VERIFY 1 and VERIFY 1b: send. Then, in the app, click the sidebar's
--      "🔄 Refresh All Data" (the app keeps ANT's saved stop row for the
--      whole ET day, so until then it would read the old fingerprint and
--      show "A carried stop ... wasn't used because your trades in this
--      position changed since then"). Within a few minutes, or after step
--      e's Ctrl+F5, ANT shows no such line.
--      Don't start a manual EOD run that evening.
--   e. Repeat step b's preview. Expect one new correction: #509 about -367.50
--      -> -367.46 (#524 moves by about half a cent, under the preview's 0.01
--      threshold, so it most likely isn't listed); nothing else beyond step
--      b's list; holdings as STEP 0c. Then "✅ Apply rebuild", then Ctrl+F5.
--   f. VERIFY 2 and VERIFY 2b: send.
--      Until the next EOD run, the 11-19 account row reads stale and the app
--      leaves it out of account history ("left out"): expected, not a fault.
--   g. After the next EOD run (17:00 ET or later; the Sunday debrief pre-step
--      also runs the repair): the Railway EOD log line
--      "account_snapshot_repair: ... applied 2026-11-19 ...". Send it. If it
--      reads "refused 2026-11-19: ANT: ... no close ...", Yahoo has no 11-19
--      bar for ANT: it retries nightly but won't fix itself, so tell the lead
--      well before the 12-24 EOD run.
--   h. Journal vs Robinhood: #506 is gone; the 11-19 IPO row may sit under
--      "Dates differ; the journal may be right" (its record is dated 11-18).
-- =====================================================================


-- STEP 0 (read-only; run alone and SAVE: the undo record, every column).
-- Expect one row: 506 ANT BUY 17 @ 104.36, et_time 2026-11-20 09:49:42.693892,
-- broker_txn_id NULL.
select *, traded_at at time zone 'America/New_York' as et_time
  from public.trades where id = 506;


-- STEP 0b (read-only; run alone and SAVE): the five Robinhood records.
-- Expect exactly the five above, raw_price as shown there (112.62 may read
-- 112.624: Robinhood's total was 563.12), on_trade 0, status dismissed.
select p.snaptrade_txn_id, p.action, p.shares, p.price, p.raw_json->>'price' as raw_price,
       p.trade_date, (p.raw_json->>'trade_date')::timestamptz at time zone 'America/New_York' as placed_et,
       p.status,
       (select count(*) from public.trades t where t.broker_txn_id = p.snaptrade_txn_id) as on_trade
  from public.snaptrade_pending_imports p
 where p.snaptrade_txn_id in ('11fd159d-31d1-4c53-8f16-e040bea97aaf',
                              'cc7e353f-6f97-4e09-94f9-dd885a377f3b',
                              '648522d5-9e10-4418-a899-1db2ed07d73d',
                              '5944ab1f-8eba-4a93-9dd1-9a6a29d5ee41',
                              '71e7738a-ceec-4112-82d9-82fab4bda1e8')
 order by placed_et;


-- STEP 0c (read-only; run alone and SAVE): every holding (shares / average cost) and every SELL's
-- stored basis / realized P&L (the Rebuild's before-picture).
select 'H' as k, ticker, shares, avg_cost, asset_type,
       null::bigint as id, null::numeric as cost_basis, null::numeric as realized_pnl
  from public.holdings
union all
select 'S', ticker, shares, price, null, id, cost_basis, realized_pnl
  from public.trades where upper(action) = 'SELL'
 order by 1, 2, 6;


-- STEP 0d (read-only; run alone and SAVE): account rows 11-18 .. 11-25.
-- Expect 11-19: journal_max_trade_id set and below 506, has_book true,
-- ant_book empty, no_close_others 0, maintenance_rate set, cash_as_of_et on
-- 11-19 after 16:00. 11-20 on: ant_book 17 until 11-24.
select snapshot_date, journal_max_trade_id, book_positions is not null as has_book,
       book_positions->'ANT'->>'shares' as ant_book,
       (select count(*) from jsonb_each(coalesce(book_positions, '{}'::jsonb)) e
         where (e.value->>'close') is null) as no_close_others,
       gross_book, original_gross_book, cash_balance, maintenance_rate,
       repaired_at is not null as repaired,
       cash_as_of at time zone 'America/New_York' as cash_as_of_et
  from public.account_daily_snapshots
 where snapshot_date between date '2026-11-18' and date '2026-11-25'
 order by snapshot_date;


-- STEP 0e (read-only; run alone and SAVE): is any ANT trade already late for
-- a recent account row (the repair's rule: id above the row's max AND within
-- its cutoff), and do held-stop rows exist? Expect ant_late empty on every
-- row and no 'F' row. A 'C' row (ANT's saved stop, from the 12-11 EOD run on)
-- shows as_of, max id, count, average cost, stop and basis / binding: the DO
-- block re-keys it. Step a says what to do otherwise.
select 'A' as k, a.snapshot_date::text as d, a.journal_max_trade_id::text as max_id,
       (a.cash_as_of at time zone 'America/New_York')::text as cash_as_of_et,
       a.book_positions->'ANT'->>'shares' as ant_book,
       (select string_agg(t.id::text || ' ' || t.action || ' ' || t.shares
                          || ' @ ' || (t.traded_at at time zone 'America/New_York'), '; ' order by t.id)
          from public.trades t
         where upper(btrim(t.ticker)) = 'ANT' and t.id > a.journal_max_trade_id
           -- the repair's cutoff (no ANT row is a midnight-UTC import)
           and case when a.cash_as_of is not null then t.traded_at <= a.cash_as_of
                    else (t.traded_at at time zone 'America/New_York')::date <= a.snapshot_date end
       ) as ant_late
  from public.account_daily_snapshots a
 where a.snapshot_date >= date '2026-12-07'
union all
select 'F', episode_start::text, null, null, null, null
  from public.held_stop_floors where upper(ticker) = 'ANT'
union all
select 'C', as_of::text, journal_buy_max_id::text, 'count ' || journal_buy_count,
       avg_cost::text, 'stop ' || stop || ' ' || source_basis || ' / ' || binding
  from public.held_stop_carry where upper(ticker) = 'ANT'
 order by 1, 2;


-- STEP 0f (read-only; run alone and SAVE): stored history that refers to ANT
-- in the weeks of 11-16 and 11-23 (never rewritten; the record of what was).
select 'rec' as k, rec_date as d, rec_type as what, price_at_surface::text as v
  from public.recommendations
 where upper(ticker) = 'ANT' and rec_date between date '2026-11-17' and date '2026-11-27'
union all
select 'event', fired_date, rec_type, rec_dollars::text
  from public.rec_events
 where upper(ticker) = 'ANT' and fired_date between date '2026-11-17' and date '2026-11-27'
union all
select 'debrief', week_ending,
       concat_ws(' ', case when section_facts     ~ '\mANT\M' then 'facts' end,
                      case when section_decisions ~ '\mANT\M' then 'decisions' end,
                      case when section_patterns  ~ '\mANT\M' then 'patterns' end,
                      case when section_watchnext ~ '\mANT\M' then 'watchnext' end),
       acted_rule_version::text
  from public.weekly_debriefs
 where week_ending between date '2026-11-20' and date '2026-12-01'
 order by 1, 2;


-- DO block (run alone).
do $$
declare
    c_ipo   constant text := '11fd159d-31d1-4c53-8f16-e040bea97aaf';
    c_m5    constant text := 'cc7e353f-6f97-4e09-94f9-dd885a377f3b';
    c_l5    constant text := '648522d5-9e10-4418-a899-1db2ed07d73d';
    c_l4    constant text := '5944ab1f-8eba-4a93-9dd1-9a6a29d5ee41';
    c_l2    constant text := '71e7738a-ceec-4112-82d9-82fab4bda1e8';
    -- the app's import placeholder (16:00:00.000000 ET); EST, UTC-5
    v_t19   constant timestamptz := timestamptz '2026-11-19 16:00:00-05:00';
    v_t20   constant timestamptz := timestamptz '2026-11-20 16:00:00-05:00';
    n       int;
    v_keys  text;
    p_ipo numeric; p_m5 numeric; p_l5 numeric; p_l4 numeric; p_l2 numeric;
    v_cut   timestamptz;
    v_max   bigint;
    v_ids   text;
    v_dates text;
    v_carry int;
    v_cnt0  bigint; v_max0 bigint; v_cnt1 bigint; v_max1 bigint;
    v_low   numeric; v_replay numeric; v_delta numeric;
begin
    -- 1. #506 still holds exactly STEP 0's values, unlinked
    select count(*) into n from public.trades
     where id = 506 and upper(ticker) = 'ANT' and upper(action) = 'BUY'
       and abs(shares - 17) < 1e-6 and abs(price - 104.36) < 0.005 and broker_txn_id is null
       and (traded_at at time zone 'America/New_York') = timestamp '2026-11-20 09:49:42.693892';
    if n <> 1 then raise exception 'ANT #506 BUY 17 @ 104.36 at 11-20 09:49:42 ET (unlinked): expected 1 row, found %', n; end if;

    -- 1b. #506 carries nothing the INSERTs below would drop
    select string_agg(e.key, ', ' order by e.key) into v_keys
      from public.trades t, jsonb_each(to_jsonb(t)) e
     where t.id = 506 and e.value <> 'null'::jsonb
       and e.key not in ('id', 'ticker', 'action', 'shares', 'price', 'traded_at',
                         'broker_txn_id', 'idempotency_key', 'fill_time_typed',
                         'notes', 'trigger_type',
                         'signal_seen', 'followed_signal', 'deviation_reason', 'lesson',
                         'lesson_category', 'user_thesis', 'thesis_source',
                         'decision_context', 'premortem_case_against',
                         'premortem_commitment', 'premortem_trigger_price',
                         'premortem_trigger_direction', 'premortem_trigger_model',
                         'situational_category', 'asset_type');
    if v_keys is not null then
        raise exception '#506 has non-null column(s) the INSERT does not copy: % — not applying', v_keys; end if;

    -- 2. the five Robinhood records, by id: ticker / action / shares / record
    --    date / raw price within a cent of the screenshot; on no trade
    select max(coalesce((raw_json->>'price')::numeric, price)), count(*) into p_ipo, n
      from public.snaptrade_pending_imports
     where snaptrade_txn_id = c_ipo and upper(ticker) = 'ANT' and upper(action) = 'BUY'
       and abs(shares - 1) < 1e-6 and trade_date = date '2026-11-18';
    if n <> 1 or abs(p_ipo - 83.00) > 0.01 then raise exception 'record 11fd159d (ANT BUY 1 @ 83.00): found %, price %', n, p_ipo; end if;

    select max(coalesce((raw_json->>'price')::numeric, price)), count(*) into p_m5, n
      from public.snaptrade_pending_imports
     where snaptrade_txn_id = c_m5 and upper(ticker) = 'ANT' and upper(action) = 'BUY'
       and abs(shares - 5) < 1e-6 and trade_date = date '2026-11-19';
    if n <> 1 or abs(p_m5 - 112.62) > 0.01 then raise exception 'record cc7e353f (ANT BUY 5 @ 112.62): found %, price %', n, p_m5; end if;

    select max(coalesce((raw_json->>'price')::numeric, price)), count(*) into p_l5, n
      from public.snaptrade_pending_imports
     where snaptrade_txn_id = c_l5 and upper(ticker) = 'ANT' and upper(action) = 'BUY'
       and abs(shares - 5) < 1e-6 and trade_date = date '2026-11-19';
    if n <> 1 or abs(p_l5 - 110.00) > 0.01 then raise exception 'record 648522d5 (ANT BUY 5 @ 110.00): found %, price %', n, p_l5; end if;

    select max(coalesce((raw_json->>'price')::numeric, price)), count(*) into p_l4, n
      from public.snaptrade_pending_imports
     where snaptrade_txn_id = c_l4 and upper(ticker) = 'ANT' and upper(action) = 'BUY'
       and abs(shares - 4) < 1e-6 and trade_date = date '2026-11-19';
    if n <> 1 or abs(p_l4 - 100.00) > 0.01 then raise exception 'record 5944ab1f (ANT BUY 4 @ 100.00): found %, price %', n, p_l4; end if;

    select max(coalesce((raw_json->>'price')::numeric, price)), count(*) into p_l2, n
      from public.snaptrade_pending_imports
     where snaptrade_txn_id = c_l2 and upper(ticker) = 'ANT' and upper(action) = 'BUY'
       and abs(shares - 2) < 1e-6 and trade_date = date '2026-11-20';
    if n <> 1 or abs(p_l2 - 88.98) > 0.01 then raise exception 'record 71e7738a (ANT BUY 2 @ 88.98): found %, price %', n, p_l2; end if;

    if abs((p_ipo + 5 * p_m5 + 5 * p_l5 + 4 * p_l4 + 2 * p_l2) - 17 * 104.36) > 0.20 then
        raise exception 'the five fills cost %, not about 17 x 104.36: not applying',
            p_ipo + 5 * p_m5 + 5 * p_l5 + 4 * p_l4 + 2 * p_l2; end if;

    select count(*) into n from public.trades where broker_txn_id in (c_ipo, c_m5, c_l5, c_l4, c_l2);
    if n <> 0 then raise exception 'a Robinhood ANT id is already on % trade row(s): not applying', n; end if;

    -- 2b. all five records are dismissed (a pending one would offer a
    --     "Log This Trade" for a row this block already writes)
    select count(*) into n from public.snaptrade_pending_imports
     where snaptrade_txn_id in (c_ipo, c_m5, c_l5, c_l4, c_l2) and status = 'dismissed';
    if n <> 5 then raise exception 'only % of the five ANT records are dismissed: not applying', n; end if;

    -- 2c. no held-stop floor row for ANT (its episode would start on 11-20)
    select count(*) into n from public.held_stop_floors where upper(ticker) = 'ANT';
    if n <> 0 then raise exception 'found % held_stop_floors row(s) for ANT: not applying (tell the lead)', n; end if;

    -- 3. no other ANT BUY on 11-19 / 11-20 (a re-run, or a hand log); no ANT SPLIT
    select count(*) into n from public.trades
     where upper(btrim(ticker)) = 'ANT' and upper(action) = 'BUY' and id <> 506
       and (traded_at at time zone 'America/New_York')::date in (date '2026-11-19', date '2026-11-20');
    if n <> 0 then raise exception 'found % other ANT BUY row(s) on 11-19 / 11-20: not applying', n; end if;
    select count(*) into n from public.trades where upper(btrim(ticker)) = 'ANT' and upper(action) like '%SPLIT%';
    if n <> 0 then raise exception 'found % ANT SPLIT row(s): not applying', n; end if;

    -- 4. the 11-19 account row can be repaired: provenance below 506, a book
    --    with no ANT and a close on every position, a maintenance rate (cash
    --    known), cash read at or after 16:00 that day, nothing late for it today
    select cash_as_of, journal_max_trade_id into v_cut, v_max
      from public.account_daily_snapshots where snapshot_date = date '2026-11-19';
    if v_max is null then
        raise exception 'the 11-19 account row is missing or has no journal_max_trade_id: tell the lead (legacy-row path)'; end if;
    select count(*) into n from public.account_daily_snapshots
     where snapshot_date = date '2026-11-19'
       and journal_max_trade_id < 506
       and book_positions is not null
       and coalesce((book_positions->'ANT'->>'shares')::numeric, 0) = 0
       and (cash_balance is null or maintenance_rate is not null)
       and (cash_as_of is null or cash_as_of >= v_t19)
       and not exists (select 1 from jsonb_each(book_positions) e where (e.value->>'close') is null);
    if n <> 1 then
        raise exception 'the 11-19 account row fails a repair precondition (max id < 506, book without ANT, closes, rate, cash read >= 16:00): not applying'; end if;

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
                else (mt.ts at time zone 'America/New_York')::date <= date '2026-11-19' end;
    if n <> 0 then
        raise exception '% trade(s) are already late for the 11-19 account row: not applying (tell the lead)', n; end if;

    -- 5. no account row from 11-19 on has provenance but no book (a no_book refusal)
    select count(*) into n from public.account_daily_snapshots
     where snapshot_date >= date '2026-11-19'
       and journal_max_trade_id is not null and book_positions is null;
    if n <> 0 then
        raise exception '% account row(s) from 11-19 on have provenance but no book_positions: not applying', n; end if;

    -- 5b. ANT's saved held stop (held_stop_carry), if any, must carry today's
    --     journal fingerprint: (count, max id) of ANT's BUY / SPLIT rows, as
    --     held_stop_carry.journal_buy_sig counts them. Step 6b moves it onto the
    --     new rows' fingerprint, so the split doesn't lapse the saved stop (owner
    --     2026-12-11). A row that doesn't match is already lapsed: never revived.
    select count(*), max(id) into v_cnt0, v_max0
      from public.trades
     where upper(btrim(ticker)) = 'ANT'
       and (upper(action) like '%BUY%' or upper(action) like '%SPLIT%');
    select count(*) into v_carry from public.held_stop_carry where ticker = 'ANT';
    if v_carry > 0 then
        select count(*) into n from public.held_stop_carry
         where ticker = 'ANT' and journal_buy_count = v_cnt0 and journal_buy_max_id = v_max0;
        if n <> 1 then
            raise exception 'ANT''s saved stop row does not carry today''s journal fingerprint (count %, max id %): not applying (tell the lead)', v_cnt0, v_max0; end if;
    end if;

    -- 5c. on a weekday, today's EOD lane has finished OK. The EOD reads trades
    --     and the carry at its start and upserts the carry at its end, so a
    --     run that overlaps it would put the old fingerprint back (a lapse on
    --     Monday). cron_runner._record_heartbeat writes the lane's heartbeat at
    --     the END of the run, so a row dated today proves it is over (its
    --     last_run_at holds the lane's START time: compare the ET date only).
    if extract(isodow from (now() at time zone 'America/New_York')) between 1 and 5 then
        select count(*) into n from public.cron_heartbeat
         where lane = 'eod' and status = 'ok'
           and (last_run_at at time zone 'America/New_York')::date
               = (now() at time zone 'America/New_York')::date;
        if n <> 1 then
            raise exception 'today''s EOD run has not finished OK (cron_heartbeat eod): if it is still running, wait, re-run STEP 0e, then run this again; if its status reads failed, send it to the lead'; end if;
    end if;

    -- 6. the change: five fills, oldest first; owner-written fields on the latest
    insert into public.trades (ticker, action, shares, price, traded_at, broker_txn_id,
                               fill_time_typed, trigger_type, asset_type, notes)
    select ticker, 'BUY', 1, p_ipo, v_t19, null, false, trigger_type, asset_type, notes
      from public.trades where id = 506;
    insert into public.trades (ticker, action, shares, price, traded_at, broker_txn_id,
                               fill_time_typed, trigger_type, asset_type, notes)
    select ticker, 'BUY', 5, p_m5, v_t19, c_m5, false, trigger_type, asset_type, notes
      from public.trades where id = 506;
    insert into public.trades (ticker, action, shares, price, traded_at, broker_txn_id,
                               fill_time_typed, trigger_type, asset_type, notes)
    select ticker, 'BUY', 5, p_l5, v_t19, c_l5, false, trigger_type, asset_type, notes
      from public.trades where id = 506;
    insert into public.trades (ticker, action, shares, price, traded_at, broker_txn_id,
                               fill_time_typed, trigger_type, asset_type, notes)
    select ticker, 'BUY', 4, p_l4, v_t19, c_l4, false, trigger_type, asset_type, notes
      from public.trades where id = 506;
    insert into public.trades (ticker, action, shares, price, traded_at, broker_txn_id,
                               fill_time_typed, trigger_type, asset_type, notes, signal_seen,
                               followed_signal, deviation_reason, lesson, lesson_category,
                               user_thesis, thesis_source, decision_context,
                               premortem_case_against, premortem_commitment,
                               premortem_trigger_price, premortem_trigger_direction,
                               premortem_trigger_model, situational_category)
    select ticker, 'BUY', 2, p_l2, v_t20, c_l2, false, trigger_type, asset_type, notes, signal_seen,
           followed_signal, deviation_reason, lesson, lesson_category,
           user_thesis, thesis_source, decision_context,
           premortem_case_against, premortem_commitment,
           premortem_trigger_price, premortem_trigger_direction,
           premortem_trigger_model, situational_category
      from public.trades where id = 506;

    delete from public.trades where id = 506;

    -- 6b. re-key ANT's saved stop row to the new fingerprint (four more BUY
    --     rows, a new max id); its stop, dates, basis and average cost stay
    --     as the EOD wrote them (the split leaves ANT's computed stop and its
    --     average cost to the cent unchanged)
    select count(*), max(id) into v_cnt1, v_max1
      from public.trades
     where upper(btrim(ticker)) = 'ANT'
       and (upper(action) like '%BUY%' or upper(action) like '%SPLIT%');
    if v_cnt1 <> v_cnt0 + 4 or v_max1 <= v_max0 then
        raise exception 'ANT BUY / SPLIT fingerprint went (%, %) -> (%, %), not 4 more rows: not applying', v_cnt0, v_max0, v_cnt1, v_max1; end if;
    if v_carry > 0 then
        update public.held_stop_carry
           set journal_buy_count = v_cnt1, journal_buy_max_id = v_max1
         where ticker = 'ANT' and journal_buy_count = v_cnt0 and journal_buy_max_id = v_max0;
        get diagnostics n = row_count;
        if n <> 1 then raise exception 're-keying ANT''s saved stop row touched % rows: not applying', n; end if;
    end if;

    select string_agg(id::text, ', ' order by id) into v_ids
      from public.trades
     where upper(ticker) = 'ANT' and upper(action) = 'BUY'
       and traded_at in (v_t19, v_t20);

    -- 7. post-change: ANT reads stale only on 11-19, and there the late trades
    --    explain the gap (stored + late = journal; 0.001 = BROKER_DRIFT_SHARE_TOL);
    --    the journal's running ANT total never goes below zero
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
         where upper(btrim(ticker)) = 'ANT' and shares > 0 and price > 0
    )
    select count(*), string_agg(a.snapshot_date::text, ', ' order by a.snapshot_date)
      into n, v_dates
      from public.account_daily_snapshots a
     where a.journal_max_trade_id is not null
       and a.snapshot_date <> date '2026-11-19'
       and exists (select 1 from mt
                    where mt.id > a.journal_max_trade_id
                      and case when a.cash_as_of is not null then mt.ts <= a.cash_as_of
                               else (mt.ts at time zone 'America/New_York')::date <= a.snapshot_date end)
       and (a.book_positions is null
            or abs(coalesce((a.book_positions->'ANT'->>'shares')::numeric, 0)
                   - (select coalesce(sum(case when mt.act like '%BUY%'  then mt.shares
                                               when mt.act like '%SELL%' then -mt.shares
                                               else 0 end), 0)
                        from mt
                       where case when a.cash_as_of is not null then mt.ts <= a.cash_as_of
                                  else (mt.ts at time zone 'America/New_York')::date <= a.snapshot_date end)
                  ) > 0.001);
    if n <> 0 then
        raise exception '% account row(s) other than 11-19 would read ANT-stale (%): not applying', n, v_dates; end if;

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
         where upper(btrim(ticker)) = 'ANT' and shares > 0 and price > 0
    ),
    running as (
        select sum(case when act like '%BUY%' then shares when act like '%SELL%' then -shares else 0 end)
                   over (order by ts, id) as r
          from mt
    ),
    inside as (
        select * from mt
         where case when v_cut is not null then mt.ts <= v_cut
                    else (mt.ts at time zone 'America/New_York')::date <= date '2026-11-19' end
    )
    select (select coalesce(min(r), 0) from running),
           coalesce(sum(case when act like '%BUY%' then shares when act like '%SELL%' then -shares else 0 end), 0),
           coalesce(sum(case when id > v_max then
                                 case when act like '%BUY%' then shares when act like '%SELL%' then -shares else 0 end
                             else 0 end), 0)
      into v_low, v_replay, v_delta
      from inside;
    if v_low < -0.000001 then   -- account_snapshot_repair._replay's _FLAT_EPS
        raise exception 'the journal oversells ANT (running total %): not applying', v_low; end if;
    if abs(v_replay - 15) > 0.001 or abs(0 + v_delta - v_replay) > 0.001 then
        raise exception '11-19: journal ANT % with late % (expected 15 / +15): not applying', v_replay, v_delta; end if;

    raise notice 'APPLIED: #506 deleted; new ANT rows % (11-19: 1 @ % unlinked, 5 @ %, 5 @ %, 4 @ %; 11-20: 2 @ %, owner fields); saved stop rows re-keyed: % ((%, %) -> (%, %))',
        v_ids, p_ipo, p_m5, p_l5, p_l4, p_l2, v_carry, v_cnt0, v_max0, v_cnt1, v_max1;
end $$;


-- VERIFY 1 (read-only; run alone, right after the DO block): expect no #506;
-- five new ANT BUY rows: 11-19 16:00 ET 1 @ 83.00 (unlinked), 5 @ 112.62..,
-- 5 @ 110.00, 4 @ 100.00 (linked); 11-20 16:00 ET 2 @ 88.98 (linked, with
-- #506's notes / thesis / decision fields); every later ANT row unchanged.
select id, action, shares, price, traded_at at time zone 'America/New_York' as et_time,
       broker_txn_id, fill_time_typed, trigger_type, decision_context is not null as has_ctx,
       premortem_commitment is not null as has_premortem
  from public.trades where upper(ticker) = 'ANT' order by traded_at, id;


-- VERIFY 1b (read-only; right after the DO block): ANT's saved stop row, if
-- one existed, has STEP 0e's stop / as_of / average cost unchanged and the
-- new fingerprint: count 4 more, max id = the highest new id in VERIFY 1.
-- matches_journal must read true.
select c.as_of, c.stop, c.source_basis, c.binding, c.avg_cost,
       c.journal_buy_count, c.journal_buy_max_id, j.cnt as journal_count, j.mx as journal_max_id,
       (c.journal_buy_count = j.cnt and c.journal_buy_max_id = j.mx) as matches_journal
  from public.held_stop_carry c,
       (select count(*) as cnt, max(id) as mx from public.trades
         where upper(btrim(ticker)) = 'ANT'
           and (upper(action) like '%BUY%' or upper(action) like '%SPLIT%')) j
 where c.ticker = 'ANT';


-- VERIFY 2 (read-only; after "✅ Apply rebuild" in step e): expect #509 realized
-- about -367.46 (was -367.50), #524 within a cent of STEP 0c, and the ANT
-- holding's shares as STEP 0c.
select 'S' as k, id, ticker, shares, cost_basis, realized_pnl
  from public.trades where id in (509, 524)
union all
select 'H', null, ticker, shares, avg_cost, null
  from public.holdings where upper(ticker) = 'ANT'
 order by 1, 2;

-- VERIFY 2b (read-only; after the Rebuild): ANT's saved stop row still
-- matches the average cost at the cent (the half of its key the DO block
-- can't check). Expect avg_matches true; if false, the saved stop lapses at
-- the next EOD anyway (harmless, but the re-key was for nothing): tell the lead.
-- Expected holdings_avg about 103.7889. If its 3rd and 4th decimals read
-- exactly 50 (x.xx50), Postgres and the app round it differently: tell the
-- lead even if avg_matches is true.
select h.avg_cost as holdings_avg, c.avg_cost as saved_avg,
       round(h.avg_cost, 2) = round(c.avg_cost, 2) as avg_matches
  from public.holdings h join public.held_stop_carry c on c.ticker = upper(btrim(h.ticker))
 where upper(btrim(h.ticker)) = 'ANT';


-- UNDO (only if needed, and BEFORE the next EOD run; after it the 11-19
-- account row already holds ANT 15, so tell the lead): delete the five new
-- rows (VERIFY 1 lists their ids), then put #506 back from STEP 0's saved row
-- with INSERT ... OVERRIDING SYSTEM VALUE (trades.id is GENERATED ALWAYS AS
-- IDENTITY, docs/architecture.md; the lead writes the statement), put ANT's
-- saved stop row back on the old fingerprint with a guarded
--   update public.held_stop_carry set journal_buy_count = <old count>,
--          journal_buy_max_id = <old max id>
--    where ticker = 'ANT' and journal_buy_count = <new count>
--      and journal_buy_max_id = <new max id>;
-- (old = STEP 0e's re-run 'C' row, new = VERIFY 1b), before the next
-- weekday EOD run, then the Rebuild again.
-- =====================================================================

-- =====================================================================
-- DRISHTA — one-off journal correction: three SELL prices, two links, and
-- AAPL #523's real fill time
-- Written 2026-12-10 (docs/bug-register.md row TJDate; R6). Source: the
-- owner's 🧾 Journal vs Robinhood screenshot of 2026-12-10 (A5 of
-- docs/plans/r6-history-rows.md), the owner's read of Robinhood's order page
-- ("Filled 12:06 AM ET", Dec 4), and STEP 0 / 0b as the owner ran them the
-- same evening.
-- Review history: the first version (e01e68f1) moved AAPL to Thu 12-03 10:56
-- ET and expected the nightly repair to drop AAPL from the 12-03 account row
-- (Opus SHIP, 0 blocking, two rounds). The owner's STEP 0b then showed
-- Robinhood's ORDER at 12-03 22:14:11 ET, and the owner corrected the fill
-- to 12:06 AM ET on Fri 12-04 (Robinhood's overnight session). The 12-03
-- account row (cash read 16:19 ET) was therefore right to hold AAPL 4; this
-- version changes no account row. Opus re-review: SHIP, 0 blocking; its
-- non-blocking items adopted: AAPL left unlinked (below), Robinhood's raw
-- fill prices instead of the 2-dp copies.
--
-- Why:
--   AAPL #523  journal SELL 4 @ 349.00 at 12-04 10:04 ET (the moment it was
--              logged from the Act card; fill_time_typed false). Robinhood
--              6bdbf150…: SELL 4 @ 345.00, ordered 12-03 22:14 ET, filled
--              12-04 00:06 ET. Same ET day; the price is 4.00 a share high.
--   ABBV #521  journal SELL 3 @ 286.47 on 12-03. Robinhood 47ccfb29…: 285.495
--              (raw fill price; the record's 2-dp copy reads 285.50).
--   TER  #499  journal SELL 6 @ 225.27 on 11-17. Robinhood 1608c567…: 225.55.
--   All three unlinked; all three Robinhood records "dismissed", on no trade.
--   Net realized P&L effect, after the Rebuild: AAPL -16.00, ABBV -2.925, TER
--   +1.68.
--
-- Account rows are untouched. The nightly account-row repair counts a trade
-- as late for a past row only by id > journal_max_trade_id AND traded_at <=
-- cash_as_of. #523's new time (12-04 00:06 ET) is after the 12-03 row's
-- cutoff (16:19 ET), and every row from 12-04 on was written with
-- journal_max_trade_id >= 523 (12-04: 530). So #523 is late for no row,
-- before or after; guard 4 checks that. Price changes don't touch account rows
-- (they value shares at the close).
--
-- Why AAPL is NOT linked (ABBV and TER are): the Journal vs Robinhood
-- matcher dates a fill by its ORDER's ET date (12-03) and that day's session,
-- not by the fill (12-04); bug register row OvernightFillSession. Linked, #523
-- would read as a LINKED_DIFFERS "date" difference, which Home counts ("1
-- difference") until it leaves the matcher's 35-day lookback (~2027-01-08):
-- a false alarm for four weeks. Unlinked, with Robinhood's shares and price,
-- the matcher calls it REDATE, in the uncounted "Dates differ; the journal may
-- be right" group, whose text reads roughly "placed 10:14 PM ET … if the order
-- waited and filled on Dec 4, the journal is right": exactly this case. The
-- record is already dismissed, and its unique id stops any re-import, so the
-- missing link costs nothing. The journal keeps the true fill day.
--
-- What the DO block does (any failed check rolls the whole block back):
--   1. #523 / #521 / #499 still hold exactly STEP 0's values, unlinked;
--   2. the three Robinhood records (named by id, from STEP 0b) exist with the
--      expected ticker / action / shares / date, raw fill price within a cent
--      of STEP 0b's, and are on no trade (a re-run refuses at 1);
--   3. AAPL's fill time is not before the minute of Robinhood's order, is on
--      #523's own ET date (12-04), and none of the three rows ends up at
--      exactly midnight UTC (an imported or linked midnight time is
--      re-anchored to 16:00 ET, moving its ET date);
--   4. #523 is late for no account row, at its old time or its new one;
--   5. the change: all three take Robinhood's raw fill price; ABBV and TER
--      are linked; #523 moves to 12-04 00:06 ET with fill_time_typed = true (a
--      real fill time, from the owner) and stays unlinked. Shares unchanged.
--      The three SELLs' stored realized P&L is stale until the app's Rebuild.
--
-- OWNER STEPS, in order. Any evening 18:00-23:00 ET (not Sun 18:00-20:00).
-- Best before 12-22 (TER leaves the matcher's 35-day lookback). The Supabase
-- SQL editor shows only the LAST statement's result when several run at once,
-- so run each step alone. STEP 0 and STEP 0b were run and saved 2026-12-10.
--   a. In 📒 Trade Journal, open "⚠️ Fix drift between trades and holdings",
--      click "Run rebuild now" (preview only, writes nothing), note any SELL
--      corrections it already lists AND the "Recomputed holdings" table's avg
--      cost per ticker (a screenshot is fine), then Cancel. If #523, #521 or
--      #499 is already listed, stop and tell the lead.
--   b. Run STEP 0c alone and SAVE it.
--   c. Highlight the DO block and Run (expect "APPLIED: ...").
--   d. Run VERIFY 1 alone.
--   e. Repeat step a's preview, then check, BEFORE "✅ Apply rebuild":
--        - beyond whatever step a showed, exactly THREE new SELL corrections:
--          #523 AAPL realized 16.00 lower, #521 ABBV about 2.93 lower, #499
--          TER 1.68 higher (each to within a cent; basis equal to STEP 0's
--          cost_basis to the cent: 333.40, 296.00, 257.0367);
--        - no Removed, Added or Shares-changed lines;
--        - the "Recomputed holdings" table's avg cost for EVERY ticker equals
--          step a's to the cent.
--      If anything else appears, Cancel and tell the lead. Otherwise
--      "✅ Apply rebuild".
--   f. Run VERIFY 2 alone.
--   g. 💰 Account -> 🧾 Journal vs Robinhood: ABBV and TER should no longer
--      be listed; AAPL #523 appears only under "Dates differ; the journal may
--      be right" (no price note), and Home's difference count drops by the
--      three rows.
--   Note: Weekly Debrief / Monthly report text already generated keeps the
--   old figures until regenerated; Tax, Performance Review and Self Track
--   Record read trades live.
-- =====================================================================


-- STEP 0 (read-only; run 2026-12-10 and SAVED: the undo record).
-- 499 TER  SELL 6 @ 225.27, cost_basis 257.0367, realized -190.60,
--          traded_at 2026-11-17 19:41:54.669564+00, fill_time_typed false.
-- 521 ABBV SELL 3 @ 286.47, cost_basis 296.00, realized -28.59,
--          traded_at 2026-12-03 14:46:58.687801+00, fill_time_typed false.
-- 523 AAPL SELL 4 @ 349.00, cost_basis 333.40, realized 62.40,
--          traded_at 2026-12-04 15:04:29.864248+00, fill_time_typed false.
-- broker_txn_id NULL on all three.
select *, traded_at at time zone 'America/New_York' as et_time
  from public.trades where id in (499, 521, 523) order by id;


-- STEP 0b (read-only; run 2026-12-10 and SAVED): Robinhood's records.
-- 6bdbf150-ea04-4bb2-9cab-eee292e39c6d AAPL SELL 4 @ 345.0 (raw 345.0),
--   trade_date 2026-12-03, order 2026-12-03 22:14:11 ET, dismissed, on_trade 0
-- 47ccfb29-8381-496b-b294-aef84b6f2d0c ABBV SELL 3 @ 285.5 (raw 285.495),
--   trade_date 2026-12-03, order 09:44:29 ET, dismissed, on_trade 0
-- 1608c567-2016-4a60-b356-914fc124a673 TER SELL 6 @ 225.55 (raw 225.55),
--   trade_date 2026-11-17, order 10:48:37 ET, dismissed, on_trade 0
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


-- STEP 0c (read-only; run alone and SAVE: the before-picture of every SELL's
-- stored cost basis / realized P&L, and every holding).
select 'H' as k, ticker, shares, avg_cost, asset_type,
       null::bigint as id, null::numeric as cost_basis, null::numeric as realized_pnl
  from public.holdings
union all
select 'S', ticker, shares, price, null, id, cost_basis, realized_pnl
  from public.trades where upper(action) = 'SELL'
 order by 1, 2, 6;


-- DO block (run alone).
do $$
declare
    -- Robinhood's "Filled" time for the AAPL SELL 4: 12:06 AM ET on Fri
    -- 12-04 (owner 2026-12-10; minutes only; EST, UTC-5).
    v_fill      constant timestamptz := timestamptz '2026-12-04 00:06:00-05:00';
    c_aapl      constant text := '6bdbf150-ea04-4bb2-9cab-eee292e39c6d';
    c_abbv      constant text := '47ccfb29-8381-496b-b294-aef84b6f2d0c';
    c_ter       constant text := '1608c567-2016-4a60-b356-914fc124a673';
    n           int;
    v_aapl_px   numeric;  v_aapl_order timestamptz;
    v_abbv_px   numeric;
    v_ter_px    numeric;
begin
    -- 1. the three journal rows still hold exactly STEP 0's values, unlinked
    select count(*) into n from public.trades
     where id = 523 and upper(ticker) = 'AAPL' and upper(action) = 'SELL'
       and abs(shares - 4) < 1e-6 and abs(price - 349.00) < 0.005 and broker_txn_id is null
       and traded_at = timestamptz '2026-12-04 15:04:29.864248+00';
    if n <> 1 then raise exception 'AAPL #523 SELL 4 @ 349.00 at 12-04 10:04:29 ET (unlinked): expected 1 row, found %', n; end if;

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

    -- 2. the three Robinhood records, by id, as STEP 0b showed them
    select max(coalesce((raw_json->>'price')::numeric, price)),
           max((raw_json->>'trade_date')::timestamptz), count(*)
      into v_aapl_px, v_aapl_order, n
      from public.snaptrade_pending_imports
     where snaptrade_txn_id = c_aapl and upper(ticker) = 'AAPL' and upper(action) = 'SELL'
       and abs(shares - 4) < 1e-6 and trade_date = date '2026-12-03';
    if n <> 1 or abs(v_aapl_px - 345.00) > 0.01 then
        raise exception 'Robinhood record 6bdbf150 (AAPL SELL 4 @ 345.00, 12-03): found % row(s), price %', n, v_aapl_px; end if;

    select max(coalesce((raw_json->>'price')::numeric, price)), count(*) into v_abbv_px, n
      from public.snaptrade_pending_imports
     where snaptrade_txn_id = c_abbv and upper(ticker) = 'ABBV' and upper(action) = 'SELL'
       and abs(shares - 3) < 1e-6 and trade_date = date '2026-12-03';
    if n <> 1 or abs(v_abbv_px - 285.50) > 0.01 then
        raise exception 'Robinhood record 47ccfb29 (ABBV SELL 3 @ 285.50, 12-03): found % row(s), price %', n, v_abbv_px; end if;

    select max(coalesce((raw_json->>'price')::numeric, price)), count(*) into v_ter_px, n
      from public.snaptrade_pending_imports
     where snaptrade_txn_id = c_ter and upper(ticker) = 'TER' and upper(action) = 'SELL'
       and abs(shares - 6) < 1e-6 and trade_date = date '2026-11-17';
    if n <> 1 or abs(v_ter_px - 225.55) > 0.01 then
        raise exception 'Robinhood record 1608c567 (TER SELL 6 @ 225.55, 11-17): found % row(s), price %', n, v_ter_px; end if;

    select count(*) into n from public.trades where broker_txn_id in (c_aapl, c_abbv, c_ter);
    if n <> 0 then raise exception 'a Robinhood id is already on % trade row(s): not applying', n; end if;

    -- 3. the fill time, and no linked row at exactly midnight UTC
    if v_aapl_order is null or v_fill < date_trunc('minute', v_aapl_order) then
        raise exception 'v_fill % is before Robinhood''s order time % (or it is missing): not applying', v_fill, v_aapl_order; end if;
    if (v_fill at time zone 'America/New_York')::date <> date '2026-12-04' then
        raise exception 'v_fill % is not on #523''s ET date 12-04: not applying', v_fill; end if;
    if (v_fill at time zone 'UTC')::time = time '00:00:00' then
        raise exception 'v_fill is exactly midnight UTC (the app would re-anchor it): not applying'; end if;
    select count(*) into n from public.trades
     where id in (499, 521) and (traded_at at time zone 'UTC')::time = time '00:00:00';
    -- (#523 gets v_fill, checked above)
    if n <> 0 then raise exception '% row(s) to link have traded_at exactly 00:00:00 UTC: not applying', n; end if;

    -- 4. #523 is late for no account row, at its old time (10:04) or its new
    --    one (00:06); a row with no cash_as_of is judged by ET date (12-04)
    select count(*) into n from public.account_daily_snapshots
     where journal_max_trade_id is not null and journal_max_trade_id < 523
       and case when cash_as_of is not null then cash_as_of >= v_fill
                else snapshot_date >= date '2026-12-04' end;
    if n <> 0 then
        raise exception '% account row(s) written before #523 have a cutoff at or after 12-04 00:06 ET: not applying (tell the lead)', n; end if;

    -- 5. the change
    update public.trades set price = v_abbv_px, broker_txn_id = c_abbv where id = 521;
    update public.trades set price = v_ter_px,  broker_txn_id = c_ter  where id = 499;
    update public.trades
       set price = v_aapl_px, traded_at = v_fill, fill_time_typed = true   -- not linked (header)
     where id = 523;

    raise notice 'APPLIED: #521 ABBV -> % (linked), #499 TER -> % (linked), #523 AAPL -> % at % ET (unlinked)',
        v_abbv_px, v_ter_px, v_aapl_px, v_fill at time zone 'America/New_York';
end $$;


-- VERIFY 1 (read-only; run alone, right after the DO block): expect #499 TER
-- 6 @ 225.55 (11-17 14:41 ET) and #521 ABBV 3 @ 285.495 (12-03 09:46 ET),
-- both linked, fill_time_typed false; #523 AAPL 4 @ 345.00 at 2026-12-04
-- 00:06 ET, broker_txn_id still NULL, fill_time_typed true; cost_basis /
-- realized_pnl as STEP 0 (the Rebuild corrects realized).
select id, ticker, action, shares, price, cost_basis, realized_pnl, fill_time_typed,
       traded_at at time zone 'America/New_York' as et_time, broker_txn_id
  from public.trades where id in (499, 521, 523) order by id;


-- VERIFY 2 (read-only; run alone, AFTER "✅ Apply rebuild"): expect
-- cost_basis as STEP 0 (257.0367, 296.00, 333.40, to the cent); realized_pnl
-- -188.92 (#499, was -190.60), -31.515 (#521, was -28.59; the app may show
-- -31.51 or -31.52), 46.40 (#523, was 62.40), each to within a cent. Holdings avg_cost = step a's Recomputed
-- holdings avg cost.
select id, ticker, action, shares, price, cost_basis, realized_pnl
  from public.trades where id in (499, 521, 523) order by id;


-- UNDO (only if needed): put the three rows back from STEP 0, then, if
-- "✅ Apply rebuild" already ran, run the Rebuild again.
-- update public.trades set price = 286.47, broker_txn_id = null where id = 521;
-- update public.trades set price = 225.27, broker_txn_id = null where id = 499;
-- update public.trades set price = 349.00, fill_time_typed = false,
--        traded_at = timestamptz '2026-12-04 15:04:29.864248+00' where id = 523;
-- =====================================================================


-- =====================================================================
-- APPLIED 2026-12-10 evening (~21:35 ET) by the owner.
-- STEP 0 / 0b: as transcribed above. Step a was skipped (forgotten); covered
-- by step e's preview listing ONLY #499 / #521 / #523 (so nothing was pending
-- before) and its Recomputed holdings matching STEP 0c's holdings table on all
-- 10 tickers (shares and avg cost). STEP 0c: matched STEP 0 for the three rows.
-- DO block: "Success. No rows returned" (no error). VERIFY 1: #499 TER 225.55
-- linked 1608c567…, #521 ABBV 285.495 linked 47ccfb29…, #523 AAPL 345.0 at
-- 2026-12-04 00:06:00 ET, fill_time_typed true, unlinked. Rebuild preview:
-- "Realized-P&L corrections to apply (3)": 499 -190.60 -> -188.92 (basis
-- 257.04), 521 -28.59 -> -31.51 (296.00), 523 +62.40 -> +46.40 (333.40); no
-- holdings changes. Applied. VERIFY 2: -188.92 / -31.51 / 46.4, bases
-- unchanged. Net realized -17.24. Pending: step g (matcher page glance).
-- =====================================================================

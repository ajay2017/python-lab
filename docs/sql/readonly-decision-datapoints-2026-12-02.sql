-- Four read-only datapoints (offered 2026-12-01; written 2026-12-02 for LeverageLimits,
-- BuyWindowSplit Part 1 and the protective-email work). SELECT only; nothing is written.
-- Run each block ALONE in the Supabase SQL editor (it shows only the last result) and
-- paste the output back.
--
-- Trade dates: every block repeats the same `t` CTE. It dates a trade by its ET day, and
-- dates a date-only broker import (stored as midnight UTC) by its UTC day. This is the
-- pattern from readonly-tjdate-p0-probe.sql Q7, an approximation of
-- stock_analyzer/trade_time.normalize_traded_at.
-- Prices after a trade come from daily_snapshots, which only has rows for tickers HELD
-- at that day's EOD. A forward close is NULL once the name is fully sold, and the counts
-- say how many were still held. Returns are raw, NOT vs SPY (SPY isn't in these tables).
-- "Sessions" = account_daily_snapshots dates (one EOD row per trading day).

-- D1 leverage at the time of a buy vs how the buy went
-- Leverage = the last EOD account_daily_snapshots.leverage BEFORE the buy's date (the
-- figure on screen that morning). The buckets are for display only, not policy values.
with t as (
  select id, upper(ticker) tk, upper(action) act, shares, price,
    case when to_char(traded_at at time zone 'UTC','HH24:MI:SS.US')='00:00:00.000000'
          and (broker_txn_id is not null or notes ilike '%Robinhood import%' or notes ilike '%RH text import%'
               or notes ilike '%RH screenshot%')
         then (traded_at at time zone 'UTC')::date else (traded_at at time zone 'America/New_York')::date end et_date
  from trades),
sess as (select snapshot_date d, row_number() over (order by snapshot_date) n from account_daily_snapshots),
b as (
  select t.id, t.tk, t.et_date, t.price, t.shares * t.price dollars,
    (select s.leverage from account_daily_snapshots s where s.snapshot_date < t.et_date
      order by s.snapshot_date desc limit 1) lev,
    (select min(n) from sess where sess.d >= t.et_date) n0
  from t where t.act = 'BUY'),
f as (
  select b.*,
    (select d.close_price from daily_snapshots d join sess on sess.d = d.snapshot_date
      where upper(d.ticker) = b.tk and sess.n = b.n0 + 10) c10,
    (select d.close_price from daily_snapshots d join sess on sess.d = d.snapshot_date
      where upper(d.ticker) = b.tk and sess.n = b.n0 + 30) c30
  from b)
select case when lev is null then '0 unknown' when lev < 1.5 then '1 <1.5x' when lev < 2.0 then '2 1.5-2.0x'
            when lev < 2.5 then '3 2.0-2.5x' when lev <= 3.0 then '4 2.5-3.0x' else '5 >3.0x' end lev_bucket,
       count(*) n_buys, count(distinct tk) n_tickers, round(sum(dollars)) buy_dollars,
       min(et_date) first_d, max(et_date) last_d,
       count(c10) held_at_10, round(100 * percentile_cont(0.5) within group (order by c10 / price - 1)::numeric, 1) med_ret10_pct,
       count(c30) held_at_30, round(100 * percentile_cont(0.5) within group (order by c30 / price - 1)::numeric, 1) med_ret30_pct
from f group by 1 order by 1;

-- D2 budget reserved by an emailed size but never bought
-- One row per allocation (first writer wins per budget_date + ticker). "Bought" = journal
-- BUY dollars of that ticker on the budget day / within the next 3 calendar days.
with t as (
  select upper(ticker) tk, upper(action) act, shares, price,
    case when to_char(traded_at at time zone 'UTC','HH24:MI:SS.US')='00:00:00.000000'
          and (broker_txn_id is not null or notes ilike '%Robinhood import%' or notes ilike '%RH text import%'
               or notes ilike '%RH screenshot%')
         then (traded_at at time zone 'UTC')::date else (traded_at at time zone 'America/New_York')::date end et_date
  from trades),
a as (
  select al.budget_date, upper(al.ticker) tk, al.source, al.dollars, al.composite_score,
    coalesce((select sum(t.shares * t.price) from t where t.tk = upper(al.ticker) and t.act = 'BUY'
              and t.et_date = al.budget_date), 0) bought_same_day,
    coalesce((select sum(t.shares * t.price) from t where t.tk = upper(al.ticker) and t.act = 'BUY'
              and t.et_date > al.budget_date and t.et_date <= al.budget_date + 3), 0) bought_next_3d
  from new_position_budget_allocations al)
select budget_date, tk, source, round(dollars) allocated, composite_score,
       round(bought_same_day) bought_same_day, round(bought_next_3d) bought_next_3d,
       case when bought_same_day > 0 then 'bought' when bought_next_3d > 0 then 'bought later' else 'never bought' end outcome
from a order by budget_date desc, tk;

-- D2b the same, one row per budget day
with t as (
  select upper(ticker) tk, upper(action) act, shares, price,
    case when to_char(traded_at at time zone 'UTC','HH24:MI:SS.US')='00:00:00.000000'
          and (broker_txn_id is not null or notes ilike '%Robinhood import%' or notes ilike '%RH text import%'
               or notes ilike '%RH screenshot%')
         then (traded_at at time zone 'UTC')::date else (traded_at at time zone 'America/New_York')::date end et_date
  from trades),
a as (
  select al.budget_date, al.dollars, al.basis_dollars, al.budget_pct,
    exists (select 1 from t where t.tk = upper(al.ticker) and t.act = 'BUY' and t.et_date = al.budget_date) bought
  from new_position_budget_allocations al)
select budget_date, count(*) n_alloc, count(*) filter (where bought) n_bought,
       round(sum(dollars)) allocated, round(sum(dollars) filter (where not bought)) unbought,
       round(max(basis_dollars) * max(budget_pct) / 100) budget_dollars
from a group by 1 order by 1 desc;

-- D3 sells with no app call, and what the price did after a PARTIAL sell
-- App call = an exit_signals TRIM / EXIT / RISK_OFF row, or a sell-type recommendations
-- row (beta_trim, rebal_trim, sector_concentration, single_name_concentration), on that
-- ticker in the 7 calendar days up to and including the sell date. WATCH is not a call.
-- drift10 = close 10 sessions after the sell vs the sell price, only if still held.
with t as (
  select id, upper(ticker) tk, upper(action) act, shares, price, trigger_type, realized_pnl,
    case when to_char(traded_at at time zone 'UTC','HH24:MI:SS.US')='00:00:00.000000'
          and (broker_txn_id is not null or notes ilike '%Robinhood import%' or notes ilike '%RH text import%'
               or notes ilike '%RH screenshot%')
         then (traded_at at time zone 'UTC')::date else (traded_at at time zone 'America/New_York')::date end et_date
  from trades),
calls as (
  select upper(ticker) tk, signal_date d, signal_type kind from exit_signals
    where signal_type in ('TRIM', 'EXIT', 'RISK_OFF')
  union all
  select upper(ticker), rec_date, rec_type from recommendations
    where rec_type in ('beta_trim', 'rebal_trim', 'sector_concentration', 'single_name_concentration')),
sess as (select snapshot_date d, row_number() over (order by snapshot_date) n from account_daily_snapshots),
s as (
  select t.*, t.shares * t.price dollars,
    (select string_agg(distinct c.kind, ',') from calls c
      where c.tk = t.tk and c.d between t.et_date - 7 and t.et_date) app_calls_7d,
    (select d.close_price from daily_snapshots d join sess on sess.d = d.snapshot_date
      where upper(d.ticker) = t.tk
        and sess.n = (select min(n) from sess where sess.d >= t.et_date) + 10) c10
  from t where t.act = 'SELL')
select id, et_date, tk, shares, round(price, 2) price, round(dollars) dollars, trigger_type,
       round(realized_pnl) realized_pnl, coalesce(app_calls_7d, '(none)') app_calls_7d,
       round(100 * (c10 / price - 1)::numeric, 1) drift10_pct
from s order by (app_calls_7d is null) desc, et_date desc;

-- D3b summary of D3
with t as (
  select upper(ticker) tk, upper(action) act, shares, price, trigger_type, realized_pnl,
    case when to_char(traded_at at time zone 'UTC','HH24:MI:SS.US')='00:00:00.000000'
          and (broker_txn_id is not null or notes ilike '%Robinhood import%' or notes ilike '%RH text import%'
               or notes ilike '%RH screenshot%')
         then (traded_at at time zone 'UTC')::date else (traded_at at time zone 'America/New_York')::date end et_date
  from trades),
calls as (
  select upper(ticker) tk, signal_date d from exit_signals where signal_type in ('TRIM', 'EXIT', 'RISK_OFF')
  union all
  select upper(ticker), rec_date from recommendations
    where rec_type in ('beta_trim', 'rebal_trim', 'sector_concentration', 'single_name_concentration'))
select case when exists (select 1 from calls c where c.tk = t.tk and c.d between t.et_date - 7 and t.et_date)
            then 'app call' else 'no app call' end cell,
       coalesce(trigger_type, '(null)') trigger_type,
       count(*) n_sells, count(distinct tk) n_tickers, round(sum(shares * price)) dollars,
       round(sum(realized_pnl)) realized_pnl, min(et_date) first_d, max(et_date) last_d
from t where act = 'SELL' group by 1, 2 order by 1, 2;

-- D4 protective call -> first sell (how long it took to act)
-- An episode = the first day of a TRIM / EXIT / RISK_OFF run on one ticker (a gap of more
-- than 5 calendar days starts a new one). exit_signals is the daily capture, so this
-- measures signal day -> first SELL on or after it, not the email itself (the 8 AM email
-- goes out on a new or changed set). "no sell yet" includes calls that cleared on their own.
with t as (
  select upper(ticker) tk, upper(action) act,
    case when to_char(traded_at at time zone 'UTC','HH24:MI:SS.US')='00:00:00.000000'
          and (broker_txn_id is not null or notes ilike '%Robinhood import%' or notes ilike '%RH text import%'
               or notes ilike '%RH screenshot%')
         then (traded_at at time zone 'UTC')::date else (traded_at at time zone 'America/New_York')::date end et_date
  from trades),
sig as (
  select upper(ticker) tk, signal_type kind, signal_date d,
    lag(signal_date) over (partition by upper(ticker), signal_type order by signal_date) prev
  from exit_signals where signal_type in ('TRIM', 'EXIT', 'RISK_OFF')),
ep as (
  select tk, kind, d start_d,
    (select min(t.et_date) from t where t.tk = sig.tk and t.act = 'SELL' and t.et_date >= sig.d) first_sell
  from sig where prev is null or d - prev > 5)
select kind, count(*) n_episodes, count(distinct tk) n_tickers,
       count(*) filter (where first_sell = start_d) sold_same_day,
       count(*) filter (where first_sell - start_d between 1 and 3) sold_1_3d,
       count(*) filter (where first_sell - start_d between 4 and 10) sold_4_10d,
       count(*) filter (where first_sell - start_d > 10) sold_later,
       count(*) filter (where first_sell is null) no_sell_yet,
       min(start_d) first_d, max(start_d) last_d
from ep group by 1 order by 1;

-- D4b the EXIT / RISK_OFF / TRIM episodes not acted on within 3 days (added 2026-12-02
-- after D4). signal_days = how many days the call fired between its start and the first
-- sell (or today): high = it kept firing unanswered; 1-2 = a blip that cleared.
with t as (
  select upper(ticker) tk, upper(action) act,
    case when to_char(traded_at at time zone 'UTC','HH24:MI:SS.US')='00:00:00.000000'
          and (broker_txn_id is not null or notes ilike '%Robinhood import%' or notes ilike '%RH text import%'
               or notes ilike '%RH screenshot%')
         then (traded_at at time zone 'UTC')::date else (traded_at at time zone 'America/New_York')::date end et_date
  from trades),
sig as (
  select upper(ticker) tk, signal_type kind, signal_date d,
    lag(signal_date) over (partition by upper(ticker), signal_type order by signal_date) prev
  from exit_signals where signal_type in ('TRIM', 'EXIT', 'RISK_OFF')),
ep as (
  select tk, kind, d start_d,
    (select min(t.et_date) from t where t.tk = sig.tk and t.act = 'SELL' and t.et_date >= sig.d) first_sell
  from sig where prev is null or d - prev > 5)
select ep.kind, ep.tk, ep.start_d, ep.first_sell, ep.first_sell - ep.start_d days_to_sell,
  (select count(*) from exit_signals e where upper(e.ticker) = ep.tk and e.signal_type = ep.kind
     and e.signal_date between ep.start_d and coalesce(ep.first_sell, current_date)) signal_days,
  (select max(e.signal_date) from exit_signals e where upper(e.ticker) = ep.tk and e.signal_type = ep.kind
     and e.signal_date between ep.start_d and coalesce(ep.first_sell, current_date)) last_signal
from ep where ep.first_sell is null or ep.first_sell - ep.start_d > 3
order by ep.start_d;

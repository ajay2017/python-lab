-- R5 C7 (LadderPeakJournal): how often does the deterioration ladder judge a held name
-- on the 63-bar fallback peak instead of the peak since your buy? SELECT only; nothing
-- is written. Run each block ALONE in the Supabase SQL editor (it shows only the last
-- result) and paste the output back. Plan: docs/plans/r5-held-stops-splits.md, C7.
--
-- Background: exit_advisor.classify_deterioration_tier takes its peak from the open
-- journal lots (basis "entry"). Only an unreadable journal, a held name with no journal
-- BUY, or a lots failure falls back to the last DETERIORATION_PEAK_FALLBACK_BARS (63)
-- bars, whose peak can predate the buy. An unreadable-journal day can't be recovered
-- from the database, so those days are unmeasured here.
--
-- Approximation (say so in the readout): "basis" below is the journal's net shares for
-- the ticker on the signal's date (BUY minus SELL, by ET trade date; SPLIT rows ignored).
-- Net > 0 = the app would have had open lots (entry basis); otherwise no journal BUY
-- covers the position (fallback basis). M1 counts a name sold ON the signal day as
-- fallback; M2's net_before_day column separates those (added 2026-12-09 after the M1
-- readout, before M2 was run). Trade ET dates use the same `t` CTE as
-- readonly-decision-datapoints-2026-12-02.sql.
--
-- DECISION RULE, written 2026-12-09 BEFORE reading the results:
--   * M1 fallback rows = 0 and M3 = 0  -> close LadderPeakJournal won't-fix (the card
--     and email caveat added 2026-11-29 is enough).
--   * at least one fallback EXIT row whose held-run drawdown (M2 dd_held_run_pct) is
--     below that day's EXIT trigger (the lead recomputes the trigger from the name's
--     ATR that day; the table does not store it) -> planner for a fallback-peak fix
--     (cap the window to the held run).
--   * otherwise -> keep the caveat and close the row.

-- M1: every TRIM / EXIT signal since 2026-07-18 with its approximate peak basis
with t as (
  select upper(ticker) tk, upper(action) act, shares,
    case when to_char(traded_at at time zone 'UTC','HH24:MI:SS.US')='00:00:00.000000'
          and (broker_txn_id is not null or notes ilike '%Robinhood import%' or notes ilike '%RH text import%'
               or notes ilike '%RH screenshot%')
         then (traded_at at time zone 'UTC')::date else (traded_at at time zone 'America/New_York')::date end et_date
  from trades),
s as (
  select upper(e.ticker) tk, e.signal_date, upper(e.signal_type) typ, e.dd_from_peak_pct, e.price_at_signal,
    coalesce((select sum(case when t.act='BUY' then t.shares when t.act='SELL' then -t.shares else 0 end)
              from t where t.tk = upper(e.ticker) and t.et_date <= e.signal_date), 0) journal_net
  from exit_signals e
  where upper(e.signal_type) in ('TRIM','EXIT') and e.signal_date >= date '2026-07-18')
select case when journal_net > 0 then 'entry' else 'fallback' end basis, typ,
       count(*) n_rows, count(distinct tk) n_tickers, min(signal_date) first_day, max(signal_date) last_day
from s group by 1, 2 order by 1, 2;

-- M2: each fallback row from M1, with the peak of the continuous held run from
-- daily_snapshots (EOD closes while held) vs the drawdown the app recorded.
-- Held run = the snapshot days back from the signal date with no missing session
-- (sessions = account_daily_snapshots dates).
with t as (
  select upper(ticker) tk, upper(action) act, shares,
    case when to_char(traded_at at time zone 'UTC','HH24:MI:SS.US')='00:00:00.000000'
          and (broker_txn_id is not null or notes ilike '%Robinhood import%' or notes ilike '%RH text import%'
               or notes ilike '%RH screenshot%')
         then (traded_at at time zone 'UTC')::date else (traded_at at time zone 'America/New_York')::date end et_date
  from trades),
s as (
  select upper(e.ticker) tk, e.signal_date, upper(e.signal_type) typ, e.dd_from_peak_pct, e.price_at_signal,
    coalesce((select sum(case when t.act='BUY' then t.shares when t.act='SELL' then -t.shares else 0 end)
              from t where t.tk = upper(e.ticker) and t.et_date <= e.signal_date), 0) journal_net,
    coalesce((select sum(case when t.act='BUY' then t.shares when t.act='SELL' then -t.shares else 0 end)
              from t where t.tk = upper(e.ticker) and t.et_date < e.signal_date), 0) net_before_day
  from exit_signals e
  where upper(e.signal_type) in ('TRIM','EXIT') and e.signal_date >= date '2026-07-18'),
fb as (select * from s where journal_net <= 0),
gap as (  -- the latest session before the signal on which the ticker had no EOD snapshot
  select fb.tk, fb.signal_date,
    (select max(a.snapshot_date) from account_daily_snapshots a
      where a.snapshot_date < fb.signal_date
        and not exists (select 1 from daily_snapshots d where upper(d.ticker) = fb.tk and d.snapshot_date = a.snapshot_date)
    ) last_unheld
  from fb)
select fb.tk, fb.signal_date, fb.typ, fb.dd_from_peak_pct dd_recorded_pct, fb.price_at_signal,
  fb.net_before_day,  -- > 0: the name was sold on the signal day, so the app still had open lots (entry basis)
  gap.last_unheld,
  (select max(d.close_price) from daily_snapshots d
    where upper(d.ticker) = fb.tk and d.snapshot_date <= fb.signal_date
      and (gap.last_unheld is null or d.snapshot_date > gap.last_unheld)) held_run_peak,
  round(100.0 * (1 - fb.price_at_signal / nullif((select max(d.close_price) from daily_snapshots d
    where upper(d.ticker) = fb.tk and d.snapshot_date <= fb.signal_date
      and (gap.last_unheld is null or d.snapshot_date > gap.last_unheld)), 0)), 2) dd_held_run_pct
from fb join gap on gap.tk = fb.tk and gap.signal_date = fb.signal_date
order by fb.signal_date, fb.tk;

-- M2b (added 2026-12-09 after the M2 readout): ENVA 2026-09-18 is the only fallback row
-- whose recorded drawdown (21.0%) differs from its held-run drawdown (0.00%). Is the
-- 2026-09-14 gap a real not-held day (bought ~09-15) or a missing snapshot inside a
-- longer hold? Block 1: ENVA's EOD snapshot per session, with that day's journal rows.
select a.snapshot_date, d.shares, d.close_price,
  (select string_agg(upper(t.action)||' '||t.shares||' @ '||t.price||coalesce(' ('||t.notes||')',''), '; ')
     from trades t where upper(t.ticker) = 'ENVA'
      and (t.traded_at at time zone 'America/New_York')::date = a.snapshot_date) journal_that_day
from account_daily_snapshots a
left join daily_snapshots d on d.snapshot_date = a.snapshot_date and upper(d.ticker) = 'ENVA'
where a.snapshot_date between date '2026-06-15' and date '2026-09-25'
order by 1;

-- M2b block 2: every ENVA journal row, any date
select traded_at, upper(action) act, shares, price, notes
from trades where upper(ticker) = 'ENVA' order by traded_at;

-- M3: names held today that no open journal BUY covers (they would use the fallback peak)
with t as (
  select upper(ticker) tk, upper(action) act, shares
  from trades)
select upper(h.ticker) tk, h.shares holdings_shares,
  coalesce((select sum(case when t.act='BUY' then t.shares when t.act='SELL' then -t.shares else 0 end)
            from t where t.tk = upper(h.ticker)), 0) journal_net
from holdings h
where coalesce((select sum(case when t.act='BUY' then t.shares when t.act='SELL' then -t.shares else 0 end)
                from t where t.tk = upper(h.ticker)), 0) <= 0
order by 1;

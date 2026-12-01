-- Signal calibration Phase 0: read-only sizing queries (docs/plans/signal-calibration.md §12).
-- Run each block alone in the Supabase SQL editor. SELECT only; nothing is written.
-- Literals: 65 = COMPOSITE_BUY, 44 = COMPOSITE_HOLD (stock_analyzer/constants.py at 2026-11-30).

-- Q0.1 recommendations inventory: populations, pillar coverage, range restriction
select rec_type, weights_version, count(*) n_rows, count(distinct upper(ticker)) n_tickers,
       min(rec_date) first_d, max(rec_date) last_d,
       count(t_score) n_t, count(bq_score) n_bq, count(val_score) n_val, count(s_score) n_s,
       count(momentum_score) n_mom, count(price_at_surface) n_priced,
       count(*) filter (where composite_score < 65) n_below_buy,
       count(*) filter (where composite_score is null) n_no_composite
from recommendations group by 1,2 order by 1,2;

-- Q0.2 the historical control: buy_candidate by composite side x momentum side
select case when composite_score is null then 'no_composite'
            when composite_score >= 65 then 'composite_pass' else 'composite_reject' end cell,
       case when momentum_score is null then 'no_mom'
            when momentum_score >= 65 then 'mom_ge_65' else 'mom_lt_65' end mom,
       count(*) n_rows, count(distinct upper(ticker)) n_tickers, min(rec_date), max(rec_date),
       count(*) filter (where t_score is not null and bq_score is not null and val_score is not null) n_full_pillars,
       count(price_at_surface) n_priced
from recommendations
where rec_type = 'buy_candidate' and weights_version = 2
  and lower(coalesce(asset_type, '')) <> 'etf'
group by 1,2 order by 1,2;

-- Q0.3 how many of the 70 sessions (2026-07-09..10-15) had buy_candidate rows
select count(distinct rec_date) days_with_rows, min(rec_date), max(rec_date)
from recommendations where rec_type = 'buy_candidate' and weights_version = 2;

-- Q0.4 score_history coverage
select count(*) n_rows, count(distinct ticker) n_tickers, count(distinct score_date) n_days,
       min(score_date), max(score_date), count(t_score) n_t, count(bq_score) n_bq,
       count(val_score) n_val, count(s_score) n_s,
       count(*) filter (where composite < 65) n_below_buy,
       count(*) filter (where composite < 44) n_below_hold
from score_history;

-- Q0.5 sentiment_history: headline cap and buzz NULL rate (two queries)
select headline_count, count(*) from sentiment_history group by 1 order by 1;

select count(*) n, count(vader_compound) n_vader, count(bullish_pct) n_bull, count(buzz_score) n_buzz,
       count(distinct ticker) n_tickers, min(snap_date), max(snap_date) from sentiment_history;

-- Q0.6 analyst_target_snapshots coverage
select count(*) n, count(distinct ticker) n_tickers, count(distinct snapshot_date) n_days,
       min(snapshot_date), max(snapshot_date), count(target_mean) n_target from analyst_target_snapshots;

-- Q0.7 episode rate per month in the control (approx: a gap of more than 5 calendar days starts a new episode)
with bc as (
  select upper(ticker) t, rec_date, composite_score,
         lag(rec_date) over (partition by upper(ticker) order by rec_date) prev
  from recommendations
  where rec_type = 'buy_candidate' and weights_version = 2
    and lower(coalesce(asset_type, '')) <> 'etf')
select date_trunc('month', rec_date)::date mon,
       case when composite_score is null then 'no_composite'
            when composite_score >= 65 then 'composite_pass' else 'composite_reject' end cell,
       count(*) calls, count(*) filter (where prev is null or rec_date - prev > 5) approx_episodes,
       count(distinct t) tickers
from bc group by 1,2 order by 1,2;

-- Q0.8 universe size, and whether TSLA is in it (if not, no weight change could have shown it)
select r.name, r.as_of, count(t.tk) n_tickers, bool_or(t.tk = 'TSLA') has_tsla
from reference_tables r
cross join lateral jsonb_each(r.payload) b
cross join lateral jsonb_array_elements_text(
  case when jsonb_typeof(b.value) = 'array' then b.value else '[]'::jsonb end) t(tk)
where r.name in ('sector_universe', 'discovery_universe')
group by r.name, r.as_of;

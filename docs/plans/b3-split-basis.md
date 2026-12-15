# B3 split trio: split basis by ratio, not by date

**Status (2026-12-14, late evening): DONE. C2 built (log-time tick `trade_entry_checks.split_row_order_finding`, Rebuild preview hidden-row line `split_row_notice.rows_hidden_by_split`, C1 review carry-overs; Opus SHIP, 0 blocking) and the docs synced (F-04, F-25d, architecture, User Guide, register, shipped-log). Residuals registered: SplitPreBuyDatedAfterEx, SplitCheckEdgeCases.** Earlier: **Status (2026-12-14, evening): C1 BUILT (ratio basis + Apply guard; `split_basis.py`, gate file 181; Opus FIX-FIRST r1: Yahoo lookback window vs the journal ratio, fixed by a window fallback; owner moved the share floor into constants.py as `SPLIT_BASIS_SHARE_AGREE_FLOOR_SH`). Open: C2 (log-time and Rebuild-preview warnings), then the docs listed below. Named residual registered: SplitPreBuyDatedAfterEx.** Earlier: **Status (2026-12-13, evening): DESIGNED; owner answered 2026-12-13 after a lead risk check: Q1 = the broker check at Apply is a TICK-to-confirm warning, not a refusal (Robinhood / SnapTrade can lag a split by a day or more, and the once-a-day 11:00 ET snapshot would then hard-block a needed Apply; guards (a)–(c) and the ratio rule already cover the double-halving case); Q2 = tick; Q3 = reuse `SPLIT_PREVIEW_RATIO_REL_TOL` (a reverse split paid partly in cash fails the share-ratio check and falls back to the C4 date rule). Probe query 2 (rows hidden by a SPLIT row): no rows. Query 1 (SPLIT rows): no rows, so Apply Adjustment has never been used and prod has no exposure today; the fix protects future splits. Nothing built.** Opus planner (claude-opus-5-5) verdict PROCEED WITH CHANGES. Bug register rows SplitBrokerAdjusted, SplitRowRedated, SplitBackdatedPostSplitTrade (B3 in `docs/reviews/2026-12-13-register-reassessment.md`). The lead has not yet spot-checked the planner's code claims; that happens when the build spec is written.

## Corrections to the brief (planner)

- **ANT #506 (2026-12-10/11) was not a stock split.** `docs/sql/journal-fix-2026-12-10-ant-506-split.sql` split one journal BUY row into its five Robinhood fills. Its guard 3 refuses to run if any ANT SPLIT row exists, and the MRVL file has the same guard. No file in the repo shows that prod holds a SPLIT row.
- **"Rebaseline" is not app code.** It is a SQL recipe: wipe the trades, insert one synthetic BUY per holding dated today, then Rebuild. The rule below covers it through the position's start date.

## Q1 rule: SplitBrokerAdjusted + SplitRowRedated (chunk C1)

A new pure gate module, `stock_analyzer/split_basis.py` (no I/O, no clock).

`by_ticker(trades_df) -> dict | None` replays each ticker exactly as `db.recalculate_from_trades` does: ISO8601 UTC `traded_at`, then `id`; a SPLIT row overwrites. It returns `{T: {start, journal_ratio, shares, recorded_through}}`.
- `start` is the ET date of the first BUY after the position was last flat.
- `journal_ratio` multiplies, over the open position's SPLIT rows, `running_avg_cost_before / split.price`. A row counts only when its share ratio agrees within `max(0.01 sh, SPLIT_PREVIEW_RATIO_REL_TOL × shares)`. A row that disagrees makes `journal_ratio` None.
- An unreadable journal returns None.

`pending(basis_t, yahoo_splits)`:
- The Yahoo splits in scope are those with an ex-date ≥ `start`. A split on the day of the first BUY counts, so a tie fails toward withholding.
- `p = cumulative_ratio(in-scope) / journal_ratio`.
- |p − 1| ≤ tol → **reflected**: no flag.
- Otherwise, if p equals the product of the latest k in-scope splits → those k splits are pending.
- Otherwise, or when `journal_ratio` or `start` is None → **fallback**: today's C4 date rule (`splits_after(recorded_through)`).

`detect_split_adjustment` gains a `basis=` argument; the 35% / 60% number checks are unchanged. `detect_portfolio_splits` and `headless_alert_engine` (~169-177) both switch to `by_ticker`, so the app and the cron decide alike. Anything inconsistent falls back to today's behaviour.

**Hard guard at Apply.** `apply_guard(flag, holdings_row, basis_t, broker_entry)` in `split_basis.py`. Apply is refused, with a visible reason, when any of these holds:
- (a) the journal is unreadable (today's rule);
- (b) the fresh holdings shares or cost differ from the flag's `orig_*` (a stale flag);
- (c) the holdings shares differ from the journal replay's shares by more than `BROKER_DRIFT_SHARE_TOL` ("holdings and journal disagree; fix drift first");
- (d) **owner 2026-12-13: a tick, not a refusal.** A broker snapshot captured on an ET date ≥ the split date shows the ticker within tolerance of the holdings shares: Apply needs a tick under a dated warning ("Robinhood showed N shares on <date>, the same as your holdings: if Robinhood already applied the split, don't Apply").

When the broker check can't run, (d) shows nothing. (a)–(c) only add refusals; (d) only adds a tick.

**Named residual (to register).** A pre-split BUY logged with a date after the ex-date reads as already reflected, so no flag fires. Its cost then reads about 2× high: P&L shows a false large loss and deterioration calls run on it. The Robinhood count line (2× the shares) stays visible.

## Q2: SplitBackdatedPostSplitTrade, warn at log time (chunk C2)

Don't replay a SPLIT as a ratio:
- No ratio is stored.
- A SPLIT row's time is the Apply moment, not the ex-date.
- Four sibling replays use overwrite semantics: `capital_vs_margin` ~699, `daily_pnl._journal_shares_at` ~359, `ticker_history` ~548, and `account_snapshot_repair`, which refuses splits.

This design changes no replay, so it carries no migration risk.

The changes:
- `split_row_notice.rows_hidden_by_split(trades_df) -> list | None` lists same-ticker BUY/SELL rows that have an id above a SPLIT row's id and an earlier `traded_at`.
- Wire it into `preview_split_warnings`: the Rebuild preview names those rows and needs a tick.
- Add a `trade_entry_checks` finding when a new BUY/SELL for T is timed before T's latest SPLIT row's `traded_at`, on any day. It needs a tick (through `trade_confirm`).

## Chunks

Two chunks, both Opus-reviewed, run one after the other because both touch app.py:
- **C1:** `split_basis.py` (new gate file, with its line in `docs/review-policy.md`), `split_detector.py`, `headless_alert_engine.py`, and the app.py Apply wiring (~7611).
- **C2:** `split_row_notice.py`, `trade_entry_checks.py`, and the minimal app.py wiring.

## Owner questions (planner's recommendation first)

1. Include the broker veto at Apply (guard d)? Recommended: **yes**. It is the only check against Robinhood's actual count.
2. Should the log-time finding block the save or ask for a tick? Recommended: **tick**.
3. Reuse `SPLIT_PREVIEW_RATIO_REL_TOL` (0.005) for the ratio match? Recommended: **yes**, with no new constant (a policy reuse, so it needs the owner's approval).
4. Owner action: run the read-only probe below. If it returns nothing, prod has no exposure today.

## Tests the build must include

**Ratio rule:**
- an applied 2:1, then a 40% fall → no flag;
- a SPLIT row redated to before the ex-date → no flag;
- a Yahoo date moved past the SPLIT row → no flag;
- a rebaseline BUY dated after the ex-date → no flag;
- the first BUY on the ex-date → the split counts;
- an applied 2:1, then an unapplied 2:1 → flags with 2;
- 3:2 and 1:10 splits;
- fractional shares whose rounding breaks the ratio agreement → C4 fallback;
- an unreadable journal → the blind rule;
- the position goes flat and is bought again → `start` resets.

**Apply guard:**
- (a)–(d), each at its boundary: at exactly `BROKER_DRIFT_SHARE_TOL` and just past it;
- a broker snapshot captured the evening before the ex-date is not used;
- a None broker entry → no veto;
- a property test: Apply is never allowed where `pending` says "reflected".

**Parity:**
- `by_ticker` shares equal `recalculate_from_trades` shares;
- the headless engine and the app produce the same set.

**Time-context matrix:**
- an ex-date on the Monday after a holiday weekend;
- Apply on a Saturday;
- Apply at 23:30 ET on the day DST ends;
- a 16:00 ET placeholder trade against an Apply at 10:00 (no finding) and at 17:00 (finding);
- a pre-split BUY logged a day late with its true date (flags) and with the ex-date (the named residual);
- a SELL logged late, in both directions.

**C2:**
- a hidden row is listed and needs a tick;
- equal timestamps are ordered by id;
- a None journal returns None, never "clean".

## Docs

- `docs/requirements.md`: F-04 and the F-25d residuals sentence (F-18 is unaffected).
- `docs/architecture.md`: known behaviours.
- The User Guide "Stock splits" paragraph (app.py ~50172).
- `docs/bug-register.md`: close the three rows and add the wrong-date residual.
- The rebaseline recipe memory.

## Read-only probe (owner)

```sql
-- 1. Every SPLIT row in the journal
select id, ticker, shares, price,
       traded_at at time zone 'America/New_York' as traded_et, notes
from trades
where upper(action) like '%SPLIT%'
order by traded_at;

-- 2. Any BUY/SELL hidden by a SPLIT row (entered after it, timed before it)
select t.id, t.ticker, t.action, t.shares,
       t.traded_at at time zone 'America/New_York' as traded_et,
       s.id as split_id,
       s.traded_at at time zone 'America/New_York' as split_et
from trades t
join trades s on s.ticker = t.ticker and upper(s.action) like '%SPLIT%'
where upper(t.action) not like '%SPLIT%'
  and t.id > s.id
  and t.traded_at < s.traded_at
order by t.ticker, t.traded_at;
```

# Batch M3: history rows (SplitPreBuyDatedAfterEx, TJDate Phase 2)

**Status:** **M3b DEFERRED 2026-12-18 (owner, option A after C0).** C0 (`docs/sql/readonly-m3b-c0.sql`) found no fixable difference in 35 days: (a) 12 unmatched Robinhood fills (a pending row is written only for a fill the sync can't match, `broker_sync.py` ~404-416), 11 with the real fill time, none pending; (b) no legacy account row in 40 days; (c) 7 carried stops, none touched; (d) 🧾 Journal vs Robinhood: 0 differences, 3 unlinked matches (DELL #549, TGT #536, ANT #542), 1 not compared yet (CPA #552). B1–B3 below stay the design; M3b reopens at the first REDATE / SPLIT / PRICE_FIX item on 🧾 Journal vs Robinhood (register TJDate). Earlier: **M3a SHIPPED 2026-12-18 (F-345; Build = implementer Sonnet 5.5; Review = Opus reviewer `claude-opus-5-5` FIX-FIRST round 1 → SHIP, 0 blocking).** Review changed S2: it also needs the Robinhood snapshot to be newer than the latest journal trade in the name (a snapshot older than a same-day sell let a post-split holding flag, so Apply would split it twice), and no pending Robinhood fill of the name dated on or after the first buy (lead adopted the reviewer's non-blocking suggestion; conservative, it only narrows flagging). Residuals: register SplitPreStartResiduals. **NEXT: M3b**, starting with C0 (read-only SQL, `docs/sql/readonly-m3b-c0.sql`, lead to write) and an owner kickoff brief. Earlier: **OWNER DECIDED 2026-12-17: Q1–Q12 as recommended (§6); M3a BUILDING since 2026-12-17 (owner go on the kickoff brief).** Earlier: **DESIGNED 2026-12-17, waiting for owner decisions Q1–Q12.** Design = Opus planner (`claude-opus-5-5`), verdict PROCEED as two separately shipped batches: **M3a** (split) first, then **M3b** (TJDate Phase 2 v1, narrowed). The lead checked the load-bearing claims against HEAD `4e7ca40c` the same day (marked ✔). Nothing is built yet. Register rows: `docs/bug-register.md` SplitPreBuyDatedAfterEx (M, history; H when a held name splits) and TJDate (M, history; Phase 2 gate met 2026-12-10). Ride-alongs: HeldBuySplitPosition (L), SplitCheckEdgeCases (L).

M3b proceeds only if all four of these hold:
1. A multi-row correction goes through **one atomic Postgres function**, or it isn't built. There is no app-side multi-step fallback.
2. Its safety check calls `account_snapshot_repair.plan_repairs` itself and never re-implements it.
3. One-click applies only to fills whose date and time are facts: Robinhood's real fill time (`*_FILLED`).
4. A correction never moves a trade across a split.

If C0 shows no new mismatch since 12-10 and few real fill times, deferring M3b's function and UI (B2, B3) is a fair owner call. B1 can still ship as tested pure code.

## 1. Root cause on HEAD

### SplitPreBuyDatedAfterEx (the row is accurate)
- ✔ `split_basis.by_ticker` sets a position's `start` to the ET date of its first BUY after flat (`split_basis.py:154-157`). `pending` keeps only Yahoo splits with an ex-date on or after `start` (`:229-235`). With none in scope, p = 1/journal ratio = 1.0, and it returns empty ("already reflected", `:241-242`). The date-rule fallback is never reached.
- `split_detector.detect_split_adjustment` passes its distortion check (`SPLIT_DETECT_MIN_DISTORTION` = 0.35, ✔ `constants.py:1618`), then returns None with no split in scope.
- At log time the only flag is a generic `PRICE_OUTSIDE_RANGE` tick (`trade_entry_checks.price_band_entry_finding`, ~1229-1241). It never names the split. `bar_for_price_check` looks for splits only in (trade date, today]. `price_sanity` hard-blocks only above `TRADE_PRICE_SANITY_RATIO_HIGH` = 2.0 (✔ `constants.py:2241`), so a 2:1 split usually passes.
- The only writer that takes a free date with free shares and price is the manual 📒 Trade Journal form. Broker prefill, CSV import and RH-text import all carry the broker's date.
- ✔ Apply's guard (c), holdings vs journal shares, is skipped when the journal has no open position (`split_basis.py:332-339`).
- Tax lots and the premortem trigger follow journal SPLIT rows, so getting the flag to fire (then Apply) fixes them.

### TJDate Phase 2 (detection exists; nothing uses the one-click fields)
- ✔ `journal_broker_match._one_click` already returns `one_click_eligible` / `correction_shape` plus a block reason. Nothing outside that module reads them. `traded_at` isn't editable anywhere, and there's no `journal_corrections` table.
- ✔ **Why "log first, then delete" is unsafe.** The nightly repair finds late trades only by `id > journal_max_trade_id` (`account_snapshot_repair._late_prepped`, ~250-252). If the delete fails after the insert, the new rows count as late, and the repair, which only adds and never removes, permanently adds duplicate shares to past account rows.
- **Why "delete first" isn't enough.** It fails toward a lost row instead. It still isn't atomic, and it can't re-key `held_stop_carry`, whose key is ticker + (BUY/SPLIT count, max id) + avg_cost.
- **Why a back-dated delete + insert repairs exactly.** Rows on or after the old date already equal the stored book, so they aren't stale. Rows in [new date, old date) take the late delta.
- **Why a forward move can't be repaired.** The repair can't see a deleted row.

### Related rows (checked on HEAD)
| Row | State | In M3? |
|---|---|---|
| HeldBuySplitPosition | ✔ open: `gate_held_buys.py` ~283-285 skips SPLIT; not a gate file | In: M3a A3 |
| SplitCheckEdgeCases | open (`split_row_notice.py:205`, `trade_entry_checks.py` ~874-926) | In: (2)(3)(4) in A2, (1) in A3 |
| RebuildStaleTradesFrame | ✔ fixed (11 `_reload_trades_after_write()` sites in app.py) | Close in the docs chunk |
| SaveTradeKeylessRetry, ZeroRowWriterTrue | fixed | Close in the docs chunk |
| TJDeleteNoRepair | wording fixed; data repair not built | Out (a v2 repair could read `journal_corrections`) |
| TJDup f/u (5)(6), TJDate C4 f/u (3) | open | Out (R10; M3 doesn't touch those files) |
| **New: DeleteTradeZeroRow** | ✔ `db.delete_trade` returns True even when 0 rows were deleted (`db.py:2438-2444`) | Log as L in the docs chunk |

## 2. Scenarios the build must cover

### Split (S1 = log time, S2 = split card)
- **BUY or SELL logged a day late across the ex-date.** S1 covers both actions. S2 covers BUY only; a SELL stays a residual on the drift line.
- **BUY dated on the ex-date.** Already flagged today (a tie with `start` counts), so S2 looks only at [start − W, start).
- **Weekend or holiday visit; DST.** Yahoo's split index is read by its wall date (`split_detector._index_date`). Test an ex-date in EST and in EDT.
- **Overnight fill the evening before the ex-date.** Named; Apply's broker tick protects it.
- **A GTC order filled on both sides of the ex-date, merged into one row.** S1 may flag. M3b blocks corrections across a split.
- **Pre-split add dated after an applied SPLIT row.** Not caught (the ratio won't match); stays on the drift line. Residual.
- **3:2 split with cash in lieu.** S2's agreement fails, so nothing is flagged. Named.
- **Broker snapshot missing, partial or older than the ex-date.** No flag, plus a "couldn't check" caption, never silent.
- **No journal position.** Guard (c) per Q5.
- **After Apply.** Never flags again (test).
- **Past account rows** keep the pre-split count until Apply (today's state). The Apply confirm says so in one line.

### TJDate Phase 2
- **Time.**
  - New dates come from `fill_session`, so every new date is a trading session.
  - New `traded_at` comes from the UTC `executed_at`. A fill at or after 20:00 ET belongs to the next session but keeps its true instant, so a 21:30 fill is late for the next day's account row, not its own day's.
  - A `traded_at` at exactly midnight UTC is refused (`normalize_traded_at` would re-anchor it).
  - Test DST fills on Mon 2026-11-02 and Mon 2027-03-08, and an apply on a weekend.
- **Direction.**
  - Journal later than the fill: REDATE-back, BUY and SELL.
  - Journal earlier: FORWARD, display only.
  - A SELL moved back before the BUY it sold: blocked as an oversell.
- **Fills.** KIND_SPLIT (shares exact, VWAP within tolerance, every fill on or before the row's date) is eligible. MERGED_FILLS stays display-only. A same-day split whose time crosses `cash_as_of` is caught by the repair simulation.
- **Repair window.**
  - Blocked when a Yahoo ex-date or journal SPLIT row falls in (earliest new date, old date].
  - A re-date across an already-repaired row works (new ids are above any max; `original_gross_book` is set once). Test it.
  - Blocked beyond the 35-day lookback minus a margin (Q9).
- **Concurrency.**
  - A broker sync or auto-link between preview and Confirm: checked atomically on `broker_txn_id IS NULL` plus the ticker's row fingerprint.
  - An EOD write or repair during review: account-row fingerprint.
  - A trade already late on an affected row (the ANT #537 case): the item reads "wait for tonight's repair".
- **Rows.**
  - Linked rows are never corrected in v1.
  - A deleted row fails the check, so nothing changes.
  - Legacy (NULL provenance) account rows in the span: blocked.
- **Riding data.**
  - Carry: re-keyed only when avg cost is equal to the cent, else blocked.
  - Owner fields (thesis, premortem): go to the latest fill, as with ANT. `premortem_monitor` (~252-267) relies on the `traded_at DESC, id DESC` order (`db.py:1509`); pin it with a test.
  - Live readers (Self Track Record, acted-on calls, trend-held tagging, tax lots) read the new dates, and the preview lists them.
  - Stored history (`weekly_debriefs`, monthly reports, `thesis_reviews.trade_date`) is never rewritten.
  - `idempotency_key` is never copied.

## 3. Options and recommendation

### Split
- **S1. Name the split at log time.** When the typed price is outside the day's band but inside band × r (r = combined ratio of Yahoo splits with an ex-date in (trade date − W, trade date]), the card names the split and says to use the real fill date. Why it holds: the manual form is the only writer of this shape. Limit: it doesn't fix rows already written.
- **S2. Raise the split flag on broker evidence.** When `pending` is empty and holdings match the journal, take Yahoo splits with an ex-date in [start − W, start). Flag only when all of these hold:
  - the broker snapshot is complete and taken on or after that ex-date;
  - it shows journal shares × r, within `max(SPLIT_BASIS_SHARE_AGREE_FLOOR_SH, SPLIT_PREVIEW_RATIO_REL_TOL × broker)`;
  - the existing price checks pass (distortion ≥ 0.35, adjusted cost within `SPLIT_DETECT_MAX_ADJ_DISTANCE`).

  Why it holds: a real post-split buy has broker shares equal to journal shares, so it can't flag. A false flag needs unlogged shares of exactly r× together with a ≥35% price move. After Apply, p = 1/r and nothing is pending, so it doesn't flag twice. Limit: it depends on the snapshot.
- **S3. Explain it on the drift line only.** Rejected: it leaves no fix in the app (M3b blocks re-dates across a split).

**Recommend S1 + S2.** The decision goes in a new pure module `stock_analyzer/split_pre_start.py` (a new `_GATE_FILES` member), and every surface passes the same snapshot: Home (`app.py` ~7652), Risk Analysis (~23597) and the 08:00 email (`headless_alert_engine.py` ~174-186, via `db.load_broker_position_snapshot()`).

### TJDate Phase 2
- **A. One atomic function** `journal_apply_correction(p jsonb)` plus a `journal_corrections` audit table (owner-applied DDL). One transaction does, in order:
  1. Check the ticker's exact rows, the account-row fingerprint and the holdings shares.
  2. Insert the new rows.
  3. Assert the smallest new id is above `max(journal_max_trade_id)`.
  4. Delete the old row.
  5. Re-key the carry (same avg cost only).
  6. Mark the pending imports logged.
  7. Write the ticker's realized P&L, cost basis and holdings avg cost from the payload.
  8. Write the audit row.

  Why it holds: one transaction can't double-count or lose a row in any failure order. Realized P&L depends only on that ticker's rows, so the ticker-scoped check keeps the payload current. PostgREST runs an RPC as one transaction, and `.rpc()` already has precedents in `db.py`.
- **B. No DDL.** An app-side single-row check-and-update for LINK and SELL price fixes; re-dates stay owner SQL. It covers 3 of the 4 real cases (AAPL, ABBV, TER), but its audit isn't atomic, and an ANT-type split still needs a planner + reviewer round each time.
- **C. Generated SQL.** The app writes the guarded DO block and the owner runs it. It's atomic but not one-click, and the checks run on the preview's snapshot.

**Recommend A** (it also matches the original U5 rule: no function, no one-click).
- **v1 kinds:** LINK, SELL PRICE_FIX, REDATE-back, SPLIT-back (including same-day), `*_FILLED` only.
- **Display-only, with the reason in words:** BUY PRICE_FIX (changes avg cost, lapses the carry), FORWARD, MERGED_FILLS, QTY_MISMATCH, AMBIGUOUS, TOO_MANY, fills with only a placement time, and anything blocked (split span, legacy row, oversell, carry lapse, unexpected repair, margin).
- **No undo button.** The audit row keeps the old row for a reviewed SQL undo.

## 4. New constants (the owner sets the values)
- `SPLIT_PRE_START_WINDOW_DAYS`: calendar days before a trade date or position start in which a Yahoo split counts as "just before". Shared by S1 and S2. Recommend **10**. `price_check_history_period()` must then cover `TRADE_LOG_PRICE_CHECK_MAX_AGE_DAYS` + W.
- `JOURNAL_CORRECTION_REPAIR_MARGIN_DAYS`: the earliest new fill date must be on or after today − `ACCOUNT_SNAPSHOT_REPAIR_LOOKBACK_DAYS` (35, ✔ `constants.py:233`) + margin, because the next repair run can be 2–4 days away. Recommend **5**.
- Reused, unchanged: `BROKER_DRIFT_SHARE_TOL`, `JOURNAL_MATCH_PRICE_TOL_USD`, `TRADE_LOG_PRICE_BAND_TOL_PCT`, `SPLIT_PREVIEW_RATIO_REL_TOL`, `SPLIT_BASIS_SHARE_AGREE_FLOOR_SH`.

## 5. Chunks

### M3a: split
- **A1, pure decision** (implementer; Opus review). New `split_pre_start.py` (`_GATE_FILES` + its review-policy line):
  - `pre_split_price(...)` returns match / no / unchecked plus r and the split dates;
  - `pending_pre_start(...)` returns the splits plus flag / none / unchecked;
  - the constant plus its architecture row;
  - widen `price_check_history_period`.
- **A2, wiring** (Opus review plus a screenshot):
  - `price_band_entry_finding` emits a new `KIND_PRE_SPLIT_PRICE` (severity per Q2);
  - `detect_split_adjustment(..., broker_snapshot=)` consults S2 only when `pending` is empty and holdings match, with `basis_reason="pre_start"`;
  - the three callers pass the same snapshot;
  - the Home card text, the Apply confirm line ("past account figures since … keep the old share count") and the couldn't-check caption;
  - SplitCheckEdgeCases (2)(3)(4);
  - the guard (c) tick per Q5.
- **A3, mechanical:**
  - HeldBuySplitPosition: on a SPLIT row, set net to the row's shares, plus a test;
  - SplitCheckEdgeCases (1): add `split_row_order_finding` to the broker "Log this" path.
- **A docs:** F-345 in requirements, architecture, User Guide, shipped-log, register closes.

### M3b: TJDate Phase 2 v1
- **C0, owner read-only SQL** (the lead writes it, `docs/sql/readonly-m3b-c0.sql`):
  - (a) pending imports from the last 35 days, with and without `executed_at`, by status (how much `*_FILLED` covers);
  - (b) `account_daily_snapshots` rows from the last 40 days with NULL `journal_max_trade_id` or `book_positions`;
  - (c) the `held_stop_carry` rows;
  - (d) a screenshot of 🧾 Journal vs Robinhood.
- **B1, pure planner** (implementer; Opus review). New `journal_correction.py` (`_GATE_FILES`):
  - `plan_correction(finding, journal, fills, account_rows, holdings_row, carry_row, yahoo_splits, now_et, *, replay)` returns `{eligible, block, block_text, preview, payload}`.
  - It simulates by adding synthetic ids above the max and calling `plan_repairs`.
  - Any None input blocks with "couldn't check".
  - The margin constant is added here.
- **B2, DDL + wrapper** (Opus review; the owner applies the DDL):
  - `docs/sql/journal-corrections.sql`: the table with RLS `FOR ALL TO service_role`; the function; `REVOKE EXECUTE … FROM PUBLIC, anon, authenticated` and `GRANT … TO service_role`.
  - `db.apply_journal_correction(payload)`.
  - An SQL-text test pinning the checks, the grants, the midnight-UTC refusal and the min-id check.
- **B3, UI** (Opus review plus a screenshot). 💰 Account → 🧾 Journal vs Robinhood gets a "Review correction" preview, one tick ("I've checked Robinhood's fills") and Confirm. Then a strict reload and a result line. Blocked items say why. An AST pin checks that the wrapper is called only on Confirm.
- **B docs** (Opus lead, not Haiku): F-244g, architecture §6 `journal_corrections`, constants rows, User Guide, review-policy lines, register closes plus DeleteTradeZeroRow, shipped-log, plan Status lines, the CLAUDE.md queue.

## 6. Owner questions
| Q | Question | Recommended | Trade-off |
|---|---|---|---|
| Q1 | Order | M3a, then M3b, separate pushes | M3a is small and becomes H when a held name splits; M3b needs C0 and DDL first |
| Q2 | S1 severity | A tick that names the split (B3 Q2 precedent) | A hard block is the only way to stop the bad row, but a wrong Yahoo split record would then block a correct entry |
| Q3 | `SPLIT_PRE_START_WINDOW_DAYS` | 10 | Wider catches older late logs; the broker check is the real filter |
| Q4 | S2 in? | In | Without it the false loss keeps driving deterioration calls and the app has no fix; risk = a false double split, guarded by four independent conditions plus boundary tests |
| Q5 | Apply when the journal has no open position for a held name | A tick: "the journal has no open NAME position; this split entry becomes its only record" | Staying silent is no worse than before B3 |
| Q6 | Correction mechanism | A (one function + audit table, owner DDL) | B is cheaper and covers 3 of 4 past cases, but leaves ANT-type splits as per-incident SQL |
| Q7 | v1 kinds | LINK, SELL PRICE_FIX, REDATE-back, SPLIT-back, `*_FILLED` only | More kinds = more paths that can move money |
| Q8 | Fills with only a placement time | Display-only in v1; revisit after C0(a) | The alternative is typing Robinhood's Filled time per fill |
| Q9 | `JOURNAL_CORRECTION_REPAIR_MARGIN_DAYS` | 5 | Smaller allows older fixes but risks missing the repair window |
| Q10 | `fill_time_typed` on new rows whose time comes from Robinhood | True (it's a real fill time; False is read as an upper bound); document the meaning. Never True on a date-only row: since 2026-12-28 (TypedFillReanchoredNextDay) the loader does not re-anchor a True row, so a bare date stored with True would stay on the previous ET evening | The column name says "typed" |
| Q11 | Owner fields on a split | The latest fill (as with ANT) | Ticker History's first BUY then shows no thesis |
| Q12 | Undo | No button; the audit row allows a reviewed SQL undo | No one-click way back |

## 7. Main risks
- Two repair code paths drifting apart. B1 must call `plan_repairs`, pinned by a test.
- The function's EXECUTE grant. Postgres grants it to PUBLIC by default, so the REVOKE is mandatory and pinned.
- An incomplete check. It must cover the ticker's whole row set, the account fingerprint and the holdings shares.
- An S2 false double split. This is the money-moving one; boundary tests are below.
- The premortem trigger relying on frame order. Pinned.
- Cost: M3b is three Opus-reviewed chunks plus owner DDL.

## 8. Tests the build must include
**M3a**
- S1:
  - price exactly at band × r × (1 ± tol);
  - a split on the trade date vs W+1 days before;
  - a reverse split;
  - a split also after the trade date (unchecked);
  - no "Stock Splits" column (unchecked, never clean).
- S2:
  - broker = journal → never flags; broker = journal × r → flags; ± the tolerance edge;
  - snapshot partial, stale or missing → no flag + caption;
  - holdings ≠ journal → not consulted;
  - no second flag after Apply;
  - the three callers pass the same snapshot;
  - an ex-date in EST and in EDT.
- HeldBuySplitPosition: buy 10, a 10:1 split, sell 50 → net 50.
- SplitCheckEdgeCases (2)(3).

**M3b**
- For each eligible kind:
  1. build provenance account rows from the wrong journal;
  2. apply the plan;
  3. run `plan_repairs`;
  4. expect 0 refusals, repairs only on [new date, old date), rows on or after the old date untouched, and a second run that plans nothing.
- Blocked:
  - FORWARD and QTY payloads refused;
  - a split span;
  - the margin edge, both sides;
  - a trade already late on an affected row;
  - a legacy row in the span;
  - an oversell;
  - carry with the same vs a different avg cost;
  - a midnight-UTC `traded_at`;
  - any None input.
- Must still hold:
  - a 21:30 ET fill counts for the next session's row;
  - DST-day fills;
  - a weekend apply;
  - total shares today unchanged;
  - the premortem trigger still fires after SPLIT-back;
  - the Confirm-only AST pin;
  - the SQL-text pins.

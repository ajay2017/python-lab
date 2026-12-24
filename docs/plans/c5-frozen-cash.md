# C5: a frozen broker cash record can't size buys too big (CashAsOfFrozenConnection)

**Status:** DESIGN 2026-12-23. **Owner approved Q1–Q3 and the reversal as recommended (2026-12-23 evening); Q0 data read (docs/sql/c5-snaptrade-live-read.sql) owed by the owner, not blocking C5-1.** Opus planner pass (PROCEED after a data read and Q0–Q3) and an adversarial Opus pass (FIX-FIRST on four design points, folded in below). C5-1 built 2026-12-23 (pure core, inert; Opus SHIP, 0 blocking); C5-2 next, after the Q0 read. Lane B, after PaydownWhatIfDefault; LeverageLimits order C5 → C0 → C4.

## Problem (verified at HEAD `3f9aaa93`)

- `cron_runner.py` ~5716 saves `account_cash` every broker run; `db.save_account_cash` (db.py ~6736) stamps `updated_at` = now whatever SnapTrade served. `save_broker_position_snapshot` (db.py ~8955) stamps `captured_at` = now the same way. Under a frozen or cached connection both are an old copy with a fresh stamp.
- `effective_capital.budget_inputs` (:49) uses `updated_at` as `cash_as_of`; `daily_budget.budget_basis` ages from it (:261-266) and lag-corrects only trades after it (:274-280). A 7-day freeze never reads stale.
- **Main live error, leverage gross (frame "ok"):** `broker_frame.reconcile_budget_basis` (:367) min() keeps the BASIS right, but `leverage_limits._broker_gross` (:128) = gross_book − frame adjust + buys after `captured_at` (`effective_capital.broker_post_sync` :74/:85). A buy between the freeze and the sync is subtracted in the adjust and never added back: the gross reads low by that buy, so leverage reads low and the leverage room too big (since B core, F-373).
- **Second mode, journal path:** a partly failed positions read skips the snapshot save (cron ~5649-5654) but the cash is still saved (the guard ~5698 returns only at zero positions), so the frame is unpaired and the journal basis reads high by every buy since the freeze.
- Open fact: whether SnapTrade calls read live. `positions_sig` (broker_connection.py :175-200) covers quantities only, summed over all five accounts (the Managed account can move without an order).

## Design (planner + adversarial changes)

1. **Stamp on the cash row (adversarial B2, replaces the planner's 10-minute pairing with `broker_connection_status`).** At the cash save the cron already holds the selected account; write that account's own holdings refresh stamp to a new nullable `account_cash` column (name at build, e.g. `broker_as_of`). `save_account_cash(..., as_of=None)` with the existing drop-and-retry pre-DDL pattern; loaders backfill None; the hand-entry form writes None. One freshness per number; no dependence on the status-row insert or on the other four accounts' stamps. **Owner applies one DDL before C5-2 deploys.**
2. **New pure gate module** (`cash_as_of.py`): hand entry → no floor; broker row with stamp ≥ save → no floor; broker row with an older stamp → floor = stamp; broker row with no stamp → unread (sizes withheld, reason stated). No `broker_connection` import (U7 fence).
3. **Gap rule (Q2), built as a two-cut classifier (adversarial B3):** before the floor / in [floor, save] / after the save. A gap BUY is subtracted from the basis once and added to the broker gross once; a gap SELL is never added to the basis and never subtracted from the gross. Passing the floor as the single cut would loosen (a gap sell reads "certainly after").
4. **Where it applies (adversarial B4):** the journal basis is floored only when the frame is not "ok" (on the frame-ok path the min() is already exact either way). The broker leverage gross adds gap buys per ticker capped at the frame's positive shortfall, in full when the ticker's row is negative, nothing when there is no row. Age from the floor applies on every path (> `ACCOUNT_CASH_STALE_DAYS` 7 → sizes withheld).
5. **`resolve(..., cash_check=…)`:** C5-1 lands with a sentinel default (today's behaviour) plus an AST test that the three production sites (app `_effective_net_capital`, headless `compute_morning_picks` and the Watchlist block) pass it; C5-2 wires them (lane A files: claim first).
6. `BUDGET_SIZING_VERSION` / `SIZING_FORMULA_VERSION` 8 → 9, grow_today golden regenerated. Home memo signature carries the floor and its state.

## Owner questions (recommendations; final wording after this pass)

- **Q0** (reframed): a pre-registered read of `broker_connection_status` (both refresh stamps unchanged, `positions_read_ok` on both rows, fills between the 11:15 and 16:15 runs, sig changes with no fill ignored; ambiguous → floor at the stamp) tells whether calls read live. C5 is correct either way; the answer feeds the history siblings below. Any mode it decides lands as a constants.py value.
- **Q1:** fail closed only when a broker-synced cash row has no stamp.
- **Q2:** gap buys subtracted, gap sells not added (above).
- **Q3:** one clause, only when the floor moved a figure or sizes are withheld, stating what the app did; 💰 Account's net-capital caveat agrees.
- **Reversal line:** C5 reverses "the connection verdict never feeds sizing" (F-244f, `broker_connection.decide` docstring) in the tightening direction, and changes leverage-limits-b.md test 12.

## C5-1 (2026-12-23): built, Opus SHIP, 0 blocking — inert

Pure core only: `cash_as_of.py` (new gate module, `_GATE_FILES` 233), `sync_timing.gap_codes` (two-cut classifier), `daily_budget.trades_in_gap` / `unknown_basis` / `budget_basis(age_from=, gap_floor=)`, `effective_capital` `CASH_CHECK_UNSET` / `broker_post_sync(gap_floor=)` / `reconciled_basis` states, `leverage_limits._broker_gross` + `gap_buy`. No production site passes `cash_check` yet, so every output equals HEAD's (B7 tests). Lead call F1: a frame row's `dollars` is (journal − broker) × price, so the gap-buy cap is the POSITIVE row (Robinhood's copy short); a negative row or no row adds 0.

**Carried into C5-2 (review non-blocking notes):**
1. `frame_ok` (effective_capital ~:195) should mean "reconcile can actually compare" (`broker_frame._frame_adjust(frame) is not None` plus a numeric gross and cash), not just `state == "ok"`; today an unusable "ok" frame skips the journal floor (never looser, misses the tightening).
2. The gap-buy cap (~:152) uses the frame's whole `diff`, which also covers post-sync / unknown-time BUY shares of the same ticker already added via `buy` / `u_buy`: cap at `diff` minus those shares (tightening-only today).
3. Carry `post["gap_tickers"]` as `leverage_gap_tickers` in `broker_fields` (the Q3 clause needs the names on the frame-ok path).
4. Move "the resolve call exists" out of the strict-xfail AST tripwires (tests/test_frozen_cash_basis.py ~:895-908) so a rename can't make them xfail for the wrong reason.
5. DDL order: the planner's DDL backfills the existing broker row's stamp to its save time (reads "current"), so a NULL never reaches a broker row before the next sync; keep that UPDATE. If SnapTrade's stamp means "holdings last changed" rather than "last refreshed", floors become routine and a >7-day stamp withholds every size: settle with the Q0 read BEFORE C5-2 ships.
6. A placeholder row dated the floor's own ET day reads GAP even after that day's close (date-only tightening, fits Q2): name it in the C5-3 docs.

## Siblings named (log, don't build in C5)

- `account_daily_snapshots` EOD leverage (`compute_account_snapshot`, cron_runner.py ~2038) and its `cash_as_of` column (account.py :128-154; readers performance_review.py :163-245, account_snapshot_repair.py, explained_gap_repair.py): history rows; H and a precondition of C4.
- `margin.resolve_net_capital` "stale" and app `_leverage_cache.stale` age from `updated_at`.
- F-255 per-name net (`reconcile_net_capital`); display sites app.py ~23391 / ~24655 / ~45594 / ~55302.

## Chunks

C5-0 data read (owner SQL) · C5-1 `fix(sizing)` pure core, inert · C5-2 `fix(sizing)` wiring + DDL + wording · C5-3 docs. Opus review on C5-1 and C5-2.

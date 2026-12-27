# BuyWindowSplit Part 2 — planner spec (Opus 5.5, 2026-12-24, read-only at HEAD 4545f07d)

DESIGN VERDICT: PROCEED WITH CHANGES. One-window direction holds. Four of the plan's Part 2 mechanics are wrong at HEAD, and two would silently change gate populations: the lane must not enter `grow_tickers` (which disables G-40 and the R:R leg for Watchlist names), and the lane must not be wired through `_grow_today` or the trend pass.

## 1. Plan assumptions broken at HEAD

A. **`grow_tickers` now decides G-40 and the R:R exemption.**
- `entry_rr_hold.in_lane` (entry_rr_hold.py:62-91) returns True for any name in `cache["grow_tickers"]`. True skips the stretch check (G-40, `entry_eligibility.check_stretch` :396-412) and the Analysis R:R leg.
- Readers: app.py:3112 (redeploy), app.py:34539 (Watchlist), buy_decision.py:143 (Analysis/Research), and headless_alert_engine.py:2232 via `_grow_lane_cache` :1777-1788 (`budget_view.collect_candidates`).
- The plan's 2c ("`grow_tickers` includes lane names") would exempt every lane name from G-40 and shift G-40's counted Watchlist population before the 2027-02-15 retire read.
- CHANGE: `grow_tickers` stays scanner picks + adds. Add a new `lane_tickers` key. Only `budget_view._plan`'s one-share-count rule (:948 `gt_set`) reads the union.

B. **The lane can't go through `_grow_today` or `trend_hold.apply_to_grow`.**
- `compute_watchlist_entries` runs after `compute_morning_picks` and needs its grow output (cron_runner.py:3335-3347). Wiring the lane into `build_daily_briefing` would create a cycle.
- Watchlist cards already carry G-37 (`check_trend` in `DEFAULT_CHECKS` :417), G-39 (`group_read`) and G-40. A trend-held name is ENTRY_HELD, so it is never Ready.
- CHANGE: a pure post-pass merge in `build_daily_briefing` after `group_cap_surfaces.*` (daily_briefing.py:6061-6071), behind a new kwarg defaulting to None (byte-identical; the cron passes None). Leave `apply_to_grow` untouched; no G-37g row.

C. **Home's lane check must compute `in_lane` from the brief being built, not the published cache.** On a cold Home load `_new_position_budget_cache` is None, so `in_lane` is None, the stretch check applies, and Home stretch-holds an emailed name that 📋 Watchlist passes. FIX: move `_grow_lane_cache` into a pure module shared by the cron and Home.

D. **The "09:45 set only" source breaks in EDT.**
- cron-scan runs at `45 13,14 * * *` UTC. In EDT the second slot fires at 10:45 ET, recomputes, and allocates newly Ready names (first writer wins).
- CHANGE: the lane = the latest successful run record of the day ∪ every unreleased `scan:watchlist` allocation for today.
- Liveness comes from scan freshness (`scan_freshness.decide`): no post-open scan → not_yet; a fresh scan but no record → unread.

E. **The rank-3 plan has a third reader: 🔍 Research.**
- Readers: app.py:12996 (`need_wl=True`, Option B / 1e C2, `buy_size.research_gate`); Analysis app.py:30649 / 30781; Watchlist app.py:34857-34872; budget_view :580-594 / :808-866 / :1066-1071.
- The Watchlist page clears the key at app.py:34113. It is also in coord_freshness.py:255 / 521 / 627 and home_currency.py:169-172.
- About 60 test references across 7 files (test_budget_downstream.py has 44).

F. **Card parity isn't byte-identical.** The cron's `pctx` (headless :2205-2216) omits `active_high_risk_alerts`, `grow_today_sectors` and `grow_today_sector_tickers`; the page (app.py:34514-34525) passes them. They drive soft cautions only. Define parity as action, holds, price, stop and score.

G. **Golden-rule violation.** watchlist_advisor.py:396-401 says "Grow Today is also recommending a {sector} pick … pick the higher-conviction setup, or wait a day". Inside one ranked window the app decides, so this line must go for lane cards.

H. **Withdrawn emailed names are half covered.** `entry_eligibility.emailed_then_held_line` (:901-913) handles ENTRY_HELD only. A move to NEAR_ENTRY / WAIT says nothing while the allocation still holds room.

I. **Line numbers and versions drifted:**
- `SIZING_FORMULA_VERSION` (daily_briefing.py:212) and `BUDGET_SIZING_VERSION` (daily_budget.py:81) are 10 at HEAD, not 6/7. `_SYNTH_SCHEMA_VER` (app.py:9545) is 80.
- `_grow_today` daily_briefing.py:907; `build_daily_briefing` :5550; `compute_watchlist_entries` headless :1791; `_run_daily_budget` :2678; `_run_scan` cron :3191, emailed set :3408.
- Grow render app.py:14161; Watchlist page app.py:34106; User Guide two-window text app.py:51292.

J. **Readout timing.**
- §5's "if Part 2 ships before 12-22" is moot.
- Still open: the G-40 retire reads (02-15 / 03-31 / 06-30), protected by fix A; the entry-regime counted reads from 02-15; and gate-ledger `source="app"` rows, which dedupe on (ticker, rec_date, gate_id, source) (db.py ~3636).

K. **Other changes since the plan.**
- `db.save_recommendations` stamps first-seen time as `surfaced_at`.
- The lane allocates through `daily_budget.allocate`'s leverage room, so LeverageLimits B and the drawdown tier apply automatically.
- Group cap C5 per-bucket room is unbuilt (G-39 is a per-name check).
- `stale_withhold` (A6) is unaffected if the lane lives in the brief and the budget cache.
- No new session key.

## 2. Commits

Gate count at HEAD is 234 (CLAUDE.md says 209). Each new module joins `_GATE_FILES`, with its reason added to review-policy.md in the same commit.

**C0 — owner datapoint, read-only.** How often a name first turns Ready after the cron run (the names the 09:45-only rule would leave unsized). Exclude trend-hold days.
```sql
SELECT rec_date, ticker, surfaced_at AT TIME ZONE 'America/New_York'
FROM recommendations
WHERE rec_type='enter_now' AND already_held=false AND rec_date >= '2026-10-01'
  AND (surfaced_at AT TIME ZONE 'America/New_York')::time > '10:05'
ORDER BY rec_date;
```

**C1 — one card builder and a shared lane read** [decision-bearing refactor; Opus].
- New `stock_analyzer/watchlist_card.py` (gate):
  - `build_card(ticker, bundle, *, port_df, portfolio_beta, fit_state, run_ctx, news_items, grow_lane, group_read, soft=None)`, wrapping `sector_gate_context` → pctx → `watchlist_ticker_ctx` → `build_watchlist_recommendation`;
  - `lane_read(grow, today)`, moved from `_grow_lane_cache`.
- Callers: headless :2200-2240 and app.py:34500-34545.
- Tests: cron and page decision fields match on identical inputs; AST pin that every `build_watchlist_recommendation` call goes through `build_card`; `lane_read(None)` → `grow_tickers` None.
- **Split, as built (2026-12-24).**
  - **C1a = the module plus the cron caller (lane B), DONE.** Opus SHIP, 0 blocking. `build_card` also takes `sector_ctx=` (the cron computes it outside its try and passes it in). `_grow_lane_cache` stays as an alias.
  - **C1b = the page caller (app.py, lane A).** Notes from the C1a review (Opus 5.5) for the C1b spec:
    1. **Soft keys.** The page's `_wl_pctx` (app.py ~34537-34549) has exactly `build_card`'s 10 keys once `soft` is filled, so no key is lost. But `build_card` silently drops an unknown `soft` key, so a misspelled key would quietly fall back to the cron's `[]` / `set()`. C1b must make `build_card` raise on an unknown `soft` key or a non-dict `soft`, or pin the page's `soft=` dict to exactly the three keys. (Lane A, C9a revision) The page's `soft=` is the two `_wl_soft` keys (`grow_today_sectors`, `grow_today_sector_tickers`). `active_high_risk_alerts` has had no reader since A6 C9a-1, so C1b drops it from `watchlist_card._SOFT_KEYS` and from `build_card`'s defaults.
    2. **Sector context.** The page computes `sector_ctx` outside its try and passes it in, as the cron does. Its `_wl_sector_map` needs the sector, and a `sector_gate_context` failure must stay outside the try (not land in `_wl_skipped`).
    3. **Lane.** The page keeps its own `entry_rr_hold.in_lane(...)` call, fed `entry_rr_hold.lane_budget(<budget cache>, <Home memo>, today, _coord_epoch())` (A6 C9a-2: Grow's list is the lane only while Home's Brief is today's and at the current epoch), and does not copy the cron's `_lane_cache is None` guard.
    4. **Pins to repoint.** test_group_cap_c2b.py ~525, test_watchlist_entry_page.py ~491, test_entry_stretch_live_wiring.py ~328 (T16, `watchlist_ticker_ctx` count == 1). Also add the AST pin that every app.py `build_watchlist_recommendation` call goes through `build_card`.

**C2 — Watchlist run record** [DB write; Opus; ship 2-3 sessions before C3b as a shadow period].
- Storage per Q-E (recommended: alert_state row `_WATCHLIST_RUN_ROW = 13`, JSON in `last_fingerprint`, no DDL).
- New `stock_analyzer/watchlist_lane.py` (gate): `encode_run` / `decode_run` → `{"v", "day", "state": ok|unchecked|failed|db_unavailable, "ready": [{"ticker", "score", "asset_type"}], "at"}`.
  - `ready` = `entries` + `still_ready`.
  - `entries_unchecked` non-empty → `unchecked`.
- cron_runner.py: write after the :3330-3372 try, in its own try. A failed write appends a lane failure (red). The EDT 10:45 run overwrites.
- New reader `db.load_watchlist_run_or_none(day)`.
- Tests: the four states; crash → failed; `still_ready` None → unchecked; never written on weekends or holidays; malformed JSON → None (never `[]`); the EDT 10:45 overwrite.
- **As built (2026-12-24, lane B).**
  - The reader is `db.load_alert_state_strict(row_id)`, which returns `{}` for no row and None when offline, plus `watchlist_lane.read_run(raw, day)` with statuses offline / no_record / unreadable / other_day / the record's own state. There is no `load_watchlist_run_or_none`.
  - The payload gains `trend_held`, `scanner_go_ready` and `asset_types`. `asset_type` is kept off the entries / still_ready items, because `_budget_candidate` reads it as is_etf.
  - The write sits under an explicit `is_trading_day` guard, since `--force` skips the lane's non-trading exit.
  - A not-ok run whose earlier-record read is offline skips the write and reddens the lane.
  - A run where the trend read failed gives `trend_held` None, so the record reads "unchecked" (Opus review, FIX-FIRST round 1).
- **C-H notes (C2 review).**
  - A trend-held name passed fit, beta and sector, but never reached the group cap, the budget or the leverage limit. So the greyed list must not suggest a size, or "buy when the trend lifts", without those checks. Consider the group cap's `annotate_trend_held` precedent.
  - `trend_held` leaves out trend+stretch names, which the G-37 ledger cell counts, so the two counts differ on purpose. Don't reconcile them.
- **C3a notes (C2 review).**
  - Abstention-held names (`checks_held`) and names whose bundle or card build failed are missing from `ready` while the state says ok. C3a must say "no decision" for them, from its own cards or a future `held_unread` field.
  - Released ("Not buying today") names are in `ready`, because `_leave_out_released` runs after the write. C3a applies the release itself.
  - The 10:45 overwrite drops a name emailed at 09:45 that is no longer Ready, so take emailed names from the allocations (Fix D).
  - A blind scan, a universe outage or picks db_unavailable returns early with no write: no_record / other_day must read as "not checked today", with liveness from the heartbeat.
  - A `--force` run outside the session overwrites today's ok record, so check `at` against the session.
  - Carried from the C2 confirming round (non-blocking, unreachable today): `watchlist_lane.run_state` must treat a `scanner_go_ready` that isn't a list as "unchecked". Otherwise `build_run` can write an ok record that `decode_run` rejects as unreadable, and a later not-ok run would get past the never-downgrade rule. One line plus a test, in C3a.

- **C3a-1 / C3b notes (C3a-1 Opus review, 2026-12-25).** C3a split: C3a-1 = the pure `watchlist_lane.decide` + the `run_state` carried fix (lane B, not wired); C3a-2 = `budget_view` tiers / `collect_candidates(include_lane)` / `postpass` `lane_tickers` + the `build_daily_briefing` kwarg (after lane A's C5c). Open for a planner BEFORE C3b: (i) Grow Today's blocked lists (`overflow_picks`, `sector_blocked_picks`, `beta_blocked_picks`, `macro_blocked_picks`, `news_skipped`, `earnings_waiting` …) are not subtracted from the lane, so one ticker could read "not today" in Grow Today and ENTER_NOW in the lane on one page; (ii) the lane's held banner repeats Grow Today's own hold reason: in Grow Today's lane render only "no Watchlist name is sized" under Grow's banner (one surface per risk), perhaps "including names emailed with a size this morning" when an unreleased `scan:watchlist` row exists; (iii) callers pass `held` / `sold_today` as sets (a pandas Index reads as unread). Lead calls in C3a-1: `stale_as_of` card → no_decision, `fund_age` → firm hold; `TIER_LOCKED` = -1 so Q-C's order holds once `candidate_sort_key` gains `tier`.

- **C3a-2 / C4 notes from lane A after C5c (2026-12-25, `2fc27387` / `b27af150`).** `budget_view.plan_downstream` and `_plan` now take `port_df` and forward it to the per-ask run, the base run and `_plan`; asks carry the `sector` / `sector_exempt` / `group_room` stamps (`_ROOM_STAMP_KEYS`, `_copy_room_stamps`); `_plan` charges Grow Today pseudo-allocations from `bucket_of` and Watchlist ones from `meta_of`, both `pseudo: True`. C3a-2's `collect_candidates(include_lane)` / `_plan` union must keep the `port_df=` forwarding and copy the room stamps onto lane candidates (from `watchlist_lane.decide`'s sized cards, which pass `group_room` / `sector` / `sector_exempt` through), or every lane name reads room_unread. When C4 retires `wl_plan_cache` / `need_wl`, the Watchlist pseudo-allocation stamping goes with it. BudgetPlanPreTradeGrowList (register) is re-pointed to Part 2's `_plan` work: after a trade the rooms can under-charge a group, because the pre-trade `bucket_of` stamps aren't re-stamped.

**C3a — the lane decision, not wired** [decision-bearing; Opus].
- `watchlist_lane.decide(record, today, now_et, scan_state, cards, grow, held, sold_today, allocs)` → `{"state": not_yet|unread|closed|held|ok, "cards", "withdrawn", "banner"}`.
- Lane membership:
  - lane = record ∪ today's unreleased `scan:watchlist` allocations;
  - drop held names, sold-today names and today's Grow Today picks (the pick keeps a 📋 tag);
  - only ENTER_NOW names are sized.
- Day-level holds: `grow["entry_hold"]`, bear and `tone_not_today` → state held, no size.
- Emailed names that are no longer ENTER_NOW → withdrawn, with the reason and the held room (fixes H).
- `build_daily_briefing`: new kwarg `watchlist_lane=None`, merged as `grow["watchlist_lane"]` after the group pass.
- budget_view:
  - `collect_candidates(grow, include_lane=False)`; `postpass` passes True.
  - Kind `entry`: composite = card score; momentum None; `is_etf` from the bundle; price = live; sizing via `daily_briefing._position_size_for_render`.
  - `postpass` publishes an unchanged `grow_tickers` plus `lane_tickers`; `_plan`'s one-count rule reads the union.
- Versions 11 → 12 (both; C5b took 10 → 11 on 2026-12-24). Regenerate the golden file.
- Tests:
  - every state;
  - 09:29 held, 09:30 sized;
  - Saturday closed;
  - a bear day;
  - G-40 still applies to a non-allocated lane name (AST + behavioural);
  - `gate_ledger` / `g32_shadow` / `realloc_targets` unchanged unless opted in;
  - order-invariant;
  - an ETF ranks last;
  - kwarg=None gives byte-identical output.

**C3b — Home wiring and render** [decision-bearing; Opus; lane A app.py claim, after A6 C7-C12].
- Cached record read on a 5-minute bucket. Load bundles only for the record's names.
- Cards via `build_card` with Home's own inputs; `in_lane` from `lane_read(raw grow)`.
- Render a "📋 From your Watchlist" lane in `_render_grow_today` (app.py:14161).
- `_synth_sig` gains the record stamp and the lane tickers; `_SYNTH_SCHEMA_VER` 80 → 81.
- Ledger rows: `source="app"`, after the open only.
- Never write `enter_now` rows (AST pin).
- Opt the lane into `realloc_targets` and `tone_freshness.grow_count_text`.

**C4 — Watchlist, Analysis and Research rewire** [Opus; app.py, buy_size.py, budget_view, home_currency, coord_freshness].
- An Enter Now card mirrors Grow Today's size or its unsized reason. A name that turned Ready after the run follows Q-B.
- Fold WatchlistReadyBadgeNoShare.
- Session hold outside 09:30-16:00 (Q6 + WatchlistAfterCloseSized) applies at the sizing layer only, never in `DEFAULT_CHECKS`.
- Retire `_wl_budget_plan_cache`, `wl_plan_cache`, `wl_plan_known`, `needs_watchlist`, `WL_*`, `ANALYSIS_WITHHOLD_WITHOUT_WATCHLIST` and `need_wl` at all three readers, with their registry entries and docs.
- Drop soft caution G for names in today's lane.

**C5 — email parity wording** [Opus; notify.py, morning_email.py].
- Each Still Ready row and each Other setups row states the call (Q-D).
- The email's Watchlist order follows `candidate_sort_key`.
- Fold OtherSetupsNoDecision; fold EmailZoneFooterAdvice if the owner agrees.

**C6 — docs.**

**Optional C7 — R1 auto-release** (only if Q-A = R1), after C3b has been live for a week.

## 3. Parity

- **Holds:** day-level holds are identical by construction; per-name holds go through `build_card`.
- **Sizes:** every size the email shows is a locked allocation, so all surfaces show the same shares. Names the email doesn't size state why; Home sizes them from what's left.
- **Order:** `candidate_sort_key` decides in both places. Test that the email's order matches Home's lane order.
- **Known gap:** the cron's pass 2 sizes other picks without adds (new row CronPass2NoAdds L). The 11:30 run never considers lane names.

## 4. Owner decisions (planner recommendations)

- **Q0. Re-confirm one window.** Recommend yes.
- **Q-A. R1 auto-release.**
  - Recommend no: keep R3, with the "Not buying today" button on Home's withdrawn line.
  - Alternative: R1 on a firm withdrawal only.
  - Risk: R1 fails open on an unlogged broker buy, and a release is irreversible.
- **Q-B. Names that turn Ready after the run.**
  - Recommend the 09:45 set only (plus the EDT 10:45 run).
  - Alternative: the page keeps sizing late-Ready names from what's left.
  - This is a rule-1 cost. Read the C0 count first.
- **Q-C. Still Ready names on Home.**
  - Recommend sizing them from what's left, composite-first.
  - Alternative: rank them after today's new names. About 87% of emailed sizes go unbought.
- **Q-D. Email wording for unlocked names.**
  - Recommend: "A buy; no size in this email: 🏠 Grow Today sizes it from what's left."
  - Alternative: allocate Still Ready names in the email (locks room on stale names).
- **Q-E. Run-record storage.**
  - Recommend alert_state row 13.
  - Alternative: a `watchlist_ready_runs` table (needs DDL).
- **Q-F. After-close / pre-open sizing.**
  - Cross-reference C5d (2026-12-25): `cluster_watch.group_line` states a group's room only from today's `_new_position_budget_cache` rooms; when Q-D / Q-F change when sizes exist, a render that sized nothing must keep the line stating no number (the trend-held postpass case in tests/test_group_line_room_c5d.py pins the same rule).
  - Recommend folding it in: no size outside 09:30-16:00 anywhere; the Ready call stays.
  - Alternative: keep after-close sizing on the page (rule-2 risk).
- **Q-G. Same-sector, same-day buys.**
  - Recommend building SectorCapPreTradeOnly (+ group-cap C5 room) before C3b goes live after the hold lifts.
  - Alternative: ship as is, with the row as H after tripwire (i).
  - A 34% sector plus two buys can land near 49%.
- **Q-H. Trend-held Watchlist names in Grow Today's greyed list.**
  - Recommend display-only, no ledger row.
  - Alternative: Watchlist only.

No constants change.

## 5-8. Caches, time matrix, siblings, risks

**Caches**
- No new session key.
- `_new_position_budget_cache` gains `lane_tickers` (None = unknown, `[]` = checked, none) and lane `per_ticker` entries.
- `grow["watchlist_lane"]`: None = not wired; `{"state": "unread"}` = no decision.
- `_wl_budget_plan_cache` is removed in C4.

**Time matrix**
- Weekend or holiday: closed.
- 09:29 not_yet; 09:30-09:45 not_yet; after 09:45 ok.
- After close: held.
- DST: 2026-11-02 and 2027-03-15. The 10:45 overwrite keeps the 09:45 emailed name.
- Late BUY or SELL in both directions.

**Register rows**
- Closes: BuyWindowSplit, WatchlistAfterCloseSized, WatchlistReadyBadgeNoShare.
- Touches: OwnHoldDropsTrendClause, OtherSetupsNoDecision, EmailZoneFooterAdvice, SectorCapPreTradeOnly, WatchlistEtfNoCall, EnterNowInProtect, RedeployBuyCheckTidy, AwarenessOnlyText.
- New rows: InLaneCountsWatchlistAllocs (L), CronPass2NoAdds (L), WithdrawnEmailedNotHeld (fixed in C3a), WatchlistSoftSameSectorCaution (fixed in C4).

**Lane-key siblings:** realloc_targets.py:90 (opt in), tone_freshness.py:448 (opt in), gate_ledger.py:89 (never), g32_shadow.py:51 (never), redeploy_buy_check.py:55 (day hold only), the Home rec-log capture (never).

**Risks**
- C3b and C4 are app.py work (lane A, after A6 C7-C12); C1 and C2 are lane B.
- Don't interleave with group cap C5 / SectorCapPreTradeOnly (both edit `daily_budget.allocate`).
- While the hold binds, the Ready set is empty, so there are no live checks until the lift.
- Invariants that need boundary tests: lane names never enter `grow_tickers`; Home writes no `enter_now` row; the session hold never changes `action`; an emailed size is never re-sized.

---
# ADVERSARIAL PASS (Opus 5.5, 2026-12-24): SHIP-TO-OWNER WITH CHANGES

Kept: Q0, Q-A (R3), Q-D (wording: "🏠 Grow Today states its size, or why it has none"), Q-G (stronger reason; build C5 / SectorCap room in `allocate` before C3a), Fix A (but use `collect_candidates(grow, price_map=None, *, include_lane=False)`).

Kept with fixes:
- **Q-E:**
  - never downgrade an ok record with a later failed or unchecked run (keep it, set `later_run`);
  - the reader must tell "no row" from "DB offline";
  - test the weekend and holiday guard on the write.
- **Q-F:**
  - use `session_phase.session_close` (half days close at 13:00);
  - an AST pin that `action`, `DEFAULT_CHECKS`, the ledger and the enter_now capture are untouched;
  - its own wording, not the amber "Not a buy today" badge.
- **Fix D:**
  - store `scanner_go_ready` (cron Go names that Home's picks lack);
  - liveness from the scan heartbeat, not scanner_cache: not_yet until the scan heartbeat is written;
  - emailed names always render with their reserved size, even when the record is unread.

Changed:
- **Q-B:**
  - Late-Ready names are sized as a LAST tier from a page-published `_wl_late_ready_cache`, registered in coord_freshness.
  - Missed second loss: D-B demotes a page-seen late name to Still Ready, so it never gets an email size either.
  - Fallback: 09:45-only, if the fixed C0 shows late names are rare or never bought.
- **C0 SQL fixed:** EDT cut-off 11:15 before 11-02, else 10:15; `already_held IS NOT TRUE`; adds the day's total, Ready again within 3 sessions, and bought within 3 sessions. It is a lower bound. File: scratchpad/bws_c0_late_ready.sql.
- **Q-C:**
  - Tiers: locked allocations → Grow picks/adds → Still Ready → late-Ready, composite-first within each tier.
  - Add a `tier` field to `candidate_sort_key`, default 0.
  - The 87% figure (D2: $35,093 of $40,436, 48 allocations, 10-19..11-30) is about locked emailed sizes, so it doesn't decide Q-C.
- **Q-H:**
  - C2 stores `trend_held` (held only by G-37, every other check passing).
  - A small Home greyed-list commit C-H right after C2, display-only. It is the only part with rule-1 value under the hold.
- **NEW InLane question (M):** `in_lane`'s allocation leg exempts every emailed Watchlist name from G-40 all day (entry_rr_hold.py:90-97), so a name that rips is never withdrawn.
  - Recommended: Home's lane re-check counts only Grow Today's own allocations (scan:morning / intraday), so G-40 re-applies to emailed Watchlist names; their room stays held under R3.
  - Risk: G-40 app ledger rows move before the 02-15 read. Add a dated line.
- **Fix B:**
  - Merge in `_publish_new_position_budget` (app.py:3575) before `postpass`, outside the memo, via a pure `watchlist_lane.merge`. No schema bump.
  - All republish sites must merge: trade ~3657, release ~3640, and both brief paths.
- **Fix C:** a tidy-up only (the cold-load failure doesn't occur). Build lane cards before the brief, with `in_lane` from allocations.
- **Order:** C1a (module + cron caller, lane B) → C2 → C-H → C5 / SectorCap room → C3a (tiers, no version bump) → C1b + C3b (page caller + AST pin + Home, version 10 → 11 here) → C4 → C5 email → C6 docs. C1a, C2 and C3a are safe under the hold.

Missed risks:
- The email depends on page visits through D-B (a population event).
- The Trade Journal note reads only `_wl_held_cache` (feed it Home's withdrawn names).
- **C3a-2 review notes for C3b (Opus reviewer r1, 2026-12-25).**
  - **No version bump in C3a-2:** both sizing versions stay 11 (the adversarial "Order" line: C3b bumps; the earlier C3a 11→12 text is superseded).
  - **No `build_daily_briefing` kwarg:** it was removed in the fix round, per adversarial Fix B. C3b merges in `_publish_new_position_budget`, outside the memoized brief, through `watchlist_lane.merge(raw_grow, decide(...), daily_briefing.lane_sizer(portfolio_value, net_capital))` before `postpass`, at every republish site (trade, release, both brief paths).
  - **One `allocs` read** feeds both `decide` and `postpass`. Otherwise a tier -1 card whose row is missing from postpass's read is sized fresh, ahead of Grow.
  - **Bought today (Opus reviewer r2):** `budget_view.lane_offered` doesn't drop tickers bought today, and `allocate` reserves only when the ticker isn't in `logged_n` (daily_budget ~624). So a lane card for a name bought today would get a fresh size from what's left, at tier -1, ahead of Grow. It can't happen while the `held` set C3b passes to `decide` includes today's buys. In C3b, either pass a `held` that includes them (and pin it) or drop `logged` tickers in postpass before offering (`logged` is already computed there).
  - **Wording:** `_gt_result` (budget_view ~1040-1066) reaches a lane ticker through the `_plan` union and would say "Grow Today's card shows N" / GROW_TODAY_SIZED_NOTE for a name that isn't a Grow Today pick. Word lane names as the Watchlist lane's size in C3b / C4.
  - **`sizing_failed`** (`watchlist_lane._sized_card`): render it as a stated "no size: sizing failed" line, never an ENTER_NOW card with no size and no reason.
  - **Price dispute (XcheckBuyHold, owner-approved 2026-12-25, lane A C0 → C1 → C2 before C3b):** C1 adds `entry_eligibility.check_price_dispute` (last in `DEFAULT_CHECKS`; `price_check` None = not wired, no hold; `grow_lane` True = no hold; held names never run it), `price_dispute_hold.ticker_input` and `watchlist_card.build_card(..., price_check=None)`. C2 adds app.py's per-ticker `_price_xcheck_one`, returning {"rows", "measured_at"}. C3b passes `price_check=ticker_input(T, _price_xcheck_one(T), paused=...)` for each not-held, non-lane lane candidate. The card then reads ENTRY_HELD, and `watchlist_lane.decide` sizes only ENTER_NOW, so the hold applies once. Cron and Grow Today don't pass it (XcheckGrowTodaySize, lane B, a C3b / C5 input). Spec: lane A's XcheckBuyHold build spec (`docs/plans/xcheck-buy-hold.md` once lane A's C3 docs land).
  - **`room_links`:** `group_cap_surfaces.attach_room_links` measures only Grow's new / overflow picks, so a lane name that moves with a Grow pick isn't one post-trade group. Logged as LaneNamesNoRoomLinks (L; H when tripwire (i) fires). Extend the links in C3b if cheap.
- **C3b FINAL DESIGN (2026-12-25; Opus planner PROCEED WITH CHANGES, then a separate adversarial Opus pass "show the owner, with changes"; owner OQ1-OQ3 all as recommended). Supersedes the earlier C3b text.**
  - **Owner decisions:**
    - **OQ1:** Grow Today's risk holds block a Watchlist lane buy. VETO = `redeploy_buy_check._GROW_PICK_HOLD_BUCKETS` (incl. `flat_day_held`, `group_held_picks` / `_adds`, `group_held_other`) + `composite_skipped` + `etf_screened_out` + `trend_held_picks`. PACING = `overflow_picks` only. `composite_unavailable` = the lane decides on its own card (Grow's row relabelled). IGNORED: `unevaluated_leads`, `trend_held_other`. Class test: `_GROW_PICK_HOLD_BUCKETS` ⊆ VETO, and every ticker-list key classified. `grow_vetoes` runs after the day-hold check (watchlist_lane.py ~436-443). A missing key reads unread.
    - **OQ2:** `entry_rr_hold.in_lane` counts only allocations with `source` in {`scan:morning`, `intraday`}. A `scan:watchlist` row no longer exempts a name from G-40, the R:R leg or the price dispute, on any surface. A failing emailed Watchlist name reads "no longer a buy today", its room stays reserved, and the withdrawn line points to the "Not buying today" release. The same commit updates `unverified_read.fundamentals_gap_text` (grow_lane False would otherwise say "Grow Today has no buy call on T today" while Home's lane shows T), with a test. It also pre-registers in the G-40 plan the rule for a ticker-day in both the clear-at-email cell and a later app held row. The R:R effect is on Analysis / Research only (the Watchlist card already re-checks R:R live). From EDT the 10:45 run drops it too, so MorningEmailShrinkResend stays due before 2027-03-14.
    - **OQ3:** room links for lane names (LaneNamesNoRoomLinks) are built as their own commit, C3b-8, before tripwire (i).
  - **Adversarial additions (adopted):**
    - **The 09:45 race:** an ok record counts only once today's scan heartbeat `last_run_at` ≥ `record.at`. Until then it reads not_yet, with emailed names at their locked size. Re-read the allocations when the heartbeat is newer than the cached allocations read.
    - **The trade path:** with a moved epoch, unlocked lane cards pass without `group_room` (room unread, no size, reason stated). Locked names keep their reserved size. The release path (same epoch) reuses the cards. `_wl_lane_inputs_cache` stores card dicts only.
    - **Held-day lines:** "📋 No Watchlist buy while 🏠 Grow Today holds new buys (above)."; pre-open: "No Watchlist buy before the 9:45 scan." Cooled / no_decision lines skip only VETO-list names, never an emailed name.
    - **The version bump:** 11 → 12 in C3b-4, plus a dated architecture note (cron rows stamped 12 carry no cron sizing change).
    - **Timing:** C3b-4 + C3b-5 in one push. C3b (all of it) and C4 must ship before tripwire (i). C3b-1 doesn't go live alone if the trend hold could lift first.
    - **The price-dispute class (agreed with lane A 2026-12-25):** a held call. XcheckBuyHold C1 lists `price_dispute` in `entry_eligibility._ABSTENTION_CHECKS`, which there means only binding priority (`_binding_hold`; the G-06 fallthrough at daily_briefing ~1435), not "no decision". Its Watchlist card is ENTRY_HELD "{T} — Price Unconfirmed, Held Today" with `hold_kind == "price_dispute"`. C3b keeps it OUT of `watchlist_lane._ABSTAIN_HOLD` (emailed → withdrawn, else cooled) and pins that. C1 doesn't touch `unverified_read.fundamentals_gap_text`; C3b-1 changes it after C1 commits.
  - **Order:**
    1. Lane A's XcheckBuyHold C0 → C1 → C2 + C1b.
    2. C3b-1 (`entry_rr_hold.in_lane` + `unverified_read.fundamentals_gap_text`, after lane A's C1 because it claims `unverified_read.py`).
    3. C3b-2 (pure lane rules).
    4. C3b-3 (`watchlist_lane_view.py`).
    5. C3b-4 + C3b-5 (Home wiring + render, one push).
    6. C3b-6 (Home ledger rows).
    7. C3b-7 (opt-ins).
    8. C3b-8 (room links).
    9. C3b-9 (docs).
  - **C3b-2 review notes for later commits (Opus reviewer r1, 2026-12-25):**
    - **C3b-4** must pin `held = lane_held_set(holdings, buys_on_et_day(...))`. Otherwise a bought-today lane card dropped by postpass falls through to the budget-unknown sweep and shows the wrong reason.
    - **C3b-5** relabels two Grow rows when the budgeted lane sizes the name: the PACING row (`overflow_picks`, via `pacing_override`) and the `composite_unavailable` row (LANE_DECIDES). Otherwise Grow's "no decision" row contradicts the lane's buy.
    - The race guard holds only because the cron stamps the record's `at` and the heartbeat's `ran_at` from the same job-start `now_et` (cron_runner.py ~3406 / ~6157). A future cron edit that moves either to a mid-run clock would leave the lane not_yet all day.
  - **C3b-1 review notes (Opus, 2026-12-25, SHIP):**
    - **C3b-4 / C3b-5 must add a lane-member branch to `unverified_read.fundamentals_gap_text`** (or pass a lane-member flag in place of `watchlist_emailed`). Otherwise, once Home's lane sizes a Watchlist name that wasn't emailed, 📈 Analysis's withheld line says "🏠 Grow Today has no buy call on T today" while Home sizes T.
    - **Accepted:** an owner who removes a name from the watchlist after the 09:45 email gets "stands as shown there" pointing at a card that's gone (low odds).
    - ~~**C3b-9:** the db.py loader docstring (~4179) still calls `source` display-only; since C3b-1 it decides the lane per ticker.~~ DONE 2026-12-26 (the C3b-3..5 docs commit).
    - **The EDT 10:45 run:** a stretched emailed Watchlist name now drops out of the re-sent email, which makes MorningEmailShrinkResend (due before 2027-03-14) matter more.
  - **C3b-3 review notes for C3b-4 / C3b-5 (Opus reviewer r1, 2026-12-25, FIX-FIRST on the release pointer, fixed in r2 (confirmed SHIP)):**
    - **`releasable`:** `watchlist_lane_view.view` adds the release pointer to a withdrawn line only for a ticker in `releasable`. C3b-5 passes the tickers of `budget_room.releasable(...)`, empty when the budget cache state isn't "ok". C3b-5 must also show the "Not buying these today?" popover whenever an emailed Watchlist name holds room, not only when Grow Today shows picks or adds (app.py ~14362-14367).
    - **Budgeted vs raw size:** the view can't tell a budgeted size from a raw F-255 size while both sizing versions are 11. After C3b-4's bump to 12, set `size_text` only when `sizing_version == daily_budget.BUDGET_SIZING_VERSION` (else size withheld), and pin it.
    - **Same inputs:** pass `called` from the budget cache the cards were budgeted with, and `phase` from `session_phase.phase(now)` at the `now` `decide` used. One `allocs` read feeds decide, postpass and the view's `emailed_open`.
    - **Dropped card text:** the view leaves out each card's `portfolio_caution` and `deterioration_warning` (both awareness-only); 📋 Watchlist still shows them. Decide this on purpose in C3b-5.
  - **C3b-8b build record (2026-12-26, `abba710d`; Opus planner + a separate adversarial Opus pass, owner: build now, always versions 14; Opus reviewer SHIP, 0 blocking, two text fixes confirmed in a second round):**
    - `headless_alert_engine._run_daily_budget(link_spec=)`: the link pass sits on the run's own strict allocations read, after it and before `cap_room.build_rooms`, so every room and every allocation stamp carries the links; `link_spec` None is identical to HEAD.
    - `lane_room_links.link_names(also=)` adds the emailed Watchlist tickers; bundles come from `compute_morning_picks` / `compute_watchlist_entries` `room_bundles` (final ENTER_NOW cards only, so a price-held name never joins); a missing name gets one 6mo history fetch, else reads unmeasured = linked.
    - Any failure ends linked / worst, never Grow-only; the lane goes red with "room_links: ... -- every pair read linked (group rooms read the worst case)". One `room links: ...` log line per run (`intraday room links: ...` intraday).
    - `group_cap_surfaces.attach_room_links` measures priceless Grow picks (GrowPricelessPickUnlinked closed); v14 stamps close AllocOnlyChainUnmerged for rows written from the deploy on (T21).
    - Versions 13 → 14; `tests/conftest.py` stubs `hae.fetch_price_history` to None suite-wide. Left open: PlanDownstreamNoLinks (M · buy), now folded into C4 as C4g.
  - **C3b-8a build record (2026-12-26, `bf3ded05`; Opus planner PROCEED WITH CHANGES, a separate adversarial Opus pass SHOW THE OWNER WITH CHANGES (7 changes adopted), Opus reviewer FIX-FIRST r1, confirming round SHIP, 0 blocking):**
    - New gate module `lane_room_links.py`: `link_names` (extra = `budget_view.lane_offered` tickers + every unreleased allocation, minus held, Grow's link names and blanks; base = Grow's `new_picks` + `overflow_picks` with no price filter), `measure` (`group_cap.pair_link`; a missing bundle = unmeasured = linked), `extend` / `extend_brief` (merge into Grow's Brief-measured `room_links`, never override). app.py `_lane_room_links_brief` runs in `_publish_new_position_budget` after `merge_brief`, before `postpass`, on all four publish paths.
    - **r1 blocking (fixed):** `link_names` returned None on an internal error, which read as Grow-only links. It now returns a `_worst_names` fallback (`failed` True: every pair linked, every name worst, no measure, no memo write).
    - Memos (internal plumbing, not in coord_freshness): `_lane_link_pairs_memo` per ET day (`pair_link` reads only sessions before today; one `_today_et()` read feeds key and measure; only pairs with both bundles stored), `_lane_link_load_fail` per 5-minute ET bucket. Bundles: `_grow_composites` first; ETF Grow picks via `load_all(t)` (Streamlit keys `load_all(t)` and `load_all(t, "6mo")` apart); everything else via `_parallel_load_all` (no timeout: a cold allocation-only name can slow the trade / release buttons once a day).
    - Versions 12 → 13; cron rows stamped 13 carry no cron sizing change. C3b-8b (owner 2026-12-26: the emails' links, before tripwire (i)) always moves both to 14.
    - New rows: GrowPricelessPickUnlinked (L, fold into C3b-8b), AllocOnlyChainUnmerged (L), PlanDownstreamNoLinks (M · buy, lane A).
  - **C3b-7 build record (2026-12-26, `6cda1343`):**
    - `realloc_targets.targets` considers the budgeted lane's ENTER_NOW cards after Grow Today's picks and adds (same `limit`, `seen`, skip rules); the card's `rr` is the same `entry_rr.measure` value, so it maps to `{"state": "ok", "rr": rr}` (missing → couldn't be measured). Lane names read "T (composite N, 📋 Watchlist)".
    - A dict Grow Today with no candidate now returns "No reallocation target today: 🏠 Grow Today and its 📋 Watchlist lane have no sized buy. Hold the cash."; None only for a non-dict or an error, which the trim card states as "No reallocation decision: today's 🏠 Grow Today couldn't be read." (was the either/or "consider Watchlist or hold cash"). The "or see 📋 Watchlist" tail is retired.
    - `tone_freshness.lane_sized_count` + `grow_count_text` / `entry_day_view._count_text`: Today's Actions appends " · K Watchlist" for K sized lane cards (on a no-setups day "0 Grow Today · 1 Watchlist"; never when the lane is held or closed, since it has no cards then). Both the count and the realloc read the lane through `watchlist_lane_view.shown_buys`, the block's own reader (Opus review: one detector, so neither counts a card the block hides); the trim card passes None for an offline brief.
    - tests/test_watchlist_lane_budget.py's realloc assertion now pins Grow names unchanged and lane cards considered (was: the lane key ignored).
  - **C3b-6 build record (2026-12-26, `04cfda67`; Opus reviewer FIX-FIRST r1, confirming round SHIP):**
    - `_home_lane_inputs` writes `gate_ledger.build_watchlist_suppression_rows(..., source="app", held_tickers=, now_et=)` rows after the card loop in the fresh-build branch only (a cache hit wrote already), under `db.has_db()` and not read-only, in its own try; result `_wl_lane_gate_ledger_save_result`. No `build_enter_now_rows` / `save_recommendations` (AST-pinned).
    - The sector map is `sector_fit.sector_gate_context(t, bundle.get("sector"), port_df)["sector"]` per ticker (the page's map): `build_card` stamps `sector` only on ENTER_NOW cards, which are never rows.
    - r1 blocking (fixed): the new save-result key was not in `system_health._WRITE_OUTCOMES`, so a failing Home ledger write never showed on 🩺 System Trust ⑥; registered, "unknown" expected on a session where Home built no lane card.
    - Population lines: docs/plans/entry-timing.md (E6 note: a Home G-40 row never fixes an E6 cell unless that ticker-day's `enter_now` row is missing) and docs/plans/entry-regime-check.md §4 (regime population unaffected; app ledger population gains Home rows, split from page rows only by the ship date).
    - Same-class wording fixed: the 📖 User Guide "Price stretch", "Entry R:R" and "Price sources disagree" paragraphs (only Grow Today's own emails are Grow Today's call; Home's Watchlist block listed), the `_home_lane_inputs` docstring (tone_read_at), and the comments at entry_rr_hold.py ~26, price_dispute_hold.py ~205, entry_eligibility.py ~422.
  - **C3b-4 + C3b-5 build record (2026-12-26, `ccc3db3d`, F-388; Opus reviewer FIX-FIRST r1, confirming round SHIP, 0 blocking):**
    - **r1 blocking (fixed):** `_home_lane_inputs` read the previous publish's `lane_budget`, so a name that had just left Grow Today's picks got `grow_lane` True and skipped G-40, the R:R leg and the price check. Home now calls `entry_rr_hold.in_lane(T, None, allocs, today)`: only the allocation leg (an emailed `scan:morning` / `intraday` row), pinned by AST tests.
    - **r1 adopted (non-blocking):** publish None when an input `decide` needs is unread (never an empty cache for a failed read; a held, bear or closed-session build publishes no cards on purpose); skip the card build on a held / bear Grow Today day or outside the open session; Home's `tone_read_at` joins the card-cache key; a non-empty Grow Today with no lane key shows the lane's unread line.
    - **The C3b-3 note's sizing-version guard is deliberately NOT built:** `apply_to_sizing` stamps the version even on a passthrough, and both versions are pinned equal (12), so the guard could not tell a budgeted size from a raw one. The guarantee is `budget_view.postpass`'s fail-closed sweep plus `_withhold_all`: no lane card leaves postpass with an unbudgeted size.
    - **Home lane vs the 📋 Watchlist page, on purpose:** no live tone or macro fallback on Home (Home's own read is the live read; an unavailable tone holds every card, so the lane fails closed to no decision); `soft=None`; each card's `portfolio_caution` and `deterioration_warning` are left out (awareness-only; the page still shows them); `in_lane` reads only the allocation leg (r1).
    - **Card-cache key:** ET day, epoch, 5-minute bucket, the scan heartbeat's `last_run_at`, the record's `at`, the candidate set, `tone_read_at`. It leaves out the trend state, macro events and the group read (they reach the cards at the next bucket).
    - **An empty book frame without a Ticker column** reads the held set unread, so the lane reads unread.
    - **Couplings:** `watchlist_lane.RUN_ROW` = 13 equals `cron_runner._WATCHLIST_RUN_ROW` (test-pinned); the record's `at` and the heartbeat's `ran_at` share the cron's job-start clock (see the C3b-2 note).
    - **`PRE_OPEN_LINE` is unreachable on Home in practice:** before the open Grow Today already carries a `tone_not_today` `entry_hold`, and the view checks Grow's hold first (on purpose), so the held line shows; from 09:30 until the scan finishes, decide's not-yet banner shows. No money risk; the ccc3db3d body's "pre-open lines" never render. The closed-day / after-close banners are unreachable in practice for the same reason (Grow Today's `tone_not_today` hold, and every trend-hold day: `trend_hold.apply_to_grow` sets the day hold).
    - **app.py wording left for the next lane-B app.py commit (C3b-6):** the 📖 User Guide "Price stretch" paragraph still says names already emailed today are Grow Today's call (since C3b-1 an emailed Watchlist name faces G-40); the `_home_lane_inputs` docstring's cache-key list leaves out `tone_read_at`.
    - **Not yet:** no Home ledger or recommendation-log rows for lane names until C3b-6; no room links on lane cards until C3b-8 (LaneNamesNoRoomLinks).
  - **Design files:** c:/tmp/c3b_handoff/planner.md and adversarial.md (session handoff; this note is the durable record).
- The ETF test is vacuous for now (WatchlistEtfNoCall).
- An EDT 10:45 allocation shrinks a Still Ready size (fix with MorningEmailShrinkResend before 2027-03-14).
- Redeploy F-324: does it cover lane targets?
- Confirm A6 C9-C12 don't edit the Watchlist page before C4.
- New invariant tests: never re-size upward; a released name reads "Not buying today"; a 10:45 failed run keeps the lane; the half-day hold; scan fresh but run unfinished → not_yet; a cron Go name missing from Home's picks still reaches the lane.

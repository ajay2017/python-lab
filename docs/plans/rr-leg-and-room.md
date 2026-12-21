# Batch 1e — R:R leg in the shared buy decision; Research sizes before "Buy today"

**Status:** **BUILT 2026-12-21:** C1 `a65c8937`, C2 `f94fa00b`, the `rr_lane` → `rr_in_lane` rename `13532cef`, C3 docs (F-357); C4 (optional `under_one_share` wording) not built. Earlier: BUILD SPEC WRITTEN 2026-12-20 late (lead, read-only, re-anchored at `4b6666a8`; section "Build spec" below). **Build starts only after group cap C3 and C4 are both committed** (C3: cron files, in progress in this session; C4: app.py, `cluster_watch.py`, `analysis_fit_hold.py` follow-ups, in progress in another session). Every anchor below is re-grepped at build. Earlier: DESIGNED 2026-12-20 (planner claude-opus-5-5: PROCEED WITH CHANGES, read-only at HEAD `24d6151c`; lead spot-checked grow_rr_note.py:26-27, the three `entry_check` callers, `budget_view.grow_list_known` / `plan_downstream`, `budget_room.released`, the G-32 shadow Status, the app.py ~32059 caption). **Owner answered Q1–Q8 as recommended (2026-12-20): Q1 = C, Q5 = B; Q7 logged GrowRrNoteDisclaimer and re-scoped EmailRrBelowBarUnflagged. Q8 changed by the owner the same day: the group cap's C1 goes first and 1e follows its C4** (C1–C4 are fully decided; 1e and C2 share files). Batch 1d (`1eba140a`) shifted app.py: the caption is now ~32049-32077; re-read every app.py anchor at build. Build after batch 1d commits (both edit app.py), before ClusterWeightUncapped C2 (shared `analysis_fit_hold` / `budget_view` / tests/test_buy_decision.py stack).

Register rows: AnalysisEntryNoRrBar (M · buy, H at tripwire (i)), ResearchRoomUnderOneShare (M · buy, H at tripwire (i)); deadline for both: before the S&P 500 trend hold lifts (owner Q8-1, Option B).

## Facts (verified at `24d6151c`)

- `entry_eligibility.DEFAULT_CHECKS` (390-391) is used with no `checks=` by 📋 Watchlist (watchlist_advisor.py:881) and Analysis / Research (`analysis_entry_decision` :1068). Grow Today (daily_briefing.py:1211) and redeploy (redeploy_buy_check.py:421) pass their own lists. Watchlist ENTER_NOW is already held below 2:1 by G-13 (watchlist_advisor.py:719), so the leg goes into `buy_decision.decide`, not `DEFAULT_CHECKS` (a second R:R hold on Watchlist could move the G-37 counted population).
- Analysis measures `entry_rr.measure(price, r["stop"], targets["base"])` (app.py:31695) = `entry_rr.from_bundle`; decide with `entry_rr.classify` (unrounded), display with `rr_readout.fmt_ratio_vs`. `targets.risk_reward` (1dp) has no production caller.
- Analysis and Research write no entry-hold ledger rows (the only Analysis ledger write is G-18 stop-breach, app.py:31597-31605), so the new hold moves no history table, no G-37 / G-32 population, and not the 2027-01-07 entry-regime read.
- Grow Today does not enforce 2:1: G-32 is shadow (docs/plans/grow-today-rr-gate.md Status), and `grow_rr_note.py` 26-27 prints "Grow Today doesn't enforce the 2:1 entry bar yet (its R:R rule is still being measured)." 11 of the 12 recorded new picks are below 2:1. G-32's open U8 ("Analysis: keep the caveat vs withhold the size") is this row; the golden rule answers it "withhold".
- Research's `_budget_gate` (buy_decision.py:319-356) reads Home's `_new_position_budget_cache["left"]`; Analysis sizes from `budget_view.plan_downstream` (app.py:3564-3580; budget_view.py:805-1007), which re-reads trades and emailed allocations, charges the Watchlist plan, and applies `daily_budget.allocate`'s one-share rule (407-409) and remainder floor (`BUDGET_PARTIAL_MIN_FRACTION` 0.25). So `left < price` alone misses real zero-share cases.

## Owner questions (planner recommendation in bold)

1. **Q1 Grow Today names.** (A) R:R leg on every not-held Buy (Research / Analysis contradict the Grow Today card for ~11 of 12 picks after the lift); (B) turn G-32 on now (pre-empts the 12-17 readout gate, cuts most picks); **(C) Grow Today's lane decides its own names: the leg applies to not-held Buys outside today's Grow Today list / non-released emailed allocations; unknown lane → the leg applies (fail closed). G-32 later rules for Grow Today names everywhere at once.**
2. **Q2 ETFs: included** (one rule for all new money).
3. **Q3 Held adds: no R:R leg of Analysis's own** (the add stays Grow Today's call); the R/R tile turns grey (a fact) for held and in-lane names.
4. **Q4 Ledger: no G-ID, no `gate_suppressions` row** (like every Analysis entry hold; a buy of an R:R-held name is not tagged "Bought while held").
5. **Q5 Research room: (B) Research runs the same `plan_downstream` ask Analysis runs and says "Buy today" only when that size is ≥ 1 share** (vs (A) the narrow `left < price` check).
6. **Q6 EntryCheckNoExtension: does not ride along** (new policy leg; owner sets values).
7. **Q7 Log GrowRrNoteDisclaimer (M · wording, same deadline):** grow_rr_note.py:26-27 / 55-61, callers app.py:14346 / :14707, User Guide app.py:51120; re-scope EmailRrBelowBarUnflagged (its fix would copy the disclaimer into the email). Under Q1 = C the card shows R:R as a number only.
8. **Q8 Sequencing: batch "1e" right after 1d**, before ClusterWeightUncapped C2 (C1 is unwired and may go first); never in parallel with cluster C2 / C5.

## Chunks

1. **C1 R:R leg** (implementer, Opus reviewer; one commit, the hold and the caption deletion ship together). New pure `stock_analyzer/entry_rr_hold.py` (`_GATE_FILES` + docs/review-policy.md line): `CHECK_RR`, `CHECK_RR_UNREAD`, `CHECK_RR_FAILED`; `in_lane(ticker, budget, allocs, today)` (None = unknown → leg applies); `hold(bundle)` ("below" / "no_upside" → policy hold vs `RR_ENTRY_MIN`; "unknown" → unread hold, never a pass; clears-when from `rr_pullback.pullback_to_rr`); `apply(decision, *, ticker, bundle, lane)` mirroring `analysis_fit_hold.apply` (exception → withhold); `tile(...)`. `buy_decision.decide` calls it after `analysis_fit_hold.apply` in the not-held block (~142-145). `entry_eligibility._ANALYSIS_SHARES_EXTRA` (1245-1248) gains labels; `DEFAULT_CHECKS` unchanged. app.py: `_buy_book_inputs` (5889-5941) adds `budget` and `allocs`; delete the caption app.py:32059-32087; the R/R tile reads `entry_rr_hold.tile`. constants.py 414-419 comment only (value unchanged).
2. **C2 Research sizes first** (implementer, Opus reviewer; Analysis side moved, not changed). New pure `stock_analyzer/buy_size.py` (`_GATE_FILES`): `ask_for(...)` (app.py:30589-30626 moved verbatim), `research_gate(...)` (≥ 1 share → Buy today stands; unknown → grey "No decision"; exhausted → amber "Not a buy today — …", "today's room left is less than one share of T" when 0 < left < price; F-255 None → grey or amber by cause). Research block (app.py:12313-12365) runs `_budget_downstream_plan(_f255_nc, [ask], mirror_gt=True, independent=True, need_wl=True)` and passes `size=` to `research_view`; the not-held leg uses `research_gate` in place of `_budget_gate(budget, False, t)`; the held-add leg is unchanged. No new cache.
3. **C3 docs** (lead): next F-ID superseding F-43b (requirements.md ~635), touch F-354; architecture `RR_ENTRY_MIN` row and "R:R entry caveat" row; User Guide app.py ~51298 ("awareness only — they don't block you" becomes false) + Analysis / Research text; user-manual; G-32 plan U8 answered; register (close both rows; log Q7 and the siblings); shipped-log; CLAUDE.md; live-checks.
4. **C4 (optional, L)**: `daily_budget.allocate` marks `exhausted_by` "under_one_share" when left > 0, `hold_reasons.budget_note` words it ("already used" is wrong then). No size change.

## Siblings (fix the class)

R:R: Watchlist G-13 (enforced, parity reference); redeploy headlines (enforced); `realloc_targets.py` 37-47 (enforced); grow_rr_note (Q7); a Grow Today name below 2:1 reads Near Entry on 📋 Watchlist while Grow Today sizes it (existing, owned by G-32); PlaceholderTargetRR (G-32 U3; the same `entry_rr` predicate, so a U3 rule reaches this leg). Zero-share calls: Research not-held leg (this batch); held-add leg (Grow Today's own size, consistent); Watchlist Enter Now card with a budget-withheld size (app.py ~35129-35132; lead to check the badge); "already used" wording (C4). 1d's phrase guard does not list "judgment call" (optional add).

## Tests (must include)

Through `decide` and `research_view`: R:R exactly 2:1 via the float-noise triple (384.25, 381.21, 390.33) → size; 1.99 and 1.995 → held, shown "1.99"; target / stop missing, stop = price, stop > price → unread hold; target ≤ price → no-upside hold; ETF both sides. Lane: in today's list → no hold; cache dated yesterday / weekend / None → held; allocations in / released / None. Held Buy below → no hold, grey tile; trend + R:R → trend binds, R:R under "Also:"; `apply` raising → no size. `show_entry_zone` False when R:R-held. Pins: `DEFAULT_CHECKS` unchanged; Watchlist output unchanged; AST: no "your judgment call" / "weak entry here" in app.py, `buy_decision.decide(` twice, `_buy_book_inputs` returns budget + allocs. Room: F-255 1 share, left = price → Buy today, left = price − $0.01 → less than one share; F-255 10, left = price → Not a buy (remainder floor); left 3 × price → Buy today; left 0, leverage-called, released, unknown; F-255 None portfolio unknown / over cap; Grow Today mirror; Watchlist charges shrink room. Parity property: `research_view` says "Buy today" iff Analysis's plan gives ≥ 1 share. AST: `buy_size.ask_for(` from Analysis and Research; Research calls `_budget_downstream_plan(` once.

## Build spec (lead, 2026-12-20 late; anchors at `4b6666a8`, re-grep at build)

**Preconditions.** (1) Group cap C3 and C4 committed: C4 edits the Analysis group-bundle load (app.py ~30600-30630), `analysis_fit_hold.apply_group` and the Watchlist page, which sit next to 1e's edits; 1e C2 moves the Analysis ask block. (2) `git status` clean of other sessions' uncommitted work in the files below; commit by explicit path. (3) Batch 1b C3 (Scanner / Catalyst relay) depends on C2's `size` path: the relay passes `size=` to `research_view` so a "Buy today" there means ≥ 1 share, as on Research and Analysis.

**What changed since the plan was written (C2a / C2b).** `buy_decision.decide` (buy_decision.py:82-174) now runs, in the not-held, priced branch: `analysis_fit_hold.apply` (:152-155), then `analysis_fit_hold.apply_group` (:161-163), a no-op unless a size is still on offer. `_buy_book_inputs` (app.py:5875-5931) now returns `group_read` as well.

### C1 `feat(` R:R leg (one commit: the hold and the caption deletion together; implementer → Opus reviewer)

- **New pure `stock_analyzer/entry_rr_hold.py`** (add to `_GATE_FILES`, one line in docs/review-policy.md):
  - `CHECK_RR = "rr"`, `CHECK_RR_UNREAD = "rr_unread"`, `CHECK_RR_FAILED = "rr_failed"`.
  - `in_lane(ticker, budget, allocs, today) -> bool | None`: True when the ticker is in today's Grow Today list (`budget_view.grow_list_known(budget, today)` and the ticker in `budget["grow_tickers"]`) or in today's emailed allocations that aren't released (`budget_room.released` semantics: a released one is not in lane). None when either source can't be read for today (a cache from another ET day, None, offline): the leg then applies (fail closed, Q1 = C).
  - `hold(bundle, price=None) -> dict | None`: measures with `entry_rr.from_bundle` (the same as `entry_rr.measure(price, r["stop"], targets["base"])` at app.py ~31774) and classifies with `entry_rr.classify` (unrounded). "below" / "no_upside" → a policy hold against `RR_ENTRY_MIN` with `clears_when` from `rr_pullback.pullback_to_rr`; "unknown" (stop or target missing, stop ≥ price) → an unread hold (`CHECK_RR_UNREAD`), never a pass; "ok" → None. Display via `rr_readout.fmt_ratio_vs`.
  - `apply(decision, *, ticker, bundle, lane)`: mirrors `analysis_fit_hold.apply`. A no-op when no size is on offer, for held names (Q3), or when `lane` is True. Otherwise the R:R hold withholds the size; an exception gives `CHECK_RR_FAILED` and withholds (never a pass).
  - `tile(decision, rr, *, held, lane) -> dict`: the R/R tile's state. A grey fact for held and in-lane names (Q3); otherwise the leg's state.
- **`buy_decision.decide`:** call `entry_rr_hold.apply(out, ticker=ticker, bundle=bundle, lane=entry_rr_hold.in_lane(tk, book.get("budget"), book.get("allocs"), today))` **after `analysis_fit_hold.apply` and before `apply_group`** (lead call). An R:R-held name then has no size on offer, so the group step stays a no-op and its correlation work doesn't run. When both would hold, the R:R reason heads and the others go under "Also:" as today. Book keys absent (old callers, tests) → `in_lane` gives None → the leg applies.
- **`entry_eligibility._ANALYSIS_SHARES_EXTRA`** (entry_eligibility.py:1253) gains labels for the three checks. `DEFAULT_CHECKS` (:390) is unchanged (Watchlist parity; pinned by a test).
- **app.py:**
  - `_buy_book_inputs` adds `"budget": _get_or_offline(st.session_state, "_new_position_budget_cache")` and `"allocs": _budget_strict_allocations()`, read once.
  - Delete the "Strong stock, weak entry here … your judgment call." caption block (app.py ~32137-32162, the `if _entry_rr.classify(_rr_m) == "below"` block).
  - The R:R metric (~32135) reads `entry_rr_hold.tile`. Recheck the other `_entry_rr.measure` sites (~15663, ~21550, ~30812, ~33983) are display-only reads that don't decide anything.
- **constants.py** `RR_ENTRY_MIN` (:423): comment only, value unchanged.
- **GrowRrNoteDisclaimer** (M · wording, logged under Q7, same deadline; rides in C1): `grow_rr_note.TAIL` (grow_rr_note.py:26-27) and the "the 2:1 bar 📋 Watchlist and 📈 Analysis apply" clauses go. The Grow Today card states the R:R as a number only (callers app.py ~14410, ~14773). Update its tests and the User Guide line.

### C2 `feat(` Research sizes first (implementer → Opus reviewer)

- **New pure `stock_analyzer/buy_size.py`** (add to `_GATE_FILES`):
  - `ask_for(...)`: the Analysis ask block (app.py ~30665-30706, from `for _at, _ar in results.items():` through the `_an_asks.append`), moved verbatim. The held-add branch uses `_sizing_path.size_position`; the not-held branch uses `position_sizing(..., MODERATE_RISK_PCT, ..., SINGLE_NAME_CEILING, net_capital=..., max_capital_pct=NET_CAPITAL_POSITION_CAP_PCT)`.
  - `research_gate(plan_row, *, price, f255_ps)`:
    - ≥ 1 share → "Buy today" stands.
    - Plan unknown → grey "No decision — today's new-position budget couldn't be checked".
    - Room exhausted → amber "Not a buy today — …"; when 0 < left < price, the reason is "today's room left is less than one share of T".
    - F-255 None → grey or amber by cause.
- **Research block** (app.py ~12366-12411): build the one ask with `buy_size.ask_for`. Run `_budget_downstream_plan(_f255_nc, [ask], mirror_gt=True, independent=True, need_wl=True)` once (the Analysis call, app.py ~30703). Pass `size=` to `research_view`. In `research_view` / `_research_view` (buy_decision.py:368 / :392), the not-held leg uses `research_gate` in place of `_budget_gate(budget, False, t)` (:449). The held-add leg (:439) is unchanged. No new cache.
- **Parity property:** `research_view` says "Buy today" iff Analysis's plan gives ≥ 1 share for the same ticker and inputs.

### C3 docs (lead) and C4 (optional, L)

As in "Chunks" above: the next F-ID superseding F-43b; F-354 touched; architecture rows; User Guide (~51298 "awareness only — they don't block you" becomes false, plus the Analysis / Research text); user-manual; G-32 plan U8 answered ("withhold"); register closes AnalysisEntryNoRrBar, ResearchRoomUnderOneShare and GrowRrNoteDisclaimer, and logs the siblings; shipped-log; CLAUDE.md; live checks. C4 `daily_budget.allocate` "under_one_share" wording only if time allows.

### Tests (write first; plus the plan's "Tests" list)

- `decide`: R:R leg placement. R:R held + group held → R:R heads, no group correlation call (spy `group_cap.decide`). In lane → no R:R hold, and the group step still runs. Book without `budget` / `allocs` → the leg applies.
- AST: `entry_rr_hold.apply(` sits between `analysis_fit_hold.apply(` and `analysis_fit_hold.apply_group(` in `decide`; `_buy_book_inputs` returns `budget` and `allocs`; the caption strings are gone; `grow_rr_note` has no "doesn't enforce".
- Time-context: the lane cache dated yesterday (weekend, holiday, after-hours visit) → None → the leg applies; an allocation emailed at 09:45 and released at 10:12 → not in lane.
- Watchlist output byte-unchanged (`DEFAULT_CHECKS` pin); `grow_today_golden.json` unchanged except the R:R note text where the fixture carries it (regenerate only that, and state it).

**Review and commit trailers:** each `feat(` cites `Design = planner (claude-opus-5-5): PROCEED WITH CHANGES` (the 2026-12-20 pass), `Build = implementer (<model>)`, and the Opus `Review =` line. No push in a cron window.

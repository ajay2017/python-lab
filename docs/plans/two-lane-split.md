# Two-lane split: two Claude sessions working the queue at once

**Status:** ACTIVE 2026-12-21 (both lanes open). PROPOSED 2026-12-21 (lead, claude-opus-5-5; owner asked the lead to make the calls). Replaces nothing in the agreed order: it splits the order of 2026-12-19 / 2026-12-20 (CLAUDE.md "What's queued", docs/bug-register.md "Order agreed 2026-12-19" and its order changes) into two lanes that never edit the same file at the same time.

## Order 2026-12-22 (owner, evening): money effect first

Owner 2026-12-22, after the lead scored each item by its effect on growing and protecting the book (now, or when the S&P 500 trend hold lifts). Supersedes the step order in the two tables below where they differ; file claims and commit rules are unchanged.

| # | Lane A (`app.py`) | Lane B (engine / cron / `daily_briefing.py`) |
|---|---|---|
| 1 | A4 C3b-1 → C3b-2, one push | read-only: FixedPct C2 planner + **SellSignalEitherOr planner** (owner answer exit vs sized trim) |
| 2 | A4 C3a-i → ii → iii (stop the second sale voices: Tune-up, 📡 Signals, ⚖️ Rebalancer) | FixedPct C2 build |
| 3 | A6 StaleAfterTradeShowsDecisions | **SellSignalEitherOr build** (H · money; moved from lane A: its file is `daily_briefing.py`) |
| 4 | A7 batch 2 app legs (buys that never surface; ready for the lift) | ~~**LeverageLimits B core**~~ DONE 2026-12-23 (`cd05ea5b`, F-373; 2.25× limit live; follow-ups U2 → C5 → C0 → C4) |
| 5 | A8 ResearchReportPack (after B3 commits) | B3 entry timing |
| 6 | Filler: A4 C4 (Regime Fit beta leg), C5 (tidy), A5 (1b C2 debrief wording + C3 Scanner leg) | B4 EmailRrBelowBarUnflagged (not while A5 holds `cron_runner.py` / `notify.py`) |

- Hard dependencies kept: C3b-1 → C3b-2 → C3a → C5; SellSignalEitherOr ships with or after C3a-ii (the 📡 Signals relay), so the two never disagree (lane B's planner, 2026-12-22); `daily_briefing.py` one lane at a time (C3b → FixedPct C2 → SellSignalEitherOr → A5); `buy_decision.py` B3 → A8; A5 and B4 never at once.
- Filler rows (C4, C5, A5) are existing breaks of the golden rule (CLAUDE.md Operating posture): they stay queued, not dropped.
- Tripwire (i) (an S&P 500 close reading Steady or Rising): lane B finishes its in-flight commit and takes LeverageLimits B core next; lane A takes A7 next, then A8.

## Why two lanes, and why this cut

Both sessions share ONE working tree on `main` (no worktrees: single-branch repo). So the only safe split is by file: if two sessions edit the same file, staging "by name" sweeps in the other session's half-finished hunks. Almost every display fix edits `app.py`, so:

- **Lane A** owns `app.py` and the display work that rides with it.
- **Lane B** owns the cron and engine side (`cron_runner.py`, `headless_alert_engine.py`, `daily_briefing.py`, `exit_advisor.py`, `notify.py`, `watchlist_advisor.py`), the planner passes, and the entry-timing batch.

Expected gain: less than 2×. Opus reviews, owner answers and the ~14-minute commit hook stay the slow steps. The real gain is that cron and planner work stop waiting behind the app.py queue.

## Lane A (app.py lane)

| Step | Work | Files | Gate |
|---|---|---|---|
| A1 | Batch 1e C2 (🔍 Research sizes first, ResearchRoomUnderOneShare; `rr_lane` → `rr_in_lane`), then 1e C3 docs | new `buy_size.py`, `buy_decision.py`, `budget_view.py`, `app.py`, docs | Opus review (gate files) |
| A2 | **Next ready of:** TuneupSellNotDecided (once B1's planner pass is answered) or 1b C1a | see below | — |
| A3 | Batch 1b C1a → C1b → C1c (C1c keeps the "Market not risk-off" tile at `entry_eligibility.py:~1132`, same bug as the tone label) | `app.py`, `scoring.py`, new `analysis_verdict_line.py`, `tone_freshness.py`, `entry_eligibility.py` (C1c only) | Opus review |
| A4 | TuneupSellNotDecided, if not done at A2 | `risk_advisor.py`, `act_sell_cover.py`, `app.py` | planner (B1) + Opus |
| A5 | Batch 1b C2 (DebriefWatchNoDecision) and C3 (Scanner leg) | `debrief_advisor.py`, `notify.py`, **`cron_runner.py`**, `scanner.py`, `signal_reconciliation.py`, **`daily_briefing.py`**, `ranking.py`, `app.py` | claims the two bold files from lane B (see "File claims") |
| A6 | StaleAfterTradeShowsDecisions | `coord_freshness.py`, `app.py` | planner (B1) + Opus |
| A7 | Batch 2 app legs: GrowHeldListResiduals, MoversPartial, the ScanDropUnnamed Grow leg (the CronNoAddCooldown app leg dropped 2026-12-21: the app already sets `days_since_last_buy`, app.py:7653) | `app.py`, `scanner.py` | Opus where a gate file is touched |
| A8 | ResearchReportPack R1 → C1 → C2 + C3 → C4 | `app.py`, `quick_research.py`, `buy_decision.py` | after B3 commits (its final entry wording) |

Rides along in lane A when its file is open: RrTooltipSecondBar, PullbackNavPathStale (Home), RrLaneMissesHeldGrowPicks (`budget_view.py` / `entry_rr_hold.py`, so A1).

## Lane B (cron / engine / planner lane)

| Step | Work | Files | Gate |
|---|---|---|---|
| B1 | Planner passes, read-only, start at once: TuneupSellNotDecided, StaleAfterTradeShowsDecisions, the entry-timing batch (EntryRuleZoneSplit + EntryCheckNoExtension). Each returns owner questions WITH a recommended answer. | none | `planner` (claude-opus-5-5) |
| B2 | Batch 3, cron vs app parity, cron-side legs: CronScanUnreadUnnamed, CronNoMovers, the CronNoAddCooldown cron leg, CandidateDetDepthOnly, the ScanDropUnnamed cron leg, IndexBarLag (check its files first; an app.py leg goes to A7), CronLeadingSectorsEmpty (disclose only until the ~01-15 re-run) | `cron_runner.py`, `headless_alert_engine.py`, `daily_briefing.py`, `exit_advisor.py`, `watchlist_advisor.py` | Opus review (gate files). **Must commit before A5 starts**; if it can't, A5 waits (file claims). |
| B3 | Entry-timing batch build | `buy_decision.py`, `entry_eligibility.py`, `watchlist_advisor.py` | starts only after **A1 and 1b C1c** have committed; planner answers + owner values first |
| B4 | EmailRrBelowBarUnflagged | `cron_runner.py`, `headless_alert_engine.py`, `notify.py`, `entry_day_view.py`, `watchlist_advisor.py` | after A1 commits; not while A5 holds `cron_runner.py` |
| B5 | Sizing basis: ~~CashAsOfFrozenConnection~~ (DONE 2026-12-24 as LeverageLimits C5, `15cfe417`, F-379), LeverageLimits B core (+ CumulativeExposureCap, LeverageTripwireReadout's engine part) | `daily_budget.py`, `cron_runner.py`, `constants.py`, new modules | planner (LeverageLimits B pass already started) + owner values (Q1) + Opus |

## File claims (the one rule that prevents damage)

- A lane **claims** a file when its build starts editing it and **releases** it when that commit lands. The claim is written in the table below, edited only by the lane making the change, and checked before any build starts.
- Known crossings, decided here:
  1. `buy_decision.py`: A1 → B3 → A8, in that order.
  2. `entry_eligibility.py`: 1b C1c (A3) → B3.
  3. `cron_runner.py` / `daily_briefing.py`: B2 → A5 → B4 / B5.
  4. `watchlist_advisor.py`: B2 → B3 → B4 (all lane B, in order).
  5. `notify.py`: B2 → A5 → B4 (added 2026-12-21, B2 planner; both lanes agreed).
- Shared every-commit files: `tests/test_pillar_ceiling.py` (the `_GATE_FILES` count), `scripts/antipattern_baseline.json`, CLAUDE.md, `docs/bug-register.md`, `docs/live-checks.md`, `docs/shipped-log.md`, `docs/review-policy.md`. Edit them **right before** the commit, re-read them first (the other lane may have bumped a count), commit at once, never leave them dirty.

| File | Claimed by | Since |
|---|---|---|
| `app.py`, `stock_analyzer/tone_freshness.py`, `stock_analyzer/entry_eligibility.py` (the "Market not risk-off" tile only), `tests/test_entry_hold_c4b.py`, any test pinning a changed string | lane A (A3 done: C1c at `fcba54b6`; released after it, `entry_eligibility.py` passes to lane B for B3) | 2026-12-21 |
| new `stock_analyzer/entry_stretch.py`, new `stock_analyzer/entry_stretch_readout.py`, new `scripts/entry_stretch_readout.py`, new `tests/test_entry_stretch.py`, new `tests/test_entry_stretch_readout.py`, new `docs/plans/entry-timing.md`; until the C0 commit lands: `docs/bug-register.md`, `docs/shipped-log.md`, `docs/live-checks.md`, `CLAUDE.md` | lane B (entry-timing C0 readout + B2-lite close-out docs; B2-lite C1 `a9ed1f3f`, C2 `0f2f8b9b`; C0 landed `c75d2db8`, the shared docs released) | 2026-12-21 |
| new `stock_analyzer/risk_off_session.py`, new `tests/test_risk_off_session.py`, `stock_analyzer/sold_today.py`, `stock_analyzer/exit_advisor.py`, `stock_analyzer/daily_briefing.py`, `stock_analyzer/headless_alert_engine.py`, `cron_runner.py`, `.claude/hooks/pre_tool_checks.py`, `docs/review-policy.md`, `tests/test_pillar_ceiling.py`, `docs/plans/risk-off-repeats.md`; `app.py` for C1b's six hunks only (`_publish_brief_coord_caches`, `_SYNTH_SCHEMA_VER`, the Home memo signature, the Act Today `risk_off_done` caption, Risk Analysis's risk-off pointer, one User Guide sentence; lane A agreed 2026-12-22, released when C1a + C1b land) | lane B (RiskOffRepeatsAfterLog C1, H, ahead of B3; owner 2026-12-21 / 2026-12-22) | 2026-12-22 |
| new `stock_analyzer/concentration_trim.py`, new `tests/test_concentration_trim*.py`, `stock_analyzer/daily_briefing.py`, `stock_analyzer/act_trim_fold.py`, `stock_analyzer/brief_trim_merge.py`, `stock_analyzer/rec_events_capture.py`, `stock_analyzer/rec_events_readout.py`, `stock_analyzer/debrief_unprompted.py`, `stock_analyzer/performance_review.py`, `app.py` (`_SYNTH_SCHEMA_VER` 77, the concentration-card caption, the rec-events readout label, one User Guide sentence), `.claude/hooks/pre_tool_checks.py`, `tests/test_pillar_ceiling.py` (`_GATE_FILES` 221), `docs/review-policy.md`, tests pinning the G-04 / G-09 reason strings | lane A, RELEASED at the C3b push (`b21a4af8` + `bc3cb4fa`) (A4 C3b-1 + C3b-2; owner answers 2026-12-22; lane B agreed ~14:55 ET and takes `daily_briefing.py` / `act_trim_fold.py` / `brief_trim_merge.py` back after the C3b push for its FixedPct C2) | 2026-12-22 |
| `stock_analyzer/entry_eligibility.py`, `stock_analyzer/buy_decision.py`, `stock_analyzer/watchlist_advisor.py`, `stock_analyzer/entry_stretch.py`, `stock_analyzer/entry_rr_hold.py` (lane read only, if the spec needs it), the RSI line in `stock_analyzer/daily_briefing.py` (GrowThesisWaitForPullback), the G-40 rows in `gate_registry.py` / the gate-phrase / held-label maps, new `tests/test_entry_stretch_live*.py`, tests pinning changed entry strings, `docs/plans/entry-timing.md`, `stock_analyzer/gate_ledger.py`, `stock_analyzer/gate_held_buys.py`, `stock_analyzer/self_track_record.py`, `stock_analyzer/redeploy_buy_check.py`, `stock_analyzer/headless_alert_engine.py`, `stock_analyzer/watchlist_lane_checks.py`, `cron_runner.py` (the Watchlist lane / held-log lines only), the legacy Grow Today golden file, `docs/plans/entry-regime-check.md` (§4 footnote); shared every-commit files (`pre_tool_checks.py`, `review-policy.md`, `test_pillar_ceiling.py`, `requirements.md`) right before the commit, after lane A's Yahoo C1 lands; `constants.py` (`ENTRY_STRETCH_MAX_ATR` only) and the `docs/architecture.md` constants row edited right before the commit (lane A's Yahoo C1 shares both); `app.py` only for hunks lane A clears (Analysis "Stretch" tile, one User Guide sentence) | lane B, RELEASED at the C2 push (C1 `c8eb5a79`, C2 `146d9ea5`, 2026-12-23 15:50 ET) (B3 entry timing, owner go 2026-12-23 ~11:30 ET) | 2026-12-23 |
| `app.py` (Tune-up / Risk Analysis / Signals sites), `stock_analyzer/risk_advisor.py`, `stock_analyzer/act_sell_cover.py`, `stock_analyzer/beta_repair.py`, new `stock_analyzer/tuneup_decision.py`, the settlers it needs (`held_trim_owner.py`, `tuneup_cover.py`, `standing_trim_settle.py`), `rebalancer.py` / `gate_registry.py` (G-01 wording), new `docs/plans/tuneup-sell.md`, tests pinning those strings | lane A (A4 TuneupSellNotDecided; owner kickoff OK 2026-12-22; build spec from the planner first; the >18% Act Today trim waits for lane B's RiskOffRepeatsAfterLog commit, `daily_briefing.py` stays lane B's) | 2026-12-22 |
| B4 C1 (EmailRrBelowBarUnflagged; leg 2 G-36 whole-row-missing DEFERRED by the owner 2026-12-23): `stock_analyzer/notify.py`, new `tests/test_b4_email_rr_line.py`, email test fixtures that need a bar-clearing `entry_rr`; the B4 docs commit (`docs/bug-register.md`, `docs/requirements.md` F-305, `docs/live-checks.md`, `docs/shipped-log.md`, `CLAUDE.md` lane line, this table) | lane B, RELEASED at the B4 docs push (C1 `f12c7d41`, 2026-12-23) (B4, owner go 2026-12-23 ~16:40 ET) | 2026-12-23 |
| U2 LeverageLimits Q8 (owner Q1–Q4 as recommended 2026-12-23): `stock_analyzer/constants.py` (`LEVERAGE_REFERENCE_TARGET` retire + GIVEBACK comments only), `cron_runner.py` (debrief caller ~4451 / ~4626 only), `stock_analyzer/scorecard_inputs.py`, `stock_analyzer/period_attribution.py`, `stock_analyzer/period_inputs.py` / `scorecard.py` (docstrings, if needed), `stock_analyzer/debrief_advisor.py` (param name, if needed), `stock_analyzer/coord_freshness.py` (`SURFACE_KEYS["sm"]`), `stock_analyzer/leverage_decision_text.py` (NOT_BUILT), `stock_analyzer/summary_view.py` (Book Safety tone), `stock_analyzer/leverage_giveback.py` (if needed), `app.py` hunks H1-H10 only (imports ~107 / ~318, `_TIPS["Leverage"]` ~1264, Summary Book Safety ~18558-18739, Performance Review ~48206 / ~48420 / ~48958, User Guide ~51546-51606; none in lane A's 5902-6033, 6408-6522, 6987-7002, 8463, 10058-10100, 29261-29263, 34301-34311), new `tests/test_u2_*.py`, tests pinning the changed strings / param, `docs/architecture.md` (two constants rows + module text), `docs/plans/leverage-limits-b*.md` | lane B, RELEASED at the U2 docs push (`6ad2d002`, 2026-12-23) (U2, owner go 2026-12-23 ~19:40 ET) | 2026-12-23 |

## Commit, push and session rules (both lanes)

1. **One commit hook at a time.** The hook runs the full suite on ~¾ of the cores; two at once froze VS Code before (memory `feedback_parallel_pytest_freezes_vscode`). Before `git commit`, check that no other pytest is running; implementers run targeted tests only.
2. `git status` before staging; stage **by explicit path**; never `git add -A`; never stage `.claude/settings.local.json`.
   - **Commit message file (added 2026-12-21, after a near-miss):** both lanes use the shared `.git/COMMIT_MSG.txt` (the owner's auto-approve rule matches it). Git reads the `-F` file only AFTER the pre-commit hook passes, so: write it only right before your own commit and after the other lane's "hook done"; check `head -1` of it before `git commit`; nobody writes it while any hook is running; after the hook, check `git log -1 --format=%s` is the subject you meant.
3. **Pushes:** one lane at a time, outside 07:00–11:45 ET and ~16:00–17:00 ET unless the owner says otherwise, after `git log origin/main..main` shows only finished commits. Lane B changes cron code, so its first push of a cron change also names which lane run will exercise it and the owner checks that log.
4. A commit touching `docs/requirements.md` / `docs/architecture.md` makes pre-push run the full suite on the **working tree**, including the other lane's unfinished files: push it only when the other lane's tree is clean or green.
5. Owner questions come with a recommended answer every time (owner 2026-12-21: "help me … give the recommendations considering all scenarios and risk"), so "as recommended" is always a valid reply.
6. Memory: lane A keeps `project_next_session_plan_2026_11_16.md`; lane B writes `project_lane_b_plan.md`. Neither edits the other's file; both may append to `project_owner_owes.md`.

## Scenarios and what changes

| If | Then |
|---|---|
| Tripwire (i) fires (an S&P 500 close reads Steady or Rising) | Lane B stops after its in-flight commit and moves to B5 (LeverageLimits B). Lane A carries on. The owner's LeverageLimits B Q1 value is needed by then. |
| A new C-severity row | The lane that owns its files stops after its in-flight commit and takes it; Opus second opinion on the C rating first. |
| B2 is not committed when lane A reaches A5 | Lane A does A6 (StaleAfterTrade) or A7 first; A5 waits for the release. |
| A planner answer is late | The lane takes its next ready step; no lane idles waiting for one answer. |
| Usage meter near 100% | Lane B pauses first (lane A is the critical path to the report and the 1b golden-rule work). |
| Live checks pile up | Each lane adds its legs to `docs/live-checks.md`; the owner does one pass a day, not one per commit. |

## Hand-off for the lane B session (paste this)

> You are **lane B** of a two-session split. Read `CLAUDE.md`, then `docs/plans/two-lane-split.md` in full, and obey its file claims and commit rules. Lane A (the other session) owns `app.py`. Start with **B1**: three `planner` passes (TuneupSellNotDecided, StaleAfterTradeShowsDecisions, the entry-timing batch EntryRuleZoneSplit + EntryCheckNoExtension), each from its row in `docs/bug-register.md` (the report pack's P8 / Q10 for the entry-timing pair: `docs/plans/research-report-pack.md`). Give me each pass's questions with a recommended answer. Then plan B2 (batch 3 cron legs) and claim its files in the plan's table before editing. Ask me before every commit and push. Keep your notes in memory file `project_lane_b_plan.md`.

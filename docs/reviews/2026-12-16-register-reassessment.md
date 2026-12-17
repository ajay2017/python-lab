# Bug register reassessment, 2026-12-16 (after ReportDayAhead and PremarketBehindPrevCloseGuard)

**Status:** ORDER AGREED by the owner 2026-12-16 evening ("approve the order, 36 h bounds, go as recommended"). §5 answers: Q1 = A (holdings stamp older than 36 h, or the transactions date 2+ days behind); Q2 LenientTradesAnalytics closed as won't-fix; Q3 ThesisRebuyOldThesis stays open (the lead had given no pick, so the question returns when its batch comes); Q4 SubShareBetaTrimOvershoot raised L → M (rides W1); FomcActualIsMonthlyAvg lowered M → L. **Register tidy DONE** (step 0): 195 rows moved to "Closed 2026-12-16". Ten fixed rows with a named residual stayed in place, tagged `[Sev L · residual]` (the §1 table below did not count them). Correction to §3: DivAddSectorTrendUnstated is NOT an idea. Its caption is a decided build (owner 2026-12-09: disclose, not constrain), so it stays open as an L buy row; only HeadlineCountCapped and ReportActualEpsOut moved to docs/queue.md "Parked or declined". **Open after the tidy: H 3, M 41, L 95 + 10 L residuals.** Asked by the owner 2026-12-16 evening: "what's up next? let's reassess all the open items". HEAD `8c87c647`, main == origin.

**Method** (the owner's 2026-12-05 pipeline, as on 12-13): four read-only Sonnet agents checked every row tagged open in `docs/bug-register.md` sections A–E (158 rows: 7 H, 44 M, 107 L) against HEAD. The verdicts were LIVE / PARTLY / FIXED / DUPLICATE / MOOT / WAITING, each with a structural severity check, effort, files and batch partners. The lead re-checked every FIXED / DUPLICATE / MOOT claim before listing it in §2. For each one, the commit exists with a matching subject, the cited function is present at HEAD, and the row's own text agrees. LIVE verdicts and line numbers are as the agents reported them; re-read the code when a batch is specced (app.py has drifted 130–2,400 lines from the numbers written in the rows).

## 1. Numbers

| | H | M | L | Total |
|---|---|---|---|---|
| Tagged open at HEAD | 7 | 44 | 107 | 158 |
| Close now (lead-verified, §2) | 4 | 1 | 10 | 15 |
| Merge as duplicate | 0 | 1 | 1 leg | 1 + 1 leg |
| Close after one owner glance | 0 | 0 | 2 | 2 |
| **Open after the tidy** | **3** | **42** | **97** | **142** |

**No C row.** All three open H rows are waiting on an owner call or a date (§3). Of the 42 M rows, 21 are buy-side and dormant while the S&P 500 trend hold binds, and 5 wait on a date or data. **About 16 M rows can be built now.**

**Register hygiene:** sections A–E also hold **185 rows that are already fixed or closed** but were never moved down to a "Closed" block. The severity-order header also drifts from the rows: it counts M 43 and L 99, but the rows tag 44 and 107. Eight L rows from B2 (NewsCardDropHidesDetWatch, SummaryFoldedHeadline, NewsStopGapBuildTime, RiskOffSubShare, BetaTrimBoughtTodayWording, SubShareBetaTrimOvershoot, MacroExcludedNamedUncovered, LivenessMissesDelisted) were never added to it. A docs-only tidy chunk fixes this (§4, step 0).

## 2. Close now (lead-verified)

| Row | Sev | Evidence |
|---|---|---|
| LenientCashReaders | H | `6f8830b9`; strict `db.load_account_cash_or_none()` on the four decision readers. Its two named lenient leftovers (Home `_lev`, the cron EOD snapshot) stay as notes |
| AfterHoursAnchorBeforeCashRead | H | `0c0d5f4c`; `fill_session.broker_traded_at_iso` used on the broker save |
| YahooNaN | H | `de4a89ba` (+ `8c87c647`); the EOD withholds a behind name. Named leftovers stay as notes |
| PostEventAuto | H | `0d32f206`, `bb8239ae`; `post_event_verdict.decide`, thresholds from `MACRO_POST_*` constants |
| SignalsChecklistGapLiterals | M | `22d14cc2`; `stop_proximity.checklist_stop_band` (line 53) used at app.py:19808 |
| StressBookBeta | M | DUPLICATE of StressBetaFallbackSilent (same `stress_test.py` fallback at ~316-319) |
| Up2, PillowSt | L | `5e0c8645`; requirements pin streamlit 1.68.0 and pillow 13.0.0. Owner saw no issues on 12-14, and every cron lane has run since |
| EodSavedCopyWriters | L | `02aa9ed8` legs 2–4, `0c9bdf73` leg 5; the row's residuals were closed in its own text |
| AnalysisGateTileJournal | L | R7 C11; `entry_eligibility.analysis_gate_tiles` (line 1102), called at app.py:31425 |
| QuickResearchUnpriced | L | R7 C3; `sector_unpriced.decide(..., lane="analysis")` at app.py:11635 |
| ExitSignalsCachedFail | L | R7 C10; `util.day_cached_or_none` (util.py:46) at both sites |
| ScanMoversEmptyCached f/u | L | R7 C7 + C10 (row text); the only residual is the retired Lock Setup caption |
| MacroGap f/u | L | Row text already reads "CLOSED 2026-12-13 (R7 C11)" but the Status cell still says "Open (follow-ups)" |
| DebriefEnterNow | L | `6c992ffb` causes 1–2, `8357705d` cause 3; the two-type filter siblings stay with ActedRuleSiblings |
| GrowTodayStaleToday | L | Grow Today and redeploy legs fixed (`tone_freshness.session_phrase`). The email sweep found no stale instance: the "+x% today" strings (notify.py:908, :1187) are on the scan email's top-pick card, which is sent during the session, and the "today" strings at :823–856 are on the EOD pullback email, which is sent that evening |
| SameNameNoteWording leg (a) | L | Same defect and fix as RiskOffCoverUnknownWording (`act_sell_cover.py:130-131`); merge it there. Leg (b) stays |

**Close after one owner glance:**
- **ScanSlotEdt** (MOOT, lead-checked): the scan cron is `45 13,14 * * *` UTC (DEVELOPMENT.md:197), and `cron_runner.py` skips any run before 09:30 ET. In EDT the 13:45 UTC slot lands at 09:45 ET and passes, so **the first scan is 09:45 ET all year**. The row rests on the stale comment at `system_health.py:104-110`, which still describes the schedule from before the 08-23 fix. To close it, the owner confirms the Railway cron-scan service shows `45 13,14 * * *`. This removes it from the "before 2027-03-14" due list; its pair MorningEmailShrinkResend stays (the second slot still re-sends). The comment fix is a gate-file edit, so it rides the next reviewed `system_health.py` change.
- **SumPx**: the 12-10 triage found one builder of the breach sentence. It closes after the live check already listed in docs/live-checks.md.

## 3. What is still open, by what it waits on

**H (3)**
- **#34c** (failed-read; a dropped broker connection serving cached holdings reads "no mismatch"). **Ready except for one owner policy call.** The data is in: 47 runs 11-21..12-14, zero failures, the longest healthy holdings-stamp gap is about 26 h, and the transactions date is always exactly one day behind. The lead proposes alarming when the holdings stamp is more than 36 h old or the transactions date is 2 or more days behind. Both values are constants.py decisions.
- **ExitSignalFlicker** (money; the EXIT card may flicker between tiers). Capture has been live since `7563a9d6` (12-11). The read-only measurement script isn't built, and the owner gave the GO on 12-15. Read ~2027-01-12; the planner pre-registers the decision rule first. **Both steps can start now** (a new `scripts/` file, read-only, no file overlap with anything below).
- **SparseInfoNorms** (scoring honesty): waits for the ~2027-02-15 strategic review, paired with SentimentFake50.

**M buildable now (16)**, grouped by the files they touch:

| Group | Rows | Files (* = gate file) | Review |
|---|---|---|---|
| a. app.py failed reads, display | NewsSlotColdAllClear (14 callers of `_fill_news_slot`), SidebarNewsOverwrite (Analysis overwrites `_sidebar_news`; two LLM-context readers also read it), XcUnreadReadsClean (publishes `set()` on an unread cross-check), DivGreenOvernight, TrendHeldGateListsHidden | app.py, `home_currency.py`*, `entry_day_view.py` | Opus (one gate file) + screenshot |
| b. non-app failed reads, display | PerfSectorNaN + SectorRiderNoSector (`perf_advisor.py`, card text on 🎯 performance), GivebackUnreadWindow (`account_row_trust.py`*), StressBetaFallbackSilent (`stress_test.py`; the on-screen note only, owner 12-04) | as named | Opus (one gate file) |
| c. history | SplitPreBuyDatedAfterEx (`split_basis.py`*), TJDate Phase 2 (one-click re-date; its gate of 3+ mismatches in 4 weeks was met 12-10, so the planner goes next; DB write) | `split_basis.py`*, `broker_sync.py`*, `journal_match_view.py`*, app.py | planner + Opus |
| d. decided wording | TrackRecordVerdictLiterals (facts-only chip, decided 12-16), TuneupAdviceLiterals (3 literals in `risk_advisor.py`; new constants = owner values), FomcActualIsMonthlyAvg (proposed M → L) | `trade_review.py`, `risk_advisor.py`*, `macro_calendar.py`*, `constants.py`* | Opus |
| e. owner call first | ThesisRebuyOldThesis (the thesis lane takes the latest BUY thesis from any past holding period), LenientTradesAnalytics (about 25 lenient `load_trades()` sites on analytics pages; the owner said at R7 Q5 that it "may be dropped") | `cron_runner.py`*, app.py | |
| f. infra | LoginThrottle (lockout lives in `st.session_state` only), YfBatchDropsTicker (unmeasured; M until every `yf.download` site is traced) | app.py, `providers/yfinance_provider.py` | |

**M waiting on a date or data (5):** Gdp2027 (the owner checks bea.gov; can be done now; due 2027-01-28), MacroCoverageExpiredOpen (2027-07-31; H from 06-30), YahooCloseLagNoFallback (parked: never patch history), PlaceholderTargetRR (G-32 readout, U3), FallingNameEnterNow (~2027-01-15).

**M buy-side, dormant (21):** unchanged in R9 behind LeverageLimits B (tripwire (i)). The agents confirmed natural pairs: MoversPartial + CandidateDetDepthOnly; CronNoAddCooldown + EmailRrBelowBarUnflagged (cron vs app parity); ScannerGoBadge + InformOnlyLabels + ScannerSubsetFeedsGrow (one Scanner-page pass); SentimentFake50 + SparseInfoNorms. One agent proposes splitting RedeployBuyCheckTidy: only its item (5) was confirmed (a duplicated `_bundle_beta`), and most items are dedupe work (M → L for the tidy part).

**L (97): ride-along groups the agents found** (none was found to be under-rated except the one below):
- premarket email (`headless_alert_engine.py`*, `cron_runner.py`*): DetExitBeforeCloseHeadless, HeldStopsFailedWording, ScoreHistoryBehindPrice (+ BehindCloseRecoveredBreach, owner call)
- B1 residuals: NewsWatchTierUnstated, SignalsStopRuleFolded, WatchCardSellAllAfterTrim, ExitBoxHeaderWatchOnly, TradeReviewWatchCloseCompliant
- risk-off cover and beta card (`act_sell_cover.py`*, `tuneup_cover.py`*, `risk_advisor.py`*): RiskOffCoverUnknownWording (+ SameNameNoteWording a), TuneupBesideConditionalNote, SignalsTrimCardConditionLast, BetaTrimBoughtTodayWording, **SubShareBetaTrimOvershoot (proposed L → M: a capped sub-share beta trim prints "Sell 50% … 1.36 → 1.27", below the 1.3 target, then "trimming further would reach the full target". That is a wrong direction on a sell card; it is reachable only when a held position is under one whole share)**. Rides with group d (same `risk_advisor.py` file)
- app.py Home / Account wording: PullbackTildeSign, MoverDisagreePlural, DataHealthRecoveredRed, CashUnreadCaptions, AccountUnpricedLeverageWording, ManualStopFailMemoConstant, BrokerNonSessionWarnLost. Rides with group a
- Risk Analysis display: ForwardSimKeptStaleVixNoCaption, RiskAnalysisSpyFailHidesVixTrip, ForwardSimUnavailableVixTripped
- Analysis Buy tab: BuyTabStopLabelHeld, AnalysisExplainerHiddenUnderReduce, EarningsZeroDayStrings, AnalysisSellExposureNotHeld, Text (resistance leg)
- macro wording: PpiRetailUnreachable, PreEventRuleAddWording, PostRulesCaptionAfterOpen (+ ReportDayAhead's doubled date on the Playbook header / Brief headline)
- tidy: DeadTwins, SweepLiterals, ScoreRoundResidual, ApproachingEdgeStrict
- **reclassify as ideas, not bugs** (move to docs/queue.md "Parked"): HeadlineCountCapped, DivAddSectorTrendUnstated (decided feature), ReportActualEpsOut (owner: not now)
- ANTDayCountDrift: its "day ANT becomes measurable" symptom lapses once ANT reaches 20 returns (about 12-18 to 12-22); the forming-bar question stays open

## 4. Proposed order (same rule: money now → date-forced → history rows → a failed check reading clean → wording; buy side waits)

0. **Register tidy, docs only, no review** (one cheap commit; `docs/` is not a suite input, so the hook skips pytest): close the 15 rows in §2, merge the duplicates, move the 185 fixed rows out of A–E into their "Closed" blocks, recount the header, add the 8 missing L rows, mark the 3 ideas, and record this review. Also clear the lead's owed docs lines (R7-6, R7-7 and the 12-14 cron leg in docs/live-checks.md).
1. **#34c (H)**, once the owner answers §5 Q1: the planner confirms, then implementer → Opus. It touches the 11:15 broker-sync lane (cron path), so push only when the owner will see that day's broker run.
2. **ExitSignalFlicker (H) measurement**, in parallel with step 1 or 3 (read-only, a new file): the planner pre-registers the decision rule, then implementer builds the script. No review is needed for a read-only script outside the gate set; the planner's rule is the policy part.
3. **Batch M2: failed reads, display** = groups a + b (9 M rows) with the app.py Home / Account wording L rows riding along. Two chunks (C1 non-app files, C2 app.py), one Opus review, a screenshot check.
4. **Batch M3: history** = group c (SplitPreBuyDatedAfterEx + TJDate Phase 2; planner first, DB-write path).
5. **Batch W1: wording** = group d + the risk-off cover / beta-card L rows (including SubShareBetaTrimOvershoot) + macro wording + ReportDayAhead's doubled date. This is most of the old R8.
6. Then the premarket-email L group with the next `headless_alert_engine.py` change, B5 / R10 fill-ins, and R9 when tripwire (i) fires.

## 5. Decisions for the owner

1. **#34c alarm bounds (constants.py):** (A, lead's pick) holdings stamp older than **36 h** OR transactions date **≥ 2 days** behind. 36 h is about 10 h above the longest healthy gap seen (26 h), so it alarms by the second missed daily refresh. (B) 30 h: catches a drop sooner but sits closer to normal jitter. (C) 48 h: fewer false alarms, but a drop goes a full trading day unseen. The transactions leg is the same in all three (always exactly 1 day behind in 47 runs).
2. **LenientTradesAnalytics:** close as won't-fix (analytics pages only; no sell card reads them), or keep as M for a later sweep.
3. **ThesisRebuyOldThesis:** should the thesis lane use only a BUY thesis from the current holding period (after the last full exit), or keep the latest thesis from any period?
4. **SubShareBetaTrimOvershoot:** raise L → M and ride with batch W1?
5. **Approve the order in §4.**

**Owner glances (no build needed):** the Railway cron-scan schedule (closes ScanSlotEdt); Gdp2027 bea.gov dates; the overdue **Gate Suppression Ledger look** (🛑 The Road Not Taken, due ~12-10); the **G-32 shadow readout** (due early December; it may be thin while the trend hold blocks picks); the DQ-C7 Q0 count. The process-trial review is due on or after **Tue 12-22**.

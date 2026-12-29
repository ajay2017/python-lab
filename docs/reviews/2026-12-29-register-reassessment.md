# Bug register reassessment, 2026-12-29 (lane C)

**Status:** OWNER ANSWERED 2026-12-29 ~11:20 ET, plus (~11:40 ET) close EtfPickRrNoPriceData and log EtfRrKnownDefectPin (L, lane B's test file): §9 Q1–Q4 all as recommended (close the 15; apply the verified and rule-driven severity changes, UntimedLeverageSecondFigure = L, the unverified agent calls only after a lead check; lane C specs the 20 unqueued H rows by group, the lane owning the files builds; lane C applies the register edits in one docs-only commit right after lane B's card commit lands). PROPOSED earlier the same day (lane C, lead claude-opus-5-5).

**Method** (as on 12-13 and 12-16): seven read-only Sonnet agents checked every row tagged open in `docs/bug-register.md` sections A–E (**526 rows** at `5b033a04`) against the code at that commit, not the working tree, since lanes A and B have unfinished edits there. Each row got one verdict (LIVE / PARTLY / FIXED / DUPLICATE / MOOT / WAITING / UNSURE), evidence (file:line or commit) and a severity read against the 2026-12-14 standard. **The lead re-checked in code every FIXED, MOOT and DUPLICATE claim and every severity change argued below**; two agent claims were overturned (§3). LIVE / PARTLY / WAITING verdicts are the agents' reads. Per-row table: [2026-12-29-register-reassessment-verdicts.md](2026-12-29-register-reassessment-verdicts.md).

## 1. Numbers

| | Rows |
|---|---|
| Open at `5b033a04` (sections A–E; tags read from any cell of the row) | 526 (H 36, M 66, L 424) |
| Close now, lead-verified (§2) | 15 (11 fixed, 3 moot or owner-accepted, 1 duplicate) |
| Fixed by in-flight lane work; that lane closes it (§3) | 3 (2 closed by lane B's `342ed4d9`; EtfBuyBarSplit waits for lane A's C5) |
| Of the rest at `5b033a04`: LIVE / PARTLY / WAITING / UNSURE | 416 / 29 / 58 / 5 |
| Open at `342ed4d9` (lane B's card commit: 2 closed, 6 logged) | 530 (H 37, M 66, L 427) |
| **Open after this tidy, at `342ed4d9`** (16 closed incl. EtfPickRrNoPriceData; EtfRrKnownDefectPin logged) | **515 (H 42, M 62, L 411)** |

**No C row.** Every agent and the lead looked for one; none fits "wrong trade or lost money now, on a live path, with no visible warning".

**The answer to "what is truly pending":** very little of the register is stale. Only 3% of rows are fixed or moot; 416 are still live in code. The register's real problem is **size**: 42 H rows after the tidy (26 buildable now, 2 just logged by lane B, 13 waiting on a date or owner call, EtfBuyBarSplit closing with lane A's C5), 55 buildable M rows, and ~400 L rows that only ride along. "Done" (no open C or H) is a long way off, and 21 of the 26 buildable H rows sit in no lane's queue (§8).

## 2. Close now (lead-verified)

| Row | Sev | Evidence at `5b033a04` |
|---|---|---|
| Gdp2027 | M | `macro_calendar.py:219` has the 2027-01-28 GDP row; `:118-119` the FOMC 2027-11-17 move. Its own text already said closed 2026-12-19; never moved |
| EntryFailOpen | L | The Watchlist "fails OPEN" banner is gone (the remaining "fails OPEN" hits, app.py:5036 / :5071 viewer auth and :39516 trigger extraction, are unrelated). No residual named |
| AnalysisBetaEnvelopeSilent | L | `app.py:34115` calls `watchlist_offline.beta_envelope_unchecked_note` (`watchlist_offline.py:80`) on the beta-None branch |
| ScanBannerAfter945 | L | Fix shipped R2-A; its named residuals are closed elsewhere in the register: ScanBannerMemoBoundary (won't-fix) and ScanSlotEdt (moot, 2026-12-18) |
| DetExitBeforeCloseHeadless | L | `headless_alert_engine.py:897` words the deterioration trigger with `act_window.act_by_phrase` (`229d80fb`) |
| WatchCardSellAllAfterTrim | L | `stale_withhold._redecide_breach` (`stale_withhold.py:490`) re-decides a touched stop card on current shares or withholds it (`eb12b993`) |
| C2NotrailNonGap | L | `behind_stop_line.py` gates the "within k sessions" promise on `history_covered` (:177, :275; `c09a0677`) |
| MoversTestsRealClock | L | Every `scan_movers_checked(` call in `tests/test_scanner.py` passes a fixed `now_et` |
| OppUnreadReasonOffline | L | `stale_withhold.reduce_view` (:1003) checks UNREAD before the cache (A6 C10b, `166d258c`) |
| WatchlistNoRowRawSize | L | app.py ~36443-36460 (`618788fe`, BuyWindowSplit Part 2 C4c): the card's size is the plan row's `ps` only for a buy view; the raw F-255 count feeds only the cap lines |
| PerfAlphaLiterals | L | `perf_advisor.py:16/211/214/218` use `PERF_ALPHA_BAND_PCT` / `PERF_SECTOR_ALPHA_PCT`; no literal left (`02ebd521`) |
| RiskOffFoldedPointer | L | MOOT: `risk_off_pool.settle_brief` (:85-127) no longer folds a risk-off card into a same-name sale; it keeps every card and appends `act_sell_cover.beside_note`, so the Brief always carries the card and `risk_off_session.posture_pointer` can't read the all-clear the row describes |
| RiskOffVoluntarySaleNoAnchor | L | Owner-accepted (the row: "Accepted by the owner's 'measured from the day the trim began' (2026-12-22) … no fix planned; owner rule"). Keep its note in the closed block so a readout doesn't misread it |
| AllocWriteFailResized | L | Owner-accepted under G2 (a) (row text, 2026-12-29); the email already carries the amber "budget record couldn't be saved" footer |
| ComparisonSectorNoteWording | L | DUPLICATE of SectorWeightDisplayRounding, which already names `comparison.py:472` and the same fix (`concentration_band.pct_text`) |

## 3. Not closed here

**Fixed by work in flight; the owning lane closes it in its own docs commit** (lane C does not touch them):
- **EtfBuyBarSplit** (H): wired by `5b033a04` itself (C2b); lane A's C4 read-out and C5 docs close it.
- **EmailUnsizedReadyOpenNow** (H), **NewlyReadyOverclaim**: fixed in lane B's uncommitted card build; lane B's working-tree register already adds "Closed 2026-12-29 (EmailUnsizedReadyOpenNow, NewlyReadyOverclaim)".

**Agent FIXED claims the lead overturned:**
- **MoversGapCause** stays PARTLY: `182297eb` makes the Grow Today caption *count* the gapped names, but the row asked for a line *naming* them. Owner glance: is a count enough?
- **SectorPreviewRounding** stays open but drops to L (§4).

## 4. Severity changes (owner calls)

**Verified by the lead:**

| Row | Now → proposed | Why |
|---|---|---|
| F255NetNoLag | M → **H · buy** | The row itself leaves the re-tag to the lead. A buy logged after the broker sync raises gross but not the debit, so F-255 net capital reads high and the net-capital buy cap loosens with no warning. Not C: the leverage gate, which binds, is already lag-corrected |
| PlaybookBuildFailSilent | M → **H · failed-read** | The 📋 Pre-Earnings Playbook states a per-holding decision; when its build raises, the section vanishes exactly as on a day with no report coming up: a failed check reading clean on a decision surface |
| SectorPreviewRounding | H → **L** | Since `edfd636a` (2026-12-25) the buy gate reads the raw sector share (`daily_briefing.py:1242-1246`, `concentration_band.raw_sector_pcts`). The row's case (preview "under the cap" while the gate holds) can't happen; left is a raw 34.95–34.99% preview reading "at the cap" while the gate doesn't hold, which is wording. CLAUDE.md's queue still names it under rule 3 |

**Driven by the rows' own conditional tags (tripwire (i) fired 2026-12-24):** JournalFixReinsertRefused L → H, XcheckClearsWordingSplit L → H, ReleasePopoverEarlyReturns L → H, HeldAddBudgetSourceSplit L → H, RunRecordShadowFailureText M → H, CrossSessionTradeBlind L → M, HomeScanSavesSubsetCache L → M, LeverageTripwireReadout L → M. The agents note JournalFixReinsertRefused, XcheckClearsWordingSplit and ReleasePopoverEarlyReturns bite narrowly.

**Agent calls, lead-checked after the owner's answers (2026-12-29):**

| Row | Agent call | Lead verdict | Evidence at `5b033a04` |
|---|---|---|---|
| MacroPageProtectStandingTrim | M → H | **Accept H · money** | `macro_playbook.py:395` still words "Reduce 50% before the release: **sell N shares**" from the current holding, outside 🏠 Act Today |
| EcPlaybookFramePreTrade | H → M | **Reject: stays H, kind money** | The "Add" voice is gone (`macro_playbook.py` ~434-440, PreEventRuleAddWording points to 📈 Analysis). Left: sized PROTECT sells on pre-trade weights behind a banner, which is the standard's H ("misleads a sell decision but visible or hedged"). Build with MacroPageProtectStandingTrim: relaying Act Today's decision fixes both |
| ClusterWeightUncapped | M → L | **Accept**: the group cap (C1–C5d) is live; retitle the row to its one open leg, C6 (🧾 Trade Journal BUY preview has no group-room line; a display after the trade) | CLAUDE.md queue: "ClusterWeightUncapped C6 (🧾 Trade Journal BUY preview) is unbuilt" |
| WithheldScoreAsZeroTriage | M → L | **Accept** | Remaining reads fail closed: `daily_briefing.py:865` and `:1522` compare `_f(…, 0)` to `COMPOSITE_BUY`; `rebalancer.py` reads `Score Available`; `earnings_advisor.py:596` guards; `concentration_recs` / `risk_advisor` carry `score_raw`. Left: `daily_briefing.py:1506` ranks a withheld held name last in a list (display) |
| TuneupSellNotDecided | M → L | **Reject: stays M**; refresh the status | `docs/plans/tuneup-sell.md` Status: C3 complete (C3a-iii `48bcd1e2`). Left: C4 (Regime Fit beta leg, a golden-rule break the owner kept queued as filler) and C5 (dead code, L) |
| EtfPickRrNoPriceData | UNSURE | **Premise false: CLOSED (owner 2026-12-29), new L row EtfRrKnownDefectPin for the test pin** | ETF picks get a `_g32_pick_src` entry with the ETF bundle (`daily_briefing.py:2786`, since `67992f43`, 2026-10-23, before the row was logged); `entry_rr.from_bundle` returns `no_bundle` only for a non-dict, so a real ETF pick never reads "no price data for it" except through the exception fallback (`daily_briefing.py` ~3471). `tests/test_b4_email_rr_line.py:150` pins a hand-built `no_bundle` pick, so it proves nothing about real picks: rename or drop that pin (L, lane B's file) |

**51 rows carry their tag in the first cell, not the status cell** (an earlier draft of this review called them untagged; corrected after the owner's answers). Every one of those tags matches the agents' read except F255NetNoLag (above) and **UntimedLeverageSecondFigure H → L** (owner-approved: the owner's Q2 answer already decided "no second figure" unless an untimed buy flips a leverage hold, so nothing is to build until then).

## 5. Status text that is out of date (triggers already fired)

- **AccountCashUnknownSentenceUnused:** its `waits:` trigger fired. `7f7ab221` removed the only app.py caller (`tests/test_account_leverage_wiring.py:124` asserts it is absent); the helper at `sync_timing.py:506` is used only by `tests/test_fill_time_typed_consumers.py:422-452`. Buildable now (delete helper + tests; gate file, so Opus review).
- **EmailedStampAfterTrade:** "build after chunk 3"; chunk 3 (`27e44003`) is committed. **EtfPickStampDropAfterTrade** says it was checked in the working tree; the same defect is committed at HEAD. Build the two together.
- **BuyWindowSplit:** "waits: Part 2 after LeverageLimits B" is stale; Part 2 C1–C5 are built and the open legs (C4f, WatchlistHeldNoAddRelay, HeldAddAfterCloseNoSession) are their own rows.
- **ExitSignalFlicker:** still lists the validate-only run as open; it ran 2026-12-22 (V NOT MET, recall 4/5). Waits on the 2027-01-12 counted read.
- **IntradayStopDrift:** "waits: trend hold"; the hold lifted 2026-12-24.
- **CheckLivePriceLines:** says the notify.py ~446 site is gone; it is still at `notify.py:447` and `:1006` (agent read).
- **Severity-order header** (register lines 22-46) reads H 37 / M 66 / L 412 at `342ed4d9`; the rows tag H 37 / M 66 / L 427. The tidy adds a generated 2026-12-29 count and H list above the older per-kind lists, which keep their history notes.

## 6. Merge or build-together candidates

- ReduceCalls class (register lines 142-144: RiskOffHoldInProtectiveOverlap, RiskOffHoldThesisPosture, ReduceCallsReaderSweep): one sweep.
- EmailedStampAfterTrade + EtfPickStampDropAfterTrade (one republish fix in app.py).
- UnmeasuredPointerDangles into UnmeasuredCacheDropsWhy (the row says same fix); PseudoWorstRiderSaysEmailed + StaleRowRiderOverstates (one rider, carry the cause); UnsizedBuyGradedAsCall + its sibling at register line 387 (write the card kind into `email_call` after sizing).
- XcheckClearsWordingSplit + ReleasePopoverEarlyReturns + DisputedAddNoReservedLine: one planner pass.
- `behind_stop_line` wording: YoungGapCauseWording, BehindGapStartsSentence, C2CarriedFromWording. LimitedStopNoteWording + FloorHistoryReasonDividend. IndexGapPartialCause + IndexGapCauseEntryPages.
- Golden-rule wording rows (one batch): register lines 154, 167, 185, 213, 483, 494, 497, 501, 503, 510, 514, 515, 517, 541-544, 577, 578, and AwarenessOnlyText (47 app.py lines still contain "Awareness only" at `5b033a04`).
- RedeployBuyCheckTidy: split leg 10 (Signals redeploy check reads Home's `_port_risk_cache` with no epoch check, app.py ~23437) into its own buy row after a lead check.

## 7. UNSURE (5): what settles each

| Row | Settles it |
|---|---|
| EtfPickRrNoPriceData (H) | Its premise looks false at HEAD: ETF picks get a `_g32_pick_src` entry (`daily_briefing.py:2786`, `setdefault` with the ETF bundle; lead-checked). A read-only probe of a real ETF pick's `entry_rr` state (lane C can run it) |
| ConcTrimSkippedUnderDemotedBreach (M) | `daily_briefing._breach_alternate_pass` (~5625-5690) appears to restore the >18% trim; a targeted test (when no hook runs) |
| ResearchAnalysisScoreSplit (L) | A live repro; the row never confirmed a cause |
| LaneVsPageCardSkew (L) | Both surfaces share one builder; a live side-by-side |
| HomeRowScoreMemoHitDrift (L) | Locate the memo-hit republish path; a lead read |

## 8. What is truly pending

**H buildable now (26).** Already in a lane's queue: GroupCapUnnamedHomeHeldBuckets, HeldAddAfterCloseNoSession, SignalChangeBuyLabel (lane A); IndexBarLag (batch 3, lane B); BuyWindowSplit remaining legs (R9). Also queued: lane B's two rows logged 2026-12-29 (HeldDayEmailBuyWords, lane B next; HomeLaneCardBuyLabel, lane A). **In no lane's queue (21)**, grouped by shared files (EcPlaybookFramePreTrade joins the second-voice group):

| Group | Rows | Kind | Files (owning lane) |
|---|---|---|---|
| Buy size after a trade | EmailedStampAfterTrade, EtfPickStampDropAfterTrade, HeldAddBudgetSourceSplit, ReleasePopoverEarlyReturns, Grow0PickLeverageLine | buy | app.py, daily_briefing.py (A) |
| Buy cap basis / history | F255NetNoLag, EodRowFrozenCash, FlowRowUnreadableDropped, JournalFixReinsertRefused, ReservedSizeGroupBand | buy / money | daily_budget.py, account.py, equity_drawdown.py, account_snapshot_repair.py, margin.py (B) |
| Buys the app never offers | WatchlistEtfNoCall, StaplesNoAddPool, G09DriftHoldNoTrim, CatalystDateSources | buy | watchlist_advisor.py, portfolio.py, daily_briefing.py (B); app.py Catalyst (A) |
| Second voice / failed read on a decision page | MacroPageProtectStandingTrim, EcPlaybookFramePreTrade, PlaybookBuildFailSilent, AnalysisGateGridAllClearBesideHold, XcheckClearsWordingSplit, RunRecordShadowFailureText | money / buy / failed-read | macro_playbook.py, entry_eligibility.py, buy_decision.py, app.py (A); cron_runner.py (B) |
| Redeploy tidy | RedeployBuyCheckTidy legs 5, 10 | buy | app.py, risk_advisor.py (A) |

**H waiting (13), correctly parked:** CronBetaUnreadAppReads, G01HoldsBetaLoweringAdds (~01-15), YoungListingPolicy (next IPO buy), ExitSignalFlicker (01-12), EnterNowInProtect (~01-07), CandidateDetDepthOnly + FallingNameEnterNow (~01-15), ScannerSubsetFeedsGrow (parked), SentimentFake50 + SparseInfoNorms (~02-15), PlaceholderTargetRR (G-32 U3), OverrideStarterSize, UntimedFillDoubleCounted (option D read). UntimedLeverageSecondFigure moves to L (§4).

**M buildable:** 55 rows at `5b033a04` read M and LIVE / PARTLY in the appendix; after §4 the M total is 62 (all verdicts). The golden-rule wording rows are listed in §6.

## 9. Owner questions (each with a recommended answer)

1. **Close the 15 rows in §2?** Recommended: **yes**, moved to a "Closed 2026-12-29 (reassessment)" block with the evidence above.
2. **Severity changes in §4?** Recommended: **apply the lead-verified three and the rule-driven eight as written** (the tripwire (i) rule is the owner's own; narrow reach is a reason to order them late within H, not to leave them L); tag the 51 untagged rows as the agents read them, except UntimedLeverageSecondFigure = L; the lead verifies the five unverified agent calls before they are applied.
3. **The 20 H rows in no queue?** Recommended: **lane C writes a build spec per group (read-only, planner where policy is involved), then hands each group to the lane owning its files**, in rank-rule order: buy size after a trade → buy cap basis → buys never offered → second voice / failed read → redeploy tidy.
4. **Who edits the register?** Recommended: **lane C, in one docs-only commit right after lane B's card commit lands** (the register is dirty with lane B's hunks until then), with no other hook running, re-reading the file first; it rides the next A/B push.

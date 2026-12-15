# Bug register reassessment — 2026-12-13 (after R7)

**Status:** ORDER AGREED by the owner 2026-12-13 (B0 → B1 → B2 → B3 as proposed in §3), **then changed the same evening: B3 moves ahead of B2.** The owner's reasons: B3's keyless retry can write a trade twice (wrong holdings and sizes, hard to undo), and B2 edits the Brief code B1 just rewrote, so B1 should see a live trading day first. Running order since then: ~~B0~~ DONE `9ab266f4` → ~~B1~~ DONE (C1–C7, `docs/plans/b1-conditional-exit.md`) → ~~CsgpUncurated~~ DONE `acba4a88` → ~~the Mon 12-14 after-16:00 ET quote probe (AfterHoursQuoteBreach)~~ DONE 2026-12-14 (not a bug) → ~~B3~~ DONE 2026-12-14 (C1 `0e3455d1`, split C1 `7a956a33`, split C2) → **stop and wait for the owner's go** → B2 → B5 fills gaps. The proposal as first written follows (2026-12-13, ~13:00 ET). Asked by the owner 2026-12-13: "finish R7 and then reassess the bug register to analyze and plan next". R7 and R7J are DONE (`b423386e`).

**Method** (owner's 2026-12-05 pipeline): three read-only Sonnet triage agents checked all 150 rows of `docs/bug-register.md` that did not read as closed, against HEAD `b423386e` (verdict LIVE / PARTLY / FIXED / DUPLICATE / MOOT, impact class, effort, files, evidence; full tables in the appendix). The lead re-checked every FIXED / DUPLICATE / MOOT claim in code and git before closing anything (none was taken on the agent's word). LIVE verdicts are the agents'; each is re-checked when its batch is specced.

## 1. Numbers

| | Rows |
|---|---|
| Checked | 150 |
| Close now (lead-verified) | 17: FIXED 13 (151 JournalOffPlanBuy, 152 MomentumNoFundamentalsLabel — `db948ca1`; 232 #21 — `27848d62`; 285 StopCardCriticalLiteral — `0c9bdf73`; 398 CashAsOfUtc — R2-B; 418 Up2 — `5e0c8645`; and seven R7 rows already marked fixed today); DUPLICATE 1 (107 AntReturnCountDrift → 159); MOOT 3 (143 DailyLaneManualSkipOk accepted residual, closed; 196 TrimCashBasisSiblings and 375 #30 were already marked Parked by owner decisions, left as they are) |
| Still open | 133 (LIVE 114, PARTLY 17, LIVE? 2) |

Open rows by impact class:

| Class | Meaning | Rows |
|---|---|---|
| M | can move money or mislead a sell / size decision now | 19 |
| H | writes a wrong history / DB row | 11 |
| D | date-forced | 6 (+ PillowSt verification) |
| F | a failed check reads as clean (display) | 24 |
| B | buy side only — dormant while the S&P 500 trend hold blocks buys | 28 |
| W | wording / tidy | 45 |

**Correction to the lead's earlier advice:** the R2 holiday rows suggested for "before Thu 12-24" (HolidayPremarket, ActBeforeCloseClosed, ScanBannerAfter945, UtcDateSlice tax part, #29 f/u, TJUtc f/u, DebriefWeekendPreview, DockTilePreOpen, FlowDateUtc) were all fixed on 2026-12-05 (R2-A / R2-B). Nothing is date-forced before Christmas.

## 2. Tripwires (owner to confirm; the code can't read them)

- (i) Has any S&P 500 close read Steady or Rising? If yes, LeverageLimits buy leg B moves to the front (R9).
- (ii) Is last EOD account leverage at or above 2.5×? If yes, LeverageLimits sell leg C moves up.
- (iii) Is a second (non-"Other") sector at 35% while another sector is the largest? If yes, R4 option A moves to the front.

## 3. Proposed order (same rule: money now → date-forced → history rows → failed check reads clean → wording; buy side waits)

**B0. CI red (1 row, effort S–M, Opus).** 349 CiRiskWindowStack is the only failing test on the production-stack CI (`tests.yml`). The agent's hypothesis (not run): pandas 2.3.3 `pct_change()` pads a trailing NaN bar into a 0.0 return in `risk.beta_vs_market` while `book_returns` drops it, so a name can be counted with one return too many. It touches the beta measurement (sell-side risk) and a red CI hides any new failure. Fix the class (29 `pct_change(` calls without `fill_method`).

**B1. Sell side, stop breach intraday (4 rows, M; ~1 Opus chunk).** 130 StopIntradayHidesExit (a "Below Stop Intraday — watch the close" item matches "Stop" and is treated as an exit on the movers badge / Log-this-sell), 131 ExitBoxIntradayLabel (the 9:45 email colours it "STOP BREACHED"), 145 RaSectorCapCoverParity (Risk Analysis trim card lacks Home's "already covered by the stop sale" line), 133 AfterHoursQuoteBreach (needs a read-only quote probe first: does the live quote include extended-hours prints?).

**B2. Brief news / watch pass, already decided at the 12-09 owner sitting (R8; ~1 Opus chunk, one `_SYNTH_SCHEMA_VER` bump).** 206 CriticalNewsHidesDetWatch, 207 DetWatchSilencesNews, 205 PremortemNewsHoldWording, 284 NewsWatchStopAdvice, plus 98 BetaTrimNearBookNoop (decided option b) and 263 RiskOffTrimPctVsShares, 367 MacroAff leg 2 (macro card built before the live recovery).

**B3. Journal / DB write integrity (H; ~1–2 Opus chunks, db.py).** 344 SaveTradeKeylessRetry (drops idempotency_key with any optional column), 345 ZeroRowWriterTrue (three writers report success on 0 rows), 222 TrPage f/u (two unpaged reads), 223 RbAsset; then the split pair 178 SplitBrokerAdjusted + 179 SplitRowRedated (one function; Apply could halve cost twice) with 262 SplitBackdatedPostSplitTrade (design: planner-light).

**B4. Date-forced, on their dates.** 322 RegimeReadoutPartial: decide at the ~12-15 entry-regime read (Tue). 252 Gdp2027: owner checks the 2027 BEA GDP dates in a browser before 2027-01-28 (G-07 holds on GDP day). 149 MorningEmailShrinkResend + 307 ScanSlotEdt: one chunk in February, before DST on 2027-03-14. 380 MacroCoverageExpiredOpen: before 2027-07-31.

**B5. Failed checks that read clean (F, 24 rows) and wording (W, 45 rows): the R10 lane, filling gaps between B0–B3.** Two app.py screenshot batches with no gate file, then a gate-file wording pass with one Opus review. Clusters: Risk Analysis / ForwardSim VIX captions (ForwardSimKeptStaleVixNoCaption, RiskAnalysisSpyFailHidesVixTrip, ForwardSimUnavailableVixTripped), the `_sidebar_news` key (SidebarNewsOverwrite, NewsSlotColdAllClear), lenient readers (LenientCashReaders first; LenientTradesAnalytics = R7 C10b only if wanted — owner Q5 said it may be dropped), the Trade Journal form (AlreadyLoggedDraftLost, TjFormSticky).

**B6. Owner calls before any build.** 142 ThesisRebuyOldThesis (a re-buy reuses the old thesis: limit to the open episode?), 231 #25 earnings report-day wording, 180 LadderPeakLedger (needs a DDL), 286 / 294 non-US timezone (latent: only matters if a non-US name is held — park until then?), 218 StaleBook (owner never uses two tabs: keep parked as the broker-fill-record prerequisite).

**Waiting (not proposed now).** R9 buy side, 28 rows, until tripwire (i). Design items for a planner when their turn comes: TJDate Phase 2 (gate met 12-10), 248 YahooNaN, 251 PostEventAuto, 230 U7-Split, ExitSignalFlicker. Scoring honesty 328 SentimentFake50 / 336 SparseInfoNorms at the ~2027-02-15 strategic review (no COMPOSITE_WEIGHTS change before mid-2027).

## 4. Effort

An Opus-reviewed chunk takes about 1–1.5 hours of wall time (build, review, a FIX-FIRST round when it comes, the ~12-minute hook). B0–B3 is about 5–7 chunks, so two to three working sessions; B4 rides on its dates; B5 fills gaps (two screenshot batches plus one reviewed wording pass).

## Appendix — triage tables (agent output, unedited; closures above were lead-verified)

### Triage group 1 (Sonnet, read-only, HEAD b423386e)

# Triage report, group 1 (50 rows), HEAD b423386e, read-only

Key: verdict LIVE / LIVE? / FIXED / PARTLY / DUPLICATE / MOOT. Class M money-moving, D date-forced, H wrong history/DB row, F failed read shows clean/none, B buy-side only, W wording/tidy. Effort S/M/L. "(G)" = file is in `_GATE_FILES` (needs Opus reviewer); "(-)" = not a gate file. Line numbers are at HEAD.

| line | row | verdict | class | effort | files (gate?) | evidence / note |
|---|---|---|---|---|---|---|
| 98 | BetaTrimNearBookNoop | LIVE | M | M | risk_advisor.py (G), rec_events_capture.py (-, row suggests adding), beta_trim_size.py (G) | risk_advisor.py:236 still `contribs.sort(key=-_contrib)` (b*w); loop at ~262 picks first name with beta > book, no rounds-to-zero guard. Option (b) not built. |
| 99 | RiskOffCoverUnknownWording | LIVE | W | M | act_sell_cover.py (G); callers tuneup_cover.py (G), held_trim_owner.py (G) | act_sell_cover.py:119 `risk_off_derisk` -> `shares: None`; cover_note :242 still "its size couldn't be compared". No risk_off flag carried. |
| 100 | TuneupAdviceLiterals | LIVE | W | M | risk_advisor.py (G) (+ constants.py (G) if new named values) | risk_advisor.py:581 "below 50, trim 40-50%"; :729 "ATR x 1.5 (instead of x 2.0)"; :663-672 literal "10% defensive", 0.88/0.85. All as logged. Advice text only. |
| 103 | YoungListingPolicy | LIVE | B | L | trade_entry_checks.py (G), budget_view.py (G), app.py (-) Journal BUY confirm + Analysis; risk_window.py (G) | No BUY-confirm warning anywhere (grep of trade_entry_checks / budget_view / trade_confirm for young/unmeasured: nothing). Needs planner first. Due before the next IPO buy (H1 2027), not a calendar date. |
| 106 | RaStaleEpochWording | LIVE | F | S | watchlist_offline.py (G) + app.py banner text | watchlist_offline.py:78 returns None on an other-epoch synth, so callers use the failure wording; no third wording. |
| 107 | AntReturnCountDrift | DUPLICATE (of 159 defect b) | W | M | risk_window.py (G); price fetch | Same symptom family: book-wide count one bar short after a re-fetch. risk_window.holdings_phrase :418-441 unchanged. Root cause not diagnosable read-only (needs provider probe). |
| 108 | YoungUnrankedSiblings | LIVE | F | M | young_coverage.py (G), daily_briefing.py (G) ~5399, headless_alert_engine.py (G) ~798 | Leg (1): `young_coverage.assess(held_data, port_df)` takes no exclusion; `risk_off_unranked_text(_yc_assess,_yc_armed)` at daily_briefing.py:5401 never receives `full_exit_names`. Legs (2),(3) not individually checked (assumed live; no commit touches them). |
| 114 | StressBetaFallbackSilent | LIVE | F | S | stress_test.py (-) + app.py render (-) | stress_test.py:305-318: `pos_beta` None -> book beta else 1.0, no flag/note in the returned rows. |
| 116 | CashUnreadCaptions | LIVE | B | S | app.py (-), notify.py (-) | app.py:31403 and :34248 and notify.py:1749 still say "missing or too old"; app.py:44939 help still "set your cash balance". |
| 117 | LenientCashReaders | LIVE | F | S | app.py (-) | `db.load_account_cash()` still at app.py:7819, 21867 (beta-trim "levered" disclosure), 22425, 23635 ("No margin debit on file" at :23641), 54177. The two fact-wording sites (21867/23635) unfixed. |
| 118 | LenientTradesAnalytics | LIVE | F | L | app.py (-) ~19 sites | `db.load_trades()` still at app.py:8206, 18072, 35800, 36162, 36198, 39141, 40174, 40841, 42364, 45461, 46427, 52480, 53436, 53534, 55337, 55569, 55926, 56286, 56547 (+ comments). 16 strict `load_trades_or_none` uses exist. R7 C10b not built. |
| 119 | AccountUnpricedLeverageWording | LIVE | W | S | app.py (-) | app.py:44500 "Total Account Value, Cash %, and leverage below are UNDERSTATED". Leverage reads higher, not lower. The warning does add "do not use ... to gauge real leverage". |
| 121 | EmailRrBelowBarUnflagged | LIVE | B | S | notify.py (-) | grow_rr_note imported only by app.py and entry_day_view.py; notify.py:1656 prints `R:R x:1` with no bar note. |
| 126 | SameNameNoteWording | PARTLY | W | M | act_sell_cover.py (G), standing_trim_settle.py (G) | (a) is the same defect as row 99 (act_sell_cover.py:266-268, unchanged): DUPLICATE of 99. (b) still live: standing_trim_settle.py:79-80 / :90 / :170-175 say "one sale, not two: follow the larger one" also when the other card sizes 0 shares. |
| 127 | PullbackTildeSign | LIVE | W | S | app.py (-) | app.py:11412-11413 `~<b>{implied_move:+.0f}%` -> "~-16%". |
| 129 | DataHealthRecoveredRed | LIVE | W | S | app.py (-) sidebar ~4424-4450; do NOT touch api_health.py | api_health.py:177 `rate_limits >= 3` -> red, no recovery test. Sidebar row has no recovered/amber handling. |
| 130 | StopIntradayHidesExit | LIVE | M | M | app.py (-) :11088 badge, ~14274 Log-this-sell; decision_bucket.py (G) :55; risk_off_pool.py (G); broker_qty_check.py (G); sell_card_owner.py (G) | app.py:11088 `"SELL" in _act_action or "Stop" in _act_action` still matches "WATCH THE CLOSE - Below Stop Intraday" (stop_breach_timing.py:396). `is_watch_close` used only by signals_headline and stop_breach_text. decision_bucket EXIT_KINDS still has stop_breach. The movers badge alone is S (non-gate). |
| 131 | ExitBoxIntradayLabel | LIVE | M | S | notify.py (-) ~1053-1111 (+ headless_alert_engine.py (G) if the item needs `breach_timing`) | notify.py has no `breach_timing` reference; tier "STOP BREACHED" colours at :1111. |
| 133 | AfterHoursQuoteBreach | LIVE? | M | M | stop_breach_timing.py (G), live-price merge | Could not settle: quote source is yfinance `fast_info` (intraday_entry.py:72, premarket.py) and Finnhub; whether those return an extended-hours print needs a provider probe. No guard in stop_breach_timing.py :234. |
| 134 | StopBreachTimingResiduals | LIVE | W | S | stop_breach_timing.py (G), signals_headline.py (G), daily_briefing.py (G), tests | (c) daily_briefing.py:3585 and :4593 call `_market_time.now_et()` directly; (d) tests/test_brief_trim_merge.py:34, 42, 215 old trigger text; (a) stop_breach_timing.py:347 vs :396 wording mismatch; (e) :362/:419 "couldn't confirm it" text present. |
| 135 | BuyTabStopLabelHeld | LIVE | W | S | app.py (-) | app.py:31120 `c3.metric("Stop Loss", r['stop'])` unchanged, no held-name label. |
| 136 | DivAddSectorTrendUnstated | LIVE | B | S | app.py (-) ~20437 | Add card renders only `reason` + correlation lines, no F-319 trend caption. |
| 137 | ClearsWhenOneOfTwoHolds | LIVE | B | M | app.py (-) :34103, entry_eligibility.py (G) ~1217 | app.py:34103 renders `_wr['clears_when']` (binding hold only); entry_eligibility.py:1217 `binding.get("clears_when")`. |
| 138 | RecHistoryTrendHoldSilent | LIVE | F | M | recommendations_history.py (-), app.py (-) page at :40061 + 4 sibling pages | recommendations_history.py has no trend/G-37 code; page has no hold line. |
| 139 | TrendHeldGateListsHidden | LIVE | F | M | app.py (-) `_render_grow_today` | app.py:12130-12135 trend-hold path calls the trend/flat/overflow/pacing renderers then `return`s before the held-by-other-gate blocks. |
| 142 | ThesisRebuyOldThesis | LIVE | H | S | cron_runner.py (G) `_run_thesis`; app.py (-) | cron_runner.py:3830-3845 takes latest thesis BUY from all history, no open-episode limit. Owner call outstanding. |
| 143 | DailyLaneManualSkipOk | MOOT | W | - | cron_runner.py (G), cron_fire_day.py (G) | Row itself says accepted residual, not changed; `counts_as_run` (cron_runner.py:5450) is the existing guard. Suggest closing as won't-fix. |
| 144 | ThesisCoverageResidual | LIVE | W | S | cron_runner.py (G), thesis_review_status.py (-) | cron_runner.py:3836 filter only upper-cases; `lane_coverage` strips. Log-only, db normalises on write. |
| 145 | RaSectorCapCoverParity | LIVE | M | S | app.py (-) | `sector_cap_cover.decide` used only at app.py:14123 (Home card); Risk Action Plan card has no cover line. Missing line could show a trim an Act Today stop sale already covers. |
| 149 | MorningEmailShrinkResend | LIVE | D | M | cron_runner.py (G) ~3032 dedup, morning_email.py (G) | morning_email.py:296-318 fingerprint hashes whole newly-Ready set + pick, so a shrinking set changes it. Date: before 2027-03-14 (DST, CLAUDE.md dated gate). |
| 151 | JournalOffPlanBuy | FIXED | W | - | pillar_ceiling.py (G) | commit db948ca1; `pillar_ceiling.off_plan_buy_note` wired at app.py:35519. |
| 152 | MomentumNoFundamentalsLabel | FIXED | W | - | pillar_ceiling.py (G) | commit db948ca1; `pillar_ceiling.trend_cap_note` at app.py:28588, 30220, 34061. |
| 153 | HeadlineCountCapped | LIVE | W | M | cron_runner.py (G) ~1987, db.py (G), DDL by owner | sentiment.py:14 `news_items[:10]`; cron_runner.py:1987 stores `len(headlines)`. Capture idea only. |
| 154 | ScoreHistoryLoaderOffline | LIVE | F | S | db.py (G) | db.py:4981-5007 returns `pd.DataFrame()` on any error. Only caller is scripts/deterioration_flicker_scan.py; no decision reads it. |
| 155 | WatchlistAfterCloseSized | LIVE | B | M | watchlist_advisor.py (G), app.py | Deliberately deferred to BuyWindowSplit 2d (pre-registered `enter_now` population). |
| 156 | OwnHoldDropsTrendClause | LIVE | B | S | tone_freshness.py (G) | tone_freshness.py:351-358: when `own` differs in phase it returns `own` (no trend clause). Fails closed. |
| 159 | ANTDayCountDrift | LIVE | W | M | risk_window.py (G) | holdings_phrase :431 prints `n_returns` as "trading days since first close"; no forming-bar exclusion in risk_window.py (no session_hours / completed-bar logic). |
| 161 | ExitSignalFlicker | PARTLY | W | L | exit_advisor.py (G), db.py (G), new read-only script | Step (1) capture shipped (7563a9d6, `exit_tier_sightings`). Open: step (2) measurement script and step (3) decision rule; no tier change until read. scripts/deterioration_flicker_scan.py is the older day-level scan, not this. |
| 163 | BuyWindowSplit | PARTLY | B | L | daily_budget.py (G), cron_runner.py (G), app.py | Parts 0 and 1 done (d623da52, d1082a75, f68e16f7, 41653c8e, 1b). Part 2 (one window, Grow Today Watchlist lane) open, behind LeverageLimits B. Planner needed. |
| 178 | SplitBrokerAdjusted | LIVE | M | M | split_detector.py (G), app.py rebaseline path | `recorded_through_by_ticker` (:129-155) reads only SPLIT rows; rebaseline writes none. Fails toward withholding, but Apply would halve cost twice. |
| 179 | SplitRowRedated | LIVE | M | M | split_detector.py (G) | Same function; strict `>` on latest SPLIT row date. Same root as 178. |
| 180 | LadderPeakLedger | LIVE | H | M | exit_advisor.py (G), db.py (G), DDL (owner) | No `peak_basis` anywhere in exit_signals write path or docs/sql. |
| 190 | RedeployBuyCheckTidy | LIVE | B | L | app.py, risk_advisor.py (G), portfolio.py (G), daily_briefing.py (G), redeploy_buy_check.py (G), analysis_fit_hold.py (G) | Item (5): daily_briefing.py:1314 `_bundle_beta` still beside redeploy_buy_check.py:141; item (10): app.py:20414 reads `_port_risk_cache` via `_get_or_offline`, no freshness check. 11 sub-items, none checked as done. |
| 196 | TrimCashBasisSiblings | MOOT | M | - | trim_sizing.py etc. | Owner parked 2026-12-09; reopen only when a single name reaches 25% of the book (not checkable read-only). Not a defect to schedule. |
| 197 | CronNoAddCooldown | LIVE | B | M | headless_alert_engine.py (G) | `days_since_last_buy` set only at app.py:6989/7002; absent from headless_alert_engine.py and cron_runner.py. |
| 203 | RiskAttribReduce | LIVE | B | S | decision_bucket.py (G) | decision_bucket.py:44-47 `_REDUCE_ACT_KINDS` still includes "risk". Fails safe (extra ADD suppression). |
| 205 | PremortemNewsHoldWording | LIVE | W | S | daily_briefing.py (G) | daily_briefing.py:3786 directive still "Hold for now, but consider setting a tighter manual stop", no premortem-aware variant. |
| 206 | CriticalNewsHidesDetWatch | LIVE | M | M | daily_briefing.py (G), app.py `_SYNTH_SCHEMA_VER` (currently 63), tests/test_brief_attrib_dedup.py | Decided 2026-12-09 (R8), not built: `_act_sell_tickers` (:4143-4146) still includes critical_news, so the det Watch loop at :4182 skips the name; no `det_*` keys. |
| 207 | DetWatchSilencesNews | LIVE | F | M | daily_briefing.py (G), `_SYNTH_SCHEMA_VER` bump | Decided 2026-12-09 (R8), not built: `_actioned` :4611-4613 (and `_actioned_final` :4948-4956) count any type != "WATCH" as actioned; "NONE" ticker case at :4612 unchanged. Same commit as 206. |
| 209 | PerfSectorNaN | LIVE | F | S | app.py (-) :26767 hover; perf_advisor.py (-) :270-273 | Hover tests `is not None`; `_f(alpha_sec)` turns NaN into 0.0. The 2026-12 sector-fund notes (R7 C10) cover the missing-fund caption only, not the NaN. |

## Counts
Verdicts: LIVE 41, LIVE? 1 (133), PARTLY 3 (126, 161, 163), DUPLICATE 1 (107), FIXED 2 (151, 152), MOOT 2 (143, 196). Total 50.
Class (all rows): M 9, D 1, H 2, F 10, B 11, W 17.

## Cluster suggestions (same root cause / same files)
1. act_sell_cover wording: 99 + 126(a) are one defect; 126(b) sits in standing_trim_settle.py. One gate-file wording commit, one Opus review. Related sibling wording: 145.
2. Stop-breach intraday follow-ups: 130 (movers badge S, Log-this-sell, bucket/pool deferrals), 131 (email box), 133 (verify quote source), 134 (residuals). All from StopBreachNextOpenInSession; 130/131/133 are the money-relevant ones (M).
3. daily_briefing news/Watch dedup (R8, already decided): 206 + 207 + 205 in one `_act_today` / `_review_list` change with one `_SYNTH_SCHEMA_VER` bump and one review.
4. Young-holding unmeasured risk: 103 + 114 (owner reduced to warning + note), 108 (young_coverage disclosure legs), 159 + 107 (count freshness: forming bar and dropped evening bar). 159 and 107 are one fix in risk_window.py.
5. split_detector journal-awareness: 178 + 179 (one function, one gate file).
6. Lenient reads: 117 (two sites worded as a fact; S) first, then 116 (captions), 118 (about 19 sites, L, likely dropped), 154 (loader). Same strict-loader pattern.
7. app.py-only wording, no gate file, one screenshot pass: 127, 129 (sidebar only), 135, 136, 119, 137 (app.py half), 138, 139, 114 (stress note).
8. Buy-side dormant: 121, 155, 156, 163, 190, 197, 203, 103. Wait for the trend hold / BuyWindowSplit Part 2.
9. Thesis lane in cron_runner: 142 (owner call) + 144 (log line) + 143 (accepted).
10. Morning email lane: 149 (dated 2027-03-14) alongside 121 (R:R flag in the same email).


### Triage group 2 (Sonnet, read-only, HEAD b423386e)

# Triage report, group 2 (50 rows), HEAD b423386e

Class: M money/decision now, D date-forced, H wrong history/DB row, F failed read shows clean, B buy-side only, W wording/tidy/docs.
Effort: S one file <~30 lines; M 2-4 files or gate file needing Opus review; L design/planner/many sites.
Gate = member of `_GATE_FILES` (printed from `.claude/hooks/pre_tool_checks.py`). Not gate: app.py, data.py, scanner.py, perf_advisor.py, trade_time.py, impossible_states.py, macro_playbook.py, held_stop_view.py, stop_proximity (check), coord_freshness.py, util.py.

| line | row | verdict | class | effort | files (gate?) | evidence / note |
|---|---|---|---|---|---|---|
| 210 | EnterNowInProtect | PARTLY | B | L | watchlist_advisor.py (gate), entry_eligibility.py (gate), exit_advisor.py (gate), headless_alert_engine.py (gate) | Rule A regime hold is live (`82e7a30c`, per row) so the buy-side hold exists. Still open: step 3 card wording, watchlist_advisor.py:991 still says "The setup you planned for is here" with no planned level checked; step 4 Zone parked; entry-regime reads ~12-15 / 2027-01-07 decide. |
| 211 | TrendVsLeading | LIVE (parked by owner 2026-11-25) | B | M | daily_briefing.py (gate), constants.py (gate) | `_sector_bonus` at daily_briefing.py:1667 still gives the bonus with no trend check. Re-run readout ~2027-01-15; no action before. |
| 213 | SectorBonusLiteral | LIVE | B | S | daily_briefing.py (gate), constants.py (gate), architecture.md row | daily_briefing.py:1675 `return 5 if any(...)`; no `LEADING_SECTOR_RANK_BONUS` in constants.py. No value change; reviewer required. |
| 214 | SectorRiderNoSector | LIVE | F | S | perf_advisor.py (not gate) | perf_advisor.py:177 falls to "Sector Rider" when `alpha_sec` is None; card text at :320-334 still says "primarily sector momentum". |
| 215 | ScanMoversEmptyCached f/u | FIXED | F | - | app.py | `e65758d3` (R7 C10): `_cached_vix_read_ok`/`_cached_vix_read` app.py:4815-4837, `_tr_fetch_prices_ok`/`_tr_fetch_prices` :39163-39185, `_fetch_factor_etf_returns_ok` :5661, `_cached_price_xcheck` :5019, `_ed_fetch_intraday` :15809. Residual (Lock Setup caption) goes with that feature's retirement. |
| 216 | MoversPartial | LIVE | B | M | scanner.py (not gate), app.py Grow funnel; Brief input may pull daily_briefing.py (gate) | scanner.py:253-330 `read_any` flips True on one ticker's frame; no coverage ratio. R9. |
| 217 | CandidateDetDepthOnly | LIVE | B | M | exit_advisor.py, daily_briefing.py, watchlist_advisor.py (all gate) | callers daily_briefing.py:2254, :2610, watchlist_advisor.py:866 still treat None as "no deterioration". R9. |
| 218 | StaleBook | LIVE | H | L | db.py (gate), app.py (~8 save_holdings sites: 7621, 35395, 35649, 38184, 38406, 38676, 39040) | `save_holdings` upsert + sweep still full-replace, no book-version check (db.py:1660-1725). Owner never uses two tabs; Phase 2 prerequisite of broker-fill-record. |
| 219 | TJDup f/u | PARTLY | W | S | trade_confirm.py (gate), data.py (not gate) | (1)-(4),(7) done. Open: (5) weekend-dated entry vs Friday reads "same day" (`trading_sessions_between` Fri->Sat = 0, data.py:194; trade_confirm.py:209,261); (6) calendar helpers still in data.py. R10. |
| 221 | MacroGap f/u | FIXED | F | - | macro_sector_gate.py (gate) | Row is marked CLOSED 2026-12-13 (R7 C11). Seen: `sector_error` param macro_sector_gate.py:50,83; app.py:29559 passes it; `is_not_a_sector` used in portfolio.py:313. |
| 222 | TrPage f/u | PARTLY | H | S | db.py (gate) | Open: `load_unmatured_model_predictions` db.py:5454 unpaged `.execute().data` (292 rows now, truncates silently past 1,000); exit_signals pre-read `.in_()` db.py:4766 unpaged. Latent. |
| 223 | RbAsset | LIVE (latent) | H | S | db.py (gate) | `recalculate_from_trades` (db.py:3069) builds holdings with Ticker/Shares/Avg Cost only; `save_holdings` db.py:1695 normalizes missing to "stock". No consumer of the column. Note `home_currency.holdings_signature` carries Asset Type, so a rebuild can change the memo signature (cache churn only). |
| 227 | GivebackUnreadWindow | LIVE | F | S | account_row_trust.py (gate), app.py | account_row_trust.py:158-174 tests the whole frame, not the giveback window. Opened today. |
| 229 | U7-Called | LIVE | B | M | budget_view.py, notify.py, hold_reasons.py (all gate) | budget_view.py:325 returns None for non-"ok"; `_CALLED_WHY` budget_view.py:401 and `daily_budget.CALLED_REASON` carry no Robinhood reason. Fails toward no size, rare. |
| 230 | U7-Split | LIVE | M | M | effective_capital.py, broker_sync.py (both gate) | effective_capital.py:89 and broker_sync.py:~819 test only `(AFTER, UNKNOWN)`; `sync_timing.UNREADABLE` (3) not included. Forward split can over-tighten / read false "called". |
| 231 | #25 | LIVE (decided 2026-12-09, unbuilt) | M | M | earnings_advisor.py (gate), possibly earnings_date.py (gate) | No "reported this morning" / "reports after today's close" / "time isn't known" strings anywhere in stock_analyzer/. Held-name earnings playbook on report day. R10 pass B. |
| 232 | #21 | FIXED | W | - | hold_reasons.py (gate) | `27848d62`; hold_reasons.py:302-309 `budget_over_line` now says "Logged buys alone are ...". |
| 233 | #34c | PARTLY | F | L | broker_connection.py, system_health.py, cron_runner.py, broker_sync.py (gate) | C1 capture built (`49eb8e75`, broker_connection.py). C2 decision + email alarm for a stale/disabled connection not built; drift check still dates by `captured_at`. Waiting on ~1-2 weeks of status rows plus the DDL (owner). |
| 237 | TJDate | PARTLY | H | L | app.py, broker_sync.py (gate), journal_rebuild.py (gate), db.py (gate) | Detection shipped (`fb7b2219`, `53a1efc1`, `75ed095c`...). Phase 2 one-click re-date/split not built (no code found); gate MET 2026-12-10; planner first (narrow v1 in R6 text). ANT #506 decision by 12-23. |
| 238 | TJDate C4 f/u | PARTLY | W | S | broker_sync.py (gate), trade_time.py (not gate) | Only (3) open: broker_sync.py:363 uses private `trade_time._ET`. (1),(4),(5) fixed `59643b6e`/`02aa9ed8`; (2) closed. R10. |
| 240 | AfterHoursAnchorBeforeCashRead | LIVE | H | M | fill_session.py, account_snapshot_repair.py (gate), app.py | app.py:37141/38627/38994 still `_et_anchor_iso(date)` = 16:00 ET anchor even for a 16:15-20:00 fill. Affects one day's account row. Not batched. |
| 241 | GtcFillOutsideWindow | LIVE | F | M | cron_runner.py:5248/5290/5330, constants.py:2374 (gate), broker_sync.py (gate) | `SNAPTRADE_SYNC_MAX_TXN_LOOKBACK_DAYS` = 90 still the window; a long-resting GTC fill never appears as pending. Position-drift banner is the backstop. |
| 242 | BrokerNonSessionWarnLost | LIVE | W | S | app.py | app.py:37136 `st.warning` still precedes the save/rerun; only an old-shape prefill can reach it. R10. |
| 247 | DQ-C7 | PARTLY | W | S | impossible_states.py (not gate) | Cause fixed (`8369fc10`, N1 C7). `"C7": (FROZEN, 3)` at impossible_states.py:68 not lowered; owner owes the Q0 count. |
| 248 | YahooNaN | LIVE (latent) | H | L | headless_alert_engine.py, bundle_loader.py (gate), cron_runner.py (gate) | compute_eod (headless_alert_engine.py:2428+) has no last-bar-date vs expected-session check before writing `snapshot_rows`. Planner + reviewer. Could also miss a premarket breach. |
| 249 | ActedRuleSiblings | LIVE | W | L | app.py (~9 sites), recommendations_history.py, predictive_analytics.py, investigator.py (check gate each) | `match_recs_to_trades` still called at app.py:17994, 36159, 37677, 37911, 40240, 40877, 53978 and investigator.py:257. Plan C6 "waiting". Analytics disagree between pages. |
| 251 | PostEventAuto | LIVE (queued) | M | L | macro_playbook.py (not gate), app.py, macro_calendar.py (gate) | `_SCENARIO_THRESHOLDS` macro_playbook.py:657 bare literals incl. NFP `implied_base` 165 (stale); no auto-classification. Sets ADD/WATCH/PROTECT, so planner then reviewer. |
| 252 | Gdp2027 | LIVE | D | S | macro_calendar.py (gate) | `_STATIC` rows macro_calendar.py:214-217 (2027-01-28 / 04-29 / 07-29 / 10-28) unverified; first one 2027-01-28 (G-07 holds on GDP day). Owner browser check first. |
| 255 | DebriefEnterNow | FIXED | F | - | debrief_advisor.py, debrief_unprompted.py (gate) | Causes 1-2 `6c992ffb`, cause 3 `8357705d` (debrief_unprompted.py exists; debrief_advisor.py:605 handles enter_now). Residual sibling filters = DUPLICATE of 249 (ActedRuleSiblings, Phase B C6). |
| 259 | StaleLongFrameBundleNote | LIVE (low) | W | S | held_stop_wiring.py, stop_basis_notice.py (gate) | `_note_for(bundle=True)` held_stop_wiring.py:447-453 unconditionally says "6-month history". Not re-traced to the ok-path long-frame fallback itself. |
| 262 | SplitBackdatedPostSplitTrade | LIVE | H | M | db.py (gate), app.py | db.py:3118-3136 sorts by `traded_at` and SPLIT overwrites holdings outright. Design needed (ratio replay or log-time warning). |
| 263 | RiskOffTrimPctVsShares | LIVE | M | S | exit_advisor.py (gate) | exit_advisor.py:722/730 `int(shares*trim_pct/100)` printed beside `trim_pct`. Sibling WeakTrimTargetPct. R8. |
| 264 | MoverDisagreePlural | LIVE | W | S | app.py | app.py:11062 "... below disagree with ..." plural only on noun. |
| 265 | ManualStopFailMemoConstant | LIVE | W | S | app.py:3127, constants.py (gate), held_stop_view.py | `_MS_SPLIT_FAIL_MEMO_S = 5 * 60` still local; sibling `HELD_STOP_UNADJ_NEG_CACHE_SEC` constants.py:1621. Needs constants-doc row; plumbing not policy. |
| 266 | AnalysisExplainerHiddenUnderReduce | LIVE | W | S | app.py | app.py:31168 explainer gated on `ps and not _stop_breached and not _under_reduce`. Display; screenshot check. |
| 284 | NewsWatchStopAdvice | LIVE (decided -> R8) | M | M | daily_briefing.py (gate), 3 test files, `_SYNTH_SCHEMA_VER` | daily_briefing.py:3786 and :4646 still say "consider setting a tighter manual stop". |
| 285 | StopCardCriticalLiteral | FIXED | M | - | daily_briefing.py, stop_proximity.py, constants.py | `0c9bdf73`: daily_briefing.py:4265 `is_critical = _stop_proximity.in_at_risk_band(gap)` using `POSITION_AT_RISK_GAP_PCT` = 3.0 (constants.py:651). No `gap <= 3.0` left. |
| 286 | CacheTzShift | LIVE (latent) | M | S | db.py (gate) | `load_bundle_cache` db.py:2227 `pd.to_datetime(hist.index)`, no exchange-tz restore. Needs non-US holding + provider outage. |
| 289 | LateStarterListwiseSiblings | LIVE (latent) | F | M | monte_carlo.py, stress_test.py (not gate) | monte_carlo.py:90 `pd.DataFrame(series).dropna()`, stress_test.py:474 same shape; no disclosure. Awareness only. |
| 291 | AnalysisHighBetaWarnNeedsPortBeta | LIVE | B | M | app.py:31457, new pure module | `if _sa_tick_beta and _sa_port_beta:` still guards both warnings. Extract the decision. R9. |
| 292 | DivGreenOvernight | LIVE | F | M | app.py:20267-20270, home_currency.py (gate) | green uses `_coord_stamps` freshness, not the memo ET date (Active Vetoes already use `home_currency.summary_green_state`). A session left open overnight can show yesterday's green. R10. |
| 294 | NonUsSessionShift | LIVE (latent) | M | S | held_stop.py (gate), providers/yfinance_provider.py | held_stop.py:94 and yfinance_provider.py:158 `tz_convert(ET)` on a non-US tz-aware index. Held non-US names only. Same class as 286. |
| 295 | LoginThrottle | LIVE | W (security, not money) | M | app.py:3798-3841 | counters in `st.session_state`; new session resets. Auth path. |
| 299 | BetaHoldRescanTail | LIVE | W | S | app.py:12442 | tail "Run Market Scanner for a fresh pass." still shown when `_macro_n` is 0 even if only beta holds emptied the list. |
| 300 | ScannerSubsetFeedsGrow | LIVE (decided -> R9) | B | M | app.py:28491 area, coord_freshness.py, docs/coordination-caches.md | Subset page scan still goes through `_set_scanner_results` with source `app_subset`, which Grow Today reads. Needs a separate session key. |
| 302 | XcUnreadReadsClean | LIVE | F | M | app.py:1696, 5900, 7124-7125, 17216, 19103 | `_xc_bad_prev_tickers` is published as `set()` when the check failed; other readers use `or set()`. R10. |
| 303 | StaleScanReadFailedWording | LIVE | F | S | scan_freshness.py (gate) | scan_freshness.py:83-96 `read_failed` honoured only when there is no usable meta. Picks stay held. |
| 304 | EtrUnreadRebuildCost | LIVE | W | S | app.py, util.py | cost / three "Insufficient data" cards only; not re-traced line by line. |
| 305 | ScanPricedAtBasis | LIVE (low) | W | S | scan_freshness.py:265-272 (gate), app.py | caption reads the session's live scan decision. |
| 307 | ScanSlotEdt | LIVE | D (2027-03-14) | M | scan_freshness.py:41 (gate), app.py (8 "9:45" strings), ~36 in stock_analyzer/ | `_SCAN_SLOT_ET = time(9, 45)` fixed; cron schedule itself lives in Railway (not in repo). Fix before 2027-03-14 with MorningEmailShrinkResend. |

## Counts
Verdict: LIVE 38, PARTLY 7 (210, 219, 222, 233, 237, 238, 247), FIXED 5 (215, 221, 232, 255, 285), DUPLICATE 0 (255's residual duplicates 249).
Class: F 11, W 14, B 8, M 8, H 7, D 2.

## Cluster suggestions
1. R7 failed-read follow-ups (F): 214, 227, 241, 289, 292, 302, 303, 304. Common fix: three-state publish and "couldn't check" wording at the readers; 302 + 292 + 227 + 303 share app.py and R7 C10/C11 context.
2. scan_freshness.py (gate) bundle: 303, 305, 307 (and 299, 300 on the same scan caption/meta). One review.
3. Non-US timezone class: 286 + 294 (one helper for "drop tz without converting"); 289 sits beside them for listwise risk windows.
4. db.py journal/holdings write path (H): 218, 223, 262, 222 (exit_signals pre-read), 237/240 (fill date). All need Opus review; 223 and 262 can share one `recalculate_from_trades` change.
5. U7 capital pair: 229 + 230 (budget_view/effective_capital/broker_sync gate files, one review).
6. Broker fill-date family: 238, 240, 241, 242, 219 (5)(6).
7. R10 wording sweep in app.py only, no gate, no Opus: 242, 264, 266, 299, 265 (265 also touches constants.py, so a gate), 304.
8. Buy-side R9 batch: 211, 213 (same function `_sector_bonus`; do together), 216, 217, 229, 291, 300, 210.
9. Same decision on other pages: 249 plus 255's residual siblings.
10. Hard Rule 1 literals: 213, 251 (`_SCENARIO_THRESHOLDS`), 265.
11. Stop wording, daily_briefing.py: 284 (285 already fixed in the same area).


### Triage group 3 (Sonnet, read-only, HEAD b423386e)

# Triage group 3 (50 rows, HEAD b423386e, 2026-12-13)

Class key: M money/decision, D date-forced, H wrong history/DB row, F failed read shows clean, B buy-side only, W wording/tidy/docs.
Effort: S one file <30 lines; M 2-4 files or a gate file (Opus review); L design/planner/many sites.
"gate" = file is in `_GATE_FILES` (printed from pre_tool_checks at HEAD). app.py is NOT a gate file.
Row line numbers are lines of docs/bug-register.md. Code line numbers are at HEAD (rows have drifted).

CI datapoint: `gh run list` shows the "Regression tests" workflow red on every recent push, HEAD run 49139645482 = `1 failed, 26095 passed`, the one failure being `tests/test_risk_window.py::test_counted_day_equals_first_day_beta_vs_market_is_non_none[True]` (20, True). So row 349 is confirmed live, and the Streamlit 1.68 / Pillow 13 Linux build resolves and passes everything else (relevant to row 419).

| line | row | verdict | class | effort | files (gate?) | evidence / note |
|---|---|---|---|---|---|---|
| 308 | DetExitBeforeCloseHeadless | LIVE | W | S | `headless_alert_engine.py` (gate) | :748 still `"trigger": "Deterioration exit — confirm and reduce before close."`; no `act_window` import there (`act_by_phrase` used only in daily_briefing.py:3585, :4593). Pass B gate batch. |
| 309 | IntradayStopDrift | LIVE | B | M | `cron_runner.py` (gate), `intraday_entry.py` (gate), scan lane writer | cron_runner.py:3622 re-runs `compute_morning_picks` from the cached scan at 11:30; `intraday_entry.py:152-157` takes the stop from that re-derived pick sizing, only ETF gets the open-based tighten (:165-174). Nothing persisted from 09:45. |
| 319 | ForwardSimKeptStaleVixNoCaption | LIVE | F | S | `app.py` ~23266 (not gate); reuse `benchmark_age.note` (gate, read only) | After My Rules passes `_regime_inputs(None)["vix"]` (:23267) but, unlike the posture block (:21112-21115 `benchmark_age.note(_ro_eff["stale"])`), prints no stale-bar note in the overlay branch (:23465-23520). |
| 320 | RiskAnalysisSpyFailHidesVixTrip | LIVE | F | S | `app.py` ~21054 (not gate) | `if _ro_spy_fetched is None: raise ValueError(...)` still sets `_ro_armed False, _ro_state "not_measured"`, so a tripped VIX never arms the posture here while Home arms. |
| 321 | ForwardSimUnavailableVixTripped | LIVE | F | S-M | `app.py` ~23467, `forward_sim.py` ~573 (neither gate) | `risk_off["available"] = shocked_spy is not None`; the `not available` branch (app.py:23467) prints "unavailable ... unknown" even when VIX >= `RISK_OFF_VIX_LEVEL` (the VIX leg alone trips). Grey-gauge colour = owner call; posture-label `safe_html` re-keys a baselined UNSAFE_HTML_DYNAMIC site. |
| 322 | RegimeReadoutPartial | LIVE | D (12-15 read) | S | `enter_now_readout.py` (gate) | :719-720 `regime_of` treats `risk_off_state == "measured"` (one usable leg is enough, exit_advisor.py:535-559) as armed-or-not. Pre-registered: decide at the ~12-15 read, not before; two days away. |
| 327 | EodSavedCopyWriters | FIXED | H (was) | - | `cron_runner.py` (gate), `pullback_book.py`, `notify.py` | Legs 2/3/4: `02aa9ed8` (cron_runner.py `eod_withheld` read at :1533, :1714, :2301, step-1d skip, no PORTFOLIO vol row). Leg 5: `0c9bdf73`, notify.py:830-831 "Measured on n of m holdings; ... had no live closing price." Leg 1 closed per plan; residuals documented in the row. Close it. |
| 328 | SentimentFake50 | LIVE | M | L | `bundle_loader.py` (gate), `scoring.py` (gate), `sentiment.py`; planner + reviewer | bundle_loader.py:383 `analyze_news(_news_kept)` -> :429 `s_score = sentiment_score_0_100(avg_sent)` with no headline-count check; empty list gives 50. `util.sentiment_value_or_none` (util.py:163) names the case but the composite does not use it. Moves composite about +-3 on held and candidate names alike. |
| 333 | PlaceholderTargetRR | LIVE (waiting) | B | L | `targets.py` (gate), `entry_rr.py` (gate), `watchlist_advisor.py` (gate), `realloc_targets.py`, `grow_rr_note.py` (gates) | targets.py:107-119 `base_source="flat"` with `TARGETS_MODEST_UPSIDE_MULT` still wins R:R with no placeholder flag; no `base_placeholder` anywhere. Owner: decide inside G-32 U3 at the shadow readout (readout date "~early Dec" is now due). |
| 334 | FallingNameEnterNow | LIVE (waiting) | B | L | `watchlist_advisor.py` (gate), `entry_eligibility.py` (gate) | `check_trend` (entry_eligibility.py:372) is S&P 500 only; no per-name trend guard. Waits for TrendVsLeading data ~2027-01-15. |
| 336 | SparseInfoNorms | LIVE | M | L | `bundle_loader.py` (gate), `fundamentals.py` (gate); owner policy | bundle_loader.py:247-252 `_sector_for_scoring = bundle["info"]["sector"]` on raw live `.info`, with a comment saying "deliberately ... Don't unify". So it is a known trade-off, not an oversight; a fix is a scoring-policy call. |
| 338 | BetaRepairUnwired | LIVE | W | L | `beta_repair.py` (gate), `risk_advisor.py` (gate), `beta_trim_size.py` (gate) | `expected_beta_after_swap` (:121), `dollars_to_target_add` (:152), `dollars_to_target_swap` (:182) have no production caller; only `dollars_to_target_trim` is used (beta_trim_size.py:22, :65). Missing feature, not a wrong figure; needs planner. |
| 342 | ScannerGoBadge | LIVE | B | M | `app.py` ~28558 (not gate), `signal_reconciliation.py` (not gate) | `reconcile_signals(...)` call passes only composite, earnings_days and earnings_known (C3c leg); no tone / macro / sector cap / news / withheld inputs. `lookup_composite` (:351) returns a withheld bundle's `total`. |
| 343 | CumulativeExposureCap | LIVE | B | L | `constants.py`, budget_room / daily_budget (gate); planner | Folds into LeverageLimits; only `NEW_BUY_LEVERAGE_STOPGAP_X` 3.0 exists. Same cluster as the LeverageLimits tripwires. |
| 344 | SaveTradeKeylessRetry | LIVE | H | M | `db.py` (gate) | db.py:2395-2406 `_optional` list includes `idempotency_key`, `broker_txn_id`; `_to_drop = {c for c in _optional if c in record}` drops ALL, then returns "saved". Latent: needs a prod schema-cache miss. Fix: drop only named columns, never the two keys unless named. |
| 345 | ZeroRowWriterTrue | LIVE | H | S-M | `db.py` (gate) | `update_trade_realized_pnl` (:2418-2433), `update_user_thesis` (:2600-2601), `mark_snaptrade_pending_import_logged` (:7666-7669) all return True without checking `.data`; `backfill_trade_broker_txn_id` (:7761 `bool(res.data)`) is the fixed model. Low (stale-id only). |
| 346 | TaxTriggeredPricelessDrop | LIVE (latent) | W | S | `scorecard.py` (gate) | :479-482 left-out count covers only `term == "Unknown"` and `gain is None`; a priceless SELL lot is dropped silently. `price > 0` CHECK makes it unreachable today. |
| 347 | TrackRecordAlphaAdvice | LIVE | W (borderline M advice) | M | `trade_review.py` (not gate), `constants.py` (gate) | trade_review.py:1346 `af_judged >= 3 and dv_judged >= 2`, `spread >= 15` / `<= -15` bare literals (Hard Rule 1); advice strings at :1355, :1366. Owner call on BUY-only compare. |
| 348 | ReduceCallFirstItemHides | LIVE | W | S | `decision_bucket.py` (gate) | `reduce_call_items` first-wins (:243-251); `risk` is in `_REDUCE_ACT_KINDS` (:45) but `sell_trigger_prefill` leaves `risk` unmapped (:49), so the prefill falls back to composite. Must check all `_reduce_calls` readers (app.py ~13053, ~16788). History text only. |
| 349 | CiRiskWindowStack | LIVE (confirmed on CI at HEAD) | M (risk figures; low prod reach) | M | `risk_window.py` (gate), `risk.py` (gate), 29 `.pct_change(` sites | Diagnosis (hypothesis, not run): on pandas 2.3.3 `Series.pct_change()` defaults to `fill_method='pad'`, so a trailing NaN-Close bar becomes a 0.0 return; `beta_vs_market` (risk.py:368-378) then counts 20 returns for a 20-close name, while `book_returns` drops the NaN bar (19) and leaves it out. pandas 3 no longer pads, which is why the local venv passes. The test's (20, True) case matches exactly. Fix = `pct_change(fill_method=None)` or drop NaN closes first; 29 `pct_change(` calls in stock_analyzer/app/cron_runner have no `fill_method`. Prod reach is small if NaN-Close bars are stripped upstream (bundle_loader notes they are). Process leg: pin the hook venv to the production stack. |
| 355 | NewsWatchTierUnstated | LIVE | W | S | `daily_briefing.py` (gate) | :4625 `need = max(1, NEWS_CRITICAL_MIN_HEADLINES - n_act_qualifying)` and the trigger text (:4648-4651) never says why negatives don't count. Pass B. |
| 356 | AnalysisEntryOnSell | LIVE (decided R10 pass A) | B | S | `app.py` ~29850-29851 (not gate) | `_sc_position` shows `entry_lo`-`entry_hi` for any not-held, non-withheld name; `_sc_is_buy` computed at :29839-29842 but unused here. Siblings: :31044, :31117 ("N/A" fallbacks), ETF branch. |
| 357 | AnalysisSellExposureNotHeld | LIVE | W | S | `app.py` :29417, :30173 + new pure fn in `stock_analyzer/` (not gate); leave `scoring.py:63` alone | `{_sv_rec['rationale']}` / `{rec['rationale']}` rendered unconditionally; Trade Plan says informational only (:30828). Sibling renders :25862, :26025, :33067. |
| 362 | InformOnlyLabels | LIVE (decided R9: reword) | B | M | `app.py` (render sites), `quick_research.py` :87, `scanner.py` :120, `ranking.py` (gate: sector_alternatives), tests/test_pillar_availability.py, docs | Labels "Normal Entry Conditions" (quick_research.py:87), "⬆⬆ Strong Buy" (scanner.py:120) and "✅ Go — All Signals Agree" still present. Multi-site plus tests plus docs. |
| 365 | SumPx | LIVE? (probably already moot) | W | S | `app.py` Summary render; `stop_breach_text.py` | 12-10 triage (UNSURE): the breach sentence now has one producer, `stop_breach_text.breach_why` at build time; Brief and Summary read the same `act_today_view` output (act_today_view.py:93-151 takes `live_prices`). No re-pricing code found. Settle with the live-check at docs/live-checks.md:14; close if prices match. |
| 367 | MacroAff f/u | PARTLY | M | M | `macro_trim_target.py` (gate), `daily_briefing.py` (gate), `breach_recovery.py` (gate) | Leg 1 fixed (`35a9f254`). Leg 2 open: macro card is built before the live recovery, so "Not T: ... sells all of it" and the Affected list can name a name whose breach later recovered (daily_briefing.py:446 documents it; macro_trim_target.py skipped_sentence :194-201). |
| 375 | #30 | MOOT (parked by decision) | W | - | - | Guard shipped `7bbbe112`; owner parked the cause until recurrence (docs/queue.md:256). No action. |
| 376 | GrowTodayStaleToday | PARTLY | W | S-M | `notify.py`, `portfolio.py` (gate) | Grow Today leg fixed: daily_briefing.py:1532 now uses `_bear_when`. Open: emails / Signals sweep; `notify.py:897`, :1174 print "+X% today" for a pick day-change (emailed in-session, so likely fine); row itself says no live instance found. Candidate to close with a one-line sweep note. |
| 377 | IndexBarLag | LIVE | B | M | `yfinance_provider.py` market_indices :398-433 (not gate), `headless_alert_engine.py` `_read_market_context` :945-965 (gate) | `period="2d"`, last two closes used, no bar-date stamp; `tone_read_at = datetime.now(_ET)` (:963) stamps read time, not bar date. A 09:30-09:35 read can carry the prior session's move. Buy tone only. |
| 380 | MacroCoverageExpiredOpen | LIVE (waiting) | D (2027-07-31) | M | `daily_briefing.py` (gate), `reference_shelf.py` | `reference_shelf.expired_macro_series` (:154) is disclosure-only; G-07 never reads it (daily_briefing.py:869). Decide before 2027-07-31 unless #33 makes it moot. Nothing to do now. |
| 392 | AnalysisGateTileJournal | FIXED | F (was) | - | `entry_eligibility.py` (gate) | `b423386e` (R7 C11): `analysis_gate_tiles` adds "Journal" and "Sold today" tiles (entry_eligibility.py ~1158-1170); used at app.py:31307. Close. |
| 393 | QuickResearchUnpriced | FIXED | F (was) | - | `app.py` | R7 C3: app.py:11572 `sector_unpriced.decide(_qr_sector, _synth_unpriced, lane="analysis")` under the sector weight. Close. |
| 394 | HookNearCap | LIVE (process) | W | M | `.claude/hooks/pre_tool_checks.py` (gate), tests only for the trim | `_PYTEST_TIMEOUT_SEC = 1500` (:195, raised 12-11). Row stays open for the slow-test re-measure; test_sizing_ratchet and test_analysis_fit_hold already use `parse_file_cached`; no re-measure done. Needs a quiet-night `--durations` run; not a defect in the app. |
| 395 | HideValuesText | PARTLY | W | L | `app.py`, `text_fmt.py`, plan docs/plans/hide-values-advisor-text.md | Phase A shipped (`1a9ee392`); phase B paused until a fresh owner go; Analysis share-count leak (:29850 "N sh @ $avg") still shows with Hide values on. |
| 396 | ScoreRoundResidual | PARTLY | W | S | `thesis_advisor.py` (not gate) | Only the "Composite moved from X to Y" line remains, now at :993 and :998 (`:.0f` of both; the :998 branch is not a band cross so it is fine). Fix at :993 with `score_text.composite_score_text`. Row's `thesis_advisor.py:831` has drifted. |
| 397 | Text | PARTLY | W | M | `targets.py` (gate) | Only the resistance-below-price leg remains: targets.py:52 `resistances = sorted(local_highs, reverse=True)[:3]` is price-blind; also :57 `nearest_resistance` falls back to `max(local_highs)` even when it is below price. Display; targets.py is a gate file so Opus review. |
| 398 | CashAsOfUtc | FIXED | D (was) | - | `app.py`, `report_labels.py` | R2-B: app.py:44525, :44781 use `_stamp_et_date(_acct['updated_at'])`. Close. |
| 399 | SidebarNewsOverwrite | LIVE | F | S-M | `app.py` :29354, :29367 (Analysis, line :29200); readers :25351 (Portfolio Overview), :10901, :16362 and ~14 `_fill_news_slot` sites | Analysis writes `st.session_state["_sidebar_news"] = _news` from `curate_news_items(results)` of the analysed ticker; Portfolio Overview's `build_news_intelligence` (:25351) and the sidebar slot then read it as held news. Fix: key the Analysis list separately. Row's ~27047/27060 have drifted. |
| 400 | ExitSignalsCachedFail | FIXED | F (was) | - | `app.py`, `util.py` | R7 C10: app.py:36192, :55559 use `_day_cached_or_none(... "_exit_signals_cache" ...)`; message at app.py:3886. Close. |
| 401 | DeadTwins | LIVE | W | M | `portfolio.py`, `held_trim_owner.py`, `trim_sizing.py`, `entry_eligibility.py`, `act_sell_mention.py` (all gate), plus tests | No production callers found for `portfolio.stop_ladder` (:368), `held_trim_owner.brief_sell_names_ticker` (:57), `brief_sell_tickers` (:74), `view_sell_tickers` (:169, only docstring refs in act_sell_mention.py:34), `trim_sizing.earnings_week_trim` (:150), `entry_eligibility.macro_hold` (:170), `act_sell_mention.verified_sells` (:125; named in docstrings). Tests likely import them; deletion touches tests. One Opus review (Pass B). |
| 402 | SweepLiterals | LIVE | W | M | `news_intelligence.py` (gate), `earnings_stop_cover.py` (gate), `constants.py` (gate), docs table | news_intelligence.py:106-107, :119, :163-165, :290-291, :593-594 `0.05`; earnings_stop_cover.py:52-54 `3.0 / 25.0 / 3.1 / 7.0`; `DEFAULT_PORTFOLIO_VALUE` (constants.py:511) still has no reader. New constants need docs table rows (check_constants_documented). |
| 403 | NonUsdSizing | LIVE (parked tier 11) | B | L | sizing path (gate), planner | No currency handling outside broker_sync balance picking. Register tier 11 says stay parked. |
| 404 | StressBookBeta | LIVE | F | S-M | `stress_test.py` :316-319 (not gate), app render | `pos_beta = portfolio_beta if portfolio_beta is not None else 1.0` fallback unflagged; the name can lead `most_exposed`. Needs a "beta unread" marker and caption. |
| 406 | NewsSlotColdAllClear | LIVE | F | S-M | `app.py` `_fill_news_slot` :3662 and ~14 call sites (e.g. :28434, :33085, :34412 ...) | `_fill_news_slot(slot, st.session_state.get("_sidebar_news", []))`; empty or missing prints "No news found for current holdings." (:3666). Fix: pass `.get("_sidebar_news")`, branch on None. Same key as row 399. |
| 409 | ReconcileCaptionCause | LIVE (latent) | W | S | `app.py` ~48625-48627 (not gate) | Reconcile caption always gives the "bought at different prices" explanation; priceless SELL case unreachable today (price > 0 CHECK). Sibling of 346. |
| 410 | AlreadyLoggedDraftLost | LIVE | W | S | `app.py` `_tj_close_already_logged` :2044-2078 | Pops thesis / premortem draft keys (:2069-2072) with a notice that does not mention the discarded draft. Owner wording call. |
| 411 | TjFormSticky | LIVE | W | S | `app.py` :2063-2073 (not in the cleared key list), :35844, :35851 | `_tj_action` / `_tj_ticker` are not in `_keys`; stay after a save or an already-logged close. Owner call. |
| 412 | SignalsChecklistGapLiterals | LIVE | W | S-M | `app.py` :19739-19741 (not gate), `stop_proximity.py` (gate) | `elif gap < 4:` red / `elif gap < 8:` yellow bare literals (Hard Rule 1; also fails POLICY ratchet if extended); at-risk band is `<= POSITION_AT_RISK_GAP_PCT` (3.0). Needs a pure decision in `stop_proximity`, so gate review. R8. |
| 418 | Up2 | FIXED | W (was) | - | `app.py`, `requirements.txt` | `grep use_container_width|applymap app.py` = 0 hits; streamlit==1.68.0, pillow==13.0.0 (`5e0c8645`). Close. |
| 419 | PillowSt | PARTLY | D (12-13 18:00 thesis run, 12-14 08:00 premarket) | S (verification) | requirements.txt (built) | Build `5e0c8645` in; CI at HEAD resolves on Linux/py3.12 and passes all but the row-349 test. Still open: the owner's page-by-page screenshot pass, the Sunday 18:00 thesis and Monday 08:00 premarket cron confirmations (both land in the next 24 h), and the unidentified 44th Dependabot alert. Do not push in the 18:00 lane window. |

## Counts

- Verdict: LIVE 36, LIVE? 1 (365), PARTLY 6 (367, 376, 395, 396, 397, 419), MOOT 1 (375), FIXED 6 (327, 392, 393, 398, 400, 418). Total 50.
- Class over the 44 open rows (FIXED excluded): W 20, B 9, F 6, M 4 (328, 336, 349, 367), D 3 (322, 380, 419), H 2 (344, 345).
- Gate-file involvement among open rows: about 28 touch a `_GATE_FILES` member (needs reviewer); no-gate, app.py-only: 319, 320, 321, 356, 357, 399, 404, 406, 409, 410, 411, 396 (thesis_advisor), 347 (trade_review, plus constants).

## Cluster suggestions

1. **Gate wording pass B (one Opus review):** 308, 355, 401, 397 (resistance leg), plus 367 leg 2 if wanted. All gate files, no size changes.
2. **Risk Analysis / posture regime display (app.py only, one screenshot pass):** 319, 320, 321 (same `_regime_inputs` / `regime_read` read, same tab).
3. **Sidebar news key:** 399 + 406 (`_sidebar_news` overwritten by Analysis; empty-vs-unloaded). One change: separate Analysis key, None branch in `_fill_news_slot`.
4. **Analysis not-held Sell:** 356 + 357 (same TSLA screenshot, same page, R10 pass A).
5. **db.py writers (one Opus review):** 344 + 345 (+ the earlier `backfill_trade_broker_txn_id` pattern).
6. **Priceless-SELL latent pair:** 346 + 409 (scorecard.py + app.py caption; unreachable under the `price > 0` CHECK).
7. **Buy-label honesty:** 342 + 362 (Scanner "Go" badge, same render site app.py ~28558; reword vs wire the entry checks).
8. **Scoring honesty, owner-dated:** 328 + 336 (both `bundle_loader.py` composite inputs; register says after the 12-15 / 01-07 reads).
9. **Pandas-version class:** 349 root cause (`pct_change` default pad on pandas 2.3.3) is a class across 29 sites; fix the class before it moves a beta or correlation, and re-point the hook venv at the production stack.
10. **Leverage / budget:** 343 folds into LeverageLimits (with the 12-03 tripwires); 309 and 377 and 403 are buy-side and wait on the trend hold.
11. **Trade Journal form cleanup:** 410 + 411 (same `_tj_close_already_logged`, owner calls).
12. **Close without code:** 327, 392, 393, 398, 400, 418 (FIXED with commits cited above), 375 (parked), and 365 once the live-check passes.


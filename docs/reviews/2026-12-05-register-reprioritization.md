# Bug register re-prioritization — proposal, 2026-12-05

**Status:** APPROVED by the owner 2026-12-05 (Q1 order, Q2 R3 ahead of LeverageLimits B, Q3 close all 51 cull rows, Q4 close the three done rows after a code check); applied in `a96bc1cb` as "Order agreed 2026-12-05" at the top of `docs/bug-register.md`. The tables below are the snapshot the owner approved.

**How it was made.** Four read-only Sonnet classifiers read every open row of `docs/bug-register.md` at HEAD `312cd2ef` (225 open rows) and tagged each with impact, urgency, whether it can cost money in the next ~4 weeks, the files a fix touches, a cluster and an effort size. The lead checked every money-yes row against the register text (all five match the owner's 12-03 sell-first ruling) and placed every row in a batch below. The classifiers read the register text only, not the code, so "UNSURE" rows get a quick code check before their batch starts.

**Ranking rule (the owner's 12-03 rule, unchanged):** can it lose money now (a hidden, weakened or wrong sell) → forced by a date → wrong rows written to history → a failed check that reads as clean → wording and tidy. While the S&P 500 trend hold binds, no buy surface sizes anything, so buy-side rows wait (tripwire (i) still moves LeverageLimits B to the front on the first Steady / Rising S&P close; tripwire (ii) still moves sell leg C up at 2.5× leverage).

**Impact tags:** SELL = can hide / weaken / mis-size a sell, trim or stop, or mis-state risk you act on · BUY = wrong buy or size (dormant under the trend hold) · HIST = writes a wrong value to a history table · SILENT = a failed read shows as "none" / green · WORD = wording disagrees or overclaims · TIDY = cosmetic / code / tests. **Effort:** S ≈ one small edit, M ≈ one module + tests, L ≈ several files, planner or DDL.

## What changes from the 12-03 order

1. **Sell checks that go quiet (R1) move ahead of the holiday batch (R2).** They can hide a sell today; the holiday rows are wording only and due by Thu 12-24. R1 takes about 2 sessions, so R2 still lands with a week to spare. Both run in parallel where files allow: R1's non-app part alongside R2's app.py lane, then R1's app.py part alongside R2's other lane.
2. **Overnight caches + the cost-only Brief (R3) move ahead of LeverageLimits B.** After a date rollover with no Home visit, pages and the Summary "nothing to act on" read yesterday's caches as current (a sell can be missed); a cost-basis-only correction keeps serving the stale Brief, so P&L-gated trims stay wrong. LeverageLimits B is buy-side and dormant until the trend hold lifts; its tripwire still jumps it to the front. **Owner call (Q2): this reorders a feature you placed on 12-03.**
3. **New sell-card batch (R4).** Fifteen sell-side card rows that were scattered across the 12-03 "page tidy" item or never slotted: one name showing three different sell sizes (ThreeSellAsks), a second sector over the line reading "early heads-up" (SecondSectorEarlyBand), missing Robinhood-shares lines on several trim sizes, Watch items dropped under an attribution card, unpriced holdings under-counted in sector and beta cards.
4. **New held-stops batch (R5).** SplitDetectorTwoPaths: the app and the email use different split detectors and forward_sim ignores splits, so a split can produce a false EXIT tier.
5. **History batch (R6) gains** ExitSignalsDepthOnlyRs (an S&P read-fail day saves a made-up rel_strength 0.0 and can demote a TRIM to WATCH), HoldDup and the TJDate C4 follow-up.
6. **ANTDayCountDrift and SessionCountMismatch leave the holiday batch:** the first needs an investigation (waiting), the second is a cull candidate.
7. **51 cull candidates (section C)** that can't move money or mislead a decision. Closing them is the single biggest saving. **Owner call (Q3).**

## Effort, roughly

- R1–R8 ≈ 96 rows in about 8 batches. One batch = one spec, one Sonnet build, one Opus review, docs; two lanes when files don't overlap → about **8–10 sessions**.
- R10 tidy lanes ≈ 31 rows, the cheap lane (no Opus outside `_GATE_FILES`, a screenshot instead) → about **3–4 sessions**, mostly waiting on screenshots.
- Section W (26) waits on dates or data; section O (13) needs an owner sitting; section X (3) closes after a quick check.
- If section C is culled, the register drops from 225 to about 170 open rows the day you approve, and to the ~40 waiting / owner-call rows after roughly three weeks of daily sessions.

## Questions for the owner

- **Q1.** Approve the order R0 → R1 → R2 → R3 → R4 → R5 → R6 → R7 → R8, with R10 tidy lanes filling gaps and R9 waiting on the trend hold?
- **Q2.** Move R3 (OvernightCaches + CostOnlySig + the Batch 5b rows) ahead of LeverageLimits B (tripwire unchanged)?
- **Q3.** Cull list (section C): close all 51 as won't-fix, or name the ones to keep?
- **Q4.** Close the three section X rows (AlertsGhost and HomeLayout already say CLOSED 12-05; N1-LogTime's repairs are done and prevention is covered by TJDate C2)?

## R0. In flight: BuyWindowSplit 1b "Not buying today" (1)

| Row | Impact | Money 4 wk | Urgency | Effort | Files | What goes wrong |
|---|---|---|---|---|---|---|
| BuyWindowSplit | BUY | N | NOW | L | daily_budget.py+cron_runner.py+app.py | Parent: Part 0 done, Part 1 (1b Not buying today) in build, Part 2 after LeverageLimits B; dormant under trend hold |

## R1. Sell checks that go quiet on a failed read (money now) (9)

| Row | Impact | Money 4 wk | Urgency | Effort | Files | What goes wrong |
|---|---|---|---|---|---|---|
| ChipBrokerOnlyGreen | SILENT | N | NOW | S | home_risk_synthesis.py+app.py | Home risk chip stays green All Clear beside the amber "Robinhood position not protected" header |
| HeldStopBasisJournalUnread | SILENT | N | NOW | S | sell_check_notice.py | Journal unread means weaker prior-close stops, never said in the Act Today header (disclosed in dock and stop warning) |
| NewsPartialUnderFive | SILENT | Y | NOW | M | news_feed.py | 1-4 names with no headlines get no disclosure, so critical-news sell checks silently skip them |
| AccountCashTwoState | SILENT | N | NOW | M | db.py | A failed cash read shows the "set your cash" prompt and reads as cash unknown, same as no row |
| RiskBetaNoneSilent | SILENT | N | NOW | M | risk.py+risk_advisor.py+concentration_recs.py | Short S&P frame gives beta None, silently dropping the beta Tune-up card and HIGH beta alert as if clean |
| WatchlistQuietFailures | SILENT | Y | NOW | M | headless_alert_engine.py+cron_runner.py | Prior-day lookup, rec-log save and premarket velocity failures leave the lane green; velocity alerts can go missing silently |
| TrimSameDayBuyUnread | SELL | Y | NOW | S | app.py+risk_advisor.py | After a failed journal read the Rebalance plan can name a name bought today for a full exit |
| TradesReloadLenient | SILENT | N | NOW | S | app.py | Post-write journal reloads turn a failed read into an empty frame with no failure flag |
| VelocityUnread | SILENT | N | NOW | S | cron_runner.py | A failed exit_signals read means no velocity alerts that morning, logged only; awareness, not a sell |

## R2. Holidays and dates, due before Thu 12-24 (12)

| Row | Impact | Money 4 wk | Urgency | Effort | Files | What goes wrong |
|---|---|---|---|---|---|---|
| MyEdgeSpy6moWindow | WORD | N | DATE:2026-12-24 | S | app.py | Self vs Engine uses a 6-month S&P window, so the earliest buys fall out of the comparison from about Christmas |
| UtcDateSlice | WORD | N | NOW | L | app.py+tax_advisor.py+db.py | Saved UTC stamps print tomorrow's date after 7 PM ET; tax holding-period and wash-sale dates also a day late |
| TJUtc f/u | TIDY | N | NOW | S | decision_journal.py+portfolio_qa.py | Two AI-input/display sites still use UTC trade dates; text only |
| #29 f/u | WORD | N | NOW | S | tax_advisor.py | Lot buy_date uses UTC date, so a buy after 20:00 EDT anchors the drawdown peak a day late |
| ScanBannerAfter945 | WORD | N | NOW | S | scan_freshness.py | Scan-hold banner promises "after 9:45 scan" at 15:00 on a failed-scan day; wording only |
| GrowTodayStaleToday | WORD | N | DATE:2026-12-24 | M | daily_briefing.py+signals/emails | Grow Today and other surfaces say S&P moved today over a prior-session figure on weekends and holidays; sweep of siblings still open |
| DockTilePreOpen | WORD | N | NOW | S | app.py | Pre-open dock tiles show last session move under a footer saying prices live; numbers right.  cosmetic low priority |
| FlowDateUtc | HIST | N | NOW | S | app.py | Deposit or withdrawal logged after 8 PM ET defaults to tomorrow's date, shifting Reports period attribution and Capital Trend a day |
| ActBeforeCloseClosed | WORD | N | DATE:2026-12-24 | S | daily_briefing.py | Weak-large trim says act before close on a closed day; next chance is next session's open |
| DebriefWeekendPreview | WORD | N | DATE:2026-12-24 | S | app.py | Evening Debrief on weekend or holiday shows unlock countdown and closing-review text as if a trading day |
| HolidayPremarket | WORD | N | DATE:2026-12-24 | S | premarket.py+evening_debrief.py | Pre-Market Stance narrates for a closed holiday session and Tomorrow's setup can name a holiday; Christmas 12-25 and 01-01 hit |
| CashAsOfUtc | TIDY | N | NOW | S | app.py | Cash as of date uses UTC so a sync after 8 PM ET reads next day; syncs run 11:15 and 16:15 ET.  unreachable today |

## R3. Overnight / stale caches and the cost-only Brief (money now; moved up from behind LeverageLimits B) (7)

| Row | Impact | Money 4 wk | Urgency | Effort | Files | What goes wrong |
|---|---|---|---|---|---|---|
| ReadoutDefsTidy | HIST | N | WAIT:Batch 5b OvernightCaches | M | app.py+predictive_analytics.py | Pre-open Watchlist writes downgrade ledger rows early and can hide a later same-day downgrade; safe direction, readout only |
| ThesisPartialDropStale | SILENT | N | WAIT:owner call (agent-reported, batch 5) | S | cron_runner.py | A held-over thesis verdict after a failed LLM call shows no age; looks current |
| CostOnlySig | SELL | Y | NOW | M | app.py | A cost-basis-only correction serves the stale Brief, so P&L-gated trims and profit-lock stay wrong until rebuilt |
| OvernightCaches | SELL | Y | NOW | L | app.py+coord_freshness.py | After a date rollover with no Home visit, pages and Summary "nothing to act on" read yesterday's caches as current |
| ToneCacheNoAge | TIDY | N | NOW | S | app.py | Cached market tone has no age; journal thesis draft reads stale tone; awareness only.  no gate reads it |
| NavBadgeLag | TIDY | N | NOW | S | app.py | Sidebar nav badges read caches before Home writes them; one run behind after a trade.  cosmetic |
| RegistryGaps | SILENT | N | NOW | S | coord_freshness.py+app.py | Several caches missing from coord_freshness register read as permanently fresh; one cache written never read |

## R4. Sell cards: right size, one per name, right band (15)

| Row | Impact | Money 4 wk | Urgency | Effort | Files | What goes wrong |
|---|---|---|---|---|---|---|
| BetaTrimTopBelowBook | SELL | N | NOW | S | risk_advisor.py | Beta card can offer selling a below-book-beta name that raises beta, with a negative saving printed; seen only in capped cases |
| BetaTrimFurtherFractional | WORD | N | NOW | S | risk_advisor.py | Fractional holding: "further" line can quote more shares than held (11 sh, 106%); headline sale unaffected |
| ActCountTwoCardsOneSale | WORD | N | NOW | M | act_trim_fold.py+daily_briefing.py | Act Today header counts 4 when only 3 names are sold (SNOW has two trim cards) |
| WeakTrimTargetPct | WORD | N | NOW | S | daily_briefing.py | Weak-holding trim card states a target weight (8.0%) that one whole share does not reach (~9.3%). ⟂UNSURE |
| SecondSectorEarlyBand | SELL | N | NOW | M | concentration_recs.py+sector_trigger_text.py | A second sector already at or above the elevated line reads "early heads-up" on Signals |
| SellSizeJournalSharesSiblings | SELL | N | NOW | L | daily_briefing.py+app.py | "Robinhood showed N" line missing on review trims, sector cap trim, Signals, Rebalancer, Tune-up sizes; matters only if journal drifts from broker |
| SectorTrimUnpriced | SELL | N | NOW | S | risk_advisor.py | Sector Hard Cap card under-counts a sector holding an unpriced name; needs an unpriced holding to bite |
| UnpricedBookBeta | SELL | N | NOW | M | risk.py+beta_fit_gate.py | Book beta reads as measured while an unpriced holding is silently absent from it; needs an unpriced holding |
| RiskAttribReduce | WORD | N | NOW | S | decision_bucket.py | Sector card's attribution ticker counts as under a Reduce call, so adds on it are blocked; fails safe |
| PremortemAttribSilence | SELL | N | NOW | M | daily_briefing.py | Deterioration or news Watch on a name is dropped when its only Act card is an attribution or premortem card |
| EarnCardDroppedUnderCover | WORD | N | NOW | M | act_trim_fold.py+daily_briefing.py | Earnings Trigger and rating-change line vanish with no banner when an Act sell already covers the name; sell still shown |
| ThreeSellAsks | SELL | N | NOW | M | tuneup_cover.py+held_trim_owner.py | One name can show three different-sized sell asks (Act, ceiling, beta), each with "sell first" note; confusing, risks oversell |
| RiskAnalysisBetaNoActLine | WORD | N | NOW | S | app.py+held_trim_owner.py | Risk Analysis shows raw "Sell 50% of X" with no note that today's Act Today sale already covers X |
| BriefSkipSizeBlindTidy | TIDY | N | NOW | S | daily_briefing.py+act_trim_fold.py+tuneup_cover.py | Five reviewer nits: inline exit-kind tuple, double trim count text, zero vs None, wording; no wrong numbers |
| LargestWeakTwice | WORD | N | NOW | S | daily_briefing.py+act_trim_fold.py | Two Brief cards both say largest weak holding; wording only, name one wrongly as largest |

## R5. Held stops and splits (5)

| Row | Impact | Money 4 wk | Urgency | Effort | Files | What goes wrong |
|---|---|---|---|---|---|---|
| SplitDetectorTwoPaths | SELL | N | NOW | L | app.py+headless_alert_engine.py+forward_sim.py | App and email use different split detectors; forward_sim peak and tiers ignore splits, risking a false EXIT tier after a split |
| SlidingStopU6Fresh | SELL | N | NOW | S | held_stop_wiring.py | A stale one-year Yahoo frame can seed or lapse a carried stop; needs a Yahoo glitch, no false sell |
| SlidingStopTidy | TIDY | N | NOW | M | stop_basis_notice.py+held_stop_view.py+held_stop_carry.py+cron_runner.py+app.py | Ten wording and robustness nits on the carried-stop notes; item (2) split during a carry could compare stale stop; gate files |
| MismatchBuyDay | SELL | N | NOW | S | held_stop_wiring.py | Position bought today with journal mismatch gets stop from pre-entry close, can sit above fill price; carry seed guard limits harm |
| LadderPeakJournal | SELL | N | NOW | M | headless_alert_engine.py+exit_advisor.py | Deterioration ladder peak falls back to 63-bar window on unreadable journal; backstop degrades (caveat shown, "measure first"). ⟂UNSURE |

## R6. History rows written wrong (13)

| Row | Impact | Money 4 wk | Urgency | Effort | Files | What goes wrong |
|---|---|---|---|---|---|---|
| ExitSignalsDepthOnlyRs | HIST | N | NOW | M | app.py+cron_runner.py+daily_briefing.py | On an S&P read-fail day exit_signals saves a made-up rel_strength 0.0 and can overwrite the full row; TRIM demotes to WATCH |
| LedgerPricelessSell | HIST | N | WAIT:check whether any journal SELL has a NULL price | S | tax_report.py | A priceless SELL books as $0 proceeds, a full loss, in the tax report.  if no NULL-price SELL exists |
| Batch5aTidy | HIST | N | NOW | M | cron_runner.py+thesis_advisor.py+intelligence_report.py | Weekly thesis lane can review and save a thesis from empty evidence (no guard); other items cosmetic; do (1) first |
| HoldDup | HIST | N | NOW | M | db.py+app.py | Broker-linked trade logged twice still moves holdings; triggers closed, only distinct "already present" result left |
| TJDup f/u | TIDY | N | NOW | M | trade_confirm.py+data.py+app.py | Seven named gaps in duplicate-trade check (snapshot at staging, mislabelled same-day, etc.); mostly edge cases |
| N3 | TIDY | N | NOW | S | daily_pnl.py | A SELL dated between snapshot and today leaves an understated orphan warning; snapshot rows fixed by C7. ⟂UNSURE |
| TJDate | HIST | N | NOW | L | app.py+broker_sync.py | Backdated hand logs can merge fills and misdate trades; in progress, NEXT is U8 |
| TJDate C4 f/u | HIST | N | NOW | S | db.py+broker_sync.py+cron_runner.py | backfill_trade_broker_txn_id returns True on 0 rows, so a pending import could close as logged wrongly |
| ExitSignalsCachedPrice | HIST | N | NOW | L | cron_runner.py+exit_velocity+db (DDL) | Saved-copy price enters exit_signals velocity history and Defense track record; needs provenance column and planner |
| EodSavedCopyWriters | HIST | N | NOW | L | cron_runner.py+rec_events_capture.py+risk_metric_history | EOD can still write saved-copy prices into correlation, rec_events, model_predictions rows; partial-book row unflagged |
| StaleRegimePersisted | HIST | N | NOW | M | app.py | Trades and theses save the oldest cached day's regime or default "flat", polluting decision_context and thesis evidence |
| EtfWeightsVersion | HIST | N | NOW | S | db.py+recommendations_history.py | ETF new_pick rows stamped with stock weights version and no asset_type; harmless today |
| TjCategoryCarry | HIST | N | NOW | S | app.py | Trade Journal "kind of read" answer carries into the next BUY, skewing My Edge situational breakdown |

## R7. Other failed reads that read as "none" (display, no sell hidden) (12)

| Row | Impact | Money 4 wk | Urgency | Effort | Files | What goes wrong |
|---|---|---|---|---|---|---|
| SectorRetsPartial | SILENT | N | NOW | S | app.py | Partial sector-fund download ranks leaders from a subset with no note; first-column fallback could mislabel prices |
| ScanMoversEmptyCached f/u | SILENT | N | NOW | M | app.py | Five fetchers (_cached_vix, factor ETF, price xcheck, intraday, tr prices) still cache an empty failed read |
| MoversPartial | SILENT | N | NOW | S | scanner.py+app.py | Grow Today funnel counts all discovery names screened when Yahoo rate-limited most of them |
| MacroGap f/u | SILENT | N | NOW | M | app.py+macro_calendar.py | Unavailable macro calendar reads "nothing blocked" in Grow Today; redeploy and adds lack macro checks. ⟂UNSURE |
| TrPage f/u | SILENT | N | NOW | M | db.py | Three capped readers pass a short result as success; several unpaged selects grow without bound |
| RecsNone | SILENT | N | NOW | M | app.py (5 sites) | Failed recommendations load reads "no recommendations" on four screens and the Ask tab |
| RiskBudgetYoung | SELL | N | NOW | M | portfolio_intelligence.py+app.py | Intelligence Risk Budget cuts the book listwise to the youngest holding's days, understating volatility with no sample caption |
| AnalysisBetaEnvelopeSilent | SILENT | N | NOW | S | app.py | Analysis beta envelope shows nothing (or wrong-page hint) when portfolio beta is None; buy-side, dormant under trend hold |
| MacroTrimUnread | SILENT | N | NOW | M | daily_briefing.py+app.py+evening_debrief.py | Unreadable macro calendar makes sell-side macro cards and catalyst strips go quiet with no could-not-read line; rare code fault |
| AnalysisGateTileJournal | SILENT | N | NOW | S | app.py | Analysis gate chips have no chip for unread journal or sold today; five chips look like every check ran; hold banner does say why |
| QuickResearchUnpriced | SILENT | N | NOW | S | app.py | Research a Stock reads sector weight with no note when a holding in that sector could not be priced; display only |
| ExitSignalsCachedFail | SILENT | N | NOW | S | app.py | Exit signals cache keeps a failed read for the session; behaviour captions only |

## R8. Risk / regime wording and young-holding display (11)

| Row | Impact | Money 4 wk | Urgency | Effort | Files | What goes wrong |
|---|---|---|---|---|---|---|
| RiskOffCoverUnknownWording | WORD | N | NOW | M | act_sell_cover.py | Kept cards say the risk-off sale size "couldn't be compared" when it is known and deliberately uncounted |
| RaStaleEpochWording | WORD | N | NOW | S | watchlist_offline.py | After a new trade, Risk Analysis says the risk computation "failed" when nothing failed |
| YoungUnrankedSiblings | WORD | N | NOW | M | young_coverage.py+daily_briefing.py+headless_alert_engine.py | De-risk "not ranked" caption double-mentions a full exit, sits above a green all-clear, or lists noisily |
| AccountUnpricedLeverageWording | WORD | N | NOW | S | app.py | Unpriced-holding banner says leverage is understated; it is actually overstated |
| RaSectorCapCoverParity | WORD | N | NOW | S | app.py | Risk Analysis sector Hard Cap card lacks the cover line Home shows for the same decision |
| LateStarterListwiseSiblings | TIDY | N | NOW | M | monte_carlo.py+stress_test.py | Outcome Range and stress windows truncate to a late-listed holding's span; latent, awareness only |
| KeptStaleCountedUnrun | WORD | N | NOW | S | sell_check_notice.py+app.py | Residual after fix: Summary and Risk Analysis posture captions on a calm book could use regime-only wording. ⟂FIXED? |
| ForwardSimKeptStaleVixNoCaption | WORD | N | NOW | S | forward_sim.py+app.py | After My Rules overlay arms on a stale VIX with no word the bar is old; display, minor |
| RiskAnalysisSpyFailHidesVixTrip | WORD | N | NOW | S | app.py | Risk Analysis reads posture "not evaluated" on failed S&P read plus tripped VIX while Home arms; fails toward caution |
| ForwardSimUnavailableVixTripped | WORD | N | NOW | S | forward_sim.py+app.py | Overlay says "unknown" when VIX actually tripped but no S&P frame loaded; overcautious, plus grey gauge and unescaped label nits |
| RegimeDisplayTidy | TIDY | N | NOW | S | app.py+regime_read.py | Only item (4) remains: no hysteresis, so VIX near 25 can add and remove de-risk card per cache window; watch only. ⟂UNSURE |

## R9. Buy side, dormant while the S&P trend hold binds (tripwire (i) jumps LeverageLimits B to the front) (16)

| Row | Impact | Money 4 wk | Urgency | Effort | Files | What goes wrong |
|---|---|---|---|---|---|---|
| EmailRrBelowBarUnflagged | BUY | N | WAIT:trend hold lifts (dormant while it binds) | S | notify.py | Pick emails print R:R with no below-2:1 flag; fold was planned into 1c, check if it shipped. ⟂UNSURE |
| WatchlistAfterCloseSized | BUY | N | WAIT:BuyWindowSplit 2d and the ~12-15 read | M | budget_view.py | Watchlist and Analysis still size an Enter Now after the close while Grow Today is held (dormant under trend hold) |
| RedeployBuyCheckTidy | BUY | N | NOW | L | app.py+risk_advisor.py+portfolio.py | 11 small follow-ups; Signals redeploy check can read a pre-trade book beta; buy-side, dormant under trend hold ⟂UNSURE |
| CronNoAddCooldown | BUY | N | NOW | S | headless_alert_engine.py | 09:45/11:30 pick emails can add on a name just bought; G-24 never fires in cron. Dormant under trend hold |
| SectorBonusLiteral | TIDY | N | NOW | S | daily_briefing.py+constants.py | Leading-sector rank bonus 5 is a bare literal (Hard Rule 1); no value change, gate file |
| U7-Split | BUY | N | NOW | S | effective_capital.py+broker_sync.py | Split row with unreadable time not excluded: forward split over-tightens, can read false "called"; dormant buy side |
| BetaHoldRescanTail | WORD | N | NOW | S | app.py | Grow Today empty-state says "run Market Scanner" when only a beta hold emptied the list; rescan cannot clear it |
| ScanPricedAtBasis | WORD | N | NOW | S | daily_briefing.py+app.py | "Sizes priced at the scan" caption names the live scan, not the one that sized the locked Brief; display only |
| IntradayStopDrift | BUY | N | NOW | M | cron_runner.py+intraday_entry.py | 11:30 stock-pick stop recomputed with new ATR can sit below the 09:45 stop; buy-side, dormant under trend hold. ⟂UNSURE |
| SentimentFake50 | BUY | N | WAIT:entry-regime reads ~12-15 / 2027-01-07 | M | bundle_loader.py+util.py | No headlines yield a made-up 50 sentiment score, moving composite about 3 points and stored in score_history |
| SparseInfoNorms | BUY | N | NOW | M | bundle_loader.py+fundamentals.py | Sparse .info day scores cached fundamentals on default norms, moving composite several points yet reading available |
| ScannerGoBadge | BUY | N | NOW | M | app.py+signal_reconciliation.py | Scanner "Go — All Signals Agree" ignores tone, macro, sector cap, news and withheld verdicts; badge only, sized buys held |
| CumulativeExposureCap | BUY | N | WAIT:LeverageLimits planner pass | L | sizing / budget room (constants.py) | Nothing caps running total of new buys or gross exposure; only the 3.0x stopgap; dormant while trend hold binds |
| IndexBarLag | BUY | N | NOW | M | market data provider+tone_freshness.py | Just after 09:30 the S&P read can carry last session's move as today's tone; tone hold input only, buys dormant |
| SweepLiterals | TIDY | N | NOW | M | news_intelligence.py+earnings_stop_cover.py+constants.py | Bare sentiment cut-offs and earnings-move literals near decision paths (Hard Rule 1); DEFAULT_PORTFOLIO_VALUE unread. Values unchanged |
| NonUsdSizing | BUY | N | NOW | M | scan/sizing path | Non-USD listing (000660.KS) gets dollar stops and zones; size 0 but takes a Grow Today slot; buys dormant |

## R10. Wording and tidy lanes (cheap lane: no Opus outside _GATE_FILES, screenshot instead) (31)

- **Commit-hook flakes (tests only; do first, cheap):** TradeTimeAbsoluteFlake (TIDY, S); HookNearCap (TIDY, M)
- **Analysis page:** AnalysisSellExposureNotHeld (WORD, M)
- **Brief cards wording:** EWSiblings (WORD, L); BriefBreachRestoreTidy (TIDY, S); NewsWatchTierUnstated (WORD, S); SumPx (WORD, M); MacroAff f/u (WORD, S); ScoreRoundResidual (WORD, M)
- **Budget wording:** U7-Called (WORD, M); #21 (WORD, S)
- **Code tidy:** DeadTwins (TIDY, M)
- **DB tidy:** N1-Readers (WORD, S)
- **Debrief text:** DebRecs f/u (WORD, S); DebriefEnterNow (WORD, M)
- **Earnings wording:** StandingInWindowCaption (WORD, S)
- **Macro calendar edges:** FedLookbackConsts (TIDY, S); SpyWindow20d (WORD, S); RegimeCacheSameDay (WORD, S)
- **Nav badges:** Bal f/u (WORD, S)
- **Performance / diagnostics:** PerfSectorNaN (WORD, S); SectorRiderNoSector (WORD, S)
- **Watchlist:** WatchlistUnreadTrendBannerGap (WORD, S); WatchlistOfflineTidy (TIDY, S)
- **cron-sell-checks:** ProtectiveEmailTidy (TIDY, M); SellCheckC4Tidy (TIDY, S)
- **login-throttle:** LoginThrottle (TIDY, M)
- **resistance-levels:** Text (WORD, M)
- **risk-banner-literals:** RiskLit (TIDY, S)
- **scoring:** OvertradeMonths (WORD, S)
- **session-cache:** SidebarNewsOverwrite (WORD, S)

## W. Waiting on a date, data or a parked feature (can't be sped up) (26)

| Row | Impact | Money 4 wk | Urgency | Effort | Files | What goes wrong |
|---|---|---|---|---|---|---|
| YoungListingPolicy | BUY | N | WAIT:planner design, before the next IPO buy (H1 2027) | L | app.py+risk_window.py | No warning when a journal buy would push a young listing past 10% and blank portfolio risk; reduced to warning plus stress note |
| AntReturnCountDrift | SELL | N | WAIT:observe the count after the 12-04 close, then probe provider history | M | risk_window.py | Whole-book return counts fell one bar after a redeploy; one figure, two freshnesses; ANT stays unmeasured longer. ⟂UNSURE |
| StressBetaFallbackSilent | SELL | N | WAIT:YoungListingPolicy (2b) planner | S | stress_test.py | Stress test shocks a beta-less young holding (ANT) at 1.0 with no note, understating its loss |
| MorningEmailShrinkResend | TIDY | N | DATE:2027-03-14 | M | cron_runner.py+morning_email.py | From the DST change the 10:45 slot re-sends the whole morning email when a name drops out; harmless but noisy |
| HeadlineCountCapped | HIST | N | WAIT:owner idea, needs DDL by hand | L | sentiment.py+cron_runner.py+db.py | Stored headline_count is capped at 10 so news-attention spikes are invisible; capture-only idea.  nothing reads it |
| ScoreHistoryLoaderOffline | SILENT | N | WAIT:first reader of the loader | S | db.py | load_score_history returns empty on error, so "couldn't read" looks like "no rows"; nothing reads it today |
| OwnHoldDropsTrendClause | WORD | N | WAIT:BuyWindowSplit 2d (C3 may have fixed) | S | tone_freshness.py | Signals' own after-close hold drops the trend clause so the return date can over-promise; still fails closed. ⟂UNSURE |
| ANTDayCountDrift | WORD | N | WAIT:investigate evening download bar dates | M | risk_window.py | Young-holding day count differs by screen and time (forming bar counted in session, dropped in evening); shifts the measurable date |
| LadderPeakLedger | HIST | N | WAIT:DDL and owner call | L | exit_signals table | exit_signals has no peak-basis column, so a saved row cannot say its peak came from the 63-bar fallback.  record-keeping only |
| EnterNowInProtect | BUY | N | WAIT:entry-regime reads ~2026-12-15 / 2027-01-07 | M | entry_regime.py+watchlist_advisor.py | Rule A live 11-30 holds entries; Watchlist card wording "setup you planned for" still overclaims, step 3/4 wait on reads. ⟂FIXED? |
| TrendVsLeading | BUY | N | WAIT:readout re-run ~2027-01-15 | S | daily_briefing.py | Parked: Falling sector can still get +5 leading rank bonus; readout found 0 such picks |
| StaleBook | HIST | N | WAIT:broker fill record Phase 2 (second writer) | L | db.py+app.py (7 sites) | Stale second tab can delete holdings; owner never uses two tabs, becomes real with a cron writer |
| RbAsset | HIST | N | WAIT:a consumer reads holdings Asset Type | S | db.py | Rebuilds re-save ETFs as stocks in DB, but nothing reads that column; latent only |
| #34c | SILENT | N | WAIT:C2 decision after 1-2 weeks of connection rows | L | broker_sync.py+cron_runner.py | Dropped broker connection serving cached holdings could read "no mismatch"; capture built, alarm not |
| YahooNaN | HIST | N | WAIT:recurrence (latent, never seen harmful) | L | headless_alert_engine.py+bundle_loader.py | A NaN-close bar makes EOD write prior-session closes as today's and premarket can miss a breach |
| ActedRuleSiblings | WORD | N | WAIT:Phase B (C6 of acted-rule plan) | L | app.py+recommendations_history.py+predictive_analytics.py | Several pages count "acted" by the old rule and disagree with weekly and monthly reports |
| PostEventAuto | TIDY | N | WAIT:owner (queued, not a priority) | L | macro_playbook.py+app.py | Post-Event Results asks owner to pick outcome even when print is in; NFP baseline stale, bare thresholds |
| Gdp2027 | WORD | N | WAIT:owner checks BEA 2027 schedule (first date 2027-01-28) | S | macro_calendar.py | Unverified 2027 GDP dates; a wrong one moves the G-07 hold by a day |
| CacheTzShift | SELL | N | NOW | M | db.py | Non-US holding from bundle cache lands one session early in risk and correlation series; only on provider-outage day, latent |
| NonUsSessionShift | SELL | N | NOW | S | held_stop.py+yfinance_provider.py | Non-US held name's stop session alignment and bar count off by a day; latent, needs a non-US holding |
| RegimeReadoutPartial | TIDY | N | WAIT:~12-15 enter-now readout | S | enter_now_readout.py | Readout counts one usable regime leg as measured; decide at the ~12-15 EnterNowInProtect read, never before |
| BetaRepairUnwired | TIDY | N | WAIT:owner-call | M | risk_advisor.py+beta_repair.py | Swap and add beta levers exist but unwired; beta card quotes only trim-to-cash; feature gap, not wrong |
| #30 | SILENT | N | WAIT:recurrence | S | market_data provider (yf.download indices) | Yahoo index download returned empty once on 10-31; page guarded, cause parked.  parked until it recurs. ⟂UNSURE |
| MacroCoverageExpiredOpen | SILENT | N | DATE:2027-07-31 | M | daily_briefing.py+reference_shelf.py | When hand-typed macro dates run out, G-07 and G-28 read nothing due silently; decide before 2027-07-31 |
| HideValuesText | WORD | N | WAIT:owner-go-phase-B | L | app.py+text_fmt.py+advisor text | Hide values promises all dollar amounts but advisor sentences still print money; phase B paused until fresh owner ask |
| StressBookBeta | SELL | N | WAIT:2b-YoungListingPolicy-planner | M | stress_test.py | Stress test gives a no-beta holding the book beta and can list it as most exposed; mis-states stress risk for young listings |

## O. Needs an owner call before any build (13)

| Row | Impact | Money 4 wk | Urgency | Effort | Files | What goes wrong |
|---|---|---|---|---|---|---|
| ExitSignalFlicker | SELL | N | WAIT:owner call before any build | L | exit_advisor.py | Many EXIT calls last one day; unknown whether same-day acting helps. Measurement first, no fix yet |
| TrimCashBasisSiblings | SELL | N | WAIT:owner (later, own design) | L | trim_sizing.py+risk_advisor.py+earnings_advisor.py | Single-name trims assume proceeds are reinvested; name lands above target (about 1.09-1.18x undersized) |
| #25 | WORD | N | WAIT:owner wording call | S | catalyst playbook | Playbook on a report day reads pre-report for before-open reporters |
| Fund | BUY | N | WAIT:owner policy call | S | fundamentals.py | A live fundamentals set overwrites a fresher, fuller cache row; dormant buy side |
| NewsWatchStopAdvice | WORD | N | NOW | M | daily_briefing.py | Critical-news card says "set a tighter stop" even when stop is already at the price (ANT); advice that would fire at once |
| RiskNoPriceShare | SELL | N | WAIT:owner-call | M | portfolio.py+risk_window.py | A holding that cannot be priced is not counted toward the unmeasured-risk cap, so risk can read measured wrongly |
| ScannerSubsetFeedsGrow | BUY | N | WAIT:owner-call | M | app.py | A sector-subset scan replaces the full scan feeding Grow Today picks; buy-side, dormant while trend hold binds |
| PlaceholderTargetRR | BUY | N | WAIT:owner-call | M | targets.py+watchlist_advisor.py | Flat +10% placeholder target can pass the 2:1 R:R gate for Enter Now; buy-side, dormant under trend hold |
| AnalysisEntryOnSell | WORD | N | NOW | S | app.py | Analysis scorecard shows an entry price range on a not-held Sell name the page says is not an entry |
| InformOnlyLabels | BUY | N | WAIT:owner-planner-call | L | quick_research.py+scanner.py+signal_reconciliation.py | Research and Scanner show Normal Entry / Strong Buy / Go labels with no buy gates; buy trend hold binds, so dormant |
| Zone | BUY | N | WAIT:owner-policy-call | M | entry_zone_text / entry_eligibility.py | Price below entry zone can still be ENTER_NOW or ENTRY_HELD because near_zone is true at or below entry_hi; buy side dormant under trend hold |
| Up2 | TIDY | N | WAIT:PillowSt-upgrade | S | app.py | Streamlit use_container_width removal and pandas Styler.applymap break on upgrade; fix together with PillowSt |
| PillowSt | TIDY | N | WAIT:owner-schedules-Streamlit-upgrade | L | requirements.txt+app.py | 43 Dependabot Pillow alerts, not reachable today; need Streamlit upgrade to 1.66.1+ then screenshot pass; do not merge auto PR |

## C. Cull candidates: close as won't-fix if you agree (51)

| Row | Impact | Money 4 wk | Urgency | Effort | Files | What goes wrong |
|---|---|---|---|---|---|---|
| BetaTrimSubShareEmpty | TIDY | N | NOW | S | risk_advisor.py | One-share or unpriced top name gives an empty beta card (sell 50%, beta unchanged, saving $0).  narrow edge, mis-sizes nothing |
| MirrorCashFreshness | WORD | N | NOW | S | app.py | Benchmark Mirror adds live holdings value to stored cash with no age stated.  analytics page, no decision reads it |
| ConcNaNPortfolioValue | TIDY | N | NOW | S | risk_advisor.py+concentration_recs.py | NaN portfolio value passes the guard and could print "$nan" in size-limit cards.  no live path produces NaN |
| PastUncheckedPartialWording | WORD | N | NOW | S | earnings_date.py+buy_check_state.py | Partial earnings cross-check text overstates what failed; action is the same.  partial should now be rare |
| TrendLabelTextDrift | WORD | N | NOW | M | entry_eligibility.py+redeploy_buy_check.py+gate_ledger.py | "Weakening or Falling" is typed out in several places and would drift if the label set changed.  no change planned |
| ScannerSignalLiterals | TIDY | N | WAIT:owner call (Hard Rule 1 or display label) | S | scanner.py | Scanner Signal label uses bare 80/65/45/30 literals; awareness-only label, not a gate.  if owner calls it display |
| AddsPausedAfterCloseLabel | TIDY | N | WAIT:A2 | S | hold_reasons.py | After the close the adds label says "until the market opens", imprecise but not false |
| HeldCardTidy | TIDY | N | NOW | S | entry_day_view.py+app.py | Greyed held cards: add thesis shown under "not buy calls", vacuous test, unverified CSS empty-slot hiding |
| ThesisReviewTidy | TIDY | N | NOW | M | thesis_advisor.py+ai_models_settings.py | Thesis review leftovers: duplicated date list, dropped disagreement note, missing day-0 tests.  mostly cosmetic |
| WatchlistRemovalReverts | SILENT | N | NOW | S | app.py+db.py | Hardening only: watchlist remove paths ignore a failed delete, name drops for the session with no error.  not a bug as filed |
| A2aTidy | TIDY | N | NOW | M | daily_budget.py+budget_view.py+leverage_stopgap.py | Budget leftovers: leverage hold can flicker near 3.0x, unpriced holding raises leverage, stale cached tag, negligible print.  mostly |
| PremarketSkipLogsRetry | TIDY | N | NOW | S | cron_runner.py | Anti-spam skip logs "email not sent, state not saved" wording meant for a failure.  log only |
| HeldByLineSiblings | TIDY | N | NOW | M | budget_room.py+budget_view.py+entry_eligibility.py | Held-by budget line limits: failed-send email still shown, Watchlist-only cuts miss the line, tz read differs.  partly unreachable |
| SectorAtWarnZeroTrim | TIDY | N | NOW | S | risk_advisor.py | Sector exactly at 25% shows a $0 trim on a MEDIUM card; edge-case display only |
| RedeployTailCovered | TIDY | N | NOW | S | sector_cap_cover.py | Covered-sector redeploy line quotes the trim target, not the larger covering exits; cosmetic |
| SectorNetCapitalBasis | TIDY | N | WAIT:net-capital basis switched on (G-19) | S | sector_trim_size.py+risk_advisor.py | Latent: unreachable until the unused net-capital basis is turned on; fix only then |
| RevisionShadowInputShift | TIDY | N | WAIT:earnings-revision shadow readout | S | revision_flag.py | Shadow-study input changed 11-28; just add a dated population note to the readout |
| PnlExit f/u | TIDY | N | NOW | S | daily_pnl.py+app.py | Fractional name sold to zero shows a "10 to 10.5" correction note; owner holds no fractions |
| HoldWipe f/u | TIDY | N | NOW | S | app.py | Non-blocking follow-ups: unpinned branch tests, Rebuild silent on save failure, cannot clear book except by selling |
| U7b | BUY | N | WAIT:accepted limit | S | daily_budget.py | Unlogged BUY not counted as budget used; accepted in spec, logging the buy fixes it; dormant |
| U7-Aux | SILENT | N | WAIT:accepted limit | S | broker_frame.py | Auxiliary-account holding can mask an unlogged sell; never looser than journal figure |
| U7-Clause | WORD | N | NOW | S | broker_frame_view.py+broker_frame.py | Home drift clause can claim a Robinhood cap that did not bind; display only |
| U7-Refresh | BUY | N | WAIT:accepted limit | S | app.py | After a failed post-trade refresh F-255 is too tight by the new buy's cost; never looser |
| U7-Siblings | TIDY | N | WAIT:by design | S | named sites | Awareness figures stay on journal net capital by design; revisit only if one misleads |
| U8 f/u | TIDY | N | WAIT:owner screenshot | S | app.py | Screenshot pending for a rating-change name showing yellow flag on Signals |
| MacroDrift | WORD | N | WAIT:MacroDates A (FRED cross-check) | S | macro_calendar.py | Early-release edge cases over-hold or show a stale actual; safe direction |
| MonthlyCronResend | HIST | N | NOW | S | cron_runner.py | A forced monthly re-run overwrites the emailed row and re-emails; manual only |
| MonthlyFallbackCost | TIDY | N | NOW | S | app.py | Legacy monthly fallback re-reads the whole journal each rerun; cost only, caption already fixed |
| ApplyTransformOracle | TIDY | N | NOW | S | macro_calendar.py | Positional helper with no production caller kept only as a test oracle |
| FomcCompletedHeld | TIDY | N | NOW | S | app.py | Same-day FOMC shows Completed after 14:00 while names stay held; Monday event leaves "This week" count |
| PastEventActual | WORD | N | NOW | S | macro_calendar.py | Past event can show the prior period as its actual if FRED has not updated; now labelled by month |
| SnapCfgNone | SILENT | N | NOW | S | db.py+app.py | No-SnapTrade install would read "fills couldn't be read"; owner is connected, harmless |
| C2bLock | TIDY | N | NOW | S | app.py | Log Trade form can stay locked to a fill after Confirm; one-click unlock frees it |
| HeadlineTruncateMidWord | TIDY | N | NOW | S | daily_briefing.py | News headline cut mid-word at 80 characters ("…Here's When Cr"); cosmetic |
| ThinStressLines | WORD | N | NOW | S | app.py | Blast-radius and stress correlation lines show values on a thin sample; both already carry an unverified caveat |
| CorrYoungTidy | TIDY | N | NOW | S | portfolio.py+pair_add_gate.py+portfolio_thesis.py+db.py | Stale code comments and docstrings left after CorrYoung; no behaviour change; gate files force a review |
| ScanTrustScanDate | TIDY | N | NOW | S | system_health.py | System Trust scan row reads green on a pre-open Refresh while Grow Today holds the scan; cosmetic |
| JournalPriceAnyAge | TIDY | N | NOW | S | app.py | Trade Journal price fallback can use another session's scanner price; prefill only, owner edits |
| IntradayStopAtEntry | TIDY | N | NOW | S | intraday_entry.py | stop_infeasible pick above its stop becomes entry with no size beside a contradictory note; practically unreachable |
| OppSignalsNoConc | WORD | N | NOW | S | app.py | Opportunity Signals says "may support adding" with no concentration check; inform-only |
| SecTrig f/u | WORD | N | WAIT:owner-call | S | sector_trigger_text.py | Sector card fires for catch-all Other and reads early for a second sector over 35%; rare.  rare 70%-in-two-sectors case |
| MacroBearProtectList | WORD | N | NOW | S | entry_eligibility.py | Bear day plus unread macro calendar: Watchlist Protect banner lists no names; hold itself is right.  rare and low |
| HeadlineCutMidWord | TIDY | N | NOW | S | daily_briefing.py | News Watch headlines cut mid-word at 80 chars with no ellipsis.  cosmetic, Watch only |
| C3cTidy | TIDY | N | NOW | S | app.py | Duplicate unconfirmed-earnings line on two cards; Signals line not wrapped in safe_html; $ not escaped.  tickers only, low |
| LockComments | TIDY | N | NOW | S | daily_briefing.py+held_trim_owner.py+macro_read.py+signals_headline.py+evening_debrief.py | Stale Lock Setup comments; four gate files so a reviewer round is forced.  comments only |
| SchemaPinsBrittle | TIDY | N | NOW | S | tests (9 files) | Nine tests pin schema version to exact value; every bump edits all.  tests only |
| #31 f/u | TIDY | N | NOW | S | earnings_advisor.py+risk_advisor.py+budget_view.py+exit_advisor.py+notify.py | Tilde instead of approx sign left in gate-file text and single-tilde emails.  cosmetic |
| DbCaption | TIDY | N | NOW | S | app.py | Trade Journal shows a database connection is required caption on normal connected visits.  cosmetic |
| SessionCountMismatch | WORD | N | NOW | S | util.py | Composite-withheld notice counts 4 sessions while stop warning counts 3 completed; both right, side by side.  low priority |
| DQ-Orphan | TIDY | N | WAIT:maintenance-phase-2-owner-approval | M | data_maintenance module | Orphan cache rows (INTL, DELL, BEP etc.) older than 90 days; never served; delete needs owner confirmation.  harmless. ⟂UNSURE |
| FactorEtfFallback | WORD | N | NOW | S | app.py | Missing factor ETF column can take the first ETF's series under the wrong label on Intelligence; latent.  latent |

## X. Already fixed or moot: close after a quick check (3)

| Row | Impact | Money 4 wk | Urgency | Effort | Files | What goes wrong |
|---|---|---|---|---|---|---|
| N1-LogTime | HIST | N | NOW | S | trades.traded_at path | Repairs done 2026-11-09; only prevention left, covered by TJDate C2 / broker fill record. ⟂FIXED? |
| AlertsGhost | TIDY | N | NOW | S | app.py | Faded Alerts bars ghost; site no longer exists after dock, row says CLOSED 12-05.  MOOT, owner to confirm. ⟂FIXED? |
| HomeLayout | TIDY | N | NOW | S | app.py | Home top-row redesign superseded by the home dock; row says CLOSED 12-05.  MOOT, owner to confirm. ⟂FIXED? |

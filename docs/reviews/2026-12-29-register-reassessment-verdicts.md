# Bug register reassessment 2026-12-29: per-row verdicts (appendix)

Companion to [2026-12-29-register-reassessment.md](2026-12-29-register-reassessment.md). Seven read-only Sonnet agents, one batch each, checked every row tagged open in `docs/bug-register.md` sections A–E at `5b033a04`. **The lead verified every FIXED / MOOT / DUPLICATE claim and the severity flags named in the main doc; LIVE / PARTLY / WAITING verdicts are the agents' reads and were not each re-checked.** `line` = the row's line in `docs/bug-register.md` at `5b033a04`. Line numbers inside `evidence` are at `5b033a04` and will drift.

## Batch 1

| line | id | verdict | sev_tagged | sev_now | evidence | note |
|---|---|---|---|---|---|---|
| 142 | RiskOffHoldInProtectiveOverlap | LIVE | L | L | app.py:45702-45705 and :49728-49731 build the set from `_reduce_calls.keys()` | Raw keys still count hold entries (kind risk_off_done / fixed_trim_done); no split_calls call at either site. |
| 143 | RiskOffHoldThesisPosture | LIVE | L | L | portfolio_thesis.py:144 `len(reduce_calls) > 0`; app.py:21986-21990 passes the raw map | A hold-only map still reads "de_risking" and the saved weekly row says "Active reduce call(s)". |
| 144 | ReduceCallsReaderSweep | LIVE | L | L | tests/test_risk_off_hold_reads.py pins 3-4 named readers only; scripts/check_antipatterns.py:228 lists `_reduce_calls` for another rule | No generic AST sweep of every `_reduce_calls` reader and no end-to-end test exist. |
| 145 | RiskOffHoldingsLagJournal | LIVE | L | L | risk_off_session.py:217 `floor((held + s) * trim_pct/100)`; no reconcile in risk_off_session / risk_off_pace | Holdings plus journal sold count still added with no stale-side disclosure. |
| 146 | RiskOffDoneLineMorningEmail | LIVE | L | L | cron_runner.py:1487-1490 inside `_run_premarket` (def at :1233) | Done / held line goes only to the 08:00 footer; no 09:45 exit-box line. |
| 147 | EodRowFrozenCash | LIVE | H (buy) | H | account.py:129-141 (cash_as_of = account_cash.updated_at; no broker_as_of on the EOD row, no reconciled_basis in account.py) | Both legs open: broker stamp not stored on the row, and later trades move gross but not cash. |
| 148 | C4DrawdownResiduals | PARTLY | L | L | equity_drawdown.py:303 (min usable rows) fixed in b0fb993a; account.py:219-228 and capital_vs_margin.py:85-97 still no NaT guard; no is_trading_day in equity_drawdown.py | Coverage-constant leg FIXED. Still live: (1) masked/unsettled high, (2) NaT siblings, (4) day-cache lag, (5) dated rows not sessions. |
| 149 | FlowRowUnreadableDropped | LIVE | H (buy) | H | equity_drawdown.py:115-135 `continue` on unreadable date/amount | Unreadable deposit/withdrawal row still silently dropped; no "unread" outcome. |
| 150 | JournalFixReinsertRefused | LIVE | L (H when tripwire (i) fires) | H | account_snapshot_repair.py:365-376 refuses unexplained books; no pre-flight warning anywhere | Tripwire (i) fired 12-24, so the row's own rule makes it H; still only bites on a share-changing fix of a 12+ session old trade. |
| 151 | ReportsLeverageUpToEndpoints | LIVE | L | L | performance_review.py:851,878 (max of d0/d1 rows only); app.py:49890, :50806; notify.py:2185 | "At up to X leverage" still the max of two endpoint rows, not the period's rows. |
| 152 | ThesisCapitalizeLowercases | LIVE | L | L | daily_briefing.py:903 `". ".join(parts).capitalize()` | Still lowercases RSI / MAs / 1M after the first character. |
| 153 | CronBetaUnreadAppReads | WAITING | H (buy) | H | beta_read_cause.py exists; headless_alert_engine.py:1501-1504 logs the cause | Step 1 logging shipped (4545f07d). Step 2 waits for a scan that prints a step-1 line or a Ready Watchlist name reaching the beta check. |
| 154 | ObservedCorrelationDisclaimer | LIVE | L | L | app.py:38724, 38759, 58277, 58318, 58393, 58396, 59225, 59266, 59286, 59353, 59539, 59561; no "not a verdict" in scripts/check_antipatterns.py | All disclaimer sites present; gate phrase not added. Top-priority posture rule, though rubric rates wording L. |
| 155 | DbConnectedFootnoteReadsAsFailure | LIVE | L | L | app.py:41680-41685 (footnote in the `else` of `not db.has_db()`) | Footnote still prints on every connected visit. |
| 156 | SellPerActTodayNotesBlank | LIVE | L | L | app.py:2337-2347 `_render_trade_button(...)` has no `notes=` | Analysis / Drill-Down sell button still opens the journal with Notes blank. |
| 157 | RiskOffFoldedPointer | MOOT | L | L | risk_off_pool.py:85-125 (settle_brief never drops a card); act_name_collapse.py:1-22 (fold is view-only on a copy); app.py:24209-24214 passes the raw `_daily_brief` | Premise absent: the pointer reads the Brief, which keeps the folded card, so it names the trim and never says "No risk-off trim". Minor sibling: "each card has the size" when only a rider shows. |
| 158 | RiskOffHeldNotTopNAdds | LIVE | L | L | risk_off_pace.py:701-734 `pace` iterates only the cards it is given | A name that dropped out of the top-N gets no hold entry; adds on it reopen. |
| 159 | RiskOffVoluntarySaleNoAnchor | MOOT | L | L | risk_off_pace.py:492-499 `_qualifies` (RISK_OFF row required); row text: no fix planned, owner accepted 2026-12-22 | Behaviour is owner-accepted by design, logged only so a readout is not misread; not a defect to fix. Close as by-design. |
| 160 | ForwardSimIgnoresRiskOffPace | WAITING | L | L | tests/test_risk_off_pace.py:814 pins every scenario spy_move <= -RISK_OFF_RETRIM_SPY_DROP_PCT; stress_test.py:164-229 | Trigger (a shallower scenario) has not happened; the pin is in place. |
| 161 | RiskOffEpisodeBeforeWindow | LIVE | L | L | risk_off_pace.py:118-127 `window_start` = 2 x max_sessions back | Replay window still 80 sessions; no persisted episode. |
| 162 | RiskOffUnknownCountBothSides | LIVE | L | L | sold_today.py:103-123 (unknown SELL wins) vs risk_off_pace.py:171-180 (BUY_UNKNOWN first) | Two precedences still disagree on an unknown-both session. |
| 163 | RiskOffRiderCardFalseAnchor | LIVE | L | L | app.py:12185-12199 and cron_runner.py:1524-1534 write a RISK_OFF row for every risk_off_derisk card, no rider tag; risk_off_pace.py:492 | Rider-kept card still writes an anchoring row. |
| 164 | RiskOffSplitSameSession | LIVE | L | L | risk_off_session.py:217 (held + s, no split handling anywhere in settle) | Same-day SPLIT still mixes units in the target. |
| 165 | MacroTrimRepeatsAfterLog | LIVE | M | M | daily_briefing.py:5284-5330 and macro_trim_target.py:65-80 (fixed 5pp, no netting of logged sales) | Macro pre-event trim still re-proposes 5pp after a followed sale while exposure stays above the threshold. |
| 166 | MacroPageProtectStandingTrim | LIVE | M | H | macro_playbook.py:387-395 sizes "Reduce 50% ... sell N shares" from the live holding | A second sized sell voice beside Act Today that repeats after a logged sale; fits H (sell size, golden rule). |
| 167 | DetTrimHedgedFloor | LIVE | L | L | daily_briefing.py:3919-3921 "approximate N% reduction ... is a reasonable floor" | Hedged wording still on the fresh deterioration TRIM directive. |
| 168 | FixedFloorUnreadNoRider | LIVE | M | M | act_trim_fold.py:527 `apply_payload` has no rider or unread path | Folded larger floor still keeps full size with no "if you already sold" rider. |
| 169 | DetDoneUnderSellNoTail | LIVE | L | L | no "covered by today's sale" tail in daily_briefing / act_trim_fold (grep) | Covered floor under a Sell card still silently drops the tail. |
| 170 | BreachAltLosesFixedDone | LIVE | L | L | fixed_trim_session.py:121-122 `fork()` builds a fresh Ctx; daily_briefing.py:5666-5690 | Alternate pass still discards done / held entries. |
| 171 | EmailNoSellTrim | LIVE | M | M | headless_alert_engine.py:907 comment and :921 `!= MODE_EXIT: continue` | 08:00 email still carries no Sell-signal TRIM or unknown-time exit. |
| 172 | WithheldCompositeSellUnchecked | LIVE | M | M | sell_check_notice.py has no withheld leg; sell_card_owner.py:63-66 `is_sell_signal` False for withheld | Withheld held name still gets no Act Today line (Analysis and Playbook relays do handle it). |
| 173 | SellRelaySiblingsConditional | LIVE | M | M | stale_withhold.py:1607 `sells = set(cover)` from `view_sell_cover`; act_sell_cover.py:28-30,110-112 exclude conditional cards; buy_decision.py:423-463 | Conditional-only Sell card still reads "No sell today" on Analysis / Signals. |
| 174 | CondClauseNotRebased | LIVE | M | M | sell_signal_trim.py:500-540 builds k-d clause at fold; act_trim_fold.py has no clause re-base | Clause not re-based when a larger same-name trim grows the card. |
| 175 | ReportDaySellBranchDead | LIVE | L | L | report_day.py:75-76; earnings_advisor.py:656-661 excludes Sell via `_is_sell_signal` | Branch and `SELL_SIGNAL_STANDS` still present and unreachable. |
| 176 | RelayMaybeTailNoClause | LIVE | L | L | sell_signal_trim.py:586-587, :668 `tail = _RELAY_MAYBE_TAIL if st == MAYBE` | Tail keyed on report state, not on the card carrying a clause. |
| 177 | PointerRawTicker | LIVE | L | L | risk_off_pace.py:852-854 passes raw `t` to `_stands` / `point_at_card` | Latent only: entries arrive already upper-cased (risk_off_session.py:170). Trivial fix `_norm(t)`. |
| 178 | MechanicalKindsDropNews | LIVE | L | L | daily_briefing.py:4227 `_MECHANICAL_KINDS` includes sell_signal; :4310 | News card still dropped beside a sized Sell trim. |
| 179 | LifecycleTrimTooltip | LIVE | L | L | position_lifecycle.py:83 tooltip "trim per the Act Today card" | Tooltip wording unchanged. |
| 180 | SplitExcludedOverclaims | LIVE | L | L | broker_frame_view.py:162-170 one "split since the sync - left out" text for every excluded row | Commit a8553d88 widened exclusions (unknown / unreadable time) but wording was not split. |
| 181 | PlanDownstreamLoggedGtUncharged | LIVE | L | L | budget_view.py:1414-1417 skips `tk in done` | Logged same-day name still not re-planned; unreachable today (10-day add cooldown). |
| 182 | CronBudgetGenerationGap | LIVE | L | L | headless_alert_engine.py:3053 fresh strict trades read vs ctx `gross_book` (:3412-3432) | Two reads still taken at different moments; leans tight. |
| 183 | HeldAddSubShareRoomPasses | LIVE | L | L | budget_view.py:749-768 `no_room_why` speaks only at <= 0 | A sub-one-share room still passes the gate. |
| 184 | DivAddGapDollarsUnbudgeted | LIVE | L | L | portfolio.py:2583 `add_dollars`; app.py:23479, 23721, 23728 | Dollar gap and beta preview still unbudgeted. |
| 185 | CashFloorNoDecision | LIVE | L | L | app.py:25164-25170 "Cash cushion ... is below the ... floor" st.info | Line states a shortfall with no decision. |
| 186 | BudgetStatusTwoRooms | LIVE | L | L | hold_reasons.py:283-296 `leverage_status_suffix`; no "smaller binds" text | Both rooms still shown; binding one not named. |
| 187 | TwoDoneLinesOneName | LIVE | L | L | app.py:18392 `risk_off_done` and :18398 `fixed_trim_done` rendered separately | Two done lines for one name still not merged. |
| 188 | FixedTrimHeldRowsReadAsCalls | LIVE | L | L | debrief_advisor.py:684-702 counts each TRIM row as times_surfaced | No asked-vs-held flag; DDL not done (owner: not now). |
| 189 | FixedTrimNoAnchorDrip | LIVE | L | L | fixed_trim_pace.py:233 falls back to `_c1` when anchor session is None | No oldest-lot fallback. |
| 190 | FixedTrimUndatableRowSticky | LIVE | L | L | fixed_trim_pace.py:235-236 `t in pace.bad` -> UNREAD | One undatable row still makes every later trim UNREAD (conservative). |
| 191 | FixedTrimOneSaleCoversBoth | WAITING | L | L | brief_trim_merge.py (same-name trims max, not sum) | Owner question (should two trims on one name sum?) still unasked / unanswered. |
| 192 | HeldStopNanShares | LIVE | L | L | held_stop.py:205-207 `float(r.get("shares") or 0)` then `sh <= 0` | NaN shares still pass the guard; no isfinite check. Gate file: review required. |
| 193 | G01HoldsBetaLoweringAdds | WAITING | H (buy) | H | risk_advisor.py:85-110, 228-242 (top-3 b*w, no below-book-beta exclusion) | Defect in code; owner deferred to the ~2027-01-15 gate-ledger look (changing population mid-window confounds it). |
| 194 | G01SellSideClassAfterTuneup | WAITING | M | M | gate_held_buys.py:80-82 `SELL_SIDE_CONFLICT_GATES` still includes G-01 | Owner decides before the OverrideStarterSize read; any change needs a dated cutoff. |
| 195 | MarginCalledOnlyCaption | LIVE | M | M | tuneup_decision.py:89,287,307 `CALLED_TEXT` only on Tune-up / Risk Analysis beta card; no Home called-day line found | Called day with no hot beta card still has no Home margin-call line; CALLED from lag/positions also pushes none. |
| 196 | JournalAheadOfHoldings | LIVE | M | M | app.py:37909-37913 (`st.error` once, no epoch bump); app.py:2951-2955 docstring names the blind spot | save_trade ok but save_holdings fails: no persistent banner, no bump; only a 5-minute bucket bounds the budget read. |
| 197 | WatchlistEtfNoCall | LIVE | H (buy) | H | watchlist_advisor.py:445-455, 528-531 non-equity to DATA_UNAVAILABLE; 5b033a04 feat(etf) is Grow bar, not this lane | ETFs still withheld here with the fundamentals-unavailable wording; cron `_budget_candidate` sibling still open. |
| 198 | G24MasksTrendHold | WAITING | L | L | gate_held_buys.py:73-77 `OWNER_CAUSED_GATES` G-24 | Decide before CronNoAddCooldown ships (that item is deferred). |
| 199 | SplitApplyNoEpochBump | LIVE | L | L | app.py:10050-10143 split apply; `_bump_coord_epoch()` calls are only at :4234,4273,4353,4756,4799,4801 | No bump on a successful split apply. |
| 200 | CrossSessionTradeBlind | LIVE | L (M when trend hold lifts) | M | app.py:2946-2968 per-session cache, 5-min bucket; holdings load once per session | Trend hold lifted 12-24 so row's own M condition is met; another-tab buy still not seen by the caps. |
| 201 | D3SqlWrongTable | LIVE | L | L | docs/sql/readonly-decision-datapoints-2026-12-02.sql:103 and :130 read beta_trim / single_name_concentration from `recommendations`; db.py:998-1018 stores them in rec_events | One-word table fix still pending. |
| 202 | RosterRefreshDue | WAITING | L (Tier B; waits) | L | row text: Step 1, Tier A, C0, C4 all DONE | Only Tier B remains, parked to the 2027-02-15 strategic review. |
| 203 | StaplesNoAddPool | LIVE | H (buy) | H | portfolio.py:2211-2235 `_DIVERSIFY_TO_DISCOVERY` has no staples key; no staples sector_candidates group | Diversification ADD / redeploy pool still cannot offer a staples name. The two Risk Analysis expanders were deleted (A4 C2). |
| 204 | YoungListingPolicy | WAITING | H (waits: before next IPO buy) | H | no young-listing BUY-confirm warning in app.py (no young_* module for it) | Warning (a) not built; assumed beta (b) parked by owner; trigger is the next IPO buy (ANT live case). |
| 205 | RaStaleEpochWording | LIVE | L | L | watchlist_offline.py:49-63 returns None on other epoch; :180 "the last computation attempt failed" | No third "Home's figures predate your last trade" wording. |
| 206 | YoungUnrankedSiblings | LIVE | L | L | young_coverage.py:182-200 and :80 `assess` take no full-exit exclusion; daily_briefing.py:6108-6111 | Gaps (1)-(3) all still open. |
| 207 | AccountCashTwoState | LIVE | L (residual) | L | cron_runner.py:2170 `db.load_account_cash()` (lenient) in EOD snapshot | Main fix shipped (load_account_cash_or_none used elsewhere); only the EOD-row lenient read residual remains. |
| 208 | CashUnreadCaptions | LIVE | L | L | app.py:34059, 36757; notify.py:1877 "missing or too old" | Failed read still worded as missing / old cash. |
| 209 | AccountUnpricedLeverageWording | LIVE | L | L | app.py:47209-47218 "Total Account Value, Cash %, and leverage below are UNDERSTATED" | Leverage reads higher, not understated; wording unchanged. |
| 210 | PullbackTildeSign | LIVE | L | L | app.py:14165-14166 `~<b>{implied_move:+.0f}%` | Still prints "~-16%". |
| 211 | DataHealthRecoveredRed | LIVE | L | L | api_health.py:177 `rate_limits >= 3` -> red, no recovery test | Sidebar still red where System Trust says amber. |
| 212 | StopBreachTimingResiduals | LIVE | L | L | stop_breach_timing.py:396 "Below Stop Intraday"; stop_breach_text.py:131; daily_briefing.py:5067 direct `_market_time.now_et()`; tests/test_brief_trim_merge.py:34,42,215 | Residuals (a), (c) (now at :5067), (d) confirmed; (b), (e) not re-read. |
| 213 | DivAddSectorTrendUnstated | LIVE | L | L | no "diversification, not timing" caption anywhere in app.py / stock_analyzer | Owner decided disclose-not-constrain; caption never built. |
| 214 | ClearsWhenOneOfTwoHolds | LIVE | L | L | watchlist_advisor.py:875-882 `group_also_held`; no "clears when all" wording found | "Clears when" still names only the binding hold. |
| 215 | ResearchAnalysisScoreSplit | UNSURE | L (M when straddling a verdict line) | L | app.py:6313-6314 `load_all` cache ttl 1800; Research :14282 `load_all(_qr_t)`; Analysis :32055 `_parallel_load_all(period=period)` | Cause was never confirmed (cache expiry vs period selectbox vs rescore); code can't settle it. Needs a live repro. |
| 216 | ThesisCoverageResidual | LIVE | L | L | cron_runner.py:4485 `.str.upper()` only vs thesis_review_status.py:294 strip+upper | Candidate filter and coverage normalise differently; low risk (db normalises on write). |

### Batch 1 agent flags

- Counts: 75 rows. LIVE 63, WAITING 8, MOOT 2, PARTLY 1, UNSURE 1, FIXED 0, DUPLICATE 0.
- No row looks C. No row is FIXED: the sibling IDs were logged beside fixes (a1efbad3, 98c5ea57, a8553d88, f8f6714f) but none of the logged defects was repaired.
- MOOT 157 RiskOffFoldedPointer: the pointer reads the raw Brief, which keeps the risk-off card; the fold in `act_name_collapse` is view-only. The "all-clear while Act Today sells that name" claim cannot occur. Tiny inverse sibling: "each card has the size" when only a rider shows.
- MOOT 159 RiskOffVoluntarySaleNoAnchor: owner-accepted by-design; the row says no fix planned. Close as accepted.
- Severity rise: 166 MacroPageProtectStandingTrim M -> H (second sized sell voice on a page, repeats after a logged sale, golden rule). 150 JournalFixReinsertRefused L -> H by its own "H when tripwire (i) fires" clause (tripwire fired 12-24); debatable because it needs a rare share-changing fix of a 12+ session old trade. 200 CrossSessionTradeBlind L -> M (trend hold lifted).
- Consider raising: 165 MacroTrimRepeatsAfterLog (M; a real Act Today card re-proposes a followed sale) and 148 C4DrawdownResiduals legs (1)/(5) (fail-open on the buy-size tier; tagged L "ride along with sell leg C").
- Merge candidates: 142, 143, 144 are one class (`_reduce_calls` hold entries read as calls; fix by one sweep). 186 BudgetStatusTwoRooms with 183 HeldAddSubShareRoomPasses only by file, not by fix. 187 TwoDoneLinesOneName and 191 FixedTrimOneSaleCoversBoth are different questions. 147 EodRowFrozenCash and 148 C4DrawdownResiduals (1) share the "stale EOD row" root.
- Golden-rule wording rows not moot: 154 (disclaimer sites), 167 (hedged "reasonable floor"), 185 (cash floor with no decision), 213 (no sector-trend caption). All still live.
- UNSURE: 215 ResearchAnalysisScoreSplit (cause unconfirmed even by the row).
- 177 PointerRawTicker is latent (entries already upper-cased upstream); could be closed as no realistic path (L).
- Not re-read in full: 212 sub-items (b) and (e); 214 beyond the Watchlist ENTRY_HELD path; 195 Home called-day line (grepped for "margin call" / "called" in Home ranges, none found).
- The working-tree fixes: none checked, per brief (pinned commit only).

## Batch 2

| line | id | verdict | sev_tagged | sev_now | evidence | note |
|---|---|---|---|---|---|---|
| 217 | WatchlistQuietFailures | LIVE | L (residual) | L | headless_alert_engine.py:2796-2800 (`_n_ready_new` has no released filter); cron_runner.py:3528-3532 (`_leave_out_released` runs after) | Main legs shipped (R1-A, watchlist_lane_checks). Residuals open: released name still counts in n_ready_new; crash-after-capture leaves enter_now rows. |
| 218 | MorningEmailShrinkResend | WAITING | L (date) | L | morning_email.py:414-440 (fingerprint hashes whole set); cron_runner.py:3913-3922 dedup unchanged | Fix not built. Due before 2027-03-14 (DST). Four extra triggers logged; none fixed. |
| 219 | ScoreHistoryLoaderOffline | LIVE | L | L | db.py:5247-5271 (returns empty DF on any exception) | Only caller is research script scripts/deterioration_flicker_scan.py:307; no decision reads it. Near-moot. |
| 220 | OwnHoldDropsTrendClause | LIVE | L | L | tone_freshness.py:392-402 (`return own` on phase mismatch drops also_check) | Fails closed. Dormant while trend hold is clear (lifted 12-24); returns if the hold returns. |
| 221 | ANTDayCountDrift | LIVE | L | L | risk_window.py:418-432 (`holdings_phrase` prints n_returns as "trading days since its first close"); no completed-bar guard in risk_window.py | Unit mismatch and forming-bar count unchanged. ANT likely past 20 returns now, so only a new young holding shows it. |
| 222 | ExitSignalFlicker | WAITING | H | H | docs/plans/exit-signal-flicker.md Status (validate-only run DONE 12-22, V NOT MET; counted reads 2027-01-12) | Row's "Open: validate-only run ~12-22" is stale (done). Awaits 01-12 / 02-15 / 03-31 / 06-30 reads; no tier change until read. |
| 223 | BuyWindowSplit | PARTLY | H | H | docs/plans/one-buy-window.md Status (Parts 0-1 done; Part 2 C1-C5 done; C4f, C4h WatchlistHeldNoAddRelay, HeldAddAfterCloseNoSession left) | Row's "waits: after LeverageLimits B" text is stale; Part 2 mostly built. Remaining legs tracked as sibling rows. |
| 224 | LadderPeakLedger | LIVE | L | L | no peak_basis column in db.py / any .sql; peak_basis only on bundles (app.py:9326, headless_alert_engine.py:391) | Cards disclose a fallback peak (peak_caveat), but exit_signals rows still carry no basis. Needs DDL. |
| 225 | RedeployBuyCheckTidy | PARTLY | H (buy, R9) | H | Live: app.py:23438 (`_sg_port_risk` read with no coord_freshness check, leg 10); daily_briefing.py:1414 vs redeploy_buy_check.py:158 (leg 5 duplicate) | Leg 1 fixed (app.py:17725 uses `redeploy_buy_check.held_tickers`); leg 11 partly done (_ETF_SAME_CHECK, analysis_fit_hold.py:55). Legs 5, 10 and most others still open. |
| 226 | TrimCashBasisSiblings | WAITING | L (waits) | L | owner decision 2026-12-09 in row; trim_sizing unchanged | Parked; reopens when any single name hits 25% of book. |
| 227 | CronNoAddCooldown | WAITING | L | L | days_since_last_buy set only in app.py:9316-9329; none in headless_alert_engine.py | Owner deferred (after OverrideStarterSize read, with G24MasksTrendHold). Still unfixed. |
| 228 | RiskAttribReduce | LIVE | L (buy, R9) | L | decision_bucket.py:45-47 (`risk` still in `_REDUCE_ACT_KINDS`); `_sells` at :154 excludes `risk` only for the news fold | Fails safe (over-pauses adds on sector's largest holding). Rides with R9. |
| 229 | NewsCardDropHidesDetWatch | LIVE | L | L | decision_bucket.py:159-166 (news card dropped beside reduce); daily_briefing.py:6138-6147 | Det Watch line still not carried to the reduce card's Why. |
| 230 | SummaryFoldedHeadline | LIVE | L | L | `det_news_headline` not referenced anywhere in app.py at 5b033a04 (set in daily_briefing.py:5529) | Summary row still does not render the folded headline. |
| 231 | NewsStopGapBuildTime | LIVE | L | L | news_card_text.py:77-80 (`g > 0` prints `{g:.1f}%`, so a 0.04 gap reads "0.0% below") | Rounding edge unchanged; still build-time gap. |
| 232 | EnterNowInProtect | WAITING | H (waits) | H | docs row: rule A live 12-02 / G-37; entry-regime read ~2027-01-07 | Awaits the 2027-01-07 read (first read 12-15: not enough data). S&P trend hold lifted at 12-24 close. |
| 233 | TrendVsLeading | WAITING | L (waits) | L | daily_briefing.py:1809-1818 `_sector_bonus` unchanged | Owner parked 11-25; re-run `leading_bonus_readout.py` after ~2027-01-15. |
| 234 | SectorBonusLiteral | LIVE | L (buy, R9) | L | daily_briefing.py:1817 (`return 5 if any(...)`); constants.py has only LEADING_SECTORS_TOP_N (2621) | Bare literal 5 still there. Gate file, no value change; needs reviewer. |
| 235 | CandidateDetDepthOnly | WAITING | H (buy, R9) | H | exit_advisor.py:454-485 (returns None via assess_holding on no data); interim clause removal done 0f2f8b9b | Unread-check wording deferred by owner to FallingNameEnterNow (~2027-01-15). Still a candidate whose chart can't be read looks clean. |
| 236 | StaleBook | WAITING | L (waits) | L | db.save_holdings full replace unchanged | Owner never uses two tabs; prerequisite for broker-fill-record Phase 2 (paused). |
| 237 | TJDup f/u | PARTLY | L (R10) | L | data.py:208-232 (trading_sessions_between / previous_trading_day, data.py not gated); trade_confirm.py:259-264 labels 0-session gap "same day" | Live: (5) weekend-dated shown "same day", (6) calendar helpers in ungated data.py. (1)(2)(3)(4)(7) closed. |
| 238 | RbAsset | PARTLY | L | L | db.py:3185, :3266 (etf from trades only); the "current holdings row" leg is absent | Trades-tag leg fixed (B3 C1). Latent residual: a holdings row marked etf with untagged trades re-saves as stock; no consumer reads the column. |
| 239 | U7-Called | LIVE | L (R9) | L | budget_view.py:699 `_CALLED_WHY`; sizing_path.py:255; app.py:47186; broker_frame.py:73 holds the broker reason | Surfaces still print the generic "net capital is at or below zero"; broker reason not rendered. |
| 240 | EarningsZeroDayStrings | LIVE | L | L | app.py:34248, :34253, :34256 (`Earnings in {days} days`, days may be 0) | Analysis badges still print "in 0 days". Signals checklist (22972-22977) routes day-0 via report-day line. |
| 241 | OffHomeBriefAfterClose | LIVE | L | L | accepted residual per row; Brief memo signature unchanged | Owner-accepted; window is Fri 16:00-23:59 off Home. |
| 242 | RecEventsDay0Clock | LIVE | L | L | rec_events_capture.py:684 (`earnings_days_by_ticker(held_data, _fd)`, no clock) | Legacy day-0 window still used at EOD capture; faithful fix needs last-session report state. |
| 243 | TJDate | WAITING | M (waits) | M | docs/plans/m3-history.md; row's M3b deferral 12-18 | Phase 2 one-click re-date / split reopens at first REDATE / SPLIT / PRICE_FIX item on Journal vs Robinhood; until then reviewed SQL. |
| 244 | TJDate C4 f/u | PARTLY | L (R10) | L | broker_sync.py:363 (`ts.tz_convert(trade_time._ET)`, private `_ET`) | Only item (3) still open; (1)(2)(4)(5)(6) fixed or closed per row. |
| 245 | GtcFillOutsideWindow | LIVE | L (rides along) | L | cron_runner.py:6144, :6186, :6226 (lookback = SNAPTRADE_SYNC_MAX_TXN_LOOKBACK_DAYS) | Reachable only at the 90-day GTC boundary; ANT GTC reaches day 90 ~2027-02-16. Widen lookback is a constants.py owner call. |
| 246 | BrokerNonSessionWarnLost | LIVE | L (R10) | L | app.py:39680-39686 (st.warning just before the rerun-bound record build) | Warning still shown before rerun; only old-shape prefills reach it. |
| 247 | FracNew | LIVE | L (residual) | L | text_fmt.py:23-29 (`share_word` uses `float(n) == 1.0`); db.py:3248, :3256 hold the 1e-6 tolerance | Main bug fixed 11-27. Residual display ("1 shares" for 0.9999...) and 1e-6 repeated in db.py sites still open. |
| 248 | ActedRuleSiblings | WAITING | L (waits) | L | docs/plans/acted-rule-and-report-periods.md Status (C6 waiting) | Waits for Phase B (C6) of the acted-rule plan. |
| 249 | Gdp2027 | FIXED | M (closed in text) | M | macro_calendar.py:219 (2027-01-28 GDP row), :118-119 (FOMC moved to 2027-11-17); tests/test_macro_calendar.py:995, 1037-1054; commit b1ca5910 | Already closed 2026-12-19 in text, never moved. Owner verified bea.gov; all 2027 rows pinned by tests. |
| 250 | MismatchBuyDay | LIVE | L (residual) | L | held_stop_wiring.py:502-504 (`js >= as_of` lets a future-dated trade apply on two sessions) | R5 C2 fixed the main bug. Residual only lowers a stop, never a false sell. |
| 251 | StaleLongFrameBundleNote | LIVE | L (R10) | L | held_stop_wiring.py:464-470 (`_note_for(bundle=True)` always says 6-month history) | Cosmetic note still wrong on the long-frame fallback. |
| 252 | MoverDisagreePlural | LIVE | L (R10) | L | app.py:13769 ("s" if count != 1 on noun; verb "disagree" fixed) | Pluralises "mover" but not the verb. |
| 253 | ManualStopFailMemoConstant | LIVE | L (R10) | L | app.py:3244 (`_MS_SPLIT_FAIL_MEMO_S = 5 * 60`), :3271 comparison in app.py | Plumbing constant still in app.py. |
| 254 | AnalysisExplainerHiddenUnderReduce | LIVE | L (R10) | L | app.py:33872 (`if _sa_holding and ps and not _stop_breached and not _under_reduce:`) | Stop explainer still hidden for held names under a Reduce call or unsized. |
| 255 | EntryFailOpen | FIXED | L (residual) | L | tone: tone_freshness.py CHECK_UNREAD hold; entry_eligibility.py:99, :763 `tone_available`; the Watchlist "fails OPEN" banner text is gone from app.py | Every leg shipped 2026-11-28; no residual is named, so the L residual tag is empty. Already closed in text, never moved. |
| 256 | CacheTzShift | WAITING | L (waits) | L | db.py:2237 (`hist.index = pd.to_datetime(hist.index)` after read_json split) | Latent: non-US holding plus a provider outage. Code unchanged. |
| 257 | LateStarterListwiseSiblings | WAITING | L (waits) | L | monte_carlo.py:90-91, stress_test.py:532 (listwise dropna) | Latent, awareness only; no young-listing holding reaches these. |
| 258 | AnalysisBetaEnvelopeSilent | FIXED | L (residual) | L | app.py:34115 (`watchlist_offline.beta_envelope_unchecked_note` -> st.caption); watchlist_offline.py:80; commit b423386e (first commit adding the helper) | R7 C11 fixed leg B; the "silent beta-None branch" in the row's triage is gone. Follow-up AnalysisHighBetaWarnNeedsPortBeta closed 12-20 (register line 1038). |
| 259 | CorrYoung | PARTLY | L (residual) | L | portfolio.py:2060-2062, beta_repair.py:299-300 (join normalised only by `_to_tz_naive`) | Main bug fixed F-322. Named latent tz-join leg still open; fires only on intraday-stamped candidate bars. |
| 260 | NonUsSessionShift | WAITING | L (waits) | L | held_stop.py:91-97 (`tz_convert(_ET)` before date) | Latent: matters only when a non-US name is held. M when one is held. |
| 261 | BetaHoldRescanTail | LIVE | L | L | app.py:16027-16030 (tail "Run Market Scanner for a fresh pass." unless macro-driven) | Wording still tells owner to rescan when a beta / fit hold emptied the list. Row has no Where cell. |
| 262 | ScannerSubsetFeedsGrow | WAITING | H (waits) | H | app.py:31270-31276 (page subset still `_set_scanner_results` source app_subset) | Parked 12-20: owner doesn't use the Scanner page. Design stands for when it reopens. |
| 263 | StaleScanReadFailedWording | LIVE | L (R10) | L | scan_freshness.py:83-96 (`read_failed` consulted only when meta unusable) | Usable stale meta still hides a failed rehydrate read. Picks held; wording only. |
| 264 | EtrUnreadRebuildCost | LIVE | L (R10) | L | app.py:21295-21297 (date None on unread so it rebuilds each rerun); util.py:46-67 (no key pruning) | Cost only; unread rebuild and My Edge "Insufficient data" cards not changed. |

### Batch 2 agent flags

- No row looks like a C.
- FIXED rows never moved: Gdp2027 (line 249), EntryFailOpen (255), AnalysisBetaEnvelopeSilent (258). All three say fixed/closed in their own text and the code agrees.
- BuyWindowSplit (223): status text still says "waits: Part 2 after LeverageLimits B" but one-buy-window.md shows Part 2 C1-C5 built; retag as PARTLY with the remaining legs named (C4f, C4h, HeldAddAfterCloseNoSession).
- ExitSignalFlicker (222): row text still lists the validate-only run as open; it was done 12-22 (V NOT MET: recall 4/5). Update the row, not the verdict.
- RedeployBuyCheckTidy (225): 11-item bundle; leg 1 is fixed, leg 11 partly, the rest open. Consider splitting. Leg 10 (Signals reads `_port_risk_cache` with no freshness check, app.py:23438) is a buy-side stale-number case and probably deserves its own row.
- Possible merges: CronNoAddCooldown (227) with the G24MasksTrendHold row (named in its own text); CandidateDetDepthOnly (235) with FallingNameEnterNow; OwnHoldDropsTrendClause (220) is dormant while the trend hold is clear.
- Near-moot candidates (L, no decision path): ScoreHistoryLoaderOffline (219, only a research script reads it), ANTDayCountDrift (221, ANT is likely past 20 returns), OffHomeBriefAfterClose (241, owner-accepted).
- Not independently verified at line level: StaleLongFrameBundleNote (251) and StaleBook (236) call-site list; the verdicts rest on the named function still having the described shape.

## Batch 3

| line | id | verdict | sev_tagged | sev_now | evidence | note |
|---|---|---|---|---|---|---|
| 265 | ScanPricedAtBasis | LIVE | L | L | app.py:16093 `priced_at_label(_scan_decision)`; scan_freshness.py:264-272 | Caption still reads the session's live scan decision, not the build's own scanned_at; no stock-only labelling. |
| 266 | ScanBannerAfter945 | FIXED | L | L | scan_freshness.py:168-215 (`_scan_still_ahead`, `hold_banner(now_et)`); daily_briefing.py:1554; register line 1382 (ScanBannerMemoBoundary won't-fix), line 1053 (ScanSlotEdt MOOT) | Banner fix shipped R2-A; both named residuals are closed elsewhere (won't-fix / moot). Row never moved. |
| 267 | DetExitBeforeCloseHeadless | FIXED | L | L | headless_alert_engine.py:897 `act_by_phrase(_now)`; commit 229d80fb | "confirm and reduce before close" string is gone; trigger now uses the act-window phrase. |
| 268 | IntradayStopDrift | LIVE | L | L | cron_runner.py:4208-4287 (picks re-derived from cached scan at 11:30); intraday_entry.py:164-172 (only ETF stop is open-based) | Stock stop still recomputed at 11:30 with no persisted morning stop. "waits: trend hold" trigger no longer binds (hold lifted 12-24). |
| 269 | KeptStaleCountedUnrun | PARTLY | L | L | benchmark_age.py:169 (kept sentence now "before trimming your highest-beta holdings yourself"); sell_check_notice.py:54-61 | Kept-sentence and mixed wording shipped. Residual: 🧾 Summary / 🔗 Risk Analysis posture captions on a calm book (not re-verified line by line). |
| 270 | ForwardSimKeptStaleVixNoCaption | LIVE | L | L | app.py ~25980 `vix_level=_regime_inputs(None)["vix"]`; no `benchmark_age.note` in the After My Rules block | Stale-tripped VIX arms the overlay silently. |
| 271 | RiskAnalysisSpyFailHidesVixTrip | LIVE | L | L | app.py ~24140 (`if _ro_spy_fetched is None: raise ValueError`) | Failed raw S&P fetch still forces "not_measured" despite a fresh tripped VIX. |
| 272 | ForwardSimUnavailableVixTripped | LIVE | L | L | forward_sim.py:574 `"available": shocked_spy is not None`; app.py ~24195 `{_posture['label']}` unescaped | Unavailable overlay with tripped VIX still reads unknown; label still unescaped; gauge-colour owner call open. |
| 273 | RegimeReadoutPartial | WAITING | L | L | enter_now_readout.py:719 `risk_off_state`; exit_advisor.py:560-584 (one usable leg = "measured") | Owner-decided L, rides with next enter_now_readout.py commit; re-count at ~2027-01-07 read. |
| 274 | SentimentFake50 | WAITING | H | H | bundle_loader.py:383,429 (`analyze_news` -> `sentiment_score_0_100`); util.py:163-169 | Defect fully live (empty news -> 50 into composite). Parked for scoring-honesty after ~2027-01-07 read; date not reached. |
| 275 | PlaceholderTargetRR | WAITING | H | H | targets.py:107,116 (flat base_source); no `base_placeholder` anywhere at HEAD | Decision deferred to G-32 U3 readout / batch G1; not built. |
| 276 | FallingNameEnterNow | WAITING | H | H | entry_eligibility.check_trend still S&P-only | Owner parked until ~2027-01-15 TrendVsLeading data. |
| 277 | SparseInfoNorms | WAITING | H | H | bundle_loader.py:252 `_sector_for_scoring = bundle.get("info",{}).get("sector","")` | Still live (live .info sector, no cached-sector fallback); parked to ~2027-02-15 review. |
| 278 | BetaRepairUnwired | LIVE | L | L | beta_repair.py:122,153,183,259,343,451 only referenced in comments (risk_advisor.py:422,492) | Swap/add levers and aligned_beta etc. still have no production callers. |
| 279 | TaxTriggeredPricelessDrop | WAITING | L | L | scorecard.py:476-480 (left_out counts term=="Unknown" only) | Latent: trades.price CHECK > 0 forbids a priceless SELL; code unchanged. |
| 280 | OwnBuyEngineViewUncaptured | WAITING | L | L | db.py:2314-2321 `_TRADE_COLS` (no composite / engine-view column); gate_ledger has no composite_skipped bucket | Capture gap unchanged; owner call suggested with ~2027-02-15 review. |
| 281 | ReduceCallFirstItemHides | LIVE | L | L | decision_bucket.py:260-270 (`risk` never replaces; first item still wins otherwise) | B1 only fixed the watch-the-close replacement; a `risk` card listed first still hides the real trim. |
| 282 | CiRiskWindowStack | WAITING | L | L | check_antipatterns.py:80,853 (PCT_CHANGE_FILL_DEFAULT); only comment mentions of `pct_change()` remain (cron_runner.py:2846, risk_window.py:304); requirements.txt pandas==2.3.3 | Code fix verified. Only the process leg (laptop pandas 3.0.3 vs prod 2.3.3) is open, an owner call. |
| 283 | WatchCardSellAllAfterTrim | FIXED | L | L | stale_withhold.py:490-519 `_redecide_breach` (shares from current frame, else withheld); commit eb12b993 (A6 C11) | After a trade a touched stop_breach card is re-decided on current shares or withheld, so the stale N is gone. |
| 284 | TradeReviewWatchCloseCompliant | LIVE | L | L | trade_review.py:730-747 (word "sell" in signal_seen => bearish); sell_trigger_prefill.py:40 CONDITIONAL_STOP_TEXT | A SELL against the conditional-stop prefill still counts as compliant. |
| 285 | YfBatchDropsTicker | WAITING | M | M | commits 6ac2e324, 09170c9c, c5716daf; scripts/yf_drop_readout.py + stock_analyzer/yf_drop_readout.py exist | Steps 1-2 shipped; step 3 waits for the 2027-01-08 readout. Residual L rows all exist as their own rows. |
| 286 | YahooCloseLagNoFallback | WAITING | M | M | constants.py:1794 HELD_STOP_STALE_REFETCH_SEC; stale_history_refetch.py; behind_stop_line.py exist; behind_close_guard.py:182 range_unavailable | C1 and C2 shipped (b92b65de, c9af67be). Remaining: B4 leg 2 and (D) deferred with reopen triggers; patching history stays declined. |
| 287 | ForeignDayMoveCalendar | LIVE | L | L | index_move.py:146-158, 200-206 (non-US keeps the two-bar read) | No foreign name held or scanned today; unchanged. |
| 288 | MoversStaleAdjacentPair | LIVE | L | L | scanner.py:560-575 (stale = vs batch-newest bar, not the expected session); index_move.py:115-140 | Pre-open an adjacent but stale pair still reads as today's move. |
| 289 | PremarketMoverPrevBasis | LIVE | L | L | premarket.py:~167-178 `df["Close"].iloc[-1]` as prev, no session check | Unchanged. |
| 290 | PullbackSessionUnknownSilent | LIVE | L | L | headless_alert_engine.py:3273-3280 (`expected is not None and ...` skips silently when None) | Unchanged. |
| 291 | MoversGapCause | FIXED | L | L | scan_coverage.py:511-545,557-566 (`gapped_names`, `_gapped_detail` "N with no close for <days>"); scanner.py:612 `read = checked - gapped - errored`; app.py:15648-15651; commit 182297eb | Grow Today caption now counts gapped names with the missing day; reach count excludes them. Gapped tickers are counted, not listed by name. |
| 292 | DockOfflineDigestKeptCalls | LIVE | L | L | home_dock_digest.py:344-349 (D4 states kept calls, never consults digest offline); app.py:2915 and :8005 separate `_now_et()` reads | Both legs unchanged. |
| 293 | SidebarBadgeUnknownOnRebuild | LIVE | L | L | app.py:5160 `badge_unknown`; stale_withhold.py:930-940 | Sidebar still computed before Home stamps its keys; cosmetic. |
| 294 | IndexGapPartialCause | LIVE | L | L | yfinance_provider.py:500-501 (raises IndexMoveGap only when no row left) | Partial gap still drops the row with the generic text. |
| 295 | IndexHoleFlapFlicker | WAITING | L | L | yfinance_provider.py market_indices, market_trend_fetch.py (fail-closed read per call) | Owner U4: no memo across a flap; revisit only if a flap releases a buy. |
| 296 | IndexGapCauseEntryPages | LIVE | L | L | app.py:5933-5946 `_cached_sp500_read` (RuntimeError, no cause); app.py:11502 only the Brief path sets tone_unread_cause | Signals and the cron fallback still show the generic text. |
| 297 | IndexTrendDoubleRead | LIVE | L | L | app.py:6533-6563 (`_cached_market_trend` and `_cached_market_trend_read` both call uncached-on-failure `_trend_result_ok`) | A failed read still downloads twice. |
| 298 | MacroNoReadingMetaText | LIVE | L | L | app.py:30996 and :24158 | Both "No reading is shown rather than..." sentences still present. |
| 299 | HistoryHoleOtherReaders | PARTLY | M | M | c09a0677 (leg 1); history_holes.py:48-72 (leg 7 `except: return ()`); held_stop_floor.py:245; legs 2-6, 8 untouched | Leg 1 done; legs 2-8 open (not individually re-verified except 7). |
| 300 | EntryHoleEventTail | WAITING | L | L | held_stop.py:478-498 (no earnings-day test) | Trigger: a hole appears and a new buy sits in its shadow on a report day; then planner. |
| 301 | EntryAfterHoleBand | LIVE | L | L | held_stop.py:492-511 (`fill_in_band` vs prior close only) | Unchanged; no next-bar Open widening. |
| 302 | YoungGapCauseWording | PARTLY | L | L | held_stop.py:364-372 `_gap_note(covered=...)`; behind_stop_line.py:275,376 | False start-promise is suppressed for a young frame, but the wording still names the gap, not the warm-up, as cause. |
| 303 | BehindGapStartsSentence | LIVE | L | L | behind_stop_line.py:331-338 (`who = "A"` unless gtrail and gnone) | Mix of behind + all-no-trailing gap rows still gets an unaddressed "starts once" sentence. |
| 304 | LimitedStopNoteWording | LIVE | L | L | held_stop_wiring.py:417,460,527 ("yet") | Unchanged. |
| 305 | FloorHistoryReasonDividend | LIVE | L | L | held_stop_floor.py:241-245,330 | Reason still always "for example a stock split". Merge candidate with LimitedStopNoteWording (same batch). |
| 306 | C2CarriedFromWording | LIVE | L | L | behind_stop_line.py:365 | Unchanged. |
| 307 | C2NotrailNonGap | FIXED | L | L | behind_stop_line.py:370-376 (promise only `if r["history_covered"]`); held_stop.py:372-373; commit c09a0677 | The false "within k sessions" promise is now gated on a covered frame. Residual edge (covered but warm-up excludes pre-gap bars) not seen. |
| 308 | C5FloorReasonFallback | LIVE | L | L | cash_as_of.py:227 `... or UNREAD_REASON` | Latent; no caller reaches it. |
| 309 | NetCapCaveatHedge | LIVE | L | L | broker_connection.py:871 "may be comparing against an old copy"; app.py:47331 | Unchanged. |
| 310 | ScoreHistoryBehindPrice | LIVE | L | L | headless_alert_engine.py:830-851 (skips only `stale_as_of`; price from port_df) | Behind-morning row still saved with the older close. See Flags. |
| 311 | BehindCloseRecoveredBreach | WAITING | L | L | headless_alert_engine.py:710-720 (guard consulted only when gap > 0) | Owner call, not built. |
| 312 | HeldStopsFailedWording | LIVE | L | L | headless_alert_engine.py:486; cron_runner.py:1323 | Both sentences still present. |
| 313 | SectorPreviewRounding | PARTLY | H | L | daily_briefing.py:1236-1246 (gate now uses `raw_sector_pcts`, `>= SECTOR_CEILING`); sector_coverage.py:618-627 (rounded b, "above"/"at" clauses); commit edfd636a (12-25) | The row's direction (preview "under" while gate holds) is gone: raw >= 35 rounds to >= 35.0. Residual: raw 34.95-34.99 prints "at the cap" while the gate passes. |
| 314 | SectorSetInAppTidy | LIVE | L | L | sector_coverage.py:427; macro_calendar.py:100; app.py:46086; user-manual.md:155 | Legs 1, 7, 8 confirmed unchanged; legs 3-6 not re-checked. |
| 315 | CacheSampleFallbackMislabels | LIVE | L | L | db.py:6638-6647 (retry on any exception) | `_is_missing_column_error` exists at db.py:6466 but is not used here. |
| 316 | HomeScanSavesSubsetCache | LIVE | L (M when (i) fires) | M | app.py:13465-13486 (no guard on an empty `_ru_sector_universe`) | Tripwire (i) fired, so M. Watchlist-only scan is still saved as the cold-load cache. |
| 317 | RankingsScanDropSilent | LIVE | L | L | app.py:30066-30082 (empty frame shows nothing; no `empty_scan_line`) | Unchanged. |
| 318 | CronEmptyScanCauseGuess | LIVE | L | L | cron_runner.py:3329-3331 "(price provider miss?)" | Unchanged. |
| 319 | EtfBuyBarSplit | FIXED | H | H | commit 5b033a04 (HEAD, C2b); entry_eligibility.py:460,571 (`check_fund_bar` / `check_fund_up_day` in DEFAULT_CHECKS); buy_decision.fund_ctx_for | A fund now holds to Grow's bar on Analysis, Research, Scanner and report. Opus SHIP; non-blocking residuals carried to C5 (amber Trade Plan box wording etc.). |
| 320 | GroupCapUnnamedHomeHeldBuckets | LIVE | H | H | group_cap_surfaces.py:295 `annotate_trend_held` only; daily_briefing.py:6224 | No annotator over macro / sector / beta / price / entry-held lists. Due now that tripwire (i) fired. |
| 321 | HeldAddAfterCloseNoSession | LIVE | H | H | sizing_path.py:389-395; tone_freshness.py:120-122 (same price-move session only) | No 4:00 PM session leg on the held-add verdict. |
| 322 | LaneVsPageCardSkew | UNSURE | L | L | watchlist_card.py:91 `build_checked`; app.py:7062-7076, 35909 | Both surfaces share one builder; the row asks whether only clock/price differs. Could not prove a live skew either way. |
| 323 | JournalNoteWithdrawnNames | LIVE | L | L | stale_withhold.py:1913-1973 `journal_buy_note` (no HOME_WITHDRAWN input); app.py:38072 | Page-sizing withdrawn rows not passed. |
| 324 | RunRecordShadowFailureText | LIVE | M | H | cron_runner.py:3497 ("shadow record; no email or size reads it yet"), :168 | Still says no size reads it, but Home reads the record. Row's own note makes it H since tripwire (i). |
| 325 | WatchlistRemoveRestoresSize | LIVE | L | L | page_sizing.py ~339 (step 7 current members only) | Coherence only; no scan-checked member set in the run record. |
| 326 | WatchlistAddSessionBeforeWrite | LIVE | L | L | app.py:31959, 35763, 54478, 55224 | All four paths append to session before/regardless of `add_to_watchlist` result. |
| 327 | PriorTradesUnreadJournalEmpty | PARTLY | L | L | app.py:33142-33152 (reads `trades_df`), :35035-35042 `_pt_journal_empty` guard; `_prior_trades_pointer` returns "" on empty (app.py:2513-2517) | Tab no longer says "never traded" on an empty frame (hedged "may not have loaded"). Still not `_budget_strict_trades()`; no "couldn't be read" state. |
| 328 | MoversNextDayEdge | LIVE | L | L | scanner.py:560-600; index_move.py:200-206 (no cap on bars dated after the session) | Unchanged; (b) needs a non-US roster name. |
| 329 | MoversTestsRealClock | FIXED | L | L | tests/test_scanner.py:500-554,747,758,804-908 all pass `now_et=` | Every `scan_movers_checked` call in the file now passes a fixed `now_et`. |
| 330 | StressWindowDropMislabel | LIVE | L | L | stress_test.py:510-526 (silent `continue`); portfolio_intelligence.py:189-193 | Unchanged. |
| 331 | MonthlySpyDropSilent | LIVE | L | L | cron_runner.py:5185-5210 (bare `except: pass`) | Unchanged (line moved from 4657). |
| 332 | LaggingLastBar | WAITING | L | L | app.py:6502-6508 (`close[etf].dropna()` then `iloc[-1]`) | Code unchanged; decision waits for the 2027-01-08 stale-count read. |

### Batch 3 agent flags

- **Counts:** 68 rows: FIXED 7 (ScanBannerAfter945, DetExitBeforeCloseHeadless, WatchCardSellAllAfterTrim, MoversGapCause, C2NotrailNonGap, EtfBuyBarSplit, MoversTestsRealClock); PARTLY 5 (KeptStaleCountedUnrun, HistoryHoleOtherReaders, YoungGapCauseWording, SectorPreviewRounding, PriorTradesUnreadJournalEmpty); LIVE 41; WAITING 14; UNSURE 1; DUPLICATE 0; MOOT 0.
- **Severity down:** SectorPreviewRounding H -> L (gate moved to raw percentages on 12-25, `edfd636a`; the dangerous direction is gone, only a harmless "at the cap" wording skew remains).
- **Severity up:** RunRecordShadowFailureText M -> H (row's own note, tripwire (i)); HomeScanSavesSubsetCache L -> M (row's own "M when (i) fires").
- **Possible severity rise:** ScoreHistoryBehindPrice is tagged L but, per the standard, "writes wrong history rows used later" reads H/M; a later same-day upsert usually overwrites it, so a lead call.
- **Rows due now:** GroupCapUnnamedHomeHeldBuckets and HeldAddAfterCloseNoSession (both H buy, live, trend hold lifted). IntradayStopDrift's "waits: trend hold" trigger no longer binds.
- **Merge or batch candidates:** LimitedStopNoteWording + FloorHistoryReasonDividend (row says ride together); the behind_stop_line wording rows (YoungGapCauseWording, BehindGapStartsSentence, C2CarriedFromWording) as one wording batch; IndexGapPartialCause + IndexGapCauseEntryPages (same generic "couldn't be read" text on a missing-session day, different sites).
- **Rows that can leave the open list:** the 7 FIXED rows above (EtfBuyBarSplit is HEAD itself, 5b033a04, with carried residuals listed in its commit body). ScanBannerAfter945 and CiRiskWindowStack are "residual" rows whose residuals are already closed or an owner call.
- **UNSURE:** LaneVsPageCardSkew (investigation row; shared builder, clock/price difference not provable by reading).
- **Not fully re-verified (checked only the headline leg):** KeptStaleCountedUnrun posture-caption residual, HistoryHoleOtherReaders legs 2-6 and 8, SectorSetInAppTidy legs 3-6.
- **Doc drift:** several rows cite stale line numbers (e.g. ForwardSimUnavailableVixTripped's app.py ~19958 is now ~24195; MacroNoReadingMetaText's ~29343 is now :30996). The posture caption at app.py:24160+ ("it never changes a gate") is itself a disclaimer-style sentence under the golden rule.

## Batch 4

| line | id | verdict | sev_tagged | sev_now | evidence | note |
|---|---|---|---|---|---|---|
| 333 | DailyRegimeUnreadInputs | LIVE | L | L | db.py:1964-1982 (record dict has no unread_signals) | save_daily_regime still writes 7 fields only; needs owner DDL for the column. |
| 334 | NeutralRegimeFredWording | LIVE | L | L | macro_calendar.py:1193-1200, :1466 | Shared _NEUTRAL_REGIME still returned on any all-inputs failure with the "free FRED key" text. |
| 335 | CronLeadingSectorsEmpty | WAITING | L | L | headless_alert_engine.py:1237, :1314; cron_reach_lines.py:28 | B2-lite log line and comment fix are in (0f2f8b9b); empty leading_sectors stays by design until the ~01-15 re-run. |
| 336 | CronScanParityResiduals | WAITING | L | L | tests/test_watchlist_entries_headless.py:769 (still quotes "Awareness only"); cron_runner.py:3364 | (a) waits on B3 and the 01-08 read. (b), (c) not done; (c) confirmed live, rides with next Watchlist-test edit. |
| 337 | RankingsUnreadAsNotInUniverse | LIVE | L | L | ranking.py:~58-78 (`u is None` gives "—"); no read_record use | No scan_coverage.read_record passed; unread and not-in-universe still read the same. |
| 338 | ScoreResetEntryOnDefaultMove | WAITING | L | L | constants.py:1192; llm_decision_settings.py:260-265 | Latent by design; trigger is the next commit that moves the score code default. |
| 339 | OverrideStarterSize | WAITING | H | H | register text; no starter-size code in tree | Owner-parked: decide after the first "Bought while held" result; G-40 joined that read 2026-12-23. |
| 340 | ClusterWeightUncapped | PARTLY | M | L | budget_view.py:1489 buy_preview has no group/sector room; plan C6 row (cluster-weight-b-c.md:195); closed C5c-3 at bug-register.md:796-798 | Hard cap C1-C5d live. Only C6 (Trade Journal BUY preview group room) unbuilt; display-only now, so L. |
| 341 | ReviewConditionalSentence | LIVE | M | M | signals_card_decision.py:133-135 | Still says "Act Today's trim of T"; held_sell_relay.report_day_conditional_text (:93) not adopted. |
| 342 | ReviewNoBreachOverride | LIVE | M | M | signals_card_decision.py:130-139 (`_review` has no breach inputs) | cover None still returns _NO_SELL_TODAY; no breach/relay args passed. |
| 343 | WithheldScoreAsZeroTriage | PARTLY | M | L | app.py:24242 only `get("score", 0)` left (unrelated); earnings_advisor.py:590-597, rebalancer.py:72/:80, risk_advisor.py:213-217, concentration_recs.py:175 guarded | App sites gone; module deciders use Score Available / score_raw. Left: daily_briefing display / fail-closed `_f(Score,0)` sites. Triage not recorded; could close. |
| 344 | AwarenessOnlyText | PARTLY | M | M | grep: cluster_watch, leverage_giveback, sector_trigger_text, exit_advisor strings gone; notify.py:747, performance_review.py:1112, app.py:52929, app.py:58502 remain | Legs #1-#4, #6, #14, #15, #24, #31 done; ~66 "Awareness only" hits remain in app.py. Open by design until every leg placed. |
| 345 | Batch1dResiduals | PARTLY | L | L | app.py:26200 ("but no name gets a trim card"); exit_advisor.py:664-680 (docstring documents unreachable); leg 1 `7f7ab221` | Leg 1 fixed. Leg 2 live (wording). Leg 3 documented unreachable in the docstring, effectively accepted. |
| 346 | AccountGrowthMixedCash | LIVE | (no Sev in cell; text says M money) | M | app.py:47663 `_total_value = (_equity + _cash)`; account.py:37-56, :129-141 | Growth figure and EOD snapshot still journal gross + last cash, no lag correction. |
| 347 | UnmeasuredCacheDropsWhy | LIVE | L | L | account_leverage.py:121-141 (UNMEASURED returns None) | Cache still None on unmeasured; Summary / Risk Analysis show generic "not verified". |
| 348 | RiskCalledReasonRepeats | LIVE | L | L | app.py:23986 (`r != headline`, exact compare); summary_view.py:157 vs budget_view.py:699 | Headline "Net capital at or below zero" vs why "net capital is at or below zero" differ in wording, so the filter never drops it; case-normalising wouldn't either. |
| 349 | AccountCalledSelfPointer | LIVE | L | L | broker_frame.py:74, :423 | Pointer "(see 💰 Account → Net capital check)" unconditional; app.py:47186 shows the reason on Account itself. |
| 350 | AccountUntimedWording | LIVE | L | L | account_leverage.py:286-302 ("as already spent"); app.py:47292 | Account sentence not reworded; S6 card commit (aed5c2fd) only changed the BUY confirm card. |
| 351 | UnmeasuredPointerDangles | LIVE | L | L | account_leverage.py:346-348 | Still "see the 📐 line on 🏠 Home" when why is the generic reason. Same fix family as UnmeasuredCacheDropsWhy. |
| 352 | StaleLeverageComments | LIVE | L | L | leverage_limits.py:72-73; hold_reasons.py:242-246; broker_frame_view.py:7 | Comments still describe the pre-7f7ab221 split. |
| 353 | MirrorTabTrimAdvice | LIVE | M | M | app.py:58723, :58751, :58502 | Both "trim" Next-step lines and the "Awareness only" header still present. |
| 354 | AddUnverifiedActSell | LIVE | L | L | buy_decision.py:660-662 (caption only, add view kept) | Add view still shows with a grey caption when sells_checked is not True; no fail-closed. |
| 355 | ClusterExceptionReadsEmpty | LIVE | L | L | portfolio_intelligence.py:144-145; cluster_add_gate.py:103 | `except Exception: return []` unchanged; G-25 still fails open on a crash. |
| 356 | AiInsightsUnreadJournalNoThesis | LIVE | L | L | app.py:53698 (`not trades_df.empty` guard), :54010 | Empty lenient frame still falls to the generic no-thesis caption. |
| 357 | CronLaneCacheNoOfflineCheck | LIVE | L | L | headless_alert_engine.py:1829-1833; watchlist_card.py:134-155 | lane_read has no is_offline_brief / budget-state check (grep: none in cron path). |
| 358 | BehindGuardPcNotRolled | LIVE | M | M | behind_close_guard.py:117-160 (no last_close arg, no pc_not_rolled) | Trigger-driven (a log showing basis=official_close, or next G-36 change); defect still present. |
| 359 | EtfPickRrNoPriceData | UNSURE | H | M | daily_briefing.py:2786 (`_g32_pick_src.setdefault(_et, (_ebundle, price, stop))`, since 67992f43, 2026-10-23); g32_shadow.py:28-46 | Row's premise (ETF picks have no source entry) is false at HEAD. Whether an ETF bundle carries targets.base unverified; a missing target would show "a price, target or stop was missing", not "no price data". |
| 360 | EcPlaybookFramePreTrade | PARTLY | H | M | app.py:52117-52122 (no staleness withhold on playbook); macro_playbook.py:434-440 (Add now a pointer, 0dfdfdba) | "Add" second voice gone. PROTECT/WATCH on pre-trade weights still unguarded, banner only; no buy leg left, so M. |
| 361 | PickLineSilentDrop | LIVE | L | L | pick_order.py:69-101; notify.py:1285-1291, :1834-1837; watchlist_lane_view.py:35, :124-128; headless_alert_engine.py:3121 | All legs still present; the card prints no size/line but no reason, and NOT_SIZED_NO_PRICE overstates. |
| 362 | PullbackStopBesideNoSize | LIVE | L | L | notify.py:1527-1546 | Stop line built regardless of size_str. |
| 363 | MarkdownTildePairRule | LIVE | L | L | scripts/check_antipatterns.py (no TILDE rule found) | No MARKDOWN_TILDE_PAIR class exists. |
| 364 | EmailedStampAfterTrade | LIVE | H | H | group_restamp.py:39 (`_KEYS` new_picks/add_positions); app.py:4010-4030 (no alloc alignment); page_sizing.py:199 only | Chunk 3 (27e44003) is committed, so the "build after chunk 3" trigger has fired. Home republish still unaligned. |
| 365 | ReservedSizeGroupBand | LIVE | H | H | daily_budget.py:632-643 | BUDGET_RESERVED returned before any room read; planner and owner call still pending. |
| 366 | PseudoWorstRiderSaysEmailed | LIVE | M | M | hold_reasons.py:347-349; budget_view.py:1403-1424 | Rider still keyed only on ctx["worst"], not on which dollars bound the room. |
| 367 | GroupHeldPickAfterSell | LIVE | L | L | group_restamp.py:20-32 | Restamp never moves items between lists; fails safe. |
| 368 | PullbackLimitBelowMarket | LIVE | L | L | intraday_entry.py:144-195 (no live vs entry_hi compare); pick_order.py:152-153 | Dip is open-based only; "at $hi or less" can sit below live price. |
| 369 | StaleRowRiderOverstates | LIVE | M | M | cluster_watch.py:49; page_sizing.py:228-235; cap_room.py:546-550 | Rider text unchanged; stale rows charged to the unknown pool. Sibling of PseudoWorstRiderSaysEmailed. |
| 370 | UntimedFillDoubleCounted | WAITING | H | H | sync_timing.py:74-102 (UNKNOWN kept); no `broker_filled_at` anywhere; engine `2c676b5e`, card aed5c2fd | Engine and card legs done. Only option D (pre-registered read after the 12-29 11:15 sync) is open and parked. |
| 371 | CashFloorOnLiveCash | WAITING | L | L | cash_as_of.py:105; constants.py SNAPTRADE_HOLDINGS_REFRESH_STALE_HOURS | `waits:` the first floored read (stamp over 36 h); no planner before. |
| 372 | UntimedNoteHandCashNoun | LIVE | L | L | sync_timing.py:129-133 | Note hardcodes "Robinhood's {sync} sync" for hand-typed cash records. |
| 373 | SnapshotRepairRawCutoff | LIVE | M | M | account_snapshot_repair.py:197-202 | `_cutoff_ok` still raw `t["ts"] <= cash_as_of_ts`, ignoring time kind. |
| 374 | JournalBuyNoteSilentOnBear | LIVE | L | L | redeploy_buy_check.py:254-265; daily_briefing.py:1626-1635 (bear path `entry_hold: None`) | Bear-tone hold still unstated on the Journal BUY confirm. |
| 375 | HealthBetaShareLiterals | LIVE | L | L | portfolio_health.py:263-269 (85/55/20/65, 60/40, 25/12) | Literals still in place; CONCENTRATION_HIGHBETA_SHARE_WARN (constants.py:226) not yet retired. |
| 376 | SummaryRiskPostureNoDecision | LIVE | L | L | app.py:21340-21356 (label + summary only when posture present) | Card still states label/summary with no decision. |
| 377 | AccountCashUnknownSentenceUnused | LIVE | L | L | sync_timing.py:506 def; no app.py caller (test_fill_time_typed_consumers.py:696 asserts absence; 7f7ab221 replaced it with account_leverage.untimed_sentence) | Part (b) already landed in 7f7ab221, so the `waits:` trigger HAS fired. Helper, its tests (:422-452) and the pin can now be deleted (gate file: review). |
| 378 | UntimedLeverageSecondFigure | WAITING | H | H | no second-figure code in tree | Owner Q2: no second figure unless an untimed buy flips a leverage hold again. |
| 379 | TypedMinuteTieAtCut | LIVE | L | L | sync_timing.py:86 (strict `ts > sync`) | Tie at the sync minute still reads BEFORE for a typed fill. |
| 380 | EtfPickStampDropAfterTrade | LIVE | H | H | app.py:4014-4018 (`_grow_composites` only); group_restamp.py:118-137; group_cap_surfaces.candidate_bundles used only at app.py:3880 | Committed at HEAD, not just the working tree: ETF pick loses its stamp and size after a trade. |
| 381 | F255NetNoLag | LIVE | M | H | app.py:3586-3593; app.py:8191-8200 `_beta_card_called`; daily_budget.py:376-377 | Journal net still unlagged for F-255 cap and the "called" branch. It loosens a buy cap with no warning in the unsafe direction, so I rate H. |
| 382 | RiskRegimeCashMix | LIVE | M | M | app.py:25090, :25102 (regime cash line); app.py ~26380 shock replay | Both sites still mix today's journal value with synced cash. |
| 383 | WatchlistHeldSetIgnoresBroker | LIVE | M | M | headless_alert_engine.py:2041-2044 (holdings only); broker snapshot read at :2578 for budget only | Held set not unioned with the broker snapshot. No Sev kind tag beyond the cell. |
| 384 | GrowVetoUnledgered | LIVE | M | M | self_track_record.py:512, :544 (caption says Grow holds outside Watchlist aren't counted) | No capture basis for a Grow hold outside the Watchlist. |
| 385 | EnterNowPageWriterUntagged | LIVE | M | M | app.py:36006-36009 (build_enter_now_rows with no lane_calls) | Page still writes untagged rows; A1 not built. |
| 386 | EmailCallUpgradeNoSend | LIVE | M | M | headless_alert_engine.py:2514-2517 (upgrades every `_lane_calls` ticker, not only new_entries) | Dormant EDT leg, but the after-close --force leg is live now. Due before 2027-03-14 (H then). |

### Batch 4 agent flags

- **Counts:** LIVE 41, PARTLY 5, WAITING 7, UNSURE 1, FIXED 0, DUPLICATE 0, MOOT 0 (54 rows, lines 333 to 386).
- **AccountCashUnknownSentenceUnused (377):** its `waits:` trigger already fired. 7f7ab221 removed the only app.py caller (test_fill_time_typed_consumers.py:696 asserts it). The helper at sync_timing.py:506, its tests and the pin can be deleted now. Gate file, so reviewer.
- **F255NetNoLag (381):** I rate it H, not M. A buy logged after the sync raises gross without the debit, so net capital reads high and a buy cap loosens silently; the planner left the re-tag to the lead.
- **EmailedStampAfterTrade (364):** its "build after GroupReReadAfterTrade chunk 3" trigger has fired. Chunk 3 (27e44003) is in HEAD (app.py:4010-4030, group_restamp wired). Same file region as EtfPickStampDropAfterTrade (380); build both in one planner round.
- **EtfPickStampDropAfterTrade (380):** the register says it was checked "in the working tree"; I confirmed the same code at HEAD (app.py:4014-4018).
- **EtfPickRrNoPriceData (359), UNSURE:** `_g32_pick_src.setdefault(...)` for ETF picks exists at daily_briefing.py:2786 since 2026-10-23, so the row's mechanism ("ETF picks have no entry") looks wrong at HEAD. The known-defect test (tests/test_b4_email_rr_line.py:150) feeds a hand-built `no_bundle` dict, so it proves nothing about real ETF picks. Needs a read-only probe of a real ETF pick's `entry_rr` (state/why). If it reads `ok` or `missing_input`, close or reword the row.
- **EcPlaybookFramePreTrade (360):** the "Add" second voice is gone (macro_playbook.py:434-440, 0dfdfdba; now a pointer to 📈 Analysis). Remaining leg is stale-frame PROTECT/WATCH on a figure surface with a banner, so I would drop H to M.
- **ClusterWeightUncapped (340):** hard cap C1-C5d and C5c-3 shipped; only C6 (Journal BUY preview line) is open, and it is display. Suggest L, or splitting C6 into its own row and closing this one.
- **WithheldScoreAsZeroTriage (343):** 7 of 8 listed app.py sites are gone and the module deciders guard on Score Available / score_raw. Probably closable after one triage pass over daily_briefing.py:865, :1506, :1522, :2945 (all fail closed).
- **Merge candidates:** UnmeasuredPointerDangles (351) with UnmeasuredCacheDropsWhy (347) (same fix, the row says so); PseudoWorstRiderSaysEmailed (366) with StaleRowRiderOverstates (369) (one rider, two wrong causes; same carry-the-cause fix across hold_reasons.py:347 and cluster_watch.py:49).
- **Untagged in the status cell:** WatchlistHeldSetIgnoresBroker (383), GrowVetoUnledgered (384), EnterNowPageWriterUntagged (385), EmailCallUpgradeNoSend (386) carry their Sev inside the bug text, not in a status cell; AccountGrowthMixedCash (346) the same. The "sev_now" column is the rating, and sev_tagged shows the in-text tag.
- **RiskCalledReasonRepeats (348):** the row's proposed fix (case-normalised equal) would not work; the two strings differ by the word "is". Compare against `budget_view._CALLED_WHY` or drop the reason on the called branch.
- **Uncommitted work:** the working tree touches notify.py, watchlist_lane_view.py, morning_email.py and app.py; I did not judge any row from it.

## Batch 5

| line | id | verdict | sev_tagged | sev_now | evidence | note |
|---|---|---|---|---|---|---|
| 387 | FirmCapNameRepeatsDaily | LIVE | M | M | watchlist_lane_call.py:prior_called (`buy` with no allocation -> not_called, "no size"); headless_alert_engine.py:~2486 capture tags every gate-clear name `buy` | Firm-cap name never allocated, so new daily. Email card fix is uncommitted in working tree; option 1 (card kind into email_call) unbuilt. |
| 388 | UnsizedBuyGradedAsCall | LIVE | M | M | entry_call_action.py:~168-180 `entry_call_grade`: tag `buy` -> call, no allocation check; headless_alert_engine.py:~2486 | Grading leg open; next-day leg fixed (450e2c22). Same fix as FirmCapNameRepeatsDaily option 1: merge candidate. |
| 389 | EmailFailNotCalledSeen | LIVE | L | L | headless_alert_engine.py:~2480-2520 capture + email_call UPDATE run before email build/send | Capture precedes email build and send; a crash or send failure leaves a `buy` tag no email carried. |
| 390 | AllocWriteFailResized | MOOT | L | L | headless_alert_engine.py:~3162-3182 `save_failed` path still present; row text: accepted under owner G2 (a) | Code behaves as described but the owner accepted it (G2 a); no fix planned. Close as accepted. |
| 391 | CaptureHeldPreOpenBuy | WAITING | L | L | self_track_record.classify_buys uses entry_call_grade (self_track_record.py:340) | Accepted known limit; trigger is the OverrideStarterSize read, when pre-09:45 BUYs get counted. |
| 392 | EnterNowTagEdgeMap | LIVE | L | L | predictive_analytics.py:28 `ACTIONABLE_REC_TYPES` includes enter_now; no `not_entry_call_reason` use in predictive_analytics or recommendations_history | Held / not-called / grow-held captures still count as engine calls in the F-178 edge map and History acted/missed view. |
| 393 | GrowNoOrderSizedVoices | LIVE | L | L | entry_day_view.py:86 `_is_sized` (shares>0 only) vs :305 `_has_order`; budget_view.py:777-808 `risk_footer` counts any shares>0 | Card line fixed by 6383ff94; day_state, banner, risk_footer still count an order-less pick as sized. Data-fault path only. |
| 399 | AnalysisDecisionRepeat | LIVE | L | L | app.py:33441-33449 `analysis_plan_note` warning inside Trade Plan; act_sell_mention.py:273 only suppresses via `covered` | Same decision line still repeats in a second tone (Trade Plan plus decision box / header caption). |
| 400 | CalledVerdictTwoSources | LIVE | L | L | app.py:8191 `_beta_card_called` (resolve_basis on last cash entry) vs app.py:13932 Home `_db_bud_cache.state == "called"` | Two "called" verdicts still; waits on LeverageLimits B design. |
| 401 | AfterMyRulesDiagnosticOnly | LIVE | L | L | app.py:25893 "Diagnostic only: it issues no recommendation and changes nothing." | Disclaimer sentence still the opening caption of 🧯 After My Rules Fire. |
| 402 | DrillDownSellCaptionSaysComposite | LIVE | L | L | app.py:27876-27880 caption "Current signal ... pre-fills ..." gated on `_ps_sb["show"] or _ps_ab["show"]` | Sell button case still shows composite label plus pre-fill clause. |
| 403 | PriceScenariosAnalystBase | LIVE | L | L | app.py:33760 and :34167 "Price Scenarios" chart; :34202-34210 R:R quality label "⚠️ Marginal" in legend | Scenarios (Base from analyst target) and R:R quality label still on 📈 Analysis Trade Plan. |
| 404 | DebriefPlanVsRealityRerunCaption | LIVE | L | L | app.py:19042-19043 "A Go signal here doesn't mean it still holds now ... Always re-run Analysis before acting" | Disclaimer caption still on Plan vs Reality. |
| 405 | HeldAddBudgetSourceSplit | LIVE | L | H | buy_decision.py:525/684 `_budget_gate` (Home cache) vs app.py:32299 `_an_bplan` + :32406-32431 add box | Two budget sources for a held add remain. Buy-side; trend hold lifted 12-28, so no longer moot: H per tripwire (i). Rare (producer fail). |
| 406 | RiskOffOneDayWording | LIVE | L | L | entry_eligibility.py:271, :1155-1159; gate_ledger.py:326; notify.py:1764 | "risk-off" still names a one-day -0.5% S&P move; daily_briefing site gone (c2ab8ea2). Sites shifted a few lines. |
| 407 | PullbackNavPathStale | LIVE | L | L | app.py:14204 and :14211 "Full breakdown: Risk &amp; Portfolio → Stress Testing." | Both strings unchanged; page path does not exist. |
| 408 | RrTooltipSecondBar | LIVE | L | L | app.py:1193-1202 `_tip("R:R Ratio")` has "2:1 Minimum professional standard" and "Institutional ... R:R ≥ 2.5:1" | Tooltip still gives its own bars beside RR_ENTRY_MIN. |
| 409 | RrLaneMissesHeldGrowPicks | PARTLY | L | L | budget_view.py:504-508 `grow_tickers` = sized `cands` only (no trend_held_picks / group_held_picks); entry_rr_hold.py:152 `in_lane` | Trend-held leg dormant (hold lifted 12-28, bucket empty). Group-held Grow pick still reads out-of-lane for the R:R / stretch legs. |
| 410 | TuneupSellNotDecided | PARTLY | M | L | Header / footer "not time-sensitive" / "not on the clock" gone from app.py; tuneup_decision.py:182 `decide`; risk_advisor.py:547 beta tip text; constants.py:116 REGIME_BETA_CEILING still present | Core defect fixed (A4 C1/C1R/C2/C3: 6894ce52, f6f24deb, 1599b1e9, 547348c8). Left: C4 (retire Regime beta leg), C5 tidy, advisor tip prose. Residual is wording. |
| 411 | ConcTrimSkippedUnderDemotedBreach | UNSURE | M | M | daily_briefing.py:4965 `concentration_trim.review_items(full_exit=...)`; :5625-5690 `_breach_alternate_pass` reruns `_review_list` with act_alt | Alternate pass seems to rebuild the conc trim for a breached name, so a recovery may restore it. Could not confirm end to end (no test found). Lean FIXED; needs a test. |
| 412 | PlaybookCeilingTrimOutsideAct | LIVE | M | M | earnings_advisor.py:388-406 `elif weight > SINGLE_NAME_TRIM_TRIGGER`: REDUCE/HIGH with own "Trim to ≈15%: sell N shares" | Playbook still sizes its own >18% sale; no single_name_decision relay in earnings_advisor.py. |
| 413 | G09DriftHoldNoTrim | LIVE | H | H | daily_briefing.py:1204 `_drift_trim_set`, :1462 `return "G-09"` | G-09 still holds adds on drift-overweight names with no Rebalancer sale behind it. Costs buys; planner pass pending. |
| 414 | SingleNameWatchCloseGap | LIVE | L | L | single_name_decision.py:143 `decide` has no `watch_close` parameter (signals_card_decision.py:77 does) | Tune-up / Risk Analysis / Rebalancer cards still blind to a watch-the-close exit; fails closed. |
| 415 | SingleNameCoverMasksMissingConcTrim | LIVE | L | L | single_name_decision.py:~168-178 cover entry returns before concentration_trim.decide; no size check | Any cover entry still reads as the sale on a name above 18%. |
| 416 | RebalancerTrimLabels | LIVE | L | L | app.py:39067 "Rebalancer Trim"; app.py:45719 "Rebalancer Trim (oversized + profitable)" | Labels unchanged. |
| 417 | RebalancerAddSideLiterals | LIVE | L | L | app.py:28707 `_ad_exp = _ad["urgency"] >= 40 or ...` | Literal 40 still decided in app.py. |
| 418 | WithheldNoticeFundExample | LIVE | L | L | util.py:332 and :441 "(e.g. funds/ETFs)" | Notice still gives the fund example for any withheld score. |
| 419 | SignalsChecklistNudges | LIVE | L | L | app.py:22943, :22945, :22985, :23002, :23008 | All five editorial tails still present. |
| 420 | BetaHeldBesideOtherSale | LIVE | L | L | tuneup_decision.py:222-225 `held` branch returns RISK_OFF_HELD_TEXT before the cover check at :226+ | Held-pace line still chosen from risk-off pace alone. |
| 421 | ReportDayMaybeAboveTrigger | LIVE | L | L | concentration_trim.py:70-72 `in_earnings_window` -> "in_window" with no MAYBE handling | No size decision on a MAYBE report day above 18%; no "15% trim stands" statement. |
| 422 | UnpricedWeightInflatesTrims | LIVE | L | L | concentration_trim.py (no unpriced_share use); unpriced_share referenced only in headless_alert_engine, app.py, beta_read_cause, redeploy_buy_check | Conc trim sizes off the priced-only weight with no unpriced check. |
| 423 | ConcTrimCaptureGaps | LIVE | L | L | rec_events_capture.py:216-235 docstring "Known gaps" (no full-exit view, no now_et) | Gaps (1) and (4) confirmed in code; (2), (3) not re-traced. |
| 424 | BetaProblemGapVsTarget | LIVE | M | M | risk_advisor.py:464-469 "$X of unnecessary extra loss ... gap widens to $Y"; loss_10 / loss_20 are (beta - target) based | Displayed figures still disagree with the index-fund sentence; "unnecessary" still there. |
| 425 | WhyThisMattersLensSiblings | PARTLY | L | L | app.py "Why this matters" expanders now 10 (9030, 28915, 28938, 29180, 29217, 36801, 40232, 52036, 52096, ...) vs 12 listed | At least two of the listed expanders are gone; ten remain (36801 watchlist now buy-card only). |
| 426 | ReadinessCaptionDisclaims | LIVE | L | L | app.py:36526-36528 "Readiness (0–100) = ... Display and sort only; it doesn't change the call." | Disclaimer caption unchanged. |
| 427 | EmailUnsizedReadyOpenNow | LIVE | H | H | notify.py:1773-1774 "✅ READY TO ENTER"; watchlist_advisor.py:908-911 "open the position today" | Live at HEAD. Uncommitted fix in working tree (NOT A BUY AT 9:45 AM cards, watchlist_card_call.py, test_email_unsized_card.py). |
| 428 | HeldCardGoPill | LIVE | M | M | entry_day_view.py:433 `verdict_label` from `verdict_reconciled` label for a held card | Held card still carries the Go label. Dormant while trend hold is lifted. Overlaps GrowHeldCardVerdictLabel (not in this batch). |
| 429 | NewlyReadyOverclaim | PARTLY | L | L | notify.py:1341 HEAD header "NEWLY READY TO ENTER"; morning_email.py:279/293 "Still Ready since yesterday" | Header leg: uncommitted fix in working tree (neutral "FROM YOUR WATCHLIST"). Still Ready line still overclaims. |
| 430 | DebriefPerNameUnknownMasks | LIVE | L | L | entry_call_action.py:~475-480 `per_name` precedence acted > still_open > unknown > not_acted | Unknown still outranks not_acted. |
| 431 | TooltipBandLiterals | LIVE | L | L | app.py:1120 "> 1.5 → Excellent", :1129 Sortino "> 2.0 → Excellent" | Literal bands still in shared tooltips. |
| 432 | RiskBannerOrphan | LIVE | L | L | risk_banner.py:28 only caller is tests/test_risk_banner.py; constants.py:70 PORTFOLIO_SHARPE_WEAK_MAX read only by risk_banner | Module has no production caller; constants.py comment (:65) still says the banner reads it. |
| 433 | RiskCardSecondActRead | LIVE | L | L | app.py:8227 `_ra_beta_card_view` calls `_verified_act_today_read()`; app.py:23843 hoists `_ra_read` | Second read still there. |
| 434 | SharpeHoldLineDroppedUnchecked | LIVE | L | L | risk_card_decision.py:~213-250 hold_line only in act_sells / no_sale returns | Unread / unchecked states return no hold line. |
| 435 | SharpeZeroShortHistory | LIVE | L | L | risk.py:331-338 `sharpe_ratio` returns 0.0 on NaN / ~0 std | Still returns 0.0, not None. Buy-kind L kept (short history is a new-name edge); see Flags. |
| 436 | BetaRootCauseBareHeading | LIVE | L | L | app.py:24864-24866 `_rtype == "beta" or ...` always draws "Root Cause"; :24870 draws body only if `_rbv["root_cause"]` | Heading drawn with nothing under it when root_cause is None. |
| 437 | SummaryRiderOnWatchRow | LIVE | L | L | app.py:20929 `summary_row_rider(_sm_read, _rt)` per ticker, no `_bk != "WATCH"` guard | WATCH row beside a floor TRIM still gets the rider. |
| 438 | ThesisSkipCaptionOfflineReason | LIVE | L | L | app.py:22013-22014 caption unchanged | Wording not tied to the book state. |
| 439 | SummaryReDecidedBreachTwoVoices | LIVE | L | L | stale_withhold.py reduce_read withholds touched names (not changed) | Two voices on a re-decided breach not touched since logging. |
| 440 | CriticalNewsStopPointerDangles | LIVE | L | L | news_card_text.py:30,118-126 STOP_CARD_POINTER added at build; no reference in stale_withhold.py | Pointer is never dropped when its stop card is withheld. |
| 441 | SummaryWithheldCountRaw | LIVE | L | L | stale_withhold.py:690 `n_withheld=len(withheld)`; :983 line uses it | Count still raw. |
| 442 | SignalsTrimCardFloorNoButton | LIVE | L | L | stale_withhold.py relay_input case D and app.py `card_tag` use unchanged | Not re-fixed since logging. |
| 443 | SignalsTickerlessAlertsSoldName | LIVE | L | L | portfolio.py:~960-1020 earnings / revisions alerts built with level, category, msg only (no ticker key) | Alerts still tickerless, so never withheld. |
| 444 | SignalsCardTriggerPreTrade | LIVE | L | L | app.py Signals card body is Home's build; no change found | Not re-fixed since logging. |
| 445 | SignalsKeptBreachAlertOldGap | LIVE | L | L | stale_withhold.py `signals_page` keeps breach alerts as built | Gap % still from Home. |
| 446 | SignalsWithheldAlertCountUnrendered | LIVE | L | L | stale_withhold.py:1311-1349 computes `n_alerts_withheld`; no reference in app.py | Field still never rendered. |
| 447 | SignalsSurfaceMissesPortRisk | LIVE | L | L | coord_freshness.py:611-619 "aa" tuple lacks `_port_risk_cache` ("ra", "ph", "an" have it) | Missing still. |
| 448 | JournalSnapshotPreTradeContext | LIVE | L | L | app.py:39569-39580 `st.session_state.get("_port_risk_cache") or {}` into `build_snapshot` with no book-state check | Also a baselined `or {}` read; no CURRENT check. |
| 449 | DrillDownConditionalUnrelayed | LIVE | L | L | analysis_verdict_line.py:136 `sell_button(ticker, cover, ...)` has no conditional input | Conditional Act Today calls not relayed on drill-down, Analysis, Playbook. |
| 450 | NewsAlertActTodayTag | LIVE | L | L | app.py:28184 `_al_tag = "🔴 Act Today" if _al["alert_level"] == "critical"` | Unchanged. |
| 451 | RebalancerRiskOfflineDisclaimer | LIVE | L | L | app.py:28434-28437 "⚠️ Risk Advisor cross-check unavailable this session ..." | Unchanged. |
| 452 | PortfolioTaxHarvestAfterTrade | LIVE | L | L | app.py:28986 `_pa_tab_tax` block: no stale_withhold / frame-currency check | Harvest rows still from the enriched frame with no after-trade withhold. |
| 453 | SellPerActStaleContext | LIVE | L | L | analysis_verdict_line.py:181 `sell_signal_context` falls back to BRIEF_TRIM_LABEL when reduce_fresh false | Unchanged. |
| 454 | OppTouchedExitShownAsSignal | LIVE | L | L | stale_withhold.py `opp_reduce` returns `reduce_view` names only | No "sells" hold-out for a touched exit. |
| 455 | OppUnreadReasonOffline | FIXED | L | L | stale_withhold.py `reduce_view`: UNREAD branch now before `isinstance(reduce_calls, dict)`; commit 166d258c (A6 C10b review fix) | Unread book now reads the unread text with refresh, not the offline line. Row never moved. |
| 456 | A6C6Residuals | PARTLY | L | L | rebalancer.py:443 `grow_call_text = add_withheld` (item 4); stale_withhold.py docstring lists Parts 1-8 (item 5 done) | Item 5 done; items 1-4 still open. |
| 457 | HeldAddTwoNoAddReasons | LIVE | L | L | sizing_path.py:590 "➕ Add — paused in Grow Today today"; stale_withhold.py:1514 `_ADD_HELD_CAPTION` used only for a withheld read | Pointer-to-hold wording only on withheld reads. Buy-adjacent wording; related to HeldAddBudgetSourceSplit. |
| 458 | AnalysisHeldCountPreTrade | LIVE | L | L | app.py:33428 "Already held: N shares" raw from `_sa_holding`; only breach banner uses `frame_shares_ok` (:33274) | Unchanged. |
| 459 | StaleFrameSoldBreach | LIVE | L | L | app.py:33292 breach directive and :33326 G-18 capture; no `sold` set skip | Not re-fixed. |
| 460 | A6C7Residuals | LIVE | L | L | stale_withhold.py UNKNOWN_SHARES in use (app.py:33292); no neutral label | All four small items still open. |
| 461 | PlaybookRelayMaybeTailAfterTrade | LIVE | L | L | sell_signal_trim.py:586, :668 `_RELAY_MAYBE_TAIL` still appended on MAYBE | Row says fix with RelayMaybeTailNoClause (register line 176, other batch): merge candidate. |
| 462 | A6C8Residuals | LIVE | L | L | app.py ~7489 nav badge counts raw playbook; stale_withhold.playbook_card unchanged | Eight small items; none verified fixed. |
| 463 | MacroHoldAfterSectorEdit | WAITING | L | L | stale_withhold.py:1896 `_GROW_MARKET_BUCKETS` includes macro_blocked_picks | Row says fix only if a sector edit ever precedes a Journal BUY in a macro week; no such event. |
| 464 | JournalPreOpenHoldAfterOpen | LIVE | L | L | stale_withhold.py `journal_buy_note` :~59 pre_open hold read from the memo phase, not the clock | No clock re-check at the confirm. |
| 465 | JournalNoteBackdatedBuyToday | LIVE | L | L | stale_withhold.py `journal_buy_note(..., today=...)` takes only today; no trade-date input | Backdated BUY still gets today's holds. |
| 466 | JournalBuyConfirmNoCall | WAITING | L | L | owner OQ4 2026-12-24: stating a call on every confirm is a new decision surface | Planner first if picked up; no trigger yet. |
| 467 | BudgetPlanPreTradeGrowList | PARTLY | L | L | group_restamp.py:120 `restamp`; commits 618788fe, 27e44003, 89fa9486 | Group under-charge fixed. Residual: trade from another device / `save_trade` ok but `save_holdings` fails. |
| 468 | WatchlistProviderLabelInstruction | LIVE | L | L | watchlist_advisor.py:335-350 and :682 "Add this ticker to the curated sector map ..." | Unchanged. |
| 469 | SummaryReduceScopeWordsDropped | LIVE | L | L | stale_withhold.py `summary_reduce_line`: returns None whenever strip stated and rv not CURRENT; no `n_kept == 0` condition | Scope words still dropped; no kept-calls test. |
| 470 | SummaryZone4LeftoverWording | LIVE | L | L | app.py:21427 "Fragility dial not computed — open 🔗 Risk Analysis." | At least the dial text remains. |
| 471 | SummaryGreenLineSecondSource | LIVE | L | L | home_currency.py:343 `_SUMMARY_STALE_LINE`, :347 `summary_green_line`, :367 `diversification_green_line` | Own sentences still there; mostly unreachable. |
| 472 | RaSingleNameNoRelayAfterTrade | LIVE | L | L | risk_card_decision.py (no `decide_card_read`; `decide_card(... unread)` reads "No single-name decision") | Parity gap with Rebalancer relay unchanged. |
| 473 | DockClauseCopy | LIVE | L | L | home_dock_digest.py:279-282 `_KEPT_BODY` / `_NOKEPT_BODY` / `_EARLIER_BODY` | Third copy of the clauses still present. |
| 474 | JudgeOverallLineMissesPortfolioVeto | LIVE | M | M | judgment_synthesis.py:237-258 `_build_overall_line` ignores portfolio_result veto | Still reads "No contradictions or protective overrides" with a portfolio veto. 470768f3 left it (logged as sibling). |
| 475 | HoldingsUnreadReadsUnread | LIVE | L | L | stale_withhold.py `unread_reason` returns only changed / unread; :2012 banner has its own holdings text | Per-card lines still say "hasn't checked" when holdings failed to read. |
| 476 | CaptionTierFiguresNotWithheld | LIVE | L | L | Interim by master approval (A6 OQ1); no surface converted found | Convert surface by surface; open. |
| 477 | RaPlanFactsPreTrade | LIVE | L | L | 470768f3 withheld only the sector card's facts | Other card titles / HIGH count still pre-trade. |
| 478 | JudgeDecompositionPreTrade | LIVE | L | L | 470768f3 withheld only the overall line | Decomposition still Home's pre-trade capture. |
| 479 | SummaryJudgeCauseTwice | LIVE | L | L | ab5e137d banner + page strip both state the cause | Accepted for now; unchanged. |
| 480 | VerifiedActReadThrice | LIVE | L | L | app.py:2910, :8002, :7576 etc.; :7907 `_verified_act_today_read` not memoized | Up to three reads per non-Home page. |
| 481 | OutageStampNoDate | LIVE | L | L | app.py:4217 and :9788 `strftime("%I:%M %p")`; cleared at :4258 / :9848 only on good rebuild | Bare time with no date still persists. |

### Batch 5 agent flags

- **Uncommitted working-tree fixes** (judged at HEAD as LIVE/PARTLY): EmailUnsizedReadyOpenNow (427, H, notify.py + watchlist_card_call.py + tests/test_email_unsized_card.py), NewlyReadyOverclaim header leg (429, "FROM YOUR WATCHLIST" in notify.py). Both move to FIXED/closed when lane B commits.
- **Merge candidates**: FirmCapNameRepeatsDaily (387) and UnsizedBuyGradedAsCall (388) share one fix (write the card kind into `email_call` after sizing). PlaybookRelayMaybeTailAfterTrade (461) says "fix with RelayMaybeTailNoClause" (line 176, other batch). HeldCardGoPill (428) overlaps GrowHeldCardVerdictLabel (other batch). HeldAddTwoNoAddReasons (457) overlaps HeldAddBudgetSourceSplit (405).
- **Severity change proposed**: HeldAddBudgetSourceSplit (405) L -> H (buy-side, was "M, H when (i) fires"; the trend hold lifted 12-28, so the "moot while the trend hold holds every add" excuse no longer applies). UnsizedBuyGradedAsCall (388) is tagged M history; it corrupts the grading the OverrideStarterSize read relies on, so consider H. TuneupSellNotDecided (410) M -> L (core defect fixed; only C4/C5 tidy and advisor tip prose remain; consider splitting the residual into its own L row).
- **Buy-kind L rows** still tagged L though the register's tripwire (i) says every `buy` row is H: EmailFailNotCalledSeen (389), AllocWriteFailResized (390), GrowNoOrderSizedVoices (393), SharpeZeroShortHistory (435), JournalBuyConfirmNoCall (466). I kept them L (edge or accepted paths); the lead should decide whether the blanket rule overrides that.
- **UNSURE**: ConcTrimSkippedUnderDemotedBreach (411). The BriefBreachRestore alternate pass (`daily_briefing._breach_alternate_pass`, :5625-5690) reruns `_review_list` with the breach skipped, which runs section 2b (`concentration_trim.review_items`, :4965), and `breach_recovery.alternates_for` copies any review item for T. It looks restored on recovery, but I found no test; a quick targeted test would settle it (not run: no pytest).
- **MOOT by owner acceptance**: AllocWriteFailResized (390) rests on the row's own "Accepted under owner G2 (a)"; the code is unchanged. Close as accepted if the lead agrees.
- **FIXED, never moved**: OppUnreadReasonOffline (455), fixed by 166d258c (A6 C10b review fix).
- No row looks like a C.

## Batch 6

| line | id | verdict | sev_tagged | sev_now | evidence | note |
|---|---|---|---|---|---|---|
| 482 | BannerFrameCheckRaises | LIVE | L | L | app.py:7836-7845 `_holdings_pairs_sig` float(Shares) no try; :2816-2835, :7870 | No fail-closed wrap; junk string Shares raises. Residual of closed A6 C11a (register 834). |
| 483 | DeRiskUnreadYourself | LIVE | M | M | risk_off_check.py:40 `_ADVICE`, used :80,:98,:105,:112,:126,:184; benchmark_age.py:153-155 | Both "yourself" tails still present; owner-approved batch 1b, unbuilt. |
| 484 | WatchlistActionableAgain | PARTLY | L | L | app.py:36173-36191 (caption now "back at or near their entry", `618788fe`) | Word "actionable" gone; count still includes NEAR_ENTRY and names a shared entry check holds. |
| 485 | CompareEntryZoneNonBuy | LIVE | L | L | comparison.py:330-333 | Zone printed whenever entry_lo/hi exist, any verdict. |
| 486 | HeldSellConditionalTrim | LIVE | L | L | buy_decision.py:423-464 (no conditional read); act_sell_cover.py:283 | Held Sell still says "Act Today doesn't sell T" beside a conditional trim. |
| 487 | ExportBriefHeldAddZone | LIVE | L | L | app.py:35669 (`Buy N @ lo-hi`, no show_entry_zone/held test) | Export prints zone for a held add when ps exists. |
| 488 | ScorecardStopNotHeld | LIVE | L | L | app.py:32596-32597 display_stop for every row | Stop column still shown for not-held non-buy rows; Position column fixed (:32549-32555). |
| 489 | NewsWatchTierUnstated | LIVE | L | L | daily_briefing.py:5118, trigger text ~5143 | Card still lacks "not from a tier-1/2 source". Gate file. |
| 490 | SumPx | WAITING | L | L | stop_breach_text.py:45 `breach_why`, used daily_briefing.py:3742, headless_alert_engine.py:728; app.py has none | One builder in code; closes after live-check (live-checks.md:138). |
| 491 | SignalsStopRuleFolded | LIVE | L | L | signals_headline.py:110, :170-184 | Still credits "the stop rule"; logged shipped-log:155 as R10 residual. |
| 492 | ExitBoxHeaderWatchOnly | LIVE | L | L | notify.py:1231 | Header unconditional; items already amber "STOP - WATCH CLOSE". |
| 493 | ThesisBandLiterals | LIVE | L | L | daily_briefing.py:870-905 (RSI 40/60/70, mom 10/5/20; `.capitalize()`; `:.1f` branch) | Literals, "ideal entry zone" and capitalize() all remain. |
| 494 | WatchlistAdviceSiblings | LIVE | L | L | watchlist_advisor.py:577, :1111 (price alerts), :1228 (wait for one of) | All named advice copy still present. |
| 495 | WatchlistZoneEdgeCases | LIVE | L | L | watchlist_advisor.py:1005 (in_zone only), :1135-1175 NEAR/WAIT_ENTRY | All three edges unchanged. |
| 496 | JournalBuyNoteHeldStretch | LIVE | L | L | entry_eligibility.py:1011-1038 (ENTRY_HELD cached, no held-ticker filter) | Not traced to a live held-name card, but no filter exists. |
| 497 | CheckLivePriceLines | LIVE | M | M | behind_close_guard.py:333,335,393; protective_coverage.py:421-477; notify.py:387,447,1006,2016; watchlist_advisor.py:462,477,493 | Trim claim holds only for the notify sites named; notify:447 and :1006 still live in alert / buy renders. |
| 498 | ManualStopsLastGoodFallback | LIVE | M | M | app.py:9688 publishes None; no last-good copy anywhere | Banner/K2 hedge visible; planner first. |
| 499 | XcheckStraddleStop | LIVE | M | M | no xcheck read in act_today_view.py; DATA_XCHECK_LIVE_TOL_PCT only in price_dispute_hold/orchestrator/app:32682 | No withhold inside Act Today. Planner first. |
| 500 | PortfolioThesisSectorClaimBasis | LIVE | M | M | app.py:21925-21930 (groupby Weight (%) incl Other); portfolio_thesis.py:181 | Still rounded input incl "Other". |
| 501 | CheckBeforeActingEngineLines | LIVE | M | M | sell_check_notice.py:143,227,281; benchmark_age.py:232; macro_release.py:16; sell_card_owner.py:169; act_sell_mention.py:188; signal_reconciliation.py:239-260; earnings_date.py:493; app.py:17917,19043,23666,32492,52681,52987 | ~All sites remain; "before trusting this tile" no longer found (reworded). |
| 502 | RiskBannerSectorMoveStat | LIVE | L | L | app.py:23940-23944 | Stress sentence + "Awareness only" comment (:23952) present. |
| 503 | ScannerRotationBestPractice | LIVE | M | M | app.py:30183 | Sentence still there (two sibling "Best practice would" at :29908, :31205). |
| 504 | GrowHeldCardVerdictLabel | LIVE | M | M | entry_day_view.py:373-384; app.py:16200,16281-16282 | Label still appended. |
| 505 | HoldingsSignalLabelColumns | LIVE | M | M | app.py:27739-27769 (Signal col colored), :29695 hover, :8554/:8670 | All three site classes remain. |
| 506 | ResearchHeaderVerdictChip | LIVE | M | M | app.py:14406; quick_research.py:138,143 | Chip and Key Context Signal bullet remain. |
| 507 | AddBoxStrongBuyWording | LIVE | L | L | sizing_path.py:421 | Unchanged. |
| 508 | AnalysisStripHardcodedWeights | LIVE | L | L | app.py:32905-32907 | 25/35 literals remain. |
| 509 | ScannerTrendLabelOverclaim | LIVE | L | L | scanner.py:159-166; no display map in app.py | Label unchanged. |
| 510 | PlaybookHoldOrAddDefers | LIVE | M | M | earnings_advisor.py:501; app.py:9039 | Both deferring sentences present (macro_playbook.py:402,438,715 share the "For an add, check" wording). |
| 511 | PlaybookBuildFailSilent | LIVE | M | H? | app.py:8697-8723, no else after `if _playbook:` (next block :9090) | Failure only feeds nav badge; section vanishes. See Flags (decision surface, failed check reads clean). |
| 512 | CatalystDateSources | LIVE | H | H | app.py:6196 `_cached_catalyst_calendar` (FMP/yfinance) vs Home resolved date | Two sources still; no shared resolver wired to Radar. |
| 513 | CatalystCalendarFailReadsEmpty | LIVE | M | M | app.py:6196-6232 swallows excepts, returns rows (`[]`) | Failure reads "nothing to report". |
| 514 | WatchlistHeldNoAddRelay | LIVE | M | M | app.py:36337-36340 | Sends owner to Today's Brief. |
| 515 | WatchlistProviderSectorCaption | LIVE | M | M | watchlist_advisor.py:336, :348 | Unchanged. |
| 516 | AnalysisWithheldBesideMirror | LIVE | M | M | app.py:32429 | Unchanged. |
| 517 | AnalysisTargetSmallerEntry | LIVE | M | M | app.py:34224-34229 | Warning + caption branch both remain. |
| 518 | AnalysisSummaryNotFromReport | LIVE | M | M | app.py:35637 "Moderate Risk" | Constant label still printed. |
| 519 | ResearchPositionUnmasked | LIVE | L | L | quick_research.py:19-32 (no mask) | Unchanged. |
| 520 | ReportHeldChecksRepeat | LIVE | L | L | research_report.py:228 | Per-row repeat remains. |
| 521 | ReportTwoHomeStamps | LIVE | L | L | research_report.py:628 (computed_at) vs :737,:801 (home_built_at) | Two clocks, one label. |
| 522 | ReportSavedResearchNoTarget | LIVE | L | L | app.py:7584 limit=5; research_report.py:1775 | Unchanged. |
| 523 | ReportJournalNoteRepeats | LIVE | L | L | research_report.py:2266-2268 | Untraced cause, still prints per episode. |
| 524 | ReportFundListCandidatesUnwired | LIVE | L | L | app.py:7599 `etf_fund_list=None, candidate_tickers=None` | Unchanged. |
| 525 | ReportChangeFrameReason | LIVE | L | L | research_report.py:824 `"frame": "ok"` | Unchanged. |
| 526 | StaleRefreshInDialog | LIVE | L | L | app.py:7555 `key_suffix="rp"` inside st.dialog | Unchanged. |
| 527 | ReportChartForeignCalendar | LIVE | L | L | report_chart.py:171-172 | Unchanged. |
| 528 | HomeRowScoreMemoHitDrift | UNSURE | L | L | app.py:9695, :9839 publish frames; memo-hit path not traced | Did not locate the memo-hit republish stamp logic in reasonable effort. |
| 529 | DeteriorationLineInforms | LIVE | M | M | shipped-log:24 (non-buy half done); buy-card line unchanged | Open policy question, planner first; no trigger date, so not WAITING. |
| 530 | ReportChartLevelsOffRange | LIVE | L | L | report_chart.py:307-311 (must_include = stop/zone only) | Unchanged. |
| 531 | ReportChartSwitchStateKept | LIVE | L | L | app.py:7647 fixed `key="_rp_chart"` | Unchanged. |
| 532 | ReportEarningsClearUnrecorded | LIVE | L | L | entry_eligibility.py:367-373; research_report.py:376-385; buy_check_state.py:228-262 | Plain date returns None -> "no earnings result was recorded". |
| 533 | ScorePeLabelForward | LIVE | L | L | valuation.py:48-54 | Forward P/E labelled "P/E". |
| 534 | ReportHistoryWholeLineMasked | LIVE | L | L | research_report_html.py:533-535 | Whole episode line masked. |
| 535 | NotHeldUnreadJustBought | LIVE | L | L | research_report.py:718-735 (only CHANGED maps to "traded") | Unread frame never reads "traded". |
| 536 | Grow0PickLeverageLine | LIVE | H | H | app.py:15696-15699 `_budget_status_captions` called only :16090, :16690; empty caption :16039-16050 | Banner still only on picks/adds paths. |
| 537 | AnalysisGateGridAllClearBesideHold | LIVE | H | H | entry_eligibility.py:1408-1480 (no portfolio-fit tile) | Still no Portfolio fit tile. |
| 538 | PostTradeStopSentenceNoStop | LIVE | L | L | stale_withhold.py:2000-2002, :2128 | Unconditional. |
| 539 | SetupGoSummaryWording | LIVE | L | L | watchlist_advisor.py:674,717,754,1475,1553 | All five sites remain. |
| 540 | ScanHoldBannerEtfSized | LIVE | L | L | scan_freshness.py:214,220; daily_briefing.py:1829,1855 skip stocks/movers only | ETF path not gated. |
| 541 | BearishSignalAlertAdvice | LIVE | M | M | portfolio.py:925 | Unchanged. |
| 542 | EarningsAlertHandsOff | LIVE | M | M | portfolio.py:987, :993 | Unchanged. |
| 543 | PtCutAlertNoDecision | LIVE | L | L | portfolio.py:1037 | Unchanged. |
| 544 | SignalsMonitorWording | LIVE | L | L | signals_headline.py:135 | Unchanged. |
| 550 | #30 | WAITING | L | L | (row text; no code to check) | Parked until the yf index-empty recurs. |
| 551 | IndexBarLag | PARTLY | H | H | index_bar.py (measurement, `a9ed1f3f`); no `tone_lag` anywhere in code | Measurement live; `tone_lag` hold unbuilt (waits measured lag + lane A 1b C1c). |
| 552 | MacroCoverageExpiredOpen | WAITING | M (H from 2027-06-30) | M | daily_briefing.py:917-934, :1609 disclosure only | Dated 2027-07-31; decision not yet due. |
| 558 | PageQuoteFreshness | LIVE | L | L | no code change since logging (only 387f8b5c docs) | Owner answer 2: log only, no stale-price hold; not re-traced beyond that. |
| 559 | PriceStripStaleBarFill | LIVE | L | L | `bar_stale` read only in providers/orchestrator.py:484-607, yfinance_provider.py:564; no app.py reader | Strip does not read the flag. |
| 560 | HomeXcheckRenderClock | LIVE | L | L | app.py:9581-9585 judges with render-time `_xc_market_open` | Unchanged. |
| 561 | HomeXcheckPartialRows | LIVE | L | L | app.py:9453, :9460-9462 | Set of prev_ok False only; unchecked names read clean. |
| 562 | PremarketMoverExDateBasis | LIVE | L | L | premarket.py:171-183 | Prior close from held history frame, crosscheck vs Finnhub raw. |
| 563 | WatchlistReadyPhraseDispute | LIVE | L | L | watchlist_advisor.py:818; app.py:36333,36352 | Phrase not dropped for price_dispute. |
| 564 | XcUnreadNoteWording | LIVE | L | L | home_dock.py:157 | Unchanged. |
| 565 | BrokerSyncAfterBudgetRoom | LIVE | L | L | app.py:4032 alloc stamp only; cluster_watch.py:135,181 | No journal-trade stamp. Due before tripwire (i) if cheap; tripwire (i) fired, no change. |
| 566 | WithheldRoomNoRefresh | LIVE | L | L | health_decisions.py:267-272 ("refresh False") | Unchanged. |
| 567 | SignalsReviewSellTodayOffHours | LIVE | L | L | signals_card_decision.py:142-147 | "Sell today:" unchanged. |
| 568 | RebalancerBannerScoreZero | LIVE | L | L | app.py:28627, :28635-28640 | Unchanged. |
| 569 | SectorRiderUpNegative | LIVE | L | L | perf_advisor.py:422, :446 | Unchanged. |
| 570 | PerfDiagBreachDefaultVague | LIVE | L | L | analysis_verdict_line.py:37,133; held_sell_relay.py:138 | Unchanged. |
| 571 | XcheckClearsWordingSplit | LIVE | L (H when (i) fires) | H | buy_decision.py:61,305 only; no Watchlist/redeploy use | Tripwire (i) fired 2026-12-24, so per rule H. Both surfaces still hold; wording split only. |
| 572 | ReleasePopoverEarlyReturns | LIVE | L (H when (i) fires) | H | app.py:15711 (inside `_budget_status_captions`), :16848; no call on entry-hold/bear returns | Tripwire fired, so H per rule. Emailed size cannot be released from Home on those days. |
| 573 | DisputedAddNoReservedLine | LIVE | L | L | app.py:14843-14870 (entry_held_adds line, no reserved text) | Unchanged. |
| 574 | WatchlistEntryIsGrowPick | LIVE | L | L | cron_runner.py:3388-3399 region unchanged | Label-only difference; "don't filter" row, could be closed as accepted. |
| 575 | EmailGrowGateEmptyBook | WAITING | L | L | headless_alert_engine.py:1285-1297 early return w/o grow | Waits: book reaching 0 holdings (owner E4 2026-12-28 parked). |
| 576 | C5aResiduals | PARTLY | L | L | cron_runner.py:3543,3569; morning_email.py:58-65; leave_out_grow_held :327-358 | (1),(3) fixed; (2) live: inner fallback returns ([], []) with no failure line. (4) per row, not re-checked. |
| 577 | EmailUncheckedFitBox | LIVE | L | L | notify.py:1717 | Unchanged. |
| 578 | EmailCardSecondVoice | PARTLY | L | L | notify.py:1755-1773 caution header + deterioration caption | "WITH CAUTION" header and det caption live; no "Suggested size:" string found (sized line is the pick_order line). |
| 579 | StillReadyBuildFailSilent | LIVE | L | L | headless_alert_engine.py:2715-2725; morning_email.py:277-290 (None -> no line, docstring says "unchecked box says it") | Exception path sets None with only an `errors` entry; no box. |
| 580 | ForceRunSizesOffSession | LIVE | L | L | cron_runner.py:3272-3300 `force` bypasses day/time check; run_daily_budget (headless_alert_engine.py:2971) has no session guard | Owner-run only. |
| 581 | DeadEmailRenders | LIVE | L | L | notify.py:929 and ~1928 defs; no non-test caller in cron_runner.py; 125-ish test refs (tests/test_watchlist_entries_headless.py alone 82) | Not deleted. |
| 582 | MorningPickTieBreak | LIVE | L | L | cron_runner.py:319-333 vs daily_budget.py:436-454 | Different keys (no momentum/ticker tiebreak in cron). |
| 583 | FragilityCardNoDecision | LIVE | L | L | constants.py:226; app.py:14074-14152 uses CONCENTRATION_HIGHBETA_SHARE_WARN | Owner answered 12-28 (A'); build pending lane A + Opus review. |
| 584 | NewsFilterRaiseOnlyCaption | LIVE | L | L | app.py:18522 | Unchanged. |
| 585 | WatchlistKpiReadyUncounted | LIVE | L | L | app.py:36199 | Unchanged. |
| 586 | UnreadGroupClauseStampFallback | LIVE | L | L | budget_view.py:1065, :1304; cap_room.py:616 | Single clause for all unknown-bridge cases. |
| 587 | RoomsEmptyBookUnknown | LIVE | L | L | cap_room.py `frame_of` returns unknown for empty frame; app.py:6943 | Same empty-book trigger as EmailGrowGateEmptyBook (consider merging). |

### Batch 6 agent flags

- No row in this batch is FIXED, DUPLICATE or MOOT: everything named is still in code at 5b033a04.
- **PlaybookBuildFailSilent (511)** tagged M; it is a failed check reading clean on the 📋 Pre-Earnings Playbook, which is a sell/trim decision surface. Per the standard (failed check reads clean on a decision surface) this should likely be **H**.
- **XcheckClearsWordingSplit (571) and ReleasePopoverEarlyReturns (572)** both say "H when tripwire (i) fires"; (i) fired 2026-12-24, so they are re-tagged H here. Their effect is narrow (surfaces already hold the name), so the owner may prefer to keep L.
- **Merge candidates**: EmailGrowGateEmptyBook (575) and RoomsEmptyBookUnknown (587) share the empty-book trigger (row 575 already says so). XcheckClearsWordingSplit, ReleasePopoverEarlyReturns, DisputedAddNoReservedLine (571-573) are one C3 planner pass on lane B.
- **Wording-class rows to batch together**: 483, 494, 497, 501, 503, 510, 514, 515, 517, 541, 542, 543, 544, 577, 578 are all golden-rule "second voice / hands call back to owner" rows; none is moot.
- **UNSURE**: HomeRowScoreMemoHitDrift (528); memo-hit republish path not traced.
- **SumPx (490)**: code side is done (one builder, `breach_why`); only the owner live-check remains, so it is a close candidate rather than a true open bug.
- **WatchlistActionableAgain (484)**: the claim got softer (wording changed by `618788fe`), the count basis (NEAR_ENTRY / shared-hold names) is unchanged; consider downgrading to a close candidate.
- **WatchlistEntryIsGrowPick (574)** says "Don't filter it"; reads as an accepted behaviour, close candidate.
- **IndexBarLag (551)**: H buy row, half built (measurement only); the fix waits on measured lag and lane A 1b C1c.
- Row counts by verdict (96 rows): LIVE 87, PARTLY 4, WAITING 4, UNSURE 1, FIXED 0, DUPLICATE 0, MOOT 0.

## Batch 7

| line | id | verdict | sev_tagged | sev_now | evidence | note |
|---|---|---|---|---|---|---|
| 588 | WatchlistNoRowRawSize | FIXED | L | L | app.py:36456-36460; commit 618788fe | `_wl_ps` is the plan row's ps only for a KIND_BUY view; no plan row gives None. Raw F-255 count feeds cap lines only. Already closed in effect, never moved. |
| 589 | DrillAddCountVsAnalysis | LIVE | L | L | analysis_verdict_line.py:289-292; budget_view.py:1148-1150 | Drill-Down add prefill is Home's budgeted count; Analysis mirror still shows min(Home count, own F-255 size). |
| 590 | AddPrefillUnknownEntryWording | LIVE | L | L | analysis_verdict_line.py:293-294; budget_view.py:694 | budget_unknown entry still reads "No add today: the budget couldn't be checked." |
| 591 | RoomUsedNoNames | LIVE | L | L | hold_reasons.py:352-361, 383-385 | Holders text lists only emailed holders; pseudo-allocation (Grow/Watchlist) sizes still unnamed. |
| 592 | LedgerSummaryExceptEmpty | LIVE | L | L | cap_room.py:706-707; budget_view.py:344-347 | `except` still returns empty groups/sectors dict; rooms_cache wraps it as state "ok". |
| 593 | GroupLineRoomRounding | LIVE | L | L | cluster_watch.py:262-280 vs 177-178 | Head prints `lo:.1f` (group read) beside published `left_pct` from the budget cache; no shared raw-basis helper. |
| 594 | RoundedSectorReaders | LIVE | L | L | concentration_recs.py:210; app.py:27661 | Rounded sector sums still feed the unclassified note, Sankey/chart colour (strict `> SECTOR_CEILING`), Health, history readers. |
| 595 | SectorWeightDisplayRounding | LIVE | L | L | watchlist_advisor.py:195; analysis_fit_hold.py:125; comparison.py:472 | All three still print raw share with `.0f`; `concentration_band.pct_text` not used there. |
| 596 | TradeReviewSectorWarnLevel | LIVE | L | L | trade_review.py:514, 576, 1526 | `over_elevated` flag at `SECTOR_ELEVATED` (25%) still computed and read. |
| 597 | ComparisonSectorNoteWording | DUPLICATE | L | L | comparison.py:472 | Same site and same fix as SectorWeightDisplayRounding (row says "fix with" it). Merge. |
| 598 | UnclassifiedNoteWording | LIVE | L | L | concentration_recs.py:210-231 | Still "a real sector overweight could hide here" and "data-quality note, not a risk action". |
| 599 | JournalCapitalBreachInforms | LIVE | L | L | app.py:38241-38251 | Net-capital breach line still drawn from `capital_breach` with no stated app action. |
| 600 | BestPracticeAdviceCopy | LIVE | M | M | app.py:29908, 30183, 30226, 31205, 17708 | "Best practice would ..." rotation/trim copy still on Portfolio Overview/Macro; Home plan "final call is yours" remains. Golden-rule second voice. |
| 601 | HealthDynamicsVerdictLabels | LIVE | M | M | portfolio_health.py:682-684, 716-717 | EXIT / WATCH labels from score bands still drive donut and scatter hover. |
| 602 | SectorGapsNoDecision | LIVE | L | L | app.py:27614 | Caption unchanged, states no decision. |
| 603 | SellRelayMissesSectorPlan | LIVE | L | L | app.py:29456 (diagnostics `held_sell_relay.decide`) | Only health_decisions.py:316 reads `sector_cap_cover.plan_rows`; Diagnostics relay does not. |
| 604 | HealthBreachInputs | LIVE | L | L | health_decisions.py:380 | `held_sell_relay.decide(read, t, signal)` still passed no breach inputs. |
| 605 | HealthReadRaisesNotWithheld | LIVE | L (M if seen) | L | app.py:30264; stale_withhold.py:1252-1268 | `unread_reason(None)` returns None; no book-state fallback when the read is None. |
| 606 | HealthGuideWordingLoose | LIVE | L | L | app.py:53313 (fragile tape), 53309 (10/25/15/35 literals), 30552 (two lowest) | Legs seen live: "fragile tape", concentration literals, empty-list heading "two lowest". Rest of wording not re-read. |
| 607 | WaterfallPositionsPlural | LIVE | L | L | app.py:29671, 29673; portfolio_health.py:468 | "N positions" and "position(s) below Hold floor" unchanged. |
| 608 | ApproachingStopMonitorClosely | LIVE | L | L | portfolio.py:909-911 | Approaching branch still reads "— monitor closely" (gate file; needs Opus review). |
| 609 | AlertsTileVsHomeMonitoring | LIVE | L | L | app.py:11284-11296, 12950-12951 | Tile counts warning-level alerts incl. signal changes; Home Monitoring count unchanged. Fix with ApproachingStopMonitorClosely. |
| 610 | SignalChangeBuyLabel | LIVE | H | H | app.py:11284-11289; revision_flag.py:34; earnings_advisor.py:235, 240 | Signal-change alert still bare score label, no buy_call_relay; "not acted on" tail still in revision text. Planner question open. |
| 611 | HealthHoldZoneAtFloorWording | LIVE | L | L | health_decisions.py:463 | Still "above the {COMPOSITE_HOLD} line" for a score at exactly 44. |
| 612 | RateSensitivityNoDecision | LIVE | L | L | app.py:24624-24633, 24337 | Caption states fact, no decision; Beta Contribution bar label still long outside text. |
| 613 | SignalsSectorCardAmberUnder | LIVE | L | L | app.py:23345-23352 | Title span hard-coded amber 🟡 for every sector card. |
| 614 | DragBadgeGreenLoss | LIVE | L | L | app.py:29677-29679 | `delta_color="inverse"` still on the Drag tile. |
| 615 | SignalsSectorCardUnpriced | LIVE | L | L | sector_trigger_text.py (no unpriced input); sector_no_trim.py:61-90 | Only the Risk Analysis card line withholds on unpriced holdings. |
| 616 | PerfReviewRegimeEmptyState | LIVE | L | L | performance_review.py:340-341; rec_events_readout.py:230-235 | Collapse drops out-of-regime rows first; empty windowed returns "empty" with no left-out note. |
| 617 | AccountBasisSectorDenomSplit | WAITING | L | L | portfolio.py:2680-2683 | Latent: `gate_basis` always returns gross equity sum; fix only before reviving net-capital basis. |
| 618 | SectorTriggerSizeDead | LIVE | L | L | sector_trigger_text.py:50-58; portfolio.py:2492 | `size_label` / `size_value` / `reduce_dollars` have no caller outside their definitions. |
| 619 | AssessAddSectorElevatedUnused | LIVE | L | L | concentration.py:73, 102, 105; app.py:38233 | Still computed and passed; no reader of `sector_elevated` left in app.py. |
| 620 | G16SectorKeyStrip | LIVE | L | L | daily_briefing.py:1455, 1954 vs 1242-1245 | Unstripped row sector compared with `raw_sector_pcts` stripped keys. |
| 621 | ResearchLiteralThresholds | LIVE | L | L | quick_research.py:204, 208, 213 | Bare 2 / -2 / 15 still pick which facts the Research box lists. |
| 622 | ResearchRetriesFailedTicker | LIVE | L | L | app.py:14275-14277, 14338 | `_qr_ticker` stays set after a failed load; each rerun retries and logs. |
| 623 | ResearchBetaLabelledPortfolio | LIVE | L | L | quick_research.py:39-43; app.py:14320 | Researched name's own beta still printed under "**Portfolio:**". |
| 624 | MirrorPublishNoReader | LIVE | L | L | app.py:56880-56888; coord_freshness.py:173-185 | Publish and registry keys remain with "no page reads it" comments. |
| 625 | LivenessStaleRosterHint | LIVE | L | L | ticker_liveness.py:340, 346, 352; notify.py:2589 | Labels still name deleted code dicts / reference_shelf date. |
| 626 | DataQualityEmailNoDecision | LIVE | L | L | notify.py:2787, 2814; cron_runner.py:5625; data_maintenance.py:213 | Orphan-cache rows still warn and trigger the email; inform-only lines remain. |
| 627 | HookNearCap | LIVE | L | L | .claude/hooks/pre_tool_checks.py:210 (2400) | Cap raised to 2400; row stays open only to trim slowest tests. Tracking item. |
| 628 | HideValuesText | WAITING | L | L | rebalancer.py:459; perf_advisor.py:475 | Phase B paused until a fresh owner go (CLAUDE.md). Unmasked dollars still in advisor text. |
| 629 | ScoreRoundResidual | LIVE | L | L | thesis_advisor.py:993, 998 | "Composite moved from {:.0f} to {:.0f}" still rounds both sides. |
| 630 | Text | PARTLY | L | L | targets.py:52-53; app.py:34275 | Wording legs fixed (4964c1fa per row). Resistance-below-price leg live: lists top-3 local highs whatever the price. |
| 631 | DeadTwins | PARTLY | L | L | portfolio.py:405; research_report.py:1643-1644 | `stop_ladder` now has a live caller, so is not dead. Other twins (brief_sell_*, earnings_week_trim, macro_hold, ...) exist with no callers. |
| 632 | SweepLiterals | LIVE | L | L | news_intelligence.py:106-107, 290; earnings_stop_cover.py:52-54; constants.py:543 | Literals remain; `DEFAULT_PORTFOLIO_VALUE` has no reader. |
| 633 | NonUsdSizing | WAITING | L | L | no currency handling in sizing | Parked tier 11 per row. |
| 634 | ReconcileCaptionCause | WAITING | L | L | tax_report.py:385-391 | Latent: needs a priceless SELL, blocked by the `price > 0` CHECK. Caption always gives partial-sale cause. |
| 635 | AlreadyLoggedDraftLost | LIVE | L | L | app.py:2173-2179; trade_confirm.py:345-346 | Draft keys cleared; notice says nothing about a discarded thesis. Owner wording call. |
| 636 | TjFormSticky | WAITING | L | L | app.py:38372, 38379 | Never decided; owner call per row. |
| 637 | ApproachingEdgeStrict | LIVE | L | L | portfolio.py:909 (`gap <` strict) vs stop_proximity.py:69, daily_briefing.py:4612 (`<=`) | Alert silent at exactly 8.0 while Brief and checklist include it. |
| 638 | LeverageTripwireReadout | LIVE | L (M when (i) fires) | M | constants.py:188 (limit 2.25, no 2.5 constant); no leverage-vs-2.5 surface | Tripwire (i) fired 2026-12-24 so row's own rule gives M. Buy-leg limit 2.25 now caps sizing, which softens it. |
| 639 | ScenarioModelUncalibrated | WAITING | L | L | `macro_playbook._SCENARIOS` | Waits ~2027-02-15 strategic review. |
| 640 | ConnEmailRepeatOnInsertFail | WAITING | L | L | cron_runner.py:5786-5806 | Latent; "fix if it ever fires". Code shape unchanged. |
| 641 | EmailDriftNoConnCaveat | LIVE | L | L | notify.py:348; no caveat_drift / connection_flagged in notify or headless engine | Pick emails' drift banner still has no connection caveat. |
| 642 | FrozenFillsFeedMatches | LIVE | L | L | journal_match_view.py (no `txn_lag_days`) | Residual 1-day freeze reads normal; optional fix. |
| 643 | ProvidersSummaryNotCalled | LIVE | L | L | app.py:45998 | Same "rest not called yet this session" tail; connection row not counted apart. |
| 644 | SnapTradeUnconfiguredRowStale | WAITING | L | L | system_health.py:874-892 | Arguably correct; no `has_snaptrade` check; fix only if it bites. |
| 645 | PremarketStanceNoHeadlines | LIVE | L | L | app.py:13606-13609; data.py:582 | Reads `n.get("headline")`; `_sidebar_news` items carry `title`, so list is always empty. |
| 646 | StressBetaFallbackSiblings | LIVE | L | L | forward_sim.py:495; home_risk_synthesis.py:264; headless_alert_engine.py:528 | None of the three reads `beta_fallbacks` / `beta_fallback_note`. |
| 647 | PerfAlphaLiterals | FIXED | L | L | perf_advisor.py:211, 214, 218; constants.py:424-433; commit 02ebd521 | `PERF_ALPHA_BAND_PCT` / `PERF_SECTOR_ALPHA_PCT` replace the literals; no `<= -15` priority literal remains. |
| 648 | RedTeamOnlyOnVisit | LIVE | L | L | app.py:55870 (only `save_thesis_erosion_cache` caller); app.py:53163 | No cron computes erosion; guide still says "Every trading day, each held position is scored". |
| 649 | NewsSlotBlankOnUnfilledPages | LIVE | L | L | app.py:5592-5600; `_fill_news_slot` 15 call sites | Heading and container drawn on every page, filled on a subset. |
| 650 | SelfTrackLookbackCalendarDays | LIVE | L | L | constants.py:2042; self_track_record.py:13 | Calendar-day window still; owner policy call. Row's constants.py:1908 cite drifted to 2042. |
| 651 | MonthlyOutsideIgnoresHold | LIVE | L | L | monthly_entry_calls.py:200-215; no `holds_for` use in it or intelligence_report.py | Outside-list reads recommendations only. |
| 652 | HeldBuyWatchlistRowAfterBuy | LIVE | L | L | gate_held_buys.py:353-377 | Date-level match, no write-time ordering. |
| 653 | HeldBuyFlatDayBar | LIVE | L | L | gate_held_buys.py:50, 186 | Only `COMPOSITE_BUY` imported; no flat-day bar. |
| 654 | SplitPreStartResiduals | LIVE | L | L | split_pre_start.py (no SELL path); headless_alert_engine.py:763 | Documented limits (8 legs) unchanged; journal-blind fallback still present. |
| 655 | W1Residuals | LIVE | L | L | post_event_verdict.py:41-51; risk_advisor.py:438; act_sell_cover.py:253; macro_playbook.py:437; app.py:51796 | Multi-leg residual list; spot-checked legs 3, 5, 6, 7 still present. |
| 656 | DeleteTradeZeroRow | LIVE | L | L | db.py:2456-2457 | Returns True without checking `res.data`; sibling at db.py:8519 does. |
| 657 | DebriefFollowedChipOnHeldBuy | LIVE | L | L | app.py:19189-19192 | Chip reads only the owner's tag. |
| 658 | DebriefStopSeedGuard | LIVE | L | L | held_stop_carry.py:531 | Seed guard still skips an already-breached stop. |
| 659 | DebriefStandingScope | LIVE | L | L | debrief_standing.py:54, 523 | Section still relays tier/stop/de-risk only under the broad heading. |
| 660 | HeldBuyCallSetNarrow | LIVE | L | L | gate_held_buys.py:435-457 | Call set is `ENTRY_CALL_REC_TYPES`; My Edge's wider set not shared. |
| 661 | ScannerColdXcheckSerial | LIVE | L | L | app.py:8324-8346 | Per-row cross-check unchanged; live-check pending. |
| 662 | ScanSlotPrivateRead | LIVE | L | L | scan_freshness.py:38-41; research_report.py:176, 950 | Private `_SCAN_SLOT_ET` read by research_report; comment still says no decision reads it. |
| 663 | ScannerActReadPerRow | LIVE | L | L | app.py:8276 | `_verified_act_today_read()` still called per row in `_decision_view_inputs`. |
| 664 | ReconcileMomentumParamUnused | LIVE | L | L | signal_reconciliation.py:81 | Parameter defined, unused in body. |
| 665 | ScannerColourLiterals | LIVE | L | L | app.py:31319, 31564-31565, 31854, 31880-31881 | Momentum 70 / 50 literals remain; composite 68 / 60 part already done (`ac599f4a`). |
| 666 | ScannerRsiBandLabel | LIVE | L | L | app.py:31693 | RSI 65-75 still prints "oversold". |
| 667 | EarningsDayLiterals | LIVE | L | L | app.py:22974, 52146 | `<= 14` and `<= 7` literals remain; Catalyst legs done per row. |
| 668 | PlaybookThirtyDayLiterals | LIVE | L | L | earnings_advisor.py:561, 746; app.py:8567, 8575 | 30-day literals unchanged. |
| 669 | CatalystEntryZeroDayHeader | LIVE | L | L | app.py:51746 | Header prints `({days_until}d)` raw. |
| 670 | GuideInfoOnlyTail | LIVE | L | L | app.py:52887 | Guide still ends "It is information only: nothing about the trade or what's saved changes." |
| 671 | EarningsLineUnderNoDecision | LIVE | L | L | app.py:31325, 31520 (no `call_decided` gate); contrast 51682, 51738 | Scanner callers skip the `call_decided` gate Catalyst Watch uses. |
| 672 | EdtSecondRunStaleLateLine | LIVE | L | L | watchlist_mirror.py:201-241; research_report.py:946-956 | Late-Ready line and `_after_slot` still use slot clock. Due before 2027-03-14 (DST). |
| 673 | SizesLabelEmailClock | LIVE | L | L | watchlist_mirror.py:167-176 | Always names Home's build clock. |
| 674 | ScorecardSharesBareDash | LIVE | L | L | entry_day_view.py:475-508 | Any non-budget status still returns bare "—". |
| 675 | GrowSectorsCacheNoReader | LIVE | L | L | app.py:11110, 11228, 11802, 12375; coord_freshness.py:164 | Producer and registry entry remain; no reader found. |
| 676 | ScanNoCardLateLine | LIVE | L | L | watchlist_lane.py:40-58 | `run_state` has no per-ticker failure; unchanged. |
| 677 | BadgeLineRepeatsLabel | LIVE | L | L | watchlist_mirror.py:33, 379-386 | `startswith(badge)` check misses "Not sized yet" vs "No size yet:" and ticker-led cooled lines. |
| 678 | EodLeverageChartNoLimitLine | LIVE | L | L | app.py:48035, 48054-48057 | One dashed line (call level); `LEVERAGE_LIMIT_X` not drawn. |
| 679 | CapitalTrendGrossAsGain | LIVE | L | L | app.py:47932-47938 | Narration still leads with bold gross equity-vs-contributed gain. |
| 680 | GrowthMarginDebitWarning | LIVE | L | L | account.py:368-386 | ⚠️ leverage lecture text unchanged (gate file). |
| 681 | PopupNextStepStaysAdd | LIVE | L | L | app.py:7666-7677 | Success path shows message without a dialog rerun. |
| 682 | GroupRestampDecisionsAstOnly | LIVE | L | L | app.py:4023-4024, 4145; group_restamp.py (no marker flag) | Marker rule still in app.py; committed in 27e44003. |

### Batch 7 agent flags

- **Duplicate**: ComparisonSectorNoteWording (597) merges into SectorWeightDisplayRounding (595): same site (comparison.py:472), same fix.
- **Fix together (not duplicates)**: ApproachingStopMonitorClosely (608) and AlertsTileVsHomeMonitoring (609) share the five stop rows; the tile row says to fix them together.
- **Severity rise**: LeverageTripwireReadout (638) tagged L with "M when tripwire (i) fires"; (i) fired 2026-12-24, so M. The 2.25x buy-leg limit now caps sizing, so M is the ceiling.
- **Golden-rule rows kept at M**: BestPracticeAdviceCopy (600) and HealthDynamicsVerdictLabels (601) are still live second voices on decision pages. Could be argued H, since they are inform-only wording on rotation/trim calls. No C found.
- **Fixed**: WatchlistNoRowRawSize (588; 618788fe) and PerfAlphaLiterals (647; 02ebd521) are done in code but still open in the register.
- **Partly stale**: DeadTwins (631): `portfolio.stop_ladder` is no longer dead (research_report.py:1643). Text (630): only the resistance-below-price leg remains.
- **Cite drift**: SelfTrackLookbackCalendarDays names constants.py:1908; the constant is now at constants.py:2042.
- No UNSURE rows. W1Residuals (655) and HealthGuideWordingLoose (606) are multi-leg; I spot-checked several legs, not every one.


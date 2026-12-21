# Lane B: B1 / B2 designs and their adversarial risk checks (working notes)

**Status:** OWNER APPROVED 2026-12-21 ~18:00 ET, "as recommended": every answer is the RISK-CHECKED recommendation below, not the first-pass planner answer. Values set by the owner: T2 the >18% Act Today trim drops the +20% gain condition; E3 pre-registered rule: if the step-0 readout is short of data, `ENTRY_STRETCH_MAX_ATR` = 3.5 (loosest), fixed at ship, never moved after data is seen; B6 a scan with more than 50% of its names unread is an outage and reddens the lane (a new constants.py value). Decision table (✅ kept / 🔁 changed by the check): T1 ✅ (+ wording b, c) · T2 🔁 (b1) · T3 ✅ · T4 🔁 · T5 ✅ · T6 ✅ widened · T7 ✅ · S1 🔁 · S2 🔁 · S3 ✅ · S4 ✅ (+ guards) · S5 🔁 · S6 ✅ (+ 4 rows) · E1 ✅ (pin in_zone or near_zone) · E2 🔁 completed bars · E3 🔁 · E4 🔁 one lane rule · E5 ✅ · E6 🔁 rule-A retire rule · E7 ✅ (+ fixes) · E8 ✅ · E9 ✅ · E10 🔁 in batch · E11 ✅ · stretch placed LAST · B1 🔁 L, defer · B2 🔁 measure first · B3 🔁 defer, delete the Awareness clause now · B4 🔁 No · B5 🔁 routing line only · B6 ✅ + 50% red · B7 🔁 log only. Owner info still optional: the beta-card follow-through SQL (section 1). Each section holds the planner's design (Opus 5.5) and the adversarial "try to break it" pass (Opus 5.5) that followed at the owner's request ("have you double-checked for any potential risk / not in line with the App decision?"). Line numbers are at HEAD 5946c4fd. When the owner answers, each design moves into its own plan file and its register row.

## 1. TuneupSellNotDecided

**Planner design (B, "Tune-up never sells").** The beta card keeps the measurement (beta vs `PORTFOLIO_BETA_ELEVATED` 1.3 / `PORTFOLIO_BETA_CEILING` 1.4, correction $, root chips). Its lead is today's decision, from a new gate module `tuneup_decision.py`, in five states checked in order: unread / risk_off / unchecked / act_sells_subject / no_trim. A G-01 hold line follows. The raw rec is unchanged, so G-01, the Rebalancer trim set and `beta_trim_size` stay. Commits: C1 beta, C2 the other card tips, C3 header / footer + the 15% card, C4 docs, C5 Regime Fit + the defensive expanders. Lane A builds it after A1.

**Adversarial check (af96…, verdict PROCEED WITH CHANGES).**
- **Q1 = B: KEEP.**
  - The risk-off trim arms only when fragility is caution/fragile (beta ≥ 1.3) AND the market is risk-off (S&P below its 200-day average or VIX ≥ 25; exit_advisor.py:509-531, 691-697). So on calm days there is no beta sale.
  - B holds anyway: the October loss came from pocket × leverage, not beta (leverage-limits-b.md:16). Engine sells on high-beta names were early (+13.8pp post-exit alpha).
  - LeverageLimits C does NOT cover beta yet: it is an undesigned seam at leverage-limits-b.md:168-172.
  - Changes:
    - (a) add a line to leverage-limits-b.md §5: C's planner considers β × L as the trigger, and the beta card relays C's sale;
    - (b) the no_trim text names the arming rule;
    - (c) the risk_off text reads "No beta trim today: today's beta sale is 🏠 Act Today's risk-off trim of SNDK." This changes the owner's 12-21 wording, which implied a second sale.
  - Owner info: a read-only SQL query (rec_events beta_trim joined to SELL trades within 5 days) shows whether the owner ever sold off the card.
- **Q2 REOPENED.**
  - 📡 Signals "Oversized Position with Strong Gain" already sizes a trim to 15% when the weight is above 18% and P&L above 20% (portfolio.py:1075, 1111; lead verified). It is quick-loggable as REBAL_TRIM (app.py:21270). On the tripwire day, "No trim today" would contradict it.
  - G-33 doesn't cover everything. With N ≥ 10 a 17% name waits up to a quarter. With N = 8 or 9 the floor is 17.5 / 16.1, so it never trims. ETFs are never trimmed.
  - Recommendation (b1): (b) for 15–18%, plus build (a′) now: an Act Today trim to 15% above 18% outside earnings week, with Signals relaying it. The owner sets whether `REBALANCE_TRIM_PNL_PCT` +20% stays; the recommendation is to drop it (U1b; tax low priority 12-03).
  - Fallback (b2): keep the tripwire, but the card states the 18% crossing and relays Signals.
- **Q3: KEEP.** Relay the held-stop rule; delete "5–10%"; batch 1b must not also edit risk_advisor.py:777-786.
- **Q4: CHANGE.** Stop the rows, and add a code-level `RETIRED_REC_TYPES` marker so the coverage captions read "retired <date>". No METRICS_VERSION bump. Keep `rebal_trim` rows.
- **Q5: KEEP.** `REGIME_BETA_CEILING` values are all below 1.3, so it touches constants.py (docs row plus review).
- **Q6: KEEP and widen.** Also the tile help text and the ACT_NOW red / auto-expand styling.
- **Q7: KEEP.** "Rank Defensive-Beta Candidates" is shipped F-274 Phase 3 (owner 2026-09-15); name that. Merge with StaplesNoAddPool.
- **Guards:**
  1. Strip before the settlers: held_trim_owner → tuneup_cover → standing_trim_settle read subject / trim_shares, and could drop the beta card or push the beta sale.
  2. One pure `beta_card_view` for Home AND Risk Analysis. The Risk Analysis sell-text sites: the recommendation, `risk_analysis_beta_line`, the broker line, the leverage block, the ⓘ table.
  3. Rewrite the G-01 / G-02 wording at app.py:13366, rebalancer.py:416, gate_registry.py:18.
  4. Hold names come from the raw rec via `trim_target_tickers`, tested equal to `_trim_targets`. No Sharpe names under "beta".
  5. Use `act_name_collapse.RIDER_KEY` ("risk_off_rider"), not act_trim_fold's (lead verified both).
  6. A verified-VIEW accessor for Risk Analysis.
  7. The unread wording is shared with StaleAfterTrade's `stale_withhold` and carries Refresh.
  8. The Sharpe sell rule and the tail literals are converted in C2.
  9. Pinned test edits are deliberate.
  10. Docs: F-274, the User Guide.
- **New rows to log (check in code first):**
  - SignalsStandingTrimOutsideAct (M money)
  - RiskOffRepeatsAfterLog (M money, failing test first)
  - G01HoldsBetaLoweringAdds (M buy, after the ~01-15 ledger look)
  - G01SellSideClassAfterTuneup (M history, before the OverrideStarterSize read)
  - D3SqlWrongTable (L history)
  - MarginCalledOnlyCaption (M money)

## 2. StaleAfterTradeShowsDecisions

**Planner design.** A new gate module `stale_withhold.py`, decided per call:
- book_state: current / changed / unread.
- touched_names: diffs the holdings signature.
- CALL_SCOPE + decide_call: book-level kinds are withheld when the book changed; name-level kinds are withheld only on touched names; an unknown kind counts as book-level.
- reduce_read: replaces the two-leg "verified" check at 8 sites.
- Withheld line: "No decision: your book changed after 🏠 Home's last check …", with Refresh building Home and returning to the page.
- C1–C8, lane A (A6, after A4).

**Adversarial check (a79d…, verdict RECONSIDER: the per-call idea is right, but three harms must be fixed inside the design).**
- **Q1: CHANGE.**
  1. A name-level card can carry a book-level size: an act_trim_fold weak_large / earnings fold (act_trim_fold.py:179-248). With such a payload, the card counts as book-level.
  2. Withholding after `split_defensive` can silently lose a critical_news card that `decision_bucket._reconcile_act` folded into a reducing card. Apply decide_call to the raw lists inside `act_today_view`.
  3. A touched name's stop_breach would be hidden. Instead, re-decide it from the republished `_port_df_enriched`, and withhold it only when the republish failed.
  4. macro (the "hold through the print" entry hold) is calendar-based: keep it.
  5. book_state needs a holdings-signature leg (a split apply or a db reload changes holdings with no epoch bump). Map an other-day / absent memo to unread. It is per call, not per page.
  6. The touched diff must use the memo's own build signature (`memo["book_sig"]`), NOT `_holdings_sig_at_home_build`, which the republisher overwrites post-trade (app.py:3680; lead verified).
- **Q2: CHANGE.** Conditional on the amended Q1. Keep R3 Q2's "never the green box" when the book changed (show the withheld count).
- **Q3: KEEP** (no threshold).
- **Q4: KEEP with guards.**
  - Pop the flag at Home entry.
  - Return only at the end of Home, with a current memo and the Brief not offline. Never return from Home's st.stop paths.
  - LOOP risk: `SURFACE_KEYS["ra"]` holds the Intelligence-produced `_pi_factor_tilt_cache`, and "an" holds `_wl_budget_plan_cache`. If book_state used page keys, Refresh → Home → return → "No decision" would loop forever. So gate each call by the keys it reads.
- **Q5: CHANGE.**
  - Wording: "No decision: your holdings or sectors changed after 🏠 Home's last check. ↻ Refresh from Home."
  - Variants for a producer that isn't Home, and "{T} sold since Home's last check".
  - One st.button per page (otherwise a duplicate-key error).
- **Q6: KEEP.** CrossSessionTradeBlind is "L, M when the trend hold lifts" (sector / group caps don't re-read across tabs).
- **Guards:**
  - reduce_read is per name and fails CLOSED. Today's unverified branches fail OPEN with disclaimers at app.py:26508 / 26604 / 26845 / 31620 / 32008 / 32065. The fix: no ADD stated while the book changed; never `set()`.
  - One wording source: `act_sell_mention.unverified_caption` and the dock digest's "may be out of date" go per name.
  - An explicit allow-list for name-level kinds (review `action.type` and alert items default to book-level).
  - Any "no sale" line read from a stale cache goes through decide_call (this is the TuneupSell interaction: whichever ships second wires into the other).
  - The Refresh button is keyed to withholding, not tier.
  - Calls computed live are never withheld.
  - All three banner branches are covered.
  - Extra files to claim: act_today_view.py, act_sell_mention.py, home_currency.py, home_dock_digest.py.
  - Build after batch 1b, sharing one precedence rule with 1b OQ1's 30-minute "No decision".
- **New rows:**
  - ReduceUnverifiedFailOpen (M money; fix inside this build)
  - DockDigestStaleDisclaimer (M wording; fix inside this build)
  - SidebarBadgeStaleAfterTrade (L)
  - SplitApplyNoEpochBump (L)

## 3. B2: batch 3, cron vs app parity (cron legs)

**Planner design.** Six questions, Q1–Q6:
- C1 CronNoAddCooldown: the cron sets `days_since_last_buy`.
- C2 IndexBarLag: drop a lagging index row at `data.fetch_market_indices`, plus a 60 s cron retry.
- C3 CandidateDetDepthOnly: warn-only, with new "The buy stands …" wording and a `deterioration_unread` line.
- C4: cron watchlist extras (Q1 yes), `cron_reach_lines.py`, and the leading-lift disclosure (Q6).
- C5: movers in the 09:45 run via `movers_lane.py` (Q2).
- New crossing: notify.py, B2 → A5 → B4 (added to the split plan).

**Adversarial check (ac29…, verdict RECONSIDER).**
- **C1: CHANGE.** Re-rate M → L · history; defer until after the OverrideStarterSize read.
  - G-24 binds before the trend hold (daily_briefing.py:1366-1367). A re-add inside 10 days on a trend-held day would lose the cron's G-37g row, which is today's only "Bought while held" tag for a genuine override.
  - Build it only with a gate_held_buys rule that still counts a G-24 row as held when the trend hold also bound.
  - No double count (upsert key db.py:3722).
- **C2: CHANGE (redesign, measure first).**
  - No lag data exists.
  - Home's watchdog fires a phase-flip rebuild within 60 s of 09:30 (app.py:11528-11541; lead verified). The next rebuild is 30 min later, so the drop design would hold Grow Today ~09:30–10:00 most mornings, while the 09:45 email says Buy. That is two voices.
  - Dropping all rows raises ProviderUnavailable, which wipes Home's leading-sector read (one try block app.py:9717-9760), blanks the dock / AI context and re-downloads each rerun (01-08 site contamination).
  - Phantom pre-open rows mean equality, not "behind".
  - `session_label` imports `data` (lead verified), so data.py can't import it.
  - Lighter fix:
    - C2a: stamp each row's ET session date and log the lag (no behaviour change).
    - C2b: tone_freshness / resolve_tone_state give a `tone_lag` hold, with the rows KEPT and labelled. The app watchdog re-runs every 60 s while the hold is tone_lag (lane A).
    - C2b waits for 1b C1c (`tone_freshness.py` is claimed by A3). No buy effect while the trend hold binds.
- **C3: CHANGE (defer to FallingNameEnterNow ~01-15).**
  - "The buy stands: the app's buy checks don't hold an entry on chart weakness alone" asserts a rule the owner left open.
  - `deterioration_unread` beside a Buy is a second voice.
  - The 98-pick golden regeneration would hide drift.
  - Interim option: delete only the "Awareness only — doesn't change this recommendation." clause (exit_advisor.py:497-499; golden unchanged).
- **C4: SPLIT.**
  - Reach lines: KEEP, reworked. `scan_coverage` stays the decider, and `cron_reach_lines` only renders. The lines are lane-aware (a scan-unread name can still be Watchlist "Enter now"). The email gives a count; the log names the names.
  - Q1 watchlist extras: CHANGE to No (defer until B3).
    - The cron's saved scan feeds the app's cold-load Grow pool (app.py:4013-4030).
    - It adds new_pick G-37g rows on the owner's names (OverrideStarterSize).
    - It adds `scanner_sectors` calls before 01-08.
    - It makes the two-rules-per-name split daily.
    - History gets both new_pick and enter_now rows. No buy is lost: the Watchlist lane already evaluates every watchlist name.
- **C5 / Q2: CHANGE (don't build now).**
  - A copied decider drifts (load_all vs load_bundle, the "Other" fallback, the exclusion set).
  - Gap-ups before B3.
  - `scanner_movers` site mix before 01-08.
  - DST 10:45 resend churn.
  - For now, at most "Breakout movers are decided on 🏠 Grow Today only." Later, a shared module extracted from app.py, after B3 and after 01-08.
- **Q5: KEEP**, plus one owner decision: is a mostly-unread scan (more than half) an outage that turns the lane red? Recommended yes; a new constant, so the owner sets it.
- **Q6: CHANGE to no email sentence.** It is a disclaimer, and wrong on mechanics: the email's pick writes the shared budget first, and every emailed name cleared every gate. The cron LOG carries "ranked without the leading-sector lift". Disclose-only until ~01-15 still holds (leading_bonus_readout.py:15-22 relies on the cron rows having no bonus).
- **New rows:**
  - HomeMarketCtxOneTry (L failed-read)
  - G24MasksTrendHold (L history)
  - IndexBarLag amended (the trigger is the 09:30 phase-flip rebuild, so most mornings)
  - CronNoAddCooldown re-rated to L · history

## 4. Entry-timing batch (EntryRuleZoneSplit + EntryCheckNoExtension)

**Planner design.**
- No zone leg: the zone is built around the price (targets.py:70-76; lead verified).
- A new stretch leg `entry_stretch.py`: (price − SMA_20) / ATR14 > `ENTRY_STRETCH_MAX_ATR` (rec 3.0) holds an entry.
- G-40 ledger gate; Grow Today unchanged; lane-exempt on decide; placed before check_trend.
- Q1–Q11.

**Adversarial check (a71e…, verdict RECONSIDER the answers; PROCEED with changes).**
- **Q1: KEEP.** But pin `in_zone or near_zone`, not "zone contains price": rounding can put entry_hi below the price when ATR < ~$0.05.
- **Q2: KEEP.** The ETF ratio is scale-free. ATR ≤ 0 reads as unread.
- **Q3: NEEDS OWNER INFO + CHANGE the procedure.**
  - Nothing in the repo measures it: `C:\tmp\enter_now_2026-12-15.csv` has no price / SMA / ATR.
  - Expect fewer than 15 stretched episodes in 177, so Q7 will likely read "not enough data".
  - Pre-register the value-picking rule before the run: if data is short, use the loosest alternative, 3.5 (buys first).
  - Fixed at ship; pre-ship rows never count.
- **Q4: CHANGE.**
  - A stretch hold is ENTRY_HELD, which goes into the Watchlist held cache. The Trade Journal BUY-confirm note reads that cache first (`journal_hold_note`, entry_eligibility.py:831; lead verified). So buying Grow Today's own sized pick would show "Note: X is held today — stretched". That is a NEW second voice; the R:R precedent (a NEAR_ENTRY downgrade, not cached) doesn't produce it. Redeploy has the same issue.
  - Fix: ONE lane rule on every surface (Watchlist app + cron, Analysis, Research, redeploy). Stretch applies only outside Grow Today's lane (`entry_rr_hold.in_lane`; unknown means it applies). An in-lane Watchlist card names Grow Today's call.
  - Pin that the cron lane equals the app lane.
  - Don't add stretch to Grow Today until its own readout.
  - The lane must be passed into the check context (decide computes it after `analysis_entry_decision`).
- **Q5: KEEP.** Read OverrideStarterSize's first result as of the ship date, or split it by TREND_HOLD_GATES. Update gate_held_caption / GATE_PHRASES / gate_registry.
- **Q6: CHANGE.** No ±15 pp dead zone. Use rule A's retire rule: retire if the held cell's beat-SPY share is not below the pass cell's, at a read meeting the floors; reuse `enter_now_readout.go_live_check`.
- **Q7: KEEP, with fixes.**
  - Measure exactly as live.
  - Report the cost of waiting (a hold delays an entry).
  - Count tickers with missing history.
  - Name the one-regime sample.
  - Pre-register the value-picking rule.
- **Q8: KEEP.** Wire `stretch_unread` into the abstentions, labels, cron held log and tile. Check every caller's bundle carries a df.
- **Q9: KEEP no band, but CHANGE the measure.**
  - Intraday, today's unfinished bar shrinks the ATR (~10% low at 09:45), so the stretch reads high. The 09:45 email would hold more than later app visits, and a flip writes a G-40 row that marks the morning call WITHDRAWN (entry_call_action.py:99).
  - Use completed-bar SMA20 / ATR (`held_stop.completed_bars`) against the live price: "as of the last close" (F-335 precedent).
- **Q10: CHANGE.** Fix GrowThesisWaitForPullback in THIS batch (same dimension), plus the sibling "Wait for a pullback — do not chase" copy (watchlist_advisor.py:1176-1257).
- **Q11: KEEP.** For an in-lane name, the report says Grow Today decides.
- **Guards:**
  - Put check_stretch LAST, after check_trend (Batch A1 precedent). `_hold_suppression_kind` writes G-37 when every hold is trend / stretch / stretch_unread, and G-40 only when stretch is the only hold. So while the trend hold binds, the G-37 cell, the trend banner, the explainer and Bought while held are all unchanged.
  - A dated §4 footnote in entry-regime-check.md. No effect on the 01-07 read if deployed on or after 12-23.
  - An Analysis "Stretch" tile (R7 C11 class).
  - No version column.
- **New rows:**
  - WatchlistEtfNoCall (M buy; the Watchlist withholds every ETF with a false "couldn't fetch fundamentals" reason, watchlist_advisor.py:520-528, lead verified, while Analysis / Research decide ETFs)
  - ZoneConditionVacuous (L wording)
  - GrowThesisWaitForPullback (M wording, fixed in the batch)
  - an amendment to RrLaneMissesHeldGrowPicks (stretch inherits the lane gap)
  - the split-inside-20-days edge, named in the plan

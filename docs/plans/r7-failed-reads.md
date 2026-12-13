# R7: Other failed reads that read as "none" (design plan)

**Status (2026-12-13, afternoon): DONE.** C11 (SummaryPreChangeGreens, RefreshFailNoEpochBump, JudgeOpinionsPartialFresh, N1-Readers, AnalysisBetaEnvelopeSilent leg B, AnalysisGateTileJournal, RiskBudgetYoung captions, MacroGap leg 1, and the User Guide Journal-vs-Robinhood list carried from R7J C3) Opus SHIP, 0 blocking, then a confirming SHIP on its nine non-blocking items; C12 docs in the same commit (register closes and R9 / R10 moves, architecture module tree, User Guide Monitoring and Debrief lines). R7J DONE (`docs/plans/r7j-overnight-fill.md`). C10b (LenientTradesAnalytics) not built (owner Q5 "may be dropped"); it goes to the post-R7 register reassessment. Earlier: **Status (2026-12-13, late morning):** C8 pushed `be847156`. Wave 6 C9 + C10 DONE (Opus SHIP, 0 blocking; follow-up rows XcUnreadReadsClean, StaleScanReadFailedWording, EtrUnreadRebuildCost). R7J redesigned on the orders probe (fill date from Robinhood `time_executed`; owner took all four recommendations 2026-12-13: next-session date for 20:00-24:00 fills, lock + Tier-2 link on a known fill time, exact 1:1 join with fallback, known-date mismatches counted on Home); chunks C1a / C1b / DDL / C2 / C3 / C4. Earlier: **Status (2026-12-13, morning):** Wave 5 C8 DONE (Opus FIX-FIRST round 1: the retry stamped now() with no idempotency key, the preview tolerance and factors were module-local, the split-ratio label was inverted; then SHIP): new constants `SPLIT_PREVIEW_RATIO_REL_TOL` 0.005 and `SPLIT_PREVIEW_FACTORS` (owner 2026-12-13, 3:2 and 20:1 added), new gate file `split_row_notice.py` (177), the persistent SPLIT-row notice with retry, the Rebuild-preview split tick, the four post-correction reloads, the delete-confirm sentence and TJDup (2). R7J designed (planner-light, PROCEED WITH CHANGES; owner 2026-12-13: `AFTER_CLOSE_FILL_EXTRA_SESSIONS` = 1, cron Tier-2 link not widened, Log This Trade = required date pick, IPO pre-listing and non-session fills = register rows); build held for a read-only SnapTrade orders probe (`time_executed` may give the true fill time). Earlier: **Status (2026-12-12, night):** Wave 4 DONE: C7 committed after one FIX-FIRST round (a `risk` card never maps to a sell trigger; the save-time drop is shown; the composite fallback is labelled "Composite:"). C9's pure parts are built and wait for C10 (reviewed together). R7J planner-light pass in progress. Next: wave 5 C8. **Earlier tonight:** Wave 3 DONE: C5 BrokerLineStandingSurfaces `e4ed4802` after one FIX-FIRST round (beta cards neutral; standing pages gated on `_broker_drift_epoch`). **Earlier the same evening:** Wave 2 DONE plus C6 from wave 3 (`8357705d`): C3 + C4 + C6 in one commit (Opus SHIP on each; C6 after two FIX-FIRST rounds; C3's non-blocking wording gaps fixed before the commit and confirmed). C6 went out ahead of C7, not with it as §3 planned; C7's review reads C6's Debrief lines alongside its own. The G-06 planner-light pass is §3a (owner Q14, Q15 in §5a). The owner's Q9 glance found every held sector a real curated label, so nothing moves to "Other". C4 leaves a young name out of the Risk Budget chart and the Blast Radius map with no caption until C11 ships. **Earlier (2026-12-12):** Wave 1 DONE: C1 + C2 shipped `0c9bdf73` (live-checked on Signals the same day), C2b shipped `3ce3b10e` (Opus SHIP on each; C1 and C2 after one FIX-FIRST round each). Owner answered §5 on 2026-12-12: all 13 recommendations accepted **as revised by the risk check** (§5a), and the RiskNoPriceShare G-06 leg stays in R7 C3 (Q6). S1, S2, S3 and the Rebuild preview were run the same day (§2 results). Risk check: Opus planner (claude-opus-5-5) against `e70dbd5d`, 6 KEEP / 6 CHANGE / 1 ASK; its corrections are folded into §0 and §3 below. Design: designed 2026-12-12 against HEAD `e70dbd5d` (Opus planner, claude-opus-5-5, PROCEED WITH CHANGES). Rows: docs/bug-register.md R7 line, plus the moved-in and owner-added rows. Triage evidence: docs/reviews/2026-12-10-register-staleness-triage.md. I checked every row below against HEAD myself; none was fixed by R3–R6.

---

## 0. Corrections to the register and the 2026-12-10 triage (re-checked at HEAD)

| Row | Correction |
|---|---|
| SplitApplyFlashNotPersisted | **Worse than the row says.** `db.save_trade` returns False on an insert error; it does not raise (`db.py:2320-2349`). The split Apply ignores the return value (`app.py:7466`), so the "SPLIT history row was not saved" warning (`app.py:7486-7490`) shows only when something *raises*. A real failed insert shows `save_trade`'s own `st.error`, then `st.rerun()` (`app.py:7522`) wipes it. Today a failed SPLIT row is usually completely silent. The flash itself is popped one-shot in `_render_split_flash` (`app.py:3150-3167`). **Risk check:** no UI path can add a missing SPLIT row afterwards: Apply (`:7468`) is the only SPLIT writer, the Trade Journal form offers BUY / SELL only (`:35264`), and `split_detector.detect_split_adjustment` won't re-flag an adjusted holding (`:199-221`), so Apply never returns. The manual Rebuild preview shows only "Shares changed: X a → b" (`~37680`), and a later SELL's drift banner (`34492-34515`) points at "Fix drift → Run rebuild", which would undo the split. Auto-rebuilds are safe (`journal_rebuild.replay_check` holds on a share mismatch). |
| AtRiskBriefSilent | Two skips hide the ≤3% band, not one: the "stop already meets it" skip (`daily_briefing.py:4241`) and the minimum-step skip (`:4248-4250`). Both run before `is_critical` (`:4251`). Hard Rule #1 breaches: a bare `3.0` at `:4251`, and the "< 3%" text at `:4297` / `:4306`. **Boundary mismatch:** Signals uses `gap < POSITION_AT_RISK_GAP_PCT` (`portfolio.py:852`, also `:2372`), while the Brief (`<= 3.0`) and `position_lifecycle.py:54` (`<=`) use ≤. The constant's own comment says "≤ this" (`constants.py:651`). |
| JudgeOpinionsPartialFresh | **Corrected by the risk check:** `db.save_judgment_opinions_batch` (`db.py:5007-5036`) never raises (it catches and warns), so a failed DB write can't drop an opinion from the screen; moving the append ahead of the save fixes nothing. The real leak is an exception while the opinion is being *built*, swallowed by `except: pass` (`app.py:7607-7608`, `9689-9690`). Lines now: reset `6629`, Judge `16331`. |
| SellTriggerAutofill | Only the manual Log Trade path auto-fills the composite (`app.py:35441-35471`). Home's "Log this trim" button already stages its own `signal_context` and `followed_intent="yes"` (`app.py:~14862-14872`). **Coordination:** `trade_review._diag_signal_defying_bias` (`trade_review.py:704-760`) parses `signal_seen` for "buy" / "sell" / "hold" words, and the E3 audit (`impossible_states.py:72-77`, FROZEN 12) matches a Buy signal_seen on a SELL. A new prefill must contain "sell" and never "buy". |
| LenientTradesAnalytics, RefreshFailNoEpochBump | Both rows say "Open (R7)" in their status cell but are missing from the R7 order line. LenientTradesAnalytics has 20 real `db.load_trades()` sites in app.py, not about 19 (risk check); none feeds a sell card, and several (`8013`, `35577`, `45704`) fall back only when `trades_df` was never loaded, which a failed startup load (typed empty frame) makes nearly unreachable. RefreshFailNoEpochBump is required for SummaryPreChangeGreens to be complete: a failed post-trade refresh never bumps the epoch (`app.py` `_refresh_portfolio_cache_after_trade`), so the step-down would never fire. |
| (no row) CandidateDetDepthOnly | The R6 plan (C1 siblings) routed Grow Today's `candidate_deterioration_flag` depth-only silence (`daily_briefing.py:2252`, `:2608`; `watchlist_advisor.py:866`) to "R7", but no register row exists. It is buy-side, so it should be added as an **R9** row. |
| ScanMoversEmptyCached f/u | Current lines: `_cached_vix_read` `4774`, `_cached_price_xcheck` `4959`, `_fetch_factor_etf_returns` `5589` (also has the `iloc[:, 0]` fallback at `~5611`), `_ed_fetch_intraday` `15468`, `_tr_fetch_prices` `38472`. `_tr_fetch_prices` also writes a **price of 0** for a name with no price (`d.get("price", 0)`), which feeds open-position mark-to-market. `_cached_vix_read` feeds the risk-off regime (a sell input), so its retry change needs review. The Lock Setup residual goes with the Lock Setup retirement: close it here. |
| MacroTrimUnread | One more collapse site: Home's pre-market "TODAY'S CATALYSTS" sets `_pm["events"] = [] if _macro_events is None` (`app.py:10618`). `premarket_stance.py:66` reads `events or []`. The Debrief leg is `evening_debrief._tomorrow_setup` (`:294`, `:307`). |
| MacroGap f/u | Leg 3 is closed by owner decision N-C (`daily_briefing.py:1177`). Leg 6: close, with an architecture-doc note of the 2026-11-04 cutover (R6 precedent: name the cutover date, no version bump). Legs 1, 2 and 7 stay open. Leg 1 is now at `app.py:~28923`; leg 2 at `portfolio.py:290-311` (`resolve_sector` returns the raw `_fb`). |
| RiskNoPriceShare | The owner decision has a buy-side leg (the G-06 hold). It is the same leg as UnpricedBookBeta's G-06 leg. The planner moved it to R9; the risk check found the owner had placed it in R7 on 12-09 (and that in R9 it could miss tripwire (i)), so the owner kept it in R7 C3 on 2026-12-12 (Q6). |
| MacroGap leg 2 framing (risk check) | Grow Today's buy path already screens placeholder labels: `daily_briefing.py:1764` → `sector_fit.gate_sector` drops "nan" / "unknown" / "none" / "watchlist" via `is_placeholder_sector` before `resolve_sector`. Q9 changes the **held** side: a held row with such a label (`portfolio.py:705`) leaves sector-cap counting (`concentration_recs.py:200`, the Brief's phantom-breach exclusion `daily_briefing.py:1154`, `rec_events_capture.py:515`), so two such names can no longer form a fake "Unknown" sector that triggers a Hard Cap trim; plus the sector fed to `earnings_move_v1` (`cron_runner.py:2636`) and the readout label (`enter_now_readout.py:739`, display only). |
| SectorRetsPartial | `_sector_returns_ok` is at `app.py:5279`. It has two consumers: `8712`, Grow Today's leading sectors feeding `_sector_bonus` (buy-side ranking), and `26110`, Portfolio Overview alpha attribution (display). |
| RecsNone | Lines now: Outcomes `37043`, Trade Journal engine-trust `37272`, Recommendations History `39424`, Summary facet `17658`, Ask `52806` / `52823`. Hysteresis `9470` and first-surfaced `9325` are Grow Today inputs (buy side), so name them under R9 only. |
| ExitSignalsCachedFail | Lines `35571`, `54814`. Beyond the failed read, the cache is never refreshed inside a session, so a session that crosses the ET date never sees a new day's rows. Sibling with the same pattern: the Ask tab's `_qa_all_recs_cache_key` (`52823`). Every other `session_state[...] = db.load_*()` site uses a None-returning loader and an `is None` miss-check, so those already retry. |
| EodSavedCopyWriters residuals | Close all three: `held_stop_carry.py:244-246` lapses to unverified (fails loud); coverage None already counts as `_partial_outage` (lane red; R6 C5); the sentiment snapshot iterates withheld names (headline sentiment, not price). Leg (5) is open: `headless_alert_engine._assess_pullback` (`~2370-2401`) takes `mult` from fragility on `port_df`; rendered at `notify.py:~795-830`. |
| TrPage f/u | (1) The page size equals the server's max rows and a full page reads as failure, so it fails closed; close it. (3) and (5) are theoretical (they need more than 1,000 rows plus a concurrent delete, or a backend that ignores the offset; the safety stop raises); close both. (2) and (4) stay open, but the scale is unknown until owner check S1 is run. |
| BrokerLineStandingSurfaces | The "Awareness-lane Review trims" leg may be empty: `decision_bucket.classify_bucket` puts every `REVIEW_TRIM_TYPES` item in Act. The implementer confirms no `in_act=False` render exists (`app.py:~14773`), then closes that leg. |

---

## 1. Per-row verdicts

| Row | Verdict | Chunk |
|---|---|---|
| AtRiskBriefSilent | Build (Q1) | C1 |
| MacroTrimUnread | Build (Brief / Home in C1, Debrief in C7) | C1, C7 |
| UnpricedBookBeta K1 clause | Build | C1 |
| EodSavedCopyWriters leg (5) | Build; close the 3 residuals | C2 |
| TrPage f/u | Build (2) and (4) after S1; close (1), (3), (5) | C2b |
| RiskNoPriceShare | Build the disclosure, the sell-side note **and the G-06 hold** (owner Q6, 2026-12-12) | C3 |
| SectorTrimUnpriced | Build (wording only, size unchanged) | C3 |
| QuickResearchUnpriced | Build (buy-side display, Q4) | C3 |
| MacroGap f/u | Build legs 1, 2 (Q9) and 7 (test only); close 3 (decided) and 6 | C3, C4, C11 |
| RiskBudgetYoung | Build | C4 (pure) + C11 (captions) |
| BrokerLineStandingSurfaces | Build | C5 |
| DebriefEnterNow cause 3 | Build | C6 |
| DebriefAfterCloseHeldBuild | Build (owner option (a), widened; sibling Q8) | C7 |
| SignalComplianceTextVsBool | Build (owner: count SELL "yes" as app-followed) | C7 |
| SellTriggerAutofill | Build (Q3) | C7 |
| ScanMoversEmptyCached f/u | Build the 5 readers (`_ed_fetch_intraday` in C7, the rest in C10) | C7, C10 |
| SplitApplyFlashNotPersisted | Build (Q2) | C8 |
| RebuildStaleTradesFrame | Build (owner-added; placed here) | C8 |
| TJDeleteNoRepair | Build (owner-added; placed here) | C8 |
| TJDup f/u (2) | Build | C8 |
| ScannerHydrateFailSilent | Build (buy-side display, Q4) | C9 (pure) + C10 |
| RecsNone | Build the 5 sites | C10 |
| ExitSignalsCachedFail | Build, plus the Ask-tab sibling | C10 |
| SectorRetsPartial | Build: drop the iloc fallback, add the attribution disclosure; **ranking leg → R9** (Q4) | C10 |
| MoversPartial | **→ R9** (Q4, owner yes) | — |
| LenientTradesAnalytics | Build last; can be dropped (Q5) | C10b |
| SummaryPreChangeGreens + RefreshFailNoEpochBump | Build | C11 |
| JudgeOpinionsPartialFresh | Build (Q11) | C11 |
| N1-Readers | Build | C11 |
| AnalysisBetaEnvelopeSilent (leg B) | Build (buy-side display) | C11 |
| AnalysisGateTileJournal | Build (buy-side display) | C11 |
| OvernightFillSession | **Own batch R7J, run in lane B beside R7** (waves 5-7; its app.py site `~45449` takes one lane-A slot) (Q7) | R7J |

---

## 2. Owner data checks (read-only SQL, run before the chunks named)

**Results (owner, 2026-12-12):**
- **S1:** thesis_reviews 298, account_daily_snapshots 66, portfolio_risk_snapshots 63, account_flows 1, snaptrade_income_events 52, daily_regime 102, earnings_context 0, portfolio_thesis 19, thesis_erosion_cache 742, debate_cache 25, rec_events 505, model_predictions unmatured 292. No table is near 1,000, so nothing is truncated today. The two at ≥ 500 need no new paging: `thesis_erosion_cache` is only read filtered by ticker and score date (`db.py:6325-6380`), and `rec_events` is already read through `_read_all_pages` (`db.py:~7055`). C2b (2) stays as listed (growth-proofing).
- **S2:** BUY null 131 / no 4 / yes 113; SELL null 72 / discretionary 1 / no 10 / yes 98. Only yes / no / discretionary / null are stored, so C7's normaliser spec stands.
- **S3:** no rows; no SPLIT row exists. The Rebuild preview (opened and cancelled) showed "No realized P&L corrections needed" and "No changes: holdings already match the trade history", so no past split lost its row.
- **Q9 sector glance (still owed, before C3):** does any held name show Sector "nan", "Unknown" or "None" on Signals or Portfolio Overview? If yes, name it in C3's commit.

**S1, before C2b (TrPage f/u (2)).** Any table near 1,000 rows is truncated today by an unpaged read.
```sql
SELECT 'thesis_reviews' t, count(*) FROM thesis_reviews
UNION ALL SELECT 'account_daily_snapshots', count(*) FROM account_daily_snapshots
UNION ALL SELECT 'portfolio_risk_snapshots', count(*) FROM portfolio_risk_snapshots
UNION ALL SELECT 'account_flows', count(*) FROM account_flows
UNION ALL SELECT 'snaptrade_income_events', count(*) FROM snaptrade_income_events
UNION ALL SELECT 'daily_regime', count(*) FROM daily_regime
UNION ALL SELECT 'earnings_context', count(*) FROM earnings_context
UNION ALL SELECT 'portfolio_thesis', count(*) FROM portfolio_thesis
UNION ALL SELECT 'thesis_erosion_cache', count(*) FROM thesis_erosion_cache
UNION ALL SELECT 'debate_cache', count(*) FROM debate_cache
UNION ALL SELECT 'rec_events', count(*) FROM rec_events
UNION ALL SELECT 'model_predictions_unmatured', count(*) FROM model_predictions WHERE realized_value IS NULL;
```

**S2, before C7 (SignalComplianceTextVsBool).** Confirms the stored values the normaliser must map. Anything besides yes / no / discretionary / null changes the spec.
```sql
SELECT upper(action) AS action, COALESCE(followed_signal,'(null)') AS followed_signal, count(*)
FROM trades GROUP BY 1,2 ORDER BY 1,2;
```

**S3, informational, before C8.** Every saved SPLIT row, so the owner knows whether any past Apply lost its row silently (§0).
```sql
SELECT id, ticker, shares, price, traded_at FROM trades WHERE upper(action) = 'SPLIT' ORDER BY traded_at;
```

---

## 3. Chunks

Two lanes at most, on disjoint files. Lane A is the only lane that touches `app.py`. One Opus review at a time; nothing else runs during a commit hook (owner 12-11). No push inside a cron window: 08:00, the 09:45 / 10:45 scan, the 16:30 EOD, the broker sync, Sunday 18:00. This matters most for C2, C2b and C6.

### Wave 1

**C1 (lane A). Brief sell-side honesty: AtRiskBriefSilent, MacroTrimUnread (Brief / Home), K1 clause. Opus.**
- Files: new `stock_analyzer/stop_proximity.py` (add to `_GATE_FILES`, reason line in docs/review-policy.md), `daily_briefing.py`, `portfolio.py`, `position_lifecycle.py`, `sell_check_notice.py`, `app.py`.
- `stop_proximity.in_at_risk_band(gap) -> bool`: `gap` is a finite number with `0 < gap <= POSITION_AT_RISK_GAP_PCT` (inclusive, per Q1a). Used at `daily_briefing.py:4251` (replaces the literal), `portfolio.py:852` and `:2372`, and `position_lifecycle.py:54`. The "< 3%" text at `:4297` / `:4306` prints the constant.
- `stop_proximity.awareness_item(ticker, gap, stop, stop_type, weight, pnl_pct) -> dict`:
  - A Review item with `action {"type": "WATCH"}`, so it buckets to Awareness through the existing `classify_bucket` rule and renders through the existing `_fmt_action` WATCH branch. No new card type and no app renderer change.
  - Headline: "within {gap:.1f}% of its {stop noun} ${stop:.2f}".
  - Why, two variants (risk check; one text was false for the min-step skip, where the stop sits *below* the recommended level), passed in as a `reason` argument:
    - "meets it" skip (`:4241`): "The stop already sits at or above the tightened level, so there is nothing to change on the stop today."
    - min-step skip (`:4248-4250`): "The tightened level is less than {STOP_RAISE_MIN_STEP_PCT:g}% of the price above the current stop, too small a raise to act on, so there is nothing to change on the stop today."
    - "on the stop" is deliberate: a same-name partial Act trim may stand beside it.
  - Trigger: the existing "A close below the stop = full exit at the next open."
  - Priority "low", icon as for the approaching-stop card.
- `daily_briefing` approaching-stop loop (`:4224`):
  - Compute `is_critical` before the two skips.
  - When either skip would `continue` on an in-band name, append `awareness_item` first. Skip that when the name is in `_full_exit_tickers` or has a stop_breach card.
  - One item per name per Brief. It sits beside any deterioration Watch on the same name, since dedupe is by dimension and stop proximity is a different risk.
  - The profit-lock trim stays suppressed (Q1b).
- Signals `portfolio.py:855`: "🔴 **{T}** is within {gap:.1f}% of stop ${stop:.2f}. A close below it is a full exit at the next open." (Q1c). Grep the tests for the old string.
- MacroTrimUnread:
  - `sell_check_notice` gains `KIND_MACRO_UNREAD`, read from `si.get("macro_unread") is True`.
  - Short: "macro calendar couldn't be read". Text: "The macro-event calendar couldn't be read this run, so no pre-event trim or macro card could be raised today. Check the Economic Calendar before relying on today's calls."
  - It steps the Home chip down like K1–K5 (Q10).
  - App: `_sell_inputs["macro_unread"] = _macro_events is None` (`app.py:8209`), joined to the memo signature (`:8291`).
  - `_pm["events"]` keeps None (`:10618`); TODAY'S CATALYSTS renders "Macro calendar couldn't be read". The UPCOMING CATALYSTS strip (`~9925-9965`) shows the same chip text. `premarket_stance` gets the None and prints an "unread" input line instead of no events.
- K1 (`sell_check_notice.py:147-152`): "…the sector and single-name size limits and the portfolio beta were measured without it/them."
- `_SYNTH_SCHEMA_VER` 62 → 63 (reason: Review items may carry the at-risk WATCH; `sell_inputs` carries `macro_unread`).
- `premarket_stance` has an LLM prompt golden (`tests/test_llm_request_golden.py`, `case_premarket_stance`); if the "unread" input line changes the fixture's inputs, regenerate it.
- **Side effects of ≤ to state in the commit body (risk check Q1a; no size changes, no version bump: this is the constant's documented meaning):**
  - The danger alert is counted into `n_danger` (`app.py:8537`); any `n_danger > 0` makes `home_risk_synthesis.classify_risk_banner` (`:437`) return "Action Required", so Home's top banner changes at a gap of exactly 3.0 (any real gap in [2.95, 3.05) after the 1-decimal rounding).
  - `risk_banner_record_label` keeps "Action Required" (`:516`) → `_rag_record_label` (`app.py:8674`, `:18396`) → `portfolio_thesis.compose_thesis` `risk_posture`: the weekly thesis history row can change at 3.0.
  - The Signals nav badge (`app.py:4280`) and the `_n_danger_cache` / `_alert_list_cache` consumers.
  - The sector card's `exit_resolves` / `near_stop` (`portfolio.py:2382-2385` → `sector_trigger_text.py:151-154`): wording only.
  - Existing tension, named not fixed: a name at 2.5% with an already-tight stop raises a danger alert (Home "Action Required") while the Brief adds an Awareness item saying nothing changes on the stop.
- Q1b fact for the record: with `STOP_TIGHTEN_ATR_MULT` 1.5 and `STOP_RAISE_MIN_STEP_PCT` 1.0, the TRIM_AND_TIGHTEN profit-lock trim can fire only when ATR is under about 1.33% of price, so "keep hidden" means it almost never fires on this book (status quo; reviving it is a sell-size policy change).
- `tests/test_held_stop_switch.py:260` pins the old Signals string; update it.

**C2 (lane B). EOD pullback book line (EodSavedCopyWriters leg 5). Opus.**
- Files: `cron_runner.py`, `notify.py`, new `stock_analyzer/pullback_book.py` (add to `_GATE_FILES`).
- **Changed by Q12 (owner, 2026-12-12): keep the "~N%" line and add a caveat; never withhold it.** Withholding conflicted with the owner's 12-09 RiskNoPriceShare rule (keep the survivor figure and say what it was measured on), and C2 keeps "Most exposed", which comes from the same fragility. The figure is `fragility.mult × index_pct` (`headless_alert_engine.py:2393-2395`), a beta-weighted estimate.
- `pullback_book.state(*, held, partial_names, coverage_unverified) -> {"caveat": bool, "names": [...], "n_measured": int, "n_held": int, "unverified": bool}`, pure.
- `cron_runner` step 4 (`:2038-2060`) passes the same facts `_partial_outage` already uses (held minus priced, plus `eod_withheld`; coverage None counts as unverified).
- `render_pullback_email(pb, built_at, book_state=None)`. None, or `caveat False`, renders byte-identical to today. `caveat True` keeps the "~N%" line and adds directly under it one of:
  - "Measured on {n_measured} of {n_held} holdings; {NAME[, …]} had no live closing price."
  - "Tonight's prices couldn't be confirmed for every holding, so treat this figure as approximate."
- The S&P line is unchanged. Close the three residuals in the commit body.
- The email is sent once per day and its dedup state is saved only after a real send, so a later DST slot won't re-send a caveated line.

**C2b (lane B, after C2 and S1). TrPage f/u. Opus.**
- File: `db.py`.
- (2): route the growing loaders through `_read_all_pages`: thesis_reviews (`2448`, `2472`), account_daily_snapshots (`6760`), portfolio_risk_snapshots (`6820`), account_flows (`7065`, `7092`), snaptrade_income_events (`7605`, `7631`), plus any S1 table at ≥ 500 rows. Name the rest in the commit.
- (4): rec_events dedupe on its composite PK (take it from the docs/sql DDL).
- Close (1), (3) and (5) with the reasons in §0.

### Wave 2

**C3 (lane A). Unpriced family: RiskNoPriceShare (R7 legs), SectorTrimUnpriced, QuickResearchUnpriced, MacroGap leg 2. Opus.**
- Files: new `stock_analyzer/unpriced_share.py` (add to `_GATE_FILES`), `sector_unpriced.py`, `portfolio.py` (`resolve_sector` only), `app.py`.
- **Never** touch `build_portfolio_df` Weight (%) or `risk_window.book_returns` (the owner's restatement). The sell side keeps the survivor beta.
- `unpriced_share.estimate(holdings_rows, unpriced, priced_value)`:
  - Returns `{"pct", "names", "unknown"}`.
  - `pct` = Σ(shares × avg cost) / (priced value + that sum) × 100, labelled an estimate.
  - A name whose shares or cost can't be used (QA4) goes to `unknown`, and `pct` is None.
  - `unpriced` None returns None.
- `unpriced_share.combined_unmeasured(coverage, est)`: the young `unmeasured_pct` (on the priced denominator) × priced / (priced + estimate), plus the estimate. None when either side is unknown.
- `unpriced_share.disclosure(coverage, est)`:
  - When `est` has names: "Portfolio risk is measured on the priced part of the book (about {100−pct:.0f}%). {NAME} couldn't be priced; its weight, estimated from cost, is about {pct:.1f}%."
  - Plus, when the combined share is above `PORTFOLIO_RISK_UNMEASURED_MAX_PCT` (inclusive like `risk_window`), or when `unknown` is non-empty (fail closed): "Together with holdings too new to measure, more of the book is unmeasured than the {cap:.0f}% limit, so treat beta and volatility as incomplete."
  - Rendered beside `risk_window.display_note` at `app.py:11175`, `11190`, `20451` and `20834`.
- Sell-side note at render time (no Brief change), on Home's risk-off card, the Tune-up beta card and the Risk Analysis beta tile: "Measured on about {X:.0f}% of the book; {NAME} couldn't be priced."
- `sector_unpriced.sell_card_note(sector, unpriced)`. Rendered at `app.py:13862` (Home) with `_synth_unpriced` (`8202`) and at `21264` (Risk Analysis) with `buy_check_state.unpriced_holdings`. Size unchanged.
  - Same sector, or `UNPRICED_ALL`: "This sector's weight leaves out {NAME}, which couldn't be priced, so its real weight is likely higher than shown; the trim is sized on the priced part."
  - Any other sector: "{NAME} couldn't be priced, so this weight is measured on the priced part of the book and can read slightly high."
- QuickResearchUnpriced (`app.py:11277-11302`): a caption from `sector_unpriced.decide(sector, unpriced, lane="analysis")["reason"]` under the sector weight. No size.
- **G-06 hold (owner Q6, 2026-12-12; decision of 2026-12-09 in the RiskNoPriceShare row):** the unpriced weight counts toward `PORTFOLIO_RISK_UNMEASURED_MAX_PCT` for the buy-side beta gate. When `combined_unmeasured` is above the cap (inclusive, like `risk_window`), or `est["unknown"]` is non-empty (fail closed), G-06 treats the book beta as unmeasured and holds a high-beta buy, exactly as it does for an over-cap young holding today. This also closes UnpricedBookBeta's G-06 leg. The sell side never reads it. **Planner-light pass before the build:** which G-06 module(s) take the input (`beta_fit_gate.py` and its callers via `buy_check_state`), how `unpriced_share` reaches them on Home and the cron lanes, and the hold wording. Note for the record: cost basis understates a big winner's real weight, so the 10% limit is judged on cost.
- MacroGap leg 2 (Q9): `resolve_sector` sends `sector_vocab.is_not_a_sector(_fb)` to `UNCLASSIFIED_SECTOR`. The commit states the held-side effect (§0 framing row): such a name leaves sector-cap counting, so a fake "Unknown" sector can no longer trigger a Hard Cap trim (a sell-card membership change, in the safe direction), and the `earnings_move_v1` sector changes from the cutover date (name it in the leg-6 doc note too). Name any held name from the owner's Q9 glance.

**C4 (lane B). RiskBudgetYoung pure part + MacroGap leg 7. Reviewed with C3 (risk check: it reaches a DB write).**
- `portfolio_intelligence.risk_budget` (`:316-389`) builds the matrix from `risk_window.classify_holdings(held_data, tickers, min_returns=BETA_MIN_RETURNS)` counted only. It returns additive `left_out` and `n_days`; existing keys are unchanged.
- Leg 7: a test pinning the `isin` crossing (`daily_briefing.py:~4691`) for a translated held row.
- **Risk check:** `risk_budget` feeds `structural_scanner.blast_radius` and `db.save_structural_scan_cache` (`app.py:23915-23921`), a DB write. It stays safe only because `_ss_record_ok` blocks saving on a partly measured day, so C4 goes to the Opus reviewer with C3 (same wave), and the reviewer confirms that guard.

### 3a. C3 G-06 wiring design (planner-light, 2026-12-12, Opus planner claude-opus-5-5 against 3ce3b10e)

This section is the C3 build spec for the G-06 leg and supersedes the C3 bullets above where they differ. Owner questions in it are answered in §5a (Q14, Q15).

DESIGN VERDICT: PROCEED WITH CHANGES

The G-06 leg can be built without a per-surface comparison and without touching `risk_window.book_returns`, `build_portfolio_df` Weight (%), `port_risk` or `fragility`. Every G-06 consumer already takes the pair `{portfolio_beta, fit_state}`. So one producer function can blank `portfolio_beta` when the unpriced weight puts the unmeasured share over the cap. That is exactly how an over-cap young holding reaches G-06 today: `book_returns` gives None, the beta is None, and the result is `beta_unknown`.

Four changes to the §3 C3 text:
- (a) Use one producer seam, not edits per surface.
- (b) Two surfaces pass ticker strings with no cost, so they need a `cost_rows` input.
- (c) The disclosure and the G-06 gate share one over-cap test.
- (d) The line numbers below are current; app.py moved +32 lines after 0c9bdf73.

All reading was against HEAD 3ce3b10e.

#### Q1. How G-06 holds today when a young holding is over the cap

The book beta becomes None because `risk.compute_portfolio_risk_metrics` → `risk_window.book_returns` (risk_window.py:332-334) returns None when the share is above `PORTFOLIO_RISK_UNMEASURED_MAX_PCT` + 1e-9. At-cap is still measured.

`beta_fit_gate.decide` (beta_fit_gate.py:64-92) then runs in this order:
1. A readable breach blocks.
2. A fit that isn't ready/flat gives `fit_unknown`.
3. A flat fit passes.
4. Both betas read: pass.
5. Otherwise, if `buy_check_state.beta_leg_could_bind` (buy_check_state.py:419-440) is true (ticker beta above `TICKER_BETA_CRITICAL`, or unread), the result is `beta_unknown`. Otherwise pass.

So only a high-beta buy is held. That is calm-posture correct.

G-06 call sites and where each gets its beta:
- **Home Grow Today (picks, adds, ETF):** app.py:8148-8157 `_brief_beta_fit(_pr)` builds `beta_or_none(_pr["beta"])` and `fit_state(holdings_df, port_df)`. It flows to `daily_briefing._beta_decision` (daily_briefing.py:1287-1297), used at 1378-1390 (adds), 2101-2120 (picks), 2556-2561 (ETF) and 3088/3112 (adds text).
- **Watchlist (app):** the beta comes from app.py:32704-32705 (Home `_port_risk_cache`) or 32722-32728 (self-built risk). `fit_state` is at 32732. The `ctx` is at 32928/32933. `watchlist_advisor._portfolio_risk_gate` (watchlist_advisor.py:249 breached, 311-323 `beta_unknown`) and `watchlist_fit_source.beta_note` (32787) consume them.
- **Analysis:** app.py:29094 `redeploy_buy_check.beta_fit_inputs(_an_risk_cache, _an_last_held, _an_pdf)` feeds `analysis_fit_hold.apply`/`etf_hold` (analysis_fit_hold.py:170-190), which go through `watchlist_advisor.portfolio_fit_hold`.
- **Redeploy headline / Signals buy check:** app.py:3022 (`_redeploy_buy_check` → `beta_fit_inputs`). It is called from 14540 (Home headline; `held_rows` = holdings_df) and 20160 (Signals; `held_rows` = `_last_held_tickers`, which are strings). `redeploy_buy_check.decide` runs at 434, with wording in `_beta_legs` at 252-284. Sites 14537 and 19992 read only `["fit_state"]`, and that is unaffected.
- **Cron picks lanes (scan cron_runner.py:2968, intraday 3619):** headless_alert_engine.py:1180-1185.
- **Cron Watchlist lane (scan, 3017):** headless_alert_engine.py:1600-1607 (`portfolio_beta`, `beta_read` → `gate_degraded` 1626 → the email box at notify.py:1577-1606), with the `ctx` at 1783/1786.
- **entry_eligibility:** not a G-06 caller. It only words the kinds (`_FIT_HELD_KINDS` 790-791, text at 906), so it inherits the change.
- **gate_ledger:** `beta_unknown` is never ledgered (gate_ledger.py:77-78). G-06g covers the blocked buckets only (102-103), and the Watchlist "beta" kind maps to G-06 (258).

#### Q2. The minimal single decision

New file `stock_analyzer/unpriced_share.py`, added to `_GATE_FILES` with its reason line in docs/review-policy.md. It is pure: no clock, never raises, and imports only constants and `buy_check_state`.

- `priced_value(port_df)`: the sum of `Market Value` over the frame. It returns None if the result is not finite or is ≤ 0.
- `estimate(holdings_rows, unpriced, priced_value)` returns `{"pct", "names", "unknown"}`. It accepts the same row shapes as `unpriced_holdings`.
  - Shares are read from `Shares`/`shares`; cost from `Avg Cost ($)` (the holdings_df column) or `avg_cost`.
  - A name whose shares are unreadable, or whose cost is missing, ≤ 0 or NaN, goes to `unknown`. So does a string row. Then `pct` is None.
  - If the priced value is None while names exist, every name goes to `unknown`.
  - `unpriced` None returns None; `{}` returns pct 0.0 with no names.
- `combined_unmeasured(coverage, est)` = young × (1 − pct/100) + pct. Young is `coverage["unmeasured_pct"]`, and it must be finite. The result is None if either side is unknown.
- `over_cap(coverage, est)` is the ONE predicate, read by both the disclosure and G-06.
  - True when est has names AND any of: `unknown` is non-empty, combined is None, or combined > `PORTFOLIO_RISK_UNMEASURED_MAX_PCT` + `_SHARE_EPS`.
  - `_SHARE_EPS` = 1e-9, a float tolerance only, with the same comment as risk_window.py:44-46.
  - False when there are no names, or when est is None. In that case `fit_state` is not ready, so G-06 already holds as `fit_unknown`.
- `beta_fit(port_risk, held_rows, port_df, *, cost_rows=None)` returns `{"portfolio_beta", "fit_state", "beta_unpriced"}`.
  - `pb = beta_or_none(port_risk["beta"])` and `fs = buy_check_state.fit_state(held_rows, port_df)`, both unchanged.
  - Only when pb is readable, fs is ready and `fs["unpriced"]` is non-empty: compute `est = estimate(cost_rows if cost_rows is not None else held_rows, fs["unpriced"], priced_value(port_df))`.
  - If `over_cap(port_risk.get("coverage"), est)` is true, set `portfolio_beta` to None and `beta_unpriced = {"names", "unknown", "pct", "combined_pct"}`. Otherwise `beta_unpriced` is None.
  - `fit_state` is never modified. `port_risk` is never mutated.
  - Any exception gives `portfolio_beta` None and `fit_state` as `fit_state(...)` (or unknown). That fails closed.

Signature changes. Old behaviour is kept whenever no holding is unpriced.
- `redeploy_buy_check.beta_fit_inputs(port_risk, held_rows, port_df, *, cost_rows=None)` becomes a one-line delegate to `unpriced_share.beta_fit`. This is the existing gate file, and its 4 callers keep the name.
- Wiring, with no comparisons, so `POLICY_DECISION_IN_RENDER` stays clean:
  - Home app.py:8154-8157: the `_brief_beta_fit` body becomes `unpriced_share.beta_fit(_pr, st.session_state.get("holdings_df"), port_df)`.
  - Watchlist app.py:32699-32734: keep a `_wl_port_risk` (Home's cache, the self-built `_wl_fit_risk`, or None), then derive `_wl_port_beta` and `_wl_fit_state` from one `beta_fit(_wl_port_risk, _wl_hold_rows, frame-or-None-when-FLAT)`. The FLAT and self-build failure paths must stay byte-identical.
  - Analysis app.py:29094: add `cost_rows=st.session_state.get("holdings_df")`.
  - `_redeploy_buy_check` app.py:3022: add the same `cost_rows=`.
  - headless_alert_engine.py:1180-1185 and 1600-1607: call `beta_fit(ctx port_risk, holdings rows, port_df)`. `portfolio_beta` and `beta_read` take the masked value.
  - When `beta_unpriced` is set, log it with logging.info, not `errors`.

Where the inputs come from:
- **Home:** holdings_df rows (Ticker / Shares / Avg Cost ($)), `port_df` (Market Value) and `_pr["coverage"]`. These are the same inputs `_synth_unpriced` (8202) uses.
- **Cron:** every lane knows. `_build_context` carries holdings_df, port_df and `port_risk`, which has `coverage` (headless 420-470). The Watchlist lane does its own strict holdings read (1564).
- **Analysis (29045) and Signals (20160):** they pass `_last_held_tickers`, which are strings with no cost. Without `cost_rows` they would fail closed and hold every high-beta Buy while Home passes. `holdings_df` is loaded at app start (3946-3960; a failed read hard-stops the app). Costs come from it; the name set still comes from Home's frame. If Home's risk cache is stale, Analysis already gets pb None, so the two freshness sources never combine on a live verdict.

#### Q3. Hold wording

My recommendation is to reuse the existing wording: no new owner sentence.
- The masked beta lands on the existing `beta_unknown` text. That is `beta_fit_gate.hold_text` ("Held — portfolio beta couldn't be checked: the book's beta couldn't be computed. …"), `watchlist_advisor.beta_unknown_why`, `redeploy_buy_check._beta_legs`, `watchlist_fit_source._BETA_NOTE_TEXT` and the email "Portfolio-beta fit check unavailable" box.
- This matches the young case, which doesn't name ANT either.
- The unpriced name is already shown on each surface:
  - Watchlist banner: `watchlist_fit_source.banner` with `unpriced`.
  - Email box: `book_unpriced_line` is appended to the same box (notify.py:1603-1604).
  - Home and Risk Analysis: the C3 disclosure.

#### Q4. Interactions

- **Risk-off and beta sell cards:** unchanged. `port_risk`, `fragility`, `risk_off_armed` and the Tune-up beta card are never read through `beta_fit`. A parity test is required.
- **gate_ledger:** no new kind and no version bump. A survivor-beta breach on an over-cap book becomes an unledgered `beta_unknown` instead of a G-06/G-06g row, the same as the young case. The commit should name this.
- **coord_freshness:** no new cache.
- **`_SYNTH_SCHEMA_VER`:** no bump needed. The output shape is unchanged (`beta_unknown_picks` already exists). The memo signature already carries the unpriced map (app.py:8271), Avg Cost and the risk build. A deploy restarts the process. This agrees with §6 "only C1 bumps". The pin in tests/test_beta_gate_grow_today.py:499-505 (`_brief_beta_fit` body: `_get_or_offline(_pr, "beta")` and `buy_check_state.fit_state(`) must be updated to the new call. The regex at tests/test_analysis_fit_hold.py:420 must accept the `cost_rows` kwarg.

#### Q5. Time-context matrix

- `unpriced_share` has no clock. A weekend, holiday, pre-open or after-hours visit judges on the last close plus cost, the same as a weekday.
- A trade logged a day late counts at shares × cost if it is unpriced.
- Home (08:00) and the cron (10:45 / ~11:30) can disagree when a provider fails in only one of them. Each decides on its own read. The hold is an abstention that clears "at the next Home build or scan that can read it". This already happens for beta reads; acceptable, and it should be named.
- The Home memo rebuilds when the unpriced map changes. Intraday price drift of the 10% line is judged at build time, like every memoised gate.

#### Q6. Gate files touched (one Opus review for the whole C3 chunk)

- New: unpriced_share.py
- redeploy_buy_check.py
- headless_alert_engine.py
- sector_unpriced.py
- portfolio.py (`resolve_sector`)
- app.py (not in `_GATE_FILES`, but review is required anyway)

beta_fit_gate.py, buy_check_state.py, watchlist_advisor.py, analysis_fit_hold.py and risk_window.py are NOT edited.

#### The rest of §3, checked against the code

- `estimate`, `combined_unmeasured` and `disclosure`: as spec'd, plus the cost keys, the `over_cap` predicate and the priced-value rule above.
- Disclosure render sites, current lines:
  - Home app.py:11207 (measured branch, `_port_risk_cache` coverage) and 11222 (live unmeasured branch).
  - Risk Analysis 20483 and 20866.
- `sell_card_note` sites, current lines: Home ~13893-13900 (beside `trim_unscored_note` in the Hard Cap body) and Risk Analysis ~21294-21300.
- QuickResearchUnpriced is now app.py:11309-11334. `sector_unpriced` lane "analysis" exists (sector_unpriced.py:39).

USER DECISIONS NEEDED:
  - Hold wording: reuse the existing "portfolio beta couldn't be checked: the book's beta couldn't be computed", the same as the young case? Recommend yes. A clause naming the holding would touch 4 wording sites. If wanted, the proposed text is "{NAME} couldn't be priced, and with it more of the book is unmeasured than the 10% limit". That is new wording; recommend parking it as an R8 row.
  - Confirm (it follows from "exactly as for an over-cap young holding"): when the survivor beta is itself above 1.4 and the unpriced share is over the cap, the hold reads "couldn't be checked" with no G-06 ledger row, not a measured G-06 block. Recommend yes.
  - Before deploy, read-only checks:
    - (a) Any holdings row with shares > 0 and Avg Cost ($) ≤ 0 or null? **Owner ran it 2026-12-12: no rows** (the table also has `check (shares > 0)` / `check (avg_cost > 0)`). Under the owner's fail-closed rule that would hold every high-beta buy from deploy onward.
    - (b) Any holding that is regularly unpriced and over ~10% at cost?

PLAN:
  1. unpriced_share.py pure functions (`priced_value`, `estimate`, `combined_unmeasured`, `over_cap`, `beta_fit`, `disclosure`, sell-side note) plus tests; add to `_GATE_FILES` and the review-policy line — [decision-bearing] — new stock_analyzer/unpriced_share.py, .claude/hooks/pre_tool_checks.py, docs/review-policy.md
  2. `beta_fit_inputs` delegate plus `cost_rows`; both headless sites — [mechanical, gate files → review] — redeploy_buy_check.py, headless_alert_engine.py
  3. app.py wiring: `_brief_beta_fit`, the Watchlist block, Analysis and `_redeploy_buy_check` `cost_rows`; the disclosure and `sell_card_note` render sites; QuickResearch caption — [mechanical; screenshot legs] — app.py
  4. `sector_unpriced.sell_card_note`; `resolve_sector` MacroGap leg 2 — [decision-bearing] — sector_unpriced.py, portfolio.py
  5. Update the pinned AST tests (test_beta_gate_grow_today.py:499-505, test_analysis_fit_hold.py:420) — [mechanical]
  6. Docs: the G-06 F-ID in requirements.md (grep "G-06"), the User Guide G-06 line, the register rows RiskNoPriceShare and UnpricedBookBeta (G-06 leg closed), and the plan Status — [lead, policy text]

RISKS / COORDINATION:
  - Any G-06 producer that is not routed through `beta_fit` fails open for the unpriced leg. An AST test is needed that pins both ends.
  - String-row surfaces (Analysis, Signals) without `cost_rows` would hold too much and disagree with Home.
  - When the unpriced leg masks the beta, the email box text "could not be computed headlessly" is a reused, generic sentence. The appended unpriced line gives the reason.
  - Cost basis understates a big winner's weight, so the 10% limit is judged on cost (owner-noted).

TESTS THE BUILD MUST INCLUDE:
  - `estimate`: 15% unpriced (P = 85,000, E = 15,000) gives 15.0. Unknown cases: string row, cost 0/NaN/missing, shares None, P ≤ 0. `unpriced` None gives None; `{}` gives 0.0.
  - Boundary through `over_cap` and Grow Today: E = 10,000 on P = 90,000 (10.0%) is not held; E = 10,001 is held; a float sum that lands on 10.0 is not held.
  - Young plus unpriced, rescaled: young 5.2 + 5% = 9.94, not held (a plain sum would hold it); young 6.0 + 5% = 10.7, held.
  - Unknown cost is held. Coverage None or missing with names is held.
  - Owner 12-09 test, at Brief level: one 15% unpriced name (in a different sector from the pick) with a β 2.0 pick ends up in `beta_unknown_picks`. A β 1.5 pick passes. Risk-off cards, `risk_off_armed`, `port_risk` (deep-equal, not mutated) and every card size are identical to the fully priced build.
  - A priced book below the cap is unchanged: pb 1.2 passes; pb 1.5 with β 2.0 still gives a G-06g ledger row. Masking a survivor breach produces no ledger row.
  - Watchlist `_portfolio_risk_gate` through `analysis_fit_hold.portfolio_ctx(beta_fit(...))` gives `beta_unknown`, hard.
  - Cron and Home agree: `compute_morning_picks` and `compute_watchlist_entries` on a stubbed `ctx` hold the same β 2.0 name, with `beta_read` False.
  - `cost_rows` with string `held_rows` gives the same verdict as full rows.
  - Weekend visit with one provider failing (Friday-close frame) matches the weekday result; an AST check that unpriced_share imports no clock.
  - Exception inside `beta_fit` gives `portfolio_beta` None.
  - An AST test that every G-06 producer calls `unpriced_share.beta_fit` / `beta_fit_inputs`, and no hand-built `"portfolio_beta": …beta_or_none(` remains in app.py or headless.
  - Plus §6 C3's disclosure, `sell_card_note` and `resolve_sector` cases as written.

Key files:
- c:\Users\ajay.x.ku\python-lab\python-lab\stock_analyzer\beta_fit_gate.py
- c:\Users\ajay.x.ku\python-lab\python-lab\stock_analyzer\buy_check_state.py
- c:\Users\ajay.x.ku\python-lab\python-lab\stock_analyzer\redeploy_buy_check.py
- c:\Users\ajay.x.ku\python-lab\python-lab\stock_analyzer\headless_alert_engine.py
- c:\Users\ajay.x.ku\python-lab\python-lab\stock_analyzer\watchlist_advisor.py
- c:\Users\ajay.x.ku\python-lab\python-lab\stock_analyzer\analysis_fit_hold.py
- c:\Users\ajay.x.ku\python-lab\python-lab\stock_analyzer\risk_window.py
- c:\Users\ajay.x.ku\python-lab\python-lab\app.py
- c:\Users\ajay.x.ku\python-lab\python-lab\docs\plans\r7-failed-reads.md

### Wave 3

**C5 (lane A). BrokerLineStandingSurfaces. Opus.**
- Files: `broker_qty_check.py`, `app.py`.
- `broker_qty_check.standing_line(tmap, ticker, *, trim_shares, dollar_sized=False, fmt=None)`: reuses `card_line(..., _REVIEW_LINE_KIND, has_size=...)`, or `_neutral_review_line` when dollar-sized.
- `broker_qty_check.prefill_note(entry, ticker, trim_shares, fmt)`. It never changes the prefilled number (blank beats a forced guess).
  - `rh_none`: "Robinhood showed no {T} shares {when}. If you already sold the whole position, log all {N} shares from your journal, not just this trim."
  - `rh_less`: "Robinhood showed {n} shares {when}, fewer than your journal's {N}; log what you actually sold."
- Map source: `_get_or_offline(st.session_state, "_broker_drift_cache")`. None means no line. Standing pages make no all-clear claim.
- Sites:
  - Signals trim actions (`~19684-19768`)
  - Catalyst Watch earnings trims (page `47945-48240`)
  - Rebalancer (Portfolio Overview `_pa_tab_rb`, from `24231`)
  - Tune-up cards (Home `~15226-15300`)
  - Risk Analysis rec cards (`~21220-21270`)
  - Log this trim (`~14872`, caption under the button)
- The Awareness leg is closed per §0 if confirmed.

**C6 (lane B). DebriefEnterNow cause 3. Opus. Reviewed in the same wave as C7 (the owner wants it with the Debrief pair).**
- Files: new `stock_analyzer/debrief_unprompted.py` (add to `_GATE_FILES`), `debrief_advisor.py`, prompt golden.
- `unprompted(trades_week, entry_calls_window, exit_signals_df, *, exit_unavailable)`, pure. Two outputs:
  - BUYs with no matching entry call inside the existing acted window (the C2 shared rule's constant; no new constant).
  - SELLs with no exit_signals row inside `EXIT_SIGNAL_ACT_WINDOW_DAYS`.
- Wording, no "against" unless shown:
  - "Bought {T} with no app entry call in the days before."
  - "Sold {T} with no app sell signal on record."
  - Suffix "; the app's last call on it this week was a buy" only when a buy-type rec for that name exists in the week.
- `exit_unavailable` produces "couldn't check sells: protective-signal history unreadable", never "none". Regenerate the prompt golden.

### Wave 4

**C7 (lane A). Debrief pair + SellTriggerAutofill + `_ed_fetch_intraday` + the macro Debrief leg. Opus (a history field is written).**
- Files: new `stock_analyzer/followed_signal.py`, new `stock_analyzer/sell_trigger_prefill.py` (add to `_GATE_FILES`), `evening_debrief.py`, `trade_review.py`, `decision_journal.py`, `app.py`.
- `followed_signal.normalise(v)`: True / False pass through; "yes" → True, "no" → False; "discretionary", blank, None or anything else → None (S2 confirms).
- Readers that switch to it:
  - `evening_debrief.py:268-269`
  - `app.py:15677`
  - `trade_review.py:85-88`
  - `app.py:32184`
  - `decision_journal.py:~96` (fix the class: one meaning everywhere)
- Track Record caption: "For a sell, 'followed' includes acting on the app's stop or exit rule."
- **Changed by Q8 (risk check, owner 2026-12-12):** make `entry_day_view._hold_kind` (`:134-141`) public and use it as the one classifier; no third one. `evening_debrief._plan_vs_reality` returns `held_baseline` for every kind it returns **except** `trend` (the policy trend hold keeps today's text; a bear day isn't an `entry_hold`). The phase set includes `tone_freshness.PHASE_EARLIER_DAY` (`:259`, `:295`) and the kinds include `trend_unread` (a failed read, R7's subject).
  - With a phase: "Your latest Home build is from {after the close | before the open | while the market was closed | an earlier day}, so Grow Today was held and today's picks can't be graded from it."
  - Unread kind, no phase (macro / trades / tone / trend unread): "Grow Today was held in your latest Home build ({short reason}), so today's picks can't be graded from it."
  - `app.py:15563` / `:15622` render it instead of "No Go signals…" / "No composite-filtered names…".
  - After R3 a pre-open build expires at 09:30, so the `pre_open` branch shows only on a Debrief opened before the open; `after_close` is the real case.
- `_ed_fetch_intraday` (`15468`) returns None on failure, not cached, and the grade says "today's move couldn't be read".
- `_tomorrow_setup(None)` says "Macro calendar couldn't be read" (the MacroTrimUnread Debrief leg).
- `sell_trigger_prefill.default_for_sell(ticker, trade_date, today_et, reduce_calls, reduce_fresh)`:
  - Returns text only when `trade_date == today_et`, `reduce_fresh` (`coord_freshness.classify` FRESH on `_reduce_calls`), and the name's item kind or type maps.
  - Map: stop_breach "Sell trigger: stop breach"; deterioration_exit "Sell trigger: deterioration EXIT"; deterioration_trim "Sell trigger: deterioration TRIM"; risk_off_derisk "Sell trigger: risk-off trim"; sell_signal "Sell signal (composite)"; risk "Sell trigger: risk limit"; review trim types "Sell trigger: Brief trim".
  - Anything else returns None. The app then pre-fills "Composite: {Signal} · Score {n}/100" (Q3) for a trade dated today, and **blank** for a backdated trade (blank beats a forced guess; today's composite is not the backdated day's).
  - **Enforced at save, not only at prefill (risk check Q3):** `_tj_signal_seen` is a keyed `text_input` (`:35470`) under the date widget (`:35320`) and the BUY/SELL radio (`:35264`), so a date change or a flip to BUY after the prefill keeps the stale text. A BUY saved with "Sell trigger: …" and followed 'yes' would hit E3's BUY branch (`docs/sql/impossible-states-audit.sql:316-320`) and push the frozen count past 12. Where the record is built (`app.py:36449`), keep a "Sell trigger" text only when action is SELL and the trade date equals `today_et`; otherwise fall back as above. Test the record-building step, not only the pure helper (a pure `sell_trigger_prefill.keep_at_save(text, action, trade_date, today_et)` makes it testable).
  - **Sibling (risk check):** Home's "Log this trim" stages `"{_act_label}: {_act_text}"` (`app.py:14868`), which has no "sell", so `_diag_signal_defying_bias` counts it as neither. Give it the same "Sell trigger: Brief trim" prefix (keep the action text after it).
  - Other `signal_seen` readers to name in the commit: `decision_context` (`:36390`, saved), the Track Record display (`:38873`, `:39339`), `evening_debrief.py:82`.
  - Owner note: `home_currency.plan_expiry` drops `_reduce_calls` at the 09:30 flip, so a pre-open Brief followed by a sell at the open falls back to "Composite:" unless Home was rebuilt after 09:30.
- DoD #8: document in architecture.md the date `signal_seen` on manual SELLs started carrying the trigger.

### Wave 5

**C8 (lane A). Journal integrity: SplitApplyFlashNotPersisted, RebuildStaleTradesFrame, TJDeleteNoRepair, TJDup f/u (2). Opus.**
- Files: new `stock_analyzer/split_row_notice.py` (add to `_GATE_FILES`), `trade_confirm.py`, `app.py`.
- Split Apply:
  - Check `db.save_trade(...)`'s return (`app.py:7466`); False takes the same branch as an exception.
  - On failure set `_split_row_unsaved[TICKER] = {"split_date", "ratio_str", "record"}`, where `record` is the full SPLIT trade record Apply tried to save (transient UI state, like `_split_apply_flash`; not a coordination cache).
  - Rendered every Home run in `_alert_ph_split` with `_home_notice("split", "warning")`: "{T}'s split was applied to holdings, but its SPLIT row isn't in the trade journal. Save it now; until it's saved, don't use 'Rebuild from trades': replaying the pre-split buys would put the old share count back."
  - **Retry (Q2 as revised; the UI has no other way to add a SPLIT row):** a "Save the SPLIT row now" button under the notice calls `db.save_trade(record)` again. True: reload trades (`_reload_trades_after_write()`), pop the entry, show a one-shot success. False or an exception: keep the notice and say the save failed again.
  - `split_row_notice.still_missing(entry, trades_df)` returns True / False / None. None (journal unread) keeps the notice with "can't confirm yet". The notice clears on False: a SPLIT row for the ticker whose ET trade date (`trade_time.et_trade_date` on `traded_at`) is on or after `split_date`. Not `applied_on`: `traded_at` is the DB's UTC `now()`, so an Apply after 20:00 ET carries the next UTC date.
  - **Rebuild-preview split check (Q2 as revised; cross-session guard):** a pure `split_row_notice.preview_split_warnings(changes, trades_df)`. For each changed ticker whose held / replay share ratio equals a whole split ratio (2:1, 3:1, 1:2 …, within rounding) and which has no SPLIT row after its last BUY, it returns a warning: "{T}: applying this would change {a} → {b} shares, exactly a {ratio} split. If {T} split since you bought it, its SPLIT row is missing from the journal and applying would undo the split." The preview shows it and requires an explicit tick before Apply. No extra DB read. Wired at the manual preview (`app.py:~37680`); the drift banner's "Fix drift → Run rebuild" path lands on the same preview.
- RebuildStaleTradesFrame: at the four sites (`37535`, `37733`, `38008`, `38367`), after the `update_trade_realized_pnl` loop, call `_reload_trades_after_write()`, then pop `_tj_drift_checked` / `_tj_drift_state`. Delete any pre-loop `trades_df` assignment.
- TJDeleteNoRepair (`app.py:~37432`) appends: "Daily account figures already saved for days this trade was in the journal keep it; the nightly repair adds late trades but never removes deleted ones."
- TJDup (2): `app.py:36614` `except` sets `trade_confirm.check_error()` (`{"state": "error", ...}`). `_findings` maps it to `TITLE_CHECK_ERROR`, "Couldn't check for a duplicate: the check itself failed. Look at the trade history before confirming." It is info only and never blocks.

**C9 (lane B). Pure parts for C10. Opus (db, scan_freshness).**
- `db.load_scanner_cache_result()` returns `("ok", payload) | ("none", None) | ("failed", None)`; `load_scanner_cache` is kept for other callers.
- `scan_freshness.decide(meta, now, read_failed=False)`: meta None plus read_failed gives `why="read_failed"`. `hold_banner`: "⏸ No new-position sizes: the saved scan couldn't be read. New picks return after a successful read, the next scan or a Refresh Signals once the market is open."
- A pure `sector_fund_coverage(requested, frame) -> missing list`, in a non-gate util module.

### Wave 6

**C10 (lane A). Failed-read loaders. Reviewed with C9 (Opus; the VIX retry is a sell input).**
- RecsNone: `load_recommendations_or_none` at the 5 sites. Caption: "Recommendation history couldn't be read, so this section is empty for now; that doesn't mean there were none." The Ask cache stores non-None only.
- ExitSignalsCachedFail and the `_qa_all_recs` sibling go through a new `util.day_cached_or_none(state, prefix, loader, today)`: key `{prefix}_{ET date}`, stores non-None only. On None the behaviour captions say "Exit-signal history couldn't be read, so this can't say whether a signal was active."
- The 4 remaining readers use the `_ok`-raises plus None-wrapper pattern (precedent `_fetch_sector_returns`):
  - VIX: consumers already read None as unread; only the 30-minute cached failure goes. State the wrapper's TTL (risk check): follow the precedent `_fetch_sector_returns`, which caches None for 300 s, so a Yahoo outage doesn't turn every rerun into a VIX refetch.
  - Price cross-check: None shows a "cross-check couldn't run" caption; `_xc_bad_prev_tickers` stays `set()` by contract.
  - Factor ETFs: drop the iloc fallback; None means don't store `_pi_factor_tilt_cache`.
  - `_tr_fetch_prices`: drop non-positive prices; the review marks those positions unpriced.
- SectorRetsPartial: delete `close.iloc[:, 0]` (`5298`). Attribution (`26110`) captions the missing funds' sectors as blank Alpha vs Sector. The leaders leg goes to R9 per Q4. **Say in the commit (risk check Q4):** this deletion is already a buy-ranking change. Today a missing fund gets the first fund's prices, and `:8712` ranks the top 3 by 1W into `_sector_bonus`, so a duplicated sector drops out of the leaders and a real one can move up. Safe direction, and moot while the trend hold binds; R9's "a partial read means leaders not checked" completes it.
- ScannerHydrate wiring (`3870-3876`): set and clear `_scanner_cache_read_failed`. A later successful rehydrate clears it.

**C10b (lane A, last; can be dropped, Q5). LenientTradesAnalytics. No Opus unless a site feeds a sell card; the implementer re-checks each.** The 20 `db.load_trades()` sites move to the strict read, with a caption on None. Fallbacks that run only when `trades_df` was never loaded (e.g. `8013`, `35577`, `45704`) are closed as unreachable rather than captioned; `8013` (winner profile) already returns None below its minimum sample.

### Wave 7

**C11 (lane A). Summary / Judge / Analysis / Intelligence displays. Opus.**
- SummaryPreChangeGreens: a new `home_currency.summary_green_state(memo_state, cache_state)`. This grows a gate module, accepted on purpose: `home_currency` owns every sibling step-down.
  - It covers Active Vetoes (`18026-18029`) and the ALL HELD badge (`18539`). A stale state reads "Not re-checked since your holdings changed; open Home."
  - Signals Diversification (`19818`) runs `coord_freshness.classify` on `_div_recs_cache`. Not FRESH reads "Diversification was last checked before your holdings changed; open Home to re-check."
- RefreshFailNoEpochBump: `_bump_coord_epoch()` in both failure branches of `_refresh_portfolio_cache_after_trade`.
- JudgeOpinions (§0 corrected; no reorder of append and save, which fixes nothing): a build exception (today `except: pass` at `app.py:7607-7608`, `9689-9690`) records the witness in `_judgment_capture_failed` (reset with the list each Home run; register in `coord_freshness` with the same producer, tier and surface as `_judgment_opinions_today`). The Judge warns: "This run couldn't capture: {witnesses}. The verdict below leaves them out."
- N1-Readers: `account_row_trust.exclude_stale_rows` masked copy at `44531`, `16762` and `46128`, using the strict trades. On None, use the existing "couldn't check" line pattern from `46221`.
- AnalysisBetaEnvelopeSilent: an else-branch at `30886`: "Beta envelope not checked: portfolio beta isn't available in Home's latest build." plus `risk_window.display_note(coverage)` when present. A ticker beta of None reads "this stock's beta isn't available".
- AnalysisGateTileJournal: `entry_eligibility.analysis_gate_tiles` gains "Journal: couldn't be read" (`trades_unread`) and "Sold today" (`sold_today`) tiles, from the hold state already passed at `30741`.
- RiskBudgetYoung captions at `22302`, `22425`, `23631`, `23825`: "Measured on {N} holdings over {D} trading days; left out: {T} (too few days of history)."
- MacroGap leg 1 (`~28923`): the `except` sets `error: True`, and `macro_sector_gate` words it "sector couldn't be resolved", not "no sector label from the data provider".

**C12. Docs, no review.**
- Register closes and moves (§0, §1).
- New R9 row CandidateDetDepthOnly; move MoversPartial, the SectorRets leaders leg, the recommendation hysteresis / first-surfaced pieces and RiskNoPriceShare's buy-side note to R9 (the G-06 leg is built in C3). New R7J row line for OvernightFillSession.
- Shipped-log; this plan's Status.
- architecture.md: K6 kind, the `signal_seen` cutover, the at-risk WATCH item, the unpriced disclosure.
- requirements F-IDs: Brief Monitoring at-risk line, SellInputsNotice K6, Debrief held note, Track Record caption, Split notice.
- User Guide: Monitoring lane, Debrief.

**Order rationale.**
- Money first: C1 (a hidden near-stop and silent sell cards), C3 (sizes on a partial book), C5 (journal-versus-broker sizes on standing pages).
- History fields next: C7 writes `signal_seen`.
- Then data integrity (C8), then failed reads that read as clean (C10, C11).
- Lane B runs non-app chunks alongside: C2 and C2b with C1, C4 with C3, C6 with C5 / C7, C9 with C8.

**Gate files touched:**
- C1: daily_briefing, portfolio, sell_check_notice, plus new stop_proximity
- C2: cron_runner, plus new pullback_book
- C2b: db
- C3: portfolio, sector_unpriced, plus new unpriced_share, plus the G-06 module(s) the planner-light pass names (e.g. beta_fit_gate, buy_check_state)
- C4: none, but reviewed with C3 (reaches `save_structural_scan_cache`)
- C5: broker_qty_check
- C6: debrief_advisor, plus new debrief_unprompted
- C7: new sell_trigger_prefill
- C8: trade_confirm, plus new split_row_notice
- C9: db, scan_freshness
- C11: home_currency, entry_eligibility, macro_sector_gate
- Each new module needs its `_GATE_FILES` reason line in the same commit.
- Screenshot-only (no Opus) if built alone: C10b.

---

## 4. Risks / coordination

- **C1 boundary:** unifying on ≤ turns a gap of exactly 3.0 on Signals from yellow "monitor closely" to red. Any `portfolio.alerts` text tests need updating; grep `review immediately` in tests and elsewhere.
- **C1 / C3 schema:** only C1 bumps `_SYNTH_SCHEMA_VER`. C3's notes are render-time on purpose, so nothing is memoised with them.
- **C3:** must not change `book_returns`, `Weight (%)` or any card size. The parity test is the guard.
- **C7:** after the fix, Track Record buckets and the debrief compliance tile change from all-discretionary to real counts (expected, owner-decided). The new prefill text moves future manual SELLs out of the E3 audit and into "compliant" in `_diag_signal_defying_bias`. Both are intended; say so in the commit.
- **C11 RefreshFailNoEpochBump:** every epoch reader reads STALE after a failed post-trade refresh (Watchlist budget plan, Analysis, thesis-write gating). This is the safe direction; the reviewer lists the readers.
- **C8:** `_reload_trades_after_write` replaces the frame with an empty one plus the outage banner on a failed read. That is better than a pre-correction frame, but the reviewer checks the import paths' later steps don't read `trades_df` expecting the old frame.
- **No new coordination cache** except `_judgment_capture_failed`, registered in `coord_freshness`. `_split_row_unsaved` and `_scanner_cache_read_failed` are transient UI flags.
- **Not built, named:** the 08:00 email has no near-stop line (calm posture: the stop acts). The profit-lock trim stays hidden behind the already-tightened stop (Q1b).
- **Buy-side rows:** MoversPartial, the SectorRets ranking leg, CandidateDetDepthOnly, and recommendation hysteresis / first-surfaced (`9325`, `9470`) go to R9. The RiskNoPriceShare / UnpricedBookBeta G-06 leg stays in C3 (owner Q6).
- **R7J (OvernightFillSession):** runs in lane B during waves 5-7. Owner note: TJDate Phase 2 is gated on "3+ real mismatches in 4 weeks" (window ended ≈12-11), and overnight fills create false "date differs" rows, so discount them when counting.
- **C3 (Q9):** a held name with a placeholder label leaves sector-cap membership, so a sector Hard Cap trim can stop firing (safe direction; named in the commit).
- **Buy-side displays that stay here** (cheap, they move no buy): QuickResearchUnpriced, AnalysisBetaEnvelopeSilent, AnalysisGateTileJournal, ScannerHydrateFailSilent.

---

## 5. Owner questions (each with a recommendation)

1. **AtRiskBriefSilent.**
   (a) Unify the at-risk band on `0 < gap <= POSITION_AT_RISK_GAP_PCT` everywhere? *Recommend yes* (the constant's comment says ≤; the Brief and lifecycle already use it).
   (b) Keep the ≥25%-gain profit-lock trim hidden when the stop is already at or above the tightened level? *Recommend keep hidden*: the tightened stop already locks most of the gain, and reviving the trim is a sell-size policy change, not an R7 display fix.
   (c) Reword Signals "review immediately" to "a close below it is a full exit at the next open"? *Recommend yes.*
2. **Split notice durability:** a session-sticky notice that clears when a strict journal read shows the SPLIT row? Across sessions, the manual Rebuild preview already lists the changed ticker before any save (`journal_rebuild.diff_holdings`). *Recommend yes; no DB-derived check.*
3. **SellTriggerAutofill:** pre-fill the trigger only when Home's `_reduce_calls` is FRESH, the trade is dated today (ET), and the name has a mapped kind; otherwise "Composite: …" labelled as the composite? *Recommend yes.* A backdated SELL never gets today's trigger.
4. **Buy-side rows:** move MoversPartial and the SectorRetsPartial leaders leg to R9 (with new row CandidateDetDepthOnly), while R7 keeps the iloc deletion and the attribution caption? *Recommend yes.* For the R9 leaders leg, recommend a partial fund read counts as "leaders not checked" (fail closed).
5. **LenientTradesAnalytics** (status "Open, low (R7)", not on the order line; about 19 sites): fold in as C10b? *Recommend yes, last.*
6. **RiskNoPriceShare:** move its G-06 buy hold to R9 with UnpricedBookBeta's G-06 leg, and treat an unpriced name whose cost can't be estimated as over the cap for the disclosure? *Recommend yes to both.*
7. **Owner-added rows:** TJDeleteNoRepair and RebuildStaleTradesFrame go in C8. OvernightFillSession becomes its own batch R7J after R7: a light planner pass plus Opus. It touches 4 gate files (`broker_sync.py:346`, `journal_broker_match.py:124/452/483/542/916`, `pending_import_verdict.py:167`, `trade_entry_checks.py:1171`) plus app.py `~45449`, has an IPO-listing sibling, and needs the full time-context matrix. It moves no money. *Recommend yes.*
8. **DebriefAfterCloseHeldBuild sibling:** an intraday unread hold with no phase (macro / trades / tone unread) also empties Grow Today, so the Debrief reads "No Go signals". Add "Grow Today was held in your latest Home build ({short reason}), so today's picks can't be graded from it"? *Recommend yes.* Trend and bear holds keep today's text.
9. **MacroGap leg 2:** screen "nan" / "unknown" / "none" provider labels into "Other" in `resolve_sector`? This moves a mislabelled name out of a fake one-name sector into the cap-excluded bucket. *Recommend yes.* Close leg 6 with a doc cutover note.
10. **MacroTrimUnread** as sell-check kind K6, stepping Home's chip down to "Check Incomplete" on a macro-unread day? *Recommend yes.*
11. **JudgeOpinions:** a `capture_failed` list that keeps the partial set and names what's missing, rather than publishing None? *Recommend the list.*
12. **EOD pullback:** withhold the book "~N%" line on a partial-price night rather than show it with a caveat? *Recommend withhold* (one freshness per number).
13. **Ack the closes:** TrPage (1) (3) (5); MacroGap leg 3 (decided) and leg 6; the three EodSavedCopyWriters residuals; the ScanMovers Lock Setup residual; and the BrokerLine Awareness leg if confirmed empty. *Recommend close.*

No `constants.py` value changes and no `COMPOSITE_WEIGHTS` change anywhere in R7. MoversPartial's "floor" is dropped (disclose N of M instead), so no new constant is needed.

### 5a. Owner answers (2026-12-12)

The recommendations above were risk-checked against the code before the owner decided (Opus planner, claude-opus-5-5, against `e70dbd5d`: 6 KEEP, 6 CHANGE, 1 ASK). The owner accepted every recommendation **as revised by that check** and kept G-06 in R7. The decided form of each:

| Q | Decided |
|---|---|
| 1a | Yes, ≤ everywhere. The commit names the Home banner / weekly thesis `risk_posture` effect at exactly 3.0 (C1). |
| 1b | Keep the profit-lock trim hidden (it fires only with ATR under ~1.33% of price). |
| 1c | Yes, reword Signals. |
| 2 | Session notice **plus** a "Save the SPLIT row now" retry, a split-ratio warning in the Rebuild preview, and the clear rule on an ET date on or after `split_date` (C8). |
| 3 | Yes, enforced again at save (SELL and dated today), blank for a backdated trade, and Home's "Log this trim" gets the same "Sell trigger" prefix (C7). |
| 4 | Yes, MoversPartial and the SectorRets leaders leg → R9; C10's commit says the `iloc` deletion is a buy-ranking change. |
| 5 | Yes, C10b last; may be dropped. |
| 6 | **G-06 stays in R7 C3** (owner: "keep G-06 in R7"); unknown cost reads as over the cap. |
| 7 | R7J as its own batch, run in lane B beside R7 (waves 5-7). |
| 8 | Yes, via `entry_day_view._hold_kind`, including `PHASE_EARLIER_DAY` and `trend_unread`; only `trend` keeps today's text (C7). |
| 9 | Yes, with the corrected framing (held-side sector-cap membership plus `earnings_move_v1`); owner glance owed before C3. |
| 10 | Yes, K6. |
| 11 | The `capture_failed` list; §0's DB-write premise was wrong. |
| 12 | **Keep the line with a caveat** ("measured on N of M holdings; NAME had no live closing price"), not withhold it (C2). |
| 13 | Close all listed. TrPage (1) holds only if Supabase's max-rows equals the 1,000 page size; state that assumption in the close. |
| 14 | (G-06 design) Hold wording: reuse the existing "portfolio beta couldn't be checked" text, as for a young holding; the unpriced name is already shown by the Watchlist banner, the email box line and the C3 disclosure. Owner confirmed 2026-12-12. |
| 15 | (G-06 design) When the survivor beta is itself above the limit and the unpriced share is over the cap, the hold reads "couldn't be checked" with no G-06 ledger row (as for a young holding), not a measured G-06 block. Owner confirmed 2026-12-12. |

---

## 6. Tests the build must include

Tests read suite inputs only (tested paths, requirements.md, architecture.md, docs/sql/, .gitmessage.txt), never docs/plans or the register.

- **C1**
  - `in_at_risk_band`: 2.9 / 3.0 / 3.1, 0.0, a negative, NaN, None.
  - Brief: an in-band name whose stop meets the recommendation gets exactly one Awareness WATCH item, bucketed "aware". Same through the min-step skip.
  - A name in `_full_exit_tickers` or with a breach gets no item.
  - 3.1% with the stop meeting it gets no item, the same as today.
  - Signals and the Brief agree at exactly 3.0.
  - No literal 3.0 remains (AST or grep test).
  - Time-context matrix with the gap from `port_df` as given: weekend visit (Friday close gap), pre-open, after hours, the DST change day.
  - K6: `macro_unread` True steps down; False or absent says nothing; an older Brief without the key says nothing.
  - `_pm` events None renders "couldn't be read", never empty.
  - K1 text includes "portfolio beta" for one name and for several.
  - Both "Why" variants: the "meets it" skip gets the "already sits at or above" text, the min-step skip the "less than {STOP_RAISE_MIN_STEP_PCT}%" text; both say "on the stop today".
  - Home banner at exactly 3.0 reads "Action Required" (pins the named side effect).
- **C2:** partial night: the "~%" line stays, with "Measured on N of M holdings; NAME had no live closing price" under it. Coverage None: the "couldn't be confirmed" caveat. Full night: byte-identical to today. `book_state=None`: byte-identical. "Most exposed" unchanged in every case.
- **C2b:** a mocked client with 2,500 rows returns all of them. A rec_events duplicate across a page boundary is deduped on the PK. A failed page returns None, never a partial list.
- **C3**
  - Unpriced 15% name: the disclosure says over the limit, while `port_risk` beta, risk-off arming and every card size are identical to the same book without the disclosure (parity).
  - The 10.0% inclusive boundary.
  - Young plus unpriced counted together (rescaled).
  - Unknown cost reads over the cap.
  - A weekend visit with one provider failing: same output as a weekday.
  - `sell_card_note`: same-sector, other-sector and `UNPRICED_ALL` wordings; no `$` or `**`.
  - `resolve_sector("X", "nan")` gives "Other"; curated and translated labels are unchanged.
  - Two held names labelled "Unknown" no longer form a sector that raises a Hard Cap trim.
  - G-06: an unpriced 15% name holds a high-beta buy and doesn't suppress the risk-off cards (the owner's 12-09 test); unknown cost holds; a priced book below the cap is unchanged; the cron lane and Home agree.
- **C4:** a 10-day-old holding leaves the risk budget computed over the counted set, with `left_out` naming it; full book unchanged; fewer than 2 counted gives the empty shape.
- **C5:** `standing_line` and `prefill_note` for each case (rh_none, rh_less, rh_more, rh_only gives None, tmap None or {} gives None); a masked fmt never leaks a 1; dollar-sized uses the neutral form.
- **C6**
  - An unmatched BUY gives a bullet. A BUY on Monday against a Friday call: no bullet (carried over).
  - A SELL with an exit_signals row inside the window: none. Without one: the "no app sell signal" bullet.
  - `exit_unavailable` gives "couldn't check", never none.
  - A week across the DST Sunday (2027-03-14), a holiday week, and a trade logged a day late in both directions.
  - Prompt golden regenerated.
- **C7**
  - The normaliser fed the stored text from S2 ("yes", "no", "discretionary", None, "") plus real booleans.
  - All five readers fed stored text (fix the existing boolean fixtures in `tests/test_evening_debrief.py` and `tests/test_trade_review.py`).
  - `held_baseline` for each phase: 08:14 ET pre_open, 16:20 after_close, the 12-24 13:05 half-day after_close, Saturday and an NYSE holiday closed_day, Mon 2027-03-15 08:00 EDT pre_open, and an earlier_day build. Each unread kind with no phase (incl. `trend_unread`) gives the unread wording. A `trend` hold or a bear day gives None.
  - Prefill: FRESH plus today plus a mapped kind gives the text. STALE, absent, a backdated trade date (one day before and one day after today's ET date), or an unmapped kind gives None.
  - At save: a "Sell trigger" text with action BUY, or with a trade date other than `today_et`, is not kept; a backdated trade saves blank, not today's composite.
  - Home's "Log this trim" text starts "Sell trigger: Brief trim".
  - Every prefill string contains "sell" and not "buy", and is classified compliant for a SELL by `_diag_signal_defying_bias`.
- **C8**
  - `save_trade` returning False shows the warning and sets `_split_row_unsaved`.
  - `still_missing`: a SPLIT row whose ET date is on or after `split_date` gives False (including one saved after 20:00 ET, whose UTC date is the next day); before it gives True; journal None gives None.
  - Retry: True clears the entry and reloads trades; False keeps the notice.
  - `preview_split_warnings`: a 10 → 20 change with no SPLIT row after the last BUY warns "2:1"; a non-ratio change (10 → 13) and a ticker with a SPLIT row after its last BUY don't warn.
  - An AST wiring test pinning **both ends**: the helper exists, and at each of the 4 sites `_reload_trades_after_write()` comes after the last `update_trade_realized_pnl` in the block.
  - `recalculate_from_trades` on the corrected frame reports 0 corrections.
  - TJDup: an exception gives `TITLE_CHECK_ERROR` and never blocks; None keeps `TITLE_UNCHECKED`.
- **C9 / C10**
  - A failed scanner read gives "read_failed" wording, distinct from "no saved scan". A weekend cold session with no row keeps the no_meta wording. A later successful read clears the flag.
  - `sector_fund_coverage` reports the missing funds, and no fund gets another fund's prices.
  - Each `_ok` reader raises and its wrapper returns None (no cached failure).
  - `day_cached_or_none` doesn't store None and re-reads after an ET midnight crossing.
  - `_tr_fetch_prices` never yields 0.
- **C11**
  - `summary_green_state`: fresh, stale, missing.
  - The epoch bumps on both refresh failure branches (AST plus a unit test of the helper).
  - A failed concentration witness (an exception while building it): the list keeps the other witnesses and `capture_failed` names it.
  - N1: a stale row is excluded from the chart and the giveback inputs.
  - The beta-None else-branch text; the new gate tiles appear when `trades_unread` or `sold_today` is set.

# Batch 1b: holds that hedge, and Scanner buy words (kickoff brief)

**Status:** 2026-12-21 (late night): **C1c BUILT** (`fcba54b6`, F-361; Opus FIX-FIRST then SHIP; register "Closed 2026-12-21 (batch 1b C1c)"; Home's tone card states the hold, the Market tone tile reads "S&P 500 not down 0.5% or more", HeldHoldBoxOnBreach folded in; new row RiskOffOneDayWording L; AnalysisDecisionRepeat and BuyTabStopLabelHeld wait for the next 📈 Analysis batch). C1 complete. Next: C2 / C3. Earlier: 2026-12-21 (night): **C1b BUILT** (`13cfa129`, F-360; Opus FIX-FIRST then SHIP, 0 blocking; folded in BreachedHeldAddNoExitLine; register "Closed 2026-12-21 (batch 1b C1b)"; new rows SignalsLogTradeOffCall M · history, HeldHoldBoxOnBreach and AnalysisDecisionRepeat L). Next: C1c. Earlier: 2026-12-21 (late evening): **C1a BUILT** (`30bc704c`, F-359; Opus SHIP, 0 blocking; register "Closed 2026-12-21 (batch 1b C1a)"; new rows BreachedHeldAddNoExitLine M · money and HeldAddBudgetSourceSplit L · buy, both to ride with C1b / C1c). Next: C1b. Earlier: 2026-12-21 (evening): **owner confirmed the three lead calls** (as recommended): a live stop breach not in Act Today's cover gets no sell button on 📈 Analysis (the ⛔ caption is the exit, plus "Log the sale from 📒 Trade Journal."; fallback "Your held stop is breached — exit per Act Today's stop rule."); the offline tone label "⚪ No Buy Decision — Today's Brief Didn't Build"; "📊 Hold Steady — Mixed Market" kept on flat days. C1a in build. Earlier: 2026-12-21: **C1 BUILD SPEC WRITTEN** (lead, read-only at `d9f39f72`; section "C1 build spec" below; split into C1a / C1b / C1c, three reviewed `fix(` commits; build starts after batch 1e commits). Earlier: KICKOFF APPROVED 2026-12-20 (owner: Q1–Q10 all as recommended, which also answers AwarenessOnlyText sweep Q11 = relay `buy_decision.decide` on 🔔 Catalyst Entry Candidates / Radar and sweep Q13 = the blanket verdict-first rule for measurement pages). **C3 planner DONE 2026-12-20** (Opus `claude-opus-5-5`, PROCEED WITH CHANGES, read-only at `4c7e8f99`; section "C3 planner pass 2026-12-20" below; lead spot-checked the key claims). **Owner 2026-12-20: OQ1–OQ3 all as recommended** (OQ1 A: a Home bundle older than the 30-minute refresh reads "No decision — ▶ Analyze"; OQ2 A: Radar rows state the shared earnings hold; OQ3 A: the eight other Scanner voices are fixed in C3c). Lead risk check before recording: OQ1 can hide a Scanner "Buy today" more than 30 minutes after 🏠 Home, but 📈 Grow Today and ▶ Analyze still give the call, so no buy is lost (owner rule 1); OQ2 relays `check_earnings`, so a changed window can't make a row claim a hold it doesn't have (tested with the window at 10); OQ3 widens C3c, so split it at build if the review grows. C1 and C2 need no planner beyond C2's planner-light read-path check. Earlier: KICKOFF BRIEF 2026-12-20. Written read-only by the lead (claude-opus-5-5), sites checked at HEAD `842e3ab3`. **Build waits** for group cap C2b–C4 and batch 1e (owner order 2026-12-20). Group cap C2b is editing `buy_decision.py`, `analysis_fit_hold.py`, `entry_eligibility.py` and `watchlist_advisor.py` now, and C3 edits `cron_runner.py` and `notify.py`. Every line number below must be re-checked at build time.

Source rows (`docs/bug-register.md`): HoldRationaleHedge (L), DeRiskUnreadYourself (M, added 2026-12-20 from the owner's Home screenshot; `risk_off_check.py:40` + `benchmark_age.py:155`, both gate files), WatchlistActionableAgain (L, added 2026-12-20; `app.py:34684`), the Sell rationale leg of AnalysisSellExposureNotHeld (L), DebriefWatchNoDecision (M), AnalysisOffTickerNotice (L), AnalysisTrimButtonOnHold (M · history), ScannerGoBadge (M · buy, H at tripwire (i)) with its `lookup_composite` withheld leg, InformOnlyLabels leg (b) (M · buy, H at tripwire (i)), and AwarenessOnlyText sweep #30 (M · buy). Added 2026-12-21 (owner, from the morning's screenshots): ReEvaluateBeforeTrim (M · money), AnalystUpsideBesideVerdict (L · wording) and ToneLabelGrowthOnHeldDay (M · wording), all in C1; OwnHoldDropsTrendClause (L, same file as the tone label) may ride along. RrTooltipSecondBar (L · wording, from the 1e C1 review 2026-12-21: the "R:R Ratio" tooltip's own 2.5:1 bar beside the app's 2:1, `app.py:1147-1156`) also joins C1. Sweep #31 joins if the owner answers sweep Q11 = relay (Q9 here). Rule: the app decides, it does not inform (CLAUDE.md "Operating posture").

## Scope

| Leg | Site (HEAD `842e3ab3`) | Today | Change |
|---|---|---|---|
| HoldRationaleHedge | `stock_analyzer/scoring.py:56` (gate file); rendered on 📈 Analysis verdict card `app.py:30574`, tab header `31182`, 📋 Analysis Summary export `34019` | Hold: "Mixed signals. Current holders should maintain position; new entries may wait for clearer trend." | see Q1 |
| Sell leg (AnalysisSellExposureNotHeld) | `scoring.py:63`, same three renders | Sell: "Weakening technicals or fundamentals. Consider reducing exposure.", printed on names you don't hold (TSLA) and on held names Act Today doesn't sell | see Q1 |
| Buy / Strong Buy (found in this check) | `scoring.py:42`, `:49`, same renders | Buy: "…Favorable risk/reward entry." on a name the trend hold or another gate is holding | see Q1 |
| ETF rationales (found in this check) | `stock_analyzer/etf_scoring.py:43-49` `_ETF_RATIONALE`; renders `app.py:30563`, `31165` | describe the fund, no decision; Hold "Mixed signal — …" | see Q1 |
| AnalysisOffTickerNotice | `stock_analyzer/util.py:258` `score_withheld_banner_text`, clause at `:333`; drawn by `_render_portfolio_stale_banner` (`app.py:2829`, notice at `2877`) on 17 pages, 📈 Analysis = `key_suffix="an"` (`30370`); Home draws it separately (`8083`) | ANT's notice above OKTA's analysis, "…it's withheld here too, matching the Analysis page." | see Q2 |
| ReEvaluateBeforeTrim (added 2026-12-21) | `app.py:15002` in `_render_journal_context` (`14974`); callers 🏠 Act Today card `15205` and Brief Review weak-large item `16080` (lines at the working tree of 2026-12-21) | under an ACT trim: "Re-evaluate this large position against your original reasoning before trimming." | delete the line; thesis and lesson stay as the owner's own words; reword the comments at `14975-14976` and `16076-16078`; phrase guard or absence pin |
| AnalystUpsideBesideVerdict (added 2026-12-21) | 📈 Analysis tab header `app.py:31203`, single-verdict card `30595`; text `bundle_loader.py:558` | "📍 1.6% upside to analyst target ($227.57, Yahoo Finance mean, 42 analysts)" under a Hold or Buy | drop the line from both renders; the 🏦 Analyst Coverage tab keeps the numbers; the 🔍 Scanner analyst-evidence panel is not this class |
| ToneLabelGrowthOnHeldDay (added 2026-12-21) | `stock_analyzer/tone_freshness.py:482` `tone_card_view` (gate file); drawn 🏠 Home `app.py:12047`; User Guide `app.py:51262`; `docs/requirements.md` F-328 | "📈 Growth Mode — Markets Up" headlining a day every new entry is held (Fri's +1.46% vs a Falling S&P 500 trend and a risk-off regime) | while any new-entry hold binds, the headline states the hold and the move stays on the S&P / Nasdaq line; "Growth Mode" only when Grow Today can pick; the view needs the hold state the F-328 "New entries held" line already uses (`app.py` ~12090-12111); overturns F-328's keep-the-label call (owner 2026-12-21) |
| AnalysisTrimButtonOnHold | `app.py:32628-32642` (Hold branch, holder: "📒 Trim {T}", `trigger="MANUAL"`, signal context "Hold · N/100") | a sale that follows Act Today is logged as a manual trim on a Hold | per the row: "📒 Sell per Act Today" with the Act Today trigger and followed = yes when `_verified_act_today_sells()` (`app.py:6829`) names it; otherwise no sell button and "No trim today"; `None` → no button, "No sell decision — the sell check couldn't run". See Q3 for the siblings |
| DebriefWatchNoDecision | prompt `stock_analyzer/debrief_advisor.py:56-57` (section 4) and `:75` ("Do not recommend…"); stored `section_watchnext` (`db.py:2648`); drawn `notify.py:2173` and on the in-app Weekly Debrief `app.py:48985`, `48996`, `49128` | "It is worth tracking whether that signal clears or keeps firing" (SNOW WATCH, week ending 12-20) | see Q4 |
| Debrief Patterns leg | prompt `debrief_advisor.py:47` | "This suggests you lean toward chasing momentum." | see Q5 |
| ScannerGoBadge | 🔍 Market Scanner `app.py:29705` (`lookup_composite`) and `29712` (`reconcile_signals`, called without tone, macro, sector cap, news); badge text `signal_reconciliation.py:261` | "✅ Go — All Signals Agree" on a day every buy is held | see Q6 |
| `lookup_composite` withheld leg | `signal_reconciliation.py:351` ignores `verdict_basis`; callers `app.py:29705`, `daily_briefing.py:646` (`_cross_reference`, gate file) | a withheld "Buy" counts as agreeing; the else-branch lists "❔ Verdict Withheld" among agreeing signals | see Q7 |
| InformOnlyLabels (b) | `stock_analyzer/scanner.py:120-123` ("⬆⬆ Strong Buy" ≥ 80, "⬆ Buy" ≥ 65, momentum only); `_scan_sig_color` `app.py:30250` (colours by "Buy"); the Brief's "Momentum: {label} (N/100)" `daily_briefing.py:632`; `ranking.sector_alternatives` (`ranking.py:105`) | buy words on a momentum score with no buy check | see Q6 |
| Sweep #30 | 🔍 Scanner deep dive `app.py:30167` (earnings 0–14 days) | "Imminent — consider sizing down before report." | see Q8 |

## Findings from the check (not in the rows)

1. **A held Hold shows two sell buttons.** Besides "📒 Trim {T}" (`app.py:32640`), the same branch draws a second "📒 Sell {T}" for holders (`32705-32718`), also `MANUAL`, also no followed value. AnalysisTrimButtonOnHold names only the Trim button. Both fall under the same fix.
2. **Sibling outside Analysis:** 🥧 Portfolio Overview → Position Drill-Down (`app.py:26206-26225`) draws "📒 Sell {T}" and "📒 Buy {T}" on every held name, `MANUAL`, with followed = yes whenever the score label contains "Sell" or "Avoid", whatever Act Today says. Same class: a journal pre-fill that names a call the app didn't make. → Q3.
3. **The Buy / Strong Buy rationales say "entry"** ("Favorable risk/reward entry") on 📈 Analysis even while a gate holds the name. Since Option B, the Trade Plan's 🚪 Entry decision is the app's call. The rationale line is a second voice beside it. → Q1.
4. **The Go badge is shared with Grow Today.** "✅ Go — All Signals Agree" is pinned by `tests/fixtures/grow_today_golden.json` (10 picks) and `tests/test_grow_rr_note.py`. There it sits on picks that passed every gate, which is correct. The 2026-12-09 decision already said to map it to Scanner-only wording at the Scanner's render site, never inside `signal_reconciliation`. That still holds.
5. **The 2026-12-09 decision for the Scanner was "reword, don't gate".** Under the golden rule (2026-12-20), a rewording like "not a call" is itself a disclaimer, so it no longer satisfies the rule. Option B made the same change for 🏠 Research a ticker. → Q6.
6. **Sweep #30 shows the caption for days 8–14, where the app holds nothing.** The shared entry check holds a buy only within `EARNINGS_IMMINENT_DAYS` (7) (`entry_eligibility.check_earnings`, `:339-346`). The caption runs to 14 days and hedges on all of them. → Q8.
7. **Past debriefs keep the old text.** `section_watchnext` is stored per week. Past weeks on the in-app Weekly Debrief will still show the LLM's watch line unless the page stops drawing that section for old rows. → Q4b.
8. **Pinned strings:** `tests/test_pillar_availability.py:333` pins "matching the Analysis page". `tests/fixtures/llm_requests_golden.json` and `tests/test_llm_request_golden.py` pin the debrief prompt (memory feedback_prompt_edit_golden_test). `tests/test_debrief_advisor.py` and `tests/test_debrief_unprompted.py` pin section text. No test pins the `scoring.py` rationale strings.

## Owner questions (lead recommendation in bold)

**Q1. The verdict rationale lines on 📈 Analysis.** (A) Rewrite the `scoring.py` strings as decisions. This can't be right for Sell: whether a held Sell is sold depends on Act Today, not on the score. **(B) Make the rationale a description only, and put the decision in one line under it.** Proposed rationale text: Strong Buy "Strong technical momentum, solid fundamentals and positive sentiment all align."; Buy "Positive signals across most dimensions."; Hold "Mixed signals across the pillars."; Sell "Weakening technicals or fundamentals."; Strong Sell unchanged. The decision line comes from the decisions Option B already makes, through a new pure function in `stock_analyzer/`: held → the Act Today sell state (`buy_decision.held_sell_line`) or the Grow Today add state; not held → the 🚪 Entry decision (`buy_decision.decide`); couldn't run → "No decision — …". ETF rationales get the same treatment. (C) Drop the rationale line from Analysis entirely.
**Q1b.** The 📋 Analysis Summary export (`app.py:34019`) prints the rationale. **Same text and decision line as the page.**

**Q2. The withheld-score notice on 📈 Analysis.** **(A) Don't draw the portfolio-wide notice on 📈 Analysis.** The per-ticker "🚫 Verdict withheld" banner (`app.py:30547-30552`) already covers the analysed name. Also drop the clause "matching the Analysis page" from the text on every page. (B) Show it on Analysis only when an analysed ticker is one of the withheld holdings.

**Q3. Sell buttons on 📈 Analysis and the 🥧 Portfolio Overview drill-down.** **One rule for every holder sell button: a sell button appears only when Act Today sells the name ("📒 Sell per Act Today", Act Today's trigger, followed = yes). Otherwise there is no sell button, and the page says "No sell today". On an unread sell check there's no button, with "No sell decision — the sell check couldn't run".** This covers both buttons on a held Hold (finding 1) and the drill-down's Sell button (finding 2). The drill-down's "📒 Buy {T}" follows the Grow Today add state the same way. Selling outside the app stays possible from 📒 Trade Journal.

**Q4. The debrief's "One thing to watch".** **(A) The LLM no longer writes section 4. The app writes it deterministically: for each held name with an open protective tier at week end, that tier's standing decision and the stop (e.g. "SNOW: hold. No sell from a WATCH alone; it exits if it closes below the $X stop."). When no held name has an open tier, it says "No decision needed this week."** The source must be the stored tier and the held stop, never a new decider. A planner-light pass confirms the read path in the Sunday lane, which has no 🏠 Home session. (B) Delete section 4.
**Q4b.** **Past weeks: draw the stored section 4 text as it is, under the heading "One thing to watch (old wording)".** This rewrites no history row. Or hide it for weeks before the change.

**Q5. The debrief's Patterns section.** This is the same question as AwarenessOnlyText sweep Q13 (owed): every measurement page leads with its own verdict. **(A) Answer sweep Q13 with the blanket rule. Patterns then leads with the app's verdict on the owner's process for the week (e.g. "No process change this week."), and the measured tendencies become the reasons under it, never an open "this suggests".** (B) Drop the interpretive sentences and keep only the counts.

**Q6. 🔍 Market Scanner: the Go badge and the momentum "Buy" labels.** **(A) Each Scanner row states the app's call, relayed from `buy_decision.decide` when the name's bundle is loaded and "No decision — not analysed" otherwise. The momentum labels become momentum words with no buy word ("Strong momentum" / "Momentum" / "Neutral" / "Weak" / "Very weak"), keeping the score and the data key. The Go badge is not drawn on the Scanner. Grow Today keeps it.** A planner pass comes first: the cost of running `decide` per row, the withheld case, and whether the Brief's "Momentum: …" bullet takes the new words. (B) Rename the labels and drop the badge, with one page-top line relaying Grow Today's state ("The app's buys today: N picks on 📈 Grow Today" / "No buys today: the S&P 500 trend hold"). (C) Retire the Scanner page.

**Q7. A withheld verdict in `lookup_composite`.** **A withheld verdict never counts as agreeing. `lookup_composite` returns the withheld state; `reconcile_signals` treats it as "no decision"; the Brief's `_cross_reference` lists it under not-agreed.** Grow Today new picks are already safe (held out at `daily_briefing.py` ~1959). `daily_briefing.py` is a gate file, so this needs the Opus review.

**Q8. Sweep #30, the Scanner deep dive's earnings caption.** **Relay the shared entry check (`entry_eligibility.check_earnings`, `EARNINGS_IMMINENT_DAYS` = 7): days 0–7 read "No buy until the report is out (earnings in Nd)"; days 8–14 read "No earnings hold: the report is N days out."** The comparison lives in `stock_analyzer/`, never in `app.py` (`POLICY_DECISION_IN_RENDER`).

**Q9. Sweep #31, 🔔 Catalyst Entry Candidates / Radar** ("Awareness only — never a Buy recommendation…", "Decide for yourself"). This is sweep Q11, owed. **Relay `buy_decision.decide` per name, built in this batch beside Q6, since it uses the same relay.**

**Q10. Order inside 1b.** **C1 📈 Analysis legs (HoldRationaleHedge + Sell leg + AnalysisOffTickerNotice + AnalysisTrimButtonOnHold + the drill-down sibling), owner's "first". Then C2 the debrief. Then C3 the Scanner and Catalyst after their planner pass.** The C3 planner can run read-only before the build starts.

## Chunks (proposed)

| Chunk | Legs | Files | Review |
|---|---|---|---|
| C1 `fix(` | Q1, Q1b, Q2, Q3, ReEvaluateBeforeTrim, AnalystUpsideBesideVerdict, ToneLabelGrowthOnHeldDay (split into its own commit if the review grows) | `scoring.py`, `etf_scoring.py`, new pure module (e.g. `stock_analyzer/analysis_verdict_line.py`), `util.py`, `tone_freshness.py` (gate), `app.py` (Analysis, Portfolio Overview drill-down, 🏠 Act Today journal box, 🏠 tone card, User Guide), tests | Opus (gate file `scoring.py`; history leg: journal followed / trigger) |
| C2 `fix(` | Q4, Q4b, Q5 | `debrief_advisor.py` (gate), `notify.py`, `cron_runner.py` (gate, package), `app.py` Weekly Debrief, golden request fixture regenerated, tests | planner-light on the read path, then Opus |
| C3 `fix(` | Q6, Q7, Q8, Q9 | `scanner.py`, `signal_reconciliation.py`, `daily_briefing.py` (gate), `ranking.py` (gate), `app.py` Scanner + Catalyst, tests | planner first (buy side), then Opus |
| docs | all | `docs/requirements.md` F-rows, User Guide (`app.py` ~51826 badge table and the Scanner / debrief passages), `docs/user-manual.md`, register closes, live checks | lead (policy text) |

## Tests the builds must include

- C1: the decision line for held × (Act Today sells / checked, not sold / sell check `None`) and not held × (Buy today / held by a gate / withheld / no decision), for stocks and ETFs. No rendered rationale contains "may wait", "Consider", "entry" or "maintain". The withheld notice is not drawn for `key_suffix="an"`, and the clause is gone (update `tests/test_pillar_availability.py:333`). The sell buttons: an AST or pure-function pin that no holder sell button is drawn without a verified Act Today sell, and that `followed` and `trigger` come from Act Today.
- C2: section 4 is deterministic for: an open WATCH, TRIM or EXIT tier at week end; no open tier ("No decision needed this week."); an unread protective read ("No decision — the protective signals couldn't be read"); a name sold during the week. The prompt no longer asks for section 4 (golden request fixture regenerated). Past rows render as stored.
- C3: the Scanner row call for Buy today / held / withheld / not analysed. Withheld never in `agreed`. No "Buy" in a Scanner momentum label. `grow_today_golden.json` unchanged (Grow Today keeps the Go badge). The earnings caption at days 0, 7, 8 and 14, and with no date.
- All: the `DISCLAIMER_TEXT` antipattern class stays green, and no new comparison against a `constants.py` value in `app.py`.

## C1 build spec (lead, 2026-12-21, read-only at `d9f39f72`)

Written by the lead (claude-opus-5-5) while batch 1e is in build in the same tree. **Build starts only after 1e commits** (both edit `app.py`; C1a also relays `buy_decision.research_view`, which 1e's ResearchRoomUnderOneShare changes). Line numbers are at `d9f39f72` and will move once 1e lands: re-grep every anchor by the function or string named here. Design = lead (each leg relays an existing decision: Option B's `research_view` / `held_sell_line`, Act Today's verified sell cover, Grow Today's `held_add_verdict`, `entry_day_view.day_state`; no new policy, no constant). Build = implementer. Review = Opus `reviewer` on each commit.

**Split (lead call, within the plan's "split if the review grows"):** three `fix(` commits, in this order, each with its own review, never in parallel (all three edit `app.py`):

- **C1a, Analysis says one decision:** Q1 / Q1b / Q2 / AnalystUpsideBesideVerdict. Gate file `scoring.py`.
- **C1b, journal buttons follow Act Today and Grow Today:** Q3 plus ReEvaluateBeforeTrim. History leg: the journal `trigger` / `followed` values.
- **C1c, tone headline on a held day:** ToneLabelGrowthOnHeldDay. Gate file `tone_freshness.py`. OwnHoldDropsTrendClause may ride along if it touches only these lines.

### C1a: 📈 Analysis states one decision under the verdict

1. **Rationale strings become descriptions** (`scoring.py:37-70` `recommendation`, owner Q1 = B):
   - Strong Buy stays "Strong technical momentum, solid fundamentals, and positive sentiment all align."
   - Buy becomes "Positive signals across most dimensions."
   - Hold becomes "Mixed signals across the pillars."
   - Sell becomes "Weakening technicals or fundamentals."
   - Strong Sell stays unchanged.
   - In `etf_scoring.py:43-49` `_ETF_RATIONALE`, only Buy changes: "Favorable technical trend and a reasonable expense ratio." Drop "for the position", which implies a holding. The other four already describe without deciding.
   - Consumers checked at HEAD:
     - `daily_briefing.py:2596` and `:2659` read the ETF rationale. Grow Today ETF picks clear Strong Buy only, so the Strong Buy string is kept and no golden file or history text moves.
     - The stock rationale has no consumer outside `app.py` and no DB write.
2. **New pure module `stock_analyzer/analysis_verdict_line.py`** with `decision_line(decision, *, view, held_sell, breach_caption) -> dict | None`, returning `{"text", "tone"}` (tone green / amber / grey / red, as `research_view`). Never raises; any failure returns the `buy_decision._crash_view` title, grey.
   - `decision` withheld (`basis == "withheld"`) → None. The 🚫 Verdict withheld banner is the page's statement there.
   - Held, with label Sell / Strong Sell, uses `held_sell` (`buy_decision.held_sell_line(...)`):
     - "sold" → `view["title"]` (Act Today's own sell line, red).
     - "breached" → `breach_caption` (`held_stop_view.held_exit_stop_caption(row, price, now_et)`), red; when that is None, "Your held stop is breached — exit per Act Today's stop rule." Reviewer to confirm the wording.
     - "not_sold" / "unknown" → `held_sell["line"]`, grey.
   - Everything else → `view["title"]` with `view["tone"]`. That covers held Hold / Buy (Grow Today's add call relayed) and not-held (the 🚪 entry decision). The view is `buy_decision.research_view(...)`, the same call 🏠 Research a Stock makes, so the two pages can't disagree on a ticker.
3. **App wiring (render only).**
   - **Extract Research's input block into one helper.** Research gathers its `research_view` inputs at `app.py:12395-12420`: `_verified_act_today_sells()`, the verified `_reduce_calls` read, `act_sell_mention.analysis_plan_note(..., surface="research")`, the held row and `act_today_precedence.is_stop_breached` on the row's Price / Stop / Gap. Move this into one helper, `_decision_view_inputs(ticker, decision)`. It returns the kwargs plus the held row and the sells set. Research and Analysis both call it, and Research's behaviour stays byte-identical (pin it).
   - **Compute every line once.** Right after `_an_entry` is built (`app.py:30654-30657`), set `_an_dline[t]` for every ticker. `surface` stays "research" only for Research; Analysis passes the Analysis surface the page already uses for `analysis_plan_note`.
   - **Single-ticker page.** Replace the `analysis_hold_banner` strip (`app.py:30661-30675`) with ONE box drawn from `_an_dline[t]`, coloured by tone. Where `research_view` returns the hold banner (the "Not an entry today" case), keep its body and source. The page never shows both a hold banner and a decision box.
   - **Multi-ticker tab header** (`app.py:31189` ETF, `31206` stock): add one line under the rationale, `🚪 {text}`, only when `len(results) > 1`. On a single page, the box above already shows it.
   - **Summary export** (`app.py:34043`): after `**Rationale**`, add `**Decision**: {text}`, escaping `$` the way the export's existing lines do. A withheld row keeps its own lines (owner Q1b).
4. **AnalystUpsideBesideVerdict:** delete the `📍 {upside}` line from the single card (`app.py:30599-30601`) and from the tab header (`31207-31211`). The 🏦 Analyst Coverage tab and the 🔍 Scanner "Signal Evidence" Upside column (`29965`) stay; per the register row, those are evidence panels, not this class.
5. **Q2 withheld notice:**
   - Add a pure function `util.withheld_notice_text(rows, key_suffix)`: None for `key_suffix == "an"`, else `score_withheld_banner_text(rows)`. `_render_portfolio_stale_banner` (`app.py:2876-2879`) calls it. Home's own draw (`app.py:8088`) is unchanged.
   - Drop the clause "here too, matching the Analysis page" at both sites in `util.py` (`:333` and `:442`), so each reads "… a guess rather than a measurement — it's withheld." on every page.
   - Update `tests/test_pillar_availability.py:333`.
6. **Tests (each failing first):**
   - `decision_line` cases:
     - held × (sold / breached / not_sold / unknown) on Sell and Strong Sell;
     - held Hold and Buy × the add states add / paused / not_called / unknown;
     - not held × (Buy today / held by a gate / no decision / Not a buy);
     - withheld → None;
     - a stock and an ETF;
     - a raising input → the crash title.
   - No rationale contains "may wait", "Consider", "entry" or "maintain".
   - An AST pin that the Analysis strip draws `_an_dline` and no longer calls `analysis_hold_banner` directly.
   - An AST pin that Research and Analysis both call `_decision_view_inputs`.
   - The `📍` upside f-string is gone from both renders.
   - `withheld_notice_text(..., "an")` is None.
   - Run the `DISCLAIMER_TEXT` and `POLICY_DECISION_IN_RENDER` antipattern classes.

### C1b: journal buttons say only the app's call

7. **New pure functions** in `analysis_verdict_line.py`, or a sibling module if it reads cleaner:
   - `sell_button(ticker, cover)` takes `_verified_act_today_sell_cover()` (None = couldn't check) and returns `{"show", "shares", "caption"}`:
     - the ticker is in cover → show, with shares = `cover[T]["shares"]`;
     - cover is a dict without the ticker → no button, caption "No sell today — Act Today doesn't sell {T}.";
     - cover is None → no button, caption "No sell decision — the sell check couldn't run.".
   - `add_button(held_add_verdict, act_sold)` → show only when the verdict state is "add" and the name isn't sold today. Otherwise it returns the reason caption, using the existing "📒 Add button hidden — …" wording where one exists.
8. **📈 Analysis buttons** (`app.py:32595-32750`):
   - Every holder sell button goes through `sell_button`: the held Sell branch `32636-32652`, the held Hold "📒 Trim" `32654-32668` and the held Buy "📒 Sell" `32729-32743`.
   - The label becomes "📒 Sell per Act Today". It uses `trigger="RECOMMENDATION"`, `followed_intent="yes"` and the cover's shares. `signal_context` comes from `sell_trigger_prefill.default_for_sell(...)`, falling back to `BRIEF_TRIM_LABEL`. This is the value Act Today's own button writes (`app.py:15256-15268`).
   - Remove `_ap_followed_sell`; `_ap_followed_buy` stays for the not-held Buy.
   - A live stop breach that Act Today's memoised cover hasn't caught gets no button (owner Q3: only when Act Today sells). The ⛔ caption carries the exit, and the new caption adds "Log the sale from 📒 Trade Journal."
   - Update `tests/test_analysis_holder_only.py:27-35` to the new rule. Holder-only stays pinned.
9. **🥧 Portfolio Overview → Position Drill-Down** (`app.py:26214-26256`, finding 2):
   - "📒 Sell {sel}" goes through `sell_button` (same label, trigger, followed and context as step 8).
   - "📒 Add to {sel}" goes through `add_button`. The verdict comes from `sizing_path.held_add_verdict(sel, book["grow"], ...)`, with the same arguments `buy_decision.decide` passes (`buy_decision.py:121-131`), from `_buy_book_inputs()`. A shown Add uses `trigger="RECOMMENDATION"`, `followed_intent="yes"`, and the add size only if the verdict carries one.
   - The `_trc3` caption keeps the signal and score facts and drops "pre-fills … so you don't re-type it" only if that reads as advice. Lead: keep it; it describes the button.
   - `_ps_is_sell_signal` goes.
10. **ReEvaluateBeforeTrim** (`app.py:14978-15019` `_render_journal_context`):
    - Delete the closing line "Re-evaluate this large position against your original reasoning before trimming."
    - Fix-the-class sibling in the same function's else branch: "Log your entry thesis next time so weak-position reviews can be grounded in original reasoning." becomes just "📒 No Trade Journal entry found for {T}." It is a fact, with no review framing under an ACT trim.
    - Reword the comments at `14979-14980`, `15203-15205` and `16076-16078` ("lets the user re-evaluate" becomes "shows the owner's own entry thesis and lessons beside the call").
    - While there, escape the lesson text (`_l_clip`, `14998-15003`) with `_safe_html`, as the thesis already is.
    - Both edited `unsafe_allow_html` sites re-key in `scripts/antipattern_baseline.json` (memory baseline_rekey_on_rename). Remove the old keys; never add new ones.
11. **Tests:**
    - `sell_button` for in cover / dict without the ticker / None / a raising input.
    - `add_button` for each verdict state × sold.
    - An AST pin that every `suggested_action="SELL"` holder button in the Analysis plan block and the drill-down sits under a `sell_button(...)["show"]` test and passes `trigger="RECOMMENDATION"` / `followed_intent="yes"`. Pin both ends: the producer key and the consumer.
    - An absence pin for the "Re-evaluate" and "Log your entry thesis next time" strings.

### C1c: the Home tone headline states the hold

12. **`tone_freshness.tone_card_view(market_context, now_et, *, day_state=None)`** (`:448`). The new keyword is the `entry_day_view.day_state` dict Home already builds at `app.py:12030`.
    - Read tone that is not bear, with `day_state["state"] == "held"` → label "⏸ New Entries Held" and a new key `card_tone = "held"`. The S&P / Nasdaq lines are unchanged, and the hero line under the card already gives the reason.
    - Read tone that is not bear, with `day_state["state"] == "offline"` → "⚪ No Buy Decision — Today's Brief Didn't Build", `card_tone = "held"`.
    - Bear keeps "🛡️ Protect Mode — Markets Down", which already says no buying.
    - Unread keeps its label.
    - Otherwise the label is unchanged, and "📈 Growth Mode — Markets Up" appears only when Grow Today can pick.
    - `day_state=None`, as from an old caller, keeps today's behaviour.
    - `tone_key` is unchanged; it is still the raw tone. `card_tone` defaults to `tone_key`.
13. **App** (`app.py:12047-12053`): pass `day_state=_grow_day` and take the colours from `card_tone`. "held" gets the amber pair the unread card uses (`#451a03` / `#f59e0b`).
14. **Sibling checked, kept:** "📊 Hold Steady — Mixed Market" on a flat day. Flat days do pause adds and raise the pick bar to 78, so the label matches the rule; held flat days take the held label from step 12. Also named, outside C1: the 📋 Watchlist card text `watchlist_advisor.py:1266` "Mixed signals suggest waiting for a clearer setup" (pinned by `tests/fixtures/watchlist_advisor_legacy_golden.json`). It goes into the 1b docs pass as a sweep row for its batch.
15. **Tests:**
    - Every `day_state` state × bull / flat / bear / unread.
    - The pre-open held day (the owner's 12-21 screenshot: bull tone, pre-open hold with the trend also holding) → "⏸ New Entries Held".
    - `day_state=None` gives the old labels (update the `tests/test_entry_hold_c4b.py:208-216` expectations only where `day_state` is passed).
    - An AST pin that Home passes `day_state=_grow_day`.

### Docs for C1 (lead, with each commit)

- `docs/requirements.md`: a new F-row, and amend F-328 (owner 2026-12-21 overturns the keep-the-label call).
- User Guide: `app.py:51262` (the tone label), the Analysis verdict paragraph and the journal button sentences.
- `docs/user-manual.md`.
- Register closes: HoldRationaleHedge, the Sell leg of AnalysisSellExposureNotHeld, AnalysisOffTickerNotice, AnalysisTrimButtonOnHold, ReEvaluateBeforeTrim, AnalystUpsideBesideVerdict, ToneLabelGrowthOnHeldDay.
- Live checks.
- Before each commit, grep the tests for every changed string (memory grep_tests_after_text_edit).

## C3 planner pass 2026-12-20 (Scanner + Catalyst)

Opus `planner` (`claude-opus-5-5`), read-only at `4c7e8f99` (group cap C2b committed during the pass). Verdict **PROCEED WITH CHANGES**. Lead spot-checked at `4c7e8f99`: C2b put `"group_read"` into `_buy_book_inputs()` (app.py 5930); no surface reads `_cross_reference`'s `agreed` list (only `daily_briefing.py:802` returns it and `:720` counts it); `db.save_scanner_cache` stores the whole frame as `results_json` (db.py ~3294), so the `Signal` text is persisted; `CATALYST_WATCH_WINDOW_DAYS` = 7 (constants.py:1287), `EARNINGS_URGENCY_SOON_DAYS` = 14 (:1251); `signal_reconciliation.py` is not in `_GATE_FILES` (209 members); the OQ3 strings exist (app.py 29595, 29773, 29992, 30059, heatmap line 30241-30242). Batch 1e changes `decide` / `research_view` again before 1b builds: re-check every anchor at build.

**Design.**
1. **One relay, one assembly.** New pure module `stock_analyzer/buy_call_relay.py` (new `_GATE_FILES` member + review-policy line): `bundle_for` (held → `_last_held_data`, else `_grow_composites`; only a decide-grade bundle carrying `rec` / `etf_rec`; the Scanner's "📊 Load Signal Evidence" 1mo raw bundles never feed `decide`), `view_for` (the Research composition: `ticker_inputs` → `decide` → `analysis_plan_note` → `stop_breached` → `research_view`, with batch 1e's `size` passed through), `row_call` (`{call, why, tone}` from the view's badge and title; "No decision — not analysed" when there is no view). One app.py helper `_relay_buy_views(bundles)` reads `_buy_book_inputs()`, `_buy_check_run_ctx`, `_verified_act_today_sells()`, the reduce map, the budget cache and the held rows once per run; the 🏠 Research box is rewired onto it, so Research, Scanner and Catalyst share one assembly. **A relay that builds its own book dict drops the group cap (fails open): pinned by a test.**
2. **Scanner:** a "Today's call" column and the call on the Top Picks cards; **no `reconcile_signals` badge at all on the Scanner** (Skip / Caution / Verify are second voices too), so the Scanner's `lookup_composite` / `reconcile_signals` calls (29705-29724) go. Rows with no bundle: "No decision — not analysed", next to ▶ Analyze (no per-row fetch). Held rows relay the add / sell state; the overlap warning (30281) goes. Cost: well under a second per rerun, no new cache.
3. **Momentum words:** `scanner.momentum_label(score)` ("Strong momentum" ≥ 80, "Momentum" 65-79, "Neutral" 45-64, "Weak" 30-44, "Very weak" < 30) and an exact-match tone map replace `_scan_sig_color`'s `"Buy" in s`. Boundaries optionally move to constants.py, values unchanged. **The stored label:** `_set_scanner_results` (app.py 3968) applies `scanner.relabel(df)` (re-derives `Signal` from `Score`), so a cached pre-deploy frame never shows "⬆ Buy"; no DB rewrite. The Brief's "Momentum: …" line (daily_briefing.py:631) sits only in the unrendered `agreed` list: no edit, golden fixture unchanged. `ranking.sector_alternatives` picks up the words with no edit.
4. **Q7:** `lookup_composite` switches on `verdict_basis` (withheld → `(WITHHELD_SIGNAL, None)`, ETF → `etf_rec` / `etf_total`, `{}` / None → `(None, None)` as today; port_df row with `WITHHELD_SIGNAL` or Score NaN → withheld); `_composite_class` → "withheld" first; `reconcile_signals` treats withheld as no composite with a "🔍 No decision — verdict withheld" verify verdict, never "go"; `_cross_reference` lists it under `conflicts` with legacy verdict "unverified". Sibling fixed here: an ETF bundle read the equity `rec` / `total`. No stored `recommendations.verdict` or cron go count changes (withheld picks never reach Grow Today; the ETF lane's shadow dict is unchanged); a test proves it. Proposed: `signal_reconciliation.py` joins `_GATE_FILES`.
5. **Q8:** `buy_call_relay.earnings_line(days, bundle, *, held)` calls `entry_eligibility.check_earnings`: 0 → "No buy until the report is out (earnings today)"; 1-7 → "(earnings in Nd)"; 8 to `EARNINGS_URGENCY_SOON_DAYS` (14) → "No earnings hold: the report is N days out."; > 14 → date only; unconfirmed / failed date → the `earnings_unknown_hold` hold; reported / no_date → pass note; no stamp → "No earnings decision: no earnings date on file"; ETF or held → None (a held name's call is its add / sell state). The date comes from the relayed call's bundle when there is one. Also drives the Top Picks earnings badge and `_ev_earn_style`; the 29765-29776 "Avoid initiating … 3–5 days" warning (contradicts the 7-day rule) goes.
6. **Catalyst:** Entry Candidates relay `view_for` (every candidate already has a decide-grade bundle: `build_earnings_catalyst_candidates` needs composites and the equity basis); Radar per OQ2; the five "Awareness only" / "Decide for yourself" / "engine does not recommend" captions are replaced by what the app decides; stale banner drawn once above the tabs.
7. **Caches:** no new key. New surface `"sc"` in `coord_freshness.SURFACE_KEYS` (Scanner banner) and `"cw"` widened (minus `_reduce_calls`); `tests/test_coord_freshness.py::test_a_decorative_only_surface_stays_a_caption` loses its premise and is replaced. Docs: coordination-caches.md, architecture §4.0.2.

**C2b assumptions to re-check at build:** the relay takes `_buy_book_inputs()` (else no group read); it passes no `group_bundle` (both bundle sources are `load_all` "6mo"); `research_view` titles the group hold kinds ("group" / "group_unmeasured" / "group_unread"); a stale `_group_cap_cache` holds every not-held Buy (fails closed, correct); C2b and C3 both edit `SURFACE_KEYS` and the `_GATE_FILES` count pin; batch 1e's `size` must reach the relay, or "Buy today" breaks parity with Research and Analysis.

**Owner questions (planner recommendation in bold):**
- **OQ1, age of Home's analysis behind a relayed call.** **(A) A bundle older than `load_all`'s 30-minute refresh (its `fetched_at`) reads "No decision — 🏠 Home's analysis of T is from HH:MM ET; ▶ Analyze for today's call"** (fails closed; one constant at the existing 1800 s value). (B) Relay at any age with one "Calls as of HH:MM ET" line. Trade-off: (A) shows "No decision" when the visit is more than 30 minutes after 🏠 Home; (B) can show a "Buy today" on an hours-old price.
- **OQ2, Radar rows with no loaded analysis.** `CATALYST_WATCH_WINDOW_DAYS` (7) equals `EARNINGS_IMMINENT_DAYS` (7), so every Radar row sits inside the earnings hold. **(A) State the shared earnings rule on the shown date: "Not a buy until the report is out (earnings in Nd)", via `check_earnings`, never assumed from the window; a loaded analysis's call wins.** (B) "No decision — not analysed" on every such row.
- **OQ3, other Scanner voices no register row names.** **(A) Fold into the Scanner chunk:** the info box "It is a fast filter, not a buy signal…" (29595), restated as what the call column is; the reconcile Skip / Caution / Verify badges; the earnings warning (29765-29776); the held-overlap warning (30281); the evidence "Verdict" column ("✅ Confirmed / ❌ Diverging — proceed carefully", 29992) as a plain "Analysts vs momentum" fact; the expander header leading with the app's call (30004); the heatmap "Buy threshold (COMPOSITE_BUY)" line on momentum averages (30241-30242), deleted; "Composite: not yet fetched — click Load Signal Evidence to validate" (30059, false: the evidence load fetches no composite). Analyst consensus words stay as attributed third-party data under the call. (B) Log them as a new row for later.

**C3 chunks (replace the single C3 row above):** C3a `fix(` Q7 (`signal_reconciliation.py`, `daily_briefing.py`; Opus) → C3b `refactor(` relay module, Research rewired with zero behaviour change (Opus, new gate module) → C3c `fix(` Scanner (momentum words, relabel, call column, Q8, OQ1, OQ3, `"sc"`; Opus) → C3d `fix(` Catalyst (relay, OQ2, captions, `"cw"`, DISCLAIMER_TEXT baseline shrinks; Opus) → docs (lead). C3a is independent; C3b before C3c / C3d; C3c and C3d serial (shared app.py). Build after batch 1e.

**Siblings to log or name in the commit body (fix the class):** 🥧 Portfolio Overview "🔄 Rotation Candidates" ("Best practice would review for rotation…", app.py ~28590; not in the sweep, new row); earnings colour literals 7 / 14 (app.py ~6963-6964); momentum colour literals 70 / 50 (~29681, ~29957-29959, ~30235, ~30265-30266); composite colours 68 / 60 (~30033); Entry Candidates `lookahead_days=30` (~50066) and its "within 30 days" text; the hardcoded "Scans 88 stocks across 14 sectors" caption (~29591). Top Picks markup interpolates ticker / sector / signal raw into `unsafe_allow_html`: `safe_html` on rewrite (expect antipattern baseline re-keying).

**Tests and docs:** as the planner listed (momentum boundaries 29/30 … 79/80; `relabel` on cached frames; row call per bundle source; OQ1 age at boundary ± 1 s, weekend and DST visits; Q8 at 0, 7, 8, 14, 15, None, negative, Saturday-to-Saturday 7 and Sunday 8; Q7 withheld / ETF / `{}` / NaN; golden fixture byte-unchanged; AST: Scanner calls neither `reconcile_signals(` nor `lookup_composite(`, every surface calls `_relay_buy_views(`, which calls `_buy_book_inputs()`). Docs: requirements F-62, F-37a / F-37b, PH-03 (now contradicted), G-10 if it names the Scanner, a new F-row; User Guide (Scanner ~51124, Catalyst ~51579 / 51595 / 51665-51675, badge table ~51826 = Grow Today cards only); user-manual; review-policy (two new gate files); register closes; live checks (Scanner after a scan; Catalyst in an earnings week).

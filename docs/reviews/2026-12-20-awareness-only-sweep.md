# AwarenessOnlyText sweep — 2026-12-20

**Status:** read-only sweep DONE 2026-12-20 (planner claude-opus-5-5, committed tree HEAD `19034e7b`; lead spot-checked #4, #14, #15, #16 at HEAD). **Owner answers 2026-12-20:** (1) widen Option B C2 with #16 (held Sell / Strong Sell relay, H), #26 (held-add earnings hedge) and #27 (Investor Mirror leaves 📈 Analysis; Q12 = remove from Analysis, My Edge tab kept); (2) **new batch 1d "H sell-card text" runs BEFORE batch 1b** (lead's change to the planner order: 1d's text is live on sell cards now, 1b's buy labels are dormant under the trend hold, and the severity standard puts H next); Q1 = trim (drop the "or tighten" alternative), Q2 = delete the tax note's wait clause, Q3 = leverage interim lines now, Q4 = cluster interim "no decision" line now + move the ClusterWeightUncapped B/C planner pass forward beside the LeverageLimits B planner. Q11 (relay `buy_decision.decide`; #31 joins batch 1b C3) and Q13 (blanket verdict-first rule) answered as recommended 2026-12-20 with the batch 1b brief (`docs/plans/batch-1b-golden-rule-legs.md`); Q5–Q10, Q14–Q15: pending (short owner sitting).

Register row: AwarenessOnlyText (slot 1c, owner-confirmed 2026-12-20). Owner rule (top priority): **the app decides, it does not inform.**

Method (planner): AST scan of every non-docstring string literal in app.py, cron_runner.py and stock_analyzer/*.py against the row's phrases plus siblings ("not a gate", "heads-up", "FYI", "your call", "judgment call", "consider", "you may", "monitor closely", "optional", …), then a read of each hit in context. Comments and docstrings excluded.

## Summary

The row's ~44 sites widen to **~110 sites in 66 rows**:

- (A) decision missing on a money / size surface: 24 rows (17 sell / exposure, 7 buy / size)
- (B) disclaimer beside an existing decision: 23 rows (money: H 1, M 1, L 1; buy 4; wording 16)
- (C) whole feature built as awareness-only: 14 rows
- (D) User Guide: ~22 passages
- covered elsewhere: 4 rows; compliant: 1 row (#53)
- Severity: **H 3 (#14, #15, #16)**; M money 20; M buy 9 (H when tripwire (i) fires); rest L

### Findings that change the row's premise

1. The Home leverage caption (app.py:11046), the Risk Analysis banner (21790) and the "Leverage" tooltip (1288) say leverage "never changes a recommendation". **False above 3.0×:** `leverage_stopgap.py` holds new-buy sizes there (`NEW_BUY_LEVERAGE_STOPGAP_X` 3.0, constants.py:188, commented "GATE, not awareness-only"). A wrong claim on a decision surface.
2. Two decision voices on 📈 Analysis for a HELD Sell / Strong Sell (app.py:31669-31673): "Consider reducing or exiting. At minimum, raise your stop loss…" / "Exit full position…". Act Today's verified call is never relayed. Option B C2 rewrote only the not-held branch of the same block.
3. The Act Today risk-off card offers either/or (exit_advisor.py:751): "— or, if you'd rather not sell into weakness, tighten the stop to ≈$X". Live on risk-off days (DELL 12-09).
4. Stop advice that contradicts the app's own stop rule: app.py:27173 "tighten the stop", risk_advisor.py:780 "consider tightening toward ATR × 1.5", beside the Brief's tighten-stop decision (daily_briefing.py ~4290-4360).
5. Bare score / size rules the app doesn't follow (AnalysisHoldAddRuleIgnoresGates class, also Hard Rule 1 literals): trade_review.py:1258 "composite ≥ 75", trade_analytics.py:494 "reduce position sizes by 30–40%", portfolio_health.py:324 "below 15 % weight".

## Table (file:line at HEAD 19034e7b)

| # | file:line | screen | text (short) | class | decision lacked / beside | sev · kind | fold into | fix |
|---|---|---|---|---|---|---|---|---|
| 1 | cluster_watch.py:339-341 (app.py:11060) | 🏠 Home largest-group line (F-348; tripwire (iv)) | "Awareness only; the app sets no limit on groups…" | A | group cap / add hold | M·money, H when (iv) fires | ClusterWeightUncapped B/C | interim "No group decision: the app has no group cap yet; app buys are held by the S&P 500 trend hold"; final = the cap's call |
| 2 | app.py:24834-24836 | 🧩 Correlation Clusters | "The app sets no limit on groups; this is awareness only." | A | same | M·money | ClusterWeightUncapped | as #1 |
| 3 | app.py:21248 (portfolio.py PAIR_RISK) | 📡 Signals pair card | "Consider trimming **{weaker}**" | A | pair trim (G-26 holds adds only) | M·money | ClusterWeightUncapped | "No trim on pairs; …" or the cap's call |
| 4 | app.py:11044-11047 | 🏠 Home leverage caption | "Awareness only; this never changes a recommendation." | A (+ false > 3.0×) | leverage buy / sell decision | M·money | LeverageLimits B + C; interim now | state the stopgap decision from the budget's `called_by` "leverage" (no app.py comparison) + "no leverage trim rule yet" |
| 5 | **DONE 2026-12-23 (LeverageLimits U2, `6ad2d002`: the card is deleted; Summary relays the leverage-limit decision)** leverage_giveback.py:684 (+594, 667); app.py:17972-18020 | 🧾 Summary Book Safety giveback | "Awareness only; this changes no recommendation." | A | trim to `LEVERAGE_REFERENCE_TARGET` (size, no call) | M·money | LeverageLimits C | interim "No leverage trim: no leverage sell rule yet" |
| 6 | app.py:21790-21795 | 🔗 Risk Analysis leverage banner | "Leverage — awareness only (not a gate)… never forces a trim." | A (+ false > 3.0×) | same | M·money | LeverageLimits B/C | as #4 |
| 7 | **Leverage tooltip DONE 2026-12-23 (U2, `6ad2d002`); Margin Cushion / Margin Call Distance still open (leg C)** app.py:1288-1291, 1301-1302, 1311 (`_TIPS`) | Leverage / Margin Cushion / Margin Call Distance tooltips | "⚠️ Awareness only — never gates…" | A | margin-call protection | M·money | LeverageLimits C | delete; name the deciding rule |
| 8 | app.py:45718-45720 | 💰 Account margin runway | "Awareness only — never blocks a trade." | A | same | M·money | LeverageLimits C | as #7 |
| 9 | app.py:45736-45739 | 💰 Account Positions Over Net-Capital Cap | "Awareness only… left to your own judgment…" | A | trim above `NET_CAPITAL_POSITION_CAP_PCT` | M·money | LeverageLimits C | interim "No trim: the cap applies to new sizing only" |
| 10 | app.py:32221-32224, 35071-35074 | 📈 Analysis / 📋 Watchlist levered sized buy | "Awareness only — no sizing changed." | A | size basis under margin | M·buy, H at (i) | LeverageLimits B (+ CumulativeExposureCap) | B decides; interim delete |
| 11 | ~~sector_trigger_text.py:122-125~~ **CLOSED 2026-12-25 (RiskAdvisorElevatedVsRoom, F-383): a second sector at or above 35% reads "No trim: … 🏠 Act Today sizes a sector trim only for your largest sector."** | 📡 Signals card, second sector ≥ 25% | "…its own estimate, not an Act Today call" | A | trim for a non-largest sector | M·money | R4 option A (tripwire (iii)) | no size; "No trim: the Brief trims only the largest sector" |
| 12 | **CLOSED 2026-12-25 (RiskAdvisorElevatedVsRoom, F-383): every band states the cap's decision with no size; "Awareness only" deleted** ~~sector_trigger_text.py:130-134; portfolio.py:2449-2450; app.py:21222-21225 | 📡 Signals card, early band | "early heads-up. Awareness only, no action required." beside a sized trim | B | the no-trim decision | M·money | money-wording batch | "No trim: under the 25% warning level; new buys stay open to 35%"; no size |
| 13 | app.py:28283-28289 | 🥧 Overview ETF look-through | "informational only, this does not trigger any gate…" | A | look-through vs `SINGLE_NAME_CEILING` | M·money (L while no overlap > 15%) | NEW LookThroughCeilingUndecided | interim "No trim: the 15% cap counts direct holdings only" |
| 14 | app.py:2725-2729 (`_tax_exit_note_html`; 15018 EXIT, 15876 TRIM) | 🏠 Act Today sell cards | "waiting until then can cut the tax rate… Context only — the recommendation above is unchanged." | B (voice against today's sell) | EXIT / TRIM | **H·money** | NEW TaxNoteBesideExit | delete the wait clause (Q2) |
| 15 | exit_advisor.py:751 (+ act_sell_cover.py:269) | 🏠 Act Today "TRIM — Risk-Off" + protective email | "— or, if you'd rather not sell into weakness, tighten the stop to ≈$X" | A (reader picks) | one risk-off action | **H·money** | NEW RiskOffEitherOr | one action (Q1) |
| 16 | app.py:31669-31673 | 📈 Analysis Trade Plan, HELD Sell / Strong Sell | "Consider reducing or exiting. At minimum, raise your stop loss…" / "Exit full position…" | A (second sell decider) | Act Today verified call + held stop | **H·money** | NEW AnalysisHeldSellNotRelayed → Option B C2b | relay `act_sell_mention` three-state: sold → its line; checked, not sold → "No sell today… held stop $X is the exit"; None → "No sell decision: the sell check couldn't run" |
| 17 | app.py:27166-27173 (+27070) | 🥧 Overview sentiment velocity | "Monitor closely and tighten the stop." | A | Brief tighten-stop item | M·money | NEW StopAdviceBesideStopRule | relay the Brief's stop decision |
| 18 | risk_advisor.py:778-781 | 🔗 Risk Analysis Action Plan drawdown | "consider tightening toward ATR × 1.5" | A | same | M·money | StopAdviceBesideStopRule | same |
| 19 | portfolio.py:905, 890; app.py:20376 | 📡 Signals Alerts | "consider taking partial profits" / "monitor closely" / "consider locking in gains" | A | held-name sell decision | M·money | NEW HeldNameHedges (siblings portfolio.py ~897, ~919) | relay Act Today verified call / deterioration tier |
| 20 | app.py:36608-36613 | 📒 Journal BUY concentration check | "Consider trimming, or knowingly accept…" | A | cap trim | M·money | HeldNameHedges | relay the Brief's cap call |
| 21 | app.py:57792-57794 | 🎯 My Edge missed exits | "Awareness only — never a gate." | A | today's call on names still held | M·money | HeldNameHedges | append today's verified sell state |
| 22 | app.py:12941-12944 | 🏠 Grow Today Add Suppressed | "Trim back to target before considering further adds." | B | add suppressed; trim unstated | L (M if no Brief trim) | HeldNameHedges | "No add: over the 15% cap" + Brief trim call or "no trim" |
| 23 | app.py:32286-32296, 32387-32389, 32419-32422 | 📈 Analysis sized buy | "Consider taking 50–60%…", "consider a starter position…", "Consider smaller entry.", "consider reduced position size or waiting…" | A | the size | M·buy, H at (i) | NEW BuySoftWarnings | Q6 |
| 24 | watchlist_advisor.py:329, 333-334, 368-369 | 📋 Watchlist Enter Now soft concerns | "consider a half-size entry", "use conservative sizing", "consider sizing down…" | A | the size | M·buy, H at (i) | BuySoftWarnings | Q6 |
| 25 | ~~daily_briefing.py:2299-2302, 3272-3275~~ **CLOSED 2026-12-25 (ClusterWeightUncapped C5d, F-381): the caption and `sector_elevated_warning` are deleted; the sized buy is the decision** | 🏠 Grow Today pick / add | "this buy adds to a sector Risk Advisor already has flagged for trim." | B | buy stands | M·buy, H at (i) | BuySoftWarnings | a hold (policy) or "Buy stands: {sector} X%, cap 35%" |
| 26 | app.py:31566-31569 | 📈 Analysis held add, earnings ≤ 21 days | "consider reduced add-on size or wait until after the report." | A | add size | M·buy | Option B C2 | `hold_add_box` decides; date without advice |
| 27 | app.py:32022-32025, 32028-32033, 32036-32040 | 📈 Analysis Investor Mirror | "sizing opportunity — add shares…", "Consider trimming…", "Verify whether the original thesis still holds…" | A (second add / trim voice) | C2 add decision / trim | M·buy+money | Option B C2 (Q12) | remove from Analysis |
| 28 | exit_advisor.py:493-499 | Grow Today picks / Watchlist Enter Now deterioration caption | "…Awareness only — doesn't change this recommendation." | B | buy stands | M·buy | FallingNameEnterNow (~01-15) + CandidateDetDepthOnly | hold, or fold into reason |
| 29 | app.py:14284-14287, 14292-14294, 14309-14310 | 🏠 Grow Today divergence / winning profile | "Awareness only — doesn't change this recommendation." | B | buy | L | batch 2 / R10 | delete or fold into reason |
| 30 | app.py:30004 | 🔍 Scanner deep dive | "Imminent — consider sizing down before report." | A | earnings hold | M·buy | batch 1b | state the earnings-hold decision · **DONE 2026-12-26 (batch 1b C3c-3 `b9b68bcc`, F-389): line deleted; the Scanner relays `check_earnings`** |
| 31 | app.py:49876-49878 (+49716-49717, 49758-49759, 49865-49866) | 🔔 Catalyst Entry Candidates / Radar | "Awareness only — never a Buy recommendation…" / "Decide for yourself" | C | buy decision | M·buy, H at (i) | after Option B (Q11) | relay `buy_decision.decide` · **DONE 2026-12-26 (batch 1b C3d, F-391): Radar and Entry Candidates state the relayed call (`calendar_row`); the awareness text is gone** |
| 32 | app.py:34860-34862 | 📋 Watchlist Readiness | "Display and sort only; it doesn't change the call." | B | Watchlist call | L | R10 | delete |
| 33 | app.py:31975-31976 | Analysis R:R | "your judgment call." | covered | | | AnalysisEntryNoRrBar (Option B C3 logs) | |
| 34 | app.py:31654-31655 | not-held Sell | "informational Sell signal for awareness only." | covered | | | Option B C2 | |
| 35 | quick_research.py:153 | Research box | "consider a half-size entry." | covered | | | Option B C1b | |
| 36 | scoring.py:56 / :63 | rationale | "may wait" / "Consider reducing exposure." | covered | | | HoldRationaleHedge (+ Sell rationale leg) | |
| 37 | app.py:7810-7812 | 🏠 Day Shock | "Awareness only — not a recommendation change." | B | deterioration tier | L | R10 | "No sell from this move alone: …" |
| 38 | app.py:16287-16288 | 🏠 Monitoring lane header | "FYI — no action needed" | B | lane | L | R10 | "No action today" |
| 39 | app.py:16471-16472 | 🏠 Monitoring sentiment shift | "Awareness only — check headlines." | B | news check | L | R10 | "No sell today: the news check calls none on {T}" |
| 40 | notify.py:691-694 | protective email | "WATCH velocity is informational only" | B | WATCH = no sell | L | ExitBoxHeaderWatchOnly | "WATCH: no sell today (not at TRIM)" |
| 41 | app.py:~22021-22029 | 🔗 Market-Risk Posture | "This dial only shows the posture…" / "never changes a gate" | B | risk-off arming | L | R8 | "Risk-off trim: armed / not armed" |
| 42 | app.py:2077-2078, 2090-2092 | 📈 Analysis stop what-if | "treat this as informational" / "Educational only…" | B | held stop / reduce | L | R10 | hide under a reduce call; delete disclaimer |
| 43 | app.py:20457-20459 | 📡 Signal-Driven Actions | "so you decide, not an algorithm." | B (contradicts the rule) | action cards | L | R10 | delete |
| 44 | app.py:20611-20614, 20269 | 📡 checklist / metric help | "Monitor closely." | B | stop rule | L | R10 | "No sell until a close below $X" |
| 45 | app.py:15770-15773; sector_cap_cover.py:143-146 | 🏠 Act Today redeploy | "consider Watchlist or hold cash." / "Optional. …" | B | redeploy | L | decision-consistency Ph1 | "Keep the cash" |
| 46 | app.py:36185-36192 | 📒 Journal SELL wash-sale | "Awareness only; the sale is not blocked." | B | sale stands | L | R10 | "Sale stands: the loss may be disallowed…" |
| 47 | app.py:33794-33797 | 📈 Prior Trades tab | "Awareness only — …" | B | Trade Plan | L | R10 | delete / point to decision |
| 48 | app.py:47206-47208, 46665 | 💰 drift / Capital vs Margin | "Awareness only — drift is never auto-corrected." / "informational — never withholds a verdict" | B | — | L | R10 | delete |
| 49 | app.py:41293-41294, 41840, 43242-43244, 43284 | 📜 Recs History / 📊 PA | "awareness-only Buy Candidate feed" | B (stale; feed retired) | — | L | R10 | "the retired More Buy Candidates feed" |
| 50 | app.py:1054 | tooltip | "This is shown for context." | B | — | L | R10 | delete |
| 51 | notify.py:2205, 2303, 2538, 2656, 2738 | debrief / monthly / chore emails | "Not financial advice"; "awareness only, never gates…" | B | — | L | R10 | delete |
| 52 | trend_hold.py:381 | 🏠 Grow Today held lists | "(context only: no new buys while…)" | B | — | L | batch 2 GrowHeldListResiduals | drop "context only" |
| 53 | app.py:31609-31615 | withheld verdict | "…not a recommendation." | compliant | | | | |
| 54 | app.py:1644-1648 (+14337, 15169) | Act Today / Grow Today debate expanders | "it does not change it… a structured second opinion before you act." | C | — | M·money | Q7 | |
| 55 | app.py:17445, 17454, 17463, 17562 | 🧑‍⚖️ The Judge | "AUDIT AUTHORITY ONLY, NEVER GATES…" | C | | L | Q13 | |
| 56 | app.py:24745, 25534 | 🧩 Intelligence intro / Signal Coherence | "Diagnostic only; nothing here gates or recommends." | C | | L | Q13 | |
| 57 | app.py:23277-23280 | 🔗 Regime Fit | "Diagnostic only… you decide whether and how fast…" | C | beta / cash target | M·money | Q8 | |
| 58 | app.py:22066-22068 | 🔗 Cross-Asset Pulse | "awareness only — they never move a gate…" | C | | L | Q9 | |
| 59 | app.py:23604 (+ UG 51618/51635/51650) | 🔥 Stress / Outcome Range | "consider defensive names… for hedging." | C | | L | Q13 | |
| 60 | notify.py:859 | Pullback Today email | "This is awareness, not a directive…" | C | | M·money | Q10 | |
| 61 | app.py:35247-35251, 35682-35683 | 🧵 Thesis | "never gates, ranks, or suppresses…" | C | | L | Q13 | |
| 62 | app.py:51878, 52579, 53482-53483, 53843-53845 | 🧠 AI Insights / Analyst Coverage | "LLM-powered awareness layer", "pure awareness" | C | | L | Q13 | |
| 63 | app.py:56715-56717 (+55049, 56619, 57290-57299, 57601-57613) | 🎯 My Edge / Investor Mirror | "Awareness only — no recommendations, no gates." | C | | L | Q12 / Q13 | |
| 64 | app.py:42784, 43216-43217, 43410-43411, 43760, 43771-43772, 43937, 43948-43950, 44137, 44353, 44705-44706, 47847-47849, 49138, 49605; performance_review.py:1101, 1303; period_attribution.py:822; tax_report.py:373, 419 | measurement / report pages | "Awareness only", "not investment advice", "Not tax advice — informational…" | C | | L | Q13 | |
| 65 | app.py:40437-40438, 42328; recommendations_history.py:1195; trade_review.py:680, 1257-1259; trade_analytics.py:428, 494; portfolio_health.py:323-324, 329-330; perf_advisor.py:354-355 | Trade Review / Recs History / Health coaching | "Consider deferring new entries… (composite ≥ 75)", "reducing position sizes by 30–40%", "below 15 % weight" | C (bare rules) | | L | Q13 | |
| 66 | app.py:54692-54695 | 🔎 Investigator | "Read-only: never changes a recommendation…" | C | | L | Q13 | |

Excluded (compliant or not owner-facing): LLM-facing instructions that stop a second voice (app.py:17181, thesis_advisor.py:601, snapshot_context.py:30, analyst_intel.py:71); pre-registration "INFORMATIONAL run" lines (exit_flicker_readout.py, rebuy_after_loss_readout.py); lines already stating a decision (entry_day_view.py:54, 200; macro_playbook.py:351-356; app.py:50885, 22518); read-only-viewer strings and "(optional)" form labels.

## (C) features — options (planner recommendation in bold)

- #54 Debate expanders on Act Today / Grow Today cards: **(a) move to 🧠 AI Insights Debate Log**; (b) keep, headed "Exit stands"; (c) retire.
- #57 Regime Fit: **merge into the Risk Advisor beta card, or retire**; own gate = a second beta decider.
- #58 Cross-Asset Pulse: **retire** (posture legs already read VIX / S&P 500).
- #60 Pullback Today email: **(a) a decision line** ("No sell today: stops and risk-off decide; N fired / risk-off armed → Act Today"); (b) retire; (c) keep.
- #31 Catalyst Entry Candidates / Radar: **relay `buy_decision.decide` per name once Option B ships**; or retire the tab.
- #27 / #63 Investor Mirror: **remove from 📈 Analysis**; keep the My Edge tab as a retrospective that leads with its verdict.
- #55, 56, 59, 61, 62, 64, 65, 66 retrospective / diagnostic / AI pages: **one blanket rule**: each page leads with its own verdict; delete the disclaimers but keep the real invariant ("AI text never changes a gate") as a fact; delete coaching "consider" lines unless the owner makes one an app rule.

## (D) User Guide passages (rewrite after (A)–(C))

app.py 50943, 51011, 51020 (tax note), 51153, 51178, 51205 ("Redeploying is your choice"), 51271, 51309-51355 (AI diagram; keep the invariant), 51465, 51490, 51497, 51509, 51570, 51576-51581, 51618, 51635, 51650, 51706, 51849 ("Act vs Awareness vs Tune-up — FYI"); docs/user-manual.md siblings in the same commits.

## Proposed order (planner, under the 12-19 / 12-20 (b) rule)

1. Option B C2 + new **C2b**: #16, #26, #27 (same lines C2 edits).
2. Batch 1b as agreed, plus #30; #31 after Option B if Q11 = relay.
3. New **1d "H sell-card text"**: #15, #14, plus interim lines #1/#2 and #4/#6; gate files (exit_advisor.py, act_sell_cover.py, cluster_watch.py); reviewer; waits for Q1-Q4; after 1b, before batch 2.
4. Batch 2 unchanged; #29, #52 ride along.
5. Batch 3 unchanged; #28 caption rides with CandidateDetDepthOnly.
6. BuySoftWarnings planner read-only beside the LeverageLimits B planner; build in batch 4 with #10; before the trend hold lifts.
7. Money-wording batch after batch 4: #17-#22, #11-#13, plus money (C) builds the owner picks (#54, #57, #60).
8. LeverageLimits C takes #5, #7-#9; ClusterWeightUncapped B/C replaces #1-#3 interim lines.
9. (B) L wording rides with R10 / B5, R8 (#41), decision-consistency Ph1 (#45) and each screen's batch.
10. (D) User Guide in each batch's doc sync plus one closing sweep (policy text on the Opus lead).
11. Mechanical guard with 1d: a baseline-gated `check_antipatterns.py` class for this phrase list.

## Owner questions (planner recommendation)

**Owner answers 2026-12-21 (evening): Q5–Q10, Q14 and Q15 as recommended** (Q1–Q4, Q11–Q13 were answered 2026-12-20). Q5 keep the 20% sector card with "No trim" and no size; Q6 delete the BuySoftWarnings hedges, with no size multiplier for elevated sector / high beta / above-consensus (revisit at the ~2027-02-15 strategic review); Q7 debates move to 🤖 AI Insights; Q8 retire Regime Fit (its beta / cash decision is LeverageLimits B's); Q9 retire Cross-Asset Pulse; Q10 the Pullback email states a decision line; Q14 "No trim: the 15% cap counts direct holdings only"; Q15 keep the ReentryWashSale "no hold" ruling, reworded as the decision. Each leg is built with the batch that owns its file.

1. RiskOffEitherOr: **trim** (sized, `RISK_OFF_TRIM_PCT`), or tighten.
2. Tax note on EXIT / TRIM: **delete the wait clause** (owner 12-03 growth over tax), or design a TRIM-only deferral rule.
3. Leverage interim lines **now** (stopgap decision + "no leverage trim rule yet"), or wait for B / C.
4. Cluster interim "no decision" line **now**, and **move the ClusterWeightUncapped B/C planner forward** beside the LeverageLimits B planner.
5. 20% sector card: **keep with "No trim" and no size**, or retire the card and `SECTOR_REDUCE_TRIGGER` (policy change).
6. BuySoftWarnings: **drop the hedge where an existing gate covers the risk** (earnings, 35% cap); owner picks a multiplier or nothing for elevated sector, high beta, above-consensus.
7. Debates: **move to AI Insights**.
8. Regime Fit: **merge or retire**.
9. Cross-Asset Pulse: **retire**.
10. Pullback email: **decision line**.
11. Catalyst Entry Candidates: **relay `buy_decision.decide`**.
12. Investor Mirror: **remove from Analysis**.
13. Measurement pages: **blanket verdict-first rule**.
14. Look-through: **"No trim: the 15% cap counts direct holdings only"**, or make it count (policy).
15. Wash-sale: **keep the ReentryWashSale "no hold" ruling, reword as the decision**.

## Risks / coordination (planner)

- No relay may add a decider: #16, #17-#21, #4 read already-published decisions (`act_sell_mention.verified_sells`, the budget's leverage "called" state, the Brief's tighten-stop items) via `util.get_or_offline`. (HEAD reads `st.session_state.get("_mirror_orphans") or []` at app.py ~32003.) New caches → `coord_freshness.py` in the same commit.
- Every relay has a None branch: "No … decision — the check couldn't run".
- #4/#6 must not compare against `NEW_BUY_LEVERAGE_STOPGAP_X` in app.py (pure function); the Home ratio and the stopgap basis are different freshnesses: name which one.
- #1 is pinned by F-348 tests and read by tripwire (iv): keep its four states.
- C2b and #26/#27 widen C2 on the same lines; sequence after C1b, never in parallel.

## Tests the builds must include (planner)

RiskOffEitherOr: exactly one action, no "or", app card and cron / protective-email path. Tax note: EXIT / TRIM HTML never contains "waiting" / "Context only"; `near_ltcg` at 1 and 0 days. AnalysisHeldSellNotRelayed: Sell / Strong Sell × (sold / checked-not-sold / None), held stock and ETF; withheld unchanged; AST: no "Consider reducing". Leverage line: from the stopgap state; exactly 3.0 still sized (strict >); unknown basis → "couldn't be measured". Sector card: early band / elevated_unplanned no size; boundaries at `SECTOR_REDUCE_TRIGGER` (strict >), `SECTOR_ELEVATED`, `SECTOR_CEILING`; risk recs None → unchecked. BuySoftWarnings: boundaries + earnings-window time-context matrix. Class ratchet: baseline-gated phrase scan. Absence tests per touched module.

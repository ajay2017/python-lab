# ClusterWeightUncapped B / C: a cap on one correlated group of holdings

**Status:** 2026-12-25: **C5c BUILT** (C5c-1 `2fc27387`, C5c-2 `b27af150`: 📈 Analysis, 🏠 Research and 📋 Watchlist size into the rooms; Drill-Down Add prefill budgeted). RiskAdvisorElevatedVsRoom DONE (F-383). Open: C5c-3 TabGroupRoomAfterEmail (before tripwire (i)), C6. Earlier 2026-12-25: **C5d BUILT** (the 25–35% sector band has no buy-side caption; Home's group line and the 🕸 tab state the group's room; F-381 addendum). Earlier: 2026-12-24: **C5a (`b2f6d41b`) + C5b BUILT** (F-381, lane B, `docs/plans/c5-group-sector-room-spec.md`): Home's Grow Today budget and the cron's daily budget size each buy into the post-trade group and sector rooms. Open: C5c (📈 Analysis / 🏠 Research / 📋 Watchlist, lane A, before tripwire (i)), C5d (group line wording, OQ2 captions), C6 (Trade Journal BUY preview). Earlier: 2026-12-21 (evening): **owner confirmed the lead's review call** (young / unmeasured holding: every buy and add is "no decision" except firm holds while a holding can't be measured; a holding whose prices didn't load holds every buy; Q5 / Q16 A as built). Earlier: 2026-12-21: **C7 DOCS DONE** (F-356 in requirements; `_group_cap_cache` row in architecture §4.0.2; user manual; register ClusterWeightUncapped narrowed to C5 / C6 and AwarenessOnlyText #1–#3 closed; shipped-log; CLAUDE.md queue; tripwire (iv) retired; the User Guide was written in C4a–C4c). Open: C5 room (after LeverageLimits B-core), C6 Trade Journal BUY preview, and the reviewer carries below. Earlier: 2026-12-21: **C4c BUILT** (Design = lead, owner approved 2026-12-20; Build = implementer `claude-sonnet-5-5`, two rounds; Opus reviewer `claude-opus-5-5` round 1 SHIP, 0 blocking with non-blocking wording, round 2 confirming SHIP, 0 blocking). Home publishes `_corr_add_blocks_cache` (`{day, epoch, cluster, pair}`: the G-25 / G-26 maps the Brief used; cleared at the start of each Home build and on the three post-trade paths; coord_freshness home / GATE on "ra" and "aa"; a check_antipatterns sentinel key). `cluster_watch.pair_line(t1, t2, view)` states each name's add pause in Grow Today's order (firm G-26, firm G-25, thin, a map that couldn't be read, not paused; a stale or absent cache → "No add decision … open 🏠 Home first"); a text pin holds `daily_briefing` to that order. Wording class closed: Home G-25 / G-26 banners "No trim on these pairs", G-25 ledger reason "No trim on this cluster", Signals subheader "sample too thin or unconfirmed", User Guide (pair-line states, the "Also held when the trend lifts" line, stale G-26 trim-card sentences). No `_SYNTH_SCHEMA_VER` bump (a redeploy clears session memos; the memo key carries the ET date). **Carried (C4c reviewer, non-blocking; place with C7 or the next pair-surface batch):** `util.pair_trim_withheld_note` (thin-sample section) states Grow Today's pause without the view (true by construction, but after a trade it can sit beside a pair card saying "open 🏠 Home first"); the thin G-26 branch with several partners reads "the correlation between AAA, BBB and ZZZ" (not split per pair); after a crashed Home run the reason reads "open 🏠 Home first" rather than "couldn't be built". Earlier: 2026-12-20 (late): **C4b BUILT** (Build = implementer `claude-sonnet-5-5`; Opus reviewer `claude-opus-5-5` SHIP, 0 blocking). `group_cap_surfaces.annotate_trend_held` gives each greyed trend-held 📈 Grow Today card the group cap would also hold the display-only line "Also held when the trend lifts: <clause>" (`group_also_held`, rendered via `entry_day_view.held_card_view` `group_line`); an add is decided as held, a pick as a new buy with its candidate bundle, exactly as `apply_to_grow._split` would on a trend-clear day; it never touches the ledgered trend records, `entry_hold`, `new_picks`, `add_positions` or any `group_held_*` list (test 12 through the real `build_daily_briefing`: identical records and ledger rows with no, firm and unread group reads). `_SYNTH_SCHEMA_VER` 72. C4a carries closed: the danger `pair_line` grammar; "trim withheld" framing → "No trim on this pair" (📡 Signals subheader "Correlated pairs — sample too thin", `util.pair_trim_withheld_note`, `pair_add_gate` withheld clause, 🏠 Home G-26 banner); `read_from_cache(missing_why=)` so Home's own line after a failed publish reads "the group check didn't complete this run". **C4c (owner approved 2026-12-20, after C4b):** Home publishes `_corr_add_blocks_cache` (the G-25 / G-26 maps Grow Today checked, day + epoch) and each pair line on 🔗 Risk Analysis and 📡 Signals states today's add pause per name instead of the rule; it also carries the C4b reviewer's non-blocking items: the 🏠 Home G-25 banner and `daily_briefing.py` ~3004 "No trim is being recommended", the subheader → "sample too thin or unconfirmed", the stale User Guide G-26 / Signals sentences, and the User Guide mention of the "Also held" line (Definition of Done #4, deferred to C4c). Spec: lead scratchpad, Design = lead (relay of an existing gate's state, the `_group_cap_cache` pattern). Earlier: 2026-12-20 (late): **C4a BUILT** (Build = implementer `claude-sonnet-5-5`; Opus reviewer `claude-opus-5-5` FIX-FIRST round 1 (4 blocking), confirming round 2 SHIP, 0 blocking). Owner 2026-12-20, D1–D3 as recommended: **D1** before C5 the under-cap text claims no sizing; **D2** the 📡 Signals pair card states "No trim on this pair" and G-26's reason clause reads "no trim on this pair (see 📡 Signals & Advice)"; **D3** C4 split: C4a = Home line (`cluster_watch.group_line` renders the published `_group_cap_cache` read), the 🕸 tab relay (verdict first, every branch), the Signals pair card and 🔗 Risk Analysis pairs (`cluster_watch.pair_line`), the User Guide sentence; **C4b** = the trend-held "Also held when the trend lifts" line. Review round 1 changed the approved wording where it overclaimed (owner told): under cap and no group, only ADDS are said not held (a new buy is held when the holdings it moves with together reach the cap: `_decide_candidate` sums every linked component, singletons included); the warning-pair line names G-25's new-link pause; the danger-pair pause is scoped to Grow Today (the cron builds no G-25 / G-26 maps); the tab's "No correlated clusters detected" yields to `tab_no_cluster_text` when the 5-session read has a group. The §9 table below is the draft; the shipped strings are pinned in tests/test_group_cap_c4a.py. **Carried to C4b (round-1 non-blocking):** the leftover "trim withheld" framing (Signals subheader, `util.pair_trim_withheld_note`, `pair_add_gate` withheld clause, Home G-26 banner "trimming the weaker name …"); a failed publish stores None, so Home's own line reads "open 🏠 Home first" (store an explicit unread read); the User Guide types 35 / 0.65 / 5 by hand; round 2 non-blocking: the danger `pair_line` makes Grow Today the subject of "sells" (reword "…at or above 0.80; the app sells on stops, Sell calls and caps, not on correlation alone."), and the reverse tab case (today's matrix shows a cluster while the 5-session line says none; the line's as-of date explains it). Earlier: 2026-12-20 (late): **C3 BUILT** (cron parity; Build = implementer `claude-sonnet-5-5`; Opus reviewer `claude-opus-5-5` SHIP, 0 blocking, then a confirming round on two post-review fixes, SHIP, 0 blocking). Shipped as designed below, plus: `failure_line` also reads `entry_context["group_read"]`, so a run whose brief build failed still reddens the lane on an unread read (review finding 1, the macro precedent); `_group_held_card` maps an unknown check to unread and counts a firm hold only when the decision is HELD with its own check (finding 6). Files: `group_cap_surfaces.py` (`read_for_ctx`, `held_counts`, `log_line`, `held_line`, `failure_line`), `headless_alert_engine.py`, `watchlist_advisor.py`, `daily_briefing.py` (docstring), `cron_runner.py`, tests (`test_group_cap_c3.py` + stubs / fake signatures in 12 cron test files); no `notify.py` change. **Carried to C4 / follow-up (C3 reviewer, non-blocking):** (2) the intraday failure text names the buy-list and Watchlist Enter Now, which that lane doesn't produce (a lane-specific tail); (4) 8 cron test files run with an unread group read because their fixtures have no `held_tickers` (test_still_ready, test_watchlist_entries_headless, test_cron_daily_budget, test_r5_c4_split_decision, test_r7_c3_unpriced_share, test_entry_hold_c4b, test_after_close_hold_c1, test_news_feed_tripwire): none masked today, but a future `picks == []` assertion there would pass vacuously; a shared fixture; (5) the zero-pick explainer's "N correlated-group cap" counts adds and overflow beside pick counts; (7) `log_line` prints state=unread for one malformed component of an ok read; (round 2) a malformed non-HELD decision carrying check "group" would still get kind "group" (`decide` can't produce it). New red path: a scan with a `no_bundles` / `empty_port_df` ctx now goes red with `group_unread` through the Watchlist's own read (Q16 A). Earlier: 2026-12-20 (late): **C3 DESIGNED** (Opus planner `claude-opus-5-5`, PROCEED WITH CHANGES, read-only at `fe5c1216`; lead spot-checked: ctx `held_tickers` is the raw holdings list, headless_alert_engine.py:336-338 / :537; `_group_held_card` returns None on a non-dict decision, watchlist_advisor.py:1442, a fail-open the cron would reach; `gate_ledger._WATCHLIST_KIND["group"] = "G-39"`, :279; the tone / macro / journal / trend unread failure precedent, cron_runner.py ~3639-3666; `tests/test_headless_alert_engine.py:1071` `_APP_ONLY_BRIEF_KWARGS` pins the cron NOT passing group_read). **C3 design:** new pure helpers in `group_cap_surfaces.py` (gate file, count stays 209): `read_for_ctx(ctx, today)` (raw `held_tickers`, strict weights, ET today; `no_holdings` → not_applicable; any other not-ok ctx or exception → unread), `held_counts`, `log_line`, `held_line`, `failure_line`. `compute_morning_picks` builds ONE read after `trend_state`, passes `group_read=` to `build_daily_briefing`, puts it in `entry_context` (both returns) and `diag["group_cap"]`; the intraday lane is wired through the same function; premarket builds no Grow Today. `compute_watchlist_entries` uses the shared read, else its own (an `entry_context` without it never means "not wired"), passes it to `build_watchlist_recommendation`, gains `checks_held` kinds group_unread / group_unmeasured. `_group_held_card` returns None only on an explicit CLEAR (fail-closed fix). **No `notify.py` change:** no cron email names any gate's held pick; an unread read empties both lists, so the voice is the lane-failure email. Log lines every scan / intraday run ("entry group cap: state=…"), a held-names line when a bucket is non-empty, the zero-pick explainer counts. Every downstream cron reader (picks, Go set, new_pick / overflow rows, budget, G-32 shadow, Watchlist capture, intraday go_picks) reads only post-pass buckets. History: cron rec rows exclude group-held names; new G-39 / G-39g rows with source "cron" (read per source: the cron has no G-25 / G-26 add maps); no version. Tests: read / bucket / Watchlist-card parity, AST both ends, unread / firm / trend-held / no_holdings / early-return cases, time-context matrix; cron test fixtures with no `held_tickers` get a module-local stub only where verified. **Owner 2026-12-20: yes, as recommended:** `group_unread` reddens the scan and intraday lanes (red heartbeat + failure email), on trend-held days too (the tone / macro / journal / trend precedent). Build started the same evening. C2b follow-ups placed: `_group_held_card` fail-closed in C3; held names writing Watchlist G-39 rows noted in the C3 commit body; the rest (SOURCE_SELF prefers Home's cache, Analysis 6mo bundle not-held only, `apply_group` exception names the group check, `cache_entry` failure stores unread, `soft_caution`, AST pins) in C4. Push outside cron windows (weekdays not 07:00-11:45 ET, ~16:00-17:00 ET). Earlier: 2026-12-20: **C2b BUILT** (Watchlist step last in ENTER_NOW, G-39; Analysis / Research `apply_group`; redeploy relay + direct leg; Home publishes the displayed Brief's read; Opus reviewer SHIP). **Carried to C3 / follow-up (C2b reviewer, non-blocking):** Watchlist SOURCE_SELF should use Home's fresh `_group_cap_cache` before building its own read; `_group_held_card` returns None only on an explicit CLEAR (malformed → unread card); Analysis 6mo group bundle only for not-held names, loaded once in parallel under the spinner; `apply_group`'s exception hold names the group check, not the fit check; `cache_entry` failure could store an explicit unread read instead of None ("open Home first" is wrong right after Home); the group card could keep `soft_caution`; AST pins for the publish None branches and the 3mo-only swap; held names reaching Watchlist ENTER_NOW write G-39 rows (G-05/G-06 precedent). User Guide text with C4 / C7. Earlier: **C2a BUILT** (Grow Today final pass, ledger G-39g, Home `_group_cap_cache`, memo, `group_cap_surfaces.py`; Opus planner PROCEED with D1–D9 accepted by the lead: Watchlist step last in ENTER_NOW, Analysis/Research via a new `analysis_fit_hold.apply_group`, redeploy relay + direct leg, coarse `memo_signature`, cache = read verbatim + day/epoch, overflow → `group_held_other`, clause split, expiry with Home's snapshot, `_PICK_ORDER` after the sector gates; Opus reviewer SHIP). **Carried to C2b:** decide a name the Brief already carries from the Brief's own buckets (or publish the read the Brief used) so Watchlist / Analysis never disagree with a memoised Grow Today; redeploy relay adds `group_held_other` (or the direct leg covers it); AST pin that `_render_grow_held_lists` calls `held_blocks`; pin `group_cap.read`'s held-tickers argument, not a text window; extend `_PRODUCER_IDS` to group_cap.py; debrief label "(cleared every other check)"; `_held_out_groups` no-decision label "⏸"; optional: flat-day names through the group check. **C3 before the trend hold lifts.** Earlier: **C1 BUILT** (`stock_analyzer/group_cap.py`, not wired; Opus reviewer FIX-FIRST then SHIP). **§3 / §4 changed by the review (lead call, safe direction of Q5):** `hi` = `lo` + the unmeasured weights understated a group, because an unmeasured holding can chain the tested group to any other group. Now a held name whose prices didn't load makes the read unread (Q16 A), and while any held name is unmeasured (too young, or a flat price, reason `flat`) the worst case is the whole book, so every buy is "no decision" except firm holds. Costs nothing today (no young holding); revisit with YoungListingPolicy before an IPO buy. Next: C2, which also carries the reviewer's round-2 note: on the candidate path in `decide`, check `L and lo >= cap` before `hi is None` (today a known over-cap group with an unknown weight elsewhere reads "no decision", still held but with no G-39g row), with its probe as a test; and C2 checks that `held_data` covers every held ticker (an unpriced holding now holds every buy). Earlier: DESIGNED; **owner answered Q1–Q16 as recommended, with Q2 = 35%** (after the lead's risk analysis, `docs/reviews/2026-12-20-group-cap-risk-analysis.md` §4). Decisions: Q1 hold + room, staged (C1–C4 hold, C5 room after LeverageLimits B-core), no trim; **Q2 `GROUP_CEILING` = 35.0** (% of pre-trade gross; set alongside LeverageLimits B Q1, still owed; re-checked at the trend-hold lift against the "Also held when the trend lifts" lines); Q3 reuse `CORR_HIGH_PAIRS_THRESHOLD` 0.65 single linkage; **Q4 `GROUP_LINK_LOOKBACK_SESSIONS` = 5**; Q5 fail closed only when the worst case breaches; Q6 room in `allocate` after B-core; Q7 no group trim now (joint with LeverageLimits C); Q8 A "No trim on this pair"; Q9 preview never blocks, G-39 / G-39g count as held-call gates; Q10 no swap rule; Q11 log `SectorCapPreTradeOnly` and fold a per-sector room into C5; Q12 yes; Q13 pre-trade gross; Q14 G-39 / G-39g; Q15 as planned; Q16 A (hold every buy when the group check can't run). Opus planner (claude-opus-5-5), verdict PROCEED WITH CHANGES, read-only at HEAD `b0425810`. Next: C1 after Option B commits (and after batch 1d, which edits `cluster_watch.py`); planner-to-lead notes below are unchanged.

Golden rule (CLAUDE.md Operating posture, 2026-12-20): **the app decides, it does not inform.**

## 0. Facts verified at HEAD

- **Clusters.** `portfolio_intelligence.correlation_clusters` (portfolio_intelligence.py:32) links held names through chains of pairs at or above `CORR_HIGH_PAIRS_THRESHOLD` 0.65 (constants.py:296). It counts a missing weight as 0 (`(weights or {}).get(t, 0.0)`, :127) and returns `[]` on any exception (:144-145, the ClusterExceptionReadsEmpty row).
- **Home largest-group line.** `cluster_watch.largest_cluster_read` (cluster_watch.py:158) wraps the cluster call with a strict weight sum (:70-84: None, never 0), a cross-check (:201-202) and five states. Its text ends "Awareness only; the app sets no limit on groups." (:338-341). It renders at app.py:11080-11100. The 🕸 Correlation Clusters tab says the same at app.py:24930-24931, and the User Guide does too at app.py:51475.
- **The matrix.** `corr_window.corr_matrix` (corr_window.py:100) counts only holdings with at least `CORR_MIN_OBS_TRUSTED` 20 returns (constants.py:312). Each pair is measured on its own shared dates. Younger and unpriced holdings are left out and named in coverage `left_out`.
- **Existing caps.** `SECTOR_CEILING` 35.0 (constants.py:165) and `SINGLE_NAME_CEILING` 15.0 (constants.py:167). The single-name cap binds on the whole position after an add, with a pre-trade gross denominator (owner D1 2026-10-19).
  - Grow Today's sector gate G-16 is **pre-trade only**: `_breached_sectors = {… if _w >= SECTOR_CEILING}` (daily_briefing.py:1162-1172).
  - New picks: daily_briefing.py:1824-1837. Adds: `_add_block_gate`, daily_briefing.py:1367.
  - A sector at 34% can take a 10% buy, and two same-day picks can overshoot together.
- **Add-gate order.** `_add_block_gate` (daily_briefing.py:1338) runs CARD → G-20 → G-24 → G-16 → G-01 → G-04 → G-09 → G-26 → G-25 → ENTRY → G-06 → CORR_UNMEASURED → CORR_UNREAD → BETA_UNKNOWN → FIT_UNPRICED (:1361-1405).
- **The trend hold** is a final pass: `grow = trend_hold.apply_to_grow(...)` (daily_briefing.py:5695). G-37g is written only when the trend is the sole hold (requirements G-37g row). The Watchlist's G-37 has the same sole-hold rule (watchlist_advisor.py:1371-1379).
- **G-26** (pair_add_gate.py:56) pauses adds on both ends of a danger pair (≥ 0.80, both held), with no weight floor. **G-25** (cluster_add_gate.py:55-113) pauses adds on the ends of a NEW pair since the last acknowledged Structural Scan. Neither limits a group's combined weight.
- **The 📡 Signals PAIR_RISK card** says "Consider trimming **{weaker}** … and keeping **{stronger}**" (app.py:21335-21347, built at portfolio.py:2504-2523). It has no size and no Act Today card. It is sweep row #3, placed into this design.
- **Portfolio-fit gate.** One route serves the Watchlist ENTER_NOW and the 📈 Analysis / Research decision: `watchlist_advisor.portfolio_fit_hold` (watchlist_advisor.py:158) → `_portfolio_risk_gate` (:171), applied to Analysis by `analysis_fit_hold.apply` (analysis_fit_hold.py:221). Option B's `buy_decision.decide` runs that stack.
- **Redeploy.** `redeploy_buy_check` relays Grow Today's per-ticker hold buckets (redeploy_buy_check.py:55-77, `grow_ticker_hold`).
- **"Bought while held" tagging** reads `gate_held_buys.HELD_CALL_GATES` (gate_held_buys.py ~62-70). Every `gate_registry` id must be classified, and a test fails otherwise.
- **The cron never builds correlation maps** (pair_add_gate.py:67-74). It does hold `held_data` (headless_alert_engine.py:1120, `compute_morning_picks`) and candidate bundles, so a pure group read can run there.
- **Home memo.** `_synth_sig` folds G-25's `baseline_signature` (app.py:9104); `_SYNTH_SCHEMA_VER = 69` (app.py:9128).
- **Budget.** `daily_budget.allocate` is at :279 and `BUDGET_SIZING_VERSION` 7 at :62. LeverageLimits B §5 already reserves a "group" room in `allocate` (`cut_by` "group", rec code `budget_group_capped`).
- **Gate ids.** G-38 is the last used (the stopgap; LeverageLimits rewrites it under the same id). The next free is **G-39**. **F-354** is taken by Option B and LeverageLimits takes the next one, so this plan takes the next free F-ID at build.

## 1. Question 1: B, C, or B then C

**B as originally framed is retired.** An "advisory on buy screens" is a warning beside a buy that still says Buy. That is a second voice, which the golden rule forbids. B reworded as a decision ("Not an add today: group at 42.4%") is a hold, and that is C.

A third variant, **B′**, would put the decision on the Home line and in the override preview only, with no gate on app buys. It is rejected: on the first day after the trend hold lifts, Home would say "no buys into this group" while Grow Today sizes a buy into it. That is two voices on money.

The real choice is the shape of C:

| Shape | What it does | Mirrors | Weakness |
|---|---|---|---|
| C-hold | Group weight ≥ cap → no add to a member and no new buy that joins the group (ledgered hold) | G-16 sector (pre-trade) | A 34% group can take a 10% buy (overshoot); two same-day buys overshoot together |
| **C-hold + room (recommended)** | C-hold, plus each buy sized so the group after the buy stays ≤ cap, sharing one room across the day in `allocate` | `SINGLE_NAME_CEILING` D1 (whole position after the add) | Needs LeverageLimits B-core's room framework |
| C-hold + room + trim | Above, plus a sized group trim when the group is over the cap | Sector Hard Cap trim | A new sell rule on a group whose membership rests on ~21 sessions of ANT; collides with LeverageLimits C (§4) |

**Recommended:** C-hold + room, buys only. The trim leg goes to the joint sell design with LeverageLimits C (Q7).

## 2. Membership: how a group is defined and kept stable

**Join rule (Q3).** Reuse `CORR_HIGH_PAIRS_THRESHOLD` 0.65 with single linkage: the same rule as `correlation_clusters`, so the group the gate caps is the group Home names and the 🕸 tab shows. A separate gate threshold would create a second group definition. That is two voices.

**Flicker evidence (arithmetic, not data).** The standard error of a correlation is about (1 − r²)/√(n − 1).
- At r = 0.67 on n = 21 returns (ANT today) that is about **0.12**, so ANT's 0.67 / 0.69 links can cross 0.65 in either direction from one day to the next.
- At n = 60 it is about 0.07; at n = 126 about 0.05.
- If the ANT–CRWD link drops, the group splits into {CRWD, OKTA} and {ANT, SNDK}, and the gate would flip between "held" and "room".

**Stability options (Q4):**
- **M-a, today's matrix only.** Simplest, and it matches the current Home line, but it flaps on thin links.
- **M-b, lookback union (recommended).** A link counts if it was ≥ 0.65 in **any** of the last K completed sessions' windows. Groups are the connected components of the union of those links.
  - It is stateless: no DB, recomputed from price history, so app and cron agree. Entry is immediate (conservative). Exit lags K sessions.
  - New constant `GROUP_LINK_LOOKBACK_SESSIONS`. Options: 1 (= M-a), 5 (one week), 10.
- **M-c, persisted membership with entry and exit lines.** Rejected: it adds a DB write path, a cron/app write race and a review-required data-integrity path for a display-sized benefit.

**Data window.** All day, every day, membership reads bars dated **before today's ET date**: the previous completed session, the same "session before today" rule as LeverageLimits B freshness #2. The 09:45 email, the 15:00 Home visit, the evening visit and the weekend all agree. Weights are live (the gate weight at today's prices, through `_gate_wt` at daily_briefing.py:380). The Home line names both freshnesses: "linked as of Fri Dec 18 close; weight at today's prices". That keeps one freshness per number.

**Short-history links.** A link on ≥ `CORR_MIN_OBS_TRUSTED` shared returns counts, so ANT at ~21 counts. The card names the shortest history. This is the conservative side, and it keeps the owner's 12-18 reading (ANT in the group).

**Chain-joined members (SNDK through ANT)** count, because single linkage. Under M-b, SNDK stays in for K sessions after its last link.

## 3. Unread and unmeasured inputs: never understated

The group read uses three states (`None` / clean / populated). Each group carries a weight **range**:
- `lo` = the sum of the members' gate weights. It is None if any member's weight is missing or NaN; never 0 (cluster_watch.py:70-84 rule).
- `hi` = `lo` plus the weights of every holding left out of the latest window (`short_history` / `no_prices`) or unpriced, because any of them could belong.

| Input state | Decision |
|---|---|
| Read couldn't run (no matrix, all-NaN, thin book sample, exception) | Every add and every stock / ETF new buy held: "No buy decision on correlated groups today: the group check couldn't run (reason)." This is the G-34 entry-fail-closed rule. No ledger row. |
| `lo` ≥ cap | Held, ledgered (G-39g / G-39) |
| `hi` ≥ cap > `lo` | Held as "no decision" (names the unmeasured holding), no ledger row (CORR_UNMEASURED precedent) |
| `hi` < cap | Room = cap − `hi` (as a % of the pre-trade gross book) |
| Weight unknown for a member | "No decision" hold for buys into that group |
| No groups, verified | Clean: no group limit today |
| Not applicable (fewer than two priced holdings) | Clean |

**Fix the class: ClusterExceptionReadsEmpty.** The new module does **not** call `correlation_clusters`. It owns a small components function over the union edge set, and a K = 1 parity test pins its groups to `correlation_clusters`' tickers on the same matrix. That keeps `portfolio_intelligence.py` out of `_GATE_FILES` (it isn't a member today). ClusterExceptionReadsEmpty stays its own optional chunk C0 (G-25 holds on `None`), per its row's fix spec.

## 4. Question 4: testing a candidate that is not yet held

- **Links.** The candidate's closes come from its own bundle, truncated with the same rule (§2). It is measured pairwise against **every** held name, not only grouped ones, in each of the K windows.
  - A pair with ≥ `CORR_MIN_OBS_TRUSTED` shared returns at or above 0.65 is a link.
  - A pair with fewer is **unmeasured**.
- **Its group after the buy** = the union of the components of every linked held name, singletons included. So a candidate linked to a lone held name forms a new group, and a candidate that bridges two groups merges them: weight = w(G1) + w(G2).
- **Worst case for unmeasured pairs** adds those names' components to `hi`. If even the worst case fits, the buy is decided normally. Otherwise:
  - firm held when `lo` ≥ cap;
  - "no decision" when only `hi` ≥ cap, naming the shared-return count.
  - Under today's 42.4% group, a young candidate (for example an IPO) is held unless the owner picks the other branch of Q5. That ties to YoungListingPolicy, which still waits for its planner.
- **Weight.** The candidate's own size counts only in the room (C5). The hold compares the group's pre-trade weight to the cap. Denominator: pre-trade gross, as D1.
- **ETFs** are tested the same way, both held and as candidates (memory `feedback_reused_gate_check_funds`).
- `portfolio.correlation_to_portfolio` (portfolio.py:2002) is book-level, not per-member, so it is **not** reused.

## 5. Question 2: where it decides

| Surface | Decision | How |
|---|---|---|
| Grow Today adds and new picks (stock, ETF) | Held (G-39g) or sized within the room | A **final pass right after `trend_hold.apply_to_grow`** (daily_briefing.py:5695), `group_cap.apply_to_grow`, moving survivors to `group_held_picks` / `group_held_adds`. Room cut in `allocate` (C5). |
| Greyed trend-held cards | One display-only line, "Also held when the trend lifts: {group} is {lo}%, at or above your {cap}% group cap." | Not ledgered (`trend_hold.bear_caption` precedent). This is where the owner's overrides happen. |
| Watchlist ENTER_NOW, Analysis, Research box | Hard kind `group` in `_portfolio_risk_gate` → NEAR_ENTRY (G-39); `analysis_fit_hold.hold` gets a `group` branch | One route, so Watchlist, Analysis and Option B's Research box agree by construction. Held names on Analysis relay Grow Today's add box (Option B Q8-7). |
| Redeploy headline | Relays | `redeploy_buy_check` adds `group_held_picks` to its Grow Today bucket map (redeploy_buy_check.py:55-77) |
| Scan / intraday / premarket emails (cron) | Same as Grow Today / Watchlist | The cron computes the same read from its `held_data` and candidate bundles. No silent difference. |
| Home ⚠️ Notices line (replaces the F-348 text and batch 1d's interim line) | The group decision (§9) | `cluster_watch.py` renders `group_cap`'s read |
| 🕸 Correlation Clusters tab (sweep #2) | Relays the Home decision line under today's raw clusters | app.py ~24930 |
| 📡 Signals PAIR_RISK card (sweep #3) | Q8 | app.py:21335-21347 |
| Trade Journal BUY preview (the override path) | "This buy puts {group} at about {x}%, above your {cap}% group cap: the app would not buy this today. This entry is not blocked." | Next to LeverageLimits B's leverage preview line (`budget_view.buy_preview`, app.py:36420). Logging a real trade is never blocked. |
| Act Today | Nothing | No sell leg (Q7). Holds are a today-decision on the buy side only, which keeps the calm posture. |

**A same-day swap is not a special rule (Q10).** The weight is live after logged trades, so a logged sale of one member opens room for a buy of another member. That matches the owner's 12-18 override exception automatically.

**The sell leg (Q7).** No group trim in this build. The Home line states "No group trim" as a decision. The trim leg belongs in one sell-sizing pass with LeverageLimits C, because both reduce the same high-beta, levered book. Two separate sizers would double-sell and break dedupe by dimension. The seam: C reads `over_dollars`; a group trim would read the group's over-cap dollars; one pass picks names once.

## 6. Question 5: interaction, one budget voice

- **Order inside Grow Today.** G-16, G-04, G-25 and G-26 keep their positions and their ledger rows. The group gate runs **after** the trend pass, so it adds no rows on trend-held days and changes nothing in the G-37 / G-37g populations behind the 2027-01-07 entry-regime read and the ~2027-01-15 gate-ledger look (test 12). On the Watchlist lane, the build verifies where the trend hold sits relative to `_portfolio_risk_gate`. The same test pins G-37 rows as unchanged.
- **G-26 vs the group cap** are different dimensions: near-duplicate pair vs combined weight. Both stay, and they don't contradict each other, because both only hold. The card names the first binding gate. G-25 is unchanged.
- **One room voice in `allocate`.** Rooms: the day budget, the leverage room (LeverageLimits B) and **a room per group**, consumed in candidate order.
  - Unlogged committed allocations count against their group (the same `committed` path as B).
  - Each entry records the room that bound it: `cut_by` "group" / `exhausted_by` "group_room".
  - Tie order: leverage, then group, then day. The remainder floor `BUDGET_PARTIAL_MIN_FRACTION` applies.
  - The boundary agreement is pinned: room ≤ 0 exactly when `lo` ≥ cap, so `allocate` never sizes what the final pass holds.
- **Leverage.** The 3.0× stopgap (G-38) is unchanged until B-core. The group cap is on gross, so a group's share of capital = group% × L (LeverageLimits B §5); the owner sets Q2 alongside B's Q1.
- **Sizing versions.** If C5 ships after B-core, bump both sizing versions 8 → 9, keep them equal, regenerate the grow_today golden file, and add rec code `budget_group_capped` to `hold_reasons.BUDGET_CODES`, `budget_view.rec_budget_state` and `cron_runner._rec_budget_state`.
- **If tripwire (iv) fires on the 50% leg before B-core:** ship C1–C4 (hold, Home line, cron parity). While the trend hold binds, app buys stay held either way. C5 follows B-core. If (i) and (iv) fire together (the hold lifts): B-core first, then C1–C5.

## 7. Question 7: coordination

- **New key `_group_cap_cache`**, published by Home. It holds the read without series, the held closes trimmed to the window (for off-Home candidate tests), `day` (ET), `as_of` (the session) and `built_at`.
  - Tier **TIER_GATE**, surface "correlated-group cap".
  - Register it in `coord_freshness.py` and `docs/coordination-caches.md` **in the same commit**.
  - `None` = Home's read failed. Consumers read it through `util.get_or_offline` and decide from it only when `day` is today.
  - If it is missing or not today's, the consumer holds with the existing `HOME_NOT_LOADED_WHY` (LeverageLimits B precedent).
- **Home memo.** The group read's signature (state, groups' members, `lo` / `hi` rounded, `as_of`) joins `_synth_sig` next to G-25's (app.py:9104). Bump `_SYNTH_SCHEMA_VER` 69 → next.
- **C5** adds group fields to `_new_position_budget_cache`, which is already registered.

## 8. Question 6: owner values (all go in constants.py; the planner picks none)

**V1 `GROUP_CEILING`** (% of the pre-trade gross book). The columns are arithmetic, not evidence:

| Cap | Room at 42.4% (12-18) | Share of net capital at L 2.0 / 2.5 | Equity hit from a −20% group move at 2.02× | Fewest members to reach it (15% name cap) |
|---|---|---|---|---|
| 35 | none (7.4 pp over) | 70% / 87.5% | −14.1% | 3 |
| 40 | none (2.4 pp over) | 80% / 100% | −16.2% | 3 |
| 45 | 2.6 pp | 90% / 112.5% | −18.2% | 3 |
| 50 | 7.6 pp | 100% / 125% | −20.2% | 4 |

Today's group at 42.4% and 2.02× is −17.1% of equity on a −20% group move.

Evidence on record:
- The owner's own override rule uses 35 (12-18, mirroring `SECTOR_CEILING`); tripwire (iv) uses 50.
- The 10-19 pattern was one high-beta pocket × about 3× leverage: equity −22% from 10-09 to 10-19 (LeverageLimits B §4).
- Picking 35 reuses a number already on screen. Any other value adds a new one.

**V2 `GROUP_LINK_LOOKBACK_SESSIONS`** (Q4): 1 / 5 / 10.

**V3 join threshold:** reuse 0.65 (Q3), so no new constant.

**V4 remainder floor:** reuse `BUDGET_PARTIAL_MIN_FRACTION`.

## 9. Decision strings (drafts; C4 finalises them)

Every limit is formatted from the constant. No `$…$` pairs, no `**` inside HTML, and dollars masked in privacy mode.

| Where | State | Text |
|---|---|---|
| Home line | Over cap | "{HEAD} ANT, CRWD, OKTA, SNDK · 42.4% of holdings value (linked as of Fri Dec 18 close; weight at today's prices), at or above your 35% group cap. No buys into this group today: no adds to these four and no new buy that moves with them. Buys reopen when the group is under 35%. No group trim: the app sells on stops, Sell calls and the sector and single-name caps, not on group weight." (the last sentence depends on Q7) |
| Home line | Under cap | (shipped C4a until C5: "Adds to these two aren't held for group weight today; a new buy is held when the holdings it moves with together reach 35% …") "{HEAD} CRWD, OKTA · 28.1% … Buys into this group are sized to keep it at or under your 35% group cap: room for about 6.9% of the book today." |
| Home line | Range straddles | "{HEAD} … could be up to 36.2%: ANT's correlation can't be measured yet (12 daily returns, 20 needed). No buy into this group today until it can be." |
| Home line | Unmeasured | "{HEAD} couldn't be measured this run ({reason}). No adds or new buys today until the group check can run." |
| Home line | None, verified | "{HEAD} none: no two holdings have a correlation of 0.65 or more. No group limit on buys today." |
| Grow Today add card / Analysis | Held | "Not an add today: {T} is in a correlated group ({members}) at {lo}% of your book, at or above your {cap}% group cap. Clears when the group is under {cap}%." |
| New pick / Watchlist / Research | Held | "Not buying today: {T} moves with {member} ({corr}), whose group is {lo}% of your book, at or above your {cap}% group cap." |
| Card | No decision | "No buy decision: {T}'s link to the {group} group can't be measured ({n} shared returns, {need} needed), and the group could reach your {cap}% cap." |
| Card | Partial | "Buy {n} shares: cut from {m} to keep the {group} group at or under your {cap}% cap." |
| Trend-held greyed card | Also held | "Also held when the trend lifts: {group} is {lo}%, at or above your {cap}% group cap." |
| Trade Journal preview | Over after the buy | "This buy puts {group} at about {x}%, above your {cap}% group cap: the app would not buy this today. This entry is not blocked." |
| Signals pair card (Q8 = A) | Danger pair | (shipped C4a: "Grow Today pauses adds …") "No trim on this pair: the app pauses adds on both names while they stay at or above 0.80, and sells on stops, Sell calls and caps, not on correlation alone." |

**Golden-rule check:** every string above states a decision (held / sized / no buy / no trim / no decision with the reason). None says "awareness", "informational", "consider", "may", "heads-up" or "your judgment". The preview's "not blocked" is a fact about the journal write beside the app's stated call, not a second opinion. Test 14 pins all of this.

## 10. Chunks

| Chunk | Contents | Kind / review | Files |
|---|---|---|---|
| C0 (optional, any time) `fix(` | ClusterExceptionReadsEmpty per its row: `None` on exception; G-25 holds with "couldn't check" | Decision-bearing, Opus | portfolio_intelligence.py, cluster_add_gate.py, app.py stress sites (~23218, ~23357), tests |
| C1 `feat(` | New pure `stock_analyzer/group_cap.py`: `session_ends(today, k)`, `read(...)`, `decide_buy(...)`, `apply_to_grow(...)`, text builders. Constants V1 / V2 + architecture rows. Not wired. | Decision-bearing (constants), Opus | group_cap.py, constants.py, `.claude/hooks/pre_tool_checks.py` (+1 `_GATE_FILES`, 206 → 207 before LeverageLimits' changes), docs/review-policy.md reason line, docs/architecture.md, tests/test_group_cap.py |
| C2 `feat(` | Grow Today final pass and buckets (G-39g); `_portfolio_risk_gate` kind `group` (G-39); `analysis_fit_hold` branch; `redeploy_buy_check` bucket; `gate_registry` ids; `gate_held_buys` classification (Q9); `gate_ledger` Watchlist kind map; `hold_reasons`; Home wiring, `_group_cap_cache`, coord_freshness, memo signature and schema bump | Decision-bearing, Opus. Waits for Option B to commit. | daily_briefing.py, watchlist_advisor.py, analysis_fit_hold.py, redeploy_buy_check.py, gate_registry.py, gate_held_buys.py, gate_ledger.py, hold_reasons.py, coord_freshness.py, app.py, tests |
| C3 `feat(` (BUILT 2026-12-20) | Cron parity: read in `compute_morning_picks` and the Watchlist lane; no email wording change (an unread read is the lane-failure email) | Decision-bearing, Opus. No push in a cron window. | headless_alert_engine.py, cron_runner.py, group_cap_surfaces.py, watchlist_advisor.py, daily_briefing.py (docstring), tests |
| C4 `feat(` | Home line rewrite (`cluster_watch.py` renders group_cap; its five states kept, sweep note), 🕸 tab relay (#2), Signals pair card (#3, Q8) and the same decision line on 🔗 Risk Analysis → Dashboard's "Correlated pairs" cards (app.py ~22376-22383, "These positions move together." with no decision; found from the owner's 2026-12-20 batch 1d screenshot), trend-held "also held" line, AwarenessOnlyText ratchet entries for these sites | Decision-bearing (gate file), Opus | cluster_watch.py, app.py ~11080-11100, ~24930, ~21335-21347, tests |
| C5 `feat(sizing)` (after LeverageLimits B-core) | Per-group room in `allocate`; committed allocations per group; `cut_by` / `exhausted_by`; rec code; version bump; golden file; card notes; cron `_run_daily_budget` | Decision-bearing, Opus | daily_budget.py, budget_view.py, hold_reasons.py, headless_alert_engine.py, cron_runner.py, daily_briefing.py (version), tests |
| C6 `feat(` | Trade Journal BUY preview line | Decision-bearing (new surface), Opus | budget_view.py (or group_cap.py), app.py ~36420, tests |
| C7 `docs(` | Next free F-ID; G-39 / G-39g rows in requirements §2A.3; amend F-348; User Guide (app.py:51475 cluster sentence, plus the concentration-gate text); docs/user-manual.md; architecture §4.0.2 and the constants table; coordination-caches; register (close ClusterWeightUncapped and AwarenessOnlyText legs #1–#3; log the rows in Q11 / Q12); shipped-log; CLAUDE.md queue plus tripwire (iv) retired; live-checks legs; memory | Lead (policy text) | docs |

Mechanical inside these chunks: text-pin re-pointing, golden-file regeneration and the doc-writer prose for the user manual (lead verifies).

## 11. Tests the build must include (each failing test first)

1. **Cap boundary.** `lo` exactly at cap → held (inclusive `>=`, as G-16); just under → room; room of exactly one share; the remainder floor applies.
2. **Never understated.** A member's weight None / NaN / missing → no decision, never summed as 0. An unmeasured holding raises `hi` only.
3. **Range.** `hi` ≥ cap > `lo` → no-decision hold with no ledger row; `lo` ≥ cap → G-39g row.
4. **Lookback.** A link present in window K−1 counts; one present only in window K doesn't. Entry is immediate. K = 1 equals `correlation_clusters`' tickers on the same matrix (parity).
5. **Candidate cases.** Linked to a singleton → forms a group. Bridges two groups → merged weight. Unmeasured pair with the worst case fitting → sized. Worst case breaching → no decision. An ETF candidate and a held ETF member.
6. **Chain member (SNDK via ANT)** is held. Dropping the ANT link reflows only after K sessions.
7. **Read failure states.** No matrix, all-NaN, exception, thin book sample → every add and new stock / ETF buy held. Not applicable and none-verified → clean.
8. **Time-context matrix.**
   - Membership uses bars dated before today ET at 09:45, 15:00 and 20:00 on a weekday (same answer).
   - A Saturday / Sunday visit uses Friday's bar; Monday 09:45 also uses Friday's.
   - A holiday: a Fri 2026-12-25 visit uses Thu 12-24.
   - The DST change: Sun 2027-03-14 and Mon 2027-03-15 09:45.
   - A BUY logged a day late and a SELL logged a day late: weight follows the journal once logged, never counted twice.
   - A same-day swap: a logged member sale opens room exactly once.
9. **App / cron parity.** The same inputs give the same per-ticker decision through `_grow_today` and the cron path.
10. **AST wiring, both ends.** Every production `build_daily_briefing` / `_portfolio_risk_gate` caller passes a group read. Home publishes `_group_cap_cache`, and it is in `coord_freshness`. Consumers use `get_or_offline`.
11. **Memo.** A changed group read changes `_synth_sig`. The schema version is bumped.
12. **Measurements unconfounded.** A trend-held day writes identical G-37g and G-37 rows with and without the group gate. No G-39g row on a trend-held day.
13. **gate_held_buys.** G-39g / G-39 are classified (the unclassified-id test passes). An override buy into a capped group is tagged per Q9.
14. **Golden-rule wording.** No group string contains "awareness", "informational", "consider", "no limit on groups" or "judgment". The pair card holds no "Consider trimming". Dollars masked. No `$…$` in captions.
15. **Buy side only.** No group string contains "sell" except the "No group trim" sentence. No sell / trim / stop module imports `group_cap`.
16. **C5.** Property test: group$ + committed + sized ≤ cap × gross for random candidate sets. Unlogged allocation consumes room; once logged it counts only through weight. The tie order is named. Sizing versions are equal. Rec-code tables are equal. `check_constants_documented` passes.
17. **Redeploy.** `redeploy_buy_check` holds a group-held pick.

## 12. Owner questions (recommendation first where the planner has one)

- **Q1 Shape.** Recommend **C-hold + room, buys only**; B as framed retired (§1). Or C-hold alone (overshoot accepted, as the sector cap does today).
- **Q2 Cap value (V1).** Owner policy, no recommendation. Table in §8. Choose it alongside LeverageLimits B Q1, because group% × L is the share of capital.
- **Q3 Join rule.** Recommend **reuse 0.65 single linkage** (one group definition everywhere). Or a separate gate threshold.
- **Q4 Membership stability.** Recommend **M-b lookback union**, with the owner setting K (1 / 5 / 10).
- **Q5 Unmeasured candidate or holding.** Recommend **fail closed only when the worst case would breach the cap**. Or treat an unmeasured pair as unlinked (fails open; a young high-beta AI listing is the case it would miss).
- **Q6 Room.** Recommend **post-trade room in `allocate`** (C5, after B-core). Or binary only.
- **Q7 Sell leg.** Recommend **none now**: the Home line states "No group trim", and the trim leg is designed with LeverageLimits C as one reduce pass. Or a sized group trim now.
- **Q8 Signals pair card.** Recommend **(A) the "No trim on this pair" decision line**. Or (B) a sized pair trim, which is a new sell rule for the same joint design as Q7.
- **Q9 Override path.** Recommend **the Trade Journal BUY preview states the call and never blocks**, and **G-39g / G-39 count as "held call" gates** for "bought while held".
- **Q10 Swap.** Recommend **no special rule**: live weight after logged trades (§5).
- **Q11 Sector sibling (fix the class).** G-16 / G-05 are pre-trade only (daily_briefing.py:1162-1172, :1824-1837), so a sector can overshoot 35% in one buy or with two same-day picks. Recommend **log `SectorCapPreTradeOnly` (M · buy, H when tripwire (i) fires)** and fold a per-sector room into C5's per-bucket room, which is a sector-policy change for the owner. Or log only.
- **Q12 Rows to log.** `SectorCapPreTradeOnly` (Q11). C2 adds a test so that `redeploy_buy_check` can never name a group-held pick, so no row is needed.
- **Q13 Denominator.** Recommend **pre-trade gross**, as `SECTOR_CEILING` / D1. Or net capital, which would add a second basis.
- **Q14 Gate ids.** G-39 (Watchlist / Analysis) and G-39g (Grow Today), following the G-37 / G-37g convention. Confirm.
- **Q16 Scope of the fail-closed hold (lead, 2026-12-20).** §3 holds **every** add and new buy when the group read can't run. Under the 12-19 rank rule ("don't lose buying opportunities" first), and with young holdings like ANT making a thin sample likely, a failed read would stop every buy in the book, including names with no possible link to any group. Options: (A) as drafted, hold everything (the G-34 precedent); (B) hold only adds to names that were in a group at the last good read, plus new buys whose links can't be measured, and size the rest normally with a "group check couldn't run" line. Lead first leaned B; **revised to A** after the risk analysis (`docs/reviews/2026-12-20-group-cap-risk-analysis.md` Q16): a partial read widens the range instead of failing, so a full failure is a data outage that mostly holds buys through G-34 anyway. Cost of B: "the last good read" needs a stored copy, either across sessions or between the app and the cron, and that is the persisted state §2 rejected for M-c. So B means either a small stored read (a DB write path, Opus review) or narrowing B to "the last good read in this app session" (none in the cron). Owner call; if B, the planner re-checks the storage choice.
- **Q15 Timing.** Recommend **C1–C4 after Option B commits; C5 after LeverageLimits B-core; all before the trend hold lifts**. If tripwire (iv) fires on its 50% leg first, C1–C4 move to the front.

## 13. Risks and coordination

- **Double deciders.** Home, Grow Today, the Watchlist, Analysis / Research, Redeploy, the emails and the preview all call `group_cap` (Watchlist and Analysis through `_portfolio_risk_gate`). Nothing compares against `GROUP_CEILING` in app.py (`POLICY_DECISION_IN_RENDER` ratchet).
- **Intraday weight drift near the cap** can flip "held" and "room" within a day, as the sector cap can. There is no weight hysteresis. Raise it only if the owner sees churn.
- **Option B overlap.** Option B's C1b / C2 edit `buy_decision.py` and `analysis_fit_hold.py` tests, so C2 waits for Option B. Batch 3 edits `headless_alert_engine.py`, so C3 waits for it.
- **LeverageLimits B** owns `allocate`'s room framework. C5 plugs into it and doesn't fork it.
- **Push windows:** avoid the cron windows (memory `feedback_no_push_in_cron_window`).
- **Batch 1d's interim line** ("No group decision: the app has no cap on correlated groups yet.") is replaced by §9's Home line in C4. The 1d tests that pin the interim text are re-pointed there.

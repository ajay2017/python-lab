# ResearchReportPack: a full report for one ticker (📄 Full report popup)

**Status:** 2026-12-28: N5 REVERSED by the owner (GroupCapUnnamedBehindHold, U1 = A): behind an earlier hold the group step now runs as a listed hold (`analysis_fit_hold.note_group`) on 📈 Analysis and 🏠 Research, and the report's group row relays that call (✓ / ✗ / couldn't run); app.py's display-only `_rp_gwb` read and `build_core(group_would_be=)` are gone (F-356 addendum).

Earlier, BUILT 2026-12-27 (F-394). R1 `05524cc8`, C1b `5c713669`, C1-a `b1319dfe`, C1-b1 `efc1dab5`, C1-b2a `19ed9fbc`, C1-b2b `11119062`, C2-1 `4aee4c7f`, C2-2 `1da8756e`, C2-3 `84f69d8d`, C3 `81c4cb2d`, display fix `6cfc81e1`, C4 docs. Each commit Opus reviewer SHIP, 0 blocking. Owner live checks 1–2 seen 12-27; checks 3–8 owed (`docs/live-checks.md`). Not built from this plan: re-pointing 📈 Analysis's 📋 Analysis Summary export at the builder (register AnalysisSummaryNotFromReport).

**Earlier status:** REFRESHED 2026-12-27.
- An Opus planner re-check against HEAD `c753d8a9`: PROCEED WITH CHANGES.
- **R1 DONE** (`05524cc8`, `verdict_distance.py`, Opus SHIP 0 blocking).
- The owner's final N1–N6 came after a separate adversarial Opus pass (N2 kept; N1, N3, N4, N5, N6 changed).
- The section "Refresh 2026-12-27" at the end is the build spec and wins over everything above.
- Next is **C1**: buy_decision.py / analysis_fit_hold.py / verdict_distance.py / a new research_report.py, in parallel with lane B's C4c. It never touches buy_size.py, page_sizing.py or coord_freshness.py.
- C2 + C3 follow once C4c lands, then C4 (docs).
- The N1 `fix(analysis)` ships after C1, no later than C2's push.

**Earlier status (2026-12-20):** DESIGN APPROVED 2026-12-20. Planner (claude-opus-5-5) PROCEED WITH CHANGES; owner approved P1–P8 and mockup revision 2, all as recommended (section "Planner pass 2026-12-20" below is the build spec; where it differs from the sections above, the planner pass and revision 2 win). P8 logged as register row EntryRuleZoneSplit. R0 done (072135b7); **C1b done early, 2026-12-20 (`5c713669`, Opus SHIP 0 blocking)**. The rest waits for the group cap → 1e → 1b → the entry-timing batch (EntryRuleZoneSplit + EntryCheckNoExtension; register order change (d), owner 2026-12-20); next R1. If the entry-timing batch ships first as planned, C1 drops the interim Next-step zone sentence and the amber extension note and states the final rule. MOCKUP APPROVED 2026-12-20 (owner: "approved, all as recommended", Q1–Q11 below). Build queued after the group cap (ClusterWeightUncapped C1–C4) → batch 1e → batch 1b, unless the owner moves it. Register row: `ResearchReportPack` (M · buy).

**Approved mockup:** [docs/mockups/research-report-pack.html](../mockups/research-report-pack.html) (static, illustrative numbers; AMD as the example of a name heard in the news; a switch shows the four decision states). Verify the build against the mockup itself, not this text (memory `feedback_mockup_first_ux`).

## Why

Owner idea 2026-12-20: one report for a ticker heard in the news, so an override can be judged with all the evidence in one place. Today the evidence is spread over 🏠 Research a Stock, 📈 Analysis's six tabs, 🧠 AI Insights and ⚖️ Compare. The only export, 📈 Analysis → "📋 Analysis Summary" (app.py ~33861–33930), lacks the checks, news, fundamentals, the book and your trades, and it carries a fixed "Moderate Risk" label plus the hedging rating "Rationale" line.

## Shape (golden rule)

An **evidence pack**: the app's decision first, then the evidence behind it. One decision, from the same `buy_decision.decide` call (buy_decision.py:81) the 🔍 Research a Stock box renders through `research_view` (buy_decision.py:359). No second verdict, no LLM buy/sell call, no "consider…" wording. A section that couldn't load says so in words; a check that couldn't run shows "—" with the reason, never a green tick.

## Placement

A **📄 Full report ↗** button on the 🔍 Research a Stock box (app.py ~12255, render ~12288–12520) opening a large `st.dialog`, the same pattern as the dock's market-trend popup (`@st.dialog("📈 Market and sector trend", width="large")`, app.py:6409). Download and ▶ Analyze buttons inside the popup.

## Sections, in order (owner Q1)

1. Header strip and as-of line (built time, price close date, market open/closed).
2. **Decision banner** (the four states: Not an entry / Buy today / held add or sell call / No decision).
3. **Your position** card, held names only (owner Q2): shares, cost, P&L, held stop.
4. **Price chart**: ranges 1W / 1M / 3M / 6M / 1Y, default 3M; 1D shown greyed "later" (Q6). Switches: vs S&P 500, 50 / 200-day, stop + support / resistance, your trades (Q7). No buy zone shaded unless the decision is Buy today.
5. **The move in context**: AMD vs its sector fund vs S&P 500 (Fri / 1 week / 1 month), volume vs 50-day average; **how stretched** (above the 20 / 50-day, RSI, gap) with the amber "facts only" note until EntryCheckNoExtension ships (Q10).
6. **Checks behind the decision**: every check the decision runs, with reading and clears-when. Group-cap row shown once group cap C2 ships.
7. What would change the call (points to the next band up / down, and the score part that moves it).
8. What the score is made of (four parts, facts that lift / weigh on each).
9. Price levels (support / resistance, 52-week range, scenarios, the stop the app would use). Entry zone only on Buy today (Option B rule).
10. **If you buy: the exit plan**: the `STOP_RATCHET_LEVELS` ladder (constants.py:640), base target, earnings inside the hold, thesis drafted at the buy; **dollar loss at the stop** on Buy today only (held: at the held stop; otherwise "no size, no figure").
11. Against your book: sector weight, beta vs the book, leverage; most correlated holdings (waits for group cap C2).
12. News and sentiment; fundamentals and valuation with short interest and insider ownership; analyst view (mean rating, count, mean / high / low target; Ideas Inbox).
13. Your history with the name; **your record when you buy names the app held back** (`GATE_HELD_METRIC_LABEL`, self_track_record.py:436; below the floor it shows `gate_held_building_line`, self_track_record.py:444, with `BEHAVIORAL_MIN_SAMPLE_N` as app.py:57521 passes it).
14. **Next step**, from the decision: Not an entry → 📋 Add to Watchlist (`db.add_to_watchlist`, db.py:5708) with clears-when; Buy today → ▶ Analyze for the share count; held → the add / hold line; No decision → reload holdings.

## Owner answers 2026-12-20 (all as recommended)

| Q | Answer |
|---|---|
| Q1 sections and order | As above; decision and its checks stay at the top. |
| Q2 held name | Same report; add / sell decision in the banner; Your position card above the checks. |
| Q3 download format | HTML (prints to PDF). |
| Q4 AI summary | None in v1: one voice, loads with no AI model running. |
| Q5 📈 Analysis "📋 Analysis Summary" | Re-point at the same builder in a later chunk; fix its "Moderate Risk" label and hedging "Rationale" line then. |
| Q6 chart ranges | Ship 1W–1Y, default 3M; 1D a second step. |
| Q7 chart overlays | All four. |
| Q8 chart in the download | The interactive chart inside the HTML file (plotly writes it in; no new package). |
| Q9 "if you buy anyway" size | Left out (belongs to OverrideStarterSize). |
| Q10 EntryCheckNoExtension | Promoted L → M (register, 2026-12-20); placed with 1e or 1b; the report shows the facts plus the amber note until it ships. |
| Q11 Next step promise | The planner confirms the morning email's Watchlist part (cron lane `watchlist-entries`, cron_runner.py:184) names a watched name on the day it becomes an entry, before the box says so. |

## Data audit (lead, 2026-12-20, from the code)

**On hand, no new fetch:** the 6-month daily bundle (`load_all(ticker, period="6mo")`, app.py:5630) with Volume, `SMA_20` / `SMA_50` (technicals.py:27) and RSI; `fetch_financials_from_info` (data.py:313) gives `short_pct_float`, `held_pct_insiders` (data.py:354), `52_week_high` / `52_week_low` (data.py:340–341) and `recommendation` (the provider's mean rating, data.py:347; **no Buy / Hold / Sell counts**); analyst target, count, high, low as the 🏦 Analyst Coverage tab reads them (app.py ~33053–33056); news items in the bundle; the decision's holds / passed / unchecked; Home's caches (budget, leverage); the journal.

**Small new compute on that data:** the sector fund's 1-day move (app.py:5787 computes 1W / 1M / 3M / 6M only) via the `SECTOR_ETF` map `leading_sectors.py` uses; the ratchet ladder prices; the stretch facts; the "lifts / weighs on" sorting per score part (the largest new pure logic); the dollar loss at the stop (reuse 📈 Analysis's sizing).

**One new fetch in v1:** a 2-year history through the existing `data.fetch_price_history` (data.py:93) when the report opens, for 1Y and the 200-day line (no `SMA_200` exists anywhere; 6 months is ~126 sessions).

**Waits:** most correlated holdings for a name not held: reuse the group cap's C2 membership read rather than build it twice.

**Deferred (new data source):** 1D intraday (the app fetches no intraday bars); earnings-day reaction history (no per-ticker history; the `EARNINGS_MOVE_*` constants belong to an unbuilt shadow layer, `EARNINGS_MOVE_BASELINE_K` is used only in constants.py).

**Download:** `kaleido` is not in the requirements (plotly 5.24.1), so a still chart image would add a package; the HTML file embeds the interactive chart instead (Q8).

## Proposed chunks (planner to confirm)

1. **C1** pure report builder (new `stock_analyzer/` module: decision + sections as data, every "couldn't load" state) + tests. Shows the buy decision, so expect a `_GATE_FILES` member and an Opus review.
2. **C2** the popup and the button on the Research box; HTML download.
3. **C3** the chart: the 2-year fetch, ranges, overlays, the interactive chart in the download.
4. **C4** docs: requirements F-ID, User Guide, user manual, architecture, shipped log, live-check legs.
5. **Later:** re-point 📈 Analysis "📋 Analysis Summary" (Q5); 1D intraday; earnings reactions.

## For the planner

- Q11 (Watchlist email names the entry day) before the Next step wording is fixed.
- How the builder gets the decision's inputs on the Research box (the box already builds them: `_buy_book_inputs`, `buy_decision.ticker_inputs`, `_buy_check_run_ctx`, app.py ~12296–12303); whether the report reuses the box's computed decision rather than re-running it.
- Time-context matrix (CLAUDE.md): weekend / holiday visit ("on Fri", not "today"), after hours, DST; one freshness per number (Home's caches vs the report's own fetch).
- Never beside group cap C2 / C5 or 1e in the same files without sequencing.

## Planner pass 2026-12-20 (MODEL: claude-opus-5-5; verdict PROCEED WITH CHANGES; read-only at d810bb2f)

Lead spot-checked three findings against the code before relaying: the 2026-08-06 rejection of alpha at the decision moment (app.py:2431-2447 `_prior_trades_pointer` docstring; memory `project_self_track_record` "Decision-moment mirror — REJECTED 2026-08-06"); the fetched fundamentals fields (data.py:322-362: no gross / operating margin, PEG, EV/Sales or net debt); the Watchlist ENTER_NOW rule (watchlist_advisor.py:719: score ≥ `COMPOSITE_BUY`, in or near zone, R:R ≥ `RR_ENTRY_MIN`).

### Mockup items that would show something false if built as drawn
1. **Budget and leverage ✓ under the trend hold are a fabricated pass.** A passing entry check returns None (entry_eligibility.py:230-385), so ✓ needs evidence the check ran. Budget row ✓ only when the view's `by == "buy"`; otherwise "— not reached (an earlier check holds the name)" with Home's figure as a dated fact. When entry checks never ran (held, Hold / Sell, withheld, holdings unknown, unpriced, crash) every row reads "not run: <why>".
2. **Exit ladder wording.** The ratchet keys off the highest completed close (held_stop.py:14-45) and the ATR / trailing stop can sit above the floor. Label rows as floors: "When a close reaches +X% · the stop can't go below cost +Y%", plus one line: the held stop is the highest of the entry stop, the trailing stop and this floor, and only moves up. Work rows through `portfolio.protective_stop` / `stop_ladder`.
3. **"Lifts / weighs on" facts must be the engine's own signal lines.** The mockup's facts (200-day, 3-month return, gross margin, net cash, PEG, EV/Sales, insider selling) are not pillar inputs (technicals.py:68-170 uses SMA20/50, RSI, MACD, Bollinger, Volume). The scoring functions return text, not points per signal.
4. **"A close below the 50-day would cost about 6 points"**: no function computes a counterfactual score; drop it.
5. Override-record card conflicts with the 2026-08-06 owner-confirmed rejection (P1); its "not a verdict" line is a disclaimer and goes in any case.
6. Fundamentals columns not fetched (P6). Correlated-holdings sub-threshold rows and "last 60 sessions" need a second correlation calculation (P7).
7. Next-step Watchlist wording promised more than the email does (below).

### Q11 settled: the Watchlist email
The email names a name only when `build_watchlist_recommendation` returns ENTER_NOW (score ≥ `COMPOSITE_BUY`; price in the entry zone or within `WATCHLIST_NEAR_ZONE_PCT` above; R:R ≥ `RR_ENTRY_MIN`; then `entry_check` and the portfolio-fit hard gates), only on the first Ready morning (compared with the prior trading day's `enter_now` set, headless_alert_engine.py:2052-2073), once a morning (scan lane; intraday checks Go picks only, cron_runner.py:3788-3806). Exceptions: a Go scan pick is named as a pick; "Not buying today" names, held, sold-today and protective-call names are left out; a failed exit-signals or prior-day read suppresses the Watchlist part (amber box or lane-failure notice). True wording (values formatted from constants):
> **📋 Add {T} to your Watchlist** — The morning scan checks your Watchlist every trading day. The morning email names {T} on the first morning it reads Ready to Enter: a Buy score, the same market, news, earnings and portfolio-fit checks as above, the price inside or within {WATCHLIST_NEAR_ZONE_PCT:g}% of its entry zone, and reward : risk of at least {RR_ENTRY_MIN:g}:1. If the scan also picks {T}, it is named as a pick instead. If a Watchlist check can't be read that morning, the email or a failure notice says so. Today's hold clears when: {clears_when}.

Already on the Watchlist: "{T} is on your 📋 Watchlist" + the same sentence, asserted only on a known-good watchlist read. Coordination defect: Research "Buy today" has no zone leg (and no R:R leg until 1e) while Watchlist ENTER_NOW does (P8).

### Design
- **Decision reuse:** pass the box's `_qr_dec`, `_qr_view`, `_qr_res`, `_qr_rcx`, `_qr_bk` fit facts and 1e's `size` into the dialog as arguments; never re-run `decide`. Tests: banner == view field by field for every `research_view` state; AST: `research_report.py` never calls decide / research_view / _budget_gate / entry_check / analysis_fit_hold.apply; app.py counts `decide(` ×2, `research_view(` ×1, Research `_budget_downstream_plan(` ×1; both ends of the dialog wiring pinned.
- **C1-a:** `buy_decision._view` gains a `by` key (crash, act_sell, withheld, holdings_unknown, unpriced, reduce, trend, stop_breached, add_call, budget, not_a_buy, buy, entry_hold, no_decision); existing keys and text unchanged (pinned). Next step = total mapping over `by`, unknown fails closed.
- **New `stock_analyzer/research_report.py`** (`_GATE_FILES`): pure, never raises, each section `{state: ok | unavailable | not_applicable, why, ...}` built in its own try. Computes check rows (registry from each `DEFAULT_CHECKS` member to a row, test every member has one; reuse `analysis_gate_tiles`; add an earnings row), next step, dollar loss (Buy today: final `size["shares"]` × (entry − stop), % "of your book"; held: shares × (Home price − held stop), none on a breached or missing stop), ladder, stretch facts (bundle's last bar, dated; no adjectives; amber EntryCheckNoExtension note pinned by a test naming the row), move-in-context (1 / 5 / 21 completed sessions ending on one `as_of`; a missing close reads "not read", never shifted; volume vs the 50 sessions before `as_of`), entry zone only when `show_entry_zone(...) and by == "buy"`, freshness labels (`market_trend.as_of_session`; Home caches with their build time; stale line via `coord_freshness.not_fresh_keys` + `decide_stale_banner`).
- **New `stock_analyzer/verdict_distance.py`** (`_GATE_FILES`): app.py:31132-31222 moved verbatim, 📈 Analysis re-pointed (R1).
- **No new session keys**; add a `SURFACE_KEYS` entry ("rp") and the §4.0.2 consumer row.
- **Dollar loss needs 1e C2:** `_an_sizing` is a closure in the Analysis page (app.py:30606); 1e C2 moves the ask to `stock_analyzer/buy_size.py` and passes `size=` to `research_view`; the report reads that `size`.
- **Fetch:** `_cached_ticker_history_px` (app.py:5214) caches None for 30 minutes; add a raise / None pair (`_report_history_ok` ttl 1800, `_report_history` ttl 300) for the ticker 2y, the sector fund 2y and the S&P 500 (`^GSPC`, or SPY labelled as the fund, never mixed). 2y None → 1W–6M from the bundle with a line. 200-day = rolling mean in the pure module; fewer than 200 sessions → omitted with the count. Sector fund 1-day from the fund's closes ending at `as_of` (don't touch `_sector_returns_ok`); `portfolio.SECTOR_ETF`; Other → "no sector fund for Other"; unclassified → "sector not classified".
- **Freshness:** beta from the decision's `beta_fit` (what G-06 read), not `_port_risk["beta"]` (the box's bullet uses the latter; sibling). Weekend / holiday → Friday (Thanksgiving: Wednesday per `as_of_session`), "on Fri Dec 18", never "today"; weekday 11 AM → tables on the prior close, stretch facts "today so far"; after 4 PM tables stay on the prior session until midnight (P5); trades dated in ET, a non-session date snaps to the session on or before it.
- **Renderer:** `stock_analyzer/research_report_html.py` (dict → HTML, escaped at render with `safe_html` / `safe_link`), shown with `st.html` (precedent app.py:6267) and used for the download. `st.html` is outside the UNSAFE_HTML_DYNAMIC gate, so renderer tests carry XSS. **Chart:** `stock_analyzer/report_chart.py` (plotly only), `st.plotly_chart` in the popup, `fig.to_html(full_html=False, include_plotlyjs=True)` in the download (~4 MB, offline); range and overlay switches as plotly `updatemenus` with precomputed x / y ranges (a fallback to legend toggles is a visual change the owner sees). Dialog title fixed "📄 Full report", ticker in the header. `st.download_button(..., on_click="ignore")`. 🙈 Hide values masks owner-money figures in the popup; the download keeps real figures (precedent app.py:33916-33920).
- **Correlated holdings:** reuse `group_cap.decide(read, ticker, held=False, candidate=...)` (group_cap.py:418) `linked` / `group` / `lo` / `hi` / `room` / `unmeasured`; ask group cap C2 to carry that dict on the `decide` output (e.g. `out["group"]`), else report C1 adds the pass-through (reviewed).

### Chunks (revised) and order
Order (updated 2026-12-20, register order change (d)): group cap C2 → C3 → C4 → 1e C1 → 1e C2 → 1b → entry-timing batch (EntryRuleZoneSplit + EntryCheckNoExtension) → report R1 → C1 → C2 (+C3 same push) → C4 (R0 and C1b done). Never in parallel with group cap C2 / C5 or 1e (shared app.py, buy_decision.py, analysis_fit_hold.py, tests/test_buy_decision.py).
- **R0** lead docs: this plan + register row for the zone rule (if P8 agreed).
- **R1** `refactor(analysis)`: verdict_distance.py, byte-identical, baseline re-key; Opus.
- **C1** `feat(research)`: research_report.py, C1-a `by`, SURFACE_KEYS, group pass-through if needed; not wired; Opus.
- **C1b** (if P3 = b) `refactor(scoring)`: per-signal breakdown per pillar, `*_score` sums it, identity test over a fixture corpus + the grow_today golden; no weights-version bump; Opus.
- **C2** `feat(research)`: renderer, chart, app.py button + dialog + fetch wrappers + download + ▶ Analyze (`_pending_page`) + 📋 Add to Watchlist (reuse the app.py:33993 handler incl. the session `watchlist` update; disabled for the read-only viewer); chart may be C3 but same push; Opus (new decision surface + DB write).
- **C4** docs (lead): F-ID, User Guide, user manual, architecture, shipped log, live checks, CLAUDE.md queue, Status.
- **Later:** 📋 Analysis Summary re-point (+ ExportBriefHeldAddZone, "Moderate Risk", the Rationale hedge with 1b's HoldRationaleHedge); 1D intraday; earnings reactions.

Antipattern notes: no constant comparisons in dialog code; no `.get(...) or []`; `st.html` not f-string `unsafe_allow_html`; builder takes `now_et` / `today`; add a report phrase test (DISCLAIMER_TEXT misses "not a verdict" / "facts only"); reword the chart sub-header to "No buy zone is shaded unless the decision is Buy today".

### C1b DONE 2026-12-20 (`5c713669`, Opus SHIP 0 blocking) — display rules for C1 from its review
`technical_breakdown` / `business_quality_breakdown` / `valuation_breakdown` return `{leg, text, points, max, scored, objective}` per line; the `*_score` functions sum them, byte-identical to before. When C1 renders "engine text · N of M points":
- **Display-only lines** (`scored` False: valuation's `pt_not_scored` "PT Upside" reason, BQ's "⚠ Data Quality" note) are never shown as points and never counted.
- **A pillar that is not available shows no points.** With `val_available` False the breakdown still carries scored PT Upside / Analyst Consensus lines while `valuation_score` reports the neutral 50.0; the same for technical legs when `t_available` is False. Showing points beside a withheld pillar would be a second voice. Check pillar availability, not just `scored`.
- **Exactly half** (RSI Neutral 10 of 20, Bollinger Mid band 10 of 20) sits in neither column (the P3 rule: lifts = more than half, weighs = less than half); say so once under the table.
- **Legs that never reach their max** (RSI and Bollinger top out at 18 of 20; Volume's lowest award is 5): "18 of 20" is the true share of the denominator; word it without implying lost points.

### Siblings (fix the class)
📋 Analysis Summary export (later chunk; ExportBriefHeldAddZone); "What would change this signal?" (moved in R1); "How your stop is set" (both read `stop_ladder` / `protective_stop`); Trade Plan gate tiles (no Earnings row; the report adds one); Trade Plan entry zone uses `show_entry_zone` without the budget outcome (check, not fixed here); Research box beta from `_port_risk["beta"]` vs G-06 `beta_fit`; 🏦 Analyst Coverage target read (app.py ~33053, share a pure reader); F-237 Prior Trades and `_prior_trades_pointer` (one history source); the Watchlist rule the Next step describes (pinned by test); My Edge disclaimer lines app.py:57463 / 57504 / 57524 (AwarenessOnlyText sweep 1c); SentimentFake50 (R1 keeps Analysis's `numeric_or(…, 50)` byte-identical; note it on that row).

### Tests the build must include (planner list)
Banner == view for every state; AST pins above; never a ✓ for a check that didn't run (every not-run type; budget not passed unless `by == "buy"`; crash dict "couldn't run" on every row; registry test); no entry zone unless Buy today (budget-gated case draws none); dollar figure only on Buy today with a size or held (capped shares; breached / missing stop → none; "of your book"); ladder rows == `STOP_RATCHET_LEVELS` count and order, floor wording; move table on `as_of` for Monday, Saturday, Thanksgiving Friday, DST Sunday, 11 AM and 5 PM; trades logged a day late (buy and sell), early-morning ET vs UTC date, weekend-dated import; next step total over `by` with unknown failing closed, Watchlist sentence formatted from constants, behavioural pin of `build_watchlist_recommendation` (in zone → ENTER_NOW; just past near-zone → not; R:R 1.99 → not); verdict distance identity + boundaries at `COMPOSITE_BUY` / `COMPOSITE_STRONG_BUY`; C1b score identity and the exact-half split reading neither side; phrase test ("consider", "your judgment", "your call", "awareness only", "informational", "not a verdict", "facts only" except the pinned amber note, "may want"); renderer escaping (`<script>` headline, `javascript:` URL, `&<>"'`, `$` / `**`); fetch failures (empty 2y, fewer than 200 sessions, Other / unclassified sector); Watchlist add (session list updated, read-only viewer blocked, failed write shows the error). Tests may read only suite inputs (memory `feedback_tests_read_suite_inputs_only`).

### Owner questions P1–P8 (planner recommendation)
- **P1 override-record card:** leave it out of the report (stays on 🎯 My Edge); conflicts with the 2026-08-06 rejection and biases the "Bought while held" population OverrideStarterSize waits on.
- **P2 what would change the call:** the binding hold's clears-when plus only the `COMPOSITE_BUY` boundary (buffer above it on a Buy, gap to it on a Hold); drop "To reach Strong Buy" and the invented "about 6 points".
- **P3 lifts / weighs split:** (b) per-signal breakdown as its own reviewed commit C1b, split at half of each signal's points, shown as the engine's text + "N of M points"; fall back to (a) the engine's lines unsorted if any score drifts.
- **P4 states the mockup doesn't cover:** not-held Hold → Watchlist step; not-held Sell / Strong Sell → "No step: the app doesn't buy on a {label}", no button; withheld and crash → "reload later"; budget-gated Buy → Watchlist step; verify the real fix for holdings-unknown (💰 Account or a 🏠 Home rebuild) before wording it.
- **P5 basis for tables and chart:** completed sessions through the trend hold's as-of session (after 4 PM still the prior session); live price only in the header with its time.
- **P6 fundamentals columns:** the fetched fields only: revenue and earnings growth, profit margin, ROE, debt / equity, current ratio, trailing and forward P/E, FCF yield, short interest, insider %.
- **P7 correlated-holdings rows:** only the holdings the cap linked (≥ `CORR_HIGH_PAIRS_THRESHOLD` over `GROUP_LINK_LOOKBACK_SESSIONS`) with their group weight, or "no holding moves with {T} at or above 0.65"; no second correlation calculation.
- **P8 Research vs Watchlist entry rule (zone leg):** log a register row (buy kind, owner places it); the Next-step text states the difference until fixed.

## Refresh 2026-12-27 (wins over everything above where they differ)

Re-checked against HEAD `c753d8a9` before the build. In order:
- An Opus planner refresh: PROCEED WITH CHANGES; about 25 anchors were stale. Its report is below, verbatim.
- R1 shipped as `05524cc8`. The verdict-distance math moved into `stock_analyzer/verdict_distance.py`, byte-identical (Opus reviewer SHIP, 0 blocking). `_GATE_FILES` is now 254.
- A separate adversarial Opus pass on the owner questions.
- The owner's final answers, which come next. In the planner's report, read section (d) only as superseded by them, and its section (b) R1 spec as DONE.

### Owner answers N1–N6, FINAL (2026-12-27, after a separate adversarial Opus pass)

The first answers to N1, N2, N5 and N6 (all "as recommended" in the planner's section (d) below) were given before the adversarial pass. The pass (claude-opus-5-5, read-only at `c753d8a9` with the in-tree R1 / C4c-1 changes) KEPT N2 and CHANGED N1, N3, N4, N5 and N6. The owner was asked N1, N4, N5 and N6 again with "checked: CHANGED" and chose the changed recommendation on all four. N3 is wording only and is the lead's default. The lead checked the pass's key code facts at HEAD: `daily_briefing._add_entry_ok` (:856-866) keys on "Strong Buy"; mockup line 276 shows a share count; `group_cap_surfaces._also_held_card` (:259) exists; `page_sizing.session_hold` says "The next session decides it." These answers win over section (d) and over the mockup where they differ.

- **N1, 📈 Analysis "What would change this signal?" (CHANGED: split by held).**
  - Not held: P2 (the Buy line only; drop the next-tier-up line and "most impactful"). Don't repeat the "Clears when". `analysis_hold_banner` already prints it (entry_eligibility.py:1361-1363), so repeating it is the AnalysisDecisionRepeat class.
  - Held: two lines, each worded as the app's conditional call. Add: "Grow Today adds at Strong Buy (75) with the stop ≥ `ADD_WINNER_MIN_GAP_PCT` below; N pts short." Sell: "Act Today's sell-signal trim starts below 44; N pts above." Show the `COMPOSITE_SELL` line only when the name is inside its earnings window (F-370).
  - Distances come from 🏠 Home's row `Score`, the number those rules read (register row ResearchAnalysisScoreSplit), with Home's build time. If it can't be read, show no distance.
  - Build: a new `verdict_distance.held_boundaries`. Pin by test that `_add_entry_ok` still keys on "Strong Buy" and the sell-signal trim on `COMPOSITE_HOLD`.
  - Withheld or a fund: no expander, as today.
  - The report's section 7 takes the same held branch. Drop mockup line 227 ("same call on a Buy and a Strong Buy"): it is false for a held name.
  - Register rows: AnalysisChangeSignalLines (M); AddBoxStrongBuyWording (L, sizing_path.py:419-421).
- **N2, report header (KEPT).**
  - The composite is a plain number in one neutral colour, with no verdict chip (the 12-26 `ac599f4a` rule).
  - A withheld verdict shows no number (as quick_research.py:177).
  - A fund shows `etf_total` (quick_research.py:145), never `r["total"]`.
  - Register row ResearchHeaderVerdictChip covers the 🔍 Research box chip and 📈 Analysis's verdict strip. F-359 accepted the strip on 12-21, before the precedent, so the owner rules on it.
- **N3, fund Next step (CHANGED, wording).**
  - Start with "No Watchlist step: the 📋 Watchlist doesn't decide funds yet."
  - Then branch on a three-state `reference_data.resolve_universe_or_none("etf_registry")` read:
    - On the list: "{T} is on Grow Today's fund list; Grow Today checks it each up-day morning."
    - Not on the list: "Nothing re-checks {T} on its own; Research a Stock decides it again when you open it."
    - Unread: the Watchlist clause only.
  - Register row EtfBuyBarSplit: Research / Analysis can say Buy for a fund at 65–74, while Grow Today picks a fund only at ≥ `COMPOSITE_STRONG_BUY` and only on an up day (etf_candidates.py:181-185).
- **N4, off-hours Next step (CHANGED: offer the Watchlist add).**
  - Held: the session line only.
  - Not held but already a scanned candidate: the session line only.
  - Not held and on the 📋 Watchlist (only on a good Watchlist read): "{T} is on your 📋 Watchlist; the {next session} 9:45 scan checks it."
  - Not held otherwise: the session line plus 📋 Add to Watchlist, with the Q11 sentence "before the 9:45 scan on {next session}".
  - Unknown clock: reload.
  - Under C4 OQ1 = C, a name added in the session after 9:45 that then reads Ready gets no size anywhere that day. Without the add, Analysis would have sized it. So the in-session Watchlist step's Q11 wording must say so.
  - Register row SessionHoldNextSessionOverclaim (lane B): the shared line "The next session decides it." is false for a name nothing re-checks.
- **N5, correlated holdings behind an earlier hold (CHANGED: the cap's would-be call, display only). REVERSED 2026-12-28 (owner U1 = A, GroupCapUnnamedBehindHold): the group cap's call is now a listed "Also:" hold behind the binding one, and the report's group row relays it; the bullets below are the superseded 12-27 design.**
  - Applies to a not-held Buy that an earlier check holds. Show the group cap's own decision, from ONE shared helper beside `group_cap_surfaces._also_held_card` (C4b, F-356) so the wording matches 🏠 Home:
    - Held: "Also held when the {trend / hold} lifts: {clause}".
    - Clear: the linked holdings and the group weight (P7).
    - Failed: "the group check didn't complete".
  - Never a ✓, never in `holds`, no change to `offer_size`, no gate-ledger write (test-pinned like C4b's test 12).
  - Computed in the report's app wiring and passed to the builder. The builder never calls the decision, and the shared Scanner / Catalyst compose pays no per-row cost.
  - A held name relays Grow Today's `group_held_adds`. A Hold / Sell, unknown holdings or an unpriced name reads "not run: <why>".
  - Register row GroupCapUnnamedBehindHold: the decision-level "Also: group cap" clause in the hold banner, before tripwire (i).
- **N6, size (CHANGED: no size at all).**
  - The approved mockup's line 276 shows "12 shares × $14.20 = $170"; lines 135 and 349 say the opposite. Any dollar figure gives the size away ($ ÷ (price − stop)), and it freezes in the download.
  - A not-held Buy today shows no share count and no size-based dollar figure. It shows only "the stop the app would use: $X, Y% below the price". Next step: "▶ Analyze {T} for the share count and the dollar loss at the stop."
  - A held name keeps shares × (Home price − held stop), both from the same port_df row; nothing on a breached or missing stop.
  - Fix mockup line 276.

### Planner refresh report (verbatim; MODEL claude-opus-5-5; read-only at `c753d8a9`)

MODEL: Opus 5.5 (claude-opus-5-5)

DESIGN VERDICT: **PROCEED WITH CHANGES.** The 2026-12-20 shape still holds: one decision relayed from the Research box, the evidence under it, no new decision of its own. But about 25 of the spec's anchors and assumptions are now false at HEAD c753d8a9.
- **R1 can be built now.** It has no dependency on C4, and its app.py hunk doesn't overlap any C4c site.
- **C1 can be built in parallel with lane B's C4c.** That holds only if C1-a stays inside buy_decision.py and never touches buy_size.py.
- **C2 must wait for C4c.** C4c rewrites `_relay_buy_view` and the Research call.

How I read the code: read-only. Lane B's C4c-1 is being built in the working tree right now. buy_size.py, page_sizing.py, watchlist_card.py, watchlist_mirror.py, budget_view.py, budget_room.py and sizing_path.py all differ from HEAD, so I read those files at HEAD only (`git show HEAD:`). app.py, buy_decision.py, buy_call_relay.py, entry_eligibility.py and analysis_fit_hold.py are unchanged from HEAD.

---

#### (a) Spec statements that are now stale, with the HEAD fact

**Decision reuse and pins (your item 1)**
1. **The box's variable names.** The spec says "pass the box's `_qr_dec`, `_qr_view`, `_qr_res`, `_qr_rcx`, `_qr_bk`". `_qr_dec`, `_qr_rcx` and `_qr_bk` no longer exist. Since 1b C3b, the box calls `_qr_rl = _relay_buy_view(_qr_t, _qr_raw, ...)` (app.py:13641). That returns `compose`'s dict `{decision, inputs, size, vi, view}` plus `book` and `run` (app.py:7734; buy_call_relay.py:110).
   - The box also holds `_qr_view` (13644), `_qr_raw` (13637, `load_all` default 6mo), `_qr_sctx` (13653), `_qr_ctx` (13667-13677) and `_qr_res` (13686, quick-research facts plus `view`).
   - **The dialog receives:** `_qr_rl`, `_qr_raw`, `_qr_res`, `_qr_ctx`, `_qr_sctx`.
   - Equivalents for the old names: decision = `_qr_rl["decision"]`, run = `_qr_rl["run"]`, book = `_qr_rl["book"]`, size = `_qr_rl["size"]`, view inputs = `_qr_rl["vi"]` (`held_row`, `stop_breached`, `sells`, `refresh`, ...).
2. **AST count pins.** The spec says "app.py `decide(` ×2, `research_view(` ×1, Research `_budget_downstream_plan(` ×1". At HEAD:
   - app.py `buy_decision.decide(` ×1 (📈 Analysis, 31585; already pinned at test_news_check_disclosure.py:225).
   - app.py `buy_decision.research_view(` ×1 (31637).
   - buy_call_relay.py: `decide(` ×1 (:94) and `research_view(` ×1 (:102), pinned at test_buy_decision.py:1376-1378.
   - app.py `_relay_buy_view(` ×3 (def 7658, `_relay_buy_views` 7789, Research 13641).
   - app.py `_budget_downstream_plan(` ×4: the def at 3986, then the relay's `_rb_size_for` at 7709 (Research, Scanner, Catalyst), Analysis at 31614 and Watchlist at 35892. None of these sits in the Research block.
3. **`research_view(now_et)` and C4c.** The `now_et` kwarg exists (buy_decision.py:515-518, C4b) but nothing passes it: `compose` at :102-109 doesn't, and Analysis at 31637 doesn't.
   - C4c (c:/tmp/c4_handoff/c4c_planner.md §Q3) wires `now_et` at buy_call_relay.py:102 and Analysis 31637.
   - It turns `_budget_downstream_plan` into a thin wrapper over `page_sizing.plan(mode=...)`, keeping its call sites.
   - It adds `_rb_now` and `wl_ready` to `_relay_buy_view`, and gives Research its own `_watchlist_ready_source()` at 13641.
   - So C2's pins should be relative ("the dialog body contains none of these needles; global counts are unchanged by C2"), not absolute numbers that C4c may change.

**The `by` key and view states (item 2)**
4. **C1-a `by` does not exist.** `_view` (buy_decision.py:450-452) returns 6 keys, pinned at test_buy_decision.py:640 (`_keys`) and test_buy_size.py:426.
   - View states added since the spec:
     - A6 C7 held "No decision" via `withheld_line` (:604-606).
     - The C4b session view inside `_budget_gate` (:476-482: "Before the open" / "Market closed" / "No decision").
     - 1e C2 `buy_size.research_gate` views (F-255 cause, plan unknown, C5c `rooms_frame` / `room_unread`).
     - C4a/C4b plan-row views in `buy_size._page_row_view` (SESSION_HELD, NOT_IN_DAY_LIST, HOME_WITHDRAWN, HOME_NO_SIZE, NO_DECISION).
     - A crashed entry check renders "Not an entry today — the entry check couldn't run" (entry_eligibility.py:1318-1327).
   - Price dispute (F-385), stretch (G-40), the group cap and the trend hold all arrive as `analysis_hold_banner` holds (`entry_hold`), or as "Not checked" notes under "Buy today".
   - The full mapping is in (c).

**Check rows (item 3)**
5. **`DEFAULT_CHECKS` has 9 members**, in this order: stale, tone, macro, news, earnings, journal, trend, stretch, price_dispute (entry_eligibility.py:431-432). `_ABSTENTION_CHECKS` is at :442.
   - **Spec anchor:** checks are at :239-427 (the spec said 230-385).
   - **`analysis_gate_tiles` (:1221) has no row for** earnings, price dispute, fit, R:R or group, and no Journal ✓.
   - **These return None for both "not wired" and "passed":** `check_trend`, `check_stretch` (as_of None), `check_price_dispute` (price_check None or lane) and `check_journal`. A clean entry R:R leaves no note, only `rr_in_lane`. A clean fit check leaves nothing.
   - **The decision does not carry the price-check state.** `_relay_buy_view` builds `_rb_pc` (7689) but doesn't return it.
   - Evidence rules per row are in (c).

**The Watchlist sentence (item 4)**
6. **The zone clause is false.** "the price inside or within {WATCHLIST_NEAR_ZONE_PCT:g}% of its entry zone" is vacuous because the zone is built around today's price. EntryRuleZoneSplit was FIXED in `146d9ea5` (register :731). A parity test pins Watchlist ENTER_NOW iff `decide()` offers a size, for equities outside the lane (tests/test_entry_timing_c2.py). The ENTER_NOW rule is now at watchlist_advisor.py:685 (was :719).
7. **P8's interim line can go.** The plan says "Research 'Buy today' has no zone leg ... the Next-step text states the difference": there is no difference left to state.
8. **Two more Watchlist facts the sentence must respect:**
   - Since F-388, Home's From your Watchlist block sizes the names the scan read Ready, from the day budget.
   - "Still Ready" names never send an email on their own (morning_email.py:22).
   - The D-B diff reads the prior trading day's `enter_now` set, which includes captures from the Watchlist page (headless_alert_engine.py:2433-2460).
   - So the email is not a reliable "names it every Ready morning" promise; the sentence is re-derived in (c).
9. **ETFs never reach Ready on the Watchlist.** watchlist_advisor.py:473-481 has no ETF branch; this is register row WatchlistEtfNoCall (:197, open). The Watchlist step is false for a fund.

**Correlated holdings, size and dollar loss (items 5-6)**
10. **`decide` does not carry the group dict.** `apply_group` (analysis_fit_hold.py:252-296) runs only when a size is still on offer.
    - On CLEAR it adds only `group_room` (a `room_stamp`: set / as_of / worst; :279).
    - On a hold it adds a hold `{check: group | group_unmeasured | group_unread | fit_check_failed, reason, clears_when, gate_value=lo}`.
    - `linked_to`, `group`, `lo`, `hi`, `room` and `unmeasured` (group_cap.py:370-381) are dropped. `group_cap.decide` is at :424 (was :418).
11. **Dollar loss field.** The spec reads "final `size["shares"]`", which does not exist. `size` = `{"ask": ask_for output, "plan": plan dict or None, "portfolio_value", "net_capital"}` (app.py:7713-7715; buy_size.py:164-176).
    - The final count is `size["plan"]["results"][T]["ps"]["shares"]`.
    - A mirrored Grow Today ps can lack `actual_risk` (budget_view.py:781), so compute shares × (`size["ask"]["ask"]["price"]` − bundle `stop`), not `actual_risk`.

**R1 (item 7)**
12. **Block lines.** The "What would change this signal?" block is at app.py:32279-32369 (was 31132-31222).

**Everything else (item 8)**
13. **Line numbers that moved:**

    | What | Spec said | HEAD |
    |---|---|---|
    | `decide` | buy_decision.py:81 | buy_decision.py:167 |
    | `research_view` | :359 | :515 |
    | Research box | ~12255 / ~12288-12520 | 13591-13828 (Analyze button 13817) |
    | Trend dialog precedent | app.py:6409 | app.py:7019 |
    | `st.html` precedent | app.py:6267 | app.py:6870 / 6872 |
    | `load_all` | app.py:5630 | def at app.py:6156 |
    | Sector returns | app.py:5787 | `_sector_returns_ok` 6318, periods 6335 |
    | `_cached_ticker_history_px` | app.py:5214 | app.py:5702 (still caches None for 30 min) |
    | `_an_sizing` | 30606 | 31715 |
    | Analysis Summary | ~33861-33930 | 35013 ("Moderate Risk" still at 35018) |
    | Hide values precedent | 33916-33920 | 35075-35079 |
    | Watchlist add handler | 33993 | sidebar 35121-35150 |
    | `db.add_to_watchlist` | db.py:5708 | db.py:5821 |
    | Analyst reads | ~33053 | 34204-34208 |
    | `_prior_trades_pointer` | 2431 | 2486 |
    | `STOP_RATCHET_LEVELS` | constants.py:640 | constants.py:665 |
    | `watchlist-entries` lane | cron_runner.py:184 | cron_runner.py:192 |
    | `SMA_20` | technicals.py:27 | technicals.py:26 |
    | `GATE_HELD_METRIC_LABEL` | self_track_record.py:436 | :437 (moot under P1) |

14. **Q10's amber note goes.** EntryCheckNoExtension was FIXED in `c8eb5a79` (F-374 / G-40; register :730). Drop the "facts only" note. The stretch section states G-40's own reading, and the phrase test then bans "facts only" with no exemption.
15. **"Group-cap row once group cap C2 ships" and "correlated holdings waits for C2":** the group cap is live (F-356, rooms F-381). What's missing is the pass-through in item 10.
16. **Already shipped:** 1e C2 (`buy_size.ask_for` / `research_gate`) and the entry-timing batch (B3, 2026-12-23).
17. **The parallel-work rule is stale.** "Never in parallel with group cap C2/C5 or 1e" no longer applies; the live constraint is lane B's C4c-1 / C4c-0 / C4c / C4d file claims.
18. **Beta source.** "Beta from the decision's `beta_fit`" is wrong: the decision doesn't carry it. Read `_qr_rl["book"]["beta_fit"]["portfolio_beta"]` (app.py:6494-6500, gated on the risk cache being FRESH). The ticker beta is `redeploy_buy_check.bundle_beta(bundle)`, what G-06 reads. The box's own bullet still uses `_port_risk["beta"]` (13674); that sibling is still open.
19. **Siblings that changed:**
    - HoldRationaleHedge is CLOSED (1b C1a `30bc704c`, register :838). The Analysis Summary now carries a "**Decision**:" line (35066-35067).
    - ExportBriefHeldAddZone is still open (35050-35052 prints "Buy N @ zone" whenever `ps` exists).
    - The My Edge "not a verdict" lines are now at 57828 / 57869 / 57944 / 57947.
    - SentimentFake50 is still open (register :275).
20. **`by == "buy"` and `size`.** "Budget row ✓ only when `by == "buy"`" stays true. For a name not held, the gating view is now `research_gate`'s (size), not the budget cache.
21. **`SURFACE_KEYS` collides with lane B.** The `"rp"` entry is still needed (an unknown suffix falls back to the full registry: coord_freshness.py:593-595, 711-720). But coord_freshness.py is in C4c-0's and C4d's file lists, so it moves to C2.
22. **The mockup's verdict chip is now the defect class.** Mockup rev 2 draws "🟢 Buy 68/100" beside the "Not an entry today" badge (mockup lines 104-105, 122-123). Since 2026-12-26 (ScannerDrilldownVerdictLabel `ac599f4a`, sibling GrowHeldCardVerdictLabel) that pattern counts as a second voice. The Research box header does the same at app.py:13759-13761 and is not registered (new question N2).
23. **A mockup line overclaims.** Line 227, "the app makes the same call on a Buy and a Strong Buy", is true for the entry decision (`_ANALYSIS_BUY_LABELS`, entry_eligibility.py:1074). It is false elsewhere: the ETF Grow pick floor (etf_candidates.py:184) and the earnings HOLD_OR_ADD rule (earnings_advisor.py:464). Drop the sentence.
24. **The "built at" stamp.** `book["built_at"]` is the memo's "%H:%M" only (`_home_synth_cache["built_at"]`). C4c-0 adds an aware `built_at_iso`, which the report's as-of line should use once it exists.
25. **The sidebar Watchlist add has an order defect.** It appends to `st.session_state.watchlist` before `db.add_to_watchlist` succeeds (app.py:35147-35148), so a failed write leaves a false "on your Watchlist". C2's button must not copy it; log it as an L row.

---

#### (b) R1 build spec (implementer-ready)

**Commit:** `refactor(analysis): move the verdict-distance math into a pure module`. Build = implementer; Opus review required because it adds a `_GATE_FILES` member.

**Answer on the golden rule (item 7).** Yes, "What would change this signal?" is a golden-rule problem today, but a pre-existing one:
- "To reach Strong Buy" states a tier change without saying which call it changes. The Analysis entry decision treats Buy and Strong Buy the same.
- On a Hold name that isn't held, "To reach Buy: +N pts" implies a buy is N points away, while the binding hold decides. Today that is the S&P 500 trend hold for every new buy.
- "Most impactful if it deteriorates" names the highest-weight pillar, a fact about the weights rather than about this name.

**R1 stays byte-identical** (refactor discipline: the identity test is the safety net). The fix comes after as a separate change (N1).

**Files**
- New `stock_analyzer/verdict_distance.py`.
- `app.py`: replace lines 32286-32333 only; add one module import next to the existing `from stock_analyzer import ... as _...` lines (around 82-101), NOT inside the constants import block.
- New `tests/test_verdict_distance.py`.
- `.claude/hooks/pre_tool_checks.py`: add `"stock_analyzer/verdict_distance.py"` to `_GATE_FILES` (253 at HEAD; read the live count at commit time).
- `docs/review-policy.md`: count line plus the reason line. Suggested reason: "📈 Analysis 'What would change this signal?' tier distances (and, from ResearchReportPack C1, the report's Buy-line boundary) computed from COMPOSITE_*; a wrong tier misstates how far a name is from a buy."
- `docs/architecture.md:1140`: re-point "(app.py ~12148)" to `verdict_distance.compute`, rendered at app.py ~32334.
- `docs/plans/research-report-pack.md`: Status line.

**Module.** `compute(r) -> {"composite": float, "upgrade": dict | None, "downgrade": dict | None}`.
- Body: app.py:32286-32333 verbatim, same local names and arithmetic order (round `_needed` to 1 dp before the `0 <= _needed <= 100 and _needed > _pscore` filter; stable sort on gain; `max` takes the first pillar on a weight tie).
- `upgrade` = `{"label", "gap", "triggers": [(name, score, needed, gain), ...]}` (tuples, because the render unpacks 4-tuples).
- `downgrade` = the 6-key dict at 32326-32333.
- Imports: `from stock_analyzer.constants import COMPOSITE_STRONG_BUY, COMPOSITE_BUY, COMPOSITE_HOLD, COMPOSITE_SELL, COMPOSITE_WEIGHTS` and `from stock_analyzer.util import numeric_or`. The ladder is built at call time from module globals, so a monkeypatch moves it.
- No try/except (the inline code had none; `numeric_or` never raises).
- The rationale comment at 32279-32285 moves into the module docstring; app.py keeps a one-line pointer.

**app.py replacement.** Keep the render's names so the two baselined segments don't re-key:
```
_vd = _verdict_distance.compute(r)
_composite = _vd["composite"]
_upgrade_info = _vd["upgrade"]
_downgrade_info = _vd["downgrade"]
```
- `_vd` and `_verdict_distance` are unused names in app.py at HEAD; grep `-w` before using them.
- Lines 32271-32278 (trend-cap note) and the render at 32334-32369 stay untouched.
- No other line reads the removed locals: `_t_sc` etc. at 30968-30991 are the Scanner drill-down's own.
- All of COMPOSITE_* / COMPOSITE_WEIGHTS stay used elsewhere in app.py, so no import is removed.

**What R1 does to the antipattern baseline**
- The block carries exactly two baseline keys, both `UNSAFE_HTML_DYNAMIC` with count 1 (the `st.markdown` f-strings at 32345 and 32361). They stay in app.py unchanged because the render names are preserved. **R1 needs no baseline re-key**: forbid any rename in the render (memory `baseline_rekey_on_rename`) and run `python scripts/check_antipatterns.py` after the last edit.
- The block has zero POLICY_DECISION_IN_RENDER hits. The policy comparison `_composite >= thr` runs through a loop variable over a list literal, which the rule (check_antipatterns.py:761-764) can't see.
- So R1 removes an unratcheted threshold comparison from app.py without changing the baseline. That is the point of the move.

**Tests (`tests/test_verdict_distance.py`)**
1. **Identity.** A frozen copy of HEAD 32286-32333 inline as `_reference(r)`, compared with `compute(r)` using `==` over a grid.
   - `total` ∈ {None, NaN, "x", -5, 0, 29.99, 30, 30.01, 43.99, 44, 44.01, 64.94, 64.95, 64.99, 65, 65.01, 74.99, 75, 75.01, 100, 120}.
   - Pillars ∈ {None, 0.0, 49.9, 50, 99.9, 100}.
   - `bq_score` missing (falls back to `f_score`) and `val_score` missing.
2. **Boundaries, computed from the constants (not literals):**
   - `COMPOSITE_STRONG_BUY` exactly: upgrade None, downgrade "Strong Buy", buffer 0.0.
   - `COMPOSITE_BUY` exactly: Buy tier, gap = STRONG_BUY − BUY.
   - `COMPOSITE_BUY − 0.01`: Hold tier, gap rounds to 0.0. Pin it as today's behaviour; it is not a fix.
   - `COMPOSITE_HOLD` and `COMPOSITE_SELL` at the edge and 0.01 below.
   - Below `COMPOSITE_SELL`: downgrade None, upgrade "Sell".
3. **Trigger filter.** Needed exactly 100 is in; needed equal to the score is out; above 100 or below 0 is out; ties keep the order Technical, Business Quality, Valuation, Sentiment.
4. **Highest-weight pillar** taken from `COMPOSITE_WEIGHTS`, with a tie going to the first.
5. **A true 0.0 pillar is not read as 50** (the `numeric_or` regression).
6. **No literals.** Monkeypatching `verdict_distance.COMPOSITE_BUY` moves the tier.
7. **Wiring pins.** app.py contains `_verdict_distance.compute(r)` exactly once, no longer contains `_verdict_ladder` or `_pillar_triggers`, and the expander title and the `_upgrade_info` / `_downgrade_info` / `_composite` render reads are still present (both ends pinned).
8. `"stock_analyzer/verdict_distance.py" in _GATE_FILES`.

Commit body: name the SentimentFake50 sibling (the `numeric_or(..., 50)` defaults are kept byte-identical) and log new row N1. Tests may read only suite inputs.

**When to build R1.** R1 has no dependency on C4. Its hunk (32279-32333 plus one import line) is disjoint from every C4c-0 / C4c site: 3919-4004, 4033, 4171, 7658-7798, 10610, 11124, 11703, 13641, 31601-31637, 31735, 35081-36420, and the User Guide.
- Build it only while lane A holds the app.py claim and no lane B app.py commit is in flight. Never hand-stage around a lane B app.py hunk (memory `partial_stage_unidiff_zero`).
- Owner rank rule: C4c-0 / C4c are buy-side and due before tripwire (i). If lane B is ready for app.py, R1 waits.

---

#### (c) C1 spec delta (and C2 / C4 outline)

**C1** = `feat(research)`, not wired, Opus review.

**Files**
- `stock_analyzer/buy_decision.py` (C1-a)
- `stock_analyzer/analysis_fit_hold.py` (group pass-through)
- `stock_analyzer/verdict_distance.py` (adds the P2 boundary helper)
- new `stock_analyzer/research_report.py` (`_GATE_FILES` plus its reason line)
- tests: `test_buy_decision.py` (:640 key-set pin gains `"by"`; :940 `is gate` becomes `== {**gate, "by": "size"}`), `test_analysis_fit_hold.py`, new `test_research_report.py`

C1 does NOT edit buy_size.py (lane B in flight), page_sizing.py or coord_freshness.py.

**C1-a: `by` on every view `research_view` returns.** Set it in `_view(..., by=...)`, `_crash_view` and `_budget_gate`. For the not-held size path, copy `research_gate`'s view with `by` added rather than editing buy_size.py. Publish the closed set as `VIEW_BY` (18 values). Existing keys and text stay unchanged.

| `by` | Where (buy_decision.py) | Badge |
|---|---|---|
| crash | non-dict decision / `decide_crashed` :558-559; wrapper except :549-550 | No decision |
| act_sell | :563-565 | Act Today sells |
| withheld | :566-570 | No decision / No add decision |
| holdings_unknown | :572-575 | No decision |
| unpriced | :576-579 | No decision |
| reduce | :586-588 | No add today |
| stop_breached | :592-597 | No add today |
| trend | :598-603 (held, `trend_held`) | Not an add today |
| stale | :604-606 (A6 C7 `withheld_line`) | No decision |
| session | `_budget_gate` session branch :476-482; on the not-held path, a `research_gate` view whose badge is "Before the open" or "Market closed" (the closed literal set) | Before the open / Market closed / No decision |
| budget | `_budget_gate` :483-511 (held add) | No add today / No add decision |
| add_call | :617-618 | Add today / Add paused / No add today / No add decision |
| not_a_buy | :620-621 | Not a buy |
| size | :625-627, any other `research_gate` view (F-255, rooms_frame, room_unread, plan unknown, page rows) | Not a buy today / No decision |
| buy | :628-635 | Buy today |
| entry_hold | :636-638 when `d.get("crashed")` is not True | Not an entry today |
| entry_crashed | :636-638 when `d.get("crashed") is True` | Not an entry today |
| no_decision | :639-641 | No decision |

- A clock-unreadable session row reads badge "No decision" and maps to `size`; its Next step is the same "reload" step, which is acceptable.
- Test: every branch fixture yields `v["by"] in VIEW_BY`, and the banner equals the view field by field.

**Group pass-through (analysis_fit_hold.apply_group).**
- On a run that succeeds (CLEAR or hold), set `out["group_decision"] = d` (the `group_cap_surfaces.decide_for` dict).
- On the exception path, set `out["group_decision"] = None`.
- The key is absent when the step didn't run (offer_size False, or `group_read` None).
- Three-state per the offline contract. Name it `group_decision`, not `group`.
- `ask_for` copies only `group_room`, so sizing is untouched.
- Test all six states.

**Check-row registry (research_report).** One row per `DEFAULT_CHECKS` member (test: every member maps to exactly one row), then the later steps in decide order.

**The rule: no ✓ unless there is evidence the check ran.**

| Row | ✓ only when | Otherwise |
|---|---|---|
| stale | `entry_checked`, not crashed, no `stale` hold or unchecked note | — |
| tone | no `tone` / `tone_unread` hold | ✗, or "couldn't be read (holds)" |
| macro | no `macro` / `macro_unknown_sector` / `macro_unread` hold | ✗ or "—" |
| news | a passed `news` note exists | "— why" for an unchecked note; ✗ on a hold |
| earnings | a passed `earnings` note exists | ✗ `earnings`; "— date unconfirmed (holds)"; on a None result "— " + `buy_call_relay.earnings_line` text (never ✓) |
| journal | `run["run_ctx"]["trades_read"] is True` | "— couldn't be read (holds)" on `trades_unread`; "not run" when None |
| trend | `run_ctx["trend_state"]` not None and no hold | ✗ / "—"; "not wired" when None |
| stretch (G-40) | a passed stretch note with `lane` not True (show the stretch vs `ENTRY_STRETCH_MAX_ATR`) | "— Grow Today decides" on a lane note; "couldn't be measured (holds)"; "not wired" when there is no note |
| price cross-check | `price_check["state"] == price_dispute_hold.AGREE` (an argument; C2 adds it to the relay's return) | "— Grow Today decides" when `decision["grow_lane"] is True`; "— couldn't be checked" on the unchecked note; ✗ on a dispute; "—" when the argument is absent |
| holdings | — | `holdings_unknown` / `unpriced` mean every later row reads "not run" |
| sold today | `run["sold"]` is a set without the name | ✗ on `sold_today` |
| portfolio fit (G-05 / G-06) | `entry_checked`, `book["holdings_state"]` ∈ {ready, flat}, not held or unpriced, no `fit_*` hold (this step runs behind earlier holds) | ✗; `fit_check_failed` reads "couldn't run" |
| entry R:R (G-13) | `rr_in_lane is False` and no `rr*` hold | "— Grow Today decides" when `rr_in_lane is True`; "not run" when the key is absent |
| group (G-39) | `group_decision["decision"] == group_cap.CLEAR` (also behind an earlier hold since 2026-12-28, `note_group`) | "— 🏠 Grow Today decides" (lane) when absent behind a hold for Grow Today's own lane name (`group_in_lane`), else "the group check didn't run behind today's hold" (unread: the read isn't wired); "couldn't run" when None |
| today's size | `by == "buy"` | the view's own title for `size` / `session`; "not reached" otherwise |

Held names: the entry rows read "not run: T is held; its add is Grow Today's call", and the size row reads the add call (`add_call` / `budget` / `session`).

**Dollar loss**
- Buy today: shares from `size["plan"]["results"][T]["ps"]["shares"]` × (`size["ask"]["ask"]["price"]` − `bundle["stop"]`), and the % of `size["portfolio_value"]`.
- Held: from `vi["held_row"]`: Shares × (Price − Stop). No figure when `vi["stop_breached"]`, when Stop ≤ 0 or is missing, or when "Gap to Stop (%)" is NaN.
- Masked in the popup by Hide values.

**Correlated holdings (P7)**
- From `group_decision`: its `linked_to` pairs, the group weight `lo`, and `unmeasured`.
- "No holding moves with T at or above {CORR_HIGH_PAIRS_THRESHOLD:g}" only on CLEAR with empty `linked_to` and empty `unmeasured`.
- Absent reads "not reached" (see N5). Since 2026-12-28 (N5 reversed): absent behind a hold reads "🏠 Grow Today decides" for Grow Today's own lane name (`group_in_lane`), else "the group check didn't run behind today's hold" (the read isn't wired).

**Against your book**
- Sector weight from `decision["sctx"]["weight_pct"]`, what G-05 read (not `_qr_sctx`).
- Beta from `book["beta_fit"]["portfolio_beta"]` (None means "the book beta couldn't be read").
- Leverage and the budget from `book["budget"]` with its `computed_at` (one freshness per number).

**What would change the call (P2).**
- The binding hold's `clears_when`, plus `verdict_distance.buy_boundary(r, basis)`: buffer above `COMPOSITE_BUY` on a Buy, gap to it otherwise. Read `etf_total` for an ETF (same COMPOSITE_* thresholds through `scoring.recommendation`). None when the verdict is withheld.
- No Strong Buy card and no "same call" sentence (item 23).

**Stretch section.** G-40's measurement from the decision, plus dated facts from the bundle's last completed bar. No amber note, no adjectives.

**Next step: a total mapping over `by`.** An unknown value fails closed (no step, logged).
- `crash` / `entry_crashed` / `withheld` / `no_decision`: "No step until the check can run: reload the page."
- `holdings_unknown`: "No step until Home reads your holdings: reload Home." Verified: `_port_df_enriched` is published only by Home (app.py:9172) and the after-trade refresh. The Account page is not a producer.
- `stale`: "Refresh from Home", only when `vi["refresh"]` is True.
- `session`: the session view's own line (N4).
- Held states (`act_sell` / `reduce` / `stop_breached` / `trend` / `budget` / `add_call`): restate where the call lives (the Act Today card, or the Grow Today card). No buy button.
- `not_a_buy`: a Hold gets the Watchlist step; a Sell / Strong Sell gets "No step: the app doesn't buy on a {label}."
- `size`: amber gets the Watchlist step; grey gets "No step until the size check can run" plus the view's clear line.
- `buy`: "Analyze T for the share count" (N6).
- `entry_hold`: the Watchlist step with the binding `clears_when`.
- An ETF never gets the Watchlist step (N3).

**Watchlist sentence, re-derived.** True at HEAD, and after C4c and C5 alike, because it promises nothing about email sizes. Format numbers from constants and use the app's page labels:

> "Add {T} to your Watchlist. The 9:45 AM ET scan checks every Watchlist name each trading day against the same entry checks listed above (a Buy score, reward : risk of at least {RR_ENTRY_MIN:g}:1, the market, news, earnings, price-stretch, price cross-check and portfolio-fit checks). On a day that scan reads {T} Ready to Enter, Home's From your Watchlist block states the call and its size, or why it has none, and the morning email names {T} on the first morning it turns Ready. If the scan also picks {T}, it is named as a pick instead. If a Watchlist check can't be read that morning, the email or a failure notice says so. Today's hold clears when: {clears_when}."

- Name on the Watchlist: open with "{T} is on your Watchlist." instead, asserted only on a known-good membership read. C1 takes `watchlist_members` (frozenset or None) as an argument; C2 passes `page_sizing.watchlist_members(...)` once C4c-1 lands.
- Pins: the existing parity test (test_entry_timing_c2.py), a behavioural R:R 1.99 → not ENTER_NOW, and a `watchlist_lane.decide` pin that a not-held Ready record name is in the lane during the session.

**AST rule.** `research_report.py` never calls any of: `decide(`, `research_view(`, `_research_view(`, `_budget_gate(`, `research_gate(`, `row_view(`, `session_hold(`, `entry_check(`, `analysis_entry_decision(`, `apply(`, `apply_group(`, `group_cap.decide(`, `decide_for(`, `plan(`, `plan_downstream(`, `ask_for(`, `compose(`.

**C2 outline** (after C4c lands; plus C3 in the same push)
- `_relay_buy_view` returns `price_check` (`_rb_pc`) and `now_et` (`_rb_now`) as additive keys.
- A "Full report" button goes in the Research action row (13815). The `@st.dialog("📄 Full report", width="large")` function is defined at module level before its first call (the precedent is `_trend_dialog` at 7019).
- The dialog is handed `_qr_rl`, `_qr_raw`, `_qr_res`, `_qr_ctx`, `_qr_sctx` and never calls `_relay_buy_view` again. Pin both ends.
- Rendering and download: `st.html` through `research_report_html.py`, escaped at render; `download_button(on_click="ignore")` (Streamlit 1.68 supports it); Hide values masks the popup only; Analyze via `_pending_page`.
- Add to Watchlist: its own handler, DB write first, then the session list, disabled for `_readonly`.
- `SURFACE_KEYS["rp"]` (the "sc" tuple) plus the architecture §4.0.2 row. coord_freshness.py collides with C4c-0 and C4d, so claim it explicitly or build after C4d.

**C4 docs:** next free F-ID (F-392 is the last at HEAD), the User Guide, user manual, architecture rows for verdict_distance and research_report, shipped log, live checks, the CLAUDE.md queue, and the plan Status.

**Order:** R1 (now, subject to the app.py claim) → C1 (parallel to C4c, file claims permitting) → C4c lands → C2 + C3 → C4. If tripwire (i) fires, A7 moves to the front; A8 stays after it.

---

#### (d) New owner questions

None of these can move money: none changes a gate, a threshold, a size or a sell. So none needs the adversarial money pass, except N6 if the owner wants the alternative.

- **N1. 📈 Analysis "What would change this signal?"** Recommend that Analysis adopt P2: lead with the binding hold's clears-when, keep only the Buy-line boundary, and drop "To reach Strong Buy" and the "most impactful" line. Ship it as `fix(analysis)` re-pointing to `verdict_distance.buy_boundary` after C1, no later than C2's push, so the two surfaces never differ. Log a register row (suggest M · wording, golden rule; the lead sets the severity). No money.
- **N2. Report header verdict chip** (mockup rev 2 against the 12-26 ScannerDrilldownVerdictLabel rule). Recommend the composite as a number in one neutral colour with no verdict word beside the decision badge. Log the Research box header chip (app.py:13759-13761) as a sibling of GrowHeldCardVerdictLabel. No money.
- **N3. ETF Next step.** The Watchlist makes no call on funds (WatchlistEtfNoCall). Recommend "No Watchlist step: the Watchlist doesn't decide funds yet; Research a Stock re-checks {T} each time you open it." No money.
- **N4. Session-hold Next step.** Recommend the session view's own line only ("The next session decides it."), with no Watchlist or Analyze button, to avoid an either/or. No money.
- **N5. Correlated holdings behind an earlier hold.** While the trend hold binds, no new buy reaches the group step.
  - (a) The report reads "not reached" (P7, no second calculation).
  - (b) `apply_group` also runs behind an earlier hold and lists "Also: group cap". That changes the Research and Analysis banners, like RrLaneMissesHeldGrowPicks.
  - Recommend (a) now, and log (b) as a register row to decide before tripwire (i). No money (no size changes); (b) still needs review as a decision-surface change.
- **N6. Share count in the report.** 1e C2 made Research's size the very plan 📈 Analysis runs, so the report could state "N shares". Recommend keeping the approved design: no count, "Analyze for the share count", and the dollar loss labelled "at today's size". **Can move money** (it is an actionable size), so the alternative needs the adversarial pass.

Lead checks, not owner calls: the holdings-unknown wording is verified above; using `size` versus `budget` as the `by` name for the not-held size path is a lead call.

---

#### (e) Verdict

**PROCEED WITH CHANGES.**
- R1 as in (b): byte-identical, no baseline re-key, `verdict_distance.py` joins `_GATE_FILES`.
- C1 per the (c) delta. The `by` mapping and check registry above replace the spec's. Correlated holdings need the `group_decision` pass-through. The Watchlist sentence drops the zone clause. The amber note and the P8 line go.
- C2 waits for C4c.

Files: `c:\Users\ajay.x.ku\python-lab\python-lab\docs\plans\research-report-pack.md`, `c:\Users\ajay.x.ku\python-lab\python-lab\stock_analyzer\buy_decision.py`, `c:\Users\ajay.x.ku\python-lab\python-lab\stock_analyzer\buy_call_relay.py`, `c:\Users\ajay.x.ku\python-lab\python-lab\stock_analyzer\analysis_fit_hold.py`, `c:\Users\ajay.x.ku\python-lab\python-lab\stock_analyzer\entry_eligibility.py`, `c:\Users\ajay.x.ku\python-lab\python-lab\app.py` (32279-32369, 13591-13828, 7658-7734), `c:\Users\ajay.x.ku\python-lab\python-lab\scripts\antipattern_baseline.json`, `c:\tmp\c4_handoff\c4c_planner.md`.

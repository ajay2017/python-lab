# ResearchReportPack: a full report for one ticker (📄 Full report popup)

**Status:** DESIGN APPROVED 2026-12-20. Planner (claude-opus-5-5) PROCEED WITH CHANGES; owner approved P1–P8 and mockup revision 2, all as recommended (section "Planner pass 2026-12-20" below is the build spec; where it differs from the sections above, the planner pass and revision 2 win). P8 logged as register row EntryRuleZoneSplit. R0 done (072135b7); **C1b done early, 2026-12-20 (`5c713669`, Opus SHIP 0 blocking)**. The rest waits for the group cap → 1e → 1b → the entry-timing batch (EntryRuleZoneSplit + EntryCheckNoExtension; register order change (d), owner 2026-12-20); next R1. If the entry-timing batch ships first as planned, C1 drops the interim Next-step zone sentence and the amber extension note and states the final rule. MOCKUP APPROVED 2026-12-20 (owner: "approved, all as recommended", Q1–Q11 below). Build queued after the group cap (ClusterWeightUncapped C1–C4) → batch 1e → batch 1b, unless the owner moves it. Register row: `ResearchReportPack` (M · buy).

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

# ResearchReportPack: a full report for one ticker (📄 Full report popup)

**Status:** MOCKUP APPROVED 2026-12-20 (owner: "approved, all as recommended", Q1–Q11 below). Next: planner (Opus). Build queued after the group cap (ClusterWeightUncapped C1–C4) → batch 1e → batch 1b, unless the owner moves it. Register row: `ResearchReportPack` (M · buy).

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

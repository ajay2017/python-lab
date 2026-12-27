# DRISHTA · Beyond Noise — User Manual & System Reference

*The single portable map of the app: what every surface is for, how to use it day-to-day, and how it decides behind the scenes.*

> **What this document is.** A navigable master reference that ties together **usage** (Part I) and **mechanics** (Part II), with a grounded **reference** section (Part III). It is a *map*, not a replacement for the authoritative deep docs — where a section needs full depth it points you there:
> - [`docs/requirements.md`](requirements.md) — the functional spec (every F-ID) and operating policy.
> - [`docs/architecture.md`](architecture.md) — data flow, scoring model, DB schema (§6), caching, deployment, AI layer.
> - [`stock_analyzer/constants.py`](../stock_analyzer/constants.py) — **the single source of truth for every threshold.** If a number here ever disagrees with that file, the file wins — fix this doc.
> - [`DEVELOPMENT.md`](../DEVELOPMENT.md) — dev context, secrets architecture.
> - [`docs/shipped-log.md`](shipped-log.md) — full feature changelog.
>
> There is also an **in-app User Guide** (`📖 User Guide` page, four tabs: 🚀 Start Here / ⚙️ How It Works / 🗺️ Features / 📚 Reference) — the same material in short form, read *inside* the app.

---

## Table of contents

- **Part 0 — What DRISHTA is** (philosophy, who it's for)
- **Part I — Using it day-to-day**
  - I.1 First run (get your data in — the one step that everything else trusts)
  - I.2 The daily loop
  - I.3 Page-by-page tour (all 29 pages, in nav order)
- **Part II — How it works behind the scenes**
  - II.1 The composite score (4 pillars)
  - II.2 The daily brief & decision buckets
  - II.3 The new-position pipeline (offense gates)
  - II.4 Exit discipline (defense ladder)
  - II.5 Concentration, sizing & risk
  - II.6 Macro & regime
  - II.7 The data layer (providers, failover, resilience)
  - II.8 Cross-feature coordination
  - II.9 Cron jobs & email alerts
  - II.10 The AI intelligence layer
  - II.11 Persistence (database) & deployment
- **Part III — Reference**
  - III.1 Key policy values (grounded quick-table)
  - III.2 Glossary
  - III.3 Where to go deeper

---

# Part 0 — What DRISHTA is

**A personal portfolio-intelligence advisor for a single user. It *decides*, it does not merely inform.** Recommendations are issued as clear, actionable calls; suppressions are shown with a visible banner explaining what was hidden and why — never silently filtered. When in doubt, it recommends *nothing* rather than recommending wrongly.

**It is built for a medium-term, quality-first investor — not a day trader.** You should not need to watch the screen all day. The app deliberately stays quiet when there's no genuine decision to make ("✅ you're set for today"). A stream of technically-correct-but-trivial prompts is treated as a *bug*, not a feature. (This is the "§2B calm-advisor" posture referenced throughout the code.)

**Two hard architectural commitments shape everything:**

1. **Every decision threshold lives in [`constants.py`](../stock_analyzer/constants.py).** Nothing that gates a recommendation is hardcoded inline. Changing a value there is an *investment-policy decision*, not code tuning.
2. **AI never tunes a gate.** The LLM layer (thesis review, narrative, Q&A) is advisory only — it explains and reflects, it never moves a threshold or originates a call the deterministic engine didn't already make.

⚠️ *Not financial advice. Algorithmic analysis on delayed/third-party data — verify before acting.*

---

# Part I — Using it day-to-day

## I.1 First run — get your data in first

**This is the single most important step, and it comes before trusting anything the app says.** The app *decides* — it issues confident buy/sell/trim calls. If it doesn't know what you actually hold, or has the wrong cost basis, it will be **confidently wrong**: recommending you buy what you already own, miscomputing concentration and position sizing, setting a stop off a bad basis, or misstating P&L. **Garbage in → confident garbage out.**

**Order of operations:**

1. **Log your positions** — `📒 Trade Journal → 📝 Log Trade`. Enter every **BUY** (and any **SELL**) with ticker, shares, **cost basis (price paid)**, and **trade date**. This is the source of truth: holdings, realized P&L, and each position's *age* (the 🌱 settling / lifecycle badges) all derive from these trades and their dates.
   - On a **BUY** you can also write — or ✨ AI-draft — an *investment thesis*; the AI layer then checks weekly whether it still holds.
   - A live BUY also asks you to **🔍 Run Pre-Mortem** (an optional AI-built case *against* the trade) and requires one line: *what would make you wrong.* This friction is by design (F-187 / F-228), never on SELL, never on an imported/backfilled trade.
   - **Faster:** `📥 Import from broker statement` parses a Robinhood account-activity CSV into an editable preview, flags anything already logged so nothing double-counts, and syncs on confirm. (Buy/Sell only for now; log cash events separately.)
2. **Reconcile against your broker.** Confirm share counts and average cost match *exactly*. The Trade Journal runs a **drift check** and flags mismatches (a SELL with no prior BUY, or a stored P&L that disagrees with replayed history); use **🔄 Rebuild holdings & realized P&L** to preview and apply a correction. Wrong basis → wrong P&L → wrong trim/stop advice.
3. **(Optional) Add Watchlist names** — `📋 Watchlist` — anything you track but don't yet hold, so the scanner and brief include them.
4. **Refresh signals** — `🏠 Home → Refresh Signals` — let live prices, composite scores, and risk metrics populate.
5. **Now read the Brief / Grow Today / Risk.** Only after 1–4 is the intelligence computed on *complete, correct* data.

*Persistence:* trades save to your Supabase database and carry across sessions. With no database connected they last only the current session.

## I.2 The daily loop

A normal day is short:

1. **Open `🏠 Home`.** Read the market-tone header, the freshness chip, and the **Today's Brief**. If a sell check couldn't run or read old data, a warning under the Act Today header names it, and on a day with no Act Today card the header itself turns amber ("⚠️ Act Today — …": a check that couldn't fully run, an unread manual-stops table, a holding with no stop, a holding left out of today's figures, an old S&P 500 history behind the exit check, an unread trade journal; F-334); a risk chip that would read All Clear reads Check Incomplete instead (Monitor and Action Required are unchanged). That is not an all-clear, so check the named holdings at your broker. If it says "✅ you're set for today," still read any news-feed banner above it: a holding the news check didn't cover has no all-clear on news. With neither, you're done — that's the app working, not a gap.
2. **Act Today (defense)** — the urgent column. Genuine same-day trade decisions: a stop breach, a deterioration TRIM/EXIT, a critical-news flag. Each item carries a concrete directive (trim X%, raise stop to $Y). A stop breach says when to sell: during market hours a close below the stop reads "Sell all N shares now", and a price below the stop only during the day reads **WATCH THE CLOSE** (sell at the next open only if today closes below); before the open "at today's open"; after the close, on a weekend or a holiday, "at the next open" with the day (F-335). A WATCH THE CLOSE card sells nothing today: it still pauses adds, but other trims on that name are sized as if the shares stay, and a same-name definite sell (deterioration exit or trim, sell signal) takes the card, with a "Stop: … only if it closes below the stop" line (F-337). A held name above 18% of the book is trimmed back to 15% outside earnings week, whatever its gain or score; it is sized from what you hold now, says "No trim today" when the excess is under one share, and gives way to a larger same-name sale so a name is only ever sold once (F-366).
3. **Grow Today (offense)** — new-position setups, market-tone-aware (fewer or none on flat/bear days by design).
4. **Review Before Close** — non-urgent housekeeping/awareness (approaching stops, weak large positions).
5. Drill into anything via the **Analyze** buttons → `📈 Analysis`, or open a specialized page (Risk, Macro, My Edge) only when you want depth.
6. **Glance at your safety numbers (1 minute).**
   - **Leverage:** `🧾 Summary` → Book Safety. Grey means *not verified*, not safe.
   - **Stops:** `🥧 Portfolio Overview` → Position Detail & Protective Stops. A "—" in Stop means nothing protects that holding.
   - **Journal vs Robinhood:** Home's note. "Not checked" or "not re-checked since" isn't a clean match.

Pre-market and end-of-day, the **email cron** may have already sent you a protective alert, a morning buy-list, or a watchlist entry alert. The app and the emails share one engine, but they can differ on an add or a size: when they do, follow Home.

### Weekly growth check (about 10 minutes)

1. **Am I following the app's buys?** `📜 Recommendations History` → Summary, Date range "All time": compare Avg acted outcome with Avg missed outcome. Deeper read: `📊 Predictive Analytics` → ⚖️ Discretion Value. A buy counts as acted only if it's logged with the Trigger "Recommendation" on the same day as the call.
2. **Am I holding winners?** `🥧 Portfolio Overview` → 💰 Tax → Held (days).
3. **Is every loser protected?** `🥧 Portfolio Overview` → Position Detail & Protective Stops, sorted by P&L (%): every losing holding should show a Stop.
4. **Could a bad week force a margin call?** `🔗 Risk Analysis` → 🧯 After My Rules → 📐 What a shock would do to your margin cushion states how many of the modeled downside scenarios would trigger a margin call, and the scenario picked in the Scenario box reads 🔴 would trigger a margin call, 🟡 within the fragility warning band, or 🟢 clear of a margin call (shown while the account is on margin). 📐 Margin Call Distance (`💰 Account`; `🧾 Summary`'s Book Safety strip shows it as Distance to call) is today's cushion.
5. **Is borrowing paying?** `🧾 Summary` → 🧭 Is this account earning extra? → How this is worked out → Borrowed money.
6. **Am I beating the index?** The same card's headline (vs SPY). For QQQ: `🎯 My Edge` → 📐 Benchmark Mirror → Portfolio vs Shadow ($).

### The first buying day after a hold lifts

Check leverage before and after. If the email and Home disagree on an add or a size, follow Home. A Scanner "Go" isn't a sized buy. 🔍 Research a Stock's "Buy today" is the app's buy call (only when 📈 Analysis's own budget plan gives at least one share); the share count is on ▶ Analyze.

## I.3 Page-by-page tour

29 pages, grouped exactly as the sidebar groups them. For each: *what it's for · when to look · key tabs · what to do.* **🧵 Thesis (F-285) was missing from this tour until 2026-10-02 (audit finding H5) — added below, in RESEARCH, where it shipped.**

### Group: MAIN

**🏠 Home** — *The command center.* **The Portfolio Command Center comes first** (since 2026-11-19), with Today's Brief right under it; the Act Today count lives in the Brief's Today's Actions card and Act Today section (the separate one-line Act Today pointer, F-218c, was retired 2026-11-19). **A dock pinned to the bottom of the window** (F-218d) has three tabs: **⚠️ Notices** (opens on every full Home run) starts with **a notices summary (F-218b)** rolling up what its 17 notice slots actually fired this run (named directly if error/warning-tier, else a quiet note count), then the notices themselves; **💹 Live Prices** (held positions, every 60 s); **📈 Markets** (index tiles). Then the daily brief (Act Today / Grow Today / Review), market-tone header and pre-market intel; the awareness banners in the dock's ⚠️ Notices tab include Day Shock (F-217, pure awareness) and Structural alert (F-218, awareness **plus** G-25: a newly-formed correlation cluster also pauses Grow Today's add-to-winner suggestion on its held endpoints until you review it in a fresh Structural Scan — never a trim recommendation, your concentration caps are unaffected; since 2026-10-12 a scan can only be run and saved on a fully-measured correlation matrix, F-296). **G-26 (F-289, 2026-10-08) sits alongside it:** when two names you hold are at *danger-tier* correlation (≥0.80) — a standing near-duplicate exposure rather than a newly-formed one — add-to-winner is paused on both, with the partner and correlation named. Unlike G-25 there is **no acknowledge step**: a Structural Scan does not clear it, and neither does trimming the weaker name, since trimming doesn't change correlation. It fires on the correlation itself, not on whether a trim card exists, so a data outage can't quietly lift it. On a thin or unconfirmed correlation sample the trim card itself is withheld (shown under "Correlated pairs — trim withheld" on 📡 Signals & Advice → 🧩 Diversification, F-297) while this pause still applies. **Look here first, every day.** No sub-tabs — it's a single synthesized surface (memoized via `_home_synth_cache`). What to do: act on Act Today, consider Grow Today, ignore the rest if quiet.

**🧑‍⚖️ The Judge** (F-227) — *Portfolio-level coherence check.* Reconciles the engine's own opinions across dimensions (quality, momentum, position-health, structural-risk, concentration) and flags contradictions. **Read-only, audit-only — it has no authority to gate or override** (Phase 4 scoped to a coherence check after 3 of 4 protective dimensions were found already enforced elsewhere). Look when you want to know "does the engine agree with itself about my book?"

**🧾 Summary** (F-204) — *The at-a-glance dashboard.* KPI tiles, Act Today, holdings table (moved here from Home, F-01), plus pointer cards: Engine Track Record (F-229), State of the Portfolio standing thesis (F-232). Look for a fast status read without the full Home synthesis. It also carries the 🧭 "Is this account earning extra?" card (F-318): the dollars you are ahead of or behind the same money left in SPY since tracking began (from your baseline row; the card's starting-point line names it), the borrowed-money net for complete months whose margin interest has posted (paid, cost, too close to call, or incomplete), and the tax already triggered by this year's sales; figures are as of the last close, and the same lines arrive in the Sunday weekly debrief email.

**💰 Account** — *Cash, account value and capital trend.* Account-baseline: cash + total account value (F-03b), a flows ledger for growth-vs-contributions (F-03c), and a Capital Trend chart with a net-capital-contributed overlay (F-03d). Leverage/margin awareness (F-09d) lives here too — **read-only, never gates.** Two tabs: 💰 Account and 🔌 Brokerage Trend. Look when reconciling real account value or checking margin.

**📄 Reports** — *Every report in one place (its own page in the left menu since 2026-11-10, right below 💰 Account).* Four report types under a short guide to which report answers what: the **Performance Review** (opens first) and the **Tax Report** (both owner-only), the **🗓️ Weekly Debrief** (F-152) and the **🧭 Monthly Decision Review (AI)** (F-153, formerly "Monthly Portfolio Intelligence"), which a read-only viewer can also open. The two report types: a **Tax Report** (F-276 — FIFO realized short-term/long-term gains by tax year, wash-sale flags, CSV/markdown export, explicitly **not tax advice**) and a **Performance Review** (F-276b — a point-in-time snapshot for a picked date range: return vs SPY, recommendations acted/skipped, gates fired, trade behavior, leverage/risk drift; a period below the standalone pages' evaluable floor shows raw counts only, never a contradicting verdict). Look when reviewing a period's result or pulling a tax-year gains summary.

**🔍 Market Scanner** — *Find new names.* Scans the curated universe (F-60/F-240) plus your Watchlist names, scores each 0–100 on momentum (F-61), names its momentum band ("Strong momentum" … "Very weak"; never a buy word) and ranks the top picks (F-62). Every row states the app's own call in "Today's call" (F-389): the same call 🏠 Research a Stock gives, "No decision — not analysed: ▶ Analyze it for today's call" for a name 🏠 Home hasn't analysed, or "No decision" with the time of 🏠 Home's analysis when it is more than 30 minutes old. Under All Results a line names any stock the scan didn't rank and why, with no momentum call on those, and an empty scan says why there is no ranking (F-392). Look when hunting for candidates beyond what the brief surfaced.

**📖 User Guide** — *In-app help.* Four tabs (🚀 Start Here / ⚙️ How It Works / 🗺️ Features / 📚 Reference). The short-form companion to this manual.

### Group: TRACK RECORD

*Added 2026-09-24 (app review Q4) — collects the app's retrospective/measurement-only surfaces out of RESEARCH and PORTFOLIO into one home. Navigation regrouping only: no page's own content, tabs, gates, or scoring changed.*

**📜 Recommendations History** — *Did the engine's calls work?* Tabs: 📊 Summary | 📈 Trends | 📋 Full Table. Grades surfaced recs on realized outcome/alpha once matured (≥5 days, `REC_SCORE_MIN_DAYS`); younger recs show "maturing." Signal-flow Sankey (F-160a), Missed Opportunity analysis (F-161/F-201).

**🎖️ Recommendation Outcomes** (F-273/F-273b, added 2026-09-24 to this manual — page shipped 2026-09-15/17) — *Owner-only, retrospective call grading — the other half of the same question as Road Not Taken.* Where Road Not Taken grades calls a gate **suppressed**, this page grades calls the engine actually **made**: the Rebalancer's concentration trim, the Risk Advisor's beta-card trim (retired 2026-12-22, F-363: the beta card sells nothing now; calls recorded before that date still grade), and Diversification ADD recommendations, each checked against the portfolio's own risk-metric history at a ~10-trading-day action window. Trim outcomes are portfolio-level proxies (never per-ticker-causal); ADD outcomes keep the candidate's own return separate from the correlation/diversification-score shift. A call only counts as "acted on" with an exact named-ticker match, in the right direction, within the window. Same "building" floors and philosophy as Road Not Taken — a thin sample reads as unproven, not wrong.

**🛑 The Road Not Taken** (F-259b, added 2026-09-02 to this manual — page shipped 2026-08-30) — *Owner-only, retrospective gate grading.* Reads the Gate Suppression Ledger's captured data (every time a protective gate suppressed a call) and grades each gate's historical suppressions against SPY at a 30-trading-day horizon — did suppressing this call actually help? Expect most gates to show "building" for months: the N=8-calls/K=5-distinct-tickers evidence floors are deliberately conservative, and low counts on a rarely-binding gate are disclosed as exactly that, not as "rarely wrong." Awareness/retrospective only — never feeds back into any live gate.

**🎯 My Edge** — *Are you a good investor, and how?* Six tabs: 📐 Benchmark Mirror (beta-adjusted alpha, F-183; figures are live, the close-based answer is on 🧾 Summary) | 🔬 Workflow ROI (does in-app research before a buy pay off? F-184) | 📅 Decision Quality (graded timeline, F-185) | 🧬 Behavioral Fingerprint (your buy-side patterns, F-193; mirrors live at log-time, F-231) | 🪞 Investor Mirror (conviction alignment + behavioral biases, F-194) | 🧭 Self vs Engine (**Self Track Record** F-233 — is *your own instinct* good vs following the app's calls?).

**📊 Predictive Analytics** (F-178) — *Your personal edge map.* Six tabs: 🎯 Score Calibration | ⚖️ Discretion Value (renamed 2026-09-24, was "Decision Quality" — collided in name with 🎯 My Edge's own tab of that name) | 🏷️ Signal Breakdown | 🌐 Sector Alpha | 🧭 Sentiment Alignment (F-179) | ⏱️ Entry Timing (F-220). Measurement-only — none of it feeds back into the engine. Look to learn where *your* edge actually comes from.

**🪞 Trade Review** — *Retrospective behavioral lens.* Buckets your past trades (e.g. panic-day trades) to surface patterns and costly deviations (F-84/F-85).

**🔬 Model Lab** (F-234) — *Owner-only, experimental.* Quarantined forward-volatility shadow layer: 20-day EWMA vol forecast per held ticker + portfolio, scored against a naive persistence baseline. Feeds no gate, no recommendation, no composite. Dead-end by design — a measurement harness to validate before any signal is ever wired in. Grouped here despite being forward-forecasting, not backward-grading — same "feeds nothing live, quarantined validation harness" DNA as the rest of this group, a better fit than sitting beside RESEARCH's live decision tools.

### Group: RESEARCH

**📈 Analysis** — *Deep-dive one or more tickers.* One outer tab per analyzed ticker; each ticker has inner tabs: **📋 Trade Plan** (Buy/Strong Buy) *or* **🚪 Exit Plan** (Sell/Strong Sell) — the label flips on verdict | **📈 Chart** (candlestick + Bollinger/SMA/RSI) | **⚖️ Risk** (Sharpe/Sortino/drawdown/beta/vol vs SPY) | **🔬 Deep Dive** | **🏦 Analyst Coverage** | **🧾 Prior Trades** (F-237 — *your own* past round trips in this name: entry/exit avg, realized P&L, vs-SPY over each trip's own window, and an expander replaying the thesis, pre-mortem and lesson you wrote at the time; topped by a two-panel journey chart of price+your fills over P&L-while-held, with a dashed "had you held" line after your last exit. Label carries a count. Journal gaps and splits raise visible banners instead of printing a confident wrong number. **Awareness only — never gates.** Phase 2, F-237c: a one-line factual note on the **Trade Plan** / **Exit Plan** tab itself surfaces the same history at the decision moment — round-trip count, net realized, last exit vs today. Facts only: no alpha figure and no verdict on your instinct in the name, which is the deliberately-excluded class. F-237e, 2026-08-25: the "what you wrote at the time" expander also shows the buy's situational-category tag if one was logged.). Includes the 5-chip **gate checklist** (F-163) and a "what would change this signal?" expander (F-162). **Since 2026-12-20 (F-354) the Trade Plan states the app's own call:** a held Hold shows 🏠 Grow Today's add call (or "No add today — the stop is breached"), never a score rule; a held Sell relays Act Today ("No sell today — Act Today doesn't sell X; the held stop $Y is the exit.", or "No sell decision" when that check couldn't run); a name you don't hold with a non-Buy verdict reads "Not a buy — the verdict is …" with no entry zone, and a Sell adds "X is not in your portfolio."; the mixed-signals re-check date is a trading day; the 🪞 Investor Mirror lines are on 🎯 My Edge only. 🏠 Home's 🔍 Research a Stock runs the same decision and shows it as one banner (Buy today / Not an entry today / Not a buy / Not a buy today / Add today · Add paused · No add today · Not an add today / No decision) above facts only. Since 2026-12-21 (F-357) the entry R:R is part of the decision: a name you don't hold whose entry R:R is below 2:1, has no upside, or can't be measured gets no size here or on 🔍 Research, unless it is in today's Grow Today list or a buy the app emailed you today; and 🔍 Research says "Buy today" only when this page's budget plan gives it at least one share. **Since 2026-12-21 (F-359) Analysis states one decision under each verdict:** the line directly under the score is the app's call for that ticker, relayed, never decided on this page. For a name you don't hold, and for a held Hold or Buy (Grow Today's add call), it is the same banner 🔍 Research a Stock shows. For a held Sell or Strong Sell it is Act Today's sell state: sold in today's Act Today call, the held stop breached now ("Your held stop is breached — exit per Act Today's stop rule." when the stop caption isn't available), or "No sell today — …" / "No sell decision — …". A withheld verdict has no line (its 🚫 banner is the statement). With several tickers it is a 🚪 line under each tab's verdict, and the 📋 Analysis Summary export carries it as **Decision**. The rationale under the score only describes the signals (e.g. "Mixed signals across the pillars."); the 📍 analyst-target upside line is gone from the verdict (the numbers stay on 🏦 Analyst Coverage); and the portfolio-wide "holdings shown without a composite score" notice no longer appears on Analysis. **Since 2026-12-21 (F-360) its 📒 journal buttons, and the 🥧 Position Drill-Down's, offer only the app's own call:** a holding gets one **📒 Sell per Act Today** button, only when today's verified 🏠 Act Today cover sells it, pre-filled with Act Today's share count, trigger Recommendation and followed Yes; otherwise "No sell today — Act Today doesn't sell T." or "No sell decision — the sell check couldn't run.", with no button. A stop that broke after 🏠 Home's build and isn't in Act Today's cover gets no button: the ⛔ stop caption is the call (the drill-down shows it too) and "Log the sale from 📒 Trade Journal." An **📒 Add** shows only when 🏠 Grow Today calls the add with a size, Act Today doesn't sell the name, its sell check ran and the stop isn't breached; otherwise "📒 Add button hidden — …" says why. A name you don't hold with a Hold verdict has no buy button. The old "📒 Trim" and "📒 Sell T" buttons are gone. A held name of any verdict whose stop is breached states the exit in the decision line. On 🏠 Act Today's weak-large trim card the journal context shows your own thesis and lessons with no closing instruction ("📒 No Trade Journal entry found for T." when there is none).

**⚖️ Compare** — *Two tickers side by side* (F-208). Cites specific tie-break evidence (FCF yield, beta, Sharpe gaps) when composites are close; **never fabricates a pick** (F-209) and shows portfolio-fit awareness without gating (F-210).

**📋 Watchlist** — *Names you track but don't hold.* Composite + key metrics per name (F-101); advisor recs REMOVE / HOLD_OFF_EARNINGS / ENTER_NOW (F-102). **ENTER_NOW hard-gates on composite ≥ 65 (F-103) and a portfolio-risk gate (F-104).** Actionable-first layout (F-219); a "Log Planned Trade" prefill (F-106); resurrection nudge for forgotten-but-now-actionable names (F-203). A name you **sold today** shows a "Sold Today" warning instead of its ENTER NOW card, and, if the sale was logged before that morning's ~9:45 ET scan, is left out of the morning email's Watchlist section (F-265). Offline warning when data is unavailable (F-105).

**🧵 Thesis** (F-285, shipped 2026-09-29 — missing from this tour until 2026-10-02, audit finding H5) — *One consolidated per-ticker research card.* Pulls together 5 previously-scattered surfaces that were never visible together: Thesis Authoring / F-1 Review (F-5), Thesis Red Team, Multi-Agent Debate, Analyst Coverage (F-154), and the Pre-Mortem Protocol. Every evidence line is tagged by provenance (fact / derived / analyst-opinion / AI-inference / your-words) — an unrecognized field defaults to the conservative AI-inference tag, never silently to fact. A disclosed, plain-text banner surfaces when the engine composite, the F-1 verdict, saved analyst consensus, and the debate verdict disagree with each other — pure display, never a new score or a suppression. A "what changed since last review" panel runs a real diff against the two most recent evidence snapshots (composite band crossing, Red Team erosion shift, a newly-crossed analyst PT cut, new analyst coverage, a market-tone change, an F-1 verdict change) once enough snapshot history exists; shows "not enough history yet" or "no material change" otherwise — never a fabricated diff. Read-only, narrates and reconciles existing calls, never originates or gates.

**🌐 Macro** — *Market trend, regime & sector-rotation awareness.* Two tabs. **📈 Market and sector trend** (default; F-319, `market_trend.py`): Rising / Weakening / Falling / Steady for the S&P 500, the Nasdaq and every sector fund from closes up to the last completed session, with a summary line and two full-height tables; shown before 🏠 Home has loaded the book (only "Your weight" waits); display only. **📡 Macro signals**: a regime read that loads by itself (cached 30 min; was a manual Load button until 2026-11-22) (TLT/SPY/VIX proxy, F-211), sector-rotation playbook + portfolio macro-alignment (F-213). ⚠️ Landmine (F-212): this ETF-proxy read is **not** the FRED-based 7-signal regime detector used elsewhere — don't confuse them.

**🩺 System Trust** (F-235) — *Owner-only, pipeline-health diagnostic.* Answers "can I trust what the app told me today?" Six live checks at page load: ① Cron liveness (did each Railway lane fire?), ② Data stores (does every expected table exist with fresh data — catches unapplied DDL and silent write failures), ③ Data providers (source health this session; since 2026-12-16 also a **Robinhood connection — SnapTrade** row from the broker sync's last check, shown on its own only when red or amber (on a healthy day ③ folds into one "All N providers" line that counts it): red when SnapTrade reports the connection disabled or holdings unavailable, amber when SnapTrade's own Robinhood refresh is more than 36 hours old, the fills feed is 2+ days behind, a sync read only some accounts, or the broker sync has stopped recording; a disabled connection, unavailable holdings, a stale refresh or a fills lag is also emailed, and a disabled connection, unavailable holdings or a stale refresh caveats 🏠 Home's broker-drift line and 💰 Account's drift check (and its net capital check when that compared), F-244f), ④ In-session caches (what loaded this run), ⑤ Reference data — is any hand-maintained ticker list overdue for a refresh (F-238), ⑥ Interactive write outcomes — did today's recommendations-log / gate-suppression-ledger writes actually save, or silently fail (added 2026-09-01). Checks ⑤ and ④ are deliberately **excluded** from the Home chip — ⑤ is a standing chore that stays amber for weeks until a human acts, ④ is legitimately unset early in a cold session — and a permanent amber would train you to ignore the chip that also reports dead cron lanes. Check ⑥ **is** included: a swallowed write failure is a same-session pass/fail fault, not a standing chore. Each row is green/amber/red. A one-line chip appears at the top of 🏠 Home only when something is degraded; invisible when healthy. Reports only — changes no recommendation, no gate, nothing. Below the checks, **🤖 AI models** (LLM routing P2-d, 2026-10-25) lists each AI role's model and its source (code default / ⚙️ App Settings / environment variable), whether the app's API key can use it, and this app process's per-role calls, errors and fallbacks (cron lanes run in their own processes and aren't counted). Under it, a **Portfolio Investigator — AI provider** section (F-275, added 2026-09-18) configures which AI model 🔎 Investigator uses — separate from 🤖 AI Snapshot's own provider choice, not shared or inherited. Only a model with a recorded PASS on the required refusal eval is offered.

**⚙️ App Settings** (F-262, added 2026-09-02 to this manual — page shipped 2026-09-01) — *Owner-only, reference-data editor.* Lets you edit three ticker-roster reference tables (`sector_candidates`, `sector_universe`, `discovery_universe`) directly in the app instead of editing Python — additions/removals of ticker membership only. **Bucket/sector structure itself is locked**: you cannot add, rename, or delete a bucket, which is what protects a downstream coupling (`portfolio._DIVERSIFY_TO_DISCOVERY`) without needing a live orphan-guard. Every save is validated against `portfolio.TICKER_SECTORS` before it's accepted — an unmapped ticker is rejected rather than silently creating a macro-gate coverage hole — and every change is kept in an append-only history table so a bad edit can be traced. These three tables are pure input-set DATA, never a decision threshold; `TICKER_SECTORS` itself, `NYSE_HOLIDAYS`, and `SECTOR_ETF` were all deliberately EXCLUDED from this editor because each routes through investment-policy logic that a non-technical edit could silently break. **🤖 AI models** (F-313, 2026-10-26) picks the model and effort for the three editable AI roles — `fast`, `deep`, `extract` — through Check model (the Models API must accept the id with this key) → Test role (one real request shaped like the role's strictest production site: the pre-market stance, the thesis review, analyst report extraction) → Save, which unlocks only after a passing test of that exact model and effort, served by that model, with the reply format the site parses; Reset returns a role to its code default. `score`, `filter` and `extract_trigger` stay pinned in reviewed code (their output feeds the composite, Act Today or the R-Multiple declared stop) and `extract_strong` stays code-only. The choice is one hash-checked `llm_models` reference row; an invalid or hash-mismatched row is ignored (code defaults). Model choice changes no rule.

### Group: PORTFOLIO

**🥧 Portfolio Overview** — *Composition & rebalancing.* Tabs: 📊 Overview (sector pie, P&L bar, Composition Sankey F-06a) | ⚖️ Rebalancing (target weights and drift, F-13; since 2026-12-22, F-371, it sizes no sale: each name over target, above the 18% trigger or sold by 🏠 Act Today states Act Today's decision, and adds are Grow Today's call) | 💰 Tax (per-lot analysis + HARVEST, F-16/F-186) | 📈 Performance (attribution, F-10; since 2026-12-25 each 📊 Diagnostics card states 🏠 Act Today's call for the name first, F-382, and the vs-S&P figures are measurements) | 📈 Analytics (Relative Strength F-171, 🔥 Sector Heatmap = a pointer to 🌐 Macro's trend table since 2026-11-22 (F-172 retired → F-319), Rankings F-173, Portfolio vs S&P 500 real-sector tilt F-223).

**🏆 Health** (F-182) — *Portfolio Construction Health Score.* A single graded read on how well-built the book is (diversification, sizing, concentration). Diversification is left unscored when the holdings share too few trading days for the correlation to be trusted; the grade then averages the dimensions that were scored and says which one is missing and why. Under the score cards, *The app's decisions on your two lowest-scoring dimensions* (F-384) state the call the app itself makes for each, relayed from the page that owns it: the sector and single-name caps (concentration), the correlated-group cap and 📈 Grow Today's add pauses (diversification), 🔗 Risk Analysis's beta decision (beta / fragility; 🏠 Act Today's risk-off trim is the only beta sale), what 🏠 Act Today does about each holding under the Buy threshold (signal integrity), and no sector-spread rule (sector balance). After a trade those lines say *No decision* with a 🔄 Refresh from Home button. The grade itself sells or holds nothing.

**🔗 Risk Analysis** — *Portfolio risk.* Tabs: 📊 Dashboard (Sharpe/Sortino/drawdown/beta/correlation, F-09; fragility gauge F-09a; risk-posture dial F-09b; Cross-Asset Pulse F-09c; rate-sensitivity F-87a) | 📋 Action Plan (risk advisor flags F-12; Regime Fit F-188) | 🔥 Stress Testing (macro scenarios F-14, historical replay F-14a/F-168, adversarial F-200) | 🎲 Outcome Range (block-bootstrap Monte Carlo, F-224) | 🧯 After My Rules (F-245 — replays the app's own stops/ladder/risk-off overlay against a shocked book and reports the surviving portfolio; read-only diagnostic, issues no directive). The three scenario tabs read in order: 🔥 price damage → 🎲 outcome spread → 🧯 what your own rules then do about it. **Beta card (F-363, 2026-12-22):** on 🔗 Risk Analysis and in 🏠 Home's 🔧 Portfolio Tune-up the beta card never sells; it states today's decision (the app sells beta only through 🏠 Act Today's risk-off trim), the names whose adds are held, and, when net capital is at or below zero on the last cash entry, the margin-call line. **Other risk cards (F-364, 2026-12-22):** the Sharpe and drawdown cards never sell either; each says whether 🏠 Act Today sells the names it lists today (or "no decision" when Act Today couldn't be read), and the Sharpe card names the holdings whose adds are held. Volatility and tail risk say no rule trades on them. The 📊 Dashboard banner lists each card's decision and names any metric that couldn't be measured. The defensive-name buy lists that used to sit under the beta card are gone: buys come only from 📈 Grow Today.

**🧩 Intelligence** — *Structural portfolio intelligence.* Tabs: 🕸️ Correlation Clusters (F-189) | ⚖️ Risk Budget (F-190) | 📐 Factor Tilt (returns-based style analysis, F-191) | 🧬 Structural Scan (vulnerability scanner F-198; hidden same-bet detector F-199) | 🧭 Signal Coherence (F-202).

**📒 Trade Journal** — *Log trades & learn from them.* Tabs: 📝 Log Trade (with a trade-date picker F-80a, Decision Context capture F-82, Pre-Mortem F-187, Lessons Learned library F-195) | 📊 Performance | 📋 History. Includes SELL integrity guard (F-81a), double-submit dedupe (F-81b), broker import (F-87), Opportunity Cost expander (F-164), Engine Trust by Band (F-165).

### Group: SIGNALS

**📡 Signals & Advice** — *Standalone advice feed.* Tabs: 📡 Active Signals (alerts, custom price alerts F-169/F-170) | 🧩 Diversification (gaps + ADD recs, F-13a/F-222). Fed by the standalone risk/diversification caches. Since 2026-12-22 (F-369) each trim or bearish-signal card states today's decision from 🏠 Act Today (its sale of the name, a conditional "No sell yet", or why there is none) and offers "📒 Sell per Act Today" only when Act Today sells the name; the page sizes no sale of its own.

**🔔 Catalyst Watch** (F-37a) — *Earnings dates and the app's call.* Tabs: 📋 Positions (held names reporting soon, with each holding's pre-earnings decision) | 📡 Radar | 🧭 Entry Candidates (Earnings Catalyst Scanner, F-37b). Radar and Entry Candidates state today's call on each name (F-391): 🏠 Home's call when it analysed the name in the last 30 minutes, else "Not an entry today — No buy until the report is out" inside the earnings hold.

**📅 Economic Calendar** — *Upcoming macro events.* Tabs: 📅 Calendar (FOMC/CPI/NFP/GDP ahead, F-90) | 📋 Pre-Event Playbook | 📊 Post-Event Results. Event-relevance-to-holdings (F-91). Post-Event Results (F-338): FRED publishes a release's result, not the forecast, so a Beat / In-Line / Missed outcome is named only against a consensus forecast you type (in line = within ±50K for jobs, ±0.05 pp for CPI, ±0.3 pp for GDP of what you typed), and only when FRED's figure is for that release's month or quarter; otherwise a plain change against the previous print is shown and you pick the outcome. FOMC is never compared (FRED's fed funds figure is a monthly average that doesn't contain the decision). Per-holding notes use the pre-event constants and are awareness only: TAILWIND points to 📈 Analysis for any add, PROTECT / WATCH point to the sell and stop checks on 🏠 Act Today.

### Group: AI

**🧠 AI Insights** — *The LLM advisory layer.* Seven tabs (the 📅 Debriefs tab moved to 📄 Reports on 2026-11-10): 🩺 Positions (thesis review INTACT/WEAKENING/BROKEN, F-151; behavioral KPI strip F-166) | 🏦 Research (Ideas Inbox F-154) | 📊 Scorecard (analyst call accuracy F-154c — KPI row, per-call table, firm leaderboard, best/worst calls, plus a **Phase 3 "⚖️ Engine vs Analyst Calibration" 2×2** showing whether saved analyst consensus or the engine composite called it right when the two disagreed at save time) | ⚠️ Red Team (thesis counter-evidence, F-196) | ⚔️ Debate Log (multi-agent debate, F-197) | 💬 Ask (Portfolio Q&A, F-225) | 🔎 Investigator (owner-only, F-275 — a different kind of tool from Ask: multi-step, tool-composing investigation of an open-ended question, planning a NEW combination of already-reviewed analysis functions per question rather than one fixed lookup; refusal is a closed-enum code decision, never the LLM's own self-report; a mandatory Caveats section on every report; the two tabs cross-link on refusal, each using its own reliable structured signal to suggest the other; toolbox covers both the sell-side and, since 2026-09-20, the buy-side self-vs-engine comparison — "is my own buy instinct beating the app's picks?" — each new toolbox function requires a re-confirmed 34/34 refusal-eval pass before it's trusted). **Every surface here is advisory — it narrates and reflects, it never originates or gates.**

---

# Part II — How it works behind the scenes

## II.1 The composite score (4 pillars)

Every ticker gets a **0–100 composite** (`scoring.combined_score`) from four weighted pillars (`COMPOSITE_WEIGHTS`, must sum to 1.0):

| Pillar | Weight | What it measures |
|---|---|---|
| Business quality | **0.35** | Revenue/earnings growth, margins, debt (`fundamentals.business_quality_score`) |
| Valuation | **0.30** | Forward P/E, FCF yield, analyst PT upside + consensus (`valuation.valuation_score`). PT upside uses the data provider's consensus target (≥ 3 analysts, ≤ 3× price); your saved research only when that's unusable; otherwise it isn't scored (F-311). The consensus rating still comes from your saved research. |
| Technical | **0.25** | Momentum/trend (labelled **"Technical"**, never "Momentum" — that collides with the scanner) |
| Sentiment | **0.10** | VADER news sentiment, LLM-rescored (bounded ±0.5, `SENTIMENT_LLM_MAX_SWING`) |

The composite maps to a label everyone downstream imports (`scoring.recommendation`):

| Composite | Label |
|---|---|
| ≥ **75** (`COMPOSITE_STRONG_BUY`) | Strong Buy |
| ≥ **65** (`COMPOSITE_BUY`) | Buy — *the entry & add-to-winner gate* |
| 44–64 | Hold |
| 30–43 | Sell |
| < **30** (`COMPOSITE_SELL`) | Strong Sell |

**Fundamentals gate:** if fewer than `FUNDAMENTALS_GATE_MIN_METRICS` (=1) core BQ metrics are available anywhere (yfinance sparse *and* no failover backfill), the verdict is **WITHHELD** with a visible note rather than emitting a fabricated neutral-50 (F-43a). A last-known-good fundamentals cache serves real-but-aged data up to `FUNDAMENTALS_CACHE_MAX_AGE_DAYS` (=7) before withholding.

## II.2 The daily brief & decision buckets

`daily_briefing.build_daily_briefing()` synthesizes the Home brief and splits into buckets via `decision_bucket.classify_bucket`:

- **Act Today** — a genuine trade decision today (stop breach, deterioration TRIM/EXIT, critical news). Two policy flags govern borderline items: stop-raise nudges → Awareness (`BUCKET_TIGHTEN_ONLY_IS_ACT=False`); critical-news → Act Today (`BUCKET_CRITICAL_NEWS_IS_ACT=True`). Unknown kinds default to Awareness (calm).
- **Grow Today** — new-position offense (see II.3).
- **Review Before Close** — non-urgent awareness (approaching stops, weak large positions).

Market tone from the S&P 500 daily move selects the offense posture: **bull** ≥ +0.5% (`MARKET_TONE_BULL_PCT`), **bear** ≤ −0.5% (`MARKET_TONE_BEAR_PCT`), else flat. This single source is shared by the interactive app *and* the headless cron so they can't drift. The 🏠 Home market-tone card names the tone (📈 Growth Mode, 📊 Hold Steady, 🛡️ Protect Mode) only when Grow Today is not holding the day: since 2026-12-21 (F-361) a held day on an up or flat read (before the open, after the close, a closed day, the S&P 500 trend hold) reads "⏸ New Entries Held" in amber, and a day the Brief didn't build reads "⚪ No Buy Decision — Today's Brief Didn't Build". 📈 Analysis's Market tone gate tile reads "S&P 500 not down 0.5% or more" when the check passes.

**Calm-advisor damping:** signal hysteresis tags a pick "steady vs yesterday" when its composite moved ≤ `HYSTERESIS_COMPOSITE_DELTA` (=4) points (F-25c); position lifecycle suppresses routine nudges on positions held < `POSITION_SETTLING_DAYS` (=10) (F-25b).

## II.3 The new-position pipeline (offense gates)

Grow Today recommends **at most** `GROW_MAX_PICKS_BULL` (=3) new positions on bull days, `GROW_MAX_PICKS_DEFAULT` (=1) on flat days, and **zero on bear days** (capital-preservation). Candidates are over-fetched (`GROW_CANDIDATE_POOL`=12) so enough survive the gates. A candidate must clear a stack of hard gates (surfaced as the 5-chip checklist, F-163):

1. **Composite ≥ 65** (`COMPOSITE_BUY`) on every day new picks run. On flat days the **scanner momentum** bar rises from 65 to **78** (`COMPOSITE_BUY_FLAT_DAY`) and a curated name's verdict must also reconcile (confirmed / unverified); the composite bar stays 65, and adds to held names pause.
2. **Data freshness** — fundamentals no older than `GROW_TODAY_MAX_FUND_AGE_DAYS` (=2 days), stricter than held-position display (F-180).
3. **Macro-sector suppression** — a HIGH-impact macro event ≤ `MACRO_IMMINENT_DAYS` (=3) in the candidate's sector hard-suppresses it (F-39a).
4. **Concentration** — suppressed at/above the sector cap (F-39e); add-to-winner blocked above the single-name ceiling (see II.5); a pick or add into a correlated group at or above the group cap is held (G-39g, F-356; see II.5).
5. **Entry reward:risk** — the Watchlist ENTER_NOW path hard-gates on R:R ≥ `RR_ENTRY_MIN` (=2.0); Analysis surfaces it as a caveat, not a block.

Movers (breakouts outside the tracked universe, ≥ `MOVER_MIN_DAY_GAIN_PCT`=5% one-day) get their own small allowance (`MOVER_MAX_PICKS`=3) and are exempt from the flat-day high-conviction suppression but still respect the macro/composite/bear gates.

## II.4 Exit discipline (defense ladder)

The missing middle between "Hold" and a score-collapse "Sell" — a held name can bleed 15–25% while its composite sits in Hold (44–64) and nothing fires. `exit_advisor.assess_holding` runs a 3-tier drawdown-from-peak + trend-break ladder (F-25d):

| Tier | Trigger (base) | Bucket |
|---|---|---|
| **WATCH** | drawdown ≥ `DETERIORATION_WATCH_DD_PCT` (6%) + close < SMA50 | Awareness only |
| **TRIM** | drawdown ≥ `DETERIORATION_TRIM_DD_PCT` (8%), ATR-scaled, confirmed | Act Today |
| **EXIT** | drawdown ≥ `DETERIORATION_EXIT_DD_PCT` (12%) *or* unrealized loss ≥ `DETERIORATION_EXIT_DOLLAR_LOSS` ($250) | Act Today, reduce aggressively |

TRIM/EXIT floors are **ATR-scaled** (a quiet name trips tight, a jumpy one gets room) but capped by ceilings (`..._CEILING`) so volatility can't disable the stop on the high-beta names that cause the biggest losses. TRIM needs `DETERIORATION_CONFIRM_REQUIRED` (=2) of `DETERIORATION_CONFIRM_DAYS` (=3) sessions below the MA; a deep EXIT does not.

**Stops & profit-lock:** initial/trailing stop = price − `ATR_STOP_MULT` (2.0) × ATR; tightening uses 1.5× (`STOP_TIGHTEN_ATR_MULT`). A **profit-lock ratchet** (`STOP_RATCHET_LEVELS`) floors the stop as gains grow — protect 40% of a gain at +75%, 25% at +50%, 10% at +25%, breakeven guard at +10%.

**Risk-off overlay (Phase 2):** in a genuine market-wide risk-off *regime* (SPY < 200-day MA `RISK_OFF_TREND_MA`, or VIX ≥ `RISK_OFF_VIX_LEVEL`=25) **and** a fragile book, promote awareness to a concrete per-holding TRIM on the top-`RISK_OFF_TRIM_TOP_N` (=3) high-beta contributors (β ≥ 1.2). Fires only in a regime, never on a single down day (that would sell the dip). The card is the trim only (≈`RISK_OFF_TRIM_PCT` 25%); a named holding where 25% is under one whole share gets no card, and a line under Act Today says so (since 2026-12-20, F-355). Once you sell the shares a card names and log the sale, the trim is not proposed again that session: a covered trim leaves a line "no further trim on T … Hold the rest", a smaller sale leaves "Trim N more", and the name stays paused for adds; if the trade journal can't be read, the card stays with "If you already sold T today, skip this trim" (since 2026-12-22, F-362). The deterioration trim and the stop profit-lock trim do the same within the day (since 2026-12-22, F-365): after a logged sale each shows only the rest of today's 25% trim; a covered deterioration card goes and "✂️ Deterioration trim: no further trim on T today … Hold the rest" says why; a covered profit-lock card keeps only its stop raise; on a later session each sizes a fresh 25% of what you then hold. On later sessions (since 2026-12-22, F-362b): if your sales since the trim began fall short of it, the card proposes only the rest ("Trim N more shares of T: the rest of the 25% risk-off trim of Mon Dec 21 ..."); once they cover it, the name gets no card and a line "no further trim on T yet ... Hold the rest" with the level and date of the next one. The next trim comes only when the S&P 500 (SPY) closes 5% or more below its close on the day the trim began (`RISK_OFF_RETRIM_SPY_DROP_PCT`), or more than 40 sessions after you finished it (`RISK_OFF_RETRIM_MAX_SESSIONS`); a close back above the 200-day average doesn't end the hold, and buying the name back cancels it. If the journal, the record of risk-off trims or SPY's closes can't be read, the card stays with an "If your ... sale of T was the risk-off trim, skip this trim" line.

## II.5 Concentration, sizing & risk

**Concentration caps** (`concentration.py`): single-name ceiling **15%** (`SINGLE_NAME_CEILING` — no add-to-winner above), sector ceiling **35%** (`SECTOR_CEILING`), read on the raw market-value share (`concentration_band`). Since 2026-12-25 (F-383) a sector is trimmed only at **38%** (`SECTOR_TRIM_TRIGGER`): 🏠 Act Today trims the largest real sector back to 25% (`SECTOR_ELEVATED`) of what stays invested; from 35% to 38% new buys in it are held and nothing is trimmed (🔗 Risk Analysis "Buys Held, No Trim"), and under 35% the card reads "No Sector Trim". No buy card carries a 25–35% caption since 2026-12-25 (F-381 C5d: the size is the decision). Since F-381 (2026-12-25) Grow Today, the buy emails, 📋 Watchlist, 📈 Analysis and 🏠 Research also size each new buy so its sector and its correlated group (`GROUP_CEILING` 35%) stay at or under 35% after the trade, counting the day's other buys: a cut buy says "Buy n shares, not m: cut so … stays at or under your 35% … cap.", a held one "Not buying today: …" with its reason. 📈 Analysis and 🏠 Research size each name on its own against the room left after today's Grow Today, Watchlist and emailed sizes; 📋 Watchlist sizes its Ready to Enter names together. When 🏠 Home's last rebuild couldn't load market data (or the refresh after a trade didn't finish), 📈 Analysis, and 📋 Watchlist while it reads Home's holdings, size no new buy of their own until Home rebuilds. The 🥧 Drill-Down "📒 Add" button pre-fills Grow Today's budgeted count (hidden when there is none). The 🧾 Trade Journal BUY preview does not size into the rooms yet (C6). A position above 18% (`SINGLE_NAME_TRIM_TRIGGER`) is trimmed back to 15% on 🏠 Act Today outside earnings week, whatever its gain or score (F-366); the 🔧 Tune-up / 🔗 Risk Analysis single-name card states that decision (or why there is no trim today, or "No single-name decision today") and sizes no sale of its own (F-368), as does 📡 Signals (F-369). Gates use a **"tighter-of-both" basis**: margin (net cash < 0) tightens the caps to a net-capital denominator; cash never loosens them. A cash figure older than `ACCOUNT_CASH_STALE_DAYS` (=7) degrades to equity-basis. The "Other" bucket (`UNCLASSIFIED_SECTOR`) is a grab-bag, not a real sector — gates exclude it. **Correlated-group cap** (`group_cap.py`, F-356): holdings linked by daily-return correlation ≥ **0.65** (`CORR_HIGH_PAIRS_THRESHOLD`) in any window ending on the last **5** completed sessions (`GROUP_LINK_LOOKBACK_SESSIONS`) form one group; at or above **35%** of the pre-trade gross book (`GROUP_CEILING`) the app holds every add to the group and every new buy that moves with it (G-39 / G-39g), in the app and the cron alike. Buys only: no group trim. A group read that can't run holds every buy; while a holding can't be measured yet, buys and adds are "no decision". 🏠 Home's ⚠️ Notices line and 🕸 Correlation Clusters state the decision, and since 2026-12-25 (F-381 C5d) how much of your holdings a further buy into the group can be after today's sized buys, when Home's budget for today can be read (otherwise no number); pair lines on 🔗 Risk Analysis and 📡 Signals state "No trim on this pair" and today's add pause.

**Position sizing:** `RISK_PCT_PER_TRADE` = **1.5%** of portfolio risked per trade (Moderate). Add-to-winner requires the position sit ≥ `ADD_WINNER_MIN_GAP_PCT` (8%) above its stop, and a 10-day cooldown after an add (`ADD_WINNER_COOLDOWN_DAYS`) to avoid re-nudging a buy you just made.

Every surface that suggests a share count — Grow Today new picks, add-to-winner cards, Analysis, Watchlist (Ready to Enter rows only), and the cron emails — routes through **one** function, `risk.position_sizing()`, off the same ATR stop (`price − ATR_STOP_MULT × ATR(14)`). Size is the risk budget divided by the per-share risk, then **capped at `SINGLE_NAME_CEILING` (15%)**; when the cap binds, the card says so and states what the uncapped risk-budget size would have been. **A suggested size is a per-idea maximum, not a portfolio plan** — at 15% each, a book funds ~6 concurrent full positions, so the sizes are not meant to be taken simultaneously across every idea on screen — and since 2026-10-16 the daily new-position budget (below) enforces that across a day's suggestions. Secondary surfaces don't size (S-D C4): the 📅 Economic Calendar's OPPORTUNITY (🎯 Add) and 🔔 Catalyst Watch's HOLD_OR_ADD point to 📈 Analysis for an add and its size, and inside the macro window (`MACRO_IMMINENT_DAYS`, 3 days) and the earnings window (`EARNINGS_IMMINENT_DAYS`, 7 days) they read HOLD instead (the Economic Calendar shows WATCH if a WATCH rule applies). The ⚖️ Rebalancing Advisor's underweight rows show drift and Grow Today's verdict for that name, never a share count, and list names Grow Today paused under "⏸ Not adding" (S-D C5); the 🧩 Diversification Advisor shows each sector's "Gap to 10% target" as a gap, not a buy size, and the 📡 Signals "High-Conviction Position Undersized" card points to 📈 Analysis (S-D C6). A test ratchet (`tests/test_sizing_ratchet.py`, S-D C8) fails on any new direct `position_sizing(` call outside the reviewed spots. (Before F-249, Grow Today used a separate uncapped estimator and suggested 18.75–30% of the book; see the F-249 row in [requirements.md](requirements.md).)

**Adds count what you already hold (S-D C1, since 2026-10-20).** For an add-to-winner, `SINGLE_NAME_CEILING` (15% of gross book) and `NET_CAPITAL_POSITION_CAP_PCT` (25% of net capital) bind on the WHOLE position after the add (holding value + new shares), via `sizing_path.size_position`. An add near a cap is sized down to the room left ("Capped by what you already hold — X% → Y% …"); a name with no room is listed under "🔒 Add Suppressed — Position Already at the Cap" (gate G-31); if the holding can't be read, no size is shown. (Before 2026-10-20 the cap bounded only the shares being added, so an add could carry a name past 15%.)

**Four** cases suggest **no size at all**, each with a caption saying which: a price at/below the name's ATR stop (no room between entry and stop to size against); **the app not knowing your portfolio value in this session** (any share count would be a guess — open 🏠 Home to load it); one share already exceeding the 15% single-name ceiling (an account-size constraint — no stop change fixes it); or one share exceeding the separate 25% net-capital cap. None of them ever renders a blank size line silently. The app refuses to propose a size rather than propose a wrong one — the same rule that makes it withhold a smaller size when a cap cannot afford a single share.

**Daily new-position budget (F-306, since 2026-10-16).** The caps above apply to each idea on its own; this one caps the **sum**. One trading day's new-position sizing — logged BUYs (adds included), sizes already emailed today, and newly sized suggestions — is capped at `DAILY_NEW_POSITION_BUDGET_PCT` (**40%**) of net capital (net capital corrected for trades you've logged since the cash figure was last updated). Every sizing surface — Grow Today, 📋 Watchlist, 📈 Analysis and both emails (the morning email and the intraday entry email) — shows the running total: *"New positions today: X% of net capital (logged … · allocated … · this list …) — budget 40%, $L left"*. Sizes already emailed to you are locked (*"Reserved by today's email run"*); everything later is sized from what's left, highest composite first: Grow Today, then the Watchlist, then Analysis. A name that gets less reads *"Sized from what's left of today's budget — n of m shares"*, but only when n is at least `BUDGET_PARTIAL_MIN_FRACTION` (**25%**) of m: below that the name is not offered (*"not sized: what's left of today's budget buys only n of its m shares, under 25% of its full size"*) and the room passes to the next name (since 2026-12-03, BuyWindowSplit 1a); when a name is cut or not sized because the budget is used, one line names the emailed sizes you haven't logged yet that count in it (*"Today's used budget includes the 9:50 AM email: CVX 6 sh, WCC 3 sh — not logged yet."*; shares and time only, since 2026-12-04, BuyWindowSplit 1a-ii); once the budget is used, a pick still shows its BUY call but reads *"not sized"* — it is never dropped, and it resets the next trading day. Sells don't give budget back, and nothing ever trims a holding. **Since 2026-12-05 (BuyWindowSplit 1b)** an emailed size you won't buy today can be given back: when Grow Today shows picks or adds, 🏠 Home's Grow Today budget lines carry a *"Not buying these today?"* button listing each emailed size not yet logged, and a 📋 Watchlist Enter Now card sized from the email has a *"Not buying TK today"* button. The tap frees that room for other names; the name itself gets no size again that day (its card reads *"You marked this 'Not buying today' at 10:12 AM."*) and later emails that day leave it out. Trading days only; greyed out for the read-only viewer. If the budget can't be checked (trade log or today's emailed sizes unreadable, cash figure stale or missing), the call still shows and the size is withheld with the reason. One ticker gets one share count per day: a Grow Today pick reads *"Sized in Grow Today today — see 🏠 Home"* on the Watchlist (or *"In Grow Today today. Not sized: …"* when Grow Today itself couldn't size it, since 2026-12-04), and Analysis shows the Watchlist's size when that's still current — otherwise it says it doesn't yet count the Watchlist's Ready-to-Enter names. Logging a BUY in the Trade Journal shows *"Today's new buys including this one: X% of net capital (daily budget 40%)"* — a heads-up, never a block. **What it can't see:** a buy you made and didn't log; and for up to 5 minutes after an email or a trade logged elsewhere, a page can show a pre-update size. Before the 09:45 email, Home ranks its own picks, so its size can differ from what the email later locks.

**Leverage limit (G-38 / F-373, since 2026-12-23).** New buys also stay under your `LEVERAGE_LIMIT_X` (**2.25×**) account-leverage limit (gross holdings ÷ the budget's net capital). At or above 2.25× nothing new is sized: every buy card reads *"Not buying today: account leverage is X.XX× (…), at or above your 2.25× limit."* and an emailed size is withdrawn. Under it, each size comes from the smaller of what's left of the day budget and the room left under the limit; a size the leverage room cuts reads *"Sized from the room left under your 2.25× leverage limit — n of m shares."* The status line ends *"· leverage X.XX× of your 2.25× limit, $R of room under it"*. 🏠 Home's 📐 Leveraged line and 🔗 Risk Analysis's leverage banner state the limit's decision and end *"No trim for leverage today."* The Trade Journal BUY preview shows leverage after the buy; it never blocks a trade. Sizes only: no sell, stop or call changes. An emailed size is locked, so leverage can end a little above 2.25× when the book falls after the email. **Drawdown tier (F-380, since 2026-12-24):** the limit is `LEVERAGE_LIMIT_DRAWDOWN_X` (**1.75×**) for the whole day when the account's last completed session closed 10% or more below its 21-session high (deposits and withdrawals taken out; if that session's record can't be used yet, the one before it), or when that can't be read (including fewer than 10 usable records in the window); every leverage line then adds *"Your limit today is 1.75×, not 2.25×: … It returns to 2.25× after a close less than 10% below its 21-session high."*

**Two places issue new buys, and they share one budget (corrected 2026-12-01, BuyWindowSplit Part 0).** 🏠 Grow Today's sized picks and adds and 📋 Watchlist's Ready to Enter (Enter Now) names are both buy calls. They share the daily budget above and the same entry checks (F-307), but Grow Today's daily pick limits don't bind the Watchlist (F-305 N3). At 09:45 the scan run sizes the top Grow Today Go pick and every newly Ready to Enter name the morning email's Watchlist section carries (not a name already Ready the day before, nor one you own, already a Grow Today Go pick, under a protective call or sold today) together, highest composite first, and sends them in one morning email (since 2026-12-05, BuyWindowSplit 1c; until then two: the buy-list email and the Watchlist email); each emailed size stays reserved for the rest of the day whether or not you buy it. So the morning email's Watchlist names can use the whole budget and leave a later Grow Today pick reading "not sized" (2026-11-30: CVX, WCC and INIO took 40.0% at 09:50; CSGP then had no size). Owner decision 2026-11-30: merge them into one buy window (`docs/plans/one-buy-window.md` Parts 1–2); the one morning email (1c) shipped 2026-12-05, the release (1b) and Part 2 are next.

**One morning email (F-147 / F-265, since 2026-12-05, BuyWindowSplit 1c).** The 09:45 scan sends one email when there is a top scan pick or a newly Ready 📋 Watchlist name; names that are only Still Ready never send one. Top to bottom: the "handle exits first" box (now on Watchlist-only days too), one unpriced / degraded box, one budget line ("this email") or one leverage banner, the **TOP SCAN PICK** card, a **📋 WATCHLIST · NEWLY READY TO ENTER** section with the same cards the old Watchlist email had, a "Still Ready since yesterday: …" names line (no size; open 📋 Watchlist for today's size), other setups, then the footer. The subject uses short verbs ("DRISHTA · Sell KO · Buy LIN, HUBB", at most four names, then "+N more"; "· no sizes" when no buy carries a share count; "· Watchlist not checked" when that part couldn't run) and a hidden preview line carries the sizes. When the Watchlist part crashed, its database read failed or a check it needs couldn't be read, an amber "📋 Watchlist names couldn't be checked this run" box says so; a crash never costs the top pick. Composite scores use the shared rounding rule (a score just under a band edge shows one decimal). From 2027-03-14 (EDT) a 10:45 re-send tags names new since the first email "NEW SINCE 9:45 AM".

**Shared new-entry check (F-307, since 2026-10-16).** Grow Today has always held back a new buy on a bear day, ahead of a HIGH-impact macro release in its sector, on negative news, or on stale data. 📋 Watchlist, the 09:45 morning email's Watchlist section and 📈 Analysis now apply the **same** checks (and Analysis adds earnings within 7 days). A Watchlist name that would be READY TO ENTER but fails one becomes **⏸ HELD TODAY**: it stays on screen, directly under Enter Now, with the reason and *"Clears when …"*, but has no share size and no Log BUY — only ▶ Analyze. On a bear day the Watchlist shows a Protect Mode banner and says where the market read came from (today's Home Brief, or a live read). The email never sends, records or budgets a held name; if every name is held, no email goes out; a name held the previous day is marked *"(deferred yesterday — …)"*, and the footer states the market tone it used. On Analysis a held-back Buy keeps its verdict but reads *"Not an entry today — …"* with no size, and **Hold, Sell and Strong Sell verdicts never show a share count**. If the market move can't be read (since 2026-11-27) 📋 Watchlist, 📈 Analysis and the 09:45 morning email's Watchlist section **hold** the entry as "market move couldn't be read" instead of treating the day as flat, and 🏠 Grow Today and the 09:45 / 11:30 pick emails hold the same way (every new pick, ETF pick and add, behind a banner; the run is reported as failed). Before the 9:30 AM ET open and on a weekend or holiday, Grow Today also holds ETF picks and adds, because the S&P 500 move on screen is the last session's (a risk-off day keeps its own protection message); if the macro calendar can't be read (since 2026-11-27; in practice only a code fault, because a FRED outage still leaves the hand-typed release dates), every buy is **held** the same way, on these pages and in Grow Today, behind a "Macro calendar couldn't be read" banner; if the check itself breaks, no size is offered. A Buy you already own still gets add sizing (being reviewed separately).

The Grow Today footer line states **risk**, not capital: "if every stop hits, the N sized setups above lose ~$X in total." It adds up, over the cards that carry a size, what each loses at its stop — using the final share counts after the single-name and net-capital caps and today's new-position budget. Setups with no size are named with the reason (e.g. budget used up, no room under the position cap) and add nothing to the total. If a sized card has no usable stop, the footer says it couldn't total the risk rather than show a partial figure. It is *not* the cash to deploy, which is the sum of the card costs.

**Portfolio risk** (`risk.py` / `risk_advisor.py`): beta target 1.0, soft-warn > 1.3 (`PORTFOLIO_BETA_ELEVATED`), hard breach > 1.4 (`PORTFOLIO_BETA_CEILING`). Sharpe/volatility/drawdown/tail-risk each fire a tiered HIGH/MEDIUM action or a congratulatory OK card off their own constant ladders (e.g. Sharpe: HIGH < 0.4, action < 0.8, OK ≥ 1.0). **Fragility gauge** (F-09a) measures how a routine −10% pullback (`FRAGILITY_PULLBACK_PCT`) would hit *this* book — exposure, not a forecast of timing.

## II.6 Macro & regime

Two distinct regime reads (don't confuse them):

- **FRED-based 7-signal classifier** (`macro_calendar.detect_macro_regime`) — CPI YoY ladder (controlled ≤ 2.5%, elevated ≥ 3.0%, hot > 4.0%), Fed Funds trend, 2s10s curve, unemployment delta, HY credit spreads, SPY 20-day, VIX. Produces rate_cut / neutral / inflation_fight / recession_fear / stagflation_risk. Feeds **Regime-Conditional Targets** (F-188): a diagnostic beta-ceiling and cash-floor per regime (`REGIME_BETA_CEILING`, `REGIME_CASH_FLOOR_PCT`) — **never gates/resizes**.
- **ETF-proxy legacy read** (`macro.detect_macro_regime_legacy`, TLT/SPY/VIX) — the `🌐 Macro` → 📡 Macro signals read (F-211; auto-loaded since 2026-11-22). Landmine F-212: not the FRED detector.

Macro-event protective trims fire only when an affected sector is concentrated (> `MACRO_AFFECTED_TRIM_THRESHOLD_PCT`=30%) and a HIGH-impact event is imminent; portfolio-wide events (> 60%, `MACRO_BROAD_EXPOSURE_PCT`) downgrade to an awareness WATCH instead of pre-event churn. Cross-Asset Pulse (F-09c) scores 0–7 stress signals (HYG, copper, DXY, VIX term structure, yield curve, WTI crude ROC, 10Y yield-move).

## II.7 The data layer (providers, failover, resilience)

Multi-source, orchestrated in `data.py` over `providers/` (`DATA_MULTISOURCE_ENABLED=True`):

- **General data** (history/bundle/indices/risk-free): order `yahoo_finance → finnhub` (`DATA_PROVIDER_ORDER`). Yahoo primary (free, unquota'd, only free-tier history source). FMP left both orders on 2026-10-27: its free plan serves only sample symbols. It keeps the market-wide earnings calendar (`DATA_EARNINGS_CALENDAR_ORDER`) and a one-call company-profile refill on days Yahoo's `.info` is sparse (`DATA_INFO_BACKFILL_ORDER`), which keeps the holding's sector norms.
- **Live price:** order `finnhub → yahoo_finance` (`DATA_LIVE_PRICE_ORDER`) — Finnhub primary because its free tier serves *real-time* US quotes (yfinance is ~15-min delayed).
- **Cross-check** (`DATA_XCHECK_FIELDS={"price"}`): prev_close must match within 0.5% (strict — a breach means a real fault: missed split, wrong symbol, poisoned feed); live price checked loosely within 3% (latency-tolerant). F-123/F-123a.
- **Resilience:** last-known-good bundle cache serves real-but-aged data up to `BUNDLE_CACHE_MAX_AGE_DAYS` (=5) with a staleness banner rather than "Could not load." Provider circuit-breaker skips a red provider for `PROVIDER_RL_COOLDOWN_SEC` (=120s). Refresh buttons cool down for `REFRESH_COOLDOWN_SEC` (=60s). FMP free tier soft-capped at 220/250 calls/day. Concurrency held to `DATA_LOAD_MAX_WORKERS` (=2) with staggered starts to stay under Yahoo's burst throttle.

**Market calendar:** hardcoded NYSE holidays + early closes, 2026–2028 (`MARKET_CALENDAR_LAST_YEAR`=2028). ⚠️ **Extend before 2029** or the UI warns `calendar_stale`. All date math is America/New_York via `market_time`.

## II.8 Cross-feature coordination

Features that own state publish to `st.session_state`; downstream features read and gate. **When a producer fails, the cache is set to `None` (not an empty container)** so consumers detect "offline" rather than silently disabling gates — read via `stock_analyzer.util.get_or_offline`, never `.get(...) or []`. Example keys: `_port_df_enriched`, `_reduce_calls` (tickers under an active Reduce/Exit, consumed by Analysis/My Edge/Opportunity Signals/Rebalancer to suppress conflicting ADD suggestions), `_home_synth_cache` (Home synthesis memoization — new Home inputs *must* join its signature or ship stale), `_dpnl_cache` (Today's P&L, so Summary matches Home). Full list in [CLAUDE.md](../CLAUDE.md#coordination-pattern).

**Rule:** any new advisor must check whether its decision overlaps another feature's; if so, wire coordination via the same publish/consume pattern.

## II.9 Cron jobs & email alerts

Headless runs (`cron_runner.py`, shares the app's exact data + credential path). Historically these always exited 0 so a failure could never block — **F-239 changed that deliberately**: a lane that cannot reach Supabase now emails the owner, records `status="failed"` on its heartbeat, and **exits 1**, so a silent outage can't look like a quiet day. Everything else still fails safe.

| Job | Purpose |
|---|---|
| `_run_premarket` | Pre-market protective alert email (exit-discipline Phase 3, F-140) |
| `_run_eod` | End-of-day snapshot + reactive pullback email (F-141/F-142); writes `daily_snapshots` + `sentiment_history` |
| `_run_scan` | Mid-morning scan → morning buy-list email ("offense," F-146/F-147); persists `new_pick` recs even with no interactive session; also emails a "Watchlist — Ready to Enter" alert (F-265) for any watchlist name newly hitting ENTER_NOW that day — not-held only, transition-gated (silent while a name persists in that state) |
| `_run_intraday` | Intraday pullback-entry alert lane (Phase 3) |
| `_run_thesis` | Weekly thesis review (INTACT/WEAKENING/BROKEN, F-151) |
| `_run_debrief` | Weekly Portfolio Debrief email (F-152) |
| `_run_monthly_report` | Monthly Intelligence Report (F-153) |
| `_run_maintenance` | Saturday upkeep lane: ⓪ ticker-liveness sweep across all three reference rosters (F-241), ① analyst-coverage anchor-price backfill, ② `model_predictions` historical backfill. ⓪ runs FIRST on purpose — it needs no DB, and ① can return early on a Supabase outage |
| `_run_broker` | Daily SnapTrade broker sync (F-244, added 2026-08-18 — missing from this table until 2026-09-02): pulls Robinhood positions/balances/transactions, writes `broker_position_snapshot` + `account_cash` + `account_flows`, and stages content-matched trades into `snaptrade_pending_imports` for human review on 📒 Trade Journal. Fires 2x/day; never auto-writes to `trades` |
| `_run_test_email` | Delivery smoke test |

Emails delivered via Resend with per-ET-day idempotency + DST safety (F-143/F-144). Protective email targets `ALERT_EMAIL_HOUR_ET` (=8am ET); EOD fires after `ALERT_EOD_HOUR_ET` (=4pm ET) and only on a ≥ 3% index down day (`PULLBACK_ALERT_INDEX_PCT`).

## II.10 The AI intelligence layer

Advisory-only LLM surfaces (`architecture.md §12`), each with a hard boundary: **it never tunes a gate or originates a call.** Tiered by cost:

- **Haiku (fast track):** scoring — sentiment rescore (Phase 2b), thesis-red-team counter-evidence (F-196).
- **Extract role:** Ideas Inbox fact extraction (F-154) and the pre-earnings playbook run on the `extract` role (Sonnet 5.5 in ⚙️ App Settings and as the code default; switchable below).
- **Claude (deep track):** reflection & narrative — thesis authoring/review (F-5/F-151), weekly debrief (F-152), monthly report (F-153), Portfolio Q&A (F-225, retrospective — narrates history, never a live session reader), multi-agent debate (F-197).

Every Claude call names a role and goes through `stock_analyzer/llm.py`; ⚙️ App Settings → 🤖 AI models picks the model per role: `fast` / `deep` / `extract` after a passing test (F-313), and the decision roles `score` / `filter` / `extract_trigger` only after a stored passing eval (F-316); `extract_strong` stays in code. The code default in `llm.py` is the safety net when the saved row can't be used; since 2026-12-19 it equals what production runs (Haiku 5.5 / Sonnet 5.5, with score at low effort and extract_trigger at medium), except `filter` (Haiku 4.5, its 5.5 evals failed) and `extract_strong` (Opus 4.8). Per-request timeout `LLM_REQUEST_TIMEOUT_SEC` (=30s); a timeout just yields the offline/None fallback. Monthly report suppresses narration below `MONTHLY_REPORT_MIN_GRADED` (=5) matured entries rather than commenting on 1–2 data points. 🩺 System Trust → AI models also shows, under the per-role table, a 7-day table of the cron lanes' model calls per role, lane and model (errors, refusals, cut-off replies, no-reply errors, fallbacks, tokens), amber when a role fails at least 5% of 20 or more calls on one lane and model (F-350), and a **Load score drift readout** button showing how far the news-score model's headline scores sit from plain VADER per model and per UTC score date over the last 30 score dates; a change on the same model is the signal, not the agreement level (F-351). Under the cron table, "Monthly decision-role check" shows one line per decision role: every 28 days the Saturday maintenance run re-runs each role's current model against itself (score: re-scores of stored ticker-days, a finding above a 0.5-point average move; extract_trigger: the labelled examples and past trades; filter: run-to-run noise only, never a finding), amber when the last completed check is 35 or more days old; a finding emails you, and nothing is switched automatically (F-352).

## II.11 Persistence (database) & deployment

**Database:** Supabase Postgres, 50 tables (`architecture.md §6.1–6.50` — corrected 2026-10-02, audit finding M10: `etf_lookthrough_cache` §6.50 was added without bumping this count). Core: `holdings`, `watchlist`, `trades` (source of truth), `manual_stops`, `daily_snapshots`, `recommendations`, `analyst_coverage`, `exit_signals`, plus caches (`bundle_cache`, `scanner_cache`, `sector_cache`, `fundamentals_cache`) and feature tables (`thesis_reviews`, `judgment_opinions/_grades`, `debate_cache`, `structural_scan_cache`, etc.).

- **New columns must be backward-compatible** — `db.load_trades()` backfills `None` for legacy rows; additive columns are dropped-and-retried by the writer until the DDL is applied.
- **RLS is always on** — every table is `FOR ALL TO service_role`. The Streamlit secret `[supabase] key` must be the **service-role/secret** key. "RLS blocking" errors → swap secrets & reboot, never disable RLS.

**Deployment:** primary is **Railway Hobby** (`drishta.up.railway.app`), auto-deploying from `main` — cut over 2026-08-15. **Streamlit Community Cloud** is kept as a **dormant cold fallback** on the same Supabase DB; it still auto-deploys, but it is not the deploy you verify against. **Never run locally** — both deploys assume hosted secrets delivery. To ship a change: push to `main`, wait ~2 min for auto-redeploy, hard-refresh (Ctrl+F5). Single-user, gated by a password screen; all secrets in the Cloud dashboard.

---

# Part III — Reference

## III.1 Key policy values (grounded quick-table)

The decision-critical constants, transcribed from [`constants.py`](../stock_analyzer/constants.py). This is a *curated* subset — the file is the full, authoritative source (and `docs/architecture.md` carries the complete constants table).

| Constant | Value | Governs |
|---|---|---|
| `COMPOSITE_STRONG_BUY` | 75 | Strong Buy boundary |
| `COMPOSITE_BUY` | 65 | Buy / entry / add-to-winner gate |
| `COMPOSITE_HOLD` | 44 | Hold floor (below = Sell zone) |
| `COMPOSITE_SELL` | 30 | Strong Sell floor |
| `COMPOSITE_BUY_FLAT_DAY` | 78 | Grow Today's flat-day **scanner momentum** bar (bull days use 65); not a composite bar — the composite gate stays `COMPOSITE_BUY` |
| `COMPOSITE_WEIGHTS` | BQ .35 / Val .30 / Tech .25 / Sent .10 | Composite pillar weights |
| `SINGLE_NAME_CEILING` | 15% | Hard single-name cap |
| `NET_CAPITAL_POSITION_CAP_PCT` | 25% | New-position cap, % of net capital (F-255) |
| `DAILY_NEW_POSITION_BUDGET_PCT` | 40% | Sum of one day's new-position sizing, % of net capital (F-306) |
| `LEVERAGE_LIMIT_X` | 2.25× | New-buy leverage limit: at or above it no new-position size; under it every size fits in the room under it (G-38 / F-373) |
| `LEVERAGE_LIMIT_DRAWDOWN_X` / `LEVERAGE_GIVEBACK_DRAWDOWN_PCT` / `LEVERAGE_GIVEBACK_LOOKBACK_DAYS` / `LEVERAGE_TIER_ASOF_FALLBACK_SESSIONS` / `LEVERAGE_TIER_MIN_USABLE_ROWS` | 1.75× / −10% / 21 sessions / 1 session / 10 records | The drawdown tier: the new-buy limit all day when the as-of record is at or below −10% under its 21-session high, or when that can't be read (G-38 / F-380) |
| `SINGLE_NAME_TRIM_TRIGGER` | 18% | Soft trim trigger |
| `SECTOR_CEILING` / `SECTOR_ELEVATED` | 35% / 25% | Sector cap / soft warn |
| `GROUP_CEILING` / `GROUP_LINK_LOOKBACK_SESSIONS` | 35% / 5 sessions | Correlated-group cap for buys (no group trim) / how many completed sessions a link keeps two holdings in one group |
| `PORTFOLIO_BETA_TARGET/_ELEVATED/_CEILING` | 1.0 / 1.3 / 1.4 | Portfolio beta bands |
| `RISK_PCT_PER_TRADE` | 1.5% | Risk per trade (sizing) |
| `RR_ENTRY_MIN` | 2.0 | Min entry reward:risk (ENTER_NOW gate; also the redeploy/diversification headline's "genuine entry" bar, which since 2026-10-29 is only called on a readable bull day — otherwise the headline defers to Grow Today) |
| `RR_FAVOURABLE_MIN` / `RR_MARGINAL_MIN` | 2.5 / 2.0 | R:R display bands (✅ ≥ 2.5 / ⚠️ 2.0–2.5 / ❌ below the 2.0 entry minimum), not a gate; the 2.0 floor is `RR_ENTRY_MIN` (owner, 2026-10-23) |
| `ATR_STOP_MULT` / `STOP_TIGHTEN_ATR_MULT` | 2.0 / 1.5 | Stop width / tighten |
| `DETERIORATION_WATCH/TRIM/EXIT_DD_PCT` | 6 / 8 / 12% | Exit ladder drawdown floors |
| `DETERIORATION_EXIT_DOLLAR_LOSS` | $250 | TRIM→EXIT escalation |
| `POSITION_SETTLING_DAYS` | 10 | Settling grace (suppress nudges) |
| `ADD_WINNER_MIN_GAP_PCT` / `_COOLDOWN_DAYS` | 8% / 10 | Add-to-winner gap / cooldown |
| `GROW_MAX_PICKS_BULL/_DEFAULT` | 3 / 1 | New-pick cap (bull / flat; bear = 0) |
| `GROW_TODAY_MAX_FUND_AGE_DAYS` | 2 | New-position data freshness |
| `MARKET_TONE_BULL/BEAR_PCT` | +0.5 / −0.5% | Bull/bear/flat S&P tone |
| `FUNDAMENTALS_GATE_MIN_METRICS` | 1 | Withhold verdict below this |
| `RISK_OFF_TREND_MA` / `RISK_OFF_VIX_LEVEL` | 200d / 25 | Risk-off regime gate |
| `DAY_SHOCK_PCT` | 5% | Day-shock awareness banner |
| `REGIME_CPI_CONTROLLED_MAX` | 2.5% | Rate-cut regime gate ceiling |
| `DATA_XCHECK_PREVCLOSE/LIVE_TOL_PCT` | 0.5% / 3% | Price cross-check tolerances |
| `BUNDLE_CACHE_MAX_AGE_DAYS` | 5 | Max staleness before "Could not load" |
| `MARKET_CALENDAR_LAST_YEAR` | 2028 | ⚠️ extend before 2029 |

## III.2 Glossary

- **Composite** — the 0–100 four-pillar quality+value+technical+sentiment score; the spine of every verdict.
- **Act Today / Grow Today / Review Before Close** — the three daily-brief buckets (urgent defense / offense / non-urgent).
- **Deterioration ladder** — WATCH → TRIM → EXIT, the drawdown-from-peak exit-discipline tiers.
- **Fragility gauge** — how a routine −10% pullback would hit *your* book (exposure, not timing).
- **Regime** — market environment (rate-cut / inflation-fight / recession-fear / …); the FRED 7-signal read is authoritative, the ETF-proxy read is the manual Macro-page version.
- **Gate** — a hard suppression of a recommendation, always shown with a visible banner.
- **Settling grace** — routine management nudges are suppressed on positions held < 10 days.
- **Offline sentinel** — a producer that fails sets its cache to `None`; consumers detect it and don't silently drop a gate.
- **§2B** — the calm-advisor operating posture (medium-term, not day-trading; silence when nothing matters).

## III.3 Where to go deeper

| You want… | Go to |
|---|---|
| The exact wording of any feature (F-ID) | [`docs/requirements.md`](requirements.md) |
| Full scoring model, DB schema, data flow, AI layer | [`docs/architecture.md`](architecture.md) |
| Every threshold + its rationale | [`stock_analyzer/constants.py`](../stock_analyzer/constants.py) |
| The complete constants table | `docs/architecture.md` constants table |
| Dev setup, secrets architecture | [`DEVELOPMENT.md`](../DEVELOPMENT.md) |
| Full feature changelog | [`docs/shipped-log.md`](shipped-log.md) |
| What's automated vs manual testing | [`docs/testing-strategy.md`](testing-strategy.md) |
| Project rules for anyone (incl. Claude) working here | [`CLAUDE.md`](../CLAUDE.md) |

---

*This manual is a synthesis layer. When a feature or threshold changes, the authoritative docs above are updated first; re-sync the affected row here in the same pass so the map never drifts from the territory.*

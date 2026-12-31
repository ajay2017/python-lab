# Architecture Document
## DRISHTA — Beyond Noise
*Personal Portfolio Intelligence App*

**Version:** 2.0  
**Date:** June 2026  
**Status:** Active Development  
**Operating Posture:** Decides, not informs (see §4.0)

---

## 1. Technology Stack

| Layer | Technology | Version | Purpose |
|-------|-----------|---------|---------|
| Runtime | Python | 3.12 | Application language |
| UI Framework | Streamlit | 1.57.0 | Web app rendering and state management |
| UI Framework (serialization) | pyarrow | 24.0.0 | Arrow serialization for Streamlit's `st.dataframe` / `st.data_editor` rendering — pinned (2026-07-12) after an unbounded transitive pyarrow version caused a production SIGSEGV (streamlit's own dependency spec leaves pyarrow unbounded by design) |
| Market Data (primary, history/bundle) | yfinance | 1.3.0 | OHLCV history, company info, news, analyst data |
| Market Data (real-time quotes) | Finnhub (REST, free tier) | — | Real-time US live prices — **primary for the live-price field**; price cross-check |
| Market Data (calendar + profile) | FMP / Financial Modeling Prep (REST, free tier) | `/stable/` | Market-wide earnings calendar and a one-call company-profile refill on sparse-`.info` days (no longer a price / history / bundle failover since 2026-10-27; the free plan serves only sample symbols) |
| HTTP client | requests | ≥2.28.0 | Keyed REST calls to Finnhub / FMP / FRED |
| Data Processing | pandas | ≥2.0.0 | DataFrames, time series, portfolio calculations |
| Charting | Plotly | ≥5.20.0 | Interactive charts (candlestick, bar, pie) |
| Sentiment | vaderSentiment | 3.3.2 | News headline sentiment scoring |
| Database | Supabase (PostgreSQL) | client 2.29.0 | Holdings, watchlist, and trade persistence |
| AI / LLM | Anthropic / OpenAI / Google | Latest | AI Snapshot generation (Home section) + AI Insights (Anthropic-only) |
| Timezone | pytz | ≥2024.1 | All time comparisons use America/New_York (ET) |
| Deployment | Railway Hobby (primary, since 2026-08-15) + Streamlit Community Cloud (dormant fallback) | — | Hosting; both auto-deploy from `main` against the same Supabase DB (§9) |

---

## 2. High-Level Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                    User (Browser)                            │
└────────────────────────┬────────────────────────────────────┘
                         │ HTTPS
┌────────────────────────▼────────────────────────────────────┐
│   Railway Hobby (primary)  /  Streamlit Cloud (fallback)      │
│  ┌───────────────────────────────────────────────────────┐  │
│  │                      app.py                            │  │
│  │  - Page routing (session_state nav_page)               │  │
│  │  - UI rendering for all pages and tabs                 │  │
│  │  - Orchestrates calls to stock_analyzer package        │  │
│  │  - Caches expensive calls with @st.cache_data          │  │
│  └──────────┬───────────────────────────┬─────────────────┘  │
│             │                           │                     │
│  ┌──────────▼───────────┐   ┌──────────▼───────────────┐    │
│  │  stock_analyzer/     │   │  External APIs            │    │
│  │  Python package      │   │                           │    │
│  │  (domain logic)      │   │  Yahoo Finance (yfinance) │    │
│  └──────────────────────┘   │  Supabase (PostgreSQL)    │    │
│                             │  Anthropic / OpenAI /     │    │
│                             │  Google (LLM)             │    │
│                             └───────────────────────────┘    │
└─────────────────────────────────────────────────────────────┘
```

---

## 3. Module Structure

```
python-lab/
├── app.py                          Main application (UI + orchestration)
├── main.py                         Entry point alias
├── cron_runner.py                  Headless cron entry point (GitHub Actions) — dispatch modes: auto / scan / thesis / debrief / monthly / eod
├── requirements.txt                Python dependencies
├── runtime.txt                     Python version (3.12)
├── docs/
│   ├── requirements.md             Functional and non-functional requirements
│   └── architecture.md             This document
└── stock_analyzer/                 Domain logic package
    ├── __init__.py
    ├── constants.py                Single source of truth for all decision thresholds (Phase 2)
    ├── util.py                     Safe-idiom helpers closing audit-found bug classes (offline sentinel preservation, HTML escaping, tz)
    ├── market_time.py              Single source of truth for NY-timezone now()/today() and market calendars
    ├── data.py                     Public market-data API (fetch_* + crosscheck_*); routes through the
    │                               provider layer when DATA_MULTISOURCE_ENABLED, else single-source yfinance
    ├── providers/                  Multi-source market-data layer (failover + price cross-check)
    │   ├── base.py                 DataProvider abstraction, capability flags, canonical schemas
    │   ├── yfinance_provider.py    yfinance adapter (history/bundle/indices/risk-free; live-price failover)
    │   ├── finnhub_provider.py     Finnhub adapter — real-time live prices (live-price PRIMARY) + fetch_news_sentiment (F-74 news-sentiment read)
    │   ├── fmp_provider.py         FMP adapter — earnings calendar + profile refill (price/history/bundle code kept, unused on the free plan)
    │   ├── orchestrator.py         Failover chains (per data type) + price cross-check; PROVIDER_REGISTRY consumer
    │   ├── _util.py                Secret reader (st.secrets→env, section-nesting tolerant) + http helper
    │   └── selftest.py             Offline provider smoke-test (env-var keys)
    ├── indicators.py               Pure technical indicator calculations
    ├── technicals.py               Technical scoring from indicator output
    ├── fundamentals.py             Fundamental scoring — sector-relative benchmarks
    ├── valuation.py                Valuation pillar scoring — Forward P/E (sector-relative), FCF Yield, analyst PT upside/consensus; split out of fundamentals.py to give valuation its own explicit weight in the 4-pillar composite; graceful degradation (absent metrics contribute 0 to both numerator and denominator)
    ├── catalyst_watch.py           Catalyst Watch — forward earnings awareness (pure logic)
    ├── sentiment.py                VADER-based news sentiment scoring
    ├── news_sentiment.py           Finnhub news-sentiment awareness — bullish%/buzz/vs-sector → label + held-position shift alert (pure wrapper over FinnhubProvider.fetch_news_sentiment; F-74)
    ├── scoring.py                  Composite score weights and recommendation tiers
    ├── signal_reconciliation.py    Central authority resolving scanner vs. composite vs. context into one buy/skip verdict (reconcile_signals) — every recommendation surface calls it. Also exposes classify_composite_direction() (F-202, D3): a public wrapper over the private _composite_class(), for callers on held positions where Score/Signal IS the composite (no separate momentum score to reconcile against)
    ├── portfolio.py                Portfolio DataFrame construction; stop integrity gate
    ├── account.py                  Account-level pure calc (net contributed capital, growth, money-weighted/Modified-Dietz return); signed net cash nets margin; daily snapshots compute (F-266) + leverage chart resample (leverage_series_for_chart, compute_account_snapshot)
    ├── margin.py                   Margin maintenance awareness (call distance, capital-basis weight); feeds sizing cap F-255
    ├── capital_vs_margin.py        Capital vs. Margin Analysis (F-267): backward account-value reconstruction from broker go-live + margin cost/benefit verdicts — interest sign-isolation · cash reconstruction · holdings reconstructed forward from trades (fixed 2026-09-11: gross book previously lagged cash by days, producing a real artificial drawdown) · price-lookup fallback chain · gross-book/daily-returns · self-validation (cash hard-gates, gross drift advisory-only) · dual equity curves · margin contribution · break-even rate · drawdown decomposition · projected interest · ~~deleverage scenario~~ (retired 2026-12-23, `1585b2ad`) · regime split · `window_income_events()` (fixed 2026-09-11: the interest headline previously had no date filter and summed pre-go-live events, mismatching the exposure-P&L window it's netted against — see F-267's 4th bug); its income-event inputs are also deduped via `broker_sync.dedupe_income_events()` (F-268 cross-path fix) before reaching this module. 26 pure functions (55 tests), zero I/O, zero policy thresholds
    ├── broker_frame.py             U7: net capital / budget basis cross-checked against Robinhood's positions snapshot (pairing, share diff, tightening-only reconcile, status-line suffix)
    ├── broker_frame_view.py        U7: 💰 Account "🧪 Net capital check" line + detail rows, cash-note helpers, Home drift sizing clause (display only)
    ├── effective_capital.py        U7 C3: the one builder of sizing capital inputs — F-255 net capital and F-306 budget basis = lower of journal and Robinhood (app + cron)
    ├── daily_pnl.py                Positions-scope day-over-day P&L (Tier B): broker-style equity-delta vs persisted daily_snapshots baseline + the day's trades
    ├── risk.py                     ATR stop loss, position sizing, risk metrics
    ├── targets.py                  Price targets, support/resistance, entry zones
    ├── ranking.py                  Cross-portfolio stock ranking (composite score sort)
    ├── comparison.py               2-ticker side-by-side comparison engine + one-line verdict (Compare page)
    ├── reference_data.py           App Settings reference-data layer (sector/discovery universes save/validate/canonicalize logic)
    ├── sector_fit.py               Sector classification for the sector gates: gate_sector() / sector_gate_context() (curated weight, phantom-'Other' guard, label_source curated/translated/provider/none)
    ├── sector_labels.py            canonical_sector(): one sector vocabulary for stored recommendation rows (read-time)
    ├── owner_sectors.py            F-349 (2026-12-19, SectorSetInApp): the owner-set sector map (`owner_sectors` table): frozen Snapshot (owner_map None = couldn't read / {} = read, empty), pure next_snapshot()/apply_write(), process install()/snapshot() + per-run ContextVar pin_for_run()/current_map(), lookup() (curated labels only), mapped_sector(), status() ok/stale_copy/no_copy/not_loaded, fingerprint(), validate_set(), is_fund(). Read by resolve_sector after TICKER_SECTORS. `_GATE_FILES` member
    ├── sector_coverage.py          F-349 (2026-12-19, SectorSetInApp): pure ⑦ classify_held()/check_row() (unknown, never ok, when the owner map wasn't read; a fund is info only), failed_read_notice(), remove_confirm_text(), log_trade_prompt(), weight_preview() (Sector Exposure basis, SECTOR_CEILING clause), write_error_text() and the setter texts. `_GATE_FILES` member
    ├── industry_suggest.py         F-349 (2026-12-19, SectorSetInApp C0): owner-signed Yahoo-industry → curated-sector pre-fill (58 industries; only where every mapped name with that industry sits in one sector, minus 5 owner-exception single names); suggest(). `_GATE_FILES` member
    ├── sector_vocab.py             CURATED_SECTORS + PROVIDER_TO_CURATED, to_curated(): the one provider → curated sector table (resolve_sector, the macro gate, display aliases; F-317)
    ├── macro_sector_gate.py        decide(): macro-event entry gate per sector — unchecked / blocked / clear / unknown (untranslatable label held); banner + hold wording (F-317)
    ├── reference_shelf.py          Shelf-life auditor for hand-maintained reference tables (awareness-only proprioception)
    ├── scanner.py                  Market scanner (curated ~73-ticker universe + Watchlist extension); scan_movers() 1-day-gainer pass
    ├── discovery_universe.py       Broad ~200-name discovery universe (by sector) for movers; discovery_tickers() flatten/dedup
    ├── daily_briefing.py           Daily briefing engine (Act Today / Grow Today + Movers / Review; since F-305 Grow Today owns the scanner picks and adds; 📋 Watchlist's Ready to Enter is a second buy lane sharing the F-306 budget (BuyWindowSplit Part 0, 2026-12-01) — overflow_picks / flat_day_held / unevaluated_leads / adds_paused); structured directives + per-ticker consolidation
    ├── decision_bucket.py          Brief defensive-item bucketing: Act Today vs Monitoring/Awareness split (calm-advisor, pure)
    ├── summary_view.py             🧾 Summary cockpit view-helpers (pure, no Streamlit/DB): book_safety (5-state drift + never-green-without-evidence),
    │                               quote_change_pct (single quote reader), movers_window (today vs last session), top_movers, score_tone (reuses the
    │                               rec bands, invents no cutoffs), weight_bar_pct, position_status_badge, day_direction_counts
    ├── position_lifecycle.py       Held-position state (settling → established → winning; at_risk/exit override) — calm-advisor nudge-cadence gate
    ├── signal_hysteresis.py        Calm-advisor "steady vs yesterday" damper — annotate-only continuity marker (Tier 2C)
    ├── evening_debrief.py          Evening Debrief: PM companion to Today's Brief (plan-vs-reality, today's trades, tomorrow's setup)
    ├── premarket.py                Pre-market intelligence (futures, global markets, movers)
    ├── premarket_stance.py         Pre-Market Stance: AI narrative + Defensive/Neutral/Constructive verdict for the open (cached per day)
    ├── quick_research.py           Ad-hoc ticker research: price / context / position facts under the buy_decision banner (F-354)
    ├── news_intelligence.py        News aggregation and attention flagging
    ├── sentiment_velocity.py       Sentiment trend tracking over time
    ├── macro.py                    Macro indicator fetching
    ├── macro_playbook.py           Macro scenario playbook (flags each position; sizes no sale)
    ├── macro_protect_relay.py      Q8: pure line(answer, action, ...) / relay_playbooks(playbooks, read): each Pre-Event Playbook position line relays 🏠 Act Today's call on that name (sale / watch the close / report-day / no sale) or "No decision", fail closed
    ├── macro_calendar.py           Economic calendar events; affected_sectors() helper
    ├── earnings_advisor.py         Earnings risk and playbook
    ├── perf_advisor.py             Performance attribution and the 📊 Diagnostics cards; each card relays 🏠 Act Today's call through held_sell_relay (F-382), the alpha category picks title, metrics and order only
    ├── held_sell_relay.py          F-382: pure decide(read, ticker, signal, *, breached, breach_caption, breach_timing) -> {state, text, refresh}: Act Today's sell call for one held name (sells / conditional / no_sell / no_decision), fail closed
    ├── risk_advisor.py             Risk flags and advisor recommendations (exact beta impact)
    ├── beta_repair.py              Beta-lever arithmetic (F-274): trim/swap/add dollar-to-target formulas + relief comparison, window-aligned candidate beta (aligned_beta), margin/leverage side-effect (leverage_side_effect — 4-state, never fabricates a direction on unmeasured data), and a rank-never-recommend defensive-candidate classifier (rank_defensive_candidates). Zero I/O, in `_GATE_FILES`. Called from risk_advisor.py's beta rec (trim math) and app.py's Risk Analysis render (leverage disclosure, candidate ranker) — never from home_risk_synthesis.py, since the leverage/reduce-call cross-checks need account-cash access and a downstream cache the producer can't see without circularity
    ├── exit_advisor.py             Exit-discipline + market-risk: deterioration WATCH/TRIM/EXIT ladder, risk-off de-risk overlay, Market-Risk Posture dial (classify_deterioration_tier · risk_off_regime · assess_risk_off_derisk · market_risk_posture — pure logic); also compute_relative_strength() (20-session RS vs SPY, shared by Thesis Red Team + Multi-Agent Debate)
    ├── exit_velocity.py            Exit-signal velocity: detects a held position's WATCH-tier signal accelerating toward TRIM so an alert can fire BEFORE the TRIM threshold is crossed; pure, consumes the already-loaded `exit_signals` DataFrame; silently returns None for <2 days of WATCH history
    ├── debate_agent.py             Multi-Agent Debate Agent (F-197): build_entry_corpus (Phase 1) + build_exit_corpus (Phase 2, D2) + run_debate — 5-Haiku sequential Bull/Bear/Judge debate; entry mode on Grow Today candidates, exit mode ("Challenge This Exit") on deterioration TRIM/EXIT cards; round prompts branch on debate_type; debate_cache table; awareness-only, never gates
    ├── structural_scanner.py       Structural Vulnerability Scanner Phase 1 (F-198): blast_radius() (single-factor beta cascade estimate, reuses portfolio_intelligence.py's risk_budget/correlation_clusters as inputs) + generate_structural_narrative() (1 Haiku call/day); structural_scan_cache table; awareness-only, never gates. detect_new_clusters() (Phase 2, Home's Structural alert banner) now has a no-except `_strict` core, called directly by cluster_add_gate.py so a crash there reads as "couldn't check," not "checked clean" — the original public function's try/except wrapper is unchanged
    ├── pair_add_gate.py           G-26 (F-289, 2026-10-08): pure add_block_map()/describe_reason()/split_scan_liftable() — suppresses Grow Today's add-to-winner for BOTH held endpoints of a STANDING danger-tier correlated pair, independent of whether a PAIR_RISK trim card exists. Branches on the pair's own `level == "danger"`, never `corr >= 0.80` (diversification_score rounds `corr` to 2dp but classifies `level` from the unrounded value, so a 0.799 pair stores as 0.80 yet is warning-tier). Offline is detected from an EMPTY corr_df, never from `risk_pairs == []` — home_risk_synthesis's except branch produces both. Checked BEFORE G-25; no acknowledge/override (a Structural Scan does not lift it, nor does trimming the weaker name). Each partner carries a `trim_call` of `named`/`withheld`/`not_named`/`unknown` (precedence unknown > named > withheld > not_named); `withheld` (2026-10-12, audit A-H2, F-297) means a `PAIR_RISK_WITHHELD` rec exists for the pair — the trim was withheld on a thin/unknown sample, the pause still applies. Three-state (None/{}/populated); reuses CORR_DANGER_PAIRS_THRESHOLD, zero new constants. `_GATE_FILES` member — cross-feature coordination. Full design: docs/plans/pair-add-gate.md
    ├── pillar_availability.py      F-304 (2026-10-15): verdict_basis() — the ONE decision of whether a bundle's composite may carry a verdict (equity / etf / withheld); unmeasured_pillars() + shared wording helpers. `_GATE_FILES` member
    ├── hold_reasons.py             F-305 (2026-10-15): pure reason_text() for names held back by pacing (pick_cap / sector_slot / mover_cap) + Grow Today disclosure headers; numbers interpolated from constants; the daily new-position budget will add its codes here
    ├── overflow_rows.py            F-305 (2026-10-15): pure build_overflow_rec_rows() — `overflow_pick` recommendations rows (hold_reason, trusted composite, no sizing) for the app and the cron, saved in their own call
    ├── group_cap.py                ClusterWeightUncapped C1 (2026-12-20, `docs/plans/cluster-weight-b-c.md`; not wired until C2): pure session_ends()/read()/decide()/apply_to_grow()/signature() and the card texts — the correlated-group cap (`GROUP_CEILING`, buys only). Groups = connected components of the links seen in the last `GROUP_LINK_LOOKBACK_SESSIONS` sessions' windows (bars before today's ET date); each group carries a weight lo (strict sum, None never 0) and a worst case hi. While a held name can't be measured (too young, or its price didn't move) it could link any groups into one, so hi is the whole book (no buy decision except firm holds); a held name whose prices didn't load makes the read unread. Decisions clear / held (G-39 / G-39g) / no decision (the worst case could reach the cap) / unread (the read couldn't run: every buy held). `_GATE_FILES` member
    ├── cluster_watch.py            F-348, rewritten 2026-12-20 (ClusterWeightUncapped C4a): pure group_line(read) renders the correlated-group cap's decision from a `group_cap.read` dict (the read Home publishes in `_group_cap_cache`; 🏠 Home ⚠️ Notices line and the 🧩 Intelligence → 🕸 Correlation Clusters tab, verdict first): unread / not applicable / a holding not yet measurable (no buy or add decision; firm groups stay held) / no group / top group weight unknown / at or above GROUP_CEILING (adds and buys moving with it held) / under it (adds not held; a new buy is held when the holdings it moves with together reach the cap). pair_line(t1, t2, view) (C4c, 2026-12-21): the 📡 Signals PAIR_RISK card and 🔗 Risk Analysis correlated pairs state "No trim on this pair" and then each name's add pause TODAY from Home's `_corr_add_blocks_cache` (add_blocks_cache_entry / add_blocks_from_cache: day + epoch, else "open 🏠 Home first"): paused by the standing pair (G-26) or a new link (G-25), paused until measurable (thin), held until the correlation check can run (a None map), or not paused by correlation. tab_no_cluster_text(read): replaces the tab's "No correlated clusters detected" when the group cap's 5-session read still has a group. Never raises; no gate of its own. The F-348 largest_cluster_read / cluster_read_text are retired. `_GATE_FILES` member
    ├── cluster_add_gate.py         G-25 (F-218a, 2026-10-06): pure baseline_signature()/resolve_new_clusters()/add_block_map() — suppresses Grow Today's add-to-winner suggestion for held tickers at a newly-formed correlation pair's endpoints, since the owner's last acknowledged 🧬 Structural Scan. Three-state (None/[]/populated) throughout; reuses CORR_HIGH_PAIRS_THRESHOLD, zero new constants. `baseline_write_allowed(corr_unchecked, corr_coverage)` (2026-10-12, audit A-H1, F-296) = `portfolio.correlation_claim_verified` — a 🧬 Structural Scan may be run and saved as G-25's baseline only off a fully-measured matrix, so a thin-sample scan can never "acknowledge" spurious pairs. `_GATE_FILES` member — cross-feature coordination (Home/Intelligence correlation signal gating a Grow Today recommendation). Full design: docs/plans/cluster-add-gate.md
    ├── thesis_cluster.py           Hidden Same-Bet Detector (F-199, D1): build_thesis_corpus() (held tickers' saved BUY theses) + generate_thesis_clusters() (1 Haiku call/day, two-layer fabrication guard — ticker + evidence-quote verification) + classify_clusters() (pure Python, zero LLM, vs portfolio_intelligence.correlation_clusters() — unverified/possible/confirmed); thesis_cluster_cache table; awareness-only, never gates
    ├── missed_opportunity.py       Missed-Opportunity Pattern (F-201, O1): build_missed_opportunity_corpus() (recommendations_history.distinct_missed() enriched with sector/price_band/composite_band) + generate_missed_opportunity_patterns() (1 Haiku call/day, two-layer guard — ticker + predicate verification against closed categorical fields) + pattern_outcome_mix() (pure Python, win/loss/flat mix per pattern); missed_opportunity_cache table; descriptive not causal, awareness-only, never gates
    ├── regime_stress.py            Regime-Aware Adversarial Stress Testing Phase 1 (F-200): build_regime_scenario_inputs + generate_regime_scenario — composes structural_scanner.blast_radius() + macro_calendar's FRED regime detector + cross_asset's USD signal into 1 Haiku call/day naming the compound scenario most likely to hurt this portfolio; regime_scenario_cache table; zero new quant modeling; awareness-only, never gates
    ├── portfolio_intelligence.py    🧩 Portfolio Intelligence page panels (correlation clustering, risk-budget, factor tilt, regime fit); awareness-only lenses on multi-source data
    ├── portfolio_health.py         Portfolio Construction Health Score (5 sub-scores: concentration/balance/diversification/factor/signal → grade A–F)
    ├── health_decisions.py         F-384: 🏆 Health's improvement lines relay the app's decisions (beta, correlation, score sales, sector spread 'no rule'); withheld on a changed book
    ├── concentration.py            Concentration & sizing discipline: single-name ceiling enforcement + high-beta cluster awareness (pure logic)
    ├── cross_asset.py              Cross-Asset Pulse — 7-signal macro stress (credit/VIX-term/dollar/copper/3m10y/WTI-ROC/10Y-yield-move → 0–7 stress score; awareness-only, Risk tab + Brief one-liner; F-09c)
    ├── watchlist_advisor.py        Watchlist analysis with ENTER_NOW portfolio-risk gate
    ├── trade_analytics.py          Trade history analytics
    ├── trade_review.py             Trade Review: behavioural retrospective (app-followed vs deviated trades, panic-day reactivity, per-trade outcome vs SPY)
    ├── report_date_once.py         Batch W1 (2026-12-18, ReportDayAhead residual): prints a report date once where the report-window phrase already carries it (`playbook_when` for the 🔔 Playbook header, `brief_headline` for the Brief's earnings headlines, also in the 08:00 email); pure, wording only
    ├── track_record_edge.py        Batch M1 C2 (2026-12-15, TrackRecordAlphaAdvice): whether 🪞 Track Record's judgment-vs-app finding advises at all (BUY win-rate gap >= `TRACK_RECORD_MIN_EDGE_PP` and Fisher's exact test at `TRACK_RECORD_EDGE_CONFIDENCE`); pure (gate file)
    ├── trades.py                   Trade-record helpers (realised PnL, performance stats)
    ├── tax_advisor.py              Tax-lot analysis; HARVEST subordinated to investment view
    ├── tax_report.py               📄 Reports Tax Report (F-276): FIFO closed-lot realized ST/LT gains + reconciliation + wash-sale flags
    ├── performance_review.py       📄 Reports Performance Review (F-276b): period-scoped synthesis of rec/gate/trade/leverage/risk readouts, never a second computation
    ├── period_attribution.py       📄 Reports "where the money went" engine (F-276c): exact period reconciliation (net-equity change = position legs + flows + income + unexplained), leverage section, trust strip, exports — pure, not a gate file
    ├── period_inputs.py            The ONE input assembly for that engine (load_engine_inputs / compute_period_core / spy_closes_by_date), shared by Reports, the Debrief's Generate Now and the Sunday cron so they cannot diverge; db passed in, None-on-failure per read
    ├── rebalancer.py               Portfolio drift (A4 C3a-iii, F-371: sizes no sale; each row over target, above the 18% trigger or sold by Act Today relays `single_name_decision.decide`); add rows cross-check news + risk / reduce holds + Grow Today's verdict
    ├── stress_test.py              Macro stress scenario modelling
    ├── attribution_readiness.py    E2 alpha-attribution data-readiness audit (F-247): distinct-snapshot-date coverage vs NYSE sessions, gaps, concentration, turnover — measurement only, no thresholds
    ├── forward_sim.py              Forward Portfolio Simulator (F-245): replays the app's OWN rules (ratcheted stop, deterioration ladder, risk-off overlay) against a shocked book — read-only diagnostic
    ├── split_detector.py           Stock split detection and adjustment
    ├── split_basis.py              B3 (2026-12-14): is a Yahoo split already in the journal? `by_ticker` replays the journal as `db.recalculate_from_trades` (start, agreeing SPLIT-row ratio, shares); `pending` = the splits still to apply (ratio rule, date-rule fallback, lookback-window fallback); `apply_guard` = Apply Adjustment's refusals and broker tick; pure (gate file)
    ├── news_card_text.py           B2 C1 (2026-12-14): pure text for the Brief's news / watch cards. `stop_fact` (the stop in force from port_df Stop / Gap to Stop (%) / Stop Type, never tightening advice, #28), `directive` (lead + stop fact + thesis tail; pre-mortem names point at the 🎯 card), `point_to_stop_card` (critical-news card → same-name TIGHTEN_ONLY / TRIM_AND_TIGHTEN 📍 card), `det_watch_line` / `det_watch_payload` (the hidden deterioration Watch on the news card: trigger line + `det_watch` key, a `decision_bucket._NEWS_ONLY_KEYS` member so it never reaches a TRIM card; `exit_signal_capture.watch_payloads` records it), `det_news_note` / `without_note` (headline folded onto a deterioration Watch: `det_news_headline` / `det_news_compound` / `det_news_n_negative` / `det_news_window_label` / `det_news_note`). `_SYNTH_SCHEMA_VER` 66. Gate file
    ├── macro_affected.py           B2 C2 (2026-12-14): the macro cards' "Affected" text builders (moved from daily_briefing: `affected_text`, `left_out_clause`, `act_why`, `review_headline`) shared by the build and 🏠 Home's view, plus `refresh_after_recovery`: when a stop breach resolves live, `act_today_view` re-lists the names the build dropped (`_affected_dropped`) that no remaining Act sale covers, and rewrites the pre-event trim's "Not T: …" line (`macro_trim_target.recovered_sentence`) or the all-covered Watch (`all_covered_after_recovery_why`) from the stored `_macro_why_base` / `_macro_skipped` / `_macro_beside` / `_macro_all_covered` keys. Wording only: the trim is never re-picked mid-day (owner 2026-11-26). `_SYNTH_SCHEMA_VER` 67. Gate file
    ├── decision_journal.py         Signal-vs-override pattern analysis
    ├── decision_context.py         Decision-context capture (Concept E) — freezes state at interactive BUY/SELL write as schema-versioned JSON blob
    ├── decision_quality.py         Decision Quality retrospective analytics (monthly/quarterly grades, prep-tier classification)
    ├── behavioral_fingerprint.py   Behavioral Fingerprint — Concept A (F-193), My Edge 4th tab: observation-only, sample-gated statistics over the SAME recommendations/trades substrate as recommendations_history.py/decision_quality.py (never a parallel logger); buy-side only for v1; every pattern function returns None below its min_n floor rather than present a directional finding at small N
    ├── predictive_analytics.py     Predictive Analytics — signal calibration helpers (Option A); pure functions over recommendations_history.compute_outcomes() output; lazily called from the "📊 Predictive Analytics" page (F-178)
    ├── broker_import.py            Robinhood statement import (F-87): parse_robinhood_csv (pure — normalises Buy/Sell, surfaces invalid rows) + classify_against_existing (content-match dedup: exact same-day + date-agnostic, so hand-logged trades don't double-count); UI in Trade Journal reuses save_trade/recalculate_from_trades
    ├── broker_screenshot.py        Robinhood History text parser (pure — parses pasted trade text into structured records)
    ├── recommendations_history.py  Retrospective scorecard (rule-based, no LLM): acted/missed outcomes graded on alpha, by-band/by-verdict rollups, distinct-ticker signal_flow + report_viz_snapshot (drives 📜 Recommendations History + the F-4 monthly visuals)
    ├── self_track_record.py        Self Track Record (🎯 Summary) — classifies BUYs as app_aligned / gate_held / self_in_scope / self_out_of_scope / coverage_limited for user-vs-engine grade (gate_held since 2026-12-17, F-344)
    ├── gate_held_buys.py           TrendHeldBuys (F-344): pure matcher of a BUY to binding gate-hold ledger rows (gate_suppressions); every gate id in exactly one set (held-call / sell-side / owner-caused G-24 / no-ticker); Watchlist rows only for a name flat at day start, add-lane rows only for a name held; read by self_track_record, debrief_unprompted, evening_debrief, recommendations_history and the Log Trade caption; None = ledger unreadable
    ├── protective_track_record.py  Defense facet of 🎯 Engine Track Record (F-229 Phase 2) — grades EXIT/TRIM protective signals on sign-flipped alpha (underperform = right)
    ├── investor_mirror.py          Conviction Alignment + Behavioral Bias analytics (F-194) — Spearman rank correlation, orphan/overexposure/overhang patterns
    ├── personalized_discovery.py   Personalized Discovery badge — flags Grow Today picks resembling realized winning trades (winner-profile match)
    ├── trade_time.py              Re-anchor imported trades to ET time (fixes midnight-UTC mis-dating on import sources)
    ├── trade_day.py               Batch M1 C3 (2026-12-15, UtcDateTradedAtReaders): `et_day`, the ET calendar day of a trade for read-time analytics readers (pure date / bare "YYYY-MM-DD" kept, else `trade_time.et_trade_date`); pure
    ├── thesis_advisor.py           AI Intelligence F-1 review (per-holding thesis → INTACT/WEAKENING/BROKEN, thesis_reviews table; F-154a Phase 2: also ingests saved analyst_coverage as citable CONTEXT — never upgrades a verdict) + F-5 authoring (draft_thesis: editable candidate thesis at BUY → trades.user_thesis / thesis_source)
    ├── thesis_card.py              🧵 Thesis consolidation page — pure assembly logic (F-285) that reads thesis, F-1 review, red-team erosion, multi-agent debate, analyst coverage, and pre-mortem from five already-shipped features and arranges them into a single per-ticker card with provenance tagging (5 tags: fact/derived/analyst_opinion/ai_inference/user_authored) and explicit unavailability reasons for each missing section; zero Streamlit/DB/LLM calls. **Chunk A (consolidation page)** SHIPPED 2026-09-29. **Chunk B (evidence-snapshot capture at F-1 review sites)** SHIPPED 2026-09-29 — populated at both interactive (app.py positions tab) and batch (cron thesis lane) F-1 write paths via `build_snapshot()`, capturing evidence bundle, composite, erosion verdict, analyst coverage, PT-cut signal (interactive only), and market regime (interactive only) into a jsonb column `evidence_snapshot` on `thesis_reviews`. **Chunk C (change-detection diffs)** SHIPPED 2026-09-29 — `thesis_advisor.diff_snapshots()` compares the two most recent evidence snapshots and returns six independent material-change rules: composite band crossing or same-band move ≥ `THESIS_DELTA_COMPOSITE_PTS`, erosion label change or same-label move ≥ `THESIS_DELTA_EROSION_PTS`, newly-crossed analyst PT-cut past `PT_TARGET_CUT_WARN_PCT`, newly-saved analyst coverage, market-tone/regime change, or F-1 verdict change (INTACT/WEAKENING/BROKEN). The panel shows three distinct states: insufficient history, no material change, or material-change bullets. Unit-conversion bug fixed pre-ship (PT cut comparison was using fraction not percentage-points conversion). No baseline returns empty result. None→real or real→None field transitions are not-comparable and never fabricate a delta. Awareness only; never gates.
    ├── debrief_advisor.py          AI Intelligence F-3: weekly portfolio debrief — 3 model-written sections + the app's standing sell decisions (debrief_standing, F-387) + Sunday email (weekly_debriefs table); numbers from period_attribution via period_inputs since 2026-10-20 (METRICS_VERSION 2); entry-signal bullets written by debrief_entry_calls since 2026-11-18
    ├── debrief_standing.py         Batch 1b C2a (2026-12-26, F-387): the weekly debrief's section 4 "Standing sell decisions" (stop at the week's last session vs its close, the cron-written tier, the de-risk trim, "No decision" per unread input, a scoped all-clear) and the Patterns verdict relayed from `track_record_edge.judgment_vs_app`; `load_inputs` is the only I/O; never raises (gate file)
    ├── debrief_entry_calls.py      Weekly debrief entry calls (F-152b): acted / not acted / still open / not judged, carried over by name, follow-through share, recs lookback, app-written bullets, older-rule caption (gate file)
    ├── entry_call_action.py        The shared "acted on an entry call" rule (BUY within ENTRY_CALL_ACTION_WINDOW_TRADING_DAYS sessions, period cut-off, still open, unknown when unreadable); weekly from C3, monthly from C4 (gate file)
    ├── intelligence_report.py      AI Intelligence F-4: monthly retrospective — Q0 entry-quality + Q1 signal-discipline; build_report_package + frozen viz_json snapshot (monthly_reports table); entry calls judged by monthly_entry_calls since C4 (2026-11-18)
    ├── monthly_entry_calls.py      Monthly Decision Review entry calls (F-153c): bought / skipped / still open / not judged with the cut-off at the period end, engine figures at the call-day price vs the owner's at the fill, app-written still-open bullets, rule note + older-rule caption (gate file)
    ├── analyst_intel.py            Analyst Coverage F-6/F-154: extract_report (paste → list[dict], one record PER covered stock — multi-stock roundups never merge; Sonnet, offline→None) + derive_consensus (pure-Python avg/high/low PT + consensus label); awareness-only, analyst_coverage table
    ├── earnings_intel.py           Earnings Intelligence Phases 1 & 2 (F-174): extracts structured earnings data from raw CNBC Pro/broker article text via LLM, same idiom as analyst_intel.py — strictly additive (every public function returns None on any failure), zero-hallucination (LLM extracts only atomic stated facts, aggregates/posture computed in Python)
    ├── analyst_targets.py          Analyst consensus PT cut detection (F-169 Phase 2) — firms keeping rating unchanged but cutting PT are structurally invisible to action-only alerts
    ├── thesis_red_team.py          Thesis Red Team Agent (F-198+F-199, Concept I) — quantitative erosion score + Haiku counter-evidence narrative + Pre-Mortem loop
    ├── portfolio_thesis.py         State of the Portfolio standing thesis (F-232) — weekly stability ledger (no LLM, pure composition of existing computed values)
    ├── thesis_cluster.py           Hidden Same-Bet Detector (F-199, D1) — clusters held tickers' saved theses by common underlying bets, pure + LLM-fabrication guarded
    ├── judgment_opinion.py         Judgment-layer opinion schema (Phase 0) — common shape for all witness subsystems + PROTECTIVE_DIMENSIONS set
    ├── judgment_grading.py         Judgment-layer grading harness (Phase 2 "The Judge") — grades individual witnesses vs realized outcomes
    ├── judgment_synthesis.py       Judgment-layer synthesis (Phase 1) — reconciles opinion list into per-ticker + portfolio posture, evidence-weighted (Phase 3)
    ├── ticker_history.py           Prior Trades F-237: per-ticker round-trip reconstruction from the trade journal — build_ticker_history (0→held→0 episodes, weighted-avg cost mirroring db.recalculate_from_trades incl. SPLIT-overwrites-state — with one deliberate divergence: a SPLIT with NO open episode is skipped rather than seeding state, since there's no round trip to attribute it to, so a later SELL becomes an orphan_sell here where db computes a basis. A SPLIT INSIDE an open episode rescales that episode's legs onto the post-split basis (shares×f, price÷f) or realized_pct is wrong by the split factor; each SELL's dollar P&L is frozen at append time so a recomputed leg isn't rescaled with the per-share figures. Realized P&L summed from the STORED SELL realized_pnl so it can't disagree with Portfolio; orphan-SELL / split-in-window / oversell warnings; None on offline vs [] on never-traded — but note db.load_trades returns an empty DataFrame on read failure, so the None sentinel is unreachable through that producer and the consumer must treat an empty journal as indeterminate) + build_pnl_series (per-episode P&L% vs running basis + "had you held" ghost after the last exit); `_build_journal` also reads `situational_category` (F-257, BUY-only) off the opening row for F-237e's tab badge; pure, awareness-only, never gates
    ├── ticker_liveness.py          Weekly ticker-liveness sweep for hand-maintained rosters — answers which curated roster tickers have stopped trading (F-241, maintenance cron)
    ├── bundle_loader.py            Shared market-data bundle loader (load_all) — the app AND the headless cron load through the SAME path
    ├── snaptrade_client.py         Thin wrapper over SnapTrade SDK (personal-key mode, F-244); returns None on any failure (offline sentinel)
    ├── broker_sync.py              SnapTrade broker-sync transform/decision logic (pure) — diff_positions, map_balances, classify_transactions, annotate_pending, parse_robinhood_csv_income (F-268 CSV importer for SnapTrade/Robinhood gap)
    ├── home_risk_synthesis.py      Home's correlation/diversification + risk-metrics producers (extracted from app.py, F-260 Phase 3)
    ├── coord_freshness.py          Freshness bookkeeping for portfolio-dependent coordination caches (F-260 Phase 1)
    ├── outage_gate.py              DB-outage render gate (extracted decision logic, F-243) — allowlist application, scope branching, message text
    ├── write_guards.py             Pure write-path decisions applied by db.py (2026-10-14): `snapshot_sweep_keep` (a daily_snapshots sweep never deletes a held-but-unpriced ticker) and `split_non_trading_rows` (save_recommendations / save_gate_suppressions / save_exit_signals_batch drop weekend/holiday-dated rows; all-dropped reads as attempted=0, never a failed write)
    ├── act_today_view.py           Single source of truth for the Act Today count every surface reads (Home badge/chip/pointer, Summary). Owns offline-vs-clear: a crashed Daily Brief build is replaced by `offline_brief_stub()` (carries an explicit offline marker), `act_today_view()` reads a marked brief as "offline" REGARDLESS of `_daily_brief_offline` (audit B-H2, 2026-10-12 — Brief Lock had been freezing a crashed Brief into a day-long false "Nothing to act on today"). Lock Setup was retired 2026-11-28 (`37719195`, LockBreach): `brief_lock_allowed()` / `locked_snapshot_servable()` were removed, the offline marker stays. `_GATE_FILES` member
    ├── breach_recovery.py          What a RECOVERED stop breach restores (BriefBreachRestore, 2026-11-26): `alternates_for` keeps a breached name's cards from the build's counterfactual pass (`breach_alternates`), `augment` splices them into `act_today_view` for a ticker whose breach it demoted, plus the restored tag / Resolved line / Summary caption texts. Pure. `_GATE_FILES` member
    ├── act_trim_fold.py            BriefSkipSizeBlind B-C1/B-C2 (2026-11-26): `fold(items, act_today, extra_candidates)` settles a partial reduce's tagged same-name Review trims (profit-lock, earnings-week, weak-large, the deterioration floor under a Sell) into the Act card's `min_trim` (largest by shares; ties lock, weak-large, earnings, floor) and returns the Review list as it was; `act_item_for`, `apply_payload`, `strip_carriers`, `shows_journal_context`. Pure. `_GATE_FILES` member
    ├── trim_landing.py             R4 C8 (2026-12-06, WeakTrimTargetPct): where a whole-share trim lands. `landing_weight(shares, weight_pct, n_sell)` = weight·(s−n)/s on the pre-trade book `trim_sizing.shares_to_trim` sizes against; `move_parts` / `move_text` decide the card text ("12.4% → ≈9.3% (target 8.0%)", or "12.4% → 8.0%" when the landing shows the target's 0.1 or is unknown). Used by app.py `_fmt_action` (TRIM_TO_TARGET), `act_trim_fold._move_text` and the 📡 Signals trim. Pure; no thresholds.
    ├── tuneup_cover.py             BriefSkipSizeBlind B-C3 (2026-11-26): `reconcile_trim_drivers(cards, view_cover)` settles the 🔧 Tune-up beta / Sharpe cards on Home against the Act Today view's sell cover (covered beta: dropped + 🔧 note; partial / unknown: kept + `act_cover_note`; exit-covered chips removed; all-exited Sharpe: dropped + note; view None: unchanged). Pure. `_GATE_FILES` member
    ├── tuneup_decision.py          TuneupSellNotDecided A4 C1 (2026-12-22, F-363): `decide(view, subject=, risk_off_unchecked=, unread=, risk_off_done=, risk_off_held=)` picks what the 🔧 Tune-up / 🔗 Risk Analysis beta card states today (unread / risk_off / unchecked / act_sells_subject / no_trim; a failed read is never "no trim"); `beta_card_view` builds the card strings (measure, drivers, the G-01 hold line, the called line); `strip_beta_sale` blanks the beta sale before the settlers. Pure. `_GATE_FILES` member
    ├── risk_card_decision.py       TuneupSellNotDecided A4 C2 (2026-12-22, F-364): the decision line each 🔧 Tune-up / 🔗 Risk Analysis Sharpe / volatility / drawdown / tail-risk card and OK card states today (`decide_card` / `decide_cards`: unread / unchecked / act_sells / no_sale / no_rule, read from the Act Today cover; never a sale), `settle_sharpe_hold` (the G-01 hold line only when the Brief's Sharpe card names the same holdings), `banner_view` (the Risk Analysis banner), the tile bands and tooltips from `constants.py`. Pure; in `_GATE_FILES`.
    ├── concentration_trim.py       TuneupSellNotDecided A4 C3b-1 (2026-12-22, F-366): `decide(weight_pct, shares, earnings_days)` -> unread / in_window / none / trim / subshare (strictly above `SINGLE_NAME_TRIM_TRIGGER`, trim to `SINGLE_NAME_CEILING` on the pre-trade gross book, outside `trim_sizing.in_earnings_window`); `review_items(...)` builds the Brief's Review `TRIM_TO_TARGET` cards (reason_key "concentration"); also read by `rec_events_capture` (conc_trim) and `single_name_decision`
    ├── single_name_decision.py     TuneupSellNotDecided A4 C3a-i (2026-12-22, F-368): `decide(...)` / `decide_card(...)` = the one line the 🔧 Tune-up / 🔗 Risk Analysis single-name card states (unread / unchecked / act_sells / conditional / subshare / in_window / none; fail-closed mismatch when the shared rule says a trim is due but Act Today has none); `strip_sale` / `restore_deferred`; never a sale
    ├── signals_card_decision.py    TuneupSellNotDecided A4 C3a-ii (2026-12-22, F-369): `decide(act, cover, *, conditional, watch_close, unread)` = the one decision a 📡 Signals trim / bearish-signal card states (trim → `single_name_decision.decide`; review → stale / unchecked / Act Today's sale / report-day or watch-the-close "No sell yet" / "No sell today") plus its "📒 Sell per Act Today" button from the same cover entry; pure, never raises
    ├── sell_signal_trim.py         SellSignalEitherOr (2026-12-22, F-370): `decide(ticker, row, view_entry, ctx, now_et)` -> exit / trim / rest / done / done_unknown / subshare / unread_count (Strong Sell in the earnings window = sell all; Sell in it = `EARNINGS_WEAK_TRIM_PCT`; else `SELL_SIGNAL_TRIM_PCT`; netted since the last material buy via `fixed_trim_pace`); `build_card`, `fold_conditional` (a conditional-only leg onto a same-name deterioration TRIM, k − d), `playbook_relay`, `done_text`, `read_view` (clock falls back to `market_time.now_et()`), `memo_term`; pure, never raises
    ├── act_today_pointer.py        RETIRED 2026-11-19 (home dock C1c): module deleted with Home's Act Today pointer (F-218c)
    ├── home_notices.py             Home's ⚠️ Alerts one-line notices summary (Home redesign P1) — `summarize_notices()` rolls up what each Alerts fill site actually rendered; never reads a cache itself, and `None` means nothing fired, never an all-clear
    ├── sold_today.py               Which tickers were SOLD on a given ET trading day — the one shared rule read by `daily_briefing`'s new-pick / add-to-winner block, 📋 Watchlist's ENTER NOW card and the cron's Ready-to-Enter email, so a just-exited name can't resurface as a BUY the same day
    ├── etf_candidates.py           ETF new-pick eligibility (F-288, ETF Phase 2b) — `resolve_etf_candidates` (registry + held book; same-index group screen-out D-G), `etf_newpick_eligible` (ordered checks; unknown AUM fails CLOSED, D-A), `etf_macro_block_reason` (any imminent HIGH macro event blocks, decided on set membership, D-M). `_GATE_FILES` member
    ├── etf_scoring.py              ETF/fund composite scoring (ETF Phase 2) — a held ETF's verdict without the equity-only business-quality/valuation pillars; see its own section below. `_GATE_FILES` member
    ├── asset_type.py               Asset-type vocabulary (`stock` / `etf`) — the ONE definition data/bundle_loader/broker_sync/db read (ETF Phase 1); enum labels, not thresholds
    ├── risk_metric_history.py      Portfolio risk-metric history (Recommendation Outcomes Phase 1a) — `build_portfolio_risk_snapshot` turns the EOD run's port_df/port_risk/held_data into one `portfolio_risk_snapshots` row; NULL-preserving, and withholds unverified correlation readings (F-292). `_GATE_FILES` member
    ├── rec_events_capture.py       rec_events capture half (Recommendation Outcomes Phase 1b) — six generators, one per rec_type (rebal_trim / conc_trim (A4 C3b-2, 2026-12-22) / beta_trim (retired 2026-12-22) / diversify_add / single_name_concentration (retired 2026-12-22) / sector_concentration), run once per EOD; pure, prices injected
    ├── rec_events_readout.py       rec_events readout half — did those trims/ADDs move the metric they were computed against, and were they acted on; pure, dependencies injected
    ├── concentration_band.py       F-383 (2026-12-25, RiskAdvisorElevatedVsRoom): pure sector / single-name band (UNDER / AT_CAP / TRIM from SECTOR_CEILING, SECTOR_TRIM_TRIGGER, SINGLE_NAME_CEILING, SINGLE_NAME_TRIM_TRIGGER), raw_sector_pcts() (raw market-value share, the basis G-16, the Risk Advisor, rec_events capture and sector_fit read), pct_text() (floored to 1 dp). `_GATE_FILES` member
    ├── sector_no_trim.py           F-383: is_no_trim(), card_line() (the Risk Analysis 'No Sector Trim' / 'Buys Held, No Trim' card's line, withheld on a changed / unread / offline Act Today read or an unpriced holding), journal_lines() (Trade Journal size lines), health_line() (🏆 Health's concentration decision). `_GATE_FILES` member
    ├── equity_drawdown.py          Flow-adjusted account equity (LeverageLimits C0, 2026-12-24): the deposit / withdrawal parser and `flow_adjusted_equity_series`, moved unchanged out of the retired `leverage_giveback.py` (deleted in C0). C4 adds the drawdown read for the leverage limit's drawdown tier; never imports `margin`
    ├── cash_activity.py            💰 Account → Cash Activity display helpers — keeps charges and credits apart and signed; awareness only, never feeds account_flows / Modified Dietz / a gate
    ├── trade_economics.py          Trade-level dollar economics — turns an already-decided entry/stop/reward:risk into plain dollars-and-percent arithmetic; display only, deliberately NOT in `risk.py`
    ├── data_maintenance.py         Database maintenance / data-quality checks (F-235 ⑦, detection only) — orphaned / duplicate rows, stuck states, the impossible-states audit (check 6) and held tickers with no curated sector (check 7); see its own section below
    ├── impossible_states.py        Impossible-states audit baseline + regression decision (`classify`) for data_maintenance check 6 — zero / frozen / accruing per Q0 check id, 2026-10-14 baseline; pure
    ├── llm.py                      The one Anthropic call path: role → model registry, request builder per model profile, reply parser (`LLMResult`), key lookup; every Claude call goes through `complete()`. `_GATE_FILES` member
    ├── llm_settings.py             The App Settings model choice for the editable roles (fast / deep / extract): validated, hash-checked `llm_models` reference row, process snapshot `complete` consults, save rules. `_GATE_FILES` member
    ├── ai_models_settings.py       Decisions behind ⚙️ App Settings → 🤖 AI models (F-313): Test role's production-shaped requests, Test-before-Save, effort options, history lines. `_GATE_FILES` member
    ├── ai_models_view.py           Decisions behind 🩺 System Trust → 🤖 AI models: one row per role (model, source, key access, notes); pure
    ├── llm_usage.py                Process-level per-role tally of `llm.complete` results (calls, errors, fallbacks, tokens) for System Trust; never read by a decision
    ├── ai_provider.py              Shared multi-provider LLM registry + dispatch, used by 🔎 Portfolio Investigator only (its Claude branch calls `llm.complete`)
    ├── investigator.py             🔎 Portfolio Investigator (F-275) — multi-step LLM orchestration over a FIXED, already-reviewed toolbox of pure functions; redlines enforced in code
    ├── ticker_resolver.py          Company-name → ticker resolution for free-text lookups (Home's Research a Stock box) via yfinance Search; never consulted for input that already looks like a ticker, never raises
    ├── act_today_precedence.py     Held-position banner precedence for add-to-existing flow (stop-breach > reduce call > plain held)
    ├── score_label.py              Suppression-card score wording: a new pick's scanner score reads "momentum N" (plus "composite N" when trusted), a held add keeps "Score N" (its composite); display only
    ├── grow_dropoff.py             Grow Today transparency helpers (firmness badge, drop-off trace; pure logic)
    ├── premortem_advisor.py        Pre-Mortem Protocol (Concept C) — position-specific counterargument + falsifiable pre-commitment
    ├── premortem_monitor.py        Pre-Commitment Enforcement — actively monitors stated pre-mortem triggers, fires Act Today if breached
    ├── intraday_entry.py           Intraday pullback entry window — fires when a morning go-verdict pick dips while SPY holds AND is still above its own stop (G-35); returns entries + named exclusions (gate file)
    ├── beta_fit_gate.py            The one G-06 portfolio-beta predicate + couldn't-check decision (Watchlist, Grow Today, cron pick emails; gate file)
    ├── scan_freshness.py           Whether the saved market scan may size today's Grow Today picks (only a scan at/after today's 09:30 ET open; gate file)
    ├── sector_unpriced.py          Buy-check C5 A (2026-11-28): a holding that couldn't be priced holds buys in its sector (`fit_unpriced`, an abstention, no ledger row): `decide(sector, unpriced, *, lane)`, `page_line`, `email_line`, `analysis_tile`; reads `fit_state["unpriced"]`; pure (gate file)
    ├── journal_read.py             Buy-check C5 B (SoldTodayLeak, 2026-11-28): an unreadable trade journal holds new buys (`trades_unread`): `entry_hold`, `grow_hold`, `retry_caption`, `failure_line`, `analysis_sold_today`, `same_day_sell_note`; mirrors `macro_read`; pure (gate file)
    ├── earnings_date.py            Buy-check C3a–C3c (2026-11-28): `resolve` = the ONE next-earnings date (states not_applicable / date / reported / reported_unconfirmed / no_date / failed), called once in `bundle_loader.load_bundle`; display helpers (`display`, `held_view`, `held_unconfirmed_line`, `card_note`, `disagree_note`, …); pure (gate file)
    ├── earnings_xcheck.py          Buy-check C3a (2026-11-28): the FMP earnings-calendar cross-check (`calendar_index(today)`: one past + one future call, any failed call = the whole index failed; per-ET-day process cache) (gate file)
    ├── sector_cap_cover.py         Brief consolidation C1b (2026-11-28): what today's Act Today call already sells of the sector Hard Cap card's sector (`decide(flag, cover)`: the one line, full exits netted out of the trim target) (gate file); since SectorTrimCashDenom (2026-11-28) it nets on the cash basis from the flag's `sector_value` / `trim_basis`, and a flag without them is never netted
    ├── sector_trim_size.py         SectorTrimCashDenom (2026-11-28): the sector Hard Cap trim size on a cash basis (`cash_trim_dollars`, `post_sale_pct`, `redeployed_pct`; equity basis (S − E·d)/(1 − E), net-capital basis S − E·d; None when it can't be computed, never the reinvest figure) (gate file)
    ├── sell_card_owner.py          Sell-cards Batch 3 (2026-11-29): which sell card owns a name, the Sell rider, the peak basis caveat (gate file)
    ├── conditional_exit.py         B1 (2026-12-13): a watch-the-close stop is a conditional exit, not a sale: is_conditional / sale_kind / fold / mover_badge / sell_log_offer (gate file, F-337)
    ├── broker_qty_check.py         Sell-cards Batch 3 (2026-11-29): Robinhood vs journal share line on sell cards + Robinhood-only positions (gate file)
    ├── redeploy_buy_check.py       Decision-leak Batch 4 (2026-11-29, F-324): the one buy check the redeploy headlines read (`decide`, `held_tickers`, `beta_fit_inputs`, `grow_ticker_hold`, `grow_day_hold`, `classified_sectors`, `section_unpriced_caption`, `not_listed_caption`); pure, no clock (gate file)
    ├── analysis_fit_hold.py        Decision-leak Batch 4b (2026-11-29): 📈 Analysis's portfolio-fit hold on a not-held Buy (`apply`, `etf_hold`, `portfolio_ctx`, `hold`): stocks through `watchlist_advisor.portfolio_fit_hold`, funds through `beta_fit_gate.decide`; pure, no clock (gate file)
    ├── trend_hold.py               Batch A1 (2026-11-30, F-325, G-37 / G-37g): the ONE trend-hold decision for every buy surface (`state_from` → rule A of `entry_regime`, `entry_hold`, `grow_hold`, `apply_to_grow` final pass, `signature`, `failure_line`, `banner`)
    ├── corr_add_unread.py          Batch A1 (2026-11-30, CorrNoneProceeds, G-34 corr_unread leg): a Home add is held when the G-25 or G-26 correlation map couldn't be built (`decide(pair_blocks, cluster_blocks, wired)`)
    ├── market_trend_fetch.py       Batch A1 (2026-11-30): the one trend download (`fetch` raises, `fetch_or_none`) shared by the dock tiles, 🌐 Macro, the app trend hold and the cron (network; not a gate file)
    ├── stop_proximity.py           R7 C1 (2026-12-12, AtRiskBriefSilent): the ONE "at risk" band, 0 < gap <= `POSITION_AT_RISK_GAP_PCT` (`in_at_risk_band`), shared by Signals, the Brief, the sector card and the lifecycle; `awareness_item` = the WATCH item for a held name in the band whose approaching-stop card was skipped; `checklist_stop_band` (batch M1 C1, 2026-12-15) = 📡 Signals' Decision Checklist stop band (unknown / breached / at_risk / approaching to `APPROACHING_STOP_GAP_PCT` inclusive / clear); pure (gate file)
    ├── pullback_book.py            R7 C2 (2026-12-12): what the EOD pullback email's "~N%" book line was measured on (`state`); a partly priced night keeps the line and adds a caveat; pure (gate file)
    ├── unpriced_share.py           R7 C3 (2026-12-12, RiskNoPriceShare / UnpricedBookBeta G-06 leg): the unpriced weight estimated from cost (`estimate`, `combined_unmeasured` with the young share, `over_cap`); `beta_fit` blanks the book beta for every G-06 producer when it binds; `disclosure` / `sell_note` for the sell side (survivor beta kept and labelled); pure (gate file)
    ├── debrief_unprompted.py       R7 C6 (2026-12-12, DebriefEnterNow cause 3): trades made without an app signal, for the weekly Debrief (`unprompted`, `lines`, `prompt_line`); owner-tagged trades never named; an unreadable input says "couldn't check"; pure (gate file)
    ├── followed_signal.py          R7 C6/C7 (2026-12-12): the one reading of the journal's `followed_signal` text ("yes" / "no" / "discretionary" / NULL) every reader shares (`normalise`); pure (gate file)
    ├── sell_trigger_prefill.py     R7 C7 (2026-12-12, SellTriggerAutofill): the "why did you sell" text for a manual SELL (`prefill_for`, `signal_seen_for_save`): the active sell call from a fresh `_reduce_calls`, else "Composite: …"; pure (gate file)
    ├── split_row_notice.py         R7 C8 (2026-12-13): SPLIT-row journal integrity: the persistent "SPLIT row not saved" notice and its retry flashes (`still_missing`, `notice`), and the Rebuild preview's split tick (`preview_split_warnings`, `SPLIT_PREVIEW_RATIO_REL_TOL` / `SPLIT_PREVIEW_FACTORS`); pure (gate file)
    ├── sector_fund_coverage.py     R7 C9 (2026-12-13, SectorRetsPartial): which requested sector funds a price frame doesn't cover (`sector_fund_coverage`, `missing_fund_sectors`, `attribution_partial_note`); reports coverage only; pure
    ├── fill_session.py             R7J (2026-12-13): the ONE place a Robinhood fill is dated (`fill_dates`, `fill_dates_for_row`: known fill time → its session, at or after `OVERNIGHT_SESSION_START_ET` the next; fallback → the placement's session plus `AFTER_CLOSE_FILL_EXTRA_SESSIONS`); the Log This Trade prefill (`prefill_date_fields`, `broker_entry_date`, `broker_banner_date_text`); pure (gate file)
    ├── broker_orders.py            R7J (2026-12-13): parses SnapTrade v1 orders and joins them one-to-one to BUY / SELL activities (`parse_v1_order`, `executed_times_by_txn`; `ORDER_ACTIVITY_PLACED_MATCH_SEC`); None when the orders read failed; pure (gate file)
    ├── risk_off_pool.py            Brief consolidation C2 (2026-11-27): the ONE risk-off trim exclusion for 🏠 Home, the 08:00 email and the forward simulator (`full_exit_names`) and the Brief's same-name reconcile (`settle_brief`) (gate file)
    ├── macro_trim_target.py        Brief consolidation C3 (2026-11-27): which affected holding the macro pre-event trim lands on and its size (`size_trim`, `pick`, `all_covered_why`, `skipped_sentence`) (gate file)
    ├── gate_registry.py            Frozen APPEND-ONLY gate_id → label map (ids the capture half can emit)
    ├── gate_ledger.py              Gate Suppression Ledger capture-half builder (pure, no DB/Streamlit)
    ├── gate_ledger_readout.py      Gate Suppression Ledger readout (F-259 Phase 2) — forward-alpha measurement vs SPY post-suppression
    ├── regime_targets.py           Regime-Conditional Position Targets (Concept D Wave 3) — diagnostic beta/cash fit vs macro regime
    ├── catalyst_stress.py          Catalyst-Specific Stress (D4) — event-driven scenario synthesis (macro + earnings), awareness-only
    ├── monte_carlo.py              Portfolio Outcome-Range Simulator — historical block-bootstrap percentile bands (diagnostic, not probabilistic)
    ├── vol_forecast.py             Predictive Modeling Phase 1 volatility model (20-day EWMA); quarantined to 🔬 Model Lab
    ├── earnings_move_forecast.py   Predictive Modeling Phase 2 earnings-move-magnitude helpers (F-234) — resolve_upcoming_earnings, trailing-K median baseline, split-safe realized-move calc, write-eligibility + reschedule detection; quarantined to 🔬 Model Lab
    ├── prediction_scoring.py       Predictive Modeling harness (F-234) — model vs persistence baseline, honest signal grading
    ├── benchmark_mirror.py         Benchmark Mirror shadow portfolio (SPY/QQQ comparison) — money-weighted fair active-vs-passive compare
    ├── r_multiple.py               R-Multiple measurement — engine-reconstructed vs owner-declared risk per closed episode
    ├── portfolio_qa.py             Portfolio Q&A retrospective Q&A over trade history (💬 Ask tab); parse_question + lookup + narrate_answer
    ├── severity.py                 Canonical severity DISPLAY vocabulary (ACT_NOW / ELEVATED / WATCH / STEADY; display-only, no gate tokens)
    ├── headless_alert_engine.py    Headless alert computation for the cron: protective signals (stops / EXIT / risk-off), reactive pullback, EOD snapshot
    ├── notify.py                   Email rendering (weekly debrief / monthly decision review (F-4) / pullback / protective) + Resend delivery
    ├── db.py                       Supabase ops (holdings/watchlist/trades/manual_stops); trade-replay; fractional shares; reference-table persistence; income-events CSV import (F-268: save_income_events_from_csv); load_snaptrade_income_events now also selects snaptrade_txn_id (CSV vs broker dedup)
    ├── system_health.py            System proprioception — pipeline-trust health checks (Phase 1, F-235). Owner-only diagnostic; every function is read-only/informing, changes no gate/recommendation/composite/threshold. Pull-based/render-time — never depends on its own background job having run; answers "can I trust what the app told me today?" for 🩺 System Trust
    └── api_health.py               API call health event recording
```

---

## 4.0 Operating Posture and Decision Framework

The app is configured to **make decisions, not merely inform**. This is an explicit operating choice (May 2026) that drives the rest of the architecture:

- **Higher bars to recommend.** Each gate is a hard suppression where the threshold fails, not a soft warning. The app would rather recommend nothing than recommend wrongly.
- **Data integrity fails loud.** When a required input is missing (stop price, composite score, daily briefing) the dependent feature surfaces an explicit "offline" state instead of degrading gracefully with fabricated fallbacks.
- **Coordination is mandatory.** Two features that make overlapping decisions never silently contradict each other. One publishes state; the other reads and gates.
- **One voice per decision, ratcheted (decision-consistency Phase 1, 2026-12-31).** 🏠 Grow Today owns buys and sizes; Act Today owns sells, stops and no-sale-today; every other surface relays that owner or is a known second voice with a `docs/bug-register.md` row. `stock_analyzer/decision_surfaces.py` registers the surfaces, the producer calls and module roles, and the LLM callers with their no-trade guard; `tests/test_decision_surfaces.py` fails when a producer call (L1), a decision phrase (L2) or an unguarded LLM prompt (L3) appears outside its owner, against the shrink-only `scripts/decision_surface_baseline.tsv` (each line names its row, or `relay` / `relay:<surface>` / `noise`). Phase 2 fixes the baselined rows by the surface rule and shrinks the file ([docs/plans/decision-consistency.md](plans/decision-consistency.md); how to file a new line: [docs/testing-strategy.md](testing-strategy.md)).
- **Subordination of secondary objectives.** Tax outcomes do not override investment view (HARVEST is suppressed on Buy/Strong Buy). Macro events override entry recommendations in affected sectors.

### 4.0.1 Decision constants

All decision thresholds live in `stock_analyzer/constants.py`. Changes to any value are investment-policy decisions, not code tuning.

| Constant | Value | Role |
|---|---|---|
| `COMPOSITE_WEIGHTS_VERSION` | 2 | Provenance stamp for `COMPOSITE_WEIGHTS`' own weight VALUES (not the schema) — bump only when the weights themselves change, never on unrelated edits near the dict. `1` = the retired 3-pillar `{technical .45, fundamental .40, sentiment .15}` (2026-05-05 .. 2026-07-08); `2` = the current 4-pillar split shipped in commit `6dc1197` (2026-07-09 onward) — the ONLY weight-value change in this project's history, confirmed by walking the full git history back to the first scoring commit. Persisted per-row as `recommendations.weights_version` (§6.12), mirroring `SIZING_FORMULA_VERSION`'s own precedent, so a future weight change can never be silently compared against a historical `composite_score` produced under different weights. |
| `PORTFOLIO_BETA_TARGET` | 1.0 | Baseline equity-portfolio target |
| `PORTFOLIO_BETA_ELEVATED` | 1.3 | Soft warn above this |
| `PORTFOLIO_BETA_CEILING` | 1.4 | Hard breach — institutional managed-equity ceiling |
| `BETA_TRIM_MAX_FRACTION` | 0.50 | **Since A4 C1 (2026-12-22, F-363) the beta card shows no sale:** `risk_advisor` still sizes it, and `tuneup_decision.strip_beta_sale` blanks it before any screen or settler reads it. Was: the most of its trim name the 🔧 Tune-up beta card (`risk_advisor`, `type` "beta") tells you to sell; since R4 C1 (2026-12-06) the trim name is the top beta × weight contributor whose own beta is above the book's. The card sells the smaller of this and the whole-share sale (rounded up) that brings portfolio beta to `PORTFOLIO_BETA_ELEVATED`, judged on whole shares (the target count against the floored cap count, inclusive); at the cap it prices the headline on the floored whole shares and adds the "trimming further … would reach the target" sentence in whole shares. Owner decision 2026-12-04 (BetaTrimOvershoot): named from the hard-coded `0.50`, value unchanged; until then the card always led with 50%, about 3× the target-reaching sale on 12-04 (DELL). |
| `BETA_MIN_RETURNS` | 20 | The fewest daily returns a stock's beta needs, and the fewest a holding needs to count in the book's risk series (`risk_window.book_returns`), so a "young" holding is one whose own beta can't be measured yet. Owner decision 2026-11-25 (RiskListwiseYoung, `docs/plans/risk-young-holding.md` Q2): named from the bare `20`s in `risk.py`, value unchanged. |
| `PORTFOLIO_RISK_UNMEASURED_MAX_PCT` | 10.0 | The most of the book (% of weight) that may be left out of the book's risk series, **on average across the window**, before portfolio risk reads unknown (None); inclusive at the cap. Young holdings and holdings with no prices count on every day; a holding that listed inside the window counts its weight on each day of the window before its first daily return (its first-close day included: it has no return until the next session). Below the cap the left-out weight is spread over the rest and disclosed. Book beta is understated by about share × (young beta − rest beta), e.g. 10% × (2.5 − 1.3) ≈ 0.12. Owner policy decision 2026-11-25 (Q1; options were 5 / 10 / 15). **Compared as a window average since the YoungWindowShrink fix (owner decision 2026-12-04; value unchanged).** Before, it was compared day by day, which dropped every day before a large late starter's first close and shrank the whole window to that holding's age. |
| `PORTFOLIO_RISK_MIN_DAYS` | 10 | The fewest kept daily RETURNS any book risk series may have (else None), in `risk_window.book_returns`. Named 2026-11-25 from the literal `10` in `risk.compute_portfolio_risk_metrics`, which counted price rows (10 closes = 9 returns), so the meaning shifted by one row when C2 wired it in (2026-11-25, `a72d6515`); it can't bind while every counted holding has ≥ `BETA_MIN_RETURNS` returns. |
| `SHARPE_HIGH_RISK_MAX` | 0.4 | Risk Advisor: portfolio Sharpe below this → HIGH priority ("risk not rewarded") |
| `SHARPE_MEDIUM_RISK_MAX` | 0.8 | Risk Advisor: portfolio Sharpe below this → an action recommendation fires (HIGH or MEDIUM per `SHARPE_HIGH_RISK_MAX`) |
| `SHARPE_STRONG_MIN` | 1.0 | Risk Advisor: portfolio Sharpe at/above this → OK card ("strong risk-adjusted returns"). `[SHARPE_MEDIUM_RISK_MAX, SHARPE_STRONG_MIN)` is a deliberate dead zone — no card either way. Extracted 2026-07-28 from previously-inline 0.4/0.8/1.0 literals in `risk_advisor.py` (a hard-rule-#1 gap flagged during the `risk.py` Sharpe/Sortino Opus review). |
| `PORTFOLIO_SHARPE_WEAK_MAX` | 0.5 | **No production reader since A4 C2 (2026-12-22, F-364):** 🔗 Risk Analysis's banner is now `risk_card_decision.banner_view`, and `risk_banner.py` is read only by its tests (RiskBannerOrphan). Was: 📊 Risk Analysis banner (`risk_banner.py`): portfolio Sharpe below this → the ⚠️ "Sharpe … poor risk-adjusted return" flag (the metric label's "Weak" band). Named 2026-11-03 from the banner's bare 0.5, value unchanged. The banner's other flags reuse `PORTFOLIO_BETA_CEILING` (beta above), `PORTFOLIO_VOL_HIGH_PCT` (volatility at or above) and `PORTFOLIO_DRAWDOWN_ACTION_MAX` (drawdown below). |
| `SHARPE_DRAG_RELATIVE_MAX` | 0.7 | Risk Advisor: selection-only (doesn't gate whether the Sharpe rec fires) — a ticker is named a "Sharpe drag" contributor in `root_cause` when its own Sharpe is below `portfolio_sharpe × this`. Extracted 2026-07-28, same hard-rule-#1 sweep as the Sharpe ladder above. |
| `SHARPE_DRAG_MIN_WEIGHT_PCT` | 3.0 | Risk Advisor: minimum position weight (%) to be named a Sharpe-drag contributor — too small a position isn't worth naming. Extracted 2026-07-28, same sweep. |
| `PORTFOLIO_VOL_HIGH_PCT` | 30.0 | Risk Advisor: portfolio annualised volatility above this → HIGH priority. No "OK" sub-type for volatility — below `PORTFOLIO_VOL_MEDIUM_PCT` is just silence. Extracted 2026-07-28, same sweep. |
| `PORTFOLIO_VOL_MEDIUM_PCT` | 25.0 | Risk Advisor: portfolio annualised volatility above this → MEDIUM priority. Extracted 2026-07-28, same sweep. |
| `PORTFOLIO_DRAWDOWN_ACTION_MAX` | -20.0 | Risk Advisor: portfolio max drawdown below (more negative than) this → an action fires. Extracted 2026-07-28, same sweep. |
| `PORTFOLIO_DRAWDOWN_HIGH_MAX` | -30.0 | Risk Advisor: portfolio max drawdown below this → HIGH priority (else MEDIUM). Extracted 2026-07-28, same sweep. |
| `PORTFOLIO_DRAWDOWN_OK_MIN` | -10.0 | Risk Advisor: portfolio max drawdown above this → OK card. `(PORTFOLIO_DRAWDOWN_HIGH_MAX, PORTFOLIO_DRAWDOWN_OK_MIN)` — i.e. -20% to -10% — is a deliberate dead zone. Extracted 2026-07-28, same sweep. |
| `DRAWDOWN_CONTRIB_MAX` | -15.0 | Risk Advisor: selection-only — a per-ticker max drawdown below this is named a drawdown contributor in `root_cause`; doesn't gate whether the portfolio-level rec fires. Extracted 2026-07-28, same sweep. |
| `TAIL_RATIO_ACTION_MIN` | 1.7 | Risk Advisor: CVaR/VaR tail ratio above this → an action fires. No "OK" sub-type for tail risk. Extracted 2026-07-28, same sweep. |
| `TAIL_RATIO_HIGH_MIN` | 2.2 | Risk Advisor: CVaR/VaR tail ratio above this → HIGH priority (else MEDIUM). Extracted 2026-07-28, same sweep. |
| `DEFENSIVE_DIVERSIFIER_MIN_PCT` | 8.0 | Risk Advisor: display-only — lower bound of the suggested defensive-sector (Healthcare/Staples/Utilities) allocation range quoted in both the beta rec and the volatility rec. Added 2026-08-04 UX audit (I11) so the two recs can't quote different ranges for the same underlying action. |
| `DEFENSIVE_DIVERSIFIER_MAX_PCT` | 10.0 | Risk Advisor: display-only — upper bound of the same range. Set to 10 (not the volatility rec's prior 12) to match that rec's own follow-up math, which already assumes a 10% allocation. |
| `REGIME_BETA_CEILING` | dict: rate_cut=1.25, neutral=1.10, inflation_fight=1.00, recession_fear=0.90, stagflation_risk=0.85 | **Concept D (Wave 3).** Regime-conditional beta target shown on the 🔗 Risk Analysis "Regime Fit" diagnostic. Keyed by the 5 real regime ids from `macro_calendar.detect_macro_regime`. Anchored to (tighter/looser than) the regime-agnostic `PORTFOLIO_BETA_*` baseline above. Diagnostic only — never gates/resizes. |
| `REGIME_CASH_FLOOR_PCT` | dict: rate_cut=5.0, neutral=5.0, inflation_fight=10.0, recession_fear=15.0, stagflation_risk=20.0 | **Concept D (Wave 3).** Regime-conditional cash-cushion floor shown alongside the beta read on the same diagnostic. Same regime keys as `REGIME_BETA_CEILING`. Diagnostic only. |
| `REGIME_CONFIDENCE_MIN_DISPLAY` | 40 | Below this regime-detection confidence, the Regime Fit diagnostic flags the read as low-confidence/estimated. Display-only — never gates. |
| `FACTOR_ETF_TICKERS` | dict: Momentum=MTUM, Value=VLUE, Quality=QUAL, Low Volatility=USMV, Growth=VUG | **Concept B panel 3 (Phase 2 sub-wave 3).** Factor-proxy ETFs for the 🧩 Portfolio Intelligence "📐 Factor Tilt" heatmap — held positions are Pearson-correlated against each of these over a trailing window. Returns-based style analysis (NOT FMP `.info` style tags, which the plan explicitly warns produces garbage). Diagnostic only — never gates. |
| `FACTOR_TILT_WINDOW_DAYS` | 126 (~6 trading months) | Trailing window fed to the Factor Tilt correlation calc — `_fetch_factor_etf_returns()` (`app.py`) trims each factor ETF's return series to this many trailing days before `portfolio_intelligence.factor_tilt()` runs, so this is the single source of truth for the negotiated 6-month lookback (chosen with the user over a 3-month alternative for statistical stability). |
| `FRAGILITY_PULLBACK_PCT` | -10.0 | Routine-correction yardstick (~1–2× per year) for the Fragility gauge; mirrors the stress-test 'Mild Correction' scenario. The gauge's severity bands reuse the existing `PORTFOLIO_BETA_ELEVATED` (1.3) / `PORTFOLIO_BETA_CEILING` (1.4) constants rather than new thresholds. |
| `MARGIN_MAINTENANCE_RATE` | 0.25 | Estimated Reg T maintenance floor used by the 💰 Account margin call-distance panel (F-253). Robinhood raises this on volatile/concentrated names, so the real call threshold is typically closer than this rate implies. **Awareness only — read by NO gate or advisor.** |
| `LEVERAGE_GIVEBACK_DRAWDOWN_PCT` | -10.0 | Owner-confirmed 2026-10-02 (kept as the drawdown line, owner 2026-12-21 Q3). Flow-adjusted net-equity drawdown, negative %, inclusive. Gate input of the LeverageLimits C4 drawdown tier: at or below it on the drawdown read's as-of record, the new-buy limit is `LEVERAGE_LIMIT_DRAWDOWN_X` (`equity_drawdown.read` measures, `leverage_limits.limit_for` decides). |
| `LEVERAGE_GIVEBACK_LOOKBACK_DAYS` | 21 | **Owner 2026-12-24 (LeverageLimits C4 Q1 = B; was 63).** Rolling window in NYSE sessions ending at the drawdown read's as-of session, used to find the recent flow-adjusted high (a chained, time-weighted index over the usable `account_daily_snapshots` rows). Why 21: at 63 the tier bound on 2026-12-24 at -27.7% below the 2026-10-09 high, set at 3.06× leverage before the 2.25× limit existed, and would have held every app-sized buy to about 2027-01-29; 21 still caught both 2026 givebacks within 3-6 sessions and stays on through a continuing slide, and 21 sessions sit inside `ACCOUNT_SNAPSHOT_REPAIR_LOOKBACK_DAYS` (35 calendar days), so a masked row in the window is still repairable. Cost: a fall to -10% slower than about a month never lowers the limit; `LEVERAGE_LIMIT_X` still caps. Gate input of the C4 drawdown tier. |
| `TICKER_BETA_HIGH` | 1.5 | Soft warn when added to elevated portfolio |
| `TICKER_BETA_CRITICAL` | 1.8 | Hard breach when added to breached portfolio |
| `SECTOR_CEILING` | 35.0 | Hard cap — no entries when sector at this weight (since 2026-12-25 read on the RAW market-value share, `concentration_band.raw_sector_pcts`, at G-16 / G-05 / sector_fit, not the 1-dp `Weight (%)` sum; F-383). Not a trim trigger: from it up to `SECTOR_TRIM_TRIGGER` buys are held and nothing is trimmed. Since F-381 (C5b, 2026-12-24; value unchanged) it also sizes: a new buy is cut so its sector stays at or under it after the trade, counting the day's other buys (`cap_room`, `daily_budget.allocate`; ETFs exempt). |
| `SECTOR_ELEVATED` | 25.0 | The sector trim's target (🏠 Act Today trims the largest real sector at or above `SECTOR_TRIM_TRIGGER` back to this share of what stays invested, cash kept), the start of the 🏆 Health sector sub-score curve, the unclassified-holdings note's level and Trade Review's sector-mix warn level. No sector card or warning fires at it: since 2026-12-25 (F-383) the Risk Advisor's 25–35% card sizes no trim (it reads "No Sector Trim"), and no buy-side caption since F-381 C5d |
| `SECTOR_TRIM_TRIGGER` | 38.0 | 🏠 Act Today trims the largest real sector only at or above this % (raw market value / gate denominator), back to `SECTOR_ELEVATED` of what stays invested, cash kept; from `SECTOR_CEILING` up to it new buys are held and nothing is trimmed (owner 2026-12-25, RiskAdvisorElevatedVsRoom) |
| `LEADING_SECTORS_TOP_N` | 3 | How many sector funds, ranked by 1-week return, count as "leading" for the +5 Grow Today lift (`daily_briefing._sector_bonus`), the tone card's "Leading:" line and Catalyst Watch's 🔥 (`leading_sectors.decide`; F-353). Moved from the literal `.head(3)` on 2026-12-19, value unchanged. With m sector funds unread, only the top (N − m) read funds are leaders and none when m ≥ N (owner D1 2026-12-19): at most m unread funds can rank above any read fund, so a read fund ranked k ≤ N − m among the read ones is ranked at most N overall: a confirmed leader is always in the true top N. |
| `SINGLE_NAME_CEILING` | 15.0 | Hard cap — no add-to-winner above this weight |
| `GROUP_CEILING` | 35.0 | Hard cap on one correlated group of holdings, % of the pre-trade gross book (the `SECTOR_CEILING` basis). A group is a chain of holdings linked by daily-return correlations at or above `CORR_HIGH_PAIRS_THRESHOLD` (0.65), each link on at least `CORR_MIN_OBS_TRUSTED` shared returns. At or above the cap the group takes no adds and no new buy that joins it; buys only, no group trim. `group_cap.read` / `group_cap.decide` decide it (ClusterWeightUncapped C1, 2026-12-20; wired since C2a / C2b as G-39g / G-39, F-356). Owner 2026-12-20 (Q2, `docs/plans/cluster-weight-b-c.md`), set alongside LeverageLimits B Q1, re-checked at the S&P 500 trend-hold lift. Since F-381 (C5b, 2026-12-24) it also sizes: a new buy is cut so its group (merged with the groups of the same run's linked, bought candidates) stays at or under it after the trade. |
| `GROUP_LINK_LOOKBACK_SESSIONS` | 5 | Group membership for `GROUP_CEILING`: a link counts when it was at or above 0.65 in ANY of the last N completed sessions' windows (bars dated before today's ET date), so a holding joins a group at once and leaves N sessions after its last link; a thin link near 0.65 (about ±0.12 at 21 returns) can't flip the decision day to day. Stateless (recomputed from price history), so app and cron agree. Owner 2026-12-20 (Q4) |
| `NET_CAPITAL_POSITION_CAP_PCT` | 25.0 | **F-255.** A SEPARATE, capital-basis cap on NEW/added position sizing only — caps a single position at 25% of net capital (gross book minus margin debit), additive to and independent of `SINGLE_NAME_CEILING` (15% of gross book). At real leverage, "15% of book" can be ~45% of capital (ALB/OXY, 2026-08-24), which is the gap this closes. Applied inside the shared `risk.position_sizing()`/`sizing_unavailable_reason()` (default-off when `net_capital` is omitted — every existing gross-basis caller is unchanged) and `concentration.assess_add_concentration()`. Inactive (falls back to the gross cap alone) when the account is unlevered or the seeded cash balance is stale; fails closed (no size suggested) when net capital is ≤ 0 (margin call). Existing holdings already over the cap are surfaced as an awareness-only banner on 💰 Account — never a forced trim/exit. |
| `DAILY_NEW_POSITION_BUDGET_PCT` | 40.0 | **Daily new-position budget (owner decision 2026-10-15).** Caps the SUM of one trading day's NEW-position sizing — logged BUYs (adds included), emailed allocations and newly sized suggestions — at 40% of net capital (net capital lag-corrected for every logged BUY/SELL after the cash record's `updated_at`, whatever its date). Later suggestions are sized from what is left, highest composite first, and read "not sized" once the budget is spent; never dropped (the BUY call stands). Additive to `NET_CAPITAL_POSITION_CAP_PCT` and `SINGLE_NAME_CEILING`; never trims a holding; not a leverage gate. Pure logic in `stock_analyzer/daily_budget.py`; the app's plan and wording in `stock_analyzer/budget_view.py`; wired into Grow Today, 📋 Watchlist, 📈 Analysis, the Trade Journal BUY confirm and all three cron emails (F-306, G-27). Plan: `docs/plans/daily-new-position-budget.md`. |
| `BUDGET_PARTIAL_MIN_FRACTION` | 0.25 | **Daily budget remainder floor (owner decision 2026-11-30, BuyWindowSplit Q3; shipped 2026-12-03, Part 1a).** A size the daily budget would cut (`BUDGET_PARTIAL`) to under this fraction of its full F-255 size is not offered: `daily_budget.allocate` marks it `budget_exhausted` with `exhausted_by: "remainder_floor"`, spends nothing, and the room passes to the next candidate. Inclusive (exactly 25% is offered). Never applies to a full size, a one-share F-255 size or a locked emailed allocation; a leverage-held or net-capital-called day never reaches it. Wording: "not sized: what's left of today's budget buys only n of its m shares, under 25% of its full size" (`hold_reasons.budget_note`). Why: on 2026-12-02 the owner said the $27–$35 slivers went unnoticed (`docs/plans/one-buy-window.md` D2/D2b). `rec_sizing_version` 7. |
| `LEVERAGE_LIMIT_X` | 2.25 | New-buy leverage limit (owner 2026-12-21, LeverageLimits B Q1). At or above it (inclusive; gross ÷ the budget's net-capital basis, `leverage_limits.apply`) no new-position size; under it every app-sized buy fits in the room 2.25 × basis − gross, shared with the day budget in `daily_budget.allocate` (the smaller binds; a tie names leverage). Sizes only. Replaced the retired 3.0× new-buy stopgap (strict >). |
| `LEVERAGE_LIMIT_DRAWDOWN_X` | 1.75 | New-buy leverage limit in the drawdown tier (owner 2026-12-21, LeverageLimits B Q4; built in C4). Applies all day when the drawdown read's as-of record (the previous completed session's `account_daily_snapshots` row, or the fallback below) is at or below `LEVERAGE_GIVEBACK_DRAWDOWN_PCT` under its flow-adjusted high over the last `LEVERAGE_GIVEBACK_LOOKBACK_DAYS` sessions, or when that drawdown can't be read (history or flows unread, no usable as-of record, a record that couldn't be checked against the trade journal, fewer than `LEVERAGE_TIER_MIN_USABLE_ROWS` usable records in the window). Below `LEVERAGE_LIMIT_X` (test-pinned). Sizes only: never a sell, a stop or a call. |
| `LEVERAGE_TIER_ASOF_FALLBACK_SESSIONS` | 1 | **Owner 2026-12-24 (LeverageLimits C4 Q2, after an adversarial Opus pass).** When the previous completed session's account record can't be used (no record; left out because a trade was logged after it, which the nightly repair only clears at the next EOD run; no equity figure; or cash not read after that day's close), the drawdown read uses the latest usable record up to this many sessions earlier and names its date. Without it the lower limit would apply on every day after a late trade log, and the 09:45 email could disagree with the app. A record that couldn't be checked against the trade journal never falls back (lower tier). |
| `LEVERAGE_TIER_MIN_USABLE_ROWS` | 10 | **Owner 2026-12-24 (LeverageLimits C4b; C4a Opus review item 1, planner N = 10).** The drawdown read needs at least this many usable account records (the as-of record included) in its `LEVERAGE_GIVEBACK_LOOKBACK_DAYS`-session window; fewer reads as unread, so `LEVERAGE_LIMIT_DRAWDOWN_X` applies and the line names how many could be used. Why: without it a window with only the as-of record usable reads 0.0% below its high (the normal limit), so a mostly unreadable history would fail open. Why 10: about half the 21-session window, enough rows that the high is a real high, while a few late-logged trades or a missed close don't drop the limit. Between 2 and `LEVERAGE_GIVEBACK_LOOKBACK_DAYS` (test-pinned). |
| `BROKER_FRAME_PAIR_MAX_MINUTES` | 10 | **Net capital cross-check pairing window (owner decision 2026-11-14, U3).** The broker position snapshot (`captured_at`) and the account-cash record (`updated_at`) count as one broker sync only when their stamps are within this many minutes, inclusive, either direction (and the cash note is the broker-sync note). One cron run writes positions then cash within ~2 minutes; syncs are at least 5 h apart. Outside it, `broker_frame.broker_frame` returns state "unpaired" and the net-capital check is skipped and disclosed, never guessed. Pure logic in `stock_analyzer/broker_frame.py`; since U7 C3 (2026-11-15) it decides F-255's net capital and the F-306 budget basis through `effective_capital.py`. Plan: `docs/plans/net-capital-broker-frame.md`. |
| `NET_CAPITAL_BROKER_GAP_NOTE_PCT` | 1.0 | **Net capital vs Robinhood note threshold (owner decision 2026-11-14, U4).** Only the threshold for SHOWING the "net capital from Robinhood's positions; your journal shows ~$X more" note on the budget status line: Robinhood's figure lower than the journal's by at least this % of the journal's (inclusive). The lower figure always applies (tightening-only); below 1% the budget room moves less than 0.4% and the F-255 cap less than 0.25% of net capital. `broker_frame.disclosure_text`. Plan: `docs/plans/net-capital-broker-frame.md`. |
| `DIVERSIFY_REDUCE_HIGH_URGENCY_PCT` | 30.0 | `portfolio.diversification_recommendations()`: sector REDUCE rec above this pct = "high" urgency (else "medium"); since SecTrig the REDUCE card's colour no longer follows this field (always amber), the field itself is unchanged |
| `DIVERSIFY_ADD_SKIP_PCT` / `DIVERSIFY_ADD_TARGET_PCT` | 8.0 / 10.0 | `diversification_recommendations()`: a diversifying sector already at/above SKIP is not flagged underweight; ADD recs size their gap toward TARGET |
| `CONCENTRATION_HIGHBETA_SHARE_WARN` | 60.0 | High-beta cluster line warn color; display-only, not a decision gate |
| `RISK_OFF_TREND_MA` | 200 | Risk-off trend leg — SPY below this SMA = de-risk (Faber 200-DMA) |
| `RISK_OFF_VIX_LEVEL` | 25.0 | Risk-off vol leg — VIX ≥ this = high-vol regime |
| `RISK_OFF_NAME_MIN_BETA` | 1.2 | Risk-off de-risk only trims names with β ≥ this |
| `RISK_OFF_TRIM_TOP_N` | 3 | Risk-off de-risk acts on the top-N beta contributors |
| `MACRO_LEGACY_TLT_RET_PCT` / `MACRO_LEGACY_SPY_RET_PCT` | 3.0 / 5.0 | `macro.detect_macro_regime_legacy()`'s ETF-proxy thresholds (|TLT 3mo return| / |SPY 3mo return| beyond these = rate/trend signals). Also reuses `RISK_OFF_VIX_LEVEL`/`RISK_ON_VIX_LEVEL` above for its VIX leg |
| `RISK_OFF_TRIM_PCT` | 25.0 | Risk-off de-risk trim % per named position: the trim only since batch 1d (2026-12-20, F-355); a name where it floors to 0 whole shares gets no card (`exit_advisor.split_subshare`) |
| `RISK_OFF_RETRIM_SPY_DROP_PCT` | 5.0 | Risk-off re-trim (C2, owner 2026-12-22 Q2 = b): once a name's risk-off trim is covered by its sales, its next risk-off trim is proposed only when SPY's latest close is at or below the close of the day the trim began x (100 - this) / 100 (`risk_off_pace`); a 200-day reclaim never ends the hold |
| `RISK_OFF_RETRIM_MAX_SESSIONS` | 40 | Risk-off re-trim (C2): NYSE sessions after which the hold on a name's next risk-off trim ends whatever the S&P 500 did: an unfinished episode lapses 40 sessions after its first sale, a finished one 40 sessions after the sale that finished it (the 41st session is the first free one; `risk_off_pace.first_free_session`); the replay reads back 2 x this many sessions, about 81 bars in the 1-year SPY frame |
| `TREND_MA_SESSIONS` | 50 | **Market and sector trend (owner 2026-11-21; display only until 2026-11-30, when Batch A1 made the S&P 500 label feed the live trend hold G-37 / G-37g through `trend_hold.py`).** The "50-day average" in `market_trend.compute_trend`: a fund or index below it has the first weakness leg; above a rising one can read Rising. Sector and Nasdaq labels change no pick, size or gate; the S&P 500 label holds every new entry while it reads Weakening / Falling (G-37 / G-37g), so a change here is a policy change and needs an `ENTRY_REGIME_RULE_VERSION` bump. Plan: `docs/plans/market-sector-trend.md`. |
| `TREND_RETURN_SESSIONS` | 20 | Trend: the "4-week" return window, counted in NYSE sessions (4 × 5) so a holiday doesn't shorten it; the relative leg compares a sector fund's 4-week return with the S&P 500's. |
| `TREND_LAG_SPX_PTS` | 3.0 | Trend: a sector fund whose 4-week return (rounded to 1 dp) trails the S&P 500's by MORE than this many points has the relative weakness leg (strict). Sector rows only; index rows use the 200-day leg (`RISK_OFF_TREND_MA`) instead. |
| `TREND_CONFIRM_SESSIONS` | 3 | Trend: Falling needs both weakness legs on this many NYSE sessions in a row ending at the as-of session; fewer reads Weakening ("both signs, day k of 3"). Weakening and Rising are not confirmed. |
| `TREND_MA_SLOPE_SESSIONS` | 5 | Trend: "the 50-day average is rising" = above its value this many valid closes earlier (strict; the same as sessions when the fund has no missing bar); one trading week smooths the average's day-to-day sign flips (owner U3). |
| `TREND_HIGH_LOOKBACK_SESSIONS` | 252 | Trend: "from 52-wk high" = the drop from the highest close in this many sessions (closing prices, not intraday); fewer closes → "n/a" (owner U6). |
| `TREND_CORRECTION_PCT` / `TREND_BEAR_PCT` | -10.0 / -20.0 | Trend: the drop from the 52-week high (rounded to 1 dp, inclusive) at or below which the S&P 500 / Nasdaq row reads "correction" / "bear market". Index rows only; a sector fund never gets the word. |
| `ENTRY_REGIME_RULE_VERSION` | 1 | **Entry regime check (owner 2026-11-22; measure only until rule A went live with Batch A1 on 2026-11-30).** Version of the three pre-registered rules in `entry_regime.py`; bump on any change to a rule definition, to a `TREND_*` / `RISK_OFF_*` value they depend on, or to `market_trend`'s label logic. Carried on every rule verdict (`entry_regime.decide`) and every trend-hold state (`trend_hold.state_from`). Rule A's verdict is a live decision since 2026-11-30 (the trend hold, through `trend_hold.py`); rules B and C are measure-only. Plan: `docs/plans/entry-regime-check.md`. |
| `ENTRY_REGIME_HOLD_SPX_LABELS` | ("weakening", "falling") | Entry regime rule A (primary; LIVE since Batch A1, 2026-11-30, as the trend hold G-37 / G-37g; shadow only before): the S&P 500 F-319 trend label in this set reads "hold". Unknown label reads "unknown", never "clear". |
| `ENTRY_REGIME_ALT_HOLD_SPX_LABELS` | ("weakening", "falling", "steady") | Entry regime rule B (named secondary, shadow only): rule A plus Steady (anything but Rising). Rule C reuses `RISK_OFF_VIX_LEVEL` / `RISK_OFF_TREND_MA`. |
| `ENTRY_REGIME_GO_LIVE_MARGIN_PP` | 15.0 | Entry regime go-live criterion 2 (owner-pre-registered, `docs/plans/entry-regime-check.md` §4; readout only, no app decision reads it yet): rule A's "hold" cell must beat SPY at least this many percentage points less often than its "pass" cell, per episode at the 30-session horizon. |
| `ENTRY_REGIME_GO_LIVE_EARLY_HORIZON` | 10 | Entry regime go-live criterion 4 (readout only): the early-read horizon in NYSE sessions at which the hold cell's beat-SPY share must also be below the pass cell's (no margin; same floors as criterion 1). |
| `EXIT_FLICKER_READ_MARGIN_PP` | 1.0 | ExitSignalFlicker readout C2 (owner-pre-registered 2026-12-16, `docs/plans/exit-signal-flicker.md` §1; readout only, no app decision reads it): the median B (percentage points of the position, waiting for a second close-basis EXIT read vs selling on the first, both alpha vs SPY) at the primary horizon must be at least this, inclusive, and the mean strictly above 0, for the persistence proposal (b). |
| `EXIT_FLICKER_READ_HORIZON` | 10 | ExitSignalFlicker readout: the primary read horizon in NYSE sessions (matured when the action session + this is on or before the checkpoint); B at this horizon decides C1, C2 and C4. |
| `EXIT_FLICKER_READ_CONFIRM_HORIZON` | 20 | ExitSignalFlicker readout C3: the confirming horizon in NYSE sessions; median B there must be above 0 over at least `GATE_LEDGER_FIRM_CALLS` matured episodes. |
| `EXIT_FLICKER_REPLAY_MIN_AGREEMENT` | 0.80 | ExitSignalFlicker replay validation gate (V): recall against the recorded EXIT ticker-sessions and precision on the sightings validation rows must each be at least this (inclusive); below it the read is "REPLAY NOT VALIDATED" and does not count. |
| `EXIT_FLICKER_REPLAY_MIN_EXIT_DAYS` | 10 | ExitSignalFlicker replay validation gate (V): the fewest recorded EXIT ticker-sessions (one per ticker and session, across the sightings and the post-2026-11-01 pre-open `exit_signals` rows) over which recall is measured; fewer reads "REPLAY NOT VALIDATED". |
| `PULLBACK_ALERT_INDEX_PCT` | -3.0 | EOD reactive pullback email fires when SPY closes ≤ this %; operational alert knob, not a gate |
| `PULLBACK_ENTRY_DIP_PCT` | 1.5 | Intraday drop from open (%) that triggers the intraday pullback entry email in the new intraday cron lane. Email-presentation only; never gates recommendations. |
| `PULLBACK_SPY_MAX_DOWN` | 1.0 | SPY intraday drop ceiling; all intraday entry signals are suppressed when SPY drops more than this (market rout guard). Headless-only (email alert); never gates in-app recommendations. |
| `ALERT_EOD_HOUR_ET` | 16 | EOD cron run gates on ET hour ≥ this (post-close); operational |
| `CROSS_ASSET_HYG_TREND_DAYS` / `_COPPER_TREND_DAYS` / `_DXY_TREND_DAYS` | 20 / 20 / 20 | Cross-Asset Pulse (F-09c) linear-trend lookback windows (days) for the HYG / copper / DXY legs. Awareness-only — these signals never gate a recommendation |
| `CROSS_ASSET_DXY_ROC_DAYS` / `_DXY_ROC_THRESHOLD` | 5 / 1.5 | Dollar-stress leg: 5-day rate-of-change; stressed when the DXY trend is rising AND ROC > 1.5% |
| `CROSS_ASSET_VIX_TERM_RATIO` | 1.0 | VIX/VIX3M ratio above which the term structure is "inverted" (a stress signal) |
| `CROSS_ASSET_CURVE_STRESS_BP` | -50 | 3m10y spread in bp (^TNX − ^IRX) below which the curve is "deeply inverted" |
| `CROSS_ASSET_OIL_ROC_DAYS` / `_OIL_ROC_THRESHOLD` | 5 / 8.0 | WTI crude (`CL=F`) leg: 5-day rate-of-change; stressed when the ROC > 8.0% (a fast upward spike — inflation/risk-off read, not a directional call on oil itself) |
| `CROSS_ASSET_YIELD_ROC_DAYS` / `_YIELD_ROC_THRESHOLD_BP` | 5 / 25 | 10Y yield-*move* leg (`^TNX` raw level, separate from the `curve` spread leg above): stressed when the 5-day move is a rise > 25 bp — a fast repricing of the discount rate, distinct from `CROSS_ASSET_CURVE_STRESS_BP`'s check on the spread's absolute level |
| `CROSS_ASSET_STRESS_BRIEF_SCORE` | 2 | Aggregate stress score (count of stressed signals among those with data) at/above which Today's Brief shows the cross-asset one-liner |
| `NEWS_SENTIMENT_BULLISH_THRESHOLD` / `_BEARISH_THRESHOLD` | 0.60 / 0.40 | Finnhub news-sentiment (F-74) label cutoffs: bullish_pct ≥ 0.60 → 🟢 Bullish, < 0.40 → 🔴 Bearish, between → 🟡 Neutral. Awareness-only |
| `NEWS_SENTIMENT_SHIFT_ALERT_BULLISH` / `_SHIFT_BUZZ_MIN` | 0.40 / 1.0 | Brief held-position shift card fires when bullish_pct < 0.40 AND buzz_score > 1.0 (both required — low-buzz bearishness is thin/stale, not alerted) |
| `NEWS_SENTIMENT_CRITICAL` | −0.25 | VADER compound threshold for a qualifying "critical news" headline — compound ≤ this AND tier ≤ 2 is required per headline before it counts toward the Critical News Act Today card. Hard gate |
| `NEWS_CRITICAL_MIN_HEADLINES` | 2 | Min qualifying headlines per held ticker (compound ≤ `NEWS_SENTIMENT_CRITICAL`, tier ≤ `NEWS_CRITICAL_MAX_TIER`) before the Critical News Act Today card fires. Prevents a single borderline VADER score from triggering a stop-tighten directive. Hard gate. |
| `NEWS_CRITICAL_MAX_TIER` | 2 | Max news-source tier (1 = highest quality) that counts toward "critical." Single source shared by `daily_briefing`'s Critical News Act Today card and `news_intelligence.build_news_intelligence`'s per-headline alert-level classifier — was a bare `<= 2` literal duplicated in both (2026-08-04 audit finding) |
| `NEWS_CRITICAL_MIN_WEIGHT_PCT` | 8.0 | Min held-position weight (%) for a critical-compound headline to be classified "critical" (vs "warning") in `news_intelligence`'s per-headline alert level. Was a bare `8.0` literal with no constant at all (2026-08-04 audit finding) |
| `NEWS_MAX_AGE_DAYS` | 21 | **Owner decision 2026-10-16 (news-feed restore, D-3).** Headlines older than this many days are dropped at fetch time, in both news sources (yfinance `yf.Search` via `news_feed.filter_search_news`, and the FMP adapter, which previously hard-coded 21 days). Yahoo search can return items 70+ days old and no consumer filters by age, so without it stale headlines would feed the sentiment pillar, the negative-news Skip and critical-news checks. Plan: `docs/plans/news-feed-restore.md`. |
| `NEWS_BRIEF_LOOKBACK_TRADING_DAYS` | 1 | **Owner decision 2026-10-17 (held-news coverage, D-A).** Act Today's critical-news card and Review's warning-news WATCH count only headlines published since 00:00 ET of the Nth previous NYSE trading day (`held_news_check.news_window_start`: Mon → Fri, Tue after a Monday holiday → Fri, Sat/Sun → Fri); undated headlines (`ts` ≤ 0) are not counted. Needed once every holding's headlines reach the Brief (the old top-20-across-all-holdings cap was silently acting as a recency filter; without a window a critical pair could fire "tighten your stop" for up to `NEWS_MAX_AGE_DAYS`). Also scopes which headlines the Home LLM noise filter re-scores. 2 would roughly double how long a card lingers. Plan: `docs/plans/held-news-coverage.md`. |
| `NEWS_SEARCH_FETCH_COUNT` | 30 | Operational: how many results `yf.Search` is asked for per ticker before the `relatedTickers` filter keeps only items tagged with that ticker (the search is text-based, so a smaller request leaves too few tagged items for names like NOW/APP). Up to 10 survive (`news_feed.NEWS_KEEP_PER_TICKER`). |
| `NEWS_FEED_OUTAGE_MIN_TICKERS` | 5 | **Owner decision 2026-10-16 (news-feed restore, D-2).** `news_feed.feed_state` reads a run as a news-feed **outage** when at least this many tickers were fetched live (status ok / none / error — `cached` and missing don't count) and none returned a headline; fewer live fetches with none read `thin`. An outage fails the premarket / scan / intraday cron lane (red heartbeat, 🩺 check ①, failure email) while the lane still does its work and sends its emails. Changes disclosure and the heartbeat only — gates nothing. **Since 2026-12-05 (R1-A, NewsPartialUnderFive)** 🏠 Home's news warning (`news_feed.brief_news_disclosure`) also names 1 to this-many-minus-one held or Grow Today names whose news couldn't be fetched (error / cached / missing status); at this count or more it keeps the counted "partly unavailable" line. The threshold itself is unchanged. |
| `ANALYST_COVERAGE_FRESH_DAYS` | 30 | Analyst Coverage (F-154) — a saved report stays in the "recent" Ideas Inbox view this many days. Awareness-layer knob, not a gate |
| `ANALYST_MIN_UPSIDE_PCT` | 15 | Reserved for the Phase-2 Brief chip (avg-PT upside to surface a held-name analyst nudge); UNUSED in Phase 1 |
| `ANALYST_CONSENSUS_STRONG_BUY_FRAC` / `_BUY_FRAC` / `_SELL_FRAC` | 0.80 / 0.50 / 0.50 | Consensus **label** boundaries (fractions of rated firms) that classify the firm rating distribution into Strong Buy / Buy / Sell / Hold / Mixed. **Display-only classifications — NOT decision thresholds; never gate or score** |
| `RANK_TIER_TOP_DECILE_PCTL` / `RANK_TIER_TOP_QUARTILE_PCTL` / `RANK_TIER_ABOVE_MEDIAN_PCTL` / `RANK_TIER_BELOW_MEDIAN_PCTL` / `RANK_TIER_BOTTOM_QUARTILE_PCTL` | 90 / 75 / 50 / 25 / 10 | `ranking.tier_label()`'s percentile bands classifying a holding's rank vs the scanned universe. Display classification only — never gates or scores |
| `SIGNAL_DRIVER_GAP_PTS` | 15 | 📡 Signals → Score Breakdown primary-driver box (`signal_driver.driver_diagnosis`), **review cards only** (not Add / Trim) and only when the technical score is measured. Business Quality is "weak" by the same rule the card's Recommended Action uses (`signal_driver.bq_weak`: BQ < `COMPOSITE_HOLD`). Technical more than this above a weak BQ → **business quality weakness** (🔴, act with more urgency); BQ more than this above Technical and not weak → **technical weakness only** (🟡); otherwise **no single driver** (⚠️). Display wording only, no gate. The value is the former bare `15` literal in app.py; before 2026-10-27 the two outcomes were swapped (seen live on TSLA: Technical 62 / BQ 32 read "Technical weakness only") and the box used its own rule that could contradict the Recommended Action. |
| `THESIS_REVIEW_MAX_TOKENS` | 1000 | Max LLM **output** tokens for one thesis review (`thesis_advisor.review_thesis`, 🧠 AI Insights and the weekly cron batch) and one earnings thesis update (`generate_earnings_thesis_update`). Both parse a trailing Verdict line, so a reply cut off at `max_tokens` is dropped rather than saved. Raised from a 300 literal (2026-10-27, owner Option A) after a live ⚙️ App Settings Test role on Sonnet 5.5 used 363 of 390 tokens (300 × `llm.MODERN_TOKEN_FACTOR` 1.3) in 3.7 s. `max_tokens` is a ceiling, so reply length is unchanged; a reply that would have been cut off is now kept instead of dropped. Plumbing knob, billed per token generated. A reply using the full 1,300 tokens has not been timed against `LLM_REQUEST_TIMEOUT_SEC` (30 s; it may be slower on Opus 5.5, whose JSON mode can't turn thinking off); a timeout fails like a cut-off: dropped, not saved. `draft_thesis` stays at 300 (narrative: a cut-off draft keeps its text). |
| `ANALYST_EXTRACT_MAX_TOKENS` | 8000 | Max LLM **output** tokens for one Ideas-Inbox extraction (`analyst_intel.extract_report`). Sized so a CNBC "biggest analyst calls" roundup of 20-30 separate calls fits without the JSON array truncating mid-record (which failed as a silent "extraction failed"). Plumbing knob — billed per token generated, so free for small pastes |
| `ANALYST_EXTRACT_TIMEOUT_SEC` | 90 | Per-call timeout for one Ideas-Inbox extraction — overrides the shared 30s `LLM_REQUEST_TIMEOUT_SEC`. A big roundup makes the model generate several thousand tokens, which runs past 30s → the request times out and looks identical to a parse failure (the actual cause of the roundup bug, once truncation was ruled out by the token bump). On any failure `analyst_intel.LAST_EXTRACT_ERROR` records the real exception and the Ideas Inbox surfaces it as a "Details:" caption instead of a blind error |
| `LLM_EVAL_CRITERIA_VERSION` / `LLM_EVAL_MAX_AGE_DAYS` / `LLM_EVAL_MAX_FAILURE_PCT` | 2 / 14 / 5.0 | **Owner decision U1, 2026-11-01** (`docs/plans/llm-model-routing.md` §17). ⚙️ App Settings enables Save for a decision role (`score` / `filter` / `extract_trigger`) only when a stored `llm_role_evals` row for that exact model + effort passed every `LLM_EVAL_*` limit, ran under the current criteria version and is at most 14 days old (a boundary value passes). Failure %: `score` = candidate calls that error, time out or return an unparseable reply (the eval retries only a rate-limit / server / connection error once; timeouts, refusals, cut-off and unparseable replies count; an incomplete array keeps VADER for the missing headlines and shows up in the shift metrics); `filter` = items with no valid score after the eval's one retry; `extract_trigger` = parse failures. Any change to an `LLM_EVAL_*` value must bump `LLM_EVAL_CRITERIA_VERSION`, which makes every stored eval stale. Version 2 (2026-11-01, owner U3): the eval's "invented price" definition became the shared strict extractor `trigger_price_check.price_mentions`. |
| `LLM_EVAL_SCORE_LOOKBACK_DAYS` / `LLM_EVAL_SCORE_MIN_TICKER_DAYS` | 30 / 200 | `score` eval sample: stored `sentiment_llm_cache` rows from the last 30 days (today excluded) made by the current model; fewer than 200 = no verdict (fails). |
| `LLM_EVAL_SCORE_MAX_MEAN_SHIFT_PTS` / `LLM_EVAL_SCORE_MAX_MEAN_ABS_SHIFT_PTS` / `LLM_EVAL_SCORE_MAX_SELF_SPREAD_PTS` | 0.5 / 1.0 / 0.5 | Composite points moved by the candidate's news sentiment vs the current model. Bias and disagreement are net of the noise floor (current model re-run against itself): systematic bias (\|signed mean\|), overall disagreement (mean \|shift\|), and candidate run-to-run spread (raw mean \|run A − run B\|, not net of the noise floor). Sentiment is 10% of the composite and each headline's AI shift is capped at `SENTIMENT_LLM_MAX_SWING`, so any model change moves a composite by at most 5.0 points. |
| `LLM_EVAL_SCORE_MAX_BAND_CROSS_PCT` / `LLM_EVAL_SCORE_MAX_BUY_ENTRY_CROSS_PCT` | 2.0 / 1.0 | Net % of held ticker-days whose composite band changes (`COMPOSITE_HOLD` / `COMPOSITE_BUY` / `COMPOSITE_STRONG_BUY`), and net % newly crossing UP into ≥ `COMPOSITE_BUY`. The Buy-entry limit is the tightest because it loosens entries. |
| `LLM_EVAL_SCORE_MAX_CUMULATIVE_SHIFT_PTS` | 1.0 | Owner decision U6: \|sum of signed mean shifts\| across successive `score` switches, since each eval measures only against the previous model. |
| `LLM_SCORE_CODE_DEFAULT_SHIFT_PTS` | 0.0453 | The cumulative `score` shift (composite points, signed, measured from the Haiku 4.5 drift origin `sentiment_cache.LEGACY_CACHE_MODEL`) of the model and effort in `llm.CODE_DEFAULTS["score"]` / `llm.CODE_DEFAULT_EFFORTS["score"]`. Read when no decision entry exists (`llm_decision_settings.score_cumulative_for`) and written by a score Reset, so falling back to the code default carries that model's real drift instead of restarting at 0. 0.0453 = the live score entry's `cumulative_shift_pts` (eval #12 `mean_shift_net`, Haiku 5.5 / low; owner SQL 2026-12-19). Re-measure whenever the default pair moves. Not an `LLM_EVAL_*` name on purpose: changing it needs no eval criteria-version bump. (LLM-1, docs/plans/llm-model-routing.md §18.) |
| `LLM_HEALTH_ERROR_WARN_PCT` | 5.0 | 🩺 System Trust → AI models, "Cron lanes" table (F-350): a (role, lane, model) group is amber when its errors are at least this % of its calls over `LLM_HEALTH_WINDOW_DAYS`, and only with at least `LLM_HEALTH_MIN_CALLS` calls (`llm_health.summarize`). Display only: never blocks, switches or emails. Owner Q9 2026-12-19 (plan `docs/plans/llm-model-routing.md` §18.2 item 2). |
| `LLM_HEALTH_MIN_CALLS` | 20 | Fewest calls in the window before a group's error % is judged; below it the row reads "too few calls" (`llm_health.summarize`). Owner Q9 2026-12-19. |
| `LLM_HEALTH_WINDOW_DAYS` | 7 | ET calendar days, today included, that the "Cron lanes" table on 🩺 System Trust → AI models sums over (`llm_role_health.run_date`). Owner Q9 2026-12-19. |
| `LLM_SCORE_DRIFT_WINDOW_DAYS` | 30 | UTC score dates, today included, that 🩺 System Trust → AI models' score drift readout reads from `sentiment_llm_cache` (`score_drift.window_bounds`; F-351). Display only, no marker (owner Q11 2026-12-19, plan `docs/plans/llm-model-routing.md` §18.2 item 3). |
| `LLM_MONITOR_EVERY_DAYS` | 28 | ET calendar days since a role's last completed (clean or finding) monthly check before the Saturday maintenance lane runs it again (`llm_eval_monitor.due_roles`; F-352). A check that couldn't run doesn't reset the clock, so the role is retried the next Saturday. Owner Q6 2026-12-19. |
| `LLM_MONITOR_STALE_DAYS` | 35 | Age in days of a role's last completed monthly check at which 🩺 System Trust → AI models turns its line amber (F-352). One on-time cycle (four Saturdays) stays below it. |
| `LLM_MONITOR_SCORE_MAX_ROWS` | 250 | Stored `sentiment_llm_cache` ticker-days the monthly check re-scores for `score` (fixed-seed subsample; F-352). A verdict needs at least `LLM_EVAL_SCORE_MIN_TICKER_DAYS` (200) re-scored in all three runs (owner U2 2026-12-19), else "couldn't run". |
| `LLM_MONITOR_FILTER_MAX_HEADLINES` | 300 | Negative headlines the monthly check scores three times for `filter` (F-352); fewer than `LLM_EVAL_FILTER_MIN_HEADLINES` (150) compared reads "couldn't run" (owner U2 2026-12-19). |
| `LLM_MONITOR_SCORE_MAX_DRIFT_PTS` | 0.5 | Monthly check, `score` finding (F-352): \|`mean_shift_current`\| (signed average composite points the current model's re-scores move from the scores it stored) above this means the model or the score prompt changed since they were scored; the boundary is clean. Owner Q12 + U1 2026-12-19; same scale as `LLM_EVAL_SCORE_MAX_MEAN_SHIFT_PTS`. A finding is an email and a System Trust line; nothing is switched. |
| `LLM_EVAL_FILTER_MIN_HEADLINES` / `LLM_EVAL_FILTER_MAX_LOOSEN_PCT` / `LLM_EVAL_FILTER_MAX_CRITICAL_RELEASE_PCT` | 150 / 5.0 / 2.0 | `filter` is suppress-only, so a more lenient model releases protective news cards. Sample: ≥ 150 negative headlines scored in every run (else fails); a headline with no valid score in any run, after one retry of its batch, is excluded and counted. Limits, net of the noise floor: % whose alert tier gets less severe, and % moving from critical to above the warn line, both over the compared negative headlines (not only the critical ones). |
| `PREMORTEM_TRIGGER_PRICE_TOL` | $0.01 | **Owner decision U1, 2026-11-01.** Production's in-text price check (`trigger_price_check`): the AI's checkable Pre-Mortem price must appear as a numeral in the investor's own commitment within this many dollars (<=), else no trigger is saved (it is not monitored or used as the R-Multiple declared stop) and the confirm screen says so. Deliberately separate from the eval's `LLM_EVAL_TRIGGER_PRICE_TOL`. |
| `LLM_EVAL_TRIGGER_PRICE_TOL` / `LLM_EVAL_TRIGGER_MAX_INVENTED` / `LLM_EVAL_TRIGGER_MAX_WRONG_DIRECTION` / `LLM_EVAL_TRIGGER_MAX_WRONG_PRICE` / `LLM_EVAL_TRIGGER_MAX_MISSES` / `LLM_EVAL_TRIGGER_MAX_REAL_DISAGREE` | $0.01 / 0 / 0 / 0 / 1 / 1 | `extract_trigger`: the Pre-Mortem price becomes the permanent R-Multiple declared stop, saved without confirmation. Counts are summed over both runs. On a hand-labelled fixture and real past trades (a trade with no stored trigger direction is unlabelled: only invented prices and parse failures count): no invented price, no reversed direction, no fixture price off by more than $0.01; at most 1 fixture miss and 1 other real-trade disagreement. |
| `ANALYST_ACCURACY_DIRECTION_DAYS` | 30 | Research Scorecard (F-154c): measurement window (days after article_date) for Buy/Sell directional accuracy classification. Display-only — never gates or scores |
| `ANALYST_ACCURACY_PT_HIT_PCT` | 0.75 | Research Scorecard: fraction of avg_pt that the window's intra-period **HIGH** must reach to count as a PT "hit" (not the endpoint close). Accounts for the short 30-day window; a genuine 75% touch is a real event, whereas a lucky endpoint price is noise-sensitive. Display-only |
| `ANALYST_ACCURACY_LEADERBOARD_MIN_CALLS` | 2 | Research Scorecard: minimum calls per firm to appear on the Firm Leaderboard. Suppresses single-call noise |
| `ANALYST_ACCURACY_HIGHLIGHTS_MIN_EVALUABLE` | 5 | Research Scorecard: minimum evaluable calls (status ∈ {hit, miss}) before showing the Best & Worst Calls highlight cards. Defers display until enough signal exists |
| `ANALYST_CALIBRATION_MIN_CASES` | 5 | Research Scorecard Phase 3 (Engine vs Analyst Calibration 2×2): minimum cases in a disagreement cell (analyst/engine disagreed at save time) before showing an "engine right N / analyst right M" verdict — below it, the cell shows counts + avg return only. Display-only, never gates/scores |
| `COMPOSITE_BUY` | 65 | Buy boundary — used for entry AND add-to-winner (aligned) |
| `COMPOSITE_STRONG_BUY` | 75 | Strong Buy boundary. Also the fund buy bar (EtfBuyBarSplit, F-396, 2026-12-29): a fund is a buy only at an `etf_total` of 75 or more, on 🏠 Grow Today (`etf_candidates.etf_newpick_eligible`) and on every page (`fund_buy_bar.score_legs` via `entry_eligibility.check_fund_bar`); inclusive. |
| `COMPOSITE_HOLD` | 44 | Hold floor; below this = "Sell zone" |
| `COMPOSITE_SELL` | 30 | Sell floor; below this = "Strong Sell zone". Used by exit-urgency routing in `portfolio.py` (TRIM urgency = high when score < COMPOSITE_SELL). |
| `COMPOSITE_FIRMNESS_MARGIN` | 3 | Firmness-badge band on 🆕 New Positions to Initiate (F-236): a `new_pick` whose composite is within this many points of its tier floor (`COMPOSITE_STRONG_BUY`=75 or `COMPOSITE_BUY`=65) is badged "at the line" (a normal intraday reprice could flip it), else "firm". **Display-only — does NOT gate, suppress, or reorder any recommendation.** Same non-gating status as the analyst-consensus / correlation-diversifier labels. |
| `SCAN_TOP_PICK_MIN_COMPOSITE` | 70 | Morning scan lane (cron email) — min composite score for the #1 pick to feature with full "Act on" action framing. Below this it still appears but carries a "moderate" label rather than high-conviction directive. Email-presentation only; never gates in-app recommendations. |
| `PERF_ALPHA_BAND_PCT` | 5.0 | ± alpha band (pp vs benchmark) classifying a position as Outperforming / In Line / Underperforming on the Performance + Relative-Strength views (Portfolio Overview). **Display/awareness classification — never a gate or score** (QW8, 2026-07-15). Since 2026-11-22 (PerfWindowCollapse) it is also the band in `perf_advisor.compute_attribution` (replacing the bare 5) that sets 📊 Diagnostics' Alpha Generator / Sector Rider / Alpha Destroyer category, and that category picks the position card's title, metrics, and the order within a decision state; every card's decision line is 🏠 Act Today's call for the name (`held_sell_relay.decide`, `build_perf_recommendations(decisions=...)`), never a function of this band. Changing it moves the category, not a sale. |
| `PERF_SECTOR_ALPHA_PCT` | 3.0 | How far (pp) a position must beat its sector fund, once it has beaten SPY by `PERF_ALPHA_BAND_PCT`, to be an Alpha Generator rather than a Sector Rider in `perf_advisor.compute_attribution` (📊 Diagnostics). **Display-only category boundary — never a gate or score.** Moved out of a bare `3` unchanged (PerfDiagSellZoneEitherOr C1). |
| `FUNDAMENTALS_GATE_MIN_METRICS` | 1 | Min core fundamental metrics required to trust the verdict; below it the verdict is withheld (not scored on a fabricated neutral 50) |
| `FUNDAMENTALS_CACHE_MAX_AGE_DAYS` | 7 | Max age the persistent last-known-good fundamentals fallback (Supabase `fundamentals_cache`) stays valid; beyond it the verdict withholds again rather than serving stale data |
| `STOP_TIGHTEN_MIN_GAIN_PCT` | 8.0 | Min P&L before a still-has-room position (gap 3–8% to stop) is nudged to tighten — flat/new positions aren't micromanaged (anti-churn / §2B persona) |
| `STOP_RAISE_MIN_STEP_PCT` | 1.0 | Min raise (% of price, new stop − current stop) before a Review "raise stop" card fires, critical gap included; stops the trailing recommendation re-firing for a trivial raise (TSLA 2026-10-27: $1.59 ≈ 0.4% on a same-day manual stop) |
| `POSITION_SETTLING_DAYS` | 10 | Held < this = "settling" lifecycle state → routine stop-tighten nudges suppressed (settling grace); exits/critical never suppressed |
| `POSITION_AT_RISK_GAP_PCT` / `POSITION_WINNING_PNL_PCT` | 3.0 / 8.0 | Lifecycle thresholds: gap ≤3% = at_risk; P&L ≥8% (and healthy) = winning |
| `ALERT_PNL_PROFIT_TAKE_PCT` / `ALERT_PNL_STOP_LOSS_PCT` | 15.0 / -8.0 | `portfolio.alerts()`: bearish signal + P&L above/below these = "consider partial profits" warning / danger-level alert. Named per 2026-07-29 audit H3 (were bare literals) |
| `SECTOR_REDUCE_TRIGGER` | 20.0 | `portfolio.diversification_recommendations()`: the 📡 Signals 🧩 Diversification sector card appears when a sector's weight S is above it. Since 2026-12-25 (F-383) it sizes no trim and states the sector cap's decision (`sector_trigger_text.card_state`, `show_size` False in every band): `trim` (the Risk Advisor's HIGH rec, the largest sector at or above `SECTOR_TRIM_TRIGGER`) points to Today's Brief; `at_cap` / `second_at_cap` say new buys are held and no trim (the largest sector is trimmed only from the trigger; a second sector never); `under_cap` says no trim; `other` says the unclassified bucket is outside the cap; `unchecked` (an unreadable `_risk_advisor_recs_cache`) says no sector decision. Was: an early-awareness REDUCE card sizing (S − T) / (1 − T/100) (bug SecTrig, 2026-11-03); `reduce_pct` / `reduce_dollars` are still computed with no displayed caller |
| `REBALANCE_TRIM_PNL_PCT` | 20.0 | `portfolio.rebalance_actions()`: oversized position (`SINGLE_NAME_TRIM_TRIGGER`) + gain above this = trim candidate. Named per audit H3 |
| `TOLERANCE_OK` / `TOLERANCE_WATCH` | 2.0 / 5.0 | ⚖️ Rebalancing Advisor drift bands, in percentage points of weight vs target (`rebalancer.compute_drift`): ≤ `TOLERANCE_OK` = in tolerance; up to `TOLERANCE_WATCH` = watch (`DRIFTING`); above it = `OVERWEIGHT` / `UNDERWEIGHT` (were `TRIM` / `ADD` until 2026-12-22, F-371). Since F-371 every row more than `TOLERANCE_OK` over target states Act Today's decision (no trim is sized) and counts in "Overweight"; "In tolerance" counts the ≤ `TOLERANCE_OK` names only (owner, 2026-10-22). Moved from `rebalancer.py` to `constants.py` 2026-10-22, values unchanged |
| `REBALANCE_ADD_MIN_SCORE` / `REBALANCE_ADD_UNDERSIZED_PCT` | 70 / 5.0 | `portfolio.rebalance_actions()`: Strong Buy + undersized (< `REBALANCE_ADD_UNDERSIZED_PCT` weight) + composite above `REBALANCE_ADD_MIN_SCORE` = the "High-Conviction Position Undersized" card. It suggests no size (S-D C6, 2026-10-23: the add is Grow Today's call, sized on 📈 Analysis); `REBALANCE_ADD_TARGET_WEIGHT_PCT` (8.0) was removed then, since it only fed an unused dollar figure. Named per audit H3 — `REBALANCE_ADD_MIN_SCORE` may be redundant given the adjacent "Strong Buy" check already implies composite ≥ `COMPOSITE_STRONG_BUY` (75); kept as-is pending a deliberate policy review. `REBALANCE_ADD_UNDERSIZED_PCT` itself was still a bare `w < 5` literal until the 2026-08-04 audit — the docs already described it as extracted, the code hadn't caught up |
| `REBALANCE_REVIEW_GAP_PCT` | 5.0 | `portfolio.rebalance_actions()`: bearish signal + profitable + gap below this (or unknown) = high urgency. Named per audit H3 |
| `BUCKET_CRITICAL_NEWS_IS_ACT` / `BUCKET_TIGHTEN_ONLY_IS_ACT` | True / False | Act-vs-Awareness borderline routing (calm advisor 2B): critical news → Act; stop-raise nudges → Awareness. Flip a flag to move the item between buckets with no code change |
| `HYSTERESIS_COMPOSITE_DELTA` | 4.0 | Calm advisor 2C: `\|today − yesterday\|` composite ≤ this (and verdict unchanged) → a Grow-Today pick gets a "↔ Steady vs yesterday" chip. Annotate-only — never suppresses a pick |
| `UNCLASSIFIED_SECTOR` | "Other" | The catch-all bucket a holding lands in with no curated `TICKER_SECTORS` mapping, no provider `.info` sector, AND no cached sector (`sector_cache`, §6.16 — the fallback that keeps a name classified through a thin-`.info` day). NOT a real correlated sector — concentration gates exclude it (a "Hard Cap Breach on Other" is a classification artifact, not a risk) |
| `MACRO_BROAD_EXPOSURE_PCT` | 60.0 | Affected-sector exposure at/above which a HIGH-impact macro event is treated as portfolio-wide (NFP/CPI/Fed). The pre-event trim downgrades to an awareness WATCH ("hold through") instead of a token single-name trim — the sized trim is reserved for sector-concentrated events |
| `ADD_WINNER_COOLDOWN_DAYS` | 10 | After the user adds shares to a position (a buy lot within this window), add-to-winner nudges for that name are suppressed — "don't grow a position you just changed." Aligned with `POSITION_SETTLING_DAYS`. None days-since-last-buy (no journal) → no cooldown |
| `RR_ENTRY_MIN` | 2.0 | Min reward:risk for a favourable entry. Hard-gates Watchlist ENTER_NOW (G-13). Since 2026-12-21 (F-357, `entry_rr_hold`) it also holds a not-held Buy outside Grow Today's lane on 📈 Analysis and 🔍 Research a Stock (no size; was a caveat, F-43b); Grow Today's own names wait for G-32. Since 2026-10-23 also the R:R bar for the Diversification Advisor and Rebalancer redeploy headlines' "genuine entry" (`rr_readout.redeploy_headline`); since 2026-10-29 that entry is only called on a readable bull day with no data-trust hold (`entry_posture.redeploy_call`), otherwise it defers to Grow Today |
| `ENTRY_STRETCH_MAX_ATR` | 3.5 | Entry stretch limit (G-40, B3 entry timing, `docs/plans/entry-timing.md`; F-374). A not-held new entry outside 🏠 Grow Today's lane (`entry_rr_hold.in_lane`; unknown = the check applies) is held while (price − SMA20) / ATR14, both from completed daily bars before today (`entry_stretch.measure`), is strictly above this, on 📋 Watchlist (app and the cron scan lane), 📈 Analysis, 🏠 Research a Stock and the redeploy headlines (`entry_eligibility.check_stretch`, last in `DEFAULT_CHECKS`). An unmeasurable stretch holds as the abstention `stretch_unread`. Grow Today's own check list does not run it. 3.5 by the C0 readout's pre-registered pick rule (not enough data at 3.0; owner 2026-12-21); fixed at ship, never moved after data is seen |
| `ENTRY_STRETCH_SMA_BARS` | 20 | The entry stretch measure's average window (completed daily bars; C0 pre-registered) |
| `ENTRY_STRETCH_ATR_BARS` | 14 | The entry stretch measure's ATR window (completed daily bars; C0 pre-registered) |
| `ENTRY_DETERIORATION_HOLD_TIER` | "EXIT" | Own-chart buy hold (D1, owner 2026-12-28, revised 2026-12-29; G-42 / G-42g once wired; `stock_analyzer/own_chart_hold.py`). A not-held new buy is held while the name's OWN chart reads EXIT at the live price: the drop from its 63-bar high (completed bars, `DETERIORATION_PEAK_FALLBACK_BARS`) is at or past the ATR-scaled EXIT line (min(max(`DETERIORATION_EXIT_DD_PCT` 12.0, `DETERIORATION_ATR_MULT_EXIT` 3.5 × ATR%), `DETERIORATION_EXIT_DD_CEILING` 20.0)) AND the price is under its 50-day average (`DETERIORATION_TREND_MA`), read with no S&P input, so TRIM can't fire on a candidate. The hold lifts at the first price where the read is no longer EXIT (owner Q1 = the line). Supported values: "EXIT" (live) and None (retired by an owner-approved retire read; no hold, no note). WATCH / TRIM are never held (owner D2). Once D1 C2 / C3 wire it (unwired since C1, 2026-12-29), those five `DETERIORATION_*` values also move this buy hold, so a change to any of them is a buy-policy change too. |
| `RR_FAVOURABLE_MIN` / `RR_MARGINAL_MIN` | 2.5 / 2.0 (`= RR_ENTRY_MIN`) | DISPLAY bands only, not a gate (`rr_readout.rr_quality`): the Analysis Trade Plan's "✅ Favourable / ⚠️ Marginal / ❌ Poor" R:R label and the Diversification Advisor card's R:R icon. Named 2026-10-23 from bare literals (2.5 / 1.5). **Owner decision 2026-10-23: `RR_MARGINAL_MIN` 1.5 → 2.0 (aliased to `RR_ENTRY_MIN`)**, because the ⚠️ band straddled the entry minimum (live: OXY R:R 1.8, which fails entry, and CVX 2.3, headlined as a genuine entry, both showed ⚠️). Now ❌ = below the entry minimum, ⚠️ = an entry but not favourable, ✅ ≥ 2.5 |
| `WATCHLIST_READINESS_SCORE_PARTIAL` / `WATCHLIST_READINESS_RR_PARTIAL` / `WATCHLIST_READINESS_EARN_CLEAR_DAYS` / `WATCHLIST_READINESS_EARN_NEAR_DAYS` | 55 / 1.5 / 14 / 7 (`= EARNINGS_IMMINENT_DAYS`) | Watchlist readiness % partial-credit boundaries (`watchlist_advisor._card`): DISPLAY / SORT only, not a gate (ENTER_NOW gates on `COMPOSITE_BUY` / `RR_ENTRY_MIN`). Named 2026-10-28 from bare literals, values unchanged. Score >= 55 (below `COMPOSITE_BUY`) earns partial credit; R:R >= 1.5 (below `RR_ENTRY_MIN`) earns partial credit, deliberately still 1.5 although `RR_MARGINAL_MIN` moved to 2.0 (owner decision 2026-10-28: a 1.5-2.0 R:R is "closer to ready", not an entry); no earnings date or more than 14 days out = full credit, more than 7 = half (`WATCHLIST_READINESS_EARN_NEAR_DAYS` aliases `EARNINGS_IMMINENT_DAYS`, the window that drives HOLD_OFF_EARNINGS, so the two can't diverge) |
| `WATCHLIST_NEAR_ZONE_PCT` / `WATCHLIST_APPROACHING_ZONE_PCT` | 3.0 / 8.0 | Watchlist entry-zone proximity (`watchlist_advisor`), % above the entry-zone top (`pct_above` from `_pct_from_entry`). Decision-bearing; named 2026-10-28 from bare literals, values unchanged. NEAR_ZONE: price up to 3% above the zone top still counts as "in zone" for the ENTER_NOW gate (together with `COMPOSITE_BUY` + `RR_ENTRY_MIN`), so it widens ENTER_NOW's "in zone" by up to 3% above the zone top. APPROACHING_ZONE: up to 8% above the zone top = NEAR_ENTRY ("Approaching Entry Zone"). `pct_above` is negative below the zone top, so any price below the zone (even below `entry_lo`) also counts as near-zone. The live zone is centred on today's price (`bundle_loader` → `targets.entry_zone(price, atr)`), so in production these bands rarely bind |
| `WATCHLIST_CONSTRUCTIVE_SCORE` | 55 | Watchlist "constructive setup" composite (`watchlist_advisor`). With earnings inside `EARNINGS_IMMINENT_DAYS`, a score at or above it gets HOLD_OFF_EARNINGS ("Good Setup, But Earnings in Nd" at or above `COMPOSITE_BUY`, "Constructive, But Earnings in Nd" below it); below it the name falls through to WAIT_CATALYST. Never makes an entry (ENTER_NOW needs `COMPOSITE_BUY`); must stay ≤ `COMPOSITE_BUY` so HOLD_OFF (checked before ENTER_NOW) shields every entry-eligible name in the window. Also sets that card's MEDIUM priority, sort rank and the 📋 Watchlist Hold-Off count / filter. The REMOVE card's "recovers above N" price-alert advice cites the same bar. Named 2026-10-28 from bare literals, value unchanged; distinct from `WATCHLIST_READINESS_SCORE_PARTIAL` (same value, display-only) |
| `TARGETS_ENTRY_ZONE_LOW_ATR_FRAC` / `TARGETS_ENTRY_ZONE_HIGH_ATR_FRAC` | 0.25 / 0.10 | `targets.entry_zone()`: entry band = price − 0.25 × ATR … price + 0.10 × ATR. One level upstream of `RR_ENTRY_MIN` above (which is the R:R gate). Since 2026-12-28 (owner, PickZoneGuardEmailOnly option E) the band is also the top pick's stated buy bounds: the morning email and 🏠 Grow Today state "Buy today: ~N shares between $lo and $hi · stop $S" and the 11:30 pull-back card "at $hi or less, while above the $S stop" (`pick_order.order_line` / `order_text`; no line without shares). Values unchanged; a change moves the owner's buy limit (policy) |
| `TARGETS_52W_HIGH_FALLBACK_MULT` / `TARGETS_52W_LOW_FALLBACK_MULT` | 1.3 / 0.7 | `targets.compute_price_targets()`: fallback 52-week high/low (× current price) when financials data is missing |
| `TARGETS_SUPPORT_FALLBACK_MULT` | 0.88 | `compute_price_targets()`: fallback nearest-support (× current price) when no local low is found |
| `TARGETS_MODEST_UPSIDE_MULT` | 1.10 | `compute_price_targets()`: generic "modest 10% upside" placeholder, shared by the base-target candidate list and the bull-target fallback default |
| `TARGETS_BASE_FALLBACK_MULT` | 1.08 | `compute_price_targets()`: base-target fallback (× current price) when no candidate qualifies |
| `TARGETS_BULL_ANALYST_MULT` / `TARGETS_BULL_52W_HIGH_MULT` / `TARGETS_BULL_FLAT_MULT` | 1.20 / 1.12 / 1.25 | `compute_price_targets()`'s three bull-target candidates: extended analyst target, 52w-high breakout, flat upside from current price |
| `TARGETS_BEAR_ATR_MULT` | 6.0 | `compute_price_targets()`: bear floor = price − this × ATR (~1.5 monthly adverse moves) |
| `TARGETS_BEAR_SUPPORT_CUSHION_MULT` / `TARGETS_BEAR_52W_LOW_CUSHION_MULT` | 0.98 / 1.03 | `compute_price_targets()`'s bear-floor candidates: nearest support / 52w-low, each with a small cushion. **Only candidates strictly below the price count (2026-10-22):** within 3% of the 52w low, the low × 1.03 candidate sat above the price and showed the bear case as a gain (FSLR: Bear $173.66 at $171.25). With no candidate below the price, the bear falls back to price × `TARGETS_SUPPORT_FALLBACK_MULT` × `TARGETS_BEAR_SUPPORT_CUSHION_MULT` |
| `WATCHLIST_STALE_DAYS` | 30 | Watchlist Resurrection (F-203, O4): a watchlist ticker added at least this many days ago that is now ENTER_NOW/NEAR_ENTRY and not already held is flagged as plausibly forgotten — a memory-jog caption, never a gate |
| `CATALYST_WATCH_WINDOW_DAYS` | 7 | Forward display window for the 🔔 Catalyst Watch 📡 Radar; each row states the app's call (batch 1b C3d: `buy_call_relay.calendar_row`) |
| `CATALYST_ENTRY_WINDOW_DAYS` | 30 | Forward display window for the 🔔 Catalyst Watch 🧭 Entry Candidates tab (`lookahead_days` of `earnings_advisor.build_earnings_catalyst_candidates`); each candidate states the app's call (batch 1b C3d). Value unchanged from the bare literal it replaced; display window, not a gate |
| `REC_SCORE_MIN_DAYS` | 5 | Min calendar days a rec must be live before its OUTCOME is scored on the Recommendations History page and included in the aggregate metrics (avg outcome / alpha / best / worst). Younger recs display with ⏳ label but are excluded from the scorecard — one session of price wiggle isn't a meaningful outcome. **Measurement-only; never affects what the engine recommends**, only how long the scorecard waits before grading. Safe to tune from observation. |
| `ENGINE_TRACK_MIN_CALLS` | 8 | **Display-only** band threshold for the 🎯 Engine Track Record pointer card (🧾 Summary page, F-229). Below this count of matured acted new_pick calls the card shows "Building history" and withholds any verdict — too few data points for a meaningful track record. NOT an investment gate; never feeds into the recommendation pipeline or composite score. Safe to tune from observation. |
| `ENGINE_TRACK_FIRM_CALLS` | 15 | **Display-only** band threshold. At/above this count the card shows a "firm" verdict (WORKING or LAGGING); between `ENGINE_TRACK_MIN_CALLS` and this value it shows an "EARLY READ" softened verdict. Same caveats as `ENGINE_TRACK_MIN_CALLS`. |
| `PROTECT_TRACK_MIN_CALLS` | 8 | **Display-only** band threshold for the 🛡️ Defense facet (protective EXIT/TRIM calls) of the same 🎯 Engine Track Record pointer card (F-229 Phase 2). Below this count of distinct mature+priced flagged tickers the card shows "Building protective track record" and withholds any verdict. NOT an investment gate; never feeds into any alert, the exit advisor, or the composite score. Safe to tune from observation. |
| `PROTECT_TRACK_FIRM_CALLS` | 15 | **Display-only** band threshold. At/above this count the Defense facet shows a "firm" verdict (VALIDATED or RAN EARLY); between `PROTECT_TRACK_MIN_CALLS` and this value it shows an "EARLY READ" softened verdict. Same caveats as `PROTECT_TRACK_MIN_CALLS`. |
| `GATE_LEDGER_MIN_CALLS` | 8 | **Display-only** band threshold for the Gate Suppression Ledger readout (F-259, "🛑 The Road Not Taken"). Below this count of matured+priced, `counterfactual=true` suppression **calls** for a gate (one call per distinct (ticker, rec_date) — an app row and a cron row for the same ticker and day are one call; owner decision 2026-10-18), the readout shows "building" and withholds a verdict for that `gate_id`. Pre-registered with the user 2026-08-26 (`docs/plans/gate-suppression-ledger.md` §5, "N_min") before any capture data existed. NOT an investment gate; never feeds `risk_advisor`, `exit_advisor`, `daily_briefing`, scoring, or sizing — this readout is a retrospective measurement of the app's own past restraint. Safe to tune from observation. |
| `GATE_LEDGER_FIRM_CALLS` | 15 | **Display-only** band threshold. At/above this count a gate's readout shows a "firm" verdict; between `GATE_LEDGER_MIN_CALLS` and this value it shows "early". Same caveats as `GATE_LEDGER_MIN_CALLS`. |
| `GATE_LEDGER_MIN_TICKERS` | 5 | **Display-only** distinct-ticker floor (§5 "K"). A gate is evaluable only at `GATE_LEDGER_MIN_CALLS` calls **and** this many distinct tickers — without it, one ticker re-recorded daily could reach the call-count floor on a single observation and falsely read as evaluable. Load-bearing to the pre-registered §5 retirement test; do not change without re-deriving that test's validity. |
| `GATE_LEDGER_HORIZON_TRADING_DAYS` | 30 | Forward-alpha measurement window (§5 "H") for the Gate Suppression Ledger readout — how many NYSE trading sessions after `rec_date` a suppressed pick's alpha vs SPY is measured, via `predictive_analytics.forward_alpha_at_horizon` (reused, not re-implemented). Load-bearing to the pre-registered §5 retirement test; do not change without re-deriving that test's validity. |
| `REC_OUTCOME_MIN_CALLS` | 8 | **Display-only** band threshold for the Recommendation Outcomes readout (F-273 Phase 1b/2, `rec_events` + `rec_events_readout.py`, `docs/plans/recommendation-outcomes-measurement.md` §10/§11). Below this count of matured, evaluable rows for a `rec_type` (rebal_trim/beta_trim/diversify_add), that type's arm shows "building" and withholds a verdict. NOT an investment gate; never feeds `risk_advisor`, `exit_advisor`, `daily_briefing`, scoring, or sizing — retrospective measurement only. Safe to tune from observation. |
| `REC_OUTCOME_FIRM_CALLS` | 15 | **Display-only** band threshold. At/above this count a `rec_type`'s arm shows a "firm" verdict; between `REC_OUTCOME_MIN_CALLS` and this value it shows "early". Same caveats as `REC_OUTCOME_MIN_CALLS`. |
| `REC_OUTCOME_MIN_TICKERS` | 5 | **Display-only** distinct-ticker floor. A `rec_type`/acted-or-skipped arm is evaluable only at `REC_OUTCOME_MIN_CALLS` rows **and** this many distinct tickers, mirroring `GATE_LEDGER_MIN_TICKERS` — one ticker re-recorded daily can't fake evaluability. Load-bearing to the pre-registered §11 retirement test; do not change without re-deriving that test's validity. |
| `REC_OUTCOME_HORIZON_TRADING_DAYS` | 30 | Forward measurement window — how many NYSE trading sessions after `fired_date` a rebal_trim/beta_trim/diversify_add episode's outcome (predicted-vs-realized portfolio metric, or candidate-return-vs-SPY for diversify_add) is read from `portfolio_risk_snapshots` / priced via `predictive_analytics.forward_alpha_at_horizon`. Load-bearing to the pre-registered §11 retirement test; do not change without re-deriving that test's validity. |
| `REC_OUTCOME_ACTION_WINDOW_TRADING_DAYS` | 10 | Trading-day window after a `rec_events` row fires within which a matching trade (same ticker, correct direction) still counts as "acted on" that call — a `trigger_type` match is a confirming boost only, never required. Ratified 2026-09-15 (§11). Not an investment gate — attribution-only. |
| `ENTRY_CALL_ACTION_WINDOW_TRADING_DAYS` | 2 | The shared "acted on an entry call" rule (`entry_call_action.py`, `docs/plans/acted-rule-and-report-periods.md` U4, owner 2026-11-17). A `new_pick` / `add_winner` / `enter_now` call (an `enter_now` with `already_held` excluded) counts as acted when a BUY of the same ticker has an ET date (of the re-anchored `traded_at`) from the call's `rec_date` through `rec_date` + this many NYSE sessions, inclusive. `trigger_type` = RECOMMENDATION is a confirmation only, never required; a SELL never credits. A report judges trades only up to its own period end: a call whose window ends after it reads "still open", never "missed". At 2, a Friday call bought the next Monday is acted, and MRVL's 10-06 / 10-07 calls stay not acted (first BUY 10-13). The weekly debrief and the monthly Decision Review read it from C3 / C4; until then nothing on screen does. Recs History's same-day `match_recs_to_trades` is unchanged. Versioned by `entry_call_action.ACTED_RULE_VERSION`. Measurement-only: never gates, sizes or suppresses a recommendation. |
| `SELF_TRACK_MATCH_LOOKBACK_DAYS` | 3 | My Edge → 🧭 Self vs Engine — a BUY counts as `app_aligned` only if a matching `new_pick`/`buy_candidate` recommendation exists within this many days before (inclusive) the trade date; a rec further back is a distinct, later decision, and a rec dated after the trade never counts (no lookahead). Measurement-only — never gates, sizes, or suppresses a recommendation. User chose the tighter 3-day option over looser 5/10-day alternatives, 2026-08-06. |
| `SELF_TRACK_RELIABLE_LOG_START` | 2026-08-06 | My Edge → 🧭 Self vs Engine — ship date of the cron-side recommendation-logging fix (`cron_runner.py._run_scan` now persists today's `new_pick` rows even on days with no interactive session). Before this date, an in-scope ticker (universe or watchlist) bought with no matching rec on file is bucketed `coverage_limited` (disclosed, never graded either way) since the gap could be missing coverage rather than a genuine self-initiated call; on/after this date the same shape is graded `self_in_scope`. Boundary inclusive (`>=`). |
| `SELF_TRACK_SELL_SIGNAL_WINDOW_DAYS` | 5 | My Edge → 🧭 Self vs Engine → 📉 Sell-Side (F-233's SELL extension) — a SELL counts as `engine_aligned` only if an EXIT/TRIM `exit_signals` row for the same ticker falls within this many days before (inclusive) the sell date; WATCH-tier signals never count as a match. Measurement-only — never gates, sizes, or suppresses a recommendation. |
| `SELF_TRACK_SELL_RELIABLE_LOG_START` | 2026-07-21 | My Edge → 🧭 Self vs Engine → 📉 Sell-Side — the `exit_signals` cron capture went live this date. Before it, a SELL with no matching EXIT/TRIM signal on file is bucketed `coverage_limited` (disclosed, never graded either way) since the gap could be missing coverage rather than a genuinely self-initiated exit; on/after this date the same shape is graded `self_initiated`. Boundary inclusive (`>=`); a matched signal overrides the boundary regardless of date (date-independent). |
| `SITUATIONAL_CATEGORY_MIN_SAMPLE_N` | 3 | My Edge → 🧭 Self vs Engine → 📈 Buy-Side (F-233 V2, situational category) — minimum matured, graded self-initiated BUYs required **within a single situational category** (`decision_journal.SITUATIONAL_CATEGORIES`) before that category's average alpha-vs-SPY renders; below it the row shows "building". Deliberately NOT `BEHAVIORAL_MIN_SAMPLE_N` (8) — the self-initiated pool splits 5 ways, so an 8-floor would leave every category permanently "building". Measurement-only — never gates, sizes, or suppresses a recommendation. |
| `PREDICTIVE_MIN_BAND_N` | 5 | Minimum mature outcomes in a composite-score band before Signal Calibration (F-178) renders that band's bar. Below this the band is still drawn but coloured grey — labelled "Too few" to prevent misleading averages on 1–2 data points. Measurement floor only; **not a decision gate**. |
| `PREDICTIVE_SCORE_BAND_SIZE` | 5 | Width of each composite-score interval in the Signal Calibration chart (F-178). 5-point bands (65–69, 70–74, …) give enough granularity to show where personal edge starts without producing too many empty bands on a small history. |
| `ENTRY_TIMING_DEDUP_WINDOW_DAYS` | 5 | Entry Timing tab (F-220, Predictive Analytics Tab 6): calendar days a same-ticker `new_pick` re-firing must fall within a prior kept firing to be collapsed into one opportunity rather than counted as N independent data points (e.g. AMD firing 5x in 2 weeks). **Provisional** — fit to that one anecdote, not yet validated against the real cluster-length distribution. Measurement-only; never a gate. |
| `ENTRY_TIMING_DIVERGENCE_ALIGNED_MAX` | 15 | Entry Timing tab: upper bound (inclusive) of the "Aligned" divergence band, where divergence = `momentum_score − composite_score` at the moment a `new_pick` fires. **Provisional**, same caveat as above. Diagnostic only — never feeds back into the composite score or the 5-gate new-position pipeline. |
| `ENTRY_TIMING_DIVERGENCE_DIVERGING_MAX` | 25 | Entry Timing tab: upper bound (inclusive) of the "Diverging" band; above this is "Extreme" (momentum running far ahead of a barely-qualifying composite — the AMD pattern this tab surfaces). **Provisional**, same caveat as above. Diagnostic only. |
| `RISK_PCT_PER_TRADE` | 0.015 | 1.5% portfolio risk per trade (Moderate) |
| `EARNINGS_IMMINENT_DAYS` | 7 | Trades within this window flagged caution Since 2026-10-18 (shared-entry chunk 7) this also governs Grow Today's add-to-winner on held names (the ENTRY check). |
| `EARNINGS_CRITICAL_DAYS` | 3 | Tighter "danger" sub-window inside `EARNINGS_IMMINENT_DAYS` — decide position size before the report, vs. the wider window's "review ahead of report." Single source for `portfolio.alerts()`'s danger/warning split and `daily_briefing`'s earnings-overweight priority bump; was a duplicated bare `3` in each (2026-08-04 audit finding) |
| `EARNINGS_BEAT_RATE_REDUCE_THRESHOLD` | 60.0 | Pre-Earnings Playbook (F-174) — CNBC-sourced historical beat rate below this, combined with composite < `COMPOSITE_BUY` (and weight ≥ `EARNINGS_REDUCE_MIN_WEIGHT_PCT`), raises a beat-history Watch flag. Sizes nothing since 2026-10-30 (finding #22; was a 35% REDUCE) |
| `EARNINGS_BEAT_RATE_STRONG_THRESHOLD` | 75.0 | Pre-Earnings Playbook (F-174) — beat rate at/above this strengthens the HOLD_OR_ADD narrative (annotation only, does not change the verdict) |
| `EARNINGS_BEARISH_REACTION_COMPOSITE_GATE` | 75 | Pre-Earnings Playbook (F-174) — a bearish CNBC-sourced post-earnings reaction history, combined with composite below this gate (and weight ≥ `EARNINGS_REDUCE_MIN_WEIGHT_PCT`), raises a reaction Watch flag. Sizes nothing since 2026-10-30 (finding #22; was a 35% REDUCE) |
| `EARNINGS_REDUCE_MIN_WEIGHT_PCT` | 5.0 | Pre-Earnings Playbook `_recommend` — the weak-composite REDUCE and the poor-beat-history / bearish-reaction Watch flags only fire on a position at least this heavy (% of portfolio); the rating-change flag has no weight floor. Named 2026-10-25; was a bare `5` |
| `EARNINGS_REVISION_WATCH_NET` | -2 | Net analyst rating changes (upgrades + initiations − downgrades, 90d) at or below this raise the Watch flag (`revision_flag.is_flagged`) on the 🔔 Playbook and the 🏠 Brief 📅 card (pre-earnings), the 📡 Signals checklist, and 📡 Signals Active Alerts at any date (warning level only, never danger); sizes nothing; shadow-measured in `earnings_revision_shadow` (finding #22). Renamed 2026-10-30 from `EARNINGS_REVISION_REDUCE_NET` (was the negative-revision REDUCE trigger) |
| `EARNINGS_PARTIAL_TRIM_PCT` | 35.0 | Pre-Earnings Playbook `_recommend` — measure-only since 2026-10-30 (finding #22): the counterfactual trim (floored) recorded as `earnings_revision_shadow.would_trim_shares`; no rule sizes a trim from it (it was the negative-revision / poor-beat-history / bearish-reaction REDUCE size). Named 2026-10-25; was a bare `0.35` |
| `EARNINGS_WEAK_TRIM_PCT` | 50.0 | The Act Today Sell-signal trim inside the earnings window (`sell_signal_trim`, SellSignalEitherOr 2026-12-22): a Sell (30 ≤ composite < `COMPOSITE_HOLD`) within `EARNINGS_IMMINENT_DAYS` of a confirmed report trims this % (a Strong Sell exits). Was the Pre-Earnings Playbook weak-composite REDUCE (deleted, never reachable). Named 2026-10-25; was `shares // 2` |
| `SELL_SIGNAL_TRIM_PCT` | 25.0 | The Act Today Sell-signal trim (`sell_signal_trim`): % of the position trimmed for a Sell or Strong Sell outside the earnings window, netted against the sales since the last material buy (same convention as `DETERIORATION_TRIM_SUGGESTED_PCT`). Owner 2026-12-22 (SellSignalEitherOr Q2) |
| `EARNINGS_STOP_COVER_FRAC` | 0.85 | Pre-Earnings Playbook — a stop gap below this fraction of the estimated earnings move reads "stop at risk" (MONITOR + `stop_at_risk`). Named 2026-10-25; was a bare `0.85` |
| `EARNINGS_MIN_BEAT_RATE_ENTRY` | 70.0 | Catalyst Scanner (F-37b, Earnings Playbook Phase 3) — min historical beat rate for a watchlist name to surface as an Entry Candidate on 🔔 Catalyst Watch. Candidate filter, combined with composite ≥ `COMPOSITE_BUY` + reaction ≠ bearish; each candidate states the app's call (batch 1b C3d), never a call of its own |
| `EARNINGS_HOLD_OR_ADD_MIN_NET_REVISIONS` | 2 | Pre-Earnings Playbook — minimum net analyst upgrades (90d) for the HOLD_OR_ADD verdict (with composite ≥ `COMPOSITE_STRONG_BUY`). Inside `EARNINGS_IMMINENT_DAYS` the same setup is returned as HOLD (S-D D6, no add into a report); the advisor never sizes an add |
| `MACRO_IMMINENT_DAYS` | 3 | Hard suppress new picks in sectors with HIGH-impact macro within this window Since F-307 (2026-10-16) this also governs 📋 Watchlist ENTER NOW, its email and 📈 Analysis's not-held Buy size (shared `entry_eligibility`). |
| `MACRO_OPP_WINDOW_DAYS` | 14 | 🌐 Economic Calendar playbook — an OPPORTUNITY (shown as "Add") needs the HIGH-impact event within this many days. Within `MACRO_IMMINENT_DAYS` the same setup falls through to WATCH if a WATCH rule fires, else HOLD ("this isn't shown as an add here; any add is Grow Today's call"); the card carries no share count (S-D D6) |
| `MACRO_PROTECT_PNL_WINDOW_DAYS` | 7 | 🌐 Economic Calendar playbook — the losing-position PROTECT (MEDIUM, P&L below `MACRO_PROTECT_PNL_PCT`) fires only within this many days of the event |
| `MACRO_POST_NFP_BAND_K` | 50 | 📊 Post-Event Results (PostEventAuto, owner 2026-12-15) — in-line band for NFP, thousands: actual within ± this of the consensus the owner TYPES reads In-Line; beyond it Beat / Missed. Widened 20 → 50 on 2026-12-15 (about half BLS's ±100K 90% sampling band on the monthly payroll change, so ordinary sampling noise doesn't read as Beat / Missed). No baseline fallback exists: FRED publishes the result, never the forecast, so no typed consensus = no verdict |
| `MACRO_POST_CPI_BAND_PP` | 0.05 | Post-Event Results — in-line band for CPI YoY, percentage points (a lower print is the Beat). Same typed-consensus rule; value kept from the old literal |
| `MACRO_POST_GDP_BAND_PP` | 0.3 | Post-Event Results — in-line band for GDP QoQ annualised, pp. Same typed-consensus rule; value kept from the old literal |
| `MACRO_TAILWIND_MENTION_MOVE` | 1.0 | 📊 Post-Event Results (PostEventAuto C2, owner 2026-12-15) — `build_post_event_analysis`, bull outcome: a sector move at or above this (below the TAILWIND tier) reads HOLD "positive sector tailwind. No change from this release." Also the 📋 Pre-Event Playbook `_post_event_rules` "If <bull outcome>: resist chasing the open gap" line, when the sector bull move is beyond this (strict). The post-event TAILWIND / PROTECT / WATCH notes use `MACRO_OPP_BULL_MOVE` + `MACRO_OPP_SCORE` (+ a Buy signal), `MACRO_PROTECT_BEAR_MOVE` + `MACRO_WATCH_MED_WEIGHT`, and `MACRO_WATCH_BEAR_MOVE`. The conditions are not the pre-event ones (no release window; WATCH has no score or weight gate). Was a bare `1.0` at both sites |
| `MACRO_PRE_LIMITED_EXPOSURE_MOVE` | 0.5 | Pre-Event Playbook `_build_rationale` — a sector bear move below this reads "limited direct exposure to this event category". Was a bare `0.5` |
| `MACRO_HEADWIND_WARN_PCT` | 30.0 | 🌐 Macro page: warn when this much of the portfolio (by weight) sits in sectors facing a headwind under the current ETF-proxy regime read. Was a bare `> 30` literal (2026-08-04 audit finding) |
| `REGIME_CPI_CONTROLLED_MAX` | 2.5 | CPI YoY ≤ this = controlled inflation (rate-cut supportive); ALSO the hard gate ceiling above which the "Rate-Cut Optimism" regime cannot be selected |
| `REGIME_CPI_FALLBACK_MAX_MONTHS` | 1 | Regime CPI input (`fred_periods.cpi_yoy_for_regime`) — months back the regime may fall to find a month with a true 12-month CPI change when the newest month (or its base month a year earlier) has no FRED value. Nothing within the bound = CPI unknown = "Rate-Cut Optimism" can't be selected. Owner decision U2, 2026-11-16 |
| `REGIME_CPI_ELEVATED_MIN` / `_HOT_MIN` | 3.0 / 4.0 | Regime-classifier CPI ladder: ≥ELEVATED = mild inflation-fight pressure; >HOT = strong inflation-fight / stagflation signal |
| `REGIME_FEDFUNDS_TREND_PP` | 0.05 | `macro_calendar.detect_macro_regime()`: 3mo Fed Funds change beyond ± this = cutting/hiking, else "holding". Named per 2026-07-29 audit H2 (pure extraction, no value change; were bare literals) |
| `REGIME_2S10S_INVERTED_PP` / `REGIME_2S10S_FLAT_PP` / `REGIME_2S10S_STEEP_PP` | -0.25 / 0.0 / 0.75 | Regime-classifier 2s10s spread ladder: below INVERTED = strong recession-fear; below FLAT (and above INVERTED) = mild recession-fear; above STEEP = rate-cut supportive. Named per audit H2 |
| `REGIME_UNEMP_DELTA_UP_PP` / `REGIME_UNEMP_DELTA_DOWN_PP` | 0.3 / -0.2 | Regime-classifier 3mo unemployment-delta ladder: rise above UP = recession-fear signal; fall below DOWN = rate-cut supportive. Named per audit H2 |
| `REGIME_HY_SPREAD_STRESS_BP` / `REGIME_HY_SPREAD_ELEVATED_BP` / `REGIME_HY_SPREAD_CALM_BP` | 600 / 450 / 300 | Regime-classifier HY credit spread (bps) ladder: above STRESS = strong recession-fear; above ELEVATED (below STRESS) = mild recession-fear; below CALM = rate-cut supportive. Named per audit H2 |
| `REGIME_SPY_20D_BULL_PCT` / `REGIME_SPY_20D_BEAR_PCT` | 5.0 / -5.0 | Regime-classifier SPY 20-trading-day return ladder: above BULL = rate-cut supportive; below BEAR = recession-fear signal. Named per audit H2 |
| `REGIME_VIX_STRESS` / `REGIME_VIX_ELEVATED` / `REGIME_VIX_CALM` | 30 / 20 / 15 | Regime-classifier VIX ladder: above STRESS = strong recession-fear; above ELEVATED (below STRESS) = mild recession-fear; below CALM = rate-cut supportive. Named per audit H2 |
| `REGIME_WINNING_SCORE_MIN` | 1 | Regime-classifier fallback: the winning regime's score must exceed this, else the regime falls back to "neutral". Named per audit H2 |
| `DIVERSIFY_SCAN_CAP` | 10 | Max discovery-universe names composite-scored per underweight sector on the Diversification ADD card (bounds cached-load_all work) |
| `DIVERSIFY_DISPLAY_TOP` | 3 | Ranked diversification candidates shown per sector (since 2026-10-23 entry-ready first, composite ≥ `COMPOSITE_BUY` AND R:R ≥ `RR_ENTRY_MIN`, then by composite: `rr_readout.rank_add_candidates`) |
| `CORR_MIN_OBS_TRUSTED` | 20 | Minimum shared daily returns before a correlation reading is **trusted** — since CorrYoung (2026-11-25, F-322) counted as the fewest shared returns behind any measured pair (pairwise), and also the per-holding cut: a holding with fewer returns is left out of the matrix (`corr_window`; must equal `BETA_MIN_RETURNS`, tripwire test). Read only via `portfolio.correlation_sample_state` → `trusted` / `thin` / `unknown` (an unusable reading is never "thin"). Decides: persisted correlation claims (weekly thesis posture F-291, EOD `risk_metric_history` F-292 — both via `correlation_claim_verified`, which also requires every holding present); Home's "All Clear" vs "Check Incomplete" (F-295); an EMPTY G-25/G-26 add-gate map reading "couldn't check" (F-294 — a firing map is never downgraded); and whether a 🧬 Structural Scan may be saved as G-25's baseline (A-H1, 2026-10-12). **Moved here from `portfolio.py` 2026-10-12, value unchanged** (owner decision D1): it had been kept out as "display-only, gates no recommendation", which stopped being true. Reuses the app's existing "≥ 20 overlapping trading days" correlation minimum (`portfolio_intelligence.factor_tilt`'s `min_overlap_days`) rather than a new number. Real `n_obs` has been 69-125, so it binds only in a degraded state (e.g. a held IPO younger than ~4 weeks) |
| `TECHNICAL_MIN_BARS` | 50 | Minimum valid daily closes before the technical pillar counts as **measured**. Equals the longest indicator lookback (the 50-day SMA in `technicals.compute_indicators`) and `DETERIORATION_TREND_MA`; below it `technical_score` is computed on warm-up noise from 3-4 of the 5 legs, unflagged (one 5-bar probe scored 80.0; the value depends on the price path). Read via `technicals.technical_coverage`, carried on the bundle as `t_available`/`t_bars`, and read through `util.t_score_or_none`. Owner decision 2026-10-15; this commit only adds the flag, no consumer withholds on it yet. |
| `VALUATION_PT_MIN_ANALYSTS` | 3 | Minimum analysts behind the data provider's consensus target before the Valuation pillar's PT Upside leg scores it; a count the provider doesn't report means not scored. The saved-research fallback needs the same number of distinct firms (newest target per firm). Read by `valuation_target.choose_pt_target` via `bundle_loader`. Owner decision 2026-10-21 (F-311, D-2/D-3). |
| `VALUATION_PT_MAX_TARGET_RATIO` | 3.0 | A target above this multiple of the current price is not scored (upper side only — a low target already scores 0/25). Guards against a target that lags a stock split; in the 2026-10-21 dry-run it rejected 8 small-cap targets. Owner decision 2026-10-21 (F-311, D-4). |
| `DIVERSIFY_WELL_PCT` / `DIVERSIFY_MODERATE_PCT` | 42.0 / 30.0 | Diversification Score (0-100) label bands: ≥ WELL → "Well Diversified" (avg pairwise correlation ≤ 0.16); WELL > score ≥ MODERATE → "Moderate" (0.16-0.40); below MODERATE → "High Correlation Risk" (> 0.40). Used by `home_risk_synthesis._div_label` and the Home risk-banner RAG classifier (Action Required / Monitor / **Check Incomplete** / All Clear). **F-295 (2026-10-10) added the 4th state:** "All Clear" is an affirmative claim, so it now additionally requires `portfolio.correlation_claim_verified` (full holdings coverage AND `n_obs >= CORR_MIN_OBS_TRUSTED`) plus a finite `div_score`; an unverified reading renders "Check Incomplete" (grey) instead. **The two escalation legs are deliberately unchanged and are evaluated FIRST** -- escalation is honest evidence even from a partial matrix, and checking verification before them would suppress live findings (the F-294 reorder bug). Promoted from a hardcoded 42/30 literal in both sites — same values, not a policy change (2026-09-01 audit Medium finding) |
| `REDEPLOY_CORR_DIVERSIFIER_MAX` / `_CORRELATED_MIN` | 0.40 / 0.70 | Correlation-to-your-book label boundaries, shared by the Hard-Cap-Breach rebalance plan (F-22c) AND the Diversification Advisor ADD card (F-13a, wired in 2026-08-21) via the common `portfolio.classify_book_corr()`: < MAX → 🟢 genuine diversifier, ≥ MIN → 🔴 limited benefit, between → 🟡 partial. **Display classification, NOT a gate** — never suppresses or reorders a candidate (composite + `COMPOSITE_BUY` remain the sole ranker/gate). Same status as the analyst-consensus labels |
| `GROW_MAX_PICKS_BULL` / `_DEFAULT` | 3 / 1 | Grow Today new-position cap per day (bull / flat-bear). Investment-policy values |
| `GROW_CANDIDATE_OVERFETCH` | 4 | Over-fetch multiplier — composite-score this many × the pick cap so enough candidates survive the gates. Coverage/perf knob, not a policy threshold |
| `GROW_CANDIDATE_POOL` | 12 (derived) | `GROW_MAX_PICKS_BULL × GROW_CANDIDATE_OVERFETCH` — the bull-day max candidate window; app.py pre-fetches composites for this many top non-held picks. Single source of truth (replaced a hardcoded `.head(12)` in two app.py sites) |
| `DATA_FMP_INFO_CACHE_TTL_SEC` | 3600 | TTL for the per-ticker FMP `.info` refill cache (only non-sparse responses cached); since 2026-10-27 the refill is profile-only, one call |
| `STOP_PROFIT_LOCK_PNL_PCT` / `_TRIM_PCT` | 25 / 25 | Review profit-lock: trigger P&L and trim size |
| `ATR_STOP_MULT` | 2.0 | Entry stop width = price − this × ATR: the stop a NEW buy or an add is sized with (`risk.atr_stop_loss`, `bundle_loader`), and the held stop's entry anchor (first fill − this × ATR, `held_stop.compute_held_stop`). Since #26 C3 the held position's protective stop no longer uses `portfolio.stop_ladder` / `protective_stop` (the dry-run script still does) |
| `HELD_TRAIL_ATR_MULT` | 3.0 | Trailing-stop width for a HELD position: the trailing part is the highest, over completed sessions, of that day's close − this × that day's ATR (`held_stop.compute_held_stop`; the entry anchor reuses `ATR_STOP_MULT`). Owner decision 2026-10-30, `docs/plans/held-trailing-stop.md` |
| `HELD_TRAIL_START` | "2026-10-30" | ISO date of the last trading session before the held stop went live; trailing and the sticky ratchet start from max(episode start, this date). Owner decision 2026-10-30 (variant c), `docs/plans/held-trailing-stop.md` |
| `HELD_STOP_WARMUP_BARS` | 60 | Real trading bars before the episode start where the held stop's ATR is seeded. Owner decision 2026-10-30, `docs/plans/held-trailing-stop.md` |
| `HELD_STOP_MIN_BARS` | 15 | Fewer completed bars than this → "Stop Unavailable". Owner decision 2026-10-30, `docs/plans/held-trailing-stop.md` |
| `HELD_STOP_FILL_TOL_PCT` | 2.0 | Tolerance (%) around the entry session's range and prior close for accepting the recorded fill as the entry anchor (a fill outside it is treated as a probable unrecorded split). Owner decision 2026-10-30, `docs/plans/held-trailing-stop.md` |
| `HELD_STOP_SHARES_TOL` | 1e-4 | Journal-vs-broker share-count tolerance for trusting the journal's holding episode. Owner decision 2026-10-30, `docs/plans/held-trailing-stop.md` |
| `HELD_STOP_FLOOR_CLOSE_TOL_PCT` | 2.0 | Tolerance (%) between a saved held-stop floor's recorded closes and the same sessions in today's price history: outside it the saved floor is not used (a probable unrecorded split or a corrected bad tick). Owner decision 2026-11-15 (U1), `docs/plans/held-stop-floor-c3c-spec.md` Since SlidingStop C3 (2026-11-26) it also governs the carried stop (`held_stop_carry.apply_carry` checks the saved row's reference / binding closes with the same tolerance; outside it the carry lapses), `docs/plans/sliding-stop.md` §4 |
| `HELD_STOP_UNADJ_NEG_CACHE_SEC` | 300 | Seconds a failed long-history (unadjusted) fetch for the held stop is remembered before the app retries it (cache lifetime, not a decision threshold). #26 C3 |
| `HELD_STOP_STALE_REFETCH_SEC` | 900 | Seconds between re-reads of a held-stop long (unadjusted) history that is missing the previous session's bar (Yahoo lag); the stale frame is used meanwhile and a fresh one is kept all ET day (cache lifetime, not a decision threshold). YahooCloseLagNoFallback C1 |
| `HELD_STOP_GAP_SHADOW_BARS` | 30 | Completed sessions after a trading day missing from the price history (e.g. Yahoo's absent 2026-12-22 row) whose trailing-stop candidates are not eligible; while the last bar is inside that window the held stop is "partial" and never stored by the floor or carry writers. Not in `policy_sig()`. Owner decision 2026-12-23 (HistoryHoleInvisible, option F; 30 not 60 after an adversarial check) |
| `HELD_STOP_NOTICE_SESSIONS` | 5 | Sessions after go-live that Home shows the one-time "stops recalculated" notice. Owner decision 2026-10-30, `docs/plans/held-trailing-stop.md` |
| `STOP_RATCHET_LEVELS` | `((75,0.40),(50,0.25),(25,0.10),(10,0.02))` | Profit-lock ratchet ladder — as gain grows, floor the protective stop at `avg_cost × (1 + floor_pct)`. Single source consumed by the held stop's sticky profit-lock floor (`held_stop.compute_held_stop`: the tier the highest completed close since max(last buy, `HELD_TRAIL_START`) earns, kept after the price falls back) and `held_stop_view`'s explainer; `portfolio.protective_stop`/`stop_ladder` are no longer called by the app (#26 C3). Moved here from a `portfolio.py` module-local list (2026-08-04 audit finding — was invisible to `check_constants_documented.py`) |
| `MARKET_TONE_BULL_PCT` / `MARKET_TONE_BEAR_PCT` | 0.5 / -0.5 | S&P 500 daily % move that classifies the day's market tone (bull/bear/flat), which selects Grow Today's scanner-momentum bar (`COMPOSITE_BUY` on bull days, `COMPOSITE_BUY_FLAT_DAY` on flat days; the composite gate stays `COMPOSITE_BUY`) or no new entries (bear). Since 2026-10-29 the same tone also sets `entry_posture.new_entry_posture` (open / confirmed_only / deferred / unknown), which decides whether the redeploy headline may call an entry. Single source shared by Home's `_market_context` assembly and `headless_alert_engine.py`'s morning-email tone — previously duplicated as a bare `±0.5` literal in both, risking the interactive app and the cron silently screening a day's picks against different gates (2026-08-04 audit finding) Since F-307 (2026-10-16) this also governs 📋 Watchlist ENTER NOW, its email and 📈 Analysis's not-held Buy size (shared `entry_eligibility`). Since EtfBuyBarSplit C2b (F-396, 2026-12-29) `MARKET_TONE_BULL_PCT` is also the fund up-day leg on every page (`entry_eligibility.check_fund_up_day`: a fund is sized only on a bull read, or on a flat day when it is on today's 🏠 Grow Today list), and the threshold stored on the G-41 shadow rows (C4). |
| `GAP_TO_STOP_ROUND_DECIMALS` | 1 | Decimal places the Gap-to-Stop % is rounded to before the breach test (`gap ≤ 0`). Single source shared by `build_portfolio_df`, the Daily Brief breach loop and the Analysis breach gate so all three fire at the exact same price. Not a stop-width policy value — controls only where rounding tips a near-zero gap to ≤ 0 |
| `STOP_RECOVERY_MARGIN_PCT` | 0.5 | Minimum live `Gap to Stop (%)` (from `_port_df_enriched`, which is rebuilt on live prices each render) for a memoized `stop_breach` Act Today card to be demoted to the "Stop Breach — Resolved" monitoring section. A bare 0.0 would flicker the demotion on/off as price oscillates a penny around the stop boundary; 0.5 is one half-percent of breathing room above the stop before "recovered" is declared. Consumed only at render time in `app.py`'s `_stop_rec_state` call — does not affect the Brief build or the `gap ≤ 0` breach test itself |
| `STOP_DISPUTE_DAY2_WRITERS` | ("app",) | DisputeGraceRepeats (S2b day 2): which writers' rows in `stop_dispute_closes` count as the record of a first disputed close. Read by the one shared day-2 reader (`db.load_stop_dispute_prior_or_none`), both for the session before (a FOUND record lets the close the stop rule checks decide the second disputed close) and for today's own rows (the day-1 card's "recorded" wording). Owner A′ 2026-12-30 with ESDP O2 (2026-12-30, yes): ("app",) until lane B's cron writer (EmailStopDisputeParity C5) ships, then ("app", "cron") with the owner's approval named in that commit. Must contain "app" and stay inside the table's CHECK set {app, cron} |
| `STOP_TIGHTEN_ATR_MULT` | 1.5 | Review stop-tighten multiple (vs 2.0× initial) |
| `EARNINGS_OVERWEIGHT_TRIM_PCT` / `EARNINGS_OVERWEIGHT_TRIM_CEILING_PCT` / `EARNINGS_OVERWEIGHT_TOLERANCE_PP` / `EARNINGS_OVERWEIGHT_TRIM_TO_PCT` | 12 / 22 / 5 / 10 | Review earnings-overweight: trigger is now position-count-aware (`daily_briefing._dynamic_overweight_floor`) — `clamp(100/N + EARNINGS_OVERWEIGHT_TOLERANCE_PP, EARNINGS_OVERWEIGHT_TRIM_PCT, EARNINGS_OVERWEIGHT_TRIM_CEILING_PCT)`, N = held position count. `EARNINGS_OVERWEIGHT_TRIM_PCT` (12) is the min clamp (floor-of-the-floor, preserves legacy behavior for diversified portfolios); `EARNINGS_OVERWEIGHT_TRIM_CEILING_PCT` (22, new 2026-07-28) caps binary-event risk even for a deliberately concentrated book; `EARNINGS_OVERWEIGHT_TOLERANCE_PP` (5, new 2026-07-28) is its own dedicated buffer constant — deliberately NOT imported from `rebalancer.TOLERANCE_WATCH` (same numeric value) so this binary-event gate can be tuned independently of the rebalancer's general drift-monitor band (Opus review flag). Target weight (`EARNINGS_OVERWEIGHT_TRIM_TO_PCT`, 10) stays flat regardless of N. Recalibrated after a flat 12% trigger fired on 5 of 7 holdings in a real concentrated portfolio despite none exceeding equal-weight+tolerance. Since 2026-11-24 (EW, G-33) `trim_sizing.earnings_week_decision` is the one in-window decision (Brief, Signals, Catalyst Watch): above the line → 10%; else above `SINGLE_NAME_TRIM_TRIGGER` (N ≤ 7 only) → `SINGLE_NAME_CEILING`; else none |
| `WEAK_LARGE_TRIM_TO_PCT` | 8 | Review weak-large: trim-to target weight |
| `MACRO_AFFECTED_TRIM_THRESHOLD_PCT` / `_REDUCTION_PP` | 30 / 5pp | Review macro-affected: sector trigger / reduction |
| `MOVER_MIN_DAY_GAIN_PCT` | 5 | Min 1-day gain to qualify as a discovery mover |
| `MOVER_SHORTLIST_SIZE` / `MOVER_MAX_PICKS` | 12 / 3 | Movers composite-gated shortlist / surfaced cap (own allowance) |
| `SCANNER_MOMENTUM_STRONG_MIN` / `SCANNER_MOMENTUM_UP_MIN` / `SCANNER_MOMENTUM_NEUTRAL_MIN` / `SCANNER_MOMENTUM_WEAK_MIN` | 80 / 65 / 45 / 30 | Market Scanner momentum bands (`scanner.momentum_label`, batch 1b C3c): ≥ 80 "Strong momentum", 65–79 "Momentum", 45–64 "Neutral", 30–44 "Weak", below 30 "Very weak". Display only, never a gate; the old "⬆⬆ Strong Buy" / "⬆ Buy" / "➡ Hold / Watch" / "⬇ Weak" / "⬇⬇ Avoid" boundaries, values unchanged. Not aliased to `COMPOSITE_BUY`. |
| `RELAY_BUNDLE_MAX_AGE_SEC` | 1800 | Age limit of a 🏠 Home bundle behind a relayed call (`buy_call_relay.age_row`, batch 1b C3c, owner OQ1 = A): older than this (strictly) and the row reads "No decision — 🏠 Home's analysis of T is from HH:MM ET; ▶ Analyze for today's call". Equal to load_all's cache TTL and Home's composite refresh (pinned). |
| `DATA_MULTISOURCE_ENABLED` | True | Master switch — False reverts to single-source yfinance (instant rollback) |
| `DATA_PROVIDER_ORDER` | `[yahoo_finance, finnhub]` | Failover order for history/bundle/indices/risk-free (FMP dropped 2026-10-27) |
| `DATA_INFO_BACKFILL_ORDER` | `[fmp]` | Providers for the sparse-`.info` refill in `orchestrator.get_bundle` (owner 2026-10-27). FMP `profile` works for every symbol on the free plan and restores sector / market cap / beta / 52-week range, so a sparse day keeps the holding's sector norms in Business Quality and Valuation. Skips a provider in cooldown or over `FMP_DAILY_SOFT_CAP`; no fall-through. |
| `DATA_EARNINGS_CALENDAR_ORDER` | `[fmp]` | Providers for the market-wide earnings calendar (Catalyst Watch / earnings-move forecast); FMP's earnings-calendar endpoint works on the free plan for every symbol |
| `DATA_LIVE_PRICE_ORDER` | `[finnhub, yahoo_finance]` | Failover order for live prices — Finnhub real-time PRIMARY |
| `FINNHUB_NEWS_SENTIMENT_ENABLED` | `False` | Switch for Finnhub `/stock/news-sentiment`. Off: every call returned a non-JSON body on the current plan (2026-10-27), so `news_sentiment.fetch_sentiment_for_tickers` returns `{}` with no HTTP call |
| `FMP_SKIP_ENDPOINTS` | `{news/stock, ratios-ttm, key-metrics-ttm, financial-growth, price-target-consensus}` | FMP stable-API paths `FMPProvider._get_json` refuses before any HTTP call: `news/stock` is endpoint-restricted on the free plan (402 "Restricted Endpoint"); the other four return 402 "Premium Query Parameter" for non-sample symbols (CRWD / VOO probes 2026-10-27), so `_build_info` makes exactly one request (`profile`). `earnings` / `grades-consensus` aren't listed because no path reaches them while FMP is out of `DATA_PROVIDER_ORDER`. No quota spent, no api_health record; callers fall back to None / `{}` / `[]` |
| `DATA_XCHECK_PREVCLOSE_TOL_PCT` | 0.5 | Cross-check: settled prev_close strict tolerance (integrity faults) |
| `DATA_XCHECK_LIVE_TOL_PCT` | 3.0 | Cross-check: live-price loose tolerance (latency-tolerant) |
| `DATA_XCHECK_FIELDS` | `{price}` | Which fields are cross-checked (price only; rest failover-only) |
| `BRIEF_AUTO_REFRESH_MINUTES` | 30 | Today's Brief freshness-chip cadence (F-177) — the "Built at" chip's countdown AND the watchdog fragment that auto-rebuilds the Brief past this age share this single value, so they can never drift apart. Operational cadence knob, NOT an investment threshold. |
| `TONE_HOME_READ_MAX_AGE_MINUTES` | 30 (alias of `BRIEF_AUTO_REFRESH_MINUTES`) | Buy-check C4a (owner U1, 2026-11-27): how old 🏠 Home's market-tone read may be before 📋 Watchlist / 📈 Analysis / 📡 Signals read the S&P live instead. An alias on purpose, so a page agrees with Home only while Home's read is inside Home's own freshness promise. Strict: an age of exactly 30 minutes counts as aged. Compared only in `tone_freshness.py`. Operational freshness bound for a decision input, not a score threshold. |
| `PROVIDER_RL_COOLDOWN_SEC` | 120 | Provider circuit-breaker (rate-limit-resilience Phase 2): once a data provider trips "red" in `api_health` (rate_limits ≥ 3 or consecutive_errors ≥ 5), the orchestrator skips it for this many seconds rather than re-calling it on every ticker, which exhausts free-tier quotas (FMP 250/day). Auto-recovers after the window; if ALL capable providers are cooled, falls through to the full list (never a permanent hard-block). From 2026-10-25 the live-price path honours it too: `get_live_prices` skips a cooling provider (with the same all-cooled fall-through); `crosscheck_*` skip a source that is failing now (`orchestrator._failing_now`: cooling, or red with a live error streak) and pause instead. Finnhub's per-ticker quote loop stops at the first 429; FMP's stops at the first 429 or auth error, but not at a 402, because FMP's free quotes are a per-symbol allowlist. Operational infra knob — reversible, tune from observation. |
| `FMP_DAILY_CALL_CAP` | 250 | FMP free-plan hard limit (calls/day). Reference constant — the operational pause is enforced at `FMP_DAILY_SOFT_CAP` below. |
| `FMP_DAILY_SOFT_CAP` | 220 | Orchestrator pauses FMP at this daily call count (30-call buffer before the hard limit). When `api_health.get_fmp_daily_quota()` returns ≥ this, `orchestrator._providers_for()` drops FMP from the capable list; falls through to the full list if all providers are suppressed — never a permanent hard-block. DDL applied in Supabase (2026-07-10) — active. |
| `DATA_LOAD_MAX_WORKERS` | 2 | Cold-load fan-out concurrency for `_parallel_load_all` (was 4). Yahoo (the history/bundle primary) throttles bursty parallel requests; a wide synchronized fan-out trips it and cascades to 'Could not load' across every name. Operational tuning, not an investment gate. |
| `DATA_LOAD_STAGGER_SEC` | 0.1 | Gap between thread submits in `_parallel_load_all` so request starts aren't synchronized (de-bursts Yahoo). Operational tuning. |
| `REFERENCE_SHELF_LIFE_DAYS` | `{sector_universe: 90, discovery_universe: 90, sp500_sector_weights: 90, sector_candidates: 90}` | How many days a hand-maintained static reference table stays trustworthy before 🩺 System Trust check ⑤ flags it for a human refresh. Keyed to the registry in `stock_analyzer/reference_shelf.py` (a test asserts both key sets match in both directions). All four are 90d — three were tightened from 180 on 2026-08-15 (user call: leadership turns over fast in the current tech cycle). Nag fatigue, the usual argument against a tight interval, barely applies **by design** — check ⑤ is pull-only and off the Home chip, so a tighter cadence costs attention it never spends. Revisit if ⑤ ever gains a push surface. **Observability only** — never gates a recommendation, suppresses a pick, or changes a score. |
| `DB_OUTAGE_SAFE_PAGES` | `("🩺 System Trust", "📖 User Guide")` | The only pages that still render when the initial Supabase load has failed; every other page is hard-stopped behind an outage banner rather than shown with an empty portfolio, which would read as "you hold nothing". A **hard-suppression boundary**, which is why it lives in `constants.py` rather than as a tuple in `app.py`: `tests/` cannot import `app.py`, so this is the only place the "don't strand the user without a diagnostic" invariant can be mechanically pinned. Both entries render **no portfolio state**, so neither can misrepresent the book while the DB is unreadable; 🩺 System Trust in particular is the page that diagnoses this exact outage, and stopping before it is reachable would make the fix hide its own diagnostic. **Do not add a page here that reads holdings/trades/watchlist.** Companion `DB_RELOAD_RETRY_SEC` (30s auto-retry cooldown) is allowlisted rather than tabled — it is operational plumbing that gates an outage re-probe, never a pick. |
| `TICKER_LIVENESS_MIN_BATCH_HEALTH_PCT` | `90.0` | Minimum share of the reference rosters (`SECTOR_UNIVERSE` ∪ `DISCOVERY_UNIVERSE` ∪ `_SECTOR_CANDIDATES`, ~230 unique) that must resolve in the weekly liveness sweep before its dead-ticker verdict is trusted. Below it the sweep reports `"inconclusive"` and says so in the email rather than reporting a false clean bill of health. A **batch-health floor** rather than confirmation across weeks, because the false positive being defended against (provider rate-limited/down) hits the whole batch at once and is therefore measurable inside one run — confirming across runs would need persistence, coupling a roster-rot check to the very DB whose outage F-239 addressed, and would delay a true finding by a week. 90% tolerates ~23 simultaneous misses; observed normal jitter is one (2026-08-16 = 99.6%). **Observability knob, NOT an investment threshold** — it gates whether a chore email is sent, never whether a pick is made or a gate fires. |
| `ROSTER_STALE_MAX_SESSIONS` | `5` | Trading sessions a roster name's last price may lag before it counts as no longer trading (batch 2, owner Q1 / Q2 2026-12-20; `docs/plans/batch-2-buys-surface.md`). One value shared by two checks: `scanner.scan_sectors` drops a name from the sector momentum ranking when its last bar is **more than** this many sessions behind the batch reference (the newest last bar, capped at `session_label.price_move_session`), listing it in the frame's `stale` attr; `ticker_liveness.sweep` reads a suspect as dead when the price it gets back is dated more than this many sessions behind the current price session (a price with no date is "unconfirmed", never alive). Strict `>` on `data.trading_sessions_between` (half-open span), so exactly 5 behind is kept. Lenient on purpose: a name one session behind at 09:45 keeps its rank (never lose a buy). A halt longer than 5 sessions reads stale / dead; a foreign listing closed more than 5 NYSE sessions (e.g. a long KRX / SSE holiday) drops from the ranking for that scan. |
| `SCAN_UNREAD_OUTAGE_FRAC` | `0.50` | The cron scan lane (`cron_runner._run_scan`, 09:45 ET) reads the sector scan's read record (`scan_coverage.read_record`): when **more than** this share of the requested sector-scan names were unread (or the price download itself failed), the run is an outage and the scan lane goes red (`cron_reach_lines.scan_reach`, failure detail `scan_mostly_unread`; a failed download already reds the lane earlier as `scan_blind`, so its `scan_download_failed` branch is defensive only); exactly half is not. The outage counts every requested name, held ones included (a held name that can't be read is a real read failure), while the log and email counts leave held names out, so the two numbers can differ. A smaller partial read is never red: it is logged every run ("scan reach: …", every name and why) and counted in the morning email ("N of M scan names weren't ranked this run, so none of them is a scan pick in this email."). A frame with no read record can't be checked and is never red. Owner 2026-12-21 (B2-lite B6, `docs/plans/lane-b-design-risk-check.md` §3). |
| `REFERENCE_HORIZON_MIN_DAYS` | `{macro_event_calendar: 90, nyse_calendar: 365}` | Minimum remaining runway (days) on a *forward-dated* table before check ⑤ flags it. Converts an expiry cliff into advance notice — the pre-existing `MARKET_CALENDAR_LAST_YEAR` mechanism only warns *after* the calendar has run out. The macro horizon is derived **per event series** (earliest series expiry), never the global max, so one freshly-extended series can't mask five expiring ones. **Observability only.** |
| `DATA_MAINT_ORPHAN_CACHE_GRACE_DAYS` | `90` | Data-maintenance framework (`stock_analyzer/data_maintenance.py`, Phase 1, `docs/plans/data-maintenance-framework.md`) — a ticker no longer held/watchlisted/in the discovery universe whose row in one of 7 per-ticker cache tables (`bundle_cache`, `fundamentals_cache`, `etf_lookthrough_cache`, `sector_cache`, `sentiment_llm_cache`, `thesis_erosion_cache`, `debate_cache`; `price_xcheck_history` moved to the protected set 2026-12-30, ESDP O4 F11) is older than this is flagged as an orphan-cache candidate by `check_orphan_cache_rows()`. Matches the existing `REFERENCE_SHELF_LIFE_DAYS` 90-day convention. **Detection-only in Phase 1 — nothing is deleted.** Owner-approved 2026-09-28. |
| `ACCOUNT_FLOW_DEDUP_WINDOW_SEC` | `10` | `add_account_flow`'s write-time dedup guard (F2a, same plan doc) — an insert is rejected as a likely double-click duplicate only when an existing MANUAL row (`snaptrade_txn_id IS NULL`) with the identical `(flow_date, flow_type, amount, note)` was itself inserted within this many seconds. Scoped to a short window deliberately: an unconditional-forever exact-match key would incorrectly block a genuinely repeated flow (e.g. two real $500 deposits made days apart). Never blocks against a broker-synced row. Owner-approved 2026-09-28. |
| `REFERENCE_TABLE_LARGE_DROP_CONFIRM_PCT` | `30.0` | ⚙️ App Settings (Commit 2) — `reference_data.decide_large_drop_confirmation()`'s threshold for asking an extra confirmation click before a reference-table save proceeds: total ticker count drops by *strictly more than* this percentage, OR any bucket goes from ≥1 ticker to 0 (that second trigger is unconditional, not gated by this percentage). **Observability knob, NOT an investment threshold** — the save is already blocked by structure-lock and provider-resolution validation before this gate is ever consulted; it only decides whether an otherwise-valid edit needs one extra click. Boundary is the same "== is still normal" shape as `TICKER_LIVENESS_MIN_BATCH_HEALTH_PCT` — a drop of exactly 30% does not trigger it. |
| `BUNDLE_CACHE_MAX_AGE_DAYS` | 5 | Max age of a last-known-good bundle that `load_all` will serve when all history/bundle providers are down (`bundle_cache` table). Beyond this, fail loud rather than show very stale signals. Mild policy flavour. |
| `SPLIT_DETECT_LOOKBACK_DAYS` / `SPLIT_DETECT_MIN_DISTORTION` / `SPLIT_DETECT_MAX_ADJ_DISTANCE` | 730 / 0.35 / 0.60 | `split_detector.py` — data-integrity tuning, not an investment threshold. Only investigate a ticker if `\|cost vs price\|` gap exceeds `MIN_DISTORTION`; fetch `LOOKBACK_DAYS` of yfinance split history; confirm a detected split only if the adjusted cost lands within `MAX_ADJ_DISTANCE` of current price. Were module-local literals (2026-08-04 audit finding) |
| `SPLIT_PREVIEW_RATIO_REL_TOL` / `SPLIT_PREVIEW_FACTORS` | 0.005 / (1.5, 2, 3, 4, 5, 10, 20) | `split_row_notice.py` — data-integrity tuning, not an investment threshold (R7 C8, owner 2026-12-13). The Rebuild preview asks for one extra tick before Apply when a changed ticker's share counts differ by a whole split factor (held ≈ N × replay reads "N:1", replay ≈ N × held reads "1:N"; 1.5 reads "3:2" / "2:3") within `RATIO_REL_TOL` (relative) and the journal has no SPLIT row after the ticker's last BUY. Gates no buy, sell or size |
| `SPLIT_BASIS_SHARE_AGREE_FLOOR_SH` | 0.01 (shares) | `split_basis.py` — data-integrity tuning, not an investment threshold (B3 C1, owner 2026-12-14). `by_ticker` trusts a journal SPLIT row's ratio only when its share count is within max(this floor, `SPLIT_PREVIEW_RATIO_REL_TOL` × shares) of shares-before × the row's cost ratio (Apply rounds shares to 2 places); a row that disagrees sends that ticker's split check back to the old date rule (`split_detector.splits_after`). Gates no buy, sell or size |
| `SPLIT_PRE_START_WINDOW_DAYS` | 10 (calendar days) | `split_pre_start.py` — data-integrity tuning, not an investment threshold (M3a, owner 2026-12-17, M3 Q3). A Yahoo split with an ex-date in `(trade date − this, trade date]` (log time, S1) or `(position start − this, position start)` (the split card, S2) counts as "just before" a pre-split BUY that was logged with a post-ex-date date. S1 names the split on the price tick; S2 flags only when a complete Robinhood snapshot from on or after the ex-date shows the journal's shares × the ratio. `trade_entry_checks.price_check_history_period` adds it to `TRADE_LOG_PRICE_CHECK_MAX_AGE_DAYS`. Gates no buy, sell or size |
| `GROW_TODAY_MAX_FUND_AGE_DAYS` | 2 | Max fundamentals age (calendar days) before a new-position pick is routed to `composite_unavailable` ("Pending Verification") in `_grow_today`. More conservative than `FUNDAMENTALS_CACHE_MAX_AGE_DAYS` (7), which governs held-position display verdict — new-position recommendations carry higher trust expectations than display of already-held positions Since F-307 (2026-10-16) this also governs 📋 Watchlist ENTER NOW, its email and 📈 Analysis's not-held Buy size (shared `entry_eligibility`). Since 2026-10-18 (shared-entry chunk 7) this also governs Grow Today's add-to-winner on held names (the ENTRY check). |
| `NYSE_HOLIDAYS` | frozenset (ISO dates, 2026–2028) | NYSE full-day closures by observed date (e.g., "2026-06-19" Juneteenth). Calendar facts, not decision gates. Consulted by `is_market_holiday()` and `market_status()`. |
| `NYSE_EARLY_CLOSES` | dict (ISO date → hour ET) | Half-day early closures 2026–2028 (ISO date keys map to 13.0 = 1:00 PM ET). Calendar facts. Consulted by `_early_close_hour()`. |
| `MARKET_CALENDAR_LAST_YEAR` | 2028 | Last hardcoded year in NYSE_HOLIDAYS/NYSE_EARLY_CLOSES. When system year exceeds this, `market_status()` sets `calendar_stale=True` so the UI warns to extend the calendar before 2029. Calendar-maintenance constant; must be extended with fresh holidays/early-closes before each year-end. |
| `ACCOUNT_CASH_STALE_DAYS` | 7 | Max age (calendar days) of a cached cash balance on the 💰 Account page before it is shown as stale. Display-only staleness indicator; never gates a recommendation. |
| `ACCOUNT_SNAPSHOT_REPAIR_LOOKBACK_DAYS` | 35 | Calendar days back from today within which the EOD lane and the Sunday debrief pre-step automatically repair a stale `account_daily_snapshots` row (a trade that reached the journal after the row was written). Bounds only the automatic repair, never the stale-row check (bug register N1, owner U2 2026-11-01). |
| `CRON_INTRADAY_START_HOUR_ET` | 11 | `cron_runner.py::_run_intraday`'s ET-hour floor before the lane will run. The lane fires via a fixed-UTC dual-slot schedule (15:30/16:30 UTC) with no native ET/DST awareness, so this floor also decides which of the two daily firings is the real one. Raised from 10 to 11 (decided with the user 2026-08-25, before the 2026-11-01 DST flip) so only the 11:30 ET firing clears it in both EST and EDT — previously winter's earlier 10:30 ET firing also cleared it, so the lane silently ran an hour early every winter. |
| `REDEPLOY_CORR_CORRELATED_MIN` | 0.70 | Already documented inline with `REDEPLOY_CORR_DIVERSIFIER_MAX` above (row 282). Repeated here for checker coverage. |
| `CROSS_ASSET_COPPER_TREND_DAYS` / `CROSS_ASSET_DXY_TREND_DAYS` | 20 / 20 | Already documented inline with `CROSS_ASSET_HYG_TREND_DAYS` above (all three share the same value and purpose). Repeated here for checker coverage. |
| `CROSS_ASSET_DXY_ROC_THRESHOLD` | 1.5 | Already documented inline with `CROSS_ASSET_DXY_ROC_DAYS` above. Repeated here for checker coverage. |
| `NEWS_SENTIMENT_BEARISH_THRESHOLD` | 0.40 | Already documented inline with `NEWS_SENTIMENT_BULLISH_THRESHOLD` above (both are label cutoffs for the Finnhub sentiment card, awareness-only). Repeated here for checker coverage. |
| `NEWS_SENTIMENT_SHIFT_BUZZ_MIN` | 1.0 | Already documented inline with `NEWS_SENTIMENT_SHIFT_ALERT_BULLISH` above (both are required for the held-position shift card). Repeated here for checker coverage. |
| `ANALYST_CONSENSUS_BUY_FRAC` / `ANALYST_CONSENSUS_SELL_FRAC` | 0.50 / 0.50 | Already documented inline with `ANALYST_CONSENSUS_STRONG_BUY_FRAC` above (all three are display-only consensus label boundaries). Repeated here for checker coverage. |
| `NEWS_OPPORTUNITY_COMPOUND_MIN` | 0.10 | Minimum VADER compound score for a headline to qualify as a news-opportunity signal on the watchlist. Awareness-only filter; never gates a recommendation. |
| `NEWS_OPPORTUNITY_SCORE_MIN` | 55 | Minimum composite score required for a watchlist ticker to surface as a news-driven opportunity. Awareness display filter; operates below the Buy threshold (`COMPOSITE_BUY` = 65) so it is informational only and never drives an entry recommendation. |
| `EARNINGS_MANAGEABLE_DAYS` | 21 | Earnings within this many days (and beyond `EARNINGS_URGENCY_SOON_DAYS`) are flagged as "manageable" on the Catalyst Watch holdings playbook — the print is approaching but not imminent. Display classification, not a gate. |
| `EARNINGS_URGENCY_SOON_DAYS` | 14 | Earnings within this many days are flagged as "soon" (higher urgency than "manageable"). Display classification on the Catalyst Watch playbook; does not suppress or alter any recommendation. A second display-only reader since batch 1b C3c: `buy_call_relay.earnings_line` names a report this close (beyond the earnings hold) on a 🔍 Market Scanner row ("No earnings hold: the report is N days out"). |
| `EARNINGS_PAST_DATE_HOLD_DAYS` | 14 | Earnings-date resolution (`earnings_date.resolve`, buy-check C3a; owner 2026-11-27). Yahoo keeps a past earnings date on file for weeks, so a past date is never read as the next report. A Yahoo date at most this many days back, with no confirmed future date and no FMP report, reads `failed` (reason `past_unconfirmed`, or `past_unchecked` when the FMP calendar couldn't be read); older than this it reads `reported_unconfirmed` (passes; the note says it reported on that date and the next date isn't announced yet). Yahoo keeps a date on file for weeks after a report (NVDA 11-17 and TGT 11-18 were still on file on 11-27). C3a only labels the state; the buy hold on `failed` is C3b |
| `EARNINGS_REPORTED_CLEAR_DAYS` | 14 | An FMP calendar row with an actual EPS within this many days back counts as "just reported" (`reported`, passes); also the length of the cross-check's past call. **Owner 2026-11-30, was 30 (FmpXcheckRailway):** FMP's free plan refused a 30-day `from` with HTTP 402 on 2026-11-30 (a 14-day one was accepted; 30 had been accepted on 11-27), so the limit isn't fixed. It never lifts a hold, but it can add one: for a name in FMP's sample whose FMP report is 15–30 days old, a missing Yahoo date (`read_failed`) or a Yahoo date within `EARNINGS_PAST_DATE_HOLD_DAYS` (`past_unconfirmed`) used to pass as `reported` and now holds; when Yahoo's date is that same 15–30-day-old report it passes as `reported_unconfirmed` (only the label changes). In practice FMP refused the 30-day call, so no such report was being read anyway. `EARNINGS_REPORTED_CLEAR_DAYS` must stay ≥ `EARNINGS_PAST_DATE_HOLD_DAYS` (a test pins it). A report with no actual EPS never counts (a shared wrong estimate would otherwise pass a phantom report) |
| `EARNINGS_XCHECK_HORIZON_DAYS` | 90 | How far ahead the FMP earnings-calendar cross-check (`earnings_xcheck.calendar_index`) looks for a confirming future date: one call [today, today + this]. The free plan accepts up to 90 days; matches the 90-day Catalyst Watch window. Only a fixed sample of about 70 large names is covered, so "no FMP row" is never evidence for any other name |
| `EARNINGS_XCHECK_CACHE_TTL_SEC` | 21600 | Plumbing: how long a good FMP earnings-calendar read is kept per process (6 hours; it also refetches at ET midnight). Caps the free-plan call count |
| `EARNINGS_XCHECK_FAIL_RETRY_SEC` | 300 | Plumbing: how long a failed FMP earnings-calendar read is kept before it is retried (5 minutes, the failed-sector-read precedent), so a bad minute is neither pinned for hours nor retried on every ticker. A `partial` index (the past call failed) is kept this long too |
| `EARNINGS_XCHECK_RETRY_PAUSE_SEC` | 2 | Plumbing (FmpXcheckRailway, 2026-11-30): the pause before the one retry of an earnings-calendar call that failed with a transient error (HTTP 429 / 5xx, a timeout or a dropped connection). A 402 (plan refusal), an auth error or a missing key is never retried. The cron makes one build per run and can't retry later in the day |
| `CATALYST_STRESS_WINDOW_DAYS` | 14 | Catalyst-Specific Stress (F-207, D4) — how far ahead a HIGH-impact macro event or a held-ticker earnings date must fall to count as "upcoming" for the structural-overlap ranking. Deliberately a separate constant from `EARNINGS_URGENCY_SOON_DAYS` (which drives a different feature, the Catalyst Watch playbook tier) so tuning one never silently affects the other. Display/ranking window only, never a gate. |
| `MONTHLY_REPORT_MIN_GRADED` | 5 | Minimum number of graded recommendations (outcomes available) required before the F-4 Monthly Intelligence Report will include a "signal discipline" score. Below this count the score section is omitted and a data-thin note is shown instead. Quality gate on the report narrative; never affects investment recommendations. |
| `DECISION_QUALITY_GRADE_A` / `DECISION_QUALITY_GRADE_B` / `DECISION_QUALITY_GRADE_C` / `DECISION_QUALITY_GRADE_D` | 80 / 65 / 50 / 35 | 🎯 My Edge (F-183/F-185) — composite score thresholds for the Decision Quality monthly grade: A ≥ 80 (Elite), B ≥ 65 (Disciplined), C ≥ 50 (Learning), D ≥ 35 (Struggling), F < 35. Measurement-policy constants for the retrospective grade; never gate or alter any investment recommendation. |
| `DECISION_QUALITY_WIN_RATE_FLOOR_PCT` / `DECISION_QUALITY_WIN_RATE_CEILING_PCT` | 30.0 / 70.0 | Win-rate subscore linear map (floor%→0, ceiling%→100) feeding the Decision Quality composite. Was a bare `30.0`/`40.0`-range literal (2026-08-04 audit finding) |
| `DECISION_QUALITY_PF_FLOOR` / `DECISION_QUALITY_PF_CEILING` | 0.5 / 2.0 | Profit-factor subscore linear map (floor→0, ceiling→100) feeding the Decision Quality composite. Was a bare literal (2026-08-04 audit finding) |
| `DECISION_QUALITY_OVERTRADE_SEVERE_MULT` / `DECISION_QUALITY_OVERTRADE_MODERATE_MULT` / `DECISION_QUALITY_OVERTRADE_SEVERE_PENALTY` / `DECISION_QUALITY_OVERTRADE_MODERATE_PENALTY` | 2.0 / 1.5 / 25.0 / 10.0 | Overtrading penalty on the Decision Quality composite — a month's trade count vs. its rolling 12-month prior average, at 2 severity tiers. Was a bare literal (2026-08-04 audit finding) |
| `DECISION_QUALITY_MIN_TRADES` | 2 | My Edge (F-185) — minimum closed trades required in a period before a Decision Quality grade is computed. Periods with fewer trades display "n/a" rather than an unreliable grade. |
| `DECISION_QUALITY_ALPHA_SCALE` | 5.0 | My Edge (F-185) — scaling factor that converts realised alpha vs SPY (in percentage points) into a 0–100 sub-score contribution. At this scale, +5pp alpha → +100 points; −5pp → 0 points. Calibrated so a consistent 5pp outperformer scores A-range from alpha alone. Measurement-policy constant. |
| `WORKFLOW_ANALYST_LOOKBACK_DAYS` | 90 | My Edge (F-184) — look-back window (calendar days, before-only) for matching a saved analyst-coverage record to a BUY trade when classifying its prep tier. A report saved more than 90 days before the trade date is not counted as prep. Awareness-only classification; never gates entry. |
| `WORKFLOW_EARNINGS_WINDOW_DAYS` | 30 | My Edge (F-184) — look-back window (calendar days, before-only) for matching a saved earnings-context record to a BUY trade for prep-tier classification. A record saved after the trade date or more than 30 days before it is excluded (prevents forward-looking data leakage). Awareness-only. |
| `WORKFLOW_MIN_THESIS_LENGTH` | 10 | My Edge (F-184) — minimum character length of `user_thesis` for a trade to count as having a thesis (guards against a single-word or placeholder entry inflating the prep tier). Awareness-only. |
| `BEHAVIORAL_MIN_SAMPLE_N` | 8 | My Edge → Behavioral Fingerprint (F-193, Concept A v1) — minimum sample size required in EACH compared bucket before a pattern card renders a directional finding; below this, the card shows "insufficient data" instead. The single most important invariant for this feature per the plan's own "premature pattern labeling" risk warning. Display-gate only — never touches a gate, score, or recommendation. |
| `BEHAVIORAL_OPENING_WINDOW_MIN` | 30 | My Edge → Behavioral Fingerprint (F-193) — minutes after the 9:30 ET market open considered "the opening window" for the opening-window entry-timing pattern. Direct citation of Concept A's own illustrative example (`docs/plans/next-evolution-strategy.md`: "first 30 minutes of market open"). |
| `BEHAVIORAL_MEANINGFUL_ACTION_RATE_DELTA_PP` | 5.0 | My Edge → Behavioral Fingerprint (F-193) — display-copy threshold only: decides whether the momentum-chasing and conviction-tier patterns render a directional sentence ("chases"/"fades"/inverted) vs. "little/no difference." Never suppresses a card — that's `BEHAVIORAL_MIN_SAMPLE_N`'s job. |
| `BEHAVIORAL_MEANINGFUL_ALPHA_DELTA_PP` | 1.0 | My Edge → Behavioral Fingerprint (F-193) — same role as the constant above, scoped to the opening-window pattern's SPY-adjusted alpha comparison (a different unit/scale than action-rate percentage points, hence a separate constant). |
| `EXIT_SIGNAL_ACT_WINDOW_DAYS` | 7 | My Edge → Behavioral Fingerprint exit-side (Concept A v2) — calendar days after a WATCH/TRIM/EXIT/RISK_OFF signal date within which a SELL trade on the same ticker counts as "acted on." Defines what "responded to the signal" means; investment-policy constant. Used by `signal_response_rate_pattern` and `signal_lag_pattern` in `behavioral_fingerprint.py`. `escalation_ignored_pattern` uses the inter-signal gap as its window (not this constant), consistent with the plan. Awareness-only — never gates or scores. |
| `RAPID_REVERSAL_WINDOW_HOURS` | 48.0 | 📒 Trade Journal → Log Trade — live SELL mirror, the structural inverse of the `EXIT_SIGNAL_ACT_WINDOW_DAYS` mirror above. Fires a fact-only, non-blocking caption (`classify_rapid_reversal_sell` in `behavioral_fingerprint.py`) when a SELL is logged within this many **wall-clock** hours of the most-recent BUY of the same ticker, with no active exit signal and a still-non-bearish composite tier — surfacing a fast, unprompted reversal against the engine's own still-bullish/neutral read. Wall-clock, not trading, hours: a weekend-straddling hold can exceed this in clock time while short in trading time; accepted rather than adding trading-hours math to a passive caption. Renders outside `st.form(...)`, inside the same outer `try/except: pass` as the sibling mirror — never gates, slows, or blocks the trade write. Owner-set 2026-09-21 after a real-data investigation found two round trips (2 minutes, ~1 day) matching this exact shape. |
| `EXIT_VELOCITY_LOOKBACK_DAYS` | 5 | Rolling window (in days) for computing composite score velocity on WATCH-tier held positions. Used by the premarket cron to detect when a WATCH is accelerating downward before the TRIM threshold is crossed. Never gates in-app recommendations — headless-only (email alert). |
| `EXIT_VELOCITY_DROP_THRESHOLD` | 8 | Composite-point drop threshold over the `EXIT_VELOCITY_LOOKBACK_DAYS` window that triggers a velocity early-warning section in the premarket email. A WATCH ticker that drops 8+ composite points over 5 days fires the alert. Investment-policy decision for how sensitive early warnings are — tune to control email noise. Headless-only. |
| `TAX_RATE_SHORT_TERM` / `TAX_RATE_LONG_TERM` | 0.37 / 0.20 | Concept F — US high-bracket STCG/LTCG **estimate** rates used by `tax_advisor` and the exit-card tax lens. Display-only: framed as directional estimates (actual tax depends on full-year income, state tax, other realized losses, lot method); never gates, sizes, or reorders a recommendation. |
| `TAX_STCG_THRESHOLD_DAYS` | 366 | Concept F — IRS long-term threshold; a lot held ≥ 366 days is long-term. Single-sourced here (was a bare literal in `tax_advisor`). Display/classification only. |
| `TAX_HARVEST_MIN_LOSS` | 500 | Concept F — minimum unrealized loss ($) before the Tax Advisor page surfaces a HARVEST action. Below this the position shows MONITOR. Display threshold on the awareness-only Tax Advisor surface; the G-08 HARVEST-vs-conviction interaction is unchanged. |
| `TAX_LTCG_WAIT_WINDOW_DAYS` | 60 | Concept F — a short-term gain within this many days of long-term eligibility is labelled WAIT (vs HOLD_FOR_LTCG) on the Tax Advisor page. Display classification only. |
| `TAX_LONGTERM_WINDOW_DAYS` | 30 | Concept F — an EXIT/TRIM signal on a position within this many days of long-term-gains eligibility gains an amber holding-period note ("waiting can cut tax drag"). **Awareness-only** annotation layered on the unchanged exit signal — never suppresses or delays the recommendation. |
| `TAX_WASH_SALE_DAYS` | 30 | Concept F — IRS wash-sale window (fixed by law). A SELL at a loss within this many days of a same-ticker BUY shows a wash-sale awareness note on the SELL confirmation card. Awareness-only; never blocks the sale. |
| `INVESTOR_MIRROR_MIN_CLOSED_LOTS` | 10 | Investor Mirror (F-194) — minimum number of matched sell-lots required in **each** comparison group (winners AND losers) for the Disposition Effect card to render a finding; also used as the total-lot floor for the Breakeven Anchoring and Win/Loss Closure Ratio cards. Display-gate only — same role as `BEHAVIORAL_MIN_SAMPLE_N`. |
| `INVESTOR_MIRROR_MIN_POSITIONS` | 5 | Investor Mirror (F-194) — minimum held positions with a valid composite score required for the Conviction Alignment Spearman ρ computation. Below this the card shows "insufficient data." Display-gate only. |
| `CONVICTION_ALIGNMENT_LOW` | 0.30 | Investor Mirror (F-194) — Spearman ρ below this threshold maps to the "Random" alignment label on the Conviction Alignment card. Display-copy only; never suppresses or gates. |
| `CONVICTION_ALIGNMENT_HIGH` | 0.60 | Investor Mirror (F-194) — Spearman ρ at or above this threshold maps to the "Disciplined" alignment label; between LOW and HIGH = "Partial." Display-copy only. |
| `DISPOSITION_CONCERN_RATIO` | 1.5 | Investor Mirror (F-194) — if the weighted-average loser hold-time ÷ winner hold-time is at or above this value, the Disposition Effect card renders an amber concern note. Consistent with the published retail-investor benchmark range (1.5–2.0×). Display-copy only. |
| `WINLOSS_CONCERN_RATIO` | 2.0 | Investor Mirror (F-194) — if gain-realising sell-transactions ÷ loss-realising sell-transactions is at or above this value, the Win/Loss Closure Ratio card renders a loss-aversion note. Display-copy only. |
| `CONVICTION_WEAK_SCORE` | 50 | Investor Mirror (F-194) — composite score below this threshold classifies a position as "Accidental Overexposure" when it is also above median portfolio weight. Mirrors the composite-tier vocabulary (75/65/44) without duplicating an existing tier boundary. Display-copy only; never a gate. |
| `CONVICTION_FADED_SCORE` | 60 | Investor Mirror (F-194) — composite score below this threshold classifies a top-N position as "Legacy Overhang." Sits between `COMPOSITE_HOLD` (44) and `COMPOSITE_BUY` (65) — names positions that have drifted out of Buy territory without yet reaching the Hold floor. Display-copy only. |
| `CONVICTION_LEGACY_TOP_N` | 3 | Investor Mirror (F-194) — number of largest-weight positions inspected for Legacy Overhang. Display-classification only. |
| `BREAKEVEN_ANCHOR_DWELL_RATIO` | 1.3 | Investor Mirror (F-194) — `breakeven_anchoring()` flags an anchoring signal when the −2 to 0% bracket's weighted-average hold-time is ≥ this multiple of the mean of the adjacent loss brackets (−5 to −2% and −10 to −5%). A ratio of 1.3 means 30% longer dwell than adjacent brackets — deliberately conservative to avoid false positives on thin data. Display-copy only. |
| `PREMATURE_EXIT_RATIO` | 0.5 | Premature-Exit Cost (F-206, O6) — a winning closed lot held less than this fraction of the user's own average winner-hold time counts as a "quick exit" for the quick-vs-patient realized-gain comparison. Display-copy only, never gates. |
| `PREMATURE_EXIT_MIN_LOTS` | 5 | Premature-Exit Cost (F-206, O6) — minimum winning lots required in EACH of the quick-exit/patient buckets. Feature-specific, deliberately not `INVESTOR_MIRROR_MIN_CLOSED_LOTS` — that floor is sized for a larger, non-winners-only population; reusing it here would likely leave the card permanently dark on a personal-portfolio trade history. |
| `THESIS_EROSION_HAIKU_MIN` | 30 | Thesis Red Team Agent (Phase 2) — minimum erosion score (0–100) required to trigger a Haiku counter-evidence call for the position. Below this the erosion score is shown with no LLM narrative. Bounds the Phase 2 Haiku API cost to positions with material signal. **Phase 1 is inert** (no Haiku). |
| `THESIS_EROSION_BRIEF_MIN` | 50 | Thesis Red Team Agent (Phase 3, F-196) — erosion score threshold for a Daily Brief "Thesis Under Pressure" annotation. Fires when today's score meets or exceeds this floor AND the baseline row (most recent prior scored day, not literal calendar-yesterday) was below it, or — when no baseline row exists within `THESIS_EROSION_BASELINE_LOOKBACK_DAYS` (a first-ever observation) — when today's score alone meets this floor. Awareness annotation only — never a gate; deduped against tickers already shown as a deterioration/Act card in the same Brief. |
| `THESIS_EROSION_BRIEF_JUMP` | 15 | Thesis Red Team Agent (Phase 3, F-196) — a same-day score increase of this many points vs. the baseline row triggers the Daily Brief annotation regardless of whether the absolute score crosses `THESIS_EROSION_BRIEF_MIN`. Catches sudden deterioration before the absolute floor is reached. Awareness annotation only. |
| `THESIS_EROSION_BASELINE_LOOKBACK_DAYS` | 10 | Thesis Red Team Agent (Phase 3, F-196) — calendar days the Daily Brief annotation walks back to find the most recent trading day with a scored `thesis_erosion_cache` row (rows only exist on days the user visited AI Insights → Red Team, so literal calendar-yesterday is frequently blank). No row found within this window ⇒ treated as a first-ever observation, gated by `THESIS_EROSION_BRIEF_MIN` alone. |
| `DAY_SHOCK_PCT` | 5.0 | Day Shock banner (Home) — a held position moving ≥ this % (up or down) same-day triggers a "Day Shock" banner, independent of `classify_deterioration_tier`'s trend-break condition. Exists because a single-day move can occur while the position is still above its 50-day MA, where the deterioration tier stays silent. Awareness only — never alters WATCH/TRIM/EXIT tier or any recommendation. |
| `PORTFOLIO_THESIS_BASELINE_LOOKBACK_DAYS` | 14 | State of the Portfolio standing thesis (F-232, 🧾 Summary) — calendar days `app.py`'s Summary render walks back (via `db.load_portfolio_thesis()`) to find the most recent prior `portfolio_thesis` row before `portfolio_thesis.grade_prior()` grades this week's 5 claims as a HELD/SHIFTED stability ledger (mirrors `THESIS_EROSION_BASELINE_LOOKBACK_DAYS`'s precedent). Sized to cover exactly one missed week of app visits at the feature's weekly cadence. No prior row found within this window ⇒ "first standing view of the record — nothing to compare yet," never a fabricated grade. Never a gate; the ledger is a coherence/consistency read, never a right/wrong predictive score (§5.8-safe by design). |
| `PT_TARGET_LOOKBACK_DAYS` | 5 | F-169 Phase 2 (`stock_analyzer/analyst_targets.py::detect_pt_cut()`) — trading-day window (row-count, not calendar-date, to stay weekend/holiday-agnostic) the PT-cut comparison looks back over. Fewer than `LOOKBACK_DAYS + 1` distinct `analyst_target_snapshots` rows for a ticker ⇒ withheld, never a fabricated flat/neutral read. |
| `PT_TARGET_CUT_WARN_PCT` | -7.0 | F-169 Phase 2 — a consensus `target_mean` drop of this magnitude (or more) over the `PT_TARGET_LOOKBACK_DAYS` window fires a warning-level 🎯 alert in the "📉 Analyst Revisions" category even with no accompanying rating downgrade (a warning-level cut is suppressed if the rating-change watch flag already fired for the same ticker; a danger-level cut is never suppressed — see `portfolio.py::alerts()`). Opus-reviewed policy value; do not retune without a fresh review. |
| `PT_TARGET_CUT_DANGER_PCT` | -15.0 | F-169 Phase 2 — same comparison as `PT_TARGET_CUT_WARN_PCT`, danger tier. Opus-reviewed policy value; do not retune without a fresh review. |
| `THESIS_DELTA_COMPOSITE_PTS` | 5.0 | F-285 Chunk C — 🧵 Thesis page's "what changed since last review" diff (`thesis_advisor.diff_snapshots`). A composite move of at least this many points between two consecutive evidence snapshots is reported as material, independent of whether it crossed a Buy/Sell band boundary (a boundary crossing is always material regardless of this value). Opus-reviewed policy value; do not retune without a fresh review. |
| `THESIS_DELTA_EROSION_PTS` | 10.0 | F-285 Chunk C — same diff, for Thesis Red Team's 0-100 erosion score: a move of at least this many points within the same erosion label is reported as material (a label change, e.g. Softening → Eroding, is always material regardless of this value). Opus-reviewed policy value; do not retune without a fresh review. |
| `MC_HISTORY_PERIOD` | `"5y"` | 🎲 Outcome Range simulator (Risk Analysis, `stock_analyzer/monte_carlo.py`) — the `data.fetch_price_history` period string used for the long-history fetch feeding the bootstrap. Nothing else in the app fetches beyond the 6-month `bundle_loader` default; this is a dedicated, separately-cached fetch path. |
| `MC_MIN_HISTORY_DAYS` | 252 | Outcome Range — minimum trading days (~1yr) of usable Close data a ticker needs to join the correlated bootstrap. Tickers below this (recent IPOs, fetch failures) are excluded and reported in the UI, never silently dropped; their weight is renormalized among the remaining tickers. |
| `MC_TRIALS` | 2000 | Outcome Range — number of block-bootstrap trials run per simulation. |
| `MC_BLOCK_DAYS` | 20 | Outcome Range — contiguous trading-day block length (~1 month) resampled together across ALL held tickers in a given trial, so a historically correlated move (e.g. a broad tech selloff day) hits correlated names together in the resample instead of being destroyed by independent per-ticker resampling. |
| `MC_HORIZON_OPTIONS_DAYS` | `[21, 63, 252]` | Outcome Range — selectable simulation horizons in trading days (~1mo/1qtr/1yr), rendered as a radio control. |
| `MC_HORIZON_DEFAULT_DAYS` | 63 | Outcome Range — default horizon selection (~1 quarter). |

Simulation-method parameters, not investment-policy thresholds — the Outcome Range tab is diagnostic/awareness-only (same class as Stress Testing and Regime Fit) and never gates a recommendation. It deliberately does NOT attach a probability to any macro regime — it resamples real historical daily returns instead, sidestepping the same thin-data problem (`daily_regime` has only ~3 days of history) that made F-200 drop a regime-probability framing.

| `QA_REC_OUTCOME_DEFAULT_HORIZON_DAYS` | 5 | 💬 Ask (Portfolio Q&A, `stock_analyzer/portfolio_qa.py`) — trading days after a recommendation's surfacing to check the price outcome, used when the parsed question doesn't specify one. |
| `QA_MAX_RANGE_DAYS` | 365 | Portfolio Q&A — widest date range a "trades in range" question may query, so an open-ended range can't fan out into an unbounded price-history fetch. |
| `QA_REC_OUTCOME_WIDE_FETCH_DAYS` | 330 | Portfolio Q&A — rec age (calendar days) past which the `rec_outcome` price-history fetch widens from `"1y"` to `"2y"`, so a recommendation old enough that a 1-year fetch wouldn't cover `rec_date + horizon_days` gets an honest outcome instead of misreporting "not enough forward history" when the real cause was a too-short fetch window. |
| `QA_HISTORY_TURNS` | 3 | Portfolio Q&A — most-recent Q&A exchanges fed back into `parse_question()` as conversation context (multi-turn follow-ups, 2026-08-02), bounding prompt size/cost. Only the parser sees this history; `narrate_answer()` still answers from ONLY the current query's facts. |
| `QA_PREMORTEM_TRADE_MATCH_WINDOW_DAYS` | 3 | Portfolio Q&A — window (calendar days on/after a recommendation's surface date) to search for the BUY trade it was acted on by, for the `rec_outcome` Pre-Mortem cross-reference (2026-08-02): narrates the recorded Pre-Mortem risk case/exit commitment against what actually happened, retrospectively only — never a new recommendation. |
| `QA_ANALYST_COVERAGE_WINDOW_DAYS` | 30 | Portfolio Q&A — window (calendar days, EITHER side of a recommendation's surface date) to search `analyst_coverage` for the single closest row, for the `rec_outcome` "what was Wall Street saying" cross-reference (Tier 2, 2026-09-07): narrates the nearest saved consensus rating/price target as context, retrospectively only. Deliberately a separate constant from `ANALYST_COVERAGE_FRESH_DAYS`/`WORKFLOW_ANALYST_LOOKBACK_DAYS` (same order of magnitude, different anchor date and consumer) so retuning either of those can't silently move this one. |

Query-scoping parameters, not investment-policy thresholds — Portfolio Q&A is a retrospective narration layer over trade/recommendation history (see F-225 in requirements.md); it never gates or issues a recommendation.

**Session key:** `_qa_history` (Ask tab, `app.py`) — the tab's own conversational turn list (`{"question","answer","intent","facts",...}` per round), rendered via `st.chat_message`. This is a UI-local session_state key scoped to the Ask tab's own chat display — not a cross-feature publish/consume cache, so it isn't in CLAUDE.md's coordination-pattern cache-key list.

| `INVESTIGATOR_MAX_LLM_CALLS` | 3 | 🔎 Portfolio Investigator (`stock_analyzer/investigator.py`) — hard cap on LLM calls per single investigation. Normal case is 2 (one plan call, one report call); the 3rd is reserved for exactly one re-plan attempt when the first plan is rejected/unparseable. Hitting the cap fails the investigation visibly ("couldn't converge on a plan") rather than retrying further — prevents an open-ended agentic loop. |
| `INVESTIGATOR_MAX_TOKENS_PLAN` | 500 | Portfolio Investigator — max response tokens for the plan-step LLM call, which only emits a small structured JSON object naming toolbox `fn_id`s, not prose. |
| `INVESTIGATOR_MAX_TOKENS_REPORT` | 4000 | Portfolio Investigator — max response tokens for the report-synthesis LLM call (prose plus a mandatory caveats section). Bumped from 1000 (2026-09-18, live production failure): a reasoning-capable model shares this SAME budget between invisible thinking content and visible text, and 1000 wasn't enough headroom for both on `claude-opus-5` — the call returned zero text blocks with `stop_reason="max_tokens"`. |
| `INVESTIGATOR_LLM_TIMEOUT_SECONDS` | 90 | Portfolio Investigator — per-call network timeout for the plan/report LLM calls, passed explicitly by the Investigator's `llm_fn` closure (never touches `ai_provider.call_llm`'s own general-purpose default). Added 2026-09-18, same live-production session as the token bump above: raising `INVESTIGATOR_MAX_TOKENS_REPORT` gave a thinking-heavy model more room to actually use, which made the old 30s default genuinely too short — a real report call hit `anthropic.APITimeoutError` before finishing. |

Safety/cost bounds on the LLM orchestration loop, not investment-policy thresholds — the Investigator is a fixed-toolbox, read-only, awareness-only investigation tool (see `docs/plans/portfolio-investigator.md`) and never gates or issues a recommendation.

| `PERSONALIZED_DISCOVERY_MIN_MATCH_TRAITS` | 2 | Personalized Discovery (`stock_analyzer/personalized_discovery.py`, F-226) — of the 3 traits (composite band / momentum band / top sector), how many must match a candidate before the "matches your winning profile" caption renders on a 🏠 Home Grow Today pick. |
| `PERSONALIZED_DISCOVERY_PROFILE_PCTL_LOW` | 25 | Personalized Discovery — lower percentile of the user's own realized winning entries' composite/momentum scores defining the "typical winner" band. |
| `PERSONALIZED_DISCOVERY_PROFILE_PCTL_HIGH` | 75 | Personalized Discovery — upper percentile of the same band. |

New policy/method thresholds proposed alongside the feature, not investment-policy thresholds carried over from elsewhere — reuses the existing `BEHAVIORAL_MIN_SAMPLE_N` (above) for the min-sample withhold floor rather than a parallel constant. Diagnostic/awareness only — never changes which tickers clear the 5-gate `_grow_today()` pipeline, never re-scores or re-ranks a pick.

| `JUDGMENT_EXIT_SIGNAL_MAP` | dict: WATCH=-0.3, TRIM=-0.6, EXIT=-0.9, RISK_OFF=-0.9 | "🧑‍⚖️ The Judge" (Phase 0/1, `docs/plans/judgment-layer.md`) — maps an `exit_advisor` deterioration tier to a normalized `-1..+1` `position_health` opinion signal. |
| `JUDGMENT_FRAGILITY_SIGNAL_MAP` | dict: calm=0.3, caution=-0.3, fragile=-0.8 | The Judge — maps `fragility_gauge` severity to a normalized `structural_risk` opinion signal. |
| `JUDGMENT_VERDICT_SIGNAL_MAP` | dict: go=0.8, verify=0.0, caution=-0.4, skip=-0.9 | The Judge — maps a `signal_reconciliation` verdict tier to a normalized `quality` opinion signal. |
| `JUDGMENT_CONCENTRATION_BREACH_SIGNAL` | -0.8 | The Judge — `concentration` opinion signal when the largest name/sector is at or above `SINGLE_NAME_CEILING`/`SECTOR_CEILING`. |
| `JUDGMENT_CONCENTRATION_NEAR_BREACH_SIGNAL` | -0.3 | The Judge — `concentration` opinion signal when at/above `JUDGMENT_CONCENTRATION_NEAR_BREACH_RATIO` of a ceiling but not yet breached. |
| `JUDGMENT_CONCENTRATION_NEAR_BREACH_RATIO` | 0.8 | The Judge — "near" a hard ceiling is defined as 80% of `SINGLE_NAME_CEILING`/`SECTOR_CEILING`. |
| `JUDGMENT_CONCENTRATION_CLEAR_SIGNAL` | 0.3 | The Judge — `concentration` opinion signal below the near-breach ratio on both ceilings. |
| `JUDGMENT_VETO_PROTECTIVE_THRESHOLD` | -0.4 | The Judge — a protective-dimension opinion (`position_health`/`concentration`/`structural_risk`/`leverage`) at or below this hard-suppresses EVERY same-ticker positive acquisitive-dimension (`quality`/`momentum`) opinion outright, never blended (Q1's protective-veto routing class, added after the 2026-08-03 Opus design review found the original weighting-vs-contradiction dichotomy was a false split). The most severe (lowest-signal) protective opinion wins when more than one qualifies — fixed in the Phase 1 code review after an initial "first found" implementation was flagged as order-dependent. |
| `JUDGMENT_CONTRADICTION_MIN_MAGNITUDE` | 0.3 | The Judge — minimum `\|signal\|` for a same-dimension, opposite-sign opinion pair from two different sources to be flagged as a contradiction; avoids flagging near-neutral noise as a real conflict. |
| `JUDGMENT_SCORE_MIDPOINT` | 50.0 | The Judge — 0-100 score-scale midpoint used to normalize `composite_score`/`scanner_momentum` opinions to the `-1..+1` signal range via `(score - midpoint) / midpoint`. |
| `JUDGMENT_HORIZON_MOMENTUM_DAYS` | 5 | The Judge Phase 2 — trading days from `signal_date` before a `momentum` opinion is graded against realized forward alpha; mirrors the Entry Timing tab's Day+5 precedent for a short-term technical read. |
| `JUDGMENT_HORIZON_QUALITY_DAYS` | 20 | The Judge Phase 2 — grading horizon for `quality` opinions (composite_score/verdict_reconciliation); mirrors Entry Timing's Day+20 for a longer fundamental thesis. |
| `JUDGMENT_HORIZON_POSITION_HEALTH_DAYS` | 10 | The Judge Phase 2 — grading horizon for `position_health` opinions (exit_advisor WATCH/TRIM/EXIT/RISK_OFF); a near-term protective read, shorter than `quality`. |
| `JUDGMENT_HORIZON_CONCENTRATION_DAYS` | 20 | The Judge Phase 2 — grading horizon for portfolio-wide `concentration` opinions; paired to the same horizon as `quality` since overweight-position risk plays out on a similar timescale to a fundamental thesis, not a single-day shock. Proposed 2026-08-03, not yet observed against real data — flag if it feels wrong once grades accumulate. |
| `JUDGMENT_HORIZON_STRUCTURAL_RISK_DAYS` | 10 | The Judge Phase 2 — grading horizon for portfolio-wide `structural_risk` opinions (fragility_gauge); paired to the same horizon as `position_health` as a near-term protective read. Same caveat as `JUDGMENT_HORIZON_CONCENTRATION_DAYS`. |
| `JUDGMENT_TRACK_RECORD_NEUTRAL_ACCURACY` | 0.5 | The Judge Phase 3 — the accuracy (coin-flip) that yields a neutral 1.0x blend-weight multiplier; a witness's `track_record_summary()` accuracy is divided by this to derive its raw multiplier before clamping. |
| `JUDGMENT_TRACK_RECORD_WEIGHT_FLOOR` | 0.25 | The Judge Phase 3 — minimum blend-weight multiplier a witness's track record can apply, once its `(source, dimension)` pair clears `BEHAVIORAL_MIN_SAMPLE_N`; a poor track record can drop a witness to a quarter-weight but never fully silence it. User-confirmed "moderate" band, 2026-08-03. |
| `JUDGMENT_TRACK_RECORD_WEIGHT_CEILING` | 2.0 | The Judge Phase 3 — maximum blend-weight multiplier a witness's track record can apply; a strong track record can up to double a witness's say but never let it dominate the blend alone. Applies only inside the confidence-weighted blend — the protective veto and contradiction audit are never weighted. User-confirmed "moderate" band, 2026-08-03. |
| `TRACK_RECORD_MIN_EDGE_PP` | 15.0 | 🪞 Track Record "judgment vs app" finding (`trade_review.build_insights` Finding 1, via `track_record_edge.judgment_vs_app`) — smallest app-followed vs deviated BUY win-rate gap, in percentage points, worth calling. Below it the page says the two win at similar rates. Owner decision 2026-12-15 (compares BUY rows only). |
| `TRACK_RECORD_EDGE_CONFIDENCE` | 0.95 | The same finding — the gap must also pass Fisher's exact test (two-sided) at this confidence (p at or below 1 − 0.95) before the page gives advice; a gap of 15 pp or more that does not pass reads "a gap this size could still be chance" with no advice. Owner decision 2026-12-15. |
| `TRACK_RECORD_WIN_RATE_STRONG_PCT` | 60 | 🪞 Track Record tiles (App-Followed, Deviated, Panic-Window): a win rate at or above this reads strong (green), via `trade_review.tile_tone`; the panic-day benefit finding also needs it. Owner 2026-12-16 (TrackRecordVerdictLiterals, batch W1): the literal named, value unchanged. No coloured verdict reads it any more: the What the Data Says chip shows facts only. |
| `TRACK_RECORD_WIN_RATE_WEAK_PCT` | 40 | 🪞 Track Record tiles: a win rate at or above this and below `TRACK_RECORD_WIN_RATE_STRONG_PCT` reads mixed (amber); below it reads weak (grey on App-Followed, red on Deviated and Panic-Window). Owner 2026-12-16: literal named, value unchanged. |
| `TRACK_RECORD_MIN_JUDGED` | 3 | 🪞 Track Record: fewer judged trades than this in the window reads "⏳ Not enough data yet" (`build_insights` `data_thin`), and a tile with fewer judged trades stays neutral grey instead of colouring (owner Q3 2026-12-18: the tiles reuse the window's floor, so 1 of 1 no longer reads green). |
| `TRACK_RECORD_PANIC_MIN_TRADES` | 2 | 🪞 Track Record: panic-day trades (S&P ≤ −1.5% days) needed before the panic-window finding fires. Owner 2026-12-16: literal named, value unchanged. |
| `TRACK_RECORD_PANIC_PNL_USD` | 50 | 🪞 Track Record: the panic-window finding fires on a net P&L of at least this many dollars either way (a cost at or below −$50, or a benefit at or above +$50 with a win rate at or above `TRACK_RECORD_WIN_RATE_STRONG_PCT`). Owner 2026-12-16: literal named, value unchanged. |
| `COMPARE_TIE_GAP` / `COMPARE_FCF_YIELD_GAP_PCT` / `COMPARE_BETA_GAP` / `COMPARE_SHARPE_GAP` | 3 / 0.5 / 0.15 / 0.2 | ⚖️ Compare page 2-ticker verdict (`comparison.py`) — a composite gap below `COMPARE_TIE_GAP` defers to sub-factor tie-breakers, cited only when the FCF-yield/beta/Sharpe gap between the two tickers clears its own threshold. Were bare literals (2026-08-04 audit finding) |
| `SENTIMENT_VELOCITY_THRESHOLD` / `SENTIMENT_DIVERGENCE_PRICE_PCT` / `SENTIMENT_VELOCITY_MIN_ARTICLES` | 0.10 / 3.0 / 4 | `sentiment_velocity.py` — compound-score shift considered meaningful (Improving/Deteriorating label), 7-day price move % needed to flag a price-sentiment divergence, and min articles required to compute a velocity read at all. Were bare literals (2026-08-04 audit finding) |
| `PREMARKET_FUTURES_TONE_PCT` / `PREMARKET_MOVER_MIN_PCT` | 0.4 / 0.5 | `premarket.py` — ES=F % change cutoff for `futures_tone()`'s bull/bear/flat read, and the min \|% change\| for a held/watchlist ticker to qualify as a pre-market mover. Were bare literals (2026-08-04 audit finding) |
| `TRADE_PRICE_SANITY_FLOOR` / `TRADE_PRICE_SANITY_RATIO_LOW` / `TRADE_PRICE_SANITY_RATIO_HIGH` / `TRADE_DUP_SUBMIT_WINDOW_SEC` | 0.10 / 0.5 / 2.0 / 15 | Trade Journal (app.py) anti-fat-finger guards — entered price below the floor, or too far (ratio) from the live market price, blocks submission as a probable typo (overridable); the dedup window rejects an identical (ticker, action, shares) resubmit within N seconds. Data-integrity, not an investment gate. Were bare literals despite the same form correctly importing `RR_ENTRY_MIN`/`COMPOSITE_BUY` from here (2026-08-04 audit finding) |
| `ALPHA_ATTRIBUTION_MIN_SNAPSHOT_DAYS` | 180 | AI Insights → Alpha Attribution panel (app.py) — daily-snapshot history needed before the factor-attribution decomposition activates. **As of F-247 (2026-08-21) the measured quantity is DISTINCT CAPTURED snapshot dates; it was previously the calendar span between the first and last snapshot.** The literal is unchanged but its unit is not, so the effective bar is materially stricter (~180 sessions is ~8.6 months of unbroken capture, and more with any gap) — a gapped history could previously clear a 180-day span while holding very little data. Display/activation-gate only, feature not yet active. Was 8 bare literal copies of "180" (2026-08-04 audit finding) |

These are the "-1..+1 signal cutpoints" and veto/contradiction boundaries the design
review explicitly required to live here rather than as inline literals in `app.py` —
same investment-policy-adjacent reasoning as any other threshold in this file, even
though Phase 1 has no authority to act on them yet (read-only, no gating). Confirm
before tuning. See §6.29 (`judgment_opinions` table) and
`docs/plans/judgment-layer.md` for the full design.

| `VOL_FORECAST_HORIZON_DAYS` | 20 | Predictive Modeling Shadow Layer, Phase 1 (F-234, MEASUREMENT-ONLY) — forecast target: N-trading-day forward realized volatility (annualized), per held ticker + the portfolio aggregate. Matches the maturation cron's `made_at + horizon_days` window and the backfill script's target-window length. **Model parameter, NOT a decision gate** — see §6.31 (`model_predictions`) and `docs/plans/predictive-modeling-shadow-layer.md`. |
| `VOL_FORECAST_EWMA_LAMBDA` | 0.94 | Predictive Modeling Shadow Layer — RiskMetrics' fixed EWMA decay factor for the v1 volatility forecaster (`vol_forecast.forecast_vol_ewma`). NOT fitted to this app's data — a classical constant, so v1 carries no backtest-leakage risk the way a fitted model (GARCH-MLE, gradient-boosted trees) would if it were ever backfilled. Model parameter, not a gate. |
| `PREDICTION_MIN_MATURED_N` | 20 | Predictive Modeling Shadow Layer — minimum matured (`realized_value` populated) `model_predictions` rows before `prediction_scoring.score_predictions()` reports a real `skill_score` number; below this, skill is withheld (`None`), same "not yet meaningful" discipline as `ENGINE_TRACK_MIN_CALLS`/`BEHAVIORAL_MIN_SAMPLE_N` elsewhere. Also reused (deliberately, not a parallel constant) as the floor for `skill_score_live_only`, so a headline skill number can't be inflated by a handful of live rows behind a mostly-backfilled sample. Measurement floor only — never a decision gate. |
| `PREDICTION_BACKFILL_PERIOD` | "5y" | Predictive Modeling Shadow Layer — depth of `scripts/backfill_vol_predictions.py`'s price-history fetch, per-ticker scope only (PORTFOLIO-scope backfill needs actual historical weights, bounded to known `trades` history, not 5 years — deliberately not built). Matches the existing `MC_HISTORY_PERIOD` constant/fetch-path precedent (Outcome Range simulator) rather than inventing a new one. |
| `EARNINGS_MOVE_LEAD_DAYS` | 3 | Predictive Modeling Shadow Layer, Phase 2 (F-234, earnings-move magnitude, MEASUREMENT-ONLY) — trading-day window (upper bound; lower bound is a fixed 1 trading day) before a scheduled earnings print in which a `model_predictions` row (`model_name="earnings_move_v1"`) may be written. Model parameter, NOT a decision gate — see `docs/plans/predictive-modeling-shadow-layer.md` §Phase 2 design. |
| `EARNINGS_MOVE_BASELINE_K` | 6 | Predictive Modeling Shadow Layer, Phase 2 — trailing prior earnings prints used to compute `baseline_value` (median, not mean — robust to one blow-out quarter), drawn from this ledger's OWN previously-matured `earnings_move_v1` rows for the same ticker (live-only, no backfill). A ticker with fewer than K matured prior rows is excluded (survivorship), never defaulted to a sector constant. |
| `EARNINGS_MOVE_MIN_NEXT_GAP_DAYS` | 45 | Predictive Modeling Shadow Layer, Phase 2 — maturation-time reschedule-vs-genuine-next-print separator, in calendar days. A real next quarterly print sits ~90 days out from the frozen `event_date`; a fresh next-earnings lookup finding one CLOSER than this means the frozen date was a postponement, not a real print, and the pending row is withdrawn (`db.withdraw_unmatured_model_prediction`) rather than silently re-keyed or scored against the wrong date. |
| `EARNINGS_MOVE_TARGET_METRIC` | "earnings_move_pct_v1" | Predictive Modeling Shadow Layer, Phase 2 — `target_metric` column value for earnings-move rows, distinguishing this target from any future v2 redefinition. Display/schema label, not a gate. |
| `IMPORTED_TRADE_ANCHOR_ET_HOUR` | 16 | Assumed ET fill time for an **imported** trade that carries a date but no time (broker sync / CSV / RH-text). Those writers sent a bare date, Postgres cast it to **midnight UTC** in the `timestamptz` column, and midnight UTC is the **prior evening in ET** — so every `tz_convert("America/New_York")` reader dated the trade a day early. Two live defects came from this: Today's P&L dropped a trade imported the same day (its cash leg never entered the delta), and `risk_advisor`'s buy/trim whiplash suppression **failed open**. `market_time.et_anchor_iso` stops new rows being written that way; `trade_time.normalize_traded_at` repairs existing ones at load. **The value is CONSTRAINED, not free: must be ≥ 0 and < 19.** At 19:00+ ET the anchor rolls into the next **UTC** day, which would silently re-date every UTC-date reader — including `tax_advisor`'s lot dates (a wash-sale or LTCG boundary can turn on one day). (`broker_sync`'s dedup key was such a reader until 2026-11-07; since TJDate C4 it takes the ET date of the normalized `traded_at`.) 16:00 = market close: honest for an unknown fill time, and it sorts imports *after* the regular session, which also fixes a latent FIFO-replay bug. `tests/test_trade_time.py` pins the safe band so an edit past it fails loudly. Data-integrity constant, not an investment threshold. |
| `BROKER_DRIFT_SHARE_TOL` | 0.001 | Share-count tolerance below which a held ticker counts as matching rather than a real quantity mismatch, absorbing fractional-share rounding noise. Data-integrity tuning, not an investment threshold. **FOUR consumers share this one number** — deliberately, because it is a single question ("is this share difference real or float noise") rather than four policies: **(1)** SnapTrade broker integration (`stock_analyzer/broker_sync.py`, `docs/plans/snaptrade-broker-integration.md`) — `diff_positions()` comparing the live broker feed against the app's `trades`-derived shares; **(2)** F-250 day-P&L integrity (`stock_analyzer/daily_pnl.py`) — `reconcile_baseline()` comparing the prior-close snapshot baseline against current holdings, and `fill_late_logged_baseline()` checking the journal replay against held shares; **(3)** account-snapshot repair (`stock_analyzer/account_snapshot_repair.py`) — whether a stored `account_daily_snapshots` book still matches the journal replay for a ticker touched by a late-logged trade; **(4)** the Trade Journal duplicate-entry warning (`stock_analyzer/trade_confirm.py`, TJDate D0) — whether a new entry has the same share count as an existing journal row. Retuning this for the broker feed also moves the day-P&L guard, the snapshot-repair check and the duplicate warning; if they ever need to diverge, split them rather than compromising on one value. |
| `JOURNAL_MATCH_PRICE_TOL_USD` | 0.01 | 2026-11-06, TJDate D0 (owner-agreed 2026-11-02 as U4). Two trade prices count as "the same price" within this many dollars (`stock_analyzer/trade_confirm.py`, the Trade Journal duplicate-entry warning). It absorbs Robinhood's 2-dp rounding of the stored price (`raw_price` 136.425 stored as 136.43, P0 Q3). Second consumer (2026-11-10, TJDate C5): the journal vs Robinhood comparison (`stock_analyzer/journal_broker_match.py`, via `trade_entry_checks._same_price`). |
| `JOURNAL_MATCH_WINDOW_SESSIONS` | 3 | 2026-11-07, TJDate C4 (owner-agreed 2026-11-02 as U4). How many trading sessions apart a Robinhood fill and a journal row may be and still be compared as possibly the same trade. Consumers: the journal vs Robinhood comparison (`stock_analyzer/journal_broker_match.py`, TJDate C5, 2026-11-10), whose verdicts 📥 Pending Imports shows since TJDate U9 (2026-11-12, `pending_import_verdict.py`), and the log-time Robinhood check (`trade_entry_checks.pending_fill_findings` / `fills_since`, TJDate C2b). Replaces the old `window_days=3` calendar-day literal, which counted a weekend as two days. Its first consumer, the Pending Imports "Possible match" hint (`broker_sync.find_pending_match_candidates`), was retired by TJDate U9b. |
| `JOURNAL_MATCH_LOOKBACK_DAYS` | 35 | 2026-11-10, TJDate C5 (owner-agreed 2026-11-02 as U4). Calendar days of journal rows and Robinhood fills compared by the journal vs Robinhood matcher (`stock_analyzer/journal_broker_match.py`); must stay <= `ACCOUNT_SNAPSHOT_REPAIR_LOOKBACK_DAYS` (test-pinned) so a proposed correction lands inside the automatic account-row repair. |
| `JOURNAL_MATCH_BROKER_LAG_SESSIONS` | 2 | 2026-11-10, TJDate C5, owner decision D1. A journal row with no Robinhood record reads "not in Robinhood" only once the last completed transaction sync is on a later date and at least this many trading sessions after it; before that, "not compared yet" (`journal_broker_match._judged`, `match_coverage`). |
| `JOURNAL_MATCH_MAX_FILLS` | 6 | 2026-11-10, TJDate C5. Most Robinhood fills tried as the combination behind one journal row (a whole day's fills are always tried together, whatever their number). |
| `JOURNAL_MATCH_MAX_CANDIDATES` | 12 | 2026-11-10, TJDate C5. More unmatched fills than this near one journal row: no subset search, the row reads "too many fills" (`TOO_MANY`). |
| `AFTER_CLOSE_FILL_EXTRA_SESSIONS` | 1 | R7J, owner 2026-12-13. When Robinhood's fill time for an order is not known, an order placed after the close on a session day (before 20:00 ET) may have filled on its own day or this many sessions later; `fill_session.fill_dates` returns both as the fallback `choices` (Log This Trade asks for a pick) and accepts both for a link. Also widens the pending-fills read bound (`trade_entry_checks.fills_read_floor`, `journal_broker_match.fills_read_since`) by the same number of sessions. |
| `OVERNIGHT_SESSION_START_ET` | (20, 0) | R7J, owner 2026-12-13 (Q1). A fill executed at or after this ET clock belongs to the next trading session; the ET date of the execution time is used before it (00:00 to 04:00 fills keep their own day, and so do 16:00 to 20:00 after-hours fills). Matches the 16:00 ET broker anchor and `account_snapshot_repair`'s `late_trades` rule (`traded_at <= cash_as_of`), so no wrong daily account row. Assumes Robinhood dates overnight trades to the next day (unconfirmed: no fill so far falls between 20:00 and 24:00). Consumer: `fill_session.fill_session_date`. |
| `ORDER_ACTIVITY_PLACED_MATCH_SEC` | 60 | R7J, owner 2026-12-13 (Q4). An order from SnapTrade's orders feed is joined to a BUY / SELL activity (to read its `time_executed`) only when the order's `time_placed` is within this many seconds of the activity's `trade_date`; the same number is the slack allowed when an execution time reads earlier than the placement time. Probe 2026-12-13: all 145 activities in 90 days paired to the minute. Consumers: `broker_orders.executed_times_by_txn`, `fill_session.fill_dates`. |
| `SNAPTRADE_ORDERS_MAX_DAYS` | 90 | R7J, owner 2026-12-13. SnapTrade's own cap on the `days` argument of the orders endpoint (`get_user_account_orders`); an API limit, not a policy value. Used by the broker cron's orders read (R7J C2). |
| `TRADE_LOG_DUP_WINDOW_SESSIONS` | 1 | 2026-11-06, TJDate D0, owner decision on the P0 Q7 calibration. A new Trade Journal entry is compared with existing rows up to this many trading sessions away: the same ET date matches on ticker + action + shares (the same price, or the same size at a different price), an adjacent session only at the same price. 0 would check the same ET date only. Q7 over the whole journal (21 same ticker / action / shares pairs within 3 days): 0 adjacent-session firings, 5 same-day different-price pairs (all genuine split fills). A match warns with one confirm tick; it never blocks. |
| `TRADE_LOG_PRICE_BAND_TOL_PCT` | 1.0 | 2026-11-09, TJDate C1 (owner-agreed 2026-11-02 as U4). The Trade Journal log-time price check (`stock_analyzer/trade_entry_checks.py`, `price_band_finding`) flags a logged price that sits more than this many percent outside that session's split-adjusted, dividend-unadjusted daily low-high (band = low x (1 - tol/100) to high x (1 + tol/100), both edges inclusive). Regression: OKTA 2026-11-02 logged at 171.88 against a real 189.14 fill. Not yet wired into the form (C2). |
| `TRADE_LOG_PRICE_CHECK_MAX_AGE_DAYS` | 35 | 2026-11-09, TJDate C1 (owner-agreed 2026-11-02 as U4). A trade dated more than this many calendar days before today (ET) is not price-checked: `price_band_finding` returns `unchecked` with the reason, never a silent in-band. |
| `NYSE_REGULAR_OPEN_ET` | (9, 30) | 2026-11-09, TJDate C1 (owner-agreed 2026-11-02 as U4). (hour, minute) ET the regular NYSE session opens. `trade_entry_checks.session_hours` / `default_trade_date` / `time_findings`: a fill is regular-hours when open <= t <= close. A calendar fact. |
| `NYSE_REGULAR_CLOSE_ET` | (16, 0) | 2026-11-09, TJDate C1 (owner-agreed 2026-11-02 as U4). (hour, minute) ET the regular session closes, close INCLUSIVE (closing-auction prints at 16:00:00). Early-close days take `NYSE_EARLY_CLOSES` (float hours) instead. A calendar fact. |
| `QTY_DRIFT_TRUNCATION_AMBIGUITY_SHARES` | 1.0 | 2026-08-24. A DIFFERENT question from `BROKER_DRIFT_SHARE_TOL` above (that one absorbs float rounding noise; this one absorbs `int()` truncation ambiguity, ~1000x larger). `stock_analyzer/daily_pnl.py`'s `reconcile_baseline()` `qty_drift` unit guard: held/baseline shares are `int()`-truncated (`portfolio.build_portfolio_df`) while today's trade deltas are raw to 4dp, so a fractional fill can make a truncated share count look "off" by less than a share when it isn't a real drift. **Mathematically derived, not a judgment call**: truncation error per side is provably in `[0, 1)`, so the true drift can differ from the observed one by at most just under 1.0 share — any observed residual `>= 1.0` cannot be truncation noise and is always reported. Replaced an earlier all-or-nothing version of this guard that skipped the WHOLE check on any fractional-fill day regardless of the residual's size, which silently swallowed a 9.5-share drift in the test that exposed it (`tests/test_daily_pnl.py::test_qty_drift_guard_catches_a_large_drift_despite_a_same_day_fractional_fill`). Only a genuinely sub-1.0-share residual on a fractional-fill day is still suppressed now — that narrower blind spot is the mathematical floor, not a policy choice. See `project_today_pnl_scope` memory. |
| `SNAPTRADE_BALANCE_STALE_HOURS` | 25 | SnapTrade broker integration — max age of the last successful SnapTrade balance sync before the 💰 Account page shows a stale-data banner rather than trusting an old `account_cash` row. 25h (not 24h) mirrors the existing daily-cron-lane staleness convention elsewhere, absorbing normal cron-fire jitter past a strict 24h cycle. Display-only staleness gate. Since #34c C2 (2026-12-16) also the maximum age of the latest `broker_connection_status` row: an older row grades the Robinhood connection check **warn** (`broker_connection.decide` reason `row_stale`), so a broker lane that stops writing status rows can't silence the alarm. |
| `SNAPTRADE_HOLDINGS_REFRESH_STALE_HOURS` | 36 | #34c C2 Robinhood connection alarm (owner 2026-12-16): `broker_connection.decide` flags `holdings_stale` when the oldest SnapTrade holdings stamp in the latest `broker_connection_status` row is more than 36 h older than that row's `checked_at` (strict; exactly 36 h is clean). Elapsed hours, not trading sessions: C1 capture showed SnapTrade refreshing once per calendar day, weekends and holidays included (47 runs 11-21..12-14, longest healthy gap ~26 h; block 5 on 2026-12-16: max 24.1 h over 51 runs), so 36 h alarms about 10 h past the longest healthy gap. Supersedes the plan's session count (U1). Severity warn; caveats the broker drift check ("stale"). **Since LeverageLimits C5-2b (2026-12-24) sizing reads it too:** `cash_as_of.decide` treats a broker cash save more than 36 h after the selected account's SnapTrade stamp (`account_cash.broker_as_of`) as SnapTrade's older copy, so the buy budget ages from the stamp, takes off gap buys and adds them to the leverage gross (strict; exactly 36 h is current). Tuning this value moves sizes. |
| `SNAPTRADE_TXN_LAG_FLAG_DAYS` | 2 | #34c C2 Robinhood connection alarm (owner 2026-12-16): `broker_connection.decide` flags `txn_lag` when SnapTrade's fills (transactions) date is this many calendar days or more behind, measured as the SMALLER of the lag behind the run's ET date and the lag behind SnapTrade's own latest holdings refresh (UTC date). Healthy reads are at most 1 (block 5, 2026-12-16: holdings-relative lag 1 on all 51 runs, run-relative 2 on 25 of them, so a run-relative lag alone would alarm on about half the runs). Supersedes U4 (transactions date display-only). Severity warn; never caveats the drift check (drift compares holdings, not fills). |
| `SNAPTRADE_SYNC_MAX_TXN_LOOKBACK_DAYS` | 90 | SnapTrade broker integration — bounds the `broker` cron lane's transaction-history fetch window (days back from now). Prevents an unbounded historical pull on first connect or after a long SnapTrade/cron outage; anything older is expected to already be in `trades` via manual/CSV entry. Data-integrity/operational bound, not an investment threshold. |
| `SNAPTRADE_REQUEST_TIMEOUT_SEC` | 15 | SnapTrade broker integration — per-call wall-clock timeout for `stock_analyzer/snaptrade_client.py`. Same operational-cap convention as `DATA_YF_REQUEST_TIMEOUT_SEC` — bounds a single hung SnapTrade call so the `broker` cron lane fails loud instead of blocking the job budget. |
| `HOLD_RECHECK_CALENDAR_DAYS` | 7 | The "re-check {date}" the 📈 Analysis Trade Plan box names for a HELD Hold (`session_dates.recheck_date`, Option B C2, owner Q8-6 2026-12-20): today plus this many calendar days, then forward to the next NYSE session (`data.is_trading_day`), so a weekend or holiday date is never named (Fri 12-18 reads Mon 12-28, not Fri 12-25). Was a bare `timedelta(days=7)` in app.py; the value is unchanged. Wording only: moves no stop, size or recommendation. |
| `LOGIN_DELAY_AFTER_FAILS` | 3 | Login throttle (`login_throttle.py`, N1 C3): a client's 3rd failed password (and each after it) sleeps `LOGIN_DELAY_SEC`. Per client key in server memory, not per browser session (a new session used to reset the count). Unchanged per-visitor behaviour. |
| `LOGIN_DELAY_SEC` | 2 | Login throttle: seconds slept on each failure from the `LOGIN_DELAY_AFTER_FAILS`-th. |
| `LOGIN_LOCK_AFTER_FAILS` | 10 | Login throttle: a client's 10th failed password locks that client's form for `LOGIN_LOCK_SEC`; the count restarts when the lock lapses. |
| `LOGIN_LOCK_SEC` | 300 | Login throttle: per-client lock length (5 minutes). |
| `LOGIN_GLOBAL_LOCK_AFTER_FAILS` | 30 | Login throttle overall backstop (owner approved 2026-12-18): this many failed passwords across ALL clients inside `LOGIN_GLOBAL_WINDOW_SEC` lock the password form for everyone for `LOGIN_GLOBAL_LOCK_SEC`, so a spoofed or rotated client key cannot get around the per-client limit. The remember-me cookie path runs first and is never locked. |
| `LOGIN_GLOBAL_WINDOW_SEC` | 900 | Login throttle: sliding window (15 minutes) for the overall failure count. |
| `LOGIN_GLOBAL_LOCK_SEC` | 900 | Login throttle: overall lock length (15 minutes). |
| `INCOME_EVENT_DEDUP_DATE_TOL_DAYS` | 3 | 2026-09-11, F-268 cross-path income-event dedup follow-on. A manual CSV statement import and the live SnapTrade broker-sync cron can both capture the SAME real dividend/interest/fee event under independent ids (found: 12 duplicate rows in production). `stock_analyzer/broker_sync.py`'s `income_event_subtype()` maps BOTH vocabularies (Robinhood `Trans Code` and SnapTrade `type`) into one canonical subtype, and a match requires the same (ticker, canonical subtype) + SIGNED amount to the cent, within this many days — absorbing the CSV statement date vs. SnapTrade activity date sometimes differing by a day or two for the identical event. Used by `classify_transactions()`'s write-time defense (`existing_income_events` param) and the read-side backstop `dedupe_income_events()` (applied in 🧾 Cash Activity and `capital_vs_margin.reconstruct_daily_cash()`). Data-integrity dedup tolerance, not an investment threshold — chosen well below the shortest realistic gap between two genuinely distinct recurring events of the same subtype/amount/ticker (e.g. monthly dividends ~30 days apart), so it cannot collapse two real, distinct payments. |
| `ETF_COMPOSITE_WEIGHTS` | `{technical: 0.70, cost: 0.30}` | ETF-support Phase 2 (`docs/plans/etf-multi-asset-support.md`). `etf_scoring.etf_composite`'s weighted blend for an ETF/fund — NOT the equity `COMPOSITE_WEIGHTS` mix, since 65% of that mix (business_quality + valuation) is structurally unmeasurable for a fund. Owner sign-off obtained 2026-09-27 before implementation. |
| `ETF_COMPOSITE_WEIGHTS_VERSION` | 1 | Provenance stamp for `ETF_COMPOSITE_WEIGHTS`' own weight VALUES, mirroring `COMPOSITE_WEIGHTS_VERSION`'s convention. `1` = the only weight set so far, `{technical .70, cost .30}` (2026-09-27 onward). |
| `ETF_EXPENSE_RATIO_CHEAP_PCT` | 0.20 | `etf_scoring.expense_ratio_score` — at/below this expense ratio (percent units, matches `etf_facts["net_expense_ratio"]`), cost score = 100 (ceiling). |
| `ETF_EXPENSE_RATIO_EXPENSIVE_PCT` | 0.75 | `etf_scoring.expense_ratio_score` — at/above this expense ratio, cost score = `ETF_COST_SCORE_FLOOR`. Linear interpolation between this and `ETF_EXPENSE_RATIO_CHEAP_PCT`. |
| `ETF_COST_SCORE_FLOOR` | 25 | `etf_scoring.expense_ratio_score` — an expensive fund's cost score never drops below this; a high fee is a real drag, not a disqualifier, so the cost pillar never zeroes out. |
| `ETF_AUM_THIN_FLOOR_USD` | 50,000,000 | A fund's assets (`etf_facts.total_assets`) floor. Two uses: (1) the hard new-pick floor of a fund on 🏠 Grow Today since ETF Phase 2b and, since EtfBuyBarSplit C2b (F-396, 2026-12-29), on every page (`fund_buy_bar.score_legs` via `entry_eligibility.check_fund_bar`): under the floor (strict `<`) is "Not a buy", unknown assets are "No decision" (fails closed); (2) `etf_scoring.etf_aum_thin`, the "thin" caption in 🏠 Home's Research a Stock Key Context (`quick_research.py`). **Never feeds `etf_composite`, never read by `risk_advisor`/`exit_advisor`.** (Corrected 2026-12-29: this row said "awareness-only" after Phase 2b had made it a hard floor.) |
| `ETF_LOOKTHROUGH_CACHE_MAX_AGE_DAYS` | 30 | ETF-support Phase 3a. Max age the persistent ETF sector look-through cache (Supabase `etf_lookthrough_cache`, `bundle_loader.load_bundle`) stays valid before a live `yfinance funds_data` re-fetch is attempted. Checked cache-FIRST (opposite order from `FUNDAMENTALS_CACHE_MAX_AGE_DAYS`'s live-first pattern) since a fund's sector composition moves far more slowly than a stock's fundamentals. Awareness-only diagnostic (feeds `portfolio.real_sector_exposure_with_lookthrough`, never a gate) — changing it is still an investment-policy call. |
| `ETF_MAX_PICKS` | 1 | ETF-support Phase 2b (`docs/plans/etf-multi-asset-support.md` "Phase 2b" section, owner-approved 2026-09-28). `daily_briefing._grow_today`'s separate daily allowance for ETF new-pick candidates (drawn from the owner-curated `etf_registry` table), independent of `GROW_MAX_PICKS_BULL`/`GROW_MAX_PICKS_DEFAULT` — stops an index pick from crowding out single-name stock ideas and prevents a bull run from filling the pick list with "buy the index" every day. The only genuinely new policy magnitude in Phase 2b; every other Phase 2b decision reuses an existing constant (`COMPOSITE_STRONG_BUY` as the ETF new-pick composite bar, `ETF_AUM_THIN_FLOOR_USD` as a hard new-pick gate). |

### 4.0.2 Cross-feature coordination caches

Features publish to `st.session_state` when they own a piece of decision state; downstream features read it. When the producer fails, the consumer treats the absence as an "offline" state — not as "no constraint."

**After a trade (A6, F-372, 2026-12-25).** A cache stamped at an older `_coord_epoch` still describes the book from before the trade. Decision consumers no longer read such a cache under a disclaimer: they go through `stale_withhold` (`book_state` over 🏠 Home's memo `book_sig` / date / epoch, `filtered_brief` / `PartialRead` for the calls that still stand, `banner` for the page-top line and the one 🔄 Refresh from Home button). `coord_freshness.decide_stale_banner` is the caption tier only (non-Home producers and figure pages). The memo carries `book_sig` (`home_currency.holdings_signature`); `_sw_return_to` / `_sw_refresh_run` are navigation flags, not caches. **🔍 Market Scanner (batch 1b C3c-3, 2026-12-26, F-389)** is decision surface "sc": `SURFACE_KEYS["sc"]` lists the six keys the buy-call relay reads (`_grow_composites`, `_port_risk_cache`, `_reduce_calls`, `_new_position_budget_cache`, `_home_synth_cache`, `_group_cap_cache`), and a changed book draws the same page-top banner as 📈 Analysis ("an"). **🔔 Catalyst Watch (batch 1b C3d, 2026-12-26, F-391)** is decision surface "cw": `SURFACE_KEYS["cw"]` lists five keys (`_grow_composites`, `_port_risk_cache`, `_new_position_budget_cache`, `_home_synth_cache`, `_group_cap_cache`; not `_reduce_calls`, because 📡 Radar and 🧭 Entry Candidates list only names you don't hold). **📄 Full report (A8 C2-3, 2026-12-27)** is decision surface "rp": `SURFACE_KEYS["rp"]` lists the same six keys as "sc" (the popup on 🏠 Research a Stock relays that box's own decision, `_relay_buy_view`'s dict, and never reads the book or the decision again; its only own computation is the display-only group line, from the decision's own group read), and a changed book draws the same page-top banner inside the popup.

| Cache key | Producer | Consumers | Purpose |
|---|---|---|---|
| `_snapshot_stamp` / `_snapshot_expired_from` | 🏠 Home branch entry; `_refresh_portfolio_cache_after_trade` (`home_currency.republish_stamp`: keeps an existing stamp) | Module-top expiry (`home_currency.plan_expiry`, before the sidebar); `_render_portfolio_not_loaded` (`not_loaded_reason`) | R3 C3 / F-260g: on an ET date change or the 09:30 open, every Home-produced cache (`home_currency.expiry_keys()`) is popped so other pages fall to "Open 🏠 Home" with a dated reason; detail in docs/coordination-caches.md |
| `_port_risk_cache` | Portfolio page (`compute_portfolio_risk_metrics`) | Stock Analysis Trade Plan, Watchlist `_portfolio_risk_gate` | Beta envelope checks across pages |
| `_risk_high_alerts_cache` | Portfolio page (after `build_risk_advisor_recommendations`) | Watchlist | ENTER_NOW gates against active HIGH risk alerts |
| `_grow_today_sectors_cache` | After `build_daily_briefing` | None since BuyWindowSplit Part 2 C4c-0 (`ed68cbbe`, 2026-12-27) | Was the Watchlist's sector-overlap warning when both features picked the same sector; deleted under the golden rule (registry entry stays until C4f) |
| `_group_cap_cache` | 🏠 Home (`group_cap_surfaces.cache_entry` = `{day, epoch, built_at, read}`: the group read the displayed Brief was built with); republished by `_refresh_portfolio_cache_after_trade` (None on its outage / except paths) | 📋 Watchlist (SOURCE_HOME), 📈 Analysis, 🏠 Research a Stock and 🔍 Market Scanner (through the buy-call relay since batch 1b C3c, F-389), redeploy on Home and 📡 Signals, Home's ⚠️ Notices group line and the 🕸 Correlation Clusters tab, all via `group_cap_surfaces.read_from_cache` | The correlated-group cap read (G-39 / G-39g, F-356); None, absent, another ET day or another `_coord_epoch` reads as an unread check, which holds the buy (TIER_GATE) |
| `_corr_add_blocks_cache` | 🏠 Home (the `_cluster_add_blocks` / `_pair_add_blocks` maps the Brief used; `{day, epoch, cluster, pair}`); None after a trade | 🔗 Risk Analysis correlated pairs, 📡 Signals PAIR_RISK card (`cluster_watch.add_blocks_from_cache` / `pair_line`) | Each pair line states today's G-25 / G-26 add pause per name, never the rule (ClusterWeightUncapped C4c, 2026-12-21; detail in docs/coordination-caches.md) |
| `_wl_lane_inputs_cache` | 🏠 Home (`_home_lane_inputs`: `{key, day, epoch, built_at, record, scan_state, cards}`); None when the build failed or an input couldn't be read | The budget republish after a logged trade or a "Not buying today" release (`_lane_inputs_from_cache`; `watchlist_lane.strip_unlocked_rooms` on a moved epoch) | 🏠 Home's 📋 Watchlist lane (F-388, BuyWindowSplit Part 2 C3b-4, 2026-12-26): the cards the lane decides and budgets from; TIER_GATE; detail in docs/coordination-caches.md |
| `_grow_composites` | Portfolio page (top-5 scanner pre-fetch + mover bundles) | `_grow_today` composite gate; Diversification Advisor ADD candidates (`annotate_add_candidates`) | Validates new picks AND movers against composite score, not just momentum; also cross-validates rebalance ADD candidates so the sector-tilt suggestion and the quality engine give one read |
| `_grow_composites_coverage` | Portfolio page | Grow Today UI | "Composite scores unavailable" banner when pre-fetch failed |
| `_movers_candidates` | Portfolio page (`_cached_scan_movers` → composite-gate) | `_grow_today` via `movers=` arg | Discovery breakouts fed into the unified New Positions list |
| `_daily_brief_offline` | Portfolio page (on `build_daily_briefing` exception) | Watchlist | Surfaces explicit offline state instead of silently disabling gates |
| `_reduce_calls` | After `build_daily_briefing` (`decision_bucket.reduce_call_items`) | Stock Analysis Trade Plan · **🧾 Summary veto strip + Active Vetoes card + Top-Positions badge (F-204a)** | Held names under a Reduce/Exit call → suppress add-on sizing + "not a place to add" banner, so Analysis can't say "add" while the Brief says "reduce" |
| `_acct_gate_cache` | Portfolio page (concentration-gate wiring, ~app.py:2710) | Grow Today 15%/35% suppression, entry nudge, watchlist/quick-research/comparison entry-fit | One number all gate consumers read for the concentration basis + denom. **Now `basis="equity"`, `denom=invested equity`** (2026-07-09 — reqs G-19); the net-capital path is retired |
| `_leverage_cache` | Portfolio page (same wiring point) | 🔗 Risk Analysis leverage read · 💰 Account ⚖️ note · **🧾 Summary Book Safety strip (F-204a)** | Margin/leverage AWARENESS (`{levered, margin_debit, net_capital, equity, ratio, stale, cash_seen}`) — read-only, **never gates** (F-09d). **`cash_seen` added 2026-08-28** and is load-bearing for any consumer that COLOURS or GRADES this cache: without it the publisher's default is byte-identical for "measured, no debt", "no `account_cash` row", and "the DB read threw" (bare `except`), so a green/safe verdict would render on zero evidence. `stale` does NOT cover the gap — a missing row never reaches the staleness branch. Consumers that merely STATE the figure are unaffected. Memory `project_leverage_cache_false_green`. **Since 2026-12-28 (LeverageReadoutStaleCashMix, `7f7ab221`):** producers are 🏠 Home (after `_f255_nc`, from the budget post-pass inputs: the same `reconciled_basis`, strict trades and ET clock, so it equals Home's 📐 figure in the same run) and the post-trade republisher (published and stamped on success, outage and except). Value: `account_leverage.leverage_cache(account_leverage.read(reconciled_basis, synced_cash))`: MEASURED → the legacy dict; CALLED (net capital at or below zero) → {"called": True, "why"}; UNMEASURED → None (never Market Value + raw cash). Consumers: the 🏠 Home caption (measured only); 🧾 Summary `book_safety` (called → red "Net capital at or below zero"; the broker-drift red is evaluated before the None / stale returns); 🔗 Risk Analysis (called → `st.error`). 💰 Account no longer reads this cache: it runs `account_leverage.read` itself on the same basis. The "never gates" wording above is history: the figure is now the leverage limit's (G-38). |
| `_day_shock_cache` | Home page (after `_price_strip`) | Home Day Shock banner · **🧾 Summary Top-Positions ⚡ marker (F-204a, 2026-08-29 — it had been published and read by NOTHING but Home since it was added)** | Held tickers moving ≥`DAY_SHOCK_PCT` same-day, `{ticker: {price, prev_close, chg_pct}}` — AWARENESS, **never gates** |
| `_journal_match_cache` | 🏠 Home (TJDate U8c, filled right after the broker-drift notice publishes `_broker_drift_cache`; only when SnapTrade is linked) | 🏠 Home's ⚠️ Alerts "Journal vs Robinhood" line only (`journal_match_view.home_line`, read via `get_or_offline`) | The C5 matcher's findings (`journal_broker_match.match_journal_to_broker`). `None` = couldn't check (journal or fills unreadable, or the matcher failed; never memoized), `[]` = checked and clean (no line; Home never prints an all-clear), a list = findings. Memoized by `_journal_match_memo` on `journal_match_view.memo_key` (ET date, journal signature, both sync stamps, `_journal_match_nonce`, bumped by Pending Imports' "Already logged"). Awareness only: never a gate, never in Act Today, the Brief, `_alert_list_cache` or `_home_synth_cache`. Home-only, so it sits in `_SELF_CONSUMED_BY_PRODUCER`, not `coord_freshness.PORTFOLIO_DEPENDENT_KEYS`. |
| `_home_dock_digest` | 🏠 Home (home dock C1b, 2026-11-19): set to `None` at the top of Home's branch, published by `_publish_home_dock_digest` before the outage `st.stop()`, before the no-holdings `st.stop()` and as the last statement of the branch (from the single `_act_view`), stamped with `_stamp_coord` | The dock's ⚠️ Notices tab on every page other than Home: one line via `home_dock_digest.digest_line` (time, Act Today count, Needs-a-look) + an Open 🏠 Home button | Three-state: absent / `None` = Home's latest build didn't finish or hasn't run this session (never an all-clear); a dict = the last finished build. Freshness from `coord_freshness.classify` (registered TIER_DECISION, surface "dock"): since A6 C3 (2026-12-23) the line states the decision from `_verified_act_today_read` (`home_dock_digest.dock_inputs`): after a trade, the Act Today calls that still stand (`PartialRead.n_kept`) and no decision on the rest; an earlier-day, unmatched or offline book reads "No decision" with its reason; no caveat beside a count. An offline Act Today never reads 0. Display only, never a gate. |
| `_concentration_recs_cache` | 🏠 Home (sell-check 3C C2b, 2026-12-03): `concentration_recs` cards built from weights alone; `None` = couldn't be built, `[]` = checked, no size-limit card | 🏠 Brief (in place of the risk-advisor list while that is `None`) · 🔗 Risk Analysis 📋 Action Plan fallback · 📡 Signals sector band (3C C3) | The sector / single-name size limits keep running while portfolio risk is unmeasured (F-333); DECISION tier in `coord_freshness` |

### 4.0.3 Coordination gates currently enforced

| From → to | Gate | Behaviour when fired |
|---|---|---|
| Risk Advisor TRIM → Grow Today add-to-winner | Suppress add on trim-targeted ticker | Amber banner: "Add-to-Winner Suppressed — Risk Advisor Conflict" |
| Risk Advisor TRIM → Rebalancer ADD | Suppress add on trim-targeted ticker | Amber banner: "Rebalance ADD Suppressed — Risk Advisor Conflict" |
| News Intelligence alert → Rebalancer ADD | Attach news_warning; critical drops urgency | Banner inside the add card; critical labelled "Defer Add" |
| Brief Reduce/Exit call → Overview Opportunity Signals | Drop the name from the "add on a pullback" lane (reads the published `_reduce_calls`, built by `reduce_call_items` — same `_is_reduce`/`_ticker` canon as the Act-bucket reconciler) | Amber "⚠️ NOT SHOWN AS ADDS" note lists the names; full headline stays under "All News for Your Holdings" |
| Brief Reduce/Exit call → Analysis Trade Plan (held name) | Suppress the add-on Position Sizing block (`reduce_call_items` → `_reduce_calls`; sibling to the stop-breach suppression) | Amber "⚠️ Under a Reduce/Exit call — not a place to add" banner; composite Buy score kept (rates the stock; the exit protects the position) |
| Brief Reduce/Exit call → My Edge Orphan Conviction | Exclude the ticker from the "size up" sizing-opportunity list (`decision_bucket.suppress_orphans_under_reduce_call`, reads `_reduce_calls`); filtered before publishing `_mirror_orphans` (until 2026-12-20 Analysis's 🪞 Investor Mirror banner read that cache; Option B C2 removed the banner, F-354, and no page reads it now: MirrorPublishNoReader) | Amber "⛔ excluded" note on the My Edge Conviction Alignment card naming the active reduce call (2026-07-30 — the BKNG incident: buying on this cue pushed weight over the earnings-overweight-trim threshold the same week) |
| Brief Act/Review (any card) → Grow Today add-to-winner (`add_positions`) | Exclude the ticker from an add-on-existing-position pick (`decision_bucket.all_flagged_tickers(act_today, review_list)`, broader than `_reduce_calls` by design — a WATCH card also blocks, per the 2026-07-29 audit H6 precedent) | No card surfaced for that ticker; previously only `act_today` was checked, so a review-origin trim (earnings-overweight, weak-large) never suppressed this pick |
| Brief Act/Review (any card) → Buy Candidates add-to-winner (`add_winner`) | **[Retired 2026-10-15, F-305 — `_buy_candidates` no longer exists; kept as history.]** Same `all_flagged_tickers` exclusion, independently applied — `_buy_candidates()` has its own separate add-to-winner block from `_grow_today`'s, with its own previously act_today-only `_act_blocked` set | No card surfaced for that ticker (2026-07-30 fix, found while closing the Orphan Conviction gap above — same root cause, a third instance) |
| Rebalancer drift-trim → Grow Today add-to-winner | Suppress add on drift-overweight ticker | Concentration-blocked banner |
| Single-name ceiling (15%) → Grow Today add-to-winner | Suppress add | Concentration-blocked banner |
| Deterioration WATCH → Grow Today add-to-winner | Suppress add on a held name under an active early-deterioration WATCH (entry-price-agnostic; chosen over a profit/P&L gate) | "🟡 Add Suppressed — Early Deterioration Watch" banner; ticker also joins the More-Buy-Candidates dedup so it can't reappear as "ADD — Winning Position" (changed 2026-07-21 from annotate-only — the FSLR case) |
| Sector ceiling (35%) → Watchlist ENTER_NOW | Downgrade to NEAR_ENTRY | "Portfolio Fit Blocks Entry" card |
| Imminent macro event → Grow Today new picks | Suppress picks in affected sector | "Picks Suppressed — Imminent HIGH-Impact Macro Event" banner |
| Held position composite Buy → Tax Advisor HARVEST | Suppress; action becomes `HOLD_FOR_SIGNAL` | "Harvest Suppressed — Investment View Holds" banner |
| Grow Today sectors → Watchlist ENTER_NOW | Soft warn on same-sector overlap | Caution text in ENTER_NOW card |
| Act Today sale on T → risk-off de-risk card on T (🏠 Home view) | `act_name_collapse.collapse` in `act_today_view` (R4 C3, 2026-12-06): cover = `act_sell_cover.sell_cover_summary` of the view's `active` minus risk-off cards; a risk-off card whose `cover_state` is covered is removed from the view and the same-name item with the largest own cover carries `risk_off_rider` (and `risk_off_news_note` when the removed card carried a `decision_bucket.NEWS_FOLD_NOTE_KEY` news fold). partial / unknown keep both. `daily_brief["act_today"]` is never changed | One card per sale on Home, Summary, the dock and the AI snapshot; the email and history keep the risk-off item |

### 4.0.4 Multi-source market-data layer (failover + price cross-check)

The app was historically 100% dependent on yfinance (unofficial, no SLA) for all market data. The `providers/` package + `data.py` orchestrator remove that single point of failure. `data.py` keeps the same public functions (`fetch_ticker_bundle`, `fetch_live_prices`, `fetch_price_history`, `fetch_market_indices`, `fetch_risk_free_rate`) so **nothing above `data.py` changed**; it routes through the orchestrator when `DATA_MULTISOURCE_ENABLED` is True, else calls yfinance directly (byte-for-byte the pre-provider path — instant rollback).

**Providers & capabilities** (a provider serves only what it advertises; the orchestrator builds a per-data-type chain from whichever configured providers — key present — advertise the matching capability):

| Provider | `name` | Capabilities | Role |
|---|---|---|---|
| Finnhub | `finnhub` | live_price | **Live-price primary** (real-time US quotes); cross-check source |
| yfinance | `yahoo_finance` | live_price, history, bundle, indices, risk_free | History/bundle/indices primary; live-price failover |
| FMP | `fmp` | live_price, history, bundle (code); used for the earnings calendar + profile refill only | Not in `DATA_PROVIDER_ORDER` / `DATA_LIVE_PRICE_ORDER` since 2026-10-27; reached via `DATA_EARNINGS_CALENDAR_ORDER` and `DATA_INFO_BACKFILL_ORDER` |

**Failover chains** (tried in order, first configured + capable + non-empty wins):
- **Live price** → `DATA_LIVE_PRICE_ORDER` = Finnhub → yfinance (FMP removed 2026-10-27: the F-314 probe showed its free plan serves only sample symbols such as AAPL, with 402s for CRWD / VOO). *Gap-fill*: the primary fills most tickers; later providers fill only those still missing. Finnhub is primary because its free tier serves real-time quotes (yfinance is ~15-min delayed); a Finnhub outage silently degrades to yfinance, never worse.
- **History / bundle / indices / risk-free** → `DATA_PROVIDER_ORDER` = yfinance → Finnhub. yfinance stays primary (free, unquota'd, broad coverage). FMP was the safety net when a yfinance call hard-fails until 2026-10-27; on the free plan it now serves the market-wide earnings calendar (`DATA_EARNINGS_CALENDAR_ORDER`) and a one-call `profile` refill when yfinance's `.info` is sparse (`DATA_INFO_BACKFILL_ORDER`). When yfinance fails, the last-known-good bundle and fundamentals caches apply. The broad scanner/movers scans deliberately stay on yfinance (Finnhub's per-symbol quote would blow its 60/min limit on ~200 names). A narrower capability, `historical_close()` (arbitrary historical-date close lookup, used by the Research Scorecard's anchor-price fetch), uses the same chain, so since 2026-10-27 it is yfinance only.

**Price cross-check** (`orchestrator.crosscheck_batch` / `crosscheck_price`, surfaced on the Portfolio page, cached 5 min):
- Validates the live-price primary against an INDEPENDENT source. **`prev_close` is checked strictly** (`DATA_XCHECK_PREVCLOSE_TOL_PCT` 0.5%) — a settled value that must match across sources, so a breach is a real integrity fault (missed split, wrong-symbol mapping, poisoned feed). **Live price is checked loosely** (`DATA_XCHECK_LIVE_TOL_PCT` 3.0%) because a delayed validator legitimately differs from a real-time primary intraday. A breach renders a fail-loud red banner ("Price unverified — sources disagree").
- **Widening history (F-126, Information Asymmetry Detector Phase 1, shipped 2026-07-24):** the cross-check result is additionally persisted to `price_xcheck_history` (§6.27), one row per (ticker, ET trading day), written from the interactive Home page path only (day-deduped via `st.session_state`, never from cron — see §6.27 for why). When a held ticker is currently failing cross-check, its banner bullet is annotated per failing leg with "widened from X% to Y% since `<date>`" when the most recent prior row (21-day lookback) shows a smaller gap. `data.divergence_widened()` is the pure diff+threshold helper. Display-only — never changes whether the banner fires.
- **Stale-window guard (fixed 2026-08-31):** `YFinanceProvider.live_prices()`'s `prev_close` comes from a 2-day daily-bar batch fetch; right around/after the open, Yahoo's backend can lag publishing the new session's bar, leaving that window one session behind Finnhub's already-rolled-forward `prev_close`. Reported literally, that reads as a real day-over-day price move for the affected tickers and strictly breaches the 0.5% tolerance — 8 unrelated names (APP/CRM/DELL/MSFT/NVDA/SHOP/UBER/WDAY) fired this exact false "sources disagree" alarm simultaneously that morning, confirmed by live-refetching and matching the reported gaps to the tickers' actual Thu-vs-Fri closes. `live_prices()` now nulls `prev_close` (not `price`) whenever today is a trading day (`_is_trading_day`, duplicated from `data.is_trading_day` — importing it would cycle, since `data.py` imports this module) and the batch's last bar isn't from today; the strict leg then has no comparable data and skips for that ticker until Yahoo's window catches up (self-resolves same day, confirmed). On a non-trading day the guard does not fire — the last bar legitimately IS the correct prior session, matching the correct 0.0%-gap read already logged the day before. **Known residual (non-blocking, Opus-reviewed):** the loose live-price leg still reads the same stale bar as `price` during that window, so a volatile open could still breach `DATA_XCHECK_LIVE_TOL_PCT` on its own — pre-existing, not introduced by this fix, and not what fired here (that morning's live-price legs agreed; only the strict prev-close leg breached).
- **Consumers now defer to the cross-check verdict too (fixed 2026-08-31, same day, different provider):** the yfinance fix above didn't fully close the incident — the banner kept firing because Finnhub (the PRIMARY, not the validator) was independently returning a `prev_close`/`change_pct` stale by one session for several tickers, well past the Monday open (confirmed by back-solving the reported gaps against freshly-refetched, already-correct Yahoo data). This doesn't just drive the cross-check banner: Home's Day Shock card and the live price strip's per-ticker %-change badge both read the SAME `_cached_live_prices()`/Finnhub call, so they were reporting Friday's already-happened move as today's ("MRVL -10.27%", "WDAY +5.78%" — both spans were really Thu→Fri). There's no local bar-date to sanity-check on Finnhub's side the way there is for yfinance, so the fix instead reuses the cross-check's own `prev_ok` verdict as the trust signal: the compute (`_xc`, already 5-min cached) is hoisted earlier in Home's render and published as `st.session_state["_xc_bad_prev_tickers"]`; Day Shock excludes a flagged ticker (with a caption naming why), the price strip shows "⚠ unverified" instead of a number, and the Today's P&L (held) Tier-A tile excludes the ticker from its sum with its own caption — **but that caption is explicitly gated on `_dpnl is None`** (Tier A actually being the tile shown), because Tier B (the snapshot-baseline day-P&L) never reads `prev_close` at all and already counts the flagged ticker correctly — an ungated caption would have contradicted a correct Tier-B number (caught by Opus review as a blocking finding, fixed same round). Two Opus review rounds on this leg: SHIP (Day Shock/price-strip) and FIX-FIRST → fixed → SHIP (Today's P&L). **Extended same day to 🧾 Summary** (commit `b2e4cd8`, Opus-reviewed SHIP, 0 blocking): Summary has its own separate read sites for the same data — Today's Movers (`summary_view.top_movers`), its own Tier-A P&L fallback + caption (same `_dpnl is None` gate), the shared `_render_holdings_table`'s Day Δ% column, the Top Positions day-% column, and the day-direction footer (`summary_view.day_direction_counts`) — all now filter a flagged ticker out of the `live_prices` dict passed to these UNMODIFIED pure functions before calling them, so the functions' own existing "absent ticker = missing/no-quote" contract does the exclusion; no `stock_analyzer/summary_view.py` logic was changed. See memory `project_yfinance_prevclose_staleness` for the full incident chain (now closed).
- **Index move: one session only (IndexReadMissingSession, 2026-12-23, `020b750b`, F-376):** `YFinanceProvider.market_indices()` keeps its `period="2d"` batch and reads each index's move through `index_move.one_session_move(index, closes, expected, today=)`, which is `ok` only when the earlier bar is `data.previous_trading_day(later bar)` and the later bar is a trading day (looked up at call time). A pair with a session missing between them, or a single bar, gives no row (never a 0.0% move, never a multi-day move labelled as today's); when no index row is left and at least one was skipped for a gap, the provider raises `index_move.IndexMoveGap` (a `ProviderUnavailable` subclass, raised after its own `try` so it isn't recorded as an error) whose `str(e)` is the cause text ("Yahoo has no S&P 500 close for Tue Dec 22"). `orchestrator._failover_single` re-raises it with its type, and every caller already catches `Exception`, so control flow is unchanged and the read fails closed. Each row now also carries `prev_bar_session` (additive). The S&P 500 trend read (`market_trend_fetch.fetch_read`, which never raises and returns `{result, cause}`; `TrendUnread` carries the cause) stays unread when the as-of session's close is missing; the cause reaches `trend_hold.state_from(cause=)` as display-only `cause_text`, never into a reason, clears-when or the signature. Known limits: IndexGapPartialCause (one gapped index loses its row with no cause), IndexBarLag (a lagging newest bar), IndexDayChangeSiblings (four other last-two-bar readers).
- **A name's day move: one session only (IndexDayChangeSiblings, 2026-12-23, `182297eb`, F-378):** `index_move.ticker_day_move(ticker, closes)` reads a US name's move through `one_session_move` when `nyse_calendar_applies(ticker)` (the `protective_coverage._US_SYMBOL` fullmatch); a non-US symbol keeps the two-bar read. `scanner` buckets a gapped name (never a candidate; record keys `gapped` / `gap_missing`), and `scan_coverage.movers_gap_outage` raises `scanner.MoversSessionGap` (a RuntimeError, so `_movers_checked` reads False) when a gap leaves no one-session move or gaps more than `SCAN_UNREAD_OUTAGE_FRAC` of the checked names. `headless_alert_engine.pullback_read` returns fired / clear / unread with a cause and checks the bar against `protective_coverage.expected_session(today, lane="eod")`. `quick_research` names the missing day and counts true sessions (`index_move.session_span`). `scanner._last_bar_date` reads `index_bar.bar_session`.
- **Buy hold on a dispute and the C0 basis (XcheckBuyHold, 2026-12-25, F-385; `docs/plans/xcheck-buy-hold.md`):** (1) `YFinanceProvider.live_prices()` downloads with `auto_adjust=False`: `Close` is split-adjusted and dividend-unadjusted, the same basis as Finnhub's `pc` and the broker, so an ex-date no longer reads as a prior-close gap; the day change on an ex-date session is now the raw move. (2) Each Yahoo record carries `bar_date` and `bar_stale` (the last bar is older than the session it should be: today on a trading day, else the last trading day); `orchestrator._compare(other_bar_stale=True)` skips the live leg, so an open-lag name gets no row (unchecked), and the prior close is blanked unless its bar is the session right before the last bar (a dropped Yahoo row). `crosscheck_price` now calls `_compare`. (3) The pages that size a not-held entry read the check per ticker through app.py `_price_xcheck_one` (5-min cache per ticker; stamps `measured_at`, so a cached row is judged by the market phase when it was measured; never writes `price_xcheck_history`, which 🏠 Home's batch alone writes). `price_dispute_hold.ticker_input` turns a row into disputed / agree / unchecked from `prev_ok` / `live_ok` only; `check_price_dispute` holds a disputed name. **`price_xcheck_history` regime change at `7facc038`:** from then no ex-date prior-close gaps and no stale-bar live gaps are written, and a held name whose Yahoo bar is still a session behind at Home's first render gets no row that day (Home's first pre-open render logs fewer rows). Split any read of the table at that commit. **Call volume:** 📈 Analysis now makes one Finnhub call and one single-ticker Yahoo download per analysed name (was one batch), and the 📋 Watchlist page one per not-held, non-lane name that reached Enter Now / Held Today. Finnhub's 60/min is ample in normal use; a 429 trips `_failing_now`, which pauses the check (names read "Not checked" and size) and also demotes Finnhub on the live-price chain for the cooldown.

**Secrets:** `FINNHUB_API_KEY`, `FMP_API_KEY` (Streamlit Cloud secrets). `_util.get_secret` reads top-level first, then tolerates a key mis-nested under a `[section]` (a common TOML mistake), then falls back to an env var (offline `selftest`). A missing key → provider reports unconfigured and is skipped (no error).

**Source transparency:** every live-price record carries a `source` tag; the price-strip caption shows the actual source(s) ("Finnhub (real-time)" / "Yahoo Finance (15-min delayed)" / "FMP"), and the Data Health sidebar tracks per-provider call/error/rate-limit counts via `api_health`.

---

## 4. Data Flow

### 4.1 Portfolio Load (on My Portfolio page)

```
Supabase holdings table
        │
        ▼
db.load_holdings() → st.session_state.holdings_df
        │
        ▼
[for each held ticker]
data.fetch_ticker_bundle(ticker)   ← Yahoo Finance (single session per ticker)
        │
        ├── history (OHLCV)  →  technicals.compute_indicators()
        │                              │
        │                              ▼
        │                    technicals.technical_score() → t_score, t_signals
        │                    technicals.technical_coverage() → t_available, t_bars
        │                      (F-304: False below TECHNICAL_MIN_BARS closes or with
        │                       RSI/MACD/Bollinger/MA Trend missing; the composite
        │                       stays numeric, pillar_availability.verdict_basis()
        │                       decides equity / etf / withheld)
        │
        ├── info (company)  →  data.fetch_financials_from_info()
        │                              │
        │                              ▼
        │                    fundamentals.fundamental_score() → f_score, f_signals
        │
        ├── news             →  sentiment.analyze_news() → avg_sent, headlines
        │                              │
        │                              ▼
        │                    sentiment.sentiment_score_0_100() → s_score
        │
        └── earnings, revisions → stored in result dict
                │
                ▼
        scoring.combined_score(t_score, bq_score, val_score, s_score) → total (0–100)
        scoring.recommendation(total) → {label, color, icon, rationale}
                │
                ▼
        held_data[ticker] = {df, t_score, bq_score, val_score, s_score, total, rec,
                             financials, headlines, risk_metrics, targets,
                             entry_lo/hi, stop, earnings, revisions,
                             name, sector}
                │
                ▼
        portfolio.build_portfolio_df(holdings, held_data) → port_df
        st.session_state["_port_df_enriched"] = port_df
```

### 4.2 Pre-Market Intel (Today's Brief tab, 4:00–9:29 AM ET only)

```
premarket.is_premarket()   ← True on weekdays 4:00–9:29 AM ET
        │
        ▼  (if True)
_get_premarket_brief(held_tickers, watchlist)  [cached 5 min]
        │
        ├── fetch_futures()         ← ES=F, NQ=F, YM=F, RTY=F via yfinance fast_info
        │                              % change vs previous_close → tone (bull/bear/flat)
        │
        ├── fetch_global_markets()  ← ^N225, ^HSI, ^GDAXI, ^FTSE, ^FCHI
        │                              5-day history → 1-day overnight % change
        │
        └── fetch_premarket_movers() ← held + watchlist tickers, fast_info last_price
                                       vs previous_close; |chg| >= 0.5% threshold

+ inject today's HIGH/MEDIUM macro events from already-computed _macro_events

→ rendered as: tone banner, futures tiles, global markets, catalysts, movers
```

Tone logic: ES=F ≥ +0.4% → bull; ≤ -0.4% → bear; otherwise flat.
During pre-market the tone banner overrides the regular (market-closed) tone with a forward-looking read.

### 4.3 Daily Briefing (Today's Brief tab)

```
port_df  +  scanner_results  +  news_items  +  held_data
        │
        ▼
daily_briefing.build_daily_briefing(
    port_df, alert_list, risk_recs, news_items,
    held_data, scanner_results, portfolio_value, market_context,
    movers=_movers_candidates           ← discovery breakouts (composite-gated)
)
        │
        ├── Act Today     ← stop_breach / sell_signal / critical_news / macro / risk
        │       each item: {kind, directive, why, trigger, [risk_flags]}
        │       _consolidate_act_today(): one non-risk card per ticker (a mechanical
        │         exit wins); risk items merge only with risk items on their ticker
        │         and stand as their OWN card beside it (brief-consolidation C1,
        │         2026-11-28; the sector card's ticker is an attribution);
        │         back-compat `reason` synthesised
        │       2026-11-29 (sell-cards Batch 3): one sell card per name in the order
        │         stop_breach > deterioration_exit > sell_signal > deterioration_trim
        │         (`sell_card_owner.owner_kind`; a Sell on an EXIT-tier name rides on
        │         the EXIT card as `sell_also` + a Why rider); the Review lane's full
        │         exits = `risk_off_pool.full_exit_names(act_today, deterioration)`
        │       2026-12-13 (B1, F-337): a watch-the-close stop (`conditional_exit`)
        │         ranks last: stop (definite) > EXIT > Sell > TRIM > stop (watch the
        │         close); `conditional_exit.fold` drops it into a same-name definite
        │         sell card (`stop_watch` + one Trigger line), here and in the email
        │         engine, before every reader of the Act list; it covers no trim
        │         (`act_sell_cover.item_covers`, `held_trim_owner`,
        │         `risk_off_pool.full_exit_names` skip it)
        ├── Buy Candidates ← scanner picks, each cross-referenced via _cross_reference()
        │       (de-duped in app.py against everything already shown in Grow Today)
        ├── Grow Today    ← market-tone-aware new picks + add-to-winners
        │       ├── curated_rows: momentum-gated, truncated to max_picks*4, ranked
        │       │     ├── Bull day: score ≥ 65, up to 3 picks
        │       │     └── Flat day: score ≥ 78, max 1 pick, confirmed before unverified
        │       └── mover_rows:   composite-gated (≥65), ranked by composite,
        │             OWN MOVER_MAX_PICKS allowance, NOT momentum-gated, NO
        │             1-per-sector rule, EXEMPT from flat-day suppression;
        │             bear day → early return (movers never processed)
        └── Review Before Close ← approaching stops, earnings, weak large positions
                each item: {headline, action{type}, why, trigger}
                action.type ∈ WATCH / TIGHTEN_ONLY / TRIM_AND_TIGHTEN /
                              TRIM_TO_TARGET / PROTECTIVE_TRIM

market_context = {
    tone: "bull" | "bear" | "flat",   (S&P ≥+0.5% bull, ≤-0.5% bear)
    sp500_pct: float,
    nasdaq_pct: float,
    leading_sectors: [{sector, return_1w}, ...]
}
```

### 4.4 Signal Cross-Reference (Buy Candidates confidence verdict)

```
For each scanner pick:

Layer 1: Technical  ← scanner score, RSI, trend (always available)
Layer 2: Composite  ← port_df Signal column. Held positions ONLY.
                     If composite Signal is empty/missing, verdict is "unverified"
                     (not "confirmed") — data integrity gate added Phase 1 H5.
Layer 3: News       ← VADER sentiment on recent headlines
Layer 4: Earnings   ← days until earnings date. Looked up from a UNION of held_data
                     + pre-fetched composites (`earnings_lookup`), so non-held new
                     picks are also screened. Phase 1 C1 fix — previously this
                     check was skipped silently for any ticker not in held_data.
Layer 5: Revisions  ← analyst upgrades minus downgrades 90d (held positions only)

→ verdict: confirmed | mixed | conflicted | caution | unverified
   (non-held positions are always "unverified" — composite signal not computed)
```

**Verdict UI:** "🔍 Verify — Run Stock Analysis First" badge renders in **amber** (`#f59e0b`) — not blue — so a tired user reads it as "action required" rather than "informational." Same colour applies to the Grow Today conviction tier when composite data is unavailable.

### 4.5 Quick Research Flow

**Since 2026-12-20 (Option B, F-354) the box states the app's decision; the RSI entry-timing labels and their 7 `QUICK_RESEARCH_*` constants are retired (F-29).**

```
User enters ticker → _qr_ticker (+ _qr_resolved from ticker_resolver)
        │
        ▼  (every Home render; load_all is cached)
load_all(ticker)
        │
        ├── buy_decision.ticker_inputs(...)          sector context + news
        ├── buy_decision.decide(...)                 the SAME stack 📈 Analysis runs:
        │                                            entry check → holdings unknown / unpriced
        │                                            → held add → sold today → fit holds
        ├── buy_decision.research_view(...)          ONE banner: Buy today / Not an entry today /
        │                                            Not a buy / Not a buy today (budget) /
        │                                            Add today · Add paused · No add today ·
        │                                            Not an add today (held) / No decision
        └── quick_research.research_ticker(...)      facts only, no advice verbs:
              ├── Signal: label + score (or "Verdict withheld")
              ├── Price: RSI · last-session move (session_dates.session_word) · 5-session · 1-month · trend
              ├── Key Context: earnings, analyst revisions / target, short interest
              └── Your position (_position_facts) + "Same sector: 🏠 Act Today sells …" fact
```

`portfolio_ctx` includes `sector_of_ticker`, `sector_weight_pct`, `portfolio_beta`, `ticker_beta`, `act_today_flags`, `sector_act_today`, and the user's holding data — populated at the Daily Briefing call site from the portfolio page state. The banner's inputs: today's verified Act Today sells (`_verified_act_today_sells()`), the Reduce/Exit calls via `util.get_or_offline`, and Home's `_new_position_budget_cache` (`buy_decision._budget_gate`). No new coordination cache.

---

## 5. Scoring Model

### 5.1 Composite Score Formula

```
composite_score = (technical_score      × 0.25)
                + (business_quality_score × 0.35)
                + (valuation_score       × 0.30)
                + (sentiment_score       × 0.10)
```

All component scores are on a 0–100 scale.

Analyst consensus (avg_pt + rating label aggregated from the `analyst_coverage` table) feeds the Valuation pillar score. Individual Ideas Inbox records remain display/awareness context only; only aggregated consensus metrics enter scoring.

### 5.2 Recommendation Tiers

| Score | Signal | Action |
|-------|--------|--------|
| ≥ 75 | ⬆⬆ Strong Buy | All four dimensions aligned bullish |
| 65–74 | ⬆ Buy | Most signals positive; favourable entry |
| 44–64 | ➡ Hold | Mixed signals; maintain position, no new entry |
| 30–43 | ⬇ Sell | Weakening; consider reducing |
| < 30 | ⬇⬇ Strong Sell | Multiple bearish signals; elevated downside risk |

### 5.3 Business Quality Score — Sector-Relative Benchmarks

Business Quality covers revenue growth, earnings growth, profit margins, and debt/equity. Revenue growth, profit margin, and P/E norms are sector-relative so high-growth companies are not structurally penalised vs value sectors. P/E and FCF Yield have moved to the Valuation pillar (`valuation.py`).

| Sector | P/E Cheap | P/E Fair Hi | P/E Expensive | Rev Strong | Rev Healthy | Margin Excel | Margin Good |
|--------|-----------|-------------|---------------|------------|-------------|--------------|-------------|
| Technology | <20 | <45 | ≥65 | >15% | >8% | >20% | >12% |
| Healthcare | <15 | <30 | ≥50 | >12% | >6% | >20% | >10% |
| Financial Services | <10 | <18 | ≥28 | >10% | >5% | >25% | >15% |
| Consumer Cyclical | <14 | <25 | ≥40 | >12% | >6% | >12% | >6% |
| Consumer Defensive | <15 | <24 | ≥35 | >8% | >4% | >10% | >5% |
| Industrials | <13 | <22 | ≥35 | >10% | >5% | >15% | >8% |
| Basic Materials | <10 | <20 | ≥30 | >8% | >4% | >15% | >8% |
| Energy | <10 | <18 | ≥28 | >10% | >5% | >12% | >6% |
| Utilities | <14 | <20 | ≥28 | >5% | >2% | >15% | >8% |
| Communication Services | <15 | <28 | ≥45 | >10% | >5% | >20% | >10% |
| Real Estate | <25 | <45 | ≥70 | >8% | >4% | >30% | >15% |
| Default | <15 | <28 | ≥45 | >15% | >8% | >18% | >10% |

Earnings growth and debt/equity retain universal thresholds. The sector P/E norms table is also consumed by the Valuation pillar for its Forward P/E metric.

### 5.3a Valuation Score Components (0–100)

| Component | Max Pts | Notes |
|-----------|---------|-------|
| Forward P/E (sector-relative) | 25 | Uses same `_SECTOR_NORMS` as BQ pillar |
| FCF Yield | 20 | ≥5%=20pts; ≥3%=15; ≥1%=8; ≥0%=3; <0%=0 |
| PT Upside to consensus avg target | 25 | ≥30%=25; ≥15%=20; ≥5%=12; ≥0%=6; ≥−5%=2; <−5%=0 |
| Analyst consensus rating | 15 | Strong Buy=15; Buy=12; Hold=8; Mixed=5; Sell=0 (compressed 2026-09-13, analyst-weight-audit Phase B — see `docs/plans/analyst-weight-audit.md`; was 30/24/15/9/0) |

### 5.4 Distance to the call's lines ("What would change the call?")

Computed by `research_report.change_lines` (A8 C2-1), the one code path behind both the 📄 research report's change section and the "📈 What would change the call?" expander on 📈 Analysis (app.py, under the verdict banner; a real equity verdict only: a fund or a withheld verdict gets none). The line math is `verdict_distance.buy_boundary` / `held_boundaries` (+ `buy_line` / `held_lines` for the sentences), read from `constants` at call time.
- **Not held:** the Buy line only (score vs `COMPOSITE_BUY`). No "To reach Strong Buy", no pillar levers, no downgrade column.
- **Held:** 🏠 Home's row Score against Grow Today's add line (`COMPOSITE_STRONG_BUY`, stop at least `ADD_WINNER_MIN_GAP_PCT` % below) and Act Today's sell-signal trim line (`COMPOSITE_HOLD`); plus the earnings-window full-exit line (`COMPOSITE_SELL`) only when Act Today's own exit condition holds (`sell_signal_trim.full_exit_window`, read by `research_report.home_inputs` at Home's build clock `memo["built_at_iso"]` from `_last_held_data`). The source line carries Home's build time. A trade since Home's build that touched this name (held or not), or one whose touched names couldn't be read, or, for a name you hold, a Home check that isn't today's or couldn't run, reads as a stated reason, never a distance; so do an unpriced holding, unreadable holdings and an unreadable score.
Constants: COMPOSITE_STRONG_BUY=75, COMPOSITE_BUY=65, COMPOSITE_HOLD=44, COMPOSITE_SELL=30, ADD_WINNER_MIN_GAP_PCT=8.0.
(`verdict_distance.compute`, the old pillar-lever ladder, was deleted in C2-1.)

### 5.4a The 📄 Full report (A8 ResearchReportPack, F-394, 2026-12-27)

Four pure modules, all `_GATE_FILES` members, none reading a clock, the network or the DB: `verdict_distance` (the call's lines: `buy_boundary` / `buy_line`, `held_boundaries` / `held_lines`), `research_report` (the builder: `build_core` for the decision half, `build_evidence` for the evidence sections, `home_inputs` for 🏠 Home's row, `change_lines` shared with 📈 Analysis), `research_report_html` (`render_body` / `render_body_parts` for the popup, `render_document` for the never-masked download; every builder text escaped once, at render) and `report_chart` (`build` draws only values the report states and never raises; `fetch_start` gives the 730-day start; `html` embeds the figure offline). The decision path carries what the report reads: each `research_view` / `_budget_gate` view has `by` (`buy_decision.VIEW_BY`, the rule that made the call) and `analysis_fit_hold.apply_group` returns `group_decision`. app.py `_report_dialog(t, raw, rl)` (`@st.dialog`) takes the 🔍 Research a Stock box's own ticker, bundle and `_relay_buy_view` dict (`book`, `decision`, `now_et`, `price_check`); its only own read beside them is the display-only group line for a not-held name (`group_cap_surfaces.decide_for` over the decision's own `group_read`). Frames for the move table and the chart: `_report_bars_ok` (`st.cache_data`, 1 hour) raises on an empty download, no Close column or no finite close on the as-of session, so a failure is never cached; `_report_bars` (5 minutes) returns None. The journal is the strict read (None = couldn't read). Hide values: `_privacy` unreadable = masked; the popup masks money-flagged lines and builds the chart with `show_trades=False`; the download (`_rp_document`, a deferred `st.download_button` data callable) is built with trades. Page-top banner: `_render_portfolio_stale_banner(key_suffix="rp")` (`coord_freshness.SURFACE_KEYS["rp"]`, `stale_withhold.DECISION_SURFACES`).

### 5.5 Gate Checklist Display

Five pass/fail checks shown in Trade Plan tab (Buy/Strong Buy branch only). Data sources:
- Data Quality: bundle bq_available (FUNDAMENTALS_GATE_MIN_METRICS=1 of 4 BQ keys)
- R/R: rr_val computed from risk_reward(); gate = RR_ENTRY_MIN=2.0
- Concentration: equity Gate Weight % from _port_df_enriched; gate = SINGLE_NAME_CEILING=15.0%
- Sector cap: sector weight from _port_df_enriched; gate = SECTOR_CEILING=35.0%
- Earnings: days from r["earnings"] to today_et(); gate = EARNINGS_IMMINENT_DAYS=7d
Shows "—" (grey) when account or catalyst data not loaded in session. Display-only — does not modify any gate decision.

### 5.6 Technical Score Components (0–100)

| Component | Max Pts | Key Thresholds |
|-----------|---------|----------------|
| RSI (14-period) | 20 | <30 oversold=18; <45=14; <55=10; <70=6; overbought=2 |
| MACD histogram | 20 | Positive & rising=20; positive=14; improving=8; falling=2 |
| Price vs SMA 20/50 | 20 | Price>SMA20>SMA50=20; Price>SMA20=14; Price>SMA50=8 |
| Bollinger Band position | 20 | Below lower=18; lower-mid=14; mid-upper=8; above upper=2 |
| OBV trend | 20 | Rising=20; neutral=10; falling=2 |

### 5.7 Scanner Score Components (0–100)

| Component | Max Pts | Key Thresholds |
|-----------|---------|----------------|
| RSI | 30 | 40–65=30; <40=22; <75=12; else=2 |
| Trend (SMA 20/50) | 35 | Price>SMA20>SMA50=35; Price>SMA20=20; Price>SMA50=10 |
| 1-Month Momentum | 20 | >10%=20; >5%=15; >0%=8; negative=2 |
| 3-Month Momentum | 15 | >15%=15; >5%=10; >0%=5; negative=0 |

---

## 6. Database Schema

**Database:** Supabase (hosted PostgreSQL)  
**RLS:** **Enabled** on all public-schema tables with a single `FOR ALL TO service_role` policy per table. The Streamlit secret `[supabase] key` must be the service-role / secret key (bypasses RLS, server-side only). The anon/publishable key has no matching policy and is therefore denied — defense in depth in case the publishable key ever leaks.

### 6.1 `holdings` table

```sql
CREATE TABLE holdings (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ticker     TEXT    NOT NULL,
    shares     NUMERIC NOT NULL CHECK (shares > 0),
    avg_cost   NUMERIC NOT NULL CHECK (avg_cost > 0),
    updated_at TIMESTAMPTZ DEFAULT now()
);
```

### 6.2 `watchlist` table

```sql
CREATE TABLE watchlist (
    id       BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ticker   TEXT NOT NULL UNIQUE,
    added_at TIMESTAMPTZ DEFAULT now()
);
```

### 6.3 `trades` table

```sql
CREATE TABLE trades (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ticker           TEXT    NOT NULL,
    action           TEXT    NOT NULL,           -- 'BUY' | 'SELL'
    shares           NUMERIC NOT NULL CHECK (shares > 0),
    price            NUMERIC NOT NULL CHECK (price > 0),
    cost_basis       NUMERIC,
    realized_pnl     NUMERIC,
    notes            TEXT,
    trigger_type     TEXT DEFAULT 'MANUAL',
    signal_seen      TEXT,                       -- signal at time of trade (composite, or a SELL's trigger since 2026-12-12)
    followed_signal  TEXT,                       -- 'yes' | 'no' | 'discretionary'
    deviation_reason TEXT,                       -- reason if signal not followed
    lesson           TEXT,                       -- free-text exit notes (post-trade)
    lesson_category  TEXT,                       -- F-195: structured exit-pattern label from fixed taxonomy
    user_thesis      TEXT,                       -- F-1: investor's conviction at entry (reviewed weekly by AI Insights)
    thesis_source    TEXT,                       -- F-5: 'manual' | 'ai_draft' | 'ai_edited' (thesis-draft provenance)
    decision_context JSONB,                      -- Concept E Phase 1: frozen state-of-the-world snapshot at interactive write (schema-versioned)
    premortem_case_against JSONB,                 -- F-187: 3 LLM-generated counterarguments against a BUY, or null if the call failed/was skipped
    premortem_commitment   TEXT,                  -- F-187: investor's required "what would make me wrong" answer (never null on a BUY once recorded)
    premortem_trigger_price     NUMERIC,          -- F-228: raw (pre-split) price extracted from premortem_commitment, or null if not yet extracted / not checkable
    premortem_trigger_direction TEXT,             -- F-228: 'below' | 'above' | 'not_checkable' | null (null = not yet extracted, distinct from 'not_checkable')
    traded_at        TIMESTAMPTZ DEFAULT now(),
    broker_txn_id    TEXT,                         -- F-244: SnapTrade transaction id, Tier-1 dedup key (null for manual/CSV rows)
    fill_time_typed  BOOLEAN                       -- RecTime: true = the owner typed the fill time; false = not typed (blank -> record time or 16:00 anchor, import, broker prefill, SPLIT); null = not recorded (legacy row, or saved before the ALTER)
);

CREATE UNIQUE INDEX IF NOT EXISTS trades_broker_txn_id_unique
    ON trades (broker_txn_id) NULLS DISTINCT;
```

The `signal_seen`, `followed_signal`, `deviation_reason`, `lesson`, `lesson_category` (F-195), `user_thesis` (F-1), `thesis_source` (F-5), `decision_context` (Concept E), `premortem_case_against`/`premortem_commitment` (F-187), `premortem_trigger_price`/`premortem_trigger_direction` (F-228), `broker_txn_id` (F-244), and `fill_time_typed` (RecTime; DDL `docs/sql/trades-fill-time-typed.sql`, owner-applied) columns were added after initial deployment. `db.load_trades()` backfills `None` for these columns in older rows to maintain backward compatibility. `save_trade` additionally retries when the DB error text names one of the optional columns (`thesis_source`, `decision_context`, `premortem_case_against`, `premortem_commitment`, `premortem_trigger_price`, `premortem_trigger_direction`, `lesson_category`, `idempotency_key`, `broker_txn_id`, `situational_category`, `asset_type`, `fill_time_typed`). **Since 2026-12-13 (B3 C1, SaveTradeKeylessRetry)** each retry drops only the optional columns the latest error names (PostgREST names one missing column per error, so several missing columns take several retries, at most one per optional column), and the two dedup keys `broker_txn_id` / `idempotency_key` are dropped only when the error says that exact column is missing (PGRST204 "'c' column" or Postgres 42703 'column "c"'); any other error naming a key fails the save instead of inserting a keyless twin. Before that, the retry dropped every optional column present, keys included. Trade logging still survives a not-yet-applied additive `ALTER TABLE trades ADD COLUMN ...`; applying a new column's DDL before its writer ships is still the rule — **except** a `broker_txn_id` UNIQUE-violation, which is checked BEFORE that retry and treated as an idempotent no-op (the same transaction was already logged; a 2026-08-17 review finding), and which the retry would refuse to strip anyway since B3 C1. Since RecTime C2 every writer of a `trades` row sets `fill_time_typed`: True only when the owner typed a fill time in the Trade Journal (`record["fill_time_typed"] = _tj_ft is not None` at staging); False for a blank-time hand log, the broker prefill (Pending Imports "Log This Trade" and the 🧾 Journal vs Robinhood "Log This Trade →", both via `_tj_broker_prefill`; the prefill has no fill-time input), the CSV import, the RH text import (`_ss_rec`) and the SPLIT row. `traded_at` is not editable, so no edit path writes either column; `tests/test_fill_time_typed_writers.py` pins the writer set. The owner SQL repairs so far (`docs/sql/journal-fix-*.sql`) don't set the column, so their rows read NULL and take the microsecond fallback; the plan's S4 says future templates set `true` when they write a real fill time.

**`signal_seen` regimes (R7 C7, 2026-12-12; DoD #8).** Rows saved before the R7 C7 deploy on 2026-12-12 (ET) hold the 📒 Trade Journal's auto-filled composite ("Strong Buy · Score 79/100") or the owner's own text, on SELLs too, which is why the E3 impossible-states audit saw SELLs marked followed against a Buy. From that deploy: a SELL dated today pre-fills the active sell trigger for the name (`sell_trigger_prefill.default_for_sell`: "Sell trigger: stop breach" / "… deterioration EXIT" / "… deterioration TRIM" / "… risk-off trim" / "Sell signal (composite)" / "Sell trigger: Brief trim"), otherwise "Composite: {Signal} · Score {n}/100"; a backdated trade pre-fills blank; and `signal_seen_for_save` stores such a prefill text only on a SELL dated today (else None). 🏠 "Log this trim" / "Log this sell" stage "Sell trigger: …: {card text}". `followed_signal` is unchanged in storage (text "yes" / "no" / "discretionary" / NULL); readers interpret it through `followed_signal.normalise`, and a SELL marked "yes" counts as app-followed (owner 2026-12-09). A reader comparing old and new SELL rows must treat a composite-text SELL row as "trigger not recorded", not as "sold against a Buy".

**Pre-Commitment Enforcement (F-228 — docs/plans/premortem-enforcement.md).** Actively monitors the F-187 `premortem_commitment` free text against live price data instead of only ever quoting it back as passive narrative context (Thesis Red Team, Portfolio Q&A). `stock_analyzer/premortem_monitor.py::extract_trigger()` (Haiku, ONE-SHOT at BUY-submission time — never on every rerun, never retried) parses the commitment into a structured, checkable fact: `premortem_trigger_direction` is only ever `'below'`/`'above'` when an explicit numeric price was stated; a qualitative commitment ("if guidance disappoints") is marked `'not_checkable'` — a genuine, permanent state, not "not yet attempted" (that's the `NULL`/`NULL` state, distinguished so a transient extraction failure is never confused with "nothing to check"). `detect_premortem_triggers()` (pure Python, zero LLM cost, called once per Daily Brief build alongside `deterioration_signals()`) then compares each ticker's *currently open lot* (via the split-ratio-aware `tax_advisor._build_open_lots()`, so a sell-then-rebuy never resurfaces an unrelated closed lot's trigger, and a stock split never leaves a stale pre-split price) against its price history since that lot's `buy_date`. A trigger only fires while the **most recent daily close** is still beyond the level (self-resolving — a recovered position stops firing on its own, no acknowledge/snooze mechanism) — never "crossed at any point since BUY," which would nag forever after a recovered dip. Surfaces as a first-class `kind="premortem_triggered"` Act Today card, deliberately shown ALONGSIDE any existing WATCH/TRIM/EXIT card on the same ticker rather than merged (`_consolidate_act_today()` exempts this kind from its ticker-consolidation entirely) — the investor's own stated condition firing is a genuinely different reason from the algorithm's deterioration read. Never suppresses, gates, or modifies any recommendation.

**Pre-Mortem Protocol (F-187 — entry friction, never a gate).** Before a prospective LIVE Buy is recorded, an OUTSIDE-the-form "🔍 Run Pre-Mortem" section (mirrors the F-5 thesis-draft button's placement) lets the investor generate an app-side case AGAINST the buy: `stock_analyzer/premortem_advisor.py::generate_case_against()` calls Haiku (`claude-haiku-4-5-20251001`) with the composite pillar driving the score + its specific signals (`driving_pillar_from_bundle()`), the portfolio's current sector concentration, the macro regime (best-effort session-state read), and earnings-context evidence (beat rate / recent reaction / CNBC watch-items via `db.load_earnings_context`) — the prompt requires exactly 3 counterarguments (pillar / portfolio / macro angles), each citing specific evidence, rejecting anything generic; a strict JSON-array parser (`_parse_case_against`) discards a malformed or short response, returning `None`. Generated ONCE per explicit button click (not on every rerun, so typing in the commitment box can't re-trigger the LLM). The **hard requirement is independent of the LLM**: a `st.text_area` "What would make me wrong about this?" is enforced as one more validation gate in the same elif chain as the existing ticker/shares/price checks — a missing/failed case-against never blocks the trade. A case-against generated for a since-changed ticker is discarded at submit time (never attached to the wrong trade). Scoped to this one interactive form: broker CSV/screenshot imports, split rows, and the `recalculate_from_trades` replay assemble their own record dicts elsewhere and never see this gate; SELL is untouched (exit friction is bad; entry friction is the point).

**`decision_context` (Concept E, Phase 1 — passive capture).** A schema-versioned, JSON-safe snapshot frozen at each *interactive* Trade Journal write (live Buy, or Sell on confirm), built by the pure `stock_analyzer/decision_context.py::build_snapshot()`. Captures the composite verdict seen, macro regime, portfolio beta / high-beta share / top-sector concentration / position count, and active-recommendation load — none of which can be reconstructed after the fact. None-safe and I/O-free (reads only session state). Scoped to interactive writes ONLY: broker/screenshot/split imports and the `recalculate_from_trades` replay assemble their own record dicts and never carry a snapshot (a retroactive/batch write has no live decision context). The retrospective "View context" viewer is deferred to Phase 3, once history has accrued.

### 6.4 `manual_stops` table

```sql
CREATE TABLE manual_stops (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ticker        TEXT    NOT NULL UNIQUE,
    stop_price    NUMERIC NOT NULL CHECK (stop_price > 0),
    set_at        TIMESTAMPTZ DEFAULT now(),
    note          TEXT,
    source_action TEXT,      -- e.g. 'review_tighten_only' / 'review_trim_and_tighten' / 'manual'
    split_adjusted_through DATE,     -- R5 C9c: ET ex-date of the latest split stop_price was adjusted for
    split_adjusted_from    NUMERIC   -- R5 C9c: stop_price before that adjustment (audit); CHECK > 0 when set
);
```

**Split adjustment (R5 C9, 2026-12-10; DDL `docs/sql/manual-stops-split-adjusted.sql`):** a stop is in the share prices of the day it was set; `manual_stop_split` reads it in today's prices (every Yahoo split after the later of the ET date of `set_at` and `split_adjusted_through`, up to today), and `db.adjust_manual_stop_for_split` saves that with a compare-and-set from Apply Adjustment or Home's Save adjusted stop. `save_manual_stop` clears both columns.

Backs the **Action Log** (recommend→act→log loop). When the user acts on a "raise stop" recommendation, the chosen level persists here and overrides the computed ATR/ratchet stop in `portfolio.build_portfolio_df(holdings, loaded_data, manual_stops=...)`. Helpers: `db.load_manual_stops()`, `db.save_manual_stop(ticker, stop_price, note, source_action)`, `db.clear_manual_stop(ticker)`. Override is **one-directional** — honoured only when ≥ the current computed stop (tighten-only). `db.save_holdings` symmetric-sweeps this table so a stop override is auto-cleared (orphan cleanup) when a ticker's shares drop to 0; the sweep is wrapped in its own try so a missing table never blocks a holdings save.

### 6.5 `daily_snapshots` table

```sql
CREATE TABLE daily_snapshots (
    snapshot_date DATE    NOT NULL,
    ticker        TEXT    NOT NULL,
    shares        NUMERIC NOT NULL CHECK (shares > 0),
    close_price   NUMERIC NOT NULL CHECK (close_price > 0),
    created_at    TIMESTAMPTZ DEFAULT now(),
    PRIMARY KEY (snapshot_date, ticker)
);
```

**Tier B day-P&L prior-close baseline.** Captures the end-of-day close for each held position once per trading day (weekday ET ≥ 16:00, post-close). Used by `daily_pnl.compute_positions_day_pnl()` to compute broker-style equity-delta for the day (current marked value − baseline value + today's trades cash). **Optional** — the table is created lazily; if absent, the app degrades to the held-only "Today's P&L (held)" mark (see Known-Behaviours row "Today's P&L — held mark vs Tier B day P&L"). RLS: `FOR ALL TO service_role` like other tables. Written via `db.save_daily_snapshot(snapshot_date, rows, *, held_tickers)` (read-only-viewer no-op; a missing table is silent no-op, fully backward-compatible) by both the app's post-close view and the EOD cron — last writer wins per `(snapshot_date, ticker)`, `created_at` keeps the first insert. After the upsert it **sweeps** that date's rows for tickers no longer held; since 2026-10-14 the keep set is "written OR still held" (`write_guards.snapshot_sweep_keep`), with `held_tickers` taken from the holdings table. Before that the sweep deleted anything absent from `rows`, and both writers drop a holding they cannot price, so a failed price recorded a held position as sold (MU, 2026-06-25, found by `docs/sql/impossible-states-audit.sql`). `held_tickers=None` upserts but deletes nothing.

### 6.6 `bundle_cache` table

```sql
CREATE TABLE bundle_cache (
    ticker     TEXT    PRIMARY KEY,
    history_json TEXT   NOT NULL,
    info       JSONB   NOT NULL,
    fetched_at TIMESTAMPTZ DEFAULT now()
);
```

**Last-known-good resilience cache.** `db.save_bundle_cache` write-throughs raw history+info on every successful `load_all`; `db.load_bundle_cache` serves it (age-gated by `BUNDLE_CACHE_MAX_AGE_DAYS`) when all providers fail. **Optional** — until created, `load_all` keeps its honest 'Could not load' failure. When the cache exists and all live providers are down, a bundle ≤ `BUNDLE_CACHE_MAX_AGE_DAYS` old is served with a `stale_as_of` tag + Home staleness banner; news/earnings degrade to empty in that mode; cache I/O is wrapped so it can never break the success path; the stale result is TTL-cached (~30 min) to avoid hammering the disk. RLS: `FOR ALL TO service_role` like all tables; `save_bundle_cache` is read-only-viewer no-op.

### 6.7 `account_cash` table

```sql
CREATE TABLE account_cash (
    id           INTEGER PRIMARY KEY,   -- always 1 (single row, single user)
    cash_balance NUMERIC NOT NULL DEFAULT 0,
    note         TEXT,
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    broker_as_of TIMESTAMPTZ            -- LeverageLimits C5 (2026-12-24): SnapTrade's holdings refresh stamp for the synced account; NULL on a hand-entered row
);
```

**`broker_as_of` (LeverageLimits C5, F-379; DDL `docs/sql/c5-account-cash-broker-as-of.sql`, applied 2026-12-24).** The broker cron writes the selected Robinhood account's SnapTrade `last_successful_sync` beside the cash it saves (`db.save_account_cash(..., as_of=)`); a sync with no stamp, or a save that had to drop the column (`as_of_dropped`), fails the broker lane. The loaders add the key only when the column exists, so a pre-DDL row reads LEGACY (sizes as before). `cash_as_of.decide` grades the row: none / hand / legacy / current / floored (save more than `SNAPTRADE_HOLDINGS_REFRESH_STALE_HOURS` after the stamp) / unread (a broker row whose stamp or save date can't be read: no new-position size). Under the floor the day budget ages the cash from the stamp and `effective_capital.reconciled_basis` takes the post-stamp buys off a journal basis and adds them to a broker leverage gross; only ever tighter.

**Account-baseline NET cash (single row).** Holds the user-entered uninvested cash. The value is **signed: NEGATIVE = a margin debit** (account-baseline v4) — so `Total Account Value = Σ Market Value + cash` nets out any margin loan, and everything derived from it (true concentration, growth, return) nets it too. `db.load_account_cash()` / `save_account_cash()` (writer is read-only-viewer no-op — USER data). **Optional** — until created, load returns None and the app behaves as today (invested-equity only, with a nudge to set cash). The same field the Robinhood MCP sync would later auto-populate. RLS: `FOR ALL TO service_role`.

Since the concentration gates are **equity-basis** (2026-07-09 — reqs G-19), `_acct_gate_cache.basis` is always `"equity"`: the **Sector Exposure** chart and **Composition Sankey** show the equity view and flag concentration (35% sector / 15% single-name) against invested equity. Leverage/margin risk is instead an **awareness-only** read on the **🔗 Risk Analysis** tab (`_leverage_cache`; F-09d) + the 💰 Account ⚖️ note — never a gate. **CORRECTED 2026-08-30 (F-260 findings #6/#9):** the net-capital overlay/flag branches this paragraph used to describe as "retained as the seam" were **removed**, not merely inert — a surface-proprioception audit flagged the `_acct_gate_cache` reads feeding them as offline-sentinel collapses, and investigating that found the branches had been unreachable since the 2026-07-09 reversal above (`basis` can never be `"account"`/`"over-levered"` again), so keeping them served no purpose and was actively misleading (a "You carry a margin debit..." caption and a second bar trace that could never render). Re-enabling net-capital gating is therefore **no longer a one-line basis toggle** — it needs the UI branches rebuilt, not just uncommented — but it already needed a full policy discussion per Hard Rule #1 regardless, and the removed code is small (a second bar trace, a caption, a threshold-denominator swap) and fully described in commit `06455d5`'s message if ever needed again. **Since 2026-12-28 (`7f7ab221`):** the leverage read on 🔗 Risk Analysis and 💰 Account is the leverage limit's own figure (`account_leverage.read` over `reconciled_basis`); the 2.25× limit (G-38 / F-373) gates new buys. 💰 Account's "Awareness only — never blocks a trade." is replaced by the limit's decision text.

### 6.8 `account_flows` table

```sql
CREATE TABLE account_flows (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    flow_date  DATE    NOT NULL,
    flow_type  TEXT    NOT NULL,        -- 'baseline' | 'deposit' | 'withdrawal'
    amount     NUMERIC NOT NULL,        -- always POSITIVE; type carries the sign
    note       TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

**External cash-flow ledger (account-baseline v2/v3).** Separates contributions from performance: `baseline` = the opening contributed-capital anchor, `deposit`/`withdrawal` = external cash in/out. Net Contributed Capital = baseline + Σ deposits − Σ withdrawals; **Growth $** = total account value − NCC; **money-weighted (Modified Dietz) return** + annualized (period ≥ 30d) over the tracked window. Pure calc in `stock_analyzer/account.py`. `db.load_account_flows()` / `add_account_flow()` / `delete_account_flow()` (writers are read-only-viewer no-ops). **Optional** — until created, load returns `[]` and the growth view stays hidden. **Display-only — feeds no gate.** RLS: `FOR ALL TO service_role`.

### 6.9 `thesis_reviews` table

```sql
CREATE TABLE thesis_reviews (
    id          UUID        PRIMARY KEY,       -- production rows carry UUIDs (seen 2026-11-14); this doc said BIGINT IDENTITY before; the column default isn't recorded here
    ticker      TEXT        NOT NULL,
    trade_date  DATE,                          -- the BUY lot whose thesis is reviewed
    reviewed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    status      TEXT        NOT NULL,           -- 'INTACT' | 'WEAKENING' | 'BROKEN'
    summary     TEXT,                           -- ~100-word LLM read
    inputs_hash TEXT,                           -- staleness key (skip re-review when inputs unchanged)
    evidence_snapshot jsonb,                    -- Chunk B: full evidence bundle + scoring snapshot at review time, schema_v=1 (F-285)
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

**AI Intelligence F-1 thesis reviews (append-only history).** For each held position carrying a `trades.user_thesis`, an LLM grades the original conviction against current evidence and stores INTACT/WEAKENING/BROKEN + a short summary. **Append-only** (`save_thesis_review` inserts, never upserts) so review history accumulates; `inputs_hash` lets the app skip a re-review when nothing material changed. **Chunk B (F-285):** `evidence_snapshot` jsonb column (nullable, optional) captures the full evidence bundle (technical/fundamentals/news), composite score, erosion verdict, analyst coverage, PT-cut signal, and market regime at the time of each review — written at both interactive (🧠 AI Insights Positions tab) and batch (weekly thesis cron lane) F-1 sites via `thesis_advisor.build_snapshot()`, but leaves PT-signal and regime as `None` on the cron path (no cheap data source in that context). A third write site — the earnings-checkpoint review mechanism — explicitly sets `evidence_snapshot=None` rather than fabricating a partial bundle. Chunk C (change diffs between snapshots) not yet built. `db.load_thesis_reviews()` / `db.load_thesis_reviews_or_none()` / `save_thesis_review()` (writer is read-only-viewer no-op). **Surfaced on 🧠 AI Insights only — no chip on core pages, and BROKEN does NOT issue an exit** (the rule-based deterioration ladder fires independently). Optional — inert until the DDL is applied. **Backward-compatible:** `save_thesis_review()` gracefully degrades if `evidence_snapshot` column doesn't yet exist in Supabase (mirrors `save_trade()`'s drop-and-retry pattern), allowing reviews to continue being written while awaiting DDL application. RLS: `FOR ALL TO service_role`. **Since 2026-12-18 (N1 C2b, F-347) `trade_date` is read by a decision:** `thesis_review_status.scope_to_holding` keeps a held name's review only when its `trade_date` (read literally as a calendar date, never through a UTC-to-ET conversion, which would read 2026-12-03 as 12-02) falls after the last full exit before the current holding (`held_stop.episode_from_journal`'s additive `last_exit`), or on or after the re-buy day on a same-day exit and re-buy; a bought-back name with no thesis of its own keeps none; a name never fully sold before keeps every review; a journal whose replayed shares disagree with the broker's (mismatch) is not trusted, so every review is kept; a null `trade_date` falls back to the ET day of `reviewed_at`. Writers: the weekly lane writes the ET date of the reviewed thesis BUY; 🧠 AI Insights' Re-evaluate / earnings checkpoint writes the holding's latest BUY ET date. Readers scoped: Brief "🔴 Thesis broken" button, Summary Thesis Integrity, Signal Coherence, the thesis card, the Weekly Debrief page and email, AI Insights cards. Left unscoped on purpose: the weekly lane's idempotency check, AI Insights' duplicate guards, the weekly maintenance duplicate check.

### 6.10 `weekly_debriefs` table

```sql
CREATE TABLE weekly_debriefs (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    week_ending       DATE        NOT NULL UNIQUE,
    generated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    performance_pct   NUMERIC,                  -- portfolio % for the week
    spy_pct           NUMERIC,                  -- SPY % for the week
    alpha_pct         NUMERIC,                  -- performance_pct − spy_pct
    section_facts     TEXT,                     -- "What happened"
    section_decisions TEXT,                     -- "Decisions you made"
    section_patterns  TEXT,                     -- "Patterns this week"
    section_watchnext TEXT,                     -- "One thing to watch"
    email_sent        BOOLEAN     NOT NULL DEFAULT false,
    email_sent_at     TIMESTAMPTZ,
    metrics_version   SMALLINT,                 -- 1 = legacy, 2 = period_attribution engine (added 2026-10-20)
    acted_rule_version SMALLINT                 -- null = older acted rule, 2 = entry_call_action rule (added 2026-11-18)
);
```

**`decision_sections_version` (added 2026-12-26, owner-applied DDL `docs/sql/weekly-debriefs-decision-sections-version.sql`; no default, no backfill).** Which hand wrote the row's section 4 and Patterns verdict. `1` = `debrief_standing.SECTIONS_VERSION`: section 4 is the app's "Standing sell decisions" and Patterns opens with Track Record's verdict (F-387). `null` = written before: the model wrote "One thing to watch" and the Patterns text; readers head such a row "(old wording)" (`debrief_standing.section_heading`; a pandas float 1.0 reads as current). Stored rows are never rewritten. `save_weekly_debrief` has no drop-and-retry, so a table without the column fails the save (applied and verified 2026-12-26 before this shipped).

**`acted_rule_version` (added 2026-11-18, owner-applied DDL `docs/sql/weekly-debriefs-acted-rule-version.sql`; no default, no backfill).** Which "acted on an entry call" rule wrote the row's entry-signal bullets. `2` = `entry_call_action.ACTED_RULE_VERSION`: a BUY of the called name on the call day or within `ENTRY_CALL_ACTION_WINDOW_TRADING_DAYS` NYSE sessions, judged up to the week's Sunday, with "still open" and "Carried over from last week" (pure logic `stock_analyzer/debrief_entry_calls.py`; F-152b). `null` = written before: any trade, a BUY or a SELL, from the week's start counted as acted, and Enter Now calls weren't listed; the in-app view captions such a row (`debrief_entry_calls.acted_rule_caption`). Stored rows are never rewritten. `save_weekly_debrief` has no drop-and-retry, so a table without the column fails the save (the DDL was applied before this shipped).

**`metrics_version` (added 2026-10-20, owner-applied DDL; old rows backfilled to 1).** `1` = the legacy method: equity positions only, Monday close → Friday close, close-to-close union marks (a mid-week buy counted its whole value as a gain, closed positions were dropped). `2` = `debrief_advisor.METRICS_VERSION`: `performance_pct` is the money-weighted, flow-adjusted **net-equity** return from the session before the Mon–Sun week to its last valid account record — the same figure as 💰 Account → Reports → Last week (`performance_review.account_return`); `spy_pct` is SPY over the same dates; `alpha_pct` is their difference (on a levered book mostly leverage, not skill). Readers compare only rows with the current version (in-app trajectory chart, the email's week-over-week change, the monthly report); an older row is shown labelled "older method". `save_weekly_debrief` has no drop-and-retry for this column, so a missing column fails the save — and the debrief cron lane then returns 1 (red heartbeat + failure email) after sending the email.

**AI Intelligence F-3 weekly debrief (one row per week).** A 4-section narrative the LLM writes from a Python-assembled package (portfolio-vs-SPY + alpha, contributors/detractors, recs surfaced vs. acted). **Unique on `week_ending`** → upsert-safe. Emailed Sunday (Resend) via the thesis cron lane + on-demand. `db.load_weekly_debriefs(limit)` / `save_weekly_debrief()` (writer is read-only-viewer no-op). The in-app view adds a weekly alpha-trajectory bar once ≥ 2 weeks exist. Optional — inert until the DDL is applied. RLS: `FOR ALL TO service_role`.

### 6.11 `monthly_reports` table

```sql
CREATE TABLE monthly_reports (
    id                        BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    period_start              DATE        NOT NULL,
    period_end                DATE        NOT NULL UNIQUE,
    generated_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    engine_alpha_pct          NUMERIC,                 -- mean alpha across acted picks (Q0 headline)
    acted_count               INTEGER,                 -- DISTINCT acted New-Position tickers
    missed_count              INTEGER,                 -- DISTINCT not-acted New-Position tickers
    section_entry_quality     TEXT,                    -- Q0 narrative
    section_signal_discipline TEXT,                    -- Q1 narrative
    section_thesis            TEXT,                    -- Q2 (deferred — NULL in v1)
    section_patterns          TEXT,                    -- pattern + focus
    viz_json                  JSONB,                   -- FROZEN visual snapshot (flow + bands + missed)
    email_sent                BOOLEAN     NOT NULL DEFAULT false,
    email_sent_at             TIMESTAMPTZ
);
```

**AI Intelligence F-4 monthly intelligence report (one row per period).** A monthly retrospective: Q0 entry-quality (does the engine pick well, by composite band) + Q1 signal-discipline (acted vs. missed, on alpha). Narrative built by `intelligence_report.build_report_package` → `generate_report` from the `recommendations_history` scorecard — the LLM narrates the aggregates, it never recomputes them. **`viz_json`** stores the frozen `recommendations_history.report_viz_snapshot` (decision-flow Sankey + alpha-by-band bar + ranked missed bar) so the report is an **immutable dated artifact** — re-rendered verbatim rather than drifting on a live recompute; display falls back to a live recompute only for rows saved before freezing. **Unique on `period_end`** → upsert-safe. First-Sunday-of-month cron + on-demand. Since 2026-11-17 a row covers the previous calendar month (`report_periods.monthly_period`; `period_end` = the month's last day; legacy rows are 28-day windows ending on a Sunday), `viz_json.as_of` records the date outcomes were measured to, and Generate never overwrites an emailed row without an explicit Replace (`report_periods.regenerate_action`; strict reads `db.load_monthly_reports_or_none` / `load_weekly_debriefs_or_none`). Headline acted/missed counts are **distinct tickers** (`signal_flow`), not surfacings. **Since C4 (2026-11-18, F-153c, `docs/plans/acted-rule-c4-spec.md`)** `build_report_package` judges entry calls (`new_pick`, `add_winner`, `enter_now`; an `already_held` Enter Now excluded) through `monthly_entry_calls.build_month` with the shared rule (`entry_call_action`, BUY within `ENTRY_CALL_ACTION_WINDOW_TRADING_DAYS` sessions) and the cut-off at `period_end`, never the run date; unreadable recs / trades refuse (`judge_state` ≠ "ok": the cron lane fails, Generate saves nothing). New `viz_json` keys: `acted_rule_version` (= `ACTED_RULE_VERSION`, 2; missing on older rows, which show an older-rule caption), `window_trading_days`, and `entry` = {`rec_types`, `n_surfaced`, `n_open`, `n_unknown`, `n_undated`, `price_basis` "call_day", `open_names`, `unknown_names`, `bought_outside_names`}. Names roll up monthly-locally (acted > unknown > not acted > still open, so a name is judged on its closed calls; `entry_call_action.per_name`, which the weekly carry-over uses, is unchanged); `bought_outside_names` = skipped names with a BUY dated in the period outside every call window (UD-6); the app and cron load recs from `debrief_entry_calls.recs_load_start(period_start)` so an earlier call whose window reaches into the month can exclude the buy it credited, while only in-period calls are judged. New-rule rows label the Sankey Entry calls judged → Bought / Skipped → Win / Loss (bought), Rose / Fell (skipped) via `monthly_entry_calls.scope_words`; older rows and 📜 Recommendations History keep the old labels. The flow / missed / skipped-average figures use only judged (bought or skipped) names; a bought call is priced from the fill, a skipped one from its call-day price; `bands` (and the prompt's per-band / per-verdict alpha, `n_graded`, `q0_ready`) price every call, including still-open ones, from its call-day `price_at_surface` and count surfacings. Still-open and not-judged names are app-written bullets appended to Signal discipline. 📜 Recommendations History still uses `match_recs_to_trades` (same-day, RECOMMENDATION-tagged) until Phase B. `db.load_monthly_reports(limit)` / `save_monthly_report()` (writer is read-only-viewer no-op). Optional — inert until the DDL is applied (the freeze adds the column to an existing table: `alter table monthly_reports add column if not exists viz_json jsonb;`). RLS: `FOR ALL TO service_role`.

### 6.12 `recommendations` table

```sql
CREATE TABLE recommendations (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ticker           TEXT NOT NULL,
    rec_date         DATE NOT NULL,
    rec_type         TEXT NOT NULL,            -- 'new_pick' | 'add_winner' | 'buy_candidate' | 'enter_now'
    price_at_surface NUMERIC,                  -- first-seen price (NULL when ≤ 0 / unknown, or — for buy_candidate rows before 2026-07-26 commit 51b2441 — never captured; see §10 Known Behaviours)
    composite_score  NUMERIC,
    momentum_score   NUMERIC,
    sector           TEXT,
    conviction       TEXT,
    verdict          TEXT,                     -- cross-check verdict (Confirmed / Conflicted / …)
    thesis           TEXT,                     -- short rationale snapshot (≤ 600 chars)
    surfaced_at      TIMESTAMPTZ NOT NULL DEFAULT now(),   -- server-authoritative first-seen
    UNIQUE (ticker, rec_date, rec_type)
);
```

**The recommendation audit log (scorecard substrate).** Every pick Today's Brief surfaces is logged once per `(ticker, rec_date, rec_type)` — `save_recommendations` upserts with `ignore_duplicates`, so the first-seen row (and its `surfaced_at` + `price_at_surface`) is authoritative and never overwritten. `rec_type` separates the **actionable** `new_pick` / `add_winner` / `enter_now` (Watchlist's fully-cleared entry verdict, captured since 2026-09-09 — F-264) from the awareness-only `buy_candidate` feed. Read by `recommendations_history.py` (the scorecard) and the F-4 monthly report. `db.save_recommendations()` (read-only-viewer no-op) / `load_recommendations(start_date, end_date)`. Optional — inert until the DDL is applied. RLS: `FOR ALL TO service_role`.

**Optional columns beyond the original `CREATE TABLE` above** (each additive, each dropped-and-retried by `save_recommendations` until its DDL is applied — see `db.py`'s header docstring for the exact `ALTER TABLE` statements): `s_score`, `avg_sent` (sentiment, feeds the composite); added 2026-08-01 for F-225 Portfolio Q&A, `t_score`, `bq_score`, `val_score` (the 4-pillar breakdown, forward-only — rows saved before this date have these `NULL`); added 2026-08-23 for **F-249 Phase 2 sizing capture**, `rec_shares`, `rec_stop`, `rec_portfolio_value` (all `NUMERIC`) plus `rec_sizing_version` (`INTEGER`); added 2026-09-09 for **F-264 Watchlist ENTER_NOW capture**, `already_held` (`BOOLEAN`) — nullable, `NULL` for every existing row and every other `rec_type`, records whether an `enter_now` row's ticker was already held at capture time (fresh entry vs. add-to-existing provenance only; never changes how the row is graded); and added 2026-09-23 for **Phase 4 of the data-foundation strategy**, `weights_version` (`INTEGER`); and added 2026-12-29 for **WatchlistLaneCall**, `lane_call` and `email_call` (`TEXT`, nullable; one generation, stripped together on a PGRST204 and reported in the save result's `stripped`): what the lane called for an `enter_now` row (the vocabulary and its two readings, the next-day diff's seen / not called and grading's call / not call / held / coverage, live in `stock_analyzer/watchlist_lane_call.py`). `NULL` on every row captured before the change shipped (2026-12-29) and on every other `rec_type`; a `NULL` row reads as a call and as announced. The cron writes both; `db.update_enter_now_email_call` changes `email_call` only and only upgrades (`NULL` to any value, a not-called value only to `buy` / `scanner_go`).

**`weights_version` — versions `COMPOSITE_WEIGHTS`' own weight values, not `rec_sizing_version`'s sizing formula.** Stamped unconditionally from `constants.COMPOSITE_WEIGHTS_VERSION` at the shared write boundary inside `save_recommendations` — never read from the caller's dict, so every existing build site gets it with zero changes required. `NULL` on a row means **"not-yet-backfilled"** (a transient state that should only exist between this deploy and the owner running the one-time backfill `UPDATE` below), **never** "unknown regime" — a reader encountering `NULL` should fall back to `rec_date < '2026-07-09'` as the regime signal, mirroring how `rec_sizing_version`'s own `NULL` semantics are documented above. Forward-only capture at the DDL boundary; the historical backfill is a separate one-time statement the owner runs by hand once the column exists: **ETF rows (R6 C9, 2026-12-12):** ETF `new_pick` rows are stamped with `COMPOSITE_WEIGHTS_VERSION` as well; `ETF_COMPOSITE_WEIGHTS_VERSION` has no reader yet. From `59643b6e` the Enter Now rows also record `asset_type` (app and cron), so ETF rows can be told apart going forward (no backfill: the 2026-12-10 data check found no fund among the 57 NULL rows). Tripwire: before any `ETF_COMPOSITE_WEIGHTS_VERSION` bump, add an `etf_weights_version` column.

    ALTER TABLE public.recommendations ADD COLUMN IF NOT EXISTS weights_version integer;
    UPDATE public.recommendations SET weights_version = 1 WHERE rec_date <  '2026-07-09';
    UPDATE public.recommendations SET weights_version = 2 WHERE rec_date >= '2026-07-09';

**Sizing-capture semantics (F-249 Phase 2) — three distinguishable states, and the distinction is the point.** The suggested share count was previously computed at render time and discarded, so Phase 3's take-rate metric (actual shares bought ÷ suggested shares) had no substrate. These columns create it, forward-only:

| `rec_sizing_version` | `rec_shares` | Means |
|---|---|---|
| `2` | non-NULL | A size was suggested. `rec_portfolio_value` is the book value it was **actually computed from**, not a re-read. |
| `2` | `NULL` | Captured, and the app **deliberately suggested no size** — one share exceeded `SINGLE_NAME_CEILING`, or price was at/below the ATR stop. |
| `NULL` | `NULL` | Three different things, so **do not read this as "before the cutoff"**: pre-capture (before the DDL); a `rec_type` that never carries a size (**`buy_candidate` rows never do** — only `new_pick` and `add_winner`); **or** a required sizing *input* was unavailable so the engine produced no sizing dict at all (no bundle stop for a held name, or no portfolio value). The third case is reachable **post-DDL**, so Phase 3 must filter on a non-null `rec_shares`, never on `rec_date`. |

**First writer of the day wins — and MEASURED 2026-08-23, that is usually the INTERACTIVE session, not the cron.** The upsert is `ignore_duplicates=True` on `(ticker, rec_date, rec_type)`. This row originally claimed the cron usually wins, reasoning from the code alone; reading real `surfaced_at` values disproved it. On 2026-08-21 the write batches were **09:26, 09:31, 09:32, 09:49 and 11:37 ET**, all interactive, while the `scan` lane's own `scanner_cache` row is stamped **10:46 ET** (the `45 14` UTC slot, not `45 13`). The owner opens the app well before the cron fires, so the captured size is normally **the one that was on screen when they first opened the app that day** — which is closer to the decision moment and therefore a *better* take-rate denominator than a later recompute. Two consequences a Phase 3 author must not miss: **(1)** the captured size is whatever the first session of the day saw, so it is not reproducible from end-of-day prices; **(2)** the interactive rec-log write has **no post-open gate**, unlike the `scan` lane which explicitly refuses to run pre-open on "a stale/forming bar" — the 09:26 ET batch above is pre-open, so a captured size can be computed off the prior close. Neither is a defect; both change what the denominator *means*. Corollary: a cron row written with a degraded input (e.g. `headless_alert_engine`'s `portfolio_value = 0.0` fallback → no sizing dict → four NULLs) will **block** that day's interactive capture for the same ticker.

**`rec_stop` has two bases depending on `rec_type`.** `new_pick` re-derives the ATR stop against the **live** price; `add_winner` deliberately keeps the bundle's **last-close** ATR stop (a recorded policy decision — the ratcheted stop would sit higher, suggest more shares, and over-buy into strength; see memory `project_stop_ladder_and_display`). Phase 3 will pool both `rec_type`s to compute revealed risk-per-trade, so the split matters there.

`rec_sizing_version` versions the **sizing formula**, not the schema (`daily_briefing.SIZING_FORMULA_VERSION`, currently `14`: 2 = F-249 ceiling-capped sizing, 3 = F-255 net-capital cap, 4 = F-306 daily budget, 5 = S-D whole-position caps after an add, 6 = U7 C3 net capital and budget basis from the lower of journal and Robinhood's positions, 7 = BuyWindowSplit 1a remainder floor (a budget cut under `BUDGET_PARTIAL_MIN_FRACTION` of the F-255 size is no size and its room passes to the next name, so a v7 `rec_shares` can be NULL where v6 stored a sliver, and a later name can be larger), 8 = LeverageLimits B core (2026-12-23: sizes also fit the leverage room), 9 = LeverageLimits C5 (2026-12-24: a broker cash row saved more than `SNAPTRADE_HOLDINGS_REFRESH_STALE_HOURS` after its SnapTrade stamp ages from the stamp), 10 = LeverageLimits C4 (2026-12-24: drawdown tier), 11 = ClusterWeightUncapped C5b (2026-12-24: sizes also fit the post-trade sector and group rooms), 12 = BuyWindowSplit Part 2 C3b-4 (2026-12-26, F-388: an emailed Watchlist name is a budget candidate charged to its own card's buckets, ahead of Grow Today's picks (a 📋 Watchlist lane name with no email is sized after them), so a Grow Today pick's room cut can change; `daily_budget.BUDGET_SIZING_VERSION` moved 11 → 12 with it; **cron rows stamped 12 carry no cron sizing change**), 13 = BuyWindowSplit Part 2 C3b-8a (2026-12-26: 🏠 Home links a Watchlist lane name and an emailed-allocation name into the group room, `lane_room_links`, so a Grow Today pick's group room cut, and a lane size, can change; `daily_budget.BUDGET_SIZING_VERSION` moved 12 → 13 with it; **cron rows stamped 13 carry no cron sizing change**), 14 = BuyWindowSplit Part 2 C3b-8b (2026-12-26: the scan and intraday emails link the emailed Watchlist entries and every unreleased allocation into the group room, a link pass inside `headless_alert_engine._run_daily_budget` on `lane_room_links`, and Grow Today links a priceless pick, so an emailed size can be smaller or `None` where v13 sized it; `daily_budget.BUDGET_SIZING_VERSION` moved 13 → 14 with it); the full list is the comment above `SIZING_FORMULA_VERSION` in `daily_briefing.py`; `1` denotes the retired uncapped `_suggest_size` era and was never persisted). The table above shows `2`, the first persisted value; the same three states hold for every later version. It exists so a future formula change cannot be silently compared across the boundary — the reason retroactive backfill was ruled out, since the old formula's trend bucket was never recorded and F-249 changed the formula anyway. **The value travels inside the sizing dict** the engine produces, so a writer cannot pair a size with the wrong version or the wrong portfolio basis.

**The drop-and-retry cascade is error-TARGETED, not positional.** `save_recommendations` reads the column name PostgREST reports (`PGRST204`) and strips only the generation containing it, repeating if a retry reveals a different missing generation. Peeling generations blind in newest-first order would strip the sizing columns on an unrelated `bq_score`-missing error — discarding data that works because something else is absent, which is exactly the loss this cascade exists to prevent (and it would report `saved=N, error=None` while doing it). `_COL_GENERATIONS` in `db.py` is authoritative; add a new generation to the front, never extend an existing `frozenset`.

### 6.13 `scanner_cache` table

```sql
CREATE TABLE scanner_cache (
    id           INTEGER PRIMARY KEY,          -- always 1 (single row)
    results_json TEXT,                          -- scanner DataFrame (pandas to_json, orient='split')
    scan_date    DATE,
    source       TEXT,                          -- which run wrote it (cron 'scan' vs. manual full scan)
    scanned_at   TIMESTAMPTZ
);
```

**Cross-session scanner persistence (single row).** Lets a cold app load — or the cron — hydrate `scanner_results` without a manual ~20-second scan: written by the cron `scan` mode (~9:45 ET) or a manual full-universe Home scan (`scanned_at` = the real save time, TIMESTAMPTZ), read into `st.session_state["scanner_results"]` through one helper `_set_scanner_results` (freshness via `_scanner_results_meta`; see §7). **Since beta-gate C3 (2026-11-26)** the app re-reads it (cached 120 s) whenever the session's scan isn't fresh per `scan_freshness.decide`, and swaps only to a strictly newer scan; only a scan taken at or after today's 09:30 ET open may size Grow Today's new picks (G-34 scan-age leg), and the 11:30 intraday lane refuses a non-fresh row the same way. `db.save_scanner_cache()` / `load_scanner_cache()`. Optional — inert until the DDL is applied. RLS: `FOR ALL TO service_role`.

### 6.14 `alert_state` table

```sql
CREATE TABLE alert_state (
    id                INTEGER PRIMARY KEY,      -- cron lane: 1 = pre-market protective, 2 = EOD pullback
    last_emailed_date TEXT,                      -- 'YYYY-MM-DD' of the last send (once-per-ET-day gate)
    last_fingerprint  TEXT,                      -- hash of the protective set (skip when unchanged)
    updated_at        TIMESTAMPTZ
);
```

**Headless-cron dedup state (system state, not user data).** Used ONLY by the email-alerts cron to (a) fire at most once per ET trading day and (b) skip an email whose protective set is unchanged since the last send (`last_fingerprint`). **Since 2026-11-29 (protective-email Batch 1, F-140) row 1 no longer suppresses an unchanged set on a new day:** `protective_resend.decide` re-sends open hard alerts every trading day ("still open, day N") and on a larger share count the same day; the same set on the same day (the EDT second slot) is still skipped. **Row 10 (`_PROTECTIVE_OPEN_ROW`)** keeps the open alerts' first-emailed date and share count as JSON in `last_fingerprint` (`{"v": 1, "open": {"kind:TICKER": {"since", "shares"}}}`), saved under row 1's condition (a real send or a legitimately empty run); a malformed value decodes to None (no day number, still sends). One row per cron lane (`id` 1 = pre-market protective, 2 = EOD pullback, 3 = morning buy-list, 4 = intraday pullback entry, **5 = DB-unreachable notice** added 2026-08-16 for F-239, **6 = broker-lane failure-email dedup** added 2026-08-21; **7 = Watchlist entries email, retired 2026-12-05** (BuyWindowSplit 1c: no longer written, constant kept so a revert resumes it); **11 = `_MORNING_SENT_ROW`** added 2026-12-05: JSON `{"v": 1, "names": [...], "at": "9:45 AM"}` in `last_fingerprint`, the buy names the last morning email carried today, saved only on a real send, read by `morning_email.new_since` for the "NEW SINCE" tag (a failed or malformed read means no tag, never a missing email); since 1c row 3's fingerprint also covers the sorted newly Ready Watchlist tickers, and a pick-only key is byte-identical to the pre-1c one) — independent dedup, no extra DDL; rows self-create on first upsert because `save_alert_state` supplies `id` explicitly with `on_conflict="id"`. Row 5's dedup is deliberately **fail-open**: you cannot dedup a database-outage alert *in the database*, so it suppresses a repeat only when the DB is well enough to answer (a partial outage → one email/day/lane) and sends regardless when it isn't (a total outage → one per lane invocation). More email means a worse outage, which is self-explaining. Row 6 dedup mirrors Row 5 structurally but guards broker-lane failures (SnapTrade outage) rather than database outages — shares the same "fail-open when DB unreachable" logic. **Not `_READONLY`-gated** (the cron runs outside the app). Degrades to "always send" when the table is absent — the alerts work before the DDL, just without dedup. `db.load_alert_state(row_id)` / `save_alert_state(...)`. RLS: `FOR ALL TO service_role`.

### 6.15 `analyst_coverage` table

```sql
CREATE TABLE analyst_coverage (
    id               BIGINT PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
    ticker           TEXT NOT NULL,
    company          TEXT,
    article_date     DATE NOT NULL,
    report_type      TEXT,                          -- initiation / upgrade / downgrade / reiteration / pt_change / other
    analysts         JSONB NOT NULL DEFAULT '[]',   -- [{firm, analyst, rating, price_target, upside_pct}, ...] — atomic per-firm facts
    consensus_rating TEXT,                           -- derived label, e.g. "Strong Buy (5 Buy / 0 Hold / 0 Sell)"
    avg_pt           NUMERIC,                         -- derived in Python (never by the LLM)
    high_pt          NUMERIC,
    low_pt           NUMERIC,
    thesis           JSONB DEFAULT '[]',
    catalysts        JSONB DEFAULT '[]',
    risks            JSONB DEFAULT '[]',
    raw_text         TEXT,                            -- original pasted article, for re-processing
    source           TEXT DEFAULT 'cnbc_pro',
    price_at_article_date NUMERIC,                   -- close price on article_date (next trading day); for Research Scorecard accuracy classification (Phase 1, 2026-07-22)
    composite_score_at_save NUMERIC,                 -- engine composite score at save time (NULL if ticker not in portfolio); for future Phase 3 Engine vs Analyst calibration
    created_at       TIMESTAMPTZ DEFAULT now()
);
```

**Analyst Coverage / Ideas Inbox (F-154, append-only).** Structured analyst research captured by pasting article text; the LLM (`analyst_intel.extract_report`, Sonnet, returns `list[dict]`) extracts only **atomic per-firm facts** as **one record per covered stock** (a multi-stock "top picks" roundup yields N records — each analyst attaches only to the stock they discuss, never merged; list-only mentions skipped) and the app computes all aggregates (`avg_pt`/`high_pt`/`low_pt`/`consensus_rating`) in pure Python (`derive_consensus`) so no number is hallucinated. The editable preview shows one card per extracted stock (include/exclude), saving each as its own row. **Append-only** (`save_analyst_coverage` inserts). `db.load_analyst_coverage(ticker=, days=, limit=)` (backfills NULL for legacy columns) / `save_analyst_coverage()` / `delete_analyst_coverage(id)` — writers are read-only-viewer no-ops. **Awareness-only — feeds no gate, score, or verdict** (the "Wall Street vs. your engine" tension). **Phase 2 (F-154a)** reads this table per-ticker into the 📈 Analysis "🏦 Analyst Coverage" tab (reconciled against the `targetMeanPrice` provider consensus) and injects the newest row as **CONTEXT** into the F-1 thesis reviewer (citable, never a verdict override). **Phase 3 (F-154b)** annotates Grow Today "New Positions to Initiate" cards with a display-only awareness caption when the surfaced pick also has recent saved coverage (`_cached_analyst_coverage_recent` hourly snapshot; render-only, never reorders/gates picks). Optional — inert until the DDL is applied (load returns empty). RLS: `FOR ALL TO service_role`.

### 6.15a Research Scorecard — Analyst Call Accuracy Tracking

**Analyst Research Accountability (F-154c, awareness-only).** Display-only accuracy classification for saved analyst calls — tracks directional and price-target hit rates without ever affecting a gate, score, or verdict. Computed at render time from `analyst_coverage` rows where `price_at_article_date IS NOT NULL` via `classify_call()` in `stock_analyzer/analyst_intel.py` and fetched OHLC windows (cached `@st.cache_data` per ticker/date-range). Renders as five blocks on its own 📊 Scorecard tab within 🧠 AI Insights:
- **Block A — Summary KPI row:** Directional Accuracy % (Buy/Sell calls correct on direction), PT Hit Rate % (calls reaching ≥75% of avg_pt via intra-window HIGH, not endpoint close), and Evaluable Calls count (status ∈ {hit, miss}). Pending calls (< 30 days since article date), no-anchor rows, and rows with no consensus rating excluded with a caption.
- **Block B — Per-call accuracy table:** Sortable columns (Ticker, Article Date, Consensus, Avg PT, Price @ Article, Exit Price, Return %, PT Proximity %, Status, Window). Color-coded rows (green hit, red miss, grey pending/no-anchor). Default sort: article_date DESC.
- **Block C — Firm Leaderboard:** Aggregates per firm (not just consensus — the per-analyst `analysts` JSONB) for evaluable rows only, showing Calls, Directional Accuracy %, PT Hit Rate %, Avg Return %. Minimum 2 calls per firm to appear (suppresses single-call noise).
- **Block D — Best & Worst Calls:** Top/bottom 3 calls by return % (gated on ≥5 evaluable calls); cards with ticker, return %, article date, and measurement window.
- **Block E — Engine vs Analyst Calibration (Phase 3, SHIPPED 2026-08-29):** a 2×2 disagreement matrix — analyst consensus side (Buy/Sell, via `analyst_intel.consensus_side()`) × engine composite at save time (`>= COMPOSITE_BUY`). Hold/Mixed consensus rows are EXCLUDED from the matrix entirely (never forced onto the Buy/Sell axis), as are rows with a missing/NaN `composite_score_at_save`. Reuses Block B's SAME evaluable rows and the SAME `ANALYST_ACCURACY_DIRECTION_DAYS` (30) window and `directional_hit` verdict — a row cannot disagree with itself across blocks. Each cell shows case count + avg return; the two disagreement cells additionally show "engine right N / analyst right M" only once the cell reaches `ANALYST_CALIBRATION_MIN_CASES` (5). `analyst_intel.calibration_matrix()`, pure, 16 tests. Gated on `composite_score_at_save` populated on ≥20 rows — measured live 2026-08-29 (26 of 547), trigger met. **The original "selection bias" framing here is superseded** — the 2026-08-29 empty-cells reading was traced 2026-09-07 to a structural bug (the resolver only ever read `_port_df_enriched`, so a non-held ticker's composite always resolved to `None`), not mere skew, and was fixed the same day (`analyst_intel.trustworthy_composite()` + a Save-time fallback fetch). **Measured live 2026-09-12 after the fix: still only 23 of 442 evaluable rows classifiable** (383 lack a composite) — both disagreement cells remain below the `ANALYST_CALIBRATION_MIN_CASES` floor, because the fix is forward-only and only newly-saved rows carry the flag. The on-screen caption (derived live from `calibration_matrix()`'s own counts, never hardcoded) now calls this **dormant**, correcting an earlier version of the copy that called it a "skew" fading "as more research is saved" — at the current save rate that fade is years, not weeks.
- **Block F — 🪜 Consensus-Ladder Performance (added 2026-09-12, display-only, no new Phase number — extends Block A).** Tests whether `VALUATION_CONSENSUS_PTS`'s point spread (**compressed 2026-09-13, analyst-weight-audit Phase B, planner-designed, owner-approved: Strong Buy 15 / Buy 12 / Hold 8 / Mixed 5 / Sell 0; was 30/24/15/9/0** — 40 of the valuation pillar's 85 points when PT-upside and consensus are both present, i.e. ~14.1% of the whole composite (was 16.5%), **no longer rising to ~30% when `forward_pe`/`fcf_yield` are both absent — Phase B option (c) SHIPPED 2026-09-13, same day: `valuation_score()`'s `val_available` now requires at least one OBJECTIVE metric (Forward P/E or FCF Yield); analyst-only tickers WITHHOLD the valuation verdict (fabricated-neutral-50) instead of renormalising to 100% analyst opinion and reporting it available**) is actually earned — i.e. whether higher tiers produce better forward returns than lower ones. `analyst_intel.consensus_tier()` classifies a saved `consensus_rating` into all five tiers (matching the leading label only, same parenthetical-tally trap `consensus_side()` already guards against); `analyst_intel.ladder_performance()` reports `n`, avg `ret_pct`, and % positive per tier, gated on the same `ANALYST_CALIBRATION_MIN_CASES` floor as Block E. **Load-bearing design choice:** unlike Block E, this NEVER reads `directional_hit` — that field treats every non-bullish rating as pseudo-bearish (a Hold "hits" when the stock falls), so comparing tiers on it would compare "did Buy rise" against "did Hold fall," two different questions. It measures `ret_pct`, the same signed quantity for every tier. **First live measurement (2026-09-12):** the same 442-row Scorecard population showed 48% directional accuracy overall (95% CI ≈43.3–52.7% — no measurable directional edge, not "analysts are wrong"; the 48% is against a raw-return-vs-zero benchmark in a presumably bullish-skewed, drifting-up sample, so it is arguably worse than it reads). **First live reading of the ladder itself (2026-09-13):** Strong Buy n=395/45%/+1.8%, Buy n=0 (investigated and confirmed a genuine data-pattern fact — a single-firm article can only mathematically produce Strong Buy/Hold/Sell, never Buy/Mixed — not a bug), Hold n=38/53%/−0.8%, Sell n=22/64%/+4.2%: the return ordering is inverted at the extremes on real samples, sharper than the flat 48% alone. **SPY-relative alpha added 2026-09-13** — `ladder_performance()` gained an optional `spy_close_by_date` parameter; each tier now also reports `n_alpha`/`avg_alpha_pct`/`alpha_verdict_shown` (own independent floor, since a row's window can fall outside the fetched SPY history even when its raw `ret_pct` is known), rendered as the tile's `st.metric` delta. SPY history is fetched ONCE via the existing `_cached_spy("2y")` (matching Recommendations History's own `_rh_spy_by_date` pattern, `app.py` ~28686) rather than per-row, and 2y (not 6mo/1y) because saved `analyst_coverage` article dates can run over a year old. Full reasoning, the Buy=0 verification chain, and the coverage-asymmetry finding (PT upside duplicates yfinance's free `targetMeanPrice` fallback; consensus rating does not, because yfinance's `recommendationMean` is fetched every load and consumed by nothing): `docs/plans/analyst-weight-audit.md` §8a/§8b.
The two new columns are: `price_at_article_date` (populated at save-time via `_resolve_price_at_save()` in app.py, or backfilled by `scripts/backfill_analyst_prices.py` from yfinance) and `composite_score_at_save` (engine score at save, NULL for non-held tickers; feeds Block E above). Both added 2026-07-22. Rows with `no_anchor` status (missing price_at_article_date) now show a per-row "🔄 Fetch" button on the Research Scorecard tab (calls `analyst_intel.fetch_anchor_price()` live with yfinance→FMP failover, then saves via `db.update_analyst_coverage_price()`) instead of only being fixable via the periodic batch backfill.

### 6.16 `sector_cache` table

```sql
CREATE TABLE sector_cache (
    ticker     TEXT PRIMARY KEY,
    sector     TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

**Last-known sector fallback (data-resilience).** A held position's sector resolves as curated `TICKER_SECTORS` → provider `.info` sector → `UNCLASSIFIED_SECTOR` ("Other") (`portfolio.resolve_sector`), and `.info` is the ONLY live sector source. On Yahoo's recurring sparse-`.info` days the sector drops to `""`, so every **unmapped** holding collapses to "Other" — which the 35% sector gate **excludes** (`daily_briefing._breached_sectors`), silently exempting those positions from concentration gating. Since sector is near-static, `bundle_loader` now **write-throughs** a good live `.info` sector (`db.save_sector_cache`) and **falls back** to the last-known cached value (`db.load_sector_cache`) when the live fetch is empty, before the "Other" catch-all — so classification (and the gate) survive a thin-`.info` day. `save_sector_cache` is **system data → NOT read-only-viewer-gated** (mirrors `save_fundamentals_cache`). **Scoring is deliberately NOT switched to the cached sector** (`_sector_for_scoring` stays on raw `.info`) so a resilience fix can't silently move composite/fundamental scores. Optional — inert until the DDL is applied (load/save no-op; behaviour degrades to the prior "Other" fallback). RLS: `FOR ALL TO service_role`.

---

### 6.17 `api_quota_log` table

```sql
CREATE TABLE api_quota_log (
    provider   TEXT    NOT NULL,
    log_date   DATE    NOT NULL DEFAULT CURRENT_DATE,
    call_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (provider, log_date)
);
ALTER TABLE api_quota_log ENABLE ROW LEVEL SECURITY;
CREATE POLICY "service_role_all_api_quota_log" ON api_quota_log FOR ALL TO service_role USING (true);

CREATE OR REPLACE FUNCTION public.increment_api_quota(p_provider TEXT)
RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO public.api_quota_log (provider, log_date, call_count)
        VALUES (p_provider, CURRENT_DATE, 1)
    ON CONFLICT (provider, log_date)
    DO UPDATE SET call_count = public.api_quota_log.call_count + 1;
END;
$$;
```

**FMP daily call counter (rate-limit-resilience Phase 3).** `db.increment_daily_quota("fmp")` fires after each FMP request, successful or not (via `fmp_provider`). `db.get_daily_quota("fmp")` returns today's count; `api_health.get_fmp_daily_quota()` caches the read (5-min TTL) so the orchestrator hot-path never issues a per-call DB query. When count ≥ `FMP_DAILY_SOFT_CAP` (220), `orchestrator._apply_fmp_soft_cap` drops FMP, both in `_providers_for()` (falls through to the full list if all are suppressed; reachable only if FMP returns to `DATA_PROVIDER_ORDER`) and in the sparse-`.info` refill (no fall-through). The earnings-calendar call doesn't check it. The Data Health chip shows **"today: N/250"** with a ⚠️ prefix at or above the soft-cap. **DDL applied in Supabase (2026-07-10) — feature is active.** RLS: `FOR ALL TO service_role`.

### 6.18 `earnings_context` table

```sql
CREATE TABLE earnings_context (
    ticker                     TEXT NOT NULL,
    article_date               DATE NOT NULL,
    company                    TEXT,
    earnings_date              TEXT,                    -- YYYY-MM-DD string (day-of-week refs resolved by the extractor)
    earnings_time              TEXT,                     -- pre_market / post_market / intraday / unknown
    beat_rate_pct              NUMERIC,                  -- Bespoke-style historical beat rate, explicit phrasing only
    recent_reaction_direction  TEXT,                     -- bullish / bearish / mixed / unknown
    recent_reaction_summary    TEXT,
    consensus_growth_pct       NUMERIC,
    what_to_watch_cnbc         TEXT,
    article_source             TEXT DEFAULT 'cnbc_pro',
    created_at                 TIMESTAMPTZ DEFAULT now(),
    PRIMARY KEY (ticker, article_date)
);
```

**Pre-Earnings Playbook CNBC context (F-174).** Column list verified against `db.save_earnings_context`/`load_earnings_context` and the `app.py` write payload — not transcribed from a migration file (none is checked into the repo; DDL is applied ad hoc in Supabase, same as the project's other optional tables). Bulk-upserted via `db.save_earnings_context()` on conflict `(ticker, article_date)`; read by `db.load_earnings_context()` / `load_earnings_context_batch()` (most recent row per ticker within `max_age_days`, default 30). Feeds `earnings_advisor.build_earnings_playbook()`'s optional `earnings_context` param, which threads `beat_rate_pct`/`recent_reaction_direction` into `_recommend()` (F-174). DDL applied 2026-07-13 — active. RLS: `FOR ALL TO service_role` (CLAUDE.md hard rule #2).

### 6.19 `earnings_results` table

```sql
CREATE TABLE earnings_results (
    ticker              TEXT NOT NULL,
    report_date         TEXT NOT NULL,                  -- YYYY-MM-DD, user-set (UI defaults to today)
    actual_eps          NUMERIC,
    estimated_eps       NUMERIC,
    eps_beat            BOOLEAN,
    eps_surprise_pct    NUMERIC,
    actual_revenue      NUMERIC,                          -- read defensively by the F-1 checkpoint; not populated by the current Finnhub UI path
    estimated_revenue   NUMERIC,                          -- ditto
    rev_beat            BOOLEAN,                           -- ditto — Finnhub's free tier has no revenue data
    guidance_direction  TEXT,                              -- raised / maintained / lowered / withdrawn (user-set manually)
    key_narrative       TEXT,
    article_source      TEXT,                              -- 'finnhub_auto' (current UI path) or an LLM-paste source
    created_at          TIMESTAMPTZ DEFAULT now(),
    PRIMARY KEY (ticker, report_date)
);
```

**Post-earnings results (F-175) / F-1 checkpoint input (F-176).** Column list verified against `db.save_earnings_results`/`load_earnings_result`, the `app.py` write payload, and `thesis_advisor.generate_earnings_thesis_update`'s reads (`r.get("rev_beat")` etc.) — not transcribed from a migration file (none checked into the repo). Bulk-upserted via `db.save_earnings_results()` on conflict `(ticker, report_date)`; read by `db.load_earnings_result()` (most recent row per ticker within `lookback_days` — 90 from the capture UI, 14 from the F-1 checkpoint gate). The live UI path (`earnings_intel.fetch_recent_results()`, Finnhub, F-175) never populates `actual_revenue`/`estimated_revenue`/`rev_beat` — those exist in the row schema for the dormant LLM paste extractor (`extract_results()`), which is not wired to any UI, so today this table only ever receives EPS-level data. DDL applied 2026-07-13 — active. RLS: `FOR ALL TO service_role`.

### 6.20 `sentiment_history` table

```sql
CREATE TABLE IF NOT EXISTS sentiment_history (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ticker         TEXT    NOT NULL,
    snap_date      DATE    NOT NULL,
    vader_compound FLOAT,
    vader_score    FLOAT,
    headline_count INT,
    bullish_pct    FLOAT,
    bearish_pct    FLOAT,
    buzz_score     FLOAT,
    company_score  FLOAT,
    vs_sector_pp   FLOAT,
    source         TEXT DEFAULT 'cron',
    created_at     TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT sentiment_history_uniq UNIQUE(ticker, snap_date)
);
CREATE INDEX IF NOT EXISTS sentiment_history_ticker_date_idx
    ON sentiment_history (ticker, snap_date DESC);

ALTER TABLE sentiment_history ENABLE ROW LEVEL SECURITY;
CREATE POLICY "service_role_all_sentiment_history" ON sentiment_history
    FOR ALL TO service_role USING (true) WITH CHECK (true);
```

**Daily sentiment time-series for Tier 3 sentiment-vs-price-move analysis (F-179).** One row per (ticker, trading day). `vader_compound`/`vader_score` come from Pipeline A (VADER on yfinance/FMP headlines, same source as the composite score's 10% sentiment weight); `bullish_pct`/`bearish_pct`/`buzz_score`/`company_score`/`vs_sector_pp` come from Pipeline B (Finnhub `/stock/news-sentiment`, pre-aggregated ratios). Written by the EOD cron (`cron_runner._run_eod`) immediately after `save_daily_snapshot` — VADER values from `held_data` bundle + one Finnhub call per held ticker (no call since 2026-10-27: `FINNHUB_NEWS_SENTIMENT_ENABLED = False`, so the Pipeline B columns are written NULL). Since 2026-10-14 `vader_compound`/`vader_score` are NULL when the bundle had no scored headlines (`util.sentiment_value_or_none`) — before that, a no-headline day was stored as a measured neutral 0.0 / 50.0 (170 rows, removed by `docs/sql/impossible-states-cleanup.sql`) — so a row can carry Finnhub fields with NULL VADER, and a day with neither writes nothing. Upserts on `(ticker, snap_date)`; last writer wins intraday. At least one of `vader_compound`/`bullish_pct` must be non-None (validated in `db.save_sentiment_snapshot`). Covers held tickers only (the cron's `_build_context` universe). **Ships inert until the DDL is applied** — `db.save_sentiment_snapshot` degrades silently (returns False). RLS: `FOR ALL TO service_role` — **gap found + closed 2026-07-21**: the original DDL applied to Supabase only ran the `CREATE TABLE`/`CREATE INDEX` statements above (the RLS lines weren't yet inline in this fence, unlike §6.17's `api_quota_log`), so the table sat with RLS disabled in production until Supabase's security advisor flagged it; the fence above now carries the RLS statements inline so a future copy-paste can't skip them again.

**New columns added to `recommendations` (§6.12) as part of F-179:**

```sql
ALTER TABLE recommendations
    ADD COLUMN IF NOT EXISTS s_score  FLOAT,
    ADD COLUMN IF NOT EXISTS avg_sent FLOAT;
```

`s_score` = the VADER sentiment score (0–100) at the time the rec was surfaced (what the composite's 10% sentiment pillar was built from). `avg_sent` = the raw VADER compound score (−1 to 1). Both are nullable — old rows have NULL; the upsert `ignore_duplicates=True` means a same-day re-surface leaves the first-seen row (and its stored `s_score`) untouched. Written by `db.save_recommendations` from the `app.py` rec-log path; sourced from `_grow_composites` (scanner bundles) and `_last_held_data` (held position bundles) session caches via `_s_score_for`/`_avg_sent_for` helpers. **Ships inert until the DDL is applied** — the extra dict keys pass through to `null` on the existing upsert, but the DB will reject them until the `ALTER TABLE` is run. RLS: `FOR ALL TO service_role`.

### 6.21 `exit_signals` table

```sql
CREATE TABLE IF NOT EXISTS exit_signals (
    id               BIGINT PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
    ticker           TEXT NOT NULL,
    signal_date      DATE NOT NULL,
    signal_type      TEXT NOT NULL,
    composite_score  NUMERIC,
    price_at_signal  NUMERIC,
    dd_from_peak_pct NUMERIC,
    pnl_pct          NUMERIC,
    below_ma_count   INT,
    rel_strength     NUMERIC,
    surfaced_at      TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT exit_signals_unique UNIQUE (ticker, signal_date, signal_type)
);

ALTER TABLE exit_signals ENABLE ROW LEVEL SECURITY;
CREATE POLICY "service_role_all_exit_signals" ON exit_signals
    FOR ALL TO service_role USING (true) WITH CHECK (true);
```

**Forward capture of every WATCH/TRIM/EXIT/RISK_OFF signal per (ticker, day)** — the prerequisite for the exit-side Behavioral Fingerprint (Concept A v2, `docs/plans/exit-signal-capture.md`; Phase 1 shipped 2026-07-18, commit `f86147d`). `signal_type` ∈ `WATCH`/`TRIM`/`EXIT`/`RISK_OFF`, sourced from `exit_advisor.classify_deterioration_tier()` and `exit_advisor.assess_risk_off_derisk()`. `composite_score` is enriched from `port_df["Score"]` at the capture site (not present on the assess_holding/risk_off dicts themselves) — null for RISK_OFF where a field doesn't apply (e.g. `dd_from_peak_pct`/`below_ma_count`/`rel_strength` on a risk_off row). Written from **two** independent paths as of 2026-07-21: (1) `app.py`'s Home MISS-path build (`app.py:4137-4199`, the original Phase 1 capture — interactive sessions only), and (2) `cron_runner._run_premarket()` (added 2026-07-21, closing Phase 1's own deferred "cron capture" scope item) via `headless_alert_engine.compute_protective_alerts()`'s additive `all_deterioration_signals`/`risk_off_signals` return keys — so signal history is now captured daily regardless of whether the app is opened. Idempotent upsert on `(ticker, signal_date, signal_type)` via `db.save_exit_signals_batch()` — safe for row-dedup, but a plain upsert alone is NOT safe for value-completeness: a same-day write missing a nullable column (e.g. `price_at_signal`) would silently NULL out a value the other path had already captured. **Fixed 2026-08-05:** `save_exit_signals_batch()` now does a coalesce-on-write merge before upserting — it reads any existing row for the incoming batch's keys and fills an incoming `None` from the existing non-null value per nullable column (`price_at_signal`, `dd_from_peak_pct`, `pnl_pct`, `below_ma_count`, `rel_strength`, `composite_score`); a genuine non-null new value still overwrites (last-non-null-wins). This closed a real bug where the interactive app's capture path (`app.py`) had never carried `price`/`dd_from_peak_pct`/`below_ma_count`/`rel_strength` forward from `exit_advisor.py`'s deterioration dicts into the `act_today`/`review_list` item shape (so every app-path EXIT/TRIM/WATCH write had `price_at_signal = NULL`), which could then clobber a good price the cron path had captured earlier the same day. Also fixed: `assess_risk_off_derisk()` never exposed its already-computed per-contributor price at all (RISK_OFF rows were NULL on both paths). **The fix is forward-only — existing historical NULL rows are not backfilled**, matching the same permanent-gap precedent as the `buy_candidate`/`price_at_surface` history (see F-160 note above). Read via `db.load_exit_signals(days_back=365)`. RLS: `FOR ALL TO service_role`.

**Risk-off rows written since 2026-12-22 (history cutoff, DoD #8):** from RiskOffRepeatsAfterLog C1 (`5ed4da68`) a name whose risk-off trim the day's sales cover writes no RISK_OFF row that day; from C2 (RiskOffCompoundsAcrossSessions, F-362b) a name whose next risk-off trim is held writes none on held sessions. The same cutoff applies to `exit_tier_sightings.risk_off` (§6.21a): a done or held name records `false` ("not named"), not "named but held". A risk-off outcome readout that counts RISK_OFF days must start its window at 2026-12-22 or treat later gaps as held, not as "not risk-off". C2 also reads these rows: a RISK_OFF row dated a sale's session or the session before marks that sale as the start of a risk-off trim.

**Deterioration TRIM rows written since 2026-12-22 (history cutoff, DoD #8):** from FixedPctTrimRepeatsAfterLog C1 (`b81b8fcd`, F-365) a name whose deterioration TRIM the day's sales cover gets no Act Today card, so the app.py capture writes no `exit_signals` TRIM row for it that day (a row written by an earlier build that day stays). `exit_tier_sightings` reads the deterioration tier directly and is unaffected. Decide before C2 (register FixedTrimFollowedNoHistoryRow).

**Deterioration TRIM rows on held days (FixedPctTrimRepeatsAfterLog C2, `98c5ea57`, F-367; option (c) "the tier is the record"; closes FixedTrimFollowedNoHistoryRow):** a name whose deterioration trim is covered or held by earlier sales still gets its `exit_signals` TRIM row and its exit-advisor judgment opinion, from the Brief list `fixed_trim_tier_rows` (the deterioration read's price, drawdown from peak, P&L, below-MA count and relative strength) through `exit_signal_capture.covered_trim_payloads`; the card loops run first and the covered loops skip a name already written. So from C2 a TRIM row means "the deterioration tier read TRIM", not "the app asked for a sale that day"; a reader that counts TRIM rows as calls surfaced counts held days too (register FixedTrimHeldRowsReadAsCalls). No DDL.

**R6 C1 (`cfbfbf3d`, 2026-12-10): unmeasured and saved-copy values.** `rel_strength` is NULL when it couldn't be measured (the S&P 500 read failed or was short, or the name has 20 closes or fewer). Earlier rows store 0.0 in those cases, so a 0.0 written before this commit may mean "not measured". The deterioration tier is unchanged: the classifier still gets 0.0, so a missing RS never fires an action tier. A row computed from a saved price copy (cron: names in `protective_coverage.cached_tickers`; app: bundles with `stale_as_of` set) stores NULL in the five `exit_signal_capture.PRICE_DERIVED_FIELDS` (`price_at_signal`, `dd_from_peak_pct`, `pnl_pct`, `below_ma_count`, `rel_strength`) and keeps `signal_type` and `composite_score`, which exit velocity and the protective readers use. The track record anchors on the earliest priced row, and the save's coalesce fills a NULL from a live same-day row. Forward-only, no backfill.

### 6.21a `exit_tier_sightings` table

DDL: `docs/sql/exit-tier-sightings.sql` (applied by the owner 2026-12-10). Capture-only (R6 C2, ExitSignalFlicker step 1; plan `docs/plans/r6-history-rows.md`); nothing reads it yet.

**One row per held ticker per build** of the deterioration check, so the question "did this name's tier flip within a session?" is answerable from history. `exit_signals` (§6.21) keeps one row per `(ticker, signal_date, signal_type)`, so it cannot show a tier going away (an 08:14 EXIT that is gone by 09:48), a direction change (TRIM then EXIT the same day) or a build with no tier. This table can, because every build writes a row for every held name.

Columns: `seen_at` (TIMESTAMPTZ, the build clock: the Brief's own `now_et`, or the cron run's clock, never a render or save-time clock), `session_date` (the ET date of `seen_at`), `phase` (`session_phase.phase(seen_at)`: `pre_open` / `open` / `after_close`), `price_session` (the session the prices belong to; a `pre_open` build's is the previous session), `source` (`app` / `cron_premarket` / `cron_scan`), `ticker`, `assessed`, `tier` (`WATCH` / `TRIM` / `EXIT` or NULL), `risk_off` (three values: `true` = the name carries a kept risk-off trim; `false` = the de-risk check ran and did not name it, including when nothing was armed; NULL = the de-risk check could not run that build, OR it ran on an armed day but this name was not ranked for the trim because its beta is unmeasured (the names behind the Brief's "not ranked for today's de-risk trim" caption, `exit_signal_capture.unranked_tickers`; the same set in the engine from `young_coverage`), so "not named" is not claimed. Checked = the Brief's `risk_off_unchecked` is None (and, on an armed day, the unranked set could be read), or the engine's `risk_off_error` is None, its `risk_off_unchecked` is not a dict (and the same unranked-set condition holds). When the unranked set can't be read (or the engine's young-coverage read raised), every name reads NULL, including a name that does carry a kept trim: an honest unknown is chosen over a partly-known row. `price_cached` is `stale_as_of is not None`, never truthiness. The Brief builds the inputs inside a try, so a fault there leaves the key None and never takes the Brief down. NOT NULL was dropped by the A1b ALTER in the DDL file), `price`, `price_cached` (the bundle was a saved copy, `stale_as_of`), `dd_from_peak_pct` (NULL when the name has no tier), `basis` (`full` / `depth_only`, the build's `deterioration_basis`). Unique on `(source, ticker, seen_at)`; the tier and source columns carry CHECK constraints.

**`assessed`:** `false` = the check withheld or could not read the name (split-flagged, or `exit_advisor.assessable(df, price)` is False: no Close series, no usable price, no trend-MA column or a NaN MA reading), so a NULL `tier` is NOT "cleared". `true` with a NULL `tier` = assessed and no tier fired (a tier going away is this explicit row). The `peak <= 0` guard inside `assess_holding` needs non-positive closes and is not part of `assessable`, so such a name reads `assessed = true`.

**Writers.** Pure helpers in `exit_signal_capture` (`sighting_inputs` / `sighting_rows` / `sighting_signature` / `app_save_plan`), saved by `db.save_exit_tier_sightings(rows) -> bool` (upsert on `source,ticker,seen_at` with `ignore_duplicates`, so a replayed build adds nothing; read-only or no DB returns False; never raises; no insert fallback). (1) **App:** `build_daily_briefing` carries the additive result key `exit_sighting_inputs` (built from `deterioration`, the split-flagged set, the kept risk-off trim tickers and `deterioration_basis`, stamped with `now_et`); `app.py` saves it beside the `exit_signals` capture on a Home MISS-path build when the Brief is online, the viewer is not read-only and `sighting_signature(rows)` (the sorted `(ticker, tier, risk_off, assessed)` tuple) differs from the private session key `_exit_sighting_last_sig` (`{(session_date, "app"): signature}`, set only after a True save; a write throttle, not a coordination cache, so it is not in `coord_freshness`). The first build of a session writes, A to B to A writes three times, an unchanged tier map writes nothing, and a new ET date starts a new key. (2) **Cron:** `compute_protective_alerts` publishes `exit_sighting_inputs` from its own deterioration list, split-flagged set, risk-off alert tickers, `deterioration_basis` and the run clock; the premarket lane saves it as `cron_premarket` and the 09:45 / 10:45 scan lane's protective re-check (`_box_payload`) as `cron_scan`. The scan lane computes that re-check once per run before the send decision, so it captures on every scan run, not only on a morning-email day (the exit box reads the same payload). When the deterioration check raised, the key is None (never all-NULL tiers) and nothing is saved.

**Not a failure.** A weekend or NYSE holiday build (`closed_day` / `unknown` phase) writes no rows. A missing table, a failed write or a skipped save only logs (`cron_runner._capture_exit_sightings`); it never changes a lane's exit code, heartbeat or failure email, and never blocks the Brief. Registered in `system_health._INVENTORY` (existence-only, written by the cron lanes and by the app).

**Capture-window rule (no version column).** The owner's 2026-12-09 rule "no tier change until read" holds the deterioration tier rule fixed for the whole capture window, so the table carries no version column. Any deterioration-constant change during the window must be named in `docs/plans/r6-history-rows.md`.

### 6.22 `daily_regime` table

```sql
CREATE TABLE IF NOT EXISTS daily_regime (
    regime_date  DATE PRIMARY KEY,
    regime       TEXT NOT NULL,
    label        TEXT,
    confidence   INT,
    fed_trend    TEXT,
    cpi_yoy      NUMERIC,
    source       TEXT,
    created_at   TIMESTAMPTZ DEFAULT NOW()
);

ALTER TABLE daily_regime ENABLE ROW LEVEL SECURITY;
CREATE POLICY "service_role_all_daily_regime" ON daily_regime
    FOR ALL TO service_role USING (true) WITH CHECK (true);
```

**Daily persistence of the detected macro regime** (added 2026-07-21) — one row per calendar day, portfolio-independent. `regime`/`label`/`confidence`/`fed_trend`/`cpi_yoy`/`source` mirror the return shape of `macro_calendar.detect_macro_regime()` (regime id ∈ `rate_cut`/`inflation_fight`/`recession_fear`/`stagflation_risk`/`neutral`). Closes the gap Concept D's regime-conditional targets (F-188) explicitly deferred — "no Home 'regime changed' annotation (would need day-over-day regime persistence that doesn't exist)" — though **no consuming UI exists yet**; this is the persistence prerequisite only, same pattern as `exit_signals` Phase 1 vs Phase 2. Written by `cron_runner._run_eod()` once/day (alongside `daily_snapshots`/`sentiment_history`), calling `detect_macro_regime(os.environ.get("FRED_API_KEY") or None)` — degrades to the neutral fallback (`source="fallback"`) when no FRED key is configured, never fabricates a regime. Upserts on `regime_date` via `db.save_daily_regime()`; read via `db.load_daily_regime(days_back=90)`. **Ships inert until the DDL is applied** — degrades silently (`save_daily_regime` returns False). RLS: `FOR ALL TO service_role`. Not read from `st.session_state`'s ephemeral per-browser-session regime cache (`_macro_regime_{date}_{bool(fred_key)}`, used by Risk Analysis/Economic Calendar/Pre-Market Stance) — a separate, independent write path.

**CPI history caveat (CpiYoyGap, owner U3, 2026-11-16):** `daily_regime.cpi_yoy` rows written from 2025-12 until the 2026-11-16 fix are 13-month changes (FRED CPIAUCNS has no 2025-10 value and the old code compared by position); rows from the fix until the 2026-12-10 CPI print hold the September 2026 true 12-month change (3.74), the regime's labelled fallback. No column records the month (no reader of this table today; a new column would have needed DDL before code). A future reader must not treat those rows as true October figures.

### 6.23 `analyst_target_snapshots` table

```sql
CREATE TABLE IF NOT EXISTS analyst_target_snapshots (
    id             BIGINT PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
    ticker         TEXT NOT NULL,
    snapshot_date  DATE NOT NULL,
    target_mean    NUMERIC,
    num_analysts   INT,
    info_source    TEXT,
    captured_at    TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT analyst_target_snapshots_unique UNIQUE (ticker, snapshot_date)
);

ALTER TABLE analyst_target_snapshots ENABLE ROW LEVEL SECURITY;
CREATE POLICY "service_role_all_analyst_target_snapshots" ON analyst_target_snapshots
    FOR ALL TO service_role USING (true) WITH CHECK (true);
```

**Log-only daily snapshot of each held ticker's analyst consensus price target** (added 2026-07-21) — one row per (ticker, day), prerequisite for a future day-over-day "consensus target dropped X%" comparison. Motivated by a real gap found in a 2026-07-21 retrospective: the existing `"revisions"` alert (`portfolio.py:472-492`, fed by yfinance's `upgrades_downgrades`) only counts rating-ACTION changes (`up`/`down`/`init`/`main`/`reit`) — a firm that keeps its rating and just cuts the price target logs as `main`/`reit`, never as a `down`, so it's structurally invisible to that alert regardless of magnitude. `target_mean`/`num_analysts` mirror `financials["analyst_target"]`/`financials["num_analyst_opinions"]` (`data.py:227,233` — already fetched on every load, zero extra API cost). `info_source` records which provider supplied `.info` when the primary was backfilled (`orchestrator.py:187`, `None` implies yfinance was sufficient) — future comparison logic should treat a delta that coincides with a source change as suspect (yfinance and FMP compute consensus differently). Rows are **skipped entirely** (not written with a stale flag) when the bundle's `stale_as_of` is set, so persisted history never mixes in a stale `bundle_cache` fallback value. Written by `cron_runner._run_premarket()` (via `headless_alert_engine.compute_protective_alerts()`'s additive `analyst_target_snapshots` return key, reusing the bundles already loaded for the protective-alert checks — no new API cost) once/day, cron-only (deliberately not also written from the interactive app path — simpler single-path model, no historical gap to retrofit the way `exit_signals` had). Upserts on `(ticker, snapshot_date)` via `db.save_analyst_target_snapshots_batch()`; read via `db.load_analyst_target_snapshots(days_back=365)`. **Ships inert until the DDL is applied** — degrades silently. RLS: `FOR ALL TO service_role`. **Phase 1 is log-only: no alert, no new `constants.py` threshold, no gate** — the % consensus-target drop worth flagging is left uncalibrated until real snapshots accumulate; wiring an actual alert into the `"revisions"` category is a deferred Phase 2 that will need its own policy discussion + Opus review (touches `constants.py` + alert logic, unlike this pure-plumbing phase).

**Phase 2 SHIPPED 2026-07-31** — `stock_analyzer/analyst_targets.py::detect_pt_cut()` is a new pure-logic detector (no I/O), comparing the newest snapshot against the one `PT_TARGET_LOOKBACK_DAYS` (5) trading days back. A drop of `PT_TARGET_CUT_WARN_PCT` (-7%) or more fires a warning-level "revisions" alert in `portfolio.py::alerts()`; `PT_TARGET_CUT_DANGER_PCT` (-15%) or more fires danger — both independent of any rating action, closing the gap described above. **A warning-level cut is suppressed when the rating-change watch flag already fired for the same ticker; a danger-level cut always shows (U8 review, 2026-11-01)** (original suppression: Opus review, 2026-07-31) — both are bearish "revisions" reads on the same name, so a warning-level PT cut surfaces only when the rating flag did not fire (avoiding two stacked amber alerts for one ticker), while a danger-level cut is never hidden by the watch-only flag. Fewer than 6 distinct snapshot dates for a ticker ⇒ withheld (`direction=None`), never a fabricated flat/neutral read. **`info_source` suppression rule:** both rows' `info_source` `None` → trusted; both non-`None` and equal → trusted; both non-`None` and differ → suppressed (`source_switch_suppressed=True`, withheld); one `None`/one non-`None` → **trusted, not suppressed** (a deliberate judgment call — `info_source` is only ever `None` or `"fmp"` today, so a lone FMP-backfilled day shouldn't disqualify the comparison; FMP sources the same metric, it doesn't redefine it — revisit if a third provider makes this comparison genuinely ambiguous). The same detector also replaces the hardcoded `_rt_pt_pts = 7.0` inert placeholder referenced in §6.24 below, via `thesis_red_team.py::pt_points_from_signal()`. The Haiku counter-evidence prompt (`build_counter_evidence_inputs()`, §6.24) still deliberately excludes this signal — that exclusion's original justification ("it's still a placeholder") no longer strictly applies now that the value is real, but folding it into that already-hardened prompt is left as a separate follow-on decision, not done in this pass.

### 6.24 `thesis_erosion_cache` table

```sql
CREATE TABLE IF NOT EXISTS thesis_erosion_cache (
    ticker           TEXT        NOT NULL,
    score_date       TEXT        NOT NULL,
    erosion_score    NUMERIC     NOT NULL,
    erosion_label    TEXT        NOT NULL,
    counter_evidence JSONB,
    signals_snapshot JSONB       NOT NULL,
    created_at       TIMESTAMPTZ DEFAULT now(),
    PRIMARY KEY (ticker, score_date)
);

ALTER TABLE thesis_erosion_cache ENABLE ROW LEVEL SECURITY;
CREATE POLICY "service_role_all_thesis_erosion_cache" ON thesis_erosion_cache
    FOR ALL TO service_role USING (true) WITH CHECK (true);
```

**Daily adversarial erosion score per held ticker** (Thesis Red Team Agent, Phase 1 — shipped 2026-07-23). One row per `(ticker, score_date)` where `score_date` is the America/New_York ISO date (`_today_et()`). `erosion_score` (0–100) aggregates four signals: deterioration tier weight (from `exit_signals`, today's rows only), 20-session RS vs SPY (`exit_advisor.compute_relative_strength()`), 5-session composite delta (self-referential: `signals_snapshot["composite_today"]` read from the 5-sessions-back row of this same table — inert for the first 5 trading days), and analyst PT revision direction (`analyst_target_snapshots`, real as of F-169 Phase 2 — see §6.23 — via `thesis_red_team.py::pt_points_from_signal()`; still falls back to the inert 7.0=flat reading for any ticker without enough snapshot history yet). `erosion_label` ∈ {`Intact`, `Softening`, `Eroding`, `Breaking`}. `signals_snapshot` MUST include `composite_today` (the day's live composite score) so future rows can look back for the 5-session delta.

**`counter_evidence` — Phase 2, shipped 2026-07-27.** Populated with `[{claim, severity, signal_basis}]` (0–3 items) whenever `erosion_score >= THESIS_EROSION_HAIKU_MIN` (30) **and** a `user_thesis` is on record for that ticker, via `stock_analyzer/thesis_red_team.py::generate_counter_evidence()`. **UI-labelled "Counter-evidence," deliberately not "Bear case"** — that term is reserved for §6.25's `debate_cache.bear_case_score` below, a distinct mechanism (a numeric debate-strength score, not a claims list), and the two surfaces sit near each other on Act Today cards. An empty list `[]` is a valid, cacheable "no grounded counter-evidence found today" result — **distinct from `null`**, which means either the trigger never fired (score below threshold, or no thesis) or the Haiku call itself failed; callers must test `is not None`, never truthiness. The prompt (`build_counter_evidence_inputs()`) deliberately excludes the erosion score/label and the PT-revision component — originally because both could carry synthetic weight from the then-hardcoded PT placeholder that would otherwise be cited as if real; the PT signal is now a real read (F-169 Phase 2, §6.23) but the exclusion is left in place as a separate, not-yet-made decision rather than folded in silently. Only primitive, individually-real signals (tier, RS vs SPY, composite delta, price/entry/age) reach the prompt, each coerced through a `math.isfinite()` check first (a `None`/`NaN`/`inf`-producing upstream failure must never surface as a grounded-looking citation). Also feeds the **Pre-Mortem loop**: `trades.premortem_commitment` (F-187), read from the same most-recent-BUY-with-a-thesis row as `user_thesis`, is passed as additional context and the model is instructed to quote it back when current evidence supports it. Second surface: a read-only expander on 🏠 Home's Act Today deterioration cards (`_render_act_card`) — a pure cache read, triggers no compute. 6 Opus design-review rounds (`docs/plans/thesis-red-team-phase2.md`).

Written by `db.save_thesis_erosion_cache()` (upsert, best-effort); read by `db.load_thesis_erosion_cache(ticker, score_date)`. **`_READONLY`-GATED as of 2026-08-28** (`bd42aa3`) — this doc previously said "System cache — not `_READONLY`-gated", a classification that propagated across four tables by cross-citation. It was wrong for all four: each write pays for a model call and persists model-authored PROSE the owner reads as content, which is not the harmless auto-warmed-cache class the exemption described. The real cost guard is at the app.py call site (the Haiku call precedes the write, so a write-layer no-op alone would re-bill on every rerun); the db-layer guard is defence-in-depth. Compute is gated on `is_trading_day()` to prevent weekend rows from corrupting the cross-day delta. RLS: `FOR ALL TO service_role`.

### 6.25 `debate_cache` table

```sql
CREATE TABLE IF NOT EXISTS debate_cache (
    ticker          TEXT        NOT NULL,
    debate_type     TEXT        NOT NULL,
    debate_date     TEXT        NOT NULL,
    verdict         TEXT,
    key_dispute     TEXT,
    bull_case_score NUMERIC,
    bear_case_score NUMERIC,
    grounded        BOOLEAN,
    transcript      JSONB       NOT NULL,
    corpus_snapshot JSONB       NOT NULL,
    created_at      TIMESTAMPTZ DEFAULT now(),
    PRIMARY KEY (ticker, debate_type, debate_date)
);

ALTER TABLE debate_cache ENABLE ROW LEVEL SECURITY;
CREATE POLICY "service_role_all_debate_cache" ON debate_cache
    FOR ALL TO service_role USING (true) WITH CHECK (true);
```

**Structured Bull vs Bear debate result per candidate** (Multi-Agent Debate Agent, Phase 1 — shipped 2026-07-23). One row per `(ticker, debate_type, debate_date)` where `debate_type` ∈ {`entry` (Phase 1, triggered from 📈 Grow Today), `exit` (Phase 2, "⚔️ Challenge This Exit" on deterioration cards — shipped 2026-07-24)} and `debate_date` is the America/New_York ISO date (`_today_et()`). `verdict` ∈ {`bull_wins`, `bear_wins`, `contested`} — `bull_wins`/`bear_wins` require the Judge's `bull_case_score`/`bear_case_score` gap to reach `DEBATE_WIN_MARGIN` (20, module-level constant in `stock_analyzer/debate_agent.py` — a display classifier, not a `constants.py` policy threshold, since no gate or score is affected regardless of its value). `key_dispute` is the Judge's one-sentence summary of the specific claim Bull and Bear most disagree on (`null` if the two sides converged). `grounded` is `false` when the Judge assessed either side as arguing generically instead of citing the supplied evidence corpus. `transcript` is the ordered `[{round, agent, text}]` list from all 4 debate rounds (Bull open → Bear response → Bull rebuttal → Bear close); `corpus_snapshot` is the exact evidence dict both agents debated from (`build_entry_corpus()`/`build_exit_corpus()`), kept for auditability. Row is only written when `transcript` is non-empty — a failed run (no API key, a mid-debate Haiku failure) is never cached, so a transient failure can be retried immediately rather than showing a false "Contested" verdict for the rest of the day. Written by `db.save_debate_cache()` (upsert, best-effort); read by `db.load_debate_cache(ticker, debate_type, debate_date)` (single row, exact key) and `db.load_debate_verdicts(tickers)` (verdict-only, filtered to a ticker list — feeds D3 Signal Coherence). **`db.load_all_debates(limit=200)`** (Phase 3 — shipped 2026-07-27) returns every stored row across all tickers/types, most recent first (`debate_date` then `created_at` as a same-day tiebreak), excluding `corpus_snapshot`, for the 🧠 AI Insights "⚔️ Debate Log" browsable history tab. **`_READONLY`-GATED as of 2026-08-28** (`bd42aa3`) — this doc previously said "System cache — not `_READONLY`-gated", a classification that propagated across four tables by cross-citation. It was wrong for all four: each write pays for a model call and persists model-authored PROSE the owner reads as content, which is not the harmless auto-warmed-cache class the exemption described. RLS: `FOR ALL TO service_role`.

### 6.26 `structural_scan_cache` table

```sql
CREATE TABLE IF NOT EXISTS structural_scan_cache (
    scan_date            TEXT        NOT NULL,
    narrative            TEXT,
    blast_radius         JSONB       NOT NULL,
    cluster_snapshot     JSONB       NOT NULL,
    risk_budget_snapshot JSONB       NOT NULL,
    created_at           TIMESTAMPTZ DEFAULT now(),
    PRIMARY KEY (scan_date)
);

ALTER TABLE structural_scan_cache ENABLE ROW LEVEL SECURITY;
CREATE POLICY "service_role_all_structural_scan_cache" ON structural_scan_cache
    FOR ALL TO service_role USING (true) WITH CHECK (true);
```

**Daily portfolio-level structural narrative** (Structural Vulnerability Scanner, Phase 1 — shipped 2026-07-24). One row per `scan_date` (America/New_York ISO date via `_today_et()`) — this is a **portfolio-wide** synthesis, not per-ticker, unlike `thesis_erosion_cache`/`debate_cache`. `narrative` is the Haiku-generated 2-4 sentence structural explanation; `null` only if the Haiku call failed, but a failed/empty narrative is never written in the first place (the caller only calls `save_structural_scan_cache()` when the narrative call succeeded), so a `null` narrative should never actually appear in a saved row. `blast_radius` is `stock_analyzer.structural_scanner.blast_radius()`'s output at scan time (one dict per shocked ticker, the top-3 risk-budget contributors); `cluster_snapshot` is `portfolio_intelligence.correlation_clusters()`'s output; `risk_budget_snapshot` is the top-3 `risk_budget()` positions — all three kept for audit alongside the narrative they produced. Written by `db.save_structural_scan_cache()` (upsert, best-effort); read by `db.load_structural_scan_cache(scan_date)`. **Button-gated write, not auto-computed** — the tab's Blast Radius Map (pure Python) recomputes live every render, but the narrative only calls Haiku inside an explicit "🧬 Generate structural narrative" button click, because Streamlit executes every tab body on every page rerun regardless of which tab is selected — an auto-compute design would fire the LLM call far more than once/day. **`_READONLY`-GATED as of 2026-08-28** (`bd42aa3`) — this doc previously said "System cache — not `_READONLY`-gated", a classification that propagated across four tables by cross-citation. It was wrong for all four: each write pays for a model call and persists model-authored PROSE the owner reads as content, which is not the harmless auto-warmed-cache class the exemption described. RLS: `FOR ALL TO service_role`.

### 6.27 `price_xcheck_history` table

```sql
CREATE TABLE IF NOT EXISTS price_xcheck_history (
    ticker           TEXT        NOT NULL,
    check_date       TEXT        NOT NULL,
    primary_source   TEXT,
    validator_source TEXT,
    prev_gap_pct     NUMERIC,
    live_gap_pct     NUMERIC,
    ok               BOOLEAN     NOT NULL,
    created_at       TIMESTAMPTZ DEFAULT now(),
    primary_pc       NUMERIC,      -- since 2026-12-30 (ESDP O4 F10)
    other_pc         NUMERIC,      -- since 2026-12-30
    measured_at      TIMESTAMPTZ,  -- since 2026-12-30
    PRIMARY KEY (ticker, check_date)
);

ALTER TABLE price_xcheck_history ENABLE ROW LEVEL SECURITY;
CREATE POLICY "service_role_all_price_xcheck_history" ON price_xcheck_history
    FOR ALL TO service_role USING (true) WITH CHECK (true);
```

**Daily history of the already-shipped price cross-check** (Information Asymmetry
Detector, Phase 1 — shipped 2026-07-24; F-126). One row per `(ticker, check_date)`
where `check_date` is the America/New_York ISO date (`_today_et()`) — closes the one
gap in the pre-existing F-123 price cross-check (§4.0.4), which had zero history
before this table (a 5-minute `st.cache_data` TTL only). `primary_source`/
`validator_source`/`prev_gap_pct`/`live_gap_pct`/`ok` mirror
`orchestrator.crosscheck_batch()`'s per-ticker result fields exactly — no
recomputation, purely a persistence of an already-computed value. **Written from the
interactive Home page path only, day-deduped via `st.session_state`, NEVER from
`cron_runner.py`** — the premarket cron path does not call
`crosscheck_price`/`crosscheck_batch` today, so logging from cron would mean a
genuinely new per-ticker second-provider fetch every cron run; the interactive path
already pays for this computation every 5 minutes via `_cached_price_xcheck`. Enables
the F-126 "widened since `<date>`" banner annotation: `db.load_price_xcheck_history(
ticker, before_date, days_back=21)` returns the most recent row strictly before
`before_date` within a 21-day lookback, or `None` if no prior row exists (never
fabricates a baseline). `data.divergence_widened(today_gap_pct, prior_gap_pct,
min_widen_pp=1.0)` is the pure diff+threshold helper deciding whether to append the
annotation — `min_widen_pp` is a display-annotation default, not a `constants.py`
policy value, since it only decides whether a sentence is appended to an already-firing
banner. Written by `db.save_price_xcheck_history_batch()` (upsert on
`(ticker, check_date)`, best-effort; not `_READONLY`-gated (no model call; idempotent
upsert), so a read-only viewer's Home visit also writes the day's row); read by
`db.load_price_xcheck_history()`. RLS: `FOR ALL TO service_role`.

**Prior closes and the measurement stamp (since 2026-12-30, ESDP O4 F10 + Q2a;
`docs/sql/price-xcheck-history-prev-closes.sql`, owner-run):** each row also carries the
two sources' prior closes (`primary_pc` = Finnhub's `pc`, `other_pc` = the validator's)
and `measured_at` (the held batch's stamp, an aware ISO string; a naive or unparseable
stamp is stored as NULL), so a later read can tell which side lagged. The write mode is
decided by `xcheck_history_write.write_mode(measured_at, check_date)`: **overwrite** when
the stamp is in the OPEN session of `check_date`; **insert_if_absent** otherwise (after
the close, before the open, a closed day, or an undatable stamp: `upsert(...,
ignore_duplicates=True)`, so an evening read never replaces the day's in-session row);
**skip** when the stamp's ET date is not `check_date` (a cached evening read written after
midnight; the day flag is not set, so the first render after that cached read expires
writes a fresh row). A missing new
column (DDL not yet applied) strips the three fields and retries once, recording
`price_xcheck_history_newcols` once per process. The table is protected from data
maintenance (`data_maintenance._PROTECTED_TABLES`).

### 6.28 `regime_scenario_cache` table

```sql
CREATE TABLE IF NOT EXISTS regime_scenario_cache (
    scan_date             TEXT        NOT NULL,
    scenario_narrative    TEXT,
    indicator_watchlist   JSONB,
    blast_radius_snapshot JSONB       NOT NULL,
    regime_snapshot       JSONB       NOT NULL,
    cross_asset_snapshot  JSONB       NOT NULL,
    created_at            TIMESTAMPTZ DEFAULT now(),
    PRIMARY KEY (scan_date)
);

ALTER TABLE regime_scenario_cache ENABLE ROW LEVEL SECURITY;
CREATE POLICY "service_role_all_regime_scenario_cache" ON regime_scenario_cache
    FOR ALL TO service_role USING (true) WITH CHECK (true);
```

**Daily portfolio-level regime-aware adversarial scenario narrative** (Regime-Aware
Adversarial Stress Testing, Phase 1 — shipped 2026-07-24; F-200). One row per
`scan_date` (America/New_York ISO date via `_today_et()`) — portfolio-wide, not
per-ticker, same grain as `structural_scan_cache`. `scenario_narrative` is the
Haiku-generated 2-4 sentence compound-scenario explanation; a failed/empty narrative is
never written (the caller only calls `save_regime_scenario_cache()` when the call
succeeded). `indicator_watchlist` is a validated jsonb list of canonical signal
labels selected by the LLM from the regime detector's real `signals` list —
normalized-matched (`.strip().casefold()`), always the stored canonical label, never
the LLM's echoed text. `blast_radius_snapshot`/`regime_snapshot`/`cross_asset_snapshot`
are the exact evidence dicts used (`structural_scanner.blast_radius()`'s output,
`macro_calendar.detect_macro_regime()`'s return dict, `cross_asset.compute_cross_asset_signals()`'s
return dict), kept for audit — all three `NOT NULL` (a deliberate, safe divergence from
`structural_scan_cache`'s equivalent columns, since all three are always populated at
the single guarded call site). **Button-gated write, not auto-computed** — same
Streamlit execution-model reasoning as `structural_scan_cache`: the expander's body
runs every rerun regardless of visual state, so the Haiku call fires only inside an
explicit "🎯 Generate regime-aware scenario" button click. Written by
`db.save_regime_scenario_cache()` (upsert, best-effort); read by
`db.load_regime_scenario_cache(scan_date)`. **`_READONLY`-GATED as of 2026-08-28** (`bd42aa3`) — this previously read
"Deliberately NOT `_READONLY`-gated ... a recomputable analytical narrative, not
user-authored data". Recomputable is true but is not the criterion: the write is
paid, and the prose lands on the owner's own decision surfaces, so a viewer would
be authoring content the owner reads (the contrast this
passage used to draw — with `price_xcheck_history`, "which IS gated" — was itself
stale and is corrected here: that writer was deliberately UN-gated on 2026-07-29
as an audit Medium finding, so the reconciliation this text claimed rested on a
distinction that no longer existed. `price_xcheck_history` remains ungated and
correctly so — no model call, and the upsert is idempotent on `(ticker,
check_date)` — but it is an example of the exempt class, not a contrast to it).
RLS: `FOR ALL TO service_role`.

### 6.29 `judgment_opinions` table

```sql
CREATE TABLE IF NOT EXISTS judgment_opinions (
    id           BIGINT PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
    source       TEXT NOT NULL,
    dimension    TEXT NOT NULL,
    ticker       TEXT NOT NULL,   -- '_PORTFOLIO' sentinel for portfolio-wide opinions
    signal_date  DATE NOT NULL,
    signal       NUMERIC NOT NULL,
    label        TEXT,
    confidence   NUMERIC NOT NULL,
    as_of        TIMESTAMPTZ NOT NULL,
    is_live      BOOLEAN NOT NULL DEFAULT TRUE,
    evidence     TEXT,
    advisory     BOOLEAN NOT NULL DEFAULT FALSE,
    created_at   TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT judgment_opinions_unique UNIQUE (source, dimension, ticker, signal_date)
);

ALTER TABLE judgment_opinions ENABLE ROW LEVEL SECURITY;
CREATE POLICY "service_role_all_judgment_opinions" ON judgment_opinions
    FOR ALL TO service_role USING (true) WITH CHECK (true);
```

**Phase 0 (log-only instrumentation) of "The Judge"** — see
`docs/plans/judgment-layer.md` for the full design. This is the first table in a
multi-phase, Opus-design-reviewed plan (2026-08-03, Opus 4.8: FIX-FIRST → all
findings incorporated) for a future portfolio-level judgment layer that reconciles
every existing feature into one accountable daily posture. **Nothing reads this table
yet** — it exists purely so Phase 2's grading harness has witness history to read
once it's built. Ships inert until the DDL above is applied — degrades silently, same
convention as `analyst_target_snapshots`. **RLS gap found + closed 2026-08-04**: same
failure mode as `sentiment_history`'s 2026-07-21 incident below — the original DDL
applied to Supabase only ran the `CREATE TABLE` statement above (RLS wasn't yet inline
in this fence), so the table sat with RLS disabled in production until Supabase's
security advisor flagged it (`public.judgment_opinions` "RLS Disabled in Public"). The
fence now carries the RLS statements inline; the recurrence across 8 other table
sections triggered a repo-wide sweep the same day (§6.21–6.29) to close the class,
since fixing only this one instance a second time would leave the doc template broken
for the next table.

One row per `(source, dimension, ticker, signal_date)` — upserts on that key, so
repeated same-day Home renders are no-ops. `ticker` uses the sentinel `'_PORTFOLIO'`
(not `NULL`) for portfolio-wide opinions (`concentration`, `structural_risk`) so the
unique constraint dedupes reliably (Postgres `NULL` never equals `NULL`). `signal` is
normalized `-1..+1`; `dimension` is one of the ~10-dimension taxonomy in the plan doc
(`quality`, `momentum`, `thesis_integrity`, `position_health`, `concentration`,
`structural_risk`, `macro_regime`, `behavioral_fit`, `sentiment`, `leverage`, plus
advisory-only `tax`/`catalyst`). `is_live` preserves the codebase's `None`
(offline)-vs-`[]` (checked-clean) distinction at opinion grain — an opinion built from
stale/offline source data must carry `is_live=False`, not be silently omitted, so a
future Judge can degrade its confidence rather than reading absence as "all clear."

**Phase 0 witnesses wired** (5 core-set sources, chosen because they already emit
something close to an opinion — see the plan doc's Phase-0 core-set): `exit_advisor`
(`position_health`, from the existing exit-signal capture block), `composite_score` +
`scanner_momentum` + `verdict_reconciliation` (`quality`/`momentum`, from Grow Today's
`new_picks`), `fragility_gauge` (`structural_risk`, logged only at the fresh-compute
site, not the `_home_synth_cache`-hit re-publish), and `concentration_gate`
(`concentration` — a **real** worst single-name/sector breach check against
`SINGLE_NAME_CEILING`/`SECTOR_CEILING`, not a placeholder, since no persisted
concentration history existed before this table). Built by
`stock_analyzer.judgment_opinion.build_opinion()` (pure, no I/O) at each site; written
by `db.save_judgment_opinions_batch()` (best-effort, never raises — a capture failure
must never affect Home rendering); read by `db.load_judgment_opinions(days_back=365)`.
**`_READONLY`-gated** (`if _READONLY: return`) — consistent with
`exit_signals`/`analyst_target_snapshots` (interactive-app-path writers computed
during a real user's Home render, not a system cron), not the
`structural_scan_cache`/`debate_cache` exemption class. RLS: `FOR ALL TO service_role`.

**Phase 1 SHIPPED** (2026-08-03): the routing logic (protective-veto vs weighting vs
contradiction-audit, `stock_analyzer/judgment_synthesis.py`) and the read-only
"🧑‍⚖️ The Judge" nav page. **Phase 2 SHIPPED** (2026-08-03): the grading harness
(`stock_analyzer/judgment_grading.py`) — see §6.30 `judgment_grades`. **Not yet
built:** evidence-based weighting (Phase 3) and any override/gating authority
(Phase 4) — both gated behind their own Opus review per hard rule #4. This table
only logs; it decides nothing.

### 6.30 `judgment_grades` table

```sql
CREATE TABLE IF NOT EXISTS judgment_grades (
    id             BIGINT PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
    source         TEXT NOT NULL,
    dimension      TEXT NOT NULL,
    ticker         TEXT NOT NULL,   -- '_PORTFOLIO' sentinel, matches judgment_opinions
    signal_date    DATE NOT NULL,
    horizon_days   INT NOT NULL,
    opinion_signal NUMERIC NOT NULL,
    realized_pct   NUMERIC,
    correct        BOOLEAN,
    graded_at      TIMESTAMPTZ NOT NULL,
    created_at     TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT judgment_grades_unique UNIQUE (source, dimension, ticker, signal_date)
);

ALTER TABLE judgment_grades ENABLE ROW LEVEL SECURITY;
CREATE POLICY "service_role_all_judgment_grades" ON judgment_grades
    FOR ALL TO service_role USING (true) WITH CHECK (true);
```

**Phase 2 (grading harness) of "The Judge"** — see `docs/plans/judgment-layer.md`.
One row per graded `judgment_opinions` row (same natural key). Grades individual
WITNESSES against realized outcomes — never the Judge's aggregate posture, which
is deliberately never itself graded (Q2: "posture-correctness is a derived,
secondary read"). Two grading classes, dispatched by `stock_analyzer.
judgment_grading` on whether the opinion's `ticker` is `None` (portfolio-wide) or
a real ticker — not a hardcoded per-dimension set, so a future witness on either
grain grades correctly without touching the dispatcher:

- **`grade_ticker_opinion()`** — `quality`/`momentum`/`position_health`: forward
  alpha vs SPY, reusing `predictive_analytics.forward_alpha_at_horizon()` exactly
  (the same mechanism the Entry Timing tab already uses) — not a fresh
  reimplementation.
- **`grade_portfolio_opinion()`** — `concentration`/`structural_risk`:
  portfolio-wide forward alpha vs SPY, from a `daily_snapshots`-derived value
  series (`portfolio_value_series_from_snapshots()`, new aggregation — nothing
  else in the app turns per-ticker `daily_snapshots` rows into a portfolio-value
  time series today).

Both graders check the horizon's target date against `today` **before** any price
fetch, so "not matured yet" (returns `None` from the grader — no row written) is
never confused with "matured but the fetch failed" (`realized_pct`/`correct` are
`NULL` in a written row — a real data gap, not silently dropped). `correct` is a
simple sign-match between `realized_pct` and `opinion_signal` — magnitude-weighted
correctness is deferred to Phase 3. Per-dimension horizons and the shared
min-sample gate (`BEHAVIORAL_MIN_SAMPLE_N`, reused rather than a parallel
constant) are listed in §4.0.1's constants table under "Judgment layer."

**Trigger: manual "▶ Run grading" button on the Judge page** — not automatic on
every page load (would re-fetch price history on every visit) and not a cron job
(grading is cheap, on-demand price lookups, not an LLM call). Written by
`db.save_judgment_grades_batch()` (upsert on the same natural key as
`judgment_opinions`, best-effort, never raises); read by
`db.load_judgment_grades(days_back=365)`, rolled up by
`judgment_grading.track_record_summary()` into a per-(source, dimension) accuracy
display, always visible on the Judge page (not gated behind the button — reads
whatever's already graded). `_READONLY`-gated, same class as `judgment_opinions`.
RLS: `FOR ALL TO service_role`. **Nothing reads this table's history for
weighting yet** — Phase 3 is what would.

### 6.31 `model_predictions` table

```sql
CREATE TABLE IF NOT EXISTS model_predictions (
    id                 BIGINT PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
    model_name         TEXT NOT NULL,
    model_version      TEXT NOT NULL,
    scope              TEXT NOT NULL,           -- 'ticker' | 'portfolio'
    ticker             TEXT,                    -- 'PORTFOLIO' sentinel for scope='portfolio'
    made_at            TIMESTAMPTZ NOT NULL,
    horizon_days       INT NOT NULL,            -- trading days
    target_metric      TEXT NOT NULL,           -- e.g. 'realized_vol_20d_annualized'
    predicted_value    NUMERIC NOT NULL,
    predicted_low       NUMERIC,
    predicted_high      NUMERIC,
    baseline_value     NUMERIC NOT NULL,        -- naive-persistence baseline, logged at make-time
    regime_at_make     TEXT,
    features_snapshot  JSONB,
    realized_value     NUMERIC,                 -- written at maturation
    scored_at          TIMESTAMPTZ,
    abs_error          NUMERIC,
    baseline_abs_error NUMERIC,
    source             TEXT NOT NULL DEFAULT 'live',  -- 'live' | 'backfill'
    created_at         TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT model_predictions_unique UNIQUE (model_name, model_version, scope, ticker, made_at)
);

ALTER TABLE model_predictions ENABLE ROW LEVEL SECURITY;
CREATE POLICY "service_role_all_model_predictions" ON model_predictions
    FOR ALL TO service_role USING (true) WITH CHECK (true);
```

**Predictive Modeling Shadow Layer — Phase 1 (F-234), MEASUREMENT-ONLY.** See
`docs/plans/predictive-modeling-shadow-layer.md` for the full design and
leakage-guard rationale. This is a quarantined prediction ledger + scoring
harness — **nothing that reads or writes this table is consumed by any
existing gate, recommendation function, or the composite score.** The `id`
IDENTITY column is required so `mature_model_predictions_batch()`
(`stock_analyzer/db.py`) can target individual rows for update at maturation;
the natural key for idempotent writes is the `UNIQUE` constraint above, not
`id`. `ticker` uses the literal string `'PORTFOLIO'` (not NULL) for
`scope='portfolio'` rows so the UNIQUE constraint's NULL-handling ambiguity
(Postgres treats each NULL as distinct, which would silently defeat the
upsert's idempotency for portfolio-scope rows) never applies.

Ships **inert until this DDL is applied manually** via the Supabase
dashboard — same "ships inert" convention as every other table added this
way (`judgment_opinions` §6.29, `analyst_target_snapshots` §6.23,
`portfolio_thesis`). `stock_analyzer/db.py`'s loaders return `None` (the
offline sentinel, distinct from a genuinely-empty result) on a pre-DDL
"relation does not exist" error, identically to any other failure — the
🔬 Model Lab page renders its "producer offline" state in that case.

**Writers:** the daily cron (`cron_runner.py`, EOD lane) writes `source=
'live'` rows for every currently-held ticker + the `'PORTFOLIO'` aggregate,
reusing the SAME 6-month bars that lane's other steps already fetched (no new
fetch); the one-off, rerunnable `scripts/backfill_vol_predictions.py` writes
`source='backfill'` rows for currently-held tickers only, using
`PREDICTION_BACKFILL_PERIOD` ("5y") of history via the same
`data.fetch_price_history` path Outcome Range (`monte_carlo.py`) uses.
**PORTFOLIO-scope backfill is deliberately NOT built** — it would need
historical portfolio weights, which only exist as far back as the logged
`trades` history (~3 months), not 5 years of market data; portfolio-scope
rows accumulate only going forward via the live cron. There is no
interactive/user-write path to this table at all — `is_readonly()` guards on
the writers are precautionary defense-in-depth, not load-bearing.

**Readers:** `stock_analyzer/prediction_scoring.py::score_predictions()`
(pure logic — MAE/skill-score vs the logged baseline, live-only skill,
regime-stratified breakdown, a stride-based effective-n note) is the only
consumer, and the 🔬 Model Lab page (owner-only, hidden from a read-only
viewer — the first nav entry ever fully hidden rather than merely
write-disabled) is the only renderer. Model v1 (`vol_forecast_ewma`) is a
fixed-λ RiskMetrics EWMA forecaster (`stock_analyzer/vol_forecast.py`) with
no fitted parameters, so backfilled rows carry no in-sample/backtest-leakage
risk the way a fitted model would.

**Phase 2 (F-234, earnings-move magnitude) reuses this same table — no DDL
change.** A second `model_name` (`earnings_move_v1`) is written by
`cron_runner.py`'s `_write_live_earnings_predictions` (one row per held
ticker whose scheduled print falls inside `EARNINGS_MOVE_LEAD_DAYS`,
`scope="ticker"` only — no portfolio aggregate for this target) and matured
by `_mature_earnings_predictions`, both reusing
`stock_analyzer/earnings_move_forecast.py`'s pure helpers.
`predicted_value` is the app's own already-live `earnings_advisor.
_estimate_move` heuristic verbatim (no new model); `baseline_value` is a
trailing-`EARNINGS_MOVE_BASELINE_K` median of THIS ledger's own past
matured rows for the same ticker (live-only, no backfill — a ticker with
fewer than K matured prior rows is excluded, never defaulted).
`features_snapshot` carries the frozen `event_date`/`bmo_amc`/
`days_until_at_make`/`baseline_moves` — the frozen `event_date` is the
leakage guard: a later reschedule is detected at maturation time
(`earnings_move_forecast.is_reschedule`, `EARNINGS_MOVE_MIN_NEXT_GAP_DAYS`)
and the pending row is deleted via `db.withdraw_unmatured_model_prediction`
(delete-if-still-unmatured, race-safe against the maturation cron) rather
than silently re-keyed or scored against the wrong date. Same quarantine as
Phase 1: feeds no gate/recommendation/composite, rendered in a second
collapsible section on the same 🔬 Model Lab page.

### 6.32 `cron_heartbeat` table

```sql
CREATE TABLE IF NOT EXISTS cron_heartbeat (
    lane        TEXT PRIMARY KEY,               -- 'premarket'|'scan'|'intraday'|'eod'|'thesis'|'maintenance'|'broker'
    last_run_at TIMESTAMPTZ NOT NULL,           -- ET-aware ISO timestamp of the last invocation
    status      TEXT NOT NULL DEFAULT 'ok',     -- 'ok' | 'failed'
    detail      TEXT,                           -- failure detail (truncated), NULL on success
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE cron_heartbeat ENABLE ROW LEVEL SECURITY;
CREATE POLICY "service_role_all_cron_heartbeat" ON cron_heartbeat
    FOR ALL TO service_role USING (true) WITH CHECK (true);
```

**System Proprioception — Phase 1.** See `docs/plans/system-proprioception.md`.
One row per cron lane, upserted (`on_conflict="lane"`) at the END of every lane
invocation by `cron_runner.main()` — including trading-day-skip no-ops, because a
skip is still proof the Railway scheduler fired the service (the whole point of
the GitHub Actions → Railway migration was execution certainty). Two exceptions
(ThesisLaneKilledByDeploy, 2026-12-08): a weekly lane (thesis Sunday, maintenance
Saturday, ET calendar day) run on another day without `ALERT_FORCE=1` writes no row
and no ping (`cron_fire_day.counts_as_run`), so a manual off-day run can't hide a
missed one; and a run killed by SIGTERM writes `status='failed'` (with the kill
detail) from the handler before exiting 143. **OBSERVABILITY
ONLY — nothing reads this for a gate, recommendation, composite, or threshold.**

Ships **inert until this DDL is applied manually** via the Supabase dashboard —
same convention as `model_predictions` §6.31 / `daily_regime` §6.22.
`save_cron_heartbeat()` swallows the pre-DDL "relation does not exist" error and
returns `False` (the lane logs "heartbeat NOT saved" and continues — a heartbeat
write can never affect a lane's real work or exit code); `load_cron_heartbeats()`
returns `None` (offline sentinel) on any failure. **Reader:** the owner-only
🩺 System Trust page via `stock_analyzer/system_health.py::check_cron_liveness()`
— which reads a lane's heartbeat as "unknown" (⚪, not degraded) when no row
exists yet, so a freshly-applied table or a lane's first run is never a false
alarm; only a stale-but-present timestamp (or a `status='failed'` row) degrades.
**Tightened 2026-08-21 (closes a gap found live: a total DB outage prevents the
heartbeat WRITE too, so a stale-but-still-"ok" row can otherwise read healthy
for up to 30h/8d after a real failure).** Each `_Lane` in `_LANES` now carries
`fire_hours_et`/`fire_weekday` — ET-native, already-margined expected-fire
times duplicated from the Railway dashboard's real cron schedule (dashboard is
still the source of truth; these must be updated by hand if a schedule
changes) — and an otherwise-"ok" row that predates its lane's expected fire
downgrades to "warn" (never "down"/"unknown"). The email alert already covers
the same failure through a DB-independent channel; this closes the dashboard
side of the same gap.

**Which lanes propagate a real write failure into `status='failed'`, not just a
log line — updated 2026-09-21 (2026-09-21 app-review Defect #2).** `_run_
maintenance` (`cron_runner.py`) already did this — a `failures: list[str]`
accumulator, `rc=1` + `_LAST_LANE_FAILURE_DETAIL` set on any sub-job's real
failure. `_run_eod` did NOT: every one of its ~10 independent writes (`daily_
snapshot`, `account_daily_snapshot`, `portfolio_risk_snapshot`, `rec_events`,
`sentiment_snapshot`, `daily_regime`, 4 `model_predictions` sub-steps) was
wrapped in its own try/except that only logged a failure, so this lane's
heartbeat could read "ok" even when several of its writes had silently failed
all along — the dead-man's-switch this table exists to provide, defeated for
this specific lane's data-write layer (as opposed to the lane simply not
running at all, which the mechanism above already caught correctly). `_run_
eod` now mirrors `_run_maintenance`'s exact pattern, distinguishing a real
failure from a legitimate no-op at each site (e.g. zero qualifying `rec_
events` rows today is not a failure; `account_daily_snapshot` failing to
write when it should have unconditionally is). See `stock_analyzer/rec_
events_capture.py` / `cron_runner.py::_run_eod` for the current per-site
classification — do not assume every write failure in this lane still just
logs silently.

### 6.33 `snaptrade_config` table

```sql
CREATE TABLE IF NOT EXISTS snaptrade_config (
    id                         INTEGER PRIMARY KEY,   -- always 1 (single user)
    brokerage_authorization_id TEXT,
    status                     TEXT NOT NULL DEFAULT 'disconnected',  -- 'disconnected' | 'pending_env_vars' | 'connected' | 'error'
    connected_at               TIMESTAMPTZ,
    last_full_sync_at          TIMESTAMPTZ,
    CHECK (id = 1)
);

ALTER TABLE snaptrade_config ENABLE ROW LEVEL SECURITY;
CREATE POLICY "service_role_all_snaptrade_config" ON snaptrade_config
    FOR ALL TO service_role USING (true) WITH CHECK (true);
```

**F-244 SnapTrade broker sync** (`docs/plans/snaptrade-broker-integration.md`).
Single-row connection-state bookkeeping — **never the `USER_SECRET` itself**,
which SnapTrade issues once at registration and the app deliberately never
persists (a Railway environment variable instead; see the plan's "Credential
storage" section). `status='pending_env_vars'` is an app-set intermediate
value (not in the schema's original 3-value comment) covering the window
between the one-time "Register with SnapTrade" click and the `broker` cron's
first successful sync, which flips it to `'connected'`. Ships inert until this
DDL is applied — `load_snaptrade_config()` returns `None`, `has_snaptrade()`
(env-credential check) is unaffected.

### 6.34 `snaptrade_pending_imports` table

```sql
CREATE TABLE IF NOT EXISTS snaptrade_pending_imports (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    snaptrade_txn_id TEXT NOT NULL,
    ticker           TEXT NOT NULL,
    action           TEXT NOT NULL CHECK (action IN ('BUY', 'SELL')),
    shares           NUMERIC NOT NULL CHECK (shares > 0),
    price            NUMERIC NOT NULL CHECK (price > 0),
    trade_date       DATE NOT NULL,
    raw_json         JSONB,
    status           TEXT NOT NULL DEFAULT 'pending',  -- 'pending' | 'logged' | 'dismissed'
    fetched_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    executed_at      TIMESTAMPTZ,                      -- R7J (2026-12-13): Robinhood's fill time (UTC); NULL = unknown
    UNIQUE (snaptrade_txn_id)
);

ALTER TABLE snaptrade_pending_imports ENABLE ROW LEVEL SECURITY;
CREATE POLICY "service_role_all_snaptrade_pending_imports" ON snaptrade_pending_imports
    FOR ALL TO service_role USING (true) WITH CHECK (true);
```

**F-244 — a notification/reminder queue, NEVER a source of truth.** A row here
becomes a real `trades` row only when the user completes the "Log This Trade"
form (Option A flow); the `broker` cron never writes `trades` directly.
`save_snaptrade_pending_imports()` deliberately does NOT merge-upsert — it
inserts with `ignore_duplicates=True` (INSERT ... ON CONFLICT DO NOTHING) so a
re-fetch of an overlapping sync window is a true no-op. An earlier version
used a merge-upsert with `status` hardcoded to `'pending'`, which would have
silently flipped an already-`'logged'` or `'dismissed'` row back to `'pending'`
on every re-sync — caught and fixed in the 2026-08-17 review before ship.

**`executed_at` (R7J, 2026-12-13; DDL `docs/sql/snaptrade-pending-imports-executed-at.sql`).** `trade_date` stays the order's PLACEMENT ET date (SnapTrade's activity `trade_date`). The `broker` cron joins Robinhood's orders (`snaptrade_client.get_account_orders`, `broker_orders.executed_times_by_txn`: an exact one-to-one join) and stores the fill time on new rows, and backfills it onto older rows where it is null (`db.set_pending_import_executed_at` updates only `executed_at`, never `status`). Every reader dates a fill through `fill_session.fill_dates` / `fill_dates_for_row` (§ F-244d in requirements). The writer and the loaders retry without the column when PostgREST says it doesn't exist. An orders-read failure leaves `executed_at` NULL and the fill falls back to its placement session.

### 6.35 `snaptrade_income_events` table

```sql
CREATE TABLE IF NOT EXISTS snaptrade_income_events (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_type TEXT NOT NULL CHECK (event_type IN ('dividend', 'interest', 'fee')),
    ticker     TEXT,             -- null for account-level interest/fees
    amount     NUMERIC NOT NULL,
    event_date DATE NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE snaptrade_income_events ENABLE ROW LEVEL SECURITY;
CREATE POLICY "service_role_all_snaptrade_income_events" ON snaptrade_income_events
    FOR ALL TO service_role USING (true) WITH CHECK (true);
```

**F-244 — display/trend ONLY.** Feeds exclusively the 💰 Account page's Cash
Activity monthly trend chart. **Deliberately never read by
`stock_analyzer/account.py`'s Modified Dietz return math** — a dividend or
interest credit is performance, not a contribution, and routing it through
`account_flows`'s `net_contributed_capital` would silently inflate NCC and
suppress reported growth%. Only `CONTRIBUTION`/`WITHDRAWAL` SnapTrade activity
types ever reach `account_flows`; see `stock_analyzer/broker_sync.py`'s
`classify_transactions()`.

### 6.36 `broker_position_snapshot` table

**Single-row (id=1) capture of what the BROKER reported holding**, so 🏠 Home can
warn that Portfolio Value disagrees with the broker without putting a SnapTrade
call on its render path. Written by the `broker` cron lane, read by Home.
**Manual DDL** — the statements live in `db.py`'s schema block; the feature ships
inert until they are applied, and 🩺 System Trust shows the store red until then.

| column | type | meaning |
|---|---|---|
| `id` | integer PK | always 1 (`check (id = 1)`) |
| `positions` | jsonb | `{"DELL": 20.0, ...}` — ticker → shares, equity/ETF/ADR only |
| `account_ids` | jsonb | the accounts that responded at capture time |
| `all_accounts_ok` | boolean | every linked account responded |
| `captured_at` | timestamptz | set EXPLICITLY on upsert, because `default now()` fires only on INSERT and a refreshed row would otherwise keep its original age |

**Why only the broker side is stored.** The book side is diffed LIVE on every
render (`broker_sync.diff_position_map` against raw `holdings_df`). That
asymmetry is the design: the side the user actively edits is the live one, so
correcting a mis-logged trade clears the warning immediately instead of nagging
until tomorrow's cron. Storing a precomputed *verdict* instead would invert
that and is why it was rejected.

**Why one JSONB row rather than a row per ticker.** A per-ticker table admits a
PARTIAL write, and a ticker missing from it reads as "the broker doesn't hold
it" ⇒ a **fabricated** drift on a correct book. Delete-then-insert is worse — a
crash mid-way empties the table and every holding reads `app_only`. A single-row
upsert is atomic. Same never-fabricate reasoning as F-243's outage gate.

**Zero additional SnapTrade calls.** The `broker` lane's account-selection loop
already fetched every account's positions purely to count them and discarded
the payloads; this persists what was already paid for. Home doing it live would
be 1 + N-accounts reads at `SNAPTRADE_REQUEST_TIMEOUT_SEC = 15` each — a ~90s
worst-case stall on the most-rerun page.

**The write invariant, and it is strict.** A snapshot is written ONLY when
EVERY linked account responded — not merely when one did. The account topology
is one heavy brokerage account plus several empty auxiliaries; the heavy one is
the slowest read and likeliest to time out, and if only it fails the empty
auxiliaries still satisfy the lane's selection guard. The aggregate would be
`{}`, and upserting that says the broker holds nothing ⇒ every real holding
renders as fabricated drift, with the known-good snapshot destroyed. Skipping is
the safe direction: the prior row ages past `SNAPTRADE_BALANCE_STALE_HOURS` into
Home's dated "no mismatch as of ‹date› — not re-checked since". Pinned by
`tests/test_broker_position_snapshot.py`.

### 6.37 `gate_suppressions` table

**The suppressions the app already computed and threw away.** The app grades its buy
calls (F-229), its protective calls, the owner's trades (F-233/F-256) and outside
analysts (F-154c) — but never its own *restraint*, which is the thing it does most
often. `_grow_today` returns every blocked bucket on every build and nothing persisted
them. This table is the capture half only: **no readout, no card, no new constant.**
Design + the pre-registered retirement criterion: `docs/plans/gate-suppression-ledger.md`.

**Manual DDL** — the statements live in that plan's §4 (and in the fence below); the feature
ships **inert** until they are applied. Same precedent as `model_predictions` §6.31.

**DDL applied 2026-08-27 — active.** Applied the same day the capture half shipped, so this
table was never actually inert in production. (The "record it the same day" discipline exists
because CLAUDE.md carried a stale "DDL pending" claim about `model_predictions` for three
weeks after it was live.)

```sql
CREATE TABLE IF NOT EXISTS public.gate_suppressions (
    id                bigint primary key generated always as identity,
    rec_date          date  not null,
    ticker            text  not null,
    gate_id           text  not null,
    source            text  not null,
    lane              text,
    counterfactual    boolean,
    tone              text,
    price_at_suppress numeric,
    composite_score   numeric,
    momentum_score    numeric,
    sector            text,
    gate_value        numeric,
    gate_threshold    numeric,
    reason            text,
    suppressed_at     timestamptz default now(),
    CONSTRAINT gate_suppressions_unique_per_day
        UNIQUE (ticker, rec_date, gate_id, source)
);
CREATE INDEX IF NOT EXISTS gate_suppressions_rec_date_idx
    ON public.gate_suppressions (rec_date desc);
CREATE INDEX IF NOT EXISTS gate_suppressions_gate_date_idx
    ON public.gate_suppressions (gate_id, rec_date desc);
ALTER TABLE public.gate_suppressions ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS "Allow all (service role)" ON public.gate_suppressions;
CREATE POLICY "Allow all (service role)" ON public.gate_suppressions
    FOR ALL TO service_role USING (true) WITH CHECK (true);
```

**Why `source` is in the unique key, and it is not optional.** The cron lane calls
`build_daily_briefing` with `risk_recs=[]`, so **G-01 is structurally unreachable on
cron — forever**, and a smaller `_act_blocked` set means tickers the interactive app
would have skipped *before any gate* instead reach the macro/sector gates, so the cron
lane **over-counts** G-07/G-16. Without `source`, "G-01: 0 rows" would be permanently
ambiguous between *the gate never fired* and *the gate was never evaluable* — the
checked-vs-never-checked failure this app treats as its worst mode, baked into the data.
First-writer-wins still holds *within* a source, so the two DST cron slots dedup to the
09:45 price, while the complete interactive row is no longer suppressed by the
incomplete cron one. Cost is at most 2× rows.

**Why `counterfactual` exists.** `true` = the gate was the **binding** constraint. The
deterioration pre-pass appends *every* held WATCH ticker regardless of tone, score or
gap, so capturing that merged list unqualified would measure the forward returns of
names below their trend MA *by construction* rather than the value of the restraint —
a strong spurious signal that would make the retirement test return a false positive.
**Read `docs/plans/gate-suppression-ledger.md` §5a before analysing this column:** the
new-pick lane's `true` means "first binding gate", not "would have been bought", and
needs its own composite filter.

**Why `gate_value` + `gate_threshold`.** The measured quantity and the boundary it
crossed, neither reconstructible later (weights move daily, `risk_advisor` recomputes
live). Without them you can only grade *whether a gate helps on average*; with them you
can grade *whether `SINGLE_NAME_CEILING` is set at the right number* — and calibration
is the real policy question.

**Why `sector` is stored despite looking reconstructible.** Sector *classification*
drifts (the F-240/F-242 roster refreshes, the IGV alias fix), and
as-classified-at-the-time is unrecoverable after a taxonomy change.

**Deliberately NOT included:** portfolio state (`daily_snapshots` + `account_cash`
already own it, joinable on date — a second source of truth for a number that has one),
and a brief pointer (no brief id exists in this codebase; `(rec_date, source)` already
identifies the build).

**`reason` is human forensics ONLY.** Quarantined at 300 chars. **Nothing may ever parse
it.**

**Upsert only — there is no `insert` fallback.** `save_recommendations` carries one on
`TypeError`; copying that shape here would make the unique constraint the only thing
standing between this table and the `account_flows` unbounded-reinsert bug of
2026-08-24. The `TypeError` compat path drops only `ignore_duplicates` and stays an
upsert, which flips first-writer-wins to last-writer-wins — a real tradeoff, flagged in
the returned `error` string because the cron log is the only place it is visible.

Volume: ceiling ≈ 30 rows/day/source ≈ 7,600/year worst case, realistically 2,000–5,000.
**Accrues indefinitely, no retention policy.**

### 6.38 `fundamentals_cache` table

```sql
CREATE TABLE IF NOT EXISTS fundamentals_cache (
    ticker      TEXT        PRIMARY KEY,
    financials  JSONB       NOT NULL,
    fetched_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

> **Corrected 2026-09-13.** This block previously documented an `updated_at TIMESTAMPTZ`
> column that **does not exist** in production, typed `fetched_at` as `TEXT` when it is
> `TIMESTAMPTZ`, and showed `financials` as nullable when it is `NOT NULL`. Found during the
> data-integrity audit (`docs/plans/data-integrity.md`, finding D17) by transcribing this
> block into a query exactly as the house rule requires and getting
> `42703 column "updated_at" does not exist`. The authoritative DDL is `db.py`'s header
> (lines 283-287); this table is one of the few whose `CREATE TABLE` lives there rather than
> only here. Grade freshness on `fetched_at`.

**Live-fetch fallback cache (read-only on outage).** Persists the last-known-good fundamental metrics (balance sheet, income statement ratios, etc.) for each ticker, populated on successful live fetch. Enables the fundamentals gate to remain viable even when the live data source is temporarily unreachable — reads `financials` dict plus `fetched_at` timestamp to assess freshness. Never cached on failure — a missing row means "no prior successful fetch was recorded", not "fetch failed today". Degrades gracefully when table is absent (returns `None`). Written by `db.save_fundamentals_cache(ticker, financials)` after every successful live fetch; read by `db.load_fundamentals_cache(ticker)` as the fallback before attempting live. Best-effort, never raises. RLS: `FOR ALL TO service_role`.

### 6.39 `catalyst_stress_cache` table

```sql
CREATE TABLE IF NOT EXISTS catalyst_stress_cache (
    scan_date                TEXT PRIMARY KEY,
    narrative                TEXT,
    ranked_snapshot          JSONB,
    blast_radius_snapshot    JSONB,
    clusters_snapshot        JSONB,
    created_at               TIMESTAMPTZ DEFAULT now()
);
```

**Daily portfolio-level catalyst-stress narrative** (Catalyst Stress Detector, D4). One row per `scan_date` (America/New_York ISO date via `_today_et()`). `narrative` is the Haiku-generated prose summary of elevated catalyst vulnerability; `ranked_snapshot` holds the top-N candidates sorted by stress magnitude; `blast_radius_snapshot` and `clusters_snapshot` capture supporting analytical state at generation time (auditable with the narrative). Row is only written when `narrative` is non-`None` (successful Haiku call) — a failed call is never cached, so transient LLM failures can be retried immediately rather than showing a stale verdict for the rest of the day. Written by `db.save_catalyst_stress_cache()` (interactive button-gated, not auto-computed — Streamlit executes tab body on every rerun regardless of tab selection, so auto-compute would fire the LLM far more than once/day); read by `db.load_catalyst_stress_cache(scan_date)`. **`_READONLY`-GATED as of 2026-08-28** — persists model-authored prose, not an auto-warmed harmless cache. RLS: `FOR ALL TO service_role`.

### 6.40 `thesis_cluster_cache` table

```sql
CREATE TABLE IF NOT EXISTS thesis_cluster_cache (
    scan_date        TEXT PRIMARY KEY,
    clusters         JSONB,
    thesis_snapshot  JSONB,
    truncated        BOOLEAN,
    created_at       TIMESTAMPTZ DEFAULT now()
);
```

**Daily portfolio-level thesis-cluster classification** (Hidden Same-Bet Detector, D1). One row per `scan_date` (America/New_York ISO date). `clusters` is the list of detected shared assumptions across multiple positions; `thesis_snapshot` holds the thesis text window passed to the LLM (for audit); `truncated` is boolean indicating whether any thesis was trimmed for the prompt. Row is only written when the Haiku call succeeded (clusters is a list, possibly empty — "no shared assumption found" is a valid cacheable result) — a genuine failure (None) is never cached. Written by `db.save_thesis_cluster_cache()` (interactive button-gated); read by `db.load_thesis_cluster_cache(scan_date)`. **`_READONLY`-GATED as of 2026-08-28** — persists model-authored prose. RLS: `FOR ALL TO service_role`.

### 6.41 `missed_opportunity_cache` table

```sql
CREATE TABLE IF NOT EXISTS missed_opportunity_cache (
    scan_date         TEXT PRIMARY KEY,
    patterns          JSONB,
    missed_snapshot   JSONB,
    created_at        TIMESTAMPTZ DEFAULT now()
);
```

**Daily portfolio-level missed-opportunity pattern detection** (Missed-Opportunity Pattern Detector, O1). One row per `scan_date` (America/New_York ISO date). `patterns` is the list of detected behavioral/market patterns the portfolio failed to capitalize on; `missed_snapshot` holds supporting analytical state at generation time. Row is only written when the Haiku call succeeded (patterns is a list, possibly empty — "no coherent pattern found" is a valid cacheable result) — a genuine failure (None) is never cached. Written by `db.save_missed_opportunity_cache()` (interactive button-gated); read by `db.load_missed_opportunity_cache(scan_date)`. **`_READONLY`-GATED as of 2026-08-28** — persists model-authored prose. RLS: `FOR ALL TO service_role`.

### 6.42 `sentiment_llm_cache` table

```sql
CREATE TABLE IF NOT EXISTS sentiment_llm_cache (
    ticker       TEXT NOT NULL,
    score_date   TEXT NOT NULL,
    headlines    JSONB,
    avg_sent     NUMERIC,
    created_at   TIMESTAMPTZ DEFAULT now(),
    PRIMARY KEY (ticker, score_date)
);
```

**LLM-rescored sentiment day-cache** (ticker × date). Persists the Haiku-rescored headlines and their aggregate sentiment score so the Streamlit app and headless cron runner always read the same composite for a given ticker on a given UTC day. `headlines` is a list of text/score pairs after LLM reprocessing; `avg_sent` is the computed mean sentiment. One row per `(ticker, score_date)` unique pair (self-upserts on recompute same day). Enables coherence between interactive and cron paths. Written by `db.save_sentiment_llm_cache(ticker, score_date, headlines, avg_sent)` after successful LLM fetch; read by `db.load_sentiment_llm_cache(ticker, score_date)`. Best-effort, never raises. Degrades to per-request VADER on any write failure. **NOT `_READONLY`-gated** (mirrors `sector_cache` — a system cache warming path, not model-authored content). RLS: `FOR ALL TO service_role`.

### 6.43 `portfolio_thesis` table

```sql
CREATE TABLE IF NOT EXISTS portfolio_thesis (
    thesis_date     DATE NOT NULL,
    iso_year        INTEGER NOT NULL,
    iso_week        INTEGER NOT NULL,
    schema_version  INTEGER NOT NULL,
    claims          JSONB NOT NULL,
    prose           TEXT NOT NULL,
    created_at      TIMESTAMPTZ DEFAULT now(),
    CONSTRAINT portfolio_thesis_unique UNIQUE (iso_year, iso_week)
);
```

**Weekly standing-thesis ledger** (Portfolio Thesis Stability Monitor, F-232). One row per ISO week (`iso_year`, `iso_week`), keyed on the unique constraint (once per ISO week enforced at the database layer). `thesis_date` is the America/New_York date the thesis was written; `schema_version` tracks evolution of the thesis format; `claims` is a JSONB structure of key portfolio positions and their underlying assumptions; `prose` is the human-readable summary written at the time. Written interactively by `db.save_portfolio_thesis(record)` (upsert on `(iso_year, iso_week)` — idempotent within a week, allows overwrite if rewritten same week); read by `db.load_portfolio_thesis(lookback_days)` (returns list, most-recent first) and `db.load_portfolio_thesis_or_none()` (distinguishes genuine zero rows from load failure). Degrades gracefully when table is absent — load returns empty list or `None`. Read-only viewer no-op (interactive capture only, not cron). RLS: `FOR ALL TO service_role`.

### 6.44 `reference_tables` table

Corrected 2026-09-02 — the version previously here was reconstructed from guesswork rather than transcribed from the real DDL at `docs/sql/app_settings_ddl.sql`, and had 3 wrong details (see below). Exact DDL:

```sql
CREATE TABLE IF NOT EXISTS reference_tables (
    name         TEXT PRIMARY KEY,        -- 'sector_universe' | 'discovery_universe' | 'sector_candidates'
    payload      JSONB NOT NULL,          -- the bucket/sector -> [tickers] mapping
    payload_hash TEXT NOT NULL,           -- sha256 of the canonicalized payload
    as_of        DATE NOT NULL,           -- STAMPED BY THE WRITE on a real change, never user-supplied
    updated_by   TEXT,
    created_at   TIMESTAMPTZ DEFAULT NOW(),
    updated_at   TIMESTAMPTZ DEFAULT NOW()
);
ALTER TABLE reference_tables ENABLE ROW LEVEL SECURITY;
CREATE POLICY "service_role_all_reference_tables" ON reference_tables
    FOR ALL TO service_role USING (true) WITH CHECK (true);
```

**Current state of hand-maintained reference rosters** (App Settings, F-262). One row per named roster (`sector_universe`, `discovery_universe`, `sector_candidates`) — `name` IS the primary key (not a surrogate `id`). `payload` is the full dict of tickers/metadata for that roster; `payload_hash` is the SHA256 hash (canonicalized via `reference_data.canonicalize`, so reordering is never mistaken for a change); `as_of` is the date the payload was last *meaningfully* changed (the "snooze-button" mechanism — a no-op save leaves `as_of` alone); `updated_by` is nullable. Written by `db.save_reference_table(name, payload, updated_by)` (upsert on `name`); read by `db.load_reference_table(name)`. Complements `reference_table_history` (6.45). Degrades to `None` on any load failure. RLS: `FOR ALL TO service_role`.

### 6.45 `reference_table_history` table

Corrected 2026-09-02, same reason as 6.44 above. Exact DDL:

```sql
CREATE TABLE IF NOT EXISTS reference_table_history (
    id           BIGSERIAL PRIMARY KEY,
    name         TEXT NOT NULL,
    payload      JSONB NOT NULL,
    payload_hash TEXT NOT NULL,
    as_of        DATE NOT NULL,
    updated_by   TEXT,
    created_at   TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_reference_table_history_name
    ON reference_table_history(name, created_at DESC);
ALTER TABLE reference_table_history ENABLE ROW LEVEL SECURITY;
CREATE POLICY "service_role_all_reference_table_history" ON reference_table_history
    FOR ALL TO service_role USING (true) WITH CHECK (true);
```

**Append-only audit trail of reference-roster edits** (App Settings, F-262). **Correction: a row is inserted only when a save ACTUALLY CHANGES the canonicalized payload** — `db.save_reference_table()` (`db.py:5139-5141`) checks the new hash against the stored one and returns `{"status": "no_change"}` *before* either the `reference_tables` upsert or this history insert runs, so a no-op save writes nothing here (the previous version of this section claimed the opposite — that a row is inserted on every successful save regardless of change). Retention is keep-all by design (a JSON roster is a few KB, edits happen only a handful of times a year — `docs/plans/app-settings.md` §Q4); this is what lets a future session answer "who changed what, when" for a mutable universe the same way git history already does for `constants.py`. Queried by `db.load_reference_table_history(name, limit)` (returns `[]` if never edited, `None` on load failure). Degrades to `None` on any load failure. RLS: `FOR ALL TO service_role`.

### `stock_analyzer/gate_registry.py`

Frozen, **append-only** `gate_id` → label map for the ids the ledger can emit — **13
today** (verified 2026-09-21: G-01, G-02, G-04, G-05, G-06, G-07, G-09, G-13, G-16, G-18,
G-20, G-23, G-24; this line previously named only the original 8, caught as doc drift
in that day's app-review — the roadmap B2 expansion adding G-02/G-05/G-06/G-13/G-18 was
already described a few paragraphs below but never propagated up to this intro line).
Deliberately **not** in `constants.py`: these are identifiers, not thresholds, so they
are not investment policy. Decides nothing, so it is deliberately **not** in the commit
hook's `_GATE_FILES`.

Two anti-rot tests, because a registry nothing reads is a registry that rots:
`tests/test_gate_registry.py` parses the §2A.3 gate table out of `docs/requirements.md`
and asserts every registry id has a row there, **and** scans `daily_briefing.py` +
`gate_ledger.py` for `"G-NN"` literals and asserts each is a registry key — so a
typo'd id at a producer site fails immediately instead of silently persisting an
unregistered gate.

### `stock_analyzer/gate_ledger.py`

Pure `build_suppression_rows(grow, *, rec_date, source, tone, sp500_pct)`. No DB, no
Streamlit, no clock read — `rec_date` is passed in.

**`grow is None` returns `[]`, and that check MUST stay ahead of the `tone == "bear"`
branch.** Offline means no rows. Reversed, an offline day carrying a stale bear tone
would write a synthetic row asserting *the app exercised restraint* on a day the engine
never ran — the exact lie this table exists to expose, in the one table whose only
purpose is to be trusted. `check_antipatterns.py` cannot see that ordering, so a test
pins it (`test_offline_never_fabricates_a_bear_day_row`), and that test was
mutation-checked: with `grow = grow or {}` inserted it fails.

**Bear days.** `_grow_today` early-returns before both the pick and add lanes, and
`cooldown_adds` / `deterioration_blocked_adds` are not even keys in that return — so on
the day the app performs its single largest act of restraint the ledger would otherwise
record nothing. One synthetic row is emitted instead: `ticker="__MARKET__"`, G-23,
`lane="tone"`, `gate_value=sp500_pct`, `gate_threshold=MARKET_TONE_BEAR_PCT`.

**`gate_id` is read off the item, never inferred from the bucket name** — an unlabelled
item is skipped, because `concentration_blocked_adds` carries two different gates
(G-04 single-name ceiling, G-09 drift-trim conflict) with opposite meanings, and a
bucket→gate 1:1 map would destroy that distinction. Both score columns are likewise
read from explicit `composite_score` / `momentum_score` keys set at the producer; the
module does **not** infer which of the two a site's `score` field meant.

**Scope-expansion (roadmap B2, 2026-09-13): 3 more pure builders, `build_suppression_rows`
itself untouched.** None of G-02/G-05/G-06/G-13/G-18 flow through `grow_today`, so the
function above structurally cannot see them — they live on the Watchlist, Rebalancer and
Analysis pages instead. `build_watchlist_suppression_rows(recs, *, rec_date, source,
sector_by_ticker)` covers G-05/G-06/G-13 via a `_WATCHLIST_KIND` map keyed on each card's
`suppression_kind` field (only cards that actually went through a hard-breach or in-zone-R:R
downgrade branch carry this field — an ordinary NEAR_ENTRY/ENTER_NOW card carries `None` and
emits nothing). `build_rebalance_suppression_rows(risk_blocked_adds, *, rec_date, source)`
covers G-02. `build_analysis_stop_suppression_row(*, ticker, price, composite_score, stop,
gap_pct, sector, rec_date, source)` covers G-18, returning one row or `None`. All 5 new
`gate_id` literals are centralized in this module (not scattered at the call sites), so
`tests/test_gate_registry.py`'s existing literal-scan continues to cover them unchanged.

**Two new `lane` values, keyed to what the alpha reading actually means:**
`"downgrade"` (G-05/06/13 — the name still renders as NEAR_ENTRY, so a future readout's
alpha measures "cost of the timing/full-size call," not "cost of hiding the name entirely")
vs `"add_suppressed"` (G-02/18 — a true suppression, identical claim shape to the existing
`"add_winner"` lane). `counterfactual = True` unconditionally at all 3 new builders, mirroring
G-01's own single-call-site precedent above. `gate_ledger_readout.py` itself needed **zero**
changes — `enrich_and_grade` only special-cases `lane == "new_pick"`, so both new lanes flow
straight through to maturity + forward-alpha with no assertion and no crash.

### `stock_analyzer/gate_ledger_readout.py`

**2026-11-29 (readout-definitions Batch 2, owner rulings 2–4):** alpha is close to close (`forward_alpha_at_horizon(..., anchor="close")`: the stock leg from the rec-date close, the same day SPY's leg starts; the default `anchor="surface"` keeps every other caller, incl. the 📊 Predictive Analytics page, `judgment_grading`, `rec_events_readout`, `scripts/offense_attribution.py` and `scripts/predictive_analytics_audit.py`, byte-identical); `mean_alpha_pct` is one alpha per (gate, ticker, episode) via `enter_now_readout.group_episodes` (`EPISODE_GAP_SESSIONS`), with the old first-row-per-ticker, surface-anchored mean kept as `mean_alpha_pct_legacy` for one comparison; `relabel_grow_today_beta_rows` re-labels Grow Today's pre-split G-06 rows as `G-06g`. `scripts/enter_now_regime_readout.py` and `scripts/leading_bonus_readout.py` use the close anchor too (go-live amendment, `docs/plans/entry-regime-check.md` §4). `entry_call_action` grades a same-day-withdrawn Enter Now call (a binding Watchlist suppression later the same ET day) as `withdrawn`, out of the skipped count, only when `gate_suppressions` was readable; `recommendations_history.build_enter_now_rows(now_et=…)` writes no app row before the open on a trading day.

The readout half (F-259b, 2026-08-30) — "🛑 The Road Not Taken". Pure: no DB, no
Streamlit, no network I/O; all price/SPY history is dependency-injected by the caller
(`app.py`'s `_cached_spy`/`_cached_historical_close`). Reuses
`predictive_analytics.forward_alpha_at_horizon`/`_advance_trading_days` verbatim —
writes no return/alpha arithmetic of its own beyond averaging already-computed alphas.

`enrich_and_grade(rows, *, today, spy_close_by_date, historical_close_fn,
horizon_trading_days, composite_buy)` tags every row with exactly one status, in this
order (a row never gets more than one tag, and none is ever dropped from the output):
market-wide (`ticker == "__MARKET__"` or `gate_id == "G-23"` — no per-ticker instrument,
excluded regardless of any other field) → non-binding (`counterfactual is not True`) →
G-01-over-non-app-source → new-pick-lane composite filter (`lane == "new_pick"`; NULL
composite and sub-`composite_buy` composite are tallied in two SEPARATE counters, never
folded together or silently dropped) → maturity (`_advance_trading_days(rec_date,
horizon) > today`, checked **before** any price fetch so "not matured yet" is never
confused with a fetch failure — mirrors `judgment_grading.grade_ticker_opinion`'s exact
pattern) → priced (`forward_alpha_at_horizon` returning `None` means a genuine data gap,
tagged `matured_unpriceable`, kept separate from "not yet matured").

`grade_by_gate(enriched, *, gate_ids, min_calls, firm_calls, min_tickers)` aggregates
per `gate_id` (iterated from `gate_registry.GATE_IDS`, never re-sorted). Banding mirrors
`protective_track_record.protective_headline`'s exact structure with one addition: TWO
floors gate the building→early transition (`n_matured_evaluable < min_calls OR
n_distinct_tickers_evaluable < min_tickers` → stay "building") — the distinct-ticker
floor is load-bearing, since one ticker re-recorded daily could otherwise reach the
call-count floor on a single observation. `min_tickers` never re-enters the early→firm
check. **Counts are calls, not rows (owner decision 2026-10-18):** every `n_*` status
count groups a gate's rows by (normalized ticker, rec_date), so an app row and a cron
row for the same ticker and day are one call; a call with rows in several statuses
counts once, under the highest status in `_STATUS_PRECEDENCE` (evaluable first). The
raw evaluable row count is kept as `n_matured_evaluable_rows` (not rendered).
`mean_alpha_pct` still uses one row per ticker. G-23 is handled as a special minimal case: no banding, no mean alpha, excluded
from the "no gate produced a verdict" retirement tally by design.

`readout_footnotes(gate_id)` returns the §5a per-gate caveats a screen must disclose
alongside a bare count (G-20's binding count is a bull-day-only undercount; G-23 has no
per-ticker instrument); G-07, G-16, G-25, G-26 and G-30 carry their own dated caveats
— every other gate_id returns `[]`.

**Redline, enforced by `tests/test_gate_ledger_readout.py`'s import-isolation test:**
this module must never be imported by `risk_advisor.py`, `exit_advisor.py`,
`daily_briefing.py`, `scoring.py`, `risk.py` (the live sizing engine —
`position_sizing`/`sizing_unavailable_reason`), `portfolio.py`, `ranking.py`, or any
`*sizing*.py`-named file. A first draft of this test (2026-08-30) named
`risk_advisor.py` but not `risk.py`, leaving the actual sizing engine unchecked —
caught by Opus review before ship.

### `stock_analyzer/system_health.py`

Pure-ish diagnostic module for the owner-only 🩺 System Trust page (System
Proprioception Phase 1). **INFORMS ONLY — every function is read-only and feeds
no gate, recommendation, composite, or threshold.** Pull-based / render-time:
nothing depends on its own background job. SEVEN never-raising checks — ① cron
liveness (`cron_heartbeat`), ② data-store existence + freshness (the "DDL-catcher":
a provably-missing table reads red/"down"; the inventory maps each cron lane to
the stores it writes and whether the write is unconditional-daily or conditional),
③ provider health (`api_health`), ④ in-session `session_state` producer caches,
⑤ reference-data shelf life (thin adapter over `reference_shelf.py`, see below),
⑥ **interactive write outcomes (added 2026-09-01, extended 2026-09-09, extended again
2026-09-13 for roadmap B2)** — grades `check_write_outcomes()` against dead-diagnostic
dicts app.py already wrote to `session_state` but never rendered:
`_rec_log_save_result`/`_gate_ledger_save_result` (each shaped `{"attempted", "saved",
"error"}`, written on the interactive Grow Today build path) plus `_wl_rec_save_result`
(same shape, written on the 📋 Watchlist page by the F-264 ENTER_NOW capture — "unknown"
here is the expected common case on any session that hasn't visited Watchlist yet, not a
defect), plus `_wl_gate_ledger_save_result`/`_rb_gate_ledger_save_result`/
`_an_gate_ledger_save_result` (same shape, one per new B2 gate-ledger capture site —
Watchlist/Rebalancer/Analysis respectively — wired in the SAME commit the capture sites
themselves shipped in, precisely to avoid recreating the dead-diagnostic gap this check
exists to close). The cron lane's equivalent writes have no session to publish into and
stay console-logged. Before this, a caught
write exception (`error` set) rendered
identically to a healthy no-op (`attempted=0`) — the absent-key case (`unknown`,
"not attempted this session") is kept distinct from the present-but-clean-zero case
(`ok`, "nothing to record") specifically so a never-attempted write can't be
misread as a confirmed-clean one. Rolled up by `compute_health()` into a
`chip_severity` (worst of **①②③⑥**; ④ and ⑤ are excluded — ④ so a cold Home run,
before Home populates its caches, can't false-positive the chip, ⑤ because it's a
standing chore rather than a transient fault; ⑥ is deliberately INCLUDED despite
being new, because a swallowed write failure is exactly the same-session pass/fail
signal the chip exists to surface, unlike ④'s cold-load caches or ⑤'s standing
condition). `get_health()` memoizes in `st.session_state["_system_health_cache"]`
(~5-min TTL). The recency windows (`_DAILY_LANE_OK_HOURS` etc.) are **observability
thresholds, not investment policy** — deliberately local to this module, not in
`constants.py`. `check_providers()` re-grades a "down" `api_health` read to "warn"
when the provider's most recent call actually succeeded (`consec_err == 0`) — fixed
2026-08-10 after a live premarket session showed Finnhub stuck red from an earlier
rate-limit burst (`rate_limits >= 3` never decays within a session) minutes after
it had already recovered via the Yahoo Finance failover; see memory
`project_system_proprioception`. A second, independent re-grade (2026-09-15) covers
a "down" read whose EVERY recorded failure this session is a quota/plan-limit
(HTTP 402) event — confirmed live against FMP, whose free tier restricts live
quotes to a small symbol allowlist, so a held ticker outside it 402s every call,
permanently. That's a structural plan boundary, not a fixable fault, so it also
re-grades to "warn" (never "down") — display-only, and gated on every other error
class (auth/rate-limit/generic/parse) being zero so a genuinely mixed fault still
reads "down". `api_health.py`'s own `level` computation, and
`orchestrator._is_red()`'s circuit-breaker that skips a red provider as an
independent cross-check validator, are untouched by this — a quota-only source
still reads "red" internally and is still correctly skipped as a validator. The
🩺 System Trust page's top-of-page banner (`app.py`) was changed the same day to
state the actual failing check(s)' label + detail text instead of a generic
"a data provider is still actively erroring" paragraph.

**⑦ Data quality (added 2026-09-28, F-235 update)** — `check_data_quality()` is a
thin wrapper resolving held/watchlist/discovery tickers and delegating to
`stock_analyzer/data_maintenance.py::run_all_checks()` — see that module's own
section below. **Excluded from `pipeline`/`chip_severity`**, same reasoning as ⑤:
an orphan-cache accumulation is a standing chore that stays true for weeks, not a
transient fault the chip exists to interrupt someone about.

**Corrected 2026-10-02 (review M1):** an unresolvable roster no longer degrades
to an empty set for THAT roster only — `check_data_quality()` (`system_health.py`)
and `cron_runner.py`'s maintenance sub-job ③ both now preserve `None` through to
`data_maintenance.check_orphan_cache_rows`/`run_all_checks`, which short-circuit
every one of the 8 orphan-cache tables to `severity="unknown"` whenever ANY of
the three rosters failed to load this run — a collapsed empty set read
identically to "genuinely not held/watchlisted/discovered anywhere" to the
orphan check, which would have silently misreported a held ticker with an aging
cache row as an undisclosed orphan.

**Also corrected 2026-10-02 (review M3):** check ⑦ is no longer computed on
every `get_health()` call — `compute_health()`/`get_health()` both take an
`include_quality` flag (default `False`), and only 🩺 System Trust's own call
site passes `include_quality=True`. Home's hot-path call (cold load + every
5-minute refresh) no longer pays for this check's DB scan, since its result was
already excluded from the chip and rendered nowhere except this page.

### `stock_analyzer/data_maintenance.py`

Detection-only check registry backing 🩺 System Trust check ⑦ and the Saturday
`maintenance` cron lane's sub-job ③ (Phase 1 of
`docs/plans/data-maintenance-framework.md`). **Zero writes or deletes anywhere in
this module** — a hard-coded `_PROTECTED_TABLES` frozenset (`recommendations`,
`exit_signals`, `gate_suppressions`, `rec_events`, `score_history`,
`model_predictions`, `analyst_target_snapshots`, `judgment_opinions`,
`judgment_grades`, `analyst_coverage` — every table that's the evidence base for a
track-record/calibration feature elsewhere in the app) plus `assert_not_protected`/
`would_delete_from` guard functions enforce this structurally, ready for a future
remediation phase rather than bolted on after the fact. Five checks, each
returning `list[dict]` rows shaped like `system_health.py`'s own convention
(`key`/`label`/`severity`/`detail`/`count`), `severity` in `ok`/`warn`/`unknown`:

- **Orphan cache rows** — 7 ticker-keyed cache tables (`bundle_cache`,
  `fundamentals_cache`, `etf_lookthrough_cache`, `sector_cache`,
  `sentiment_llm_cache`, `thesis_erosion_cache`, `debate_cache`; `price_xcheck_history`
  was the eighth until 2026-12-30, now protected) via the new `db.load_ticker_last_touched(table, date_col)`
  reader (returns `None` on any failure — the offline sentinel, never `[]`
  collapsed from a real failure). A ticker is flagged when it's in none of
  holdings/watchlist/discovery-universe AND its most-recent row across the table
  is older than `DATA_MAINT_ORPHAN_CACHE_GRACE_DAYS` (90). The only check whose
  target is a plausible future auto-remediation candidate — these rows are
  regenerable on next research and feed no decision once expired.
- **`account_flows` duplicates** — backstop for the write-time guard below;
  reads via the new `db.load_account_flows_for_dedup_check()` (also `None`-capable,
  unlike `load_account_flows()` which collapses failure to `[]` and doesn't carry
  `snaptrade_txn_id` at all). Groups manual (`snaptrade_txn_id` NULL) rows by
  `(flow_date, flow_type, amount, note)`; a broker-sourced row is never a match
  target.
- **`analyst_coverage` duplicates** — flag-for-review only, forever. Groups by
  `(ticker, article_date, raw_text)`, comparing `raw_text` only when truthy on
  BOTH sides — the documented `COALESCE(x,'')`-equality trap from
  `docs/plans/data-integrity.md`'s D9 finding (two NULL `raw_text` rows must never
  be treated as "matching"). Two rows sharing `(ticker, article_date)` with
  genuinely different `raw_text` (the legitimate multi-firm-per-article case D9
  already confirmed) are never flagged. Uses `db.load_analyst_coverage_or_none()`
  (not the plain, offline-sentinel-collapsing `load_analyst_coverage()`).
- **`thesis_reviews` duplicates** — same null-safety rule, keyed on
  `(ticker, inputs_hash)` (a more precise natural key than a synthetic one — two
  reviews sharing an `inputs_hash` are the same underlying inputs re-reviewed).
- **`snaptrade_pending_imports` anomalies** — flags a `snaptrade_txn_id` queued
  more than once among `status="pending"` rows.
- **Impossible-states audit (check 6, added 2026-10-14)** — a different question
  from 1-5: not "is the row-set tidy" but "does prod contain rows that should be
  impossible if the code were correct". Runs Q0 of
  `docs/sql/impossible-states-audit.sql` (31 counts; section E added 2026-10-20) through the read-only
  Postgres function `public.impossible_states_q0(p_closed date[])`
  (`docs/sql/impossible-states-function.sql`, applied by hand in Supabase, and
  GENERATED from Q0 by `scripts/gen_impossible_states_function.py` — a test fails
  if it drifts), called via `db.run_impossible_states_q0`. `p_closed` is
  `constants.NYSE_HOLIDAYS`, so the SQL carries no calendar copy. The pure
  `stock_analyzer/impossible_states.py::classify` compares each count with the
  post-cleanup baseline of 2026-10-14: **zero** checks warn on any row,
  **frozen** checks (C3, C7, C8, C9, D5 — explained rows that must not grow)
  warn above their baseline, **accruing** checks (A3, C1, C2 — can grow without
  a defect and can't be told apart from one by count; A3 still contains the open
  fabricated-technical-50 fallback) never warn and are reported beside their
  baseline. The function also returns a `_V` row carrying a hash of Q0's logic,
  which must equal `impossible_states.Q0_VERSION`, so a function applied before
  a Q0 edit is reported as stale. Q0's threshold literals (65, 75, 15.05, 20, 7)
  are pinned to `constants.py` by a test, so a changed constant forces a Q0 edit
  and re-apply. A run that could not execute (function not applied, rpc
  failure, read-only session) reads `unknown`, never `ok`. First run of this
  audit (manual) found five prod defects, fixed in `ff5ef85`/`3ab4d59`.
  **Section E (2026-10-20, app-trust item 2)** recomputes stored scores from
  their parts: **E1** `score_history.composite` vs 0.25t+0.35bq+0.30val+0.10s
  (unmeasured = 50; ETF-shaped rows with neither bq nor val excluded), **E2**
  `recommendations` (weights v2) implied sentiment outside 0-100 — both zero
  checks, 0 rows on the 2026-10-19 owner SQL, weights pinned to
  `COMPOSITE_WEIGHTS` by a test — and **E3** a trade marked
  `followed_signal = 'yes'` against the opposite Buy/Sell signal (accruing, not
  yet baselined; flip to frozen at the first run's count).
- **Held tickers with no curated sector (check 7, added 2026-10-20)** — held
  names missing from `portfolio.TICKER_SECTORS` (warn, names them). Such a name
  falls back to the provider sector, or "Other" when that is a placeholder, and
  the sector ceiling / macro sector gate can't run for an unclassified name.
  Holdings unreadable → `unknown`.

`run_all_checks()` wraps each check in its own try/except so one raising degrades
to a single `unknown` finding naming which check failed, never poisoning the
others — mirrors `cron_runner.py::_run_maintenance`'s own per-sub-job isolation.

**Companion write-time fix, same phase:** `db.add_account_flow` (the manual
"Add Flow" entry path) now calls `stock_analyzer/util.py::is_duplicate_account_flow`
before inserting — rejects an insert matching an existing manual row's
`(flow_date, flow_type, amount, note)` within `ACCOUNT_FLOW_DEDUP_WINDOW_SEC` (10)
seconds of its `created_at`, closing the exact re-inflation-of-`net_contributed_capital`
bug class already fixed for the broker-sourced writer (`save_account_flows`) on
2026-08-24. Fails safe by construction: a failed/`None` read from
`load_account_flows_for_dedup_check()` is treated by the pure decision function as
"no recent rows" (`for row in recent_rows or []`), so the guard degrades to a
silent no-op — never blocks, never raises, never corrupts a legitimate insert.

**`tests/test_system_health_inventory_completeness.py` (added 2026-09-21)** is a
structural guard on check ②'s `_INVENTORY`, added after the 2026-09-21 code audit
found the SAME class of gap twice in a row — a cron-written table
(`account_daily_snapshots`, `score_history`) shipping with zero `_INVENTORY` row,
making a silent write failure or an un-applied DDL invisible on this page. Rather
than rely on remembering to update `_INVENTORY` by hand for the next new table, this
test statically parses `cron_runner.py` for every `db.save_*(...)` call, resolves
each called function's target table by parsing `db.py`'s function body for a
`.table("literal")` call, and asserts each resolved table is either registered in
`_INVENTORY` or on a small, reasoned allowlist (`cron_heartbeat`, `alert_state` —
both covered by check ① instead). Fails at test time, not at the next audit, if a
future table is added to `cron_runner.py`'s writes without a matching `_Store` row.

### `stock_analyzer/reference_shelf.py`

Shelf-life registry for the hand-maintained STATIC reference tables (F-238),
rendered as 🩺 System Trust **check ⑤**. **AWARENESS ONLY — nothing here gates a
recommendation, suppresses a pick, or changes a score.** Never raises: a
proprioception layer that can crash the page it reports on is worse than none.
`shelf_status()` is pure (no I/O, no DB) and returns a **list, never `None`** —
this is not a provider that can be "offline", so the offline-sentinel contract
applies PER ROW instead: a row whose source can't be read is graded `"unknown"`
and still rendered, never dropped and never silently `"ok"`.

Two staleness mechanics, because the tables fail two different ways.
**`KIND_AS_OF`** — a membership table with a last-refresh date; stale when age
exceeds `REFERENCE_SHELF_LIFE_DAYS`. Fails as SILENT ABSENCE (a stale universe
stops surfacing names) or a mildly wrong number. Can only reach amber, never
red — it's a chore, not an outage. **`KIND_HORIZON`** — a forward-dated table
that RUNS OUT; stale when runway drops below `REFERENCE_HORIZON_MIN_DAYS`, red
once actually expired. Horizons are always **derived from the table itself**,
never hand-written, so extending the table clears the warning with nothing
second to remember. The macro horizon is the **earliest per-event-series**
expiry, not the global max, so one freshly-extended series can't mask five
expiring ones (`_MACRO_MIN_SERIES_ROWS` = 4 stops a one-off entry becoming a
phantom series that pins the row to a false red).

**The `as_of` rule, clarified 2026-08-16:** `as_of` = the last *deliberate
curation*. Mechanical ticker renames don't count. But a documented review
concluding **"no change needed" DOES earn a new date** — the date records that a
human reconsidered the membership, not that it changed, and any other reading
makes CHURNING a roster the only way to clear the warning, which would degrade
the very tables the check protects. The bar is evidence, not outcome.

**DB-first `as_of`, added 2026-09-01 (F-262, App Settings Commit 1).** For the
three tables migrated to the `reference_tables` DB layer
(`sector_universe`/`discovery_universe`/`sector_candidates`), `shelf_status()`
now tries `db.load_reference_table(name)` first and reads its `as_of` when
present, falling back to the hardcoded code-recorded date only when the DB has
no row yet (pre-DDL, or offline) — so an un-migrated or not-yet-seeded table
keeps telling the truth exactly as before. The other three registry entries
(`sp500_sector_weights`, `macro_event_calendar`, `nyse_calendar`) are untouched
and never call the DB, asserted by a dedicated test.

### `stock_analyzer/asset_type.py`

New 2026-09-27 (Phase 1 of the ETF/multi-asset architecture review, F-280;
`docs/plans/etf-multi-asset-support.md`). Single-source vocabulary module so
every consumer (`data.py`, `bundle_loader.py`, `broker_sync.py`, `db.py`)
classifies "is this a stock or a fund" the same way instead of each inventing
its own check — deliberately NOT in `constants.py` (these are enum labels,
not decision thresholds). Three pure functions, all fail-safe toward
`"stock"` (an unrecognized input is NEVER classified `"etf"`):
`from_quote_type(quote_type)` (yfinance `.info["quoteType"]` — `"ETF"`/
`"MUTUALFUND"` → `"etf"`), `from_broker_kind(kind)` (SnapTrade
`instrument.kind` — only `"etf"` → `"etf"`, `"adr"` stays `"stock"` since an
ADR is an individually-scoreable company), and `normalize(raw)` (coerces any
persisted/legacy DB value, `NULL`/anything not exactly `"etf"` → `"stock"` —
the backfill helper `db.py`'s loaders call for a pre-migration row). Not
wired into any scoring/gate decision yet — Phase 1 is classification +
capture plumbing only; Phase 2 is where a consumer acts on this label.

### `stock_analyzer/etf_scoring.py`

New 2026-09-27 (Phase 2 of the ETF/multi-asset architecture review, F-281;
`docs/plans/etf-multi-asset-support.md`). Gives a held ETF/fund a real
Strong Buy/Buy/Hold/Sell verdict, replacing Phase 0's permanent
"❔ Verdict Withheld" wherever the new gate passes. Deliberately a NEW module
rather than grown inside `scoring.py`/`fundamentals.py`, so it carries its own
review history rather than inheriting theirs. Five pure functions, all owner-
approved policy values read from `constants.py` (`ETF_COMPOSITE_WEIGHTS`,
`ETF_EXPENSE_RATIO_CHEAP_PCT`/`_EXPENSIVE_PCT`, `ETF_COST_SCORE_FLOOR`,
`ETF_AUM_THIN_FLOOR_USD`):

- **`etf_available(etf_facts)`** — the availability gate: `True` only when
  `net_expense_ratio is not None`. Without a known cost, only technicals
  would drive a verdict — the same "manufactured Buy on technicals alone"
  risk this app avoids everywhere else — so a missing expense ratio keeps
  the ETF on Phase 0's honest withhold instead.
- **`expense_ratio_score(net_expense_ratio_pct)`** — 0-100 cost-quality leg.
  At/below `ETF_EXPENSE_RATIO_CHEAP_PCT` → ceiling 100; at/above
  `ETF_EXPENSE_RATIO_EXPENSIVE_PCT` → `ETF_COST_SCORE_FLOOR` (25, not 0 — a
  high fee is a real permanent drag, not a disqualifier on its own); linear
  between. `None` in → `None` out.
- **`etf_composite(technical_score, cost_score)`** — weighted 0-100 via
  `ETF_COMPOSITE_WEIGHTS` (70% technical / 30% cost), same rounding
  convention as `scoring.combined_score`. The 70/30 split is deliberate: cost
  is a near-static number, so keeping it a minority weight means the verdict
  still moves with market conditions day to day, while still capping an
  expensive-but-technically-hot fund below where a cheap fund at the same
  technical reading would clear Buy.
- **`etf_recommendation(score)`** — reuses `scoring.recommendation()`
  UNCHANGED for label/color/icon/threshold boundaries (the same
  `COMPOSITE_STRONG_BUY`/`BUY`/`HOLD`/`SELL` cutoffs as equities — no
  ETF-specific thresholds in this phase, deliberately, pending real-holdings
  eyeballing post-ship), swapping in ETF-appropriate rationale text so it
  never claims a fundamentals/revenue/earnings analysis that never happened.
- **`etf_aum_thin(total_assets)`** — awareness-only flag, `True` when known
  and below `ETF_AUM_THIN_FLOOR_USD` ($50M). Computed on every ETF bundle;
  never feeds the composite or gate, never read by `risk_advisor.py`/
  `exit_advisor.py`. **Wired into 🏠 Home's "Research a Stock" widget's Key
  Context bullet since Phase 4, 2026-09-27 (corrected 2026-10-02, audit
  finding H4 — this previously said "wired into nothing yet" and, in a
  separate row, named the wrong page for the Phase 4 caption; both are
  stale, Phase 4 shipped this same window).**

Business quality and valuation stay dropped from the ETF composite entirely
(structurally unmeasurable — no revenue/margins/P/E for a fund); sentiment is
also deliberately excluded (for a broad ETF, news is generic market/macro
noise, not fund-specific signal). Wired into `bundle_loader.load_bundle`
(additive `etf_available`/`etf_cost_score`/`etf_total`/`etf_rec`/
`etf_aum_thin` keys, computed only when `asset_type == "etf"`) and
`portfolio.build_portfolio_df` (a held ETF's `Score`/`Signal` resolve from
`etf_total`/`etf_rec` when `etf_available` is true, otherwise Phase 0's
withhold still applies — a stock's own scoring path is untouched).
`daily_briefing.py` independently excludes `asset_type == "etf"` from
`new_picks`, so an ETF cannot become a new-pick candidate regardless of this
module's output — existing/held ETFs only in this phase.

### `stock_analyzer/reference_data.py`

Pure decision layer for App Settings (F-262, 2026-09-01) — the UI-managed
version of the three ticker-roster reference tables above. Owns three things,
deliberately kept out of `app.py` and out of `db.py` (which stays I/O-only):

- **`canonicalize(payload)`** — the deterministic normal form (sort bucket
  keys, sort + upper-case every ticker) a payload is reduced to before its
  content hash is compared. This is the entire mechanism that makes a save's
  `as_of` a side effect of a REAL delta rather than an independently settable
  date — reordering or re-casing a roster is never mistaken for a refresh.
- **`resolve_universe(name)`** — single-source, NO-FALLBACK read: raises
  `ReferenceDataUnavailable` when `db.load_reference_table` returns `None`
  (DB unreachable / pre-DDL / RLS misconfigured) OR when the payload is empty
  (every bucket has zero tickers) — an empty roster is deliberately never
  treated as "a legitimately empty universe," since "scanned nothing, found
  nothing" is indistinguishable from a clean bill of health, the single most
  dangerous output this feature could produce. Payload and `as_of` are always
  returned together from the same read, so no caller can ever have them
  disagree. `resolve_universe_or_none()` is the non-raising counterpart every
  real caller actually uses, to render its own fail-loud banner or cron
  handler rather than catching an exception at each call site.
- **`validate_payload(name, payload, existing_bucket_keys)`** — the structural
  rules a proposed edit must pass before a save: the v1 **bucket/sector
  structure lock** (the payload's key set must exactly match the current one
  — protects `portfolio._DIVERSIFY_TO_DISCOVERY`'s cross-table key coupling
  without needing a live rename-orphan guard), and, for `sector_candidates`
  specifically, that every ticker's `portfolio.TICKER_SECTORS` value equals
  the bucket key it's being placed under (bucket-key EQUALITY, not mere
  presence — tightened after a Commit-1 review found presence-only checking
  would let a ticker be UI-placed into the wrong sector bucket, silently
  breaking the same invariant `tests/test_portfolio.py` enforces in CI).
  Provider/network ticker-EXISTENCE validation is NOT here — that belongs to
  the editing page, which needs the offline-blocks-the-save UX this module
  doesn't own.

**Redline (unchanged from the design doc, `docs/plans/app-settings.md`): this
module and everything it resolves is INPUT-SET data — which names a rule is
applied to — never a decision rule itself.** No threshold, weight, or gate
lives here or is ever editable through the page this module backs.

**As of Commit 2 (`63c5bc8`), every real reader of `SECTOR_UNIVERSE`/
`DISCOVERY_UNIVERSE`/`_SECTOR_CANDIDATES` goes through this module** —
`scanner.scan_sectors`, `portfolio.diversifying_candidate_pool`/
`diversification_recommendations`, `home_risk_synthesis.build_correlation_bundle`,
`discovery_universe.discovery_tickers`, `ticker_liveness.sweep`, the `scan`
cron lane, and ~11 `app.py` sites. The three hardcoded dicts still exist in
their source files as source-of-truth-until-cutover (a staged, deliberately
separate Commit 3 deletes them once the DB seed is verified in production) —
every function that reads them gained an optional parameter whose `None`
default is a unit-test convenience ONLY, never hit by a real caller.

### `stock_analyzer/ticker_liveness.py`

Weekly liveness sweep over the three curated rosters (`SECTOR_UNIVERSE` ∪
`DISCOVERY_UNIVERSE` ∪ `_SECTOR_CANDIDATES`, ~230 unique), run as sub-job ⓪ of
the Saturday `maintenance` cron lane (F-241). **AWARENESS / CHORE ONLY — never
gates a recommendation, suppresses a pick, or changes a score.** Exists because
`reference_shelf.py` measures a roster's AGE, which structurally cannot detect
ticker ROT: on 2026-08-16 `CFLT` was found delisted inside a table the age clock
rated **green** at 79d.

**Two-stage by design.** One batched fetch screens the whole roster; if fewer
than `TICKER_LIVENESS_MIN_BATCH_HEALTH_PCT` of names resolve it returns
`"inconclusive"` and reports **no** dead-ticker verdict — the false positive
being defended against (a rate-limited or down provider) hits the entire batch
at once and is therefore measurable inside a single run. Above the floor, only
the handful of suspects escalate individually through the multi-source
Finnhub→yfinance→FMP layer; a miss across **every** provider is the semantic
"unknown symbol". Yahoo's literal 404 is deliberately NOT parsed (yfinance
swallows it, and reaching it directly means depending on an unofficial
crumb-gated endpoint). Confirmation is in **space** (across providers, one run)
rather than in **time** (across weeks) — the latter would need persistence,
coupling a roster-rot check to the very DB whose outage F-239 addressed, and
would delay a true finding by a week.

**Offline contract:** returns `None` — the sentinel — ONLY when the sweep could
not run at all (the batch raised). `"inconclusive"` is a RESULT, not an absence;
callers branch on `is None` separately. The batch is bounded by a module-local
wall-clock cap (`_SWEEP_WALL_CLOCK_CAP_SEC`, an operational knob on the
`system_health.py` precedent, not investment policy) reusing the provider
layer's `_call_with_timeout`, which ABANDONS a hung worker — a plain
`with ThreadPoolExecutor(...)` would block on it at `__exit__` and defeat the
timeout entirely.

**Reporting invariants (cron_runner):** sub-job ⓪ runs BEFORE the DB sub-jobs,
because ① can return early on a Supabase outage and a check needing no DB must
not be starved by one. **A dead ticker is a CURATION CHORE, never a lane
failure** — it never touches `failures`/`rc`/`_notify_failure`, because a red
maintenance heartbeat must keep meaning "the lane died". Only an exception *in
the check itself* fails the lane. Emails **only on a finding** — never a weekly
all-clear (the heartbeat already proves the lane ran) — but `"inconclusive"` and
the offline sentinel DO email, stating plainly that there is no verdict and why:
silence-because-degraded is a wrong state, not health. `shelf_status()` rides
along with a severity split: an *expired* (`down`) table emails on its own;
merely-aging (`warn`) rows are appended only when an email is already going out.

### `stock_analyzer/snaptrade_client.py`

Thin wrapper over the official `snaptrade-python-sdk` (F-244, SnapTrade broker
sync — `docs/plans/snaptrade-broker-integration.md`). Every public function
returns `None` on any failure (missing credentials, timeout, SDK/API error) —
never raises into caller code, matching the multi-source provider convention
(`project_second_data_source`) rather than a bespoke error contract.
Credentials are env-first then `st.secrets` (mirrors `db._supabase_creds()`),
so the module works identically in the headless Railway `broker` cron and the
Streamlit app. `SNAPTRADE_CLIENT_ID`/`SNAPTRADE_CONSUMER_KEY` are the **only**
two credentials — a **Personal** SnapTrade API key (corrected 2026-08-18: the
original build wrongly assumed a Commercial key with a second `userId`/
`userSecret` pair; SnapTrade's own Dashboard states Personal accounts never
register a user and never send `userId`/`userSecret` on any call — confirmed
by omitting them and getting the same clientId-level auth error as supplying
them). `SnapTradeAuth.personal_api_key(...)` is used, not `commercial_api_key`.
Every SDK call is wrapped in `stock_analyzer.providers.yfinance_provider.
_call_with_timeout` (a worker-thread wall-clock bound) rather than a
`timeout=` kwarg — the installed SDK's convenience methods don't expose one
(confirmed via `inspect.signature()` against all six methods this module
calls; a live `TypeError` caught the original mistake). `_record_error()`
special-cases `snaptrade_client.ApiException` to record `f"{e.status}
{e.body}"` rather than `str(e)` — the exception's default string form leads
with HTTP headers, not the actual JSON error body, which `api_health`'s
120-char truncation was cutting off before ever reaching the useful part.
`api_health.record("snaptrade", ...)` feeds 🩺 System Trust's provider-health
check the same way Finnhub/FMP/Yahoo do (added to `system_health._PROVIDERS`
after a live incident where the recorded source had no display surface at all).

### `stock_analyzer/broker_sync.py`

Pure transform/decision logic (no I/O) sitting between `snaptrade_client.py`
and the `broker` cron lane / `app.py` (F-244). **19 public functions today**
(verified 2026-09-27 — up from 17 with F-280 Phase 1's `position_kinds()` and
`resolve_trade_asset_type()`; grown from an original 5 as F-244a/b/c and F-268
extended broker/income-event handling; this line previously said "Five
functions," caught as doc drift in that day's app-review). The five
documented in full below are the original core set and remain the most
decision-relevant. **`position_kinds(rh_positions)`** (F-280) — sibling of
`normalize_positions` below, same filtering/offline-sentinel contract, but
maps `{TICKER: asset_type}` from SnapTrade's own `instrument.kind` (the
ground-truth classification source — no yfinance guessing needed for a
broker-synced position) instead of share counts; `None` in → `None` out,
`[]` in → `{}` out (a real "broker holds nothing" result). **
`resolve_trade_asset_type(ticker, kinds, bundle_asset_type)`** (F-280) — the
promotion-time precedence a SnapTrade pending-import → logged-trade write
uses to stamp `trades.asset_type`: broker snapshot `kinds` map (ground truth)
→ an already-in-scope live bundle's `asset_type` → `"stock"` fail-safe
default. Three more — `income_event_subtype()` and `dedupe_income_events()`
(both named in passing inside `classify_transactions()`'s own writeup below)
and `parse_robinhood_csv_income()` (named only in the top-of-file module map,
§"stock_analyzer/ tree") — are mentioned but not individually documented
here. The remaining eight (`normalize_positions`/
`diff_position_map`/`drift_dollar_impact`/`split_awaiting_sync`/
`tickers_traded_since`/`decide_drift_banner`/
`find_unreconciled_near_duplicates`/`reconciliation_freshness`) have no
mention here at all — read the source directly for those.

**`diff_positions(rh_positions, port_df)`** — three-bucket drift (rh_only /
app_only / qty_mismatch, tolerance `BROKER_DRIFT_SHARE_TOL`) between live
SnapTrade positions and the app's holdings. Returns `None` (the offline
sentinel) when `rh_positions is None`, never collapsing "couldn't read the
broker" into "checked, no drift." Callers MUST pass **raw, untruncated**
shares (`st.session_state.holdings_df`, not the display-enriched `port_df`,
whose `"Shares"` column is `int()`-cast for the UI — a 2026-08-17 review
finding: Robinhood's routine fractional-share holdings otherwise produce a
permanent phantom `qty_mismatch`). Awareness only — never gates, never
auto-corrects `trades`.

**`map_balances_to_cash(rh_balance)`** — maps a raw SnapTrade balance payload
to `{"cash_balance": float, "note": str}`, matching `account_cash`'s signed
convention (negative = margin debit, the existing account-baseline v4 rule).
`None` in → `None` out; an empty list or a missing `cash` field also returns
`None` rather than fabricating a zero balance.

**`classify_transactions(rh_txns, existing_trades, existing_income_events=None)`**
— classifies raw SnapTrade activities into `new_pending` (BUY/SELL candidates
for `snaptrade_pending_imports`), `backfill_broker_txn_id` (a content-matched
existing `trades` row — e.g. previously CSV-imported — that should have this
transaction's id attached instead of becoming a duplicate pending import),
`income_events` (dividend/interest/fee — **display/trend only**), `flows`
(CONTRIBUTION/WITHDRAWAL only — the sole category allowed to reach
`account_flows`), and `ignored` (a `{type: count}` transparency dict for
everything else, e.g. TRANSFER/OPTIONEXPIRATION). **`income_events` cross-path
dedup (2026-09-11, F-268 follow-on):** the optional `existing_income_events`
param (the app's currently-persisted rows, `db.load_snaptrade_income_events()`)
lets this function suppress a new SnapTrade activity that content-matches an
event ALREADY captured via the other ingestion path (typically a manual CSV
statement import) — matching on canonical subtype (`income_event_subtype()`,
which maps both the Robinhood `Trans Code` and SnapTrade `type` vocabularies
into one shared set) + signed amount + a date within `INCOME_EVENT_DEDUP_
DATE_TOL_DAYS`. A suppressed duplicate is counted under `ignored` as `"<TYPE>
(cross-path duplicate)"` rather than silently dropped. `dedupe_income_events()`
is the read-side sibling backstop (applied in 🧾 Cash Activity and
`capital_vs_margin.reconstruct_daily_cash()`) for rows duplicated before this
existed. **Split-dividend match (2026-10-01):** besides the 1:1 match, both
paths and `reconciliation_freshness()` recognise one live `DIVIDEND` equal to a
statement CDIV + MDIV pair for the same ticker (`_find_split_parts`: exactly one
cash and one manufactured part, cents summing exactly, each within the date
tolerance). Only statement rows can be parts, and they are consumed on match.
Suppressed write-time rows are logged as `"<TYPE> (cross-path split
duplicate)"`. **`canonical_income_events()` (2026-10-01, owner decision)** is
what display and sum consumers read (Cash Activity, Capital vs Margin). It runs
`dedupe_income_events()` and then counts any live-synced, ticker-less, negative
`FEE` row as margin interest (`event_type="interest"`,
`reclassified_from="fee"`), because the account's only genuine fee is the annual
Gold fee. The exception is a live `FEE` that matches a statement `GOLD` row:
that is the Gold fee's twin and is dropped. The DB keeps the raw label. The
chart-side display helpers live in `stock_analyzer/cash_activity.py`. **The Modified-Dietz invariant this function exists to protect:**
`account.py`'s `net_contributed_capital` reads `account_flows`, and a
dividend/interest
credit is performance, not a contribution — routing it there would silently
inflate NCC and suppress reported growth%. `_FLOW_TYPES` and `_INCOME_TYPES`
are disjoint by construction; an unrecognized type falls to `ignored`, never
`flows` (the safe direction). Dedup is two-tier: Tier 1 exact match on
`trades.broker_txn_id`; Tier 2 the same `(date, ticker, action,
round(shares,4), round(price,2))` content-match key F-87's CSV importer
already uses, restricted to `trades` rows that don't yet carry a
`broker_txn_id` (so an already-linked row can never be re-matched by Tier 2).

**Retired 2026-11-12 (TJDate U9b): `annotate_pending_reconciliation`,
`find_pending_match_candidates` and `ticker_share_counts`.** They gave 📥 Pending
Imports a ticker-level "counts match, use Already logged" caption, an
"App: X sh · Robinhood: Y sh" line and a date-tolerant "Possible match" hint. Net
share counts can match while two fills are wrong (GOOGL 10-30), and that advice
led to 172 dismissals. Pending Imports now shows one verdict per pending fill from
the C5 matcher via `stock_analyzer/pending_import_verdict.py` (see that module
and `docs/plans/pending-imports-verdicts-u9.md`). The 2026-08-30 consume-on-assign
lesson (two identical DCA fills, one logged) lives on as its twin rule.

### `stock_analyzer/portfolio_health.py`

Pure-logic module for the 🏆 Health page. No I/O, no Streamlit imports.

**`compute_health_score(port_df, div_score_val, avg_corr, hb_share, fragility, port_risk)`**  
Returns `{overall, grade, grade_label, sub_scores, improvements, n_available, dimension_labels, dimension_icons}`. Computes five sub-scores (each 0–100) and averages to an overall score. Grade bands: A ≥ 80 / B ≥ 65 / C ≥ 50 / D ≥ 35 / F < 35. `improvements` = top 1–2 lowest-scoring dimensions with plain-English action text and a specific named callout (ticker/sector at worst concentration, avg correlation figure, etc.).

**`compute_portfolio_dynamics(port_df, trades_df)`**  
Returns per-position tenure, return efficiency, cohort aggregates, engine alignment counts, and vitality %. Reads first BUY date per ticker from `trades_df` to compute months held; annualised return = `P&L% × (12 / months_held)` (clamped to ≥ 0.5 months). Verdict tiers derived from `COMPOSITE_BUY` / `COMPOSITE_HOLD` / `COMPOSITE_SELL`. Zero API calls.

**`compute_health_score(..., decision_lines=None)` (F-384, 2026-12-25).** The concentration line stays `sector_no_trim.health_line`; the four other improvement lines come from `decision_lines[key]` (built by `health_decisions.build`), else `health_decisions.offline_line(key)`; each improvement carries `refresh`. `below_buy_lists(port_df)` holds the one `Score >= COMPOSITE_BUY` comparison shared by the Signal Integrity sub-score and its line. Grade and sub-scores are unchanged by `decision_lines`.

**Session state consumed (read-only):** `_port_df_enriched`, `_div_score_cache`, `_avg_corr_cache`, `_highbeta_share`, `_fragility_cache`, `_port_risk_cache`, `trades_df`; for the F-384 decision lines (through `health_decisions.build`, read with `get_or_offline`): `_risk_advisor_recs_cache` (raw), `_group_cap_cache`, `_corr_add_blocks_cache`, `_new_position_budget_cache`, and 🏠 Act Today's verified read (`_verified_act_today_read`).

### `stock_analyzer/health_decisions.py` (F-384)

Pure gate module for 🏆 Health's improvement lines: `beta_line`, `correlation_line`, `score_line`, `spread_line`, `offline_line`, `concentration_withheld`, `build(*, recs, beta_decision, group_read, add_view, budget, today, read, port_df)` → `{dimension: {"text", "refresh"}}` (plus `"concentration"` only when withheld). Relays, never decides: beta from `tuneup_decision` / `risk_card_decision`, correlation from `cluster_watch` (group line + add pauses incl. the left-out list), score sales per name from `held_sell_relay.decide` with the exit / trim split from `act_sell_cover`, the sector trim plan from `sector_cap_cover.plan_rows`; a changed / unread book withholds every line that reads Home's frame (`stale_withhold.text`, refresh True). Thresholds only from constants (`COMPOSITE_BUY`, `COMPOSITE_HOLD`); never raises.

### `stock_analyzer/portfolio_intelligence.py`

Pure-logic module for the 🧩 Intelligence page (Concept B, "Portfolio-as-One Positioning Intelligence" — next-evolution roadmap Phase 2). No I/O, no Streamlit imports. Grows one panel per sub-wave; only one panel exists as of this writing.

**`correlation_clusters(corr_df, weights=None, threshold=CORR_HIGH_PAIRS_THRESHOLD, danger_threshold=CORR_DANGER_PAIRS_THRESHOLD)`**  
Groups tickers into transitive correlation clusters via plain-Python connected-components over the existing pairwise correlation matrix (`portfolio.correlation_matrix()`, published to `_corr_df_cache`) — no scipy/sklearn/networkx dependency, no new constants (reuses the two existing thresholds). A-B and B-C both flagged (≥ `threshold`) implies A, B, C are one cluster even when A-C isn't itself flagged. Singletons excluded — only clusters of 2+ members returned. Each cluster: `tickers`, `size`, `avg_internal_corr` (mean of every pair INSIDE the cluster, not just the edges that formed it), `combined_weight_pct`, `tier` (`"danger"` if any internal pair ≥ `danger_threshold`, else `"warning"`). Sorted by combined weight descending (or size descending when `weights` is `None`). Never raises.

**`risk_budget(held_data, weights, trading_days=252)`**  
Euler / marginal-contribution-to-risk decomposition of REALIZED portfolio volatility. Rebuilds its own jointly-aligned returns frame from `held_data` price history (does NOT accept the cached `_corr_df_cache` — the volatility calc and the correlation calc must come from the exact same date alignment, or the covariance model would be internally inconsistent). `vol = returns.std() * sqrt(trading_days)` (annualized) per ticker; `Sigma = np.outer(vol, vol) * corr`; portfolio variance = `w @ Sigma @ w`; each position's risk contribution = `w_i * (Sigma @ w)_i / portfolio_vol`, so `Σ risk_pct ≈ 100` by construction. Returns `{"positions": [{"ticker", "weight_pct" (original capital weight, not renormalized), "risk_pct", "vol_annualized_pct", "risk_to_weight_ratio"}], "portfolio_vol_annualized_pct", "n_included"}`, sorted by `risk_pct` descending. No new constant — deliberately no "outsize risk" flagging threshold, just the plain numbers. Never raises.

**`factor_tilt(held_data, weights, factor_returns, min_overlap_days=20)`**  
Directional style-factor exposure via returns-based correlation (NOT a regression/beta model, per the plan's explicit instruction to reuse "the existing correlation infrastructure"). Pearson-correlates each held position's daily returns against each factor-proxy ETF's returns (`factor_returns`, already fetched by `app.py::_fetch_factor_etf_returns()` — this module stays pure/no-I/O, the network fetch happens in `app.py`). A (ticker, factor) cell requires ≥ `min_overlap_days` (20, mirrors the existing empirical-correlation minimum in `risk.py`'s rate-sensitivity feature) overlapping trading days or it's `None` — never a correlation fabricated off too little data. Returns `{"positions": [{"ticker", "weight_pct", "correlations": {factor: float|None}, "dominant_factor", "dominant_corr"}], "portfolio_tilt": {factor: float|None}, "n_included"}`; `portfolio_tilt` renormalizes weights among only the tickers with a valid correlation for that specific factor (a ticker missing one factor's column doesn't zero-drag it). Tickers with zero usable correlations across all factors are excluded from `positions` entirely (not just from `n_included`) — a row that's blank everywhere isn't a position "included" in this panel. Directional/noisy at small portfolio sizes — realized/historical only, not a forecast.

**Session state consumed (read-only):** `_corr_df_cache` (clusters only), `_last_held_data`, `_port_df_enriched` (for the ticker→weight map). Factor Tilt additionally caches its own fetch+calc result in `_pi_factor_tilt_cache` (button-gated — the only Intelligence panel that costs a new API call, so it doesn't auto-fire on page load).

### `stock_analyzer/behavioral_fingerprint.py`

Pure-logic module for the 🧬 Behavioral Fingerprint tab on 🎯 My Edge (Concept A v1, next-evolution roadmap — Buy-side only; exit-side TRIM/EXIT patterns are out of scope, see the F-192 audit below). No I/O, no Streamlit imports. Every function returns `None` when either compared bucket is below `BEHAVIORAL_MIN_SAMPLE_N` — never presents a directional finding at small N. Reuses `recommendations_history.match_recs_to_trades()` as the sole matching mechanism (not a parallel logger), scoped by the caller (`app.py`) to actionable rec_types only (`new_pick`/`add_winner` — `buy_candidate` excluded, same scoping as the F-192 audit).

**`momentum_recency_pattern(matched, min_n, meaningful_delta_pp=5.0)`**  
Median-splits actionable recs by `momentum_score` (already known at signal time — zero new price fetches) and compares action_rate between the high-momentum half and low-momentum half. `meaningful_delta_pp` (`BEHAVIORAL_MEANINGFUL_ACTION_RATE_DELTA_PP`, 5.0) is display-copy only — decides whether the returned `direction` reads `"chases"`/`"fades"`/`"flat"`, never whether the card renders at all. Returns `{"high", "low", "delta_pp", "direction"}` or `None`.

**`conviction_tier_pattern(matched, strong_buy_floor, min_n)`**  
Compares action_rate between Strong Buy (`composite_score >= strong_buy_floor`, caller passes the existing `COMPOSITE_STRONG_BUY`) and plain Buy actionable recs — tests whether the investor actually acts more on higher-conviction calls, as rationally expected. Returns `{"strong_buy", "buy", "delta_pp"}` or `None`.

**`opening_window_pattern(enriched, opening_window_min, min_n)`**  
Compares average SPY-adjusted `alpha_pct` between acted+graded recs whose matched trade's `traded_at` (caller pre-converts to US/Eastern) falls within `opening_window_min` minutes of the 9:30 ET open vs. later in the day. Does no timezone math itself — the caller (`app.py`) parses `traded_at` with `pd.to_datetime(..., utc=True).tz_convert("America/New_York")` per the established mixed-offset-parsing convention, wrapped per-row in try/except. Opportunistically reuses `_pac_enriched` (Predictive Analytics' session cache) rather than triggering its own live-price/SPY fetch — shows a "visit Predictive Analytics first" prompt when that cache is absent. Returns `{"opening", "later", "delta_pp"}` or `None`.

**Session state consumed (read-only):** none directly (patterns 1/2 load `recommendations`/`trades` fresh via `db.load_recommendations()`/`st.session_state.get("trades_df")`); pattern 3 opportunistically reads `_pac_enriched` if present.

### `stock_analyzer/portfolio.py` — correlation sample-size diagnostic (F-246)

**Update 2026-11-25 (CorrYoung, F-322; plan `docs/plans/corr-young-holding.md` §7):** `correlation_matrix` / `correlation_coverage` now delegate to the gate module `stock_analyzer/corr_window.py`. A holding with fewer than `CORR_MIN_OBS_TRUSTED` daily returns (one definition, `risk_window.classify_holdings`, shared with the book risk series) is LEFT OUT of the matrix and named in `coverage["left_out"]`; the remaining pairs are measured **pairwise**, each on its own shared session dates (an aligned book gives the same matrix as before). Coverage keeps its old keys (`n_tickers` / `shortest_*` / `lengths` still describe every holding with prices) and adds `left_out`, `n_obs_max`, `min_returns`; `n_obs` now means the fewest shared returns behind any measured pair. `corr_window.view_state` (full / partial / withheld / none / unknown) is the one decision of what a screen may show. The listwise text below is history; the "thin sample pushes correlations toward zero" premise in it was wrong (true only at 0 shared days) and is corrected here. `corr_coverage_n` in `portfolio_risk_snapshots` (§6.48) changes meaning from 2026-11-25 to the fewest pairwise shared returns, young holdings left out (same value on an aligned book; no version column). `_close_series_map` no longer feeds the matrix.

**`correlation_matrix(held_data)`** builds the daily-return correlation matrix every correlation surface reads (published to `_corr_df_cache`). It uses **listwise deletion** — `pd.DataFrame(series).dropna()` across every ticker at once — so the matrix is computed on the **intersection of all histories**. One short or degraded fetch therefore thins the sample for *every pair in the book*, and a thin sample pushes correlations toward zero, which renders as diversification the user does not have. This is load-bearing: the same matrix feeds the diversification score and classification, the 🧩 Intelligence correlation clusters, F-230 Correlation Under Stress, the Diversification Advisor's ADD recommendations and F-245's stop-out clustering.

**`correlation_coverage(held_data)`** (new, F-246) makes that sample size visible. Returns `{n_tickers, n_obs, shortest_ticker, shortest_len, longest_len, lengths}` — `n_obs` being the daily returns shared by *all* holdings (`len(intersection) − 1` for `pct_change`), and `shortest_ticker` naming the holding with the shortest history (usually, but not provably, the pin — with disjoint indexes every history can be equally long while the intersection is still empty). Returns `None` on the primary empty-matrix condition (fewer than 2 usable histories) — not the only one: two histories with disjoint date indexes give a coverage dict with `n_obs == 0` but an empty matrix, so empty-matrix is a strict superset. Computes no correlation and gates nothing.

**`correlation_flat(corr_df, held_tickers, corr_coverage)`** (F-299, 2026-10-13) names held tickers whose price never moved over the sample (NaN diagonal; answered only on 2+ shared returns, else `None`). Disclosure only -- such a name drops out of `diversification_score`'s average and is captioned on 🔗 Risk Analysis, but never fails `correlation_claim_verified`. `diversification_score` itself returns `score`/`avg_correlation` = `None` when no pair is finite, never the old 50.0 fallback.

Both read **`_close_series_map(held_data)`**, deliberately shared: a coverage figure computed off a different input set would be worse than no figure at all. Do not duplicate that extraction.

**`correlation_unchecked(corr_df, held_tickers)`** (new, F-290, 2026-10-09) answers a different question from `correlation_coverage` and must not be folded into it: *which held tickers are absent from the matrix entirely.* `_close_series_map` silently skips any ticker whose history is `None`, empty, or missing a `Close` column, so that ticker never enters `corr_df` and can never appear in a `risk_pair` — which made both correlation add-gates (G-25, G-26) read it as **"checked, and clean."** The blind spot is partner-side only: an unpriceable ticker is never an add candidate itself (a `None` bundle never reaches `held_data`; a bundle without `current_price` is dropped by `build_portfolio_df` as `no_price_data`; both add lanes iterate `port_df`). The real failure is a priced, add-eligible A on a ≥0.80 pair with unpriceable B, whose add proceeds with no disclosure. Three-state: `None` on bad input/exception, `[]` when every held ticker is a matrix column, else the sorted uppercase missing tickers. **Deliberately NOT an extension of `correlation_coverage`**, which only sees `held_data` and is therefore structurally blind to the most common drop path (a fully-failed load never reaches it at all), describes *inputs* rather than what the matrix contains, and whose `None` means something else. **`correlation_claim_verified(corr_unchecked, corr_coverage)`** (new, F-291, 2026-10-09) is the stricter sibling every site that **PERSISTS** a correlation claim must use. **The rule it encodes: screens disclose, records withhold** — a caption is corrected by the next render, a graded baseline is not. Returns `True` only when `corr_unchecked` is a list/tuple of length 0 **AND** `corr_coverage["n_obs"]` is a real `int` (rejecting `bool` — `True`/`False` are `int` subclasses — plus `None`, `str` and NaN) that is `>= CORR_MIN_OBS_TRUSTED`. Never raises. Deliberately **not** `not corr_unchecked`, which would read `None` ("couldn't check") as verified. **The `n_obs` leg is load-bearing, not defensive:** a held ticker with a short or non-overlapping history collapses the listwise intersection, so `correlation_matrix` returns a non-empty but entirely-NaN matrix and `diversification_score`'s `avg_corr … else 0.0` fallback scores it 50 — clearing `DIVERSIFY_WELL_PCT` and labelling the book "Well Diversified" from **zero** shared observations, while `correlation_unchecked` reports `[]` because every ticker genuinely is a column. Reproduced in the venv; a coverage-only guard does not catch it. First consumer: `portfolio_thesis._classify_correlation`, which degrades to `"unavailable"` and sits **before** the new-cluster branch (strict ordering — a partial-coverage day withholds even when a cluster was found). `CORR_MIN_OBS_TRUSTED` therefore now gates persistence as well as the display warning, while still gating no recommendation. Note it requires a plain Python `int`: `numpy.int64` is rejected, which is the safe direction but silent, so `correlation_coverage`'s return type is pinned by a test.

`correlation_coverage` stays diagnostic-only and gates nothing; `correlation_unchecked` is decision-**adjacent** — read by the G-25/G-26 disclosure caption, and it suppresses nothing. Produced once inside `home_risk_synthesis.build_correlation_bundle` (new `held_tickers=` kwarg, new `corr_unchecked` return key, `None` on omission and on the `except` path), travels the `_home_synth_cache` bundle as `"_corr_unchecked"` (`_SYNTH_SCHEMA_VER` **11 → 12**) and the Brief as a pure `grow_today["corr_unchecked"]` passthrough, surfacing via `pair_add_gate.unchecked_disclosure()` as one caption under Grow Today. Known limitations, deliberate: a ticker present in the matrix with all-NaN correlations (a zero-variance/cash-like series) is not reported, nor are partial per-pair NaNs.

**`CORR_MIN_OBS_TRUSTED = 20`** — **moved to `constants.py` on 2026-10-12, value unchanged** (owner decision D1, audit A-H1/A-H2; see its row in the constants table). This paragraph previously called it "a display-only measurement floor… never whether a recommendation fires", and that had stopped being true: it decides what may be persisted (F-291/F-292), whether Home's chip may read "All Clear" (F-295), whether a correlation add-gate's empty map reads "couldn't check" (F-294), and whether a 🧬 Structural Scan may be saved as G-25's baseline (A-H1). `portfolio.py` imports it into its own namespace so `portfolio.CORR_MIN_OBS_TRUSTED` and module-attribute monkeypatches keep working. **Read it only through `portfolio.correlation_sample_state`** (one predicate since 2026-10-12, replacing five drifting copies). The value reuses the app's existing "≥20 overlapping trading days" empirical-correlation minimum (`portfolio_intelligence.factor_tilt`'s `min_overlap_days`, mirroring `risk.py`'s rate-sensitivity floor) rather than introducing a new number.

**Correlation record and claim guards (2026-10-12, audit 2026-10-11 A-H1/A-H2/A-M1/A-M3).** Two predicates, never re-derived at a call site: `portfolio.correlation_sample_state(corr_coverage)` → `"trusted"`/`"thin"`/`"unknown"` (the one answer to "is the sample thin?"; replaced five copies, `35c89ad`) and the stricter `portfolio.correlation_claim_verified(corr_unchecked, corr_coverage)` (every holding present AND a trusted sample) for anything persisted or affirmatively "clean". **Records withhold:** `cluster_add_gate.baseline_write_allowed` gates the 🧬 Structural Scan's run + save (F-296); the 🎯 regime scenario (`db.save_regime_scenario_cache`) and 📅 catalyst stress narrative (`db.save_catalyst_stress_cache`) are gated the same way in `app.py` — button disabled, click guarded with `and <flag>` (a click's own rerun still returns True), save under the flag (F-298). **A SELL withholds:** `diversification_recommendations(..., *, corr_coverage)` — required, keyword-only, no default — converts a danger-tier `PAIR_RISK` trim into `{"type": "PAIR_RISK_WITHHELD", "urgency": "info", "withheld_reason": "thin_sample"|"sample_unknown", "n_obs", "min_obs", ...}` when the sample is not `trusted` (sample size only — not missing holdings, owner D4); `risk_pairs`, REDUCE and ADD are untouched, so G-26's pause still fires (F-297; `_SYNTH_SCHEMA_VER` 14 → 15). **Screens disclose:** five correlation-derived "all clear" lines (Signals & Advice "well balanced", Risk Analysis "no highly correlated pairs", Intelligence "no correlated clusters", Blast Radius "no strongly-correlated names", the catalyst "nothing overlaps your weak points") render only when `correlation_claim_verified` is True, else an `st.info` stating only what the empty result means (F-298). Wording comes from `util.correlation_record_withheld_note(corr_unchecked, corr_coverage, *, subject)` — returns `None` exactly when the verifier passes, so caption and gate cannot disagree; names a ticker as the cap only when provable (`shortest_len == n_obs + 1`); points an unconfirmed reading at 🏠 Home's 🔄 Refresh Signals — and `util.pair_trim_withheld_note(rec)` for the withheld-trim card. Every flag reads its two caches with a plain `.get()` (never `or []`), pinned by `tests/test_structural_baseline_write_gate.py`, `tests/test_pair_trim_withheld.py` and `tests/test_corr_record_screens.py`.

**Wiring — the coverage figure is PRODUCED beside the matrix, never at render time.** `correlation_coverage(held_data)` is called in `app.py` inside the same `try` as `correlation_matrix(held_data)`, from the same `held_data`, and published to **`_corr_coverage_cache`**; the `except` sets it to `None` (offline sentinel, never a fabricated count). It also travels in the `_home_synth_cache` bundle as `"corr_coverage"` immediately beside `"corr_df"`, restored with `.get()` and republished on the memo-hit path — so both keys are always written together and the coverage figure always describes the matrix actually on screen. `_SYNTH_SCHEMA_VER` was bumped **6 → 7** for that bundle key. **This wiring is the point, not an implementation detail:** computing coverage at render time reads *live* `held_data` while `corr_df` may be a memoized matrix built on an earlier run's histories (the memo signature keys on holdings/date, not on price histories), so a thin matrix whose fetches had since recovered would render as "sample is fine" — the exact inverse of the figure's purpose. Same producer-threaded shape F-230's `n_window_days`/`too_short` uses. Consumers must read the cache, never recompute.

**Session state published:** `_corr_coverage_cache`. **Consumed by:** 🔗 Risk Analysis → 📊 Dashboard (the caption / sub-floor `st.error` beneath the diversification classification) and F-245's 🧯 After My Rules stop-out clustering line, which uses it to withhold any conclusion from a thin-sample correlation.

**`forward_sim.max_pairwise_corr(tickers, corr_df)`** (added with F-246) is the sibling of `mean_pairwise_corr`; both share `forward_sim._pairwise_values()`. It exists because `CORR_HIGH_PAIRS_THRESHOLD` is a **per-pair** constant and a mean cannot support a flat negative: a subset holding one duplicated pair (0.77) among several near-zero pairs averages far below the threshold, so denying duplication on the mean under-alarms on a protective surface. Use the mean to *describe* a set, the max to *deny* that duplication exists. F-245's clustering verdict gates its "correlation is not the driver" line on the max, and gates the opposite branch on a non-empty `risk_pairs` intersection rather than on `max >= threshold` (the max is 2dp-rounded off an already-3dp-rounded matrix while `diversification_score` tests unrounded, so a 0.647 pair could otherwise trip a claim the Dashboard contradicts).

**Known-open (deliberate) — SUPERSEDED 2026-11-25 by CorrYoung (F-322: pairwise, young holdings left out; see the update at the top of this section):** the listwise strategy itself is unchanged. Moving to pairwise-complete correlation would change a shared decision input across all the surfaces above — a behaviour change needing its own design + review pass, not a cleanup. F-246 ships the measurement so that question can be settled with data. Also unchanged: the Dashboard's "weighted avg pairwise **6-month** return correlation" caption, so a mid-range sample (say 40 observations) renders a clean coverage caption directly beneath a line claiming a 6-month window. Nothing is fabricated — the count is always printed immediately below — but a window-aware caption, or a second softer tier at the requested-window level, is a real follow-up.

### `stock_analyzer/attribution_readiness.py`

Pure-logic data-readiness audit for **E2 alpha attribution** (F-247), rendered in the 📊 Alpha Attribution expander on 📊 Predictive Analytics. No Streamlit, no DB, no network. **Introduces no thresholds** — it reports numbers and lets the reader judge. The `ALPHA_ATTRIBUTION_MIN_SNAPSHOT_DAYS = 180` **literal** is untouched, but the quantity compared against it changed from calendar span to distinct captured dates, so the effective bar moved materially stricter (~180 sessions ≈ 8.6 months of unbroken capture) — see the constants-table row. Retuning the number itself is a separate decision and was not taken.

**Why it exists.** The panel previously measured coverage as `(latest − earliest).days + 1` — a **calendar span**. Only ~69% of calendar days are NYSE sessions, and more seriously a cron gap was invisible: snapshots for 5 sessions in March plus 1 in August reported 168 days of "coverage" backed by 6 real dates (the case pinned in the tests). `daily_snapshots` is cron-written and gaps are demonstrated here (F-239's 2026-08-16 lane outage read green until 08-21). Same class as F-246.

**`snapshot_coverage(snaps_df)`** — `None` when no usable dates exist (distinct from "some history, badly gapped", which returns a dict the caller must read). Counts **distinct snapshot dates** (`daily_snapshots`' PK is `(snapshot_date, ticker)`, so a row count would multiply by book size) and measures them against `_expected_sessions()`, which walks `data.is_trading_day` — the codebase's stated single source of truth for "is the market supposed to be open", so **holidays are excluded from the denominator, not just weekends**. Returns `n_dates`, `earliest`/`latest`, `span_days` (the old figure, kept so the honest one renders *beside* it rather than silently replacing it), `expected_sessions`, `missing_sessions`, `largest_gap_sessions`, `completeness_pct`, and `calendar_stale`/`calendar_last_year` (true once the span runs past `MARKET_CALENDAR_LAST_YEAR`, beyond which `is_trading_day` counts untabled holidays as sessions — the denominator is then slightly high and completeness slightly low, which is the safe direction for an audit but must not fail silently; drives its own caption). `largest_gap_sessions` is the load-bearing one: one long outage damages an attribution far more than the same number of scattered misses. `non_session_dates` counts weekend/holiday writes — not a defect, recorded because it lets `n_dates` exceed `expected_sessions`.

**`concentration(snaps_df)`** — Herfindahl and **effective** position count (`1/H`) on the latest snapshot, plus `top_weight_pct`. Reported because Pass #1's warning about E2 was specifically about a *concentrated* book: 18 equally-weighted names is 18 effective bets, 18 names where three carry half the book is far fewer. `None` on a worthless or unusable book, never 0.

**`turnover(trades_df, snaps_df, *, lookback_days=180)`** — two-way turnover, defined in the docstring because turnover has several definitions: traded notional (`shares × price`) ÷ mean daily portfolio market value over the window. BUY and SELL legs are returned separately as well as summed, since a pure accumulation phase is not churn (the conventional `min(buys, sells)` answers that by stripping net build-out). Parses `traded_at` with `utc=True` per the mixed-offset convention (several write paths produce different offsets; without it pandas coerces to `NaT`). Returns `None` rather than a fabricated 0% when a leg is unavailable — 0% reads as "no churn", the opposite of "unknown".

**The legs are also returned as percentages** (`buy_turnover_pct` / `sell_turnover_pct`, same denominator as `window_turnover_pct`, so they sum to it up to independent rounding) so the caller can show the split without handling dollar figures. **Added 2026-08-21 because the shipped panel rendered only the summed figure and dropped both legs** — precisely the ambiguity the function's own docstring claimed to resolve. It surfaced on live data as an uninterpretable **1564% over 73d**: a book *built* inside its own measurement window has both a buy-heavy numerator and a small mean-value denominator, so it reads as extreme churn by construction, and the summed number cannot distinguish that from genuine round-tripping. Pinned by `test_turnover_accumulation_and_churn_differ_in_the_legs_not_the_total`, which asserts two opposite books produce an identical total.

**`window_days` is an INCLUSIVE day count**, matching `snapshot_coverage`'s `span_days` — before 2026-08-21 the two rendered on the same panel as 74 vs 73 days for the same interval, a pure inclusive/exclusive artifact that reads as a bug on a panel whose whole purpose is trustworthy counting. Accepted side effect: the `>= lookback_days` annualisation gate opens one day earlier and the `365/window` multiplier is a hair smaller (the conservative direction). Neither matters on an audit-only panel that gates nothing.

**Two things in `turnover` that a review caught and that must not be undone.** (1) **`action` is REQUIRED and SPLIT rows are filtered.** The Apply-Split handler on 🥧 Portfolio (`app.py`) writes a synthetic `db.save_trade` row with `action='SPLIT'`, `shares` = adjusted TOTAL shares and `price` = adjusted avg cost (special-cased in `db.recalculate_from_trades` to overwrite rather than accumulate the holding), so `shares × price` on a SPLIT row is the position's whole cost basis — counting one injects a full-position-sized fake notional. `trades.py`, `portfolio_qa.py` and `evening_debrief.py` all filter this already; memory `project_split_recalc_deferred` records it as a recurring class. A missing `action` column returns `None`, because then splits are indistinguishable from trades and that is "unknown", not "assume all trades". (2) **`annualised_turnover_pct` is withheld (`None`) until `window_days >= lookback_days`.** Annualising a 10-day history multiplies by ~36 and would print a spectacular meaningless number off a 10-observation mean book value — scaling a short, possibly gapped window up to a year is the same measurement sin this module exists to fix. `window_turnover_pct` is always returned and is the honest figure; `n_snapshot_dates_in_window` states how much data the mean book value rests on.

**Substrate finding worth keeping:** `daily_snapshots` is `(snapshot_date, ticker, shares, close_price)`, written by the cron EOD lane and also opportunistically by a post-close Home view (`app.py`) — a genuine **per-position** weight history. So E2 does not need to *reconstruct* historical weights from `trades`, which is the reconstruction half of the objection F-234 recorded. **It does not extend REACH:** snapshot history may well be SHORTER than trades history, which is precisely what this panel measures — so do not read this as "the data goes back as far as trades". **Known constraint any sector decomposition must state:** `resolve_sector`/`TICKER_SECTORS` is an as-of-*now* curated map, so a historical sector attribution applies today's taxonomy to past holdings — live, not hypothetical, since the rosters were refreshed 2026-08-16/17 (F-240/F-242).

### `stock_analyzer/forward_sim.py`

Pure-logic module for the **🧯 After My Rules** tab on 🔗 Risk Analysis (F-245 — Experimental Track E1 from `docs/plans/next-evolution-strategy.md`). No I/O, no Streamlit imports, no DB writes. Answers the one question `stress_test.py` (which contains no stop or gate logic at all) and F-224 Outcome Range both leave open: *after the app's own mechanical rules fire on a shocked book, what is left?* — i.e. it tests the **interaction** of rules that were each set as isolated policy decisions.

**Faithful by construction — the load-bearing property.** Tier decisions come from `exit_advisor.classify_deterioration_tier` (the same pure scalar core `assess_holding`/the Brief use), the regime read from `exit_advisor.risk_off_regime`, the overlay from `exit_advisor.assess_risk_off_derisk`, and the per-position shock from `stress_test.run_scenario`. This module only re-extracts the deterioration *scalars* at a substituted price — it never reimplements a rule. That extraction necessarily duplicates `assess_holding`'s peak-window / trend-MA / below-MA math, which is the module's single biggest risk (a drifted replay would report a book the app would never produce, and do it authoritatively), so `tests/test_forward_sim.py::test_zero_shock_matches_assess_holding` pins tier + 7 scalars against `assess_holding` at zero shock. Do not "optimise" the extraction without that test staying green.

**`replay_position(*, ticker, df, price_now, move_pct, spy_move, atr, avg_cost, shares, stop, age_days=None, peak_window_days=None, peak_since=None)`**
One position's outcome at the shocked price. Returns `None` — never a fabricated tier — when the Close series, the `SMA_<DETERIORATION_TREND_MA>` column, or a positive peak is unavailable (the caller reports these as `uncovered`, not as safe). `atr_pct` is taken against the *shocked* price so the ATR-scaled TRIM/EXIT floors widen as the price falls, as they would live. `rel_strength` is **additive**: the engine's real trailing RS (via `exit_advisor._pct_return` over `REL_STRENGTH_LOOKBACK_DAYS`) **plus** the scenario differential (`move_pct − spy_move`). It must never *replace* the real reading — a first cut did, and it was a live defect: in the 6 of 9 sector-targeted scenarios a holding outside `_SECTOR_SHOCKS` gets `est_move = 0.0`, so the differential alone read `0 − (−10) = +10`, a fabricated positive strength that switched `trim_active` off on a name the Brief was calling TRIM/EXIT the same session. Additive is also what makes the zero-shock identity test bind on RS at all. `_live_rel_strength` returns **`None`** (not the engine's 0.0) when either leg is missing, and `replay_position` records `rel_strength_live: False` — because the engine's 0.0 is a fail-safe meaning "an unknown RS must never open an action tier", and **that guarantee does not survive composition here** (0.0 plus a negative scenario differential is still negative, so a degraded benchmark fetch could open a TRIM the engine would have withheld). Those tickers are collected into `rel_strength_degraded` and named in the UI, so this unknown is surfaced like every other one in the module rather than blending in. `stop` MUST be `port_df["Stop"]` (the ratcheted `max(ATR stop, ratchet floor)` or tighter manual), never the raw ATR bundle stop; a missing stop yields `stop_breached = None`, never `False`. Breach mirrors the Brief exactly: `round((price − stop)/price × 100, GAP_TO_STOP_ROUND_DECIMALS) <= 0`. Emits both tiers — `TIER_DAY1` (real pre-shock `below_ma_count`) and `TIER_CONFIRMED` (`below_ma_count = DETERIORATION_CONFIRM_DAYS`).

**`mean_pairwise_corr(tickers, corr_df)`**
Mean pairwise correlation across a ticker set (used on the stop-out set — the headline finding, since highly-correlated simultaneous stop-outs mean N positions were really a handful of bets). Reads the existing `_corr_df_cache` matrix. Returns `None`, never `0.0`, when fewer than two pairs resolve — a missing correlation read must not render as "uncorrelated". Uses the established guard (membership in BOTH index and columns, plus rejecting a non-scalar `.loc` result, since duplicate labels make `corr_df.loc[a, b]` return a frame).

**`shock_spy_frame(spy_trend_df, spy_move)`** / **`shock_port_df(port_df, moves)`**
Copies (never mutate the caller's frame) that feed the risk-off functions verbatim. The SPY frame moves only its **final** bar. That bar *is* inside `close.tail(200).mean()`, so the mean drops by ~1/200th of the move while the last close drops by the full move — the gap widens, so the trend break can never be *under*-stated (a real multi-week decline would drag the mean down further, making the break marginally harder to trip). Directionally protective, and stated rather than hidden. `shock_port_df` reprices and renormalises weights because `assess_risk_off_derisk`'s β × weight ranking is weight-sensitive; rows absent from `moves` (which `run_scenario` skipped for non-positive market value) are deliberately left untouched rather than given an invented move.

**`simulate(scenario, port_df, held_data, *, spy_trend_df, vix_level, fragility, portfolio_beta, custom_spy_move)`**
Orchestrator. Reads `held_data[t]`'s `df`/`atr`/`position_age_days`/`material_add_age_days`/`risk_metrics.beta` — the same inputs `daily_briefing.deterioration_signals` already passes to `assess_holding`. Risk-off is **derived, not assumed**: `risk_off_regime`'s two legs are OR'd, so the shocked-SPY trend leg alone arms it and no VIX value is required; `fragility` (the outer AND-gate) is taken live because fragility is a property of the book, not of the shock. **`exclude_tickers` = `risk_off_pool.full_exit_names` (since 2026-11-27, brief-consolidation C2 `35a9f254`; owner Q5 reversed the 2026-07-29 audit's H6):** only a stop-out or a deterioration EXIT tier (`TIER_DAY1` / `TIER_CONFIRMED`) excludes a name, the same rule 🏠 Home and the 08:00 email use, so the simulator replays the live exclusion; a WATCH / TRIM tier no longer excludes a name (on Home that name's Watch reads "covered by" the trim instead). Before, it covered every name carrying any flag in either column (`decision_bucket.all_flagged_tickers()`). Returns the bracket counts, `stop_outs`, `stop_unavailable`, the risk-off payload, per-tier `survivors`, `uncovered` (no usable history) and `no_value` (no live market value — its own bucket, since a holding the sim cannot see is a gap, not a non-holding).

**Three separate offline states on the risk-off payload, never collapsed.** `available` (is there a SPY frame at all), `fragility_available` (is `_fragility_cache` a real severity), and `armed`. `fragility` is a publish/consume cache that is `None` **when its producer failed**, not when the book is calm — treating those as the same thing would render an offline read as the benign "the overlay would not arm", which is exactly the sentinel-collapse class `check_antipatterns.py` exists to catch. The UI branches on all three and says "unknown" for the first two.

**`_survivors(positions, which, held_data)`**
An exit = a breached stop OR an EXIT tier. A **TRIM is not liquidated** — its size is a per-card directive, so a fixed haircut would invent a number; TRIMs are counted and reported instead. Surviving beta is value-weighted and `None` when no survivor carries a beta (never a fabricated 1.0). Reports `proceeds_pct` against post-shock equity but deliberately does **not** compare it to `REGIME_CASH_FLOOR_PCT` — that comparison implies a redeployment directive, which this diagnostic does not issue.

**No new constants.** Reuses `DETERIORATION_TREND_MA`, `DETERIORATION_CONFIRM_DAYS`, `DETERIORATION_PEAK_FALLBACK_BARS`, `GAP_TO_STOP_ROUND_DECIMALS`. **Session state consumed (read-only):** `_fragility_cache`, `_corr_df_cache` (both via `app.py`, which passes them in — the module stays pure). Publishes nothing; nothing downstream consumes it.

**`stock_analyzer/margin.py::shock_call_outcome()` (F-263, 2026-09-01)** composes this tab's shock replay with `margin.py`'s separately-existing, static-book-only `call_distance()` — added so the tab can answer "does this shock actually trigger a margin call," not just "does it breach my stops." Calls `call_distance()` twice rather than re-deriving its formula: first-order at the shocked price, second-order after netting a forced sale's proceeds (sourced from this module's own `_survivors(...)["proceeds"]`) against the debit. Forced selling can only help the cushion, never worsen it (`post_sale_cushion = shock_cushion + forced_sale_proceeds × rate` — equity is invariant to a sale that pays down the matching debit), a pinned test invariant, not just reasoning. Also returns `cushion_delta_from_now` (today's cushion minus the shocked cushion). Reuses `FRAGILITY_PULLBACK_PCT` (the warning band) and `MARGIN_MAINTENANCE_RATE` — no new constants. Resolves the debit via the same `margin.resolve_net_capital()` path F-255's sizing cap uses, so the two surfaces can't disagree on the starting book. Read-only awareness — never gates, never feeds `risk_advisor`/`exit_advisor`, touches no concentration denominator. Full detail: `docs/requirements.md` F-263.

### 6.46 `account_daily_snapshots` table

```sql
create table if not exists public.account_daily_snapshots (
    snapshot_date     date    not null primary key,
    gross_book        numeric not null check (gross_book >= 0),
    cash_balance      numeric,          -- signed; negative = margin debit; NULL = cash unknown/stale at write
    net_equity        numeric,          -- gross_book + cash_balance; NULL unless cash fresh
    leverage          numeric,          -- gross_book / net_equity when net_equity > 0; else NULL
    cushion           numeric,          -- $ cushion, verbatim from margin.call_distance(); NULL when no debit / cash unknown / stale
    call_distance_pct numeric,          -- % decline to a call (call_distance sign convention); NULL same rule as cushion
    maintenance_rate  numeric not null, -- constants.MARGIN_MAINTENANCE_RATE frozen at write time
    cash_as_of        timestamptz,      -- the account_cash.updated_at the cash came from; NULL when no record
    created_at        timestamptz default now()
);
alter table public.account_daily_snapshots enable row level security;
drop policy if exists "Allow all (service role)" on public.account_daily_snapshots;
create policy "Allow all (service role)" on public.account_daily_snapshots
    for all to service_role using (true) with check (true);

-- N1 provenance columns (2026-11-01, docs/sql/account-snapshot-provenance.sql)
alter table public.account_daily_snapshots
    add column if not exists journal_max_trade_id bigint,      -- highest trades.id the EOD run had seen (NULL = legacy row)
    add column if not exists book_positions       jsonb,       -- {TICKER: {"shares": n, "close": px}} behind gross_book
    add column if not exists original_gross_book  numeric,     -- gross_book before the FIRST repair (set once)
    add column if not exists repaired_at          timestamptz; -- when the row was last repaired (NULL = never)
```

**Provenance and late-trade repair (bug register N1, 2026-11-01 to 2026-11-09; `docs/plans/account-snapshot-repair.md`).** A trade that reaches the journal after a day's row was written leaves that row describing two books: the broker cash already paid for the fill, the journal book doesn't hold it yet. Since C4 (2026-11-02) `headless_alert_engine.compute_eod` reads `db.load_max_trade_id_or_none()` BEFORE reading holdings and records it as `journal_max_trade_id`; it records the book as `book_positions` (exact shares × that day's close per ticker) and builds `gross_book` as the same sum over it, falling back to `port_df["Market Value"]` only when the book can't be built. A failed id read, a missing book or provenance columns dropped on save flip the EOD heartbeat. Until the DDL is applied, `db.save_account_daily_snapshot` drops the four keys and retries; the EOD upsert never sends `original_gross_book` / `repaired_at`, and `original_gross_book` is set only once.
- **Detection** (`stock_analyzer/account_snapshot_repair.py`): a trade is late for day d when its `id > journal_max_trade_id` and its `traded_at <= cash_as_of`. Legacy rows (NULL `journal_max_trade_id`) are never flagged.
- **Automatic repair** (`stock_analyzer/account_snapshot_autorepair.py`, C5): the EOD lane and the Sunday debrief pre-step repair stale rows dated within `ACCOUNT_SNAPSHOT_REPAIR_LOOKBACK_DAYS` before today, never today's, via `db.apply_account_snapshot_repair`. `cash_balance` / `cash_as_of` are never changed. A structural refusal (`STRUCTURAL_REFUSAL_KINDS`: `no_book`, `split`, `oversell`, `unexplained`, `no_rate`) alarms once per (date, kind) through `alert_state` row 9 (`_ACCT_REPAIR_REFUSAL_ROW`).
- **Per-ticker rows** (`stock_analyzer/snapshot_row_repair.py`, C7): the same repair brings that day's `daily_snapshots` rows into line with the repaired book (whole shares, a late full exit's row deleted; never today, a weekend or a holiday, never on an empty or unreadable book). `scripts/daily_snapshot_row_repair.py` (dry run by default, `--apply`) does it for repaired days older than the lookback.
- **Legacy rows:** `scripts/account_snapshot_backfill.py` (C3, dry run by default) reconciles rows since 2026-09-10 to the cent and auto-applies only `missing_ticker` repairs; `--explain DATE=ID[+ID...]` (`stock_analyzer/explained_gap_repair.py`) repairs a "needs review" row only when owner-named trades close its gross-book gap to the cent.
- **Readers** (`stock_analyzer/account_row_trust.py`, C6 / C6b): `exclude_stale_rows` returns a copy with the money fields (`gross_book`, `net_equity`, `leverage`, `cushion`, `call_distance_pct`) set to None on a stale row, and on every provenance row when the journal can't be read. Used by `period_inputs.compute_period_core` (Reports, the Weekly Debrief and its email), 📄 Reports → Performance Review and `scorecard`. `excluded_line` names what was left out ("Left out of this period's account figures: …"). Not yet masked: bug register N1-Readers.

Historical daily leverage and margin-cushion tracking, forward-only from ship date (2026-09-10). One row per trading day, written at EOD by the cron `eod` lane, reusing that SAME run's `daily_snapshots` rows (never a second fetch) — **except `gross_book`, which since 2026-10-12 comes from `port_df["Market Value"]` (price × raw shares, the same total the live Account page uses), falling back to the row sum only when unavailable; the rows carry `build_portfolio_df`'s `int(shares)`, so summing them understated every fractional remainder and dropped sub-1-share lots. Rows before 2026-10-12 understate by that remainder, a one-time step; the first post-deploy EOD log prints both figures so its size is known.** Written via `stock_analyzer/db.py::save_account_daily_snapshot()`. Upserts on `snapshot_date` (idempotent if called twice same day). Fails silently (returns `False`) if the table doesn't exist (DDL not yet applied) or on any other error — a failure to persist this data cannot block the primary snapshots or any cron lane. `cushion` (a **dollar** figure) and `call_distance_pct` (a **percentage** — the two are call_distance()'s two distinct outputs, not the same metric at a different scale) are both filled verbatim from `stock_analyzer/margin.py::call_distance()`, reused from the live 💰 Account panel, never re-derived. All cash-derived fields (`cash_balance, net_equity, leverage, cushion, call_distance_pct`) are written as `NULL` when the `account_cash` record is missing, stale (older than `ACCOUNT_CASH_STALE_DAYS`), or has no cash value — never fabricated; `gross_book` and `maintenance_rate` are always populated regardless, since neither depends on cash. `maintenance_rate` is frozen at write time (not recomputed from `constants.py` on read) so a future change to that constant never retroactively alters old rows. Consumed by the new 💰 Account **"🛡️ Leverage & Margin Cushion"** chart (F-266) via `stock_analyzer/db.py::load_account_daily_snapshots(start_date, end_date)`, which returns `None` on any failure (offline contract, same as other loaders). RLS matches existing tables exactly (`"Allow all (service role)"`, `for all to service_role`). Registered in `system_health.py`'s `_INVENTORY` (System Trust check ②) as an unconditional daily store, mirroring `portfolio_risk_snapshots` — added 2026-09-21, 11 days after ship, closing a dead-diagnostic gap the same audit that shipped this table's chart should have caught at the time.

### 6.47 `score_history` table

```sql
CREATE TABLE IF NOT EXISTS score_history (
    id            BIGINT PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
    ticker        TEXT NOT NULL,
    score_date    DATE NOT NULL,
    composite     NUMERIC NOT NULL,
    t_score       NUMERIC,
    bq_score      NUMERIC,
    val_score     NUMERIC,
    s_score       NUMERIC,
    bq_available  BOOLEAN,
    val_available BOOLEAN,
    price         NUMERIC,
    source        TEXT NOT NULL DEFAULT 'cron',
    created_at    TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT score_history_unique UNIQUE (ticker, score_date)
);
ALTER TABLE score_history ENABLE ROW LEVEL SECURITY;
CREATE POLICY "service_role_all_score_history" ON score_history
    FOR ALL TO service_role USING (true) WITH CHECK (true);
```

**Capture-only, forward-only from ship date (2026-09-13) — no readout, card, or gate reads
this table yet; that is a separate, separately-approved decision, sequenced exactly like the
Gate Suppression Ledger (F-259).** One row per held ticker per day, written by the
`premarket` cron lane inside `stock_analyzer/headless_alert_engine.py::
compute_protective_alerts()` (reuses the bundles that lane already loads for
`analyst_target_snapshots` — zero extra API calls), persisted via `stock_analyzer/db.py::
save_score_history_batch()`. Upserts on `(ticker, score_date)`, idempotent same-day. Fails
silently (`False`) if the table doesn't exist (DDL owner-applied by hand, not part of the
shipping commit) or on any other error, logged distinctly by `cron_runner.py` as a
`score_history: WRITE FAILED` line — never collapsed into a false "captured."

**`composite` is stored verbatim, fabricated pillars baked in** — it's the number the app
actually acted on that day, the whole point of the table. `bq_score`/`val_score`/`s_score`
are the load-bearing exception: each is `NULL`, **never the pillar's fabricated neutral
50**, when the bundle's own `bq_available`/`val_available`/empty-headlines signal says that
pillar wasn't genuinely measured (`stock_analyzer.util::bq_score_or_none` /
`val_score_or_none` / `sentiment_value_or_none`, the same helpers finding D24 built to null
these exact fabricated neutrals at a different write boundary). **Deliberately NO
coalesce-on-write** (unlike `save_exit_signals_batch`) — a NULL here means "not measurable
this run," which *is* the information a future decay analysis needs; coalescing would
silently resurrect an earlier run's value over a later honest NULL. **`t_score` follows the
same rule since 2026-10-15 (F-304):** `util.t_score_or_none` nulls it when the bundle's
`t_available` is False (fewer than `TECHNICAL_MIN_BARS` valid closes, or a required leg
missing). No `t_available` column was added (owner decision, no DDL). In practice a withheld
name writes no row at all, because its composite is withheld before this loop. Rows before
2026-10-15 could in principle carry a short-history `t_score`; a 2026-10-15 production check
found none (0 of 410 rows with a non-integer `t_score`, the signature of a missing leg).
`bq_available`/`val_available` are stored alongside `composite` specifically so a future
readout can detect that a composite move was really a pillar-availability flip, not genuine
score decay. A `stale_as_of`-served bundle (up to 5 days old) produces **no row at all**,
not a placeholder — the same precedent as `analyst_target_snapshots`'s own skip, so cache
staleness is never read as score stability. A ticker flagged by the split-guard (F-266-era
`split_flagged`/`split_withheld` logic) is captured **normally, not skipped** — a
deliberate decision: an unaccounted split corrupts the stored `avg_cost` (P&L/deterioration/
stops), not the composite or any of the four pillars, all of which derive from the
provider's already split-adjusted price series/fundamentals/valuation/news.

Loaded via `stock_analyzer/db.py::load_score_history(days_back=365, limit=5000)` — an
explicit high limit, not a client-library default (this project has hit a silent
default-100-row truncation class before). No consumer exists yet. Pre-registered retirement
criterion (mirrors the Gate Suppression Ledger's own discipline): replay score decay against
closed round trips ~6 months after enough history accrues; if decay is not systematically
earlier than the existing price-based exit ladder, the eventual readout is retired — that is
the success condition of that criterion, not a failure to soften later.

Registered in `system_health.py`'s `_INVENTORY` (System Trust check ②) as a conditional,
existence-only store on the `premarket` lane, mirroring `analyst_target_snapshots` — added
2026-09-21, 8 days after ship, closing a dead-diagnostic gap this audit found (a silently
failed write or an un-applied DDL was previously invisible everywhere in the app).

### 6.48 `portfolio_risk_snapshots` table

*(Retroactive doc-sync — this table shipped 2026-09-15 as F-273 Phase 1a but never got its
own architecture.md section; caught while syncing docs for Phase 1b below.)*

**NULL semantics changed 2026-10-09 (F-292) — read this before interpreting a blank row.**
`avg_pairwise_corr` and `diversification_score` are now ALSO `NULL` when the EOD cron could
not **verify** the correlation reading, not only on the pre-existing "<2 usable histories"
condition. Unverified means either a held ticker never entered the matrix (its bundle load
failed, so `_close_series_map` dropped it) or the overlapping sample was below
`CORR_MIN_OBS_TRUSTED` — the latter catching a non-empty but entirely-NaN matrix whose
`diversification_score` fallback would otherwise have scored 50 and read "Well Diversified"
off zero observations. **`corr_coverage_n` is deliberately still written in that case**: it
is a true fact about the inputs rather than a derived claim, and it is what distinguishes
"we could not measure this" from an unexplained blank. The expected-holdings set comes from
`headless_alert_engine._build_context`'s raw `held_tickers`, threaded through `compute_eod`'s
payload — **never from `held_data` or `port_df`, both of which have already lost any failed
load and would make the check circular.** A withheld reading is not a cron failure and never
reddens the heartbeat. **Update 2026-10-12 (3A′, owner decision):** that guarantee now holds only on a FULLY PRICED book. When the withheld reading is caused by a holding that could not be priced, the EOD lane treats it as a partial price outage: it skips the `account_daily_snapshots` row, blanks the risk row's beta / top-sector / concentration fields, and FAILS the run with a failure email naming the unpriced tickers. A withheld reading on a fully priced book (e.g. a thin overlapping sample) is still not a failure. Rows written before 2026-10-09 cannot be distinguished retroactively.
**Update 2026-11-25 (RiskListwiseYoung C2, `a72d6515`, pushed 18:21 ET 2026-11-25; F-321):** `portfolio_beta` now comes from the book series built by `risk_window.book_returns`. (1) A holding with fewer than `BETA_MIN_RETURNS` daily returns, or priced but with no usable history, is left out and its weight spread over the rest, while the left-out share stays at or under `PORTFOLIO_RISK_UNMEASURED_MAX_PCT`; above it the value is NULL. (A holding that can't be priced at all is dropped earlier by `build_portfolio_df` and doesn't count toward the cap: bug register RiskNoPriceShare.) (2) A holding with at least `BETA_MIN_RETURNS` returns that started trading inside the window and is at or under the cap no longer cuts the window to its own span: the window stays full length and that holding is left out of the days before its first close (coverage `late_start`; the on-screen note reads "Early days … are measured without X (not trading yet)"). Above the cap those early days are dropped, as before. ANT (IPO 11-19, ≈ 3.6% of the book) is in case (1) until ≈ 12-17 and in case (2) after that, until it has a full 6-month history (≈ May 2027). `portfolio_beta` differs from the pre-C2 value only when (a) a holding with 10 or more closes but less than the full window is at or under the cap (now measured over the full window; before, NULL or a shorter span), or (b) holdings with fewer than 10 closes add up to more than the cap (now NULL; before, measured silently without them). A young holding with fewer than 10 closes at or under the cap was already left out silently with the same reweighting, so those values are unchanged (ANT's rows from Fri 11-27 until its 10th close ≈ 12-03 compare directly with older rows). Before C2 the series was cut listwise to the youngest holding with ≥ 10 closes (so 10–20 closes made beta NULL, and 21+ closes but less than the window measured beta on that shorter span), and a holding with < 10 closes was left out silently. So rows can be a beta measured on part of the book (owner decision Q4 2026-11-25: written as is, no version column); that day's Railway `cron-eod` log line "portfolio risk coverage: state=… left_out=…" names what was left out. **Data boundary:** `cron-eod` runs at 21:30 UTC (16:30 ET), so the 2026-11-25 row was written before the C2 deploy, and 11-26 is a market holiday: the first row on C2 code is Fri 2026-11-27. App-side `rec_events` `beta_trim.metric_before` from 🏠 Home visits uses C2 from the evening of 2026-11-25 on.
**Update 2026-12-04 (YoungWindowShrink; F-321; owner decision 2026-12-04):** case (2) above changed for a holding above the cap.
- **Before the fix:** the days before that holding's first close were dropped. Once it had `BETA_MIN_RETURNS` returns, `portfolio_beta` would have been measured on a window as short as the holding's own history (ANT from about 12-18), with no note.
- **Now:** `risk_window.book_returns` keeps the full window, measures those early days without the holding, and judges `PORTFOLIO_RISK_UNMEASURED_MAX_PCT` on the unmeasured share averaged across the window: the left-out share, plus each late starter's weight × its missing days ÷ window days. So `portfolio_beta` is NULL while that average is above the cap. Once the average is at or under the cap, it is measured on the full window (case (2), partial coverage). For ANT at 14.3% of the book that is about 2027-01-19, and the date moves with the weight.
- **No version column (DoD #8).** The shrunk regime needs a counted holding that listed inside the window whose weight, plus the left-out share, passed the cap on some day. The only known one is ANT, whose 20th return comes after the fix. Expected affected rows: none. ANT has been under 20 returns since C2, so check the `cron-eod` "portfolio risk coverage" lines from 2026-11-27 for a full or partial state with a window well under ~125.
- **The log line** gains a `late=TICKER:weight:missing/window` token, and its `unmeasured_pct` is now the window average, where it used to be the worst kept day.
- **Residual (Case C, accepted):** a late block of more than half the counted weight still cuts the window to its own span, as before (exactly half is kept and judged on the average).
Downstream, `rec_events`' `diversify_add.metric_before` and `rec_events_readout`'s
`leg_b_avg_corr_before`/`_after` inherit the same NULLs, which is consistent and None-safe.

```sql
create table if not exists public.portfolio_risk_snapshots (
    snapshot_date          date    not null primary key,
    portfolio_beta         numeric,  -- NULL when insufficient price history
    top_sector             text,     -- NULL when Sector column unavailable/empty
    top_sector_pct         numeric,  -- % of gate-weight basis in top_sector
    max_single_name_pct    numeric,  -- largest single position's % of gate-weight basis
    avg_pairwise_corr      numeric,  -- portfolio.diversification_score()'s avg_correlation
    diversification_score  numeric,  -- portfolio.diversification_score()'s score (0-100)
    corr_coverage_n        integer,  -- portfolio.correlation_coverage()'s n_obs
    created_at             timestamptz default now()
);
alter table public.portfolio_risk_snapshots enable row level security;
create policy "Allow all (service role)" on public.portfolio_risk_snapshots
    for all to service_role using (true) with check (true);
```

One row per trading day of portfolio-level risk-metric history, written by the EOD cron
step "1c" (`stock_analyzer/risk_metric_history.py::build_portfolio_risk_snapshot`), reusing
that run's already-computed `port_df`/`port_risk`/`held_data` — never a second fetch. Every
field NULL-preserving on producer failure, never a fabricated 0/neutral (the
`feedback_sentinel_is_present`/`feedback_overloaded_producer_state` bug class this project
has already been bitten by twice). Forward-only from ship date — no backfill possible.
Persisted via `stock_analyzer/db.py::save_portfolio_risk_snapshot()` (upsert on
`snapshot_date`); read via `load_portfolio_risk_snapshots(start_date, end_date)`, returning
`None` on any failure. Registered in `system_health.py`'s `_INVENTORY` (System Trust check
②). Consumed by 💰 Account's **"📊 Portfolio Risk Trend"** chart and, as of Phase 1b, by
`rec_events_readout.py`'s outcome legs (§6.49 below) as the realized-metric source for
`rebal_trim`/`beta_trim` episodes. Awareness only — no rec/scoring/sizing engine may read
this table.

### 6.49 `rec_events` table

```sql
create table if not exists public.rec_events (
    rec_type                text    not null,   -- 'rebal_trim' | 'beta_trim' | 'diversify_add'
    ticker                  text    not null,    -- the NAMED ticker (trim target, or ADD candidate)
    sector                  text,                -- ADD target sector context; NULL for single-name types
    fired_date              date    not null,    -- rec-fire (capture) date, ET
    source                  text    not null default 'cron',
    metric_name             text,                -- 'single_name_pct' | 'portfolio_beta' | 'avg_pairwise_corr'
    metric_before           numeric,             -- NULL-preserving, never fabricated 0
    metric_predicted_after  numeric,             -- nullable — no formula exists yet for diversify_add
    rec_dollars             numeric,          -- sector-concentration rows: captured from 2026-11-28 (SectorTrimCashDenom) on the cash basis (sector_trim_size.cash_trim_dollars, ceil), before that on the reinvest basis ((top_wt − SECTOR_ELEVATED) / 100 × portfolio value, about 3/4 of the new figure); no reader compares them today. rebal_trim rows fired before 2026-10-23 are UNDERSTATED by a factor of weight/100 (portfolio.rebalance_actions sized the trim as mval × (w − SINGLE_NAME_CEILING) / 100; fixed to … / w). Don't compare dollar sizes across that date. From 2026-10-25 an earnings-week rebal_trim row is sized to EARNINGS_OVERWEIGHT_TRIM_TO_PCT (its metric_predicted_after says so), so its rec_dollars is larger than a ceiling-sized row for the same weight.
    price_at_rec            numeric,             -- ADD only; NULL when unavailable
    candidates              jsonb,               -- ADD only — the full surfaced candidate pool
    corr_coverage_n         integer,             -- ADD only
    created_at              timestamptz default now(),
    primary key (rec_type, ticker, fired_date, source)
);
alter table public.rec_events enable row level security;
create policy "Allow all (service role)" on public.rec_events
    for all to service_role using (true) with check (true);
```

**`beta_trim` history cutover (R6 C3, `34f9173b`, 2026-12-10; DoD #8, no version column).** `beta_trim` rows fired from 2026-12-04 up to the first cron-eod run (16:30 ET) on that commit predict a flat 50% sale (`rec_dollars`, `metric_predicted_after`). Later rows record the sale the 🔧 beta card asks for: both call `beta_trim_size.size()` with the card's inputs. No reader averages predicted beta or `rec_dollars` across rows (`rec_events_readout` reports per row). The same commit aligned the single-name capture skip with the card's floor rule at the one-share boundary.

**`beta_trim` retired (A4 C1R, `6894ce52`, 2026-12-22; owner Q2; no version column).** `rec_events_readout.RETIRED_REC_TYPES` = {"beta_trim": "2026-12-22"}: `rec_events_capture.build_rec_event_rows` writes no `beta_trim` row from that date (the beta card no longer sells, F-363); rows written before it still mature and grade, and the readout adds `retired_caption`. `rebal_trim` / `diversify_add` / `single_name_concentration` rows are unchanged (`single_name_concentration` retires at A4 C3b). No METRICS_VERSION bump.

**`beta_trim` pick cutover (B2 C2, 2026-12-14; BetaTrimNearBookNoop, owner option (b) 2026-12-09; no version column).** From the first run on this commit, the beta card and the `rec_events` beta_trim row pick the holding with the largest weight × (beta − book beta) among names above the book's beta (ties: higher beta, then ticker), via one shared `beta_trim_size.pick`; before it they took the first name above the book's beta in beta × weight order. When the sized sale would not change the beta as shown to two decimals (`beta_trim_size.shows_no_change`), there is no trim and no `rec_events` row. A reader comparing beta_trim rows across 2026-12-14 should expect the picked name to differ for books with a large name barely above the book's beta.

**F-273 Phase 1b/2 (2026-09-17).** One row per `rebal_trim`/`beta_trim`/`diversify_add`
call FIRED that day — a ticker whose call persists across multiple daily EOD runs gets one
row PER DAY here; the readout half (`collapse_by_rec_ticker`, see below) collapses that down
to one row per `(rec_type, ticker)` ever, earliest-anchored, mirroring
`gate_suppressions`/`exit_signals`'s own capture-vs-collapse split. Written by the EOD cron
step "1d", immediately after step 1c, reusing that SAME run's `port_df`/`port_risk`/
`held_data`/`portfolio_risk_snapshots` row plus a `db.load_trades()` call — never a second
fetch. First-writer-wins upsert (`on_conflict="rec_type,ticker,fired_date,source",
ignore_duplicates=True`) so a same-day cron re-run is idempotent. Applied by hand in
Supabase (same convention as every other optional table in this file) — until then, `save`
no-ops and `load` returns `None`, and both the cron step and the readout page degrade to a
logged no-op / "not enough data yet" state, never a crash or a fabricated zero.

### 6.50 `etf_lookthrough_cache` table

```sql
CREATE TABLE IF NOT EXISTS public.etf_lookthrough_cache (
    ticker     text PRIMARY KEY,
    payload    jsonb,
    updated_at timestamptz
);
alter table public.etf_lookthrough_cache enable row level security;
drop policy if exists "Allow all (service role)" on public.etf_lookthrough_cache;
create policy "Allow all (service role)" on public.etf_lookthrough_cache
    for all to service_role using (true) with check (true);
```

ETF/multi-asset Phase 3a (F-282, 2026-09-27) — persistent cache for a held ETF's real sector
look-through + top-~10 holdings, sourced from `stock_analyzer/data.py::fetch_etf_lookthrough()`
(`yfinance`'s `funds_data` API). One row per ticker, upserted on `ticker` via
`stock_analyzer/db.py::save_etf_lookthrough_cache()`; read via `load_etf_lookthrough_cache()`,
which returns `None` on any failure — a cache miss or offline DB falls through to a live
re-fetch, never a crash. Cache-checked **first** (`bundle_loader.load_bundle`), valid for
`ETF_LOOKTHROUGH_CACHE_MAX_AGE_DAYS` (30 days) — the opposite order from
`FUNDAMENTALS_CACHE_MAX_AGE_DAYS`'s live-first pattern, since a fund's sector composition
moves far more slowly than a stock's fundamentals. Awareness-only — feeds
`portfolio.real_sector_exposure_with_lookthrough()`, never the hard `SECTOR_CEILING` gate.
**RLS gap found + fixed 2026-09-29:** the DDL as originally applied 2026-09-27
(`docs/plans/etf-multi-asset-support.md:731-740`) omitted the `enable row level security` +
policy lines present on every other table in this file, flagged by a Supabase security-linter
alert ("RLS Disabled in Public") two days later. This section — the table's first entry in
this catalog — and the plan doc's own DDL fence were both corrected same day; the corrected
SQL above still needs to be re-run by hand in Supabase (`alter table` on an already-RLS-enabled
table is idempotent; `drop policy if exists` makes the policy line safe to re-run too).

Persisted via `stock_analyzer/db.py::save_rec_events(rows)`; read via `load_rec_events()`,
which returns `None` (never `[]`) on any read failure — this offline-sentinel contract is
load-bearing, since the whole feature's point is distinguishing "ledger genuinely empty"
from "couldn't read the ledger." Registered in `system_health.py`'s `_INVENTORY` (System
Trust check ②). Awareness only — no rec/scoring/sizing engine may read this table (same
redline as `portfolio_risk_snapshots`).

### 6.51 `g32_shadow` table

```sql
create table if not exists public.g32_shadow (
    id           bigserial primary key,
    rec_date     date not null,
    lane         text not null,          -- pick | add | overflow
    ticker       text not null,
    source       text not null,          -- 'cron'
    entry        numeric, stop numeric, base numeric, base_source text,
    rr           numeric, rr_state text,
    lane_entry   numeric, lane_stop numeric, rr_lane numeric,
    composite    numeric, is_mover boolean, asset_type text,
    rr_min       numeric,
    captured_at  timestamptz not null default now(),
    unique (rec_date, lane, ticker, source)
);
alter table public.g32_shadow enable row level security;
drop policy if exists "Allow all (service role)" on public.g32_shadow;
create policy "Allow all (service role)" on public.g32_shadow
    for all to service_role using (true) with check (true);
```

G-32 chunk C2 (2026-10-23, `docs/plans/grow-today-rr-gate.md`): a **measure-only** shadow of
entry R:R, so the owner can measure outcomes before deciding whether to enforce G-32.
- **What a row is:** one row per Grow Today new pick, add-to-winner and overflow name per scan day.
- **What it records:**
  - the bundle-basis R:R (`entry_rr.from_bundle`: `entry` / `stop` / `base`, `rr`, `rr_state`);
  - the lane basis the lane sized with (`lane_entry` / `lane_stop` / `rr_lane`);
  - `RR_ENTRY_MIN` at capture (`rr_min`).
- **How it gets there:** `daily_briefing._grow_today` attaches an `entry_rr` field to each item after every routing
  decision; nothing reads it except `g32_shadow.build_shadow_rows`. The scan cron writes the rows via
  `db.save_g32_shadow`, which is idempotent on `(rec_date, lane, ticker, source)` and drops non-trading dates.
- **Before the DDL is applied:** the cron logs "table not created yet — skipped" without failing the lane, and
  System Trust check ② shows the store as missing.
- **Cron coverage limits:** `compute_morning_picks` passes `movers=[]` and `risk_recs=[]`, so cron rows never
  include movers and the add lane runs without G-01.
- **Retention:** in `data_maintenance._PROTECTED_TABLES` (evidence for a policy decision).
- **No routing effect:** no recommendation, gate or sizing reads this table.

### 6.52 `earnings_revision_shadow` table

```sql
create table if not exists public.earnings_revision_shadow (
  id bigserial primary key,
  capture_date date not null, ticker text not null, source text not null,
  earnings_date date not null, days_until integer,
  rev_state text not null, net_rev integer, ups_90 integer, downs_90 integer, window_days integer,
  flag_net integer, flagged boolean,
  weight_pct numeric, shares numeric, price numeric,
  composite numeric, score_available boolean,
  beat_rate_pct numeric, reaction text, ctx_state text,
  partial_trim_pct numeric, would_trim_shares integer, rule_version text,
  captured_at timestamptz not null default now(),
  unique (capture_date, ticker, source));
alter table public.earnings_revision_shadow enable row level security;
drop policy if exists "Allow all (service role)" on public.earnings_revision_shadow;
create policy "Allow all (service role)" on public.earnings_revision_shadow
  for all to service_role using (true) with check (true);
```

Finding #22 chunk C5 (2026-10-30, `docs/plans/earnings-revision-shadow.md`): a **measure-only** record of the
pre-earnings analyst rating-change Watch flag (`revision_flag.is_flagged`), so the owner can see whether it predicts a
weak report before it may ever size a trim again.
- **What a row is:** one row per held name per EOD run while the name is inside `trim_sizing.in_earnings_window`
  (days 0 to `EARNINGS_IMMINENT_DAYS`), flagged, unflagged (the control group) and unknown alike.
- **What it records:** the rating-change reading (`rev_state`, `net_rev`, `ups_90`, `downs_90`, `window_days`),
  `flag_net` (= `EARNINGS_REVISION_WATCH_NET` at capture) and `flagged`; the position (`weight_pct`, exact `shares`,
  `price`); `composite` (None when withheld) and `score_available`; the pasted CNBC context if any (`beat_rate_pct`,
  `reaction`, `ctx_state`, honest about `load_earnings_context_batch` returning `{}` on failure); the counterfactual
  trim (`partial_trim_pct` = `EARNINGS_PARTIAL_TRIM_PCT`, `would_trim_shares`); `rule_version`.
- **How it gets there:** `cron_runner._run_eod` step 7b calls `revision_flag.build_shadow_rows` and
  `db.save_earnings_revision_shadow` (first-writer-wins on `(capture_date, ticker, source)`, non-trading dates dropped).
- **Before the DDL is applied:** the cron logs a skip without failing the lane, and System Trust check ② shows the
  store as missing. The flag's own text says that in the week before each report the app records whether it predicts a weak report, so the DDL must be applied when the flag ships.
- **Retention:** in `data_maintenance._PROTECTED_TABLES`.
- **No routing effect:** no recommendation, gate or sizing reads this table.

### 6.53 `llm_role_health` table

DDL: `docs/sql/llm-role-health.sql` (applied by the owner 2026-12-19). LLM-1 Part B item 2 (F-350; plan `docs/plans/llm-model-routing.md` §18.2).

**One row per cron lane run per (role, model) that made at least one LLM call.** Columns: `ran_at` (the lane run's start clock, ET-aware), `run_date` (its ET date), `lane` (`premarket` / `scan` / `intraday` / `eod` / `thesis` / `maintenance` / `broker`, or a manual `debrief` / `monthly` run; the Sunday lane's thesis review, weekly debrief and monthly report all count as `thesis`; the monthly decision-role check's own calls (F-352) are tallied apart and saved as `maintenance-monitor`, via `llm_usage.scope`), `role`, `model` (the model asked for, `LLMResult.requested_model`), `calls`, `errors` (no usable reply), `refused` (`stop_reason` refusal), `cut_off` (`stop_reason` max_tokens; a cut-off narrative reply still counts as a success), `api_errors` (no reply at all: an exception, HTTP error, timeout or no key), `fell_back` (a refusal fallback served the reply), `input_tokens`, `output_tokens`, `last_error` (the run's last error text, already key-redacted by `llm._err_text`, at most 300 characters). Unique on `(lane, ran_at, role, model)`; CHECKs keep every outcome count between 0 and `calls`, and the token counts at 0 or more.

**Writer.** Every `llm.complete` result is tallied by `llm_usage.record` twice: per role (the existing app-process table) and per (role, requested model) with the counts above (`llm_health.classify`). At the end of a cron run, `cron_runner._flush_llm_health` turns the per-model tally into rows (`llm_health.rows_for_run`) and saves them with `db.save_llm_role_health` (upsert, `ignore_duplicates`). It runs in `main()`'s `finally`, after every heartbeat write, and never changes the lane's exit code, heartbeat or failure email; a missing table or failed write only logs one line. A run killed by SIGTERM before its `finally` loses its counts. The app process never writes it (owner Q10: cron lanes only).

**Reader.** 🩺 System Trust → AI models, "Cron lanes, last N days": `db.load_llm_role_health_or_none(since)` (None = couldn't read), summed per (role, lane, model) by `llm_health.summarize` over `LLM_HEALTH_WINDOW_DAYS`, amber at `LLM_HEALTH_ERROR_WARN_PCT` with at least `LLM_HEALTH_MIN_CALLS` calls. Registered in `system_health` (existence-only: a run with no LLM call writes nothing).

### 6.54 `llm_role_monitor_runs` table

DDL: `docs/sql/llm-role-monitor-runs.sql` (the owner applies it before the F-352 push). LLM-1 Part B item 1 (F-352; plan `docs/plans/llm-model-routing.md` §18.2 / §18.4).

**One row per decision role per monthly check.** Columns: `ran_at` (the maintenance run's start, ET-aware; shared by the roles of one run), `run_date` (its ET date: the due / stale clock), `finished_at`, `duration_sec`, `role` (`score` / `filter` / `extract_trigger`), `model` / `effort` (production's setting, checked against itself), `verdict` (`clean` / `finding` / `couldnt_run`), `summary` (the line System Trust and the email show), `findings` (JSON list; non-empty only on a finding), `reason` (only on couldn't-run), `sample_n` / `sample_total`, `metrics` (the eval's metrics, forensics only), `limits` (the limit values in force, so an old row says which regime made it), `criteria_version`, `code_sha`. Unique on `(role, ran_at)`; CHECKs tie `reason` to couldn't-run and a non-empty `findings` to finding.

**Writer.** `cron_runner._run_llm_monitor_subjob`, sub-job ④ of the Saturday maintenance lane, called after the lane's failure email and before it returns. `llm_eval_monitor.run_due` reads the newest rows (`db.load_llm_role_monitor_latest_or_none`; a failed read skips the check and spends nothing), picks the roles whose last completed check is at least `LLM_MONITOR_EVERY_DAYS` old (`due_roles`), runs each (`run_role` → `eval_role` with candidate = current) inside `llm_usage.scope("monitor")`, and saves each row as it finishes (`db.save_llm_role_monitor_run`, upsert, `ignore_duplicates`). Verdicts: `score_verdict` (\|`mean_shift_current`\| > `LLM_MONITOR_SCORE_MAX_DRIFT_PTS`), `trigger_verdict` (`llm_role_eval.trigger_failures` on the labelled fixture and stored triggers), `filter_verdict` (never a finding). `EvalResult.passed` is not used for score or filter: a model compared with itself always passes. A finding sends one email (`notify.render_llm_monitor_email`). Never raises, never touches the lane's exit code, failure detail or heartbeat; a redeploy kill during ④ still fails the lane through the SIGTERM handler (rows already saved stay; the role in progress is due again next Saturday).

**Reader.** 🩺 System Trust → AI models, "Monthly decision-role check" (`llm_eval_monitor.view`): per role checked / FINDING / stale amber at `LLM_MONITOR_STALE_DAYS` / never run / couldn't run / model changed since; an unreadable table reads "Couldn't read…", never clean. Registered in `system_health` (existence-only: a Saturday with no role due writes nothing). The App Settings Save gate never reads this table.

### 6.55 `stop_dispute_closes` table

DDL: `docs/sql/stop-dispute-closes.sql` (applied by the owner 2026-12-31 before the DGR push; verify rls_on true, 1 policy). DisputeGraceRepeats (F-335 day 2; spec `c:/tmp/planner_1230/dgr_build_spec.md` with its amendments).

**One row per held ticker per disputed close session per writer.** Columns: `ticker` (upper-case), `close_session` (the session whose close the two price sources put on either side of the stop), `seen_session` (the session the app measured it in, the next trading day; CHECK seen_session > close_session), `kind` (CHECK = 'prior_close'), `writer` (CHECK in ('app','cron'), default 'app'), audit-only `stop`, `primary_close`, `history_close`, `primary_label`, `validator_label`, `measured_at`, and `written_at` (default now()). PRIMARY KEY (ticker, close_session, writer). RLS on, service_role policy. No decision reads the audit columns.

**Writer.** 🏠 Home, right after the S2b dispute read: `stop_dispute_repeat.write_rows` (prior-close straddles measured in the session's OPEN phase only) → `db.save_stop_dispute_closes` (upsert on_conflict ticker,close_session,writer, ignore_duplicates: first writer wins; read-only viewer and no-DB return an error and record nothing; saved = the payload length whenever the upsert doesn't raise). A key `T|close_session` joins `st.session_state["_stop_dispute_recorded"]` only after `save_ok(result, rows sent)`, a write dedupe set, not a coordination cache. No delete or update path exists, and the table is in `data_maintenance._PROTECTED_TABLES`.

**Reader.** `db.load_stop_dispute_prior_or_none(tickers, close_session, seen_session)` (writers in `STOP_DISPUTE_DAY2_WRITERS`; None = couldn't read), called twice through app's cached-on-success `_stop_dispute_prior`: the session before (D0, D1) decides FOUND / ABSENT / UNREAD for `stop_dispute_repeat.annotate`, and today's pair (D1, today) joins this browser session's confirmed writes as `recorded` (the day-1 card's wording). The FOUND read never asks for today's seen date.

### `stock_analyzer/rec_events_capture.py`

Pure `build_rec_event_rows(fired_date, port_df, port_risk, held_data, trades_df, ...)`.
Five independent generators (grew from 3 to 5 on 2026-09-21, F-273c), each wrapped in its
own try/except so one failing generator never blanks the others (mirrors
`risk_metric_history.build_portfolio_risk_snapshot`'s isolation pattern):

- **`rebal_trim`** — from `portfolio.rebalance_actions()`'s "trim" branch (fires on
  `weight > SINGLE_NAME_TRIM_TRIGGER and pnl > REBALANCE_TRIM_PNL_PCT`). `metric_name=
  "single_name_pct"`, `metric_before`=current weight, `metric_predicted_after`=
  the action's `target_weight` (`SINGLE_NAME_CEILING`, or `EARNINGS_OVERWEIGHT_TRIM_TO_PCT`
  when the ticker's earnings fall within `EARNINGS_IMMINENT_DAYS`, from 2026-10-25; since
  2026-11-24 an in-window trim that misses the pre-existing weight + gain trigger, which
  Signals now shows (EW U1b), writes no row, so the table's meaning is unchanged),
  `rec_dollars`=trim_val. Rows describe themselves: readers use each row's own
  `metric_predicted_after`, so no version column is needed.
- **`beta_trim`** — reproduces (does **not** import) `risk_advisor.py`'s beta-card
  top-contributor trim pick, so `risk_advisor.py` itself stays untouched by this feature (it
  is a `_GATE_FILES` member; touching it would pull an unrelated mandatory-review scope into
  this change for no reason). `metric_name="portfolio_beta"`, `metric_predicted_after` via
  `stock_analyzer.beta_repair.expected_beta_after_trim()` reused verbatim — never
  re-derived. Confirming `trigger_type` for this rec_type is `REBAL_TRIM` (no dedicated
  trigger_type exists for the risk_advisor beta-card trim specifically — a manually-tagged
  `REBAL_TRIM` SELL is treated as a confirming signal, since it's the same underlying
  discretionary action). This only affects the `attribution_confirmed` disclosure flag,
  never the `acted` credit itself, which fires off ticker+direction+window alone.
- **`diversify_add`** — from `portfolio.diversification_recommendations()`'s ADD entries.
  `ticker`=first surfaced candidate, `candidates`=jsonb of the full surfaced pool,
  `corr_coverage_n`/`avg_pairwise_corr` read from that SAME EOD run's already-computed
  `portfolio_risk_snapshots` row (never recomputed), `price_at_rec` via an injected
  `price_fn` callback so the module stays I/O-free. `metric_predicted_after` is always
  `None` — no "expected correlation after add" formula exists anywhere in this codebase
  (confirmed against HEAD, not assumed); the readout discloses this as a genuine gap rather
  than inventing a number.

- **`single_name_concentration`** (F-273c, 2026-09-21) — reproduces (does **not** import)
  `risk_advisor.py`'s conviction-independent single-name-overweight branch: fires on
  `weight >= SINGLE_NAME_CEILING and score >= WEAK_CONVICTION_SCORE`. **Deduped against
  `rebal_trim`'s same-run output** — the orchestrator builds `rebal_trim`'s ticker set first
  and skips any ticker already in it, so a name qualifying for both never produces two rows
  crediting one real SELL (the exact conflation class F-273b's own design was ratified
  against). `metric_name="single_name_pct"`, same `metric_before`/`metric_predicted_after`
  shape as `rebal_trim`; folds into that same outcome branch on the readout side.
- **`sector_concentration`** (F-273c, 2026-09-21) — reproduces `risk_advisor.py`'s
  sector-concentration branch. At most ONE row per day (names only the single worst real
  sector, `UNCLASSIFIED_SECTOR` excluded), firing at `SECTOR_ELEVATED` — the live card's
  actual render threshold, not just its HIGH escalation. `ticker`=the lowest-conviction trim
  candidate; `candidates`=the full trim-candidate ticker list, consumed by the readout's new
  match-any-candidate attribution mode.
  **Since 2026-12-25 (F-383, RiskAdvisorElevatedVsRoom):** it fires only when the largest
  real sector's RAW market-value share (`concentration_band.raw_sector_pcts`) is at or above
  `SECTOR_TRIM_TRIGGER` (38%), the only band where 🏠 Act Today sizes a sector trim, and
  `metric_before` is that raw share. Old rows fired from 25% (rounded). The readout keeps
  them apart with `rec_events_readout.TRIGGER_REGIMES` (`sector_concentration`: (None, 35.0),
  ("2026-12-28", 38.0), all literals; the cutover is the ET date of the first EOD capture on
  the new code): `in_trigger_regime` keeps a sector row only when its `metric_before` is at
  or above the trigger in force on its `fired_date` (a 25–35% row and a 35–38% row after the
  cutover are left out), `collapse_by_rec_ticker` filters with it first, and
  `regime_caption` adds a "Left out: N calls recorded below the sector trim trigger in force
  on their day" footnote to 🎯 My Edge's readout. Changing `SECTOR_TRIM_TRIGGER` appends a row
  to the table; never edit an old row.

Both new generators derive `portfolio_value` from `port_df["Market Value"].sum()` directly
rather than threading a `gate_denom` parameter through `cron_runner.py`, since the live
cards' basis-scaling factor is always 1.0 under current policy (G-19, 2026-07-09) — see
`risk_advisor.py`'s own `_acct_f`/`_gd` comment. No DDL change was needed for either;
`cron_runner.py` needed zero changes (the orchestrator's call signature is unchanged).

Every numeric field NULL-preserving on any missing input.

### `stock_analyzer/rec_events_readout.py`

Pure module, structured like `gate_ledger_readout.py`: `collapse_by_rec_ticker()` (one row
per `(rec_type, ticker)`, earliest-anchored — extends `protective_track_record.
collapse_by_ticker`'s pattern, keyed on the pair; no episode-gap-reopening mechanism), then
per collapsed episode: a maturity gate FIRST (`_advance_trading_days(fired_date,
REC_OUTCOME_HORIZON_TRADING_DAYS) > today` → `not_matured`; an unparseable `fired_date` is
also `not_matured`, never a fabricated evaluable state), then `match_attribution()`, then
per-type outcome legs, then `grade_by_rec_type()` banding.

**`match_attribution()` — the single most load-bearing rule in this module.** A trade
credits a rec_event iff ALL of: (a) trade ticker == the rec's named ticker **exactly** — a
SELL of a *different* high-beta/oversized name never credits this rec, a directly
owner-ratified rule (§11 decision 3, re-applied here) — **except** for `rec_type`s in
`_MATCH_ANY_CANDIDATE` (currently just `sector_concentration`, added F-273c 2026-09-21),
where a SELL of ANY ticker in the row's own `candidates` list credits the call, since
`ticker` there is only the lowest-conviction candidate by construction and the owner may
reasonably sell a different one of the named trim candidates instead; (b) trade direction
matches the rec_type's expected direction (SELL for rebal_trim/beta_trim/
single_name_concentration/sector_concentration, BUY for diversify_add); (c) `traded_at`
(ET) falls within `[fired_date, fired_date + REC_OUTCOME_ACTION_WINDOW_TRADING_DAYS]`
trading days, inclusive both ends. For `diversify_add`, an additional gate: the bought
ticker must also be present in that rec's own `candidates` jsonb (a no-op for
`sector_concentration`, since (a) above already requires candidate membership there).
`trigger_type` (`REBAL_TRIM`/`DIVERSIFY_ADD` if present) is a **confirming boost only**
(`attribution_confirmed=True`) — never required; a manual/untagged trade matching the above
still counts as acted. `single_name_concentration`/`sector_concentration` both reuse
`REBAL_TRIM` as their confirming trigger (owner decision, F-273c — no new trade-journal tag).

**Outcome legs — never the BUY-side alpha-vs-SPY shape on the trim types (a hard
design redline).** `beta_trim`/`rebal_trim`/`single_name_concentration` (the last folds into
`rebal_trim`'s exact branch, F-273c 2026-09-21 — both measure the same realized
`max_single_name_pct` substrate) compare the rec's own `metric_predicted_after` against the
realized portfolio-level metric read from `portfolio_risk_snapshots` at `fired_date +
horizon`, captioned as a portfolio-level proxy — not a per-ticker-causal claim (the daily
table stores only the book's MAX single-name/sector weight, not this specific ticker's own
weight history). `sector_concentration` (F-273c) gets its own branch on the same
`top_sector_pct` substrate, plus a `top_sector_changed` disclosure flag — `None` (never a
fabricated `False`) when the horizon snapshot is missing, `True` when the book's top sector
at the horizon date is a DIFFERENT sector than the one this call was about (so the realized
figure is never misread as this sector's own improvement). `diversify_add` keeps two legs
strictly separate:
Leg A (`predictive_analytics.forward_alpha_at_horizon()`, reused verbatim) is captioned
exactly "the added name's own performance," never "diversification worked"; Leg B
(`avg_pairwise_corr`/`diversification_score` before vs. after) discloses `corr_coverage_n`
at both endpoints so a listwise sample-size shift is never misread as a real diversification
change (`project_correlation_sample_size`).

**Banding requires BOTH floors** — `n_calls < REC_OUTCOME_MIN_CALLS` **or**
`n_tickers < REC_OUTCOME_MIN_TICKERS` → "building"; a single ticker firing 8 times must not
read as "early." **Cross-system overlap:** a SELL matching both a trim-type rec_event and an
active Exit-Advisor protective call (`_reduce_calls`) credits BOTH, disclosed in the
footnotes, never picking one over the other. Surfaces both pre-registered dates from §11: a
3-month-from-`min(fired_date)` sanity checkpoint (row-count only, not a verdict) and the
12-month-from-`min(fired_date)` per-rec_type retirement date.

Rendered on the new owner-only **"🎖️ Recommendation Outcomes"** page (TRACK RECORD nav group
since 2026-09-24's app review Q4 — moved out of RESEARCH alongside "🛑 The Road Not Taken")
— retrospective/awareness only, never Act Today material.
Tax-harvest is explicitly out of scope for this readout; it stays on Phase 1a's non-banded
`tax_advisor.harvest_outcomes_summary()` running total. Opus `reviewer`: SHIP, 0 blocking.
Full design: `docs/plans/recommendation-outcomes-measurement.md` §10/§11.

### `stock_analyzer/llm.py`

*(2026-10-26, Phase 2 through P2-c, `docs/plans/llm-model-routing.md` §13–15. This block
supersedes the Phase 1 description of `complete()`'s signature and the single `modern` profile
further down.)*

- **Model resolution.** `resolve_model_with_source(role, model=None, *, setting=None,
  env=None)` returns `(model, source)`.
  - Roles outside `EDITABLE_ROLES` (`fast`, `deep`, `extract`) always take `CODE_DEFAULTS`, and
    a pinned role still raises on a different explicit model.
  - An editable role resolves in this order: an explicit `model=` (`explicit`), then env
    `DRISHTA_LLM_MODEL_<ROLE>` when it is a `claude-` id (`env`), then the App Settings entry
    (`setting`), then `CODE_DEFAULTS` (`code`).
  - `resolved()` / `resolved_with_source()` / `resolved_setting()` resolve against the live
    `llm_settings` snapshot, consulted only for an editable role with no explicit model.
  - An AST ratchet limits `resolve_model(` to `llm.py` / `llm_settings.py`.
- **`complete(role, *, api_key, messages, max_tokens, system=None, model=None,
  temperature=None, expects_json=None, timeout=None, setting=None, client_kwargs=None,
  client_factory=None)`.** It never raises, and every result (an unknown role excepted) is
  tallied once in `llm_usage`.
  - `expects_json=True` can only add JSON handling to a narrative role (`json_mode`). A
    cut-off or odd-stop reply then fails instead of being parsed, and empty or whitespace-only
    text is no reply for every role.
  - A setting's effort and capabilities apply only when the source is `setting`.
- **Request profiles (`profile_for`).**
  - `legacy-sampling` (Haiku 4.5, Sonnet 4.6, Opus 4.6) forwards `temperature`.
  - `opus-4x` (Opus 4.7 / 4.8, Opus 5, Sonnet 5) sends no sampling parameters.
  - `known-modern` (`^claude-(haiku|sonnet|opus)-5-5(-\d{8})?$`):
    - effort capped at `ALLOWED_EFFORTS` (`low` / `medium` / `high`), default `low`;
    - for JSON handling, thinking off in the family's form (Haiku `disabled`, Sonnet
      `between_tools`, Opus none);
    - `max_tokens` × `MODERN_TOKEN_FACTOR` (1.3, provisional), plus `THINKING_HEADROOM_TOKENS`
      (2048, provisional) for narrative calls;
    - on Sonnet / Opus 5.5 only, the server-side refusal fallback (`betas=[FALLBACK_BETA]`,
      `fallbacks="default"`, via `client.beta.messages.create`).
  - `generic` (any other id): no thinking field, effort only when the stored capabilities list
    it, headroom on every role, clamped to the capabilities' `max_tokens`.
- **`LLMResult`.** `model` is the model that served the reply. On a fallback it comes from
  `usage.iterations` or the `fallback` block. The record also carries `requested_model`,
  `fell_back` and `model_source`.
- **Models API helpers (never raise).**
  - `retrieve_model` returns `(capabilities, error, error_kind)`.
  - `classify_api_error`: `ERR_UNREACHABLE` for a connection error, timeout or 5xx;
    `ERR_REJECTED` for any 4xx or anything unrecognised.
  - `list_model_ids`; `normalize_capabilities`, whose output has exactly `CAPABILITY_KEYS`;
    `approx_cost_usd` from `PRICES_PER_MTOK`.
  - The Models API client uses `max_retries=1`.

The single path for every Anthropic call in the app and the crons (LLM model routing Phase 1,
`docs/plans/llm-model-routing.md`, commits `74234dc`..P1-e). Callers name a **role**, not a model:
`fast`, `deep`, `extract`, `extract_strong`, `extract_trigger`, `filter`, `score`.
`CODE_DEFAULTS` maps each role to its fallback model (Phase 1 set them to the models the call
sites used to hardcode). Since LLM-1 (2026-12-19, `docs/plans/llm-model-routing.md` §18) they are
the safety net used when the ⚙️ App Settings row is missing, unreadable or invalid, or a role is
Reset, and equal what production runs: Haiku 5.5 for fast/score/extract_trigger, Sonnet 5.5 for
deep/extract, with `CODE_DEFAULT_EFFORTS` score "low" and extract_trigger "medium" (the efforts
their evals passed at; `code_default_setting(role)` returns the pair). `filter` stays on Haiku 4.5
(its 5.5 evals #15 / #16 failed) and `extract_strong` on Opus 4.8 (until the broker-import preview
check); a test pins that only these two fall back to a 4.x model. A stored score `prior: null`
reads as `sentiment_cache.LEGACY_CACHE_MODEL` (Haiku 4.5), never as the current code default. `PINNED_ROLES` (`score`, `filter`, `extract_trigger`) feed the sentiment
pillar, Act Today's news checks and the Pre-Mortem declared stop, so their model changes only
through ⚙️ App Settings behind a stored passing eval (F-316) or a reviewed `CODE_DEFAULTS`
commit, and `resolve_model` raises if a caller passes a model other than the one it resolves.

`complete(role, *, api_key, messages, max_tokens, system=None, model=None, temperature=None,
timeout=None, client_kwargs=None)` resolves the model, builds the request with
`build_request` (pure; the `legacy-sampling` and `opus-4x` profiles forward exactly what the
caller passed, while the `modern` profile for 5.x models drops `temperature`, sets effort and
thinking, and adds token headroom, unused until Phase 3), calls the SDK, and returns a frozen
`LLMResult(text, stop_reason, error, model, usage, truncated, status_code)`. It never raises.
`parse_response` reads the first `type == "text"` block. A refusal always gives no text. A
reply cut off at `max_tokens` keeps its text, flagged `truncated`, for the narrative roles
(`fast`, `deep`) and gives no text for the JSON roles. `status_code` carries an SDK HTTP
error's status, which AI Snapshot's error banner reads. The key is stripped from error text.

`resolve_anthropic_key(secrets_getter=None, environ=None)`: env `ANTHROPIC_API_KEY`, then
`[anthropic] api_key`, then a flat secret, with any getter exception treated as "not set". The
cron lanes call it with no getter (env only). `bundle_loader` passes a getter that answers only
the `[anthropic]` section, so it never reads a flat secret.

Guards: `tests/test_llm_request_golden.py` records every request (proves Phase 1 changed
none); `tests/test_llm_roles.py` pins each call site's role; `tests/test_llm_ratchet.py`
fails on a `claude-…` model id outside this file and the user-facing menus
(`ai_provider.AI_PROVIDERS`, `investigator.EVAL_PASSED_MODELS`, AI Snapshot's `_AI_PROVIDERS`),
or an Anthropic client / `messages.create` outside this file.

### `stock_analyzer/llm_settings.py`

The App Settings model choice for `llm.EDITABLE_ROLES` (LLM routing P2-b / P2-c). No Streamlit
import. It is behaviour-neutral until a row exists: no row, an unreadable table, a hash
mismatch or a failing role all resolve to the code defaults.

- **The row.** One `reference_tables` row, `name = 'llm_models'`, written through
  `db.save_reference_table`, which dispatches per table through `reference_data.canonicalize_for`
  / `payload_hash_for` / `validate_for_save`. Every save also writes a
  `reference_table_history` row.
  - Payload: `{"version": 1, "roles": {role: {"model", "effort", "capabilities", "checked_at"}}}`.
  - `canonicalize` sorts keys and strips strings, but never re-cases them.
  - `hash_view` leaves `checked_at` out of the hash, so a re-check alone is `no_change`.
- **Validation (`validate_payload`, on the canonical form, so save and load agree).**
  - `version` must be the int 1, and only editable roles are allowed.
  - The model must match `^claude-[a-z0-9][a-z0-9.\-]*$`.
  - Effort must be in `llm.ALLOWED_EFFORTS` and the stored capabilities. No effort is allowed
    on the legacy / opus-4x profiles.
  - `capabilities` must be exactly `llm.CAPABILITY_KEYS`, with strict types (floats refused,
    since a JSONB round trip would break the hash). A generic id must store capabilities.
- **Snapshot.** `get_snapshot()` returns a frozen `Snapshot(state, setting, warnings, as_of,
  updated_by)`.
  - States: `ok`, `no_row`, `unreadable`, `invalid`.
  - A row whose payload doesn't match its `payload_hash` is `invalid` and ignored (B4a).
  - A role entry that fails validation is dropped with a warning; the other roles still apply.
  - TTL is 300 s, or 30 s after an unreadable read.
  - Reloads are single-flight: the DB read runs outside the lock, other threads get the stale
    snapshot meanwhile, and a generation counter makes an `invalidate()` during a read void it.
  - `current_setting()` is what `llm.complete` consults. `save()` invalidates on `saved`.
  - Each cron lane logs `resolution_summary()` (`fast=<model> (<source>) · … ·
    settings=<state>`) at start. A lane longer than the TTL can re-resolve mid-run (still open,
    plan §15).
- **Save rules.**
  - `decide_save(role, model, effort, capabilities, retrieve_error, checked_at, *,
    error_kind=None)`. A Models API error refuses the save unless it is `ERR_UNREACHABLE` and
    the code knows the model (an unchecked save). A "checked" save with no capabilities is
    refused.
  - `base_payload_for_save(status, row)` is what Save / Reset build on. It returns None for an
    unreadable row, an empty payload for no row or an invalid row, and otherwise the row
    without the entries the runtime already ignores.
  - `apply_role` / `reset_role` build the new payload.

### `stock_analyzer/ai_models_settings.py`

The decisions behind ⚙️ App Settings → 🤖 AI models (F-313, LLM routing P2-c). The page only
renders.

- **`TEST_CASES`.** One per editable role, mirroring its strictest production site: fast is
  `premarket_stance.generate_stance`, deep is `thesis_advisor.review_thesis`, extract is
  `analyst_intel.extract_report`.
  - Each case uses the site's own system prompt, user-prompt builder, `max_tokens` and
    `expects_json`; tests pin these to the site.
  - The timeout is the site's own (`LLM_REQUEST_TIMEOUT_SEC` for deep,
    `ANALYST_EXTRACT_TIMEOUT_SEC` for extract). For fast, the stance passes none, so the test
    uses `LLM_REQUEST_TIMEOUT_SEC` as its budget (`site_timeout` False).
  - Each case has a `format_check` that reads the reply the way the site's parser does: a
    `Stance:` line naming defensive / neutral / constructive, a `Verdict:` line, or
    `analyst_intel.parse_extract_text`.
- **`run_test(role, entry, api_key)`.** Calls `llm.complete(..., setting={role: RoleSetting})`,
  never `model=`. Returns the stop reason, served model, `fell_back`, tokens, latency, an
  approximate cost and the format check. Never raises.
- **`can_save(entry, last_test)`.** Save is allowed only when the last test:
  - matches `candidate_key` (model, effort, canonical capabilities);
  - succeeded;
  - didn't fall back to another model;
  - ran with source `setting`;
  - passed the format check.
- **Other helpers.**
  - `effort_options` / `effort_label`: labels match what `build_request` sends.
  - `model_choices`.
  - `edit_block_reason`: when an env var is the source, the role's controls are hidden (N8).
  - `history_lines`: per-role changes, ignoring `checked_at`.
  - `format_checked_at`.
  - `save_outcome_message`: handles `no_change` on an invalid row, and a reset with nothing
    to reset.

### `stock_analyzer/ai_models_view.py` / `stock_analyzer/llm_usage.py`

The decisions behind 🩺 System Trust → 🤖 AI models (P2-d), reused by App Settings for its
per-role rows.

- **`ai_models_view.build_rows(snapshot, *, env=None, available_ids=None, usage=None)`.**
  Returns one row per role:
  - what the role does (`ROLE_DESCRIPTIONS`);
  - whether it's editable, or the reason it's locked (`LOCK_REASONS`);
  - the model and source, resolved exactly as `complete` would;
  - key access (`key_status`: an exact id or an 8-digit dated variant; "unknown" is never
    shown as good);
  - env notes ("set but ignored" for a non-`claude-` value), per-role warnings and usage.
- **`ai_models_view.settings_status(snapshot)`.** Words the four snapshot states.
- **`llm_usage`.** A process-level per-role tally (calls, errors, fallbacks, tokens, last
  error, last served model), written only by `llm.complete` and read only by System Trust.
  Since 2026-12-19 (F-350) it also keeps a per-(role, requested model) tally with refusal,
  cut-off and no-reply counts (`snapshot_by_model`); each cron process writes that one to
  `llm_role_health` at the end of its run (§6.53). The per-role table on the page still counts
  this app process only.
- **`score_drift` (F-351, 2026-12-19).** Read-only readout of the `score` role's drift: for
  each `sentiment_llm_cache` row in the last `LLM_SCORE_DRIFT_WINDOW_DAYS` UTC score dates it
  re-runs VADER on the stored headline texts (`llm_role_eval.vader_headlines`; VADER pinned at
  3.3.2) and pairs each stored LLM score with VADER's BY TEXT (`pairs_for_row`). Per (score
  date, model, effort), and per (model, effort) over the window (`overall`): mean VADER, mean
  LLM, mean LLM − VADER, label agreement, % at the `SENTIMENT_LLM_MAX_SWING` cap, % unchanged,
  and the mean composite points the LLM moved a ticker-day (`llm_role_eval.delta_composite`).
  A NULL-model row is labelled as the legacy Haiku 4.5 row. App: a button loads
  `_score_drift_readout` (`st.cache_data`, 1 h), which raises on an unreadable table so a
  "couldn't read" is never cached; the page shows it as unavailable.

### `stock_analyzer/ai_provider.py`

*(2026-10-22: the Claude branch now calls `llm.complete(llm.ROLE_DEEP, ...)`, which reads
the first text block; this module keeps its stricter rule that empty or whitespace-only text is
no reply. The paragraph below describes the pre-P1-e code.)*

Multi-provider LLM registry, extracted from 🤖 AI Snapshot's own inline `_AI_PROVIDERS`
dict/dispatch (`app.py` ~10685-10830) so the 🔎 Portfolio Investigator (F-275) could reuse the
same provider/model-flexible shape instead of Ask's hardwired single Anthropic key. Used ONLY
by the Investigator — AI Snapshot's own inline dict is untouched, and 19 other pre-existing
hardwired-Anthropic-only call sites across the app are explicitly out of scope for this
extraction (real, acknowledged technical debt; see `docs/plans/portfolio-investigator.md`).

`AI_PROVIDERS`: `{provider_name: {"models": {model_id: {"label", "tier"}}, "secrets_path",
"env_var", "key_hint", "key_url"}}` for Claude/OpenAI/Gemini/Groq. `tier` (`"fast"`/`"capable"`)
is display-only, never a gate — the Investigator keeps all tiers selectable, gating instead on
`investigator.EVAL_PASSED_MODELS`. `capable_models(provider)` filters to `tier=="capable"` (a
convenience for a caller that wants it — not how the Investigator itself decides eligibility).
`resolve_key(provider_cfg, secrets_getter, environ)` — secrets → env → `""`, Streamlit-free
(caller wraps `st.secrets.get`). `call_llm(provider, model, api_key, system, user, max_tokens,
timeout=30.0)` dispatches to whichever provider's SDK, fails open to `None` +
module-level `LAST_CALL_ERROR` on any exception, never raises. **Claude's branch scans
`response.content` for the first block with a `.text` attribute rather than trusting
`content[0]`** — a reasoning-capable model (confirmed live on `claude-opus-5`) can lead its
response with a `ThinkingBlock`/`RedactedThinkingBlock` that has no `.text` attribute at all;
the identical `content[0].text` pattern still lives, unfixed, in AI Snapshot's own
`_call_ai_brief` (`app.py` ~10806) — a separate, explicitly out-of-scope latent risk, not
silently expanded into this fix.

### `stock_analyzer/investigator.py`

The 🔎 Portfolio Investigator's safety-critical core (F-275) — pure, no Streamlit/app.py
imports, deliberately does NOT import `ai_provider` (the caller injects an `llm_fn` callable so
this module never depends on which provider/model is configured).

**Fixed input vocabulary** (`AVAILABLE_INPUT_VOCAB`): `trades_df`, `exit_signals_df`,
`recs_df`, `current_prices`, `spy_close_by_date`, `port_df`, `universe_set`, `watchlist_set` —
the ONLY data_bundle keys any toolbox entry's `needs` may name; extending this is a deliberate,
reviewed toolbox change, never something a plan step can request ad hoc (`universe_set`/
`watchlist_set` added 2026-09-20 for `classify_buys`, below). `_EMPTY_IS_FAILURE_KEYS`
(`port_df`, `current_prices`, `spy_close_by_date`, `universe_set`) treats an empty-but-present
container as a failed fetch; `trades_df`/`exit_signals_df`/`recs_df`/`watchlist_set` are
deliberately excluded — a genuinely empty trade history, zero signals/recs on record, or a
genuinely empty watchlist are all legitimate real states.

**`TOOLBOX`**: `closed_lots` (`investor_mirror.build_closed_lots`), `classify_sells`
(`self_track_record.classify_sells`), `classify_buys` (`self_track_record.classify_buys` +
`self_vs_engine_summary` — the BUY-side sibling of `classify_sells`, added 2026-09-20 after a
real gap: the toolbox could answer "is my own SELL instinct beating the app's exit calls?" but
not the BUY-side equivalent; needs `universe_set`/`watchlist_set` in addition to
`trades_df`/`recs_df`/`current_prices`/`spy_close_by_date`), `protective_outcomes`
(`protective_track_record`'s compute/collapse/headline trio), `recalculate_holdings`
(`db.recalculate_from_trades`), `rec_outcomes` (`recommendations_history`'s match/compute pair —
cannot isolate one single named recommendation by ticker+date, only the aggregate acted-vs-skipped
track record), `ticker_sectors` (static `portfolio.TICKER_SECTORS` lookup, no fetch), `live_prices`/
`spy_history` (trivial passthroughs — the actual fetch already happened upstream in the app's
own Fetch stage), `sector_exposure` (`portfolio_qa.sector_composition`, itself a thin wrapper
around `portfolio.sector_exposure` — dollar-weighted sector concentration, added 2026-09-18
after a real production question exposed that no other toolbox function surfaces a per-position
market value; more complete than `ticker_sectors`' bare lookup since `port_df`'s own `Sector`
column already went through the live app's full curated-map → `.info` → cache → "Other"
resolution chain). Each entry carries a `summary` (shown to the plan LLM) and a per-entry
`cannot` list of out-of-scope example phrasings, kept per-function rather than one global list
since each function's blind spots are specific to what it measures.
`forward_alpha_at_horizon` was built then deliberately removed before ship — see F-275.

**`parse_plan`/`validate_plan`** — the code gate. `validate_plan(plan, available_inputs)`
returns `("refuse", reason)` unconditionally on `answerable=False`, empty/missing steps, or any
unrecognized `fn_id` (no fuzzy matching); `("infeasible", reason)` when every `fn_id` is real
but the union of their `needs` isn't a subset of `available_inputs`; `("ok", "")` otherwise.
Refusal is this closed-enum CODE decision, never the LLM's own self-report.

**`build_plan_prompt`** enumerates the toolbox (id/summary/needs/cannot) and instructs strict
two-shape JSON output. Two explicit rules beyond "pick a real function": (1) use shape 2 rather
than forcing a poor-fit function into shape 1; (2) an open-ended overall-verdict question with
no named analytical angle ("is my portfolio good?") must be refused and the investor asked to
name a specific angle, rather than chaining several unrelated functions into a pile of facts —
added after `claude-sonnet-4-6`'s first real refusal-eval run misclassified exactly this
question class (see F-275).

**`investigate(question, data_bundle, llm_fn, history_questions=None, max_calls=None)`** — the
5-stage pipeline (plan → fetch-already-done → verify → compute → report), fixed and bounded.
At most one re-plan attempt; `INVESTIGATOR_MAX_LLM_CALLS` is a hard ceiling regardless. Returns
`{question, answered, status ("ok"/"refused"/"no_plan"/"incomplete_data"/"report_failed"),
reason, plan, facts, report_text, trace, calls_made}` — `trace` is the list of `fn_id`s actually
planned, feeding the UI's always-available trace expander. `history_questions` carries prior
QUESTION TEXT ONLY, never a prior report — closing the same "soft conclusion trusted as hard
fact" failure mode `portfolio_qa.py`'s own multi-turn history already avoids.

**`verify_fetch(fetched)`** gates `execute_plan` — a `None` value is always a failure for any
key the plan actually needs; for `_EMPTY_IS_FAILURE_KEYS` members, an empty-but-present
container also counts as failure. **`build_sync_draft(question, report_text, targets)`** is
zero-I/O by design — the running container's filesystem is ephemeral with no path to the
owner's git working tree or local memory files, so an in-app write would create a phantom edit
nobody ever sees while looking like it succeeded; it only formats candidate markdown for the
owner to copy/download and paste into the repo themselves.

**`EVAL_PASSED_MODELS`** — the ship gate deciding which `(provider, model)` pairs may ever be
selected in the tab: a deliberate, reviewed, manually-curated set, grown only after a real live
run of `scripts/investigator_eval.py` records 0 misclassifications — never speculative, never
automatic, mirroring `ai_provider.AI_PROVIDERS`' own one-model-at-a-time growth discipline. A
cross-module test asserts every entry still exists in `ai_provider.AI_PROVIDERS` so it can't
silently drift onto a renamed/removed model.

### `stock_analyzer/tax_report.py`

Phase 1 of the 📄 Reports feature (F-276) — realized-gains tax report, rendered on the 📄 Reports
page (a tab on 💰 Account until 2026-11-10, F-276d). Pure, no Streamlit imports.

**`build_realized_lot_ledger(trades_df, tax_year, today=None) -> dict | None`** — a FIFO
closed-lot replay, deliberately a SEPARATE implementation from `tax_advisor._build_open_lots`,
not a reuse of it: that helper only tracks currently-OPEN lots as `[shares, buy_date,
split_ratio]` with no cost-basis field (its consumers need holding period only, not dollar
gain — a matched SELL just discards the lot it consumed). A realized-gains report needs the
CLOSED-lot history with a cost-per-share on every lot, so this module mirrors
`_build_open_lots`'s exact BUY/SELL/SPLIT/split-pro-ration conventions (including the
no-prior-lots SPLIT-seed edge case, where `cost_known=False` rather than a fabricated zero cost)
but additionally tracks `cost_per_share` and records every closed match. **One deliberate
correction versus `_build_open_lots`:** every date is converted to America/New_York
(`tax_advisor._ET`) before `.date()` is taken, rather than a bare UTC `.date()` — harmless for
`_build_open_lots`'s own day-count use, but not acceptable for a tax-YEAR boundary, where a
late-evening Dec 31 ET trade could otherwise parse as UTC Jan 1. Applied consistently across the
closed-lot dates, the independent `stored_realized_total` reconciliation loop, and
`available_tax_years`, so no cross-path date-boundary divergence is possible.

A SELL that exceeds all available lot history (e.g. broker-imported partial history) reports its
unmatched remainder as `term="Unknown"` — never a guessed ST/LT term or a fabricated cost —
falling back to that SELL row's own stored average-cost `cost_basis`/`realized_pnl`, prorated to
the unmatched share fraction.

**Reconciliation:** `stored_realized_total` sums the journal's stored (average-cost-method)
`realized_pnl` for the tax year independently of the FIFO replay, so `reconciles=False` is a
genuine signal — expected whenever a position was partially sold across lots bought at different
prices, since FIFO and average-cost allocate the same overall gain differently; both are valid,
neither is silently preferred.

**Wash-sale detection is not reimplemented** — every closed lot at a loss calls the existing
`tax_advisor.wash_sale_violation_after_harvest()` verbatim (full, unfiltered `trades_df`, since
the after-side check may need to see a BUY in the following tax year); the 3-state result
(`violation`/`pending`/`clean`) is a bare pass-through, rendered distinctly (`pending` never
collapses to `clean`).

Offline (`trades_df is None`) and genuinely-empty-year are distinct return states: `None` vs. a
shaped-empty dict (`rows: []`, all totals `0.0`, `reconciles=True`) — never collapsed.
`available_tax_years(trades_df)` backs the tab's year selector (distinct ET-converted years among
non-SPLIT SELL rows, descending). `format_ledger_csv`/`format_ledger_markdown` are pure
formatting helpers so `app.py`'s 📄 Reports page stays render-only wiring.

Awareness/archival only — issues no recommendation, gates nothing, adds no new constant (reuses
`TAX_STCG_THRESHOLD_DAYS`/`TAX_WASH_SALE_DAYS`). Not a `_GATE_FILES` member. Voluntary Opus
`reviewer` pass (money-math, not a mechanical trigger): SHIP, 0 blocking. Design:
`docs/plans/reports.md`.

### `stock_analyzer/performance_review.py`

Phase 2 of the 📄 Reports feature (F-276b) — the Performance Review, a second radio option inside
the same 📄 Reports page (F-276d). Pure, no Streamlit imports; all I/O (trades, rec/gate
rows, snapshot DataFrames, SPY price map) injected by the `app.py` caller.

**Hard architectural rule, verified not just designed:** `build_review(...)` is pure SYNTHESIS,
never a second computation. It delegates ALL alpha/banding math to the already-shipped
`rec_events_readout.enrich_and_grade`/`grade_by_rec_type` and
`gate_ledger_readout.enrich_and_grade`/`grade_by_gate`, filtering their input rows to
`[period_start, period_end]` before calling rather than reimplementing any grading logic — an
equivalence test (`test_recs_delegation_equals_direct_readout_call`/
`test_gates_delegation_equals_direct_readout_call`) calls the real delegate functions directly on
the same filtered input and asserts identical output, so this page cannot silently drift from
🎖️ Recommendation Outcomes / 🛑 The Road Not Taken.

**Seven independent sections** (`return_vs_spy`, `trade_behavior`, `recs`, `gates`,
`leverage_drift`, `risk_drift`, `risk_discipline`), each its own `{"status": "offline"|"empty"|"ok", ...}` —
`"offline"` iff its underlying loader argument was `None`, `"empty"` iff loaded but nothing falls
in the window, `"ok"` otherwise. One section's loader failing never forces another section
offline (tested directly).

**`return_vs_spy`** (an owner decision): SPY period return via `benchmark_mirror.price_on_or_before`
at both endpoints (nearest close ≤ target) vs. **realized trade P&L closed strictly inside the
window** (summed off `trade_analytics.compute_extended_stats()`'s windowed output) — not account
net-equity change (which would need an undisclosed deposits/withdrawals caveat), not deferred.
Explicitly labeled `"realized only — excludes unrealized moves on positions still open during the
window"` in both the pure dict and the rendered caption.

**Fix, same day, from a live owner screenshot:** the first ship showed SPY's return as a
percentage next to the owner's own figure as a bare dollar amount — not actually comparable, so
there was no way to read "did I beat the market" off the screen. `realized_return_pct` (realized
P&L ÷ `total_cost_basis`, the total cost basis of the shares closed this period — a denominator
owned entirely by the same trades the numerator covers, not account equity) and a
`delta_vs_spy_pp` badge were added so the two figures looked apples-to-apples.

**Reframed 2026-10-01 — the "apples-to-apples" fix above was itself wrong.** A live review of
the owner's real Q3 2026 found `realized_return_pct` divides by the SUMMED cost basis of every
closed lot, which counts the same recycled capital once per round trip (84 trades on ~$5-8k of
capital summed to ~$95k of "deployed" cost basis) — so it's closer to an average per-trade return
than a period return, and comparing it to SPY's period return with a delta badge actively
misleads: the tile showed "+0.49%, -2.03pp vs SPY" while the owner's REAL account return
(confirmed against a Robinhood statement) was +19.44%, the opposite verdict. `delta_vs_spy_pp` is
now REMOVED from the dict entirely (not just hidden in the render — a field left in the output
invites a future render to re-add the badge). The tile is relabeled "Return on Capital Cycled
Through Closed Trades," and the caption states explicitly that it is not the account's return and
not directly comparable to SPY's own period return. See memory
`project_q3_2026_return_review`/`project_performance_review_return_tile_redesign` for the full
analysis behind this reframe and the "Part B" section immediately below for the real account-level
return-vs-SPY block it set up.

**Part B shipped same day — `account_return` (the real headline).** Once the owner ran the
gating live-data audit (a real Robinhood August statement chained forward through 10 real trading
days of September activity landed EXACTLY on the recorded `cash_balance` to the penny, and the
full month matched to the cent on 11 of 14 testable days), a first-vs-last `account_daily_
snapshots` lookup plus `account.money_weighted_return()` (the SAME formula 💰 Account / 🎯 My Edge
already use) became safe to ship — still never `capital_vs_margin`'s backward-reconstruction
engine, which stays explicitly out of scope for this module.

- `_valid_snapshot_row(row)`: a usable anchor needs `net_equity` present and `cash_as_of` dated
  the SAME ET calendar date as `snapshot_date` (catches a stale carried-forward cash read).
  Deliberately does **NOT** reject a day merely because a trade happened on it — the original
  design's worry (the EOD cron pairs end-of-day holdings with a possibly-midday cash balance) was
  disproven by the audit above; a blanket same-day-trade rejection would have withheld this
  feature almost every day for an account that trades this often.
- `_account_return_section(account_snapshots_df, account_flows_rows, period_start, period_end,
  spy_prices_by_date)`: d0 is the SPECIFIC NYSE trading session immediately before `period_start`
  — if missing/invalid, NEVER silently substituted with an earlier date (status becomes
  `pre_coverage`, with a `secondary` sub-dict giving the same two-point figure over whatever
  sub-range of the period IS covered, labeled with its own dates, never the period's name). d1
  searches BACKWARD to the latest valid snapshot on or before `period_end` — this asymmetry is
  deliberate: d1 answers "as of the most recent close we have good data for" (e.g. today's EOD row
  not written yet), which is a liveness gap, not a data-quality substitution the way redefining d0
  would be.
- **Flow-boundary rule**: deposits/withdrawals are filtered to `d0 < flow_date <= d1` before
  reaching `account.money_weighted_return()` — a flow dated exactly `d0` is excluded, because the
  EOD snapshot for `d0` already reflects it. Since 2026-11-15 (scorecard C3b) `money_weighted_return`
  itself uses the same (d0, d1] window, so this caller's pre-filter is redundant but harmless.
- `monthly_account_returns(...)`: one row per calendar month FULLY contained in the selected range
  (a partial edge month is skipped, never clipped to a confusing sub-month figure); each row is an
  independent call back into `_account_return_section`, so a month's figure always equals what a
  standalone call over just that month would produce.
- `earliest_valid_account_date(df)`: new public function backing app.py's "Since Tracking Began"
  period preset.
- **Supersedes the 2026-09-18 decision** (above) that picked realized-only specifically to avoid
  the deposits/withdrawals ambiguity — `money_weighted_return` closes that ambiguity, which is
  exactly why the owner approved re-opening it this session.
- **Deliberately NOT built**: a realized+unrealized+carry additive breakdown. `realized_pnl`
  books against ORIGINAL cost, so a position bought before the period and sold mid-period can book
  a "realized gain" that contributed ~$0 to the period's actual account return — additive would
  mislabel the residual or even flip its sign. Account return vs SPY is the one headline; realized
  P&L stays a separate, explicitly non-additive figure.
- `app.py` render: a new "💰 Account Return vs SPY" block sits ABOVE "Return on Capital Cycled",
  which now drops its own SPY tile (and points up to this section instead) only when
  `account_return.status == "ok"` — every other status renders the original 3-column layout
  byte-for-byte unchanged, so a user whose account never reaches "ok" sees no behavior change.
  `build_review` reads the new wide, unscoped `account_return_snapshots_df`/`account_flows_rows`
  params for this section — kept entirely separate from the EXISTING period-scoped
  `account_snapshots_df` param `leverage_drift` still uses unchanged.
- No new `constants.py` value. 47 new tests (across 4 Opus review rounds — see `docs/shipped-log.md` for the two real bugs those rounds caught, including a `spy_return_pct`-withhold fix for when today's SPY close hasn't posted yet), full suite 6781 passed.

**Below-floor framing** (a second owner decision): a period under `REC_OUTCOME_MIN_CALLS`/
`GATE_LEDGER_MIN_CALLS` etc. shows raw period counts + a descriptive matured-subset mean alpha as
`below_floor=True`, and **never** renders a "building"/"early"/"firm" verdict band — that framing
stays exclusively on the all-time standalone pages, so a thin custom period can never visually
contradict the all-time verdict there. Within that: `rebal_trim`/`beta_trim` are graded as
portfolio-metric deltas, not alpha, per `rec_events_readout`'s own §11 redline — they expose only
raw `n_calls`/`n_distinct_tickers`, `mean_leg_a_alpha_pct=None`; only `diversify_add` (the one
rec_type with a genuine alpha leg) gets the descriptive mean. Gates always carry their
`mean_alpha_pct` regardless of floor (per owner decision — `grade_by_gate` already computes it
unconditionally).

**`hold_days` integrity**: `_windowed_ext_df()` runs `compute_extended_stats()` on the FULL trade
journal FIRST, then filters the OUTPUT frame by its own date column — never the input `trades_df`
— so a SELL's nearest-preceding-BUY match inside the window survives even when that BUY sits
before `period_start` (mirrors Phase 1's own `_build_open_lots`/FIFO date-filtering discipline).

**Deliberately excluded from v1**: `self_track_record.py`/`protective_track_record.py` (all-time
behavioral measures with per-trade maturity floors, not sub-window measures — period-scoping them
would either mislead or just re-show a permanent "building" band) and `capital_vs_margin.py` (a
heavy backward-reconstruction engine, not needed here). `leverage_drift` instead reads a
start-vs-end delta directly off `account_daily_snapshots`' already-recorded (F-266) columns.
`risk_drift` discloses `corr_coverage_n` at BOTH period endpoints so a listwise sample-size shift
on the correlation figure is never misread as a real diversification change.

**`risk_discipline`** (F-286, engine lens only — declared lens too new to aggregate): measures
realized P&L against planned risk per closed episode. Reads from `r_multiple.episode_r_multiple()`,
which reconstructs the app's own ATR-based entry stop from price history (no lookahead, ≥15-bar
floor for a genuine ATR(14)). Below `PROTECT_TRACK_MIN_CALLS` resolvable episodes: per-episode
detail only, no aggregate. At/above floor: adds `mean_r`, `median_r`, `n_losers_worse_than_1r`,
`pct_losers_worse_than_1r` (descriptive only, explicitly NOT a "stop not honored" classification
— that needs owner-calibrated constants gated on data maturity). Renders as a 7th section on the
📄 Reports page with a one-line caption per closed episode on the 🧾 Prior Trades card.

CSV/markdown export (`format_review_csv`/`format_review_markdown`) mirrors `tax_report.py`'s
formatters. Explicitly checked for, and clear of, the `$`-pairing LaTeX rendering bug that shipped
in Phase 1's Tax Report the same day (memory `feedback_streamlit_renderer_mismatch`) — every
dollar-formatted value in the new `app.py` wiring is confined to `st.metric()`, which doesn't
render markdown/LaTeX.

No new constant, no `db.py`/`constants.py` touch, not a `_GATE_FILES` member — same footing as
Phase 1: no mechanical Opus-review trigger, but a voluntary pass was run given the framing risk of
a wrong return-vs-SPY comparison: SHIP, 0 blocking. Design: `docs/plans/reports.md`.

### `stock_analyzer/r_multiple.py`

Measures a closed trade's realized P&L against the planned risk. Pure measurement module, no
Streamlit, no DB calls, no gate/recommendation dependency. Two never-blended lenses: **engine**
(reconstructs ATR-based entry stop from historical price data, no lookahead, requires ≥15 prior
bars for a genuine ATR(14), never uses `risk._atr_value`'s mean-High-Low fallback) and **declared**
(reads a per-leg risk plan attached at BUY time). All-or-nothing per episode: any unresolvable leg
yields `r_multiple=None` with a reason, never a partial number. Four core functions:
`engine_reference_risk()`, `build_risk_plan()`, `episode_r_multiple()`, `add_flags()`. A companion
read-only script `scripts/r_multiple_legacy_report.py` (owner-run with their own Supabase
credentials, modeled on `scripts/exit_ladder_replay.py`) produces full historical reporting. No new
`constants.py` value — reuses `ATR_STOP_MULT` and `PROTECT_TRACK_MIN_CALLS`. Opus reviewer: SHIP, 0
blocking (one real finding fixed same commit: the "never blends" guarantee was accidental, hardened
to be explicit). Full suite 6823 passed.

### `stock_analyzer/equity_drawdown.py`

**LeverageLimits C0 (2026-12-24).** The retired `leverage_giveback.py` (F-287; its 🧾 Summary / Book
Safety render was removed by LeverageLimits U2 on 2026-12-23, leaving no caller) is deleted, with its
`assess` / `disclosure_lines` state machine and its tests. What survives moved here unchanged:
`_parsed_flow_events` (deposits positive, withdrawals negative; baseline / unknown types and unreadable
dates or amounts excluded, never guessed) and `flow_adjusted_equity_series(rows, flows)`, which subtracts
the net signed flow after the window's first row through each day, so a withdrawal doesn't read as a loss
and a deposit doesn't hide one; `flows=None` returns the raw series with `flows_checked=False`; a null or
NaN `net_equity` row stays `None` (`_num`). Pure, no Streamlit, no DB; must not import `margin`
(`tests/test_equity_drawdown.py`).

**LeverageLimits C4a (2026-12-24, dormant until C4b wires it).** `read(snapshots_df, flows, *, now_et, excluded=(), lookback=None)` measures the drawdown on the as-of record: the last NYSE session before today ET, all day (`performance_review.prior_trading_day`, the same session `market_trend.as_of_session` gives the trend hold); if that record can't be used (no record, left out after a late-logged trade, no equity figure, cash not read after that day's close) it falls back up to `LEVERAGE_TIER_ASOF_FALLBACK_SESSIONS` sessions and names the date used; a record that couldn't be checked against the trade journal, unread history or unread flows give `state` "unread" (the lower tier). The high is the peak of a chained, time-weighted index over the usable rows in the last `LEVERAGE_GIVEBACK_LOOKBACK_DAYS` sessions (each step removes that step's net deposit / withdrawal), so money moved in or out never reads as a gain or a loss. `tier_ctx(acct_df, flows, trades_df, *, now_et)` masks stale rows (`account_row_trust.exclude_stale_rows` + `drawdown_snapshots`, renamed from `giveback_snapshots`) and always returns a dict for `leverage_limits.limit_for`, which decides the tier. `LEVERAGE_GIVEBACK_MIN_HISTORY_DAYS` / `_CONFIRM_DAYS` are deleted. Known limits (register C4DrawdownResiduals): a row that is the window's high but can't be used is left out of the peak search, so the high can read low; a masked row comes back when the nightly repair restores it (the 21-session window sits inside the 35-day repair lookback), but an unsettled or missing high row never does; and a window with only the as-of record usable read 0.0% (the normal limit) until C4b added `LEVERAGE_TIER_MIN_USABLE_ROWS` (fewer usable records = unread, the lower tier).

---

### `stock_analyzer/etf_candidates.py` (F-288)

ETF new-pick eligibility — ETF-support Phase 2b. `etf_scoring.py` (Phase 2) gives a HELD ETF a composite verdict; this module decides whether an ETF can become a NEW Grow Today buy candidate at all. A separate `_GATE_FILES` module rather than growth inside `daily_briefing.py`/`etf_scoring.py`. Pure, no Streamlit/DB. Three owner decisions are encoded as approved:

- **D-M (macro scope)** — `etf_macro_block_reason` blocks on ANY imminent HIGH-impact macro event with a non-empty affected-sector set, not only the `"__ALL__"` (FOMC/GDP) sentinel. It decides on **set membership**, never on whether a reason string is truthy, so it fails CLOSED where the stock path's `if _macro_block:` would fail open on empty reason text.
- **D-A (unknown AUM)** — fails CLOSED: `total_assets` missing/NaN is "fund size unknown", the opposite default from `etf_scoring.etf_aum_thin`'s awareness-only fail-open, because this is a hard new-pick gate.
- **D-G (same-index duplicates)** — `resolve_etf_candidates(registry_payload, held_tickers)` screens out every other member of a registry group once any member is held (never "buy VOO" while SPY is held). `None` registry → returns `None` ("not evaluated"), distinct from `[]` ("evaluated, nothing eligible").

`etf_newpick_eligible(bundle, tone)` runs its checks in a fixed order, first failure wins, data-integrity before policy: data unavailable → not an ETF → stale prices → expense ratio unknown → ETF composite unavailable → fund size unknown / below `ETF_AUM_THIN_FLOOR_USD` (strict `<`) → not a bull day → `etf_total` below `COMPOSITE_STRONG_BUY`. The docstring is the authoritative list. Consumed by `daily_briefing.build_daily_briefing` (`etf_candidates=`), which renders blocked candidates in Grow Today's `etf_screened_out` expander. App side: `app.py`'s `_etf_candidates_for_grow()` is an isolation wrapper — any exception escaping the lane returns `None` with a caption, so it can't take the Brief (and protective Act Today) offline (2026-10-13); the cron's `compute_morning_picks` isolates the same lane.

### `stock_analyzer/sizing_path.py` and `stock_analyzer/trade_caption.py` (F-310, S-D: one sizing path)

`sizing_path.py` is the pure layer behind "one sizing path for every share count the app hands out" (`docs/plans/one-sizing-path.md`). It is a `_GATE_FILES` member. Every function is read-only over its inputs and never raises; a failure reads as "unknown" or "no size", never as a size.

- **Who may show a size:** `may_show_size(surface, action)` (D6; on the 📋 Watchlist only Ready to Enter rows) and `watchlist_no_size_caption(...)` for the rows that get none.
- **What you already hold:** `holdings_state(...)` (`"ready"` / `"flat"` / `"unknown"`), `held_value(...)` (0.0 = not held, `None` = couldn't check) and `unpriced_holdings(...)` (held names 🏠 Home couldn't price, so they are never sized as fresh buys). D4: with holdings unknown, nothing is sized.
- **Sizing an add:** `size_position(entry=, stop=, gross_book=, net_capital=, existing_value=, ...)` calls `risk.position_sizing` with the existing holding value, so `SINGLE_NAME_CEILING` and `NET_CAPITAL_POSITION_CAP_PCT` bind on the WHOLE position after the add (D1); no room → a no-size reason (gate G-31). `room_note(...)` is the "Capped by what you already hold" caption; `concentration_tile(...)` the Analysis "now → after" tile.
- **Grow Today's call for a held name:** `held_add_verdict(ticker, grow, *, brief_date, today, brief_epoch, epoch)` → `"add"` / `"paused"` (any `_PAUSE_BUCKETS` bucket, e.g. G-24/G-25/G-26/G-31) / `"not_called"` / `"unknown"` (brief not from today or the book changed since). Read by 📈 Analysis (`analysis_offer_held_add`, `analysis_holdings_unknown`, `add_call_box`) and, since S-D C5, the ⚖️ Rebalancer (`rebalancer.build_rebalance_plan(add_verdicts=)`).

`trade_caption.context_caption(label, score, shown)` is the caption beside 📈 Analysis's 📒 trade buttons. Since 2026-12-21 (batch 1b C1b, F-360) a Sell button is only ever "📒 Sell per Act Today", so a Sell-only row reads "Opens Trade Journal pre-filled with Act Today's sell call." on every label and a row with both buttons names each pre-fill; the old "Selling goes against today's … call … you choose" wording is gone.

**Ratchet:** `tests/test_sizing_ratchet.py` (S-D C8) fails on a new direct `position_sizing(` call outside the reviewed spots (`sizing_path` 1, the `daily_briefing` Grow Today adapter 1, `app.py` 3), on an alias or import elsewhere, and if the 📋 Watchlist panel's call loses its `_wl_may_size` gate.

### `stock_analyzer/daily_budget.py` and `stock_analyzer/budget_view.py` (F-306, daily new-position budget)

`daily_budget.py` is the pure engine; it never mutates its inputs, takes `now`/`today` as parameters, and must not import `stock_analyzer.margin` (awareness-only invariant, `tests/test_margin.py` `_GATE_MODULES`) — callers resolve net capital and pass numbers in, as `risk.py` does. `buys_on_et_day` sums one ET day's logged BUY dollars per ticker (`None` when the trade log can't be read); `trades_after` returns every trade CERTAINLY after the cash record's `updated_at` (`sync_timing.after_sync`), whatever its date, and `trades_after_split` also returns the rows that may already be in the cash record (a blank-time or 16:00-anchor row on the cash record's own day: BUYs still subtracted, SELLs not added, `budget_basis`'s additive `lag_uncertain` / `lag_uncertain_tickers`); `budget_basis` turns F-255's net capital (or gross book + cash when unlevered) into the lag-corrected basis, returning state `ok` / `unknown` (no or stale cash record) / `called` (net capital ≤ 0 → budget 0); `allocate` hands out sizes in `candidate_sort_key` order — `(is_etf, -composite, -momentum, ticker)`, a missing composite last, the ticker tiebreak making the cron and the app agree — after counting logged buys and today's allocations (an allocation is replaced by a logged buy, never double-counted; an allocated ticker keeps `min(allocated shares, current F-255 shares)` and consumes nothing new; a candidate already carrying a no-size marker passes through); `apply_to_sizing` writes the result onto a sizing dict (`budget_capped`/`budget_exhausted`/`budget_reserved`/`budget_unknown`). `BUDGET_SIZING_VERSION` = 14 matches `daily_briefing.SIZING_FORMULA_VERSION` (the current values; the history is in the comment above each).

`budget_view.py` is the app layer: `budget_inputs` (since U7 C3 an alias of `effective_capital.budget_inputs`, built only inside `effective_capital.resolve` from the RAW journal net plus the Robinhood frame; every basis goes through `effective_capital.reconciled_basis`, the same in the app and the cron) builds the same input dict the cron's `compute_morning_picks` builds; `postpass` runs after `build_daily_briefing` on BOTH `_home_synth_cache` paths (the memoised brief stays budget-free) and publishes `_new_position_budget_cache`; `card_note`, `status_line_text`, `over_line_text` and `lag_uncertain_text` render the `hold_reasons` / basis-uncertainty wording; `plan_downstream` sizes asks from what is left after the allocations and Grow Today. Until F-393, `wl_plan_cache` / `wl_plan_known` published and validated `_wl_budget_plan_cache` — the Watchlist's ENTER_NOW ASKS (ticker, composite, price, F-255 sizing), not their sizes, valid for the same ET day and `_coord_epoch()`; Analysis re-ran the same joint plan over them with its own current basis, trades, allocations and Home cache. Since F-393 (BuyWindowSplit Part 2 C4c, 2026-12-27) no page calls `plan_downstream` and nothing writes `_wl_budget_plan_cache`: `page_sizing.plan` (mode "watchlist" for 📋 Watchlist, "analysis" for 📈 Analysis and the 🏠 Research / 🔍 Scanner / 🔔 Catalyst relays) is the one sizing entry point and calls `plan_downstream` itself after its session hold and its `cache_in_session` check; `wl_plan_cache`, `wl_plan_known`, `needs_watchlist`, `grow_sector_tickers`, `ANALYSIS_WITHHOLD_WITHOUT_WATCHLIST` and the `need_wl` / `wl_cache` / `epoch` parameters of `plan_downstream` were deleted in C4d (`415167b8`), with the `_wl_budget_plan_cache` registry entries; `buy_preview` is the Trade Journal's awareness-only confirm line; `rec_budget_state` maps a sizing dict to the `recommendations.rec_budget_state` code. Both modules are in `_GATE_FILES`.

**Owner-set sectors (F-349, SectorSetInApp, 2026-12-19)** live in `owner_sectors` (`docs/sql/owner-sectors.sql`): primary key `ticker` (CHECK upper-case and trimmed), `sector` NOT NULL with a CHECK equal to `sector_vocab.CURATED_SECTORS` (a test pins the SQL list to it, so a curated rename forces the DDL edit), audit-only `provider_sector` / `provider_industry` / `suggested_sector` (no gate reads them), `set_via` in `system_trust` / `log_trade`, `created_at` / `updated_at`; RLS `FOR ALL TO service_role`. Reads: `db.load_owner_sectors_or_none()` (`None` = couldn't read, `{}` = empty); writes only from the app: `db.insert_owner_sector` (insert, never upsert: a duplicate is "exists") and `db.delete_owner_sector` (compare-and-delete on ticker + expected sector: no match is "changed"), both read-only-viewer gated. The app reads once per session (and again on 🏠 Home / 🩺 System Trust after a failed attempt, or on the System Trust refresh), keeps the last good copy for the process (`owner_sectors.install`) and pins it per run; a changed fingerprint bumps `_coord_epoch()`. Each cron lane reads once in `cron_runner.main()` after the off-day return (`_install_owner_sectors`; a failed read is not a lane failure). 🩺 System Trust ② tracks the table (existence only).

**Allocations** live in `new_position_budget_allocations` (`docs/sql/new-position-budget-allocations.sql`): primary key `(budget_date, ticker)`, `dollars > 0 AND dollars < 'Infinity'`, `source` in `scan:morning`/`scan:watchlist`/`intraday`, RLS `FOR ALL TO service_role`. Only the cron writes them (`headless_alert_engine.run_daily_budget` → `db.save_budget_allocations`, first writer wins via `ignore_duplicates=True`, weekend/holiday rows dropped, a naive datetime rejected); the app reads `db.load_budget_allocations_or_none(day)` (`None` = couldn't read, `{}` = none today). **BuyWindowSplit 1b (2026-12-05):** nullable `released_at TIMESTAMPTZ` (`docs/sql/new-position-budget-allocations-released-at.sql`) is the one app-side write: `db.release_budget_allocation(day, ticker, now_et)` UPDATEs `released_at` where it is NULL, for today's ET trading day only (read-only no-op, never inserts, never raises). A released row stays in the map with `released_at` set; `daily_budget.allocate` counts it as no room and gives that ticker `budget_exhausted` with `exhausted_by` "released" (`apply_to_sizing` → `budget_released` / `budget_released_at`), `budget_room.holders` drops it, and `budget_view.plan_downstream` never mirrors a released ticker from a Grow Today or Watchlist result. An unparseable `released_at` makes the read `None`. The cron's `_released_today` leaves released names out of the scan and intraday emails only. **For history readers:** a released name keeps `recommendations.rec_budget_state` "budget_exhausted" (no new code value) and `BUDGET_SIZING_VERSION` stays 7, so a `budget_exhausted` row whose (rec_date, ticker) allocation has `released_at` set is an owner release, not a full budget (rare in practice: the rec-log upsert ignores duplicates and the 09:45 row lands first). The scan lane allocates jointly over the #1 Go pick and the Watchlist entries, writes, then logs recs and sends; a save is failed unless `error is None and saved == n and not dropped_invalid`, and a failed save still sends the emails with a footer and fails the lane. The app's own strict reads (`_budget_strict_trades`, `_budget_strict_allocations`) are cached per `_coord_epoch()` and a 5-minute bucket, and the trades cache is popped after every `save_trade`/`delete_trade`.


**Post-trade sector and group rooms (F-381, ClusterWeightUncapped C5a + C5b, 2026-12-24; `docs/plans/c5-group-sector-room-spec.md`).** `cap_room.py` (a `_GATE_FILES` member, pure, never raises) builds the rooms `daily_budget.allocate(rooms=…)` sizes against: `frame_of(port_df)` (each holding's market value and sector; the denominator is the pre-trade gross), `meta_of` (a candidate's sector, `sector_exempt` and `group_room` stamp; `group_cap` stamps every cleared survivor with `room_stamp`, `watchlist_card._stamp_room` stamps an Enter Now card), `build_rooms(frame, items, links)` (the first item per ticker wins; the Brief's `grow["room_links"]`, measured once by `group_cap_surfaces.attach_room_links`, are applied with `apply_links`), and a union-find `Ledger` that seeds today's live allocations (an unstamped or unreadable one is charged to every room, worst case), charges each buy as it is sized and merges a group with its DIRECT, bought neighbours only (`Ledger._joined`). `cap_room.NOT_WIRED` (the default) is byte-identical to pre-C5 sizing (a SHA-256 over 400 seeded cases pins it). Wired since C5b: `budget_view.postpass(…, port_df=…)` (Home's four republish paths) and the cron's `run_daily_budget(room_frame=…, known_items=…, room_links=…)` on the scan and intraday lanes (pass 2 charges the sizes pass 1 gave to names already logged today through `cap_room.carry` → `extra_committed`; pass 1's other sizes are allocations the seed charges). `_plan` (📈 Analysis, 🏠 Research, 📋 Watchlist) passes rooms since C5c (C5c-1 `2fc27387`, C5c-2 `b27af150`, 2026-12-25): `plan_downstream(..., port_df=cap_room.NOT_WIRED)` forwards `port_df` to the per-ask run, the base run and `_plan`, and app.py's `_budget_downstream_plan` requires it (📈 Analysis / 🏠 Research pass `_port_df_enriched` only when `_frame_current()`; the 📋 Watchlist passes its frame unless it reads Home's frame while `_frame_current()` is False). After the `not known` return `_plan` reads `cap_room.frame_of(port_df)`: an unreadable frame withholds every ask (`ROOMS_FRAME_WHY`, rows marked `rooms_frame`) when the basis is ok and the trade log and emailed sizes were read; otherwise `cap_room.build_rooms(frame, cands)`. Grow Today pseudo-allocations take their stamp from Home's `_new_position_budget_cache.bucket_of`; Watchlist pseudo-allocations take `cap_room.row_stamp(cap_room.meta_of(ask, frame=frame))`; both carry `pseudo: True`, which `cap_room.Ledger._seed(holder=False)` charges but never names as an emailed holder. Asks carry `sector` / `sector_exempt` / `group_room` (`buy_size.ask_for` from the decision's `sctx`, the asset type and `analysis_fit_hold.apply_group`'s CLEAR stamp; `watchlist_asks` from the stamped Watchlist cards, `watchlist_card.stamp_room`). An entry withheld because its stamp read `cap_room.UNKNOWN` becomes `room_unread` (sector before group; never over a released / reserved / no-price result) with `room_unread_note` and `ROOM_UNREAD_CLEARS`. Independent mode (📈 Analysis, 🏠 Research) gives each ask its own room; joint mode (📋 Watchlist) sizes the asks together. A run whose rooms couldn't be read (`room_unknown`: no frame while the frame was what withheld the sizes, or named candidates with no stamp) turns the cron lane red (`cap_room.failure_line`). Each allocation row stores `sector`, `sector_exempt`, `group_set` and `sizing_version` (`docs/sql/new-position-budget-allocations-room-stamps.sql`); `db.save_budget_allocations` strips the stamps and retries once on a missing-column error (`stamps_dropped`), and the loader falls back to the legacy select (rows then charged worst case). `BUDGET_SIZING_VERSION` = `SIZING_FORMULA_VERSION` = 14. **Page asks vs today's buys (C4g, 2026-12-27):** `page_sizing.plan(link_states=…)` pairs each sized, unreserved ask with today's bought and allocated, not-held names (`ask_room_links.pairs_for`) and links all but the pairs measured "clear"; a missing or raising callable links every pair. app.py's `_budget_downstream_plan` passes a callable over `_room_link_states(pairs, today, grow, seed, seed_trusted, now=)`, the measurement `_lane_room_links_brief` also uses: bundles from `_grow_composites`, then the page's own bundle (`seed`), then `load_all` / `_parallel_load_all` for the rest; `lane_room_links.measure` decides each state. Only pairs whose bundles both came from Home or a 6-month load are written to the per-day `_lane_link_pairs_memo` (a page seed is trusted only when its ticker is in `seed_trusted`); failed loads are skipped for one 5-minute bucket (`_lane_link_load_fail`); any error returns {} (all linked).

### `stock_analyzer/entry_eligibility.py` (F-307, shared new-entry check)

The one pure place for the checks that decide whether a NEW position may be called today: stale data, market tone, the macro calendar (G-07; G-28 on the Watchlist), negative news and earnings. Since 2026-12-23 (B3, G-40, F-374) the default list ends with the trades / sold-today, trend (G-37) and price-stretch checks, in that order: `check_stretch` holds a not-held new entry outside 🏠 Grow Today's lane (`grow_lane`, read once per decision by the caller with `entry_rr_hold.in_lane`) while (price − SMA20) / ATR14 on completed bars before `as_of` (`entry_stretch.measure`) is above `ENTRY_STRETCH_MAX_ATR`; an unmeasurable stretch holds as the abstention `stretch_unread`; `as_of` None = not wired. Grow Today's own `checks=` tuple never runs it. No clock reads (`now_et`/`today` are passed in), no `db`/app/streamlit/`margin` imports (AST-pinned), every threshold from `constants.py`. `classify_tone` is the single bull/bear/flat rule (the copies in `app.py` and `headless_alert_engine.py` were removed); `resolve_tone_state` uses today's Home market context only when `tone_available is True`, else a live read, else unavailable, and rejects non-finite values; `home_tone_state` lets the Watchlist and Analysis banners say truthfully where the read came from. `macro_block_map` / `macro_hold` and `data_trust_hold` are lifted verbatim from `daily_briefing._grow_today`, which now calls them (behaviour frozen by `tests/test_grow_today_golden.py`); `macro_block_map` returns `None` for unchecked events, distinct from a checked map with nothing blocked. `entry_check` runs an ordered tuple of small check functions (`DEFAULT_CHECKS`: stale → tone → macro → news → earnings; adding a check is one function plus one entry) and returns `{eligible, holds, binding, unchecked}`, never `None`; tone/macro holds carry the caller's gate id (`G-29`/`G-28` on the Watchlist). Surface helpers: `watchlist_run_ctx` / `watchlist_ticker_ctx` (per-run tone + macro map; per-ticker curated sector + news from `curate_news_items` over `news_raw`), `watchlist_banner` / `tone_source_line`, `emailed_then_held_line`, `held_budget_footer`, `watchlist_held_cache` / `journal_hold_note`, `email_footer_lines`, and the Analysis decision `analysis_entry_hold` / `analysis_entry_decision` with `analysis_gate_tiles`, `analysis_hold_banner`, `analysis_shares_label` and `analysis_notes`. Consumers: `watchlist_advisor.build_watchlist_recommendation(entry_ctx=…)` → action `ENTRY_HELD` (fails closed to `check_failed`); the 📋 Watchlist page (publishes `_wl_held_cache`, TIER_DECORATIVE); `headless_alert_engine.compute_watchlist_entries` (fed `compute_morning_picks`' `entry_context`, so both 09:45 emails share one tone read); 📈 Analysis's `_an_sizing` choke point. `budget_view.watchlist_asks` builds the Watchlist's budget asks from ENTER_NOW cards only. Plan: `docs/plans/shared-entry-check.md`.

**Buy-check C4a (2026-11-27; `docs/plans/entry-fail-closed-c4-spec.md`):** a market move that couldn't be read now HOLDS a new entry instead of failing open (owner D1 of 2026-10-16 reversed for these surfaces). New gate module `tone_freshness.py` (pure, no clock) decides when 🏠 Home's tone read may be reused by another page: `home_read_state(home_ctx, home_is_today, now_et)` is `usable` only while the read is strictly under `TONE_HOME_READ_MAX_AGE_MINUTES` (30, an alias of `BRIEF_AUTO_REFRESH_MINUTES`) old and in the same price-move session as now (`session_label.price_move_session`; a pre-open read stops counting at 09:30); otherwise it is `not_today`, `failed`, `aged`, `other_session`, `no_read_time` or `unreadable`, and `why_for_state` maps that to the `why` carried by `resolve_tone_state(..., now_et=..., live_read_at=...)` (`now_et=None`, used by the cron and Home's redeploy site, keeps the old rule). `unread_reason`, `unread_detail` and `session_phrase` word it. Pages read the S&P live through `app._cached_sp500_read` when `entry_posture.page_needs_live` says so. `check_tone` returns a `tone_unread` hold (no gate id, no ledger row) for an unavailable tone; `_ABSTENTION_CHECKS` and `_binding_hold` make a policy hold (G-28, news, stale) bind ahead of it so its ledger row is kept, with `holds` order unchanged. `watchlist_banner` gains an `unread` box and a `tone_line` caption. Grow Today's own hold is C4b (next paragraph).

**Buy-check C4b (2026-11-27; same spec, owner U2 / U3):** Grow Today holds every entry on an unread or not-today market. `tone_freshness.grow_entry_hold(market_context, today)` (no clock; `today` passed in) returns None, or a JSON-safe dict of strings `{check, reason, clears_when, banner, session}` with `check` = `tone_unread` (S&P 500 read failed: `tone_available` False, a non-finite `sp500_pct`, a present but unreadable `tone_read_at`, or no context) or `tone_not_today` (the read's `session_label.price_move_session` isn't `(True, today)`: pre-open, weekend / holiday, or a read from an earlier day); a context with neither `tone_available` nor `tone_read_at` (legacy / tests) is not held, and an exception fails closed to `tone_unread`. `daily_briefing._grow_today` calls it right after the scan-hold block: `tone_unread` returns early before the bear branch; a bear read keeps its branch (G-23 row, message names the session via `session_phrase`); `tone_not_today` returns early after it. The held return copies the bear return's keys with every pick / add / ETF / flat-day list empty, `tone` as passed ("flat" on an unread day), `sp500_pct` None when unread, `entry_hold` set and `adds_paused` / `unevaluated_leads` kept as no-size disclosure; the bear and normal returns carry `"entry_hold": None`. `build_daily_briefing`'s default context (no `market_context`) has `tone_available` False, so it holds. `gate_ledger.build_suppression_rows` returns `[]` when `entry_hold` is a dict (no `__MARKET__` row on a tone-unread day). Readers of `grow["tone"]` check the hold first: `sizing_path.held_add_verdict` (`not_called` with the hold reason), `hold_reasons` (`leads_note` / `adds_paused_note` / `adds_paused_label` take `hold=None`), and the headless diag (`entry_hold` = the check name, `bar` None). Pure views for the render: `grow_count_text`, `grow_header_view`, `tone_card_view` (an unread read never reads "Hold Steady — Mixed Market" or "+0.00%"; the last session comes from `price_move_session`, which knows holidays; since batch 1b C1c, F-361, it takes Home's `entry_day_view.day_state` and labels a held / protect day on a non-bear read "⏸ New Entries Held" and an offline Brief "⚪ No Buy Decision — Today's Brief Didn't Build", with `card_tone` "held" for the amber colours; Home passes None to `day_state` when `is_offline_brief`). `app.py`: `_render_grow_today` reads `entry_hold` before `bear_msg` and shows one `st.info` banner; `_market_tone_cache` is None on an unread day; `_synth_sig` carries `session_label.price_move_session(_now_et())` and `_SYNTH_SCHEMA_VER` is 37. `providers/yfinance_provider.py` `market_indices` omits a series with fewer than 2 bars instead of making up a 0.0% move. Cron: `diag["entry_hold"]` drives the 0-pick log; a `tone_unread` run appends a failure line to the scan lane (`_run_scan`) and the intraday lane (`_run_intraday`), so the heartbeat goes red and the failure email goes out.

**Buy-check C4m (2026-11-27; `docs/plans/entry-fail-closed-c4m-spec.md`, owner Q1–Q4):** an unreadable macro calendar holds new buys. New gate module `stock_analyzer/macro_read.py` (pure, no clock; must not import `entry_eligibility`): `CHECK_UNREAD` ("macro_unread"), `events_or_none` (a list, incl. `[]`, as is; anything else None), `events_unread`, `map_unread` (= `macro_sector_gate.decide(None, map)` reads "unchecked": None or a malformed map), `unread_reason`, `entry_hold` (the per-name hold dict), `grow_hold(tone_hold=None)` (Grow Today's JSON-safe hold; merges a `tone_not_today` hold's clear condition and session), `retry_caption`, `failure_line`. `entry_eligibility.check_macro` turns the old "unchecked" state into the `macro_unread` hold, and `_ABSTENTION_CHECKS` = {`tone_unread`, `macro_unread`} keeps any policy hold binding over it; `watchlist_banner` returns a `macro_unread` block (one name list when tone is also unread). `daily_briefing._grow_today(..., macro_unread=False)`: `build_daily_briefing` passes `macro_read.events_unread(macro_events)`, and the hold returns after the `tone_unread` and bear branches, before `tone_not_today`. `headless_alert_engine.compute_morning_picks` now leaves `macro_events` None on a failed build (no `… or []`; the old `entry_macro_events` split is gone, one name feeds Grow Today and both entry contexts); `cron_runner` appends `macro_read.failure_line` to the scan / intraday failures (owner Q2). `macro_calendar.build_macro_calendar` guards its FRED step (a FRED failure keeps the static rows, owner Q3; `api_health` records it). 🏠 Home builds the calendar inside a try and caches only a list under `_macro_cal_{date}`, so a failed build is retried on the next Brief rebuild instead of crashing the page; the two Home readers of `_macro_events` (Command Center catalysts, pre-market events) are None-safe. `_SYNTH_SCHEMA_VER` 38. Calendar coverage running out still reads as nothing due (owner Q4; bug-register MacroCoverageExpiredOpen).

**Buy-check C5 A1 + A2, partial-book hold (2026-11-28, `31b402d2`; `docs/plans/entry-fail-closed-c5-spec.md` §3, owner QA1–QA4):** a holding that couldn't be priced makes its sector's weight read low. `buy_check_state.unpriced_holdings(holdings_rows, port_df)` returns `{TICKER: curated sector | UNPRICED_ALL}` (`"__ALL__"`) for every holding with shares > 0 (or unreadable shares) whose ticker has no frame row with a finite `Price` > 0 (a zero / invalid average cost never reaches the frame, so it counts, QA4; a 0.5-share lot with a price is priced), `{}` when none, None when unreadable; never raises. `fit_state` gains the additive key `"unpriced"` (that map / None; `unpriced_sectors` is built from it; the old `attrs["dropped_holdings"]` rule is retired). New gate module `sector_unpriced.py` (`CHECK` = `"fit_unpriced"`): `decide(sector, unpriced, *, lane)` returns a hold dict (gate_id None) for a candidate in an unpriced holding's curated sector, or in any classified sector under `UNPRICED_ALL` (QA1); an unclassified candidate is left to `sector_unknown`. Binding: `watchlist_advisor._portfolio_risk_gate` checks it after G-05, `sector_unknown`, G-06 and `fit_unknown`, before `beta_unknown`; `daily_briefing._grow_today` puts a held pick in the new bucket `fit_unpriced_picks` after the G-06 block, before sizing and the G-32 shadow (every return shape carries the key; `beta_fit=None` is unchanged), and `_add_block_gate` returns `FIT_UNPRICED` last, so a held add lands in `entry_held_adds` with check `fit_unpriced` (`sizing_path.held_add_verdict` → paused on 📈 Analysis / the ⚖️ Rebalancer). ETF picks never reach this lane. Cron: `compute_morning_picks` returns `fit_state`; the diag and `compute_watchlist_entries`' `checks_held` carry `fit_unpriced`; `sector_unpriced.email_line` puts one amber line in the 09:45 pick and Watchlist emails; the lane is not red. App: the 📋 Watchlist banner adds `sector_unpriced.page_line` for both the Home and self-built frames; Grow Today renders "⏸ Sector weight incomplete" / "⏸ Adds held — sector weight incomplete"; the 📈 Analysis "Sector cap" chip reads `sector_unpriced.analysis_tile` ("Weight incomplete (X unpriced)"; a measured breach stays ✗). Home's memo signature carries the unpriced map (`_SYNTH_SCHEMA_VER` 43). No ledger row, no constant.

**Buy-check C5 B, SoldTodayLeak (2026-11-28, `11ab1927`; spec §4, owner QB1–QB4):** a failed journal read reached the buy surfaces as an empty `st.session_state.trades_df` ("nothing sold today"). New gate module `journal_read.py` (pure, no clock; must not import `entry_eligibility`): `CHECK_UNREAD` = `"trades_unread"`, `CHECK_SOLD_TODAY` = `"sold_today"`, `unread_reason`, `entry_hold`, `grow_hold(tone_hold=None)` (merges a `tone_not_today` hold like `macro_read.grow_hold`), `retry_caption`, `failure_line(payload, entry_run)` (fires on diag `entry_hold == "trades_unread"`, diag `trades_read is False`, or `entry_run["trades_available"] is False`), `analysis_sold_today(decision, ticker)`, `same_day_sell_note(ticker, trades_or_none, buy_traded_at, today=None)`. `entry_eligibility.check_journal` (holds only on `ctx["trades_read"] is False`) joins `DEFAULT_CHECKS`; `_ABSTENTION_CHECKS` gains `trades_unread`; `trades_read=` threads through `entry_check` / `watchlist_run_ctx` / `analysis_entry_decision`; `watchlist_banner` returns a `trades_unread` block; `email_footer_lines` adds a line when `trades_available is False`. `build_daily_briefing(..., trades_unread=False)` / `_grow_today(..., trades_unread=False)`: Grow Today's whole-day hold order is `tone_unread` → bear (G-23) → `macro_unread` → `trades_unread` → `tone_not_today`. `headless_alert_engine._build_context` carries `trades_read` (the strict read is not None); `compute_morning_picks` passes `trades_unread=(ctx.get("trades_read") is False)`; `compute_watchlist_entries` reads the strict journal before building its run context and reports `entry_run["trades_available"]`; `cron_runner` logs "JOURNAL UNREAD — …" and appends `failure_line` to the scan and 11:30 failures (QB2). `hold_reasons.adds_paused_label` reads "Adds held — trade journal couldn't be read (n)". App: 📋 Watchlist, 📈 Analysis and the 🏠 Brief read `_budget_strict_trades()` (Home once per run: `_hd_trades` feeds both the held-lot ages, i.e. the G-24 cooldown, peak re-anchor and settling grace (QB4), and `_brief_trades`); both Brief builds pass `trades_df=_brief_trades` and `trades_unread=_brief_trades is None`, and the memo signature carries `_brief_trades is None` (`_SYNTH_SCHEMA_VER` 44). Not moved (named in the bug register): Home's risk build still reads the session frame (TrimSameDayBuyUnread), and the post-write reloads that set `trades_df` (TradesReloadLenient).

**📈 Analysis withholds a size on a portfolio-fit hold (2026-11-29; Batch 4b, `docs/plans/analysis-sizes-held-4b-spec.md`, AnalysisSizesHeld).** New gate module `analysis_fit_hold.py`. After the holdings-unknown / unpriced / held-add / sold-today pass, app.py calls `analysis_fit_hold.apply` for every not-held, priced ticker on a readable book: a stock goes through `watchlist_advisor.portfolio_fit_hold` (the public face of `_portfolio_risk_gate`, hard results only) over a context with the 📋 Watchlist's keys (`portfolio_ctx`; soft-only keys left out); a fund (`asset_type` ETF) goes through `beta_fit_gate.decide` only, the 🏠 Grow Today ETF lane's decision. A hard result sets `offer_size` False with a plain-text hold (`fit_sector`, `fit_sector_unknown`, `fit_beta`, `fit_unknown`, `fit_unpriced`, `fit_beta_unknown`, `fit_check_failed`); an already-held decision gets it appended. The book beta comes from `_port_risk_cache` only when `coord_freshness.classify(...)` is FRESH (as the Watchlist), else unread. `analysis_hold_banner` reads a hold's `same_check` (funds name Grow Today). Every Analysis size keys on `offer_size`, so the scorecard, Detailed Analysis, the export and the budget asks follow; the Gate-check tiles are unchanged.

**One buy check on the redeploy headlines (2026-11-29; decision-leak Batch 4, `docs/plans/redeploy-buy-check-batch4.md`, owner Q1–Q6; F-324).** New gate module `redeploy_buy_check.py`. `decide` runs, in order, missing bundle → Grow Today's per-ticker hold (`grow_ticker_hold` over `_GROW_PICK_HOLD_BUCKETS`, only when the brief's date and epoch are today's) → already held (`held_tickers` = holdings rows incl. unpriced + the frame's tickers; None = unreadable, the fit leg holds) → sold today (`sold_today.tickers_sold_on`; None = journal unread) → `entry_eligibility.entry_check` with stale / macro / news / earnings / journal → `beta_fit_gate.decide` → `sector_unpriced.decide`; the binding hold is the first non-abstention hold, an exception reads as held (`check_failed`). `entry_posture.redeploy_call(…, buy_check=)` (the `bundle` / `today` params and `_redeploy_earnings_text` are gone) keeps `grow_hold` first (rule #14) and sets `entry_called` only on a `pass` for the same ticker. app.py builds the inputs in `_redeploy_buy_check` and runs it only for an "entry" headline: 🏠 Home's Rebalance plan from Home's own `holdings_df` / `port_df` / `_port_risk` / `_macro_events` / `_brief_trades` (lane "pick"); 📡 Signals from Home's last build via `get_or_offline` (`_port_df_enriched`, `_last_held_tickers`, `_port_risk_cache`) plus the live strict journal and `_page_macro_events` (Home's events when built today, else the shared `_wl_macro_cal_{date}` read; lane "watchlist"). `sizing_path.held_add_verdict` takes required `home_ctx` (the memo's `_market_context`) and `now_et` and downgrades an "add" unless `tone_freshness.home_read_state` is usable; `entry_eligibility.journal_hold_note` gains `grow_hold` / `grow_entry_hold`. No new session key (§4.0.2 unchanged); `_SYNTH_SCHEMA_VER` and the memo signature unchanged (a render-time check over memo outputs and live reads).

**Sell cards: one per name, right size (2026-11-29; sell-cards Batch 3, `docs/plans/sell-cards-batch3.md`, owner ruling 7 + U1–U10; F-22a / F-25d / F-252 / F-323).** Two new gate modules. `sell_card_owner.py` decides which sell card owns a name (stop breach > deterioration EXIT > Sell signal > deterioration TRIM), the Sell rider shared by the app and the 08:00 email, and the peak basis + caveat (`peak_basis` stamped on each bundle by app.py and `headless_alert_engine._build_context`; a non-entry basis keeps the tier and adds the caveat). `broker_qty_check.py` turns `broker_sync.decide_drift_banner`'s already-filtered `diff` into a per-ticker map (None = not checked, {} = clean, else rh_more / rh_less / rh_none / rh_only with the snapshot time and stale flag), the dated per-card line (never a new size), the Robinhood-only (unprotected) lines and the email's unchecked footer line. The headless engine reads the broker snapshot in an isolated try (a failure leaves `broker_only` None and never aborts the alerts); `broker_only` items join the premarket fingerprint and `protective_resend.decide` as size-less pseudo-alerts (re-sent daily, never "worse", never a lane failure). Home builds the split-flagged set from its own split check (honours Dismiss) and passes it to both Brief builds, the alerts annotation and the Challenge call; it joins `_synth_sig` (`_SYNTH_SCHEMA_VER` 47). 09:45 exit box (ProtectiveEmailTidy (1)–(3), (9)): a name in today's row-10 open map with a `stop_breach` key stays while `util.stop_recovery_state` is active / unavailable; a failed deterioration / risk-off leg keeps the computed breaches and unions the saved rows; a payload with no coverage or with coverage gaps reads "couldn't check"; re-checked EXIT items carry `dd_from_peak_pct`.

**Buy-check C3a–C3c, the resolved earnings date (2026-11-28; C3a `9ccc3e51`, C3b `56ff9505`, C3c `45a72fba`; `docs/plans/entry-fail-closed-c3-spec.md`, owner Q1–Q9 with the 2026-11-27 amendments after the P1 probe):** Yahoo keeps a past earnings date on file for weeks and sometimes a wrong one. **C3a (resolution):** new gate module `earnings_date.py`, `resolve(*, is_fund, stale_copy, yahoo_dates, yahoo_status, xcheck, today)`, rules in order: fund → `not_applicable`; a saved last-good copy → `failed` / `stale_copy`; a Yahoo date ≥ today or an FMP upcoming date within `EARNINGS_XCHECK_HORIZON_DAYS` (FMP only when its read was ok) → `date` = the earliest (`disagree` when both exist and differ); FMP ok with a report carrying an actual EPS in the last `EARNINGS_REPORTED_CLEAR_DAYS` and no future date → `reported`; a Yahoo date in the past within `EARNINGS_PAST_DATE_HOLD_DAYS` → `failed` (`past_unconfirmed`, or `past_unchecked` when FMP couldn't be read), older → `reported_unconfirmed`; Yahoo status `no_date` → `no_date`; else `failed` / `read_failed`. New gate module `earnings_xcheck.py`: `calendar_index(today)` reads FMP's calendar with two calls (past [today − `EARNINGS_REPORTED_CLEAR_DAYS`, today − 1], future [today, today + `EARNINGS_XCHECK_HORIZON_DAYS`]; any failed call → the whole index `failed`, never an empty ok index; `reported` only from a row with a finite actual EPS), cached per process per ET day (`EARNINGS_XCHECK_CACHE_TTL_SEC` after a good read, `EARNINGS_XCHECK_FAIL_RETRY_SEC` after a failure) behind a lock; FMP's free plan covers a fixed sample of about 70 large names, so a missing row is evidence of nothing. `bundle_loader.load_bundle` resolves once per bundle (a fund or a saved copy needs no calendar read; `_KNOWN_FUNDS` = the sector-ETF and factor-ETF rosters, for a fund whose quoteType is missing; a resolver exception stamps `failed` / `read_failed`) and returns `earnings` = the resolved NEXT date (None for every non-`date` state, never past), `earnings_yahoo` = Yahoo's raw value, `earnings_status` = the provider's raw stamp (log only) and `earnings_resolved` = the full verdict. The yfinance provider bundle carries `earnings_dates` (every date of Yahoo's range, not only the first; read by the loader, not returned by it); `next_earnings` returns only a date on or after today; `fmp_provider.earnings_calendar` rows gain `eps_actual`; `orchestrator.get_earnings_calendar_rows_or_none` is the None-on-failure calendar read. `buy_check_state.earnings_state` reads the resolution (adds `reported` / `reported_unconfirmed`); the 09:45 scan log splits reported / no_date (names) / failed (by reason) and prints `earnings_xcheck.log_line`. `tests/conftest.py` makes any real FMP calendar call in a test raise. **C3b (the hold):** `buy_check_state.CHECK_EARNINGS_UNKNOWN` = `"earnings_unknown"`, `earnings_unknown_hold(bundle, earnings_days)` (holds `failed` by reason, or a `date` the calendar can't place / that has passed since the data loaded; None for a bundle with no `earnings_resolved` stamp) and `earnings_pass_note`. `entry_eligibility.check_earnings` = the imminent G-10 hold first (ledger row kept), then the `earnings_unknown` abstention, then a `passed` note; Grow Today's new bucket `earnings_unknown_picks` sits after the G-06 block and `fit_unpriced_picks`, before sizing; adds land in `entry_held_adds`, and `_add_block_gate` tests G-06 first when every entry hold is an abstention, so a high-beta add keeps its G-06 ledger row; `entry_posture`'s redeploy headline makes no entry call for a name with earnings imminent or unconfirmed (Q9). Sell side (Q6): the Brief key `earnings_unconfirmed` (`daily_briefing._earnings_unconfirmed_items`: held, `state` failed, not in `risk_off_pool.full_exit_names`, `trim_sizing.earnings_week_decision` would trim ≥ 1 share, `earnings_date.held_unconfirmed_line` not None) = one Review caption per name, no trade, no Act card. Cron: `checks_held` / the dropped line carry `earnings_unknown`; log only (Q8). `_SYNTH_SCHEMA_VER` 45. **C3c (display, no schema bump):** `earnings_date` display helpers (`held_view`, `table_label`, `bundle_note`, `card_note`, `listed_line`, `uncarded_items`, `disagree_note`, `resolve_raw_bundles`); 🔔 Catalyst Watch, 📈 Analysis, 📡 Signals' checklist, the 🏠 Brief cards (`_brief_card_earnings_lines`), 🧾 Summary (`util.catalyst_watch_mini_state(..., n_unconfirmed)`), the 🌙 Debrief's Tomorrow's Setup (`evening_debrief` lists "T · date unconfirmed") and the Market Scanner's Signal Evidence (`resolve_raw_bundles` over one cached FMP index; `signal_reconciliation` badge "🔍 Verify — earnings date unconfirmed") read the resolved date, never Yahoo's raw one. Readers of `bundle["earnings"]` (G-10, G-33 `trim_sizing`, `earnings_advisor`, `revision_flag`, `rec_events_capture`, …) see the resolved date with no edit of their own.

**FmpXcheckRailway (2026-11-30; `docs/plans/2026-11-30-fix-specs.md` §1):** the cross-check failed on its first live runs because FMP's free plan refused the 30-day past window (HTTP 402), and one failed call failed the whole index. Now: the past call asks for `EARNINGS_REPORTED_CLEAR_DAYS` (14, owner; was 30) days. `earnings_xcheck.calendar_index` has three states: `ok`; `partial` (the past call failed, the future one answered: upcoming dates are used, no `reported` read is made, so a Yahoo date that passed within `EARNINGS_PAST_DATE_HOLD_DAYS` still reads `failed` / `past_unchecked`; kept `EARNINGS_XCHECK_FAIL_RETRY_SEC`); and `failed` (the future call failed). `earnings_date.xcheck_for` returns `state` `partial` with `reported` always None, and `resolve` uses FMP upcoming dates on `ok` or `partial` but a report only on `ok`, so a partial index can only hold more than an ok one. Each call is retried once after `EARNINGS_XCHECK_RETRY_PAUSE_SEC` only on a transient error (HTTP 429 / 5xx, timeout, connection); never on a 402, an auth error or a missing key. `orchestrator.get_earnings_calendar_rows_or_raise` passes the provider's own error through (`_or_none` now wraps it), and the index `error` names the window and the cause (`past window: ProviderUnavailable: HTTP 402`; "attempt 1: …; attempt 2: …" after a retry), never the key or a URL query. The cron log line says `partial` and which half failed; `earnings_xcheck.health_line` feeds an amber line in the sidebar's Data Health when the index is failed or partial (display only; the lanes stay green, owner Q8).

**Trend hold + CorrNoneProceeds (2026-11-30; Batch A1, `docs/plans/entry-holds-batch-a.md`, F-325, G-37 / G-37g, G-34 corr_unread leg).** `market_trend_fetch.fetch` is the one S&P 500 / sector download (app `_trend_result_ok` wraps it under `st.cache_data`; the cron calls `fetch_or_none` once per run). `trend_hold.state_from(trend_result, now_et)` reads rule A for the last completed session strictly before today (`market_trend.as_of_session`) and returns `hold` / `clear` / `unknown`; `entry_eligibility.check_trend` (last of `DEFAULT_CHECKS`; `trend_state` None = not wired = no hold) carries it to the 📋 Watchlist, 📈 Analysis and the cron Watchlist lane; `trend_hold.apply_to_grow` is a final pass over Grow Today after `_grow_today` (held calls move to `trend_held_picks` / `trend_held_adds` / `trend_held_other`, G-37g rows when the trend is the sole hold); `redeploy_buy_check.decide(trend_state=…)` adds the trend leg. No new session_state cache: every surface reads `trend_hold.state_from(_cached_market_trend(as_of_iso), _now_et())`. An unreadable trend is the abstention `trend_unread` (holds; red cron lane via `trend_hold.failure_line`). `corr_add_unread.decide` holds a Home add when a G-25 / G-26 map is None and the caller passed `corr_gate_wired=True` (`_add_block_gate` → `CORR_UNREAD` after `CORR_UNMEASURED`, before `BETA_UNKNOWN`); the cron passes nothing. `_SYNTH_SCHEMA_VER` and the Home memo signature include the trend read. `enter_now_readout.ledger_held_calls` unions G-37 / G-37g rows into the go-live readout.

### `stock_analyzer/held_news_check.py` (F-308, every holding's news checked)

Pure (no clock reads, `is_trading_day` imported lazily). `news_window_start(today)` returns 00:00 ET of the `NEWS_BRIEF_LOOKBACK_TRADING_DAYS`-th previous NYSE trading day; `item_ts` / `in_window` treat undated items (`ts` ≤ 0) as never in the window. `critical_news_by_ticker` (≥ `NEWS_CRITICAL_MIN_HEADLINES` in-window tier ≤ `NEWS_CRITICAL_MAX_TIER` headlines ≤ `NEWS_SENTIMENT_CRITICAL`) and `warning_news_by_ticker` (any in-window headline ≤ `NEWS_SENTIMENT_WARN`, owner D-C) are the decisions behind Act Today's critical-news card and Review's news WATCH; `build_daily_briefing` computes the window once and passes it to both, and also runs both detectors BEFORE card de-duplication to build `brief["news_flags"]` (`news_flags_from_detectors`), which Home publishes date-stamped as `_brief_news_flags_cache` (`published_news_flags` / `usable_news_flags`) for the Rebalancer. `rescore_selection` picks which headlines the optional Home LLM noise filter re-scores (runs whenever the web service has an Anthropic key; corrected 2026-10-19 — the key has been in Railway since the LLM sentiment rescore shipped 2026-07-14, not absent "by design" as this line said). Plan: `docs/plans/held-news-coverage.md`.

### `stock_analyzer/valuation_target.py` (F-311, which analyst target the Valuation pillar scores)

Pure (no I/O). `choose_pt_target(provider_target, provider_n, provider_source_key, provider_as_of, provider_cached, saved_targets, price, *, min_analysts, max_ratio)` returns a plain dict `{target, source: "provider"|"saved"|None, provider_name, n, as_of, as_of_end, cached, provider_reject, saved_reject, …}`. Order: no usable price → nothing scores; the provider's consensus target if it is a finite number > 0, backed by ≥ `VALUATION_PT_MIN_ANALYSTS` analysts and ≤ `VALUATION_PT_MAX_TARGET_RATIO` × price; else the owner's saved research (newest target per firm, ≥ the same number of distinct firms, same bound); else `source=None` and the PT Upside leg is left out of the pillar. `saved_targets=None` (the coverage read failed) and `[]` (no saved rows) give different labels. `pt_label` is the long label (may contain `$`, escape before rendering); `pt_short_tag` never contains `$` or `**`, so it can sit inside raw HTML. `bundle_loader` calls it exactly once per bundle and publishes the result as `val_pt_choice`; `valuation.py` no longer falls back to the raw provider target. Before 2026-10-21 the order was the reverse (saved research first); `COMPOSITE_WEIGHTS_VERSION` was not bumped (owner D-5).

### `stock_analyzer/news_relevance.py` (F-309, a headline counts only when it names the company)

Pure, deterministic (no LLM by owner principle). `name_terms(ticker, names)` turns the company names (Yahoo info short/long/display name + the Search response's own quote entry, via `news_feed.search_quote_names`) plus a curated `_ALIASES` map (company/brand names only — no CEO or product names, owner R4) into match terms: legal and trailing industry words stripped, common first tokens stoplisted, short terms and common-word aliases (Target, Block, …) matched case-sensitively. `is_relevant(title, ticker, terms)` also accepts ticker forms (`$T`, `(T)`, `NASDAQ: T`, "T Stock"; a bare uppercase ticker only when ≥ 3 chars, not an acronym, and the title isn't all-caps). `split_relevant` returns `{kept, unrelated, checked}`; with no usable name it keeps everything (`checked=False`, owner R6). Applied ONCE in `bundle_loader.load_bundle` before the `NEWS_KEEP_PER_TICKER` cap, so `news_raw` / `headlines` / `s_score` and every news consumer read relevant headlines only; display-only `news_unrelated` (≤ 10), `news_unrelated_n` (None = not checked or a cached bundle) and `news_relevance_checked` ride along. `news_status` keeps its feed-health meaning (all-unrelated still reads `ok`). `filter_scored` applies the same rule to the LLM day-cache's headline rows on a cache hit. Known limit: a holding whose headlines use a brand the alias map doesn't know loses that news from decisions until an alias is added — the disclosure says "didn't name TICKER in the title". Plan: `docs/plans/headline-relevance.md`.

### Grow Today add lane — `decision_bucket.add_blocking_cards` + the shared ENTRY check (shared-entry chunk 7, F-307 update)

`daily_briefing._add_block_gate` decides each held name's add-to-winner, first match wins: CARD (`add_blocking_cards(act, review, sold_today)` — any Act Today card, any Review card except a news WATCH, or sold today; its label's prefix comes from `classify_bucket`, so it names the Home section the card shows in, and a reduce card beats an earlier critical-news card) → the existing G-20…G-25 gates → ENTRY (`entry_eligibility.entry_check` with exactly `(check_stale, check_news, check_earnings)`, memoised per ticker so the bull loop and `adds_paused` agree; a crash fails closed). Buckets `card_blocked_adds` (no ledger row) and `entry_held_adds` (gate G-30 when news binds); add cards carry `review_news_note`, `entry_passed`, `entry_unchecked`. New picks, leads and the ETF held-group check keep `all_flagged_tickers` (news WATCH still blocks there). `NEWS_SENTIMENT_NEGATIVE` (the news bar) now governs adds too. Plan: `docs/plans/shared-entry-check.md`.

### `stock_analyzer/act_today_pointer.py` (Home redesign P2)

**RETIRED 2026-11-19 (home dock C1c, F-218c): the pointer and this module were removed (owner: with the Portfolio Command Center first, Today's Brief right under it already carries the Act Today count in its Today's Actions card and Act Today section); kept below as history.**

The one-line Act Today pointer at the very top of 🏠 Home. `act_pointer(view)` takes the dict `act_today_view()` returned THIS render — it never calls `act_today_view()` itself and never imports `decision_bucket.split_defensive` (only `bucket_act_by_type`), so it cannot reintroduce the count drift `act_today_view.py` exists to close; `app.py` has exactly one call site. Returns `{"state", "n", "chips", "n_resolved"}`, resolved in order: an unrecognized `view` → `"offline"` (fail loud, never calm); a non-empty `active` list → ALWAYS `"act"`, whatever `view["state"]` claims; `state == "offline"` → offline; otherwise clear (`n=0`). Never raises. `_GATE_FILES` member.

### `stock_analyzer/home_notices.py` (Home redesign P1)

The one-line summary at the top of the 🏠 Home dock's ⚠️ Notices tab (until 2026-11-19 it sat above Home's collapsed "⚠️ Alerts" expander; F-218b / F-218d). Each Alerts fill site records a `(source, tier)` entry from INSIDE the branch that actually drew something; `summarize_notices(entries)` rolls those up into `{"tier", "named", "n_notes"}` — `named` lists error- then warning-tier sources in `SOURCE_ORDER` (never call order), `n_notes` counts the remaining distinct info/caption sources — and `notices_headline` renders plain markdown (no `$`, no raw HTML). **This module never reads a cache**, so a lossy 3-state producer (e.g. `_structural_alert_cache`'s `None`/`[]`/populated) is never asked a question it would answer wrongly. `None` means "nothing fired" — callers must never render all-clear wording for it. Not a `_GATE_FILES` member.

**Since 2026-12-18 (F-348):** source `cluster` (label "Correlated group") sits right after `leverage` in `SOURCE_ORDER`; it always draws a caption, so it is recorded at caption tier on every Home render (19 sources).

### `stock_analyzer/util.py` — diversification disclosure helpers (F-293)

`correlation_unchecked_note` and `diversification_label_text` are the two shared pure functions the three "Well Diversified" screens (🔗 Risk Analysis caption, 🏠 Home's Diversification KPI, 🧾 Summary's 🧬 card) render through, so they cannot disagree about the same matrix. They disclose two independent gaps, together when both are true: a held ticker missing from the matrix (`_corr_unchecked_cache`) and a sample below `CORR_MIN_OBS_TRUSTED` (`_corr_coverage_cache`). The second exists because an entirely-NaN matrix leaves `corr_unchecked == []`. Screens disclose; the persisting sites withhold instead via `portfolio.correlation_claim_verified` (F-291/F-292).

## 7. Navigation and State Management

The app uses a single-page architecture with session-state-based routing. There is no URL routing.

```python
# Current page
st.session_state["nav_page"]  # e.g. "🏠 My Portfolio"

# Two-run navigation (prevents widget-ownership conflicts):
st.session_state["_pending_page"]   # set by buttons; consumed at top of next run
st.session_state["_nav_origin"]     # saved when navigating TO Stock Analysis
                                    # enables Back button
```

**Navigation pattern for Analyze buttons:**
1. Button sets `_pending_page = "📈 Stock Analysis"` and `_analysis_ticker = ticker`
2. Top of next run: consumes `_pending_page`, saves current page to `_nav_origin`, sets `nav_page`
3. Stock Analysis reads `_nav_origin` and renders Back button
4. Back button sets `_pending_page = _nav_origin`, clears `_nav_origin`

**Cross-page data sharing via session state:**

| Key | Set by | Read by |
|-----|--------|---------|
| `_port_df_enriched` | My Portfolio, **plus Trade Journal and trade-write operations (via `_refresh_portfolio_cache_after_trade`)** | Stock Analysis, Today's Brief |
| `_live_prices` | Price strip fragment | Portfolio P&L table |
| `_last_port_df` | My Portfolio, **plus Trade Journal and trade-write operations (via `_refresh_portfolio_cache_after_trade`)** | Trade Journal decision context |
| `_signals_computed_at` | My Portfolio (after port_df build) | Portfolio table caption, Trade Journal signal pre-fill help |
| `_portfolio_value` | My Portfolio, **plus Trade Journal and trade-write operations (via `_refresh_portfolio_cache_after_trade`)** | Sidebar display |
| `scanner_results` | Market Scanner, **or hydrated once/session from the `scanner_cache` Supabase table** (written by the cron `scan` mode ~9:45 ET, or a manual full-universe Home scan; re-read while the session's scan isn't fresh, beta-gate C3) | Today's Brief buy candidates + Grow Today new picks — now populated on a cold load without a manual scan (`_scanner_results_meta` carries the freshness stamp; hydrate bumps `_scanner_ver`) |
| `_sidebar_news` | 🏠 Home only (held news; `[]` = no holdings; absent = not loaded this session, read with `get_or_offline`; M2 C2) | Sidebar news slot on every page, 🥧 Portfolio Overview News Intelligence, Ask context, premarket stance inputs |
| `_analysis_news` | 📈 Analysis (the analysed ticker(s)' news; M2 C2, so it no longer overwrites `_sidebar_news`) | None today (write-only; Analysis's sidebar slot renders its local list) |
| `_qr_ticker` / `_qr_resolved` | 🏠 Home's 🔍 Research a Stock box (the ticker, and the company-name match it resolved to; replaced `_qr_result` 2026-12-20, F-354: the box recomputes its decision on each Home render) | The same box |
| `_tj_last_submit_sig` / `_tj_last_submit_ts` | Trade Journal (on submit) | Trade Journal double-submit dedupe (next submit) |

**Decision-coordination caches (see §4.0.2 for the gates that consume each):**

| Key | Set by | Read by |
|-----|--------|---------|
| `_port_risk_cache` | My Portfolio | Stock Analysis Trade Plan, Watchlist |
| `_risk_high_alerts_cache` | My Portfolio | Watchlist |
| `_grow_today_sectors_cache` | After `build_daily_briefing` | None since C4c-0 (2026-12-27) |
| `_grow_composites` | My Portfolio (top-5 scanner pre-fetch + mover bundles) | Daily Briefing `_grow_today` |
| `_grow_composites_coverage` | My Portfolio (post-fetch) | Grow Today banner |
| `_movers_candidates` | My Portfolio (`_cached_scan_movers` + composite gate) | Daily Briefing `_grow_today` (movers= arg) |
| `_daily_brief_offline` | My Portfolio (on briefing exception) | Watchlist offline banner |
| `_tj_prefill` | Watchlist "Log Planned Trade" | Trade Journal form prefill |
| `_home_synth_cache` | My Portfolio (after full synthesis) | My Portfolio (on next rerun) — memoization cache for the synthesis bundle. As of 2026-07-15, the HIT path also runs a composite-freshness check (F-181) that re-fetches stale bundles and re-runs build_daily_briefing() without invalidating the signature. |
| `_scanner_ver` | Market Scanner (on Refresh Signals) + My Portfolio (after Market Scanner page scan) | Synthesis signature — bumped when scanner_results is replaced |
| `_brief_refresh_nonce` | My Portfolio (Refresh Macro, Lock, Unlock buttons) | Synthesis signature — bumped by user refresh/lock/unlock clicks |

---

## 8. Caching Strategy

```python
@st.cache_data(ttl=300)    # 5 minutes
def _get_premarket_brief(held_tickers, watchlist):
    # Fetches US futures (ES=F, NQ=F, YM=F, RTY=F) via fast_info
    # Fetches global index overnight moves (5-day history → 1-day return)
    # Fetches pre-market movers for held + watchlist tickers
    # Only called when is_premarket() is True (4:00–9:29 AM ET weekdays)

@st.cache_data(ttl=1800)   # 30 minutes
def load_all(ticker, period):
    # Fetches history, info, news, earnings, revisions
    # Computes all scores, targets, risk metrics
    # Returns complete analysis dict
    # Uses live risk-free rate from _get_rfr() for Sharpe/Sortino

@st.cache_data(ttl=1800)   # 30 minutes
def _cached_scan_movers(exclude_key, min_gain):
    # scanner.scan_movers() over the ~200-name discovery_universe
    # Ranks today's 1-day gainers >= min_gain; excludes curated/held/watchlist
    # Result shortlist is then composite-gated at the call site

@st.cache_data(ttl=3600)   # 60 minutes
def _fetch_sector_returns():
    # Downloads all sector ETFs (batch)
    # Computes 1W/1M/3M/6M returns

@st.cache_data(ttl=86400)  # 24 hours
def _get_rfr():
    # Fetches 13-week T-bill rate (^IRX) as annual decimal
    # Fallback: 0.045 (4.5%) if Yahoo Finance unavailable
    # Used for Sharpe and Sortino calculations across all risk functions

@st.cache_data(ttl=300)    # 5 minutes
def _cached_price_xcheck(tickers_key):
    # Held-position price cross-check (Finnhub vs yfinance).
    # 5-min TTL: a periodic integrity guardrail, not a live feed — must not
    # re-run every rerun or burn the keyed quota.

# Not cached (always fresh):
fetch_market_indices()      # Called on Daily Briefing load
fetch_live_prices()         # Called by 60s auto-refresh fragment (Finnhub real-time primary)
```

---

## 9. Deployment

**Railway Hobby is the primary deploy** (`drishta.up.railway.app`) as of the 2026-08-15
cutover, after a 3-week parallel pilot that ran clean from 2026-07-24 — full phase log
and rationale in [docs/plans/railway-migration.md](plans/railway-migration.md). The same
Railway project also hosts all 7 cron lanes (§12.6).

Streamlit Community Cloud is **retained as a dormant cold fallback**: it still auto-deploys
from the same `main` branch against the same Supabase DB, but it is not the surface changes
are verified against, and its free-tier throttling notices are expected. The two don't
conflict; either can be reloaded independently. It is kept rather than deleted because
deletion is effectively irreversible (full re-setup + re-entering every secret) and it
costs nothing to leave in place.

| Attribute | Railway Hobby (primary) | Streamlit Community Cloud (fallback) |
|-----------|--------------------------|--------------------------------------|
| Repository / Branch | GitHub, `main` | GitHub, `main` |
| Entry point | `app.py` via `railway_start.sh` (see 9.1b) | `app.py` |
| Python version | 3.12 (`runtime.txt`, nixpacks) | 3.12 (`runtime.txt`) |
| Dependencies | `requirements.txt` | `requirements.txt` |
| Config file | `railway.toml` (nixpacks build, healthcheck `/_stcore/health`, `replicas = 1`) | — |
| Secrets management | Variables tab (flat env vars only — no file-based secrets UI found) | Secrets dashboard, native `.streamlit/secrets.toml` format |
| Sleep behaviour | "Serverless" toggle enabled (Settings → Deploy) — sleeps after 10 min idle, wakes on next request from a cached build image | Sleeps after inactivity (~15–30s cold-start wake) |

### 9.1 Required Secrets

**Railway (primary)** — set as flat Service Variables. `railway_start.sh` materializes
these into `.streamlit/secrets.toml` at container boot (see 9.1b):

| Variable | Required | Purpose |
|---|---|---|
| `SUPABASE_URL` | yes | Supabase project URL |
| `SUPABASE_KEY` | yes | **service-role / secret** key — not the publishable/anon key |
| `ANTHROPIC_API_KEY` | yes | AI Snapshot, AI Insights, broker-import ticker fallback |
| `APP_PASSWORD` | yes | owner login for the password gate |
| `APP_READONLY_PASSWORD` | no | read-only viewer account |
| `FRED_API_KEY` | no | macro calendar released values |
| `FINNHUB_API_KEY` | no | primary live-price provider |
| `FMP_API_KEY` | no | earnings calendar + profile refill (no longer a live-price provider since 2026-10-27) |

The 6 Cron Job services inherit these via Railway **Shared Variables** and add their own
`ALERT_RUN_MODE` plus the email trio (`RESEND_API_KEY`, `ALERT_EMAIL_TO`, `ALERT_EMAIL_FROM`),
which the web service does not need.

Optional alternate LLM providers (`OPENAI_API_KEY`, `GOOGLE_API_KEY`) are read env-first by
the AI provider selector in `app.py`, so they work as plain Railway variables without a
`railway_start.sh` line.

All secrets are accessed via `st.secrets["KEY_NAME"]` (or `st.secrets["section"]["key"]`) in the
application code. They are never committed to the repository.

**Streamlit Cloud (fallback)** — the same values in its Secrets dashboard, in native TOML
form. Only needs refreshing if the fallback is ever actually activated.

#### 9.1b Why Railway needs `railway_start.sh`

~50 call sites across `app.py` and `stock_analyzer/` call `st.secrets.get(...)` directly (not the
safer `providers/_util.get_secret()` dual-source helper). Railway's Variables tab only injects
flat env vars — there is no `.streamlit/secrets.toml` file on disk. When that file doesn't exist
**at all**, Streamlit's lazy secrets loader raises `StreamlitSecretNotFoundError` on the *first*
access anywhere in the app (not a graceful per-key miss), which crashed Home on first deploy.
`railway_start.sh` writes a real `.streamlit/secrets.toml` from the env vars before launching
Streamlit, so every `st.secrets` call site works unmodified — Railway's Variables tab stays the
single source of truth, and the script re-runs (re-materializing the file) on every container
start, including wake-from-sleep. `app.py::_check_password()` additionally has a direct
`APP_PASSWORD`/`APP_READONLY_PASSWORD` env-var fallback (belt-and-suspenders, since the
materialized file already covers it) plus a brute-force lockout (since 2026-12-18, N1 C3 / LoginThrottle: counted per client IP in
server memory by `stock_analyzer/login_throttle.py`, not per browser session, so a new session no
longer restarts the count; `LOGIN_DELAY_SEC` delay from the `LOGIN_DELAY_AFTER_FAILS`-th failure, a
`LOGIN_LOCK_SEC` lock at `LOGIN_LOCK_AFTER_FAILS`, plus an overall lock of `LOGIN_GLOBAL_LOCK_SEC` after
`LOGIN_GLOBAL_LOCK_AFTER_FAILS` failures from any clients within `LOGIN_GLOBAL_WINDOW_SEC`; the
remembered-login cookie is checked first, so a device already signed in is never throttled; counts
reset on a redeploy or restart) — Railway has no
Streamlit-native "Private app" OAuth layer, so the password gate needed its own rate limiting.
Auth state otherwise lives only in `st.session_state`, which any Railway redeploy/worker restart
wipes — a signed 30-day "remember me" cookie (`drishta_auth`, via `extra_streamlit_components`)
survives that, restoring `auth_ok`/`auth_role` on a fresh page load without re-entering the
password. The cookie payload is `role:expiry:hmac`, signed with a key derived from `APP_PASSWORD`
itself, so rotating that env var silently invalidates every outstanding cookie — there is no
separate cookie secret and no logout/revoke UI.

### 9.2 Deployment Process

1. Push changes to `main` branch on GitHub
2. Railway detects the push and auto-redeploys; Streamlit Cloud independently redeploys the dormant fallback off the same push
3. Typical redeploy time: 1–3 minutes (both platforms)
4. Verify against `drishta.up.railway.app` with a hard refresh (Ctrl+F5) — not the Streamlit URL
5. GitHub Actions runs `tests.yml` (pytest over `stock_analyzer/` pure logic, 4368 tests as of 2026-08-27), `antipatterns-check.yml` (`no-new-antipatterns`) and `docs-check.yml` (`constants-documented`) on push, but **neither gates the deploy** — Railway and Streamlit Cloud don't consult GitHub Actions, so a red ❌ shows up on the commit, not a blocked deploy. Manual testing (post-deploy smoke check + feature click-through) remains the quality gate for anything outside `stock_analyzer/`'s pure logic — see `docs/testing-strategy.md` for the full split.

   **A repository ruleset requiring these three as push-blocking checks was tried and reverted the same day (2026-08-27).** Motivation: the local pre-commit hook's pytest gate fails OPEN (warns, does not block) when it cannot resolve `.venv` (`.claude/hooks/pre_tool_checks.py::_find_python`), which is how a red suite reached `main` silently for 4 days in the `77205a5` incident. GitHub's `required_status_checks` ruleset rule is built for a pull-request flow — it requires a commit SHA to already carry successful check-runs before that SHA can update a protected ref. Every workflow here triggers `on: push`, so a check can only run AFTER a commit lands on `main`; a brand-new direct-push commit can never satisfy "already checked" before it exists. Confirmed empirically: enabling it rejected every direct push with "3 of 3 required status checks are expected," including a completely green commit. **Do not re-enable this as Active enforcement without first switching to a branch+PR workflow** (the `pull_request:` trigger already exists on all three workflows and would let checks run before a merge, which is the model this mechanism actually supports) — re-trying it against direct pushes will reproduce the same lockout. If revisited, "Evaluate" enforcement (log without blocking) is the safe middle ground for a direct-push repo.

---

## 10. Known Behaviours and Design Decisions

| Area | Behaviour | Rationale |
|------|-----------|-----------|
| Recommendations History — buy_candidate price snapshot (F-160) | **[Retired 2026-10-15, F-305 — `_buy_candidates` no longer exists; kept as history.]** `_buy_candidates()` (`daily_briefing.py`) now captures `"price"` from its source row (`scanner_results` or `port_df`) on both append points; `app.py`'s buy_candidate write passes it through to `_price_for()`, matching the existing `new_pick` pattern. Before commit `51b2441` (2026-07-26), `buy_candidate` rows never carried this field, so `price_at_surface` fell through to the held-position-only fallback and came back `None` for any not-yet-held candidate ticker — structurally, not just slowly, since the fallback can never resolve a name that was never held. | Found during a manual re-run of the 2026-06-18 engine-quality review: the by-verdict and by-composite-band rollups showed blank missed-alpha for Conflicted/Hold-zone/Sell-zone (421+ historical rows) — the app couldn't verify its own "skipping conflicted names saves money" claim. **Not retroactive** — pre-fix rows stay blank permanently (no historical price-at-date to backfill without a separate OHLC job). Pure analytics fix; no live gate reads `price_at_surface`. Opus-reviewed SHIP, 0 blocking. |
| Held-position deterioration exit (WATCH/TRIM/EXIT) | `exit_advisor.assess_holding` issues a 3-tier exit signal per holding: **WATCH** (Review/awareness lane) when down ≥ `DETERIORATION_WATCH_DD_PCT` (6%) from its peak-since-entry AND below SMA50 (the peak uses only closes dated on or after the buy date, or the latest material add's, via `exit_advisor.peak_since_date` / `_peak_close`; the bar-count window `_peak_window_bars` is now only the fallback for an unknown entry date; finding #29, 2026-10-31: its +2-bar cushion reached before the buy and fabricated MRVL's 22% EXIT the day after purchase); **TRIM** (Act Today) when down past `max(DETERIORATION_TRIM_DD_PCT, ATR_MULT_TRIM·ATR%)` capped at `DETERIORATION_TRIM_DD_CEILING`, below SMA50 for 2 of 3 sessions, AND lagging SPY over `REL_STRENGTH_LOOKBACK_DAYS`; **EXIT** (Act Today, reduce aggressively) when TRIM holds AND (underwater vs cost OR unrealized $ loss ≥ `DETERIORATION_EXIT_DOLLAR_LOSS` OR a deep drawdown). A DEEP drawdown fires EXIT **without** the 2-of-3 confirmation (depth IS confirmation) and is **never silenced by settling grace**; routine WATCH/TRIM ARE silenced inside `POSITION_SETTLING_DAYS`. `daily_briefing.deterioration_signals` produces these; TRIM/EXIT enter `_act_today` (deduped — a `stop_breach`/`sell_signal` on the same ticker wins), WATCH enters `_review_list`. Act-Today order: stop > Sell > EXIT > TRIM > other, then dollar risk (`_KIND_RANK`). | A trade-log review (2026-06-22) found ~$1,465 of realized loss in held positions the app never flagged — the composite sat inside Hold (44–64) while the name bled and the user exited manually on trend. This fills the gap between "Hold" and a score-collapse "Sell (<30)". RS-vs-SPY scopes Phase 1 to *idiosyncratic* weakness; market-wide risk-off (the Nasdaq-pulldown bucket) is deferred to Phase 2. Thresholds are investment-policy (constants.py). **Phase 1.1 (commit 88f0355): material-add peak re-anchor** — `exit_advisor.material_add_window_days` clips the peak window to "since a ≥25% add" (`MATERIAL_ADD_RESET_THRESHOLD`) so averaging down can't false-EXIT off a stale pre-add high; cost basis stays blended (re-anchoring it would only loosen the exit). Card hysteresis remains declared-but-deferred. (Commit 753c851; plan docs/plans/exit-discipline.md.) |
| Risk-off protective de-risk (exit-discipline Phase 2) | `exit_advisor.assess_risk_off_derisk` issues a `risk_off_derisk` Act-Today TRIM card on the top beta contributors, but ONLY under two AND-gates: (1) the book is fragile — `_fragility` severity ∈ {caution, fragile}; AND (2) the market is in a risk-off **regime** via `risk_off_regime` — EITHER leg trips it: SPY's latest close below its `RISK_OFF_TREND_MA` (200)-day SMA (Faber) OR VIX ≥ `RISK_OFF_VIX_LEVEL` (25). A regime, NOT a single down day (won't sell the dip); each leg degrades to "not tripped" on missing/short data. Selection = risk budgeting: rank holdings by β×weight, keep β ≥ `RISK_OFF_NAME_MIN_BETA` (1.2), take the top `RISK_OFF_TRIM_TOP_N` (3), and **exclude any ticker already carrying a higher-priority reduce** (single-surface — never double-reduce; since brief-consolidation C2, 2026-11-27, `35a9f254`, that set is `risk_off_pool.full_exit_names` = stop breaches and deterioration EXITs only, shared by 🏠 Home, the 08:00 email and `forward_sim`, and `risk_off_pool.settle_brief` adds an `act_sell_cover.beside_note` to a kept card beside a smaller same-name sell and marks a same-name non-news Watch `covered_by`). Action = a ~`RISK_OFF_TRIM_PCT` (25%) trim, the trim only since batch 1d (2026-12-20, F-355; the stop-tighten alternative is removed). A name where 25% floors to 0 whole shares gets no card and no backfill: `exit_advisor.split_subshare` runs right after `assess_risk_off_derisk` in the Brief, the protective email and `forward_sim`, and `risk_off_subshare_text` gives the Brief key `risk_off_subshare` (a Home Act Today caption) and the premarket email's footer line. Computed in `build_daily_briefing` AFTER act+review are built (so the exclusion set is complete) and appended to `act` as the lowest-priority reduce; `risk_off_derisk` is in `decision_bucket._ACT_KINDS` (stays in the Act lane) and `_REDUCE_ACT_KINDS` (folds a contradictory same-ticker hold/news card via `_reconcile_act`). VIX via `data.fetch_vix` + `app._cached_vix` (None → trend leg only); 200-DMA needs `_cached_spy("1y")`. Renders via the existing generic Act card. **Same-session netting (RiskOffRepeatsAfterLog C1, 2026-12-22, F-362, `5ed4da68`):** the card carries `position_shares`; right after `assess_risk_off_derisk` and before `split_subshare`, `risk_off_session.settle` nets each card against the name's SELLs in `risk_off_session.sale_window(today)` (today on a trading day, else the last session; ET dates via `sold_today.shares_sold_between`, three-state): target = floor((held + sold) × `RISK_OFF_TRIM_PCT`); covered → no card, a `done` entry (Brief `risk_off_done` text, `risk_off_hold_items`, `risk_off_done_tickers`; engine payload `risk_off_done`, cron premarket footer); part-covered → `trim_shares` = the remainder; a sale under one share → unchanged; an unknown count → done; an unread or unparseable journal → every card kept with `unread_rider`. No backfill. Done names join Grow Today's `_sold_today` set, and Home merges the hold entries (kind `risk_off_done`, `HOLD_ACTION`) into `_reduce_calls` via `merge_reduce_calls`; `split_calls` / `split_names` / `is_hold_item` let each reader word them apart from a sell call. Home's memo signature carries `risk_off_session.memo_term` (`_SYNTH_SCHEMA_VER` 73). `forward_sim` is unchanged. **Later sessions (RiskOffCompoundsAcrossSessions C2, 2026-12-22, F-362b):** `risk_off_pace.pace` runs between `assess_risk_off_derisk` and `settle` (assess → pace → settle → split_subshare → settle_brief) and owns every SELL before `sale_window(today)[0]` (C1 owns the window, so each sale lands in exactly one). `replay` walks a name's sessions from `window_start` (2 × `RISK_OFF_RETRIM_MAX_SESSIONS` back) with per-session net flows (`trade_flows`; SELL less BUY, an unreadable count is unknown) and returns NONE / OPEN(E, target, net) / COVERED(E, C): E = the first session of a sale with an `exit_signals` RISK_OFF row dated E or the session before; target = floor(holding at E's open × `RISK_OFF_TRIM_PCT`); a net-buy session voids. OPEN → a carried card (`risk_off_session.CARRY_KEY`: anchor, target, sold_before; C1's `settle` nets today's sale against the rest and words it with `carry_clause` / the carried done line). COVERED → no card and a held entry until SPY's latest close ≤ close(E) × (100 − `RISK_OFF_RETRIM_SPY_DROP_PCT`) / 100 (deepened: the card returns with the deepened sentence) or more than `RISK_OFF_RETRIM_MAX_SESSIONS` sessions after C. No 200-day reclaim leg. Unread journal / `exit_signals` / SPY → the card stays with a rider (A / B / B′ / C / D under `RIDER_KEY`; `keep_riders` re-attaches them after `settle`). Held entries join `risk_off_hold_items` (kind `risk_off_done`, so `_reduce_calls` keeps adds paused), the Brief's `risk_off_held_tickers`, Grow Today's drop-off line and `decision_bucket.RISK_OFF_HOLD_LABEL`; `settle_lines` / `names_with_other_sale` keep one voice when the name has another sale card. Home reads `exit_signals` through `_exit_signals_cache` (None on a failed read → `risk_off_signals_unread`) and adds `risk_off_pace.pace_memo_term` to its memo signature (`_SYNTH_SCHEMA_VER` 74); the engine's `_build_context` loads `exit_signals` (`signals_lookback_days`), and cron logs held names as "RISK-OFF NO FURTHER TRIM: ". `forward_sim` is unchanged: every `stress_test.SCENARIOS` `spy_move` is at or below −`RISK_OFF_RETRIM_SPY_DROP_PCT` (test-pinned). | Phase 1's relative-strength gate deliberately skips market-wide down days (idiosyncratic-only), so the −$396 Nasdaq-pulldown day (2026-06-09) fell through. This promotes the standing Fragility gauge from awareness into a concrete trim on the names actually driving the risk — a LIGHT, industry-grounded overlay (Faber trend + VIX regime + risk budgeting), not a market-timer (aggressive tactical de-risking underperforms after whipsaw/taxes; most risk stays managed at entry — sizing + concentration caps). Constants are investment-policy. Opus-reviewed SHIP. (Commit 1c5c56d; plan docs/plans/exit-discipline.md §Phase 2.) |
| Fixed-percent trims net the day's logged sales (FixedPctTrimRepeatsAfterLog C1, 2026-12-22, `b81b8fcd`, F-365) | `fixed_trim_session.read` builds one ctx from `sold_today.net_shares_sold_between` over `risk_off_session.sale_window` before `_act_today`; `net(ctx, ticker, held, pct)` returns FRESH / REST / DONE / DONE_UNKNOWN / UNREAD with the risk-off settle's arithmetic (target = floor((held + sold) × pct), remaining = target − sold; a sale under one share is FRESH). `_act_today` (deterioration TRIM), `_review_list` (profit-lock TRIM_AND_TIGHTEN and the fold floor) and `_breach_alternate_pass` (a forked ctx) take it as `fixed_trim=`; the risk-off settle reuses the same sold map. A fault falls back to an unread ctx (rider), then an unwired one (cards as before). Done names join `_sold_today`; hold entries (kind `fixed_trim_done`) merge into `_reduce_calls` after the risk-off ones. Same-name trims stay max, not sum (act_trim_fold, brief_trim_merge), so one sold map nets every trim. Across sessions: not yet (C2). |
| Fixed-percent trims count the net sales since the last high (FixedPctTrimRepeatsAfterLog C2, 2026-12-22, `98c5ea57`, F-367) | `fixed_trim_pace.read(trades_df, today)` builds per-ticker per-session flows over the whole journal (None when the frame or its `shares` column is missing, which reads as UNREAD); `net(ctx, ticker, held, pct, anchor, kind)` starts at the anchor (deterioration: `exit_advisor` payload `peak_session`, the first bar at the peak close; profit-lock: `portfolio` "Stop HW Session"), cuts at the latest split (a split today keeps C1's netting plus the rider) and after the latest unreadable buy, then walks the sessions with `r = max(0, r + net)`, so a buy offsets only earlier sales and k ≤ `fraction_trim_shares(held, pct)`. An unreadable earlier sale gives DONE_UNKNOWN (hold until a new high). C1 runs unchanged when the pace isn't wired, there is no anchor, the anchor is inside today's sale window, or the floored count before today's window is 0. A material add re-arms the deterioration trim through `peak_since` (no size test in C2); the profit-lock high-water restarts at any buy (`held_stop`). Held names: hold entries with action `HELD_ACTION` "TRIM — rest held", `_grow_today(trim_held=)`, `decision_bucket.TRIM_HOLD_LABEL`. Brief keys `fixed_trim_held_tickers`, `fixed_trim_tier_rows`, `fixed_trim_rest` (deterioration remainders only; the 09:45 box's "TRIM k more"). `compute_morning_picks` returns `fixed_trim` {settled, rest, text}; `protective_resend.exit_box_items(trim_settled=, trim_rest=)` drops only saved TRIM rows. `_SYNTH_SCHEMA_VER` 78; `fixed_trim_pace.memo_term` signs the held names' SELL / BUY / SPLIT rows. |
| One Sell-signal decision per name (SellSignalEitherOr, 2026-12-22, `229d80fb`, F-370) | `daily_briefing` section 2 calls `sell_signal_trim.decide` + `build_card` for each Sell name the owner rule gives to the Sell signal, with the build's clock. `read_view` places the report day with `trim_sizing.day0_report_state` and `report_window` (now_et None → `market_time.now_et()`, so the cron and the app agree). The trim legs net through `fixed_trim_pace.net(..., KIND_SELL_SIGNAL)` from `exit_advisor.peak_since_date`; the exit is never netted ("Sell all m", m = shares held now). A DONE / DONE_UNKNOWN name leaves the Sell set, so section 2.5 builds and nets its deterioration TRIM; `_existing` ignores `report_window.is_conditional_trim` cards. `_consolidate_act_today` folds a conditional-only `sell_signal` card into a same-name `deterioration_trim` (`fold_conditional`: max-not-sum k' = k − d, the stop_watch sentence carried, both cards kept on a fold error); every other group is unchanged. The conditional set for every done / hold line (`_ss_cond_names`) is read off the FINAL act cards carrying `REPORT_EXIT_KEY` / `REPORT_TRIM_KEY`, and `risk_off_session.point_at_card` (one definition) swaps "Hold the rest." for the card pointer in `fixed_trim_session.done_text` / `hold_items` and `risk_off_pace.settle_lines` (kw-only `conditional=()`, byte-identical at the default). Covers take the max of a Sell card's own trim and its folded `min_trim` (`act_sell_cover`, `card_sale_shares`). Brief keys `sell_signal_done`, `sell_signal_subshare`, `sell_signal_view_states`, `sell_signal_outcomes` (the Playbook relay's source; None = unread). Kind `sell_signal_exit` joins the exit kind sets (`decision_bucket`, `risk_off_pool`, `broker_qty_check`, `held_trim_owner`, `notify`, `protective_resend`). `earnings_advisor._is_sell_signal` = `sell_card_owner.is_sell_signal`. `_SYNTH_SCHEMA_VER` 79; `sell_signal_trim.memo_term` signs each held Sell name's bucket, earnings date, timing and resolved state. |
| Risk-off blindness made visible (F-271, 2026-09-14) | `risk_off_regime`'s documented "degrades to not-tripped on missing/short data" fail-safe used to render identically to a genuinely-measured calm market on the app's two UI consumers. New pure classifier `exit_advisor.risk_off_state(spy_trend_df, vix_level, *, trend_ma) -> "not_measured" \| "unusable" \| "measured"` (mirrors `util.factor_tilt_state`'s three-state shape — `measured` when the SPY close series has length `>= trend_ma` OR VIX is numeric, either leg alone sufficient; `not_measured` when both inputs are absent; `unusable` when at least one input is present but neither leg is usable). `market_risk_posture()` gained a `regime_state="measured"` keyword (backward-compatible default — every existing caller/test is unaffected) and its `regime_txt` no longer says "calm" unless the regime was actually measured; the returned dict carries the new `regime_state` field. Wired into exactly 2 sites: 🧾 Summary's "Risk Posture" tile (❔ icon + a single disclosure caption when not measured) and 🔗 Risk Analysis's "🧭 Market-Risk Posture" section (two distinct captions for `not_measured` vs `unusable`, and — the specific live bug this closes — the section's own `except Exception: _ro_armed, _ro_reasons = False, []` now also sets the state to `not_measured` instead of silently rendering "calm"). `risk_off_regime()` itself, and its three other callers (`daily_briefing.py`'s Home de-risk cards, `forward_sim.py`, `headless_alert_engine.py`'s premarket email), are unchanged — deliberately out of scope, since none of the three makes an affirmative "calm" claim today (they already fail silently, which is correct); extending disclosure there is a new feature, queued separately. | Live-confirmed in the app's own code, not a hypothetical: the Risk Analysis exception path was an instance of exactly the offline-sentinel-collapse class this project's own `check_antipatterns.py` gate exists to catch, just outside that gate's current AST patterns. **Redline, verified independently by both the `implementer` and the Opus `reviewer` via direct arithmetic trace:** `score`/`armed`/`risk_off` math is byte-for-byte unchanged — `regime_state` never enters that formula, so absent data still never arms a trim, suppression, or gate; this is display-only. Opus reviewer: SHIP, 0 blocking (two cosmetic non-blocking notes accepted as-is). No new constant — reuses `RISK_OFF_TREND_MA`/`RISK_OFF_VIX_LEVEL`. Full detail: `docs/requirements.md` F-271; roadmap `docs/plans/investor-maturity-roadmap.md` §5 C1. |
| Per-leg regime read and loud protective coverage (sell-check-unread C1–C6, 2026-11-27; F-271a, G-36) | Two gate modules. `regime_read.py` (pure, never raises, no clock): `read_regime(spy_trend_df, vix_level)` reads each leg as tripped / clear / unread with `exit_advisor`'s own arithmetic (trend: unread under `RISK_OFF_TREND_MA` closes; VIX: unread when None / non-numeric / NaN), `state` = risk_off (any tripped; exactly when `risk_off_regime(...)[0]`, grid-tested) / calm / partial / unread; `posture_regime_state` (measured when any leg tripped or none unread; partial; not_measured), `display_line` (Summary / Risk Analysis captions), `unread_phrase`, `log_text`, `signature` (Home `_synth_sig`). `risk_off_check.derisk_unchecked` widened with `kind` ∈ beta_unmeasured / regime_unread / both_unread. `protective_coverage.py` (pure, never raises): `price_coverage(held_tickers, held_data, port_df, expected_session=…)` classes each held name unpriced / cached (Supabase last-good copy) / behind / not_dated against `expected_session(today, lane)` (premarket: previous NYSE session; EOD: today, or the previous session on a non-trading day); premarket `lane_failures` / `email_lines` / `alert_note` / `log_lines` (G-36); EOD `eod_withheld` (cached names, and since 2026-12-15 `behind` names too (YahooNaN, U-D promoted; history-pair C2), kept out of `daily_snapshots`, `book_positions`, `gross_book`, the account row and the risk row's book metrics, counted in `partial_price_outage`), `eod_withheld_reason` (the failure line's cause: "saved copy only", or "price history ends Wed Dec 9" with ", N sessions behind: if it was sold, delisted or renamed, record that" past one session), `stale_price_tickers` (cached + behind: the premarket `exit_signals` capture keeps their rows and nulls the price-derived fields); `eod_shadow_lines` retired 2026-12-15. A dot-form symbol (BRK.B) and a crypto pair (BTC-USD) never match the plain-US pattern, so they are never `behind`. The EOD carried-stop writer skips a saved-copy name (`cached_tickers`) unless its stop basis is full, and still advances a behind name (its stop uses only bars before the session; the seed guard blocks a seed without a today-dated bar); the revision shadow skips it; a coverage fault with a real held list is `held_coverage_unverified` (red). | A protective check that couldn't run must never read as clean (owner U-A … U-H). Arming is never changed by the display read; `exit_advisor.risk_off_state` is kept for the pre-registered EnterNowInProtect readout. Still-reachable EOD writers: bug-register EodSavedCopyWriters; `exit_signals` provenance: ExitSignalsCachedPrice. No new constant. |
| Sell checks while portfolio risk is unmeasured (sell-check batch 3C C1–C8, 2026-12-03 / 12-04; F-333, F-334, F-320, F-271a, G-36; `docs/plans/sell-check-unread-3c.md`) | Five pure modules, all `_GATE_FILES` members (`watchlist_offline.py` joined with C9). `concentration_recs.py`: the sector Hard Cap / Elevated, unclassified and single-name cards from weights alone (`_concentration_recs_cache`), the Tune-up "checks are off" note and the "not ranked in the trim order (score withheld)" line. `sell_check_notice.py`: `items(brief)` = the sell checks that couldn't fully run (Brief keys `deterioration_basis`, `risk_off_unchecked`, `benchmark_stale`, `risk_off_armed`), and every surface's wording from it (Home header / warnings / no-trade caption, Summary, dock, Signals head and no-alerts line, AI snapshot). `young_coverage.py`: holdings too young for the deterioration exit (`DETERIORATION_TREND_MA` bars) or the de-risk ranking (`BETA_MIN_RETURNS` returns); premarket footer / log lines and the Brief's `risk_off_unranked` caption. `benchmark_age.py`: a VIX / S&P 500 leg older than `data.previous_trading_day(today)` that reads clear is dropped to unread, one that trips is kept with a note; `_regime_inputs` (app) and `_build_context` (premarket) feed the effective inputs to every regime site. `watchlist_offline.py`: the 🔗 Risk Analysis banner, Action Plan fallback and Signals sector band. Home reads the S&P 500 6-month / 1-year histories once per run through a guard (`_home_spy_6mo`, `_synth_regime_spy`); the risk build keeps its own S&P read in the same try as the risk-free rate, so a failed read fails the whole build (disclosed) rather than silently dropping beta. `_SYNTH_SCHEMA_VER` 50 → 54 across the batch. | No new constant; arming and sizes unchanged. While a young holding (ANT) keeps portfolio risk unmeasured, the size limits and every sell check that couldn't run stay visible instead of going quiet; a stale or missing input is never read as calm (one freshness per number). |
| Premarket behind-close guard (PremarketBehindPrevCloseGuard, 2026-12-16; G-36, F-335; `docs/plans/premarket-behind-close-guard.md`) | Gate module `behind_close_guard.py` (pure, never raises, no clock, no constant). `check_behind(coverage, port_df, now_et, fetch_quote, fetch_range, quote_ready)` runs for `protective_coverage` `behind` names only (US symbols, one session behind; None = couldn't run, `{}` = none): `decide` reads Finnhub's `/quote` (`data.fetch_finnhub_quote_or_none` → `FinnhubProvider.quote_or_none`, raw c / pc / t) and Yahoo's unadjusted one-session High / Low (`data.fetch_session_range`; the NaN-Close bar is stripped from the bundle frame, so the range is a separate read). Session S = the ET date of `t`: S a trading day <= today with `previous_trading_day(S) == M` → `pc` (official close); S == M with `t` inside `session_hours(M)` → `c` (last trade, owner Q1 = B); else not used. Bounds `round(low,2) <= round(price,2) <= round(high,2)`. `breach_view` applies `act_today_precedence.is_stop_breached` on a local row copy ("Stop Last Close" / "Stop Last Session" = M) for `stop_breach_timing`. `headless_alert_engine.compute_protective_alerts` builds a normal stop_breach alert from it (+ `price_basis`, `judged_session`) and carries `behind_close_checks`; `protective_coverage.lane_failures` / `email_lines` take `close_checks` (byte-identical without a USED check); cron logs `log_lines`. Writes nothing; the lane stays red. The 09:45 scan exit box shares the engine. |
| Protective email-alert cron (exit-discipline Phase 3) | A GitHub Actions cron (`.github/workflows/alerts.yml` → `cron_runner.py`) runs headlessly (NO Streamlit) once per ET trading day pre-market (~08:00 ET) and emails the user when the protective action set changes. `headless_alert_engine.compute_protective_alerts` reuses the SAME pure logic as the Brief — loads holdings/trades/stops from Supabase, builds `held_data` via the shared `bundle_loader.load_bundle` (the extracted `load_all` body; app.py's `load_all` is now a thin `@st.cache_data` wrapper over it, so app + cron never drift), then `build_portfolio_df` → `assess_fragility` → PROTECTIVE signals only: stop breaches + deterioration **EXIT** + `risk_off_derisk`, with the same single-surface dedup (a `reduced` set). `notify.py` renders the HTML + sends via the Resend HTTP API. Credentials resolve env-first (`SUPABASE_URL`/`SUPABASE_KEY`, provider keys) then `st.secrets` (`db._supabase_creds`). Dedup state (once-per-day + changed-set fingerprint by kind:ticker) lives in the `alert_state` Supabase table (RLS `FOR ALL TO service_role`; degrades to always-send if absent). Two UTC cron slots (12:00 + 13:00) straddle EST/EDT; guards (trading-day + ET-hour ≥ `ALERT_EMAIL_HOUR_ET` + once-per-day flag) fire exactly one send/day. Ships INERT — no `RESEND_API_KEY` ⇒ computes + logs, sends nothing. Pre-market scope uses last close (no live-price merge) — matches the "closed below stop" rule. **Dedup contract:** `alert_state` row 1 is written only on a real send OR a legitimately-empty run (no alerts); a transient Resend failure leaves state unsaved so the later DST slot can retry — matching the buy-lane dedup contract (row 3). Mode is derived from ET hour (< 12 ⇒ premarket, ≥ 12 ⇒ eod) so YAML schedule changes can't accidentally fire the wrong lane; only `ALERT_RUN_MODE=scan` is still respected as an override. (C1/C2/L9, 2026-06-26 audit.) | Phase 1+2 protective signals only reached the user inside the app; this delivers the genuine "reduce today" calls without a visit. Narrow by design (no grow/buy/review — not "reach me now"). The headless engine + workflow are the reusable foundation for the queued pullback-awareness Phase 2 alert and the Today's-P&L EOD job (add jobs, not a new pipeline). Opus-reviewed SHIP. (Commit 9add28f; plan docs/plans/email-alerts-cron.md.) |
| Brief tone-staleness reconciliation | Pre-market, the market-tone banner (`_db_tone`, computed from the last scanner run) reflects the LAST close while the Pre-Market Intel panel shows LIVE futures — a red "Protect Mode" above green futures is misleading. When the tone is stale (`not is_open AND _db_last_close != today`) AND live futures materially contradict it (tone bear + futures bull, or tone bull + futures bear — reuses `futures_tone`'s own bull/bear classification, no new threshold), an amber reconciliation note is appended to the banner ("Reflects <day> close — live futures currently higher (ES +x%); refresh after the open"). The live futures direction is captured into `_pm_futures_tone`/`_pm_es_pct` inside the pre-market block (init to None before it → NameError-safe; the banner always renders). **Annotate only — futures NEVER change the tone / gates / recommendations** (futures ≠ the open). | A stale bearish tone sitting above live-bullish futures could push a user to defensively defer when futures point higher. Make the contradiction explicit instead of letting the two banners silently fight — without whipsawing the tone on a transient pre-open signal. (Commit 307cac6.) |
| Action Log Phase B — in-context "log this trim" | Review cards with a trim action (`TRIM_TO_TARGET` / `TRIM_AND_TIGHTEN` / `PROTECTIVE_TRIM`) render a "📒 Log this trim" button (`_render_trade_button`) that pre-fills the Trade Journal SELL form (trim ticker + suggested shares + decision context, `followed_intent="yes"`) and navigates there — so the executed trim is recorded without leaving the brief, and once logged holdings recompute and the trim recommendation stops re-firing (closes the recommend→act→log loop, extending Phase A's stop-override pattern). `PROTECTIVE_TRIM` trims `action.trim_ticker` (the weakest sector holding; the card's headline `ticker` is None), so the trim subject is computed BEFORE the headline-ticker gate (`if _db_ticker or _has_trim:`) and the Analyze button is conditional on `_db_ticker`. Button keys use a per-render card index (`_card_idx`, threaded through `_render_defensive_card`→`_render_review_card`; act loop `enumerate`, awareness loop `1000+i`) → collision-proof when two macro cards trim the same name. | Logging affordance only — no change to what's recommended. Phase A closed the loop for stop-raises (manual_stops); this does it for trims so the same trim doesn't re-nag after you've acted. (Commit 307cac6.) |
| EOD cron — pullback alert + Today's-P&L snapshot | The headless cron (`cron_runner.py`) has a second **end-of-day mode** (alongside the pre-market protective run). `headless_alert_engine.compute_eod` reuses the SAME `_build_context` prep, then: (1) **Today's-P&L snapshot** — builds `{ticker, shares, close_price}` rows from `port_df` (post-close → last close is final) and writes them via `db.save_daily_snapshot`, so the next-day Today's-P&L baseline exists deterministically even on days the app isn't opened (closes the write-on-view gaps); (2) **reactive pullback alert** (pullback-awareness Phase 2) — `_assess_pullback` fires only when the broad market (SPY) actually closed down ≥ `PULLBACK_ALERT_INDEX_PCT` (-3.0%) that day; emails an AWARENESS ping (book-implied move = fragility ×-market multiplier × index move + top exposed names) — explicitly NOT a directive (the actionable de-risk is the pre-market `risk_off_derisk`). Mode is derived from ET hour (≥12 ⇒ eod) or set via `ALERT_RUN_MODE` / the workflow `mode` input; the EOD run guards on trading-day + ET hour ≥ `ALERT_EOD_HOUR_ET` (16). Dedup lanes are independent: `alert_state` row 1 (protective) vs row 2 (pullback) — same table, no new DDL. Workflow has two EOD UTC slots (20:30 + 21:30) straddling EST/EDT. | Completes the loss-protection delivery: the reactive "the pullback is here, here's your exposure" leg (the −$396 / 2026-06-09 motivating case) and a deterministic EOD snapshot so Today's-P&L isn't blank on unviewed days. Reuses the shipped engine/workflow (add modes, not a new pipeline). Both new constants are operational alert knobs. Opus-reviewed SHIP. (Commit cb37862; plan docs/plans/email-alerts-cron.md.) |
| Thesis evidence — single extractor (F-1 review + F-5 authoring) | `thesis_advisor.bundle_evidence(bundle)` is the ONE place that turns a `load_bundle` result into the thesis evidence package: `technical` from the `df` DataFrame (above_sma50 / rsi / momentum_1m_pct), `fundamentals` from the nested `financials` dict (yfinance FRACTIONS ×100 → revenue_growth / profit_margin / earnings_trend), and `news_headlines` from `headlines`. All three consumers route through it — the F-1 on-demand "Re-evaluate", the weekly thesis cron (`cron_runner`), and F-5 authoring (`build_authoring_inputs`). Pure (duck-typed df access, no pandas import); every field degrades to None/empty so a thin bundle yields a thin-but-honest package. | Both F-1 review call sites had read bundle keys that don't exist (`indicators` / `revenue_growth` / `news` — the bundle actually has `df` / `financials` / `headlines`), so the LLM graded each thesis on its own text with empty technicals/fundamentals/news (seen in prod: "the evidence provided does not include any current data"). Centralizing the extraction fixes the class at the boundary and stops review and authoring from drifting on key names. (Commits a7f22da F-5 / 955b071 fix.) |
| Analysis stop display + explainer (Hold & Buy-add) | **UPDATE (SlidingStop C3 + C4, 2026-11-26) — the carried stop and the Stop basis notice.** `build_held_stops(..., floors=, carry=)` (`carry` required, no default; `db.load_held_stop_carry_or_none`: `{TICKER: row}`, `{}` = none saved, `None` = couldn't read). In `_one`, `held_stop_carry.apply_carry` runs AFTER `apply_floor`, on the same frame, on the three floored paths only (non-ok episode, long frame, bundle fallback); `_buy_day` and unavailable returns are never carried (tagged `buy_day_path`, no `carry` key). It applies only on basis partial / prior_session: effective stop = max(computed, saved row stop, max over completed sessions s with ref_session < s < as_of of Close_s − max(`ATR_STOP_MULT`, `HELD_TRAIL_ATR_MULT`) × ATR_s), never lower; the row lapses on avg cost (cent), the journal's BUY / SPLIT (count, max id), `held_stop_floor.policy_sig()`, `CARRY_SIG_VERSION`, or a close mismatch beyond `HELD_STOP_FLOOR_CLOSE_TOL_PCT`; journal unreadable → only a row dated the previous session or as_of. When it binds the label is `LABEL_CARRIED` ("Carried Stop"; `stop_noun` → "carried stop") and the prior-close note's "can move down" sentence is swapped (`NOTE_NO_TRAIL_CARRIED`); `full_note` appends `carry.note`. Every result carries `episode_status` / `episode_reason`; `carry_row_seen` (read-only) feeds only the U3 note. A non-ok episode builds from the unadjusted 1-year frame first, the bundle on failure (U6; known gap: no freshness check, plan Status follow-up 1). Readers: the app's `_held_stops_for` reads the carry once per ET day before the fan-out (`_cached_held_stop_carry`, raises on None); the cron `_build_context` reads it once and publishes `held_stop_carry` / `_readable`, `held_stop_journal_readable`, `held_stop_journal_sigs` and `held_stop_session_closes` (the bundle bar whose ET date is today). Writer: `cron_runner._eod_held_stop_carry` (right after `_eod_held_stop_floors`) → `held_stop_carry.rows_to_write` (fail closed on unreadable carry / journal / non-trading day; seed guard on the day's own close; `eod_session_closes.session_closes_for_write` passes no closes before `ALERT_EOD_HOUR_ET`) → `db.save_held_stop_carry`, then the sweep (`load_held_stop_carry_tickers_or_none` − held → `delete_held_stop_carry`; skipped when either set is unknown). Premarket: red via `held_stop_carry.lane_failure` (unreadable rows + a partial / prior_session name) and `stop_basis_notice.lane_failure` (an uncarried name on a journal fault); footer `stop_basis_notice.email_lines`. Home: dock Notices source `stopbasis` (`home_notices`, 19 sources since `cluster` joined 2026-12-18) filled from `stop_basis_notice.home_markdown`. Display: "Stop Carried" / "Stop Carried On" columns only when the carry bound; `held_stop_view` adds a "Carried Stop" explainer row and names it in `driver_label`. Table `held_stop_carry` (DDL `docs/sql/held-stop-carry.sql`, PK ticker, RLS service_role; 🩺 System Trust lists it as a conditional EOD store). Reqs F-315 / F-320; plan `docs/plans/sliding-stop.md`. **UPDATE (#26 C3c, 2026-11-16) — the saved full-history floor.** `held_stop_wiring.build_held_stops(..., floors=)` (`floors` required, no default) applies `held_stop_floor.apply_floor` once per name inside `_one`, with the frame that produced that result (the long frame, or the bundle on the fallback path); `floors is None` = couldn't read. `_wrap` carries `floor` / `stop_set_on` / `label`; the floor note is merged by `full_note` into `degraded_notes` and the "Stop Note" column, so `note` itself is unchanged. An exception inside the floor check keeps the unfloored stop (floor state unreadable, never written). Readers: the app's `_held_stops_for` reads `db.load_held_stop_floors_or_none` once per ET day before the thread fan-out (`_cached_held_stop_floors`, cache_data, raises on None so a failed read isn't cached); the cron `_build_context` reads it once for the real held-ticker list and publishes `held_stops` + `held_stop_floors_readable`. Writer: `cron_runner._eod_held_stop_floors` (EOD lane, step after the account-snapshot repair) writes `held_stop_floor.rows_to_write(payload["held_stops"], ET date)` through `db.save_held_stop_floors`, never `port_df["Stop"]`, so a manual stop can't be saved. `build_portfolio_df` adds "Stop Saved" / "Stop Saved On" only when the floor bound; `compose_with_manual` still runs after the floor; `_SYNTH_SCHEMA_VER` unchanged (the floored value enters `held_sig` through "Stop"). The explainer (`held_stop_view.component_rows`, `app._render_stop_ladder`) shows a "<label> (saved)" row only when the floor binds. Reqs F-315; spec `docs/plans/held-stop-floor-c3c-spec.md`. **UPDATE (#26 C3, built 2026-10-30, deployed weekend 2026-10-31/11-01) — read first; the text after it describes the pre-C3 engine.** A held position's protective stop is now the held stop (`held_stop_wiring.build_held_stops` → `build_portfolio_df(..., held_stops=)`, keyword required): the highest of the entry anchor, the trailing part and the sticky profit-lock floor, built from completed sessions on dividend-unadjusted history, with a basis (full / partial / prior_session / buy_day = fill − ATR_STOP_MULT × the last completed ATR / unavailable) and a visible banner when not full. `build_portfolio_df` no longer calls `protective_stop`; a missing held stop reads "Stop Unavailable" (never the old engine), and a manual stop still applies when there is no automatic stop. The explainer (`_render_stop_ladder`) is driven by `held_stop_view` (the profit-lock staircase chart was dropped). Add sizing still uses the entry stop `r["stop"]`. Plan: `docs/plans/held-trailing-stop.md`; reqs F-315. For a **held** position the Analysis Trade/Position-Monitor tab shows the **ratcheted / manual protective stop** (`_sa_holding["Stop"]` = `max(ATR stop, profit-ratchet floor)`, or a tighter manual override) as the Stop Loss metric, the Hold narrative and the Price-Scenarios line — NOT the raw ATR entry stop `r["stop"]`, which under-reports it once a ratchet tier engages (non-held Hold keeps `r["stop"]`). A read-only opt-in expander (`app._render_stop_ladder`, fed by the pure `portfolio.stop_ladder`) explains the stack: a **ladder chart** (active stop = ✓-star, losing candidate dimmed, "tightest wins" arrow, red/green stop-out-vs-holding zones, colour-coded role legend), a **profit-lock staircase** (stepped floor-vs-price from `stop_ladder`'s `ratchet_rungs`, with a dotted actual-stop line), a **3-layer walk-through**, and a **what-if price simulator** (downside vs today's stop; upside = the stop the app would then recommend raising to). It also renders on the Buy/Strong-Buy tab of a held name (`buy_add=True`), distinguishing the **sizing stop** (`r["stop"]` — ATR fresh-entry or manual, what the add's shares & R:R are sized off) from the **protective stop** (ratcheted). `ATR_STOP_MULT` (2.0) single-sources the initial-stop width across `risk.atr_stop_loss`, `bundle_loader` and `stop_ladder`. | AAPL's stop was labelled "Breakeven guard" (the +10% tier reached) while the number came from the ATR volatility stop — the tier-label-vs-binding-number gap was unclear; and the metric under-reported the protective stop vs the Brief (a latent contradiction). Read-only / educational — **no gate, threshold, or recommendation changes**; add-sizing deliberately stays on the ATR fresh-entry stop (sizing off the ratchet is always ≥ the ATR stop → smaller risk/share → over-buys into strength, pro-cyclical). Honesty invariant: `protective_stop` is stateless, so the ratchet floor is a **per-run recommendation the user places**, not an automatic non-retreating guarantee. **Manual-gate unified (2026-07-07):** the Analysis manual-override now gates on the same ratcheted `protective_stop` (= `max(ATR, floor)`; avg_cost from the frozen synthesis frame `_port_df_enriched["Avg Cost"]`) as `build_portfolio_df` — via the shared `portfolio.manual_stop_wins` predicate — so a manual stop in the `[ATR, floor)` gap is rejected on both and Analysis agrees with the Brief. **Breach-gate also unified (2026-07-07):** the Analysis `_stop_breached` gate now reads the ratcheted/manual `_sa_holding["Stop"]` and uses the Brief's exact `round(gap,1) ≤ 0` test, so the red breach banner fires exactly when the Brief flags a breach (`ps`/R:R still on `r["stop"]` = ATR fresh-entry — only the gate + banner label moved). **Price-basis unified (2026-07-07):** the Analysis page now merges the same `_live_prices` snapshot into `results` current_price before the stop gates (mirrors the Home merge into `held_data` before `build_portfolio_df`; reuses the strip snapshot, zero extra API cost, held tickers only, shallow-copy so the cached bundle isn't mutated), so the breach/manual gates + Price/P&L/sizing/R:R all run on the live price the Brief used → the mirror is now **price-exact**. All three stop divergences (manual-gate + breach-gate + price-basis) closed; Analysis fully mirrors the Brief on stops. Only inherent floor (not a defect): `_live_prices` refreshes every 60s while the synthesis snapshot is frozen, so Analysis can read a slightly newer price than `build_portfolio_df` used (same skew as Home's live strip vs its frozen `port_df`; self-heals). **Review-cluster hardening (2026-07-07 — P1 `fdcd908` / P2 `8402390` / P3 `3016226`):** an incremental `/code-review` of the three unifies surfaced 8 findings (`docs/reviews/2026-07-07-review.md`) — 7 fixed, 1 accepted. **(F1/F6)** the manual-gate avg-cost map is now sourced from `_port_df_enriched["Avg Cost"]` with **per-row** coercion, closing a bare-`except` that wrapped the whole loop and could wipe the entire map on one unparseable cell → every `_avg=0` → the gate silently dropped to the raw ATR stop for the whole book (re-opening the split-brain). **(F3)** the breach gate mirrors the Brief's Stop-Unavailable skip via `pd.isna("Gap to Stop (%)")` (True for None **and** float64-NaN), so no ⛔ banner fires on a name the Brief is deliberately silent about. **(F8)** `GAP_TO_STOP_ROUND_DECIMALS` single-sources the breach-boundary precision across build/Brief/Analysis. **(F4)** the breach banner labels the stop naturally per type ("your ATR stop" / "your manual stop" / "your profit-ratchet stop (Protect 25% gain)") — the old `removesuffix(" Stop")` was a no-op on ratchet-tier labels. **(F7)** the manual-override policy is single-sourced in `portfolio.manual_stop_wins` across all three sites (build_portfolio_df, the Analysis merge, and `stop_ladder`). **(F5, accepted)** the sub-0.05% rounding false-positive is intentional (mirrors the Brief so both agree). Opus-reviewed ×8 SHIP. (Commits 5a553e2→859c708 + the 2026-07-07 unifies 2f0b358/4b4f9a6/8bc4ad5 + review-cluster fdcd908/8402390/3016226; reqs F-47/F-47a; memory project_stop_ladder_and_display.) |
| Stop breach timing — when to sell (F-335, 2026-12-08) | `stop_breach_timing.breach_cause` compares the stop that stood at the last completed close with that close (`build_portfolio_df` "Stop Last Close" / "Stop Last Session", passed through `held_stop_wiring._wrap` on every basis; the two buy-day results carry neither and read as bought today): CLOSE, INTRADAY (only today's live price is below; also a position bought today) or UNKNOWN (no readable close, an unconfirmed session, a prior_session stop with no carry). `decide(now_et, …)` maps it through `session_phase.phase`: open → SELL_NOW / WATCH_CLOSE / CHECK_CLOSE; pre_open → TODAY_OPEN (WATCH_CLOSE for INTRADAY); after_close / closed_day → NEXT_OPEN; no clock → NO_CLOCK (old text). Text builders (`directive`, `trigger`, `action`, `clause`, `email_directive`, `analysis_headline`) feed `daily_briefing._act_today` section 1 (`breach_timing` on the card, kind stays `stop_breach`), `portfolio.alerts(now_et=)` → `alert_breach_msg(timing=)` and `signals_headline`, `held_stop_view.held_exit_stop_caption(now_et=)`, the Analysis breach box, and `headless_alert_engine.compute_protective_alerts(now_et=)` → `protective_resend.stop_breach_directive(timing=)`. The protective-email fingerprint is `kind:ticker`, so a phase change in the wording never re-sends. Home's memo signature includes the phase; 🧾 Summary and 📡 Signals reuse that memo, so since 2026-12-09 `breach_retime` (gate) re-words it at the render clock: `act_today_view(now=)` → `retime_cards` on the active Act items, and the Signals page → `retime_alerts` on `_alert_list_cache` (breached alerts carry `gap` / `stop`; one `_sa_now` clock per render; `_SYNTH_SCHEMA_VER` 60). Only a phase change since the build re-words (off Home, the close); a field is replaced only while it equals its build-time form; WATCH_CLOSE → NEXT_OPEN keeps its words, CHECK_CLOSE → NEXT_OPEN uses the closed-market conditional variant (register BreachTimingMemoAfterClose, fixed). |
| Act Today — hold-vs-reduce reconciliation | The Act lane is `decision_bucket.split_defensive(act_today, review_list)` — two streams. `_consolidate_act_today` only dedupes within `act_today`, so a ticker could show BOTH an act-origin `critical_news` "hold/tighten" card AND a review-origin trim (e.g. weak-large `TRIM_TO_TARGET`) — contradictory. `_reconcile_act()` (run at the merge) drops a ticker's `critical_news` card when it also has any REDUCE card in the Act bucket (stop/sell/risk/deterioration_* or trim variants), folding a one-line note into the reduce card's `why`. `_ticker()` falls back to `action.trim_ticker` (macro PROTECTIVE_TRIM) and is isinstance-guarded (act cards carry a string `action`). News-only tickers and genuinely-distinct compatible cards are preserved. | 2026-06-23: SPCX showed "hold for now" next to "Trim 23%→8%". Producer-side `_act_tickers` exclusion only covers producers that opt in; a single reconciliation at the shared merge closes the class. (Commit f0b5de1.) |
| Holiday-aware market status | `market_status()` consults hardcoded NYSE calendar (`NYSE_HOLIDAYS`, `NYSE_EARLY_CLOSES`, both 2026–2028 ISO dates). Returns "Market Closed (Holiday)" / "Market Closed (Early Close)" and an additive `calendar_stale` key (True when system year > `MARKET_CALENDAR_LAST_YEAR`). Tier-B daily-snapshot write and prior-trading-day baseline loop both use `is_trading_day()` (weekday<5 AND not a holiday) so no holiday-dated snapshot is written and baseline skips holidays not just weekends. Sidebar shows "Holiday calendar is out of date — update NYSE_HOLIDAYS" warning when `calendar_stale=True`. | 2026-06-19 (Juneteenth) was a market holiday but appeared as "Market Open" — the app was holiday-blind. Shared `is_trading_day()` is the single source of truth for "is the market supposed to be open" so all date-skipping logic uses it consistently. Calendar must be extended (with fresh holidays/early-closes) before 2029 or the app silently treats future holidays as trading days again. |
| Signal staleness | Portfolio table shows caption with signal load time (HH:MM). Signals do not update between page refreshes even though live prices update every 60s. | Recomputing all signals on every price tick would hit Yahoo Finance rate limits and degrade performance. |
| Home-page synthesis memoization | The Home page's expensive synthesis block (portfolio risk, alerts, correlation, diversification, fragility, risk advisor, grow-composites, movers, daily briefing, recommendation log write) is memoized behind a session-state signature cache (`_home_synth_cache`; key `"sig"` holds a tuple of holdings ticker/stop, trading day, scanner run version, manual refresh nonce, and auto-refresh nonce). Recomputes ONLY when the signature changes — holdings add/remove/shares, new trading day, fresh scanner run (`_scanner_ver`), a manual Refresh/Lock/Unlock click (`_brief_refresh_nonce`), or the 30-min auto-refresh watchdog firing (`_brief_auto_refresh_nonce` — see the next row). Between refreshes, the Brief AND Risk/Diversification analysis are FROZEN at prices from the last rebuild (not live-tick). The top live-metric row (Portfolio Value, Unrealized P&L, Today's P&L, Best/Worst) is computed OUTSIDE the cache and stays live every rerun. `save_recommendations` fires only on a real rebuild (idempotent). | The Brief is a stable once-per-AM read (§2B, medium-term advisor). Re-running the full synthesis on every tab click / button press burned API quota and kept the app "watching" rather than "advising." The Lock feature already freezes the brief on demand; this makes it frozen by default between intentional refreshes. Coordination caches (`_port_risk_cache`, `_grow_today_sectors_cache`, etc.) are re-published on cache hit so cross-page gates still fire. |
| Today's Brief auto-refresh timer (F-177) | The "Built at" freshness chip promised "auto-refreshes in N min" but nothing actually triggered a rebuild — Streamlit only reruns on user interaction, and the memoization signature above had no time component, so the Brief sat stale indefinitely until a manual click. A `@st.fragment(run_every=60)` watchdog (same pattern as the live-price-strip fragment — `app.py` has grown since this was written; grep `run_every=60` for the current line, ~app.py:3726 as of 2026-09-02) now ticks every 60s and, once the Brief is past `BRIEF_AUTO_REFRESH_MINUTES` (30) AND the market is in premarket or regular trading hours (`is_premarket()` / `market_status()["is_open"]`) AND the shared `_refresh_gate("data")` cooldown isn't armed, bumps `_brief_auto_refresh_nonce` and calls `st.rerun(scope="app")` to force the full page (not just the fragment) to rebuild. It never calls `st.cache_data.clear()` or `scan_sectors()` — those stay manual/cron-only — so the auto-tick's incremental provider-call cost is bounded to whatever the pre-existing 30-minute `@st.cache_data(ttl=1800)` provider cache (`load_all`, `_cached_spy`, `_cached_vix`, etc.) would refetch anyway once its TTL naturally expires; it just makes that recompute actually happen on schedule instead of waiting forever for a click. `st.cache_data` is process-wide (not per-session), so multiple open browser tabs each ticking independently still only pay for one real fetch per ticker per TTL window. | User-reported: the chip read "stale · click Refresh Signals" after sitting untouched for 2+ hours with no click ever having fired. The label was decorative. Cost containment was the binding constraint on the fix — the full "Refresh Signals" path is expensive specifically because it clears the whole cache and re-scans the ~200-ticker discovery universe, which would blow through FMP's 220-250/day quota if auto-fired every 30 min across a trading day; re-running the existing memoized synthesis WITHOUT those two calls costs nothing beyond what the TTL would already spend. (Commit 6aff705.) |
| Pre-Earnings save → watchlist auto-add (F-174) | Saving a CNBC pre-earnings preview (Ideas Inbox → 📅 Pre-Earnings → "💾 Save earnings preview") now also adds every saved ticker to the watchlist (`st.session_state.watchlist` + `db.add_to_watchlist` of the new names only, skipping tickers already present), mirroring F-154's Stock Research mode, which already treats Ideas Inbox saves as watchlist candidates. | A ticker can score a Buy on the Analysis page and pass every gate, yet never surface under Grow Today, because `_grow_today`'s candidate pool is sourced entirely from `scanner_results` (`scan_sectors()` over the curated `SECTOR_UNIVERSE` + watchlist `extra_tickers`) — a name absent from both is never scanned, so it can never reach the composite gate regardless of score. Saving `earnings_context` alone (the Phase 1 CNBC enrichment) never touched the watchlist, so a user who pasted a pre-earnings article believing "this is now on my radar" found the ticker enriched on Catalyst Watch but structurally invisible to Grow Today (the SPOT case). (Commit 218296c.) |
| Predictive Analytics — negative alpha in a bull market (F-178) | All composite-score bands on the Signal Calibration tab may show negative alpha vs SPY simultaneously, and the "personal threshold" callout reads "not yet determinable." This is expected in a persistent bull-market regime: alpha = outcome% − SPY%, so a rising SPY sets a high bar even when individual picks are profitable. The synthesis directive explains this explicitly ("watch for the first band to flip green as conditions shift") rather than hiding it. Bands with n < `PREDICTIVE_MIN_BAND_N` (5) are rendered in grey and excluded from the threshold computation — insufficient data is stated, not hidden. `synthesize_directives` always emits a context directive with the graded-outcome count so confidence is explicit. | The page follows the "decides, not informs" posture (§2A): charts alone left the user asking "so what?" The rule-based synthesis layer closes that gap without LLM dependency — directives are generated from model outputs at render time, so they stay current as data grows. Negative-alpha-in-bull-tape is regime information (not a bug), and surfacing it honestly with a "watch for" directive is more useful than suppressing it. |
| Pre-market previous close | `fetch_premarket_movers()` prefers the known close from `held_data` history for the baseline. When `held_data` is empty (cached call), it falls back to `fast_info.previous_close`. | The cached pre-market fetch cannot accept non-hashable `held_data` as a parameter, so it uses fast_info as fallback. |
| Pre-market mover cross-check | `fetch_premarket_movers()` keeps `yf.Ticker(sym).fast_info` as the primary read for every mover (deliberately NOT routed through the multi-source orchestrator like the rest of the app — the orchestrator's yfinance leg reads `yf.download(period="2d")` daily bars, which returns yesterday's completed close pre-open, not a live premarket tick). Instead, each mover clearing the |chg|≥0.5% filter is passed through `data.crosscheck_against("finnhub", ticker, price, prev)` — naming Finnhub explicitly rather than the generic `data.crosscheck_price()`, which auto-picks "whichever provider isn't the configured live-price chain's primary"; since Finnhub **is** that primary (`DATA_LIVE_PRICE_ORDER`), the generic call would skip Finnhub and validate Yahoo fast_info against Yahoo's own daily-bar path — a same-vendor near-no-op caught in the Opus review of this fix. The mover carries `xcheck_ok` (True/False/None) but is never dropped on disagreement. `premarket_stance.format_user_prompt()` appends "(⚠ unverified)" for `xcheck_ok is False` and the system prompt instructs the model not to assert an unverified mover's direction as fact; Today's Brief's Pre-Market Intel panel shows a per-row "⚠ unverified" badge + a summary caption. **Caveat (unverified against a live key):** whether Finnhub's free-tier `/quote` reflects real pre/post-market ticks vs. yesterday's regular close during those windows hasn't been confirmed live in this environment — if it doesn't, the live-price leg degrades from a directional check to a magnitude-only flag (a correct big mover could still tag "unverified"), which is safe (only adds caution, never drops/reverses a mover) but is a known open question, not a settled fact. The prev_close leg is unaffected either way (both sides read the same settled prior session regardless of Finnhub's premarket coverage). | 2026-07-30 incident: the Pre-Market Stance narrative asserted "MSFT -8.11% / META +7.95%" — the opposite of the real overnight move (MSFT +9% / META -9% on earnings, per CNBC) — because `fast_info` served a stale/wrong premarket print with nothing to catch it. Swapping the primary source risked going premarket-blind entirely (worse than the bug); cross-checking without replacing the source catches the divergence and stops the AI narrative from asserting a wrong number as settled fact, while preserving premarket coverage. |
| RSI in strong uptrends | When avg_loss EWM = 0 (no losing periods in window), RSI is set to 100.0 (if any gains) or 50.0 (flat). | Standard division by zero would produce NaN, which downstream signal logic treats as neutral — incorrectly suppressing strong Buy signals. |
| Sortino in strong uptrends | When no negative excess-return days exist, Sortino returns 99.0 (not 0.0). | An empty downside series has std = NaN; treating that as 0.0 was showing worst-case Sortino for the best-performing stocks. |
| Fractional shares | `db.load_holdings()` converts the `shares` column to `float` (not `int`). | Brokers increasingly support fractional shares; `astype(int)` was silently truncating e.g. 12.5 → 12. |
| Two coexisting sector taxonomies (F-223) | The app now has TWO independent sector classification systems that will never sum the same way for the same portfolio: (1) `TICKER_SECTORS` — 13 curated **thematic** labels (Consumer Tech, AI & Cloud, etc.), used by Sector Exposure (F-07), Sector Gaps (F-222), and the Diversification Advisor gates; (2) the real provider-reported sector (Technology, Financials, Health Care, etc., normalized via `_normalize_provider_sector`/`_PROVIDER_SECTOR_ALIASES`), used ONLY by the "Portfolio vs. S&P 500" benchmark-tilt view (F-223, 📈 Analytics tab) via `real_sector_exposure()`/`sector_benchmark_tilt()`. Both live in `stock_analyzer/portfolio.py`. | Real GICS sectors don't map 1:1 onto the app's thematic labels (e.g. "Consumer Tech" spans 3 different real sectors), so a genuine "vs. the actual S&P 500" comparison needed the real per-ticker sector, not a lossy remap of the thematic buckets. The real sector was already being fetched and silently discarded (`resolve_sector()` prefers the thematic label) — reused for free rather than adding a new fetch. The F-223 UI explicitly captions this so it reads as a deliberate design choice, not a bug, the next time someone notices the two sector breakdowns don't match. `SP500_SECTOR_WEIGHTS` is a static reference table (iShares Core S&P 500 ETF (IVV) sector table, as of 2026-11-12, refreshed 2026-11-14; earlier Wikipedia "S&P 500" GICS weighting, as of 2026-08-12; the chart caption reads `portfolio.SP500_SECTOR_WEIGHTS_SOURCE`) needing periodic manual refresh — see CLAUDE.md's "What's queued." |
| ETF/multi-asset architecture initiative closed as originally scoped (F-279 through F-284) | The full ETF-support arc: Phase 0 (fundamentals-withhold consistency fix, closed a live mis-scoring bug), Phase 1 (`asset_type` classification + broker capture plumbing), Phase 2 (`etf_scoring.py`'s real composite/gate), Phase 3a (GICS-11 sector look-through, deliberately excluded from the hard `SECTOR_CEILING` gate), Phase 3b (holdings-overlap detector), Phase 4 (the `etf_aum_thin` caption on 🏠 Home's "Research a Stock" widget's Key Context bullet — **corrected 2026-10-02, audit finding H4: this row previously said "🔍 Analysis's," which is wrong**). | `docs/plans/etf-multi-asset-support.md` is the design-of-record with every phase's full reasoning + Opus review citations. One thing was deliberately left unscoped by explicit owner choice across every phase: whether ETFs should ever become eligible as NEW Grow Today buy candidates (today only existing/held ETFs get a real verdict) — a separate, bigger policy question (needs an ETF discovery universe + threshold recalibration), not picked up in this arc. No trigger date; revisit only via a fresh explicit ask. |
| ETF holdings-overlap detector is direct-vs-look-through addition, not a gate (F-283, Phase 3b) | `portfolio.combined_name_exposure(port_df, loaded_data)` sums a ticker's direct holding weight plus its look-through weight via every held ETF's disclosed top-~10 constituents (reusing Phase 3a's `etf_lookthrough` bundle data, no new fetch), flags `over_ceiling` at the EXISTING `SINGLE_NAME_CEILING` — no new constant. Surfaced as a standalone "🔍 True Single-Name Exposure" expander on the same Analytics tab as Phase 3a's chart. **Never touches `risk_advisor.py`'s existing single-name concentration recommendation** — this is a second, independent, read-only view of the same ceiling value, not a modification to the gate that already uses it. | Reusing the ceiling (rather than inventing a separate overlap threshold) keeps the awareness figure anchored to the same "too much" the real gate already means, without needing a new owner-approved policy value. Coverage is inherently partial — an ETF's disclosed top holdings are typically only its ~10 largest, so the true combined exposure could be higher than shown; the UI discloses this rather than implying completeness. |
| ETF look-through joins taxonomy (2), never taxonomy (1) (F-282, Phase 3a) | `stock_analyzer/data.py::fetch_etf_lookthrough()` fetches real per-ETF sector weights via `yfinance`'s `funds_data` API (a different surface than `.info`, cached in a new `etf_lookthrough_cache` table, 30-day age via `ETF_LOOKTHROUGH_CACHE_MAX_AGE_DAYS`). `portfolio.py::real_sector_exposure_with_lookthrough()` blends a held ETF's market value fractionally across the SAME 11 GICS-11 target strings taxonomy (2) already uses (`_ETF_LOOKTHROUGH_SECTOR_ALIASES` translates yfinance's key vocabulary onto them) — surfaced as a checkbox on the existing F-223 chart, never a second disagreeing reading. **Deliberately does NOT touch taxonomy (1) or `SECTOR_CEILING` at all** — the curated thematic taxonomy splits "Technology" into 6 incompatible sub-buckets (Semiconductors, AI & Cloud, Cybersecurity, etc.) that ETF sector weights cannot be mapped onto without guessing, so the hard concentration gate still treats every ETF as excluded/"Other", unchanged. A fund with no equity sector exposure (a bond ETF) yields a present-but-empty result — contributes zero to every bucket, never defaulted to any sector, never read as "diversified." | The real investigation blocker wasn't data availability (verified live, real data exists) but taxonomy incompatibility discovered by reading the actual gate code — wiring look-through into the curated hard gate would need a taxonomy redesign across ~8 downstream `_GATE_FILES` modules in one commit, ruled out as too large/risky; the GICS-11 diagnostic-only taxonomy was the one place real weighted data could land safely. See `docs/plans/etf-multi-asset-support.md`'s Phase 3 data-readiness probe + Phase 3a implementation record for the full reasoning. |
| Earnings + conflict verdict | The earnings priority check runs before composite/sentiment checks. A near-earnings stock with any other conflicting signal escalates to "Conflicted" (red), not just "Caution" (amber). | Holding through earnings with mixed signals is higher risk than either condition alone. |
| Watchlist entry zone is centred on today's price (2026-10-28) | `bundle_loader` builds `entry_lo` / `entry_hi` with `targets.entry_zone(price, atr)` (price − `TARGETS_ENTRY_ZONE_LOW_ATR_FRAC` × ATR … + `TARGETS_ENTRY_ZONE_HIGH_ATR_FRAC` × ATR) and the stop as price − `ATR_STOP_MULT` × ATR, so on 📋 Watchlist the price is always inside its zone: the `WATCHLIST_NEAR_ZONE_PCT` / `WATCHLIST_APPROACHING_ZONE_PCT` bands, the "Approaching Entry Zone" NEAR_ENTRY branch and WAIT_ENTRY rarely fire (kept as a safety net). What holds back a name that has run is G-13: R:R = (target − price) / (price − stop) falls as price rises. The "R:R Below 2:1 at Today's Price" G-13 card (rendered as Near Entry) names p* = target − `RR_ENTRY_MIN` × (price − stop) (`rr_pullback.pullback_to_rr`; `beyond_stop` when p* ≤ today's stop) only when `targets.base_source == "analyst"`: a resistance / momentum / flat base is rebuilt from the price (`targets.compute_price_targets`) and can fall with it, so a pullback doesn't reliably lift R:R (`target_moves`, no number). The emails' "only act if price is still inside $X–$Y" is the zone's real job: a limit-order band between the signal and the fill. | Owner option (a), 2026-10-28, after review found the zone could never bind on the Watchlist: keep R:R as the gate and make the copy honest, rather than add a planned-level zone (an unmeasured second anti-chase rule; revisit after the ENTER_NOW base-rate readout). |
| Entry zone (Grow Today) | **Superseded by F-249 (2026-08-23).** Previously `_suggest_size()` derived `entry_lo`/`entry_hi` from a heuristic (40% of stop-distance below / 15% above price). That function is **deleted**; Grow Today now takes `entry_lo`/`entry_hi` straight from the bundle's ATR-derived `entry_zone(price, atr_val)` (`bundle_loader`), the same zone Analysis shows. | A single "@ ~$X" price point implied precision that doesn't exist; a zone is more honest and practical. The heuristic version additionally disagreed with the ATR zone on the same ticker across two pages. |
| Position sizing single-name cap | `risk.position_sizing(...)` takes an optional `max_position_pct`; when passed (`SINGLE_NAME_CEILING`) it caps the suggested shares so the dollar position can't exceed the ceiling, and returns `ceiling_capped` + `uncapped_shares`/`uncapped_pct`. **As of F-249 (2026-08-23) this is the ONLY sizing engine** — Grow Today new-pick and add-to-winner cards and the three cron emails were migrated off a second, uncapped `daily_briefing._suggest_size()` (now deleted) that suggested a price-independent 30.0%/21.4%/18.75% of book. Every surface that shows a share count discloses the cap when it binds. | Pure risk-budget sizing balloons the dollar position when the stop is tight (observed: GD 3.4% stop → 26 sh = 42.9% of book), suggesting a concentration the rest of the app hard-blocks. The sizer must respect the same ceiling. **Known gap CLOSED 2026-10-20 (S-D C1):** a held add is sized by `sizing_path.size_position`, which passes the existing holding value so both `SINGLE_NAME_CEILING` and `NET_CAPITAL_POSITION_CAP_PCT` bind on the whole position after the add (no room → gate G-31). `tests/test_sizing_ratchet.py` (S-D C8) pins every direct `position_sizing(` call. |
| Sizing suppression has FOUR causes, and they must never be conflated (F-249 2026-08-23; "capital" added by F-255 2026-08-25; "portfolio" added 2026-08-27) | `risk.sizing_unavailable_reason(portfolio_value, entry, stop, max_position_pct, net_capital, max_capital_pct)` is the **single** predicate for every no-size condition, returning `"stop"` (degenerate stop — a data problem the user can inspect), `"portfolio"` (the portfolio value is unknown or non-positive, so no honest size exists at any stop or any cap — the user fixes it by loading the portfolio, NOT by changing anything about the trade), `"ceiling"` (the 15% single-name cap can't afford one whole share — an account-size constraint no stop change fixes), `"capital"` (the SEPARATE 25% net-capital cap can't afford one share, or net capital is already ≤ 0), or `None`. `position_sizing` delegates **all** of its guards to it, the Grow Today adapter reads it instead of re-deriving any test, and the Analysis/Watchlist fallback captions branch on it. **Order is load-bearing:** `"stop"` precedes `"portfolio"` (a broken stop is worth reporting even when the book is unknown), and `"portfolio"` MUST precede `"ceiling"` because the ceiling test is itself gated on `portfolio_value > 0` and would leave the new branch dead if ordered after it. | Found by Opus review as blocking. `position_sizing` had gained a second `None` cause while the Analysis and Watchlist captions still said *"stop price too close to entry or not set"* — so a high-priced name on a modest book blamed the stop while a healthy 2×ATR stop rendered directly above it, on the surface whose whole job is explaining the suppression. One gate, one implementation: a second copy of either predicate drifts the moment `position_sizing`'s guards change. **This row itself proved the point on 2026-08-27:** it still said TWO after F-255 had made it three, i.e. the doc drifted exactly the way the code was designed not to. **The `"portfolio"` cause was a real defect, not a tidy-up** — `app.py` substituted `DEFAULT_PORTFOLIO_VALUE` (50,000) for an unknown book and sized real suggestions against it (~2× too many shares on a ~$24.5k account). Removing the substitution alone was NOT sufficient: with a zero book the predicate returned `None` ("I would size") and `max(1, int(0 / risk_per_share))` floored the result to **1 share**, so the fix had to land in the predicate. |
| Grow Today new-pick stop AND entry zone are derived against the scan row's price (F-249, 2026-08-23; "live" corrected 2026-11-26: it is the scan-time quote, and since beta-gate C3 only today's post-open scan may size a pick, with a "Sizes priced at the {time} scan" caption) | The new-pick sizing stop is `price − ATR_STOP_MULT × _comp_data["atr"]`, where `price` is the scanner row's quote — **not** `_comp_data["stop"]`, which sits ATR_STOP_MULT×ATR below the *bundle's* last close. `entry_lo`/`entry_hi` are likewise re-derived via `targets.entry_zone(price, atr)` on that same live basis rather than taken from the bundle, so the zone always brackets the price the size was computed from. Falls back on the **result** (a non-positive derived stop → the bundle stop), not on the input, so a name whose ATR is ≥ half its price cannot slip through the missing-input guard and render silently. The **add-winner lane deliberately stays on the bundle basis** — safe because that branch is gated on `gap >= ADD_WINNER_MIN_GAP_PCT` measured from the *ratcheted* stop, so `price > stop` holds by construction; commented at the call site. Keeps `risk_per_share` exactly `ATR_STOP_MULT × ATR` and `stop_pct` honest. | Found by Opus review as blocking. For movers the two price bases diverge intraday. Above the stale stop the mismatch only over-states `risk_per_share` and under-sizes (safe); **below** it `risk_per_share` went negative, `position_sizing` returned `None`, and the card rendered a **BUY with no size and no caption** — a silent filter on the primary buy surface. Impossible before, because the deleted `_suggest_size` derived its stop from the same `price`. A `stop_infeasible` marker now also covers the residual case so it can never render blank. **The entry-zone half was a regression introduced by this same change and caught in round-2 review:** leaving the zone on the bundle basis while the size moved to the live price meant a mover's zone could sit entirely below the current quote, and the cron emails' "only act if price is still inside $X–$Y" guard would then contradict their own GO/BUY headline on one card. The deleted `_suggest_size` derived the zone from the price it sized against, so the property existed before and had to be restored. |
| Position sizing — ceiling-infeasible ⇒ no size (F-249, 2026-08-23) | When the ceiling cannot afford **one whole share** (`price > portfolio_value × SINGLE_NAME_CEILING%`), `position_sizing()` returns **`None`** rather than forcing a share. All four callers already treat a falsy result as "no sizing block", so the suppression reaches Analysis and Watchlist too. Grow Today's adapter returns a marker `{ceiling_infeasible, one_share_pct}` carrying **no `shares` key** — every renderer gates its size text on `shares`, so a marker can never print "0 shares" — and the card/email state why no size is shown. | The prior `ceiling_shares = max(1, int(...))` floor emitted one share anyway **and left `ceiling_capped` False**, because `risk_based_shares` was also 1 so the `shares > ceiling_shares` comparison never fired. A $4,500 name against a $10,000 book rendered **1 share = 45% of portfolio with no disclosure at all** — a silent breach of the ceiling the rest of the app hard-blocks. Reachable via `scan_movers` (names outside the curated universe) and any ticker typed into Analysis. Fail closed: there is no honest size at this cap, so suggest none and say why. |
| Capital-equivalent risk disclosure (F-272, 2026-09-14) | `RISK_PCT_PER_TRADE` sizes every trade off the GROSS book inside `position_sizing()`, so at real leverage the disclosed risk-per-trade understates its true share of the owner's actual capital. New pure `risk.capital_equivalent_risk(risk_dollars, portfolio_value, net_capital, basis) -> dict` reframes the EXISTING risk figure already shown (`ps["actual_risk"]`/`ps["risk_pct_actual"]`) in capital terms — it invents no new number and changes no sizing math. Returns one of three explicit states — `{"state": "unlevered"}`, `{"state": "unknown"}`, or `{"state": "levered", "gross_pct", "capital_pct", "net_capital", "risk_dollars"}` — keyed **off `basis`** (`margin.resolve_net_capital`'s own basis string), never off `net_capital is None` alone, since `net_capital` is `None` in both the `"unlevered"` and `"stale"` cases and cannot distinguish them by itself; a `basis == "stale"` call resolves to `"unknown"` even if a stray non-`None` `net_capital` were passed alongside it. Wired into exactly 2 sites — 📈 Analysis's Detailed Analysis panel and 📋 Watchlist's ENTER_NOW panel — both reusing the `net_capital`/`basis` pair already resolved once per page render for the existing F-255 cap logic (`_f255_net_cap`/`_f255_basis` and their Watchlist-page siblings), never a second `resolve_net_capital` call. Renders **nothing** when unlevered (the existing gross-terms number already IS the capital-terms number — a "same as above" caption would be noise); an explicit "leverage unknown, update 💰 Account" caption when stale — never silence, never a fabricated number. | Never returns a bare `None` — a caller writing the natural `if result: render(...)` would silently skip exactly the "unknown" case that must speak, the same falsy-shortcut class this project has already shipped and fixed twice (`feedback_sentinel_is_present`, `feedback_none_sentinel_meets_pandas`). Deliberately scoped to 2 of the "five F-255 sizing surfaces": Grow Today, the pullback-add flow, and the cron/email buy-list only ever show position SIZE, never a risk-per-trade figure to reframe — extending a new risk metric there is a bigger, different change, queued separately (`docs/plans/investor-maturity-roadmap.md` §5, "Deferred, queued separately"). Opus-reviewed SHIP, 0 blocking. |
| Reach line (Grow Today) | `_render_grow_today` shows a "🔭 Screened N tracked [+ N watchlist] [+ N discovery] names → N reached full composite scoring" caption (after any scan has run; suppressed before first Refresh and on bear days). The discovery term appears only when the movers pass ran this session (`_movers_candidates` present), even if it surfaced nothing. Read-only — reflects what was screened, changes no gate. | The brief draws from `SECTOR_UNIVERSE` (~70) + watchlist + the ~200-name `DISCOVERY_UNIVERSE` (movers), but the UI previously only showed the 12 composite finalists, so the engine *looked* blind to anything beyond the curated list. Surfacing the funnel makes the reach verifiable. Discovery-sourced picks that clear also carry the existing "🔥 +X% today" mover badge (provenance tooltip). |
| Position Monitor re-check | When signal is Hold for a held position, the info box shows a specific 7-day re-check date computed from `date.today() + 7`. Two triggers are given: add-on if score ≥ `COMPOSITE_BUY`; exit if price closes below stop. | "Mixed signals — check back later" gives no actionable timeline. Specific dates and conditions prevent analysis paralysis. |
| Rankings sort order | `ranking.py` sorts by Composite Score descending, Universe Rank as tiebreaker. | Sorting by Universe Rank ascending promoted lower-scoring stocks that happened to have a low ordinal rank. |
| Beta recommendation | `risk_advisor.py` names the specific highest-beta ticker and computes the exact new portfolio beta using `(beta - w*b*f) / (1 - w*f)` where f = 50% sell fraction. Explicit `if/else` guards against `w*f → 1` (Phase 1 H2). | A generic "consider trimming high-beta names" gives no concrete action. Users need to know which ticker and what the outcome will be. |
| Stop data integrity | `portfolio.py` returns `Stop=None`, `Stop Type="Stop Unavailable"`, `Gap to Stop=None` when the upstream stop is missing or zero. Downstream consumers (Act Today SELL trigger, earnings advisor, alert builder, drill-down metrics, dataframe styler) all guard for None and surface "—" or a "stop unavailable" caption instead of fabricating a fallback. | Phase 1 C2. Silently substituting a fabricated 8% buffer let mechanical SELL rules fire on a number nobody chose. Fail loudly. |
| Earnings risk for new picks | `_cross_reference` reads earnings from a UNION of `held_data + grow_composites` via `earnings_lookup`. Both held positions and new scanner picks are screened. | Phase 1 C1. Previously the earnings check ran only for held tickers, so a brand-new pick with earnings tomorrow could be marked "Confirmed." |
| Composite gate | Grow Today new picks AND add-to-winner both require composite ≥ `COMPOSITE_BUY` (65). When composite pre-fetch failed for any of the top picks, an amber "Composite Scores Unavailable" banner is rendered above Grow Today so the user knows the gate didn't run for those tickers. | Phase 1 H3 + Phase 2. Asymmetric bars (65 new vs 68 add) were backwards from "press your winners." Silent gate bypass on fetch failure was a real risk. |
| ENTER_NOW R:R requirement | Watchlist `ENTER_NOW` requires `rr is not None and rr >= RR_ENTRY_MIN` (2.0). Tickers without a validated R:R fall through to `NEAR_ENTRY`. | Phase 1 H4. "Unknown R:R" is incomplete homework, not a green light. |
| Watchlist display order (F-219) | The 📋 Watchlist page's default card order is `watchlist_advisor.sort_key_for_action()`: `ENTER_NOW → NEAR_ENTRY → REMOVE → HOLD_OFF_EARNINGS → WAIT_ENTRY → WAIT_CATALYST`. This is a page-level presentation ranking, separate from `_ACTION_PRIORITY` (`REMOVE`=HIGH, `HOLD_OFF_EARNINGS`=MEDIUM, `ENTER_NOW`=OK) which only labels priority severity for the inner detail banner color, not display order. Does not touch F-203 (Watchlist Resurrection) — that feature's stated invariant is that it never itself reorders cards; this ranking is independent, page-level logic in `app.py`, not in `build_watchlist_recommendation()`. | 2026-07-27 restructure (F-219). The prior order ranked `REMOVE`/`HOLD_OFF_EARNINGS` first, which buried the page's actionable `ENTER_NOW`/`NEAR_ENTRY` names under a wall of earnings-hold cards on watchlists with many names on hold. |
| R:R entry caveat (Analysis) | **Superseded 2026-12-21 (F-357):** the caveat is removed; a not-held Buy outside Grow Today's lane below `RR_ENTRY_MIN` now gets no size on 📈 Analysis and 🔍 Research (`entry_rr_hold`), and 🔍 Research says "Buy today" only when Analysis's own budget plan gives at least one share (`buy_size`). Was: Composite scores the STOCK (quality); R:R scores the ENTRY (asymmetry at this price) — independent, so a Strong Buy can have poor R:R (target near, stop far). When the Analysis verdict is Buy/Strong Buy but R:R < `RR_ENTRY_MIN`, the Trade Plan shows an amber "strong stock, weak entry here" caveat (per-share risk/reward + suggested pullback level + "KEEP, not an add"). The verdict is NOT downgraded — Analysis is a research surface that informs and defers to the user; the hard R:R block lives on Watchlist ENTER_NOW (G-13). | ESTC: Strong Buy 75.5 but R:R 0.7:1 (risking $8.40/sh to make $5.59/sh). Conflating quality with entry timing would lose the quality signal; suppressing nothing would mislead a "decides" app. (Commit 0edfc4c.) |
| Catalyst Watch (states the app's call since batch 1b C3d, F-391; not a gate) | Its OWN nav page (🔔 Catalyst Watch, before Economic Calendar — the single home for earnings; the Home "Earnings" tab was removed and absorbed here). TWO tiers: (1) **Your Holdings — Earnings** = full per-position detail + Pre-Earnings Playbook via `_render_holdings_earnings(port_df, held_data)` (the extracted Home-tab render), fed from the canonical `_last_port_df`/`_last_held_data` the Home brief stashes; (2) **On Your Radar** = `build_catalyst_watch` (pure) for NON-held tracked names within `CATALYST_WATCH_WINDOW_DAYS`, sector + 🔥 + chip. Radar calendar: FMP market-wide (`fetch_earnings_calendar`, one call) THEN per-name yfinance fallback (`fetch_next_earnings`, threaded) so coverage doesn't depend on FMP's tier. Both tiers carry a ticker→Analysis "Analyze" control. 24h-cached. **Since batch 1b C3d (2026-12-26, F-391)** the Radar and 🧭 Entry Candidates rows state the app's call through one page-level buy-call relay (`_relay_buy_views(surface="catalyst")`) and `buy_call_relay.calendar_row` (a name inside the earnings hold that Home has not freshly decided reads "Not an entry today — No buy until the report is out"). | The app intentionally won't RECOMMEND buying into earnings (binary risk) but was BLIND to a tracked name reporting (PANW). FMP's free calendar returned held-only → yfinance fallback added. Then consolidated the rich Home Earnings tab in (Home was getting heavy) so all earnings — deep for holdings, broad for the rest — live in one place. (Commits dd8aea5 / eead6b0 / 85bd14c.) |
| Confirmed verdict guard | `_cross_reference` will NOT issue "Confirmed — All Signals Aligned" for a held position whose composite Signal is empty. `composite_available` becomes False; verdict routes to "🔍 Verify — Composite Signal Missing" (amber). | Phase 1 H5. Previously an empty signal silently fell through to the agreed list, producing a green light on missing data. |
| Withheld verdict guard | A composite verdict withheld because a pillar couldn't be measured (`pillar_availability.verdict_basis` "withheld") is no decision. `lookup_composite` returns "❔ Verdict Withheld" with no score; `reconcile_signals` returns "🔍 No decision — verdict withheld" (verify tier); `_cross_reference` adds the conflict line "Composite signal: verdict withheld — a pillar couldn't be measured, so no buy decision on this name" and keeps the name unverified. An ETF bundle reads its own `etf_rec` / `etf_total`. | Batch 1b C3a, 2026-12-26 (owner Q7). Previously the lookup read the equity rec / total whatever the basis, so a withheld "Buy" landed in the agreed list. |
| Single-name ceiling | Grow Today and Buy Candidates suppress add-to-winner when the position is at or above `SINGLE_NAME_CEILING` (15%). A concentration banner explains the suppression. | Phase 2. Institutional standard. Concentration risk overrides signal strength. |
| Concentration / position-sizing discipline | Closes the enforcement asymmetry where concentration ceilings gated the app's *recommendations* but NOT the user's *manual* Trade Journal entries (how SPCX grew to ~23% of book). Pure logic in `stock_analyzer/concentration.py` (`assess_add_concentration`, `high_beta_share` — no Streamlit/IO/pandas; unit-tested). **Part 1 (entry-time nudge):** the Log-a-Trade BUY branch calls `assess_add_concentration` (resulting single-name + sector weight post-fill + exact trim-back shares to `SINGLE_NAME_CEILING`) and renders a non-blocking `st.warning`. NEVER blocks (the journal records already-executed trades) and is fully exception-safe. **Part 2a (recommendation):** `risk_advisor` appends a MEDIUM `single_name_concentration` rec when `weight >= SINGLE_NAME_CEILING (15) AND score >= WEAK_CONVICTION_SCORE (55)` — overweight + STRONG conviction, the exact gap the existing weak-large rec (`score < 55`) misses; the `>= 55` / `< 55` boundary is a clean split so no name double-fires. Added to `_TUNEUP_RISK_TYPES` so it reaches the Portfolio Tune-up lane and (being MEDIUM) never reaches Act Today. **Part 2b (standing line):** under the fragility gauge, Home renders "🔗 N% of measured exposure is in high-beta (β ≥ `PORTFOLIO_BETA_ELEVATED`=1.3) names". `high_beta_share` computes the share over KNOWN-beta names only (unknown-beta excluded from num+denom), published to `st.session_state["_highbeta_share"]` (set to `None` on failure; display-only). Warn color keyed off `CONCENTRATION_HIGHBETA_SHARE_WARN` (60.0 — display threshold, not a decision gate). | Closes the entry/manual enforcement asymmetry: manually-journaled buys bypassed the recommendation-side ceilings, so SPCX reached ~23% with no friction. Risk is managed more at ENTRY (sizing) than reactively. Part 2a flags high-conviction overweights the conviction-gated weak-large rec ignores (the 15% cap is a SIZE limit, not a conviction call). Part 2b surfaces correlated-cluster risk that per-name diversification hides. Opus review caught a NameError-class blocker (`_f` used in app.py but defined only in the stock_analyzer modules — invisible to py_compile, would have shipped the surfaces silently dead); fixed with a module-level `_f`. (Commit ebdf255.) |
| Sector hard-cap gate + classification fallback | `build_portfolio_df` classifies a ticker's sector as the curated bucket → else its yfinance `.info` sector → else `"Other"` (no longer dumping every unmapped name into "Other"). `_grow_today` computes sectors ≥ `SECTOR_CEILING` (35%) and suppresses BOTH new picks (`sector_blocked_picks`) and add-to-winners (`sector_blocked_adds`) in them, with a "Suppressed — Sector Hard Cap" banner. `risk_advisor` reads the same `port_df["Sector"]`, so the Act Today breach card and this gate stay consistent. | ESTC (Tech/Software) fell into "Other", which ballooned to 44% — a spurious breach — and surfaced as a Strong-Buy add WHILE Act Today flagged the sector for a trim. Classification makes the breach real; the gate makes deploy-capital defer to protect-capital. A Strong Buy in an over-cap sector is a KEEP, not an add. (Commit a28e89d.) |
| Concentration-gate basis: EQUITY (current, 2026-07-09 — reverses the 2026-06-26 net-capital basis) | The single-name (15%) and sector (35%) hard gates, the `risk_advisor` `single_name_concentration` / `sector_concentration` trim recs, the Trade-Journal entry nudge, and the watchlist / quick-research / comparison entry-fit checks all gate on **plain equity weight** = MV ÷ invested equity. app.py sets it at ONE point (~app.py:4822 as of 2026-09-02, corrected from a stale ~2710 pointer that had drifted as the file grew): `Gate Weight (%)` := equity `Weight (%)`, `_acct_gate_cache.basis` := `"equity"`, and `gate_denom` (→ `risk_advisor`) := equity so `_acct_f` = 1. `daily_briefing` reads `_gate_wt`/`_gate_wt_col` (now == equity weight). `concentration.gating_denominator` is retired from the gate path (the fn remains, unused by gates). The margin-framing UI conditioned on `_acct_gate_cache.basis ∈ {account, over-levered}` **was REMOVED 2026-08-30** (F-260 findings #6/#9), not merely left inert as this row previously said — those branches had been unreachable since this 2026-07-09 reversal (the basis can never be anything but `"equity"`), so retaining them served no purpose and rendered a misleading "You carry a margin debit..." caption/second-bar-trace that could never actually appear. Leverage/margin risk is instead an **awareness-only** signal (`_leverage_cache` → 🔗 Risk Analysis leverage read + 💰 Account note; F-09d), never a gate. | The 2026-06-26 net-capital "tighter-of-both" basis made a **transient** margin balance lurch a hard gate — a sector read 166.9% and the app demanded ~85% liquidation off a temporary financing state. That fights §2B calm/anti-churn and conflates position-sizing (structural, judged on equity) with leverage (a distinct risk, better monitored than gated). Equity-basis is stable across transient margin and still fires on a genuinely over-concentrated book; leverage risk stays visible as advice. User decision 2026-07-09 (reverses the 2026-06-26 call). Do NOT re-base gates to net-capital without an explicit policy discussion — and note that doing so now also requires rebuilding the removed UI branches, not just flipping `gate_basis()`'s return value. |
| Tax HARVEST subordination | `tax_advisor.py` returns `HOLD_FOR_SIGNAL` (not `HARVEST`) when the position is rated Buy or Strong Buy. The UI renders a "Harvest Suppressed — Investment View Holds" banner with the conflicting positions. | Phase 2. Tax tail does not wag investment dog. Exiting a Buy-rated position to capture a tax loss trades known savings for unknown opportunity cost. |
| Diversification ADD candidates: universe-sourced + cross-validated | The Diversification Advisor decides "which sector is underweight," not "is this name a good entry." **Since 2026-10-29 its headline (and the Home Rebalancer redeploy card's) calls a "genuine entry" only on a readable bull day with no data-trust hold on the named ticker** (`stock_analyzer/entry_posture.py`, a `_GATE_FILES` member): a flat day, a bear (Protect Mode) day or an unreadable tone withholds the call with a visible ⏸ / 🛡️ / ⚠️ banner that defers to 🏠 Grow Today (owner D1, 2026-10-15), keeping the list and ranking. Home reads the same `_market_context` Grow Today rendered from; Signals reads today's Home synth, else a live S&P read; `_market_tone_cache` is never a gate input. (1) **Candidate sourcing** — `portfolio.diversifying_candidate_pool` draws the pool from the broad discovery universe bucket (≈20 names) unioned roster-FIRST (so curated names are never dropped by the cap), capped at `DIVERSIFY_SCAN_CAP` (10); a sector with no discovery bucket falls back to its roster. So a better entry the old 4-name roster omitted (AXP, SPGI, MS…) can now surface. (2) **Quality cross-validation** — the Alerts & Actions ADD card joins each candidate to the SAME composite/signal/R:R the Analysis page produces (`annotate_add_candidates`, fed from cached `_grow_composites` bundles; load_all fallback for un-scored names, R:R via `risk_reward(price, stop, targets["base"])`), gates against `COMPOSITE_BUY` (65), ranks best-first (since 2026-10-23 entry-ready names, composite ≥ `COMPOSITE_BUY` AND R:R ≥ `RR_ENTRY_MIN`, rank first: `rr_readout.rank_add_candidates`), shows the top `DIVERSIFY_DISPLAY_TOP` (3) with a "scanned N · showing best M" caption, and renders a 🎯 banner naming a displayed candidate that clears both the gate and R:R ≥ `RR_ENTRY_MIN` (since 2026-10-23, `rr_readout.redeploy_headline`; otherwise a 🚦 warning names the top passer and why it isn't an entry) or a 🚦 "tilt sound but no name clears the gate" banner. Failing names stay visible-but-demoted ("Below Buy gate") — never silently filtered. Each candidate carries an "▶ Analyze {ticker}" button (sets `_pending_page`/`_analysis_ticker`, same control as the New-Position cards) — the bridge from "good candidate" to the full Analysis scorecard and trade-from-there; the preselect handles untracked names (C/BAC/WFC) via the name_to_ticker merge. | Visa surfaced as a rebalance ADD-to-Financials candidate but never as a new-position pick; the card hid that V scores Buy 65.7 with a 5.9:1 R:R, AND a fixed 4-name roster froze the opportunity set while the market moves. Universe sourcing + quality cross-validation makes the sector-tilt engine and the quality engine give one read, over a live-relevant candidate set (still a curated universe — fully-dynamic any-ticker selection needs a screener API, Phase 5). |
| Persistent last-known-good fundamentals | `load_all` write-throughs good fundamentals to Supabase `fundamentals_cache` (per-ticker jsonb + `fetched_at`); on a live double-miss (sparse yfinance `.info` AND no core metrics from the refill; since 2026-10-27 the FMP refill is profile-only, so core fundamentals come from this cache) it serves that copy when within `FUNDAMENTALS_CACHE_MAX_AGE_DAYS` (7), exposing `fund_source="cache"` + `fund_cache_age_days`. The verdict then renders with an amber "📦 as of N days ago" note instead of withholding; withhold only fires when there's no fresh cache. Decision logic is pure (`fundamentals.resolve_fundamentals` / `count_core_metrics`); I/O is `db.load/save_fundamentals_cache` (degrade to no-ops if the table is absent → live-only, fully back-compatible). | yfinance `.info` is the fragile leg and FMP backfill is quota-capped (250/day); a transient simultaneous miss blacked out a verdict the app had perfectly good fundamentals for minutes earlier. Stale-but-real (bounded + stamped) beats a blackout, and is NOT fabrication (the neutral-50 problem) — it's aged real data with a hard freshness limit. Also cuts FMP quota pressure. (V withheld 2026-06-03.) |
| Act vs Awareness split + "you're done" (calm advisor 2B) | The Brief's defensive (right) column is split by URGENCY, not origin: `decision_bucket.split_defensive(act_today, review_list)` → `{act, aware}` (each item shallow-copied with `_source` so it renders with its origin card template). **🔴 Act Today (decisions only)** = stop_breach / sell_signal / risk / critical_news + TRIM_AND_TIGHTEN / TRIM_TO_TARGET / PROTECTIVE_TRIM. **👁️ Monitoring / Awareness** = macro / WATCH / TIGHTEN_ONLY + anything unrecognised (fail-to-calm). Borderlines are flag-governed: `BUCKET_CRITICAL_NEWS_IS_ACT=True`, `BUCKET_TIGHTEN_ONLY_IS_ACT=False` (user choices). Empty Act bucket → a green "✅ Nothing to act on — you're set for today · monitoring N items" banner (derived; no new persistence). **Stop raises named (since 2026-12-30, sweep #38, owner 2026-12-28):** the Monitoring header reads "1 stop to raise (SPCX), no trade" when the section holds TIGHTEN_ONLY cards (one ticker each, card order) and "No action today" otherwise (it used to read "FYI — no action needed" above an "→ ACT: Raise stop" card); a stop card beside today's Act Today sale of the same name (`under_reduce`) reads "NVDA on the shares kept after today's sale" and the header then drops "no trade". The Today's Actions tile always adds the stop raises ("🟡 4 monitoring, 1 stop to raise (SPCX) · 0 resolved breaches"). With the Act bucket empty and a stop to raise, the Act Today header reads "✅ Act Today — no trade" instead of "you're set", the green banner reads "✅ No trade today — 1 stop to raise (SPCX) below." instead of "Nothing to act on", and 🧾 Summary's green box reads "No trade today — 1 stop to raise (SPCX) on 🏠 Home." instead of "Nothing to act on today — you're clear". The wording is decided in `monitoring_header` (pure). Card bodies (incl. Analyze + Mark-Done) are unchanged closures dispatched by `_source`; each item lands in exactly one bucket so button keys can't collide. | A stream of individually-correct prompts, all in one "Act Today" list, created false urgency / screen-watching (counter to §2B). Isolating genuine same-day decisions from FYI — and saying "you're set" when there's nothing to do — is the core calm-advisor change. |
| Read-only viewer mode | Owner-whitelist, fail-safe: `st.secrets["owner_emails"]` get full access; any other authenticated viewer (private Streamlit deployment) is read-only. Defense-in-depth: (1) hard backstop — `db.set_readonly()` sets a module flag; the 8 user/owner-data write functions in `db.py` no-op when set (`save_fundamentals_cache` stays writable — system cache). (2) UX — 9 mutating controls get `disabled=st.session_state["_readonly"]` + a "👁️ Read-only viewer" banner. The auto `save_recommendations` on Home load is additionally gated by the per-session `st.session_state["_readonly"]` (race-immune; the db process-global alone is concurrency-prone across sessions). Identity via `st.user`/`st.experimental_user`; fails OPEN to full access only when unconfigured or email-undeterminable (bounded by the private allowlist). | Owner wants to give someone read-only access to the *real* portfolio to learn the app. Streamlit's viewer allowlist controls who can OPEN the app, not what they can do inside it — so read-only must be enforced in-app. db.py is the sole write chokepoint (audited), so gating it there is complete; UI disabling is teachable UX on top. |
| Centralized sector resolution (`resolve_sector`) | `portfolio.resolve_sector(ticker, fallback)` is the single source of truth for a ticker's sector bucket: curated `TICKER_SECTORS` first → **the owner-set sector (`owner_sectors.lookup`, F-349, 2026-12-19; a row can never move a curated name, a non-curated label is ignored)** → provider/scanner fallback (translated by `sector_vocab.to_curated` where unambiguous, else raw) → `UNCLASSIFIED_SECTOR`. Used by both `build_portfolio_df` (held) and `_grow_today`'s pick loop, so a mapped name (e.g. SNAP→Consumer Tech) classifies identically as a holding AND as a pick — previously the pick path took the raw scanner sector and showed mapped names as "Other." Fallback is None-safe (a `None`/blank provider sector falls through to "Other", never the literal "None"). `TICKER_SECTORS` expanded with unambiguous large-caps (Financials: BX/BAC/WFC/C/MS/SCHW/BLK; Healthcare: UNH/JNJ/PFE/MRK/TMO/ABT/AMGN/BMY/MDT/DHR). | Two sector maps disagreed (portfolio's `TICKER_SECTORS` vs the scanner's own), so SNAP showed "Other" as a pick despite being mapped — feeding the phantom "Other ≥ cap" suppression. Centralizing also sharpens real concentration detection (fewer holdings hidden in the catch-all). |
| "Other" excluded from sector concentration gate | `risk_advisor.build_risk_advisor_recommendations` computes the top-sector breach over `real_sector_weights` (all sectors except `UNCLASSIFIED_SECTOR`), and excludes "Other" from the redeploy-target list. **`_grow_today`'s own sector-cap gate (`_breached_sectors`) likewise excludes `UNCLASSIFIED_SECTOR`** so new-pick AND add-to-winner suppression never fire a phantom "Other ≥ 35% hard cap" on the catch-all bucket (the SNAP/BX/UNH/DHR case). When `Other ≥ SECTOR_ELEVATED`, it instead emits a LOW-priority `unclassified_holdings` data-hygiene note (names the tickers; never reaches Act Today — only HIGH risk recs do). `TICKER_SECTORS` was also expanded (ESTC/GTLB→AI & Data; PINS/SPOT/DASH/DIS/SNAP→Consumer Tech) to shrink the bucket — originally also CFLT, removed 2026-08-16 when the liveness sweep confirmed it delisted. | ESTC (a software name absent from the curated map) + other unmapped holdings piled into "Other", inflating it to 44.4% and tripping a HIGH "Hard Cap Breach — trim Other / redeploy" Act card. "Other" is a grab-bag, not a correlated sector — the trim/redeploy advice was incoherent. Classification artifacts must not drive trade decisions. |
| Macro pre-event trim defers to existing Act decisions + share/$ reconciliation | **UPDATE (brief-consolidation C3 `35a9f254`, 2026-11-27, MacroTrimDefer, owner Q6 / Q7):** the deferral set is no longer every Act ticker. New gate module `macro_trim_target`: `pick(rows, act_cover, portfolio_value, exclude)` passes a name over only when `act_sell_cover.cover_state(entry, need=its own trim_shares)` is `covered` (an exit or an Act sale of at least as many shares; `act_cover` = `act_sell_cover.sell_cover_summary(act_today, [])`, read after the BriefSkipSizeBlind fold), ranking unchanged; `size_trim` is the old sizing moved verbatim; the why carries `skipped_sentence` for each name skipped ahead of the target and `act_sell_cover.beside_note(state, T, "pre-event trim")` beside a partial / unknown same-name sell; all covered → WATCH with `all_covered_why`. The macro section now runs after the fold block and before U6. The macro Affected list's `_reduced` = `set(act_sell_cover.sell_cover_summary(act, review))`. A `pick` exception gives a Watch ("… couldn't be sized today …"). Earlier text: the macro `PROTECTIVE_TRIM` (`_review_list`, HIGH-impact event 1–3 days out, affected-sector exposure > `MACRO_AFFECTED_TRIM_THRESHOLD_PCT`) picked the weakest affected holding NOT already in `act_today` (`_act_tickers`). If every affected holding already carries its own Act decision, the event downgrades to WATCH instead of a contradictory trim. The displayed trim $ and pp are recomputed from the ROUNDED whole-share count (`$ = shares × price`) so "trim N shares (~$X)" is internally consistent. | AVGO surfaced TWICE in Act Today: a critical-news "hold & tighten" card AND an NFP "trim AVGO" card — opposing asks on one name (the double-surface §2B kills). The news engine owns a name with the more specific same-day signal; the macro trim defers. Also fixed "trim 1 share (~$571)" false precision (dollar target vs rounded shares). Mirrors the `_buy_candidates`/`_grow_today` Act-dedup pattern. **Follow-up:** a final-pass in `_review_list` drops a negative-news WATCH (`watch_kind=="news"`) for any ticker actioned anywhere — including a macro `PROTECTIVE_TRIM` whose target is in `action.trim_ticker` (item `ticker` is None) and runs after the news block. Fixes MSFT showing as an NFP trim (Act) AND a news WATCH (Awareness) once the AVGO fix redirected the trim onto MSFT. Earnings/scheduled WATCHes (distinct catalysts) are preserved. **Broad-event downgrade:** when affected-sector exposure ≥ `MACRO_BROAD_EXPOSURE_PCT` (60%), the event is portfolio-wide (NFP/CPI/Fed hit ~everything) — a bounded single-name trim is immaterial and reads as pre-event churn, so it downgrades to an awareness WATCH ("hold through, mind your stops"). The sized `PROTECTIVE_TRIM` fires only for sector-concentrated events (30% < exposure < 60%) where culling one name actually cuts the exposure. §2B calm posture. |
| Portfolio Tune-up lane (risk-metric trims out of Act Today) | **UPDATE (DeferSizeBlind, 2026-11-26, `882d5e09`):** deferral to an Act Today sell is size-aware. New gate module `act_sell_cover` (`item_covers` / `sell_cover_summary` / `view_sell_cover` / `cover_state` / `cover_note`): each sell = the fewest shares it commits to (`{TICKER: {exit, shares}}`; exit for `stop_breach` / `deterioration_exit`; review `action.trim_shares` on `trim_ticker`; `deterioration_trim.trim_shares` (new producer key, not persisted to `exit_signals`); `sell_signal` its `min_trim.trim_shares`; `risk_off_derisk` always unknown; largest per name). `cover_state`: exit / need 0 / shares ≥ need → covered (defer); smaller → partial; unknown → unknown (both keep the card + `act_cover_note`). `held_trim_owner` dispositions take `(cover map, need)`; `brief_sell_tickers` / `view_sell_tickers` / `act_sell_mention.verified_sells` are the maps' key sets (membership unchanged); `reconcile_tuneup(cards, deferred, view_cover)` re-decides every single-name card (the card's `subject` / `trim_shares`; Risk Advisor's single-name rec carries `trim_shares`). Rebalancer: `act_sell_cover=` kwarg, need = `shares_delta`, partial rows counted + `act_partial_count`. `_SYNTH_SCHEMA_VER` 30. Reqs G-33. Slow-moving Risk-Advisor rec types (`_TUNEUP_RISK_TYPES` = sharpe / beta / volatility / drawdown / tail_risk) are NOT promoted to Act Today by `_act_today` — they're built into a separate `portfolio_tuneup` list (`_portfolio_tuneup`, HIGH+MEDIUM) and rendered in the Brief's right column under "🔧 Portfolio Tune-up · standing quality — not time-sensitive", below Act/Awareness. `sector_concentration` (a structural breach) STAYS in Act. `single_name_concentration` is in `_TUNEUP_RISK_TYPES` too (the list above predates it); since 2026-11-24 (EW C3) it is deferred (dropped, with a caption) when the live post-demotion Act Today view sells its ticker (`held_trim_owner.view_sell_tickers` / `reconcile_tuneup`); the same predicate drives the 🔗 Risk Analysis note and the ⚖️ Rebalancer's deferred rows (EW C4). Since U6b (2026-11-25) every page off Home reads it through ONE gate, `act_sell_mention.verified_sells` (app.py `_verified_act_today_sells`): `_reduce_calls` ready, the session Brief online, `_reduce_calls` FRESH for the current book, the memo's `date` = today ET, and an online view; None = couldn't check (caption, nothing deferred or named), an empty set = checked, nothing sold. 🔗 Risk Analysis, the ⚖️ Rebalancer, 📡 Signals (header tag, "Follow that call first" line, the blue `act_elsewhere` headline instead of the green all-clear) and 🔔 Catalyst Watch (tag + line on the playbook card) all use it; `coord_freshness.SURFACE_KEYS` "aa" / "ra" list `_reduce_calls` ("cw" deliberately not: Catalyst's own EXIT / REDUCE cards are live, and its mention fails closed to a caption). | A Sharpe/beta/vol drag is a 6-month statistical metric, not a same-day decision — it would sit unchanged in "Act Today (decisions only)" for weeks (the lone PINS Sharpe item). §2B: Act Today must mean act *today*; standing quality improvements belong in their own lane you address when rebalancing, not on the clock. |
| A larger same-name Review trim folds into the Act Today sell (BriefSkipSizeBlind, 2026-11-26, Batch 2, specs `docs/plans/brief-skip-size-blind-b1b2-spec.md` / `-b3-spec.md`; `ca125edd`, `702a79b7`) | `_review_list` splits Act reduce tickers into `_full_exit_tickers` (stop_breach, deterioration_exit: Review trims skipped / stop-only, as before) and `_fold_tickers` (`act_trim_fold.PARTIAL_REDUCE_KINDS` = deterioration_trim, sell_signal): sections 1-3 build those names' cards tagged `_fold_subject` (+ `_fold_gap` / `_fold_pnl` / `_fold_label` carriers); a Sell beside a deterioration TRIM tier adds a `deterioration_floor` extra candidate; `act_trim_fold.fold` runs before U6, replaces the tagged lock card by its `_u6_tighten` stop-only form, drops the earnings / weak-large cards and returns `{T: payload}` when the largest candidate sells more than the Act card's own count (`trim_shares`, None for a Sell); `apply_payload` writes `min_trim` (+ `reason_key`) and the directive / why tails onto the Act item (`act_item_for` never picks a premortem card). `act_sell_cover.item_covers(deterioration_trim)` = max(own, `min_trim`). B-C3: `_portfolio_tuneup` no longer filters beta / Sharpe at build (`acted_tickers` removed); the beta card carries `subject` = `beta_levers.trim.ticker` and `trim_shares` (risk_advisor, floored from the share count: `trim_sizing.fraction_trim_shares(shares, 50)`); Home runs `tuneup_cover.reconcile_trim_drivers` after `held_trim_owner.reconcile_tuneup` on the same `view_sell_cover`. `_SYNTH_SCHEMA_VER` 32 -> 33. | A 25% deterioration floor or an unsized Sell hid a larger earnings-week / low-score / profit-lock trim, and any card on a name (even a Watch) silently hid the beta card. Shares are the one scale every trim shares, so the Act card never sells less than any rule asked; the Review list is byte-identical (Opus differential, 384 fixtures). A risk-off trim never covers the beta card (unknown size, owner Q2), so the two now show linked instead of the 2026-08-04 silent drop. Known, accepted: an earnings card dropped under a covering Act sell loses its Trigger / rating line (EarnCardDroppedUnderCover); a name can show an Act sell plus a ceiling and a beta card each with a partial note (ThreeSellAsks); `min_trim` is not persisted to `exit_signals`. |
| A recovered stop breach restores the name's hidden calls (BriefBreachRestore, 2026-11-26, `docs/plans/brief-breach-restore-and-fold.md` Batch 1, spec `docs/plans/brief-breach-restore-batch1-spec.md`) | A `stop_breach` on T makes the main build skip T's other per-name cards (`_act_today` sections 2 / 2.5 / 3 dedup on the breach, consolidation drops T's `risk` card; `_review_list` skips T via `_reduce_tickers` / `_act_sell_tickers` (R4 C6: without the `risk` / premortem kinds)). `build_daily_briefing` now ends with `_breach_alternate_pass`: R = `breach_recovery.breach_tickers(act)`; empty → `{}` and no second call; else `_act_today(..., skip_breach=R)` + `_review_list(..., act_today=act_alt, macro_exclude=R)` and `breach_recovery.alternates_for` keeps T's items (minus `stop_breach`, `premortem_triggered`, `macro`, `risk_off_derisk` and any review item with a `trim_ticker`) as `breach_alternates = {T: {"act", "review"}}`; a raising pass → None (logged). `act_today_view` calls `breach_recovery.augment(brief, resolved tickers)` after its demotion: the resolved breach items are removed, T's alternates appended with `_restored_after_recovery`, the lists re-split and re-demoted; `resolved` kept from the first pass; new view keys `recovery_unchecked` / `restored`. Render: `restored_tag`, `resolved_card_line`, `summary_resolved_caption` (all in `breach_recovery`). `_SYNTH_SCHEMA_VER` 31. | The memo rebuilds only on a NEW breach, so nothing restored what the build skipped: a recovered deterioration-exit or composite-Sell name showed no sell. Rejected: rebuild on recovery (flaps around the stop, rewrites cross-name picks mid-day), recompute at render (two freshnesses, decisions in render code), put the alternates in the raw lists (raw readers would see two sells). Fail directions: no key (legacy) → unchanged; None / malformed → nothing restored + an "other checks couldn't be rebuilt" line; unavailable live gap → the breach stays active. Raw readers (`_reduce_calls`, `exit_signals` capture, `all_flagged_tickers`, ledgers, cron) never see restored items. Known, accepted: restored Act cards append after the main list (no `_KIND_RANK` re-sort); Summary's compact cards carry no restored tag; Brief-time sizes. |
| One Act trim per name in the Brief Review list (U6, 2026-11-24, `docs/plans/brief-one-trim-per-name-u6.md`) | `daily_briefing._review_list`'s sections (approaching-stop profit-lock `TRIM_AND_TIGHTEN`, earnings `TRIM_TO_TARGET`, weak-large `TRIM_TO_TARGET`, macro `PROTECTIVE_TRIM`) don't defer to each other, so one name could carry two Act trims. `brief_trim_merge.one_trim_per_name` runs once before the final news dedup: per subject (`decision_bucket._ticker`, so a macro `trim_ticker` groups with its name) the sized trim with the most `trim_shares` wins (ties: lock, weak-large, earnings, macro), its action dict copied unchanged; the others become `covered_by` WATCH / stop-only TIGHTEN_ONLY cards (a macro loser stands down, no `trim_ticker`). Fail-safe: any unreadable `trim_shares` / unknown kind / missing fact leaves the name untouched; a raising merge keeps the unmerged list. `_u6_*` carrier keys are stripped before the list leaves `_review_list`. | The owner could see two sizes for one name in Act Today (and SNOW's 📅 "sizes nothing … standing work" line beside its 8% Act trim). Shares are the one scale all four trims share; the winner sells max(S), so the merged card never sells less than any card did. Sell sets (`brief_sell_tickers`, `reduce_call_tickers`, `all_flagged_tickers`) are unchanged; `act_today_view.n_active` drops by the duplicates; no history table records Review trims. |
| Fragility gauge | **2026-11-20:** now the third of Today's Brief's three equal-height cards (Tone · Today's Actions · Gauge, F-09a); its beta-vs-Portfolio-Beta explanation is a hover tip. Earlier text: A standing one-line banner on Today's Brief (a promoted full-width section on Home, not a tab) rendered directly under the market-tone banner. Answers: "If a routine −10% market pullback hits, how far does MY book fall?" Pre-emptive *exposure* read, explicitly NOT a forecast. Shows implied book move (e.g. "≈ −26%"), an "~N× the market's move" multiplier (derived from `implied_move ÷ pullback`, so the two numbers tie out), and top-2 most-exposed positions. Severity is calm / caution / fragile, keyed off regression portfolio beta against `PORTFOLIO_BETA_ELEVATED` (1.3) / `_CEILING` (1.4) bands. Pure `stock_analyzer/stress_test.assess_fragility(...)` reusing the `mild_correction` scenario via `run_scenario(..., custom_spy_move=FRAGILITY_PULLBACK_PCT)` and cached portfolio beta from `_port_risk_cache`. Published to `st.session_state["_fragility_cache"]` (set to `None` on failure per coordination pattern §4.0.2, not an empty dict). Withholds *visibly* (muted "exposure read unavailable" note) when beta can't be computed but holdings exist; renders nothing when there are no holdings. | Investors conflate "is my portfolio volatile today" with "will I survive a correction I can't predict." The gauge uncouples the two: beta isolation lets a user see "this is my book's sensitivity to systematic moves" as standing context, independent of today's tone, letting them build conviction whether their sizing is right for market conditions. (Pullback-awareness Phase 1; Phase 2 = reactive email alert, Phase 3 = market-risk dial — both queued.) |
| Health Score — Diversification sub-score uses equity-range rescaling | The Diversification sub-score in `portfolio_health.py` computes `(1 − avg_corr) × 100` directly, not the `(1 − avg_corr) / 2 × 100` formula used by `diversification_score()` in `portfolio.py`. The ÷2 formula is calibrated for the full −1 to +1 correlation range; equity pairwise correlations rarely go negative, so that formula compresses all realistic equity scores into 0–50. The Health Score rescales to the 0–1 equity range so avg_corr 0.0 → 100, 0.5 → 50, 1.0 → 0. Risk Analysis is unaffected — it uses `portfolio.diversification_score()` directly. | Two different score ranges on two portfolio-assessment surfaces would confuse when the same 0.5 correlation produced "50" on Health (clearly midrange) and "25" on Risk Analysis (implies problem). The Health Score's use-case (construction quality feedback) prioritizes a 0–100 scale matching the other four sub-scores; Risk Analysis's use-case is a singular diversification metric (0–50 is fine for that surface). Single-sourcing within each surface preserves both. |
| Add-to-winner post-act cooldown | The add-to-winner generator (`_grow_today` add_positions; the second generator, `_buy_candidates`, was retired 2026-10-15 by F-305) suppress an "ADD — Winning Position" nudge for any name the user added shares to within `ADD_WINNER_COOLDOWN_DAYS` (10). `days_since_last_buy` = age of the NEWEST still-held lot (via `_build_open_lots`, attached to `held_data[ticker]` in app.py alongside `position_age_days`); None (no journal) → no cooldown (calm, not blind). Grow Today surfaces a "🌱 Add Paused — Recently Added (settling)" note (never silent); buy_candidates suppresses inline like its other gates. Legitimate pyramiding resumes after the window. | PATH kept showing "ADD — Winning Position" after the user had already executed the add (held 150 shares) — re-recommending an add the user just made is the screen-watching churn §2B kills. Mirrors the settling-grace lifecycle rule: don't grow (or micromanage) a position you just changed. |
| Signal hysteresis — "steady vs yesterday" (calm advisor 2C) | `signal_hysteresis.apply_hysteresis(today_picks, prior_snapshot)` marks a Grow-Today pick (new_pick / add_winner) whose composite moved ≤ `HYSTERESIS_COMPOSITE_DELTA` (4.0) since its most-recent prior surface AND whose verdict didn't flip → `pick["_hysteresis"]={"stable":True,...}`, rendered as a calm grey "↔ Steady vs yesterday" chip. `prior_snapshot` is built in app.py from `db.load_recommendations` over a 4-day look-back (surfaced_at-desc → first row per ticker = most-recent prior day; handles weekends/holidays). **ANNOTATE-ONLY** — never adds / removes / re-orders / suppresses a pick, so it can't fight the buy gates. Skipped under the AM lock (`_brief_use_lock`) and when `not db.has_db()`; any error is swallowed (cosmetic). | A persistent pick re-surfacing daily reads like a fresh call to re-litigate, nudging the user toward daily re-evaluation (counter to §2B). The chip says "same conviction holding" so continuity looks like continuity. Verdict guard prevents marking a name "steady" when its call actually flipped within the composite noise band. |
| Position lifecycle + settling grace (calm advisor 2A) | `position_lifecycle.classify_position_state(age_days, pnl_pct, gap_to_stop_pct, has_exit_signal)` → exit / at_risk / settling / winning / established (strict precedence — danger beats age; `age_days=None` never yields settling). Position age = oldest still-held lot via `tax_advisor._build_open_lots` (FIFO, split-aware), attached to `held_data[ticker]["position_age_days"]` in app.py. `_review_list` suppresses the approaching-stop tighten when state is "settling" and not critical (complements the Tier-1 profit gate); a lifecycle badge (🌱 Settling / 📈 Winning / ⚠️ At Risk) renders on Review cards. | A freshly-opened position sits 3–8% above its own ATR stop by construction, so routine tighten nudges fired immediately (MSFT). Lifecycle state lets the app respect WHERE a position is before nudging — calm-advisor / §2B. Exits and ≤3%-gap items are never silenced by age (calm, not blind). |
| Profit-aware stop-tightening (anti-churn) | The "Approaching Stop" review (`_review_list`, gap 0–8%) only nudges a still-has-room position (gap 3–8%) to tighten its stop once it has a real gain to protect (P&L ≥ `STOP_TIGHTEN_MIN_GAIN_PCT`, 8%). A freshly-opened/flat position sits 3–8% above its own ATR stop by construction, so it used to trigger an immediate "raise stop to ~break-even" nudge — premature micromanagement that reads as day-trading. CRITICAL-gap (≤3%) positions still surface regardless of P&L. | MSFT: initiated, then same-session "Review Before Close → raise stop to $411.77" on a P&L −0.0% position. Tier-1 of the "make it a calm advisor, not a screen-watching feed" work — enforces the §2B medium-term persona at the signal-cadence level. (Tier-2 backlog: position-lifecycle states, Act-vs-Awareness split, "you're done for today", signal hysteresis.) |
| Stop-breach overrides "add" on Analysis | The Analysis Trade Plan, for a HELD position whose stop is breached (`price ≤ stop` — the same Gap-to-Stop ≤ 0 condition Act Today's SELL uses), suppresses the add-on sizing and renders a red "⛔ Stop breached — exit signal, not an add" banner mirroring the Brief. The Buy composite still renders (it rates the stock); the stop protects the position. (G-18) | ADBE: Act Today showed "SELL — Stop Breached" while Analysis framed the same held position as an "add" with full sizing — protect-capital must override deploy-capital, and the two surfaces must read the same detector so they can't contradict. |
| Macro gate on new picks | `_grow_today` accepts `macro_events` and hard-suppresses new picks in any sector with a HIGH-impact macro event within `MACRO_IMMINENT_DAYS` (3 days). `macro_calendar.affected_sectors(category)` resolves which sectors are in scope. | Phase 2. Opening fresh positions into a known binary catalyst (FOMC, CPI) is the institutional anti-pattern this gate prevents. |
| Macro gate same-day lift | when `_days_until == 0`, `_grow_today` checks if the HIGH event has resolved (ET clock ≥ `ev["time_et"]` OR FRED `released` flag) before suppressing. FOMC is never lifted same-day. Any exception keeps the gate on. | (`daily_briefing._grow_today`, commit `a691c57`) |
| Daily Briefing offline state | When `build_daily_briefing()` raises, the Portfolio page sets `_grow_today_sectors_cache = None` and `_daily_brief_offline = True`. The flag is read where a sell or a book check depends on the Brief (the Act Today view, `stale_withhold.book_state`, the Sell-per-Act-Today button's freshness check). The Watchlist page also showed an offline banner: "Daily Briefing offline — sector-overlap and active-risk-alert gates cannot run." in Phase 2, later "⚠ Today's Brief offline" naming only the sector-overlap caution (the active-HIGH-alert line was deleted in A6 C9a-1, 2026-12-24). That banner and the sector-overlap caution went with F-393 (C4c-0 `ed68cbbe` stopped rendering them; C4d `415167b8` deleted the code, 2026-12-27): the page shows the sizes 🏠 Home's day plan gave, and states no size when Home's list isn't loaded. | Phase 2. Silent gate disable on producer failure was a real risk. |
| Stock Analysis without Portfolio context | The Trade Plan beta-envelope warning depends on `_port_risk_cache`. When the cache is empty (user landed on Stock Analysis without first visiting Portfolio), a prominent "Portfolio context unavailable" info note renders above the Trade Plan. | Phase 2. Don't pretend the gate is active when it isn't. |
| Entry-timing thresholds | **Retired 2026-12-20 with the labels (F-354, F-29).** `quick_research.py` boundaries used `>=` for upper bounds and `<=` for lower bounds (e.g. `move_1d >= 15` triggered "Avoid Chasing"). Previously strict `>` produced unintuitive cliffs where exactly-15% one-day moves slipped past the gate. | Phase 1 H6. Standard TA convention. |
| Decision constants | All threshold values used to gate, suppress, or downgrade a recommendation live in `stock_analyzer/constants.py`. Features import from this module rather than hardcoding values. | Phase 2. Single source of truth; changes here are policy decisions, not code tuning. |
| SELL integrity guard reads the replay source | The Trade Journal SELL guard validates `shares_val` against `db.recalculate_from_trades()` — the same trade-replay the drift detector uses — NOT the `holdings_df` cache. A SELL exceeding accountable shares is blocked unless overridden. | A guard that read a different source than the detector silently disagreed: after a rebaseline, `holdings_df` had enough COIN shares so two 5-share SELLs both passed, while the replay had only one covering BUY → unmatched SELL → drift. An input guard must read the same book as the detector that flags the violation. (Commit e95ab2d.) |
| Double-submit dedupe (price-excluded signature) | An identical `(ticker, action, shares)` submit within 15 s is rejected. Price is deliberately excluded from the signature. | On a slow page a double-click recorded two trades; the live-prefilled price ticked between reruns, disguising the dup as two "different" trades. Excluding price catches the genuine double-click. (Commit e95ab2d.) |
| Portfolio cache refresh after trade write | `_refresh_portfolio_cache_after_trade(h_df)` (app.py:1788) refreshes `_port_df_enriched`, `_last_port_df`, `_portfolio_value` and related caches after every trade-write operation (Trade Journal BUY/SELL/confirm, delete-trade rebuild, drift-fix button, CSV/paste imports). Uses delta-only load: reuses cached tickers, parallel-loads only new holdings. Wrapped in try/except; silently no-ops on failure, preserving stale-snapshot warning as fallback. | Trades logged without a Home revisit previously showed missing or partial holdings on non-Home pages (brand-new positions missing entirely, same-day multi-buy showing only first entry). Cache now stays in sync across all trade sources. (Commit c1e46aa.) |
| Manual stop override is one-directional | `build_portfolio_df` honours a `manual_stops` entry only when it is ≥ the computed ATR/ratchet stop (tighten, never loosen below the mechanical floor). Overridden rows show 📌 and Stop Type="Manual". Auto-cleared when shares → 0 via `save_holdings` symmetric sweep. | Closes the recommend→act→log loop without letting a user weaken the mechanical safety net. An orphaned stop must never outlive its position. (Action Log Phase A, commits a4ed74b / a4380d4.) |
| Movers flat-day exemption | Discovery movers feed the SAME `_grow_today` New Positions list as curated picks but get their own `MOVER_MAX_PICKS` allowance and are exempt from the flat-day high-conviction suppression and the curated momentum / 1-per-sector rules. They still respect bear-day risk-off, the composite gate, the macro gate, and act-today conflicts. | A composite-Buy stock up ≥5% today IS the clearer direction the flat-day caution waits for — suppressing it defeats the discovery purpose. Deliberate asymmetry; do not "fix" by applying uniform tone-gating. (Commits 67b0dab / e4793ff.) **Label accuracy (2026-07-14):** mover header chips display "Breakout today" as the context phrase rather than the scanner momentum score, which did not gate the mover (entry via day-change breakout bypasses the momentum bar) and does not appear in Analysis Deep Dive. `reconcile_signals()` gains `is_mover: bool = False`; when `True`, `mom_str = "Breakout today"`. |
| Act Today per-ticker consolidation | **UPDATE (brief-consolidation C1 `062caa77`, 2026-11-28, SectorCapCardMerged; owner Q1 reversed F-22a):** a `risk` item groups only with other `risk` items on its ticker (merged "RISK — N flags on T") and is its own card beside the ticker's non-risk card; non-risk items consolidate as before (a mechanical exit wins) and never carry `risk_flags`. The only HIGH risk card reaching Act Today is the sector Hard Cap card, whose ticker is an attribution, so the old "don't trim what you're exiting" rule dropped the sector trim plan. `decision_bucket._reconcile_act` leaves the risk card out of the reduce set; `breach_recovery._EXCLUDED_ACT_KINDS` includes `risk`; `risk_advisor` adds `sector_members` to the sector rec and the Brief copies `sector` / `sector_members` / `trim_excluded_recent` onto the flag; `sector_cap_cover` (C1b) nets a member Act Today exits in full out of the card's trim target. Before: `_consolidate_act_today` suppressed a risk-trim card when a mechanical exit (stop_breach / sell_signal) existed for the same ticker, and merged multiple risk flags on one ticker into a single card. | You don't trim what you're already exiting, and the same ticker appearing in multiple urgent cards (MU appeared twice) reads as noise, not signal. (Commit 0fd66db.) |
| One risk → one surface (dimension-scoped dedup) | Each risk surfaces ONCE on its highest-priority surface. `_review_list` receives `act_today` and suppresses its negative-news WATCH for any ticker already carrying an ACTIONABLE card — in Act Today, OR a stop/trim ACT in the Review blocks above it (a news WATCH whose only escalation is "tighten stop" is redundant when the stop is already being raised). Dedup is by risk DIMENSION, not by ticker: AVGO still shows two Review cards (earnings WATCH + stop-raise ACT) — earnings is `type:"WATCH"` so it neither suppresses nor is suppressed; genuinely different actions coexist. | DELL appeared as a Critical-News ACT in Act Today AND a "no action" WATCH in Review; NVDA had a raise-stop ACT AND a news WATCH in Review — same risk, redundant/contradictory directives. The Brief is a quick-glance action list, not a scavenger hunt; but blindly deduping by ticker would hide genuinely distinct actions, so the line is "same risk, or different one?" (Commits 02ed2da / next.) |
| Two-column offense/defense Brief | The Brief renders left = Grow Today (deploy capital; since F-305 the only buy lane — More Buy Candidates was retired 2026-10-15), right = Act Today + Review Before Close (protect capital). Streamlit reusable column containers (`with col:`) are re-entered to append each section into its column regardless of execution order. | A single-column stack buried the protective items below a long offense list; the offense/defense split mirrors how a PM actually reads the morning. Section chips must stay within their column. (Commits fb7b56c / aec735a.) |
| Finnhub-primary live prices (per data type) | Live prices use `DATA_LIVE_PRICE_ORDER` (Finnhub→yfinance); history/bundle/indices use `DATA_PROVIDER_ORDER` (yfinance→Finnhub, Finnhub serving no history). FMP left both on 2026-10-27. "Primary" is per-data-type, configurable, not global. | yfinance is free/unquota'd and the only free source for history/bundle, so it stays primary there; Finnhub's free tier serves real-time quotes, so it's primary for the live-price field. yfinance's weakness is availability — failover + real-time primary mitigate it. (Phase 5; commit 319edad.) |
| Price cross-check: prev_close strict / live loose | The cross-check compares the live-price primary against an independent source — `prev_close` within 0.5% (strict) and live price within 3% (loose). A breach → red "Price unverified" banner. | A delayed validator (yfinance ~15-min) legitimately differs from a real-time primary (Finnhub) intraday, so the live check must be loose; but settled `prev_close` must match across sources, so that check is strict and catches splits/wrong-symbol/poison without false positives. (Phase 5b-ii; commit 9ad0ab6.) |
| Bundle failover keeps the analysis alive | When a yfinance `bundle()` hard-fails (rate-limited), the orchestrator fails over to FMP's bundle (validated fundamentals; news/earnings degrade to neutral/None). **Inactive since 2026-10-27:** FMP left `DATA_PROVIDER_ORDER` (its free plan returns 402 on history for non-sample symbols); the last-known-good bundle cache covers a yfinance failure. | Observed live: yfinance went rate-limited while the app stayed functional. Composite scoring no longer goes dark when yfinance throttles. (Phase 3b; commit cc5076b.) |
| Sparse-`.info` fundamentals backfill | When the yfinance bundle is non-empty (history+news present) but `.info` is sparse, `orchestrator.get_bundle` keeps yfinance history+news and backfills fundamentals (+earnings/revisions via light per-field accessors) from FMP. **Since 2026-10-27** the refill walks `DATA_INFO_BACKFILL_ORDER` and is profile-only (sector, market cap, beta, 52-week range; one call), the earnings/revisions backfill no longer reaches FMP, and the Analysis caption reads "ℹ️ Company profile (sector, market cap) via FMP". FMP `.info` is cached per-ticker (`DATA_FMP_INFO_CACHE_TTL_SEC`, 1h) to protect the 250/day free tier. | Plain bundle-failover didn't catch this — the bundle wasn't empty, only `.info` was — so the fundamental score silently collapsed to a neutral 50 and flipped Buy↔Hold on a data hiccup. (Commits a592159 / d90d6ba.) |
| Verdict withheld when fundamentals unavailable | When fundamentals are absent from ALL sources (< `FUNDAMENTALS_GATE_MIN_METRICS` core metrics present after backfill), `load_all` sets `fundamentals_available=False`. The Analysis page then **suppresses the Buy/Hold verdict** and renders a red "Verdict withheld — fundamentals unavailable" note (composite number not shown); `daily_briefing` holds the ticker OUT of `new_picks` (routes to `composite_unavailable`). | `fundamental_score` returns a fabricated neutral 50 when no metrics are scoreable (`max_points==0`), so the composite would emit a confident verdict on data we don't have. This produced the PINS/HUBS contradiction: surfaced as a Brief "new position" (composite snapshot when data was present) but Hold on Analysis (recomputed when `.info` had vanished). Per the "recommend nothing rather than wrongly" posture, withhold instead of guess. (Commit 3a154f4.) |
| Secret reading tolerates TOML mis-nesting | `_util.get_secret` reads a key top-level, then scans one level of `[section]` tables, then env var. A flat key written after a `[section]` header (TOML nests it inside that table) still resolves. | A `FINNHUB_API_KEY` placed below `[fred]` is parsed as `fred.FINNHUB_API_KEY`; the top-level lookup missed it and Finnhub silently reported unconfigured — exactly the silent degradation the app refuses. (Commit 2d3870c.) |
| Multi-source master switch | `DATA_MULTISOURCE_ENABLED` gates the whole layer. False → `data.py` calls yfinance directly, byte-for-byte the pre-provider path. | A one-line, instant rollback to single-source if the layer ever misbehaves, with no other code changes. (Phase 1–5.) |
| Home cold-load: instant live-price snapshot | The per-ticker `_parallel_load_all` blocks ~8–15s on a cold open. Before it, the Home page paints a cheap snapshot (portfolio value + today's held P&L + open P&L + a positions table) from `holdings × fetch_live_prices` — NO history bundle — into an `st.empty()` placeholder; Streamlit streams it to the browser before the blocking load, then it's cleared once the full Command Center is ready. Gated to the first cold load per session (`_home_loaded_once`) so warm reruns (which hit the `load_all` cache) don't flash it. Render-only — no score/gate change; fully exception-guarded. | A cold open showed a blank "Loading…" spinner for 8–15s; the user now sees their book in ~2s while analysis loads below. Chose this (perceived-speed, scores stay LIVE) over serving the cron-warmed `bundle_cache` as fresh — that cache is lossy (no news/earnings), so it would have neutralized the sentiment leg + blinded earnings gates, making scores silently "as of the morning cron". (Part 1 / 1b.) |
| Morning buy-list email (offense alert) | The cron `scan` run (~9:45 ET), after persisting the scan, emails the high-conviction "New Positions to Initiate". `headless_alert_engine.compute_morning_picks` reuses `_build_context` and assembles the SAME inputs the app feeds `build_daily_briefing` (tone via `fetch_market_indices`, per-pick composites via a `load_bundle` loop, news via `curate_news_items`, macro via `build_macro_calendar`), then calls the SAME `build_daily_briefing` — so no gate is looser than Grow Today. The cron keeps only `xref.verdict_reconciled.verdict == "go"` (the exact field behind the green "✅ Go — Composite Confirms" badge) with a composite present; `notify.render_buy_picks_email` renders mobile-actionable cards (entry zone · shares/$ · stop + "act only if still in zone" guard). Dedup `alert_state` row 3 (per-day ticker-set fingerprint), saved only on a successful send; two DST UTC slots (`45 13`/`45 14`) with a post-open gate (ET ≥ 9:30) so the pre-open winter slot is skipped and the redundant summer slot dedups. Silent when nothing clears; inert without `RESEND_API_KEY`. | The offense counterpart to the protective ("defense") email — lets the user act on the day's gated setups from mobile during a meeting. Reuses the same Resend pipeline + headless engine. The macro calendar is passed (not `[]`) specifically so the email can't surface a buy the app would suppress on a binary-catalyst day (Opus review caught the `macro_events=[]` gap). |
| Watchlist "Ready to Enter" email (F-265, 2026-09-10) | **Since 2026-12-05 (BuyWindowSplit 1c) the separate send is retired:** `cron_runner._run_scan` renders ONE `notify.render_daily_action_email` with a 📋 WATCHLIST section (`notify._watchlist_card_html`, factored out of `render_watchlist_entries_email`, which keeps no production caller), a Still Ready line from `compute_watchlist_entries`' new `still_ready` (None when the prior-day / protective / sold-today lookup failed, on db_unavailable, or when its own build failed (then `watchlist_state` stays "ok" if there are entries: no Still Ready line, the cards still show); [] = checked, none), and the decisions in the new pure gate module `stock_analyzer/morning_email.py` (subject, preview, Still Ready line, `watchlist_state` ok / crashed / db_unavailable / transitions_unchecked, the render-crash box, `new_since`, the fingerprint). The render is wrapped: a crash re-renders the pick alone and fails the lane; the email is sent before `_handle_db_unavailable("watchlist-entries")` on a Watchlist outage. Sent when the top pick OR a newly Ready name exists. The rest of this row describes the capture / announce logic, unchanged. `headless_alert_engine.compute_watchlist_entries` recomputes every watchlist ticker's verdict via the unchanged `watchlist_advisor.build_watchlist_recommendation`, filters to `action == "ENTER_NOW"` (the raw `qualifying` set — held and not-held alike). **Capture vs. announce are deliberately different scopes:** the FULL `qualifying` set is captured as `enter_now` recommendation rows (matching F-264's own capture scope exactly, `already_held` per ticker) so a cron-only day doesn't undercount held tickers in the grading dataset versus an interactive Watchlist visit — but only a narrower `eligible` subset (qualifying minus held tickers, minus today's scanner-Go picks, minus tickers under an active EXIT/TRIM/RISK_OFF protective call) is ever emailed. Emailed further gated on a **transition-only** cadence: only a ticker newly entering `eligible` versus the prior NYSE trading day's recorded `enter_now` set fires — a persisting name stays silent, a genuine drop-out-then-return re-fires. **Since 2026-12-29 (WatchlistLaneCall):** the prior day's set is the names that day's email called (`watchlist_lane_call.prior_called`: `email_call` in the seen class, an untagged legacy row, or an allocation with the Watchlist source), not every captured row, so a name 🏠 Grow Today held re-fires; an unreadable allocations read degrades to every captured name (lane red, `prior_allocs_unread`), an unreadable prior-rows read still suppresses every entry. Since CaptureBuyUnsizedSeen (2026-12-29) a `buy` tag reads seen only when that day's allocations hold the ticker (any source, released or not), and a Still Ready name is tagged `still_ready` (seen, graded as a call, never an upgrade target), so a name shown as new without a size is new again the next day. When the portfolio-beta leg can't be built headlessly, a qualifying name is still emailed with a disclosed "beta-fit check unavailable this run" note rather than silently withheld or silently included without the caveat. `notify.render_watchlist_entries_email` mirrors the buy-list email's style; card prose routes through the existing escape-then-bold `_email_md_inline` convention. New `alert_state` dedup row (saved only on a real send). | ENTER_NOW was previously discoverable only by manually opening 📋 Watchlist — no email, no Brief mention, no nav badge (unlike 🔔 Catalyst Watch's dynamic badge). This closes that gap using the transition-only cadence the app already applies elsewhere to avoid re-nagging (Thesis erosion jump-gating, the Structural Alert banner's "newly-formed since last scan" framing) rather than `new_pick`'s own no-dedup daily re-surfacing — a watchlist name is one the owner personally curated and is already choosing whether to act on, so a persisting call is a decision already made, not new information. The exclusions are the coordination: a scanner-Go ticker and a protective-call ticker are each already being surfaced/handled by a different existing channel, so this email would otherwise silently double-announce or contradict them. Design: two `planner` passes (base grading feature, then this surfacing feature); Opus reviewer SHIP, 0 blocking on both. |
| Today's P&L — held mark vs Tier B day P&L | The header "Today's P&L" metric has two modes. **DEFAULT (held mark):** `Σ(live − prev_close) × shares` over currently-held, priced positions — a mark-to-market of held names vs prior close, labelled "Today's P&L (held)"; excludes realized P&L from today's trades and marks same-day buys from prior close, so diverges from broker on active-trading days (fail-loud "covers N of M positions" caption when any held name doesn't price). **TIER B (true positions day-P&L)** activates when a prior-close snapshot baseline exists AND every held name prices: pure `stock_analyzer/daily_pnl.compute_positions_day_pnl` computes broker-style equity-delta `Σ(current×shares) − Σ(baseline_close×baseline_shares) + (today's sell proceeds − buy cost)`. Because baseline is PRIOR CLOSE (not cost basis), each term measures day-move only — a name sold today contributes (sell−prior_close)×qty (realized DAY portion, not full holding-period `realized_pnl`), a same-day buy contributes (current−fill)×qty. Labelled "Today's P&L" when baseline is prior trading day, else "P&L since {date}". Positions scope: excludes cash & external deposits/withdrawals — never claims broker parity. Falls back to held mark when no baseline / any held name unpriced. Flags "orphan" baseline names (no current holding + no recorded trade today = journal gap). The baseline snapshot (`daily_snapshots` table: `snapshot_date, ticker, shares, close_price`) is written opportunistically once per session in post-close window (weekday ET ≥ 16:00) so stored `close_price` is final; Phase-2 cron will make deterministic. | Reconciles the app's day-P&L with the broker's account "Today" for the equity sleeve. The held-only mark diverged badly on active-trading days (e.g. app −0.57% vs Robinhood ~−5% when the day had two buys and a trim). Tier B is the equity-sleeve rung of the P&L-truth ladder; cash/flows + broker-statement reconciliation deferred. |
| Data-outage resilience (3 layers) | When the history/bundle providers (Yahoo; FMP until 2026-10-27; Finnhub serves live-price ONLY) all fail, the heavy `load_all` bundle fails for every held name while the live price strip stays fine — historically this blanked Home with 'Could not load ×N'. Three layers now: (1) HONEST EMPTY-STATE — Home distinguishes 'no holdings' from 'holdings exist but all bundles failed' and shows a fail-loud error naming the holdings + an inline cooldown-gated Retry, never 'enter your holdings'. (2) BURST-TAMING — `_parallel_load_all` runs at `DATA_LOAD_MAX_WORKERS`=2 with a `DATA_LOAD_STAGGER_SEC` stagger so a cold-load fan-out doesn't trip Yahoo's burst throttle (refreshing re-bursts and re-trips it — refreshing is the cause, not the cure). (3) LAST-KNOWN-GOOD CACHE — `load_all` write-throughs each successful bundle to `bundle_cache` and, on total provider failure, serves the aged copy (≤ `BUNDLE_CACHE_MAX_AGE_DAYS`) with a `stale_as_of` tag + a Home staleness banner; news/earnings degrade to empty in that mode; cache I/O is wrapped so it can never break the success path; the stale result is intentionally TTL-cached (~30 min). | The 2026-06-10 pre-open incident: Yahoo throttled a 4-worker cold-load fan-out of 10 holdings, FMP couldn't cover, all bundles failed → blank portfolio, while Finnhub quotes still showed. Layers (1)-(3) make a recurrence honest, less frequent, and non-fatal (portfolio still renders on aged data). |
| Recommendations History — SPY-relative alpha measurement | Each surfaced rec (Buy/Hold/Sell) carries `alpha_pct = outcome_pct − spy_return_pct`, measuring the rec's performance relative to the S&P 500 over the rec_date → today window. Alpha is None for acted SELLs (realized P&L spans an unknown holding period that can't be fairly benchmarked to a single calendar window). Regime-adjusted read: a down-tape loss that still beat SPY shows positive alpha. SPY series sourced from cached `fetch_spy("6mo")`. | Outcome scoring conflates directional regime noise with signal quality — a down year where a rec loses 5% while SPY loses 15% is a win. Alpha isolates signal from regime by asking "did we beat the benchmark?" (Commit eeb2740.) |
| Recommendations History — maturity window and outcome aggregation | Recs younger than `REC_SCORE_MIN_DAYS` (5 calendar days) are flagged `outcome_maturing` and shown in the detail table with a ⏳ label but EXCLUDED from outcome aggregates (avg outcome / alpha / best / worst). Action rate counts all recs (acting is known the day the rec surfaces). Rationale: one session of price wiggle is not a meaningful outcome. Scoring begins on day 5. | Phase-5 measurement hardening — recs must age before grading them. (Commit eeb2740.) |
| Recommendations History — by-verdict rollup | `by_verdict()` segments the Recommendations History scorecard into Confirmed / Conflicted / Caution / Mixed / Unverified / Other, presenting recs in verdict-bucket order (best→worst signal quality). This is the engine-quality view: judges the app's actual recommendations (Confirmed) apart from the awareness feed it deliberately surfaces but steers the user away from (Conflicted / Caution). Aggregates action rate, outcome metrics, and alpha per bucket so quality gradation is visible. | A single "overall" scorecard obscures the difference between an engine in the top tier and an awareness feed — both contribute to "action rate" but belong to different confidence levels. Segmentation shows which features are working. (Commit eeb2740.) |
| Recommendations History default rec-type filter | The 📊 Recommendations History page loads with a default multiselect of `new_pick` + `add_winner` only — excluding `buy_candidate` (the More-Buy-Candidates awareness feed). `buy_candidate` names did not clear the `COMPOSITE_BUY` gate and were never a recommendation to act on; including them in the default view inflated "Missed" counts with names the engine correctly flagged to skip. `buy_candidate` remains available in the multiselect for traceability when the user explicitly selects it. | Analytical integrity: the default view now matches the F-161 missed-opportunity scope (`new_pick` only). Consistent with `distinct_missed`'s default `rec_types=("new_pick",)` — the scorecard and the detail table agree on what counts as a miss. (Commit 587fe3d.) |
| NaN-Close bar hygiene (live path) | `stock_analyzer/technicals.py` `compute_indicators` strips `df = df[df["Close"].notna()]` before computing any indicators, removing bars with missing Close prices from the technical analysis frame. `app.py` `load_all` derives `price` from the last non-NaN close (defense in depth); a stray NaN becomes `None`, routed to the existing "N/A" / withheld render path instead of "$nan". The filter mirrors the notna() guard already on the cached path (`db.load_bundle_cache`), so live and cached history enforce the identical invariant: "no Close → not a bar." No-op on healthy data (raw OHLC has no NaN-Close rows) → zero verdict/score drift on the everyday path. | 2026-06-19 (live history on market holiday): Yahoo degraded, trailing bar carried NaN Close. NaN is truthy in Python, so `price = float(df["Close"].iloc[-1])` (a NaN) sailed past every `if price:` guard and sprayed "$nan" through Analysis Trade Plan (Price, Entry Zone, Stop Loss, R:R, Price-Scenario bars). The same NaN bar NaN-poisoned RSI/SMA/MACD/Bollinger indicators, distorting the Technical leg of the verdict. Closed at the data boundary so the whole class is fixed, not one surface; mirrors the "honest N/A over fabricated output" posture. No decision threshold or gate constant changed — pure data hygiene. (Commit 09fcc3d.) |
| Bundle cache — NaN safeguards | `db.load_bundle_cache` drops any bar with a NaN Close before returning the history DataFrame. A trailing partial bar serializes to null in JSON and round-trips back as NaN, so the cached last close (→ `current_price`) becomes NaN. `targets.compute_price_targets` guards against NaN `current_price` via `max(..., default=current_price*1.10)`, so an empty/NaN-price candidate set never crashes. Both guards isolate the resilience cache from the latent NaN bug (unfolds for any stock trading above all projected targets). | 2026-06-10 & 2026-06-19: During Juneteenth (market holiday, blind cache), all 10 holdings showed "Could not load" due to a cached history's trailing placeholder bar. Live prices worked fine. Dual guards (drop NaN bars at load; default= fallback at use) prevent recurrence on cached + live paths; cache I/O is wrapped to never block success. (Commits f4f6ead / 176d36d.) |
| Bundle cache — API health instrumentation | `db.save_bundle_cache` and `db.load_bundle_cache` record events to a new **"bundle_cache"** `api_health` source: `success` = served last-known-good, `empty` = queried but nothing usable (no row / too stale / parse error), `error` = has_db/RLS/parse failure. The Data Health sidebar panel now shows "Bundle cache (last-known-good)" line + an "empty" count. Previously bundle-cache writes were silent (wrapped in `except: pass`), a full blind spot during outages. | Long latency to detect whether the cache is seeding, stale, or broken — no visibility except inference from "Could not load" spam. Instrumented health metrics tie outage symptoms to their root cause and show recovery. (Commits 176d36d / af854a8.) |
| Parallel load errors captured for visibility | `_parallel_load_all` in `app.py` captures each ticker's swallowed exception into `st.session_state["_load_all_errs"]` and the "Could not load {ticker}" warning appends the real reason (e.g. "HTTPError: 429 Too Many Requests"). Previously the error was silently suppressed, leaving users with a blank portfolio and no idea why. Thread exceptions in `ThreadPoolExecutor` are swallowed by the executor; explicit try/except + dict capture makes them visible. | Yahoo throttle-cascade (burst fan-out of requests) blanked Home with no explanation of the actual failure. Visible error messages turn a mystery into actionable context ("check back in 5 min" vs "API key missing"). (Commit af854a8.) |
| Provider circuit-breaker | `orchestrator._providers_for(capability)` returns only capable providers NOT currently in cooldown (`api_health.in_cooldown(source, PROVIDER_RL_COOLDOWN_SEC)`). A provider enters cooldown when the cooldown gate trips (auth_errors ≥ 3, rate_limits ≥ 3, or consecutive_errors ≥ 5) AND its last error is within the window; it auto-recovers when the window elapses. The orchestrator skips cooled providers on `get_bundle`, `_failover_single` (history/bundle/indices/risk-free) so a 429-tripped provider isn't re-called ticker-after-ticker (the FMP quota-exhaustion amplifier). If ALL capable providers are cooled, the orchestrator falls through to the full list and attempts anyway, then the caller's cache fallback catches the failure — never a permanent hard-block. **The live-price path (`_live_price_providers` / `get_live_prices`) is deliberately NOT gated**, so live quotes stay flowing during an outage. `api_health` records per-provider rate-limit and error counts; the Data Health sidebar shows the health status. | Phase 2 (rate-limit-resilience hardening). 2026-06-10 incident: a burst cold-load fan-out (4 workers on 10 holdings) tripped Yahoo, then cold retries exhausted FMP's 250/day quota before the app could fall back to the aged bundle cache — leaving a blank portfolio. The circuit-breaker decouples "I'm actively failing" (skip it, give it time to recover) from "I'm down" (try anyway, cache fallback), preventing quota exhaustion mid-cascade. (Commit d400e7a.) |
| API key redaction in provider errors | `providers/_util.py`'s `http_get_json` catches `requests.HTTPError` and rewrites the exception message through `_redact_url()` (strips `apikey`, `api_key`, `token`, `key` query-string params → `***`) before re-raising. Provider-level exceptions that bubble up to the Streamlit UI or the GitHub Actions log never carry the raw API key, regardless of which surface catches them. | Implements NF-25. FMP REST calls embed `?apikey=...` in the URL; a raw `HTTPError` would expose the key in Streamlit's exception display or the Actions run log. Redacting at the HTTP helper means no call site needs a try/except for key leakage — the protection is structural. (L7, 2026-06-26 audit.) |
| Fine-grained error taxonomy | `providers/_util.py`'s `classify_error()` routes provider exceptions to one of five event types: `auth` (4xx credential or plan-restricted errors), `quota` (429 containing quota-exceeded wording), `rate_limit` (generic transient 429/throttling), `parse` (JSONDecodeError or HTTP 2xx + empty response body), `error` (everything else). The isinstance check on JSONDecodeError runs FIRST so its column-offset message strings don't collide with the numeric HTTP-status checks below it. All three keyed providers (Finnhub, FMP, yfinance) now call `classify_error()` instead of the previous boolean `is_rate_limit()`. `api_health` gains per-event counters: `auth_errors`, `parse_errors`, `quotas`; RED trips on `auth_errors ≥ 1`; YELLOW trips on `quotas ≥ 1`, `parse_errors ≥ 3`, or error-rate > 20%; the cooldown circuit-breaker requires `auth_errors ≥ 3` to trip (matches the `rate_limits` threshold — a single plan-restricted 403 shouldn't silence a provider for 120 s). The Data Health chip shows `quota`/`auth`/`parse` badge counts alongside existing `err`/`RL` counts. | A quota hit (plan-restricted endpoint), a parse failure, and a credential error have distinct recovery paths that the previous bool couldn't distinguish. Finnhub's silent HTTP 200+empty-body rate-limit shape is now correctly routed to `rate_limit` (the empty-body guard in `http_get_json` raises `ValueError("HTTP <status> — empty response body")` before `resp.json()` is called, so the numeric check on the error string matches). (Commit 2b8a778.) |
| FMP daily quota counter | `db.increment_daily_quota("fmp")` fires after each FMP request, successful or not (`FMPProvider._get_json`); a path in `FMP_SKIP_ENDPOINTS` sends no request and doesn't count. `db.get_daily_quota("fmp")` reads today's count from `api_quota_log` (§6.17); `api_health.get_fmp_daily_quota()` caches this read (5-min TTL) so the orchestrator never hits Supabase per-call. When daily count ≥ `FMP_DAILY_SOFT_CAP` (220), `orchestrator._providers_for()` drops FMP from the capable list; falls through to the full list if all providers are suppressed — never a hard-block. The Data Health chip shows **"today: N/250"** with a ⚠️ prefix at or above the soft-cap. **Ships inert until the `api_quota_log` DDL + `increment_api_quota` function are applied** — `get_daily_quota` returns None, the chip field is hidden, and the gate stays open. | Rate-limit-resilience Phase 3: actively count FMP calls so the orchestrator can pause before the 250/day hard limit rather than relying solely on the circuit-breaker to detect a burst exhaustion. The 30-call buffer accommodates requests already in flight when the gate trips. Phase 2 reacts to error signals; Phase 3 reacts to measured usage — they complement rather than replace each other. (Commit 2b8a778.) |
| Finnhub endpoint tagging in errors | `finnhub_provider.py` prefixes every recorded error with the endpoint name and ticker — e.g. `"quote/AAPL: ..."` vs `"news-sentiment/AAPL: ..."` — so the Data Health chip's last-error snippet identifies which Finnhub surface is misbehaving. The empty-response guard in `http_get_json` raises `ValueError("HTTP <status> — empty response body")` before calling `resp.json()`, routing Finnhub's silent HTTP 200+empty rate-limit shape to the `rate_limit` branch of `classify_error()` instead of an opaque JSONDecodeError. | `/quote` (free-tier) and `/stock/news-sentiment` (likely premium-gated on the free plan) have very different recovery paths; a shared generic error message made them indistinguishable. Endpoint tagging converts "Finnhub is red" into "news-sentiment is plan-restricted, quote is fine." (Commit bde02c5.) |
| Finnhub per-symbol plan boundary (`unsupported`) | In `FinnhubProvider.live_prices`, a 403 on a symbol that `_is_plain_us_symbol()` rejects (anything but `^[A-Z]{1,5}(-[A-Z]{1,2})?$`, e.g. `000660.KS`, `SHOP.TO`, `^VIX`) is recorded as the `api_health` event `unsupported`: `calls` and `unsupported` go up and `last_unsupported_msg` is set, but `errors`, `consecutive_errors`, `auth_errors`, `last_error` and the level are untouched, so the cooldown breaker never sees it; `get_health` leaves `unsupported` out of the error-rate denominator and grades a source whose only calls were `unsupported` gray, not green. Data Health shows "N not on plan" (not bold) and Error details a "Not on plan (live prices fall back to the next source)" line. A 401 anywhere, or a 403 on a plain US symbol, still goes through `classify_error()` to `auth` (RED). The orchestrator's gap-fill (`get_live_prices`) is unchanged; `crosscheck_against` / `crosscheck_batch` simply have no Finnhub reading for that symbol. | Finnhub answers a bad key with 401 `Invalid API key` and a symbol its free plan doesn't cover with 403. Before this, one SK Hynix (`000660.KS`) quote on 2026-11-17 turned the whole Data Health panel red as "1 auth" out of 378 calls. Keyed on the symbol, not on whether other calls in the batch succeeded, so the result doesn't depend on ticker order. |
| SPY-fetch dedup | `@st.cache_data(ttl=1800) _cached_spy(period)` wraps `fetch_spy()` (keyed by period: "3mo" / "6mo"). A cold-load of 10 held names calling `compute_all_risk(..., spy_df)` across the portfolio page (risk metrics), Trade Review page (benchmarks), Perf Advisor (6-mo attribution), and Recommendations History (alpha scoring) each independently fetched SPY ~10× per session. The wrapper caches at the app layer (same pattern as `_get_rfr`), so the first caller fetches and the rest hit the cache — reducing the per-session SPY provider load by ~10×. | 2026-06-10 incident context: the cold-load burst was amplified by naive SPY re-fetching on every downstream computation. Dedup prevents the redundant tier-2 surge that cascaded a primary provider's initial 429 into a full quota wipe before the fallback cache could seed. (Commit d400e7a.) |
| SELL two-step confirmation (Trade Journal) | When the Log-a-Trade form is submitted with action=SELL and all validation gates pass, the verified `record` dict is stashed to `st.session_state["_tj_pending_sell"]` and the page reruns — `db.save_trade` is NOT called yet. A confirmation card renders above the Log-a-Trade expander showing ticker, shares, price, and realized P&L, with [✅ Confirm SELL] / [✗ Cancel] buttons. Confirm runs the identical save + holdings-sync path as the original SELL path; Cancel restores `_tj_prefill` so the form reopens populated. BUY submissions skip the intercept entirely. The stash survives tab navigation within the session but is lost on app reboot — the trade was never committed so no data is orphaned. (Commit 7793be2.) | A fat-finger or misread ticker on a SELL creates a false realized-P&L record that distorts the Recommendations History audit trail and requires a manual correction to undo. SELL is the highest-stakes single action in the app; BUY cost is zero extra clicks. The two-step pattern follows the `_pending_page` indirection principle already in the nav layer: buffer in session_state, consume on next run, never mutate the DB in the same render that accepted the input. |
| Stress test — historical scenario expansion | `stress_test.SCENARIOS` now has 9 named scenarios (was 7). Two new scenarios use per-sector overrides via `_SECTOR_SHOCKS`: **2008 GFC** (`id="gfc_2008"`, `spy_move=−57.0%`) — Financials −78%, EV & Auto −75%, Energy −50%, Healthcare −22%; and **Stagflation** (`id="stagflation"`, `spy_move=−18.0%`) — Energy +30%, Defense +12%, AI & Data −30%, Clean Energy −12%. The sector-override path means each holding's projected loss uses the sector-specific drawdown rather than a pure beta-scaled SPY move — preserving the design of the existing 2022 Rate Shock and COVID Crash scenarios. Awareness only; never issues a recommendation or gates an entry. (Commit 3cbd6a6; reqs F-14a.) | The original 7 scenarios lacked any GFC-depth event (the worst credit event in modern history) and had no stagflation (inflation + stagnation) scenario. A portfolio with heavy Financials or long-duration tech looks fine under a −30% bear scenario but catastrophic under GFC or stagflation conditions — the sector-specific overrides expose that asymmetry. |
| Behavioral overtrading detection | `trade_analytics._build_overtrading_stats()` computes the current calendar-month BUY+SELL trade count (excluding SPLIT rows) and compares it to the rolling 12-month average. Returns `{current_month, current_month_count, rolling_avg, multiplier, is_elevated}`. `build_behavioral_insights()` raises a **HIGH** card at multiplier ≥ 2.0× and a **MEDIUM** card at ≥ 1.5×. `build_full_analytics()` now also returns `win_rate` in its dict (it was computed but not included in the returned value in the prior version) and `overtrading_stats`. A colour-coded KPI row (Win Rate / Profit Factor / Trades This Month / Behavioral Alert count) renders inside the 🩺 Positions tab on AI Insights (before the Thesis Reviews section), pointing to Trade Journal. HIGH priority insights are surfaced as `st.warning()` banners; the row only renders when ≥ 5 trades exist. **Relocated 2026-07-22 (commit `6e150a4`)** from a page-level row above the cadence tabs (its original placement at ship time) into the Positions tab — no logic change, indentation only. (Original: commit 3cbd6a6; relocated: commit 6e150a4; reqs F-166/F-167.) | Overtrading is the most common behavioural drag on retail portfolios — it inflates transaction costs and often reflects reactive/emotional decision-making. A rolling average baseline distinguishes "I'm active because the market is moving" from "I'm trading more than my own historical norm." The 2.0×/1.5× thresholds are hardcoded in the logic (not policy constants) because they are calibrated statistical triggers, not investment-policy gates. |
| Rate sensitivity per ticker (TLT-based) | `risk.rate_sensitivity_per_ticker()` builds a per-holding rate sensitivity table for the 🔗 Risk Analysis page, combining two complementary reads: (1) the structural sector score from `macro.RATE_SENSITIVITY` (imported lazily to avoid circular import at module level) and (2) an empirical Pearson correlation of each holding's daily returns vs TLT (`risk.pearson_corr_vs_benchmark()`), requiring ≥ 20 overlapping trading days. TLT falls when long rates rise; a negative TLT correlation = holding drops when rates rise; positive = rate beneficiary. Sorted most-sensitive first (TLT Corr ascending; sector score as fallback). A sector with **no** `RATE_SENSITIVITY` key yields `Sector Score = None` (rendered `—`), never a 0.0 stand-in that would read as a real "structurally rate-neutral" finding; a row with neither a correlation nor a label reports an **Unknown** implication and sorts **last** — unknown is not neutral, so it must not sit mid-table. Reachable for a held ticker with no `TICKER_SECTORS` entry (falls back to the raw provider GICS string) and for the curated labels `RATE_SENSITIVITY` does not yet cover (`Industrials`, `Communications`, `Consumer Staples & Retail`). Fixed 2026-08-16 after a live screenshot showed held NEM/MRVL rendering a fabricated `+0.00`. A weighted-portfolio TLT correlation summary line closes the table. TLT is fetched via `data.fetch_tlt("3mo")` wrapped in `_cached_tlt()` (30-min TTL, same pattern as `_cached_spy()`). **Awareness only — never gates, suppresses, or scores.** (Commit f0b946c; reqs F-87a.) | Duration risk is invisible in a single-ticker view but can dominate a concentrated tech-heavy portfolio during a rate-rising cycle. Combining the structural sector label with empirical correlation gives two complementary reads: the sector score generalizes (it is always available, even for holdings with thin history) while TLT Pearson is data-driven and ticker-specific. A holding in "Semiconductors" might correlate differently to rates than its peer if it has a different cash-flow profile. |
| Engine Trust by Band (Trade Journal) | `recommendations_history.engine_trust_by_band()` groups all enriched recommendation outcomes by composite band: sub-threshold (<65) / BUY (65–74) / Strong BUY (≥75). Excludes `outcome_maturing` rows. For each band: `n_recs`, `n_acted`, `action_rate`, `avg_alpha_acted`, `avg_alpha_passed`, and a plain-English `edge_comment`. Rendered as a collapsed `st.expander` in Trade Journal (lazy compute — no DB query on page load). Wrapped in `try/except` for graceful degradation when history is sparse. Answers: "did you act more often at higher conviction, and did higher conviction deliver higher alpha?" (Commit f0b946c; reqs F-165.) | The engine's conviction is expressed in composite score bands, but the only way to know if that conviction was well-calibrated is to track whether the user acted at the right bands AND whether those bands actually delivered. A flat action rate across all bands signals the engine's gradation is being ignored; a band where acted alpha < passed alpha suggests the user is acting on the wrong signal. |
| Opportunity Cost expander (Trade Journal) | A collapsed `st.expander` ("💸 Opportunity Cost — what you passed on") in Trade Journal computes lazily on open: 90-day window of `new_pick` recs, using `recommendations_history.distinct_missed()` (scope = `rec_types=("new_pick",)`) + `missed_split()` + `compute_outcomes(min_days=5)`. Shows a 4-KPI strip (recs passed / would've won / dodged losers / avg missed return) and a top-5 named ticker list with per-ticker alpha vs SPY. Scope excludes `buy_candidate` (passing on gate-clearing recs is a miss; passing on awareness-feed names is not). No new DB table — reuses `db.load_recommendations()` + existing helpers. Pointer to 📊 Recommendations History for the full chart. (Commit f0b946c; reqs F-164.) | Tracking only the trades you made misses half the picture — what the engine said and you ignored. An opportunity cost view provides accountability for inaction: it distinguishes "I dodged a loser" (good pass) from "I missed a winner" (costly pass), closing the perception gap between signal quality and personal action discipline. The 90-day window keeps the view actionable (recent decisions) without being too narrow to be statistically meaningful. |
| Stress test — historical scenario replay | `stress_test.HISTORICAL_WINDOWS` is a module-level dict mapping scenario IDs to `(start_date, end_date)` string tuples for three real market events: `covid_crash` (2020-02-19 → 2020-03-23), `rate_shock_2022` (2022-01-03 → 2022-10-13), `gfc_2008` (2007-10-09 → 2009-03-09). `fetch_historical_drawdowns(scenario_id, tickers)` fetches per-ticker OHLCV via `yfinance.download(multi_level_index=False)` with a lazy import and computes peak-to-trough as `(min_close − first_close) / first_close × 100`; tickers with fewer than 5 trading days or a non-positive first-day close return `None`. In `app.py`, an "📅 How did your holdings actually perform?" `st.expander` renders for these three scenarios only (checked via `HISTORICAL_WINDOWS.get(scenario_id)`). Loading is button-gated; results cached per-scenario in `st.session_state[f"_hist_stress_{scenario_id}"]`. The comparison table shows **Model Est. (%) / Actual (%) / Δ (Actual−Model)** with green rows (Δ > 5) and red rows (Δ < −5). Custom Scenario and scenarios without a `HISTORICAL_WINDOWS` entry show no expander. Awareness only; never gates or scores. (Commit 0e8dc9f; reqs F-168.) | Model estimates are beta/sector-scaled projections that systematically over- or under-estimate depending on idiosyncratic factors (e.g., a high-beta name that held up during COVID because it benefited from stimulus). Comparing model to actual grounds the user in calibration reality — the model is a risk-exposure tool, not a precise forecast. The three windows cover the most significant portfolio-stress events since 2007 where yfinance has full OHLCV history. |
| Broker history text import (paste-based) | `stock_analyzer/broker_screenshot.py` (pure — no Streamlit or DB imports). The initial Vision-based approach (97590fb) was replaced by a pure-Python regex parser (`parse_robinhood_text()`) in 4e4f46c because Robinhood History screenshots don't include full dates, making year inference unreliable. The paste-based path is more reliable. Parser anchors on `"Individual · [Month Day]"` lines (each Robinhood order is a predictable 4-line block); skips "Canceled" orders; reads company name, order type, shares, and price. Ticker resolution: local `_TICKER_MAP` lookup table (~60 company names) → optional Claude text API fallback for unknowns (lazy `anthropic` import; no API call needed for common names). `_infer_year()` resolves partial dates ("Jul 9" → full date) with prior-year fallback. `find_app_only_in_range()` compares by content key (ticker/action/shares/price — not date-exact). `last_screenshot_sync_date()` reads `trades.notes` for both `"RH screenshot"` and `"RH text import"` tags (backward-compat). Write path unchanged: `st.data_editor` preview → `db.save_trade` + `recalculate_from_trades`. **No auto-deletes ever.** (Commits 97590fb + 4e4f46c; reqs F-87b.) | Robinhood screenshots omit the year from date strings ("Jul 9" not "Jul 9, 2025"), making Vision-based year inference a coin-flip for trades near a year boundary. The History text paste gives the same structured data as a screenshot but in a format the regex can parse deterministically. The local ticker map handles the common case with zero API cost; the Claude text fallback only fires for unknown company names. |
| Home page tab consolidation (11 tabs → 5 + promoted section) | The Home page previously rendered 11 `st.tabs()`: Today's Brief, Evening Debrief, Overview, Performance, P&L Attribution, Alerts & Actions, Risk Analysis, Relative Strength, Sector Rotation, Rankings, AI Brief. Commit 9c1de1f (2026-07-12) promotes Today's Brief to a full-width section rendered before `st.tabs()` — always visible, no longer a tab. Its action badge (`_db_icon`, a 🔴 suffix when Act Today items exist) moved from tab-label to `st.subheader(f"📋 Today's Brief{_db_icon}")`. Five tabs remain: 🌙 Evening Debrief (unchanged, standalone), 📊 Portfolio (= old Overview + Performance + P&L Attribution concatenated), ⚠️ Risk & Alerts (= old Alerts & Actions + Risk Analysis; preserves `n_danger`/`n_warning` badge expression), 📈 Analytics (= old Relative Strength + Sector Rotation + Rankings), 🤖 AI Brief (unchanged, standalone). Pure structure — all tab bodies still execute on every rerun (Streamlit `st.tabs()` execution model unchanged); no recommendation logic, gate, threshold, or scoring changed. | Per 2026-07-12 UX review (finding I1, docs/reviews/2026-07-12-UX-review.md), 11 parallel tabs competed for attention before the user made any decision, at odds with the app's "decides, not informs" operating posture (§2A). Mirrors the 🧠 AI Insights page restructure (commit b8bc336, vertical scroll → status-strip + cadence-tabs). Built via single-source line-slice/reassemble script with pre-verified boundaries, then independent post-hoc content-preservation diff (old vs new, blank/comment-stripped, whitespace-normalized: exactly 10 diff hunks, every one an intentional tab-declaration line — zero unexpected differences across ~17,785 lines). Opus-reviewed SHIP, 0 blocking findings. Reqs F-32/NF-43 updated in the same session to drop stale "tab" framing now that Today's Brief isn't a tab. |
| Nav follow-up — Portfolio Overview extraction + AI Snapshot rename | Live-review of the Home tab consolidation (prior row) surfaced two issues. (1) The Home tab named "📊 Portfolio" collided with the pre-existing PORTFOLIO sidebar nav group (`_NAV_GROUPS`, containing Trade Journal/Trade Review/Recommendations History). Fixed (commit 2a61398) by extracting that tab's content — plus the "📈 Analytics" tab (Relative Strength + Sector Rotation + Rankings) — into a new standalone page `elif page == "🥧 Portfolio Overview":`, added to the PORTFOLIO nav group positioned first. (Page icon later changed from 📊 to 🥧 in the 2026-07-13 UX review to eliminate the icon collision with "📊 Predictive Analytics".) The new page has 2 internal tabs (same names as the old Home tabs) and the same "haven't visited Home this session" empty-state gate Catalyst Watch/Account already use (`_render_portfolio_not_loaded()` + `st.stop()` — the `st.stop()` pattern means the moved content needed zero indentation change). One new cross-page cache was added to Home's preamble, `_risk_advisor_recs_cache` (full recommendation list), and one existing preamble local (`held_tickers`) was newly published as `_last_held_tickers` so the new page rebinds Home's authoritative full holdings list (updated in `CLAUDE.md`'s cache-key list). Home's tab bar shrank from 5 to 3: Evening Debrief, Risk & Alerts, AI Snapshot. (2) The remaining Home tab "🤖 AI Brief" was renamed to "🤖 AI Snapshot" (commit bb508c7) — investigation found zero functional overlap with the standalone "🧠 AI Insights" page (AI Brief: on-demand, session-only, multi-provider Claude/OpenAI/Gemini point-in-time narrative; AI Insights: persisted, Anthropic-only, cadence-driven thesis/debrief/monthly-report/analyst-coverage suite) but a real naming/discoverability risk. Renamed rather than merged (merging would have broken AI Insights' clean single-provider/persisted-artifact design). Session-state cache key `_ai_brief__{provider}__{model}` renamed to `_ai_snapshot__{provider}__{model}`, and mutual cross-reference captions were added on both surfaces. User Guide's "pages at a glance" gained entries for both AI Snapshot and Portfolio Overview. | Both fixes originated from reviewing the live app after prior deploy — information-architecture principle: a Home tab's name/content must not silently collide or overlap with an existing standalone nav destination. Both investigated first (technical dependency analysis via `symtable`-based free-variable tracing, confirming which values were cross-page cached vs Home-preamble-only) before executing. First (structural move) Opus-reviewed; second (label + doc-only rename) judged low-risk. Phase A + B of a 3-phase nav cleanup; **Phase C (splitting "⚠️ Risk & Alerts" into two pages, "🔗 Risk Analysis" and "⚠️ Alerts & Actions", under PORTFOLIO) queued, not yet built.** |
| Nav follow-up Phase C — Risk & Alerts split + Home fully de-tabbed | Commit `a810588` (2026-07-13). Home's "⚠️ Risk & Alerts" tab (itself a Phase-3 merge of two previously-separate tabs) split back into two standalone pages under the PORTFOLIO nav group: "🔗 Risk Analysis" (active alerts, custom price alerts, rebalancing recommendations, diversification advisor moved to "⚠️ Alerts & Actions"; leverage awareness, portfolio risk dashboard, market-risk posture, correlation heatmap, rate sensitivity, risk action plan, stress testing stay in "🔗 Risk Analysis"). Both pages use the same `_render_portfolio_not_loaded()` + `st.stop()` empty-state gate as the Phase-A Portfolio Allocation page. Per user choice, Home's remaining 2 tabs (Evening Debrief, AI Snapshot) were ALSO converted from `st.tabs()` to plain sequential full-width sections — Home no longer calls `st.tabs()` at all, matching how "Today's Brief" already rendered as a promoted section (the reasoning: with only 2 tabs left, the click-to-hide tradeoff tabs exist for barely applied). 8 new session-state cache keys added to Home's preamble: `_alert_list_cache`, `_actions_cache`, `_div_recs_cache`, `_corr_df_cache`, `_div_score_cache`, `_avg_corr_cache`, `_risk_pairs_cache`, `_div_label_cache` — these were dependencies without an existing cross-page cache (`_risk_advisor_recs_cache`, needed by Risk Analysis, already existed from Phase A and was reused). Two more keys, `_n_danger_cache`/`_n_warning_cache`, were added after Opus review flagged that the old merged tab's live danger/warning badge had no replacement once the tab became a static nav entry — these now badge the "⚠️ Alerts & Actions" sidebar nav item the same way the existing "🔔 Catalyst Watch" nav badge works (a pre-existing pattern, reused not invented). One dead-code removal: Rate Sensitivity's "No holdings recorded" empty-state message was deleted after confirming (by reading `stock_analyzer/risk.py`'s `rate_sensitivity_per_ticker()`) that it emits exactly one row per `port_df` row, so the row list can only be empty when `port_df` itself is empty — a condition the new page's own load-gate already precludes by construction, making the branch genuinely unreachable dead code. The `if _rs_rows:` guard itself was left in place (now unconditionally true) rather than de-indenting ~50 lines purely to remove it. `CLAUDE.md`'s own session-state cache-key documentation list was also fully refreshed in this commit — it had drifted stale even before this phase (several real, active cache keys were missing from the documented list, unrelated to this specific change). | Same information-architecture principle driving Phases A/B (a Home tab's content/name should not silently collide, overlap, or lose fidelity relative to standalone nav destinations) — extended here to the "too few tabs left to justify the widget" case. Built via a one-shot slice/reassemble script with pre-verified line-range assertions, dedenting 4 separate content chunks (a first for this specific extraction pattern — Phases A used a different technique, `st.stop()` after the gate, specifically to avoid needing any dedent at all). One dedent-function bug was hit and fixed during the build: a blanket "every non-blank line must start with 4 spaces" check failed on lines inside a multi-line markdown string (table content with no leading whitespace, since Python's indentation rules don't apply to string-literal content) — fixed by leaving such lines untouched rather than raising, since a real Python statement at that nesting depth always has ≥4 spaces (so a 0-indent non-blank line can only be string content). Verified via a targeted byte-for-byte comparison of each moved chunk against a pre-extraction backup, rather than a generic line diff — a generic diff had produced confusing, hard-to-read false-positive-looking output on the Phase-3 extraction due to `difflib`'s `SequenceMatcher` getting confused by large block reordering. Opus-reviewed: SHIP, 0 blocking — the reviewer independently verified free-variable resolution via three separate methods, confirmed indentation uniformity across all 4 moved chunks, confirmed all cache keys publish on both the cache-hit and cache-miss branches (including exception-path fallback values), and independently re-read `risk.py` to confirm the dead-code claim rather than trusting the stated reasoning. |
| UX review remediation — 2026-07-13 (3 passes + terminology fix, commits `0b7417c` / `5f2a62b` / `76e61d5` / `e1d7b2a`) | Structured audit (`docs/reviews/2026-07-13-UX-review.md`). **Pass 1 — critical issues + quick wins:** (C1) Portfolio Overview page icon changed from 📊 to 🥧 everywhere (nav, dispatch `elif page == "🥧 Portfolio Overview":`, internal tab, User Guide) to eliminate icon collision with "📊 Predictive Analytics". (C1/I5) Predictive Analytics moved from PORTFOLIO nav group to RESEARCH group — it is a backward-looking calibration tool, not a portfolio-action surface. (C2) Rate Sensitivity table caption: `macro.RATE_SENSITIVITY` Python attribute reference removed and replaced with plain-language description. (C3) Analysis verdict formula: abbreviated pillar names expanded — "BQ" → "Business Quality", "Val" → "Valuation" (Business Quality carries 35%; abbreviation risk too high on a primary decision surface). (C4) Alpha Attribution removed from `st.tabs()` (it was a "coming soon" dead-end equal-weight alongside 4 live tabs); moved to a collapsed `st.expander` below the 4 live tabs. Page caption and spinners updated. Bear-mode Grow Today empty state: exit-condition hint added pointing to 🌐 Macro. Analysis Scorecard column header: "Score" → "Composite Score". Today's Actions chip: "to tune up" → "to maintain". Beta expander: backtick-formatted constant names replaced with plain-English labels. **Pass 2 — improvements + consistency:** (I1) Alerts & Actions Custom Price Alerts: store initialization and trigger-check moved outside the expander; config form (input fields, save button) wrapped in a collapsed `st.expander` — it is a setup surface not an action surface, and was blocking access to Rebalancing Recommendations. Fired alerts render above the expander. (I6) Analysis page: for single-ticker analysis, a verdict banner (label + score + rationale) now renders above the Summary Scorecard. "Suggested Action" → "Recommended Action" in rebalancing cards. "Recommendation" → "Recommended Action" in Risk Analysis advisor cards. "awareness-only" → "awareness only" (no hyphen) in 4 user-facing copy locations. **Pass 3 — heading style + score labels:** Risk Analysis four first-level `st.markdown("### ...")` headings promoted to `st.subheader()` (Portfolio Risk Dashboard, Rate Sensitivity, Risk Action Plan, Stress Testing). Alerts & Actions Diversification Advisor sub-section headings same. Add-to-winner cards: "Score" → "Momentum" (it is `port_df["Score"]`, the single-factor scanner score, not the composite). **Terminology fix (commit `e1d7b2a`):** 4 remaining user-facing occurrences of "Daily Brief" / "Daily Briefing" replaced with "Today's Brief" — the Watchlist offline banner, Risk Analysis posture warning, news-suppression explanation, and trim-log notes field. Code identifiers (`daily_briefing.py`, `_daily_brief_offline`, etc.) unchanged. The remaining open consistency items (alert severity vocabulary, signal/recommendation/pick, position/holding) were audited on 2026-07-14 and closed as intentional: each term pair describes genuinely distinct concepts in different contexts, not random synonym variation. | UX audit sourced from `docs/reviews/2026-07-13-UX-review.md` (a structured daily-retail-investor perspective). Principles applied: (1) icon recognition is a primary navigation mode on dense dashboards — duplicate icons eliminate that affordance; (2) a backward-looking calibration tool belongs in a research group, not alongside portfolio-action surfaces; (3) a "coming soon" tab occupying equal visual weight as 4 live tabs misleads the user at page load; (4) config surfaces should not block action surfaces on scroll; (5) heading style consistency reduces cognitive friction when navigating between pages; (6) label vocabulary should match the data: "Momentum" for the scanner score, "Business Quality" for the fundamental pillar, "Composite Score" for the 4-pillar aggregate. |
| Earnings Playbook Phases 1+2 — CNBC enrichment, Finnhub auto-fetch, F-1 checkpoint | Commits `7d09857`→`cf6cc19` (2026-07-13). **Phase 1 (F-174):** `earnings_intel.extract_playbook()` (Sonnet 4.6) extracts CNBC-sourced `beat_rate_pct`/`recent_reaction_direction`/`consensus_growth_pct`/`what_to_watch_cnbc` per stock from a pasted preview article, saved to `earnings_context` (§6.18). `earnings_advisor._recommend()` gains two REDUCE conditions gated on this context (poor beat history + weak composite; bearish reaction + composite below `EARNINGS_BEARISH_REACTION_COMPOSITE_GATE`) and a HOLD_OR_ADD narrative annotation — all evaluated strictly after the function's pre-existing EXIT check, so CNBC data can never override an EXIT. **Phase 2a (F-175):** the original paste-based post-earnings design was replaced same-day with a Finnhub-native auto-fetch (`earnings_intel.fetch_recent_results()`, no LLM) because CNBC does not publish consolidated post-earnings roundups; results save to `earnings_results` (§6.19). **Phase 2b (F-176):** `thesis_advisor.generate_earnings_thesis_update()` offers a suggestion-only INTACT/WEAKENING/BROKEN thesis-status update when a saved thesis meets a recent earnings result, gated to 🧠 AI Insights → Positions; never auto-saves. All three ship inert until their respective DDLs are applied. | `earnings_advisor.py` already had EXIT/REDUCE/MONITOR/HOLD/HOLD_OR_ADD playbook logic (F-11) but no knowledge of historical beat rates or post-earnings reaction patterns, which only exist in curated sources like CNBC Pro. Phase 1 enriches the existing playbook rather than rebuilding it; Phase 2 closes the F-1 thesis-tracking loop so an earnings result can prompt a thesis re-grade without waiting for the weekly cron. The mid-build pivot from paste to Finnhub-fetch for Phase 2a reflects a real UX constraint discovered while building, not a design change of the underlying thesis-checkpoint mechanism. |
| Earnings Playbook Phase 3 — Catalyst Scanner (F-37b) | Commit `0cac9ee` (2026-07-13, same day as Phases 1+2). `earnings_advisor.build_earnings_catalyst_candidates(watchlist_tickers, held_tickers, composites, earnings_context, today, lookahead_days=30)` (pure) returns NON-held watchlist names reporting within `lookahead_days` that pass beat_rate ≥ `EARNINGS_MIN_BEAT_RATE_ENTRY` (70.0) + composite ≥ `COMPOSITE_BUY` (65) + reaction ≠ bearish, ranked beat-rate × composite × reaction. Rendered as the "🎯 Entry Candidates" tab on 🔔 Catalyst Watch (called with `lookahead_days=CATALYST_ENTRY_WINDOW_DAYS` and stating each candidate's call through the buy-call relay since batch 1b C3d, F-391) (its own tab since the I11 restructure, 2026-07-16), reading `db.load_earnings_context_batch()` for the CNBC-sourced beat-rate/reaction; empty state prompts the user to paste via Ideas Inbox → Pre-Earnings. Each candidate has an Analyze bridge. | Documented retroactively on 2026-07-16 — the feature shipped 2026-07-13 but was omitted from requirements/architecture at ship time and mislabeled PARKED in the CLAUDE.md queue + `project_earnings_playbook` memory until a doc-sync audit caught it (the exact drift class `feedback_doc_integrity_zero_hallucination` warns about). No code change in the backfill. |
| New-position data freshness gate (`GROW_TODAY_MAX_FUND_AGE_DAYS`, F-180) | `_grow_today()` in `daily_briefing.py` runs two freshness checks before the existing `fundamentals_available` gate: (1) `stale_as_of is not None` — bundle was served from the Supabase `bundle_cache` fallback (potentially up to `BUNDLE_CACHE_MAX_AGE_DAYS` (5) days old) → routes to `composite_unavailable`; (2) `fund_cache_age_days > GROW_TODAY_MAX_FUND_AGE_DAYS` (2) → same path. Both surface the "Pending Verification" banner with a Refresh button. New constant `GROW_TODAY_MAX_FUND_AGE_DAYS = 2` in `constants.py` (inserted after `BUNDLE_CACHE_MAX_AGE_DAYS`). `_SYNTH_SCHEMA_VER` bumped 1 → 2 to flush warm session caches. The two checks share the existing `composite_unavailable` bucket — no new code path, only new gates that feed the existing suppression. | New-position recommendations carry higher trust expectations than held-position display. INTC incident (2026-07-14): `load_all()` fell back to the Supabase `bundle_cache` (data up to 5 days old, `stale_as_of ≠ None`), producing composite ≥ 65 (Buy). After the 30-min `@st.cache_data` TTL expired, fresh Analysis showed composite 32.1 (Sell) — the app had recommended based on data that was 5 days old. `BUNDLE_CACHE_MAX_AGE_DAYS = 5` is the correct tolerance for HELD-position display (the only thing that fires on those is a display verdict, not a "new position to initiate" call); the new-position gate tightens to 2 days because adding a new position is a capital-deployment decision, not a passive display update. |
| Composite freshness check on _home_synth_cache HIT path (F-181) | On every Home page render where _home_synth_cache is a HIT, the app iterates _grow_composites and re-calls load_all(ticker) for any bundle whose fetched_at is older than 1 800 s. If any were refreshed, build_daily_briefing() is re-run with the fresh composites, and _grow_today_sectors_cache is updated. The snapshot is patched in-place. Falls back to snapshot bundle on load_all() failure. Prior to this fix, the two-TTL mismatch (synthesis: no sub-day TTL; load_all: 30-min @st.cache_data) caused Grow Today cards to show stale composites while Analysis showed fresh data. | Financial risk: stale composites can flip a Sell-signal ticker to a Buy recommendation. Approach keeps the fast HIT path for fresh data (load_all() returns from @st.cache_data at no API cost) while auto-correcting when the cache has expired. |
| Nav rename — Alerts & Actions → Signals & Advice (2-tab split, F-13/F-13a) | Commit `291b0a9` (2026-07-22) renamed the PORTFOLIO nav item `⚠️ Alerts & Actions` → `📡 Signals & Advice` and split the flat page into two `st.tabs()`: **📡 Active Signals** (Active Alerts by category — F-169, Custom Price Alerts — F-170, Rebalancer cards — F-13) and **🧩 Diversification** (Diversification Advisor — F-13a). Same-day polish, all `app.py`-only: `be26c64` replaced full-width alert banners on Active Signals with a 3-column category-card grid; `a89e0c6` removed a duplicate severity icon and fixed bold-ticker markdown rendering; `6b88949` moved the "portfolio well-balanced, no rebalancing needed" success chip to the top of the tab. The rename commit's own message states it updated nav badge logic, the Home "Alerts" metric help text, the rebalance caption, and the User Guide page description + daily-workflow step — verified via `grep -c "Alerts & Actions" app.py` = 0 / `grep -c "Signals & Advice" app.py` = 9 consistent hits. No constants, gates, or scoring logic touched in any of the 4 commits (verified `--stat`, `app.py` only). | The old name collided conceptually with the separate ALERTS sidebar nav group below it (same UX risk class as the Home-tab-name collisions documented in the two "Nav follow-up" rows above). Splitting the flat page into Active Signals / Diversification tabs also gives the "which sector is underweight" question its own focused surface, separate from the reactive alert feed. |
| Behavioral Fingerprint audit relabel — "Data Readiness Audit" → "Signal History Coverage" (F-192) | Commit `b8939eb` (2026-07-22), copy/label only — zero logic change (verified via diff: all edits are string literals — expander title, caption, column headers, a `rec_type`→friendly-label map, warning/success/info prose). The 📊 Predictive Analytics expander (F-192, shipped 2026-07-17) was renamed from "🧬 Behavioral Fingerprint — Data Readiness Audit" to "🧬 Behavioral Fingerprint — Signal History Coverage"; the "one-time audit — not a live feature" caption framing and internal-QA-tooling references (raw `rec_type` tokens, `recommendations` table name, `decision_context.build_snapshot()`, "Concept E") were stripped in favor of plain-English copy and friendly labels ("New Position" / "Add to Winner" / "Buy Candidate"). Same data source (`recommendations_history.summary_stats`/`by_rec_type`, `_pac_enriched`), same computation, same page/location. | Part of the same 2026-07-22 UX audit (`docs/reviews/2026-07-22-UX-review.md`, finding I6) that flagged internal-tooling-style copy leaking into permanent user-facing surfaces — a feature that ships as a one-time audit finding can still end up rendering indefinitely on a live page, so its copy shouldn't read as disposable QA output. |
| Nav reorg — ALERTS renamed SIGNALS; Signals & Advice moved into it (Phase 1 of the Option-A visual refresh) | (2026-07-26) `_NAV_GROUPS`/`_NAV_ACCENT`/`_NAV_ICON` in `app.py` (~lines 1732–1779): the `"ALERTS"` group key/label was renamed to `"SIGNALS"` (all three dict/list keys updated together, since `_grp_key = _grp_label.split()[0]` derives the accent-color/icon lookup key from the group label's first word), and the `📡 Signals & Advice` nav item was moved out of the PORTFOLIO group into the renamed SIGNALS group, ordered first ahead of 🔔 Catalyst Watch and 📅 Economic Calendar. PORTFOLIO drops from 9 items to 8; SIGNALS grows from 2 to 3. Confirmed no other code keys off the literal `"ALERTS"` string, and the page dispatch (`elif page == "📡 Signals & Advice":`) and its nav-badge logic both match on the page-destination string rather than group membership, so neither was affected by the move. Display/nav only — no gate, threshold, or recommendation logic touched. | User-driven IA cleanup: the PORTFOLIO nav group had grown lopsided (9 items vs. 4–5 in every other group), and Signals & Advice's actual job — active portfolio alerts + rebalancing advice — is a closer conceptual fit with Catalyst Watch (forward earnings awareness) and Economic Calendar (macro event awareness) than with the holdings/analytics-heavy rest of PORTFOLIO. "ALERTS" was renamed to "SIGNALS" because it undersold the group once Signals & Advice's mix of live signals + advice joined it, not just calendar-style alerts. |
| Home Holdings table + Act/Review card color unification (Phase 2 of the Option-A visual refresh, F-01) | (2026-07-26) `app.py`, inside `if page == "🏠 Home":`. **(1)** New "💼 Holdings" table rendered after the Act Today/Monitoring/Tune-up cards: iterates `port_df` (Ticker/Shares/Price/Market Value/P&L (%)/Weight (%) — verified columns, `stock_analyzer/portfolio.py:327-350`) and joins each ticker against `st.session_state["_live_prices"]` (the same cache `fetch_live_prices()` already populates for the price strip above) for a per-position Day Δ%; a ticker absent from that cache renders "—", never a fabricated 0.00%. Custom HTML table (not `st.dataframe`) for full control of tabular-nums + per-cell gain/loss color, matching how the rest of Home already renders. Shares and Market Value are masked under privacy mode via the existing `_m()` helper; Price/Day Δ%/Total Δ%/Weight are not (percentages and per-share price were already unmasked elsewhere on Home). **(2)** Introduced five module-scope-in-closure constants (`_HOME_URGENT`/`_HOME_ELEVATED`/`_HOME_CALM`/`_HOME_GAIN`/`_HOME_LOSS`) and repointed every inline hex literal in `_fmt_action()`, `_render_act_card()`, and `_render_review_card()` to them — a mechanical, zero-visual-change refactor except one deliberate fix: `_fmt_action()`'s `TRIM_AND_TIGHTEN` branch previously returned green (`#22c55e`, the app's "gain" color) for its "→ ACT:" label, inconsistent with its sibling `TRIM_TO_TARGET`/`PROTECTIVE_TRIM` (both amber) — recolored to match. Two near-duplicate greys (`#78716c` stone vs `#94a3b8` slate, used in different cards for the same "calm/no action" meaning) were also unified to the slate value already used more widely across Home. No gate, threshold, or recommendation logic touched — border/label color and one new read-only table only. | Closes a real F-01 spec gap surfaced while reviewing Option A mockups: Home never had a persistent table of every position (only the live price-strip cards, which show ticker/price/day-change but no shares/value/weight, and a transient cold-load snapshot that disappears once the page finishes loading) — "no full holdings view on Home" was a genuine, not cosmetic, gap. The color unification was opportunistic — found while tracing the three card renderers to give them a shared palette — rather than a full app-wide WATCH/TRIM/EXIT color system (the other four independent color dicts elsewhere in the app — verdict colors, playbook colors, post-event colors, `lifecycle_badge()` — are untouched; that remains a separate, larger, explicitly out-of-scope effort). |
| New Summary page (MAIN nav group) + shared-helper hoist to true module level (F-204) | (2026-07-26) A first attempt to split Home into "Home" + "Daily Brief" (moving content out of Home) was researched but abandoned once it surfaced real entanglement — Act Today's data and its render functions are entangled with content that would have moved (Grow Today/Monitoring), and Home's preamble (the only place `build_portfolio_df()` runs and populates the session-state caches every other page depends on, confirmed via Explore agent: no other page/startup hook populates `_port_df_enriched`/`_last_held_data`/etc.) would have needed care. Pivoted to a strictly additive design instead: a new `elif page == "🧾 Summary":` page (added to `_NAV_GROUPS`'s MAIN group, `app.py` ~line 1902, right after Home) that reads what Home's preamble already publishes — `_port_df_enriched`, `_live_prices`, `_portfolio_value`, and `_home_synth_cache["bundle"]` (which already includes the raw `_daily_brief` dict, `n_danger`/`n_warning`/`div_score`/`_div_label`/`_rag_label`/`_rag_color`) — rather than duplicating or moving any of Home's own computation. Renders an 8-metric KPI row (Portfolio Value/Alerts/Diversification/RAG from the published cache; Unrealized P&L/Avg Score/Best/Worst cheaply recomputed from `port_df`; Today's P&L uses the simpler held-mark calc, not Home's fuller Tier-B, to avoid a second `daily_snapshots` round-trip), Act Today (same `_daily_brief` + the identical pure `split_defensive()` call Home uses, so recommendations can never diverge between the two pages — rendered via a new, deliberately leaner `_render_simple_action_card()`, not Home's full-featured card with its Analyze button/Exit Red-Team debate/journal context/tax notes), and the Holdings table. Enabled by hoisting `_HOME_URGENT`/`_HOME_ELEVATED`/`_HOME_CALM`/`_HOME_GAIN`/`_HOME_LOSS`, `_fmt_action()`, and the Holdings-table builder (now `_render_holdings_table()`) from Home-local closures (added in the prior row) to true module-level definitions near `_m()` — necessary because Streamlit re-executes the whole script per rerun and only the matching `if`/`elif page ==` branch runs, so a `def` textually inside Home's block simply never executes (name undefined) on any other page's run, regardless of Python's closure/scoping rules. Verified zero behavior change on Home itself: `_render_act_card()`/`_render_review_card()` still resolve the hoisted names via normal module-scope lookup, unchanged otherwise; the Holdings table's inline block was replaced with a call to the extracted function with byte-identical output. | User explicitly asked to avoid touching Home's existing cache/data-load mechanism ("since we have cache mechanism/data loads for the app to function") — this shaped the whole design toward pure addition rather than extraction/split, once the split option's real complexity (shared closures, entangled computation) was surfaced via research rather than assumed away. A static HTML mockup (matching the real sidebar structure, not an illustrative one) was reviewed and approved before any `app.py` change, per the user's request to "analyze & review before we lock down the design." |
| Holdings table removed from Home, same day (F-01 correction) | (2026-07-26, immediately after the prior row) Live review on Home showed the Holdings table now duplicated across two pages once 🧾 Summary shipped. Removed the `_render_holdings_table(port_df)` call and its spacer div from `app.py`'s Home block (right after the Act Today section) — the shared `_render_holdings_table()` function itself is untouched and still used from Summary; Home now shows no persistent holdings table again, same as before this whole Option-A pass started, deliberately. `docs/requirements.md` F-01 rewritten to point to §3.1h (F-204) rather than describe functionality that no longer renders on Home. | Two pages showing the identical table was redundant once Summary existed specifically to be the "at a glance" surface — the Holdings table belongs on exactly one page, and Summary is the more natural home for it (Home's job is the deep Today's Brief content; Summary's job is the quick reference). |
| Summary stopped RENDERING the RAG banner but kept PERSISTING its label (found 2026-10-10, F-295) | The row below records the chip being removed from Summary on 2026-07-26. What was not recorded: `_rag_label` kept flowing from the synth bundle into `portfolio_thesis.compose_thesis` as the `risk_posture` claim, which `db.save_portfolio_thesis` writes as the next week's HELD/SHIFTED baseline. So a label nobody could see on the page was still being graded against a week later. F-295 chunk 2 routes that path through the record-grade `home_risk_synthesis.risk_banner_record_label` instead. | A surface removed from a page is not necessarily removed from the data flow -- grep the variable, not the render block, before assuming a deleted UI killed its consumer. |
| Portfolio Snapshot RAG banner dropped from Summary (F-204 follow-up) | (2026-07-26, same day) Live review flagged the "Action Required"/"Monitor"/"All Clear" chip (Summary's copy of Home's Command Center bar, `_rag_label`/`_rag_color` read from `_home_synth_cache`) sitting directly above an "Act Today — you're set" card — a red banner and a green "nothing to do" card on the same short page reads as a flat contradiction, even though both are individually correct (the RAG label is driven by `n_danger` — danger-level Active Alerts, F-169 — a different signal from the `split_defensive()`-derived Act Today bucket, F-22, and the two can legitimately disagree). Rather than caption around the discrepancy, removed the whole banner block from `app.py`'s Summary page (the `_sm_rag_label`/`_sm_rag_color` reads and their `st.markdown` block); the page's top caption now appends the date (`Data as of {date}`) in place of the banner's position-count/date line, since the Holdings section already shows the count via its own "💼 Holdings (N)" subheader. | User's own read, confirmed on review: the RAG banner duplicated Home's identical bar with no new information, and removing it (rather than explaining the gap) was the cleaner fix for a page whose whole purpose is an at-a-glance, non-contradictory read. Matches the originally-approved Option-A mockup, which never had this banner either — only 4 clean KPI tiles. |
| Summary's Act Today cards corrected to match the approved mockup (F-204 follow-up) | (2026-07-26, same day) `_render_simple_action_card()` (`app.py:976-1008`) had drifted from the approved mockup during the initial build: it rendered as a full-width stacked list with the tier label as inline colored text on the same line as the ticker, not the rounded pill badge + ticker-on-its-own-bold-line + 3-column grid the mockup actually showed. Live review with a real mockup screenshot caught the gap. Fixed the card markup to a pill badge (icon + label, tinted background via `{_color}22` 8-digit hex alpha, matching the mockup's `rgba(...,0.14)` tint) with the ticker in `JetBrains Mono` on its own line below, and changed the Summary page's Act Today loop from a plain `for` stacking one card per row to `st.columns(3)` reused via `_sm_idx % 3` (Streamlit allows writing to the same column object more than once per rerun, so this wraps cleanly past 3 items without extra logic). | The mockup was the actually-approved design artifact; the initial build session simplified further than agreed without flagging it as a deviation. Caught only because the user attached the original mockup screenshot again to ask "would real items look like this" — a reminder to diff new UI against the approved reference image, not just against a verbal description of it. |
| Signals & Advice "Rebalancing Recommendations" renamed "Signal-Driven Actions" (F-13 UI disambiguation) | (2026-07-26) User noticed the section reads as if it duplicates Portfolio Overview's "⚖️ Rebalancing Advisor" (weight-vs-target drift). Confirmed they're unrelated features that only share a name: F-13's Rebalancer (`app.py:8477`, subheader) fires off a ticker's score/signal deterioration (evidence panel + decision checklist per card); Portfolio Overview's Rebalancing tab fires off allocation-% drift from a target weight. Renamed the on-screen subheader "💡 Rebalancing Recommendations" → "💡 Signal-Driven Actions" and the empty-state success chip's wording ("no rebalancing actions needed" → "no signal-driven actions needed", `app.py:8309`); updated the in-app User Guide's Signals & Advice bullet to name both features and point to where each lives. F-13's internal/gate-table name ("Rebalancer" — G-02/G-03/G-09, F-12, OP-05 in `docs/requirements.md`) intentionally left unchanged — only the user-facing copy moved. Text-only change, no logic/gate/threshold touched. | Two features sharing the word "Rebalancing" was the actual source of the user's confusion, not a misplaced feature — moving either feature onto the other's page would have stacked two differently-behaved "Rebalancing" sections on one page, a harder confusion than the original naming collision. A rename was the targeted fix. |
| Home unified alert stack (2026-08-04 UX audit I1) | Home's 4 independently-coded warning banners (Day Shock, Price cross-check disagreement, Stock Split Detected, Structural correlation-cluster alert) rendered at 4 different points in the script with no visual grouping — Structural alert's compute sits ~1700 lines after the other three because it depends on `corr_df` from a synthesis block that only converges later (a pre-existing comment warns that moving the compute earlier would read a stale value). Fixed by reserving 4 `st.empty()` placeholders together, right after `_price_strip(held_tickers)`, in final visual order (`_alert_ph_dayshock`/`_alert_ph_xcheck`/`_alert_ph_split`/`_alert_ph_structural`); each banner's existing render code, unmoved at its original compute position, was wrapped in `with _alert_ph_X.container():` instead of writing directly to the page. Streamlit renders `st.empty()` content at the reserved slot, not the fill-in call site, so all 4 now visually group right after the price strip while every banner's compute timing, caching, and data-dependency ordering is unchanged — only the render target moved. Built via the same line-slice/reassemble-script + independent content-preservation-diff method as the "Home page tab consolidation" row above (5 diff hunks, all intentional insertions, zero unexpected differences across ~27,200 normalized lines). One real bug caught during manual verification and fixed before commit: the script's insert used a uniform 4-space indent for all four `with` headers, but the Price-cross-check block sits one level deeper (nested inside `if held_tickers:`, 8-space) than the other three (page-top-level, 4-space) — the wrong indent would have dedented the `with` out of its guard, risking a `NameError` on an empty portfolio. Opus-reviewed SHIP, 0 blocking (independently re-derived the fix and confirmed no other banner has the same nesting mismatch). Home's 2026-07-13 decision to de-tab Evening Debrief/AI Snapshot back into plain sections (row above) was revisited and explicitly reaffirmed, not reversed — those 2 sections are ~680 lines combined vs. Today's Brief's ~5160, so re-tabbing them wouldn't address the actual scroll-length problem. | Per the 2026-08-04 UX audit (finding I1, `docs/reviews/2026-08-04-UX-review.md`): up to 4 independently-styled banners could stack above the Command Center on one load with no unified treatment. A visual grouping fix, not a data or gate change — all 4 banners remain awareness-only. |
| Partial unique index + ON CONFLICT (F-268 SnapTrade/income CSV upsert gotcha) | `snaptrade_income_events` table's unique constraint was created as a partial index (`WHERE snaptrade_txn_id IS NOT NULL`). PostgreSQL requires `ON CONFLICT (column)` upsert attempts to repeat the exact partial predicate to match; PostgREST's `on_conflict=` parameter does not automatically add the WHERE clause, so every upsert without the predicate throws `there is no unique or exclusion constraint matching the ON CONFLICT specification` and fails silently in the catch handler, producing false "already recorded"/"0 new rows" results. **Fix:** use a full (non-partial) unique index for on-conflict-targetable columns. Safe here because both `snaptrade_income_events` write paths (`db.save_snaptrade_income_events` and the new `db.save_income_events_from_csv`) already filter out NULL-`snaptrade_txn_id` rows before upserting; pre-existing NULL rows (seed data, if any) must be deleted separately. | Partial indexes optimize storage for sparse columns but incur a schema complexity tax: the uniqueness constraint becomes "silent unless the exact SQL recipe is replicated" rather than "use the constraint name". A future schema change to a partial-indexed column carries forward this exact same risk class. When writing a new upsert path for a partial-indexed column, check whether the new path needs to repeat the predicate in its `on_conflict=` clause (test with sample NULL and non-NULL rows both present). |
| `traded_at_time_kind` — what a stored trade time is (RecTime C1, `docs/plans/fill-time-typed.md`) | `trade_time.normalize_traded_at` adds a derived column `traded_at_time_kind` ∈ `"fill"` / `"recorded"` / `"placeholder"` (not stored in the DB), first match wins: **placeholder** = the row was re-anchored by that call (an import-provenance row at exactly 00:00Z whose `fill_time_typed` is not True: since 2026-12-28, TypedFillReanchoredNextDay, a typed time is never re-anchored), OR its ET wall clock is exactly the import anchor (16:00:00.000000, `IMPORTED_TRADE_ANCHOR_ET_HOUR`) and `fill_time_typed` is not True, OR the time is unparseable; **fill** = `fill_time_typed` is True; **recorded** = `fill_time_typed` is False (the stored time is the moment Record was pressed, an upper bound on the fill); a NULL / absent `fill_time_typed` falls back on the value: microsecond ≠ 0 → recorded, microsecond = 0 → fill. It is emitted on the no-provenance fail-closed path too, and if the derivation raises the column is simply absent (readers treat a missing kind as `"fill"`, the status quo). `traded_at_time_known` is unchanged. `sync_timing.after_sync` / `classify_vs_sync` read the kind to say whether a trade is certainly after, certainly at or before, or can't be placed against a broker sync's completion time. As of C3 three consumers read it (C4 adds the drift excuse): Capital vs Margin's late-trade anchor (`adjust_anchor_for_late_trades` adjusts only for `after is True`; unknown rows are reported in `late_trade_unknown_*` and named in an ℹ️ line), the 💰 Account cash caption (`sync_timing.account_cash_sets`: certain tickers + "roughly $N" kept apart from the unknown tickers + "about $X", never summed) and the F-306 budget basis (`daily_budget.trades_after_split` / `budget_basis`: unknown BUY subtracted, unknown SELL not added, additive `lag_uncertain`). `classify_vs_sync` / `row_codes` send every row that is certainly before the sync straight to `before` in one vectorized pass (the per-row work runs only on the rest), identical to the all-rows loop. | A blank-time hand log stores the Record time, and an import or broker-prefill row sits at the 16:00 anchor, so `traded_at_time_known` read True for both and a sync comparison counted a trade the broker snapshot already contained a second time (2026-11-13: #494 BUY 5 MRVL, filled 10:21 ET, saved 14:30 ET, already in the 11:19 ET sync). The value-only fallback rewrites nothing; the reader of each consumer chooses its own protective direction for "can't tell" (C3, C4). |

---

## 11. External API Dependencies

| API | Purpose | Rate Limits | Failure Handling |
|-----|---------|-------------|-----------------|
| Yahoo Finance (yfinance) | History/bundle primary (OHLCV, company info, news, analyst data, earnings); indices; futures; global indices; live-price failover | Informal; 429 responses possible | Retry with linear backoff (3 attempts, 3s base); `api_health` records events; **a hard failure now fails over to FMP** (history/bundle) |
| Finnhub (REST, free) | **Real-time live-price primary**; price cross-check source; **news-sentiment read** (`/stock/news-sentiment` → bullish%/buzz/sector-avg) for the F-74 awareness surfaces, switched off since 2026-10-27 (`FINNHUB_NEWS_SENTIMENT_ENABLED`; non-JSON on every call on the current plan); `stock/earnings` for earnings_intel | 60 calls/min (free) | Per-symbol; rate-limit/error skips that ticker → gap-fill to yfinance; news-sentiment returns `None` on any error (awareness-only, never blocks); `api_health("finnhub")` |
| FMP / Financial Modeling Prep (REST, free, `/stable/`) | Since 2026-10-27: the market-wide earnings calendar (Catalyst Watch) and a one-call `profile` refill on sparse-`.info` days. The free plan serves price / history / fundamentals / earnings / grades only for sample symbols (402 "Premium Query Parameter" for CRWD / VOO), so FMP left both provider orders; `news/stock` is endpoint-restricted | 250 calls/day (free) | Calendar on Catalyst Watch loads; profile refill only on a sparse day; key redacted from logged errors; `api_health("fmp")` |
| Supabase REST API | Holdings, watchlist, trades, manual_stops CRUD | Generous free tier | Connection errors surface as UI warnings |
| Anthropic / OpenAI / Google | AI Snapshot generation | Per-account | Errors surfaced in AI Snapshot tab; rest of app unaffected |
| FRED (St. Louis Fed) | Economic-calendar actuals + release-drift dates | 120 req/min (free key) | `api_health("fred")`; macro calendar degrades to static backbone without a key |
| US Treasury / Yahoo `^IRX` | 13-week T-bill rate for risk-free rate | Daily cached | Falls back to 4.5% if unavailable |

No single market-data source is now a hard dependency for prices or the analysis bundle. yfinance has no official SLA, so its calls are wrapped in `_retry()` (transient 429s) and a hard failure falls back to the last-known-good caches (FMP left the failover chains on 2026-10-27); live prices come from Finnhub (real-time) first with gap-fill to yfinance. Keyed providers (Finnhub/FMP/FRED) are skipped silently when their key is absent. The price cross-check (§4.0.4) surfaces source disagreement loudly. Pre-market `fast_info` calls in `premarket.py` are not retried (best-effort).

---

## 12. AI Intelligence Layer

The AI layer is **strictly additive**: every other page, every gate, every protection works identically whether or not the Anthropic API is reachable. A missing key or timeout returns `None`; callers render a graceful banner and move on.

### 12.1 Architecture overview

```mermaid
flowchart LR
    subgraph ENGINE["① Rules Engine  (always runs)"]
        direction TB
        SRC[("Market data\n& portfolio")]
        SCORE["Scoring · Gates\nRecommendations"]
        SRC --> SCORE
    end

    PACK["② Evidence package\nPython pre-computes:\nP&L · alpha · signals\nnews · technicals"]

    subgraph LLM_LAYER["③ AI Intelligence Layer  (additive)"]
        direction TB
        CLAUDE(["Claude AI\nmodel per role\n(⚙️ App Settings)"])
        F1["F-1 Thesis Review  ·  INTACT / WEAKENING / BROKEN"]
        F5["F-5 Thesis Draft  ·  editable BUY-time draft"]
        F3["F-3 Weekly Debrief  ·  4-section narrative"]
        F4["F-4 Monthly Report  ·  entry quality + signal discipline"]
        PM["Pre-market Stance  ·  Defensive / Neutral / Constructive"]
        CLAUDE --> F1 & F5 & F3 & F4 & PM
    end

    SCORE -->|"pre-computed\nfacts only"| PACK
    PACK  -->|"one-shot prompt"| CLAUDE

    NOLOOP(["⚠ AI never feeds back\nto the engine.\nApp works without AI."])
    LLM_LAYER -.-> NOLOOP
```

**Key design decisions:**

- **One-shot prompts only.** No multi-turn, no RAG, no tool use. Python assembles a fully structured evidence package; the LLM narrates it.
- **Evidence first, LLM last.** All computation (P&L, alpha, composite scores, band breakdowns) happens in Python before the prompt is constructed. The LLM describes numbers; it never computes them.
- **Thresholds interpolated at call time.** The F-4 system prompt imports `COMPOSITE_BUY` from `constants.py` at invocation, so any policy change propagates to the prompt immediately — no stale hardcoded values.
- **`bundle_evidence()` is the single extractor.** Both F-1 (review) and F-5 (authoring) read evidence through the same shared function (`thesis_advisor.bundle_evidence`), preventing drift between what the reviewer and the drafter see.
- **30-second timeout on all core features** (`LLM_REQUEST_TIMEOUT_SEC` in `constants.py`). Any exception returns `None`.
- **No retries.** Fail fast, show a banner, let the user retry manually.

### 12.2 Feature table

| ID | Feature | File | Model | Trigger | Max output | Result cached |
|----|---------|------|-------|---------|------------|---------------|
| F-1 | Thesis Review | `thesis_advisor.py` | `llm.ROLE_DEEP` (⚙️ App Settings) | On-demand button + Sunday cron | 300 tok | DB `thesis_reviews` |
| F-5 | Thesis Draft | `thesis_advisor.py` | `llm.ROLE_DEEP` (⚙️ App Settings) | On-demand (BUY form) | 300 tok | Editable field only (not auto-saved) |
| F-3 | Weekly Debrief | `debrief_advisor.py` | `llm.ROLE_DEEP` (⚙️ App Settings) | On-demand + Sunday cron | 1500 tok | DB `weekly_debriefs` |
| F-4 | Monthly Report | `intelligence_report.py` | `llm.ROLE_DEEP` (⚙️ App Settings) | On-demand + 1st-Sunday cron | 1000 tok | DB `monthly_reports` (frozen `viz_json`) |
| F-6 | Analyst Coverage extract | `analyst_intel.py` | `llm.ROLE_EXTRACT` (⚙️ App Settings) | On-demand (paste + Extract) | 1500 tok | DB `analyst_coverage` (after editable-preview save) |
| F-174 | Pre-Earnings Playbook extract | `earnings_intel.py` | `llm.ROLE_EXTRACT` (⚙️ App Settings) | On-demand (paste + Extract) | `ANALYST_EXTRACT_MAX_TOKENS` (8000 tok, shared budget) | DB `earnings_context` (after editable-preview save) |
| F-176 | F-1 Earnings Thesis Checkpoint | `thesis_advisor.py` | `llm.ROLE_DEEP` (⚙️ App Settings) | On-demand (Positions tab CTA, gated on a recent `earnings_results` row) | 300 tok | DB `thesis_reviews` |
| F-197 | Multi-Agent Debate — entry (Phase 1) | `debate_agent.py` | `llm.ROLE_FAST` rounds + `llm.ROLE_EXTRACT`-handled judge, all on the resolved fast model (5 sequential calls/run) | On-demand (⚔️ Debate button, Grow Today candidate card) | 200 tok × 4 rounds + 300 tok judge | DB `debate_cache` (`debate_type='entry'`) |
| F-197 | Multi-Agent Debate — exit "Challenge This Exit" (Phase 2, D2) | `debate_agent.py` | `llm.ROLE_FAST` rounds + `llm.ROLE_EXTRACT`-handled judge, all on the resolved fast model (5 sequential calls/run) | On-demand (⚔️ Challenge This Exit button, deterioration TRIM/EXIT card) | 200 tok × 4 rounds + 300 tok judge | DB `debate_cache` (`debate_type='exit'`) |
| F-198 | Structural Scan narrative (Phase 1) | `structural_scanner.py` | `llm.ROLE_FAST` (⚙️ App Settings; 1 call/day) | On-demand ("🧬 Generate structural narrative" button, 🧩 Intelligence tab) | 300 tok | DB `structural_scan_cache` |
| F-199 | Hidden Same-Bet Detector (D1) | `thesis_cluster.py` | `llm.ROLE_FAST` (⚙️ App Settings; 1 call/day) | On-demand ("🧠 Check for hidden shared bets" button, 🧩 Intelligence → 🧬 Structural Scan tab) | 600 tok | DB `thesis_cluster_cache` |
| F-201 | Missed-Opportunity Pattern (O1) | `missed_opportunity.py` | `llm.ROLE_FAST` (⚙️ App Settings; 1 call/day) | On-demand ("🔍 Look for a pattern" button, 📊 Recommendations History → Summary tab) | 600 tok | DB `missed_opportunity_cache` |
| F-202 | Signal Coherence Auditor (D3) | `signal_reconciliation.py` (`classify_composite_direction`), `db.py` (`load_debate_verdicts`) | **None — zero LLM calls** | Live on every render, 🧩 Intelligence → 🧭 Signal Coherence tab | 0 tok | None — no cache table (pure Python join, computed fresh each render) |
| F-203 | Watchlist Resurrection (O4) | `db.py` (`load_watchlist_added_dates`) | **None — zero LLM calls** | Live on every render, 👁️ Watchlist page (highlight over existing cards) | 0 tok | None — no cache table (pure Python predicate, computed fresh each render) |
| F-200 | Regime-Aware Adversarial Scenario (Phase 1) | `regime_stress.py` | `llm.ROLE_FAST` (⚙️ App Settings; 1 call/day) | On-demand ("🎯 Generate regime-aware scenario" button, 🔗 Risk Analysis → 🔥 Stress Testing tab) | 400 tok | DB `regime_scenario_cache` |
| — | Pre-market Stance | `premarket_stance.py` | `llm.ROLE_FAST` (⚙️ App Settings) | Manual refresh button | 500 tok | Session state, keyed by trading date |
| — | AI Monitoring Brief | `app.py` | Sonnet or Haiku (user pick) | Manual button | 700 tok | Session state, keyed by (provider, model) |
| — | VADER rescorer (`rescore_news_items_llm`) | `news_intelligence.py` | `llm.ROLE_FILTER` (code default Haiku 4.5; eval-gated in ⚙️ App Settings) | Home load + Analysis page (automatic, per held ticker set) | Small JSON list | Session, keyed by day + sorted-ticker-set. Suppress-only: can only raise a VADER compound score, never lower; removes false-positive negatives from financial news. temperature=0, 8s timeout, VADER fallback on any failure. Never creates a new Act Today card or flips a buy-candidate verdict. |

### 12.3 Prompt construction pattern

```
DB / session data
  → advisor's build_package() function
  → System prompt  (static role + output format rules)
  → User prompt    (pre-aggregated evidence — 300–1600 tokens)
  → client.messages.create()   [synchronous, no streaming]
  → parse response text → structured dict
  → save to DB (F-1 / F-3 / F-4) or return to UI
```

### 12.4 Token budget (approximate per call)

| Feature | Input tokens | Output tokens | Notes |
|---------|-------------|---------------|-------|
| F-1 Thesis Review | ~600 | ~150 | Technical + fundamentals + 12 headlines |
| F-5 Thesis Draft | ~750 | ~150 | Engine verdict + catalyst + regime added |
| F-3 Weekly Debrief | ~1 000 | ~300 | Portfolio-vs-SPY + contributors + entry recs surfaced (+ conviction tier) + protective WATCH/TRIM/EXIT signals (2026-08-10, `exit_signals`) |
| F-4 Monthly Report | ~1 600 | ~400 | Band/verdict breakdowns; largest prompt |
| Pre-market Stance | ~600 | ~200 | Futures + macro regime + top 5 holdings |

This table's per-feature token figures date from before the role routing; the cost now depends on the model each role resolves to (prices per million tokens, input / output: Sonnet 5.5 $2 / $10, Haiku 5.5 $0.10 / $0.50, Haiku 4.5 $1 / $5 for `filter`, Opus 4.8 $5 / $25 for `extract_strong`). The 2026-11-14 console check put steady-state volume at about 100–150K tokens a day (`docs/plans/llm-model-routing.md`); the old "$1–2 a year" estimate assumed Sonnet 4.6 and Haiku 4.5 and is no longer a measurement. Prompt caching would save ≈15–30% on system-prompt tokens but is not implemented — revisit if call volume grows 10×.

### 12.5 Secrets and graceful degradation

API key resolution order: `st.secrets["anthropic"]["api_key"]` → `ANTHROPIC_API_KEY` env var → GitHub Actions secret (cron path).

| Condition | Effect |
|-----------|--------|
| No API key | "AI drafting unavailable" caption; feature buttons disabled |
| Timeout / API error | Returns `None`; caller shows banner; rest of app unaffected |
| Read-only viewer mode | Thesis-draft button disabled at UI layer |

### 12.6 Cron lanes (Railway Cron Job services)

Since 2026-08-07 the scheduled lanes run as dedicated Railway **Cron Job** services in the
same project as the web service, each running `python cron_runner.py` with its own schedule
and `ALERT_RUN_MODE` (migrated off GitHub Actions, whose `schedule` trigger is best-effort;
`.github/workflows/alerts.yml` is now `workflow_dispatch`-only). Per-service cron
expressions live in the Railway dashboard — see memory `project_cron_railway_migration`.

`cron_runner.main()` resolves the lane from `ALERT_RUN_MODE`, falling back to an ET-hour
inference (`< 12` ⇒ `premarket`, else `eod`) when that variable is unset or unrecognised.
What actually prevents a schedule change from firing the wrong lane is the explicit
`ALERT_RUN_MODE` per service plus each lane's own in-code guard (the weekday and ET-hour
checks in the table above) — the hour-based fallback is the loose path, not the safeguard.
Each lane records a `cron_heartbeat` row (§6.32), graded on 🩺 System Trust; a lane that
reports failure by returning non-zero (rather than raising) still records
`status="failed"`, so a green heartbeat can never mask a failed run.

| Lane | Service | Schedule (UTC) | In-code guard | Features invoked |
|------|---------|----------------|---------------|-----------------|
| `premarket` | `cron-premarket` | `0 12,13 * * *` | trading day + ET hour ≥ `ALERT_EMAIL_HOUR_ET` | Protective exit alerts (F-143) |
| `scan` | `cron-scan` | `45 13,14 * * *` | trading day | Morning buy-list scan |
| `intraday` | `cron-intraday` | `30 15,16 * * 1-5` | trading day + ET hour ≥ `CRON_INTRADAY_START_HOUR_ET` | Intraday pullback entry check |
| `eod` | `cron-eod` | `30 21 * * 1-5` | trading day + ET hour ≥ `ALERT_EOD_HOUR_ET` | EOD snapshot, pullback alert, vol-prediction write + maturation |
| `thesis` | `cron-thesis` | `0 23 * * 0` | Sunday | F-1 thesis review → F-3 weekly debrief → F-4 monthly report (first Sunday) |
| `broker` | `cron-broker` | `15 16,21 * * *` (since 2026-11-01; was `0 16,21 * * *`) | **none** — see below | SnapTrade balance sync, transaction import, broker position snapshot (F-252) |
| `maintenance` | `cron-maintenance` ⚠️ | *not recorded here* | Saturday | Idempotent data backfills (see below); last, sub-job ④ the monthly decision-role check (F-352, §6.54) |

⚠️ **`broker` has NO in-code guard at all** — no trading-day check, no ET-hour
floor. Every other lane self-skips a wrongly-timed fire; this one runs whenever
its cron fires, weekends included (confirmed: it ran Sunday 2026-08-23). So the
comma-list DST pattern used by the other weekday lanes would cause it to run
BOTH slots rather than dedup one, and its schedule cannot be reasoned about from
the code — read the dashboard. **Resolved 2026-08-24:** the live cron expression WAS read from the dashboard —
`0 16,21 * * *` (16:00/21:00 UTC = 12:00/17:00 ET in EDT, 11:00/16:00 ET in EST),
confirmed by two real captures (2026-08-23 17:02 ET, 2026-08-24 12:02 ET). The
old `fire_hours_et=(14, 19)` was never dashboard-verified and matched neither
slot; it is now `(12, 18)` (the broker `_Lane` in `system_health.py`). **Moved 2026-11-01 (owner, U8 of `docs/plans/account-snapshot-repair.md`) to `15 16,21 * * *`** (16:15/21:15 UTC = 12:15/17:15 ET in EDT, 11:15/16:15 ET in EST): at `0 21` the EST evening cash read landed at ~16:02 ET, just past `_valid_snapshot_row`'s 16:00 ET rule, with fills from the last minutes possibly not yet at SnapTrade; it still runs before the EOD lane at 21:30 UTC, and `(12, 18)` still sits past both slots. The 18 rather than a literal
17 is deliberate — this file's lane-table design principle puts the deadline PAST
each lane's fire+write time, and 18 keeps that margin while still exceeding the
EST-equivalent max of 16. The earlier mismatch never produced a wrong health
signal (the deadline check uses only `max(fire_hours_et)`, and 19 already
exceeded both DST maxima) — it was inaccurate documentation, not a live bug.

**The schedule column is a MIRROR of the Railway dashboard, which is the source of truth**
(these services are dashboard-managed, not repo-managed — see the ⚠️ note below). Read the
live expression before changing one; do not edit a service to match this table.

**Why the weekday lanes carry a comma list in the HOUR field.** A single cron expression
cannot hit a fixed ET time across a DST boundary, and Railway has no timezone field. Two UTC
slots cover both seasons and each lane's own ET gate discards the wrong one — `cron-premarket`
runs 08:00 ET / dedups 09:00 in EDT, and self-skips 07:00 (`7 < ALERT_EMAIL_HOUR_ET`) / runs
08:00 in EST. **Expect two container starts per lane per trading morning**, the second logging
a dedup line; this is correct, and restores the pre-migration behaviour. The 2026-08-07
GitHub-Actions migration collapsed each lane to one slot and kept the *winter* expression, so
`premarket`/`scan`/`intraday` ran an hour late for the whole EDT season until 2026-08-23. It
was silent because **every gate is lower-bound-only: the gates can tell you a run was not
early, never that it was late.** `cron-eod` was unaffected and was deliberately left on a
single slot — 21:30 UTC clears `ALERT_EOD_HOUR_ET = 16` in both offsets, because its gate
boundary sits far enough from its schedule that a one-hour shift cannot cross it. Memory
`project_cron_railway_migration`.

⚠️ Railway cron services are **dashboard-managed, not repo-managed**. `cron-maintenance`
must be created manually (`ALERT_RUN_MODE=maintenance`, Saturday schedule, inheriting the
Shared Variables) before this lane ever fires. Until then the code is inert and the lane
reads ⚪ "unknown" on 🩺 System Trust — never red, since a lane with no heartbeat row yet
is not treated as a fault.

The `thesis` / `debrief` / `monthly` AI lanes are inert until `ANTHROPIC_API_KEY` is set.

**`maintenance` lane (added at the 2026-08-15 Railway cutover).** The cutover removed the
only practical shell for one-off maintenance scripts: Railway's Console is *not* the app's
environment (minimal `PATH`, no app dependencies, unset `LD_LIBRARY_PATH` → numpy fails on
`libz.so.1`), and the Streamlit Cloud terminal the backfill scripts were written for is now
a dormant fallback. Rather than depend on a shell, the backfills became a lane:

1. `scripts/backfill_analyst_prices.run_backfill()` — fills `analyst_coverage.price_at_article_date`.
   Self-limiting: only queries NULL rows, so it costs one cheap query once caught up.
2. `scripts/backfill_vol_predictions.run_backfill(skip_existing=True)` — fills historical
   `model_predictions` rows for held tickers. `db.has_backfilled_predictions()` skips
   tickers already done, so a recurring run only works on holdings added since the last
   tick instead of re-fetching 5y of history weekly. That helper returns `None` when the
   check itself can't run (DB offline / pre-DDL), which the caller treats as
   **"unknown → back it up anyway"**: a redundant backfill is cheap-and-safe (see the
   idempotency note) and merely costs provider calls, whereas wrongly skipping leaves a
   permanent hole in the ledger.

**Idempotency, precisely.** The upsert key is `(model_name, model_version, scope, ticker,
made_at)`, and `made_at` is derived from a *rolling* `PREDICTION_BACKFILL_PERIOD` ("5y")
window. So a same-day re-fire or retry fetches an identical window → identical `made_at`
keys → a true upsert with no duplicates. A re-run weeks later against a rolled window
samples *shifted* `as_of` points, which **adds** rows rather than replacing them. The
routine `skip_existing=True` lane path never hits this; only a deliberate manual
`skip_existing=False` redo can.

**Known limitation — the "already done" check is presence-only.** `has_backfilled_predictions`
is satisfied by a single row. If a ticker's first backfill ran against a degraded provider
that returned less than the full period, the thin result still marks it done permanently,
and the lane won't self-heal. Remedy is a manual `run_backfill(skip_existing=False)` for
that ticker. Accepted for now: the failure needs a provider degradation on exactly the
first run for a newly-bought ticker, and the data is measurement-only.

Both jobs are isolated so one's failure can't suppress the other, and a failure fires the
same `_notify_failure` dead-man's-switch email as every other lane. MEASUREMENT-ONLY —
neither job feeds a gate, a recommendation, or the composite score.

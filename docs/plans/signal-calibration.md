# Signal calibration: connect the captured data to forward returns, show it, then calibrate only on evidence

**Status:** **First slice BUILT 2026-12-02: MomentumNoFundamentalsLabel + JournalOffPlanBuy (F-332, `stock_analyzer/pillar_ceiling.py`, display only; owner: U8 default bar = `COMPOSITE_BUY`, no new constant; Journal note only, no pre-select; shipped before decision-consistency Phase 1, owner 2026-12-01). Phases 0–4 as reviewed with the owner 2026-12-01 (memory: build only this pair now; Phase 0 SQL optional; Phase 1 capture the owner's call; Phases 2–4 deferred to ~2027-02-15).** Earlier: DESIGNED 2026-11-30 (planner, Opus 5.5 `claude-opus-5-5`, verified at HEAD `3db0d56b`): **PROCEED WITH CHANGES.** Not built. Next: the owner runs the Phase 0 SQL (`docs/sql/readonly-signal-calibration-p0.sql`) and answers U1–U10 (§9); the lead commits the §7 pre-registration before any readout runs. Origin: owner 2026-11-30 ("connect the dots and calibrate the app to capture the signals / trend and show it up"), after the TSLA review (bug-register rows JournalOffPlanBuy, MomentumNoFundamentalsLabel, HeadlineCountCapped). Lead spot-checked at HEAD: `b69c68c2` retired the Scanner Pick (`buy_candidate`) lane; `db.load_score_history` returns an empty DataFrame on error; `COMPOSITE_HOLD` 44, `GATE_LEDGER_HORIZON_TRADING_DAYS` 30, `GATE_LEDGER_MIN_CALLS` 8, `PREDICTIVE_MIN_BAND_N` 5, `GROW_CANDIDATE_POOL` 12, `NEWS_SEARCH_FETCH_COUNT` 30 as cited.

**Design verdict (planner):** build the capture and the measurement now. No `COMPOSITE_WEIGHTS` change is supportable before ~mid-2027. TSLA's +15% week is a 5-session, one-name result inside a falling market, not evidence; calibrating to catch it would be the short-horizon momentum chasing the Q3 4–7 day holds paid for.

**Planner's changes to the ask:**
1. **No per-pillar lens over `recommendations`.** Every row there already passed composite ≥ `COMPOSITE_BUY`; conditioning on that sum creates spurious negative correlations between the pillars (Berkson's paradox). Per-pillar evidence needs a population not filtered on the composite; Phase 1 creates one.
2. **New lenses use fixed horizons only.** The existing Score Calibration tab grades `alpha_pct` from the rec date to today, so each row has a different window and regimes mix (recommendations_history.py:378-470; caption "Outcome % = price change since the recommendation date" in the app.py Score Calibration tab, ~39416).
3. **The shadow composite is recomputed from captured pillars at read time.** No live shadow table; variants are pre-registered before capture starts, so the out-of-sample clock starts on day one.
4. **Sentiment and analyst-target lead/lag are deferred** (held names only, headline counts capped, Finnhub columns NULL).
5. **New Phase 2a:** a read-only retrospective on the one fully matured control population that already exists, the historical below-bar `buy_candidate` rows.
6. **MomentumNoFundamentalsLabel ships on its own, independent of the evidence.** It explains a decision and must never quote a calibration statistic.

**Corrections to the lead's brief (planner, verified at HEAD):**
- The page is **📊 Predictive Analytics** (app.py:38833-38835), not 🔮.
- `score_history` has a reader: `llm_role_eval` via `db.load_score_history_composites` (db.py:6056-6075). No *decision* reads it.
- `db.load_score_history` returns an empty DataFrame on error (db.py:4875-4902), breaking the offline contract; no lens may build on it.
- `scanner_cache` is one overwritten row, `id=1` (db.py:3180-3206); no history.
- `buy_candidate` was retired 2026-10-15 (F-305, `b69c68c2`); historical rows remain (§2).
- No per-pillar lens exists (no `t_score` / `bq_score` / `val_score` / `s_score` reference in predictive_analytics.py). Entry Timing covers momentum − composite divergence, positive only, on deduped `new_pick` rows (predictive_analytics.py:1070-1088, 1197-1288).

---

## 1. Why, and what the evidence already says

TSLA (lead-verified rows): composite 36.0 on 11-17. Under `COMPOSITE_WEIGHTS` (technical .25, business_quality .35, valuation .30, sentiment .10; constants.py:1110-1115; `COMPOSITE_WEIGHTS_VERSION = 2`, :1117) with bq 32.5 and val 34.1, the ceiling at t = s = 100 is 25 + 11.375 + 10.23 + 10 = **56.6**, below `COMPOSITE_BUY = 65` (constants.py:338). The composite is a plain weighted sum (scoring.py:15-28; bundle_loader.py:399).

Prior evidence the plan respects:
- **A2 (investor-maturity-roadmap.md:360-385), N=239 `new_pick` rows:** within 65–79 the composite does not rank forward alpha ("candidate generator, not a ranker"). A2 said nothing about whether the ≥65 bar itself separates. **That untested question (does the bar reject real signals?) is the one this plan can answer.**
- **Entry regime C2 (entry-regime-check.md §2a):** a per-call gap disappeared per episode, so every lens grades **per episode**.
- **Q3 return review (strategic review 2026-11-15):** 4–7 day holds −$1,489; 8+ day holds +$1,988. requirements.md:172 puts the sweet spot at "weeks–months".

## 2. Populations and selection bias

| Population | Where | Selection | Pillars? | Usable for |
|---|---|---|---|---|
| `recommendations` new_pick / overflow_pick / enter_now / add_winner | db.py:183; `ACTIONABLE_REC_TYPES` excludes overflow (predictive_analytics.py:28) | Composite ≥ bar (and momentum ≥ bar for picks) | t/bq/val since 2026-08-01; enter_now since 2026-09-13 (recommendations_history.py:122-133); enter_now `momentum_score` None (:179) | Within-bar questions only. Not "did the bar reject a signal"; not per-pillar (Berkson) |
| Historical `buy_candidate`, weights_version 2, 2026-07-09 → 2026-10-15 (70 NYSE sessions) | Old writer `b69c68c2^:app.py:6671-6690`; filter `b69c68c2^:daily_briefing.py` ~2864-2870 | Top 5 non-held with scanner Score ≥ `COMPOSITE_BUY`; `composite_score` = real bundle composite or NULL; `momentum_score` = scanner Score; **written only on days with an interactive session** | t/bq/val/s via the same helpers | **The only existing control:** high momentum, composite pass vs reject. Fully matured at 30 sessions (last row + 30 = 2026-11-26); all matured at 63 by 2027-01-15. One rising regime; coverage depends on visit days |
| `score_history` | headless_alert_engine.py:556-575, saved cron_runner.py:909-916 | Held only (7–13/day), owner-chosen | Yes; NULL when unavailable | Held-side context only |
| `scanner_cache` | db.py:3180-3206 | Whole universe, momentum only | No | Nothing (one overwritten row) |
| `sentiment_history`, `analyst_target_snapshots` | architecture.md:1465-1489, 1552-1568 | Held only | n/a | Not honest for lead/lag (§4) |

**Smallest capture-only addition (Phase 1, zero new API calls):** a daily `signal_snapshots` row per scanned name, written in the 09:45 scan lane:
- **Momentum leg** for every name `scan_sectors` scored: Score, RSI, 1M/3M momentum, Trend, Vol Ratio, Price, bucket (scanner.py:72-142), today thrown away after the single-row cache write (cron_runner.py:2521-2541).
- **Pillar leg** (composite + t/bq/val/s + availability flags) for every name whose bundle the lane already loads: the top `GROW_CANDIDATE_POOL` (12, constants.py:330) non-held names (headless_alert_engine.py:843-857) and the held names from `_scan_ctx`.

The pool is chosen on momentum, not the composite, so bq and val vary freely within it: honest for "did the bar reject a real momentum name?" and for bq/val calibration. It is range-restricted on technical (disclose). Bundles load whatever the tone and whether A1's trend hold binds (A1 is a final pass), so **the study doesn't depend on entries flowing**.

**Power, honestly:** the floors (`GATE_LEDGER_FIRM_CALLS = 15` episodes, `GATE_LEDGER_MIN_TICKERS = 5`; constants.py:1780-1781) make a cell *readable*, not *significant*. At n = 15 the standard error of a beat-SPY share is ≈ 13 pp; detecting a 15-pp gap (50% vs 65%) at 80% power, 5% two-sided needs ≈ 170 episodes per cell. Phase 0 Q0.7 gives the historical episode rate to project when cells could fill.

## 3. Horizon (stated explicitly)

- **Primary: 30 NYSE sessions**, reusing `GATE_LEDGER_HORIZON_TRADING_DAYS = 30` (constants.py:1786), as A1 and the entry-regime readout do.
- **Confirmation: 63 sessions (one quarter)**: new constant `SIGNAL_CALIB_CONFIRM_HORIZON_SESSIONS = 63` (bq / val are quarterly; matches the medium-term horizon; deliberately not `MC_HORIZON_DEFAULT_DAYS`).
- **Early read: 10 sessions, display only, greyed, never in a criterion**: new constant `SIGNAL_CALIB_EARLY_HORIZON_SESSIONS = 10`.
- **1- and 5-session horizons are never computed by this plan.** Entry Timing's Day+1/+5 stays a diagnostic.
- Alpha comes from the one existing function, `predictive_analytics.forward_alpha_at_horizon(..., anchor="close")` (predictive_analytics.py:1116-1194), with an injected `historical_close_fn` over one batched, adjusted download. No second alpha formula (F-259 §5, restated in A2).

## 4. Lenses: now vs later

| Lens | Data now | Floors | Honest? | Decision |
|---|---|---|---|---|
| **L1 "Did the composite reject a real signal?"** 2×2 momentum ≥ / < `COMPOSITE_BUY` × composite ≥ / < `COMPOSITE_BUY`; per-episode beat-SPY share + median alpha at 30 (63 when matured, 10 greyed). `>=`, so 65.0 passes | Retro: historical buy_candidate (Q0.2). Forward: Phase 1 snapshots | Thin flag at `PREDICTIVE_MIN_BAND_N = 5` (constants.py:1865); verdict cells ≥ `GATE_LEDGER_MIN_CALLS = 8` / firm 15, ≥ `GATE_LEDGER_MIN_TICKERS = 5` | Retro: yes at 30, labelled in-sample, one regime. Forward: "building" until floors fill | **Build** (2a now, then Phase 2) |
| **L2 per-pillar calibration:** per snapshot date, terciles on each pillar → per-episode beat-SPY share | Snapshots only (pool; held shown apart) | As L1; tercile count new display constant `SIGNAL_CALIB_RANK_GROUPS = 3` (threshold-free; avoids Buy/Hold labels on a pillar, memory pillar_label_collision) | Not on `recommendations` (Berkson). Readable on snapshots ~late Jan at 30 | **Build in Phase 2** |
| Momentum − composite disagreement bands | Covered by L1; Entry Timing covers new_pick | — | — | **Don't build separately** |
| Sentiment / analyst-target lead/lag | Held only; headline_count ≤ 10 (sentiment.py:14; cron_runner.py:1635); Finnhub NULL (`FINNHUB_NEWS_SENTIMENT_ENABLED = False`, constants.py:1348) | — | **No** | **Defer** (s_score covered as a pillar in L2) |
| Regime split | Every L1/L2 cell split by the prior-session S&P trend label (`entry_regime.read` / `market_trend`), with `n_periods` (separate runs of each label) | — | Only with ≥ 2 separate periods per label; today Jul–Oct is one rising run, Nov one falling run | **Build as a disclosed split** |

## 5. "Show it up"

- **Surface:** a 7th tab on 📊 Predictive Analytics ("🧪 Signal Check"); no new page (strategic review gap 5). Update the "Six live lenses" caption (app.py:38836-38841).
  - **Compute-on-button**, page-local cache; one batched download for ≈ 100 tickers (measure the cost at build).
  - **Matured, aggregated cohorts only.** Never lists today's / live rejected names with returns (that is the outcome mirror rejected 2026-08-06, docs/queue.md:388). A matured illustrating example is allowed (precedent `find_illustrating_case`).
- **Stays out of decision paths until Phase 4:** `signal_calibration.py` is pure, publishes nothing to `st.session_state` for other features, has a no-importer pin test; wording says "evidence", never "buy" / "consider"; not wired into any gate, sizing, email, Brief or Home path.
- **The three logged ideas:**
  - **MomentumNoFundamentalsLabel:** ships independently (display-only decision explanation), routed through decision-consistency's surface registry (Analysis, Watchlist, Scanner); shares a pure `pillar_ceiling(bq, val)` helper (from `COMPOSITE_WEIGHTS`) with JournalOffPlanBuy; **must not** quote any calibration number.
  - **JournalOffPlanBuy:** ships independently; improves the data (discretionary buys get tagged).
  - **HeadlineCountCapped:** defer (U7). If built, the useful column is the **24-hour count**: a raw pre-cap count saturates at `NEWS_SEARCH_FETCH_COUNT = 30` (constants.py:1013) for heavily covered names, so it measures search depth, not attention.

## 6. Offline contract

- **Builder:** `None` when the scan frame is unusable; when `ctx` isn't ok it still writes momentum rows with `pillar_status = 'unread'` (distinct from `'not_scored'` = not in the pool, and `'scored'`). An unavailable pillar is NULL with its flag False, never the fabricated 50 (D24 precedent).
- **Loader:** `db.load_signal_snapshots(since, until) -> list | None`, paged with `_eval_paged` (db.py:5961; PostgREST caps at 1000 rows).
- **Lens states:** `None` → "couldn't read" banner; `[]` → "no captured days yet"; below floors → "building" with counts, never a confident negative.
- **Pricing:** unpriced rows are counted, never graded.

## 7. Calibration gate: pre-registered before the first read

The lead commits this section, with the owner's values, before Phase 2a runs and before Phase 1's first capture day.

- **H1-retro (Phase 2a):** historical buy_candidate, weights_version 2, non-ETF, per episode (`enter_now_readout.group_episodes`, `EPISODE_GAP_SESSIONS = 3`; enter_now_readout.py:60, 208), at 30 sessions:
  - **SUPPORTED** if the reject cell's beat-SPY share is ≥ **15 pp** (mirrors entry-regime U5) above the pass cell's, both cells ≥ 15 episodes and ≥ 5 tickers, and the 63-session result has the same sign once its floors are met.
  - **NOT SUPPORTED** if floors are met and the gap is below the margin or the opposite sign.
  - Otherwise **NOT ENOUGH DATA**.
  - Any outcome can **motivate** a shadow; it can never **decide** a change (in-sample, one regime, visit-day coverage).
- **Shadow (Phase 3):**
  - At most 2 owner-set weight variants in `constants.py`: `SIGNAL_CALIB_SHADOW_WEIGHTS`, `SIGNAL_CALIB_SHADOW_VERSION`, `SIGNAL_CALIB_SHADOW_REGISTERED` (date). Each has the `COMPOSITE_WEIGHTS` keys and sums to 1.0.
  - Recomputed from captured pillars, rows with every pillar available only (an unavailable pillar already withheld the verdict live).
  - **Only rows with snap_date strictly after the registration date count.** Changing a variant bumps the version and resets the clock.
- **H2, eligibility to change `COMPOSITE_WEIGHTS`, all out of sample:**
  - (a) the variant's pass/reject separation beats the live composite's by ≥ the margin at 30 sessions, both cells at the floors;
  - (b) the 63-session result has the same sign;
  - (c) same sign in ≥ 2 separate S&P-label periods;
  - (d) **for any loosening variant**, a significance leg: two-proportion z ≥ 1.96 per episode (the shadow-layer plan's asymmetry, predictive-modeling-shadow-layer.md "redline": a new signal may only tighten; entries run at ~3× leverage);
  - (e) disclose the loosening count (net % of scored ticker-days newly ≥ `COMPOSITE_BUY`, the band-crossing method of `LLM_EVAL_SCORE_MAX_BUY_ENTRY_CROSS_PCT`, constants.py:1068) and held-side crossings below `COMPOSITE_HOLD = 44`;
  - (f) the owner sets the new values; planner + reviewer; `COMPOSITE_WEIGHTS_VERSION` bump.
- **Decision dates:**
  - **~12-15** (entry-regime read sitting): read Phase 0 and Phase 2a at 30 sessions; 63 partial (rec dates through 2026-09-16).
  - **~2027-01-07:** 63 partial (through 10-07); the 63-session retro is complete 2027-01-15.
  - **~2027-02-15 strategic review** (an NYSE holiday, constants.py:1666): **only** continue / adjust / extend capture (U6). If Phase 1 starts 2026-12-14, the forward set has ≈ 12 matured snapshot days at 30 sessions (≈ one independent cross-section) and **zero** at 63 (first matures 2027-03-17).
- **Can't be concluded before then:** whether any weight vector beats the live one, whether bq / val earn their 65%, anything about an unsampled regime. **Earliest plausible H2 read: ~mid-2027**, set by the floors and the significance leg, not a date.

## 8. Phasing and lanes

- **Phase 0 (owner runs read-only SQL, §12):** saved as `docs/sql/readonly-signal-calibration-p0.sql` (docs only).
- **Phase 2a (retro readout):** decision-bearing spec (the §7 commit first); mechanical build.
  - New read-only `scripts/composite_reject_readout.py` (`db.set_readonly(True)` like `scripts/enter_now_regime_readout.py`; reuses `dedupe_calls` / `group_episodes` / `forward_alpha_at_horizon`). Don't edit `enter_now_regime_readout.py` (A1 has it open).
  - Implementer; review not required (read-only script, not a gate file).
  - Slot: right after A1 commits, ready for the 12-15 sitting.
- **Phase 1 (capture):** one `feat(capture)` commit; DB write → Opus reviewer. Slot after GrowReadyUnsized + AfterCloseNoHold, **before A2** (forward-only capture: each lost week is gone, score-history-capture.md §1; A2 touches budget / journal files). **Owner applies the DDL before deploy.**
  - 1-1 new pure `stock_analyzer/signal_snapshot.py` row builder; **joins `_GATE_FILES`**, reason in docs/review-policy.md same commit.
  - 1-2 `db.py`: `save_signal_snapshots_batch` (upsert `(ticker, snap_date)`, ignore duplicates, `_sanitize_for_write`, never raises), `load_signal_snapshots` (paged, None on error). Schema in docs/architecture.md §6 + `docs/sql/signal-snapshots-ddl.sql` with RLS `FOR ALL TO service_role` inline.
  - 1-3 `headless_alert_engine.py`: additive payload key with pool + held pillar dicts and pillar status.
  - 1-4 `cron_runner.py` `_run_scan`: build + save after `compute_morning_picks`; log line; on failure `failures.append("signal_snapshots")`; nothing on a scan_blind day.
  - 1-5 `system_health.py` `_Store("signal_snapshots", …, "scan", "daily", True, "snap_date", …)` mirroring `scanner_cache`; `data_maintenance._PROTECTED_TABLES` gains `"signal_snapshots"`. No coord_freshness entry (a table, not a session cache).
- **Phase 2 (lenses):** lead-specced boundaries; implementer; Opus reviewer (constants.py gains the 63 / 10 horizons and rank-groups constant). Slot after A2; live ~2027-01-20.
  - New pure `stock_analyzer/signal_calibration.py` (not a gate file): cell assignment, floor states, text.
  - Render-only `app.py` tab; no new comparison against a constants.py value in app.py (`POLICY_DECISION_IN_RENDER`).
  - Docs: an F-ID in requirements.md, architecture constants rows, User Guide, page caption.
- **Phase 3 (shadow):** decision-bearing; Opus reviewer. Variant constants commit with the §7 pre-registration; read code in `signal_calibration.py` can follow.
- **Phase 4 (owner decision):** planner + reviewer. Prerequisites: fix **EtfWeightsVersion** first (docs/bug-register.md; ETF rows stamped with `COMPOSITE_WEIGHTS_VERSION`); a weights fingerprint ↔ version test; a decision-consistency sweep. Consequence: `prepare_population` (predictive_analytics.py:84-172) restarts Predictive Analytics at zero graded rows for the new version.
- **Independent display items** (after decision-consistency Phase 1, low): MomentumNoFundamentalsLabel + JournalOffPlanBuy sharing `pillar_ceiling`.
- **`_GATE_FILES`:** 147 with A1. Phase 1 touches db.py, cron_runner.py, headless_alert_engine.py, system_health.py (all members) and adds `signal_snapshot.py`; Phases 2 / 3 touch constants.py.

## 9. Owner questions (planner's recommended default in each)

- **U1** Approve Phase 1 capture, the new table, DDL applied before deploy. **Default: yes.**
- **U2** Horizons: primary 30 (`GATE_LEDGER_HORIZON_TRADING_DAYS`), confirmation 63 (new), early 10 (display only). **Default: as stated.**
- **U3** H1 / H2 margin. **Default: 15 pp.**
- **U4** Significance leg (z ≥ 1.96) for loosening variants, and ≥ 2 regimes. **Default: both yes.**
- **U5** Shadow variants: owner's values, at most 2, registered before capture day 1 (bracket offered only as an example: technical .35 / bq .30 / val .25 / s .10, and .45 / .25 / .20 / .10). **Default: register before day 1.**
- **U6** Weekly full-universe pillar scoring. **Default: no**; revisit 2027-02-15 (≈ 73 extra bundle loads a week).
- **U7** HeadlineCountCapped. **Default: defer;** if built, the 24-hour count.
- **U8** MomentumNoFundamentalsLabel trigger. **Default:** ceiling < `COMPOSITE_BUY` AND `t_score` ≥ `COMPOSITE_BUY`, no new constant; labelled "Technical", not "Momentum"; routed through decision-consistency.
- **U9** Queue slot. **Default:** 2a after A1; Phase 1 between AfterCloseNoHold and A2; Phase 2 after A2.
- **U10** Surface. **Default:** a 7th tab on 📊 Predictive Analytics, not 🔬 Model Lab.

## 10. Risks / coordination

- **Second opinion by dimension:** "is this a buy" belongs to scoring and Grow Today; the lens issues no call and lists no live names. It must not become a second retire criterion for A1's trend hold (that lives in entry-regime-check.md §4).
- **Multiple comparisons** (pillars × horizons × regimes × cells): one primary question (H1) at one primary horizon; everything else exploratory; at most 2 registered variants.
- **Selection:** the pool is range-restricted on technical; historical buy_candidate covers interactive-session days only; held names reflect the owner's choices. The three populations are never pooled.
- **Effective n:** overlapping windows and sector clustering inflate the apparent sample; disclose like Model Lab's stride caveat.
- **Corporate actions:** both legs from one batched, adjusted close→close download; stored scan prices never spliced in.
- **Weight-change blast radius:** entries, adds, Watchlist ENTER_NOW, Analysis labels, Hold/Sell crossings (sell riders), recommendations-history comparability, the ETF version bug.
- **Siblings, not in scope (log in the register):** scanner Signal labels use bare literals 80 / 65 / 45 / 30 (scanner.py:119-127; the code comment calls the label awareness only, so the lead reads it as a Hard Rule #1 question for the owner, not a confirmed defect); `db.load_score_history` breaks the offline contract (db.py:4875-4902).

## 11. Tests the build must include

- **Phase 1:**
  - one row per scanned name; `pillar_status` tri-state, `ctx` not ok → `'unread'`, never `'not_scored'`;
  - an unavailable pillar is NULL with its flag False, never 50;
  - recomputing with `COMPOSITE_WEIGHTS` matches the stored composite within 0.1 on all-available rows;
  - non-finite → None; dedupe on `(ticker, snap_date)`; ETFs tagged;
  - **on a trend-hold day (A1 binding) pillar rows are still written;**
  - a non-trading day, pre-open or scan_blind day writes nothing; a save failure appends to `failures`;
  - loader None on error, [] when empty, pages past 1000 rows;
  - `_PROTECTED_TABLES` and `_Store` entries exist.
- **Phase 2:**
  - grading goes through `forward_alpha_at_horizon(anchor="close")` (patch it and assert it's called; no second alpha);
  - maturity boundary: date + H sessions == last session → matured; one short → maturing;
  - windows spanning 12-25, 01-01, 01-18 and half days (11-27, 12-24) count sessions correctly;
  - floors at N−1 / N for `GATE_LEDGER_MIN_CALLS`, `GATE_LEDGER_MIN_TICKERS`, `GATE_LEDGER_FIRM_CALLS`, `PREDICTIVE_MIN_BAND_N`;
  - composite 65.0 passes, 64.9 rejects; same for momentum;
  - episodes equal `group_episodes` output;
  - None → unread, [] → no data; below floors the text is never a negative claim;
  - ETF and version exclusions counted; a label with one run flagged as one period;
  - **no-importer pin:** no decision module (daily_briefing, headless_alert_engine, risk_advisor, exit_advisor, watchlist_advisor, scoring, bundle_loader, entry_eligibility, the sizing modules) imports `signal_calibration`; the page cache key is read nowhere else.
- **Phase 3:** variants sum to 1.0 with the `COMPOSITE_WEIGHTS` keys; fingerprint ↔ `SIGNAL_CALIB_SHADOW_VERSION` pin; rows with snap_date ≤ the registration date never enter the verdict (boundary at equality); live weights reproduce the stored composite; loosening / held-crossing counts correct; "not enough data" until (a)–(d) all hold.
- **Phase 4:** `COMPOSITE_WEIGHTS` fingerprint ↔ `COMPOSITE_WEIGHTS_VERSION` pin; ETF rows not stamped with the equity version.

## 12. Phase 0 SQL

Read-only, for the Supabase SQL editor: `docs/sql/readonly-signal-calibration-p0.sql` (65 = `COMPOSITE_BUY`, 44 = `COMPOSITE_HOLD` at HEAD).

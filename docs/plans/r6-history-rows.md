# R6 — History rows written wrong (design plan)

**Status (2026-12-12):** DONE (C1–C10). Shipped: C3 `34f9173b` (2026-12-10), C1 `cfbfbf3d` (2026-12-10), C2 `7563a9d6` (2026-12-11; DDL A1 applied 2026-12-10, A1b 2026-12-11), C4 `ea64ae8e` (2026-12-11), C5 + C6 `02aa9ed8` (2026-12-11; review round 1 also fixed NaN readings invented in `bundle_evidence` and both thesis prompt renderers printing an unknown 50-day reading as "below"), C7 + C8 + C9 `59643b6e` (2026-12-12; C9 review round 1 caught the cron enter_now narrowing dropping `asset_type`, fixed). C10 2026-12-12 (Batch5aTidy (3) (4) + the register / shipped-log / architecture / queue sync). Left open: the ExitSignalFlicker measurement, TJDate Phase 2 (gated); OvernightFillSession, TJDeleteNoRepair and RebuildStaleTradesFrame (added to R6 on 2026-12-10, after this plan) were not built.

**Status (design):** Designed 2026-12-10 against HEAD `671d639c` (Opus `planner`, MODEL claude-opus-5-5; verdict **PROCEED WITH CHANGES**). The lead spot-checked the key mechanisms at HEAD: `FUNDAMENTALS_GATE_MIN_METRICS` 1, `home_currency` expiry set holds `_market_tone_cache`, `exit_advisor` RS unknown → 0.0, `rec_events_capture` `tf = 0.50` and the `int(round(...)/px)` boundary, `session_phase` phases, `db.save_trade` True on a `broker_txn_id` duplicate, `exit_velocity` reads only `composite_score`, `protective_track_record` anchors on the earliest priced row. Nothing built yet. Owner questions and actions in §4 / §2 come first. Rows: docs/bug-register.md R6 line; triage evidence: docs/reviews/2026-12-10-register-staleness-triage.md.

**Owner answers 2026-12-10 (~19:25 ET):** Q1 close all the listed parts; Q2 skip all of a partial-outage night's `rec_events`; Q3 include the scan-lane sightings; wave 1 C1 + C3 build started the same evening (C2 waits for DDL A1). A1 DDL RUN by the owner 2026-12-10 ~19:45 ET (Success, no rows) → C2 unblocked. A2 run 2026-12-10 ~19:55 ET: no rows (no priceless SELL in the journal; LedgerPricelessSell is latent, C9 stays at the end of R6). A3 run ~20:05 ET: 57 enter_now tickers with asset_type NULL, none a fund (000660.KS = SK Hynix, a stock; INIO = a tracked stock) → no backfill; C9 adds asset_type going forward only. Owner action A5 (TJDate count) open.

**Capture-window rule (C2, DoD #8):** the owner's 2026-12-09 rule "no tier change until read" holds the deterioration tier rule fixed for the whole `exit_tier_sightings` capture window, so the table carries no version column. Any deterioration-constant change during the window must name its date here.

---

## 0. Corrections to the register and the 2026-12-10 triage (re-verified at HEAD)

| Row | Correction |
|---|---|
| ExitSignalsDepthOnlyRs | The class is wider than "S&P read failed". `exit_advisor.py:365-369` also returns `rel_strength` 0.0 when the **name** has ≤ 20 closes (`_pct_return`, `REL_STRENGTH_LOOKBACK_DAYS` 20), so a young holding writes a made-up RS on every day it has a tier. On a depth-only build only WATCH or a deep EXIT can fire, because `trim_active` needs `rel_strength < 0` (`exit_advisor.py:209-213`). The Brief's EXIT "why" line also prints the made-up value (`daily_briefing.py:3636`). Line refs: app `9358-9392`, cron `1131-1153`. |
| ExitSignalsCachedPrice | **No DDL needed.** Nulling the price-derived columns does the job: `protective_track_record` already anchors on the earliest *priced* row (`protective_track_record.py:193-200`), and the save's coalesce fills a NULL from any live same-day row. **`exit_velocity` is not a measurement reader:** it feeds the premarket velocity alert (`cron_runner.py:1212-1250`) and reads only `composite_score`, so it must keep reading these rows (C5 U-H rule). The register's reader list is wrong on this point. |
| StaleRegimePersisted | The undated `_market_tone_cache` leg is **closed by R3 C3 (`4659a0c0`)**: the key is in `home_currency`'s expiry set and is popped at the ET date change or the 09:30 flip. Only the first-key `_macro_regime_*` reads remain (`app.py:2208-2213`, `app.py:36301-36307`); those keys are not in the expiry set. |
| RecEventsBetaTrimFraction | A second drift of the same class: `rec_events_capture.py:449` skips a single-name row when `int(round(excess$)/px) == 0`, while the live card floors the unrounded excess (`concentration_recs.py:506`, `floor(excess_pp/100*gd/px + 1e-9)`). At the one-share boundary the capture drops a row the card shows. |
| HoldDup | `db.save_trade` also returns True on an **idempotency_key** duplicate (`db.py:~2339`). That case should keep moving holdings (a client timeout after a server-side insert, then a re-click, got False the first time). Keep it and name it; the fix targets the `broker_txn_id` duplicate (`db.py:2348`). |
| EodSavedCopyWriters | Leg (2) is larger: on a `_partial_outage` night the risk row nulls `portfolio_beta` (`cron_runner.py:1826-1835`) while the same run's `rec_events` beta_trim `metric_before` reads `port_risk["beta"]` unchanged (`cron_runner.py:1881`): one night, two values for one number. Leg (1) is closed by the code author's own reasoning at `cron_runner.py:1828-1833` (the returns are real). Leg (3)'s `earnings_move_v1` sub-leg is not a leak. |
| TJDate | Status cell stale: U8 shipped (`75ed095c` / `d71bc663` / `7a821d72`). Only Phase 2's one-click re-date / split is left, gated on "3+ real mismatches in 4 weeks"; U8 went live 11-13, so the window ends ≈ 12-11. |
| Fund | `FUNDAMENTALS_GATE_MIN_METRICS` is **1** (`constants.py:1636`), so a live set with one of four core metrics wins over, and overwrites, a fresh 4/4 cache row. `db.load_fundamentals_cache` returns None for both "no row" and "read failed" (`db.py:5840-5865`), so the guard needs a new loader. |

---

## 1. Per-row verdicts

| Row | Verdict | Why |
|---|---|---|
| ExitSignalFlicker | **Build now, step (1) only** (C2) | Owner decided capture first; same-session flips are happening now (NVDA 12-09 EXIT→TRIM, 12-10 TRIM→EXIT). |
| ExitSignalsDepthOnlyRs | **Build now** (C1) | Daily for young names. Fix at the source. |
| ExitSignalsCachedPrice | **Build now, narrower** (C1) | Null the price-derived columns. No DDL. |
| RecEventsBetaTrimFraction | **Build now** (C3) | Written every EOD the beta card fires. Includes the single-name boundary sibling. |
| Fund | **Build now** (C4) | Decision input on fallback days. Owner decision 12-09. |
| EodSavedCopyWriters | **Build legs (2) (3) (4)** (C5). **Close** leg (1) and the earnings sub-leg. **Move** leg (5) (an email) to R7 | Bites only on partial-outage nights. |
| Batch5aTidy | **Build (1) (2)** (C6) and **(3) (4)** (C10). **Close (5) (6)** | (1) is the class fix for a thesis_reviews row built from nothing. |
| TJDate C4 f/u | **Build (1)** (C7), **(4) (5)** (C6). **Close (2)** (by design; the C5 UNLOGGED check is the backstop). **(3) → R10** | (1)'s True on a 0-row update feeds a permanent pending-import close. |
| HoldDup | **Build now** (C7) | Money path (holdings). |
| TJDup f/u | **(1) build** (C7). **(2) → R7**. **(3) close** (snapshot by design; C7 closes its money leg). **(4) close** (covered by the C5 / U8 matcher, `KIND_MERGED_FILLS`). **(5) (6) → R10** | |
| StaleRegimePersisted | **Build the macro leg** (C8). **Close the tone leg** (R3 C3) | |
| TjCategoryCarry | **Build now** (C8) | Corrupts My Edge's situational breakdown. |
| EtfWeightsVersion | **Data check first (A3), then build small** (C9) | ETF Enter Now rows may already be counted as stocks. |
| LedgerPricelessSell | **Data check first (A2), then build** (C9) | Cheap honesty fix on a read path. |
| N3 | **Close (won't fix)** | Documented as intentional (`daily_pnl.fill_late_logged_baseline` docstring); fails loud (the orphan / qty_drift warning still fires, understated); its named trigger is closed by TJDate C2a. |
| TJDate | **Build later (gated)** | Phase 2 waits for 3+ real mismatches in 4 weeks (owner count, A5). |

---

## 2. Owner actions and data checks

**A1. DDL for C2 (run before C2 deploys; a missing table only logs, never turns a lane red).** Ships as a `docs/sql/` file with C2.
```sql
CREATE TABLE IF NOT EXISTS public.exit_tier_sightings (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    seen_at          TIMESTAMPTZ NOT NULL,          -- build time (the Brief's own build clock / the cron run)
    session_date     DATE        NOT NULL,          -- ET date of seen_at
    phase            TEXT        NOT NULL,          -- session_phase: pre_open | open | after_close
    price_session    DATE,                          -- session the prices belong to (pre_open = last close)
    source           TEXT        NOT NULL,          -- app | cron_premarket | cron_scan
    ticker           TEXT        NOT NULL,
    assessed         BOOLEAN     NOT NULL,          -- false = withheld (split flag / unpriced): absence is not "cleared"
    tier             TEXT,                          -- WATCH | TRIM | EXIT | NULL (assessed, no tier or not assessable)
    risk_off         BOOLEAN     NOT NULL DEFAULT FALSE,
    price            NUMERIC,
    price_cached     BOOLEAN,                       -- bundle was a saved copy
    dd_from_peak_pct NUMERIC,
    basis            TEXT,                          -- full | depth_only
    CONSTRAINT exit_tier_sightings_unique UNIQUE (source, ticker, seen_at),
    CONSTRAINT exit_tier_sightings_tier_chk CHECK (tier IS NULL OR tier IN ('WATCH','TRIM','EXIT')),
    CONSTRAINT exit_tier_sightings_source_chk CHECK (source IN ('app','cron_premarket','cron_scan'))
);
CREATE INDEX IF NOT EXISTS exit_tier_sightings_day_idx ON public.exit_tier_sightings (session_date, ticker);
ALTER TABLE public.exit_tier_sightings ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS "service_role_all_exit_tier_sightings" ON public.exit_tier_sightings;
CREATE POLICY "service_role_all_exit_tier_sightings" ON public.exit_tier_sightings
    FOR ALL TO service_role USING (true) WITH CHECK (true);
```

**A2. LedgerPricelessSell (read-only).** Any row = the 🧾 tax report books a full loss today; zero rows = latent (build anyway, end of R6).
```sql
SELECT id, ticker, action, shares, price, traded_at
FROM trades
WHERE upper(action) LIKE '%SELL%' AND upper(action) NOT LIKE '%SPLIT%'
  AND (price IS NULL OR price <= 0)
ORDER BY traded_at;
```

**A3. EtfWeightsVersion (read-only).** If the second query lists any fund (SPY / QQQ / XL* / other ETFs), Predictive Analytics counts those ETF Enter Now rows as stocks today; C9 then drafts an owner-run `UPDATE … SET asset_type='etf' WHERE ticker IN (…)`.
```sql
SELECT rec_type, COALESCE(asset_type,'(null)') AS asset_type, weights_version, COUNT(*)
FROM recommendations GROUP BY 1,2,3 ORDER BY 1,2,3;

SELECT DISTINCT ticker FROM recommendations
WHERE rec_type = 'enter_now' AND asset_type IS NULL ORDER BY 1;
```

**A4. Informational only (doc cutovers):**
```sql
SELECT fired_date, ticker, metric_before, metric_predicted_after, rec_dollars
FROM rec_events WHERE rec_type = 'beta_trim' AND fired_date >= '2026-12-04' ORDER BY fired_date;
SELECT signal_date, signal_type, COUNT(*) FROM exit_signals WHERE rel_strength = 0 GROUP BY 1,2 ORDER BY 1;
```
No backfill of old RS 0.0 rows: no reader of `exit_signals.rel_strength` exists at HEAD, and `exit_signals` is forward-only by precedent.

**A5. TJDate gate.** How many real "Journal vs Robinhood" findings has 🏠 ⚠️ Alerts shown since 11-13? Fewer than 3 keeps Phase 2 parked.

---

## 3. Chunks

Two lanes at most, file-disjoint, never both in `app.py`; one Opus review per chunk, never two at once. No push inside a cron window (08:00, the 09:45 / 10:45 scan, the 16:30 EOD, the daily broker sync, Sunday 18:00); this matters most for C2, C5 and C6.

### Wave 1

**C1. exit_signals honesty (DepthOnlyRs + CachedPrice). Opus review. No DDL.**
- Files: `exit_advisor.py`, `daily_briefing.py`, `debate_agent.py`, `cron_runner.py`, `app.py`, new `exit_signal_capture.py` (add to `_GATE_FILES` + reason line in `docs/review-policy.md`).
- `exit_advisor.assess_holding`: `classify_deterioration_tier` still gets `0.0` when RS is unknown (**tier logic unchanged**); the returned dict's `rel_strength` becomes `None` when unknown (precedent `forward_sim.rel_strength_live`).
- `daily_briefing`: items at `:3683` / `:4204` pass `None` through; the why text at `:3636` reads "rel-strength not measured" on None; confirm `debate_agent.py:348/359` guards `is not None`; bump `_SYNTH_SCHEMA_VER` (60 → 61).
- `exit_signal_capture.scrub_for_saved_copy(row, price_cached: bool) -> dict`: for a saved-copy row, null `price_at_signal`, `dd_from_peak_pct`, `pnl_pct`, `below_ma_count`, `rel_strength`; **keep `signal_type` and `composite_score`** (velocity and the protective readers use them).
- Cron (`cron_runner.py:1131-1168`): apply to names in `protective_coverage.cached_tickers(payload["coverage"])`; reword the log line to "recorded without price fields".
- App (`app.py:9358-9392`): `cached = {t for t, b in held_data.items() if isinstance(b, dict) and b.get("stale_as_of")}`.
- Siblings: Grow Today's `candidate_deterioration_flag` (`daily_briefing.py:~2251 / ~2607`) runs depth-only silently → display only, **R7**, named in the commit; `forward_sim` already flags it.

**C2. ExitSignalFlicker step (1): `exit_tier_sightings` capture. Opus review. DDL A1 first.**
- Files: `exit_signal_capture.py`, `db.py`, `daily_briefing.py`, `cron_runner.py`, `app.py`, `system_health.py`, `docs/architecture.md`.
- Table, not a `last_seen_at` column: a column records first / last sightings only, not a tier going away (12-09 08:14 EXIT → 09:48 none), a direction change (12-10 TRIM → EXIT) or a build with no tier. Each row is one name in one build, so a disappearance is an explicit `tier NULL, assessed true` row. A separate table can't break the `exit_signals` write.
- `exit_signal_capture.sighting_rows(*, source, seen_at, assessed_tiers, unassessed, risk_off, prices, dd, cached, basis) -> list[dict]`: pure; `session_date`, `phase` / `price_session` from `market_time` and `session_phase.phase(seen_at)`; `[]` on `closed_day` / `unknown`. `sighting_signature(rows)` = sorted tuple of `(ticker, tier, risk_off, assessed)`.
- `daily_briefing` result gains an additive key `exit_sighting_inputs` from the `deterioration` list (`:5269`): port_df tickers, `_split_flagged`, prices, dd, cached (`stale_as_of`), `deterioration_basis`, and **`built_at`, the Brief's own build clock** (never the render clock).
- App capture: writes when not read-only, Brief not offline, key present, and the signature differs from the private `_exit_sighting_last_sig` (per session_date + source); writes on the first build of a session; A→B→A writes three times. `_exit_sighting_last_sig` is a write throttle, not a coordination cache (not registered in `coord_freshness`).
- Cron capture: premarket (`source='cron_premarket'`) and the scan lane's protective re-check `_box_payload` (`cron_runner.py:3205`, `source='cron_scan'`, owner Q3). **Skipped when `deterioration_error` is not None.**
- `db.save_exit_tier_sightings(rows) -> bool`: read-only / no-DB → False; json-safe; upsert `ignore_duplicates` on `(source, ticker, seen_at)`; never raises. **A failed write logs only, never a lane failure.** Register in `system_health._INVENTORY` like `rec_events`.
- Later, not R6: step (2) the read-only script on an owner CSV, step (3) the pre-registered rule, and the check that the 08:00 email and pre-open Brief name their prior-close basis.

**C3. Beta-trim sizing shared (RecEventsBetaTrimFraction + single-name boundary). Opus review. Parallel to C1/C2 (file-disjoint).**
- Files: new `beta_trim_size.py` (`_GATE_FILES` + reason), `risk_advisor.py`, `rec_events_capture.py`.
- **TDD: parity golden first.** Freeze today's `build_risk_advisor_recommendations` beta-card output (`trim_shares`, sell fraction, `_trim_dollar`, new beta, to-target flag, labels) over a grid before any edit: to-target inside the cap, exactly at the floored cap share count (inclusive), one share over; no usable price; shares unknown; a sub-share position; `book_frac > 0.999`.
- Extract the sizing block at `risk_advisor.py:~320-440` into `beta_trim_size.size(beta, pv, target, position_beta, market_value, weight_pct, price, shares, cap_f) -> dict` (pure; `BETA_TRIM_MAX_FRACTION` / `PORTFOLIO_BETA_ELEVATED` as inputs; keeps the 0.3 floor and the `min(new_beta, target)` clamp). `risk_advisor` calls it; **output byte-identical to the golden, any diff = stop.**
- `rec_events_capture._beta_tr_map` adds `price` (`row["Price"]`) and `shares` (`trim_sizing.exact_shares(row)`); `_build_beta_trim_row` calls `size(...)` and writes its `new_beta` and whole-share dollars; delete `tf = 0.50`. `pv` = `port_df["Market Value"].sum()` (Home's `total_val` basis, `app.py:7498`).
- Single-name sibling (`rec_events_capture.py:449`): use the card's `floor(excess_pp/100*pv/px + 1e-9) == 0`; cross-module boundary test against `concentration_recs` at excess ≈ 1 share.
- DoD #8 (precedent: `rebal_trim` comment on `rec_dollars`): document in the architecture §6.49 DDL comment that `beta_trim` rows fired from 2026-12-04 to the first EOD on this commit predict a 50% sale (exact dates from git timestamps vs the 16:30 ET EOD). No version column.

### Wave 2

**C4. Fund write-through guard. Opus review.**
- Files: `fundamentals.py`, `bundle_loader.py`, `db.py`.
- `fundamentals.should_write_through(live, cached_fin, cached_age_days, max_age_days) -> bool`, pure; False only when the cached row is readable, `cached_age_days is not None and <= max_age_days`, and `count_core_metrics(cached) > count_core_metrics(live)`. Equal counts write (live is fresher).
- `db.load_fundamentals_cache_or_none(ticker)`: None = read failed; `{}` = no row / malformed; dict = the row.
- `bundle_loader.py:207-208` when live clears the gate: `count == len(CORE_BQ_KEYS)` → write, no read; otherwise read: failed → **skip the write and log** (fail-safe, the cache is only a fallback); `{}` → write; row → `should_write_through`.
- **(b) unchanged:** `resolve_fundamentals` still picks one whole set, one source, one age. No merge.
- Age rule: the guard uses the reader's own `_cache_age_in_days` (elapsed days), so it protects exactly the rows the fallback could still serve; the ET-midnight test pins that guard and reader agree. No same-day rule introduced.
- Siblings checked, left alone: `save_sector_cache` writes a non-empty value only (`bundle_loader.py:431-432`); `save_etf_lookthrough_cache` is cache-first (`:502-514`).

**C5. EOD saved-copy writers (legs 2, 3, 4). Opus review shared with C6; same lane as C6, sequential.**
- File: `cron_runner.py`.
- Leg (2) (owner Q2): on `_partial_outage` (`:1677`, also covers unknown coverage) skip step 1d `rec_events` entirely; log "rec_events: skipped — partial price outage (same rule as the risk row's book metrics)". An `ALERT_FORCE=1` re-run the same evening writes normally (first-writer-wins).
- Leg (3): the per-ticker `vol_forecast_ewma` loop (`:2210-2234`) skips `eod_withheld` names.
- Leg (4): no `PORTFOLIO` aggregate row (`:2243-2276`) on a `_partial_outage` night; pass the flag in; log it.
- Closed with reasons in the commit: leg (1) and the `earnings_move_v1` sub-leg. Leg (5) (pullback email) → R7.
- Residual named, left: `held_stop_carry.py:244-246` lapses to `unverified` (fails loud).

**C6. Cron / thesis tidy (Batch5aTidy 1-2, TJDate C4 f/u 4-5). Reviewed with C5.**
- Files: `cron_runner.py`, `thesis_advisor.py`.
- `cron_runner.py:3816`: `if _ta.evidence_is_empty(ev): _log(...skipped, no evidence); continue` before `positions.append` (no review, no save).
- `thesis_advisor._leg_has_data` (`:808`): a float NaN counts as absent (`isinstance(v, float) and math.isnan(v)`, not `v == v`). Reviewer note: the app's on-demand Re-evaluate (`app.py:~50456`) also refuses NaN-only evidence now (safe direction).
- TJDate C4 f/u (4): fix the stale comment at `:5075`; (5): when both the SnapTrade fetch and the trades read fail, append both to `failures`.

### Wave 3

**C7. Trade-journal write integrity (HoldDup + TJDup f/u (1) + TJDate C4 f/u (1)). Opus review shared with C8; same lane as C8.**
- Files: `db.py`, `trade_confirm.py`, `app.py`.
- `db.save_trade_result(record) -> str`: `"saved"`, `"already_logged"` (a `broker_txn_id` unique violation only) or `"failed"`. An idempotency-key duplicate stays `"saved"`. `save_trade` becomes `save_trade_result(r) != "failed"` (backward compatible for SPLIT and bulk-import callers, which replay holdings from the journal, `app.py:37877`, `38239`). The implementer greps every caller whose record can carry `broker_txn_id`; only those switch.
- `trade_confirm.confirm_outcome(result, has_db) -> {"apply_holdings", "flip_pending", "notice"}`, pure: `saved` or no DB → apply holdings; `already_logged` → **no holdings change**, flip the pending import, notice "This Robinhood fill is already in the journal — nothing saved, holdings unchanged"; `failed` → nothing. The two confirm handlers (`app.py:34688`, `34917`) branch on it.
- TJDup f/u (1): `trade_confirm.py:194` → `if broker_path and txn_new is not None and txn_row is not None`.
- `db.backfill_trade_broker_txn_id` (`:7446`): `return bool(res.data)`, so the cron (`cron_runner.py:~5121`) doesn't close that pending import on a 0-row update. Siblings named, not fixed: `mark_snaptrade_pending_import_logged`, `update_trade_realized_pnl` and the thesis update also return True on 0 rows; no later write depends on them.

**C8. App record context (StaleRegimePersisted macro leg + TjCategoryCarry). Reviewed with C7.**
- Files: `app.py`, `stock_analyzer/util.py`.
- `util.todays_macro_regime(items, today_et) -> dict | None`: only `_macro_regime_{today}_True`, else `_…_False`, else None; never an older day. Replace both loops (`app.py:2208-2213`, `36301-36307`). Class: grep for any other `for … in st.session_state.items(): … break` first-match read.
- TjCategoryCarry: reset `_tj_situational_category_pending = "— (skip)"` in `_reset_tj_decision_context` (`:2009-2025`); add `"_tj_situational_category"` to the consumer loop at `:34488`. Class: list every Log Trade widget whose value is saved into the record (keys `:35183-35923`, plus any trigger-type widget), mark each reset / not reset, fix any other carry or name it.

**C9. Read-path / tag fixes (after A2 / A3). Opus review. Parallel to C7/C8 (file-disjoint).**
- Files: `tax_report.py`, `recommendations_history.py`.
- LedgerPricelessSell (`tax_report.py:148`): a **None** price = proceeds unknown (`proceeds=None`, `gain=None`, `proceeds_known=False`, term kept from the dates); ledger count `n_unknown_proceeds` shown in the 🧾 caption. **A real 0.0 price stays a $0 sale.** Guard `total_proceeds` against None; same for the unmatched-remainder branch (`:179-210`).
- EtfWeightsVersion: `build_enter_now_rows` (`recommendations_history.py:~176`) adds `"asset_type": _b.get("asset_type")` (confirm the bundle key, `bundle_loader.py:548`). Don't overload `weights_version`. Document that an ETF row's `weights_version` is the equity version and the ETF regime has been `ETF_COMPOSITE_WEIGHTS_VERSION` 1 throughout. Queue a tripwire: before any bump of `ETF_COMPOSITE_WEIGHTS_VERSION`, add an `etf_weights_version` column (DoD #8). A3 backfill SQL if needed.

### Wave 4

**C10. Mechanical, no review.** Batch5aTidy (3): the withdrawn count in the prose at `intelligence_report.py:413-416` (regenerate the prompt golden). Batch5aTidy (4): pin `monthly_entry_calls.build_month(...)["counts"]`. Doc sync: register rows (closes, TJDate status, R7 / R10 moves), shipped-log, this Status, architecture §6.21 / §6.49 / new sightings section.

**Order rationale.** Capture first (its clock is irreversible). W1 lane B can't take Fund (`db.py` clash with C2), so it takes C3; Fund follows in W2.

**Gate files touched:** C1 `exit_advisor`, `daily_briefing`, `cron_runner` + new; C2 `db`, `cron_runner`, `daily_briefing`, `system_health`; C3 `risk_advisor` + new; C4 `fundamentals`, `bundle_loader`, `db`; C5 / C6 `cron_runner`; C7 `db`, `trade_confirm`; C8 none (reviewed: DB write); C9 none (reviewed: history write).

---

## 4. Owner questions

1. **Ack the closes:** N3; TJDup f/u (3) (4); TJDate C4 f/u (2); EodSavedCopyWriters leg (1) and the earnings sub-leg; StaleRegimePersisted tone leg; Batch5aTidy (5) (6). *Recommend: close.* Risk: N3 keeps an understated warning on a rare missed-snapshot day (fails loud).
2. **Partial-outage night: skip all of that night's `rec_events` (C5 leg 2)?** *Recommend: yes* (matches the risk row's withholding, one freshness per number). Risk: a call that fires only on that one night is never recorded.
3. **Sightings from the 09:45 / 10:45 scan lane too (C2)?** *Recommend: yes* (intraday flip data without an app visit; about 15 rows per run).

---

## 5. Decision-path flags

- **None of R6 is meant to move a recommendation or gate.** Watch: **C3** changes the code path behind the live 🔧 beta card (only the parity golden proves it unchanged; any diff = stop); **C6 (2)** makes Re-evaluate and the weekly lane refuse NaN-only evidence (safe direction); **C4** changes which set a later fallback day scores on (owner decision); **C7** stops holdings moving on a broker duplicate (a correction).
- Not changed, flagged: on a depth-only day a real TRIM is demoted to WATCH (RS unknown → `trim_active` False). Live behaviour, disclosed by `sell_check_notice`; any change needs planner, owner and review. Not R6.
- Not changed, on purpose: `exit_velocity` keeps reading saved-copy rows (protective alert).

---

## 6. Tests the build must include

- **C1:** SPY None, and separately a name with ≤ 20 closes: tier identical to today's, dict `rel_strength is None`; why text "not measured", never "+0.0pp"; item carries None; DB-level (mock client) cron full-basis row then app depth-only row with RS None keeps the cron value (coalesce); a cached row keeps `signal_type` and `composite_score` with the five price fields None; non-cached unchanged; coverage None scrubs nothing.
- **C2:** time-context matrix: Saturday and an NYSE holiday → `[]`; 08:14 ET → `pre_open`, `price_session` = previous session; 12-24 13:05 → `after_close` (half day); 16:20 → `after_close`; first premarket after the DST change (Mon 2027-03-15 08:00 EDT) → `pre_open`; 23:59 vs 00:01 ET → different `session_date`, dedupe resets. `deterioration_error` set or Brief offline → no rows (never all-NULL "cleared" tiers); memoised Brief without the key → no write; A→B→A writes three times, identical signature once; read-only → no write; split-withheld / unpriced → `assessed=False`; `seen_at` = Brief `built_at`; failed save → lane not red.
- **C3:** parity golden (byte-identical card); rec_events `rec_dollars` / `metric_predicted_after` equal the card's on a to-target day and a capped day; no price / unknown shares; single-name one-share boundary matches `concentration_recs` (the 271.4 / 271.10 case).
- **C4:** live 1/4 vs fresh 4/4 → no write; 3/4 vs 4/4 → no write; 4/4 → write, no read; 2/4 vs 2/4 → write; age = `FUNDAMENTALS_CACHE_MAX_AGE_DAYS` → protected, +1 → write; read failed → no write; no row / malformed → write; ET-midnight boundary (guard and `resolve_fundamentals` agree); today's chosen set identical with and without the guard; a cache-chosen set carries `source='cache'` + age and trips the `fund_age` hold (`GROW_TODAY_MAX_FUND_AGE_DAYS`); `analyst_target` never from the cache while the source reads `live`.
- **C5:** partial-outage night → no `rec_events` call, no PORTFOLIO row, no withheld-ticker vol row; full night unchanged; `ALERT_FORCE` re-run after prices load writes all.
- **C6:** empty evidence → skipped, logged, no save; `{"rsi": nan}` → empty, `{"rsi": 0.0}` → data; both broker failures reported.
- **C7:** mocked errors: broker dup → `already_logged`; idempotency dup → `saved`; other → `failed`; the optional-column retry still works and never swallows a broker dup; every `confirm_outcome` branch; 0-row backfill → False and the pending import stays pending.
- **C8:** a session crossing ET midnight → None, not yesterday's regime; True-key wins over False; AST wiring pinned at **both** ends (reset sets the pending key; the consumer loop lists `_tj_situational_category`).
- **C9:** priceless SELL → `proceeds_known False`, gain None, counted, not a loss; $0 SELL → full loss, unchanged; unmatched-remainder branch with no price; enter_now row carries `asset_type` from the bundle, missing bundle → None.

---

## 7. Risks / coordination

- C2 write volume: change-only dedupe keeps app rows to builds where the tier map changes; cron ≈ 15 rows × 3 runs per trading day.
- `_SYNTH_SCHEMA_VER` bump (C1, again for C2 if shipped separately) forces one Brief rebuild. Harmless.
- No new coordination cache (`_exit_sighting_last_sig` is a private write throttle).
- Two new `_GATE_FILES` members (`exit_signal_capture.py`, `beta_trim_size.py`), each with its reason line in `docs/review-policy.md` in the same commit. Adding `rec_events_capture.py` is not recommended (its decision math moves to gated modules).
- Docs per DoD: architecture §6.21 (RS None semantics, saved-copy rows lose price fields), §6.49 (beta_trim cutover), new sightings section, ETF `weights_version` note. No new F-ID except the C9 🧾 tax caption line (update its F-ID text).

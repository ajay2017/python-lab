# Sell-check-unread batch 3C: sell checks that go quiet while portfolio risk is unmeasured

**Status:** DESIGNED 2026-12-03 (Opus planner `claude-opus-5-5`, verdict **PROCEED WITH CHANGES**, read at HEAD `818b6a06`). **Owner took every default U1–U8 on 2026-12-03** and asked the lead to add any safeguard that avoids a negative impact: see "Lead additions" (L1–L5) below; they are part of the spec. **C1 + C2a BUILT 2026-12-03** (`concentration_recs.py`, gate file 154; implementer `claude-sonnet-5-5`; Opus FIX-FIRST (L1 used the reinvested basis; now `sector_trim_size.post_sale_pct` on the card's cash basis) → confirming SHIP, 0 blocking). Not wired into app.py yet (C2b), so no visible change until C2b ships. Next: C2b. Batch (1) of the owner's 2026-12-03 order (`docs/bug-register.md` "Order agreed 2026-12-03"). Parent: `docs/plans/sell-check-unread-3a-3b.md` §5 (named the 3C interfaces; this spec departs from one, see YoungUnprotected).

Lead checks against the code before filing (2026-12-03): the DetSpyFail-Home crash path (`app.py` ~8076-8082 calls `_cached_spy("6mo")` in the Home memo-miss branch with no guard; the provider orchestrator re-raises on failure) and the Risk Analysis `institutional_lens` KeyError (`risk_advisor.py` ~753-768 has no such key; `app.py` ~20365 indexes it) were both confirmed.

## Rows checked at HEAD (818b6a06)

1. **ConcTrimsRiskNone: confirmed, corrected.** Producer `home_risk_synthesis.py:292-299`; consumers `daily_briefing.py:456` (`_portfolio_tuneup`, `risk_recs or []`) and `:3810` (`_act_today` HIGH loop carrying the sector Hard Cap card); Tune-up renders only non-empty (`app.py:14592`). Also hit: 📡 Signals sector REDUCE card reads "unchecked" (`app.py:19073` → `sector_trigger_text.py:65`); 🔗 Risk Analysis Risk Action Plan says "unavailable … revisit 🏠 Home to rebuild" (`app.py:20292`); the Elevated sector card (25–35%) is lost too. **Correction:** the lost single-name card is the Tune-up card at `SINGLE_NAME_CEILING` (15.0, `risk_advisor.py:979`); the 18% `SINGLE_NAME_TRIM_TRIGGER` Act trim (`portfolio.py:993`, earnings path `daily_briefing.py:4286`) never reads `risk_recs` and still fires. Both cards need only `port_df` weights / sector / score / price, `trades_df` and portfolio value (`risk_advisor.py:165-195`, `:719-1058`), never beta or returns.
2. **YoungUnprotected: confirmed.** Deterioration None on NaN SMA (`exit_advisor.py:341-342`); RS 0 under 21 bars (`:367-369`). Risk-off pool skips beta-None names (`exit_advisor.py:655-666`; per-ticker beta None under 20 returns, `risk.py:372/391`). Home discloses the deterioration leg (`util.py:341`, keyed on `TECHNICAL_MIN_BARS`, nothing pins it to `DETERIORATION_TREND_MA`). The risk-off leg is only reachable while the young name is ≤ 10% (portfolio beta measured with it left out); today ANT > 10% so `derisk_unchecked` already covers it. Emails disclose neither leg.
3. **DetSpyFail-Home: corrected, worse.** `app.py:8081-8082` (Home memo-miss `else:` at 8076, no enclosing try) calls `_cached_spy("6mo")`, which raises on a failed read (`orchestrator._failover_single` re-raises at `:142-144`; `st.cache_data` doesn't cache exceptions) → Home crashes. The Brief's `spy_df` / `spy_trend_df` reads (`app.py:8460/8464`, and the hit-path rebuild `8006/8008`) raise inside the Brief's try → the whole Brief goes offline and every sell call is lost. The silent depth-only case is reachable only from a frame with < 21 closes.
4. **BenchmarkBarAge: confirmed; anchors moved.** Headless `_vix_level` `headless_alert_engine.py:104-112` (SPY reads `:171-178`), app `_cached_vix` `app.py:4517-4526`, `_cached_spy` `:4386`. No last-bar date check anywhere; SPY / VIX history are Yahoo-only, never served from the Supabase copy.
5. **RiskDashUnavailableMislabel: confirmed** at `app.py:20036-20046` (register's ~19996 stale); same mislabel at `app.py:20292-20296` (Risk Action Plan "revisit 🏠 Home to rebuild").
6. **RegimeDisplayTidy: confirmed.** (1) Risk Analysis has no ❔ branch (`app.py:19846`), gauge green on a partly known regime (`:19817`); Summary has the ❔ (`:17100-17103`). (2) Home header `app.py:14351` and dock `home_dock_digest.py:157` say "couldn't run" for `regime_unread`. (3) "Neither VIX nor … could be read" prints when the S&P history was read but too short and VIX unread: `regime_read.py:177-181`, `:147` (`unread_phrase`), `risk_off_check.py:85-91`. (4) Hysteresis: watch only.
7. **SnapshotUnchecked: confirmed.** `snapshot_context.py:209-229` / `:270` print "none (no trades today)" / "No trades today per the Brief." with no unchecked input.
8. **ForwardSimRegimePartial: confirmed** (`forward_sim.py:510-545`, render `app.py:22113-22124`); VIX unread + shocked trend not tripping → "would not arm".

## Should the concentration cards be computed without the risk metrics? Yes.

The 35% sector cap and the 15% single-name cap are pure weight arithmetic. Suppressing them because beta can't be measured turns off a sell-side limit for an unrelated reason, and the cause of the unmeasurable beta (a large young holding) is exactly when concentration matters most. Home's own notice tells the owner "only concentration limits protect it" (`util.py:355/372/389`); today that is false. "Couldn't check" would also be false: the check can run, so it would push the owner to do the arithmetic by hand. It changes no threshold and moves no other gate; the 09:45 pick-email records already reproduce the single-name trigger independently (`rec_events_capture._build_single_name_conc_rows`), so the screen catches up with the record. One new exposure: when an unscored young member pushes a sector over the cap, the trim order ranks only scored members (existing rule, `risk_advisor.py:862-880`); U2 adds a line for that.

## Owner decisions (recommendation first)

- **U1:** compute the sector Hard Cap, Elevated and single-name cards while portfolio risk can't be measured. Recommended: **yes**.
- **U2:** a sector card whose sector holds an unscored name shows: "Not ranked in the trim order (score withheld): ANT." Recommended: **yes**.
- **U3:** a depth-only deterioration check on Home turns the Act Today header amber ("exit check couldn't fully run"). Recommended: **yes** (only on a data failure).
- **U4:** young-holding disclosure: the deterioration line in the premarket alert-email footer plus a log line every run; no standalone email, no red lane, no header change (Home already says it). ANT's line runs until its 50th bar (~2027-02-02). Recommended: **yes**.
- **U5:** the "not ranked for the de-risk trim" line shows only when the de-risk check is armed. Recommended: **yes**.
- **U6 (BenchmarkBarAge rule):** stale = last bar older than `data.previous_trading_day(today)` (zero tolerance against an existing anchor; no new constant). A stale leg that reads clear is treated as unread; a stale leg that trips still arms, with a "check today's VIX / S&P" note. Arming provably never changes. Cost: on a caution / fragile / unmeasured book (today, because of ANT), Yahoo dropping one VIX session turns the premarket red under the U-C rule. Recommended: **yes** (alternative: defer the row; rare and the lowest-value item).
- **U7 (SignalsClearOnUnchecked):** fold in. Signals' green "well-balanced" becomes amber when the Brief lists an unchecked sell check. Recommended: **yes** (one function; C4a's notice module produces the list).
- **U8 (RiskNoPriceShare):** **don't fold.** Recommended default for the owner-call sitting: restate Q3 as "disclose, don't count" (an unpriced name's last weight is another freshness; after U1 an unmeasured book no longer hides any cap).
- RegimeReadoutPartial: not folded (pre-registered; decided at the ~12-15 read).

## Lead additions (2026-12-03, after the owner took U1–U8; part of the spec)

- **L1 (with U2, C1 / C2a; disclosure only, no sizing change):** when selling the sector's unscored members and keeping the cash would take it under `SECTOR_CEILING` (`sector_trim_size.post_sale_pct(sector_value, gate_denom, unscored_value, denom_shrinks=not account_basis)` < cap: the same cash basis as the card's own trim, SectorTrimCashDenom), the card adds "If ANT were sold and the cash kept, the sector would be at {x:.1f}% of what stays invested, under the {SECTOR_CEILING:g}% cap: ANT (score withheld) is what puts it over." (several names: "If ANT and NEW were sold … ANT and NEW (score withheld) are what put it over.") so the owner is not steered into selling scored names to make room for an unscored new listing. Computed in `concentration_recs` (the app never compares); tests on both sides of the boundary through `post_sale_pct`, both bases. **Corrected 2026-12-03 after the Opus C1+C2a review (FIX-FIRST):** the first build subtracted the unscored weight with a fixed denominator (the reinvested basis), which could say "under the cap" when selling ANT and keeping the cash leaves the sector over it (35.38% vs the claimed 34.5% in the test case; ~39.1% vs a claimed 34.0% at ANT's real size).
- **L2 (C2a test): no flicker across the 10% line.** Until ANT is counted (~12-18) its weight can move across `PORTFOLIO_RISK_UNMEASURED_MAX_PCT` day to day. Test: the same holdings built with `port_risk` measured and with it None give an identical Act Today Hard Cap card, Elevated card and single-name Tune-up card (Brief level, not only `filter(full) == build(...)`); only `tuneup_unchecked_note` differs.
- **L3 (C1): the move is provably a no-op for a measured book.** Besides the fixture grid, the existing Brief golden / fixture tests must pass with only the `_SYNTH_SCHEMA_VER` change; grep tests for every pin of the moved functions' import paths (`risk_advisor.` monkeypatches) before handing off.
- **L4 (C4b): a guarded read returns None and is never cached as a failure.** The try wraps the call to `_cached_spy` (outside the `st.cache_data` function), so a transient Yahoo failure retries on the next run; log the exception type once per run.
- **L5 live checks** (add to `docs/live-checks.md` when each chunk ships): (i) after C2b, while ANT is above 10%: 🏠 Home 🔧 Tune-up shows the "Tune-up checks are off … size limits are still checked" note and any sector ≥ 25% / name ≥ 15% card; 🔗 Risk Analysis reads "Portfolio Risk Dashboard not shown" with the size-limit plan; (ii) the first measured day (ANT's 20th return ~12-18, or ANT under 10%): the note disappears, beta cards return, and a G-06 buy hold or a beta Tune-up card may appear from ANT's weight (expected, not a regression); (iii) after C5, the premarket log has a "young coverage:" line every run.

## Chunks (one commit each, in build order)

**C1 — `stock_analyzer/concentration_recs.py` (new gate module), pure move.** [decision-bearing; implementer → reviewer together with C2a]
- `build(port_df, held_data, portfolio_value, gate_denom=None, trades_df=None) -> list | None`: the unclassified, sector and single-name sections moved verbatim out of `risk_advisor.py` (156-195 setup, 719-1058). `build_risk_advisor_recommendations` extends its list with `build(...)` in the same position.
- `CONCENTRATION_TYPES`, `filter(full_recs)`.
- None when `port_df` is empty or the portfolio value ≤ 0; `[]` when nothing is breached.
- Joins `_GATE_FILES`; review-policy line: "concentration_recs.py — sector Hard Cap / Elevated / single-name ceiling cards; decides them without the portfolio risk metrics."

**C2a — bundle and Brief.** [decision-bearing; reviewer with C1]
- `build_risk_bundle` gains `"concentration_recs"`: `filter(full)` when the full recs exist (guaranteed identical), else `build(...)` in its own try, None on exception. `risk_advisor_recs` / `risk_high_alerts` stay None when unmeasured; never publish a partial list into them.
- `concentration_recs.build` adds an additive `trim_unscored` key (sector members with no score) to the sector rec (U2).
- New `concentration_recs.tuneup_note(risk_recs, conc_recs, risk_coverage, has_holdings) -> str | None`.
- `build_daily_briefing` gets `concentration_recs=None`; the effective list is `risk_recs` when not None, else `concentration_recs`, for every internal use (`_act_today`, `_portfolio_tuneup`, `_breach_alternate_pass`, lines 5300 / 5332 / 5345). New result key `tuneup_unchecked_note`. The cron's `risk_recs=[]` is unchanged.

**C2b — Home wiring.** [coordination; reviewer] `app.py`, `coord_freshness.py`, `docs/coordination-caches.md`.
- Publish `_concentration_recs_cache` on the hit path (~7942) and the miss path (~8207); add `_concentration_recs` to the memo bundle (~9046).
- Both `build_daily_briefing` calls (~7993, ~8445) pass `concentration_recs=`.
- Render `tuneup_unchecked_note` as a caption after the Tune-up block (~14627), cards or not; pass the hard-cap flag's `trim_unscored` to the card.
- coord_freshness: producer `home`, tier DECISION, why "sector Hard Cap / single-name cards; 📡 Signals' REDUCE band and 🔗 Risk Analysis' plan when the full recs are None"; add to the `aa` / `ra` maps and `_DIMENSION_LABELS` ("concentration checks").
- `_SYNTH_SCHEMA_VER` 50 → 51; pins at `tests/test_grow_held_cards_c3.py:766`, `tests/test_entry_holds_a1_wiring.py:458`.

**C3 — Risk Analysis and Signals.** [reviewer]
- New pure functions in `watchlist_offline.py` (not a gate file): `risk_dashboard_banner(port_risk_state, risk_coverage) -> {"text", "show_live_note"}`, `risk_action_plan_view(full, conc, risk_coverage) -> {"recs", "note"}`; wired at `app.py:20036-20056` and `:20292`.
- Signals' `card_state` reads `_get_or_offline(st.session_state, "_concentration_recs_cache")` at `app.py:19073`; ships with or after the Risk Analysis fallback so "See 🔗 Risk Analysis" is never a dead end.

**C4a — `stock_analyzer/sell_check_notice.py` (new gate module) + `risk_off_check` + wording (3).** [decision-bearing; reviewer]
- `items(daily_brief) -> list[{"kind","short","text"}] | None` (None = the Brief is not a dict; order `deterioration_depth_only`, then `risk_off`).
- `header_short(items)`: one item → its `short`; two or more → "2 sell checks couldn't fully run". Also `summary_lines(items, has_act)`, `snapshot_lines(items)`, `signals_head(head, items, brief_state)`.
- `risk_off_check.derisk_unchecked` gets an additive `"short"`: "de-risk check couldn't fully run" for `regime_unread` with one leg unread; "de-risk check couldn't run" otherwise; a legacy dict with no key defaults to "couldn't run".
- (3): in `regime_read.display_line` / `unread_phrase` and `risk_off_check._regime_unread_text`, "VIX unread and S&P too short" gets its own wording (below).
- Joins `_GATE_FILES`; review-policy line: "sell_check_notice.py — decides which of today's sell checks couldn't run, and steps every all-clear down (Home header, Summary, dock, Signals, AI snapshot)."

**C4b — DetSpyFail-Home wiring.** [reviewer]
- Guard the 6mo and 1y SPY reads once each on the miss and hit paths (try → None); feed `deterioration_signals` (8081) and the Brief's `spy_df` / `spy_trend_df` (8006 / 8008 / 8460 / 8464).
- `build_daily_briefing` adds `deterioration_basis` = `protective_coverage.deterioration_basis(spy_df)`; `_synth_sig` (~7856) adds the guarded 6mo read's basis.
- Home header (~14339-14373), warnings and Summary (~16526-16545) use `sell_check_notice`.
- `home_dock_digest`: add `unchecked_short`; `_act_text` prints "⚠️ " + short; a memoised digest with only `risk_off_unchecked True` keeps today's text.
- `_SYNTH_SCHEMA_VER` 51 → 52.

**C5 — YoungUnprotected: `stock_analyzer/young_coverage.py` (new gate module).** [decision-bearing; reviewer: cron + Brief] Departs from §5's `price_coverage` `basis` interface: young holdings are a standing condition, not a lane failure, so they must never reach `lane_failures` or turn the lane red.
- `assess(held_data, port_df) -> {"det_unassessed": [{"ticker","bars"}], "beta_unmeasured": [{"ticker","returns"}]} | None` (deterioration predicate = column missing or last value NaN, the `exit_advisor.py:334-342` rule).
- `derisk_armed(fragility, spy_trend_df, vix) -> bool`: severity caution or fragile AND `regime_read.read_regime(...)["state"] == "risk_off"`.
- `risk_off_unranked_text(assess, armed)`, `email_lines(assess, armed)`, `log_line(assess)`.
- Brief key `risk_off_unranked`, a caption under Act Today. Headless payload `young_coverage`; the cron adds the footer lines (no fingerprint item, so never a standalone email) and a log line every run.
- `_SYNTH_SCHEMA_VER` 52 → 53. Joins `_GATE_FILES`; review-policy line: "young_coverage.py — names held positions the deterioration / de-risk checks can't assess for too little history, and words the disclosure."

**C6 — SnapshotUnchecked + SignalsClearOnUnchecked (U7).** [reviewer]
- `snapshot_context.brief_calls_lines` / `section_html` / `calls_hash` take `sell_check_notice.items(daily_brief)`.
- The Signals headline (app.py ~18169) is wrapped by `sell_check_notice.signals_head` and rendered with `st.warning` for kind "unchecked". `signals_headline.py` is untouched.

**C7 — RegimeDisplayTidy (1) + ForwardSimRegimePartial.** [reviewer: `regime_read` is a gate file]
- `regime_read.posture_icon(posture)` → ❔ unless `regime_state == "measured"`; neutral gauge colour `#9ca3af` when not measured; used on Summary and Risk Analysis.
- `forward_sim`: `risk_off["regime_unread"] = read_regime(shocked_spy, vix_level)["unread"]` and `risk_off_unknown_text(ro)`; the app adds a branch before "would not arm".

**C8 — BenchmarkBarAge (U6): `stock_analyzer/benchmark_age.py` (new gate module; no clock).** [decision-bearing; reviewer]
- `sessions_old(last_bar, today)`; `regime_inputs(spy_trend_df, vix_value, vix_last_bar, *, today) -> {"spy","vix","stale":[{"leg","last_bar","sessions_old","kept"}]}` (a stale leg is dropped only when `read_regime` reads it CLEAR); `note(stale)`.
- Public alias `protective_coverage.last_bar_session = _last_bar`.
- App: `_cached_vix_read()` returns (value, last-bar ISO date); one `_regime_inputs()` helper at all six sites (7856, 8008 / 8009, 8464 / 8465, 16296, 19795-19798, 21917-21918). Headless: `_vix_read()`, effective inputs in `_build_context`, plus a log line and footer.
- Brief key `benchmark_stale`; `sell_check_notice` appends the note. The 6-month S&P history is disclose-only; exits unchanged.
- `_SYNTH_SCHEMA_VER` 53 → 54. Joins `_GATE_FILES`; review-policy line: "benchmark_age.py — decides when a VIX / S&P 500 bar is too old to clear the risk-off regime."

**C9 — docs** [lead; policy values]. requirements.md: new **F-333** (concentration caps run while risk is unmeasured, U1 / U2); G-36 gains its Home leg (depth-only on Home; the Brief survives an S&P failure); F-321 (the short kinds; Signals and snapshot surfaces); F-271a (❔ on Risk Analysis, the short-history wording, forward-sim "unknown", BenchmarkBarAge); young disclosure (extend F-320 or the next free F-ID). architecture.md: the four modules (no new constant rows; still run `check_constants_documented.py`), §4.0.2 new key. coordination-caches.md: the new key. User Guide in `app.py`: Act Today header variants; Tune-up (~48358) + the "off while…" note; Risk Posture; Signals' all-clear. review-policy: 4 new members, 153 → 157 (re-print the count). bug-register: close the 8 rows (+ SignalsClearOnUnchecked if U7) and add the side-discovery rows. shipped-log, the CLAUDE.md queue line, this plan's Status.

**Priority if time is short:** C1–C2b (money, live now because of ANT), then C4a / C4b (a crash or offline Brief on a Yahoo outage), then the rest.

## Exact wording (plain text: no `$`, no `**` except inside existing `st.warning` bold; numbers from parameters)

- **Tune-up note (`tuneup_note`).** Unmeasured: "🔧 The beta, Sharpe, volatility, drawdown and tail-risk Tune-up checks are off: {coverage_note} The sector and single-name size limits are still checked." (`{coverage_note}` only when `risk_window.coverage_note` starts with "Portfolio risk can't be measured"; else "portfolio risk can't be measured right now.") Build failed: "🔧 The beta, Sharpe, volatility, drawdown and tail-risk Tune-up checks couldn't run: the portfolio risk metrics couldn't be computed in this build. The sector and single-name size limits are still checked." Both None while holdings exist: "🔧 Portfolio Tune-up couldn't run: neither the risk metrics nor the size limits could be computed in this build."
- **Sector card line (U2):** "Not ranked in the trim order (score withheld): ANT."
- **Risk Analysis dashboard banner, unmeasured:** "⚠ **Portfolio Risk Dashboard not shown** — {coverage_note} The risk metrics (beta, volatility, Sharpe/Sortino, VaR, drawdown), the Market-Risk Posture gauge, Cross-Asset Pulse and the Beta Contribution chart need the whole book measured, so they aren't shown while it can't be. Sector and single-name size checks don't need them and still run." Suppress the "Checked now on this page" caption here; the missing / failed wording stays.
- **Risk Action Plan fallback.** Unmeasured: "Only the size-limit checks are shown: {coverage_note} The beta, Sharpe, volatility, drawdown and tail-risk cards need the whole book measured." Build failed: "Only the size-limit checks are shown: the portfolio risk metrics couldn't be computed in 🏠 Home's last build. Revisit 🏠 Home to retry the beta, Sharpe, volatility, drawdown and tail-risk cards." Empty concentration list adds: "No sector is at {SECTOR_ELEVATED:g}% or more and no single name is at {SINGLE_NAME_CEILING:g}% or more." (built by the module; the app never compares).
- **Header shorts:** "de-risk check couldn't run" / "de-risk check couldn't fully run" / "exit check couldn't fully run" / "{n} sell checks couldn't fully run"; Home "⚠️ Act Today — " + short; dock "⚠️ " + short.
- **Depth-only item text:** reuse `protective_coverage.email_lines(None, lane="premarket", deterioration_basis="depth_only")[0]` verbatim (one wording source).
- **Short-history wording (3).** display_line: "⚠ VIX couldn't be read and the S&P 500's history was too short for the {trend_ma}-day check this session, so the market regime is unknown. The book half of this posture is shown; no risk-off action is armed on missing data." unread_phrase: "neither VIX nor a long enough S&P 500 history". regime_unread (both): "Risk-off de-risk check couldn't run: VIX couldn't be read and the S&P 500's history was too short for the {trend_ma}-day check today, so the market regime is unknown. " + the existing book clause + advice.
- **Signals (U7):** "⚠️ No signal-driven actions, but this is not an all-clear: today's Brief says the {short} (see 🏠 Home)."; with n items "… says {n} sell checks couldn't fully run …".
- **Snapshot.** Prompt block: "Sell checks that couldn't run today (say this in the narrative; today is not an all-clear):" then "- {text}". Card: the empty Act Today text becomes "No trades today per the Brief, but this is not an all-clear: some sell checks couldn't run (listed below).", followed by a block titled "Checks that couldn't run".
- **Young holdings.** Email, one name: "ANT: 11 sessions of price history, fewer than the 50 the deterioration exit check needs, so no trend-break or lagging-the-market exit can fire on it yet." Several: "ANT (11 sessions), XYZ (30 sessions): fewer than the 50 sessions … on them yet." Unranked: "Not ranked for today's de-risk trim: ANT (10 daily returns; a beta needs 20). Review it yourself alongside the de-risk cards." (cause unknown: "ANT (its beta couldn't be measured)"; Home prefixes "🛡️ "). Log: "young coverage: deterioration_unassessed=ANT(11/50) beta_unmeasured=ANT(10/20)" or "young coverage: none".
- **Forward sim:** "🛡️ Risk-off overlay: **unknown** — {Unread phrase} couldn't be read this session, so whether this scenario would arm the overlay can't be said (not “it would not”)."
- **Benchmark notes.** Kept (tripped): "VIX's latest reading ({v:.1f}) is from Mon Nov 30, 2 sessions old; today's risk-off call uses it. Check today's VIX before acting on a de-risk trim." S&P: "The S&P 500's latest close in the {trend_ma}-day check is from Mon Nov 30, 2 sessions old; …". Dropped (clear): "VIX's latest reading is from Mon Nov 30 (2 sessions old), so it isn't treated as today's." Dates `f"{d:%a %b} {d.day}"`.

## Risks and coordination

- **Partial-list trap:** the concentration list goes only into `_concentration_recs_cache` and the Brief; `_risk_advisor_recs_cache` / `_risk_high_alerts_cache` stay None when unmeasured, so the Watchlist risk caution, the Portfolio Overview beta / Sharpe cross-check and the nav badge are unchanged and still truthfully say they can't run.
- **Memo:** the concentration cards depend only on holdings and prices (already in the signature). Each schema bump is its own chunk; grep tests for `_SYNTH_SCHEMA_VER = 5` at every bump.
- **Correlated Yahoo outage:** after C4b, Home shows amber lines instead of crashing / going offline; up to three lines on a bad morning, each naming its cause.
- **File overlap with BuyWindowSplit 1a-ii / 1c / 1b** (`app.py`, `daily_briefing.py`, `cron_runner.py`, `headless_alert_engine.py`): commit sequentially, never interleave.
- **decision-consistency Phase 1** should register `sell_check_notice` as the one source for "not an all-clear" on Home, Summary, the dock, Signals and the snapshot.
- **Calm posture:** young holdings never change the header or send an email on their own; only today's data failures step the header down.
- **Siblings named, not fixed:** unguarded `_cached_spy("6mo")` raises in AI / analytics paths (`app.py:13485` exit challenge, `:12156` entry debate, `:25285` attribution); the cron Brief's `risk_recs=[]` (`headless_alert_engine.py:1007`) so the emails never carry the cap cards (known, `cron_runner.py:2797`); the depth-only sentence says "couldn't be read" even for a short frame.
- **Side discovery (registered as RiskAnalysisUnclassifiedKeyError):** the unclassified-holdings LOW rec has no `institutional_lens`; Risk Analysis' STEADY expander indexes it.

## Tests (failing test first)

- **C1:** fixture grid, measured metrics → `build_risk_advisor_recommendations` output identical before / after the move (types, order, every field). Boundaries: sector 24.99 → nothing, 25.0 → MEDIUM, 34.99 → MEDIUM (not HIGH), 35.0 → HIGH (corrected 2026-12-03: the planner's "34.99 → nothing" missed `SECTOR_ELEVATED`); single name 14.99 / 15.0; "Other" excluded; None for empty `port_df` / value ≤ 0; `[]` when nothing breached. Same-day BUY, ET time context: a buy at 21:30 ET 12-02 (UTC 12-03) is not "today" on 12-03; 00:30 ET 12-03 is; a Friday buy viewed Saturday is not; DST day 2027-03-14; a trade imported a day late is not today.
- **C2a:** `port_risk` None → a 35.0% sector gives the Act Today Hard Cap card and a 15.0% name the Tune-up single-name card; the three `tuneup_note` branches; measured `port_risk` → Brief identical to before; cron `risk_recs=[]` unchanged; `trim_unscored` lists an unscored member; `risk_advisor_recs` / `risk_high_alerts` stay None when unmeasured; concentration recs equal `filter(full)` when measured.
- **C2b:** AST pins: both Brief calls pass `concentration_recs=`; both publish sites set `_concentration_recs_cache`; the key is in coord_freshness and the `aa` / `ra` maps.
- **C3:** banner unmeasured / failed / missing; plan view full / partial / empty / both None; AST: Signals reads `_concentration_recs_cache`, and "the last computation attempt failed" exists only in the module.
- **C4a:** item order; shorts per kind; legacy `risk_off_unchecked` without `short`; VIX unread + 199-bar SPY → the new wording, never "Neither … could be read"; arming unchanged on the existing SPY × VIX grid.
- **C4b:** `spy_df` None or 20 bars → `deterioration_basis == "depth_only"`, 21 → "full"; dock legacy vs new digest; AST: no bare `_cached_spy(` among the Home Brief / `deterioration_signals` args, and `_synth_sig` contains `deterioration_basis(`.
- **C5:** 49 bars → unassessed and `assess_holding` None on a crash frame, 50 → assessed; 19 / 20 returns boundary; invariant `derisk_armed` True exactly when `assess_risk_off_derisk` is non-empty on a fragility × SPY × VIX grid with a qualifying name; a young-only premarket sends no email and stays green; plurals; pin `TECHNICAL_MIN_BARS >= DETERIORATION_TREND_MA`; a Saturday visit doesn't change the bar count.
- **C6:** prompt and card list the items and the hash changes with them; Signals clear → amber only when the brief state is "ok"; act / offline unchanged.
- **C7:** `posture_icon` ❔ for partial / not measured; forward sim with VIX None and a non-tripping trend → "unknown", never "would not arm".
- **C8 time-context matrix:** Mon 2026-11-30 premarket / last bar Fri 11-27 (half day) → fresh; Fri 11-27 after Thanksgiving / Wed 11-25 → fresh; Tue 2027-01-19 after a Monday holiday / Fri 01-15 → fresh; Saturday / Friday → fresh; Sunday / Thursday → 1 session old; trading day after close / yesterday → fresh; in session / today → fresh; DST 2027-03-15 tz-aware bars → correct ET dates; RangeIndex frame → undated, not flagged. Invariant on the full grid: `risk_off_regime(effective)[0] == risk_off_regime(raw)[0]`; a stale tripped leg is kept with the note; a stale clear leg becomes unread.

## Owner sign-off

No new constant anywhere (U6 is zero tolerance against an existing anchor). Risk-off arming is unchanged by every chunk. Every chunk touching a gate file or decision surface needs an Opus reviewer "SHIP, 0 blocking" (C1 with C2a, then C2b, C3, C4a with C4b, C5, C6, C7, C8).

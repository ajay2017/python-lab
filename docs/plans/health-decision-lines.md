# HealthOtherDimensionCopy: 🏆 Health states the app's decisions

**Status:** 2026-12-25: **C1 BUILT `0b1312ad` (lane B; Opus FIX-FIRST r1 → `sector_cap_cover.plan_rows`, then SHIP, 0 blocking); C2 app.py with lane A, one push; C3 docs (F-384) written.** Earlier: Opus planner pass done (claude-opus-5-5, PROCEED). Adversarial Opus pass done (claude-opus-5-5, SPEC NEEDS CHANGES): its changes are ADOPTED in "Adversarial pass" at the end and **supersede the sections above where they differ** (lead code-checked the two money findings: `act_sell_cover` never counts Act kind `risk` as a sale, act_sell_cover.py:28-32; the sector-trim plan ranks lowest composite first, concentration_recs.py:374-381). Owner 2026-12-25: all three defaults as recommended (decision page incl. concentration withheld; sector spread no rule; count-aware heading + decision first). Not built.

Register rows: HealthOtherDimensionCopy (M · money, re-rated 2026-12-25), HealthUnreadableAllOther (L · wording, folded in). Lanes: C1 lane B (stock_analyzer/ + tests + hook), C2 lane A (app.py), C3 lead docs. **C1 and C2 ship in one push.**

## Problem

🏆 Health's "Priority improvements" lines come from `portfolio_health._IMPROVEMENT` (stock_analyzer/portfolio_health.py ~316-365): four dimensions × low / mid advice strings. The Beta / Fragility line ("Reduce high-beta exposure before the next entry, or review the exit advisor for trim candidates.") proposes a sale the app has not made, beside 🔗 Risk Analysis's "No beta trim today" and 📈 Grow Today's beta hold on MU / SPCX / AVGO. Signal Integrity, Sector Balance and Diversification lines are instructions with no decision. F-383 fixed only the concentration line.

Correction to the starting brief: the F-383 concentration line is built inside portfolio_health (`_build_improvements` calls `sector_no_trim.health_line(detail)` from the page's own frame, portfolio_health.py ~470-473). The other four lines' decisions live in 🏠 Home caches, so they must be passed in from app.py: new wiring, not a copy of F-383.

## Per-dimension decision source and wording (planner draft; adversarial pass pending)

### factor_exposure ("Beta / Fragility")

Owner: sell side `tuneup_decision.decide` (tuneup_decision.py:183-240): the app's only beta sale is 🏠 Act Today's risk-off trim (fragility severity caution / fragile in a risk-off market, exit_advisor.py:694-711). Add holds: `tuneup_decision.beta_card_view(...)["hold_line"]` (tuneup_decision.py:296-300; G-01 names from the raw rec). OK beta: `risk_card_decision.ok_caption` (risk_card_decision.py:301-315). app.py already builds the decision as `_ra_beta_decision(rec, read)` (app.py:7097-7112) over `_verified_act_today_read()` (app.py:6801).

Line = the text 🔗 Risk Analysis states:
- F1 HIGH / MEDIUM beta rec: `beta_card_view(rec, dec)["decision"]` + " " + `hold_line` when present (no margin-call line; that's leverage).
- F2 `ok_beta` rec: `ok_caption(ok_rec, beta_decision=dec)`.
- F3 recs a list with no beta / ok_beta rec (beta unmeasured): `dec["text"]` + " Portfolio beta couldn't be measured in 🏠 Home's last build, so there is no beta add decision here." Never "no adds held" (G-06 holds high-beta adds as BETA_UNKNOWN, daily_briefing.py ~1434-1435).
- F4 recs None: `dec["text"]` + " The risk cards couldn't be built from 🏠 Home's last check, so there is no beta add decision here."
- In F3 / F4 an unread decision text stands alone. `refresh` = (dec state == "unread"). The rec must be the unstripped `_risk_advisor_recs_cache` item.

### diversification (correlation)

Owners: the G-39 group cap, worded by `cluster_watch.group_line(read, budget, today)` (cluster_watch.py:253), read via `group_cap_surfaces.read_from_cache(get_or_offline(_group_cap_cache), today_et, epoch)`; G-25 / G-26 add pauses via `cluster_watch.add_blocks_from_cache(get_or_offline(_corr_add_blocks_cache), today, epoch)` (cluster_watch.py:306). No sale on correlation, by policy.

Line = `group_line(...)` verbatim, then one pause sentence:
- P1 view unread: "No correlation add-pause decision today: {view['reason']}." (reason `budget_view.HOME_NOT_LOADED_WHY`, budget_view.py:660)
- P2 either map None: "📈 Grow Today holds every add until the correlation check can run." (rests on `corr_add_unread.decide`, daily_briefing.py:1432; verify with the wiring flag Home passes)
- P3 both maps {}: "No add is paused for correlation today."
- P4 entries: "📈 Grow Today pauses adds on {A, B and C} for correlation today." (thin entries count as paused)
- P5 malformed: "No correlation add-pause decision today: the check didn't complete."
- `refresh` False (texts already name Home).

### signal_integrity

Owners: sales = 🏠 Act Today's view cover, `act_sell_cover.view_sell_cover` / `cover_for` (act_sell_cover.py:191-224; covers sell_signal F-370, deterioration, exits, risk-off; conditional items excluded via `conditional_exit.is_conditional`, `report_window.is_conditional_trim`). Adds = `daily_briefing._add_entry_ok` requires Score ≥ COMPOSITE_BUY (daily_briefing.py:825-836); the pick lane's `min_score` ≥ COMPOSITE_BUY (daily_briefing.py:1662).

Line, sale sentence first, from the below-Buy / unscored lists computed once (one `>= COMPOSITE_BUY` comparison, shared with `_signal_integrity_score` via an exported `portfolio_health.below_buy_lists(port_df)`) plus the verified read:
- S0 lists unreadable: "No score decision here: your holdings' scores couldn't be read."
- S1 none below: "No sale for score today: every holding scores {COMPOSITE_BUY} or higher, the score 📈 Grow Today's adds need."
- Sale sentence, book CURRENT and view online: all below-Buy sold → "🏠 Act Today sells {sold} today."; some → "🏠 Act Today sells {sold} today and none of the others."; conditional → "… has a conditional sale on {cond} (🏠 Home states the condition)"; none → "🏠 Act Today sells none of them today."
- CHANGED / UNREAD → `stale_withhold.text(reason, noun="sale")`, refresh True. Read None / OFFLINE / view offline → `stale_withhold.text("offline", noun="sale")`.
- Add sentence, always after: "📈 Grow Today adds nothing to {under}[ or to {unscored} (no score)]: it adds only to a holding scored {COMPOSITE_BUY} or higher."
- On a CHANGED book withhold at book level (fails closed); per-name relay is a later improvement.
- Read the view's `active` bucket through `view_sell_cover`, never raw `act_today` / `review_list` (feedback_brief_act_count_source).

### sector_balance

Owner: none. No Grow Today or Act Today rule reads sector spread. The only buy toward an underweight sector is 📡 Signals & Advice → 🧩 Diversification's ADD list (portfolio.py:2562-2590, sectors under `DIVERSIFY_ADD_SKIP_PCT`), called only after `redeploy_buy_check.decide` passes.

Line (fixed): "No trade for sector spread: 📈 Grow Today doesn't rank or size a buy for how many sectors you hold, and 🏠 Act Today sells nothing for it. A buy in one of the diversifying sectors under {DIVERSIFY_ADD_SKIP_PCT:g}% of your holdings is called on 📡 Signals & Advice → 🧩 Diversification, only after Grow Today's buy checks pass." (Removes the bare "15 %" literal, sweep #65.)

## Three states

Every line is `{"text", "refresh"}`; every cache read with `get_or_offline`. Staleness after a trade is built into each source (`decide` unread state; `read_from_cache` / `add_blocks_from_cache` check ET day and epoch; the verified read's book state via `stale_withhold.unread_reason`). A missing or malformed line → "No {noun} decision here: this check couldn't run.", never blank, never the old copy. Health publishes nothing (no `coord_freshness` registration).

## Modules and signatures

- New pure `stock_analyzer/health_decisions.py` (lane B): `beta_line(recs, beta_decision)`, `correlation_line(group_read, add_view, budget, today)`, `score_line(...)`, `spread_line()`, `offline_line(dimension)`, `build(*, recs, beta_decision, group_read, add_view, budget, today, read, port_df)` → `{dimension: {"text", "refresh"}}`. Never raises; thresholds only from constants. Add to `_GATE_FILES` with its reason in docs/review-policy.md.
- `portfolio_health.py`: delete `_IMPROVEMENT` and the `score < 40` bucket; `compute_health_score(..., decision_lines=None)`, `_build_improvements(scored, sub_scores, decision_lines)`; concentration unchanged; other lines from `decision_lines[key]` else `offline_line(key)`, carrying `refresh`; `_signal_integrity_score` detail gains `below_buy`, `unscored`; `_build_specific` formats thresholds from detail, not "(≥65)" / "(<44)".
- Grade and score unchanged; no constant added or changed.

## Siblings (fix the class)

Fix now: (1) the 8 `_IMPROVEMENT` strings; (2) the bucket literal 40; (3) `_build_specific` literals; (4) app.py:28997 heading "Priority improvements" → "Today's decisions on the two lowest scores"; (5) app.py:28999-29003 unreachable success box → "No decision: no dimension could be scored."; (6) app.py:29008-29014 `_ph_dest_page`: sector_balance → "📡 Signals & Advice", signal_integrity → "🏠 Home"; (7) app.py ~28845-28853 `_ph_dim_notes` (factor_exposure rule sentence; signal_integrity rule replaces the "erodes long-run returns" line; concentration literals from constants); (8) decision line above the fact box (incl. F-383's); (9) User Guide app.py:51249 moves Health to the decision list; (10) requirements F-182 ("awareness only — never gates") and docs/user-manual.md:163. Mechanical guard: add "the exit advisor for" to `_DISCLAIMER_PHRASES` (scripts/check_antipatterns.py:248).

Log, don't fold (lane A, other pages): BestPracticeAdviceCopy (M · money: app.py:28382, :28657, :28700, :29648 "Best practice would …" rotation / trim advice); SectorGapsNoDecision (L · wording: app.py ~26093-26097). Already logged: risk_off_check.py:40 `_ADVICE`, benchmark_age.py:155 → DeRiskUnreadYourself; trade_review / trade_analytics / perf_advisor / recommendations_history coaching → sweep #65.

## HealthUnreadableAllOther (folded)

`raw_sector_pcts` returns {} for "no real sector" and None for "unreadable" (concentration_band.py:51-84); portfolio_health.py:132 collapses them. Add `detail["sector_no_real"] = (_raw == {})`; `sector_no_trim.health_line` with that flag and a readable name band: name UNDER → "No sector or single-name trim or hold: none of your holdings has a sector set yet, so the {35}% sector cap has nothing to measure, and your largest name ({n}, {w}%) is under the {15}% single-name cap."; name TRIM / AT_CAP → existing name sentence + " No sector trim or hold: none of your holdings has a sector set yet, and a holding without one is outside the {35}% sector cap."

## Commits

- C1 lane B: health_decisions.py (new), portfolio_health.py, sector_no_trim.py, stale_withhold.py ("ph" `_FIGURE_SURFACES` → `DECISION_SURFACES`, :2074-2075), coord_freshness `_corr_add_blocks_cache` why-text (names 🏆 Health as a reader), `_GATE_FILES` + review-policy.md, check_antipatterns phrase, tests. Opus reviewer.
- C2 lane A: read `_verified_act_today_read()` once; `_ph_recs`, `_ph_beta_dec = _ra_beta_decision(tuneup_decision.find_beta_rec(_ph_recs), _ph_read)`; group read + add view; budget `_new_position_budget_cache`; `health_decisions.build(...)` → `compute_health_score(decision_lines=...)`; `_render_stale_refresh("ph_imp")` when any line has `refresh`; fix-now items 4-9. Opus reviewer.
- C3 lead docs: F-ID after F-383 + F-182 edit, architecture Health section, coordination-caches readers, user-manual, bug-register (close both rows, log the two new), live-checks leg, shipped-log.

## Tests (C1 / C2)

beta_line: relay parity with `risk_card_decision.banner_view(...)` for HIGH / MEDIUM / OK (`called` None); no_trim / risk_off (act / done / held) / act_sells_subject carry the hold line; unread → stale text alone, refresh True; F3 / F4 never claim "holds no adds"; junk never raises. correlation_line: at / under cap / no group start with `group_line(...)` verbatim; P1-P5 with the real cache readers incl. old-epoch / other-day → unread; thin entry paused; `corr_add_unread.decide(None, {}, <Home's flag>)` is not None. score_line: Score == COMPOSITE_BUY not listed, − 0.01 listed, NaN unscored; CURRENT sold (sell_signal, risk_off_derisk) named sold; watch-the-close / report-day MAYBE → conditional, never sold; only an above-Buy name sold → "none of them"; CHANGED / UNREAD → stale, refresh True; offline → offline, refresh False; invariant: every ticker said sold is a `view_sell_cover` key; claim pin `_add_entry_ok` False at COMPOSITE_BUY − 0.01, True at COMPOSITE_BUY, `COMPOSITE_BUY_FLAT_DAY >= COMPOSITE_BUY`, an ETF row. spread_line: formatted from the constant (monkeypatch); claim pin: no ADD rec at exactly DIVERSIFY_ADD_SKIP_PCT, one just below. portfolio_health: `_IMPROVEMENT` gone; actions = `decision_lines[key]["text"]`, missing / None / non-str → `offline_line`; same text at scores 10 and 90; overall / grade / sub_scores identical with and without `decision_lines`; phrase guard (no "exit advisor", "Review the", "consider", "Avoid adding", "favour", "Prioritise"); `_build_specific` monkeypatched thresholds; refresh carried; all-"Other" → new sector_no_trim text, None read stays unreadable. stale_withhold / banner: "ph" in `DECISION_SURFACES` (update test_a6_c11_banner.py:45, :477-491, :681). coord_freshness: update the pinned why string (test_group_cap_c4c.py:453); "ph" not added to SURFACE_KEYS. Lane A AST: `decision_lines=` pinned, `health_decisions.build` and `_verified_act_today_read` called once, dest map, heading text.

## Owner defaults (planner recommends yes to each)

1. 🏆 Health becomes a decision page in the A6 banner (after a trade the page-top line becomes "No decision below from 🏠 Home's last check…" with the Refresh button).
2. Sector spread stays "no rule" (making it a Grow Today ranking input would be new policy; the ~2027-02-15 strategic review if wanted).
3. Heading rename and decision-above-facts order.

## Risks

One push for C1 + C2 (C1 alone makes every non-concentration line read "couldn't run"). Recheck before building: "Grow Today adds only to holdings scored 65+" must hold on every held-add path; if one bypasses `_add_entry_ok` / `min_score`, the wording changes, not the gate.

---

# Adversarial pass (Opus 5.5, 2026-12-25): SPEC NEEDS CHANGES, adopted

These supersede the sections above where they differ.

## Kept
1a Grow Today adds only to a holding scored ≥ COMPOSITE_BUY (every held-add path goes through `_add_entry_ok`, daily_briefing.py:825-836; FLAT_DAY gates new picks only; ETF lane drops held groups :2455; Analysis / Rebalancer relay; Diversification ADD excludes held, portfolio.py:2566; cron calls the same builder). 1b the only beta sale is the risk-off trim. 1c P2 holds (Home passes `corr_gate_wired=True`, app.py:9919 / :10422; keep the "📈 Grow Today" scope, never "the app"; the cron builds no maps). 1d Grow Today doesn't rank by holdings' sector count (`_sector_bonus` reads today's leading sectors). F1-F4 beta states. The concentration-line correction. The unreachable success box.

## Changed (binding)

1. **Signal-integrity sale sentence (money).** Do NOT build it on `act_sell_cover.view_sell_cover`. Per below-Buy name, take the sale state from the existing per-name owner `held_sell_relay.decide(read, t, signal)` (F-382: conditional, withheld score, Sell-signal MODE_UNREAD / no-card → "No decision on X's Sell signal", CHANGED-book rider). Word exits vs trims apart ("exits A … trims B", the risk_card_decision split :225-228); a 25% trim never reads as a full sale. Add the sector-trim-plan clause from the verified view's `risk` / `sector_concentration` flag via `sector_cap_cover.decide(flag, cover)["candidates"]`: "🏠 Act Today's {sector} trim plan, which trims the lowest-scored names first, includes {names} (its size is on 🏠 Home)." Add the Hold-zone sentence: "No sale for score on {names}: they score from {COMPOSITE_HOLD} to under {COMPOSITE_BUY}, above the {COMPOSITE_HOLD} line where 🏠 Act Today's Sell-signal trim starts."
2. **S1** ("every holding scores {COMPOSITE_BUY} or higher") only when below == [] and unscored == [] and the book is CURRENT. **Add sentence** only on CURRENT; on CHANGED / UNREAD the stale text stands alone.
3. **Correlation P3 / P4 (buy).** `_corr_unmeasured` also holds a holding in `corr_coverage["left_out"]` with no entry in either map (daily_briefing.py:1301-1329). C1: `cluster_watch.add_blocks_cache_entry` carries the raw left-out list (`corr_window.raw_left_out`); C2: the publish (app.py ~11257) passes it. P3 / P4 name them: "📈 Grow Today holds adds on {names} until their correlation with your other holdings can be measured; no other add is paused for correlation today." P4 dedupes and sorts across both maps plus left-out.
4. **P1 and `group_line`'s unread tail:** when the verified read is CHANGED / UNREAD use `stale_withhold.text(reason, noun=...)` with refresh True; HOME_NOT_LOADED_WHY only for a CURRENT read with a stale-epoch / other-day cache. Don't relay "Every buy and add waits until it can." on Health.
5. **Concentration line withheld** on CHANGED / UNREAD via `stale_withhold.text(reason, noun="concentration")`, refresh True (Health becomes a decision page; the F-383 line reads Home's pre-trade frame).
6. **Sector-spread line** (the "only buy" claim was false: 🏠 Home's sector-trim Rebalance plan also redeploys into under-represented sectors, concentration_recs.py:371; the ADD check is `redeploy_buy_check.decide` lane "watchlist", not Grow Today's checks): "No sector-spread trade: neither 📈 Grow Today (the app's buys) nor 🏠 Act Today (its sales) has a rule on how many sectors you hold." (VOLATILITY_TEXT precedent, risk_card_decision.py:80.) No pointer.
7. **Beta OK parity test** compares against `ok_caption(ok_rec, beta_decision=dec)` (`banner_view` ignores OK recs). Keep ACT_SELLS_TEXT verbatim for parity.
8. **Heading:** count-aware, no "Today's": "The app's decisions on your two lowest-scoring dimensions" / "… on your lowest-scoring dimension" (`scored[:2]` of available dimensions can render one line).
9. **Grow Today icon:** one icon on the page (sector_no_trim.py:206 says "🏠 Grow Today", new lines "📈 Grow Today"); align to 📈.
10. **Factor dim note** (app.py ~28846-28848) "In a routine -10% pullback a fragile book can fall 2-3x that" → f"Fragile means portfolio beta at or above {PORTFOLIO_BETA_CEILING:.1f}: in a {abs(FRAGILITY_PULLBACK_PCT):g}% market pullback the book falls about beta times that." Gauge note "A" (app.py ~28762) "maintain this discipline as your book evolves" → fix now (coaching).
11. **User Guide:** the Health expander (app.py ~51841ff) too, not only the :51249 list.

## New rows to log (C3)
HealthDynamicsVerdictLabels (M · money wording: Portfolio Dynamics donut ~29278-29285 and scatter hover "Verdict: EXIT" from `compute_portfolio_dynamics`, portfolio_health.py:639-646, say EXIT where Act Today's call is a 25% trim; relabel as score zones); BestPracticeAdviceCopy (M · money, planner list) + sibling Rebalance plan "the final call is yours" (app.py ~16201-16205); SectorGapsNoDecision (L); SellRelayMissesSectorPlan (L · money: `held_sell_relay` F-382 Diagnostics and the `risk_card_decision` Sharpe relay also miss the sector-trim `risk` card's members). Weekend "pauses adds … today" on a Saturday Home build: named for the reviewer (pair_line parity), not fixed.

## Tests added / changed
OK parity vs `ok_caption`; a below-Buy name in today's sector-trim plan is never "none"; Sell-signal MODE_UNREAD / no-card → "No decision", never "none"; an exit reads "exits", a 25% trim never a full sale; a left-out young holding with both maps {} is named held; S1 absent when unscored non-empty or CHANGED; concentration on CHANGED = stale text; update test_portfolio_health.py:469-486 (`_IMPROVEMENT` refs).

## Cross-lane
App.py AST pins ship in C2, not C1. test_health_score_corr_wiring.py `decision_lines=` pin in C2. C1 stays uncommitted until lane A's C5c is pushed; then C2 on C1's tree; commit C1 then C2; one push outside the cron windows. C1 now also touches `cluster_watch.py` (`add_blocks_cache_entry` left-out field).

# B1 — A "watch the close" stop is a conditional exit, not a sale

**Status (2026-12-13, evening): DONE, C1–C7 shipped** (`27a176fc` C1, `369fe88d` C2 + `46eab0aa` C3a pushed together, `283a402f` C3b–C5, `3ab66f8e` C6, C7 docs; every chunk Opus 5.5 SHIP, 0 blocking, after FIX-FIRST rounds on C1, C3a, C3b–C5 and C6). Requirements F-337. Residuals in docs/bug-register.md (R10): WatchCardSellAllAfterTrim, TradeReviewWatchCloseCompliant, SignalsStopRuleFolded, ExitBoxHeaderWatchOnly; ReduceCallFirstItemHides partly; AfterHoursQuoteBreach waits for the Mon 12-14 after-16:00 ET quote probe. Live check owed: Home and the morning email on the first watch-the-close day.

**Status (2026-12-13, afternoon): DESIGNED; owner answered Q1 = yes, including deterioration TRIM, and Q2 = (a) no button (2026-12-13). C1 next.** Opus planner (claude-opus-5-5) verdict PROCEED WITH CHANGES at HEAD `9ab266f4`. Lead spot-checked the core claims against HEAD (`sell_card_owner.owner_kind` order, `stop_breach_timing.is_watch_close`, `risk_off_pool.full_exit_names`, `act_sell_cover.item_covers`, app.py movers badge and Log-this-sell sites, `_SYNTH_SCHEMA_VER` 63). Nothing built yet.

Register rows: StopIntradayHidesExit, ExitBoxIntradayLabel, RaSectorCapCoverParity (docs/bug-register.md). AfterHoursQuoteBreach is not designed here (needs a live quote probe after 16:00 ET on a trading day). Batch order: docs/reviews/2026-12-13-register-reassessment.md (B1). Line numbers below are the planner's at `9ab266f4`; re-locate them at build time.

The planner's design follows as it reported it, edited only for layout.

---

## Changes to the rows' framing

1. Not an inline `is_watch_close` check at each site: one pure predicate and one ownership fold in a new module, with every "is this a sale today?" reader routed through it.
2. Moving the cover rule (`risk_off_pool.full_exit_names`) automatically changes the Review lane, because that rule is the one full-exit set the Review lane also reads. So the BriefBreachRestore duplicate guard below is required, not optional.
3. C2 and C3a change money-moving behaviour; they wait for the owner's Q1.

## Core policy

**Question.** While a stop is WATCH_CLOSE (below the stop only on today's live price, with the last close above it), what is the card?

**Recommendation: a "conditional exit". It still shows, still blocks buying, and sells nothing today.**

- **Still a stop card.** It stays in Act Today; it still blocks adds, orphan size-ups and Rebalancer adds (`decision_bucket._REDUCE_ACT_KINDS`, `reduce_call_items`, `add_blocking_cards` unchanged); it is still demoted to Resolved on recovery (`act_today_view._demote`) and re-timed by `breach_retime`.
- **Never a sale.** Wherever the app asks "is this name sold today?" the answer is no: card ownership against a definite same-day sell; covering or netting another trim (risk-off pool, macro pre-event trim, sector-cap netting, Tune-up / Risk Analysis / Rebalancer deferral, Review-lane earnings-week and weak-large trims); the 🧾 Summary EXIT bucket and the position badge; "has a sell in today's Act Today call"; the movers "SELL SIGNAL" badge; the email "Sell" / "STOP BREACHED" labels; the 📒 Log-this-sell record.
- **Ownership: definite beats conditional.** Order: stop (definite) > deterioration EXIT > Sell > deterioration TRIM > stop (conditional). When a definite same-name sell exists it owns the card, and the stop's watch-the-close sentence rides on that card as one line (the `sell_also` precedent).
- **The close / next-open transition needs no new code.** Home's memo signature carries the session phase (app.py:8447), so Home rebuilds after 16:00; `stop_breach_timing.decide` then returns NEXT_OPEN for any breach, a sale, and the stop owns again. Next morning: a close below gives TODAY_OPEN (sale); a close above with a pre-market dip gives WATCH_CLOSE again. A memoized WATCH_CLOSE card read after the close on another page stays conditional (`breach_retime._new_timing`, the retime-keeps-conditionals lesson), which is honest: that page hasn't read today's close.
- **Unknown timing fails toward a sale (today's behaviour).** Only `when == WATCH_CLOSE` is conditional. These stay a sale: breach_timing None, missing or malformed; NO_CLOCK; CHECK_CLOSE (its directive says "sell now if…"); TODAY_OPEN, NEXT_OPEN, SELL_NOW. `is_watch_close` already returns False on anything invalid, so CHECK_CLOSE and legacy cards are unchanged.
- **Awareness cards stay behind a conditional stop card, unchanged:** critical news (daily_briefing.py:3772 `_carded`, consolidation `_MECHANICAL_KINDS` :3918), the deterioration WATCH (:4143 `_act_sell_tickers`), the news WATCH (:4611, :4948 `_actioned`). They are not sales; BriefBreachRestore restores them on recovery.

## The shared predicate: new gate file `stock_analyzer/conditional_exit.py`

Pure, never raises, no new constants.

- `STOP_WATCH = "stop_watch"`: a pseudo-kind label, not a threshold.
- `is_conditional(item) -> bool`: only a dict with `kind == "stop_breach"` and `stop_breach_timing.is_watch_close(item.get("breach_timing"))`. Brief items and engine alerts both use the key `breach_timing`.
- `sale_kind(item) -> str | None`: STOP_WATCH for a conditional item, else `item.get("kind")`. STOP_WATCH is in no sale set, so the frozensets and their parity tests stay untouched.
- `conditional_tickers(items)` / `definite_breach_tickers(items)`.
- `rider_text(timing)`: "The stop is below on today's price only, not at a close: " + `stop_breach_timing.clause(t)`. No `$`, `**` or share count (safe for Hide values and raw HTML).
- `fold(items)`: for each conditional stop whose ticker has an owner picked by `sell_card_owner.owner_kind(..., breach_conditional=True)`, drop the stop item, return a copy of the owner with `stop_watch = {"breach_timing", "text"}`, append the text to the owner's `trigger`. On any exception return the items unchanged (the consolidation keeps the critical stop card, today's behaviour).
- `mover_badge(item) -> "sell" | "risk" | "act"`: today's substring rule with a conditional item mapped to "act".
- `sell_log_offer(item) -> {"shares", "caption"}`.
- Import cycle: `stop_breach_timing` imports `stock_analyzer.data`, and `decision_bucket` (light) will import `conditional_exit`. Import `stop_breach_timing` lazily inside `is_conditional`, as protective_resend.py:246 does. Check with `python -c "import stock_analyzer.decision_bucket"`.

## Sites to change ((G) = gate file)

**Ownership (StopIntradayHidesExit core)**
- `sell_card_owner.py:75-89` (G): add `breach_conditional: bool = False`; order definite stop > EXIT > Sell > TRIM > conditional stop; update the module doc (:10).
- `daily_briefing.py` (G): :3552 `_breached_now` becomes the definite set, with a separate conditional set; :3562 guard (skips before `owner_kind`) excludes conditional items; :3564-3566 and :3605-3607 pass `breach_conditional`; :3597 / :3601 `_existing` guard excludes conditional items; call `conditional_exit.fold(items)` after section 2.5 (:3709), before 2.6. The Sell card's trigger (:3585, "if price is also below stop, exit fully") contradicts F-335 on a conditional stop: use a variant "exit fully at {next open} only if it closes below the stop".
- `headless_alert_engine.py:617` (G): `reduced.add(t)` only for definite stops; :732 skip only on the definite set; the same `fold` after step 2, before step 3 (Home / email parity).

**Sale / cover readers**
- `act_sell_cover.py:96-107 item_covers` (G): a conditional item returns `{}`. Follows: `view_sell_cover` and `act_sell_mention.verified_sell_cover` (app.py:6137 `_verified_act_today_sell_cover`: Catalyst Watch, Signals, Analysis Trade Plan, Risk Analysis, Rebalancer); `sector_cap_cover.decide` netting (a conditional member is no longer netted out of the sector trim; money-moving); the Tune-up deferral (daily_briefing.py:5493); the macro trim cover (:4719) and `_rewrite_macro_affected` (:5456); `act_name_collapse` (risk-off stands beside a conditional stop, no longer folds into it); `risk_off_pool.settle_brief` beside note.
- `held_trim_owner.py:55-67 brief_sell_names_ticker` (G): same predicate (membership is test-asserted equal to `item_covers`).
- `risk_off_pool.py:57-77 full_exit_names` (G): skip conditional items. Follows: risk-off exclude on Home (daily_briefing.py:5379) and email (headless_alert_engine.py:761); the earnings-unconfirmed caption (:3383); `_review_list._full_exit_tickers` (:4168), so earnings-week and weak-large trims are built on a conditional name (:4392, :4530).
- `breach_recovery.py:78-108 alternates_for` (G): add `conditional=frozenset()`; for a conditional owner ticker keep only the review items the stop card hides (DETERIORATION_WATCH, `watch_kind == "news"`, the act critical_news), or a recovery restores duplicate earnings / weak-large trims. `daily_briefing._breach_alternate_pass` (:5093-5107) passes `conditional_tickers(act)`.
- `broker_qty_check.py:248-268 item_has_size` (G) uses `sale_kind`; callers pass `sale_kind(item)` to `card_line` (app.py:14159-14162, headless_alert_engine.py:826-827). STOP_WATCH gives None: no line, never an all-clear.
- `decision_bucket.py:297-306 bucket_act_by_type` (G): `sale_kind`, so a conditional lands in the WATCH chip; `_card_label` :388-397 suffix "watch the close".
- `summary_view.py:457-469 _badge_label_from_reduce_call`: `sale_kind`, giving "WATCH".
- `sell_trigger_prefill.py:74-87 _text_for_item` (G): a conditional item gets "Sell trigger: stop below intraday (before the close)"; the prefix keeps the `keep_at_save` drop rules.

**app.py (render wiring only)**
- :11086-11099 movers badge: `conditional_exit.mover_badge(_mv_act)` (the map at :10815 is raw act_today, whose items carry breach_timing).
- :14256-14281 Log this sell: `sell_log_offer(_db_item)` (Q2).
- :8360 `_SYNTH_SCHEMA_VER`: 63 → 64 in C2, 64 → 65 in C3a; tests/test_act_card_earnings_rider.py:404 pins 63; grep the tests after each bump.
- :21770-21778 Risk Analysis sector card: C6.

**Email (ExitBoxIntradayLabel and siblings)**
- `protective_resend.py:49-53, 417-443` (G): box items carry `breach_timing` from the alert; `box_label(kind, timing)` returns "BELOW STOP — WATCH CLOSE" for a conditional item; hysteresis items (:431-443, breached at 08:00, no alert now) take their timing from `decide_for_row` on the lane's book row (today an 08:00 pre-open WATCH_CLOSE that drifted back inside the recovery band reads "STOP BREACHED").
- `cron_runner.py:3324-3333`: `book_gaps` / the hysteresis input carries that timing.
- `notify.py:1111`: amber for the conditional label. `notify.py:400-404, :524`: the premarket protective card headline is kind-only ("🛑 STOP BREACH"); take it from a pure label function: conditional gives "🛑 BELOW STOP — WATCH THE CLOSE".
- `morning_email.py:73-76 sell_tickers`: exclude conditional items; `subject` (:124) gains a "Watch" verb group so they still appear.

**Sibling sites left unchanged on purpose (name them in the commit body)**
- `decision_bucket._REDUCE_ACT_KINDS`, `_is_reduce`, `reduce_call_items`, `add_blocking_cards`, `suppress_orphans_under_reduce_call`, `_ACT_KINDS` classify_bucket: a conditional still blocks buys and stays in Act Today.
- daily_briefing.py :4157 `_exit_tickers` and :4234 `_breach_tickers`: unreachable (those sections only run for 0 < gap).
- `breach_retime`, `act_today_view._demote`, `breach_recovery.breach_tickers`: keyed on the stop card itself.
- `signals_headline` / `stop_breach_text` / `held_stop_view` / Analysis `act_today_precedence` and `analysis_headline`: already timing-aware. Optional, cheap: `signals_headline.brief_context` (:41-44) could count `stop_watch` carriers as active breaches, else Signals credits "the stop rule" rather than the Brief for a folded name.
- `forward_sim` (hypothetical shock); the Position Details / Analysis "📒 Sell" buttons (composite-signal based); the exit_signals capture (stops are never captured).
- Named residuals: the protective email has no Sell / TRIM alert kinds, so a conditional + Sell name emails the stop alert alone; "still open, day N" counts a conditional stop alert, as since F-335.

## Constants, caches, history tables

- No new constant; no constants.py change.
- `_SYNTH_SCHEMA_VER` bumped twice (C2, C3a).
- coord_freshness: no new key, no registry change (`_reduce_calls` membership unchanged; one owner card replaces another). Add a semantics note to docs/coordination-caches.md.
- History tables (better, no version column needed):
  - `exit_signals` (app capture, app.py:9592-9615): an EXIT / TRIM a conditional stop used to hide is now captured interactively (cron already captured it from the payload, cron_runner.py:1162).
  - A RISK_OFF row may now name the conditional name, because the risk-off pick moves.
  - `trades` (F-256): Q2. `classify_sells` matches on exit_signals plus `trigger_type == STOP_HIT` (self_track_record.py:693-709), not on followed_intent, so the harm today is `followed_intent="yes"` and trigger RECOMMENDATION recorded for a sale the app said to wait on.
  - Protective `alert_state` rows 1 and 10: keys change on fold days (`stop_breach:T` → `deterioration_exit:T`), one re-send; the fail direction allows a duplicate.

## Commit plan

1. **C1** conditional_exit.py + `owner_kind` parameter + tests (Opus). Files: new `stock_analyzer/conditional_exit.py`, `sell_card_owner.py`, `.claude/hooks/pre_tool_checks.py` (`_GATE_FILES` 179 → 180), `docs/review-policy.md` (reason line, same commit), tests. Nothing wired.
2. **C2** Brief and email ownership (Opus). `daily_briefing.py` (sections 2 / 2.5 guards, fold, conditional Sell trigger), `headless_alert_engine.py` (reduced set, fold), app.py :8360 → 64, the pinned test.
3. **C3a** the cover map (Opus; the money-moving commit). `act_sell_cover.py`, `held_trim_owner.py`, `risk_off_pool.py`, `breach_recovery.py`, `daily_briefing._breach_alternate_pass`, bump → 65. Risk-off pick, macro pick, sector netting, Tune-up / Risk Analysis / Rebalancer deferral and Review-lane trims change on conditional names.
4. **C3b** labels and buckets (mechanical after C1; may share a review with C4–C6). `decision_bucket.py`, `summary_view.py`, `broker_qty_check.py` + its two callers.
5. **C4** app.py surfaces (track-record write path): movers badge, Log this sell, `sell_trigger_prefill.py`.
6. **C5** email (wording on gate files): `protective_resend.py`, `notify.py`, `morning_email.py`, cron_runner.py :3324-3333.
7. **C6** RaSectorCapCoverParity (mechanical, after C3a): render `sector_cap_cover.decide(_rec, _verified_act_today_sell_cover())["line"]` on the Risk Analysis sector card (app.py:21770). The raw risk_advisor rec carries the field names the Brief copies onto the flag (daily_briefing.py:3863-3889); a rec without `sector_members` falls back to `trim_candidates` + `trim_excluded_recent`; a missing `sector_value` / `trim_basis` gives "sized before the sale". When the cover is None (Home not built, stale, or an earlier day) show a new `act_sell_mention.unverified_caption("risk_sector", sector)` branch (the existing "risk" branch upper-cases its `who`).
8. **C7** docs (lead, Opus; carries policy values).

Ordering: C1 → C2 → C3a in sequence (shared daily_briefing / engine). After C3a, C4 (app.py, sell_trigger_prefill) and C5 (email files) are file-disjoint and may run as two implementers; C3b touches app.py:14159 and headless_alert_engine.py:826, so sequence it with C4 or merge it into C4; C6 after C4. One pytest at a time; no push inside a cron lane window.

## Tests

- **C1:** `is_conditional` true for WATCH_CLOSE at an open and a pre-open clock; false for SELL_NOW, TODAY_OPEN, NEXT_OPEN, CHECK_CLOSE (in session and the closed-phase retime variant), NO_CLOCK, None, a missing key, `{}`, `{"when": "junk"}`, a non-dict, WATCH_CLOSE timing on a non-stop kind, item None / str. `sale_kind` for each. `owner_kind` full truth table (definite stop beats everything; conditional loses to EXIT / Sell / TRIM, beats WATCH / None; the flag is ignored when `breached` is False). `fold`: conditional + EXIT → one EXIT card with the rider, no stop card; conditional + Sell; conditional + TRIM; conditional + Sell + EXIT-tier → EXIT carrying both riders; conditional alone unchanged; definite stop + EXIT unchanged; unknown timing unchanged; inputs not mutated; case-insensitive tickers; an ETF; two names independent. `rider_text`: no `$` / `**`; date from next_session incl. Friday → Mon and a pre-holiday day. `mover_badge`: "WATCH THE CLOSE — Below Stop Intraday" → "act"; "SELL — Stop Breached" → "sell"; CHECK_CLOSE and None timing → "sell". `sell_log_offer` boundaries. An import-graph test.
- **C2:** `_act_today` at 10:30 ET with Stop Last Close above the stop and price below, with EXIT / Sell / TRIM: owner card carries the rider. Same inputs at 16:01, on a Saturday, on a holiday (12-25): the stop owns with NEXT_OPEN. Pre-open with the last close below → TODAY_OPEN, stop owns. CHECK_CLOSE (stale last session) and monkeypatched junk timing: stop owns. DST-change Monday (2027-03-15) at 10:30 EDT. A position bought today below its stop (INTRADAY) + EXIT. An ETF holding. Engine parity: the same port_df / deterioration through `compute_protective_alerts` gives the same owner and rider as the Brief. exit_signals capture shape intact for a now-built EXIT card.
- **C3a:** `item_covers` `{}` for conditional, exit True for definite / None / CHECK_CLOSE; `item_covers` / `held_trim_owner` parity incl. conditional; `full_exit_names` excludes a conditional name; risk-off trim lands on a conditional top-beta name, a definite one still shifts it; macro trim doesn't pass over a conditional name; `sector_cap_cover` doesn't net a conditional member; Tune-up single-name trim on a conditional name not deferred; earnings-week trim built on conditional, skipped on definite; BriefBreachRestore no-duplicate invariant (conditional owner with earnings trim + det WATCH + news WATCH, recovered → exactly one of each); Home and email risk-off exclude sets equal for the same inputs.
- **C3b:** conditional → WATCH bucket and badge, definite → EXIT; `card_line` / `item_has_size` None / False for conditional.
- **C4:** prefill text for a conditional reduce item; `keep_at_save` drops it on a BUY and a backdated sell; AST wiring tests pinning both ends (app.py calls `mover_badge` / `sell_log_offer`).
- **C5:** `exit_box_items` labels conditional / definite / None-timing; hysteresis item with WATCH_CLOSE timing gets the conditional label; `sell_tickers` excludes conditional; subject has a "Watch" group; the notify card label.
- **C6:** `decide(raw rec)` equals `decide(Brief flag built from it)`; a conditional member is not netted on Risk Analysis; the risk_sector caption text.

## Docs (C7, same session)

requirements.md: extend F-335 (row :480) or a new F-ID (check the next free number), F-140 (premarket email), the morning-email exit-box row, an F-22c note for Risk Analysis parity. architecture.md: sell_card_owner order, the conditional class, the cover map. coordination-caches.md: `_reduce_calls` semantics note. User Guide in app.py; docs/user-manual.md. bug-register.md: the three rows to Done, a note on AfterHoursQuoteBreach. This plan's Status. shipped-log.md, the CLAUDE.md queue line, a memory file.

## AfterHoursQuoteBreach

B1 does not depend on it. If the after-16:00 probe shows extended-hours prints, the fix adds a conditional `when` to the AFTER_CLOSE branch of `stop_breach_timing.decide`; adding it to `is_conditional` is one line and every B1 reader follows. Until then B1 inherits the assumption that an after-close breach is a close breach, now extended to the cover surfaces, but only in post-close rebuilds.

## Owner questions

- **Q1. "Definite beats conditional"** (before C2 and C3a). A WATCH_CLOSE stop sells nothing today; a same-name deterioration EXIT, Sell or deterioration TRIM owns the card, with the watch-the-close line on it; risk-off, macro, sector-cap, Tune-up / Risk Analysis / Rebalancer and Review earnings-week / weak-large trims are no longer suppressed or netted by it. Consequence: the risk-off trim may land on the conditional name itself (consistent with the 2026-11-27 Q4 ruling: risk-off excludes only full exits). Recommended: yes, including deterioration TRIM.
- **Q2. "📒 Log this sell" on a WATCH_CLOSE card.** (a) Recommended: no button; caption "No sale to log yet: the stop rule sells only on a close below the stop. If you sell anyway, log it in 📒 Trade Journal; it is recorded as your own call." A manual journal SELL is pre-filled "Sell trigger: stop below intraday (before the close)", followed radio unset. (b) Keep the button, trigger MANUAL, followed_intent "no".

## Risks

- Fold timing: C2's fold runs before the risk-off pool and consolidation, in both builders, or Home and the email name different risk-off names.
- Rider staleness: a rider on an EXIT card is never demoted on recovery; its wording ("if it closes below…") must stay true whatever the live price does. Keep it conditional; never claim "below now".
- Existing tests: fixtures without Stop Last Close / Stop Last Session decide UNKNOWN (a sale), so most sell-cards Batch 3 tests stay green; only WATCH_CLOSE fixtures change.
- Engine scope gap: no Sell / TRIM alert kinds in the email engine (pre-existing); name it in the commit body.

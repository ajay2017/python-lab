# TuneupSellNotDecided: Tune-up never sells (lane A step A4)

**Status:** 2026-12-22 (later): **C1 + C1R BUILT, Opus SHIP** (full review FIX-FIRST, 2 blocking beta-sale text sites, then SHIP, 0 blocking; the lead also made any unreadable risk-off read decide "unchecked" before the done list, online or offline, and `strip_beta_sale` blanks the sale text). Shipped `6894ce52` + the held-list follow-up `f6f24deb` (pushed 10:07 ET); docs (F-363, requirements G-01 / G-02, architecture, register, live-checks, shipped-log, user-manual) in the docs commit on top of lane B's C1c docs; live leg (1) verified 10:15 ET. Next: C2 (tips + T7). `risk_off_held_tickers` (lane B RiskOffCompounds C2) joins `decide` as a held-by-pace "already sold" reason once C2 lands.

Earlier, 2026-12-22: **BUILD STARTED** (owner kickoff OK 2026-12-22). Build spec by `planner` (claude-opus-5-5), verdict PROCEED with a re-cut, read-only at `6c86c247`; the lead verified the key API claims (`act_name_collapse.RISK_OFF_KIND` / `RIDER_KEY`, `act_sell_cover.view_sell_cover` / `cover_for` / `item_covers`, `risk_advisor.trim_target_tickers`, `standing_trim_settle.rec_subject_need` / `same_name_annotations`, `act_sell_mention.verified_sell_cover` five legs, `daily_briefing._trim_targets`, the constants). Owner answered Q1–Q4 as recommended (2026-12-22). **C1 step 1 BUILT** (`tuneup_decision.py`, `act_sell_mention.verified_view`, 141 tests; early Opus review FIX-FIRST (a failed risk-off read could read as no trim) then SHIP, 0 blocking; the lead then moved the online-view read-failure check above the done list, per the confirming round's note, with two tests); uncommitted until C1 lands whole; C1 step 2 (`app.py` wiring) waits for lane B's RiskOffRepeatsAfterLog C1b to release `app.py`; the C1 commit waits for lane B's C1a (it holds `pre_tool_checks.py`, `review-policy.md`, `test_pillar_ceiling.py`).

**Design:** owner-approved 2026-12-21 in `docs/plans/lane-b-design-risk-check.md` §1 (T1–T7, ten build guards). Register rows: TuneupSellNotDecided (M · money), MarginCalledOnlyCaption (M · money), SignalsStandingTrimOutsideAct (M · money), SignalsLogTradeOffCall (M · history).

## Owner answers 2026-12-22 (all as recommended)

- **Q1 called day (MarginCalledOnlyCaption):** the old Risk Analysis "trimming further is especially important right now" warning is replaced by one line on 🔧 Tune-up and 🔗 Risk Analysis, in every state, when the cash basis reads "called" (net capital ≤ 0 by the last cash entry, `account_cash_state.resolve_basis`): "🚨 Net capital is at or below zero (from your last cash entry): meet the margin call at Robinhood today. The app doesn't size a sale for it yet." LeverageLimits C's sized sale replaces it (`docs/plans/leverage-limits-b.md` §5). MarginCalledOnlyCaption stays open, re-scoped: a called day with no beta card has no Home line → LeverageLimits C.
- **Q2 history rows (T4):** `beta_trim` rec_events rows stop at the C1 ship (C1R, same push); `single_name_concentration` rows stop at the C3b ship; each date in a code-level `RETIRED_REC_TYPES`; readout captions read "retired <date>"; `rebal_trim` rows kept; no METRICS_VERSION bump.
- **Q3 ⚖️ Rebalancer drift trims:** above `SINGLE_NAME_TRIM_TRIGGER` a drift-trim row relays 🏠 Act Today's trim with no size of its own; below it, "No trim today" (C3a).
- **Q4 the >18% Act Today trim's history (C3b):** a new rec_type with a ship-date start (Definition of Done #8), never a widened `rebal_trim`.

## Chunks (planner re-cut)

1. **C1** `fix(tuneup)`: the beta card states today's decision, never a sale. New gate module `stock_analyzer/tuneup_decision.py` (five states in order: unread / risk_off / unchecked / act_sells_subject / no_trim; G-01 hold line; called line; one `beta_card_view` for Home and Risk Analysis); `act_sell_mention.verified_view` (guard 6); strip the beta sale before the settlers (guard 1); Risk Analysis beta sell-text sites removed (guard 2); T6 tiles + ACT_NOW styling, the ⓘ beta-target table, the Tune-up header / footer (moved in from C3); G-01 / G-02 wording (guard 3); User Guide. Opus review. Step 1 = pure modules + tests; step 2 = `app.py` wiring.
2. **C1R** `fix(rec-events)`: retire the `beta_trim` row (Q2). Same push as C1. Opus review (DB-write path).
3. **C2** `fix(tuneup)`: the other cards' tips become decisions (Sharpe, Volatility, Drawdown T3, Tail literals, `institutional_lens`, dead beta sell prose) + T7 (retire the two defensive buy expanders).
4. **C3b** `feat(act)`: the >18% Act Today trim to 15% outside earnings week, no gain condition (owner T2); `daily_briefing.py` after lane B releases it; light planner pass first (size / landing / cover / history, Q4).
5. **C3a** `fix(tuneup)`: the 15% card ("No trim today" + adds held 15–18%, relay above 18%), 📡 Signals relay (SignalsStandingTrimOutsideAct), SignalsLogTradeOffCall, Rebalancer drift trims (Q3). After or with C3b.
6. **C4** T5: retire Regime Fit's beta leg (`REGIME_BETA_CEILING`, constants.py). Opus review.
7. **C5** docs + dead-code tidy (tuneup_cover beta branch, standing_trim_settle beta pairs, `risk_analysis_beta_line`, `account_cash_state.UNREAD_TRIM_CAPTION`).

## Cross-lane: the risk-off pace (lane B RiskOffCompounds C2, 2026-12-22)

- C2 holds a name's next risk-off trim (sold on an earlier session) until the S&P 500 deepens, with the line "… Hold the rest." It is not an Act Today item. The Brief carries `risk_off_held_tickers` (sorted list / [] / None), `risk_off_hold_items` (kind `risk_off_session.HOLD_KIND`) and the `risk_off_done` caption (never parse it); Home merges the hold items into `_reduce_calls`, where `risk_off_session.is_hold_item` / `split_calls` tell them from a sale.
- C1 follow-up (`fix(tuneup)`, after C1): `decide(risk_off_held=)` gives a held name its own reason "held" ("🏠 Act Today holds the next risk-off trim of T, after a risk-off sale on an earlier session"), never "already sold": the pace holds after a risk-off sale of any size (Opus review FIX-FIRST B1). Done and held together read reason "done_held". None makes no claim.
- **C3a / C3b, the voices that sell nothing (lead):** the 15% Tune-up card and 📡 Signals relay; on a `risk_off_done_tickers ∪ risk_off_held_tickers` name they size no trim of their own. None makes no claim.
- **C3b owner question (for the planner pass, not a lead rule):** does the >18% Act Today concentration trim fire on a name the risk-off pace holds? The pace exists so risk-off trims don't compound, not to override concentration, and lane B's C2 line already gives way to another Act Today sale ("Act Today's other sale of {T} stands.", `risk_off_pace.names_with_other_sale`). The lead's leaning: it stands, sized on holdings net of the day's logged sales (the RiskOffHoldingsLagJournal residual). Opus review B2 struck the earlier "no concentration trim" rule because it would hide a sale for up to 40 sessions.

## Lead calls (not owner policy)

- Risk Analysis tile labels "🔴 High" / "🟡 Elevated" / "✅ Well Managed"; tile 3 keeps its size-only-mode help (a "not an all-clear" disclosure, not a tip), against the literal T6 wording.
- The sector Hard Cap card loses its red styling with T6; its `sector_cap_cover.risk_analysis_line` still states the decision.
- An exit on the subject reads "Act Today's T exit comes first" (the owner's 12-21 text said "trim").
- `RISK_OFF_DONE_TEXT` is wired once lane B exposes the risk-off "done" tickers (asked of lane B); until then a fully sold risk-off day reads the no-trim text, true but incomplete.

## Siblings found by the planner (to fix in a chunk or log)

- `app.py` ~1238-1250 Portfolio Beta tooltip ("target ≤ 1.2", "> 1.5 requires active management") contradicts the 1.3 / 1.4 bands: log L wording.
- `app.py` ~22081 Risk Analysis beta / volatility tiles compare literals (1.2 / 0.8 / 1.4): Hard Rule 1, log M.
- Two "called" verdicts (Home budget's broker-aware `called` vs `resolve_basis`): C1 keeps `resolve_basis`; log for LeverageLimits B.

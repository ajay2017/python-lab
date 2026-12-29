# LeverageLimits buy leg B: one leverage room inside the day budget

**Status:** **Sell leg C DESIGNED 2026-12-29 (not built):** lane C planner (v1 to v4) with four Opus adversarial rounds. The owner answered all 16 questions as recommended (c:/tmp/lane_c/levc/decisions.md): sell when the previous session's close reads at or above 2.5× or the same-day figure at or above 2.75×, back to the 2.25× buy limit, lowest composite first, at most half a name a day; a cash-move check turns an unlogged trade into "log the missing trade"; no carry across sessions. The build waits for group 2's leverage-input rows and lane B's UntimedFillDoubleCounted option; its own plan doc comes with C1. **C4 DONE 2026-12-24 (C0 `5b2c7671`, C4a `38d2e993`, C4b `b0fb993a` pushed 14:25 ET; F-380, G-38; Opus review SHIP 0 blocking on C4a and C4b).** Coverage rule added in C4b: `LEVERAGE_TIER_MIN_USABLE_ROWS` 10 (owner 2026-12-24, after the C4a review's item 1 and a planner pass; the coverage SQL's 25-of-40 alarm was its own over-count of masked rows: the owner's Account page masks none and the pre-push SQL read 21/21 usable, −2.2% below the 12-03 high, normal 2.25×). Residuals: register C4DrawdownResiduals, FlowRowUnreadableDropped (M), EodRowFrozenCash (M). Next on this plan: sell leg C (owner intent 2.5×; reuses `equity_drawdown.read`), batch 5. Earlier: **C4 owner answers 2026-12-24 (after a planner build spec and an adversarial Opus pass, both claude-opus-5-5):** the tier as decided on 12-21 bound on day one: the account read -27.7% below its 63-session high (2026-10-09, set at 3.06× leverage before the 2.25× limit), so it would have held every app-sized buy to about 2027-01-29 (owner SQL, no deposits or withdrawals in the window, owner-confirmed). **Q1 = B: `LEVERAGE_GIVEBACK_LOOKBACK_DAYS` 63 → 21** (today reads about -2% against the 12-03 high, normal 2.25×; 21 sessions fit inside the 35-day snapshot-repair lookback). **Q2 (new) = fall back one session: `LEVERAGE_TIER_ASOF_FALLBACK_SESSIONS` 1** (a late trade log masks the previous session's record until the next EOD repair; without the fallback 1.75× would apply on many non-drawdown days). The drawdown is a chained, time-weighted index (the adversarial pass's D5 change). Build: C0 DONE `5b2c7671` (pure move into `equity_drawdown.py`, `leverage_giveback.py` deleted) → C4a engine + wording, dormant (building) → C4b wiring, versions 9 → 10 → docs. Spec: [leverage-limits-c4-spec.md](leverage-limits-c4-spec.md) §1-§11 (§11 amendments override). Earlier: **U2 / Q8 DONE 2026-12-23 (`6ad2d002`, F-377; owner Q1–Q4 as recommended after a planner pass and an adversarial Opus pass; Opus review SHIP, 0 blocking):** Q8 resolved the other way from the 12-21 answer: Summary's giveback card is deleted and Summary relays B's decision; `LEVERAGE_REFERENCE_TARGET` retired; 📄 Reports counts closes at or above `LEVERAGE_LIMIT_X`. **C0 changes:** it now DELETES the rest of `leverage_giveback` (`assess`, `disclosure_lines`, `MIN_HISTORY_DAYS` / `CONFIRM_DAYS` and their constants, `account_row_trust.giveback_snapshots`; no production reader since U2) instead of re-exporting it (row C0 and test 17 below are superseded on that point). ~~PaydownWhatIfDefault (owner Q4)~~ DONE 2026-12-23 (`1585b2ad`: the what-if retired). Next: C5 → C0 → C4. Earlier: **B-core DONE 2026-12-23 (`cd05ea5b`, F-373, G-38 rewritten; build spec and the decisions on the planner's open points in [leverage-limits-b-core-spec.md](leverage-limits-b-core-spec.md); C6 folded in; `LEVERAGE_LIMIT_X` 2.25 replaces the 3.0× stopgap). Next: the U2 / Q8 chunk (Summary's `LEVERAGE_REFERENCE_TARGET` figures; adversarial check before the owner sees it) → C5 (CashAsOfFrozenConnection) → C0 → C4 (drawdown tier 1.75×).** **C1 U7-Split DONE 2026-12-23 (basis site only; drift site kept fail-visible by the Opus review, see §1).** **Owner answers 2026-12-21 (evening, after a pros / cons pass by the lead):** **Q1 `LEVERAGE_LIMIT_X` = 2.25×** and **Q4 `LEVERAGE_LIMIT_DRAWDOWN_X` = 1.75×**; Q2 = S2, Q3, Q5–Q14 as recommended. Why 2.25 and not 2.5 (the lead's first lean): sell leg C's trigger must sit at or above B's limit, and tripwire (ii) 2.5× is its natural value; B at 2.5 would leave no buffer (app buys up to 2.5×, a small dip triggers a sale) or push C to 2.75× (about 2% from a call at a 35% maintenance rate). 2.25 / 2.5 gives a 0.25× gap: buying stops before the sell line. 2.0 was safest but sizes nothing at today's ~2.0× when the trend hold lifts (rank rule 1). Q4 1.75: a −10% drawdown at ~2.0× already reads ~2.25×, so in practice no app-sized buys while in drawdown; owner override buys stay open. Owner intent, for C's planner (not decided here): C's trigger at 2.5×. Build unchanged: B-core when tripwire (i) fires or in batch 4; the stopgap stays 3.0× until then. Earlier: 2026-12-20: DESIGNED, owner answers pending (Q1–Q14 below). Opus planner (claude-opus-5-5) verdict **PROCEED WITH CHANGES**, read-only at HEAD `989793de`. The owner moved the pass forward on 2026-12-20 (register "Order change 2026-12-20 (b)"). The build stays in batch 4 unless tripwire (i) fires first. B-core shares `app.py`, `constants.py` and `buy_decision.py` with the uncommitted Option B work, so it waits until Option B is committed. C1 (U7-Split) can ride any time.

**Lead verification (2026-12-20, against HEAD):**
- Confirmed in code:
  - `leverage_stopgap._apply` measures broker-sourced gross as `gross_book - frame_adjust`.
  - `effective_capital.reconciled_basis` ends with `leverage_stopgap.apply` (~71).
  - The split-exclusion sites count only `AFTER` / `UNKNOWN`, not `UNREADABLE` (`effective_capital.py` ~89, `broker_sync.py` ~820). `UNREADABLE` is a separate code in `sync_timing.py:189`.
  - `daily_budget.allocate` is at :279; `BUDGET_SIZING_VERSION` (daily_budget.py:62) and `SIZING_FORMULA_VERSION` (daily_briefing.py:200) are both 7.
  - The pass-2 `logged2` add is at headless_alert_engine.py:2405.
  - The 🏠 Home leverage line ends "Awareness only; this never changes a recommendation." (app.py ~11046) and the Risk Analysis banner reads "Leverage — awareness only (not a gate)" (app.py ~21790). Both are AwarenessOnlyText sites.
- Checked against sources:
  - The fall-to-margin-call formula (1/L − m)/(1 − m) and every row of the values table.
  - Margin rate 5.06% (`docs/reviews/2026-11-15-strategic-review.md`, cycle ending 9/24).
  - October −8.47% vs SPY −0.91% (Reports, verified live 11-09).
  - Q3 +19.4% vs SPY **+2.4%** (the planner wrote +2.5%; corrected here).
- **Not verified:** "Robinhood's maintenance measured 25.02% on 08-23". No doc or memory carries that figure; treat it as unconfirmed. `MARGIN_MAINTENANCE_RATE` 0.25 is an estimate.
- Not re-traced by the lead; the build verifies each: the `frame_adjust` semantics behind the post-sync-buy finding, and every other file:line in §3.

## 1. Scope

**B decides** how many new-position dollars the app may size today, so that no app-sized buy takes account leverage past today's limit. It acts on sizes, and (Q6) on the decision line of a card left without a size. It never touches a sell, a stop, a recommendation record's action, or any ledger.

**Folded in:**
- **CumulativeExposureCap:** the leverage room is the running-total cap, gross ≤ limit × net capital, whatever the day budget allows. Close the row when B-core ships.
- **The stopgap:** `NEW_BUY_LEVERAGE_STOPGAP_X` and `leverage_stopgap.py` are swapped out in the B-core commit. Until then the stopgap stays exactly as it is (owner 2026-12-03).
- **CashAsOfFrozenConnection:** a frozen link keeps a fresh `updated_at`, so the lag correction stops subtracting buys, the basis reads high and leverage reads low. That fails open.
- **New latent bug `LeverageBrokerGrossPostSyncBuy`** (to log, Q13): when Robinhood's positions set the basis, gross = Robinhood's positions at sync time, which leaves out a BUY logged after the sync, so leverage is under-read. Fix: broker-sourced gross = positions + BUYs certainly after the sync + unknown-time BUYs − SELLs certainly after the sync. Unknown-time sells are not subtracted (tightening only). Rides B-core.
- **U7-Split:** once B is a hard gate, a forward split with an unreadable `traded_at` can falsely hold every size (rank rule 1). Fix: treat `UNREADABLE` like `UNKNOWN` at `effective_capital.py` ~89 (**basis site only**, C1 2026-12-23; the Opus review kept `broker_sync.py` ~820 fail-visible: an unreadable split has no date, so it would excuse its ticker's drift on every sync for good). Independent of Option B.
- **The leverage "awareness only" lines:** the Home line (app.py ~11030-11047) becomes B's decision line. Also fix the Risk Analysis banner (~21790), the User Guide (~51429, ~51489) and docs/user-manual.md. These are AwarenessOnlyText sites that fold into B.

**Left out:**
- **Tone tier:** a bear day already holds every entry, adds included (G-29).
- **Trend-label tier:** Weakening / Falling already hold everything (G-37 / G-37g). A Steady tier would pre-empt the 2027-01-07 read.
- **Separate runway floor:** at a flat maintenance rate, the fall to a call is set by leverage alone. Runway goes into the values table instead.
- **Sector net-capital twin:** designed once with the correlated-group cap (ClusterWeightUncapped, tripwire (iv)). Until then B bounds it anyway: a sector's share of capital ≤ its share of gross × L.
- **`REGIME_CASH_FLOOR_PCT`:** meaningless on a margin account. Leave the display; log a wording row (a floor nothing enforces breaks the golden rule).
- **Option (c)** (net-capital concentration denominator): closes as replaced by B.
- **LeverageTripwireReadout:** stays separate. It is sell leg C's EOD trigger and retires with C.
- **OverrideStarterSize:** context only. No override sizing.
- **Sell leg C:** see §5.

## 2. Decision functions

**New module `stock_analyzer/leverage_limits.py`:** pure, a `_GATE_FILES` member, on `tests/test_margin.py` `_GATE_MODULES`. It must not import `margin` or `leverage_giveback`, and reads no clock. It replaces `leverage_stopgap.py` but keeps `CALLED_BY = "leverage"` and the helper names `limit_text`, `shown_text`, `basis_text`.
- `limit_for(tier_ctx) -> {limit_x, tier, reasons, unread, as_of}` returns the lowest limit that applies. `tier_ctx` None = not wired, so the normal limit applies (tests and single-limit core only). Once tiers ship (C4), every production caller passes a dict; an AST test pins both ends.
- `apply(basis_result, gross_book, *, tier_ctx=None, post_sync=None) -> dict` is the last line of `reconciled_basis`. On a state "ok" basis it adds `leverage`, `leverage_max`, `limit_tier`, `tier_reasons`, `leverage_room` = limit × basis − gross_for_leverage, and `over_dollars` = max(0, −room); C uses `over_dollars`, B never renders it.
  - Leverage ≥ limit gives "called" (inclusive; the stopgap was strict `>`).
  - An unreadable gross or basis gives "unknown".
- **`daily_budget.allocate` gets the second room:** `left = min(day_left, max(0, leverage_room − unlogged_committed))`. Both rooms decrease by each size spent.
  - Each entry records the room that bound it: `cut_by` "leverage" on a partial, `exhausted_by` "leverage_room" when exhausted. A tie names leverage.
  - The remainder floor applies to leverage cuts (Q12).
  - `unlogged_committed` = emailed allocations with no logged buy and not released, plus Grow Today / Watchlist pseudo-allocations, plus an explicit `committed` argument.
- **Double-count trap:** the day budget is a flow (it subtracts `used_logged`); the leverage room is a stock (logged buys are already in gross). In `headless_alert_engine._run_daily_budget`, pass 2 adds pass 1's new size onto `logged2` (line 2405). For the leverage room that size is not in gross yet, so it must come in through `committed`.
- **`apply_to_sizing`:**
  - A partial leverage cut keeps `budget_capped` and adds `budget_leverage_capped`.
  - Exhausted reuses `budget_leverage_held`.
  - The new rec code `budget_leverage_capped` goes into `hold_reasons.BUDGET_CODES`, `budget_view.rec_budget_state` (~72) and `cron_runner._rec_budget_state` (~189). The column is free text, so no DDL.
  - Bump `BUDGET_SIZING_VERSION` and `SIZING_FORMULA_VERSION` 7 → 8, kept equal.
- **`stock_analyzer/equity_drawdown.py`** (only with a drawdown tier, Q2 = S2/S3): the flow-event code and `flow_adjusted_equity_series` moved out of `leverage_giveback.py` (re-exported unchanged), plus `read(snapshots_df, flows, *, today, lookback) -> {state: measured|unread, drawdown_pct, peak_date, as_of, why}`.

**Freshness (one freshness per number):**
1. **Leverage is live:** the journal's gross at the enriched book's prices, over the lag-corrected basis (the lower of the journal and Robinhood), with every trade since the cash record applied through `sync_timing`. Same generation as the day budget; the banner names its basis. Timing errors lean safe. An unpriced holding drops out of both gross and equity, so leverage over-reads.
2. **Tier inputs come from the session before today, all day** (the `trend_hold` precedent). The 09:45, 11:30, evening and weekend reads agree; the ~16:15 EOD row is first read tomorrow.
3. **On a flagged connection verdict** (disabled / stale / holdings unavailable): `cash_as_of` = the earlier of `updated_at` and SnapTrade's `holdings_refreshed_at`, and the broker frame counts as not checked (Q7).
4. **Another page decides from Home's budget cache only when the cache's `day` is today,** read through `get_or_offline`.

**Unread inputs:**

| Input | Result |
|---|---|
| Leverage unmeasurable (cash unread or stale, trade log unreadable, gross / basis not a positive number, flagged connection with no readable refresh time) | No sizes; "no decision" wording with the reason |
| A tier input unread | The lower tier applies, with the reason (Q5) |
| Connection verdict itself unknown | Record used as dated; the cash row's own age covers a lane that didn't run |
| Home not loaded, on another page | Existing `HOME_NOT_LOADED_WHY` |

**Decision strings (drafts; C3 finalises).** Every limit is read from the constant, never typed. Dollars are masked in privacy mode. No `$…$` pairs or `**` inside HTML. `shown_text` works both ways: a held figure never prints at or below the limit, an un-held one never at or above it.

| Where | State | Text |
|---|---|---|
| Home line | Room | "Leverage 2.02× (your journal's holdings ÷ net capital): inside your 2.5× limit, room for about $X of new buys today." |
| Home line | At the limit | "Leverage 2.53× (…): at or above your 2.5× limit. No new buys today; sizes return when leverage is under 2.5×." |
| Home line | Unmeasurable | "Leverage couldn't be measured (why): no buy sizes today until it can be read." |
| Suffix | Lower tier | "Your limit today is 2.0×, not 2.5×: the account is 11.2% below its 63-session high (Fri Dec 18 close)." When unread: "…: the account's drawdown couldn't be read (…)." |
| Banner (Grow Today, Watchlist, Analysis, emails) | No room | "No new buys today: account leverage is 2.53× (…), at or above your 2.5× limit. Sizes return when leverage is under 2.5×." (drops "Buy calls still show, without a size.") |
| Card | At the limit | "Not buying today: account leverage is at your 2.5× limit." |
| Card | Room used | "Not buying today: today's earlier sizes use the room left under your 2.5× leverage limit." |
| Card | Partial | "Buy 4 shares: cut from 9 to stay inside your 2.5× leverage limit." |
| Card | Remainder floor | "Not buying today: the room left under your 2.5× leverage limit buys only 1 of its 9 shares, under 25% of its full size." |
| Status suffix | ok | "· leverage 2.31× of your 2.5× limit, $R of room" |
| Analysis scorecard | No room | "— (not buying today: account leverage at your 2.5× limit)" |
| Research box (C6) | No room per today's Home cache | "Not buying today: account leverage is at your limit (see Home)." |
| Research box (C6) | Cache missing / not today's | a "no size decision — open Home" line |
| Trade Journal preview | Any | "This buy takes account leverage to about 2.61×, above your 2.5× limit: the app sizes no new buys until it is back under. This entry is not blocked." |

The 2.5× and 2.0× figures above are placeholders, not proposed values (Q1 / Q4). No string ever contains "sell" or a reduce amount; that is C's job, and a test pins it.

## 3. Sizing sites (HEAD, planner-reported)

| Site | What it sizes | How it gets B |
|---|---|---|
| daily_briefing.py ~2252 / ~2616 / ~3199 | Grow Today new picks, ETF picks, adds | The room, via `budget_view.postpass` (app.py ~3533) in the app and `run_daily_budget` in the cron |
| headless_alert_engine.py ~2136 (resolve ~2129) | Watchlist entries in the cron | `_run_daily_budget` (~2338 → `reconciled_basis` ~2384) |
| headless_alert_engine.py ~1252 | Morning-picks basis inputs | Builds the `budget_inputs` that B extends |
| cron_runner.py ~3203 / ~3846 | Scan and intraday emails | `run_daily_budget` |
| app.py ~30505-30525 | Analysis (held add via `sizing_path`; not-held F-255) | `plan_downstream` (wrapper ~3571) |
| app.py ~34636 / ~34782 | Watchlist asks, ENTER_NOW row | `plan_downstream` |
| app.py ~36374 | Trade Journal BUY preview | `buy_preview`: post-trade leverage line |
| `_release_budget_allocation_ui` (app.py ~3590) | Republish after a release | Same postpass path |
| budget_view.py ~182 / ~853 / ~1041 | The three `reconciled_basis` calls | Direct |
| portfolio.py ~2536 + app.py ~21359, ~21601-21608 | Signals Diversification ADD "≈$X" sector gap | **Sibling outside the room:** new row `DivAddGapDollarsUnbudgeted` (Q13) |
| Redeploy headline (`redeploy_buy_check.decide` / `entry_posture.redeploy_call`) | Call with no size, funded by a trim | Not a consumer (leverage-neutral swap); a test pins it |
| `buy_decision.research_view` (Option B) | "Buy today" + "Share count: ▶ Analyze" | C6 |
| Premarket email, EOD, weekly | No buy sizes | None |

**Where B's wording renders:**
- Home line: app.py ~11030-11047, filling `_alert_ph_leverage` after the budget post-pass; `postpass` must hand the reason through even when the cache is None.
- Banners: Grow Today ~13396, Analysis ~30571, Watchlist ~34656. Scorecard: ~30694.
- Card notes: `budget_view.card_note` (~266), `_exhausted_note` (~600), `_from_entry` (~624).
- Also `budget_room._NOT_THE_ROOM` / `_THE_ROOM` (~45), `entry_day_view.scorecard_no_size_text` (~465), `notify.py` ~78 / ~129, and `hold_reasons.py` ~177, ~183, ~204, ~246, ~254.

**No new `st.session_state` key.** The fields ride `_new_position_budget_cache` (already TIER_GATE / DAY_SELF_CHECKED). A new key, if added, is registered in `coord_freshness` in the same commit.

## 4. Owner values (every value is owner policy; the planner picks none)

**V1 `LEVERAGE_LIMIT_X`** (normal limit; replaces `NEW_BUY_LEVERAGE_STOPGAP_X`). Columns are arithmetic, not evidence:
- Room = L − current leverage, in multiples of net capital.
- The leverage room binds before the 40% day budget once leverage is above L − 0.40.
- Fall to a margin call = (1/L − m)/(1 − m).
- Interest = (L − 1) × 5.06%.

| L | Room at 2.02× (Home, 12-18) | Binds before day budget above | Fall to call, m = 25% | Fall to call, m = 35% | Equity move on a −10% book | Interest, % of equity / yr |
|---|---|---|---|---|---|---|
| 2.0 | none | 1.60× | 33% | 23% | −20% | 5.1% |
| 2.25 | 0.23× | 1.85× | 26% | 15% | −22.5% | 6.3% |
| 2.5 | 0.48× | 2.10× | 20% | 8% | −25% | 7.6% |
| 2.75 | 0.73× | 2.35× | 15% | 2% | −27.5% | 8.9% |
| 3.0 | 0.98× | 2.60× | 11% | already in call | −30% | 10.1% |

**Evidence on record:**
- Owner numbers already in the app: 2.0 (`LEVERAGE_REFERENCE_TARGET`, 10-02), 2.5 (tripwire (ii), 12-03), 3.0 (stopgap, 11-29, kept 12-03).
- Maintenance: `MARGIN_MAINTENANCE_RATE` 0.25 is an estimate (the 25.02% measurement is unverified, see Status). The constant's comment says Robinhood raises it on volatile / concentrated names.
- 09-30 at 3.73× was 2.4% from a margin call.
- Week of 10-12: book −2.7% became −8.1% of equity at about 3×; equity −22% from 10-09 to 10-19.
- Q3 +19.4% vs SPY +2.4% at about 3×; October −8.47% vs SPY −0.91%.
- D1 datapoint (context only, thin and survivor-biased): since 09-11, $36,791 of buys at 2.5–3.0× and $14,586 above 3.0×, against $19,902 below 2.5×.
- **Consequence to see:** at L = 2.0 and 2.02×, the first buying day after the trend hold lifts sizes nothing. A +5% book move takes 2.02× to about 1.93×.

**Other values:**
- **V2 shape:** S1 one limit / S2 one limit + a drawdown step-down / S3 = S2 + a VIX tier.
- **V3 drawdown line:** reuse `LEVERAGE_GIVEBACK_DRAWDOWN_PCT` −10% and `LEVERAGE_GIVEBACK_LOOKBACK_DAYS` 63 (promoted from awareness to gate input), or new constants. Evidence: both 2026 giveback episodes passed −10% within a week of their high (09-23→09-30 −18%; 10-09→10-16 −15.4%; planner-reported).
- **V4 `LEVERAGE_LIMIT_DRAWDOWN_X`:** 1.5 / 1.75 / 2.0 / "no new buy sizes while in drawdown". Must be below V1 (test-pinned).
- **V5 `LEVERAGE_LIMIT_RISK_OFF_X`** (S3 only), reusing `RISK_OFF_VIX_LEVEL` 25 at the prior session's close. No account-specific evidence.
- **V6 remainder floor:** reuse `BUDGET_PARTIAL_MIN_FRACTION` 0.25.
- **Unchanged:** `DAILY_NEW_POSITION_BUDGET_PCT` 40 (stays as the pace limit), `NET_CAPITAL_POSITION_CAP_PCT` 25, `SINGLE_NAME_CEILING` 15, `SECTOR_CEILING` 35, `ACCOUNT_CASH_STALE_DAYS` 7.
- **Operational default:** a tier input must come from the previous completed session, or it counts as unread and the lower tier applies.

## 5. Stopgap retirement and seams

**Retirement (inside B-core):**
- Delete the constant and `leverage_stopgap.py`; swap the `_GATE_FILES` entries and their review-policy reason lines.
- Carry the A2 boundary tests to the new limit.
- Rewrite G-38 under the same id (it has no ledger rows); supersede F-329 with a new F-ID.
- Update the CLAUDE.md tripwire text; close memory `project_leverage_stopgap_kept_3x`.
- **If tripwire (i) fires before the build:** B-core (C2 + C3, single limit) is one implementer pass plus one Opus review, then C5, then C4.

**Seam for sell leg C:**
- C reads `over_dollars` and B's live basis, so buy and sell share one leverage figure.
- C's trigger is its own constant at or above B's limit (buying stops at L, selling starts above it; tripwire (ii) 2.5× is the natural candidate).
- C reuses `equity_drawdown.read` and dedupes by dimension with beta trim, sector trims, Tune-up and `_reduce_calls`.
- (Added 2026-12-21, owner, TuneupSellNotDecided T1: `docs/plans/lane-b-design-risk-check.md` §1.) The Tune-up beta card no longer sells: Act Today's risk-off trim is the app's only beta sale until C ships. C's planner considers beta-adjusted leverage (β × L) as the trigger, and once C ships the beta card's decision line relays C's sale. The "called" case (net capital ≤ 0, register row MarginCalledOnlyCaption) routes here.
- LeverageTripwireReadout retires with C.

**Seam for tripwire (iv) / ClusterWeightUncapped:**
- `allocate` is written as "the minimum over named rooms, recording the one that bound", so a group room plugs in as `cut_by` "group" (rec code `budget_group_capped`).
- Group caps stay on the gross book. A group's share of capital is group% × L, so the group cap and L are chosen together: at L 2.5 a 35% group is 87.5% of capital; at 2.0, 70%. Today 42.4% × 2.02 ≈ 86%.
- A same-day swap within a group is leverage-neutral (matches the owner's override exception).
- The Home leverage line and the F-348 group line stay separate.
- ClusterExceptionReadsEmpty is fixed before a group room reads `correlation_clusters`.
- Tripwires (i) and (iv) can fire on the same event (the hold lifting): B-core first, then the group cap.

## 6. Chunks and tests

**Order:** C1 any time → wait for Option B to commit (and batch 3, which also edits `headless_alert_engine.py`) → C0 → B-core → C5 → C4 → C6. Docs travel with each chunk (Definition of Done). No push in a cron window.

| Chunk | Contents | Review | Cron / email | Files |
|---|---|---|---|---|
| **C1** `fix(` | U7-Split | Opus | Indirect | `effective_capital.py`, `broker_sync.py`, tests (independent of Option B; stage by path) |
| **C0** (S2 only) | `equity_drawdown.py` moved out of `leverage_giveback` | None (pure refactor, not wired) | No | `equity_drawdown.py` (new), `leverage_giveback.py`, tests |
| **B-core = C2 + C3** `feat(sizing)` | `leverage_limits.py`; broker-gross fix; `allocate` rooms + `committed`; version 8; new rec code; every wording site in §3; Home line; Risk Analysis banner; User Guide | Opus | Yes: `_run_daily_budget`, `cron_runner` map, `notify` | Plus `constants.py`, `pre_tool_checks.py`, `test_margin.py`, requirements / architecture / coordination-caches / review-policy / user-manual / register / shipped-log, CLAUDE.md; regenerate the grow_today golden file |
| **C5** `fix(sizing)` | CashAsOfFrozenConnection: connection verdict into `budget_inputs` | Opus | Yes (morning lanes read `broker_connection_status` strictly) | Update the `broker_connection.py` fence docstring |
| **C4** | Tiers: `limit_for` wired, `leverage_ctx` in `budget_inputs` | Opus | Yes (strict snapshot / flows reads in `compute_morning_picks` and the Watchlist block) | App: `_effective_net_capital` reads the day-scoped snapshot / flows caches; `equity_drawdown` joins `_GATE_FILES` / `_GATE_MODULES` |
| **C6** | Research / Analysis boxes read the account verdict, passed in by app.py | Opus | No | After Option B lands |

**Tests (each failing test first):**
1. Limit boundary: exactly L = "called"; just under L with room under one share = exhausted; room of exactly one share = 1 share unless the floor applies; `shown_text` both ways.
2. Property: gross + unlogged commitments + sized dollars ≤ L × basis for random candidate sets.
3. A BUY logged today lowers the leverage room exactly once and the day budget exactly once.
4. Late-logged BUY and SELL (traded yesterday, logged today; cash record before and after): counted in gross, not in today's day budget; leverage equals a timely log.
5. Allocations: an unlogged allocation consumes room; once logged it counts only through gross; a released one consumes nothing; a reserved size is never re-cut between zero and full room; at the limit the reserved size is withdrawn.
6. Cron pass 2 sees pass 1's size for a ticker already bought today (the line-2405 trap).
7. Broker source: a BUY logged after the sync is in gross; unknown-time buys are added, unknown-time sells not subtracted.
8. An unpriced holding lowers the room, never raises it.
9. Every unread state: leverage gives no sizes; a tier input gives the lower tier, never the normal one.
10. Tier boundaries: drawdown exactly at the line is in the tier; an evening visit after today's EOD row is unchanged; the Monday after a long weekend uses Friday's row; a missing previous-session row reads as unread.
11. Time-context matrix: weekend / holiday Home visit, DST Sunday 2027-03-14 and the Monday 09:45 after it, after hours, late logs both directions.
12. Frozen cash (C5): a broker cash row whose own SnapTrade stamp is more than 36 h before its save ages from the stamp, lowers a journal basis by gap BUYs (never adds a gap SELL) and adds gap BUYs to the broker gross; a floor older than 7 days or a broker row with no stamp withholds every size; the connection verdict never enters.
13. U7-Split: an `UNREADABLE` split row is excluded from the basis frame adjust, and excuses no drift (C1, 2026-12-23).
14. App / cron parity: `postpass` and `_run_daily_budget` agree per ticker on the same inputs.
15. Pins: both sizing versions = 8 (9 since C5-2b, 2026-12-24); rec-code tables equal; `BUDGET_CODES` has the new code.
16. Golden-rule wording: no "awareness only" or "Buy calls still show" on leverage; every state reads as a decision; dollars masked; no `$…$` in captions.
17. Fences: neither new module imports `margin`; `leverage_giveback` re-exports equal the moved functions.
18. No reference to `NEW_BUY_LEVERAGE_STOPGAP_X` remains; `check_constants_documented` passes.
19. C6: Research with no room per today's cache, missing / stale cache, and room.
20. B stays buy-side: no sell / stop / trim module imports `leverage_limits`; no B string contains "sell".
21. Measurements unchanged: B writes no `gate_suppressions` row; a trend-held day writes the same G-37 / G-37g rows; re-run the A2 time tests.

**Effect on measurements:** no ledger row, no changed call. G-37's counted reads, the 2027-01-07 entry-regime read, the G-32 shadow rows and the sell readouts are not confounded. Rec rows carry `rec_budget_state` plus sizing version 8, so a readout using `rec_shares` filters by version. No DDL: the tier in force on any past day can be rebuilt from `account_daily_snapshots` (and VIX history if S3).

## 7. Alternatives and failure modes

**Rejected:**
- Binary stopgap with a new value: no headroom (a 40% day can take 2.4× to 2.8×), and it doesn't fold CumulativeExposureCap.
- Leverage as a per-name `entry_check` hold: wrong dimension; it would hold calls and write ledger rows that confound G-37's sole-hold population.
- A second allocator: two allocators drift on order and on the one-share-count-per-ticker rule.
- Tone tier, runway floor, sector twin inside B: §1.
- The EOD `account_daily_snapshots.leverage` figure: stale after buys (1.51× on 12-15 vs 2.02× on 12-18).
- Holding every size when a tier input is unread: too costly for rank rule 1.
- Anchoring the room to the start of the day: it keeps sizing into an intraday selloff against yesterday's leverage.

**Failure modes and guards:**

| Failure mode | Guard |
|---|---|
| Logged buys counted twice (stock vs flow) | Tests 3, 6 |
| Broker gross under-read | Test 7 |
| Frozen cash | C5, test 12 |
| Tier flips intraday or in the evening | As-of rule, test 10 |
| Rounding contradictions | Test 1 |
| A reserved size overshoots the limit | Price drift only; disclosed; test 5 |
| Research "Buy today" while Analysis gives no size | C6 |
| Home still says "awareness only" | B-core, test 16 |
| Confounded measurements | Test 21 |
| App and cron disagree | One function, test 14 |
| Two "target leverage" numbers on screen | Q8 |
| Overrides and market falls still raise leverage (B governs only app sizes) | Sell leg C plus tripwire (ii); B's Home line gives the owner's override rule a room figure |

## 8. Owner questions (recommendation first where the planner gave one)

**ANSWERED 2026-12-21:** Q1 = 2.25×, Q4 = 1.75×, every other question as recommended (see Status).

- **Q1 Normal limit value (V1).** Owner policy, no recommendation. Picking 2.0 or 2.5 reuses a number already on screen; any other value adds a third leverage number until C ships.
- **Q2 Shape.** Recommend **S2** (one limit plus a drawdown step-down): the drawdown leg is the only condition no existing hold covers, and it is the account's measured loss pattern.
- **Q3 Drawdown line.** Recommend **reusing the −10% / 63-session giveback line**, promoted to gate input, so Summary and B fire on one line; or new constants.
- **Q4 Drawdown-tier limit (V4).** Owner policy, no recommendation; must be below Q1.
- **Q5 Unread tier input.** Recommend **the lower tier applies**; or hold all sizes; or the normal limit.
- **Q6 Wording with no room.** Recommend **every buy surface states "Not buying today: leverage…"**, the record's action unchanged; or keep "BUY, not sized". Revisits only the wording of batch-A Q6.
- **Q7 Frozen connection.** Recommend **re-date by SnapTrade's refresh time; hold only when that refresh is older than `ACCOUNT_CASH_STALE_DAYS`**; or hold whenever flagged.
- **Q8 One leverage target.** Recommend **Summary's book-reduction figure reads Q1 and `LEVERAGE_REFERENCE_TARGET` retires**; or keep both.
- **Q9 Setup sets priority, not the limit.** Recommend **confirm**: composite-first inside the room; no setup raises the limit.
- **Q10 Drawdown tier entry / exit.** Recommend **enter on the first settled row past the line, leave when the latest row is back above it**; or a 2-day confirm.
- **Q11 Out of B.** Recommend **the sector twin goes with the group cap, `REGIME_CASH_FLOOR_PCT` becomes a wording row, option (c) closes as replaced by B.**
- **Q12 Remainder floor.** Recommend **reusing `BUDGET_PARTIAL_MIN_FRACTION`**.
- **Q13 Rows to log.** Recommend **both**: `LeverageBrokerGrossPostSyncBuy` (M buy, H when tripwire (i) fires; fixed in B-core) and `DivAddGapDollarsUnbudgeted` (its card reads B's verdict with no room). Plus the `REGIME_CASH_FLOOR_PCT` wording row from Q11.
- **Q14 C1 timing.** Recommend **C1 (U7-Split) rides any time**; B-core stays in batch 4 unless tripwire (i) fires.

# Entry holds — batch A (spec)

**D1 population note (2026-12-29, `docs/plans/falling-name-hold.md`):** from the D1 ship date (the falling-name hold, G-42 / G-42g, once C2 + C3 are live) a not-held name whose own chart reads EXIT is no longer a 📋 Watchlist enter_now call or 🏠 Grow Today new pick (and journal buys after D1 can't include a G-42-held entry unless the owner overrides it), so this plan's Q7 counted reads' clear cell and the re-buy-after-loss readout loses those names. The read reports, beside its pre-registered verdict and never replacing it, the same verdict on rows before the D1 ship date only. Removing EXIT-chart names from a clear cell biases a hold's retire read toward KEEP if those names do worse.

**Status:** **A2-4 SHIPPED 2026-12-02 (re-buy-after-loss readout, F-331, `scripts/rebuy_after_loss_readout.py`; Opus FIX-FIRST (counted reads matched only the exact date) → confirming SHIP; owner amended the episode rule before any run). A2 COMPLETE. First counted read: `--counted-read 2027-02-15` on or after that date (Presidents' Day). Next (owner order 2026-12-02): BuyWindowSplit Part 1 (`docs/plans/one-buy-window.md`).** **A2-3 SHIPPED 2026-12-02 (wash-sale note on every buy surface, F-330 / W-06; Opus FIX-FIRST (Analysis offer_size guard, unknown-cost wording) → confirming SHIP). Next: A2-4 re-buy readout (import `wash_sale_note.lot_kind`; the readout joins `_GATE_FILES`, and so does `wash_sale_note.py` once a gate file imports it).** **A2a SHIPPED 2026-12-01 (`7867ed08`; 3.0× leverage stopgap, G-38 / F-329; Opus SHIP + confirming SHIP). Q7 criterion note COMMITTED 2026-12-02 (section "Pre-registration: re-buy-after-loss hold criterion (Q7)" below; owner clarified it includes the median criterion and fixed checkpoints). Next: A2b (A2-3 wash-sale note, A2-4 re-buy readout); note the A2-5 F-IDs F-326 / F-327 were taken by round (b), use the next free ones.** **A1 SHIPPED 2026-11-30 (`82e7a30c`; Opus FIX-FIRST → SHIP, 0 blocking).** Earlier next: A2 (3.0× leverage stopgap, wash-sale note, re-buy readout + the Q7 criterion note before its first run). Earlier status: DESIGNED 2026-11-29 (planner, Opus 5.5 `claude-opus-5-5`, verified at HEAD `357b4a5f`): **PROCEED WITH CHANGES.** Not built. **Owner answered Q1–Q8 on 2026-11-29: every recommended default** (table below); the spec is final. Origin: `docs/reviews/2026-11-29-decision-posture-review.md` §6–§7 (owner rulings 1–4). Next: implementer builds A1 → Opus reviewer → commit; then A2 the same way.

**Planner's changes to the batch as proposed:**
1. Two commits, not one: **A1** (trend hold + CorrNone) and **A2** (leverage stopgap + wash-sale note + re-buy readout). A1 alone is about Batch 4's size (~25 files); A2 is on a different path (budget + journal).
2. In Grow Today the trend hold is a **final pass** over a fully evaluated Grow Today, not an early return, or there is nothing to ledger and the ~12-15 hold cell starves.
3. G-37 / G-37g rows are written **only when the trend is the sole hold**, so the hold cell equals the pre-registered "would have been an Enter Now" population.
4. CorrNone needs an explicit "wired" flag: the cron passes `None` maps today meaning "not wired".
5. The leverage stopgap rides the budget's existing `"called"` state with a `called_by` tag, not a new budget state (~15 consumers would have to re-branch).

**Expect the trend hold to bind on day one** (S&P ≈ −9.7% over 3 months at the 11-22 check): Grow Today, the 📋 Watchlist and the pick emails likely go quiet from the first trading day after the deploy.

## Owner questions (each with the planner's recommended default)

| # | Question | Recommended default |
|---|---|---|
| Q1 | "Go against" = retire rule for the live trend hold at the ~12-15 / ~2027-01-07 reads | Retire if, at a read where both 30-session cells meet the floors (≥ `GATE_LEDGER_FIRM_CALLS` episodes, ≥ `GATE_LEDGER_MIN_TICKERS` tickers), the hold cell's per-episode beat-SPY share is **not below** the pass cell's (no margin). "Not enough data" keeps it live. Written into `entry-regime-check.md` §4 before 12-15 |
| Q2 | Trend hold covers ETF picks (VOO-type)? | Yes |
| Q3 | Covers adds to held names (Grow Today adds + 📈 Analysis held-Buy add size)? | Yes |
| Q4 | Email on trend-hold days? | No pick / Watchlist email (G-29 bear-day precedent); app banner + cron log line |
| Q5 | CorrNone hold when either the G-25 or the G-26 map is None, or only both? | Either |
| Q6 | Leverage stopgap binds sizes only (calls still show, "Not sized")? | Sizes only |
| Q7 | Pre-registered criterion for a future re-buy hold, committed before the readout's first run | Mirror rule A: per episode at 30 sessions, the re-buy-after-loss cell's beat-SPY share ≥ 15 pp below "other buys", floors met, same sign at 10 sessions |
| Q8 | Wash note on 📡 Signals' Diversification ADD list / redeploy headline? | Not shown (one-line headlines, no size); the 🧾 Trade Journal BUY confirm is the backstop |

**Owner answers 2026-11-29 (AskUserQuestion): Q1–Q8 = the recommended default in every row.** Q1: retire when the hold cell isn't worse than the pass cell at a read with both floors met; "not enough data" keeps it live. Q2: ETF picks held. Q3: adds held. Q4: no pick / Watchlist email on trend-hold days. Q5: either map None holds. Q6: sizes only. Q7: mirror rule A (≥ 15 pp, per episode, 30 sessions, same sign at 10). Q8: no wash note on Signals' ADD list / the redeploy headline.

## Pre-registration: re-buy-after-loss hold criterion (Q7), committed 2026-12-02, before the readout exists or has run

Owner answers: Q7 on 2026-11-29, plus two clarifications on 2026-12-02 before any code was written (AskUserQuestion): include rule A's median criterion, and count the verdict only at fixed checkpoints. This note fixes the test before any figure is seen. Changing it after the first run would be post-hoc and needs a fresh pre-registration.

*Amended 2026-12-02, same day, still before the readout exists or has run.* An independent Opus planner check (Opus 5.5, verdict AMEND BEFORE FIRST RUN) found four definitional defects, now fixed below: episodes didn't break at a sale; same-day ordering; a priceless sale read as a loss; two-way cell precedence. It also found no stopping rule. The owner chose the stopping rule, the sunset and the split rule (AskUserQuestion, 2026-12-02). The planner's estimates, order of magnitude:
- One read passes falsely about 10–12% of the time if episodes are independent, and about 18–19% if re-buys cluster in a few sell-off windows. More episodes don't fix the clustered case.
- Criterion 3 is nearly implied by criterion 2 (kept for parity with rule A, not as an extra safeguard).
- The floors may already be met on 2026 history.

- **Population:** every journal BUY (not SPLIT), dated by the trade's own ET date. A back-dated buy keeps its own date.
- **Cells (disjoint; precedence in this order):**
  - `rebuy_after_loss`: at least one FIFO lot of the same ticker closed at `gain < 0` (from `tax_report.build_realized_lot_ledger`) by a SELL dated 0 to `TAX_WASH_SALE_DAYS` (30) calendar days before the buy (inclusive), whatever that sale's net gain.
    - On the buy's own date, a loss sale counts only if its `traded_at` is earlier than the buy's.
    - When either row has no time of day, it counts, and the readout prints the number of such same-day pairs.
  - `unknown_cost`: no loss lot in the window, but at least one lot with `gain is None`, or one closed by a SELL with no price, in the window.
    - The ledger reads a priceless SELL as proceeds 0, which would fabricate a loss (tax_report.py ~148), so such a lot is never a loss here.
    - Counted in neither decisive cell; printed as its own count.
  - `other_buy`: every other BUY. `rebuy_after_gain_only` (the window holds gain lots only) is printed as an exploratory sub-cell of it, never decisive.
- **Episodes:** buys on one ticker no more than `enter_now_readout.EPISODE_GAP_SESSIONS` (3) NYSE sessions apart form one episode, with two exceptions:
  - any SELL of that ticker between two buys ends the episode;
  - a buy in `rebuy_after_loss` starts a new episode unless the buy before it on that ticker (with no SELL between) is also `rebuy_after_loss`: re-buys off the same loss sale(s) group into one episode under the same 3-session gap. *Amended 2026-12-02, still before the readout has run (owner, AskUserQuestion, after the Opus review of the A2-4 build): the original "always starts a new episode" made scaling back in over three days count as three re-buy episodes, the clustered case the planner put at ~18-19% false-pass. A new loss sale always comes with a SELL, so it still starts a new episode.*

  An episode is graded from its first buy and takes that buy's cell. This is a pre-split before `group_episodes`, never an edit to it: rule A's pre-registered episodes must not change.
- **Outcome:** alpha vs SPY close to close, both legs from the close of the first buy's date (the next NYSE session's close if that date isn't a trading day), at 30 NYSE sessions (`GATE_LEDGER_HORIZON_TRADING_DAYS`) and at 10 (`ENTRY_REGIME_GO_LIVE_EARLY_HORIZON`).
- **Criteria, all four must hold** (mirror of `entry-regime-check.md` §4, including its 2026-11-22 criterion-4 clarification):
  1. Each decisive cell has at least `GATE_LEDGER_FIRM_CALLS` (15) episodes and at least `GATE_LEDGER_MIN_TICKERS` (5) distinct tickers at 30 sessions.
  2. At 30 sessions, `rebuy_after_loss`'s per-episode beat-SPY share is at least `ENTRY_REGIME_GO_LIVE_MARGIN_PP` (15) percentage points below `other_buy`'s.
  3. At 30 sessions, `rebuy_after_loss`'s median alpha is below 0.
  4. At 10 sessions, `rebuy_after_loss`'s beat-SPY share is below `other_buy`'s (direction only, no margin), with both cells meeting the criterion-1 floors at 10 sessions.

  If a floor isn't met, the verdict is "not enough data" and there is no hold.
- **When the verdict counts, and when the question closes** (owner 2026-12-02):
  - The script may print its figures at any time. A verdict counts only at pre-set reads: the ~2027-02-15 strategic review, then each calendar quarter-end. Each read is listed under CLAUDE.md "Dated gates" before it is run. *Mechanics (A2-4 build, Opus review 2026-12-02; no criterion changed): a read counts only when the script is run with `--counted-read <checkpoint>`, a listed checkpoint on or before today; it is evaluated as of that date (buys after it left out, maturity judged at it), so a run a day late reproduces it. 2027-02-15 is Presidents' Day. Without the flag every run is informational.*
  - **The first counted read at which criterion 1 is met is the decision read.**
  - If all four criteria are MET there, the pass must be confirmed at the next counted read (all four MET again on the cumulative sample) before it licenses a design.
  - If any criterion is NOT MET at the decision read or at the confirming read, the question closes: no further counted reads. Reopening it needs a fresh pre-registration with its own wait.
  - If criterion 1 is still unmet at the 2027-12-31 read, the question closes as "not enough data" (no hold).
  - Below the floors the printer says "NOT ENOUGH DATA", never "NOT MET". (`go_live_check`'s `overall` reads "NOT MET" on thin data; branch on `data_sufficient`.) Otherwise a short sample would close the question by mistake.
  - The verdict is printed only for the pre-registered population above (no date filter, episode gap 3).
- **A pass does not switch anything on.** It licenses designing a re-buy hold: planner, then the owner's decision, then an Opus-reviewed build. The readout wires no hold. The wash-sale note (A2-3) is awareness only and does not depend on this verdict. A hold designed from a pass extends the existing recent-trade checks (`entry_eligibility.check_journal` sold-today, G-24's add cooldown), not a parallel one. Its window gets its own constant, not `TAX_WASH_SALE_DAYS`.
- **Reported alongside, not decisive.** These are pre-registered so the design step weighs them as planned, not picked after the fact:
  - the deferred-loss $ per cell; absolute returns; the winners a hold would have missed;
  - each cell split by rule A's verdict at the buy date (`entry_regime`), by `trigger_type` (app-prompted vs self-initiated), by stock vs ETF, and by new position vs add;
  - the number of distinct calendar months, and the largest single ticker's share, in each cell;
  - criterion 2's gap with the most frequent ticker dropped from `rebuy_after_loss`;
  - days since the loss sale split 0–`ADD_WINNER_COOLDOWN_DAYS` (10) vs 11–30 (exploratory);
  - the realized P&L of the lots each episode opened;
  - unpriceable episodes per cell;
  - the figures split at the population events below.

  **Owner 2026-12-02: a design licensed by a pass must address any of these splits that reverses the gap's sign.** It is not a veto.
- *Population events (dated footnotes; the criteria above are unchanged):*
  - *2026-11-30: rule A went live* (A1 `82e7a30c`). Fewer app-prompted buys on falling-trend days changes `other_buy`'s mix.
  - *2026-12-02: A2-3 wash-sale note ships* (`ade028a0`, pushed with A2-4 the same evening). Later re-buys are made despite a warning.

No new owner value beyond the 3.0× stopgap. Constant: `NEW_BUY_LEVERAGE_STOPGAP_X = 3.0` (gate; strict `>`).

## Commit A1 — `feat(entry): hold new entries on a falling S&P 500 trend; hold adds when correlation can't be read`

Decision-bearing; Opus review; `_SYNTH_SCHEMA_VER` 47 → 48.

- **A1-1 shared trend fetch** (mechanical): new `stock_analyzer/market_trend_fetch.py` (network; not a gate file): `fetch(as_of)` raises, `fetch_or_none(as_of)`. Body moved verbatim from app.py `_trend_result_ok` (~5006-5025: same `trend_symbols()`, `history_start`, exclusive `end=as_of+1`, `auto_adjust=True`, `data._retry`). app `_trend_result_ok` becomes a `st.cache_data` wrapper over `fetch`; `_cached_market_trend` unchanged. One source for the dock tiles, 🌐 Macro, the banner and the gate.
- **A1-2 new gate module `stock_analyzer/trend_hold.py`** (pure; joins `_GATE_FILES` and `tests/test_margin.py` `_GATE_MODULES`; no margin / streamlit / db import):
  - `state_from(trend_result, now_et)`: `as_of = market_trend.as_of_session(now_et)` → `entry_regime.read(trend_result, None, as_of)` → `entry_regime.decide(read, "A")` → `{"state": "hold"|"clear"|"unknown", "as_of", "spx_label", "spx_reason", "rule_version", "label_text", "close_text"}`. `trend_result` None, a mismatched as_of or no S&P label → `"unknown"`, never clear. VIX passed as None (rule C not live).
  - `entry_hold(trend_state)`: `"hold"` → check `"trend"`, gate_id from ctx `gate_ids["trend"]`; `"unknown"` → check `"trend_unread"`, gate_id None; `"clear"` → None. clears_when "on the first day after an S&P 500 close that reads Steady or Rising" (as-of is strictly the prior session).
  - `grow_hold(trend_state)`, `also_clause(trend_state)`, `apply_to_grow(grow, trend_state)` (never mutates), `signature(trend_state)` = `(as_of_iso, state, label)`, `failure_line(payload, entry_run=None)` (unknown only), `banner(trend_state, held_names)`.
  - Wording, no probability or beat figure: "📉 Trend hold — S&P 500 is {Weakening|Falling} (as of {close_text})"; body "New entries are held while the S&P 500's trend label is Weakening or Falling ({reason}). {N} name(s) would otherwise be Ready: …. Clears on the first day after an S&P 500 close that reads Steady or Rising."; unread "Market trend couldn't be read — new entries held … Clears when the S&P 500 trend can be read — re-checked every time you open this page." Distinct from "🛡️ Protect Mode".
- **A1-3 shared check** (`entry_eligibility.py`): `check_trend(ctx)`, where `ctx["trend_state"]` None = not wired → no hold (`check_journal` precedent). Append LAST to `DEFAULT_CHECKS` (~372), so G-29 / G-28 populations are unchanged. `"trend_unread"` joins `_ABSTENTION_CHECKS` (~380). `trend_state=None` on `entry_check` (~393), `watchlist_run_ctx` (~470) and `watchlist_ticker_ctx` (~482). `HELD_KIND_LABELS` trend / trend_unread; `watchlist_banner(..., trend_state=None)` trend block; `email_footer_lines` hold / unread / clear lines; `analysis_gate_tiles` "Market trend" tile; `analysis_hold_banner` source line; `analysis_entry_hold(..., trend_hold=None)` held-Buy branch withholds the add size (Q3); `analysis_entry_decision` passes `run_ctx["trend_state"]`.
- **A1-4 Watchlist card + ledger:**
  - `watchlist_advisor.py` ~881 passes `trend_state` and `gate_ids["trend"] = "G-37"`; ~1364 `_HOLD_SUPPRESSION_KIND["trend"] = "entry_trend"`; ~1439 `suppression_kind="entry_trend"` only when every hold on the card is `"trend"` (sole hold).
  - `gate_ledger.py` `_WATCHLIST_KIND` / `_WATCHLIST_REASON` / `_WATCHLIST_ACTION` (ENTRY_HELD) and `WATCHLIST_HOLD_LABELS["G-37"]="market trend"`. NOT in `_ENTRY_HOLD_KINDS` (held tickers kept; owner ruling 6). `build_watchlist_suppression_rows(..., now_et=None)` drops pre-09:30-ET entry_trend rows only (Batch 2 precedent; G-28 / G-29 untouched, named as sibling). The G-37 lane `"downgrade"` is in `entry_call_action.WITHDRAWAL_LANES`, so a trend hold withdraws an earlier open Enter Now call; pin with a test.
  - `gate_registry.py`: G-37 (Watchlist ENTER_NOW held) and G-37g (Grow Today new pick / ETF pick / add held).
- **A1-5 Grow Today final pass:** `daily_briefing.build_daily_briefing(trend_state=None, corr_gate_wired=False, …)` (~4989); right after `_grow_today(...)` (~5238), `grow = trend_hold.apply_to_grow(grow, trend_state)`.
  - None → unchanged + `"trend_hold": None`.
  - clear → + `"trend_read"` caption.
  - Early-return days (`entry_hold` set or bear tone) with hold / unknown: nothing moves, no rows; copy `entry_hold`, append `also_clause` to banner and clears_when; set `trend_hold`.
  - Full-evaluation day with hold: `entry_hold = grow_hold(state)`; `trend_held_picks` / `trend_held_adds` (incl. ETF; `{ticker, gate_id: "G-37g", price, composite_score, momentum_score, sector, asset_type, reason, clears_when, counterfactual: True, gate_value: None, gate_threshold: None}`, sizing stripped); `trend_held_other` = overflow + flat-day (not ledgered); empty `new_picks` / `add_positions` / `overflow_picks` / `flat_day_held`.
  - Unknown: same moves, check `trend_unread`, gate_id None.
  - The keys are always present.
  - `gate_ledger`: `_BUCKET_LANES` / `_BUCKET_GATE_ID` (G-06g precedent); at ~134 the early `return []` on an `entry_hold` dict is skipped when its check is trend / trend_unread; a bear day still yields only the G-23 row.
- **A1-6 CorrNoneProceeds:** new pure gate module `stock_analyzer/corr_add_unread.py`: `decide(pair_blocks, cluster_blocks, wired)`, which returns None unless `wired is True` and a map is None.
  - `_grow_today(corr_gate_wired=False)`; `_add_block_gate` (~1302-1364) `"CORR_UNREAD"` right after `CORR_UNMEASURED`, before `BETA_UNKNOWN`.
  - Bull add loop (~3006) appends to `entry_held_adds` with check `corr_unread`, gate_id None (no ledger row).
  - Reason "Correlation pauses couldn't be checked this run ({which}: the correlation map couldn't be built), so this add is held until they can be."; clears "on the next 🏠 Home build that can read your holdings' correlations".
  - app passes `corr_gate_wired=True` at both `build_daily_briefing` calls (~7928, ~8372); the cron passes nothing.
  - Reword app ~12450 / ~12508 (bull day) and the Home Structural banner ~9281 (None vs `{}`); dated D4-reversal note in the `pair_add_gate` / `cluster_add_gate` docstrings.
- **A1-7 other buy surfaces:**
  - `redeploy_buy_check.decide(trend_state=None)` adds `check_trend` to its explicit `checks=` (~410) + `_entry_leg` branches; app `_redeploy_buy_check` (~2858) passes the state.
  - `headless_alert_engine.compute_morning_picks`: one `market_trend_fetch.fetch_or_none(as_of_session(now))` per run → `trend_hold.state_from` → `build_daily_briefing`, `entry_context["trend_state"]`, `diag["trend_hold"]`; own try, failure = unknown. `_live_entry_context` (~1150) and `compute_watchlist_entries` (~1441) likewise.
  - `cron_runner._entry_hold_text` (~480) trend / trend_unread branches; `trend_hold.failure_line` beside `macro_read.failure_line` (~2941 scan, ~3107 intraday); log line `entry trend: state=… label=… as_of=…`.
  - App: Home `_synth_sig` (~7763) + `_SYNTH_SCHEMA_VER` 48; the Grow Today render (~11101) lists trend-held names (no size, no trade button); Watchlist ~31678 / ~31804 / ~31845; Analysis ~27893. Each reads `trend_hold.state_from(_cached_market_trend(as_of_iso), _now_et())`; no new session_state cache (no `coord_freshness` entry).
  - Covered automatically by `entry_hold` (verify, don't edit): `tone_freshness.grow_count_text` / `grow_header_view`, `redeploy_buy_check.grow_day_hold`, `entry_eligibility.journal_hold_note`, `hold_reasons.leads_note` / `adds_paused_note`, `entry_posture`, `sizing_path`.
- **A1-8 readout keeps a hold cell:** new pure `enter_now_readout.ledger_held_calls(gs_rows)`. G-37 → `rec_type "enter_now"`; G-37g new_pick lane → `"new_pick"` (exploratory). `rec_date` = the hold's ET date, `price_at_surface = price_at_suppress` (pre-amendment reference line only), `held_live = True`, `already_held = "unknown"`. Unioned with the recommendations rows before `dedupe_calls`. Alpha stays close-to-close from the rec_date close. The script prints "live-held calls: N (first dated …)" + a rule-A mismatch count. C3 (daily shadow, never built) retired.
- **A1-9 docs (same commit, policy prose on the Opus lead):**
  - `entry-regime-check.md` Status + §4 dated go-live amendment (deploy date, union population, Q1 retire rule, sole-hold definition, the overflow / flat-day move as a population event for `overflow_pick` / `new_pick` rows and the G-32 shadow) + §5 C3 retired + §6 U6–U14.
  - `requirements.md` §2A.3 G-37 / G-37g, G-34 corr_unread leg, F-325, a §2A amendment line.
  - `cluster-add-gate.md` / `pair-add-gate.md` D4 reversal.
  - `review-policy.md` reasons for `trend_hold.py` / `corr_add_unread.py`; CLAUDE.md `_GATE_FILES` count.
  - architecture module rows + the `market_trend` / `entry_regime` "display / measure only" text (docstrings too; the `test_entry_regime` import allowlist gains `trend_hold.py`).
  - User Guide (Grow Today, Watchlist, Analysis), shipped-log, bug-register (EnterNowInProtect rule A live, CorrNoneProceeds FIXED), queue line.
  - **Folded in by the owner 2026-11-30 (comment only, gate file, rides A1's Opus review):** `stock_analyzer/earnings_date.py` module docstring lines 5-6 say "CRWD showed 11-23 against the real 12-01"; CrowdStrike moved its report to 11-23 (with the Zscaler deal), so Yahoo was right. Reword to keep the NVDA / TGT past-date examples and drop the CRWD claim (or state it as "a date that may be a past report or a stale one"); no code change. If a test pins that docstring text, update it.

## Commit A2 — `feat(sizing): hold new sizes above 3.0x leverage; flag wash-sale re-buys`

Leverage part decision-bearing; wash note awareness; no `_SYNTH_SCHEMA_VER` bump.

- **A2-1 new gate module `stock_analyzer/leverage_stopgap.py`** (pure; `_GATE_FILES`; `_GATE_MODULES`; no margin import). Constant `NEW_BUY_LEVERAGE_STOPGAP_X = 3.0` beside `DAILY_NEW_POSITION_BUDGET_PCT` ("GATE, not awareness-only, unlike the LEVERAGE_* block; owner 2026-11-29 Q5; strict >; replaced by LeverageLimits").
  - `apply(basis_result, gross_book)`: only state `"ok"` is examined.
  - Leverage = `gross_used / basis`, with `gross_used = gross_book` (source journal) or `gross_book − frame_adjust` (source broker); each pair is one freshness.
  - Missing / non-positive → `"unknown"` ("account leverage couldn't be measured"; the budget's existing unknown path withholds the size).
  - `> 3.0` → `"called"`, `called_by: "leverage"`, `leverage`, `leverage_max`, reason "account leverage is {x:.2f}× ({basis}), above the 3.0× limit that holds new-position sizes until leverage limits are set".
  - Wiring: last line of `effective_capital.reconciled_basis`; `broker_fields` gains `called_by` / `leverage` / `leverage_max`; `daily_budget.allocate` copies `called_by` per ticker; `apply_to_sizing` sets `budget_leverage_held`.
  - Stale inputs are already the budget's "unknown" (no new multi-day silent hold). App / cron parity via `reconciled_basis` (cron scan ~2652, intraday ~3176). `_leverage_cache` stays awareness-only.
- **A2-2 wording for leverage "called":**
  - `hold_reasons.budget_note` leverage text; `BUDGET_LEVERAGE_HELD`; `leverage_banner_text` (no $).
  - `budget_view` `rec_budget_state` (+ mirror `cron_runner._rec_budget_state` ~160, pinned equal), `card_note`, `_exhausted_note`, `_from_entry`, `_gt_result`, `_wl_result`, `risk_footer` / `_unsized_why`, a `buy_preview` leverage branch ("… This entry is not blocked."), `leverage_banner`.
  - `notify._budget_notes` / `_budget_banner` (~67 / ~107).
  - app Grow Today (~10986, ~11819 / ~12170, ~12630), Watchlist / Analysis status, Trade Journal preview.
  - Banner: "⛔ New-position sizes held: account leverage is 3.24× (…), above the 3.0× limit. Buy calls still show, without a size. Sizes return when leverage is 3.0× or lower."
- **A2-3 wash-sale note** (mechanical after spec): new pure `stock_analyzer/wash_sale_note.py` (awareness; not `_GATE_FILES`).
  - `loss_lots(trades_df, around)`: per FIFO lot via `tax_report.build_realized_lot_ledger` across the tax years [around−30, around+30] touches; `gain < 0`; `gain is None` kept as `unknown_cost`; inclusive calendar-day window `≤ TAX_WASH_SALE_DAYS`, `sell_date ≤ today`.
  - `effective_buy_date(now_et)`: today ET if a trading day, else the next one.
  - `note(ticker, lots_map, buy_date, *, mask=False)`: "⚠️ Wash sale: you sold {TK} at a loss on {date(s)} ({N} shares, −$Y). Buying it by {latest loss-sale date + 30} defers up to $Y of that loss: it moves into the new shares' cost basis and counts when you sell them, not now." `unknown_cost` variant without $; mask hides $ and shares.
  - Surfaces (render / post-compute, never in the memo): Grow Today pick / add cards, Watchlist ENTER_NOW, Analysis BUY Trade Plan, Trade Journal BUY confirm (the trade's own ET date), the 09:45 pick / Watchlist / 11:30 emails (escaped in `notify`, unmasked). W-06 in §2A.4.
- **A2-4 re-buy readout:** pure `stock_analyzer/rebuy_after_loss_readout.py` (`_GATE_FILES`, like `enter_now_readout`) + read-only `scripts/rebuy_after_loss_readout.py` (`db.set_readonly(True)`, no writes).
  - Population: every journal BUY (not SPLIT).
  - Cells: `rebuy_after_loss` (a FIFO loss lot of the ticker sold 0–30 calendar days before the buy's ET date), `other_buy`, exploratory `rebuy_after_gain_only`.
  - Outcome: alpha vs SPY close-to-close from the buy-date close at 10 and 30 NYSE sessions; beat share + median; episodes via `enter_now_readout.group_episodes`; floors `GATE_LEDGER_FIRM_CALLS` / `GATE_LEDGER_MIN_TICKERS`; deferred loss $ per cell. No hold wired.
  - The Q7 criterion is committed in a plan note before the first run.
- **A2-5 docs (Opus lead):** `requirements.md` G-38, F-326 / F-327, W-06; architecture constants row; `coordination-caches.md` budget cache fields; review-policy reasons for `leverage_stopgap.py` / `rebuy_after_loss_readout.py`; User Guide; shipped-log; bug-register (ReentryWashSale note + readout shipped, hold pending; LeverageLimits notes the stopgap); constants_doc check.

## A2b build spec (lead, 2026-12-02; for the implementer, build after the close)

Two commits, tests first in each:

1. `feat(journal): note a wash-sale re-buy on every buy surface` (A2-3). Awareness only. The new module is not in `_GATE_FILES`. But it touches `app.py` cards, `notify.py` and `cron_runner.py` email builds, so check the staged set against `_GATE_FILES` and get an Opus review if any member is staged.
2. `feat(readout): add the re-buy-after-loss readout` (A2-4). `stock_analyzer/rebuy_after_loss_readout.py` joins `_GATE_FILES` at creation (same reason as `enter_now_readout`), so this needs an Opus review. Add its one-line reason to `docs/review-policy.md` in the same commit.

F-IDs: F-330 (wash-sale note), F-331 (re-buy readout); W-06 in `requirements.md` §2A.4 after W-05 (~line 155). The Opus lead writes these docs, not the doc-writer.

**A2-3 `stock_analyzer/wash_sale_note.py`** (pure; no streamlit / db / network import):
- `loss_sales(trades_df, ticker, buy_date) -> list[dict] | None`: `None` when `trades_df` is None. Build `tax_report.build_realized_lot_ledger(trades_df, year)` for each tax year that `[buy_date − TAX_WASH_SALE_DAYS, buy_date]` touches (a Dec 15 sale and a Jan 10 buy need both years). Keep rows for `ticker` with `buy_date − TAX_WASH_SALE_DAYS ≤ sell_date ≤ buy_date` (inclusive calendar days) and `sell_date ≤ today_et()`. A row with `gain < 0` is a loss; a row with `gain is None`, or one closed by a SELL with no price (the ledger's `or 0.0` at tax_report.py ~148 would fabricate a loss), is `unknown_cost`. Gains are dropped.
  - Dates are ET (`market_time.today_et`; trade dates as `db.load_trades` normalizes them).
  - **Do not copy `tax_advisor.wash_sale_risk` / `wash_sale_violation_after_harvest`.** They take a UTC `.date()` of `traded_at` (UtcDateSlice sibling, tax_advisor.py ~437 and ~489). Name them in the commit body and add them to the UtcDateSlice row; don't fix them in this commit.
- `effective_buy_date(now_et) -> date`: today if `data.is_trading_day(today)`, else the next trading day.
- `note(ticker, sales, *, mask=False) -> str | None`: None when `sales` is empty or None. Text: "⚠️ Wash sale: you sold {TK} at a loss on {date(s)} ({N} shares, −$Y). Buying it by {latest loss-sale date + 30 days} defers up to $Y of that loss: it moves into the new shares' cost basis and counts when you sell them, not now."
  - `unknown_cost` variant: the same without the $ figures, saying the cost is unknown.
  - `mask=True` (Hide values) drops $ and share counts.
  - Plain text: no `**`, and no bare `$…$` pair (callers escape for markdown / HTML at the sink).
- **Surfaces:** compute at render / email build time, never inside the Home synthesis memo (no `_SYNTH_SCHEMA_VER` bump). Shown as a caption under the card's existing notes:
  - Grow Today pick cards: app.py `for _gp in new_picks` loop (~11756), beside `grow_rr_note.card_note` (~12025).
  - Grow Today add cards: the `for _ga in add_pos` loop (~12279), beside `grow_rr_note` (~12384).
  - 📋 Watchlist ENTER_NOW cards: beside `rr_target_note` (~32571).
  - 📈 Analysis BUY Trade Plan: beside the `_ps_bud_note` caption (~29960).
  - 🧾 Trade Journal BUY confirm: beside `budget_view.buy_preview` (~33979). Use the trade's own ET date, not `effective_buy_date`.
  - Emails: a `wash_notes: dict[str, str] | None = None` kwarg on `notify.render_daily_action_email` (~912, the 09:45 morning email; cron ~2949), `render_watchlist_entries_email` (~1388; cron ~3031) and `render_intraday_entry_email` (~1179; cron ~3245). None keeps the output byte-identical. Escape with `util.safe_html` at the sink; not masked. Cron reads trades with `db.load_trades_or_none()`; None → no notes, never a failure.
  - Not on 📡 Signals' Diversification ADD list or the redeploy headline (Q8).

**A2-4 readout:**
- `stock_analyzer/rebuy_after_loss_readout.py`, pure:
  - Assign each journal BUY (not SPLIT) a cell per the amended pre-registration: precedence `rebuy_after_loss` → `unknown_cost` → `other_buy` (+ `gain_only` flag), with the same-day `traded_at` ordering rule and the same-day-pair count.
    - Cell assignment needs the GAIN rows too, so read the ledger rows directly or add a raw variant beside `wash_sale_note.loss_sales`. `loss_sales` alone (losses + unknown only) can't produce `gain_only`.
    - A lot closed by a priceless SELL is `unknown_cost`, never a loss.
  - Episodes: first pre-split each ticker's buys at every SELL of that ticker and at every `rebuy_after_loss` buy whose previous buy in the segment isn't `rebuy_after_loss` (amended 2026-12-02, see the pre-registration), then run `enter_now_readout.group_episodes` (gap `EPISODE_GAP_SESSIONS`) within each segment. Never edit `group_episodes` (rule A's episodes must stay byte-identical).
  - Verdict printing per the stopping rule: "NOT ENOUGH DATA" whenever `data_sufficient` is False (never `overall`'s "NOT MET"). A NOT MET with the floors met prints that it closes the question. A first MET prints "pass, needs the confirming read".
  - Print the pre-registered "reported alongside" splits as exploratory lines.
  - Map the cells onto `enter_now_readout.go_live_check` with `rule_field="cell"`: "hold" = `rebuy_after_loss`, "clear" = `other_buy`. That reuses the four pre-registered criteria verbatim (section "Pre-registration … (Q7)" above). Never re-implement them.
  - Print the deferred-loss $ per cell and the `gain_only` / `unknown_cost` counts as exploratory lines.
- `scripts/rebuy_after_loss_readout.py`: `db.set_readonly(True)` first, no writes, no LLM. Alpha via `predictive_analytics.forward_alpha_at_horizon(..., anchor="close")` at `GATE_LEDGER_HORIZON_TRADING_DAYS` and `ENTRY_REGIME_GO_LIVE_EARLY_HORIZON`, wired as in `scripts/enter_now_regime_readout.py` (~312-363).
  - The verdict prints only for the full population. `--since` prints figures with "no verdict (not the pre-registered population)".
  - The header names the next counted read (~2027-02-15) and says a verdict on any other date is informational.

**Tests (write first, see "Tests the build must include" A2 → wash note / readout):** add these on top of that list:
- a Dec 31 21:00 ET sale stored as a Jan 1 UTC timestamp counts as Dec 31;
- a Saturday Grow Today visit dates the buy Monday, and a holiday Friday rolls to the next session;
- each email renderer is byte-identical with `wash_notes=None`;
- the readout's cell mapping feeds `go_live_check` unchanged (pin `rule_field="cell"`, "hold" / "clear");
- the script imports no write path (AST: `set_readonly(True)` before any `db.` read);
- from the 12-02 planner check:
  - buy Mon → loss sale Tue → buy Wed gives two episodes, the second `rebuy_after_loss`, and rule A's `group_episodes` output is byte-identical;
  - a same-date loss sale timed after the buy → `other_buy`; timed before → rebuy; no time of day → rebuy, and the same-day-pair count goes up;
  - a priceless loss SELL → `unknown_cost`;
  - one gain lot + one unknown-cost lot → `unknown_cost`; a loss lot + a gain lot → rebuy; a mixed-lot sale with a net gain but one losing lot → rebuy;
  - below the floors the printed verdict is "NOT ENOUGH DATA", never "NOT MET"; NOT MET with the floors met prints the closing line;
  - `--since` or a non-default gap prints no verdict.

## Risks and coordination

- **Duplicate deciders:** Protect Mode (G-29 / G-23) binds first; the trend binds only when nothing else holds, so no existing ledger series changes. The dock, 🌐 Macro and the gate read one `_cached_market_trend(as_of)`.
- **Measurement:** G-37 is sole-hold only, held names kept, no pre-open app rows. G-37g ledgers would-be calls only. Never pass G-37 through `_ENTRY_HOLD_KINDS`.
- **None semantics:**
  - `trend_state` None = not wired; `{"state": "unknown"}` = unread (abstention hold, red cron lane).
  - Corr maps: None + wired = hold; None + not wired (cron) = unchanged.
  - Leverage unmeasured → budget "unknown".
- **Wording overclaims to pre-empt:** "returns after the open" on a pre-open trend day (`also_clause`); `_entry_hold_text` falling back to "isn't today's session"; `buy_preview` "couldn't be checked" for a leverage hold; Structural banner "Couldn't verify" vs "held"; the banner's leverage differs from 🔗 Risk Analysis's `_leverage_cache` ratio (no lag correction): the banner names its basis, the User Guide says so.
- **Siblings named, not fixed (→ register):**
  - G-28 / G-29 pre-open app rows.
  - The cron grow computes adds without G-25 / G-26.
  - Analysis held-add sizing skips G-25 / G-26 / news (D5).
  - Market Scanner "Strong Buy" (InformOnlyLabels).
  - Partner-side unpriced holding only captioned (`pair_add_gate.unchecked_disclosure`).
  - TrendHoldDebriefLine.
  - Wash note absent on the redeploy headline (Q8).
- Don't split same-file diffs by hand (memories `split_commit_same_files`, `verify_staged_blobs`).

## Tests the build must include

**A1:**
- `state_from` as-of mapping: Sat / Sun / Mon pre-open / Mon 18:00 → Fri; Thanksgiving Thu and Fri 11-27 → Wed 11-25; DST Sun 11-01 / Mon 11-02 → Fri 10-30; a UTC-aware 02:30 Sat clock → Fri.
- Labels: weakening / falling → hold; steady / rising → clear; None / mismatch → unknown.
- `check_trend` None → no hold; unknown → `trend_unread` in `_ABSTENTION_CHECKS`.
- Ordering: bear + trend → tone (G-29, no G-37); macro + trend → G-28; trend + earnings_unknown → binding trend, no G-37 row; trend alone → G-37; a held ticker still gets G-37.
- Pre-open: 09:29 drops the G-37 row, 09:30 keeps it, G-28 / G-29 unaffected.
- `apply_to_grow` moves + strip + rows; early-return days; bear day = one G-23 row; `build_suppression_rows` non-empty for a trend `entry_hold`; budget `collect_candidates` sees no held item.
- G-37 withdraws a prior open enter_now call.
- Redeploy trend leg + `grow_day_hold`.
- Cron `_entry_hold_text("trend")`, `failure_line` only for unknown, intraday log.
- AST wiring pins: every production `entry_check` / `watchlist_run_ctx` / `build_daily_briefing` caller passes `trend_state`; app passes `corr_gate_wired=True` at both brief calls.
- Import allowlists.
- Readout union dedupe + mismatch count + go-live block on the union.
- Corr: wired pair None / cluster None / both → CORR_UNREAD, gate_id None, no ledger row; G-16 / G-26 / ENTRY / G-06 bind first; thin → CORR_UNMEASURED; not wired → byte-identical; flat day → no add.
- Registry / §2A.3 anti-rot.
- Memo signature changes on a trend flip.

**A2:**
- Boundaries: 3.0 → clear; 3.0 + 1e-9 → called; ≤ 1 clear.
- unknown / net-zero called pass through.
- Journal vs broker gross; gross None → unknown.
- Late BUY raises leverage across the line; late no-time SELL overstated (tightening) + `lag_uncertain`.
- Weekend and DST visits.
- Called-state plumbing and every wording site says leverage.
- No margin import.
- Wash note:
  - FIFO mixed lot.
  - Day 30 in / 31 out.
  - Dec 15 sale → Jan 10 buy.
  - Saturday → Monday buy date.
  - Back-dated Journal buy.
  - `unknown_cost`.
  - Split between the sale and the re-buy.
  - `trades_df` None → None.
  - Mask.
  - No `**` / bare `$` pair.
- Readout cells / episodes / floors on a synthetic journal.

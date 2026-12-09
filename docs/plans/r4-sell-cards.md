# R4: sell cards — right size, one per name, right band

**Status (2026-12-09 tidy):** SHIPPED 2026-12-06, C1-C8 complete (`a43582e7`, `5aedfb17`, `ebf2dc66`, `818285c0`, `65da512a`, `b151af63`); docs/shipped-log.md 2026-12-06; option-A tripwire (iii) stays in CLAUDE.md.

**Status:** DESIGNED 2026-12-06 (Opus planner `claude-opus-5-5`, read-only, PROCEED WITH CHANGES; lead spot-checked row #1 at `risk_advisor.py:203-250` / `beta_repair.py:236-241`). **Owner answered Q1–Q5 2026-12-06, all recommended:** Q1 (a) the top b·w contributor whose beta is above the book's; Q2 the larger ask keeps the card, tie → ceiling; Q3 fold a covered risk-off trim into the same-name card (view only); Q4 option B + the option-A tripwire; Q5 all moves approved, C8 stays last in R4. **Wave 1 (C1 + C2) built, both Opus FIX-FIRST → SHIP, 0 blocking** (this commit; at review C1 gained `risk_advisor.trim_target_tickers` for G-01 / the Rebalancer and the `rec_events` pick, C2 removed Risk Analysis's unsized "SAME action" line and added `same_name_annotations`). **Wave 2 (C4 + C5) built, both Opus FIX-FIRST → SHIP, 0 blocking** (this commit; at review C4's PROTECTIVE_TRIM got a neutral line (dollar-sized, not journal-sized) and C5 excluded the "Other" bucket). **Wave 3 C6 built, Opus SHIP, 0 blocking** (this commit; 3 follow-ups logged: PremortemNewsHoldWording, CriticalNewsHidesDetWatch, DetWatchSilencesNews). **Wave 3 C3 built, Opus FIX-FIRST → see commit** (the review found a folded negative-news note lost with the collapsed card; fixed with `decision_bucket.NEWS_FOLD_NOTE_KEY` / `act_name_collapse.RISK_OFF_NEWS_KEY`, plus a need-0 rider). **C7 built, Opus FIX-FIRST (the rider carried the re-entry trigger onto a sale) → fixed: always the no-re-entry trigger; SHIP (`65da512a`).** **C8 built, Opus SHIP, 0 blocking** (this commit; new `trim_landing.py`, the card prints the whole-share landing beside the target; "large weak holding" wording). **R4 COMPLETE 2026-12-06.** 3 rows proposed to leave R4, 2 split (§1). No constant changes value; no new threshold.

File:line references are at HEAD `fd33909b`.

## 1. Row check at HEAD (impact = what the defect does to the owner's sale; money first)

| # | Row | At HEAD | Evidence (file:line) | Impact | Goes to |
|---|---|---|---|---|---|
| 1 | BetaTrimTopBelowBook | Still happens | Candidates ranked by b·w with only a `b>0` filter (`risk_advisor.py:203-217`); the walk takes the first name not bought today and never compares b with the book beta (`:239-250`). A name with pb ≤ the book's target gets D>mv or None from `dollars_to_target_trim` (`beta_repair.py:239-241`), so the card falls to the capped 50% trim, which raises beta (`:362-372`) and gives a negative `_saved_10` (`:378`, `:404`). | **Wrong name sold** (Tune-up and the Risk Analysis HIGH card) | C1 |
| 2 | ThreeSellAsks | Still happens | Home settles each Tune-up card against Act Today only: ceiling via `held_trim_owner.reconcile_tuneup`, beta via `tuneup_cover.reconcile_trim_drivers` (`app.py:10669-10679`). Nothing compares the beta and ceiling cards on one name (`tuneup_cover.py:105-121`, `held_trim_owner.py:188-246`). | **Oversell by stacking**: two "do that sale first" lines that don't mention each other | C2 |
| 3 | RiskAnalysisBetaNoActLine | Still happens | Only `single_name_concentration` gets the Act Today line (`app.py:20841-20870`). | Possible double sell; same decision as #2 | C2 |
| 4 | SellSizeJournalSharesSiblings | Partly fixed | Act-kind cards have the Robinhood line (`app.py:13618-13631`; `broker_qty_check.card_line` keys on `kind`, `broker_qty_check.py:183-226`). Review-origin trims in the Act bucket render via `_render_review_card` (`app.py:14355`) without it; Signals, Catalyst Watch, Rebalancer, Tune-up, the sector plan and the 📒 prefill (`app.py:13718`) have none. The "aware lane" leg is obsolete. | **Size** read off the journal when it differs from Robinhood | C4 (Act-bucket Review trims); rest → new R7 row |
| 5 | SecondSectorEarlyBand | Still happens | Only the top sector gets a rec (`concentration_recs.py:227-236`), so `sector_trigger_text.card_state` returns "early" for any second sector (`sector_trigger_text.py:56-82`) and `body` says "early heads-up" (`:98-102`). A second sector ≥ `SECTOR_CEILING` (35.0, `constants.py:165`) gets no Act card. | Hidden sell (rare) + wrong band at 25–35% | C5 (option B) |
| 6 | EarnCardDroppedUnderCover | Still happens | Tagged earnings trims / Watches of a settled subject are dropped (`act_trim_fold.py:344-345`) with their Trigger (`daily_briefing.py:4359/4374/4390`) and `revision_flag_line` (`:4401-4411`). | Earnings-gap warning on the kept shares lost | C7 |
| 7 | ActCountTwoCardsOneSale | Still happens (not on 12-06) | Risk-off cards appended after the Review fold (`daily_briefing.py:5348`); `settle_brief` only adds a note (`risk_off_pool.py:96-104`, `act_sell_cover.py:257-262`); the view counts cards (`act_today_view.py:179,203`). | Count / clutter (the card text already prevents the double sale) | C3 |
| 8 | PremortemAttribSilence | Still happens (cites drifted) | `_act_tickers` covers every Act kind incl. `risk` and `premortem_triggered` (`daily_briefing.py:4106`), used at the deterioration-Watch dedup (`:4143`), news `_actioned` (`:4526`), `_actioned_final` (`:4857`). Sibling: critical news dropped beside a premortem card (`:3758`). | A Watch hidden (awareness) | C6 |
| 9 | BetaTrimFurtherFractional | Still happens | ceil share count (`risk_advisor.py:303-304`), dollar within-position check (`:279-282`), text "11 sh … 106%" (`:395-399`). | Wording | C1 |
| 10 | WeakTrimTargetPct | Still happens (math checked) | Floored share count (`trim_sizing.py:78-88`); the card prints the target, not the landing (`app.py:1622-1625`; producer `daily_briefing.py:4494-4501`). 4 sh at 12.4%, sell 1 → ≈9.3%, not 8.0%. Siblings: earnings TRIM_TO_TARGET `daily_briefing.py:4337-4344`, `act_trim_fold.py:170-177, 205-212, 216-226`, Signals `app.py:19339-19342`. | Wording | C8 (R10-eligible) |
| 11 | LargestWeakTwice | Still happens | `daily_briefing.py:4475, 4479, 4493, 4505`; `act_trim_fold.py:200`; pinned in `tests/test_act_trim_fold.py`, `test_brief_trim_merge.py`, `test_daily_briefing.py`, `test_trim_floor_migration.py`. | Wording | C8 |
| 12 | BriefSkipSizeBlindTidy | Partly fixed | (1) inline tuple gone (`daily_briefing.py:4128` uses `full_exit_names`), but three copies of the full-exit set remain (`risk_off_pool.py:48`, `broker_qty_check.py:51`, `act_sell_cover.py:51`); test still wanted. (2) double count `daily_briefing.py:3649-3650` + the fold's "At minimum…". (3) Price 0 gives `trim_dollars` 0.0, not None (`:4593-4600`). (4) `tuneup_cover.py:68-70`. (5) `_BETA_AFTER` wording (`tuneup_cover.py:53-54`). | Tidy | (1)→C6, (2)(3)→C7, (5)→C2, (4) won't-fix (fails toward showing the card) |
| 13 | SectorTrimUnpriced | Partly fixed (cite stale) | The sector rec moved to `concentration_recs.py:160-192, 227-270` (3C C1; `risk_advisor.py:833-837` hands off). Home already discloses via K1 (`sell_check_notice.py:150-156`); the card itself is silent. | Under-sized trim; needs an unpriced holding | Move to R7 |
| 14 | UnpricedBookBeta | Still happens | Book returns from the priced frame only (`risk.py:530`); K1's text omits beta (`sell_check_notice.py:150-156`). | Beta reads measured; rare | K1 clause → R7; G-06 leg → R9 (owner declined QA3) |
| 15 | RiskAttribReduce | Still happens | `risk` in `_REDUCE_ACT_KINDS` (`decision_bucket.py:44-47`), read by `reduce_call_items` (`:237`). Changing it changes `_reduce_calls` (`app.py:3217`) for ≥9 readers, mostly buy gates (`app.py:12539, 16099, 17125, 18091, 20973, 24434, 24758, 29596`). | Fails safe (blocks adds); removing it could open an add into an over-cap sector | Move to R9, list every reader first |

## 2. Root causes

**A. One sale per name.** Already one decision: the cover map `act_sell_cover.sell_cover_summary` / `cover_state` is the single "how much does today's sale commit to" source, read by the Act-to-Review fold (`act_trim_fold`), the U6 merge (`brief_trim_merge`) and the Act-vs-standing settles (`tuneup_cover`, `held_trim_owner`). Three gaps: (a) a covered risk-off trim stays its own card (ActCount); (b) the beta and ceiling Tune-up cards on one name are never compared with each other, and Risk Analysis never compares the beta rec with Act Today (ThreeSellAsks, RiskAnalysisBetaNoActLine); (c) a card dropped under a cover takes its Trigger with it (EarnCard). Fix: close each gap with the same cover functions in a new pure module at the point that surface is settled (Act Today in the view; standing cards after the two existing settles). No cross-surface sell ledger now (that is decision-consistency Phase 2); shape the new modules as per-name records (subject, kind, need, owner) so Phase 2 can absorb them. Nothing in R4 waits for R9.

**B. An attribution counted as a sale.** The `risk` card's ticker (and a premortem card) is "acted on" in `_act_tickers` (`daily_briefing.py:4106`), `reduce_call_items` (`decision_bucket.py:237`) and the `_card_label` "TRIM" suffix (`decision_bucket.py:377-381`). Canonical membership is `act_sell_cover.item_covers` (excludes risk, premortem, news). C6 fixes the Brief-internal sets; `_reduce_calls` is a buy-side permission change → R9.

**C. Unpriced holdings leave the risk measures** (moved to R7; design recorded): one source `buy_check_state.unpriced_holdings`; pass it to `risk_window.book_returns` so risk `coverage` lists unpriced names beside young ones; pass it to `concentration_recs.build` so each sector rec carries `weight_incomplete`; add "and portfolio beta" to the K1 text.

**D. Same-name settles see only Act Today**, never a sibling standing card on the same name: the cause of #2.

## 3. Chunks (one commit + one Opus review each; ≤2 implementers only within a wave, on disjoint files)

| Wave | Chunks | Disjoint because |
|---|---|---|
| W1 | C1 ∥ C2 | `risk_advisor.py` vs new module + `tuneup_cover.py` + `app.py` + hooks |
| W2 | C4 ∥ C5 | `broker_qty_check.py` + `app.py` vs `sector_trigger_text.py` |
| W3 | C3 ∥ C6 | new module + `act_today_view.py` + `app.py` + hooks vs `daily_briefing.py` |
| W4 | C7 | alone (`act_trim_fold.py`, `daily_briefing.py`, `app.py`) |
| W5 | C8 | alone; wording, could go to R10 (Q5) |

### C1 — the beta card sells only a name that lowers beta (#1, #9)
- Files: `stock_analyzer/risk_advisor.py`; tests `tests/test_beta_trim_to_target.py`, `tests/test_risk_advisor.py`. Gate: `risk_advisor.py`.
- Walk the full `contribs` list in b·w order; skip names bought today (as now) and any name with beta ≤ the book beta (strict `>` to pick). `root_tickers` / `top_beta` stay the top 3 (attribution and Grow Today's `_trim_targets`, `daily_briefing.py:515-541`, unchanged).
- No eligible name: `trim_ticker` / `trim_shares` / `beta_levers.trim` None, and a sentence that no holding with a measured beta is above the book's beta, distinct from the all-bought-today sentence (`:487-491`).
- Further line: when `_n_target` > held shares (or `_n_target·px > mv` with unknown shares), quote the whole position.
- Tests (failing first): book 1.38 with the top b·w name at β1.20 and a β2.0 lower → sells the β2.0; b == book skipped, book + 0.01 picked; all ≤ book → no trim + new sentence; eligible outside the top 3, or the top eligible bought today → the walk continues, `excluded_recent` lists it; grid property `_saved_10 ≥ 0` and new beta ≤ book beta, no "$-"; fractional 10.4 sh needing 10.3 never prints "11 sh" or ">100%", exactly 10.0 reads "100%".
- Docs: F-274; architecture risk_advisor section; User Guide Tune-up beta text.

### C2 — one sell ask per name on 🔧 Tune-up and 🔗 Risk Analysis (#2, #3, Tidy 5)
- New pure `stock_analyzer/standing_trim_settle.py`: `settle_same_name(cards) -> {"cards","notes"}`; `rec_subject_need(rec)` (beta → `beta_levers.trim.ticker`; single-name → `root_tickers[0].ticker`; `trim_shares` for both); `risk_analysis_beta_line(subject, sell_cover, need)` via `act_sell_cover.cover_state` / `cover_note(…, "beta trim", tail=_BETA_AFTER)`, same states as `held_trim_owner.risk_analysis_single_name_line`.
- `tuneup_cover.py`: `_BETA_AFTER` → "…shows again only if beta is still high after it". `app.py`: Home after `:10679`, notes beside `_db_tuneup_driver_notes` (`:14970`); Risk Analysis beta branch beside `:20841`. Hooks: add the module to `_GATE_FILES` + `docs/review-policy.md` reason.
- Gate: `tuneup_cover.py`, `pre_tool_checks.py`, new module.
- Rule: beta + single-name cards on one subject left after the Act settles → the larger valid `trim_shares` keeps the card, tie → the ceiling card (Q2); the other drops with a note (no share count, no `$`); need 0 = covered; any unknown size keeps both, each "not a second sale on top of the other". Risk Analysis annotates only, never drops (precedent `app.py:20841-20870`).
- Tests (`tests/test_standing_trim_settle.py`): 5 vs 8, 8 vs 5, tie, None, 0; different subjects untouched; Sharpe / volatility order kept; inputs not mutated; beta line covered / partial / unknown / view None; AST pins (Home calls `settle_same_name` after `reconcile_trim_drivers` and renders its notes; Risk Analysis calls the beta line when `_rtype == "beta"`).
- Docs: F-25a; Risk Action Plan row; brief-consolidation G-id; User Guide; `_GATE_FILES` count in CLAUDE.md.

### C4 — Robinhood line on Review trims in the Act bucket (#4 first part)
- `broker_qty_check.py`: review-item entry (subject = `action.trim_ticker` or `ticker`; sized when `action.trim_shares ≥ 1`; partial wording). `app.py` `_render_review_card` (`:14355`) inside `if in_act`, via `_safe_html`. Gate: `broker_qty_check.py`.
- Tests: TRIM_TO_TARGET / TRIM_AND_TIGHTEN / PROTECTIVE_TRIM (via `trim_ticker`) × rh_less / rh_more / rh_none; WATCH / TIGHTEN_ONLY → None; `ticker_map` None → None; parity with `decision_bucket._ACT_REVIEW_TYPES`; time context (same `snapshot_label` on a Saturday render of a Friday 4:15 PM snapshot and a DST day); AST pin.
- Docs: F-323; new R7 row for the standing-surface siblings and the 📒 prefill.

### C5 — the Signals sector band is honest for a second sector (#5, option B)
- `sector_trigger_text.py` only (gate). When `risk_recs` is not None and a `sector_concentration` rec names a different sector, band from the card's own pct: ≥ `SECTOR_CEILING` → `over_cap_unplanned` ("over the 35% cap; today's Brief sizes a trim only for your largest sector", no size); ≥ `SECTOR_ELEVATED` → `elevated_unplanned`; else `early`. Remove "your largest sector" (`:98`).
- Tests: 24.9 / 25.0 / 34.9 / 35.0 with the top sector HIGH; no sector rec → 22% early; None → unchecked; rec without sector → unchecked; AST `app.py:19503` renders the new bands.
- Docs: F-169b; CLAUDE.md "What's queued" tripwire for option A (Q4).

### C3 — a covered risk-off trim folds into the same-name sale (#7)
- New `stock_analyzer/act_name_collapse.py`; `act_today_view.py` applies it after `_demote` and the BriefBreachRestore re-split (`:179-189`), before `n_active` (`:203`); `app.py` renders the rider in `_render_act_card` and `_render_review_card` via `_safe_html`; hooks + review-policy. Gate: `act_today_view.py`, `pre_tool_checks.py`, new module.
- Rule: recompute at view time from `active` (no stamp, no Brief shape change, `_SYNTH_SCHEMA_VER` 55 → 56 at review, for `news_fold_note`): `cover = sell_cover_summary(active minus risk_off_derisk cards)`; when `cover_state(cover_for(cover,T), card.trim_shares) == covered`, remove the risk-off card and attach a rider to the same-name item with the largest own `item_covers` count (first on a tie). Partial / unknown keep both (owner Q2 2026-11-27: risk-off is never a full cover). Never touch `daily_brief["act_today"]` (feeds the RISK_OFF capture `app.py:9168-9176`, judgment opinions `:9361-9370`, `risk_off_armed` `daily_briefing.py:5439`, email parity).
- Tests: 12-04 replay (SNOW risk-off 1 + weak-large 1, + 2 names) → `n_active` 3, rider on the weak-large card; partial (2 vs 1) and unknown (unsized Sell) keep both; risk-off `trim_shares` 0 collapses; equal deterioration_trim collapses; `view_sell_cover` unchanged; Brief `act_today` still holds the risk-off item; offline `n_active` None; AST pins at both renderers.
- Docs: F-22a; F-25e; F-204; architecture §4.0.3; User Guide Act Today; `_GATE_FILES` count.

### C6 — an attribution or premortem card hides no Watch (#8, Tidy 1)
- `daily_briefing.py` only (gate): one dedup set = Act tickers whose kind is not `risk` / `premortem_triggered`, used at `:4143`, `:4526`, `:4857`; at `:3758` leave premortem tickers out.
- Tests: sector attribution on X keeps X's deterioration Watch; premortem on X keeps its deterioration Watch, news Watch and critical-news card; a real Sell on X still drops X's Watches; canon test: the three full-exit sets are equal and full-exit ∪ `PARTIAL_REDUCE_KINDS` == `EXIT_KINDS` ∪ {deterioration_trim}.
- Docs: F-25 / F-25a.

### C7 — earnings Trigger and flag line ride on the Act card (#6, Tidy 2–3)
- `act_trim_fold.py`: collect `{label, trigger, revision_flag_line}` from each dropped tagged earnings card (trigger variant per `brief_trim_merge`'s `no_reentry` rule, `brief_trim_merge.py:204-205, 231`), as a separate return / function. `daily_briefing.py`: apply at the fold site (~4605); Price 0 → None; drop the "reasonable floor" clause when `min_trim` is set. `app.py` `_render_act_card`: an earnings-rider line (`revision_flag_line` already renders at `:13566`). `_SYNTH_SCHEMA_VER` 56 → 57 (C3 took 55 → 56). Gate: `act_trim_fold.py`, `daily_briefing.py`.
- Tests: unsized Sell + earnings Watch, and a det-trim whose count wins → rider; earnings wins → rider, `_first_sentence` unchanged; missing carrier → no rider (never "None"/"nan"); full exit → no rider; Price 0 → `trim_dollars` None; AST pin; the label equals the dropped card's on a Friday build for a Monday report.
- Docs: F-25; G-33.

### C8 — weak-large wording and landing weight (#10, #11)
- New non-gate `stock_analyzer/trim_landing.py`: `landing_weight(shares, weight, n) = weight·(s−n)/s` on the same pre-trade book as `shares_to_trim`. `daily_briefing.py`: stamp `landing_weight`; headline "large weak holding"; why "a large position with weak conviction". `act_trim_fold.py` `:170-177`, `:200`, `:216-226`. `app.py:1622-1625`: "Trim 12.4% → ≈9.3% (1 share ≈ $X; target 8.0%)"; exact landing omits the target clause; legacy dict keeps the old text. Gate: `daily_briefing.py`, `act_trim_fold.py`.
- Tests: 4 sh at 12.4% → 9.3; exact landing; earnings TRIM_TO_TARGET path; legacy; grep the 4 test files for the old strings.
- Docs: F-25 / F-39c; User Guide.

## 4. Owner questions

- **Q1 (C1) which name the beta card sells:** (a) recommended: the top b·w contributor whose own beta is above the book's; (b) rank by w·(b − book beta), most beta reduction per share (changes the pick more often); (c) keep today's pick, drop the trim when it would raise beta.
- **Q2 (C2) beta + ceiling cards on one name:** recommended: the larger size keeps the card, the other becomes a line; tie → ceiling card. Alternative: always fold the beta card into the ceiling card.
- **Q3 (C3) a covered risk-off trim on Home:** recommended: collapse into the same-name sale as a rider, view level only (Brief, email, history unchanged). Alternatives: count distinct names only; leave as is.
- **Q4 (C5) a second sector over the line:** recommended: B now (Signals bands from its own weight) + a tripwire: the first time a second sector reaches `SECTOR_CEILING`, option A (one rec per sector, which needs a joint cash-basis sizing formula and a planner pass) moves up.
- **Q5 moves:** SectorTrimUnpriced → R7; UnpricedBookBeta → K1 clause R7 / G-06 leg R9; RiskAttribReduce → R9; SellSizeJournalShares standing surfaces → new R7 row; Tidy (4) → won't-fix; C8 last in R4 (or R10).

## 5. Risks and coordination

- C3 must not mutate the Brief (`exit_signals` RISK_OFF rows, `app.py:9168-9176`, are history); pinned by test.
- C2: Home drops, Risk Analysis annotates (existing precedent); note in F-25a.
- The beta card's "saving" frame (`risk_advisor.py:404`) measures the change on what stays invested; the cash-basis figure would be b × D × 10%. After C1 it can't be negative. A frame change is a formula decision: logged for the 2027-02-15 review, not R4.
- No new date logic. C4 reuses `snapshot_label`; C7 moves a label built at Brief time.
- Wording: no "every", no cause the code doesn't check; riders say "sells at least as much" only when `cover_state` is covered.
- Verification gap: today's actual book (beta, any name ≥ 18%, any second sector ≥ 25%) was not checked (no DB, no app session). On 12-06 the Act Today risk-off drivers were DELL β3.36, NVDA β2.77, SPCX β2.18, so C1's wrong-name case was not live that day.

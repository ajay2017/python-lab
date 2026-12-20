# Option B — 🏠 Research a Stock decides; Trade Plan add line decides

**Status:** **DONE 2026-12-20.** C1a `989793de`, C1b `b0a5010e`, C2 `b0425810` (widened with sweep #16 / #26 / #27), C3 docs (F-354; register "Closed 2026-12-20 (Option B)"; follow-ups logged: AnalysisEntryNoRrBar and ResearchRoomUnderOneShare (M · buy, before the trend hold lifts), EntryCheckNoExtension, AddUnverifiedActSell, CompareEntryZoneNonBuy, HeldSellConditionalTrim, ExportBriefHeldAddZone, ScorecardStopNotHeld, ResearchLiteralThresholds, ResearchRetriesFailedTicker, MirrorPublishNoReader (L)). Owner live checks 2026-12-20: C1a, C1b, C2 (held Hold, not-held Sell) passed; held-Sell and Mirror-gone legs open in docs/live-checks.md. Earlier: C1a DONE 2026-12-20 (extract, Analysis unchanged; reviewer claude-opus-5-5 SHIP, 0 blocking). C1b next; carry into it the C1a reviewer's non-blocking N2 (a HELD name's crash banner should say "add", not "entry": `analysis_hold_banner` can read `decision["held"]`) and N3 (log the exception in `buy_decision.decide`'s outer except). C0 design DONE 2026-12-20 (planner claude-opus-5-5: PROCEED with one condition); owner approved Q8-1..8 as recommended 2026-12-20 (Q8-1 with the lead's stronger deadline).

Owner golden rule (CLAUDE.md Operating posture, 2026-12-20): **the app decides, it does not inform.**

## Rows

| Row | Sev · kind | Chunk |
|---|---|---|
| InformOnlyLabels leg (a) | M · buy | C1b |
| ResearchTodayOnWeekend | L · date | C1b |
| AnalysisHoldAddRuleIgnoresGates | M · buy | C2 |
| AnalysisEntryOnSell | M · buy | C2 |
| TradePlanRecheckWeekend | L · date | C2 |

Out of scope: HoldRationaleHedge (scoring.py text; Analysis still shows the rationale), AnalysisOffTickerNotice, Scanner labels / Go badge / `lookup_composite` withheld leg (next batch).

## Design condition (planner)

The decision 📈 Analysis computes is not `entry_eligibility.analysis_entry_decision` alone: app.py 30377-30469 stacks five steps (entry check → holdings unknown / unpriced → held add via `sizing_path.held_add_verdict` + `analysis_offer_held_add` → `journal_read.analysis_sold_today` → `analysis_fit_hold.apply`). Only the full stack is the decision. A second copy on Home would drift, and no test imports app.py. So C1a moves the stack (moved, not changed) into one pure function both pages call.

## Owner decisions 2026-12-20 (all as recommended)

1. **R:R / extension gap.** The Analysis decision has no R:R leg (📋 Watchlist ENTER_NOW has G-13; app.py 31977-31987 "⚖️ Strong stock, weak entry here … your judgment call" is itself a golden-rule violation) and `entry_check` has no extension check (`DEFAULT_CHECKS`, entry_eligibility.py 390). Log, don't build here: **AnalysisEntryNoRrBar** (M · buy, H when tripwire (i) fires; **must be fixed before the S&P 500 trend hold lifts**, same deadline as the other golden-rule rows) and **EntryCheckNoExtension** (L · buy; if built, fresh values set with the owner, not the retired label tiers). Moot today: `check_trend` holds every not-held Buy.
2. RSI and moves become numbers only; retire the 7 `QUICK_RESEARCH_*` constants (constants.py 2273-2279; no value change, they only drove the labels) and their docs/architecture.md row.
3. No size in the box: "Buy today" + "Share count: ▶ Analyze {T}".
4. Same-sector stress line (quick_research.py ~108-125) stays as a fact with no verb ("Same sector: 🏠 Act Today sells A, B today").
5. Entry zone on a not-held Buy the checks hold back: "—" (Scorecard column and Trade Plan metric), matching greyed Grow Today cards.
6. New constant `HOLD_RECHECK_CALENDAR_DAYS = 7` (no value change), then roll forward to the next trading day.
7. Held Hold where Grow Today says "add": relay Grow Today's add box (single add decider).
8. C2 also rewrites the not-held Sell "informational … awareness only" line and the not-held Hold "Wait for clearer trend" caption.

## Shared module: `stock_analyzer/buy_decision.py` (new; joins `_GATE_FILES`, 205 → 206)

Pure, never raises.

- `ticker_inputs(ticker, bundle, port_df) -> {"sctx": dict, "news_items": list|None}` — the try/except blocks moved from app.py 30381-30391 (sctx fallback `{"sector": None, "classified": False, "error": True}`; news fallback None).
- `decide(*, ticker, bundle, sctx, news_items, book, run, today, now_et, epoch) -> dict` — the exact stack of app.py 30380-30469 for one ticker, same order: basis/label (30284-30287) → `analysis_entry_decision` → holdings unknown / unpriced / held add / sold today → `analysis_fit_hold.apply` when holdings known and the name is neither held nor unpriced. Returns the decision dict plus `basis`, `label`, `held`, `unpriced`, `sctx`. Any exception → `{"offer_size": False, "entry_checked": False, "crashed": True, "decide_crashed": True, "holds": [], "unchecked": [], "passed": [], "hold": None, "reason_if_no_size": "entry check couldn't run", "entry_checked": True, ...}`. `entry_checked` is True so Analysis's own crash banner ("Not an entry today — the entry check couldn't run") fires and the gate tiles read "not checked"; with False a not-held Buy would fall through to the Buy button with no share count (reviewer, C1a).
- C1b adds `research_view(decision, *, ticker, act_note, sells_checked, reduce_call, tone_state, home_state, trend_state, built_at) -> {badge, tone, title, body, source, caption}` and `not_a_buy_line(label)`.
- C2 adds `show_entry_zone(basis, label, held, offer_size)` and `hold_add_box(held_add, show_add, *, built_at)`.

Two new module-level app.py helpers, render-only I/O, defined after `_trend_state_now` (~5877) and before Home (~7201):
- `_buy_book_inputs()` → `{pdf, held_set, last_held, holdings_state, unpriced, memo, grow, built_at, beta_fit}` (verbatim lift of 30278-30281, 30404-30418, 30453-30461).
- `_buy_check_run_ctx(need_ctx, pdf)` → `{run_ctx, tone_state, home_state, trend_state, sold}` (verbatim lift of 30291-30376).

Analysis keeps its local names (`_an_held_set = _bk["held_set"]`, …) so later readers are unchanged. `redeploy_buy_check.decide` (app.py 3087-3110) is left alone (decision-consistency Phase 1).

## Research box view (C1b), cases in order

| Case | badge | title / body |
|---|---|---|
| decision not a dict or `decide_crashed` | No decision | "No decision — the buy check couldn't run" / "No buy or add call until it can run; reload the page to retry." |
| held, `act_note["act_sell"]` | Act Today sells | `act_note["line"]` from `act_sell_mention.analysis_plan_note(...)`; no add line |
| withheld basis | No decision (held: No add decision) | "No decision — verdict withheld" / "The composite couldn't be measured, so there is no buy or add call; the Signal line below says why." |
| holdings unknown (not unpriced) | No decision | "No decision — your holdings couldn't be checked this session" / "A name you hold would read as new, so no buy or add call is made." |
| unpriced | No decision | "No decision — " + `holdings_note` |
| held, `show_add` False (reduce call) | No add today | "No add today — {T} has an open Reduce/Exit call." |
| held, otherwise | add → Add today · paused → Add paused · not_called → No add today · unknown → No add decision | `sizing_path.add_call_box(held_add, ps=None, size_text="The size is on its 🏠 Grow Today card below.", built_at=built_at)`; caption "⚪ Today's Act Today call couldn't be checked for {T}." when sells unverified |
| not held, label not Buy / Strong Buy (ETF: etf_rec label) | Not a buy | `not_a_buy_line(label)` = "Not a buy — the verdict is {label}; the app enters only on a Buy or Strong Buy." |
| not held, `offer_size` | Buy today | "✅ Buy today — the entry checks pass" / "Share count: ▶ Analyze {T} (it sizes against today's new-position budget)." + " Not checked: {why; …}." when `unchecked` |
| not held, held back | Not an entry today | `entry_eligibility.analysis_hold_banner(...)` verbatim; None → grey "No decision — " + `reason_if_no_size` |

Facts under the banner (quick_research.py): Signal = label + score only (no rationale); one Price line `RSI 72 · +5.2% {today|on Fri} · +14.1% over 5 sessions · 1-month +9.8% · Uptrend`; Key Context facts without advice verbs; `_portfolio_bullet` → `_position_facts` (held: shares @ avg, P&L; not held: sector weight · beta); `_entry_timing` and the `entry` key removed; raw Act Today line removed (the banner carries the verified call); `sector_unpriced_note` caption kept. Box inputs: verified sells via `_verified_act_today_sells()`, reduce call via `util.get_or_offline` (never `or {}`). `_qr_result` → `_qr_ticker` + `_qr_resolved`; the box recomputes on each Home render through cached `load_all`. No new coordination cache.

## C2 widened (owner 2026-12-20, from the AwarenessOnlyText sweep, docs/reviews/2026-12-20-awareness-only-sweep.md)

- **#16 AnalysisHeldSellNotRelayed (H · money):** app.py ~31669-31673, HELD Sell / Strong Sell `_exit_action` ("Consider reducing or exiting. At minimum, raise your stop loss…" / "Exit full position…") → relay the published Act Today decision via `act_sell_mention` (three states, pure function, read with `util.get_or_offline`): sold → its line; checked, not sold → "No sell today — the held stop $X is the exit" (wording at build); None → "No sell decision — the sell check couldn't run". Held stock and held ETF; withheld branch unchanged. No new decider.
- **#26:** app.py ~31566-31569 held add, earnings ≤ 21 days, "consider reduced add-on size or wait until after the report." → gone; `hold_add_box` decides, the earnings date stays as a fact.
- **#27 (Q12):** app.py ~32022-32040 Investor Mirror lines on 📈 Analysis ("sizing opportunity — add shares…", "Consider trimming…", "Verify whether the original thesis still holds…") removed from Analysis; the 🎯 My Edge tab keeps the Mirror. Note HEAD reads `st.session_state.get("_mirror_orphans") or []` ~32003: if that read goes with the block, fine; if it stays, migrate to `get_or_offline`.

## C2 app.py edits

| app.py | Change |
|---|---|
| 31799 | `session_dates.recheck_date(_today_et())` |
| 31840-31844, 31857-31860 | delete `_hold_add_txt`; render `hold_add_box(...)` with the Buy branch's box markup (factor 32176-32193 into a local helper) |
| 31881-31883, 31886-31889 | not-held Hold zone "—" via `show_entry_zone`; caption `not_a_buy_line("Hold")` |
| 31664-31667 | not-held Sell: "**{T}** is not in your portfolio." |
| 31686-31691 | not-held `_exit_action` → `not_a_buy_line(rec["label"])` |
| 30686-30689 | Scorecard range gated on `show_entry_zone(...)` (ETF branch via etf_rec) |
| 31953-31956 | Buy-branch metric "—" when held back (Q8-5) |

New `stock_analyzer/session_dates.py`: `recheck_date(today)` (today + `HOLD_RECHECK_CALENDAR_DAYS`, forward to `data.is_trading_day`) and `session_word(last_bar, today)` ("today" / "on Fri" / "on Dec 11" beyond 6 days / "in the last session" on None, unparsable or future).

## Tests (must include)

- `tests/test_buy_decision.py`: parity matrix (decide == hand-composed five steps for every hold kind, held add states, sold today, fit holds, unpriced, holdings unknown, withheld, ETF pass / ETF beta hold, check crash, decide raising); fail-closed per missing input; one `research_view` test per case row + absence of "Normal Entry Conditions", "Avoid Chasing", "Wait for Pullback", "Potential Entry", "may wait", bare "score ≥"; AST wiring both ends (app.py calls `buy_decision.decide(` exactly twice; zero direct calls to `analysis_entry_decision(`, `analysis_offer_held_add(`, `analysis_fit_hold.apply(`, `analysis_sold_today(`; one direct `held_add_verdict(` call (⚖️ Rebalancer), none from Analysis; Research block has no `_daily_brief.get("act_today"` read); `show_entry_zone`; `hold_add_box` never contains "Add to position if score".
- `tests/test_session_dates.py`: `recheck_date` Fri 12-18 → Mon 12-28; Sat 12-19 → Mon 12-28; Sun 12-20 → Mon 12-28; Mon 12-21 → Mon 12-28; Thu 12-24 → Thu 12-31; Fri 12-25 → Mon 2027-01-04; Thu 2026-11-19 → Fri 11-27; Sat 2026-10-31 → Mon 11-09; Sun 2027-03-14 → Mon 03-22. `session_word`: last bar Fri 12-18 on Sun 12-20 → "on Fri"; same day → "today"; Mon 12-21 pre-market → "on Fri"; Thu 12-24 on Fri 12-25 → "on Thu"; > 6 days → "on Dec 11"; aware UTC across DST; naive = ET date; None / unparsable / future → "in the last session".
- Pins that break (re-point, don't weaken): tests/test_quick_research.py 16-118, 123-303, ~606; tests/test_pillar_availability.py 277-305, 458-482, 525-545 (absence test becomes source + output across quick_research.py and buy_decision.py); tests/test_analysis_act_sell.py 192-200 (`session_dates.recheck_date(`); tests/test_analysis_fit_hold.py 400-450; tests/test_news_check_disclosure.py 217; tests/test_r7_c11_wiring.py 155-156; tests/test_entry_holds_a1_wiring.py 485; tests/test_analysis_entry_hold.py 427. Grep `tests/` for `_an_run_ctx`, `_an_sold`, `_an_sctx`, `_an_add_v`, `_an_risk_cache`, `_qr_`, `_hold_add_txt`, `Add to position` before and after.

## Chunks

1. **C1a** extract, Analysis unchanged — implementer, Opus reviewer ("moved, not changed"). Files: `buy_decision.py` (`ticker_inputs`, `decide`), app.py helpers + Analysis rewire, `.claude/hooks/pre_tool_checks.py` (+ buy_decision.py), `docs/review-policy.md` reason line, `tests/test_buy_decision.py`, re-pointed pins.
2. **C1b** Research box decision + weekend wording — implementer, reviewer. Files: `buy_decision.py`, `session_dates.py` (`session_word`), `quick_research.py`, app.py 12087-12294, constants.py (retire 7), docs/architecture.md constants row, tests.
3. **C2** Trade Plan + entry zone + re-check — implementer, reviewer. Files: `buy_decision.py`, `session_dates.py` (`recheck_date`), constants.py (`HOLD_RECHECK_CALENDAR_DAYS`) + architecture row, app.py edits above, tests.
4. **C3** docs (lead for policy text): F-354 in docs/requirements.md (supersedes F-29 ~592; touch F-40a ~629), User Guide (app.py ~50991, ~51205, Research a Stock text), docs/user-manual.md ~103, docs/architecture.md §4.0.2 + `_qr_result` row, bug register (close five rows; log AnalysisEntryNoRrBar, EntryCheckNoExtension, CompareEntryZoneNonBuy (comparison.py 330-334), ResearchLiteralThresholds (quick_research.py 331/336/345), AddUnverifiedActSell; note the Watchlist zone column app.py ~34878 is not a violation), shipped-log, CLAUDE.md queue, live-checks legs.

Push windows (Sun 12-20): avoid 11:10-11:30 ET (cron-broker) and 17:55-20:00 ET (cron-thesis); weekdays avoid 07:55-08:15, 09:40-09:55, 11:10-11:30.

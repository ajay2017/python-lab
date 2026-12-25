# PerfDiagSellZoneEitherOr — 📊 Performance Diagnostics relays 🏠 Act Today's sell call

**Status:** 2026-12-25: **C1 BUILT** (F-382; lane B; Opus FIX-FIRST round 1: the breach override labelled a watch-the-close stop "Sell today" over a conditional line, fixed by taking the state from `stop_breach_timing` and day-free labels "Sell" / "Conditional sale"; confirming round SHIP 0 blocking). Docs landed with C1 (register closed; seven sibling rows logged). Earlier: 2026-12-24 planner pass DONE (Opus, PROCEED WITH CHANGES); adversarial Opus pass DONE (3 blocking, all folded into the design below as changes A1-A3; OQ1 stands; new NQ1, NQ2). **Owner 2026-12-24: OQ1 = relay only (no lag sell rule), NQ1 = state the exit (match the drill-down), NQ2 = decision first, all as recommended.** Nothing built. Build after C5b and lane A's A6 C10 commit. Lane B. Register row: PerfDiagSellZoneEitherOr (H · money).

---

## Planner design (claude-opus-5-5), verbatim

DESIGN VERDICT: **PROCEED WITH CHANGES.** The register row's fix ("relay through `sell_signal_trim.playbook_relay`") is too narrow. Five things it misses:
1. The row's own example ("Trim 40–50% … immediately") fires on Hold-zone names (`COMPOSITE_HOLD` 44 ≤ score < 60), where 🏠 Act Today usually sells nothing. It is the worst voice on the page, and its card is expanded by default.
2. "Exit or reduce" also fires on every withheld name: a withheld score (None) is read as 0.0, so a failed read shows as a broken-thesis sell.
3. The lines key on category plus a score band, not on which rule owns the sale. They contradict stop, deterioration, profit-lock, risk-off, earnings, macro and concentration sales as much as Sell-signal sales, so the relay must cover every owner.
4. The other three card types break the golden rule too: a conditional add, a "consider the ETF" swap, "no action from this card", and the explainer blocks.
5. `playbook_relay`'s "No decision" lines say "before its report", which is wrong on a page that has nothing to do with earnings.

### Q1. Every hedge, either-or or sale size in `perf_advisor.py` (HEAD; the file is unmodified)
The only caller is app.py (import :81; build ~27913, 🥧 Portfolio Overview → 📈 Performance → 📊 Diagnostics). No cron or email caller. `compute_attribution` iterates `port_df` only, so every card is a held name.

**Alpha Destroyer (402-475):**
- `:403 HIGH if alpha_spy <= -15`: a bare literal decides the 🔴 badge and the expansion.
- `:409-418`, score ≥ 60 (literal): "Hold position but set a 30-day review trigger. If composite score drops below 55 OR the alpha gap widens further, reduce immediately." A conditional, unsized reduce on a bare 55; nothing runs a 30-day review. Act Today: no sale unless another rule owns the name.
- `:419-429`, 44 ≤ score < 60: "Trim 40–50% of the position immediately. Redeploy into {etf} … or the highest-scoring name … Keep a residual position only if …" A range size, a buy idea beside Grow Today, and a hedge. Act Today: normally no sale.
- `:430-440`, score < 44 and every withheld name (`_f` None→0 at :135 / :286): "Exit or reduce to a minimum position. Rotating into {etf} … more than 15% AND … below 44." An either-or, a rotation buy, and bare 15 / 44 in prose. Act Today: the F-370 decision (25% / 50% / sell all / covered / under one share / No decision) or another rule's card. For a withheld name, no Sell-signal call at all.
- Thesis Status text (`:409-434`): "fundamentals still solid", "conviction is fading", "a broken thesis". Thesis verdicts the app doesn't make.
- Expected Outcome (`:461-465`): "Stopping the alpha bleed now …", which implies selling now.
- Why this matters (`:466-474`): "not to trigger automatic selling, but to force a conscious decision …", which hands the decision back to the owner.

**Alpha Generator (311-326):** "If composite score remains above 60 [literal], this is a candidate to add on any meaningful pullback … ratchet stop is updated." A conditional add beside Grow Today, plus stale advice about the old ratchet stop. Also "letting it run — not taking profits too early", hold advice that contradicts a profit-lock trim.

**Sector Rider (351-371):** "No immediate action … But be aware … Consider whether {etf} directly would give cleaner sector exposure" (a hedge plus an unsized swap); "Monitor {etf} momentum …" (inform-only).

**Sector Not Compared (:393-396):** "No action from this card …" says nothing about the name's call.

**Literals:** `alpha_sec >= 3` at :184 is a category boundary, display-only after the fix. The `$` amounts in the Destroyer `problem` text are not masked by 🙈 Hide values: that is the queued (paused) Hide values phase B, out of scope.

**Other owners:** the lines ignore `sell_card_owner.owner_kind`. Today the page contradicts:
- a definite stop breach or deterioration exit (Act Today: sell all);
- a deterioration, profit-lock, risk-off, macro or concentration trim (Act Today: a different size);
- watch-the-close and report-day MAYBE (Act Today: conditional; this page: unconditional);
- already-covered trims (this page proposes them again).

### Q2. Replacement: new pure module `stock_analyzer/held_sell_relay.py`
`decide(read, ticker, signal) -> {"state", "text", "refresh"}`, where state is `sells` | `conditional` | `no_decision` | `no_sell`. It never raises.

**Base:** `signals_card_decision.decide_read({"type": "review", "ticker": T}, read)`. It already handles:
- CURRENT / CHANGED / UNREAD / OFFLINE books (A6);
- an exit, a risk-off trim or another sale on Act Today;
- watch-the-close;
- "doesn't sell";
- an unread or offline read.

On a CHANGED book it never returns "none" (OQ4); its rider (`hold_line`) is appended.

**Overlays** (only on the CURRENT-book "none" state unless noted; lead-decided strings; no `$`, no `**`, no share count):
- **Report-day conditional** (any book; base conditional, reason `conditional`): "If {T} hasn't reported yet, make the sale on its 🏠 Act Today card before the report; once it has reported, that sale no longer applies." This replaces the base "No sell yet: … trim …", which is wrong for a Strong Sell conditional sell-all.
- **Withheld score** (`portfolio.WITHHELD_SIGNAL`): "No decision on {T}: its composite score is withheld, so 🏠 Act Today makes no Sell-signal call on it." Another rule's sale still wins, because the base catches it first.
- **Sell-signal name** (`sell_card_owner.is_sell_signal`), reading the Brief's `sell_signal_outcomes` via `util.get_or_offline(read["brief"], …)`:
  - None → "No decision on {T}'s Sell signal: 🏠 Act Today's Sell-signal call couldn't be read."
  - no entry → "No decision on {T}'s Sell signal: it couldn't be decided today."
  - `done` / `done_unknown` → `_outcome_relay` text word for word (a test pins it equal to `playbook_relay(T, "Sell", {}, None, {T: o})["text"]`, so `sell_signal_trim.py` needs no edit).
  - `subshare` → "No Sell-signal trim on {T}: its trim is under one whole share, so it holds." (count-free on purpose).
  - `unread_count` → `o["line"]` as it stands.
  - a sale with no card → `sell_signal_trim.nocard_line(T)`.
  - else → the fallback line.
- **Everything else:** base "No sell today — Act Today doesn't sell {T}."

No "Hold the rest." anywhere (F-370 rule). No 📒 button: the drill-down on the same page already has one.

### Q3. Non-held / non-sell zones
- None: the page iterates holdings only. All four card types are folded in.
- **Sibling sites (named, not built; the lead verifies, then logs):**
  - **New row, M · wording:** `signals_card_decision._review` gives the same "No sell yet: 🏠 Act Today's trim of T applies only if …" for a Strong Sell conditional sell-all. Fix: the sentence above.
  - **New row, L · wording:** app.py ~27118-27127, the Rebalancer banner "today's Brief is telling you to reduce or exit", with `Score {a.get('score',0)}`.
  - **Triage, a withheld score read as 0:** `_f(row.get("Score"))` at concentration_recs.py:168, daily_briefing.py:4839, earnings_advisor.py:590, rebalancer.py:72 / :158 / :321, risk_advisor.py:213; `get('score', 0)` at app.py 13688 / 13715 / 13740 / 13802 / 13842 / 13981 / 27114 / 27139. Not checked for which of these decide anything.
- **SellRelaySiblingsConditional: left out** (📈 Analysis and 📡 Signals sites in app.py). Re-spec its fix as "use `held_sell_relay.decide`". Its Signals half may be stale (`_review` already reads `conditional_trim_tickers`, which includes `report_conditional` Sell cards); re-verify.
- **Left out:** CondClauseNotRebased, WithheldCompositeSellUnchecked, EmailNoSellTrim.

### Q4. Data flow
- The page calls `_verified_act_today_read()` (app.py ~6815); the same page's drill-down already calls it at ~26313.
- The Brief keys come only from `read["brief"]`, which is set only for a verified view. No new cache, so no `coord_freshness` or `_SYNTH_SCHEMA_VER` change.
- `port_df` always exists (`_render_portfolio_not_loaded` guard). Brief-side states:
  - none or offline → "No sell decision — the sell check couldn't run.";
  - Home hasn't checked today's holdings → "No decision … 🔄 Refresh from Home";
  - after a trade (CHANGED) → only standing calls, else "No decision" with a refresh.
- `_render_stale_refresh("pa_perfdiag")` when any card has `refresh` set (it draws once per run).

### Q5. Build
- **perf_advisor:**
  - `compute_attribution` and `build_perf_recommendations` read Score with `_opt` (None stays None). The root cause reads "Composite score {text}/100 · Signal: …", or "withheld".
  - New kwarg `decisions={TICKER: relay}`; a missing map or entry fails closed to "couldn't run".
  - `recommendation` = the relay text on every card.
  - `priority` from the decision state (SELL / CONDITIONAL / NO_DECISION / NO_SELL), sorted by it, then Destroyer > Rider > Not Compared > Generator.
  - A new `expanded` flag (sells, conditional or refresh).
  - Delete the score-band branches and the 60 / 55 / -15 literals, the thesis verdicts, the add / swap / rotate / redeploy text, and `expected_outcome` / `institutional_lens` on all four types (A4 C2 precedent). Keep the measurement facts and metrics.
- **constants.py:**
  - Rewrite the `PERF_ALPHA_BAND_PCT` comment (it still says it "picks … Trim / Exit wording").
  - Move the :184 literal to a new `PERF_SECTOR_ALPHA_PCT = 3.0`, value unchanged (not a policy change), with its architecture.md row.
- **`_GATE_FILES`:** + `held_sell_relay.py`, + `perf_advisor.py` (now a decision surface): 237 → 239. Update `tests/test_pillar_ceiling.py` and add two review-policy.md reasons.
- **Docs:** new F-row; F-10 cross-reference; docs/architecture.md module list; docs/user-manual.md:161; User Guide Portfolio Overview line (app.py ~51808). Opus review required.

### Q6. Lane split and commits
1. **C1 `fix(perf): relay act today's sell call on diagnostics cards`** (decision-bearing, Opus). Lane B with the implementer: the engine, plus the app.py hunks after lane A clears them:
   - the import (~81);
   - the 📊 Diagnostics block `_pf_t2` ~27864-28112: the read, the decisions map, `decisions=`, the labels "Today's decision" / "Composite score", the header "🎯 Position Diagnostics", icon/label from `priority`, expansion from `expanded`, the refresh;
   - the User Guide (~51808).

   No overlap with lane A's claims (~7156, ~19500-20130, ~22392, ~22626). Build after lane A's A6 C10 commit (it touches `signals_card_decision.py`, `stale_withhold.py`, `single_name_decision.py`) and after C5b. Fallback: lane B commits the engine as C1a, lane A wires C1b, pushed together (C1a alone makes every card fail closed to "couldn't run").
2. **C2 docs** (mechanical; doc-writer, lead verifies): close the register row, shipped-log, queue, live-checks, and the three new sibling rows.

### Owner questions
- **OQ1 (policy):** should lagging SPY or the sector become a sell rule of its own on 🏠 Act Today? **Recommended: no, relay only.** The old sizes (40–50%, exit-or-reduce, the 55 / 60 bands, the -15 HIGH) were never app policy and never measured. Deterioration and the composite Sell already own weakness-driven exits. Any such rule goes to the ~2027-02-15 strategic review with evidence.
- **Lead-decided (owner may veto):** every card type carries the relay; Expected Outcome / Why this matters deleted; ETF swap and rotation lines deleted; no button; count-free texts; the 3.0 literal moves to a constant unchanged.

### Tests the build must include
**`held_sell_relay`** (state plus key phrases, never lane A's exact C10 texts):
1. read None → `no_decision`.
2. CURRENT book with no view (built date not today) → `no_decision`, never "No sell today".
3. Each sale kind (exit, sized, risk-off) → `sells`.
4. A report-day conditional-only Sell card, exit leg and trim leg → the conditional sentence.
5. Watch-the-close → conditional.
6. A name Act Today doesn't sell, signal Hold → `no_sell`.
7. A Sell name with outcomes None or no entry → `no_decision`. Invariant: a Sell name never reads "No sell today" without an outcome.
8. Each outcome mode, done / done_unknown pinned equal to `playbook_relay`.
9. Withheld score, with and without another rule's sale.
10. Home hasn't checked today's holdings → refresh.
11. CHANGED book: a touched name → "No decision"; an untouched kept partial → "At least this sale".
12. A lowercase ticker → upper-cased.
13. Garbage input → never raises.
14. A sweep: no "Trim 4", "reduce", "Exit or", "Redeploy", "Rotat", "Consider", "Hold the rest", "$", "**" or share digits.

**`perf_advisor`:**
- The register regression: score 50, alpha -20, no sale → the relay text, no "Trim".
- Scores 30 / 43.9 / 44 / 54.9 / 55 / 59.9 / 60 / None give the same structure.
- alpha -16 vs -14 → same priority.
- decisions None or missing → fails closed.
- Score None stays None; "withheld", not "0/100".
- Explainers empty; sort order and `expanded`.
- Update test_perf_advisor.py ~358-404.

**Wiring:** an AST test pinning both ends (app.py builds the map from `_verified_act_today_read()` with `held_sell_relay.decide` and passes `decisions=`); `check_constants_documented.py` passes.

---

## Adversarial pass (claude-opus-5-5), 2026-12-24: changes to the design

The lead checked B1 in code: `signals_card_decision._review` returns `_NO_SELL_TODAY` when `cover_for` is None; app.py:26316 tests `buy_decision.stop_breached` outside the cover.

- **A1 (B1, blocking): a live stop breach missing from Act Today's cover read "No sell today".** `view_sell_cover` reads only `view["active"]`, and `act_today_view` never adds a breach that appeared after Home's build. Change:
  - `held_sell_relay.decide` takes `breached` and `breach_caption`.
  - On any non-sale result (no_sell, the Sell-signal overlays, withheld) with `breached is True` → the breach line, state `sells`, expanded. The caption is used only if it starts with "⛔", else `analysis_verdict_line.BREACHED_DEFAULT` (the `held_hold_box` rule).
  - app.py passes the drill-down's inputs (app.py:26316-26340).
  - Test: CURRENT book, name not in the cover, breached → never "No sell today".
  - Log `_review` (📡 Signals) as a sibling with the same gap.
- **A2 (B2): test 2 can't happen.** Split it: (a) UNREAD from a memo dated another day → `no_decision` with refresh; (b) CURRENT with view None (session Brief offline) → "couldn't run", never "No sell today".
- **A3 (B3): hard sequencing.** C1 must not commit before A6 C10. The "Home hasn't checked today's holdings" wording and `stale_withhold.text("unread", …)` exist only after C10a, which also deletes `risk_card_decision.unread_text`. Test 10 asserts the "hasn't checked" phrase. Add these to the test-update list: test_perf_advisor.py:296-310, :320-341, :397-406, and :416-419 (only if the tile is renamed).
- **Non-blocking, folded into the build:**
  - The Refresh button draws once per run across tabs (app.py:6798-6812); a Diagnostics card can name it while it sits in another tab. Existing pattern; named, not fixed.
  - `build_perf_recommendations` returns [] with no line when the portfolio value is missing (perf_advisor.py:265-271; app.py:28026 draws no banner). Draw "No decision on the position cards: …" (or drop the `pv` gate).
  - NQ2 leftovers: the "THE PROBLEM" banner, the "Opportunity Cost" phrasing, the page caption "destroying alpha", and the bare "Signal: ⬇ Sell".
  - A recovered-breach Sell name has no `sell_signal_outcomes` entry → "couldn't be decided today" (fails closed; document it).
  - Put the report-day sentence in one function that `_review` adopts when its M row is built.
  - Withheld-as-0 triage: add daily_briefing.py:834 and :2803.
  - `_GATE_FILES` "count + 2 at commit time"; take the next free F-ID at commit (F-381 free today).
  - The legend may quote `PERF_SECTOR_ALPHA_PCT`.
  - C1a / C1b fallback safe; the AST both-ends wiring test lands in C1b.
- **OQ1 stands, with a stronger reason:** the Diagnostics categories depend on the page's period radio (1W/1M/3M/6M, app.py:27740). A sell rule on them would change its decision when a view toggle flips. Optional: pre-register a 02-15 readout of held 3M/6M laggards that no rule touched.
- **NQ1:** a breached held stop with no sale in the verified view → match the drill-down (recommended).
- **NQ2:** decision first, at the top of the card and in its expander title; measurement labels replace "The Problem" / "Opportunity Cost" (recommended).

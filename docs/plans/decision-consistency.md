# Decision consistency — one call per name, stated the same everywhere

**Status (2026-12-31, Phase 1 built):** Phase 1 D0-D5 BUILT (lane C; Opus review SHIP, 0 blocking after a FIX-FIRST round and a landing confirm): the registry `stock_analyzer/decision_surfaces.py` + `decision_surface_anchors.py`, the ratchet `tests/test_decision_surfaces.py` + `tests/_decision_surface_ast.py`, the baseline `scripts/decision_surface_baseline.tsv`, and the scan / rows scripts (gate slots 280-283). Known second voices are baselined against their register rows, two new L rows BehavioralInsightsAdvice and LlmNarrativeNoGuard. Next: Phase 2 (fix the baselined rows by the surface rule, shrinking the baseline).

**Status (2026-12-30, Q8 shipped):** Phase 1 owner Q1-Q9 answered 2026-12-30 as recommended (c:/tmp/lane_c/dc_phase1/decisions.md). Q8 SHIPPED 2026-12-30 (lane A fix(macro), F-397): 📅 Pre-Event Playbook relays 🏠 Act Today per name via `macro_protect_relay`, sizes no sale. Next: Phase 1 D0-D5 build (lane C, gate slot 280); Phase 2 steps after it.

**Status (2026-12-09 tidy):** OPEN, QUEUED in R9 (buy side, dormant; CLAUDE.md "What's queued", docs/queue.md); planner pass first; nothing built.

**Status:** PROPOSED 2026-11-30 (lead, Opus 5.5; owner asked to log it as a plan). Not designed. Next: Opus `planner` pass on Phase 1 + 2 (after the 2026-11-30 fix specs and alongside / after batch A1); owner questions; then build. Covers the RUNNING app, not only new code (Phase 1 inventories every existing surface and baselines the ones that don't comply).

## 1. Why

On 2026-11-30 the owner's live checks found six bugs in one morning. None was a broken formula; each was the same decision stated differently, or not at all, on a surface an earlier fix didn't reach:

| Row (docs/bug-register.md) | What went wrong |
|---|---|
| ReallocateUnsized | The Act Today weak-large card's "Reallocate to:" pointer (`app.py:12901-12926`) names a Grow Today pick the budget left unsized. Batch 4 (`redeploy_buy_check.py`, "one buy check on every buy surface") didn't know this surface. |
| AnalysisHoldVsActTrim | 📈 Analysis's Hold box (`app.py:29264-29311`) says "Hold your 5 shares … add if ≥ 65" while Act Today trims. U6b (`act_sell_mention`) covered Signals, Catalyst Watch, Risk Analysis, Rebalancer, not this box. |
| ThesisReviewNoToday | "Every screen shows the resolved earnings date" (C3c) didn't reach the AI prompts; the thesis draft (`app.py:34447`) still passes Yahoo's raw date. |
| FmpXcheckRailway | Shipped tested against a fake provider and probed on the laptop; first Railway run failed with the cause swallowed. |
| EmailBodyBgStripped | Known since 2026-08-16, fixed in one email, the rest judged "tolerable", never registered. |
| BuyWindowSplit | User Guide: "Grow Today is the only place the app issues a buy"; code: two buy windows (Grow Today, 📋 Watchlist ENTER NOW + its 09:45 email) sharing only a first-come budget. |

**Root cause:** one decision ("sell CRWD today", "buy CSGP, N shares", "adds held") is computed or worded independently on roughly ten surfaces (🏠 Home Act Today / Grow Today / Tune-up, 📡 Signals, 📈 Analysis, 📋 Watchlist, 🔔 Catalyst Watch, 🔗 Risk Analysis, ⚖️ Rebalancer, the 08:00 / 09:45 / 11:30 emails, the AI thesis prompts). Each rule is wired surface by surface; each fix adds a gate module and wires the surfaces known that day; a reviewer sees the diff, not the surfaces that should have changed; `app.py` has no tests, so the only cross-surface check is the owner comparing screenshots. Pace adds to it (11-29: six commits, each right for its own scope).

## 2. Phases

### Phase 1 — Surface registry + ratchet test (cheap; catches the commonest class at commit)
- **Inventory the running app** (read-only, planner or Explore): every place that STATES a buy, sell / trim, hold, add, size, or an entry / exit hold to the owner: Streamlit pages, the cron emails (`stock_analyzer/notify.py` renderers), LLM prompts that carry a call (`thesis_advisor`, `daily_briefing` AI text, `debrief_advisor`), and the Watchlist / Grow Today / redeploy paths. One row each: surface, file + function, which decision it states, which shared source it reads today (`entry_eligibility.DEFAULT_CHECKS` / `entry_check`, `act_sell_mention.verified_sells`, `act_sell_cover`, `budget_view.postpass`, `redeploy_buy_check`, `earnings_date.resolve` / `display`, `held_trim_owner`, …) or "own logic".
- **Registry module** `stock_analyzer/decision_surfaces.py`: the inventory as data (surface id → file, function / anchor, decision kinds, required shared source).
- **Ratchet test** (pattern: `scripts/check_antipatterns.py` + `antipattern_baseline.json`): an AST / source test that every registered surface calls its required shared source, and that a new call site of a "decision-stating" pattern (e.g. "Reallocate", "Hold your", "Suggested size", "Act Today", "Enter now") outside the registry fails. Existing non-compliant surfaces go into a baseline that may only shrink; each baseline entry becomes a bug-register row with the fix shape.
- **Process hooks:** the reviewer brief gains "list every registered surface for this decision kind; is each covered?"; a new gate module must register the surfaces it feeds in the same commit (like `_GATE_FILES` + review-policy).

### Phase 2 — One decision per name per day (the structural fix)
- A pure producer in `stock_analyzer/` builds, once per build (Home and each cron lane), a per-ticker "today's call": action (sell / trim / hold / add / buy / none), size (or the no-size reason), the holds that apply, earnings state, and the reason texts. Every registered surface renders from it; surfaces stop re-deciding.
- Publish / consume per the coordination pattern (`None` = couldn't check; register in `coord_freshness.py`).
- **BuyWindowSplit is its first slice** (one ranked, budgeted buy list); the planner's `docs/plans/one-buy-window.md` should be shaped toward this object, not a one-off merge.
- Migration surface by surface, burning the Phase 1 baseline down; each step reviewed (decision path).

### Phase 3 — Cross-screen consistency tests
- Run `app.py` headless with Streamlit's `streamlit.testing.v1.AppTest` against fixture books (incl. the 2026-11-30 case: a weak-large Act trim + an unsized Grow Today pick + a held Hold-rated name) and assert the same ticker gets the same call on every page and in the email renderers. Moves the owner's screenshot comparison into the suite. Builds on the leftover untracked `docs/plans/claude-readonly-db-and-visual-smoke.md` (read it first; it was never committed).

### Phase 4 — First-live-run rule (environment)
- A commit that adds an external call or a secret names, in its body, every Railway service that needs the variable; the feature gets a health line (🩺 System Trust / cron log) that stays amber until it has succeeded once in production. Optional: each cron lane logs, at start, which expected secrets are present (names only, never values).

### Standing rules (no build; adopt now)
- **Register on sight:** anything judged "tolerable" or "known" gets a bug-register row the same day.
- **Outside facts are verified twice** before they become a premise for a fix (2026-11-30: the CRWD "real date 12-01" premise was stale; CrowdStrike had moved the report to 11-23).

## 3. Open questions for the owner (planner to add defaults)
1. Phase 1 scope: Streamlit pages + emails + AI prompts (lead: all three), or pages first?
2. Pace: pause new feature batches while Phase 1 lands (lead: yes for Phase 1 only, it is small), or interleave?
3. Phase 2 order: buy side first (BuyWindowSplit) then sell / hold, or Act Today first?

## 4. Sequencing
1. Tonight: the 2026-11-30 fix specs (`docs/plans/2026-11-30-fix-specs.md`).
2. Batch A1 as planned (its new trend hold is wired on both buy windows; register those surfaces in Phase 1).
3. Phase 1 (planner → implementer → reviewer).
4. BuyWindowSplit shaped as Phase 2's first slice; Phase 3 alongside Phase 2.

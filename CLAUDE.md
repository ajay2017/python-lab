# Claude Project Guidance — DRISHTA · Beyond Noise

A directive distillation for any Claude session working in this repo. Read first; obey throughout. Detail lives in [DEVELOPMENT.md](DEVELOPMENT.md) and [docs/](docs/). **This file is loaded into every request and every subagent, so keep it to rules and current state.** History and per-item detail go in [docs/queue.md](docs/queue.md), [docs/review-policy.md](docs/review-policy.md), [docs/coordination-caches.md](docs/coordination-caches.md), [docs/shipped-log.md](docs/shipped-log.md) and the plan docs.

---

## Project orientation

Personal portfolio intelligence app for a single user.
- **Primary deploy: Railway Hobby at `drishta.up.railway.app`**, auto-deploying from `main` (cut over 2026-08-15; [docs/plans/railway-migration.md](docs/plans/railway-migration.md); secrets architecture in [DEVELOPMENT.md](DEVELOPMENT.md)).
- **Streamlit Community Cloud is a dormant cold fallback.** It still auto-deploys from `main` against the same Supabase DB. It is not the surface you verify against, and its free-tier throttling notices are expected noise. Use it only if Railway is down.
- **The same Railway project runs all 7 scheduled cron lanes** as native Cron Job services: premarket, scan, intraday, eod, weekly thesis, weekly maintenance, daily broker sync. `system_health._LANES` is authoritative. `.github/workflows/alerts.yml` is manual-dispatch only (memory `project_cron_railway_migration`).

## Operating posture

**The app decides, it does not inform.** This is the top-priority rule (owner 2026-12-20), with no deviation anywhere in the app: every screen the owner reads states the app's decision (or "no decision" when a check can't run), never a bare score rule, a disclaimer, or a second voice beside the decision. Oppose any change that would leave a violation, including one the owner asks for: name the violation and offer the deciding alternative first. Recommendations are issued as actionable calls; gates are hard suppressions with visible banners, not soft warnings. When in doubt, recommend nothing rather than recommend wrongly. See [docs/requirements.md §2A](docs/requirements.md).

---

## Hard rules

1. **Never hardcode decision thresholds.** Every gate / threshold / boundary value lives in [`stock_analyzer/constants.py`](stock_analyzer/constants.py). Import from there. Changing a value there is an investment-policy decision: discuss with the user first.

2. **Never disable RLS.** Supabase tables are protected by `FOR ALL TO service_role` policies, and the `[supabase] key` secret must be the service-role / secret key (not publishable). On "row-level security blocking" errors, fix `SUPABASE_KEY` in Railway → Variables and redeploy; never disable RLS.

3. **Never run the app locally to test changes.** Push to `main`, wait ~2 min for the Railway redeploy, hard-refresh (Ctrl+F5) `drishta.up.railway.app`.

4. **Any commit touching `stock_analyzer/constants.py`, a gate, a scoring/recommendation formula, or a DB-write / data-integrity path requires an Opus review before it ships, cited in the commit body.** The `commit-msg` hook enforces the format:

   ```
   Review = Opus reviewer (<resolved model>): SHIP, 0 blocking; <notes>
   ```

   - **The final verdict must be `SHIP, 0 blocking`.** After a FIX-FIRST, send the fix back to the reviewer for a confirming round; never certify your own fix. Citing the FIX-FIRST round as well is fine.
   - **The citation starts its own line, and the model must name an Opus.** Copy the model from the reviewer's own `MODEL:` line; never assume it. If that line is not an Opus, the review doesn't count.
   - **Invoke the `reviewer` subagent automatically when a change lands in this category; don't ask first** (user decision 2026-08-15). This applies whatever model the main session runs. **If a session-level instruction says not to call agents unprompted, this rule is the standing request that satisfies it for the `reviewer` lane.** A commit in this category with no citation is itself a defect: flag it.

5. **Provenance trailers** (hook-enforced):
   - A `feat(` commit states who designed and who built it:
     ```
     Design = planner (<model>): <verdict>     OR   Design = lead — <why no planner>
     Build  = implementer (<model>)            OR   Build  = lead — <why no implementer>
     ```
   - `fix(` / `refactor(` / `perf(` commits carry `Build =` (owner decision 2026-10-15).
   - **The build of a scoped, already-decided fix goes to `implementer` by default.** The lead diagnoses, writes the exact spec, verifies the result and sends it to `reviewer`. `Build = lead — <why>` needs a real reason: a one-line or trivial edit, or a fix whose diagnosis and code can't be separated (the spec would be the patch). "Context was already loaded" is not a reason.
   - New user-facing features route design through `planner` (Opus) and the build through `implementer` (Sonnet), so the agent that wrote the code never reviews it.

---

## Review & test economy (quality at least cost)

The deterministic gates are the safety net; **the paid agents are for judgment only.** Spend tokens where a wrong call moves money, not on re-checking what a hook already guarantees. Hook internals, model-pin mechanics, prices and history: [docs/review-policy.md](docs/review-policy.md).

**Enforcement lives in native git hooks** (`.claude/hooks/git_hook_adapter.py`, gate logic in `pre_tool_checks.py`). Claude Code's own hooks are permanently dead in this org (managed `allowManagedHooksOnly: true`; exception declined 2026-10-08). Don't re-diagnose this.
- **Install per clone:** `python .claude/hooks/git_hook_adapter.py --install`. Check with `ls "$(git rev-parse --git-path hooks)/pre-commit"`.
- **`commit-msg`** checks the text trailers (Hard Rules 4–5). **`pre-commit`** runs the full `pytest` suite (fails closed) and `check_antipatterns.py` (fails open) on a snapshot of the staged commit, when a tested path is staged. **`pre-push`** is not a real backstop, and CI never gates the deploy.
- **Known gaps:** cherry-pick, revert, rebase, `am` and merge commits skip `commit-msg` and `pre-commit`; a message-only `--amend` runs no pytest and an amend that drops a citation isn't detected; Hard Rule #3 has no mechanical enforcement.
- **Every BLOCK is written to `git rev-parse --git-path last-hook-block.log`.** Read it in full, never grep-filtered, before re-diagnosing.
- On a timeout or a single xdist worker crash: check power and load, run the named test alone, retry once (memory `project_hook_pytest_timeout_load`). Never `--no-verify` without the owner's say.

**Agent lanes and model pins** (`.claude/agents/*.md` frontmatter; exact IDs, because aliases aren't stable here):

| Lane | Pin | Use for |
|---|---|---|
| `planner` | `claude-opus-5-5` | Design of money-moving logic: gates, thresholds, scoring, coordination, new decision surfaces |
| `reviewer` | `claude-opus-5-5` | Post-code review of the review-required set below |
| `implementer` | `claude-sonnet-5-5` | Scoped, decided edits |
| `doc-writer` | `claude-haiku-5-5` | Prose and comments after the facts are pinned (never policy values; see doc integrity) |
| `test-runner` | `claude-haiku-5-5` | Only when the git hooks aren't installed, or as a cheap pre-filter before a large Opus review. Not a per-change stage |

- **Run the lead on `claude-opus-5-5`** (`/model opus`; not `opusplan`). If the lead ever reads Opus 5 or Sonnet 4.6 (the org default), re-run `/model opus`.
- **Never pass a per-call `model:` alias to `reviewer` / `planner`;** it overrides the exact pin.
- **The built-in `Plan` agent has no pin.** Use it only for non-policy structural scaffolding, never for gate, threshold or scoring design.
- Agent definitions freeze at session start: a pin change is verified only in the next session, by a cold `MODEL:` probe.

**When the `reviewer` is required:** `constants.py`, any gate, a scoring/recommendation formula, cross-feature coordination, DB-write / data-integrity, or a new user-facing decision surface.
- **Mechanically enforced through `_GATE_FILES` in `.claude/hooks/pre_tool_checks.py`, which is the authoritative list.** Print it:
  ```
  python -c "import sys; sys.path.insert(0,'.claude/hooks'); import pre_tool_checks as p; print(sorted(p._GATE_FILES))"
  ```
- For these files there is no "it's just a comment" exemption.
- **When you add a member, add its one-line reason to [docs/review-policy.md](docs/review-policy.md) in the same commit.**
- **A new decision surface (or a new decision on one) also needs its registry entry in `stock_analyzer/decision_surfaces.py`, its anchors in `decision_surface_anchors.py` and its `scripts/decision_surface_baseline.tsv` lines** (the ratchet `tests/test_decision_surfaces.py` fails otherwise; `python scripts/decision_surface_scan.py --write-baseline` marks new lines `?` for hand filing). The reviewer brief carries `python -m stock_analyzer.decision_surfaces --kind <kind>` and `python scripts/decision_surface_rows.py` output.
- **Skip review** for docs-only, comments, tests-only, pure-additive code not yet wired into a decision path, and mechanical refactors in non-gate files, provided the suite, antipattern and constants-doc gates are green. When skipping, say so and why in one line.

**Audit cadence:** run an incremental `/audit` (diff plus blast radius) after a feature ships. Keep `/audit --full` for milestones, not every few days.

---

## Coordination pattern

Features that own state publish to `st.session_state`; downstream features read and gate on it.
- **When a producer fails, set the cache to `None`, not an empty container,** so consumers can detect "offline" rather than silently disabling gates. Many caches are three-state: `None` = couldn't check, `[]` / `{}` = checked and clean, populated = firing.
- **Read caches with `stock_analyzer.util.get_or_offline`,** never `.get(...) or []`, and never use `k in session_state` as a liveness test, because a published `None` is present.
- **Every portfolio-derived cache must be registered in `stock_analyzer/coord_freshness.py` in the same commit that creates it,** with its tier and surface. A key missing from that registry reads as permanently fresh.
- **When adding an advisor or recommendation feature, always check whether its decision overlaps another feature's,** and if so wire coordination through the same publish/consume pattern.

Current keys: the one-line-per-key table (producer → keys) is in [docs/coordination-caches.md](docs/coordination-caches.md) "Current keys", with per-key notes, `None` semantics and incident history; producer/consumer table: [docs/architecture.md §4.0.2](docs/architecture.md). Read it before touching any `st.session_state` cache.

---

## Navigation safety

`st.session_state.nav_page` is bound to the sidebar navigation widget. **Setting it directly raises `StreamlitAPIException`.** Use the `_pending_page` indirection: a button sets `_pending_page`, it is consumed at the top of the next run, then assigned to `nav_page`. The consumption logic lives near the top of `app.py`.

---

## Coding conventions

- **Pure logic lives in `stock_analyzer/`; UI rendering and orchestration in `app.py`.** Don't move domain logic into `app.py`.
- **Extract the DECISION, not just the helper; this is the default.** No test imports `app.py`, so any conditional there that decides what the user is told (a threshold comparison, a breach, a staleness call, a tone classification) is verifiable only by screenshot.
  - Put the decision in a pure function in `stock_analyzer/`, unit-test it at its boundaries, and leave `app.py` as render-only wiring.
  - Examples: `portfolio.refresh_outcome`, `portfolio.gate_basis`, `coord_freshness.decide_stale_banner`, `outage_gate.decide`, `util.factor_tilt_state`.
  - Extraction does not catch **renderer-mismatch** bugs: `**bold**` printing literally inside raw HTML, or `$…$` rendering as LaTeX. Only a screenshot finds those (memory `feedback_streamlit_renderer_mismatch`).
- **Mechanically ratcheted:** `check_antipatterns.py`'s `POLICY_DECISION_IN_RENDER` rule fails when `app.py` / `cron_runner.py` gains a new comparison against a `constants.py` value. Comparing inside `stock_analyzer/` is never flagged.
  - **Prefer a NEW module over growing a `_GATE_FILES` one** (the pattern: `outage_gate.py`, `coord_freshness.py`), so the right move stays the cheap one.
- **New database columns must be backward-compatible:** `db.load_trades()` backfills `None` for legacy rows.
- **Date comparisons use America/New_York.** Take "now" / "today" from `stock_analyzer.market_time.now_et` / `today_et`; the hosted containers run UTC.
- **Quality first, then efficiency (owner, 2026-11-01): a fix must not add a bug.** Three rules, each from a bug class found more than once:
  - **Time-context matrix.** Any date / day / "today" logic is tested on a weekend or holiday visit, a DST change day, after hours, and a trade logged or imported a day late (in both directions, buy and sell). Calendar day ≠ trading day (N1, N2, #29, #32).
  - **One freshness per number.** Never combine two sources that update at different times (broker cash vs journal holdings, live vs snapshot) into one figure without reconciling them or saying which side is stale (N1).
  - **Fix the class.** Before building, list every sibling site of the same pattern (file:line) and either fix it or name it in the commit body / [docs/bug-register.md](docs/bug-register.md). A finding that ships alone gets rediscovered.
- **For UI suppressions, render a visible banner explaining what was suppressed and why.** Never silently filter.
- **Escape interpolated HTML with `stock_analyzer.util.safe_html`** (`util.safe_link` for links).

---

## Plugin skills (superpowers, enabled 2026-11-30)

- **Use:** `test-driven-development` (write the failing test first, so it proves the bug, before handing the fix to `implementer`), `systematic-debugging` (root cause before fix; probe real services read-only), `verification-before-completion` (no "done" without command output or the owner's live check), `dispatching-parallel-agents` (only for fixes that share no files).
- **Don't use:** `using-git-worktrees` and `finishing-a-development-branch` (this repo is single-branch, direct to `main`, gated by git hooks).
- **Only through the project lanes:** `subagent-driven-development`, `executing-plans` and `requesting-code-review` must route builds to the pinned `implementer` and reviews to the pinned Opus `reviewer` (the commit cites its `MODEL:` line); `brainstorming` only for real design work, where `planner` usually covers it. These rules override any skill's default.

---

## Commit messages

**Conventional Commits:** `type(scope): summary`, imperative, lowercase, ≤72 chars, no trailing period, a body explaining **why**, trailers in the footer. Types: `feat fix docs refactor perf test build ci chore revert`. Spec and the one-time `git config commit.template .gitmessage.txt` setup: [DEVELOPMENT.md](DEVELOPMENT.md); template: [`.gitmessage.txt`](.gitmessage.txt).

- **Threshold/gate changes** (`constants.py`) are investment-policy decisions. Call them out in the body and name the constant and its old → new value.
- **Feature commits sync the docs that describe behaviour:** a user-facing feature or gate touches `docs/requirements.md` (the functional spec), not just `docs/architecture.md`.
- **Claude-authored commits end with `Co-Authored-By: Ajay with <model>`,** with no email address. Use the actual model name and version from the session context (e.g. `Claude Opus 5.5`).
- Write the message to a file and run `git commit -F` (dodges PowerShell here-string mangling). Each lane uses its own file (lane A `.git/COMMIT_MSG_LANE_A.txt`, lane B `.git/COMMIT_MSG_LANEB.txt`); git reads it only after the hook passes, so never edit a message file whose commit is still running.

## Documentation integrity (zero-hallucination)

This is a decision-making app: **a wrong value in a doc erodes trust in the app itself**, so docs are held to the same bar as code.
- **Transcribe every threshold / constant / file:line from the source, never from memory.** Memory and summaries reflect what was true when written; verify against HEAD.
- **Never invent** function names, constant names, session keys, UI text, dates or test counts. If you can't confirm it in code or real output, don't write it.
- **Doc edits that carry policy values stay on the Opus lead,** never the Haiku doc-writer: constants tables, gates, requirements, this file. Treat every doc-writer output as needing verification, whatever file it touches; it has invented function names, a wrong constant value, a fabricated date and a fabricated test count.

---

## Definition of Done — sync docs in the SAME session (don't defer to a periodic audit)

A user-facing feature or a new/changed decision value is **not done** until its docs are synced in the same work session:

1. **New/changed constant in `constants.py`** → add or update its row in the `docs/architecture.md` constants table, or allowlist genuinely internal plumbing in `scripts/constants_doc_allowlist.txt`. **Mechanically enforced** by `scripts/check_constants_documented.py`, both in CI and in the suite. Run it before committing.
2. **New user-facing surface** (page, tab, card, gate, section) → add or update an F-ID in `docs/requirements.md`.
3. **Shipped a queued item** → delete its line from this file's queue, update its detail in [docs/queue.md](docs/queue.md) (or its plan), add an entry to [docs/shipped-log.md](docs/shipped-log.md), and fix any memory that still calls it open. Before a doc sync, grep the queue's named functions against the code and the shipped log.
4. **User-visible behaviour changed** → update the in-app User Guide (`app.py`, `elif page == "📖 User Guide":`).
5. **Non-obvious decision or rationale** → capture it in a memory file.
6. **Phased feature with a future phase gated on a date or condition** → add that gate to "What's queued" below immediately, not only to memory. This file is loaded into every session; memory isn't.
7. **Touched a `docs/plans/*.md` feature** → bump that plan's own `**Status:**` line.
8. **A changed constant feeds a value written to a history table?** If a reader needs to know which regime produced an old row, version it (precedent: `COMPOSITE_WEIGHTS_VERSION` / `recommendations.weights_version`).

Only #1 is mechanically guarded; #2–#8 are the author's checklist. Run all eight when wrapping up a feature.

**Second mechanical guard: the recurring-defect gate.** `scripts/check_antipatterns.py` (CI plus the `pre-commit` hook) fails on a NEW instance of a bug class past audits kept re-finding.
- **The classes:** offline-sentinel collapse (`.get(...) or []` / `or {}`), dynamic `unsafe_allow_html` (the XSS class), and naive `datetime.utcnow()` / `date.today()` date math.
- **It is baseline-gated** (`scripts/antipattern_baseline.json`). Prefer fixing at the source with `util.get_or_offline`, `util.safe_html` and `market_time.now_et` / `today_et` over growing the baseline.
- Migrating an existing call site is a live behaviour change. On a decision/gate path it needs its own review.

---

## Pointers

| Need | Where |
|---|---|
| Single portable map of the whole app (usage + mechanics) | [docs/user-manual.md](docs/user-manual.md) |
| Full dev context after time away | [DEVELOPMENT.md](DEVELOPMENT.md) |
| All decision thresholds | [stock_analyzer/constants.py](stock_analyzer/constants.py) |
| Functional requirements + operating policy | [docs/requirements.md](docs/requirements.md) |
| Architecture, data flow, scoring model, db schema, known behaviours | [docs/architecture.md](docs/architecture.md) |
| Full queue history, closed items and "don't re-propose" reasoning | [docs/queue.md](docs/queue.md) |
| Live checks still to see (screenshot legs) | [docs/live-checks.md](docs/live-checks.md) |
| Every known open bug, one row each, with the agreed fix order | [docs/bug-register.md](docs/bug-register.md) |
| Review / hook / model-pin history, `_GATE_FILES` reasons | [docs/review-policy.md](docs/review-policy.md) |
| Coordination cache register | [docs/coordination-caches.md](docs/coordination-caches.md) |
| What's automated vs. manual testing | [docs/testing-strategy.md](docs/testing-strategy.md) |
| Latest pytest counts + coverage | [docs/test-results.md](docs/test-results.md) |
| Shipped-feature changelog | [docs/shipped-log.md](docs/shipped-log.md) |
| Auto-memory index (feedback, rationale, session handoffs) | `MEMORY.md` (Claude auto-memory, outside repo) |

---

## What's queued

**Before acting on any item, `git log` it:** items have been listed as open after they shipped. Open bugs, one row each with severity and fix spec: [docs/bug-register.md](docs/bug-register.md) (its "Order agreed" sections hold the batch order); per-item history and the full DONE chains: [docs/queue.md](docs/queue.md) (the last full copy of this section is "CLAUDE.md "What's queued", 2026-12-28"); live checks still to see: [docs/live-checks.md](docs/live-checks.md). Keep this section to open items: when one ships, delete its line here and record it in [docs/shipped-log.md](docs/shipped-log.md); never chain "~~done~~ → next" here.

**MAINTENANCE MODE (owner 2026-12-31): read this first.** Building is paused until the app-value read on or after ~2027-02-15 ([docs/plans/app-value-test.md](docs/plans/app-value-test.md), approved and frozen 2026-12-31; it decides whether building resumes). Budget: 4 hours a week of app work, all lanes combined. Until then only: a C-severity bug; a defect that makes 🔴 Act Today wrong about a sale; the dated reads below; lane C's read-only T1 / P script for that plan (before 02-15). Finishing what was in flight, then pausing: lane A WatchlistHeldSetIgnoresBroker A1; lane B FallingNameEnterNow D1 C6 + C7. Paused: everything else below (the lane lines and "Then, in order" keep the order for when building resumes). The Mon 2027-01-04 leverage read can reopen buy-sizing groups 1 + 2 inside the budget (below 2.0× with the trend hold lifted). A T1 PASS resumes building within the budget; T1 FAIL stops buy-side building; CAN'T TELL keeps maintenance (C / H fixes on Grow Today / Act Today only, within the budget) and re-reads 2027-06-30.

**Rank rule (owner 2026-12-19, refined 2026-12-20):** (1) don't lose buying opportunities, (2) don't lose money, (3) everything else. A right buy = right name + right call + right size. A C row on either side interrupts.

**Surface rule (owner 2026-12-29, amended 2026-12-31):** the owner buys only from 🏠 Grow Today and sells only from Act Today; the owner reads the emails but takes every action from those two tabs (owner 2026-12-31), so fix order goes by what a bug changes there, wherever its code lives: P1 = changes what Grow Today / Act Today decide, size or say; P2 = the decision, size or all-clear on a page the owner overrides from (📈 Analysis, 🔍 Research, 📋 Watchlist); P3 = everything else (other pages' second voices, the emails including their exit / stop alerts, readouts): ride along; an email still states the app's decision, so an email that contradicts Act Today stays a logged defect, fixed at P3 pace. Inside that: money first (P1 open, then P2 open), then P1 wording. While account leverage is at or above 2.0×, Act Today sell fixes go before lost-buy fixes (buys get almost no room under the 2.25× limit, sells are live); below 2.0× the buy-sizing rows that can oversize (EmailedStampStaleOnRebuild, F255NetNoLag, CrossSessionTradeBlind, JournalAheadOfHoldings) jump to the front. Classification and batches: c:/tmp/lane_c/surface/priority.md.

**Two lanes (owner 2026-12-21):** two sessions work the queue at once per [docs/plans/two-lane-split.md](docs/plans/two-lane-split.md): lane A `app.py`; lane B cron / engine / planners. Claim files with the other lane first; one commit hook at a time. Per-lane state lives in each lane's memory file.
- **Lane A next (owner 2026-12-29):** the Act Today sell batch's app chunks first (owner Q1–Q4 2026-12-29 as recommended; c:/tmp/lane_c/sell/decisions.md, which wins over the spec): S2b and XcheckRateLimitCachedClean shipped 2026-12-30; S2b's day-2 rule DisputeGraceRepeats (owner A′ 2026-12-30, amended by the owner's ESDP O2 = yes: new session-keyed table with a `writer` column, `STOP_DISPUTE_DAY2_WRITERS` in constants.py, `recorded` from today's rows; spec c:/tmp/planner_1230/dgr_build_spec.md with amendments A1-A7; DDL + DB-write review; owner applies the DDL before its push) → WatchlistHeldSetIgnoresBroker A1 (P1: Home's Grow Today reads the held set, and the F-323 "gets no buy or add call" clause ships in the same push; then A2 Watchlist / Analysis, P2; spec c:/tmp/planner_1230/whsib_spec_v3.md + v3_1 + v3_2_lead; lane B's B1+B2 `b09b86d5`) → S4; then the Grow Today wording batch (Grow0PickLeverageLine, GrowthModeNoneSized, GrowUnknownDayCardsGo, GroupCapUnnamedHomeHeldBuckets; surface rule 2026-12-29); then lane C's group 1, buy size after a trade (owner answers 2026-12-29, c:/tmp/lane_c/group1_decisions.md; spec c:/tmp/lane_c/group1_spec.md with its 6 blocking fixes; C1 + C2 in one push, then C3, C4; C5 after lane B's D1); then HeldAddAfterCloseNoSession and AnalysisGateGridAllClearBesideHold (P2 money / all-clear); SignalChangeBuyLabel is P3 under the surface rule (ride along; planner plan c:/tmp/planner_1228/signal_change_label.md), then filler C4 / C5 / A5. TuneupSellNotDecided stays open in lane A.
- **Lane B next:** the rest of FallingNameEnterNow D1 (the falling-name hold G-42 / G-42g, `docs/plans/falling-name-hold.md`; C1–C5 shipped; C6 the WATCH wording, then C7 the docs sync) and WatchlistHeldSetIgnoresBroker B3 (the Q9 tripwire B-g on 🩺 System Trust; owner Q9 (c) 2026-12-30; one DDL `tripwire_note` on broker_connection_status, owner applies it before the push; its own DB-write review; B1+B2 shipped `b09b86d5`); then the Act Today sell batch's engine / email chunks (owner Q1–Q4 2026-12-29; c:/tmp/lane_c/sell/decisions.md): B-W2 → B-E1 the email Sell trim. StillReadyIgnoresAdds and PickFooterConfirmsNonBuy (email buy wording) are P3: ride along. CronBetaUnreadAppReads step 2 waits for a scan log with a step 1 line or a Ready Watchlist name that reaches the beta check (the 12-28 09:46 scan had neither). Then group 3, buys never offered (owner Q1–Q8 2026-12-30 as recommended; c:/tmp/lane_c/group3_decisions.md, which wins over the spec chain ending c:/tmp/lane_c/group3_v3_fold.md): G1 (retire G-09 for G-43 at the earnings-week trim line, with the AddPastEarningsTrimLine add cap and lane A's Grow box hunk in the same push) → W-R → W0a → W0b → W0c → W1 → W2 (one commit, app.py hunks claimed from lane A) → S1 → K1a (K1b is lane A's); all behind the sell chunks and groups 1 / 2 while leverage is at or above 2.0×.

**Then, in order (owner re-rank 2026-12-19):** batch 3 cron vs app parity rows still open (CronLeadingSectorsEmpty: the ~01-15 re-run decision; IndexBarLag; SectorBonusLiteral) → Investigator Phase 5 (add Sonnet 5.5 / Opus 5.5 to the 🔎 Investigator menu, each only after `scripts/investigator_eval.py` passes 34/34; tidy 🤖 AI Snapshot's 4.x menu; the eval can run any time) → LeverageTripwireReadout → rest of R9: what is left of BuyWindowSplit Part 2 (C1–C5 done; [docs/plans/one-buy-window.md](docs/plans/one-buy-window.md) Status) → LeverageLimits sell leg C (2.5× close / 2.75× same-day, sized back to 2.25×; DESIGNED 2026-12-29: lane C planner + four Opus adversarial rounds, owner answered all 16 questions as recommended, record c:/tmp/lane_c/levc/decisions.md; its build waits for group 2's leverage inputs FlowRowUnreadableDropped, BrokerFlowIgnored, EodRowFrozenCash, F255NetNoLag) → decision-consistency Phase 2 (fix the Phase 1 baseline's rows by the surface rule, shrinking the baseline; [docs/plans/decision-consistency.md](docs/plans/decision-consistency.md)); scoring honesty only after the ~2027-01-07 entry-regime read → rule 3: R8 risk / regime wording, B5 (R10 fill), SectorPreviewRounding. ClusterWeightUncapped C6 (🧾 Trade Journal BUY preview) is unbuilt. The R10 cheap wording / tidy lane fills gaps.
- **Deferred (owner 2026-12-21):** CronNoAddCooldown (L, after the OverrideStarterSize read); cron watchlist extras and cron movers (after the 01-08 read); G01HoldsBetaLoweringAdds (after the ~01-15 ledger look).
- **YoungListingPolicy** DESIGNED 2026-12-29 (owner Q0-Q4 as recommended; c:/tmp/lane_c/young/decisions.md): lane C builds C0 (new modules), then lane A C1-C3 (app.py) behind its queue, lane B C4; due before the next IPO buy or an ANT add past ~11% of the book. **Fired 2026-12-29:** ANT re-bought (5 sh, about 5.4%, score withheld); owner: WithheldCompositeSellUnchecked H, closed by S1 2026-12-29 (the Act Today no-Sell-signal-decision line).
- **TJDate Phase 2 v1** DEFERRED 2026-12-18: reopens at the first REDATE / SPLIT / PRICE_FIX item on 💰 Account → 🧾 Journal vs Robinhood; until then a reviewed owner-run SQL fix.
- Signal calibration Phases 2–4 at the ~2027-02-15 strategic review ([docs/plans/signal-calibration.md](docs/plans/signal-calibration.md)). No `COMPOSITE_WEIGHTS` change before ~mid-2027. OverrideStarterSize keeps its gate (owner 2026-12-19).

**Bug severity standard (owner 2026-12-14):** every register row carries a severity C / H / M / L plus a kind tag, per the rubric at the top of [docs/bug-register.md](docs/bug-register.md) "Severity standard". Pick C → H → M; L rides along with batches touching its files; a due date beats severity when close; buy-side rows were conditional ("M, H when tripwire (i) fires"; (i) fired 2026-12-24, so they are H now); owner-parked rows say `waits:`. A new row is logged only after checking the code (file:line), with severity + reason, kind, due / trigger and fix spec if known; a C rating gets an Opus second opinion. **Done** = no open C or H, M worked down, due dates met.

**Tripwires (checked on events, not every session; owner 2026-12-15):**
- **(i) FIRED** at the Thu 2026-12-24 close (cron scan 2026-12-28: `entry trend: state=clear label=steady as_of=2026-12-24`): every `buy` row is H, and [docs/bug-register.md](docs/bug-register.md) is re-tagged to match. If the trend hold comes back, buy rows stay H.
- **(ii)** account leverage (last EOD `account_daily_snapshots.leverage`) at or above 2.5× before LeverageLimits sell leg C ships → C moves up. Check every Monday (the leverage SQL) and after any margin buy or a book drop of x = (2.5 − L) / (1.5 · L), where L is the last leverage: a uniform fall x in the holdings' value with the debt unchanged takes L to L(1 − x) / (1 − L·x). 8.75% at 2.21× (2026-12-29 09:45), 8.41% at 2.22×; recompute at each Monday read. Also run the leverage SQL after any day the book drops 3% or more (owner 2026-12-29).
- **(iii) (owner 2026-12-06, R4 Q4):** the first time a second (non-"Other") sector reaches `SECTOR_TRIM_TRIGGER` (38%) while another sector is the largest, R4 option A (one sized trim per sector, a joint cash-basis sizing design; planner first) moves to the front; until then 📡 Signals says that sector's buys are held with no trim (F-169b).
- **(iv) (owner 2026-12-30, WatchlistHeldSetIgnoresBroker Q9):** every name in any linked Robinhood account counts as held for new buys; when B3's 🩺 System Trust warning first fires (a stock or fund in an account other than the synced one), re-ask the owner Q9 (count it / primary only) before anything else, and check which account the broker sync picked (it syncs the account with the most positions).

**Dated gates (don't build early; reasons and full list: docs/queue.md "Waiting for a date or data"):**
- **App-value read** on or after 2027-02-15 (a holiday: run on or after it), then 2027-06-30 if CAN'T TELL; pre-registered and frozen in [docs/plans/app-value-test.md](docs/plans/app-value-test.md) (owner 2026-12-31). Lane C builds its read-only T1 / P script before 02-15.
- **Entry-regime read** ~2027-01-07.
- **YfBatchDropsTicker step-3 read** on or after Fri 2027-01-08 (`python scripts/yf_drop_readout.py <csv>` over `docs/sql/yf-watch-export.sql`; pre-registered trigger in `stock_analyzer/yf_drop_readout.py`, never move it after data is seen).
- **ExitSignalFlicker counted reads** 2027-01-12 / 2027-02-15 (Presidents' Day: run on or after) / 2027-03-31 / 2027-06-30 sunset (closes as KEEP); pre-registered in [docs/plans/exit-signal-flicker.md](docs/plans/exit-signal-flicker.md), never move its values after data is seen. Before 01-12: the read-only follow-up in that plan's Status.
- **~2027-01-15:** gate ledger look (G-37 first firm read); TrendVsLeading; re-read the cron-scan logs for [index_bar] lag lines (IndexBarLag R1, c:/tmp/lane_c/group4/spec_v2.md §3: any lag at a 09:45 scan run → the scan's bounded re-read ships with T1, owner sets count and spacing; after T1 the lag shows as its entry-hold text in the `no high-conviction buy setups` line).
- **Sector-weights tripwire** ~2027-02-10.
- **Strategic review ~2027-02-15:** the first re-buy-after-loss readout verdict; the golden-rule posture read (§7 item 7 of [docs/reviews/2026-11-15-strategic-review.md](docs/reviews/2026-11-15-strategic-review.md); owner 2026-12-25: keep the rule as written, narrow it per screen, or change specific gates; reads only verdicts already fixed in advance, sets no new cut-offs); calibrate the macro playbook's hand-written `_SCENARIOS` sector moves against real release-day sector-fund moves and re-set the pre / post-event tier constants (`docs/plans/post-event-auto.md` answer 4); counted reads `--counted-read` 2027-02-15 (a holiday: run on or after it), 2027-03-31, 2027-06-30, 2027-09-30, 2027-12-31 sunset, while the question is open (`docs/plans/entry-holds-batch-a.md` Q7 pre-registration).
- **Fund up-day shadow (G-41) reads** on or after 2027-02-15 (expected NOT ENOUGH DATA), on or after 2027-06-30, sunset 2027-12-31 (closes as KEEP); pre-registered in `stock_analyzer/etf_up_day_readout.py` (owner 2026-12-29: RELAX only at N >= 20 episodes AND mean waiting cost >= +0.5% AND mean >= 2.0 × SE), never move after data is seen; readout: `python scripts/etf_up_day_readout.py --from-csv DIR --expect g41=N,picks=N` over `docs/sql/readonly-etf-up-day-export.sql` (`1002db19`).
- **Entry stretch (G-40) retire reads** on or after 2027-02-15, then 2027-03-31 and 2027-06-30 (owner 2026-12-23 OQ2; rule E6: retire if the held cell's beat-SPY share is not below the clear cell's at a read meeting the gate-ledger floors; "not enough data" keeps it live; G-40 rows only build after the trend hold lifts; a small readout script, planner first).
- **Falling-name hold (G-42 / G-42g) retire reads** on or after 2027-02-15 (formal: "not enough data → KEEP" by construction), 2027-03-31 (the first real read), 2027-06-30 sunset; pre-registered in `docs/plans/falling-name-hold.md` (E6 shape; never move it after a G-42 row exists); readout module + script, planner first, before 2027-03-31.
- **PreOpenStopDispute lag read** (H) on or after 2027-02-15, then 03-31 / 06-30 / 09-30, sunset 2027-12-31 (closes as C); pre-registered in [docs/plans/pre-open-stop-dispute.md](docs/plans/pre-open-stop-dispute.md) (owner 2026-12-30), never move its values after data is seen. Needs lane A's F10 + F11 + Q2a live first (DDL before its push); readout module + script before 02-15, planner first, own adversarial pass.
- **MorningEmailShrinkResend** (+ EmailCallUpgradeNoSend and EmailKindFlipNoResend, the same 10:45 slot) before 2027-03-14 (DST: the 10:45 slot re-sends the whole morning email when a name drops out; re-send only on an added name or an exit change).
- **MacroCoverageExpiredOpen** before 2027-07-31.
- **G-32 shadow readout:** after the S&P 500 trend hold lifts + ~20 more new-pick rows (owner 2026-12-17; 12-17 read NOT ENOUGH DATA, 20 rows).
- **OverrideStarterSize** (owner idea 2026-12-18): decide after the first "Bought while held" result on 🎯 My Edge → 🧭 Self vs Engine; planner first, owner sets values; close it if the overrides lag.
- **ETF weights tripwire:** before any `ETF_COMPOSITE_WEIGHTS_VERSION` bump, add an `etf_weights_version` column (R6 2026-12-12).

**Paused until a fresh owner go:** broker fill record, HomeLayout, Hide values phase B, HookLoad step 3, ETF negative-news Skip.

**Parked / declined:** [docs/queue.md](docs/queue.md) "Parked or declined" (don't re-propose without the stated trigger).

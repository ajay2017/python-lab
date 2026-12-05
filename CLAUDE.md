# Claude Project Guidance — DRISHTA · Beyond Noise

A directive distillation for any Claude session working in this repo. Read first; obey throughout. Detail lives in [DEVELOPMENT.md](DEVELOPMENT.md) and [docs/](docs/). **This file is loaded into every request and every subagent, so keep it to rules and current state.** History and per-item detail go in [docs/queue.md](docs/queue.md), [docs/review-policy.md](docs/review-policy.md), [docs/coordination-caches.md](docs/coordination-caches.md), [docs/shipped-log.md](docs/shipped-log.md) and the plan docs. These were split out of this file on 2026-10-22 and 2026-11-30 (the queue, live checks, `_GATE_FILES` count history and the cache key table), verbatim.

---

## Project orientation

Personal portfolio intelligence app for a single user.
- **Primary deploy: Railway Hobby at `drishta.up.railway.app`**, auto-deploying from `main` (cut over 2026-08-15; [docs/plans/railway-migration.md](docs/plans/railway-migration.md); secrets architecture in [DEVELOPMENT.md](DEVELOPMENT.md)).
- **Streamlit Community Cloud is a dormant cold fallback.** It still auto-deploys from `main` against the same Supabase DB. It is not the surface you verify against, and its free-tier throttling notices are expected noise. Use it only if Railway is down.
- **The same Railway project runs all 7 scheduled cron lanes** as native Cron Job services: premarket, scan, intraday, eod, weekly thesis, weekly maintenance, daily broker sync. `system_health._LANES` is authoritative. `.github/workflows/alerts.yml` is manual-dispatch only (memory `project_cron_railway_migration`).
- **Never run locally.** Both deploys assume hosted secrets delivery, not a local `.env` / `secrets.toml` loop.

## Operating posture

**The app decides, it does not inform.** Recommendations are issued as actionable calls; gates are hard suppressions with visible banners, not soft warnings. When in doubt, recommend nothing rather than recommend wrongly. See [docs/requirements.md §2A](docs/requirements.md).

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
   - The hook proves only that a well-formed citation is present, not that the review ran. It is an honesty mechanism with a permanent git audit trail.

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

The deterministic gates are the safety net; **the paid agents are for judgment only.** Spend tokens where a wrong call moves money, not on re-checking what a hook already guarantees. Full history and rationale: [docs/review-policy.md](docs/review-policy.md).

**Enforcement lives in native git hooks.** Claude Code's own hooks are permanently dead in this org: Accenture's managed settings set `allowManagedHooksOnly: true`, and the admin declined an exception on 2026-10-08. Don't re-diagnose this. A `git commit` through Claude Code is gated only by git's hooks (`.claude/hooks/git_hook_adapter.py`, which imports its gate logic from `pre_tool_checks.py`).
- **Install per clone:** `python .claude/hooks/git_hook_adapter.py --install`. Linked worktrees share the clone's hooks. Check with `ls "$(git rev-parse --git-path hooks)/pre-commit"`.
- **`commit-msg`:** the text gates. A `Review =` citation when a `_GATE_FILES` member is staged, `Design =` / `Build =` on `feat(`, `Build =` on `fix(` / `refactor(` / `perf(`.
- **`pre-commit`:** the full `pytest` suite plus `check_antipatterns.py`, both run against a temporary snapshot of the staged commit.
  - pytest runs when the staged set touches `app.py`, `cron_runner.py`, `stock_analyzer/`, `tests/`, `.claude/hooks/`, `pytest.ini`, the requirements files, `railway.cron.toml` or `scripts/`. The antipattern check runs when a scanned path, or its own script or baseline, is staged.
  - pytest fails CLOSED; the antipattern gate fails open. If the snapshot can't be built, both test the working tree and print a loud warning.
  - Since 2026-10-30 the hook's pytest uses ¾ of the cores (`DRISHTA_HOOK_PYTEST_WORKERS` overrides) at below-normal priority, so the machine stays usable; a green snapshot run records its tree in `<git-common-dir>/drishta-tested-trees`.
- **`pre-push`:** skipped (since 2026-10-30) when every pushed commit is covered: its exact tree passed the full suite at pre-commit, or it touches no tested path and no suite-input doc (`docs/requirements.md`, `docs/architecture.md`, `docs/sql/`, `.gitmessage.txt`) on top of a covered or already-pushed parent. Otherwise a full run against the **working tree** rather than the commits being pushed; it warns on a mismatch but doesn't block, so it is not a real backstop. CI (`tests.yml`) re-runs the suite only for pushes matching its path filters and never gates the deploy.
- **Known gaps:**
  - cherry-pick, revert, rebase, `am` and merge commits skip `commit-msg` and `pre-commit`.
  - Nothing looks back for a `fix(` commit that slipped through without `Build =`. If that's ever wanted, add a since-this-commit cutoff; don't widen `_is_feature_commit`.
  - A message-only `--amend` runs no pytest, and an amend that drops a citation isn't detected.
  - Hard Rule #3 has no mechanical enforcement.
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

- **Run the lead on `claude-opus-5-5`:** `/model opus` resolves to it, and the change applies live. Don't use `opusplan`.
- **Agent definitions freeze at session start.** A pin change can only be verified in the next session, by a cold `MODEL:` probe.
- **A rejected pin falls back to the lead's model, so it costs more, not less.** A frozen definition reports the session-start pin; a rejected pin reports the lead's model.
- **The built-in `Plan` agent inherits the session model and has no pin.** Use it only for non-policy structural scaffolding, never for gate, threshold or scoring design: the `planner` / `reviewer` pins are what stop a cheap session default from downgrading policy design.
- If the lead ever reads Opus 5 or Sonnet 4.6 (the org default), re-run `/model opus`. Bump the pins by hand when a newer model ships.
- **Never pass a per-call `model:` alias to `reviewer` / `planner`;** it overrides the exact pin. Precedence: per-call → frontmatter → `CLAUDE_CODE_SUBAGENT_MODEL` → the lead's model.
- `availableModels` gates only the `/model` picker, not agent frontmatter.
- **Fable 5.1 was evaluated and rejected for every lane:** Opus 5.5 leads it at 2.5× less cost. Don't re-propose it without a new benchmark.
- **Prices per million tokens, input / output:** Opus 5.5 $4/$20; Sonnet 5.5 $2/$10; Haiku 5.5 $0.10/$0.50. Limit (owner 2026-11-07): the $190/month enterprise plan's usage meter, which resets about every 5 hours; only usage above 100% of it costs extra. `scripts/session_cost.py`'s API-equivalent $ is a yardstick, not a budget (memory `project_weekly_token_budget`).

**When the `reviewer` is required:** `constants.py`, any gate, a scoring/recommendation formula, cross-feature coordination, DB-write / data-integrity, or a new user-facing decision surface.
- **Mechanically enforced through `_GATE_FILES` in `.claude/hooks/pre_tool_checks.py`, which is the authoritative list** (160 files on 2026-12-05; the count history is in [docs/review-policy.md](docs/review-policy.md)). Print it:
  ```
  python -c "import sys; sys.path.insert(0,'.claude/hooks'); import pre_tool_checks as p; print(sorted(p._GATE_FILES))"
  ```
- For these files there is no "it's just a comment" exemption.
- **When you add a member, add its one-line reason to [docs/review-policy.md](docs/review-policy.md) in the same commit.**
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
- Write the message to `.git/COMMIT_MSG.txt` and run `git commit -F` (dodges PowerShell here-string mangling).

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
3. **Shipped a queued item** → update its one-liner in this file's queue and its detail in [docs/queue.md](docs/queue.md) (or its plan), add an entry to [docs/shipped-log.md](docs/shipped-log.md), and fix any memory that still calls it open. Before a doc sync, grep the queue's named functions against the code and the shipped log.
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

**Last reconciled 2026-12-04.** Before acting on any item, `git log` it: items have been listed as open after they shipped. Full per-item detail: [docs/queue.md](docs/queue.md) (2026-11-30 verbatim snapshot of the old list, plus older snapshots); open bugs, one row each with exact fixes: [docs/bug-register.md](docs/bug-register.md); live checks still to see: [docs/live-checks.md](docs/live-checks.md).

**Next: order agreed 2026-12-03** (owner; full batches, rows and reasons at the top of [docs/bug-register.md](docs/bug-register.md) "Order agreed 2026-12-03"; the previous "Next" lists moved verbatim to [docs/queue.md](docs/queue.md) "CLAUDE.md Next lists, 2026-12-03"). While the S&P 500 trend hold binds, no buy surface sizes anything, so sell-side gaps come first. (0) commit-hook flakes (TradeTimeAbsoluteFlake, HookNearCap; TradeTimeRatioFlake fixed `998ff1c8`) → ~~(1) sell checks that go quiet while portfolio risk is unmeasured~~ (3C, [docs/plans/sell-check-unread-3c.md](docs/plans/sell-check-unread-3c.md)) DONE 2026-12-04, C1–C9 (`d039a251` + docs; [docs/shipped-log.md](docs/shipped-log.md)) → ~~(1a) YoungWindowShrink~~ DONE 2026-12-04 `b64c7e05` (the book's risk window stays full when a holding above 10% listed inside it; the 10% cap is judged on the window average, so ANT keeps portfolio risk unmeasured until about 2027-01-15 to 01-19 at 14.3%; detail in [docs/queue.md](docs/queue.md) "Owner decisions 2026-12-04") → ~~(1b) SellInputsNotice~~ DONE 2026-12-04, C1–C5 (`3e1c1db1`, `47dcbe85`, `399a76b1` + docs; five more failed sell inputs (K1–K5) are named under Act Today and step the header down on a no-card day, and an All Clear risk chip reads Check Incomplete; [docs/shipped-log.md](docs/shipped-log.md)) → (2) BuyWindowSplit Part 1 (~~1a-i~~ `d1082a75` → ~~1a-ii held-by line~~ `f68e16f7` → ~~BetaTrimOvershoot~~ `a0e87464` (owner 2026-12-04: sized to the target, capped at `BETA_TRIM_MAX_FRACTION` 0.50) → ~~1c one morning email~~ DONE 2026-12-05 (owner-approved mock; [docs/shipped-log.md](docs/shipped-log.md)) → 1b, owner applies the `released_at` DDL first; [docs/plans/one-buy-window.md](docs/plans/one-buy-window.md)) → (2b) YoungListingPolicy, reduced by the owner 2026-12-04 (planner first; a 🧾 Trade Journal / 📈 Analysis buy warning when a buy would stop portfolio risk being measured + a 🔥 Stress Testing note naming holdings shocked at a fallback beta; the assumed beta is parked, triggers in docs/queue.md "Parked or declined"; before the next IPO buy, e.g. an expected OpenAI listing in H1 2027) → (3) holidays and dates before Thu 12-24 → (4) history rows written wrong → (5) a failed read reads as "none" → (6) LeverageLimits buy leg B → Batch 5b OvernightCaches → BuyWindowSplit Part 2 → LeverageLimits sell leg C → decision-consistency Phase 1 ([docs/plans/decision-consistency.md](docs/plans/decision-consistency.md)) → (7) cron vs app buy parity → (8) scoring honesty, only after the ~12-15 / ~2027-01-07 entry-regime reads → (9) buy-sounding labels → (10) page tidy batches. Owner-call sitting and PillowSt upgrade window: in the register block. Signal calibration: first slice shipped `db948ca1`; the rest per [docs/plans/signal-calibration.md](docs/plans/signal-calibration.md) Status (Phases 2–4 at the ~2027-02-15 strategic review). No `COMPOSITE_WEIGHTS` change before ~mid-2027.

**Tripwires (owner 2026-12-03; check at every session start):** (i) the first S&P 500 close that reads Steady or Rising before LeverageLimits buy leg B ships → B moves to the front of the queue (after any in-flight commit); until then `NEW_BUY_LEVERAGE_STOPGAP_X` 3.0 is the only leverage gate. (ii) account leverage (last EOD `account_daily_snapshots.leverage`) at or above 2.5× before sell leg C ships → C moves up. **Also decided 2026-12-03:** SellInputsNotice (one "not an all-clear" line per failed sell input, via `sell_check_notice`) slots in as (1b), right after 3C C6–C9 (and, since 2026-12-04, after (1a) YoungWindowShrink); batch (5) builds sell-hiding rows first (order in docs/bug-register.md). Owner 2026-12-03: `NEW_BUY_LEVERAGE_STOPGAP_X` stays at 3.0× on purpose until LeverageLimits B ships, although tripwire (ii) is 2.5×. The gap is accepted; don't re-propose lowering it.

**Dated gates (don't build early):** entry-regime reads ~2026-12-15 / ~2027-01-07 · G-32 shadow readout ~early Dec · gate ledger look ~2026-12-10 · TrendVsLeading ≈ 2027-01-15 · sector-weights tripwire ~2027-02-10 · strategic review ~2027-02-15 (also the first re-buy-after-loss readout verdict; counted reads `--counted-read` 2027-02-15 (a holiday: run on or after it), 2027-03-31, 2027-06-30, 2027-09-30, 2027-12-31 sunset, while the question is open; `docs/plans/entry-holds-batch-a.md` Q7 pre-registration) · MacroCoverageExpiredOpen before 2027-07-31 · MorningEmailShrinkResend before 2027-03-14 (DST: the 10:45 slot re-sends the whole morning email when a name drops out; re-send only on an added name or an exit change). Full list: docs/queue.md "Waiting for a date or data".

**Paused until a fresh owner go:** broker fill record, HomeLayout, Hide values phase B, HookLoad step 3, ETF negative-news Skip.

**Parked / declined:** [docs/queue.md](docs/queue.md) "Parked or declined" (don't re-propose without the stated trigger).

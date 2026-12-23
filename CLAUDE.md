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
- **Mechanically enforced through `_GATE_FILES` in `.claude/hooks/pre_tool_checks.py`, which is the authoritative list** (209 files on 2026-12-20; the count history is in [docs/review-policy.md](docs/review-policy.md)). Print it:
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

**Last reconciled 2026-12-05.** Before acting on any item, `git log` it: items have been listed as open after they shipped. Full per-item detail: [docs/queue.md](docs/queue.md) (2026-11-30 verbatim snapshot of the old list, plus older snapshots); open bugs, one row each with exact fixes: [docs/bug-register.md](docs/bug-register.md); live checks still to see: [docs/live-checks.md](docs/live-checks.md).

**Next: order agreed 2026-12-05** (owner, after a re-classification of all 225 open rows; batches R0–R10 with every row named at the top of [docs/bug-register.md](docs/bug-register.md) "Order agreed 2026-12-05", per-row tables in [docs/reviews/2026-12-05-register-reprioritization.md](docs/reviews/2026-12-05-register-reprioritization.md); 51 rows closed won't-fix and 3 closed done the same day; the previous "Next" paragraph moved verbatim to [docs/queue.md](docs/queue.md) "CLAUDE.md Next lists, 2026-12-05"). Same rule: money now → date-forced → history rows → a failed check reading as clean → wording / tidy; while the S&P 500 trend hold binds, buy-side rows wait. ~~R0 BuyWindowSplit 1b "Not buying today"~~ DONE 2026-12-05 (BuyWindowSplit Part 1 complete; [docs/plans/one-buy-window.md](docs/plans/one-buy-window.md), [docs/shipped-log.md](docs/shipped-log.md)) → ~~R1 sell checks that go quiet on a failed read~~ DONE 2026-12-05 (`42ac0a02` R1-A, `0544afcc` R1-B) → ~~R2 holidays and dates before Thu 12-24~~ DONE 2026-12-05 (`ac9744ac` R2-B, `dcc95dca` R2-A; live legs on 12-24 / 12-25 in docs/live-checks.md) → ~~R3 OvernightCaches + CostOnlySig + the Batch 5b rows~~ DONE 2026-12-06 (C1–C6, last `9b2a7b42`; [docs/plans/r3-overnight-caches.md](docs/plans/r3-overnight-caches.md); live legs in docs/live-checks.md) → ~~R4 sell cards (one per name, right size, right band)~~ DONE 2026-12-06 (C1–C8, last `b151af63`; [docs/plans/r4-sell-cards.md](docs/plans/r4-sell-cards.md); live legs in docs/live-checks.md) → ~~(owner 2026-12-08) StopBreachNextOpenInSession~~ DONE 2026-12-08 (`80b82cc5` C1, `4130271c` C2; F-335) → ~~BreachTimingMemoAfterClose~~ DONE 2026-12-09 (`breach_retime.py`) → ~~thesis-lane batch (ThesisLaneKilledByDeploy + ThesisReviewStuckOct11)~~ DONE 2026-12-08 (`566cab26`; Stuck row closed, not a bug) → ~~R5 held stops and splits~~ DONE 2026-12-10 (lane B `51211c1f`, lane A `1b1cf5ff`, C6 `7cfdac11`, C9 `80375485` + `f94572f9`; [docs/plans/r5-held-stops-splits.md](docs/plans/r5-held-stops-splits.md); live legs in docs/live-checks.md) → ~~R6 history rows written wrong~~ DONE 2026-12-12 (C1–C10, last `59643b6e` + docs; [docs/plans/r6-history-rows.md](docs/plans/r6-history-rows.md); left open: ExitSignalFlicker measurement, TJDate Phase 2 (gated); OvernightFillSession, TJDeleteNoRepair, RebuildStaleTradesFrame not built (owner to place); 6 new rows from R6 reviews not yet batched) → ~~R7 other failed reads (display)~~ DONE 2026-12-13 (C1–C11 + R7J OvernightFillSession, last `d1be058e` + C11; [docs/plans/r7-failed-reads.md](docs/plans/r7-failed-reads.md); live legs in docs/live-checks.md; C10b not built) → ~~register reassessment~~ DONE 2026-12-13 ([docs/reviews/2026-12-13-register-reassessment.md](docs/reviews/2026-12-13-register-reassessment.md); owner order B0 → B1 → B3 → B2, B3 moved ahead of B2 that evening) → ~~B0 CI red~~ DONE `9ab266f4` → ~~B1 watch-the-close stop is a conditional exit~~ DONE 2026-12-13 (C1–C7, F-337; [docs/plans/b1-conditional-exit.md](docs/plans/b1-conditional-exit.md)) → ~~CsgpUncurated~~ DONE `acba4a88` → ~~quote probe (AfterHoursQuoteBreach)~~ DONE 2026-12-14 (not a bug) → ~~B3 journal / DB write integrity~~ DONE 2026-12-14 (C1 `0e3455d1`, split C1 `7a956a33`, split C2; [docs/plans/b3-split-basis.md](docs/plans/b3-split-basis.md)) → ~~B2 Brief news pass~~ DONE 2026-12-14 (C1 `9cf0f317`, C2; [docs/plans/b2-brief-news-pass.md](docs/plans/b2-brief-news-pass.md); live legs in docs/live-checks.md) → **next: the remaining buildable H rows (~~LenientCashReaders~~ DONE 2026-12-15, ~~PostEventAuto~~ DONE 2026-12-15 (`0d32f206` C1, C2; option E, no verdict without a typed forecast; `docs/plans/post-event-auto.md`), ~~AfterHoursAnchorBeforeCashRead + YahooNaN~~ DONE 2026-12-15 (history pair, `docs/plans/history-pair-fill-time-eod-basis.md`; new row UtcDateTradedAtReaders M)), then M: ~~batch M1~~ DONE 2026-12-15 (SignalsChecklistGapLiterals F-340, TrackRecordAlphaAdvice option C F-339, UtcDateTradedAtReaders; new rows TrackRecordVerdictLiterals M, ApproachingEdgeStrict L), ~~#25 report-day earnings~~ DONE 2026-12-16 (F-341, `docs/plans/report-day-earnings.md`; owner Q1–Q4 as recommended); next (owner 2026-12-16, after an Opus risk check): ~~ReportDayAhead~~ DONE 2026-12-16 (F-342, `docs/plans/report-day-ahead.md`; owner Q1–Q4 as recommended) → ~~PremarketBehindPrevCloseGuard~~ DONE 2026-12-16 (G-36; `docs/plans/premarket-behind-close-guard.md`; owner Q1 = B) → ~~register reassessment~~ DONE 2026-12-16 ([docs/reviews/2026-12-16-register-reassessment.md](docs/reviews/2026-12-16-register-reassessment.md); 195 rows moved to "Closed 2026-12-16"; open: H 3, M 41, L 95 + 10 residuals; YahooCloseLagNoFallback PARKED (never patch history)) → **next (owner 2026-12-16): ~~#34c C2 alarm~~ DONE 2026-12-16 (F-244f; push Thu 12-17; sibling CashAsOfFrozenConnection M buy) ∥ ~~ExitSignalFlicker C1 + C2 build~~ DONE 2026-12-17 (readout module + script; validate-only run ~12-22 on owner CSVs) → ~~batch M2 failed reads on display pages~~ DONE 2026-12-17 (C1–C8, F-343) → ~~TrendHeldBuys batch~~ DONE 2026-12-17 (C1–C7, F-344; `docs/plans/trend-held-buys.md`; G-24 moved out of the tagging set in review) → batch M3 history (`docs/plans/m3-history.md`; owner Q1–Q12 as recommended): ~~M3a split (SplitPreBuyDatedAfterEx + 2 L)~~ DONE 2026-12-18 (F-345) → ~~M3b TJDate Phase 2 v1~~ DEFERRED 2026-12-18 (owner, after C0: 0 fixable differences in 35 days; reopens at the first REDATE / SPLIT / PRICE_FIX item on 💰 Account → 🧾 Journal vs Robinhood; until then a reviewed owner-run SQL fix) → ~~batch W1 wording~~ DONE 2026-12-18 (F-346; register "Closed 2026-12-18 (W1)"; residuals in W1Residuals)** → **next small batch N1 (owner 2026-12-18): ~~LoginThrottle, ThesisRebuyOldThesis (+ rule C), TrackRecordOwnBuysUndercount, PanicWindowBuyNudge~~ DONE 2026-12-18 (N1 commit 1, F-347) → ~~ClusterWeightUncapped step 2 (Home largest-group line)~~ DONE 2026-12-18 (F-348) → ~~SectorSetInApp~~ BUILT 2026-12-19 (F-349; `docs/plans/sector-set-in-app.md`; owner U1–U5; Gdp2027 closed and the 2027 macro rows verified the same day, FOMC Dec 8 → Nov 17) → ~~LLM-1 Part A (code-default fallbacks to the 5.5 models)~~ DONE 2026-12-19 (`docs/plans/llm-model-routing.md` §18; owner Q1–Q12 as recommended) → LLM-1 Part B monitoring (~~item 2 per-role cron health~~ DONE 2026-12-19, F-350 → ~~item 3 score drift readout~~ DONE 2026-12-19, F-351 → ~~item 1 monthly decision-role check~~ DONE 2026-12-19, F-352; first live run Sat 12-26) → ~~YfBatchDropsTicker steps 1–2~~ DONE 2026-12-19 (F-353; C1 `6ac2e324` confirmed leaders, C2 `09170c9c` four disclosures, C3 `c5716daf` measurement into `yf_watch_hourly`; step 3 at the 2027-01-08 read; 7 new L rows) → **RE-RANKED 2026-12-19 (owner rule: (1) don't lose buying opportunities, (2) don't lose money, (3) everything else; Opus planner, owner approved all five calls; full order at the top of [docs/bug-register.md](docs/bug-register.md) "Order agreed 2026-12-19"; refined 2026-12-20, register "Order change 2026-12-20 (b)": a right buy = right name + right call + right size, and a C row on either side still interrupts):** ~~**1. Option B**~~ DONE 2026-12-20 (C1a `989793de`, C1b `b0a5010e`, C2 `b0425810`, C3 docs; F-354; register "Closed 2026-12-20 (Option B)"; new M · buy rows AnalysisEntryNoRrBar + ResearchRoomUnderOneShare, fix before the trend hold lifts) → ~~**1d "H sell-card text"**~~ DONE 2026-12-20 (`1eba140a`, F-355; register "Closed 2026-12-20 (batch 1d)"; residuals in Batch1dResiduals L; [docs/plans/batch-1d-sell-card-text.md](docs/plans/batch-1d-sell-card-text.md)) (was: RiskOffEitherOr (trim only; the risk-off trim still never covers; no card when 25% floors to 0 shares, with a visible line) + TaxNoteBesideExit (delete the whole note), both H, the leverage and cluster interim lines, an antipattern phrase guard) → NEXT: **ClusterWeightUncapped C1–C4** (C1 `18826ab0`, C2a `9719bd18`, C2b `4c7e8f99`, ~~C3 cron parity~~ DONE 2026-12-20 (the cron emails now hold what the app's Grow Today holds; an unread group read reddens the scan / intraday lanes); ~~C4a~~ DONE 2026-12-20 (Home / 🕸 tab state the group cap's decision; pair cards state "No trim on this pair"); ~~C4b~~ DONE 2026-12-20 (trend-held "Also held when the trend lifts" line + C4a carries); ~~C4c~~ DONE 2026-12-21 (each pair line states today's G-25 / G-26 add pause from Home's published `_corr_add_blocks_cache`); ~~C7 docs~~ DONE 2026-12-21 (F-356; tripwire (iv) retired); C5 waits for LeverageLimits B-core, C6 Trade Journal preview unbuilt) (DECIDED 2026-12-20: `GROUP_CEILING` 35%, hold + room, buys only; [docs/plans/cluster-weight-b-c.md](docs/plans/cluster-weight-b-c.md); C5 room after LeverageLimits B-core) → ~~**1e**~~ DONE 2026-12-21 (C1 `a65c8937`, C2 `f94fa00b`, rename `13532cef`, C3 docs; F-357; register "Closed 2026-12-21 (batch 1e)"; [docs/plans/rr-leg-and-room.md](docs/plans/rr-leg-and-room.md)) → **1b** (kickoff approved 2026-12-20, [docs/plans/batch-1b-golden-rule-legs.md](docs/plans/batch-1b-golden-rule-legs.md); ~~C1a~~ DONE 2026-12-21 (`30bc704c`, F-359: 📈 Analysis states one relayed decision under each verdict; register "Closed 2026-12-21 (batch 1b C1a)"); ~~C1b~~ DONE 2026-12-21 (`13cfa129`, F-360: journal buttons offer only the app's own call); ~~C1c~~ DONE 2026-12-21 (`fcba54b6`, F-361: Home's tone card states the hold; lane B's B3 unblocked); next 1b C2 / C3): HoldRationaleHedge + DebriefWatchNoDecision + AnalysisOffTickerNotice first, then ScannerGoBadge, InformOnlyLabels leg (b), the `lookup_composite` withheld leg, sweep #30. Was: **1. Option B** (owner 2026-12-20, replaces G1 after a think-aloud review; register "Order change 2026-12-20"): 🏠 Research a ticker shows the app's own buy decision (InformOnlyLabels leg (a)), and 📈 Analysis → Trade Plan's "Add to position if score ≥ 65" line shows the app's add decision (AnalysisHoldAddRuleIgnoresGates); planner (Opus) first. Nothing else from G1 is built: AnalysisHighBetaWarnNeedsPortBeta closed into YoungListingPolicy, ScannerSubsetFeedsGrow parked (`waits:` a Scanner-page scan); AnalysisEntryOnSell, ScannerGoBadge and the Scanner "Buy" labels kept open under the golden rule and fixed before the hold lifts (owner 2026-12-20): AnalysisEntryOnSell rides inside Option B (C2), ScannerGoBadge + the Scanner "Buy" labels + the `lookup_composite` withheld leg are **1b**, right after Option B; ~~**1c**~~ DONE 2026-12-20 (owner confirmed; `docs/reviews/2026-12-20-awareness-only-sweep.md`, ~110 sites; owner Q1-Q4, Q11, Q12, Q13 answered, Q5-Q10 / Q14-Q15 owed): the AwarenessOnlyText sweep, read-only, beside Option B (~44 displayed "Awareness only" / "informational only" strings that break the golden rule; legs placed by the sweep); PlaceholderTargetRR → G-32 U3 readout, WatchlistAfterCloseSized → BuyWindowSplit Part 2; trend-hold rule unchanged → **2. buys that never surface** (RosterRefreshDue Tier A DONE 2026-12-20; C2a–C2d DONE 2026-12-20 (`499f4900`, `3e313d12`, `53e3dced`; [docs/plans/batch-2-buys-surface.md](docs/plans/batch-2-buys-surface.md); LivenessMissesDelisted + ScanSectorsNoStaleRule closed); still open: C2f GrowHeldListResiduals, C2e MoversPartial + ScanDropUnnamed Grow leg, C2g Scanner leg, all app.py, after 1e and the 1b trio) → **3. ready for the lift, cron vs app parity** (CronLeadingSectorsEmpty disclose-only until the ~01-15 re-run, CronNoAddCooldown, CandidateDetDepthOnly, IndexBarLag, EmailRrBelowBarUnflagged re-scoped, SectorBonusLiteral) → Investigator Phase 5 (add Sonnet 5.5 / Opus 5.5 to the 🔎 Investigator menu, each only after `scripts/investigator_eval.py` passes 34/34; tidy 🤖 AI Snapshot's 4.x menu; the eval can run any time) → **4. sizing basis** (LeverageLimits B: planner pass STARTED 2026-12-20, read-only beside batches 1–3 (owner 2026-12-20; was after batch 3); build here unless tripwire (i) fires first; owner values decided 2026-12-21: `LEVERAGE_LIMIT_X` 2.25×, drawdown tier 1.75×, the rest as recommended, sell leg C intended at 2.5× (`docs/plans/leverage-limits-b.md` Status); + CumulativeExposureCap, CashAsOfFrozenConnection, U7-Split, LeverageTripwireReadout; ~~the 3.0× stopgap stays until B ships~~ B core DONE 2026-12-23 (`cd05ea5b`, F-373; 2.25× replaced the stopgap); follow-ups U2 (Summary's 2.0× reference) → C5 → C0 → C4) → **5. rest of R9** (BuyWindowSplit Part 2 → LeverageLimits sell leg C → decision-consistency Phase 1 ([docs/plans/decision-consistency.md](docs/plans/decision-consistency.md)); scoring honesty only after the ~2027-01-07 entry-regime read) → **6. rule 3:** R8 risk / regime wording, B5 (R10 fill), SectorPreviewRounding. OverrideStarterSize keeps its gate (owner 2026-12-19).** R10 cheap wording / tidy lane fills gaps (pruned 2026-12-09 to 24 rows in two passes, app.py display / gate files; HookNearCap first; plan Status tidy before R5). (2b) YoungListingPolicy waits for its planner, before the next IPO buy (e.g. an expected OpenAI listing in H1 2027; the assumed beta stays parked). Owner-call sitting DONE 2026-12-09 (18 rows decided after an Opus risk check; each decision and its guards in its register row; PillowSt + Up2 after R5, a Saturday late-morning window). Signal calibration: first slice shipped `db948ca1`; the rest per [docs/plans/signal-calibration.md](docs/plans/signal-calibration.md) Status (Phases 2–4 at the ~2027-02-15 strategic review). No `COMPOSITE_WEIGHTS` change before ~mid-2027.

**Lane order 2026-12-22 (owner, money effect first; [docs/plans/two-lane-split.md](docs/plans/two-lane-split.md) "Order 2026-12-22"):** lane A: A4 C3b → C3a → A6 (C2, then ~~YahooCloseLagNoFallback C1~~ DONE 2026-12-23 (`b92b65de`) → ~~HistoryHoleInvisible~~ DONE 2026-12-23 (`c4f93333`; owner moved it ahead of C2: Yahoo dropped the 12-22 row; residual HistoryHoleOtherReaders M, H on a buy after a hole) → ~~Yahoo C2~~ DONE 2026-12-23 (`c9af67be`, F-375) → next: HistoryHoleOtherReaders leg (1) (the entry anchor after a hole, before the next buy) → IndexReadMissingSession, then A6 C3–C12; VerifyWithBrokerLines after) → A7 → A8 (after B3) → filler C4 / C5 / A5; lane B: ~~FixedPct C2 + SellSignalEitherOr planners~~ → ~~FixedPct C2~~ → ~~SellSignalEitherOr build~~ DONE 2026-12-23 (`229d80fb`, F-370) → ~~LeverageLimits B core (moved up)~~ DONE 2026-12-23 (`cd05ea5b`, F-373) → B3 → B4 (+ G-36 whole-row-missing check, owner Y4 2026-12-23, YahooCloseLagNoFallback row). Tripwire (i) still moves A7 to the front (LeverageLimits B core DONE 2026-12-23).

**Two lanes and the B1 / B2 decisions (owner 2026-12-21):** two sessions work the queue at once per [docs/plans/two-lane-split.md](docs/plans/two-lane-split.md) (lane A `app.py`; lane B cron / engine / planners; file claims, one commit hook at a time). The lane B designs were approved "as recommended" after adversarial Opus checks, which changed 16 of 30 answers ([docs/plans/lane-b-design-risk-check.md](docs/plans/lane-b-design-risk-check.md)):
- TuneupSellNotDecided (Tune-up never sells; >18% Act Today trim, no gain condition) → lane A A4.
- StaleAfterTradeShowsDecisions (per-call "No decision") → A6, after 1b.
- ~~RiskOffRepeatsAfterLog same-session leg~~ DONE 2026-12-22 (C1 `5ed4da68`, F-362: a followed risk-off trim is netted, not re-proposed) → ~~RiskOffCompoundsAcrossSessions~~ BUILT 2026-12-22 (C2, F-362b: a covered trim holds the rest until a 5% S&P deepening or 40 sessions; a part-followed trim carries the rest; `docs/plans/risk-off-repeats.md`) → ~~FixedPctTrimRepeatsAfterLog C1~~ DONE 2026-12-22 (`b81b8fcd`, F-365: a followed deterioration or profit-lock trim is netted the same session; `docs/plans/fixed-pct-trim-repeats.md`) → ~~FixedPct C2~~ DONE 2026-12-22 (`98c5ea57`, F-367: a deterioration or profit-lock trim counts every net sale since the name's last high; held days still write their TRIM row) → ~~SellSignalEitherOr~~ DONE 2026-12-23 (`229d80fb`, F-370: a composite Sell is one sized, netted Act Today decision (Strong Sell in the earnings window sells all, Sell in it 50%, else `SELL_SIGNAL_TRIM_PCT` 25%) and the 🔔 Playbook relays it; new H row PerfDiagSellZoneEitherOr) → ~~LeverageLimits B core~~ DONE 2026-12-23 (`cd05ea5b`, F-373: every new buy stays under the 2.25× leverage limit); lane B's next: B3, with the LeverageLimits follow-ups U2 → C5 → C0 → C4 to place.
- Entry timing (no zone leg; a stretch leg, `ENTRY_STRETCH_MAX_ATR` 3.5 if its pre-registered readout is short of data, applied outside Grow Today's lane, last in `DEFAULT_CHECKS`) → B3, after 1e and 1b C1c.
- ~~Batch 3 shrinks to B2-lite~~ DONE 2026-12-21 (C1 `a9ed1f3f`, C2 `0f2f8b9b`, F-358; residuals in CronScanParityResiduals L): the index-lag log, the scan reach count line, >50% unread = red lane, the Awareness-clause delete and the movers routing line.
- Deferred: CronNoAddCooldown (now L, after the OverrideStarterSize read); cron watchlist extras and cron movers (after B3 and the 01-08 read); CandidateDetDepthOnly wording (with FallingNameEnterNow ~01-15); G01HoldsBetaLoweringAdds (after the ~01-15 ledger look).

**Bug severity standard (owner 2026-12-14):** every register row carries a severity C / H / M / L plus a kind tag, per the rubric at the top of [docs/bug-register.md](docs/bug-register.md) "Severity standard". Pick C → H → M; L rides along with batches touching its files; a due date beats severity when close; buy-side rows are conditional ("M, H when tripwire (i) fires"); owner-parked rows say `waits:`. A new row is logged only after checking the code (file:line), with severity + reason, kind, due / trigger and fix spec if known; a C rating gets an Opus second opinion. **Done** = no open C or H, M worked down, due dates met. First full severity pass: 2026-12-14.

**Tripwires (owner 2026-12-03; event-based since 2026-12-15, owner: no longer every session):** check (i) when the 📈 Grow Today trend-hold banner lifts or a Markets screenshot shows the S&P 500 Steady / Rising; (ii) every Monday (the `account_daily_snapshots` leverage SQL) and after any margin buy or a ~15% book drop (1.51× EOD on 12-15; 🏠 Home read 2.02× on 12-18 after three override buys, so the 12-15 headroom estimate is stale: recompute from the Monday SQL); (iii) after any trade bigger than ~5% of the account; (iv) after any trade bigger than ~5% of the account and whenever (i) is checked. Each ends when its fix ships ((i)–(iii) sit in R9; (iv) ends when ClusterWeightUncapped B or C ships); a 🩺 System Trust leverage readout is logged as LeverageTripwireReadout. (i) the first S&P 500 close that reads Steady or Rising: its LeverageLimits B leg is RETIRED 2026-12-23 (B core shipped, `cd05ea5b`, F-373: `LEVERAGE_LIMIT_X` 2.25× is the leverage gate on new buys); it still moves A7 to the front and turns every `buy` row H. (ii) account leverage (last EOD `account_daily_snapshots.leverage`) at or above 2.5× before sell leg C ships → C moves up. **Also decided 2026-12-03:** SellInputsNotice (one "not an all-clear" line per failed sell input, via `sell_check_notice`) slots in as (1b), right after 3C C6–C9 (and, since 2026-12-04, after (1a) YoungWindowShrink); batch (5) builds sell-hiding rows first (order in docs/bug-register.md). ~~Owner 2026-12-03: the 3.0× stopgap stays on purpose until LeverageLimits B ships~~ ENDED 2026-12-23: B core replaced it with `LEVERAGE_LIMIT_X` 2.25× (inclusive). **(iii) (owner 2026-12-06, R4 Q4):** the first time a second (non-"Other") sector reaches `SECTOR_CEILING` (35%) while another sector is the largest, R4 option A (one sized trim per sector, a joint cash-basis sizing design; planner first) moves to the front; until then 📡 Signals says that sector is over the cap with no size (F-169b). **(iv) (owner 2026-12-20; RETIRED 2026-12-21: the group cap C is live in the app and the cron, F-356):** the largest correlated group's combined weight on 🏠 Home's largest-group line (⚠️ Notices, F-348; ANT / CRWD / OKTA / SNDK 42.4% on 12-18) at or above 50%, or the S&P 500 trend hold lifting (tripwire (i)), whichever comes first → ClusterWeightUncapped B (buy-screen advisory) or C (cap) moves from the ~2027-02-15 strategic review to the front (after any in-flight commit), planner first, owner sets values. The lift leg exists because the 12-18 reason for waiting (app buys are held, so an app cap protects nothing) ends when the hold lifts.

**Dated gates (don't build early):** entry-regime reads ~~~2026-12-15~~ (read: rule A stays live, not enough data) / ~2027-01-07 · ~~process-trial review Tue 2026-12-22~~ DONE 2026-12-22 (owner: keep it as is; the 12-15 autonomy process is standing) · ExitSignalFlicker counted reads 2027-01-12 / 2027-02-15 (Presidents' Day: run on or after) / 2027-03-31 / 2027-06-30 sunset (closes as KEEP), validate-only run ~2026-12-22 on owner CSVs; pre-registered 2026-12-16 in [docs/plans/exit-signal-flicker.md](docs/plans/exit-signal-flicker.md), never move its values after data is seen · G-32 shadow readout: after the S&P 500 trend hold lifts + ~20 more new-pick rows (owner 2026-12-17; 12-17 read NOT ENOUGH DATA, 20 rows) · gate ledger look ~2027-01-15 (G-37 first firm read; looked 2026-12-17) · TrendVsLeading ≈ 2027-01-15 (+ FallingNameEnterNow, owner 2026-12-09) · sector-weights tripwire ~2027-02-10 · strategic review ~2027-02-15 (also the first re-buy-after-loss readout verdict; also ClusterWeightUncapped B (buy-screen advisory) or C (cap) for a correlated cluster above 35%, owner 2026-12-18 (cluster ANT / CRWD / OKTA / SNDK at 42.4% on 12-18), shipped early instead as the group cap C, F-356, 2026-12-21; also calibrate the macro playbook's hand-written `_SCENARIOS` sector moves against real release-day sector-fund moves and re-set the pre / post-event tier constants from that, `docs/plans/post-event-auto.md` answer 4; counted reads `--counted-read` 2027-02-15 (a holiday: run on or after it), 2027-03-31, 2027-06-30, 2027-09-30, 2027-12-31 sunset, while the question is open; `docs/plans/entry-holds-batch-a.md` Q7 pre-registration) · MacroCoverageExpiredOpen before 2027-07-31 · MorningEmailShrinkResend before 2027-03-14 (DST: the 10:45 slot re-sends the whole morning email when a name drops out; re-send only on an added name or an exit change) · ETF weights tripwire (before any `ETF_COMPOSITE_WEIGHTS_VERSION` bump, add an `etf_weights_version` column; R6 2026-12-12) · OverrideStarterSize (owner idea 2026-12-18): decide after the first "Bought while held" result on 🎯 My Edge → 🧭 Self vs Engine (5 of 8 trades on 12-17); planner first, owner sets values; close it if the overrides lag · ~~ScanSlotEdt~~ CLOSED 2026-12-18 (owner screenshot: Railway cron-scan `45 13,14 * * *`; first scan 09:45 ET all year). · YfBatchDropsTicker step-3 read on or after Fri 2027-01-08 (`python scripts/yf_drop_readout.py <csv>` over `docs/sql/yf-watch-export.sql`; pre-registered trigger in `stock_analyzer/yf_drop_readout.py`, never move it after data is seen) · ANT portfolio beta returns ~Tue 2026-12-29 (owner 2026-12-19: wait; window-average leave-out ≤ 10% at ~26 returns if ANT stays ~12.6% of the book); if ANT's weight pushes that past ~mid-January, the assumed-beta design (parked 2026-12-04) comes back to a planner. Full list: docs/queue.md "Waiting for a date or data".

**Paused until a fresh owner go:** broker fill record, HomeLayout, Hide values phase B, HookLoad step 3, ETF negative-news Skip.

**Parked / declined:** [docs/queue.md](docs/queue.md) "Parked or declined" (don't re-propose without the stated trigger).

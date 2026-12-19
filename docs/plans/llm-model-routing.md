**Console usage check, 2026-11-14 (owner screenshots; the ~11-10 comparison):** steady-state daily volume ~100–150K tokens before and after; it moved from Haiku 4.5 to Haiku 5.5 on 2026-11-02 (`score`), so steady-state cost is ~1/10th. The after-window total (7.90M in / 1.72M out vs 1.20M / 0.33M over the 30 days before) is dominated by the one-off eval days 2026-11-01 (~6.3M tokens) and 2026-11-04 (~0.9M). The remaining Haiku 4.5 traffic is `filter`. Figures read off the console chart, approximate.

# LLM model routing: move to current models, and change models without code changes

**Status (2026-12-19, late night):** Part B item 1 BUILT and SHIPPED (F-352): `llm_eval_monitor.py` (runner moved from the script, C1) + the monthly decision-role check as Saturday maintenance sub-job ④, table `llm_role_monitor_runs` (DDL applied by the owner before the push), System Trust line per role, email only on a finding (§18.4). LLM-1 Part B complete. NEXT: Investigator Phase 5 (owner 2026-12-19).

**Status (2026-12-19, night):** Part B item 3 BUILT and SHIPPED (F-351): `score_drift.py` + the System Trust "Score drift vs VADER" readout (button, cached 1 h, display only). NEXT: item 1 (monthly decision-role check), then Investigator Phase 5 (owner 2026-12-19).

**Status (2026-12-19, evening):** Part B item 2 BUILT and SHIPPED (F-350): `llm_role_health` (DDL applied by the owner 2026-12-19), `llm_health.py`, the per-(role, model) tally in `llm_usage`, `cron_runner._flush_llm_health` after the heartbeat, and the "Cron lanes, last 7 days" table on 🩺 System Trust → AI models. NEXT: item 3 (score drift readout), then item 1.

**Status (2026-12-19, later):** Batch LLM-1 Part A BUILT and SHIPPED (section 18): A1 `refactor(llm)` carries an effort with each code default (`llm.CODE_DEFAULT_EFFORTS`, `llm.code_default_setting`); A2 `fix(llm)` moves `CODE_DEFAULTS` to what production runs (fast / score / extract_trigger Haiku 5.5, deep / extract Sonnet 5.5; filter stays Haiku 4.5, extract_strong stays Opus 4.8) and `LLM_SCORE_CODE_DEFAULT_SHIFT_PTS` 0.0 → 0.0453. NEXT: Part B monitoring, item 2 → 3 → 1.

**Status (2026-12-19):** Batch LLM-1 DESIGNED (section 18; planner Opus 5.5: Part A PROCEED WITH CHANGES, Part B PROCEED): code-default catch-up to the 5.5 models (two commits), then monitoring items 2 → 3 → 1; owner answered Q1–Q12 all as recommended and the Q1 / Q2 SQL the same day; A1 build started (superseded by the line above).

**Status (2026-12-09 tidy):** PARTLY shipped: Phases 1-4 and decision-role switching C0-C7 are live (`1beb93c4`, `8ac05933`; docs/shipped-log.md 2026-10-25/26 and 2026-11-01); open leftovers are listed in docs/queue.md "LLM model routing" (CODE_DEFAULTS catch-up, Phase 5, `extract_strong` -> Opus 5.5, cron settings-snapshot pin).

**Status (2026-11-03): C8 in progress. `extract_trigger` SWITCHED to Haiku 5.5 / medium (eval #14); `filter` stays on Haiku 4.5 (Haiku 5.5 and Sonnet 5.5 both failed the loosening limit; the headline-judging step is queued); `score` on Haiku 5.5 since 2026-11-02; `CODE_DEFAULTS` catch-up after filter settles (section 17 log).** *(2026-11-01: DECISION ROLES IN APP SETTINGS BUILT (section 17, C0–C7 done; Opus SHIP on each): `score` / `filter` / `extract_trigger` are switchable in ⚙️ App Settings behind a stored passing eval. NEXT (C8): the owner runs `scripts/llm_role_eval.py` and switches, then a reviewed `CODE_DEFAULTS` catch-up. Section 16's "each a reviewed code change" line is superseded.)* *(Earlier 2026-11-01: designed, owner accepted U1–U9 and dropped the 11-10 cost-compare wait.)* *(2026-10-27: Phase 3 SWITCHES DONE (section 16): `extract` → Sonnet 5.5, `fast` → Haiku 5.5, `deep` → Sonnet 5.5, each saved in App Settings after a passing Test role. Watch window open: System Trust errors for ~a week, the first cron `deep` run Sun 11-01 20:00 ET, the console cost compare ~11-10. NEXT after the watch: `filter` + `extract_trigger` → Haiku 5.5 (reviewed `CODE_DEFAULTS` change), then Phase 4 (`score`), Phase 5 (Investigator eval); `extract_strong` → Opus 5.5 after the broker-import preview check (D2-1).)* *(2026-10-26, evening: Phase 2 COMPLETE. P2-a1, P2-a2, P2-b, P2-d, the P2-c prerequisites, P2-c and P2-e (docs) SHIPPED (section 15). NEXT: Phase 3, the owner's call: switch one role at a time in App Settings, Test role first; the first live check is `extract` on Sonnet 5.5. Still open: pin the settings snapshot per cron process (section 15).** *(Earlier 2026-10-26: P2-c SHIPPED, NEXT was P2-e.)* *(2026-10-25: P2-a1, P2-a2, P2-b and P2-d SHIPPED; NEXT was P2-c with its prerequisites.)* *(Earlier 2026-10-25: READY TO BUILD. Designed (section 13); planner review PROCEED WITH CHANGES (section 14); owner accepted every recommended safeguard (B3, B4a, B8), declined the optional 404 retry.)* *(2026-10-22: Phase 1 COMPLETE. P1-a to P1-f built and reviewed (section 12).)* *(Earlier status: READY TO BUILD (Phase 1), 2026-10-22.)* Decisions ratified; planner (Opus 5.5) review: PROCEED WITH CHANGES (section 10). **Owner accepted every section-10 change the same day, including narrowing D-1:** the `filter` and `extract_trigger` roles are pinned in reviewed code alongside `score`, and App Settings chooses models for `fast`, `deep` and `extract` only. Analysis by the
lead from an AST inventory of every Anthropic call (2026-10-22) and the Claude API migration guide bundled with Claude
Code (cached 2026-10-06). **Owner agreed with every lead recommendation in section 7 (2026-10-22):** D-1 App Settings
with the score role pinned in code; D-2 switch the score model, but last, after the Phase 4 dry run; D-3 Sonnet 5.5
for the deep role; D-4 thinking off for score / filter / extract, adaptive `low` for fast / deep, confirmed from the
Phase 3 live checks; D-5 Opus 5.5 for broker ticker resolution; D-6 other providers unchanged.

## 1. Summary

- The app has **26 Anthropic call sites in 19 modules plus `app.py`**. Each one names its model in code:
  **Haiku 4.5** at 15, **Sonnet 4.6** at 8 (one, `earnings_intel.extract_results`, has no caller), **Opus 4.8** at 1,
  and two user-picked menus (Investigator, AI Snapshot). None of these
  models has an announced retirement date, so nothing forces a deadline.
- The current models are **2–10× cheaper per token**: Haiku 5.5 is $0.10/$0.50 per million tokens against $1/$5 for
  Haiku 4.5, Sonnet 5.5 is $2/$10 against $3/$15, and Opus 5.5 is $4/$20 against $5/$25.
- **Changing the model string is not enough.** On the 5.5 models: a non-default `temperature` returns an error (14
  call sites set one); thinking is on by default, so a reply can start with a thinking block (25 call sites read only
  the first block); and thinking counts against `max_tokens`, while Haiku 5.5's tokenizer also uses about 30% more
  tokens for the same text (many limits are 64–600). Every one of these fails quietly today: the call returns
  nothing and the feature goes blank. For news sentiment, that silently switches the composite score to VADER.
- **Proposal:** call sites ask for a **role** ("fast narration", "deep narration", "extraction", "score"), not a model.
  One helper builds each request to suit the model, using a small profile table, so the code knows each model's rules.
  The model for each role is chosen in **⚙️ App Settings**: stored in the database, keeps a change history, takes
  effect without a redeploy, and is read by both the app and the cron jobs. The exception is the **score** role, which
  stays pinned in reviewed code.

## 2. What runs today

Collected 2026-10-22 by parsing every `messages.create` call (AST) and tracing callers. "t" is `temperature`; "—"
means not set.

| Role (proposed) | Function (file:line) | Model today | max_tokens | t | Runs in | What the output feeds |
|---|---|---|---|---|---|---|
| **score** | `news_intelligence.rescore_headlines_llm` (`:544`), called from `bundle_loader` `:318` | Haiku 4.5 | 512 | 0 | app + every cron lane | **The sentiment pillar (10% of the composite)**, cached per ticker per UTC day in `sentiment_llm_cache` |
| filter | `news_intelligence.llm_score_batch` (`:326`) via `rescore_brief_news` (`app.py` ~5064) | Haiku 4.5 | 64 + 32×n | 0 | Home | Suppress-only filter on Act Today / Review news cards (F-308) |
| filter | `news_intelligence.rescore_news_items_llm` (`:237`, `app.py` ~24729) | Haiku 4.5 | 512 | 0 | app | Suppress-only rescore of the sidebar news list |
| extract | `analyst_intel.extract_report` (`:105`) | Sonnet 4.6 | 8000 (`ANALYST_EXTRACT_MAX_TOKENS`) | — | app | Analyst research → editable preview → `analyst_coverage` (since F-311, the Valuation price-target fallback) |
| extract | `earnings_intel.extract_playbook` (`:81`); `extract_results` (`:148`, no caller) | Sonnet 4.6 | 8000 | — | app | Earnings Playbook data |
| extract | `premortem_monitor.extract_trigger` (`:137`) | Haiku 4.5 | 200 | 0 | app | The Pre-Mortem price trigger, which is monitored and is also the R-Multiple "declared stop" |
| extract | `broker_screenshot._resolve_unknown_tickers` (`:266`), model passed from `app.py` ~32936 | **Opus 4.8** | 512 | — | app | Company name → ticker during trade import |
| fast | `premarket_stance.generate_stance` (`:203`), model hardcoded at `app.py` ~8232 | Haiku 4.5 | 500 | — | Home | Pre-market stance card |
| fast | `premortem_advisor.generate_case_against` (`:302`) | Haiku 4.5 | 700 | 0 | app | Pre-Mortem counter-case |
| fast | `thesis_red_team.generate_counter_evidence` (`:258`) | Haiku 4.5 | 600 | 0 | app | Red Team |
| fast | `debate_agent._call_haiku` (`:51`), 5 calls per debate | Haiku 4.5 | 200 / 300 | 0 | app | Multi-agent debate + Judge |
| fast | `regime_stress` (`:196`), `catalyst_stress` (`:290`), `structural_scanner` (`:256`) | Haiku 4.5 | 400 / 350 / 300 | 0.3 | app | Stress and structural narratives |
| fast | `thesis_cluster` (`:162`), `missed_opportunity` (`:195`) | Haiku 4.5 | 600 / 600 | 0.2 | app | Pattern narratives |
| fast | `portfolio_qa.parse_question` (`:342`), `narrate_answer` (`:1105`) | Haiku 4.5 (`_MODEL`) | 300 / 400 | 0 | app | 💬 Ask: parse the question, narrate an answer computed by code |
| deep | `thesis_advisor.review_thesis` (`:221`), `draft_thesis` (`:485`), `generate_earnings_thesis_update` (`:896`) | Sonnet 4.6 | 300 | — | app + weekly cron | Thesis review (persisted with its `model`), drafting at BUY |
| deep | `debrief_advisor.generate_debrief` (`:856`), `intelligence_report.generate_report` (`:411`) | Sonnet 4.6 | 1500 / 1000 | — | app + weekly / monthly cron | Weekly debrief, monthly report |
| user-picked | `ai_provider.call_llm` (`:145`) — 🔎 Investigator | Sonnet 4.6 / Opus 5 (`investigator.EVAL_PASSED_MODELS`) | 500 / 4000 | — | app | Investigator plan + report |
| user-picked | `_call_ai_brief` (`app.py` ~12601) — AI Snapshot | Haiku 4.5 / Sonnet 4.6 (its own inline menu) | 700 | — | app | AI Snapshot |

**Structural problems, separate from the model choice:**
1. **Model IDs in about 30 places**, plus **two provider menus** that disagree: `ai_provider.AI_PROVIDERS` and the copy
   inside AI Snapshot (`app.py` ~12483).
2. **25 call sites build their own Anthropic client** and read only `content[0].text` (24 in `stock_analyzer/`,
   plus AI Snapshot in `app.py`). Only `ai_provider.call_llm` reads by block type and reports a reply cut off by
   `max_tokens`.
3. **The key is read in 20 places, in 5 different orders** (secrets only; secrets → flat key → env; env only in the
   cron; env → secrets in `bundle_loader`; secrets → env in `ai_provider.resolve_key`), plus a key typed into AI
   Snapshot's page.
4. **The model that feeds the composite has no review gate and no record.** `news_intelligence.py` is not in
   `_GATE_FILES`, so changing the sentiment model needs no review. `sentiment_llm_cache` doesn't record which model
   wrote a row, so a later reader can't tell a Haiku 4.5 score from a Haiku 5.5 one (Definition of Done #8).

## 3. What changes on the 5.5 models

From the migration guide (`shared/model-migration.md`, cached 2026-10-06):

| Change | Haiku 5.5 | Sonnet 5.5 | Opus 5.5 | DRISHTA code affected |
|---|---|---|---|---|
| `temperature` other than the default | **error** (`temperature` must be 1 or omitted) | **error** | **error** | 14 call sites (0, 0.2, 0.3) |
| Thinking | on by default; `{"type": "disabled"}` allowed at effort low / medium / high | on by default; `disabled` is an **error**; `{"type": "between_tools"}` turns it off at effort ≤ high | **always on**; effort is the only control | 25 sites read only `content[0]` |
| Thinking counts toward `max_tokens` | yes | yes | yes | limits of 64–700 tokens |
| Tokenizer | ~30% more tokens than Haiku 4.5 | re-measure | same as Opus 4.8 | the same limits, plus cost estimates |
| Default effort | `medium` | `high` | `medium` | none set today |
| Assistant prefill | error | error | error | none found (checked 2026-10-22) |
| Refusal (`stop_reason: "refusal"`) | possible; no server-side fallback | possible | possible | never checked today |

Losing `temperature=0` matters most for the score role: the same headlines could get a slightly different score on a
second call. Two things limit that. The per-ticker, per-UTC-day cache (`sentiment_llm_cache`) already makes the app
and every cron lane use one score per ticker per day. Structured outputs (`output_config.format`) can fix the JSON
shape. The remaining run-to-run variation must be **measured** before switching (Phase 3).

## 4. Target models and cost

| Role | Today | Proposed | Per-token change | Request settings |
|---|---|---|---|---|
| score, filter | Haiku 4.5 | **Haiku 5.5** | input $1 → $0.10, output $5 → $0.50 | thinking `disabled`, effort `low`, structured JSON |
| fast | Haiku 4.5 | **Haiku 5.5** | same | effort `low`, thinking adaptive or disabled (decision D-4) |
| deep | Sonnet 4.6 | **Sonnet 5.5** | $3/$15 → $2/$10 | effort `low`–`medium` |
| extract | Sonnet 4.6 / Haiku 4.5 / Opus 4.8 | **Sonnet 5.5** (trigger extraction: Haiku 5.5) | as above | structured JSON |
| broker ticker resolution | Opus 4.8 | **Opus 5.5** (or Sonnet 5.5, decision D-5) | $5/$25 → $4/$20 | effort `low` |
| Investigator | Sonnet 4.6 / Opus 5 | add Sonnet 5.5 / Opus 5.5 **only after** `scripts/investigator_eval.py` passes for each | | unchanged gate |

**The real saving is not the per-token ratio.** Haiku 5.5's tokenizer uses about 30% more tokens, and thinking adds
output tokens unless it's turned off. Haiku is the large majority of calls (news sentiment runs once per ticker per
day across every scanned name), so most of the bill should fall by several times, but that has to be **measured**.
Before Phase 2: export the last 30 days of usage by model from the Anthropic console as the baseline; repeat 2 weeks
after each switch.

## 5. Design

### 5.1 Roles, not model IDs

Each call site names a role from section 2: `score`, `filter`, `extract`, `extract_strong` (broker ticker
resolution), `fast`, `deep`. The two user-picked menus keep their pickers, but both read one registry
(`ai_provider.AI_PROVIDERS`); AI Snapshot's inline copy is deleted.

### 5.2 One call helper

A new pure module (working name `stock_analyzer/llm.py`) with one entry point, roughly
`complete(role, system, user, max_tokens, json_schema=None) -> text | None`, plus `LAST_ERROR` (the same fail-open
convention as `ai_provider.call_llm`). It:
1. looks up the key once (`resolve_anthropic_key()`: env → `st.secrets[anthropic][api_key]` → flat secret, one order
   everywhere; the cron and the app share it);
2. resolves the role to a model (5.4);
3. builds the request from the model's **profile** (5.3): sends `temperature` only where the profile accepts it,
   sets thinking and effort, adds headroom to `max_tokens` for thinking and the tokenizer;
4. reads the reply **by block type**; reports `max_tokens` and `refusal` stop reasons as a visible error, not a
   blank;
5. strips the key from any error text.

All 25 of those call sites move onto it. The app's "works without a key" rule is unchanged: no key → `None` → the
existing fallback (VADER, "INERT" cron lanes, unavailable pages).

### 5.3 Model profiles

Code needs a small table because the API's rules differ by model, and the Models API doesn't report everything
(it reports thinking types, effort, vision and structured outputs, but **not** whether `temperature` is accepted, and
not prices):

| Profile | Models | temperature | Thinking when "off" is requested | Effort |
|---|---|---|---|---|
| `legacy-sampling` | `claude-haiku-4-5*`, `claude-sonnet-4-6` | accepted | omit `thinking` (off by default) | not sent |
| `opus-4x` | `claude-opus-4-8` | not sent | omit (off by default) | supported |
| `modern` (**the default for any model not in the table**) | 5.x, including Haiku / Sonnet / Opus 5.5 | **never sent** | Haiku 5.5: `disabled`; Sonnet 5.5: `between_tools`; Opus 5.5: none, lower effort instead | always sent |

**A model released next year should need no code change:** an unknown ID gets the `modern` profile, which follows the
direction every 2026 model has taken. Code changes only when a new model breaks that pattern. Optional: read the
Models API `capabilities` at start-up to confirm a model supports adaptive thinking or a given effort level.

### 5.4 Where the model choice lives

The model for each role is resolved in this order, first match wins:

1. **Environment variable** `DRISHTA_LLM_MODEL_<ROLE>` (e.g. `DRISHTA_LLM_MODEL_FAST`). An emergency override, for
   when the database setting is wrong and the app can't be reached to fix it. Needs a redeploy.
2. **⚙️ App Settings → "AI models"**, stored as one `reference_tables` row (`name = 'llm_models'`), payload
   `{role: {"model": "...", "effort": "..."}}`. Owner-only, no redeploy: the app picks it up within a few minutes and
   each cron run reads it fresh at start. `reference_table_history` already records who changed what and when, which
   gives every model change a dated record.
3. **Code default** in the registry module: the reviewed, known-good choice, used when nothing else is set or the
   setting can't be read.

**The score role is not editable in App Settings.** It changes the composite, so per Hard Rule #1's intent it stays
in reviewed code: a change is a commit with an Opus review and a dated regime note (Definition of Done #8). The new
registry module joins `_GATE_FILES`. The App Settings screen shows the score model read-only, with the reason.

**Two existing-code facts this design must handle:**
- `db.save_reference_table` always runs `reference_data.canonicalize`, which **upper-cases every value and expects
  lists of tickers**. Saving model IDs through it as-is would corrupt them. The save path needs a per-table
  canonicalizer (and `validate_payload` a branch for `llm_models`). `db.py` is a gate file, so this needs a review.
- App Settings' existing tables deliberately have **no code fallback** (a stale ticker list caused the 2026-07-14
  INTC incident). Here a code fallback is correct: the LLM is optional by principle, and the fallback is a reviewed,
  known-good model, not stale data.

**Validation on save:** a model ID is accepted only if (a) it is in the profile table or the owner confirms using the
`modern` profile, and (b) the Models API shows it as available to the current key. A mistyped ID is rejected when
saved, not discovered later as blank pages.

### 5.5 Record and observability

- **`sentiment_llm_cache.model`**: a new nullable column (owner-applied DDL), written by the score path, so every
  stored score names the model that produced it. Old rows stay `NULL` = before this change (Haiku 4.5).
- **🩺 System Trust**: a new check listing each role → model, whether it is available to the key (Models API), and
  each role's last error. "Not checked" is shown as unknown, never as green.
- Thesis reviews and Pre-Mortem records already store `model`; they keep doing so.

## 6. Phases

| Phase | What | Changes behaviour? | Review |
|---|---|---|---|
| **1** | `llm.py` helper, profiles, single key lookup; move all 26 call sites onto it **with today's models**. AI Snapshot reads `ai_provider`. A ratchet test fails on any `claude-` ID or `anthropic.Anthropic(` outside the helper. | No: for each call site, a test checks the request matches today's (model, max_tokens, temperature) | **Required** (touches `bundle_loader`, `cron_runner`; adds a gate file) |
| **2** | `llm_models` settings row, App Settings screen (read-only score row), save-path canonicalizer, System Trust check | No (defaults = today's models) | **Required** (`db.py`) |
| **3** | Switch `fast`, `deep`, `extract` and `filter` to the 5.5 models from App Settings; owner-run live check per role (like the key checks); watch errors in System Trust for a week; compare console usage | Narrative wording only; filter is suppress-only | Light (config change, no code) |
| **4** | Score role → Haiku 5.5: offline dry run on real headlines (old vs new model, run-to-run spread, how many composites cross `COMPOSITE_BUY` / `COMPOSITE_STRONG_BUY`), then a reviewed commit, the DDL column, a dated regime note | **Yes, the composite** | **Required** + planner |
| **5** | Investigator: run the eval for Sonnet 5.5 / Opus 5.5; add the ones that pass to `EVAL_PASSED_MODELS` | Adds menu choices | Light |

Phases 1–2 can be written and tested while Railway is paused. They can't be checked on the live site until it's back
(Hard Rule #3).

## 7. Decisions for the owner

- **D-1 — Where model choices live.** Lead recommendation: App Settings (database) with the score role pinned in
  code (5.4). Alternative: Railway environment variables only, which is simpler (no `db.py` change) but needs a
  redeploy of 8 services for each change and keeps no change history.
- **D-2 — Score role: switch at all?** Lead recommendation: yes, but last, after Phase 4's dry run. The saving on
  this one call is real, but it is the only change here that moves the composite.
- **D-3 — Deep role target.** Sonnet 5.5 (recommended, cheaper and newer) or Opus 5.5 ($4/$20, about 2× Sonnet) for
  the weekly thesis review and debrief.
- **D-4 — Thinking on the fast role.** Off (cheapest, closest to today) or adaptive at `low` effort (may improve
  narratives, costs more output tokens). Lead recommendation: off for `score` / `filter` / `extract`; adaptive `low`
  for `fast` / `deep`, decided from the Phase 3 live checks.
- **D-5 — Broker ticker resolution.** Opus 5.5 (closest to today) or Sonnet 5.5 (half the price). It affects which
  ticker a trade is imported under, so lead recommendation: Opus 5.5.
- **D-6 — Other providers.** OpenAI / Gemini / Groq stay as options in the Investigator and AI Snapshot only.
  Recommendation: leave them as they are; this plan is about the Anthropic calls.

## 8. Risks

| Risk | How the design handles it |
|---|---|
| A new model returns a blank on some route (thinking ate `max_tokens`, refusal) | The helper reads by block type, adds headroom and reports the stop reason; the System Trust check shows the last error per role |
| A mistyped model in App Settings | Validation on save against the Models API; code default if the row can't be read |
| The score changes without anyone noticing | Score role pinned in a gated file; DDL `model` column; dated regime note |
| Phase 1 "behaviour-neutral" quietly isn't | Per-call-site request equality tests against today's values |
| Cost goes up, not down (thinking tokens) | Effort set explicitly per role; console usage compared before and after each phase |
| A model is retired | It shows as unavailable in System Trust; change it in App Settings, no deploy |

## 9. Out of scope

Prompt rewrites; streaming; the Batch API and prompt caching (later cost options, worth a separate look once the
usage baseline exists); the non-Anthropic providers' own model lists; Claude Code's `.claude/agents` model pins
(they control the development agents, not the app).

## 10. Planner review (Opus 5.5, 2026-10-22): PROCEED WITH CHANGES

The reviewer checked section 2 against the code and confirmed the 26 call sites (none missing). It corrected two
counts, now fixed above: 14 `temperature` sites, not 10 (the lead's count came from a search whose output was capped
at 10 lines), and 5 key-lookup orders, not 4. The lead re-verified both and the Brief news flow below.

**Two roles were misclassified. Both decide what the user sees, so both should be pinned in reviewed code like
`score`. This narrows D-1 (App Settings stays, for fewer roles) and needs owner OK:**
- **filter.** `rescore_brief_news` output → `_brief_held_news` (`app.py` ~5092) → `build_daily_briefing(news_items=…)`,
  which feeds Act Today, Review, Grow Today's add checks and G-30 rows, and the Rebalancer's news flags. Suppress-only
  means a too-generous model *removes* protective cards and *releases* held adds: the gate-loosening direction.
  `rescore_news_items_llm`'s `_sidebar_news` also feeds 📡 News Intelligence and the Rebalancer fallback. Switch it in
  Phase 4 with the score role, with a dry run counting how many cards and G-30 rows change.
- **Pre-Mortem trigger extraction** gets its own pinned role (`extract_trigger`). It runs inside the BUY handler
  (`app.py` ~31515) and is saved to `trades` without the owner confirming it. It drives the Act Today Pre-Mortem cards
  and the permanent R-Multiple declared stop, and it is never re-extracted.

**Other required changes (blocking):**
1. Pinned roles **ignore the `DRISHTA_LLM_MODEL_<ROLE>` override** too, or one Railway variable gives a process an
   unreviewed score model.
2. The helper returns a **result object** (text, stop_reason, error, model, usage, truncated), not text or `None` plus a
   module global (a global is shared across threads and sessions, and can't see the cron). Rules: `refusal` → never any
   text; `max_tokens` → no result for score / filter / extract roles; narrative roles keep today's behaviour of using
   cut-off text, flagged `truncated` (debate rounds rely on this today); any unknown stop reason → error for JSON roles.
3. **Phase 1 equality tests cover every argument**, of both `anthropic.Anthropic(...)` and `messages.create`, per site:
   timeout and where it's set (the news sites use a client-level 8-second timeout with `max_retries=0`;
   premarket_stance and AI Snapshot set none), retries, system, messages, whether `temperature` is present, and that
   no thinking / effort / `output_config` / `max_tokens` headroom is sent on legacy profiles. AI Snapshot keeps its own
   model menu in Phase 1 (pointing it at `ai_provider` would add Opus 5 to its menu, a visible change).
4. **System Trust error reporting is honest:** either the cron saves per-role errors and counts (e.g. in its
   heartbeat), or roles that run only in the cron show "unknown from here". Never green because this process saw no
   error.
5. **The score model switches by `score_date`, not by deploy:** a dated schedule in reviewed code (e.g.
   `[(effective_date, model)]`), so every process switches at the same UTC-day boundary and the regime note has an
   exact date. Apply and confirm the `model` DDL **before** any code reads or writes that column, since PostgREST
   rejects the whole upsert or select otherwise. On read, a cache row whose model doesn't match the schedule is a miss.
6. **Key resolver:** accepts an explicit `api_key` (AI Snapshot's typed key, the Investigator's chosen key); has no
   Streamlit import (a secrets getter is passed in, like `ai_provider`); survives the cron, where there is no
   `secrets.toml` and `st.secrets` raises.
7. **Request shapes come from the Models API, stored at save time.** "Unknown model → modern profile" is not one
   behaviour ("off" is `disabled` on Haiku 5.5, `between_tools` on Sonnet 5.5, effort-only on Opus 5.5). So at save time
   the request shape is read from the Models API `capabilities` and stored with the setting. If the API can't be
   reached, the save is refused unless the model is in the code table. The stored row is re-validated at runtime, since
   rows have been edited directly in SQL before, with a per-role fallback to the code default and a System Trust
   warning. No guessed default for pinned roles.

**Suggestions (non-blocking), adopted unless the owner objects:** raise the SDK floor (`requirements.txt`
`anthropic>=0.40.0`; the venv has 0.121.0); split a pure registry and request builder (the gate file) from a thin
I/O layer; in the Phase 4 dry run also measure the 8-second / no-retry failure rate, incomplete batch arrays (missing
indexes keep VADER but the row is saved as an LLM row, `news_intelligence.py` ~558-587) and `True` accepted as 1.0
(~564); check that structured outputs accept a top-level array; record `model` on the persisted debate,
structural-scan, regime, catalyst and `analyst_coverage` rows; add an owner-only "Test role" button in App Settings
that shows the stop reason and usage before saving; record usage per role; make the ratchet test match string
literals only, allowlisting `investigator.EVAL_PASSED_MODELS`; coordinate the System Trust check number with
`docs/plans/app-trust-verification.md` (which proposes ⑧); same-commit docs (CLAUDE.md `_GATE_FILES` list,
requirements.md F-ID, architecture.md constants, User Guide). Pre-existing, noted for later:
`broker_screenshot._resolve_unknown_tickers` marks every non-empty LLM ticker "high" confidence (~280-285).

**Revised phases:** Phase 1 and 2 unchanged in scope, with the changes above. Phase 3 switches `fast`, `deep` and
`extract` (not `extract_trigger`) from App Settings. Phase 4 switches `score`, `filter` and `extract_trigger`, each
with a dry run and a reviewed commit.

## 11. Phase 1 build spec (lead, 2026-10-22)

Phase 1 changes **no** model and no request. It moves the calls onto one helper, proven by recorded requests. Five
commits:

| Chunk | What | Review |
|---|---|---|
| **P1-a** | `tests/test_llm_request_golden.py` + `tests/fixtures/llm_requests_golden.json`: records every `messages.create` in `stock_analyzer/` today (client arguments; model, `max_tokens`, `temperature` present or absent, timeout, system, messages), plus an AST guard so a new call without a snapshot fails. AI Snapshot (`app.py`) can't be imported and is not covered. | Not needed (tests only) |
| **P1-b** | `stock_analyzer/llm.py`, described below. Not called by anything yet. Added to `_GATE_FILES` (and to CLAUDE.md's list in the same commit). | **Required** |
| **P1-c** | Narrative and extraction modules call `llm.complete`; golden tests unchanged | Recommended |
| **P1-d** | `news_intelligence` (score, filter); key lookup in `bundle_loader` and `cron_runner` | **Required** |
| **P1-e** | `ai_provider`'s Claude branch and AI Snapshot use the helper (AI Snapshot keeps its own menu); ratchet test (string literals only, allowlisting `investigator.EVAL_PASSED_MODELS`) | Required if a gate file is touched |

### `stock_analyzer/llm.py` (P1-b)

Pure apart from the SDK call; no Streamlit import; no module-level mutable state.

- **Roles:** `fast`, `deep`, `extract`, `extract_strong`, `extract_trigger`, `filter`, `score`. `PINNED_ROLES =
  {score, filter, extract_trigger}`. `JSON_ROLES` = every role except `fast` and `deep`.
- **Code defaults** (equal to today's models, so Phase 1 changes nothing): fast, filter, score and extract_trigger →
  `claude-haiku-4-5-20251001`; deep and extract → `claude-sonnet-4-6`; extract_strong → `claude-opus-4-8`. Phase 1
  resolves role → code default only. An explicit `model=` argument wins (Investigator, AI Snapshot, tests). The env
  override and App Settings arrive in Phase 2, and pinned roles ignore both.
- **Profiles:** `legacy-sampling` (Haiku 4.5, Sonnet 4.6), `opus-4x` (Opus 4.8), `modern` (everything else).
  `build_request(profile, role, ...)` is a pure function:
  - Legacy profiles forward exactly what the caller passed. `temperature` only if given, and never thinking, effort,
    `output_config` or `max_tokens` headroom. This is the Phase 1 path.
  - `modern` drops `temperature` and sets effort `low`. Thinking is off for JSON roles: Haiku 5.5 `{"type":
    "disabled"}`; Sonnet 5.5 `{"type": "between_tools"}`; Opus 5.5 omits `thinking`. Narrative roles use adaptive
    thinking (omit `thinking`) with a named thinking-headroom constant added to `max_tokens`. Built and unit-tested
    now, used from Phase 3.
- **`complete(role, *, api_key, system, messages, max_tokens, model=None, temperature=None, timeout=None,
  client_kwargs=None) -> LLMResult`.** It constructs `anthropic.Anthropic(api_key=api_key, **client_kwargs)` and
  forwards `timeout` per request exactly as the caller passes it, so each site keeps its own timeout and retry
  settings. It never raises.
- **`LLMResult`** (frozen dataclass): `text`, `stop_reason`, `error`, `model`, `usage`, `truncated`. Rules:
  - `text` is the first `type == "text"` block's text. Any thinking block that comes first is skipped.
  - `refusal` → `text = None`, with an error naming the category.
  - `max_tokens` → narrative roles keep the text, with `truncated = True` (today's behaviour). JSON roles get
    `text = None`. This one change is deliberate: today a cut-off JSON reply reaches the parser, which almost always
    fails on it.
  - Any other unknown stop reason is an error for JSON roles.
  - Exceptions become `error`, with the key stripped from the text.
- **`resolve_anthropic_key(secrets_getter=None, environ=os.environ) -> str`:** env `ANTHROPIC_API_KEY`, then
  `[anthropic] api_key`, then a flat `ANTHROPIC_API_KEY` secret. The getter is passed in and any exception from it
  (no `secrets.toml` in the cron) counts as "not set". Used by callers from P1-d onward.
- **Tests:** builder per profile and role (no temperature on `modern`; the right "off" form per family; Haiku 5.5
  `disabled` only with effort low / medium / high); text found after a leading thinking block; refusal with text →
  `None`; `max_tokens` behaviour per role kind; key resolver with a raising getter; an explicit `model=` beats the
  role default; no module-level state (two concurrent results don't interfere).

## 12. Phase 1 progress

- **P1-a** (`8e12011`): golden snapshot of every `messages.create` request in `stock_analyzer/`.
- **P1-b** (`74234dc`): `stock_analyzer/llm.py`, in `_GATE_FILES`. Opus review FIX-FIRST/2, then SHIP.
- **P1-c** (2026-10-22): 21 call sites in 17 modules call `llm.complete`; golden fixture unchanged. Built by
  `implementer` (Sonnet 5.5); Opus review SHIP, 0 blocking. Roles: `extract` (analyst and earnings extraction, the
  debate judge), `extract_strong` (broker ticker lookup), `extract_trigger` (Pre-Mortem trigger), `deep` (thesis x3,
  weekly debrief, monthly report), `fast` (the rest, including the four debate rounds). Every site still passes its own
  `model=`, so the role decides only how the reply is read. Deliberate changes, all on unusual replies: a JSON-role
  reply cut off at `max_tokens` fails before parsing; a refusal fails everywhere; a reply with **no text block** now
  returns the failure value. Before, the thesis review and earnings update parsed `""` into the parser's default
  WEAKENING verdict, which the weekly cron saved, and the monthly report saved empty sections.

- **P1-d** (2026-10-22): `news_intelligence`'s three calls use `llm.complete` (`score` for `rescore_headlines_llm`,
  `filter` for the other two; pinned, so no `model=`; the client keeps `max_retries=0` and the 8-second
  `anthropic.Timeout` via `client_kwargs`). Golden fixture unchanged. Built by `implementer` (Sonnet 5.5); Opus review
  SHIP, 0 blocking. Key lookups:
  - **The three cron lanes** call `llm.resolve_anthropic_key()`: env only, the same as before.
  - **`bundle_loader`** calls it with `_anthropic_section_secret`. **Deliberately narrower than section 11's resolver
    order:** env, then `[anthropic] api_key`, and **never the flat `ANTHROPIC_API_KEY` secret.** `bundle_loader` never
    read the flat secret, and reading it would switch on LLM news scoring (which moves the composite) on a deploy
    whose secrets carry only the flat key, e.g. the Streamlit Cloud fallback, whose secret shape is unknown. A test pins
    the call site to this getter. Widening it is a separate, reviewed decision.
  - **Railway check (owner, 2026-10-22):** one `ANTHROPIC_API_KEY` variable on the web service; `railway_start.sh`
    writes `[anthropic] api_key` from it at every boot, so env and secrets always match there.
  - **Cut-off-reply counting on the score role is deferred to Phase 2** (section 10 item 4). The reviewer confirmed
    that every path into `rescore_headlines_llm` is capped at 10 headlines (`sentiment.py` `news_items[:10]` and
    `NEWS_KEEP_PER_TICKER`), about 150 tokens against a 512 cap, and a cut-off reply already fell back to VADER.

**Carried forward from the P1-c review:**
- **P1-e:** pin each site's role in a test. The golden recorder should also record the role, or an AST test should map
  site → role. Changing the Pre-Mortem trigger, analyst extraction or broker lookup to `fast` currently fails no test,
  and from Phase 3 the role picks the model.
- **P1-e (or earlier, in `llm.py`):** an **empty-string or whitespace-only** text block still counts as a reply
  (`LLMResult.ok`), so the thesis review would still save a WEAKENING verdict with an empty summary for it (unchanged
  from before P1-c). Decide whether `parse_response` adopts ai_provider's stricter "empty or whitespace = no reply"
  rule for every role. `llm.py` is a gate file, so this needs review.
- **Phase 3:** these sites ask for JSON but are mapped to `fast` and would get narrative treatment (adaptive thinking,
  extra headroom, cut-off text kept): `portfolio_qa.parse_question`, `premortem_advisor.generate_case_against`,
  `thesis_red_team`, `missed_opportunity`, `thesis_cluster`, `catalyst_stress`, `regime_stress`. Decide before
  switching `fast` to a 5.5 model.
- **Pre-existing, noted:** the monthly report cron lane logs "skip" and stays green when `generate_report` returns
  `None` (`cron_runner.py` ~2819). More failure kinds now reach that path. The weekly debrief lane already goes red in
  the same case.

**Carried forward from the P1-d review:**
- **P1-e:** `app.py` ~24724, the sidebar's filter-role call, still reads `st.secrets` directly, and its 512-token cap is
  reachable with about 30+ items (display-only, suppress-only, pre-existing).
- **Cosmetic:** `bundle_loader.py` ~345 comment says "env first (Railway cron lanes)"; the Railway web service sets
  the variable too. Fix in the next reviewed `bundle_loader` commit.

- **P1-e** (2026-10-22): ai_provider's Claude branch (`deep`, user-picked model, stricter empty-text rule kept) and
  AI Snapshot's (`fast`, its own menu kept) call `llm.complete`. Every `model=` default and `portfolio_qa._MODEL` is
  gone: `None` resolves to the role default (equal to the old literal); saved/returned model fields use `r.model`;
  `run_debate` resolves once so the judge stays on Haiku. `_pms_model` and the broker import resolve through roles.
  The golden fixture gained one entry (Investigator on `claude-opus-5`); every other entry is unchanged. Lead fix:
  `LLMResult.status_code`, so AI Snapshot's 529/429/401/403 hints survive. New guards: `tests/test_llm_roles.py` (role
  per site, plus the debate call sites) and `tests/test_llm_ratchet.py` (no `claude-…` ids outside `llm.py` and the
  three menus; no Anthropic client or `messages.create` outside `llm.py`; `llm` import form). Built by `implementer`
  (Sonnet 5.5); Opus review SHIP, 0 blocking.

**Carried forward from the P1-e review (and still open from earlier):**
- **Next reviewed `llm.py` change:** should `parse_response` treat empty or whitespace-only text as no reply for every
  role? Today a blank text block counts as a reply, so the thesis review could still save a WEAKENING verdict with an
  empty summary.
- **Next reviewed `ai_provider` change:** a refusal gets the "likely truncated by max_tokens" message; give it its own
  wording plus a test. Also: an empty first text block followed by a real one now returns None (the old loop took the
  first non-empty block). Rare.
- **Cosmetic:** `portfolio_qa.py` ~38 has a run of blank lines where `_MODEL` was.
- **Phase 3:** add the Investigator's plan stage (JSON, on `deep`) to the list of JSON sites on narrative roles.

- **P1-f** (2026-10-22, owner-approved): app.py's 16 Anthropic-specific key reads go through three helpers
  (`_anthropic_secret`, `_anthropic_key`, `_anthropic_key_section_only`). 13 narrative/extraction reads use the full
  order (env → `[anthropic] api_key` → flat secret). Before, 11 read only the section and 2 read section → flat → env.
  The Home brief news filter, the sidebar news filter and the Pre-Mortem trigger at BUY keep **exactly** their old read:
  `[anthropic] api_key` only, **no env**, no flat secret. Two reasons: widening the filter reads could switch the
  filter on, and the filter removes protective cards; the trigger is a pinned role saved as the declared stop. A missing
  secrets file now counts as "no key" instead of raising. Guard: `tests/test_app_anthropic_key_reads.py`. Built by
  `implementer` (Sonnet 5.5); Opus review SHIP, 0 blocking (6/6 mutations caught). The multi-provider pickers (AI
  Snapshot, the Investigator's provider config) still read `secrets_path` / `env_var` themselves, deliberately.

**Notes from the P1-f review:**
- **Not identical to `bundle_loader`:** `bundle_loader` reads env first, then the section, never the flat secret. The
  app's two filter reads read the section only, never env. On a deploy with only the env var (e.g. Streamlit Cloud,
  which exports a root-level secret as env), LLM sentiment scoring turns on while the app's news filter stays off. That
  gap predates P1-f. Don't "align" either side without a reviewed decision.
- **The Pre-Mortem trigger:** keeping it section-only is "no behaviour change". But widening it would *add* protective
  monitoring rather than remove cards. On an env-only deploy the BUY flow shows the AI case-against (full order) yet
  saves no declared stop. Revisit with the Phase 4 pinned-role switch.
- **Cosmetic:** the helpers sit inside app.py's import block (~414-438); move them after it in a later app.py edit.

## 13. Phase 2 design (lead, 2026-10-25)

**Owner's goal (2026-10-25):** when a faster or cheaper model ships, moving a role onto it is a settings change, not
a code change. The owner chose Phase 2 for that reason, ahead of the section-1 condition (the 30-day console usage
export). That export is still wanted as the cost baseline for Phase 3. Phase 2 itself changes no model: every
default stays equal to today's.

**Owner decisions (2026-10-25):**
- **D2-1:** `extract_strong` (broker ticker resolution) stays code-only. It's neither pinned nor editable in App
  Settings until it's checked that the import preview lets the owner catch a wrong ticker.
- **D2-2:** for Sonnet 5.5 and Opus 5.5 requests, turn on the API's server-side refusal fallback (beta `fallbacks`).
  Haiku 5.5 has none (a `fallbacks` list is a 400 there; `"default"` is a no-op).
- **D2-3:** usage per role is tracked in process only (System Trust). Cost comes from the console export. No new
  table.
- **D2-4:** planner review before any build.

### 13.1 Facts found while designing (2026-10-25, verified at HEAD `47faf75`)

1. **JSON is decided by role, and 8 JSON-reading sites are on narrative roles.** `llm.parse_response` and
   `llm.build_request` treat `fast` / `deep` as narrative (cut-off text kept, adaptive thinking plus headroom on
   `modern`). These sites parse JSON but are on `fast`: `portfolio_qa.parse_question`,
   `premortem_advisor.generate_case_against`, `thesis_red_team`, `missed_opportunity`, `thesis_cluster`,
   `catalyst_stress`, `regime_stress`. The Investigator plan stage is on `deep` (section 12). Making `fast` / `deep`
   editable without fixing this would let one App Settings change give those sites the narrative treatment.
   **Phase 2 has to fix this before the roles become editable.**
2. **The Models API doesn't say how to turn thinking off.** `client.models.retrieve(id).capabilities` reports
   `thinking.types.{adaptive,enabled}`, `effort.{low..max}`, `structured_outputs` and `image_input`, plus
   `max_input_tokens` / `max_tokens`. It doesn't report the "thinking off" form (`disabled` on Haiku 5.5,
   `between_tools` on Sonnet 5.5, none on Opus 5.5), whether `temperature` is accepted, or prices.
3. **API version `2026-10-21` rejects `temperature` / `top_p` / `top_k` on every model, even at default values.**
   Python SDK 2.0.0 sends it by default. `requirements.txt` pins `anthropic>=0.40.0,<1.0` (venv 0.121.0), so the app
   still sends `2023-06-01`: nothing is broken today. But the legacy profile forwards `temperature` from 14 sites, so
   **the SDK can't be upgraded past `<1.0` while any role runs on a legacy-profile model.** Phase 3 lifts this for the
   editable roles and Phase 4 for the pinned ones.
4. **No new table.** The setting is one `reference_tables` row (`name = 'llm_models'`), and `reference_table_history`
   gives the dated audit trail. But `db.save_reference_table` always runs `reference_data.canonicalize`, which
   upper-cases values and expects `{bucket: [tickers]}`. Model IDs saved through it as-is would be corrupted. It needs a
   canonicalizer per table (`db.py` is a gate file).
5. **System Trust ⑧ is reserved** for the cross-page consistency check (`docs/plans/app-trust-verification.md` item 3).
   The existing "🤖 Portfolio Investigator — AI provider" section (app.py, System Trust page) becomes "🤖 AI models".
6. **The `extract` role reaches decisions.** `analyst_intel.extract_report` feeds `analyst_coverage`, which since
   F-311 is the Valuation price-target fallback, so it reaches the composite. The owner confirms an editable preview
   before saving. It stays editable (owner decision, section 10); the review should weigh this.

### 13.2 Design

**A. JSON is a property of the call, not the role (`llm.py`).** `complete(..., expects_json: bool | None = None)`.
`None` keeps today's role-derived value (so nothing changes until a site opts in). The 8 sites in 13.1 #1 pass
`expects_json=True`. `parse_response` and `build_request` read the per-call value. A test pins `expects_json=True` at
each of the 8 sites (extend `tests/test_llm_roles.py`). In the same change, adopt ai_provider's rule that empty or
whitespace-only text is no reply, for every role (open since P1-c).

**B. Model resolution order (`llm.py`, pure).** `resolve_model(role, model=None, *, setting=None, env=None)`:
1. pinned roles (`score`, `filter`, `extract_trigger`) and `extract_strong` (D2-1) → `CODE_DEFAULTS`, ignoring env
   and the setting (an explicit `model=` that differs still raises for pinned roles, as today);
2. an explicit non-empty `model=` (Investigator, AI Snapshot, tests);
3. env `DRISHTA_LLM_MODEL_<ROLE>`;
4. the validated App Settings entry for the role;
5. `CODE_DEFAULTS`.

It returns the model **and its source** (`code` / `setting` / `env` / `explicit`) so the UI and System Trust can show
where it came from. `EDITABLE_ROLES = {fast, deep, extract}`.

**C. Request shape for a model the code doesn't know (`llm.py`, pure).** Today an unknown ID gets `modern`, which
guesses the thinking-off form from a substring (`"haiku"` / `"sonnet"`). Replace that with two profiles:
- **`known-modern`:** the code table of families whose thinking-off form is known (Haiku 5.5 `disabled`, Sonnet 5.5
  `between_tools`, Opus 5.5 none). Today's `modern` rules apply, keyed by an exact ID, not a substring.
- **`generic`** (any other ID): no sampling parameters; **no `thinking` field** (the model's own default, adaptive on
  every 5.x model); `output_config.effort` only when the stored capabilities list that level (otherwise left out);
  thinking headroom on `max_tokens` for every role, because thinking may be on even for JSON roles. It never sends a
  field that only one family accepts.

So a new model works with no code change. Adding its row to the known table is an optional saving (thinking off for
JSON roles), not a requirement. **Capabilities come from the stored setting** (E below), never a live Models API call
on the request path.

**D. Refusal fallback (D2-2).** For known Sonnet 5.5 / Opus 5.5 requests: `client.beta.messages.create(...,
betas=["server-side-fallback-2026-07-01"], fallbacks="default")`. Not for Haiku 5.5, legacy models, `generic`, or the
Batches API.
- **Limit:** on Sonnet 5.5 it retries only `cyber` / `frontier_llm` declines (onto Sonnet 5), not `general_harms`,
  `bio` or `reasoning_extraction`. A `between_tools` request that falls back runs on Sonnet 5 with thinking
  `disabled`.
- **`LLMResult.model`** records `response.model` (the model that actually served the reply). New field
  `LLMResult.fell_back` (a `fallback` content block, or a `fallback_message` entry in `usage.iterations`).
- **The record:** persisted `model` fields (thesis reviews) record the serving model.

**E. Settings row and validation (`llm_settings.py`, new; `db.py`).**
- **Payload:** `{"version": 1, "roles": {role: {"model": str, "effort": "low"|"medium"|"high"|null,
  "capabilities": {...snapshot...}, "checked_at": ISO}}}`. Only `EDITABLE_ROLES` keys are allowed.
- **`db.save_reference_table`:** dispatches canonicalize and validate by `name`. `llm_models` gets its own
  canonicalizer (sort keys, strip, never change case) and a `validate_payload` branch. Existing tables are
  byte-for-byte unchanged (a test hashes a fixture payload before and after).
- **On save (app, owner-only):** `client.models.retrieve(id)` must succeed with the current key. Its `capabilities`
  are stored in the row. The chosen effort must be one the model lists, or none. If the Models API can't be reached,
  the save is refused unless the ID is in the known table.
- **At runtime:** each read re-validates the row (shape, roles, a model string with a `claude-` prefix, effort valid
  against the stored capabilities). Rows have been edited in SQL before. A role that fails validation falls back to
  `CODE_DEFAULTS` and records a warning for System Trust.
- **Reading it:**
  - The app uses `st.cache_data(ttl=300)` around a pure loader, and an App Settings save clears the cache.
  - Each cron lane reads it once at start.
  - The read is `db.load_reference_table('llm_models')`. `None` (the database is offline) and "no row" both mean
    code defaults, which is correct here. Section 5.4 explains why this table, unlike the ticker tables, has a code
    fallback.
- **`llm_settings` has no Streamlit import.** The app wraps the loader. It passes `setting` / `env` into `complete`
  through a thin `llm_settings.complete_for(role, **kw)`, or call sites keep calling `llm.complete` and it asks a
  resolver hook. **Open for the planner:** which of the two (a hook is module state, which the "no module-level
  mutable state in `llm.py`" rule forbids).

**F. App Settings "🤖 AI models" section (app.py, render only; decisions in `llm_settings`).**
- **One row per role:** the role, what it does, the current model and its source, and the effort.
- **Editable roles:** a model picker (the Models API `list()`, the IDs this key can use, plus free text) and an effort
  picker limited to the levels the model lists.
- **"Test role":** one tiny real call through `complete` with the candidate model. It shows the stop reason, input /
  output tokens, response time and an approximate cost (from a small code price table; a model not in the table shows
  "price unknown"). Then **Save** (history row) and **Reset to code default** (deletes the role's key).
- **Pinned roles and `extract_strong`:** shown read-only with the reason.
- **The page's warning text** ("no gate, threshold, scoring weight") stays true. Its wording adds that model choice
  for the roles that move decisions is not here.

**G. System Trust "🤖 AI models" (app.py, replaces the Investigator AI-provider section).**
- **Per role:** the model, its source, whether the key can use it (one cached `models.list()` per session; "not
  checked" shows as unknown, never green), any runtime validation warning, and calls / errors / last error / tokens
  **seen by this process** (D2-3).
- **Cron-only roles** (`deep` in the weekly lanes, `score` in every lane) show "unknown from here". The cron reporting
  per-role errors in its heartbeat `detail` (200 chars) is optional (see 13.4). *(Built 2026-10-25 as a caption: cron
  lanes aren't counted here, and each cron run logs the editable roles' models in its "llm: ..." line.)*
- **Counters live in `st.session_state`,** never in `llm.py`. *(Superseded at build, 2026-10-25: they live in a
  process-level `stock_analyzer/llm_usage.py`, because D2-3 is "seen by this process" and a session_state counter
  sees one browser session and resets on refresh. Still never in `llm.py`; the P2-d review agreed.)*

### 13.3 Chunks

| Chunk | What | Review |
|---|---|---|
| **P2-a** | `llm.py`: `expects_json` (A) + the 8 sites + the empty-text rule; `resolve_model` order with source (B), with no setting wired yet; `known-modern` / `generic` profiles (C); fallback request + `fell_back` (D). Golden fixture unchanged (every default is still legacy). | Required |
| **P2-b** | `llm_settings.py` (payload validation, runtime loader, save-time Models API check, price table) + `db.save_reference_table` / `reference_data` per-table dispatch + tests; wired into `complete` resolution. Behaviour-neutral until a row exists. | Required (`db.py`) |
| **P2-c** | App Settings section (F) | Required (new owner surface feeding a decision input) |
| **P2-d** | System Trust section (G) | Light |
| **P2-e** | `docs/requirements.md` F-ID, `docs/architecture.md`, User Guide, `_GATE_FILES` + `docs/review-policy.md` line for `llm_settings.py` | Not needed |

After P2-e: Phase 3 is the owner switching `fast` → Haiku 5.5, `deep` / `extract` → Sonnet 5.5 in App Settings, one
role at a time, Test role first.

### 13.4 Open questions for the planner

1. How `complete` gets the setting without module state in `llm.py` (E, last bullet).
2. Should the cron report per-role errors (heartbeat `detail`, or one heartbeat `lane = 'llm'`), or is "unknown from
   here" enough for `deep` until Phase 4?
3. Should a saved `extract` change carry a regime note, since it reaches Valuation (13.1 #6)? Or is the
   `reference_table_history` row enough?
4. Is the `generic` profile's "thinking on for JSON roles + headroom" safe for the `extract` role's 8000-token limit
   (`ANALYST_EXTRACT_MAX_TOKENS`) and its non-streaming timeout? SDK guidance: non-streaming beyond ~16k `max_tokens`
   risks HTTP timeouts.
5. Anything in the Phase 1 golden or ratchet tests that the per-call `expects_json` flag or the beta-client path would
   weaken.

## 14. Planner review of section 13 (Opus 5.5, 2026-10-25): PROCEED WITH CHANGES

The lead re-checked B1 (`app.py:8258`, `debate_agent.py:462`), B8 (`thesis_advisor._parse_response` defaults to
`WEAKENING`) and B10 (the Investigator picker is in the System Trust section) against the code.

**Corrections to 13.1:**
- **#1:** 7 of the 8 JSON sites are confirmed on `fast`. The Investigator plan stage can't be reached by a setting:
  it always passes an explicit user-picked model, and its `ai_provider` site also serves the report stage. It is out
  of P2-a.
- **Two `deep` sites are missing from #1:** `thesis_advisor.review_thesis` and `generate_earnings_thesis_update`. They
  parse a trailing `Verdict:` line, so a reply cut off at `max_tokens` is parsed as `WEAKENING`, and the weekly cron
  saves it.
- **#4:** `save_reference_table` doesn't call `validate_payload` today, so the dispatch is new behaviour and must fail
  closed. `load_reference_table` returns `None` for both "offline" and "no row".
- **#6:** `extract` also feeds `earnings_intel.extract_playbook` → `earnings_context` → `earnings_advisor`. Both
  `extract` paths go through an owner-confirmed preview.

**Answers to 13.4:**
1. **How `complete` gets the setting:**
   - `llm_settings` owns a process-level immutable snapshot: lock-protected, TTL-based, with `invalidate()` called on
     save.
   - `llm.complete` gains a `setting=` seam and consults the provider (lazy import) only for `EDITABLE_ROLES` with no
     explicit `model`, so pinned roles never trigger a DB read.
   - No `complete_for` wrapper (it would escape the AST guards) and no `st.cache_data`.
   - The Models API helpers and the known-model and price tables live in `llm.py`; the ratchet allowlist is not
     widened.
2. **Cron reporting:** no new heartbeat lane. Each lane logs the resolved model and its source; an LLM failure puts
   the role, model and error into the lane's failure detail; the monthly lane goes red when `generate_report` returns
   `None` while it has data.
3. **`extract`:** no regime note. Both of its paths are preview-gated and `reference_table_history` dates the change.
   Each preview caption shows "extracted by <served model>".
4. **`generic` on `extract`:** fails visibly rather than silently. A timeout is shown and nothing is saved. Mitigate
   with effort `low` and a clamp to `capabilities.max_tokens`.
5. **The Phase 1 guards:** the AST pin is the only guard for `expects_json`. The golden fake client has no `.beta`,
   so the fallback needs its own unit test. `resolve_model` keeps returning a string.

**Blocking changes, and the owner's decisions on them (2026-10-25):**

| # | Change | Owner |
|---|---|---|
| B1 | Premarket stance (`app.py:8258`) and `debate_agent.py:462` resolve the `fast` model early and pass it as an explicit `model=`, which bypasses the setting. Add a setting-aware `llm.resolved(role)` for both. An AST ratchet limits `resolve_model(` to `llm.py` / `llm_settings.py`. | Accepted (defect fix) |
| B2 | `expects_json` may only add JSON handling: `json_mode = role in JSON_ROLES or expects_json is True`; `False` on a JSON role raises. An AST pin covers each site. | Accepted (defect fix) |
| B3 | Editable roles' effort is limited to `{low, medium, high}` ∩ the model's capabilities, because the thinking-off forms are a 400 above `high`. | **Accepted** |
| B4a | A row whose payload doesn't match its `payload_hash` (edited in SQL) is ignored: code defaults plus a System Trust warning. | **Accepted 2026-10-25** |
| B4b | The monthly report lane goes red on `None` with data. | Accepted (defect fix) |
| B5 | The snapshot state is `ok` / `no_row` / `unreadable` / `invalid`; `unreadable` is not cached for the full TTL. | Accepted (defect fix) |
| B6 | "Test role" sends the production request (`setting=`, not `model=`) with a realistically sized prompt per role, and shows latency against the site's timeout. | Accepted |
| B7 | The 13.4 #1 answer is folded into the spec. | Accepted |
| B8 | Add `review_thesis` and `generate_earnings_thesis_update` to the opt-in, so a cut-off reply fails instead of saving `WEAKENING`. | **Accepted 2026-10-25** |
| B9 | `llm_settings.py`'s `_GATE_FILES` entry and `docs/review-policy.md` line land in P2-b, the commit that creates it. | Accepted (CLAUDE.md rule) |
| B10 | Keep the Investigator picker (it writes `_inv_provider` / `_inv_model` and the key store the Investigator reads); add the AI-models table beside it. | Accepted (defect fix) |
| opt | Retry once on the code default when a setting's model returns 404. | Not selected |

**Non-blocking, adopted unless the owner objects:**
- **N3:** `LLMResult.model` is the model that served the reply, plus a `requested_model` field. An alias may come back
  as a dated ID; note that in the commit.
- **N4:** unit-test the beta path with a fake `.beta`.
- **N5:** raise the floor to `anthropic>=0.121.0` before Phase 3.
- **N6:** known-modern is matched by `^claude-(haiku|sonnet|opus)-5-5(-\d{8})?$`.
- **N7:** `generic` applies `MODERN_TOKEN_FACTOR` and is clamped to `capabilities.max_tokens`.
- **N8:** the UI shows when env is the source, and that Save won't take effect then.
- **N9:** `checked_at` is left out of the hash.
- **N10:** the `fast` role's description mentions the debate label on Act Today.
- **N11:** drop `temperature` forwarding when the SDK reaches 2.0.
- **N12:** the TTL is an internal constant.
- **N13:** an autouse test fixture clears `DRISHTA_LLM_MODEL_*` and stubs the provider.

**Revised chunks:**

| Chunk | What | Review |
|---|---|---|
| **P2-a1** | Add-only `expects_json` at the 7 `fast` sites and the 2 thesis sites (B8), and the empty-text rule | Required |
| **P2-a2** | Resolver with source, `setting=` seam, known-modern and `generic` profiles with the effort cap, beta fallback with `fell_back`, Models API helpers in `llm.py`. Inert. | Required |
| **P2-b** | `llm_settings` (validation, state, TTL, `invalidate()`), per-table dispatch in `db.py` / `reference_data.py` with existing tables byte-identical, the B1 fixes, the monthly lane fix, `_GATE_FILES` and the review-policy line | Required |
| **P2-d** | System Trust "🤖 AI models" with the Investigator picker kept: observability before the write path | Required |
| **P2-c** | App Settings section with Test role (B6) and the effort cap; `requirements.md` F-ID in this commit | Required |
| **P2-e** | The remaining docs (on the lead: they carry policy) | Not needed |

## 15. Phase 2 progress

- **P2-a1** (2026-10-25): `llm.json_mode(role, expects_json)`. JSON handling is decided by the role, and a call can
  only add it (`expects_json=True`; `False` on a JSON role, or a non-bool, raises, which `complete` returns as an error
  result before building a client). `build_request`, `parse_response` and `complete` take the flag. The 7 `fast` JSON
  sites and the 2 thesis sites (B8) opt in, pinned exactly by `tests/test_llm_roles.py::test_expects_json_opt_in_sites`.
  Empty or whitespace-only text is no reply for every role (`parse_response` takes the first text block with real
  content; error `"no text in reply (empty text, ...)"`). No request changes: every default is still legacy and the
  golden fixture is unchanged. Live effect today: a cut-off reply at the 9 sites fails instead of being parsed (a
  cut-off thesis review is skipped, not saved as WEAKENING), and an empty reply fails everywhere (the debrief lane goes
  red instead of emailing an empty debrief; AI Snapshot keeps the previous brief). Built by `implementer` (Sonnet 5.5);
  Opus review SHIP, 0 blocking.

**Carried forward from the P2-a1 review (fold into P2-a2, which is reviewed anyway):**
- **Missed site:** `premarket_stance.generate_stance` (`fast`) parses a trailing `Stance:` line and falls back to
  "Neutral at open", so a cut-off reply shows a made-up stance on Home (session state only; not saved or emailed). Opt
  it in plus one pin row before Phase 3.
- **Unknown-role default:** `json_mode(role, None)` returns `role in JSON_ROLES`, so an unknown role gets narrative
  handling (it used to get JSON). Unreachable through `complete` (`resolve_model` raises first), but make it fail
  closed: `role not in NARRATIVE_ROLES`, and raise on `False` when `role not in NARRATIVE_ROLES`.
- **Pin gap:** the AST pin doesn't see a flag passed through `**kwargs`. Assert that no `llm.complete` call uses `**`.
- **Monthly lane:** an empty monthly reply now takes the quiet `return 0` skip instead of saving an empty report. B4b
  (P2-b) turns it red.
- **Before Phase 3, the B8 drop rate:** `review_thesis` / `generate_earnings_thesis_update` keep `max_tokens` 300, and a
  cut-off review is now dropped; a partial drop is only counted in the cron log. `_parse_response` strips the verdict
  line from `summary`, so fallback rows can't be told apart exactly. Heuristic, read-only:
  `select count(*) filter (where summary !~ '[.!?)"]\s*$'), count(*) from thesis_reviews where status = 'WEAKENING'
  and reviewed_at > now() - interval '90 days';`. A high share means the budget is too tight (raising it is its own
  constants change). The UI error "LLM offline or API key invalid" (app.py ~43687, ~43794) also shows for a cut-off
  review (cosmetic).
- **Cosmetic:** `portfolio_qa.narrate_answer`'s own empty-text branch can no longer be reached (harmless duplicate).

- **P2-a2** (2026-10-25), inert:
  - **Resolver:** `llm.resolve_model_with_source` returns (model, source) in the order explicit, then env
    `DRISHTA_LLM_MODEL_<ROLE>`, then `setting[role]` (a `RoleSetting`), then the code default, for `EDITABLE_ROLES` only.
    The pinned roles and `extract_strong` never read env or the setting. `resolve_model` still returns a str.
  - **Profiles:** `known-modern` matches `^claude-(haiku|sonnet|opus)-5-5(-\d{8})?$`. `generic` covers any other
    non-legacy id: no thinking field, no temperature, effort only when the capabilities list it, headroom on every role,
    clamped to the capabilities' `max_tokens`.
  - **Effort:** capped at `ALLOWED_EFFORTS` (B3).
  - **Refusal fallback:** `betas` plus `fallbacks="default"` through `client.beta.messages.create`, on known Sonnet / Opus
    5.5 only.
  - **`LLMResult`:** gains `requested_model`, `fell_back` and `model_source`, and `model` is now the model that served the
    reply (N3: a persisted `model` field may record a dated id where an alias was sent). Text before the last `fallback`
    block is discarded.
  - **New helpers:** the Models API helpers `normalize_capabilities`, `retrieve_model` and `list_model_ids`; the
    `PRICES_PER_MTOK` table (from `scripts/session_cost.py`) and `approx_cost_usd`; and the `complete(setting=...)` seam,
    which nothing passes yet.
  - **Folded in from §15:** the `premarket_stance` opt-in, the unknown role failing closed, and a test that no
    `llm.complete` call uses `**kwargs`.
  - **Tests:** a conftest autouse fixture clears `DRISHTA_LLM_MODEL_*` (N13).
  - Built by `implementer` (Sonnet 5.5); Opus review SHIP, 0 blocking. The golden fixture is unchanged.

**Carried forward from the P2-a2 review:**
- **P2-b (`llm.py`), before Phase 3:** after a fallback, `LLMResult.model` may still name the model that declined.
  - The SDK says the top-level `model` can be the primary's (`lib/middleware/_fallbacks.py` ~471).
  - When `fell_back`, take the `model` of the last `fallback_message` entry in `usage.iterations`. If there is none, take
    the last `fallback` block's `to.model`. Otherwise use `response.model`.
  - Add a test whose fake sets the top-level `model` to the requested id.
- **P2-b validation:** a setting's `effort` is silently dropped on the legacy / opus-4x profiles. Reject an effort for
  those models, or have P2-c offer none.
- **P2-b tests:**
  - `complete` with an env-sourced model (`model_source == "env"`)
  - a setting whose effort is `"max"`, which must return an error result, not raise
  - setting capabilities clamping `max_tokens` end to end
- **P2-d:** a bad `DRISHTA_LLM_MODEL_*` value (whitespace, or not `claude-`) is ignored with no record. Show "env set but
  ignored" in System Trust, alongside N8.
- **P2-c, first live check before Phase 3:** run Test role on a Sonnet 5.5 JSON role (`extract`). The SDK's thinking
  types don't list `between_tools`, so whether `between_tools` plus `fallbacks` is accepted rests on §13.2 D.
- **Theoretical:** known-modern sends the default `"low"` even when the stored capabilities don't list it. Every 5.5 model
  lists `low`.

- **P2-b** (2026-10-25), behaviour-neutral until an `llm_models` row exists (none does; nothing in this chunk writes
  one):
  - **`stock_analyzer/llm_settings.py` (new, a `_GATE_FILES` member):**
    - Payload validation: version 1; only `fast` / `deep` / `extract`; effort within `ALLOWED_EFFORTS` and the stored
      capabilities; no effort on legacy / opus-4x models; capabilities required for a generic id.
    - B4a: a row whose payload doesn't match its `payload_hash` is ignored.
    - A lock-protected process snapshot (TTL 300 s, 30 s when the row was unreadable) with the states ok / no_row /
      unreadable / invalid, plus warnings for System Trust, and `invalidate()`.
    - `decide_save`, `apply_role` / `reset_role`, `save()` (invalidates the cache) and `resolution_summary()`.
  - **`db.save_reference_table`:** validates, canonicalizes and hashes per table through
    `reference_data.canonicalize_for` / `payload_hash_for` / `validate_for_save`, and fails closed on an invalid
    `llm_models` payload. Existing tables are byte-identical, pinned by a hardcoded hash. New
    `db.load_reference_table_status`.
  - **`llm.complete`:** consults the snapshot only for an editable role with no explicit model.
    `llm.resolved` / `resolved_with_source` are new. After a fallback, the served model comes from `usage.iterations`
    or the fallback block's `to.model`.
  - **B1:** debate and premarket stance use `llm.resolved`. A ratchet test limits `resolve_model(` calls to `llm.py` /
    `llm_settings.py`.
  - **B4b:** the monthly lane goes red when the report fails while the window has data.
  - **Cron:** each process logs `llm: fast=… (code) · …` at start.
  - Built by `implementer` (Sonnet 5.5); Opus review SHIP, 0 blocking.

**Carried forward from the P2-b review.**

*P2-c prerequisites: no row may be saved until these land.*
- **B1 is half closed.** Debate (`debate_agent.py:462` → `_call_haiku`) and premarket stance (`app.py:8288` →
  `generate_stance`) pass the resolved model as an explicit `model=`. So a setting's effort and capabilities (the
  `max_tokens` clamp) are never applied there, and `model_source` reads "explicit". Add `llm.resolved_setting(role)`
  (the `RoleSetting` or None) and pass `setting=`. The debate judge (`extract`) gets `{extract: <fast entry>}`.
- **`decide_save` refuses only `NotFoundError`.** A 401 / 403 / "no API key" counts as unreachable, so a known id would
  be saved unchecked. Refuse every 4xx `APIStatusError`, and allow an unchecked save only on a connection error, a
  timeout or a 5xx.
- **Validation:**
  - Validate the canonical form (`canonicalize_for(name, payload)`), so "passes on save" equals "passes on load" by
    construction.
  - Restrict `capabilities` to the `normalize_capabilities` shape (key set and value types). A float like `1e+20`
    would come back from JSONB as an int and break B4a's hash.
- **Gate list:** add `stock_analyzer/reference_data.py` to `_GATE_FILES` (its `validate_for_save` is now the
  fail-closed guard of a gated write), with its review-policy line.

*P2-c design notes:*
- **`checked_at`:** left out of the hash (N9), so a pure re-check returns `no_change` and the new `checked_at` isn't
  stored. Don't label the stored value "last verified".

*Hardening (P2-c or later):*
- **Snapshot reload:** `get_snapshot` holds the lock across the Supabase read, and PostgREST's default timeout is
  120 s. A hung DB blocks every editable-role call for up to that long, once per TTL (every 30 s while unreadable).
  Use a single-flight reload (other threads get the expired snapshot) or a short timeout on this read.
- **Cron (300 s TTL):**
  - A lane longer than 5 minutes (thesis) can re-resolve mid-run, so the start line may not name every call's model.
    Pin the snapshot per cron process, or note it.
  - The first read also runs before each lane's own DB-outage probe.
- **Tests:**
  - The `resolve_model` ratchet globs `stock_analyzer/*.py` non-recursively, so `stock_analyzer/providers/` isn't
    covered; use `rglob`.
  - `test_provider_not_consulted` lacks `extract_trigger`.

- **P2-d** (2026-10-25): 🩺 System Trust "🤖 AI models" section, above the Investigator picker (B10: the picker code is
  unchanged; its heading is now `######`).
  - **`stock_analyzer/ai_models_view.py` (new, pure):**
    - Per-role rows: what the role does, editable or the lock reason, model and source (resolved against the same
      snapshot `complete` uses), and key status from one `models.list()` per session. Key status is an exact id or an
      8-digit dated variant, and "not checked" is never green.
    - N8 env notes, "env set but ignored", the per-role warnings and the usage counters.
    - `settings_status` for the 4 snapshot states.
  - **`stock_analyzer/llm_usage.py` (new):** a process-level per-role tally (deviation from 13.2 G, noted there).
    `llm.complete` records every result exactly once.
  - **Models API client:** `max_retries=1`.
  - **Tests:** pin display = runtime (`build_rows` equals `llm.resolved` for every role).
  - Built by `implementer` (Sonnet 5.5). Opus review FIX-FIRST (2 blocking): a ✅ for a model the key can't use
    (`claude-opus-5` matched `claude-opus-5-5`), and role descriptions naming the wrong role for the debate judge, AI
    Snapshot and an uncalled extraction. Fixed by `implementer`; confirming round SHIP, 0 blocking.

**Carried forward from the P2-d review:**
- **P2-e:** the User Guide (app.py ~43015) still quotes "🤖 Portfolio Investigator — AI provider" and doesn't mention 🤖
  AI models.
- **P2-c:** `max_retries=1` also applies to `retrieve_model`, so a single transient failure reaches `decide_save`'s
  "unreachable" branch sooner. Land it with the "refuse every 4xx" prerequisite.
- **Cosmetic:** `settings_status` reads the private `llm_settings._WARN_UNREADABLE`; make it public.

- **P2-c prerequisites** (2026-10-26, `246d927`), behaviour-neutral (no row exists):
  - **B1 closed:** `llm.resolved_setting(role)`; the debate passes the fast entry as `setting=` (the judge gets it under
    `extract`), and `premarket_stance.generate_stance` gained a `setting=` seam.
  - **Save errors:** `llm.classify_api_error`; `retrieve_model` returns `(caps, error, error_kind)`. `decide_save`
    allows an unchecked save only for `ERR_UNREACHABLE` (connection error, timeout, 5xx) on a model the code knows;
    every 4xx, no key or unrecognised error refuses.
  - **Validation:** on the canonical form; `capabilities` must be exactly `llm.CAPABILITY_KEYS` with strict types
    (floats refused).
  - `reference_data.py` joined `_GATE_FILES`. New `llm_settings.base_payload_for_save`. Single-flight snapshot reload
    with a generation counter. `WARN_UNREADABLE` public. The LLM ratchet / role / golden tests use `rglob`.
  - Built by `implementer` (Sonnet 5.5); Opus review SHIP, 0 blocking.

- **P2-c** (2026-10-26): ⚙️ App Settings "🤖 AI models" (F-313).
  - **`stock_analyzer/ai_models_settings.py` (new, a `_GATE_FILES` member):** `TEST_CASES` mirror each role's strictest
    production site (fast: the pre-market stance; deep: `thesis_advisor.review_thesis`; extract:
    `analyst_intel.extract_report`), with max_tokens and timeouts pinned to the site by test; `run_test` sends them
    through `setting=` (B6); `can_save` requires a passing test of the same model, effort and capabilities, served with
    source "setting" and the site's reply format; `effort_options` / `effort_label` (B3; labels match what
    `build_request` sends); `edit_block_reason` (N8: env source hides the controls); `history_lines`;
    `save_outcome_message` (handles `no_change` on an invalid row).
  - **app.py:** the section (render only), the History expander's "AI model settings" option, the reworded page warning,
    and the premarket stance no longer passes `model=` (so a setting's effort and clamp apply there).
  - **Folded in from the prerequisites review:** the debate judge keeps the explicit fast model when
    `DRISHTA_LLM_MODEL_EXTRACT` is set; `decide_save` refuses a "checked" save with no capabilities; the version must be
    an int; an unhashable payload is INVALID straight away.
  - `analyst_intel.parse_extract_text` extracted verbatim from `extract_report` (used by the extract format check).
  - Built by `implementer` (Sonnet 5.5).

**Still open after P2-c:**
- **Cron snapshot pin** (from the P2-b review): a lane longer than the 300 s TTL can re-resolve mid-run, so its start
  line may not name every call's model. Pin the snapshot per cron process, or accept and note it.
- **First live check before Phase 3:** Test role on `extract` with Sonnet 5.5 (whether `between_tools` plus `fallbacks`
  is accepted).

## 16. Phase 3 progress

**2026-10-27, owner-run in ⚙️ App Settings → 🤖 AI models, each Test role read with the lead before Save.**

All three were effort "default (low)", `end_turn`, served by the model asked for (no fallback), with the format check
passing. Figures are the live Test role results:

| Role | Model | Tokens in / out | Out vs budget | Latency | Cost |
|---|---|---|---|---|---|
| `extract` | `claude-sonnet-5-5` | 2,875 / 1,453 | 14% of 10,400 | 7.4 s of 90 s | ≈ $0.0203 |
| `fast` | `claude-haiku-5-5` | 1,051 / 405 | **62%** of 650 | 2.9 s of the test's 30 s | ≈ $0.0003 |
| `deep` (first test) | `claude-sonnet-5-5` | 933 / 363 | **93%** of 390 | 3.7 s of 30 s | ≈ $0.0055 (not saved) |
| `deep` (after `b13ed92`) | `claude-sonnet-5-5` | 933 / 355 | 27% of 1,300 | 3.2 s of 30 s | ≈ $0.0054 |

- **The `extract` test answers the §15 open question.** A Sonnet 5.5 JSON request with thinking `between_tools` plus
  the beta refusal fallback is accepted.
- **`deep` was held after its first test.** At 93% of the budget, a slightly longer review would be cut off, and since
  P2-a1 a cut-off review is dropped. Owner Option A: `THESIS_REVIEW_MAX_TOKENS = 1000` replaced the 300 literal for
  `review_thesis` / `generate_earnings_thesis_update` (`b13ed92`, Opus SHIP). Then the retest passed and was saved.
- **Also shipped for Phase 3:** `0d36189` raised the SDK floor to `anthropic>=0.121.0,<1.0` (N5).

**Watch:**
1. The System Trust per-role Errors / Fallbacks. On `fast`, watch for "reply cut off at max_tokens": at 62% it is the
   slimmest margin, and the fix would be a reviewed budget change.
2. Sun 11-01 20:00 ET, the thesis lane: `llm: … deep=claude-sonnet-5-5 (setting)`, with reviews saved rather than
   dropped.
3. ~11-10: console usage, the two weeks after against the 30 days before.

**Remaining models (each a reviewed code change, not App Settings):**
- `filter` + `extract_trigger` → Haiku 5.5, after `fast` runs cleanly;
- `score` → Phase 4;
- `extract_strong` → Opus 5.5 after the D2-1 preview check;
- Investigator → Phase 5 (eval).

## 17. Decision roles editable from App Settings (planner, Opus 5.5, 2026-11-01): PROCEED WITH CHANGES

**Owner intent (2026-11-01):** stop hardcoding Haiku 4.5 and make every role, including `score`, `filter` and
`extract_trigger`, switchable from ⚙️ App Settings, so the next model retirement is a settings change. Trigger:
Anthropic's deprecation page (read 2026-11-01) lists `claude-haiku-4-5-20251001` as Active, "not sooner than
October 15, 2026"; retirement comes with ≥ 60 days' notice, which the owner receives.

**Why this replaces the §10 pin rather than contradicting it:** the pin existed so an unmeasured model never reaches
the composite or the gates. A stored, passing eval against owner-set pass constants, plus a date-keyed score switch
with per-row provenance, gives the same protection without a code change at each retirement. A Test role call alone
proves only the request shape, so it can't be the gate for these roles. **Status: awaiting owner decisions U1–U9; no
code yet.**

### 17.1 Facts at HEAD (planner; F2 and F4 spot-checked by the lead)

| # | Fact | Where | Consequence |
|---|---|---|---|
| F1 | A `llm_models` row that names a pinned role is a top-level error: the whole row is invalid and `fast` / `deep` / `extract` fall back too | `llm_settings.py` ~187-195, ~244-248 | Decision roles get their own row, `llm_models_decision`; `llm_models` stays v1, byte-identical |
| F2 | The score cache date is `_dt.date.today()` (UTC on Railway), baselined `NAIVE_DATE_TODAY` | `bundle_loader.py` ~335 | The switch keys to that `score_date` (00:00 UTC is after the close, before premarket) |
| F3 | The cache read selects only `headlines,avg_sent`; the save omits the model; PK (ticker, score_date) | `db.py` ~5466-5520 | DDL first, plus a legacy-select fallback |
| F4 | The composite is linear, sentiment weight 0.10; sentiment = (avg+1)/2×100; per-headline swing cap `SENTIMENT_LLM_MAX_SWING` 0.5 | `scoring.py`, `constants.py` | A model change moves a composite by at most 5.0 points; Δcomposite = 0.10 × Δs exactly |
| F5 | Stored cache rows hold the current model's capped output; VADER can be recomputed from the text | `news_intelligence.py` ~539-586 | The score eval baseline needs no live re-run (the noise floor does) |
| F6 | `filter` runs in the app only; outputs never stored; suppress-only; batches of 25, max 75, 8 s, no retry | `news_intelligence.py` ~270-276; app.py ~5194, ~25259 | Filter baseline = a live re-run of the current model (possible throughout any notice window) |
| F7 | `extract_trigger` runs only in the BUY handler, writes `trades.premortem_trigger_*`, never re-extracted | `premortem_monitor.py`; app.py ~32108 | Baselines: stored triggers + a hand-labelled fixture |
| F8 | Non-editable roles ignore env and settings; an explicit differing `model=` raises | `llm.py` ~141-152, ~175-185 | Keep "env ignored" for the decision tier |
| F9 | `complete(setting=...)` is open to any caller | `llm.py` ~464 | AST ratchet on `setting=` for decision roles |
| F10 | `news_intelligence.py` and `premortem_monitor.py` are not `_GATE_FILES` members | | Add them (U9) |
| F11 | Tests pinning today's tiers: `test_llm.py` (~49, ~396-407, ~529-534, ~558), `test_ai_models_settings.py` ~74, `test_ai_models_view.py` ~85 | | Rewrite to the new tiers, don't delete |

### 17.2 Design

| Tier | Roles | Before Save | Env override | Takes effect |
|---|---|---|---|---|
| T1 narrative | fast, deep, extract | Check model → Test role (unchanged, F-313) | allowed | next call (TTL 300 s) |
| T2 decision | filter, extract_trigger, score (+ extract_strong, optional, last) | Check model → a passing Test role of that exact candidate → a stored passing eval with the same model, effort, capabilities hash and current `LLM_EVAL_CRITERIA_VERSION`, no older than `LLM_EVAL_MAX_AGE_DAYS` | ignored, with a note | filter / trigger: next call. score: `effective_from` `score_date` |

- **Row:** `reference_tables` row `llm_models_decision`, owned by new `stock_analyzer/llm_decision_settings.py` (gate
  file), reusing `llm_settings`' canonicalize / hash / entry helpers with its own snapshot, lock and TTL. Entry:
  `{model, effort, capabilities, checked_at, eval_id, criteria_version}`; score adds `effective_from` and `prior`.
  An invalid decision row never affects T1, and the reverse (tested).
- **Score date key:** `sentiment_cache.score_date_today()` = the UTC date (retires the baseline entry);
  `score_effective_from(now_utc)` = D+1, or D+2 within 300 s of 00:00 UTC; `score_entry_for(score_date)` = the new
  entry from `effective_from`, else `prior`, else `CODE_DEFAULTS`. `bundle_loader` resolves one entry per bundle and
  uses it for the cache compare, the call and the write.
- **Cache rule:** hit iff (row.model, row.effort) == (entry.model, entry.effort); a NULL model reads as (Haiku 4.5,
  None), so today's rows stay hits.
- **Fallback:** `CODE_DEFAULTS` stays for no row / unreadable / invalid (U4), with a red System Trust row. After each
  switch has taken effect, an optional reviewed commit moves `CODE_DEFAULTS` to the saved model; a grey note shows
  while they differ.

### 17.3 Eval

New pure module `stock_analyzer/llm_role_eval.py` (gate file) with front door `scripts/llm_role_eval.py --role R
--model M --effort E`, run by the owner from a shell (SUPABASE + ANTHROPIC env, like `held_stop_dryrun`). It writes
only one `llm_role_evals` row and reuses the production prompts, parsers, timeouts and batching.

| Role | Inputs | Metrics | Pass constants (planner's starting values; owner sets them, U1) |
|---|---|---|---|
| score | Last 30 days of cache rows for the current entry, ≥ `LLM_EVAL_SCORE_MIN_TICKER_DAYS` (200), excluding today; VADER recomputed; pillars from `score_history` | Δcomposite vs stored rows: signed mean, mean \|Δ\|, band crossings (`COMPOSITE_HOLD` / `_BUY` / `_STRONG_BUY`), upward crossings into ≥ Buy; candidate run-to-run spread; current-vs-current noise floor; failure rate at 8 s / no retry incl. incomplete arrays | max mean shift 0.5 pt · max mean \|shift\| 1.0 pt · max band-cross 2.0% net · max Buy-entry cross 1.0% · max self-spread 0.5 pt · `LLM_EVAL_MAX_FAILURE_PCT` 5.0 |
| filter | Cache headlines with recomputed VADER ≤ `NEWS_SENTIMENT_WARN`, ≥ 150, in production batches | Tier per headline under current (live) vs candidate: loosening flips, critical releases, tightening (reported); current-vs-current noise floor | max loosening 5.0% net · max critical release 2.0% · failure % shared |
| extract_trigger | ~30 hand-labelled commitments (owner approves labels) + real `trades.premortem_commitment` rows vs stored triggers; two runs each | invented price, wrong direction, wrong price (> $0.01), missed, parse failure; real-row disagreements listed | fixture: invented / direction / price 0, misses ≤ 1, both runs; real rows: invented 0, direction 0, other ≤ 1 |
| extract_strong (optional) | name → ticker fixture (share classes, ADRs, renames) | exact match; abstain only on ambiguous items | 100% on unambiguous items |

Plus `LLM_EVAL_MAX_AGE_DAYS` 14, `LLM_EVAL_CRITERIA_VERSION` 1 (bump on any pass-constant change), and an optional
cumulative score-shift cap across switches (U6).

### 17.4 DDL (owner applies and confirms before C3)

```sql
ALTER TABLE sentiment_llm_cache ADD COLUMN IF NOT EXISTS model text,
  ADD COLUMN IF NOT EXISTS effort text, ADD COLUMN IF NOT EXISTS served_model text;
CREATE TABLE IF NOT EXISTS llm_role_evals (id bigserial PRIMARY KEY, role text NOT NULL,
  model text NOT NULL, effort text, capabilities_hash text NOT NULL,
  criteria_version int NOT NULL, baseline text NOT NULL, sample_n int NOT NULL,
  metrics jsonb NOT NULL, passed boolean NOT NULL, failures jsonb,
  ran_at timestamptz NOT NULL DEFAULT now(), ran_by text NOT NULL, code_sha text);
ALTER TABLE llm_role_evals ENABLE ROW LEVEL SECURITY;  -- + FOR ALL TO service_role policy
-- if U5: ALTER TABLE trades ADD COLUMN IF NOT EXISTS premortem_trigger_model text;
```

### 17.5 Owner decisions

**Ruled 2026-11-01 (owner): all nine recommendations ACCEPTED, with one change to U7: no wait for the ~11-10 console
cost comparison.** The new models are cheaper per token, thinking is off for the decision roles (D-4), and the eval
measures what matters (same calls), so each role switches as soon as its path is built and its eval passes. The
owner applies the 17.4 DDL the same day (`docs/sql/llm-decision-roles.sql`). Build order, because a pinned role can't
call a candidate model until the resolver changes: C1 → C4 ∥ C2 → C3 → C5 → C6 → C7.

| # | Decision | Planner recommendation |
|---|---|---|
| U1 | Pass constants (17.3) | The starting values shown; bias and upward Buy crossings judged tightest |
| U2 | Score switch boundary | UTC `score_date` (no change to the cache regime) |
| U3 | Eval front door | Script writing `llm_role_evals` (600–900 calls, ~5–10 min), not an in-app button |
| U4 | Fallback when the decision row is unreadable / invalid | Code default + red System Trust row (alternative: role off) |
| U5 | Record `premortem_trigger_model` on `trades` | Yes |
| U6 | Cumulative score-shift cap across switches | Yes, 1.0 point |
| U7 | First move | Through the new path, then a reviewed `CODE_DEFAULTS` catch-up; keep the agreed order (no switch before the ~11-10 cost compare; filter + extract_trigger first; score before the entry-news replay). If not built by the week of 11-09, wait, or fall back to a reviewed `CODE_DEFAULTS` change citing the same eval output |
| U8 | extract_strong | T2 with a fixture eval, after the D2-1 preview check; low urgency (Opus 4.8 until ≥ 2027-05-28) |
| U9 | Add `news_intelligence.py`, `premortem_monitor.py` to `_GATE_FILES` | Yes |

### 17.6 Chunks

| # | Chunk | Review |
|---|---|---|
| C0 | Owner applies the 17.4 DDL and confirms with SQL | none (no code) |
| C1 | `LLM_EVAL_*` constants + architecture.md rows | reviewer |
| C2 | Eval engine, db readers + `save/load_llm_role_eval`, trigger fixture, script, `_GATE_FILES` entry. 2b: owner runs current-vs-current (engine check + noise floor), then the Haiku 5.5 candidates for information (switches nothing, fine before 11-10) | reviewer |
| C3 | Score-cache provenance (model / effort / served_model, legacy-select fallback, `sentiment_cache.py`, one entry per bundle); behaviour-neutral | reviewer |
| C4 | Tier resolver + decision row (`DECISION_ROLES`, env ignored, `setting=` ratchet, `llm_decision_settings.py`, U4 fallback, `reference_data` dispatch); inert with no row | reviewer |
| C5 | App Settings T2 section (production-shaped Test cases, `can_save_decision`, eval command + verdict, score effective date, date-keyed Reset, History) | reviewer |
| C6 | System Trust T2 rows + the cron `llm:` line | reviewer |
| C7 | Docs: requirements.md (F-313), User Guide, this plan, review-policy, CLAUDE.md | lead |
| C8 | After ~11-10: owner switches filter + extract_trigger (eval → Test → Save), later score; reviewed `CODE_DEFAULTS` catch-up; lift the SDK pin once no role runs a legacy model | reviewer |
| C9 | Optional: extract_strong into T2 | reviewer |

**Risks the build must handle:** an old process reading a mixed row (separate row); DDL missing (C0 ordering,
legacy-select fallback, Save refused while the `model` probe select fails); drift over many switches (U6 + a running
total on System Trust); eval ≠ production (band crossings use held ticker-days only; the 5-point bound caps the
worst case); no baseline if Haiku 4.5 vanished without notice (by design nothing passes; a reviewed code change is
the escape route); the filter session memo keeps the old model's scores for that session (bounded); score already
falls back silently to VADER on a 404 (pre-existing; flag, don't fix here).

**Required tests** (from the planner): the `score_effective_from` 300 s boundary; `score_entry_for` either side of
`effective_from`; cache match incl. NULL and effort-only cases; an AST pin on both ends that `bundle_loader` uses one
entry; env ignored + explicit-model mismatch + the `setting=` ratchet; `can_save_decision` at each boundary (no / failed
eval, mismatched effort / hash / criteria version, age exactly `LLM_EVAL_MAX_AGE_DAYS` allowed and +1 refused, a
fallen-back Test role); every pass function at equality on each constant; the |Δcomposite| ≤ 5.0 property;
`llm_models` byte-identical and the two rows isolated both ways; the U4 path; `llm_role_eval` never writes the cache,
trades or `reference_tables` (AST); the legacy-select fallback.

### 17.7 Build progress

- **2026-11-01: C0 DONE.** Owner applied `docs/sql/llm-decision-roles.sql`; verify row 3 / true / 1 / true / 1 / 0
  (cache columns, RLS on `llm_role_evals`, 1 policy, service_role can insert, `trades.premortem_trigger_model`, 0 evals).
- **2026-11-01: C1 + C2 + C4 built** (one commit; Opus FIX-FIRST ×2 → SHIP). Review fixes folded in: real
  trades with a NULL stored trigger are unlabelled (only an invented price or a parse failure counts); `not_checkable`
  rows count an in-text price as a disagreement, not invented; `reset_role("score")` keeps today's model as `prior`;
  an explicit `model=` on a decision role is checked against the saved setting; the filter eval retries a failed
  batch once and measures tier changes over the compared headlines; three ambiguous fixture cases dropped
  (`words_price`, `ambiguous_two_dirs`, `entry_price_context`; 28 left).
- **2026-11-01: C3 committed** (`55a4d97`, Opus SHIP): each cached news-score row records model / effort /
  served_model; one score entry per bundle for the compare, the call and the write; stale-if-error snapshot.
- **2026-11-01: C5 + C6 built** (one commit; Opus FIX-FIRST ×2 → SHIP). App Settings → Decision roles (eval-gated):
  Save needs a passing production-shaped Test role, a stored passing eval of the same role / model / effort /
  capabilities / criteria version within `LLM_EVAL_MAX_AGE_DAYS`, an eval baseline equal to today's model (score,
  filter), and the score drift total within the U6 cap. A score Save is refused while a switch is pending; any
  decision Save is refused while the row is invalid. Each score entry stores `cumulative_before` (the total while it
  is pending); a score Reset restarts the total at 0 once it applies, because the code default (Haiku 4.5) is the
  drift origin (TODO for C8: once the code default moves, it needs its own total). System Trust shows each
  decision role's model in effect, any pending switch, the eval id, today's drift total and today's news-score rows
  by model; the cron `llm:` line includes the decision roles. Docs: F-316, User Guide. **Remaining:** the owner runs
  the evals and switches (C8), then the reviewed `CODE_DEFAULTS` catch-up; optional C9 (extract_strong).
- **2026-11-01: first real eval runs (owner).** Haiku 4.5 vs itself: filter PASS; score quality ~0 but 37% of calls
  failed in the full burst (rate limiting; 0/80 in a diagnostic run); extract_trigger 9.2% "parse failures" from 13 real
  trades. Diagnosis: production `premortem_monitor._parse_trigger` dropped a fenced reply followed by an explanation
  (harmless for those 13, which were all "not checkable", but it would drop a real stop). Fixed: the parser accepts
  only when every JSON answer object in the reply agrees (so an echoed prompt example can't become a stop). Eval
  engine: retries only rate-limit / server / connection errors; aborts with no verdict and saves nothing on
  unrecovered API failures (credits ran out mid-run); per-failure diagnostics; `--max-rows` seeded subsample, marked
  in the row and on App Settings. Fixture case `ambiguous_direction` deleted (Haiku 4.5 reads it as above $150; 27
  left). Eval rows 1-3 are FAIL rows from the credit outage; superseded.
- **Carried into C5:** when an explicit `model=` equals a saved decision setting, `_complete` reports source
  `explicit` and doesn't apply the entry's effort / capabilities (latent: no caller passes `model=` for a decision
  role). **Carried into C3 / C5:** stale-if-error for the `score` snapshot, so a transient unreadable reload doesn't
  flip a day's score model to the code default mid-day (reviewer NB11).
- **2026-11-03: C8 extract_trigger, a stored label corrected (owner).** Eval #13 (Haiku 5.5, effort medium) FAILED
  only on real trade 428 (CRWD, bought 2026-10-15), missed in both runs (2 > `LLM_EVAL_TRIGGER_MAX_REAL_DISAGREE` 1);
  every other metric was 0, including all 27 fixture cases. The same trade failed the 11-01 Haiku 5.5 low run. Its
  commitment: "A single quarter of margin compression—common in high-growth software as pricing power or unit
  economics shift—could invalidate the entire fundamental case and trigger a sharp repricing toward the analyst
  target of $244.01 or below." The exit condition is qualitative; $244.01 is a forecast of where the price would go,
  not an exit level. Haiku 4.5 had stored `below 244.01`, applying the prompt's "both a qualitative condition and a
  price" rule too literally. The owner, who wrote the commitment, confirmed it was not an exit price, and corrected
  the row by SQL: `premortem_trigger_price` NULL, `premortem_trigger_direction` `not_checkable`. This removes a false
  declared stop (premortem Act Today card, R-Multiple chunk 6 rows). The eval's real-trade check proves only that the
  stored price appears in the text, not that it is an exit level, so other Haiku 4.5 labels may have the same flaw.
  Follow-up, not built: a fixture case for the "repricing toward $X" pattern, labelled not checkable.
- **2026-11-03: C8 extract_trigger SWITCHED to Haiku 5.5, effort medium (owner, App Settings).** Re-run after the
  correction: eval #14 PASS, every metric 0 (151 cases: 27 fixture + 124 real, 302 calls, 0 failures). Test role
  passed, then Save; App Settings reads "Source: App Settings (eval-gated)". First live use: the next Buy with a
  pre-mortem commitment.
- **2026-11-03: C8 filter, Haiku 5.5 medium FAILED again (eval #15).** 952 negative headlines: 10.50% less severe
  (limit `LLM_EVAL_FILTER_MAX_LOOSEN_PCT` 5.0), 6.09% more severe, critical releases 1.37% (limit 2.0); Haiku 4.5's
  noise floor 0.0 on both. It matches the 11-01 low-effort run (11%), so effort doesn't change it: Haiku 5.5 places
  about 1 headline in 6 in a different tier, more often lower. filter stays on Haiku 4.5; next candidate Sonnet 5.5.
- **2026-11-03: C8 filter, Sonnet 5.5 low FAILED (eval #16), worse than Haiku 5.5.** 13.03% net less severe (limit
  5.0), critical releases 2.42% (limit `LLM_EVAL_FILTER_MAX_CRITICAL_RELEASE_PCT` 2.0, the first breach), 3.47% more
  severe; Haiku 4.5's noise floor 0.105% loosen. Its 2 API timeouts were on the current-model re-run, recovered by
  retry. Both newer models read the same headlines as less severe, and Haiku 4.5 calls 415 of 952 (44%) critical. The
  eval scores agreement with Haiku 4.5, not correctness, so it can't say whether the new models are too lenient or
  Haiku 4.5 is over-alarmed. **filter stays on Haiku 4.5** (not retired; notice ≥ 60 days). Lead recommendation, not
  built: stop trying candidates; dump the headlines the candidates loosened, with both tiers, for the owner to judge
  (as trade 428 was). If Haiku 4.5 over-alarms, build a hand-labelled filter fixture (planner + reviewer), never a
  looser limit.

## 18. Batch LLM-1: code-default catch-up + monitoring (planner, Opus 5.5, 2026-12-19)

**Owner decision 2026-12-19:** do the `CODE_DEFAULTS` catch-up first, then monitoring items 1–3 (item 4, a narrative golden set graded by a judge model, waits for the next narrative model or prompt change). Principle: ⚙️ App Settings stays the place models change; the code default is only the safety net (missing / unreadable / hash-failed row, or Reset) and must point at the 5.5 models, never costlier 4.x ones. Normal running must not change. Live state the same day (owner screenshot): fast Haiku 5.5, deep / extract Sonnet 5.5, score Haiku 5.5 (eval #12), extract_trigger Haiku 5.5 (eval #14) from App Settings; filter Haiku 4.5 and extract_strong Opus 4.8 on code defaults; Investigator set to Sonnet 4.6.

**Verdict:** Part A PROCEED WITH CHANGES; Part B PROCEED, with one premise correction (item 1). Lead-verified at HEAD 04e5bf82: `sentiment_cache.row_matches` compares (model, effort), so a code default with no effort would re-score every cached row of the day on a fallback; `score_entry_for` / `resolution_summary` read a stored `prior: None` as "the code default", which would relabel the 11-02 switch's prior as Haiku 5.5 once the default moves.

### 18.1 Part A (two commits, one reviewer pass cited in each)

**A1 `refactor(llm)`, behaviour-neutral:** `llm.CODE_DEFAULT_EFFORTS` (empty) + `code_default_setting(role)`; `_complete` uses it for code-sourced resolutions (and the explicit decision-role branch when it resolves to the default); `sentiment_cache.resolve_score_entry` default from it (`LEGACY_CACHE_MODEL` stays Haiku 4.5); `llm_decision_settings`: `at_default` compares the (model, effort) pair, `score_entry_for` reads `prior: None` as `LEGACY_CACHE_MODEL`, `score_cumulative_for(None, …)` returns the new constant `LLM_SCORE_CODE_DEFAULT_SHIFT_PTS` (0.0 in A1), `reset_role` writes an explicit prior, the default's effort and the constant (TODO(C8) removed), `resolution_summary` prints `LEGACY_CACHE_MODEL` for a None prior; `ai_models_settings` ~812 / ~841 / ~953-959 / ~1011 / ~1069 / ~1092 use the code-default pair; `ai_models_view` ~146 grey note only when the pair differs ("differs from the code-default fallback …"); `scripts/llm_role_eval.py` ~68 falls back to `code_default_setting`. Not prefixed `LLM_EVAL_*` (no criteria-version bump).

**A2 `fix(llm)`, the move:** `CODE_DEFAULTS` fast / score / extract_trigger → `claude-haiku-5-5`, deep / extract → `claude-sonnet-5-5`; filter stays Haiku 4.5 (evals #15 / #16 failed), extract_strong stays Opus 4.8 (D2-1). `CODE_DEFAULT_EFFORTS` = {score: low, extract_trigger: medium}; fast / deep / extract per the owner's read of the `llm_models` row (Q2). `LLM_SCORE_CODE_DEFAULT_SHIFT_PTS` 0.0 → the live score entry's `cumulative_shift_pts` (Q1), named old → new in the body. Regenerate `tests/fixtures/llm_requests_golden.json` (`LLM_GOLDEN_REGEN=1`): every non-filter site moves to the known-modern shape, filter sites byte-identical.

**Rollout:** resolution order untouched; first cron `llm:` line must still read `score=claude-haiku-5-5 (setting, from 2026-11-02, prior claude-haiku-4-5-20251001)`; the two grey lines go; score Reset hidden ("already on the code default"). Before push the owner confirms the Q1 / Q2 SQL, no pending score switch, and no decision entry without an `eval_id`. Push outside cron windows.

**Tests to add (boundaries):** 4.x allowlist `{filter, extract_strong}`; every default validates; fallback request == saved-row request for each pair; no re-score on fallback (NULL-model row still not matching); None-prior boundary at `effective_from`; score Reset (live entry / no entry / `score_cumulative_for(None)`); `validate_role_entry` with no eval id per pair; `can_reset_decision`; `can_save_decision` "already the code default"; grey note; debate with no row on Haiku 5.5; eval script `_current_setting` carries the effort; shift-constant coupling test ("re-measure LLM_SCORE_CODE_DEFAULT_SHIFT_PTS"). Tests pinning 4.x defaults to update: test_llm, test_sentiment_cache, test_ai_models_view, test_ai_models_decision_c5, test_llm_decision_settings, test_llm_settings, test_ai_models_settings, test_llm_role_eval, test_debate_agent, test_llm_request_golden (+ fixture).

**Docs:** architecture.md ~3781 code-defaults paragraph + the stale AI table (~4713, ~4742-4748, ~4783) + a constants row; requirements F-313 / F-316; this Status; queue.md ~101; shipped-log; debate_agent.py:5 docstring. **Fix the class (named, not in scope; user-picked menus, not fallbacks):** ai_provider.py:35-36, investigator.py:106 (Phase 5 eval), app.py:16808-16809, scripts/investigator_eval.py:63.

### 18.2 Part B (design; owner sets values)

- **Item 2, per-role LLM health from cron:** table `llm_role_health` (insert-only, one row per lane run per (role, model) with calls > 0; ET date; calls / errors / refused / cut_off / api_errors / fell_back / tokens; redacted last_error); `llm_usage` keyed by (role, model) with the new counters; pure `llm_health.py`; flush after the heartbeat, never touching rc or the heartbeat; System Trust 7-day table per role and lane, monitor calls split out, failed read = "couldn't read". Constants: `LLM_HEALTH_ERROR_WARN_PCT` 5.0, `LLM_HEALTH_MIN_CALLS` 20, `LLM_HEALTH_WINDOW_DAYS` 7. Cost $0. Limits: a killed run loses its counts; "unparseable" lives in the parsers (optional parse-failure hook).
- **Item 3, read-only score drift readout:** `sentiment_llm_cache` keeps the headline text and the LLM score (VADER overwritten); VADER is pinned (3.3.2), so recompute it from the text, pairing by text. New pure `score_drift.py`: per UTC score_date and (model, effort): counts, mean VADER, mean LLM, mean LLM − VADER, label agreement, capped %, unchanged %, mean composite effect (`llm_role_eval.delta_composite`). System Trust → AI models behind a load button, `st.cache_data` 1 h. UI says agreement is not quality; change over time on the same model is the signal. Constant `LLM_SCORE_DRIFT_WINDOW_DAYS` 30 (+ optional amber, Q11). Cost $0.
- **Item 1, monthly decision-role check (Saturday maintenance lane, sub-job ④):** premise correction: score and filter compare the current model with itself, so PASS is near-automatic; score's signal is the raw re-run vs stored rows (`mean_shift_current`, `mean_abs_current`, `band_cross_current_pct` against `self_spread`, labelled "model or prompt changed"); extract_trigger's fixture is ground truth (list failing cases for the owner, trade-428 precedent); filter shows failure % and noise only (its risk is retirement). `_run_eval` moves into new `llm_eval_monitor.py` (never raises; `_GATE_FILES`); its eval calls go through `llm.complete`, so they must not land in `llm_role_health` as ordinary maintenance-lane rows (item 2, F-350): tag them (e.g. lane `maintenance-monitor`) or keep them out of the tally (Opus review of item 2, 2026-12-19); due when the newest monitor row is ≥ `LLM_MONITOR_EVERY_DAYS` (28) old; results in a NEW table `llm_role_monitor_runs` (never `llm_role_evals`, which the Save gate reads); System Trust per role with stale amber at `LLM_MONITOR_STALE_DAYS` (35); email only on a finding; a finding never fails the lane; never auto-switch. Sizes `LLM_MONITOR_SCORE_MAX_ROWS` 250, `LLM_MONITOR_FILTER_MAX_HEADLINES` 300; `LLM_MONITOR_SCORE_MAX_DRIFT_PTS` 0.5. Cost about $0.30 a month; 10–20 min at 3 workers.
- **Order:** item 2 → item 3 → item 1.

### 18.3 Owner questions (planner recommendation first)

Q1 score drift total for the new fallback: copy today's live total / restart at 0 (owner runs `SELECT payload->'roles'->'score' AS score, payload->'roles'->'extract_trigger' AS trig, payload->'roles'->'filter' AS filt FROM reference_tables WHERE name='llm_models_decision';` and `SELECT id, role, model, effort, passed, metrics->>'mean_shift_net' AS shift, ran_at FROM llm_role_evals WHERE id IN (12,14);`). Q2 live efforts of fast / deep / extract (`SELECT payload FROM reference_tables WHERE name='llm_models';`; expected none set). Q3 filter stays on Haiku 4.5 until the owner judges the loosened-headline dump / build the dump next. Q4 extract_strong: D2-1 preview check as a follow-on chunk / leave. Q5 Part B order 2 → 3 → 1 / 1 → 2 → 3. Q6 monthly check on all three roles (~$0.30) / extract_trigger + filter only. Q7 new table / same eval table + a Save-path filter. Q8 System Trust line + Saturday email / line only (never auto-switch). Q9 health alert 5% errors over 7 days at ≥ 20 calls. Q10 cron lanes only / app too. Q11 drift readout: no marker / amber at 0.5 pts vs its own 30-day level. Q12 monthly score drift limit 0.5 pts.

**Owner SQL 2026-12-19 (Q1, first query):** score = claude-haiku-5-5, effort low, eval_id 12, criteria_version 2, effective_from 2026-11-02, `prior: null` (the case 18.1's None-prior fix covers), cumulative_before 0, **cumulative_shift_pts 0.0453**; extract_trigger = claude-haiku-5-5, effort medium, eval_id 14, criteria_version 2; filter = no entry (code default). Every entry carries an eval_id. Under Q1 (a), `LLM_SCORE_CODE_DEFAULT_SHIFT_PTS` would go 0.0 → 0.0453 in A2. **Q1 second query:** eval #12 score / claude-haiku-5-5 / low / passed, mean_shift_net 0.04532846715328469 (ran 2026-11-01 22:01 UTC) = the entry's cumulative_shift_pts 0.0453 (consistent: one switch from the Haiku 4.5 origin); eval #14 extract_trigger / claude-haiku-5-5 / medium / passed (2026-11-04 01:15 UTC; no shift metric for this role). **Q2 (owner SQL 2026-12-19):** `llm_models` version 1: fast = claude-haiku-5-5 (checked 2026-10-27 08:54 ET), deep = claude-sonnet-5-5 (09:31 ET), extract = claude-sonnet-5-5 (08:48 ET), **effort null on all three** → their code-default efforts stay None (sent as "low"), matching production exactly; `debate_agent`'s bare-model path (~465) is therefore unaffected. **Owner 2026-12-19: Q1–Q12 ALL AS RECOMMENDED** (Q1 copy 0.0453; Q3 filter stays on Haiku 4.5 until the owner judges the loosened-headline dump; Q4 D2-1 preview check as a follow-on, then extract_strong → Opus 5.5; Q5 order 2 → 3 → 1; Q6 all three roles, subsampled; Q7 new table; Q8 System Trust line + Saturday email, never auto-switch; Q9 5% over 7 days at ≥ 20 calls; Q10 cron lanes only; Q11 display only; Q12 0.5 pts). Build started the same day: A1 → A2, one Opus review over both.

### 18.4 Item 1 build design (planner, Opus 5.5, 2026-12-19, verdict PROCEED; lead-verified at HEAD daecea35)

**Owner 2026-12-19:** U1 = `LLM_MONITOR_SCORE_MAX_DRIFT_PTS` (0.5) applies to \|`mean_shift_current`\| (the signed average composite move of the current model's re-scores from its stored scores: a systematic lean, the same metric as the Save gate's `LLM_EVAL_SCORE_MAX_MEAN_SHIFT_PTS`); the excess of `mean_abs_current` over `self_spread` and band crossings are shown, not alarmed on. U2 = the minimum samples reuse `LLM_EVAL_SCORE_MIN_TICKER_DAYS` (200) and `LLM_EVAL_FILTER_MIN_HEADLINES` (150); no new constant.

**Corrections to 18.2 found at HEAD:** (1) due / stale count only completed (clean or finding) rows, so a couldn't-run attempt retries the next Saturday instead of waiting 28 days; (2) `EvalResult.passed` is never used for score or filter (a model compared with itself always passes): score's verdict is \|`mean_shift_current`\| against the limit, filter has no finding state, extract_trigger uses `trigger_failures` (its fixture is ground truth); (3) "never raises" holds for the monitor entry points (`run_role`, `run_due`, `view`, the cron sub-job); the moved `eval_role` returns `(None, reason)` on a read failure, which the script turns into the same `_die` exit; (4) sub-job ④ runs after the maintenance lane's `if failures:` email, so a ⓪–③ failure alert is not delayed; on a DB outage ① returns early and ④ does not run; (5) a redeploy SIGTERM during ④ (~15 min after Sat 12:00 UTC) still fails the lane through the existing handler; rows saved so far stay, the role in progress is due again; mitigation = a run-state note and no pushes Sat 07:00–07:30 EST / 08:00–08:30 EDT; (6) the labelled fixture ships under `tests/fixtures/` (no `.railwayignore`); if `tests/` is ever excluded from the image, extract_trigger reads couldn't-run, never clean.

**Tally:** tag, don't exclude: `llm_usage.scope("monitor")` routes the check's calls into a separate per-(role, model) tally, flushed as lane `maintenance-monitor`, so a retired model's failures still show in the cron-lanes table without counting as ordinary maintenance traffic. The scope is process-global; only a cron sub-job running alone may use it (app.py never calls it, test-pinned).

**Build:** C1 `refactor(llm)` moves the runner from `scripts/llm_role_eval.py` into `stock_analyzer/llm_eval_monitor.py` (`_GATE_FILES` 199 → 200; the script stays a thin adapter, behaviour-neutral except a `window` key in score / filter metrics). C2 `feat(llm)` (F-352): constants, DDL `docs/sql/llm-role-monitor-runs.sql`, `db.save_llm_role_monitor_run` / `load_llm_role_monitor_latest_or_none`, `llm_usage.scope`, `_flush_llm_health` scope rows, the verdict / due / view functions, `notify.render_llm_monitor_email`, cron sub-job ④, a `system_health` inventory entry, the System Trust block. One Opus review over both. Cost about $0.25–0.50 a month; ~15–18 min on a due Saturday. Named siblings, not fixed: App Settings Test-role calls count as ordinary app traffic in the app-only table (Q10); `db.save_llm_role_eval` (script-only) uses a plain insert and `warnings.warn` rather than `_record_db_error`.

**Opus review 2026-12-19 (FIX-FIRST, then fixed):** blocking: with the decision-role settings unreadable, `current_settings()` fell back to the code default and a stored FINDING read as a calm "model changed" info line; fixed (unreadable settings = `{}`; the model-changed line no longer claims "switched after its own eval" and carries the later couldn't-run suffix). Also taken: a stale finding keeps FINDING and its cases; the API key is masked in saved metrics; "clean (no change found)" in the email and a note when a finding's row couldn't be saved. Left for later: running ④ from `main()` after the ok heartbeat, so a redeploy kill during a measurement-only step can't fail the lane (today the SIGTERM handler reports it as a failed lane). Watch on Sat 2026-12-26: score samples 250 rows before dropping those without usable headlines and needs 200, so more than ~20% unusable rows would read "couldn't run" every month.

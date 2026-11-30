# Batch 5a spec — thesis evidence, broken-thesis refresh, Summary/dock Robinhood line, playbook caption, readout counts

**Status:** SHIPPED 2026-11-29 (`fix(thesis)`; implementer Sonnet 5.5; Opus review). Was: SPEC 2026-11-29 (lead, Opus 5.5). Owner: Batch 5 split into 5a (this, no planner) and 5b (OvernightCaches + ThesisPartialDropStale + ReadoutDefsTidy (1), planner first), 2026-11-29. One commit `fix(thesis):`; Build = implementer; Opus review (DB write, gate files, LLM prompt). Source rows: bug register ThesisReevalNoEvidence, BrokenThesisDaily, BrokerOnlySummaryDock, PlaybookEmptySilent, ReadoutDefsTidy (2)–(3).

## A. ThesisReevalNoEvidence (app.py ~49187, 🧠 AI Insights → Re-evaluate)

The button reads `st.session_state.get("held_data", {})`; nothing writes that key (Home publishes `_last_held_data`, app.py ~6859), so the review runs on `{"technical": {}, "fundamentals": {}, "news_headlines": []}`, is saved, and as the newest row overrides Sunday's evidence-based verdict (Home's "🔴 Thesis broken", Summary, the debrief, the evidence-diff baseline).

- Read `_get_or_offline(st.session_state, "_last_held_data")`; look the ticker up case-insensitively.
- New pure `thesis_advisor.evidence_is_empty(ev) -> bool`: True when `technical` and `fundamentals` are empty / not dicts and `news_headlines` is empty / not a list (analyst consensus alone doesn't count as evidence). Never raises (garbage → True).
- When the held data is None / lacks the ticker, or `evidence_is_empty(_ev)`: no LLM call, no save; `st.warning("No review run: {T}'s price, fundamentals and news aren't loaded in this session, so a review now would be built on no evidence and would replace Sunday's review. Open 🏠 Home first, then Re-evaluate.")` (plain text, no `$`).
- The second save site (~49378, the checkpoint save): confirm it can only run after a successful first review on the same `_ev`; if it can be reached with empty evidence, apply the same refusal.

## B. BrokenThesisDaily (app.py ~12933-12942)

`_broken_thesis_tickers` is refreshed once per ET date. After any successful in-app `save_thesis_review` (both sites, ~49293 and ~49378), `st.session_state.pop("_broken_thesis_tickers_date", None)` so Home re-reads on its next render. (A Sunday cron save is picked up by the date rollover; note only.)

## C. BrokerOnlySummaryDock

🏠 Home's Act Today words a no-trade day with Robinhood-only positions (`broker_qty_check.no_trade_header` / `no_trade_note`), but 🧾 Summary's green "🟢 Nothing to act on today" (app.py ~16299) and the dock line (`home_dock_digest._act_text`) don't.

- `home_dock_digest.build_digest(..., broker_only_n=None)`: stored as `"broker_only_n"`: an int ≥ 0 when the check ran, None when it couldn't. Home's call site (~15326) passes `len(broker_qty_check.unprotected(_bq_map))` when `_bq_map` is a dict, else None (`_bq_map` is built ~13001; make sure it is in scope at the publish call, else carry the count in a local).
- `digest_line`: on `act == CLEAR` with no de-risk-unchecked and `broker_only_n` an int > 0: "⚠️ N Robinhood position(s) not protected" (singular / plural like `no_trade_note`), tier "warning". De-risk-unchecked keeps precedence (its text), ACT / OFFLINE / NO_HOLDINGS unchanged. A memoised digest without the key reads as before (`isinstance(..., int)` check).
- New pure `home_dock_digest.summary_broker_note(digest) -> str | None`: "No trade calls today, but N Robinhood position(s) aren't protected (see 🏠 Home)." when the digest is a dict with `broker_only_n` int > 0, else None.
- 🧾 Summary (~16290-16300): read `_get_or_offline(st.session_state, "_home_dock_digest")`; when `not _sm_act_bucket` and no risk-off text and `summary_broker_note(...)` returns text → `st.warning("⚠️ " + note)` instead of the green box. Risk-off text keeps precedence.
- Freshness of the digest across days is OvernightCaches (5b); don't solve it here.

## D. PlaybookEmptySilent (app.py ~5192 `_render_playbook_vs_trend`)

When `_rows` is empty, nothing renders. Add an `else:` caption from a new pure `playbook_trend_view.empty_caption()`: "The playbook favours no sectors in a neutral market (VIX between {RISK_ON_VIX_LEVEL:g} and {RISK_OFF_VIX_LEVEL:g}, and long bonds (TLT) within ±{MACRO_LEGACY_TLT_RET_PCT:g}% over 3 months), so there's nothing to set against the trend today." Values from `constants.py`. Read `macro.detect_macro_regime_legacy` to confirm those are exactly the neutral conditions; if the regime can be empty for another reason, word the caption for that reason too (or generically) — never claim neutral when it isn't. Use `st.caption` (markdown): no `$`, escape nothing else.

## E. ReadoutDefsTidy (2) + (3)

- (2) `cron_runner.py` ~3905 monthly log line: add `withdrawn={package.get('n_withdrawn', 0)}` after `unknown=`.
- (3) `intelligence_report.py` ~422 COUNT DISCIPLINE: when `package.get("n_withdrawn")` > 0, the counts line adds ", withdrawn the same day = N" so the five-plus-one counts sum to `surfaced`. Check they do sum (surfaced = acted + not acted + open + not judged + withdrawn); if not, say what the identity is in your report. Prompt edit → `tests/test_llm_request_golden` may need `LLM_GOLDEN_REGEN=1` only if a golden case has withdrawn > 0; inspect the diff and report it.

## Tests

Pure: `evidence_is_empty` (empty / garbage / one leg present / headlines only / consensus-only = empty); `build_digest` + `digest_line` (n = 0 / 1 / 2 / None, with de-risk-unchecked precedence, ACT unchanged, legacy digest without key); `summary_broker_note`; `empty_caption` uses the constants; COUNT DISCIPLINE with withdrawn 0 / 2. AST pins: Re-evaluate reads `_last_held_data` via `_get_or_offline` and never `"held_data"`; refusal precedes `review_thesis`; both save sites pop `_broken_thesis_tickers_date` on success; Home passes `broker_only_n=`; Summary calls `summary_broker_note`; playbook `else` calls `empty_caption`; cron log has `withdrawn=`. Grep tests/ for any pin on changed text.

## Docs (lead, same commit)

Bug register rows → fixed; requirements notes (F-1 thesis review / F-218c dock / F-323 Summary / F-213 playbook / F-153c monthly); User Guide (AI Insights Re-evaluate, playbook caption); shipped log; CLAUDE.md queue; this Status.

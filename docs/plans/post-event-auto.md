# PostEventAuto: no verdict without a forecast

**Status:** 2026-12-15 DESIGNED (Opus planner, claude-opus-5-5: GO-WITH-CHANGES); owner answered Q1–Q3 the same evening (all three recommendations). C1 DONE 2026-12-15 (`0d32f206`, Opus reviewer claude-opus-5-5: SHIP, 0 blocking); C2 + C3 DONE 2026-12-15 (Opus FIX-FIRST on the shared selector key, then SHIP, 0 blocking), with owner answers 4–5 (tiers reuse the pre-event constants; jobs band 50K). Open follow-ups are register rows (FomcActualIsMonthlyAvg M; four L) and the ~2027-02-15 sector-move calibration gate. C1 must be live before NFP 2027-01-08 08:30 ET; C2 before CPI 2027-01-13.

Register row: PostEventAuto (H · money), docs/bug-register.md section A.

## The bug

📊 Post-Event Results (Economic Calendar → Post-Event tab, app.py ~49584) decides Beat / In-Line / Missed with `macro_playbook.classify_scenario` (macro_playbook.py:687) against a consensus forecast. FRED publishes the result, never the forecast (`estimate` is always None, macro_calendar.py ~1062), so:

- NFP falls back to a fixed `implied_base` 165 (K) (macro_playbook.py:658). Recent prints are about +60K, so every jobs report auto-reads "Missed" ("vs. model baseline") and `build_post_event_analysis` (macro_playbook.py:718) turns that into 🛡️ PROTECT "Consider trimming 25–50% if stop is hit" / WATCH per holding. This is the live money path.
- CPI / GDP have no fallback, so the owner picks by hand ("What was the outcome?", app.py ~49883).
- FOMC: FRED's series is FEDFUNDS (macro_calendar.py:622), a monthly average that does not contain the decision; with beat = miss = 0 (macro_playbook.py:660) any typed "consensus" returns bull or bear.

The output is display-only: no session_state publish, no DB write, no email or Brief consumer, and no other module classifies a landed print (planner grep; lead confirmed the importers are app.py ~370-376 and tests only). It must stay unpublished.

## Found by the planner (lead verified in code)

- **Regime notes inverted for CPI and FOMC** (`macro_calendar._REGIME_NOTES`, ~1103-1175, a gate file). `_SCENARIOS` bull = Cool Print (CPI, macro_playbook.py:107) / Dovish Surprise (FOMC, :148), and `classify_scenario` returns "bull" for a lower CPI, but the notes file "Cool CPI reinforces the rate-cut path" under "bear" and "Hot CPI threatens…" under "bull" (rate_cut CPI and FOMC; stagflation_risk CPI; inflation_fight CPI). NFP and GDP are consistent. app.py ~49825-49830 looks the note up by the verdict, so a typed-consensus cool CPI shows the hot-CPI note.
- **PPI and Retail Sales never reach the tab:** every one is MEDIUM in `macro_calendar._STATIC` (e.g. :220-226) and the tab keeps only `impact == MC_HIGH` (app.py ~49604). In scope: NFP, CPI, FOMC, GDP.
- **The post-event verbs bypass their owners:** ADD (macro_playbook.py:763-768) checks only sector move, score and signal (not the S&P 500 trend hold, the G-07 macro hold, `NEW_BUY_LEVERAGE_STOPGAP_X`, the single-name ceiling); PROTECT's "trim 25–50% if stop is hit" (:783) contradicts the stop as a full conditional exit (F-337); WATCH "tighten stop" (:789) and HOLD "trail your stop up" (:771) are stop instructions outside `held_stop`.
- **Condition texts disagree with the bands:** NFP base "±30K" vs band 20; CPI "0.1pp+" vs 0.05; GDP bear "0.5pp+" vs 0.3. NFP bull "+200K+" (:68) and bear "below 100K" (:93) are absolute levels (the bear text reads true at +60K every month). CPI conditions name core CPI (:109, :134); the app reads headline CPI YoY.

## Options weighed (planner; owner chose E)

| Option | Why not (structural) |
|---|---|
| A. Actual vs previous print | Wrong reference: markets react to the gap from the forecast. CPI headline YoY moves on base effects known in advance; NFP month-to-month change is mostly sampling noise and "previous" is the revised figure; GDP quarters swing several pp; FOMC's monthly average lacks the decision. |
| B. Market reaction to ~10:00 ET | No fixed 10:00 snapshot in the app (only a view-time S&P change, futures, SPY open/current); the verdict would change on every refresh; nothing before 09:30; FOMC needs 15:00–16:00 and the press conference reverses moves; other news in the window; the sign depends on the regime (strong NFP often sells off in a rate-cut regime). |
| A + B agree | Two weak regime-dependent proxies agreeing is not validation; adds all of B's cost. |
| C. LLM reads headlines | LLM optional by principle; needs its own eval. |
| D. Paid consensus feed | The only honest auto route for NFP / CPI / GDP; Finnhub and FMP appear to charge for the economic calendar (unverified with the owner's keys). Owner: not now. |
| **E. No auto verdict, no stale baseline** | Chosen. The owner still picks about 3 HIGH events a month. |
| S. Shadow-measure the proxies ~6 months | Needs a table; possible later on top of E. |

## Owner answers (2026-12-15)

1. **Option E.** Delete the NFP baseline; the consensus box starts empty; a typed forecast is the only route to a verdict, and only when FRED's actual is this release's month; FOMC never auto-decides (no consensus box); a plain month-labelled change line, never a verdict.
2. **Bands keep the code values** (NFP 20K, CPI 0.05 pp, GDP 0.3 pp; PPI 0.1, Retail 0.2 unreachable, kept), moved to constants.py; the condition texts are generated from the constants.
3. **Verbs point to their owners:** ADD becomes a Tailwind note pointing to 📈 Analysis / Grow Today; PROTECT / WATCH / HOLD keep the warning and drop the trim size and stop instructions, pointing to the sell and stop checks on 🏠 Act Today.

4. **(later the same evening, after a values check)** The post-event tiers reuse the pre-event constants so each verb means the same on both tabs: TAILWIND = `MACRO_OPP_BULL_MOVE` 1.5 and `MACRO_OPP_SCORE` 68 (was 2.0 and `COMPOSITE_BUY` 65); PROTECT = `MACRO_PROTECT_BEAR_MOVE` 1.5 (was 2.0) with `MACRO_WATCH_MED_WEIGHT` 8.0; WATCH = `MACRO_WATCH_BEAR_MOVE` 1.0; a new `MACRO_TAILWIND_MENTION_MOVE` 1.0 for the bull HOLD tier and the pre-event "If beat" rule. Why: every tier is compared against the hand-written `_SCENARIOS` sector moves, which were never measured, so no value can be called correct yet; one definition per verb is the defensible interim. Later: measure the sector moves against real release-day sector-fund moves and set the tiers from that, at the signal-calibration review (~2027-02-15).
5. **Jobs band 20K → 50K** (`MACRO_POST_NFP_BAND_K`): BLS's 90% sampling band on the monthly payroll change is about ±100K, so ±20K read ordinary sampling noise as Beat / Missed; 50K is about half that band (a judgement, not a market standard). CPI 0.05 pp stays (it reproduces BLS's one-decimal rounding against a one-decimal forecast); GDP 0.3 pp stays (no evidence either way).

## Chunks

**C1 (Opus review; constants.py + macro_calendar.py are gate files).** The band constants (+ architecture.md constants rows); `_SCENARIO_THRESHOLDS` built from them with `implied_base` and its fallback deleted and FOMC removed; the `_REGIME_NOTES` CPI / FOMC swap; `macro_playbook.py` added to `_GATE_FILES` (+ docs/review-policy.md reason). With no baseline the existing app code already renders an empty consensus box (CPI exercises `value=None` today), classify returns None and the manual selector shows, so NFP can no longer auto-call bear → PROTECT. Tests first: NFP with no consensus → None (fails today; rewrite tests/test_macro_playbook.py:332-334 and the 165 comments); consensus None → None for every event; band edges read from the constants; FOMC → None with any consensus; regime-note key semantics under each regime (fails today).

**C2 (Opus review).** Proposed new pure module `stock_analyzer/post_event_verdict.py` (`decide(event, consensus, today)` → scenario / basis / withheld reason / badge / basis text / selector index / show_regime_note / consensus_input / change_line; `expected_period(event_name, ev_date)` via `fred_periods`), added to `_GATE_FILES`; app.py Post-Event tab render-only; the verb routing (owner Q3) and the post-event tier constants (sector move 2.0 / 1.0 / −2.0 / −1.0, weight 8.0; pre-event :494 / :500 / :426; noise floor 0.1 at :565 / :757 as allowlisted plumbing); the "In-Line (~165K)" label and the NFP / CPI condition texts built from constants; wording (planner §6: basis stated, no time or cause claims); FOMC copy replacing the "Refresh calendar" warning; empty-state text drops PPI / Retail; requirements F-row (next free F-ID), User Guide (app.py ~50603), docs/user-manual.md. AST wiring test pins both ends.

**C3 (docs, no review).** Register: PostEventAuto closed; new rows RegimeNotesInverted (closed by C1) and FomcActualIsMonthlyAvg (calendar card wording, M); name-only L rows (PPI / Retail unreachable config; `_SCENARIOS` model table outside constants; "before adding" text :502-503; `post_rules_caption` "check pre-market" after the open). shipped-log, queue, CLAUDE.md queue line, memory.

## Time context (after C2)

Before release: not on the tab (`is_done`). 08:30 release before / after the open: change line + "no forecast" basis, blank selector; typed forecast → verdict if FRED's period matches. FOMC: always manual, one basis line. Weekend / holiday / days later (7-day window): same; NFP previous labelled as revised. FRED late: period mismatch → no change line, no verdict. No FRED key: no actual.

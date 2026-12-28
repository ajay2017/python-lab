# Grow Today on a day it isn't buying (round (b))

**Status:** COMPLETE 2026-12-01: C1 `a09f9cd7`, C2 `0ca886a2`, C3 `49a9219a` all shipped and pushed (Opus reviewed each), C4 docs done (register closed: GrowReadyUnsized, ScorecardBudgetDash, AfterCloseNoHold, HomeToneAfterClose, HeroToneVsTrendHold, TrendHeldCardsGreyed, TrendHeldOtherHidden, UnsizedCardGoColour, PicksBannerNoneGreen, CorrUnreadReasonNarrow, TrendUnreadCacheWording; siblings open: WatchlistAfterCloseSized, OwnHoldDropsTrendClause, AddsPausedAfterCloseLabel, WatchlistGrowSizedNoteUnsized, ToneExceptNoReadAt, HeldFlatOverflowHeaders, HeldCardTidy, TrendAsOfEveningWording; §1.8 footnotes in entry-regime-check.md and gate-suppression-ledger.md dated 2026-12-01). Live legs still to see: docs/live-checks.md. Earlier status: DESIGNED 2026-12-01 (planner, Opus 5.5 `claude-opus-5-5`, read at HEAD `d1c155d3`): **PROCEED WITH CHANGES.** Not built. Rows: GrowReadyUnsized (+ ScorecardBudgetDash and the A1 trend-box addendum), AfterCloseNoHold (owner fix (a), 2026-11-30), HeroToneVsTrendHold and TrendHeldCardsGreyed (+ TrendHeldOtherHidden) (owner 2026-12-01). **C3 SHIPPED 2026-12-01 `49a9219a` (Opus FIX-FIRST overflow wording → SHIP; pushed after the close). C4 docs next.** **C2 SHIPPED 2026-12-01 `0ca886a2` (Opus SHIP first round; pushed mid-session on the owner's go).** **C1 SHIPPED 2026-12-01 `a09f9cd7` (pushed 09:17 ET before the open; Opus FIX-FIRST → SHIP).** C2 / C3 next (build during the day, push after the close). **Owner 2026-12-01: C0 mockup APPROVED as shown; Q1–Q10 = every recommended default.** Build C1 → C2 → C3 after the close, push before the next open. Earlier next-step text: the owner approves the C0 mockup (`docs/mockups/2026-12-01-grow-not-buying-day-mockup.html`) and answers Q1–Q10 (§2); the build runs after market hours (owner 2026-12-01: no change during market hours, finish before the next open).

**Design verdict (planner):** sound, **no `constants.py` change**. The four rows share one statement layer, and the after-close hold fits inside the existing `tone_not_today` hold with no `daily_briefing` / `cron_runner` edit.

**Planner's changes to the ask:**
1. **`scan_freshness` stays as is.** Its rule (owner U6: today's post-open scan stays fresh until midnight, `scan_freshness.py:4-11`) answers "are the scan's prices today's?", which after the close they are. The after-close hold is a "can you act now" hold, so it belongs in `tone_freshness._not_today_hold` (~245), the early return Grow Today already takes pre-open (`daily_briefing.py:1450`, `:1601`).
2. **📋 Watchlist / 📈 Analysis sizes after the close are not changed this round** (Q1): it would alter the pre-registered `enter_now` population before the ~12-15 read.
3. **A1's `trend_hold.also_clause` (~202) is false on an after-close day and is reworded.** `market_trend.as_of_session` reads the session before today all day (`market_trend.py:348-356`), so after the close the next session's trend check reads today's close; "new entries stay held after this clears" would be a forecast.
4. **Greyed trend cards come from a new display-only key.** `trend_hold._held_item` (~232) keeps identity fields only; ledger lists stay exactly as they are.
5. **No edit to `budget_view` / `hold_reasons`** (A2 owns them); the new view reads `budget_view.risk_footer` (~363) and `unsized_reason` (~358) read-only.
6. **The redeploy headline judges "now", not only its tone read:** a page's tone read from just before the close can be reused up to 30 minutes (`TONE_HOME_READ_MAX_AGE_MINUTES` = `BRIEF_AUTO_REFRESH_MINUTES` = 30, constants.py:1709, :1720).

**Correction to the brief:** G-37g rows are written by both the 09:45 cron (source `cron`) and 🏠 Home builds (source `app`) (`app.py:8789-8809`, `gate_ledger.py:4`); `enter_now_readout.ledger_held_calls` doesn't filter on source (`enter_now_readout.py:290-308`).

---

## 1. Design

### 1.1 One shared view, in three layers so the holds keep their owners

| Layer | Module | Decides | `_GATE_FILES` |
|---|---|---|---|
| Time | **NEW `stock_analyzer/session_phase.py`** | `phase(now_et)` → `{"phase": "pre_open" \| "open" \| "after_close" \| "closed_day" \| "unknown", "session", "close_et", "next_session"}`. Open from `session_label.price_move_session` / `SESSION_OPEN`; close from `trade_entry_checks.session_hours(d)[1]` (`trade_entry_checks.py:252-275`: `NYSE_REGULAR_CLOSE_ET = (16, 0)` or `NYSE_EARLY_CLOSES`, e.g. `"2026-12-24": 13.0`). Plus `rerun_due(built_at, now_et, last_fired)` for the watchdog | joins (147 → 148) |
| Hold | `tone_freshness.py`, `trend_hold.py` (owners), `macro_read.py` / `journal_read.py` (copy `phase`) | The after-close branch of `tone_not_today`; the trend clause after the close | already members |
| Statement | **NEW `stock_analyzer/entry_day_view.py`** | From the post-budget `grow_today` (holds decided, final sizes): header, banner, card one-liner, held cards, Today's Actions count, hero line, Analysis scorecard "—". Decides no hold | joins (→ 149) |

Toward `decision-consistency.md` Phase 1: `entry_day_view.SURFACES` (grow_header, picks_banner, pick_card_one_liner, held_cards, todays_actions_count, hero_line, analysis_scorecard_shares) for Phase 1's `decision_surfaces.py`; also the Grow Today seed of Phase 2's one call per name per day.

`day_state(grow, *, tone, called=False)` → JSON-safe, never raises: `state` (`offline` / `held` / `protect` / `buying` / `buying_partial` / `buying_unsized` / `no_setups` / `unknown` = sizes couldn't be totalled, never "ready"); `hold_kind` (`pre_open` / `after_close` / `closed_day` / `earlier_day` / `tone_unread` / `macro_unread` / `trades_unread` / `trend` / `trend_unread`); `also_trend`, `hold_reason`, `hold_clears`; counts `n`, `n_sized`, `n_picks`, `n_picks_sized`, `unsized_reason`; statements `header`, `count_text`, `picks_banner {text, muted}`, `show_per_idea_caption`, `held_heading`, `hero_line`. Helpers: `card_one_liner(item, day)`, `held_card_view(item, kind, day)`, `display_grow_for_disclosures(grow)` (render-only copy), `scorecard_no_size_text(status, called)`.
- **Sized = the risk footer's rule** (finite `sizing.shares` > 0); a test pins `n_sized == budget_view.risk_footer(...)["n_sized"]`. Risk_footer's crash path (`n_setups` 0 while the list has setups) → `unknown`, never "ready". `grow` None → `offline`, every text None.
- **No new `st.session_state` cache:** computed per render from `_db_grow` (`app.py:10325`, post-budget) once and passed to the hero, Today's Actions and Grow Today. The watchdog's once-per-flip marker is a UI control key, not a portfolio-derived cache (no `coord_freshness` entry).

### 1.2 The after-close hold (AfterCloseNoHold, owner fix (a))

- `_not_today_hold(read_et, today_d, now_et=None)`: in the branch that today returns None (`tone_freshness.py:250-252`), when the read is from today's session, `t = now_et` if given (aware) else `read_et`; if `t >= session_close(today)` → hold with check `tone_not_today` (so the macro / journal merges, `hold_reasons.adds_paused_label` ~129 "Adds held until the market opens (n)" and `gate_ledger` ~155-157 extend with no edit), new key `phase: "after_close"`, reason "today's session has closed", clears `f"on {_day_text(next)} after the open"`, banner from the existing template (~274): "⏸ No new picks, ETF picks or adds yet: today's session has closed. They return on Wed Dec 2 after the open." Every not-today hold gains `phase` (`pre_open` / `closed_day` / `earlier_day` / `after_close`); `macro_read.grow_hold` (~67) and `journal_read.grow_hold` (~53) copy it as they copy `session`.
- **Boundary:** at or after the close (16:00:00 holds, 15:59:59 doesn't); converted to ET first; `session_hours` localizes, so DST is right.
- **Fail direction:** an exception in `grow_entry_hold` already → `_unread_hold()` (~333-334, closed). `redeploy_grow_hold`'s `except: return None` (~310-311) fails OPEN today; this round returns an unread-style hold instead (reviewer to confirm).
- **No `daily_briefing.py` / `cron_runner.py` / `headless_alert_engine.py` edit.** The cron sets `tone_read_at = datetime.now(_ET)` (`headless_alert_engine.py:769`), so a forced / late after-close cron run is held the same way; 09:45 / 11:30 run before the close (11:30 before a 13:00 half-day close).
- **Rec rows:** the early return leaves `new_picks` / `add_positions` / `overflow_picks` empty (`daily_briefing.py:1464-1487`), so an after-close Home build writes no `new_pick` / `add_winner` / `overflow_pick` row (`app.py:8701-8782`) and no ledger row (`gate_ledger.py:155-157`; `_FULL_EVALUATION_HOLD_CHECKS = ("trend", "trend_unread")` :111): as pre-open.
- **Bear + after close:** the bear branch stands (`daily_briefing.py:1503`, before the not-today return :1601), as pre-open: G-23 app row and the Protect message unchanged.
- **Unread + after close (and pre-open):** unread still binds (`daily_briefing.py:1499`; the cron's red lane stays, `cron_runner.py:516-530`), but `_unread_hold(also=phase_hold)` merges the time clears when `tone_read_at` is an aware datetime: "They return once the S&P 500 read succeeds, and on Wed Dec 2 after the open". The app's failed-read path with `_sp_row is None` sets `tone_read_at` (`app.py:8258-8261`); the except path (:8264) doesn't, so no merge there (named sibling).
- **Memo signature:** add `session_phase.phase(_now_et())` → `(phase, session)` beside `price_move_session` (`app.py:7802`); `_SYNTH_SCHEMA_VER` 48 → 49 (:7762).
- **HomeToneAfterClose (fixed here):** `_brief_freshness_watchdog` (`app.py:9905-9921`) reruns only pre-market or while open. Before that gate: `if session_phase.rerun_due(_brief_built_at, now, last_fired)` → bump the nonce and rerun, once per (built_at, phase), respecting `_refresh_gate("data")`. `_brief_built_at` is set only on success (:8450), so without the once-per-flip guard a failed rebuild would loop every 60 s.
- **`redeploy_grow_hold(home_hold, tone_state, today, now_et=None)`:** a Home `tone_not_today` hold meets the page's own `own = _not_today_hold(page_read, today, now_et)`: `own` None (post-open read before the close) → None, as today; `own["phase"]` differs from Home's → `own` (a cached pre-open Home hold seen at 20:00 now says "on Wed Dec 2 after the open"); else Home's (keeps its trend `also_check`). No Home hold → `own`, keyed on now. Callers `app.py:13762`, `:19198` pass `now_et=_now_et()`.
- **`price_move_session` unchanged** (after the close a quote's move is still today's): `move_when_phrase`, ToneNoAge (`home_read_state`) and Watchlist / Analysis paths untouched.

### 1.3 Card wording

- `signal_reconciliation.py:246` and `:252` share "Cleared to act within position-sizing rules." → export as `GO_TAIL` (mechanical; text byte-identical).
- **The 09:45 email doesn't carry this phrase**: it is only in `signal_reconciliation.py`, rendered only by `app.py:11625`, `:11794`; the cron reads `verdict == "go"` only (`cron_runner.py:2603`, `:3170`); `notify.render_buy_picks_email` (~784) has its own copy. Swap at render only.
- `card_one_liner(item, day)`: sized → unchanged; unsized → `GO_TAIL` → "Cleared every check, but not sized today: {reason}." (reason from `budget_view.unsized_reason`; generic "no size" → "…not sized today."); held card → `GO_TAIL` → "Not a buy today: {hold reason}."; a one-liner without `GO_TAIL` ("verify" verdict) unchanged when unsized, held sentence appended when held. Inline reason over "(see the note below)" (Q5): a sizing dict with no flag has no note below.

### 1.4 Order when several holds apply

| Combination | Binding banner | Trend wording | Ledger | Hero line |
|---|---|---|---|---|
| tone unread + after-close / pre-open | `tone_unread`, time clears merged | n/a | none | none (the card's own note, `tone_freshness.py:422`) |
| bear + after-close | bear branch (as pre-open) | caption under Protect (Q3) | G-23 app row (as today) | trend clause if the trend holds |
| bear + trend | bear (A1 U9 kept) | **new display caption (Q3):** "Also held by the market trend: the S&P 500 is {label} (as of {close}); that hold clears {_CLEARS_HOLD}." | G-23 only, no G-37g | trend clause |
| macro / journal unread + after-close | existing merge (clears + session + `phase`) | after-close variant | none | "New entries held: {reason}." |
| after-close + trend | after-close hold | **after-close variant:** "Also held by the market trend: the S&P 500 read {label} (as of {close}); that hold clears {_CLEARS_HOLD}." Never "stay held after this clears" | none (early return) | after-close reason + trend clause |
| pre-open / closed day + trend | unchanged (A1 clause true: next session reads the same as-of) | unchanged | none | pre-open reason + trend clause |
| trend alone, open session | **ONE** `st.info` (the `grow_hold` banner); the bordered duplicate dropped | greyed cards | G-37g as built | "New entries held: S&P 500 trend is Falling (as of Mon Nov 30 close)." |

`apply_to_grow` picks the variant from `entry_hold.get("phase") == "after_close"`.

### 1.5 Grow Today on a trend-hold day (TrendHeldCardsGreyed + TrendHeldOtherHidden + the A1 addendum)

- New always-present keys: `apply_to_grow` adds `trend_held_pick_cards` / `trend_held_add_cards` = the original pick / add dicts minus `sizing`, `[]` on every other path. `trend_held_picks` / `_adds` / `_other` unchanged.
- **One box:** `_render_grow_trend_held` (`app.py:11008-11032`) no longer prints `trend_hold.banner` (~389); its "N name(s) would otherwise be Ready" (~397) stays on the Watchlist only. Headings from a new `trend_hold.grow_held_heading(kind, n)`: "Would otherwise be today's picks ({n}) — no size, not buy calls" / "Would otherwise be today's adds ({n}) — no size, not buy calls".
- **Greyed card** built in app.py from `entry_day_view.held_card_view` (raw strings); every interpolation via `_safe_text(...)` (`util.safe_text` escapes HTML plus `$ [ ] \ \``, `util.py:599-614`), colours as fixed palette literals via `_safe_html`, so the antipattern gate credits the site (`check_antipatterns.py:294-345`, `:833`), no baseline growth, no LaTeX from a `$` in a thesis. No literal `**` inside the `<div` HTML. Shows: a "📉 Held — market trend" chip first, the score line, sector, verdict and conviction badges greyed, the swapped one-liner, the thesis, the R:R note text, ▶ Analyze (key `_gt_held_{tk}`). No size line, sizing captions, budget note or ⚔️ Debate. The normal cards (`app.py:11618-12010`, `12136-12288`) aren't refactored.
- **Overflow / flat-day names:** `display_grow_for_disclosures(grow)` returns a render-only copy with `overflow_picks` / `flat_day_held` restored from `trend_held_other` by `held_from`, passed only to `_render_grow_pacing_disclosures` (`app.py:10863`), so they render under `OVERFLOW_HEADER` / `FLAT_HELD_HEADER` (`hold_reasons.py:51`, `:53`). The rec-row writer keeps reading `_gt_today` (`app.py:8775`).
- `_SYNTH_SCHEMA_VER` 49 → 50.

### 1.6 HeroToneVsTrendHold

`hero_line` from `day_state`, rendered inside the tone card (`app.py:10362`+) like `note`, via `_safe_text`. On any whole-day hold except tone-unread (Q4): "New entries held: {binding reason}." + " The S&P 500 trend also holds them ({label}, as of {close})."; bear days: only the trend clause. Text from `trend_hold` (label text / `HOLD_LABELS_TEXT` ~54-55). The label "📈 Growth Mode — Markets Up" (`tone_freshness.py:426`) stays as the day's move.

### 1.7 GrowReadyUnsized / ScorecardBudgetDash

- **Header** (out of `grow_header_view` ~379-389 into `entry_day_view.header`; R:R clause and GrowClearedNoPicks `n > 0` kept): none sized → "Cleared all 5 portfolio checks, but none has a size today ({reason})."; some → the existing sentence + " {k} of {n} not sized today."
- **Banner** (`app.py:11513-11525`, picks scope): some sized → existing text + " {k} of {n} have no size today; each card says why." when not all; none sized → "… all cleared. None has a size today ({reason}); listed for reference, not as an entry today." in muted colours (Q10).
- "Each size is at most that idea's own maximum…" caption (`app.py:11529-11534`) only when a pick is sized.
- **Today's Actions** (`app.py:10459`, wraps `grow_count_text`): "{n} Grow Today (none sized)" / "{n} Grow Today ({k} sized)" (Q8).
- **Scorecard** (`app.py:28270`): the not-held branch reads `_an_bplan["results"][T]["status"]` (`app.py:28125`, `budget_view._ps_result` ~511). `scorecard_no_size_text`: `BUDGET_EXHAUSTED` → "— (no size today: budget used)"; called → "— (no size today: net capital at or below zero)" (`daily_budget.CALLED_REASON`); `BUDGET_UNKNOWN` → "— (no size today: budget couldn't be checked)"; else "—".

### 1.8 Measurement

- Pre-registered `enter_now` population: **unchanged** (Watchlist and the 09:45 cron untouched).
- Exploratory `new_pick` lane, the G-37g union, `overflow_pick` rows, app-source ledger rows: after-close Home builds stop writing them. G-32 shadow is cron-only (`cron_runner.py:2753-2755`): unaffected. Signal-calibration Phase 1 (09:45 cron capture): unaffected. Self Track Record: a buy after an evening-only pick reads self-initiated (`SELF_TRACK_MATCH_LOOKBACK_DAYS = 3`). C3's cards are display-only (tests prove rows identical).
- **Footnote for `docs/plans/entry-regime-check.md` §4 "Population events"** (date at the C1 push): *2026-12-0X, AfterCloseNoHold* (`<C1 sha>`, `docs/plans/grow-not-buying-day.md`; owner fix (a) 2026-11-30): on a trading day at or after its close (`trade_entry_checks.session_hours(d)[1]`: `NYSE_REGULAR_CLOSE_ET` (16, 0), or the `NYSE_EARLY_CLOSES` half-day close), 🏠 Home's Grow Today holds every pick, ETF pick and add exactly as before the open (`tone_not_today`, phase `after_close`). (i) The pre-registered `enter_now` population is unchanged (📋 Watchlist and the 09:45 cron untouched). (ii) The exploratory `new_pick` lane loses evening-only names: a Home build after the close writes no `new_pick` / `add_winner` / `overflow_pick` row and no G-37g row (an early-return day ledgers nothing), so a name first surfaced by an evening re-score on the closing price (APP, 2026-11-30, 8:44 PM ET) is no longer a call. Not random: it removes names that crossed the bar on the day's closing move, after the 09:45 / 11:30 lanes and any intraday visit. Split any `new_pick` / G-37g readout at this date. Criteria unchanged.
- **Footnote for `docs/plans/gate-suppression-ledger.md`** (next to its 2026-11-27 population event): **Population event 2026-12-0X (AfterCloseNoHold; criteria unchanged, precedent D10):** a 🏠 Home build at or after the session close (16:00 ET; 13:00 on a half day) holds Grow Today as before the open and writes no Grow Today gate rows (source `app`), except the G-23 bear-day row, which a bear tone still writes as it does pre-open. Cron rows are unchanged (the scan and intraday lanes run before the close). G-01 is app-only (F1), so a day whose only Home visits are after the close now has no G-01 rows, and app-source rows for every Grow Today gate thin on such days. Split app-source readouts at this date if a difference appears.

### 1.9 Renderer-mismatch risk

Held cards, the muted banner and the hero line are raw HTML: every interpolation `_safe_text` / `_safe_html`, no literal `**` inside a `<div` (the antipattern gate's UNSAFE_HTML_DYNAMIC and HTML_LITERAL_BOLD rules enforce both). Screenshot legs still required (memory `feedback_streamlit_renderer_mismatch`): a thesis with `$`, a held ETF card, the muted banner, the hero line.

---

## 2. Owner questions (recommended default in **bold**)

- **Q1** Hold 📋 Watchlist / 📈 Analysis sizes after the close now, or in BuyWindowSplit 2d by widening Q6 from "pre-open / weekend" to "outside the session"? **In 2d** (now would alter the pre-registered `enter_now` population before ~12-15); log sibling row WatchlistAfterCloseSized.
- **Q2** After the close (and pre-open) Grow Today shows leads only, no greyed evaluated cards. **Yes** (fix (a) "exactly like pre-open"); on a trend-hold day the greyed cards turn into leads at 16:00.
- **Q3** Bear + trend: keep U9's Protect-only Grow Today plus a display-only trend caption (no ledger change)? **Yes** (the existing caption "Tone flips to Neutral or Growth once SPY recovers…", `app.py:11184-11187`, implies entries resume with the tone; that caption was superseded 2026-12-28 by ToneFlipCaptionWrongRule: Grow Today now states the bear hold's real rule and when it lifts, from `tone_freshness.bear_hold_caption`).
- **Q4** Hero line scope: every whole-day hold, or the trend only? **Every whole-day hold except tone-unread**, worded from the binding hold.
- **Q5** Unsized card: inline reason or "(see the note below)"? **Inline.**
- **Q6** Unread + time hold: unread binds, time clears merged. **Yes.**
- **Q7** Greyed card contents as §1.5 (no Debate). **Yes**, confirmed in the C0 mockup.
- **Q8** Today's Actions "{n} Grow Today (none sized)". **Yes.**
- **Q9** Folds: TrendUnreadCacheWording **yes, in C1** (`_CLEARS_UNREAD`, `trend_hold.py:60` → "…re-checked within a few minutes when you open this page", matching `_cached_market_trend` ttl=300, `app.py:5029-5031`); CorrUnreadReasonNarrow **yes, in C3** (`corr_add_unread.py:46-47` → "…couldn't be built or read reliably"); TrendLabelTextDrift **no** (ledger reason text and append-only registry ids are measurement data); WatchlistUnreadTrendBannerGap **no** (Watchlist page; 2d rewires those cards); GrowClearedNoPicks already shipped `dafdd2f8` (`tone_freshness.py:379` `show_cleared = tone == "bull" and n > 0`), kept.
- **Q10** Banner muted when nothing is sized. **Yes.**

## 3. Plan (build after market hours)

0. **C0 mockup** (owner approval; memory `feedback_mockup_first_ux`): static HTML: greyed pick / ETF / add cards, the none-sized banner and header, the hero line, after-close Grow Today. No code.
1. **C1 `fix(grow)`: hold Grow Today after the close** (implementer; Opus reviewer): NEW `session_phase.py`; `tone_freshness.py` (after-close branch, `phase`, `_unread_hold(also=)`, `redeploy_grow_hold(now_et)` + fail-closed except); `trend_hold.py` (after-close clause variant, `_CLEARS_UNREAD`); `macro_read.py`, `journal_read.py` (copy `phase`); app.py (signature term, `_SYNTH_SCHEMA_VER` 49, watchdog, redeploy callers); `_GATE_FILES` + `docs/review-policy.md`; tests; requirements G-34 / Grow Today F-ID; User Guide; dated amendment to the C4 spec timing table (`entry-fail-closed-c4-spec.md` ~71 "Home 15:00, page 16:30"); both §1.8 footnotes; bug-register AfterCloseNoHold + HomeToneAfterClose.
2. **C2 `fix(grow)`: say when a Grow Today pick has no size** (new decision surface; implementer; Opus reviewer): NEW `entry_day_view.py` (counts, header, banner, `card_one_liner`, count text, scorecard text, `SURFACES`); `tone_freshness.grow_header_view` drops `show_cleared` / `cleared_text` (tests move); `signal_reconciliation.py` `GO_TAIL` (mechanical); app.py (11128-11151, 11513-11534, 11625 / 11794, 10459, 28262-28270); `_GATE_FILES` + review-policy; tests; requirements; User Guide. No Brief shape change, no schema bump.
3. **C3 `feat(grow)`: trend-held names as greyed cards; one trend box; hero line** (implementer; Opus reviewer): `trend_hold.py` (card keys, `grow_held_heading`); `entry_day_view.py` (`held_card_view`, `display_grow_for_disclosures`, `hero_line`); `corr_add_unread.py` (Q9); app.py (11008-11032 replaced, 11158-11180 held path, tone card ~10362); `_SYNTH_SCHEMA_VER` 50; A1 test updates (`tests/test_trend_hold_a1.py:548` `_NEW_KEYS`); requirements; User Guide. Trailers: `Design = planner (claude-opus-5-5): PROCEED WITH CHANGES`, `Build = implementer (…)`.
4. **C4 docs** (lead; policy text): shipped-log; bug-register rows closed (GrowReadyUnsized, ScorecardBudgetDash, AfterCloseNoHold, HomeToneAfterClose, HeroToneVsTrendHold, TrendHeldCardsGreyed, TrendHeldOtherHidden, folds) and siblings opened (§4); CLAUDE.md queue; `docs/live-checks.md` legs; this Status line; memory.

**Golden / schema:** `_SYNTH_SCHEMA_VER` 48 → 49 (C1) → 50 (C3); update the pins (`tests/test_entry_holds_a1_wiring.py:456-458`, `tests/test_chunk7_render.py:53`, grep every test naming `SYNTH_SCHEMA`, ~10 files). `tests/fixtures/grow_today_golden.json` must **not** change (its contexts have no `tone_read_at`; `grow_entry_hold` returns None for a legacy context, ~330-331): a diff there is a bug. `llm_requests_golden.json` unaffected (`GO_TAIL` byte-identical).

## 4. Risks / coordination

- **A2** (budget / `hold_reasons` / notify / `daily_budget` / `cron_runner._rec_budget_state`): no shared edits; A2's `called_by: leverage` changes the unsized reasons the view reads, so add `entry_day_view.scorecard_no_size_text` to A2's sibling list. Build this round before A2.
- **BuyWindowSplit:** Part 0 edits the app.py User Guide too (serialize, re-check `git status`); Part 1 owns the email's unsized wording (`notify.py:59` `_budget_notes`, `:784`); Part 2's lane cards must be counted in the view's `n` / `n_sized` and `trend_held_watchlist` rendered via `held_card_view`; 2d carries Q1.
- **decision-consistency Phase 1:** registers `entry_day_view.SURFACES`; its ratchet should pin "ready to enter" and `GO_TAIL` to `entry_day_view` / `signal_reconciliation` only.
- **signal-calibration Phase 1:** a 09:45 cron capture in other files; no interaction.
- **12-15 / 01-07 reads:** pre-registered population unchanged; the gate-ledger look (~12-10) needs the footnote dated before it.
- **Watchdog:** one extra rebuild per open Home tab at 09:30 and at the close, bounded by the `load_all` TTL and `_refresh_gate`.
- **Siblings named, not fixed:** `budget_view.py:557-558` `_gt_result(mirror=False)` returns `GROW_TODAY_SIZED_NOTE` "Sized in Grow Today today — see 🏠 Home" even for an unsized Grow Today ticker (new row WatchlistGrowSizedNoteUnsized, retired in 2d; A2 file); the 09:45 email's unsized copy (BuyWindowSplit Part 1); Watchlist / Analysis sizes after the close (Q1, 2d); the app.py except-path context without `tone_read_at` (`app.py:8264`): no time merge; pages mirroring a cached 15:00 Grow Today after the close (2d).

## 5. Tests the build must include

**C1 time-context matrix** (`_not_today_hold` / `grow_entry_hold` / `session_phase.phase`):
- Regular day Tue 2026-12-01: 09:29:59 pre_open; 09:30:00 None; 15:59:59 None; **16:00:00 held**; 20:44, 23:59:59 held; clears "on Wed Dec 2 after the open".
- Half day Thu 2026-12-24 (13.0): 12:59:59 None; **13:00:00 held**; 15:30 held; clears "on Mon Dec 28 after the open" (12-25 holiday). Fri 2026-11-27 13:00 → "on Mon Nov 30 after the open".
- Holiday eves: Wed 2026-11-25 16:00 → "on Fri Nov 27 after the open"; Thu 2026-12-31 16:00 → "on Mon Jan 4 after the open" (2027-01-01 in `NYSE_HOLIDAYS`).
- DST: Mon 2026-11-02 21:00:00Z held, 20:59:59Z not; Fri 2026-10-30 20:00:00Z held, 19:59:59Z not; Mon 2026-03-09 20:00Z held.
- Weekend: Fri 2026-12-04 16:30 → after_close, "on Mon Dec 7 after the open"; Sat 10:00 → closed_day (as today); a Brief built Fri 16:30 then Sat → `rerun_due` True and a different signature term; a Fri 23:59:59 read on Sat → earlier-day branch.
- Bad input: a naive / garbage read → unread (closed); `session_hours` raising → unread hold.
- Agreement property: over a minute grid on all the days above, `_not_today_hold(t, t.date()) is None` ⇔ `phase(t) == "open"`; `session_hours(d)[0].time() == SESSION_OPEN`.
- Full Brief: `_grow_today` / `build_daily_briefing`, bull tone, picks available: read at 16:00 → every list empty, `entry_hold.phase == "after_close"`, `build_suppression_rows(grow, source="app", tone="bull") == []`; bear at 16:00 → bear branch + one G-23 row; 15:59:59 control → fully evaluated; `compute_morning_picks` with an after-close context → no picks (no cron `new_pick` row).
- Merges / wording: `_unread_hold` merged clears after close and pre-open; macro / journal merge copies `phase`; `apply_to_grow` on an after-close day → the after-close variant (never "stay held after this clears"), no trend rows, card keys `[]`; pre-open variant unchanged; `_CLEARS_UNREAD` new text (update `tests/test_trend_hold_a1.py:734`).
- Redeploy: all six §1.2 cases, incl. a Home build at 15:00, page read 15:55, `now_et` 16:20 → held; an exception → fail-closed hold.
- `rerun_due`: 15:58 → 16:00 True; 16:01 → 16:05 False; same (built_at, phase) already fired → False; naive → False; 09:20 → 09:31 True; half day 13:00 True.
- AST pins (both ends): `_synth_sig` contains `session_phase.phase(`; the watchdog calls `rerun_due`; both redeploy callers pass `now_et=`.
- "Trade logged a day late" leg: a held day's view counts are 0 whatever trades are logged; the next session's budget (`buys_on_et_day`) unchanged (existing-test regression check).

**C2:** sized rule (shares NaN / 0 / None unsized; "3" / True count as sized, matching `risk_footer`'s `_num` coercion per §1.1 (corrected 2026-12-01 at the C2 review); `n_sized` equals risk_footer's; crash path → `unknown`, no "ready"); header none / partial / all sized, R:R clause kept, `n == 0` → None, held / flat / bear → None; banner picks scope, muted when none sized; `card_one_liner` sized byte-identical, no `GO_TAIL` unchanged, "no size" reason omitted, called + exhausted wording, an **unsized ETF pick** (memory `feedback_reused_gate_check_funds`); `GO_TAIL` pin in both go branches; count text; scorecard statuses; AST: app.py reads the cleared line only from `entry_day_view`, and "ready to enter within your sizing rules" no longer appears in app.py.

**C3:** card keys always present, the originals minus `sizing` only, input not mutated, `json.dumps` passes, `trend_unread` same keys; invariance: `build_suppression_rows`, `budget_view.collect_candidates` (== []) and `g32_shadow.build_shadow_rows` identical with and without the card keys; `display_grow_for_disclosures` restores by `held_from`, never mutates; `held_card_view` hold reason from `trend_hold`, "Weakening" not typed in `entry_day_view`'s source; `$`, `<script>`, `**` in a thesis stay raw in the view and are escaped at the sink, no new UNSAFE_HTML_DYNAMIC / HTML_LITERAL_BOLD baseline entry; the Grow Today path no longer calls `trend_hold.banner(`; `grow_held_heading` has no "Ready"; `hero_line` for every hold kind, tone-unread → None, clear / not wired → None, bear + trend; CorrUnreadReasonNarrow new string (update `tests/test_corr_add_unread_a1.py:63`).

**Live checks (screenshot):** C1 the first evening after the push (Home after 16:00 held; no "⏱ First surfaced" after 16:00 on a new name); C2 a budget-used day (header, banner, card); C3 the next trend-hold session (greyed cards, one box, hero line), plus a weekend visit after a Friday close.

# One buy check on every buy surface — Batch 4 plan (decision-leak sweep 2026-11-28)

**Status:** SHIPPED 2026-11-29 (`fix(buy-check)`, F-324; implementer Sonnet 5.5 in two passes; Opus FIX-FIRST (the stale-add text said "open 🏠 Home to rebuild it", false after the close: now "use 🔄 Refresh Signals on 🏠 Home") → confirming round; follow-ups in bug-register RedeployBuyCheckTidy; next Batch 4b AnalysisSizesHeld). Was: DESIGNED 2026-11-28 (Opus planner, `claude-opus-5-5`, verdict **PROCEED** with two changes: one new pure module decides the per-ticker check and `redeploy_call` only renders it, failing closed on a missing / mismatched result; tone stays with the existing posture + `grow_hold` logic, so owner rule #14 is untouched). **Owner took every default Q1–Q6 on 2026-11-29** (as listed below; Q1 AnalysisSizesHeld = its own follow-up commit, Batch 4b, after this batch). One commit, `fix(buy-check):`, Build = implementer, Opus review. Source: `docs/reviews/2026-11-28-decision-leak-sweep.md` Batch 4.

## New findings from the design pass (HEAD dc0c0f46)

- **RedeploySoldToday** (new, confirmed): neither redeploy pool excludes a name sold today. Home's pool comes from `_held_set` = priced `port_df` tickers (app.py ~13419); Signals uses `portfolio.diversification_recommendations` with `held_tickers` from `port_df` (portfolio.py ~2311). `redeploy_call` never reads the journal; Grow Today removes sold names (`_act_blocked |= sold_today`, daily_briefing.py ~1067). The headline can call a same-day buy-back.
- **RedeployIntoUnpricedSector, self leg** (now confirmed): `build_portfolio_df` drops an unpriced holding (`no_price_data`, portfolio.py ~538-560), so both pools treat it as not held and it can return as a "new" candidate. Sector leg real on both: Signals ADD recs include 0% sectors (a sector whose only holding is unpriced reads empty); Home's `under_sectors` (risk_advisor.py ~842) lists only sectors with a priced holding. Signals is the frequent path; Home's redeploy runs only under a sector Hard Cap card.
- **Missing-bundle leg** is unreachable today (both callers skip a candidate with no bundle) but the contract is fail-open (`bundle=None` → hold None → entry called); fix it in the contract.
- **HomeBundleAddAge** confirmed: `sizing_path.held_add_verdict` (~317) has date + epoch legs, no age leg. The memo's `built_at` is a bare "HH:MM" string (app.py ~8848), so the age must come from `_market_context["tone_read_at"]`.
- **JournalNoteFitHolds** confirmed (entry_eligibility.py ~737-748).

## Behaviour

Rule: an "entry" headline on an open posture calls an entry only when Grow Today has no whole-day hold AND the new check returns `pass` for the same ticker. Otherwise ⚠️ warning text: "**T** (Sector) clears the Buy gate (score ≥ `COMPOSITE_BUY` · R:R ≥ `RR_ENTRY_MIN`:1) on its own numbers, but it isn't called as an entry here. {sentence} It returns {clears_when}." The stale ("its data needs a refresh (…)"), crashed-check ("its data couldn't be checked") and C3b earnings texts stay word for word (tests pin them). No sentence may contain `$` or `**`.

1. **RedeployNoBetaGate:** `beta_fit_gate.decide(port_beta, ticker_beta = bundle risk_metrics beta, fit_state)`, the same read Grow Today and the Watchlist use.
   - Blocked: "Your book's beta is 1.60, above the 1.4 limit, and T's beta is 2.10 (over 1.8), so this buy would add to the book's market sensitivity. 🏠 Grow Today and the 📋 Watchlist apply the same check." Clears "when the book's beta is back at or under 1.4".
   - Couldn't check: "The portfolio-beta check couldn't run: {neither the book's beta nor T's could be read | the book's beta couldn't be computed | T's beta couldn't be read | your holdings couldn't be loaded and priced}. That's a reason to pause, not a green light." Clears "at the next Home build or scan that can read it".
   - Signals inputs come from Home's one build (one freshness per number): `_port_risk_cache` beta via `get_or_offline`, `fit_state(_last_held_tickers, _port_df_enriched)`. Home uses the same `{portfolio_beta, fit_state}` `_brief_beta_fit` gives Grow Today.
2. **RedeployIntoUnpricedSector:**
   - (a) The pool-exclusion set = every holding (priced or not) plus the frame's tickers (`held_tickers()`); backstop leg: "You already hold T; it couldn't be priced this run, so it dropped out of the book this list was built from."
   - (b) A candidate in an unpriced holding's sector is held by `sector_unpriced.decide(sector, fit_state["unpriced"], lane="pick" on Home / "watchlist" on Signals)`; sentence = that module's reason, clears = its own clears text.
   - (c) One caption under the section when any displayed candidate's sector is affected: "⚠️ {reason}. No {sector} name here is called as an entry until then."
   - `risk_advisor` unchanged → no memo change.
3. **RedeployHeadlineGates (news, missing bundle) + RedeployNoMacro + RedeploySoldToday:** `entry_eligibility.entry_check` with `checks=(check_stale, check_macro, check_news, check_earnings, check_journal)`; sector from `sector_fit.sector_gate_context`; macro map from `watchlist_run_ctx`; news from `curate_news_items({T: bundle})` as 📈 Analysis.
   - Macro G-07: "A HIGH-impact macro event is due for {sector}: {event}. New {sector} entries wait for the release."
   - Calendar unread: "The macro-event calendar couldn't be read, so an imminent release can't be ruled out."
   - News G-30: "Its recent news is negative ({c:+.2f} average across {n} headlines)." News that couldn't be checked does not hold (as the Watchlist).
   - Journal unread: "Your trade journal couldn't be read, so the app can't tell whether you sold T today."
   - Sold today: "You sold T today; the app doesn't suggest buying a name back the same day." Clears "on the next ET trading day".
   - No bundle: "Its data couldn't be loaded, so its buy checks couldn't run."
   - Signals macro events: Home's when Home was built today, else the live calendar under the shared `_wl_macro_cal_{date}` key.
4. **HomeBundleAddAge:** `held_add_verdict` gains required kwargs `home_ctx`, `now_et`; after the date / epoch legs an "add" is downgraded to "unknown" unless `tone_freshness.home_read_state(home_ctx, True, now_et)` is usable; "paused" / "not_called" pass through; a FAILED read reads the brief's `entry_hold` when it carries one, else "unknown" with "Grow Today couldn't read the market for this build, so its add call isn't available — use 🔄 Refresh Signals on 🏠 Home to rebuild it." (never the false "Not an add candidate today"). Texts: "Grow Today's add call is from 9:40 AM ET, more than 30 minutes old — use 🔄 Refresh Signals on 🏠 Home to rebuild it." / "…is from an earlier session — …" / "…has no readable build time — …". 📈 Analysis then offers no size ("➕ Add call not available" + Home button); ⚖️ Rebalancer shows the reason.
5. **JournalNoteFitHolds:** `watchlist_held_cache` also collects NEAR_ENTRY cards with `suppression_kind` in {sector, beta, sector_unknown, fit_unknown, beta_unknown, fit_unpriced} (reason = `portfolio_caution`; G-13 "rr" excluded). `journal_hold_note` gains a Grow Today source when the brief's date + epoch are today's: per ticker "Note: X is held in today's 🏠 Grow Today — <reason>."; whole day "Note: 🏠 Grow Today is holding new buys today — <reason>." Awareness only.

## Owner questions (defaults)

- **Q1 AnalysisSizesHeld:** not needed for this batch. After it, 📈 Analysis is the one buy surface without the shared check (full size on a G-05 breach, a G-06 "consider 50–60%" warning, an unclassified or unpriced sector). Default: Analysis shows no share count for a not-held Buy that G-05 / G-06 / unknown sector / unpriced sector holds, tiles stay; its own follow-up commit (Batch 4b) reusing the new module; reverses F-43b / one-sizing-path D5.
- **Q2 headline fall-through:** keep naming the first entry-ready candidate; if held, show the hold text, don't move to the second name.
- **Q3 add-call age bound:** reuse `TONE_HOME_READ_MAX_AGE_MINUTES` (= `BRIEF_AUTO_REFRESH_MINUTES`, 30); downgrade only an "add". No new constant.
- **Q4 Grow Today holds in the Trade Journal note:** yes, per ticker + whole day.
- **Q5 ledger the redeploy holds:** no (no gate id, lane or DDL).
- **Q6 include RedeploySoldToday:** yes (same rule as F-23a and the Watchlist).

## Build spec

**New module `stock_analyzer/redeploy_buy_check.py`** (pure, never raises, no clock; `_GATE_FILES` +1 with its review-policy reason):
- `bundle_beta(bundle)`; `held_tickers(held_rows, port_df) -> set | None` (unpriced holdings + frame tickers, upper-cased; None when rows unreadable); `beta_fit_inputs(port_risk, held_rows, port_df)`.
- `grow_ticker_hold(grow, ticker, *, brief_date, today, brief_epoch, epoch)` over `_GROW_PICK_HOLD_BUCKETS` (macro_blocked_picks, sector_blocked_picks, sector_unknown_picks, beta_blocked_picks, beta_unknown_picks, fit_unpriced_picks, earnings_unknown_picks, earnings_waiting, news_skipped, flat_day_held; read each bucket's item shape); None unless date + epoch match.
- `decide(*, ticker, bundle, port_df, macro_map, trades_read, sold_today, held, beta_fit, news_items, today, grow_item=None, lane) -> {ticker, state: pass|held, binding, holds, unchecked, sentence, clears_when}`. Leg order: bundle_missing → grow_held → already_held → sold_today → entry_check (stale, macro, news, earnings, journal) → beta (G-06 / unknown) → fit_unpriced. Binding = first non-abstention hold, else first hold; abstentions = `entry_eligibility._ABSTENTION_CHECKS` ∪ {bundle_missing, beta_unknown, fit_unknown, fit_unpriced, check_failed}. Exception → held, check_failed.
- `section_unpriced_caption(sectors, unpriced)`.

**`entry_posture.redeploy_call`:** add `buy_check=None`; remove `bundle` / `today`; delete `_redeploy_earnings_text` (same predicates as `check_earnings` / `earnings_unknown_hold`). Order: `grow_hold` first (rule #14) → posture texts → on an open posture `entry_called=True` ONLY with a dict `buy_check`, state "pass", same ticker (case-insensitive). Missing / mismatched: "This name isn't confirmed as an entry here: its buy checks didn't run. Grow Today makes today's buy calls."

**`sizing_path.held_add_verdict`:** the age leg (threshold comparison stays in `tone_freshness`).

**`entry_eligibility`:** `watchlist_held_cache` fit kinds; `journal_hold_note(..., grow_hold=None, grow_entry_hold=None)`.

**app.py (render-only):** Home Rebalance plan (~13419 `_held_set`; ~13553 call; run `decide` only when `_hl["state"] == "entry"`); Signals (~18785 filter candidates with `held_tickers`; ~18879 call; new helper `_page_macro_events(home_syn)` copying Analysis ~27601-27626); Analysis ~27681 + Rebalancer ~23817 pass `home_ctx=` (memo `_market_context` via `get_or_offline`) and `now_et=`; Trade Journal ~33412. `_SYNTH_SCHEMA_VER` and the memo signature unchanged (render-time check on memo outputs + live journal / holdings reads); say so in the commit body.

**Tests** (`tests/test_redeploy_buy_check.py` + edits): every hold input → `entry_called` False; fail-closed on None / mismatched / non-dict; boundaries — beta 1.4/2.1 pass, 1.41/1.8 pass, 1.41/1.81 blocked; earnings d=7 hold, d=8 pass, d=−1 per C3b; macro 3 days hold, 4 pass, same-day release after its time lifted; news exactly −0.15 hold; fund age `GROW_TODAY_MAX_FUND_AGE_DAYS` vs +1; binding order; `held_tickers` incl. unpriced, None → fit leg holds; age leg time-context matrix (29m59s keeps, 30m downgrades, pre-open read after 09:30 downgrades, weekend build keeps `entry_hold`, DST fall-back computed in UTC, missing `tone_read_at` downgrades, paused / not_called pass through, FAILED falls through); sold today via the passed set + a SELL logged a day late (`tickers_sold_on`); journal note kinds; drift guard (every `"*_picks"` literal in daily_briefing.py except new_picks / overflow_picks is in `_GROW_PICK_HOLD_BUCKETS`); no `$` / `**` in sentences; AST wiring both ends (both `redeploy_call` sites pass `buy_check=`, both `held_add_verdict` sites pass `home_ctx=` / `now_et=`, both pools use `held_tickers`). Migrate test_entry_posture (29 calls), test_earnings_hold_c3b, c4b, c4m, sold_today_b1, tone_freshness, sizing_path(_c2), beta_gate_grow_today, c5, rebalancer; grep tests for old strings after any wording edit.

**Docs (same commit):** requirements new F-ID **F-324** (F-323 went to sell-cards Batch 3 on 2026-11-29; verify free) "one buy check on the redeploy headlines" + G-06 / G-07 / G-30 / G-34 / F-22c / F-13a / F-23a / F-307 / F-310; architecture module section + §4.0.2 (no new keys); User Guide (Rebalance plan / Diversification ADD, Analysis add call, Trade Journal note); bug register → FIXED + new rows RedeploySoldToday, RedeployUnpricedSelf + siblings; sweep doc, CLAUDE.md queue + `_GATE_FILES` count, shipped-log. No constants change.

## Siblings named, not fixed here

AnalysisSizesHeld (entry_eligibility.py ~924, app.py ~28814 / ~28968); ScannerGoBadge (app.py ~26233); OppSignalsNoConc (app.py ~23174); risk_advisor recommendation text lists understated sectors (~847 / ~939); `diversification_recommendations` `current_pct` reads low (portfolio.py ~2441); Signals "expected beta impact" caption uses 6-month `beta_vs_market`, not the bundle beta (app.py ~18858); `daily_briefing._bundle_beta` duplicates the new beta read (~1289); Analysis and the Watchlist keep their own macro-calendar code; Grow Today adds still have no G-07 check (N-C, owner decision).

## Reviewer checklist

No path sets `entry_called` without a passing `buy_check` for the same ticker; rule #14 `grow_hold` first; Signals beta / fit / held set from one Home build; no constant comparison in app.py; `get_or_offline` on every cache read, `None` preserved in `_wl_held_cache`; the age leg downgrades only "add"; the live macro calendar built only for an entry headline; no `$` / stray `**`; every sentence true ("apply the same check" claims the check is shared, not that those surfaces held this name). Screenshot after push: the Signals ADD headline on a G-06 day; Analysis's add box > 30 minutes after a Home build.

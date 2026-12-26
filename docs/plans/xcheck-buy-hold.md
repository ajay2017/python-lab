# XcheckBuyHold: hold a buy size while the two price sources disagree

**Status:** DONE 2026-12-25 (F-385). C0 `7facc038` (provider basis: auto_adjust=False, stale-bar live-leg skip, session-hole and off-day prior-close blanks), C1 `5b23f352` (the pure hold, `stock_analyzer/price_dispute_hold.py`, one shared check in `entry_eligibility`; review follow-ups: every unchecked name is listed as unread, a dispute with an unknown leg still holds), C2 (app.py: the per-ticker `_price_xcheck_one` read on 📈 Analysis, 🏠 Research and the 📋 Watchlist page; one Watchlist build site; 🏠 Home publishes "not checked" on an all-empty batch), C3 docs. Every commit Opus-reviewed to SHIP, 0 blocking. Owner answers 2026-12-25, all as recommended: fix the false-dispute sources first; no stale-price hold (PageQuoteFreshness row); the Watchlist holds too; an unchecked name sizes with a "Not checked" note. Follow-ups in docs/bug-register.md: XcheckGrowTodaySize (M · buy, lane B), PageQuoteFreshness, PriceStripStaleBarFill, HomeXcheckRenderClock, HomeXcheckPartialRows, PremarketMoverExDateBasis, WatchlistReadyPhraseDispute, XcUnreadNoteWording (L).

The final build spec follows verbatim (the Opus planner's spec after an adversarial Opus pass and the owner's answers).

---


MODEL: claude-opus-5-5
VERDICT: PROCEED (owner answers 1-4 as recommended; lead defaults D4/D5/D6; R4/R5/R7 adopted; new calls never write price_xcheck_history)

## 0. Design change from the first spec
The dispute is now ONE check inside `entry_eligibility.entry_check`. It is `check_price_dispute`, appended LAST to `DEFAULT_CHECKS` and listed in `_ABSTENTION_CHECKS`. It is not a post-step in `decide`.

`price_check` None means "not wired": no hold and no note, the same as the `as_of` / stretch precedent.

Every surface that builds an entry context then honours it with one rule and one text:
- 📈 Analysis and 🏠 Research, through `buy_decision.decide`, then `analysis_entry_decision`, then `watchlist_ticker_ctx`.
- The 📋 Watchlist page, through `watchlist_ticker_ctx` and `build_watchlist_recommendation`.
- BWS C3b's lane cards, through `watchlist_card.build_card`.

A disputed, not-held, non-lane name therefore reads "held" on all three pages at once. There is no interim relay and no second voice.

Lane exemption: `grow_lane` True (today's Grow list or an unreleased emailed allocation, `entry_rr_hold.in_lane`) means no hold and no note; Grow Today or the email decides. Held names never run the entry check, so their add stays Grow Today's call.

Cron and Grow Today never pass `price_check`. That gap is logged as XcheckGrowTodaySize.

## C0: remove the two false-dispute sources
Files: `stock_analyzer/providers/yfinance_provider.py`, `stock_analyzer/providers/orchestrator.py`, tests.
- Neither file is a `_GATE_FILES` member. Lead call: keep it that way (the C0 pins guard `_compare`), but get an Opus review by policy, since this is a data-integrity path.
- Build: implementer. Commit type: `fix(xcheck):`.

### R1: ex-dividend basis
In `YFinanceProvider.live_prices` (yfinance_provider.py:488-544), change `yf.download(..., period="2d", auto_adjust=True, ...)` to `auto_adjust=False`.
- With auto_adjust=False, yfinance 1.3.0 returns `Close` split-adjusted but dividend-unadjusted, plus a separate `Adj Close`. This was verified for `price_history_unadjusted`, yfinance_provider.py:127-131, and pinned in tests/test_held_stop_wiring.py:71-97.
- `raw["Close"]` still selects the raw close.
- `price` (the last bar) is unchanged: no ex-date ever comes after the last bar.
- `prev_close` and `change_pct` change only when the last bar is an ex-date. They then match Finnhub's raw `pc` / `dp` basis, and the broker's.

Consumers traced (every reader of `fetch_live_prices` or `get_live_prices` reaches Yahoo when Finnhub lacks a ticker or is cooling, and only Yahoo when `realtime=False`):
- **The day change moves to the raw basis on ex-date sessions only (correct after the change, same as Finnhub):**
  - the price strip `_live_prices` (app.py:6674-6692)
  - the dock day change (app.py:1778)
  - Day Shock (app.py:8222)
  - the holdings table prev-close test (app.py:9035 / 9055)
  - the 🧾 Summary movers (app.py:18894 / 18900; `summary_view.quote_change_pct`)
  - the Home snapshot (app.py:7979)
  - the earnings-day intraday map (app.py:17455)
- **Price only, unchanged:** app.py:19710, 19782, 34291, 37239, 40478, 41527, 42189, 45257, 49587, 49781, 55176, 57783, 58057; cron_runner.py:4991; `orchestrator.crosscheck_price` / `crosscheck_against` (the validator leg, the intended change).
- **providers/selftest.py:38 / 71:** reads shape only (implementer to confirm).
- **YfBatchDropsTicker measurement** (`yf_watch.watched("live_prices")`, step-3 read 2027-01-08): the kwarg change is inside the measured window. Ticker drops should not depend on auto_adjust (NOT VERIFIED). Name it in the commit body and in the yf-drop plan Status.

### R2: open lag
In the same function, add two keys to each record:
- `"bar_date"`: `col.index[-1].date().isoformat()`
- `"bar_stale"`: `_is_trading_day(today_et) and col.index[-1].date() < today_et`. This is the exact condition already used at :533 to blank `prev`. Compute it once and reuse it for both.

Pre-open on a trading day this is True as well (Yahoo has no bar for today yet), so a pre-open live comparison stops running. Off-hours live gaps are already treated as quiet, so nothing is lost.

In orchestrator.py, change `_compare` (:537-557) to:
`_compare(primary_price, primary_pc, other_price, other_pc, *, other_bar_stale=False) -> dict | None`
- When `other_bar_stale` is True the live leg does not run (no `live_gap_pct` / `live_ok`).
- A returned row carries `"validator_bar_stale": True`.
- The flags are still computed on the unrounded gaps (R7: `pg <= tol` before the 3-dp rounding). This is already the case; pin it.

Callers:
- `crosscheck_batch` (:560-616): pass `other_bar_stale=(vr.get("bar_stale") is True)`.
- `crosscheck_against` (:502-534): pass `rec.get("bar_stale") is True`.
- `crosscheck_price` (:432-499) duplicates the compare inline. Fix the class: replace its inline block with `_compare(..., other_bar_stale=rec.get("bar_stale") is True)` and keep its `source` / `other_price` keys.

A stale-bar ticker now has no comparable leg (prev is already blanked), so `_compare` returns None and the ticker is absent. Absent means unchecked on every reader, and 🏠 Home's banner no longer goes red at 09:30 for a >3% gapper.

`get_live_prices` gap-fill passes the new keys through unchanged. It still shows yesterday's close as the live price for a stale-bar fill near the open: existing behaviour, logged as PriceStripStaleBarFill (L, display).

### C0 red tests (new tests/test_xcheck_basis.py)
1. `yf.download` is called with `auto_adjust=False` (monkeypatched; capture kwargs).
2. **Ex-dividend row.** Frame with `Close` [100.00, 98.50] and `Adj Close` [99.00, 98.50] for T. Then `prev_close == 100.0` and `_compare(98.5, 100.0, 98.5, 100.0)["prev_ok"] is True`. Also pin the old shape: adjusted 99.0 against Finnhub's 100.0 gives `prev_ok False` (documents the bug class).
3. **Yesterday-dated bar in session.** Clock Mon 2026-12-28 09:35 ET, last Yahoo bar 2026-12-24 (12-25 is a holiday). Then `bar_stale True`, `prev_close None`, and `crosscheck_batch` with Finnhub at 104 and Yahoo at 100 returns no row for T (not disputed).
4. **Time-context matrix for `bar_stale`:**
   - Sat 2026-12-26 11:00, last bar 12-24: False
   - Fri 2026-12-25 (holiday): False
   - Mon 2026-12-28 08:30, last bar 12-24: True (pre-open)
   - 2026-12-28 16:30 with a 12-28 bar: False
   - Early close 2026-12-24 13:30 with a 12-24 bar: False
   - DST: Mon 2026-11-02 09:31 EST, last bar Fri 10-30: True; with an 11-02 bar: False
   - 2027-03-15 09:31 EDT, last bar 03-12: True
5. **`_compare` ≤ pins.** Prev gap exactly 0.5 gives `prev_ok True`; 0.5 + 1e-9 gives False. Live gap exactly 3.0 gives True; 3.0 + 1e-9 gives False. A gap of 0.5004 is stored as 0.5 with `prev_ok False` (flags, not rounded gaps).
6. `_compare(..., other_bar_stale=True)`: no live keys, the prev leg still runs; all three cross-check functions honour it.
7. Gap-fill regression: on a non-ex-date frame the `price`, `prev_close` and `change_pct` of a Yahoo-filled record are identical to HEAD.

## C1: the pure leg and the one shared check (gate; Opus review; implementer)
**New gate module `stock_analyzer/price_dispute_hold.py`.**
- Add it to `_GATE_FILES` in `.claude/hooks/pre_tool_checks.py` and add its reason line to docs/review-policy.md in the same commit.
- Imports: constants (`DATA_XCHECK_PREVCLOSE_TOL_PCT` 0.5, `DATA_XCHECK_LIVE_TOL_PCT` 3.0, read only for text) and `session_phase`.
- Implementer: run `python -c "import stock_analyzer.entry_eligibility"` to confirm there is no import cycle. If there is one, import `session_phase` lazily inside `ticker_input`.
- No streamlit, no I/O, never raises. No `$` or `**` in any text.

```
CHECK_PRICE_DISPUTE = "price_dispute"
CHECK_PRICE_UNCHECKED = "price_xcheck"      # the unchecked note's check name
DISPUTED, AGREE, UNCHECKED = "disputed", "agree", "unchecked"

def ticker_input(ticker, measured, *, paused) -> dict
    # measured: app wrapper output {"rows": {T: row}, "measured_at": aware ET datetime} or None
    # -> {"state", "leg": "prev"|"live"|None, "gap_pct", "tol_pct", "measured_at", "row"}
    # rules, in order (R7: flags only, never gaps):
    #   paused True / measured not a dict / no row for T                    -> UNCHECKED
    #   row["prev_ok"] is False                                             -> DISPUTED leg "prev"
    #   row["live_ok"] is False and phase(measured_at) == session_phase.OPEN -> DISPUTED leg "live"   (R5)
    #   row["prev_ok"] is True, or (OPEN and row["live_ok"] is True)          -> AGREE
    #   else                                                                  -> UNCHECKED
    # phase UNKNOWN / a naive measured_at = not OPEN.

def split(entries) -> {"bad": {T: row}, "quiet": {T: row}, "unread": [T]}
    # the Analysis banner's sets: bad = DISPUTED; quiet = live_ok False not disputed;
    # unread = UNCHECKED without a row.

def entry_result(price_check, *, ticker, grow_lane) -> dict | None
    # None -> None (not wired); grow_lane is True -> None; AGREE -> None
    # DISPUTED -> hold; UNCHECKED, or a non-dict / unknown state -> unchecked note

def gap_text(gap_pct, tol_pct) -> str | None
    # "0.82%" when f"{gap:.2f}" > f"{tol:.2f}" numerically, else None (omit the number)

def log_line(ticker, state) -> str
    # "[xcheck-hold] T leg=prev gap=0.82 tol=0.5 measured_at=<iso>"
```

**Exact user-facing strings.** T is the cleaned ticker; `{g}` is `gap_text`; `{tol}` is `f"{tol:g}"`.
- Hold `reason` (prev): `"{T}'s two price sources disagree on its prior close ({g} apart, more than the {tol}% limit)"`. With no `{g}`: `"{T}'s two price sources disagree on its prior close (more than the {tol}% limit apart)"`.
- Hold `reason` (live): the same with `"live price"` in place of `"prior close"`.
- Hold dict: `{"check": "price_dispute", "gate_id": None, "reason", "clears_when": "{T}'s two price sources agree again", "gate_value": gap, "gate_threshold": tol, "same_check": None}`.
- Unchecked note: `{"kind": "unchecked", "check": "price_xcheck", "why": "{T}'s price couldn't be checked against a second source"}`. Research's body then reads "… Not checked: T's price couldn't be checked against a second source." (owner item 4). No cause is invented.

**entry_eligibility.py (gate)**
- `check_price_dispute(ctx)` returns `price_dispute_hold.entry_result(ctx.get("price_check"), ticker=ctx.get("ticker"), grow_lane=ctx.get("grow_lane"))`.
- `DEFAULT_CHECKS` gets it appended LAST (after `check_stretch`); update the comment.
- `_ABSTENTION_CHECKS` adds `CHECK_PRICE_DISPUTE`. A policy hold (G-28 / G-29 / G-37 / G-40) always binds first; a dispute alone binds through the fallback.
- New `price_check=None` keyword on `entry_check` (added to `ctx`), on `watchlist_ticker_ctx` (returned as `"price_check"`) and on `analysis_entry_decision` (passed to `watchlist_ticker_ctx`, then `entry_check`).
- `HELD_KIND_LABELS["price_dispute"] = "price sources disagree"`. The 📈 Analysis Scorecard then shows "— (on hold: price sources disagree)".
- D6 in `analysis_hold_banner` (~1322): when ANY hold in `decision["holds"]` has check `price_dispute` (binding or listed under "Also:"), the body's first sentence becomes `"No size is offered today."` instead of `"The verdict stands on its own numbers; no size is offered today."`. Everything else (same-check line, Also, Clears when) is unchanged. `same_check` None gives no same-check line for a binding dispute.

**buy_decision.py (gate):** `decide(*, ..., price_check=None)` passes it to `analysis_entry_decision(price_check=price_check)`. No new output key, so `_EXTRAS` at tests/test_buy_decision.py:143 is unchanged.

**watchlist_advisor.py (gate)**
- The `entry_check(...)` call (~844-867) adds `price_check=entry_ctx.get("price_check")`.
- `_hold_suppression_kind` (~1352-1364): the trend allowed set becomes `("trend", "stretch", "stretch_unread", "price_dispute")` and the stretch rule becomes `all(check in ("stretch", "price_dispute"))`. This keeps every G-37 / G-40 ledger row the same as today, so the G-37 ~2027-01-15 read is unaffected.
- `_entry_held_card` (~1448-1530): when any hold has check `price_dispute`, the title becomes `f"{ticker} — Price Unconfirmed, Held Today"` and the detail opens `f"{ticker}'s two price sources disagree, so the setup can't be confirmed today. "` followed by the existing "A shared new-entry check holds it today: {reason}. It clears when: {clears_when}.". Otherwise unchanged.

**watchlist_card.py (gate):** `build_card(..., price_check=None)` passes it to `watchlist_ticker_ctx(price_check=)`. This is the contract C3b consumes.

**unverified_read.py (gate):** `xcheck_analysis_text(bad, held_back=())`.
- With `held_back` empty the output is byte-identical to HEAD (existing pins hold).
- Otherwise: `"No size is offered for {H} while the two sources disagree."` + (`" This page's calls for {O} stand as shown."` when any names remain) + `" This note clears when the sources agree."`.

**What C1 exposes to lane B / BWS C3b:**
- `price_dispute_hold.ticker_input`
- `watchlist_card.build_card(price_check=)`
- the app wrapper contract `{"rows", "measured_at"}` from C2

C3b passes `price_check=ticker_input(T, _price_xcheck_one(T), paused=...)` for each not-held, non-lane lane candidate. The card is then ENTRY_HELD, and `watchlist_lane.decide` sizes only ENTER_NOW, so the hold is applied once. Add this to docs/plans/buy-window-part2-spec.md "C3b notes".

### C1 red tests
New tests/test_price_dispute_hold.py, plus pin updates:
1. **`ticker_input` matrix** (measured_at as aware ET):
   - Sat 12-26 and Christmas 12-25: prev disputed; live-only not disputed.
   - Mon 12-28 09:29:59: live not disputed. 09:30:00: disputed. 16:00:00: not disputed.
   - 12-24 (early close) 12:59: disputed. 13:00: not disputed.
   - DST Mon 11-02 09:30 EST and Mon 2027-03-15 09:30 EDT: disputed.
   - R5 straddle: a row measured 09:28 and read after 09:30 is not disputed.
   - Phase UNKNOWN or a naive datetime: not disputed.
   - paused / None / no row: UNCHECKED.
   - Not applicable: the "trade logged a day late" leg (no journal read). State this in the test module docstring.
2. **R7.** `prev_gap_pct` 0.5 with `prev_ok False` is DISPUTED; `prev_gap_pct` 0.6 with `prev_ok True` is AGREE.
3. **`entry_result`.**
   - Exact reason strings for prev and live, with and without `{g}`.
   - None, lane True and AGREE each give None.
   - UNCHECKED and a malformed input give the exact note.
   - No `$` or `**` anywhere.
4. **`entry_check`.**
   - `DEFAULT_CHECKS[-1] is check_price_dispute`.
   - Not wired gives the same result as HEAD on the existing fixtures.
   - Trend plus dispute: binding is the trend, the dispute is in `holds`.
   - Dispute only: binding is the dispute.
5. **`decide`** (fixtures with the trend clear):
   - Not-held Buy with a dispute: `offer_size False`, hold `price_dispute`.
   - `research_view` reads amber "Not an entry today — held: …" and the Analysis decision line reads the same.
   - UNCHECKED: "Buy today", body ends "Not checked: T's price couldn't be checked against a second source.".
   - Held name and lane True: unchanged. Lane None: held. ETF bundle: same leg.
6. **`analysis_hold_banner`.**
   - Binding dispute: body starts "No size is offered today.".
   - Trend plus dispute under Also: no "verdict stands" text.
   - No dispute: text unchanged (pin).
   - `analysis_shares_label` gives "— (on hold: price sources disagree)".
7. **Watchlist.**
   - An ENTER_NOW-eligible bundle with a disputed `price_check` gives ENTRY_HELD with no sizing keys, the new title, and `hold_kind == "price_dispute"`.
   - `suppression_kind` is "entry_trend" for trend plus dispute and "entry_stretch" for stretch plus dispute.
   - `build_watchlist_suppression_rows` output is identical with and without the dispute.
   - `build_card` forwards `price_check`.
8. `xcheck_analysis_text` with `held_back`; the default is unchanged.
9. **Pin updates (tests only, intent comments):**
   - tests/test_entry_rr_hold.py:382: the names tuple adds `check_price_dispute` last.
   - tests/test_entry_stretch_live.py:267-269: [-1] is the dispute, [-2] stretch, [-3] trend.
   - tests/test_sold_today_leak_b1.py:401-403: shift by one.
10. **AST.** cron_runner.py, headless_alert_engine.py, daily_briefing.py and redeploy_buy_check.py contain no `price_check=` (not wired until XcheckGrowTodaySize). redeploy uses an explicit `checks=` tuple, so pin that it omits the dispute too.

## C2: wiring (app.py, lane A; Opus review as a new decision input; implementer)
**Per-ticker wrapper (R4: one cache key per ticker on every page; R5: stamp the measure time).** Place it next to app.py:5535.
```
@st.cache_data(ttl=300, show_spinner=False)
def _price_xcheck_one_ok(ticker: str) -> dict:          # raises on failure (not cached)
    rows = crosscheck_prices([ticker])
    out = {"rows": rows, "measured_at": _now_et()}
    st_ = price_dispute_hold.ticker_input(ticker, out, paused=False)
    if st_["state"] == price_dispute_hold.DISPUTED:
        print(price_dispute_hold.log_line(ticker, st_))   # D4: one line per measurement
    return out
@st.cache_data(ttl=300, show_spinner=False)
def _price_xcheck_one(ticker: str) -> dict | None:       # None on failure (template: _cached_price_xcheck)
```
- It NEVER calls `db.save_price_xcheck_history_batch`; 🏠 Home's block (app.py:8290-8304) stays the only writer.
- Paused: read `crosscheck_validator_degraded()` live on each page. When it is set, don't call the wrapper; pass `paused=True`.

**📈 Analysis**
- Move the cross-check read above the decision loop (before app.py:30753): `_an_pc = {t: price_dispute_hold.ticker_input(t, None if _paused else _price_xcheck_one(t), paused=_paused) for t in results}`.
- Pass `price_check=_an_pc[_t]` into `buy_decision.decide`.
- Banner block (app.py:31142-31197):
  - Rebuild from `price_dispute_hold.split(_an_pc)`. Bad lines use `gap_text` (a gap that equals the limit after rounding is not printed).
  - The note is `unverified_read.xcheck_analysis_text(bad, held_back={t for t, d in _an_entry.items() if any(h.get("check") == "price_dispute" for h in (d.get("holds") or []))})`. Read holds with the existing None-safe pattern, not `or []`, if the antipattern gate flags it.
  - The quiet caption is unchanged.
  - The "couldn't run" caption becomes: `"ℹ️ The price cross-check couldn't check {names} against a second source this time."` (no cause). The paused caption is unchanged.
  - The "✓ cross-checked" caption reads its labels from any row in `split`.

**🏠 Research** (before app.py:12975): `_qr_pc = price_dispute_hold.ticker_input(_qr_t, ...)` with the same wrapper and paused rule; pass `price_check=_qr_pc` to `decide`.

**📋 Watchlist** (app.py:34639-34694), two passes to keep calls few:
1. Build every rec as today, keeping each ticker's build args (`_wl_ctx`, `_wl_pctx`, news items, the lane read).
2. For each rec with `action` in ("ENTER_NOW", "ENTRY_HELD"), a ticker not in `_wl_held`, and a lane read that is not True: compute `price_check` with the same wrapper and rebuild that rec with `watchlist_ticker_ctx(..., price_check=...)` and the same `stamp_room` wrapping, replacing it in place.

This happens before the sort, the `_wl_held_cache` publish, the rec-history and ledger capture, and `watchlist_asks`.

**C2 tests (AST + behaviour)**
- In the Analysis block, the wrapper call comes before `_an_entry[_t] = buy_decision.decide(` and the decide call has `price_check=`.
- Research's decide call has `price_check=`.
- The Watchlist rebuild passes `price_check=` only on the guarded branch.
- Every wrapper call passes a single ticker, never a tuple.
- `save_price_xcheck_history_batch` appears exactly once in app.py.
- The banner sets come from `price_dispute_hold.split`.
- `_price_xcheck_one_ok` stamps `measured_at` via `_now_et()`.
- Run check_antipatterns (POLICY_DECISION_IN_RENDER: app.py compares no constant).

## C3: docs (Opus lead; policy values)
- F-385 in requirements.md (confirm it is the next free number).
- User Guide: the Analysis / Research / Watchlist hold lists, and "Not checked" for the cross-check.
- architecture.md, cross-check section: the auto_adjust=False basis, `bar_stale`, flags-not-gaps, the per-ticker wrapper, measure-time judging, and a dated history-regime note: `price_xcheck_history` from the C0 date has no ex-date prev gaps and no stale-bar live gaps; Home's first pre-open render of a day now logs fewer rows.
- review-policy.md: the new `_GATE_FILES` member.
- bug-register.md:
  - Close XcheckBuyHold.
  - Add **XcheckGrowTodaySize** (M · buy, H at tripwire (i), after C0): Grow Today's candidates and held adds (daily_briefing entry_check :1258 + sizing :350), the cron Watchlist / Still Ready rows (headless_alert_engine ~2094-2120 via build_card), the email lane, and the redeploy headlines (redeploy_buy_check.py:452, explicit `checks=`). Planner first; lane B; input to C3b / C5.
  - Add **PageQuoteFreshness** (L · buy, planner first; owner item 2): size not-held buys on a fresh agreed quote. It also covers Research's 6mo `load_all` vs Analysis's page-period bundle age, the half of R4 not fixed here.
  - Add **PriceStripStaleBarFill** (L · display).
  - Add **HomeXcheckRenderClock** (L): Home's batch banner still judges open/closed at render time; after R2 the straddle is mostly gone.
  - Add **WatchlistReadyPhraseDispute** (L wording): `_det_warning_held` "ready on its own numbers" beside a dispute.
- CLAUDE.md queue / tripwire (i): XcheckBuyHold DONE; C0's R1 + R2 ship before (i) as part of this batch; XcheckGrowTodaySize stays M buy after them (D5).
- shipped-log; live-checks:
  - a held dividend payer on its ex-date shows no red Home banner
  - 09:31 on a trading day, a >3% gapper shows no red banner
  - an Analysis name in dispute shows the hold (opportunistic)
- docs/plans/xcheck-buy-hold.md with a Status line; the buy-window-part2-spec.md C3b note; a memory file.

## Sibling sites (fix the class)
- **Fixed here:** Analysis not-held Buy (app.py:30753 / 30768), Research (app.py:12975 / 12986), Watchlist page ENTER_NOW (app.py:34678, sizes at 35003 / 35166), and the three provider cross-check functions (C0).
- **Relay, unchanged:** Analysis held-add size and the Grow Today mirror (`_gt_result`, budget_view.py:1082, call :1370, `min(Grow, own)`), and the 🥧 Drill-Down Add prefill (app.py:26333, Home's budgeted count).
- **Logged:** XcheckGrowTodaySize (Grow, cron, email, redeploy), PageQuoteFreshness, PriceStripStaleBarFill, HomeXcheckRenderClock, WatchlistReadyPhraseDispute.
- **Not in class:** the Journal price check (app.py ~37234), premarket movers (premarket.py:183, not sized).

## History effects (name in commit bodies)
- `recommendations_history` ENTER_NOW rows are not written for a disputed name (the app didn't say Enter Now).
- Gate-ledger rows are unchanged (pinned).
- `price_xcheck_history` regime change from C0 (architecture note; no version column: its readers are Home's widened-gap line and health stats).

## Open risks (not verified)
- The not-held false-dispute rate (history covers held names only).
- How long Yahoo's open lag lasts: those names read "Not checked" and size during the lag.
- Finnhub's prior close on a split date.
- Finnhub pre-market / IEX quotes.
- The YfBatchDropsTicker window spans the auto_adjust change.
- Per-ticker calls raise Finnhub (60/min) and Yahoo download counts on Analysis with many tickers.
- The cron emails can still state Enter Now with a size on a name the app holds, until XcheckGrowTodaySize ships.

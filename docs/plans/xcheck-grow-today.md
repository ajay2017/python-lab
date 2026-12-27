# XcheckGrowTodaySize: hold a 🏠 Grow Today name whose price sources disagree

**Status:** 2026-12-26 (evening): **C3 SHIPPED (lane B, `22f8a871`; C3a pure legs + C3b app.py in one commit, because two test files carry hunks from both; F-390). XcheckGrowTodaySize CLOSED.** C3a: `price_check_run.make_reader(..., measure=)` stamped mode, `checked()`, `memo_stale`; `entry_rr_hold.price_held_today` / `price_held_for` and `in_lane(..., price_held=)`; `price_dispute_hold.own_dispute`; `redeploy_buy_check.decide(..., price_check=)` (held names read no price check); `buy_decision` uses `price_held_for` and, when only the own dispute refused the lane, gives a stretch / R:R hold the price sources' clear condition; new gate module `grow_price_held_view.py` (`_GATE_FILES` 251). C3b (app.py): Home's held batch is stamped and Grow Today's memo re-reads the names its Brief checked, rebuilding only when the DISPUTED set changes (`memo_stale`, outside `_synth_sig`; both memo stores write `price_checked` / `price_disputed_at_build`; `_SYNTH_SCHEMA_VER` 82). A paused↔unpaused flip rebuilds only when it changes the disputed set, so a Brief built while the validator was paused keeps its picks' "couldn't be checked" notes until the next rebuild (decision unchanged: sized with the note, F-385 owner answer 4). The held lists gain the "⏸ Price sources disagree (N)" box; the release popover is factored out and also drawn on a no-picks, no-adds day with an unreleased Grow-source size (without the budget status line above it); `_redeploy_buy_check` and the 📋 Watchlist page (which now reads its own check for lane names too) call `price_held_for`. Gate ledger: a Grow-price-held name on the 📋 Watchlist now meets G-40, so its dispute-driven G-40 rows (`watchlist_advisor.py:852`) sit in the E6 held cell at the 2027-02-15 read. Residuals: XcheckClearsWordingSplit, ReleasePopoverEarlyReturns (L · buy), DisputedAddNoReservedLine (L · wording). Every commit Opus SHIP, 0 blocking (C3a r1 FIX-FIRST: redeploy and Analysis disagreed on a lane name with a DISPUTED own read; fixed with the shared `own_dispute`). Earlier 2026-12-26 (later): **C2 BUILT (lane B, `5c7b690a`; the cron leg, live on the next deploy but binding only while the S&P 500 trend reads clear):** the 09:45 scan and the intraday run read the cross-check through one per-run reader; a disputed Grow pick is never emailed or allocated (the next pick fills its slot); a 📋 Watchlist Enter Now entry is rebuilt with the check (ENTER_NOW only; a dispute makes it ENTRY_HELD: never emailed, captured, allocated or in the run record); adds are read in one batch; an unchecked top pick / intraday entry keeps its size with a "Not checked:" line; logs `price_held=N`. `tests/conftest.py` stubs `data.crosscheck_prices` suite-wide. Next: C3 (app.py, after lane A's C3c-3): the Grow Today wiring, the held-list renderer (remove `_PENDING_C3`), the memo signature over the disputed set, the redeploy headlines, the after-a-trade `in_lane` gap, the User Guide and the F-ID. Earlier 2026-12-26: **C1 BUILT (lane B, `65edf8bc`; engine leg, not wired):** new gate module `price_check_run.py`; Grow Today holds a disputed pick or add in `price_held_picks` (only while the S&P 500 trend reads clear); the bucket registries; `in_lane` refuses the Grow exemption for a price-held name. Next: C2 (cron wiring: headless_alert_engine, notify, cron_runner), then C3 (app.py wiring, the held-list renderer, the memo signature, the after-a-trade `in_lane` gap; F-ID then), then C5 docs. All before tripwire (i).

**Owner decisions (2026-12-26, both as recommended after an Opus planner and a separate adversarial Opus pass):**
- **Q1, hold adds:** Grow Today holds an add to a held name while its two price sources disagree. Reason: Home's held-position cross-check already says that price is in doubt, so an add beside it would be a second voice. (The planner's "a split doubles the size" reason was dropped by the adversarial pass: after F-385 C0 Yahoo's close is split-adjusted.)
- **Q2, no Home re-check:** a 📋 Watchlist name disputed at the 09:45 check stays out of 🏠 Home's 📋 lane for the day (the 12-24 Q-B 09:45-set rule); the 📋 Watchlist page re-checks it and sizes it once the sources agree. No watchlist_lane record change (no C4). **Superseded by BuyWindowSplit Part 2 C4 (owner OQ2 = (a), 2026-12-26; F-393, 2026-12-27):** a name disputed at the 09:45 check gets no size that day on any page; since F-393 the 📋 Watchlist page sizes no name itself (🏠 Home's day plan is its only sizer), so the page gives it no size that day either.

Register row: XcheckGrowTodaySize (docs/bug-register.md). Base: [xcheck-buy-hold.md](xcheck-buy-hold.md) (F-385).

The three design records follow verbatim (lead-condensed notes; line numbers as read on 2026-12-26).

---

## Planner pass (Opus claude-opus-5-5)

Register-row corrections: NO hold_kind price_dispute kind (hold_kind = whole-day entry_hold only; readers entry_day_view:250, evening_debrief 298/337); new picks never run entry_check (only held adds, daily_briefing 1272-1280), so the hold goes in _grow_today's loop as a new bucket.
1 Data: Finnhub /quote (c, pc) + Yahoo live_prices (C0 raw, bar_stale) via orchestrator._compare / crosscheck_batch (orchestrator.py:537-560), data.crosscheck_prices; no streamlit. Cron has FINNHUB_API_KEY (cron_runner:63). Cost: 1 Finnhub + 1 2-day Yahoo per sized name. Unmeasured -> F-385: sized + price_dispute_hold._unchecked_note.
2 Grow in-app: kwarg price_check_for (callable ticker->ticker_input result) on build_daily_briefing + _grow_today; None = byte-identical. Hold in the loop after the earnings_unknown hold (~2234), before sizing (~2290): new always-present list price_held_picks (F-385 reason + clears_when, gate_id None, no sizing, no _g32_pick_src), continue -> the next confirmed candidate refills the slot (~2368). UNCHECKED: sized + price_unchecked note. Movers + ETF picks too. Adds: _entry_verdict tuple += check_price_dispute + price_check -> entry_held_adds (Q1). VETO: add to redeploy_buy_check._GROW_PICK_HOLD_BUCKETS (:63) + _GROW_DEFAULT_CLEARS -> class test forces watchlist_lane.VETO_KEYS (:212). In the loop, not a post-pass (every reader gets the same grow dict). The memo signature must carry the 5-min _price_xcheck_one state of the previous build's checked names.
3 Cron: compute_morning_picks (hae:1484), scan (cron_runner:3294) + intraday (:4063), per-run reader; a disputed pick leaves picks before hi (:3319) -> never emailed, no allocation. compute_watchlist_entries (~2234) two-pass: rebuild ENTER_NOW, not held, _lane is not True with price_check=; disputed -> ENTRY_HELD, never qualifying. Emailed at 09:45 then disputed: room stays reserved, release is the way out; Home's held line must say the email's size no longer stands. build_run (:70) -> a 09:45-disputed name is out of Home's lane for the day (Q2). Heartbeat: log-only counts (price_held at :1619); unchecked never reddens.
4 Redeploy: decide tuple (:452-458) += check_price_dispute; app _redeploy_buy_check (:3066) passes price_check from _price_xcheck_one (paused rule); Grow names relayed via the bucket.
5 hold_kind: no kind; label the bucket in evening_debrief:485, grow_dropoff:73/174, trend_hold.HELD_LIST_KEYS (:404), stale_withhold._GROW_MARKET_BUCKETS (:1899); test hold_kind(price_dispute) is None.
6 Ledger: no G-id (F-385 gate_id None, abstention); gate_ledger.py:80 comment + pin rows identical. Rec-log population note (dated) in architecture. No price_xcheck_history writes. NO sizing-version bump (a hold changes which names, not how; precedents earnings-unknown, C2a, trend); C3b-8 keeps 12->13. Forbidden: keep the card, withhold size (would need a bump). _SYNTH_SCHEMA_VER 81 -> next (coordinate with lane A).
7 False dispute: pre-open / weekend / holiday -> tone_not_today, zero calls. 09:45 stale bar -> unchecked, sized. Ex-date raw. Don't reuse premarket.py:183 crosscheck_against (adjusted; PremarketMoverExDateBasis). Half day after 13:00 prior-close only. Residual: Grow sizes from the scan Price, not the agreed quote -> L sibling under PageQuoteFreshness.
8 Commits: C1 lane B gate (new price_check_run.py: reader with crosscheck/clock/paused injected, per-run memo, log_line, UNCHECKED on raise; _GATE_FILES + review-policy; daily_briefing kwarg/loop/adds tuple/key on every return; registries redeploy_buy_check, watchlist_lane, stale_withhold, trend_hold, gate_ledger, grow_dropoff, evening_debrief; golden; not wired). C2 lane B (hae both paths, notify unchecked note, cron logs, invert F-385 AST test 10). C3 app.py (both build_daily_briefing sites HEAD :10212/:10730, memo sig + schema bump, _render_grow_held_lists, pick caption, _redeploy_buy_check, User Guide). C4 if Q2=B (record price_held + _home_lane_inputs; record VERSION bump). C5 docs (F-ID after F-388).
Tests: listed in the report (disputed curated/mover/ETF; flat-day refill; AGREE/UNCHECKED/paused; golden; adds; VETO; redeploy; cron two-pass call-count spies; time matrix 12-28 08:30, Sat 12-26, 12-25, stale bar, ex-date, 12-24 13:05, DST 11-02 / 2027-03-15; memo flip; hold_kind None).
OWNER Q1: hold adds to held names on a dispute? REC yes (a split mismatch can double the size). Q2: 09:45-disputed Watchlist name re-checkable on Home later the same day? REC re-check (rule 1; never emailed).


---

## Adversarial pass (Opus claude-opus-5-5)

Lead verified: entry_rr_hold.in_lane:126-130 (an unreleased Grow-source allocation → True even when Grow no longer lists the name); price_dispute_hold.entry_result skips on grow_lane True.
KEPT: 1 no sizing-version bump (v4 note daily_briefing 203-205; per-name holds since v4 never bumped; C2a 9719bd18; say so in the commit body); 4 cron off-session zero calls (only scan :3294 + intraday :4063 build Grow; holds return at daily_briefing 1584-1687; nit: half day after 13:00 = zero calls, not prior-close only); 9 veto is per ticker (grow_vetoes :379-407, tk in vetoes :599), but the new key joins _ALWAYS_KEYS (:247) → EVERY return path carries it (held-day 1543-1582, bear 1599-1667) or the lane reads unread.
CHANGED:
2 Call the check in the slot-fill loops (curated 2368-2376, movers 2384-2400, ETF ~2737), not after earnings-unknown: only sized names + refills. A disputed name takes no sector slot, is popped from _g32_pick_src, never lands in overflow_picks.
3 NEW: price_check_for=None unless the trend state is CLEAR (the trend hold → G-37g rows, trend_hold.apply_to_grow 491-511; a glitch must not change that population; C2a ran after the trend pass 6067-6071). Held days = zero calls. Tests are the only proof until the lift.
5 crosscheck_batch (orchestrator 560-613: 1 Finnhub/name + ONE Yahoo download) for the first selection set; per-name only for refills. Outage → {} → all unchecked + sized with the note (F-385 answer 4).
6 MUST FIX: Home publishes Grow's price-held tickers in its budget cache (rides the existing coord_freshness registration; confirm), and the in_lane exemption is refused for a name Grow price-holds today. Fix the class: the G-40 stretch + R:R legs share the exemption.
7 Home's held line uses the lane's wording (watchlist_lane 604-611): "TK: no longer a buy today (its two price sources disagree …). Its N sh stay held." Not emailed_then_held_line's "now deferred". The allocation stays charged in used_alloc (daily_budget 594-596). The "Not buying these today?" release must render even when Grow has no sized pick left (User Guide says beside picks/adds only). Add a grow_dropoff reason code.
8 Memo signature: sign only the set of DISPUTED names (no rebuild on agree/unchecked flaps). ~7 names → ~7 Finnhub + 7 Yahoo per 5 min while the last build checked names. Fallback: the 30-min auto-refresh (BRIEF_AUTO_REFRESH_MINUTES).
10 Q1 rationale: "split doubles the size" is unsupported (C0 split-adjusted Yahoo). Real reason: Home's held-position cross-check already says the price is in doubt; an add beside it = a second voice. On Home reuse that batch read; it needs a measured_at stamp (_cached_price_xcheck has none).
11 Dispute frequency unknown (F-385 shipped on the 12-25 holiday; price_xcheck_history = held names; pre-C0 rows polluted). After a week: docs/sql/data-integrity-audit.sql Q5a/Q5b with check_date >= '2026-12-28'.
12 Missed: trend_hold.held_lists_caption (:433) "context only" (golden rule) → reword in the same commit or name it in AwarenessOnlyText; the 10:45 resend drops a disputed 9:45 name silently (MorningEmailShrinkResend sibling); C3 waits on app.py.
Owner Q1 REC hold the add (kept; rationale changed). Q2 REC CHANGED from planner's "re-check" to "no, out of Home's lane for the day; the 📋 Watchlist page re-checks and sizes it" (matches the 12-24 Q-B rule, 09:45 set only).


---

## C1 build spec, review and carry-overs

Commit: `fix(grow): hold a grow today name whose price sources disagree` (Build = implementer; Opus reviewer citation;
gate files). Inputs: c:/tmp/xcheck_grow/planner.md + adversarial.md. Owner 12-26: Q1 hold adds on a dispute; Q2 no Home
re-check (a 09:45-disputed Watchlist name is out of Home's lane for the day; no watchlist_lane record change).
C2 (cron wiring, headless_alert_engine / notify / cron_runner) and C3 (app.py) are LATER commits. Nothing calls the new
kwarg in C1: every existing caller is byte-identical apart from the new always-present key(s).

## Rules carried from F-385 (docs/plans/xcheck-buy-hold.md; stock_analyzer/price_dispute_hold.py)
- `price_dispute_hold.ticker_input(ticker, measured, *, paused)` → state DISPUTED / AGREE / UNCHECKED (reuse; don't copy).
- DISPUTED → held, no size, reason + clears_when from `price_dispute_hold._hold(name, st)` (gate_id None, an abstention).
- UNCHECKED (paused, failed read, no row) → sized, with `price_dispute_hold._unchecked_note(name)` attached.
- AGREE → unchanged.

## 1. New gate module `stock_analyzer/price_check_run.py`
A per-run reader the cron (C2) and app (C3) will build; pure apart from the injected callables. Never raises.
- `make_reader(crosscheck, now, paused, log=None)` → reader object / closure with:
  - `prefetch(tickers)`: ONE `crosscheck(list)` call for the not-yet-read names (crosscheck = `data.crosscheck_prices` /
    `orchestrator.crosscheck_batch` shape: {T: row} or {}); measured_at = `now()` at the call; stores
    `ticker_input(T, {"rows": rows, "measured_at": at}, paused=paused)` per name.
  - `state(ticker)`: the memoised state; on a miss, one `crosscheck([ticker])` call (refills). An exception in crosscheck →
    UNCHECKED for those names (memoised, not retried in the run). `paused` True → UNCHECKED, zero calls.
  - On DISPUTED, calls `log(price_dispute_hold.log_line(T, state))` once per name if `log` given.
  - `disputed()` → sorted tickers read as DISPUTED (C3's memo signature signs only this set; adversarial #8).
- Add to `_GATE_FILES` (.claude/hooks/pre_tool_checks.py) + its reason line in docs/review-policy.md + the
  tests/test_pillar_ceiling.py count pin. Lane A's last commit set the count; re-read it live before editing.

## 2. daily_briefing.py
(a) New kwarg `price_check_for=None` on `build_daily_briefing` (5558) and `_grow_today` (936). It is a reader from §1
(prefetch / state). None = not wired = byte-identical (apart from new keys).
(b) TREND GATE (adversarial #3): inside `build_daily_briefing`, pass the reader to `_grow_today` ONLY when
`trend_hold.status(trend_state) == trend_hold.STATE_CLEAR`; otherwise pass None (hold, unknown, not wired → zero calls; the
G-37g population built by `trend_hold.apply_to_grow` ~6069 stays unchanged). Pin with a call-count spy.
(c) Placement (adversarial #2): the check runs in the SLOT-FILL loops, not over the whole candidate pool:
  - curated selection (~2366-2376), mover selection (~2384-2394), the ETF pick selection (~2737; find the ETF lane's own
    selection loop).
  - Before the curated loop, `prefetch` the tickers the loops would pick with no disputes (the first `max_picks` by the
    existing sector rule + the first `MOVER_MAX_PICKS` movers + the ETF pick(s)), so the normal case is one batch call.
    `state()` per name inside the loops; a refill name costs one per-name call.
  - DISPUTED: the name is NOT appended, takes NO sector slot (`_seen_sectors` unchanged), never joins `overflow_picks`
    (exclude it from `_picked_t`-based leftovers too), is popped from `_g32_pick_src` if present, and is appended to a new
    always-present list `price_held_picks` as {"ticker", "reason", "clears_when", "check": "price_dispute", "gate_id": None,
    "kind": "pick" | "mover" | "etf"} with NO sizing. Then `continue`, so the next confirmed candidate fills the slot.
  - UNCHECKED: appended as now, with `price_unchecked` = `_unchecked_note(name)` on the pick dict.
  - Every return path of `_grow_today` (incl. early returns: held day, bear, unread, not-today, after-close ~1543-1687)
    carries `price_held_picks` ([] when nothing held; the key always present).
(d) Held adds (owner Q1): `_entry_verdict` (~1250) gets `check_price_dispute` in its `checks=` tuple (~1277) with the
price_check input from the reader's `state(ticker)` when the reader is set (grow_lane False: an add is held, not Grow's own
emailed pick), so a disputed add lands in `entry_held_adds` with check "price_dispute" (already rendered). Reader None →
the tuple is unchanged. Check the real `entry_eligibility.check_price_dispute` signature (F-385) before wiring.
(e) No SIZING_FORMULA_VERSION / BUDGET_SIZING_VERSION change (adversarial #1: per-name holds since v4 shipped without a bump;
v4 note ~203-205). Add NO comment-block version line. The commit body says why in one line.
(f) Regenerate the grow_today golden only for the new key(s).

## 3. Bucket registries (the new key `price_held_picks`)
- redeploy_buy_check.py: add to `_GROW_PICK_HOLD_BUCKETS` (:63) and `_GROW_DEFAULT_CLEARS` (:84).
- watchlist_lane.py: `VETO_KEYS` (:213), so `grow_vetoes` vetoes the SAME ticker only (per-ticker set, :379-407 / :599).
  It joins `_ALWAYS_KEYS` (:247) automatically; verify every `_grow_today` return path carries it, or the lane reads unread.
- stale_withhold.py `_GROW_MARKET_BUCKETS` (~1899): add (it depends on neither the book nor the sector).
- trend_hold.py `HELD_LIST_KEYS` (~404): add. ALSO reword `held_lists_caption` (~433) if it says "context only" (golden
  rule, adversarial #12): it must state the decision (these names are held today and why), not "context". Show the exact
  before/after in the report.
- gate_ledger.py (~80): add to the unledgered-abstentions comment; pin that ledger rows are identical with and without it.
- grow_dropoff.py (~73, ~174): a new reason code "price_dispute" with the label "its two price sources disagree".
- evening_debrief.py (~485): the bucket's label "price sources disagree".
- entry_day_view.hold_kind: NO new kind; add a test that hold_kind({"check": "price_dispute"}) returns None.

## 4. MUST FIX (adversarial #6): the Grow-lane exemption for a name Grow now price-holds
- budget_view.postpass: the cache it builds gets `price_held` = sorted tickers of grow_today["price_held_picks"] (always
  present when the cache is built; [] when none). The key rides the existing `_new_position_budget_cache` coord_freshness
  registration (confirm in stock_analyzer/coord_freshness.py; no new key there).
- entry_rr_hold.in_lane (:92): when `grow_list_known(budget, today)` and `budget["price_held"]` is a list containing `tk`,
  return False before the allocation loop (Grow's own call on this name today is a hold, so the surface applies its own legs:
  F-385, G-40 stretch, R:R). A cache with no `price_held` key (pre-C3) behaves exactly as now. Update the docstring.
  Every in_lane caller (buy_decision.py:150, headless_alert_engine.py:2235, app.py 3099 / 3717 / 35250) inherits it; list in
  the report which legs each caller applies on False, so the reviewer can confirm the class (F-385 + G-40 + R:R) is fixed.

## 5. Tests (new tests/test_price_check_run.py, tests/test_grow_price_hold.py; extend existing pins)
- reader: one batch call for prefetch; a per-name call on a miss; exception → UNCHECKED, not retried; paused → zero calls;
  log once per DISPUTED name; disputed() set.
- Grow: a disputed curated pick, mover and ETF pick each → price_held_picks with the exact reason, no sizing, no _g32 entry,
  not in overflow_picks, no sector slot taken; flat day (GROW_MAX_PICKS_DEFAULT) → the next confirmed pick fills the slot;
  AGREE unchanged; UNCHECKED sized with the exact note; reader None → golden (new key only).
- trend gate: hold / unknown / not wired → zero reader calls, G-37g records identical; clear → reader called.
- adds: a disputed add → entry_held_adds with check price_dispute; no ledger row.
- registries: the redeploy / watchlist_lane class tests include the new key; the lane VETO drops the same ticker only;
  every _grow_today return path carries the key (held day, bear, unread, after close).
- in_lane: price_held contains tk → False; absent key → unchanged; other day's cache → unchanged rules.
- time matrix (reader call-count spies through build_daily_briefing): Sat 12-26 forced run, 12-25 holiday, Mon 12-28 08:30
  pre-open, 12-24 13:05 half-day after close → zero calls; DST days 2026-11-02 and 2027-03-15 at 09:45 → normal.
Run targeted tests + `python scripts/check_antipatterns.py` + `python scripts/check_constants_documented.py`; grep for text
pins of any reworded caption. Leave the full suite to the hook. Do not commit or push.

## C1 review (Opus claude-opus-5-5, 2026-12-26 ~16:00 ET): SHIP, 0 blocking; confirming round SHIP
Lead applied: held item carries composite_score; the _PENDING_C3 guards fail when the renderer reads the key.
C2 / C3 MUST carry:
- C3 MUST-FIX: entry_rr_hold.in_lane reads price_held only when grow_list_known; after a trade bumps the epoch, lane_budget
  is None (buy_decision.py:149, app.py ~3101) and an unreleased Grow allocation returns True again, so Analysis skips F-385 /
  G-40 / R:R for a name Grow price-held today (contradicts stale_withhold, which keeps price_held_picks as a market hold
  after a trade). Fix: check price_held against the raw cache with a same-day test, outside the grow_known branch (planner
  or lead decides).
- C3: remove _PENDING_C3 in tests/test_m2_c8_trend_held_lists.py (~171, ~193). If C3 passes the bucket into
  _render_grow_held_lists as an argument (like the five `passed` buckets), the guards DON'T fire: the C3 review must
  confirm the exemption is gone either way.
- C3: memo signature over price_check_run.disputed(); _SYNTH_SCHEMA_VER bump (coordinate with lane A); Home's held line
  wording (adversarial #7: "TK: no longer a buy today (its two price sources disagree …). Its N sh stay held."); the release
  popover must render when Grow has no sized pick left; on Home reuse the held-position batch read with a measured_at stamp.
- C2: cron lane_read / headless_alert_engine._grow_lane_cache don't carry price_held; the lane veto line wording; consider
  one batch read for the qualifying add rows before the bull add loop (~2929) instead of one call per add.
- Flat day: a disputed held name can show in adds_paused as "would qualify" (no size): accepted.


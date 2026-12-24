# LeverageLimits C4 (drawdown tier): build spec

MODEL: claude-opus-5-5 (planner, read-only at HEAD `8fbf7163` plus the uncommitted C0 tree)

**DESIGN VERDICT: PROCEED WITH CHANGES.**
- The engine and wiring below are sound and do not depend on the tier's values.
- But the tier as decided on 12-21 (-10% / 63 sessions / 1.75x) **binds today** (estimated -27.7%) and, at today's equity, keeps binding for about 19 to 32 more sessions. From the day the S&P trend hold lifts it would size no app buys.
- Build C4a, then C4b.
  - C4a is dormant (sizes byte-identical) and can ship first.
  - **Do not push C4b until the owner has run SQL A (§8) and answered Q1 (§9).**

## 1. Binding today

### 1a. Could the code's read differ materially from the owner's estimate?
No. None of the following can clear the tier.

- **Masking** (`account_row_trust.exclude_stale_rows`). A masked row is skipped as a peak.
  - Clearing the tier would need every row above about -19.7% versus 10-09 removed: 09-25 to 10-21, plus the hidden late-October rows.
  - If only 10-09 were masked, 10-01 (-9.0%) still gives about -20.6%.
  - A masked as-of row (12-23) is unread, so the lower tier applies anyway.
- **Settled rule** (§2 D3: cash read on the row's own ET date at or after 16:00). Same argument: it only removes rows.
- **Peak and window.** Same peak search. The window is 63 NYSE sessions ending at the as-of session.
  - For as-of 12-23 the window starts on 09-25. That equals the owner's 63 rows, since every session has a row.
- **Flows.** raw_dd equals adj_dd on every row, so there is no flow in the window, and D5 changes nothing.
  - **The only thing that could overstate the drawdown is a real withdrawal missing from `account_flows`.** The owner should confirm none happened between 09-25 and 12-23.
- **Rows before 10-12** stored the truncated-share gross. That understated the September and October highs, so the real drawdown is, if anything, deeper.

**Result:** the read gives about -28%, which is in the tier.
- Live leverage is about 1.96x, so B is "called": **no app-sized buy**.
- Without the tier there would be about 0.29x of net capital of room.

### 1b. What it does from today and for how long
**Today, while the trend hold binds.** No sizing change: G-37 already holds every entry. But the Home line, the Risk Analysis banner and the Summary card will read "at or above your 1.75× limit" plus the tier clause.

**From the day the hold lifts.** Every app size is held until leverage falls under 1.75x or the tier ends.

**Roll-off at today's equity.** The tier ends once every usable row at or above E_now/0.9 (about -19.7% vs 10-09) has left the 63-session window. A row dated B leaves at as-of B+63, so the first day off is B+64 sessions (NYSE calendar from constants):

| Last row above -19.7% | First day off | Binding sessions from 12-24, inclusive |
|---|---|---|
| 10-09 (only, hypothetical) | Tue 2027-01-12 | 12 |
| 10-21 (-8.5%, last such row shown) | Mon 2027-01-25 | 19 |
| 11-05 (if hidden late-Oct / early-Nov rows clear it) | Tue 2027-02-09 | 30 |
| 11-09 (the one Nov/Dec row the sort hid) | Thu 2027-02-11 | 32 |

So, at today's equity, the tier binds **about 19 to 32 more sessions, ending between late January and mid-February 2027**.
- **A recovery shortens it.** About +24.5% is needed while 10-09 is in the window, about +20% against 10-14 (-3.3%), and about +14% against 10-21 (-8.5%).
- **A further fall lengthens it.**

**What would make it exact.** Three inputs:
- Every row from 10-22 to 11-09 in date order. The text sort plus LIMIT 40 hid all rows between -10.0% and -23.5%.
- Each row's settled and left-out flags.
- The flows.

SQL A returns `first_day_off_at_todays_equity` directly, and SQL B lists every row.

### 1c. An old-regime drawdown
The 10-09 high came at **3.06x**; the rows from 09-25 to 10-21 ran at 2.7-3.3x.
- **Q4's rationale.** "A -10% drawdown at ~2.0x already reads ~2.25x." The tier exists to stop adding leverage into a FRESH giveback.
- **Today's -28% is a giveback that has already played out.** The book has been deleveraged (1.51x on 12-15, about 1.96x now). The November low was -41.6%, and the account is about 14 points off that low.
- **B-core's 2.25x limit** already stops app sizes from rebuilding a 3x book.
- **Owner override buys can still rebuild one.** B governs app sizes only. This is the best argument for keeping some memory.

### 1d. Alternatives (owner decides; the values were set 12-21, before this figure was known)

**A. Keep -10% / 63.**
- Today: 1.75x, for about 19-32 sessions.
- Pros: no change; it matches "no app-sized buys while in drawdown"; it is the most conservative.
- Cons: it holds every app size for about 4-7 weeks, likely past the hold lift (rank rule 1). The reason is a high set under 3x.

**B. `LEVERAGE_GIVEBACK_LOOKBACK_DAYS` 63 → 21.**
- Today: 2.25x. The window is 11-24..12-23, its high is 12-03 (about -26.1% vs Oct), so today reads about -2.2%.
- Pros:
  - It is a constant-only change.
  - Both 2026 episodes crossed -10% within about 6 sessions of their high.
  - A continuing slide still fires, because the window's high follows the slide.
  - It forgets only a drawdown that has stabilised.
- Cons:
  - A slow grind past -10% over more than a month never triggers.
  - An unrecovered drawdown older than 21 sessions stops counting; 2.25x still caps.

**C. Count the high only from rows on or after 2026-12-23 (the B-core regime), rolling 63.**
- Today: 2.25x.
- Pros: it targets the old-regime point exactly and keeps the 63-session memory.
- Cons:
  - It needs a new date constant and a `since` bound in `read`.
  - The window is short until about March.
  - Overrides weaken the "regime closed" premise.

Not recommended:
- A deeper line: -20% binds today, and -30% flips on noise (12-22 read -30.3%).
- A recency rule (high within 21 sessions): close to B, but it needs code. `read` returns `peak_sessions_ago` so it can be added later.

**Planner's lean (owner's call): B.** C4's code is identical under A and B; C needs one more `read` parameter.

## 2. Design decisions made here (not owner policy; object if wrong)

**D1. Unread flows count as an unread tier input, so the lower tier applies.**
- This is chosen over "unadjusted with `flows_checked=False`".
- Reason: an unadjusted series fails OPEN on a deposit inside the window, which hides the drawdown.

**D2. The window is the last `LEVERAGE_GIVEBACK_LOOKBACK_DAYS` NYSE sessions ending at the as-of session, not "the last 63 rows".**
- A skipped EOD row must not pull an older high into the window.
- The end date is deterministic.
- At HEAD this gives the same result as 63 rows.

**D3. A usable row meets all three conditions:**
- it is not masked by `exclude_stale_rows`;
- its `net_equity` is finite;
- it passes `performance_review.valid_account_snapshot_row`: cash read on the row's ET date at or after `ALERT_EOD_HOUR_ET`. This is the one validity rule the app uses everywhere (period_attribution.py:236, scorecard.py:192).

Consequence: a failed 16:00 broker sync, or a trade logged a day late (it masks yesterday's row until the nightly repair), makes the next day's read unread, so 1.75x applies for that day (Q5).

**D4. As-of is the last NYSE session strictly before today ET, all day.**
- This is the trend_hold rule (`market_trend.as_of_session`).
- Rows dated after as-of are ignored.
- The as-of row must exist on that exact date, or the read is unread.

**D5. The drawdown is measured against the peak, with flows counted only after the peak.**
- Peak = argmax of the flow-adjusted series. It is base-invariant; ties go to the latest date.
- `dd = (eq_now - F(peak_date, as_of] - eq_peak) / eq_peak * 100`.
- The retired giveback's `(adj_now - adj_peak) / adj_peak` mis-sized the denominator by any flow before the peak. Example: 100, then a +100 deposit, 220, 198 reads -18.3% where the true figure is -10.0%.
- A peak at or below 0 makes the read unread.

**D6. `account_row_trust.giveback_snapshots` is renamed `drawdown_snapshots`, with the same body.**
- It returns None when every exclusion is a "couldn't check" reason, which gives `WHY_CHECK`.
- Add `UNCHECKED_REASONS = (_JOURNAL_UNREADABLE, _CHECK_ERRORED)`.
- Only tests read the old name: test_n1_readers_c11.py:91-144 and test_r7_c11_wiring.py:115. That assertion becomes `"_art_mod.drawdown_snapshots"`.

**D7. `tier_ctx = {"drawdown": read_result}`, and `limit_for` decides.**
- `read` never compares against the line.
- `leverage_limits` still imports only `math` and `stock_analyzer.constants`.
- Production always passes `equity_drawdown.tier_ctx(...)`, which is always a dict. None means "not wired", i.e. the normal limit, and is used by tests only. The AST pins both ends.

**D8. No new `st.session_state` key.**
- The app reuses the existing day-scoped raw caches `_account_daily_snapshots_full_cache_<day>` and `_account_flows_full_cache_<day>` (app.py:20346, 46477, 48050, 48225; same loaders).
- Masking runs per call against `_budget_strict_trades()`, which every trade write busts.
- The tier fields ride `_new_position_budget_cache` (TIER_GATE, coord_freshness.py:205), so there is no coord_freshness change.

**D9. Versions go 9 → 10 in C4b**, kept equal: daily_budget.py:79 and daily_briefing.py:211.
- Reason: a stored `rec_shares` can now be smaller.
- The golden regeneration must show only the `"sizing_version"` lines.

## 3. C4a: engine and wording, DORMANT (`feat(sizing)`, Opus review)

Dormant because no production caller passes `leverage_ctx` yet, so `tier_ctx` is None and the normal limit applies. Production sizes are byte-identical. The caches gain `limit_tier: "normal"`.

### 3.1 constants.py
- **Delete :160-161.** These are `LEVERAGE_GIVEBACK_MIN_HISTORY_DAYS` (5) and `LEVERAGE_GIVEBACK_CONFIRM_DAYS` (2). Rewrite the :150-157 block comment.
- **:158 / :159 comments.** Replace "No production reader until C0 / C4; kept as …" with "Gate input of the leverage limit's drawdown tier (LeverageLimits C4: `equity_drawdown.read`, `leverage_limits.limit_for`)". For :159, use "rolling window in NYSE sessions ending at the previous completed session".
  - The values stay. If Q1 = B, the C4b commit body states `LEVERAGE_GIVEBACK_LOOKBACK_DAYS` 63 → 21.
- **Add after :189-193:**
```
LEVERAGE_LIMIT_DRAWDOWN_X = 1.75  # GATE (LeverageLimits C4 drawdown tier; owner 2026-12-21 Q4,
# docs/plans/leverage-limits-b.md). The new-buy leverage limit, all day, when the previous completed
# session's account record is at or below LEVERAGE_GIVEBACK_DRAWDOWN_PCT under its flow-adjusted high
# over the last LEVERAGE_GIVEBACK_LOOKBACK_DAYS sessions, or when that drawdown can't be read (Q5).
# Must stay below LEVERAGE_LIMIT_X (test-pinned). Sizes only: never a sell, a stop or a call.
```

### 3.2 equity_drawdown.py (the C0 file)
**Imports.** Add these:
- `from stock_analyzer import account_row_trust`
- `from stock_analyzer.constants import LEVERAGE_GIVEBACK_LOOKBACK_DAYS`
- `from stock_analyzer.market_time import ET`
- `from stock_analyzer.performance_review import valid_account_snapshot_row, prior_trading_day`

It must not import margin, streamlit, leverage_limits or daily_budget.

**`_parse_date` NaT fix.** In the datetime branch: `d = x.date(); return None if d != d else d`. Delete the C0 comment at test_equity_drawdown.py:88.

**Constants.**
- `STATE_MEASURED = "measured"`, `STATE_UNREAD = "unread"`.
- Fixed reasons:
  - `WHY_LOAD` = "the account history couldn't be loaded"
  - `WHY_CHECK` = "the account history couldn't be checked against the trade journal"
  - `WHY_FLOWS` = "deposits and withdrawals couldn't be read"
  - `WHY_DATE` = "today's date couldn't be read"
  - `WHY_NO_HIGH` = "no account record in the window has a positive equity figure"
  - `WHY_ERROR` = "the drawdown check failed with an error"
- Per as-of reasons, where D is `_fmt_session(as_of)`:
  - "there is no account record for the D close"
  - "the D close record doesn't match the trade journal yet (a trade logged after it)" (masked, mismatch)
  - "the D close record couldn't be checked against the trade journal" (masked, reason in `UNCHECKED_REASONS`)
  - "the D close record has no equity figure"
  - "the D close record's cash wasn't read after that day's close"
- `_fmt_session(d)`: fixed weekday and month tuples. Output must equal `market_trend.fmt_session` ("Wed Dec 23"). Do not import market_trend.

**`unread_ctx(why, as_of=None)`** returns `{"drawdown": _unread(why, as_of)}`.

**`read(snapshots_df, flows, *, now_et, excluded=(), lookback=None) -> dict`.**
- Pure; never raises; never mutates its inputs.
- Always returns these keys: `state`, `drawdown_pct`, `peak_date` (ISO), `as_of` (ISO), `why`, `lookback`, `peak_sessions_ago`, `rows_used`.

Steps:
1. If `lookback` is None, use `LEVERAGE_GIVEBACK_LOOKBACK_DAYS`.
2. `as_of = prior_trading_day(now_et.astimezone(ET).date())`. A naive `now_et` counts as ET. On failure: unread, `WHY_DATE`.
3. `snapshots_df` None: unread, `WHY_LOAD`.
4. `flows` None: unread, `WHY_FLOWS` (D1).
5. Build records with `_parse_date`. Drop None dates and dates after as-of.
6. Window: from as-of minus (lookback - 1) NYSE sessions (loop `prior_trading_day`) through as-of.
7. As-of row (`d == as_of`; take the last if there are duplicates). Each failure below is unread with the matching text:
   - absent;
   - in `excluded` (mismatch or unchecked);
   - `_num(net_equity)` is None;
   - fails `valid_account_snapshot_row`.
8. Usable rows (D3), ascending. Run `flow_adjusted_equity_series(usable, flows)`. Peak = max adjusted value, latest on a tie. If `eq_peak <= 0`: unread, `WHY_NO_HIGH`.
9. `flow_since = sum(amt for (fd, amt) in _parsed_flow_events(flows) if peak_date < fd <= as_of)`.
10. `drawdown_pct` per D5. If not finite: unread, `WHY_ERROR`. `peak_sessions_ago` = the NYSE sessions in (peak, as_of]. Then return measured.
11. Wrap the body in a try. Any exception gives unread, `WHY_ERROR`.

**`tier_ctx(acct_df, flows, trades_df, *, now_et) -> dict`.** Always returns a dict; never raises.
```python
if acct_df is None: return unread_ctx(WHY_LOAD)
masked, excluded = account_row_trust.exclude_stale_rows(acct_df, trades_df)
frame = account_row_trust.drawdown_snapshots(masked, excluded)
if frame is None: return unread_ctx(WHY_CHECK)
return {"drawdown": read(frame, flows, now_et=now_et, excluded=excluded)}
```
- Any exception gives `unread_ctx(WHY_ERROR)`.
- If `trades_df` is None, every provenance row is unchecked, which gives `WHY_CHECK` (fails closed).

### 3.3 account_row_trust.py :158-176
Apply D6: the rename plus `UNCHECKED_REASONS`. Update the docstring.

### 3.4 leverage_limits.py
**:52 import.** `from stock_analyzer.constants import LEVERAGE_GIVEBACK_DRAWDOWN_PCT, LEVERAGE_GIVEBACK_LOOKBACK_DAYS, LEVERAGE_LIMIT_DRAWDOWN_X, LEVERAGE_LIMIT_X`.

**Docstring :43.** Replace `leverage_giveback` with `equity_drawdown`. Add a paragraph on the drawdown tier.

**`limit_for(tier_ctx) -> {limit_x, tier, reasons, unread, as_of, drawdown_pct, peak_date, lookback}`.** Never raises. Define `TIER_NORMAL = "normal"` and `TIER_DRAWDOWN = "drawdown"`.
- `tier_ctx` None gives normal: `LEVERAGE_LIMIT_X`, `[]`, not unread. This is the tests-only path.
- Read `dd = tier_ctx.get("drawdown")`. If any of these holds, the result is the drawdown tier, unread, with reasons `[dd.why or "the account's drawdown couldn't be read"]`:
  - `tier_ctx` is not a dict;
  - `dd` is not a dict;
  - `dd.state` is not "measured";
  - the drawdown percent is not finite.
- If `drawdown_pct <= LEVERAGE_GIVEBACK_DRAWDOWN_PCT` (inclusive): drawdown tier, not unread.
- Otherwise: normal.
- Drawdown tier `limit_x` = `min(LEVERAGE_LIMIT_X, LEVERAGE_LIMIT_DRAWDOWN_X)`.
- Copy `as_of`, `drawdown_pct`, `peak_date` and `lookback` from `dd`.
- On an exception: drawdown tier, unread.

**`_apply` and `apply(..., *, post_sync=None, tier_ctx=None)`.**
- For a state-ok input, call `t = limit_for(tier_ctx)` and set `limit = t["limit_x"]`. This replaces `:151 limit = LEVERAGE_LIMIT_X`.
- BEFORE the gross/basis check, set these fields:
  - `limit_tier`
  - `limit_normal = LEVERAGE_LIMIT_X`
  - `tier_unread`
  - `tier_why` (the first reason, or None)
  - `tier_drawdown_pct`, `tier_peak_date`, `tier_as_of`, `tier_lookback`
- Everything else is unchanged.
- Docstring: None means not wired (tests only); production passes `equity_drawdown.tier_ctx`'s dict (AST-pinned).
- `after_buy` is unchanged; it already reads `leverage_max`.

**New `tier_clause(cache) -> str | None`.** No `$`, no markdown, never raises. Returns None unless `cache` is a dict with `limit_tier == "drawdown"`.
- Values:
  - `lim = limit_text(cache["leverage_max"])`
  - `norm = limit_text(cache.get("limit_normal"))`
  - `line = f"{abs(LEVERAGE_GIVEBACK_DRAWDOWN_PCT):g}"`
  - `n` = `tier_lookback`, or `LEVERAGE_GIVEBACK_LOOKBACK_DAYS` if missing
- Measured: `Your limit today is {lim}×, not {norm}×: the account is {abs(dd):.1f}% below its {n}-session high ({peak} close) as of the {as_of} close. It returns to {norm}× after a close less than {line}% below its {n}-session high.`
- Unread: `Your limit today is {lim}×, not {norm}×: the account's drawdown couldn't be read ({why}). It returns to {norm}× once the drawdown can be read and is less than {line}% below its {n}-session high.`
- `_fmt_session` is local, using tuples.
- Every in-tier value is at or below -10, so the figure always prints as at least "10.0%".

### 3.5 effective_capital.py
- **:48-52** Add `LEVERAGE_CTX_UNSET = object()`.
- **`budget_inputs` (:54-75)** Add `leverage_ctx=LEVERAGE_CTX_UNSET`. When it is passed, set `out["leverage_ctx"]`.
- **`resolve` (:271-317)** Add `leverage_ctx=LEVERAGE_CTX_UNSET` and forward it to `budget_inputs` at :315.
- **`reconciled_basis` (:234)** Call `leverage_limits.apply(basis, bi.get("gross_book"), post_sync=post, tier_ctx=bi.get("leverage_ctx"))`. Update the docstring.
- **`broker_fields` (:320-343)** Add these keys, read with `b.get`:
  - `limit_tier`, `limit_normal`
  - `tier_unread`, `tier_why`
  - `tier_drawdown_pct`, `tier_peak_date`, `tier_as_of`, `tier_lookback`

  They reach three places:
  - `_new_position_budget_cache` (budget_view.py:226)
  - the `_plan` summary (:1079)
  - the cron budget dict (headless ~2775)
- **`budget_log_suffix` (:368-385)** Append ` tier=<limit_tier|n/a> dd=<tier_drawdown_pct .1f|n/a>`, plus ` tier_unread=1` when the tier input is unread.

### 3.6 Wording sites (one voice: `leverage_limits.tier_clause`)
- **`leverage_decision_text.decision_text` (:110-125)** Get the clause only for today's cache. Build the text as `body + " " + tier + " " + cash clause + _TAIL`, leaving out any part that is None.
- **`budget_view.leverage_banner` (:319-330)** Append `" " + clause`.
- **`budget_view.status_line_text` (:332-350)** Append `" · " + clause` after `leverage_status_suffix`.
- **`budget_view.buy_preview` (:1125-)** Append `" " + tier_clause(basis)` in two places:
  - the leverage-state text (:1149)
  - after `leverage_after_buy_text` (:1171)
- **`notify._budget_banner` (:106-150)** Add `lines.append(leverage_limits.tier_clause(budget))` in two places:
  - the ok branch, before `floor_clause`
  - the called-by-leverage branch

  The output is already escaped, and a None line is skipped.
- **Card notes, `hold_reasons`, `buy_decision`, `entry_day_view`:** no change. They print `leverage_max`, which reads 1.75 in the tier.

### 3.7 Gate list and fences
- **`pre_tool_checks.py`** Add `"stock_analyzer/equity_drawdown.py",` next to :1672. The count goes from 233 to 234; re-read it at commit.
- **`tests/test_margin.py` `_GATE_MODULES`** Add `"stock_analyzer.equity_drawdown"`.
- **`docs/review-policy.md`** Update the count. Add this reason line: "equity_drawdown.py (LeverageLimits C4): measures the account's flow-adjusted drawdown on the previous completed session's record, which sets the leverage limit's drawdown tier (LEVERAGE_LIMIT_DRAWDOWN_X vs LEVERAGE_LIMIT_X); a wrong read sizes buys past the owner's drawdown limit or holds every buy."
- **`tests/test_leverage_limits_core.py`**
  - :993: `_SELL_AND_AWARENESS = ("margin", "equity_drawdown", "daily_budget", "hold_reasons")`.
  - :1018 no-literal test: also forbid 1.75 and -10.0.

### 3.8 docs/architecture.md (rides C4a; the suite runs `check_constants_documented`)
- Delete rows :356 and :357.
- Rows :354 and :355: say "Gate input of the LeverageLimits C4 drawdown tier (`equity_drawdown.read`, decided in `leverage_limits.limit_for`)". Row :355 also gets "rolling window in NYSE sessions ending at the previous completed session".
- Add a new row after :369:

  `| LEVERAGE_LIMIT_DRAWDOWN_X | 1.75 | New-buy leverage limit in the drawdown tier (owner 2026-12-21, LeverageLimits B Q4; C4). Applies all day when the previous completed session's account_daily_snapshots row is at or below LEVERAGE_GIVEBACK_DRAWDOWN_PCT under its flow-adjusted high over the last LEVERAGE_GIVEBACK_LOOKBACK_DAYS sessions (equity_drawdown.read; leverage_limits.limit_for), or when that drawdown can't be read (history / flows unread, previous-session record missing or left out, no equity figure). Below LEVERAGE_LIMIT_X (test-pinned). Sizes only. |`
- Check ~:4310, which describes the giveback state machine, and fix it if it reads as live.

## 4. C4b: WIRING, versions, User Guide (`feat(sizing)`, Opus review)

### 4.1 app.py (render-only wiring; no new comparison against a constant)
These are the hunks the lead claims from lane A.

**1. ~:194** Add `from stock_analyzer import equity_drawdown as _equity_drawdown`.

**2. Insert after :3479** (`_NC_UNSET = object()`). `_budget_strict_trades` (:2926) and `_get_or_offline` (:520) are defined earlier, so this is safe.
```python
def _leverage_tier_ctx():
    """The leverage limit's drawdown-tier input for today (LeverageLimits C4). Render-only
    wiring over `equity_drawdown.tier_ctx`: the day-scoped account-history / flows caches the
    Account and Reports pages share (a None entry = the last read failed: re-read here),
    masked against the strict journal. Always a dict; an unread input is the lower tier."""
    try:
        _d = _today_et().isoformat()
        _sk, _fk = f"_account_daily_snapshots_full_cache_{_d}", f"_account_flows_full_cache_{_d}"
        _snaps = _get_or_offline(st.session_state, _sk)
        if _snaps is None:
            try:
                _snaps = db.load_account_daily_snapshots()
            except Exception:
                _snaps = None
            st.session_state[_sk] = _snaps
        _flows = _get_or_offline(st.session_state, _fk)
        if _flows is None:
            try:
                _flows = db.load_account_flows_for_dedup_check()
            except Exception:
                _flows = None
            st.session_state[_fk] = _flows
        return _equity_drawdown.tier_ctx(_snaps, _flows, _budget_strict_trades(), now_et=_now_et())
    except Exception:
        return _equity_drawdown.unread_ctx(_equity_drawdown.WHY_ERROR)
```

**3. :3522-3526 (`_effective_net_capital`'s resolve call)** Add `leverage_ctx=_leverage_tier_ctx(),`. Add one docstring line at :3484-3494.
- This one site covers every app caller: :3602, :3734, :9120, :30581, :34824, :36585, :36781, :45813.
- Because of that, the Account page's own :45830 `reconciled_basis` matches Home.

**4. :51275 (User Guide budget paragraph)** Append after the "Leverage limit (since 2026-12-23)." sentences. Transcribe the values from constants at commit; if Q1 = B, write 21.

  `**Drawdown tier (since <date>).** When the account's last completed session closed 10% or more below its highest close of the last 63 sessions (adjusted for deposits and withdrawals; a record that doesn't match the trade journal, or whose cash wasn't read after that day's close, is left out), the limit is 1.75× instead of 2.25× for the whole day, and the leverage lines add "Your limit today is 1.75×, not 2.25×: the account is N% below its 63-session high (date close) as of the (date) close. It returns to 2.25× after a close less than 10% below its 63-session high." If the check can't run (account history or deposits / withdrawals unreadable, or the last session's record missing or left out), the 1.75× limit applies and the line says why.`

**5. :51624 (User Guide leverage paragraph)** After "your 2.25× leverage limit caps new buys", add "(1.75× while the account is 10% or more below its 63-session high, or when that can't be read)".

No other app.py hunk is needed. The banners, status lines and the Home line all render through `budget_view` or `leverage_decision_text`.

### 4.2 headless_alert_engine.py
**New helper**, placed after `_prior_trading_day` (:1676-1687). Import `equity_drawdown as _equity_drawdown`.
```python
def _leverage_tier_ctx(ctx, now) -> dict:
    """LeverageLimits C4: the drawdown-tier input from STRICT reads (None = couldn't read ->
    the lower tier). Memoised on ctx["leverage_ctx"], so the scan lane's morning picks and
    Watchlist block share one read; masked against the strict journal only when
    ctx["trades_read"] (else every provenance row is unchecked -> the lower tier)."""
    if isinstance(ctx, dict) and isinstance(ctx.get("leverage_ctx"), dict):
        return ctx["leverage_ctx"]
    try:
        snaps = db.load_account_daily_snapshots()
    except Exception:
        snaps = None
    try:
        flows = db.load_account_flows_for_dedup_check()
    except Exception:
        flows = None
    trades = ctx.get("trades_df") if isinstance(ctx, dict) and ctx.get("trades_read") else None
    out = _equity_drawdown.tier_ctx(snaps, flows, trades, now_et=now)
    if isinstance(ctx, dict):
        ctx["leverage_ctx"] = out
    return out
```
The implementer must confirm that `ctx["trades_df"]` is the strict frame whenever `trades_read` is set (:277-280, :542).

**Call sites:**
- **:1416-1421** (`compute_morning_picks`; `ctx` is set at :1267): add `leverage_ctx=_leverage_tier_ctx(ctx, datetime.now(_ET)),`.
- **:2386-2390** (Watchlist `_wl_eff`): add the same argument.
  - Its `budget_inputs` are inert today.
  - The argument keeps the AST pin uniform, and the memo means the scan lane does no extra read.

**`_run_daily_budget` (:2623-2785):** no logic change.
- `bi` is morning picks' `budget_inputs`, which now carries `leverage_ctx`, so `reconciled_basis` applies the same tier as the app.
- The budget dict gains the tier fields through `**broker_fields(basis)`.
- cron_runner :3373 and :4061 already log `budget_log_suffix`, so cron_runner.py needs no hunk.

### 4.3 Versions (D9)
- **daily_budget.py:79** Set `BUDGET_SIZING_VERSION = 10`, with the comment: "Version 10 (LeverageLimits C4): the leverage room uses LEVERAGE_LIMIT_DRAWDOWN_X in the drawdown tier; a stored rec_shares can be smaller or None where v9 sized it."
- **daily_briefing.py:211** Set `SIZING_FORMULA_VERSION = 10`, with the history line "10 = LeverageLimits C4: drawdown tier."
- **Golden fixture** Regenerate with `GOLDEN_REGEN=1 python -m pytest tests/test_grow_today_golden.py -q`. The diff must touch only the `"sizing_version"` lines.
- **Version pins, 9 → 10:**
  - test_budget_floor.py:140
  - test_c5_wiring.py:359-360
  - test_cron_daily_budget.py:632
  - test_leverage_limits_flow.py:615-616
  - test_sizing_coherence.py:616
  - test_sizing_path.py:608
  - test_u7_c3_wiring.py:291-292
  - Re-grep for `== 9` in case lines have moved.

## 5. Tests to write FIRST

**Fixture rows:** `{snapshot_date, net_equity, leverage, cash_as_of="<date>T21:00:30Z", journal_max_trade_id=None}`. These are valid under both EST and EDT.

**Basis for the `apply` cases:** 10,000.

### Plan test 10: tier boundaries
- `t10_exactly_at_line_is_in_tier`:
  - peak 1000, as-of 900 → `-10.0`, tier "drawdown", `limit_x == LEVERAGE_LIMIT_DRAWDOWN_X`.
  - as-of 900.01 → normal.
- `t10_evening_after_todays_eod_row_unchanged`: a Tue 12-22 18:00 ET read, with a 12-22 row at 500 present, equals the 12-22 09:45 read (as_of "2026-12-21").
- `t10_monday_after_long_weekend`:
  - Tue 2027-01-19 09:45 (MLK) → "2027-01-15"
  - Mon 2026-12-28 → "2026-12-24"
  - Sat 12-26 → "2026-12-24"
- `t10_missing_previous_session_row`: unread, "there is no account record for the Mon Dec 21 close". `limit_for` returns drawdown with unread set.
- `t10_window_edges`, as_of 12-23:
  - 09-25 is in the window; 09-24 is out.
  - A hole does not pull in 09-24.
- `t10_peak_tie_takes_latest`.

### Plan test 9: every unread input gives the lower tier, never the normal one
Parametrize through `tier_ctx` → `apply`, with gross 20,000 (2.0x, which would be ok at 2.25). Each case must give "called", `leverage_max == 1.75` and `tier_unread` True. The cases:
- acct None
- trades None
- flows None
- missing as-of row
- masked as-of row
- NaN equity
- cash read at 15:59 ET
- `now_et` None
- non-positive window
- raising frame

Also:
- `limit_for({})` and `limit_for({"drawdown": None})` → drawdown, unread.
- `limit_for(None)` → normal.

### Plan test 11: time-context matrix
- DST:
  - Sun 2027-03-14 12:00 ET → as-of "2027-03-12".
  - Mon 2027-03-15 09:45 EDT → "2027-03-12".
  - A 03-12 row with cash 21:00:30Z (16:00 EST) is usable; so is a 03-15 row with cash 21:00:30Z (17:00 EDT).
- UTC clock: 2026-12-26T02:30Z (Fri 12-25 21:30 ET, a holiday) → "2026-12-24".
- Late BUY:
  - Setup: traded Mon 12-21 14:00 ET, logged Tue. Its id is above the 12-21 row's `journal_max_trade_id`, and the row's book lacks the ticker.
  - Tue read → unread, "doesn't match the trade journal yet".
  - After the repair (book updated, max id bumped) → measured.
- Late SELL: traded Fri, logged Mon, landing on a would-be peak row. That row leaves the peak search, and the next usable row becomes the peak.
- A trade traded and logged today does not mask the as-of row.
- For every day of 2026-12 and 2027-03, `prior_trading_day(d)` equals `market_trend.as_of_session`.

### Formula and flows
- 100 → +100 deposit → 220 peak → 198 gives exactly -10.0. Pin it: the retired formula gave -18.3.
- A deposit after the peak is removed; a withdrawal after the peak is added back; baseline and unknown flow types are ignored.
- `_parse_date` returns None for `pd.NaT`, `np.datetime64("NaT")` and NaN.
- A NaT snapshot row is skipped without raising.

### `apply` in the tier
- gross 17,500 → called (1.75 is inclusive); reason "at or above your 1.75× limit".
- gross 17,499.99 → ok, room 0.01, `leverage_max` 1.75.
- In the normal tier, 17,500 → room 5,000.
- `after_buy` returns `limit` 1.75.

### Plan test 14: app vs cron parity
- Feed `budget_view.postpass` and `_run_daily_budget` (db monkeypatched) the same `budget_inputs`, with a drawdown-tier `leverage_ctx`.
- They agree per ticker on three books: HOT (≥ 1.75), at-room (1.70) and COOL (1.20).
- The cron dict has `limit_tier == "drawdown"`.
- `budget_log_suffix` contains `limit=1.75 tier=drawdown`.

### Plan test 15: pins
- Both versions == 10.
- The golden diff is version-only.
- `LEVERAGE_LIMIT_DRAWDOWN_X < LEVERAGE_LIMIT_X`.
- With DRAWDOWN_X monkeypatched to 3.0, `limit_x` is still `LEVERAGE_LIMIT_X`.
- `check_constants_documented` passes.
- Neither deleted constant name appears in `stock_analyzer/`, app.py or cron_runner.py.

### Plan test 16: golden-rule wording
Covers every `tier_clause` state, plus `decision_text`, `leverage_banner`, `status_line_text`, `buy_preview` and the notify banner in the tier.
- The clause starts "Your limit today is" and states the return condition.
- It contains none of "awareness", "informational", "only for", "sell" or "$".
- `mask=True` hides every `$` figure and leaves the clause intact.
- notify output is escaped and has no `**`.
- The numbers follow the constants: patching 1.5 / -12.0 / 21 gives "1.5×", "12%", "21-session".
- `_fmt_session` equals `market_trend.fmt_session`.

### AST pins (`tests/test_leverage_tier_wiring.py`)
- (a) Every `_effective_capital.resolve(` call in app.py and headless_alert_engine.py passes `leverage_ctx=` with a value other than `Constant(None)`.
  - Count == 3: the app call passes `_leverage_tier_ctx()`; the two cron calls pass `_leverage_tier_ctx(`.
- (b) `resolve` forwards `leverage_ctx=leverage_ctx` to `budget_inputs`.
- (c) The `leverage_limits.apply(` call in `reconciled_basis` passes `tier_ctx=`.
- (d) No production module other than effective_capital calls `leverage_limits.apply(`.
- (e) `equity_drawdown.tier_ctx` returns a dict with a "drawdown" dict for None, garbage and raising inputs.

### Fences
- equity_drawdown imports none of margin, streamlit, leverage_limits or daily_budget.
- leverage_limits imports only math and `stock_analyzer.constants`.
- No sell, stop or trim module imports equity_drawdown (the plan's test-20 list).
- equity_drawdown is in both `_GATE_FILES` and `_GATE_MODULES`.

### Measurements unchanged
- No `gate_suppressions` writer.
- The G-37 tests stay green.

## 6. Docs commit (after C4b; policy text stays on the Opus lead)
- **requirements.md G-38 (:147):** add the drawdown-tier paragraph:
  - `LEVERAGE_LIMIT_DRAWDOWN_X` 1.75× applies all day when the previous completed session's record is at or below -10% (inclusive) under its flow-adjusted 63-session high, or when that can't be read;
  - the clause;
  - enter on the first row past the line, leave when the latest row is back above it, no confirm days;
  - "sizing version 10 since C4".
- **requirements.md, new F-380:** F-379 is the highest at HEAD; re-check at commit.
- **coordination-caches.md:**
  - `_new_position_budget_cache` gains `limit_tier`, `limit_normal` and the `tier_*` fields, and `leverage_max` now holds the tier's limit.
  - No new key; `_effective_net_capital` now also reads the two day-scoped raw caches.
- **user-manual.md:** update the leverage rows and add a `LEVERAGE_LIMIT_DRAWDOWN_X` row.
- **bug-register:** log the §10 siblings.
- **live-checks:** the Home line clause; the Railway log `limit=… tier=… dd=…`; the email status clause; the Trade Journal preview.
- **Also update:** shipped-log; plan Status, recording the binding finding and the Q1 answer; CLAUDE.md queue line; memory.

## 7. Commit split
1. **C4a `feat(sizing)`, dormant.**
   - Files: constants, equity_drawdown, account_row_trust, leverage_limits, effective_capital, leverage_decision_text, budget_view, notify, pre_tool_checks, test_margin, test_leverage_limits_core, test_n1_readers_c11, test_r7_c11_wiring, the new tests, architecture.md, review-policy.md.
   - Production sizes are byte-identical.
   - One implementer pass, one Opus review.
   - Claim notify.py and budget_view.py from lane A first.
2. **C4b `feat(sizing)`, wiring.**
   - Files: app.py hunks 1-5, headless_alert_engine.py, versions 9 → 10, golden regeneration, version pins, AST pins, parity tests, time-context tests through the wired path.
   - One implementer pass, one Opus review.
   - **Push only after the owner has run SQL A and answered Q1.**
   - If Q1 = B, the 63 → 21 constant change and its architecture row ride C4b, with old → new named in the body.
3. **docs commit** (§6).

## 8. Owner SQL (read-only; percent and leverage only)

**SQL A: the read, exactly as `equity_drawdown.read` computes it.**
- Set `as_of` to the last NYSE session before today, ET. For Thu 12-24 that is 12-23.
- Constants used: LOOKBACK 63, DRAWDOWN_PCT -10.0, `ALERT_EOD_HOUR_ET` 16, holidays from `NYSE_HOLIDAYS`.
- `maybe_left_out` over-approximates the app's mask. The app also requires the late trade to change the book, so the SQL can only exclude more rows than the app does.

```sql
WITH params AS (SELECT DATE '2026-12-23' AS as_of, 63 AS lookback, -10.0::float8 AS line_pct, 16 AS eod_hour),
hol(d) AS (VALUES (DATE '2026-09-07'),(DATE '2026-11-26'),(DATE '2026-12-25'),(DATE '2027-01-01'),
  (DATE '2027-01-18'),(DATE '2027-02-15'),(DATE '2027-03-26'),(DATE '2027-05-31'),(DATE '2027-06-18'),(DATE '2027-07-05')),
cal AS (SELECT g::date AS d FROM params p, generate_series(p.as_of - 200, p.as_of + 200, INTERVAL '1 day') g
        WHERE EXTRACT(ISODOW FROM g) < 6 AND g::date NOT IN (SELECT d FROM hol)),
win AS (SELECT cal.d FROM cal, params p WHERE cal.d <= p.as_of ORDER BY cal.d DESC LIMIT (SELECT lookback FROM params)),
snap AS (SELECT s.snapshot_date AS d, s.net_equity::float8 AS eq, s.leverage::float8 AS lev,
                s.cash_as_of AS cash_ts, s.journal_max_trade_id AS max_id
         FROM public.account_daily_snapshots s WHERE s.snapshot_date IN (SELECT d FROM win)),
flag AS (SELECT sn.*,
   (sn.eq IS NOT NULL AND sn.eq <> 'NaN'::float8 AND sn.cash_ts IS NOT NULL
    AND (sn.cash_ts AT TIME ZONE 'America/New_York')::date = sn.d
    AND EXTRACT(HOUR FROM (sn.cash_ts AT TIME ZONE 'America/New_York')) >= (SELECT eod_hour FROM params)) AS settled,
   (sn.max_id IS NOT NULL AND EXISTS (SELECT 1 FROM public.trades t WHERE t.id > sn.max_id
      AND ((sn.cash_ts IS NOT NULL AND t.traded_at <= sn.cash_ts)
        OR (sn.cash_ts IS NULL AND (t.traded_at AT TIME ZONE 'America/New_York')::date <= sn.d)))) AS maybe_left_out
  FROM snap sn),
usable AS (SELECT d, eq, lev FROM flag WHERE settled AND NOT maybe_left_out),
fl AS (SELECT f.flow_date AS d,
              CASE lower(trim(f.flow_type)) WHEN 'deposit' THEN f.amount::float8 ELSE -f.amount::float8 END AS amt
       FROM public.account_flows f
       WHERE lower(trim(f.flow_type)) IN ('deposit','withdrawal') AND f.amount IS NOT NULL AND f.flow_date IS NOT NULL),
base AS (SELECT min(d) AS d0 FROM usable),
adj AS (SELECT u.d, u.eq, u.lev,
               u.eq - COALESCE((SELECT sum(fl.amt) FROM fl, base WHERE fl.d > base.d0 AND fl.d <= u.d), 0) AS adj
        FROM usable u),
pk AS (SELECT d, eq, lev FROM adj ORDER BY adj DESC, d DESC LIMIT 1),
nw AS (SELECT a.d, a.eq, a.lev FROM adj a, params p WHERE a.d = p.as_of),
dd AS (SELECT pk.d AS peak_date, pk.lev AS peak_lev, nw.lev AS asof_lev, nw.eq AS eq_now, pk.eq AS eq_peak,
              (SELECT COALESCE(sum(fl.amt), 0) FROM fl WHERE fl.d > pk.d AND fl.d <= nw.d) AS flow_since_peak
       FROM pk, nw WHERE pk.eq > 0),
holdrows AS (SELECT max(a.d) AS last_row FROM adj a, nw, params p
             WHERE a.eq > 0 AND ((nw.eq - (SELECT COALESCE(sum(fl.amt), 0) FROM fl WHERE fl.d > a.d AND fl.d <= nw.d))
                                 - a.eq) / a.eq * 100 <= p.line_pct),
rolloff AS (SELECT x.d FROM (SELECT cal.d, row_number() OVER (ORDER BY cal.d) AS rn
                             FROM cal, holdrows WHERE cal.d > holdrows.last_row) x
            WHERE x.rn = (SELECT lookback FROM params) + 1)
SELECT (SELECT as_of FROM params) AS as_of,
       (SELECT count(*) FROM win) AS sessions_in_window,
       (SELECT count(*) FROM snap) AS rows_in_window,
       (SELECT count(*) FROM flag WHERE NOT settled) AS rows_not_settled,
       (SELECT count(*) FROM flag WHERE maybe_left_out) AS rows_maybe_left_out,
       EXISTS (SELECT 1 FROM snap, params p WHERE snap.d = p.as_of) AS asof_row_present,
       EXISTS (SELECT 1 FROM usable, params p WHERE usable.d = p.as_of) AS asof_row_usable,
       dd.peak_date, round(dd.peak_lev::numeric, 2) AS peak_leverage, round(dd.asof_lev::numeric, 2) AS asof_leverage,
       round(((dd.eq_now - dd.flow_since_peak - dd.eq_peak) / dd.eq_peak * 100)::numeric, 1) AS drawdown_pct,
       round((dd.flow_since_peak / NULLIF(dd.eq_now, 0) * 100)::numeric, 1) AS flows_since_peak_pct_of_asof_equity,
       CASE WHEN dd.peak_date IS NULL THEN 'UNREAD -> 1.75x limit'
            WHEN (dd.eq_now - dd.flow_since_peak - dd.eq_peak) / dd.eq_peak * 100 <= (SELECT line_pct FROM params)
              THEN 'DRAWDOWN TIER -> 1.75x limit' ELSE 'NORMAL -> 2.25x limit' END AS tier,
       (SELECT last_row FROM holdrows) AS last_row_holding_tier,
       (SELECT d FROM rolloff) AS first_day_off_at_todays_equity
FROM params LEFT JOIN dd ON true;
```

**SQL B: diagnostic, every window row in date order plus flows, with no LIMIT.** Flows are shown as a percentage of the as-of equity.

To run it, keep SQL A's CTEs `params` through `fl` and replace everything after them with:

```sql
, nw AS (SELECT f.eq FROM flag f, params p WHERE f.d = p.as_of),
pk AS (SELECT d, eq FROM flag WHERE settled AND NOT maybe_left_out ORDER BY eq DESC, d DESC LIMIT 1)
SELECT 'row' AS kind, f.d, round(f.lev::numeric, 2) AS lev,
       round(((f.eq - pk.eq) / pk.eq * 100)::numeric, 1) AS pct_vs_window_high,
       f.settled, f.maybe_left_out,
       to_char(f.cash_ts AT TIME ZONE 'America/New_York', 'YYYY-MM-DD HH24:MI') AS cash_read_et,
       (f.settled AND NOT f.maybe_left_out AND (nw.eq - f.eq) / f.eq * 100 <= -10.0) AS holds_tier_at_todays_equity,
       NULL::numeric AS flow_pct_of_asof_equity
FROM flag f CROSS JOIN pk CROSS JOIN nw
UNION ALL
SELECT 'flow', fl.d, NULL, NULL, NULL, NULL, NULL, NULL, round((fl.amt / nw.eq * 100)::numeric, 2)
FROM fl CROSS JOIN nw CROSS JOIN params p WHERE fl.d >= (SELECT min(d) FROM win) AND fl.d <= p.as_of
ORDER BY 2, 1;
```

Notes on SQL B:
- `pct_vs_window_high` uses raw equity. With no flows in the window, which is what the owner saw on 12-24, raw equals adjusted.
- An empty result means the as-of row is missing. The read is then unread and the 1.75x limit applies.

## 9. Owner questions
- **Q1.** The tier binds today, at about -28% against the 3.06x high of 10-09. At today's equity it would hold for about 19-32 more sessions. Choose one:
  - A: keep -10% / 63 sessions.
  - B: lookback 21 sessions. This is a constant change, and the limit is the normal 2.25x today.
  - C: count the high only from the start of the 2.25x regime.

  **Planner's lean: B.** It still catches every measured 2026 giveback and a continuing slide, and forgets only a drawdown that has stabilised under the old regime. Its cost is that a slow fall of more than a month to -10% never lowers the limit; 2.25x still caps.
- **Owner fact check (not policy).** Confirm that no withdrawal between 09-25 and 12-23 is missing from `account_flows`. That is the only thing that could make the figure overstated.

## 10. Risks, coordination, sibling sites (fix the class: name, don't fix in C4)
- **ParseDateNaTSiblings (L).** account.py:219 and capital_vs_margin.py:91 `_parse_date` return NaT for `pd.NaT`. This is the same class as C4's fix. `account_row_trust` uses account's version, and its `dates.notna()` currently absorbs it.
- **EodRowFrozenCash (M · buy).** The EOD row's `cash_as_of` is the `account_cash` save time (account.py:131), so a frozen SnapTrade copy is stored as current. C5 floors only the live budget. The drawdown, return and reconciliation readers trust that row.
- **FlowRowUnreadableDropped (L).** `_parsed_flow_events` drops a deposit with an unreadable date or amount. For the tier that fails open.
- **The pre-10-12 truncated-gross regime step** understates the early highs. Disclose it.
- **Performance.** `exclude_stale_rows` replays the journal on each `_effective_net_capital` call, which runs a few times per page. If Home slows, memoise per ET day and `_coord_epoch`. That would be a new key, registered in coord_freshness.
- **Outage behaviour.** A None cache entry is re-read on each call, matching the existing readers. During a DB outage that adds two failed reads per call, and the tier stays lower, which is correct.
- **Visible once C4b ships under option A.** The Home line reads "…at or above your 1.75× limit… Your limit today is 1.75×, not 2.25×: the account is 27.7% below its 63-session high (Fri Oct 9 close) as of the Wed Dec 23 close…". There is no sizing effect while the trend hold binds.
- **Sell leg C** later reuses `equity_drawdown.read`. `peak_sessions_ago` is returned so a recency rule can be added.
- **File claims.**
  - notify.py and budget_view.py: lane A's A5 / A6 interest; claim them for C4a.
  - app.py ~:194, :3479-3526, :51275, :51624: claim from lane A for C4b.
  - headless_alert_engine.py: lane B.
- **No push in a cron window.**

---

## 11. AMENDMENTS (lead, 2026-12-24 ~14:00 ET, after the adversarial Opus pass and the owner's answers). THESE OVERRIDE §1-§10 WHERE THEY DIFFER.

**Owner answers (2026-12-24):**
- **Q1 = B.** `LEVERAGE_GIVEBACK_LOOKBACK_DAYS` goes 63 → 21. Change it in C4a: constants.py is touched there anyway, and the tier stays dormant until C4b.
- **New Q2: fall back one session.** New constant `LEVERAGE_TIER_ASOF_FALLBACK_SESSIONS = 1` (owner value).

**A1. constants.py (replaces the §3.1 note on Q1)**
- Set `LEVERAGE_GIVEBACK_LOOKBACK_DAYS = 21` with this comment: "owner 2026-12-24 (LeverageLimits C4 Q1 = B, was 63): rolling window in NYSE sessions ending at the drawdown read's as-of session; 21 sessions sit inside ACCOUNT_SNAPSHOT_REPAIR_LOOKBACK_DAYS (35 calendar days), so a masked row in the window is still repairable. Gate input of the leverage limit's drawdown tier."
- Add next to `LEVERAGE_LIMIT_DRAWDOWN_X`: `LEVERAGE_TIER_ASOF_FALLBACK_SESSIONS = 1`, with this comment: "GATE input (owner 2026-12-24, LeverageLimits C4 Q2). When the previous completed session's account record can't be used (no record, left out because a trade was logged after it, no equity figure, or cash not read after that day's close), the drawdown read uses the latest usable record up to this many sessions earlier and names its date. A record that couldn't be checked against the trade journal never falls back (lower tier)."

**A2. `equity_drawdown.read`: the as-of fallback (replaces §3.2 step 7)**
- `as_of0 = prior_trading_day(today)`.
- Candidates, in order: as_of0, then up to `LEVERAGE_TIER_ASOF_FALLBACK_SESSIONS` earlier NYSE sessions, walked with `prior_trading_day`.
- For each candidate, classify its row:
  - **usable:** present, not in `excluded`, finite `_num(net_equity)`, passes `valid_account_snapshot_row`;
  - **fallback-eligible failure:** absent, excluded with a MISMATCH reason, no equity, or unsettled;
  - **hard failure:** excluded with a reason in `account_row_trust.UNCHECKED_REASONS`.
- A hard failure on any candidate stops the walk: unread, with that candidate's text.
- Take the first usable candidate as the `as_of` used. Set `as_of_fell_back_from` = as_of0's ISO when the used date differs, else None.
- If no candidate is usable: unread, with as_of0's own failure text (the §3.2 per-as-of reasons, D = as_of0).
- The window (D2) is the `lookback` NYSE sessions ending at the as_of used. Rows after the as_of used are ignored.
- Return keys gain `as_of_fell_back_from`. `as_of` is always the date actually used.

**A3. D5 is replaced by a chained, time-weighted index (adversarial Opus).** Peak-relative flows still mis-size the denominator after the peak: a withdrawal after the peak fails open, a deposit fails closed.
- Over usable rows in the window, ascending, with `eq` = `_num(net_equity)`:
  - `idx_0 = 1.0`
  - `idx_i = idx_{i-1} * (eq_i - F(d_{i-1}, d_i]) / eq_{i-1}`
  - F = net signed flow (deposit +, withdrawal -) with `d_{i-1} < flow_date <= d_i`, from `_parsed_flow_events`.
- Any `eq_{i-1} <= 0`, or any non-finite idx: unread, `WHY_NO_HIGH` (or `WHY_ERROR` for non-finite).
- Peak = argmax idx, latest date on a tie.
- `drawdown_pct = (idx_asof / idx_peak - 1) * 100`.
- `flow_adjusted_equity_series` stays as is: unused by `read`, kept for sell leg C.
- Must-pass tests:
  - spec example 100 → (+100 deposit) 220 → 198 reads -10.0;
  - withdrawal 100 → (-50 withdrawal) 50 → 45 reads -10.0;
  - deposit 100 → (+100) 199 → 179 reads about -10.95 (assert within 0.01 of -10.9548);
  - no flows: plain `(eq_now / max eq - 1) * 100`.

**A4. Wording.** `tier_clause` measured text names the as_of used ("as of the {as_of} close"). When `as_of_fell_back_from` is set, add: " The {fell_back_from} close record can't be used yet (a trade logged after it), so the {as_of} close is used." Use the actual reason class: mismatch → "(a trade logged after it)"; absent → "(no record)"; no equity / unsettled → "(its cash wasn't read after the close)" or "(no equity figure)". Pass the reason text through `read` as `fell_back_why`. No "$", no markdown.

**A5. Extra tests (write these first)**
- a mismatch-masked as-of row falls back to the prior session, measured, with `as_of_fell_back_from` set;
- as-of and prior session both unusable → unread with as_of0's text;
- an as-of row in UNCHECKED_REASONS → unread, no fallback;
- the Monday after a masked Friday (as_of0 = Friday) falls back to Thursday; with a holiday Friday, as_of0 is Thursday;
- an unsettled as-of row (cash read 12:00 ET) falls back;
- `LEVERAGE_TIER_ASOF_FALLBACK_SESSIONS` and `LEVERAGE_GIVEBACK_LOOKBACK_DAYS` read from constants, never literals;
- window span: for every as_of in 2027 from `NYSE_HOLIDAYS`' calendar, the calendar days from window start to as_of (plus the fallback) are at most `ACCOUNT_SNAPSHOT_REPAIR_LOOKBACK_DAYS`.

**A6. Named, not fixed (lead logs it in the register):** a masked or refused row that is the window's high is dropped from the peak search, so the peak can read low (fails open). Bounded by the 21-session window sitting inside the repair lookback.

**A7. Docs:** §3.8 (architecture constants rows), docs/review-policy.md and the plan Status are done by the LEAD, not the implementer.

## 12. C4b AMENDMENTS (lead, 2026-12-24 ~15:00 ET, after the C4a Opus review and the owner's answer). THESE OVERRIDE §4-§5 WHERE THEY DIFFER.

**B1. Minimum coverage (C4a review non-blocking item 1; planner N = 10; owner 2026-12-24 "set it to 10").**
- New constant in `constants.py`, after `LEVERAGE_TIER_ASOF_FALLBACK_SESSIONS`: `LEVERAGE_TIER_MIN_USABLE_ROWS = 10`, a GATE input. The drawdown read needs at least this many usable account records (the as-of record included) in its `LEVERAGE_GIVEBACK_LOOKBACK_DAYS`-session window, which ends at the as-of record actually used. Fewer is unread, so the lower tier applies. It must stay between 2 and `LEVERAGE_GIVEBACK_LOOKBACK_DAYS` (test-pinned).
- In `equity_drawdown._read`, right after the `usable` list is built and before the `eq <= 0` check: when `len(usable) < LEVERAGE_TIER_MIN_USABLE_ROWS`, return an unread result with why = `f"only {n} of the last {lb} session records can be used (at least {N} are needed)"`, as_of = as_of0, and `rows_used` = n. The text stays plain: no `$`, no markdown.
- "Usable" means the same as in `_classify`. Masked, unchecked, unsettled, no-equity and absent rows, and rows outside the window, never count.
- Tests:
  - N-1 usable rows gives unread, and `apply` gives 1.75×; N rows gives measured.
  - When only the as-of row is usable, the read is unread.
  - After a fallback, the window ends at the as-of record used.
  - Masked, unsettled, absent and out-of-window rows don't count.
  - Pin: `2 <= LEVERAGE_TIER_MIN_USABLE_ROWS <= LEVERAGE_GIVEBACK_LOOKBACK_DAYS`.
  - The tier_clause unread wording carries the coverage reason.
- Existing C4a tests whose fixtures have fewer than N rows get padded fixtures, using a shared helper that fills the window with flat usable rows. Do not monkeypatch the constant away, except in a test that is explicitly about something else and says so in a comment.

**B2. Review to-dos carried into C4b.**
- `constants.py` `LEVERAGE_LIMIT_DRAWDOWN_X` comment: "the previous completed session's account record" becomes "the drawdown read's as-of account record (the previous completed session's, or up to LEVERAGE_TIER_ASOF_FALLBACK_SESSIONS earlier)". Also add "or fewer than LEVERAGE_TIER_MIN_USABLE_ROWS records can be used".
- app.py Leverage tooltip (~:1271): after "At or above {LEVERAGE_LIMIT_X}×", add the tier in the same f-string, built from constants. The text reads "(…× while the account is …% or more below its …-session high, or when that can't be read)", followed by "no new buy is sized". Import any missing constants into app.py's existing `from stock_analyzer.constants import (` block (~:206).
- `period_attribution.leverage_tiles` days_help (~:1047): add one sentence: "Every day is counted against the {lim}× limit, including days the drawdown tier lowered it to {LEVERAGE_LIMIT_DRAWDOWN_X}×." Build it from constants through `leverage_limits.limit_text`.
- The User Guide text (§4.1 hunks 4 and 5) says **21** sessions (`LEVERAGE_GIVEBACK_LOOKBACK_DAYS`), not 63.
  - Hunk 4 also names the as-of fallback: "if that session's record can't be used yet, the one before it, and the line names the date".
  - Hunk 4 also names the coverage rule: "fewer than 10 of the last 21 session records usable" is an unread case.
  - Use `<date>` = 2026-12-24. Keep the paragraph's existing style (literal values, as its 2.25× sentences are), transcribed from constants.

**B3. Not in C4b:** the §6 docs (requirements G-38, F-380, coordination-caches, user-manual, live-checks, shipped-log, plan Status, CLAUDE.md queue) are the lead's later docs commit. The architecture constants row for `LEVERAGE_TIER_MIN_USABLE_ROWS`, and the edit to the `LEVERAGE_GIVEBACK_LOOKBACK_DAYS` row that mentions it, ride C4b (lead), because the constants-doc gate requires it.

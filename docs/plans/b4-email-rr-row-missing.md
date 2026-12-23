# B4: email pick-card entry R:R (EmailRrBelowBarUnflagged) + G-36 whole-row-missing (deferred)

**Status:** C1 SHIPPED 2026-12-23 (EmailRrBelowBarUnflagged closed; `docs/bug-register.md` "Closed 2026-12-23 (B4 C1)"). Leg 2 (G-36 whole-row-missing, owner Y4) DEFERRED 2026-12-23 by the owner: both 12-23 premarket runs (scheduled 08:03:59 ET, manual 09:27 ET) logged `behind-close guard: <T> state=used reason=- basis=last_trade` for all 10 behind names, so Yahoo's 5-day daily history still had the 12-22 High / Low at that hour; the row was removed later the same day (lead probe ~17:25 ET). Reopen trigger: in the YahooCloseLagNoFallback row. Lane B; owner go 2026-12-23 ~16:40 ET.

## Owner decisions (2026-12-23, "approved as recommended" after a planner pass and two adversarial Opus passes)
- Q1: Finnhub's rolled `pc` or, not rolled, the missing session's last trade `c` (both 12-23 runs used `basis=last_trade`; "rolled `pc` only" would have been inert at 08:00). Applies when leg 2 reopens.
- Q2: hourly range whenever the daily range is unusable (absent row or no usable High / Low). Applies when leg 2 reopens.
- Q3: no import of `history_holes.missing_sessions` (it lists only days strictly between the first and last bar, history_holes.py ~48-72, so it can't see the trailing hole this leg is for); no second gap detector.
- Q4 (changed by the adversarial pass): the line goes on the top pick card and each 11:30 card only, not the "Other setups" rows, which state no call or size (row OtherSetupsNoDecision).
- Q5 (changed by the adversarial pass): the "check the live price before acting" class is logged as one row (CheckLivePriceLines), fixed in one pass.
- Leg 2 deferred (second adversarial pass: a `range_unavailable` result is loud, so the deferral costs at most one sell-at-open). Logged with it: BehindGuardPcNotRolled (M failed-read). Also logged: EtfPickRrNoPriceData (M buy).
- Changed by the adversarial pass, for when leg 2 reopens: the hourly fetch goes in a new non-gate I/O module (no `yfinance_provider.py` / `data.py` edit), the rolled-branch `pc == last close` belt ships with it, and T12 pins the footer text from code.

## Planner spec (claude-opus-5-5, read at `c738db3e`; kept as written, the decisions above override it)

MODEL: claude-opus-5-5 (planner, lane B). Read at HEAD c738db3e, 2026-12-23 after the close.
DESIGN VERDICT: PROCEED (two independent commits plus docs; 5 owner questions, each with a recommendation).
Lane A's uncommitted held_stop*.py / behind_stop_line.py: not touched and not depended on. history_holes.py: not imported (Q3).

------------------------------------------------------------------------------------------
## LEG 1: EmailRrBelowBarUnflagged

### Facts at HEAD
- The cron's Grow picks ALREADY carry `entry_rr`, so no new reads are needed.
  - `daily_briefing._grow_today` attaches `entry_rr = g32_shadow.shadow_measure(...)` to every new_picks / add_positions / overflow_picks item after routing (daily_briefing.py:3321-3334; the except branch sets `{"rr": None, "state": "unknown", "why": "no_bundle"}`).
  - `compute_morning_picks` returns `picks = grow["new_picks"]` and `grow` (headless_alert_engine.py:1524, :1640-1650). The cron already reads `entry_rr` from these dicts for the G-32 shadow rows (cron_runner.py:3421-3423).
  - The email picks are the same dict objects:
    - 09:45: `hi` (cron_runner.py:3239-3241), then `_leave_out_released` (:3333; `budget_room.drop_released` keeps the objects, budget_room.py:176-193), then `top_pick` / `other_picks` (:3559-3560).
    - 11:30: `go_picks` (cron_runner.py:3972-3977), then `compute_intraday_entries`, which copies the dict with `{**pick, ...}` (intraday_entry.py:189).
- The email's pick card prints no R:R today (notify.py:1121-1133 prep, :1272-1288 card). Neither does any Other setups row (:1326-1345) or the 11:30 card (:1475-1530).
- The emails carry no add cards: nothing in notify.py, morning_email.py or cron_runner.py renders `add_positions`. So the add-card question doesn't arise.
- The Watchlist email card can't be below the bar (watchlist_advisor.py:728 requires `rr >= RR_ENTRY_MIN`).
- Home's line is `grow_rr_note.card_note(item.get("entry_rr"))` (app.py:14881 pick, :15241 add; grow_rr_note.py:37-58; also `entry_day_view.py:409` for held cards). Its outputs:
  - below the bar: "Entry R:R {fmt_ratio_vs(rr, RR_ENTRY_MIN)}:1.", e.g. "Entry R:R 1.6:1." or "Entry R:R 1.97:1.";
  - no upside: "Entry R:R: no upside to the base target at today's price.";
  - unmeasured: "Entry R:R couldn't be measured (<reason>).", with the reasons from `_WHY`, or "it wasn't measured for this card" when `entry_rr` isn't a dict;
  - meets the bar: None, so nothing is printed.
  - The text is plain and its tail is gone (GrowRrNoteDisclaimer C1 `a65c8937`). It states a measured number, not advice. It passes the golden rule.

### Change (notify.py only; not a `_GATE_FILES` member)
1. `from stock_analyzer import grow_rr_note` (grow_rr_note imports only entry_rr, constants and rr_readout, so there's no cycle).
2. New helper, escaped at the sink:
   ```
   def _rr_line_html(item) -> str:
       """Home's Grow Today entry R:R line (grow_rr_note.card_note, the same function and text)
       for an email card; "" when the R:R meets the bar."""
       note = grow_rr_note.card_note(item.get("entry_rr") if isinstance(item, dict) else None)
       if not isinstance(note, dict) or not isinstance(note.get("text"), str):
           return ""
       return ('<div style="color:#a8a29e;font-size:12px;margin-top:4px">'
               + _html.escape(note["text"]) + "</div>")
   ```
3. Wire it in Home's order (budget note, then the R:R line, then the wash note):
   - top card (notify.py:1287): `{_cap_note}{_rr_line_html(_tp)}{_wash_note_html(...)}`;
   - Other setups rows (:1340, Q4): `+ "</div>" + _rr_line_html(p) + _wash_note_html(...)`;
   - 11:30 card (:1529, Q4): `{_cap_note}{_rr_line_html(e)}{_wash_note_html(...)}`.
4. A pick with no `entry_rr` key prints "Entry R:R couldn't be measured (it wasn't measured for this card)." This is the same as Home, and decided here: in production every pick carries the key, so its absence is a defect and must read as a missing measurement.
   - Test fixtures that build picks without the key must gain a measured, bar-clearing `entry_rr` (`{"state": "ok", "rr": 2.5}`), so the goldens stay byte-identical.
   - Golden fixtures: tests/test_one_morning_email_render.py:61-70 PICK / OTHER; tests/test_wash_sale_note.py:479-498.

### Tests to write first (tests/test_b4_email_rr_line.py)
- L1 `test_top_pick_below_bar_states_homes_line`: top_pick with entry_rr `{"state": "ok", "rr": 1.6}` gives exactly one "Entry R:R 1.6:1." in the HTML, and it equals `html.escape(grow_rr_note.card_note(...)["text"])`.
- L2 `test_bar_boundary`: rr 1.97 gives "Entry R:R 1.97:1."; rr 2.0 and rr 2.5 give no "Entry R:R" anywhere in the body.
- L3 `test_no_upside_line_escaped`: gives "Entry R:R: no upside to the base target at today&#x27;s price."
- L4 `test_unmeasured_reasons`: why=missing_input gives "(a price, target or stop was missing)"; why="<b>x" gives the default "(an input was missing)". No "<b>" may come from the line.
- L5 `test_missing_entry_rr_reads_unmeasured`: gives "(it wasn't measured for this card)".
- L6 `test_other_setups_rows_each_carry_their_line`: one row below the bar and one at 2.5 give one line, under the right ticker.
- L7 `test_intraday_card_carries_the_line`: `render_intraday_entry_email` with entries of rr 1.6 and 2.5.
- L8: the existing goldens stay byte-identical after the fixtures gain a bar-clearing `entry_rr`. This pins "meets the bar, nothing printed".
- L9 `test_cron_scan_email_carries_line` (pattern: tests/test_one_morning_email_cron.py): a pick from the engine payload with rr 1.4 reaches the sent body. It pins the producer end: the payload pick keeps `entry_rr` through `_leave_out_released` and the budget pass.
- L10 AST: `render_daily_action_email` and `render_intraday_entry_email` both call `_rr_line_html`, and `_rr_line_html` calls `grow_rr_note.card_note`.

------------------------------------------------------------------------------------------
## LEG 2: G-36 whole-row-missing (owner Y4)

### Facts at HEAD
- The range fetch is `data.fetch_session_range` (data.py:113-122), which calls `YFinanceProvider.session_range_unadjusted` (yfinance_provider.py:142-173). That reads the 5-day daily frame and returns None when M's row is absent.
- The guard: `check_behind` fetches the range only after `pick_close` finds a candidate (behind_close_guard.py:261-266). `decide` then returns UNCHECKED `range_unavailable` (:179-182). Hence the 12-23 08:00 email ran no breach check for M.
- The engine wires it at headless_alert_engine.py:654-662 (`fetch_range=fetch_range or fetch_session_range`).
  - The guard runs for the 08:00 premarket (cron_runner.py:1120) and the 09:45 scan's exit box (:3541). Home never uses it.
- **Is a name with an absent whole row behind today? Yes.**
  - `_last_bar` is the last bar with a Close (protective_coverage.py:138-156), e.g. 12-21.
  - With `expected_session` = 12-22, the name lands in `behind` with `sessions_behind = trading_sessions_between(12-21, 12-22) = 1` (protective_coverage.py:215-233; data.py:217-232). This is the same as the NaN-close shape, so the guard is consulted with sb == 1. Only the range is missing.
- `fetch_session_range` is shared with:
  - the buy-day fill check (headless_alert_engine.py:411; app.py:3296);
  - the journal price band (app.py:36182, then trade_entry_checks.py:1114 `bar_for_price_check`).
  - So its meaning must NOT change. That rules out putting an hourly fallback inside it.
- No hourly fetch exists anywhere in the repo (no `interval=` in stock_analyzer/, app.py, cron_runner.py or scripts/).
- `session_hours(d)` (trade_entry_checks.py:275-298) gives the DST-safe open and close, uses the early close from `NYSE_EARLY_CLOSES` (constants.py:1837-1841: 2026-11-27, 2026-12-24, ...), and is None on non-trading days.

### Interior hole (later bars exist, e.g. 08:00 12-24 with 12-21 and 12-23 present, 12-22 absent)
- The name is not behind: `_last_bar` = 12-23 = expected, so `check_behind` returns `{}` and makes no fetch.
- The premarket decides a sell-at-open on the LATEST close (F-335). A 12-22 close below the stop that 12-23 closed back above is not a sale under the stop rule. Softening an older breach is the owner-call row BehindCloseRecoveredBreach; making one is not done either.
- In session on M+1 (the 09:45 exit box, with a live today bar), the stop's last session (12-21) is older than the previous session (12-22). `stop_breach_timing` therefore returns UNKNOWN, the conditional "couldn't confirm" call (stop_breach_timing.py:203-204), which is loud and not silent.
- **Conclusion: the interior case needs nothing from G-36.** Its stop-level effects belong to lane A (HistoryHoleInvisible `c4f93333`, HistoryHoleOtherReaders).

### What `missing_sessions` is for here (Q3)
- Nothing, on the recommended answer.
  - It lists trading days strictly between the first and last bar (history_holes.py:47-50), so it can't see a trailing hole (M after the last bar), which is the B4 shape.
  - The shape B4 fixes is already found by `price_coverage`.
  - Whole-row versus NaN-close doesn't change the decision (Q2), so it needs no detector.
- B4 builds no gap detector at all. It only reads a high / low for the session that coverage already named, so "don't build a second gap detector" holds.

### Design
Range source for the guard only:
1. Use M's daily row when `fetch_session_range` gives a usable `{low, high}`. This is today's path, byte-identical.
2. Otherwise (row absent, or present without a usable High / Low; Q2) use Yahoo's REGULAR-HOURS hourly bars for M:
   - a bar is kept when its ET start time is >= M's open and < M's close (`session_hours(M)`, which handles the half day and both DST sides);
   - a bar needs finite High and Low, both > 0, with Low <= High; a bad bar is dropped on its own;
   - range = (min Low, max High) over the kept bars.
3. None when there is no usable bar, which is still UNCHECKED `range_unavailable` (loud).
- The compare is unchanged: `round(lo,2) <= round(price,2) <= round(hi,2)` (behind_close_guard.py:183), so 2dp is already met.
- **Partial coverage: no minimum bar count and no constant.**
  - The kept bars are a subset of M's regular-session trades, so a partial range always sits inside the full range.
  - Fewer bars can therefore only turn USED into NOT_USED `outside_range`, never NOT_USED into USED. Missing bars make the check stricter.
  - The price judged is always Finnhub's, never the range. The session rule (timestamp) stays the main guard against a wrong-session price.
  - Even one hourly bar is a tighter corroboration than the daily range that shipped on 12-16. A property test pins this (T9).
- A closing-auction print outside the hourly bars makes the official close fall outside the range. That gives a loud NOT_USED, never a wrong USED.
- The tz-naive index case returns None (fail loud). The daily path, by contrast, assumes exchange-local time for a naive index, but an hourly bar shifted by 4-5 h could pick up extended-hours prints.

### Files and functions
1. `stock_analyzer/providers/yfinance_provider.py` (not a gate file): new `hourly_history_unadjusted(self, ticker)`, which calls `_retry(lambda: yf.Ticker(ticker).history(period="5d", interval="1h", auto_adjust=False, prepost=False))`.
   - It returns the frame unfiltered and with NaN Close rows kept (only High / Low are read).
   - It raises on a transport failure, like `session_range_unadjusted`.
   - The docstring gives the basis: split-adjusted, dividend-unadjusted, the same as the daily unadjusted path.
2. `stock_analyzer/data.py` (not a gate file): new `fetch_hourly_history_unadjusted(ticker) -> pd.DataFrame | None`. Yahoo only, with no failover (the reason is the same as data.py:113-118). It never raises, and returns None on an exception or an empty frame.
3. NEW `stock_analyzer/hourly_session_range.py` (a gate file: it sets the bound that gates a sell decision; follows CLAUDE.md's "prefer a NEW module"). It is pure, never raises, writes nothing and adds no constant. It imports `trade_entry_checks.session_hours` and `market_time.ET` only (never `behind_close_guard`).
   - `range_for(frame, session) -> dict | None` returns `{"low", "high", "source": "hourly", "bars": n}`. It returns None for: a non-date or datetime `session`; a non-trading day; a None, empty or non-DatetimeIndex frame; a tz-naive index; a missing High / Low column; or zero usable bars.
4. `stock_analyzer/behind_close_guard.py` (gate file):
   - `_range_pair(session_range) -> (lo, hi) | None`: the current :179-181 predicate, extracted. `decide` and `check_behind` both use it, so there is one rule.
   - `_result(..., range_source=None, range_bars=None)`, additive keys. `decide` copies `session_range.get("source")` / `.get("bars")` into every result that reached the range step (USED, outside_range, range_unavailable).
   - `check_behind(coverage, port_df, *, now_et, fetch_quote, fetch_range, quote_ready, fetch_hourly=None)`:
     ```
     rng = _call(fetch_range, t, m)
     if _range_pair(rng) is not None:
         rng = {**rng, "source": "daily"}
     elif fetch_hourly is not None:
         rng = hourly_session_range.range_for(_call(fetch_hourly, t), m)
     ```
     - This sits still inside the existing `pick_close(...)["state"] is None` branch, so hourly is fetched only when the daily range is unusable AND the quote gave a candidate.
     - `fetch_hourly=None` keeps today's behaviour exactly.
   - Wording: a new `_range_words(check)` returns "Yahoo's {d} hourly range" when `range_source == "hourly"`, else "Yahoo's {d} range". It is used in:
     - `footer_sentence` USED (:391), for example: "CRWD's price history ends Mon Dec 21, 1 session before the Tue Dec 22 close this check needs. Its stop was checked on Finnhub's last Tue Dec 22 trade ($231.75, inside Yahoo's Tue Dec 22 hourly range $228.10 to $236.40) instead; its exit and risk-off checks used the older close. Check the live price before acting." (The last sentence is unchanged; see Q5.)
     - `_reason_text` outside_range (:365): "Finnhub's $X is outside Yahoo's Tue Dec 22 hourly range $L to $H".
   - `range_unavailable` keeps "Yahoo has no {d} high / low". It is still true, and now means "neither the daily row nor the hourly bars".
   - `alert_note` and `failure_item_suffix` don't mention the range and are unchanged.
   - `log_lines`: when `range_source == "hourly"`, append " range=hourly bars=N", e.g. "behind-close guard: CRWD state=used reason=- basis=last_trade price=231.75 range=hourly bars=7". Daily-path lines stay byte-identical. No cron_runner.py edit is needed (:1141 already logs `log_lines`).
   - Module docstring: point 17 becomes "either price must sit inside Yahoo's High / Low for M: its daily row, or, when that row is missing or has no usable High / Low, M's regular-hours hourly bars". Every other guarantee (pure, never raises, loud UNCHECKED, writes nothing, no constant) is restated unchanged.
5. `stock_analyzer/headless_alert_engine.py` (gate file):
   - import `fetch_hourly_history_unadjusted` from data (the :73 group);
   - `compute_protective_alerts(..., fetch_quote=None, fetch_range=None, fetch_hourly=None)`;
   - the check_behind call gets `fetch_hourly=fetch_hourly or fetch_hourly_history_unadjusted`;
   - one docstring sentence.
6. `.claude/hooks/pre_tool_checks.py`: add `stock_analyzer/hourly_session_range.py` to `_GATE_FILES` (231 to 232). Same commit: `tests/test_pillar_ceiling.py` count, plus a `docs/review-policy.md` line ("sets the hourly High / Low bound that gates the G-36 behind-close stop check").
7. `tests/test_protective_coverage_wiring.py:528` helper: pass `fetch_hourly=`. conftest.py:139-151 fails any real yfinance call, so any test that reaches the default fetcher shows itself.

### Tests to write first
tests/test_b4_hourly_session_range.py (bars built from UTC epoch stamps, converted to an America/New_York index):
- T1 `full_day_seven_bars`: M=Tue 2026-12-22, bars 09:30..15:30 ET. Gives the min Low and max High, bars=7.
- T2 `other_dates_ignored`: 12-19 / 12-21 bars in the frame don't count.
- T3 `regular_hours_only`: a 09:00 and a 16:00 bar are excluded, 09:30 is included (start == open), and a bar starting exactly at the close is excluded.
- T4 `half_day`: M=Thu 2026-12-24. The 09:30, 10:30, 11:30 and 12:30 bars are kept (4) and a 13:00 bar is excluded.
- T5 `dst`:
  - M=Fri 2026-03-06 (EST; 14:30Z = 09:30) gives 7 bars, and a 13:30Z bar (08:30 EST) is excluded;
  - M=Mon 2026-03-09 (EDT; 13:30Z = 09:30) gives 7;
  - M=Fri 2026-10-30 (EDT) and Mon 2026-11-02 (EST) likewise.
- T6 `bad_bars`: NaN, Low>High and <=0 bars are dropped one at a time; all bad gives None.
- T7 `non_trading_session`: Fri 2026-12-25 and Sat 2026-12-26 give None.
- T8 `bad_inputs_never_raise`: None, empty, RangeIndex, tz-naive index, no High column, a datetime session and a str session all give None.
- T9 `subset_never_widens` (property): over every non-empty subset of the 7 bars, `lo_sub >= lo_full` and `hi_sub <= hi_full`. So for any price, a USED on the subset implies a USED on the full day.

tests/test_b4_behind_close_hourly.py (pattern: tests/test_behind_close_guard.py; now = Wed 2026-12-23 08:00 ET; M = Tue 12-22; last_bar 12-21; sb=1):
- T10 `dec23_shape_last_trade_used`: quote t=12-22 16:00:00 ET, c=231.75; fetch_range returns None; hourly has 7 bars. Gives USED, LAST_TRADE, range_source "hourly", range_bars 7.
- T11 `rolled_pc_used`: t=12-23 07:59 ET, pc=231.75. Gives USED, OFFICIAL_CLOSE (hourly).
- T12 `daily_range_keeps_todays_path`:
  - fetch_range gives RNG and fetch_hourly is a call counter, so the counter stays 0;
  - range_source is "daily";
  - the footer and log lines are byte-identical to the HEAD strings (pin the literal 12-16 sentence from the plan doc).
- T13 `daily_row_without_usable_high_low_falls_back` (Q2): fetch_range gives {"low": nan, "high": nan} and then {"low": 237, "high": 230}. Both take the hourly path.
- T14 `outside_hourly_range`: price = hourly high + 0.01 gives NOT_USED outside_range and the exact "hourly range" reason text.
- T15 `two_dp_noise`: high = 236.4000001 and price 236.40 give USED.
- T16 `hourly_unavailable`: fetch_hourly raises, returns None, or has no M bars. Each gives UNCHECKED range_unavailable, "Yahoo has no Tue Dec 22 high / low".
- T17 `no_hourly_fetch_when_not_needed`: the counter stays 0 for wrong_session, too_far_behind (sb=2), no_stop, no_gap, breached_on_older_close and source_not_configured.
- T18 `fetch_hourly_default_none_is_head_behaviour`: daily None and no fetch_hourly give range_unavailable.
- T19 `partial_hours`: only the 09:30-11:30 bars, price inside them, gives USED with bars=3. A price above their high but inside the full day gives NOT_USED (stricter, never looser).
- T20 `wording_and_log`: exact hourly footer, exact reason, exact log line, as above.
- Time-context matrix:
  - T21 `half_day_m`: M=Thu 2026-12-24, now Mon 2026-12-28 08:00, 4 bars plus a stray 13:00 bar. t=12-24 13:00:00 gives LAST_TRADE USED; t=13:00:01 gives outside_hours (rule unchanged).
  - T22 `weekend`: M=Fri 2026-12-18, now Mon 12-21 08:00. Also a forced Saturday run, now Sat 2026-12-26 08:00 with M=Thu 12-24.
  - T23 `after_holiday`: M=Fri 2027-01-15, now Tue 2027-01-19 08:00 (after MLK). sb=1 from Thu 01-14.
  - T24 `m_before_holiday`: M=Wed 2026-11-25, now Fri 2026-11-27 08:00 (a half-day morning).
  - T25 `dst_mornings`: M=Fri 2026-03-06 / now Mon 03-09 08:00 EDT; M=Fri 2026-10-30 / now Mon 11-02 08:00 EST.
  - Trade-logged-late cases: not applicable (no trade dates in this leg).
- T26 `absent_whole_row_is_behind`: `price_coverage` with a frame of 12-17, 12-18, 12-21 and expected 12-22 gives behind, sessions_behind 1.
- T27 `interior_hole_not_behind`: a frame of 12-18, 12-21, 12-23 with expected 12-23. Gives not behind, `check_behind` returns `{}`, and every fetcher's counter is 0.
- T28 `engine_dec23`: `compute_protective_alerts` with injected fetch_quote / fetch_range=None / fetch_hourly.
  - Price below the stop gives one stop_breach alert:
    - price_basis "finnhub_last_trade", judged_session "2026-12-22";
    - the timing is today's open (08:00 clock);
    - port_df is unchanged and nothing is written;
    - `behind_close_checks[T]["range_source"] == "hourly"`.
  - Price above the stop gives no alert, and `protective_coverage.email_lines(..., close_checks=)` contains "hourly range".
- T29 AST, both ends:
  - the engine's check_behind call has `fetch_hourly=` equal to `fetch_hourly or fetch_hourly_history_unadjusted`;
  - `data.fetch_hourly_history_unadjusted` calls `_PRIMARY.hourly_history_unadjusted`;
  - the provider calls `.history(period="5d", interval="1h", auto_adjust=False, prepost=False)` (a fake Ticker records the kwargs);
  - the guard calls `hourly_session_range.range_for`.
- T30 data wrapper: raise gives None, empty gives None.
- T31 `_GATE_FILES` has the module and the count is 232.

------------------------------------------------------------------------------------------
## Commit split
- **C1 `fix(email): state grow today's entry r:r on the email pick cards`** (Leg 1). notify.py plus tests (L1-L10, fixture updates).
  - Not in `_GATE_FILES`, so the hook needs no Review citation.
  - Recommend skipping the Opus review, with this one-line reason: display wiring in a non-gate file of the reviewed gate function's unchanged text, pinned by the parity tests.
  - `Build = implementer`. It can ship before or after C2.
  - File claim: notify.py. Not while A5 holds it.
- **C2 `fix(premarket): check a behind stop when yahoo's daily row is missing`** (Leg 2, one commit; the data layer is small and unwired without the guard):
  - files: yfinance_provider.py, data.py, the new hourly_session_range.py, behind_close_guard.py, headless_alert_engine.py, pre_tool_checks.py, test_pillar_ceiling.py, review-policy.md, the tests;
  - **Opus reviewer REQUIRED** (gate files), cited as `Review = Opus reviewer (<MODEL line>): SHIP, 0 blocking; ...`;
  - `Build = implementer`;
  - **claim extension needed**: the B4 claim (two-lane-split.md:75) doesn't list data.py, providers/yfinance_provider.py or the new module. Check lane A isn't in data.py or yfinance_provider.py first: its next item, IndexReadMissingSession, may read indices through them. If it is, wait, or move the fetch into a new non-gate I/O module.
  - Don't push inside a cron window (07:55-08:10, 09:40-10:00, 10:40-11:00, 11:25-11:40, 16:25-16:45 ET).
- **C3 `docs:` (lead, Opus; policy text stays off the doc-writer)**:
  - C1 docs:
    - requirements F-305: the "Update 2026-11-30" sentence is STALE at HEAD. It still quotes the removed tail ("... Grow Today doesn't enforce the 2:1 entry bar yet ..."). Re-transcribe it from grow_rr_note.py:37-58 and add: "Since <date> (EmailRrBelowBarUnflagged, B4 C1): the 09:45 email's top scan pick card, each Other setups row and each 11:30 pull-back card print the same line (`grow_rr_note.card_note`)."
    - Register: EmailRrBelowBarUnflagged moves to Closed.
    - User Guide: only if its email section lists the card's lines (grep the `elif page == "📖 User Guide":` block for "morning email").
  - C2 docs:
    - requirements G-36 "Behind-close check" paragraph: the range comes from the daily row, else from regular-hours hourly bars (half days by the calendar; any usable bar, fewer bars only narrow it). "no Yahoo high / low" now means neither source. The check also covers the 09:45 exit box.
    - architecture.md:4619 row: hourly fallback, the new module, the data function.
    - premarket-behind-close-guard.md Status.
    - Register: YahooCloseLagNoFallback's last open leg (lane B) is done, so the row closes.
    - live-checks.md: (1) the first 08:00 after the push is unchanged; (2) the next whole-row-missing morning logs "range=hourly bars=N" and the email names the price; compare it once Yahoo fills.
    - User Guide: only if it describes the 08:00 behind check.
  - Both:
    - shipped-log;
    - new docs/plans/b4-email-rr-row-missing.md;
    - two-lane-split.md claim release;
    - CLAUDE.md lane B queue line.
  - No constant, so check_constants_documented has nothing new.

## Siblings (fix the class)
- Leg 1 (email sinks of a Grow pick):
  - top card notify.py:1287, other rows :1340 and 11:30 card :1529 are fixed;
  - the Watchlist email card :1863 can't be below the bar (watchlist_advisor.py:728), so it is not affected;
  - the emails carry no add cards.
  - New candidate row: "OTHER SETUPS (context — not the primary action)" (notify.py:1346) is an inform-only label beside Go picks that carry no decision (golden rule). It isn't in the register or the 2026-12-20 sweep (grep docs/: only a mockup). Log it as M wording after the lead checks it.
- Leg 2 (readers of a session's high / low on a whole-row-missing day), all named, not changed:
  - buy-day fill check via `fetch_session_range` (headless_alert_engine.py:411, app.py:3296);
  - journal price band (app.py:36182, then trade_entry_checks.py:1114); it already reads "unchecked" (loud);
  - `_cached_session_range` caches None for 30 min (app.py:3137-3141).
  - Interior-hole in-session timing is already UNKNOWN (stop_breach_timing.py:203-204).
- Golden-rule class (Q5): "check the live price before acting" appears at:
  - behind_close_guard.py:333, :334, :393;
  - protective_coverage.py:421, :426, :432, :445, :472.
  - The breach directive already carries the live re-check, so this is a second voice beside the decision. It isn't in the register.

## Owner questions (recommended answer first; risk of each option)
- **Q1. With the hourly range, which Finnhub price may be judged?**
  - (a, recommended) Both, as shipped under Q1 = B: `pc` once rolled, else M's last regular trade `c`. `decide` is unchanged; only the range source changes.
    - Risk: the last trade can differ from the official close by cents. The breach directive's "only if still at or below ... at today's open" absorbs this (shipped 12-16).
  - (b) Rolled `pc` only, which is Y4's literal wording.
    - Risk: at 08:00 Finnhub's quote most likely still describes M (12-14 probe t=16:00; plan Q1). The fix would then probably be inert on exactly the morning it is for, and the 12-23 shape would stay unchecked.
- **Q2. When should the hourly bars be used?**
  - (a, recommended) Whenever M's daily range is unusable: the row is absent (12-23) or present without a usable High / Low (12-15's adjusted SPY row). It is the same failure with the same safe bound, and no new detector.
    - Risk: the scope is slightly wider than Y4's words.
  - (b) Only when the row is absent.
    - Risk: needs a provider change to tell the two apart, and leaves the NaN-High/Low row UNCHECKED for no gain.
- **Q3. Import `history_holes.missing_sessions`?**
  - (a, recommended) No. It can't see a trailing hole (history_holes.py:47-50). Coverage already finds this shape, and the interior shape isn't a behind name.
    - Risk: none in the decision; departs from the CLAUDE.md design note, so the owner must OK it.
  - (b) Import it to log interior holes at 08:00.
    - Risk: duplicates lane A's HistoryHoleOtherReaders leg (6) log line, in a lane B file.
- **Q4. Leg 1 scope:**
  - (a, recommended) The top pick card, each Other setups row and each 11:30 card. Home states the line on every one of these picks, and the row names both emails.
    - Risk: on the 11:30 card the R:R is measured at that run's bundle price, not the card's pull-back "now" price. The line names no price, so it never contradicts the card.
  - (b) Top pick card only.
    - Risk: a Go pick below the bar is listed without Home's statement.
- **Q5. "check the live price before acting" (8 sites above):**
  - (a, recommended) Log one register row (M wording, golden rule) and fix the class in one pass later. B4 adds no new instance.
    - Risk: the clause stays in the 08:00 email until then.
  - (b) Fix the guard's three sentences inside C2.
    - Risk: a partial fix. protective_coverage's five sibling sentences in the same email keep the second voice, so one email would speak two ways.

## Risks / coordination
- One extra Yahoo hourly call per behind name, only when the daily range is unusable and Finnhub gave a candidate: at most ~7 calls on a lag morning, 20 s timeout each (`DATA_YF_REQUEST_TIMEOUT_SEC`, constants.py:1677). Zero calls on a normal morning.
- If Yahoo also drops M's hourly bars, the outcome is UNCHECKED, as today (loud; the lane is already red via `held_price_behind`).
- A split going ex on M gives outside_range, as today.
- Nothing is stored. The lane stays red (the exit and risk-off checks still used the older close).

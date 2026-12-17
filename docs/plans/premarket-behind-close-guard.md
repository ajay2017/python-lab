# Premarket breach check on a behind morning (PremarketBehindPrevCloseGuard)

**Status:** **SHIPPED 2026-12-16** (Design = Opus `planner` claude-opus-5-5 PROCEED; owner Q1 = B; owner confirmed `FINNHUB_API_KEY` in Railway; Build = implementer Sonnet 5.5 (C1–C3 + review fixes), lead docs; Review = Opus reviewer claude-opus-5-5 FIX-FIRST r1 → SHIP r2, 0 blocking). Left: the 08:00 read-only Finnhub probe (which path is live; settles the rolled-branch residual); live check on the next Yahoo blank-close morning; follow-up rows ScoreHistoryBehindPrice (L) and BehindCloseRecoveredBreach (L, owner call).

Register row: `PremarketBehindPrevCloseGuard` in `docs/bug-register.md` (Sev M · money). Related: YahooCloseLagNoFallback (PARKED: never patch history), YahooNaN / `docs/plans/history-pair-fill-time-eod-basis.md`.

## The problem

The 08:00 ET premarket email judges held stops on the bundle's last daily close with no live-price merge (`headless_alert_engine.py` :352-357). When Yahoo's last daily bar has a blank close (2026-12-16: every held name ended 12-14 until about 08:25 ET), a name that closed below its stop on the missing session is not in the email. The lane goes red (`held_price_behind`), but the breach isn't named. 🏠 Home is not affected (it merges Finnhub's live price).

## Two facts in the GO that are wrong at HEAD (lead-verified)

1. **The Finnhub quote is not already fetched in the cron path.** Nothing on the premarket path calls Finnhub. `FinnhubProvider.live_prices` (finnhub_provider.py ~66-90) reads `c`, `pc`, `dp` and drops `t`, `h`, `l`, `o`, so the timestamp rule needs a new call. That's at most one per behind name per run, against the 60/min free budget shared with the app; 10 s timeout.
2. **The missing bar's High / Low are not in the bundle frame.** The NaN-Close row is stripped at `yfinance_provider.py` :118, :134 and :263, again by `compute_indicators` and at `bundle_loader.py` :261. Only `session_range_unadjusted` (`yfinance_provider.py` :138-176, `data.fetch_session_range`; 5-day window, `auto_adjust=False`) keeps it. That's a new Yahoo call (20 s timeout).

## Owner question

**Q1. Which Finnhub price, before the open?** Finnhub's `t` is the time of the last regular-session price update (12-14 probe: `t` = 16:00:00, and `c` = the last trade, not the official close, e.g. SNOW 278.10 vs 278.23). So at 08:00 on a behind morning, the quote most likely still describes the missing session M: `c` = M's last trade, and `pc` = the close of the session BEFORE M (the wrong session). When Finnhub rolls `pc` forward is unconfirmed: architecture §2026-08-31 says "right around/after the open", and the app.py ~5903 comment says it lagged after a weekend.
- **A.** Official close only: use `pc` only when Finnhub has already rolled to today (then `pc` is M's official close). Probably never fires at 08:00.
- **B (planner recommends).** Official close when rolled; otherwise M's last regular-session trade `c`, only when `t` is inside M's regular hours. Both are bounded by Yahoo's M High / Low, and the email names the price used.
- **C.** Don't build; rely on Home and the red line.

Why B:
1. It is the number Home already uses before the open (app.py :4894 / :5896 → Finnhub `c`), so the email and Home agree.
2. The cents gap to the official close is absorbed by the email's own directive ("only if still at or below the stop + `STOP_RECOVERY_MARGIN_PCT` at today's open").
3. Under A the fix is probably inert at 08:00.

Alongside the build: one read-only Finnhub `/quote` probe at about 08:00 ET on a trading day (3 held names: c / pc / t / h / l) shows which path is live; and the owner checks `FINNHUB_API_KEY` on the premarket Railway service (DEVELOPMENT.md :167 lists it as optional).

## Design (planner, condensed)

**New pure module `stock_analyzer/behind_close_guard.py`** (joins `_GATE_FILES`, 189 → 190, with a review-policy line). It never raises, has no constant and reads no clock.
- `decide(...)` returns `{state, reason, price, basis, session, quote_session, quote_at, low, high}`, in three states:
  - USED;
  - NOT_USED: `too_far_behind`, `wrong_session`, `outside_hours`, `outside_range`;
  - UNCHECKED: `quote_unavailable`, `bad_timestamp`, `range_unavailable`, `bad_input`, plus `source_not_configured` and `no_stop` from `check_behind`.
- `check_behind` map: None = couldn't run, `{}` = no behind names, `{T: result}` otherwise.
- **Session rule** (trading sessions only, via `session_hours` / `previous_trading_day` / `is_trading_day`):
  1. `sessions_behind != 1` → `too_far_behind`.
  2. `t` is converted to an ET datetime (never the UTC date), and S = its ET date. A future `t` → `bad_timestamp`.
  3. S is a trading day, S <= today and `previous_trading_day(S) == M` → `pc` (official close).
  4. (Q1 = B) S == M and `t` is within M's open–close inclusive (an early close is 13:00) → `c` (last trade). S == M outside those hours → `outside_hours`.
  5. Anything else → `wrong_session`.
  6. The price must be finite and > 0.
  7. Range: if missing or bad → `range_unavailable`; the price must satisfy `round(low,2) <= round(price,2) <= round(high,2)`, else `outside_range`.
- `breach_view` applies only when the result is USED and `act_today_precedence.is_stop_breached(price, stop)`. It returns a local row copy with "Stop Last Close" / "Stop Last Session" set to M for `stop_breach_timing.decide_for_row`; port_df is never touched.
- Wording helpers: `alert_note`, `failure_item_suffix`, `footer_sentence`, `log_lines`.

**Data layer (not gate files):** `FinnhubProvider.quote_or_none(ticker)` (raw c / pc / t / h / l / o, None on any failure, api_health recorded), `data.fetch_finnhub_quote_or_none`, `data.finnhub_quote_ready` (via a small public `orchestrator.live_provider(name)`).

**Wiring:**
- **headless_alert_engine.py (gate):** `compute_protective_alerts(..., fetch_quote=None, fetch_range=None)` runs `check_behind` after coverage (:586). In the breach loop (:603-606), a name with gap > 0 can still breach through `breach_view`. The alert carries `price_basis` / `judged_session`, and `reduced` / `conditional_exit` are as normal, so a guarded breach suppresses that name's EXIT / risk-off like any breach. The payload gains `behind_close_checks`.
- **protective_coverage.py (gate):** `lane_failures` / `email_lines` take `close_checks=None` and are byte-identical when nothing is USED.
- **cron_runner.py (gate):** log lines; pass `close_checks` at :975 / :1061. **The lane stays red** (exit / risk-off / stop-basis still ran on the old history). The guard writes nothing: no frames, stored rows, floor / carry, ratchet, snapshots or score_history.

**Wording (example CRWD, history ends Mon Dec 14, M Tue Dec 15, $231.75):**
- Alert note:
  - official close: "Judged on Finnhub's Tue Dec 15 close ($231.75): the price history still ends Mon Dec 14, so check the live price before acting."
  - last trade: "Judged on Finnhub's last Tue Dec 15 trade ($231.75; the official close can differ by a few cents): …"
- Footer, used: "CRWD's price history ends Mon Dec 14, 1 session before the Tue Dec 15 close this check needs. Its stop was checked on Finnhub's Tue Dec 15 close ($231.75, inside Yahoo's Tue Dec 15 range $228.10 to $236.40) instead; its exit checks used the older close. Check the live price before acting."
- Footer, not used: today's line + " A second source couldn't confirm the Tue Dec 15 close (<reason>)."
- Two sessions missing → not used (Finnhub gives only M's close; the stop would be two sessions old).

**Siblings:**
- Fixed by construction: the breach loop and the 09:45 scan exit box (cron_runner.py :3294).
- Name only: deterioration exits (:649-655), risk-off (:780-788), protective_resend timing (:358-375 / :498-512), `cached` / `unpriced` names, held_stop.py ~400 day-2 anchor.
- Not affected: the EOD lane (must never use Finnhub), intraday, Home.
- New, to verify and log: score_history `price` for a behind name (headless_alert_engine.py :707-729 skips only `stale_as_of`), a candidate L · history.
- HeldStopsFailedWording (L) may ride along if no held_stop_wiring.py edit is needed.

**Tests:** 28 cases in the planner report:
- the 12-16 case, rolled and not rolled;
- wrong session;
- a stamp one second after the close;
- the UTC-date trap;
- the last second of the session;
- outside / at / float-noise / below the range;
- missing range;
- Finnhub failures;
- not configured;
- two sessions behind;
- the Monday after a Friday;
- the day after MLK;
- the 12-24 early close;
- the day after Thanksgiving;
- both DST changes;
- a future timestamp;
- a breach at the stop matching `is_stop_breached`;
- not behind, byte-identical;
- an engine run with no EXIT / risk-off for the breached name and port_df / held_stops unchanged;
- used but above the stop;
- the guard only adds;
- a manual stop → WATCH_CLOSE;
- the guard raising → None;
- the scan box SELL_NOW;
- a forced Saturday → NEXT_OPEN;
- the same fingerprint as a normal breach;
- non-US / ETF / quote None;
- AST wiring pinned at both ends.

**Build split:**
- C1 data layer;
- C2 new module + tests;
- C3 engine / coverage / cron wiring + tests;
- one `feat(` commit, one Opus review;
- C4 lead docs: requirements G-36 paragraph + F-335 cross-reference, architecture, register, this Status, User Guide, shipped-log.

Live check:
1. The first 08:00 run after the push is unchanged.
2. The 08:00 probe.
3. The next Yahoo blank-close morning names the Finnhub price; compare it once Yahoo fills.

**Risks:**
- Finnhub's pre-open behaviour is unconfirmed.
- A missing key makes the guard inert (it says so).
- Up to about 3.5 min of extra run time on a lag morning with 7 names.
- A split going ex that day falls back to today's behaviour.
- The card's P&L / weight stay at the older close.
- A guarded breach suppresses the name's de-risk trim / EXIT (the reviewer confirms).

## Review round 1 (Opus reviewer claude-opus-5-5, 2026-12-16): FIX-FIRST

**Blocking:** a name already breached on the older close (gap <= 0) never consults the guard, but `check_behind` still fetched for it and could return USED. The footer and failure line then said "stop checked on Finnhub's $235.00" beside an alert judged on the $231.00 older close. **Fix:** `check_behind` reads the row's gap first: gap <= 0 → NOT_USED `breached_on_older_close`, gap unreadable → UNCHECKED `no_gap`. Neither fetches, and today's text stays exactly as it was. Also fixed: the conftest fixture imports the modules before patching; "Finnhub's quote couldn't be read"; the plural "those Finnhub prices"; the footer says "exit and risk-off checks".

**Named residuals (not built):**
- **Rolled-branch mislabel (unconfirmed):** if Finnhub moves `t` into today's pre-market while `pc` is still the close of the session before M, the guard would label that close as M's. It equals the history close, which is above the stop, so it can't create a false alert, only a mislabelled footer. The 08:00 probe settles it.
- **Folded card loses the note:** a guarded WATCH_CLOSE stop folded into a deterioration EXIT loses the guard's note; the EXIT card keeps the generic (true) note.
- **Rate-limit cooldown ignored:** `orchestrator.live_provider` ignores Finnhub's cooldown. On a lag morning that's at most 7 × 10 s, inside the 60/min budget, with no effect on a normal morning.
- **Owner call (logged, not built):** BehindCloseRecoveredBreach in the register.

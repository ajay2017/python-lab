# Report-day rule a session ahead (ReportDayAhead, #25 Q3)

**Status:** Designed 2026-12-16 (Opus `planner`, claude-opus-5-5, against `4ca8bea7`; verdict PROCEED after the owner answers Q1-Q4; §Design below). Owner answered Q1-Q4 2026-12-16, all as recommended: Q1 A with dates as "(Dec 21)", Q2 no, Q3 yes, Q4 (b). **SHIPPED 2026-12-16** (C1 + C2 implementer Sonnet 5.5, C3 lead docs; Opus reviewer claude-opus-5-5 SHIP, 0 blocking; F-342). Left: the doubled date on the 🔔 Playbook header / Brief headline (cosmetic, wording batch); an optional test for the `nxt.year`-only calendar guard; live legs in docs/live-checks.md. Owner GO 2026-12-16 ~08:25 ET (scope below, "as recommended"). Risk check done 2026-12-16 (Opus `planner`, claude-opus-5-5, against `b49c0716`): KEEP, with two changes and one guard (below). File:line references are from that read; re-verify at build.

Register row: `ReportDayAhead` in `docs/bug-register.md` (Sev M · money). Builds on #25 (`docs/plans/report-day-earnings.md`, F-341, `stock_analyzer/report_window.py`, `stock_analyzer/report_day.py`).

## The problem

#25 gives a report-window state only on day 0: `trim_sizing.day0_report_state` returns None unless `days == 0` (trim_sizing.py ~140), and the earnings window counts calendar days (`days_to_earnings` ~123, `in_earnings_window` ~179, `EARNINGS_IMMINENT_DAYS` 7). So:

- **Weekend gap (money):** from Friday 16:00 to Monday 09:30, a Monday before-open reporter still reads "before the report" on the Brief (daily_briefing.py ~4499), "before earnings" / "before the report" on the 🔔 Playbook (earnings_advisor.py ~357, ~328), a danger alert (portfolio.py ~928) and the rebalancer note (portfolio.py ~1039). An order queued over the weekend fills at Monday's open, after the report. #25 already drops the trim at Monday pre-open (report_window.py ~119-121), so the exposure is the weekend only.
- **Missed by the first recommendation (the actionable part):** during Friday's session, the last session before a Monday before-open report, the deadline still says "before the report" instead of "before today's close".
- **Holiday tier:** the danger tier counts calendar days, so a Tuesday 2027-01-19 before-open reporter seen Fri 2027-01-15 (Monday is MLK Day) is days = 4 and gets the "warning … review ahead" tier (portfolio.py ~936), although Friday is the last session.

## Scope (owner GO)

Do not add a new trim meaning. Extend `report_window.state()` to days >= 1, reusing #25's CLOSED / MAYBE trims, and add a "last session" deadline.

Definition (planner): s* = today if `session_phase.phase` is PRE_OPEN or OPEN, else its next session (holidays and early closes from `session_hours` / `NYSE_EARLY_CLOSES`; calendar runs to `MARKET_CALENDAR_LAST_YEAR`).
- **Before-open timing:** s* >= report date → no session left (CLOSED, no trim). s* = the trading day just before the report → last session: deadline "before today's close".
- **After-close timing:** the day before, after the close: unchanged (the report day's session is still before the report).
- **Unknown timing:** s* = report date → MAYBE (conditional trim); Monday pre-open already gets that.
- **Weekend / holiday report date:** after the last session closes, nothing is left, whatever the timing.

Every phrase in report_window.py ~65-71 and in `report_day.alert` / `signals_view` / `PASSED_LENS` says "today", so they need dated variants (e.g. "reports before Monday's (12-21) open: no session is left to trim before it").

## Guards

- **The weekend warning stays visible** (Brief Watch, Playbook MONITOR card, "warning" alert), by reusing #25's branches; a test pins it.
- **"No session left" is not "report out":** the buy gates keep reading calendar days (entry_eligibility.py ~341, signal_reconciliation.py ~126, daily_briefing.py ~1207 / ~695), so they still see the report coming.

## Sibling sites (planner)

Fall to standing rules as in #25: app.py ~8805, ~25819, ~21787; daily_briefing.py ~5698; held_trim_owner.py ~131, ~319. `rec_events_capture.py` ~595 passes no clock (RecEventsDay0Clock), so its history rows drift further from the UI. The revision shadow (cron_runner.py ~2212, revision_flag.py ~181) stays on calendar days, as measurement. `act_trim_fold.py` ~220 / ~252 handles the new state.

## Owner questions (before the build)

Superseded by the planner's Q1-Q4 in §Design 4 below (the same three, plus Q4 found in the design pass).

## Tests (planner list)

Friday 15:59:59 vs 16:00:00 for a Monday before-open reporter; 2026-11-27 12:59 vs 13:00 (early close) for a Monday 11-30 report; Thursday 2027-03-25 after the close (Good Friday); the MLK Friday-before-Tuesday case; a Saturday report date; Sunday 2027-03-14 (DST change); after-close timing the day before, after the close (unchanged); the weekend Watch line on the Brief, the Playbook and the alerts; the buy gates still see days <= 7.

## Design (Opus planner, 2026-12-16, against `4ca8bea7`)

Verdict: PROCEED after the owner answers Q1-Q4 (the phrases are pinned by exact-string tests, so no build before Q1). No new constant; no new `session_state` key; no new `_GATE_FILES` member. Lead spot-checked portfolio.py:1086, session_phase.phase `next_session`, report_window.py:104-131, trim_sizing.py:137-143, app.py:6724 and `MARKET_CALENDAR_LAST_YEAR` = 2028 against HEAD.

### Facts that shape it
- Reusing OPEN for the last session needs almost no consumer change: act_trim_fold.py:219-220 / :252, earnings_advisor.py:721-723, `report_day.rebalance_note` (:92-93) and `report_window.deadline_text` (:143-149) already turn OPEN into "before today's close". MAYBE's never-covers / never-absorbs rule (act_trim_fold.py:323) carries over.
- Still day-0-only: portfolio.py:1086 (`if _ed == 0`), and the "today" text in `report_day.alert` (:76-78) and `report_day.signals_view` (:130-136). `PASSED_LENS` (:24) can stay.
- Buy gates compute calendar days themselves and never call `day0_report_state` / `earnings_days_by_ticker`: entry_eligibility.py:341 (ctx at :1071), signal_reconciliation.py:126, daily_briefing.py:694 / :1207, redeploy_buy_check.py:418, watchlist_advisor.py:497-498, app.py:28651.
- Cron emails carry no earnings card (headless_alert_engine.py:1227 passes no `now_et`; morning_email.py has no earnings line; pinned in test_report_window_surfaces.py ~520). No cron change.
- `session_phase.phase()` already returns `next_session` for every phase, so s* and the session after s* come from one call. No new calendar code.

### 1. Spec
**report_window.py [gate]: `state(earn_date, when, now_et)`.** Adds key `ahead` (True only from the day-ahead branch; `_out(..., ahead=False)`). Day-0 table and the UNKNOWN top branch byte-identical apart from `ahead: False`. `d > today` goes to a new `_ahead(d, w, ph, nxt)`; legacy = `_out(NOT_TODAY, w, None, TRIM_YES)`:
- `nxt` missing, or `d.year` / `nxt.year` > `MARKET_CALENDAR_LAST_YEAR` → legacy (calendar guard).
- PRE_OPEN / OPEN (s* = today, next = `nxt`): `nxt > d` (report on a weekend / holiday) → OPEN `_LAST_CLOSED_DAY(d)`, trim; `nxt == d` and bmo → OPEN `_LAST_BMO(d)`, trim; `nxt == d` and unknown → Q4(b) OPEN `_LAST_UNKNOWN(d)` / Q4(a) legacy; else legacy.
- AFTER_CLOSE / CLOSED_DAY (s* = `nxt`): s* > d → CLOSED `_NONE_CLOSED_DAY(d)`, no trim, any timing; s* == d and bmo → CLOSED `_NONE_BMO(d)`; s* == d and unknown → MAYBE `_MAYBE_AHEAD(d)` conditional (Q3 yes; Q3 no → CLOSED); amc or s* < d → legacy.
- New helpers `not_today(when)` and `ahead_pre_report(st)` (True for ahead OPEN / MAYBE, never raises). Weekday / month names from fixed tuples, not locale `strftime`. Six phrase builders, all OWNER-WORDING. `deadline_text`, `PRE_REPORT_APPLIES`, `conditional_trim_text` unchanged; update the docstring table.

**trim_sizing.py [gate]: `day0_report_state` keeps its name** (AST tests pin 5 call sites; app.py:19837 is untested, so a rename risks a NameError on 📡 Signals). None if no clock / no days / days < 0; days == 0 → `state(...)`, but if that comes back `ahead` (caller's today behind the clock) return `not_today`; days >= 1 → the result only when `ahead` is True, else None. Docstrings for `earnings_days_by_ticker` (:146-151) and `report_states_by_ticker` (:165-167).

**report_day.py [gate].** `alert`: OPEN and ahead → `("danger", "📅 **{ticker}** {phrase} ({earn}) — decide your position size before today's close")` [OWNER-WORDING]. `signals_view`: ahead → prefix "Earnings {earn}: " instead of "Earnings today ({earn}): " [OWNER-WORDING]. `reported_playbook`: `watch_reason = "no_session"` when ahead, so app.py:6724 keeps "If the report is negative, be prepared to exit at the open." on the weekend card (true before an unreleased report). Docstring.

**portfolio.py [gate].** :1086 `if _ed == 0` → `if _ed is not None` (CLOSED names are already omitted from `earnings_days`); docstring :1010-1015. `alerts()` (:918-940) unchanged: the MLK Friday (days 4) now reaches the OPEN-ahead danger branch instead of the :936 warning tier.

**daily_briefing.py [gate].** :4600 priority "medium" also when `report_window.ahead_pre_report(_rw)` (ordering only, :5161; an MLK-Friday last-session trim must not sort below day-3 items). Docstring :4197-4202, comment :4476.

**earnings_advisor.py [gate].** Docstring :624-630 only.

**app.py (not gate).** `_SYNTH_SCHEMA_VER` 68 → 69 (:8420); comment :19822; User Guide :50676 (lead writes it).

### 2. Sibling sites
- Fixed: report_window.py:104-131, trim_sizing.py:137-143, report_day.py:57-64 / :67-80 / :116-136, portfolio.py:1086, daily_briefing.py:4600, app.py:8420.
- Work unchanged (already handle OPEN / MAYBE / CLOSED): daily_briefing.py:4478-4617; earnings_advisor.py:708-724, `_recommend_core` :324-358, :482; act_trim_fold.py:216-220, :249-253, :277-278, :323; app.py:19836-19843, :20165-20180, :6530, :1660; act_sell_cover.py:109; brief_trim_merge.py:162; held_trim_owner.py:67.
- Fall to a standing rule:
  - held_trim_owner.py:127-139 / :318-321 (generic notes; CLOSED omitted).
  - app.py:8805 / :21787 / :25819, daily_briefing.py:5698: CLOSED omitted, so a standing ceiling trim can show over the weekend (the #25 Monday-pre-open precedent; name it in the commit body).
  - rec_events_capture.py:595: no clock, calendar days (RecEventsDay0Clock); legacy is faithful for day-ahead (EOD runs after 16:00, and the session's own call was the same-size earnings trim); add one line to that row.
  - Revision shadow (cron_runner.py:2213, revision_flag.py:180-181): calendar days, as measurement (DoD #8).
  - earnings_stop_cover.py:142 (CLOSED builds no trigger); `util.earnings_posture_alert_count` (REDUCE → MONITOR drops the badge on purpose); evening_debrief.py:411 and earnings_date.py:323 (facts only); EarningsZeroDayStrings sites app.py:28655 / :28660, :30858-30859, :31703-31711 (buy side / info); app.py:20228 (SignalsTrimCardConditionLast, L).
- Widened residual: OffHomeBriefAfterClose (a Brief memoized Friday before 16:00 and read off Home keeps "today is the last session" until midnight; the reviewer confirms the Brief memo is in the R3 date-change expiry set). Update that row.

### 3. Test matrix (America/New_York)
Monday 2026-12-21 report (Fri 12-18):

| Instant | BMO | Unknown | AMC |
|---|---|---|---|
| Fri 08:00 | OPEN, before today's close | Q4(b) OPEN / Q4(a) NOT_TODAY | NOT_TODAY |
| Fri 15:59:59 | OPEN | Q4(b) OPEN / Q4(a) NOT_TODAY | NOT_TODAY |
| Fri 16:00:00 | CLOSED, no trim | MAYBE, conditional | NOT_TODAY |
| Sat 12:00 / Sun 23:59 | CLOSED | MAYBE | NOT_TODAY |
| Mon 00:00:01 - 09:29:59 | #25 day-0 CLOSED | MAYBE | OPEN |
| Mon 09:30 | OUT | MAYBE | OPEN |
| Mon 16:00 | — | CLOSED | CLOSED |

- After-close timing on a weekday unchanged: Thu 12-17 15:59:59 / 16:00:00 with a Fri 12-18 AMC → NOT_TODAY. A Fri 12-18 BMO → OPEN at Thu 15:59:59, CLOSED at 16:00:00. Not the last session: Wed 12-16 15:59:59, Fri BMO → NOT_TODAY.
- MLK: Tue 2027-01-19 BMO. Fri 01-15 15:59:59 → OPEN (days 4, alert danger, Brief priority medium); 16:00 → CLOSED; Sat, Sun, Mon 01-18 10:00 → CLOSED; Tue 09:29:59 → #25 CLOSED. Unknown: Fri 16:00 → Mon = MAYBE. AMC: Fri 15:59:59 → NOT_TODAY (the days-4 warning tier is right; Tuesday's session comes first).
- Early close: Fri 2026-11-27, Mon 11-30 BMO: 12:59:59 OPEN, 13:00:00 CLOSED. Thu 2026-12-24, Mon 12-28 BMO: 12:59:59 OPEN (days 4), 13:00 CLOSED, Fri 12-25 11:00 CLOSED. Good Friday: Thu 2027-03-25, Mon 03-29 BMO: 15:59:59 OPEN, 16:00 CLOSED, Fri 03-26 CLOSED.
- Report on a weekend / holiday: Sat 2026-12-19 (any timing): Fri 15:59:59 OPEN, Fri 16:00:00 CLOSED, Sat 11:00 #25 day-0 CLOSED. Dated 2026-12-25: Thu 12-24 12:59:59 OPEN, 13:00 CLOSED.
- DST (UTC clocks): Mon 2027-03-15 BMO: Fri 03-12 20:59:59Z OPEN, 21:00:00Z CLOSED; Sun 03-14 06:59Z / 07:00Z CLOSED; Mon 13:29Z #25 CLOSED, 13:30Z OUT. Mon 2027-11-08 BMO: Fri 11-05 19:59:59Z OPEN, 20:00:00Z CLOSED, 20:30Z CLOSED (an EST-assuming clock would read 15:30 OPEN).
- Calendar boundary: Fri 2028-12-22 15:59:59, Tue 12-26 BMO → OPEN, 16:00 CLOSED. Tue 2029-01-02 BMO: Fri 2028-12-29 15:00 / 16:30 → NOT_TODAY (legacy trim); Mon 2029-01-01 10:00 → NOT_TODAY by the guard (without it, OPEN "today is the last session" on a closed market).
- Broken clock: naive `datetime(2026,12,18,15,0)`, days 3 → wrapper None (legacy); days 0 → MAYBE (unchanged). Caller days 0 but the clock date is the day before → wrapper returns the `not_today` dict.
- Buy-gate guard: Sat 2026-12-19 12:00, Fri 12-18 16:00:00 and Mon 12-21 09:29:59, held Mon 12-21 BMO name: `report_window` CLOSED and `earnings_days_by_ticker(now_et)` = {}, but `entry_eligibility.check_earnings({"earnings_days": 2})` holds "earnings in 2d", the `entry_check` path through `_days_until` returns 2, and `reconcile_signals(earnings_days=2)` gives "⚠️ Caution — Earnings in 2d". AST pin: entry_eligibility, signal_reconciliation, redeploy_buy_check and watchlist_advisor never reference `report_window` / `day0_report_state` / `earnings_days_by_ticker`; daily_briefing calls `earnings_days_by_ticker` exactly once (the `_portfolio_tuneup` kwarg).
- Weekend warning stays visible (Sat 12:00, Mon BMO, weight 19 fixture): Brief WATCH with `report_window` CLOSED, phrase in the headline, priority low, no TRIM; Playbook MONITOR, `watch_reason` "no_session", detail = phrase + NO_LONGER_APPLIES; alert "warning" with the phrase; `signals_view` 🟡, earn_flag False; no earnings-week rebalance trim.
- Friday 15:59:59 across surfaces: Brief TRIM_TO_TARGET, `report_state` OPEN, "before today's close" in the why; Playbook REDUCE "… before today's close."; alert danger with no "today (" / "earnings today"; Signals deadline "before today's close", prefix with no "today"; rebalance note led by the phrase; act_trim_fold directive " … before today's close (N shares)." labelled "in 3d".
- Byte-identity: every existing day-0 `test_report_window.py` case unchanged apart from `ahead`; for each day >= 1 NOT_TODAY case (AMC eve, Wed → Fri BMO), Playbook, Brief and rebalance outputs equal their `now_et=None` output.
- Intended changes to existing tests: `test_report_window.py::test_other_days_are_not_today` (12-17 BMO at Wed 11:00 now OPEN) and `::test_utc_clock_uses_the_et_date_not_the_utc_date` (12-17 BMO at 12-16 20:00 ET now CLOSED).

### 4. Owner questions (answered 2026-12-16: Q1 A, "(Dec 21)" style; Q2 no; Q3 yes; Q4 (b) last session)
**Q1. Wording.** A (recommended): no session "reports before Monday's (Dec 21) open; no session is left to trim before it" (weekend / holiday dated: "reports Saturday (Dec 19), when the market is closed; no session is left before it"); last session "reports before Monday's (Dec 21) open; today is the last session before it" (weekend / holiday dated: "…when the market is closed; today is the last session before it"). B: "…; the last session before it has ended" / "…; today's close is the last chance before it". Also: date style "(Dec 21)" or "(12-21)". Why A: on the Brief earnings-week why (daily_briefing.py:4541-4545, no `_deadline`) and the card text (app.py:1655-1664, size only) the phrase is the only place the deadline prints, so it must say outright that today is the deadline.
**Q2. Monday pre-market as a chance to trim?** Recommended no (as #25): `session_phase` has no pre-market phase (PRE_OPEN is 00:00-09:30, session_phase.py:90-91); FMP `when` is only bmo / amc with no clock time; #25 already reads Monday pre-open BMO as CLOSED (report_window.py:120-121).
**Q3. Unknown timing keeps the conditional trim over the weekend?** Recommended yes ("reports Monday (Dec 21); the time isn't known, so it may be out before that session opens"): `timing_for` returns "" for about 70 names FMP's free plan doesn't cover, Yahoo-only dates and a failed index, so unknown is the common case; from Friday 16:00 the next session is the report day, the same position #25 Q1 made MAYBE. "No" would drop and re-add the trim at Monday 00:00 (flicker).
**Q4 (new). Unknown timing on Friday's session for a Monday report.** (a) as planned: legacy "before the report" (an MLK Tuesday report reads days 4, the warning tier). (b) recommended: OPEN, "reports Monday (Dec 21); the time isn't known, so today is the last session sure to come before it", deadline "before today's close", definite trim. Cost: one session early for real AMC reporters.

### 5. Build split
One `fix(earnings): …` commit, one Opus review, built as two sequential implementer chunks (C1 alone would print "earnings today … after today's close" on day-ahead alerts).
- C1: report_window.py [gate], trim_sizing.py [gate], tests/test_report_window.py (the two intended edits), new tests/test_report_day_ahead.py.
- C2: report_day.py, portfolio.py, daily_briefing.py, earnings_advisor.py (docstring) [all gate]; app.py (version bump, comment); surface, buy-guard, weekend-visible and AST tests.
- C3 (lead docs): docs/requirements.md new F-342 (incl. the weekday BMO-eve 16:00-24:00 now reads CLOSED) + an F-341 cross-reference; User Guide app.py:50676; this Status; register (close ReportDayAhead, widen OffHomeBriefAfterClose, note RecEventsDay0Clock); shipped-log; live-checks (next held BMO reporter's eve + weekend; MLK 2027-01-15 if a held name reports 01-19).

### Risks
- CLOSED now covers every BMO reporter's weekday eve after 16:00, not just weekends.
- A wrong FMP "bmo" now drops the trim from the eve close on (#25 exposed day 0 only).
- A standing ceiling trim can show over the weekend and fill at Monday's open (the #25 precedent).
- Q4 earnings start mid-January: build before ~2027-01-08 and check held names' dates.

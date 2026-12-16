# Report-day rule a session ahead (ReportDayAhead, #25 Q3)

**Status:** Owner GO 2026-12-16 ~08:25 ET (scope below, "as recommended"). Not designed yet: next step is the Opus `planner` design pass, then the three owner wording questions (§Owner questions), then implementer, then Opus review. Risk check done 2026-12-16 (Opus `planner`, claude-opus-5-5, against `b49c0716`): KEEP, with two changes and one guard (below). File:line references are from that read; re-verify at build.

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

1. Wording for "no session left" and for "last session".
2. Does Monday pre-market count as a chance to trim? (#25 said no.)
3. With unknown timing, does the weekend keep the conditional trim? Planner recommends yes.

## Tests (planner list)

Friday 15:59:59 vs 16:00:00 for a Monday before-open reporter; 2026-11-27 12:59 vs 13:00 (early close) for a Monday 11-30 report; Thursday 2027-03-25 after the close (Good Friday); the MLK Friday-before-Tuesday case; a Saturday report date; Sunday 2027-03-14 (DST change); after-close timing the day before, after the close (unchanged); the weekend Watch line on the Brief, the Playbook and the alerts; the buy gates still see days <= 7.

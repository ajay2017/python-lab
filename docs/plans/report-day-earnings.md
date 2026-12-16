# Report-day earnings wording and action (#25)

**Status:** Designed 2026-12-15 (Opus `planner`, claude-opus-5-5: PROCEED WITH CHANGES). Moved out of batch M1 the same evening because it is a cross-surface decision, not a wording edit. **Owner answered 2026-12-16 ~02:10 ET: Q1–Q4 as recommended** (Q1 conditional trim when timing is unknown; Q2 before-open reporter before 09:30 → "may already be out", no trim; Q3 day-ahead / weekend extension as a follow-up batch right after this ships; Q4 actual-EPS "out" signal not now, logged as a follow-up). **Built 2026-12-16** (C1+C2 implementer, C3+C4 implementer; new gate files `report_window.py`, `report_day.py`; Opus reviewer claude-opus-5-5 FIX-FIRST r1 (a MAYBE trim still counted as a definite sale in the cover / merge / fold readers; the MAYBE EXIT card lacked the Sell-signal pointer) → SHIP r2, 0 blocking; shipped in the commit `fix(earnings): follow report timing on a held name's report day`, see docs/shipped-log.md). Q3 (day-ahead) and Q4 (actual-EPS) are logged as register rows ReportDayAhead and ReportActualEpsOut; review follow-ups as EarningsZeroDayStrings, RecEventsDay0Clock, SignalsTrimCardConditionLast, TuneupBesideConditionalNote. Owner also accepted the named residual (off-Home memoized Brief keeps "before today's close" after 16:00; log as a register row).

Register row: `#25` in `docs/bug-register.md` (Sev M · money). Owner decision 2026-12-09 (wording): before open → "reported this morning" once past the open; after close → "reports after today's close"; unknown timing → "reports today; the time isn't known, so it may already be out". Never assume a timing.

## Why it is bigger than wording

"Before the report" is one decision issued by six surfaces. On day 0 the held-name 🔔 Pre-Earnings Playbook says "**Sell all N shares before the report.**" / "Trim to ≈X% weight … before earnings" without knowing whether the company reports before the open or after the close. A before-open reporter seen after 09:30 has already reported, so the instruction can't be carried out. One pure state function has to gate every surface, or day 0 disagrees across pages (`docs/plans/earnings-week-trim-consistency.md` §Day 0).

## Day-0 sites (planner, code-read 2026-12-15; re-verify line numbers at build)

- `earnings_advisor.py`: EXIT ~312, REDUCE ~349 / ~374 / ~398, `_trim_sentence` ~203, stop-unavailable MONITOR ~449, at-risk MONITOR ~472, HOLD ~567; nav badge `util.earnings_posture_alert_count` (util.py ~1005) counts EXIT / REDUCE.
- `daily_briefing.py` ~4436–4566: the Brief earnings card ("earnings TODAY", TRIM_TO_TARGET, the "before the report" reason); feeds the morning email.
- `earnings_stop_cover.py` `brief_earnings_trigger` ~83–145.
- `act_trim_fold.py` ~241 (follows when the Brief withdraws the trim).
- `portfolio.py` ~924 (danger alert) and ~1024–1062 (`rebalance_actions` "Oversized Going Into Earnings": `_actions_cache`, Signals, Tune-up).
- `held_trim_owner.py` ~127–133, ~315.
- 📡 Signals in `app.py`: checklist "Earnings in 0d" (~19822) and Option B "reduce before the report" (~20145–20151).
- Unchanged on purpose: `entry_eligibility.py` ~344 (day-0 buy block), `revision_flag.py` ~181 and `cron_runner.py` ~2212 (shadow / history inputs, DoD #8), `daily_briefing.py` ~3405 (not day 0).

## Timing source

Not the 🔔 Catalyst Watch calendar rows (only that page sees them). `earnings_xcheck._build` already fetches FMP rows that carry `when` (`providers/fmp_provider.py` ~420); the index drops it. Add `by_ticker[SYM]["when"] = {iso: "bmo" | "amc"}` (only those two values); `earnings_date.resolve` stamps `when` on a `date` result only when the chosen date is the FMP date carrying it (Yahoo-only or Yahoo-earlier → `""`); new `earnings_date.timing_for(bundle, iso)`. Failed index, missing name or legacy stamp → `""` (unknown). Works in cron (`bundle_loader` builds the stamp there too). No new session_state key. FMP's free plan covers about 70 large names, so unknown will be the common case.

## State function

New pure `stock_analyzer/report_window.py`: `state(earn_date, when, now_et)` on `session_phase` (09:30 open, 16:00 or half-day close, holidays); no new threshold.

| Timing | Clock on day 0 | State | Wording | Trim |
|---|---|---|---|---|
| before open | before 09:30 | CLOSED | "reports before today's open; it may already be out" (Q2) | none |
| before open | 09:30 or later | OUT | "reported this morning" | none |
| after close | before the close | OPEN | "reports after today's close" | stays, "before today's close" |
| after close | at or after the close | CLOSED | "reports after today's close; the session has ended" | none |
| unknown | before the close | MAYBE | "reports today; the time isn't known, so it may already be out" | conditional (Q1) |
| unknown | at or after the close | CLOSED | none | none |
| any | holiday / weekend | CLOSED | none | none |
| any | broken clock | MAYBE | none | fails toward the sell |

CLOSED / OUT: the name leaves the earnings-week rule for the rest of the day (as it reads tomorrow), so standing rules apply (Tune-up ceiling trim, stops). Playbook card → MONITOR, `watch_reason="reported"`, the owner's wording + "the pre-report call no longer applies"; EXIT keeps "your Sell signal still stands; see 🏠 Act Today / 📡 Signals for today's call" with no share count. The nav badge, Act Today and `_reduce_calls` counts drop on purpose.

## Chunks (one Opus review for the batch)

1. Timing on the stamp: `earnings_xcheck.py`, `earnings_date.py` (gate files) + tests.
2. `report_window.py` + tests; add to `_GATE_FILES` with its `docs/review-policy.md` line.
3. Playbook wiring: `earnings_advisor.py` (pass `now`), `util.py` badge, `app.py` Catalyst render (header uses the Playbook's own timing).
4. Other surfaces: `daily_briefing.py`, `earnings_stop_cover.py`, `portfolio.py`, `held_trim_owner.py`, Signals in `app.py` (after chunk 3). Residual to name: off-Home pages show the memoized Brief, so an after-close card built before 16:00 keeps "before today's close" (fixable like `breach_retime`).
5. Docs (lead): requirements F-ID, User Guide, close #25, `earnings-week-trim-consistency.md` Status, shipped-log, live-checks legs (next held before-open, after-close and unknown-timing report days).

Tests: 09:29:59 / 09:30:00 (before open); 15:59:59 / 16:00:00 (after close); half day 2026-12-24 12:59:59 / 13:00; unknown at 09:00 / 15:59 / 16:00; day 0 on 2026-12-25 and a Saturday; UTC clocks 13:29 / 13:30 UTC on 2027-03-15 (EDT) and on an EST date; broken clock → MAYBE; days 1–7 and −1 byte-identical; a cross-surface matrix (Playbook action, Brief action type, `rebalance_actions` basis, alert text, `held_trim_owner` state, Signals line agree; a sized trim only in OPEN / MAYBE); badge excludes OUT / CLOSED; stamp cases; an AST wiring test pinning producer and every consumer; grep tests for old strings; `revision_flag` shadow rows unchanged.

## Owner questions (recommended answer first)

- **Q1.** Unknown timing, day 0, before the close: does the trim stay? Recommended: yes, worded as a condition ("If it hasn't reported yet, sell N before the report; if it already has, this trim no longer applies"). Most held names will be unknown; withholding drops the day-0 trim for most holdings, including real after-close reporters. Precedent: B1 / F-337 conditional exit.
- **Q2.** Before-open reporter seen before 09:30: "reports before today's open; it may already be out", no trim? Recommended: yes. No regular session remains before the report; the last chance was yesterday's close.
- **Q3.** Extend the same rule to one day / a weekend ahead (a Monday before-open reporter seen Saturday or after Friday 16:00)? Recommended: yes, as a follow-up after this ships (changes day 1–3 texts the 12-09 decision didn't cover).
- **Q4.** Treat an FMP actual EPS on today's row as "out" whatever the timing? Recommended: not in this row; log a follow-up (the cached index can only confirm "out", never "not out").

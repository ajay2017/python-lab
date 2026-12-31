# Does DRISHTA help build the portfolio? Pre-registered app-value test

**Status (2026-12-31): APPROVED by the owner as written (v2), budget set; FROZEN.** Committed before Mon 2027-01-04 and before any T1 figure exists. Nothing here may change after data is seen. **Script BUILT 2026-12-31** (lane C): `scripts/app_value_readout.py` over the pure `stock_analyzer/app_value_readout.py`, fed by the owner's read-only export `docs/sql/readonly-app-value-export.sql` (six CSVs, `--expect` counts, `--margin-call yes|no` for P). Before 2027-02-15 it prints data coverage only, never a T1 figure. Owner answers 2026-12-31, pinned in the module docstring with P1–P16: "the lower of the two" = the lower verdict; a session is measured only with cash read after that day's close (otherwise bridged); no deposits or withdrawals since 2026-09-10 (a flow in the export stops the run). Owner check before the read: 📄 Reports → Since tracking shows no "Margin interest not recorded" month. First read on or after 2027-02-15 (a holiday: run on or after it); second read 2027-06-30 if the first is CAN'T TELL.

v1 → v2: an Opus adversarial pass (claude-opus-5-5) rated v1 UNSOUND as written (a coin-flip pass line, two tests already decided by data seen, two tests measuring something other than they claimed); the lead verified its code facts (to-today windows and 5-day maturity in `recommendations_history.compute_outcomes`; `protective_track_record` grades every EXIT/TRIM per ticker to today; `account_daily_snapshots` cash fields NULL when cash is stale). All its changes are folded in.

Committed as `docs/plans/app-value-test.md` before Mon 2027-01-04 and before anyone computed T1; its values never move after that. It is separate from the strategic review §7 item 7 posture read and from signal-calibration §7 (neither consumes the other's verdicts), and it pauses no data capture.

## 0. The question and the honest expectation

"Does the app help build the portfolio, enough to justify the building effort and cost?"

Five months of one market can rarely prove skill. The likely answer at 02-15 is **"can't tell"**; the test is built so that answer leads somewhere definite (maintenance under a budget), not to "keep building and hope".

## 1. The one deciding number: T1, the account against SPY at the same leverage

- Window: 2026-09-10 (first `account_daily_snapshots` row) to the last session before the read.
- Each session: active return = the account's return that day (net equity change, minus deposits / plus withdrawals that day, plus the margin interest posted that day) minus (the previous day's leverage × the benchmark's return that day). Interest is added back because a levered benchmark pays the same interest; leverage alone then can't pass or fail the app.
- Done twice, benchmark = SPY and = QQQ (QQQ because the book leans tech / semis, so a rally can't pass it on that tilt alone); **the vote uses the lower of the two.**
- Days with no net equity (stale cash) are bridged with the multi-day return at the last known leverage. **NOT COMPUTABLE** if more than 10% of sessions are bridged or any month's interest is missing (📄 Reports' interest coverage).
- Uncertainty from the data itself: SE = stdev(daily active) × √(sessions).
  - **PASS:** cumulative active ≥ +2 × SE ("clearly helped").
  - **FAIL:** cumulative active ≤ −1 × SE ("hurt"). The asymmetry is deliberate: more spending carries the burden of proof.
  - **Otherwise: CAN'T TELL.**
- Needs one small read-only script before 02-15 (lane C), committed with this plan's values fixed.

## 2. The protection check: P

- **P FAIL** if any margin call or forced liquidation happened in the window (a yes / no fact from Robinhood and the account history).
- Context only (no vote): the sales made from 🔴 Act Today (F-256-matched), each graded at a fixed 30 sessions against SPY × leverage × the name's beta, N ≥ 10. Needs the same small script.

## 3. Context only, no vote (their cut-offs would be set after seeing the data)

- The app's buy calls vs SPY (`anchor="close"`, `enter_now_readout.group_episodes`, 30 sessions). Already known: 84 episodes, 44% beat SPY, median −1.36 pp (2026-12 read).
- 🧭 Self vs Engine, labelled "measured to today, 5-day maturity". Already known: app-aligned +4.5 vs own picks −0.3 points.
- The account vs Benchmark Mirror (report only, both legs started at the 09-10 net equity).
- **Cost line:** agent / plan usage and owner hours per week since 09-10, and margin interest, recorded at the read.

## 4. The decision (first row that matches wins)

| # | Result | Decision |
|---|---|---|
| 1 | P FAIL | Protection fixes only (Act Today, stops, leverage limits), nothing else. |
| 2 | T1 FAIL | **Stop building buys.** Close the buy-side queue; keep the protection layer, crons and pages as they are. |
| 3 | T1 PASS | **Resume building**, within the owner's monthly budget (§5). |
| 4 | CAN'T TELL or NOT COMPUTABLE | **Maintenance continues**: only C / H defects on 🏠 Grow Today and 🔴 Act Today, within the budget; the next read is **2027-06-30** with the same values. |

## 5. Set by the owner (2026-12-31, before 01-04 and before the data)

- **Budget: 4 hours a week of app work** (owner 2026-12-31), during maintenance and after a PASS. Lane C's reading, for the owner to correct: all lanes' working sessions combined, counted per ET calendar week; the owner's own review and screenshot time is recorded on the cost line, not charged to the budget.
- **This plan approved as written** (v2), 2026-12-31.

## 6. Known limits (stated now so they can't explain a result away later)

- ~108 sessions of one market; overlapping windows share the market move, so the effective sample is small. "Can't tell" is the expected result.
- Beta is handled only through the lower-of-SPY/QQQ rule, not a full factor model.
- Interest coverage: months with unrecorded interest make T1 NOT COMPUTABLE rather than guessed.
- The owner's own picks are inside T1; a FAIL can come from them, not the app (🧭 Self vs Engine is shown beside it as context).
- Benchmark Mirror's page figure starts 06-25; this test starts 09-10 (the first day leverage was recorded). Both are shown, labelled.

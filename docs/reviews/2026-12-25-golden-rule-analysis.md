# Golden rule analysis: "the app decides, it does not inform" (2026-12-25)

**Status:** read-only analysis, done 2026-12-25. Lead: Claude Opus 5.5 (`claude-opus-5-5`). The analysis was made at HEAD `c66ba1e6`; the follow-up edits shipped as `2b877943`, pushed 15:03 ET. The owner asked for honest, unbiased observations on the golden rule, keeping every rule and consideration the app is built on. A separate adversarial Opus pass (`claude-opus-5-5`) checked the follow-up proposals before the owner saw them. The owner approved three doc edits (§4). No code, constant or gate changed. Corrections found along the way are listed in §5.

---

## 1. Verdict

The rule points the right way, and the app's own evidence backs it. The risk is in applying it absolutely ("no deviation", "strongly oppose"). Taken that far, it can make the app sound surer than its record, and it can push real decisions off the app when holds pile up. A third risk, that the rule deletes the app's evidence about itself, turned out smaller than first stated (§3.2).

## 2. What the rule gets right

- **The money was lost where the app only informed.** Both the 2026-11-15 strategic review (§1) and the 2026-11-29 posture review (§1–§2) found the losses came from leverage, one high-beta theme and short holds. Those were the places where screens said "Awareness only; this never changes a recommendation". The rule came from losses, not taste.
- **A call with a hedge beside it hands the hardest part back to the owner at the worst moment.** Three examples have been removed:
  - "trim, or tighten the stop" (RiskOffEitherOr, batch 1d, F-355)
  - "consider reducing" (held Sell relay, Option B C2, F-354)
  - "worth confirming before you act" (SummaryTrackRecordHedge, `ea7f3f5b`)
- **Two honesty valves keep it safe:**
  - "No decision" when a check can't run (OP-03, fail closed).
  - No confidence or odds figure on any surface unless a new measurement overturns A2 (`docs/queue.md`, the Watchlist email base-rate entry).

  So "decide" means a clear call, not a claimed probability.
- **The app's entry calls measurably beat the owner's own** (2026-11-15 strategic review §1).

## 3. Risks, most serious first

### 3.1 The voice runs ahead of the measured edge

- **Score:** A2 (N = 239) found the composite does not rank forward alpha within 65–79 (`docs/queue.md`, Watchlist email base-rate entry).
- **R:R:** the G-32 dry run found no 5- or 10-day alpha separation at R:R 2.0 across 96 picks (`docs/queue.md`, G-32 entry).
- **Enter Now base rate, 2026-12-15 read:** the rule A pass cell was 84 episodes, 44.0% beat SPY at 30 sessions, median −1.36 pp (`docs/plans/entry-regime-check.md` Status). It covers one period with a drawdown in it, so it is not proof the calls fail. It is the most direct evidence so far.
- **Sells:** the protective record reads "ran early":
  - +13.8 pp over 22 engine-called sells on 10-19 (2026-11-29 posture review §4)
  - +7.4 pp over 31 EXIT/TRIM calls on 12-24 (`docs/queue.md`, SummaryTrackRecordHedge OQ1 entry)

  Both are raw name return minus SPY, measured over a rally in mostly high-beta names, so trims read early by construction. A beta-adjusted re-read is queued for 2027-02-15. Treat this as unproven either way.
- **Why it matters:** a firm voice earns trust whether or not the call has an edge (automation bias). The rule governs how the app speaks, not whether it is right. The 2026-11-29 posture review already named this asymmetry (§3, "asymmetric evidence bars").

### 3.2 Deleting the app's own evidence (smaller than first stated)

- **First stated:** SummaryTrackRecordHedge (2026-12-24, `ea7f3f5b`) deleted the 🧾 Summary "ran early … worth confirming" captions, reversing F-277.
- **On checking:** the owner's 2026-12-20 Q13 blanket rule (`docs/reviews/2026-12-20-awareness-only-sweep.md`) keeps each retrospective page's record as a fact and deletes only the disclaimers. The protective record stays on the Engine Track Record card's 🛡️ Defense facet. The record is not erased.
- **What remains:** when a record shows a weakness, the rule itself has to change. For sells, that is the 2027-02-15 beta-adjusted re-read.
- **A sibling to watch:** the sweep's Q6 deleted the soft size hints on buy cards ("consider a half-size entry") and put no size multiplier in their place. The size the app gives is unchanged, but the hint to size down for an elevated sector, high beta or above-consensus price is gone, and no rule replaced it. It is dated for 2027-02-15 (sweep, owner answers 2026-12-21).

### 3.3 Holds pile up and the owner acts off the app

- **Each tightening gate is defensible alone:** the trend hold (G-37), entry stretch (G-40), the group cap, the sector cap, the 2.25× / 1.75× leverage limits, earnings. Together, "when in doubt, recommend nothing" yields many "no"s.
- **The owner bought trend-held names anyway:** META 12-16, CPA 12-17, SNDK 12-18 (OverrideStarterSize row, `docs/bug-register.md`).
  - 🏠 Home read 2.02× leverage on 12-18 after three override buys (CLAUDE.md tripwire (ii)).
  - By 12-17 the "Bought while held" metric was still building: 5 matured buys of the 8 needed for a read (`self_track_record.gate_held_building_line`, floor `BEHAVIORAL_MIN_SAMPLE_N` 8).
- **The gap:** when the owner buys against a hold, no app size, stop or leverage check applies to that trade. The app is silent exactly where the risk is.
- **Already decided:** OverrideStarterSize stays gated on the first "Bought while held" result. Owner Q5 on 2026-12-19 kept the gate: "a starter size on a greyed card would turn a hold into a buy call". It is not re-proposed here; it is an input to the posture read.

### 3.4 Every screen becomes a decision surface

- **Scale:** the 2026-12-20 sweep widened ~44 strings to ~110 sites in 66 rows. `_GATE_FILES` held 209 files on 12-20, and 427 commits landed from 12-01 to 12-25.
- **Contradiction risk:** a screen that informs can't contradict Act Today; a screen that decides can. The mitigation already in use is right: one engine, many relays. A screen that recomputes a decision is where contradictions come from.
- **Cost:** effort spent on wording parity while the reads that say whether the calls make money wait for their dates.

### 3.5 The rule had no review date

Every gate has a pre-registered read and a sunset; the rule that shapes all of them had neither. The "strongly oppose" wording also discourages exactly this kind of question. CLAUDE.md's milder wording ("name the violation and offer the deciding alternative first") is enough. Fixed by `2b877943` (§4).

## 4. What was logged (`2b877943`, owner-approved 2026-12-25)

| Proposal | Adversarial check | Outcome |
|---|---|---|
| A review date for the rule | Changed: four of five inputs were already on the 2027-02-15 agenda, and a new pre-registration date would come after some cells were already seen | §7 item 7 "Posture read" in `docs/reviews/2026-11-15-strategic-review.md`, and CLAUDE.md's 02-15 dated-gates entry names it. It reads only verdicts fixed in advance and sets no new cut-offs. Overrides are compared with the trend hold's held calls. A "narrow" outcome is a ruling per screen, never a phrase exemption |
| "Own record is not a second voice" clause | Dropped: the owner's Q13 rule and ObservedCorrelationDisclaimer are stricter | Nothing |
| Stale Enter Now base-rate line | Changed: built 11-22, read 12-15 (cells only) | `docs/queue.md` line rewritten; the headline gets recorded at the ~2027-01-07 read |
| ObservedCorrelationDisclaimer drift (found by the adversary) | The lead confirmed it at HEAD and added two sites it missed | Row re-pinned: 11 sites plus 6 siblings; the fix ends by adding "not a verdict" to `_DISCLAIMER_PHRASES` |
| Override sizing row | Drop confirmed | OverrideStarterSize exists; owner ruled 12-19 |
| Log "No decision" states | Drop confirmed | Left to the 02-15 planner |

## 5. Corrections made along the way

- **Risk 3.2 narrowed** after the adversarial pass: the Q13 rule keeps records as facts.
- **The base rate:** the analysis described it as unmeasured. It was built 11-22 and read 12-15.
- **The override count:** the analysis as first given to the owner said "5 of your 8 trades on 12-17 were bought while held". That is wrong. "5 of 8" is the metric's building count (5 matured override buys against a floor of 8); this was found while writing this note. Risk 3.3 still stands on the named override buys and the 2.02× read.
- **The sell figure:** "ran early" was first given without its caveat (raw, a rally, high-beta names). It is added in §3.1.
- **The adversary's split-string claim:** it said a disclaimer split across string pieces escapes the phrase guard. That is wrong: the guard joins implicitly concatenated and f-string literals before matching (`scripts/check_antipatterns.py`, `visit_JoinedStr`). It was not recorded.

## 6. What would change this view

This section gives direction only. The read's verdicts are the pre-registered ones named in §7 item 7 of the strategic review.

- **Buy calls:** if the base-rate headline and the trend hold's go-live check show the app's buy calls beating SPY at their floors, risk 3.1 shrinks. If not, the decisive buy voice runs on an unproven edge, and the owner weighs what that means for buy-side calls.
- **Gate costs:** if a gate's held calls beat SPY more often than its passed calls at the ledger floors, that gate is costing buys. That gate goes to a planner, not the rule.
- **Overrides:** if "Bought while held" lags, OverrideStarterSize closes as the wrong direction, as its own gate says. If it leads, the override path needs a decision of its own.

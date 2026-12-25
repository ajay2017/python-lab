# RiskAdvisorElevatedVsRoom (C5d OQ-B): the 25–35% sector band stops advising a trim

**Status:** 2026-12-25: **OWNER DECIDED** (all as recommended, after the planner design, two adversarial Opus passes and lead code-fact checks): the sector trim fires at a new `SECTOR_TRIM_TRIGGER` 38% (buys fill to 35% and are held there; tripwire (iii) re-anchors to 38%); the target stays `SECTOR_ELEVATED` 25%; no same-day hold (group cap Q10 stands); 🏆 Health keeps its curve, wording follows the binding decision. Next: build C1 (engine + capture + readout regime table + the shared raw-basis helper) and C2 (Signals + `sector_no_trim` + Health copy) on lane B, and C3 on lane A, as one push before tripwire (i). The spec is this file with pass 1's B1–B4 and pass 2's R1–R6 applied over the planner design. Must ship before the S&P 500 trend hold lifts (tripwire (i)), next to ClusterWeightUncapped C5c (owner 2026-12-25, C5d OQ-B "Gate before the lift").

Line numbers are HEAD 85465020.

## Problem

Since C5b (F-381), Grow Today and the buy emails size a buy into the post-trade sector room up to `SECTOR_CEILING` (35%). The Risk Advisor still emits a MEDIUM `sector_concentration` card from `SECTOR_ELEVATED` (25%) with a full cash-basis trim to 25% (`concentration_recs.py:227-236, 264-296, 452-457`). Other surfaces in the same band give trim advice too:
- 📡 Signals elevated / elevated_unplanned / early bands (`sector_trigger_text.py:93-156`; the early and unplanned bands show a trim size).
- The REDUCE leg at > 20% (`portfolio.py:2413-2476`, app.py :21859-21910 "Weakest names").
- The Trade Journal post-log "approaching the 35% cap (warn 25%) … Consider trimming" (app.py :36931-36943).
- The 🏆 Health improvement copy "trim before adding" (`portfolio_health.py:308-315`).

Each is a second voice against the buy the app just sized. No Act Today trim comes from MEDIUM (`daily_briefing.py:4011-4012` takes HIGH only; `_TUNEUP_RISK_TYPES` :458 excludes it).

## New finding: the rounding mismatch

`Weight (%)` is rounded to 1 dp per name (`portfolio.py:799`). The HIGH tier sums those rounded weights (`concentration_recs.py:164, 184, 228-231`), and so does capture (`rec_events_capture.py:579-592`). `cap_room` sizes from raw market value (`cap_room.py:24-26, 582-595`). A room-filled buy lands at raw 0.35·G/(G+x), just under 35%. Its rounded sum can read 35.0 and fire a ~13%-of-book HIGH trim with no price move. Fix: compute the tier from the raw `sector_value / _gd * 100 * _acct_f`, with the same raw basis in capture. G-16 keeps its rounded sum: it only fails closed.

## Design (planner verdict PROCEED)

1. Below 35%, the advisor emits an always-on `priority "OK"` `sector_concentration` card for the top real sector.
   - It has no trim fields. It renders through the existing Steady path (`watchlist_offline.steady_card_caption`).
   - Title: `"{sector} {w:.1f}% — No Sector Trim"`.
   - Text: "No trim: {sector} is {w}% of your holdings, under your 35% sector cap. Any size Grow Today or a buy email gives keeps a sector at or under 35% after the trade; at 35% Today's Brief trims your largest sector back to 25% of what stays invested, and new buys in a sector that size are held."
2. The HIGH tier is computed from raw market values, in the advisor and in capture alike.
3. Fold in the Signals legs the owner already decided (Q5, sweep rows #11/#12):
   - Every band below 35% gets one "No trim" body with no size, no pointer, and no "If you trim…" or "Awareness only" line.
   - "Other" (unclassified) gets an outside-the-cap body.
   - A missing sector rec reads unchecked.
4. Health and Trade Journal copy in the band:
   - Health copy follows the binding leg: no trim below 35% (sector) or below 18% (name); "Today's Brief trims … back to 25%" at or above 35%.
   - Delete the Trade Journal `sector_elevated` message.
   - Delete the Signals "Weakest names" block.
5. History rows:
   - Capture fires only at ≥ 35% from the cutover.
   - `rec_events_readout` gets `NARROWED_REC_TYPES = {"sector_concentration": "<ship date>"}`. Before that date it leaves out rows with `metric_before < SECTOR_CEILING` or no `metric_before`, and a caption states how many were left out.
   - `debrief_unprompted` still counts old rows as prompted.
6. New pure module `stock_analyzer/sector_no_trim.py` (a `_GATE_FILES` member): `card_line(rec, read, unpriced)`.
   - A changed or unread book: "No {sector} trim decision: …".
   - A same-sector or unknown-sector unpriced holding fails closed.
   - Otherwise the rec's line.
7. `watchlist_offline.has_breach` excludes `priority == "OK"`. `PLAN_NO_CARD_SENTENCE` becomes "no sector trim or single-name card".
8. HIGH wording drops "(elevated warn level 25%)" and gives no reason for the 25% target.

## Owner questions (planner leans; adversarial pass pending)

- **OQ1 (Q7) HIGH trim target.** Lean A: keep `SECTOR_ELEVATED` 25.0, no refill hold, and pre-register a re-check at ~02-15.
  - Caveat the planner raised itself: after a refill to just under 35%, the 10-point gap gives no hysteresis. About 0.3–1.7 points of drift then sells ~13% of the book.
  - Alternatives:
    - B: trim only the excess (rejected, churn).
    - C: a new `SECTOR_TRIM_TARGET` 30.0.
    - D: a multi-session refill hold (rejected).
- **OQ2 (new) same-session sector trim then refill.** Lean: log `SectorTrimSameSessionRefill` (M · buy, H at tripwire (i)) and design it before the lift.
  - Rule: a sector at or above 35% at any point in the ET session takes no new buy for the rest of that session. No new constant. Fails closed.
- **OQ3 Health sector sub-score curve (a scoring formula).** Lean: keep the 25→35 curve as a measurement and fix only the copy.

## Adversarial pass 1 (Opus `claude-opus-5-5`, 2026-12-25): HOLDS WITH CHANGES

Lead code-fact check of its two load-bearing claims: both hold. `_gd = gate_denom` on the account basis (`concentration_recs.py:156`), so `sector_value/_gd*100*_acct_f` double-scales. Room refills from 25% converge 31.8 → 33.9 → 34.6 → 34.87 → 34.95 → 34.98%.

**Spec changes (blocking):**
- B1. C1, C2 and C3 go in ONE push, coordinated across lanes. The Steady branch hits `continue` before the A6 C8b withhold (app.py:23293-23305 vs :23326-23331), and the Signals "Weakest names" block and the Trade Journal message would otherwise sit beside the new "No trim". `card_line` must also withhold on OFFLINE (no Act Today read), as `stale_withhold.risk_sector_card` does (:1852).
- B2. One shared raw helper is read by the advisor, capture, G-16 (`daily_briefing.py:1205-1207`) and `sector_fit.py:107` (Watchlist G-05, cron, Analysis, Compare). Otherwise, at raw 34.96% with a rounded sum of 35.0%, Grow Today says "Suppressed — Sector Hard Cap" while the OK card prints "35.0% — No Sector Trim … under your 35% cap". Below the cap the percent is floored (34.96 → "34.9%"). The other rounded-basis readers (portfolio_health, portfolio_thesis, risk_metric_history, app.py :8979 / :32415, the Signals `current_pct`, `portfolio.alerts`, the Risk chart) become L rows.
- B3. The raw tier formula is `sector_value / pv * 100 * _acct_f` (= `sector_value/_gd*100`), not `/_gd*_acct_f`.
- B4. The hysteresis decision (OQ1) joins tripwire (i)'s list next to C5c. Re-checking it at ~02-15 is too late, because refills settle right at the trigger.

**Non-blocking:**
- C1 lands after C5d, and C2 replaces C5d's "From 25% … elevated" clause.
- The OK rec reaches `sector_trigger_text.card_state` (:83-99): the top sector would read "elevated", and `other_sector_seen` turns a second sector at 25–35% into "elevated_unplanned", which shows a size. C2 handles both. Size-only mode now renders the Risk Action Plan (test it). The text goes in `recommendation`.
- OK-card wording: "sizes each stock buy to keep its sector at or under 35% at the price it was sized at" (ETFs are exempt, `cap_room.py:158`).
- Readout:
  - filter BEFORE `collapse_by_rec_ticker` (:148-170) and inside rec_events_readout;
  - use a date-independent `metric_before < SECTOR_CEILING` exclusion, or the first EOD run on the new code (capture runs in the EOD cron, cron_runner.py:2232);
  - record the cutover in architecture.md.
- Missed sites:
  - User Guide app.py:51513 ("approaches the 25% warn line … Hard Cap Breach card");
  - the Trade Journal "Consider trimming, or knowingly accept" either/or footer (:36940-36943);
  - the REDUCE `reason` "Awareness only" (portfolio.py:2472);
  - the portfolio_health `_GRADE_BANDS` labels.
- No cron or email path builds risk-advisor recs.
- The OQ2 path is real: `_synth_sig` holdings_signature rebuild, G-16 re-read, `add_blocking_cards` blocks only the sold ticker, the Ledger charges only buys, and netting is trim-side only. "At or above 35% at any point in the session" can't be observed.

**Owner-question leans after pass 1:**
- OQ1, CHANGE: a separate trim trigger above the room ceiling, a new constant (`SECTOR_TRIM_TRIGGER`, ~38%, the owner sets it), with the target kept at 25%. Buys still fill to 35%. Counter-case: the hard cap's sell leg goes soft between 35% and 38%. If A is kept, pre-register a tripwire: the first sector HIGH within 20 sessions of a room-sized buy brings back the planner.
- OQ2, CHANGE the rule: in `cap_room.Ledger`, a sale logged today frees no sector or group room until the next session (today's sold shares × current price are added back to the bucket and to the gross). No constant, no new state, app and cron. Fails closed only for a sector whose sale can't be read.
- OQ3, KEEP: plus the grade label and improvement card must not read as an action below 35%.

The two changed leans get their own adversarial pass (pass 2) before the owner sees them (memory `stress_test_recommendations`).

## Adversarial pass 2 (Opus `claude-opus-5-5`, 2026-12-25): the changed leans

Lead code-fact check:
- `SINGLE_NAME_CEILING` 15 holds adds and `SINGLE_NAME_TRIM_TRIGGER` 18 trims (constants.py:164, :212); the group cap is hold plus room, no trim (:165).
- Owner Q10 (2026-12-20, cluster-weight-b-c.md:113 and :237, c5 spec :224): "a logged sale of one member opens room for a buy of another member".
- `_PRIORITY_TIER` (app.py:23230) is keyed on HIGH / MEDIUM / OK / LOW only.

**X (`SECTOR_TRIM_TRIGGER`): KEEP the structure, CHANGE the spec.**
- It matches the 15 / 18 single-name pattern and the group cap, and costs no buys.
- Drift from 34.98% needs ~4.6% relative outperformance to reach 36%, ~13.9% to reach 38% and ~23.9% to reach 40%.
- Worst case: a sector at 37.9% that falls 30% loses +4.9% of gross versus today's rule (~+9.8% of net capital at 2.02×). Against the steady-state 34.98% refill the gap is +0.9% of gross.
- 36% is rejected (its hysteresis is erased by ~4.6% drift). The time hold and fill-below-cap options are rejected. A 30% target can be combined with X (owner call).
- Deferring X means rewriting ~10 strings twice, at the lift. The tripwire alternative fires only after one 13%-of-book cycle has already happened.
- Required if kept:
  - R1. An explicit 35–T band, with every MEDIUM / OK reader audited: card_state, has_breach / `_RA_CONC_TYPES`, risk_sector_card, size-only.
  - R2. Reword the strings that say "35% = trim":
    - the OK and Health copy;
    - sector_trigger_text :119-134 and over_cap_unplanned;
    - the HIGH title and problem line, and the unscored note (concentration_recs :390-427);
    - `portfolio.alerts` :934, portfolio_thesis :69 / :181, portfolio_health "low".
  - R3. Re-anchor tripwire (iii) to T (owner call).
  - R4. A rec_events fired-date → trigger regime table, with a test pinning its last entry to the constant (DoD #8). The constants row goes in architecture.md.
  - R5. Raw-basis boundary tests at T: T − 0.01 / T; raw 37.96% whose rounded sum reads 38.0; a room fill never reaches T; G-16 still holds at 35.0% rounded.
  - R6. The 35–T card: "No trim: {sector} is {w}%, at the 35% cap, so new buys in it are held; Today's Brief trims it back to 25% at {T}%."
- G-16, the rooms, sector_fit / G-05, comparison, analysis_fit_hold, sector_coverage, home_risk_synthesis and Act Today (HIGH only) are fine as they are.

**Y (a sale frees no room until the next session): DROP.**
- (1) It fails open. Adding the sale back to the gross raises every other bucket's room by 0.35 × sale: with $100k holdings after a $20k sale and Energy at $30k, Energy's room goes $5k → $12k and it lands at 37.5%.
- (2) It reverses owner Q10.
- Also: a full exit leaves no frame row and no group stamp; an unknown-sector sale freezes every sector; the cron's frame and sales are two reads at different times; it needs a sizing version bump.
- The smaller "hold the named sector" rule still reverses Q10, needs a DB record of the trim, and protects no money (a refill is bounded by the 35% room).
- Replacement: none. If X ships, the trim card relays "the trim takes {sector} to 25%; Grow Today's room for it reopens up to 35%".

**OQ3 addition: holds in part.**
- The sector sub-score hits 0 at 35% (portfolio_health.py:119-123). A room-filled 34.98% sector scores ~0.2/100, which drives the "trim before adding" copy and the D / F grade labels.
- Copy and labels must follow the binding decision leg, not the sub-score. Whether the zero point moves to T is an owner scoring-formula call.

## Plan

- C0: trim C5d's sector_trigger_text hunk to avoid a double rewrite (only if C5d hasn't built it yet).
- C1, engine (review):
  - concentration_recs, rec_events_capture, rec_events_readout, watchlist_offline;
  - the constants.py:163 comment (value 25.0 unchanged).
- C2 (review):
  - sector_trigger_text;
  - the new `sector_no_trim.py`;
  - portfolio_health copy.
- C1 and C2 go in one commit or one push.
- C3, lane A app.py (review, new decision surface):
  - Risk Analysis Steady branch wiring;
  - delete the Signals "Weakest names" block and the Trade Journal elevated message;
  - User Guide :51521 and the passages that describe these.
- C4, docs:
  - new F-ID;
  - F-169b / F-22c / F-273c / F-333 / F-182;
  - architecture :359;
  - register: close RiskAdvisorElevatedVsRoom, sweep #11/#12 and SectorAtWarnZeroTrim; log the OQ2 row and the comparison / trade_review / "Other" note wording L rows.

The tests the build must include are listed in the planner report: tier boundaries on the raw basis, the rounding adversarial case, the room-fill invariant, the account basis, the readout split, the Signals bands, `card_line` over the time-context matrix, the Health legs, source scans and a screenshot leg.

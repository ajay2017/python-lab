# RiskAdvisorElevatedVsRoom (C5d OQ-B): the 25–35% sector band stops advising a trim

**Status:** 2026-12-25: **C1 + C2 BUILT, Opus SHIP (claude-opus-5-5, plus a confirming round on the Health line reworded to "No sector or single-name trim or hold"); C3 (lane A, app.py) building; C1 → C2 → C3 ship in one push; cutover literal "2026-12-28" (bump if the push lands after that day's EOD lane). F-383.** Earlier, 2026-12-25: **OWNER DECIDED** (all as recommended, after the planner design, two adversarial Opus passes and lead code-fact checks): the sector trim fires at a new `SECTOR_TRIM_TRIGGER` 38% (buys fill to 35% and are held there; tripwire (iii) re-anchors to 38%); the target stays `SECTOR_ELEVATED` 25%; no same-day hold (group cap Q10 stands); 🏆 Health keeps its curve, wording follows the binding decision. Next: build C1 (engine + capture + readout regime table + the shared raw-basis helper) and C2 (Signals + `sector_no_trim` + Health copy) on lane B, and C3 on lane A, as one push before tripwire (i). The spec is this file with pass 1's B1–B4 and pass 2's R1–R6 applied over the planner design. Must ship before the S&P 500 trend hold lifts (tripwire (i)), next to ClusterWeightUncapped C5c (owner 2026-12-25, C5d OQ-B "Gate before the lift").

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

---

## BUILD SPEC (consolidated, Opus planner `claude-opus-5-5`, 2026-12-25, at HEAD 02ebd521). This section overrides everything above where they differ.

Verdict PROCEED. It applies the owner's 2026-12-25 answers, pass 1 B1–B4 and pass 2 R1–R6. Lead checks: the account-basis trim (S 22,800, D 60k → 7,800 / 13.0) and the equity trim (S 38,000, pv 100k → ceil 17,333.3 = 17,334 / 17.3) match `concentration_recs` ~264-273; the G-16 guard is at daily_briefing.py ~1186-1197. Lead calls L1–L6 are accepted. L1 (`<CUTOVER>`) is set at push time.

### 0. Superseded plan items
- Design §1's OK text ("at 35% … trims") → §3 below.
- "Renders through steady_card_caption" → `sector_no_trim.card_line` (B1).
- "G-16 keeps its rounded sum" and R5 "G-16 still holds at 35.0% rounded" → G-16 is raw (B2).
- Health trim legs → 38% sector, above 18% name.
- Capture and readout → a fire at `SECTOR_TRIM_TRIGGER` on raw, plus a regime table.
- OQ2 row → declined (owner Q3); record it in queue.md "Parked or declined".
- B4 → resolved by the 38% trigger.
- C0 → moot.
- Old line numbers → stale.

### 1. Commits, lanes, push order
- **C1 engine (lane B, Opus review).** Files:
  - constants.py
  - NEW `stock_analyzer/concentration_band.py` (`_GATE_FILES` + its review-policy line)
  - concentration_recs.py, rec_events_capture.py, rec_events_readout.py, performance_review.py, watchlist_offline.py
  - daily_briefing.py (G-16), sector_fit.py
  - tests and the fixture
  - the docs/architecture.md `SECTOR_TRIM_TRIGGER` constants row (the lead writes it; `check_constants_documented` runs in the suite)
- **C2 wording (lane B, Opus review).** Files:
  - sector_trigger_text.py
  - NEW `stock_analyzer/sector_no_trim.py` (`_GATE_FILES` + its review-policy line)
  - portfolio_health.py
  - portfolio.py (the `alerts` sector leg; `diversification_recommendations` adds `current_pct_raw`; the REDUCE `reason`)
  - portfolio_thesis.py:181, concentration.py (raw fields)
  - tests
- **C3 app.py (lane A, Opus review).**
- **Order:** C1 → C2 → C3 committed, then ONE push. Nothing is pushed between C1 and C3 (B1). C3 can't go first (it imports the new modules).

### 2. New modules and tiers
**`concentration_band.py`.** Imports only `constants` and `math`.
- `UNDER, AT_CAP, TRIM = "under_cap", "at_cap", "trim"`.
- `pct_of(value, denom)`: `round(value/denom*100, 6)` when value is finite and ≥ 0 and denom > 0, else None.
- `raw_sector_pcts(port_df, denom=None) -> dict|None`:
  - None when the frame is None or empty, lacks `Market Value` or `Sector`, or the total is not > 0.
  - A non-finite or negative market value counts as 0.0.
  - total = Σ `Market Value` over all rows ("Other" included) when denom is None, else denom.
  - Keys are `str(Sector).strip()`. Rows whose sector is None, NaN, blank or `UNCLASSIFIED_SECTOR` are excluded from the keys (but counted in the total).
- `sector_band(pct)`: v = round(float(pct), 6); None if not finite; TRIM if v ≥ `SECTOR_TRIM_TRIGGER`; AT_CAP if v ≥ `SECTOR_CEILING`; else UNDER.
- `name_band(w)`: input is the 1-dp `Weight (%)`. None if not finite; TRIM if w > `SINGLE_NAME_TRIM_TRIGGER` (strict); AT_CAP if w ≥ `SINGLE_NAME_CEILING`; else UNDER.
- `pct_text(pct)`: v = round(float(pct), 6); `f"{math.floor(v*10 + 1e-6)/10:.1f}"`. So 34.96 → "34.9", 37.96 → "37.9", 35.0 → "35.0".

**constants.py.** Add after `SECTOR_ELEVATED`:
`SECTOR_TRIM_TRIGGER = 38.0  # owner 2026-12-25 (RiskAdvisorElevatedVsRoom Q1): 🏠 Act Today trims the largest real sector only at or above this % (raw market value / gate denominator, concentration_band), back to SECTOR_ELEVATED of what stays invested, cash kept. From SECTOR_CEILING up to it, new buys are held and nothing is trimmed (the 15 / 18 single-name pattern). Must stay above SECTOR_CEILING. rec_events sector rows fire here; changing it appends a row to rec_events_readout.TRIGGER_REGIMES.`

Comment rewrites (values unchanged):
- `SECTOR_CEILING`: "hard sector cap: a real sector at or above it takes no new buy (G-16 / G-05) and buys are sized to stay at or under it (cap_room); not a trim trigger (SECTOR_TRIM_TRIGGER)".
- `SECTOR_ELEVATED`: "the sector trim TARGET (Act Today trims back to this % of what stays invested); also the unclassified-holdings note's level, Health's 100-point edge and Trade Review's sector-mix warn level; no sector card or warning fires at it (owner 2026-12-25)".
- `SECTOR_REDUCE_TRIGGER`: "the 📡 Signals sector card appears above it; it sizes no trim and states the sector cap's decision".

**Advisor (`concentration_recs.build`).**
- The per-row sector becomes `str(row.get("Sector","Other")).strip()`.
- Replace the tier block:
  - `_tier = concentration_band.raw_sector_pcts(port_df, denom=_gd)` (= `sector_value/pv*100*_acct_f`, B3).
  - If `_tier` is None, fall back to `{s: w*_acct_f for s, w in real_sector_weights.items()}`.
  - `top_sec, top_pct = max(...)`; `band = sector_band(top_pct)`; `txt = pct_text(top_pct)`.
- band → priority: TRIM → "HIGH" (the existing HIGH body); AT_CAP → "MEDIUM" (the band rec); UNDER → "OK" (the OK rec).
- Every sector rec carries `"sector_band"` and `"sector_pct": top_pct`.
- OK and band recs carry NO `trim_*`, `sector_members`, `sector_value`, `redeploy_sectors` or `trim_unscored*`. Both have `expected_outcome ""` and `institutional_lens ""`.
- The OK rec has `problem ""`, `root_cause ""`, `root_tickers []`. The band rec keeps `root_cause` and `root_tickers` (the top 3).
- `top_wt` → `top_pct` / `txt` in the strings.
- The unscored-note test `_after < SECTOR_CEILING` → `_after < SECTOR_TRIM_TRIGGER`.
- `real_sector_weights` stays for `under_sectors` and the unclassified LOW rec.

**Readers:**
- card_state: §3.
- `watchlist_offline.has_breach`: add `and r.get("priority") != "OK"`. `_RA_CONC_TYPES` is unchanged.
- `stale_withhold.risk_sector_card`: unchanged (card_line calls it).
- size-only `risk_action_plan_view`: code unchanged; test the OK-only list.
- `_PRIORITY_TIER`, home_risk_synthesis (HIGH only), daily_briefing Act (HIGH only) / Tune-up, sector_cap_cover: unchanged.
- **G-16** (daily_briefing ~1188-1197): inside the existing guard, `_raw = concentration_band.raw_sector_pcts(port_df)`; `_sector_wt_map = dict(_raw)` when not None, else today's rounded groupby. `_breached_sectors` keeps `>= SECTOR_CEILING`. `gate_value` (~1857, ~2892) becomes raw.
  - Add reason (~2886-2888): `f"{sector} sector ≥ {SECTOR_CEILING:.0f}% hard cap — no add while it is there. A Strong Buy here is a KEEP, not an add."`
  - Update the comments at ~1182-1186 / ~2875-2876 (the ESTC "Risk Advisor is telling the user to TRIM" premise is gone).
- **sector_fit** (~106-111): `_raw = raw_sector_pcts(port_df)`; `weight_pct = float(_raw.get(sector, 0.0))` when not None, else today's column sum.

### 3. Exact strings
C = `{SECTOR_CEILING:.0f}`, T = `{SECTOR_TRIM_TRIGGER:.0f}`, E = `{SECTOR_ELEVATED:.0f}`, N15 = `{SINGLE_NAME_CEILING:.0f}`, N18 = `{SINGLE_NAME_TRIM_TRIGGER:.0f}`, `{txt}` = `pct_text`. Never hardcode a number.

**Risk Analysis recs.**
- **OK**
  - title: `f"{S} {txt}% — No Sector Trim"`
  - recommendation: `f"No trim: {S} is {txt}% of your holdings, under your {C}% sector cap. Any size 🏠 Grow Today or a buy email gives a stock keeps its sector at or under {C}% at the price it was sized at. At {C}% new buys in a sector are held; at {T}% 🏠 Act Today trims your largest sector back to {E}% of what stays invested."`
- **Band**
  - title: `f"{S} {txt}% — Buys Held, No Trim"`
  - problem: `f"**{txt}% of your portfolio sits in {S}**, at or above your {C}% sector cap and under the {T}% sector trim trigger."`
  - recommendation: `f"No trim: {S} is {txt}% of your holdings, at or above your {C}% sector cap, so new buys in it are held. 🏠 Act Today trims {S} back to {E}% of what stays invested only if it reaches {T}%."`
- **HIGH**
  - title: `f"{S} {txt}% — Sector Trim Trigger Reached"`
  - problem: `f"**{txt}% of your portfolio sits in {S}**, at or above the {T}% sector trim trigger."` followed by the existing shock sentence with `top_pct`.
  - `_trim_phrase`, sized: `f"by approximately **${trim_dollar:,.0f} ({trim_pp:.1f}% of your invested holdings)** to bring it back to {E}% of what stays invested, even if you keep the cash."`
  - `_trim_phrase`, unsized: `f"to bring it back to {E}% of what stays invested (the dollar size couldn't be computed)."`
  - recommendation: `f"Trim {S} exposure {_trim_phrase} Grow Today's room for {S} then reopens up to {C}%. If you redeploy, under-represented sectors: {under_str}. Trim the lowest-conviction {S} names first — keep your best ideas, prune the marginal ones."`
  - outcome: the existing strings, `{top_wt:.1f}` → `{txt}`.
  - unscored tail: `f" If {names} were sold and the cash kept, the sector would be at {pct_text(_after)}% of what stays invested, under the {T}% sector trim trigger: {names} (score withheld) {is/are} what {puts/put} it over."`
- `PLAN_NO_CARD_SENTENCE`: `" The size-limit checks raised no sector trim or single-name card here. A large holding with a low score is flagged on 🏠 Home's Brief instead."`

**Signals (`sector_trigger_text`).**
- `title(rec)`: `f"{rec['sector']} {pct_text(rec['current_pct_raw'])}% of your holdings"`. Fall back to `f"{float(rec['current_pct']):.1f}"` when the raw value is not finite.
- Every band has `show_size` False. `pointer` is `"See 🏠 Today's Brief"` for `trim` only, else None.
- `card_state`, in order:
  1. sector == `UNCLASSIFIED_SECTOR` → `other`
  2. `risk_recs` None → `unchecked`
  3. a sector rec with no sector → `unchecked`
  4. matched rec: HIGH → `trim`; (OK, under_cap) → `under_cap`; (MEDIUM, at_cap) → `at_cap`; anything else → `unchecked`
  5. another sector seen: raw from `current_pct_raw`; not finite → `unchecked`; ≥ C → `second_at_cap`; else `under_cap`
  6. no sector rec at all → `unchecked`
- Bodies:
  - trim: "Today's Brief has an Act Today item for this sector, which takes precedence over this card." (unchanged)
  - at_cap: `f"No trim: this sector is at or above your {C}% sector cap, so new buys in it are held. 🏠 Act Today trims your largest sector back to {E}% of what stays invested only at {T}%."`
  - second_at_cap: `f"No trim: this sector is at or above your {C}% sector cap, so new buys in it are held. 🏠 Act Today sizes a sector trim only for your largest sector."`
  - under_cap: `f"No trim: this sector is under your {C}% sector cap. Any size 🏠 Grow Today or a buy email gives a stock keeps its sector at or under {C}% at the price it was sized at."`
  - other: `f"No trim: {UNCLASSIFIED_SECTOR} holds the names the app couldn't place in a sector, so it is outside the {C}% sector cap. Set their sectors in the app to bring them under it."`
  - unchecked: "No sector decision on this card: the app's sector check couldn't be read this session."
  - Delete the n≥2 line, "If you trim…" and "Awareness only". `size_label` / `size_value` stay with no caller (an L row).
- portfolio.py:
  - `diversification_recommendations` computes `_raw_div = raw_sector_pcts(port_df)` once and adds `"current_pct_raw": None if _raw_div is None else _raw_div.get(sector)`.
  - The REDUCE `reason` drops "Awareness only. ".

**`sector_no_trim.py`.** Imports stale_withhold, buy_check_state.UNPRICED_ALL and concentration_band. If there is an import cycle, import inside `card_line`.
- `is_no_trim(rec)`: a dict, type `sector_concentration`, and (priority, sector_band) ∈ {(OK, under_cap), (MEDIUM, at_cap)}.
- `card_line(rec, read, unpriced) -> {"withheld","cover":None,"text","refresh"}`:
  1. A rec that is not no-trim, or has no sector → withheld, `stale_withhold.text("offline", noun="sector trim")`.
  2. `rs = stale_withhold.risk_sector_card(read, S)`; if withheld, return its text and refresh (CHANGED / UNREAD / OFFLINE, B1).
  3. `unpriced` None → withheld: `f"No {S} trim decision: the app couldn't check whether every holding was priced."`
  4. Any unpriced holding in the same sector or under `UNPRICED_ALL` → withheld: `f"No {S} trim decision: {names} couldn't be priced, so {S}'s real weight may be higher than shown."` Names are the sorted union, joined "A, B and C". No refresh.
  5. Otherwise not withheld, text = `rec["recommendation"]`. If that is not a non-empty str, withhold with step 1's text.
- `journal_lines(cc, ticker, sector, port_df) -> {"name","sector"}`:
  - name (when `cc["name_breach"]`, by `name_band(cc["post_name_wt"])`):
    - TRIM: `f"**{T}** is now ~**{w:.1f}%** of your book, over the {N18}% single-name trim trigger: adds to it are held, and 🏠 Act Today states today's trim of it back to {N15}%."`
    - AT_CAP: `f"**{T}** is now ~**{w:.1f}%** of your book, at or above the {N15}% single-name cap: adds to it are held, and no trim is made at or below {N18}%."`
  - sector (when `cc["sector_hard"]`), with `p = pct_text(cc["post_sector_wt_raw"])`:
    - Unclassified or blank: `f"**{S}** (no sector yet) is now ~**{p}%**: it is outside the {C}% sector cap, so no sector trim is made for it."`
    - AT_CAP: `f"Sector **{S}** is now ~**{p}%**, at or above your {C}% sector cap: new buys in it are held. No trim below {T}%."`
    - TRIM, largest: `f"Sector **{S}** is now ~**{p}%**, at or above the {T}% sector trim trigger: new buys in it are held, and 🏠 Act Today states today's trim of it back to {E}% of what stays invested."`
    - TRIM, not largest: `f"Sector **{S}** is now ~**{p}%**, at or above your {C}% sector cap: new buys in it are held. No trim: 🏠 Act Today sizes a sector trim only for your largest sector."`
    - TRIM, largest unknown: `f"Sector **{S}** is now ~**{p}%**, at or above the {T}% sector trim trigger: new buys in it are held; 🏠 Act Today decides the trim on Home's next build."`
    - "Largest" means `post_sector_wt_raw >= max(raw_sector_pcts(port_df, denom=cc["post_total"]))` over the other real sectors (default 0). Unknown when the frame is unusable.
  - concentration.py adds `"post_sector_wt_raw"` (unrounded) and `"post_total"`.
- `health_line(detail) -> str` (plain; the app escapes it):
  - `sb = sector_band(detail["sector_raw_pct"])`, `nb = name_band(detail["max_name_wt"])`. Order: sector TRIM, name TRIM, sector AT_CAP, name AT_CAP.
  - sector TRIM: `f"{S} is {txt}% of your holdings, at or above the {T}% sector trim trigger: new buys in it are held, and 🏠 Act Today states today's trim of it back to {E}% of what stays invested."`
  - name TRIM: `f"{N} is {w:.1f}% of your book, over the {N18}% single-name trim trigger: adds to it are held, and 🏠 Act Today states today's trim of it back to {N15}%."`
  - sector AT_CAP: `f"{S} is {txt}% of your holdings, at or above your {C}% sector cap: new buys in it are held, and no trim is made below {T}%."`
  - name AT_CAP: `f"{N} is {w:.1f}% of your book, at or above the {N15}% single-name cap: adds to it are held, and no trim is made at or below {N18}%."`
  - both UNDER: `f"No trim and no hold: your largest sector ({S}, {txt}%) is under your {C}% sector cap and your largest name ({N}, {w:.1f}%) is under the {N15}% single-name cap. Any size 🏠 Grow Today or a buy email gives a stock keeps its sector at or under {C}% at the price it was sized at."`
  - either band None: `"No concentration decision here: the sector or single-name weight couldn't be read."`

**portfolio_health.**
- `_concentration_score` keeps its score logic and adds `detail["sector_raw_pct"]`, `["sector_raw_name"]` (the top real sector from `raw_sector_pcts(port_df)`) and `["sector_raw_text"]`.
- `_build_improvements`: for concentration, `action = sector_no_trim.health_line(detail)` in any bucket. Delete the "low" / "mid" concentration copy.
- `_build_specific`: prefer the raw name and `pct_text`; the cap defaults to `SECTOR_CEILING`.
- `_GRADE_BANDS` and the `_grade` fallback: C "Structural gaps", F "Weak construction".

**`portfolio.alerts` sector leg.** `_raw_al = raw_sector_pcts(portfolio_df)`; None → no line. For each real sector by band:
- largest & TRIM: `f"🏭 **{S}** is {txt}% of portfolio, at or above the {T}% sector trim trigger: new buys in it are held, and 🏠 Act Today states today's trim of it back to {E}% of what stays invested."`
- largest & AT_CAP: `f"🏭 **{S}** is {txt}% of portfolio, at or above your {C}% sector cap: new buys in it are held. No trim below {T}%."`
- not largest & (AT_CAP or TRIM): `f"🏭 **{S}** is {txt}% of portfolio, at or above your {C}% sector cap: new buys in it are held. No trim: 🏠 Act Today sizes a sector trim only for your largest sector."`
- Level "warning". "Other" is skipped.

**portfolio_thesis :181**: `f"A sector is at or above the {SECTOR_CEILING:.0f}% sector cap; 🔗 Risk Analysis states today's decision on it."` The :69 key and threshold are unchanged.

**C3 app.py (lane A; HEAD 02ebd521 lines):**
- **Risk Analysis loop ~23249.**
  - Next to `_ra_sec = None`: `_ra_snt = sector_no_trim.card_line(_rec, _ra_read, _ra_unpriced) if (_rtype == "sector_concentration" and sector_no_trim.is_no_trim(_rec)) else None`.
  - Steady branch: when `_ra_snt` is not None, the expander title is `f"⚪  {stale_withhold.risk_sector_title(_rec.get('sector'))}"` if withheld, else `f"✅  {_rec['title']}"`; `st.caption(_ra_snt["text"])`; `_render_stale_refresh("ra_sec_ok_unread")` if `refresh` and not `_ra_refresh_drawn`; then `continue`.
  - ~23282: `_ra_sec = _ra_snt if _ra_snt is not None else stale_withhold.risk_sector_card(...)`.
  - ~23320: `if not _ra_sec["withheld"] and _ra_snt is None:`.
  - ~23454: `... and (_ra_sec["withheld"] or _ra_snt is not None):`.
- **Signals.** Delete ~21874-21876 (the show_size metric; keep the pointer caption) and ~21879-21890 ("Weakest names").
- **Trade Journal ~36925-36958.** `_pb_cc_msgs = [x for x in (_j["name"], <capital text if capital_breach>, _j["sector"]) if x]` with `_j = sector_no_trim.journal_lines(_pb_cc, _pb_ticker, _pb_cc_sector, _pb_cc_pdf)`. Delete the `sector_elevated` elif. The footer becomes `"\n\nNot blocked (this is a record of a real trade)."`
- **Health.**
  - ~28772 gauge notes: B "Solid foundation. The lowest-scoring dimensions are listed below." C "Structural gaps present. The grade itself sells or holds nothing." D "Significant concerns across multiple dimensions. The grade itself sells or holds nothing." F "Construction is weak across most dimensions. The grade itself sells or holds nothing."
  - ~28833: append `f" The score sells or holds nothing: at the caps new buys are held, and 🏠 Act Today trims a name above {SINGLE_NAME_TRIM_TRIGGER:.0f}% and your largest sector from {SECTOR_TRIM_TRIGGER:.0f}%."`
  - ~28882: `_ph_d.get('sector_raw_text', '—')`.
  - ~29045: `{_safe_html(_ph_imp['action'])}`.
- **Analysis ~32428**: `f"{concentration_band.pct_text(_gc_sw)}% in sector"`.
- **Readout.**
  - ~44415 label: "Act Today Sector Trim (largest sector at or above the trim trigger)".
  - After ~44424: `_rt_regime = rec_events_readout.regime_caption(_rt, _ro_rows)`, then `st.caption(f"ℹ️ {_rt_regime}")` when set.
  - ~44464: `earliest_fired_date(_ro_rows)`.
- **`_SYNTH_SCHEMA_VER`** (~9553): +1.
- **User Guide:**
  - ~51334: "(the 35% sector cap with its 38% trim trigger, 15% single name)"; "The sector trim card (an Act Today card)".
  - ~51531: "When your largest sector reaches the **38% sector trim trigger**, the app raises a **Sector Trim Trigger Reached** card in **🔴 Act Today** — and, …".
  - ~51533 / ~51535: "25% of what stays invested".
  - ~51539: "**Between 35% and 38% there is no sector trim.** At or above the 35% cap, new buys and adds in that sector are held, and 🔗 Risk Analysis shows a "Buys Held, No Trim" card for your largest sector; under 35% it shows a "No Sector Trim" card. Any size 🏠 Grow Today or a buy email gives a stock keeps its sector at or under 35% at the price it was sized at. After the trim to 25%, Grow Today's room for that sector reopens up to 35%."
  - ~51759: append "No sector is trimmed below 38%: at or above the 35% cap new buys in it are held, and 🏠 Act Today trims your largest sector back to 25% of what stays invested only from 38%."
  - ~51835: "a card for each sector above 20% of your holdings stating the sector cap's decision (no trim below 38%, new buys held from 35%), add-for-diversification recommendations".
  - ~51860: append "The score sells or holds nothing: the caps hold buys at 15% / 35%, and 🏠 Act Today trims a name above 18% and your largest sector from 38%".
  - ~51866: "…a C or below marks a structural gap. The grade itself sells or holds nothing."

### 4. Raw basis (B3)
- **Moves to raw:** the advisor tier, the top-sector pick and every printed sector %; capture; G-16; sector_fit `weight_pct`; the Signals second-sector band and title; the alerts leg; Health copy and the specific / context lines; the Journal sector leg.
  - Fail direction: G-16 / G-05 open at most raw 34.95–34.999%, under one share of Grow Today room.
- **Stays rounded (L rows):** the Health score input; the portfolio_thesis input; risk_metric_history; the judgment log; the Risk sector chart; the unclassified-note threshold; `under_sectors`; the `.1f` weight displays; comparison's `.0f` note; trade_review.
- **Fallback:** when `raw_sector_pcts` returns None, today's rounded sum.

### 5. History
- **Capture:**
  - `_raw = raw_sector_pcts(port_df)`; `[]` if None or empty.
  - Take the top by raw; `[]` if `top_pct < SECTOR_TRIM_TRIGGER`.
  - `metric_before = _safe_float(top_pct)`.
  - Update the docstrings.
- **Readout.** `TRIGGER_REGIMES = {"sector_concentration": ((None, 35.0), ("<CUTOVER>", 38.0))}`, all literals.
  - `trigger_for(rec_type, d)`.
  - `in_trigger_regime(row)`: types not in the table pass; a sector row with an unparseable `fired_date` or a None / non-finite `metric_before` is out; it is kept iff `metric_before >= trigger_for(...)`.
  - `collapse_by_rec_ticker` filters with `in_trigger_regime` FIRST (performance_review inherits).
  - `regime_left_out_count(rows, rec_type)` counts distinct tickers with no in-regime row.
  - `regime_caption(rec_type, rows)`: `f"Left out: {n} call{'s' if n != 1 else ''} recorded below the sector trim trigger in force on {'its' if n == 1 else 'their'} day; this readout grades only 🏠 Act Today sector trims."` or None.
  - performance_review appends `regime_caption` to `g["footnotes"]`.
- **`<CUTOVER>` (L1):** the ET date of the first EOD capture on the new code. Build with `"2026-12-28"`; the lead bumps it before the push if the push slips past that day's EOD lane.
- `debrief_unprompted` / `self_track_record`: unchanged.

### 6. Tests (all required)
- **concentration_band:**
  - `sector_band` at 34.99 / 35.0 / 37.99 / 38.0, 34.9999996 → at_cap, 37.9999996 → trim.
  - `name_band` at 14.9 / 15.0 / 18.0 (at_cap) / 18.1 (trim).
  - `pct_text`: 34.96 / 37.96 / 35.0 / 38.0 / 34.999999.
  - `raw_sector_pcts`: Other, NaN and blank excluded from the keys but counted in the total; denom None vs given; the None cases.
- **Advisor (pv 100k, raw):**
  - MV 34,990 → OK; 35,000 → MEDIUM at_cap; 37,990 → MEDIUM; 38,000 → HIGH.
  - Adversarial at 35: weights 11.7×3 (rounded sum 35.1) with MV 11,660 / 11,660 / 11,676 → OK, "Tech 34.9% — No Sector Trim". Weights 11.6×3 with MV 11,700×3 → at_cap.
  - Adversarial at 38: weights 12.7×3 with MV 12,660 / 12,660 / 12,676 → MEDIUM "Tech 37.9% — Buys Held, No Trim". Weights 12.6×3 with MV 12,700×3 → HIGH.
  - Account basis (gate_denom 60k): S 20,994 → OK; 21,000 → at_cap; 22,800 → HIGH, trim 7,800 / 13.0.
  - Equity S 38,000 → 17,334 / 17.3.
  - No trim keys on OK or band recs. No "warn level" or "elevated" anywhere.
- **Invariants:**
  - Room fill on the production path (`cap_room.frame_of` + `Ledger.room_for`), 6 whole-share fills from 25k / 100k: always under the cap, the advisor gives OK, G-16 doesn't hold.
  - `build_daily_briefing` at 37.99 has no sector Act or Tune-up card; at 38.0 it has one.
  - G-16 holds at raw 35.0 and not at raw 34.99 when the rounded sum reads 35.1 (and the reverse case).
  - sector_fit is raw.
  - `test_constants_invariants`: `SECTOR_ELEVATED < SECTOR_CEILING < SECTOR_TRIM_TRIGGER`.
- **card_state:** every band case in §3; `show_size` False everywhere; no "$", "If you trim", "Awareness" or "**" in any body.
- **watchlist_offline:** OK-only → the sentence is shown; band → no sentence; size-only OK-only renders.
- **card_line** over the time-context matrix: CURRENT; CHANGED (a buy logged after the build, a sell logged a day late in both directions); UNREAD (weekend / holiday on Friday's build, the DST day before the first build, after hours with no build); OFFLINE; garbage; the unpriced cases. Use the `tests/test_a6_c8b_edge_risk_summary.py` read fixtures.
- **Health:** sector 30 / 34 / 36 / 39; name 12 / 16 / 19; sector 36 + name 19 combined; a 40% Other bucket with a real top sector at 20%; no "trim before adding"; the C / F labels; the unreadable case.
- **Journal:** name 16 / 19; sector raw 36 / 38.5 (largest, not largest, unknown); Other.
- **Capture:** raw 37.99 → none; 38.0 → row (`metric_before` 38.0); rounded 38.1 with raw 37.996 → none; rounded 37.8 with raw 38.1 → row.
- **Readout:**
  - D−1 at 34.9 / None → out; D−1 at 35.0 → kept; D at 36.0 → out; D at 38.0 → kept.
  - Other types untouched. Collapse anchors on the earliest in-regime row.
  - Count and caption text; the performance_review footnote.
  - Last regime value == `SECTOR_TRIM_TRIGGER`; dates ascending, the first None; AST: all literals.
  - `debrief_unprompted` still counts a 30% pre-cutover row as prompted.
- **Source scans:**
  - concentration_recs priority comes from `sector_band`; `SECTOR_ELEVATED` is compared only in the unclassified line.
  - daily_briefing and sector_fit call `raw_sector_pcts`.
  - (C3) app.py wiring strings.
- **Fixtures and pins:**
  - Regenerate `tests/fixtures/risk_advisor_pre_c1_grid.json`, asserting non-sector recs are byte-identical.
  - Pins: test_sell_check_3c_c1_c2a (:192, :667), test_risk_advisor (:378), test_rec_events_capture, test_sector_trigger_text, test_concentration, test_portfolio_health, test_a6_c8b_edge_risk_summary::test_risk_sector_card_wiring (C3), test_brief_consolidation_c1b:709 (C3).
  - Grow Today goldens whose diff is limited to G-16 `gate_value` / the add reason.
  - sector_fit callers' tests: where a frame's market values aren't proportional to `Weight (%)`, fix the frame and report it. Never move an expectation silently.

### 7. Docs (lead)
- **architecture.md:** constants rows (`SECTOR_TRIM_TRIGGER` in C1, `SECTOR_ELEVATED`, `SECTOR_REDUCE_TRIGGER`); the :359 passage; the cutover note.
- **review-policy.md:** reasons for `concentration_band.py` and `sector_no_trim.py`; `_GATE_FILES` 239 → 241.
- **requirements.md:** a new F-ID; touch F-169b / F-22c / F-273c / F-333 / F-182, the F-381 addendum and the G-16 / G-05 basis; grep for "25%", "warn", "Hard Cap", "elevated" and "Weakest".
- **coordination-caches.md:** the recs caches always carry the OK or band sector rec.
- **Register:**
  - Close RiskAdvisorElevatedVsRoom, sweep rows #11 / #12 and SectorAtWarnZeroTrim.
  - SectorTrimSameSessionRefill declined (queue.md).
  - L rows: RoundedSectorReaders, SectorWeightDisplayRounding, TradeReviewSectorWarnLevel, ComparisonSectorNoteWording, UnclassifiedNoteWording, JournalCapitalBreachInforms, HealthOtherDimensionCopy, SectorTriggerSizeDead, AssessAddSectorElevatedUnused.
  - Check the G-05 breach-card hedge at watchlist_advisor.py ~766-773 against A6 C9 U1; if it is untracked, log it M · buy.
- **Tripwire (iii)** text: "…a second (non-"Other") sector reaches `SECTOR_TRIM_TRIGGER` (38%) while another sector is the largest… until then 📡 Signals says that sector's buys are held with no trim (F-169b)."
- **Also:** plan Status, shipped-log, user-manual, a live-checks leg, the CLAUDE.md queue line.

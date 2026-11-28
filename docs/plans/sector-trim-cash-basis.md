# Sector Hard Cap trim on a cash basis (SectorTrimCashDenom)

**Status:** SHIPPED 2026-11-28 (C1–C5 in one commit; Opus SHIP 0 blocking + confirming round; C6 optional REDUCE refactor not done). DESIGNED 2026-11-28 (Opus planner `claude-opus-5-5`, PROCEED WITH CHANGES; anchors at HEAD `45a72fba`). Owner decision 2026-11-28: **cash basis for the whole sector card** (not the covered line only). **Owner took every default 2026-11-28: U1 (a) Redeploy kept as optional, U2 (a) disclose other same-day sales, U3 (a) siblings logged for later (TrimCashBasisSiblings), U4 (a) dollars + "N% of today's invested holdings".** No constant changes value; no new constant.

## Why

The 🏠 Act Today sector Hard Cap card sizes its trim on a reinvest basis: `excess_pp = top_wt - SECTOR_ELEVATED`, `excess_dollar = round(excess_pp / 100 * _gd)` (`risk_advisor.py` ~800-801), i.e. it assumes the proceeds are redeployed into other sectors. Kept as cash, the sector stays above the warn level. The 📡 Signals Diversification REDUCE card already sizes on the cash basis, `(pct - T) / (1 - T/100)` (`portfolio.py` ~2328), so the app runs two sector trims on two bases today. Brief consolidation C1b (`c77377f8`) nets a same-name full exit out of the target and has to disclose "kept as cash, {sector} would still be about X%".

## The rule

Size the trim so that, after the sale with the proceeds **not** redeployed (kept as cash or used to pay down margin), the sector's weight on the gate's own basis is at or under `SECTOR_ELEVATED`. With S = the top sector's market value, d = `_gd` (today: invested holdings market value, cash excluded, `gate_basis`'s "equity" basis), E = `SECTOR_ELEVATED` / 100:

- Equity basis (today): X = (S - E·d) / (1 - E) (4/3 of today's target at E = 0.25). Check: (S - X)/(d - X) = E.
- Net-capital basis (`_acct_basis`, dormant): a sale doesn't change net capital, so X = S - E·d (unchanged). Branch on the basis; never apply 4/3 blindly.
- `trim_target_dollar = ceil(X)` (never rounded down); X unrounded for decisions. X clamped to [0, S]; None when E ∉ [0, 1), d not finite / ≤ 0, S < 0 or S > d. On None the card still fires on its weight with no dollar figure and falls to the existing basis-only priority list, never to the smaller reinvest number.
- With C1b netting the cash basis is exact and linear: X(S - Ev, d - Ev) = X - Ev, so covered ⇔ exits ≥ X ⇔ post-exit weight ≤ E.

## Chunks

1. **C1** new pure gate module `stock_analyzer/sector_trim_size.py` (`cash_trim_dollars`, `post_sale_pct`, `redeployed_pct`) + tests; `_GATE_FILES` + review-policy line. Reviewer.
2. **C2 + C3, one commit** (`sector_cap_cover._post_pct` rebuilds S from the reinvest formula, so the two can't ship apart): `risk_advisor` size + text + new flag keys `sector_value` / `trim_basis`; `daily_briefing` copies them; `_SYNTH_SCHEMA_VER` + 1; `sector_cap_cover` nets on the cash basis (legacy / basis-less flags not netted), the "kept as cash" branch deleted, covered line "… brings {sector} down to the 25% level even if the proceeds stay as cash"; `rec_events_capture` sector `rec_dollars` from the same function + parity test (no reader today, no version column; cutover date recorded in architecture).
3. **C4** app.py wording (plan header, caption, Redeploy line, User Guide), same push and review as C2+C3.
4. **C5** docs (lead): requirements, architecture (incl. the cutover date), user manual, bug register (SectorTrimCashDenom FIXED; new TrimCashBasisSiblings, SectorAtWarnZeroTrim), shipped-log, CLAUDE.md count.
5. **C6** optional: point the Diversification REDUCE card at the shared function.

Siblings (name, don't fix here; U3): single-name trims sized on today's book total (`trim_sizing.shares_to_trim` callers: earnings-week, weak-large, earnings_advisor, macro_playbook, Signals oversized; risk_advisor single-name Tune-up; rec_events single-name `rec_dollars`). They are compared with each other (DeferSizeBlind, U6, the BriefSkipSizeBlind fold, EW parity), so changing one alone would skew those comparisons; the sector card is compared with nothing.

## Owner questions (recommended default first)

- **U1 Redeploy:** (a) keep it, worded as optional: "The trim above already brings {sector} to 25% if you keep the cash. Putting all of it into other sectors would take {sector} to about Y%."; (b) hide Redeploy on the card; (c) show both sizes.
- **U2 other Act Today sales outside the sector the same day** (kept as cash they raise the sector's share): (a) one disclosure line "sized before today's other sales; re-check once they're logged"; (b) size them in.
- **U3 siblings:** (a) log TrimCashBasisSiblings as its own later design; (b) include the single-name trims now (fresh planner pass).
- **U4 headline unit:** (a) dollars plus "N% of today's invested holdings", drop "pp" (40% − 20pp ≠ 25% now); (b) keep "pp".

## Tests the build must include

Pure: X = 0 at and below S = E·d; X / X_reinvest = 1/(1-E); grid (S-X)/(d-X) ≈ E and ceil(X) ≤ E; S = d → X = S; invalid inputs → None; account basis → S - E·d; cash ≥ reinvest always. risk_advisor: new keys, ceil, no "preserving capital deployment", 35.0 boundary HIGH, None → no $ and no reinvest fallback. sector_cap_cover: linear netting identity, covered ⇔ post ≤ E (Ev = X covered, X - 0.01 not), "kept as cash" branch gone, legacy flags not netted, existing C1b tests updated. Parity: rec_events sector `rec_dollars` == live `trim_target_dollar`. Wiring: Brief copies the keys; schema bumped. Grep tests/ for the old strings after text changes.

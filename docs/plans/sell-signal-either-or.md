# SellSignalEitherOr — one Sell-signal decision per name

**Status:** SHIPPED 2026-12-23 (`229d80fb`, pushed 06:15 ET; F-370). Lane B. Design = planner (claude-opus-5-5) PROCEED; Build = implementer (claude-sonnet-5-5); Review = Opus reviewer (claude-opus-5-5): FIX-FIRST (3 blocking), FIX-FIRST (2 blocking), then SHIP. Live legs in `docs/live-checks.md`; residual rows in `docs/bug-register.md` "Closed 2026-12-23 (SellSignalEitherOr)".

## The problem

A held Sell or Strong Sell got an unsized "REVIEW — Signal: … Reduce or exit" card on 🏠 Act Today, while the 🔔 Earnings Playbook could size its own REDUCE for the same name. That gave two voices and no size (register row SellSignalEitherOr, H · money, logged 2026-12-22).

## The decision (owner 2026-12-22)

`stock_analyzer/sell_signal_trim.py` (gate module, pure, never raises) decides. First match wins:

1. **Strong Sell inside the earnings window.** The score is below `COMPOSITE_SELL` (30), it is 0–`EARNINGS_IMMINENT_DAYS` (7) calendar days to a confirmed report, and the report time is known and not yet passed. Decision: sell all m shares held now. The exit is never netted against earlier sales.
2. **Sell inside the window.** Decision: the `EARNINGS_WEAK_TRIM_PCT` (50%) trim.
3. **Otherwise.** This covers a name out of the window, an unconfirmed date, or a report already out. Decision: the `SELL_SIGNAL_TRIM_PCT` (25%) trim. This is a new constant (Q2).

Every trim is netted against the sales since the last material buy (Q4; `exit_advisor.peak_since_date`, `MATERIAL_ADD_RESET_THRESHOLD` 25), using the floored netting of F-367 (`fixed_trim_pace`). Any sale since that buy counts (F4).

**D1 (as corrected): report time unknown (MAYBE).**
- A Sell name trims the 25% now and adds "If it hasn't reported yet, sell k more …". Here k = the 50% count minus the 25% count, on the same anchor.
- A Strong Sell adds "… sell all m shares …".
- When the 25% leg is covered or under one share, a conditional-only card carries the clause. It is marked `report_conditional` and is never counted as a definite sale.

**D2:** the deterioration EXIT reads "SELL — Deterioration Exit" / "Sell all N shares".

## Lead decisions in review (2026-12-22 / 12-23)

- **One name, one card (owner ruling 7).** A conditional-only Sell card beside an uncovered deterioration TRIM folds onto that TRIM (`fold_conditional`).
  - Shares are max, not sum: k' = k − d.
  - When k' is under one share there is no clause.
  - An unreadable d keeps k.
  - The exit leg reads "sell all of it".
  - The watch-the-close stop sentence is carried over.
  - A fold failure keeps both cards. This is the one sanctioned two-card case, and it means no sale is ever hidden.
- **No "Hold the rest." beside a conditional leg.** The Sell-signal, deterioration, profit-lock and risk-off "no further trim" lines and hold items point at the card instead: "Its Act Today card says what to do with the rest of T before its report." The sentence has one definition, `risk_off_session.point_at_card`.
- **The 🔔 Playbook relays.** It reads the cover map first, then the Brief's `sell_signal_outcomes`. It uses the same Sell test as Act Today (`sell_card_owner.is_sell_signal`: Sell / Avoid / Weak Hold).

## Known behaviour, by design

- **The earnings-week weight trim can come back when the clause drops.** At k' ≥ 1 the folded card carries `REPORT_TRIM_KEY`, so `_ss_conditional_tickers` keeps the earnings-week weight trim (a separate rule) off the name (the approved T-W7 design). At k' = 0 there is no report key, so a MAYBE earnings-week weight trim can be built again. It stays a conditional Review card beside the deterioration Act card (the fold aborts on a conditional candidate), as for any deterioration-trim name.
- **A sub-share or unreadable Sell name keeps Sell ownership.** The same percentage floors the deterioration 25% too, so no deterioration TRIM is built beside it.

## Residuals (register)

- PerfDiagSellZoneEitherOr (H)
- EmailNoSellTrim, WithheldCompositeSellUnchecked, SellRelaySiblingsConditional, CondClauseNotRebased, FixedFloorUnreadNoRider (M)
- ReportDaySellBranchDead, RelayMaybeTailNoClause, PointerRawTicker, MechanicalKindsDropNews, LifecycleTrimTooltip (L)
- BreachAltLosesFixedDone was widened to cover `sell_lines`.

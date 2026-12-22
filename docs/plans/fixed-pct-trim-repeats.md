# FixedPctTrimRepeatsAfterLog: net fixed-percent trims against logged sales

**Status:** 2026-12-22. Design = planner (claude-opus-5-5): PROCEED (narrowed). Owner 2026-12-22: Q1 and Q2 as recommended. **C1 SHIPPED 2026-12-22 (`b81b8fcd`, F-365):** C1a engine + C1b app.py in one commit; Opus FIX-FIRST (3) then SHIP on C1a, FIX-FIRST (1) then SHIP on C1b, a comment-only shortening re-confirmed. **C2 SHIPPED 2026-12-22 (`98c5ea57`, F-367):** owner Q2 (sales since the last high), option (c) (the tier is the record, closes FixedTrimFollowedNoHistoryRow), the shared buy rule (a buy offsets only earlier sales; a material add re-arms through `peak_since`), C2 Q2 (an unreadable earlier sale holds until a new high) and Q3 (no DDL); new gate module `fixed_trim_pace`; the 09:45 email box leg in the same commit. Opus FIX-FIRST (1: the email rest map mixed the two trim kinds) then SHIP. Residuals in the register (FixedTrimHeldRowsReadAsCalls, FixedTrimNoAnchorDrip, FixedTrimUndatableRowSticky, FixedFloorUnreadNoRider, BreachAltLosesFixedDone). Plan complete.

Register row: FixedPctTrimRepeatsAfterLog (Sev M · money), docs/bug-register.md. Same class as RiskOffRepeatsAfterLog ([risk-off-repeats.md](risk-off-repeats.md), C1 `5ed4da68` F-362, C2 `ac7454c9` F-362b).

## 0. Which sites are real (planner, read-only at HEAD `f6ec56b6`; lead spot-checked the starred rows)

| Site | Repeats? | Decision |
|---|---|---|
| Deterioration TRIM card, `daily_briefing.py:3666` (`_det_n`), card 3703-3758 | Yes, the same day and every session the TRIM tier holds | Fix (C1 + C2) |
| Deterioration floor candidate in the Act-trim fold, `daily_briefing.py:4834-4857` | Yes | Fix (C1 + C2) |
| Profit-lock TRIM_AND_TIGHTEN, `daily_briefing.py:4409-4433`* | Yes. It is skipped only once the recorded stop meets `new_stop` (4362) or the step is too small (4369-4371) | Fix (C1 + C2) |
| Earnings weak REDUCE, `earnings_advisor.py:443-453`* | Can't fire. Score < `COMPOSITE_HOLD` (44) labels the row Sell / Strong Sell (`scoring.py`), and the EXIT branch at `earnings_advisor.py:323` returns first | Pin test + L row (new: EarningsWeakReduceUnreachable) |
| 🌐 Macro page PROTECT half, `macro_playbook.py:386-397` | Yes | Name it, don't fix: a standing surface sizing outside Act Today; the class fix is a relay (lane A), new M row |
| Brief macro PROTECTIVE_TRIM, `daily_briefing.py:4926-4932` via `macro_trim_target.size_trim` (5pp while exposure > 30%) | Yes | Name it (new: MacroTrimRepeatsAfterLog, M · money): pp-of-book netting is its own design |
| `portfolio.py:1175` `half_shares` (📡 Signals bearish-on-profit) | Yes | Absorbed by SignalsStandingTrimOutsideAct (A4 C3 relay) |
| `revision_flag.py:219` `would_trim_shares` | No (shadow row, measure-only) | Out of scope |
| `beta_trim_size.py` | No (A4 C1 `6894ce52` retired the sale) | Out of scope |
| Target-weight trims (earnings-week TRIM_TO_TARGET, sector cap, weak-large, 📅 ceiling, 🌐 PROTECT oversized) | No: self-correcting | Confirmed |

## 1. C1: same session

- New pure gate module `stock_analyzer/fixed_trim_session.py`. `risk_off_session.settle` is not generalised, because it is card-shaped and runs after the card is built. The fixed-percent sizes must be netted where they are computed: `conditional_exit.fold` (3766), the Act-trim fold reading `trim_shares`, and `_breach_alternate_pass` (5270, re-runs `_act_today` / `_review_list`).
- Arithmetic: base = held + sold; target = floor(base × pct / 100); remaining = floor(target − sold + eps). A parity test pins it to the `risk_off_session.settle` core.
- States: FRESH (no sale, a sub-share sale, no held count, not wired), REST (k ≥ 1 left), DONE, DONE_UNKNOWN (count unread), UNREAD (journal unread: the card stands with `risk_off_session.unread_rider`).
- One sold map for every trim: move the `net_shares_sold_between(trades_df, *sale_window(today))` read (today 5645-5646) above `_act_today` and pass it to `_act_today`, `_review_list`, `_breach_alternate_pass` and the risk-off settle.
- Deterioration: REST gives "Trim {k} more … the rest of the 25% deterioration trim (you already sold {s} {when})"; DONE gives no card, a done line, a hold entry, and the name joins `_sold_today`.
- Profit-lock: REST sets trim_shares k, trim_pct = the delivered percentage; DONE turns the action into `TIGHTEN_ONLY`, keeping the stop leg, with a why naming the covering sale; plus a hold entry.
- Fold / U6 texts get REST variants (`act_trim_fold._directive_tail`, `_cover_text`, `brief_trim_merge` lock loser). The unread rider survives a fold (a `keep_riders` pass).
- Same-name trims are max, not sum, across the app (`act_sell_cover`, `act_trim_fold`, `brief_trim_merge`), so netting every trim against one sold map double-counts nothing.
- Hold kind `fixed_trim_done`; `risk_off_session.is_hold_item` accepts it; `add_pause_text` becomes "the trim is done and the rest is held".
- Cron: the emails render only Grow Today from `build_daily_briefing`, so the fix reaches them with no engine change; one `compute_morning_picks` parity test.
- C1b (app.py, lane A's claim; one push with C1a): a ✂️ done caption beside `risk_off_done`, `_publish_brief_coord_caches` merges both hold lists, `_SYNTH_SCHEMA_VER` takes the next number, User Guide.

## 2. C2: across sessions (after owner Q2)

Today each trigger proposes pct of the remainder every session it holds: a drip exit (ten TRIM sessions at 25% leave ~6%). Proposal: count every net sale since the name's last high (deterioration: its peak session, a new additive `peak_session`; profit-lock: the held stop's `hw_session`, exposed as a new "Stop HW Session" column); a part-followed trim carries; a new high re-arms. A net buy makes it FRESH. A journal SPLIT cuts the window (copy `risk_off_pace.split_sessions` / `cut_at_splits`). No new constant. Residuals: a low-ATR profit-lock name re-arms at each new high (L); a sale long ago but after the peak counts.

## 3. Commit cut

C1a `fix(sell-cards)` (module + daily_briefing + act_trim_fold + brief_trim_merge + risk_off_session; `_GATE_FILES` +1, next number at commit time) → C1b app.py (ask lane A) → one push → C1c docs. Then C2a / C2b / C2c after Q2.

## 4. Owner questions

- Q1: carry the risk-off same-day rules over (every SELL, whole shares, a non-trading day counts the session before it, an unread journal keeps the card with a rider). Rec: yes.
- Q2: across sessions, count sales since the name's last high, carry a part-followed trim, re-arm at a new high. Rec: yes.
- Q3 (lead default): dated cutoff notes, no backfill, no version column.

# Falling-name hold (own chart reads EXIT): G-42 / G-42g

**Status:** PRE-REGISTERED 2026-12-29, owner-approved 2026-12-29 (D3 retire rule approved as written, Q3), before any G-42 / G-42g row exists. C1 BUILT 2026-12-29 (`stock_analyzer/own_chart_hold.py` + `ENTRY_DETERIORATION_HOLD_TIER`, unwired; Opus SHIP, 0 blocking). C2 BUILT 2026-12-29 (📋 Watchlist / 📈 Analysis / 🔍 Research / redeploy / cron entry check, G-42; Opus SHIP, 0 blocking) and C3 BUILT 2026-12-29 (🏠 Grow Today slot gate G-42g, overflow leftovers held without a row, 11:30 intraday re-decision; two lists `deterioration_held_picks` / `deterioration_unread_picks`; Opus FIX-FIRST (overflow leftovers listed as cleared), then SHIP, 0 blocking), committed together; lane A's C4 (🏠 Home held boxes) commits on top and the three push together; C5 BUILT and committed 2026-12-30 (`9df7a61b`: the morning email's held 📋 list + Home's held_ready record key; Opus FIX-FIRST, then SHIP, 0 blocking; lane A's C5b-A `4fb770f7` Home read in the same push); C6 BUILT and shipped 2026-12-31 (lane B fix(entry): the D2 WATCH wording, `own_chart_hold.watch_line` folded into the buy's own reason, every 📉 candidate caption / "WITH CAUTION" header / "Execute the plan" lens on such a buy removed, owner T1 yes; Opus SHIP, 0 blocking, two rounds); C7 docs synced 2026-12-31. D1 COMPLETE; residuals OwnChartWatchParity, OwnChartNoAtrTail, OwnChartMemoStale, OwnChartPriceBasisSplit (L). C1–C4 pushed 2026-12-29 (`d27cc624`). Build spec: c:/tmp/planner_1229/d1_exit_hold_spec.md (§1-§10, then the revision R0-R13, which wins). Merges DeteriorationLineInforms, FallingNameEnterNow (the D1 leg) and CandidateDetDepthOnly (docs/bug-register.md row FallingNameEnterNow).

Never move anything below after a G-42 / G-42g row exists. Nobody runs the hold over any export before this doc is approved.

## Owner answers

**2026-12-28 (all as recommended):** D1 hold a new buy of a not-held name whose own chart reads EXIT, on every buy surface; the card states the price that clears it. D2 WATCH / TRIM are not held; the chart fact goes into the buy's own reason, with no date. D3 retire reads on or after 2027-02-15, 2027-03-31, sunset 2027-06-30, in the G-40 E6 shape; "not enough data" keeps the hold. D5 ETFs are in scope. D6 a young listing with no 50-day average is not held by this check (YoungListingPolicy decides later). No size factor.

**2026-12-29 (revised after two adversarial passes; spec R12 + R13 win):**
- **Q1 = (a), the line.** The hold lifts at the first price where the read is no longer EXIT: usually where the drop from the 3-month high falls under the EXIT line, sometimes the 50-day average if that comes first. (The 12-28 wording "the clearing price (50-day average)" was ours and conflicted with D2.) Example: high 100, 50-day average 92, line 12.0%: at 88.00 the drop is exactly 12.0%, still EXIT (the floor test is at-or-past), so the hold lifts at 88.01.
- **Q2 = (b), reopening D4.** The morning email lists every Ready 📋 stock not bought today, of any hold kind, in the "Not a buy today" group with its reason and its lift price or date: a name 🏠 Grow Today held reads "Held by 🏠 Grow Today"; a check that couldn't run reads "No decision". 🏠 Home's 📋 lists the held stocks it decides live (lane A, C4).
- **Send rule (R13):** a held row is never a counted part of the send gate. When the email sends is unchanged (the held-day (b′) rule, HeldDayEmailBuyWords): a morning with only held rows sends nothing; held rows ride in an email that goes out anyway.
- **Q3 = approve the retire rule as written** (below).

## The rule (live from the ship date)

EXIT = `exit_advisor.classify_deterioration_tier` with `rel_strength` 0.0 (no S&P input, so TRIM can't fire on a candidate) on COMPLETED daily bars before the ET day, against the live price: the drop from the highest of the last `DETERIORATION_PEAK_FALLBACK_BARS` (63) completed closes is at or past min(max(`DETERIORATION_EXIT_DD_PCT` 12.0, `DETERIORATION_ATR_MULT_EXIT` 3.5 × ATR%), `DETERIORATION_EXIT_DD_CEILING` 20.0), AND the price is under the 50-day average (`DETERIORATION_TREND_MA`) of the completed closes. ATR = the bundle's own unrounded ATR over the completed bars. With the ATR unknown, a drop between 12.0% and 20.0% under the average reads "couldn't be read" (an abstention, no row), never clear. Switch: `ENTRY_DETERIORATION_HOLD_TIER` = "EXIT" (None = retired: no hold, no note).

Named behaviours: an after-close visit and a weekend visit can differ (the after-close visit leaves out that day's bar; Saturday reads the same bars as Monday pre-open). ETFs are held but never graded: an ETF hold writes no ledger row (gate_suppressions has no asset_type column).

## Retire rule (pre-registered; the G-40 E6 shape)

1. **Reads:** on or after 2027-02-15 (Presidents' Day: run on or after; a formal step only: from any ship date on or after 2027-01-04 no episode can mature 30 NYSE sessions by then, so it is "not enough data → KEEP" by construction), **2027-03-31 (the first real read)**, 2027-06-30 (sunset).
2. **Held cell:** `gate_suppressions` rows with gate_id G-42 (📋 Watchlist) or G-42g (🏠 Grow Today new pick), `suppressed_at` on or after the ship date (the first session the hold is live in BOTH the app and the cron), stocks only (no ETF row exists by construction; pinned).
3. **Clear cell:** `recommendations` rows that were a Watchlist `enter_now` call or a Grow Today `new_pick` call, same dates, stocks only. Both cells are would-be calls (the Grow hold is a slot-fill gate), so they are one population.
4. **One cell per ticker-day:** the first decision of the ET day wins across both lanes (compare `recommendations.surfaced_at` with `gate_suppressions.suppressed_at`; the G-40 C3b-1 rule). A ticker-day whose decisions can't be ordered is left out of both cells and counted. A ticker-day held by G-42 behind G-37 or G-40 writes G-37 / G-40, not G-42: it is in neither G-42 cell and is counted in the stacked report only.
5. **Episodes:** `enter_now_readout.group_episodes` with `EPISODE_GAP_SESSIONS` (3, enter_now_readout.py); the first row carries the episode's price.
6. **Measure:** alpha over `GATE_LEDGER_HORIZON_TRADING_DAYS` (30) NYSE sessions from the row's price, minus SPY's over the same sessions; beat-SPY share = the share of episodes with alpha > 0. Only episodes whose 30 sessions have completed by the read date count.
7. **Floors:** each cell needs at least `GATE_LEDGER_FIRM_CALLS` (15) episodes and at least `GATE_LEDGER_MIN_TICKERS` (5) distinct tickers.
8. **Verdict:** RETIRE if both cells meet the floors AND the held cell's beat-SPY share is NOT below the clear cell's (equal or higher retires; no dead zone). KEEP otherwise. "Not enough data" = KEEP.
9. **Sunset:** at the 2027-06-30 read a KEEP (including not enough data) closes the question with the hold in place; any later change is a fresh owner decision with its own pre-registration.
10. A RETIRE verdict is carried out only by an owner-approved commit setting `ENTRY_DETERIORATION_HOLD_TIER = None` (Opus review).

## Reported beside the verdict, never part of it

10-session cells; median alphas; the per-lane split (📋 Watchlist vs 🏠 Grow Today); the stacked count (ticker-days where the own-chart hold sat behind G-37 or G-40, from the cron chart-held log); unread and young counts, and the young-pass count on Buy verdicts (a young pass is also what a truncated feed looks like); G-42 counts in the first 10 sessions after any S&P trend-hold lift; the false-EXIT check (a drop of 50% or more in one bar: an unadjusted split); the count of unpriced / delisted episodes; the single-regime caveat; the named approximations (the live intraday price at the call vs completed bars; the call-day price as the episode price).

## Named population shifts from the ship date

The other counted reads' clear cells lose EXIT-chart names from the ship date. Each affected plan carries its own note (the G-40 E6 read in `entry-timing.md`, `entry-regime-check.md`, the batch A counted reads and the re-buy-after-loss readout in `entry-holds-batch-a.md`, the G-32 shadow readout in `grow-today-rr-gate.md`): each reports, beside its pre-registered verdict and never replacing it, the same verdict on rows before the D1 ship date only. Direction to disclose: removing EXIT-chart names from those clear cells biases a hold's retire read toward KEEP if EXIT-chart names do worse. G-39 / G-39g lose EXIT-held names and can GAIN rows, because a refilled Grow slot can be group-held. G-37 / G-37g and G-40 rows are byte-identical (pinned in C2 / C3).

## Readout

A small readout module + script, planner first, built before 2027-03-31 (the G-40 retire readout is the same shape; consider one shared module).

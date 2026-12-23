# Entry timing: no zone leg, one stretch leg (EntryRuleZoneSplit + EntryCheckNoExtension)

**Status:** C1 + C2 SHIPPED 2026-12-23: C1 `c8eb5a79` (the live stretch check, G-40 / F-374; build spec from the planner, owner OQ1–OQ3 as recommended; Opus SHIP, 0 blocking), C2 `146d9ea5` (wording: the vacuous zone condition and the pullback advice gone, the EntryRuleZoneSplit parity test; Opus FIX-FIRST then SHIP). Live: Stretch tile seen on 📈 Analysis 2026-12-23; the cron leg's first run is the Thu 12-24 09:45 scan. Retire reads on or after 2027-02-15 / 2027-03-31 / 2027-06-30 (rule E6 below). Earlier: C0 SHIPPED `c75d2db8` (pushed 2026-12-21 20:42 ET) and RUN 2026-12-21 ~20:45 ET on `C:\tmp\enter_now_2026-12-15.csv` (177 episodes, 59 tickers, 0 with missing history): **pick = 3.5 (not enough data)**, by the pre-registered rule. At 3.0 one episode (1 ticker) was stretched, below the 15-episode / 5-ticker floor; at 3.5 none. Clear cells: 30-session beat SPY 42.7% (96 episodes, 53 tickers) at 3.0, 42.3% (97 / 53) at 3.5. The single 3.0 hold would have waited for a +14.83% rise before it came back under 3.0. The prior-close cross-check changed no verdict. So `ENTRY_STRETCH_MAX_ATR` = 3.5 when C1 ships; in this sample it would have held no Enter Now call. **Owner 2026-12-21 ~20:55 ET, "as recommended": build B3 with the stretch leg at 3.5 as planned** (its job is the typed-in name on 📈 Analysis / 🔍 Research a Stock after a run-up, which this Watchlist-only sample can't measure; it cost no Watchlist buy here), with the two wording fixes (GrowThesisWaitForPullback, ZoneConditionVacuous). B3 starts after lane A's 1b C1c. Earlier: C0 (readout, unwired) built 2026-12-21, lane B. The C0 pre-registration below was written and approved by the owner ("as recommended", 2026-12-21 ~20:10 ET) BEFORE any stretch figure was computed. Never move it after data is seen. C1 / C2 (the live stretch check, `ENTRY_STRETCH_MAX_ATR` in `constants.py`, G-40) wait for lane A's batch 1b C1c (docs/plans/two-lane-split.md, B3).

The design and its adversarial check are in [lane-b-design-risk-check.md](lane-b-design-risk-check.md) §4 (owner approved E1–E11 "as recommended", 2026-12-21). In short:
- **No zone leg.** The entry zone is built around the current price (`targets.entry_zone`), so "the price is in the zone" is always true. EntryRuleZoneSplit closes with a parity test pinning `in_zone or near_zone` (E1).
- **One stretch leg.** stretch = (price − SMA20) / ATR14, both from COMPLETED daily bars ("as of the last close", E2), against the live price. stretch strictly above `ENTRY_STRETCH_MAX_ATR` holds a not-held entry. ATR ≤ 0, or too little history, reads as `stretch_unread`, never as clear.
- **One lane rule (E4).** Stretch applies only outside 🏠 Grow Today's lane (`entry_rr_hold.in_lane`; unknown means it applies), on every surface: 📋 Watchlist (app and cron), 📈 Analysis, 🔍 Research a Stock, redeploy. Grow Today itself is unchanged until stretch has its own readout there.
- **Placed last** in `entry_eligibility.DEFAULT_CHECKS`, after `check_trend`, so while the S&P 500 trend hold binds, G-37, the trend banner and Bought while held are unchanged.

## C0: the step-0 readout (read-only, nothing wired)

**Files (new only):**
- `stock_analyzer/entry_stretch.py`: the pure stretch measure. The live check (C1) uses this same function, so the readout measures exactly what goes live.
- `stock_analyzer/entry_stretch_readout.py`: pure aggregation and the pre-registered pick.
- `scripts/entry_stretch_readout.py`: reads the CSV, downloads prices, prints the report.
- `tests/test_entry_stretch.py` and `tests/test_entry_stretch_readout.py`.

**Input:** the Enter Now base-rate export `C:\tmp\enter_now_2026-12-15.csv` (written by `scripts/enter_now_regime_readout.py --csv`): 1,241 Enter Now calls, 177 episodes, 59 tickers, 2026-09-10 to 2026-12-15, each with `alpha_10` / `alpha_30` (stock minus SPY, close to close from the call date). No database is read; prices come from one Yahoo download.

**Pre-registered 2026-12-21, before any data was seen (owner Q1–Q3 "as recommended"):**
1. **Population.** One episode = the CSV's `episode_id`; its FIRST call (earliest `rec_date`) carries the episode's stretch and its `alpha_30` / `alpha_10`. An empty alpha = not matured, and the episode is in neither cell at that horizon.
2. **Price at the call (Q1).** The call-day OPEN stands in for the live price, because the 09:45 ET email decides near the open. The prior close is reported beside it as a cross-check only and never feeds the pick.
3. **The measure.** History = the same 6-month, dividend-adjusted daily frame the app reads (`data.fetch_price_history` → `orchestrator.get_history`, default `period="6mo"`; the yfinance provider's `price_history` calls `Ticker.history` with yfinance's default `auto_adjust=True`; C1 must confirm each live caller's frame, Q8), cut to bars dated on or after rec_date − 6 calendar months. Then `held_stop.completed_bars(df, rec_date)` (bars before the call day), SMA20 = `indicators.sma(close, 20)` and ATR14 = `indicators.atr(high, low, close, 14)` at the last completed bar. A frame with fewer than 20 completed bars, a NaN SMA or ATR, or ATR ≤ 0 is UNREAD: counted and reported, in neither cell.
4. **Candidates.** 3.0 and 3.5 only. 2.5 is not considered: it would hold more buys, and the owner's rank rule puts not losing buying opportunities first (Q2).
5. **Cells.** At each candidate, an episode is "hold" when stretch > candidate (strictly) and "clear" otherwise. Cells are judged with `enter_now_readout.go_live_check`'s floors: at least `GATE_LEDGER_FIRM_CALLS` (15) episodes and `GATE_LEDGER_MIN_TICKERS` (5) distinct tickers in EACH 30-session cell.
6. **The pick (Q2).** `ENTRY_STRETCH_MAX_ATR` = 3.0 only if, at 3.0, both 30-session cells clear the floors AND the hold cell's beat-SPY share (alpha_30 > 0) is strictly below the clear cell's. In every other case (not enough data, equal, or higher) it is 3.5 (owner E3: the loosest value, buys first). The value is fixed when C1 ships; rows from before the ship date never count toward a later retire read.
7. **Reported, never part of the pick:**
   - the 10-session cells and each cell's median alpha;
   - the prior-close cross-check;
   - the cost of waiting for each held episode: the % move from the call-day open to the open of the first later session whose stretch (same measure, as of that day) is at or below the candidate, and how many never came back within 30 sessions;
   - how many episodes and tickers had no or too little history;
   - a single-regime caveat: the whole sample is Sep–Dec 2026, one market regime.
8. **Known approximations, named:** the open is not the 09:45 price; today's download re-adjusts past closes for dividends paid after the call (small); a split inside the 20-day window is reflected the way yfinance adjusts it.

**Retire rule after ship (E6):** retire the stretch leg if, at a read meeting the same floors, the held cell's beat-SPY share is not below the clear cell's (rule A's retire rule; no ±15 pp dead zone).

**Run:** `python scripts/entry_stretch_readout.py C:\tmp\enter_now_2026-12-15.csv`. The lead runs it once after the C0 commit, and the result goes into this file's Status. No Opus review: nothing is wired into a decision, and no `_GATE_FILES` member changes.

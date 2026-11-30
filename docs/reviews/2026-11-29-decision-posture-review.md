# Decision-posture review — 2026-11-29

**Status:** read-only review at `f5707e36`, 2026-11-29 evening. The owner asked for a look back at logical gaps, missing connections and disconnected insights that affect how the app **decides** (not just informs), including owner rulings that may have cut against that. Unlike the 11-26 / 11-28 decision-leak sweeps (one surface × one check), this review looks at the **policy frame**: which of the measured money drivers reach a decision at all. New rows in `docs/bug-register.md`: **ReentryWashSale**, **CumulativeExposureCap**. Everything else below already has a row or a queue item, named in place. **Owner answered Q1–Q5 on 2026-11-29 (§7) and agreed the build order in §6.**

**Verification:** every file:line and constant below was re-read by the lead at `f5707e36`. Figures marked with a date come from the named earlier measurement and weren't re-measured here.

---

## 1. Headline

Since 2026-11-25 the Tier 0 / sweep batches made each gate correct and consistent: one buy check on every buy surface, one sell per name, fail-closed on unread inputs. The money, though, was lost through **leverage, one high-beta theme and short holds** (`project_loss_attribution_2026_10_19`; the 2026-11-15 strategic review), and those three, plus the **market regime**, are still either awareness only or deferred. The app decides well inside a frame that nothing checks.

## 2. Leverage informs but never decides; the caps don't add up

- **Awareness only by design.** `MARGIN_MAINTENANCE_RATE` 0.25, `LEVERAGE_REFERENCE_TARGET` 2.0, `LEVERAGE_GIVEBACK_DRAWDOWN_PCT` -10.0 and the giveback operational values are "read by no gate" (`constants.py` 142-156); `judgment_synthesis.py` ~333 calls `_leverage_cache` "read-only, never gates" by house policy. Evidence that leverage is the multiplier: 3.73× on 2026-09-30, 2.4% from a margin call (Q3 review); the week to 11-22 holdings ≈ -7.7% vs SPY -8.6% became -20.1% of equity at ~2.6× (bug register EnterNowInProtect; CLAUDE.md LeverageLimits).
- **No cap on the running total (new row CumulativeExposureCap).** `DAILY_NEW_POSITION_BUDGET_PCT` = 40.0 % of net capital per trading day (`constants.py` 170) is "not a leverage gate (sizing only)". Every other limit is per name (`SINGLE_NAME_CEILING` 15.0, `NET_CAPITAL_POSITION_CAP_PCT` 25.0), per sector (`SECTOR_CEILING` 35.0) or per day. A few full-budget days can add more than the whole net capital in borrowed buys and no rule objects.
- **The sector cap has no net-capital twin.** `SECTOR_CEILING` is on the gross book; at 3.15× (2026-08-23 measurement) a sector at the cap was ~100.9 % of the owner's capital. F-255 gave single names a net-capital cap; sectors never got one.
- **A cash floor that only displays.** `REGIME_CASH_FLOOR_PCT` (5 / 5 / 10 / 15 / 20 by regime, `constants.py` 117) is diagnostic only (`regime_targets.py`), on an account that carries a margin debit.
- **A parked ruling whose premise lapsed.** Margin option (c), recalibrating the gate denominator to net capital, was parked 2026-08-25 because the owner planned to exit three legacy over-cap positions, "expected to self-resolve" (`project_margin_maintenance_blindness`). The leverage didn't resolve. The stated reopen trigger ("over-cap list grows instead of resolving") watches the list, not leverage, so it can't fire on what went wrong.

**Where it belongs:** LeverageLimits (11-28 order step 6). Fold CumulativeExposureCap, the sector net-capital twin, the cash floor and the option (c) premise into its planner pass.

## 3. Buy signals don't have to prove themselves; tightening rules do

- **The regime read drives sells only.** `exit_advisor.risk_off_regime` (S&P below its 200-day average, or VIX ≥ `RISK_OFF_VIX_LEVEL` 25.0) is read by no entry path: there's no `risk_off` / `entry_regime` read in `entry_eligibility.py` or `watchlist_advisor.py`. In `daily_briefing.py` it reaches only the held de-risk / full-exit sell paths. Entries are held only by a one-day S&P move (`MARKET_TONE_BEAR_PCT` -0.5, `constants.py` 369). So "trim high-beta" and "Enter Now" can show on the same day (EnterNowInProtect (2)).
- **"In the entry zone" is near-always true.** `targets.entry_zone(current_price, atr_val)` (`targets.py` 72) builds the band around today's price and is compared with that same price, so Enter Now in practice = composite + R:R (EnterNowInProtect (4); Zone).
- **R:R improves as a stock falls.** The target holds while the price drops, so the ratio rises; a flat +10 % placeholder target clears `RR_ENTRY_MIN` 2.0 whenever the ATR stop is ≤ about 5 % (PlaceholderTargetRR). Together: the buy signal strengthens in a selloff.
- **Asymmetric evidence bars.** The composite has no measured Enter Now base rate yet (Waiting list, ~Nov 2026) and still issues buys. The trend hold (rule A, `entry_regime.py`, C1 built) may hold nothing until its hold cell beats SPY at least `ENTRY_REGIME_GO_LIVE_MARGIN_PP` = 15.0 pp less often than the pass cell per episode at 30 sessions (`constants.py` 750; first read ~12-15, confirm ~2027-01-07). The analyst rating-change trim waits for its readout (~May 2027). That is the proof standard for **loosening** a rule, applied to rules that only **tighten**, against the stated posture "when in doubt, recommend nothing rather than recommend wrongly" (`requirements.md` §2A).
- **Measurement caveat if the trend hold goes live:** a live hold stops new Enter Now calls landing in the readout's hold cell. The gate must ledger every suppression (as G-06 does; its ledger is how the -10.09 % "saved" figure was measured, `gate-suppression-ledger.md`), and the pre-registration change must be dated in `entry-regime-check.md` §4.

## 4. The stated horizon is medium-to-long; the machinery runs short

- **Holding period.** Measured median hold ~7 days vs the stated "medium to long term"; Q3 4–7 day holds -$1,489, 8+ day holds +$1,988 (2026-11-15 strategic review §3). 57 wash sales on the 11-15 scorecard (owner screenshot).
- **No re-entry hold after a sale (new row ReentryWashSale).** Adds have a 10-day cooldown (`ADD_WINNER_COOLDOWN_DAYS` 10, `constants.py` 510, G-24). After a SELL the only block is same-day (`sold_today.tickers_sold_on`, `sold_today.py` 39, read by `entry_eligibility.check_journal`). A name stopped out on Monday can be Enter Now on Tuesday.
- **Wash sales are caught only after the fact.** `tax_advisor.wash_sale_risk` (~408) is the BEFORE side at sell time, awareness only, never blocks a sale; `wash_sale_violation_after_harvest` (~452) only reports. No buy surface checks for a loss sale inside `TAX_WASH_SALE_DAYS` (30, `constants.py` 1967).
- **Many sell triggers, no turnover budget.** Stop, deterioration, weak-large, earnings week, sector cap, Tune-up beta, macro and risk-off can each issue a trim. Batches 3 / U6 made it one sell per name per day; nothing limits how often trading happens. The engine's own exits sold early (post-exit +13.8 pp vs SPY, 22 engine-called sells, My Edge 2026-10-19; standing conclusion: don't retune the ladder).
- **Two trim rules disagree.** Single-name trims assume the proceeds are reinvested; the sector Hard Cap trim keeps them as cash (TrimCashBasisSiblings, owner: later).
- **Where it belongs:** the strategic review's §4.2 "hold to your own horizon" (P1, deferred to ~2027-02-15). ReentryWashSale is its cheapest piece and fits the shared buy check now (§5).

## 5. Owner rulings worth a second look

The pattern: on 2026-11-28 and in most U-lists the owner took every default. Defaults are written by the planner or the lead, so review stays inside the author's framing. These lean against the owner's later fail-closed rule (entry-fail-closed U1: a buy check that couldn't run holds the buy):

- **CorrNoneProceeds (open owner call):** when correlation can't be built at all, Grow Today adds proceed with a caption (cluster-add-gate D4 / F-290). That is a check that didn't run. Lead recommends hold.
- **Leverage "depends on the trade" (2026-11-15):** the lead's reconciliation (market + runway set the account limit; setup strength never raises it) isn't confirmed yet. The 10-12 week losers were ~10 separate setups in one theme.
- **Zone parked "until the Enter Now base-rate readout":** that readout measures composite + R:R, not the zone (§3), so it can't settle the zone question.
- **Sell checks that couldn't run still read clear (sell-check 3C "later"):** ConcTrimsRiskNone, YoungUnprotected, DetSpyFail-Home, SignalsClearOnUnchecked. The buy side got C0–C6 fail-closed; this sell-side set didn't.

Smaller disconnects, all already open in the register: InformOnlyLabels ("✅ Normal Entry Conditions", Scanner "Strong Buy" carry no buy gate), N-C (Grow Today adds have no G-07 macro check; Batch 4 fixed only the redeploy headline), NewsWatchStopAdvice ("tighter stop" when the stop is already at the price).

## 6. Build order (agreed 2026-11-29) and why

Three of the four fixes land in the one shared buy check: `entry_eligibility.entry_check` (~393) runs `DEFAULT_CHECKS` (~372: "a future check is one function above plus one entry here") for Grow Today (`daily_briefing.py` ~1175), 📈 Analysis (`entry_eligibility.py` ~974), the redeploy headline (`redeploy_buy_check.py` ~410) and 📋 Watchlist (`watchlist_advisor.py` ~881). The leverage buy leg lands in the daily budget room (`effective_capital.reconciled_basis`, read by `budget_view.py` ~177 / ~733 / ~895 and `headless_alert_engine.py` ~1947), which already reaches every sized surface and the emails.

| Step | Contents | Lands in | Size (vs Batch 4 `a662be76`: 29 files, +2,087 lines, 1 FIX-FIRST) |
|---|---|---|---|
| 0 | One owner sitting, Q1–Q5 below | — | — |
| A | Trend hold live (rule A) + ReentryWashSale + CorrNoneProceeds hold; optional one-number leverage stopgap | `entry_check` new checks; Grow Today add path | ≈ one Batch 4; one planner, one build, one Opus review, one commit |
| B | LeverageLimits buy leg (limit by tone / risk-off / drawdown, runway floor; folds §2) | daily budget room | medium–large; planner runs during A's build; owner values table; own commit |
| — | Batch 5b (OvernightCaches) stays next after B; same app.py areas as A, so not in parallel with it | | |
| C | LeverageLimits sell leg (reduce-leverage Act Today card + email) | new decision surface | large; after B is seen live |

**Keeping test / commit cycles down:** this filing is docs-only (no suite input, so no pytest at commit and pre-push is skipped). A's spec lists every sibling site and the time-context matrix up front (Batches 3 and 4 each needed one FIX-FIRST for exactly that). The implementer runs targeted tests during the build; the full suite runs once via the pre-commit hook, after office hours. Docs (constants rows, F-ID / G-ID, the `_GATE_FILES` reason, User Guide, shipped log) go in the same commit, with one `_SYNTH_SCHEMA_VER` bump per batch. Split item 2 out only if the reviewer asks.

## 7. Owner questions

- **Q1 Trend hold:** go live now, tightening-only with a suppression ledger and a dated pre-registration amendment, or wait for the ~12-15 read?
- **Q2 Re-entry hold:** how many trading days after a sale? After every sale or only a loss sale?
- **Q3 Wash sales:** hold a re-buy within 30 days of a loss sale, or warn only?
- **Q4 CorrNoneProceeds:** hold the add or keep the caption?
- **Q5 Leverage stopgap:** one ceiling now (no new sizes above N× leverage), and which N? The full values table waits for B's planner output.

**Owner answers, 2026-11-29 (AskUserQuestion; options as offered):**
- **Q1 → go live now.** Rule A holds Enter Now / Grow Today picks on S&P 500 Weakening / Falling days, with a visible banner; every held call is ledgered; dated amendment to the `entry-regime-check.md` §4 pre-registration; retire it if the ~12-15 / ~2027-01-07 reads go against it. (Not chosen: banner only; wait for the read.)
- **Q2 + Q3 (asked as one question) → first answer: hold 30 days after a loss sale. REVISED by the owner the same evening → warn, then measure.** The owner asked why (a name like DELL can fall and come back a week later with a gain). Lead's correction: the wash-sale rule only DEFERS the loss (it is added to the new shares' cost basis and comes back when they are sold; the timing cost matters mainly across a tax year-end), and the re-buy evidence was about holding period, not re-buys after a loss sale, which is unmeasured, while a hard hold certainly misses rebounds. So batch A adds a buy-card note ("sold at a loss on DATE; buying now defers the $Y loss to the new shares"), no hold, plus a read-only readout of the journal: re-buys within `TAX_WASH_SALE_DAYS` of a loss sale vs SPY. A hold is decided from that readout. (Not chosen: keep the 30-day hold; a short hold only after an app-stop exit.)
- **Q4 → hold the add** when correlation couldn't be measured, with a banner; it clears on the next good read (CorrNoneProceeds).
- **Q5 → hold all new-position sizes above 3.0× account leverage** until LeverageLimits lands. This is a ruin guard (2026-09-30 was 3.73×), likely inert at the ~2.6× of the week to 11-22. Q5 was the one question offered with no recommended option.

**Design points the planner must settle (not owner values):** which leverage figure the 3.0× stopgap reads (journal vs Robinhood, `effective_capital`'s lower figure, freshness; unread = hold, per U1); whether a held stopgap is an abstention or a ledgered gate; whether "loss sale" is per lot (FIFO) or per sale; the trend label's as-of session on each surface (premarket, 09:45 / 11:30 emails); new gate ids, `constants.py` names (owner values above) and the `_GATE_FILES` reason lines.

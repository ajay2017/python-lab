# Young listing policy: what a newly listed stock switches off, stated before the buy (YoungListingPolicy)

**Status:** DESIGNED 2026-12-29 (lane C planner Opus 5.5; three Opus adversarial rounds; lane A wording review). Owner answered Q0–Q4 as recommended on 2026-12-29. **C0 BUILT 2026-12-29**: `stock_analyzer/listing_age.py` + `stock_analyzer/young_listing.py`, pure, unwired, in Opus review. C1–C4 not started.

Register row: YoungListingPolicy (`docs/bug-register.md`). It folds AnalysisHighBetaWarnNeedsPortBeta. Due before the next IPO buy, or an ANT add past about 11% of the book.

## Why

The app never scores a newly listed stock. Its composite is withheld below `TECHNICAL_MIN_BARS` (50) bars, so every young-listing buy is an override.

Before this design, nothing told the owner before the buy what such a holding switches off, or for how long. Each item below is anchored on the name's first close, d0, and counted in NYSE sessions:

| What switches off | Until | Depends on size? |
|---|---|---|
| The correlated-group check: while any holding has fewer than `CORR_MIN_OBS_TRUSTED` (20) shared daily returns, the worst case is the whole book, so every other app buy and add reads "no decision" (`group_cap.py` ~538-540, ~563-568) | d0 + 21 sessions | No |
| No automatic stop (unless a manual one is set) | `HELD_STOP_MIN_BARS` (15) completed bars: d0 + 15 | No |
| No composite verdict, and the trend-break exit can't assess it | `TECHNICAL_MIN_BARS` / `DETERIORATION_TREND_MA` (both 50) bars: d0 + 49 | No |
| Portfolio risk (book beta) unmeasured once the window-averaged unmeasured share passes `PORTFOLIO_RISK_UNMEASURED_MAX_PCT` (10.0) (`risk_window.py` ~290-335): G-06 holds high-beta buys, the risk-off de-risk check can't rank | depends on weight and on other late holdings | Yes |

The planner computed the size-dependent row on 2026-12-29 from the live coverage. ANT is counted but late, so it already took about 4.27 points of the 10% allowance, falling about 0.04 points per session. For an IPO bought then on its first day:
- up to about 5.8% of the gross book stays measured;
- a 10% override stays unmeasured to about its 35th return;
- a 15% override stays unmeasured to about its 57th return.

These figures are that day's projection, not policy values. They change as the book changes.

## Owner decisions (2026-12-29, all as recommended)

- **Q0, no size.** No share count, dollar figure or % limit on any override page for a name whose verdict is withheld, until OverrideStarterSize opens. This keeps the 2026-12-19 ruling that a starter size on a greyed card turns a hold into a buy call. Leverage, not measurement, is the binding money limit.
- **Q1, a decision block, not a warning.** It goes on 📈 Analysis (the history-short branches, stock and fund), the 🏠 Research box and its 📄 Full report (the box decides once and passes the decision in), and the 📋 Watchlist data-unavailable card.
  - It opens with the decision, "Not a buy: its verdict is withheld until about {date}." For a held name it opens "No add today: …".
  - For a name not held, it continues "If you buy it anyway:", then the group, stop and trend-break lines.
  - It carries no size, no $, no % and no sell hint.
  - The 2026-12-04 advisory "warn, not block" note is replaced, because it broke the decide-not-inform rule.
  - The 🧾 Trade Journal leg is dropped: broker-synced buys arrive after the fill.
- **Q2, keep the whole-book group worst case** while any holding is unmeasured. This was the lead's C1 call, which the owner confirmed on 2026-12-21: "revisit with YoungListingPolicy before an IPO buy". The owner accepts the edge at exactly 20 returns (register row GroupThinAtYoungBoundary).
- **Q3:** delete 📈 Analysis's two beta hedges and their caption, and retire `TICKER_BETA_HIGH`.
- **Q4:** the after-buy risk and group notes say "can't be measured until about {date}", in the app's date format.

## Rules the build holds to

- **Stop clause.** For a held name it reads only 🏠 Home's own withheld entry (`port_df.attrs["score_withheld"]` from the fresh Home build).
  - Any other frame, a missing entry, an unknown stop state, or an unread manual-stop table gives "No decision on its stop on this page: 🏠 Home's Act Today states it."
  - It never calls `young_holding_stop.stop_state(None, None)`.
- **Dates.**
  - They are counted from d0 with the repo's NYSE calendar, never from the clock or a trade date.
  - Each follows its own check's convention: completed bars for the stop and the group check, a bar count that includes today's bar for the verdict and the trend.
  - A printed date is never earlier than today while its condition still holds. The verdict and trend dates can be today before today's bar exists (that bar is the 50th).
  - **C2 carry-over (Opus confirming round):** the 📋 Watchlist fund opening line ("…too short for the group, stop and trend checks") is false from 15 completed bars (the stop runs) and from 21 (the group check runs). Lane A rewords it before wiring, e.g. "Not a buy: the Watchlist gives funds no verdict ({bars} of {TECHNICAL_MIN_BARS} sessions so far)."

## Chunks

| # | What | Lane | Review |
|---|---|---|---|
| C0 | `listing_age.py` (dates, measured-again date) + `young_listing.py` (decision + text) + tests; both join `_GATE_FILES` | C | Opus |
| C1 | 📈 Analysis wiring | A | Opus |
| C2 | 🏠 Research box + 📄 Full report, 📋 Watchlist card | A | Opus |
| C3 | Delete Analysis's beta hedges; retire `TICKER_BETA_HIGH` | A | Opus |
| C4 | "until about {date}" on the after-buy notes (`risk_window`, `group_cap`) | B | Opus |
| C5 | Docs: requirements F-ID, User Guide, architecture constants table, shipped log | lead | none |

## Related rows logged 2026-12-29

SizedBuyBlindsBook, CompareWithheldPrefers, GroupThinAtYoungBoundary and BuyDayStopUncarried. Their severities are in `docs/bug-register.md`.

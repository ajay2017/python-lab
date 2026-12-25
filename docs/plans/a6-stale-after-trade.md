# A6: after a trade, state only the calls that still stand (StaleAfterTradeShowsDecisions)

**Status:** DONE 2026-12-25 (C1a → C12; F-372). Register row StaleAfterTradeShowsDecisions (M · money) closed 2026-12-25. Residuals are their own register rows (EcPlaybookFramePreTrade M · buy; JudgeOverallLineMissesPortfolioVeto M · wording; the A6-logged L rows).

## Why

After a logged trade, a page visited before 🏠 Home showed Home's pre-trade decisions under a disclaimer ("… below still describe the book from before your last trade … a check that can SUPPRESS a suggestion … Revisit 🏠 Home to refresh."). A disclaimer beside a decision breaks the top rule (the app decides, it does not inform), and a stale Reduce/Exit, trim or add can move money.

## Decisions (owner)

- **2026-12-21** (after an adversarial Opus check, `docs/plans/lane-b-design-risk-check.md` §2, Q1–Q6): per-call withholding in a new gate module `stale_withhold.py`; book-level calls and calls on touched names read "No decision"; untouched names keep their call; a touched name's stop exit is re-decided from the republished frame; macro entry holds are kept; no materiality threshold (Q3); Refresh builds Home and returns (Q4, with its loop guards).
- **2026-12-23, OQ1–OQ4, all as recommended** (after an adversarial Opus pass):
  - OQ1: 🔄 everywhere from one wording source; "Open 🏠 Home." where no button is drawn.
  - OQ2: narrow rule: a card is withheld only on a real cross-reference (covered_by; an under-reduce TIGHTEN_ONLY with no standing full exit; `covers_book`); a self-contained name-level sale stands as "at least N".
  - OQ3: targeted buy side: 📋 Watchlist ENTER_NOW stands (it self-builds after a trade); only its side lines that read pre-trade caches read "No decision"; 📒 Trade Journal keeps market-level holds and withholds the per-ticker book buckets; the 📡 ➕ Add for Diversification and the 📈 beta envelope get a current-book leg.
  - OQ4: kept with guards: the live 📈 stop-breach banner and the held stop level stay; a touched breach is re-decided only on a republished frame.
- **2026-12-24**: C9 U1 (delete the three 📋 Watchlist size hedges) and U2 (fix the pre-trade Grow-lane G-40 skip now); C8 (Playbook REDUCE stands after a trade; My Edge "No add from this tab"; fail closed).

## Design

`stale_withhold.book_state` compares 🏠 Home's memo (`book_sig` = `home_currency.holdings_signature`, ET date, epoch, the `_reduce_calls` stamp) with the live book and returns CURRENT, CHANGED (with `touched` / `sold`), UNREAD or OFFLINE. `filtered_brief` / `PartialRead` keep the calls that still stand; each surface reads them through `stale_withhold` (never the raw caches). `text(reason, noun=…)` is the one wording source. `banner` (C11) draws one page-top line and the one 🔄 Refresh from Home button above the tabs on every decision page; figure-only pages state only that their holdings predate the last change. `coord_freshness.decide_stale_banner` is the caption tier only.

## Chunks (each: planner where policy, red tests first, implementer build, Opus review; one commit each)

| Chunk | Surface | Commit |
|---|---|---|
| C1a | book_state core | `5d2299f1` |
| C1b | which calls still stand | `eb12b993` |
| C1c | cards that point at another card's sale | `d4e99661` |
| C2 | core app.py wiring, Refresh and return, sidebar badge | `4f6403e9` |
| C3 | dock digest line | `95fab82d` |
| C4 | 🧾 Summary + 🧑‍⚖️ The Judge | `5d86015d` |
| C5 | 📡 Signals | `4cbd8776` |
| C6 | 🥧 Portfolio Overview | `254567af` |
| C7a / C7b | 📈 Analysis / 🏠 Research | `ad9d9bc4` / `6748d9e2` |
| C8a / C8b | 🔔 Playbook / 🎯 My Edge, 🔗 Risk sector card, 🧾 Summary thesis | `c66a4795` / `9ceaff4e` |
| C9b | 📒 Trade Journal BUY confirm | `946fb459` |
| C9a-2 / C9a-1 | Grow lane from a current Brief / 📋 Watchlist side lines | `ff21b8f4` / `dfdf2263` |
| C10a / C10b | the real reason on 🔗 / 📡 / ⚖️; 🧾 Summary states each cause once | `211f9525` / `166d258c` |
| C11a / C11b | page-top banner; 🧑‍⚖️ overall line, 🔗 sector facts, offline wording | `ab5e137d` / `470768f3` |
| C12 | legacy accessors deleted, docs (F-372, this file, §4.0.2, User Guide) | `1e64e3d0` |

Working specs (lead's scratch, not in the repo): `c:/tmp/a6_handoff/a6_planner_spec.md` and the per-chunk `a6_c*_spec.md` files.

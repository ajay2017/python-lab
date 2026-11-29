# 📈 Analysis withholds the size on a fit hold — Batch 4b spec (AnalysisSizesHeld)

**Status:** SHIPPED 2026-11-29 (`fix(analysis)`; implementer Sonnet 5.5; Opus FIX-FIRST: funds have no sector, so the Watchlist gate held every ETF as "sector unknown" → funds now go through `beta_fit_gate.decide` only, as Grow Today's ETF lane; also the book beta is read only from a FRESH `_port_risk_cache`; confirming round SHIP). Was: SPEC 2026-11-29 (lead, Opus 5.5). Owner decision: Batch 4 plan Q1 (2026-11-29, default taken): 📈 Analysis shows no share count for a not-held Buy that G-05 / G-06 / an unknown or unpriced sector holds; the Gate-check tiles stay. One commit, `fix(analysis):`, Build = implementer, Opus review. Source row: bug register AnalysisSizesHeld (sweep 2026-11-28 #15).

## Problem (HEAD a662be76)

`entry_eligibility.analysis_entry_decision` (~960) runs only stale / tone / macro / news / earnings / journal. The 📋 Watchlist's portfolio-fit holds come from `watchlist_advisor._portfolio_risk_gate` (~143), which Analysis never calls, so for a not-held Buy:
- a sector at or above `SECTOR_CEILING` shows a red ✗ "Sector cap" tile (app.py ~29493) while the size still prints;
- a G-06 breach (book β > `PORTFOLIO_BETA_CEILING`, ticker β > `TICKER_BETA_CRITICAL`) prints the size plus a "consider 50–60%" warning (app.py ~29670);
- an unclassified sector, a holding in the sector that couldn't be priced (only a "—" tile, owner QA2 at the time), holdings / beta that couldn't be read: the size prints.

## Rule

For a **not-held** Buy / Strong Buy (the path where `analysis_entry_hold` sets `entry_checked=True`), on a book that could be read (`_an_holdings_state` "ready" or "flat"; "unknown" already withholds every size), apply the **same** hard holds the Watchlist applies, by calling the Watchlist's own function (parity, not a copy):

| Watchlist kind | Hold on Analysis | Clears when |
|---|---|---|
| `sector` (G-05) | "{Sector} is already {w:.0f}% of your book, at or above the {SECTOR_CEILING:.0f}% sector cap" | "when {Sector} is back under {SECTOR_CEILING:.0f}% of your book" |
| `sector_unknown` | "its sector couldn't be classified, so the sector cap couldn't be checked" | "when its sector can be identified" |
| `beta` (G-06) | "your book's beta is {pb:.2f} (over {PORTFOLIO_BETA_CEILING:.1f}) and this name's beta is {tb:.2f} (over {TICKER_BETA_CRITICAL:.1f})" | "when your book's beta is back at or under {PORTFOLIO_BETA_CEILING:.1f}" |
| `fit_unknown` | "your holdings couldn't be loaded or priced, so how it fits your book couldn't be checked" | "at the next 🏠 Home build that can read them" |
| `fit_unpriced` | `sector_unpriced.decide(...)["reason"]` (lane "watchlist") | that module's own clears text |
| `beta_unknown` | "the portfolio-beta check couldn't run: {why}" (same why as the Watchlist, plain text) | "at the next 🏠 Home build that can read it" |

Soft concerns (severity "soft") change nothing. Held names (adds) are untouched (Grow Today's call, F-310). A sold-today / unpriced-self / holdings-unknown decision is untouched (they already withhold).

Texts are plain (no `**`, no `$`), because `analysis_hold_banner` renders into raw HTML through `safe_html`. Every threshold is formatted from `constants.py`; no comparison in app.py.

## Build

1. `stock_analyzer/watchlist_advisor.py`: public `portfolio_fit_hold(ticker_beta, portfolio_ctx, ticker=None) -> dict | None` = `_portfolio_risk_gate(...)` when its severity is "hard", else None. No behaviour change to the Watchlist.
2. NEW gate module `stock_analyzer/analysis_fit_hold.py` (pure, no clock, never raises; `_GATE_FILES` +1 = 143 with a review-policy reason):
   - `portfolio_ctx(sctx, beta_fit) -> dict`: the Watchlist-shaped context (`sector_of_ticker` = sector if classified else "", `sector_weight_pct`, `sector_classified`, `sector_label_source`, `sector_provider_label`, `portfolio_beta`, `fit_state`) from a `sector_fit.sector_gate_context` result and `redeploy_buy_check.beta_fit_inputs(...)`. No high-alert / grow-sector keys (soft only).
   - `hold(gate, *, sector, portfolio_beta, ticker_beta, unpriced) -> dict | None`: maps a hard gate to `{"check": "fit_" + kind (or kind if it already starts with fit_), "reason", "clears_when", "gate_value"}` with the table's plain texts.
   - `apply(decision, *, ticker, bundle, sctx, beta_fit, holdings_state) -> dict`: returns a NEW dict. Only when `decision["entry_checked"]` is True and `holdings_state` in ("ready", "flat"): call `watchlist_advisor.portfolio_fit_hold((bundle.get("risk_metrics") or {}).get("beta"), portfolio_ctx(...), ticker)`; on a hard result: if `offer_size` was True → `offer_size=False`, `hold` = the fit hold, `holds` = [fit hold], `reason_if_no_size` = its reason; if the decision was already held → append the fit hold to `holds` (binding unchanged, so the banner lists it under "Also:"). Any exception → `offer_size=False`, `hold` = {"check": "fit_check_failed", "reason": "the portfolio-fit check couldn't run", "clears_when": "when the page reloads"}. Not entry_checked / other states → the decision unchanged.
3. app.py 📈 Analysis, after the holdings / unpriced / held / sold-today loop (~27925-27950): when `_an_holdings_state != "unknown"`, compute `_an_beta_fit = redeploy_buy_check.beta_fit_inputs(_get_or_offline(st.session_state, "_port_risk_cache"), _an_last_held, _an_pdf)` once, and for each ticker NOT in `_an_held_set` and NOT in `_an_unpriced` set `_an_entry[_t] = analysis_fit_hold.apply(...)`, reusing the `sector_gate_context` result already computed per ticker in the loop above (keep it in a dict, e.g. `_an_sctx_by`). Everything downstream already keys on `offer_size` (asks, `_an_sizing`, scorecard "Shares" via `analysis_shares_label`, Detailed Analysis, export, single-ticker banner).
4. Wording sweep (render-only): the Detailed Analysis caption "No position size is offered while the entry check holds this name back (see the banner above)." → "…while a buy check holds this name back…" ; confirm `analysis_shares_label` and `analysis_hold_banner` read a fit hold correctly (the banner's "📋 Watchlist applies the same check." is true: same function). Gate-check tiles unchanged (owner: tiles stay); the beta-envelope warnings render only beside a size, so they disappear on a G-06 hold by construction — verify.
5. Tests (`tests/test_analysis_fit_hold.py`): every hard kind withholds; soft-only (sector at `SECTOR_ELEVATED`, β just under the ceilings) keeps the size; boundaries: sector `SECTOR_CEILING` − 0.01 sized / exactly `SECTOR_CEILING` held; book β 1.4 / ticker 2.5 sized, 1.41 / 1.81 held, 1.41 / 1.8 sized; held decision gets the fit hold in `holds` with binding unchanged; held name (add) untouched; holdings_state "unknown" untouched; exception → withheld; no `**` / `$` in any text; parity: for each kind the Watchlist's `_portfolio_risk_gate` and `apply` agree on hold vs no hold over the same ctx; AST pins: Analysis calls `analysis_fit_hold.apply` for not-held tickers with `beta_fit_inputs` built from `_port_risk_cache` via `get_or_offline`; `watchlist_advisor.portfolio_fit_hold` is the only route to `_portfolio_risk_gate` outside watchlist_advisor. Grep tests/ for any pin on the old caption.

## Docs (lead, same commit)

requirements: F-307 / F-310 / F-43b notes + G-05 / G-06 / G-34 notes ("📈 Analysis withholds the size"); architecture module line + §; User Guide 📈 Analysis bullet; bug register AnalysisSizesHeld → Fixed; shipped log; CLAUDE.md queue + `_GATE_FILES` 143; review-policy line; this spec's Status.

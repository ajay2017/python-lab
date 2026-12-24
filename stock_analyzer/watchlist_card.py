"""The one Watchlist card builder (BuyWindowSplit Part 2 C1a;
docs/plans/buy-window-part2-spec.md).

Every surface that decides a Watchlist name builds the card through `build_card`, so the cron
(`headless_alert_engine.compute_watchlist_entries`) and, from C1b, the 📋 Watchlist page and
🏠 Home read the same decision from the same inputs:

  build_card(ticker, bundle, *, port_df, portfolio_beta, fit_state, run_ctx, news_items,
             grow_lane, group_read, soft=None, sector_ctx=None)
      the sector context (`sector_fit.sector_gate_context`) -> the portfolio context ->
      `entry_eligibility.watchlist_ticker_ctx` -> `watchlist_advisor.build_watchlist_recommendation`
  lane_read(grow, today)
      the cron's copy of the budget cache 🏠 Home publishes (moved here from
      `headless_alert_engine._grow_lane_cache`, which stays as a thin alias)

Pure: no clock, no streamlit, no I/O. Exceptions propagate exactly as the inline code's did:
each caller keeps its own try / except around the call.
"""
from __future__ import annotations

from stock_analyzer.entry_eligibility import watchlist_ticker_ctx
from stock_analyzer.sector_fit import sector_gate_context
from stock_analyzer.watchlist_advisor import build_watchlist_recommendation

# The soft-caution keys a caller may supply through ``soft`` (the page does; the cron does not).
_SOFT_KEYS = ("active_high_risk_alerts", "grow_today_sectors", "grow_today_sector_tickers")


def build_card(ticker, bundle, *, port_df, portfolio_beta, fit_state, run_ctx, news_items,
               grow_lane, group_read, soft=None, sector_ctx=None) -> dict:
    """One Watchlist card for ``ticker``.

    ``sector_ctx``: a `sector_gate_context` result the caller already computed (the cron needs
    its sector for its own map and computes it OUTSIDE its try, so a failure there propagates as
    it always did); None computes it here from ``bundle["sector"]`` and ``port_df``.

    ``soft``: optional dict supplying the soft-caution keys the page passes
    (``active_high_risk_alerts``, ``grow_today_sectors``, ``grow_today_sector_tickers``). None =
    the cron's values: an empty list, an empty set and the third key absent.
    """
    if sector_ctx is None:
        sector_ctx = sector_gate_context(
            ticker, bundle.get("sector") if isinstance(bundle, dict) else None, port_df)
    pctx = {
        "sector_of_ticker":    sector_ctx["sector"] if sector_ctx["classified"] else "",
        "sector_weight_pct":   sector_ctx["weight_pct"],
        "sector_classified":   sector_ctx["classified"],
        "sector_label_source": sector_ctx["label_source"],
        "sector_provider_label": sector_ctx.get("provider_label"),
        "portfolio_beta":    portfolio_beta,
        # entry-fail-closed C2a: an unread book HOLDS the name (the advisor's
        # fit_unknown / beta_unknown abstentions); an empty book is "flat".
        "fit_state":         fit_state,
        # NOT replicated headlessly -- these are session-only Risk Advisor /
        # Grow Today state, not part of any headless computation. Omitting
        # them only weakens the SOFT-caution legs of _portfolio_risk_gate;
        # the HARD sector/beta breach checks (the ones that can downgrade
        # ENTER_NOW to NEAR_ENTRY) are unaffected. The page supplies them via ``soft``.
        "active_high_risk_alerts": [],
        "grow_today_sectors":      set(),
    }
    if isinstance(soft, dict):
        for k in _SOFT_KEYS:
            if k in soft:
                pctx[k] = soft[k]
    entry_ctx = watchlist_ticker_ctx(
        run_ctx, sector=sector_ctx["sector"],
        classified=sector_ctx["classified"], news_items=news_items, grow_lane=grow_lane)
    return build_watchlist_recommendation(
        ticker, bundle, portfolio_ctx=pctx, entry_ctx=entry_ctx, group_read=group_read)


def lane_read(grow, today) -> dict:
    """The cron's copy of the budget cache 🏠 Home publishes (`budget_view.postpass`:
    ``day`` / ``grow_tickers`` / ``per_ticker``), built from the SAME `collect_candidates` call,
    so `entry_rr_hold.in_lane` reads the Grow Today lane identically in the app and here.
    ``grow_tickers`` None = no usable Grow Today dict ("unknown", never "no picks"); a built
    brief with no picks is ``[]``. Pure; imports lazily (an import cycle through
    `entry_eligibility`)."""
    from stock_analyzer import budget_view
    return {"day": today.isoformat(),
            "grow_tickers": (sorted({c["ticker"] for c in budget_view.collect_candidates(grow)})
                             if isinstance(grow, dict) else None),
            "per_ticker": {}}

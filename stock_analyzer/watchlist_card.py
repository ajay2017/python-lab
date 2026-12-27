"""The one Watchlist card builder (BuyWindowSplit Part 2 C1a;
docs/plans/buy-window-part2-spec.md).

Every surface that decides a Watchlist name builds the card through `build_card`, so the cron
(`headless_alert_engine.compute_watchlist_entries`) and, from C1b, the 📋 Watchlist page and
🏠 Home read the same decision from the same inputs:

  build_card(ticker, bundle, *, port_df, portfolio_beta, fit_state, run_ctx, news_items,
             grow_lane, group_read, soft=None, sector_ctx=None)
      the sector context (`sector_fit.sector_gate_context`) -> the portfolio context ->
      `entry_eligibility.watchlist_ticker_ctx` -> `watchlist_advisor.build_watchlist_recommendation`
  build_checked(ticker, bundle, *, ..., read_price_check, recheck_lane=True)
      `build_card` plus the page's two-pass price check (not wired yet; BuyWindowSplit Part 2 C4c)
  lane_read(grow, today)
      the cron's copy of the budget cache 🏠 Home publishes (moved here from
      `headless_alert_engine._grow_lane_cache`, which stays as a thin alias)

Pure: no clock, no streamlit, no I/O. Exceptions propagate exactly as the inline code's did:
each caller keeps its own try / except around the call.
"""
from __future__ import annotations

from stock_analyzer import group_cap, group_cap_surfaces
from stock_analyzer.asset_type import ASSET_TYPE_ETF
from stock_analyzer.entry_eligibility import watchlist_ticker_ctx
from stock_analyzer.sector_fit import sector_gate_context
from stock_analyzer.watchlist_advisor import build_watchlist_recommendation

# The soft-caution keys a caller may supply through ``soft`` (the page does; the cron does not).
_SOFT_KEYS = ("active_high_risk_alerts", "grow_today_sectors", "grow_today_sector_tickers")


def build_card(ticker, bundle, *, port_df, portfolio_beta, fit_state, run_ctx, news_items,
               grow_lane, group_read, soft=None, sector_ctx=None, price_check=None) -> dict:
    """One Watchlist card for ``ticker``.

    ``sector_ctx``: a `sector_gate_context` result the caller already computed (the cron needs
    its sector for its own map and computes it OUTSIDE its try, so a failure there propagates as
    it always did); None computes it here from ``bundle["sector"]`` and ``port_df``.

    ``soft``: optional dict supplying the soft-caution keys the page passes
    (``active_high_risk_alerts``, ``grow_today_sectors``, ``grow_today_sector_tickers``). None =
    the cron's values: an empty list, an empty set and the third key absent.

    ``price_check`` (XcheckBuyHold C1): `price_dispute_hold.ticker_input`'s result for this
    ticker, passed to `watchlist_ticker_ctx`; a disputed one makes an ENTER_NOW card ENTRY_HELD
    (the same hold 📈 Analysis and 🏠 Research apply). None = not wired (the cron).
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
        classified=sector_ctx["classified"], news_items=news_items, grow_lane=grow_lane,
        price_check=price_check)
    card = build_watchlist_recommendation(
        ticker, bundle, portfolio_ctx=pctx, entry_ctx=entry_ctx, group_read=group_read)
    return stamp_room(card, ticker, bundle, sector_ctx, group_read)


def stamp_room(card, ticker, bundle, sector_ctx, group_read):
    """ClusterWeightUncapped C5b: an ENTER_NOW card carries what the post-trade sector / group room
    needs (`cap_room.meta_of`): `sector` (the gate's own resolved sector, None when unclassified),
    `sector_exempt` True for an ETF (its entry carries no `asset_type`), and `group_room` (the
    group decision's stamp). The stamp comes from `decide_for` over the same read and bundle the
    advisor's last step decided with, a pure function, so it IS that decision; a decision that is
    not CLEAR (the advisor would have held the card) or any failure leaves `group_room` off, which
    reads as UNKNOWN downstream (the size is withheld, never sized past a cap). Other cards are
    returned as they are. A copy; the card is never mutated."""
    if not isinstance(card, dict) or card.get("action") != "ENTER_NOW":
        return card
    out = dict(card)
    out["sector"] = sector_ctx["sector"] if sector_ctx.get("classified") else None
    if isinstance(bundle, dict) and bundle.get("asset_type") == ASSET_TYPE_ETF:
        out["sector_exempt"] = True
    try:
        if isinstance(group_read, dict):
            d = group_cap_surfaces.decide_for(group_read, ticker, bundle)
            if isinstance(d, dict) and d.get("decision") == group_cap.CLEAR:
                out["group_room"] = group_cap.room_stamp(d, group_read.get("as_of"))
    except Exception:
        pass
    return out


def build_checked(ticker, bundle, *, port_df, portfolio_beta, fit_state, run_ctx, news_items,
                  group_read, held, lane_budget, budget_raw, allocs, today, read_price_check,
                  recheck_lane=True, sector_ctx=None) -> dict:
    """One Watchlist card with the page's two-pass price check (XcheckBuyHold C2), as a pure
    function: the 📋 Watchlist page's procedure and 🏠 Home lane's, in one place. Not wired yet
    (BuyWindowSplit Part 2 C4c-0 wires the page and Home). Pass 0 builds the card with no price
    read (the Grow lane read from ``lane_budget`` / ``allocs`` and the cached price holds in
    ``budget_raw``). Only a not-held name whose card reached ENTER_NOW / ENTRY_HELD pays one
    ``read_price_check(TICKER)`` call (it returns `price_dispute_hold.ticker_input`'s dict), and
    pass 1 rebuilds the card with that read, so a price dispute holds the name (ENTRY_HELD, no
    size). ``recheck_lane`` True (the page): the lane is re-read with the new price check, and a
    Grow Today name whose price agrees or can't be checked keeps its pass-0 card unchanged (the
    same object). ``recheck_lane`` False (🏠 Home's lane): the lane is not recomputed, a name in
    Grow's lane (``lane is True``) makes no price read at all, and any other name is rebuilt with
    the pass-0 lane and the read, call for call what Home does today. Raises whatever
    `build_card`, `entry_rr_hold` or ``read_price_check`` raise; each caller keeps its own try.
    """
    # imported here, as `lane_read` imports `budget_view`: keeps this module's load-time imports as they were
    from stock_analyzer import entry_rr_hold
    tk = str(ticker).strip().upper()
    held_set = ({str(h).strip().upper() for h in held}
                if isinstance(held, (list, tuple, set, frozenset)) else set())
    lane = entry_rr_hold.in_lane(
        ticker, lane_budget, allocs, today,
        price_held=entry_rr_hold.price_held_for(budget_raw, today, ticker, None, False))
    kw = dict(port_df=port_df, portfolio_beta=portfolio_beta, fit_state=fit_state,
              run_ctx=run_ctx, news_items=news_items, group_read=group_read, soft=None,
              sector_ctx=sector_ctx)
    card = build_card(ticker, bundle, grow_lane=lane, price_check=None, **kw)
    if not (isinstance(card, dict) and card.get("action") in ("ENTER_NOW", "ENTRY_HELD")
            and tk not in held_set and (recheck_lane or lane is not True)):
        return card
    pc = read_price_check(tk)
    if not recheck_lane:
        return build_card(ticker, bundle, grow_lane=lane, price_check=pc, **kw)
    lane2 = entry_rr_hold.in_lane(
        ticker, lane_budget, allocs, today,
        price_held=entry_rr_hold.price_held_for(budget_raw, today, ticker, pc, True))
    if lane is True and lane2 is True:
        return card
    return build_card(ticker, bundle, grow_lane=lane2, price_check=pc, **kw)


def lane_read(grow, today) -> dict:
    """The cron's copy of the budget cache 🏠 Home publishes (`budget_view.postpass`:
    ``day`` / ``grow_tickers`` / ``per_ticker``), built from the SAME `collect_candidates` call,
    so `entry_rr_hold.in_lane` reads the Grow Today lane identically in the app and here.
    ``grow_tickers`` None = no usable Grow Today dict ("unknown", never "no picks"); a built
    brief with no picks is ``[]``. ``price_held`` (XcheckGrowTodaySize C2): the sorted, upper-cased
    tickers Grow Today held this run because their two price sources disagree
    (`grow["price_held_picks"]`), as 🏠 Home's budget cache carries them, so `entry_rr_hold.in_lane`
    refuses such a name the Grow-lane exemption and the card applies the price check; ``[]`` =
    checked, none held; None = unknown (no Grow Today dict, or one without a `price_held_picks`
    list), never read as "none held". Pure; imports lazily (an import cycle through
    `entry_eligibility`)."""
    from stock_analyzer import budget_view
    price_held = None
    if isinstance(grow, dict) and isinstance(grow.get("price_held_picks"), list):
        price_held = sorted({str(it.get("ticker") or "").strip().upper()
                             for it in grow["price_held_picks"] if isinstance(it, dict)} - {""})
    return {"day": today.isoformat(),
            "grow_tickers": (sorted({c["ticker"] for c in budget_view.collect_candidates(grow)})
                             if isinstance(grow, dict) else None),
            "price_held": price_held,
            "per_ticker": {}}

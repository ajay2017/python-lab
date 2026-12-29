"""Regression tests for stock_analyzer/daily_briefing.py's Grow Today
add-to-winner suppression funnel, the Grow-Today-owns-every-buy contract
(overflow_picks / flat_day_held / unevaluated_leads / adds_paused; the
scanner-only buy-candidates lane was retired 2026-10-15) and the Review Before
Close weak-large-position flag.

_grow_today()'s add-to-winner block is the "mirror image" of risk_advisor's
single_name_concentration rec: risk_advisor flags an overweight STRONG
position (score >= WEAK_CONVICTION_SCORE) as a structural risk-limit issue,
while _review_list's weak-large flag catches an overweight WEAK position
(score < WEAK_CONVICTION_SCORE) as a conviction issue -- the two surfaces
partition cleanly on the WEAK_CONVICTION_SCORE boundary and must never
double-fire on the same ticker. These tests pin each suppression path in the
add-to-winner funnel (act-today, cooldown, risk-trim conflict, single-name
ceiling, drift-trim, deterioration WATCH) individually, since a refactor that
accidentally drops just one of six independent `continue` guards would be
invisible without a test targeting that exact guard.
"""
import re
from datetime import date

import pytest

from datetime import timedelta

from tests._held_stops import hs_for
from stock_analyzer.constants import (
    ADD_WINNER_COOLDOWN_DAYS,
    ADD_WINNER_MIN_GAP_PCT,
    COMPOSITE_BUY,
    DETERIORATION_TREND_MA,
    EARNINGS_OVERWEIGHT_TRIM_CEILING_PCT,
    EARNINGS_OVERWEIGHT_TRIM_PCT,
    LARGE_POSITION_WEIGHT_PCT,
    NEWS_SENTIMENT_NEGATIVE,
    SECTOR_CEILING,
    SECTOR_ELEVATED,
    SINGLE_NAME_CEILING,
    UNCLASSIFIED_SECTOR,
    WEAK_CONVICTION_SCORE,
)
from stock_analyzer.macro_calendar import HIGH as _MACRO_HIGH
from stock_analyzer.daily_briefing import (
    SIZING_FORMULA_VERSION,
    _act_today,
    _cross_reference,
    _dynamic_overweight_floor,
    _grow_today,
    _portfolio_tuneup,
    _position_size_for_render,
    _recently_added,
    _review_list,
    _rewrite_macro_affected,
    _trim_targets,
    build_daily_briefing,
)
from stock_analyzer.signal_reconciliation import effective_verdict_bucket
from stock_analyzer import revision_flag as _revision_flag_mod
from tests.conftest import find_item
from tests.conftest import make_port_df as _plain_port_df
from tests.conftest import make_port_df_with_book as make_port_df   # RiskAdvisorElevatedVsRoom: G-16 reads the raw share

pytestmark = pytest.mark.fast

_TODAY = date(2026, 7, 27)


# ── _trim_targets ─────────────────────────────────────────────────────────────

def test_trim_targets_empty_or_none_returns_empty():
    assert _trim_targets(None) == {}
    assert _trim_targets([]) == {}


def test_trim_targets_only_beta_and_sharpe_types_qualify():
    recs = [
        {"priority": "HIGH", "type": "beta", "title": "Beta rec", "root_tickers": [{"ticker": "AAA"}]},
        {"priority": "HIGH", "type": "volatility", "title": "Vol rec", "root_tickers": [{"ticker": "BBB"}]},
        {"priority": "HIGH", "type": "drawdown", "title": "DD rec", "root_tickers": [{"ticker": "CCC"}]},
    ]
    targets = _trim_targets(recs)
    assert set(targets.keys()) == {"AAA"}


def test_trim_targets_excludes_low_and_ok_priority():
    recs = [
        {"priority": "OK", "type": "beta", "title": "x", "root_tickers": [{"ticker": "AAA"}]},
        {"priority": "LOW", "type": "sharpe", "title": "x", "root_tickers": [{"ticker": "BBB"}]},
    ]
    assert _trim_targets(recs) == {}


def test_trim_targets_keys_are_uppercased():
    recs = [{"priority": "MEDIUM", "type": "sharpe", "title": "x", "root_tickers": [{"ticker": "aaa"}]}]
    targets = _trim_targets(recs)
    assert "AAA" in targets
    assert targets["AAA"]["reason"] == "sharpe"


# ── _recently_added ───────────────────────────────────────────────────────────

def test_recently_added_false_with_no_held_data_entry():
    assert _recently_added("AAA", {}) is False


def test_recently_added_false_when_days_since_last_buy_missing():
    assert _recently_added("AAA", {"AAA": {}}) is False


def test_recently_added_true_within_cooldown():
    assert _recently_added("AAA", {"AAA": {"days_since_last_buy": 3}}) is True


def test_recently_added_false_at_or_past_cooldown():
    assert _recently_added("AAA", {"AAA": {"days_since_last_buy": ADD_WINNER_COOLDOWN_DAYS}}) is False


# ── scanner-pick fixtures (shared) ──────────────────────────────────────────

def _scanner_df(rows):
    import pandas as pd
    defaults = dict(score=70.0, price=50.0, signal="Buy", sector="Healthcare", rsi=60.0, mom_1m=5.0, trend="Up")
    filled = [{**defaults, **r} for r in rows]
    return pd.DataFrame([
        {
            "Ticker": r["ticker"], "Score": r["score"], "Price": r["price"],
            "Signal": r["signal"], "Sector": r["sector"], "RSI": r["rsi"],
            "1M Momentum": r["mom_1m"], "Trend": r["trend"],
        }
        for r in filled
    ])


# ── Grow Today add-to-winner lane (the only add lane since 2026-10-15) ──────

def _adds(port_df, scanner=None, news=None, held_data=None, **kw):
    """add_positions from a BULL-day _grow_today (the converted equivalent of
    the retired scanner-only add lane's tests)."""
    return _grow_today(port_df, scanner, news or [], held_data or {}, _TODAY,
                       100_000.0, {"tone": "bull"}, **kw)["add_positions"]


def _winner_row(**overrides):
    row = dict(
        ticker="AAA", weight=10.0, score=COMPOSITE_BUY + 5, signal="Strong Buy",
        gap_to_stop=ADD_WINNER_MIN_GAP_PCT + 2,
    )
    row.update(overrides)
    return row


def test_add_positions_never_carry_a_deterioration_warning():
    """Scope isolation (converted from the retired buy-candidates lane): an
    add-to-winner describes an ALREADY-HELD position and never carries a
    pre-purchase deterioration_warning, even with a deteriorating bundle."""
    port_df = make_port_df([_winner_row(ticker="AAA")])
    composites = {"AAA": {"total": COMPOSITE_BUY + 10, "rec": {"label": "Buy"},
                          "fundamentals_available": True, "df": _det_candidate_df()}}
    items = _adds(port_df, composites=composites, spy_df=_det_spy_df())
    item = find_item(items, "AAA")
    assert item is not None
    assert item.get("deterioration_warning") is None


def test_add_to_winner_included_when_all_conditions_met():
    port_df = make_port_df([_winner_row()])
    items = _adds(port_df)
    item = find_item(items, "AAA")
    assert item is not None
    assert item["sizing"] is not None  # a held add IS sized (overflow never is)


def test_add_to_winner_suppressed_when_gap_too_small():
    port_df = make_port_df([_winner_row(gap_to_stop=ADD_WINNER_MIN_GAP_PCT - 1)])
    items = _adds(port_df)
    assert find_item(items, "AAA") is None


def test_add_to_winner_suppressed_when_signal_not_strong_buy():
    port_df = make_port_df([_winner_row(signal="Buy")])
    items = _adds(port_df)
    assert find_item(items, "AAA") is None


def test_add_to_winner_suppressed_when_act_blocked():
    port_df = make_port_df([_winner_row()])
    items = _adds(port_df, act_today=[{"ticker": "AAA"}])
    assert find_item(items, "AAA") is None


def test_add_to_winner_suppressed_when_review_blocked():
    # 2026-07-30 coordination-gap fix (BKNG incident): the retired second add lane had its
    # own independent add-to-winner block with its own _act_blocked set, which
    # previously only read act_today — a review-origin earnings-overweight-trim
    # never suppressed this surface's own "ADD — Winning Position" pick.
    port_df = make_port_df([_winner_row()])
    review_list = [{"ticker": "AAA", "action": {"type": "TRIM_TO_TARGET"}}]
    items = _adds(port_df, review_list=review_list)
    assert find_item(items, "AAA") is None


def test_add_to_winner_suppressed_by_recent_add_cooldown():
    port_df = make_port_df([_winner_row()])
    held_data = {"AAA": {"days_since_last_buy": 2}}
    items = _adds(port_df, held_data=held_data)
    assert find_item(items, "AAA") is None


def test_add_to_winner_suppressed_by_risk_advisor_trim_conflict():
    port_df = make_port_df([_winner_row()])
    risk_recs = [{
        "priority": "HIGH", "type": "beta", "title": "Beta rec",
        "root_tickers": [{"ticker": "AAA"}],
    }]
    items = _adds(port_df, risk_recs=risk_recs)
    assert find_item(items, "AAA") is None


def test_add_to_winner_suppressed_at_single_name_ceiling():
    port_df = make_port_df([_winner_row(weight=SINGLE_NAME_CEILING)])
    items = _adds(port_df)
    assert find_item(items, "AAA") is None


def test_add_to_winner_suppressed_by_deterioration_watch():
    port_df = make_port_df([_winner_row()])
    deterioration = [{"ticker": "AAA", "tier": "WATCH", "dd_from_peak_pct": 12.0,
                      "peak": 110.0, "trend_ma": DETERIORATION_TREND_MA}]
    items = _adds(port_df, deterioration=deterioration)
    assert find_item(items, "AAA") is None


def test_add_to_winner_suppressed_by_drift_trim_overweight():
    # Single held position -> equal-weight target is 100%, so the drift-trim
    # floor (100% + 5%) can never trip with one row; use two positions so the
    # single overweight name (60%) clears its 55% floor (50% eq-target + 5%).
    port_df = make_port_df([
        _winner_row(ticker="AAA", weight=60.0),
        {"ticker": "BBB", "weight": 40.0},
    ])
    items = _adds(port_df)
    assert find_item(items, "AAA") is None


def test_add_to_winner_suppressed_at_sector_hard_cap():
    port_df = make_port_df([_winner_row(weight=SECTOR_CEILING + 5.0, sector="Tech",
                                        market_value=(SECTOR_CEILING + 5.0) * 1000.0)])
    items = _adds(port_df)
    assert find_item(items, "AAA") is None


def test_add_to_winner_in_elevated_sector_is_not_suppressed_and_has_no_caption_key():
    # AAA stays well below SINGLE_NAME_CEILING itself; BBB pushes the shared
    # Tech sector into the elevated band without tripping single-name gates.
    port_df = make_port_df([
        _winner_row(weight=10.0, sector="Tech"),
        {"ticker": "BBB", "weight": SECTOR_ELEVATED + 2.0 - 10.0, "sector": "Tech"},
    ])
    items = _adds(port_df)
    item = find_item(items, "AAA")
    assert item is not None
    # C5d (OQ2): the room sizes the add; the old caption (and its key) is gone
    assert "sector_elevated_warning" not in item


# ── _grow_today: sector concentration (the reported SHOP live-brief bug) ────

def test_grow_today_new_pick_suppressed_at_sector_hard_cap():
    port_df = make_port_df([{"ticker": "HELD", "weight": SECTOR_CEILING + 5.0, "sector": "Tech",
                             "market_value": (SECTOR_CEILING + 5.0) * 1000.0}])
    scanner = _scanner_df([{"ticker": "NEW", "score": COMPOSITE_BUY + 10, "sector": "Tech"}])
    grow = _grow_today(port_df, scanner, [], {}, _TODAY, 100_000.0, {"tone": "bull"})
    assert find_item(grow["new_picks"], "NEW") is None
    assert find_item(grow["sector_blocked_picks"], "NEW") is not None


def test_grow_today_new_pick_in_elevated_sector_is_not_suppressed_and_has_no_caption_key():
    port_df = make_port_df([{"ticker": "HELD", "weight": SECTOR_ELEVATED + 2.0, "sector": "Tech"}])
    scanner = _scanner_df([{"ticker": "NEW", "score": COMPOSITE_BUY + 10, "sector": "Tech"}])
    composites = {"NEW": {"total": COMPOSITE_BUY + 10, "rec": {"label": "Buy"}, "fundamentals_available": True}}
    grow = _grow_today(port_df, scanner, [], {}, _TODAY, 100_000.0, {"tone": "bull"}, composites=composites)
    pick = find_item(grow["new_picks"], "NEW")
    assert pick is not None
    assert "sector_elevated_warning" not in pick


def test_grow_today_new_pick_below_elevated_band_has_no_caption_key():
    port_df = make_port_df([{"ticker": "HELD", "weight": SECTOR_ELEVATED - 10.0, "sector": "Tech"}])
    scanner = _scanner_df([{"ticker": "NEW", "score": COMPOSITE_BUY + 10, "sector": "Tech"}])
    composites = {"NEW": {"total": COMPOSITE_BUY + 10, "rec": {"label": "Buy"}, "fundamentals_available": True}}
    grow = _grow_today(port_df, scanner, [], {}, _TODAY, 100_000.0, {"tone": "bull"}, composites=composites)
    pick = find_item(grow["new_picks"], "NEW")
    assert pick is not None
    assert "sector_elevated_warning" not in pick


# ── _grow_today: sector_gate_context (Hole 2 fix, sector_gate_spec.md, ──────
# 2026-09-30). scanner.py tags every watchlist extra's row "Sector" as the
# display-only placeholder "Watchlist" -- the macro gate and G-16 used to
# compare THAT literal string against a real sector and could never match.
# gate_sector now falls back to the composite bundle's own provider sector
# (composites[ticker]["sector"]) when the row label is a placeholder.

def test_grow_today_unmapped_watchlist_extra_sector_blocked_by_real_sector():
    port_df = make_port_df([{"ticker": "HELD", "weight": SECTOR_CEILING + 5.0, "sector": "Financials",
                             "market_value": (SECTOR_CEILING + 5.0) * 1000.0}])
    scanner = _scanner_df([{"ticker": "NEW", "score": COMPOSITE_BUY + 10, "sector": "Watchlist"}])
    composites = {
        "NEW": {"total": COMPOSITE_BUY + 10, "rec": {"label": "Buy"}, "sector": "Financials",
                "fundamentals_available": True, "val_available": True},
    }
    grow = _grow_today(port_df, scanner, [], {}, _TODAY, 100_000.0, {"tone": "bull"}, composites=composites)
    assert find_item(grow["new_picks"], "NEW") is None
    blocked = find_item(grow["sector_blocked_picks"], "NEW")
    assert blocked is not None
    assert blocked["sector"] == "Financials"
    assert blocked["gate_id"] == "G-16"


def test_grow_today_unmapped_watchlist_extra_macro_blocked_by_real_sector():
    macro_events = [{
        "impact": _MACRO_HIGH, "date": (_TODAY + timedelta(days=1)).isoformat(),
        "category": "Inflation", "event": "CPI Inflation",
    }]
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0, "sector": "Healthcare"}])
    scanner = _scanner_df([{"ticker": "NEW", "score": COMPOSITE_BUY + 10, "sector": "Watchlist"}])
    composites = {
        "NEW": {"total": COMPOSITE_BUY + 10, "rec": {"label": "Buy"}, "sector": "Financials",
                "fundamentals_available": True, "val_available": True},
    }
    grow = _grow_today(port_df, scanner, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       composites=composites, macro_events=macro_events)
    assert find_item(grow["new_picks"], "NEW") is None
    assert find_item(grow["sector_blocked_picks"], "NEW") is None
    blocked = find_item(grow["macro_blocked_picks"], "NEW")
    assert blocked is not None
    assert blocked["sector"] == "Financials"


def test_grow_today_mapped_extra_unchanged_curated_sector_still_wins():
    """A curated-mapped ticker's placeholder row label must not change its
    classification -- TICKER_SECTORS always wins, exactly as before this fix."""
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0, "sector": "Healthcare"}])
    scanner = _scanner_df([{"ticker": "NVDA", "score": COMPOSITE_BUY + 10, "sector": "Watchlist"}])
    composites = {
        "NVDA": {"total": COMPOSITE_BUY + 10, "rec": {"label": "Buy"}, "sector": "Technology",
                 "fundamentals_available": True, "val_available": True},
    }
    grow = _grow_today(port_df, scanner, [], {}, _TODAY, 100_000.0, {"tone": "bull"}, composites=composites)
    pick = find_item(grow["new_picks"], "NVDA")
    assert pick is not None
    assert pick["sector"] == "Semiconductors"


def test_grow_today_blank_bundle_sector_is_sector_unknown_not_blocked():
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0, "sector": "Healthcare"}])
    scanner = _scanner_df([{"ticker": "NEW", "score": COMPOSITE_BUY + 10, "sector": "Watchlist"}])
    composites = {
        "NEW": {"total": COMPOSITE_BUY + 10, "rec": {"label": "Buy"},
                "fundamentals_available": True, "val_available": True},
    }
    grow = _grow_today(port_df, scanner, [], {}, _TODAY, 100_000.0, {"tone": "bull"}, composites=composites)
    assert find_item(grow["new_picks"], "NEW") is None
    assert find_item(grow["sector_blocked_picks"], "NEW") is None
    unknown = find_item(grow["sector_unknown_picks"], "NEW")
    assert unknown is not None
    assert unknown["sector"] == UNCLASSIFIED_SECTOR


# ── _grow_today: sector_unknown ordering invariant -- composite/ETF gates ───
# always win over the sector-unknown abstention (it is checked LAST, after
# every ETF/stale/fundamentals/composite gate).

def test_grow_today_blank_sector_etf_goes_to_composite_unavailable_not_sector_unknown():
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    scanner = _scanner_df([{"ticker": "SPY", "score": COMPOSITE_BUY + 10, "sector": "Watchlist"}])
    composites = {
        "SPY": {"total": COMPOSITE_BUY + 10, "rec": {"label": "Buy"},
                "fundamentals_available": True, "val_available": True,
                "asset_type": "etf"},
    }
    grow = _grow_today(port_df, scanner, [], {}, _TODAY, 100_000.0, {"tone": "bull"}, composites=composites)
    assert find_item(grow["composite_unavailable"], "SPY") is not None
    assert find_item(grow["sector_unknown_picks"], "SPY") is None


def test_grow_today_blank_sector_no_composite_goes_to_composite_unavailable():
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    scanner = _scanner_df([{"ticker": "NEW", "score": COMPOSITE_BUY + 10, "sector": "Watchlist"}])
    # No composites dict at all -- _comp_data stays {} and _composite_score is None.
    grow = _grow_today(port_df, scanner, [], {}, _TODAY, 100_000.0, {"tone": "bull"})
    assert find_item(grow["composite_unavailable"], "NEW") is not None
    assert find_item(grow["sector_unknown_picks"], "NEW") is None


def test_grow_today_blank_sector_below_buy_composite_goes_to_composite_skipped():
    # Deliberately NO "rec" key in the bundle: _cross_reference's own
    # composite-vs-technical conflict check (signal_reconciliation.
    # lookup_composite) keys off the composite's REC LABEL alone ("Hold"/
    # "Sell" always reads as conflicted, independent of the scanner's own
    # momentum signal). Until 2026-10-14 a real "Hold" label resolved to
    # xref verdict "conflicted", which `continue`d silently BEFORE this
    # gate; since the F-302 follow-up it reaches composite_skipped too
    # (tests/test_grow_news_skip.py). This unlabelled shape stays as the
    # original coverage.
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    scanner = _scanner_df([{"ticker": "NEW", "score": COMPOSITE_BUY + 10, "sector": "Watchlist"}])
    composites = {
        "NEW": {"total": COMPOSITE_BUY - 10,
                "fundamentals_available": True, "val_available": True},
    }
    grow = _grow_today(port_df, scanner, [], {}, _TODAY, 100_000.0, {"tone": "bull"}, composites=composites)
    assert find_item(grow["composite_skipped"], "NEW") is not None
    assert find_item(grow["sector_unknown_picks"], "NEW") is None


# ── _grow_today: ETF/fund new-pick exclusion (ETF-support Phase 2) ──────────
# Belt-and-suspenders invariant: an ETF must never become new-pick eligible
# this phase, even if it WOULD otherwise be scorable (etf_available True) --
# "existing holdings only, no new-pick eligibility this phase" per the
# approved scope. Today fundamentals_available/val_available are already
# False for every ETF, so this guard is redundant with the existing
# fundamentals gate -- the test constructs a bundle where that redundancy is
# defeated (fundamentals_available/val_available both True) to prove THIS
# guard, not the pre-existing one, is what's actually excluding it.

def test_grow_today_new_pick_excludes_etf_even_when_fundamentals_flags_are_true():
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    scanner = _scanner_df([{"ticker": "SPY", "score": COMPOSITE_BUY + 10, "sector": "Other"}])
    composites = {
        "SPY": {
            "total": COMPOSITE_BUY + 10, "rec": {"label": "Buy"},
            # Deliberately True, unlike a real ETF bundle today -- this
            # proves the asset_type guard itself is load-bearing here, not
            # just riding on the pre-existing fundamentals gate.
            "fundamentals_available": True, "val_available": True,
            "asset_type": "etf",
        }
    }
    grow = _grow_today(port_df, scanner, [], {}, _TODAY, 100_000.0, {"tone": "bull"}, composites=composites)
    assert find_item(grow["new_picks"], "SPY") is None
    assert find_item(grow["composite_unavailable"], "SPY") is not None


def test_grow_today_new_pick_stock_unaffected_by_etf_exclusion_guard():
    # Negative control -- a stock (asset_type != "etf") must not be caught by
    # the new guard.
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    scanner = _scanner_df([{"ticker": "NEW", "score": COMPOSITE_BUY + 10, "sector": "Healthcare"}])
    composites = {
        "NEW": {
            "total": COMPOSITE_BUY + 10, "rec": {"label": "Buy"},
            "fundamentals_available": True, "val_available": True,
            "asset_type": "stock",
        }
    }
    grow = _grow_today(port_df, scanner, [], {}, _TODAY, 100_000.0, {"tone": "bull"}, composites=composites)
    assert find_item(grow["new_picks"], "NEW") is not None


# ── _grow_today: leading-sector alias reach (2026-08-25 fix) ─────────────────
# IGV backs three SECTOR_ETF keys ("AI & Cloud", "AI & Data", "Enterprise
# Tech"). Before this fix, the leading-sectors list only ever carried the
# first key ("AI & Cloud") when IGV led, so a candidate/holding in the other
# two SECTOR_UNIVERSE buckets could never get _sector_bonus's +5 or the
# "is_leader" flag even when IGV was genuinely the week's top mover. Pins
# both call sites that were fixed (new-pick's is_leader, add-to-winner's
# is_lead) individually, per this file's own stated philosophy that a
# regression in one of two near-identical guards is invisible without a
# test targeting that exact site.

_IGV_LEADING = {
    "tone": "bull",
    "leading_sectors": [
        {"etf": "IGV", "sector": "AI & Cloud",
         "aliases": ["AI & Cloud", "AI & Data", "Enterprise Tech"], "return_1w": 5.0},
    ],
}


def test_grow_today_new_pick_is_leader_reaches_aliased_sector():
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    scanner = _scanner_df([{"ticker": "NEW", "score": COMPOSITE_BUY + 10, "sector": "AI & Data Platforms"}])
    composites = {"NEW": {"total": COMPOSITE_BUY + 10, "rec": {"label": "Buy"}, "fundamentals_available": True}}
    grow = _grow_today(port_df, scanner, [], {}, _TODAY, 100_000.0, _IGV_LEADING, composites=composites)
    pick = find_item(grow["new_picks"], "NEW")
    assert pick is not None
    assert pick["is_leader"] is True


def test_grow_today_new_pick_is_leader_false_for_unrelated_sector():
    # Negative control -- the alias mechanism must not over-match: a sector
    # sharing no ETF with IGV must not get the bonus just because IGV leads.
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    scanner = _scanner_df([{"ticker": "NEW", "score": COMPOSITE_BUY + 10, "sector": "Healthcare"}])
    composites = {"NEW": {"total": COMPOSITE_BUY + 10, "rec": {"label": "Buy"}, "fundamentals_available": True}}
    grow = _grow_today(port_df, scanner, [], {}, _TODAY, 100_000.0, _IGV_LEADING, composites=composites)
    pick = find_item(grow["new_picks"], "NEW")
    assert pick is not None
    assert pick["is_leader"] is False


def test_grow_today_add_position_is_leader_reaches_aliased_sector():
    port_df = make_port_df([_winner_row(sector="Enterprise Tech")])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, _IGV_LEADING)
    pick = find_item(grow["add_positions"], "AAA")
    assert pick is not None
    assert pick["is_leader"] is True


def test_grow_today_add_position_is_leader_false_for_unrelated_sector():
    port_df = make_port_df([_winner_row(sector="Healthcare")])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, _IGV_LEADING)
    pick = find_item(grow["add_positions"], "AAA")
    assert pick is not None
    assert pick["is_leader"] is False


# ── build_daily_briefing: top-level contract ──────────────────────────────────
# Regression guard for the 2026-08-04 headless_alert_engine bug: compute_
# morning_picks() read tone/new_picks/sp500_pct off the top-level brief dict
# for 5+ weeks, but those fields only ever existed nested under "grow_today" --
# a mismatch a test-double mocking the wrong shape had been masking. This pins
# the real, unmocked contract so a future refactor can't reintroduce the drift
# silently.

def test_build_daily_briefing_top_level_keys_exclude_grow_today_fields():
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0, "sector": "Tech"}])
    brief = build_daily_briefing(
        port_df=port_df, alert_list=[], risk_recs=[], news_items=[],
        macro_events=[], held_data={}, scanner_results=None,
        portfolio_value=100_000.0, today=_TODAY, market_context={"tone": "bull"},
    )
    assert set(brief.keys()) == {
        "act_today", "review_list", "grow_today", "portfolio_tuneup",
        "portfolio_tuneup_deferred", "risk_off_unchecked", "news_flags",
        "breach_alternates", "earnings_unconfirmed", "split_withheld",
        "tuneup_unchecked_note", "deterioration_basis", "risk_off_unranked", "risk_off_subshare",
        "risk_off_done",   # RiskOffRepeatsAfterLog C1: None when no trim is covered
        "risk_off_hold_items",       # RiskOffRepeatsAfterLog C1b: [] when none is done
        "risk_off_done_tickers",     # RiskOffRepeatsAfterLog C1b: None = sold count unread
        "risk_off_held_tickers",     # RiskOffCompoundsAcrossSessions C2: None = not wired / unread
        "benchmark_stale", "risk_off_armed", "sell_inputs", "premortem_unread",
        "exit_sighting_inputs",   # R6 C2: None here (no now_et passed)
        "fixed_trim_done", "fixed_trim_hold_items",   # FixedPctTrimRepeatsAfterLog C1: None / []
        "fixed_trim_done_tickers",   # FixedPctTrimRepeatsAfterLog C1: None = not wired / unread
        "fixed_trim_held_tickers",   # FixedPctTrimRepeatsAfterLog C2: [] = none held by an earlier sale
        "fixed_trim_tier_rows",      # C2 option (c): [] = no deterioration name done / held
        "fixed_trim_rest",           # C2: {} = no card sized to "k more shares"
        "sell_signal_done", "sell_signal_subshare",   # SellSignalEitherOr: [] when none
        "sell_signal_view_states",   # SellSignalEitherOr: {} = no report state read for a name
        "sell_signal_outcomes",      # SellSignalEitherOr fix round 1 (B1): {} = no Sell name decided
    }
    assert brief["risk_off_unranked"] is None         # not armed, nobody unranked (3C C5)
    assert brief["risk_off_subshare"] is None         # nobody dropped for a sub-share trim (batch 1d)
    assert brief["risk_off_hold_items"] == []         # no risk-off, nothing done (C1b)
    assert brief["risk_off_done_tickers"] is None     # no journal passed: the sold count wasn't read
    assert brief["deterioration_basis"] == "depth_only"   # no S&P 500 history passed (3C C4b)
    assert brief["split_withheld"] == []             # nothing flagged: always present, empty
    assert brief["tuneup_unchecked_note"] is None    # the cron's risk_recs=[]: nothing is off
    assert brief["portfolio_tuneup_deferred"] == {}
    assert brief["breach_alternates"] == {}          # no breach, no second pass
    grow_only_keys = (
        "tone", "sp500_pct", "new_picks", "sector_blocked_picks",
        "sector_unknown_picks",
        "macro_blocked_picks", "composite_skipped", "composite_unavailable",
        "etf_screened_out",
    )
    for key in grow_only_keys:
        assert key not in brief, f"{key!r} leaked onto the top-level brief dict"
        assert key in brief["grow_today"], f"{key!r} missing from grow_today"


def test_build_daily_briefing_bear_tone_grow_today_carries_sp500_pct():
    """Pins a real asymmetry (2026-08-04 reviewer note): the bear-day early
    return in _grow_today omits nasdaq_pct/leading_sectors/cooldown_adds/
    deterioration_blocked_adds. 2026-10-30 (#20 review): it now carries
    sp500_pct and tone_available so the bear tone stays readable from the
    Brief; compute_morning_picks() still has its own market_context
    fallback."""
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0, "sector": "Tech"}])
    brief = build_daily_briefing(
        port_df=port_df, alert_list=[], risk_recs=[], news_items=[],
        macro_events=[], held_data={}, scanner_results=None,
        portfolio_value=100_000.0, today=_TODAY,
        market_context={"tone": "bear", "sp500_pct": -1.5},
    )
    grow = brief["grow_today"]
    assert grow["tone"] == "bear"
    assert grow["sp500_pct"] == -1.5
    for key in ("new_picks", "sector_blocked_picks", "sector_unknown_picks",
                "macro_blocked_picks", "composite_skipped", "composite_unavailable",
                "etf_screened_out"):
        assert key in grow, f"{key!r} missing from the bear-branch return"


def test_grow_today_add_position_suppressed_when_review_blocked():
    # 2026-07-30 coordination-gap fix (BKNG incident): _grow_today's own
    # add_positions block only checked act_today for a conflicting Brief call —
    # a review-origin earnings-overweight-trim never suppressed a same-day
    # "add to this position" pick here either.
    port_df = make_port_df([_winner_row()])
    review_list = [{"ticker": "AAA", "action": {"type": "TRIM_TO_TARGET"}}]
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       review_list=review_list)
    assert find_item(grow["add_positions"], "AAA") is None


def test_grow_today_add_position_included_when_no_brief_conflict():
    # Regression guard: nothing over-suppressed when review_list has no match.
    port_df = make_port_df([_winner_row()])
    review_list = [{"ticker": "ZZZ", "action": {"type": "TRIM_TO_TARGET"}}]
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       review_list=review_list)
    assert find_item(grow["add_positions"], "AAA") is not None


# ── G-25: new correlation cluster add-suppression (docs/plans/cluster-add-gate.md) ──

def _cab(ticker="AAA", partner="BBB", corr=0.82, scan_date="2026-10-01"):
    """One cluster_add_gate.add_block_map()-shaped entry for `ticker`."""
    return {
        ticker: {
            "partners": [(partner, corr)],
            "max_new_corr": corr,
            "cluster_tickers": [ticker, partner],
            "tier": "warning",
            "combined_weight_pct": 20.0,
            "baseline_scan_date": scan_date,
        }
    }


def test_grow_today_cluster_add_blocks_none_is_regression_safe_noop():
    # The single most important test: the default (None) must leave
    # add_positions byte-identical to never passing the parameter at all.
    port_df = make_port_df([_winner_row()])
    grow_default = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"})
    grow_explicit_none = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                                      cluster_add_blocks=None)
    assert grow_default["add_positions"] == grow_explicit_none["add_positions"]
    assert find_item(grow_default["add_positions"], "AAA") is not None
    assert grow_default["cluster_blocked_adds"] == []
    assert grow_default["cluster_gate_checked"] is False


def test_grow_today_add_suppressed_by_cluster_add_block():
    port_df = make_port_df([_winner_row()])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       cluster_add_blocks=_cab())
    assert find_item(grow["add_positions"], "AAA") is None
    item = find_item(grow["cluster_blocked_adds"], "AAA")
    assert item is not None
    assert item["gate_id"] == "G-25"
    assert item["counterfactual"] is True
    assert item["gate_value"] == 0.82
    assert item["partners"] == [("BBB", 0.82)]
    assert item["baseline_scan_date"] == "2026-10-01"
    assert grow["cluster_gate_checked"] is True


def test_grow_today_cluster_gate_checked_true_when_nothing_blocked():
    # checked=True + [] is distinct from checked=False (D4 fail-open) -- both
    # must be independently reachable, never collapsed.
    port_df = make_port_df([_winner_row()])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       cluster_add_blocks={})
    assert find_item(grow["add_positions"], "AAA") is not None
    assert grow["cluster_blocked_adds"] == []
    assert grow["cluster_gate_checked"] is True


def test_grow_today_cluster_add_blocks_none_fails_open_uncaptioned():
    # D4: None means "couldn't check" -- the add proceeds, and
    # cluster_gate_checked tells the render layer to show the caption.
    port_df = make_port_df([_winner_row()])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       cluster_add_blocks=None)
    assert find_item(grow["add_positions"], "AAA") is not None
    assert grow["cluster_blocked_adds"] == []
    assert grow["cluster_gate_checked"] is False


def test_grow_today_cluster_block_does_not_double_suppress_ceiling_block():
    # A ticker already blocked by the single-name ceiling (G-04) `continue`s
    # before ever reaching the G-25 check -- it must appear ONLY in
    # concentration_blocked_adds, never also in cluster_blocked_adds, even
    # when cluster_add_blocks also names it.
    port_df = make_port_df([_winner_row(weight=SINGLE_NAME_CEILING + 5.0)])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       cluster_add_blocks=_cab())
    assert find_item(grow["concentration_blocked_adds"], "AAA") is not None
    assert find_item(grow["cluster_blocked_adds"], "AAA") is None


def test_grow_today_bear_day_always_carries_cluster_keys():
    # The bear-day early return never evaluates any candidate, but the two
    # G-25 keys must still be present (always a list, never omitted).
    port_df = make_port_df([_winner_row()])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0,
                       {"tone": "bear", "sp500_pct": -3.0},
                       cluster_add_blocks=_cab())
    assert grow["cluster_blocked_adds"] == []
    assert grow["cluster_gate_checked"] is True


def test_add_winner_suppressed_by_cluster_add_block():
    # Converted 2026-10-15 from the retired second-lane leak-path test: there is
    # now ONE add lane, and the G-25 skip must hold on it.
    port_df = make_port_df([_winner_row()])
    items = _adds(port_df, cluster_add_blocks=_cab())
    assert find_item(items, "AAA") is None


def test_add_winner_cluster_add_blocks_none_is_noop():
    port_df = make_port_df([_winner_row()])
    items_default = _adds(port_df)
    items_explicit_none = _adds(port_df, cluster_add_blocks=None)
    assert find_item(items_default, "AAA") is not None
    assert items_default == items_explicit_none


def test_build_daily_briefing_threads_cluster_add_blocks_into_the_add_lane():
    port_df = make_port_df([_winner_row()])
    brief = build_daily_briefing(
        port_df=port_df, alert_list=[], risk_recs=[], news_items=[],
        macro_events=[], held_data={}, scanner_results=None,
        portfolio_value=100_000.0, today=_TODAY, market_context={"tone": "bull"},
        cluster_add_blocks=_cab(),
    )
    assert find_item(brief["grow_today"]["add_positions"], "AAA") is None
    assert find_item(brief["grow_today"]["cluster_blocked_adds"], "AAA") is not None
    assert "buy_candidates" not in brief


def test_build_daily_briefing_cluster_add_blocks_default_none_regression_safe():
    # Regression-safety net at the build_daily_briefing level too.
    port_df = make_port_df([_winner_row()])
    brief = build_daily_briefing(
        port_df=port_df, alert_list=[], risk_recs=[], news_items=[],
        macro_events=[], held_data={}, scanner_results=None,
        portfolio_value=100_000.0, today=_TODAY, market_context={"tone": "bull"},
    )
    assert find_item(brief["grow_today"]["add_positions"], "AAA") is not None
    assert brief["grow_today"]["cluster_gate_checked"] is False


# ── G-26: standing danger-tier correlated pair (owner decisions 2026-10-08) ──

def _pab(ticker="AAA", partner="BBB", corr=0.85, trim_call="named", weaker=None):
    """One pair_add_gate.add_block_map()-shaped entry for `ticker`."""
    return {
        ticker: {
            "partners": [{"partner": partner, "corr": corr, "trim_call": trim_call, "weaker": weaker}],
            "max_corr": corr,
        }
    }


def test_grow_today_pair_add_blocks_none_is_regression_safe_noop():
    port_df = make_port_df([_winner_row()])
    grow_default = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"})
    grow_explicit_none = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                                      pair_add_blocks=None)
    assert grow_default["add_positions"] == grow_explicit_none["add_positions"]
    assert find_item(grow_default["add_positions"], "AAA") is not None
    assert grow_default["pair_blocked_adds"] == []
    assert grow_default["pair_gate_checked"] is False
    assert "pair_buy_lane_skips" not in grow_default


def test_grow_today_add_suppressed_by_pair_add_block():
    port_df = make_port_df([_winner_row()])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       pair_add_blocks=_pab())
    assert find_item(grow["add_positions"], "AAA") is None
    item = find_item(grow["pair_blocked_adds"], "AAA")
    assert item is not None
    assert item["gate_id"] == "G-26"
    assert item["counterfactual"] is True
    assert item["gate_value"] == 0.85
    assert item["gate_threshold"] == pytest.approx(0.80)
    assert "📡 Signals & Advice" in item["reason"]
    assert grow["pair_gate_checked"] is True


def test_grow_today_pair_gate_checked_true_when_nothing_blocked():
    port_df = make_port_df([_winner_row()])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       pair_add_blocks={})
    assert find_item(grow["add_positions"], "AAA") is not None
    assert grow["pair_blocked_adds"] == []
    assert grow["pair_gate_checked"] is True


def test_grow_today_pair_add_blocks_none_fails_open_uncaptioned():
    port_df = make_port_df([_winner_row()])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       pair_add_blocks=None)
    assert find_item(grow["add_positions"], "AAA") is not None
    assert grow["pair_blocked_adds"] == []
    assert grow["pair_gate_checked"] is False


def test_grow_today_bear_day_always_carries_pair_keys():
    # Bear-day early return never evaluates any candidate -- the G-26 keys
    # must still be present (pair_buy_lane_skips was retired 2026-10-15).
    port_df = make_port_df([_winner_row()])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0,
                       {"tone": "bear", "sp500_pct": -3.0},
                       pair_add_blocks=_pab())
    assert grow["pair_blocked_adds"] == []
    assert grow["pair_gate_checked"] is True
    assert "pair_buy_lane_skips" not in grow


def test_grow_today_check_order_g26_before_g25():
    # A ticker both on a NEW cluster pairing (G-25) and a standing danger
    # pair (G-26) must record ONLY under G-26 -- checked first.
    port_df = make_port_df([_winner_row()])
    cluster_blocks = {
        "AAA": {"partners": [("BBB", 0.70)], "max_new_corr": 0.70,
                "cluster_tickers": ["AAA", "BBB"], "tier": "warning",
                "combined_weight_pct": 20.0, "baseline_scan_date": "2026-10-01"},
    }
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       cluster_add_blocks=cluster_blocks, pair_add_blocks=_pab())
    assert find_item(grow["pair_blocked_adds"], "AAA") is not None
    assert find_item(grow["cluster_blocked_adds"], "AAA") is None


def test_grow_today_g01_wins_over_pair_block():
    # Risk Advisor trim target `continue`s before G-26 is ever reached.
    port_df = make_port_df([_winner_row()])
    risk_recs = [{"priority": "HIGH", "type": "beta", "title": "Beta rec",
                  "root_tickers": [{"ticker": "AAA"}]}]
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       risk_recs=risk_recs, pair_add_blocks=_pab())
    assert find_item(grow["risk_blocked_adds"], "AAA") is not None
    assert find_item(grow["pair_blocked_adds"], "AAA") is None


def test_grow_today_g04_wins_over_pair_block():
    # Single-name ceiling `continue`s before G-26 is ever reached.
    port_df = make_port_df([_winner_row(weight=SINGLE_NAME_CEILING + 5.0)])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       pair_add_blocks=_pab())
    assert find_item(grow["concentration_blocked_adds"], "AAA") is not None
    assert find_item(grow["pair_blocked_adds"], "AAA") is None


def test_grow_today_pair_add_blocks_none_does_not_disable_g04_ceiling():
    # Ceilings must stay independent of this gate's own health.
    port_df = make_port_df([_winner_row(weight=SINGLE_NAME_CEILING + 5.0)])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       pair_add_blocks=None)
    assert find_item(grow["concentration_blocked_adds"], "AAA") is not None


def test_add_winner_suppressed_by_pair_add_block():
    port_df = make_port_df([_winner_row()])
    items = _adds(port_df, pair_add_blocks=_pab())
    assert find_item(items, "AAA") is None


def test_add_winner_pair_add_blocks_none_is_noop():
    port_df = make_port_df([_winner_row()])
    items_default = _adds(port_df)
    items_explicit_none = _adds(port_df, pair_add_blocks=None)
    assert find_item(items_default, "AAA") is not None
    assert items_default == items_explicit_none


def test_build_daily_briefing_threads_pair_add_blocks_into_the_add_lane():
    port_df = make_port_df([_winner_row()])
    brief = build_daily_briefing(
        port_df=port_df, alert_list=[], risk_recs=[], news_items=[],
        macro_events=[], held_data={}, scanner_results=None,
        portfolio_value=100_000.0, today=_TODAY, market_context={"tone": "bull"},
        pair_add_blocks=_pab(),
    )
    assert find_item(brief["grow_today"]["add_positions"], "AAA") is None
    assert find_item(brief["grow_today"]["pair_blocked_adds"], "AAA") is not None
    assert "buy_candidates" not in brief


def test_build_daily_briefing_pair_add_blocks_default_none_regression_safe():
    port_df = make_port_df([_winner_row()])
    brief = build_daily_briefing(
        port_df=port_df, alert_list=[], risk_recs=[], news_items=[],
        macro_events=[], held_data={}, scanner_results=None,
        portfolio_value=100_000.0, today=_TODAY, market_context={"tone": "bull"},
    )
    assert find_item(brief["grow_today"]["add_positions"], "AAA") is not None
    assert brief["grow_today"]["pair_gate_checked"] is False
    assert "pair_buy_lane_skips" not in brief["grow_today"]


# ── Disclosure-only G-25/G-26 follow-on: corr_unchecked passthrough ──────────
# docs/plans/pair-add-gate.md's fail-open blind-spot fix. corr_unchecked is
# PURE PASSTHROUGH here -- _grow_today/build_daily_briefing never read it in
# any skip/suppress decision, they only carry it onto grow_today["corr_
# unchecked"]. The load-bearing guarantee is the non-suppression invariant
# below: two otherwise-identical builds, one with corr_unchecked=None and one
# with a populated list, must produce byte-identical decisions everywhere
# except that one passthrough key.

def test_grow_today_corr_unchecked_default_is_none():
    port_df = make_port_df([_winner_row()])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"})
    assert grow["corr_unchecked"] is None


def test_grow_today_corr_unchecked_passthrough_populated():
    port_df = make_port_df([_winner_row()])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       corr_unchecked=["BBB"])
    assert grow["corr_unchecked"] == ["BBB"]


def test_grow_today_corr_unchecked_passthrough_empty_list_stays_empty():
    port_df = make_port_df([_winner_row()])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       corr_unchecked=[])
    assert grow["corr_unchecked"] == []


def test_grow_today_bear_day_carries_corr_unchecked():
    port_df = make_port_df([_winner_row()])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0,
                       {"tone": "bear", "sp500_pct": -3.0},
                       corr_unchecked=["BBB"])
    assert grow["corr_unchecked"] == ["BBB"]


def test_grow_today_corr_unchecked_never_changes_any_decision():
    # The key regression guard: identical inputs, differing ONLY in
    # corr_unchecked, must produce byte-identical add_positions,
    # pair_blocked_adds, cluster_blocked_adds and every other decision key --
    # corr_unchecked is read by no skip/suppress branch anywhere in this
    # function.
    #
    # BOTH gates are passed {} (checked-and-clean), NOT _cab()/_pab(). That is
    # load-bearing and was a real defect in the first version of this test:
    # _cab()/_pab() both key on "AAA", which is _winner_row()'s ticker and the
    # only add candidate in this fixture, so both runs produced
    # add_positions == [] and the comparison was [] == []. An Opus review
    # proved it vacuous by mutation -- inserting `if corr_unchecked: continue`
    # into the add loop kills every add, and this test still passed. With {}
    # the add is LIVE in both runs, so that mutation now fails here.
    #
    # {} is also the real defect shape this whole change exists for: AAA is
    # priced and add-eligible, its partner BBB could not be priced, so no pair
    # was detected and nothing is blocked -- the add proceeds, and the only
    # thing that may differ is the disclosure.
    port_df = make_port_df([_winner_row()])
    grow_none = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                            cluster_add_blocks={}, pair_add_blocks={},
                            corr_unchecked=None)
    grow_unchecked = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                                 cluster_add_blocks={}, pair_add_blocks={},
                                 corr_unchecked=["BBB"])

    # The independent variable actually varies: a real add is present in BOTH
    # runs. Without this assertion the comparison below can pass on two empty
    # lists and prove nothing.
    assert [a["ticker"] for a in grow_none["add_positions"]] == ["AAA"]
    assert [a["ticker"] for a in grow_unchecked["add_positions"]] == ["AAA"]

    for key in grow_none:
        if key == "corr_unchecked":
            continue
        assert grow_none[key] == grow_unchecked[key], f"key {key!r} differs"
    assert grow_none["corr_unchecked"] is None
    assert grow_unchecked["corr_unchecked"] == ["BBB"]
    # No unchecked ticker is ever a block-map key (pair_blocked_adds/
    # cluster_blocked_adds are lists of per-ticker dicts here).
    for b in grow_unchecked["pair_blocked_adds"]:
        assert b.get("ticker") != "BBB"
    for b in grow_unchecked["cluster_blocked_adds"]:
        assert b.get("ticker") != "BBB"


def test_grow_today_corr_unchecked_naming_the_add_candidate_still_doesnt_block():
    # The adversarial case: the unchecked ticker IS the add candidate itself.
    # Cannot happen in production (an unpriceable ticker is dropped from
    # port_df as no_price_data long before this), but it is exactly what a
    # future "fix" that routes unchecked tickers into a block map would look
    # like -- so pin that naming AAA here suppresses nothing.
    port_df = make_port_df([_winner_row()])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       cluster_add_blocks={}, pair_add_blocks={},
                       corr_unchecked=["AAA"])
    assert [a["ticker"] for a in grow["add_positions"]] == ["AAA"]
    assert grow["pair_blocked_adds"] == []
    assert grow["cluster_blocked_adds"] == []
    assert grow["corr_unchecked"] == ["AAA"]


def test_grow_today_corr_unchecked_no_decision_change_when_gates_also_block():
    # The original (blocked) variant, kept as a SECOND case rather than the
    # only one: with AAA blocked by both gates the add is correctly absent,
    # and corr_unchecked still changes nothing about that.
    port_df = make_port_df([_winner_row()])
    grow_none = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                            cluster_add_blocks=_cab(), pair_add_blocks=_pab(),
                            corr_unchecked=None)
    grow_unchecked = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                                 cluster_add_blocks=_cab(), pair_add_blocks=_pab(),
                                 corr_unchecked=["BBB"])
    # Precondition this case depends on -- AAA really is suppressed here, so
    # this test is knowingly comparing the blocked path, not silently the
    # empty one.
    assert grow_none["add_positions"] == []
    assert [b["ticker"] for b in grow_none["pair_blocked_adds"]] == ["AAA"]
    for key in grow_none:
        if key == "corr_unchecked":
            continue
        assert grow_none[key] == grow_unchecked[key], f"key {key!r} differs"


def test_build_daily_briefing_corr_unchecked_default_none():
    port_df = make_port_df([_winner_row()])
    brief = build_daily_briefing(
        port_df=port_df, alert_list=[], risk_recs=[], news_items=[],
        macro_events=[], held_data={}, scanner_results=None,
        portfolio_value=100_000.0, today=_TODAY, market_context={"tone": "bull"},
    )
    assert brief["grow_today"]["corr_unchecked"] is None


def test_build_daily_briefing_threads_corr_unchecked_through():
    port_df = make_port_df([_winner_row()])
    brief = build_daily_briefing(
        port_df=port_df, alert_list=[], risk_recs=[], news_items=[],
        macro_events=[], held_data={}, scanner_results=None,
        portfolio_value=100_000.0, today=_TODAY, market_context={"tone": "bull"},
        corr_unchecked=["BBB"],
    )
    assert brief["grow_today"]["corr_unchecked"] == ["BBB"]


def test_build_daily_briefing_corr_unchecked_on_bear_day():
    port_df = make_port_df([_winner_row()])
    brief = build_daily_briefing(
        port_df=port_df, alert_list=[], risk_recs=[], news_items=[],
        macro_events=[], held_data={}, scanner_results=None,
        portfolio_value=100_000.0, today=_TODAY,
        market_context={"tone": "bear", "sp500_pct": -3.0},
        corr_unchecked=["BBB"],
    )
    assert brief["grow_today"]["corr_unchecked"] == ["BBB"]


def test_build_daily_briefing_corr_unchecked_never_changes_any_decision():
    # Same non-suppression guarantee as the _grow_today-level test above, but
    # at the full build_daily_briefing level.
    port_df = make_port_df([_winner_row()])
    # Both gates checked-and-clean ({}), NOT _cab()/_pab() -- same vacuity
    # defect as the _grow_today-level test above: those fixtures block "AAA",
    # the only add candidate, so add_positions was [] in both runs and the
    # comparison proved nothing. See that test's comment for the mutation an
    # Opus review used to demonstrate it. The add lane is Grow Today's own.
    kwargs = dict(
        port_df=port_df, alert_list=[], risk_recs=[], news_items=[],
        macro_events=[], held_data={}, scanner_results=None,
        portfolio_value=100_000.0, today=_TODAY, market_context={"tone": "bull"},
        cluster_add_blocks={}, pair_add_blocks={},
    )
    brief_none = build_daily_briefing(**kwargs, corr_unchecked=None)
    brief_unchecked = build_daily_briefing(**kwargs, corr_unchecked=["BBB"])

    # The add lane really produced an add in BOTH runs -- without this the
    # equality assertions below are [] == [].
    assert [a["ticker"] for a in brief_none["grow_today"]["add_positions"]] == ["AAA"]
    assert [a["ticker"] for a in brief_unchecked["grow_today"]["add_positions"]] == ["AAA"]

    assert brief_none["act_today"] == brief_unchecked["act_today"]
    assert brief_none["review_list"] == brief_unchecked["review_list"]
    assert brief_none["portfolio_tuneup"] == brief_unchecked["portfolio_tuneup"]
    for key in brief_none["grow_today"]:
        if key == "corr_unchecked":
            continue
        assert brief_none["grow_today"][key] == brief_unchecked["grow_today"][key], (
            f"grow_today[{key!r}] differs"
        )
    assert brief_none["grow_today"]["corr_unchecked"] is None
    assert brief_unchecked["grow_today"]["corr_unchecked"] == ["BBB"]


# ── Disclosure-only follow-on: thin-sample corr_coverage guard (G-25/G-26) ───
# An entirely-NaN correlation matrix (a held ticker with a short/non-
# overlapping history collapses the listwise intersection to n_obs==0) must
# not let either add-gate assert "no dangerous pairs" / "no new clusters"
# from zero measured observations. pair_add_gate.add_block_map and
# cluster_add_gate.add_block_map now accept an optional corr_coverage kwarg
# that degrades a thin sample to None (couldn't check) rather than a
# fabricated {} (checked, clean) -- module-level contract tests live in
# tests/test_pair_add_gate.py / tests/test_cluster_add_gate.py. This section
# proves the full pipeline: a control fixture that GENUINELY blocks, re-run
# with thin coverage, must produce the SAME _grow_today/build_daily_briefing
# output as explicitly passing {} -- nothing becomes more or less suppressed.

from stock_analyzer import pair_add_gate as _pair_add_gate_mod
from stock_analyzer import cluster_add_gate as _cluster_add_gate_mod
from stock_analyzer import portfolio as _portfolio_mod


def _thin_corr_df(tickers, pairs):
    import pandas as pd
    df = pd.DataFrame(0.0, index=tickers, columns=tickers)
    for t in tickers:
        df.loc[t, t] = 1.0
    for (a, b), c in pairs.items():
        df.loc[a, b] = c
        df.loc[b, a] = c
    return df


def test_pair_add_gate_thin_coverage_matches_explicit_empty_dict_in_grow_today():
    port_df = make_port_df([_winner_row()])
    df = _thin_corr_df(["AAA", "BBB"], {("AAA", "BBB"): 0.9})
    danger_pair = {"t1": "AAA", "t2": "BBB", "corr": 0.9, "level": "danger"}

    # Control: a real danger-tier pair genuinely blocks both endpoints -- the
    # independent variable below actually varies.
    control_blocks = _pair_add_gate_mod.add_block_map(df, [danger_pair], [], ["AAA", "BBB"])
    assert set(control_blocks.keys()) == {"AAA", "BBB"}
    grow_control = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                               pair_add_blocks=control_blocks)
    assert grow_control["add_positions"] == []

    # THE regression guard. This block asserted the OPPOSITE until an Opus
    # review caught it (2026-10-09): thin coverage used to discard the map
    # entirely, so the add went through and the pause vanished. Between 2 and
    # 19 overlapping observations the matrix holds REAL correlations, so this
    # fixture is not hypothetical -- a held recent IPO caps the listwise
    # intersection exactly this way.
    thin_blocks = _pair_add_gate_mod.add_block_map(
        df, [danger_pair], [], ["AAA", "BBB"],
        corr_coverage={"n_obs": _portfolio_mod.CORR_MIN_OBS_TRUSTED - 1},
    )
    # CorrYoung C3: the thin map is kept whole, gaining only the sample tags.
    assert (set(thin_blocks) == set(control_blocks)
            and all(thin_blocks[t]["sample"] == "thin" for t in thin_blocks)
            and {t: {k: v for k, v in e.items() if k not in ("sample", "n_obs")}
                 for t, e in thin_blocks.items()}
            == {t: {k: v for k, v in e.items() if k != "sample"}
                for t, e in control_blocks.items()}), (
        "thin coverage discarded a live suppression -- a short price history "
        "must not switch this gate off."
    )

    grow_thin = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                            pair_add_blocks=thin_blocks)
    # The pause survives end-to-end: no add. Since CorrYoung C3b it is held as
    # "couldn't be measured" (entry_held_adds, no gate id, no ledger row), not
    # recorded as a G-26 finding.
    assert grow_thin["add_positions"] == grow_control["add_positions"] == []
    assert grow_thin["pair_blocked_adds"] == [] and grow_control["pair_blocked_adds"] != []
    assert [h["ticker"] for h in grow_thin["entry_held_adds"]] == ["AAA"]
    assert grow_thin["entry_held_adds"][0]["check"] == "corr_unmeasured"
    assert grow_thin["entry_held_adds"][0]["gate_id"] is None
    assert grow_thin["pair_gate_checked"] is True


def test_pair_add_gate_thin_coverage_on_an_EMPTY_map_matches_explicit_empty_dict():
    """The disclosure half: when the map is legitimately EMPTY, thin coverage
    downgrades it to None -- and that must change nothing except the
    "couldn't check" flag. A live add is present in both runs so this can
    never pass as a vacuous [] == [].
    """
    port_df = make_port_df([_winner_row()])
    df = _thin_corr_df(["AAA", "BBB"], {("AAA", "BBB"): 0.9})
    warning_pair = {"t1": "AAA", "t2": "BBB", "corr": 0.9, "level": "warning"}

    control_blocks = _pair_add_gate_mod.add_block_map(df, [warning_pair], [], ["AAA", "BBB"])
    assert control_blocks == {}          # control: empty, NOT None
    thin_blocks = _pair_add_gate_mod.add_block_map(
        df, [warning_pair], [], ["AAA", "BBB"],
        corr_coverage={"n_obs": _portfolio_mod.CORR_MIN_OBS_TRUSTED - 1},
    )
    assert thin_blocks is None

    grow_none = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                            pair_add_blocks=thin_blocks)
    grow_empty = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                             pair_add_blocks={})

    assert [a["ticker"] for a in grow_none["add_positions"]] == ["AAA"]
    assert [a["ticker"] for a in grow_empty["add_positions"]] == ["AAA"]
    for key in ("add_positions", "pair_blocked_adds", "cluster_blocked_adds"):
        assert grow_none[key] == grow_empty[key], f"key {key!r} differs"
    # The only permitted difference: the render-layer "couldn't check" flag.
    assert grow_none["pair_gate_checked"] is False
    assert grow_empty["pair_gate_checked"] is True


def test_cluster_add_gate_thin_coverage_matches_explicit_empty_dict_in_grow_today():
    port_df = make_port_df([_winner_row()])
    df = _thin_corr_df(["AAA", "BBB"], {("AAA", "BBB"): 0.9})
    clusters = [{
        "tickers": ["AAA", "BBB"], "size": 2, "avg_internal_corr": 0.9,
        "combined_weight_pct": 20.0, "tier": "warning",
        "new_pairs": [["AAA", "BBB"]],
    }]

    control_blocks = _cluster_add_gate_mod.add_block_map(clusters, df, ["AAA", "BBB"], "2026-10-01")
    assert set(control_blocks.keys()) == {"AAA", "BBB"}
    grow_control = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                               cluster_add_blocks=control_blocks)
    assert grow_control["add_positions"] == []

    # Regression guard (see the pair sibling above): thin coverage must NOT
    # discard a firing map.
    thin_firing = _cluster_add_gate_mod.add_block_map(
        clusters, df, ["AAA", "BBB"], "2026-10-01",
        corr_coverage={"n_obs": _portfolio_mod.CORR_MIN_OBS_TRUSTED - 1},
    )
    assert (set(thin_firing) == set(control_blocks)
            and all(thin_firing[t]["sample"] == "thin" for t in thin_firing)
            and {t: {k: v for k, v in e.items() if k not in ("sample", "n_obs")}
                 for t, e in thin_firing.items()}
            == {t: {k: v for k, v in e.items() if k != "sample"}
                for t, e in control_blocks.items()}), (
        "thin coverage discarded a live cluster suppression."
    )
    grow_thin = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                            cluster_add_blocks=thin_firing)
    assert grow_thin["add_positions"] == []
    # CorrYoung C3b: held as "couldn't be measured", not recorded as G-25.
    assert grow_thin["cluster_blocked_adds"] == []
    assert grow_control["cluster_blocked_adds"] != []
    assert [h["check"] for h in grow_thin["entry_held_adds"]] == ["corr_unmeasured"]

    # The disclosure half: nothing held sits on a new pair, so the map is
    # legitimately EMPTY -- only then may thin coverage downgrade it.
    thin_blocks = _cluster_add_gate_mod.add_block_map(
        clusters, df, ["ZZZ"], "2026-10-01",
        corr_coverage={"n_obs": _portfolio_mod.CORR_MIN_OBS_TRUSTED - 1},
    )
    assert _cluster_add_gate_mod.add_block_map(clusters, df, ["ZZZ"], "2026-10-01") == {}
    assert thin_blocks is None

    grow_none = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                            cluster_add_blocks=thin_blocks)
    grow_empty = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                             cluster_add_blocks={})

    assert [a["ticker"] for a in grow_none["add_positions"]] == ["AAA"]
    assert [a["ticker"] for a in grow_empty["add_positions"]] == ["AAA"]

    for key in ("add_positions", "pair_blocked_adds", "cluster_blocked_adds"):
        assert grow_none[key] == grow_empty[key], f"key {key!r} differs"
    assert grow_none["cluster_gate_checked"] is False
    assert grow_empty["cluster_gate_checked"] is True


def test_thin_coverage_matches_explicit_empty_dict_in_build_daily_briefing():
    # Same invariant at the full build_daily_briefing level.
    port_df = make_port_df([_winner_row()])
    df = _thin_corr_df(["AAA", "BBB"], {("AAA", "BBB"): 0.9})
    # Warning tier, so the map is legitimately EMPTY -- the only case thin
    # coverage may downgrade. A danger-tier pair here would FIRE, and thin
    # coverage must never discard a firing map (see the two _grow_today
    # tests above, and the 2026-10-09 blocking review finding).
    warning_pair = {"t1": "AAA", "t2": "BBB", "corr": 0.9, "level": "warning"}
    thin_cov = {"n_obs": _portfolio_mod.CORR_MIN_OBS_TRUSTED - 1}

    assert _pair_add_gate_mod.add_block_map(df, [warning_pair], [], ["AAA", "BBB"]) == {}
    thin_pair_blocks = _pair_add_gate_mod.add_block_map(
        df, [warning_pair], [], ["AAA", "BBB"], corr_coverage=thin_cov,
    )
    assert thin_pair_blocks is None

    kwargs = dict(
        port_df=port_df, alert_list=[], risk_recs=[], news_items=[],
        macro_events=[], held_data={}, scanner_results=None,
        portfolio_value=100_000.0, today=_TODAY, market_context={"tone": "bull"},
        cluster_add_blocks={},
    )
    brief_none = build_daily_briefing(**kwargs, pair_add_blocks=thin_pair_blocks)
    brief_empty = build_daily_briefing(**kwargs, pair_add_blocks={})

    assert [a["ticker"] for a in brief_none["grow_today"]["add_positions"]] == ["AAA"]
    assert [a["ticker"] for a in brief_empty["grow_today"]["add_positions"]] == ["AAA"]
    # pair_gate_checked is the render-layer "couldn't check" disclosure field
    # that legitimately differs between None (couldn't check) and {} (checked,
    # clean). Every actual SUPPRESSION-decision key must still match exactly.
    _disclosure_only_keys = {"pair_gate_checked"}
    for key in brief_none["grow_today"]:
        if key in _disclosure_only_keys:
            continue
        assert brief_none["grow_today"][key] == brief_empty["grow_today"][key], (
            f"grow_today[{key!r}] differs"
        )
    assert brief_none["grow_today"]["pair_gate_checked"] is False
    assert brief_empty["grow_today"]["pair_gate_checked"] is True


# ── _grow_today: Personalized Discovery annotation ───────────────────────────

_WINNER_PROFILE = {
    "composite_low": 60.0, "composite_high": 90.0,
    "momentum_low": 60.0, "momentum_high": 90.0,
    "top_sectors": {"Healthcare"}, "n": 10,
}


def test_grow_today_new_pick_gets_personalized_match_when_traits_align():
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    scanner = _scanner_df([{"ticker": "NEW", "score": 70.0, "sector": "Healthcare"}])
    composites = {"NEW": {"total": COMPOSITE_BUY + 10, "rec": {"label": "Buy"}, "fundamentals_available": True}}
    grow = _grow_today(port_df, scanner, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       composites=composites, winner_profile=_WINNER_PROFILE)
    pick = find_item(grow["new_picks"], "NEW")
    assert pick is not None
    assert set(pick["personalized_match"]["matched_traits"]) == {"composite tier", "momentum", "sector"}
    assert pick["personalized_match"]["n_matched"] == 3


def test_grow_today_new_pick_personalized_match_empty_when_no_traits_align():
    # score=95 clears the momentum pre-filter (>= COMPOSITE_BUY) but sits
    # ABOVE the winner profile's momentum band (60-90); composite=95 likewise
    # sits above the composite band; sector is outside top_sectors.
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    scanner = _scanner_df([{"ticker": "NEW", "score": 95.0, "sector": "Energy"}])
    composites = {"NEW": {"total": 95.0, "rec": {"label": "Buy"}, "fundamentals_available": True}}
    grow = _grow_today(port_df, scanner, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       composites=composites, winner_profile=_WINNER_PROFILE)
    pick = find_item(grow["new_picks"], "NEW")
    assert pick is not None
    assert pick["personalized_match"] == {"matched_traits": [], "n_matched": 0}


def test_grow_today_new_pick_personalized_match_empty_when_profile_is_none():
    # Default (no winner_profile passed) — not enough history yet, must be
    # honest empty match, never a crash or a fabricated match. A composites
    # entry is required here so the pick clears the composite-fetch gate
    # (a None composite_score holds the pick out of new_picks entirely,
    # unrelated to Personalized Discovery).
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    scanner = _scanner_df([{"ticker": "NEW", "score": 70.0, "sector": "Healthcare"}])
    composites = {"NEW": {"total": COMPOSITE_BUY + 10, "rec": {"label": "Buy"}, "fundamentals_available": True}}
    grow = _grow_today(port_df, scanner, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       composites=composites)
    pick = find_item(grow["new_picks"], "NEW")
    assert pick is not None
    assert pick["personalized_match"] == {"matched_traits": [], "n_matched": 0}


def test_grow_today_add_position_never_gets_personalized_match():
    # Scope: new entries only, per F-220-Phase-2 precedent -- an add-to-winner
    # is a call already made once, not a fresh entry decision.
    port_df = make_port_df([_winner_row()])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       winner_profile=_WINNER_PROFILE)
    pick = find_item(grow["add_positions"], "AAA")
    assert pick is not None
    assert "personalized_match" not in pick


# ── Review Before Close: weak-large position flag ────────────────────────────

def test_weak_large_flag_fires_on_overweight_plus_weak_score():
    port_df = make_port_df([{
        "ticker": "AAA", "weight": LARGE_POSITION_WEIGHT_PCT + 2,
        "score": WEAK_CONVICTION_SCORE - 10,
    }])
    items = _review_list(port_df, [], [], {}, _TODAY, portfolio_value=100_000.0)
    item = find_item(items, "AAA")
    assert item is not None
    assert item["action"]["reason_key"] == "weak_large"


def test_weak_large_flag_silent_below_weight_threshold():
    port_df = make_port_df([{
        "ticker": "AAA", "weight": LARGE_POSITION_WEIGHT_PCT - 2,
        "score": WEAK_CONVICTION_SCORE - 10,
    }])
    items = _review_list(port_df, [], [], {}, _TODAY, portfolio_value=100_000.0)
    assert find_item(items, "AAA") is None


def test_weak_large_flag_silent_when_conviction_is_strong():
    # Overweight + STRONG is risk_advisor's single_name_concentration rec's
    # job, not this one's -- the two surfaces partition on WEAK_CONVICTION_SCORE
    # so they never double-fire on the same ticker.
    port_df = make_port_df([{
        "ticker": "AAA", "weight": LARGE_POSITION_WEIGHT_PCT + 2,
        "score": WEAK_CONVICTION_SCORE + 10,
    }])
    items = _review_list(port_df, [], [], {}, _TODAY, portfolio_value=100_000.0)
    assert find_item(items, "AAA") is None


def test_weak_large_flag_silent_when_score_withheld():
    # A withheld composite (fundamentals unavailable -- portfolio.
    # build_portfolio_df's "Score Available" flag) must not fire a false
    # weak-conviction trim card off a fabricated/NaN score, even when weight
    # is well past the large-position threshold.
    port_df = make_port_df([{
        "ticker": "AAA", "weight": LARGE_POSITION_WEIGHT_PCT + 2,
        "score": float("nan"),
    }])
    port_df["Score Available"] = False
    items = _review_list(port_df, [], [], {}, _TODAY, portfolio_value=100_000.0)
    assert find_item(items, "AAA") is None


def test_weak_large_flag_fires_when_score_available_is_explicitly_true():
    # Otherwise-identical to the withheld case above, contrasted with a real
    # measured weak score -- confirms the guard is specific to the withheld
    # flag, not an accidental blanket suppression.
    port_df = make_port_df([{
        "ticker": "AAA", "weight": LARGE_POSITION_WEIGHT_PCT + 2,
        "score": WEAK_CONVICTION_SCORE - 10,
    }])
    port_df["Score Available"] = True
    items = _review_list(port_df, [], [], {}, _TODAY, portfolio_value=100_000.0)
    assert find_item(items, "AAA") is not None


# ── Review Before Close: earnings-overweight dynamic floor ──────────────────
# A flat EARNINGS_OVERWEIGHT_TRIM_PCT (12%) assumed a fixed ~10-position
# portfolio: at N positions, pure equal-weight is 100/N, which exceeds 12%
# once N < ~8 -- so a concentrated, deliberate portfolio got flagged on
# nearly every name regardless of genuine over-concentration. Found against a
# real 7-position portfolio (2026-07-28) where 5/7 holdings tripped the flat
# 12% despite none exceeding equal-weight+TOLERANCE_WATCH (19.3% at N=7).
# _dynamic_overweight_floor(n) = clamp(100/n + TOLERANCE_WATCH,
# EARNINGS_OVERWEIGHT_TRIM_PCT, EARNINGS_OVERWEIGHT_TRIM_CEILING_PCT).

def _earn_rows(subject_ticker: str, subject_weight: float, n: int, filler_weight: float = 5.0):
    """`n` total port_df rows: one subject ticker plus (n-1) uninvolved fillers
    (not in held_data, so the earnings loop never touches them) -- just to
    pin len(port_df) at exactly `n` for the dynamic-floor calculation.

    score is pinned well above WEAK_CONVICTION_SCORE on every row so the
    sibling "weak large position" rule (out of scope for this change, and not
    deduped against this one -- see daily_briefing.py:1839) never co-fires and
    contaminates which item find_item() picks up after priority-sorting."""
    strong_score = WEAK_CONVICTION_SCORE + 20
    return [{"ticker": subject_ticker, "weight": subject_weight, "score": strong_score}] + [
        {"ticker": f"FILL{i}", "weight": filler_weight, "score": strong_score} for i in range(n - 1)
    ]


def test_earnings_overweight_trims_when_weight_exceeds_dynamic_floor():
    n = 8  # mid-range N -> floor is 100/8+5=17.5, unclamped by either bound
    floor = _dynamic_overweight_floor(n)
    assert EARNINGS_OVERWEIGHT_TRIM_PCT < floor < EARNINGS_OVERWEIGHT_TRIM_CEILING_PCT
    port_df = make_port_df(_earn_rows("AAA", floor + 3.0, n))
    held_data = {"AAA": {"earnings": "2026-07-29"}}
    items = _review_list(port_df, [], [], held_data, _TODAY, portfolio_value=100_000.0)
    item = find_item(items, "AAA")
    assert item is not None
    assert item["action"]["type"] == "TRIM_TO_TARGET"
    assert item["action"]["reason_key"] == "earnings"


def test_earnings_overweight_watches_when_weight_below_dynamic_floor_but_above_old_flat_threshold():
    # The key regression proof: this weight sits ABOVE the old flat 12%
    # trigger (so pre-fix code would have wrongly fired) but BELOW the new
    # N-aware floor for this position count -- must now WATCH, not trim.
    n = 8
    floor = _dynamic_overweight_floor(n)
    weight = (EARNINGS_OVERWEIGHT_TRIM_PCT + floor) / 2.0
    assert EARNINGS_OVERWEIGHT_TRIM_PCT < weight < floor
    port_df = make_port_df(_earn_rows("AAA", weight, n))
    held_data = {"AAA": {"earnings": "2026-07-29"}}
    items = _review_list(port_df, [], [], held_data, _TODAY, portfolio_value=100_000.0)
    item = find_item(items, "AAA")
    assert item is not None
    assert item["action"]["type"] == "WATCH"


def test_earnings_overweight_floor_clamps_to_ceiling_at_low_n():
    # Raw 100/3+5 = 38.3%, which must clamp DOWN to the ceiling -- otherwise a
    # hyper-concentrated 3-name book could ride an unreasonably large position
    # into a binary earnings print with no trim ever firing.
    n = 3
    floor = _dynamic_overweight_floor(n)
    assert floor == EARNINGS_OVERWEIGHT_TRIM_CEILING_PCT
    weight = EARNINGS_OVERWEIGHT_TRIM_CEILING_PCT + 3.0
    port_df = make_port_df(_earn_rows("AAA", weight, n, filler_weight=10.0))
    held_data = {"AAA": {"earnings": "2026-07-29"}}
    items = _review_list(port_df, [], [], held_data, _TODAY, portfolio_value=100_000.0)
    item = find_item(items, "AAA")
    assert item is not None
    assert item["action"]["type"] == "TRIM_TO_TARGET"


def test_earnings_overweight_floor_clamps_to_legacy_minimum_at_high_n():
    # Raw 100/20+5 = 10%, which must clamp UP to EARNINGS_OVERWEIGHT_TRIM_PCT
    # (12%) -- a diversified 20-name portfolio must stay AT LEAST as strict as
    # today's legacy flat threshold, never looser. Weight=11% sits between the
    # raw (10) and clamped (12) floor, so this proves the clamp -- not raw
    # 100/N+5 math -- governs the decision.
    n = 20
    floor = _dynamic_overweight_floor(n)
    assert floor == EARNINGS_OVERWEIGHT_TRIM_PCT
    port_df = make_port_df(_earn_rows("AAA", 11.0, n))
    held_data = {"AAA": {"earnings": "2026-07-29"}}
    items = _review_list(port_df, [], [], held_data, _TODAY, portfolio_value=100_000.0)
    item = find_item(items, "AAA")
    assert item is not None
    assert item["action"]["type"] == "WATCH"


def test_earnings_overweight_real_portfolio_none_fire_at_n7():
    # Direct regression test against the real 7-position portfolio that
    # motivated this fix (2026-07-28): under the flat 12% threshold, 5 of 7
    # holdings fired a TRIM_TO_TARGET card simultaneously despite none being
    # genuinely overweight for a 7-name book (floor at N=7 is 19.3%).
    # score pinned above WEAK_CONVICTION_SCORE on every row -- otherwise the
    # sibling weak-large-position rule (out of scope here, not deduped
    # against this one) independently co-fires on every position >=10%
    # weight and contaminates which item find_item() sees after sorting.
    strong_score = WEAK_CONVICTION_SCORE + 20
    port_df = _plain_port_df([   # no filler row: the earnings-week floor reads the position count
        {"ticker": "BKNG", "weight": 12.9, "score": strong_score},
        {"ticker": "EOG",  "weight": 9.4,  "score": strong_score},
        {"ticker": "GD",   "weight": 15.5, "score": strong_score},
        {"ticker": "LLY",  "weight": 16.2, "score": strong_score},
        {"ticker": "REGN", "weight": 18.2, "score": strong_score},
        {"ticker": "SPOT", "weight": 13.3, "score": strong_score},
        {"ticker": "V",    "weight": 14.5, "score": strong_score},
    ])
    held_data = {
        "REGN": {"earnings": "2026-07-30"},
        "GD":   {"earnings": "2026-07-29"},
        "V":    {"earnings": "2026-07-28"},
        "SPOT": {"earnings": "2026-08-01"},
        "BKNG": {"earnings": "2026-08-03"},
    }
    items = _review_list(port_df, [], [], held_data, _TODAY, portfolio_value=100_000.0)
    # EW C2 (2026-11-24, deliberate change): REGN at 18.2% is over
    # SINGLE_NAME_TRIM_TRIGGER, so earnings week keeps the standing trim to
    # SINGLE_NAME_CEILING even though it is under the 19.3% earnings-week line
    # ("earnings week never sizes looser than the week before"). The other four
    # names are at or under the trigger: no earnings-week TRIM, as before.
    regn = find_item(items, "REGN")
    assert regn is not None and regn["action"]["type"] == "TRIM_TO_TARGET"
    assert regn["action"]["target_weight"] == SINGLE_NAME_CEILING
    for ticker in ("GD", "V", "SPOT", "BKNG"):
        item = find_item(items, ticker)
        assert item is not None, f"{ticker} missing from Review Before Close"
        assert item["action"]["type"] == "WATCH", f"{ticker} unexpectedly fired a TRIM"


# ── _cross_reference ──────────────────────────────────────────────────────────
#
# _cross_reference() computes its OWN legacy verdict ('confirmed'/'mixed'/
# 'conflicted'/'caution'/'unverified') via a dedicated if/elif chain, AND
# separately calls signal_reconciliation.reconcile_signals() for a second,
# independently-computed verdict ('go'/'verify'/'caution'/'skip') stored under
# verdict_reconciled. app.py uses BOTH live in the UI -- the legacy `verdict`
# drives sorting/coloring/grouping in most surfaces (e.g. the "confirmed"
# bucket split at app.py ~22648), while verdict_reconciled['one_liner'] is
# rendered as the prominent explanation text (app.py ~5897, ~7479). These two
# verdicts are NOT guaranteed to agree, because reconcile_signals() has no
# concept of the analyst-revisions layer (Layer 5) that only the legacy chain
# considers -- see test_cross_reference_legacy_and_reconciled_verdicts_can_diverge
# below, which pins a concrete case where they disagree.

def _scanner_row(**overrides):
    row = dict(Signal="Buy", Score=80.0, RSI=60.0, Trend="Up")
    row.update(overrides)
    return row


def _held_df(ticker="AAA", signal=None, score=None):
    import pandas as pd
    return pd.DataFrame([{"Ticker": ticker, "Signal": signal, "Score": score}])


def test_cross_reference_confirmed_when_composite_agrees_no_conflicts():
    composites = {"AAA": {"rec": {"label": "Strong Buy"}, "total": 85.0}}
    result = _cross_reference("AAA", _scanner_row(), None, [], {}, _TODAY, composites=composites)
    assert result["verdict"] == "confirmed"


def test_cross_reference_unverified_not_held_no_composite():
    result = _cross_reference("AAA", _scanner_row(), None, [], {}, _TODAY)
    assert result["verdict"] == "unverified"
    assert "Run Analysis First" in result["verdict_label"]


def test_cross_reference_unverified_held_no_composite_uses_different_label():
    port_df = _held_df("AAA", signal=None, score=None)
    result = _cross_reference("AAA", _scanner_row(), port_df, [], {}, _TODAY)
    assert result["verdict"] == "unverified"
    assert result["is_held"] is True
    assert "Composite Signal Missing" in result["verdict_label"]


def test_cross_reference_composite_conflict_alone_gives_conflicted():
    port_df = _held_df("AAA", signal="Hold", score=50.0)
    result = _cross_reference("AAA", _scanner_row(), port_df, [], {}, _TODAY)
    assert result["verdict"] == "conflicted"
    assert "Composite vs Technical" in result["verdict_label"]


def test_cross_reference_sentiment_conflict_alone_gives_mixed():
    news = [{"ticker": "AAA", "compound": -0.5, "headline": "bad news"}]
    result = _cross_reference("AAA", _scanner_row(), None, news, {}, _TODAY)
    assert result["verdict"] == "mixed"
    assert "Negative News" in result["verdict_label"]


def test_cross_reference_earnings_conflict_alone_gives_caution():
    earnings_lookup = {"AAA": "2026-07-29"}  # 2 days out from _TODAY
    result = _cross_reference("AAA", _scanner_row(), None, [], {}, _TODAY, earnings_lookup=earnings_lookup)
    assert result["verdict"] == "caution"
    assert "Earnings Within" in result["verdict_label"]


def test_cross_reference_earnings_plus_composite_conflict_escalates_to_conflicted():
    # The docstring/comment above the verdict chain explicitly requires this:
    # earnings + another conflict must ESCALATE to "conflicted", not settle
    # for the lower "caution" tier earnings would give alone.
    port_df = _held_df("AAA", signal="Sell", score=30.0)
    earnings_lookup = {"AAA": "2026-07-29"}
    result = _cross_reference("AAA", _scanner_row(), port_df, [], {}, _TODAY, earnings_lookup=earnings_lookup)
    assert result["verdict"] == "conflicted"
    assert "Earnings + Signal Conflict" in result["verdict_label"]


def test_cross_reference_composite_and_sentiment_conflict_gives_multiple_conflicts():
    port_df = _held_df("AAA", signal="Sell", score=30.0)
    news = [{"ticker": "AAA", "compound": -0.5, "headline": "bad news"}]
    result = _cross_reference("AAA", _scanner_row(), port_df, news, {}, _TODAY)
    assert result["verdict"] == "conflicted"
    assert "Multiple Conflicts" in result["verdict_label"]


def test_cross_reference_analyst_downgrade_alone_gives_generic_mixed():
    # A revisions-only conflict (no composite/sentiment/earnings conflict)
    # still downgrades the verdict via the generic `elif conflicts:` branch,
    # with the plain "Mixed" label (not the specific Negative-News one).
    held_data = {"AAA": {"revisions": {"net": -3}}}
    result = _cross_reference("AAA", _scanner_row(), None, [], held_data, _TODAY)
    assert result["verdict"] == "mixed"
    assert result["verdict_label"] == "⚠️ Mixed"


def test_cross_reference_layers_checked_matches_agreed_plus_conflicts():
    result = _cross_reference("AAA", _scanner_row(), None, [], {}, _TODAY)
    assert result["layers_checked"] == len(result["agreed"]) + len(result["conflicts"])


def test_cross_reference_legacy_and_reconciled_verdicts_can_diverge():
    # Composite agrees with technical (Strong Buy, no conflict) and there's no
    # earnings/news conflict -- but an analyst-revisions downgrade (Layer 5,
    # legacy-only) still knocks the LEGACY verdict down to "mixed", while
    # reconcile_signals() -- which has no revisions input at all -- sees a
    # clean composite/momentum agreement and returns "go". Both fields ship
    # live in the same dict and are both rendered in the UI (see module note
    # above), so this is a real, currently-shipping inconsistency, not a test
    # artifact -- pinned here as documented current behaviour, not asserting
    # it's correct.
    port_df = _held_df("AAA", signal="Strong Buy", score=90.0)
    held_data = {"AAA": {"revisions": {"net": -3}}}
    result = _cross_reference("AAA", _scanner_row(), port_df, [], held_data, _TODAY)
    assert result["verdict"] == "mixed"
    assert result["verdict_reconciled"]["verdict"] == "go"


# ── _rewrite_macro_affected ────────────────────────────────────────────────────


def _macro_item(affected):
    return {
        "kind": "macro",
        "why": "stale placeholder",
        "_affected_all": affected,
        "_event_category": "Economic",
    }


def test_rewrite_macro_affected_drops_tickers_already_under_a_reduce_call():
    # GD has its own stop-breach SELL card elsewhere in Act Today; the macro
    # card's "Affected" list must not also list it under "hold through the
    # print" -- that reads as a contradictory second opinion on the same name.
    act = [_macro_item(["BKNG", "CRWD", "GD", "LLY", "SHOP"])]
    _rewrite_macro_affected(act, reduced={"GD"})
    assert act[0]["why"] == "Economic release today. Affected: BKNG, CRWD, LLY, SHOP."+' (1 affected name with its own Act Today call not listed)'


def test_rewrite_macro_affected_falls_back_when_every_ticker_is_already_reduced():
    act = [_macro_item(["GD", "CRWD"])]
    _rewrite_macro_affected(act, reduced={"GD", "CRWD"})
    assert "already carry today's own Act Today calls" in act[0]["why"]
    assert "GD" not in act[0]["why"]


def test_rewrite_macro_affected_leaves_non_macro_items_untouched():
    act = [{"kind": "stop_breach", "why": "unchanged"}]
    _rewrite_macro_affected(act, reduced={"GD"})
    assert act[0]["why"] == "unchanged"


def test_rewrite_macro_affected_is_case_insensitive_against_reduced_set():
    act = [_macro_item(["gd", "CRWD"])]
    _rewrite_macro_affected(act, reduced={"GD"})
    assert act[0]["why"] == "Economic release today. Affected: CRWD."+' (1 affected name with its own Act Today call not listed)'


def test_rewrite_macro_affected_leaves_broad_market_card_untouched():
    # No held ticker was affected at construction time (_affected_all is
    # empty) -- the original "Affected: broad market." why must survive
    # untouched, not get rewritten into a false "already carry today's own
    # calls" claim (there's nothing to have been filtered out).
    item = _macro_item([])
    item["why"] = "Economic release today. Affected: broad market."
    act = [item]
    _rewrite_macro_affected(act, reduced={"GD"})
    assert act[0]["why"] == "Economic release today. Affected: broad market."


def test_rewrite_macro_affected_keeps_reason_in_sync_with_filtered_why():
    # `_act_today()`'s consolidation step synthesizes `reason` from the
    # original (unfiltered) directive+why before this rewrite runs -- back-
    # compat consumers (quick_research, premarket movers) read `reason`
    # directly, so it must not keep the stale, unfiltered ticker list.
    item = _macro_item(["BKNG", "GD"])
    item["directive"] = "Hold through the print."
    item["reason"] = "Hold through the print. Economic release today. Affected: BKNG, GD."
    act = [item]
    _rewrite_macro_affected(act, reduced={"GD"})
    assert act[0]["why"] == "Economic release today. Affected: BKNG."+' (1 affected name with its own Act Today call not listed)'
    assert act[0]["reason"] == "Hold through the print. Economic release today. Affected: BKNG."+' (1 affected name with its own Act Today call not listed)'


# ── _portfolio_tuneup — beta/sharpe cards are NOT filtered at build ───────────
# BriefSkipSizeBlind B-C3 (docs/plans/brief-skip-size-blind-b3-spec.md). The beta and
# Sharpe Tune-up cards used to be dropped / chip-filtered at build against any
# non-news card on the name (2026-08-04 audit). They now pass intact; Home settles
# them against the live Act Today view (tests/test_tuneup_cover.py). The beta card
# carries `subject` (the name its text sells) and `trim_shares`.

def _beta_rec(tickers, priority="HIGH", trim_ticker=None, trim_shares=None):
    rec = {
        "type": "beta", "priority": priority, "title": "Portfolio Beta 1.8",
        "problem": "p", "recommendation": "Sell 50% of X",
        "root_tickers": [{"ticker": t} for t in tickers],
        "trim_shares": trim_shares,
    }
    if trim_ticker is not None:
        rec["beta_levers"] = {"target": 1.3, "trim": {"ticker": trim_ticker}}
    return rec


def _sharpe_rec(tickers, priority="HIGH"):
    return {
        "type": "sharpe", "priority": priority, "title": "Sharpe 0.4",
        "problem": "p", "recommendation": "For each drag position, trim 40-50%",
        "root_tickers": [{"ticker": t} for t in tickers],
    }


def test_tuneup_beta_card_is_never_dropped_or_chip_filtered_at_build():
    out = _portfolio_tuneup([_beta_rec(["NVDA", "AMD"], trim_ticker="NVDA", trim_shares=3)])
    assert len(out) == 1
    assert out[0]["tickers"] == ["NVDA", "AMD"]


def test_tuneup_has_no_acted_tickers_parameter():
    import inspect
    assert "acted_tickers" not in inspect.signature(_portfolio_tuneup).parameters


def test_tuneup_sharpe_card_chips_are_every_root_ticker():
    out = _portfolio_tuneup([_sharpe_rec(["TSLA", "COIN"])])
    assert len(out) == 1
    assert out[0]["tickers"] == ["TSLA", "COIN"]
    assert "subject" not in out[0]


def test_tuneup_beta_subject_is_the_trim_ticker_not_root_tickers_first():
    # Q9: root_tickers[0] was bought today and skipped; the text sells AMD
    out = _portfolio_tuneup([_beta_rec(["NVDA", "amd"], trim_ticker="amd", trim_shares=4)])
    assert out[0]["subject"] == "AMD"
    assert out[0]["trim_shares"] == 4


def test_tuneup_beta_without_a_trim_candidate_has_no_subject():
    for rec in (_beta_rec(["NVDA"]), _beta_rec(["NVDA"], trim_ticker="")):
        out = _portfolio_tuneup([rec])
        assert out[0]["subject"] is None
        assert out[0]["trim_shares"] is None
    rec = _beta_rec(["NVDA"])
    rec["beta_levers"] = {"target": 1.3, "trim": None}
    assert _portfolio_tuneup([rec])[0]["subject"] is None


def test_tuneup_non_trim_driver_types_never_filtered():
    # volatility/drawdown/tail/concentration recommend ADDING diversifiers, a
    # different action from a trim -> never suppressed even if their names overlap.
    for rtype in ("volatility", "drawdown", "tail_risk", "single_name_concentration"):
        rec = {
            "type": rtype, "priority": "HIGH", "title": "t", "problem": "p",
            "recommendation": "add a diversifier",
            "root_tickers": [{"ticker": "NVDA"}],
        }
        out = _portfolio_tuneup([rec])
        assert len(out) == 1, rtype
        assert out[0]["tickers"] == ["NVDA"], rtype


# ── _portfolio_tuneup — single-name card defers to a Brief sell (EW C3) ────────
# docs/plans/earnings-week-trim-c3-spec.md: the 🔧 single-name "Trim ... toward the
# 15% ceiling" card is dropped (with a visible reason in `deferred_out`) when a Brief
# sell names ITS ticker; kept with an earnings_note in case B; kept otherwise.

def _sn_rec(ticker="AAA", priority="HIGH", trim_shares=5):
    return {
        "type": "single_name_concentration", "priority": priority, "title": "AAA is 19% of the book",
        "problem": "p", "recommendation": "Trim AAA toward the 15% ceiling",
        "root_tickers": [{"ticker": ticker}],
        # DeferSizeBlind: the card's own whole-share size (risk_advisor `trim_shares`)
        "trim_shares": trim_shares,
    }


def _sn_book(w, n=8, ticker="AAA", shares=100):
    import pandas as pd
    rows = [{"Ticker": ticker, "Weight (%)": w, "Shares": shares}]
    rows += [{"Ticker": f"F{i}", "Weight (%)": 5.0, "Shares": 10} for i in range(n - 1)]
    return pd.DataFrame(rows)


def _sn_run(sells, days=None, w=19.0, n=8, rec=None, port=True):
    from stock_analyzer import act_sell_cover
    deferred = {}
    out = _portfolio_tuneup(
        [rec or _sn_rec()],
        sell_cover=(act_sell_cover.sell_cover_summary(*sells) if isinstance(sells, tuple)
                    else sells),
        earnings_days={} if days is None else {"AAA": days},
        port_df=_sn_book(w, n) if port else None, deferred_out=deferred)
    return out, deferred


_SN_DEFER = ("AAA already has a sell in today's Act Today call; its single-name ceiling card "
             f"returns if AAA is still over {SINGLE_NAME_CEILING:.0f}% after that.")


def _sn_texts(deferred):
    """{T: text} from the {T: {"text", "card"}} payload; also pins the payload shape."""
    for t, v in deferred.items():
        assert set(v) == {"text", "card"} and v["card"]["type"] == "single_name_concentration", t
        assert v["card"]["tickers"] == [t]
    return {t: v["text"] for t, v in deferred.items()}


@pytest.mark.parametrize("act, review", [
    # a sized review trim at least the card's own 5 shares (earnings / standing trim)
    ([], [{"ticker": "AAA", "action": {"type": "TRIM_TO_TARGET", "trim_shares": 5}}]),
    ([], [{"ticker": "AAA", "action": {"type": "TRIM_TO_TARGET", "trim_shares": 9}}]),
    ([{"kind": "stop_breach", "ticker": "AAA"}], []),                    # an exit
    ([{"kind": "deterioration_exit", "ticker": "AAA"}], []),
    ([{"kind": "deterioration_trim", "ticker": "AAA", "trim_shares": 5}], []),
    ([{"kind": "sell_signal", "ticker": "AAA", "min_trim": {"trim_shares": 6}}], []),
])
def test_tuneup_single_name_dropped_and_deferred_for_a_brief_sell(act, review):
    out, deferred = _sn_run((act, review))
    assert out == []
    assert _sn_texts(deferred) == {"AAA": _SN_DEFER}


@pytest.mark.parametrize("act, review", [
    # DeferSizeBlind: a sell smaller than (or of a size unknown against) the card's 5 shares
    # does NOT defer it; the build keeps the card (Home's reconcile adds the note)
    ([], [{"ticker": "AAA", "action": {"type": "TRIM_TO_TARGET", "trim_shares": 4}}]),
    ([], [{"ticker": "AAA", "action": {"type": "PROTECTIVE_TRIM", "trim_shares": 1}}]),
    ([], [{"ticker": "AAA", "action": {"type": "TRIM_TO_TARGET"}}]),     # legacy: no count
    ([{"kind": "deterioration_trim", "ticker": "AAA"}], []),             # legacy: no count
    ([{"kind": "deterioration_trim", "ticker": "AAA", "trim_shares": 0}], []),
    ([{"kind": "risk_off_derisk", "ticker": "AAA"}], []),                # owner Q2: never a cover
    ([{"kind": "sell_signal", "ticker": "AAA"}], []),                    # no min_trim: unknown
    ([{"kind": "sell_signal", "ticker": "AAA", "min_trim": {"trim_shares": 4}}], []),
])
def test_tuneup_single_name_kept_when_a_brief_sell_does_not_cover_it(act, review):
    out, deferred = _sn_run((act, review))
    assert [c["type"] for c in out] == ["single_name_concentration"]
    assert out[0]["subject"] == "AAA" and out[0]["trim_shares"] == 5
    assert "act_cover_note" not in out[0]            # the build adds no note: Home's reconcile does
    assert deferred == {}


def test_tuneup_a_card_that_sizes_no_trade_still_defers_to_any_sell():
    rec = _sn_rec(trim_shares=0)
    review = [{"ticker": "AAA", "action": {"type": "TRIM_TO_TARGET"}}]
    out, deferred = _sn_run(([], review), rec=rec)
    assert out == [] and _sn_texts(deferred) == {"AAA": _SN_DEFER}


def test_tuneup_a_legacy_rec_without_trim_shares_is_never_deferred_to_a_non_exit_sell():
    rec = _sn_rec()
    del rec["trim_shares"]
    review = [{"ticker": "AAA", "action": {"type": "TRIM_TO_TARGET", "trim_shares": 99}}]
    out, deferred = _sn_run(([], review), rec=rec)
    assert len(out) == 1 and out[0]["trim_shares"] is None and deferred == {}
    # an exit still defers it
    out, deferred = _sn_run(([{"kind": "stop_breach", "ticker": "AAA"}], []), rec=rec)
    assert out == [] and set(deferred) == {"AAA"}


def test_tuneup_deferred_payload_card_carries_subject_and_trim_shares():
    review = [{"ticker": "AAA", "action": {"type": "TRIM_TO_TARGET", "trim_shares": 5}}]
    _, deferred = _sn_run(([], review))
    assert deferred["AAA"]["card"]["subject"] == "AAA"
    assert deferred["AAA"]["card"]["trim_shares"] == 5


@pytest.mark.parametrize("act, review", [
    ([{"kind": "risk", "ticker": "AAA"}], []),                           # attribution, not a sell
    ([{"kind": "critical_news", "ticker": "AAA"}], []),
    ([], [{"ticker": "AAA", "action": {"type": "WATCH"}}]),              # earnings WATCH
    ([{"kind": "stop_breach", "ticker": "ZZZ"}], []),                    # another name's exit
])
def test_tuneup_single_name_kept_when_no_brief_sell_names_it(act, review):
    out, deferred = _sn_run((act, review))
    assert [c["type"] for c in out] == ["single_name_concentration"]
    assert "earnings_note" not in out[0]
    assert deferred == {}


def test_tuneup_single_name_case_b_keeps_card_with_earnings_note():
    # N=8, w=16.0 (<= the 17.5 earnings-week line), earnings in 3d, no Brief sell
    out, deferred = _sn_run(set(), days=3, w=16.0, n=8)
    assert len(out) == 1 and deferred == {}
    assert out[0]["earnings_note"].startswith("Earnings in 3d: at or under the 17.5% earnings-week line")


@pytest.mark.parametrize("days", [8, -1, None])
def test_tuneup_single_name_no_note_out_of_the_window(days):
    out, _ = _sn_run(set(), days=days, w=16.0, n=8)
    assert len(out) == 1 and "earnings_note" not in out[0]


def test_tuneup_single_name_unknown_weight_keeps_card_without_a_note():
    import pandas as pd
    out, deferred = _sn_run(set(), days=3, port=False)          # no book at all
    assert len(out) == 1 and "earnings_note" not in out[0] and deferred == {}
    nan_book = pd.DataFrame([{"Ticker": "AAA", "Weight (%)": float("nan"), "Shares": 10}])
    deferred = {}
    out = _portfolio_tuneup([_sn_rec()], sell_cover={}, earnings_days={"AAA": 3},
                            port_df=nan_book, deferred_out=deferred)
    assert len(out) == 1 and "earnings_note" not in out[0] and deferred == {}


def test_tuneup_single_name_boundary_n10_w15_note_w15_1_deferred():
    # plan §7 item 4: N=10 -> floor 15.0 (== SINGLE_NAME_CEILING)
    out, deferred = _sn_run(set(), days=3, w=15.0, n=10)
    assert len(out) == 1 and "earnings_note" in out[0] and deferred == {}
    review = [{"ticker": "AAA", "action": {"type": "TRIM_TO_TARGET", "trim_shares": 5}}]
    out, deferred = _sn_run(([], review), days=3, w=15.1, n=10)
    assert out == [] and _sn_texts(deferred) == {"AAA": _SN_DEFER}


def test_tuneup_deferred_payload_card_is_the_card_that_would_have_been_shown():
    # R3-B1: Home restores exactly this dict when the Act Today view no longer sells the name
    kept, _ = _sn_run(set(), days=3, w=16.0, n=8)
    review = [{"ticker": "AAA", "action": {"type": "TRIM_TO_TARGET", "trim_shares": 5}}]
    out, deferred = _sn_run(([], review), days=3, w=16.0, n=8)
    assert out == [] and deferred["AAA"]["card"] == kept[0]


def test_tuneup_single_name_defaults_leave_old_callers_unchanged():
    # no sell_cover / port_df / deferred_out at all (every pre-C3 caller)
    out = _portfolio_tuneup([_sn_rec()])
    assert len(out) == 1 and "earnings_note" not in out[0]


def test_tuneup_deferral_never_touches_beta_or_other_single_name_cards():
    deferred = {}
    out = _portfolio_tuneup([_beta_rec(["BBB", "CCC"]), _sn_rec("AAA"), _sn_rec("DDD")],
                            sell_cover={"AAA": {"exit": True, "shares": None},
                                        "BBB": {"exit": True, "shares": None}},
                            earnings_days={}, port_df=_sn_book(19.0), deferred_out=deferred)
    assert [c["type"] for c in out] == ["beta", "single_name_concentration"]
    assert out[1]["tickers"] == ["DDD"]
    assert _sn_texts(deferred) == {"AAA": _SN_DEFER}


# ── _act_today — deterioration TRIM/EXIT directive, sub-1-share holdings ──────
# d["shares"] is 0 when the count is unknown (exit_advisor.py now reports the
# exact fractional count, 2026-10-28; fractions: tests/test_exact_shares.py).
# 2026-08-05 audit finding:
# the TRIM directive's suggested-quantity clause combined a max(1, ...) floor
# with that 0 to read "1 of 0 shares"; the EXIT directive had the same class
# of defect ("exit most/all of 0 shares"). Both must fall back to a
# share-count-free phrasing instead.

def _deterioration_item(tier, shares):
    return {
        "tier": tier, "ticker": "ABC", "shares": shares,
        "dd_from_peak_pct": -12.0, "peak": 10.0, "trend_ma": 50,
        "below_ma_count": 3, "rel_strength": -2.0,
        "trim_floor": 10.0, "exit_floor": 20.0,
        "pnl_pct": -5.0, "weight_pct": 2.0, "price": 95.5,
    }


def test_act_today_trim_directive_omits_share_count_when_shares_truncate_to_zero():
    port_df = make_port_df([{"ticker": "ZZZ"}])
    items = _act_today(
        port_df, [], [], [], [], _TODAY,
        deterioration=[_deterioration_item("TRIM", 0)],
    )
    assert len(items) == 1
    directive = items[0]["directive"]
    assert "of 0 shares" not in directive
    assert "reduction is a reasonable floor" in directive


def test_act_today_trim_directive_includes_share_count_when_shares_present():
    port_df = make_port_df([{"ticker": "ZZZ"}])
    items = _act_today(
        port_df, [], [], [], [], _TODAY,
        deterioration=[_deterioration_item("TRIM", 10)],
    )
    directive = items[0]["directive"]
    assert "of 10 shares" in directive


def test_act_today_exit_directive_falls_back_when_shares_truncate_to_zero():
    port_df = make_port_df([{"ticker": "ZZZ"}])
    items = _act_today(
        port_df, [], [], [], [], _TODAY,
        deterioration=[_deterioration_item("EXIT", 0)],
    )
    assert len(items) == 1
    directive = items[0]["directive"]
    assert "of 0 shares" not in directive
    assert directive.startswith("Sell all of ABC.")      # SellSignalEitherOr A4: no count, no "0 shares"


def test_act_today_exit_directive_includes_share_count_when_shares_present():
    port_df = make_port_df([{"ticker": "ZZZ"}])
    items = _act_today(
        port_df, [], [], [], [], _TODAY,
        deterioration=[_deterioration_item("EXIT", 10)],
    )
    directive = items[0]["directive"]
    assert directive.startswith("Sell all 10 shares of ABC.")      # SellSignalEitherOr A4


# DeferSizeBlind: the Act deterioration TRIM carries its whole-share suggestion as a
# structured `trim_shares` (the directive prints the same number); `shares` stays None.

@pytest.mark.parametrize("shares", [10, 40, 400, 3.9, 1.0, 0.4, 0])
def test_act_today_trim_item_carries_structured_trim_shares(shares):
    import math
    from stock_analyzer.constants import DETERIORATION_TRIM_SUGGESTED_PCT
    port_df = make_port_df([{"ticker": "ZZZ"}])
    items = _act_today(port_df, [], [], [], [], _TODAY,
                       deterioration=[_deterioration_item("TRIM", shares)])
    item = find_item(items, "ABC")
    want = max(0, math.floor(shares * DETERIORATION_TRIM_SUGGESTED_PCT / 100)) if shares > 0 else 0
    assert item["trim_shares"] == want and isinstance(item["trim_shares"], int)
    assert item["shares"] is None                       # by design: not a full-position count


def test_act_today_exit_item_trim_shares_is_zero_and_shares_stays_the_exit_count():
    port_df = make_port_df([{"ticker": "ZZZ"}])
    items = _act_today(port_df, [], [], [], [], _TODAY,
                       deterioration=[_deterioration_item("EXIT", 10)])
    item = find_item(items, "ABC")
    assert item["trim_shares"] == 0 and item["shares"] == 10


def test_the_new_trim_shares_key_is_not_persisted_to_exit_signals():
    # app.py's capture block builds each exit_signals row from named keys only.
    from pathlib import Path
    src = Path(__file__).resolve().parents[1].joinpath("app.py").read_text(encoding="utf-8")
    seg = src[src.index("_exit_signals_to_save = []"):src.index("db.save_exit_signals_batch(_exit_signals_to_save)")]
    assert "trim_shares" not in seg and "**_es_item" not in seg


# ── Act Today / Review — deterioration items must carry price/dd_from_peak_pct/
# below_ma_count/rel_strength forward (2026-08-05 bug fix). exit_advisor.py's
# deterioration_signals() already computes all of these, but the Act Today
# (TRIM/EXIT) and Review WATCH item literals dropped them, so app.py's
# exit-signal capture block (which reads item.get("price") etc. off these
# same dicts) always persisted NULLs for a field the engine actually knew.

def test_act_today_trim_item_carries_price_and_deterioration_fields_forward():
    port_df = make_port_df([{"ticker": "ZZZ"}])
    items = _act_today(
        port_df, [], [], [], [], _TODAY,
        deterioration=[_deterioration_item("TRIM", 10)],
    )
    item = find_item(items, "ABC")
    assert item is not None
    assert item["price"] == 95.5
    assert item["dd_from_peak_pct"] == -12.0
    assert item["below_ma_count"] == 3
    assert item["rel_strength"] == -2.0


def test_act_today_exit_item_carries_price_and_deterioration_fields_forward():
    port_df = make_port_df([{"ticker": "ZZZ"}])
    items = _act_today(
        port_df, [], [], [], [], _TODAY,
        deterioration=[_deterioration_item("EXIT", 10)],
    )
    item = find_item(items, "ABC")
    assert item is not None
    assert item["price"] == 95.5
    assert item["dd_from_peak_pct"] == -12.0
    assert item["below_ma_count"] == 3
    assert item["rel_strength"] == -2.0


def test_review_watch_item_carries_price_pnl_and_deterioration_fields_forward():
    port_df = make_port_df([{"ticker": "ZZZ"}])
    items = _review_list(
        port_df, [], [], {}, _TODAY, portfolio_value=100_000.0,
        deterioration=[_deterioration_item("WATCH", 10)],
    )
    item = find_item(items, "ABC")
    assert item is not None
    assert item["price"] == 95.5
    assert item["dd_from_peak_pct"] == -12.0
    assert item["below_ma_count"] == 3
    assert item["rel_strength"] == -2.0
    assert item["pnl_pct"] == -5.0


def test_review_watch_item_deduped_when_ticker_already_in_act_today():
    # act_today dedup: a WATCH-tier deterioration item is suppressed here when
    # its ticker already appears in act_today (single-surface rule) -- this
    # must still hold with the new fields carried forward.
    port_df = make_port_df([{"ticker": "ZZZ"}])
    items = _review_list(
        port_df, [], [], {}, _TODAY, portfolio_value=100_000.0,
        act_today=[{"ticker": "ABC"}],
        deterioration=[_deterioration_item("WATCH", 10)],
    )
    assert find_item(items, "ABC") is None


# ── Act Today — mechanical exit wins over deterioration_exit on the same
# ticker (dedup at build time, before consolidation). This is the boundary
# case the exit-signal capture block (app.py) relies on: it only persists
# rows for kind in {deterioration_trim, deterioration_exit, risk_off_derisk},
# so a ticker whose consolidated card ends up "stop_breach" must never have
# also entered act_today as a deterioration_exit -- otherwise the capture
# loop's `continue` on the mechanical kind would correctly skip it, but only
# because the deterioration item was never added in the first place.

def test_stop_breach_suppresses_deterioration_exit_on_same_ticker():
    port_df = make_port_df([{"ticker": "ABC", "gap_to_stop": -1.0}])
    items = _act_today(
        port_df, [], [], [], [], _TODAY,
        deterioration=[_deterioration_item("EXIT", 10)],
    )
    matches = [i for i in items if i.get("ticker") == "ABC"]
    assert len(matches) == 1
    assert matches[0]["kind"] == "stop_breach"


def test_stop_breach_why_says_at_or_just_above_when_price_above_stop_in_rounding_band():
    # SAP 2026-10-29: price 233.03 vs stop 233.02, gap rounds to +0.0% -> still
    # a breach (kept), but the text must not claim a close BELOW the stop.
    port_df = make_port_df([{"ticker": "SAP", "price": 233.03, "stop": 233.02,
                             "gap_to_stop": 0.0}])
    item = find_item(_act_today(port_df, [], [], [], [], _TODAY), "SAP")
    assert item["kind"] == "stop_breach"
    assert "is at or just above the" in item["why"]
    assert "is below" not in item["why"]


def test_stop_breach_why_says_is_below_when_price_below_stop():
    port_df = make_port_df([{"ticker": "SAP", "price": 230.0, "stop": 233.02,
                             "gap_to_stop": -1.3}])
    item = find_item(_act_today(port_df, [], [], [], [], _TODAY), "SAP")
    assert item["kind"] == "stop_breach"
    assert "is below the" in item["why"]
    assert "(gap -1.3%)" in item["why"]


def test_macro_affected_strips_reduce_names_only_not_watch_only_names():
    # 2026-10-29: the macro card hid names that only carried a WATCH card
    # because all_flagged_tickers (any card) was used instead of the reduce set.
    from stock_analyzer import decision_bucket
    act = [_macro_item(["AAA", "BBB", "CCC"]),
           {"kind": "stop_breach", "ticker": "AAA", "why": "x"}]
    review = [{"ticker": "BBB", "action": {"type": "WATCH"}}]
    reduced = decision_bucket.reduce_call_tickers(act, review)
    assert reduced == {"AAA"}
    assert "BBB" in decision_bucket.all_flagged_tickers(act, review)
    _rewrite_macro_affected(act, reduced)
    assert act[0]["why"].endswith("Affected: BBB, CCC."+' (1 affected name with its own Act Today call not listed)')


def test_build_daily_briefing_macro_affected_keeps_watch_only_name(monkeypatch):
    # Wiring pin for the 2026-10-29 fix: build_daily_briefing must strip only
    # reduce-call names (AAA, stop breach) from the macro card, NOT every
    # flagged name (BBB carries a non-news deterioration WATCH card).
    import stock_analyzer.daily_briefing as _db
    watch = {**_deterioration_item("WATCH", 10), "ticker": "BBB"}
    monkeypatch.setattr(_db, "deterioration_signals", lambda *a, **k: [watch])
    port_df = make_port_df([
        {"ticker": "AAA", "weight": 5.0, "gap_to_stop": -1.0},
        {"ticker": "BBB", "weight": 5.0},
    ])
    macro_events = [{
        "impact": _MACRO_HIGH, "date": _TODAY, "category": "Economic",
        "event": "GDP", "affected_tickers": ["AAA", "BBB"],
    }]
    brief = build_daily_briefing(
        port_df=port_df, alert_list=[], risk_recs=[], news_items=[],
        macro_events=macro_events, held_data={}, scanner_results=None,
        portfolio_value=100_000.0, today=_TODAY, market_context={"tone": "bull"},
    )
    assert find_item(brief["review_list"], "BBB") is not None  # the WATCH exists
    assert find_item(brief["act_today"], "AAA")["kind"] == "stop_breach"
    macro = next(i for i in brief["act_today"] if i.get("kind") == "macro")
    assert macro["why"].endswith("Affected: BBB."+' (1 affected name with its own Act Today call not listed)')


def test_build_daily_briefing_macro_affected_drops_risk_off_trim_name(monkeypatch):
    # 2026-10-29 #19b: a name that lands a "Trim - Risk-Off" card AFTER the first
    # act list is built must still be stripped from the macro "Affected" list.
    import stock_analyzer.daily_briefing as _db
    monkeypatch.setattr(_db, "deterioration_signals", lambda *a, **k: [])
    ro = {"kind": "risk_off_derisk", "ticker": "CCC", "priority": "high",
          "icon": "🛡️", "title": "CCC — Trim - Risk-Off", "why": "fragile book",
          "directive": "Trim", "weight": 5.0}
    monkeypatch.setattr(_db.exit_advisor, "assess_risk_off_derisk",
                        lambda *a, **k: [dict(ro)])
    port_df = make_port_df([
        {"ticker": "BBB", "weight": 5.0},
        {"ticker": "CCC", "weight": 5.0},
    ])
    macro_events = [{
        "impact": _MACRO_HIGH, "date": _TODAY, "category": "Economic",
        "event": "GDP", "affected_tickers": ["BBB", "CCC"],
    }]
    brief = build_daily_briefing(
        port_df=port_df, alert_list=[], risk_recs=[], news_items=[],
        macro_events=macro_events, held_data={}, scanner_results=None,
        portfolio_value=100_000.0, today=_TODAY, market_context={"tone": "bull"},
    )
    assert find_item(brief["act_today"], "CCC")["kind"] == "risk_off_derisk"
    macro = next(i for i in brief["act_today"] if i.get("kind") == "macro")
    assert macro["why"].endswith("Affected: BBB."+' (1 affected name with its own Act Today call not listed)')


def test_macro_item_carries_release_date_and_time_for_render_swap():
    # 2026-10-30 #13: the memoized Brief can't check the clock, so the macro
    # card carries the event's date/time for macro_release.refresh_macro_card.
    port_df = make_port_df([{"ticker": "AAA", "weight": 5.0}])
    macro_events = [{
        "impact": _MACRO_HIGH, "date": _TODAY, "category": "Economic",
        "event": "GDP", "affected_tickers": ["AAA"], "time_et": "08:30",
    }]
    brief = build_daily_briefing(
        port_df=port_df, alert_list=[], risk_recs=[], news_items=[],
        macro_events=macro_events, held_data={}, scanner_results=None,
        portfolio_value=100_000.0, today=_TODAY, market_context={"tone": "bull"},
    )
    macro = next(i for i in brief["act_today"] if i.get("kind") == "macro")
    assert macro["_event_date"] == _TODAY
    assert macro["_event_time_et"] == "08:30"


def test_affected_text_caps_at_five_with_more_tail():
    from stock_analyzer.daily_briefing import _affected_text
    assert _affected_text(list("ABCDE")) == "A, B, C, D, E"
    assert "more" not in _affected_text(list("ABCDE"))
    assert _affected_text(list("ABCDEFG")) == "A, B, C, D, E +2 more"
    assert _affected_text([]) == ""


# ── sold_today suppression (SAP buy-after-exit bug, 2026-08-26) ───────────────
# When a user sells a position, the exit advisor stops watching it, so
# _act_blocked (built from exit/reduce calls on HELD tickers) has no memory of
# the exit. The sold_today parameter closes this gap by blocking just-sold
# tickers from re-appearing as new-pick or add-to-winner recommendations.

def test_add_to_winner_suppressed_by_sold_today():
    # Add-to-winner block: SAP is currently held (so it would normally qualify)
    # but was partially sold today — must be blocked.
    port_df = make_port_df([{"ticker": "SAP", "weight": 5.0, "score": COMPOSITE_BUY + 5}])
    items = _adds(port_df, sold_today={"SAP"})
    assert find_item(items, "SAP") is None


def test_grow_today_new_pick_suppressed_by_sold_today():
    port_df = make_port_df([])
    scanner = _scanner_df([{"ticker": "SAP", "score": COMPOSITE_BUY + 10, "sector": "Tech"}])
    composites = {"SAP": {"total": COMPOSITE_BUY + 10, "rec": {"label": "Buy"}, "fundamentals_available": True}}
    grow = _grow_today(port_df, scanner, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       composites=composites, sold_today={"SAP"})
    assert find_item(grow["new_picks"], "SAP") is None


def test_grow_today_new_pick_not_suppressed_for_unsold_ticker():
    port_df = make_port_df([])
    scanner = _scanner_df([{"ticker": "SAP", "score": COMPOSITE_BUY + 10, "sector": "Tech"}])
    composites = {"SAP": {"total": COMPOSITE_BUY + 10, "rec": {"label": "Buy"}, "fundamentals_available": True}}
    grow = _grow_today(port_df, scanner, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       composites=composites, sold_today={"OTHER"})
    assert find_item(grow["new_picks"], "SAP") is not None


def test_build_daily_briefing_sold_today_suppressed_via_trades_df():
    """A today's SELL in trades_df blocks the ticker from grow_today new_picks."""
    import pandas as pd
    port_df = make_port_df([])
    scanner = _scanner_df([{"ticker": "SAP", "score": COMPOSITE_BUY + 10, "sector": "Tech"}])
    composites = {"SAP": {"total": COMPOSITE_BUY + 10, "rec": {"label": "Buy"}, "fundamentals_available": True}}
    # traded_at in UTC ISO8601 format, matching today (2026-07-27 in ET)
    trades_df = pd.DataFrame([{
        "ticker": "SAP",
        "action": "SELL",
        "shares": 7,
        "price": 210.0,
        "traded_at": f"{_TODAY.isoformat()}T13:00:00+00:00",
    }])
    brief = build_daily_briefing(
        port_df, [], [], [], [], {}, scanner, 100_000.0, _TODAY,
        market_context={"tone": "bull"},
        grow_composites=composites,
        trades_df=trades_df,
    )
    grow = brief.get("grow_today", {})
    assert find_item(grow.get("new_picks", []), "SAP") is None


def test_build_daily_briefing_sold_today_suppression_misses_yesterday_sell():
    """A SELL from yesterday must NOT suppress the ticker today."""
    import pandas as pd
    from datetime import timedelta
    port_df = make_port_df([])
    scanner = _scanner_df([{"ticker": "SAP", "score": COMPOSITE_BUY + 10, "sector": "Tech"}])
    composites = {"SAP": {"total": COMPOSITE_BUY + 10, "rec": {"label": "Buy"}, "fundamentals_available": True}}
    yesterday = _TODAY - timedelta(days=1)
    trades_df = pd.DataFrame([{
        "ticker": "SAP",
        "action": "SELL",
        "shares": 7,
        "price": 210.0,
        "traded_at": f"{yesterday.isoformat()}T13:00:00+00:00",
    }])
    brief = build_daily_briefing(
        port_df, [], [], [], [], {}, scanner, 100_000.0, _TODAY,
        market_context={"tone": "bull"},
        grow_composites=composites,
        trades_df=trades_df,
    )
    grow = brief.get("grow_today", {})
    assert find_item(grow.get("new_picks", []), "SAP") is not None


def test_build_daily_briefing_sold_today_mixed_offset_traded_at():
    """Mixed-offset traded_at (the blocking fix: format='ISO8601' required)
    must still suppress the ticker, not silently drop the row as NaT."""
    import pandas as pd
    port_df = make_port_df([])
    scanner = _scanner_df([{"ticker": "SAP", "score": COMPOSITE_BUY + 10, "sector": "Tech"}])
    composites = {"SAP": {"total": COMPOSITE_BUY + 10, "rec": {"label": "Buy"}, "fundamentals_available": True}}
    # Mix: UTC +00:00 and ET offset -04:00 in the same frame (normalize_traded_at shape)
    trades_df = pd.DataFrame([
        {"ticker": "SAP", "action": "SELL", "shares": 7, "price": 210.0,
         "traded_at": f"{_TODAY.isoformat()}T13:00:00+00:00"},
        {"ticker": "OTHER", "action": "BUY", "shares": 5, "price": 100.0,
         "traded_at": f"{_TODAY.isoformat()}T09:30:00-04:00"},
    ])
    brief = build_daily_briefing(
        port_df, [], [], [], [], {}, scanner, 100_000.0, _TODAY,
        market_context={"tone": "bull"},
        grow_composites=composites,
        trades_df=trades_df,
    )
    grow = brief.get("grow_today", {})
    assert find_item(grow.get("new_picks", []), "SAP") is None


# ── Zero-holdings book (empty port_df) ───────────────────────────────────────
# build_portfolio_df({}, {}) returns a 0x0 DataFrame with NO columns, so the
# `port_df is not None` guard did NOT make port_df["Ticker"] safe: all four
# decision functions raised KeyError('Ticker') on that shape. LATENT, not a live
# crash -- two upstream guards (app.py:4401 st.stop(), headless_alert_engine.py's
# empty_port_df early return) mean it was never reached in production. Fixed as
# defence-in-depth so relaxing either guard cannot resurface it silently.
# Regression for the _has_positions/_held_tickers/_port_rows helpers.

def test_build_portfolio_df_empty_really_has_no_ticker_column():
    """Pins the upstream shape these guards exist for. If build_portfolio_df
    ever starts returning a typed empty frame, this test says so loudly rather
    than letting the guards quietly become dead code."""
    from stock_analyzer.portfolio import build_portfolio_df
    df = build_portfolio_df({}, {}, held_stops=hs_for({}))
    assert df.empty
    assert "Ticker" not in df.columns


def test_held_tickers_helpers_tolerate_every_empty_shape():
    import pandas as pd
    from stock_analyzer.daily_briefing import _has_positions, _held_tickers, _port_rows
    from stock_analyzer.portfolio import build_portfolio_df
    for empty in (None, pd.DataFrame(), build_portfolio_df({}, {}, held_stops=hs_for({}))):
        assert _has_positions(empty) is False
        assert _held_tickers(empty) == set()
        assert _port_rows(empty, "SAP").empty
    held = _plain_port_df([{"ticker": "SAP"}])   # no filler row: the helper reads the real ticker set
    assert _has_positions(held) is True
    assert _held_tickers(held) == {"SAP"}
    assert len(_port_rows(held, "SAP")) == 1
    assert _port_rows(held, "NOPE").empty


def test_build_daily_briefing_survives_a_zero_holdings_book():
    """The whole brief must build for a user who holds nothing — this raised
    KeyError('Ticker') in _grow_today, _act_today and
    _review_list before the fix (latent: upstream guards stopped it reaching
    here in production)."""
    scanner = _scanner_df([{"ticker": "SAP", "score": COMPOSITE_BUY + 10, "sector": "Tech"}])
    composites = {"SAP": {"total": COMPOSITE_BUY + 10, "rec": {"label": "Buy"}, "fundamentals_available": True}}
    from stock_analyzer.portfolio import build_portfolio_df
    brief = build_daily_briefing(
        build_portfolio_df({}, {}, held_stops=hs_for({})), [], [], [], [], {}, scanner, 100_000.0, _TODAY,
        market_context={"tone": "bull"},
        grow_composites=composites,
    )
    # A zero-holdings user can still be shown new picks — nothing is held, so
    # nothing can be blocked as already-held.
    assert find_item(brief.get("grow_today", {}).get("new_picks", []), "SAP") is not None
    assert brief.get("act_today") == []
    assert brief.get("review_list") == []


# ── _cross_reference: scanner_row_is_synthetic — label-fix tests (F-26 fix) ──
#
# The direct-call tests below pin the function-level contract: that
# scanner_row_is_synthetic=True works correctly when the flag is handed to
# _cross_reference.  They do NOT verify the wiring at the call site inside
# the former buy-candidates lane (retired 2026-10-15; its two WIRING tests
# were removed with it -- Grow Today's add loop does not call _cross_reference,
# queued as N2 in docs/plans/grow-today-owns-buys.md).


# ── Wiring test A — RSI / key contract through the real producer ─────────────
# ── Wiring test B — fail-open boundary through the real producer ──────────────
def _synth_row():
    """Minimal synthetic dict shaped like an add-to-winner scanner row."""
    return {"Signal": "Strong Buy", "Score": float(COMPOSITE_BUY + 15), "Trend": "Strong Buy"}


# ── Test 1 — fabricated-RSI invariant ────────────────────────────────────────
def test_synthetic_add_winner_no_rsi_in_agreed_or_conflicts():
    """No RSI clause must appear in agreed or conflicts for a synthetic row.

    Mutation guide: add "RSI": 0 to _synth_row() AND call with
    scanner_row_is_synthetic=False — the regex below must FAIL.
    """
    result = _cross_reference(
        "AAA", _synth_row(), None, [], {}, _TODAY,
        scanner_row_is_synthetic=True,
    )
    all_text = " ".join(result["agreed"] + result["conflicts"])
    assert not re.search(r"\bRSI\b", all_text), (
        f"RSI appeared in agreed/conflicts: {result['agreed'] + result['conflicts']}"
    )


# ── Test 2 — label policy pin ─────────────────────────────────────────────────
def test_real_scanner_row_layer1_starts_with_momentum_not_technical():
    """Real scanner row: Layer 1 must say 'Momentum:' and nothing in
    agreed/conflicts may contain the word 'Technical'.

    Mutation guide: change 'Momentum:' back to 'Technical:' in the Layer 1
    f-string — the second assert below must FAIL.
    """
    result = _cross_reference("AAA", _scanner_row(), None, [], {}, _TODAY)
    layer1_entries = [
        s for s in result["agreed"] + result["conflicts"]
        if s.startswith("Momentum:")
    ]
    assert len(layer1_entries) >= 1, "Expected at least one Momentum: Layer-1 entry"
    assert not any(
        "Technical" in s for s in result["agreed"] + result["conflicts"]
    ), f"'Technical' found: {result['agreed'] + result['conflicts']}"


# ── Test 3 — no-duplicate-number ─────────────────────────────────────────────
def test_synthetic_composite_score_appears_at_most_once_across_all_layers():
    """Layer 1 is skipped for synthetic rows, so the composite score (which
    would have appeared both in the fabricated Layer-1 text AND in Layer-2's
    composite line) now appears at most once.
    """
    scr = float(COMPOSITE_BUY + 20)
    synthetic = {"Signal": "Strong Buy", "Score": scr, "Trend": "Strong Buy"}
    composites = {"AAA": {"rec": {"label": "Strong Buy"}, "total": scr}}
    result = _cross_reference(
        "AAA", synthetic, None, [], {}, _TODAY,
        composites=composites, scanner_row_is_synthetic=True,
    )
    all_entries = result["agreed"] + result["conflicts"]
    all_text = " ".join(all_entries)
    count = all_text.count(f"{scr:.0f}")
    assert count <= 1, (
        f"Score {scr:.0f} appeared {count} times across layers: {all_entries}"
    )


# ── Test 4 — verdict invariance (parametrize) ─────────────────────────────────
# Prove that scanner_row_is_synthetic only touches the display layer.
# Verdicts depend solely on composite_conflict / sentiment_conflict /
# earnings_conflict flags — set by Layers 2-4.  Layer 1 sets none of them.
#
# The parametrize set covers the key verdict-chain branches:
#   clean buy, no composite, composite conflict, negative news, earnings imminent,
#   negative-news + earnings (escalation), composite conflict + earnings.

_VERDICT_CASES = [
    # (composites dict, news_items, earnings_lookup)
    # 1. composite buy, no news, no earnings → confirmed
    ({"AAA": {"rec": {"label": "Strong Buy"}, "total": COMPOSITE_BUY + 15}}, [], {}),
    # 2. no composite, no news, no earnings → unverified
    ({}, [], {}),
    # 3. composite hold — triggers conflict
    ({"AAA": {"rec": {"label": "Hold"}, "total": 50.0}}, [], {}),
    # 4. composite sell — triggers conflict
    ({"AAA": {"rec": {"label": "Sell"}, "total": 30.0}}, [], {}),
    # 5. composite buy, negative news → mixed (reconciled: skip)
    (
        {"AAA": {"rec": {"label": "Strong Buy"}, "total": COMPOSITE_BUY + 15}},
        [{"ticker": "AAA", "compound": NEWS_SENTIMENT_NEGATIVE - 0.1, "headline": "bad"}],
        {},
    ),
    # 6. composite buy, earnings imminent → caution
    (
        {"AAA": {"rec": {"label": "Strong Buy"}, "total": COMPOSITE_BUY + 15}},
        [],
        {"AAA": str(_TODAY.replace(day=_TODAY.day + 2))},
    ),
    # 7. composite hold, negative news → conflicted (multiple)
    (
        {"AAA": {"rec": {"label": "Hold"}, "total": 50.0}},
        [{"ticker": "AAA", "compound": NEWS_SENTIMENT_NEGATIVE - 0.1, "headline": "bad"}],
        {},
    ),
]


@pytest.mark.parametrize("composites,news,earn_lookup", _VERDICT_CASES)
def test_verdict_invariant_to_scanner_row_is_synthetic(composites, news, earn_lookup):
    """verdict, verdict_reconciled['verdict'], and effective_verdict_bucket
    must be identical whether scanner_row_is_synthetic is True or False,
    given the same numeric inputs to reconcile_signals.
    """
    real_row = _scanner_row(Score=float(COMPOSITE_BUY + 15))
    result_real = _cross_reference(
        "AAA", real_row, None, news, {}, _TODAY,
        composites=composites, earnings_lookup=earn_lookup,
        scanner_row_is_synthetic=False,
    )
    synthetic = {
        "Signal": "Strong Buy", "Score": float(COMPOSITE_BUY + 15), "Trend": "Strong Buy",
    }
    result_synth = _cross_reference(
        "AAA", synthetic, None, news, {}, _TODAY,
        composites=composites, earnings_lookup=earn_lookup,
        scanner_row_is_synthetic=True,
    )
    assert result_real["verdict"] == result_synth["verdict"], (
        f"verdict mismatch: real={result_real['verdict']} synth={result_synth['verdict']}"
    )
    assert (
        result_real["verdict_reconciled"]["verdict"]
        == result_synth["verdict_reconciled"]["verdict"]
    ), "verdict_reconciled verdict mismatch"
    assert (
        effective_verdict_bucket(result_real)
        == effective_verdict_bucket(result_synth)
    ), "effective_verdict_bucket mismatch"


# ── Test 5 — fail-open boundary ──────────────────────────────────────────────
def test_synthetic_negative_news_at_composite_buy_still_skips():
    """The Negative-News gate at signal_reconciliation.py:119 fires when
    momentum_score >= COMPOSITE_BUY.  For a synthetic row, momentum_score
    comes from port_df["Score"] (the composite), passed as scanner_row["Score"].
    This gate must still fire after scanner_row_is_synthetic=True.

    Mutation guide: call _cross_reference with momentum_score=0 (i.e.
    scanner_row["Score"]=0) — the reconciled verdict must be 'verify', not
    'skip', so the assert below must FAIL.
    """
    news = [{"ticker": "AAA", "compound": NEWS_SENTIMENT_NEGATIVE - 0.05, "headline": "bad"}]
    synthetic = {
        "Signal": "Strong Buy",
        "Score": float(COMPOSITE_BUY),   # exactly at the gate boundary
        "Trend": "Strong Buy",
    }
    result = _cross_reference(
        "AAA", synthetic, None, news, {}, _TODAY,
        scanner_row_is_synthetic=True,
    )
    assert result["verdict_reconciled"]["verdict"] == "skip", (
        f"Expected 'skip' at COMPOSITE_BUY boundary; got {result['verdict_reconciled']}"
    )


# ── Test 6 — RSI genuinely missing on a REAL row ─────────────────────────────
def test_real_scanner_row_missing_rsi_omits_rsi_clause():
    """A real scanner row with no 'RSI' key must not render 'RSI 0' in Layer 1;
    the RSI clause is simply absent.  Same for an empty Trend.
    """
    # No RSI key in the row at all
    row_no_rsi = {"Signal": "Buy", "Score": 75.0, "Trend": "Uptrend"}
    result = _cross_reference("AAA", row_no_rsi, None, [], {}, _TODAY)
    layer1 = [s for s in result["agreed"] + result["conflicts"] if s.startswith("Momentum:")]
    assert len(layer1) == 1
    assert "RSI" not in layer1[0], f"RSI clause appeared without a source: {layer1[0]}"
    assert "Uptrend" in layer1[0], "Trend should still be present"

    # Empty Trend, real RSI present — exactly one " · " separator (before RSI), no empty-trend gap
    row_no_trend = {"Signal": "Buy", "Score": 75.0, "RSI": 62.0}
    result2 = _cross_reference("AAA", row_no_trend, None, [], {}, _TODAY)
    layer1_2 = [s for s in result2["agreed"] + result2["conflicts"] if s.startswith("Momentum:")]
    assert len(layer1_2) == 1
    assert "RSI 62" in layer1_2[0]
    assert layer1_2[0].count(" · ") == 1, f"Expected exactly one separator; got: {layer1_2[0]}"

    # Neither signal nor score → no Layer-1 entry; layers_checked still matches
    row_empty = {}
    result3 = _cross_reference("AAA", row_empty, None, [], {}, _TODAY)
    layer1_3 = [s for s in result3["agreed"] + result3["conflicts"] if s.startswith("Momentum:")]
    assert len(layer1_3) == 0, "Empty scanner row must produce no Layer-1 entry"
    assert result3["layers_checked"] == len(result3["agreed"]) + len(result3["conflicts"])


# ── Test 7 — item-key contract ────────────────────────────────────────────────
# ── momentum_available wiring — docs/plans/signal-reconciliation-momentum-available.md ──
#
# The add-winner path's synthetic scanner row makes reconcile_signals compare
# the composite against itself, but the pre-fix GO one-liner still claimed
# "technical momentum and full-score analysis agree" — a false corroboration
# claim. daily_briefing.py:596 now passes
# momentum_available=not scanner_row_is_synthetic into reconcile_signals.
# These two tests drive the real producer end to end (not the unit function
# directly) so a dropped kwarg at the wiring site shows up as a failure here.

# ── _position_size_for_render — portfolio_unknown marker (2026-08-27) ──────────

def test_position_size_for_render_zero_book_returns_portfolio_unknown_marker():
    """Zero portfolio_value with valid price/stop must return a portfolio_unknown
    marker, not an empty dict or a 0-share result."""
    sz = _position_size_for_render(
        portfolio_value=0, price=100.0, stop=95.0,
        entry_lo=None, entry_hi=None,
    )
    assert sz.get("portfolio_unknown") is True


def test_position_size_for_render_portfolio_unknown_marker_carries_no_shares():
    """The marker must carry NO shares key — every renderer gates its size text
    on shares, so a marker can never print '0 shares'."""
    sz = _position_size_for_render(
        portfolio_value=0, price=100.0, stop=95.0,
        entry_lo=None, entry_hi=None,
    )
    assert "shares" not in sz


def test_position_size_for_render_portfolio_unknown_marker_carries_no_one_share_pct():
    """The marker must NOT carry one_share_pct or portfolio_value — both would
    require dividing by or reporting the value we do not have."""
    sz = _position_size_for_render(
        portfolio_value=0, price=100.0, stop=95.0,
        entry_lo=None, entry_hi=None,
    )
    assert "one_share_pct" not in sz
    assert "portfolio_value" not in sz


def test_position_size_for_render_portfolio_unknown_marker_carries_sizing_version():
    """The marker must carry sizing_version (same convention as ceiling/capital
    markers) so the DB provenance stamp is set correctly."""
    sz = _position_size_for_render(
        portfolio_value=0, price=100.0, stop=95.0,
        entry_lo=None, entry_hi=None,
    )
    assert sz.get("sizing_version") == SIZING_FORMULA_VERSION


def test_position_size_for_render_zero_price_still_returns_empty():
    """Zero price (not zero portfolio) must still return {} — the early guard
    protects against missing market data, which is distinct from unknown book."""
    sz = _position_size_for_render(
        portfolio_value=100_000, price=0.0, stop=95.0,
        entry_lo=None, entry_hi=None,
    )
    assert sz == {}


# ── _grow_today: pre-purchase deterioration warning (2026-09-11 ON incident) ─
# A new_pick's OWN chart can be deteriorating even though the composite still
# rates it a buy. This is warn-only — the pick must never be suppressed or
# reordered — and needs spy_df threaded through for the TRIM tier (which
# requires rel_strength < 0) to ever be reachable.

_DET_MA = f"SMA_{DETERIORATION_TREND_MA}"

# D1 C3 (R4, 2026-12-29): a Grow candidate's chart line is read by `own_chart_hold` (completed DAILY
# bars before `today`, no benchmark), the SAME read as the own-chart hold, so the candidate frames
# below carry a date index and the TRIM tier (which needed a benchmark) can no longer appear.


def _det_frame(closes):
    """Indicator frame with Close + the trend-MA column assess_holding reads."""
    import pandas as pd
    close = pd.Series([float(c) for c in closes])
    return pd.DataFrame({"Close": close, _DET_MA: close.rolling(DETERIORATION_TREND_MA).mean()})


def _det_candidate_df():
    """80-bar flat-then-decline: last close is 10% off a still-in-window peak
    and below its trend MA for the last 3 sessions — TRIM-floor territory
    (not deep enough to trip the EXIT shortcut on its own).
    """
    head = [100.0] * 80
    tail = [95.0, 93.0, 91.0, 90.0, 90.0, 90.0, 90.0, 90.0, 90.0, 90.0]
    return _det_frame(head + tail)


def _det_dated_df():
    """`_det_candidate_df`'s closes on a business-day index ending the session before `_TODAY`:
    last close 10% off a peak inside the 3-month window, under its 50-day average: WATCH tier."""
    import pandas as pd
    closes = [100.0] * 80 + [95.0, 93.0, 91.0, 90.0, 90.0, 90.0, 90.0, 90.0, 90.0, 90.0]
    c = pd.Series(closes, index=pd.bdate_range(end="2026-07-24", periods=len(closes)))
    return pd.DataFrame({"Open": c, "High": c + 0.5, "Low": c - 0.5, "Close": c})


def _det_spy_df():
    """SPY drifting up ~4.75% over the relative-strength lookback while the
    candidate above fell 10% over the same window — a genuine weak-vs-SPY read.
    """
    import pandas as pd
    closes = [200.0] * 70 + [200.0 + 0.5 * i for i in range(20)]
    return pd.DataFrame({"Close": pd.Series([float(c) for c in closes])})


def test_grow_today_new_pick_gets_deterioration_warning_not_suppressed():
    """A deteriorating candidate must still appear in new_picks, annotated —
    never suppressed or removed. Same-count regression guard: with the
    feature exercised, the pick count must equal the no-signal case.
    """
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    scanner = _scanner_df([{"ticker": "NEW", "score": COMPOSITE_BUY + 10, "price": 90.0}])
    composites = {
        "NEW": {
            "total": COMPOSITE_BUY + 10, "rec": {"label": "Buy"},
            "fundamentals_available": True, "df": _det_dated_df(),
        },
    }
    grow = _grow_today(port_df, scanner, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       composites=composites, spy_df=_det_spy_df())
    pick = find_item(grow["new_picks"], "NEW")
    assert pick is not None
    assert pick["deterioration_warning"] is not None
    assert "NEW" in pick["deterioration_warning"]
    assert "own recent price action" in pick["deterioration_warning"]

    # Same ticker, no deteriorating history (no "df") -> no warning, but the
    # pick still appears — proves the count is unaffected either way.
    composites_clean = {
        "NEW": {"total": COMPOSITE_BUY + 10, "rec": {"label": "Buy"}, "fundamentals_available": True},
    }
    grow_clean = _grow_today(port_df, scanner, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                             composites=composites_clean, spy_df=_det_spy_df())
    pick_clean = find_item(grow_clean["new_picks"], "NEW")
    assert pick_clean is not None
    assert pick_clean["deterioration_warning"] is None
    assert len(grow["new_picks"]) == len(grow_clean["new_picks"])


def test_grow_today_deterioration_warning_fails_safe_to_watch_without_spy_df():
    """Without spy_df, rel_strength defaults to 0.0 inside assess_holding, so
    the TRIM tier (rel_strength < 0) can never fire — a fail-safe UNDER-warn,
    not a crash. The same candidate must NOT be flagged TRIM here.
    """
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    scanner = _scanner_df([{"ticker": "NEW", "score": COMPOSITE_BUY + 10, "price": 90.0}])
    composites = {
        "NEW": {
            "total": COMPOSITE_BUY + 10, "rec": {"label": "Buy"},
            "fundamentals_available": True, "df": _det_dated_df(),
        },
    }
    grow = _grow_today(port_df, scanner, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       composites=composites)   # spy_df not passed -> None
    pick = find_item(grow["new_picks"], "NEW")
    assert pick is not None
    if pick["deterioration_warning"] is not None:
        assert "a weakening trend" not in pick["deterioration_warning"]  # TRIM phrase


def test_grow_today_deterioration_warning_never_flags_trim_even_with_a_real_spy_df():
    """RE-PINNED (D1 C3 R4, owner top rule: one read per name on every screen). This test used to
    prove the benchmark plumbing flagged the SAME candidate TRIM ("a weakening trend") when a weak-
    vs-SPY `spy_df` was supplied. A candidate's chart line is now the own-chart hold's read (no
    benchmark), so `spy_df` is not read and the TRIM tier can't appear on a candidate: the same
    candidate carries the WATCH line with or without it, and the two are identical.
    """
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    scanner = _scanner_df([{"ticker": "NEW", "score": COMPOSITE_BUY + 10, "price": 90.0}])
    composites = {
        "NEW": {
            "total": COMPOSITE_BUY + 10, "rec": {"label": "Buy"},
            "fundamentals_available": True, "df": _det_dated_df(),
        },
    }
    with_spy = _grow_today(port_df, scanner, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                           composites=composites, spy_df=_det_spy_df())
    without = _grow_today(port_df, scanner, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                          composites=composites)
    pick = find_item(with_spy["new_picks"], "NEW")
    assert pick is not None and pick["deterioration_warning"] is not None
    assert "a weakening trend" not in pick["deterioration_warning"]      # no TRIM phrase
    assert "early technical weakness" in pick["deterioration_warning"]    # the WATCH tier
    assert pick["deterioration_warning"] == find_item(
        without["new_picks"], "NEW")["deterioration_warning"]


def test_grow_today_deterioration_warning_byte_identical_to_pre_refactor_string():
    """Parity guard for the 2026-09-16 refactor that moved this caption's
    string-building out of _grow_today's inline block and into
    exit_advisor.candidate_deterioration_caption(). Reconstructs the OLD
    inline format independently (from the raw payload, not by calling the
    new helper) and asserts the pick's deterioration_warning is
    byte-identical to it. RE-PINNED (D1 C3 R4): the payload is now
    `own_chart_hold.candidate_flag`'s (the own-chart hold's read), not
    `exit_advisor.candidate_deterioration_flag`'s; the caption format pinned
    here is unchanged.
    """
    from stock_analyzer import exit_advisor, own_chart_hold

    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    scanner = _scanner_df([{"ticker": "NEW", "score": COMPOSITE_BUY + 10, "price": 90.0}])
    composites = {
        "NEW": {
            "total": COMPOSITE_BUY + 10, "rec": {"label": "Buy"},
            "fundamentals_available": True, "df": _det_dated_df(),
        },
    }
    grow = _grow_today(port_df, scanner, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       composites=composites, spy_df=_det_spy_df())
    pick = find_item(grow["new_picks"], "NEW")
    assert pick is not None

    flag = own_chart_hold.candidate_flag(
        own_chart_hold.read(_det_dated_df(), _TODAY), 90.0,
    )
    assert flag is not None
    tier_phrase = {
        exit_advisor.WATCH: "early technical weakness",
        exit_advisor.TRIM:  "a weakening trend",
        exit_advisor.EXIT:  "a broken trend / deep drawdown",
    }.get(flag["tier"], "technical weakness")
    expected = (
        f"📉 NEW's own recent price action shows {tier_phrase} — "
        f"down {flag['dd_from_peak_pct']:.1f}% from its ~3-month "
        f"high and recently below its {flag['trend_ma']}-day trend "
        "line. This describes the stock's chart, not a position (you "
        "don't own it yet); the composite still rates it a buy."
    )
    assert pick["deterioration_warning"] == expected


# ── _grow_today: ETF new-pick candidates (ETF-support Phase 2b) ─────────────
# docs/plans/etf-multi-asset-support.md "Phase 2b" section. These tests cover
# the integration surface (the ETF block inside _grow_today); the pure
# eligibility/macro/registry logic itself is unit-tested directly in
# tests/test_etf_candidates.py.

import copy as _copy

from stock_analyzer.constants import ETF_MAX_PICKS, ETF_AUM_THIN_FLOOR_USD
from stock_analyzer import asset_type as _asset_type_mod
from stock_analyzer import gate_ledger as _gate_ledger_mod


def _etf_bundle(**overrides):
    base = {
        "asset_type":    "etf",
        "stale_as_of":   None,
        "etf_available": True,
        "etf_total":     COMPOSITE_BUY + 20.0,   # clears COMPOSITE_STRONG_BUY (75) by default
        "etf_rec":       {"label": "Strong Buy", "icon": "🟢", "rationale": "Cheap and trending."},
        "etf_facts":     {"total_assets": ETF_AUM_THIN_FLOOR_USD + 1.0, "net_expense_ratio": 0.03},
        "current_price": 450.0,
        "atr":           0.0,          # 0 -> falls back to bundle's own stop/entry-zone
        "stop":          400.0,
        "entry_lo":      440.0,
        "entry_hi":      460.0,
        "df":            None,
        "fetched_at":    "2026-10-04T12:00:00+00:00",
        # Not a real stock composite -- deliberately absent/different from
        # etf_total/etf_rec so TRAP-B tests can prove the shadow dict is used,
        # not this raw bundle, whenever a test needs to set it explicitly.
    }
    base.update(overrides)
    return base


def _etf_candidate(ticker="SPY", group="Broad Market", **bundle_overrides):
    return {"ticker": ticker, "group": group, "bundle": _etf_bundle(**bundle_overrides)}


def test_grow_today_etf_pick_included_on_bull_day():
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       etf_candidates=[_etf_candidate()])
    pick = find_item(grow["new_picks"], "SPY")
    assert pick is not None
    assert pick["asset_type"] == _asset_type_mod.ASSET_TYPE_ETF
    assert pick["sector"] == UNCLASSIFIED_SECTOR
    assert pick["composite_score"] == COMPOSITE_BUY + 20.0
    assert grow["etf_screened_out"] == []
    # Reviewer blocking #1: no fabricated momentum reading -- None, not 0.0,
    # so a renderer can tell "no momentum score exists" from "scored zero"
    # and skip the Momentum badge instead of printing "Momentum 0/100".
    assert pick["score"] is None
    # etf_newpick_eligible's own eligibility floor IS COMPOSITE_STRONG_BUY,
    # which today equals COMPOSITE_HIGH_CONVICTION, so every eligible ETF
    # pick derives to "high" -- but it must be DERIVED (same comparison the
    # stock path uses), never a hardcoded "high" string literal.
    assert pick["conviction"] == "high"


def test_grow_today_etf_pick_one_liner_reworded_for_not_held_new_pick():
    # reconcile_signals()'s own momentum_available=False "go" wording says
    # "...there is no separate scanner momentum reading for a position you
    # already hold" -- correct for the add-to-winner path it was written
    # for, wrong here: this is a NOT-HELD new ETF pick, not an add. Must be
    # overwritten with ETF-appropriate wording.
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       etf_candidates=[_etf_candidate()])
    pick = find_item(grow["new_picks"], "SPY")
    assert pick is not None
    one_liner = pick["xref"]["verdict_reconciled"]["one_liner"]
    assert "already hold" not in one_liner
    assert "cleared the Strong Buy bar" in one_liner


def test_grow_today_etf_negative_news_now_reachable_via_shadow_momentum():
    # Before the fix, the synthetic scanner_row's "Score" passed into
    # _cross_reference was a literal 0, which made reconcile_signals()'s own
    # negative-news SKIP branch (`negative_news and momentum_score >=
    # COMPOSITE_BUY`) permanently unreachable for every ETF pick -- a
    # genuinely bad-news day could never flag an otherwise-eligible
    # broad-market pick. Using the real etf_total as the synthetic
    # momentum_score keeps that check live without fabricating a visible
    # "Momentum" line anywhere (Layer 1 is still skipped for a synthetic row).
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    news_items = [
        {"ticker": "SPY", "compound": -0.9, "headline": "Market selloff deepens broadly"},
    ]
    grow = _grow_today(port_df, None, news_items, {}, _TODAY, 100_000.0, {"tone": "bull"},
                       etf_candidates=[_etf_candidate()])
    # F-302 (2026-10-14): the skip is still reachable, and it now VETOES the
    # pick -- held out of new_picks into the lane's visible screen-out list,
    # instead of being sized with a "Skip" card.
    assert find_item(grow["new_picks"], "SPY") is None
    out = [e for e in grow["etf_screened_out"] if e["ticker"] == "SPY"]
    assert len(out) == 1 and out[0]["kind"] == "skip_verdict"
    assert "Negative News" in out[0]["reason"]


def test_grow_today_etf_sold_today_sibling_screened_out_as_held_group():
    # Sold-today-then-sibling-reopens guard: resolve_etf_candidates() (the
    # caller, upstream of _grow_today) only sees CURRENT holdings, computed
    # BEFORE today's actions -- a SPY sold today already drops out of "held"
    # there, so VOO would otherwise sail through as a normal (not D-G)
    # candidate the same day. _grow_today's own _act_blocked set (which
    # already includes sold_today) must additionally screen out the rest of
    # the group once any member is act-blocked.
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    grow = _grow_today(
        port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
        etf_candidates=[_etf_candidate(ticker="SPY"), _etf_candidate(ticker="VOO")],
        sold_today={"SPY"},
    )
    assert find_item(grow["new_picks"], "SPY") is None
    assert find_item(grow["new_picks"], "VOO") is None
    screened = find_item(grow["etf_screened_out"], "VOO")
    assert screened is not None
    assert screened["kind"] == "held_group"
    assert "SPY" in screened["reason"]
    # SPY itself is silently skipped (same convention as the stock path's
    # own act-blocked check) -- no screen-out entry for it.
    assert find_item(grow["etf_screened_out"], "SPY") is None


def test_grow_today_etf_eligible_only_on_bull_flat_day_silently_excluded():
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "flat"},
                       etf_candidates=[_etf_candidate()])
    assert find_item(grow["new_picks"], "SPY") is None
    # "bull days only" is suppressed noise on a non-bull tone -- no screen-out entry.
    assert grow["etf_screened_out"] == []


def test_grow_today_etf_eligible_only_on_bull_down_day_early_return():
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bear", "sp500_pct": -3.0},
                       etf_candidates=[_etf_candidate()])
    assert grow["new_picks"] == []
    assert grow["etf_screened_out"] == []


def test_grow_today_etf_available_false_never_surfaced_never_fabricated():
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       etf_candidates=[_etf_candidate(etf_available=False)])
    assert find_item(grow["new_picks"], "SPY") is None
    screened = find_item(grow["etf_screened_out"], "SPY")
    assert screened is not None
    assert screened["kind"] == "ineligible"
    assert "expense ratio" in screened["reason"]


def test_grow_today_etf_stale_cache_ineligible_even_at_high_composite():
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    grow = _grow_today(
        port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
        etf_candidates=[_etf_candidate(stale_as_of="2026-09-01T00:00:00+00:00", etf_total=90.0)],
    )
    assert find_item(grow["new_picks"], "SPY") is None
    screened = find_item(grow["etf_screened_out"], "SPY")
    assert screened is not None
    assert "stale" in screened["reason"]


def test_grow_today_etf_total_none_or_nan_ineligible():
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    grow_none = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                            etf_candidates=[_etf_candidate(etf_total=None)])
    assert find_item(grow_none["new_picks"], "SPY") is None
    grow_nan = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                           etf_candidates=[_etf_candidate(etf_total=float("nan"))])
    assert find_item(grow_nan["new_picks"], "SPY") is None


def test_grow_today_etf_total_assets_none_fails_closed_D_A():
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    grow = _grow_today(
        port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
        etf_candidates=[_etf_candidate(etf_facts={"total_assets": None})],
    )
    assert find_item(grow["new_picks"], "SPY") is None
    screened = find_item(grow["etf_screened_out"], "SPY")
    assert screened["reason"] == "fund size unknown"


def test_grow_today_etf_total_assets_exactly_at_floor_is_eligible():
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    grow = _grow_today(
        port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
        etf_candidates=[_etf_candidate(etf_facts={"total_assets": ETF_AUM_THIN_FLOOR_USD})],
    )
    assert find_item(grow["new_picks"], "SPY") is not None


def test_grow_today_etf_total_assets_just_below_floor_is_ineligible():
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    grow = _grow_today(
        port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
        etf_candidates=[_etf_candidate(etf_facts={"total_assets": ETF_AUM_THIN_FLOOR_USD - 1.0})],
    )
    assert find_item(grow["new_picks"], "SPY") is None


def test_grow_today_etf_macro_blocked_surfaces_in_screened_out_not_macro_blocked_picks():
    # [TRAP C] An ETF macro screen-out must never land in macro_blocked_picks
    # (gate_ledger's G-07 lane) -- its own alpha is ~0 against itself and
    # would corrupt that gate's evaluable-verdict math.
    macro_events = [{
        "impact": _MACRO_HIGH, "date": _TODAY.isoformat(),
        "category": "Fed Policy", "event": "FOMC Decision",
    }]
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       etf_candidates=[_etf_candidate()], macro_events=macro_events)
    assert find_item(grow["new_picks"], "SPY") is None
    assert find_item(grow["macro_blocked_picks"], "SPY") is None
    screened = find_item(grow["etf_screened_out"], "SPY")
    assert screened is not None
    assert screened["kind"] == "macro"

    # Confirm the gate ledger itself produces ZERO rows for this screen-out —
    # etf_screened_out is deliberately absent from gate_ledger._BUCKET_LANES.
    rows = _gate_ledger_mod.build_suppression_rows(
        grow, rec_date=_TODAY, source="app", tone="bull", sp500_pct=1.0,
    )
    assert not any(r.get("ticker", "").upper() == "SPY" for r in rows)


def test_grow_today_etf_macro_blocked_by_sector_keyed_event_not_just_all_sentinel():
    # [D-M] "block an ETF new-pick on ANY imminent HIGH-impact macro event
    # with a non-empty affected-sector set, not just the __ALL__ (FOMC/GDP)
    # sentinel" -- the sibling test above only exercises the __ALL__ branch
    # (Fed Policy). This proves the full _grow_today-level wiring also blocks
    # on a sector-KEYED event (a CPI/NFP-class category affecting specific
    # sectors), not just the unit-tested etf_macro_block_reason() in
    # isolation (tests/test_etf_candidates.py).
    macro_events = [{
        "impact": _MACRO_HIGH, "date": (_TODAY + timedelta(days=1)).isoformat(),
        "category": "Inflation", "event": "CPI Inflation",
    }]
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0, "sector": "Healthcare"}])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       etf_candidates=[_etf_candidate()], macro_events=macro_events)
    assert find_item(grow["new_picks"], "SPY") is None
    assert find_item(grow["macro_blocked_picks"], "SPY") is None
    screened = find_item(grow["etf_screened_out"], "SPY")
    assert screened is not None
    assert screened["kind"] == "macro"


def test_grow_today_etf_held_group_screen_out_dg():
    port_df = make_port_df([{"ticker": "SPY", "weight": 10.0}])
    grow = _grow_today(
        port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
        etf_candidates=[
            {"ticker": "VOO", "group": "Broad Market", "kind": "held_group",
             "reason": "already hold SPY (same Broad Market exposure)"},
            {"ticker": "IVV", "group": "Broad Market", "kind": "held_group",
             "reason": "already hold SPY (same Broad Market exposure)"},
        ],
    )
    assert grow["new_picks"] == []
    assert find_item(grow["etf_screened_out"], "VOO")["kind"] == "held_group"
    assert find_item(grow["etf_screened_out"], "IVV")["kind"] == "held_group"


def test_grow_today_etf_trap_b_uses_shadow_composite_not_raw_bundle():
    # A bundle whose raw equity-style "rec"/"total" look nothing like its real
    # etf_rec/etf_total -- the pick must use the ETF values and must NOT be
    # marked "conflicted" by the raw (fabricated-for-equity) composite.
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    grow = _grow_today(
        port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
        etf_candidates=[_etf_candidate(
            rec={"label": "Hold"}, total=40.0,
            etf_rec={"label": "Strong Buy", "icon": "🟢", "rationale": "Cheap and trending."},
            etf_total=85.0,
        )],
    )
    pick = find_item(grow["new_picks"], "SPY")
    assert pick is not None
    assert pick["composite_score"] == 85.0
    assert pick["composite_label"] == "Strong Buy"
    assert pick["xref"]["verdict"] != "conflicted"


def test_grow_today_etf_bundle_is_not_mutated():
    bundle = _etf_bundle()
    before = _copy.deepcopy(bundle)
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    _grow_today(
        port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
        etf_candidates=[{"ticker": "SPY", "group": "Broad Market", "bundle": bundle}],
    )
    assert bundle == before


def test_grow_today_etf_sector_unclassified_and_not_flagged_sector_unknown():
    # A huge "Other"-sector weight must not block the ETF pick, and the ETF
    # pick must never land in sector_unknown_picks (the D1 abstention is
    # stock-pool-only; the ETF pool's UNCLASSIFIED_SECTOR assignment is
    # deliberate and truthful, not a data-quality abstention).
    port_df = make_port_df([{"ticker": "HELD", "weight": SECTOR_CEILING + 20.0, "sector": UNCLASSIFIED_SECTOR}])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       etf_candidates=[_etf_candidate()])
    pick = find_item(grow["new_picks"], "SPY")
    assert pick is not None
    assert find_item(grow["sector_unknown_picks"], "SPY") is None
    assert find_item(grow["sector_blocked_picks"], "SPY") is None


def test_grow_today_etf_max_picks_cap_enforced():
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    candidates = [
        _etf_candidate(ticker="VOO", etf_total=90.0),
        _etf_candidate(ticker="IVV", etf_total=85.0),
        _etf_candidate(ticker="SPY", etf_total=80.0),
    ]
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       etf_candidates=candidates)
    etf_picks = [p for p in grow["new_picks"] if p.get("asset_type") == "etf"]
    assert len(etf_picks) <= ETF_MAX_PICKS
    assert len(etf_picks) == ETF_MAX_PICKS
    # Highest composite wins.
    assert etf_picks[0]["ticker"] == "VOO"


def test_grow_today_etf_tie_break_is_deterministic_not_insertion_order():
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    same_score = COMPOSITE_BUY + 20.0
    order_a = [_etf_candidate(ticker="VOO", etf_total=same_score),
               _etf_candidate(ticker="IVV", etf_total=same_score)]
    order_b = [_etf_candidate(ticker="IVV", etf_total=same_score),
               _etf_candidate(ticker="VOO", etf_total=same_score)]
    grow_a = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"}, etf_candidates=order_a)
    grow_b = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"}, etf_candidates=order_b)
    winner_a = [p["ticker"] for p in grow_a["new_picks"] if p.get("asset_type") == "etf"]
    winner_b = [p["ticker"] for p in grow_b["new_picks"] if p.get("asset_type") == "etf"]
    assert winner_a == winner_b == ["IVV"]   # alphabetical tie-break


def test_grow_today_etf_candidates_none_or_empty_is_byte_identical_regression():
    # Not a self-comparison: grow_default (no kwarg), grow_none (explicit
    # None), and grow_empty (explicit []) ALL take the exact same `if
    # etf_candidates:` falsy branch inside _grow_today -- none of them ever
    # enters the ETF block's loop body. Comparing them only against EACH
    # OTHER would pass even if the ETF block had silently broken an unrelated
    # pre-existing key, since all three calls are computationally identical
    # no-ops. Each is instead checked independently against a hand-verified
    # expected baseline shape: every pre-existing key present and unchanged,
    # etf_screened_out == [], and the stock pick itself carrying none of the
    # ETF-only fields (no "asset_type"/"etf_group" keys at all on a stock pick).
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    scanner = _scanner_df([{"ticker": "NEW", "score": COMPOSITE_BUY + 10, "sector": "Healthcare"}])
    composites = {"NEW": {"total": COMPOSITE_BUY + 10, "rec": {"label": "Buy"}, "fundamentals_available": True}}
    for _etf_kwargs in ({}, {"etf_candidates": None}, {"etf_candidates": []}):
        grow = _grow_today(port_df, scanner, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                           composites=composites, **_etf_kwargs)
        assert grow["tone"] == "bull"
        assert grow["message"] is None
        assert grow["etf_screened_out"] == []
        for _k in ("add_positions", "risk_blocked_adds", "concentration_blocked_adds",
                   "sector_blocked_adds", "cooldown_adds", "deterioration_blocked_adds",
                   "sector_blocked_picks", "sector_unknown_picks", "macro_blocked_picks",
                   "composite_skipped", "composite_unavailable"):
            assert grow[_k] == [], f"{_k} should be empty with no ETF/risk/macro inputs"
        pick = find_item(grow["new_picks"], "NEW")
        assert pick is not None
        assert pick["composite_score"] == COMPOSITE_BUY + 10
        assert pick["sector"] == "Healthcare"
        assert "asset_type" not in pick
        assert "etf_group" not in pick


def test_grow_today_etf_pool_fires_when_scanner_and_movers_both_empty():
    # Proves the ETF block's placement OUTSIDE the
    # `if curated_rows or mover_rows:` wrapper is real -- a day with zero
    # stock candidates must not silently skip the ETF pool too.
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    grow = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       movers=None, etf_candidates=[_etf_candidate()])
    assert find_item(grow["new_picks"], "SPY") is not None


def test_grow_today_etf_stock_pool_asset_type_exclusion_guard_unaffected():
    # REGRESSION: the pre-existing stock-pool ETF exclusion guard (an ETF
    # appearing in the SCANNER pool) must still work exactly as before, even
    # with the new etf_candidates kwarg also supplied and populated.
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    scanner = _scanner_df([{"ticker": "QQQ", "score": COMPOSITE_BUY + 10, "sector": "Other"}])
    composites = {
        "QQQ": {
            "total": COMPOSITE_BUY + 10, "rec": {"label": "Buy"},
            "fundamentals_available": True, "val_available": True,
            "asset_type": "etf",
        }
    }
    grow = _grow_today(port_df, scanner, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
                       composites=composites, etf_candidates=[_etf_candidate()])
    assert find_item(grow["new_picks"], "QQQ") is None
    assert find_item(grow["composite_unavailable"], "QQQ") is not None
    # The genuinely-eligible registry ETF candidate still gets picked.
    assert find_item(grow["new_picks"], "SPY") is not None


def test_grow_today_etf_sizing_respects_single_name_ceiling():
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    grow = _grow_today(
        port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
        etf_candidates=[_etf_candidate(current_price=90_000.0, stop=80_000.0,
                                       entry_lo=85_000.0, entry_hi=95_000.0)],
    )
    pick = find_item(grow["new_picks"], "SPY")
    assert pick is not None
    assert pick["sizing"].get("ceiling_infeasible") is True


def test_grow_today_etf_act_blocked_case_insensitive_match():
    # Lowercase registry candidate ticker, uppercase sold_today -- the
    # realistic shape (resolve_etf_candidates already uppercases; build_
    # daily_briefing already uppercases _sold_today).
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    grow = _grow_today(
        port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
        etf_candidates=[{"ticker": "spy", "group": "Broad Market", "bundle": _etf_bundle()}],
        sold_today={"SPY"},
    )
    assert find_item(grow["new_picks"], "SPY") is None


def test_grow_today_etf_act_blocked_case_insensitive_match_reverse():
    # The reverse direction -- a lowercase entry in sold_today (defensive;
    # not how the real producer builds it) must still exclude an uppercase
    # registry candidate ticker.
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    grow = _grow_today(
        port_df, None, [], {}, _TODAY, 100_000.0, {"tone": "bull"},
        etf_candidates=[_etf_candidate(ticker="SPY")],
        sold_today={"spy"},
    )
    assert find_item(grow["new_picks"], "SPY") is None


def test_build_daily_briefing_threads_etf_candidates_through_to_grow_today():
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0, "sector": "Tech"}])
    brief = build_daily_briefing(
        port_df=port_df, alert_list=[], risk_recs=[], news_items=[],
        macro_events=[], held_data={}, scanner_results=None,
        portfolio_value=100_000.0, today=_TODAY, market_context={"tone": "bull"},
        etf_candidates=[_etf_candidate()],
    )
    pick = find_item(brief["grow_today"]["new_picks"], "SPY")
    assert pick is not None
    assert pick["asset_type"] == "etf"


def test_build_daily_briefing_etf_candidates_default_none_is_byte_identical():
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0, "sector": "Tech"}])
    kwargs = dict(
        port_df=port_df, alert_list=[], risk_recs=[], news_items=[],
        macro_events=[], held_data={}, scanner_results=None,
        portfolio_value=100_000.0, today=_TODAY, market_context={"tone": "bull"},
    )
    brief_default = build_daily_briefing(**kwargs)
    brief_explicit_none = build_daily_briefing(**kwargs, etf_candidates=None)
    assert brief_default == brief_explicit_none


# ── Review list defers to a same-ticker reduce card in Act Today ─────────────

from stock_analyzer.constants import (
    APPROACHING_STOP_GAP_PCT as _APPR_GAP,
    STOP_PROFIT_LOCK_PNL_PCT as _LOCK_PNL,
    WEAK_LARGE_TRIM_TO_PCT as _WL_TARGET,
)


def _wl_row(price=100.0):
    # shares consistent with weight: (LARGE+2)% of a 100k book at `price`
    # (the trim is sized from shares, floored -- 2026-10-28).
    _w = LARGE_POSITION_WEIGHT_PCT + 2
    return {"ticker": "AAA", "weight": _w,
            "score": WEAK_CONVICTION_SCORE - 10, "price": price,
            "shares": 100_000.0 * _w / 100 / price}


def _act(kind, ticker="AAA"):
    return {"ticker": ticker, "kind": kind, "priority": "high",
            "directive": "Reduce or exit — composite signal has shifted to Sell.",
            "why": "Composite score in the Sell zone."}


def _weak_large_items(items, ticker="AAA"):
    return [i for i in items if str(i.get("ticker", "")).upper() == ticker
            and (i.get("action") or {}).get("reason_key") == "weak_large"]


def test_sell_signal_absorbs_weak_large_as_min_trim():
    port_df = make_port_df([_wl_row()])
    act = [_act("sell_signal")]
    items = _review_list(port_df, [], [], {}, _TODAY, portfolio_value=100_000.0,
                         act_today=act)
    assert _weak_large_items(items) == []
    mt = act[0]["min_trim"]
    expected = round(100_000.0 * (LARGE_POSITION_WEIGHT_PCT + 2 - _WL_TARGET) / 100)
    assert mt["trim_shares"] == int(round(expected / 100.0))
    assert mt["target_weight"] == _WL_TARGET
    assert mt["reason_key"] == "weak_large"          # BriefSkipSizeBlind: the folded reason
    assert "At minimum, trim" in act[0]["directive"]
    assert "a large weak holding" in act[0]["why"]


def test_min_trim_singular_share_wording():
    trim_dollars = round(100_000.0 * (LARGE_POSITION_WEIGHT_PCT + 2 - _WL_TARGET) / 100)
    port_df = make_port_df([_wl_row(price=float(trim_dollars))])
    act = [_act("sell_signal")]
    _review_list(port_df, [], [], {}, _TODAY, portfolio_value=100_000.0, act_today=act)
    assert act[0]["min_trim"]["trim_shares"] == 1
    # BriefSkipSizeBlind Q5: the folded tail keeps the count, not the dollar figure.
    assert "(1 share)" in act[0]["directive"]
    assert "≈" not in act[0]["directive"] and "$" not in act[0]["directive"]


def test_weak_large_unchanged_without_act_item():
    port_df = make_port_df([_wl_row()])
    items = _review_list(port_df, [], [], {}, _TODAY, portfolio_value=100_000.0,
                         act_today=[])
    assert len(_weak_large_items(items)) == 1


def test_weak_large_kept_beside_critical_news_act_item():
    port_df = make_port_df([_wl_row()])
    act = [_act("critical_news")]
    items = _review_list(port_df, [], [], {}, _TODAY, portfolio_value=100_000.0,
                         act_today=act)
    assert len(_weak_large_items(items)) == 1
    assert "min_trim" not in act[0]


def test_stop_breach_drops_weak_large_without_min_trim():
    port_df = make_port_df([_wl_row()])
    act = [_act("stop_breach")]
    items = _review_list(port_df, [], [], {}, _TODAY, portfolio_value=100_000.0,
                         act_today=act)
    assert _weak_large_items(items) == []
    assert "min_trim" not in act[0]


def _appr_item(items):
    return next(i for i in items if i.get("icon") == "📍")


def test_approaching_stop_under_sell_signal_is_tighten_only_exit():
    # re-pinned (SellSignalEitherOr): the row is a Sell signal (it was a Hold row beside a sell card),
    # which is a sized trim: its lifecycle chip is "trim", never "winning"; only an exit call is "exit"
    port_df = make_port_df([{"ticker": "AAA", "weight": 5.0, "pnl_pct": _LOCK_PNL + 5,
                             "gap_to_stop": _APPR_GAP - 1, "signal": "Sell", "score": 40.0}])
    items = _review_list(port_df, [], [], {}, _TODAY, portfolio_value=100_000.0,
                         act_today=[_act("sell_signal")])
    it = _appr_item(items)
    assert it["lifecycle"] == "trim"
    assert it["action"]["type"] == "TIGHTEN_ONLY"
    assert "still has room" not in it["why"]
    assert "already says to reduce AAA" in it["why"]


def test_approaching_stop_critical_gap_under_sell_never_trims():
    port_df = make_port_df([{"ticker": "AAA", "weight": 5.0, "pnl_pct": _LOCK_PNL + 5,
                             "gap_to_stop": 2.0, "shares": 100}])
    items = _review_list(port_df, [], [], {}, _TODAY, portfolio_value=100_000.0,
                         act_today=[_act("sell_signal")])
    assert _appr_item(items)["action"]["type"] == "TIGHTEN_ONLY"


def test_approaching_stop_without_reduce_call_unchanged():
    port_df = make_port_df([{"ticker": "AAA", "weight": 5.0, "pnl_pct": _LOCK_PNL + 5,
                             "gap_to_stop": _APPR_GAP - 1}])
    items = _review_list(port_df, [], [], {}, _TODAY, portfolio_value=100_000.0,
                         act_today=[_act("critical_news")])
    it = _appr_item(items)
    assert it["lifecycle"] == "winning"
    assert it["action"]["type"] == "TIGHTEN_ONLY"
    assert "still has room" in it["why"]


# ── Minimum stop-raise step (STOP_RAISE_MIN_STEP_PCT) ────────────────────────

from stock_analyzer.constants import (
    STOP_RAISE_MIN_STEP_PCT as _RAISE_STEP,
    STOP_TIGHTEN_ATR_MULT as _TIGHTEN_MULT,
    STOP_TIGHTEN_MIN_GAIN_PCT as _TIGHTEN_GAIN,
)


def _raise_case(raise_pct_of_price, gap=5.0, pnl=None, shares=10):
    """A held row at price 100 (stop at `gap`% below) whose recommended stop sits
    `raise_pct_of_price` % of price above the current stop."""
    price = 100.0
    stop = price * (1 - gap / 100)   # consistent with the row's gap
    new_stop = stop + price * raise_pct_of_price / 100
    atr = (price - new_stop) / _TIGHTEN_MULT
    port_df = make_port_df([{"ticker": "AAA", "weight": 5.0, "price": price,
                             "stop": stop, "gap_to_stop": gap, "shares": shares,
                             "pnl_pct": _TIGHTEN_GAIN + 2 if pnl is None else pnl}])
    return _review_list(port_df, [], [], {"AAA": {"atr": atr}}, _TODAY,
                        portfolio_value=100_000.0, act_today=[])


def _stop_cards(items):
    return [i for i in items if i.get("icon") == "📍"]


def test_stop_raise_below_min_step_is_not_nudged():
    assert _stop_cards(_raise_case(_RAISE_STEP - 0.5)) == []


def test_stop_raise_above_min_step_is_nudged():
    cards = _stop_cards(_raise_case(_RAISE_STEP + 0.5))
    assert len(cards) == 1
    assert cards[0]["action"]["type"] == "TIGHTEN_ONLY"


def test_stop_raise_min_step_applies_in_critical_band_too():
    # Critical gap with a profit-lock gain would otherwise be TRIM_AND_TIGHTEN;
    # a trivial raise skips the whole card (owner decision 2026-10-27).
    below = _stop_cards(_raise_case(_RAISE_STEP - 0.5, gap=2.0,
                                    pnl=_LOCK_PNL + 5, shares=100))
    # R7 C1 (AtRiskBriefSilent): no stop card and no trim, but an at-risk name is not silent:
    # exactly one Awareness WATCH ("nothing to change on the stop today") stands in for it.
    assert [c for c in below if c["action"]["type"] != "WATCH"] == []
    assert len(below) == 1 and below[0]["headline"].startswith("within ")
    cards = _stop_cards(_raise_case(_RAISE_STEP + 0.5, gap=2.0,
                                    pnl=_LOCK_PNL + 5, shares=100))
    assert len(cards) == 1
    assert cards[0]["action"]["type"] == "TRIM_AND_TIGHTEN"


def test_stop_raise_exactly_min_step_is_nudged():
    # The gate is strict `<`: a raise of exactly the step still fires.
    assert len(_stop_cards(_raise_case(_RAISE_STEP))) == 1


# ── Review-fix follow-ups: only reduce calls ON the name defer ───────────────

def test_risk_card_attribution_does_not_silence_weak_large_or_stop():
    # A sector_concentration `risk` card's ticker is the sector's largest
    # holding (an attribution), not a trim target: that name keeps its own
    # weak-large card and its normal stop card.
    port_df = make_port_df([_wl_row()])
    act = [_act("risk")]
    items = _review_list(port_df, [], [], {}, _TODAY, portfolio_value=100_000.0,
                         act_today=act)
    assert len(_weak_large_items(items)) == 1
    assert "min_trim" not in act[0]
    port_df = make_port_df([{"ticker": "AAA", "weight": 5.0, "pnl_pct": _LOCK_PNL + 5,
                             "gap_to_stop": _APPR_GAP - 1}])
    it = _appr_item(_review_list(port_df, [], [], {}, _TODAY,
                                 portfolio_value=100_000.0, act_today=[_act("risk")]))
    assert it["lifecycle"] == "winning"
    assert "still has room" in it["why"]


def test_risk_card_attribution_keeps_critical_profit_lock_trim():
    cards = _stop_cards(_review_list(
        make_port_df([{"ticker": "AAA", "weight": 5.0, "price": 100.0, "stop": 98.0,
                       "gap_to_stop": 2.0, "shares": 100, "pnl_pct": _LOCK_PNL + 5}]),
        [], [], {"AAA": {"atr": (100.0 - 98.0 - _RAISE_STEP - 0.5) / _TIGHTEN_MULT}},
        _TODAY, portfolio_value=100_000.0, act_today=[_act("risk")]))
    assert len(cards) == 1
    assert cards[0]["action"]["type"] == "TRIM_AND_TIGHTEN"


def test_deterioration_trim_defers_without_exit_badge():
    port_df = make_port_df([{"ticker": "AAA", "weight": 5.0, "pnl_pct": _LOCK_PNL + 5,
                             "gap_to_stop": _APPR_GAP - 1}])
    it = _appr_item(_review_list(port_df, [], [], {}, _TODAY, portfolio_value=100_000.0,
                                 act_today=[_act("deterioration_trim")]))
    assert it["lifecycle"] != "exit"
    assert it["action"]["type"] == "TIGHTEN_ONLY"
    assert "already says to reduce AAA" in it["why"]
    act = [_act("deterioration_trim")]
    items = _review_list(make_port_df([_wl_row()]), [], [], {}, _TODAY,
                         portfolio_value=100_000.0, act_today=act)
    # BriefSkipSizeBlind: no separate weak-large card, and (this fixture's deterioration
    # trim carries no count) the weak-large size now rides on the Act card as its minimum.
    assert _weak_large_items(items) == []
    assert act[0]["min_trim"]["reason_key"] == "weak_large"


def test_weak_large_kept_beside_premortem_act_item():
    act = [_act("premortem_triggered")]
    items = _review_list(make_port_df([_wl_row()]), [], [], {}, _TODAY,
                         portfolio_value=100_000.0, act_today=act)
    assert len(_weak_large_items(items)) == 1
    assert "min_trim" not in act[0]


def test_build_daily_briefing_sell_plus_weak_large_is_one_act_card():
    from stock_analyzer import decision_bucket
    port_df = make_port_df([{"ticker": "AAA", "weight": LARGE_POSITION_WEIGHT_PCT + 2,
                             "score": WEAK_CONVICTION_SCORE - 14, "signal": "Sell"}])
    brief = build_daily_briefing(
        port_df=port_df, alert_list=[], risk_recs=[], news_items=[],
        macro_events=[], held_data={}, scanner_results=None,
        portfolio_value=100_000.0, today=_TODAY, market_context={"tone": "bull"},
    )
    sell = [a for a in brief["act_today"] if a.get("ticker") == "AAA"]
    assert len(sell) == 1 and sell[0]["kind"] == "sell_signal"
    assert sell[0]["min_trim"]["target_weight"] == _WL_TARGET
    assert "At minimum, trim" in sell[0]["reason"]
    assert _weak_large_items(brief["review_list"]) == []
    split = decision_bucket.split_defensive(brief["act_today"], brief["review_list"])
    assert [i.get("ticker") for i in split["act"]].count("AAA") == 1


# ── Review Before Close: analyst rating-change Watch flag (finding #22) ─────
_FLAGGED_REV = {"net": -2, "upgrades_90d": 0, "downgrades_90d": 2}
_CLEAN_REV = {"net": 1, "upgrades_90d": 1, "downgrades_90d": 0}


def _earn_item(ticker_weight: float, revisions, n: int = 8):
    port_df = make_port_df(_earn_rows("AAA", ticker_weight, n))
    bundle = {"earnings": "2026-07-29"}
    if revisions is not None:
        bundle["revisions"] = revisions
    items = _review_list(port_df, [], [], {"AAA": bundle}, _TODAY, portfolio_value=100_000.0)
    return find_item(items, "AAA")


@pytest.mark.parametrize("over_floor", [False, True])
def test_earnings_card_flagged_sets_separate_field_why_unchanged(over_floor):
    floor = _dynamic_overweight_floor(8)
    w = floor + 3.0 if over_floor else 5.0
    base = _earn_item(w, None)
    flagged = _earn_item(w, _FLAGGED_REV)
    line = _revision_flag_mod.flag_line(_revision_flag_mod.read({"revisions": _FLAGGED_REV}))
    assert line
    assert flagged["revision_flag_line"] == line
    assert flagged["why"] == base["why"]
    for k in ("action", "priority", "headline", "trigger", "weight"):
        assert flagged[k] == base[k]


def test_earnings_card_unflagged_and_unknown_have_no_flag_field():
    base = _earn_item(5.0, None)
    for rev in ({}, _CLEAN_REV):
        it = _earn_item(5.0, rev)
        assert it["why"] == base["why"]
        assert not it.get("revision_flag_line")
    assert not base.get("revision_flag_line")


def test_brief_and_playbook_agree_on_the_rating_change_flag():
    # Finding #22: the 🏠 Brief 📅 card and the 🔔 playbook show the same flag line
    # from the same bundle, and neither sizes a trim from it.
    from stock_analyzer import earnings_advisor
    for rev in (_FLAGGED_REV, _CLEAN_REV, {}):
        r = _revision_flag_mod.read({"revisions": rev})
        line = _revision_flag_mod.flag_line(r)
        assert (line is not None) == _revision_flag_mod.is_flagged(r)
        assert _earn_item(5.0, rev).get("revision_flag_line") == line
        port_df = make_port_df(_earn_rows("AAA", 5.0, 8))
        pb = earnings_advisor.build_earnings_playbook(
            port_df, {"AAA": {"earnings": "2026-07-29", "revisions": rev}}, today=_TODAY)
        p = next(x for x in pb if x["ticker"] == "AAA")
        assert p["revision_flag"] == _revision_flag_mod.is_flagged(r)
        if line:
            assert line in p["flag_lines"]
        else:
            assert not any("Analyst ratings" in s for s in p["flag_lines"])
        assert p["action"] != "REDUCE"

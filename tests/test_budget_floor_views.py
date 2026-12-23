"""BuyWindowSplit Part 1a-i, downstream views: a remainder-floor cut must still read as the
floor one step downstream (Analysis mirroring the Watchlist or Grow Today, the Analysis
scorecard Shares cell). Companion to tests/test_budget_floor.py."""
import datetime

import pandas as pd
import pytest

from stock_analyzer import budget_view as bv
from stock_analyzer import daily_budget
from stock_analyzer import entry_day_view
from stock_analyzer import hold_reasons as hr
from stock_analyzer import leverage_limits
from stock_analyzer.constants import BUDGET_PARTIAL_MIN_FRACTION

pytestmark = pytest.mark.fast

PCT = f"{BUDGET_PARTIAL_MIN_FRACTION * 100:g}"
TODAY = datetime.date(2026, 10, 16)
NOW = datetime.datetime(2026, 10, 16, 15, 0, tzinfo=datetime.timezone.utc)  # 11:00 ET
_COLS = ["traded_at", "action", "ticker", "shares", "price"]
# net capital 10,000 -> budget 40% = 4,000; 24 sh x $100 = 24% of net capital.
INPUTS = {"gross_book": 14000.0, "net_capital": 10000.0, "basis_state": "levered",
          "cash_balance": -4000.0, "cash_as_of": "2026-10-16T13:45:00+00:00"}
NO_TRADES = pd.DataFrame(columns=_COLS)


def _ps(shares, price=100.0):
    return {"shares": shares, "risk_budget": 100.0, "actual_risk": shares * 4.0,
            "risk_per_share": 4.0, "total_cost": round(shares * price, 2),
            "portfolio_pct": round(shares * price / 14000.0 * 100, 1),
            "risk_pct_actual": round(shares * 4.0 / 14000.0 * 100, 2),
            "ceiling_pct": 15.0, "ceiling_capped": False,
            "uncapped_shares": shares, "uncapped_pct": 17.1,
            "capital_capped": False, "capital_pct": float(shares)}


def _ask(tk, comp, shares):
    return {"ticker": tk, "composite": comp, "price": 100.0, "ps": _ps(shares)}


def _gt_cache(picks):
    pk = [{"ticker": t, "composite_score": c, "score": 70.0, "price": 100.0,
           "sector": "Tech", "sizing": {**_ps(sh), "port_pct": 17.1}}
          for t, c, sh in picks]
    brief = {"grow_today": {"tone": "bull", "new_picks": pk,
                            "add_positions": [], "overflow_picks": []}}
    return bv.postpass(brief, INPUTS, NO_TRADES, {}, TODAY, NOW)["cache"]


def _plan(asks, cache, **kw):
    return bv.plan_downstream(INPUTS, NO_TRADES, {}, cache, TODAY, NOW, asks, **kw)


def _floor_other(n, m):
    return (f"Not sized: what's left of today's budget buys only {n} of its {m} shares, "
            f"under {PCT}% of its full size. Resets tomorrow.")


FLOOR_WHY = f"what's left of today's budget buys under {PCT}% of its full size"


def test_analysis_mirrors_a_watchlist_floor_cut_name_as_the_floor():
    cache = _gt_cache([("GT1", 90, 16)])               # GT takes 1,600 -> 2,400 left
    asks = [_ask("W1", 90, 22), _ask("W2", 80, 24)]    # W1 2,200 -> 200 left = 2 of 24
    wl_plan = _plan(asks, cache)
    w2 = wl_plan["results"]["W2"]
    assert (w2["status"], w2["ps"], w2["note"]) == ("budget_exhausted", None,
                                                    _floor_other(2, 24))
    assert (w2["exhausted_by"], w2["floor_shares"], w2["uncapped_shares"]) == (
        "remainder_floor", 2, 24)
    wl = bv.wl_plan_cache(asks, TODAY, 7)
    an = _plan([_ask("W2", 80, 24)], cache, mirror_gt=True, independent=True,
               need_wl=True, wl_cache=wl, epoch=7)["results"]["W2"]
    assert an["status"] == "budget_exhausted" and an["ps"] is None
    assert an["note"] == _floor_other(2, 24)
    assert an["exhausted_by"] == "remainder_floor"


def test_analysis_mirrors_a_grow_today_floor_cut_name_as_the_floor():
    cache = _gt_cache([("GT1", 90, 38), ("GT2", 80, 24)])   # 3,800 -> 200 left = 2 of 24
    assert cache["per_ticker"]["GT2"]["exhausted_by"] == "remainder_floor"
    r = _plan([_ask("GT2", 80, 24)], cache, mirror_gt=True,
              independent=True)["results"]["GT2"]
    assert r["status"] == "budget_exhausted" and r["ps"] is None
    assert r["note"] == _floor_other(2, 24)
    assert (r["exhausted_by"], r["floor_shares"], r["uncapped_shares"]) == (
        "remainder_floor", 2, 24)


def test_scorecard_cell_reads_the_floor_and_old_branches_still_win():
    ex = daily_budget.BUDGET_EXHAUSTED
    assert hr.floor_unsized_why() == FLOOR_WHY
    assert entry_day_view.scorecard_no_size_text(
        ex, False, exhausted_by="remainder_floor") == f"— (no size today: {FLOOR_WHY})"
    # controls: no floor -> "budget used"; called and leverage keep their own reasons
    assert entry_day_view.scorecard_no_size_text(ex, False) == \
        "— (no size today: budget used)"
    assert entry_day_view.scorecard_no_size_text(
        ex, True, exhausted_by="remainder_floor") == \
        f"— (no size today: {daily_budget.CALLED_REASON})"
    assert entry_day_view.scorecard_no_size_text(
        ex, True, leverage_limits.CALLED_BY, "remainder_floor") == \
        f"— (not buying today: {hr.leverage_unsized_why()})"
    # the floor never leaks onto another status
    assert entry_day_view.scorecard_no_size_text(
        daily_budget.BUDGET_UNKNOWN, False, exhausted_by="remainder_floor") == \
        "— (no size today: budget couldn't be checked)"


def test_a_non_floor_result_keeps_exactly_status_ps_note():
    cache = _gt_cache([("GT1", 90, 40)])               # 4,000: nothing left, plain exhausted
    res = _plan([_ask("WLA", 80, 24)], cache)["results"]["WLA"]
    assert res["status"] == "budget_exhausted"
    assert set(res) == {"status", "ps", "note"}
    for r in (bv._from_entry(_ps(24), {"status": "sized"}, False),
              bv._from_entry(_ps(24), {"status": "budget_exhausted"}, False),
              bv._from_entry(_ps(24), {"status": "budget_partial", "shares": 6,
                                       "uncapped_shares": 24}, False)):
        assert set(r) == {"status", "ps", "note"}
    # control: a floor entry is the only thing that adds keys
    fl = bv._from_entry(_ps(24), {"status": "budget_exhausted", "exhausted_by":
                                  "remainder_floor", "floor_shares": 2,
                                  "uncapped_shares": 24}, False)
    assert set(fl) == {"status", "ps", "note", "exhausted_by", "floor_shares",
                       "uncapped_shares"}

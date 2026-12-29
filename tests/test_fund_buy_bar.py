"""Tests for stock_analyzer/fund_buy_bar.py (EtfBuyBarSplit C0 + C1; owner
answers Q1-Q3 2026-12-28).

C1: the pure fund legs (`score_legs`, `up_day_leg`) at their boundaries, and
the never-raises shapes. C0 parity: a fund at composite 70 on a bull day must
not be offered a size by `buy_decision.decide`; that is the bug the page wiring
(C2b) closes, so it is a strict xfail until then and flips when C2b lands.
"""
from __future__ import annotations

import pytest

from stock_analyzer import fund_buy_bar as fbb
from stock_analyzer.constants import COMPOSITE_STRONG_BUY, ETF_AUM_THIN_FLOOR_USD

pytestmark = pytest.mark.fast

_FLOOR = ETF_AUM_THIN_FLOOR_USD
_BAR = COMPOSITE_STRONG_BUY


def _fund(total=_BAR + 5.0, aum=_FLOOR + 1.0, **over):
    b = {"asset_type": "etf", "etf_total": total, "etf_facts": {"total_assets": aum}}
    b.update(over)
    return b


# ── is_fund ──────────────────────────────────────────────────────────────────

def test_is_fund_true_only_for_an_etf_dict():
    assert fbb.is_fund({"asset_type": "etf"}) is True
    assert fbb.is_fund({"asset_type": "stock"}) is False
    assert fbb.is_fund({}) is False
    assert fbb.is_fund({"etf_total": 80.0}) is False  # legacy bundle, no asset_type


@pytest.mark.parametrize("bad", [None, [], "etf", 5, ("asset_type", "etf")])
def test_is_fund_false_for_a_non_dict(bad):
    assert fbb.is_fund(bad) is False


# ── score_legs ───────────────────────────────────────────────────────────────

def test_score_clear_returns_the_floats_read():
    s = fbb.score_legs(_fund(total=80, aum=_FLOOR + 1))
    assert s["state"] == "clear" and s["leg"] is None
    assert s["values"] == {"total": 80.0, "aum": float(_FLOOR + 1)}


def test_score_boundary_at_the_bar_passes_and_just_under_holds():
    assert fbb.score_legs(_fund(total=_BAR))["state"] == "clear"
    s = fbb.score_legs(_fund(total=74.9))
    assert s["state"] == "hold" and s["leg"] == fbb.LEG_SCORE
    assert s["values"]["total"] == 74.9


def test_aum_at_the_floor_passes_and_just_under_is_low():
    assert fbb.score_legs(_fund(aum=_FLOOR))["state"] == "clear"
    s = fbb.score_legs(_fund(aum=_FLOOR - 1))
    assert s["state"] == "hold" and s["leg"] == fbb.LEG_AUM_LOW


@pytest.mark.parametrize("aum", [None, float("nan"), "x", [], {}])
def test_aum_unreadable_is_unread(aum):
    s = fbb.score_legs(_fund(aum=aum))
    assert s["state"] == "unread" and s["leg"] == fbb.LEG_AUM_UNREAD


def test_etf_facts_none_is_aum_unread():
    s = fbb.score_legs(_fund(etf_facts=None))
    assert s["state"] == "unread" and s["leg"] == fbb.LEG_AUM_UNREAD


def test_etf_facts_missing_total_assets_key_is_aum_unread():
    s = fbb.score_legs(_fund(etf_facts={}))
    assert s["state"] == "unread" and s["leg"] == fbb.LEG_AUM_UNREAD


@pytest.mark.parametrize("total", [None, float("nan"), float("inf"), "x", [], {}])
def test_total_unreadable_is_total_unread(total):
    s = fbb.score_legs(_fund(total=total))
    assert s["state"] == "unread" and s["leg"] == fbb.LEG_TOTAL_UNREAD


def test_order_is_total_then_aum_then_score():
    # total unreadable beats an unread AUM
    assert fbb.score_legs(_fund(total=None, aum=None))["leg"] == fbb.LEG_TOTAL_UNREAD
    # AUM unread / low beats a low score (Grow's order: AUM before the bar)
    assert fbb.score_legs(_fund(total=60.0, aum=None))["leg"] == fbb.LEG_AUM_UNREAD
    assert fbb.score_legs(_fund(total=60.0, aum=_FLOOR - 1))["leg"] == fbb.LEG_AUM_LOW
    assert fbb.score_legs(_fund(total=60.0))["leg"] == fbb.LEG_SCORE


@pytest.mark.parametrize("bundle", [
    None, {}, [], "str", 5, {"asset_type": "stock", "etf_total": 90.0},
    {"etf_total": 90.0},
])
def test_non_fund_is_not_fund(bundle):
    s = fbb.score_legs(bundle)
    assert s["state"] == "not_fund" and s["leg"] is None


# ── up_day_leg ───────────────────────────────────────────────────────────────

def test_up_day_bull_is_clear():
    assert fbb.up_day_leg("bull") == {"state": "clear", "leg": None}


@pytest.mark.parametrize("tone", ["flat", "bear", None, "", "BULL", 1, [], {}])
def test_up_day_anything_else_holds(tone):
    assert fbb.up_day_leg(tone) == {"state": "hold", "leg": fbb.LEG_UP_DAY}


def test_up_day_tone_whose_eq_raises_holds():
    class Boom:
        def __eq__(self, other):
            raise RuntimeError("x")
        __hash__ = None

    assert fbb.up_day_leg(Boom())["state"] == "hold"


# ── never raises ─────────────────────────────────────────────────────────────

class _RaisingGet(dict):
    def get(self, *a, **k):
        raise RuntimeError("boom")


class _RaisesOnTotal(dict):
    """asset_type reads fine; every other key blows up."""
    def get(self, key, default=None):
        if key == "asset_type":
            return "etf"
        raise RuntimeError("boom")


@pytest.mark.parametrize("bundle", [
    None, {}, [], "str", {"asset_type": "etf"},
    _fund(etf_facts=[]), _fund(etf_facts=["total_assets"]), _fund(etf_facts="x"),
    _RaisingGet(), _RaisingGet(asset_type="etf"), _RaisesOnTotal(),
])
def test_score_legs_never_raises_and_returns_the_dict_shape(bundle):
    s = fbb.score_legs(bundle)
    assert set(s) == {"state", "leg", "values"}
    assert set(s["values"]) == {"total", "aum"}
    assert s["state"] in {"not_fund", "clear", "hold", "unread"}


def test_bare_fund_with_nothing_else_is_unread_never_clear():
    s = fbb.score_legs({"asset_type": "etf"})
    assert s["state"] == "unread" and s["leg"] == fbb.LEG_TOTAL_UNREAD


def test_etf_facts_as_a_list_is_unread_not_clear():
    s = fbb.score_legs(_fund(etf_facts=[]))
    assert s["state"] == "unread" and s["leg"] == fbb.LEG_AUM_UNREAD


def test_a_bundle_whose_get_raises_is_not_a_fund_never_frozen():
    # is_fund can't be judged -> "not_fund": the caller's non-fund path runs, so a
    # stock whose bundle misbehaves is never frozen by this module.
    assert fbb.is_fund(_RaisingGet(asset_type="etf")) is False
    assert fbb.score_legs(_RaisingGet(asset_type="etf"))["state"] == "not_fund"


def test_a_fund_that_blows_up_mid_read_is_unread_with_its_own_leg():
    # EtfBuyBarSplit C2a (C1 review (c)): never blamed on the composite.
    s = fbb.score_legs(_RaisesOnTotal())
    assert s["state"] == "unread" and s["leg"] == fbb.LEG_CHECK_FAILED


# ── C0 parity: the pages must hold a 70.0 fund on a bull day ─────────────────

@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="EtfBuyBarSplit C2b wires the fund bar into the pages")
def test_c0_parity_a_70_fund_on_a_bull_day_is_not_offered_a_size():
    """Grow Today never buys a fund under COMPOSITE_STRONG_BUY, yet at HEAD
    `buy_decision.decide` sizes the same fund on the pages (the two-voices bug).

    Passes ONLY once the fund bar is wired into the pages (EtfBuyBarSplit C2b);
    remove the xfail marker in that commit.
    """
    from tests import test_buy_decision as tbd
    bull = {"tone": "bull", "sp500_pct": 1.0, "available": True, "source": "live",
            "as_of": None}
    bundle = tbd._etf_bundle()
    assert bundle["etf_total"] == 70.0 and bundle["etf_total"] < _BAR
    # asset_type etf, AUM readable and above the floor: only the composite is short.
    bundle["etf_facts"] = {"total_assets": _FLOOR + 1.0}
    bundle["stale_as_of"] = None
    d = tbd._decide(bundle=bundle, run=tbd._run(tone=bull))
    assert d["basis"] == "etf"
    assert d["offer_size"] is False

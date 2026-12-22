"""A4 C3b-1: the >18% Act Today single-name trim (docs/plans/tuneup-sell.md "C3 build spec").

Written by the lead BEFORE the module exists (TDD): every test here fails with an
ImportError until stock_analyzer/concentration_trim.py is built.

Owner rules pinned here (2026-12-21 T2, 2026-12-22 Q1):
- a held name strictly above SINGLE_NAME_TRIM_TRIGGER is trimmed back to SINGLE_NAME_CEILING,
  outside earnings week, whatever its gain or score;
- inside earnings week the earnings rule owns it (no card here);
- sized from current holdings (pre-trade gross book), so it nets any logged sale itself;
- a sub-one-share excess is "No trim today", never a 0-share sale.
"""
from __future__ import annotations

import math
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from stock_analyzer import act_trim_fold, act_window, trim_landing, trim_sizing
from stock_analyzer.constants import SINGLE_NAME_CEILING, SINGLE_NAME_TRIM_TRIGGER

from stock_analyzer import concentration_trim  # noqa: E402  (fails until C3b-1 is built)

ET = ZoneInfo("America/New_York")
TUE_MIDDAY = datetime(2026, 12, 22, 11, 0, tzinfo=ET)   # regular session
SAT = datetime(2026, 12, 26, 10, 0, tzinfo=ET)          # weekend
HOLIDAY_FRI = datetime(2026, 12, 25, 10, 0, tzinfo=ET)  # Christmas, market closed

TRIG = SINGLE_NAME_TRIM_TRIGGER
CEIL = SINGLE_NAME_CEILING


# ── decide ────────────────────────────────────────────────────────────────────

def test_reason_key_is_concentration():
    assert concentration_trim.REASON_KEY == "concentration"


def test_at_trigger_is_no_trim():
    # strict ">" like every other trigger site (portfolio.py:1075, trim_sizing.py:230)
    assert concentration_trim.decide(TRIG, 100, None)["state"] == "none"


def test_just_above_trigger_trims_to_ceiling():
    d = concentration_trim.decide(TRIG + 0.1, 100, None)
    assert d["state"] == "trim"
    n = trim_sizing.shares_to_trim(100, TRIG + 0.1, CEIL)
    assert n >= 1
    assert d["trim_shares"] == n
    assert d["target_pct"] == CEIL
    assert d["weight_pct"] == pytest.approx(TRIG + 0.1)
    assert d["landing_weight"] == pytest.approx(trim_landing.landing_weight(100, TRIG + 0.1, n))


def test_at_ceiling_is_no_trim():
    assert concentration_trim.decide(CEIL, 100, None)["state"] == "none"


def test_between_ceiling_and_trigger_is_no_trim():
    assert concentration_trim.decide((CEIL + TRIG) / 2, 100, None)["state"] == "none"


@pytest.mark.parametrize("w,s", [
    (None, 100), (float("nan"), 100), (float("inf"), 100), ("x", 100),
    (20.0, 0), (20.0, -5), (20.0, None), (20.0, float("nan")), (0.0, 100), (-3.0, 100),
])
def test_unreadable_inputs_are_unread(w, s):
    assert concentration_trim.decide(w, s, None)["state"] == "unread"


def test_never_raises_on_garbage():
    assert concentration_trim.decide(object(), object(), object())["state"] == "unread"


def test_sub_share_excess_is_subshare():
    # 4 shares at 19%: floor(4 * 4 / 19) = 0
    d = concentration_trim.decide(19.0, 4, None)
    assert d["state"] == "subshare"
    assert d["trim_shares"] == 0


@pytest.mark.parametrize("days,state", [
    (7, "in_window"), (0, "in_window"), (3, "in_window"),
    (8, "trim"), (-1, "trim"),
    (None, "trim"),  # an unknown earnings date fires the agreed, smaller sale
])
def test_earnings_window_edges(days, state):
    assert concentration_trim.decide(20.0, 100, days)["state"] == state


def test_window_edge_matches_trim_sizing():
    # the window comes from trim_sizing, never a second copy of EARNINGS_IMMINENT_DAYS
    for days in range(-2, 12):
        in_w = trim_sizing.in_earnings_window(days)
        assert (concentration_trim.decide(20.0, 100, days)["state"] == "in_window") is in_w


def test_fractional_holding_sizes_whole_shares():
    d = concentration_trim.decide(30.0, 10.5, None)
    assert d["state"] == "trim"
    assert d["trim_shares"] == math.floor(10.5 * (30.0 - CEIL) / 30.0)


# ── review_items ──────────────────────────────────────────────────────────────

def _row(t, w, shares, price):
    return {"Ticker": t, "Weight (%)": w, "Shares": shares, "Shares Exact": shares, "Price": price}


def _df(*rows):
    return pd.DataFrame(list(rows))


def _by_ticker(items):
    return {i["ticker"]: i for i in items}


def test_trim_card_shape_and_text():
    items = concentration_trim.review_items(
        _df(_row("AAA", 20.0, 100, 50.0)), {}, full_exit=set(), fold_tickers=set(),
        now_et=TUE_MIDDAY)
    assert len(items) == 1
    it = items[0]
    n = trim_sizing.shares_to_trim(100, 20.0, CEIL)
    assert it["ticker"] == "AAA"
    assert it["priority"] == "medium"
    assert it["icon"] == "✂️"
    assert it["_u6_kind"] == "concentration"
    assert it["weight"] == pytest.approx(20.0)
    a = it["action"]
    assert a["type"] == "TRIM_TO_TARGET"
    assert a["reason_key"] == "concentration"
    assert a["trim_shares"] == n
    assert a["trim_dollars"] == round(n * 50.0, 0)
    assert a["from_weight"] == pytest.approx(20.0)
    assert a["target_weight"] == CEIL
    assert a["landing_weight"] == pytest.approx(trim_landing.landing_weight(100, 20.0, n))
    assert it["headline"] == f"over the {TRIG:.0f}% single-name trim trigger — 20.0% weight"
    assert it["why"] == (
        f"Weight 20.0% is over the {TRIG:.0f}% single-name trim trigger, so it is trimmed "
        f"back to the {CEIL:.0f}% single-name ceiling. A size limit, whatever the score.")
    assert it["trigger"] == (
        f"Sell {act_window.act_by_phrase(TUE_MIDDAY)}. After it, adds stay held while it is at "
        f"or above {CEIL:.0f}%; it is trimmed again only if it is above {TRIG:.0f}%.")


@pytest.mark.parametrize("now", [SAT, HOLIDAY_FRI])
def test_closed_day_trigger_names_the_next_open(now):
    it = concentration_trim.review_items(
        _df(_row("AAA", 20.0, 100, 50.0)), {}, full_exit=set(), fold_tickers=set(),
        now_et=now)[0]
    assert "before close" not in it["trigger"]
    assert "Monday's open" in it["trigger"]


def test_subshare_card_is_a_watch_with_no_trim_text():
    it = concentration_trim.review_items(
        _df(_row("SUB", 19.0, 4, 50.0)), {}, full_exit=set(), fold_tickers=set(),
        now_et=TUE_MIDDAY)[0]
    assert it["action"] == {"type": "WATCH"}
    assert it["_u6_kind"] == "concentration"
    assert it["why"] == (
        f"No trim today: weight 19.0% is over the {TRIG:.0f}% single-name trim trigger, but its "
        f"excess over the {CEIL:.0f}% ceiling is under one share at today's price.")
    assert it["trigger"] == (
        f"Adds stay held while it is at or above {CEIL:.0f}%; re-checked each build.")


def test_which_names_get_a_card():
    df = _df(
        _row("AAA", 20.0, 100, 50.0),            # trim
        _row("MID", 16.0, 100, 50.0),            # 15-18: no card
        _row("EDGE", TRIG, 100, 50.0),           # exactly 18.0: no card
        _row("EXIT", 22.0, 100, 50.0),           # full exit on Act Today: no card
        _row("FOLD", 21.0, 100, 50.0),           # partial reduce: tagged to fold
        _row("NOPX", 25.0, 100, float("nan")),   # no price: no card
        _row("ERN", 19.0, 100, 50.0),            # earnings week: earnings rule owns it
    )
    items = _by_ticker(concentration_trim.review_items(
        df, {"ERN": 3, "AAA": 30}, full_exit={"EXIT"}, fold_tickers={"FOLD"},
        now_et=TUE_MIDDAY))
    assert set(items) == {"AAA", "FOLD"}
    assert items["FOLD"][act_trim_fold.FOLD_KEY] == "FOLD"
    assert act_trim_fold.FOLD_KEY not in items["AAA"]


def test_ticker_sets_match_case_insensitively():
    items = concentration_trim.review_items(
        _df(_row("abc", 22.0, 100, 50.0)), {"ABC": 2}, full_exit=set(), fold_tickers=set(),
        now_et=TUE_MIDDAY)
    assert items == []  # in the window by its upper-case key


def test_unread_weight_row_gets_no_card():
    items = concentration_trim.review_items(
        _df(_row("UNR", None, 100, 50.0)), {}, full_exit=set(), fold_tickers=set(),
        now_et=TUE_MIDDAY)
    assert items == []


@pytest.mark.parametrize("bad", [None, pd.DataFrame(), "not a frame"])
def test_review_items_empty_or_bad_frame_is_no_cards(bad):
    assert concentration_trim.review_items(
        bad, {}, full_exit=set(), fold_tickers=set(), now_et=TUE_MIDDAY) == []


def test_post_sale_holdings_size_only_the_remainder():
    # Q1 / self-netting: after a logged sale the holding is smaller and its weight lower;
    # the card sizes from what is held now and never lands below the ceiling.
    before = concentration_trim.decide(24.0, 100, None)
    after = concentration_trim.decide(20.0, 80, None)
    assert after["trim_shares"] < before["trim_shares"]
    assert after["landing_weight"] >= CEIL


def test_numpy_int_earnings_days_count_as_in_the_window():
    # review note (A4 C3b-1): an integral non-int (numpy) must not read as "outside the window"
    np = pytest.importorskip("numpy")
    assert concentration_trim.decide(20.0, 100, np.int64(3))["state"] == "in_window"

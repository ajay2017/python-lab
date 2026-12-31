"""WatchlistDetCaptionEnterNow (C5f), re-pinned by D1 C6 (owner D2, 2026-12-28): NO 📋 Watchlist Ready card of
any kind carries a chart caption. The 12-27 chart-only caption beside "Not a buy today" / "No decision" and the
"the composite still rates it ENTER NOW" caption beside a buy are both retired; the chart fact is ONE clause inside a
BUY's own summary (`own_chart_hold.watch_line`), and a card that is not a buy carries none.

Pinned here:

  1  `watchlist_mirror.card_text` has no `deterioration_warning` key on any kind (a stale card that still carries
     the retired caption keys never leaks it);
  2  `watchlist_advisor`: an ENTER_NOW card with a WATCH chart carries the clause in its summary and no caption
     key set, one without a flag carries neither; a card that is not a buy carries no chart fact.
"""
import pytest

from stock_analyzer import watchlist_mirror as wm
from stock_analyzer.watchlist_advisor import build_watchlist_recommendation
from tests.test_watchlist_advisor import _DET_CTX, _base_data, _chart_data, _det_df

pytestmark = pytest.mark.fast

OLD_ENTER = "📉 OXY's own recent price action shows a weakening trend — x. the composite still rates it ENTER NOW."
OLD_CHART = "📉 OXY's own recent price action shows a weakening trend — x. This describes the stock's chart (you don't own it yet)."
CARD = {"ticker": "OXY", "action": "ENTER_NOW", "title": "OXY — Ready to Enter", "summary": "s", "detail": "d.",
        "deterioration_warning": OLD_ENTER, "deterioration_chart_only": OLD_CHART}


def _view(kind):
    return {"kind": kind, "badge": "Not a buy today", "line": "Market closed: No buy is sized today.",
            "tone": "amber", "shares": 7 if kind == wm.KIND_BUY else None}


_NON_BUY_KINDS = sorted(v for k, v in vars(wm).items() if k.startswith("KIND_") and v != wm.KIND_BUY)


def test_the_non_buy_kinds_are_the_four_this_file_covers():
    # a new KIND_* constant must be thought through here, not silently skipped
    assert _NON_BUY_KINDS == sorted([wm.KIND_SESSION, wm.KIND_NOT_TODAY, wm.KIND_NOT_YET, wm.KIND_NO_DECISION])


# ═══ 1. watchlist_mirror.card_text ══════════════════════════════════════════════
@pytest.mark.parametrize("kind", [wm.KIND_BUY] + _NON_BUY_KINDS)
def test_card_text_has_no_caption_key_and_never_leaks_the_retired_captions(kind):
    t = wm.card_text(_view(kind), CARD)
    assert "deterioration_warning" not in t
    for v in t.values():
        assert OLD_ENTER not in str(v) and OLD_CHART not in str(v)


def test_the_exception_path_has_no_caption_key():
    class _Boom(dict):
        def get(self, *a, **k):
            raise RuntimeError("x")

    t = wm.card_text(_Boom(kind=wm.KIND_BUY), _Boom())
    assert "deterioration_warning" not in t and t["sized_line"] is None


def test_a_buy_keeps_its_own_summary_unchanged_so_the_clause_reaches_the_page():
    card = dict(CARD, summary="Score 72/100. Every entry check passes (its own chart is 8.2% below x): go.")
    assert wm.card_text(_view(wm.KIND_BUY), card)["summary"] == card["summary"]


@pytest.mark.parametrize("kind", _NON_BUY_KINDS)
def test_a_non_buy_summary_is_the_badge_line_alone_with_no_chart_fact(kind):
    card = dict(CARD, summary="Score 72/100. Every entry check passes (its own chart is 8.2% below x): go.")
    t = wm.card_text(_view(kind), card)
    assert "own chart" not in t["summary"] and "own chart" not in t["detail"]


# ═══ 2. watchlist_advisor ═══════════════════════════════════════════════════════
def test_an_enter_now_card_with_a_watch_chart_carries_the_clause_and_no_caption():
    # D1 C2: a WATCH-tier chart read from the own-chart module (an EXIT-tier chart is held, not a buy)
    rec = build_watchlist_recommendation("XYZ", _chart_data(92.0), entry_ctx=dict(_DET_CTX))
    assert rec["action"] == "ENTER_NOW"
    assert rec["deterioration_warning"] is None and "deterioration_chart_only" not in rec
    assert "its own chart is 8.0% below its 3-month high" in rec["summary"]


def test_an_enter_now_card_without_a_flag_carries_neither_caption_nor_clause():
    rec = build_watchlist_recommendation("XYZ", _base_data())
    assert rec["action"] == "ENTER_NOW"
    assert rec["deterioration_warning"] is None
    assert "deterioration_chart_only" not in rec and "own chart" not in rec["summary"]


def test_a_non_enter_now_card_never_carries_a_chart_fact():
    rec = build_watchlist_recommendation("XYZ", _base_data(total=30.0, df=_det_df()))
    assert rec["action"] == "REMOVE"
    assert "deterioration_chart_only" not in rec

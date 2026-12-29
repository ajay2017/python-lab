"""WatchlistDetCaptionEnterNow (C5f): a 📋 Watchlist Ready card that is NOT a sized buy today must not carry
the "the composite still rates it ENTER NOW" caption (a second voice beside "Not a buy today" / "No decision").

Pinned here:

  1  `exit_advisor.candidate_deterioration_caption(verdict_phrase=None)`: the chart description only, no
     composite clause; the existing phrases stay byte-identical;
  2  `watchlist_mirror.card_text` returns `deterioration_warning`: a buy keeps the ENTER NOW caption, every other
     kind gets the card's chart-only caption, never the ENTER NOW one, None when the card has none;
  3  `watchlist_advisor`: an ENTER_NOW card with a deterioration flag carries both fields, one without carries neither.
"""
import pytest

from stock_analyzer import exit_advisor as ea
from stock_analyzer import watchlist_mirror as wm
from stock_analyzer.watchlist_advisor import build_watchlist_recommendation
from tests.test_watchlist_advisor import _DET_CTX, _base_data, _chart_data, _det_df

pytestmark = pytest.mark.fast

_TAIL_CHART_ONLY = "(you don't own it yet)."


def _flag(tier):
    return {"tier": tier, "dd_from_peak_pct": 23.1, "trend_ma": 50}


# ═══ 1. exit_advisor ═══════════════════════════════════════════════════════════
@pytest.mark.parametrize("tier,phrase", [
    (ea.WATCH, "early technical weakness"),
    (ea.TRIM, "a weakening trend"),
    (ea.EXIT, "a broken trend / deep drawdown"),
    ("other", "technical weakness"),
])
def test_chart_only_caption_ends_at_the_chart_description(tier, phrase):
    s = ea.candidate_deterioration_caption(_flag(tier), "OXY", verdict_phrase=None)
    assert s.endswith("This describes the stock's chart, not a position " + _TAIL_CHART_ONLY)
    assert "composite" not in s and ";" not in s
    assert phrase in s and "OXY" in s and "down 23.1% from its ~3-month high" in s


def test_chart_only_caption_is_none_without_a_flag():
    assert ea.candidate_deterioration_caption(None, "OXY", verdict_phrase=None) is None


@pytest.mark.parametrize("phrase", ["ENTER NOW", "a buy", "ready on its own numbers"])
def test_existing_verdict_phrases_are_byte_identical(phrase):
    s = ea.candidate_deterioration_caption(_flag(ea.TRIM), "OXY", verdict_phrase=phrase)
    assert s == (
        "📉 OXY's own recent price action shows a weakening trend — down 23.1% from its ~3-month "
        "high and recently below its 50-day trend line. This describes the stock's chart, not a "
        f"position (you don't own it yet); the composite still rates it {phrase}."
    )


def test_chart_only_is_the_verdict_caption_minus_the_clause():
    full = ea.candidate_deterioration_caption(_flag(ea.WATCH), "OXY", verdict_phrase="ENTER NOW")
    only = ea.candidate_deterioration_caption(_flag(ea.WATCH), "OXY", verdict_phrase=None)
    assert full.startswith(only[:-len("don't own it yet).")])


# ═══ 2. watchlist_mirror.card_text ══════════════════════════════════════════════
ENTER = "📉 OXY's own recent price action shows a weakening trend — x. the composite still rates it ENTER NOW."
CHART = "📉 OXY's own recent price action shows a weakening trend — x. This describes the stock's chart (you don't own it yet)."
CARD = {"ticker": "OXY", "action": "ENTER_NOW", "title": "OXY — Ready to Enter", "summary": "s", "detail": "d.",
        "deterioration_warning": ENTER, "deterioration_chart_only": CHART}


def _view(kind):
    return {"kind": kind, "badge": "Not a buy today", "line": "Market closed: No buy is sized today.",
            "tone": "amber", "shares": 7 if kind == wm.KIND_BUY else None}


_NON_BUY_KINDS = sorted(v for k, v in vars(wm).items() if k.startswith("KIND_") and v != wm.KIND_BUY)


def test_the_non_buy_kinds_are_the_four_this_file_covers():
    # a new KIND_* constant must be thought through here, not silently skipped
    assert _NON_BUY_KINDS == sorted([wm.KIND_SESSION, wm.KIND_NOT_TODAY, wm.KIND_NOT_YET, wm.KIND_NO_DECISION])


def test_card_text_for_a_buy_keeps_the_enter_now_caption():
    assert wm.card_text(_view(wm.KIND_BUY), CARD)["deterioration_warning"] == ENTER


@pytest.mark.parametrize("kind", _NON_BUY_KINDS)
def test_card_text_for_a_non_buy_gives_the_chart_only_caption(kind):
    got = wm.card_text(_view(kind), CARD)["deterioration_warning"]
    assert got == CHART
    assert "ENTER NOW" not in got and "composite" not in got


@pytest.mark.parametrize("kind", _NON_BUY_KINDS)
def test_a_non_buy_card_without_a_chart_only_caption_gets_none_never_the_enter_now_one(kind):
    card = {k: v for k, v in CARD.items() if k != "deterioration_chart_only"}
    assert wm.card_text(_view(kind), card)["deterioration_warning"] is None


@pytest.mark.parametrize("kind", [wm.KIND_BUY] + _NON_BUY_KINDS)
def test_a_card_with_no_caption_gets_none(kind):
    card = {k: v for k, v in CARD.items() if not k.startswith("deterioration")}
    assert wm.card_text(_view(kind), card)["deterioration_warning"] is None


@pytest.mark.parametrize("kind", [wm.KIND_BUY] + _NON_BUY_KINDS)
def test_a_non_string_caption_is_none(kind):
    card = dict(CARD, deterioration_warning=5, deterioration_chart_only=["x"])
    assert wm.card_text(_view(kind), card)["deterioration_warning"] is None


def test_the_exception_path_returns_none():
    class _Boom(dict):
        def get(self, *a, **k):
            raise RuntimeError("x")

    t = wm.card_text(_Boom(kind=wm.KIND_BUY), _Boom())
    assert t["deterioration_warning"] is None and t["sized_line"] is None


# ═══ 3. watchlist_advisor ═══════════════════════════════════════════════════════
def test_an_enter_now_card_with_a_deteriorating_chart_carries_both_captions():
    # D1 C2: a WATCH-tier chart read from the own-chart module (an EXIT-tier chart is held, not a buy)
    rec = build_watchlist_recommendation("XYZ", _chart_data(92.0), entry_ctx=dict(_DET_CTX))
    assert rec["action"] == "ENTER_NOW"
    assert "rates it ENTER NOW" in rec["deterioration_warning"]
    chart = rec["deterioration_chart_only"]
    assert chart.endswith(_TAIL_CHART_ONLY) and "composite" not in chart and "ENTER NOW" not in chart
    assert rec["deterioration_warning"].startswith(chart[:-len("don't own it yet).")])


def test_an_enter_now_card_without_a_flag_carries_neither_caption():
    rec = build_watchlist_recommendation("XYZ", _base_data())
    assert rec["action"] == "ENTER_NOW"
    assert rec["deterioration_warning"] is None
    assert "deterioration_chart_only" not in rec


def test_a_non_enter_now_card_never_carries_the_chart_only_caption():
    rec = build_watchlist_recommendation("XYZ", _base_data(total=30.0, df=_det_df()))
    assert rec["action"] == "REMOVE"
    assert "deterioration_chart_only" not in rec

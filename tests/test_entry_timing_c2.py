"""B3 / entry timing C2 (docs/plans/entry-timing.md; lane B spec T20-T23): the entry decision is
stated, not the zone or a pullback hint.

T20  EntryRuleZoneSplit parity: for an equity that is not held and outside Grow Today's lane,
     the 📋 Watchlist card is ENTER_NOW exactly when the shared Analysis / Research decision
     (`buy_decision.decide`) offers a size. One in-lane case on both sides.
T21  A price one tick above the (rounded) zone top is NEAR the zone and the card is ENTER_NOW:
     the entry rule is "in zone or near zone", never "in zone" alone.
T22  ZoneConditionVacuous: no card branch states the entry zone as a CONDITION in its summary,
     detail or conditions_met (the zone is a fact, never a pass-bar: the call states the decision).
T23  GrowThesisWaitForPullback + the pullback / chase / limit-order / price-alert advice on the
     approaching, WAIT_ENTRY and G-13 low-R:R lens texts: one voice, the app's own call.

No network, no DB, no live clock.
"""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from stock_analyzer import buy_decision as bd
from stock_analyzer import daily_briefing as db_
from stock_analyzer import targets as _targets
from stock_analyzer import watchlist_advisor as wa
from tests.test_buy_decision import (
    TICKER as BD_TICKER, TODAY as BD_TODAY, _book, _bundle as _bd_bundle, _run, _sctx,
)
from tests.test_entry_stretch_live import calm_df
from tests.test_trend_hold_a1 import CLEAR_S, HOLD_S

pytestmark = pytest.mark.fast

ET = ZoneInfo("America/New_York")
_APP_PATH = Path(__file__).resolve().parent.parent / "app.py"
LAST_BAR = date(2026, 12, 18)            # the completed session before BD_TODAY (Mon 12-21)

_FLAT = {"tone": "flat", "sp500_pct": -0.1, "available": True, "source": "live", "as_of": None}
_CLEAR_MAP = {"sectors": set(), "reasons": {}}
_NEWS_OK = {"compound": 0.1, "n": 3, "headline": "fine"}
_UNKNOWN_FIT = {"state": "unknown", "unpriced_sectors": None}


# ═════════════════════════ shared builders ══════════════════════════════════════════════
def _data(price=100.0, *, df="calm", avg=100.0, stop_gap=8.0, upside=32.0, lo=None, hi=None, **over):
    """A Watchlist bundle: a Buy, price `price`, stop `stop_gap` under it, base target `upside`
    over it (R:R = upside / stop_gap), a zone that brackets the price unless lo / hi are given.
    The daily frame is flat at `avg` (SMA20 = avg, ATR14 = 2): a price of 108 reads 4.0 ATRs."""
    d = {"total": 70.0, "rec": {"label": "Buy"}, "current_price": price,
         "entry_lo": price - 4.0 if lo is None else lo,
         "entry_hi": price + 2.0 if hi is None else hi,
         "stop": price - stop_gap, "targets": {"base": price + upside, "base_source": "analyst"},
         "earnings": None,
         "df": calm_df(price=avg, end=LAST_BAR) if isinstance(df, str) else df}
    d.update(over)
    return d


def _ectx(**over):
    c = {"tone_state": _FLAT, "macro_map": _CLEAR_MAP, "sector": "Technology",
         "news": _NEWS_OK, "as_of": BD_TODAY, "grow_lane": False, "trades_read": True}
    c.update(over)
    return c


def _wl_card(data, ctx=None, **kw):
    return wa.build_watchlist_recommendation(
        "XYZ", data, entry_ctx=_ectx() if ctx is None else ctx, **kw)


def _bd_bundle_for(data):
    """The same facts as the Watchlist bundle, in the shape `buy_decision.decide` reads."""
    b = _bd_bundle()
    b.update(current_price=data["current_price"], stop=data["stop"], targets=data["targets"])
    if data.get("df") is not None:
        b["df"] = data["df"]
    else:
        b.pop("df", None)
    return b


def _budget(grow_tickers=()):
    return {"day": BD_TODAY.isoformat(), "grow_tickers": list(grow_tickers), "per_ticker": {}}


def _decide(data, *, lane=False, trend=None):
    run = _run() if trend is None else _run(trend=trend)
    run["run_ctx"] = {**run["run_ctx"], "as_of": BD_TODAY}
    book = _book(budget=_budget([BD_TICKER] if lane else []), allocs={})
    return bd.decide(ticker=BD_TICKER, bundle=_bd_bundle_for(data), sctx=_sctx(),
                     news_items=[{"title": "Fine quarter", "compound": 0.3}], book=book,
                     run=run, today=BD_TODAY, now_et=datetime(2026, 12, 21, 10, 5, tzinfo=ET),
                     epoch=7)


# ═════════════════════════ T20: one rule on both surfaces ═══════════════════════════════
_T20_CASES = {
    "clean": (_data(100.0), {}),
    "stretched_4": (_data(108.0), {}),                      # 4.0 ATRs over a flat 100 average
    "no_df": (_data(108.0, df=None), {}),
    "trend_hold": (_data(100.0), {"trend": HOLD_S}),
    "rr_1_5": (_data(100.0, upside=12.0), {}),              # 12 / 8 = 1.5:1
    "zone_rounding_edge": (_data(10.004, avg=10.004, lo=9.5, hi=10.0, stop_gap=0.8, upside=3.2), {}),
}


def _wl_for_t20(data, trend):
    ctx = _ectx()
    ctx["trend_state"] = CLEAR_S if trend is None else trend      # the run's own default read
    return _wl_card(data, ctx)


@pytest.mark.parametrize("name", sorted(_T20_CASES))
def test_t20_the_watchlist_enters_exactly_when_the_decision_offers_a_size(name):
    data, extra = _T20_CASES[name]
    trend = extra.get("trend")
    card = _wl_for_t20(data, trend)
    dec = _decide(data, trend=trend)
    assert (card["action"] == "ENTER_NOW") == bool(dec["offer_size"]), (
        name, card["action"], card.get("hold_kind"), dec.get("hold"))
    if name == "stretched_4":
        # both surfaces hold for the SAME reason, not merely both hold
        assert card["hold_kind"] == "stretch"
        assert (dec.get("hold") or {}).get("check") == "stretch"


def test_t20_the_clean_cases_enter_on_both_and_every_other_case_holds_on_both():
    enter = {n for n, (d, e) in _T20_CASES.items()
             if _wl_for_t20(d, e.get("trend"))["action"] == "ENTER_NOW"}
    assert enter == {"clean", "zone_rounding_edge"}, enter


def test_t20_in_lane_a_stretched_name_is_entered_on_both_sides():
    data = _data(108.0)
    card = _wl_card(data, _ectx(grow_lane=True))
    dec = _decide(data, lane=True)
    assert card["action"] == "ENTER_NOW" and dec["offer_size"] is True
    # and outside the lane the same name is held on both
    assert _wl_card(data, _ectx(grow_lane=False))["action"] == "ENTRY_HELD"
    assert _decide(data, lane=False)["offer_size"] is False


# ═════════════════════════ T21: in zone OR near the zone ════════════════════════════════
def test_t21_a_price_a_tick_above_the_rounded_zone_top_is_near_the_zone_and_enters():
    price = 10.004
    lo, hi = _targets.entry_zone(price, 0.002)          # the real zone builder: rounds to cents
    assert hi < price, "fixture must put the rounded zone top below the price"
    assert not (lo <= price <= hi)                       # in_zone is False ...
    assert (price - hi) / hi * 100 <= 3.0 + 1e-9         # ... and it is within the near band
    data = _data(price, lo=lo, hi=hi, stop_gap=0.8, upside=3.2,
                 df=calm_df(price=price, end=LAST_BAR, hi=0.001, lo=0.001))
    card = _wl_card(data)
    assert card["action"] == "ENTER_NOW", (card["action"], card.get("hold_reason"))


# ═════════════════════════ T22: the zone is never a condition ═══════════════════════════
_ZONE_CONDITIONS = (
    "price in entry zone", "price near entry zone", "price is in the entry zone",
    "price is near the entry zone", "price in today's entry zone", "entry zone aligned",
    "price below entry zone", "price is inside the entry zone", "price is below the entry zone",
    "of the entry zone (",
)


def _every_branch():
    """One card per branch of the Watchlist advisor that carries a zone line today."""
    cards = {
        "enter_clean": _wl_card(_data(100.0)),
        "enter_legacy": wa.build_watchlist_recommendation("XYZ", _data(100.0)),
        "held_stretch": _wl_card(_data(108.0)),
        "held_unread": _wl_card(_data(100.0, df=None)),
        "held_trend": _wl_card(_data(100.0), {**_ectx(), "trend_state": HOLD_S}),
        "sector_unknown": wa.build_watchlist_recommendation(
            "XYZ", _data(100.0), portfolio_ctx={"sector_classified": False}),
        "fit_unknown": wa.build_watchlist_recommendation(
            "XYZ", _data(100.0, risk_metrics={"beta": 1.0}),
            portfolio_ctx={"fit_state": _UNKNOWN_FIT}),
        "hard_sector": wa.build_watchlist_recommendation(
            "XYZ", _data(100.0), portfolio_ctx={"sector_weight_pct": 40.0,
                                                "sector_of_ticker": "Technology"}),
        "group_unread": _wl_card(_data(100.0), group_read={"x": 1}),
        "g13_no_target": _wl_card(_data(100.0, targets={})),
        "g13_low_rr": _wl_card(_data(100.0, upside=12.0)),
        "approaching": _wl_card(_data(105.0, lo=90.0, hi=100.0)),
        "wait_entry": _wl_card(_data(130.0, lo=95.0, hi=100.0)),
    }
    return cards


def test_t22_the_fixtures_reach_the_branches_they_name():
    c = _every_branch()
    assert c["enter_clean"]["action"] == "ENTER_NOW" and c["enter_legacy"]["action"] == "ENTER_NOW"
    assert c["held_stretch"]["hold_kind"] == "stretch"
    assert c["held_unread"]["hold_kind"] == "stretch_unread"
    assert c["held_trend"]["hold_kind"] == "trend"
    assert c["sector_unknown"]["suppression_kind"] == "sector_unknown"
    assert c["fit_unknown"]["suppression_kind"] == "fit_unknown"
    assert c["hard_sector"]["suppression_kind"] == "sector"
    assert c["group_unread"]["suppression_kind"] == "group_unread"
    assert c["g13_no_target"]["suppression_kind"] == "rr" and c["g13_no_target"]["rr"] is None
    assert c["g13_low_rr"]["suppression_kind"] == "rr" and c["g13_low_rr"]["rr"] is not None
    assert c["approaching"]["action"] == "NEAR_ENTRY" and c["approaching"]["suppression_kind"] is None
    assert c["wait_entry"]["action"] == "WAIT_ENTRY"


def test_t22_no_branch_states_the_zone_as_a_condition():
    for name, card in _every_branch().items():
        text = " | ".join([card["summary"], card["detail"], *card["conditions_met"]]).lower()
        for phrase in _ZONE_CONDITIONS:
            assert phrase not in text, (name, phrase)


def test_t22_a_clean_enter_now_states_the_decision_and_the_range_not_a_zone_condition():
    card = _wl_card(_data(100.0))
    assert card["summary"].endswith(". Every entry check passes: open the position today.")
    assert card["summary"].startswith("Score 70/100 · R:R 4.0:1")
    assert "Enter within today's range of $96.00–$102.00." in card["detail"]
    # the stretch check ran and cleared: its pass line is a condition met, in the card's own words
    assert any(c.startswith("Price 0.0 ATRs ") and "inside the 3.5 ATR entry limit" in c
               for c in card["conditions_met"]), card["conditions_met"]
    # in the lane or not wired: no stretch line
    lane = _wl_card(_data(108.0), _ectx(grow_lane=True))
    assert not any("ATR entry limit" in c for c in lane["conditions_met"])
    legacy = wa.build_watchlist_recommendation("XYZ", _data(100.0))
    assert not any("ATR entry limit" in c for c in legacy["conditions_met"])


def test_t22_an_enter_now_with_a_check_that_could_not_run_does_not_claim_every_check_passed():
    card = _wl_card(_data(100.0), _ectx(news=None, news_read_failed=True))
    assert card["action"] == "ENTER_NOW"
    assert len(card["entry_unchecked"]) == 1
    assert "Every entry check passes" not in card["summary"]
    assert "1 couldn't run" in card["summary"]
    assert "open the position today" in card["summary"]


def test_t22_a_clean_enter_now_keeps_every_entry_check_passes():
    card = _wl_card(_data(100.0))
    assert card["action"] == "ENTER_NOW" and not card["entry_unchecked"]
    assert card["summary"].endswith(". Every entry check passes: open the position today.")


def test_t22_the_held_card_states_the_hold_not_the_zone():
    card = _wl_card(_data(108.0))
    assert card["summary"].endswith(f". Held today: {card['hold_reason']}.")
    assert card["summary"].startswith("Score 70/100 · R:R 4.0:1")
    assert card["detail"] == (
        "The stock-level setup is a go (score 70/100, Buy). A shared new-entry check holds it "
        f"today: {card['hold_reason']}. It clears when: {card['clears_when']}.")
    assert not any("entry zone" in c.lower() for c in card["conditions_met"])


# ═════════════════════════ T23: one voice, no pullback / chase advice ═══════════════════
_ADVICE = ("pullback", "chase", "limit order", "price alert", "corrects back")


def _no_advice(*texts):
    blob = " | ".join(texts).lower()
    for w in _ADVICE:
        assert w not in blob, (w, blob[:200])


def test_t23_the_grow_thesis_rsi_above_70_states_the_reading_not_advice():
    text = db_._thesis("AAA", {"Trend": "Uptrend", "RSI": 75}, False)
    # `_thesis` capitalises the sentence (lower-casing the rest), so match case-insensitively
    assert "rsi 75 — above 70" in text.lower()
    assert "wait" not in text.lower() and "pullback" not in text.lower()
    # the other bands are unchanged (owner OQ3: bands decide no call)
    assert "ideal entry zone (not overbought)" in db_._thesis("AAA", {"RSI": 50}, False)
    assert "oversold, mean-reversion potential" in db_._thesis("AAA", {"RSI": 30}, False)


@pytest.mark.parametrize("rsi, shown", [(70.3, "70.3"), (75, "75")])
def test_t23_the_rsi_just_above_70_never_prints_as_70_above_70(rsi, shown):
    text = db_._thesis("AAA", {"Trend": "Uptrend", "RSI": rsi}, False).lower()
    assert f"rsi {shown} — above 70" in text


def test_t23_the_user_guide_stretch_paragraph_carries_the_live_constant():
    from stock_analyzer.constants import ENTRY_STRETCH_MAX_ATR
    src = open(_APP_PATH, encoding="utf-8").read()
    i = src.index("Price stretch (since 2026-12-23)")
    assert f"{ENTRY_STRETCH_MAX_ATR:g} ATRs" in src[i:i + 1500]


def test_t23_the_approaching_card_states_not_an_entry_today():
    card = _wl_card(_data(105.0, lo=90.0, hi=100.0))
    assert card["title"] == "XYZ — Not an Entry Today (+5.0% above today's entry zone)"
    assert card["summary"] == (
        "Score 70/100 and a Buy signal, but the price is 5.0% above today's entry zone. "
        "Not an entry today.")
    assert "Price at $105.00 is 5.0% above the entry zone top ($100.00)." in card["detail"]
    assert "re-checks every time you open this page" in card["detail"]
    assert card["conditions_missing"][0] == "Price 5.0% above the entry zone — not an entry today"
    _no_advice(card["title"], card["summary"], card["detail"], *card["conditions_missing"],
               card["institutional_lens"])


def test_t23_the_wait_entry_card_states_not_an_entry_today():
    card = _wl_card(_data(130.0, lo=95.0, hi=100.0))
    assert card["summary"] == (
        "Score 70/100 confirms the thesis is intact, but the price is 30.0% above entry zone. "
        "Not an entry today.")
    assert card["detail"].endswith("Not an entry today; the app re-checks every time you open "
                                   "this page.")
    assert "**" not in card["detail"] and "$" not in card["detail"]
    assert card["institutional_lens"].endswith(
        "The app holds the call until the price is back at the zone.")
    _no_advice(card["summary"], card["detail"], *card["conditions_missing"],
               card["institutional_lens"])


def test_t23_the_low_rr_lens_states_the_hold_not_a_hint():
    _no_advice(wa._G13_LOW_RR_LENS)
    assert wa._G13_LOW_RR_LENS.endswith("The app holds the entry until they do.")

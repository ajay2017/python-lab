"""R4 C6 (docs/plans/r4-sell-cards.md §1 #8 PremortemAttribSilence, #12 Tidy (1)): an
attribution (`risk`) card or a premortem prompt on a name is NOT a sell, so it must not
silence that name's own deterioration Watch, negative-news Watch or critical-news card.
A real sell / a critical-news card still does (the DELL split-brain rule)."""
from datetime import date

import pytest

from stock_analyzer import act_sell_cover, act_trim_fold, broker_qty_check
from stock_analyzer import daily_briefing as db
from stock_analyzer import decision_bucket, risk_off_pool
from stock_analyzer.constants import (
    NEWS_CRITICAL_MAX_TIER, NEWS_CRITICAL_MIN_HEADLINES, NEWS_SENTIMENT_CRITICAL,
    NEWS_SENTIMENT_WARN,
)

# A Review-tier (warning, not critical) headline score, derived so a constants change
# can't silently move these tests between the two news tiers.
_WARN_COMPOUND = (NEWS_SENTIMENT_WARN + NEWS_SENTIMENT_CRITICAL) / 2
from tests.conftest import make_port_df

pytestmark = pytest.mark.fast

TODAY = date(2024, 1, 15)
_TS = 4_000_000_000.0   # a dated item, far inside any window
_WINDOW_START = 1.0


def _port():
    return make_port_df([{"ticker": "XXX", "score": 80.0, "weight": 5.0},
                         {"ticker": "YYY", "score": 80.0, "weight": 5.0}])


def _det_watch(ticker="XXX"):
    return [{"ticker": ticker, "tier": "WATCH", "dd_from_peak_pct": 12.0, "peak": 120.0,
             "trend_ma": 50, "weight_pct": 10.0}]


def _neg_news(ticker="XXX", compound=NEWS_SENTIMENT_CRITICAL - 0.2,
              n=NEWS_CRITICAL_MIN_HEADLINES):
    return [{"ticker": ticker, "title": f"{ticker} bad headline {i}", "compound": compound,
             "tier": NEWS_CRITICAL_MAX_TIER, "ts": _TS + i, "label": "Negative"}
            for i in range(n)]


def _risk_card(ticker="XXX"):
    return {"kind": "risk", "ticker": ticker, "priority": "high"}


def _premortem_card(ticker="XXX"):
    return {"kind": "premortem_triggered", "ticker": ticker, "priority": "high"}


def _review(act, *, det=None, news=None):
    return db._review_list(
        _port(), news or [], [], {}, TODAY, portfolio_value=10000.0,
        act_today=act, deterioration=det,
        news_window_start_ts=_WINDOW_START, news_window_label="Mon Jan 1")


def _watches(items, ticker="XXX", *, news):
    out = []
    for it in items:
        if str(it.get("ticker") or "").upper() != ticker:
            continue
        if news and it.get("watch_kind") == "news":
            out.append(it)
        elif not news and (it.get("action") or {}).get("type") == "DETERIORATION_WATCH":
            out.append(it)
    return out


# -- the attribution / premortem card keeps the name's Watches ----------------------

@pytest.mark.parametrize("card", [_risk_card, _premortem_card])
def test_non_sell_card_keeps_the_deterioration_watch(card):
    items = _review([card()], det=_det_watch())
    assert len(_watches(items, news=False)) == 1


@pytest.mark.parametrize("card", [_risk_card, _premortem_card])
def test_non_sell_card_keeps_the_negative_news_watch(card):
    items = _review([card()], news=_neg_news(n=1, compound=_WARN_COMPOUND))
    assert len(_watches(items, news=True)) == 1


@pytest.mark.parametrize("card", [_risk_card, _premortem_card])
def test_non_sell_card_keeps_the_final_pass_news_watch(card):
    # critical-strength headlines, no critical card in act_today passed here: the news
    # block builds the Watch and the final sweep must not drop it.
    items = _review([card()], news=_neg_news())
    assert len(_watches(items, news=True)) == 1


def test_real_risk_card_from_act_today_keeps_the_watches():
    risk_recs = [{"priority": "HIGH", "type": "sector_concentration", "title": "Sector cap",
                  "recommendation": "trim", "problem": "over cap",
                  "root_tickers": [{"ticker": "XXX"}]}]
    act = db._act_today(_port(), [], risk_recs, [], [], TODAY)
    assert any(a["kind"] == "risk" and a["ticker"] == "XXX" for a in act)
    assert len(_watches(_review(act, det=_det_watch()), news=False)) == 1
    assert len(_watches(_review(act, news=_neg_news(n=1, compound=_WARN_COMPOUND)), news=True)) == 1


# -- the premortem card keeps the critical-news card --------------------------------

def test_premortem_card_keeps_the_critical_news_card():
    trig = [{"ticker": "XXX", "direction": "below", "trigger_price": 90.0,
             "first_breach_date": date(2024, 1, 10), "days_since": 5,
             "current_price": 85.0}]
    act = db._act_today(_port(), [], [], _neg_news(), [], TODAY,
                        premortem_triggers=trig, news_window_start_ts=_WINDOW_START,
                        news_window_label="Mon Jan 1")
    kinds = sorted(a["kind"] for a in act if a["ticker"] == "XXX")
    assert kinds == ["critical_news", "premortem_triggered"]


def test_a_real_exit_still_suppresses_the_critical_news_card():
    port = _port()
    port.loc[port["Ticker"] == "XXX", "Gap to Stop (%)"] = -1.0
    act = db._act_today(port, [], [], _neg_news(), [], TODAY,
                        news_window_start_ts=_WINDOW_START, news_window_label="Mon Jan 1")
    assert sorted(a["kind"] for a in act if a["ticker"] == "XXX") == ["stop_breach"]


# -- no regression: a real sell / critical news still silences the Watches ----------
# `critical_news` stays in the dedup set on purpose (the DELL rule: negative news shows once,
# one card per name). The Review list therefore still has no deterioration Watch beside it;
# since B2 C1 (CriticalNewsHidesDetWatch, owner 2026-12-09) the Watch's state and its TRIM
# escalation ride on the news card's trigger (`det_watch`), asserted below and in
# tests/test_b2_c1_brief_news.py.

@pytest.mark.parametrize("kind", ["sell_signal", "deterioration_trim", "stop_breach",
                                  "deterioration_exit", "critical_news"])
def test_a_sell_or_critical_news_card_still_drops_the_deterioration_watch(kind):
    items = _review([{"kind": kind, "ticker": "XXX", "priority": "high"}], det=_det_watch())
    assert _watches(items, news=False) == []


def test_the_critical_news_act_card_carries_the_hidden_deterioration_watch():
    # B2 C1: the Review Watch stays hidden, but the Act card now says what it hid.
    det = [{"ticker": "XXX", "tier": "WATCH", "dd_from_peak_pct": 12.0, "peak": 120.0,
            "trend_ma": 50, "weight_pct": 10.0, "price": 105.6, "pnl_pct": 4.0,
            "below_ma_count": 1, "rel_strength": -2.5}]
    act = db._act_today(_port(), [], [], _neg_news(), [], TODAY, deterioration=det,
                        news_window_start_ts=_WINDOW_START, news_window_label="Mon Jan 1")
    card = next(a for a in act if a["ticker"] == "XXX" and a["kind"] == "critical_news")
    assert "TRIM" in card["trigger"] and card["det_watch"]["dd_from_peak_pct"] == 12.0
    assert _watches(_review(act, det=det), news=False) == []


@pytest.mark.parametrize("kind", ["sell_signal", "deterioration_trim", "stop_breach",
                                  "deterioration_exit", "critical_news"])
def test_a_sell_or_critical_news_card_still_drops_the_news_watch(kind):
    items = _review([{"kind": kind, "ticker": "XXX", "priority": "high"}],
                    news=_neg_news(n=1, compound=_WARN_COMPOUND))
    assert _watches(items, news=True) == []


def test_a_sell_on_another_name_does_not_drop_this_names_watches():
    act = [{"kind": "sell_signal", "ticker": "YYY", "priority": "high"}]
    assert len(_watches(_review(act, det=_det_watch()), news=False)) == 1
    assert len(_watches(_review(act, news=_neg_news(n=1, compound=_WARN_COMPOUND)), news=True)) == 1


def test_the_non_sell_kinds_are_one_named_set():
    assert db._NON_SELL_ACT_KINDS == frozenset({"risk", "premortem_triggered"})


# -- Tidy (1): the exit-kind canon is one set, however many copies exist ------------

def test_the_three_full_exit_sets_are_equal():
    assert (risk_off_pool._FULL_EXIT_KINDS == broker_qty_check.FULL_EXIT_KINDS
            == act_sell_cover._FULL_EXIT_KINDS
            == frozenset({"stop_breach", "deterioration_exit", "sell_signal_exit"}))


def test_full_exit_plus_partial_reduce_is_the_exit_canon_plus_the_trim():
    assert (frozenset(risk_off_pool._FULL_EXIT_KINDS) | act_trim_fold.PARTIAL_REDUCE_KINDS
            == decision_bucket.EXIT_KINDS | {"deterioration_trim", "sell_signal"})

"""Sell-cards Batch 3 (decision-leak sweep 2026-11-28; docs/plans/sell-cards-batch3.md).

DetExitUnderSell (owner ruling 7: a deterioration EXIT beats a composite Sell on one name,
and the Sell reason rides on it), LadderPeakJournal (a peak on a fallback basis is
disclosed), SplitFlagApp (Home's split detector withholds the Brief's deterioration
signals) and the app.py wiring pins (no test imports app.py).
"""
import pathlib
import re
import sys
from datetime import date, timedelta
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

import stock_analyzer.daily_briefing as db
from stock_analyzer import act_sell_cover
from stock_analyzer import breach_recovery as br
from stock_analyzer import exit_advisor
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import held_news_check
from stock_analyzer import risk_off_pool
from stock_analyzer import sell_card_owner as sco
from stock_analyzer.constants import (
    DETERIORATION_PEAK_FALLBACK_BARS,
    DETERIORATION_TRIM_SUGGESTED_PCT,
)
from stock_analyzer import trim_sizing as _ts
from stock_analyzer.portfolio import WITHHELD_SIGNAL
from tests.conftest import find_item, make_port_df

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
TODAY = date(2026, 11, 27)


def _det(tier, t="AAA", shares=100, basis="entry"):
    return {"tier": tier, "ticker": t, "shares": shares, "dd_from_peak_pct": 22.0,
            "peak": 130.0, "trend_ma": 50, "below_ma_count": 3, "rel_strength": -4.0,
            "trim_floor": 10.0, "exit_floor": 20.0, "pnl_pct": -5.0, "weight_pct": 14.0,
            "price": 100.0, "dollar_risk": 10000.0, "peak_basis": basis}


def _cards(items, t="AAA"):
    return [i for i in items if str(i.get("ticker")).upper() == t
            and i.get("kind") not in ("risk", "premortem_triggered")]


# ── sell_card_owner: pure functions ──────────────────────────────────────────

def test_sell_signal_words_are_the_pre_batch3_list_verbatim():
    assert sco.SELL_SIGNAL_WORDS == ("Sell", "Avoid", "Weak Hold")
    for sig in ("Sell", "Strong Sell", "Avoid", "Weak Hold"):
        assert sco.is_sell_signal(sig)
    for sig in ("Hold", "Buy", "Strong Buy", WITHHELD_SIGNAL, "", None, float("nan")):
        assert not sco.is_sell_signal(sig)


def test_exit_tier_tickers():
    det = [_det("EXIT", "aaa"), _det("TRIM", "BBB"), _det("WATCH", "CCC"), "junk", None]
    assert sco.exit_tier_tickers(det) == frozenset({"AAA"})
    for bad in (None, {}, "x", 3):
        assert sco.exit_tier_tickers(bad) == frozenset()


@pytest.mark.parametrize("breached", [False, True])
@pytest.mark.parametrize("sell", [False, True])
@pytest.mark.parametrize("tier", [None, "WATCH", "TRIM", "EXIT"])
def test_owner_kind_order(breached, sell, tier):
    want = ("stop_breach" if breached else "deterioration_exit" if tier == "EXIT"
            else "sell_signal" if sell else "deterioration_trim" if tier == "TRIM" else None)
    assert sco.owner_kind(breached=breached, sell_signal=sell, det_tier=tier) == want


def test_rider_text_and_unusable_scores():
    r = sco.sell_rider("Strong Sell", 28.4)
    assert r == {"signal": "Strong Sell", "score": 28.4}
    assert sco.rider_text(r) == "The composite signal is also Strong Sell (score 28/100)."
    assert sco.sell_rider("Hold", 28.0) is None and sco.sell_rider(None, 28.0) is None
    for bad in (None, float("nan"), "x"):
        nr = sco.sell_rider("Sell", bad)
        assert nr["score"] is None
        assert sco.rider_text(nr) == "The composite signal is also Sell."
    assert sco.rider_text(None) == "" and sco.rider_text({}) == ""
    # never rounds across a band edge (28.96 is not "29" if that crosses a composite edge)
    assert "/100" in sco.rider_text(sco.sell_rider("Sell", 43.99))


@pytest.mark.parametrize("readable,lots,failed,want", [
    (False, [], False, "journal_unreadable"),
    (False, [{"buy_date": 1}], False, "journal_unreadable"),
    (False, [], True, "journal_unreadable"),
    (True, [], True, "lots_failed"),
    (True, [], False, "no_journal_buy"),
    (True, None, False, "no_journal_buy"),
    (True, [{"buy_date": 1}], False, "entry"),
])
def test_peak_basis(readable, lots, failed, want):
    assert sco.peak_basis(readable, lots, failed=failed) == want


def test_peak_caveat_names_the_fallback_window_and_stays_quiet_otherwise():
    for basis in ("journal_unreadable", "lots_failed", "no_journal_buy"):
        t = sco.peak_caveat(basis, "aaa")
        assert str(DETERIORATION_PEAK_FALLBACK_BARS) in t and "AAA" in t
        assert "which may be from before you bought AAA; the call is made on that peak." in t
        assert "before acting" not in t
        assert "$" not in t and "**" not in t
    assert "The trade journal couldn't be read" in sco.peak_caveat("journal_unreadable", "A")
    assert "no open buy for AAA" in sco.peak_caveat("no_journal_buy", "AAA")
    for quiet in ("entry", None, "", "mystery", 3):
        assert sco.peak_caveat(quiet, "AAA") == ""


# ── the Act Today grid ───────────────────────────────────────────────────────

_SIGNALS = ["Hold", "Sell", "Strong Sell", "Avoid", "Weak Hold", WITHHELD_SIGNAL]


@pytest.mark.parametrize("breach", [False, True])
@pytest.mark.parametrize("sig", _SIGNALS)
@pytest.mark.parametrize("tier", [None, "WATCH", "TRIM", "EXIT"])
def test_one_non_risk_card_per_name_with_the_expected_owner(breach, sig, tier):
    df = make_port_df([{"ticker": "AAA", "signal": sig, "score": 28.0,
                        "gap_to_stop": -1.0 if breach else 5.0}])
    det = [_det(tier)] if tier else []
    items = db._act_today(df, [], [], [], [], TODAY, deterioration=det)
    cards = _cards(items)
    sell = any(w in sig for w in ("Sell", "Avoid", "Weak Hold"))
    want = ("stop_breach" if breach else "deterioration_exit" if tier == "EXIT"
            else "sell_signal" if sell else "deterioration_trim" if tier == "TRIM" else None)
    assert [c["kind"] for c in cards] == ([want] if want else [])
    assert sco.owner_kind(breached=breach, sell_signal=sell, det_tier=tier) == want
    if cards:
        has_rider = (not breach) and tier == "EXIT" and sell
        assert ("sell_also" in cards[0]) == has_rider
        if has_rider:
            assert cards[0]["sell_also"] == {"signal": sig, "score": 28.0}
            assert cards[0]["why"].endswith(sco.rider_text(cards[0]["sell_also"]))
            # re-pinned (SellSignalEitherOr D2 / A4): a full exit is a SELL, said as "Sell all N shares"
            assert cards[0]["action"] == "SELL — Deterioration Exit"
            assert cards[0]["directive"].startswith("Sell all 100 shares of AAA.")
        else:
            assert sco.rider_text({"signal": sig, "score": 28.0}) not in cards[0].get("why", "")


def test_a_sell_only_name_is_one_sized_trim_card(monkeypatch):
    # re-pinned (SellSignalEitherOr): the Sell-only card was "REVIEW — Signal: Sell" / "Reduce or
    # exit"; it is now one sized trim (25% of 10 shares = 2), the why unchanged
    # R2-A A2: the trigger's "before close" now follows the clock; pin an in-session ET time.
    from datetime import datetime
    from stock_analyzer import market_time
    monkeypatch.setattr(market_time, "now_et",
                        lambda: market_time.ET.localize(datetime(2026, 11, 25, 11, 0)))
    df = make_port_df([{"ticker": "AAA", "signal": "Sell", "score": 28.0, "pnl_pct": -6.0,
                        "weight": 9.0}])
    card = find_item(db._act_today(df, [], [], [], [], TODAY), "AAA")
    assert card["kind"] == "sell_signal" and card["action"] == "TRIM — Sell signal"
    # no held_data here, so the date is unconfirmed: the S-U clause rides on the directive
    assert card["directive"].startswith("Trim 2 of 10 shares of AAA: its composite score is in the Sell zone.")
    assert card["why"] == "Composite score 28/100 in the Sell zone. P&L -6.0%, weight 9.0%."
    assert card["trigger"] == ("Sell before close. The rest stays under its held stop: a close "
                               "below it is a full exit at the next open.")
    assert "sell_also" not in card


def test_a_trim_tier_name_with_a_sell_keeps_the_sell_card_and_no_trim_card():
    df = make_port_df([{"ticker": "AAA", "signal": "Sell", "score": 28.0}])
    items = db._act_today(df, [], [], [], [], TODAY, deterioration=[_det("TRIM")])
    assert [c["kind"] for c in _cards(items)] == ["sell_signal"]


def test_two_names_one_sell_one_exit_each_get_their_own_card():
    df = make_port_df([{"ticker": "AAA", "signal": "Sell", "score": 28.0},
                       {"ticker": "BBB", "signal": "Sell", "score": 30.0}])
    items = db._act_today(df, [], [], [], [], TODAY, deterioration=[_det("EXIT", "AAA")])
    assert {i["ticker"]: i["kind"] for i in items} == {
        "AAA": "deterioration_exit", "BBB": "sell_signal"}


def test_the_exit_card_with_a_nan_score_rider_reads_without_a_score():
    df = make_port_df([{"ticker": "AAA", "signal": "Sell", "score": float("nan")}])
    card = find_item(db._act_today(df, [], [], [], [], TODAY, deterioration=[_det("EXIT")]), "AAA")
    assert card["sell_also"] == {"signal": "Sell", "score": None}
    assert card["why"].endswith("The composite signal is also Sell.")


# ── consolidation backstop + display order (U7) ──────────────────────────────

def _it(kind, t="AAA", pri="high", **kw):
    return {"priority": pri, "icon": "x", "ticker": t, "kind": kind, "action": kind,
            "directive": "d", "why": "w", "trigger": "t", "weight": 5.0, "pnl_pct": 0.0, **kw}


@pytest.mark.parametrize("order", [("sell_signal", "deterioration_exit"),
                                   ("deterioration_exit", "sell_signal")])
def test_consolidation_collapses_sell_plus_exit_to_the_exit(order):
    df = make_port_df([{"ticker": "AAA"}])
    out = db._consolidate_act_today([_it(k) for k in order], df)
    assert [i["kind"] for i in out] == ["deterioration_exit"]


def test_consolidation_a_critical_stop_breach_still_wins_and_news_never_beats_an_exit():
    df = make_port_df([{"ticker": "AAA"}])
    out = db._consolidate_act_today(
        [_it("deterioration_exit"), _it("sell_signal"), _it("stop_breach", pri="critical")], df)
    assert [i["kind"] for i in out] == ["stop_breach"]
    out2 = db._consolidate_act_today([_it("critical_news"), _it("deterioration_exit")], df)
    assert [i["kind"] for i in out2] == ["deterioration_exit"]
    out3 = db._consolidate_act_today([_it("deterioration_trim"), _it("sell_signal")], df)
    assert [i["kind"] for i in out3] == ["sell_signal"]


def test_an_exit_card_ranks_above_a_bare_sell_card_whatever_the_weights():
    df = make_port_df([{"ticker": "AAA", "weight": 5.0}, {"ticker": "BBB", "weight": 30.0}])
    out = db._consolidate_act_today(
        [_it("sell_signal", "BBB"), _it("deterioration_exit", "AAA")], df)
    assert [i["ticker"] for i in out] == ["AAA", "BBB"]
    assert db._KIND_RANK["deterioration_exit"] < db._KIND_RANK["sell_signal"] < \
        db._KIND_RANK["deterioration_trim"]
    assert "deterioration_exit" in db._MECHANICAL_KINDS


# ── the one full-exit rule: _review_list, sell cover, risk-off pool ───────────

_N_ACT = _ts.fraction_trim_shares(100, DETERIORATION_TRIM_SUGGESTED_PCT)
_SIZED = ("TRIM_AND_TIGHTEN", "TRIM_TO_TARGET")


def _book(w=14.0, score=28.0, signal="Sell", gap=None):
    rows = [{"ticker": "AAA", "weight": w, "score": score, "signal": signal, "price": 100.0,
             "shares": 100, "gap_to_stop": gap}]
    rows += [{"ticker": f"F{i}", "weight": 2.0} for i in range(14)]
    return make_port_df(rows), 100 * 100.0 / (w / 100.0)


def _sized(items):
    return [i for i in items if i.get("ticker") == "AAA"
            and (i.get("action") or {}).get("type") in _SIZED]


def _held():
    return {"AAA": {"earnings": (TODAY + timedelta(days=3)).isoformat()}}


def test_sell_plus_exit_review_trims_are_dropped_and_the_exit_card_carries_no_min_trim():
    df, pv = _book()
    det = [_det("EXIT")]
    bare = db._review_list(df, [], [], _held(), TODAY, portfolio_value=pv, act_today=[])
    assert _sized(bare), "premise: with no Act card the Review lane would trim AAA"
    act = db._act_today(df, [], [], [], [], TODAY, deterioration=det)
    rev = db._review_list(df, [], [], _held(), TODAY, portfolio_value=pv, act_today=act,
                          deterioration=det)
    exit_card = find_item(act, "AAA")
    assert exit_card["kind"] == "deterioration_exit" and "min_trim" not in exit_card
    assert _sized(rev) == []


def test_review_full_exit_names_come_from_the_one_rule_even_without_an_act_card():
    # an EXIT payload with no Act card (e.g. a hand-built act list) still reads as a full exit
    df, pv = _book(signal="Hold")
    rev = db._review_list(df, [], [], _held(), TODAY, portfolio_value=pv, act_today=[],
                          deterioration=[_det("EXIT")])
    assert _sized(rev) == []
    assert risk_off_pool.full_exit_names([], [_det("EXIT")]) == frozenset({"AAA"})


def _old_kind_based_full_exits(act):
    """The pre-Batch-3 `_review_list` rule: Act card kinds only."""
    return frozenset(str(a.get("ticker", "")).upper() for a in act
                     if a.get("kind") in ("stop_breach", "deterioration_exit"))


def test_a_stop_breach_only_name_review_output_is_unchanged():
    df, pv = _book(signal="Hold", gap=-1.0)
    act = db._act_today(df, [], [], [], [], TODAY)
    assert find_item(act, "AAA")["kind"] == "stop_breach"
    # the one rule equals the old kind-based set for a stop-only name, whatever the payload
    for det in (None, [], [_det("TRIM")], [_det("WATCH")]):
        assert risk_off_pool.full_exit_names(act, det) == _old_kind_based_full_exits(act)             == frozenset({"AAA"})
    a = db._review_list(df, [], [], _held(), TODAY, portfolio_value=pv, act_today=act)
    b = db._review_list(df, [], [], _held(), TODAY, portfolio_value=pv, act_today=act,
                        deterioration=[])
    assert a == b and _sized(a) == []


def test_an_exit_only_name_full_exit_set_matches_the_old_rule_and_review_is_unchanged():
    df, pv = _book(signal="Hold")
    det = [_det("EXIT")]
    act = db._act_today(df, [], [], [], [], TODAY, deterioration=det)
    assert find_item(act, "AAA")["kind"] == "deterioration_exit"
    assert risk_off_pool.full_exit_names(act, det) == _old_kind_based_full_exits(act)         == frozenset({"AAA"})
    with_det = db._review_list(df, [], [], _held(), TODAY, portfolio_value=pv, act_today=act,
                               deterioration=det)
    without = db._review_list(df, [], [], _held(), TODAY, portfolio_value=pv, act_today=act)
    assert with_det == without and _sized(with_det) == []


def test_sell_plus_trim_keeps_the_sell_card_and_the_floor_fold():
    df, pv = _book()
    det = [_det("TRIM")]
    act = db._act_today(df, [], [], [], [], TODAY, deterioration=det)
    assert [c["kind"] for c in _cards(act)] == ["sell_signal"]
    rev = db._review_list(df, [], [], _held(), TODAY, portfolio_value=pv, act_today=act,
                          deterioration=det)
    cover = act_sell_cover.item_covers(find_item(act, "AAA"))["AAA"]
    assert cover["exit"] is False and cover["shares"] is not None and cover["shares"] >= _N_ACT
    assert _sized(rev) == []


def test_sell_cover_reads_the_exit_card_as_a_full_exit():
    df, _pv = _book()
    act = db._act_today(df, [], [], [], [], TODAY, deterioration=[_det("EXIT")])
    assert act_sell_cover.sell_cover_summary(act, [])["AAA"] == {"exit": True, "shares": None}
    assert risk_off_pool.full_exit_names(act, [_det("EXIT")]) == frozenset({"AAA"})


def test_breach_alternate_pass_restores_the_exit_card_with_the_rider():
    df, pv = _book(gap=-1.0)
    det = [_det("EXIT")]
    act = db._act_today(df, [], [], [], [], TODAY, deterioration=det)
    assert [c["kind"] for c in _cards(act)] == ["stop_breach"]
    nw = held_news_check.news_window_start(TODAY)
    alts = db._breach_alternate_pass(
        df, [], [], [], [], _held(), TODAY, pv, act, det, None,
        nw.timestamp(), held_news_check.window_label(nw))
    alt_act = alts["AAA"]["act"]
    assert [c["kind"] for c in _cards(alt_act)] == ["deterioration_exit"]
    assert alt_act[0]["why"].endswith("The composite signal is also Sell (score 28/100).")
    assert br.breach_tickers(act) == {"AAA"}


# ── app / email parity ───────────────────────────────────────────────────────

def _email(det, row_extra=None):
    row = {"Ticker": "AAA", "Gap to Stop (%)": 5.0, "Price": 100.0, "Shares": 100,
           "Stop": 90.0, "Weight (%)": 14.0, "P&L (%)": -5.0, "Score": 28.0, "Signal": "Sell",
           **(row_extra or {})}
    ctx = {"ok": True, "errors": [], "port_df": pd.DataFrame([row]), "held_data": {},
           "fragility": None, "spy_6mo": None, "spy_1y": None, "vix": None}
    with patch("stock_analyzer.headless_alert_engine.deterioration_signals", return_value=det), \
         patch("stock_analyzer.exit_advisor.assess_risk_off_derisk", return_value=[]):
        return hae.compute_protective_alerts(date(2026, 11, 27), ctx=ctx)


def test_email_and_app_agree_on_the_exit_ticker_and_the_rider_string():
    det = [_det("EXIT")]
    df = make_port_df([{"ticker": "AAA", "signal": "Sell", "score": 28.0}])
    card = find_item(db._act_today(df, [], [], [], [], TODAY, deterioration=det), "AAA")
    alert = next(a for a in _email(det)["alerts"] if a["kind"] == "deterioration_exit")
    rider = sco.rider_text(card["sell_also"])
    assert alert["ticker"] == card["ticker"] and rider and rider in alert["why"]
    assert rider in card["why"]


def test_email_exit_without_a_sell_has_no_rider_and_a_hold_name_neither():
    det = [_det("EXIT")]
    alert = next(a for a in _email(det, {"Signal": "Hold"})["alerts"]
                 if a["kind"] == "deterioration_exit")
    assert "composite signal is also" not in alert["why"]


def test_email_exit_carries_the_peak_caveat_only_on_a_fallback_basis():
    on = next(a for a in _email([_det("EXIT", basis="journal_unreadable")])["alerts"])
    assert str(DETERIORATION_PEAK_FALLBACK_BARS) in on["why"]
    assert "couldn't be read" in on["why"]
    for basis in ("entry", None):
        off = next(a for a in _email([_det("EXIT", basis=basis)])["alerts"])
        assert str(DETERIORATION_PEAK_FALLBACK_BARS) not in off["why"]


# ── LadderPeakJournal ────────────────────────────────────────────────────────

@pytest.mark.parametrize("tier", ["EXIT", "TRIM"])
def test_act_cards_carry_the_peak_caveat_on_a_fallback_basis_only(tier):
    df = make_port_df([{"ticker": "AAA", "signal": "Hold"}])
    on = find_item(db._act_today(df, [], [], [], [], TODAY,
                                 deterioration=[_det(tier, basis="journal_unreadable")]), "AAA")
    assert sco.peak_caveat("journal_unreadable", "AAA") in on["why"]
    for basis in ("entry", None):
        off = find_item(db._act_today(df, [], [], [], [], TODAY,
                                      deterioration=[_det(tier, basis=basis)]), "AAA")
        assert str(DETERIORATION_PEAK_FALLBACK_BARS) not in off["why"]


def test_the_watch_review_card_carries_the_peak_caveat():
    df, pv = _book(signal="Hold")
    rev = db._review_list(df, [], [], {}, TODAY, portfolio_value=pv, act_today=[],
                          deterioration=[_det("WATCH", basis="no_journal_buy")])
    watch = next(i for i in rev if (i.get("action") or {}).get("type") == "DETERIORATION_WATCH")
    assert sco.peak_caveat("no_journal_buy", "AAA") in watch["why"]
    rev2 = db._review_list(df, [], [], {}, TODAY, portfolio_value=pv, act_today=[],
                           deterioration=[_det("WATCH")])
    watch2 = next(i for i in rev2 if (i.get("action") or {}).get("type") == "DETERIORATION_WATCH")
    assert str(DETERIORATION_PEAK_FALLBACK_BARS) not in watch2["why"]


def test_deterioration_signals_copies_the_peak_basis_onto_the_payload():
    df = make_port_df([{"ticker": "AAA"}])
    held = {"AAA": {"df": None, "peak_basis": "lots_failed"}}
    with patch.object(exit_advisor, "assess_holding", side_effect=lambda t, *a, **k: {"ticker": t, "tier": "TRIM"}):
        out = db.deterioration_signals(df, held, None)
        assert out[0]["peak_basis"] == "lots_failed"
        assert db.deterioration_signals(df, {}, None)[0]["peak_basis"] is None


def _ctx_for(trades, lots=None, lots_raise=False):
    def _lots(*_a, **_k):
        if lots_raise:
            raise RuntimeError("lots broke")
        return lots if lots is not None else []
    with patch.object(hae.db, "has_db", return_value=True), \
         patch.object(hae.db, "load_holdings_or_none", return_value=pd.DataFrame({"Ticker": ["AAA"]})), \
         patch.object(hae.db, "load_trades_or_none", return_value=trades), \
         patch.object(hae.db, "load_manual_stops_or_none", return_value={}), \
         patch.object(hae.db, "load_held_stop_floors_or_none", return_value={}), \
         patch.object(hae.db, "load_held_stop_carry_or_none", return_value={}), \
         patch.object(hae, "fetch_risk_free_rate", return_value=0.045), \
         patch.object(hae, "fetch_spy", return_value=pd.DataFrame({"Close": [1.0, 2.0]})), \
         patch.object(hae, "_vix_read", return_value=(16.0, None)), \
         patch.object(hae, "load_bundle", return_value={"financials": {}}), \
         patch.object(hae, "_build_open_lots", side_effect=_lots), \
         patch.object(hae.exit_advisor, "material_add_window_days", return_value=None), \
         patch.object(hae._held_stop_wiring, "build_held_stops", return_value={}), \
         patch.object(hae, "build_portfolio_df",
                      return_value=pd.DataFrame({"Ticker": ["AAA"], "Weight (%)": [10.0]})), \
         patch.object(hae, "compute_portfolio_risk_metrics", return_value={"beta": 1.1}), \
         patch.object(hae, "run_scenario", return_value={"port_impact_pct": -5.0}), \
         patch.object(hae, "assess_fragility", return_value={"severity": "elevated"}):
        return hae._build_context(TODAY)["held_data"]["AAA"]


_GOOD = pd.DataFrame({"ticker": ["AAA"]})


def test_headless_context_stamps_the_peak_basis_from_the_strict_journal_read():
    assert _ctx_for(None)["peak_basis"] == "journal_unreadable"
    assert _ctx_for(_GOOD, lots=[])["peak_basis"] == "no_journal_buy"
    assert _ctx_for(_GOOD, lots=[{"days_held": 4, "buy_date": TODAY, "shares": 5}])["peak_basis"] == "entry"
    b = _ctx_for(_GOOD, lots_raise=True)
    assert b["peak_basis"] == "lots_failed" and b["peak_since"] is None


def test_a_buy_day_name_with_a_readable_journal_is_entry_basis_and_not_a_fabricated_exit():
    """2026-09-11 ON: a brand-new position measured against a pre-entry high manufactured a
    drawdown. With a readable journal the peak is anchored to the buy (no signal at all today);
    only a fallback basis can produce the old reading, and then the card says so."""
    idx = pd.bdate_range(end="2026-11-27", periods=120)
    close = pd.Series(np.concatenate([np.linspace(100, 60, 119), [50.0]]), index=idx)
    frame = pd.DataFrame({"Close": close, "High": close, "Low": close, "Open": close, "Volume": 1})
    frame["SMA_50"] = close.rolling(50).mean()
    lots = [{"days_held": 0, "buy_date": date(2026, 11, 30), "shares": 10.0}]
    kw = dict(price=50.0, atr=2.0, avg_cost=50.0, shares=10.0, pnl_pct=0.0, weight_pct=5.0,
              age_days=0, peak_window_days=None)
    assert sco.peak_basis(True, lots) == "entry"
    assert exit_advisor.assess_holding("ON", frame, frame, peak_since=exit_advisor.peak_since_date(lots), **kw) is None
    fallback = exit_advisor.assess_holding("ON", frame, frame, peak_since=None, **{**kw, "age_days": None})
    assert fallback["tier"] == "EXIT" and fallback["dd_from_peak_pct"] > 30.0
    assert sco.peak_caveat(sco.peak_basis(False, []), "ON")


# ── SplitFlagApp ─────────────────────────────────────────────────────────────

def _scene_kwargs(df, pv):
    return dict(port_df=df, alert_list=[], risk_recs=[], news_items=[], macro_events=[],
                held_data={}, scanner_results=None, portfolio_value=pv, today=TODAY,
                market_context={"tone": "bull"})


def _split_book():
    rows = [{"ticker": "AAA", "weight": 14.0, "signal": "Sell", "score": 28.0},
            {"ticker": "BBB", "weight": 14.0, "signal": "Hold", "score": 60.0}]
    rows += [{"ticker": f"F{i}", "weight": 5.0, "sector": "Energy"} for i in range(8)]
    return make_port_df(rows), 100000.0


def _fake_assess(ticker, *_a, **_k):
    return _det("EXIT", ticker.upper())


def test_split_flagged_name_has_no_deterioration_card_but_its_sell_stays():
    df, pv = _split_book()
    with patch.object(exit_advisor, "assess_holding", side_effect=_fake_assess):
        flagged = db.build_daily_briefing(**_scene_kwargs(df, pv), split_flagged={"aaa"})
        plain = db.build_daily_briefing(**_scene_kwargs(df, pv))
    by_kind = {(i["ticker"], i["kind"]) for i in flagged["act_today"] if i.get("ticker")}
    assert ("AAA", "deterioration_exit") not in by_kind
    assert ("AAA", "sell_signal") in by_kind                  # a Sell on a split name still shows
    assert ("BBB", "deterioration_exit") in by_kind
    assert flagged["split_withheld"] == ["AAA"]
    # the unflagged build: AAA's Sell + EXIT collapses to the EXIT card, split_withheld empty
    assert ("AAA", "deterioration_exit") in {(i["ticker"], i["kind"]) for i in plain["act_today"]
                                             if i.get("ticker")}
    assert plain["split_withheld"] == []


def test_split_flagged_none_is_byte_identical_and_a_name_not_held_is_not_listed():
    df, pv = _split_book()
    with patch.object(exit_advisor, "assess_holding", side_effect=_fake_assess):
        a = db.build_daily_briefing(**_scene_kwargs(df, pv))
        b = db.build_daily_briefing(**_scene_kwargs(df, pv), split_flagged=None)
        c = db.build_daily_briefing(**_scene_kwargs(df, pv), split_flagged=set())
        d = db.build_daily_briefing(**_scene_kwargs(df, pv), split_flagged={"ZZZ"})
    assert a["act_today"] == b["act_today"] == c["act_today"]
    assert a["review_list"] == b["review_list"] == c["review_list"]
    assert a["split_withheld"] == b["split_withheld"] == c["split_withheld"] == []
    assert d["split_withheld"] == []


def test_the_default_call_shape_of_deterioration_signals_is_kept_when_nothing_is_flagged():
    df, pv = _split_book()
    seen = []

    def spy(port_df, held_data, spy_df=None, **kw):
        seen.append(kw)
        return []
    with patch.object(db, "deterioration_signals", side_effect=spy):
        db.build_daily_briefing(**_scene_kwargs(df, pv))
        db.build_daily_briefing(**_scene_kwargs(df, pv), split_flagged={"AAA"})
    assert seen == [{}, {"split_flagged": {"AAA"}}]


# ── app.py wiring pins (render-only; no test imports app.py) ─────────────────

_APP = (ROOT / "app.py").read_text(encoding="utf-8")


def test_app_passes_the_split_set_to_both_brief_builds_the_annotation_and_the_challenge():
    assert _APP.count("split_flagged   = _split_flagged_names") == 2
    assert _APP.count("split_flagged=_split_flagged_names") == 2
    assert "_pending_splits if isinstance(_pending_splits, list) else []" in _APP


def test_app_synth_signature_carries_the_split_set_and_the_schema_version_moved():
    seg = _APP[_APP.index("_synth_sig = ("):_APP.index("_synth_cache = st.session_state.get(\"_home_synth_cache\")")]
    assert "tuple(sorted(_split_flagged_names))" in seg and "_SYNTH_SCHEMA_VER" in seg
    m = re.search(r"_SYNTH_SCHEMA_VER = (\d+)  # bumped: .*?; was 47: a deterioration EXIT outranks", _APP)
    assert m and int(m.group(1)) >= 47


def test_app_stamps_the_peak_basis_beside_the_peak_since():
    assert _APP.count('bundle["peak_basis"]') >= 2
    assert "sell_card_owner.peak_basis(_hd_trades is not None, _lots)" in _APP


def test_app_broker_line_reads_the_published_verdict_once_and_never_rediffs():
    assert "_bq_map = broker_qty_check.ticker_map(" in _APP
    assert '_get_or_offline(st.session_state, "_broker_drift_cache")' in _APP
    assert re.search(r'\.get\("_broker_drift_cache"\) or ', _APP) is None
    seg = _APP[_APP.index("def _render_act_card("):_APP.index("def _render_defensive_card(")]
    assert "diff_position_map" not in seg and "diff_positions" not in seg
    assert "broker_qty_check.card_line(" in seg and "_safe_html(_bq_line)" in seg
    assert "if in_act and _db_ticker:" in seg
    assert "a raising line must never drop the card" in seg
    assert "fmt=_bq_fmt" in seg
    # share counts go through the Hide-values masker
    assert "return _m(_trim_sizing.fmt_shares(_n))" in _APP


def test_app_act_header_names_split_withheld_and_unprotected_positions_without_a_card():
    assert 'split_withheld_message(_sw_names)' in _APP
    assert "broker_qty_check.unprotected_lines(_bq_map, fmt=_bq_fmt)" in _APP


def test_the_new_modules_are_gate_files():
    sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    for m in ("sell_card_owner", "broker_qty_check"):
        assert f"stock_analyzer/{m}.py" in p._GATE_FILES


def test_app_replaces_the_green_set_box_when_only_robinhood_only_positions_remain():
    seg = _APP[_APP.index("elif not _active_act_bucket and _ro_unchk_on:"):
               _APP.index("_n_aware = len(_aware_bucket) + len(_resolved_breaches)")]
    assert "elif not _active_act_bucket and broker_qty_check.no_trade_note(_bq_map):" in seg
    assert "st.info(broker_qty_check.no_trade_note(_bq_map))" in seg
    # the elif sits before the green "Nothing to act on" branch, and the Act count is untouched
    assert seg.index("no_trade_note") < seg.index("elif not _active_act_bucket:")
    assert "len(_active_act_bucket)" not in seg


def test_app_act_header_is_never_the_green_set_header_beside_robinhood_only_positions():
    _start = _APP.index("_ro_unchk_on = _sc_short is not None")
    seg = _APP[_start:_APP.index("_safe_html(_act_label)}</span>", _start)]
    i_off = seg.index("if _db_offline:")
    i_act = seg.index("elif _active_act_bucket:")
    i_ro = seg.index("elif _ro_unchk_on:")
    i_bq = seg.index("elif broker_qty_check.no_trade_header(_bq_map):")
    i_green = seg.index('_act_label  = "✅ Act Today — you\'re set"')
    # precedence: offline > an Act item > risk-off unchecked > Robinhood-only > green
    assert i_off < i_act < i_ro < i_bq < i_green
    assert "_act_label  = broker_qty_check.no_trade_header(_bq_map)" in seg
    assert "len(_active_act_bucket)" in seg and seg.count("len(_active_act_bucket)") == 1   # count unchanged

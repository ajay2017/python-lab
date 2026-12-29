"""ConcTrimSkippedUnderDemotedBreach (sell batch C0, c:/tmp/lane_c/sell/spec.md section 2.3).

The row: a name above the 18% single-name trim trigger that ALSO has a definite stop breach
is skipped by the Brief's concentration section (section 2b skips `_full_exit_tickers`). When
the live price recovers, `act_today_view` demotes the breach to `resolved`. If nothing then
restored the >18% trim, Act Today would sell nothing on the name and the single-name card
would read the fail-closed "mismatch" ("a trim is due but Act Today has none").

This test drives the real pipeline (`build_daily_briefing` -> `act_today_view` ->
`act_sell_cover.view_sell_cover` -> `single_name_decision.decide`) to show that the
BriefBreachRestore alternate pass (`daily_briefing._breach_alternate_pass`,
`breach_recovery.alternates_for` / `augment`) restores the concentration trim on a recovery.
Every threshold is read from `constants.py`."""
from datetime import date

import pandas as pd
import pytest

import stock_analyzer.daily_briefing as db
from stock_analyzer import act_sell_cover, breach_recovery, concentration_trim, conditional_exit
from stock_analyzer import decision_bucket as dbk
from stock_analyzer import single_name_decision as snd
from stock_analyzer.act_today_view import act_today_view
from stock_analyzer.constants import (
    APPROACHING_STOP_GAP_PCT,
    SINGLE_NAME_CEILING,
    SINGLE_NAME_TRIM_TRIGGER,
    STOP_RECOVERY_MARGIN_PCT,
)

pytestmark = pytest.mark.fast

_TODAY = date(2026, 10, 26)                       # a Monday, no earnings in the book
_PRICE = 50.0
_SHARES = 100
_W = SINGLE_NAME_TRIM_TRIGGER + 2.0               # above the trigger: a trim is due
_BREACHED = -1.0                                  # price below the stop at build time
_RECOVERED = APPROACHING_STOP_GAP_PCT + 12.0      # well clear of the stop and the approach band
_N_POSITIONS = 8


def _row(t, w, *, gap=_RECOVERED, sector="Tech"):
    return {"Ticker": t, "Sector": sector, "Weight (%)": w, "Score": 70.0,
            "Score Available": True, "P&L (%)": 0.0, "Price": _PRICE, "Shares": _SHARES,
            "Stop": _PRICE * 0.9, "Gap to Stop (%)": gap, "Stop Type": "ATR Stop",
            "Signal": "Hold", "Market Value": _SHARES * _PRICE}


def _build(monkeypatch, gap):
    rows = [_row("AAA", _W, gap=gap), _row("BBB", 10.0)]
    rows += [_row(f"F{i}", 5.0, sector="Energy") for i in range(_N_POSITIONS - 2)]
    pv = _SHARES * _PRICE / (_W / 100.0)
    monkeypatch.setattr("stock_analyzer.macro_calendar.affected_sectors", lambda _c: set())
    monkeypatch.setattr(db, "deterioration_signals", lambda *a, **k: [])
    return db.build_daily_briefing(
        port_df=pd.DataFrame(rows), alert_list=[], risk_recs=[], news_items=[],
        macro_events=[], held_data={}, scanner_results=None, portfolio_value=pv,
        today=_TODAY, market_context={"tone": "bull"})


def _conc(items, t="AAA"):
    # Act cards carry `action` as display text; Review cards carry the action dict.
    return [i for i in items
            if isinstance(i, dict) and dbk._ticker(i) == t
            and isinstance(i.get("action"), dict)
            and i["action"].get("reason_key") == concentration_trim.REASON_KEY]


def _view(brief, gap):
    pe = pd.DataFrame({"Ticker": ["AAA"], "Stop": [_PRICE * 0.9], "Gap to Stop (%)": [gap]})
    return act_today_view(brief, False, pe, {}, STOP_RECOVERY_MARGIN_PCT)


def _decide(view):
    return snd.decide("AAA", _W, _SHARES, act_sell_cover.view_sell_cover(view),
                      earnings_days=None, n_positions=_N_POSITIONS)


def test_control_an_unbreached_build_trims_the_name(monkeypatch):
    # The scene really fires the >18% trim when there is no breach.
    brief = _build(monkeypatch, _RECOVERED)
    trims = _conc(brief["review_list"])
    assert len(trims) == 1
    want = concentration_trim.decide(_W, _SHARES, None)
    assert want["state"] == "trim" and want["trim_shares"] >= 1
    assert trims[0]["action"]["type"] == "TRIM_TO_TARGET"
    assert trims[0]["action"]["trim_shares"] == want["trim_shares"]
    assert trims[0]["action"]["target_weight"] == SINGLE_NAME_CEILING


def test_the_breach_is_definite_and_the_main_lists_skip_the_trim(monkeypatch):
    # The row's precondition: a DEFINITE breach (a conditional one never excludes the name,
    # risk_off_pool.full_exit_names), so section 2b skips AAA's trim in the main lists.
    brief = _build(monkeypatch, _BREACHED)
    assert conditional_exit.definite_breach_tickers(brief["act_today"]) == {"AAA"}
    assert [i["kind"] for i in brief["act_today"] if i.get("ticker") == "AAA"] == ["stop_breach"]
    assert _conc(brief["review_list"]) == []


def test_the_alternate_pass_holds_the_concentration_trim(monkeypatch):
    brief = _build(monkeypatch, _BREACHED)
    alt = brief[breach_recovery.ALTERNATES_KEY]["AAA"]
    trims = _conc(alt["review"])
    assert len(trims) == 1
    assert trims[0]["action"]["type"] == "TRIM_TO_TARGET"
    assert trims[0]["action"]["trim_shares"] == concentration_trim.decide(_W, _SHARES, None)["trim_shares"]
    assert not trims[0]["action"].get("trim_ticker")


def test_a_recovered_breach_restores_the_trim_and_the_card_decides(monkeypatch):
    brief = _build(monkeypatch, _BREACHED)
    v = _view(brief, _RECOVERED)
    assert any(i.get("kind") == "stop_breach" and i.get("ticker") == "AAA"
               for i in v.get("resolved") or [])
    assert not [i for i in v["active"] if i.get("kind") == "stop_breach"]
    restored = _conc(v["active"])
    assert len(restored) == 1
    assert restored[0]["action"]["trim_shares"] == concentration_trim.decide(_W, _SHARES, None)["trim_shares"]
    d = _decide(v)
    assert d["state"] == snd.STATE_ACT_SELLS, d
    assert d["reason"] == "sale"
    assert d["text"] != snd.ERROR_TEXT
    assert "No single-name decision" not in d["text"]


def test_a_breach_that_still_stands_is_the_exit(monkeypatch):
    # No recovery: the stop sale stays the one sale of AAA, and the card says so.
    brief = _build(monkeypatch, _BREACHED)
    v = _view(brief, _BREACHED)
    assert any(i.get("kind") == "stop_breach" and i.get("ticker") == "AAA" for i in v["active"])
    assert _conc(v["active"]) == []
    d = _decide(v)
    assert d["state"] == snd.STATE_ACT_SELLS and d["reason"] == "exit", d

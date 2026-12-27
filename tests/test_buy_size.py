"""Batch 1e C2 (docs/plans/rr-leg-and-room.md, owner Q5 = B): 🏠 Research a Stock sizes a
not-held Buy the way 📈 Analysis does, and says "Buy today" only when that size is at least
one share.

`buy_size.ask_for` is the Analysis ask block, moved (Analysis and Research both call it);
`buy_size.research_gate` turns the ask plus `budget_view.plan_downstream`'s plan into None
("Buy today" stands) or a "Not a buy today" / "No decision" view. Every room test runs the
REAL `plan_downstream` over a REAL Home cache (`budget_view.postpass`), never a hand-built
result. The parity property at the bottom: for a not-held Buy, `research_view` says
"Buy today" iff the plan gives that ticker at least one share. app.py is never imported by a
test, so its wiring is pinned from its source text.
"""
import datetime
import pathlib

import pandas as pd
import pytest

from stock_analyzer import budget_view as bv
from stock_analyzer import buy_size as bs
from stock_analyzer import hold_reasons as hr
from stock_analyzer import risk
from stock_analyzer.constants import (
    NET_CAPITAL_POSITION_CAP_PCT, RISK_PCT_PER_TRADE, SINGLE_NAME_CEILING,
)
from tests.test_buy_decision import TICKER, _decide, _rv

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP = _ROOT / "app.py"
TODAY = datetime.date(2026, 10, 16)
YESTERDAY = datetime.date(2026, 10, 15)
NOW = datetime.datetime(2026, 10, 16, 15, 0, tzinfo=datetime.timezone.utc)  # 11:00 ET
EPOCH = 4
_COLS = ["traded_at", "action", "ticker", "shares", "price"]
NO_TRADES = pd.DataFrame(columns=_COLS)
# net capital 10,000 -> the budget is 40% = 4,000, i.e. 40 shares at $100.
INPUTS = {"gross_book": 14000.0, "net_capital": 10000.0, "basis_state": "levered",
          "cash_balance": -4000.0, "cash_as_of": "2026-10-16T13:45:00+00:00"}
HOT = {"gross_book": 40000.0, "net_capital": 10000.0, "basis_state": "levered",
       "cash_balance": -30000.0, "cash_as_of": "2026-10-16T13:45:00+00:00"}
NEGATIVE = {"gross_book": 14000.0, "net_capital": -100.0, "basis_state": "levered",
            "cash_balance": -14100.0, "cash_as_of": "2026-10-16T13:45:00+00:00"}
PV, NC = 14000.0, 10000.0
BADGE_NO = "Not a buy today"
UNCHECKED = "No decision — today's new-position budget couldn't be checked"


# ───────────────────────────── fixtures ─────────────────────────────────────────────
def _ps(shares=24, price=100.0):
    """A `risk.position_sizing`-shaped dict."""
    return {"shares": shares, "risk_budget": 100.0, "actual_risk": shares * 4.0,
            "risk_per_share": 4.0, "total_cost": round(shares * price, 2),
            "portfolio_pct": round(shares * price / PV * 100, 1),
            "risk_pct_actual": round(shares * 4.0 / PV * 100, 2),
            "ceiling_pct": 15.0, "ceiling_capped": False,
            "uncapped_shares": shares, "uncapped_pct": 17.1,
            "capital_capped": False, "capital_pct": float(shares)}


def _cache(picks=(), inputs=INPUTS, day=TODAY, allocs=None):
    """A REAL Home cache: `postpass` over a brief whose Grow Today picks are
    `[(ticker, composite, shares)]`, each priced 100."""
    pk = [{"ticker": t, "composite_score": c, "score": 70.0, "price": 100.0, "sector": "Tech",
           "sizing": {**_ps(sh), "port_pct": 17.1}} for t, c, sh in picks]
    brief = {"grow_today": {"tone": "bull", "new_picks": pk, "add_positions": [],
                            "overflow_picks": []}}
    return bv.postpass(brief, inputs, NO_TRADES, {} if allocs is None else allocs,
                       day, NOW)["cache"]


def _ask_out(shares=1, price=100.0, reason=None, ps="auto"):
    """What `ask_for` returns for a not-held Buy with the given F-255 size."""
    if ps == "auto":
        ps = _ps(shares, price) if shares else None
    return {"held": False, "ps": ps, "size_res": None, "no_size_reason": reason,
            "ask": {"ticker": TICKER, "composite": 77.0, "price": price, "ps": ps}}


def _size(ask=None, *, cache=None, inputs=INPUTS, allocs=None, trades=NO_TRADES,
          wl_cache=None, plan="run", pv=PV, nc=NC):
    """`research_gate`'s `size`: the REAL plan over the REAL cache, as app.py builds it."""
    ask = _ask_out() if ask is None else ask
    if plan == "run":
        plan = bv.plan_downstream(inputs, trades, {} if allocs is None else allocs, cache,
                                  TODAY, NOW, [ask["ask"]], mirror_gt=True, independent=True,
                                  need_wl=True, wl_cache=wl_cache, epoch=EPOCH)
    return {"ask": ask, "plan": plan, "portfolio_value": pv, "net_capital": nc}


def _row(size):
    return size["plan"]["results"][TICKER]


def _shares(size):
    ps = _row(size)["ps"]
    return None if ps is None else ps["shares"]


# ═══════════════════════ ask_for: the ask block Analysis used to hold inline ════════
RESULT = {"current_price": 100.0, "stop": 95.0, "total": 77.0}
KW = dict(held_set=set(), portfolio_value=100000.0, net_capital=80000.0, pdf=None,
          holdings_state="ready", last_held=[])


def _direct(price=100.0, stop=95.0, pv=100000.0, nc=80000.0):
    return risk.position_sizing(pv, RISK_PCT_PER_TRADE, price, stop, SINGLE_NAME_CEILING,
                                net_capital=nc, max_capital_pct=NET_CAPITAL_POSITION_CAP_PCT)


def test_ask_for_no_size_on_offer_is_no_ask():
    out = bs.ask_for(TICKER, RESULT, {"offer_size": False}, **KW)
    assert out == {"held": False, "ps": None, "size_res": None, "ask": None,
                   "no_size_reason": None}


def test_ask_for_not_held_is_the_direct_position_sizing_call():
    out = bs.ask_for(TICKER, RESULT, {"offer_size": True}, **KW)
    want = _direct()
    assert want is not None and want["shares"] >= 1
    assert out["held"] is False and out["size_res"] is None and out["no_size_reason"] is None
    assert out["ps"] == want
    assert out["ask"] == {"ticker": TICKER, "composite": 77.0, "price": 100.0, "ps": want}


def test_ask_for_a_stop_at_or_above_the_price_is_no_size_but_still_an_ask():
    out = bs.ask_for(TICKER, {**RESULT, "stop": 100.0}, {"offer_size": True}, **KW)
    assert out["ps"] is None and out["no_size_reason"] == "stop"
    assert out["ask"] == {"ticker": TICKER, "composite": 77.0, "price": 100.0, "ps": None}


def test_ask_for_no_portfolio_value_reads_portfolio():
    out = bs.ask_for(TICKER, RESULT, {"offer_size": True}, **{**KW, "portfolio_value": 0.0})
    assert out["ps"] is None and out["no_size_reason"] == "portfolio"
    assert out["ask"]["ps"] is None


def test_ask_for_a_share_above_the_single_name_ceiling_reads_ceiling():
    big = {"current_price": 20000.0, "stop": 19000.0, "total": 60.0}   # 20% of the book
    out = bs.ask_for(TICKER, big, {"offer_size": True}, **KW)
    assert out["ps"] is None and out["no_size_reason"] == "ceiling"


def test_ask_for_a_composite_missing_is_none_not_a_crash():
    out = bs.ask_for(TICKER, {"current_price": 100.0, "stop": 95.0}, {"offer_size": True}, **KW)
    assert out["ask"]["composite"] is None


def test_ask_for_held_uses_the_shared_size_position_path(monkeypatch):
    calls = {}

    def fake_size(**kw):
        calls["size"] = kw
        return {"state": "sized", "ps": {"shares": 3, "total_cost": 300.0}}

    def fake_held(t, pdf, state, held_tickers=None):
        calls["held"] = (t, pdf, state, held_tickers)
        return 1234.0

    monkeypatch.setattr(bs._sizing_path, "size_position", fake_size)
    monkeypatch.setattr(bs._sizing_path, "held_value", fake_held)
    out = bs.ask_for("newt", RESULT, {"offer_size": True},
                     **{**KW, "held_set": {"NEWT"}, "pdf": "PDF", "last_held": ["NEWT"],
                        "portfolio_value": 100000.126, "net_capital": 80000.126})
    assert out["held"] is True and out["no_size_reason"] is None
    assert calls["size"] == dict(entry=100.0, stop=95.0, gross_book=100000.126,
                                 net_capital=80000.126, existing_value=1234.0)
    assert calls["held"] == ("newt", "PDF", "ready", ["NEWT"])
    assert out["size_res"] == {"state": "sized", "ps": {"shares": 3, "total_cost": 300.0}}
    assert out["ps"] == {"shares": 3, "total_cost": 300.0,
                         "portfolio_value": 100000.13, "net_capital": 80000.13}
    assert out["ask"]["ps"] == out["ps"]


def test_ask_for_held_not_sized_carries_the_result_and_no_ps(monkeypatch):
    res = {"state": "no_size", "ps": None}
    monkeypatch.setattr(bs._sizing_path, "size_position", lambda **kw: res)
    monkeypatch.setattr(bs._sizing_path, "held_value", lambda *a, **k: 0.0)
    out = bs.ask_for(TICKER, RESULT, {"offer_size": True}, **{**KW, "held_set": {TICKER}})
    assert out["held"] is True and out["size_res"] is res and out["ps"] is None
    assert out["ask"] == {"ticker": TICKER, "composite": 77.0, "price": 100.0, "ps": None}


def test_ask_for_held_with_no_usable_price_never_calls_the_sizing_path(monkeypatch):
    def boom(**kw):
        raise AssertionError("size_position must not run without price > stop")
    monkeypatch.setattr(bs._sizing_path, "size_position", boom)
    out = bs.ask_for(TICKER, {**RESULT, "stop": 100.0}, {"offer_size": True},
                     **{**KW, "held_set": {TICKER}})
    assert out["held"] is True and out["size_res"] is None and out["ps"] is None


def test_ask_for_a_failing_reason_helper_is_no_reason_not_a_crash(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(bs._risk, "sizing_unavailable_reason", boom)
    out = bs.ask_for(TICKER, {**RESULT, "stop": 100.0}, {"offer_size": True}, **KW)
    assert out["no_size_reason"] is None and out["ask"] is not None


# ═══════════════════════ research_gate: the room, through the REAL plan ═════════════
def test_one_share_and_exactly_one_share_of_room_is_buy_today():
    size = _size(_ask_out(1, 100.0), cache=_cache([("GT1", 90, 39)]))   # 4,000 - 3,900 = 100
    assert size["plan"]["summary"]["left"] == pytest.approx(100.0)
    assert _shares(size) == 1
    assert bs.research_gate(size, TICKER) is None


def test_room_just_under_one_share_is_not_a_buy_and_says_so():
    size = _size(_ask_out(1, 100.01), cache=_cache([("GT1", 90, 39)]))  # left 100.00 < 100.01
    assert _shares(size) is None
    v = bs.research_gate(size, TICKER)
    assert (v["badge"], v["tone"]) == (BADGE_NO, "amber")
    assert v["title"] == f"{BADGE_NO} — today's room left is less than one share of {TICKER}"
    assert v["body"] == _row(size)["note"] and v["source"] is None and v["caption"] is None


def test_ten_share_ask_with_one_share_of_room_is_the_remainder_floor():
    size = _size(_ask_out(10, 100.0), cache=_cache([("GT1", 90, 39)]))
    assert _row(size)["exhausted_by"] == "remainder_floor"
    v = bs.research_gate(size, TICKER)
    assert (v["badge"], v["tone"]) == (BADGE_NO, "amber")
    assert v["title"] == f"{BADGE_NO} — {hr.floor_unsized_why()}"
    assert v["body"] == _row(size)["note"] and v["body"]


def test_three_shares_of_room_for_a_ten_share_ask_is_buy_today():
    size = _size(_ask_out(10, 100.0), cache=_cache([("GT1", 90, 37)]))  # left 300
    assert _shares(size) == 3
    assert bs.research_gate(size, TICKER) is None


def test_a_spent_budget_is_used_up():
    size = _size(_ask_out(5, 100.0), cache=_cache([("GT1", 90, 40)]))
    assert size["plan"]["summary"]["left"] == pytest.approx(0.0)
    v = bs.research_gate(size, TICKER)
    assert (v["badge"], v["tone"]) == (BADGE_NO, "amber")
    assert v["title"] == f"{BADGE_NO} — today's new-position budget is used up"


def test_the_leverage_limit_reads_the_leverage_text():
    size = _size(_ask_out(5, 100.0), cache=_cache([], inputs=HOT), inputs=HOT)
    assert size["plan"]["state"] == "called" and size["plan"]["summary"]["called_by"] == "leverage"
    v = bs.research_gate(size, TICKER)
    assert (v["badge"], v["tone"]) == (BADGE_NO, "amber")
    assert v["title"] == f"{BADGE_NO} — {hr.leverage_unsized_why()}"
    assert "net capital" not in v["title"]


def test_net_capital_at_or_below_zero_reads_that():
    size = _size(_ask_out(5, 100.0), cache=_cache([], inputs=NEGATIVE), inputs=NEGATIVE)
    assert size["plan"]["state"] == "called"
    v = bs.research_gate(size, TICKER)
    assert v["title"] == f"{BADGE_NO} — net capital is at or below zero"


def test_a_called_budget_never_says_less_than_one_share():
    # `left` is 0.0 in a called state; whatever it is, the called reason wins
    size = _size(_ask_out(5, 100.0), cache=_cache([], inputs=NEGATIVE), inputs=NEGATIVE)
    size["plan"]["summary"]["left"] = 50.0
    assert "less than one share" not in bs.research_gate(size, TICKER)["title"]


def test_a_released_allocation_reads_released():
    allocs = {TICKER: {"dollars": 500.0, "released_at": "2026-10-16T14:12:00+00:00"}}
    size = _size(_ask_out(5, 100.0), cache=_cache([]), allocs=allocs)
    assert _row(size)["exhausted_by"] == "released"
    v = bs.research_gate(size, TICKER)
    assert (v["badge"], v["tone"]) == (BADGE_NO, "amber")
    assert v["title"] == f"{BADGE_NO} — {hr.released_unsized_why()}"


def test_released_wins_over_less_than_one_share():
    allocs = {TICKER: {"dollars": 3900.0, "released_at": "2026-10-16T14:12:00+00:00"}}
    size = _size(_ask_out(1, 100.01), cache=_cache([("GT1", 90, 39)]), allocs=allocs)
    assert _row(size)["exhausted_by"] == "released"
    assert bs.research_gate(size, TICKER)["title"].endswith(hr.released_unsized_why())


@pytest.mark.parametrize("cache", [None, "yesterday"])
def test_no_home_cache_for_today_is_no_decision(cache):
    cache = _cache([], day=YESTERDAY) if cache == "yesterday" else None
    size = _size(_ask_out(5, 100.0), cache=cache)
    assert size["plan"]["state"] == "unknown"
    v = bs.research_gate(size, TICKER)
    assert (v["badge"], v["tone"]) == ("No decision", "grey")
    assert v["title"] == (f"{UNCHECKED} ({bv.HOME_NOT_LOADED_WHY})")
    assert "Home" in v["title"] and v["body"] == _row(size)["note"]


def test_an_unreadable_trade_log_is_no_decision():
    size = _size(_ask_out(5, 100.0), cache=_cache([]), trades=None)
    assert size["plan"]["state"] == "unknown"
    v = bs.research_gate(size, TICKER)
    assert (v["badge"], v["tone"]) == ("No decision", "grey")
    assert v["title"].startswith(UNCHECKED)


def test_an_unknown_row_is_no_decision_with_the_rows_note():
    size = _size(_ask_out(5, 100.0), cache=_cache([]))
    size["plan"]["results"][TICKER] = {"status": "budget_unknown", "ps": None, "note": "a note"}
    v = bs.research_gate(size, TICKER)
    assert (v["badge"], v["tone"]) == ("No decision", "grey")
    assert v["title"] == UNCHECKED and v["body"] == "a note"


def test_no_row_for_the_ticker_is_no_decision():
    size = _size(_ask_out(5, 100.0), cache=_cache([]))
    size["plan"]["results"] = {}
    assert bs.research_gate(size, TICKER)["badge"] == "No decision"


def test_no_f255_size_for_the_portfolio_is_no_decision():
    out = bs.ask_for(TICKER, RESULT, {"offer_size": True}, **{**KW, "portfolio_value": 0.0})
    size = _size(out, cache=_cache([]), pv=0.0)
    v = bs.research_gate(size, TICKER)
    assert (v["badge"], v["tone"]) == ("No decision", "grey")
    assert v["title"] == "No decision — your portfolio value isn't loaded this session"
    assert v["body"] == "Open 🏠 Home to load it."


def test_no_f255_size_for_the_ceiling_is_a_not_a_buy_with_the_captions_text():
    big = {"current_price": 20000.0, "stop": 19000.0, "total": 60.0}
    out = bs.ask_for(TICKER, big, {"offer_size": True}, **KW)
    size = _size(out, cache=_cache([]), pv=100000.0, nc=80000.0)
    v = bs.research_gate(size, TICKER)
    assert (v["badge"], v["tone"]) == (BADGE_NO, "amber")
    assert v["title"] == (f"{BADGE_NO} — one share of {TICKER} is above the "
                          f"{int(SINGLE_NAME_CEILING)}% single-name ceiling for this account")
    assert v["body"].startswith("Position sizing unavailable — one share is ~20%")


def test_no_f255_size_for_the_net_capital_cap():
    # 20,000 of a 100,000 book clears the 15% ceiling; 8,000 of net capital does not clear 25%
    r = {"current_price": 14000.0, "stop": 13000.0, "total": 60.0}
    out = bs.ask_for(TICKER, r, {"offer_size": True}, **{**KW, "net_capital": 8000.0})
    assert out["no_size_reason"] == "capital"
    size = _size(out, cache=_cache([]), pv=100000.0, nc=8000.0)
    v = bs.research_gate(size, TICKER)
    assert (v["badge"], v["tone"]) == (BADGE_NO, "amber")
    assert v["title"] == (f"{BADGE_NO} — one share of {TICKER} is above the "
                          f"{int(NET_CAPITAL_POSITION_CAP_PCT)}% net-capital cap")
    assert "net capital" in v["body"]


@pytest.mark.parametrize("nc", [None, 0.0, -50.0])
def test_no_f255_size_with_no_net_capital_left(nc):
    size = _size(_ask_out(0, 100.0, reason="capital"), cache=_cache([]), nc=nc)
    v = bs.research_gate(size, TICKER)
    assert (v["badge"], v["tone"]) == (BADGE_NO, "amber")
    assert v["title"] == f"{BADGE_NO} — there is no net capital left to size a new position against"


def test_no_f255_size_for_the_stop_is_no_decision():
    out = bs.ask_for(TICKER, {**RESULT, "stop": 100.0}, {"offer_size": True}, **KW)
    v = bs.research_gate(_size(out, cache=_cache([])), TICKER)
    assert (v["badge"], v["tone"]) == ("No decision", "grey")
    assert v["title"] == ("No decision — the stop is missing or at or above the price, so no "
                          "position size can be set")


@pytest.mark.parametrize("reason", [None, "holding", "weird"])
def test_no_f255_size_for_another_reason_is_no_decision(reason):
    size = _size(_ask_out(0, 100.0, reason=reason), cache=_cache([]))
    v = bs.research_gate(size, TICKER)
    assert (v["badge"], v["tone"]) == ("No decision", "grey")
    assert v["title"] == f"No decision — no position size could be worked out for {TICKER}"


def test_a_grow_today_pick_sized_in_the_cache_mirrors_and_stands():
    size = _size(_ask_out(24, 100.0), cache=_cache([(TICKER, 90, 24)]))
    assert _row(size)["status"] == "grow_today_mirror" and _shares(size) == 24
    assert bs.research_gate(size, TICKER) is None


def test_a_grow_today_pick_left_unsized_by_the_budget_is_not_a_buy():
    # GT1 takes the whole budget, so the cache holds NEWT as exhausted
    size = _size(_ask_out(5, 100.0), cache=_cache([("GT1", 95, 40), (TICKER, 70, 10)]))
    assert _row(size)["status"] == "budget_exhausted"
    v = bs.research_gate(size, TICKER)
    assert (v["badge"], v["tone"]) == (BADGE_NO, "amber")
    assert v["title"].startswith(f"{BADGE_NO} — ")


def test_a_watchlist_charge_that_shrinks_the_room_below_a_share_is_not_a_buy():
    wl = bv.wl_plan_cache([{"ticker": "WLA", "composite": 80, "price": 100.0,
                            "ps": _ps(39)}], TODAY, EPOCH)
    ask = _ask_out(1, 100.01)
    cache = _cache([])
    with_wl = _size(ask, cache=cache, wl_cache=wl)
    assert with_wl["plan"]["wl_counted"] is True
    v = bs.research_gate(with_wl, TICKER)
    assert v["title"] == f"{BADGE_NO} — today's room left is less than one share of {TICKER}"
    # control: without the Watchlist's charge the same ask has its share
    assert bs.research_gate(_size(ask, cache=cache), TICKER) is None


def test_a_name_the_watchlist_sized_mirrors_its_count():
    wl = bv.wl_plan_cache([{"ticker": TICKER, "composite": 80, "price": 100.0,
                            "ps": _ps(5)}], TODAY, EPOCH)
    size = _size(_ask_out(5, 100.0), cache=_cache([]), wl_cache=wl)
    assert _row(size)["status"] == "watchlist_mirror" and _shares(size) == 5
    assert bs.research_gate(size, TICKER) is None


@pytest.mark.parametrize("bad", [None, "x", 5, [], {}, {"ask": None, "plan": {}},
                                 {"ask": "x"}, {"plan": {}}])
def test_a_missing_or_malformed_size_is_no_decision(bad):
    v = bs.research_gate(bad, TICKER)
    assert (v["badge"], v["tone"]) == ("No decision", "grey")
    assert v["title"] == UNCHECKED


@pytest.mark.parametrize("plan", [None, "x", 5, [], {"state": "ok"}])
def test_a_missing_or_malformed_plan_is_no_decision(plan):
    size = _size(_ask_out(5, 100.0), plan=plan)
    v = bs.research_gate(size, TICKER)
    assert v["badge"] == "No decision" and v["tone"] == "grey"


def test_the_view_has_the_research_views_six_keys():
    for size in (None, _size(_ask_out(5, 100.0), cache=_cache([("GT1", 90, 40)])),
                 _size(_ask_out(5, 100.0), cache=None)):
        v = bs.research_gate(size, TICKER)
        assert set(v) == {"badge", "tone", "title", "body", "source", "caption"}
        assert isinstance(v["body"], str) and v["source"] is None and v["caption"] is None


def test_research_gate_never_raises(monkeypatch):
    class Boom(dict):
        def get(self, *a, **k):
            raise RuntimeError("boom")
    size = _size(_ask_out(5, 100.0), cache=_cache([]))
    size["plan"] = Boom(size["plan"])
    v = bs.research_gate(size, TICKER)
    assert v["badge"] == "No decision" and v["title"] == UNCHECKED
    monkeypatch.setattr(bs._budget_view, "unsized_reason",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    full = _size(_ask_out(5, 100.0), cache=_cache([("GT1", 90, 40)]))
    assert bs.research_gate(full, TICKER)["badge"] in ("No decision", BADGE_NO)


def test_the_ticker_is_read_upper_case_and_stripped():
    size = _size(_ask_out(1, 100.0), cache=_cache([("GT1", 90, 39)]))
    assert bs.research_gate(size, f" {TICKER.lower()} ") is None


def test_the_inputs_are_not_mutated():
    import copy
    size = _size(_ask_out(5, 100.0), cache=_cache([("GT1", 90, 40)]))
    before = copy.deepcopy(size)
    bs.research_gate(size, TICKER)
    assert size == before


# ═══════════════════════ parity: research_view "Buy today" iff the plan gives >= 1 ═══
def _scenarios():
    pick39 = _cache([("GT1", 90, 39)])
    allocs_rel = {TICKER: {"dollars": 500.0, "released_at": "2026-10-16T14:12:00+00:00"}}
    wl = bv.wl_plan_cache([{"ticker": "WLA", "composite": 80, "price": 100.0, "ps": _ps(39)}],
                          TODAY, EPOCH)
    big = bs.ask_for(TICKER, {"current_price": 20000.0, "stop": 19000.0, "total": 60.0},
                     {"offer_size": True}, **KW)
    nopv = bs.ask_for(TICKER, RESULT, {"offer_size": True}, **{**KW, "portfolio_value": 0.0})
    nostop = bs.ask_for(TICKER, {**RESULT, "stop": 100.0}, {"offer_size": True}, **KW)
    return {
        "one_share_left_equals_price": _size(_ask_out(1, 100.0), cache=pick39),
        "left_just_under_price": _size(_ask_out(1, 100.01), cache=pick39),
        "floor": _size(_ask_out(10, 100.0), cache=pick39),
        "three_shares_of_room": _size(_ask_out(10, 100.0), cache=_cache([("GT1", 90, 37)])),
        "left_zero": _size(_ask_out(5, 100.0), cache=_cache([("GT1", 90, 40)])),
        "plenty": _size(_ask_out(5, 100.0), cache=_cache([])),
        "leverage": _size(_ask_out(5, 100.0), cache=_cache([], inputs=HOT), inputs=HOT),
        "net_negative": _size(_ask_out(5, 100.0), cache=_cache([], inputs=NEGATIVE),
                              inputs=NEGATIVE),
        "released": _size(_ask_out(5, 100.0), cache=_cache([]), allocs=allocs_rel),
        "no_cache": _size(_ask_out(5, 100.0), cache=None),
        "stale_cache": _size(_ask_out(5, 100.0), cache=_cache([], day=YESTERDAY)),
        "gt_mirror": _size(_ask_out(24, 100.0), cache=_cache([(TICKER, 90, 24)])),
        "gt_exhausted": _size(_ask_out(5, 100.0),
                              cache=_cache([("GT1", 95, 40), (TICKER, 70, 10)])),
        "watchlist_charge": _size(_ask_out(1, 100.01), cache=_cache([]), wl_cache=wl),
        "f255_portfolio": _size(nopv, cache=_cache([]), pv=0.0),
        "f255_ceiling": _size(big, cache=_cache([]), pv=100000.0, nc=80000.0),
        "f255_stop": _size(nostop, cache=_cache([])),
    }


@pytest.mark.parametrize("name", list(_scenarios()))
def test_research_says_buy_today_iff_the_plan_gives_at_least_one_share(name):
    size = _scenarios()[name]
    d = _decide()
    assert d["offer_size"] is True and d["held"] is False
    ps = _row(size)["ps"] if TICKER in size["plan"]["results"] else None
    sized = isinstance(ps, dict) and ps.get("shares", 0) >= 1
    view = _rv(d, size=size)
    assert (view["badge"] == "Buy today") is sized, (name, view["title"])


def test_the_parity_set_has_both_outcomes():
    sized = [n for n, s in _scenarios().items()
             if (_row(s)["ps"] or {}).get("shares", 0) >= 1]
    unsized = [n for n in _scenarios() if n not in sized]
    assert len(sized) >= 4 and len(unsized) >= 8


# ═══════════════════════ app.py wiring, pinned from its source text ═════════════════
def _app_src():
    return _APP.read_text(encoding="utf-8")


def _research_block():
    """Batch 1b C3b: the Research sizing now lives in `_relay_buy_view`'s `_rb_size_for`."""
    src = _app_src()
    a = src.index("def _relay_buy_view(")
    return src[a:src.index("\ndef ", a + 10)]


def test_app_calls_ask_for_twice_analysis_and_research():
    assert _app_src().count("buy_size.ask_for(") == 2


def test_the_research_block_runs_one_downstream_plan_and_only_for_a_not_held_buy():
    blk = _research_block()
    assert blk.count("_budget_downstream_plan(") == 1
    assert "buy_size.ask_for(" in blk
    # C4c: one entry point in analysis mode, with the page's held set, the lazy Watchlist ready
    # source and the run's one clock
    assert "mode=page_sizing.MODE_ANALYSIS" in blk and "wl_ready=_rb_ready" in blk
    assert 'held=_rb_bk["held_set"]' in blk and "now_et=_rb_now" in blk
    assert "mirror_gt" not in blk and "independent" not in blk and "need_wl" not in blk
    # The held / offer_size gate is `buy_call_relay.compose`'s (unit-tested in
    # tests/test_buy_call_relay.py); here the sizing callable and Research's inputs to it.
    compose = (_ROOT / "stock_analyzer" / "buy_call_relay.py").read_text(encoding="utf-8")
    assert 'dec.get("held") is not True and dec.get("offer_size") is True' in compose
    assert "size = size_for(dec)" in compose
    # Reviewer 2026-12-21: pin the inputs too (a mutant passing net_capital=None must fail).
    assert "portfolio_value=portfolio_value, net_capital=net_capital," in blk
    assert "ncap, [_rb_ask[\"ask\"]]," in blk
    assert '"portfolio_value": portfolio_value,' in blk and '"net_capital": net_capital}' in blk
    assert "exc_info=True" in blk                # a sizing failure is logged, never silent
    research = _app_src()
    a = research.index("_qr_rl = _relay_buy_view(")
    call = research[a:research.index('surface="research")', a)]
    assert "portfolio_value=portfolio_value" in call and "net_capital=_f255_net_cap" in call
    assert "ncap=_f255_nc" in call


def test_the_research_view_call_passes_size():
    # Batch 1b C3b: `buy_call_relay.compose` builds the research_view call; the sized value is
    # the one `size_for` returned (compose's unit test), and `_relay_buy_view` hands it
    # `_rb_size_for`.
    compose = (_ROOT / "stock_analyzer" / "buy_call_relay.py").read_text(encoding="utf-8")
    i = compose.index("buy_decision.research_view(")
    call = compose[i:compose.index("today=today, now_et=now_et)", i)]
    assert 'stop_breached=vi["stop_breached"], size=size,' in call
    assert "size_for=_rb_size_for," in _research_block()


def test_the_analysis_loop_calls_ask_for_and_keeps_the_size_res_key_presence():
    src = _app_src()
    i = src.index("for _at, _ar in results.items():")
    blk = src[i:src.index("_an_bplan = _budget_downstream_plan(", i)]
    assert "_an_out = buy_size.ask_for(" in blk
    assert "_an_ps_f255[_at] = _an_out[\"ps\"]" in blk
    assert "_an_size_res[_at] = _an_out[\"size_res\"]" in blk
    assert "position_sizing(" not in blk and "_sizing_path.size_position(" not in blk


def test_buy_size_is_pure_and_does_not_import_buy_decision():
    src = (_ROOT / "stock_analyzer" / "buy_size.py").read_text(encoding="utf-8")
    assert "import streamlit" not in src
    assert "import buy_decision" not in src       # it is imported BY buy_decision (no cycle)
    assert "from stock_analyzer.buy_decision" not in src


def test_buy_size_is_a_gate_file():
    import sys
    sys.path.insert(0, str(_ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/buy_size.py" in p._GATE_FILES

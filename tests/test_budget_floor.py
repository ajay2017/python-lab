"""BuyWindowSplit Part 1a-i: the remainder floor (docs/plans/one-buy-window.md,
"Part 1 refreshed build spec"). A budget-cut size under BUDGET_PARTIAL_MIN_FRACTION
of its full F-255 size is not offered; the room passes to the next candidate.
Full sizes, a one-share F-255 size and a locked (already emailed) allocation are
never cut. Owner-approved value 0.25 (Q3, 2026-11-30)."""
import html

import pytest

from stock_analyzer import budget_view as bv
from stock_analyzer import daily_budget as db
from stock_analyzer import daily_briefing
from stock_analyzer import hold_reasons as hr
from stock_analyzer import leverage_limits
from stock_analyzer import notify
from stock_analyzer.constants import BUDGET_PARTIAL_MIN_FRACTION

pytestmark = pytest.mark.fast

OK = {"state": "ok", "basis": 10000.0, "reason": None, "lag_adjustment": 0.0,
      "leverage_room": 1e9}  # budget 4,000; the leverage room never binds here
PCT = f"{BUDGET_PARTIAL_MIN_FRACTION * 100:g}"


def _sz(shares, price):
    return {"shares": shares, "total_cost": round(shares * price, 2),
            "port_pct": 10.0, "capital_pct": 20.0, "risk_budget": 100.0,
            "ceiling_capped": False, "uncapped_shares": shares,
            "stop": price * 0.9, "portfolio_value": 20000.0, "sizing_version": 3}


def _c(tk, comp, shares, price, etf=False, mom=50.0):
    return {"ticker": tk, "composite": comp, "momentum": mom, "is_etf": etf,
            "price": price, "sizing": _sz(shares, price)}


def _left(amount):
    """`logged` that leaves exactly `amount` of the 4,000 budget."""
    return {"X": 4000.0 - amount}


def test_owner_value_is_a_quarter():
    assert BUDGET_PARTIAL_MIN_FRACTION == 0.25


# ------------------------------------------------------------ allocate boundaries
def test_exactly_the_floor_is_offered():
    # 2 of 8 shares fit = exactly 25%: inclusive, still offered as a partial.
    r = db.allocate(OK, _left(200.0), {}, [_c("AAA", 80, 8, 100)])
    e = r["per_ticker"]["AAA"]
    assert (e["status"], e["shares"], e["uncapped_shares"]) == (db.BUDGET_PARTIAL, 2, 8)
    assert r["left"] == pytest.approx(0.0)


def test_under_the_floor_is_not_offered_and_spends_nothing():
    # 1 of 8 shares fits = 12.5%: no size, the 100 stays in `left`.
    r = db.allocate(OK, _left(100.0), {}, [_c("AAA", 80, 8, 100)])
    e = r["per_ticker"]["AAA"]
    assert e["status"] == db.BUDGET_EXHAUSTED
    assert e["exhausted_by"] == "remainder_floor"
    assert e["floor_shares"] == 1 and e["uncapped_shares"] == 8
    assert e["shares"] is None and e["dollars"] is None
    assert r["left"] == pytest.approx(100.0)
    assert r["used_list"] == pytest.approx(0.0)


def test_one_of_five_is_now_under_the_floor():
    # The old one-share edge (test_daily_budget.test_boundaries_...) now reads as the floor.
    r = db.allocate(OK, {"X": 3900.0}, {}, [_c("AAA", 80, 5, 100)])
    assert r["per_ticker"]["AAA"]["status"] == db.BUDGET_EXHAUSTED
    assert r["per_ticker"]["AAA"]["exhausted_by"] == "remainder_floor"
    # 1 of 4 = exactly 25% -> offered
    r = db.allocate(OK, {"X": 3900.0}, {}, [_c("AAA", 80, 4, 100)])
    assert (r["per_ticker"]["AAA"]["status"], r["per_ticker"]["AAA"]["shares"]) == (db.BUDGET_PARTIAL, 1)


def test_room_passes_to_the_next_candidate():
    # 200 left. AAA would get 2 of 10 (20%) -> floor; BBB (4 x 50 = 200) gets its full size.
    r = db.allocate(OK, _left(200.0), {}, [_c("AAA", 80, 10, 100), _c("BBB", 70, 4, 50)])
    assert r["per_ticker"]["AAA"]["exhausted_by"] == "remainder_floor"
    b = r["per_ticker"]["BBB"]
    assert (b["status"], b["shares"]) == (db.SIZED, 4)
    assert r["left"] == pytest.approx(0.0)
    assert r["used_list"] == pytest.approx(200.0)


def test_one_share_f255_size_is_never_cut():
    r = db.allocate(OK, _left(150.0), {}, [_c("AAA", 80, 1, 100)])
    assert (r["per_ticker"]["AAA"]["status"], r["per_ticker"]["AAA"]["shares"]) == (db.SIZED, 1)


def test_full_size_never_cut_and_zero_fit_is_plain_exhausted():
    r = db.allocate(OK, _left(800.0), {}, [_c("AAA", 80, 8, 100)])
    assert r["per_ticker"]["AAA"]["status"] == db.SIZED
    r = db.allocate(OK, _left(50.0), {}, [_c("AAA", 80, 8, 100)])
    e = r["per_ticker"]["AAA"]
    assert e["status"] == db.BUDGET_EXHAUSTED and "exhausted_by" not in e


def test_locked_allocation_under_the_floor_is_honoured():
    # Already emailed 1 share of an 8-share F-255 size: the email stands.
    r = db.allocate(OK, {}, {"AAA": {"shares": 1, "dollars": 100.0}}, [_c("AAA", 80, 8, 100)])
    e = r["per_ticker"]["AAA"]
    assert (e["status"], e["shares"]) == (db.BUDGET_RESERVED, 1)
    assert "exhausted_by" not in e


def test_leverage_called_day_never_reads_as_the_floor():
    called = {"state": "called", "basis": 0.0, "called_by": leverage_limits.CALLED_BY,
              "reason": "account leverage is 3.4x"}
    r = db.allocate(called, _left(100.0), {}, [_c("AAA", 80, 8, 100)])
    e = r["per_ticker"]["AAA"]
    assert e["status"] == db.BUDGET_EXHAUSTED and "exhausted_by" not in e
    sz = db.apply_to_sizing(_sz(8, 100), e)
    assert sz.get("budget_leverage_held") and not sz.get("budget_floor_held")


def test_etf_still_ranks_last_with_the_floor():
    # ETF has the higher composite but sizes after the stock.
    r = db.allocate(OK, _left(300.0), {},
                    [_c("ETF", 95, 3, 100, etf=True), _c("STK", 70, 2, 100)])
    assert (r["per_ticker"]["STK"]["status"], r["per_ticker"]["STK"]["shares"]) == (db.SIZED, 2)
    assert (r["per_ticker"]["ETF"]["status"], r["per_ticker"]["ETF"]["shares"]) == (db.BUDGET_PARTIAL, 1)


# ------------------------------------------------------------ apply_to_sizing
def test_apply_floor_flags_and_no_size_keys():
    r = db.allocate(OK, _left(100.0), {}, [_c("AAA", 80, 8, 100)])
    base = _sz(8, 100)
    out = db.apply_to_sizing(base, r["per_ticker"]["AAA"])
    assert out["budget_exhausted"] is True
    assert out["budget_floor_held"] is True
    assert out["budget_floor_shares"] == 1 and out["budget_full_shares"] == 8
    assert "shares" not in out and "total_cost" not in out and "uncapped_shares" not in out
    assert out["sizing_version"] == db.BUDGET_SIZING_VERSION
    assert base["shares"] == 8   # input never mutated


def test_sizing_version_is_fourteen_in_both_places():
    # 13 -> 14 with BuyWindowSplit Part 2 C3b-8b (2026-12-26); 12 -> 13 was C3b-8a, 11 -> 12 C3b-4, 10 -> 11 ClusterWeightUncapped C5b
    assert db.BUDGET_SIZING_VERSION == daily_briefing.SIZING_FORMULA_VERSION == 14


def test_rec_budget_state_unchanged_for_a_floor_cut_name():
    import cron_runner
    r = db.allocate(OK, _left(100.0), {}, [_c("AAA", 80, 8, 100)])
    sz = db.apply_to_sizing(_sz(8, 100), r["per_ticker"]["AAA"])
    assert bv.rec_budget_state(sz) == hr.BUDGET_EXHAUSTED
    assert cron_runner._rec_budget_state(sz) == hr.BUDGET_EXHAUSTED


# ------------------------------------------------------------ wording
FLOOR_PICK = (f"One of today's picks — not sized: what's left of today's budget buys "
              f"only 1 of its 8 shares, under {PCT}% of its full size. "
              f"Resets tomorrow if it still qualifies.")
FLOOR_OTHER = (f"Not sized: what's left of today's budget buys only 1 of its 8 shares, "
               f"under {PCT}% of its full size. Resets tomorrow.")
FLOOR_WHY = f"what's left of today's budget buys under {PCT}% of its full size"


def test_floor_note_texts():
    assert hr.budget_note(hr.BUDGET_EXHAUSTED, {"floor": True, "n": 1, "m": 8}) == FLOOR_PICK
    assert hr.budget_note(hr.BUDGET_EXHAUSTED,
                          {"floor": True, "n": 1, "m": 8, "is_pick": False}) == FLOOR_OTHER
    assert "$" not in FLOOR_PICK + FLOOR_OTHER


def test_floor_note_ignored_when_called():
    # A called (net capital <= 0) context keeps its own wording.
    t = hr.budget_note(hr.BUDGET_EXHAUSTED, {"floor": True, "n": 1, "m": 8, "called": True})
    assert t.startswith("Not sized: net capital is at or below zero")


def _floor_sz():
    r = db.allocate(OK, _left(100.0), {}, [_c("AAA", 80, 8, 100)])
    return db.apply_to_sizing(_sz(8, 100), r["per_ticker"]["AAA"]), r["per_ticker"]["AAA"]


def test_card_note_reads_the_floor():
    sz, _ = _floor_sz()
    assert bv.card_note(sz, "pick") == FLOOR_PICK
    assert bv.card_note(sz, "add") == FLOOR_OTHER


def test_card_note_leverage_still_wins():
    sz, _ = _floor_sz()
    sz = dict(sz, budget_leverage_held=True, budget_reason="account leverage is 3.4x")
    assert bv.card_note(sz, "pick") == "Not buying today: account leverage is 3.4x."


def test_unsized_reason_reads_the_floor():
    sz, _ = _floor_sz()
    assert bv.unsized_reason(sz) == FLOOR_WHY


def test_watchlist_entry_path_reads_the_floor():
    _, entry = _floor_sz()
    res = bv._from_entry(_sz(8, 100), entry, called=False)
    assert res["status"] == db.BUDGET_EXHAUSTED and res["ps"] is None
    assert res["note"] == FLOOR_OTHER


def test_email_note_reads_the_floor():
    sz, _ = _floor_sz()
    out = notify._budget_notes(sz, {"state": "ok"}, is_pick=True)
    assert html.escape(FLOOR_PICK) in out
    assert "already used" not in out          # never the generic exhausted line too
    out = notify._budget_notes(sz, {"state": "ok"}, is_pick=False)
    assert html.escape(FLOOR_OTHER) in out

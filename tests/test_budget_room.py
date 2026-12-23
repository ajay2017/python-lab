"""BuyWindowSplit Part 1a-ii: the budget "held by" line.

`stock_analyzer/budget_room.py` names what holds today's room when a card is not
sized (or is cut) because the budget is used: the emailed-but-not-logged
allocations, by the ET clock minute of the email, shares only (owner U10: no
dollar amounts). Display only -- it never changes a size.

Pins here: the pure module (holders / limited_* / held_by_text), its time-context
matrix against `daily_budget.buys_on_et_day`, the budget_view wiring (postpass
cache, `_plan` summary, `held_by_caption`, the Watchlist Grow-Today-sized note,
WatchlistGtSizedNoteBlind) and `allocate` ignoring the extra allocation keys.
"""
import datetime

import pandas as pd
import pytest

from stock_analyzer import budget_room as br
from stock_analyzer import budget_view as bv
from stock_analyzer import daily_budget

pytestmark = pytest.mark.fast

TODAY = datetime.date(2026, 12, 4)                                    # a Friday
NOW = datetime.datetime(2026, 12, 4, 16, 0, tzinfo=datetime.timezone.utc)   # 11:00 ET
_COLS = ["traded_at", "action", "ticker", "shares", "price"]
NO_TRADES = pd.DataFrame(columns=_COLS)
# net capital 10,000 -> budget 40% = 4,000.
INPUTS = {"gross_book": 14000.0, "net_capital": 10000.0, "basis_state": "levered",
          "cash_balance": -4000.0, "cash_as_of": "2026-12-04T13:45:00+00:00"}

T_950 = "2026-12-04T14:50:00+00:00"        # 9:50 AM ET (EST)
T_1132 = "2026-12-04T16:32:00+00:00"       # 11:32 AM ET


def _al(shares, created_at=T_950, source="scan:morning", dollars=None):
    return {"shares": shares, "dollars": dollars if dollars is not None else shares * 100.0,
            "source": source, "created_at": created_at}


def _trades(rows):
    return pd.DataFrame(rows, columns=_COLS)


# ───────────────────────── holders ──────────────────────────────────────────

def test_holders_is_none_when_either_read_failed_and_empty_when_nothing_held():
    assert br.holders(None, {}) is None
    assert br.holders({}, None) is None
    assert br.holders(None, None) is None
    assert br.holders({}, {}) == []


def test_holders_item_shape():
    out = br.holders({"CVX": _al(6)}, {})
    assert out == [{"ticker": "CVX", "shares": 6, "source": "scan:morning",
                    "created_at": T_950}]


def test_a_logged_ticker_is_dropped_case_insensitively():
    allocs = {"CVX": _al(6), "WCC": _al(3)}
    assert [h["ticker"] for h in br.holders(allocs, {"cvx": 600.0})] == ["WCC"]
    assert [h["ticker"] for h in br.holders(allocs, {"CVX": 600.0})] == ["WCC"]
    # a lower-case allocation key is matched against an upper-case logged key too
    assert br.holders({"cvx": _al(6)}, {"CVX": 600.0}) == []


def test_a_zero_dollar_logged_row_does_not_drop_the_holder_like_allocate():
    # allocate() ignores a logged entry with no dollars; the line must agree with it.
    assert [h["ticker"] for h in br.holders({"CVX": _al(6)}, {"CVX": 0.0})] == ["CVX"]


def test_a_released_ticker_is_dropped_and_none_equals_empty():
    allocs = {"CVX": _al(6), "WCC": _al(3)}
    assert [h["ticker"] for h in br.holders(allocs, {}, released={"wcc"})] == ["CVX"]
    assert [h["ticker"] for h in br.holders(allocs, {}, released=["CVX", "WCC"])] == []
    assert br.holders(allocs, {}, released=None) == br.holders(allocs, {}, released=())


def test_holders_sorted_by_time_then_ticker_with_missing_time_last():
    allocs = {"ZZZ": _al(1, T_950), "AAA": _al(1, T_1132), "MMM": _al(1, None),
              "BBB": _al(1, T_950), "NNN": _al(1, "not a time")}
    assert [h["ticker"] for h in br.holders(allocs, {})] == [
        "BBB", "ZZZ", "AAA", "MMM", "NNN"]


@pytest.mark.parametrize("sh,want", [(6, 6), (1, 1), (6.0, 6), (None, None), (float("nan"), None),
                                     (0, None), (0.5, None), (float("inf"), None),
                                     ("junk", None)])
def test_holder_shares_is_int_when_finite_and_at_least_one(sh, want):
    assert br.holders({"CVX": _al(sh, dollars=600.0)}, {})[0]["shares"] == want


def test_holders_never_raises_and_a_non_dict_value_is_skipped():
    assert br.holders({"CVX": "garbage", "WCC": _al(3)}, {})[0]["ticker"] == "WCC"
    assert br.holders("not a dict", {}) is None
    assert br.holders({}, "not a dict") is None


# ───────────────────────── limited_status / limited_sizing ──────────────────

def test_limited_status():
    for s in (daily_budget.BUDGET_EXHAUSTED, daily_budget.BUDGET_PARTIAL):
        assert br.limited_status(s) is True
    for s in (daily_budget.SIZED, daily_budget.BUDGET_RESERVED, daily_budget.PASSTHROUGH,
              daily_budget.BUDGET_UNKNOWN, None, "weird"):
        assert br.limited_status(s) is False


def test_limited_sizing():
    assert br.limited_sizing({"budget_floor_held": True, "budget_exhausted": True}) is True
    assert br.limited_sizing({"budget_capped": True, "shares": 5}) is True
    assert br.limited_sizing({"budget_exhausted": True}) is True
    # a leverage hold and an unknown budget have their own reason: the room is not the cause
    assert br.limited_sizing({"budget_exhausted": True, "budget_leverage_held": True}) is False
    assert br.limited_sizing({"budget_floor_held": True, "budget_unknown": True}) is False
    assert br.limited_sizing({"budget_unknown": True}) is False
    assert br.limited_sizing({"budget_reserved": True, "shares": 5}) is False
    assert br.limited_sizing({"shares": 5}) is False
    assert br.limited_sizing(None) is False
    assert br.limited_sizing({}) is False


# ───────────────────────── held_by_text ─────────────────────────────────────

def _h(tk, sh, ts=T_950):
    return {"ticker": tk, "shares": sh, "source": "scan:morning", "created_at": ts}


def test_text_one_group_exact():
    t = br.held_by_text([_h("CVX", 6), _h("WCC", 3)], True)
    assert t == ("Today's used budget includes the 9:50 AM email: CVX 6 sh, WCC 3 sh "
                 "— not logged yet.")


def test_text_two_groups_exact():
    t = br.held_by_text([_h("CVX", 6), _h("WCC", 3), _h("NVDA", 2, T_1132)], True)
    assert t == ("Today's used budget includes the 9:50 AM email (CVX 6 sh, WCC 3 sh) "
                 "and the 11:32 AM email (NVDA 2 sh) — not logged yet.")


def test_text_three_groups_use_and_before_the_last():
    t = br.held_by_text([_h("A", 1, T_950), _h("B", 2, T_1132),
                         _h("C", 3, "2026-12-04T18:05:00+00:00")], True)
    assert t == ("Today's used budget includes the 9:50 AM email (A 1 sh), the 11:32 AM "
                 "email (B 2 sh) and the 1:05 PM email (C 3 sh) — not logged yet.")


def test_text_ticker_without_shares_prints_the_ticker_alone():
    assert br.held_by_text([_h("CVX", None)], True) == \
        "Today's used budget includes the 9:50 AM email: CVX — not logged yet."


def test_text_missing_time_single_and_multi():
    assert br.held_by_text([_h("CVX", 6, None)], True) == \
        "Today's used budget includes an email from today: CVX 6 sh — not logged yet."
    assert br.held_by_text([_h("CVX", 6, "garbage")], True) == \
        "Today's used budget includes an email from today: CVX 6 sh — not logged yet."
    multi = br.held_by_text([_h("CVX", 6, None), _h("NVDA", 2, T_1132)], True)
    # the untimed group is placed last even though it came first
    assert multi == ("Today's used budget includes the 11:32 AM email (NVDA 2 sh) and "
                     "an earlier email (CVX 6 sh) — not logged yet.")


@pytest.mark.parametrize("holders,limited,state", [
    (None, True, "ok"), ([], True, "ok"), ([_h("CVX", 6)], False, "ok"),
    ([_h("CVX", 6)], None, "ok"), ([_h("CVX", 6)], True, "called"),
    ([_h("CVX", 6)], True, "unknown"), ([_h("CVX", 6)], True, None),
    ("not a list", True, "ok"),
])
def test_text_is_none_unless_ok_limited_and_non_empty(holders, limited, state):
    assert br.held_by_text(holders, limited, state) is None


def test_text_default_state_is_ok():
    assert br.held_by_text([_h("CVX", 6)], True) is not None


def test_text_et_clock_utc_z_and_dst_both_sides():
    def at(ts):
        return br.held_by_text([_h("CVX", 6, ts)], True)
    assert "9:50 AM" in at("2026-12-04T14:50:00+00:00")
    assert "9:50 AM" in at("2026-12-04T14:50:00Z")
    assert "9:50 AM" in at("2026-12-04T14:50:00.123456+00:00")
    assert "7:30 PM" in at("2026-10-30T23:30:00+00:00")     # EDT (UTC-4)
    assert "6:30 PM" in at("2026-11-02T23:30:00+00:00")     # EST (UTC-5)
    assert "12:05 AM" in at("2026-12-04T05:05:00+00:00")
    assert "12:00 PM" in at("2026-12-04T17:00:00+00:00")


def test_text_a_date_that_differs_from_today_is_still_listed_without_special_text():
    plain = br.held_by_text([_h("CVX", 6)], True)
    assert br.held_by_text([_h("CVX", 6)], True, today=TODAY) == plain
    assert br.held_by_text([_h("CVX", 6)], True,
                           today=datetime.date(2026, 12, 3)) == plain


def test_text_never_carries_a_dollar_sign():
    for hs in ([_h("CVX", 6)], [_h("CVX", None, None), _h("W", 3, T_1132)],
               [_h("A", 1), _h("B", 2, T_1132), _h("C", 3, None)]):
        assert "$" not in br.held_by_text(hs, True)


def test_text_never_raises():
    assert br.held_by_text([None], True) is None
    assert br.held_by_text([42], True) is None


# ───────────────────────── time-context matrix (trade day vs ET day) ────────

def _logged(buy_ts):
    return daily_budget.buys_on_et_day(
        _trades([[buy_ts, "BUY", "CVX", 6, 100.0]]), TODAY)


def test_a_buy_logged_today_in_et_drops_the_holder():
    assert br.holders({"CVX": _al(6)}, _logged("2026-12-04T15:00:00+00:00")) == []


def test_a_buy_late_evening_et_today_that_is_next_day_in_utc_still_drops_it():
    # 11 PM ET on the 4th is 04:00 UTC on the 5th: still ET today
    assert br.holders({"CVX": _al(6)}, _logged("2026-12-05T04:00:00+00:00")) == []


def test_a_buy_logged_yesterday_does_not_drop_todays_holder():
    logged = _logged("2026-12-03T15:00:00+00:00")
    assert logged == {}
    assert [h["ticker"] for h in br.holders({"CVX": _al(6)}, logged)] == ["CVX"]


def test_a_buy_dated_tomorrow_does_not_drop_todays_holder():
    logged = _logged("2026-12-05T15:00:00+00:00")
    assert logged == {}
    assert [h["ticker"] for h in br.holders({"CVX": _al(6)}, logged)] == ["CVX"]


def test_an_unreadable_trade_log_says_nothing():
    assert br.holders({"CVX": _al(6)}, daily_budget.buys_on_et_day(None, TODAY)) is None


# ───────────────────────── allocate ignores the extra keys ──────────────────

def test_allocate_ignores_source_and_created_at():
    cand = {"ticker": "AAA", "composite": 80, "momentum": 50, "is_etf": False,
            "price": 100.0, "sizing": {"shares": 24, "total_cost": 2400.0}}
    base = {"state": "ok", "basis": 10000.0, "leverage_room": 1e9}
    bare = {"CVX": {"shares": 6, "dollars": 900.0}}
    rich = {"CVX": {"shares": 6, "dollars": 900.0, "source": "scan:morning",
                    "created_at": "2026-12-04T14:50:00+00:00"}}
    assert daily_budget.allocate(base, {}, rich, [cand]) == \
        daily_budget.allocate(base, {}, bare, [cand])


# ───────────────────────── budget_view wiring ───────────────────────────────

def _ps(shares, price=100.0):
    return {"shares": shares, "risk_budget": 100.0, "actual_risk": shares * 4.0,
            "risk_per_share": 4.0, "total_cost": round(shares * price, 2),
            "portfolio_pct": round(shares * price / 14000.0 * 100, 1),
            "risk_pct_actual": round(shares * 4.0 / 14000.0 * 100, 2),
            "ceiling_pct": 15.0, "ceiling_capped": False,
            "uncapped_shares": shares, "uncapped_pct": 17.1,
            "capital_capped": False, "capital_pct": float(shares)}


def _ask(tk, comp, shares):
    return {"ticker": tk, "composite": comp, "price": 100.0, "ps": _ps(shares)}


def _post(picks, allocs=None, trades=NO_TRADES):
    pk = [{"ticker": t, "composite_score": c, "score": 70.0, "price": 100.0,
           "sector": "Tech", "sizing": {**_ps(sh), "port_pct": 17.1}}
          for t, c, sh in picks]
    brief = {"grow_today": {"tone": "bull", "new_picks": pk, "add_positions": [],
                            "overflow_picks": []}}
    return bv.postpass(brief, INPUTS, trades, {} if allocs is None else allocs,
                       TODAY, NOW)


def _gt_cache(picks, allocs=None):
    return _post(picks, allocs)["cache"]


def _plan(asks, cache, allocs=None, trades=NO_TRADES, **kw):
    return bv.plan_downstream(INPUTS, trades, {} if allocs is None else allocs,
                              cache, TODAY, NOW, asks, **kw)


CVX_HOLD = {"CVX": _al(36, T_950)}           # 3,600 of 4,000 held -> 400 left


def test_postpass_cache_carries_holders_and_limited_false_when_fully_sized():
    cache = _gt_cache([("AAA", 90, 3)], CVX_HOLD)     # 300 fits in the 400 left
    assert [h["ticker"] for h in cache["holders"]] == ["CVX"]
    assert cache["limited"] is False
    assert bv.held_by_caption(cache) is None            # nothing was cut: no line


def test_postpass_limited_true_on_a_floor_cut_and_caption_names_the_holder():
    cache = _gt_cache([("AAA", 90, 24)], CVX_HOLD)      # 400 left = 4 of 24 -> floor cut
    assert cache["per_ticker"]["AAA"]["exhausted_by"] == "remainder_floor"
    assert cache["limited"] is True
    assert bv.held_by_caption(cache) == \
        "Today's used budget includes the 9:50 AM email: CVX 36 sh — not logged yet."


def test_postpass_limited_true_on_a_partial_cut():
    cache = _gt_cache([("AAA", 90, 24)], {"CVX": _al(20, T_950)})    # 2,000 left = 20 of 24
    assert cache["per_ticker"]["AAA"]["status"] == "budget_partial"
    assert cache["limited"] is True
    assert "CVX 20 sh" in bv.held_by_caption(cache)


def test_unreadable_allocations_publish_no_cache_so_no_line():
    out = bv.postpass({"grow_today": {"tone": "bull", "new_picks": [], "add_positions": []}},
                      INPUTS, NO_TRADES, None, TODAY, NOW)
    assert out["cache"] is None                         # unknown budget: no cache at all
    assert bv.held_by_caption(out["cache"]) is None


def test_postpass_cache_holders_is_empty_list_when_nothing_is_emailed():
    assert _post([("AAA", 90, 24)])["cache"]["holders"] == []


def test_postpass_holders_exclude_a_ticker_logged_today():
    buy = _trades([["2026-12-04T14:55:00+00:00", "BUY", "CVX", 36, 100.0]])
    cache = _post([("AAA", 90, 24)], CVX_HOLD, buy)["cache"]
    assert cache["holders"] == []


def test_held_by_caption_is_none_for_a_non_dict_and_for_a_called_state():
    assert bv.held_by_caption(None) is None
    assert bv.held_by_caption("x") is None
    assert bv.held_by_caption({"state": "called", "holders": [_h("CVX", 6)],
                               "limited": True}) is None
    assert bv.held_by_caption({"holders": [_h("CVX", 6)], "limited": True}) is None


def test_plan_summary_carries_holders_and_limited_for_its_own_asks():
    cache = _gt_cache([], CVX_HOLD)
    plan = _plan([_ask("W1", 80, 24)], cache, CVX_HOLD)
    s = plan["summary"]
    assert [h["ticker"] for h in s["holders"]] == ["CVX"]
    assert s["limited"] is True
    assert plan["results"]["W1"]["status"] == "budget_exhausted"
    assert bv.held_by_caption(s) == \
        "Today's used budget includes the 9:50 AM email: CVX 36 sh — not logged yet."


def test_plan_summary_limited_false_when_every_ask_is_sized():
    cache = _gt_cache([], CVX_HOLD)
    plan = _plan([_ask("W1", 80, 3)], cache, CVX_HOLD)
    assert plan["summary"]["limited"] is False
    assert bv.held_by_caption(plan["summary"]) is None


def test_analysis_independent_plan_summary_limited_reflects_its_own_asks():
    cache = _gt_cache([], CVX_HOLD)
    plan = _plan([_ask("W1", 80, 24)], cache, CVX_HOLD, mirror_gt=True,
                 independent=True)
    assert plan["results"]["W1"]["status"] == "budget_exhausted"
    assert plan["summary"]["limited"] is True
    assert "CVX 36 sh" in bv.held_by_caption(plan["summary"])
    ok = _plan([_ask("W1", 80, 3)], cache, CVX_HOLD, mirror_gt=True, independent=True)
    assert ok["summary"]["limited"] is False


def test_the_holder_is_not_a_pseudo_allocation_from_grow_today():
    # Grow Today's own sized pick is NOT a holder (it has no email): only real allocations.
    cache = _gt_cache([("GT1", 90, 30)])
    plan = _plan([_ask("W1", 80, 24)], cache)
    assert plan["summary"]["holders"] == []


# ───────────────────────── _gt_result (WatchlistGtSizedNoteBlind) ───────────

def _gt_entry(status, **kw):
    e = {"status": status, "shares": None, "dollars": None, "uncapped_shares": None,
         "reason": None}
    e.update(kw)
    return e


def test_gt_result_sized_keeps_the_sized_note():
    for st in (daily_budget.SIZED, daily_budget.BUDGET_PARTIAL, daily_budget.BUDGET_RESERVED,
               daily_budget.PASSTHROUGH, None):
        r = bv._gt_result(_ps(24), _gt_entry(st, shares=10), False, False)
        assert r["status"] == "grow_today" and r["ps"] is None
        assert r["note"] == bv.GROW_TODAY_SIZED_NOTE
    r = bv._gt_result(_ps(24), None, False, False)
    assert r["note"] == bv.GROW_TODAY_SIZED_NOTE


def test_gt_result_exhausted_says_not_sized():
    r = bv._gt_result(_ps(24), _gt_entry(daily_budget.BUDGET_EXHAUSTED), False, False)
    assert r["status"] == "grow_today" and r["ps"] is None
    assert r["note"].startswith(bv.GROW_TODAY_UNSIZED_PREFIX + "Not sized:")
    assert bv.GROW_TODAY_UNSIZED_PREFIX == "In Grow Today today. "
    assert r["note"] == bv.GROW_TODAY_UNSIZED_PREFIX + bv._exhausted_note(False, None)


def test_gt_result_floor_cut_reads_the_floor_and_the_floor_fields_ride():
    e = _gt_entry(daily_budget.BUDGET_EXHAUSTED, exhausted_by="remainder_floor",
                  floor_shares=4, uncapped_shares=24)
    r = bv._gt_result(_ps(24), e, False, False)
    assert r["status"] == "grow_today" and r["ps"] is None
    assert r["note"] == bv.GROW_TODAY_UNSIZED_PREFIX + bv._exhausted_note(False, e)
    assert "4 of its 24 shares" in r["note"]
    assert (r["exhausted_by"], r["floor_shares"], r["uncapped_shares"]) == (
        "remainder_floor", 4, 24)


def test_gt_result_called_exhausted_reads_called():
    e = _gt_entry(daily_budget.BUDGET_EXHAUSTED, reason="net capital is at or below zero")
    r = bv._gt_result(_ps(24), e, True, False)
    assert r["note"] == bv.GROW_TODAY_UNSIZED_PREFIX + bv._exhausted_note(True, e)


def test_gt_result_unknown_reads_size_withheld():
    e = _gt_entry(daily_budget.BUDGET_UNKNOWN, reason="the trade log couldn't be read")
    r = bv._gt_result(_ps(24), e, False, False)
    assert r["status"] == "grow_today" and r["ps"] is None
    assert r["note"].startswith(bv.GROW_TODAY_UNSIZED_PREFIX + "Size withheld")
    assert "the trade log couldn't be read" in r["note"]


def test_the_mirror_branch_is_unchanged():
    e = _gt_entry(daily_budget.BUDGET_EXHAUSTED)
    r = bv._gt_result(_ps(24), e, False, True)
    assert r["status"] == daily_budget.BUDGET_EXHAUSTED
    assert not r["note"].startswith(bv.GROW_TODAY_UNSIZED_PREFIX)


def test_watchlist_plan_for_a_gt_ticker_that_was_exhausted_says_so_end_to_end():
    cache = _gt_cache([("GT1", 90, 40), ("GT2", 80, 24)])     # GT1 takes all 4,000
    assert cache["per_ticker"]["GT2"]["status"] == "budget_exhausted"
    plan = _plan([_ask("GT2", 80, 24)], cache)
    r = plan["results"]["GT2"]
    assert r["status"] == "grow_today"
    assert r["note"].startswith("In Grow Today today. Not sized:")
    assert "Sized in Grow Today" not in r["note"]


def test_watchlist_plan_for_a_gt_ticker_that_was_sized_keeps_the_sized_note():
    cache = _gt_cache([("GT1", 90, 10)])
    r = _plan([_ask("GT1", 90, 10)], cache)["results"]["GT1"]
    assert r["note"] == bv.GROW_TODAY_SIZED_NOTE


# ───────────────────────── app.py wiring pins ───────────────────────────────

def _app_source():
    import pathlib
    return (pathlib.Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")


def test_app_calls_held_by_caption_once_per_surface_after_the_status_line():
    src = _app_source()
    assert src.count("_budget_view.held_by_caption(") == 3
    for cache_expr in ("_bud_cache", '_an_bplan["summary"]', '_wl_bplan["summary"]'):
        assert f"_budget_view.held_by_caption({cache_expr})" in src
    # each one sits right after its block's status-line caption
    for status_var in ("_bl.replace", "_an_bl.replace", "_wl_bl.replace"):
        i = src.index(f"st.caption({status_var}")
        assert "held_by_caption(" in src[i:i + 400]


def test_app_no_longer_reads_the_second_allocations_table():
    src = _app_source()
    assert "load_budget_allocation_times_or_none" not in src
    assert "_wl_alloc_times" not in src
    import re
    assert re.search(r"emailed_then_held_line\(\s*_wr,\s*_wl_alloc_map\s*\)", src)


# ── clock_et (BuyWindowSplit 1c): the one ET clock formatter ───────────────────

def test_clock_et_formats_an_aware_datetime_in_new_york_across_dst():
    import pytz
    et = pytz.timezone("America/New_York")
    assert br.clock_et(et.localize(datetime.datetime(2026, 12, 4, 9, 45))) == "9:45 AM"
    assert br.clock_et(et.localize(datetime.datetime(2027, 3, 16, 10, 45))) == "10:45 AM"
    assert br.clock_et(et.localize(datetime.datetime(2026, 12, 4, 0, 5))) == "12:05 AM"
    assert br.clock_et(et.localize(datetime.datetime(2026, 12, 4, 12, 0))) == "12:00 PM"
    assert br.clock_et(et.localize(datetime.datetime(2026, 12, 4, 15, 30))) == "3:30 PM"
    # a UTC instant converts: 14:45 UTC is 9:45 EST and 10:45 EDT
    assert br.clock_et(datetime.datetime(2026, 12, 4, 14, 45, tzinfo=datetime.timezone.utc)) == "9:45 AM"
    assert br.clock_et(datetime.datetime(2026, 7, 6, 14, 45, tzinfo=datetime.timezone.utc)) == "10:45 AM"


def test_clock_et_rejects_a_naive_datetime_rather_than_guess_a_zone():
    with pytest.raises(Exception):
        br.clock_et(datetime.datetime(2026, 12, 4, 9, 45))

"""D1 C1 (docs/plans/falling-name-hold.md; spec c:/tmp/planner_1229/d1_c1_build_spec.md): the
own-chart BUY hold, pure module `stock_analyzer.own_chart_hold` (UNWIRED in C1).

A new entry is held while the name's OWN chart reads EXIT with no benchmark: the drop from the
63-bar high is at or past the ATR-scaled EXIT floor AND the price is under its 50-day average
(`exit_advisor.classify_deterioration_tier` with rel_strength 0.0, so TRIM can never fire).
Owner Q1 = variant (a), "the line": the hold lifts at the first price where the read is no
longer EXIT. Everything is read from COMPLETED daily bars before the as_of ET day.

No network, no DB, no live clock, no benchmark.
"""
from __future__ import annotations

import copy
import inspect
import math
import os
import subprocess
import sys
from datetime import date

import pandas as pd
import pytest

from stock_analyzer import constants as C
from stock_analyzer import exit_advisor as xa
from stock_analyzer import own_chart_hold as och

AS_OF = date(2026, 12, 28)        # a Monday
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ── helpers ──────────────────────────────────────────────────────────────────
def _frame(closes, end="2026-12-24", hi=0.5, lo=0.5, tz=None):
    idx = pd.bdate_range(end=end, periods=len(closes))
    if tz:
        idx = idx.tz_localize(tz)
    c = pd.Series(list(closes), index=idx, dtype=float)
    return pd.DataFrame({"Open": c, "High": c + hi, "Low": c - lo, "Close": c})


def _stats(sma=92.0, peak=100.0, atr=1.0, **kw):
    s = {"state": "ok", "why": None, "sma": sma, "peak": peak, "peak_session": "2026-10-01",
         "atr": atr, "below_ma_count": 3, "n_bars": 70, "as_of": "2026-12-28"}
    s.update(kw)
    return s


def _ceil_cent(x):
    return math.ceil(round(x * 100, 6)) / 100


def _hold_bundle(asset_type=None):
    """Flat 100 for 70 sessions (SMA50 100, peak 100, ATR 1.0) read at 85: 15% under the high,
    under the average, floor 12 -> EXIT hold; clears at 88.01."""
    b = {"df": _frame([100.0] * 70), "current_price": 85.0}
    if asset_type is not None:
        b["asset_type"] = asset_type
    return b


# ── EXIT boundary ────────────────────────────────────────────────────────────
def test_exit_boundary_at_the_floor_holds_one_cent_inside_clears():
    s = _stats(sma=92.0, peak=100.0, atr=1.0)             # floor 12.0 (ATR% ~1.1)
    at = och.decide(s, 88.00)
    assert at["state"] == "hold" and at["tier"] == xa.EXIT
    assert math.isclose(at["dd_pct"], 12.0) and math.isclose(at["exit_floor"], 12.0)
    inside = och.decide(s, 88.01)
    assert inside["state"] == "clear" and inside["tier"] == xa.WATCH


def test_price_equal_to_the_average_with_a_deep_drop_is_clear():
    s = _stats(sma=88.0, peak=100.0, atr=1.0)
    d = och.decide(s, 88.0)                                # dd 12.0, but not UNDER the average
    assert d["state"] == "clear"
    assert och.decide(s, 87.99)["state"] == "hold"


def test_a_shallow_drop_under_the_average_is_clear():
    d = och.decide(_stats(sma=100.0, peak=100.0, atr=1.0), 95.0)    # dd 5: under WATCH even
    assert d["state"] == "clear" and d["tier"] is None


# ── floor clamp ──────────────────────────────────────────────────────────────
def test_floor_low_atr_reads_the_base_12():
    d = och.decide(_stats(sma=95.0, peak=100.0, atr=1.0), 80.0)
    assert d["state"] == "hold" and d["exit_floor"] == C.DETERIORATION_EXIT_DD_PCT


def test_floor_high_atr_reads_the_20_ceiling():
    d = och.decide(_stats(sma=95.0, peak=100.0, atr=10.0), 75.0)     # ATR% 13.3 -> 46.7 -> 20
    assert d["state"] == "hold" and d["exit_floor"] == C.DETERIORATION_EXIT_DD_CEILING


def test_floor_mid_atr_is_3_5_times_atr_pct():
    d = och.decide(_stats(sma=95.0, peak=100.0, atr=4.0), 80.0)      # ATR% 5.0 -> 17.5
    assert d["state"] == "hold"
    assert math.isclose(d["exit_floor"], C.DETERIORATION_ATR_MULT_EXIT * 5.0)
    # at 84.00 the floor is 3.5 x 4.76 = 16.7 and the drop is 16.0 -> clear
    assert och.decide(_stats(sma=95.0, peak=100.0, atr=4.0), 84.0)["state"] == "clear"


# ── clear_price (variant a) ──────────────────────────────────────────────────
def test_clear_price_worked_example_is_88_01():
    s = _stats(sma=92.0, peak=100.0, atr=1.0)
    assert och.clear_price(s, 80.0) == 88.01
    assert och.decide(s, 80.0)["clear_price"] == 88.01


@pytest.mark.parametrize("sma", [86.0, 92.0, 95.5, 120.0])
@pytest.mark.parametrize("peak", [100.0, 150.0])
@pytest.mark.parametrize("atr", [0.5, 2.0, 4.0, 8.0])
def test_clear_price_invariant_over_a_grid(sma, peak, atr):
    s = _stats(sma=sma, peak=peak, atr=atr)
    ceil = _ceil_cent(sma)
    checked = 0
    for k in range(1000, int(sma * 100), 137):             # whole-cent prices under the average
        price = k / 100
        if och.decide(s, price)["state"] != "hold":
            continue
        checked += 1
        p = och.clear_price(s, price)
        assert p is not None and p > price and p <= ceil + 1e-9
        assert och.decide(s, p)["state"] != "hold"
        if p - 0.01 >= price:
            assert och.decide(s, round(p - 0.01, 2))["state"] == "hold"
    assert checked > 0


def test_clear_price_when_the_average_comes_first_is_the_average():
    s = _stats(sma=85.0, peak=100.0, atr=1.0)              # the 12% line (88) sits above the average
    d = och.decide(s, 84.0)
    assert d["state"] == "hold" and d["clear_price"] == _ceil_cent(85.0) == 85.0
    t = och.hold_text(d, "XYZ")
    assert "50-day average" in t["clears_when"] and "85.00" in t["clears_when"]


def test_clear_price_for_a_non_cent_price_starts_above_it():
    s = _stats(sma=92.0, peak=100.0, atr=1.0)
    p = och.clear_price(s, 87.996)
    assert p == 88.01


def test_clear_price_is_none_unless_a_hold_or_atr_unknown():
    s = _stats()
    assert och.clear_price(s, 95.0) is None                # clear: nothing to state
    assert och.clear_price(_stats(atr=None), 70.0) is None  # hold, but the band can't be stated
    assert och.clear_price("junk", 70.0) is None


def test_clear_price_bisection_is_not_a_cent_scan(monkeypatch):
    s = _stats(sma=10000.0, peak=11000.0, atr=1.0)         # about a million cents to the average
    calls = []
    real = och._decide

    def counting(stats, price):
        calls.append(price)
        return real(stats, price)

    monkeypatch.setattr(och, "_decide", counting)
    p = och.clear_price(s, 9000.0)
    assert p is not None and len(calls) < 60


# ── no benchmark / TRIM is never returned ────────────────────────────────────
def test_no_benchmark_parameter_exists():
    for fn in (och.read, och.decide, och.clear_price, och.entry_result, och.hold_text):
        names = " ".join(inspect.signature(fn).parameters).lower()
        for bad in ("spy", "bench", "rel", "market"):
            assert bad not in names, (fn.__name__, names)


def test_trim_is_never_returned_over_a_grid():
    for sma in (80.0, 92.0, 120.0):
        for peak in (100.0, 130.0):
            for atr in (None, 0.3, 1.0, 3.0, 6.0, 20.0):
                s = _stats(sma=sma, peak=peak, atr=atr)
                for price in (20.0, 55.0, 70.0, 80.0, 88.0, 92.0, 99.0, 120.0):
                    d = och.decide(s, price)
                    assert d["tier"] != xa.TRIM and d["state"] in ("hold", "clear", "unread")
                    # the scalar core itself: rel_strength 0.0 can never reach TRIM
                    atr_pct = (atr or 0.0) / price * 100
                    dd = max(0.0, (peak - price) / peak * 100)
                    tier = xa.classify_deterioration_tier(
                        dd_from_peak_pct=dd, atr_pct=atr_pct, trend_broken_now=price < sma,
                        below_ma_count=3, rel_strength=0.0, price=price, avg_cost=price,
                        dollar_pnl=0.0, age_days=None)
                    assert tier != xa.TRIM


# ── young / unread ───────────────────────────────────────────────────────────
def test_read_49_bars_is_young_50_is_ok():
    n = C.DETERIORATION_TREND_MA
    young = och.read(_frame([100.0] * (n - 1)), AS_OF)
    assert young["state"] == "young" and young["n_bars"] == n - 1
    ok = och.read(_frame([100.0] * n), AS_OF)
    assert ok["state"] == "ok" and ok["n_bars"] == n
    assert och.decide(young, 50.0)["state"] == "young"


def test_read_unread_inputs():
    good = _frame([100.0] * 60)
    assert och.read(None, AS_OF) == {**och.read(None, AS_OF), "state": "unread", "why": "no_history"}
    assert och.read("not a frame", AS_OF)["state"] == "unread"
    assert och.read(pd.DataFrame(), AS_OF)["state"] == "unread"
    assert och.read(good.drop(columns=["Close"]), AS_OF)["why"] == "no_history"
    assert och.read(good.drop(columns=["High"]), AS_OF)["why"] == "no_history"
    assert och.read(good.drop(columns=["Low"]), AS_OF)["why"] == "no_history"
    assert och.read(good, None)["why"] == "no_as_of"
    # zero COMPLETED bars (every bar is on or after as_of) is unread, not young
    zero = och.read(good, date(2020, 1, 1))
    assert zero["state"] == "unread" and zero["why"] == "no_history"


def test_decide_price_must_be_finite_positive():
    s = _stats()
    for bad in (None, 0, -5, float("nan"), float("inf"), "x", True):
        d = och.decide(s, bad)
        assert d["state"] == "unread" and d["why"] == "no_price", bad
        assert d["clear_price"] is None


def test_decide_non_dict_stats_is_unread():
    for bad in (None, "x", 5, [], {"state": "unread", "why": "no_history"}):
        assert och.decide(bad, 90.0)["state"] == "unread"


def test_atr_unknown_band_is_unread_with_no_clear_price():
    s = _stats(sma=92.0, peak=100.0, atr=None)
    d = och.decide(s, 85.0)                                # dd 15: in [12, 20), under the average
    assert d["state"] == "unread" and d["why"] == "no_atr" and d["clear_price"] is None


def test_atr_unknown_deep_drop_under_the_average_holds_without_a_number():
    s = _stats(sma=92.0, peak=100.0, atr=None)
    d = och.decide(s, 70.0)                                # dd 30 >= the 20 ceiling
    assert d["state"] == "hold" and d["tier"] == xa.EXIT
    assert d["exit_floor"] is None and d["clear_price"] is None
    t = och.hold_text(d, "XYZ")
    assert t["reason"].endswith("clears when its daily price history can be read")
    assert "20.0%" in t["clears_when"] or "can be read" in t["clears_when"]


def test_atr_unknown_boundaries_around_the_ceiling():
    s = _stats(sma=92.0, peak=100.0, atr=None)
    assert och.decide(s, 80.0)["state"] == "hold"           # dd 20.0: the ceiling is >=
    assert och.decide(s, 80.01)["state"] == "unread"        # dd 19.99


def test_atr_unknown_above_the_average_or_shallow_is_clear():
    s = _stats(sma=92.0, peak=100.0, atr=None)
    assert och.decide(s, 95.0)["state"] == "clear"          # price >= average
    assert och.decide(s, 92.0)["state"] == "clear"
    assert och.decide(s, 90.0)["state"] == "clear"          # dd 10 < the 12 base, WATCH at most


# ── completed bars only ──────────────────────────────────────────────────────
def test_a_partial_bar_dated_as_of_changes_nothing():
    base = _frame([100.0] * 60, end="2026-12-24")
    extra = pd.DataFrame({"Open": [500.0], "High": [900.0], "Low": [1.0], "Close": [500.0]},
                         index=pd.DatetimeIndex([pd.Timestamp(AS_OF)]))
    with_today = pd.concat([base, extra])
    assert och.read(with_today, AS_OF) == och.read(base, AS_OF)
    crash = pd.DataFrame({"Open": [1.0], "High": [1.0], "Low": [1.0], "Close": [1.0]},
                         index=pd.DatetimeIndex([pd.Timestamp(AS_OF)]))
    assert och.read(pd.concat([base, crash]), AS_OF) == och.read(base, AS_OF)


# ── time context (R7 F6, real behaviour) ─────────────────────────────────────
def test_saturday_reads_the_same_bars_as_monday_pre_open():
    df = _frame([100.0] * 59 + [120.0], end="2026-12-18")          # Friday 12-18 is the last bar
    sat, mon = och.read(df, date(2026, 12, 19)), och.read(df, date(2026, 12, 21))
    sat.pop("as_of"), mon.pop("as_of")
    assert sat == mon and sat["peak"] == 120.0


def test_friday_after_close_differs_from_saturday_when_fridays_bar_moves_the_peak():
    df = _frame([100.0] * 59 + [120.0], end="2026-12-18")
    fri, sat = och.read(df, date(2026, 12, 18)), och.read(df, date(2026, 12, 19))
    assert fri["peak"] == 100.0 and sat["peak"] == 120.0           # Friday's own bar is excluded
    assert fri["n_bars"] == 59 and sat["n_bars"] == 60
    assert not math.isclose(fri["sma"], sat["sma"])


def test_holiday_visit_2026_12_25_includes_the_half_day_bar():
    days = pd.bdate_range(end="2026-12-24", periods=60)            # Christmas has no bar
    c = pd.Series([100.0] * 59 + [120.0], index=days)
    df = pd.DataFrame({"Open": c, "High": c + 0.5, "Low": c - 0.5, "Close": c})
    for as_of in (date(2026, 12, 25), date(2026, 12, 26), date(2026, 12, 28)):
        r = och.read(df, as_of)
        assert r["state"] == "ok" and r["peak"] == 120.0 and r["peak_session"] == "2026-12-24"
        assert math.isclose(r["sma"], (49 * 100.0 + 120.0) / 50)
    assert och.read(df, date(2026, 12, 24))["peak"] == 100.0       # the 12-24 bar excluded


def test_dst_monday_with_a_utc_indexed_frame_keeps_friday_and_drops_the_as_of_bar():
    days = pd.bdate_range(end="2027-03-15", periods=60)
    closes = [100.0] * 58 + [120.0, 150.0]                         # Fri 03-12 = 120, Mon 03-15 = 150
    stamps = [pd.Timestamp(f"{d.date()} 09:30").tz_localize("America/New_York").tz_convert("UTC")
              for d in days]
    c = pd.Series(closes, index=pd.DatetimeIndex(stamps))
    df = pd.DataFrame({"Open": c, "High": c + 0.5, "Low": c - 0.5, "Close": c})
    r = och.read(df, date(2027, 3, 15))
    assert r["n_bars"] == 59 and r["peak"] == 120.0 and r["peak_session"] == "2027-03-12"
    assert och.read(df, date(2027, 3, 16))["peak"] == 150.0        # next day it is completed


# ── F8: the unrounded ATR ────────────────────────────────────────────────────
def test_sub_5_dollar_name_floor_uses_the_unrounded_atr():
    df = _frame([2.0] * 70, hi=0.03745, lo=0.03745)                # true range 0.0749 every bar
    st = och.read(df, AS_OF)
    assert st["state"] == "ok" and math.isclose(st["atr"], 0.0749, rel_tol=1e-9)
    assert st["atr"] != round(st["atr"], 2)
    peak = 2.0 / 0.875                                             # price 2.00 is 12.5% under it
    raw = dict(st, sma=2.5, peak=peak)
    rounded = dict(raw, atr=round(st["atr"], 2))                   # what atr_stop_loss would give
    d_raw, d_rounded = och.decide(raw, 2.0), och.decide(rounded, 2.0)
    assert d_raw["exit_floor"] > 13.0 and d_raw["state"] == "clear"
    assert d_rounded["exit_floor"] < 12.5 and d_rounded["state"] == "hold"


def test_read_atr_unknown_when_the_range_columns_are_empty():
    df = _frame([100.0] * 70)
    df["High"] = float("nan")
    df["Low"] = float("nan")
    st = och.read(df, AS_OF)
    assert st["state"] == "ok" and st["atr"] is None


# ── read(): the numbers ──────────────────────────────────────────────────────
def test_read_sma_peak_session_and_below_ma_count():
    closes = [100.0] * 60 + [110.0, 110.0, 90.0, 90.0, 90.0]
    st = och.read(_frame(closes, end="2026-12-24"), AS_OF)
    assert st["state"] == "ok" and st["n_bars"] == 65 and st["peak"] == 110.0
    days = pd.bdate_range(end="2026-12-24", periods=65)
    assert st["peak_session"] == days[60].date().isoformat()       # FIRST bar at the peak
    assert math.isclose(st["sma"], sum(closes[-50:]) / 50)
    assert st["below_ma_count"] == 3 and st["as_of"] == "2026-12-28"


def test_read_peak_window_is_the_last_63_bars():
    closes = [200.0] + [100.0] * 69                                # the 200 is 70 bars back
    assert och.read(_frame(closes), AS_OF)["peak"] == 100.0
    closes = [200.0] + [100.0] * 62                                # exactly 63 bars back is in
    assert och.read(_frame(closes), AS_OF)["peak"] == 200.0


def test_read_is_json_safe():
    import json
    st = och.read(_frame([100.0] * 70), AS_OF)
    json.dumps(st)
    json.dumps(och.decide(st, 85.0))
    json.dumps(och.read(None, AS_OF))


# ── the constant ─────────────────────────────────────────────────────────────
def test_hold_tier_constant_is_exit_or_none_only():
    assert C.ENTRY_DETERIORATION_HOLD_TIER in ("EXIT", None)
    assert C.ENTRY_DETERIORATION_HOLD_TIER == "EXIT"               # live (owner D1 2026-12-28)


def test_retired_constant_never_holds(monkeypatch):
    monkeypatch.setattr(C, "ENTRY_DETERIORATION_HOLD_TIER", None)
    for bundle in (_hold_bundle(), _hold_bundle("etf"), {"df": None}, None, "junk", {}):
        assert och.entry_result(bundle, AS_OF) is None
    s = _stats(atr=None)
    for price in (10.0, 70.0, 85.0, 91.0, 95.0, 120.0):
        assert och.decide(s, price)["state"] != "hold"
    assert och.decide(_stats(), 80.0)["state"] != "hold"


def test_as_of_none_is_not_wired():
    assert och.entry_result(_hold_bundle(), None) is None


# ── entry_result: shapes ─────────────────────────────────────────────────────
def test_entry_result_hold_shape_for_a_stock():
    h = och.entry_result(_hold_bundle("stock"), AS_OF)
    assert h["kind"] == "hold" and h["check"] == och.CHECK_HOLD == "deterioration"
    assert h["gate_id"] is None
    assert math.isclose(h["gate_value"], 15.0) and math.isclose(h["gate_threshold"], 12.0)
    assert h["clear_price"] == 88.01
    assert h["asset"] == "stock" and "same_check" not in h
    for k in ("reason", "clears_when", "banner_title", "banner_body"):
        assert isinstance(h[k], str) and h[k]
    assert h["banner_title"] == "Not a buy today — its own chart reads EXIT"


def test_entry_result_etf_hold_carries_the_marker_and_no_same_check():
    h = och.entry_result(_hold_bundle("etf"), AS_OF)
    assert h["kind"] == "hold" and h["asset"] == "etf" and h["same_check"] is None


def test_entry_result_missing_asset_type_reads_stock():
    assert och.entry_result(_hold_bundle(), AS_OF)["asset"] == "stock"


def test_entry_result_young_is_a_passed_note():
    b = {"df": _frame([100.0] * 49), "current_price": 50.0}
    r = och.entry_result(b, AS_OF)
    assert r["kind"] == "passed" and r["check"] == "deterioration" and r["young"] is True
    assert r["detail"] == ("fewer than 50 completed sessions, so the 50-day own-chart check "
                           "doesn't apply")


def test_entry_result_unread_is_an_abstention_hold():
    for bundle, why in (({"df": None, "current_price": 90.0}, "no daily price history"),
                        ({"df": _frame([100.0] * 70), "current_price": None}, "no current price"),
                        (None, "no daily price history"),
                        ({"df": _frame([100.0] * 70).drop(columns=["Close"]),
                          "current_price": 90.0}, "no daily price history")):
        r = och.entry_result(bundle, AS_OF)
        assert r["kind"] == "hold" and r["check"] == och.CHECK_UNREAD == "deterioration_unread"
        assert r["gate_id"] is None and why in r["reason"]
        assert r["reason"].startswith("its own chart couldn't be read (")
        assert "re-checked every time you open this page" in r["clears_when"]


def test_entry_result_unread_when_the_atr_band_cannot_be_read():
    df = _frame([100.0] * 70)
    df["High"] = float("nan")
    df["Low"] = float("nan")
    r = och.entry_result({"df": df, "current_price": 85.0}, AS_OF)        # dd 15, under the average
    assert r["check"] == "deterioration_unread" and "ATR" in r["reason"]


def test_entry_result_clear_is_a_passed_note_with_the_measured_fact():
    b = {"df": _frame([100.0] * 70), "current_price": 90.0}               # dd 10: under the 12 line
    r = och.entry_result(b, AS_OF)
    assert r["kind"] == "passed" and r["check"] == "deterioration" and "young" not in r
    assert "10.0%" in r["detail"] and "12.0%" in r["detail"]
    above = och.entry_result({"df": _frame([100.0] * 70), "current_price": 105.0}, AS_OF)
    assert above["kind"] == "passed" and "50-day average" in above["detail"]


def test_entry_result_never_raises_on_garbage():
    junk = [None, "x", 5, [], {}, {"df": "x"}, {"df": pd.DataFrame(), "current_price": 1},
            {"df": _frame([100.0] * 70), "current_price": "abc"},
            {"df": _frame([100.0] * 70), "current_price": float("inf")},
            {"df": _frame([100.0] * 70), "current_price": float("nan")},
            {"df": _frame([100.0] * 70), "current_price": -3},
            {"df": _frame([100.0] * 70).astype({"Close": object}).assign(Close="a"),
             "current_price": 80.0}]
    for b in junk:
        for as_of in (AS_OF, None, "2026-12-28", 5):
            r = och.entry_result(b, as_of)
            assert r is None or r["kind"] in ("hold", "passed")
    for stats in (None, "x", {}, {"state": "ok"}, {"state": "ok", "sma": "a", "peak": None}):
        for price in (None, "x", float("inf"), 5.0):
            assert och.decide(stats, price)["state"] in ("hold", "clear", "unread", "young")
            och.clear_price(stats, price)
    for d in (None, "x", {}, {"state": "hold"}, {"state": "hold", "price": "a"}):
        t = och.hold_text(d, "XYZ")
        assert set(t) == {"reason", "clears_when", "banner_title", "banner_body"}
    assert och.read(object(), object())["state"] == "unread"


# ── text ─────────────────────────────────────────────────────────────────────
def test_reason_ends_with_the_clearing_clause_and_matches_clear_price():
    h = och.entry_result(_hold_bundle(), AS_OF)
    assert h["reason"] == ("own chart reads EXIT (15.0% below its 3-month high, under its "
                           "50-day average); clears at or above about 88.01")
    assert f"{h['clear_price']:.2f}" in h["reason"] and h["reason"].endswith("88.01")
    assert "88.01 (+3.5%)" in h["clears_when"] and "12.0% EXIT line" in h["clears_when"]
    assert "the level moves with each session's close" in h["clears_when"]


def test_banner_body_is_the_reason_only():
    h = och.entry_result(_hold_bundle(), AS_OF)
    assert h["banner_body"] == h["reason"]
    assert "clears when" not in h["banner_body"].lower()


@pytest.mark.parametrize("asset", [None, "stock", "etf"])
def test_no_dollar_or_bold_in_any_text_field(asset):
    cases = [och.entry_result(_hold_bundle(asset), AS_OF),
             och.entry_result({"df": _frame([100.0] * 70), "current_price": 90.0}, AS_OF),
             och.entry_result({"df": _frame([100.0] * 49), "current_price": 40.0}, AS_OF),
             och.entry_result({"df": None, "current_price": 40.0}, AS_OF)]
    d = och.decide(_stats(atr=None), 70.0)
    cases.append(och.hold_text(d, "XYZ"))
    cases.append(och.hold_text(och.decide(_stats(sma=85.0), 84.0), "XYZ"))
    for r in cases:
        for k, v in r.items():
            if isinstance(v, str):
                assert "$" not in v and "**" not in v, (k, v)


def test_ceiling_floor_text_names_the_20_ceiling_when_the_floor_is_unknown():
    d = och.decide(_stats(sma=92.0, peak=100.0, atr=None), 70.0)
    t = och.hold_text(d, "XYZ")
    assert t["clears_when"].startswith("its daily price history")
    assert "can be read" in t["reason"]


# ── purity ───────────────────────────────────────────────────────────────────
def test_inputs_are_not_mutated():
    df = _frame([100.0] * 70)
    before = df.copy(deep=True)
    stats = och.read(df, AS_OF)
    stats_before = copy.deepcopy(stats)
    bundle = {"df": df, "current_price": 85.0, "asset_type": "etf"}
    bundle_before = {k: v for k, v in bundle.items() if k != "df"}
    och.read(df, AS_OF)
    d = och.decide(stats, 85.0)
    d_before = copy.deepcopy(d)
    och.clear_price(stats, 85.0)
    och.entry_result(bundle, AS_OF)
    och.hold_text(d, "XYZ")
    pd.testing.assert_frame_equal(df, before)
    assert stats == stats_before and d == d_before
    assert {k: v for k, v in bundle.items() if k != "df"} == bundle_before


def test_module_imports_cleanly_without_the_cycle_modules():
    code = ("import sys, stock_analyzer.own_chart_hold; "
            "bad = [m for m in ('stock_analyzer.entry_eligibility', 'stock_analyzer.entry_rr_hold', "
            "'stock_analyzer.budget_view', 'stock_analyzer.watchlist_advisor') "
            "if m in sys.modules]; "
            "assert not bad, bad")
    env = dict(os.environ, PYTHONPATH=_ROOT)
    out = subprocess.run([sys.executable, "-c", code], cwd=_ROOT, env=env,
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr


def test_exit_ceiling_keeps_clear_price_bisection_monotone():
    """`clear_price` bisects: it is exact only while hold(p) is monotone in the price. The Opus C1
    review (2026-12-29) proved that holds while the EXIT ceiling stays at or below 50% (an
    ATR-scaled floor above 50 could make the drop-minus-floor rise with the price). A change to
    DETERIORATION_EXIT_DD_CEILING past 50 must revisit `own_chart_hold.clear_price` first."""
    from stock_analyzer.constants import DETERIORATION_EXIT_DD_CEILING
    assert DETERIORATION_EXIT_DD_CEILING <= 50



# ── D1 C2 step 0: the wording pass (C1 Opus review carry-overs 1, 2, 4) ──────────────────────
def test_clears_line_names_the_exit_line_at_the_clear_price_not_todays():
    # peak 100, ATR 4: at 80 the line is 17.5%; it clears at 83.17 where the line is 16.8%
    s = _stats(sma=95.0, peak=100.0, atr=4.0)
    d = och.decide(s, 80.0)
    assert d["state"] == "hold" and math.isclose(d["exit_floor"], 17.5)
    assert d["clear_price"] == 83.17
    t = och.hold_text(d, "XYZ")
    assert "16.8% EXIT line" in t["clears_when"] and "17.5%" not in t["clears_when"]
    assert "83.17" in t["clears_when"]


def test_clears_line_names_the_ceiling_when_the_atr_is_missing_from_the_decision():
    d = {"dd_pct": 30.0, "price": 70.0, "clear_price": 85.0, "sma": 99.0, "exit_floor": 17.5}
    assert "20.0% EXIT line" in och.hold_text(d, "XYZ")["clears_when"]


def test_a_passed_drop_never_prints_equal_to_or_past_the_line():
    s = _stats(sma=100.0, peak=100.0, atr=1.0)               # line 12.0 (ATR% ~1)
    r = och.entry_result({"df": _frame([100.0] * 70), "current_price": 88.04}, AS_OF)
    assert r["kind"] == "passed" and "11.96%" in r["detail"]
    assert "12.0% EXIT line" in r["detail"]
    assert "12.0% below" not in r["detail"]
    # a drop that rounds clear of the line keeps one decimal
    r2 = och.entry_result({"df": _frame([100.0] * 70), "current_price": 90.0}, AS_OF)
    assert "10.0% below its 3-month high, under the 12.0% EXIT line" in r2["detail"]
    assert s["sma"] == 100.0


def test_the_average_is_named_by_the_decision_not_by_float_equality():
    # p* above the average by float noise would have named the line; the decision's own sma decides
    d = och.decide(_stats(sma=85.0, peak=100.0, atr=1.0), 84.0)
    assert "50-day average" in och.hold_text(d, "XYZ")["clears_when"]
    d2 = dict(d, sma=d["sma"] - 1e-9)                          # p* is still at or above the average
    assert "50-day average" in och.hold_text(d2, "XYZ")["clears_when"]
    d3 = dict(d, sma=d["sma"] + 5.0)                           # p* now sits under the average
    assert "EXIT line" in och.hold_text(d3, "XYZ")["clears_when"]


def test_clear_price_never_starts_past_the_price_on_float_noise():
    s = _stats(sma=92.0, peak=100.0, atr=1.0)
    for price in (88.0099999999, 87.9999999999, 87.996):
        p = och.clear_price(s, price)
        if p is not None:
            assert p > price and och.decide(s, p)["state"] != "hold"

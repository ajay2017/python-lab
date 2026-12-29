"""S3 MacroTrimRepeatsAfterLog: the macro pre-event trim is ONE trim per event, net of the
SELLs already logged in the event's window (owner decision Q1, 2026-12-29; spec
c:/tmp/lane_c/sell/s3_spec.md).

Pure unit tests of `stock_analyzer/macro_trim_pace.py` plus build-level tests through
`daily_briefing._review_list`. Every date case asserts its calendar premise with
`data.is_trading_day`, so a wrong assumption fails loudly (2027-01-01 is a Friday holiday,
2027-01-02 a Saturday, 2027-01-18 the MLK holiday, 2027-03-14 the DST change Sunday).
"""
import datetime
from datetime import date

import pandas as pd
import pytest

from stock_analyzer import concentration_trim
from stock_analyzer import daily_briefing as db
from stock_analyzer import data
from stock_analyzer import macro_affected
from stock_analyzer import macro_trim_pace as mtp
from stock_analyzer import macro_trim_target as mtt
from stock_analyzer.constants import (
    MACRO_AFFECTED_TRIM_REDUCTION_PP,
    MACRO_AFFECTED_TRIM_THRESHOLD_PCT,
    MACRO_BROAD_EXPOSURE_PCT,
    MACRO_IMMINENT_DAYS,
)
from stock_analyzer.macro_calendar import HIGH as MC_HIGH

pytestmark = pytest.mark.fast

_PP = MACRO_AFFECTED_TRIM_REDUCTION_PP
_AFF = {"Tech"}
_UNSET = object()

# The week the build-level tests live in: the event Wed 2027-01-20 follows the MLK holiday.
_TODAY = date(2027, 1, 19)       # Tuesday
_EV = date(2027, 1, 20)          # Wednesday


def _trading(*days):
    for d in days:
        assert data.is_trading_day(d), f"{d} ({d:%a}) is not a trading day"


def _closed(*days):
    for d in days:
        assert not data.is_trading_day(d), f"{d} ({d:%a}) is a trading day"


def _t(ticker, action, shares, price, d, hh=15, mm=0):
    """One journal row dated by ET day `d` (15:00 UTC is 10:00 / 11:00 ET, the same ET day)."""
    return {"ticker": ticker, "action": action, "shares": shares, "price": price,
            "traded_at": f"{d.isoformat()}T{hh:02d}:{mm:02d}:00+00:00"}


def _raw(ticker, action, shares, price, iso):
    return {"ticker": ticker, "action": action, "shares": shares, "price": price,
            "traded_at": iso}


def _frame(*rows):
    return pd.DataFrame(list(rows), columns=["ticker", "action", "shares", "price", "traded_at"])


def _sales(rows, ev, today, aff=_AFF, held=None):
    return mtp.sales_in_window(_frame(*rows), ev, today, aff, held if held is not None else
                               {"AAA": "Tech", "BBB": "Tech", "CCC": "Tech", "ZZZ": "Energy"})


# ---- the build-level book: Tech AAA / BBB / CCC at $100 a share, Energy ZZZ ----------------

def _book(aaa=1500.0, bbb=1500.0, ccc=1000.0, zzz=6000.0):
    vals = {"AAA": (aaa, "Tech", 60.0), "BBB": (bbb, "Tech", 65.0),
            "CCC": (ccc, "Tech", 70.0), "ZZZ": (zzz, "Energy", 70.0)}
    total = sum(v for v, _, _ in vals.values())
    rows = [{"Ticker": t, "Sector": sec, "Weight (%)": v / total * 100.0, "Score": sc,
             "Score Available": True, "Shares": v / 100.0, "Price": 100.0}
            for t, (v, sec, sc) in vals.items()]
    return pd.DataFrame(rows), total


def _ev(ev_date=_EV, name="CPI"):
    return {"date": ev_date.isoformat(), "impact": MC_HIGH, "category": "Inflation",
            "event": name, "affected_tickers": ["AAA", "BBB", "CCC"]}


def _act(kind, ticker, **kw):
    d = {"priority": "high", "icon": "x", "ticker": ticker, "kind": kind,
         "action": f"ACT — {kind}", "weight": None, "pnl_pct": None}
    d.update(kw)
    return d


def _build(monkeypatch, df, pv, trades=_UNSET, unread=False, act=(), events=None,
           today=_TODAY):
    monkeypatch.setattr("stock_analyzer.macro_calendar.affected_sectors", lambda _c: ["Tech"])
    monkeypatch.setattr(concentration_trim, "review_items", lambda *a, **k: [])
    kw = {}
    if trades is not _UNSET:
        kw["macro_trades"] = trades
    if unread:
        kw["macro_trades_unread"] = True
    items = db._review_list(df, [], events if events is not None else [_ev()], {}, today,
                            portfolio_value=pv, act_today=list(act), **kw)
    return [i for i in items if i.get("icon") == "🌐"]


def _one(monkeypatch, *a, **k):
    (item,) = _build(monkeypatch, *a, **k)
    return item


def test_fixture_sits_in_the_sized_trim_band():
    df, pv = _book()
    tech = float(df[df["Sector"] == "Tech"]["Weight (%)"].sum())
    assert MACRO_AFFECTED_TRIM_THRESHOLD_PCT < tech < MACRO_BROAD_EXPOSURE_PCT
    assert pv == 10_000.0
    _trading(_TODAY, _EV)
    _closed(date(2027, 1, 18))


# ---- 1: the event is on a Monday, the window opens the Friday before ---------------------

def test_monday_event_window_opens_the_friday_before_and_a_friday_sale_counts():
    ev, fri = date(2027, 1, 11), date(2027, 1, 8)
    assert ev.weekday() == 0 and MACRO_IMMINENT_DAYS == 3
    _trading(ev, fri)
    assert mtp.window_start(ev) == fri
    today = date(2027, 1, 9)                         # the Saturday visit: days_until = 2
    _closed(today)
    s = _sales([_t("AAA", "SELL", 4, 100.0, fri)], ev, today)
    assert s["sold_dollars"] == 400.0
    assert s["rows"] == [{"ticker": "AAA", "shares": 4.0, "session": fri}]


# ---- 2: the event is the first session after a holiday ----------------------------------

def test_event_after_a_holiday_window_skips_the_closed_days():
    ev = date(2027, 1, 20)                            # Wed; ev - 3 = Sun 01-17; Mon 01-18 is MLK
    _closed(date(2027, 1, 17), date(2027, 1, 18))
    _trading(date(2027, 1, 19), ev, date(2027, 1, 15))
    assert mtp.window_start(ev) == date(2027, 1, 19)
    s = _sales([_t("AAA", "SELL", 3, 100.0, date(2027, 1, 15)),       # Friday: before the window
                _t("BBB", "SELL", 2, 100.0, date(2027, 1, 19))], ev, date(2027, 1, 19))
    assert s["sold_dollars"] == 200.0 and [r["ticker"] for r in s["rows"]] == ["BBB"]


def test_event_after_new_years_day_window_opens_the_first_session_of_the_year():
    # The spec named "Fri 2027-01-02 after 01-01"; 01-02 is a Saturday, so the case is the Tuesday.
    ev = date(2027, 1, 5)
    _closed(date(2027, 1, 1), date(2027, 1, 2), date(2027, 1, 3))
    _trading(date(2026, 12, 31), date(2027, 1, 4), ev)
    assert mtp.window_start(ev) == date(2027, 1, 4)
    s = _sales([_t("AAA", "SELL", 3, 100.0, date(2026, 12, 31)),
                _t("BBB", "SELL", 2, 100.0, date(2027, 1, 4))], ev, date(2027, 1, 4))
    assert s["sold_dollars"] == 200.0 and [r["ticker"] for r in s["rows"]] == ["BBB"]


def test_a_non_date_event_has_no_window_and_no_sales_read():
    assert mtp.window_start("not a date") is None and mtp.window_start(None) is None
    assert _sales([_t("AAA", "SELL", 3, 100.0, _TODAY)], "garbage", _TODAY) is None


# ---- 3: a Saturday-dated sale counts on Friday ------------------------------------------

def test_saturday_dated_sale_counts_on_friday_inside_the_window():
    ev, fri, sat, sun = date(2027, 1, 11), date(2027, 1, 8), date(2027, 1, 9), date(2027, 1, 10)
    _trading(fri)
    _closed(sat, sun)
    assert mtp.window_start(ev) == fri
    s = _sales([_t("AAA", "SELL", 4, 100.0, sat)], ev, sun)
    assert s["sold_dollars"] == 400.0 and s["rows"][0]["session"] == fri


def test_saturday_dated_sale_is_out_when_friday_is_before_the_window():
    ev, fri, sat = date(2027, 1, 20), date(2027, 1, 15), date(2027, 1, 16)
    _trading(fri)
    _closed(sat)
    assert mtp.window_start(ev) == date(2027, 1, 19)          # Friday 01-15 is before it
    s = _sales([_t("AAA", "SELL", 4, 100.0, sat)], ev, date(2027, 1, 19))
    assert s["sold_dollars"] == 0.0 and s["rows"] == []


# ---- 4: a sale logged a day late ---------------------------------------------------------

def test_a_late_logged_sale_dated_before_the_window_does_not_count_inside_one_does():
    ev = _EV
    before, inside = date(2027, 1, 14), date(2027, 1, 19)
    _trading(before, inside)
    ws = mtp.window_start(ev)
    assert before < ws <= inside
    s = _sales([_t("AAA", "SELL", 5, 100.0, before),          # logged late, dated before
                _t("BBB", "SELL", 1, 100.0, inside)], ev, _TODAY)
    assert s["sold_dollars"] == 100.0 and [r["ticker"] for r in s["rows"]] == ["BBB"]


def test_a_sale_dated_after_todays_session_does_not_count_yet():
    # A forward-dated row (a mis-dated import) is not today's sale.
    s = _sales([_t("AAA", "SELL", 5, 100.0, date(2027, 1, 20))], _EV, _TODAY)
    assert s["sold_dollars"] == 0.0


# ---- 5: the same-session rebuild invariant ----------------------------------------------

def test_rebuild_after_a_sale_covering_the_rest_sizes_no_second_trim(monkeypatch):
    df0, pv0 = _book()
    first = _one(monkeypatch, df0, pv0, trades=_frame())
    a = first["action"]
    assert a["type"] == "PROTECTIVE_TRIM" and a["trim_ticker"] == "AAA" and a["trim_shares"] == 5
    assert "pace" not in a                                   # nothing logged: the card as before

    # The owner follows it: 5 AAA at $100 logged today. The book shrinks by the same dollars.
    sale = _t("AAA", "SELL", 5, 100.0, _TODAY)
    df1, pv1 = _book(aaa=1000.0)
    assert pv1 == 9_500.0
    second = _one(monkeypatch, df1, pv1, trades=_frame(sale))
    assert second["action"]["type"] == "WATCH" and second["action"]["pace"] == "done"
    assert "No further pre-event trim before CPI (2027-01-20)" in second["why"]
    assert "AAA 5 shares" in second["why"] and "≈$500" in second["why"]
    # and again once more sales land: still no card, never a bigger one
    more = _frame(sale, _t("BBB", "SELL", 1, 100.0, _TODAY))
    df2, pv2 = _book(aaa=1000.0, bbb=1400.0)
    third = _one(monkeypatch, df2, pv2, trades=more)
    assert third["action"]["type"] == "WATCH" and third["action"]["pace"] == "done"


def test_a_part_sale_leaves_a_smaller_trim_that_says_it_is_the_rest(monkeypatch):
    df, pv = _book(aaa=1300.0)                               # 2 AAA already sold
    item = _one(monkeypatch, df, pv, trades=_frame(_t("AAA", "SELL", 2, 100.0, _TODAY)))
    a = item["action"]
    assert a["type"] == "PROTECTIVE_TRIM" and a["trim_ticker"] == "AAA"
    assert a["trim_shares"] == 3 and a["pace"] == "rest" and a["pace_sold_dollars"] == 200.0
    pn = mtp.net(_PP, pv, _sales([_t("AAA", "SELL", 2, 100.0, _TODAY)], _EV, _TODAY))
    assert item["why"].endswith(mtp.rest_sentence(pn, _PP))
    assert "This is the rest of the 5.0-point pre-event trim" in item["why"]
    assert "AAA 2 shares; ≈$200" in item["why"]


def test_a_rest_under_one_share_of_the_pick_is_a_watch_that_says_what_is_left(monkeypatch):
    df, pv = _book(aaa=1050.0)                               # 4.5 AAA sold: $50 left, a share is $100
    item = _one(monkeypatch, df, pv, trades=_frame(_t("AAA", "SELL", 4.5, 100.0, _TODAY)))
    assert item["action"]["type"] == "WATCH" and item["action"]["pace"] == "done"
    assert item["why"].startswith("No further pre-event trim before CPI (2027-01-20)")
    assert "leave ≈$" in item["why"] and "under one share of AAA" in item["why"]
    assert "cover" not in item["why"]
    assert "AAA 4.5 shares" in item["why"] and "≈$450" in item["why"]


# ---- 6: exposure falls to the threshold or under after the sale -------------------------

def test_exposure_at_or_under_the_threshold_after_the_sale_is_the_within_tolerance_watch(monkeypatch):
    df, pv = _book(aaa=400.0, zzz=7000.0)                    # tech 2,900 of 9,900 = 29.3%
    assert float(df[df["Sector"] == "Tech"]["Weight (%)"].sum()) <= MACRO_AFFECTED_TRIM_THRESHOLD_PCT
    item = _one(monkeypatch, df, pv, trades=_frame(_t("AAA", "SELL", 11, 100.0, _TODAY)))
    assert item["action"]["type"] == "WATCH" and "pace" not in item["action"]
    assert "within tolerance" in item["why"]


# ---- 7: an unread journal ---------------------------------------------------------------

def test_unread_journal_keeps_the_full_trim_and_adds_the_rider(monkeypatch):
    df, pv = _book()
    for kw in ({"unread": True}, {"unread": True, "trades": _frame()},
               {"trades": "not a frame"}, {"trades": ["x"]},
               {"trades": pd.DataFrame({"ticker": ["AAA"], "action": ["SELL"]})}):
        item = _one(monkeypatch, df, pv, **kw)
        a = item["action"]
        assert a["type"] == "PROTECTIVE_TRIM" and a["trim_shares"] == 5, kw
        assert item["why"].endswith(mtp.unread_rider(_PP, 500.0, date(2027, 1, 19))), kw
        assert "The trade journal couldn't be read" in item["why"]
        assert "since 2027-01-19" in item["why"] and "≈$500" in item["why"]


def test_unread_rider_without_a_window_says_when_the_window_opened():
    txt = mtp.unread_rider(_PP, 500.0, None)
    assert "since the window opened" in txt and "skip this trim" in txt


# ---- 8: the DST change week -------------------------------------------------------------

def test_dst_change_week_uses_et_dates_for_the_window_edge():
    ev = date(2027, 3, 17)                                   # Wed; ev - 3 = Sun 03-14 (DST starts)
    sun, mon, fri = date(2027, 3, 14), date(2027, 3, 15), date(2027, 3, 12)
    assert sun.weekday() == 6
    _closed(sun)
    _trading(mon, fri)
    assert mtp.window_start(ev) == mon
    today = date(2027, 3, 16)
    rows = [
        _raw("AAA", "SELL", 1, 100.0, "2027-03-15T04:30:00+00:00"),   # 00:30 EDT Monday: in
        _raw("BBB", "SELL", 2, 100.0, "2027-03-15T03:30:00+00:00"),   # 23:30 EDT Sunday: Friday's: out
        _raw("CCC", "SELL", 4, 100.0, "2027-03-13T17:00:00+00:00"),   # Saturday: Friday's: out
    ]
    s = _sales(rows, ev, today)
    assert [r["ticker"] for r in s["rows"]] == ["AAA"] and s["sold_dollars"] == 100.0


# ---- 9: a broad event -------------------------------------------------------------------

def test_a_broad_event_keeps_its_watch_and_never_reads_the_pace(monkeypatch):
    def _boom(*a, **k):
        raise AssertionError("the pace must not be consulted for a broad event")
    monkeypatch.setattr(mtp, "sales_in_window", _boom)
    df, pv = _book(aaa=3000.0, bbb=2500.0, ccc=1500.0, zzz=3000.0)     # tech 70%
    assert float(df[df["Sector"] == "Tech"]["Weight (%)"].sum()) >= MACRO_BROAD_EXPOSURE_PCT
    item = _one(monkeypatch, df, pv, trades=_frame(_t("AAA", "SELL", 5, 100.0, _TODAY)))
    assert item["action"]["type"] == "WATCH" and item["action"]["broad"] is True
    assert "pace" not in item["action"] and "a broad macro print" in item["why"]


# ---- 10: a fully sold name counts through resolve_sector --------------------------------

def test_a_fully_sold_name_is_classed_by_resolve_sector(monkeypatch):
    monkeypatch.setattr("stock_analyzer.portfolio.resolve_sector",
                        lambda t, *a, **k: "Tech" if t == "GONE" else "Other")
    rows = [_t("GONE", "SELL", 5, 100.0, _TODAY), _t("ELSE", "SELL", 5, 100.0, _TODAY)]
    s = mtp.sales_in_window(_frame(*rows), _EV, _TODAY, _AFF, {"AAA": "Tech"})
    assert [r["ticker"] for r in s["rows"]] == ["GONE"] and s["sold_dollars"] == 500.0


def test_a_held_names_sector_comes_from_the_holdings_not_the_resolver(monkeypatch):
    monkeypatch.setattr("stock_analyzer.portfolio.resolve_sector", lambda t, *a, **k: "Other")
    df, _ = _book()
    held = mtp.held_sector_map(df)
    assert held == {"AAA": "Tech", "BBB": "Tech", "CCC": "Tech", "ZZZ": "Energy"}
    s = mtp.sales_in_window(_frame(_t("AAA", "SELL", 2, 100.0, _TODAY)), _EV, _TODAY, _AFF, held)
    assert s["sold_dollars"] == 200.0
    assert mtp.held_sector_map(None) == {} and mtp.held_sector_map(pd.DataFrame()) == {}


# ---- 11: the denominator ----------------------------------------------------------------

def test_target_is_the_percent_of_book_plus_sold_and_rest_is_what_is_left():
    sold = {"sold_dollars": 200.0, "rows": [{"ticker": "AAA", "shares": 2.0,
                                             "session": _TODAY}], "window_start": _TODAY}
    n = mtp.net(5.0, 9_800.0, sold)
    assert n["state"] == mtp.REST
    assert n["target_dollars"] == pytest.approx(500.0)               # 5% x (9,800 + 200)
    assert n["remaining_pp"] == pytest.approx(300.0 / 9_800.0 * 100.0)
    full = mtp.net(5.0, 9_500.0, dict(sold, sold_dollars=500.0))
    assert full["state"] == mtp.DONE and full["target_dollars"] == pytest.approx(500.0)
    over = mtp.net(5.0, 9_000.0, dict(sold, sold_dollars=1_000.0))
    assert over["state"] == mtp.DONE


def test_net_states_for_no_sale_unread_and_bad_inputs():
    assert mtp.net(5.0, 10_000.0, {"sold_dollars": 0.0, "rows": [], "window_start": _TODAY}) \
        == {"state": mtp.FRESH}
    unread = mtp.net(5.0, 10_000.0, None)
    assert unread["state"] == mtp.UNREAD and unread["target_dollars"] == pytest.approx(500.0)
    for bad in (float("nan"), 0.0, -1.0, None, "x"):
        assert mtp.net(5.0, bad, {"sold_dollars": 100.0})["state"] == mtp.UNREAD
    assert mtp.net(5.0, 10_000.0, {"sold_dollars": "x"})["state"] == mtp.UNREAD


# ---- 12: a non-affected sale does not count; a BUY does not net -------------------------

def test_non_affected_sector_sale_and_a_buy_do_not_count():
    s = _sales([_t("ZZZ", "SELL", 50, 100.0, _TODAY),          # Energy: not affected
                _t("AAA", "BUY", 50, 100.0, _TODAY),
                _t("BBB", "buy", 50, 100.0, _TODAY)], _EV, _TODAY)
    assert s["sold_dollars"] == 0.0 and s["rows"] == []
    assert mtp.net(5.0, 10_000.0, s) == {"state": mtp.FRESH}


def test_partial_fills_are_separate_rows_that_each_count_and_merge_per_ticker():
    s = _sales([_t("AAA", "SELL", 3, 100.0, _TODAY), _t("AAA", "SELL", 2, 110.0, _TODAY, hh=17),
                _t("aaa", "sell", 1, 100.0, date(2027, 1, 19))], _EV, _TODAY)
    assert s["rows"] == [{"ticker": "AAA", "shares": 6.0, "session": _TODAY}]
    assert s["sold_dollars"] == pytest.approx(3 * 100 + 2 * 110 + 100)


# ---- 13: two overlapping events ---------------------------------------------------------

def test_one_sale_counts_toward_each_overlapping_events_window(monkeypatch):
    ev2 = date(2027, 1, 21)
    _trading(ev2)
    assert mtp.window_start(_EV) == mtp.window_start(ev2) == date(2027, 1, 19)
    df, pv = _book(aaa=1000.0)
    cards = _build(monkeypatch, df, pv, trades=_frame(_t("AAA", "SELL", 5, 100.0, _TODAY)),
                   events=[_ev(_EV, "CPI"), _ev(ev2, "PPI")])
    assert len(cards) == 2
    assert all(c["action"]["type"] == "WATCH" and c["action"]["pace"] == "done" for c in cards)
    whys = " ".join(c["why"] for c in cards)
    assert "CPI (2027-01-20)" in whys and "PPI (2027-01-21)" in whys


# ---- 14: a counted row that can't be read -----------------------------------------------

@pytest.mark.parametrize("shares,price", [(5, float("nan")), (5, 0), (5, -1), (5, "x"), (5, None),
                                          (float("nan"), 100.0), (0, 100.0), (None, 100.0)])
def test_a_counted_row_with_an_unreadable_size_or_price_reads_the_whole_journal_as_unread(
        shares, price):
    rows = [_t("BBB", "SELL", 2, 100.0, _TODAY), _t("AAA", "SELL", shares, price, _TODAY)]
    assert _sales(rows, _EV, _TODAY) is None
    assert mtp.net(5.0, 10_000.0, None)["state"] == mtp.UNREAD


def test_an_unreadable_row_that_cannot_count_does_not_unread_the_journal():
    rows = [_t("ZZZ", "SELL", float("nan"), None, _TODAY),               # Energy
            _t("AAA", "SELL", float("nan"), None, date(2027, 1, 14)),    # before the window
            _t("AAA", "BUY", float("nan"), None, _TODAY)]
    s = _sales(rows, _EV, _TODAY)
    assert s is not None and s["sold_dollars"] == 0.0


def test_an_undatable_sale_of_an_affected_name_is_unread_but_not_of_another_sector():
    bad = _raw("AAA", "SELL", 2, 100.0, "not a date")
    assert _sales([bad], _EV, _TODAY) is None
    assert _sales([dict(bad, ticker="ZZZ")], _EV, _TODAY)["sold_dollars"] == 0.0


def test_missing_columns_and_a_non_frame_are_unread_and_an_empty_frame_is_readable():
    assert mtp.sales_in_window(None, _EV, _TODAY, _AFF, {}) is None
    assert mtp.sales_in_window("x", _EV, _TODAY, _AFF, {}) is None
    assert mtp.sales_in_window(pd.DataFrame({"ticker": ["A"]}), _EV, _TODAY, _AFF, {}) is None
    no_price = pd.DataFrame({"ticker": ["AAA"], "action": ["SELL"], "shares": [2],
                             "traded_at": [f"{_TODAY.isoformat()}T15:00:00+00:00"]})
    assert mtp.sales_in_window(no_price, _EV, _TODAY, _AFF, {"AAA": "Tech"}) is None
    s = mtp.sales_in_window(_frame(), _EV, _TODAY, _AFF, {})
    assert s is not None and s["sold_dollars"] == 0.0


# ---- 15: a recovery keeps the rest sentence ---------------------------------------------

def test_refresh_after_recovery_keeps_the_rest_sentence_on_a_rest_card(monkeypatch):
    df, pv = _book(ccc=800.0)                                # 2 CCC sold: $200
    sale = _t("CCC", "SELL", 2, 100.0, _TODAY)
    item = _one(monkeypatch, df, pv, trades=_frame(sale), act=[_act("stop_breach", "AAA")])
    a = item["action"]
    assert a["type"] == "PROTECTIVE_TRIM" and a["trim_ticker"] == "BBB" and a["pace"] == "rest"
    pn = mtp.net(_PP, pv, _sales([sale], _EV, _TODAY))
    rest = mtp.rest_sentence(pn, _PP)
    assert item["why"].endswith(rest)
    assert "Not AAA: today's Act Today call already sells all of it." in item["why"]
    (out,) = macro_affected.refresh_after_recovery([item], [{"ticker": "AAA"}], {})
    assert out["why"] != item["why"]
    assert "its stop-breach sale is off" in out["why"]       # the recovery text did replace it
    assert out["why"].endswith(rest)


# ---- 16: the legacy shape is byte-identical ---------------------------------------------

def test_a_caller_with_no_journal_gets_todays_card_exactly(monkeypatch):
    df, pv = _book()
    legacy = _one(monkeypatch, df, pv)
    explicit = _one(monkeypatch, df, pv, trades=None)
    empty = _one(monkeypatch, df, pv, trades=_frame())
    assert legacy == explicit == empty
    assert legacy["why"] == ("Affected-sector exposure 40.0% > 30% trim threshold. "
                             "Trimming weakest holding first preserves higher-conviction names.")
    assert "pace" not in legacy["action"] and "pace_sold_dollars" not in legacy["action"]
    assert legacy["action"]["trim_shares"] == 5 and legacy["action"]["trim_dollars"] == 500.0


# ---- 17: the sizing override is a no-op at None -----------------------------------------

def test_size_trim_and_pick_with_no_override_are_the_constant():
    assert mtt.size_trim(15.0, 100.0, 10_000.0) == mtt.size_trim(
        15.0, 100.0, 10_000.0, reduction_pp=None)
    assert mtt.size_trim(15.0, 100.0, 10_000.0) == {
        "reduction_pp": 5.0, "trim_dollars": 500.0, "trim_shares": 5}
    assert mtt.size_trim(3.0, 100.0, 10_000.0)["reduction_pp"] == 3.0        # capped at weight
    assert mtt.size_trim(15.0, 100.0, 10_000.0, reduction_pp=2.0) == {
        "reduction_pp": 2.0, "trim_dollars": 200.0, "trim_shares": 2}
    assert mtt.size_trim(1.0, 100.0, 10_000.0, reduction_pp=2.0)["reduction_pp"] == 1.0
    rows = [{"ticker": t, "score": s, "score_available": True, "weight": 15.0, "price": 100.0}
            for t, s in (("AAA", 60.0), ("BBB", 65.0))]
    base = mtt.pick(rows, {}, 10_000.0)
    assert mtt.pick(rows, {}, 10_000.0, reduction_pp=None) == base
    assert base["sizes"] == {"AAA": 5, "BBB": 5}
    low = mtt.pick(rows, {}, 10_000.0, reduction_pp=2.0)
    assert low["sizes"] == {"AAA": 2, "BBB": 2} and low["target"]["ticker"] == "AAA"


# ---- 18: the memo term ------------------------------------------------------------------

def test_memo_term_moves_on_a_back_dated_sell_in_range_and_not_on_other_rows():
    base = _frame(_t("AAA", "SELL", 3, 100.0, date(2027, 1, 14)))
    t0 = mtp.memo_term(base, _TODAY)
    assert len(t0) == 1 and t0[0][:2] == ("AAA", "2027-01-14")
    back = pd.concat([base, _frame(_t("BBB", "SELL", 2, 100.0, date(2027, 1, 15)))],
                     ignore_index=True)
    assert mtp.memo_term(back, _TODAY) != t0                 # a back-dated sale in range moves it
    buy = pd.concat([base, _frame(_t("BBB", "BUY", 2, 100.0, date(2027, 1, 15)))],
                    ignore_index=True)
    assert mtp.memo_term(buy, _TODAY) == t0                  # a BUY does not
    old = pd.concat([base, _frame(_t("BBB", "SELL", 2, 100.0, date(2026, 12, 1)))],
                    ignore_index=True)
    assert mtp.memo_term(old, _TODAY) == t0                  # out of range does not
    fixed = pd.concat([base, _frame(_t("BBB", "SELL", 2, 100.0, date(2027, 1, 20)))],
                      ignore_index=True)
    assert mtp.memo_term(fixed, _TODAY) == t0                # dated after today: not yet
    assert mtp.memo_term(_frame(), _TODAY) == ()


def test_memo_term_unread_and_never_raises():
    assert mtp.memo_term(None, _TODAY) == ("unread",)
    assert mtp.memo_term("x", _TODAY) == ("unread",)
    assert mtp.memo_term(pd.DataFrame({"ticker": ["A"]}), _TODAY) == ("unread",)
    assert mtp.memo_term(_frame(_t("AAA", "SELL", 3, 100.0, _TODAY)), None) == ("err",)
    junk = _frame(_raw("AAA", "SELL", "x", object(), "not a date"), _raw(None, "SELL", 1, 1, None))
    assert isinstance(mtp.memo_term(junk, _TODAY), tuple)


def test_the_sentences_carry_no_markdown_bold_and_use_the_iso_style():
    pn = mtp.net(_PP, 9_800.0, _sales([_t("AAA", "SELL", 1, 100.0, _TODAY),
                                       _t("BBB", "SELL", 2, 100.0, _TODAY)], _EV, _TODAY))
    for txt in (mtp.rest_sentence(pn, _PP), mtp.done_why(pn, _PP, "CPI (2027-01-20)"),
                mtp.unread_rider(_PP, 500.0, _TODAY)):
        assert "**" not in txt
    assert "AAA 1 share, BBB 2 shares" in mtp.rest_sentence(pn, _PP)
    assert "since 2027-01-19" in mtp.done_why(pn, _PP, "CPI (2027-01-20)")


def test_rest_under_share_why_words_what_is_left_and_falls_back_on_bad_input():
    pn = mtp.net(_PP, 9_800.0, _sales([_t("AAA", "SELL", 4.5, 100.0, _TODAY)], _EV, _TODAY))
    assert pn["state"] == mtp.REST
    head = "CPI (2027-01-20)"
    txt = mtp.rest_under_share_why(pn, _PP, head, "aaa", 100.0)
    rest = pn["target_dollars"] - pn["sold_dollars"]
    assert f"leave ≈${rest:,.0f} of this event's one 5.0-point pre-event trim" in txt
    assert "under one share of AAA (≈$100), so none is sized." in txt
    assert "since 2027-01-19 (AAA 4.5 shares; ≈$450)" in txt
    assert "cover" not in txt and "**" not in txt
    # a bad price / ticker / net: never raises, falls back to the done_why text
    fallback = mtp.done_why(pn, _PP, head)
    for bad_px in (None, 0, -3.0, float("nan"), "x"):
        assert mtp.rest_under_share_why(pn, _PP, head, "AAA", bad_px) == fallback
    assert mtp.rest_under_share_why(pn, _PP, head, "", 100.0) == fallback
    assert mtp.rest_under_share_why(pn, _PP, head, None, 100.0) == fallback
    done = mtp.net(_PP, 9_800.0, _sales([_t("AAA", "SELL", 6, 100.0, _TODAY)], _EV, _TODAY))
    assert mtp.rest_under_share_why(done, _PP, head, "AAA", 100.0) == mtp.done_why(done, _PP, head)
    assert isinstance(mtp.rest_under_share_why(None, _PP, head, "AAA", 100.0), str)
    assert isinstance(mtp.rest_under_share_why({}, "x", head, "AAA", 100.0), str)


def test_protective_trim_renderer_says_more_shares_on_a_rest_card():
    # app.py is not importable in tests: pin the source of the PROTECTIVE_TRIM branch.
    import pathlib
    src = (pathlib.Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")
    i = src.index('if t == "PROTECTIVE_TRIM":')
    branch = src[i:src.index('if t == "DETERIORATION_WATCH":', i)]
    assert 'action.get("pace") == "rest"' in branch
    assert '"more "' in branch
    assert "{_pt_more}" in branch


def test_the_session_helper_the_window_uses_is_the_shared_one():
    from stock_analyzer import risk_off_pace
    assert risk_off_pace.session_of(datetime.date(2027, 1, 16)) == date(2027, 1, 15)

"""LeverageLimits C5-1 (CashAsOfFrozenConnection, docs/plans/c5-frozen-cash.md):
the pure core that sizes buys on a frozen broker cash copy without loosening
anything. Lands INERT: with no `cash_check` passed (all production after C5-1)
every output equals the pre-C5 one; C5-2 wires `cash_check`.

World: tickers AAA / BBB. A broker cash row saved Tue 2026-12-22 11:15 ET whose
SnapTrade holdings stamp is Mon 12-21 20:22 ET is SnapTrade's copy from the
Monday evening (the floor). A buy filled between the floor and the save is in
the journal but NOT in that copy: the broker-bound basis (a min() against the
frame) already sees it, the journal basis and the broker leverage gross do not.

Invariants these tests hold (never weakened to make a case pass):
  * TIGHTENING-ONLY: a floored basis / room is never above the legacy one, the
    leverage gross never below it.
  * EXACTLY-ONCE: a row is in the gap set, the post-save set, the unknown set or
    none; never two (`sync_timing.gap_codes` is a two-cut classifier).
  * a gap SELL is never added to the basis and never subtracted from the gross.
"""
import ast
import copy
import datetime
import random

import numpy as np
import pandas as pd
import pytest

from stock_analyzer import broker_frame as bf
from stock_analyzer import cash_as_of as ca
from stock_analyzer import daily_budget as db_
from stock_analyzer import effective_capital as ec
from stock_analyzer import leverage_limits as ll
from stock_analyzer import margin
from stock_analyzer import sync_timing as st
from stock_analyzer.constants import ACCOUNT_CASH_STALE_DAYS, LEVERAGE_LIMIT_X

pytestmark = pytest.mark.fast

ET = "America/New_York"
PX = {"AAA": 100.0, "BBB": 100.0}
_COLS = ["traded_at", "action", "ticker", "shares", "price", "traded_at_time_kind"]
_UNSET = object()           # this file's own "pass no cash_check" marker
ABSENT = "__absent__"


def U(et_wall: str) -> pd.Timestamp:
    """An ET wall-clock string -> tz-aware UTC Timestamp."""
    return pd.Timestamp(et_wall, tz=ET).tz_convert("UTC")


def Z(et_wall: str) -> str:
    return U(et_wall).strftime("%Y-%m-%dT%H:%M:%SZ")


FLOOR = "2026-12-21 20:22"      # Mon, the SnapTrade stamp
SAVE = "2026-12-22 11:15"       # Tue, cash saved
CAPT = "2026-12-22 11:14"       # Tue, positions snapshot captured
NOW = "2026-12-22 12:00"        # Tue


def _df(rows):
    return pd.DataFrame(
        [{"traded_at": t, "action": a, "ticker": tk, "shares": sh, "price": px,
          "traded_at_time_kind": k} for t, a, tk, sh, px, k in rows], columns=_COLS)


def R(et_wall, action, ticker, shares, price=100.0, kind="fill"):
    return (Z(et_wall), action, ticker, shares, price, kind)


def _hold_now(base, rows):
    hold = dict(base)
    for _t, a, tk, sh, _px, _k in rows:
        if a == "BUY":
            hold[tk] = hold.get(tk, 0) + sh
        elif a == "SELL":
            hold[tk] = hold.get(tk, 0) - sh
    return hold


def _world(*, base, rows, cash, save=SAVE, stamp=ABSENT, snap=None, capt=CAPT,
           now=NOW, px=None, note=bf.BROKER_CASH_NOTE):
    """Everything the sizing surfaces get. `snap` = the snapshot's positions or None."""
    px = px or PX
    hold_d = _hold_now(base, rows)
    hold = pd.DataFrame(sorted(hold_d.items()), columns=["Ticker", "Shares"])
    gross = sum(sh * px[t] for t, sh in hold_d.items())
    rec = {"cash_balance": cash, "note": note, "updated_at": U(save).isoformat()}
    if stamp is not ABSENT:
        rec[ca.AS_OF_KEY] = (U(stamp[3:]).isoformat()
                             if isinstance(stamp, str) and stamp.startswith("ET:") else stamp)
    snapshot = None if snap is None else {
        "positions": dict(snap), "captured_at": U(capt).isoformat(),
        "account_ids": ["x"], "all_accounts_ok": True, "kinds": {}}
    nowt = U(now)
    jnet, jstate = margin.resolve_net_capital(gross, rec, ACCOUNT_CASH_STALE_DAYS, nowt)
    return {"gross": gross, "hold": hold, "cash_rec": rec, "snapshot": snapshot,
            "px": px, "now": nowt, "day": nowt.tz_convert(ET).date(),
            "trades": _df(rows), "jnet": jnet, "jstate": jstate}


def _run(w, check=_UNSET):
    kw = {} if check is _UNSET else {"cash_check": check}
    eff = ec.resolve(w["gross"], w["cash_rec"], w["jnet"], w["jstate"], w["snapshot"],
                     w["hold"], w["px"], w["now"], trades_df=w["trades"], **kw)
    return eff, ec.reconciled_basis(eff["budget_inputs"], w["trades"], w["day"], w["now"])


def _legacy(w):
    return _run(w)[1]


def _floor_check(rec):
    """The `cash_check` of a FLOORED row. Since C5-2b `decide` floors only a stamp more than
    SNAPTRADE_HOLDINGS_REFRESH_STALE_HOURS before the save; these engine tests are about what the
    engine does WITH a floor, not about that threshold, so a stamp inside it (but before the save)
    is passed as the hand-built floored verdict. Every other state is `decide`'s own."""
    chk = ca.decide(rec)
    if chk["state"] == ca.CURRENT:
        stamp, saved = pd.Timestamp(rec[ca.AS_OF_KEY]), pd.Timestamp(rec["updated_at"])
        if stamp < saved:
            return {"state": ca.FLOORED, "floor": stamp.isoformat(), "reason": None}
    return chk


def _floored(w):
    return _run(w, _floor_check(w["cash_rec"]))[1]


FROZEN = {"AAA": 50, "BBB": 50}
GAP_BUY = R("2026-12-22 09:45", "BUY", "BBB", 20)


def _b5(rows=(GAP_BUY,), cash=-4000.0, snap=FROZEN, stamp="ET:" + FLOOR, **kw):
    return _world(base=FROZEN, rows=list(rows), cash=cash, stamp=stamp, snap=snap, **kw)


def _close(a, b):
    return a == pytest.approx(b, abs=1e-6)


# ============================================================== B1 gap_codes
def _kinds(rows, floor=FLOOR, cut=SAVE):
    df = pd.DataFrame({"traded_at": [r[0] for r in rows],
                       "traded_at_time_kind": [r[1] for r in rows]})
    return st.gap_codes(df, U(floor), U(cut))


def test_gap_constant_is_distinct_and_row_codes_never_returns_it():
    assert st.GAP == 4
    assert st.GAP not in (st.BEFORE, st.AFTER, st.UNKNOWN, st.UNREADABLE)
    df = _df([R("2026-12-22 09:45", "BUY", "BBB", 1)])
    assert st.GAP not in st.row_codes(df, U(SAVE))


@pytest.mark.parametrize("when,kind,want", [
    ("2026-12-21 15:30", "fill", st.BEFORE),
    ("2026-12-21 20:22:00", "fill", st.BEFORE),        # exactly AT the floor
    ("2026-12-21 20:22:01", "fill", st.GAP),
    ("2026-12-22 09:45", "fill", st.GAP),
    ("2026-12-22 10:00", "fill", st.GAP),
    ("2026-12-22 11:15:00", "fill", st.GAP),           # exactly AT the cut
    ("2026-12-22 11:15:01", "fill", st.AFTER),
    # blank-time (record time is an upper bound on the fill)
    ("2026-12-21 19:00", "recorded", st.BEFORE),
    ("2026-12-21 21:00", "recorded", st.GAP),
    ("2026-12-22 10:30", "recorded", st.GAP),
    ("2026-12-22 12:00", "recorded", st.UNKNOWN),
    ("2026-12-23 09:00", "recorded", st.AFTER),
    # 16:00 ET date anchor (only the date is real)
    ("2026-12-21 16:00", "placeholder", st.GAP),
    ("2026-12-22 16:00", "placeholder", st.UNKNOWN),
    ("2026-12-23 16:00", "placeholder", st.AFTER),
    ("2026-12-20 16:00", "placeholder", st.BEFORE),
])
def test_gap_codes_cases(when, kind, want):
    ts = pd.Timestamp(when, tz=ET).tz_convert("UTC").isoformat()
    out = _kinds([(ts, kind)])
    assert int(out[0]) == want, (when, kind)


def test_gap_codes_unreadable_stays_unreadable_and_bad_floor_is_none():
    df = pd.DataFrame({"traded_at": ["garbage"], "traded_at_time_kind": ["fill"]})
    assert int(st.gap_codes(df, U(FLOOR), U(SAVE))[0]) == st.UNREADABLE
    ok = _df([R("2026-12-22 09:45", "BUY", "BBB", 1)])
    assert st.gap_codes(ok, "junk", U(SAVE)) is None
    assert st.gap_codes(ok, U(FLOOR), None) is None
    assert st.gap_codes(None, U(FLOOR), U(SAVE)) is None
    assert len(st.gap_codes(_df([]), U(FLOOR), U(SAVE))) == 0


def test_gap_codes_floor_at_or_after_cut_has_no_gap():
    df = _df([R("2026-12-22 09:45", "BUY", "BBB", 1), R("2026-12-22 12:00", "BUY", "BBB", 1)])
    for floor in (SAVE, "2026-12-22 15:00"):
        out = st.gap_codes(df, U(floor), U(SAVE))
        assert st.GAP not in out
        assert list(out) == list(st.row_codes(df, U(SAVE)))


def test_gap_codes_equals_cut_codes_except_where_it_marks_gap():
    rows = [R("2026-12-21 15:30", "BUY", "AAA", 1), R("2026-12-22 09:45", "BUY", "AAA", 1),
            R("2026-12-22 12:00", "BUY", "AAA", 1), R("2026-12-22 16:00", "BUY", "AAA", 1, kind="placeholder")]
    df = _df(rows)
    g, c = st.gap_codes(df, U(FLOOR), U(SAVE)), st.row_codes(df, U(SAVE))
    for gi, ci in zip(g, c):
        assert gi == ci or (gi == st.GAP and ci == st.BEFORE)


def test_floor_must_never_be_used_as_a_single_cut():
    """A gap SELL vs the floor alone reads 'certainly after' (it would be added)."""
    df = _df([R("2026-12-22 10:00", "SELL", "AAA", 10)])
    assert int(st.row_codes(df, U(FLOOR))[0]) == st.AFTER
    assert int(st.gap_codes(df, U(FLOOR), U(SAVE))[0]) == st.GAP


# ============================================================== B2 day-late logging
def test_day_late_fill_rows_are_classified_by_the_fill_time():
    rows = [R("2026-12-21 14:00", "BUY", "BBB", 5),     # filled Mon, logged Tue: in the copy
            R("2026-12-22 10:00", "BUY", "BBB", 7),     # filled Tue, logged Wed: the gap
            R("2026-12-22 10:00", "SELL", "AAA", 3)]    # same for a SELL
    g = db_.trades_in_gap(_df(rows), U(FLOOR), U(SAVE))
    assert g["buy"] == pytest.approx(700.0) and g["sell"] == pytest.approx(300.0)
    assert g["buy_shares_by_ticker"] == {"BBB": 7} and g["tickers"] == ["AAA", "BBB"]


def test_blank_time_row_logged_the_next_day_is_after_the_save_not_a_gap():
    rows = [R("2026-12-23 09:30", "BUY", "BBB", 7, kind="recorded")]
    g = db_.trades_in_gap(_df(rows), U(FLOOR), U(SAVE))
    assert g["buy"] == 0.0 and g["tickers"] == []
    assert db_.trades_after_split(_df(rows), None, U(SAVE))["buy"] == pytest.approx(700.0)


# ============================================================== trades_in_gap
def test_trades_in_gap_shape_prices_and_skip():
    rows = [R("2026-12-22 09:45", "BUY", "BBB", 20, 90.0),
            R("2026-12-22 10:00", "SELL", "AAA", 10, 100.0),
            R("2026-12-22 10:30", "BUY", "CCC", 2, 50.0)]
    g = db_.trades_in_gap(_df(rows), U(FLOOR), U(SAVE))
    assert g == {"buy": 1800.0 + 100.0, "sell": 1000.0,
                 "buy_shares_by_ticker": {"BBB": 20, "CCC": 2},
                 "tickers": ["AAA", "BBB", "CCC"]}
    g2 = db_.trades_in_gap(_df(rows), U(FLOOR), U(SAVE), skip_tickers=["bbb"])
    assert g2["buy"] == 100.0 and g2["buy_shares_by_ticker"] == {"CCC": 2}
    assert g2["tickers"] == ["AAA", "CCC"]


@pytest.mark.parametrize("floor,cut", [("junk", SAVE), (FLOOR, "junk"), (None, SAVE)])
def test_trades_in_gap_unreadable_instants_are_none(floor, cut):
    f = U(floor) if floor not in ("junk", None) else floor
    c = U(cut) if cut != "junk" else cut
    assert db_.trades_in_gap(_df([R("2026-12-22 09:45", "BUY", "BBB", 1)]), f, c) is None


def test_trades_in_gap_unreadable_log_is_none_and_empty_log_is_zero():
    assert db_.trades_in_gap(None, U(FLOOR), U(SAVE)) is None
    g = db_.trades_in_gap(_df([]), U(FLOOR), U(SAVE))
    assert g == {"buy": 0.0, "sell": 0.0, "buy_shares_by_ticker": {}, "tickers": []}
    bad = _df([R("2026-12-22 09:45", "BUY", "BBB", 1)])
    bad.loc[0, "price"] = None
    assert db_.trades_in_gap(bad, U(FLOOR), U(SAVE)) is None
    # a row that is not in the gap never poisons the answer
    mixed = _df([R("2026-12-22 09:45", "BUY", "BBB", 1), R("2026-12-20 09:45", "BUY", "AAA", 1)])
    mixed.loc[1, "price"] = None
    assert db_.trades_in_gap(mixed, U(FLOOR), U(SAVE))["buy"] == pytest.approx(100.0)


def test_unknown_basis_is_exactly_this_dict():
    assert db_.unknown_basis("why") == {
        "state": "unknown", "basis": None, "reason": "why", "lag_adjustment": 0.0,
        "lag_uncertain": 0.0, "lag_uncertain_tickers": []}


# ============================================================== B3 budget_basis
def _bb(rows, *, floor=FLOOR, gap=True, age=True, gross=12000.0, net=8000.0, cash=-4000.0,
        now=NOW, save=SAVE, state="levered"):
    kw = {}
    if age:
        kw["age_from"] = U(floor)
    if gap:
        kw["gap_floor"] = U(floor)
    return db_.budget_basis(gross, net, state, cash, U(save), _df(rows),
                            U(now).tz_convert(ET).date(), U(now), **kw)


def test_gap_buy_is_subtracted_at_the_trade_price_exactly_once():
    rows = [R("2026-12-22 09:45", "BUY", "BBB", 20, 90.0)]
    head = _bb(rows, gap=False, age=False)
    out = _bb(rows)
    assert out["state"] == "ok"
    assert out["basis"] == pytest.approx(head["basis"] - 1800.0)
    assert out["gap_applied"] is True
    assert out["gap_tickers"] == ["BBB"] and out["gap_uncertain"] == pytest.approx(1800.0)
    assert out["lag_adjustment"] == head["lag_adjustment"] == 0.0


def test_gap_adjustment_is_reported_negative():
    out = _bb([R("2026-12-22 09:45", "BUY", "BBB", 20, 90.0)])
    # spec: gap_adjustment = -gap buy dollars
    assert out["gap_adjustment"] == pytest.approx(-1800.0)


def test_gap_sell_is_never_added_to_the_basis_but_counts_as_uncertain():
    buy = R("2026-12-22 09:45", "BUY", "BBB", 20, 90.0)
    sell = R("2026-12-22 10:00", "SELL", "AAA", 10, 100.0)
    with_sell, without = _bb([buy, sell]), _bb([buy])
    assert with_sell["basis"] == pytest.approx(without["basis"])
    assert with_sell["gap_adjustment"] == pytest.approx(-1800.0)
    assert with_sell["gap_uncertain"] == pytest.approx(1800.0 + 1000.0)
    assert with_sell["gap_tickers"] == ["AAA", "BBB"]
    assert _bb([sell])["basis"] == pytest.approx(_bb([], gap=False, age=False)["basis"])


def test_gap_rows_never_enter_the_lag_fields_and_each_row_is_in_one_set():
    gap_buy = R("2026-12-22 09:45", "BUY", "BBB", 20, 90.0)
    gap_sell = R("2026-12-22 10:00", "SELL", "AAA", 10, 100.0)
    after = R("2026-12-22 12:00", "BUY", "AAA", 5)                     # certain after the save
    blank = R("2026-12-22 13:00", "BUY", "AAA", 3, kind="recorded")    # cut's day, blank time
    rows = [gap_buy, gap_sell, after, blank]
    head = _bb(rows, gap=False, age=False)
    out = _bb(rows)
    assert out["lag_adjustment"] == head["lag_adjustment"] == pytest.approx(-500.0 - 300.0)
    assert out["lag_uncertain"] == head["lag_uncertain"] == pytest.approx(300.0)
    assert out["lag_uncertain_tickers"] == head["lag_uncertain_tickers"] == ["AAA"]
    assert out["gap_uncertain"] == pytest.approx(1800.0 + 1000.0)       # excludes after / blank rows
    assert out["gap_tickers"] == ["AAA", "BBB"]
    assert out["basis"] == pytest.approx(head["basis"] - 1800.0)


def test_budget_basis_without_floors_has_exactly_the_head_keys_and_values():
    rows = [R("2026-12-22 09:45", "BUY", "BBB", 20, 90.0)]
    out = _bb(rows, gap=False, age=False)
    assert set(out) == {"state", "basis", "reason", "lag_adjustment", "lag_uncertain",
                        "lag_uncertain_tickers"}
    for kw in ({"age_from": None, "gap_floor": None},):
        same = db_.budget_basis(12000.0, 8000.0, "levered", -4000.0, U(SAVE), _df(rows),
                                U(NOW).tz_convert(ET).date(), U(NOW), **kw)
        assert same == out


def test_floor_keys_ride_every_result_once_either_floor_is_given():
    for state in ("called", "stale", "garbage"):
        out = db_.budget_basis(12000.0, 8000.0, state, -4000.0, U(SAVE), _df([]),
                               None, U(NOW), age_from=U(FLOOR), gap_floor=U(FLOOR))
        assert {"cash_floor", "gap_applied", "gap_adjustment", "gap_uncertain",
                "gap_tickers"} <= set(out)
    age_only = _bb([], gap=False)
    assert age_only["gap_applied"] is False and age_only["gap_tickers"] == []
    assert pd.Timestamp(age_only["cash_floor"]) == U(FLOOR)


def test_basis_at_or_below_zero_after_the_gap_is_called_and_carries_the_gap_fields():
    out = _bb([R("2026-12-22 09:45", "BUY", "BBB", 100, 90.0)], net=6000.0, gross=12000.0)
    assert out["state"] == "called" and out["reason"] == db_.CALLED_REASON
    assert out["gap_adjustment"] == pytest.approx(-9000.0) and out["gap_tickers"] == ["BBB"]


def test_gap_unreadable_log_is_unknown():
    out = db_.budget_basis(12000.0, 8000.0, "levered", -4000.0, U(SAVE), None, None, U(NOW),
                           gap_floor=U(FLOOR))
    assert out["state"] == "unknown" and out["reason"] == "the trade log couldn't be read"


# ============================================================== B4 age from the floor
def _age(now_et, *, frame_path=False):
    floor = U("2026-12-23 17:52")
    return db_.budget_basis(12000.0, 8000.0, "levered", -4000.0,
                            U(now_et) - pd.Timedelta(hours=1), _df([]), None, U(now_et),
                            age_from=floor, gap_floor=None if frame_path else floor)


@pytest.mark.parametrize("frame_path", [False, True])
def test_age_from_the_floor_boundary(frame_path):
    ok = _age("2026-12-31 17:51", frame_path=frame_path)
    assert ok["state"] == "ok"
    late = _age("2026-12-31 17:52", frame_path=frame_path)
    assert late["state"] == "unknown"
    assert late["reason"] == ca.stale_reason(U("2026-12-23 17:52"))
    assert f"{ACCOUNT_CASH_STALE_DAYS} days old" in late["reason"]


def test_the_existing_cash_record_age_check_wins_when_updated_at_is_itself_stale():
    now = U("2026-12-31 12:00")
    out = db_.budget_basis(12000.0, 8000.0, "levered", -4000.0, now - pd.Timedelta(days=9),
                           _df([]), None, now, age_from=now - pd.Timedelta(days=8),
                           gap_floor=now - pd.Timedelta(days=8))
    assert out["state"] == "unknown" and out["reason"] == "the cash record is out of date"


def test_unreadable_floor_date_is_unknown_with_the_date_reason():
    out = db_.budget_basis(12000.0, 8000.0, "levered", -4000.0, U(SAVE), _df([]), None, U(NOW),
                           age_from="junk")
    assert out["state"] == "unknown" and out["reason"] == ca.DATE_UNREADABLE_REASON


def test_age_from_floor_runs_end_to_end_on_the_frame_ok_path():
    w = _b5(now="2026-12-30 12:00", save="2026-12-30 11:15", capt="2026-12-30 11:14")
    res = _floored(w)
    assert res["state"] == "unknown" and "days old" in res["reason"]
    assert res["cash_check"] == ca.FLOORED


# ============================================================== B5 frozen end to end
def test_b5_truth_is_two_times_with_1500_of_room():
    gross, net = 12000.0, 12000.0 - 6000.0
    assert gross / net == 2.0 and LEVERAGE_LIMIT_X * net - gross == pytest.approx(1500.0)


def test_b5a_frame_ok_legacy_reads_low_floored_reads_truth():
    w = _b5()
    leg, flo = _legacy(w), _floored(w)
    assert leg["state"] == "ok" and leg["source"] == "broker"
    assert leg["basis"] == pytest.approx(6000.0) and leg["leverage_gross"] == pytest.approx(10000.0)
    assert leg["leverage"] == pytest.approx(10000 / 6000) and leg["leverage_room"] == pytest.approx(3500.0)
    assert flo["state"] == "ok" and flo["source"] == "broker"
    assert flo["basis"] == pytest.approx(6000.0) and flo["leverage_gross"] == pytest.approx(12000.0)
    assert flo["leverage"] == pytest.approx(2.0) and flo["leverage_room"] == pytest.approx(1500.0)
    assert flo["leverage_gap_buy"] == pytest.approx(2000.0)
    assert flo["cash_check"] == ca.FLOORED and pd.Timestamp(flo["cash_floor"]) == U(FLOOR)


def test_b5b_no_snapshot_floor_subtracts_the_gap_buy_from_the_journal_basis():
    w = _b5(snap=None)
    leg, flo = _legacy(w), _floored(w)
    assert leg["source"] == "journal" and leg["basis"] == pytest.approx(8000.0)
    assert leg["leverage"] == pytest.approx(1.5) and leg["leverage_room"] == pytest.approx(6000.0)
    assert flo["source"] == "journal" and flo["basis"] == pytest.approx(6000.0)
    assert flo["leverage"] == pytest.approx(2.0) and flo["leverage_room"] == pytest.approx(1500.0)
    assert flo["gap_applied"] is True and flo["gap_adjustment"] == pytest.approx(-2000.0)


def test_b5c_a_live_copy_with_an_old_stamp_changes_nothing():
    w = _b5(snap={"AAA": 50, "BBB": 70}, cash=-6000.0)
    leg, flo = _legacy(w), _floored(w)
    assert leg["basis"] == pytest.approx(6000.0) and leg["leverage"] == pytest.approx(2.0)
    for k in ("state", "source", "basis", "leverage", "leverage_gross", "leverage_room"):
        assert flo[k] == pytest.approx(leg[k]) if isinstance(leg[k], float) else flo[k] == leg[k]
    # journal basis (6,000) ties the frame's (6,000), so the source stays "journal":
    # no broker gross, no gap add (the journal gross already holds every buy)
    assert flo["source"] == "journal" and "leverage_gap_buy" not in flo


def test_b5d_gap_sell_is_never_added_or_subtracted():
    sell = R("2026-12-22 10:00", "SELL", "AAA", 10)
    w = _b5(rows=(GAP_BUY, sell))
    leg, flo = _legacy(w), _floored(w)
    # journal now AAA 40 / BBB 70 = 11,000; frozen broker copy AAA 50 / BBB 50 = 10,000
    assert leg["basis"] == pytest.approx(6000.0) and leg["leverage_gross"] == pytest.approx(10000.0)
    assert flo["basis"] == pytest.approx(6000.0)
    assert flo["leverage_gross"] == pytest.approx(12000.0)   # buy added, sell NOT subtracted
    assert flo["leverage_gap_buy"] == pytest.approx(2000.0)
    w2 = _b5(rows=(GAP_BUY, sell), snap=None)
    flo2 = _floored(w2)
    # journal net 11,000 - 4,000 = 7,000; gap buy 2,000 comes off, gap sell is NOT added
    assert _legacy(w2)["basis"] == pytest.approx(7000.0)
    assert flo2["basis"] == pytest.approx(5000.0)
    assert flo2["gap_uncertain"] == pytest.approx(3000.0)


def test_b5e_gross_adds_at_current_price_basis_subtracts_at_trade_price():
    w = _b5(rows=(R("2026-12-22 09:45", "BUY", "BBB", 20, 90.0),))
    flo = _floored(w)
    assert flo["leverage_gap_buy"] == pytest.approx(2000.0)           # frame price (100)
    assert flo["leverage_gross"] == pytest.approx(12000.0)
    w2 = _b5(rows=(R("2026-12-22 09:45", "BUY", "BBB", 20, 90.0),), snap=None)
    assert _floored(w2)["basis"] == pytest.approx(_legacy(w2)["basis"] - 1800.0)


def _frame(rows, *, unpriced=(), excluded=()):
    return {"state": "ok", "adjust": sum(r["dollars"] for r in rows), "rows": rows,
            "unpriced": list(unpriced), "captured_at": U(CAPT), "age_hours": 0.5,
            "excluded": list(excluded)}


def _row(tk, diff, price=100.0):
    return {"ticker": tk, "journal_shares": 0, "broker_shares": 0, "diff": diff,
            "price": price, "dollars": diff * price}


GAP20 = _df([R("2026-12-22 09:45", "BUY", "BBB", 20)])


def test_b5f_frame_shortfall_caps_the_add_per_ticker():
    post = ec.broker_post_sync(GAP20, _frame([_row("BBB", 10)]), gap_floor=U(FLOOR))
    assert post["gap_buy"] == pytest.approx(1000.0) and post["gap_tickers"] == ["BBB"]


@pytest.mark.parametrize("frame_rows", [[_row("BBB", -10)], [], [_row("AAA", 20)]])
def test_b5g_negative_or_missing_row_adds_nothing(frame_rows):
    post = ec.broker_post_sync(GAP20, _frame(frame_rows), gap_floor=U(FLOOR))
    assert post["gap_buy"] == 0.0 and post["gap_tickers"] == []


def test_b5g_a_full_row_adds_the_whole_gap_buy_and_never_more():
    assert ec.broker_post_sync(GAP20, _frame([_row("BBB", 20)]), gap_floor=U(FLOOR))["gap_buy"] \
        == pytest.approx(2000.0)
    assert ec.broker_post_sync(GAP20, _frame([_row("BBB", 90)]), gap_floor=U(FLOOR))["gap_buy"] \
        == pytest.approx(2000.0)


def test_b5h_unpriced_or_split_excluded_gap_buy_ticker_adds_nothing():
    f1 = _frame([], unpriced=["BBB"])
    assert ec.broker_post_sync(GAP20, f1, gap_floor=U(FLOOR))["gap_buy"] == 0.0
    f2 = _frame([], excluded=[{"ticker": "BBB", "journal_shares": 70, "broker_shares": 50,
                               "diff": 20}])
    assert ec.broker_post_sync(GAP20, f2, gap_floor=U(FLOOR))["gap_buy"] == 0.0
    # a priced row for the same name is still dropped by the skip
    f3 = _frame([_row("BBB", 20)], unpriced=["BBB"])
    assert ec.broker_post_sync(GAP20, f3, gap_floor=U(FLOOR))["gap_buy"] == 0.0


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), None, "x"])
def test_b5_unmeasurable_frame_row_for_a_gap_ticker_is_none(bad):
    row = _row("BBB", 20)
    row["diff"] = bad
    assert ec.broker_post_sync(GAP20, _frame([row]), gap_floor=U(FLOOR)) is None
    row = _row("BBB", 20)
    row["price"] = bad
    assert ec.broker_post_sync(GAP20, _frame([row]), gap_floor=U(FLOOR)) is None


def test_b5_unreadable_log_or_floor_makes_post_sync_none():
    assert ec.broker_post_sync(None, _frame([_row("BBB", 20)]), gap_floor=U(FLOOR)) is None
    assert ec.broker_post_sync(GAP20, _frame([_row("BBB", 20)]), gap_floor="junk") is None


def test_b5i_truth_above_the_limit_reads_called_by_leverage_only_when_floored():
    w = _b5(cash=-4780.0)
    leg, flo = _legacy(w), _floored(w)
    assert leg["state"] == "ok" and leg["leverage"] < 1.95
    assert flo["state"] == "called" and flo["called_by"] == ll.CALLED_BY
    assert flo["leverage"] >= LEVERAGE_LIMIT_X


def test_b5j_unread_withholds_every_sized_candidate_with_the_reason():
    w = _b5(stamp=None)
    res = _floored(w)
    assert res["state"] == "unknown" and res["reason"] == ca.UNREAD_REASON
    assert res["cash_check"] == ca.UNREAD
    cands = [{"ticker": "NEW1", "composite": 80, "momentum": 1, "is_etf": False, "price": 50.0,
              "sizing": {"shares": 10}},
             {"ticker": "NEW2", "composite": 70, "momentum": 1, "is_etf": False, "price": 50.0,
              "sizing": {"shares": 4}},
             {"ticker": "MARK", "composite": 60, "momentum": 1, "is_etf": False, "price": 50.0,
              "sizing": {}}]
    out = db_.allocate(res, {}, {}, cands)
    assert out["state"] == "unknown" and out["reason"] == ca.UNREAD_REASON
    assert out["per_ticker"]["NEW1"]["status"] == db_.BUDGET_UNKNOWN
    assert out["per_ticker"]["NEW2"]["status"] == db_.BUDGET_UNKNOWN
    assert out["per_ticker"]["NEW1"]["reason"] == ca.UNREAD_REASON
    assert out["per_ticker"]["MARK"]["status"] == db_.PASSTHROUGH


def test_b5j_unread_unreadable_updated_at_carries_the_date_reason():
    w = _b5(stamp=None)
    w["cash_rec"]["updated_at"] = "junk"
    res = ec.reconciled_basis(
        ec.resolve(w["gross"], w["cash_rec"], w["jnet"], w["jstate"], w["snapshot"], w["hold"],
                   w["px"], w["now"], trades_df=w["trades"],
                   cash_check=ca.decide(w["cash_rec"]))["budget_inputs"],
        w["trades"], w["day"], w["now"])
    assert res["state"] == "unknown" and res["reason"] == ca.DATE_UNREADABLE_REASON


def test_floored_check_value_of_none_or_junk_fails_closed_through_parse_check():
    w = _b5()
    for bad in (None, "x", {"state": "floored", "floor": "junk"}, {"state": "bogus"}):
        res = _run(w, bad)[1]
        assert res["state"] == "unknown" and res["reason"] == ca.UNREAD_REASON, bad


# ============================================================== B6 time context
def _scenario(frame_ok, *, floor, save, now, rows, cash=-4000.0, base=None):
    base = base or FROZEN
    snap = None
    if frame_ok:
        fl = U(floor)
        snap = dict(base)
        for t, a, tk, sh, _px, k in rows:
            # a date-anchored / blank-time row has no fill instant: treat it as NOT in the copy
            if k == "fill" and pd.Timestamp(t) <= fl:
                snap[tk] = snap.get(tk, 0) + (sh if a == "BUY" else -sh)
    cap = (U(save) - pd.Timedelta(minutes=1)).tz_convert(ET).strftime("%Y-%m-%d %H:%M")
    return _world(base=base, rows=rows, cash=cash, save=save, stamp="ET:" + floor, snap=snap,
                  capt=cap, now=now)


@pytest.mark.parametrize("frame_ok", [False, True])
def test_weekend_visit_fri_freeze_sun_save_mon_run(frame_ok):
    rows = [R("2026-12-18 15:00", "BUY", "BBB", 5),
            R("2026-12-18 16:00", "BUY", "BBB", 10, kind="placeholder"),
            R("2026-12-21 09:40", "BUY", "BBB", 3)]
    w = _scenario(frame_ok, floor="2026-12-18 17:52", save="2026-12-20 16:00",
                  now="2026-12-21 09:45", rows=rows)
    leg, flo = _legacy(w), _floored(w)
    if frame_ok:
        assert leg["basis"] == pytest.approx(6500.0) and leg["leverage_gross"] == pytest.approx(10800.0)
        assert flo["basis"] == pytest.approx(6500.0)
        assert flo["leverage_gross"] == pytest.approx(11800.0)
        assert flo["leverage_gap_buy"] == pytest.approx(1000.0)
        assert flo["leverage_room"] == pytest.approx(LEVERAGE_LIMIT_X * 6500.0 - 11800.0)
    else:
        assert leg["basis"] == pytest.approx(7500.0)                   # Mon 09:40 buy is HEAD lag
        assert flo["basis"] == pytest.approx(6500.0)                   # + Fri placeholder gap buy
        assert flo["gap_tickers"] == ["BBB"] and flo["gap_uncertain"] == pytest.approx(1000.0)
        assert flo["lag_adjustment"] == leg["lag_adjustment"] == pytest.approx(-300.0)


@pytest.mark.parametrize("frame_ok", [False, True])
def test_christmas_thursday_buys_are_the_gap(frame_ok):
    rows = [R("2026-12-24 10:00", "BUY", "BBB", 10),
            R("2026-12-24 16:00", "BUY", "AAA", 5, kind="placeholder")]
    w = _scenario(frame_ok, floor="2026-12-23 17:52", save="2026-12-25 11:00",
                  now="2026-12-25 11:30", rows=rows)
    leg, flo = _legacy(w), _floored(w)
    assert flo["basis"] == pytest.approx(6000.0)
    if frame_ok:
        assert leg["leverage_gross"] == pytest.approx(10000.0)
        assert flo["leverage_gross"] == pytest.approx(11500.0)
        assert flo["leverage_gap_buy"] == pytest.approx(1500.0)
    else:
        assert leg["basis"] == pytest.approx(7500.0)
        assert flo["gap_tickers"] == ["AAA", "BBB"]


@pytest.mark.parametrize("frame_ok", [False, True])
def test_christmas_a_fill_before_the_floor_is_not_the_gap(frame_ok):
    rows = [R("2026-12-24 12:30", "BUY", "BBB", 10)]
    w = _scenario(frame_ok, floor="2026-12-24 17:52", save="2026-12-26 11:00",
                  now="2026-12-26 11:30", rows=rows)
    leg, flo = _legacy(w), _floored(w)
    for k in ("state", "source", "basis", "leverage", "leverage_gross", "leverage_room"):
        assert flo[k] == pytest.approx(leg[k]) if isinstance(leg[k], float) else flo[k] == leg[k]


@pytest.mark.parametrize("frame_ok", [False, True])
def test_dst_change_weekend_placeholder_row_is_the_gap(frame_ok):
    rows = [R("2027-03-12 16:00", "BUY", "BBB", 10, kind="placeholder")]
    w = _scenario(frame_ok, floor="2027-03-12 17:52", save="2027-03-14 11:00",
                  now="2027-03-15 09:45", rows=rows)
    leg, flo = _legacy(w), _floored(w)
    if frame_ok:
        assert flo["leverage_gap_buy"] == pytest.approx(1000.0)
    else:
        assert leg["basis"] == pytest.approx(7000.0) and flo["basis"] == pytest.approx(6000.0)


def test_dst_floor_instant_is_utc_so_the_age_boundary_is_exact_across_the_change():
    floor = pd.Timestamp("2027-03-12T22:52:00Z")        # Fri 17:52 EST
    assert floor == U("2027-03-12 17:52")
    assert pd.Timestamp("2027-03-14T15:00:00Z") == U("2027-03-14 11:00")   # Sun 11:00 EDT

    def basis(now):
        return db_.budget_basis(11000.0, 7000.0, "levered", -4000.0,
                                pd.Timestamp("2027-03-14T15:00:00Z"), _df([]), None,
                                pd.Timestamp(now), age_from=floor, gap_floor=floor)
    assert basis("2027-03-19T22:52:00Z")["state"] == "ok"
    assert basis("2027-03-20T22:52:00Z")["state"] == "unknown"


@pytest.mark.parametrize("frame_ok", [False, True])
def test_after_hours_run_reads_the_afternoon_record(frame_ok):
    rows = [R("2026-12-22 14:00", "BUY", "BBB", 10),
            R("2026-12-22 17:00", "BUY", "BBB", 4)]
    w = _scenario(frame_ok, floor=FLOOR, save="2026-12-22 16:15", now="2026-12-22 20:00",
                  rows=rows)
    leg, flo = _legacy(w), _floored(w)
    if frame_ok:
        assert flo["leverage_gap_buy"] == pytest.approx(1000.0)
    else:
        assert leg["basis"] == pytest.approx(7000.0) and flo["basis"] == pytest.approx(6000.0)
        assert flo["lag_adjustment"] == leg["lag_adjustment"] == pytest.approx(-400.0)


@pytest.mark.parametrize("frame_ok", [False, True])
def test_recovery_a_fresh_record_stamp_leaves_the_old_buy_before_the_floor(frame_ok):
    rows = [R("2026-12-22 09:45", "BUY", "BBB", 20)]
    w = _scenario(frame_ok, floor="2026-12-22 16:10", save="2026-12-22 16:15",
                  now="2026-12-22 16:30", rows=rows)
    leg, flo = _legacy(w), _floored(w)
    for k in ("state", "source", "basis", "leverage", "leverage_gross", "leverage_room"):
        assert flo[k] == pytest.approx(leg[k]) if isinstance(leg[k], float) else flo[k] == leg[k]


# ============================================================== B7 inert / identical
def test_b7i_no_cash_check_and_the_sentinel_are_the_same_call():
    w = _b5()
    a = ec.resolve(w["gross"], w["cash_rec"], w["jnet"], w["jstate"], w["snapshot"], w["hold"],
                   w["px"], w["now"], trades_df=w["trades"])
    b = ec.resolve(w["gross"], w["cash_rec"], w["jnet"], w["jstate"], w["snapshot"], w["hold"],
                   w["px"], w["now"], trades_df=w["trades"], cash_check=ec.CASH_CHECK_UNSET)
    assert a == b
    assert "cash_check" not in a["budget_inputs"]
    assert set(a) == {"net", "state", "rec", "frame", "acct", "cash_as_of", "captured_at",
                      "budget_inputs"}
    assert "cash_check" not in ec.budget_inputs(1.0, 1.0, "levered", {"cash_balance": 1.0})


def test_budget_inputs_carries_cash_check_only_when_given():
    bi = ec.budget_inputs(1.0, 1.0, "levered", {"cash_balance": 1.0}, cash_check=None)
    assert "cash_check" in bi and bi["cash_check"] is None
    bi = ec.budget_inputs(1.0, 1.0, "levered", None, cash_check={"state": "none"})
    assert bi["cash_check"] == {"state": "none"}


_GAP_FIELDS = ("cash_check", "cash_floor", "gap_applied", "gap_adjustment", "gap_uncertain",
               "gap_tickers", "gap_buy_tickers", "leverage_gap_buy", "leverage_gap_tickers",
               "cash_withheld")


def _healthy_worlds():
    ts_fill = [R("2026-12-22 12:30", "BUY", "BBB", 4)]                       # after save + capture
    unknown = [R("2026-12-22 13:00", "BUY", "BBB", 3, kind="recorded"),
               R("2026-12-22 16:00", "BUY", "AAA", 2, kind="placeholder")]
    for frame in ("ok", "unpaired", "none"):
        for lev in ("levered", "unlevered"):
            for rowset in ("postsync", "unknown", "broker_called", "leverage_called"):
                base = dict(FROZEN)
                rows = {"postsync": ts_fill, "unknown": unknown,
                        "broker_called": ts_fill, "leverage_called": []}[rowset]
                cash = {"levered": -4000.0, "unlevered": 3000.0}[lev]
                snap = None if frame == "none" else dict(base)
                if rowset == "broker_called" and snap is not None:
                    snap = {"AAA": 10, "BBB": 50}
                    cash = -7000.0 if lev == "levered" else cash
                if rowset == "leverage_called":
                    cash = -5600.0 if lev == "levered" else cash
                capt = CAPT if frame != "unpaired" else "2026-12-22 08:00"
                yield (f"{frame}-{lev}-{rowset}",
                       dict(base=base, rows=rows, cash=cash, snap=snap, capt=capt))


_HEALTHY = list(_healthy_worlds())


@pytest.mark.parametrize("name,kw", _HEALTHY, ids=[n for n, _ in _HEALTHY])
@pytest.mark.parametrize("kind", ["legacy", "current_eq", "current_after", "hand", "none"])
def test_b7ii_every_no_floor_record_kind_equals_head(name, kw, kind):
    w = _world(stamp=ABSENT, **kw)
    stamp_for = {"legacy": ABSENT, "current_eq": "ET:" + SAVE, "current_after": "ET:2026-12-22 11:16",
                 "hand": "ET:" + FLOOR, "none": ABSENT}[kind]
    if kind == "hand":
        w["cash_rec"]["note"] = "Manual"
    if stamp_for is not ABSENT:
        w["cash_rec"][ca.AS_OF_KEY] = U(stamp_for[3:]).isoformat()
    if kind == "none":
        w["cash_rec"] = None
        w["jnet"], w["jstate"] = None, "unlevered"
    eff0, head = _run(w)
    eff1, got = _run(w, ca.decide(w["cash_rec"]))
    assert got.pop("cash_check") == {"legacy": ca.LEGACY, "current_eq": ca.CURRENT,
                                     "current_after": ca.CURRENT, "hand": ca.HAND,
                                     "none": ca.NONE}[kind]
    assert got.pop("cash_withheld") is False        # C5-2b: the only other key a check adds
    assert got == head
    bf0 = ec.broker_fields(head)
    bf1 = ec.broker_fields({**got, "cash_check": "x"})
    for k in _GAP_FIELDS:
        bf1.pop(k, None)
    assert bf1 == bf0
    assert set(bf0) == {"basis_source", "broker_gap", "called_by", "leverage", "leverage_max",
                        "leverage_room", "broker_rec",
                        # LeverageLimits C4: the drawdown tier's fields ride every budget dict
                        "limit_tier", "limit_normal", "tier_unread", "tier_why",
                        "tier_drawdown_pct", "tier_peak_date", "tier_as_of", "tier_lookback",
                        "tier_as_of_fell_back_from", "tier_fell_back_why"}


def test_b7_broker_fields_copies_the_new_fields_only_with_a_check():
    w = _b5()
    flo = _floored(w)
    fields = ec.broker_fields(flo)
    for k in _GAP_FIELDS:
        assert k in fields
    assert fields["cash_check"] == ca.FLOORED and fields["leverage_gap_buy"] == pytest.approx(2000.0)
    plain = ec.broker_fields(_legacy(w))
    assert not (set(_GAP_FIELDS) & set(plain))


def test_b7iv_post_sync_has_no_gap_key_without_a_floor_and_apply_ignores_a_zero_gap():
    w = _b5()
    frame = ec.resolve(w["gross"], w["cash_rec"], w["jnet"], w["jstate"], w["snapshot"],
                       w["hold"], w["px"], w["now"], trades_df=w["trades"])["frame"]
    post = ec.broker_post_sync(w["trades"], frame)
    assert "gap_buy" not in post and "gap_tickers" not in post
    basis = {"state": "ok", "basis": 6000.0, "source": "broker", "frame_adjust": 2000.0}
    a = ll.apply(basis, 12000.0, post_sync=post)
    b = ll.apply(basis, 12000.0, post_sync={**post, "gap_buy": 0.0})
    assert a == b
    c = ll.apply(basis, 12000.0, post_sync={**post, "gap_buy": 500.0})
    assert c["leverage_gross"] == pytest.approx(a["leverage_gross"] + 500.0)


@pytest.mark.parametrize("bad", [-1.0, float("nan"), "x", None])
def test_leverage_gap_buy_negative_or_unreadable_is_unknown(bad):
    post = {"buy": 0.0, "unknown_buy": 0.0, "sell": 0.0, "gap_buy": bad}
    basis = {"state": "ok", "basis": 6000.0, "source": "broker", "frame_adjust": 2000.0}
    out = ll.apply(basis, 12000.0, post_sync=post)
    assert out["state"] == "unknown" and out["reason"] == ll.UNMEASURED_REASON


def test_b7v_floored_with_an_empty_gap_and_a_fresh_floor_equals_legacy():
    for snap in (FROZEN, None):
        w = _b5(rows=(R("2026-12-20 10:00", "BUY", "AAA", 1),), snap=snap,
                stamp="ET:2026-12-22 11:00")
        leg, flo = _legacy(w), _floored(w)
        for k in ("state", "basis", "source", "reason", "leverage", "leverage_room"):
            assert flo.get(k) == leg.get(k)


# ============================================================== B8 property
_TICKERS = ["AAA", "BBB", "CCC", "DDD"]


def _case(rng):
    n = rng.randint(2, 4)
    tickers = _TICKERS[:n]
    base = {t: rng.choice([20, 50, 80]) for t in tickers}
    px = {t: round(rng.uniform(50, 150), 2) for t in tickers}
    floor = U(FLOOR)
    save = floor + pd.Timedelta(minutes=rng.randint(1, 2400))
    lo, hi = floor - pd.Timedelta(days=2), save + pd.Timedelta(days=1)
    rows = []
    for _ in range(rng.randint(0, 6)):
        tk = rng.choice(tickers)
        act = rng.choice(["BUY", "BUY", "SELL"])
        sh = rng.randint(1, 30) if act == "BUY" else rng.randint(1, 3)
        t = lo + (hi - lo) * rng.random()
        kind = rng.choice(["fill", "fill", "recorded", "placeholder"])
        if kind == "placeholder":
            d = t.tz_convert(ET).normalize() + pd.Timedelta(hours=16)
            t = d.tz_convert("UTC")
        rows.append((t.strftime("%Y-%m-%dT%H:%M:%SZ"), act, tk, sh,
                     round(px[tk] * rng.uniform(0.9, 1.1), 2), kind))
    mode = rng.choice(["frozen", "live", "partly", "none"])
    cash = rng.uniform(-9000, 6000)
    now = save + pd.Timedelta(hours=rng.randint(0, 9 * 24))
    paired = rng.random() < 0.8
    return base, px, rows, mode, cash, floor, save, now, paired


def _build_case(rng):
    base, px, rows, mode, cash, floor, save, now, paired = _case(rng)
    live = _hold_now(base, rows)
    if mode == "live":
        snap = dict(live)
    elif mode == "none":
        snap = None
    else:
        snap = dict(base)
        for t, a, tk, sh, _p, _k in rows:
            if pd.Timestamp(t) <= floor:
                snap[tk] += sh if a == "BUY" else -sh
        if mode == "partly":
            tk = rng.choice(sorted(snap))
            snap[tk] = max(0, snap[tk] + rng.choice([-5, 5]))
    capt = (save - pd.Timedelta(minutes=1 if paired else 180)).tz_convert(ET)
    w = _world(base=base, rows=rows, cash=cash,
               save=save.tz_convert(ET).strftime("%Y-%m-%d %H:%M:%S"),
               stamp=floor.isoformat(), snap=snap,
               capt=capt.strftime("%Y-%m-%d %H:%M:%S"),
               now=now.tz_convert(ET).strftime("%Y-%m-%d %H:%M:%S"), px=px)
    return w, px


def _sized_total(res, px, tickers):
    cands = [{"ticker": f"N{i}", "composite": 90 - i, "momentum": 1, "is_etf": False,
              "price": 50.0 + 25 * i, "sizing": {"shares": 40 // (i + 1)}} for i in range(3)]
    out = db_.allocate(res, {}, {}, cands)
    return sum((e.get("dollars") or 0.0) for e in out["per_ticker"].values())


def test_b8_property_floored_never_loosens_anything():
    rng = random.Random(20261223)
    seen = {"both_ok": 0, "legacy_called": 0, "legacy_not_ok": 0, "floor_moved": 0}
    for i in range(500):
        w, px = _build_case(rng)
        leg, flo = _legacy(w), _floored(w)
        ctx = f"case {i}"
        assert flo["cash_check"] == ca.FLOORED, ctx
        if leg["state"] != "ok" and leg["state"] != "called":
            seen["legacy_not_ok"] += 1
            assert flo["state"] == "unknown" or flo["state"] == leg["state"], ctx
            assert flo["state"] != "ok", ctx
        if leg["state"] == "called":
            seen["legacy_called"] += 1
            assert flo["state"] in ("called", "unknown"), ctx
        if leg["state"] == "ok" and flo["state"] == "ok":
            seen["both_ok"] += 1
            assert flo["source"] == leg["source"], ctx
            assert flo["basis"] <= leg["basis"] + 1e-6, ctx
            assert flo["leverage_room"] <= leg["leverage_room"] + 1e-6, ctx
            assert flo["leverage_gross"] >= leg["leverage_gross"] - 1e-6, ctx
            if flo["basis"] < leg["basis"] - 1e-6 or flo["leverage_gross"] > leg["leverage_gross"] + 1e-6:
                seen["floor_moved"] += 1
        if leg["state"] == "ok" and flo["state"] != "ok":
            assert flo["state"] in ("called", "unknown"), ctx
        assert _sized_total(flo, px, None) <= _sized_total(leg, px, None) + 1e-6, ctx
    # the generator must actually exercise the interesting branches
    assert seen["both_ok"] > 100 and seen["floor_moved"] > 20 and seen["legacy_not_ok"] > 5


# ============================================================== B9 C5-2 wiring tripwire
def _fn(tree, name):
    return next(n for n in ast.walk(tree)
                if isinstance(n, ast.FunctionDef) and n.name == name)


def _resolve_calls(fn):
    return [n for n in ast.walk(fn) if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute) and n.func.attr == "resolve"
            and isinstance(n.func.value, ast.Name) and n.func.value.id == "_effective_capital"]


_SITES = [
    ("app.py", "_effective_net_capital"),
    ("stock_analyzer/headless_alert_engine.py", "compute_morning_picks"),
    ("stock_analyzer/headless_alert_engine.py", "compute_watchlist_entries"),
]


def _site_calls(path, name):
    from pathlib import Path

    from tests._ast_cache import shared_tree
    root = Path(__file__).resolve().parent.parent
    return _resolve_calls(_fn(shared_tree(root / path), name))


@pytest.mark.parametrize("path,name", _SITES)
def test_b9_site_has_an_effective_capital_resolve_call(path, name):
    """Split out of the strict xfail below (C5-2a review note 4): a rename of the function or
    the call must fail HERE, not make the wiring xfail 'for the wrong reason'."""
    assert _site_calls(path, name), f"{name} has no _effective_capital.resolve call"


def _cash_check_is_a_decide_call(call):
    for k in call.keywords:
        if k.arg == "cash_check":
            v = k.value
            return (isinstance(v, ast.Call) and isinstance(v.func, ast.Attribute)
                    and v.func.attr == "decide")
    return False


@pytest.mark.parametrize("path,name", _SITES)
def test_b9_production_sites_pass_cash_check_decide(path, name):
    calls = _site_calls(path, name)
    assert calls
    assert all(_cash_check_is_a_decide_call(c) for c in calls)


# ============================================================== C5-2b: the 36 h rule through the engine
def _build_case_days(rng):
    """`_build_case` with the save 0-9 days after the stamp (`decide` floors only past 36 h)."""
    base, px, rows, mode, cash, floor, _save, _now, paired = _case(rng)
    save = floor + pd.Timedelta(seconds=rng.randint(0, 9 * 86400))
    now = save + pd.Timedelta(hours=rng.randint(0, 9 * 24))
    live = _hold_now(base, rows)
    if mode == "live":
        snap = dict(live)
    elif mode == "none":
        snap = None
    else:
        snap = dict(base)
        for t, a, tk, sh, _p, _k in rows:
            if pd.Timestamp(t) <= floor:
                snap[tk] += sh if a == "BUY" else -sh
    capt = (save - pd.Timedelta(minutes=1 if paired else 180)).tz_convert(ET)
    return _world(base=base, rows=rows, cash=cash,
                  save=save.tz_convert(ET).strftime("%Y-%m-%d %H:%M:%S"),
                  stamp=floor.isoformat(), snap=snap,
                  capt=capt.strftime("%Y-%m-%d %H:%M:%S"),
                  now=now.tz_convert(ET).strftime("%Y-%m-%d %H:%M:%S"), px=px), px


def test_c5_2b_property_decide_floors_only_past_36_hours_and_current_equals_legacy():
    rng = random.Random(20261224)
    seen = {"floored": 0, "current": 0}
    for i in range(500):
        w, px = _build_case_days(rng)
        rec = w["cash_rec"]
        chk = ca.decide(rec)
        gap = pd.Timestamp(rec["updated_at"]) - pd.Timestamp(rec[ca.AS_OF_KEY])
        ctx = f"case {i}: gap {gap}"
        if gap > pd.Timedelta(hours=36):
            seen["floored"] += 1
            assert chk["state"] == ca.FLOORED, ctx
            continue
        seen["current"] += 1
        assert chk["state"] == ca.CURRENT, ctx
        _eff0, head = _run(w)
        _eff1, got = _run(w, chk)
        assert got.pop("cash_check") == ca.CURRENT, ctx
        assert got.pop("cash_withheld") is False, ctx
        assert got == head, ctx
        assert _sized_total(got, px, None) == _sized_total(head, px, None), ctx
    assert seen["floored"] > 200 and seen["current"] > 30


# ----- N1: `frame_ok` means reconcile can actually compare
def _inputs_with_frame_edit(w, edit):
    chk = _floor_check(w["cash_rec"])
    eff = ec.resolve(w["gross"], w["cash_rec"], w["jnet"], w["jstate"], w["snapshot"],
                     w["hold"], w["px"], w["now"], trades_df=w["trades"], cash_check=chk)
    bi = dict(eff["budget_inputs"])
    bi["broker_frame"] = dict(bi["broker_frame"])
    edit(bi)
    return ec.reconciled_basis(bi, w["trades"], w["day"], w["now"])


@pytest.mark.parametrize("edit", [
    lambda bi: bi["broker_frame"].update(adjust=None),
    lambda bi: bi["broker_frame"].update(adjust=float("nan")),
    lambda bi: bi.update(gross_book=None),
], ids=["adjust-none", "adjust-nan", "gross-none"])
def test_n1_an_ok_frame_reconcile_cannot_compare_still_gets_the_journal_gap_subtraction(edit):
    w = _b5()
    res = _inputs_with_frame_edit(w, edit)
    assert res["gap_applied"] is True
    assert res["gap_adjustment"] == pytest.approx(-2000.0)


def test_n1_a_usable_ok_frame_still_skips_the_journal_gap_subtraction():
    res = _floored(_b5())
    assert res["gap_applied"] is False and res["gap_adjustment"] == 0.0


# ----- N2: the gap-buy cap leaves out the post-sync / unknown-time BUY shares of the same name
@pytest.mark.parametrize("diff,want", [(30, 2000.0), (25, 1500.0), (10, 0.0)])
def test_n2_gap_buy_cap_is_diff_minus_the_post_sync_buys(diff, want):
    df = _df([R("2026-12-22 09:45", "BUY", "BBB", 20), R("2026-12-22 12:30", "BUY", "BBB", 10)])
    post = ec.broker_post_sync(df, _frame([_row("BBB", diff)]), gap_floor=U(FLOOR))
    assert post["gap_buy"] == pytest.approx(want)
    assert post["gap_tickers"] == (["BBB"] if want else [])


def test_n2_unknown_time_buys_count_with_the_after_buys():
    df = _df([R("2026-12-22 09:45", "BUY", "BBB", 20),
              R("2026-12-22 13:00", "BUY", "BBB", 3, kind="recorded"),
              R("2026-12-22 12:30", "BUY", "BBB", 10)])
    post = ec.broker_post_sync(df, _frame([_row("BBB", 30)]), gap_floor=U(FLOOR))
    assert post["gap_buy"] == pytest.approx(1700.0)        # min(20, 30 - 10 - 3) * 100


def test_n2_other_tickers_post_sync_buys_do_not_reduce_the_cap():
    df = _df([R("2026-12-22 09:45", "BUY", "BBB", 20), R("2026-12-22 12:30", "BUY", "AAA", 10)])
    post = ec.broker_post_sync(df, _frame([_row("BBB", 20)]), gap_floor=U(FLOOR))
    assert post["gap_buy"] == pytest.approx(2000.0)


def test_n2_trades_after_split_carries_buy_shares_by_ticker():
    df = _df([R("2026-12-22 12:30", "BUY", "BBB", 10), R("2026-12-22 13:00", "BUY", "BBB", 3, kind="recorded"),
              R("2026-12-22 12:45", "SELL", "AAA", 5), R("2026-12-22 09:45", "BUY", "AAA", 7)])
    out = db_.trades_after_split(df, None, U(CAPT))
    assert out["buy_shares_by_ticker"] == {"BBB": 13.0}
    assert db_.trades_after_split(_df([]), None, U(CAPT))["buy_shares_by_ticker"] == {}


# ----- N3: the names and the withheld flag ride in broker_fields
def test_n3_leverage_gap_tickers_and_gap_buy_tickers_ride_in_broker_fields():
    w = _b5(rows=(R("2026-12-22 09:45", "BUY", "BBB", 20), R("2026-12-22 10:00", "SELL", "AAA", 1)))
    f = ec.broker_fields(_floored(w))
    assert f["leverage_gap_tickers"] == ["BBB"]
    wj = _b5(rows=(R("2026-12-22 09:45", "BUY", "BBB", 20), R("2026-12-22 10:00", "SELL", "AAA", 1)),
             snap=None)
    fj = ec.broker_fields(_floored(wj))
    assert fj["gap_tickers"] == ["AAA", "BBB"]
    assert fj["gap_buy_tickers"] == ["BBB"]              # the clause names buys only


def test_n3_cash_withheld_true_for_unread_and_for_a_floor_older_than_7_days():
    assert ec.broker_fields(_floored(_b5(stamp=None)))["cash_withheld"] is True
    old = _b5(stamp="ET:2026-12-10 10:00")
    res = _floored(old)
    assert res["state"] == "unknown" and "days old" in res["reason"]
    assert ec.broker_fields(res)["cash_withheld"] is True


def test_n3_cash_withheld_false_for_a_stale_updated_at_current_and_a_working_floor():
    stale = _b5(save="2026-12-10 11:15", stamp="ET:2026-12-09 10:00", capt="2026-12-10 11:14",
                now="2026-12-22 12:00")
    res = _floored(stale)
    assert res["state"] == "unknown" and "cash_floor_stale" not in res
    assert ec.broker_fields(res)["cash_withheld"] is False
    cur = _b5(stamp="ET:" + SAVE)
    assert ec.broker_fields(_run(cur, ca.decide(cur["cash_rec"]))[1])["cash_withheld"] is False
    assert ec.broker_fields(_floored(_b5()))["cash_withheld"] is False


def test_n3_no_cash_check_means_no_new_keys_in_broker_fields():
    plain = ec.broker_fields(_legacy(_b5()))
    for k in ("cash_withheld", "leverage_gap_tickers", "gap_buy_tickers"):
        assert k not in plain


def test_budget_basis_marks_a_floor_older_than_the_limit_as_the_cause():
    out = db_.budget_basis(12000.0, 8000.0, "levered", -4000.0, U(SAVE), _df([]), None, U(NOW),
                           age_from=U("2026-12-10 10:00"))
    assert out["state"] == "unknown" and out["cash_floor_stale"] is True
    ok = db_.budget_basis(12000.0, 8000.0, "levered", -4000.0, U(SAVE), _df([]), None, U(NOW),
                          age_from=U(FLOOR))
    assert ok["state"] == "ok" and not ok.get("cash_floor_stale")

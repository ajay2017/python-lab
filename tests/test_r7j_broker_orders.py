"""R7J C1a: `stock_analyzer.broker_orders`, the Q4 trust rules that attach Robinhood's
execution time to a SnapTrade activity (docs/plans/r7j-overnight-fill.md).

Golden rows from the owner's 2026-12-13 orders probe (v1 endpoint): the four
same-evening fills, AAPL SELL 4 @ 345 (placed 12-03 22:14 ET, executed 12-04 00:06
ET) and the ANT IPO order (placed 11-18 18:33, 1 of 15 filled, no `time_executed`).
"""
import ast
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from stock_analyzer import broker_orders as bo
from stock_analyzer import fill_session as fs
from stock_analyzer.market_time import ET

pytestmark = pytest.mark.fast


def et(y, mo, d, h=0, mi=0, s=0):
    return ET.localize(datetime(y, mo, d, h, mi, s))


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat()


def act(txn, tk, typ, units, placed, price=100.0):
    return {"id": txn, "type": typ, "symbol": {"symbol": tk}, "units": units if typ == "BUY" else -units,
            "price": price, "trade_date": iso(placed)}


def order(tk, typ, filled, total, placed, executed, status="EXECUTED"):
    o = {"universal_symbol": {"symbol": tk}, "action": typ, "filled_quantity": filled,
         "total_quantity": total, "time_placed": iso(placed), "status": status}
    if executed is not None:
        o["time_executed"] = iso(executed)
    return o


AAPL_P, AAPL_E = et(2026, 12, 3, 22, 14), et(2026, 12, 4, 0, 6)


def test_golden_rows_join_and_the_fill_dates_follow():
    rows = [("SPCX", "BUY", 5, et(2026, 10, 20, 16, 8), et(2026, 10, 20, 16, 8)),
            ("GOOGL", "BUY", 1, et(2026, 10, 28, 16, 6), et(2026, 10, 28, 16, 6)),
            ("OKTA", "BUY", 2, et(2026, 10, 28, 16, 9), et(2026, 10, 28, 16, 9)),
            ("DASH", "BUY", 5, et(2026, 10, 29, 16, 6), et(2026, 10, 29, 16, 6)),
            ("AAPL", "SELL", 4, AAPL_P, AAPL_E)]
    acts = [act(f"T{i}", tk, typ, n, p) for i, (tk, typ, n, p, _e) in enumerate(rows)]
    ords = [order(tk, typ, n, n, p, e) for tk, typ, n, p, e in rows]
    got = bo.executed_times_by_txn(acts, ords)
    assert set(got) == {f"T{i}" for i in range(5)}
    for i, (_tk, _typ, _n, p, e) in enumerate(rows):
        assert got[f"T{i}"] == e.astimezone(timezone.utc)
        fd = fs.fill_dates(p.date(), iso(p), got[f"T{i}"])
        assert fd["basis"] == "executed"
        assert fd["primary"] == (date_of(AAPL_E) if i == 4 else p.date())


def date_of(dt):
    return dt.astimezone(ET).date()


def test_orders_none_is_none_and_an_empty_feed_is_an_empty_dict():
    a = [act("A1", "AAPL", "SELL", 4, AAPL_P)]
    assert bo.executed_times_by_txn(a, None) is None
    assert bo.executed_times_by_txn(a, []) == {}
    assert bo.executed_times_by_txn(None, []) == {}
    assert bo.executed_times_by_txn([], [order("AAPL", "SELL", 4, 4, AAPL_P, AAPL_E)]) == {}


def test_ant_one_of_fifteen_with_no_execution_time_never_joins():
    placed = et(2026, 11, 18, 18, 33)
    a = [act("ANT1", "ANT", "BUY", 1, placed, 83.0)]
    o = order("ANT", "BUY", 1, 15, placed, None, status="NONE")
    assert bo.executed_times_by_txn(a, [o]) == {}
    # a synthetic ANT WITH time_executed is still rejected: filled != total
    o2 = order("ANT", "BUY", 1, 15, placed, et(2026, 11, 19, 10, 0), status="NONE")
    assert bo.executed_times_by_txn(a, [o2]) == {}


def test_the_v1_status_text_is_never_used():
    a = [act("A1", "AAPL", "SELL", 4, AAPL_P)]
    for status in ("NONE", "CANCELED", "weird", "", None):
        o = order("AAPL", "SELL", 4, 4, AAPL_P, AAPL_E, status=status)
        assert bo.executed_times_by_txn(a, [o]) == {"A1": AAPL_E.astimezone(timezone.utc)}, status
    # and a full-quantity order with an "open" word in its status but a fill time still joins
    o = order("AAPL", "SELL", 4, 4, AAPL_P, AAPL_E, status="OPEN")
    assert "A1" in bo.executed_times_by_txn(a, [o])


def test_same_ticker_and_action_are_required():
    a = [act("A1", "AAPL", "SELL", 4, AAPL_P)]
    assert bo.executed_times_by_txn(a, [order("AAPL", "BUY", 4, 4, AAPL_P, AAPL_E)]) == {}
    assert bo.executed_times_by_txn(a, [order("MSFT", "SELL", 4, 4, AAPL_P, AAPL_E)]) == {}


def test_quantities_must_agree_within_the_share_tolerance():
    a = [act("A1", "AAPL", "SELL", 4, AAPL_P)]
    assert bo.executed_times_by_txn(a, [order("AAPL", "SELL", 3, 4, AAPL_P, AAPL_E)]) == {}
    assert bo.executed_times_by_txn(a, [order("AAPL", "SELL", 4, 5, AAPL_P, AAPL_E)]) == {}
    assert bo.executed_times_by_txn(a, [order("AAPL", "SELL", 4, None, AAPL_P, AAPL_E)]) == {}
    assert bo.executed_times_by_txn(a, [order("AAPL", "SELL", 4.0004, 4.0004, AAPL_P, AAPL_E)]) != {}
    assert bo.executed_times_by_txn(a, [order("AAPL", "SELL", 4.5, 4.5, AAPL_P, AAPL_E)]) == {}


def test_placement_must_be_within_sixty_seconds():
    a = [act("A1", "AAPL", "SELL", 4, AAPL_P)]
    for secs, joins in ((59, True), (60, True), (61, False), (-59, True), (-61, False)):
        o = order("AAPL", "SELL", 4, 4, AAPL_P + timedelta(seconds=secs), AAPL_E + timedelta(minutes=1))
        assert (bo.executed_times_by_txn(a, [o]) != {}) is joins, secs


def test_two_orders_tied_in_the_same_minute_give_no_fill_time():
    a = [act("A1", "AAPL", "SELL", 4, AAPL_P)]
    o1 = order("AAPL", "SELL", 4, 4, AAPL_P, AAPL_E)
    o2 = order("AAPL", "SELL", 4, 4, AAPL_P + timedelta(seconds=20), AAPL_E + timedelta(minutes=5))
    assert bo.executed_times_by_txn(a, [o1, o2]) == {}


def test_one_order_behind_two_activities_gives_neither_a_fill_time():
    # the order of 5 filled as 2 + 3: neither activity's units equal the order's total
    a = [act("P2", "X", "BUY", 2, AAPL_P), act("P3", "X", "BUY", 3, AAPL_P)]
    assert bo.executed_times_by_txn(a, [order("X", "BUY", 5, 5, AAPL_P, AAPL_E)]) == {}
    # two identical activities and one identical order: the order can't be used twice
    a = [act("D1", "X", "BUY", 5, AAPL_P), act("D2", "X", "BUY", 5, AAPL_P)]
    assert bo.executed_times_by_txn(a, [order("X", "BUY", 5, 5, AAPL_P, AAPL_E)]) == {}
    # two identical activities and two identical orders: ambiguous, nothing
    assert bo.executed_times_by_txn(a, [order("X", "BUY", 5, 5, AAPL_P, AAPL_E),
                                        order("X", "BUY", 5, 5, AAPL_P, AAPL_E + timedelta(hours=1))]) == {}
    # two different minutes: each joins its own
    a = [act("D1", "X", "BUY", 5, AAPL_P), act("D2", "X", "BUY", 5, AAPL_P + timedelta(minutes=10))]
    o = [order("X", "BUY", 5, 5, AAPL_P, AAPL_E), order("X", "BUY", 5, 5, AAPL_P + timedelta(minutes=10),
                                                      AAPL_E + timedelta(minutes=10))]
    assert set(bo.executed_times_by_txn(a, o)) == {"D1", "D2"}


def test_execution_before_placement_is_rejected():
    a = [act("A1", "AAPL", "SELL", 4, AAPL_P)]
    assert bo.executed_times_by_txn(a, [order("AAPL", "SELL", 4, 4, AAPL_P, AAPL_P - timedelta(seconds=61))]) == {}
    assert bo.executed_times_by_txn(a, [order("AAPL", "SELL", 4, 4, AAPL_P, AAPL_P - timedelta(seconds=59))]) != {}


def test_a_bare_midnight_utc_or_a_missing_or_unreadable_execution_time_is_rejected():
    a = [act("A1", "AAPL", "SELL", 4, AAPL_P)]
    o = order("AAPL", "SELL", 4, 4, AAPL_P, None)
    o["time_executed"] = "2026-12-04T00:00:00.000000Z"
    assert bo.executed_times_by_txn(a, [o]) == {}
    o["time_executed"] = "2026-12-04"
    assert bo.executed_times_by_txn(a, [o]) == {}
    o["time_executed"] = "nonsense"
    assert bo.executed_times_by_txn(a, [o]) == {}
    del o["time_executed"]
    assert bo.executed_times_by_txn(a, [o]) == {}


def test_activities_without_the_needed_fields_get_nothing_and_a_repeated_id_is_read_once():
    good = act("A1", "AAPL", "SELL", 4, AAPL_P)
    o = [order("AAPL", "SELL", 4, 4, AAPL_P, AAPL_E)]
    for bad in (dict(good, id=None), dict(good, units=None), dict(good, units=0),
                dict(good, trade_date=None), dict(good, trade_date="2026-12-03"),
                dict(good, type="DIVIDEND"), dict(good, symbol=None)):
        assert bo.executed_times_by_txn([bad], o) == {}, bad
    assert bo.executed_times_by_txn([good, dict(good)], o) == {"A1": AAPL_E.astimezone(timezone.utc)}
    assert bo.executed_times_by_txn([dict(good, id=7)], o) == {"7": AAPL_E.astimezone(timezone.utc)}


def test_parse_v1_order():
    p = bo.parse_v1_order(order("aapl", "sell", 4, 4, AAPL_P, AAPL_E))
    assert p["ticker"] == "AAPL" and p["action"] == "SELL" and p["filled"] == 4.0 and p["total"] == 4.0
    assert p["placed"] == AAPL_P.astimezone(timezone.utc) and p["executed"] == AAPL_E.astimezone(timezone.utc)
    assert bo.parse_v1_order(order("AAPL", "SELL", None, 4, AAPL_P, None))["filled"] == 0.0
    assert bo.parse_v1_order(order("AAPL", "SELL", 0, None, AAPL_P, None))["total"] is None
    for bad in (None, {}, {"action": "BUY"}, dict(order("A", "BUY", 1, 1, AAPL_P, None), time_placed=None),
                dict(order("A", "BUY", 1, 1, AAPL_P, None), action="OPTION"),
                dict(order("A", "BUY", 1, 1, AAPL_P, None), universal_symbol=None)):
        assert bo.parse_v1_order(bad) is None, bad
    # a plain text `symbol` is the fallback ticker when there is no universal symbol
    o = order("X", "BUY", 1, 1, AAPL_P, None)
    o.pop("universal_symbol")
    o["symbol"] = "tsla"
    assert bo.parse_v1_order(o)["ticker"] == "TSLA"


class _SdkObj:
    """An SDK schema object: `.get` works like a dict's."""
    def __init__(self, d):
        self._d = d

    def get(self, k, default=None):
        return self._d.get(k, default)


def test_sdk_style_objects_are_read_like_dicts():
    o = _SdkObj(dict(order("AAPL", "SELL", 4, 4, AAPL_P, AAPL_E), universal_symbol=_SdkObj({"symbol": "AAPL"})))
    a = _SdkObj(dict(act("A1", "AAPL", "SELL", 4, AAPL_P), symbol=_SdkObj({"symbol": "AAPL"})))
    assert bo.executed_times_by_txn([a], [o]) == {"A1": AAPL_E.astimezone(timezone.utc)}


def test_module_is_pure():
    src = Path(bo.__file__).read_text(encoding="utf-8")
    mods = set()
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.Import):
            mods |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            mods.add(n.module)
            mods |= {f"{n.module}.{a.name}" for a in n.names}
    assert not any(m and (m.startswith("streamlit") or "snaptrade_client" in m
                          or m in ("stock_analyzer.db", "stock_analyzer.data")) for m in mods), mods

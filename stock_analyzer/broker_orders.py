"""R7J OvernightFillSession: read Robinhood's real fill times from SnapTrade's
orders feed (docs/plans/r7j-overnight-fill.md).

SnapTrade's activities feed dates a fill by its order PLACEMENT time; the v1 orders
endpoint (`account_information.get_user_account_orders`, state "all") carries
`time_executed`. This module is PURE: it takes the already-fetched payloads, parses
the orders and joins them to the BUY / SELL activities. Nothing here calls the
network or the database (the cron fetches; `snaptrade_client` owns the call).

Trust rule (owner decision Q4, 2026-12-13): an execution time is attached to an
activity only on an exact one-to-one join, because a wrong time would move a fill
to the wrong day:
  * same ticker and the same action;
  * the order's filled quantity, its total quantity and the activity's units agree
    within `BROKER_DRIFT_SHARE_TOL` (a partly filled or still-open order never
    joins: ANT's IPO order was 1 of 15 with no `time_executed`);
  * the order's `time_placed` is within `ORDER_ACTIVITY_PLACED_MATCH_SEC` of the
    activity's `trade_date`;
  * the order's `time_executed` parses, is not earlier than `time_placed` by more
    than `ORDER_ACTIVITY_PLACED_MATCH_SEC`, and is not exactly 00:00:00.000000 UTC
    (a padded date, not a time);
  * the order is the only candidate of that activity AND the activity is the only
    one that order could belong to (each order is used at most once; ties give no
    fill time for any of the activities involved).
The v1 order `status` text is never read: it was "NONE" for an order that had
filled in part. Out of scope here: an order feed for "open orders".
"""

from __future__ import annotations

import collections
from datetime import timedelta

from stock_analyzer import trade_time
from stock_analyzer.constants import BROKER_DRIFT_SHARE_TOL, ORDER_ACTIVITY_PLACED_MATCH_SEC
from stock_analyzer.fill_session import parse_utc

_TRADE_TYPES = ("BUY", "SELL")


def _g(obj, key, default=None):
    """dict-style get that tolerates SDK schema objects, attributes and None."""
    if obj is None:
        return default
    try:
        v = obj.get(key, default)
    except (AttributeError, TypeError):
        v = getattr(obj, key, default)
    return default if v is None else v


def _num(v):
    """A finite float, or None."""
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def _same(a: float, b: float) -> bool:
    return round(abs(a - b), 9) <= BROKER_DRIFT_SHARE_TOL


def _ticker(o) -> str:
    """Ticker of a v1 order (`universal_symbol.symbol` / `raw_symbol`, else a text
    `symbol`), upper-case, '' when absent."""
    us = _g(o, "universal_symbol", {})
    t = _g(us, "symbol") or _g(us, "raw_symbol")
    if not t:
        sym = _g(o, "symbol")
        t = sym if isinstance(sym, str) else None
    return str(t or "").strip().upper()


def _activity_ticker(a) -> str:
    sym = _g(a, "symbol")
    t = _g(sym, "symbol") if not isinstance(sym, str) else sym
    return str(t or "").strip().upper()


def parse_v1_order(o) -> "dict | None":
    """One v1 order as `{"ticker", "action", "filled", "total", "placed",
    "executed"}`, or None when it can't be used (no ticker, no BUY / SELL action
    or no readable `time_placed`). `filled` is 0.0 when absent, `total` None when
    absent or unreadable; `placed` / `executed` are tz-aware UTC datetimes
    (`executed` None when missing or unreadable)."""
    ticker = _ticker(o)
    action = str(_g(o, "action", "") or "").strip().upper()
    placed = parse_utc(_g(o, "time_placed"))
    if not ticker or action not in _TRADE_TYPES or placed is None:
        return None
    filled = _num(_g(o, "filled_quantity"))
    return {"ticker": ticker, "action": action,
            "filled": 0.0 if filled is None else filled,
            "total": _num(_g(o, "total_quantity")),
            "placed": placed, "executed": parse_utc(_g(o, "time_executed"))}


def executed_times_by_txn(activities, orders) -> "dict | None":
    """`{activity id (text): execution time (aware UTC datetime)}` for every BUY /
    SELL activity that joins exactly one order under the Q4 rules above.

    None when `orders` is None (the orders read failed: the caller falls back, it
    never reads that as "no fill times"). An empty dict means the read worked and
    nothing joined. Activities without an id, a ticker, positive units or a
    readable `trade_date` get nothing; a repeated activity id is read once.
    """
    if orders is None:
        return None
    parsed = [p for p in (parse_v1_order(o) for o in orders) if p is not None]
    acts: list = []
    seen: set = set()
    for a in (activities if activities is not None else []):
        typ = str(_g(a, "type", "") or "").strip().upper()
        tid = _g(a, "id")
        if typ not in _TRADE_TYPES or tid is None or str(tid) in seen:
            continue
        seen.add(str(tid))
        units = _num(_g(a, "units"))
        ts = parse_utc(_g(a, "trade_date"))
        tk = _activity_ticker(a)
        if not tk or units is None or abs(units) <= 0 or ts is None:
            continue
        acts.append((str(tid), tk, typ, abs(units), ts))
    slack = int(ORDER_ACTIVITY_PLACED_MATCH_SEC)
    cands: list = []
    for _tid, tk, typ, units, ts in acts:
        cands.append([
            i for i, o in enumerate(parsed)
            if o["ticker"] == tk and o["action"] == typ and o["total"] is not None
            and _same(o["filled"], units) and _same(o["total"], units)
            and abs((o["placed"] - ts).total_seconds()) <= slack])
    uses = collections.Counter(i for lst in cands for i in lst)
    out: dict = {}
    for (tid, *_rest), lst in zip(acts, cands):
        if len(lst) != 1 or uses[lst[0]] != 1:
            continue
        o = parsed[lst[0]]
        ex = o["executed"]
        if ex is None or trade_time.is_midnight_utc(ex) \
                or ex < o["placed"] - timedelta(seconds=slack):
            continue
        out[tid] = ex
    return out

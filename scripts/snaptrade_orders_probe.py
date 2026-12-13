#!/usr/bin/env python3
"""Read-only probe of SnapTrade's ORDERS endpoints for the connected account(s).

Why: the app reads only SnapTrade's activities feed, whose `trade_date` is the
order PLACEMENT time, so an order placed after the close that fills that evening
or the next session is dated a day early (R7J OvernightFillSession,
docs/plans/r7-failed-reads.md). The orders endpoints document `time_executed`
("when available"), `status` and `filled_quantity`. This probe answers, from the
owner's real account, the one question the R7J build waits on:

    Does Robinhood (through SnapTrade) report `time_executed`, and does it
    differ from the activity's `trade_date` for after-close orders?

It also lists open orders (resting limits, stop orders at the broker) for a
later design, and prints `data_freshness.as_of` where the endpoint returns it.

Read-only: no database, no writes, and it never places, cancels or replaces an
order. GET calls only: list accounts, list orders (each orders endpoint the
installed SDK has, `state=all`, last 90 days, SnapTrade's cap) and list
activities (the same 90 days, for the cross-check). No Supabase needed.
Order and account ids are masked to their last 4 characters; credentials are
never printed. Tickers, quantities and prices ARE printed: they are the point.

Run (bash):
    SNAPTRADE_CLIENT_ID=... SNAPTRADE_CONSUMER_KEY=... python scripts/snaptrade_orders_probe.py
PowerShell: set $env:SNAPTRADE_CLIENT_ID and $env:SNAPTRADE_CONSUMER_KEY first.
Optional: `--days N` (1-90, default 90); `--all` prints every order row
(default prints filled orders and open orders only).

Exit code: 0 success, 1 every orders call failed, 2 credentials missing.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import datetime, timezone  # noqa: E402

import pytz  # noqa: E402

from stock_analyzer import snaptrade_client  # noqa: E402
from stock_analyzer.constants import SNAPTRADE_REQUEST_TIMEOUT_SEC  # noqa: E402
from stock_analyzer.trade_entry_checks import session_hours  # noqa: E402

ET = pytz.timezone("America/New_York")
MAX_DAYS = 90          # SnapTrade caps `days` at 90 on the orders endpoints
# Statuses after which an order can no longer fill. Anything else with an open
# quantity is listed as "open". Upper-cased before comparing.
TERMINAL = {"EXECUTED", "FILLED", "CANCELED", "CANCELLED", "REJECTED", "EXPIRED",
            "FAILED", "NONE"}


# ---------------------------------------------------------------- pure helpers

def g(obj, key, default=None):
    """dict-style get that tolerates SDK schema objects and None."""
    try:
        v = obj.get(key, default)
    except Exception:
        return default
    return default if v is None else v


def mask(value) -> str:
    s = "" if value is None else str(value)
    return "(none)" if not s else "****" + s[-4:]


def parse_ts(value):
    """tz-aware UTC datetime from an ISO string / datetime, else None."""
    if value in (None, ""):
        return None
    try:
        if isinstance(value, datetime):
            dt = value
        else:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def to_et(dt):
    return None if dt is None else dt.astimezone(ET)


def placement_phase(placed_utc) -> str:
    """Where an order's placement time falls in its ET day:
    'off-session day' (weekend / NYSE holiday), 'pre-market' (before the open),
    'in session', 'after close' (at or after the regular or early close), or
    'unknown' (no usable time, or a bare midnight-UTC date)."""
    if placed_utc is None:
        return "unknown"
    if (placed_utc.hour, placed_utc.minute, placed_utc.second, placed_utc.microsecond) == (0, 0, 0, 0):
        return "unknown"          # a bare date SnapTrade padded to midnight UTC
    et = to_et(placed_utc)
    hours = session_hours(et.date())
    if hours is None:
        return "off-session day"
    open_et, close_et = hours
    if et < open_et:
        return "pre-market"
    if et >= close_et:
        return "after close"
    return "in session"


def fill_vs_placed(placed_utc, executed_utc) -> str:
    """'same ET day', 'filled N day(s) later', 'executed before placed (?)',
    or 'no time_executed'."""
    if executed_utc is None:
        return "no time_executed"
    if placed_utc is None:
        return "no time_placed"
    pd_, ed = to_et(placed_utc).date(), to_et(executed_utc).date()
    if ed == pd_:
        return "same ET day"
    if ed < pd_:
        return "executed before placed (?)"
    n = (ed - pd_).days
    return f"filled {n} day{'s' if n != 1 else ''} later"


def order_ticker(o) -> str:
    """Ticker from a v1 order (`universal_symbol.symbol` / `symbol`) or a
    v2 / all-orders order (`legs[0].instrument.symbol`)."""
    us = g(o, "universal_symbol", {})
    t = g(us, "symbol") or g(us, "raw_symbol")
    if not t:
        sym = g(o, "symbol")
        t = sym if isinstance(sym, str) else None
    if not t:
        legs = g(o, "legs", []) or []
        if legs:
            inst = g(legs[0], "instrument", {})
            t = g(inst, "symbol") or g(inst, "raw_symbol")
    return str(t or "?").upper()


def order_action(o) -> str:
    a = g(o, "action")
    if not a:
        legs = g(o, "legs", []) or []
        a = g(legs[0], "action") if legs else None
    return str(a or "?").upper()


def order_kind(o) -> str:
    """'market' / 'limit' / 'stop' / ... from either schema."""
    ot = g(o, "order_type")
    if isinstance(ot, str):
        return ot
    return str(g(ot, "kind") or g(ot, "raw_type") or "?")


def order_prices(o) -> str:
    ot = g(o, "order_type")
    parts = []
    for k in ("limit_price", "stop_price"):
        v = g(o, k)
        if v is None and not isinstance(ot, str):
            v = g(ot, k)
        if v is not None:
            parts.append(f"{k.split('_')[0]}={v}")
    return " ".join(parts)


def is_open(o) -> bool:
    status = str(g(o, "status", "")).upper()
    try:
        open_q = float(g(o, "open_quantity", 0) or 0)
    except Exception:
        open_q = 0.0
    return status not in TERMINAL and (open_q > 0 or status in {"PENDING", "ACCEPTED", "OPEN",
                                                               "PARTIAL", "TRIGGERED", "QUEUED"})


def filled_qty(o) -> float:
    try:
        return float(g(o, "filled_quantity", 0) or 0)
    except Exception:
        return 0.0


# ---------------------------------------------------------------- SnapTrade calls

def _scrub(text: str) -> str:
    for secret in snaptrade_client._snaptrade_app_creds():
        if secret:
            text = text.replace(secret, "[redacted]")
    return text


def _fmt_exc(e) -> str:
    out = type(e).__name__
    status = getattr(e, "status", None)
    body = getattr(e, "body", None)
    if status is not None:
        out += f" status={status}"
    if body:
        out += f" body={body}"
    return _scrub(out)


def _call(fn, **kwargs):
    resp = snaptrade_client._call_with_timeout(fn, (), kwargs, SNAPTRADE_REQUEST_TIMEOUT_SEC)
    return resp.body


def _orders_endpoints(client):
    """(label, bound method) for every orders endpoint this SDK version has."""
    out = []
    ai = getattr(client, "account_information", None)
    ex = getattr(client, "experimental_endpoints", None)
    for owner, name, label in (
        (ai, "get_all_account_orders", "orders/all (new)"),
        (ai, "get_user_account_orders", "orders (v1)"),
        (ex, "get_user_account_orders_v2", "orders/v2 (experimental)"),
    ):
        fn = getattr(owner, name, None) if owner is not None else None
        if fn is not None:
            out.append((label, fn))
    return out


def _results(body):
    """Order list + as_of from either a bare list or {results, data_freshness}."""
    if isinstance(body, (list, tuple)):
        return list(body), None
    results = g(body, "results")
    if results is None:
        results = g(body, "orders", [])
    as_of = g(g(body, "data_freshness", {}), "as_of")
    return list(results or []), as_of


# ---------------------------------------------------------------- report

def _print_order_rows(orders, show_all: bool) -> None:
    rows = [o for o in orders if show_all or filled_qty(o) > 0 or is_open(o)]
    rows.sort(key=lambda o: parse_ts(g(o, "time_placed")) or datetime.min.replace(tzinfo=timezone.utc))
    print(f"  {'placed ET':<17} {'phase':<15} {'executed ET':<17} {'fill vs placed':<22} "
          f"{'tkr':<6} {'act':<5} {'status':<10} {'filled/total':<14} {'exec px':<10} type / prices / id")
    for o in rows:
        p, e = parse_ts(g(o, "time_placed")), parse_ts(g(o, "time_executed"))
        pe, ee = to_et(p), to_et(e)
        print(f"  {pe.strftime('%Y-%m-%d %H:%M') if pe else '-':<17} {placement_phase(p):<15} "
              f"{ee.strftime('%Y-%m-%d %H:%M') if ee else '-':<17} {fill_vs_placed(p, e):<22} "
              f"{order_ticker(o):<6} {order_action(o):<5} {str(g(o, 'status', '?')):<10} "
              f"{str(g(o, 'filled_quantity', '-')) + '/' + str(g(o, 'total_quantity', '-')):<14} "
              f"{str(g(o, 'execution_price', '-')):<10} {order_kind(o)} {order_prices(o)} "
              f"tif={g(o, 'time_in_force', '-')} id={mask(g(o, 'brokerage_order_id'))}")


def _summary(label: str, orders, as_of) -> dict:
    filled = [o for o in orders if filled_qty(o) > 0]
    with_exec = [o for o in filled if parse_ts(g(o, "time_executed")) is not None]
    with_placed = [o for o in orders if parse_ts(g(o, "time_placed")) is not None]
    after_close = [o for o in filled if placement_phase(parse_ts(g(o, "time_placed"))) == "after close"]
    later = [o for o in filled
             if fill_vs_placed(parse_ts(g(o, "time_placed")), parse_ts(g(o, "time_executed"))).startswith("filled ")]
    statuses: dict[str, int] = {}
    for o in orders:
        s = str(g(o, "status", "?"))
        statuses[s] = statuses.get(s, 0) + 1
    print(f"  orders returned: {len(orders)}  (as_of: {as_of or 'not returned'})")
    print(f"  statuses: {dict(sorted(statuses.items()))}")
    print(f"  time_placed present: {len(with_placed)} of {len(orders)}")
    print(f"  filled orders: {len(filled)}; time_executed present on {len(with_exec)} of them")
    print(f"  filled orders placed after the close: {len(after_close)}; "
          f"filled on a later ET day than placed: {len(later)}")
    print(f"  open orders: {sum(1 for o in orders if is_open(o))}")
    return {"label": label, "filled": len(filled), "with_exec": len(with_exec),
            "after_close": len(after_close), "later": len(later)}


def _cross_check(activities, orders) -> None:
    """Pair each BUY/SELL activity with a filled order of the same ticker, action
    and quantity whose placement time equals the activity's trade_date (to the
    minute), and print the activity date next to the order's execution date."""
    if not activities:
        print("  (no activities returned)")
        return
    used = set()
    shown = 0
    for a in activities:
        typ = str(g(a, "type", "")).upper()
        if typ not in ("BUY", "SELL"):
            continue
        sym = g(g(a, "symbol", {}), "symbol") or "?"
        try:
            units = abs(float(g(a, "units", 0) or 0))
        except Exception:
            units = 0.0
        a_ts = parse_ts(g(a, "trade_date"))
        best = None
        for i, o in enumerate(orders):
            if i in used or order_ticker(o) != str(sym).upper() or order_action(o) != typ:
                continue
            if abs(filled_qty(o) - units) > 1e-6:
                continue
            p = parse_ts(g(o, "time_placed"))
            if a_ts is not None and p is not None and abs((p - a_ts).total_seconds()) <= 60:
                best = i
                break
        a_et = to_et(a_ts)
        if best is None:
            print(f"  {sym:<6} {typ:<4} {units:g} sh  activity {a_et.strftime('%Y-%m-%d %H:%M') if a_et else '-'} ET"
                  f"  -> no order with the same placement minute")
            continue
        used.add(best)
        o = orders[best]
        e = to_et(parse_ts(g(o, "time_executed")))
        verdict = fill_vs_placed(a_ts, parse_ts(g(o, "time_executed")))
        print(f"  {sym:<6} {typ:<4} {units:g} sh  activity {a_et.strftime('%Y-%m-%d %H:%M') if a_et else '-'} ET"
              f"  = placed; executed {e.strftime('%Y-%m-%d %H:%M') if e else '-'} ET  ({verdict})"
              f"  act px {g(a, 'price', '-')} vs exec px {g(o, 'execution_price', '-')}")
        shown += 1
    print(f"  paired {shown} BUY/SELL activities with an order")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--days", type=int, default=MAX_DAYS)
    ap.add_argument("--all", action="store_true", help="print every order, not only filled / open")
    args = ap.parse_args(argv)
    days = max(1, min(MAX_DAYS, args.days))

    if not snaptrade_client.has_snaptrade():
        print("SnapTrade credentials missing: set SNAPTRADE_CLIENT_ID and "
              "SNAPTRADE_CONSUMER_KEY in the environment.")
        return 2

    try:
        import snaptrade_client as _sdk
        sdk_ver = getattr(_sdk, "__version__", "?")
    except Exception:
        sdk_ver = "?"
    print(f"SnapTrade SDK {sdk_ver}; window {days} days; read-only GETs only.")

    client = snaptrade_client._client()
    endpoints = _orders_endpoints(client)
    print("Orders endpoints in this SDK: " + (", ".join(l for l, _ in endpoints) or "none"))
    if not any(l.startswith("orders/all") for l, _ in endpoints):
        print("  (orders/all is not in this SDK version; the older endpoints carry the same "
              "time_placed / time_executed fields)")

    try:
        accounts = _call(client.account_information.list_user_accounts)
    except Exception as e:
        print(f"accounts call failed: {_fmt_exc(e)}")
        return 1

    calls = failures = 0
    verdicts = []
    for acct in accounts or []:
        acct_id = g(acct, "id")
        print(f"\n######## {g(acct, 'institution_name')} | {g(acct, 'name')} | "
              f"number {mask(g(acct, 'number'))} | id {mask(acct_id)}")
        best_orders = None
        for label, fn in endpoints:
            calls += 1
            print(f"\n=== {label} ===")
            try:
                body = _call(fn, account_id=acct_id, state="all", days=days)
            except Exception as e:
                failures += 1
                print(f"  call failed: {_fmt_exc(e)}")
                continue
            orders, as_of = _results(body)
            verdicts.append(_summary(label, orders, as_of))
            _print_order_rows(orders, args.all)
            if best_orders is None and orders:
                best_orders = orders

        print("\n=== Activities vs orders (activity trade_date should equal time_placed) ===")
        try:
            activities = snaptrade_client.get_account_activities(acct_id, days)
        except Exception as e:
            activities = None
            print(f"  activities call failed: {_fmt_exc(e)}")
        if activities is None:
            print("  (activities unavailable)")
        else:
            _cross_check(activities, best_orders or [])

    print("\n=== Verdict (what R7J needs) ===")
    for v in verdicts:
        print(f"- {v['label']}: time_executed on {v['with_exec']} of {v['filled']} filled orders; "
              f"{v['after_close']} placed after the close; {v['later']} filled on a later ET day")
    print("If time_executed is present on (nearly) every filled order, R7J can date fills "
          "by the real fill time and keep the after-close rule only as the fallback.")

    return 1 if calls and failures == calls else 0


if __name__ == "__main__":
    sys.exit(main())

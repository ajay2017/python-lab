"""Shared fixture rows for the LeverageLimits C4 drawdown-tier tests.

A drawdown read needs at least `LEVERAGE_TIER_MIN_USABLE_ROWS` usable account records in its window
(coverage rule, equity_drawdown._read). Tests that are about something else (the boundary, the
fallback, the flows) pad their few interesting rows with flat usable records through `pad_before`,
so the constant is never monkeypatched away.

A row is `{snapshot_date, net_equity, leverage, cash_as_of "<date>T21:00:30Z", journal_max_trade_id
None}`: 21:00:30Z is 16:00:30 EST and 17:00:30 EDT, settled under both."""
from stock_analyzer.constants import LEVERAGE_TIER_MIN_USABLE_ROWS
from stock_analyzer.equity_drawdown import _num, _parse_date
from stock_analyzer.performance_review import prior_trading_day


def usable_row(d, eq, cash=None, **kw):
    r = {"snapshot_date": d, "net_equity": eq, "leverage": 2.0,
         "cash_as_of": f"{d}T21:00:30Z" if cash is None else cash,
         "journal_max_trade_id": None}
    r.update(kw)
    return r


def flat_run(end, n, eq):
    """`n` flat usable rows on the `n` NYSE sessions ending at `end` (a date), inclusive."""
    out, d = [], end
    for _ in range(n):
        out.append(usable_row(d.isoformat(), eq))
        d = prior_trading_day(d)
    return sorted(out, key=lambda r: r["snapshot_date"])


def pad_before(rows, n=None, eq=None):
    """`rows` with `n` (default `LEVERAGE_TIER_MIN_USABLE_ROWS`) flat usable rows on the sessions
    just before the earliest row, at `eq` (default: that earliest row's equity). A pad equal to the
    earliest row never takes the peak from it (a tie goes to the latest date), and it sits before
    every flow a test dates, so the chained index and the drawdown are unchanged."""
    n = LEVERAGE_TIER_MIN_USABLE_ROWS if n is None else n
    dated = [(_parse_date(r["snapshot_date"]), r) for r in rows]
    dated = [(d, r) for d, r in dated if d is not None]
    first_d, first_r = min(dated, key=lambda x: x[0])
    use = eq if eq is not None else _num(first_r.get("net_equity"))
    return flat_run(prior_trading_day(first_d), n, use) + list(rows)

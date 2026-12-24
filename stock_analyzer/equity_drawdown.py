"""Account equity drawdown (LeverageLimits C0 + C4, 2026-12-24).

C0 moved the deposit / withdrawal event parser and `flow_adjusted_equity_series` unchanged out of
the retired `leverage_giveback.py` (docs/plans/leverage-limits-b.md). C4 adds the drawdown read
the leverage limit's drawdown tier uses: `read` measures the previous completed session's account
record against its flow-adjusted high over the last `LEVERAGE_GIVEBACK_LOOKBACK_DAYS` NYSE
sessions (`LEVERAGE_GIVEBACK_DRAWDOWN_PCT` is compared in `leverage_limits.limit_for`, never here),
and `tier_ctx` masks the account history against the trade journal first. Sell leg C reuses `read`.

Pure logic: no Streamlit, no DB calls. The caller reads the `account_daily_snapshots` rows and
the `account_flows` ledger and passes them in. This module must not import
`stock_analyzer.margin`, `streamlit`, `leverage_limits` or `daily_budget` (the leverage limit's
fences; tests/test_equity_drawdown.py).

A usable record is not masked by `account_row_trust.exclude_stale_rows`, has a finite equity and
passes `performance_review.valid_account_snapshot_row` (cash read on the row's ET date at or after
`ALERT_EOD_HOUR_ET`). The as-of session is the last NYSE session strictly before today ET, all day
(the `market_trend.as_of_session` rule). When that record can't be used the read falls back up to
`LEVERAGE_TIER_ASOF_FALLBACK_SESSIONS` earlier sessions (and names the date it used); a record
that couldn't be checked against the journal never falls back. Fewer than
`LEVERAGE_TIER_MIN_USABLE_ROWS` usable records in the window is unread. Anything unreadable is an
"unread" result, which `leverage_limits.limit_for` decides as the lower tier.
"""

from __future__ import annotations

import math
from datetime import date as _date, datetime as _datetime

from stock_analyzer import account_row_trust
from stock_analyzer.constants import (
    LEVERAGE_GIVEBACK_LOOKBACK_DAYS,
    LEVERAGE_TIER_ASOF_FALLBACK_SESSIONS,
    LEVERAGE_TIER_MIN_USABLE_ROWS,
)
from stock_analyzer.market_time import ET
from stock_analyzer.performance_review import prior_trading_day, valid_account_snapshot_row

STATE_MEASURED = "measured"
STATE_UNREAD = "unread"

# Fixed reasons an unread result carries (the tier's clause prints them).
WHY_LOAD = "the account history couldn't be loaded"
WHY_CHECK = "the account history couldn't be checked against the trade journal"
WHY_FLOWS = "deposits and withdrawals couldn't be read"
WHY_DATE = "today's date couldn't be read"
WHY_NO_HIGH = "no account record in the window has a positive equity figure"
WHY_ERROR = "the drawdown check failed with an error"

# Why a fallback happened (the text inside the clause's parentheses).
FELL_BACK_MISMATCH = "a trade logged after it"
FELL_BACK_ABSENT = "no record"
FELL_BACK_NO_EQUITY = "no equity figure"
FELL_BACK_UNSETTLED = "its cash wasn't read after the close"

# Float-noise guard on the drawdown percent only (0.9 / 1.0 - 1 reads -9.999999999999998, which
# would miss a drawdown of exactly the line). Not a decision threshold.
_PCT_DECIMALS = 6

_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _fmt_session(d) -> str:
    """'Wed Dec 23' (day without a leading zero, on every platform): the same text as
    `market_trend.fmt_session`, without importing it."""
    return f"{_WEEKDAYS[d.weekday()]} {_MONTHS[d.month - 1]} {d.day}"


def _parse_date(x):
    """Best-effort -> datetime.date, or None. Accepts date/datetime/str/
    pandas Timestamp without requiring pandas (imported lazily, defensively).
    A NaT (which is a `datetime` subclass whose `.date()` is NaT) is None."""
    if x is None:
        return None
    if isinstance(x, _datetime):
        d = x.date()
        return None if d != d else d
    if isinstance(x, _date):
        return x
    try:
        import pandas as _pd  # lazy — keeps a bare-python import path usable
        ts = _pd.Timestamp(x)
        if _pd.isna(ts):
            return None
        return ts.date()
    except Exception:
        try:
            return _datetime.strptime(str(x)[:10], "%Y-%m-%d").date()
        except Exception:
            return None


def _num(x):
    """Coerce a row field to float, treating None/NaN/inf/non-numeric as
    missing (-> None).

    `db.load_account_daily_snapshots()` returns a pandas DataFrame, and a
    DataFrame stores a NULL numeric column as `float('nan')`, not `None` —
    `x is not None` alone silently passes a NaN through as if it were a real
    measurement (`feedback_none_sentinel_meets_pandas`). Every row-field read
    in this module MUST go through this, never a bare `.get()`."""
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    if v != v or v in (float("inf"), float("-inf")):  # v != v <=> NaN
        return None
    return v


def _parsed_flow_events(flows) -> list:
    """`flows` (account_flows-shaped list, or None/[]) -> a sorted list of
    (date, signed_amount) tuples — 'deposit' positive, 'withdrawal' negative.
    Rows of any other type ('baseline', unknown), or with an unreadable date
    or amount, are excluded, never guessed."""
    flow_events = []
    if flows:
        for f in flows:
            t = str(f.get("flow_type") or "").strip().lower()
            if t not in ("deposit", "withdrawal"):
                continue  # baseline/unknown — excluded, never guessed
            fd = _parse_date(f.get("flow_date"))
            if fd is None:
                continue
            amt = _num(f.get("amount"))
            if amt is None:
                continue
            signed = amt if t == "deposit" else -amt
            flow_events.append((fd, signed))
    flow_events.sort(key=lambda x: x[0])
    return flow_events


# ── Flow-adjusted equity series ───────────────────────────────────────────

def flow_adjusted_equity_series(rows: list, flows) -> tuple:
    """Return (adjusted_equity_series, flows_checked).

    `rows` is a list of daily_snapshots-shaped dicts (ascending by date) —
    the same shape `account.compute_account_snapshot` produces, i.e. each
    row carries at least {snapshot_date, net_equity}. `flows` is the
    account_flows-shaped list `db.load_account_flows_for_dedup_check()`
    returns, or None (the offline sentinel — "couldn't check", distinct
    from an empty list, "checked, none found").

    Each day's RAW net_equity is adjusted by subtracting the net signed
    deposit/withdrawal flow since the window's first row (exclusive) through
    that day (inclusive) — 'deposit' is positive, 'withdrawal' negative,
    the SAME sign convention `account.money_weighted_return` already uses.
    Subtracting a withdrawal's negative contribution ADDS it back (so a
    real cash-out doesn't masquerade as a market loss); subtracting a
    deposit's positive contribution REMOVES its boost (so a real deposit
    doesn't mask a real loss underneath it).

    `flows=None` naturally falls through to zero adjustment for every row
    (no flow events built), so the series still returns on UNADJUSTED
    equity rather than refusing — `flows_checked=False` is the caller's
    signal that the flows went unread. A null `net_equity` row is carried
    through as `None` (never coerced to 0), consistent with "skip at the
    peak search", never "treat as zero".
    """
    flows_checked = flows is not None
    flow_events = _parsed_flow_events(flows)

    if not rows:
        return [], flows_checked

    window_start = _parse_date(rows[0].get("snapshot_date"))

    adjusted = []
    for r in rows:
        raw = _num(r.get("net_equity"))
        d = _parse_date(r.get("snapshot_date"))
        if raw is None or d is None or window_start is None:
            adjusted.append(None)
            continue
        net_flow = sum(amt for (fd, amt) in flow_events if window_start < fd <= d)
        adjusted.append(raw - net_flow)
    return adjusted, flows_checked


# ── The drawdown read (LeverageLimits C4) ─────────────────────────────────

def _unread(why, as_of=None, lookback=None) -> dict:
    """An unread result: every key `read` returns, `state` "unread" and the reason."""
    return {
        "state": STATE_UNREAD,
        "drawdown_pct": None,
        "peak_date": None,
        "as_of": as_of.isoformat() if as_of is not None else None,
        "as_of_fell_back_from": None,
        "fell_back_why": None,
        "why": why,
        "lookback": lookback,
        "peak_sessions_ago": None,
        "rows_used": 0,
    }


def unread_ctx(why, as_of=None) -> dict:
    """The tier input for a drawdown that couldn't be read: `{"drawdown": <unread result>}`."""
    return {"drawdown": _unread(why, as_of)}


def _walk_back(d, n):
    """The NYSE session `n` sessions before `d` (`n` 0 is `d` itself)."""
    for _ in range(max(0, int(n))):
        d = prior_trading_day(d)
    return d


def _rows_of(snapshots):
    """Snapshot rows as a list of dicts (a DataFrame or a list of dicts)."""
    if hasattr(snapshots, "to_dict"):
        return snapshots.to_dict("records")
    return [dict(r) for r in snapshots]


def _classify(d, by_date, excluded_reason):
    """(row or None, kind, text) for the candidate as-of date `d`. kind is "usable",
    "absent", "mismatch", "unchecked", "no_equity" or "unsettled"; text is the unread reason."""
    day = _fmt_session(d)
    row = by_date.get(d)
    if row is None:
        return None, "absent", f"there is no account record for the {day} close"
    if d in excluded_reason:
        if excluded_reason[d] in account_row_trust.UNCHECKED_REASONS:
            return row, "unchecked", (
                f"the {day} close record couldn't be checked against the trade journal")
        return row, "mismatch", (
            f"the {day} close record doesn't match the trade journal yet "
            "(a trade logged after it)")
    if _num(row.get("net_equity")) is None:
        return row, "no_equity", f"the {day} close record has no equity figure"
    if not valid_account_snapshot_row(row):
        return row, "unsettled", (
            f"the {day} close record's cash wasn't read after that day's close")
    return row, "usable", None


_FELL_BACK_WHY = {
    "absent": FELL_BACK_ABSENT,
    "mismatch": FELL_BACK_MISMATCH,
    "no_equity": FELL_BACK_NO_EQUITY,
    "unsettled": FELL_BACK_UNSETTLED,
}


def _read(snapshots_df, flows, now_et, excluded, lb) -> dict:
    if isinstance(lb, bool) or not isinstance(lb, int) or lb <= 0:
        return _unread(WHY_ERROR, None, lb)
    try:
        today = now_et.astimezone(ET).date() if now_et.tzinfo is not None else now_et.date()
        as_of0 = prior_trading_day(today)
    except Exception:
        return _unread(WHY_DATE, None, lb)
    if snapshots_df is None:
        return _unread(WHY_LOAD, as_of0, lb)
    if flows is None:
        return _unread(WHY_FLOWS, as_of0, lb)

    by_date = {}
    for r in _rows_of(snapshots_df):
        d = _parse_date(r.get("snapshot_date"))
        if d is not None:
            by_date[d] = r                      # the last row of a duplicated date wins
    excluded_reason = {}
    for x in excluded or ():
        d = _parse_date(x.get("snapshot_date"))
        if d is not None:
            excluded_reason[d] = x.get("reason")

    # The as-of fallback: the previous completed session, then up to
    # LEVERAGE_TIER_ASOF_FALLBACK_SESSIONS earlier ones.
    as_of = None
    first_fail = None
    for step in range(max(0, int(LEVERAGE_TIER_ASOF_FALLBACK_SESSIONS)) + 1):
        cand = _walk_back(as_of0, step)
        _row, kind, text = _classify(cand, by_date, excluded_reason)
        if kind == "usable":
            as_of = cand
            break
        if kind == "unchecked":                 # never falls back past a row that couldn't be checked
            return _unread(text, as_of0, lb)
        if first_fail is None:
            first_fail = (kind, text)
    if as_of is None:
        return _unread(first_fail[1], as_of0, lb)

    start = _walk_back(as_of, lb - 1)
    usable = []
    for d in sorted(by_date):
        if d < start or d > as_of:
            continue
        row, kind, _text = _classify(d, by_date, excluded_reason)
        if kind == "usable":
            usable.append((d, _num(row.get("net_equity"))))

    if len(usable) < LEVERAGE_TIER_MIN_USABLE_ROWS:
        # Too few usable records to call a high: the lower tier applies (a thin window would
        # read the as-of record against itself, or against a peak that isn't the real one).
        out = _unread(
            f"only {len(usable)} of the last {lb} session records can be used "
            f"(at least {LEVERAGE_TIER_MIN_USABLE_ROWS} are needed)", as_of0, lb)
        out["rows_used"] = len(usable)
        return out

    events = _parsed_flow_events(flows)
    if any(eq <= 0 for _d, eq in usable):
        return _unread(WHY_NO_HIGH, as_of0, lb)
    # A chained, time-weighted index: each step's return is its equity change net of the flows
    # that landed in it, so a deposit or withdrawal anywhere in the window never reads as a
    # market move and never mis-sizes the denominator.
    idx = [1.0]
    for i in range(1, len(usable)):
        (d0, e0), (d1, e1) = usable[i - 1], usable[i]
        flow = sum(amt for (fd, amt) in events if d0 < fd <= d1)
        idx.append(idx[-1] * (e1 - flow) / e0)
    if not all(math.isfinite(v) for v in idx):
        return _unread(WHY_ERROR, as_of0, lb)
    peak_i = 0
    for i, v in enumerate(idx):
        if v >= idx[peak_i]:                    # a tie goes to the latest date
            peak_i = i
    if idx[peak_i] <= 0:
        return _unread(WHY_NO_HIGH, as_of0, lb)
    dd = round((idx[-1] / idx[peak_i] - 1.0) * 100.0, _PCT_DECIMALS)
    if not math.isfinite(dd):
        return _unread(WHY_ERROR, as_of0, lb)

    peak_date = usable[peak_i][0]
    ago, cur = 0, as_of
    while cur > peak_date:
        cur = prior_trading_day(cur)
        ago += 1
    fell_back = as_of != as_of0
    return {
        "state": STATE_MEASURED,
        "drawdown_pct": dd,
        "peak_date": peak_date.isoformat(),
        "as_of": as_of.isoformat(),
        "as_of_fell_back_from": as_of0.isoformat() if fell_back else None,
        "fell_back_why": _FELL_BACK_WHY.get(first_fail[0]) if fell_back else None,
        "why": None,
        "lookback": lb,
        "peak_sessions_ago": ago,
        "rows_used": len(usable),
    }


def read(snapshots_df, flows, *, now_et, excluded=(), lookback=None) -> dict:
    """The account's drawdown on the previous completed session's record.

    `snapshots_df` is the (masked) `account_daily_snapshots` frame or a list of its row dicts,
    `flows` the `account_flows` list (None = unread, which is an unread result: an unadjusted
    series would fail open on a deposit), `now_et` today's clock (an aware time is converted to
    ET; a naive one counts as ET), `excluded` `account_row_trust.exclude_stale_rows`'s list and
    `lookback` the window in NYSE sessions (None = `LEVERAGE_GIVEBACK_LOOKBACK_DAYS`).

    Always returns the keys state ("measured" / "unread"), drawdown_pct (negative below the
    high), peak_date, as_of (the session actually used), as_of_fell_back_from and fell_back_why
    (set when the previous session's record couldn't be used and an earlier one was),
    why (the unread reason), lookback, peak_sessions_ago and rows_used. Never raises, never
    mutates its inputs. The line the percent is compared to is `leverage_limits.limit_for`'s."""
    lb = LEVERAGE_GIVEBACK_LOOKBACK_DAYS if lookback is None else lookback
    try:
        return _read(snapshots_df, flows, now_et, excluded, lb)
    except Exception:
        return _unread(WHY_ERROR, None, lb)


def tier_ctx(acct_df, flows, trades_df, *, now_et) -> dict:
    """`leverage_limits.apply`'s `tier_ctx`: `{"drawdown": read(...)}` over the account history
    masked against the trade journal. Always a dict, never raises. An unloaded history, an
    unreadable journal (every record with provenance is then unchecked), unread flows or any
    fault gives an unread result, which the limit reads as the lower tier."""
    try:
        if acct_df is None:
            return unread_ctx(WHY_LOAD)
        masked, excluded = account_row_trust.exclude_stale_rows(acct_df, trades_df)
        frame = account_row_trust.drawdown_snapshots(masked, excluded)
        if frame is None:
            return unread_ctx(WHY_CHECK)
        return {"drawdown": read(frame, flows, now_et=now_et, excluded=excluded)}
    except Exception:
        return unread_ctx(WHY_ERROR)

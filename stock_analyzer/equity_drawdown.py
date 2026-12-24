"""Flow-adjusted account equity (LeverageLimits C0, 2026-12-24).

Moved unchanged out of the retired `leverage_giveback.py` (docs/plans/leverage-limits-b.md,
chunk C0): the deposit / withdrawal event parser and `flow_adjusted_equity_series`. C4 adds the
drawdown read the leverage limit's drawdown tier uses (`LEVERAGE_GIVEBACK_DRAWDOWN_PCT` below the
`LEVERAGE_GIVEBACK_LOOKBACK_DAYS` flow-adjusted high); sell leg C reuses that read.

Pure logic: no Streamlit, no DB calls. The caller reads the `account_daily_snapshots` rows and
the `account_flows` ledger and passes them in. This module must not import
`stock_analyzer.margin` (the leverage limit's fence; tests/test_equity_drawdown.py).
"""

from __future__ import annotations

from datetime import date as _date, datetime as _datetime


def _parse_date(x):
    """Best-effort -> datetime.date, or None. Accepts date/datetime/str/
    pandas Timestamp without requiring pandas (imported lazily, defensively)."""
    if x is None:
        return None
    if isinstance(x, _datetime):
        return x.date()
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

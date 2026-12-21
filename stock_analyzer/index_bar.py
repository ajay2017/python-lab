"""Market-index last-bar session stamp and lag log line (MEASUREMENT ONLY).

Register row IndexBarLag, docs/plans/lane-b-design-risk-check.md §3 B2 (owner
2026-12-21: measure first; the later fix is a `tone_lag` hold that keeps the rows,
never a drop). Nothing here feeds a decision, gate, tone, email or screen: the
provider stamps each index row with the ET session date of its last bar, and when
that date isn't the session the read should show, one log line says so.

Pure and never raises. `session_label` / `data` are NOT imported at module level:
session_label imports data, which imports the providers, so a top-level import here
(the provider imports this module) would be an import cycle.
"""
from datetime import date, datetime


def bar_session(ts) -> date | None:
    """The ET session date of a bar index label; None when it can't be read.

    A tz-aware label is converted to ET first; a naive label is taken as is (Yahoo
    daily labels are the session date); a plain `date` passes through."""
    try:
        if ts is None:
            return None
        if isinstance(ts, datetime):                       # includes pd.Timestamp
            if ts != ts:                                   # pd.NaT
                return None
            if ts.tzinfo is not None:
                if hasattr(ts, "tz_convert"):
                    return ts.tz_convert("America/New_York").date()
                from zoneinfo import ZoneInfo
                return ts.astimezone(ZoneInfo("America/New_York")).date()
            return ts.date()
        if isinstance(ts, date):
            return ts
    except Exception:
        return None
    return None


def expected_session(now_et) -> date | None:
    """The session an index read at `now_et` should show (today once the open has
    passed, else the last trading day before today); None on any error."""
    try:
        from stock_analyzer.session_label import price_move_session
        return price_move_session(now_et)[1]
    except Exception:
        return None


def _row_date(row) -> date | None:
    try:
        v = row.get("bar_session")
        return date.fromisoformat(v) if isinstance(v, str) else None
    except Exception:
        return None


def lag_line(rows, now_et) -> str | None:
    """One log line naming each index row's last-bar session when any row isn't the
    expected session; None when there are no rows or every row is on it."""
    try:
        if not rows:
            return None
        exp = expected_session(now_et)
        dates = [_row_date(r) for r in rows]
        if exp is not None and all(d == exp for d in dates):
            return None
        parts = []
        for r, d in zip(rows, dates):
            if d is None:
                parts.append(f"{r['short']} no date")
                continue
            tag = ""
            if exp is not None and d < exp:
                tag = " (behind)"
            elif exp is not None and d > exp:
                tag = " (ahead)"
            parts.append(f"{r['short']} {d.isoformat()}{tag}")
        exp_txt = exp.isoformat() if exp is not None else "unknown"
        return (f"[index_bar] {now_et.strftime('%H:%M')} ET read, "
                f"expected session {exp_txt}: " + ", ".join(parts))
    except Exception:
        return None

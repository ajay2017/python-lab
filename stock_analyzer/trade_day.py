"""
One answer to "what ET calendar day did this trade happen" for read-time
readers (row UtcDateTradedAtReaders).

THE DEFECT. Readers that took the UTC calendar date of a stored `traded_at`
(`str(v)[:10]`, `.date()` on a UTC Timestamp, `pd.to_datetime(utc=True).dt.date`)
dated a trade with a real ET time from 19:00 to 19:59 EST (00:00-00:59 UTC the
next day) one day LATE. `2026-12-10T19:30:00-05:00` read as 12-11 while
`trade_time.et_trade_date` says 12-10.

WHY THE UTC READ IS NO LONGER NEEDED. Imported bare-date rows used to land at
midnight UTC, which is the previous evening in ET, and that is why several
readers were written against the UTC date. `trade_time.normalize_traded_at`
now re-anchors MARKED import rows (a broker_txn_id or an import notes marker,
and `fill_time_typed` not True) at load (`db.load_trades_or_none`, the single
choke point every trades read passes through) to 16:00 ET on the same calendar day,
so the ET date is right for imported rows and for real fills alike.
Known residual (Opus review 2026-12-15): a midnight-UTC row with no import
marker is not re-anchored and reads as the previous ET day here, as it already
did in every `et_trade_date` reader (Today's P&L, risk_advisor, displays).

`et_day` wraps `trade_time.et_trade_date` with the two shapes that function
would mis-read, because it treats a naive value as UTC midnight (the prior ET
evening):
  1. a pure `datetime.date` is returned unchanged;
  2. a value whose string form is exactly a 10-char "YYYY-MM-DD" (a bare date
     string) is returned as that date, unchanged.
Everything else goes through `et_trade_date`. None for NaN / NaT / None /
unparseable, so a caller can tell "no date" from a date.

Pure / no I/O / no Streamlit.
"""

from __future__ import annotations

from datetime import date, datetime

from stock_analyzer.trade_time import et_trade_date


def et_day(v) -> date | None:
    """The ET calendar `date` of a trade's `traded_at`, or None. See module docstring."""
    if v is None:
        return None
    try:
        if isinstance(v, date) and not isinstance(v, datetime):
            return v
        s = str(v)
        if len(s) == 10:
            try:
                return date.fromisoformat(s)
            except ValueError:
                pass
        return et_trade_date(v)
    except Exception:
        return None

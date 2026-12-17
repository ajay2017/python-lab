"""Which requested sector funds a downloaded price frame doesn't actually cover
(R7 C9, SectorRetsPartial).

`app._sector_returns_ok` skips a fund that has no usable column; its consumers
(Grow Today's leading sectors, Portfolio Overview alpha attribution) need to say
so instead of presenting a partial read as the whole sector map. This is the
pure "which funds are missing" check; the wiring is R7 C10.

Pure: no I/O, never raises. Not a decision gate: it reports coverage only.
"""

import pandas as pd


def _norm(t) -> str:
    return str(t).strip().upper()


def _covered(frame, fund: str) -> bool:
    """True when `frame` has a column for `fund` holding at least one non-NaN
    value. Flat columns are matched by name; a MultiIndex (yfinance's
    ("Close", "XLK")) matches when any level holds the ticker. A duplicated
    column counts when any copy has data."""
    cols = frame.columns
    hits = []
    for i, c in enumerate(cols):
        parts = c if isinstance(c, tuple) else (c,)
        if any(_norm(p) == fund for p in parts):
            hits.append(i)
    for i in hits:
        col = frame.iloc[:, i]
        if len(col) and bool(col.notna().any()):
            return True
    return False


def sector_fund_coverage(requested, frame) -> list[str]:
    """The requested fund tickers (order kept, stripped and upper-cased, no
    duplicates) that `frame` doesn't cover: no column for the fund, or its column
    is empty / all NaN. A `frame` that is None or not a DataFrame covers nothing,
    so every requested fund is missing. `requested` None / empty gives []. A fund
    is never matched to another fund's column. Never raises (an unreadable frame
    reports every fund missing)."""
    try:
        if requested is None:
            return []
        if isinstance(requested, str):
            requested = [requested]
        funds = []
        for t in requested:
            if t is None:
                continue
            n = _norm(t)
            if n and n not in funds:
                funds.append(n)
        if not funds:
            return []
        if not isinstance(frame, pd.DataFrame):
            return funds
        try:
            return [f for f in funds if not _covered(frame, f)]
        except Exception:
            return funds
    except Exception:
        return []


def missing_fund_sectors(missing, sector_etf) -> list[str]:
    """The sector names (in `sector_etf`'s own order, no duplicates) whose fund
    is in `missing`. `sector_etf` maps sector name -> fund ticker (the app's
    SECTOR_ETF; several aliases may share one fund, and each alias is named).
    Never raises (unreadable input gives [])."""
    try:
        if not missing or not sector_etf:
            return []
        gone = {_norm(m) for m in missing if m is not None}
        out: list[str] = []
        for sector, fund in sector_etf.items():
            if fund is not None and _norm(fund) in gone and sector not in out:
                out.append(str(sector))
        return out
    except Exception:
        return []


def attribution_partial_note(sectors) -> "str | None":
    """The 📊 Performance Diagnostics caption for a PARTIAL sector-fund read
    (R7 C10, SectorRetsPartial): None when no sector is missing, else the
    sectors whose fund price couldn't be read and what that blanks. Plain text
    (no dollar signs, no HTML)."""
    try:
        names = [str(s) for s in (sectors or []) if str(s).strip()]
        if not names:
            return None
        return (
            f"Sector fund prices for {', '.join(names)} couldn't be read, so Alpha "
            "vs Sector is blank for positions in those sectors and none of them can "
            "be classed an Alpha Generator: one that would be is shown as Sector Not "
            "Compared this time. Alpha vs SPY, Dollar Alpha and the other categories are "
            "unaffected."
        )
    except Exception:
        return None

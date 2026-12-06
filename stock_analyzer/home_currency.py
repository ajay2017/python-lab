"""R3 CostOnlySig (docs/plans/r3-overnight-caches.md): what Home's Brief memo reads to
decide the book it was built from is still the book.

`holdings_signature` is the holdings term of app.py's `_synth_sig`. It used to be
(ticker, shares) only, so a cost-basis-only correction (a rebuild, a statement import, a
rebaseline) left the signature unchanged: the memo HIT served the old Brief, re-stamped
its epoch as current, and every P&L-gated trim and `_reduce_calls` stayed on the old cost.
The signature now carries Avg Cost to the cent and the Asset Type as well.

Pure: no I/O, no Streamlit, no clock. An unread value (NaN / None / blank / non-numeric
cost, missing asset type) maps to one fixed token, so it signs the same on every run and
never makes the memo miss on its own.
"""
from __future__ import annotations

import math

# The one token for a value that could not be read. None is hashable and never equals a
# real cost (a float) or a real asset type (a str).
_UNREAD = None


def _num(v) -> "float | None":
    """A finite float, or None for None / '' / NaN / inf / non-numeric."""
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _first(row, *keys):
    for k in keys:
        if k in row and row[k] is not None:
            return row[k]
    return None


def _cost_token(v) -> "float | None":
    f = _num(v)
    return _UNREAD if f is None else round(f, 2)


def _kind_token(v) -> "str | None":
    if v is None:
        return _UNREAD
    if isinstance(v, float) and math.isnan(v):
        return _UNREAD
    s = str(v).strip()
    return s if s else _UNREAD


def holdings_signature(rows) -> frozenset:
    """One element per holdings row: (ticker upper-stripped, shares as float, Avg Cost ($)
    rounded to the cent, Asset Type as str). Reads `Ticker` / `ticker`, `Shares` /
    `shares`, `Avg Cost ($)` and `Asset Type` (the `db._HOLDINGS_COLS` names). An unread
    share count, cost or asset type reads None (never equal to a real 0.0 / value). Row order is irrelevant.
    None or an empty input gives an empty frozenset; it never raises on that."""
    if not rows:
        return frozenset()
    out = set()
    for r in rows:
        if not isinstance(r, dict):
            continue
        ticker = str(_first(r, "Ticker", "ticker") or "").strip().upper()
        shares = _num(_first(r, "Shares", "shares"))
        out.add((
            ticker,
            _UNREAD if shares is None else shares,
            _cost_token(r.get("Avg Cost ($)")),
            _kind_token(r.get("Asset Type")),
        ))
    return frozenset(out)

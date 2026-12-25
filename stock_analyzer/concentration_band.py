"""
The one place that says which concentration band a weight is in, and how a weight is
printed (RiskAdvisorElevatedVsRoom, owner 2026-12-25; docs/plans/risk-advisor-elevated-vs-room.md).

Three bands per kind, from the constants:

  - sector: `UNDER` below `SECTOR_CEILING`; `AT_CAP` from it up to `SECTOR_TRIM_TRIGGER`
    (new buys are held, nothing is trimmed); `TRIM` at or above `SECTOR_TRIM_TRIGGER`
    (🏠 Act Today trims the largest real sector back to `SECTOR_ELEVATED`).
  - single name: `UNDER` below `SINGLE_NAME_CEILING`; `AT_CAP` from it up to and including
    `SINGLE_NAME_TRIM_TRIGGER`; `TRIM` strictly above it.

The sector weight is the RAW market-value share (`raw_sector_pcts`), not the 1-dp
`Weight (%)` column, so a rounded sum can never read a different side of a cap than the
dollars do. `pct_text` floors to one decimal, so a text of "35.0" is never printed for a
raw 34.96 (which is under the cap).

Imports only `constants` and `math`. Pure; never raises on bad input (None instead).
"""
from __future__ import annotations

import math

from stock_analyzer.constants import (
    SECTOR_CEILING,
    SECTOR_TRIM_TRIGGER,
    SINGLE_NAME_CEILING,
    SINGLE_NAME_TRIM_TRIGGER,
    UNCLASSIFIED_SECTOR,
)

UNDER, AT_CAP, TRIM = "under_cap", "at_cap", "trim"


def _finite(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def pct_of(value, denom):
    """`round(value / denom * 100, 6)` when value is finite and >= 0 and denom > 0, else None."""
    v, d = _finite(value), _finite(denom)
    if v is None or d is None or v < 0 or d <= 0:
        return None
    return round(v / d * 100, 6)


def raw_sector_pcts(port_df, denom=None):
    """{sector: raw % of the book} for the real sectors of `port_df`, or None.

    The total is the sum of `Market Value` over ALL rows (the unclassified bucket
    included, so a sector's share is of the whole book) when `denom` is None, else `denom`.
    A non-finite or negative market value counts as 0.0. Keys are `str(Sector).strip()`;
    a row whose sector is None, NaN, blank or `UNCLASSIFIED_SECTOR` is left out of the keys
    (but is in the total). None when the frame is None or empty, lacks `Market Value` or
    `Sector`, or the total is not > 0.
    """
    try:
        if port_df is None or port_df.empty:
            return None
        if "Market Value" not in port_df.columns or "Sector" not in port_df.columns:
            return None
        sums: dict[str, float] = {}
        total = 0.0
        for mv_raw, sec_raw in zip(port_df["Market Value"].tolist(), port_df["Sector"].tolist()):
            mv = _finite(mv_raw)
            if mv is None or mv < 0:
                mv = 0.0
            total += mv
            if sec_raw is None or (isinstance(sec_raw, float) and sec_raw != sec_raw):
                continue
            sec = str(sec_raw).strip()
            if not sec or sec == UNCLASSIFIED_SECTOR or sec.lower() in ("nan", "none"):
                continue
            sums[sec] = sums.get(sec, 0.0) + mv
        d = total if denom is None else _finite(denom)
        if d is None or not d > 0:
            return None
        return {s: round(v / d * 100, 6) for s, v in sums.items()}
    except Exception:
        return None


def sector_band(pct):
    """TRIM / AT_CAP / UNDER for a sector %, rounded to 6 dp first; None when not finite."""
    f = _finite(pct)
    if f is None:
        return None
    v = round(f, 6)
    if v >= SECTOR_TRIM_TRIGGER:
        return TRIM
    if v >= SECTOR_CEILING:
        return AT_CAP
    return UNDER


def name_band(w):
    """TRIM / AT_CAP / UNDER for a single-name weight (the 1-dp `Weight (%)`).

    TRIM is strictly above `SINGLE_NAME_TRIM_TRIGGER`; AT_CAP is at or above
    `SINGLE_NAME_CEILING`. None when not finite.
    """
    f = _finite(w)
    if f is None:
        return None
    if f > SINGLE_NAME_TRIM_TRIGGER:
        return TRIM
    if f >= SINGLE_NAME_CEILING:
        return AT_CAP
    return UNDER


def pct_text(pct) -> str:
    """The % floored to one decimal: 34.96 -> "34.9", 37.96 -> "37.9", 35.0 -> "35.0".

    Rounded to 6 dp first, so a binary float just under a tenth (34.999999999) still
    reads as the tenth it is to the dollar. Returns "—" for a value that isn't finite.
    """
    f = _finite(pct)
    if f is None:
        return "—"
    v = round(f, 6)
    return f"{math.floor(v * 10 + 1e-6) / 10:.1f}"

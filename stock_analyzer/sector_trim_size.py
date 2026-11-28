"""Gate module: how much to sell to bring a sector to the warn level on a CASH basis
(SectorTrimCashDenom, docs/plans/sector-trim-cash-basis.md).

The sector Hard Cap card used to size its trim as if the proceeds were redeployed into
other sectors (`excess_pp = top_wt - SECTOR_ELEVATED`, a fixed denominator). Kept as
cash (or used to pay down margin) the sector stays above the warn level, so the card
under-sized the sale. The rule here: size the trim so that AFTER the sale, with the
proceeds NOT redeployed, the sector's weight on the gate's own basis is at or under the
warn level. With S = the sector's market value, d = the gate denominator, E = the warn
level as a fraction:

  denom_shrinks (equity basis, today): the sale also leaves the denominator, so
      (S - X) / (d - X) = E   ->   X = (S - E*d) / (1 - E)
  not denom_shrinks (net-capital basis, dormant): a sale doesn't change net capital, so
      (S - X) / d = E         ->   X = S - E*d

X is clamped to [0, S] and kept UNROUNDED here (callers ceil a dollar figure, never
round it down). The cash trim is never smaller than the reinvest trim `S - E*d` (the
property the old card's size broke). Every function returns None on an unusable input
(E outside [0, 1), a denominator that isn't a finite number > 0, S negative or above the
denominator, a bool / non-numeric value): an unusable input is "can't size", never a
silent fall back to the smaller reinvest number.

  cash_trim_dollars(sector_value, denom, elevated_pct, denom_shrinks) -> float | None
  post_sale_pct(sector_value, denom, sold, denom_shrinks)             -> float | None
  redeployed_pct(sector_value, denom, trim)                           -> float | None

`post_sale_pct` = the sector's weight (percent) after selling `sold` dollars of it with
the proceeds kept as cash; `redeployed_pct` = the sector's weight (percent) if the trim
`trim` were put entirely into OTHER sectors ((S - X) / d, the old card's premise).

Pure (no streamlit, no I/O, no clock); never raises. The only threshold, SECTOR_ELEVATED,
is imported from constants.py.
"""
from __future__ import annotations

import math
import numbers

from stock_analyzer.constants import SECTOR_ELEVATED


def _num(v) -> float | None:
    """A finite float, or None (bool, str, NaN, inf, None, anything non-numeric)."""
    if isinstance(v, bool) or not isinstance(v, numbers.Real):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if math.isfinite(f) else None


def _inputs(sector_value, denom, elevated_pct=None):
    """(S, d, E) validated, or None. S in [0, d], d > 0, and E (when given) in [0, 1)
    after the percent -> fraction conversion."""
    s = _num(sector_value)
    d = _num(denom)
    if s is None or d is None or d <= 0 or s < 0 or s > d:
        return None
    if elevated_pct is None:
        return s, d, None
    e_pct = _num(elevated_pct)
    if e_pct is None:
        return None
    e = e_pct / 100.0
    if not 0.0 <= e < 1.0:
        return None
    return s, d, e


def cash_trim_dollars(sector_value, denom, elevated_pct=SECTOR_ELEVATED,
                      denom_shrinks: bool = True) -> float | None:
    """Dollars of the sector to sell so its weight is at or under `elevated_pct` percent
    after the sale with the proceeds kept as cash (see the module doc). Unrounded, in
    [0, sector_value]; None when any input is unusable."""
    try:
        got = _inputs(sector_value, denom, elevated_pct)
        if got is None:
            return None
        s, d, e = got
        x = (s - e * d) / (1.0 - e) if denom_shrinks else s - e * d
        if not math.isfinite(x):
            return None
        return min(max(x, 0.0), s)
    except Exception:       # never raises: an unsizable input is None
        return None


def post_sale_pct(sector_value, denom, sold, denom_shrinks: bool = True) -> float | None:
    """The sector's weight in percent after selling `sold` dollars of it, proceeds kept
    as cash: (S - sold) / (d - sold) when the denominator shrinks, else (S - sold) / d.
    None for an unusable input, `sold` negative or above S, or (shrinking denominator)
    `sold` not below d."""
    try:
        got = _inputs(sector_value, denom)
        if got is None:
            return None
        s, d, _ = got
        sd = _num(sold)
        if sd is None or sd < 0 or sd > s:
            return None
        base = d - sd if denom_shrinks else d
        if base <= 0:
            return None
        pct = (s - sd) / base * 100.0
        return pct if math.isfinite(pct) else None
    except Exception:
        return None


def redeployed_pct(sector_value, denom, trim) -> float | None:
    """The sector's weight in percent if the trim `trim` is put entirely into other
    sectors (the denominator stays d): (S - trim) / d. None for an unusable input or a
    `trim` negative or above S."""
    try:
        got = _inputs(sector_value, denom)
        if got is None:
            return None
        s, d, _ = got
        t = _num(trim)
        if t is None or t < 0 or t > s:
            return None
        pct = (s - t) / d * 100.0
        return pct if math.isfinite(pct) else None
    except Exception:
        return None

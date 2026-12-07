"""Where a whole-share trim actually lands (R4 C8, WeakTrimTargetPct).

`trim_sizing.shares_to_trim` FLOORS the share count, so selling that many shares ends at or
above the target weight, not on it (4 shares at 12.4% with an 8.0% target sells 1 share and
lands at 9.3%). A card that printed "12.4% → 8.0% (1 share)" told the owner a landing the
trade does not reach. This module is the one place that works out the landing and decides
which text a card prints, so the Brief card, the Act Today fold and the 📡 Signals trim read
the same:

  landing_weight(shares, weight_pct, n_sell) -> float | None   weight * (s - n) / s
  move_parts(from_w, target, landing)        -> (move, target_note | None)
  move_text(from_w, target, landing)         -> "12.4% → ≈9.3% (target 8.0%)"

The landing is on the SAME pre-trade book `shares_to_trim` sizes against (the position
shrinks, the denominator is held fixed), so it is the exact inverse of that sizing.

Pure: no streamlit, no I/O, no thresholds (the target is passed in, never chosen here).
"""
from __future__ import annotations

import math


def _num(v) -> float | None:
    """Finite float or None (bool, None, NaN, inf, non-numeric)."""
    if isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def landing_weight(shares, weight_pct, n_sell) -> float | None:
    """Weight (%) the position holds after selling `n_sell` of `shares`, on the pre-trade
    book: weight * (s - n) / s. None for bad input (non-finite, shares <= 0, weight < 0,
    n < 0 or n > shares); selling every share lands at 0.0."""
    s, w, n = _num(shares), _num(weight_pct), _num(n_sell)
    if s is None or w is None or n is None:
        return None
    if s <= 0 or w < 0 or n < 0 or n > s:
        return None
    return w * (s - n) / s


def move_parts(from_w, target, landing=None) -> tuple[str, str | None]:
    """(move, target_note) for a trim from `from_w`% toward `target`%. `from_w` and
    `target` must be finite numbers (callers already format them that way today).

    `landing` known and showing a different 0.1 than the target: ("12.4% → ≈9.3%",
    "target 8.0%"). Landing equal to the target at 0.1, missing, or not a usable number
    (a Brief memoised before this existed, a legacy dict): ("12.4% → 8.0%", None), exactly
    the text the cards printed before."""
    fw, tg = float(from_w), float(target)
    plain = f"{fw:.1f}% → {tg:.1f}%"
    ld = _num(landing)
    if ld is None or ld < 0 or ld > fw:
        return plain, None
    if f"{ld:.1f}" == f"{tg:.1f}":
        return plain, None
    return f"{fw:.1f}% → ≈{ld:.1f}%", f"target {tg:.1f}%"


def move_text(from_w, target, landing=None) -> str:
    """`move_parts` as one phrase: "12.4% → ≈9.3% (target 8.0%)" or "12.4% → 8.0%"."""
    move, note = move_parts(from_w, target, landing)
    return f"{move} ({note})" if note else move

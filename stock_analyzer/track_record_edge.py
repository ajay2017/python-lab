"""Is the app-followed vs deviated BUY win-rate gap real, or chance? (pure)

TrackRecordAlphaAdvice (owner 2026-12-15). The 🪞 Track Record page used to give firm advice
("trust the app" / "your judgment adds alpha") whenever the win-rate gap was 15 points or more
on as few as 3 vs 2 judged trades, where most win/loss splits clear that bar by luck alone. The
advice is now given only when the gap is at least `TRACK_RECORD_MIN_EDGE_PP` AND unlikely to be
chance by Fisher's exact test (two-sided) at `TRACK_RECORD_EDGE_CONFIDENCE`.

Pure: no Streamlit, no I/O, no clock. Both numbers are `constants.py` values.
"""
from __future__ import annotations

import math
from numbers import Integral

from stock_analyzer.constants import (
    TRACK_RECORD_EDGE_CONFIDENCE,
    TRACK_RECORD_MIN_EDGE_PP,
)


def fisher_two_sided_p(a_wins: int, a_n: int, b_wins: int, b_n: int) -> float:
    """Two-sided Fisher's exact p-value for a 2x2 table (a wins/losses vs b wins/losses).

    Sums the probability of every table (with the same margins) that is no more likely than
    the observed one. Exact, integer-based; no external dependency."""
    k = a_wins + b_wins
    n = a_n + b_n
    denom = math.comb(n, a_n)

    def _p(x: int) -> float:
        return math.comb(k, x) * math.comb(n - k, a_n - x) / denom

    p_obs = _p(a_wins)
    total = 0.0
    for x in range(max(0, k - b_n), min(k, a_n) + 1):
        px = _p(x)
        if px <= p_obs * (1 + 1e-7):
            total += px
    return min(1.0, total)


def _count(v):
    """`v` as a plain int when it is a non-negative integer (bool rejected), else None."""
    if isinstance(v, bool) or not isinstance(v, Integral):
        return None
    i = int(v)
    return i if i >= 0 else None


def judgment_vs_app(af_wins, af_n, dv_wins, dv_n) -> dict:
    """Compare app-followed vs deviated win rates from the raw counts.

    Returns {state, af_wr, dv_wr, spread, p_value}. `state` is one of:
      "none"             : bad counts (not non-negative ints, wins > n) or an empty side
      "similar"          : the gap is under `TRACK_RECORD_MIN_EDGE_PP`
      "unproven"         : the gap is big enough but could still be chance at these counts
      "app_better"       : app-followed wins more, and it passes the Fisher test
      "judgment_better"  : deviated wins more, and it passes the Fisher test
    Rates are percent, computed from the counts (never from a rounded rate). Non-"none"
    states carry af_wr / dv_wr / spread; `p_value` is set only when the Fisher test ran."""
    none = {"state": "none", "af_wr": None, "dv_wr": None, "spread": None, "p_value": None}
    aw, an, dw, dn = _count(af_wins), _count(af_n), _count(dv_wins), _count(dv_n)
    if None in (aw, an, dw, dn):
        return none
    if aw > an or dw > dn or an < 1 or dn < 1:
        return none
    af_wr = aw * 100.0 / an
    dv_wr = dw * 100.0 / dn
    # One correctly rounded division from integers, so a gap of exactly 15 points reads as 15.0.
    spread = (aw * dn - dw * an) * 100.0 / (an * dn)
    out = {"state": "similar", "af_wr": af_wr, "dv_wr": dv_wr, "spread": spread, "p_value": None}
    if abs(spread) < TRACK_RECORD_MIN_EDGE_PP:
        return out
    p = fisher_two_sided_p(aw, an, dw, dn)
    out["p_value"] = p
    if p > (1 - TRACK_RECORD_EDGE_CONFIDENCE) + 1e-12:
        out["state"] = "unproven"
    else:
        out["state"] = "app_better" if spread > 0 else "judgment_better"
    return out

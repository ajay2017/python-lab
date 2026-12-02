"""The 3.0x leverage stopgap -- hold every new-position SIZE above
`NEW_BUY_LEVERAGE_STOPGAP_X` account leverage (entry-holds Batch A2,
`docs/plans/entry-holds-batch-a.md` A2-1; owner 2026-11-29: posture-review Q5 for the 3.0× value, batch-A Q6 for sizes only).

A GATE, unlike the awareness-only `LEVERAGE_*` block: it rides the daily
budget's existing "called" state (`called_by: "leverage"`), so the ~15 consumers
of that state need no new branch, only new wording. It binds SIZES only (Q6): the
BUY call itself still shows, without a size, and no sell, stop or exit is touched.
Replaced by LeverageLimits when the owner sets leverage limits.

`apply(basis_result, gross_book)` is the last line of
`effective_capital.reconciled_basis`, so the app (`budget_view`) and the cron
(`headless_alert_engine.run_daily_budget`) read the same decision. Only a state
"ok" basis is examined: "unknown" (the budget already withholds the size) and a
net-capital-zero "called" pass through untouched.

Leverage = gross used / the budget's net-capital basis, each pair ONE freshness:
  * source "journal": `gross_book` (the journal's holdings, valued at the
    prices the journal net capital was built from) over the lag-corrected
    journal basis. A BUY logged after the cash record raises the gross and the
    lag correction lowers the basis, so leverage rises across the line; an
    unknown-time SELL's proceeds are not added back, so leverage reads HIGH
    (tightening-only, flagged by the basis's own `lag_uncertain`).
  * source "broker": the Robinhood-bound basis is `gross + cash - adjust`, so the
    gross is `gross_book - frame_adjust` (Robinhood's positions) over that basis.
A gross or basis that can't be read as a positive number is "unknown" ("account
leverage couldn't be measured"), never clear.

Pure: no I/O, no Streamlit, no clock, never raises, never mutates its input.
MUST NOT import `stock_analyzer.margin` (awareness-only invariant,
tests/test_margin.py `_GATE_MODULES`). Decision-bearing: a `_GATE_FILES` member.
The limit is imported from constants.py and never typed here.
"""
from __future__ import annotations

import math

from stock_analyzer.constants import NEW_BUY_LEVERAGE_STOPGAP_X

CALLED_BY = "leverage"
UNMEASURED_REASON = "account leverage couldn't be measured"

# What the ratio was measured on (the banner names it: it can differ from 🔗 Risk
# Analysis's own leverage figure, which has no lag correction).
_BASIS_TEXT = {
    "journal": "your journal's holdings ÷ net capital",
    "broker": "Robinhood's positions ÷ net capital",
}
_BASIS_FALLBACK = "gross book ÷ net capital"


def _num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def limit_text(limit=None) -> str:
    """The limit as a user reads it: "3.0" (one decimal) unless it needs more. Reads
    the constant when `limit` is None / unreadable."""
    v = _num(limit)
    if v is None:
        v = NEW_BUY_LEVERAGE_STOPGAP_X
    return f"{v:.1f}" if abs(v * 10 - round(v * 10)) < 1e-9 else f"{v:g}"


def shown_text(leverage, limit=None) -> str:
    """The leverage as printed beside "above the X× limit": two decimals, or more when two
    would print a held figure at or below the limit (3.004 reads "3.004", never "3.00").
    A held figure is never rounded down to or below the limit; otherwise it is normal
    rounding."""
    x = float(leverage)
    lim = _num(limit)
    if lim is None:
        lim = NEW_BUY_LEVERAGE_STOPGAP_X
    for d in (2, 3, 4, 5, 6):
        t = f"{x:.{d}f}"
        if not (x > lim and float(t) <= lim):
            return t
    return f"{x:.6f}"


def basis_text(source) -> str:
    """What the leverage ratio was measured on, for the `source` of the basis."""
    return _BASIS_TEXT.get(source, _BASIS_FALLBACK)


def reason_text(leverage, source, limit=None) -> str:
    """The one-sentence reason a leverage hold carries (the budget's `reason`)."""
    return (f"account leverage is {shown_text(leverage, limit)}× ({basis_text(source)}), above "
            f"the {limit_text(limit)}× limit that holds new-position sizes until "
            "leverage limits are set")


def _unknown(res) -> dict:
    res["state"] = "unknown"
    res["reason"] = UNMEASURED_REASON
    return res


def _apply(basis_result, gross_book) -> dict:
    res = dict(basis_result) if isinstance(basis_result, dict) else {}
    if res.get("state") != "ok":
        return res                      # unknown / net-zero called: untouched
    basis = _num(res.get("basis"))
    gross = _num(gross_book)
    if res.get("source") == "broker":
        adj = _num(res.get("frame_adjust"))
        gross = None if gross is None or adj is None else gross - adj
    if gross is None or gross <= 0 or basis is None or basis <= 0:
        return _unknown(res)
    leverage = gross / basis
    limit = NEW_BUY_LEVERAGE_STOPGAP_X
    res["leverage"] = leverage
    res["leverage_max"] = limit
    if leverage > limit:
        res["state"] = "called"
        res["called_by"] = CALLED_BY
        res["reason"] = reason_text(leverage, res.get("source"), limit)
    return res


def apply(basis_result, gross_book) -> dict:
    """`basis_result` (`broker_frame.reconcile_budget_basis`'s dict) with the
    stopgap applied; a new dict, the input is never mutated.

    state "ok" and leverage > `NEW_BUY_LEVERAGE_STOPGAP_X` (strict) -> state
    "called", `called_by` "leverage", `leverage`, `leverage_max`, `reason`;
    state "ok" and not over -> unchanged plus `leverage` / `leverage_max` (the
    measured figure); state "ok" with a gross or basis that isn't a positive
    number -> state "unknown" ("account leverage couldn't be measured");
    any other state -> returned as is. Never raises."""
    try:
        return _apply(basis_result, gross_book)
    except Exception:
        res = dict(basis_result) if isinstance(basis_result, dict) else {}
        return _unknown(res) if res.get("state") == "ok" else res

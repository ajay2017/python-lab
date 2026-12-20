"""Gate module: the leverage stopgap's decision, stated in words (batch 1d, owner Q3
2026-12-20, `docs/plans/batch-1d-sell-card-text.md`; AwarenessOnlyText legs #4 / #6).

🏠 Home's leverage caption and 🔗 Risk Analysis's leverage banner used to say "awareness only;
this never changes a recommendation", which is false above `NEW_BUY_LEVERAGE_STOPGAP_X`
(`leverage_stopgap` holds every new-position SIZE then). The decision already exists: Home
publishes `_new_position_budget_cache` (`budget_view.postpass`), which carries `called_by`,
`leverage`, `leverage_max`, `basis_source` and `day`. This turns it into one or two plain
sentences that state what the app decided about new-position sizes today, and say that there
is no leverage trim rule yet.

  decision_text(budget_cache, today_iso) -> str

Four states (the leverage figure named is the STOPGAP's own, measured on `basis_source`, which
can differ from the figure on the line beside it: one freshness per number):
  * not a dict (None, an offline cache)          -> "today's budget couldn't be checked"
  * `day` is not `today_iso`                       -> "today's budget hasn't been built yet"
  * state "called" by the stopgap (`called_by`)    -> `hold_reasons.leverage_banner_text`
  * state "called" for another cause (net capital at or below zero, `called_by` None)
                                                   -> "⛔ New-position sizes held: <the budget's reason>."
  * state "ok" with a measured leverage and limit  -> "not held for leverage ... at or under"
  * anything else                                  -> "account leverage couldn't be measured"
Sizes ARE held in both "called" states, so neither may read "couldn't be measured" (that would hide
a decision).
Every text ends with " No trim for leverage: the app has no leverage sell rule yet."

The comparison against the limit stays inside `leverage_stopgap` (it sets `called_by` on a
strict `>`); this module never compares against `NEW_BUY_LEVERAGE_STOPGAP_X`, so a leverage
exactly at the limit with state "ok" reads "not held". Plain text: no `$`, no `**`, no HTML.

Pure: no Streamlit, no I/O, no clock (the caller passes today's ET date), never raises.
MUST NOT import `stock_analyzer.margin` (awareness-only invariant, tests/test_margin.py
`_GATE_MODULES`). Decision-bearing: a `_GATE_FILES` member.
"""
from __future__ import annotations

import math

from stock_analyzer import daily_budget, hold_reasons, leverage_stopgap

_TAIL = " No trim for leverage: the app has no leverage sell rule yet."
_NO_DECISION = "No leverage decision on new-position sizes: "


def _num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _body(cache, today_iso) -> str:
    if not isinstance(cache, dict):
        return _NO_DECISION + "today's budget couldn't be checked."
    if cache.get("day") != today_iso:
        return _NO_DECISION + "today's budget hasn't been built yet (open 🏠 Home)."
    if (cache.get("state") == "called"
            and cache.get("called_by") == leverage_stopgap.CALLED_BY):
        return hold_reasons.leverage_banner_text(
            cache.get("leverage"), cache.get("basis_source"), cache.get("leverage_max"))
    if cache.get("state") == "called":
        # Held for another cause (net capital at or below zero: the journal's, or Robinhood's
        # positions'): the budget's own reason, never "couldn't be measured". No `$` in either
        # source text; stripped anyway so a future reason can't turn a caption into LaTeX.
        why = cache.get("reason")
        why = why if isinstance(why, str) and why.strip() else daily_budget.CALLED_REASON
        return "⛔ New-position sizes held: " + why.strip().rstrip(".").replace("$", "") + "."
    lev = _num(cache.get("leverage"))
    lim = _num(cache.get("leverage_max"))
    if cache.get("state") == "ok" and lev is not None and lim is not None:
        return (f"New-position sizes are not held for leverage: account leverage is "
                f"{leverage_stopgap.shown_text(lev, lim)}× "
                f"({leverage_stopgap.basis_text(cache.get('basis_source'))}), at or under "
                f"the {leverage_stopgap.limit_text(lim)}× limit.")
    return _NO_DECISION + "account leverage couldn't be measured."


def decision_text(budget_cache, today_iso) -> str:
    """The stopgap's decision on new-position sizes today, plus the no-trim sentence. See
    the module doc. Never raises: any fault reads as "couldn't be checked"."""
    try:
        return _body(budget_cache, today_iso) + _TAIL
    except Exception:   # noqa: BLE001 - a disclosure line never raises
        return _NO_DECISION + "today's budget couldn't be checked." + _TAIL

"""Gate module: the leverage limit's decision, stated in words (batch 1d, owner Q3
2026-12-20, `docs/plans/batch-1d-sell-card-text.md`; rewritten for LeverageLimits B-core,
`docs/plans/leverage-limits-b-core-spec.md` C.15, owner U1 2026-12-23).

🏠 Home's leverage caption and 🔗 Risk Analysis's leverage banner used to say "awareness only;
this never changes a recommendation", which is false at or above `LEVERAGE_LIMIT_X`
(`leverage_limits` holds every new-position SIZE then, and under it the room left under the
limit caps every size). The decision already exists: Home publishes
`_new_position_budget_cache` (`budget_view.postpass`), which carries `called_by`, `leverage`,
`leverage_max`, `leverage_left`, `basis_source` and `day`. This turns it into one or two plain
sentences that state what the app decided about new-position sizes today, and that there is no
trim for leverage today.

  decision_text(budget_cache, today_iso, *, mask=False) -> str
  holds_buys(budget_cache, today_iso) -> bool       (the banner's tone: a warning only then)
  NOT_BUILT                                          (a reader's "the cache key is absent" marker)

States (the leverage figure named is the LIMIT's own, measured on `basis_source`, which can
differ from the figure on the line beside it: one freshness per number):
  * `NOT_BUILT` (the key was never published)    -> "today's budget hasn't been built yet"
  * not a dict (None, an offline cache)          -> "today's budget couldn't be checked ..."
  * `day` is not `today_iso`                       -> "today's budget hasn't been built yet"
  * state "called" by the limit (`called_by`)      -> `hold_reasons.leverage_banner_text`
  * state "called" for another cause (net capital at or below zero, `called_by` None)
                                                   -> "⛔ Not buying today: <the budget's reason>."
  * state "ok", a measured leverage and limit, `leverage_left` > 0
                                                   -> "New buys aren't held for leverage today ... room for about $X"
  * state "ok", `leverage_left` <= 0               -> "No more new buys for leverage today ..."
  * state "ok", `leverage_left` missing            -> the first sentence without the room clause
  * anything else                                  -> "account leverage couldn't be measured"
The drawdown tier's clause (`leverage_limits.tier_clause`: why the limit is lower today) follows
the sentence, then the frozen-cash clause (`cash_as_of.floor_clause`: what a SnapTrade cash copy older than its save did
to today's sizes) follows the sentence, only on a cache built today.
Sizes ARE held in both "called" states, so neither may read "couldn't be measured" (that would
hide a decision). "aren't held for leverage" is deliberate: the line never claims buys are sized
on a day another hold (the S&P 500 trend) binds. Every text ends with `_TAIL`.

The comparison against the limit stays inside `leverage_limits` (it sets `called_by` and
`leverage_room`); this module never compares against `LEVERAGE_LIMIT_X`. `mask` replaces every
dollar figure. Plain text: no `**`, no HTML.

Pure: no Streamlit, no I/O, no clock (the caller passes today's ET date), never raises.
MUST NOT import `stock_analyzer.margin` (awareness-only invariant, tests/test_margin.py
`_GATE_MODULES`). Decision-bearing: a `_GATE_FILES` member.
"""
from __future__ import annotations

import math
import re

from stock_analyzer import cash_as_of, daily_budget, hold_reasons, leverage_limits

# A reader whose page can load before 🏠 Home has built today's budget (🧾 Summary) passes this when
# `_new_position_budget_cache` is ABSENT from the session, so "never built" reads as "hasn't been
# built yet (open Home)" and a published None (the producer ran and failed) still reads "couldn't
# be checked". Not a dict, so `holds_buys` treats it as holding (it can't clear a buy).
NOT_BUILT = object()

_TAIL = " No trim for leverage today."
_NO_DECISION = "No leverage decision on new-position sizes: "
_USD_RE = re.compile(r"\$[\d,]+")
_MASK = "••••••"


def _num(x):
    if isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _body(cache, today_iso) -> str:
    if cache is NOT_BUILT:
        return _NO_DECISION + "today's budget hasn't been built yet (open 🏠 Home)."
    if not isinstance(cache, dict):
        return ("No new-position sizes today: today's budget couldn't be checked, so the "
                "leverage limit couldn't be applied.")
    if cache.get("day") != today_iso:
        return _NO_DECISION + "today's budget hasn't been built yet (open 🏠 Home)."
    if (cache.get("state") == "called"
            and cache.get("called_by") == leverage_limits.CALLED_BY):
        return hold_reasons.leverage_banner_text(
            cache.get("leverage"), cache.get("basis_source"), cache.get("leverage_max"))
    if cache.get("state") == "called":
        # Held for another cause (net capital at or below zero: the journal's, or Robinhood's
        # positions'): the budget's own reason, never "couldn't be measured". No `$` in either
        # source text; stripped anyway so a future reason can't turn a caption into LaTeX.
        why = cache.get("reason")
        why = why if isinstance(why, str) and why.strip() else daily_budget.CALLED_REASON
        return "⛔ Not buying today: " + why.strip().rstrip(".").replace("$", "") + "."
    lev = _num(cache.get("leverage"))
    lim = _num(cache.get("leverage_max"))
    if cache.get("state") == "ok" and lev is not None and lim is not None:
        figure = (f"account leverage is {leverage_limits.shown_text(lev, lim, held=False)}× "
                  f"({leverage_limits.basis_text(cache.get('basis_source'))}), under your "
                  f"{leverage_limits.limit_text(lim)}× limit")
        left = _num(cache.get("leverage_left"))
        if left is None:
            return f"New buys aren't held for leverage today: {figure}."
        if left > 0:
            return (f"New buys aren't held for leverage today: {figure}, with room for about "
                    f"${left:,.0f} of new buys under it.")
        return (f"No more new buys for leverage today: {figure}, and today's sizes use the "
                "room under it.")
    return _NO_DECISION + "account leverage couldn't be measured."


def decision_text(budget_cache, today_iso, *, mask=False) -> str:
    """The limit's decision on new-position sizes today, plus the no-trim sentence. See the
    module doc. `mask` hides every dollar figure (privacy mode). Never raises: any fault reads
    as "couldn't be checked"."""
    try:
        body = _body(budget_cache, today_iso)
        # LeverageLimits C5-2b: when today's sizes were tightened or withheld by a frozen broker
        # cash copy, say so before the no-trim sentence. Only today's cache (a stale day's body
        # reads "hasn't been built yet"); no clause = byte-identical to the pre-C5 text.
        clause = (cash_as_of.floor_clause(budget_cache)
                  if isinstance(budget_cache, dict) and budget_cache.get("day") == today_iso
                  else None)
        # LeverageLimits C4: the drawdown tier's sentence (why the limit is lower today), the same
        # voice every surface uses (`leverage_limits.tier_clause`); None in the normal tier.
        tier = (leverage_limits.tier_clause(budget_cache)
                if isinstance(budget_cache, dict) and budget_cache.get("day") == today_iso
                else None)
        text = body + (" " + tier if tier else "") + (" " + clause if clause else "") + _TAIL
    except Exception:   # noqa: BLE001 - a disclosure line never raises
        text = (_NO_DECISION + "today's budget couldn't be checked." + _TAIL)
    return _USD_RE.sub(_MASK, text) if mask else text


def holds_buys(budget_cache, today_iso) -> bool:
    """False only for a state "ok" cache built today with a finite `leverage_left` above zero
    (buys are not held for leverage and there is room): the Risk Analysis banner is then
    informational. Any other state, a cache that isn't today's, or a missing / unreadable room
    holds (or can't clear) new buys: True. Never raises."""
    try:
        if not isinstance(budget_cache, dict) or budget_cache.get("state") != "ok":
            return True
        if budget_cache.get("day") != today_iso:
            return True
        left = _num(budget_cache.get("leverage_left"))
        return left is None or left <= 0
    except Exception:   # noqa: BLE001
        return True

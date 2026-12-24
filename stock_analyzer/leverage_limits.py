"""The account-leverage limit on new-position SIZES (LeverageLimits buy leg B;
owner 2026-12-21 Q1, `docs/plans/leverage-limits-b.md`, build spec
`docs/plans/leverage-limits-b-core-spec.md`).

A GATE, unlike the awareness-only `LEVERAGE_*` block. Account leverage = gross
used / the budget's net-capital basis. At or above `LEVERAGE_LIMIT_X`
(INCLUSIVE: room <= 0) the basis comes back state "called" with
`called_by` "leverage", riding the daily budget's existing "called" state, so the
~15 consumers of that state need no new branch. Under the limit the basis carries
`leverage_room` = `LEVERAGE_LIMIT_X` x basis - gross, which
`daily_budget.allocate` shares with the day budget (the smaller binds). It binds
SIZES only: the BUY call itself still shows, and no sell, stop or exit is
touched (this module is buy-side only; sell leg C is a separate decision).

`apply(basis_result, gross_book, post_sync=...)` is the last line of
`effective_capital.reconciled_basis`, so the app (`budget_view`) and the cron
(`headless_alert_engine.run_daily_budget`) read the same decision. Only a state
"ok" basis is examined: "unknown" (the budget already withholds the size) and a
net-capital-zero "called" pass through untouched.

Leverage = gross used / the budget's net-capital basis, each pair ONE freshness:
  * source "journal": `gross_book` (the journal's holdings, valued at the prices
    the journal net capital was built from) over the lag-corrected journal
    basis. A BUY logged after the cash record raises the gross and the lag
    correction lowers the basis, so leverage rises across the line; an
    unknown-time SELL's proceeds are not added back, so leverage reads HIGH
    (tightening-only, flagged by the basis's own `lag_uncertain`).
  * source "broker": the Robinhood-bound basis is `gross + cash - adjust`, so the
    gross is `gross_book - frame_adjust` (Robinhood's positions) PLUS the BUYs
    logged after that sync (certain or of unknown time) MINUS the certain-after SELLs
    the snapshot still holds (`post_sync`, `effective_capital.broker_post_sync`: each
    SELL capped at that ticker's shortfall in the frame). An unknown-time SELL is not
    subtracted: the gross can only read high. A broker source with no
    `post_sync` is unknown. Under a floored cash row (LeverageLimits C5-1,
    `cash_as_of`: Robinhood's figure is an older copy than its save time) the gap
    BUYs that copy is still short of (`post_sync["gap_buy"]`, at the frame's price,
    capped per ticker at the frame's positive row) are added as well; a gap SELL is
    never subtracted.
A gross or basis that can't be read as a positive number is "unknown" ("account
leverage couldn't be measured"), never clear.

Pure: no I/O, no Streamlit, no clock, never raises, never mutates its input.
MUST NOT import `stock_analyzer.margin`, `leverage_giveback`, `daily_budget` or
`hold_reasons` (awareness-only invariant, tests/test_margin.py `_GATE_MODULES`).
Decision-bearing: a `_GATE_FILES` member. The limit is imported from constants.py
and never typed here.
"""
from __future__ import annotations

import math

from stock_analyzer.constants import LEVERAGE_LIMIT_X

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
    """The limit as a user reads it: "2.25" (as many decimals as it needs, one at
    least). Reads the constant when `limit` is None / unreadable."""
    v = _num(limit)
    if v is None:
        v = LEVERAGE_LIMIT_X
    return f"{v:.1f}" if abs(v * 10 - round(v * 10)) < 1e-9 else f"{v:g}"


def shown_text(leverage, limit=None, *, held=None) -> str:
    """The leverage as printed beside the limit: two decimals, or more when two would
    print it on the wrong side of the limit. `held` True (the figure is at or above the
    limit, e.g. a "called" banner): never printed below the limit (2.2499999 reads
    "2.25"). `held` False: never printed at or above it (2.2496 reads "2.2496", not
    "2.25"). `held` None: decided from the figure itself (`x >= limit`)."""
    x = float(leverage)
    lim = _num(limit)
    if lim is None:
        lim = LEVERAGE_LIMIT_X
    if held is None:
        held = x >= lim
    for d in range(2, 11):
        t = f"{x:.{d}f}"
        if (float(t) >= lim) == bool(held):
            return t
    return repr(x)


def basis_text(source) -> str:
    """What the leverage ratio was measured on, for the `source` of the basis."""
    return _BASIS_TEXT.get(source, _BASIS_FALLBACK)


def reason_text(leverage, source, limit=None) -> str:
    """The one-sentence reason a leverage hold carries (the budget's `reason`)."""
    return (f"account leverage is {shown_text(leverage, limit, held=True)}× "
            f"({basis_text(source)}), at or above your {limit_text(limit)}× limit")


def _unknown(res) -> dict:
    res["state"] = "unknown"
    res["reason"] = UNMEASURED_REASON
    return res


def _broker_gross(res, gross_book, post_sync):
    """Robinhood's positions plus what was logged after the sync; None = unknown.
    `post_sync["sell"]` is already capped to what the snapshot still holds (a SELL it
    already reflects must not come off a second time). `post_sync["gap_buy"]` (absent
    = no floor = pre-C5) is added: a BUY filled between a frozen copy's own stamp and its
    save time that the copy lacks; a gap SELL is never subtracted (the gross reads high)."""
    gross = _num(gross_book)
    adj = _num(res.get("frame_adjust"))
    if gross is None or adj is None or not isinstance(post_sync, dict):
        return None
    buy = _num(post_sync.get("buy"))
    u_buy = _num(post_sync.get("unknown_buy"))
    sell = _num(post_sync.get("sell"))
    if buy is None or u_buy is None or sell is None:
        return None
    gap = _num(post_sync.get("gap_buy", 0.0))     # absent = no floor = pre-C5
    if gap is None or gap < 0:
        return None
    return gross - adj + buy + u_buy - sell + gap


def _apply(basis_result, gross_book, post_sync) -> dict:
    res = dict(basis_result) if isinstance(basis_result, dict) else {}
    if res.get("state") != "ok":
        return res                      # unknown / net-zero called: untouched
    basis = _num(res.get("basis"))
    if res.get("source") == "broker":
        gross = _broker_gross(res, gross_book, post_sync)
    else:
        gross = _num(gross_book)
    if gross is None or gross <= 0 or basis is None or basis <= 0:
        return _unknown(res)
    limit = LEVERAGE_LIMIT_X
    room = limit * basis - gross
    res["leverage"] = gross / basis
    res["leverage_max"] = limit
    res["leverage_gross"] = gross
    res["leverage_room"] = max(0.0, room)
    res["over_dollars"] = max(0.0, -room)       # sell leg C's seam; B never renders it
    if room <= 0:                               # INCLUSIVE: at the limit is held
        res["state"] = "called"
        res["called_by"] = CALLED_BY
        res["reason"] = reason_text(res["leverage"], res.get("source"), limit)
    return res


def apply(basis_result, gross_book, *, post_sync=None) -> dict:
    """`basis_result` (`broker_frame.reconcile_budget_basis`'s dict) with the leverage
    limit applied; a new dict, the input is never mutated.

    state "ok" and gross >= `LEVERAGE_LIMIT_X` x basis (inclusive) -> state "called",
    `called_by` "leverage", `reason`; state "ok" and under it -> unchanged plus
    `leverage`, `leverage_max`, `leverage_gross`, `leverage_room` (what
    `daily_budget.allocate` shares with the day budget) and `over_dollars`; state "ok"
    with a gross or basis that isn't a positive number (or a broker source with no
    `post_sync` dict) -> state "unknown" ("account leverage couldn't be measured");
    any other state -> returned as is. Never raises."""
    try:
        return _apply(basis_result, gross_book, post_sync)
    except Exception:
        res = dict(basis_result) if isinstance(basis_result, dict) else {}
        return _unknown(res) if res.get("state") == "ok" else res


def after_buy(basis_result, dollars) -> "dict | None":
    """Leverage if `dollars` more were bought: {"leverage", "at_limit", "limit",
    "source"}; None unless `basis_result` is a state "ok" `apply` result with a finite
    gross and basis and `dollars` is a finite number >= 0. Never raises."""
    try:
        res = basis_result if isinstance(basis_result, dict) else {}
        if res.get("state") != "ok":
            return None
        g = _num(res.get("leverage_gross"))
        b = _num(res.get("basis"))
        d = _num(dollars)
        if g is None or b is None or b <= 0 or d is None or d < 0:
            return None
        limit = _num(res.get("leverage_max"))      # the basis's own limit (a lower tier)
        if limit is None:
            limit = LEVERAGE_LIMIT_X
        return {"leverage": (g + d) / b, "at_limit": g + d >= limit * b,
                "limit": limit, "source": res.get("source")}
    except Exception:
        return None

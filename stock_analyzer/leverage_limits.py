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

`apply(basis_result, gross_book, post_sync=..., tier_ctx=...)` is the last line of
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
DRAWDOWN TIER (LeverageLimits C4, owner 2026-12-21 Q4 / 2026-12-24): the limit is
`LEVERAGE_LIMIT_DRAWDOWN_X` instead of `LEVERAGE_LIMIT_X` for the whole day when the previous
completed session's account record is at or below `LEVERAGE_GIVEBACK_DRAWDOWN_PCT` under its
flow-adjusted high (`equity_drawdown.read`, handed in as `tier_ctx` = `{"drawdown": <read>}`), or
when that drawdown couldn't be read. `limit_for` decides; `equity_drawdown` never compares against
the line. `tier_ctx` None means "not wired" (tests only); production passes
`equity_drawdown.tier_ctx`'s dict. Sizes only.

MUST NOT import `stock_analyzer.margin`, `equity_drawdown`, `daily_budget` or
`hold_reasons` (awareness-only invariant, tests/test_margin.py `_GATE_MODULES`).
Decision-bearing: a `_GATE_FILES` member. The limit is imported from constants.py
and never typed here.
"""
from __future__ import annotations

import math

from stock_analyzer.constants import (
    LEVERAGE_GIVEBACK_DRAWDOWN_PCT,
    LEVERAGE_GIVEBACK_LOOKBACK_DAYS,
    LEVERAGE_LIMIT_DRAWDOWN_X,
    LEVERAGE_LIMIT_X,
)

CALLED_BY = "leverage"
TIER_NORMAL = "normal"
TIER_DRAWDOWN = "drawdown"
_TIER_UNREAD_WHY = "the account's drawdown couldn't be read"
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


def _is_measured(dd) -> bool:
    return (isinstance(dd, dict) and dd.get("state") == "measured"
            and _num(dd.get("drawdown_pct")) is not None)


def limit_for(tier_ctx) -> dict:
    """The leverage limit in force today: {limit_x, tier, reasons, unread, as_of,
    drawdown_pct, peak_date, lookback}. `tier_ctx` None = not wired (tests only): the normal
    limit. Otherwise `tier_ctx["drawdown"]` is `equity_drawdown.read`'s result: a measured
    drawdown at or below `LEVERAGE_GIVEBACK_DRAWDOWN_PCT` (inclusive) is the drawdown tier
    (`LEVERAGE_LIMIT_DRAWDOWN_X`), a measured one above it the normal limit, and one that
    can't be read (anything else, a malformed ctx included) the drawdown tier with `unread`
    set and the reason in `reasons`. The tier's limit never exceeds `LEVERAGE_LIMIT_X`.
    Never raises."""
    try:
        if tier_ctx is None:
            return _tier_result(LEVERAGE_LIMIT_X, TIER_NORMAL, [], False, None)
        dd = tier_ctx.get("drawdown") if isinstance(tier_ctx, dict) else None
        if not _is_measured(dd):
            why = dd.get("why") if isinstance(dd, dict) else None
            why = why if isinstance(why, str) and why.strip() else _TIER_UNREAD_WHY
            return _tier_result(min(LEVERAGE_LIMIT_X, LEVERAGE_LIMIT_DRAWDOWN_X),
                                TIER_DRAWDOWN, [why], True, dd)
        if _num(dd.get("drawdown_pct")) <= LEVERAGE_GIVEBACK_DRAWDOWN_PCT:     # INCLUSIVE
            return _tier_result(min(LEVERAGE_LIMIT_X, LEVERAGE_LIMIT_DRAWDOWN_X),
                                TIER_DRAWDOWN, [], False, dd)
        return _tier_result(LEVERAGE_LIMIT_X, TIER_NORMAL, [], False, dd)
    except Exception:
        return _tier_result(min(LEVERAGE_LIMIT_X, LEVERAGE_LIMIT_DRAWDOWN_X),
                            TIER_DRAWDOWN, [_TIER_UNREAD_WHY], True, None)


def _tier_result(limit_x, tier, reasons, unread, dd) -> dict:
    dd = dd if isinstance(dd, dict) else {}
    return {"limit_x": limit_x, "tier": tier, "reasons": reasons, "unread": unread,
            "as_of": dd.get("as_of"), "drawdown_pct": dd.get("drawdown_pct"),
            "peak_date": dd.get("peak_date"), "lookback": dd.get("lookback"),
            "as_of_fell_back_from": dd.get("as_of_fell_back_from"),
            "fell_back_why": dd.get("fell_back_why")}


_WEEKDAYS_SUN0 = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_DOW_OFFSET = (0, 3, 2, 5, 0, 3, 5, 1, 4, 6, 2, 4)      # Sakamoto's day-of-week table


def _fmt_session(iso) -> "str | None":
    """'Wed Dec 23' from an ISO date (the text `market_trend.fmt_session` prints), or None.
    The weekday is computed here (this module imports only `math` and the constants)."""
    try:
        y, m, d = (int(p) for p in str(iso)[:10].split("-"))
        if not (1 <= m <= 12 and 1 <= d <= 31):
            return None
        yy = y - (1 if m < 3 else 0)
        wd = (yy + yy // 4 - yy // 100 + yy // 400 + _DOW_OFFSET[m - 1] + d) % 7
        return f"{_WEEKDAYS_SUN0[wd]} {_MONTHS[m - 1]} {d}"
    except Exception:
        return None


def tier_clause(cache) -> "str | None":
    """The sentence that says the drawdown tier is in force, or None (the normal limit, or
    anything that isn't a budget cache / basis dict). One voice for every surface: the Home
    line, the Risk Analysis banner, the status line, the Trade Journal preview and the emails.
    Plain text: no dollar sign, no markdown. Never raises."""
    try:
        if not isinstance(cache, dict) or cache.get("limit_tier") != TIER_DRAWDOWN:
            return None
        lim = limit_text(cache.get("leverage_max"))
        norm = limit_text(cache.get("limit_normal"))
        line = f"{abs(LEVERAGE_GIVEBACK_DRAWDOWN_PCT):g}"
        n = cache.get("tier_lookback")
        n = int(n) if _num(n) is not None else LEVERAGE_GIVEBACK_LOOKBACK_DAYS
        head = f"Your limit today is {lim}×, not {norm}×: "
        dd = _num(cache.get("tier_drawdown_pct"))
        if cache.get("tier_unread") or dd is None:
            why = cache.get("tier_why")
            why = why if isinstance(why, str) and why.strip() else _TIER_UNREAD_WHY
            why = why.strip().rstrip(".").replace("$", "")
            return (f"{head}the account's drawdown couldn't be read ({why}). It returns to "
                    f"{norm}× once the drawdown can be read and is less than {line}% below "
                    f"its {n}-session high.")
        peak = _fmt_session(cache.get("tier_peak_date"))
        as_of = _fmt_session(cache.get("tier_as_of"))
        text = (f"{head}the account is {abs(dd):.1f}% below its {n}-session high"
                + (f" ({peak} close)" if peak else "")
                + (f" as of the {as_of} close" if as_of else "") + ". "
                f"It returns to {norm}× after a close less than {line}% below its "
                f"{n}-session high.")
        back = _fmt_session(cache.get("tier_as_of_fell_back_from"))
        if back and as_of:
            why = cache.get("tier_fell_back_why")
            why = why.strip().replace("$", "") if isinstance(why, str) and why.strip() else None
            text += (f" The {back} close record can't be used yet"
                     + (f" ({why})" if why else "") + f", so the {as_of} close is used.")
        return text
    except Exception:
        return None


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


def _apply(basis_result, gross_book, post_sync, tier_ctx=None) -> dict:
    res = dict(basis_result) if isinstance(basis_result, dict) else {}
    if res.get("state") != "ok":
        return res                      # unknown / net-zero called: untouched
    basis = _num(res.get("basis"))
    t = limit_for(tier_ctx)
    limit = t["limit_x"]
    res["limit_tier"] = t["tier"]
    res["limit_normal"] = LEVERAGE_LIMIT_X
    res["tier_unread"] = t["unread"]
    res["tier_why"] = t["reasons"][0] if t["reasons"] else None
    res["tier_drawdown_pct"] = t["drawdown_pct"]
    res["tier_peak_date"] = t["peak_date"]
    res["tier_as_of"] = t["as_of"]
    res["tier_lookback"] = t["lookback"]
    res["tier_as_of_fell_back_from"] = t["as_of_fell_back_from"]
    res["tier_fell_back_why"] = t["fell_back_why"]
    if res.get("source") == "broker":
        gross = _broker_gross(res, gross_book, post_sync)
    else:
        gross = _num(gross_book)
    if gross is None or gross <= 0 or basis is None or basis <= 0:
        return _unknown(res)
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


def apply(basis_result, gross_book, *, post_sync=None, tier_ctx=None) -> dict:
    """`basis_result` (`broker_frame.reconcile_budget_basis`'s dict) with the leverage
    limit applied; a new dict, the input is never mutated.

    `tier_ctx` is `equity_drawdown.tier_ctx`'s dict; `limit_for` turns it into the limit in
    force (the normal `LEVERAGE_LIMIT_X`, or the drawdown tier's lower one). None means "not
    wired" (tests only); production passes the dict. A state "ok" result also carries
    `limit_tier`, `limit_normal`, `tier_unread`, `tier_why` and the `tier_*` drawdown fields.

    state "ok" and gross >= the limit x basis (inclusive) -> state "called",
    `called_by` "leverage", `reason`; state "ok" and under it -> unchanged plus
    `leverage`, `leverage_max`, `leverage_gross`, `leverage_room` (what
    `daily_budget.allocate` shares with the day budget) and `over_dollars`; state "ok"
    with a gross or basis that isn't a positive number (or a broker source with no
    `post_sync` dict) -> state "unknown" ("account leverage couldn't be measured");
    any other state -> returned as is. Never raises."""
    try:
        return _apply(basis_result, gross_book, post_sync, tier_ctx)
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

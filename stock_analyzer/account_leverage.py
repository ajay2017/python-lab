"""
The ONE reader of the account's leverage, account-total and margin-call figures
(LeverageReadoutStaleCashMix, `docs/bug-register.md`).

Every leverage / account-total / margin-call figure a page shows is the leverage LIMIT's own
figure (`effective_capital.reconciled_basis`), never journal MV + the raw synced cash. The raw
mix reads LOW after a post-sync margin BUY: (G+X)/(G+X+C), with C (the synced cash) not yet
reduced by X, is the unsafe direction. The gate's figures are never less conservative: the
lower of the journal and Robinhood's equity, buys spent, an untimed or gap sale never added.
`read` takes the gross, the equity and the leverage straight from the gate's result and derives
only cash = equity - gross; it never falls back to MV + synced cash when the gate can't measure
(it says so: UNMEASURED) and never recomputes the leverage.

Pure: no Streamlit, no DB, no clock reads. Deliberately does NOT import
`stock_analyzer.margin` (the gate's result carries everything). Decision-bearing (the figures
the owner reads to size a buy and to see a margin call): a `_GATE_FILES` member and a
`tests/test_margin.py` `_GATE_MODULES` member. Every public function returns None or a
documented default on junk and never raises. Dollar amounts in the sentences come back raw
(`$1,000`) when no `fmt_usd` is given: the page passes its privacy mask as `fmt_usd` and
escapes `$` for markdown.
"""
from __future__ import annotations

import math

import pandas as pd

from stock_analyzer import cash_as_of, daily_budget, effective_capital, leverage_limits, sync_timing

MEASURED, CALLED, UNMEASURED = "measured", "called", "unmeasured"

_FIG_KEYS = ("gross", "equity", "cash", "debit", "leverage", "leverage_max", "source",
             "synced_cash", "cash_change")


def _f(x) -> "float | None":
    """A finite float, or None (a bool, a non-number, NaN and inf are all None)."""
    if isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _str(x) -> "str | None":
    return x.strip() if isinstance(x, str) and x.strip() else None


def _tickers(x) -> list:
    """The list of non-empty ticker names in a list / tuple / set; [] otherwise."""
    if isinstance(x, (set, frozenset)):
        x = sorted(x, key=str)
    if not isinstance(x, (list, tuple)):
        return []
    return [str(t) for t in x if str(t).strip()]


def _fig(state, why, **kw) -> dict:
    out = {"state": state, "why": why, "held": False, "lag_uncertain_tickers": []}
    for k in _FIG_KEYS:
        out[k] = None
    out.update(kw)
    return out


def read(basis, synced_cash=None) -> dict:
    """The account's figures from a `reconciled_basis` result.

    {state, why, gross, equity, cash, debit, leverage, leverage_max, held, source,
    synced_cash, cash_change, lag_uncertain_tickers}.

    MEASURED: the basis is state "ok", or state "called" by the leverage limit itself
    (`leverage_limits.CALLED_BY`: at or above the limit is HELD, the figures are still the
    gate's), with a finite leverage, leverage_gross and basis (gross > 0, basis > 0).
    `gross` = `leverage_gross`, `equity` = `basis`, `leverage` = the gate's own value (passed
    through, never recomputed), `cash` = equity - gross, `debit` = max(0, gross - equity),
    `cash_change` = cash - `synced_cash` (None when the synced cash is unreadable): what the
    trades logged since the cash record did to it. CALLED: any other "called" basis (net capital
    at or below zero): `why` is the gate's reason, every figure None. UNMEASURED: anything else
    (state "unknown", junk): `why` is the gate's reason, else
    `leverage_limits.UNMEASURED_REASON`; every figure None. Never raises."""
    try:
        b = basis if isinstance(basis, dict) else {}
        state = b.get("state")
        reason = _str(b.get("reason"))
        by_leverage = state == "called" and b.get("called_by") == leverage_limits.CALLED_BY
        if state == "ok" or by_leverage:
            gross = _f(b.get("leverage_gross"))
            equity = _f(b.get("basis"))
            lev = _f(b.get("leverage"))
            if gross is None or equity is None or lev is None or gross <= 0 or equity <= 0:
                return _fig(UNMEASURED, reason or leverage_limits.UNMEASURED_REASON)
            sc = _f(synced_cash)
            cash = equity - gross
            return _fig(
                MEASURED, None, gross=gross, equity=equity, cash=cash,
                debit=max(0.0, gross - equity), leverage=lev,
                leverage_max=_f(b.get("leverage_max")), held=by_leverage,
                source=b.get("source"), synced_cash=sc,
                cash_change=None if sc is None else cash - sc,
                lag_uncertain_tickers=_tickers(b.get("lag_uncertain_tickers")))
        if state == "called":
            return _fig(CALLED, reason or daily_budget.CALLED_REASON)
        return _fig(UNMEASURED, reason or leverage_limits.UNMEASURED_REASON)
    except Exception:
        return _fig(UNMEASURED, leverage_limits.UNMEASURED_REASON)


def _measured(fig) -> "dict | None":
    """`fig` when it is a MEASURED `read` result with finite figures, else None."""
    if not isinstance(fig, dict) or fig.get("state") != MEASURED:
        return None
    for k in ("gross", "equity", "cash", "debit", "leverage"):
        if _f(fig.get(k)) is None:
            return None
    return fig


def leverage_cache(fig) -> "dict | None":
    """The `_leverage_cache` value for a `read` result.

    MEASURED: today's keys carrying the gate's figures: `levered` (debit > 0), `margin_debit`,
    `net_capital` (the equity), `equity` (the STOCK value, the gross: the legacy key name every
    reader already uses), `ratio` (the gate's leverage), `stale` False, `cash_seen` True, plus
    `leverage_max`, `source`, `held`, `called` False. CALLED: {"called": True, "why"} and no
    figure key (a reader that reads only a measured dict sees no figure). UNMEASURED or junk:
    None. Never raises."""
    try:
        m = _measured(fig)
        if m is not None:
            return {"levered": m["debit"] > 0, "margin_debit": m["debit"],
                    "net_capital": m["equity"], "equity": m["gross"], "ratio": m["leverage"],
                    "stale": False, "cash_seen": True, "leverage_max": m.get("leverage_max"),
                    "source": m.get("source"), "held": bool(m.get("held")), "called": False}
        if isinstance(fig, dict) and fig.get("state") == CALLED and _str(fig.get("why")):
            return {"called": True, "why": fig["why"]}
        return None
    except Exception:
        return None


def _skip_set(frame) -> set:
    """The tickers `effective_capital.broker_post_sync` skips: the frame's unpriced and
    split-excluded ones, upper-cased (the same derivation)."""
    skip = {str(t).strip().upper() for t in frame.get("unpriced")}
    for e in frame.get("excluded"):
        if isinstance(e, dict) and e.get("ticker"):
            skip.add(str(e["ticker"]).strip().upper())
    return skip


def _short(frame) -> dict:
    """{TICKER: $ Robinhood holds beyond the journal}: the cap `broker_post_sync` puts on a
    post-sync SELL (a frame row with `dollars` < 0)."""
    short: dict = {}
    rows = frame.get("rows")
    for r in (rows if isinstance(rows, (list, tuple)) else ()):
        try:
            d = float(r["dollars"])
            tk = str(r["ticker"]).strip().upper()
        except (TypeError, ValueError, KeyError):
            continue
        if math.isfinite(d) and d < 0:
            short[tk] = short.get(tk, 0.0) - d
    return short


def counted_rows(inputs, trades_df, basis) -> "dict | None":
    """The trade rows the GATE counted for `basis`, found by re-running the gate's own split
    (`daily_budget.trades_after_split`) with the gate's own cut and skip set: the cash record's
    save (`inputs["cash_as_of"]`) on a journal source, the Robinhood frame's `captured_at`
    (skipping its unpriced and split-excluded tickers, as `effective_capital.broker_post_sync`
    does) on a broker source.

    {"untimed_buy": {"tickers", "usd"}, "untimed_sell": {"tickers", "usd"}, "since_tickers"}:
    the rows the app can't place against the cash record, by side (a BUY is counted spent, a
    SELL never added), and the sorted tickers the gate moved the figure for. Journal source:
    certain-after BUYs and SELLs, untimed BUYs, and the floored gap BUYs it took off. Broker
    source: certain-after BUYs, certain-after SELLs whose CAPPED contribution is above 0 (the
    cap is `min($ sold, $ Robinhood still holds)` per ticker, as `broker_post_sync` applies it),
    untimed BUYs and the floored `leverage_gap_tickers`. An untimed SELL moves no figure, so it
    is never in `since_tickers`. None when any input is unreadable. Never raises."""
    try:
        if not isinstance(inputs, dict) or not isinstance(basis, dict):
            return None
        if not isinstance(trades_df, pd.DataFrame):
            return None
        broker = basis.get("source") == "broker"
        skip: set = set()
        short: dict = {}
        extra: list = []
        if broker:
            frame = inputs.get("broker_frame")
            if not isinstance(frame, dict):
                return None
            if effective_capital.broker_post_sync(trades_df, frame) is None:
                return None                         # the gate itself couldn't read it
            cut = frame.get("captured_at")
            skip = _skip_set(frame)
            short = _short(frame)
            extra = _tickers(basis.get("leverage_gap_tickers"))
        else:
            cut = inputs.get("cash_as_of")
            extra = _tickers(basis.get("gap_buy_tickers"))
        if cut is None:
            return None
        cut_ts = pd.to_datetime(cut, utc=True)
        if pd.isna(cut_ts):
            return None
        # the whole log first: the gate's own "unreadable" (a BUY or SELL it can't value) is
        # this function's None whichever side the bad row is on
        if daily_budget.trades_after_split(trades_df, None, cut_ts, skip_tickers=skip) is None:
            return None
        empty = {"tickers": [], "usd": 0.0}
        if trades_df.empty:
            return {"untimed_buy": dict(empty), "untimed_sell": dict(empty), "since_tickers": []}
        acts = trades_df["action"].astype(str).str.upper()
        sides = {}
        for side in ("BUY", "SELL"):
            df = trades_df[acts == side].reset_index(drop=True)
            run = daily_budget.trades_after_split(df, None, cut_ts, skip_tickers=skip)
            if run is None:
                return None
            after = daily_budget._trade_rows(
                df, lambda d, ts, c: c == sync_timing.AFTER, cut_ts)
            if after is None:
                return None
            by_tk: dict = {}
            for tk, _act, usd, _ts, _code, _sh in after:
                if tk not in skip:
                    by_tk[tk] = by_tk.get(tk, 0.0) + usd
            sides[side] = (run, by_tk)
        (b_run, b_after), (s_run, s_after) = sides["BUY"], sides["SELL"]
        since = set(b_after) | set(b_run["unknown_tickers"]) | set(extra)
        if broker:
            since |= {tk for tk, usd in s_after.items() if min(usd, short.get(tk, 0.0)) > 0}
        else:
            since |= set(s_after)
        return {"untimed_buy": {"tickers": list(b_run["unknown_tickers"]),
                                "usd": float(b_run["unknown_buy"])},
                "untimed_sell": {"tickers": list(s_run["unknown_tickers"]),
                                 "usd": float(s_run["unknown_sell"])},
                "since_tickers": sorted(since)}
    except Exception:
        return None


def _default_usd(x) -> str:
    return f"${x:,.0f}"


def _money(x, fmt_usd) -> str:
    """A signed amount through `fmt_usd`: the sign outside the formatted magnitude."""
    return ("-" if round(x) < 0 else "") + (fmt_usd or _default_usd)(abs(x))


def since_sync_sentence(fig, rows, fmt_usd=None) -> "str | None":
    """What the trades logged since the cash record did to the cash tile ("Net Cash" when there is
    a margin debit, else "Cash", as the page labels it): the synced cash minus (a
    buy) or plus (a sale) that amount, and the tickers behind it (`counted_rows`'
    `since_tickers`). None unless the figure is MEASURED and the change doesn't round to $0.
    `fmt_usd(v)` formats a magnitude (the page's privacy mask). Never raises."""
    try:
        m = _measured(fig)
        if m is None:
            return None
        change, synced = _f(m.get("cash_change")), _f(m.get("synced_cash"))
        if change is None or synced is None or round(abs(change)) == 0:
            return None
        names = cash_as_of._names(rows.get("since_tickers")) if isinstance(rows, dict) else []
        what = f" ({cash_as_of._join(names)})" if names else ""
        tile = "Net Cash" if m["debit"] > 0 else "Cash"      # the tile label's own rule
        return (f"ℹ️ {tile} above is {_money(synced, fmt_usd)} from the cash record "
                f"{'minus' if change < 0 else 'plus'} {(fmt_usd or _default_usd)(abs(change))} "
                f"for the trades logged since it{what}: the same figures the leverage limit "
                f"sizes from.")
    except Exception:
        return None


def untimed_sentence(rows, fmt_usd=None) -> "str | None":
    """The rows with no fill time the app can place against the cash record (a blank-time hand
    log or an import on the cash record's own day), and what the app counts them as for leverage
    and new-position sizes: a BUY as already spent, a SELL as not yet received. Each side names
    its own tickers and its own dollars ("(about ...)" is left out for a side that rounds to
    $0). None when neither side has a row. Never raises."""
    try:
        if not isinstance(rows, dict):
            return None
        sides = []
        for key in ("untimed_buy", "untimed_sell"):
            s = rows.get(key)
            s = s if isinstance(s, dict) else {}
            sides.append((cash_as_of._names(s.get("tickers")), _f(s.get("usd"))))
        (buys, buy_usd), (sells, sell_usd) = sides
        clauses = []
        if buys:
            clauses.append(cash_as_of._gap_phrase(
                buys, buy_usd, fmt_usd, "{who}'s buy{amt}", "the buys of {who}{amt}")
                + " as already spent")
        if sells:
            clauses.append(cash_as_of._gap_phrase(
                sells, sell_usd, fmt_usd, "{who}'s sale{amt}", "the sales of {who}{amt}")
                + " as not yet received")
        if not clauses:
            return None
        who = cash_as_of._names(buys + sells)
        return (f"ℹ️ {cash_as_of._join(who)} {'has' if len(who) == 1 else 'have'} no fill time "
                f"the app can place against the cash record (left blank, or an import): for "
                f"leverage and new-position sizes the app counts {' and '.join(clauses)}.")
    except Exception:
        return None


def broker_source_sentence(fig, journal_stock_value, fmt_usd=None) -> "str | None":
    """On a day the leverage limit sized from Robinhood's positions, why Invested Equity differs
    from the journal's holdings. None unless the figure is MEASURED from the broker and the
    difference (`gross` - `journal_stock_value`) doesn't round to $0. Never raises."""
    try:
        m = _measured(fig)
        jv = _f(journal_stock_value)
        if m is None or m.get("source") != "broker" or jv is None:
            return None
        diff = m["gross"] - jv
        if round(abs(diff)) == 0:
            return None
        return (f"ℹ️ Invested Equity is Robinhood's positions plus the trades logged since its "
                f"sync, {(fmt_usd or _default_usd)(abs(diff))} {'less' if diff < 0 else 'more'} "
                f"than your journal's holdings: the leverage limit sizes from it (see the 🧪 net "
                f"capital check). Concentration limits still measure your journal's holdings.")
    except Exception:
        return None


def unmeasured_line(fig) -> "str | None":
    """The line a page prints in place of every leverage, account-total and margin-call figure
    when the leverage limit couldn't measure the account. None for a MEASURED or CALLED figure
    (a called day is stated by the called text) and for junk. Never raises."""
    try:
        if not isinstance(fig, dict) or fig.get("state") != UNMEASURED:
            return None
        why = _str(fig.get("why")) or leverage_limits.UNMEASURED_REASON
        head = "📐 No leverage, account-total or margin-call figure on this page: "
        if why == leverage_limits.UNMEASURED_REASON:
            return (head + "the leverage limit couldn't measure the account (see the 📐 line "
                    "on 🏠 Home for its reason).")
        return head + why.rstrip(".") + "."
    except Exception:
        return None

"""
The ONE builder of the sizing capital inputs: F-255's net capital and the F-306
budget basis, each the LOWER of the journal figure and Robinhood's own positions
(U7 C3 / C4, `docs/plans/net-capital-broker-frame-c3-spec.md`).

Why a module of its own: the budget must be fed the RAW journal net capital and
state (`margin.resolve_net_capital`), never F-255's reconciled net. A BUY logged
after the broker sync is already subtracted by `daily_budget.budget_basis`'s lag
correction; feeding it the reconciled net would subtract it twice (G + C - 2K).
`resolve` builds the budget inputs from the raw pair and exposes the reconciled
pair only as `["net"]` / `["state"]`, so no call site can hand a net figure to
budget code. `budget_view` (app / Home / Watchlist / Analysis) and the cron's
`headless_alert_engine` both go through here, so the app and the emails size
from the same number.

Pure: no Streamlit, no DB, no clock reads (callers pass `now`). Deliberately does
NOT import `stock_analyzer.margin` (callers pass `resolve_net_capital`'s output;
margin's awareness-only import fence stays intact) and does NOT import
`budget_view` (which imports this module). Decision-bearing: a `_GATE_FILES`
member, and a `tests/test_margin.py` `_GATE_MODULES` member.

TIGHTENING-ONLY: every net / basis returned is <= the journal figure passed in
(`broker_frame`'s invariant); a missing, unpaired, implausible or unpriced
snapshot leaves the journal figure untouched and says so.

Frozen broker cash (LeverageLimits C5-1, `docs/plans/c5-frozen-cash.md`): the
connection verdict still never enters here; only the cash row's own SnapTrade
stamp does (`cash_as_of.decide(cash_rec)`, passed as `cash_check`; floored only when the stamp is more
than `SNAPTRADE_HOLDINGS_REFRESH_STALE_HOURS` before the save), and it only
tightens: a floored row ages the figure from the stamp, subtracts the BUYs filled
between the stamp and the save from the journal basis (when no usable Robinhood
frame bounds it) and adds them to the broker leverage gross; an unread stamp
withholds every size. With no `cash_check` every output is the pre-C5 one.
"""
from __future__ import annotations

import math

import numpy as np

from stock_analyzer import (
    broker_frame, cash_as_of, daily_budget, leverage_limits, sync_timing,
)
from stock_analyzer.constants import BROKER_FRAME_PAIR_MAX_MINUTES
from stock_analyzer.daily_pnl import _is_split


# `cash_check` default: "none passed" = today's behaviour exactly. C5-2 passes
# `cash_as_of.decide(cash_rec)`; any other value, None included, goes through
# `cash_as_of.parse_check`, and an invalid one fails closed (every size withheld).
CASH_CHECK_UNSET = object()

# `leverage_ctx` default (LeverageLimits C4): "none passed" = no `leverage_ctx` key in the budget
# inputs, so `reconciled_basis` hands `leverage_limits.apply` no `tier_ctx` (the normal limit; tests
# only). Production passes `equity_drawdown.tier_ctx`'s dict, which is always a dict.
LEVERAGE_CTX_UNSET = object()


def budget_inputs(gross_book, net_capital, basis_state, acct_rec, frame=None,
                  cash_check=CASH_CHECK_UNSET, leverage_ctx=LEVERAGE_CTX_UNSET) -> dict:
    """The dict `daily_budget.budget_basis` is fed from. `acct_rec` None /
    non-dict -> no cash record (-> basis unknown); a failed resolution passes
    basis_state "unknown". `net_capital` / `basis_state` MUST be the raw journal
    pair (see the module docstring). `frame` is `broker_frame.broker_frame`'s
    result (None = not computed): `reconciled_basis` tightens the basis with it.
    `cash_check` (`cash_as_of.decide`'s dict) adds the key "cash_check" only when
    passed (see `CASH_CHECK_UNSET`). `leverage_ctx` (`equity_drawdown.tier_ctx`'s dict) adds
    the key "leverage_ctx" only when passed (see `LEVERAGE_CTX_UNSET`)."""
    ok = isinstance(acct_rec, dict)
    out = {
        "gross_book":   gross_book,
        "net_capital":  net_capital,
        "basis_state":  basis_state or "unknown",
        "cash_balance": acct_rec.get("cash_balance") if ok else None,
        "cash_as_of":   acct_rec.get("updated_at") if ok else None,
        "broker_frame": frame,
    }
    if cash_check is not CASH_CHECK_UNSET:
        out["cash_check"] = cash_check
    if leverage_ctx is not LEVERAGE_CTX_UNSET:
        out["leverage_ctx"] = leverage_ctx
    return out


def broker_post_sync(trades_df, frame, *, gap_floor=None) -> "dict | None":
    """What was logged AFTER the Robinhood snapshot, for a broker-bound basis's gross
    (`leverage_limits.apply`): `daily_budget.trades_after_split` over the trades after
    the frame's `captured_at`, with the frame's unpriced and split-excluded tickers
    skipped. Such a ticker is not in `gross_book - frame_adjust` the normal way, so
    subtracting its SELL would under-read and adding its BUY would count it twice.
    `"sell"` is capped per ticker at what the frame shows Robinhood still holding (that
    ticker's `rows` entry with `dollars` < 0, the journal short of the broker by that
    much): `gross_book - frame_adjust` IS Robinhood's holdings, so a SELL that filled
    before the sync but carries a later fill time leaves no row and must not come off
    a second time (journal AAA 20 / BBB 70 at $100 = Robinhood, a $1,000 BBB SELL timed
    after the sync: the gross reads 9,000, not 8,000). No row, or a `dollars` that is
    missing, not a number or >= 0, caps at 0 (nothing subtracted: tightening). The raw
    total stays as `"sell_uncapped"`; BUYs and unknown-time rows are as
    `daily_budget.trades_after_split` returns them. None when the frame isn't state "ok" with a `captured_at`, or the trade log can't
    be read, or the frame lacks its `unpriced` / `excluded` lists (the caller reads None as
    an unmeasurable leverage).

    `gap_floor` (None = pre-C5: no `"gap_buy"` key): the cash row's own SnapTrade stamp
    when it is older than its save time (`cash_as_of`). Adds `"gap_buy"`, the $ at the
    frame's price of the BUYs filled between that stamp and the frame's `captured_at`
    (`daily_budget.trades_in_gap`; never also in `trades_after_split`) that the frozen
    copy still lacks: per ticker `price * min(gap shares, max(0, the frame row's diff minus that
    ticker's post-sync / unknown-time BUY shares))` (those are already added via `buy` / `unknown_buy`),
    nothing for a ticker with no row or a non-positive row (the copy already holds it).
    A gap SELL is never subtracted. `"gap_tickers"` names the tickers that added. None when
    the gap log can't be read or a gap-buy ticker's frame row isn't a finite number.
    Pure, never raises."""
    try:
        if not isinstance(frame, dict) or frame.get("state") != "ok":
            return None
        cap = frame.get("captured_at")
        if cap is None:
            return None
        unpriced, excluded = frame.get("unpriced"), frame.get("excluded")
        if not isinstance(unpriced, (list, tuple, set, frozenset)) \
                or not isinstance(excluded, (list, tuple)):
            return None                 # a state "ok" frame always carries both lists
        skip = {str(t).strip().upper() for t in unpriced}
        for e in excluded:
            if isinstance(e, dict) and e.get("ticker"):
                skip.add(str(e["ticker"]).strip().upper())
        post = daily_budget.trades_after_split(trades_df, None, cap, skip_tickers=skip)
        if post is None:
            return None
        short: dict = {}                # {TICKER: $ the broker holds beyond the journal}
        rows = frame.get("rows")
        for r in (rows if isinstance(rows, (list, tuple)) else ()):
            try:
                d = float(r["dollars"])
                tk = str(r["ticker"]).strip().upper()
            except (TypeError, ValueError, KeyError):
                continue
            if math.isfinite(d) and d < 0:
                short[tk] = short.get(tk, 0.0) - d
        out = dict(post)
        out["sell_uncapped"] = post["sell"]
        out["sell"] = sum(min(usd, short.get(tk, 0.0))
                          for tk, usd in post["sell_by_ticker"].items())
        if gap_floor is not None:
            g = daily_budget.trades_in_gap(trades_df, gap_floor, cap, skip_tickers=skip)
            if g is None:
                return None
            # C5-2b: a frame row's `diff` also covers the BUYs logged after the frame (or at an
            # unknown time) that `buy` / `unknown_buy` already add, so they leave the gap cap.
            post_buy_sh = post.get("buy_shares_by_ticker")
            if post_buy_sh is None:
                post_buy_sh = {}
            pos: dict = {}
            for r in (rows if isinstance(rows, (list, tuple)) else ()):
                if isinstance(r, dict):
                    pos[str(r.get("ticker")).strip().upper()] = (r.get("diff"), r.get("price"))
            total, added = 0.0, []
            for tk, sh in g["buy_shares_by_ticker"].items():
                if tk not in pos:
                    continue                    # no row: the copy already holds it
                try:
                    diff, price = float(pos[tk][0]), float(pos[tk][1])
                except (TypeError, ValueError):
                    return None
                if not (math.isfinite(diff) and math.isfinite(price)):
                    return None
                usd = price * min(sh, max(0.0, diff - post_buy_sh.get(tk, 0.0)))
                if usd > 0:
                    total += usd
                    added.append(tk)
            out["gap_buy"] = total
            out["gap_tickers"] = sorted(added)
        return out
    except Exception:
        return None


def reconciled_basis(inputs, trades_df, day, now) -> dict:
    """`daily_budget.budget_basis` fed the raw journal pair, then tightened to
    Robinhood's positions. The ONLY budget-basis entry point for `budget_view`
    (its three sites) and the cron's `_run_daily_budget`. Returns the
    `budget_basis` dict plus {source, gap, checked, journal_net, frame_state,
    frame_adjust} (`broker_frame.reconcile_budget_basis`), then the leverage limit
    (`leverage_limits.apply`, LeverageLimits B): a basis whose account leverage is at
    or above `LEVERAGE_LIMIT_X` comes back state "called" with `called_by` "leverage";
    under it the basis carries `leverage`, `leverage_max`, `leverage_gross` and
    `leverage_room` (the room `daily_budget.allocate` shares with the day budget); an
    unmeasurable leverage comes back "unknown". A broker-bound basis measures its gross
    from Robinhood's positions plus what was logged after the sync (`broker_post_sync`).
    The app and the cron read the same result.

    A `bi["cash_check"]` (`cash_as_of.decide`'s dict; absent = pre-C5, the body
    below unchanged) is read through `cash_as_of.parse_check`: UNREAD withholds every
    size (`budget_unknown`, the check's reason); none / hand / legacy / current change
    nothing; FLOORED ages the figure from the floor (`budget_basis(age_from=)`),
    subtracts the BUYs filled between the floor and the save from the JOURNAL basis only
    when Robinhood's frame can't be compared (on the comparable path the min() against Robinhood's
    positions is already exact, `gap_floor=None`), and adds them to the broker leverage
    gross (`broker_post_sync(gap_floor=)`). The result carries `cash_check` (the state),
    and for FLOORED `cash_floor` (ISO), `leverage_gap_buy` and `leverage_gap_tickers`. `cash_withheld`
    is True when the sizes were withheld because of the cash row itself (an unread stamp, or a
    floor past `ACCOUNT_CASH_STALE_DAYS`)."""
    bi = inputs if isinstance(inputs, dict) else {}
    frame = bi.get("broker_frame")
    checked = "cash_check" in bi
    st, floor, why = (cash_as_of.parse_check(bi["cash_check"]) if checked
                      else (None, None, None))
    floored = st == cash_as_of.FLOORED
    if st == cash_as_of.UNREAD:
        basis = daily_budget.unknown_basis(why)
    else:
        # "Reconcile can actually compare": the same test `reconcile_budget_basis` applies for
        # `checked` (a usable "ok" frame, a numeric gross and cash). A frame that is merely
        # state "ok" but unusable must still get the journal gap subtraction (C5-2b, note 1).
        frame_ok = (broker_frame._frame_adjust(frame) is not None
                    and broker_frame._num(bi.get("gross_book")) is not None
                    and broker_frame._num(bi.get("cash_balance")) is not None)
        # Not floored: the exact pre-C5 call (no new keyword reaches budget_basis).
        floors = ({"age_from": floor, "gap_floor": None if frame_ok else floor}
                  if floored else {})
        basis = daily_budget.budget_basis(
            bi.get("gross_book"), bi.get("net_capital"),
            bi.get("basis_state") or "unknown", bi.get("cash_balance"),
            bi.get("cash_as_of"), trades_df, day, now, **floors)
    basis = broker_frame.reconcile_budget_basis(
        basis, bi.get("gross_book"), bi.get("cash_balance"), frame)
    broker_bound = basis.get("state") == "ok" and basis.get("source") == "broker"
    post = None
    if broker_bound:
        post = (broker_post_sync(trades_df, frame, gap_floor=floor) if floored
                else broker_post_sync(trades_df, frame))
    if checked:
        basis["cash_check"] = st
        # A basis withheld because of the cash row itself: no stamp, or a floor past the staleness
        # limit. (A stale `updated_at` is the existing "out of date" and not this.)
        basis["cash_withheld"] = st == cash_as_of.UNREAD or bool(basis.get("cash_floor_stale"))
        if floored:
            basis["cash_floor"] = floor.isoformat()
            if post is not None:
                basis["leverage_gap_buy"] = post.get("gap_buy")
                basis["leverage_gap_tickers"] = post.get("gap_tickers")
    return leverage_limits.apply(basis, bi.get("gross_book"), post_sync=post,
                                 tier_ctx=bi.get("leverage_ctx"))


def split_tickers_since(trades_df, captured_at) -> frozenset:
    """Upper-cased tickers with a SPLIT row logged AFTER, or at an UNKNOWN or
    UNREADABLE time relative to, the snapshot at `captured_at`. Their journal
    share count and the snapshot's may sit on different sides of the split, so
    `broker_frame` leaves them out of its adjust (U7-Split: a split the app
    can't place counted as BEFORE would multiply the pre-split shares into the
    adjust). `broker_sync.drift_excuses` does NOT excuse an unreadable split:
    the drift line stays visible as this exclusion's backstop. Rows are looked
    up by POSITION (`sync_timing.row_codes`), as `broker_sync.drift_excuses`
    does, so duplicate index labels can't pull in a split from before the sync.
    frozenset() on None or any failure."""
    try:
        if trades_df is None or captured_at is None:
            return frozenset()
        if "ticker" not in trades_df.columns or "action" not in trades_df.columns:
            return frozenset()
        codes = sync_timing.row_codes(trades_df, captured_at)
        if codes is None or not len(codes):
            return frozenset()
        # UNREADABLE (a `traded_at` that can't be parsed) may be on either side,
        # like UNKNOWN (U7-Split).
        pos = np.flatnonzero(np.isin(
            codes, (sync_timing.AFTER, sync_timing.UNKNOWN, sync_timing.UNREADABLE)))
        sub = trades_df.iloc[pos]
        out = set()
        for tk, act in zip(sub["ticker"], sub["action"]):
            tk = str(tk).strip().upper()
            if tk and tk != "NAN" and _is_split(act):
                out.add(tk)
        return frozenset(out)
    except Exception:
        return frozenset()


def resolve(gross_book, cash_rec, journal_net, journal_state, snapshot,
            holdings_df, price_map, now, *, trades_df=None,
            cash_check=CASH_CHECK_UNSET, leverage_ctx=LEVERAGE_CTX_UNSET) -> dict:
    """Everything a sizing surface needs, in one never-raising call.

    gross_book : the portfolio value the journal's net capital was built from.
    cash_rec : `db.load_account_cash()`; journal_net / journal_state :
        `margin.resolve_net_capital`'s two values (the RAW journal pair).
    snapshot : `db.load_broker_position_snapshot()`; holdings_df / price_map :
        the journal's holdings and the prices the gross book was valued at.

    Returns {net, state, rec, frame, acct, cash_as_of, captured_at,
    budget_inputs}: `net` / `state` are F-255's (reconciled, tightening-only);
    `rec` is `broker_frame.reconcile_net_capital`'s result; `budget_inputs` is
    built from the RAW journal pair + the frame (`reconciled_basis` does the
    rest). `cash_as_of` / `captured_at` are the two freshness stamps the Home
    memo signature carries. A failure anywhere reads as "no frame" / "journal
    figure unchanged". `cash_check` (`CASH_CHECK_UNSET` = none passed = pre-C5) is
    `cash_as_of.decide(cash_rec)`'s dict, handed to `budget_inputs` for
    `reconciled_basis`; `resolve`'s own return keys are unchanged. `leverage_ctx`
    (`LEVERAGE_CTX_UNSET` = none passed) is `equity_drawdown.tier_ctx`'s dict, forwarded to
    `budget_inputs` for `leverage_limits.apply`'s drawdown tier (LeverageLimits C4)."""
    cash = cash_rec if isinstance(cash_rec, dict) else None
    snap = snapshot if isinstance(snapshot, dict) else None
    captured_at = (snap.get("captured_at") or None) if snap else None
    try:
        frame = broker_frame.broker_frame(
            snap, cash, holdings_df, price_map, now,
            pair_max_minutes=BROKER_FRAME_PAIR_MAX_MINUTES,
            exclude_tickers=split_tickers_since(trades_df, captured_at))
    except Exception:
        frame = None
    try:
        rec = broker_frame.reconcile_net_capital(journal_net, journal_state, frame)
    except Exception:
        rec = {"net": journal_net, "state": journal_state, "source": "journal",
               "gap": None, "checked": False, "journal_net": journal_net,
               "frame_state": frame.get("state") if isinstance(frame, dict) else None}
    return {
        "net": rec["net"],
        "state": rec["state"],
        "rec": rec,
        "frame": frame,
        "acct": cash_rec,
        "cash_as_of": (cash.get("updated_at") or None) if cash else None,
        "captured_at": captured_at,
        "budget_inputs": budget_inputs(gross_book, journal_net, journal_state, cash,
                                       frame=frame, cash_check=cash_check,
                                       leverage_ctx=leverage_ctx),
    }


def broker_fields(basis) -> dict:
    """The fields the budget cache / dict / plan summary carry, from a
    `reconciled_basis` result: the Robinhood check's three, plus the leverage
    leverage limit's `called_by` ("leverage" or None) / `leverage` / `leverage_max` /
    `leverage_room` (LeverageLimits B) and the drawdown tier's fields (C4). Primitives only
    (the budget dict is persisted and emailed): no Timestamp, no frame."""
    b = basis if isinstance(basis, dict) else {}
    out = {
        "basis_source": b.get("source") or "journal",
        "broker_gap": b.get("gap"),
        "called_by": b.get("called_by"),
        "leverage": b.get("leverage"),
        "leverage_max": b.get("leverage_max"),
        "leverage_room": b.get("leverage_room"),
        # LeverageLimits C4: the drawdown tier (`leverage_max` already holds the tier's limit)
        "limit_tier": b.get("limit_tier"),
        "limit_normal": b.get("limit_normal"),
        "tier_unread": b.get("tier_unread"),
        "tier_why": b.get("tier_why"),
        "tier_drawdown_pct": b.get("tier_drawdown_pct"),
        "tier_peak_date": b.get("tier_peak_date"),
        "tier_as_of": b.get("tier_as_of"),
        "tier_lookback": b.get("tier_lookback"),
        "tier_as_of_fell_back_from": b.get("tier_as_of_fell_back_from"),
        "tier_fell_back_why": b.get("tier_fell_back_why"),
        "broker_rec": {k: b.get(k) for k in (
            "state", "source", "gap", "checked", "journal_net", "frame_state",
            "frame_adjust")},
    }
    if "cash_check" in b:                  # C5-1: only when a cash check ran
        for k in ("cash_check", "cash_floor", "gap_applied", "gap_adjustment",
                  "gap_uncertain", "gap_tickers", "gap_buy_tickers", "leverage_gap_buy",
                  "leverage_gap_tickers", "cash_withheld"):
            out[k] = b.get(k)
    return out


def _fmt_gap(g) -> str:
    try:
        v = float(g)
    except (TypeError, ValueError):
        return "n/a"
    return f"{v:.2f}" if math.isfinite(v) else "n/a"


def log_line(eff) -> str:
    """One cron-log line for a `resolve` result, e.g.
    `net capital source=journal gap=0.00 frame=ok state=levered`."""
    e = eff if isinstance(eff, dict) else {}
    rec = e.get("rec")
    if not isinstance(rec, dict):
        rec = {}
    frame = e.get("frame")
    fstate = frame.get("state") if isinstance(frame, dict) else None
    return (f"net capital source={rec.get('source') or 'journal'} "
            f"gap={_fmt_gap(rec.get('gap'))} frame={fstate or 'none'} "
            f"state={e.get('state')}")


def budget_log_suffix(budget) -> str:
    """Suffix for the cron's budget log lines:
    ` · basis_source=journal broker_gap=0.00 leverage=2.00 limit=2.25 tier=normal dd=n/a lev_left=1500`
    (the ` tier=... dd=...` pair appears only when the budget carries `limit_tier`, and
    ` tier_unread=1` follows `dd=` when the drawdown tier's input couldn't be read)
    (n/a when the budget has none; the Railway live check for LeverageLimits B)."""
    b = budget if isinstance(budget, dict) else {}

    def _fmt(v, spec):
        try:
            x = float(v)
        except (TypeError, ValueError):
            return "n/a"
        return format(x, spec) if math.isfinite(x) else "n/a"

    # LeverageLimits C4: the drawdown tier rides the log only when the budget carries it
    # (`limit_tier` is set by `leverage_limits.apply`; a dict without it logs as before).
    tier = ""
    if b.get("limit_tier"):
        tier = (f" tier={b.get('limit_tier')} dd={_fmt(b.get('tier_drawdown_pct'), '.1f')}"
                + (" tier_unread=1" if b.get("tier_unread") else ""))
    return (f" · basis_source={b.get('basis_source') or 'n/a'} "
            f"broker_gap={_fmt_gap(b.get('broker_gap'))}"
            f" leverage={_fmt(b.get('leverage'), '.2f')}"
            f" limit={_fmt(b.get('leverage_max'), 'g')}"
            + tier
            + f" lev_left={_fmt(b.get('leverage_left'), '.0f')}")

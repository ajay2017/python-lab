"""Daily new-position budget -- cap the SUM of a trading day's new buys.

F-255 caps ONE new position at NET_CAPITAL_POSITION_CAP_PCT of net capital;
nothing capped the day's total. This module is the pure decision: given what
was already bought today (logged), what was already pushed (emailed
allocations) and the day's candidate list, it sizes each candidate from what
is left of DAILY_NEW_POSITION_BUDGET_PCT of net capital, highest composite
first. See docs/plans/daily-new-position-budget.md.

Pure: no I/O, no Streamlit, no clock reads (now/day are parameters), never
mutates its inputs. MUST NOT import stock_analyzer.margin (awareness-only
invariant, tests/test_margin.py _GATE_MODULES) -- callers resolve
`margin.resolve_net_capital` and pass plain numbers/state names in.

Three-state conventions: None = "couldn't check" (never collapsed to {}).
A budget that cannot be checked withholds every budget-consuming SIZE
(status budget_unknown); the BUY call itself is never touched.
Remainder floor (BuyWindowSplit 1a): a budget-cut size (budget_partial) under
BUDGET_PARTIAL_MIN_FRACTION of its F-255 size is not offered -- status
budget_exhausted with `exhausted_by` "remainder_floor" -- and spends nothing, so
the room passes to the next candidate. Inclusive; never applied to a full size,
a one-share F-255 size or a locked (emailed) allocation.

Candidate dict (input to `allocate`):
    {"ticker": str, "composite": float|None, "momentum": float|None,
     "is_etf": bool, "price": float,
     "sizing": dict as produced by daily_briefing._position_size_for_render}
A sizing with no "shares" key (ceiling/capital/stop infeasible,
portfolio_unknown, or `{}`) is a no-size marker: passed through, consumes
nothing.
Allocation (emailed size, locked): {ticker: {"shares": n, "dollars": $}}.
An allocation dict may carry `released_at` (BuyWindowSplit 1b: truthy = the owner
tapped "Not buying today"): a released allocation consumes no room and its ticker
gets no size today (status budget_exhausted, `exhausted_by` "released").
Logged buys: {ticker: dollars} from `buys_on_et_day`.
Leverage room (LeverageLimits B-core): an ok basis from `effective_capital.reconciled_basis`
carries `leverage_room` (`LEVERAGE_LIMIT_X` x basis - gross, `leverage_limits.apply`);
`allocate` sizes each candidate from the SMALLER of that and the day budget's `left`.
The day budget is a FLOW (a logged buy is charged through `used_logged`); the leverage
room is a STOCK (a logged buy is already in the gross, so it is never subtracted again;
only emailed-unlogged allocations and the caller's `committed` are).
Frozen broker cash (LeverageLimits C5-1, `docs/plans/c5-frozen-cash.md`): `budget_basis` takes two
optional floors from `effective_capital` (`age_from`, `gap_floor`; the cash row's own SnapTrade
stamp, `cash_as_of.decide`). `age_from` ages the figure from the stamp, not the save time;
`gap_floor` makes a BUY filled between the stamp and the save time lower the basis once (at its
trade price) and never adds a SELL back. With both None every output is the pre-C5 one.
"""
from __future__ import annotations

import math

import pandas as pd

from stock_analyzer.constants import (
    ACCOUNT_CASH_STALE_DAYS,
    BUDGET_PARTIAL_MIN_FRACTION,
    DAILY_NEW_POSITION_BUDGET_PCT,
)
from stock_analyzer import cap_room, cash_as_of as _cash_as_of, leverage_limits, sync_timing
from stock_analyzer.sold_today import _et_trade_dates

# Stamped on every budget-processed sizing (version 4 = adds the daily budget;
# daily_briefing.SIZING_FORMULA_VERSION is bumped to match by the wiring chunk).
# Version 5 (S-D, 2026-10-19): the F-255 caps bind on the whole position after an
# add, so a stored add's rec_shares changed meaning. Kept equal to
# daily_briefing.SIZING_FORMULA_VERSION (pinned by a test).
# Version 6 (U7 C3): the F-306 budget basis is the LOWER of the journal figure and
# Robinhood's positions snapshot (broker_frame), so budget_allocations.basis_dollars
# and a stored rec_shares can be lower than the journal alone gives.
# Version 7 (BuyWindowSplit 1a, 2026-12-03): a budget-cut size under BUDGET_PARTIAL_MIN_FRACTION
# of its F-255 size is no size, and its room passes to the next candidate, so a stored
# rec_shares can be None where v6 stored a sliver and a later name can be larger.
# Version 8 (LeverageLimits B-core): every size also fits under LEVERAGE_LIMIT_X x basis - gross;
# a stored rec_shares can be smaller or None where v7 sized it.
# Version 9 (LeverageLimits C5): a broker cash row whose own SnapTrade refresh stamp is more than
# SNAPTRADE_HOLDINGS_REFRESH_STALE_HOURS before its save ages from the stamp, lowers a journal basis by
# the BUYs since it and raises the broker leverage gross by those Robinhood's positions are short of;
# a broker row with no stamp withholds every size.
# Version 10 (LeverageLimits C4): the leverage room uses LEVERAGE_LIMIT_DRAWDOWN_X in the drawdown tier;
# a stored rec_shares can be smaller or None where v9 sized it.
# Version 11 (ClusterWeightUncapped C5b, 2026-12-24): every size also fits under the post-trade sector and
# group rooms (`cap_room`: SECTOR_CEILING / GROUP_CEILING), so a stored rec_shares can be smaller or None where
# v10 sized it; the allocation row carries the sector / group stamps and this version.
# Version 12 (BuyWindowSplit Part 2 C3b-4, 2026-12-26): an emailed Watchlist name is a budget candidate charged to its own
# card's buckets, so a Grow Today pick's room cut can change; cron rows stamped 12 carry no cron sizing change.
# Version 13 (BuyWindowSplit Part 2 C3b-8a, 2026-12-26): Home links Watchlist lane and emailed-allocation names into
# the group room (`lane_room_links`), so a Grow Today pick's group room cut, and a lane size, can change; cron rows
# stamped 13 carry no cron sizing change.
# Version 14 (BuyWindowSplit Part 2 C3b-8b, 2026-12-26): the scan and intraday emails link the emailed Watchlist entries and
# every unreleased allocation into the group room, and Grow Today links a priceless pick, so an emailed size can be smaller or
# None where v13 sized it.
BUDGET_SIZING_VERSION = 14

SIZED = "sized"
BUDGET_PARTIAL = "budget_partial"
BUDGET_RESERVED = "budget_reserved"
BUDGET_EXHAUSTED = "budget_exhausted"
BUDGET_UNKNOWN = "budget_unknown"
# `exhausted_by` value on a budget_exhausted entry the remainder floor cut (1a).
EXHAUSTED_BY_FLOOR = "remainder_floor"
# `exhausted_by` value on a budget_exhausted entry the owner released (1b).
EXHAUSTED_BY_RELEASED = "released"
# `exhausted_by` values on a budget_exhausted entry the LEVERAGE room left no size for: under one
# share (`leverage_room`), or a sliver under BUDGET_PARTIAL_MIN_FRACTION of its F-255 size
# (`leverage_floor`, spends nothing). `cut_by` "leverage" marks a budget_partial the room cut.
EXHAUSTED_BY_LEVERAGE = "leverage_room"
EXHAUSTED_BY_LEVERAGE_FLOOR = "leverage_floor"
CUT_BY_LEVERAGE = "leverage"
# The post-trade sector / group rooms (ClusterWeightUncapped C5a, `cap_room`): `cut_by` "group" /
# "sector" marks a budget_partial the room cut; `exhausted_by` "group_room" / "sector_room" = the room
# buys under one share, "group_floor" / "sector_floor" = a sliver under BUDGET_PARTIAL_MIN_FRACTION of its
# F-255 size (spends nothing). Live since C5b (the callers pass `rooms=`). `budget_view._plan` passes `rooms=`
# too (C5c): every app.py caller of `_budget_downstream_plan` passes `port_df` (None when the book frame is
# stale = every size withheld); `cap_room.NOT_WIRED` is only the default of the pure functions.
CUT_BY_GROUP = "group"
CUT_BY_SECTOR = "sector"
EXHAUSTED_BY_GROUP = "group_room"
EXHAUSTED_BY_GROUP_FLOOR = "group_floor"
EXHAUSTED_BY_SECTOR = "sector_room"
EXHAUSTED_BY_SECTOR_FLOOR = "sector_floor"
ROOM_CUT_BY = (CUT_BY_GROUP, CUT_BY_SECTOR)
ROOM_EXHAUSTED_BY = (EXHAUSTED_BY_GROUP, EXHAUSTED_BY_GROUP_FLOOR,
                     EXHAUSTED_BY_SECTOR, EXHAUSTED_BY_SECTOR_FLOOR)
# Which room binds a tie: the first wins, from the most account-level room to the least (a wording
# choice only: the size is the smallest room's whichever is named).
_ROOM_TIE_ORDER = ("leverage", "group", "sector", "day")
PASSTHROUGH = "passthrough"

CALLED_REASON = "net capital is at or below zero"
_TRADE_COLS = ("traded_at", "action", "ticker", "shares", "price")


def _num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _trade_rows(trades_df, keep, cut=None, floor=None):
    """[(ticker, action, dollars, utc_ts, code, shares)] for BUY/SELL rows where
    `keep(et_date, utc_ts, code)` is true. None when the log can't be read or a
    kept row can't be valued (rows that are not kept never poison the result).

    `cut` (a tz-aware instant, or None): when given, `code` is the row's
    `sync_timing.row_codes` verdict against it (`sync_timing.AFTER` / `UNKNOWN` /
    `BEFORE`); an unreadable sync time reads as an unreadable log (None).
    With a `floor` as well, `code` is `sync_timing.gap_codes(floor, cut)`: the same
    verdicts plus `sync_timing.GAP` (in the journal, possibly not in a broker copy
    taken at `floor` and saved at `cut`). Without a `cut`, `code` is None."""
    if trades_df is None:
        return None
    if getattr(trades_df, "empty", True):
        return []
    if any(c not in trades_df.columns for c in _TRADE_COLS):
        return None
    try:
        traded_at, dates = _et_trade_dates(trades_df)
        codes = None
        if cut is not None:
            codes = (sync_timing.gap_codes(trades_df, floor, cut) if floor is not None
                     else sync_timing.row_codes(trades_df, cut))
            if codes is None:
                return None
        actions = trades_df["action"].astype(str).str.upper()
        out = []
        for i in range(len(trades_df)):
            act = actions.iloc[i]
            if act not in ("BUY", "SELL"):
                continue
            ts = traded_at.iloc[i]
            if pd.isna(ts):
                return None  # a BUY/SELL whose date is unknowable
            code = None if codes is None else int(codes[i])
            if not keep(dates.iloc[i], ts, code):
                continue
            tk = trades_df["ticker"].iloc[i]
            sh = _num(trades_df["shares"].iloc[i])
            px = _num(trades_df["price"].iloc[i])
            if sh is None or px is None or sh < 0 or px <= 0 or pd.isna(tk) \
                    or not str(tk).strip():
                return None  # kept but can't be valued
            out.append((str(tk).strip().upper(), act, sh * px, ts, code, sh))
        return out
    except Exception:
        return None


def buys_on_et_day(trades_df, day) -> "dict[str, float] | None":
    """{ticker: dollars bought on ET `day`} (adds included); None = can't read."""
    rows = _trade_rows(trades_df, lambda d, ts, c: d == day)
    if rows is None:
        return None
    out: dict[str, float] = {}
    for tk, act, usd, _, _c, _sh in rows:
        if act == "BUY":
            out[tk] = out.get(tk, 0.0) + usd
    return out


def trades_after_split(trades_df, day, after_ts, *, skip_tickers=()) -> "dict | None":
    """Every BUY/SELL logged after `after_ts`, split by how sure we are
    (RecTime C3, `docs/plans/fill-time-typed.md`); None = can't read.

    `sync_timing.after_sync` decides per row: CERTAIN (the cash record can't
    contain it) or UNKNOWN (a blank-time or 16:00-anchor row on the cash
    record's own day: the record may already include it). A row certainly at or
    before the record is in neither. Returns
    {"buy", "sell"}                 $ of the CERTAIN-after BUYs / SELLs,
    {"sell_by_ticker"}              {TICKER: $} of the CERTAIN-after SELLs (sums to "sell"),
    {"unknown_buy", "unknown_sell"} $ of the UNKNOWN BUYs / SELLs,
    {"unknown_tickers"}             sorted tickers of the UNKNOWN rows,
    {"buy_shares_by_ticker"}        {TICKER: shares} of the CERTAIN + UNKNOWN BUYs (C5-2b: the
                                    gap-buy cap in `effective_capital.broker_post_sync` leaves
                                    these out of a frame row's shortfall).
    Same unreadable rules as before: a BUY/SELL with no readable time, or a
    certain / unknown row that can't be valued, makes the whole answer None.
    `skip_tickers`: rows of these (upper-case) tickers are dropped after the log is read
    (`effective_capital.broker_post_sync`); the default changes nothing."""
    try:
        cut = pd.to_datetime(after_ts, utc=True)
    except Exception:
        return None
    if pd.isna(cut):
        return None
    rows = _trade_rows(
        trades_df, lambda d, ts, c: c in (sync_timing.AFTER, sync_timing.UNKNOWN), cut)
    if rows is None:
        return None
    skip = {str(t).strip().upper() for t in (skip_tickers or ())}
    if skip:
        rows = [r for r in rows if r[0] not in skip]
    buy = sell = u_buy = u_sell = 0.0
    u_tickers: set = set()
    sell_by_tk: dict = {}
    buy_sh: dict = {}
    for tk, act, usd, _, code, sh in rows:
        if act == "BUY":
            buy_sh[tk] = buy_sh.get(tk, 0.0) + sh
        if code == sync_timing.AFTER:
            if act == "BUY":
                buy += usd
            else:
                sell += usd
                sell_by_tk[tk] = sell_by_tk.get(tk, 0.0) + usd
        else:
            u_tickers.add(tk)
            if act == "BUY":
                u_buy += usd
            else:
                u_sell += usd
    return {"buy": buy, "sell": sell, "unknown_buy": u_buy,
            "unknown_sell": u_sell, "unknown_tickers": sorted(u_tickers),
            "sell_by_ticker": sell_by_tk, "buy_shares_by_ticker": buy_sh}


def trades_after(trades_df, day, after_ts) -> "tuple[float, float] | None":
    """(buy $, sell $) of every BUY/SELL CERTAINLY logged after `after_ts`,
    whatever its date (a cash record is trusted for days, so an earlier-dated
    post-cash trade must still be corrected); None = can't read. `day` is
    accepted for signature symmetry and does not filter. A trade exactly AT
    `after_ts` is not after it (the cash record already reflects it). Rows that
    may or may not be in the cash record are NOT here: see `trades_after_split`."""
    ta = trades_after_split(trades_df, day, after_ts)
    return None if ta is None else (ta["buy"], ta["sell"])


def trades_in_gap(trades_df, floor, cut, *, skip_tickers=()) -> "dict | None":
    """Every BUY/SELL in the GAP between a broker copy taken at `floor` and saved at
    `cut` (`sync_timing.gap_codes`: certainly before the save, not certainly at or
    before the copy); None = can't read (the log, a kept row's value, or an
    unreadable `floor` / `cut`, the same rules as `trades_after_split`). Returns
    {"buy", "sell"}                 $ of the BUYs / SELLs at the TRADE price,
    {"buy_shares_by_ticker"}        {TICKER: shares} of the BUYs,
    {"tickers"}                     sorted tickers of every gap row.
    A row is in the gap set, the post-`cut` set (`trades_after_split`) or neither,
    never two. `skip_tickers` drops those (upper-case) tickers after the log is read
    (`effective_capital.broker_post_sync`)."""
    try:
        f = pd.to_datetime(floor, utc=True)
        c = pd.to_datetime(cut, utc=True)
    except Exception:
        return None
    if pd.isna(f) or pd.isna(c):
        return None
    rows = _trade_rows(trades_df, lambda d, ts, code: code == sync_timing.GAP, c, f)
    if rows is None:
        return None
    skip = {str(t).strip().upper() for t in (skip_tickers or ())}
    buy = sell = 0.0
    shares: dict = {}
    tickers: set = set()
    for tk, act, usd, _, _code, sh in rows:
        if tk in skip:
            continue
        tickers.add(tk)
        if act == "BUY":
            buy += usd
            shares[tk] = shares.get(tk, 0.0) + sh
        else:
            sell += usd
    return {"buy": buy, "sell": sell, "buy_shares_by_ticker": shares,
            "tickers": sorted(tickers)}


def unknown_basis(reason) -> dict:
    """A budget basis that withholds every size, with `reason`: the shape
    `budget_basis` returns for state "unknown"."""
    return {"state": "unknown", "basis": None, "reason": reason, "lag_adjustment": 0.0,
            "lag_uncertain": 0.0, "lag_uncertain_tickers": []}


def _iso(ts) -> "str | None":
    try:
        t = pd.to_datetime(ts, utc=True)
        return None if pd.isna(t) else t.isoformat()
    except Exception:
        return None


def budget_basis(gross_book, net_capital, basis_state, cash_balance,
                 cash_as_of, trades_df, day, now, *, age_from=None,
                 gap_floor=None) -> dict:
    """Net-capital basis for the budget, lag-corrected for trades logged after
    the cash record (holdings update on trade log; cash only at broker sync).

    basis_state is margin.resolve_net_capital's second return value
    ("levered"|"unlevered"|"stale"|"called"), passed as a plain string.
    Returns {"state": "ok"|"unknown"|"called", "basis", "reason", "lag_adjustment",
    "lag_uncertain", "lag_uncertain_tickers"}.

    RecTime C3 (owner Q2, 2026-11-13): a trade CERTAINLY after the cash record
    (`sync_timing.after_sync`) has its BUY subtracted and its SELL added, as
    before. A trade that may already be IN the cash record (a blank-time hand log
    or a 16:00-anchor row on the record's own day) has its BUY still subtracted
    and its SELL NOT added: the basis can only come out lower, never higher
    (tightening-only). `lag_adjustment` is that tightened figure.

    `lag_uncertain` is the most the basis may be too LOW because of those rows:
    the unknown SELL proceeds not added plus the unknown BUY cost subtracted
    (either may already be in the cash figure), both counted gross, always >= 0;
    `lag_uncertain_tickers` names them. 0.0 / [] when no row is unknown, and on
    every state that carries no lag ("unknown", "stale", "called" by margin).
    An unreadable trade log (or a BUY/SELL with no readable time) still gives
    state "unknown": nothing is guessed.

    Frozen broker cash (LeverageLimits C5-1, `docs/plans/c5-frozen-cash.md`), both
    keyword-only and None by default (then every key and value is the pre-C5 one):
    `age_from` (the cash row's own SnapTrade stamp) ages the figure from that
    stamp, past `ACCOUNT_CASH_STALE_DAYS` the state is "unknown" (the existing
    `cash_as_of` age check still comes first). `gap_floor` (the same stamp, passed only
    when Robinhood's positions can't bound the basis): a BUY in the GAP between
    the stamp and `cash_as_of` (`trades_in_gap`) is subtracted ONCE at its trade
    price (`gap_adjustment`, negative); a gap SELL is NEVER added (it only counts in
    `gap_uncertain`, like an unknown-time SELL). Gap rows never enter the lag
    fields (the gap is before `cash_as_of`, the lag after it). Either floor adds
    `cash_floor`, `gap_applied`, `gap_adjustment`, `gap_uncertain`, `gap_tickers`.
    """
    floored = age_from is not None or gap_floor is not None
    floor_iso = _iso(age_from if age_from is not None else gap_floor) if floored else None

    def _res(state, basis=None, reason=None, lag=0.0, unc=0.0, unc_tk=(),
             gap=0.0, gap_unc=0.0, gap_tk=(), gap_buy_tk=(), floor_stale=False):
        out = {"state": state, "basis": basis, "reason": reason,
               "lag_adjustment": lag, "lag_uncertain": unc,
               "lag_uncertain_tickers": list(unc_tk)}
        if floored:
            out.update({"cash_floor": floor_iso, "gap_applied": gap_floor is not None,
                        "gap_adjustment": gap, "gap_uncertain": gap_unc,
                        "gap_tickers": list(gap_tk), "gap_buy_tickers": list(gap_buy_tk)})
            if floor_stale:                      # the floor itself is past the staleness limit
                out["cash_floor_stale"] = True
        return out

    if basis_state == "called":
        return _res("called", _num(net_capital), reason=CALLED_REASON)
    if basis_state == "stale":
        return _res("unknown", reason="the cash record is out of date")
    if basis_state not in ("levered", "unlevered"):
        return _res("unknown", reason="net capital couldn't be determined")
    cash = _num(cash_balance)
    if cash is None or cash_as_of is None:
        return _res("unknown", reason="no cash record")
    try:
        age = (pd.to_datetime(now, utc=True) - pd.to_datetime(cash_as_of, utc=True)).days
    except Exception:
        return _res("unknown", reason="the cash record's date is unreadable")
    if pd.isna(age) or age > ACCOUNT_CASH_STALE_DAYS:
        return _res("unknown", reason="the cash record is out of date")
    if age_from is not None:
        # The figure is SnapTrade's copy from `age_from`: age it from there.
        try:
            floor_age = (pd.to_datetime(now, utc=True) - pd.to_datetime(age_from, utc=True)).days
        except Exception:
            return _res("unknown", reason=_cash_as_of.DATE_UNREADABLE_REASON, floor_stale=True)
        if pd.isna(floor_age):
            return _res("unknown", reason=_cash_as_of.DATE_UNREADABLE_REASON, floor_stale=True)
        if floor_age > ACCOUNT_CASH_STALE_DAYS:
            return _res("unknown", reason=_cash_as_of.stale_reason(age_from), floor_stale=True)
    if basis_state == "levered":
        base = _num(net_capital)
    else:
        gb = _num(gross_book)
        base = None if gb is None or gb <= 0 else gb + cash
    if base is None:
        return _res("unknown", reason="net capital couldn't be determined")
    ta = trades_after_split(trades_df, day, cash_as_of)
    if ta is None:
        return _res("unknown", reason="the trade log couldn't be read")
    # Certain rows both ways; unknown BUYs subtracted, unknown SELLs NOT added.
    lag = ta["sell"] - ta["buy"] - ta["unknown_buy"]
    unc = ta["unknown_buy"] + ta["unknown_sell"]
    basis = base + lag
    gap_adj = gap_unc = 0.0
    gap_tk: list = []
    gap_buy_tk: list = []
    if gap_floor is not None:
        g = trades_in_gap(trades_df, gap_floor, cash_as_of)
        if g is None:
            return _res("unknown", reason="the trade log couldn't be read")
        # A gap BUY comes off once; a gap SELL is NEVER added (tightening-only).
        gap_adj = -g["buy"]
        gap_unc = g["buy"] + g["sell"]
        gap_tk = g["tickers"]
        gap_buy_tk = sorted(g["buy_shares_by_ticker"])   # the clause names the BUYs it took off
        basis = basis + gap_adj
    if basis <= 0:
        return _res("called", basis, reason=CALLED_REASON, lag=lag, unc=unc,
                    unc_tk=ta["unknown_tickers"], gap=gap_adj, gap_unc=gap_unc,
                    gap_tk=gap_tk, gap_buy_tk=gap_buy_tk)
    return _res("ok", basis, lag=lag, unc=unc, unc_tk=ta["unknown_tickers"],
                gap=gap_adj, gap_unc=gap_unc, gap_tk=gap_tk, gap_buy_tk=gap_buy_tk)


def candidate_sort_key(c) -> tuple:
    """(tier, is_etf, -composite, -momentum, ticker); a missing composite/momentum
    sorts last within its group. Deterministic, so cron and app agree.

    `tier` (BuyWindowSplit Part 2 C3a-2, Q-C) is the candidate's own `tier` field, default 0 when
    absent or unreadable: a Watchlist lane card is -1 (a name holding an emailed size, ahead of
    Grow Today's candidates) or 1 (Still Ready, after them). It leads the key so a lower tier sorts
    first whatever the ETF flag, and an ETF is still last WITHIN its tier. A candidate set where
    none carries a tier has the same constant first element everywhere, so its order is exactly
    what the key gave before the field existed."""
    c = c if isinstance(c, dict) else {}

    def _neg(v):
        n = _num(v)
        return float("inf") if n is None else -n

    tier = _num(c.get("tier"))
    return (0 if tier is None else tier,
            bool(c.get("is_etf")), _neg(c.get("composite")),
            _neg(c.get("momentum")), str(c.get("ticker") or "").upper())


def _is_marker(sizing) -> bool:
    return not isinstance(sizing, dict) or "shares" not in sizing


def room_kind_of(exhausted_by=None, cut_by=None) -> "str | None":
    """"group" / "sector" for an entry (or plan result) a post-trade room cut or held, else None."""
    if exhausted_by in (EXHAUSTED_BY_GROUP, EXHAUSTED_BY_GROUP_FLOOR) or cut_by == CUT_BY_GROUP:
        return cap_room.KIND_GROUP
    if exhausted_by in (EXHAUSTED_BY_SECTOR, EXHAUSTED_BY_SECTOR_FLOOR) or cut_by == CUT_BY_SECTOR:
        return cap_room.KIND_SECTOR
    return None


def _shares_in(f255_sh, price, room) -> int:
    """Whole shares a `room` of dollars buys, never above the F-255 size."""
    return min(int(f255_sh), int(math.floor(room / price + 1e-9)))


def allocate(basis_result, logged, allocations, candidates, *, committed=0.0,
             rooms=cap_room.NOT_WIRED) -> dict:
    """Size `candidates` against what is left of today's budget AND the room under the
    leverage limit (the smaller binds; a tie names leverage). See module docstring for
    input shapes. `committed` (default 0.0, a finite number >= 0 or the state is unknown)
    is dollars already sized this run but in neither `logged` nor `allocations` (the cron's
    pass 2 charges pass 1's size here); it reduces the leverage room only, because the day
    budget sees it through `logged`. An ok `basis_result` must carry `leverage_room` (it
    came through `effective_capital.reconciled_basis`) or the state is unknown. Returns
    {"state", "budget", "used_logged", "used_allocated", "used_list", "left",
     "leverage_room", "leverage_left", "pct_used", "per_ticker": {ticker: {"status",
     "shares", "dollars", "uncapped_shares", "reason"}}}; `left` stays the DAY budget's.
    `rooms` (ClusterWeightUncapped C5a, `cap_room`): `cap_room.NOT_WIRED` (the default) = no sector /
    group rooms, every result as before. A dict {"frame": `cap_room.frame_of`, "meta": {TICKER:
    `cap_room.meta_of`} for every name this run decided, "extra_committed": {TICKER: dollars} or
    None} adds two rooms to the loop: what the candidate's sector and its group (merged with every
    group today's other buys joined) can still take before SECTOR_CEILING / GROUP_CEILING, in the
    day-budget order (`_ROOM_TIE_ORDER`); the size is the smallest room's. A candidate whose sector
    or group can't be read is budget_unknown (its reason names which); `rooms=None`, or a frame that
    isn't ok, makes the state unknown. A reserved (emailed) size is charged once and never re-sized;
    a released one is charged nothing. The remainder floor applies to a room cut too (a floored cut
    spends nothing). Room fields on an entry: `room_label`, `room_cap`, `room_at_cap`, `room_worst`
    (a worst-case charge on an unreadable emailed allocation did the cutting), `room_used`
    (without today's charges the room would have bought a share), `room_merged` (at the cap only through a name
    bought today), `room_holders`.
    `state`: "ok" | "unknown" | "called". A "called" state names its cause in
    `called_by` ("leverage" = at or above `LEVERAGE_LIMIT_X`, `leverage_limits`; None = net
    capital at or below zero); each per_ticker entry of a called state copies it.
    An allocation carrying a truthy `released_at` (the owner's "Not buying today")
    consumes nothing, and a candidate with one is budget_exhausted with
    `exhausted_by` "released" (+ `released_at`); only the ok state reads it.
    """
    # One candidate per ticker, deterministically: the smaller F-255 size wins
    # (a no-size marker beats any size), then the sort key -- input order never matters.
    _best: dict = {}
    for c in (candidates or []):
        if not isinstance(c, dict):
            continue
        sz = c.get("sizing")
        rank = (-1 if _is_marker(sz) else int(sz["shares"]), candidate_sort_key(c))
        t = str(c.get("ticker") or "").upper()
        if t not in _best or rank < _best[t][0]:
            _best[t] = (rank, c)
    cands = sorted((v[1] for v in _best.values()), key=candidate_sort_key)
    br = basis_result if isinstance(basis_result, dict) else {}
    state = br.get("state")
    reason = br.get("reason")
    if state not in ("ok", "called"):
        state = "unknown"
    elif state == "ok" and logged is None:
        state, reason = "unknown", "the trade log couldn't be read"
    elif state == "ok" and allocations is None:
        state, reason = "unknown", "today's emailed sizes couldn't be read"
    elif state == "ok" and not (_num(br.get("basis")) and _num(br.get("basis")) > 0):
        state, reason = "unknown", "net capital couldn't be determined"
    elif state == "ok" and not (_num(committed) is not None and _num(committed) >= 0):
        state, reason = "unknown", "a required input was unavailable"
    elif state == "ok" and _num(br.get("leverage_room")) is None:
        # fails closed: a basis that never passed `reconciled_basis` sizes nothing
        state, reason = "unknown", leverage_limits.UNMEASURED_REASON
    elif state == "ok" and any(
            not isinstance(v, dict) or not (_num(v.get("dollars")) or 0) > 0
            for v in allocations.values()):
        state, reason = "unknown", "an emailed size couldn't be read"
    ledger = None
    room_meta: dict = {}
    if state == "ok" and rooms is not cap_room.NOT_WIRED:
        # fails closed: rooms that were asked for but can't be built size nothing
        rel0 = {str(k).upper() for k, v in allocations.items()
                if isinstance(v, dict) and v.get("released_at")}
        eff = cap_room.with_candidate_meta(
            rooms, [c for c in cands if not _is_marker(c.get("sizing"))])
        ledger = cap_room.build_ledger(eff, logged, allocations, rel0)
        if ledger is None:
            state, reason = "unknown", cap_room.UNMEASURED_REASON
        else:
            room_meta = eff["meta"]
    if state == "unknown" and not reason:
        reason = "a required input was unavailable"

    per: dict = {}

    def _entry(status, shares=None, dollars=None, uncapped=None, why=None,
               called_by=None):
        out = {"status": status, "shares": shares, "dollars": dollars,
               "uncapped_shares": uncapped, "reason": why}
        if called_by is not None:
            out["called_by"] = called_by
        return out

    called_by = br.get("called_by") if state == "called" else None

    if state != "ok":
        for c in cands:
            tk = str(c.get("ticker") or "").upper()
            if tk in per:
                continue
            if _is_marker(c.get("sizing")):
                per[tk] = _entry(PASSTHROUGH)
            elif state == "called":
                per[tk] = _entry(BUDGET_EXHAUSTED, why=reason or CALLED_REASON,
                                 called_by=called_by)
                if br.get("leverage_max") is not None:
                    per[tk]["leverage_max"] = br.get("leverage_max")
            else:
                per[tk] = _entry(BUDGET_UNKNOWN, why=reason)
        out = {"state": state, "budget": 0.0 if state == "called" else None,
               "used_logged": 0.0, "used_allocated": 0.0, "used_list": 0.0,
               "left": 0.0 if state == "called" else None, "pct_used": None,
               "leverage_left": 0.0 if state == "called" else None,
               "reason": reason, "per_ticker": per}
        if called_by is not None:
            out["called_by"] = called_by
        return out

    basis = float(br["basis"])
    budget = basis * DAILY_NEW_POSITION_BUDGET_PCT / 100.0
    logged_n = {str(k).upper(): v for k, v in logged.items() if _num(v)}
    used_logged = sum(float(v) for v in logged_n.values())
    alloc_n = {str(k).upper(): v for k, v in allocations.items()
               if isinstance(v, dict)}
    # BuyWindowSplit 1b: a released allocation consumes nothing.
    released = {k for k, v in alloc_n.items() if v.get("released_at")}
    # A logged buy replaces its allocation -- never double-counted.
    used_alloc = sum(max(0.0, _num(v.get("dollars")) or 0.0)
                     for k, v in alloc_n.items()
                     if k not in logged_n and k not in released)
    left = max(0.0, budget - used_logged - used_alloc)
    # The leverage room is a STOCK: a logged buy is already in the gross (never subtracted
    # here); `used_alloc` is the set the day budget charges (unlogged, unreleased allocations
    # plus `plan_downstream`'s pseudo-allocations); `committed` is the caller's flow side.
    lev_room = float(br["leverage_room"])
    lim = br.get("leverage_max")
    lev_left = max(0.0, lev_room - used_alloc - float(committed))
    used_list = 0.0

    for c in cands:
        tk = str(c.get("ticker") or "").upper()
        if tk in per:
            continue
        sz = c.get("sizing")
        if _is_marker(sz):
            per[tk] = _entry(PASSTHROUGH)
            continue
        if tk in released:
            # The owner marked this "Not buying today": no size on any surface
            # (released is not "size it again"), and it spends nothing.
            per[tk] = _entry(BUDGET_EXHAUSTED)
            per[tk]["exhausted_by"] = EXHAUSTED_BY_RELEASED
            per[tk]["released_at"] = alloc_n[tk].get("released_at")
            continue
        f255_sh = int(sz["shares"])
        price = _num(c.get("price"))
        if price is None or price <= 0:
            per[tk] = _entry(BUDGET_UNKNOWN, why="no usable price")
            continue
        if tk in alloc_n and tk not in logged_n:
            a = alloc_n[tk]
            a_sh = _num(a.get("shares"))
            if a_sh is None:
                a_usd = _num(a.get("dollars")) or 0.0
                a_sh = math.floor(a_usd / price + 1e-9)
            sh = int(min(a_sh, f255_sh))
            if sh < 1:
                per[tk] = _entry(BUDGET_EXHAUSTED)
            else:
                per[tk] = _entry(BUDGET_RESERVED, sh, round(sh * price, 2), f255_sh)
            continue
        f255_usd = f255_sh * price  # ONE dollar figure for check and charge
        room_ct = {}                 # the post-trade rooms that apply here: {"group"|"sector": room}
        meta = None
        if ledger is not None:
            meta = room_meta.get(tk)
            if not isinstance(meta, dict):        # unreachable: every candidate has meta
                meta = {"sector": cap_room.UNKNOWN, "group": cap_room.UNKNOWN}
            if meta.get("sector") is cap_room.UNKNOWN:
                per[tk] = _entry(BUDGET_UNKNOWN, why=cap_room.unknown_reason(cap_room.KIND_SECTOR))
                continue
            if meta.get("group") is cap_room.UNKNOWN:
                per[tk] = _entry(BUDGET_UNKNOWN, why=cap_room.unknown_reason(cap_room.KIND_GROUP))
                continue
            room_ct = {k: v for k, v in ledger.room_for(tk, meta).items() if v is not None}
        room_set = {"leverage": lev_left, "day": left,
                    **{k: v["dollars"] for k, v in room_ct.items()}}
        room = min(room_set.values())
        # Which room binds (a tie names the first of _ROOM_TIE_ORDER: leverage, group, sector, day).
        binding = min((k for k in _ROOM_TIE_ORDER if k in room_set),
                      key=lambda k: (room_set[k], _ROOM_TIE_ORDER.index(k)))
        if f255_usd <= room + 1e-9:
            sh = f255_sh
        else:
            # min() is a free safeguard: floor(room/price) < f255_sh here.
            sh = min(f255_sh, int(math.floor(room / price + 1e-9)))
        room_hit = binding in room_ct       # a post-trade room (not leverage / day) binds
        room_fields: dict = {}
        if room_hit and (sh < f255_sh or sh < 1):
            info = room_ct[binding]
            # worst: a worst-case charge on an UNREADABLE emailed allocation did the cutting, i.e.
            # without it the same room would have given a bigger size. Only the BINDING room's
            # worst-case charge is backed out (the other rooms are taken as they are).
            others = [v for k, v in room_set.items() if k != binding]
            alt = _shares_in(f255_sh, price, min(others + [info["dollars_ex_unknown"]]))
            room_fields = {"room_label": info["label"], "room_cap": info["cap"],
                           "room_at_cap": info["at_cap"],
                           # a group at the cap only because it merged through a name bought today
                           "room_merged": bool(info.get("at_cap_merged")),
                           "room_worst": bool(info["unknown"] > 0 and alt > sh),
                           # today's buys used the room only when, WITHOUT today's charges, it would
                           # have bought at least one share (the holdings alone leave less = "under
                           # one share", not "today's other buys use it")
                           "room_used": _shares_in(f255_sh, price,
                                                   info.get("dollars_ex_today", 0.0)) >= 1,
                           "room_holders": info["holders"]}
        if sh < 1:
            per[tk] = _entry(BUDGET_EXHAUSTED)
            if binding == "leverage":
                per[tk].update(exhausted_by=EXHAUSTED_BY_LEVERAGE, leverage_max=lim)
            elif room_hit:
                per[tk].update(exhausted_by=(EXHAUSTED_BY_GROUP if binding == "group"
                                             else EXHAUSTED_BY_SECTOR), **room_fields)
            continue
        if sh < f255_sh and sh + 1e-9 < BUDGET_PARTIAL_MIN_FRACTION * f255_sh:
            # Remainder floor (BuyWindowSplit 1a): too small a sliver to offer.
            # Spends nothing, so the room stays in `left` for the next candidate.
            per[tk] = _entry(BUDGET_EXHAUSTED, uncapped=f255_sh)
            per[tk]["exhausted_by"] = (
                EXHAUSTED_BY_LEVERAGE_FLOOR if binding == "leverage" else
                EXHAUSTED_BY_GROUP_FLOOR if binding == "group" else
                EXHAUSTED_BY_SECTOR_FLOOR if binding == "sector" else EXHAUSTED_BY_FLOOR)
            per[tk]["floor_shares"] = sh
            if binding == "leverage":
                per[tk]["leverage_max"] = lim
            elif room_hit:
                per[tk].update(room_fields)
            continue
        spent = sh * price
        left = max(0.0, left - spent)
        lev_left = max(0.0, lev_left - spent)
        used_list += spent
        if ledger is not None:
            ledger.spend(tk, spent, meta)
        per[tk] = _entry(SIZED if sh == f255_sh else BUDGET_PARTIAL,
                         sh, round(spent, 2), f255_sh)
        if sh < f255_sh and binding == "leverage":
            per[tk].update(cut_by=CUT_BY_LEVERAGE, leverage_max=lim)
        elif sh < f255_sh and room_hit:
            per[tk].update(cut_by=(CUT_BY_GROUP if binding == "group" else CUT_BY_SECTOR),
                           **room_fields)

    pct_used = (used_logged + used_alloc + used_list) / basis * 100.0
    out = {"state": "ok", "budget": budget, "used_logged": used_logged,
           "used_allocated": used_alloc, "used_list": used_list, "left": left,
           "leverage_room": lev_room, "leverage_left": lev_left,
           "pct_used": pct_used, "per_ticker": per,
           "over_budget": used_logged + used_alloc > budget + 1e-9}
    if ledger is not None:
        out["rooms"] = ledger.summary()
    return out


_SIZE_KEYS = ("shares", "total_cost", "port_pct", "risk_budget", "ceiling_capped",
              "uncapped_shares", "capital_capped", "capital_pct",
              # S-D room fields describe the sized add; no size -> no claim.
              "post_portfolio_pct", "post_capital_pct", "room_capped",
              "room_binding", "existing_value", "net_capital")


def apply_to_sizing(sizing, entry) -> dict:
    """New sizing dict reflecting an `allocate` per_ticker entry (input never
    mutated). Existing no-size marker convention: exhausted/unknown carry NO
    `shares` key; partial carries budget_capped + budget_uncapped_shares
    (mirroring ceiling_capped). A budget_exhausted entry held by the leverage limit
    (`called_by` "leverage", or `exhausted_by` "leverage_room" / "leverage_floor") also
    carries `budget_leverage_held`, `budget_leverage_by` ("limit" / "room" / "floor"),
    `budget_leverage_max` and the entry's reason as `budget_reason` (the floor kind also
    `budget_floor_shares` / `budget_full_shares`), so every wording site can say leverage;
    `budget_exhausted` stays set so no consumer re-branches. A partial the leverage room
    cut (`cut_by` "leverage") also carries `budget_leverage_capped` and `budget_leverage_max`.
    A budget_exhausted entry cut by the remainder floor (`exhausted_by`
    "remainder_floor") likewise carries `budget_floor_held`, `budget_floor_shares`
    (what the room would have bought) and `budget_full_shares` (its F-255 size).
    One the owner released (`exhausted_by` "released") carries `budget_released`
    and `budget_released_at`. An entry a post-trade sector / group room held (`exhausted_by`
    "group_room" / "group_floor" / "sector_room" / "sector_floor", ClusterWeightUncapped C5a)
    carries `budget_room_held`, `budget_room_kind` ("group" / "sector"), `budget_room_by` ("room" /
    "floor"), `budget_room_label`, `budget_room_cap`, `budget_room_at_cap`, `budget_room_worst`,
    `budget_room_used` (without today's charges the room would have bought at least one share),
    `budget_room_merged` (a group at the cap only because it merged through a name bought today) and
    `budget_room_holders` (the floor kind also `budget_floor_shares` / `budget_full_shares`); a
    partial the room cut (`cut_by` "group" / "sector") carries `budget_room_capped`, the kind, label,
    cap and `budget_room_worst`. `budget_exhausted` / `budget_capped` stay set either way."""
    base = dict(sizing) if isinstance(sizing, dict) else {}
    status = (entry or {}).get("status")
    if not base or status in (None, PASSTHROUGH):
        if base:
            base["sizing_version"] = BUDGET_SIZING_VERSION
        return base
    if status in (BUDGET_EXHAUSTED, BUDGET_UNKNOWN):
        out = {k: v for k, v in base.items() if k not in _SIZE_KEYS}
        out[status] = True
        kind = ("limit" if entry.get("called_by") == leverage_limits.CALLED_BY else
                "room" if entry.get("exhausted_by") == EXHAUSTED_BY_LEVERAGE else
                "floor" if entry.get("exhausted_by") == EXHAUSTED_BY_LEVERAGE_FLOOR else None)
        if status == BUDGET_UNKNOWN:
            out["budget_reason"] = entry.get("reason")
        elif kind:
            out["budget_leverage_held"] = True
            out["budget_leverage_by"] = kind
            out["budget_leverage_max"] = entry.get("leverage_max")
            out["budget_reason"] = entry.get("reason")
            if kind == "floor":
                out["budget_floor_shares"] = entry.get("floor_shares")
                out["budget_full_shares"] = entry.get("uncapped_shares")
        elif entry.get("exhausted_by") in ROOM_EXHAUSTED_BY:
            # ClusterWeightUncapped C5a: the sector / group room left no size.
            floored = entry["exhausted_by"] in (EXHAUSTED_BY_GROUP_FLOOR, EXHAUSTED_BY_SECTOR_FLOOR)
            out["budget_room_held"] = True
            out["budget_room_kind"] = room_kind_of(entry["exhausted_by"])
            out["budget_room_by"] = "floor" if floored else "room"
            out["budget_room_label"] = entry.get("room_label")
            out["budget_room_cap"] = entry.get("room_cap")
            out["budget_room_at_cap"] = bool(entry.get("room_at_cap"))
            out["budget_room_worst"] = bool(entry.get("room_worst"))
            out["budget_room_used"] = bool(entry.get("room_used"))
            out["budget_room_merged"] = bool(entry.get("room_merged"))
            holders = entry.get("room_holders")
            out["budget_room_holders"] = list(holders) if isinstance(holders, (list, tuple)) else []
            if floored:
                out["budget_floor_shares"] = entry.get("floor_shares")
                out["budget_full_shares"] = entry.get("uncapped_shares")
        elif entry.get("exhausted_by") == EXHAUSTED_BY_FLOOR:
            out["budget_floor_held"] = True
            out["budget_floor_shares"] = entry.get("floor_shares")
            out["budget_full_shares"] = entry.get("uncapped_shares")
        elif entry.get("exhausted_by") == EXHAUSTED_BY_RELEASED:
            out["budget_released"] = True
            out["budget_released_at"] = entry.get("released_at")
        out["sizing_version"] = BUDGET_SIZING_VERSION
        return out
    old = base.get("shares")
    new = entry.get("shares")
    out = dict(base)
    out["sizing_version"] = BUDGET_SIZING_VERSION
    if new is None or not old:
        return out
    if new != old:
        ratio = new / old
        out["shares"] = new
        out["total_cost"] = entry.get("dollars", round(base.get("total_cost", 0) * ratio, 2))
        for k in ("port_pct", "capital_pct"):
            if _num(base.get(k)) is not None:
                out[k] = round(base[k] * ratio, 1)
        if "room_capped" in base:
            # S-D: the budget, not the holding, now binds -> recompute the
            # post-trade % from the final cost and drop the room claim.
            _ex = _num(base.get("existing_value")) or 0.0
            _pv = _num(base.get("portfolio_value"))
            _nc = _num(base.get("net_capital"))
            _tc = _num(out["total_cost"]) or 0.0
            if _pv:
                out["post_portfolio_pct"] = round((_ex + _tc) / _pv * 100, 1)
            else:
                out.pop("post_portfolio_pct", None)
            if _nc and _nc > 0:
                out["post_capital_pct"] = round((_ex + _tc) / _nc * 100, 1)
            else:
                out.pop("post_capital_pct", None)
            out["room_capped"] = False
            out["room_binding"] = None
    if status == BUDGET_PARTIAL:
        out["budget_capped"] = True
        out["budget_uncapped_shares"] = entry.get("uncapped_shares", old)
        if entry.get("cut_by") == CUT_BY_LEVERAGE:
            out["budget_leverage_capped"] = True
            out["budget_leverage_max"] = entry.get("leverage_max")
        elif entry.get("cut_by") in ROOM_CUT_BY:
            out["budget_room_capped"] = True
            out["budget_room_kind"] = room_kind_of(cut_by=entry.get("cut_by"))
            out["budget_room_label"] = entry.get("room_label")
            out["budget_room_cap"] = entry.get("room_cap")
            out["budget_room_worst"] = bool(entry.get("room_worst"))
    elif status == BUDGET_RESERVED:
        out["budget_reserved"] = True
    return out

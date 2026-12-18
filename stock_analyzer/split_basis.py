"""
Split basis by ratio, not by date (B3 C1: SplitBrokerAdjusted + SplitRowRedated).

docs/plans/b3-split-basis.md. The R5 C4 detector counted only the Yahoo splits dated
strictly after the journal's latest SPLIT row. A SPLIT row is stamped with the Apply
moment, not the ex-date, so a redated row, a Yahoo ex-date that moved, or a journal
rebaselined after the ex-date made an already-applied split flag again, and Apply would
then halve the holding a second time. This module asks the question the right way round:
does the journal's own replay already hold the ratio of the Yahoo splits since the
position began?

Pure: no I/O, no clock, no streamlit. Three decisions:

  * `by_ticker(trades_df)`   replays each ticker exactly as `db.recalculate_from_trades`
                             does and reads off its open position's start date, the ratio
                             its SPLIT rows already applied, and its share count.
  * `pending(basis, splits)` the Yahoo splits still to apply (empty = already reflected).
  * `apply_guard(...)`       whether "Apply Adjustment" may run, and whether it needs a
                             tick. Refusals: unreadable journal, stale card, holdings and
                             journal disagree. A tick (not a refusal; owner 2026-12-13):
                             a broker count after the split date matching the holdings.

Anything inconsistent falls back to the R5 C4 date rule (`splits_after`), which flags
more, never less. The ratio tolerance is `SPLIT_PREVIEW_RATIO_REL_TOL` and the share
tolerance is `BROKER_DRIFT_SHARE_TOL` (both owner-approved reuse, 2026-12-13). The only
number local to this module is `_FLAT_EPS`, a mirror of db.py's flat-position test; the
share-agreement floor lives in constants.py (`SPLIT_BASIS_SHARE_AGREE_FLOOR_SH`).
"""

import math as _math
from datetime import timedelta as _timedelta

import pandas as pd

from stock_analyzer import split_detector as _sd
from stock_analyzer import trade_time as _trade_time
from stock_analyzer.constants import (BROKER_DRIFT_SHARE_TOL, SPLIT_BASIS_SHARE_AGREE_FLOOR_SH,
                                      SPLIT_PREVIEW_RATIO_REL_TOL)

# The flat-position test copied from `db.recalculate_from_trades`, which deletes a holding at
# <= 1e-6 shares (plumbing that must mirror db.py, not a policy value).
_FLAT_EPS = 1e-6

_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

_REQUIRED = {"ticker", "action", "shares", "price", "traded_at", "id"}

REFUSE_JOURNAL = ("The trade journal couldn't be read, so the app can't confirm this split "
                  "wasn't already applied. Try again when it loads.")
REFUSE_UNREAD = ("Holdings couldn't be read, so the app can't check this card is current. "
                 "Try again when they load.")
REFUSE_STALE = ("Holdings changed since this card was built. Reload 🏠 Home and check the "
                "card again.")


def _num(v):
    """`v` as a finite float, or None."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if _math.isfinite(f) else None


def _differs(a: float, b: float, tol: float) -> bool:
    """|a - b| > tol, rounded so a value exactly at the tolerance never reads as past it."""
    return round(abs(a - b), 9) > tol


def _empty() -> pd.Series:
    return pd.Series(dtype=float)


def _tkr(v) -> str:
    return str(v if v is not None else "").strip().upper()


def by_ticker(trades_df) -> "dict | None":
    """{TICKER: {start, journal_ratio, shares, recorded_through, last_trade_at}} for every OPEN
    position,
    or None when the journal can't be read (None, not a frame, or a non-empty frame
    missing a needed column). An empty frame is readable: {}.

    The replay is `db.recalculate_from_trades`: UTC ISO8601 `traded_at`, then `id`; BUY
    accumulates a weighted average cost; SELL reduces shares (a position at ~0 is gone);
    a SPLIT row OVERWRITES {shares, avg cost}.

      start             the ET date of the first BUY after the position was last flat
                        (None when that BUY's time can't be read, or a SPLIT row opened it)
      journal_ratio     the product, over the open position's SPLIT rows, of
                        (avg cost before) / (split price); a row counts only when its share
                        count agrees with that ratio. A row that does not agree, or a
                        SPLIT with no position before it, makes it None. No SPLIT rows: 1.0
      shares            the replayed share count
      recorded_through  the ET date of the ticker's latest SPLIT row over ALL its rows
                        (`split_detector.recorded_through_by_ticker`)
      last_trade_at     (M3a) the UTC instant (a tz-aware pandas Timestamp) of the latest row of
                        the ticker the replay reads (any action, the ticker's whole history, not
                        only the open position), parsed as the replay parses `traded_at`; None
                        when any of those rows has an unreadable time. `split_pre_start` needs a
                        broker snapshot taken strictly after it

    Never raises (an unexpected failure reads as unreadable, None)."""
    try:
        return _by_ticker(trades_df)
    except Exception:
        return None


def _by_ticker(trades_df):
    if not isinstance(trades_df, pd.DataFrame):
        return None
    if trades_df.empty:
        return {}
    if not _REQUIRED <= set(trades_df.columns):
        return None
    through = _sd.recorded_through_by_ticker(trades_df)
    if through is None:
        return None               # not reachable past the column check; never read as clean

    df = trades_df.copy()
    df["_sort_ts"] = pd.to_datetime(
        df["traded_at"], errors="coerce", utc=True, format="ISO8601")
    df = df.sort_values(["_sort_ts", "id"], ascending=True, na_position="last")

    state: dict = {}
    last_ts: dict = {}         # ticker -> its latest readable row time (UTC)
    bad_ts: set = set()        # tickers with a row whose time can't be read
    for row in df.to_dict("records"):
        ticker = _tkr(row.get("ticker"))
        action = str(row.get("action", "")).upper()
        try:
            shares = float(row.get("shares") or 0)
            price = float(row.get("price") or 0)
        except (TypeError, ValueError):
            continue
        if not ticker or shares <= 0 or price <= 0:
            continue

        ts = row.get("_sort_ts")
        if ts is None or pd.isna(ts):
            bad_ts.add(ticker)
        elif ticker not in last_ts or ts > last_ts[ticker]:
            last_ts[ticker] = ts

        if "SPLIT" in action:
            prev = state.get(ticker)
            if prev is None:
                # a SPLIT row with no position before it: nothing to read a ratio against
                state[ticker] = {"shares": shares, "avg": price, "start": None, "ratio": None}
            else:
                r = _row_ratio(prev, shares, price)
                ratio = prev["ratio"] * r if (prev["ratio"] is not None and r is not None) else None
                state[ticker] = {"shares": shares, "avg": price, "start": prev["start"],
                                 "ratio": ratio}
            continue

        if "BUY" in action:
            h = state.get(ticker)
            if h is not None:
                new_shares = h["shares"] + shares
                if new_shares > 0:
                    h["avg"] = (h["shares"] * h["avg"] + shares * price) / new_shares
                    h["shares"] = new_shares
            else:
                state[ticker] = {
                    "shares": shares, "avg": price, "ratio": 1.0,
                    "start": _trade_time.et_trade_date(row.get("traded_at")),
                }
        elif "SELL" in action:
            h = state.get(ticker)
            if h is not None:
                h["shares"] = max(h["shares"] - shares, 0.0)
                if h["shares"] <= _FLAT_EPS:
                    del state[ticker]

    out: dict = {}
    for tk, h in state.items():
        if not h["shares"] > 0:
            continue
        out[tk] = {
            "start": h["start"],
            "journal_ratio": h["ratio"],
            "shares": h["shares"],
            "recorded_through": through.get(tk),
            "last_trade_at": None if tk in bad_ts else last_ts.get(tk),
        }
    return out


def _row_ratio(prev: dict, split_shares: float, split_price: float):
    """avg cost before / split price when the SPLIT row's share count agrees with it
    (|split shares - shares before x ratio| <= max(floor, tol x split shares)); else None."""
    avg = prev["avg"]
    if not (_num(avg) and avg > 0 and split_price > 0):
        return None
    r = avg / split_price
    if not _math.isfinite(r) or r <= 0:
        return None
    gap = abs(split_shares - prev["shares"] * r)
    if gap > max(SPLIT_BASIS_SHARE_AGREE_FLOOR_SH, SPLIT_PREVIEW_RATIO_REL_TOL * split_shares):
        return None
    return r


def pending(basis_t, yahoo_splits, fallback_through=None, window_start=None) -> pd.Series:
    """The Yahoo splits still to apply for one ticker (an EMPTY Series = none).

    `basis_t` is that ticker's `by_ticker` entry (None = no usable basis). The Yahoo
    splits dated on or after `start` are in scope (a tie with the first BUY counts, which
    fails toward withholding; a split whose date can't be read is in scope too). With
    p = (their cumulative ratio) / journal_ratio:

      * |p - 1| within `SPLIT_PREVIEW_RATIO_REL_TOL`  -> already reflected: empty
      * p matches the product of the LATEST k in-scope splits -> those k are pending
      * otherwise, or `start` / `journal_ratio` unusable, or no basis -> the R5 C4 date
        rule: `splits_after(yahoo_splits, recorded_through)`. `recorded_through` comes from
        the basis, else `fallback_through` (the caller's journal-wide SPLIT-row date for a
        held name the open replay doesn't hold).

    `window_start` (a date) is the start of the Yahoo history the caller holds
    (`fetch_splits` keeps only SPLIT_DETECT_LOOKBACK_DAYS): a position that began on or
    before it may carry applied SPLIT rows whose Yahoo splits are outside the window, which
    would cancel a new split of the same ratio, so that position takes the fallback. The
    check is `start <= window_start + 1 day`: `fetch_splits` cuts the history at a UTC
    instant while `window_start` is an ET date, so a start one day inside can still sit in
    the gap of up to an hour between the two (B3 C1 review)."""
    if not isinstance(yahoo_splits, pd.Series) or yahoo_splits.empty:
        return _empty()
    through = (basis_t.get("recorded_through", fallback_through)
               if isinstance(basis_t, dict) else fallback_through)

    def _fallback():
        return _sd.splits_after(yahoo_splits, through)

    if not isinstance(basis_t, dict):
        return _fallback()
    start, jr = basis_t.get("start"), _num(basis_t.get("journal_ratio"))
    if start is None or jr is None or jr <= 0:
        return _fallback()
    try:
        if window_start is not None and start <= window_start + _timedelta(days=1):
            return _fallback()
        keep = []
        for ix in yahoo_splits.index:
            d = _sd._index_date(ix)
            keep.append(d is None or d >= start)
        in_scope = yahoo_splits[keep]
    except Exception:
        return _fallback()
    p = _sd.cumulative_ratio(in_scope) / jr
    if not _math.isfinite(p) or p <= 0:
        return _fallback()
    if abs(p - 1.0) <= SPLIT_PREVIEW_RATIO_REL_TOL:
        return in_scope.iloc[0:0]
    for k in range(1, len(in_scope) + 1):
        latest = in_scope.iloc[-k:]
        if abs(_sd.cumulative_ratio(latest) / p - 1.0) <= SPLIT_PREVIEW_RATIO_REL_TOL:
            return latest
    return _fallback()


def holdings_match_journal(stored_shares, basis_t) -> bool:
    """False only when the holdings' shares differ from the journal replay's
    (`basis_t["shares"]`) by more than `BROKER_DRIFT_SHARE_TOL`: then the replay is no basis
    for the ratio rule. True when there is no basis or a value is unreadable (nothing to
    compare; `pending` has its own fallbacks)."""
    j_sh = _num(basis_t.get("shares")) if isinstance(basis_t, dict) else None
    h_sh = _num(stored_shares)
    if j_sh is None or h_sh is None:
        return True
    return not _differs(h_sh, j_sh, BROKER_DRIFT_SHARE_TOL)


def holdings_row(holdings_df, ticker):
    """The holdings row for `ticker` as a plain dict (Ticker / Shares / Avg Cost ($) ...),
    or None when the frame is unreadable, empty, or doesn't hold the name."""
    if not isinstance(holdings_df, pd.DataFrame) or holdings_df.empty:
        return None
    if "Ticker" not in holdings_df.columns:
        return None
    want = _tkr(ticker)
    for row in holdings_df.to_dict("records"):
        if _tkr(row.get("Ticker")) == want:
            return row
    return None


def _shares_text(n: float) -> str:
    return f"{n:g} share" + ("" if n == 1 else "s")


def _day_text(d) -> str:
    return f"{_DAYS[d.weekday()]} {_MONTHS[d.month - 1]} {d.day}"


def apply_guard(flag, holdings_row, basis_t, broker_snapshot, *, journal_unreadable=False,
                holdings_read_ok=None) -> dict:
    """May "Apply Adjustment" run for this flag? {"refuse": str | None, "tick": str | None}.

    Refusals (the first match wins; each says what to do):
      (a) `journal_unreadable`: the app can't confirm the split wasn't already applied;
      (b) the fresh holdings row is missing or unreadable (its own text), or its shares /
          avg cost differ from the flag's `orig_*` (a stale card). A missing row when
          `holdings_read_ok is True` (the holdings read fine and no longer hold the name)
          reads as a stale card; with None / False it reads as "couldn't be read";
      (c) the holdings' shares differ from the journal replay's (`basis_t["shares"]`) by
          more than `BROKER_DRIFT_SHARE_TOL`: fix the drift first (skipped for a name the
          journal has no open position for).
    A tick (never a refusal; owner 2026-12-13): the broker snapshot is a complete capture
    (`all_accounts_ok`) taken on an ET date on or after the split date and shows the name
    within `BROKER_DRIFT_SHARE_TOL` of the holdings' shares, so Robinhood may already have
    applied the split. A snapshot that is missing, partial, earlier than the split date, or
    unreadable gives no tick. The share tolerance is compared on 9-place rounding, so a
    count exactly at the tolerance is inside it.
    A second tick (M3a Q5, owner 2026-12-17): `basis_t` is not a dict (the journal has no open
    position for the name, so (c) was skipped): "The trade journal has no open T position, so
    this split entry will be its only T record." When both ticks apply they are joined with a
    space, the no-position line first; one tick-box covers both."""
    out = {"refuse": None, "tick": None}
    if journal_unreadable:
        out["refuse"] = REFUSE_JOURNAL
        return out

    flag = flag if isinstance(flag, dict) else {}
    h_sh = _num(holdings_row.get("Shares")) if holdings_row is not None else None
    h_cost = _num(holdings_row.get("Avg Cost ($)")) if holdings_row is not None else None
    o_sh, o_cost = _num(flag.get("orig_shares")), _num(flag.get("orig_avg_cost"))
    if holdings_row is None and holdings_read_ok is True:
        out["refuse"] = REFUSE_STALE         # read fine, and the name is no longer held
        return out
    if holdings_row is None or h_sh is None or h_cost is None:
        out["refuse"] = REFUSE_UNREAD        # the fresh holdings couldn't be read
        return out
    if o_sh is None or o_cost is None:
        out["refuse"] = REFUSE_STALE
        return out
    if _differs(h_sh, o_sh, BROKER_DRIFT_SHARE_TOL):
        out["refuse"] = REFUSE_STALE
        return out
    if o_cost > 0:
        cost_off = round(abs(h_cost - o_cost) / o_cost, 9) > SPLIT_PREVIEW_RATIO_REL_TOL
    else:
        cost_off = h_cost != o_cost
    if cost_off:
        out["refuse"] = REFUSE_STALE
        return out

    # (c) is skipped when the journal has no open position for the name (basis_t None): refusing
    # there would block Apply for a held name the journal doesn't have, no worse than today
    # (lead decision, B3 C1 review).
    j_sh = _num(basis_t.get("shares")) if isinstance(basis_t, dict) else None
    if j_sh is not None and _differs(h_sh, j_sh, BROKER_DRIFT_SHARE_TOL):
        out["refuse"] = (f"Holdings ({_shares_text(h_sh)}) and the trade journal "
                         f"({_shares_text(j_sh)}) disagree; fix that drift first.")
        return out

    broker_tick = _broker_tick(flag, h_sh, broker_snapshot)
    # M3a Q5 (owner 2026-12-17): the journal has no open position for the held name, so (c)
    # had nothing to compare; say that this split entry becomes the ticker's only journal
    # record (a tick, never a refusal). Combined with the broker tick when both apply.
    no_position_tick = None
    if not isinstance(basis_t, dict):
        tk = _tkr(flag.get("ticker"))
        no_position_tick = (f"The trade journal has no open {tk} position, so this split "
                            f"entry will be its only {tk} record.")
    ticks = [t for t in (no_position_tick, broker_tick) if t]
    out["tick"] = " ".join(ticks) if ticks else None
    return out


def _broker_tick(flag: dict, holdings_shares: float, snap) -> "str | None":
    if not isinstance(snap, dict) or snap.get("all_accounts_ok") is not True:
        return None
    positions = snap.get("positions")
    if not isinstance(positions, dict):
        return None
    n = _num(positions.get(_tkr(flag.get("ticker"))))
    if n is None:
        return None
    captured = _trade_time.et_trade_date(snap.get("captured_at"))
    if captured is None:
        return None
    try:
        if captured < flag.get("split_date"):
            return None
    except TypeError:
        return None
    if _differs(n, holdings_shares, BROKER_DRIFT_SHARE_TOL):
        return None
    return (f"Robinhood showed {_shares_text(n)} on {_day_text(captured)}, the same as "
            "your holdings: if Robinhood already applied the split, don't Apply.")

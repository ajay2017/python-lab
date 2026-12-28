"""
Was a journal trade logged AFTER a broker sync, so the sync can't include it?
(RecTime, `docs/plans/fill-time-typed.md` S3.)

THE QUESTION. Capital vs Margin's late-trade anchor, the F-306 budget basis and
the broker-drift excuse each ask "is this trade already reflected in the broker
snapshot that was synced at `sync_at`?". They used to compare the stored
`traded_at` with `sync_at` directly. That is only sound when `traded_at` is a
real fill time. A blank-time hand log stores the moment Record was pressed (an
UPPER BOUND on the fill), and an import / broker-prefill row is stored at the
16:00 ET date anchor, so a raw comparison counted a trade the sync already
contained a second time (live 2026-11-13: #494, filled 10:21 ET, saved 14:30 ET,
already in the 11:19 ET sync).

ONE HELPER, three answers. `after_sync` returns True (certainly after the
sync, so the sync can't include it), False (certainly at or before it, so the
sync already reflects it) or None (can't tell). Each consumer resolves None in
its own protective direction; this module only says what is known. The kind
comes from `trade_time.normalize_traded_at`'s `traded_at_time_kind`.

Pure / no I/O / no Streamlit. No thresholds: every comparison is an exact
instant or an ET calendar date.
"""

from __future__ import annotations

import math
import numbers

import numpy as np
import pandas as pd

from stock_analyzer.daily_pnl import today_trade_cash_delta, today_trade_share_delta
from stock_analyzer.market_time import ET
from stock_analyzer.trade_time import (
    KIND_FILL, KIND_PLACEHOLDER, KIND_RECORDED, et_trade_date, normalize_traded_at,
)


def _instant(value) -> "pd.Timestamp | None":
    """`value` as a tz-aware UTC Timestamp, or None (None / NaT / unparseable).

    Naive values are read as UTC, the same as `trade_time._et_ts` and the
    `timestamptz` column. `format="ISO8601"` so mixed precision never NaTs a
    valid value.
    """
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        return None
    try:
        ts = pd.to_datetime(value, utc=True, errors="coerce", format="ISO8601")
    except (TypeError, ValueError):
        return None
    if ts is None or pd.isna(ts):
        return None
    return ts


def _kind_or_fill(kind) -> "str | None":
    """A missing kind (None / NaN / absent column) reads as "fill", today's
    behaviour; a recognised kind passes through; anything else is None."""
    if kind is None:
        return KIND_FILL
    try:
        if pd.isna(kind):
            return KIND_FILL
    except (TypeError, ValueError):
        pass
    k = str(kind).strip().lower()
    return k if k in (KIND_FILL, KIND_RECORDED, KIND_PLACEHOLDER) else None


def _after_sync_ts(ts: "pd.Timestamp | None", kind, sync: "pd.Timestamp | None"):
    """`after_sync` on already-parsed instants (the frame path parses once)."""
    if ts is None or sync is None:
        return None
    k = _kind_or_fill(kind)
    if k is None:
        return None
    if k == KIND_FILL:
        # Strict: a tie is "already reflected", the existing convention.
        return bool(ts > sync)
    t_date, s_date = et_trade_date(ts), et_trade_date(sync)
    if t_date is None or s_date is None:
        return None
    if k == KIND_RECORDED:
        # The record time is an UPPER BOUND on the fill. Recorded at or before
        # the sync -> the fill was certainly before it. Recorded after it on
        # the SAME ET date -> the fill may be either side of the sync (None).
        # Recorded on a LATER ET date -> True (S3): the blank time is only
        # offered while the market is open that day, so the fill was that
        # later date's.
        if ts <= sync:
            return False
        return True if t_date > s_date else None
    # KIND_PLACEHOLDER: only the DATE is real.
    if t_date > s_date:
        return True
    if t_date < s_date:
        return False
    return None


def after_sync(traded_at, kind, sync_at) -> "bool | None":
    """Is a trade stored at `traded_at` certainly AFTER the sync at `sync_at`?

    `True`  the trade is after the sync: the sync can't include it.
    `False` the trade is at or before the sync: the sync already reflects it.
    `None`  can't tell (also: `traded_at` or `sync_at` unreadable, or an
            unrecognised `kind`).

    Instants are compared in UTC; ET calendar dates come from
    `trade_time.et_trade_date`. By `kind`
    (`trade_time.normalize_traded_at`'s `traded_at_time_kind`; a missing /
    NaN kind reads as "fill"):
      "fill"        `traded_at > sync_at` strict (a tie is already reflected).
      "recorded"    `traded_at <= sync_at` -> False; else its ET date later than
                    the sync's ET date -> True; else None.
      "placeholder" ET date later than the sync's -> True; earlier -> False;
                    the same date -> None.
    """
    return _after_sync_ts(_instant(traded_at), kind, _instant(sync_at))


UNTIMED_BUY_NOTE = (
    "This buy has no fill time, so until the next broker sync the app counts it as made after "
    "Robinhood's {sync} sync: new-buy sizes and the leverage limit take its {usd} as not yet paid "
    "from that sync's cash. If Robinhood shows it filled at or before {sync_time}, press Cancel and "
    "type that fill time: the app then counts the {usd} as already paid.")


def _positive_finite(x) -> "float | None":
    """`x` as a float when it is a real number (not a bool) that is finite and
    above zero, else None."""
    if isinstance(x, bool) or not isinstance(x, numbers.Real):
        return None
    v = float(x)
    return v if math.isfinite(v) and v > 0 else None


def untimed_buy_note(action, shares, price, traded_at, kind, sync_at,
                     fmt_usd=None) -> "str | None":
    """The confirm-card line for a BUY with no fill time, or None. (S6 /
    UntimedFillDoubleCounted, owner wording 2026-12-28.)

    WHY. A blank-time hand buy on today's date is stored as "recorded" (the
    moment Record was pressed, an upper bound on the fill); a past-date blank
    entry or an import is a "placeholder" (the date only). When such a row is
    logged on the sync's own ET date after the sync, `after_sync` is None: the
    app can't tell whether Robinhood's cash already reflects it. The cash
    consumers subtract an UNKNOWN row from the synced cash anyway (fail closed,
    rank rule (2) don't lose money: tightening-only. Counting a buy the sync
    already holds only makes the book look more spent, so buy sizes shrink and
    the leverage gate holds, never the reverse). If the sync did already
    contain the buy, that figure is off by its dollars until the next broker
    save, which clears it (that save is later than the row, so `after_sync`
    reads False). This line tells the owner so, and that a fill Robinhood
    shows at or before the sync, typed in, counts the buy as paid now.
    The caller passes the cash record's `cash_as_of` (the budget's cut); the
    leverage gate's broker cut is the frame's `captured_at`, paired within
    `BROKER_FRAME_PAIR_MAX_MINUTES`, so only a Record press inside that gap
    can read differently for the leverage clause.

    Returns `UNTIMED_BUY_NOTE` with `{usd}` (the buy's dollars, `shares * price`,
    the sentence carries it twice) filled by `fmt_usd(dollars)` when callable,
    else a plain dollar figure, ONLY when ALL hold: `action` is BUY (case /
    space insensitive); `kind` is "recorded" or "placeholder" (a typed "fill"
    time, a missing kind or an unrecognised kind is never this case);
    `traded_at` and `sync_at` are readable; `after_sync(traded_at, kind, sync_at)` is None; and
    `shares` and `price` are finite numbers above zero (not a bool). Every
    other case is None: a SELL, a typed time, `after_sync` True or False (the
    row is certainly after / before the sync), an unreadable `traded_at` or
    `sync_at` (the check can't run, which is NOT the untimed case, so the card
    shows nothing), junk inputs, any exception.

    Pure, no clock. The caller shows this only on a hand entry (the import form
    has no time field) and must escape `$` for Streamlit markdown
    (`MARKDOWN_DOLLAR_PAIR`: the sentence carries the amount twice); this
    helper does not escape.
    """
    try:
        if str(action).strip().upper() != "BUY":
            return None
        if _kind_or_fill(kind) not in (KIND_RECORDED, KIND_PLACEHOLDER):
            return None
        sh, px = _positive_finite(shares), _positive_finite(price)
        if sh is None or px is None:
            return None
        # `after_sync` is also None for an unreadable instant; that is "the check
        # can't run", not the untimed case, so both must parse first.
        if _instant(sync_at) is None or _instant(traded_at) is None:
            return None
        if after_sync(traded_at, kind, sync_at) is not None:
            return None
        # The sync in ET, "Mon Dec 28, 11:16 AM ET", by the same formatter the cash
        # banners use; the bare time for the "at or before" clause (the note only
        # fires on the sync's own ET date, so the time alone is unambiguous).
        from stock_analyzer.cash_as_of import floor_text
        sync_label = floor_text(sync_at)
        if ", " not in sync_label:
            return None
        sync_clock = sync_label.split(", ", 1)[1]
        usd = sh * px
        text = fmt_usd(usd) if callable(fmt_usd) else f"${usd:,.2f}"
        return UNTIMED_BUY_NOTE.format(usd=text, sync=sync_label, sync_time=sync_clock)
    except Exception:
        return None


def untimed_buy_note_for_entry(action, shares, price, traded_at, fill_time_typed,
                               sync_at, *, notes=None, broker_txn_id=None,
                               fmt_usd=None) -> "str | None":
    """`untimed_buy_note` for a hand entry about to be saved, with the time kind
    worked out the way the trade loader will read the saved row.

    The caller passes what it will store (`traded_at` from
    `trade_entry_checks.resolve_traded_at`, `fill_time_typed`) and never maps a
    kind by hand: a blank past-date entry is stored at the 16:00 ET anchor and
    reads "placeholder", not "recorded", and a hand mapping that got that wrong
    would hide the line while the cash check still counts the buy as UNKNOWN.
    The row is built with the record's own `notes` and `broker_txn_id` (a C2b
    match sets the id on a hand entry), so it carries the same import provenance
    the saved row will, run through `trade_time.normalize_traded_at`, and its
    `traded_at_time_kind` and `traded_at` go to `untimed_buy_note`. Pure, no clock; None on any failure
    (no kind column, unreadable inputs, any exception).
    """
    try:
        row = pd.DataFrame([{
            "traded_at": traded_at, "fill_time_typed": fill_time_typed,
            "notes": notes, "broker_txn_id": broker_txn_id,
        }])
        norm = normalize_traded_at(row)
        if norm is None or "traded_at_time_kind" not in norm.columns:
            return None
        kind = norm["traded_at_time_kind"].iloc[0]
        return untimed_buy_note(action, shares, price, norm["traded_at"].iloc[0],
                                kind, sync_at, fmt_usd=fmt_usd)
    except Exception:
        return None


def _bucket_summary(rows: "list[dict]") -> dict:
    """Per-ticker `{net_shares, cash_delta, rows}` for one set of trade rows.

    `net_shares` is signed (BUY +, SELL -) via `daily_pnl.today_trade_share_delta`
    (SPLIT excluded: it carries the adjusted TOTAL, not a delta, so a SPLIT-only
    ticker reads 0.0 here; look the rows up by index if a caller must see it).
    `cash_delta` is `daily_pnl.today_trade_cash_delta` (SELL +, BUY -).
    """
    by_ticker: dict[str, list[dict]] = {}
    for r in rows:
        t = str(r.get("ticker", "")).strip().upper()
        if t:
            by_ticker.setdefault(t, []).append(r)
    out: dict[str, dict] = {}
    for t, rs in by_ticker.items():
        out[t] = {
            "net_shares": float(today_trade_share_delta(rs).get(t, 0.0)),
            "cash_delta": float(today_trade_cash_delta(rs)),
            "rows": len(rs),
        }
    return out


def classify_vs_sync(trades_df, sync_at) -> "dict | None":
    """Sort every journal row into after / before / unknown against `sync_at`.

    Returns `None` when the answer can't be computed: `trades_df` is None or
    not a DataFrame, a non-empty frame has no `traded_at` column, or `sync_at`
    is unparseable (the three-state offline sentinel: consumers must not read
    it as "nothing is after the sync"). An EMPTY frame is a real answer: all
    four row lists empty.

    Otherwise a plain dict:
      "after"    list of frame INDEX LABELS whose `after_sync` is True
      "before"   ... False
      "unknown"  ... None (can't tell; the row has a readable time)
      "unreadable"  rows whose `traded_at` can't be parsed at all. They have no
                 date, so they would sit in "unknown" forever, and an unreadable
                 row must never excuse a drift gap (as
                 `broker_sync.tickers_traded_since` already treats a NaT row).
                 They are in NO other list and in no ticker / cash summary.
      "after_by_ticker" / "unknown_by_ticker"
                 `{TICKER: {"net_shares": float, "cash_delta": float,
                 "rows": int}}` over the after / unknown rows; see
                 `_bucket_summary` for sign and SPLIT conventions
      "after_cash_delta" / "unknown_cash_delta"
                 the set's total cash delta (SELL +, BUY -)
    The `before` set has no ticker summary: nothing needs it. The `kind` for
    each row is the frame's `traded_at_time_kind` column; a missing column
    reads every row as "fill" (the status quo). Rows are not filtered by date:
    anything older than the sync's day lands in `before` by construction.

    Cost: a vectorized pre-pass sends every row that is certainly BEFORE the
    sync (a "fill" / "recorded" row at or before it; a "placeholder" row on an
    earlier ET date) straight to `before`, so the per-row Python work, and the
    row-to-dict conversion, run only on the rows left over (typically today's).
    The result is identical to the all-rows loop (`_classify(..., fast=False)`;
    a test pins it against `after_sync` row by row).
    """
    return _classify(trades_df, sync_at, fast=True)


# Per-row verdict codes (`row_codes`).
BEFORE, AFTER, UNKNOWN, UNREADABLE = 0, 1, 2, 3


def _normalized_kinds(trades_df) -> "pd.Series":
    """The frame's kind column as lower-case strings, a missing / NaN kind as
    "fill" (the same reading as `_kind_or_fill`, vectorized)."""
    if "traded_at_time_kind" not in trades_df.columns:
        return pd.Series(KIND_FILL, index=trades_df.index, dtype=object)
    k = trades_df["traded_at_time_kind"].astype("object")
    k = k.where(k.notna(), KIND_FILL)
    return k.astype(str).str.strip().str.lower()


def _codes(trades_df, sync: "pd.Timestamp", ts_all, fast: bool) -> "np.ndarray":
    """int8 verdict per row position (`BEFORE` / `AFTER` / `UNKNOWN` /
    `UNREADABLE`) for a non-empty frame with a parsed `ts_all`. `fast=False`
    skips the vectorized pre-pass and runs `_after_sync_ts` on every readable
    row (the reference path the tests compare against)."""
    n = len(trades_df)
    unreadable = ts_all.isna().to_numpy()
    before_fast = np.zeros(n, dtype=bool)
    if fast:
        kinds = _normalized_kinds(trades_df)
        # "fill" / "recorded" at or before the sync -> certainly before it
        # (`_after_sync_ts`: fill is `ts > sync`; recorded is `ts <= sync`).
        fr = kinds.isin([KIND_FILL, KIND_RECORDED]).to_numpy()
        before_fast |= fr & ~unreadable & (ts_all <= sync).to_numpy()
        # "placeholder" on an earlier ET date than the sync's -> before.
        ph = kinds.eq(KIND_PLACEHOLDER).to_numpy() & ~unreadable
        if ph.any():
            s_date = et_trade_date(sync)
            pos = np.flatnonzero(ph)
            dates = ts_all.iloc[pos].dt.tz_convert(ET).dt.date
            before_fast[pos[(dates < s_date).to_numpy()]] = True

    codes = np.full(n, BEFORE, dtype=np.int8)
    codes[unreadable] = UNREADABLE
    todo = np.flatnonzero(~unreadable & ~before_fast)
    if len(todo):
        raw_kinds = (trades_df["traded_at_time_kind"]
                     if "traded_at_time_kind" in trades_df.columns else None)
        for pos in todo:
            verdict = _after_sync_ts(
                ts_all.iloc[pos],
                raw_kinds.iloc[pos] if raw_kinds is not None else None, sync)
            codes[pos] = (AFTER if verdict is True
                          else BEFORE if verdict is False else UNKNOWN)
    return codes


def row_codes(trades_df, sync_at) -> "np.ndarray | None":
    """`after_sync` for every row of `trades_df`, as an int8 array aligned to the
    frame's row POSITIONS: `BEFORE` (0), `AFTER` (1), `UNKNOWN` (2, can't tell)
    or `UNREADABLE` (3, `traded_at` can't be parsed). An empty frame gives an
    empty array. `None` when the answer can't be computed (not a DataFrame, a
    non-empty frame with no `traded_at` column, or an unparseable `sync_at`),
    which a consumer must not read as "nothing is after the sync". Same
    vectorized pre-pass as `classify_vs_sync`."""
    if trades_df is None or not isinstance(trades_df, pd.DataFrame):
        return None
    sync = _instant(sync_at)
    if sync is None:
        return None
    if trades_df.empty:
        return np.zeros(0, dtype=np.int8)
    if "traded_at" not in trades_df.columns:
        return None
    ts_all = pd.to_datetime(trades_df["traded_at"], utc=True, errors="coerce",
                            format="ISO8601")
    return _codes(trades_df, sync, ts_all, fast=True)


# A fifth verdict, only `gap_codes` returns it (never `row_codes`).
GAP = 4


def gap_codes(trades_df, floor_at, cut_at) -> "np.ndarray | None":
    """The two-cut classifier for a broker cash row that is an OLDER copy than its
    save time (LeverageLimits C5-1, `docs/plans/c5-frozen-cash.md`): `floor_at` is
    when Robinhood's copy was really taken, `cut_at` is when the app saved it.

    Same int8 array as `row_codes(trades_df, cut_at)` (the verdict against the
    save time), except that a row certainly BEFORE the cut that is NOT certainly
    at or before the floor (`row_codes(trades_df, floor_at)` says AFTER or
    UNKNOWN) comes back `GAP` (4): in the journal, possibly absent from the
    older copy. Precedence: AFTER the cut stays AFTER; UNKNOWN against the cut
    stays UNKNOWN; UNREADABLE stays; BEFORE the cut and certainly at or before
    the floor stays BEFORE. Strict ties, fill / recorded / placeholder kinds and
    unreadable rows are `row_codes`' own: a fill exactly AT the floor is BEFORE,
    exactly AT the cut is GAP; a floor at or after the cut has no GAP rows.
    None when either instant or the log can't be read (never "no gap").

    NEVER use the floor as a single cut: a gap SELL read against the floor alone
    is "certainly after", so a caller would add its proceeds (loosening). The
    two cuts keep a gap row out of both the post-save set and the BEFORE set.
    """
    c_cut = row_codes(trades_df, cut_at)
    c_floor = row_codes(trades_df, floor_at)
    if c_cut is None or c_floor is None:
        return None
    out = c_cut.copy()
    out[(c_cut == BEFORE) & np.isin(c_floor, (AFTER, UNKNOWN))] = GAP
    return out


def _classify(trades_df, sync_at, fast: bool) -> "dict | None":
    """`classify_vs_sync`; `fast=False` is the reference path the tests use."""
    if trades_df is None or not isinstance(trades_df, pd.DataFrame):
        return None
    sync = _instant(sync_at)
    if sync is None:
        return None
    empty = {
        "after": [], "before": [], "unknown": [], "unreadable": [],
        "after_by_ticker": {}, "unknown_by_ticker": {},
        "after_cash_delta": 0.0, "unknown_cash_delta": 0.0,
    }
    if trades_df.empty:
        return empty
    if "traded_at" not in trades_df.columns:
        return None

    # One vectorized parse, not a per-row `pd.to_datetime`.
    ts_all = pd.to_datetime(trades_df["traded_at"], utc=True, errors="coerce",
                            format="ISO8601")
    codes = _codes(trades_df, sync, ts_all, fast)
    index = trades_df.index
    after_rows = trades_df.iloc[np.flatnonzero(codes == AFTER)].to_dict("records")
    unknown_rows = trades_df.iloc[np.flatnonzero(codes == UNKNOWN)].to_dict("records")
    out = dict(empty)
    out["after"] = index[codes == AFTER].tolist()
    out["before"] = index[codes == BEFORE].tolist()
    out["unknown"] = index[codes == UNKNOWN].tolist()
    out["unreadable"] = index[codes == UNREADABLE].tolist()
    out["after_by_ticker"] = _bucket_summary(after_rows)
    out["unknown_by_ticker"] = _bucket_summary(unknown_rows)
    out["after_cash_delta"] = float(today_trade_cash_delta(after_rows))
    out["unknown_cash_delta"] = float(today_trade_cash_delta(unknown_rows))
    return out


# ─── 💰 Account cash caption (RecTime C3) ───────────────────────────────────

def account_cash_sets(trades_df, sync_at, floor_at=None) -> "dict | None":
    """What 💰 Account's "traded since this sync" caption should say.

    `{"certain_tickers": sorted [str], "certain_delta": float,
      "unknown_tickers": sorted [str], "unknown_delta": float}`, or `None` when
    the log or the sync time can't be read (the caption then says nothing, as it
    did before when `broker_sync.tickers_traded_since` returned []).

    The CERTAIN set is the tickers of rows certainly AFTER the sync and their
    net cash effect (SELL +, BUY -): the sync can't contain them, so the cash
    figure above the caption is that much off. The UNKNOWN set is the tickers of
    rows with no fill time the app can place against the sync (left blank,
    or an import; the sync may or may not have counted them) and their cash
    effect. The two are NEVER summed: adding
    an unknown row to the certain figure would claim a correction that may not
    exist. A row whose time can't be read is in neither set.

    `floor_at` (None = today's four keys, byte for byte): the cash row is an OLDER copy taken
    at `floor_at` (LeverageLimits C5, `gap_codes`). The certain and unknown sets are unchanged
    (a GAP row is certainly before the sync, so it is never in `certain_delta`); the GAP rows,
    BUY / SELL only, are their own sets, each side with its OWN dollars and the two sides never
    summed (not with each other, not into the certain / unknown figures): `gap_buy_tickers` and
    `gap_buy_delta` (the BUY rows' dollars, a positive float), `gap_sell_tickers` and
    `gap_sell_delta` (the SELL rows' dollars, a positive float). When `floor_at` is given but the
    gap can't be classified (`gap_codes` None), the four base keys are returned with no gap keys,
    so the page keeps its base caption. None when the log or the sync time can't be read.
    """
    cls = classify_vs_sync(trades_df, sync_at)
    if cls is None:
        return None
    out = {
        "certain_tickers": sorted(cls["after_by_ticker"]),
        "certain_delta": float(cls["after_cash_delta"]),
        "unknown_tickers": sorted(cls["unknown_by_ticker"]),
        "unknown_delta": float(cls["unknown_cash_delta"]),
    }
    if floor_at is None:
        return out
    codes = gap_codes(trades_df, floor_at, sync_at)
    if codes is None:
        return out           # an unreadable gap keeps the base caption (no gap keys)
    rows = [r for r in trades_df.iloc[np.flatnonzero(codes == GAP)].to_dict("records")
            if str(r.get("action", "")).strip().upper() in ("BUY", "SELL")]

    def _side(action):
        side = [r for r in rows if str(r.get("action", "")).strip().upper() == action]
        names = sorted({str(r.get("ticker", "")).strip().upper() for r in side} - {""})
        return names, abs(float(today_trade_cash_delta(side)))

    out["gap_buy_tickers"], out["gap_buy_delta"] = _side("BUY")
    out["gap_sell_tickers"], out["gap_sell_delta"] = _side("SELL")
    return out


def account_cash_unknown_sentence(tickers, delta, fmt_usd=None) -> "str | None":
    """The 💰 Account caption sentence for the UNKNOWN set, or None when there
    are no tickers. These rows have no fill time the app can place against the
    sync (left blank, or an import), so the sync may already include them.
    `fmt_usd(v)` formats the dollar amount (the page passes its privacy mask);
    the default is a raw `$` figure, which the caller must escape for Streamlit
    markdown. The "(about $X)" part is left out when the set nets to under a
    dollar."""
    names = [str(t) for t in (tickers or []) if str(t).strip()]
    if not names:
        return None
    many = len(names) > 1
    amount = ""
    if delta is not None and round(abs(float(delta))) >= 1:
        usd = abs(float(delta))
        amount = f" (about {fmt_usd(usd) if fmt_usd else f'${usd:,.0f}'})"
    return (f"{', '.join(names)}{amount} {'have' if many else 'has'} no fill "
            f"time the app can place against this sync (left blank, or an "
            f"import), so the figures above may already include "
            f"{'them' if many else 'it'}.")

"""
A pre-split BUY logged with a date AFTER the split's ex-date (M3a, SplitPreBuyDatedAfterEx).

docs/plans/m3-history.md. `split_basis.by_ticker` sets a position's `start` to the ET date of
its first BUY, and `split_basis.pending` keeps only the Yahoo splits dated on or after it. A
BUY that was really made before the split but is logged with a date after the ex-date
therefore reads as already split: no flag, the cost reads N x high (a false loss and false
deterioration calls). Two decisions, both pure (no I/O, no clock, no streamlit, no db):

  * `pre_split_price`    S1, at log time: the typed price is outside the trade date's range
                         but inside that range x the ratio of a Yahoo split just before the
                         date, so the confirm card can name the split (a tick, never a block).
  * `pending_pre_start`  S2, on the split card: when `split_basis.pending` found nothing and
                         the holdings match the journal, a Yahoo split just before the
                         position's start is flagged ONLY on broker evidence: a complete
                         Robinhood snapshot taken on or after the ex-date showing the
                         journal's shares x the ratio (a real post-split buy shows the
                         journal's own shares, so it can't flag).

The window is `SPLIT_PRE_START_WINDOW_DAYS` calendar days: (end - W, end] for S1 and
(start - W, start) for S2, the low end exclusive in both so the two read the same way.
A split ON the trade date counts for S1 (that day's own bar is already on the new basis);
for S2 a split on `start` is not here (a tie with `start` is already pending). The ex-date is
the split index's own wall date (`split_detector._index_date`), the same in EST and EDT.
An unreadable ex-date, snapshot or price is "unchecked", never a silent clean.
"""

import math as _math
from datetime import date as _date, timedelta as _timedelta

import pandas as pd

from stock_analyzer import split_basis as _sb
from stock_analyzer import split_detector as _sd
from stock_analyzer import trade_time as _trade_time
from stock_analyzer.constants import (BROKER_DRIFT_SHARE_TOL, SPLIT_BASIS_SHARE_AGREE_FLOOR_SH,
                                      SPLIT_PRE_START_WINDOW_DAYS, SPLIT_PREVIEW_RATIO_REL_TOL,
                                      TRADE_LOG_PRICE_BAND_TOL_PCT)

STATE_MATCH = "match"
STATE_NO = "no"
STATE_UNCHECKED = "unchecked"
STATE_FLAG = "flag"
STATE_NONE = "none"

BASIS_REASON = "pre_start"

# A cumulative ratio this close to 1 is not a split (the detector's own "no meaningful split").
_MEANINGFUL = 0.01


def _num(v):
    """`v` as a finite float, or None (bool is not a number here)."""
    if isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if _math.isfinite(f) else None


def _tkr(v) -> str:
    return str(v if v is not None else "").strip().upper()


def _as_day(v):
    """A plain `date`, or None (a datetime is not accepted: callers pass wall dates)."""
    if isinstance(v, _date) and not hasattr(v, "hour"):
        return v
    return None


def splits_in_window(splits, end_day, window_days, *, include_end: bool):
    """The splits whose ex-date d (the index's wall date) is in the window ending at `end_day`:
    `end_day - window_days < d <= end_day` with `include_end=True` (S1),
    `end_day - window_days < d < end_day` with `include_end=False` (S2). The low end is
    exclusive in both.

    A zero, negative or non-finite ratio is not a split and is ignored. A real split whose
    date can't be read returns None (unchecked): never silently skipped. None / not a Series
    / an unusable `end_day` also return None. An empty Series is a readable "no splits"."""
    end = _as_day(end_day)
    if end is None or not isinstance(splits, pd.Series):
        return None
    try:
        low = end - _timedelta(days=int(window_days))
    except (TypeError, ValueError, OverflowError):
        return None
    keep = []
    for ix, v in zip(splits.index, splits.values):
        r = _num(v)
        if r is None or r <= 0:
            keep.append(False)            # not a split
            continue
        d = _sd._index_date(ix)
        if d is None:
            return None
        keep.append(low < d and (d <= end if include_end else d < end))
    return splits[keep]


def _latest_date(window: pd.Series):
    return max(_sd._index_date(ix) for ix in window.index)


def _bar(bar):
    """`{"low", "high"}` as floats when finite, positive and ordered, else None."""
    if not isinstance(bar, dict):
        return None
    lo, hi = _num(bar.get("low")), _num(bar.get("high"))
    if lo is None or hi is None or lo <= 0 or hi <= 0 or lo > hi:
        return None
    return {"low": lo, "high": hi}


def _s1(state, ratio=None, split_date=None):
    return {"state": state, "ratio": ratio,
            "ratio_str": _sd.ratio_label(ratio) if ratio is not None else None,
            "split_date": split_date}


def pre_split_price(price, bar, splits, trade_date,
                    window_days=SPLIT_PRE_START_WINDOW_DAYS) -> dict:
    """S1: does a typed price that sits outside the trade date's range match that range on
    the share basis from BEFORE a split just ahead of the date?

    `bar` = {"low", "high"} of the trade date's bar (post-split basis, as
    `trade_entry_checks.bar_for_price_check` returns it); `splits` = the ticker's Yahoo splits
    (a Series; None = couldn't read). r = the cumulative ratio of the splits in
    (trade_date - window, trade_date]. The band is the one `trade_entry_checks.price_band_finding`
    uses (low x (1 - tol), high x (1 + tol), tol = `TRADE_LOG_PRICE_BAND_TOL_PCT`, 6 dp) scaled
    by r, so a reverse split (r < 1) works the same way.

    -> {"state": "match" | "no" | "unchecked", "ratio": r | None, "ratio_str": "2:1" | None,
        "split_date": the latest window ex-date | None}.
    "no": no split in the window, or r within 1% of 1, or the price outside the scaled band.
    "unchecked": splits unreadable (None / an unreadable ex-date), or the bar / price unusable."""
    px = _num(price)
    b = _bar(bar)
    if px is None or px <= 0 or b is None:
        return _s1(STATE_UNCHECKED)
    window = splits_in_window(splits, _as_day(trade_date), window_days, include_end=True)
    if window is None:
        return _s1(STATE_UNCHECKED)
    if window.empty:
        return _s1(STATE_NO)
    r = _sd.cumulative_ratio(window)
    if not _math.isfinite(r) or r <= 0 or abs(r - 1.0) < _MEANINGFUL:
        return _s1(STATE_NO)
    tol = TRADE_LOG_PRICE_BAND_TOL_PCT / 100.0
    band_lo = round(b["low"] * (1.0 - tol), 6)
    band_hi = round(b["high"] * (1.0 + tol), 6)
    ok = round(band_lo * r, 6) <= round(px, 6) <= round(band_hi * r, 6)
    return _s1(STATE_MATCH if ok else STATE_NO, r, _latest_date(window))


def _s2(state, window=None, broker=None, journal=None, start=None, captured=None):
    return {"state": state,
            "splits": window if (state == STATE_FLAG and window is not None) else pd.Series(dtype=float),
            "broker_shares": broker, "journal_shares": journal, "start": start,
            "captured": captured}


def _instant(v):
    """`v` as a tz-aware UTC pandas Timestamp (parsed as the replay parses `traded_at`: UTC
    ISO8601), or None when it can't be read."""
    if v is None:
        return None
    try:
        ts = pd.to_datetime(v, utc=True, errors="coerce", format="ISO8601")
    except Exception:
        return None
    return None if ts is None or pd.isna(ts) else ts


def _row_day(v):
    """A pending-import row's `trade_date` as a `date`, or None when it can't be read."""
    if isinstance(v, _date):
        return v.date() if hasattr(v, "hour") else v
    if isinstance(v, str):
        try:
            return _date.fromisoformat(v.strip()[:10])
        except ValueError:
            return None
    return None


def _pending_blocks(pending_imports, ticker, start) -> bool:
    """True when an unconfirmed Robinhood fill could already be in the broker's count but not
    in the journal: `pending_imports` is None (couldn't read), or any status-"pending" row
    (a row with no status key counts) of this ticker is dated on or after `start`, or has a
    `trade_date` that can't be read. A row of another ticker, a logged / dismissed row, or a
    row dated before `start` (e.g. the pre-split fill itself, still unlinked) does not block."""
    if not isinstance(pending_imports, (list, tuple)):
        return True
    tk = _tkr(ticker)
    for row in pending_imports:
        if not isinstance(row, dict) or _tkr(row.get("ticker")) != tk:
            continue
        status = row.get("status")
        if status is not None and str(status).strip().lower() != "pending":
            continue
        d = _row_day(row.get("trade_date"))
        if d is None or d >= start:
            return True
    return False


def cache_keys(today, broker_snapshot) -> tuple:
    """The two session-state keys Home caches its split check under, and Risk Analysis reads:
    (flags, unchecked tickers). The key carries the broker snapshot's `captured_at`, so a name
    whose check couldn't run is re-checked when a new snapshot lands, not on every rerun. Both
    start with `_split_check_`, which Apply's cache clear matches."""
    cap = broker_snapshot.get("captured_at") if isinstance(broker_snapshot, dict) else None
    key = f"_split_check_{today}_{cap if cap else 'none'}"
    return key, key + "_unchecked"


def pending_pre_start(ticker, basis_t, splits, broker_snapshot, pending_imports=None,
                      window_days=SPLIT_PRE_START_WINDOW_DAYS) -> dict:
    """S2: a split just before the position's first BUY, flagged on broker evidence.

    Consulted only when `split_basis.pending` returned empty AND the holdings match the
    journal. `basis_t` is the ticker's `split_basis.by_ticker` entry (needs a `start` date and
    `shares` > 0, else "none"). The window splits are those with an ex-date in
    (start - window, start). "flag" needs ALL of:

      * `broker_snapshot` is a dict with `all_accounts_ok` True and `positions` a dict holding
        the ticker (upper-cased key), captured on an ET date on or after the latest window
        ex-date (anything missing, partial, older or unreadable is "unchecked");
      * the snapshot was captured STRICTLY after `basis_t["last_trade_at"]` (the journal's
        latest row of the ticker, UTC; `split_basis.by_ticker`): the broker lane writes the
        snapshot only a few times a day, so a trade logged since leaves its count stale and a
        stale count can equal journal x ratio by coincidence (a real post-split position that
        was since sold down, or doubled on a reverse split). A missing / unreadable
        `last_trade_at` or `captured_at` is "unchecked";
      * no unconfirmed Robinhood fill can explain the count: `pending_imports` (the rows of
        `db.load_snaptrade_pending_imports_or_none()`; None = couldn't read, the DEFAULT, so
        every real caller must pass it) is "unchecked" when None, or when a still-pending row
        of this ticker is dated on or after the position's start or has an unreadable date;
      * the broker's shares b are NOT the journal's shares j (within `BROKER_DRIFT_SHARE_TOL`
        on 9-place rounding: equal is a real post-split buy, "none");
      * |b - j x r| <= max(`SPLIT_BASIS_SHARE_AGREE_FLOOR_SH`,
        `SPLIT_PREVIEW_RATIO_REL_TOL` x b), r = the window's cumulative ratio; else "none".

    -> {"state": "flag" | "none" | "unchecked", "splits": the window Series (empty unless
        flag), "broker_shares", "journal_shares", "start", "captured"}."""
    if not isinstance(basis_t, dict):
        return _s2(STATE_NONE)
    start = _as_day(basis_t.get("start"))
    j = _num(basis_t.get("shares"))
    if start is None or j is None or j <= 0:
        return _s2(STATE_NONE, start=start)
    window = splits_in_window(splits, start, window_days, include_end=False)
    if window is None:
        return _s2(STATE_UNCHECKED, journal=j, start=start)
    if window.empty:
        return _s2(STATE_NONE, journal=j, start=start)
    r = _sd.cumulative_ratio(window)
    if not _math.isfinite(r) or r <= 0 or abs(r - 1.0) < _MEANINGFUL:
        return _s2(STATE_NONE, journal=j, start=start)

    ex = _latest_date(window)
    snap = broker_snapshot
    if not isinstance(snap, dict) or snap.get("all_accounts_ok") is not True:
        return _s2(STATE_UNCHECKED, journal=j, start=start)
    positions = snap.get("positions")
    if not isinstance(positions, dict):
        return _s2(STATE_UNCHECKED, journal=j, start=start)
    b = _num(positions.get(_tkr(ticker)))
    captured = _trade_time.et_trade_date(snap.get("captured_at"))
    if b is None or captured is None or captured < ex:
        return _s2(STATE_UNCHECKED, journal=j, start=start, captured=captured)
    cap_at, last_at = _instant(snap.get("captured_at")), _instant(basis_t.get("last_trade_at"))
    if cap_at is None or last_at is None or not cap_at > last_at:
        return _s2(STATE_UNCHECKED, journal=j, start=start, captured=captured)
    if _pending_blocks(pending_imports, ticker, start):
        return _s2(STATE_UNCHECKED, journal=j, start=start, captured=captured)

    if not _sb._differs(b, j, BROKER_DRIFT_SHARE_TOL):
        return _s2(STATE_NONE, journal=j, start=start, broker=b, captured=captured)
    if abs(b - j * r) <= max(SPLIT_BASIS_SHARE_AGREE_FLOOR_SH, SPLIT_PREVIEW_RATIO_REL_TOL * b):
        return _s2(STATE_FLAG, window, broker=b, journal=j, start=start, captured=captured)
    return _s2(STATE_NONE, journal=j, start=start, broker=b, captured=captured)


# ── wording (plain text, no `$`) ─────────────────────────────────────────────

def _shares(n) -> str:
    return f"{n:g}"


def card_line(flag) -> str:
    """The extra line on a split card raised by `pending_pre_start` (`basis_reason`
    "pre_start"); "" for any other flag or one missing a field."""
    if not isinstance(flag, dict) or flag.get("basis_reason") != BASIS_REASON:
        return ""
    start, ex = _as_day(flag.get("position_start")), _as_day(flag.get("split_date"))
    b, j = _num(flag.get("pre_start_broker_shares")), _num(flag.get("pre_start_journal_shares"))
    ratio_str = flag.get("ratio_str")
    if start is None or ex is None or b is None or j is None or not ratio_str:
        return ""
    tk = _tkr(flag.get("ticker"))
    return (f"Your journal's first {tk} buy is dated {_sb._day_text(start)}, after this "
            f"split's ex-date ({_sb._day_text(ex)}), but Robinhood holds {_shares(b)} shares, "
            f"{_shares(j)} \u00d7 {ratio_str}: that buy was most likely made before the split. "
            "Apply records the split; the buy keeps its logged date.")


def apply_note(flag) -> str:
    """The one-line note near Apply for a "pre_start" flag: the past daily account figures
    keep the old share count until Apply. "" for any other flag."""
    if not isinstance(flag, dict) or flag.get("basis_reason") != BASIS_REASON:
        return ""
    start = _as_day(flag.get("position_start"))
    if start is None:
        return ""
    return (f"Past daily account figures from {_sb._day_text(start)} until you Apply keep "
            "the old share count.")


def unchecked_caption(tickers) -> str:
    """The couldn't-check line for names `pending_pre_start` read as "unchecked"; "" for none."""
    ts = sorted({_tkr(t) for t in (tickers or []) if _tkr(t)})
    if not ts:
        return ""
    return (f"Couldn't check {', '.join(ts)} for a split just before its position began: "
            "no complete Robinhood snapshot taken after both the split and your latest trade "
            "in the name, or a Robinhood fill is still waiting in \U0001F4E5 Pending Imports.")

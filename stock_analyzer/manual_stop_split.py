"""Gate module: a manual stop set BEFORE a stock split is read in pre-split units
(R5 C9a/C9b, ManualStopSplit; docs/plans/r5-c9-manual-stop-split.md).

`manual_stops.stop_price` is the number the owner typed, in the share prices of the day
they set it. Apply Adjustment rewrites holdings and the journal but never that stop, and
the automatic stop is built from Yahoo's split-adjusted history, so after a 2:1 split the
old (twice too high) manual stop beat the automatic one and read as a false breach. The
fix is on the READ side: every surface sees the stop divided by the splits that happened
after it was set, with a visible line saying so.

Pure (no streamlit, no I/O, never raises); the app and the headless engine both screen
through here, so they cannot disagree:

  base_date(row) -> date | None
      the ET date of `set_at` (`trade_time.et_trade_date`: a naive value reads as UTC),
      or `split_adjusted_through` when that is the same day or later (a C9c column the
      loader doesn't select yet; absent / malformed reads as None). None = unreadable.
  adjustment(row, splits, today) -> {"status": "clean" | "adjusted" | "unchecked", ...}
      the Yahoo splits with base < ex-date <= today count (the ex-date is inclusive on the
      post-split side: a stop set ON the ex-date is not adjusted; a split dated after
      today is ignored). Read price = stop_price / the product of the counted ratios,
      floored to the cent (a reverse split multiplies). Unchecked when `splits` is None
      (the read failed / wasn't fetched), `set_at` can't be read, a counted split's date
      or ratio can't be read, or the adjusted stop would be under one cent: the stop is
      then used as saved and a warning line says so (an undatable split is NOT kept and
      guessed at, because keeping it would cut the stop on a guess).
  screen(manual_stops, splits_by_ticker, today) -> {"stops", "adjusted", "unchecked"}
      `stops` is a NEW dict (the input is never mutated): None in -> None out (the table
      couldn't be read), {} -> {}. An adjusted row keeps every other key and adds
      `split_adjusted_from` (the saved price), `split_ratio` and `split_ex_date`.
      `adjusted` / `unchecked` are lists of row dicts sorted by ticker.
  screen_with_fetcher(manual_stops, fetcher, today)
      fetches only the tickers with a manual stop through `fetcher(ticker, since)` (a
      Series, None = couldn't read; an exception counts as None, for that ticker only).
  home_markdown(row) / plain_line(row) / unchecked_line(row) / write_values(row)

No threshold lives here: "counted" is a date comparison, not a policy value.
"""
from __future__ import annotations

import math
from datetime import date, datetime

import pandas as pd

from stock_analyzer import split_detector, trade_time

CLEAN = "clean"
ADJUSTED = "adjusted"
UNCHECKED = "unchecked"

# Why a row is unchecked (the wording in `_WHY`).
WHY_READ = "read"           # the split data didn't load (None) / wasn't fetched
WHY_SET_AT = "set_at"       # the date the stop was set can't be read
WHY_DATE = "date"           # a split's date can't be read
WHY_RATIO = "ratio"         # a split's ratio can't be read
WHY_PRICE = "price"         # the adjusted stop would round to under one cent

_WHY = {
    WHY_READ: "the split data didn't load",
    WHY_SET_AT: "the date you set it couldn't be read",
    WHY_DATE: "a split's date couldn't be read",
    WHY_RATIO: "a split's ratio couldn't be read",
    WHY_PRICE: "the adjusted stop would be under one cent",
}


def _num(v) -> float | None:
    if isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return x if math.isfinite(x) else None


def _as_date(v) -> date | None:
    """A date from a date / datetime / ISO string, else None (never raises)."""
    try:
        if v is None:
            return None
        if v is pd.NaT:
            return None           # NaT is a datetime subclass; it is not a date
        if isinstance(v, datetime):
            return v.date()
        if isinstance(v, date):
            return v
        if isinstance(v, str) and v.strip():
            return date.fromisoformat(v.strip()[:10])
    except (TypeError, ValueError):
        return None
    return None


def base_date(row) -> date | None:
    """See the module docstring. None when `set_at` can't be read."""
    try:
        if not isinstance(row, dict):
            return None
        set_d = trade_time.et_trade_date(row.get("set_at"))
        if set_d is None:
            return None
        thr = _as_date(row.get("split_adjusted_through"))
        return thr if thr is not None and thr >= set_d else set_d
    except Exception:
        return None


def _cents(x: float) -> int:
    """`x` floored to a whole cent count (the 6-decimal round absorbs float noise, so
    100 / 0.1 is 10000 cents, not 9999)."""
    return int(math.floor(round(x * 100.0, 6)))


def _unchecked(why: str) -> dict:
    return {"status": UNCHECKED, "reason": why}


def adjustment(row, splits, today) -> dict:
    """See the module docstring. Never raises (an internal fault reads as unchecked)."""
    try:
        return _adjustment(row, splits, today)
    except Exception:
        return _unchecked(WHY_READ)


def _adjustment(row, splits, today) -> dict:
    saved = _num(row.get("stop_price")) if isinstance(row, dict) else None
    if saved is None or not saved > 0:
        return {"status": CLEAN}          # no usable stop: nothing to rescale
    base = base_date(row)
    if base is None:
        return _unchecked(WHY_SET_AT)
    if not isinstance(splits, pd.Series):
        return _unchecked(WHY_READ)
    if splits.empty:
        return {"status": CLEAN}
    today_d = _as_date(today)
    if today_d is None:
        return _unchecked(WHY_READ)
    product, latest, n = 1.0, None, 0
    after = split_detector.splits_after(splits, base)      # strictly after the base date
    for ix, v in zip(after.index, after.values):
        d = split_detector._index_date(ix)
        if d is None:
            return _unchecked(WHY_DATE)    # an undatable split: never guessed at
        if d > today_d:
            continue                       # not in effect yet
        r = _num(v)
        if r is None or not r > 0:
            return _unchecked(WHY_RATIO)
        product *= r
        n += 1
        latest = d if latest is None or d > latest else latest
    if n == 0 or abs(product - 1.0) < 1e-9:
        return {"status": CLEAN}
    cents = _cents(saved / product)
    if cents < 1:
        return _unchecked(WHY_PRICE)
    return {"status": ADJUSTED, "saved": saved, "price": cents / 100.0, "ratio": product,
            "ratio_str": split_detector.ratio_label(product), "ex_date": latest,
            "n_splits": n}


def _lookup(splits_by_ticker, ticker):
    if not isinstance(splits_by_ticker, dict):
        return None
    if ticker in splits_by_ticker:
        return splits_by_ticker[ticker]
    return splits_by_ticker.get(str(ticker).strip().upper())


def screen(manual_stops, splits_by_ticker, today) -> dict:
    """See the module docstring. Never raises: an internal fault leaves every stop as
    saved and lists every ticker as unchecked."""
    try:
        return _screen(manual_stops, splits_by_ticker, today)
    except Exception:
        return _fail_closed(manual_stops)


def _fail_closed(manual_stops) -> dict:
    try:
        if not isinstance(manual_stops, dict):
            return {"stops": None, "adjusted": [], "unchecked": []}
        un = []
        for t in sorted(manual_stops, key=str):
            r = manual_stops[t]
            sv = _num(r.get("stop_price")) if isinstance(r, dict) else None
            un.append({"status": UNCHECKED, "reason": WHY_READ, "ticker": str(t), "saved": sv})
        return {"stops": {t: (dict(r) if isinstance(r, dict) else r)
                          for t, r in manual_stops.items()},
                "adjusted": [], "unchecked": un}
    except Exception:
        return {"stops": manual_stops, "adjusted": [], "unchecked": []}


def _screen(manual_stops, splits_by_ticker, today) -> dict:
    if manual_stops is None or not isinstance(manual_stops, dict):
        return {"stops": None, "adjusted": [], "unchecked": []}
    stops: dict = {}
    adjusted: list = []
    unchecked: list = []
    for t in sorted(manual_stops, key=str):
        row = manual_stops[t]
        if not isinstance(row, dict):
            stops[t] = row
            continue
        res = adjustment(row, _lookup(splits_by_ticker, t), today)
        new_row = dict(row)
        if res["status"] == ADJUSTED:
            new_row["stop_price"] = res["price"]
            new_row["split_adjusted_from"] = res["saved"]
            new_row["split_ratio"] = res["ratio"]
            new_row["split_ex_date"] = res["ex_date"]
            adjusted.append({**res, "ticker": str(t)})
        elif res["status"] == UNCHECKED:
            unchecked.append({**res, "ticker": str(t), "saved": _num(row.get("stop_price"))})
        stops[t] = new_row
    return {"stops": stops, "adjusted": adjusted, "unchecked": unchecked}


def screen_with_fetcher(manual_stops, fetcher, today) -> dict:
    """`screen` with the splits fetched here: `fetcher(ticker, since)` once per ticker
    that has a manual stop with a readable `set_at` (`since` = its `base_date`). A
    fetcher that raises or returns something that is not a Series marks only that ticker
    unchecked. Never raises."""
    try:
        if not isinstance(manual_stops, dict):
            return _screen(manual_stops, {}, today)
        by_ticker: dict = {}
        for t, row in manual_stops.items():
            try:
                since = base_date(row)
                by_ticker[t] = fetcher(str(t).strip().upper(), since) if since is not None else None
            except Exception:
                by_ticker[t] = None
        return _screen(manual_stops, by_ticker, today)
    except Exception:
        return _fail_closed(manual_stops)


# ── text ─────────────────────────────────────────────────────────────────────
def _usd(x) -> str:
    v = _num(x)
    return f"${v:.2f}" if v is not None else "an unknown price"


def _mon_d(d) -> str:
    dd = _as_date(d)
    return f"{dd.strftime('%b')} {dd.day}" if dd is not None else "an unknown date"


def _adjusted_text(row: dict, bold: bool) -> str:
    t = f"**{row.get('ticker')}**" if bold else f"{row.get('ticker')}"
    if int(row.get("n_splits") or 1) > 1:
        what = (f"{row['n_splits']} stock splits (a combined {row.get('ratio_str')}, "
                f"the latest on {_mon_d(row.get('ex_date'))})")
    else:
        what = f"the {row.get('ratio_str')} split on {_mon_d(row.get('ex_date'))}"
    return (f"{t}: your manual stop of {_usd(row.get('saved'))} was set before {what}; "
            f"it is read as {_usd(row.get('price'))} in today's share prices.")


def _unchecked_text(row: dict, bold: bool) -> str:
    t = f"**{row.get('ticker')}**" if bold else f"{row.get('ticker')}"
    why = _WHY.get(row.get("reason"), _WHY[WHY_READ])
    return (f"{t}: your manual stop couldn't be checked for a stock split ({why}), so it is "
            f"used as saved ({_usd(row.get('saved'))}); if this stock split after you set "
            "it, the stop may be wrong.")


def home_markdown(row) -> str:
    """The Home notice for one `adjusted` / `unchecked` row (Streamlit markdown: `$`
    escaped once). "" for anything else."""
    from stock_analyzer.young_holding_stop import md_dollars
    try:
        if not isinstance(row, dict):
            return ""
        if row.get("status") == ADJUSTED:
            return md_dollars(_adjusted_text(row, True))
        if row.get("status") == UNCHECKED:
            return md_dollars(_unchecked_text(row, True))
    except Exception:
        pass
    return ""


def plain_line(row) -> str:
    """The same line as plain text (no markdown, no backslashes) for the 08:00 email /
    engine notes. "" unless `row` is an `adjusted` row."""
    try:
        if isinstance(row, dict) and row.get("status") == ADJUSTED:
            return _adjusted_text(row, False)
    except Exception:
        pass
    return ""


def unchecked_line(row) -> str:
    """The plain-text warning for an `unchecked` row; "" for anything else."""
    try:
        if isinstance(row, dict) and row.get("status") == UNCHECKED:
            return _unchecked_text(row, False)
    except Exception:
        pass
    return ""


def write_values(row) -> dict | None:
    """What C9c's compare-and-set write needs for one `adjusted` row: {"ticker",
    "expected_price" (the saved price the write must still find), "new_price",
    "adjusted_through" (the latest counted ex-date)}. None for any other row. Pure."""
    try:
        if not isinstance(row, dict) or row.get("status") != ADJUSTED:
            return None
        return {"ticker": row.get("ticker"), "expected_price": row["saved"],
                "new_price": row["price"], "adjusted_through": row["ex_date"]}
    except Exception:
        return None

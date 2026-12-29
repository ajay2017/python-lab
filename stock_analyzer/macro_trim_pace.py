"""Gate module: one macro pre-event trim per event, net of the sales already logged (row
MacroTrimRepeatsAfterLog, S3 of the Act Today sell batch; owner decision Q1, 2026-12-29).

The Review list's macro pre-event trim (`daily_briefing._review_list` section 5) sizes
`MACRO_AFFECTED_TRIM_REDUCTION_PP` points of the book on the weakest affected holding whenever
the affected-sector exposure is over the trim threshold and a HIGH-impact event is 1 to
`MACRO_IMMINENT_DAYS` calendar days away. Selling it did not clear the card: the exposure fell
by less than the threshold gap, so the next build sized a SECOND trim for the same event.

  One trim per event. Every SELL of an affected-sector name dated inside the event's window
  counts toward it, in dollars at the logged price, whatever its reason (a stop sale counts).
  Window  = the first NYSE session on or after (event date - MACRO_IMMINENT_DAYS calendar days)
            through today's session. A sale dated before the window already shows in the
            holdings the exposure was measured on, so it does not count even when logged late.
  Target  = pp/100 x (book + sold dollars): a sale does not shrink its own denominator.
  Result  FRESH  no counted sale: the card is built exactly as before.
          REST   the sales cover part of it: the trim is sized on the rest, and says so.
          DONE   the sales cover all of it: no trim, a WATCH that says why.
          UNREAD the journal (or a counted row) can't be read: today's full size plus a rider.

  window_start(event_date)                          -> date | None
  held_sector_map(port_df)                          -> {TICKER: sector}
  sales_in_window(trades_df, event_date, today, affected_sectors, held_sector_of) -> dict | None
  net(target_pp, book_value, sold)                  -> {"state", ...}
  rest_sentence(net, pp) / done_why(net, pp, event_head) / unread_rider(pp, target_dollars, ws)
  rest_under_share_why(net, pp, event_head, ticker, price)   REST whose rest is under one share
  memo_term(trades_df, today)                       the part of Home's synth memo key this reads

Pure: no streamlit, no I/O, inputs are never mutated; every public function fails toward the
UNREAD state (the full trim plus the rider), never toward a silent skip. The sector of a name
that is fully sold (it has left the holdings) comes from `portfolio.resolve_sector`. No `**` in
any text; the `$` in the sentences is safe because the Review card is one raw-HTML block.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta

import pandas as pd

from stock_analyzer import data
from stock_analyzer import portfolio
from stock_analyzer import risk_off_pace
from stock_analyzer import sold_today as _sold_today_mod
from stock_analyzer.constants import MACRO_IMMINENT_DAYS

FRESH = "fresh"
REST = "rest"
DONE = "done"
UNREAD = "unread"

_COLS = ("ticker", "action", "traded_at")
_MAX_STEPS = 10          # calendar steps forward to a trading day (plumbing, not a policy value)
_MEMO_EXTRA_DAYS = 7     # memo look-back beyond the window, so a late-logged sale still moves the key


def _norm(t) -> str:
    return str(t).strip().upper() if t is not None else ""


def _as_date(d):
    """A `date` from a date / datetime / Timestamp / ISO string, else None."""
    try:
        if isinstance(d, pd.Timestamp):
            return d.date()
        if isinstance(d, datetime):
            return d.date()
        if isinstance(d, date):
            return d
        if isinstance(d, str):
            return date.fromisoformat(d.strip()[:10])
    except (TypeError, ValueError):
        return None
    return None


def _pos(v):
    """A positive finite float, or None (NaN, <= 0, non-numeric, None)."""
    if v is None or isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) and x > 0 else None


def window_start(event_date):
    """The first NYSE session on or after `event_date` minus `MACRO_IMMINENT_DAYS` calendar days
    (the card shows from 1 to `MACRO_IMMINENT_DAYS` calendar days ahead). None for a non-date.
    Dates only: a DST change moves no window edge."""
    try:
        ev = _as_date(event_date)
        if ev is None:
            return None
        d = ev - timedelta(days=MACRO_IMMINENT_DAYS)
        for _ in range(_MAX_STEPS):
            if data.is_trading_day(d):
                return d
            d += timedelta(days=1)
        return None
    except Exception:   # noqa: BLE001 - never raises
        return None


def held_sector_map(port_df) -> dict:
    """{TICKER: Sector} over the holdings, so a sale is classed the way the exposure was measured.
    {} when the frame can't be read (every name then resolves through `resolve_sector`)."""
    try:
        if port_df is None or getattr(port_df, "empty", True):
            return {}
        if "Ticker" not in port_df.columns or "Sector" not in port_df.columns:
            return {}
        return {_norm(t): s for t, s in zip(port_df["Ticker"], port_df["Sector"])
                if _norm(t) and isinstance(s, str) and s.strip()}
    except Exception:   # noqa: BLE001
        return {}


def _sector_of(ticker, held_sector_of) -> str:
    s = None
    try:
        if isinstance(held_sector_of, dict):
            s = held_sector_of.get(ticker)
        elif callable(held_sector_of):
            s = held_sector_of(ticker)
    except Exception:   # noqa: BLE001
        s = None
    if isinstance(s, str) and s.strip():
        return s
    return portfolio.resolve_sector(ticker)


def sales_in_window(trades_df, event_date, today, affected_sectors, held_sector_of):
    """The SELLs that count toward this event's one pre-event trim, or None when they can't be
    read (UNREAD). See the module doc. `held_sector_of` = `held_sector_map(port_df)` (a dict) or a
    callable; a name it doesn't know resolves through `portfolio.resolve_sector`.

    A SELL counts when its session (`risk_off_pace.session_of` of its ET date: a Saturday-dated
    sale is Friday's) is in [window_start, today's session] and its sector is affected. Returns
    {"sold_dollars": float, "rows": [{"ticker", "shares", "session"}], "window_start": date}, rows
    merged per ticker (shares summed, session = the earliest). None for: not a frame; a ticker /
    action / traded_at column missing; a SELL that can't be dated or has no ticker while that
    could matter; a counted row whose shares or price can't be read. An empty frame has no sales."""
    try:
        if not isinstance(trades_df, pd.DataFrame):
            return None
        if any(c not in trades_df.columns for c in _COLS):
            return None
        ws = window_start(event_date)
        ts = risk_off_pace.session_of(_as_date(today))
        if ws is None or ts is None:
            return None
        affected = {str(s) for s in (affected_sectors or ())}
        if trades_df.empty:
            return {"sold_dollars": 0.0, "rows": [], "window_start": ws}
        _, dates = _sold_today_mod._et_trade_dates(trades_df)
        acts = trades_df["action"].astype(str).str.strip().str.upper()
        shares_col = trades_df["shares"] if "shares" in trades_df.columns else None
        price_col = trades_df["price"] if "price" in trades_df.columns else None
        total = 0.0
        merged: dict = {}
        for i, (t, a, d) in enumerate(zip(trades_df["ticker"], acts, dates)):
            if a != "SELL":
                continue
            tk = _norm(t) if not pd.isna(t) else ""
            sess = risk_off_pace.session_of(d) if not pd.isna(d) else None
            if sess is not None and not (ws <= sess <= ts):
                continue                      # dated outside the window: never counts
            if not tk:
                return None                   # can't tell its sector: unread
            if _sector_of(tk, held_sector_of) not in affected:
                continue
            if sess is None:
                return None                   # an affected name's sale that can't be dated: unread
            sh = _pos(shares_col.iloc[i]) if shares_col is not None else None
            px = _pos(price_col.iloc[i]) if price_col is not None else None
            if sh is None or px is None:
                return None
            total += sh * px
            row = merged.get(tk)
            if row is None:
                merged[tk] = {"ticker": tk, "shares": sh, "session": sess}
            else:
                row["shares"] += sh
                row["session"] = min(row["session"], sess)
        return {"sold_dollars": total, "rows": [merged[k] for k in sorted(merged)],
                "window_start": ws}
    except Exception:   # noqa: BLE001 - fail toward the full trim plus the rider
        return None


def net(target_pp, book_value, sold) -> dict:
    """The state of the event's one trim given `sold` (`sales_in_window`'s dict or None).
    {"state": UNREAD, "target_dollars": <the unnetted trim>} for None or unreadable inputs;
    {"state": FRESH} for no counted sale; otherwise DONE or REST with `sold_dollars`,
    `target_dollars` = pp/100 x (book + sold), `rows`, `window_start`, and (REST only)
    `remaining_pp` = what is left, as points of `book_value`."""
    try:
        pp = _pos(target_pp)
        bv = _pos(book_value)
        if pp is None or bv is None:
            return {"state": UNREAD, "target_dollars": None}
        unnetted = pp / 100.0 * bv
        if not isinstance(sold, dict):
            return {"state": UNREAD, "target_dollars": unnetted}
        sd = sold.get("sold_dollars")
        if isinstance(sd, bool) or not isinstance(sd, (int, float)) or not math.isfinite(sd):
            return {"state": UNREAD, "target_dollars": unnetted}
        if sd <= 0:
            return {"state": FRESH}
        target = pp / 100.0 * (bv + sd)
        remaining = target - sd
        _r = sold.get("rows")
        out = {"sold_dollars": float(sd), "target_dollars": target,
               "rows": list(_r) if isinstance(_r, list) else [],
               "window_start": sold.get("window_start")}
        if remaining <= 0:
            out["state"] = DONE
        else:
            out["state"] = REST
            out["remaining_pp"] = remaining / bv * 100.0
        return out
    except Exception:   # noqa: BLE001
        return {"state": UNREAD, "target_dollars": None}


def _iso(d) -> str:
    return d.isoformat() if isinstance(d, date) else "the window opened"


def _shares_txt(n) -> str:
    try:
        x = float(n)
    except (TypeError, ValueError):
        return "shares"
    return f"{x:g} share" + ("" if x == 1 else "s")


def _list_txt(rows) -> str:
    return ", ".join(f"{r.get('ticker')} {_shares_txt(r.get('shares'))}" for r in (rows or []))


def rest_sentence(net_, pp) -> str:
    """The sentence ended on a REST card: what already counts toward this event's one trim."""
    return (
        f"This is the rest of the {float(pp):.1f}-point pre-event trim: your sales of "
        f"affected-sector holdings since {_iso(net_.get('window_start'))} "
        f"({_list_txt(net_.get('rows'))}; ≈${net_.get('sold_dollars', 0.0):,.0f}) already "
        "count toward it, and one pre-event trim is sized per event."
    )


def done_why(net_, pp, event_head) -> str:
    """The WATCH why when the sales already cover this event's one trim."""
    return (
        f"No further pre-event trim before {event_head}: your sales of affected-sector "
        f"holdings since {_iso(net_.get('window_start'))} ({_list_txt(net_.get('rows'))}; "
        f"≈${net_.get('sold_dollars', 0.0):,.0f}) cover this event's one "
        f"{float(pp):.1f}-point pre-event trim (≈${net_.get('target_dollars', 0.0):,.0f})."
    )


def rest_under_share_why(net_, pp, event_head, ticker, price) -> str:
    """The WATCH why when REST's remaining dollars are under one share of the pick: the sales
    do not cover the whole trim, so this says what is left and why none is sized (the DONE text
    says "cover", which would contradict sold < target). Never raises: a bad input falls back to
    `done_why`'s text."""
    try:
        px = _pos(price)
        tk = _norm(ticker)
        sold = net_.get("sold_dollars")
        target = net_.get("target_dollars")
        if (px is None or not tk or isinstance(sold, bool) or isinstance(target, bool)
                or not isinstance(sold, (int, float)) or not isinstance(target, (int, float))
                or not math.isfinite(sold) or not math.isfinite(target)):
            raise ValueError("unreadable input")
        rest = target - sold
        if rest <= 0:
            raise ValueError("nothing left")
        return (
            f"No further pre-event trim before {event_head}: your sales of affected-sector "
            f"holdings since {_iso(net_.get('window_start'))} ({_list_txt(net_.get('rows'))}; "
            f"≈${sold:,.0f}) leave ≈${rest:,.0f} of this event's one {float(pp):.1f}-point "
            f"pre-event trim, under one share of {tk} (≈${px:,.0f}), so none is sized."
        )
    except Exception:   # noqa: BLE001 - never raises
        try:
            return done_why(net_, pp, event_head)
        except Exception:   # noqa: BLE001
            return f"No further pre-event trim before {event_head}."


def unread_rider(pp, target_dollars_unnetted, window_start_) -> str:
    """The conditional sentence on a full-size trim whose journal couldn't be read. `pp` is kept
    in the signature for the caller's symmetry with the other two sentences."""
    t = target_dollars_unnetted
    amount = f"≈${t:,.0f}" if isinstance(t, (int, float)) and math.isfinite(t) else "this trim's size"
    return (
        "The trade journal couldn't be read, so sales since "
        f"{_iso(window_start_)} aren't counted: if you already sold {amount} or more of "
        "affected-sector holdings since then, skip this trim."
    )


def memo_term(trades_df, today) -> tuple:
    """Home's synth-memo term: every SELL row (TICKER, session ISO, shares, price) whose session
    is within `MACRO_IMMINENT_DAYS + 7` calendar days of `today` through today, sorted, so a
    back-dated sale rebuilds the Brief. ("unread",) for a non-frame / missing columns; ("err",)
    on any exception. Never raises."""
    try:
        if not isinstance(trades_df, pd.DataFrame):
            return ("unread",)
        if any(c not in trades_df.columns for c in _COLS):
            return ("unread",)
        td = _as_date(today)
        if td is None:
            return ("err",)
        lo = td - timedelta(days=MACRO_IMMINENT_DAYS + _MEMO_EXTRA_DAYS)
        if trades_df.empty:
            return ()
        _, dates = _sold_today_mod._et_trade_dates(trades_df)
        acts = trades_df["action"].astype(str).str.strip().str.upper()
        shares_col = trades_df["shares"] if "shares" in trades_df.columns else None
        price_col = trades_df["price"] if "price" in trades_df.columns else None
        out = []
        for i, (t, a, d) in enumerate(zip(trades_df["ticker"], acts, dates)):
            if a != "SELL":
                continue
            sess = risk_off_pace.session_of(d) if not pd.isna(d) else None
            if sess is not None and not (lo <= sess <= td):
                continue
            tk = _norm(t) if not pd.isna(t) else ""
            out.append((tk, sess.isoformat() if sess is not None else "undated",
                        repr(shares_col.iloc[i]) if shares_col is not None else "none",
                        repr(price_col.iloc[i]) if price_col is not None else "none"))
        return tuple(sorted(out))
    except Exception:   # noqa: BLE001
        return ("err",)

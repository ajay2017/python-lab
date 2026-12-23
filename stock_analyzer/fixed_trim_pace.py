"""Gate module: a fixed-percent trim counts every net sale of the name since its last high, not
only today's (row FixedPctTrimRepeatsAfterLog, C2; docs/plans/fixed-pct-trim-repeats.md).

C1 (`fixed_trim_session`) nets the deterioration trim (25%) and the stop profit-lock trim against
the SELLs in today's sale window. A trim followed on Monday was still proposed again on Tuesday.
C2 widens the window: the sales since the name's last high count toward the same trim.

  Anchor      the deterioration peak session (`exit_advisor._peak_session`, in the assess_holding
              payload as `peak_session`) or the profit-lock "Stop HW Session" (the high close).
  Window      S = the anchor session, moved forward (never back) by
                - the latest split session in [anchor .. today]: sales before it are in pre-split
                  shares and are not counted (the card says so), S = the session after it;
                - the latest session in [S .. today] with a BUY whose count can't be read: it might
                offset anything, so the count restarts after it (S = the session after it).
              S past today's session = FRESH.
  Count       a floored running count r over the window sessions in date order, starting at 0:
              r = max(0, r + that session's net sold), net = SELL less BUY, fractions kept. A buy
              is netted against the sales BEFORE it, never against later ones (owner 2026-12-22 Q1,
              re-decided after the adversarial checks); a session whose buy takes r to 0 restarts
              the count after it ("since your ... buy"). A material add re-arms only by moving the
              anchor (`exit_advisor` decides it; this module has NO buy-size test). A SELL whose
              count can't be read is DONE_UNKNOWN: no further trim, and the line names that sale
              (owner 2026-12-22 Q2). r < 1 = FRESH. Otherwise the same arithmetic as C1
              (`fixed_trim_session.settle_count`): base = held + r, target = floor(base x pct /
              100), k = floor(target - r): k >= 1 REST, else DONE; k <= a fresh trim always. A
              window that still holds a netted buy says ", net of your buys".
  Fallback    exactly C1 (`fixed_trim_session.net`, today's wording) when the pace isn't wired,
              there is no anchor, the anchor is inside today's sale window, or the floored count
              before today's window is 0 (and no earlier sale is unread). A journal without a
              `shares` column gives no pace: with an earlier anchor the card stays (UNREAD, the
              since-rider) unless today's sale already covers the trim.
  Unread      a journal that can't be read, or an undatable row for the name, keeps the card with
              the rider "If you already sold T since its ... peak, count those shares toward this
              25% trim and sell only the rest (...)" when the anchor is before today's window.

No DB column (owner 2026-12-22): the anchors come from prices, the counts from the journal.

  read(trades_df, today) -> Pace | None     the journal's per-session flows, all dates
  net(ctx, ticker, held, pct, anchor, kind) -> {state, trim_shares, target, sold, when, rider,
                                                unknown_on, last_sold_on}
  since_phrase(kind, reason, d)             the window wording
  memo_term(trades_df, held_tickers, today) the part of Home's synth memo key this depends on

Pure: no streamlit, no I/O; never raises (a read it can't make gives the C1 result); inputs are
never mutated. No `$` or `**` in any text (escaping happens at render). No policy constant here:
the percent comes from the caller, `_EPS` is float plumbing.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta

import pandas as pd

from stock_analyzer import data
from stock_analyzer import fixed_trim_session as fts
from stock_analyzer import risk_off_pace as rop
from stock_analyzer import risk_off_session as ros
from stock_analyzer import sold_today as _sold_today_mod

REASON_ANCHOR = "anchor"
REASON_BUY = "buy"
REASON_SPLIT = "split"

_COLS = ("traded_at", "action", "ticker")


def _norm(t) -> str:
    return str(t).strip().upper() if t is not None else ""


def _is_num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _fmt(d: date) -> str:
    return ros._fmt_date(d)


class Pace:
    """The journal's per-session flows for one build (see `read`)."""
    __slots__ = ("flows", "bad", "splits", "today", "today_session", "win_first")

    def __init__(self, flows, bad, splits, today, today_session, win_first):
        self.flows = flows
        self.bad = bad
        self.splits = splits
        self.today = today
        self.today_session = today_session
        self.win_first = win_first


def read(trades_df, today):
    """The build's `Pace`, or None when the journal as a whole can't be read (not a frame, or a
    `traded_at` / `action` / `ticker` column missing; an empty frame reads fine). `flows` =
    {TICKER: {session: {"sold": n | None, "bought": n | None}}} over ALL journal rows dated on or
    before today's session (no lower bound), the cell rules of `risk_off_pace.trade_flows`
    (a count that can't be read is None and stays None for the cell). `bad` = the tickers with an
    undatable SELL / BUY / SPLIT row. `splits` = {TICKER: sorted split sessions}. Never raises."""
    try:
        if not isinstance(trades_df, pd.DataFrame):
            return None
        ts = rop.session_of(today)
        wf = rop.session_of(ros.sale_window(today)[0])
        if ts is None or wf is None:
            return None
        if trades_df.empty:
            return Pace({}, set(), {}, today, ts, wf)
        if any(c not in trades_df.columns for c in _COLS + ("shares",)):
            return None      # no `shares` column: no sale can be counted, so it is unread
        _, dates = _sold_today_mod._et_trade_dates(trades_df)
        acts = trades_df["action"].astype(str).str.upper()
        shares = trades_df["shares"]
        flows: dict = {}
        bad: set = set()
        splits: dict = {}
        for i, (t, a, d) in enumerate(zip(trades_df["ticker"], acts, dates)):
            is_flow = a in ("SELL", "BUY")
            is_split = "SPLIT" in a
            if not (is_flow or is_split) or pd.isna(t) or not str(t).strip():
                continue
            s = None if pd.isna(d) else rop.session_of(d)
            if s is None:
                bad.add(_norm(t))
                continue
            if s > ts:
                continue
            if is_split:
                splits.setdefault(_norm(t), set()).add(s)
                continue
            n = rop._count(shares.iloc[i])
            cell = flows.setdefault(_norm(t), {}).setdefault(s, {"sold": 0.0, "bought": 0.0})
            k = "sold" if a == "SELL" else "bought"
            cell[k] = rop.UNKNOWN if (n is rop.UNKNOWN or cell[k] is rop.UNKNOWN) else cell[k] + n
        return Pace(flows, bad, {t: sorted(v) for t, v in splits.items()}, today, ts, wf)
    except Exception:  # noqa: BLE001
        return None


def since_phrase(kind: str, reason: str, d) -> str:
    """The window wording: "since its Mon Dec 14 peak" (deterioration) / "since its Mon Dec 14
    high close" (profit-lock) for the anchor, "since your Wed Dec 16 buy", "since its Tue Dec 15
    split". The Sell-signal kind (its anchor IS the last material buy) reads "since your ... buy"
    for every reason but a split."""
    if reason == REASON_SPLIT:
        return f"since its {_fmt(d)} split"
    if reason == REASON_BUY or kind == fts.KIND_SELL_SIGNAL:
        return f"since your {_fmt(d)} buy"
    word = "high close" if kind == fts.KIND_PROFIT_LOCK else "peak"
    return f"since its {_fmt(d)} {word}"


def _anchor_date(anchor):
    """`anchor` (a date, a timestamp, an ISO string) as a date, or None."""
    try:
        if isinstance(anchor, pd.Timestamp):
            return anchor.date()
        if isinstance(anchor, datetime):
            return anchor.date()
        if isinstance(anchor, date):
            return anchor
        if isinstance(anchor, str) and anchor.strip():
            return date.fromisoformat(anchor.strip()[:10])
    except Exception:  # noqa: BLE001
        return None
    return None


def _next_session(d: date) -> date:
    """The first trading day after `d`."""
    n = d + timedelta(days=1)
    while not data.is_trading_day(n):
        n += timedelta(days=1)
    return n


def _out(state, trim_shares=None, target=None, sold=None, when=ros.TODAY, rider=None,
         unknown_on=None, last_sold_on=None) -> dict:
    return {"state": state, "trim_shares": trim_shares, "target": target, "sold": sold,
            "when": when, "rider": rider, "unknown_on": unknown_on, "last_sold_on": last_sold_on}


def _c1(ctx, ticker, held, pct, when, rider=None) -> dict:
    r = fts.net(ctx, ticker, held, pct)
    return _out(r["state"], r["trim_shares"], r["target"], r["sold"], when, rider)


def _since_rider(t, pct, kind, a_s) -> str:
    since = since_phrase(kind, REASON_ANCHOR, a_s)
    return (f"If you already sold {t} {since}, count those shares toward this {pct:.0f}% trim "
            "and sell only the rest (the trade journal couldn't be read to check).")


def net(ctx, ticker, held, pct, anchor, kind) -> dict:
    """Net a fixed-percent trim of `held` shares of `ticker` against the net sales since
    `anchor` (a date / ISO string / None). See the module doc. Returns {state, trim_shares,
    target, sold, when, rider, unknown_on}; `when` is the window phrase for the wording helpers,
    `rider` an extra sentence for the card (UNREAD, or a split that dropped earlier sales),
    `unknown_on` the latest session of a sale whose count can't be read (DONE_UNKNOWN).
    Never raises: an error is the C1 result."""
    try:
        return _net(ctx, ticker, held, pct, anchor, kind)
    except Exception:  # noqa: BLE001
        try:
            return _c1(ctx, ticker, held, pct, ros.TODAY)
        except Exception:  # noqa: BLE001
            return _out(fts.FRESH)


def _net(ctx, ticker, held, pct, anchor, kind) -> dict:
    t = _norm(ticker)
    a = _anchor_date(anchor)
    a_s = rop.session_of(a) if a is not None else None
    if not isinstance(ctx, fts.Ctx) or not ctx.wired:
        return _c1(ctx, ticker, held, pct, ros.TODAY)
    pace = ctx.pace
    p = fts._num(pct)
    if ctx.unread:
        wf = ctx.win_first if ctx.win_first is not None else (
            pace.win_first if pace is not None else None)
        if a_s is not None and wf is not None and a_s < wf and p is not None:
            return _out(fts.UNREAD, when=ctx.when, rider=_since_rider(t, p, kind, a_s))
        return _c1(ctx, ticker, held, pct, ctx.when)
    if pace is None and a_s is not None and p is not None and ctx.win_first is not None \
            and a_s < ctx.win_first:
        # the pace couldn't be read (a journal without a `shares` column): earlier sales can't be
        # counted. A sale today that already covers the trim stands (more sales only cover more);
        # anything else keeps the card with the since-rider, never a silent size
        c1 = fts.net(ctx, ticker, held, pct)
        if c1["state"] in (fts.DONE, fts.DONE_UNKNOWN):
            return _c1(ctx, ticker, held, pct, ctx.when)
        return _out(fts.UNREAD, when=ctx.when, rider=_since_rider(t, p, kind, a_s))
    if pace is None or a_s is None or a_s >= pace.win_first or p is None:
        return _c1(ctx, ticker, held, pct, ctx.when)
    if t in pace.bad:
        return _out(fts.UNREAD, when=ctx.when, rider=_since_rider(t, p, kind, a_s))

    ts = pace.today_session
    cells = pace.flows.get(t, {})
    start, reason, reason_date = a_s, REASON_ANCHOR, a_s
    split_rider = None
    sp_all = [x for x in pace.splits.get(t, []) if a_s <= x <= ts]
    if sp_all:
        sp = sp_all[-1]
        start, reason, reason_date = _next_session(sp), REASON_SPLIT, sp
        if any(c.get("sold") is None or c.get("sold") > 0
               for u, c in cells.items() if a_s <= u <= sp):
            split_rider = (f"Sales of {t} before its {_fmt(sp)} split aren't counted (they are in "
                           f"pre-split shares): if they already make up this {p:.0f}% trim, "
                           "skip it.")
    # a BUY whose count can't be read restarts the count (it might offset anything); a numeric
    # buy is netted below, against the sales before it only
    unk_buys = [u for u, c in cells.items() if start <= u <= ts
                and rop.net_of(c) == rop.BUY_UNKNOWN]
    if unk_buys:
        b = max(unk_buys)
        start, reason, reason_date = _next_session(b), REASON_BUY, b
    if start > ts:
        if reason == REASON_SPLIT:   # split today: sales before it are dropped, today's still net (C1 + rider)
            return _c1(ctx, ticker, held, pct, ctx.when, split_rider)
        return _out(fts.FRESH, when=since_phrase(kind, reason, reason_date), rider=split_rider)

    # floored running count: a buy is netted against the sales before it, never against later ones
    r = 0.0
    r_before_win = 0.0
    unknown_before_win = False
    unknown_sessions = []
    netted = False
    last_sold_on = None   # the latest counted session with a numeric sale (the Sell-signal done line)
    for u in sorted(x for x in cells if start <= x <= ts):
        c = cells[u]
        sold_n = c.get("sold")
        if _is_num(sold_n) and sold_n > 0:
            last_sold_on = u
        n = rop.net_of(c)
        if n == rop.SOLD_UNKNOWN:
            unknown_sessions.append(u)
            if u < pace.win_first:
                unknown_before_win = True
        elif _is_num(n):
            new = max(0.0, r + n)
            bought = c.get("bought")
            bought_any = _is_num(bought) and bought > 0
            if bought_any and new == 0.0:
                reason, reason_date, netted = REASON_BUY, u, False
            elif bought_any:
                netted = True
            r = new
        if u < pace.win_first:
            r_before_win = r
    if r_before_win == 0.0 and not unknown_before_win:
        return _c1(ctx, ticker, held, pct, ctx.when, split_rider)
    if unknown_sessions:
        u = max(unknown_sessions)
        return _out(fts.DONE_UNKNOWN, when=f"on {_fmt(u)}", rider=split_rider, unknown_on=u)
    since = since_phrase(kind, reason, reason_date) + (", net of your buys" if netted else "")
    h = fts._num(held)
    if r < 1 or h is None or h <= 0 or p <= 0:
        return _out(fts.FRESH, when=ctx.when, rider=split_rider)
    state, k, target = fts.settle_count(h, r, p)
    return _out(state, k, target, r, since, split_rider, last_sold_on=last_sold_on)


def memo_term(trades_df, held_tickers, today) -> tuple:
    """The part of Home's synth memo key this module's decision depends on: ("journal-unread",)
    when `trades_df` is None, ("err",) on any other failure; otherwise a sorted tuple of
    (TICKER, session_iso, action, shares_repr) for every SELL / BUY / SPLIT row of a held ticker,
    plus ("bad", sorted held tickers with an undatable row). A back-dated sale, buy or split moves
    it; a name not held doesn't. Never raises."""
    try:
        if trades_df is None:
            return ("journal-unread",)
        if not isinstance(trades_df, pd.DataFrame):
            return ("err",)
        held = {_norm(t) for t in (held_tickers or ())}
        if trades_df.empty:
            return (("bad", ()),)
        if any(c not in trades_df.columns for c in _COLS):
            return ("err",)
        _, dates = _sold_today_mod._et_trade_dates(trades_df)
        acts = trades_df["action"].astype(str).str.upper()
        shares = trades_df["shares"] if "shares" in trades_df.columns else None
        rows: list = []
        bad: set = set()
        for i, (t, a, d) in enumerate(zip(trades_df["ticker"], acts, dates)):
            if not (a in ("SELL", "BUY") or "SPLIT" in a) or pd.isna(t):
                continue
            tk = _norm(t)
            if tk not in held:
                continue
            s = None if pd.isna(d) else rop.session_of(d)
            if s is None:
                bad.add(tk)
                continue
            n = "nan"
            if shares is not None:
                try:
                    x = float(shares.iloc[i])
                    n = repr(x) if math.isfinite(x) else "nan"
                except (TypeError, ValueError):
                    n = "nan"
            rows.append((tk, s.isoformat(), a, n))
        return tuple(sorted(rows)) + (("bad", tuple(sorted(bad))),)
    except Exception:  # noqa: BLE001
        return ("err",)

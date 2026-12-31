"""Held-position stop that only moves up, built from COMPLETED sessions only.

WHY (finding #26, owner decision options 2+1, 2026-10-30)
---------------------------------------------------------
Today a held position's stop is `risk.atr_stop_loss` (last bar Close minus
ATR_STOP_MULT x ATR), rebuilt on every load from a frame that INCLUDES today's
partial bar, then `portfolio.protective_stop` maxes it with a gain-tier ratchet
floor chosen from the CURRENT gain. Two consequences: the ATR stop chases price
down (it can never be breached intraday; the cron compares a close against a
stop built from that same close), and each ratchet floor sits below its own
threshold (see `constants.STOP_RATCHET_LEVELS`) so it can never be breached
either.

THE RULE
--------
As-of date D (an ET `date`, always passed in; this module never reads the
clock). The level is fixed for the whole session D, because only sessions
dated < D enter it. Let E be the ET date the CURRENT holding episode began
(from the trade journal), and ATR_s the engine's own ATR through bar s
(`indicators.atr`, EWM span 14; same function `risk._atr_value` uses).

  entry anchor A   = first_buy_price / split_ratio - initial_mult x ATR at the
                     last completed bar before E (dropped, with a reason, if
                     the fill is outside the band [min(Low_E, prev_close),
                     max(High_E, prev_close)] widened by fill_tol_pct %, where
                     prev_close is the Close of the completed bar just before
                     the entry session: an extended-hours fill lands between
                     the prior close and the session; an unrecorded split
                     lands far outside both. Known residual: a forward split
                     nobody recorded, on a position bought near the bottom of
                     an entry-day gap-down of about the split factor (~49% for
                     2:1), would be accepted and give a false-tight anchor;
                     judged too rare to add a policy parameter, 2026-10-30)
  trailing T       = max over completed sessions s, max(E, trail_start) <= s < D
                     of (Close_s - trail_mult x ATR_s), only for sessions with
                     at least warmup_bars bars before them
  sticky ratchet   = avg_cost x (1 + mult) for the tier that the HIGHEST
                     completed close since max(E, trail_start, last_buy) earns,
                     where last_buy is the most recent BUY (any add) of the
                     episode. Because it keys off the high-water close, not
                     today's gain, the floor stays after price falls back, so a
                     breach of it is reachable. The window restarts at an add so a
                     pre-add peak is never paired with the post-add avg_cost
                     (which would put the floor above the price). Trailing T
                     deliberately does NOT reset on an add (owner decision open).

  auto stop        = max of the available components, rounded to cents ONLY at
                     the end. Ties on `binding`: ratchet > trailing > entry.

Warm-up: ATR is seeded at the completed bar exactly warmup_bars real trading
bars before E (the "origin"), every day, so the series is identical on a rolling
frame. If the frame doesn't reach the origin, basis is "partial".

Never a window max for an unknown episode: if the journal is unreadable, empty
for the ticker, or disagrees with the broker share count, the stop falls back
to the prior completed session's close minus max(initial_mult, trail_mult) x ATR (basis
"prior_session"); short or stale history yields basis "partial" (a lower bound).

INVARIANT: with no trade in between, the stop for D+1 >= the stop for D. It can
fall only on a full exit / new episode, an add that lowers avg_cost (the
ratchet floor), or a degraded basis (e.g. history that stops covering E), or a vendor
re-adjustment of past closes (dividend-adjusted closes are re-adjusted on every
ex-date). C3 must therefore feed SPLIT-adjusted, dividend-UNadjusted closes
(yfinance auto_adjust=False, the "Close" column).

NEVER alters entry stops (`risk.atr_stop_loss`, the fresh-entry `r["stop"]`).
UNWIRED as of 2026-10-30: nothing imports this module yet. All policy values
are explicit keyword parameters with NO defaults; no constants.py change here.
"""
from __future__ import annotations

import math
from datetime import date
from typing import Any

import numpy as np
import pandas as pd

from stock_analyzer import history_holes as _hh
from stock_analyzer.data import is_trading_day
from stock_analyzer.indicators import atr as _atr_series
from stock_analyzer.portfolio import manual_stop_wins

_ET = "America/New_York"
# Must match the default length of risk._atr_value (a default-arg literal there;
# a test pins the equality).
_ATR_LENGTH = 14


# ── bars ─────────────────────────────────────────────────────────────────────
def _et_dates(index: pd.Index) -> pd.DatetimeIndex:
    """Index -> tz-naive midnight timestamps of each bar's ET session date.
    tz-aware converts to ET first; tz-naive is taken as exchange-local dates."""
    idx = pd.DatetimeIndex(index)
    if idx.tz is not None:
        idx = idx.tz_convert(_ET).tz_localize(None)
    return idx.normalize()


def fill_in_band(fill, session_low, session_high, prev_close, tol_pct) -> bool:
    """Is a (split-adjusted) fill inside the session's range, widened to the prior
    close (extended-hours fills sit between the two) and by tol_pct % each side?
    session_low / session_high None (no bar for that session yet): the band is
    prev_close alone. Both missing: False. Never raises on None / NaN."""
    def _ok(x):
        try:
            return x is not None and not math.isnan(float(x))
        except (TypeError, ValueError):
            return False
    if not _ok(fill):
        return False
    have_session = _ok(session_low) and _ok(session_high)
    have_prev = _ok(prev_close)
    if not have_session and not have_prev:
        return False
    if have_session:
        lo_b, hi_b = float(session_low), float(session_high)
        if have_prev:
            lo_b, hi_b = min(lo_b, float(prev_close)), max(hi_b, float(prev_close))
    else:
        lo_b = hi_b = float(prev_close)
    lo = lo_b * (1 - tol_pct / 100.0)
    hi = hi_b * (1 + tol_pct / 100.0)
    return lo <= float(fill) <= hi


def completed_bars(df: pd.DataFrame, as_of: date) -> pd.DataFrame:
    """Bars whose ET session date < as_of, NaN-Close rows dropped, indexed by
    naive ET session date. A new frame; the input is not mutated. Today's
    partial bar (or a pre-market row dated as_of) can never enter."""
    if df is None or len(df) == 0:
        return pd.DataFrame(columns=["Open", "High", "Low", "Close"])
    out = df.copy()
    out.index = _et_dates(out.index)
    out = out[out.index < pd.Timestamp(as_of)]
    out = out[out["Close"].notna()]
    out = out.sort_index(kind="mergesort")  # stable: keep="last" = later input row
    out = out[~out.index.duplicated(keep="last")]
    return out


# ── episode ──────────────────────────────────────────────────────────────────
def _episode(status: str, reason: str, start=None, first_buy_price=None,
             split_ratio: float = 1.0, last_buy=None, journal_shares=None,
             holdings_shares=None, last_exit=None) -> dict:
    # journal_shares / holdings_shares: additive (SlidingStop C1), the two numbers
    # `episode_from_journal` compares against `shares_tol`; None when not known.
    # last_exit: additive (N1 C2b), the ET date of the last SELL that took the replayed
    # total to <= the tolerance (the full exit before the current episode); None when
    # the journal shows no earlier full exit.
    return {"status": status, "start": start, "first_buy_price": first_buy_price,
            "split_ratio": split_ratio, "reason": reason, "last_buy": last_buy,
            "journal_shares": journal_shares, "holdings_shares": holdings_shares,
            "last_exit": last_exit}


def _num_or_none(v) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def episode_from_journal(ticker: str, trades_df: pd.DataFrame | None,
                         holdings_shares: float, *, shares_tol: float) -> dict:
    """Replay the journal for one ticker and find the current holding episode.

    Columns used (db.py `_TRADE_COLS`): ticker, action (BUY / SELL / SPLIT),
    shares, price, traded_at, id. A SPLIT row's shares is the adjusted TOTAL
    (it overwrites the running total, as in db.py's rebuild and
    tax_advisor._build_open_lots). `trades_df is None` = journal unreadable,
    distinct from an empty frame = no history. Timestamps convert to ET BEFORE
    taking the date; imported trades are NOT shifted (they anchor at 16:00 ET).
    """
    held_sh = _num_or_none(holdings_shares)
    if trades_df is None:
        return _episode("unreadable", "trade journal could not be read",
                        holdings_shares=held_sh)
    if len(trades_df) == 0 or "ticker" not in trades_df.columns:
        return _episode("no_history", "no trade history for this ticker",
                        journal_shares=0.0, holdings_shares=held_sh)
    rows = trades_df[trades_df["ticker"].astype(str).str.upper().str.strip()
                     == str(ticker).upper().strip()].copy()
    if rows.empty:
        return _episode("no_history", "no trade history for this ticker",
                        journal_shares=0.0, holdings_shares=held_sh)

    rows["_ts"] = pd.to_datetime(rows["traded_at"], errors="coerce", utc=True,
                                 format="ISO8601")
    rows = rows.dropna(subset=["_ts"])
    sort_cols = ["_ts", "id"] if "id" in rows.columns else ["_ts"]
    rows = rows.sort_values(sort_cols, ascending=True)

    total = 0.0
    start: date | None = None
    last_buy: date | None = None
    seeded = False
    first_price: float | None = None
    ratio = 1.0
    last_exit: date | None = None
    for _, r in rows.iterrows():
        action = str(r.get("action", "")).upper()
        try:
            sh = float(r.get("shares") or 0)
            px = float(r.get("price") or 0)
        except (TypeError, ValueError):
            continue
        if sh <= 0 or not math.isfinite(sh):
            continue                  # HeldStopNanShares: a NaN / inf count would poison the total
        d = r["_ts"].tz_convert(_ET).date()
        if "SPLIT" in action:
            if total > shares_tol:
                ratio *= sh / total
                total = sh
            else:  # seeded from a SPLIT row: no known fill price
                total, start, last_buy, first_price, ratio = sh, d, d, None, 1.0
                seeded = True
        elif "BUY" in action:
            if total <= shares_tol:
                start, first_price, ratio = d, (px if px > 0 else None), 1.0
                seeded = False
            last_buy = d
            total += sh
        elif "SELL" in action:
            total -= sh
            if total <= shares_tol:
                total, start, last_buy, first_price, ratio = (
                    max(total, 0.0), None, None, None, 1.0)
                seeded = False
                last_exit = d

    if abs(total - float(holdings_shares)) > shares_tol:
        ep = _episode(
            "mismatch",
            f"journal nets {total:g} shares but holdings show {float(holdings_shares):g}",
            journal_shares=total, holdings_shares=held_sh, last_exit=last_exit)
        # R5 C2 (additive): what the replay saw, under NEW names on purpose. `start`
        # stays None so held_stop_floor and `_episode_view` (which read it) are unchanged
        # on a mismatch; `held_stop_wiring._mismatch_buy_day` reads these three only.
        ep["journal_start"] = start
        ep["journal_first_buy_price"] = first_price
        ep["journal_split_ratio"] = ratio
        return ep
    if start is None:
        return _episode("no_history", "journal shows no open position",
                        journal_shares=total, holdings_shares=held_sh,
                        last_exit=last_exit)
    return _episode("ok", "seeded from a SPLIT row" if seeded else "",
                    start=start, first_buy_price=first_price,
                    split_ratio=ratio, last_buy=last_buy,
                    journal_shares=total, holdings_shares=held_sh,
                    last_exit=last_exit)


# ── history sizing ───────────────────────────────────────────────────────────
_PERIOD_DAYS = (("1y", 366), ("2y", 732), ("5y", 1830))


def _first_date_naive(value) -> pd.Timestamp | None:
    """date / naive Timestamp / tz-aware Timestamp -> naive midnight ET date
    (tz-aware converts to ET first, as `_et_dates`)."""
    if value is None or pd.isna(value):
        return None
    ts = pd.Timestamp(value)
    if ts.tzinfo is not None:
        ts = ts.tz_convert(_ET).tz_localize(None)
    return ts.normalize()


def history_period_needed(df_first_date, episode_start, trail_start,
                          warmup_bars: int, *, as_of: date) -> str | None:
    """None when the frame already reaches back to the episode start minus the
    warm-up (warmup_bars x 1.05 + 10 business days: BDay ignores NYSE holidays,
    hence the slack); trail_start never shrinks the need. Else the smallest of "1y" / "2y" / "5y" / "max" that covers it.

    `as_of` is a keyword the spec's four positionals lack: a fetch period is
    relative to "now", so the caller must say which day that is.
    """
    if episode_start is None:
        return None
    # Sized to the EPISODE start (not max(E, trail_start)): the entry anchor and
    # the ATR origin both sit before E regardless of trail_start. trail_start is
    # kept in the signature for callers; it can't shrink the need.
    anchor = pd.Timestamp(episode_start)
    first = _first_date_naive(df_first_date)
    # Holiday slack: BDay ignores NYSE holidays, so a business-day count
    # under-shoots the real session count. The caller must still trust the basis
    # that compute_held_stop returns, not this estimate.
    need = anchor - pd.offsets.BDay(int(int(warmup_bars) * 1.05) + 10)
    if first is not None and first <= need:
        return None
    back = (pd.Timestamp(as_of) - need).days
    for label, days in _PERIOD_DAYS:
        if back <= days:
            return label
    return "max"


# ── the stop ─────────────────────────────────────────────────────────────────
def _tier(gain_pct: float, ratchet_levels) -> tuple[float, str] | None:
    for threshold, mult, label in sorted(ratchet_levels, key=lambda t: -t[0]):
        if gain_pct >= threshold:
            return mult, label
    return None


def _result(stop, basis, binding, reason, since=None, last_session=None,
            hw_close=None, hw_session=None, components=None, ratchet_label=None,
            atr_last=None, last_close=None, bind_session=None, bind_close=None,
            history_gaps=None, gap_held=False, gap_sessions_left=None, gap_days=(),
            history_covered=None, gap_check_failed=False):
    return {
        "stop": stop, "basis": basis, "binding": binding, "reason": reason,
        "since": since, "last_session": last_session,
        "hw_close": hw_close, "hw_session": hw_session,
        "components": components or {"entry": None, "trailing": None, "ratchet": None},
        "ratchet_label": ratchet_label,
        # ATR (dollars) through the last completed bar the stop used; None when
        # no stop could be built. Additive (C3b): the what-if explainer holds it constant.
        "atr_last": atr_last,
        # Additive (C3c-1): the last completed bar's Close, and the session / Close
        # of the bar that set the binding component. `held_stop_floor` saves them
        # with the stop and re-checks them against a later frame.
        "last_close": last_close,
        "bind_session": bind_session,
        "bind_close": bind_close,
        # Additive (HistoryHoleInvisible, owner 2026-12-23): the trading days missing from
        # the price history (a tuple of date; () = checked and clean; None = not computed,
        # e.g. too few bars); whether the trailing part of THIS stop is held at a gap (the
        # last bar is inside the shadow of a missing day, so the result is never stored);
        # and how many more sessions that lasts (None when not held).
        "history_gaps": history_gaps,
        "gap_held": gap_held,
        "gap_sessions_left": gap_sessions_left,
        # Additive (YahooCloseLagNoFallback C2): the live gap days `gap_held` is held at
        # (the dates `_gap_note` names); () when not held. Home's per-name stop line names them.
        "gap_days": tuple(gap_days),
        # Additive (HistoryHoleOtherReaders leg 1): whether the frame reaches back
        # `warmup_bars` bars before the entry (the ATR is seeded; a younger listing is not);
        # None on the unavailable / prior-session-for-a-bad-episode results.
        "history_covered": history_covered,
        # Additive (HistoryHoleOtherReaders leg 7): True only when the check for trading days
        # missing from the price history couldn't run (`missing_sessions` returned None). No
        # day is then excluded (the pre-HistoryHoleInvisible stop) and the result is never
        # stored; `history_gaps` stays None ("not computed").
        "gap_check_failed": gap_check_failed,
    }


def _live_gaps(index, gaps, n: int) -> tuple[tuple[date, ...], int | None]:
    """(the gaps whose shadow still covers the LAST bar, sessions left). Sessions left =
    n - (bars after the latest live gap) + 1: the 1st bar after it reads n, the nth reads
    1. ((), None) when no gap's shadow reaches the last bar."""
    if not gaps or int(n) <= 0 or len(index) == 0:
        return (), None
    dates = _et_dates(index)
    live, after_latest = [], None
    for g in sorted(gaps):
        after = int((dates > pd.Timestamp(g)).sum())
        if 1 <= after <= int(n):
            live.append(g)
            after_latest = after
    if not live:
        return (), None
    return tuple(live), int(n) - after_latest + 1


_GAP_CHECK_FAILED_NOTE = ("the check for trading days missing from the price history couldn't "
                          "run, so this stop isn't saved")


def _gap_note(live: tuple[date, ...], left: int, *, no_trail: bool = False,
              covered: bool = True) -> str:
    many = len(live) > 1
    days = ", ".join(g.isoformat() for g in live)
    if no_trail:
        # one criterion with behind_stop_line: the result's trailing component is None
        head = (f"the price history is missing {days} ({'trading days' if many else 'a trading day'}), "
                f"so this stop is the entry level or a profit-lock level earned on a later "
                f"close, with no trailing part")
        if not covered:
            # a young listing's trailing part waits on its own warm-up, which the gap does
            # not end: promise no start
            return head
        return (f"{head}; a trailing part starts once the price history has "
                f"{'those days' if many else 'that day'} or after {left} more "
                f"session{'s' if left != 1 else ''}")
    return (f"the price history is missing {days} ({'trading days' if many else 'a trading day'}), "
            f"so the trailing part of this stop stays at its level from before "
            f"{'those days' if many else 'that day'}; it trails again once the price history has "
            f"{'them' if many else 'it'} or after {left} more session{'s' if left != 1 else ''}, "
            f"and a profit-lock level earned on a later close still applies")


def entry_anchor_atr(bars: pd.DataFrame, episode_start, warmup_bars: int) -> float | None:
    """ATR (dollars) at the last completed bar BEFORE `episode_start`, seeded
    exactly as `compute_held_stop`'s entry anchor seeds it: `warmup_bars` real
    bars before the first bar dated >= `episode_start` (ATR is causal, so
    truncating at that bar gives the same value as the full series). `bars` are
    the completed bars (`completed_bars`). For an episode starting today this is
    the value the NEXT session's entry component will use. None when the frame
    doesn't reach back `warmup_bars` bars or the value isn't finite."""
    wb = int(warmup_bars)
    pe = int(bars.index.searchsorted(pd.Timestamp(episode_start)))
    origin = pe - wb
    if wb < 1 or pe < 1 or origin < 0:
        return None
    sub = bars.iloc[origin:pe]
    v = float(_atr_series(sub["High"], sub["Low"], sub["Close"], _ATR_LENGTH).iloc[-1])
    return v if v == v and v not in (float("inf"), float("-inf")) else None


def compute_held_stop(df: pd.DataFrame, episode: dict, avg_cost: float,
                      as_of: date, *, initial_mult: float, trail_mult: float,
                      trail_start, ratchet_levels, warmup_bars: int,
                      min_bars: int, fill_tol_pct: float, gap_shadow_bars: int) -> dict:
    """See the module docstring. Returns a dict: stop, basis (full / partial /
    prior_session / unavailable), binding, reason, since, last_session,
    hw_close, hw_session, components {entry, trailing, ratchet}, ratchet_label,
    atr_last, last_close, bind_session, bind_close, history_gaps, gap_held,
    gap_sessions_left, gap_days, gap_check_failed. The "unavailable" result for too few bars also carries `bars`
    (completed bars seen) and `need` (min_bars).

    HistoryHoleInvisible (owner 2026-12-23): a trading day missing from the middle of
    the history makes its ATR untrustworthy for `gap_shadow_bars` bars, so the trailing
    candidates of those bars are not eligible; while the last bar is inside that shadow
    the result is "partial" with `gap_held` True (never stored). `history_gaps` names
    the missing days (() clean, None not computed). When the gap check itself couldn't run
    (`missing_sessions` is None) no day is excluded, `gap_check_failed` is True, a "full"
    basis reads "partial" and the result is never stored."""
    if int(warmup_bars) < 1:
        raise ValueError(f"warmup_bars must be >= 1 (got {warmup_bars})")
    bars = completed_bars(df, as_of)
    if len(bars) < int(min_bars):
        res = _result(None, "unavailable", None,
                      f"only {len(bars)} completed bars (need {int(min_bars)})")
        # Additive: the bar count and the floor, so a reader (young_holding_stop)
        # needs no parse of the reason text.
        res["bars"], res["need"] = len(bars), int(min_bars)
        return res

    close_all = bars["Close"].astype(float)
    last_date = bars.index[-1].date()
    status = (episode or {}).get("status", "unreadable")
    n_shadow = int(gap_shadow_bars)
    gaps = _hh.missing_sessions(bars.index)      # on the FULL completed frame
    gap_check_failed = gaps is None              # None = the check couldn't run (not "no gap")
    gaps_used = () if gap_check_failed else gaps  # nothing excluded: the pre-check behaviour

    if status != "ok":
        live_p, left_p = _live_gaps(bars.index, gaps_used, n_shadow)
        # Never tighter than the trailing rule: use the wider of the two mults.
        atr_all = _atr_series(bars["High"], bars["Low"], bars["Close"], _ATR_LENGTH)
        stop = float(close_all.iloc[-1]) - max(initial_mult, trail_mult) * float(atr_all.iloc[-1])
        return _result(round(stop, 2), "prior_session", "prior_session",
                       f"episode {status}: {(episode or {}).get('reason', '')}".rstrip(": "),
                       last_session=last_date, atr_last=float(atr_all.iloc[-1]),
                       last_close=float(close_all.iloc[-1]), history_gaps=gaps,
                       gap_held=bool(live_p), gap_sessions_left=left_p, gap_days=live_p,
                       gap_check_failed=gap_check_failed)

    E = pd.Timestamp(episode["start"])
    since = E.date()
    t0 = E if trail_start is None else max(E, pd.Timestamp(trail_start))
    notes: list[str] = []
    partial_notes: list[str] = []

    # ATR origin: the completed bar exactly warmup_bars real bars before E, so
    # ATR is seeded at the same bar every day (rolling-frame stable).
    wb = int(warmup_bars)
    pe = int(bars.index.searchsorted(E))          # first bar dated >= E
    origin = pe - wb
    covered = origin >= 0
    if covered:
        bars = bars.iloc[origin:]
        pe = wb
    close = bars["Close"].astype(float)
    atr = _atr_series(bars["High"], bars["Low"], bars["Close"], _ATR_LENGTH)
    # HistoryHoleInvisible: only a missing day INSIDE the ATR's own frame distorts it (the
    # ATR is seeded at the origin), so a gap before the origin shadows nothing.
    gaps_in = tuple(g for g in gaps_used if len(bars) and g > bars.index[0].date())
    shadow = _hh.shadow_mask(bars.index, gaps_in, n_shadow)
    live, left = _live_gaps(bars.index, gaps_in, n_shadow)

    # entry anchor
    entry = None
    entry_bar = None   # (session, Close) of the bar whose ATR seeds the anchor
    fb, ratio = episode.get("first_buy_price"), episode.get("split_ratio") or 1.0
    if fb is None or fb <= 0:
        notes.append("entry anchor dropped: "
                     + (episode.get("reason") or "no recorded fill price"))
    elif pe == 0:
        partial_notes.append("entry anchor dropped: no bar before the entry session")
    elif pe < wb:
        partial_notes.append("entry anchor dropped: not enough history before entry")
    elif pe >= len(bars):
        partial_notes.append("entry anchor dropped: entry session not in history")
    elif bars.index[pe] != E and E.date() in gaps_used:
        # HoleEntrySessionDropped (owner 2026-12-23): E is a session the history is MISSING,
        # with bars on both sides. The seed bar pe-1 sits BEFORE the gap (exact), and the
        # missing session's own range is unknown, so the fill is checked against the prior
        # close alone (`fill_in_band`'s "no bar for that session" rule).
        fill_adj = fb / ratio
        if fill_in_band(fill_adj, None, None, float(bars["Close"].iloc[pe - 1]),
                        fill_tol_pct):
            entry = fill_adj - initial_mult * float(atr.iloc[pe - 1])
            entry_bar = (bars.index[pe - 1].date(), float(close.iloc[pe - 1]))
        else:
            notes.append(f"entry anchor dropped: the price history is missing your entry "
                         f"day {E.date()} and your fill is more than {fill_tol_pct:g}% from "
                         f"the prior close")
    elif bars.index[pe] != E:  # bars exist on both sides of E: not a session
        partial_notes.append(
            f"entry anchor dropped: entry date {E.date()} is not a trading session")
    else:
        fill_adj = fb / ratio
        row = bars.iloc[pe]
        prev_close = float(bars["Close"].iloc[pe - 1]) if pe > 0 else None
        row_lo, row_hi = float(row["Low"]), float(row["High"])
        # a NaN Low / High always rejected before the helper existed: keep that
        if (math.isnan(row_lo) or math.isnan(row_hi)
                or not fill_in_band(fill_adj, row_lo, row_hi, prev_close, fill_tol_pct)):
            notes.append("entry anchor dropped: fill outside the entry session's "
                         "range and the prior close (possible unrecorded split)")
        else:
            entry = fill_adj - initial_mult * float(atr.iloc[pe - 1])
            entry_bar = (bars.index[pe - 1].date(), float(close.iloc[pe - 1]))

    # trailing over completed sessions since max(E, trail_start); when the origin
    # isn't covered, only sessions with warmup_bars bars before them count.
    pos = pd.Series(range(len(bars)), index=bars.index)
    since_mask = bars.index >= t0
    elig = since_mask if covered else (since_mask & (pos >= wb))
    elig = np.asarray(elig, dtype=bool) & ~shadow     # the shadow's candidates are not eligible
    gap_held = bool(live) and bool((since_mask & shadow).any())
    trailing = None
    trail_bar = None   # (session, Close) of the bar that sets the trailing max
    cand = (close - trail_mult * atr)[elig]
    if len(cand):
        trailing = float(cand.max())
        _ts = cand.idxmax()
        trail_bar = (_ts.date(), float(close.loc[_ts]))

    # ratchet high-water: restarts at the last BUY (an add) of the episode
    lb = episode.get("last_buy")
    r0 = t0 if lb is None else max(t0, pd.Timestamp(lb))
    hw_close = hw_session = None
    rmask = bars.index >= r0
    if rmask.any():
        hw_close = float(close[rmask].max())
        hw_session = close[rmask].idxmax().date()
    ratchet, label = None, None
    if hw_close is not None and avg_cost and avg_cost > 0:
        tier = _tier((hw_close - avg_cost) / avg_cost * 100.0, ratchet_levels)
        if tier is not None:
            ratchet, label = avg_cost * (1 + tier[0]), tier[1]

    comps = {"entry": entry, "trailing": trailing, "ratchet": ratchet}
    avail = {k: v for k, v in comps.items() if v is not None}
    if not avail:
        atr_all = _atr_series(bars["High"], bars["Low"], bars["Close"], _ATR_LENGTH)
        stop = float(close.iloc[-1]) - max(initial_mult, trail_mult) * float(atr_all.iloc[-1])
        return _result(round(stop, 2), "prior_session", "prior_session",
                       "; ".join(notes + partial_notes + ["no component computable"]),
                       since=since, last_session=last_date, hw_close=hw_close,
                       hw_session=hw_session, components=comps,
                       atr_last=float(atr_all.iloc[-1]),
                       last_close=float(close_all.iloc[-1]), history_gaps=gaps,
                       gap_held=bool(live), gap_sessions_left=left, gap_days=live,
                       history_covered=bool(covered), gap_check_failed=gap_check_failed)
    best = max(avail.values())
    binding = next(k for k in ("ratchet", "trailing", "entry")
                   if avail.get(k) == best)

    prev_td = (pd.Timestamp(as_of) - pd.Timedelta(days=1)).date()
    while not is_trading_day(prev_td):
        prev_td -= pd.Timedelta(days=1)
    basis, reason = "full", "; ".join(notes)
    if not covered or partial_notes:
        first_usable = bars.index[min(wb, len(bars) - 1)].date()
        first_usable = max(first_usable, t0.date())
        extra = list(partial_notes)
        if not covered:
            extra.append(f"trailing since {first_usable}; older history unavailable")
        basis, reason = "partial", "; ".join(notes + extra)
    elif last_date < prev_td:
        basis, reason = "partial", "; ".join(notes + [f"history ends {last_date}"])
    if gap_held:
        if basis == "full":
            basis = "partial"
        reason = "; ".join(x for x in (reason, _gap_note(live, left,
                                                         no_trail=trailing is None,
                                                         covered=covered)) if x)
    if gap_check_failed:
        # same rule as `gap_held`: a degraded basis keeps a saved full-history floor in force
        # (held_stop_floor reads basis != "full" as degraded) and the result is never stored
        if basis == "full":
            basis = "partial"
        reason = "; ".join(x for x in (reason, _GAP_CHECK_FAILED_NOTE) if x)

    bind = {"ratchet": (hw_session, hw_close), "trailing": trail_bar,
            "entry": entry_bar}[binding] or (None, None)
    return _result(round(best, 2), basis, binding, reason, since=since,
                   last_session=last_date, hw_close=hw_close, hw_session=hw_session,
                   components=comps, ratchet_label=label,
                   atr_last=float(atr.iloc[-1]), last_close=float(close_all.iloc[-1]),
                   bind_session=bind[0], bind_close=bind[1], history_gaps=gaps,
                   gap_held=gap_held, gap_sessions_left=left if gap_held else None,
                   gap_days=live if gap_held else (), history_covered=bool(covered),
                   gap_check_failed=gap_check_failed)


# ── manual override ──────────────────────────────────────────────────────────
def compose_with_manual(auto_stop: float | None,
                        manual_price: float | None) -> tuple[float | None, bool]:
    """(stop, stop_type_is_manual). The decision is `portfolio.manual_stop_wins`
    (a manual stop wins only when >= the auto stop), rounded to cents like
    build_portfolio_df. With NO auto stop ("Stop Unavailable") a valid manual
    price still applies: dropping a stop the owner set because the automatic one
    couldn't be built would leave the position unprotected (C3b, 2026-10-30)."""
    if auto_stop is None:
        try:
            mp = float(manual_price)
        except (TypeError, ValueError):
            return None, False
        if mp == mp and mp > 0 and mp != float("inf"):
            return round(mp, 2), True
        return None, False
    if manual_stop_wins(manual_price, auto_stop):
        return round(float(manual_price), 2), True
    return auto_stop, False

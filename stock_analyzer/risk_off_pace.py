"""Gate module: the pace of a name's risk-off trims across sessions (row
RiskOffCompoundsAcrossSessions, C2 of RiskOffRepeatsAfterLog; docs/plans/risk-off-repeats.md
"C2 build spec").

`exit_advisor.assess_risk_off_derisk` is stateless: every risk-off session proposed a fresh 25% of
whatever was left, so a name trimmed on Monday was proposed again on Tuesday and on every later
session of the same episode (live 2026-12-21 / 22: 1 of 6 OKTA shares sold on Monday's card,
Tuesday's build proposed the trim again). C1 (`risk_off_session`) nets a trim against SELLs inside
today's sale window; this module owns every SELL BEFORE that window:

  A name's risk-off trim is an episode: it starts on the first session E of a sale of T that has an
  exit_signals RISK_OFF row dated E or the session before, and its target is
  floor(the holding at E's open x RISK_OFF_TRIM_PCT / 100). While the sales since E (netted per
  session: SELL less BUY) fall short of the target the trim is OPEN and the next session CARRIES the
  rest ("Trim N more shares ..."; owner 2026-12-22). When they cover it the episode is COVERED on
  session C: the name gets no card and a visible "no further trim on T yet" line, and stays
  add-paused as a hold entry, until SPY's latest close is at or below E's close x
  (100 - RISK_OFF_RETRIM_SPY_DROP_PCT) / 100 (the 5% is measured from the day the trim began) or
  more than RISK_OFF_RETRIM_MAX_SESSIONS sessions have passed since C (an unfinished episode lapses
  that many sessions after E). A net-buy session voids the episode (owner Q-B); a 200-day reclaim
  never ends the hold (owner Q-E = E3).

  replay      walks a name's sessions from `window_start` (2 x the cap back) in order and returns
              NONE / OPEN(E, target, net) / COVERED(E, C); `trade_flows` reads the journal into
              per-session sold / bought counts (an unreadable count is UNKNOWN, never a guess).
  pace(...)   runs on `assess_risk_off_derisk` output BEFORE C1's `settle` (assess -> pace ->
              settle -> split_subshare -> settle_brief). Returns (cards_out, held, checked).
              An input that can't be read keeps the card with a conditional rider (never a
              silent hold): riders A (journal), B (record of risk-off trims), C (SPY), D (B + C),
              B' (record unread while the trim is open).
  pace_memo_term(...)   the part of Home's synth memo key this module's decision depends on.

Not wired (no journal given and none flagged unread) = the cards come back unchanged.

Pure: no streamlit, no I/O; never raises (a card it can't read is left unchanged); inputs are never
mutated (copies are returned). Callers wrap `pace` in a try and keep the unpaced cards on any
exception. Every threshold is imported from `constants`.
"""
from __future__ import annotations

import math
from datetime import date, timedelta

import pandas as pd

from stock_analyzer import act_sell_cover
from stock_analyzer import benchmark_age
from stock_analyzer import data
from stock_analyzer import exit_advisor
from stock_analyzer import protective_coverage
from stock_analyzer import risk_off_session
from stock_analyzer import sold_today as _sold_today_mod
from stock_analyzer.constants import (
    RISK_OFF_RETRIM_MAX_SESSIONS, RISK_OFF_RETRIM_SPY_DROP_PCT, RISK_OFF_TRIM_PCT)
from stock_analyzer.held_stop import _et_dates
from stock_analyzer.trim_sizing import fmt_shares

STATE_FREE = "free"
STATE_DEEPENED = "deepened"
STATE_HELD = "held"
STATE_UNREAD = "unread"

HELD_ACTION = "TRIM — Risk-Off (rest held)"
RIDER_KEY = "risk_off_pace_rider"

_TRADE_COLS = ("traded_at", "action", "ticker")
_SIGNAL_COLS = ("ticker", "signal_date", "signal_type")
_DATE_SLACK_DAYS = 2   # exit_signals date-filter slack (UTC vs ET boundary); plumbing, not policy


def _norm(t) -> str:
    return str(t).strip().upper() if t is not None else ""


def _fmt_date(d: date) -> str:
    return f"{d:%a %b} {d.day}"


def _pct_txt(v) -> str:
    return f"{float(v):g}"


# ── reads ───────────────────────────────────────────────────────────────────────────────

def session_of(d):
    """The NYSE session a journal date belongs to: `d` itself on a trading day, the session
    before it otherwise (a Saturday-dated sale counts as Friday). None for a non-date."""
    try:
        if isinstance(d, pd.Timestamp):
            d = d.date()
        if not isinstance(d, date):
            return None
        return d if data.is_trading_day(d) else data.previous_trading_day(d)
    except Exception:
        return None


UNKNOWN = None            # a flow cell's count that can't be read (NaN, non-numeric, <= 0, no column)
BUY_UNKNOWN = "buy-unknown"
SOLD_UNKNOWN = "sold-unknown"
_EPS = 1e-9               # float noise guard on the remaining-shares floor; not a policy value

STATE_NONE = "none"
STATE_OPEN = "open"
STATE_COVERED = "covered"
STATE_CARRY = "carry"


def _count(v):
    """A positive finite share count, or UNKNOWN."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return UNKNOWN
    return x if math.isfinite(x) and x > 0 else UNKNOWN


def window_start(today, max_sessions=RISK_OFF_RETRIM_MAX_SESSIONS):
    """The oldest session the replay reads: 2 x `max_sessions` sessions before today's session (an
    open episode lapses after `max_sessions` from its start, a finished one after `max_sessions`
    from the sale that finished it). None for a non-date."""
    d = session_of(today)
    if d is None:
        return None
    for _ in range(2 * int(max_sessions)):
        d = data.previous_trading_day(d)
    return d


def trade_flows(trades_df, today, *, max_sessions=RISK_OFF_RETRIM_MAX_SESSIONS):
    """`({TICKER: {session: {"sold": n, "bought": n}}}, bad)` for the sessions from `window_start`
    through today's session, or None when the journal as a whole is unreadable (not a frame, or a
    required column missing; an empty frame reads fine). A count that can't be read (NaN, not a
    number, not above zero, or no `shares` column) is UNKNOWN (None) and stays unknown for the
    cell. `bad` = the tickers with a SELL / BUY row whose `traded_at` can't be dated: only those
    names are unreadable (a row with no ticker is skipped). A session is the ET date of
    `traded_at`, `session_of`."""
    try:
        if not isinstance(trades_df, pd.DataFrame):
            return None
        if trades_df.empty:
            return {}, set()
        if any(c not in trades_df.columns for c in _TRADE_COLS):
            return None
        ts, first = session_of(today), window_start(today, max_sessions)
        if ts is None or first is None:
            return None
        _, dates = _sold_today_mod._et_trade_dates(trades_df)
        acts = trades_df["action"].astype(str).str.upper()
        shares = trades_df["shares"] if "shares" in trades_df.columns else None
        flows: dict = {}
        bad: set = set()
        for i, (t, a, d) in enumerate(zip(trades_df["ticker"], acts, dates)):
            if a not in ("SELL", "BUY") or pd.isna(t) or not str(t).strip():
                continue
            s = None if pd.isna(d) else session_of(d)
            if s is None:
                bad.add(_norm(t))
                continue
            if s > ts or s < first:
                continue
            n = UNKNOWN if shares is None else _count(shares.iloc[i])
            cell = flows.setdefault(_norm(t), {}).setdefault(s, {"sold": 0.0, "bought": 0.0})
            k = "sold" if a == "SELL" else "bought"
            cell[k] = UNKNOWN if (n is UNKNOWN or cell[k] is UNKNOWN) else cell[k] + n
        return flows, bad
    except Exception:
        return None


def net_of(cell):
    """A session cell's net shares sold: BUY_UNKNOWN when a BUY count is unknown (it takes
    precedence: the buy might offset anything), else SOLD_UNKNOWN when a SELL count is unknown,
    else sold - bought (negative = a net buy)."""
    sold, bought = cell.get("sold"), cell.get("bought")
    if bought is UNKNOWN:
        return BUY_UNKNOWN
    if sold is UNKNOWN:
        return SOLD_UNKNOWN
    return sold - bought


def _is_num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def split_sessions(trades_df, today, *, max_sessions=RISK_OFF_RETRIM_MAX_SESSIONS):
    """`({TICKER: latest split session}, bad)` for the journal's SPLIT rows (an action containing
    "SPLIT", the rule `db` replays by) inside the replay window `window_start .. today's session`,
    or None when the journal as a whole is unreadable (as `trade_flows`). A SPLIT row's `shares` is
    the post-split TOTAL, so a sale logged before it is in other units than today's share count.
    `bad` = the tickers with a SPLIT row whose `traded_at` can't be dated (the name is unreadable,
    as for an undatable SELL). A row outside the window is ignored. Never raises."""
    try:
        if not isinstance(trades_df, pd.DataFrame):
            return None
        if trades_df.empty:
            return {}, set()
        if any(c not in trades_df.columns for c in _TRADE_COLS):
            return None
        ts, first = session_of(today), window_start(today, max_sessions)
        if ts is None or first is None:
            return None
        _, dates = _sold_today_mod._et_trade_dates(trades_df)
        acts = trades_df["action"].astype(str).str.upper()
        out: dict = {}
        bad: set = set()
        for t, a, d in zip(trades_df["ticker"], acts, dates):
            if "SPLIT" not in a or pd.isna(t) or not str(t).strip():
                continue
            s = None if pd.isna(d) else session_of(d)
            if s is None:
                bad.add(_norm(t))
                continue
            if s > ts or s < first:
                continue
            k = _norm(t)
            out[k] = s if k not in out or s > out[k] else out[k]
        return out, bad
    except Exception:
        return None


def cut_at_splits(flows, splits, sig=None):
    """`(flows_out, split_cut)`: each ticker's flow cells dated on or before its latest split
    session are dropped (a same-day sale can't be ordered against the split, so it counts as
    pre-split); `split_cut` = {TICKER: split session} for the tickers whose dropped cells held a
    SELL (a count that can't be read counts as one) on a session that `_qualifies` as a risk-off
    trim (a RISK_OFF row dated that session or the one before; `sig` None = the record couldn't be
    read, so every dropped SELL counts). `flows` is not mutated."""
    out: dict = {}
    cut: dict = {}
    for t, cells in flows.items():
        sp = splits.get(t)
        if sp is None:
            out[t] = cells
            continue
        out[t] = {s: c for s, c in cells.items() if s > sp}
        rows_t = None if sig is None else sig.get(t, set())
        if any((c.get("sold") is UNKNOWN or c.get("sold") > 0) and _qualifies(rows_t, s)
               for s, c in cells.items() if s <= sp):
            cut[t] = sp
    return out, cut


def signal_sessions(signals_df, signal_type="RISK_OFF"):
    """{TICKER: {sessions}} for the exit_signals rows of `signal_type`; a row dated on a
    non-trading day (Home writes rows on weekend visits) counts on `session_of` that date. None
    = unreadable (not a frame / a required column missing); {} = read fine, no such row. A row
    whose date can't be parsed is skipped (the card then stands: the protective direction)."""
    try:
        if not isinstance(signals_df, pd.DataFrame):
            return None
        if signals_df.empty:
            return {}
        if any(c not in signals_df.columns for c in _SIGNAL_COLS):
            return None
        sub = signals_df.loc[signals_df["signal_type"].astype(str).str.upper()
                             == str(signal_type).upper()]
        parsed = pd.to_datetime(sub["signal_date"], errors="coerce", format="ISO8601")
        out: dict = {}
        for t, d in zip(sub["ticker"], parsed):
            if pd.isna(t) or not str(t).strip() or pd.isna(d):
                continue
            sess = session_of(d.date())   # a weekend visit's row counts on the session before it
            if sess is not None:
                out.setdefault(_norm(t), set()).add(sess)
        return out
    except Exception:
        return None


def spy_read(spy_df, today):
    """{"by_session": {date: close}, "latest": float} from the SPY frame `risk_off_regime`
    reads, or None when it can't be trusted: no clean closes, undated (no DatetimeIndex), or its
    last bar older than the previous session (`benchmark_age.frame_age`). `by_session` is keyed by
    each bar's ET session date; `latest` is the last clean close (intraday it may be a partial
    bar). Never raises."""
    try:
        close = exit_advisor._series_close(spy_df)
        if close is None:
            return None
        if protective_coverage.last_bar_session(spy_df) is None:
            return None
        if benchmark_age.frame_age(spy_df, today=today) is not None:
            return None
        latest = float(close.iloc[-1])
        if not math.isfinite(latest) or latest <= 0:
            return None
        by_session: dict = {}
        for d, c in zip(_et_dates(close.index), close.tolist()):
            c = float(c)
            if math.isfinite(c) and c > 0:
                by_session[d.date()] = c
        return {"by_session": by_session, "latest": latest}
    except Exception:
        return None


def retrim_level(anchor_close, drop_pct=RISK_OFF_RETRIM_SPY_DROP_PCT):
    """The SPY close at or below which the next trim comes: anchor close x (100 - drop) / 100."""
    return float(anchor_close) * (100.0 - float(drop_pct)) / 100.0


def first_free_session(anchor, max_sessions=RISK_OFF_RETRIM_MAX_SESSIONS):
    """The first session on which the cap no longer holds: the (max_sessions + 1)th NYSE session
    after `anchor`. None for a non-date. (The NYSE calendar is hard-coded: past its end the
    answer is a weekday count.)"""
    try:
        if not isinstance(anchor, date):
            return None
        n, d = 0, anchor
        while n < int(max_sessions) + 1:
            d += timedelta(days=1)
            if data.is_trading_day(d):
                n += 1
        return d
    except Exception:
        return None


def signals_lookback_days(today, max_sessions=RISK_OFF_RETRIM_MAX_SESSIONS) -> int:
    """Calendar days of exit_signals history to load so every episode-start row is in it: back to
    the session before the oldest session the replay reads (2 x `max_sessions` sessions before
    today's session, +1 for the row dated the session before it), plus a day or two of
    date-filter slack."""
    try:
        d = session_of(today)
        for _ in range(2 * int(max_sessions) + 1):
            d = data.previous_trading_day(d)
        return int((today - d).days) + _DATE_SLACK_DAYS
    except Exception:
        return int(max_sessions) * 4 + 10   # never raises: a generous calendar span


# ── wording ─────────────────────────────────────────────────────────────────────────────

def trigger_text(ticker, drop_pct=RISK_OFF_RETRIM_SPY_DROP_PCT,
                 max_sessions=RISK_OFF_RETRIM_MAX_SESSIONS, anchor=None) -> str:
    """The trigger on every paced card. `anchor` (a carried trim's start session) names the close
    the 5% is measured from; without it the fresh-card wording."""
    if anchor is not None:
        return (f"After this trim, the next risk-off trim of {ticker} comes only when the S&P 500 "
                f"is {_pct_txt(drop_pct)}% or more below its {_fmt_date(anchor)} close, or more "
                f"than {int(max_sessions)} sessions after you finish this trim, if the de-risk "
                f"still names {ticker}.")
    return (f"After this trim, the next risk-off trim of {ticker} comes only when the S&P 500 is "
            f"{_pct_txt(drop_pct)}% or more below its close on the day you start selling it, or "
            f"more than {int(max_sessions)} sessions after you finish it, if the de-risk still "
            f"names {ticker}.")


def held_line(entry, drop_pct=RISK_OFF_RETRIM_SPY_DROP_PCT) -> str:
    """The visible "no further trim on T yet" line for one held entry
    ({ticker, anchor, anchor_close, level, free_from})."""
    t = entry["ticker"]
    return (f"Risk-off de-risk: no further trim on {t} yet: you sold {t} on "
            f"{_fmt_date(entry['anchor'])}, and the S&P 500 isn't {_pct_txt(drop_pct)}% below "
            f"that day's close. Hold the rest. Next trim of {t}, if the de-risk still names it: "
            f"when SPY, the S&P 500 fund, is at or below {entry['level']:.2f}, or from "
            f"{_fmt_date(entry['free_from'])}.")


def held_text(held, drop_pct=RISK_OFF_RETRIM_SPY_DROP_PCT):
    """One line per held name, joined; None when nothing is held (or an entry is unusable)."""
    try:
        lines = [held_line(h, drop_pct) for h in (held or []) if isinstance(h, dict)]
    except Exception:
        return None
    return " ".join(lines) if lines else None


def held_hold_items(held, drop_pct=RISK_OFF_RETRIM_SPY_DROP_PCT) -> list:
    """One hold entry per held name, the shape of `risk_off_session.hold_items` (the kind is the
    same, so every add gate that reads a done name reads a held one)."""
    out = []
    for h in (held or []):
        try:
            if isinstance(h, dict) and h.get("ticker"):
                out.append({"ticker": h["ticker"], "kind": risk_off_session.HOLD_KIND,
                            "action": HELD_ACTION, "directive": held_line(h, drop_pct)})
        except Exception:
            continue
    return out


def combined_text(done_line, held_line_text):
    """C1's done line and this module's held text as one string; None when both are None."""
    parts = [p for p in (done_line, held_line_text) if isinstance(p, str) and p]
    return " ".join(parts) if parts else None


def _deepened_sentence(t, anchor, drop_pct) -> str:
    return (f"This is the next risk-off trim of {t}: the S&P 500 is {_pct_txt(drop_pct)}% or "
            f"more below its {_fmt_date(anchor)} close, the day your last risk-off trim of {t} "
            "began.")


def _open_deepened_sentence(anchor, drop_pct) -> str:
    return (f"The S&P 500 is already {_pct_txt(drop_pct)}% or more below its "
            f"{_fmt_date(anchor)} close, so once this trim is done the next one is due from the "
            "next session while it stays there.")


def _rider_a(t, drop_pct, max_sessions) -> str:
    return (f"If you sold {t} for the risk-off in the last {int(max_sessions)} sessions and the "
            f"S&P 500 isn't {_pct_txt(drop_pct)}% below that day's close, skip this trim "
            "(the trade journal couldn't be read to check).")


def _rider_a_counts(t, drop_pct, max_sessions) -> str:
    """Rider A': the journal was read, but a share count in it (or on the holding) wasn't."""
    return (f"If you sold {t} for the risk-off in the last {int(max_sessions)} sessions and the "
            f"S&P 500 isn't {_pct_txt(drop_pct)}% below that day's close, skip this trim "
            "(a share count in the trade journal or on the holding couldn't be read to check).")


def _rider_split(t, split_session, drop_pct=RISK_OFF_RETRIM_SPY_DROP_PCT,
                 max_sessions=RISK_OFF_RETRIM_MAX_SESSIONS) -> str:
    """The split rider states the hold's own conditions (the last `max_sessions` sessions, the S&P
    500 not `drop_pct`% below that day's close), so it never asks to skip a trim that is due."""
    return (f"If you finished a risk-off trim of {t} before its {_fmt_date(split_session)} split, "
            f"in the last {int(max_sessions)} sessions, and the S&P 500 isn't "
            f"{_pct_txt(drop_pct)}% below that day's close, skip this trim (sales before a split "
            "can't be counted against today's share count).")


def _rider_b(t, anchor, drop_pct) -> str:
    return (f"If your {_fmt_date(anchor)} sale of {t} was the risk-off trim, skip this trim: the "
            f"S&P 500 isn't {_pct_txt(drop_pct)}% below that day's close "
            "(the record of risk-off trims couldn't be read to check).")


def _rider_c(t, anchor, drop_pct) -> str:
    return (f"If the S&P 500 isn't {_pct_txt(drop_pct)}% below its {_fmt_date(anchor)} close, "
            f"skip this trim: that day you sold {t} on a risk-off trim "
            "(the S&P 500's closes since then couldn't be read to check).")


def _rider_d(t, anchor, drop_pct) -> str:
    return (f"If your {_fmt_date(anchor)} sale of {t} was the risk-off trim and the S&P 500 "
            f"isn't {_pct_txt(drop_pct)}% below that day's close, skip this trim "
            "(the record of risk-off trims and the S&P 500's closes since then couldn't be "
            "read to check).")


def _rider_b_prime(t, anchor, target, net, trim_pct) -> str:
    n = int(target)
    return (f"If your {_fmt_date(anchor)} sale of {t} was the risk-off trim, trim only the rest of "
            f"that day's {_pct_txt(trim_pct)}% trim instead: {n} {'share' if n == 1 else 'shares'} "
            f"less the {fmt_shares(net)} sold since (the record of risk-off trims couldn't be "
            "read to check).")


# ── the decision ────────────────────────────────────────────────────────────────────────

def _paceable(c) -> bool:
    """A card pace may act on: a dict with a ticker whose `trim_shares` is not an int 0 (the
    sub-share line words that one itself)."""
    if not isinstance(c, dict) or not _norm(c.get("ticker")):
        return False
    n = c.get("trim_shares")
    return not (isinstance(n, int) and not isinstance(n, bool) and n == 0)


def _copy(c):
    return dict(c) if isinstance(c, dict) else c


def _append(card: dict, key: str, text: str) -> None:
    card[key] = f"{str(card.get(key) or '').strip()} {text}".strip()


def _reads(trades_df, journal_unread, signals_df, signals_unread, spy_df, today,
           max_sessions) -> dict:
    got = None if journal_unread else trade_flows(trades_df, today, max_sessions=max_sessions)
    flows, bad = (got if got is not None else (None, set()))
    cut: dict = {}
    sig = None if signals_unread else signal_sessions(signals_df)
    if flows is not None:
        spl = split_sessions(trades_df, today, max_sessions=max_sessions)
        if spl is None:
            flows, bad = None, set()
        else:
            splits, split_bad = spl
            flows, cut = cut_at_splits(flows, splits, sig)
            bad = set(bad) | split_bad
    return {"flows": flows, "bad": bad, "sig": sig, "spy": spy_read(spy_df, today),
            "split_cut": cut, "checked": flows is not None and sig is not None}


def _qualifies(rows_t, s, after=None) -> bool:
    """A RISK_OFF row dated `s` or the session before it (and later than `after` when given).
    `rows_t` None (the record couldn't be read) passes unconfirmed."""
    if rows_t is None:
        return True
    prev = data.previous_trading_day(s)
    return any((r == s or r == prev) and (after is None or r > after) for r in rows_t)


def _base_at(flows_t, s, cur):
    """The holding at the start of session `s`: today's `cur` plus every net sale from `s` through
    today's session (flows hold nothing later). None when `cur` is unusable or any net is unknown."""
    if cur is None:
        return None
    total = cur
    for u, cell in flows_t.items():
        if u >= s:
            n = net_of(cell)
            if not _is_num(n):
                return None
            total += n
    return total


def _left(target, net) -> int:
    return int(math.floor(target - net + _EPS))


def replay(flows_t, rows_t, today, cur, *, trim_pct=RISK_OFF_TRIM_PCT,
           max_sessions=RISK_OFF_RETRIM_MAX_SESSIONS) -> dict:
    """Replay one name's past sessions (module doc) and return its state going into today:
    {"state": STATE_NONE} | {"state": STATE_OPEN, "E", "target" (int | None), "net"} |
    {"state": STATE_COVERED, "E", "C"}. The expiry against today is applied. Sessions are read
    ascending; today's session itself is the callers' (C1's) and only feeds `_base_at`."""
    ts = session_of(today)
    st: dict = {"state": STATE_NONE}
    for s in sorted(u for u in flows_t if u < ts):
        net = net_of(flows_t[s])
        # 1. expiry
        if st["state"] == STATE_OPEN and data.trading_sessions_between(st["E"], s) > max_sessions:
            st = {"state": STATE_NONE}
        elif (st["state"] == STATE_COVERED
              and data.trading_sessions_between(st["C"], s) > max_sessions):
            st = {"state": STATE_NONE}
        # 2. a net buy voids
        if net == BUY_UNKNOWN or (_is_num(net) and net < 0):
            st = {"state": STATE_NONE}
            continue
        # 3. dust / an exact buy-back is no sale
        if _is_num(net) and net < 1:
            continue
        # 4. an episode starts
        if ((st["state"] == STATE_NONE and _qualifies(rows_t, s))
                or (st["state"] == STATE_COVERED and _qualifies(rows_t, s, after=st["C"]))):
            if net == SOLD_UNKNOWN:
                st = {"state": STATE_COVERED, "E": s, "C": s}
                continue
            b = _base_at(flows_t, s, cur)
            if b is None:
                st = {"state": STATE_OPEN, "E": s, "target": None, "net": net}
                continue
            target = int(math.floor(b * trim_pct / 100.0))
            if target < 1:
                st = {"state": STATE_NONE}
            elif _left(target, net) < 1:
                st = {"state": STATE_COVERED, "E": s, "C": s}
            else:
                st = {"state": STATE_OPEN, "E": s, "target": target, "net": net}
            continue
        # 5. an open episode continues
        if st["state"] == STATE_OPEN:
            if net == SOLD_UNKNOWN:
                st = {"state": STATE_COVERED, "E": st["E"], "C": s}
            else:
                total = st["net"] + net
                if st["target"] is not None and _left(st["target"], total) < 1:
                    st = {"state": STATE_COVERED, "E": st["E"], "C": s}
                else:
                    st = {**st, "net": total}
        # 6. covered, no qualifying row: a voluntary extra sale, ignored
    if st["state"] == STATE_OPEN and data.trading_sessions_between(st["E"], today) > max_sessions:
        return {"state": STATE_NONE}
    if st["state"] == STATE_COVERED and data.trading_sessions_between(st["C"], today) > max_sessions:
        return {"state": STATE_NONE}
    return st


def _usable(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and v > 0 else None


def evaluate(ticker, reads, today, *, cur=None, trim_pct=RISK_OFF_TRIM_PCT,
             drop_pct=RISK_OFF_RETRIM_SPY_DROP_PCT,
             max_sessions=RISK_OFF_RETRIM_MAX_SESSIONS) -> dict:
    """The decision for one name from prepared `reads` and its card's `cur` (position_shares):
    {"state": STATE_FREE | STATE_CARRY | STATE_DEEPENED | STATE_HELD | STATE_UNREAD, ...} with the
    keys that apply (anchor E, covered_on C, target, net, remaining, anchor_close, level,
    free_from). STATE_UNREAD carries "journal" / "signals" / "spy" / "open" flags for the rider.
    Never raises (an error reads as STATE_UNREAD, journal)."""
    unread_journal = {"state": STATE_UNREAD, "journal": True, "signals": False, "spy": False,
                      "open": False}
    try:
        t = _norm(ticker)
        if reads["flows"] is None or t in reads["bad"]:
            return unread_journal
        flows_t = reads["flows"].get(t, {})
        sig = reads["sig"]
        sig_unread = sig is None
        rows_t = None if sig_unread else sig.get(t, set())
        st = replay(flows_t, rows_t, today, _usable(cur), trim_pct=trim_pct,
                    max_sessions=max_sessions)
        if st["state"] == STATE_NONE:
            return {"state": STATE_FREE}
        ts = session_of(today)
        today_net = net_of(flows_t[ts]) if ts in flows_t else 0.0
        if today_net == BUY_UNKNOWN or (_is_num(today_net) and today_net < 0):
            return {"state": STATE_FREE}                       # a net buy today voids
        spy = reads["spy"]
        e = st["E"]
        close = spy["by_session"].get(e) if spy else None
        level = retrim_level(close, drop_pct) if close is not None else None
        deepened = spy is not None and level is not None and spy["latest"] <= level
        if st["state"] == STATE_OPEN:
            if st["target"] is None:
                if today_net == SOLD_UNKNOWN:
                    return {"state": STATE_FREE}               # C1 takes today's sale as done
                return dict(unread_journal, counts=True)       # a count, not the journal read
            if sig_unread:
                return {"state": STATE_UNREAD, "journal": False, "signals": True, "spy": False,
                        "open": True, "anchor": e, "target": st["target"], "net": st["net"]}
            return {"state": STATE_CARRY, "anchor": e, "target": st["target"], "net": st["net"],
                    "remaining": _left(st["target"], st["net"]), "deepened": bool(deepened)}
        c = st["C"]
        info = {"anchor": e, "covered_on": c, "anchor_close": close, "level": level,
                "free_from": first_free_session(c, max_sessions)}
        if spy is None or close is None:
            return {"state": STATE_UNREAD, "journal": False, "signals": sig_unread, "spy": True,
                    "open": False, **info}
        if deepened:
            return {"state": STATE_DEEPENED, "signals": sig_unread, **info}
        if sig_unread:
            return {"state": STATE_UNREAD, "journal": False, "signals": True, "spy": False,
                    "open": False, **info}
        return {"state": STATE_HELD, **info}
    except Exception:
        return unread_journal


def _with_riders(card: dict, t, rider, split_cut, drop_pct=RISK_OFF_RETRIM_SPY_DROP_PCT,
                 max_sessions=RISK_OFF_RETRIM_MAX_SESSIONS):
    """`card` with its conditional rider(s) on the directive and under RIDER_KEY (`keep_riders`
    re-appends the text if C1's settle rewrites the directive): `rider` (A / A' / B / B' / C / D,
    None for none), then the split rider when pre-split sales were left out of the replay, so both
    conditions are stated. A card with neither is returned unchanged."""
    parts = [r for r in (rider, _rider_split(t, split_cut, drop_pct, max_sessions) if split_cut is not None else None) if r]
    if not parts:
        return card
    text = " ".join(parts)
    _append(card, "directive", text)
    card[RIDER_KEY] = text
    return card


def _pace_one(c, reads, today, trim_pct, drop_pct, max_sessions):
    """(card_or_None, held_entry_or_None) for one paceable card."""
    t = _norm(c["ticker"])
    new = dict(c)
    new["trigger"] = trigger_text(t, drop_pct, max_sessions)
    ev = evaluate(t, reads, today, cur=c.get("position_shares"), trim_pct=trim_pct,
                  drop_pct=drop_pct, max_sessions=max_sessions)
    st = ev["state"]
    split_cut = reads["split_cut"].get(t)
    if st == STATE_FREE:
        return _with_riders(new, t, None, split_cut, drop_pct, max_sessions), None
    if st == STATE_HELD:
        return None, {"ticker": t, "anchor": ev["anchor"], "anchor_close": ev["anchor_close"],
                      "level": ev["level"], "free_from": ev["free_from"],
                      "covered_on": ev["covered_on"]}
    if st == STATE_CARRY:
        r = ev["remaining"]
        new["trim_shares"] = r
        new["directive"] = risk_off_session.carry_clause(
            t, r, ev["anchor"], ev["target"], ev["net"], trim_pct=trim_pct)
        new[risk_off_session.CARRY_KEY] = {"anchor": ev["anchor"], "target": ev["target"],
                                           "sold_before": ev["net"]}
        new["trigger"] = trigger_text(t, drop_pct, max_sessions, anchor=ev["anchor"])
        if ev["deepened"]:
            _append(new, "why", _open_deepened_sentence(ev["anchor"], drop_pct))
        return _with_riders(new, t, None, split_cut, drop_pct, max_sessions), None
    if st == STATE_DEEPENED:
        if not ev["signals"]:
            _append(new, "why", _deepened_sentence(t, ev["anchor"], drop_pct))
        return _with_riders(new, t, None, split_cut, drop_pct, max_sessions), None
    # STATE_UNREAD: the card stands with the rider for what couldn't be read.
    if ev["journal"]:
        rider = (_rider_a_counts if ev.get("counts") else _rider_a)(t, drop_pct, max_sessions)
    elif ev["open"]:
        rider = _rider_b_prime(t, ev["anchor"], ev["target"], ev["net"], trim_pct)
    elif ev["spy"]:
        rider = (_rider_d if ev["signals"] else _rider_c)(t, ev["anchor"], drop_pct)
    else:
        rider = _rider_b(t, ev["anchor"], drop_pct)
    return _with_riders(new, t, rider, split_cut, drop_pct, max_sessions), None


def pace(cards, *, trades_df, journal_unread, signals_df, signals_unread, spy_df, today,
         drop_pct=RISK_OFF_RETRIM_SPY_DROP_PCT, max_sessions=RISK_OFF_RETRIM_MAX_SESSIONS,
         trim_pct=RISK_OFF_TRIM_PCT) -> tuple:
    """(cards_out, held, checked). See module doc. `held` is one {ticker, anchor, anchor_close,
    level, free_from, covered_on} per dropped card; `checked` is True when the journal and the
    record of risk-off trims were both read (so an empty `held` means "none", not "couldn't
    tell"). A card whose earlier trim is only part-followed comes back as the carried remainder
    (`risk_off_session.CARRY_KEY`). Order is kept and nothing is backfilled from the next
    contributor."""
    src = list(cards) if isinstance(cards, (list, tuple)) else []
    try:
        wired = trades_df is not None or bool(journal_unread)
        if not wired:
            return [_copy(c) for c in src], [], False
        reads = _reads(trades_df, bool(journal_unread), signals_df, bool(signals_unread),
                       spy_df, today, max_sessions)
    except Exception:
        return [_copy(c) for c in src], [], False
    out: list = []
    held: list = []
    for c in src:
        if not _paceable(c):
            out.append(_copy(c))
            continue
        try:
            card, h = _pace_one(c, reads, today, trim_pct, drop_pct, max_sessions)
        except Exception:
            out.append(_copy(c))
            continue
        if h is not None:
            held.append(h)
        else:
            out.append(card)
    return out, held, bool(reads["checked"])


def _memo_n(x):
    return "?" if x is UNKNOWN else round(float(x), 6)


def pace_memo_term(trades_df, signals_df, spy_df, today, *,
                   drop_pct=RISK_OFF_RETRIM_SPY_DROP_PCT,
                   max_sessions=RISK_OFF_RETRIM_MAX_SESSIONS) -> tuple:
    """The part of Home's synth memo key this module's decision depends on: ("signals-unread",) /
    ("journal-unread",) when an input can't be read; otherwise
    (("flows", sorted (ticker, session_iso, sold, bought)), ("rows", sorted (ticker, session_iso)),
    ("spy", sorted (ticker, session_iso, latest <= retrim_level(close(session)) | None)) per sale
    session, ("bad", sorted tickers with an undatable row), ("splits", sorted (ticker, latest split
    session_iso) for the journal's SPLIT rows in the window)). The raw SPY close is deliberately not
    part of it. ("err",) on any failure; never raises."""
    try:
        if not isinstance(signals_df, pd.DataFrame):
            return ("signals-unread",)
        got = trade_flows(trades_df, today, max_sessions=max_sessions)
        if got is None:
            return ("journal-unread",)
        flows, bad = got
        sig = signal_sessions(signals_df)
        if sig is None:
            return ("signals-unread",)
        spl = split_sessions(trades_df, today, max_sessions=max_sessions)
        if spl is None:
            return ("journal-unread",)
        splits, split_bad = spl
        bad = set(bad) | split_bad
        spy = spy_read(spy_df, today)
        fl, sp, first = [], [], None
        for t, cells in flows.items():
            for s, cell in cells.items():
                fl.append((t, s.isoformat(), _memo_n(cell["sold"]), _memo_n(cell["bought"])))
                first = s if first is None or s < first else first
                if cell["sold"] is UNKNOWN or cell["sold"] > 0:
                    close = spy["by_session"].get(s) if spy else None
                    sp.append((t, s.isoformat(),
                               None if close is None
                               else bool(spy["latest"] <= retrim_level(close, drop_pct))))
        rows = []
        if first is not None:
            lo = data.previous_trading_day(first)
            rows = [(t, r.isoformat()) for t, rs in sig.items() if t in flows
                    for r in rs if r >= lo]
        return (("flows", tuple(sorted(fl))), ("rows", tuple(sorted(rows))),
                ("spy", tuple(sorted(sp, key=lambda x: (x[0], x[1])))),
                ("bad", tuple(sorted(bad))),
                ("splits", tuple(sorted((t, s.isoformat()) for t, s in splits.items()))))
    except Exception:
        return ("err",)


# ── riders that survive C1's settle ─────────────────────────────────────────────────────

def keep_riders(cards) -> list:
    """Copies of `cards` with each pace rider (`RIDER_KEY`) re-appended to the `directive` wherever
    it is no longer there. C1's `settle` replaces the directive of a part-sold card with its
    remainder clause, which would wipe a rider and let "couldn't check" read as clean. Run right
    after `settle`. A card without a rider is unchanged; never raises."""
    out: list = []
    for c in (cards if isinstance(cards, (list, tuple)) else []):
        try:
            if isinstance(c, dict):
                new = dict(c)
                rider = c.get(RIDER_KEY)
                if isinstance(rider, str) and rider and rider not in str(c.get("directive") or ""):
                    _append(new, "directive", rider)
                out.append(new)
                continue
        except Exception:
            pass
        out.append(c)
    return out


# ── one voice per name: another Act Today sale beside a done / held line ────────────────

_HOLD_TAIL = risk_off_session.HOLD_TAIL


def names_with_other_sale(act, review, tickers) -> frozenset:
    """The upper-cased `tickers` that carry another Act Today sell card (`act_sell_cover`, the same
    sale canon `risk_off_pool.settle_brief` reads: a stop breach, a Sell, a deterioration trim, a
    review trim). Pass the FINAL act / review lists. A conditional stop, a Watch and a
    news / premortem card are no sale. Never raises; an unreadable input reads as no other sale."""
    try:
        cover = act_sell_cover.sell_cover_summary(act, review)
        return frozenset(_norm(t) for t in (tickers or ())
                         if t is not None and act_sell_cover.cover_for(cover, t) is not None)
    except Exception:
        return frozenset()


def _stands(line, t) -> str:
    """`line` with its "Hold the rest." replaced by the name's other sale standing."""
    return str(line).replace(_HOLD_TAIL, f"The other sale of {t} on today's Brief stands.", 1)


def settle_lines(done, held, other_sale, *, trim_pct=RISK_OFF_TRIM_PCT,
                 drop_pct=RISK_OFF_RETRIM_SPY_DROP_PCT, when=risk_off_session.TODAY,
                 conditional=()) -> tuple:
    """`(risk_off_done_text | None, hold_items)` for C1's `done` names and C2's `held` names.

    A name in `other_sale` (`names_with_other_sale`) has another Act Today sell card beside its
    line, so its "Hold the rest." would read as a second voice beside "Trim N shares": its line
    says "The other sale of {T} on today's Brief stands." instead (the hold entry's directive too), and it
    is split out of C1's joined multi-name sentence. A name in `conditional` (its final Act Today
    card carries an "if it hasn't reported yet, sell ..." leg) points at that card instead of
    "Hold the rest." (split out the same way; after the stands variant, appended). With no
    `other_sale` and no `conditional` the result is exactly `combined_text(done_text(done),
    held_text(held))` and `hold_items(done) + held_hold_items(held)`.
    Never raises (a failure returns that plain result)."""
    done_l = [d for d in (done or []) if isinstance(d, dict) and d.get("ticker")]
    held_l = [h for h in (held or []) if isinstance(h, dict) and h.get("ticker")]
    try:
        other = frozenset(_norm(t) for t in (other_sale or ()))
        cond = frozenset(_norm(t) for t in (conditional or ()))
        items = (risk_off_session.hold_items(done_l, trim_pct, when)
                 + held_hold_items(held_l, drop_pct))
        if not other and not cond:
            return (combined_text(risk_off_session.done_text(done_l, trim_pct, when),
                                  held_text(held_l, drop_pct)), items)

        def _one(line, t):
            n = _norm(t)
            line = _stands(line, t) if n in other else line
            return risk_off_session.point_at_card(line, t) if n in cond else line

        special = other | cond
        plain = [d for d in done_l if _norm(d["ticker"]) not in special]
        parts = [risk_off_session.done_text(plain, trim_pct, when)]
        for d in done_l:
            if _norm(d["ticker"]) in special:
                parts.append(_one(risk_off_session.done_text([d], trim_pct, when), d["ticker"]))
        for h in held_l:
            parts.append(_one(held_line(h, drop_pct), h["ticker"]))
        items = [dict(it, directive=_one(it["directive"], it["ticker"]))
                 if _norm(it.get("ticker")) in special else it for it in items]
        return combined_text(None, " ".join(p for p in parts if p) or None), items
    except Exception:
        return (combined_text(risk_off_session.done_text(done_l, trim_pct, when),
                              held_text(held_l, drop_pct)),
                risk_off_session.hold_items(done_l, trim_pct, when) + held_hold_items(held_l))
